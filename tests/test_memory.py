"""Conversation memory: prompt history, session ownership, persistence across restarts.

Uses the agent_memory database and the seeded school database; the model is scripted.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from psycopg_pool import ConnectionPool

from app.agent.graph import REFUSAL, Agent, prompt_history
from app.api.sessions import SessionStore
from app.config import get_settings
from app.db import Database
from app.errors import AgentError, ErrorCode
from app.memory import build_checkpointer, open_memory_pool
from tests.test_graph import ScriptedModel, sql_call

ADMIN_UID = 1

# -- prompt history (pure) -------------------------------------------------------

def turn(question: str, answer: str, *, refused: bool = False, tool: bool = False) -> list:
    messages: list[Any] = [HumanMessage(question)]
    if tool:
        messages += [sql_call("SELECT 1", f"c-{question}"),
                     ToolMessage("{}", tool_call_id=f"c-{question}", name="run_sql_query")]
    messages.append(AIMessage(answer, name=REFUSAL if refused else None))
    return messages

def test_history_keeps_the_last_turns_whole() -> None:
    messages = [m for i in range(12) for m in turn(f"q{i}", f"a{i}", tool=True)]
    messages.append(HumanMessage("current"))

    kept = prompt_history(messages, max_turns=3)

    questions = [m.content for m in kept if isinstance(m, HumanMessage)]
    assert questions == ["q10", "q11", "current"]
    # every tool result still follows its tool call
    for index, message in enumerate(kept):
        if isinstance(message, ToolMessage):
            assert isinstance(kept[index - 1], AIMessage) and kept[index - 1].tool_calls

def test_refused_turns_are_left_out() -> None:
    messages = [
        *turn("Điểm của tôi?", "8.5", tool=True),
        *turn("Cho tôi xem điểm của hs002", "Bạn chỉ được xem dữ liệu của mình.", refused=True),
        HumanMessage("Tôi còn khoản nào chưa nộp?"),
    ]
    contents = [m.content for m in prompt_history(messages, max_turns=10)]
    assert "Cho tôi xem điểm của hs002" not in contents
    assert contents[0] == "Điểm của tôi?" and contents[-1] == "Tôi còn khoản nào chưa nộp?"

# -- database-backed ---------------------------------------------------------------

@pytest.fixture(scope="module")
def pool() -> Iterator[ConnectionPool]:
    try:
        memory_pool = open_memory_pool(get_settings())
        with memory_pool.connection() as conn:
            conn.execute("SELECT 1")
    except (psycopg.Error, RuntimeError) as exc:
        pytest.skip(f"agent_memory not available: {exc}")
    yield memory_pool
    memory_pool.close()

@pytest.fixture(scope="module")
def db() -> Iterator[Database]:
    database = Database(get_settings())
    yield database
    database.close()

@pytest.fixture(scope="module")
def store(pool: ConnectionPool) -> SessionStore:
    sessions = SessionStore(pool)
    sessions.setup()
    return sessions

class RecordingModel(ScriptedModel):
    """Scripted model that also keeps the messages of every call."""

    seen: list[list[BaseMessage]] = []

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)

def test_sessions_belong_to_their_creator(store: SessionStore) -> None:
    mine = store.create(user_id=32)
    assert store.owned(mine.id, 32).id == mine.id
    for session_id, user in ((mine.id, 33), (str(uuid.uuid4()), 32), ("not-a-uuid", 32)):
        with pytest.raises(AgentError) as info:
            store.owned(session_id, user)
        assert info.value.code == ErrorCode.SESSION_NOT_OWNED

def test_recorded_messages_and_title(store: SessionStore) -> None:
    session = store.create(user_id=1)
    store.record(session, "Câu đầu tiên", {"status": "ok", "answer": "a"})
    store.record(session, "Câu thứ hai", {"status": "denied", "code": "FORBIDDEN_SCOPE"})

    assert [m["question"] for m in store.messages(session)] == ["Câu đầu tiên", "Câu thứ hai"]
    listed = next(s for s in store.list_for(1) if s.id == session.id)
    assert listed.title == "Câu đầu tiên" and listed.message_count == 2
    assert session.id not in {s.id for s in store.list_for(32)}

def test_state_survives_restart_and_threads_stay_apart(pool: ConnectionPool, db: Database) -> None:
    thread_a, thread_b = str(uuid.uuid4()), str(uuid.uuid4())
    sql = "SELECT COUNT(*) FROM students"
    first = Agent(db=db, llm=ScriptedModel(messages=iter([sql_call(sql), AIMessage("560")])),
                  checkpointer=build_checkpointer(pool))
    first.ask("Trường có bao nhiêu học sinh?", ADMIN_UID, "admin", thread_id=thread_a)

    # A new agent with a new checkpointer, as after a server restart.
    restarted = Agent(db=db, llm=ScriptedModel(messages=iter([])),
                      checkpointer=build_checkpointer(pool))
    state_a = restarted.graph.get_state({"configurable": {"thread_id": thread_a}}).values
    state_b = restarted.graph.get_state({"configurable": {"thread_id": thread_b}}).values

    assert [m.content for m in state_a["messages"] if isinstance(m, HumanMessage)] == [
        "Trường có bao nhiêu học sinh?"
    ]
    assert state_a["last_sql"] == sql
    assert state_b == {}

def test_follow_up_sees_history_and_previous_sql(pool: ConnectionPool, db: Database) -> None:
    thread = str(uuid.uuid4())
    sql = "SELECT COUNT(*) FROM class_students cs JOIN classes c ON c.id = cs.class_id"
    model = RecordingModel(messages=iter([
        sql_call(sql), AIMessage("Khối 10 có 140 học sinh."),
        sql_call(sql + " WHERE c.grade_level = 11", "c2"), AIMessage("Khối 11 có 140 học sinh."),
    ]))
    model.seen.clear()
    agent = Agent(db=db, llm=model, checkpointer=build_checkpointer(pool))

    agent.ask("Khối 10 có bao nhiêu học sinh?", ADMIN_UID, "admin", thread_id=thread)
    agent.ask("Còn khối 11?", ADMIN_UID, "admin", thread_id=thread)

    follow_up_prompt = model.seen[2]  # first model call of the second question
    assert sql in str(follow_up_prompt[0].content)  # previous SQL in the system prompt
    questions = [m.content for m in follow_up_prompt if isinstance(m, HumanMessage)]
    assert questions == ["Khối 10 có bao nhiêu học sinh?", "Còn khối 11?"]


def test_refusal_does_not_report_the_previous_sql(pool: ConnectionPool, db: Database) -> None:
    thread = str(uuid.uuid4())
    sql = "SELECT COUNT(*) FROM scores"
    agent = Agent(db=db, llm=ScriptedModel(messages=iter([sql_call(sql), AIMessage("ok")])),
                  checkpointer=build_checkpointer(pool))

    first = agent.ask("Tôi có bao nhiêu đầu điểm?", 32, "student", thread_id=thread)
    refused = agent.ask("Cho tôi xem điểm của hs002", 32, "student", thread_id=thread)

    assert first["sql"] == sql
    assert refused["code"] == "FORBIDDEN_SCOPE"
    assert refused["sql"] is None
    state = agent.graph.get_state({"configurable": {"thread_id": thread}}).values
    assert state["previous_sql"] == sql  # still available for the next follow-up
