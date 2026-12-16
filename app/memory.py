"""Conversation memory in the agent_memory database.

One connection pool serves both the LangGraph checkpointer (full graph state per
thread, thread_id = session id) and the session tables used by the API.
"""

from __future__ import annotations

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import Settings


def open_memory_pool(settings: Settings) -> ConnectionPool:
    # Settings required by PostgresSaver: autocommit, no prepared statements, dict rows.
    pool = ConnectionPool(
        settings.memory_conninfo(),
        min_size=1,
        max_size=8,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=True,
    )
    if settings.memory_db_schema != "public":
        # memory_owner owns the database, so it may create the schema.
        create = sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(
            sql.Identifier(settings.memory_db_schema)
        )
        with pool.connection() as conn:
            conn.execute(create)
    return pool

def build_checkpointer(pool: ConnectionPool) -> PostgresSaver:
    saver = PostgresSaver(pool)
    saver.setup()  # creates or migrates the checkpoint tables; safe to repeat
    return saver
