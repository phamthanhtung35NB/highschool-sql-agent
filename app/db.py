"""Read-only access to the school database through the agent's per-role logins.

Every query runs in its own read-only transaction that first sets app.user_id,
which the row-level security policies use to identify the caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

import psycopg
from langsmith import traceable
from psycopg import errors
from psycopg_pool import ConnectionPool

from app.config import Role, Settings
from app.errors import AgentError, ErrorCode


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "columns": self.columns,
            "rows": self.rows,
            "row_count": len(self.rows),
            "truncated": self.truncated,
        }


def _plain(value: Any) -> Any:
    """Convert database values to JSON-friendly Python values."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return value


def map_error(exc: psycopg.Error) -> AgentError:
    """Translate a database error into an agent error code."""
    detail = exc.diag.message_primary or str(exc)
    if isinstance(exc, errors.QueryCanceled):
        return AgentError(ErrorCode.QUERY_TIMEOUT, detail=detail)
    if isinstance(exc, errors.InsufficientPrivilege):
        return AgentError(ErrorCode.FORBIDDEN_SCOPE, detail=detail)
    if isinstance(exc, errors.ReadOnlySqlTransaction):
        return AgentError(ErrorCode.FORBIDDEN_WRITE, detail=detail)
    if isinstance(exc, psycopg.ProgrammingError | psycopg.DataError):
        # Syntax errors, unknown columns or tables, type mismatches: fixable by the LLM.
        hint = exc.diag.message_hint
        return AgentError(ErrorCode.INVALID_SQL, detail=f"{detail} {hint}" if hint else detail)
    raise exc


def _trace_result(result: Any) -> dict[str, Any]:
    """What a trace shows of a query result: its shape, not the rows."""
    if isinstance(result, QueryResult):
        return {"columns": result.columns, "rows": len(result.rows), "truncated": result.truncated}
    return {"output": str(result)[:200]}


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._pools: dict[Role, ConnectionPool] = {}

    def _pool(self, role: Role) -> ConnectionPool:
        if role not in self._pools:
            user, password = self.settings.db_login(role)
            self._pools[role] = ConnectionPool(
                self.settings.conninfo(user, password),
                min_size=1,
                max_size=4,
                open=True,
                name=f"pool-{role}",
            )
        return self._pools[role]

    @traceable(
        run_type="tool",
        name="postgres",
        process_inputs=lambda i: {k: i.get(k) for k in ("role", "user_id", "sql", "params")},
        process_outputs=_trace_result,
    )
    def run_readonly(
        self,
        role: Role,
        user_id: int,
        sql: str,
        params: tuple | dict | None = None,
        max_rows: int | None = None,
    ) -> QueryResult:
        limit = max_rows or self.settings.max_rows
        try:
            with self._pool(role).connection() as conn, conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
                cur = conn.execute(sql, params)
                if cur.description is None:
                    return QueryResult([], [], False)
                columns = [c.name for c in cur.description]
                rows = cur.fetchmany(limit + 1)
        except psycopg.Error as exc:
            raise map_error(exc) from exc
        return QueryResult(
            columns=columns,
            rows=[[_plain(v) for v in row] for row in rows[:limit]],
            truncated=len(rows) > limit,
        )

    def close(self) -> None:
        for pool in self._pools.values():
            pool.close()
        self._pools.clear()
