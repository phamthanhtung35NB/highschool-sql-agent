"""Tools the LLM can call: schema discovery and SQL execution.

Identity (user_id, role) is read from the run config, never from tool arguments,
so the model cannot choose whose data it reads. Every query runs through the
caller's role login, so the database decides which tables, columns and rows
are visible.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool

from app.agent.schema_select import SchemaIndex
from app.agent.trace import EVENT_DB, EVENT_VALIDATOR, emit
from app.config import Role
from app.db import Database
from app.errors import AgentError, ErrorCode
from app.security.validator import validate_sql

_TABLES_SQL = """
    SELECT c.relname, coalesce(obj_description(c.oid, 'pg_class'), '')
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r'
      AND has_any_column_privilege(c.oid, 'SELECT')
    ORDER BY c.relname
"""

# information_schema.columns only lists columns the current login may read.
_COLUMNS_SQL = """
    SELECT c.table_name, c.column_name, c.data_type, c.is_nullable = 'YES',
           coalesce(col_description(format('public.%%I', c.table_name)::regclass,
                                    c.ordinal_position), '')
    FROM information_schema.columns c
    WHERE c.table_schema = 'public' AND c.table_name = ANY(%s)
    ORDER BY c.table_name, c.ordinal_position
"""

_CONSTRAINTS_SQL = """
    SELECT conrelid::regclass::text, contype, pg_get_constraintdef(oid)
    FROM pg_constraint
    WHERE connamespace = 'public'::regnamespace AND conrelid::regclass::text = ANY(%s)
    ORDER BY 1, contype
"""

# All column names, including ones the login cannot read (pg_attribute is public).
_ALL_COLUMNS_SQL = """
    SELECT attrelid::regclass::text, attname
    FROM pg_attribute
    WHERE attrelid = ANY(%s::regclass[]) AND attnum > 0 AND NOT attisdropped
"""

# Tables up to this size have their text values indexed for schema selection.
LOOKUP_MAX_ROWS = 200

_ENUM_CHECK = re.compile(r"\(\(?(\w+)\s*=\s*ANY\s*\(ARRAY\[(.+?)\]\)\)")
_QUOTED = re.compile(r"'([^']*)'::")


def identity(config: RunnableConfig) -> tuple[Role, int]:
    configurable = config.get("configurable", {})
    try:
        return configurable["role"], int(configurable["user_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AgentError(ErrorCode.FORBIDDEN_SCOPE, detail="missing caller identity") from exc


class SchemaCatalog:
    """Schema as seen by each role. Same for every user of a role, so cached per role."""

    def __init__(self, db: Database):
        self.db = db
        self._tables: dict[Role, dict[str, str]] = {}
        self._overview: dict[Role, str] = {}
        self._lines: dict[Role, dict[str, str]] = {}
        self._index: dict[Role, SchemaIndex] = {}

    def tables(self, role: Role, user_id: int) -> dict[str, str]:
        if role not in self._tables:
            result = self.db.run_readonly(role, user_id, _TABLES_SQL)
            self._tables[role] = {name: comment for name, comment in result.rows}
        return self._tables[role]

    def _columns(self, role: Role, user_id: int, names: list[str]) -> dict[str, list[list]]:
        result = self.db.run_readonly(role, user_id, _COLUMNS_SQL, (names,), max_rows=1000)
        columns: dict[str, list[list]] = {}
        for table, *rest in result.rows:
            columns.setdefault(table, []).append(rest)
        return columns

    def _constraints(self, role: Role, user_id: int, names: list[str]) -> dict[str, list[str]]:
        """Constraint definitions, minus those that mention columns hidden from the role."""
        visible = {
            table: {col[0] for col in cols}
            for table, cols in self._columns(role, user_id, names).items()
        }
        hidden: dict[str, set[str]] = {}
        all_columns = self.db.run_readonly(role, user_id, _ALL_COLUMNS_SQL, (names,), max_rows=1000)
        for table, column in all_columns.rows:
            if column not in visible.get(table, set()):
                hidden.setdefault(table, set()).add(column)
        result = self.db.run_readonly(role, user_id, _CONSTRAINTS_SQL, (names,), max_rows=1000)
        constraints: dict[str, list[str]] = {}
        for table, _kind, definition in result.rows:
            words = set(re.findall(r"\w+", definition))
            if not words & hidden.get(table, set()):
                constraints.setdefault(table, []).append(definition)
        return constraints

    @staticmethod
    def enum_values(definitions: list[str]) -> dict[str, list[str]]:
        """Allowed text values per column, from CHECK (col = ANY (ARRAY[...]))."""
        values = {}
        for definition in definitions:
            for column, items in _ENUM_CHECK.findall(definition):
                quoted = _QUOTED.findall(items)
                if quoted:
                    values[column] = quoted
        return values

    def describe(self, role: Role, user_id: int, names: list[str]) -> str:
        visible = self.tables(role, user_id)
        wanted = [n for n in names if n in visible]
        unknown = [n for n in names if n not in visible]
        columns = self._columns(role, user_id, wanted)
        constraints = self._constraints(role, user_id, wanted)
        parts = []
        for name in wanted:
            lines = [f"TABLE {name}: {visible[name]}"]
            for column, data_type, nullable, comment in columns.get(name, []):
                null = "" if nullable else " NOT NULL"
                note = f" -- {comment}" if comment else ""
                lines.append(f"  {column} {data_type}{null}{note}")
            for definition in constraints.get(name, []):
                lines.append(f"  {definition}")
            parts.append("\n".join(lines))
        if unknown:
            parts.append(f"Không có quyền xem hoặc không tồn tại: {', '.join(unknown)}")
        return "\n\n".join(parts)

    def index(self, role: Role, user_id: int) -> SchemaIndex:
        """Search index over the tables the role can read (see schema_select)."""
        if role not in self._index:
            tables = self.tables(role, user_id)
            names = list(tables)
            columns = self._columns(role, user_id, names)
            self._index[role] = SchemaIndex.build(
                tables,
                columns,
                self._constraints(role, user_id, names),
                self._lookup_values(role, user_id, columns),
            )
        return self._index[role]

    def _lookup_values(
        self, role: Role, user_id: int, columns: dict[str, list[list]]
    ) -> dict[str, list[str]]:
        """Distinct text values of small tables (subject, class, department names...).

        Users name these in questions ("môn Toán", "lớp 11A2"); indexing them lets the
        question find the table. Read with the role's own login, so RLS still applies.
        Large tables (students, scores...) are skipped: their values are data, not names.
        """
        values: dict[str, list[str]] = {}
        for table, cols in columns.items():
            text_columns = [c[0] for c in cols if c[1] in ("text", "character varying")]
            if not text_columns:
                continue
            count = self.db.run_readonly(role, user_id, f'SELECT count(*) FROM "{table}"')
            if count.rows[0][0] > LOOKUP_MAX_ROWS:
                continue
            picks = ", ".join(f'"{c}"::text' for c in text_columns)
            rows = self.db.run_readonly(
                role, user_id, f'SELECT {picks} FROM "{table}"', max_rows=LOOKUP_MAX_ROWS
            ).rows
            values[table] = sorted({str(v) for row in rows for v in row if v})
        return values

    def table_lines(self, role: Role, user_id: int) -> dict[str, str]:
        """Overview line per visible table, keyed by table name."""
        self.overview(role, user_id)
        return self._lines[role]

    def overview(self, role: Role, user_id: int) -> str:
        """One line per visible table: columns, with allowed values for enum columns."""
        if role not in self._overview:
            names = list(self.tables(role, user_id))
            columns = self._columns(role, user_id, names)
            constraints = self._constraints(role, user_id, names)
            lines = []
            for name in names:
                enums = self.enum_values(constraints.get(name, []))
                cols = []
                for column, *_ in columns.get(name, []):
                    allowed = enums.get(column)
                    cols.append(f"{column}[{'|'.join(allowed)}]" if allowed else column)
                lines.append(f"- {name}({', '.join(cols)})")
            self._lines[role] = {name: line for name, line in zip(names, lines, strict=True)}
            self._overview[role] = "\n".join(lines)
        return self._overview[role]


_MISSING_COLUMN = re.compile(r'column "?(?:\w+\.)?(\w+)"? does not exist')
_TABLE_REF = re.compile(r"\b(?:from|join)\s+([a-z_][a-z0-9_]*)", re.IGNORECASE)

def with_column_hint(exc: AgentError, sql: str, table_lines: dict[str, str]) -> AgentError:
    """Add the real columns of the referenced tables to an unknown-column error.

    Small models keep guessing the same missing column (e.g. students.grade); showing
    the actual columns next to the error lets them correct it on the next attempt.
    """
    if exc.code != ErrorCode.INVALID_SQL or "does not exist" not in (exc.detail or ""):
        return exc
    tables = dict.fromkeys(name.lower() for name in _TABLE_REF.findall(sql))
    lines = [table_lines[name] for name in tables if name in table_lines]
    hint = ["Các cột thật sự có của các bảng trong câu SQL:", *lines] if lines else []
    missing = _MISSING_COLUMN.search(exc.detail or "")
    if missing:
        column = missing.group(1).lower()
        owners = [
            name
            for name, line in table_lines.items()
            if re.search(rf"[(,]\s*{re.escape(column)}\b", line)
        ]
        if owners:
            hint.append(f"Cột {column} chỉ có ở bảng: {', '.join(owners)} (cần JOIN bảng đó).")
    if not hint:
        return exc
    return AgentError(exc.code, exc.message, "\n".join([exc.detail or "", *hint]))

def _elapsed(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)

def _failure(exc: AgentError, started: float, **detail: Any) -> dict[str, Any]:
    return {"ms": _elapsed(started), "error": str(exc.code), "detail": exc.detail, **detail}

def make_tools(db: Database, catalog: SchemaCatalog) -> list[BaseTool]:
    @tool
    def list_tables(config: RunnableConfig) -> str:
        """Liệt kê các bảng bạn được phép truy vấn, kèm mô tả ngắn."""
        role, user_id = identity(config)
        tables = catalog.tables(role, user_id)
        return "\n".join(f"- {name}: {comment}" for name, comment in tables.items())

    @tool
    def get_table_schema(tables: list[str], config: RunnableConfig) -> str:
        """Xem cột, kiểu dữ liệu, mô tả và ràng buộc (giá trị hợp lệ) của các bảng."""
        role, user_id = identity(config)
        return catalog.describe(role, user_id, tables)

    @tool
    def run_sql_query(sql: str, config: RunnableConfig) -> str:
        """Chạy một câu SELECT (PostgreSQL) và trả kết quả dạng JSON (tối đa 100 dòng).

        Câu SQL được kiểm tra bởi validator trước khi chạy; không có đường nào khác.
        """
        role, user_id = identity(config)
        started = time.perf_counter()
        try:
            safe_sql = validate_sql(sql, role)
        except AgentError as exc:
            emit(EVENT_VALIDATOR, _failure(exc, started, sql=sql), config)
            raise with_column_hint(exc, sql, catalog.table_lines(role, user_id)) from exc
        emit(EVENT_VALIDATOR, {"ms": _elapsed(started), "sql": safe_sql}, config)
        started = time.perf_counter()
        try:
            result = db.run_readonly(role, user_id, safe_sql)
        except AgentError as exc:
            emit(EVENT_DB, _failure(exc, started), config)
            raise with_column_hint(exc, sql, catalog.table_lines(role, user_id)) from exc
        emit(
            EVENT_DB,
            {
                "ms": _elapsed(started),
                "rows": len(result.rows),
                "columns": len(result.columns),
                "truncated": result.truncated,
            },
            config,
        )
        payload: dict[str, Any] = result.to_dict()
        return json.dumps(payload, ensure_ascii=False, default=str)

    return [list_tables, get_table_schema, run_sql_query]
