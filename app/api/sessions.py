"""Conversation sessions and who owns them, stored in the agent_memory database.

The graph state itself (messages, last SQL) is kept by the LangGraph checkpointer
under thread_id = session id. These tables only record ownership and the
question / result pairs the UI shows when a session is reopened.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.errors import AgentError, ErrorCode

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS chat_sessions (
    id          UUID PRIMARY KEY,
    user_id     BIGINT NOT NULL,          -- users.id in the school database
    title       TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_chat_sessions_user ON chat_sessions (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id  UUID NOT NULL REFERENCES chat_sessions (id) ON DELETE CASCADE,
    question    TEXT NOT NULL,
    result      JSONB NOT NULL,           -- what /chat returned: answer or error, SQL, preview
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages (session_id, id);
"""

@dataclass(frozen=True)
class Session:
    id: str
    user_id: int
    title: str
    created_at: datetime
    message_count: int = 0

def _session_id(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None

class SessionStore:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def setup(self) -> None:
        # One statement per call: the pool prepares every statement (prepare_threshold=0).
        with self.pool.connection() as conn:
            for statement in filter(None, (s.strip() for s in SCHEMA_SQL.split(";"))):
                conn.execute(statement)

    def create(self, user_id: int) -> Session:
        with self.pool.connection() as conn:
            row = conn.execute(
                "INSERT INTO chat_sessions (id, user_id) VALUES (%s, %s) "
                "RETURNING id, user_id, title, created_at",
                (uuid.uuid4(), user_id),
            ).fetchone()
        return Session(str(row["id"]), row["user_id"], row["title"], row["created_at"])

    def owned(self, session_id: str, user_id: int) -> Session:
        """The session, if it exists and belongs to the caller; otherwise SESSION_NOT_OWNED.

        A missing session and someone else's session give the same error, so ids
        cannot be probed.
        """
        sid = _session_id(session_id)
        row = None
        if sid is not None:
            with self.pool.connection() as conn:
                row = conn.execute(
                    "SELECT id, user_id, title, created_at FROM chat_sessions WHERE id = %s",
                    (sid,),
                ).fetchone()
        if row is None or row["user_id"] != user_id:
            raise AgentError(ErrorCode.SESSION_NOT_OWNED, detail=f"session {session_id}")
        return Session(str(row["id"]), row["user_id"], row["title"], row["created_at"])

    def list_for(self, user_id: int, limit: int = 50) -> list[Session]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT s.id, s.user_id, s.title, s.created_at, count(m.id) AS message_count
                FROM chat_sessions s LEFT JOIN chat_messages m ON m.session_id = s.id
                WHERE s.user_id = %s
                GROUP BY s.id ORDER BY s.updated_at DESC LIMIT %s
                """,
                (user_id, limit),
            ).fetchall()
        return [
            Session(str(r["id"]), r["user_id"], r["title"], r["created_at"], r["message_count"])
            for r in rows
        ]

    def messages(self, session: Session) -> list[dict[str, Any]]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT question, result FROM chat_messages WHERE session_id = %s ORDER BY id",
                (uuid.UUID(session.id),),
            ).fetchall()
        return [{"question": r["question"], "result": r["result"]} for r in rows]

    def record(self, session: Session, question: str, result: dict[str, Any]) -> None:
        with self.pool.connection() as conn, conn.transaction():
            conn.execute(
                "INSERT INTO chat_messages (session_id, question, result) VALUES (%s, %s, %s)",
                (uuid.UUID(session.id), question, Jsonb(result)),
            )
            conn.execute(
                "UPDATE chat_sessions SET updated_at = now(), "
                "title = CASE WHEN title = '' THEN left(%s, 60) ELSE title END WHERE id = %s",
                (question, uuid.UUID(session.id)),
            )
