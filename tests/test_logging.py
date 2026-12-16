"""Request logging and tracing setup: one summary line per question, no secrets."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator

import psycopg
import pytest
from langchain_core.messages import AIMessage

from app.agent.graph import Agent
from app.config import get_settings
from app.db import Database
from app.observability import REQUEST_LOGGER, JsonFormatter, configure_tracing, redact
from tests.test_graph import ScriptedModel, sql_call


class ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

@pytest.fixture
def requests_log() -> Iterator[ListHandler]:
    handler = ListHandler()
    logger = logging.getLogger(REQUEST_LOGGER)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield handler
    logger.removeHandler(handler)

@pytest.fixture(scope="module")
def db() -> Iterator[Database]:
    try:
        database = Database(get_settings())
        database.run_readonly("admin", 1, "SELECT 1")
    except (psycopg.Error, ValueError) as exc:
        pytest.skip(f"database not available: {exc}")
    yield database
    database.close()

def test_redact_hides_secret_fields_at_any_depth() -> None:
    data = {
        "user": "hs001",
        "password": "demo123",
        "headers": {"Authorization": "Bearer abc", "accept": "json"},
        "items": [{"api_key": "lsv2_x", "ok": 1}],
        "jwt_secret": "s",
    }
    assert redact(data) == {
        "user": "hs001",
        "password": "***",
        "headers": {"Authorization": "***", "accept": "json"},
        "items": [{"api_key": "***", "ok": 1}],
        "jwt_secret": "***",
    }

def test_json_formatter_writes_one_json_object() -> None:
    record = logging.LogRecord("app.requests", logging.INFO, __file__, 1, "request", None, None)
    record.fields = {"request_id": "r1", "token": "secret-token"}
    line = JsonFormatter().format(record)
    entry = json.loads(line)
    assert entry["event"] == "request" and entry["request_id"] == "r1"
    assert entry["token"] == "***" and "secret-token" not in line

def test_one_summary_line_per_answered_question(db: Database, requests_log: ListHandler) -> None:
    sql = "SELECT COUNT(*) FROM students"
    agent = Agent(db=db, llm=ScriptedModel(messages=iter([sql_call(sql), AIMessage("560")])))

    agent.ask("Trường có bao nhiêu học sinh?", 1, "admin", thread_id="t-log", request_id="req-1")

    assert len(requests_log.records) == 1
    fields = requests_log.records[0].fields
    assert fields["request_id"] == "req-1" and fields["session_id"] == "t-log"
    assert (fields["user_id"], fields["role"], fields["status"]) == (1, "admin", "ok")
    assert fields["sql"] == sql and fields["row_count"] == 1
    assert fields["intent"] == "query" and fields["retries"] == 0
    assert isinstance(fields["latency_ms"], int)

def test_refusal_is_logged_with_its_code(db: Database, requests_log: ListHandler) -> None:
    agent = Agent(db=db, llm=ScriptedModel(messages=iter([])))

    agent.ask("Sửa điểm Toán của tôi thành 10", 32, "student", request_id="req-2")

    fields = requests_log.records[-1].fields
    assert fields["status"] == "denied" and fields["error_code"] == "FORBIDDEN_WRITE"
    assert fields["intent"] == "refused" and fields["sql"] is None

def test_logs_never_contain_configured_secrets(db: Database, requests_log: ListHandler) -> None:
    settings = get_settings()
    agent = Agent(db=db, llm=ScriptedModel(messages=iter([sql_call("SELECT 1"), AIMessage("1")])))
    agent.ask("Câu hỏi thử", 1, "admin", request_id="req-3")

    output = "\n".join(JsonFormatter().format(r) for r in requests_log.records)
    secrets = [
        settings.agent_admin_password.get_secret_value(),
        settings.jwt_secret.get_secret_value() if settings.jwt_secret else None,
        settings.memory_db_password.get_secret_value() if settings.memory_db_password else None,
    ]
    for secret in filter(None, secrets):
        assert secret not in output

def test_tracing_stays_off_without_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    settings = get_settings().model_copy(
        update={"langsmith_tracing": True, "langsmith_api_key": None}
    )
    assert configure_tracing(settings) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"
