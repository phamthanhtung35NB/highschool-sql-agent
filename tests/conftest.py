"""Test-wide settings: no LangSmith traces, no log file, and a separate memory schema.

Environment variables override .env, and must be set before settings are first read.
Sessions and checkpoints written by tests go to the `test_memory` schema, which is
dropped after the run, so the session list in the UI only shows real conversations.
"""

import os
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LOG_FILE"] = ""
os.environ["MEMORY_DB_SCHEMA"] = "test_memory"

def _drop_test_schema() -> None:
    from app.config import get_settings

    settings = get_settings()
    try:
        with psycopg.connect(settings.memory_conninfo(), autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(settings.memory_db_schema)
                )
            )
    except (psycopg.Error, RuntimeError):
        pass  # no memory database: the tests that need it are skipped anyway

@pytest.fixture(scope="session", autouse=True)
def clean_memory_schema() -> Iterator[None]:
    _drop_test_schema()  # leftovers from an interrupted run
    yield
    _drop_test_schema()
