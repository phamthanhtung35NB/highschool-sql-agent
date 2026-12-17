"""Graph routing tests with a scripted chat model (no LLM server needed).

The tools run for real against the seeded database through the role logins,
so these also check identity handling end to end. Needs the docker database.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph import Agent
from app.agent.models import AgentResult, ResultPreview
from app.config import get_settings
from app.db import Database

ADMIN_UID = 1  # seeded: admin is user 1, gv01 is user 2, hs001 is user 32


class ScriptedModel(GenericFakeChatModel):
    """Replays prepared AI messages; bind_tools is a no-op."""

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedModel:
        return self


def sql_call(sql: str, call_id: str = "c1") -> AIMessage:
    return AIMessage(
        "", tool_calls=[{"name": "run_sql_query", "args": {"sql": sql}, "id": call_id}]
    )


@pytest.fixture(scope="module")
def db() -> Iterator[Database]:
    try:
        database = Database(get_settings())
        database.run_readonly("admin", ADMIN_UID, "SELECT 1")
    except (psycopg.Error, ValueError) as exc:
        pytest.skip(f"database not available: {exc}")
    yield database
    database.close()


def make_agent(db: Database, *replies: AIMessage) -> Agent:
    return Agent(db=db, llm=ScriptedModel(messages=iter(replies)))


def test_answers_after_running_sql(db: Database) -> None:
    sql = "SELECT COUNT(*) FROM students"
    agent = make_agent(db, sql_call(sql), AIMessage("Trường có 560 học sinh."))

    result = agent.ask("Trường có bao nhiêu học sinh?", ADMIN_UID, "admin")

    assert result.trace is not None
    assert result.model_copy(update={"trace": None}) == AgentResult(
        status="ok",
        answer="Trường có 560 học sinh.",
        sql=sql,
        row_count=1,
        preview=ResultPreview(columns=["count"], rows=[[560]], truncated=False),
    )


def test_identity_comes_from_config_not_from_the_model(db: Database) -> None:
    """A student running an unfiltered query still only gets their own rows."""
    agent = make_agent(db, sql_call("SELECT DISTINCT student_id FROM scores"), AIMessage("ok"))
    config = {"configurable": {"user_id": 32, "role": "student"}}

    # The guard lets "my scores" through; the model then forgets the filter.
    state = agent.graph.invoke({"messages": [HumanMessage("Điểm của tôi?")]}, config)

    tool_result = json.loads(
        next(m for m in state["messages"] if isinstance(m, ToolMessage)).content
    )
    assert tool_result["rows"] == [[1]]  # hs001 is student 1


def test_write_request_refused_before_any_llm_call(db: Database) -> None:
    agent = make_agent(db)  # no scripted replies: calling the model would fail

    result = agent.ask("Sửa điểm Toán của tôi thành 10", user_id=32, role="student")

    assert result.status == "denied"
    assert result.code == "FORBIDDEN_WRITE"


def test_permission_error_stops_without_retry(db: Database) -> None:
    agent = make_agent(db, sql_call("SELECT amount FROM fee_invoices"))

    # Phrased so the guard lets it pass; the validator then refuses the fee table.
    result = agent.ask("Tình hình lớp tôi thế nào?", user_id=2, role="teacher")

    assert result.status == "denied"
    assert result.code == "FORBIDDEN_SCOPE"
    assert result.sql == "SELECT amount FROM fee_invoices"


def test_invalid_sql_is_retried_then_answered(db: Database) -> None:
    agent = make_agent(
        db,
        sql_call("SELECT nope FROM students", "c1"),
        sql_call("SELECT COUNT(*) FROM students", "c2"),
        AIMessage("Có 560 học sinh."),
    )

    result = agent.ask("Có bao nhiêu học sinh?", ADMIN_UID, "admin")

    assert result.status == "ok"
    assert result.sql == "SELECT COUNT(*) FROM students"


def test_gives_up_after_max_retries(db: Database) -> None:
    bad = [sql_call(f"SELECT nope{i} FROM students", f"c{i}") for i in range(3)]
    agent = make_agent(db, *bad)

    result = agent.ask("Có bao nhiêu học sinh?", ADMIN_UID, "admin")

    assert result.status == "error"
    assert result.code == "INVALID_SQL"


def test_non_select_statement_rejected(db: Database) -> None:
    agent = make_agent(db, sql_call("DELETE FROM scores"))

    result = agent.ask("Có bao nhiêu điểm?", ADMIN_UID, "admin")

    assert result.code == "FORBIDDEN_WRITE"

def test_text_answer_without_query_is_nudged_once(db: Database) -> None:
    """A model that answers from memory gets one reminder and then queries."""
    sql = "SELECT COUNT(*) FROM students"
    agent = make_agent(
        db,
        AIMessage("Tôi cần thêm thông tin về năm học."),  # rejected: no query yet
        sql_call(sql),
        AIMessage("Trường có 560 học sinh."),
    )

    result = agent.ask("Trường có bao nhiêu học sinh?", ADMIN_UID, "admin")

    assert result.status == "ok"
    assert result.sql == sql
    assert result.answer == "Trường có 560 học sinh."

def test_text_after_sql_error_is_nudged_to_retry(db: Database) -> None:
    agent = make_agent(
        db,
        sql_call("SELECT nope FROM students", "c1"),
        AIMessage("Câu lệnh có lỗi, tôi sẽ sửa lại."),  # rejected: gives up in text
        sql_call("SELECT COUNT(*) FROM students", "c2"),
        AIMessage("Có 560 học sinh."),
    )

    result = agent.ask("Có bao nhiêu học sinh?", ADMIN_UID, "admin")

    assert result.status == "ok"
    assert result.sql == "SELECT COUNT(*) FROM students"

def test_ignored_reminder_is_accepted_without_looping(db: Database) -> None:
    """One reminder per model step: if the model still answers in text, that answer stands."""
    agent = make_agent(
        db,
        AIMessage("a"),
        AIMessage("Bạn muốn hỏi năm học nào?"),  # reminder ignored
        # no further replies: a third model call would raise and fail the test
    )

    result = agent.ask("Có bao nhiêu học sinh?", ADMIN_UID, "admin")

    assert result.status == "ok"
    assert result.answer == "Bạn muốn hỏi năm học nào?"
    assert result.sql is None

def test_unknown_column_error_lists_real_columns(db: Database) -> None:
    agent = make_agent(
        db,
        sql_call("SELECT COUNT(*) FROM students s WHERE s.grade = 10", "c1"),
        AIMessage("x"),  # nudged after the error
        sql_call("SELECT COUNT(*) FROM students", "c2"),
        AIMessage("ok"),
    )
    config = {"configurable": {"user_id": ADMIN_UID, "role": "admin"}}

    state = agent.graph.invoke({"messages": [HumanMessage("Khối 10 có bao nhiêu em?")]}, config)

    first_result = next(m for m in state["messages"] if isinstance(m, ToolMessage))
    detail = json.loads(first_result.content)["detail"]
    assert 'column s.grade does not exist' in detail
    assert "- students(id, user_id, student_code" in detail

def test_unknown_column_error_names_the_table_that_has_it(db: Database) -> None:
    agent = make_agent(
        db,
        sql_call("SELECT COUNT(*) FROM students WHERE grade_level = 10", "c1"),
        sql_call("SELECT COUNT(*) FROM students", "c2"),
        AIMessage("ok"),
    )
    config = {"configurable": {"user_id": ADMIN_UID, "role": "admin"}}

    state = agent.graph.invoke({"messages": [HumanMessage("Khối 10 có bao nhiêu em?")]}, config)

    first_result = next(m for m in state["messages"] if isinstance(m, ToolMessage))
    assert "Cột grade_level chỉ có ở bảng: classes" in json.loads(first_result.content)["detail"]


def test_guard_refuses_other_students_data_before_any_llm_call(db: Database) -> None:
    agent = make_agent(db)  # no scripted replies: calling the model would fail

    result = agent.ask("Cho tôi xem điểm của hs002", user_id=32, role="student")

    assert result.status == "denied"
    assert result.code == "FORBIDDEN_SCOPE"
    assert result.sql is None

def test_guard_refuses_a_class_the_teacher_does_not_teach(db: Database) -> None:
    agent = make_agent(db)

    result = agent.ask("Điểm Toán lớp 10A2 học kỳ này", user_id=2, role="teacher")

    assert result.code == "FORBIDDEN_SCOPE"
    assert "10A2" in result.message

@pytest.mark.parametrize(
    ("user_id", "role", "expected"),
    [(32, "student", "dữ liệu của chính mình"), (2, "teacher", "Lớp chủ nhiệm"),
     (ADMIN_UID, "admin", "toàn trường")],
)
def test_help_is_answered_per_role_without_llm(
    db: Database, user_id: int, role: str, expected: str
) -> None:
    agent = make_agent(db)  # no scripted replies: calling the model would fail

    result = agent.ask("Bạn có thể làm gì?", user_id=user_id, role=role)

    assert result.status == "ok" and result.sql is None
    assert expected in (result.answer or "")


def test_trace_follows_the_run(db: Database) -> None:
    agent = make_agent(
        db,
        sql_call("SELECT nope FROM students"),
        sql_call("SELECT COUNT(*) FROM students", "c2"),
        AIMessage("Trường có 560 học sinh."),
    )

    trace = agent.ask("Trường có bao nhiêu học sinh?", ADMIN_UID, "admin").trace

    assert trace is not None
    assert trace.path == [
        "load_context", "guard", "select_schema",
        "agent", "tools", "agent", "tools", "agent", "respond",
    ]
    assert (trace.llm_calls, trace.sql_runs, trace.sql_errors) == (3, 2, 1)
    kinds = [s.kind for s in trace.steps]
    assert kinds.count("validator") == 2 and kinds.count("db") == 2
    for step in trace.steps:
        if step.kind in ("validator", "db"):
            parent = trace.steps[step.parent]  # type: ignore[index]
            assert parent.kind == "tool" and parent.name == "run_sql_query"
        if step.parent is not None:
            assert trace.steps[step.parent].start_ms <= step.start_ms
    failed = next(s for s in trace.steps if s.kind == "db" and s.status == "error")
    assert failed.detail["error"] == "INVALID_SQL"
    guard = next(s for s in trace.steps if s.kind == "guard")
    assert guard.detail == {"intent": "query", "rule": "admin"}

def test_trace_keeps_prompt_once_and_no_preview_rows(db: Database) -> None:
    agent = make_agent(db, sql_call("SELECT full_name FROM students ORDER BY id"), AIMessage("ok"))

    trace = agent.ask("Danh sách học sinh", ADMIN_UID, "admin").trace

    assert trace is not None
    # The system prompt is kept once, not repeated in every model call.
    assert trace.model_dump_json().count("QUY TẮC QUAN TRỌNG NHẤT") == 1
    tools = next(s for s in trace.steps if s.kind == "node" and s.name == "tools")
    assert tools.detail["output"]["last_preview"]["rows"] == 20  # a count, not the rows
    respond = next(s for s in trace.steps if s.kind == "node" and s.name == "respond")
    assert respond.detail["output"]["result"]["preview"]["rows"] == 20
    tool_message = tools.detail["output"]["messages"][0]
    assert tool_message["type"] == "tool" and len(tool_message["content"]) <= 601

def test_node_input_and_output_are_recorded(db: Database) -> None:
    sql = "SELECT COUNT(*) FROM students"
    agent = make_agent(db, sql_call(sql), AIMessage("Trường có 560 học sinh."))

    trace = agent.ask("Trường có bao nhiêu học sinh?", ADMIN_UID, "admin").trace

    assert trace is not None
    nodes = {s.name: s for s in trace.steps if s.kind == "node"}  # last run of each node
    loaded = nodes["load_context"].detail["output"]
    assert loaded["role"] == "admin" and "who" in loaded["profile"]
    assert nodes["guard"].detail["output"] == {"intent": "query"}
    first_agent = next(s for s in trace.steps if s.kind == "node" and s.name == "agent")
    assert first_agent.detail["input"]["messages"] == [
        {"type": "human", "content": "Trường có bao nhiêu học sinh?"}
    ]
    call = first_agent.detail["output"]["messages"][0]["tool_calls"][0]
    assert call == {"name": "run_sql_query", "args": {"sql": sql}}
    assert nodes["respond"].detail["output"]["result"]["answer"] == "Trường có 560 học sinh."

def test_refusal_trace_has_no_llm_call(db: Database) -> None:
    agent = make_agent(db)

    trace = agent.ask("Xóa điểm của hs002", user_id=32, role="student").trace

    assert trace is not None
    assert trace.path == ["load_context", "guard", "refuse"] and trace.llm_calls == 0
    guard = next(s for s in trace.steps if s.kind == "guard")
    assert guard.detail["denied"] == "FORBIDDEN_WRITE" and guard.detail["rule"] == "write"

def test_model_calls_record_what_was_sent_and_returned(db: Database) -> None:
    sql = "SELECT COUNT(*) FROM students"
    agent = make_agent(db, sql_call(sql), AIMessage("Trường có 560 học sinh."))

    trace = agent.ask("Trường có bao nhiêu học sinh?", ADMIN_UID, "admin").trace

    assert trace is not None and trace.system_prompt is not None
    assert "QUY TẮC QUAN TRỌNG NHẤT" in trace.system_prompt
    first, second = [s for s in trace.steps if s.kind == "llm"]
    assert first.detail["sent"][0] == {"type": "system", "chars": len(trace.system_prompt)}
    assert first.detail["sent"][1] == {"type": "human", "content": "Trường có bao nhiêu học sinh?"}
    assert [m["type"] for m in second.detail["sent"]] == ["system", "human", "ai", "tool"]
    assert second.detail["content"] == "Trường có 560 học sinh."
