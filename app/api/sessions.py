"""Conversation sessions and who owns them.

Temporary in-memory store: sessions are lost when the server restarts. The
conversation-memory phase replaces it with a table in the agent_memory database
behind the same interface.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.errors import AgentError, ErrorCode


@dataclass
class Session:
    id: str
    user_id: int
    created_at: datetime
    title: str = ""
    messages: list[dict] = field(default_factory=list)  # question / result pairs for the UI

class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def create(self, user_id: int) -> Session:
        session = Session(id=str(uuid.uuid4()), user_id=user_id, created_at=datetime.now(UTC))
        with self._lock:
            self._sessions[session.id] = session
        return session

    def owned(self, session_id: str, user_id: int) -> Session:
        """The session, if it exists and belongs to the caller; otherwise SESSION_NOT_OWNED."""
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None or session.user_id != user_id:
            raise AgentError(ErrorCode.SESSION_NOT_OWNED, detail=f"session {session_id}")
        return session

    def list_for(self, user_id: int) -> list[Session]:
        with self._lock:
            mine = [s for s in self._sessions.values() if s.user_id == user_id]
        return sorted(mine, key=lambda s: s.created_at, reverse=True)

    def record(self, session: Session, question: str, result: dict) -> None:
        with self._lock:
            if not session.title:
                session.title = question[:60]
            session.messages.append({"question": question, "result": result})
