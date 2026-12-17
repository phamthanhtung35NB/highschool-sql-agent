"""Graph state."""

from __future__ import annotations

from typing import Any

from langgraph.graph import MessagesState


class AgentState(MessagesState):
    # Identity: copied from the run config by load_context, never from messages.
    user_id: int
    role: str
    session_id: str | None
    profile: dict[str, Any]  # who is asking, current semester; see context.load_profile
    intent: str | None
    last_sql: str | None  # SQL of the current turn only
    previous_sql: str | None  # last SQL of earlier turns, for follow-up questions
    last_row_count: int | None
    last_preview: dict[str, Any] | None  # columns and first rows of the last result
    schema: dict[str, Any] | None  # tables chosen for this question (select_schema)
    retry_count: int
    nudge_count: int  # reminders sent this question when the model skipped querying
    error: dict[str, Any] | None  # AgentError.to_dict() when the run stops early
    result: dict[str, Any] | None  # final output for the caller
