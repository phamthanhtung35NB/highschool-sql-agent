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
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.agent.context import load_profile
from app.agent.graph import Agent
from app.api.auth import User, authenticate, create_token
from app.api.schemas import (
    NOT_OWNED,
    UNAUTHORIZED,
    ChatRequest,
    ChatResponse,
    HealthResponse,
    HttpError,
    LoginRequest,
    LoginResponse,
    MeResponse,
    MessageItem,
    SessionCreated,
    SessionInfo,
)
from app.api.sessions import SessionStore
from app.config import get_settings
from app.errors import AgentError
from app.memory import build_checkpointer, open_memory_pool
from app.observability import configure_tracing, setup_logging

log = logging.getLogger("app.api")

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

DESCRIPTION = """
Hỏi dữ liệu của một trường THPT bằng tiếng Việt. Agent tự sinh SQL, chạy trên PostgreSQL
bằng login chỉ đọc của đúng vai trò người hỏi, rồi trả lời kèm SQL và kết quả.

**Thử nhanh trong trang này**

1. `POST /auth/login` với một tài khoản demo (mật khẩu `demo123`), chép `access_token`.
2. Bấm **Authorize** (góc trên bên phải), dán token.
3. `POST /sessions` để lấy `session_id`.
4. `POST /chat` với `session_id` và câu hỏi. Hỏi tiếp trong cùng phiên để agent dùng ngữ cảnh.

| Tài khoản | Vai trò | Được xem |
| --- | --- | --- |
| `admin` | Ban giám hiệu | Toàn bộ dữ liệu |
| `gv01` | Giáo viên Toán, chủ nhiệm 11A1 | Điểm lớp mình dạy, chuyên cần lớp chủ nhiệm |
| `hs001`, `hs002` | Học sinh lớp 11A1 | Dữ liệu của chính mình |

**Bảo mật.** Vai trò và người hỏi chỉ lấy từ JWT, không bao giờ từ nội dung câu hỏi. Yêu cầu
ghi dữ liệu hoặc vượt quyền vẫn trả HTTP 200 với `status: "denied"` và mã lỗi
(`FORBIDDEN_WRITE`, `FORBIDDEN_SCOPE`), vì đó là một câu trả lời hợp lệ của agent.

**Thời gian.** Model tự host chạy CPU có thể mất 20–90 giây mỗi câu; câu bị từ chối trả ngay.

Cổng API này được mở ra mạng **có chủ ý để kiểm thử**.
"""

TAGS = [
    {"name": "Hệ thống", "description": "Kiểm tra API còn chạy."},
    {"name": "Xác thực", "description": "Đăng nhập và thông tin người đang đăng nhập."},
    {
        "name": "Phiên hội thoại",
        "description": "Mỗi phiên giữ lịch sử riêng (lưu ở database `agent_memory`) để hỏi tiếp; "
        "chỉ người tạo phiên được dùng và xem.",
    },
    {"name": "Hỏi đáp", "description": "Gửi câu hỏi cho agent."},
]

app = FastAPI(
    title="Highschool SQL Agent API",
    version="0.1.0",
    description=DESCRIPTION,
    openapi_tags=TAGS,
    lifespan=lifespan,
    swagger_ui_parameters={"persistAuthorization": True, "displayRequestDuration": True},
)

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

@app.get("/health", tags=["Hệ thống"], summary="Kiểm tra API còn chạy")
def health() -> HealthResponse:
    """Không cần đăng nhập. Dùng cho healthcheck của Docker."""
    return HealthResponse(status="ok")

@app.post(
    "/auth/login",
    tags=["Xác thực"],
    summary="Đăng nhập, nhận JWT",
    responses={401: {"model": HttpError, "description": "Sai tên đăng nhập hoặc mật khẩu."}},
)
def login(body: LoginRequest) -> LoginResponse:
    """Kiểm tra mật khẩu bằng login `auth_reader` (chỉ đọc được bảng `users`) và trả JWT.

    Sai mật khẩu và tên đăng nhập không tồn tại trả cùng một lỗi, để không dò được tên
    đăng nhập. Tài khoản demo: `admin`, `gv01`, `hs001`, `hs002`, mật khẩu `demo123`.
    """
    settings = get_settings()
    user = authenticate(body.username, body.password, settings)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sai tên đăng nhập hoặc mật khẩu.")
    return LoginResponse(
        access_token=create_token(user, settings),
        token_type="bearer",
        user={"username": user.username, "role": user.role},
    )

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

@app.get(
    "/me",
    tags=["Xác thực"],
    summary="Người đang đăng nhập và phạm vi dữ liệu",
    responses=UNAUTHORIZED,
)
def me(user: User, agent: AgentDep) -> MeResponse:
    """Tên, vai trò, lớp và phạm vi dữ liệu được xem, đọc bằng chính login của vai trò đó."""
    profile = load_profile(agent.db, user.role, user.user_id)
    return MeResponse(**{
        "username": user.username,
        "role": user.role,
        "name": profile.get("name") or "Ban giám hiệu",
        "class_name": profile.get("class_name"),
        "homeroom": [_ID_NOTE.sub("", c) for c in profile.get("homeroom", [])],
        "teaching": [_ID_NOTE.sub("", c) for c in profile.get("teaching", [])],
        "scope": _scope_summary(user.role, profile),
        "school_year": profile.get("school_year"),
        "semester": profile.get("semester"),
    })

@app.post(
    "/sessions",
    status_code=status.HTTP_201_CREATED,
    tags=["Phiên hội thoại"],
    summary="Tạo phiên hội thoại mới",
    responses=UNAUTHORIZED,
)
def create_session(user: User, store: Sessions) -> SessionCreated:
    """Phiên thuộc về người tạo. Dùng `session_id` trả về cho `POST /chat`."""
    session = store.create(user.user_id)
    return SessionCreated(session_id=session.id, created_at=session.created_at)

@app.get(
    "/sessions", tags=["Phiên hội thoại"], summary="Các phiên của tôi", responses=UNAUTHORIZED
)
def list_sessions(user: User, store: Sessions) -> list[SessionInfo]:
    """Mới cập nhật trước. Chỉ gồm phiên của người đang đăng nhập."""
    return [
        SessionInfo(
            session_id=s.id, title=s.title, created_at=s.created_at,
            message_count=s.message_count,
        )
        for s in store.list_for(user.user_id)
    ]

@app.get(
    "/sessions/{session_id}/messages",
    tags=["Phiên hội thoại"],
    summary="Lịch sử câu hỏi và kết quả của một phiên",
    responses={**UNAUTHORIZED, **NOT_OWNED},
)
def session_messages(session_id: str, user: User, store: Sessions) -> list[MessageItem]:
    """Theo thứ tự đã hỏi. Phiên của người khác (hoặc không tồn tại) trả 403."""
    return [MessageItem(**m) for m in store.messages(store.owned(session_id, user.user_id))]

@app.post(
    "/chat",
    tags=["Hỏi đáp"],
    summary="Hỏi agent một câu trong một phiên",
    response_description="Câu trả lời, hoặc lời từ chối có mã lỗi (vẫn HTTP 200).",
    responses={**UNAUTHORIZED, **NOT_OWNED},
)
def chat(
    body: ChatRequest, response: Response, user: User, agent: AgentDep, store: Sessions
) -> ChatResponse:
    """Agent kiểm tra yêu cầu (guard), sinh SQL, chạy qua validator bằng login chỉ đọc của
    vai trò người hỏi, rồi trả lời kèm SQL và các dòng đầu của kết quả.

    - `status: "ok"`: có câu trả lời.
    - `status: "denied"`: bị từ chối (ghi dữ liệu, vượt quyền, tự nhận vai trò khác); vẫn HTTP 200.
    - `status: "error"`: không trả lời được (SQL vẫn lỗi sau 3 lần sửa, truy vấn quá 5 giây, sự cố).

    Header `X-Request-ID` trùng với `request_id`, dùng để tìm dòng log và trace LangSmith.
    """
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
    return ChatResponse(**result)
