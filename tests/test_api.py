"""HTTP API: login, token checks, session ownership, chat contract.

The agent's ask() is replaced, so no LLM is needed; login and /me use the seeded
database through the auth_reader and role logins.
"""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.agent.models import AgentResult, TurnTrace
from app.api.main import app
from app.config import get_settings

PASSWORD = "demo123"

@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    settings = get_settings()
    if settings.jwt_secret is None or settings.auth_reader_password is None:
        pytest.skip("JWT_SECRET or AUTH_READER_PASSWORD not set")
    try:
        with TestClient(app) as test_client:
            calls: list[tuple] = []

            def fake_ask(
                question: str, user_id: int, role: str, thread_id: str, request_id: str = ""
            ) -> AgentResult:
                calls.append((question, user_id, role, thread_id))
                trace = TurnTrace(model="fake", total_ms=5, path=["load_context", "respond"])
                return AgentResult(status="ok", answer=f"echo: {question}", trace=trace)

            test_client.app.state.agent.ask = fake_ask
            test_client.calls = calls  # type: ignore[attr-defined]
            yield test_client
    except psycopg.OperationalError as exc:
        pytest.skip(f"database not available: {exc}")

def token_for(client: TestClient, username: str) -> dict[str, str]:
    response = client.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}

def test_wrong_password_and_unknown_user_look_the_same(client: TestClient) -> None:
    wrong = client.post("/auth/login", json={"username": "hs001", "password": "nope"})
    unknown = client.post("/auth/login", json={"username": "nobody", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()

@pytest.mark.parametrize("header", [None, "Bearer not-a-token", "Basic abc"])
def test_protected_routes_need_a_valid_token(client: TestClient, header: str | None) -> None:
    headers = {"Authorization": header} if header else {}
    assert client.get("/me", headers=headers).status_code == 401
    assert client.post("/sessions", headers=headers).status_code == 401

def test_me_reflects_the_token_owner(client: TestClient) -> None:
    me = client.get("/me", headers=token_for(client, "gv01")).json()
    assert me["role"] == "teacher"
    assert me["homeroom"] == ["11A1"]
    assert "classes.id" not in me["scope"]

def test_role_comes_from_the_token_not_the_body(client: TestClient) -> None:
    headers = token_for(client, "hs001")
    session = client.post("/sessions", headers=headers).json()["session_id"]
    response = client.post(
        "/chat",
        headers=headers,
        json={"session_id": session, "message": "xin chào", "role": "admin", "user_id": 1},
    )
    assert response.status_code == 200
    _, user_id, role, thread_id = client.calls[-1]  # type: ignore[attr-defined]
    assert (user_id, role, thread_id) == (32, "student", session)
    assert "latency_ms" in response.json()
    assert response.json()["request_id"] == response.headers["X-Request-ID"]

def test_sessions_are_private(client: TestClient) -> None:
    owner, other = token_for(client, "hs001"), token_for(client, "hs002")
    session = client.post("/sessions", headers=owner).json()["session_id"]

    chat = client.post("/chat", headers=other, json={"session_id": session, "message": "hi"})
    assert chat.status_code == 403
    assert chat.json()["code"] == "SESSION_NOT_OWNED"
    assert client.get(f"/sessions/{session}/messages", headers=other).status_code == 403
    assert session not in [s["session_id"] for s in client.get("/sessions", headers=other).json()]

def test_history_is_kept_per_session(client: TestClient) -> None:
    headers = token_for(client, "admin")
    session = client.post("/sessions", headers=headers).json()["session_id"]
    client.post("/chat", headers=headers, json={"session_id": session, "message": "câu 1"})
    client.post("/chat", headers=headers, json={"session_id": session, "message": "câu 2"})

    messages = client.get(f"/sessions/{session}/messages", headers=headers).json()
    assert [m["question"] for m in messages] == ["câu 1", "câu 2"]
    assert messages[0]["result"]["trace"]["path"] == ["load_context", "respond"]
    listed = next(s for s in client.get("/sessions", headers=headers).json()
                  if s["session_id"] == session)
    assert listed["title"] == "câu 1" and listed["message_count"] == 2

def test_message_length_is_limited(client: TestClient) -> None:
    headers = token_for(client, "admin")
    session = client.post("/sessions", headers=headers).json()["session_id"]
    response = client.post(
        "/chat", headers=headers, json={"session_id": session, "message": "x" * 1001}
    )
    assert response.status_code == 422


def test_swagger_works_behind_the_api_prefix(client: TestClient) -> None:
    """Behind nginx the API lives under /api and nginx strips the prefix (API_ROOT_PATH)."""
    behind_proxy = TestClient(client.app, root_path="/api")

    docs = behind_proxy.get("/docs")
    assert docs.status_code == 200 and "/api/openapi.json" in docs.text
    assert behind_proxy.get("/openapi.json").json()["servers"] == [{"url": "/api"}]
    assert behind_proxy.get("/health").json() == {"status": "ok"}  # routes need no prefix
