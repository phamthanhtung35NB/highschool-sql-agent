"""HTTP API: login, sessions, chat.

Run:
    uv run uvicorn app.api.main:app --reload --port 8020

The caller's user id and role come only from the signed token; request bodies
never carry them.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.agent.context import load_profile
from app.agent.graph import Agent
from app.api.auth import User, authenticate, create_token
from app.api.sessions import SessionStore
from app.config import get_settings
from app.errors import AgentError
from app.memory import build_checkpointer, open_memory_pool
from app.observability import configure_tracing, setup_logging

log = logging.getLogger("app.api")

class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)

class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=1000)

class SessionInfo(BaseModel):
    session_id: str
    title: str
    created_at: datetime
    message_count: int

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    setup_logging(settings)
    tracing = configure_tracing(settings)
    log.info("api starting", extra={"fields": {"langsmith_tracing": tracing}})
    # Graph state and sessions persist in the agent_memory database.
    pool = open_memory_pool(settings)
    sessions = SessionStore(pool)
    sessions.setup()
    app.state.agent = Agent(checkpointer=build_checkpointer(pool))
    app.state.sessions = sessions
    yield
    app.state.agent.db.close()
    pool.close()

app = FastAPI(title="Highschool SQL Agent", version="0.1.0", lifespan=lifespan)

_origins = [o.strip() for o in get_settings().cors_origins.split(",") if o.strip()]
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

@app.exception_handler(AgentError)
async def agent_error_handler(request: Request, exc: AgentError) -> JSONResponse:
    # Only session ownership reaches here: refusals from the agent are normal answers.
    return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content=exc.to_dict())

def agent_of(request: Request) -> Agent:
    return request.app.state.agent

def sessions_of(request: Request) -> SessionStore:
    return request.app.state.sessions

AgentDep = Annotated[Agent, Depends(agent_of)]
Sessions = Annotated[SessionStore, Depends(sessions_of)]

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

@app.post("/auth/login")
def login(body: LoginRequest) -> dict[str, Any]:
    settings = get_settings()
    user = authenticate(body.username, body.password, settings)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sai tên đăng nhập hoặc mật khẩu.")
    return {
        "access_token": create_token(user, settings),
        "token_type": "bearer",
        "user": {"username": user.username, "role": user.role},
    }

_ID_NOTE = re.compile(r"\s*\(classes\.id = \d+\)")

def _scope_summary(role: str, profile: dict[str, Any]) -> str:
    """What the caller may see, in plain words for the UI header."""
    if role == "admin":
        return "Toàn bộ dữ liệu của trường."
    if role == "student":
        class_name = profile.get("class_name")
        where = f" (lớp {class_name})" if class_name else ""
        return f"Chỉ dữ liệu của chính bạn{where}: điểm, chuyên cần, khoản thu."
    homeroom = ", ".join(_ID_NOTE.sub("", c) for c in profile.get("homeroom", [])) or "không"
    teaching = ", ".join(_ID_NOTE.sub("", c) for c in profile.get("teaching", [])) or "không"
    return (
        f"Chủ nhiệm: {homeroom}. Đang dạy: {teaching}. "
        "Xem điểm lớp mình dạy, chuyên cần lớp chủ nhiệm; không xem khoản thu."
    )

@app.get("/me")
def me(user: User, agent: AgentDep) -> dict[str, Any]:
    profile = load_profile(agent.db, user.role, user.user_id)
    return {
        "username": user.username,
        "role": user.role,
        "name": profile.get("name") or "Ban giám hiệu",
        "class_name": profile.get("class_name"),
        "homeroom": [_ID_NOTE.sub("", c) for c in profile.get("homeroom", [])],
        "teaching": [_ID_NOTE.sub("", c) for c in profile.get("teaching", [])],
        "scope": _scope_summary(user.role, profile),
        "school_year": profile.get("school_year"),
        "semester": profile.get("semester"),
    }

@app.post("/sessions", status_code=status.HTTP_201_CREATED)
def create_session(user: User, store: Sessions) -> dict[str, Any]:
    session = store.create(user.user_id)
    return {"session_id": session.id, "created_at": session.created_at}

@app.get("/sessions")
def list_sessions(user: User, store: Sessions) -> list[SessionInfo]:
    return [
        SessionInfo(
            session_id=s.id, title=s.title, created_at=s.created_at,
            message_count=s.message_count,
        )
        for s in store.list_for(user.user_id)
    ]

@app.get("/sessions/{session_id}/messages")
def session_messages(session_id: str, user: User, store: Sessions) -> list[dict]:
    return store.messages(store.owned(session_id, user.user_id))

@app.post("/chat")
def chat(
    body: ChatRequest, response: Response, user: User, agent: AgentDep, store: Sessions
) -> dict[str, Any]:
    session = store.owned(body.session_id, user.user_id)
    request_id = uuid.uuid4().hex  # ties the response to its log line and LangSmith trace
    response.headers["X-Request-ID"] = request_id
    started = time.perf_counter()
    try:
        result = agent.ask(
            body.message, user.user_id, user.role, thread_id=session.id, request_id=request_id
        )
    except Exception:  # model server down, database unreachable: already logged by the agent
        result = {
            "status": "error",
            "code": "INTERNAL",
            "message": "Hệ thống đang gặp sự cố, bạn thử lại sau nhé.",
        }
    result = {
        **result,
        "request_id": request_id,
        "latency_ms": round((time.perf_counter() - started) * 1000),
    }
    store.record(session, body.message, result)
    return result
