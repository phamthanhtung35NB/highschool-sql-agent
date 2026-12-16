"""SQL validator: the only gate between model-written SQL and the database.

It parses the statement with sqlglot and fails closed: anything it does not
recognise as a plain read is refused. Checks, in order:

1. exactly one statement, and it is a SELECT or a set operation of SELECTs;
2. no write, DDL, locking, SELECT INTO or unparsed command anywhere in the tree,
   including inside CTEs and subqueries;
3. every table is in the role's allowlist and in the public schema;
4. every function is on the allowlist (blocks set_config, pg_*, dblink...);
5. the outermost LIMIT is at most MAX_ROWS (added when missing).
"""

from __future__ import annotations

import logging
import re

import sqlglot
from langsmith import traceable
from sqlglot import exp
from sqlglot.errors import ParseError

from app.config import Role
from app.errors import AgentError, ErrorCode
from app.security.policy import KNOWN_TABLES, MAX_ROWS, ROLE_TABLES

# sqlglot logs a warning for every statement it cannot parse fully; we refuse those anyway.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

_READ_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)

_WRITE_NODES = tuple(
    node
    for name in (
        "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "AlterTable",
        "TruncateTable", "Copy", "Grant", "Revoke", "Into", "Lock", "Command", "Set",
        "Transaction", "Commit", "Rollback", "Use", "Pragma", "LoadData",
    )  # fmt: skip
    if isinstance(node := getattr(exp, name, None), type)
)

# Calls the model may use. Parsed once with the installed sqlglot, so the allowlist
# holds exactly the expression classes (or anonymous names) these calls produce.
_ALLOWED_CALLS = """
    count(x) sum(x) avg(x) min(x) max(x) string_agg(x, ',') array_agg(x)
    bool_and(x) bool_or(x) stddev(x) variance(x)
    row_number() rank() dense_rank() ntile(4) lag(x) lead(x) percent_rank() cume_dist()
    round(x, 2) floor(x) ceil(x) abs(x) greatest(x, y) least(x, y) nullif(x, y)
    coalesce(x, y) mod(x, y)
    lower(x) upper(x) concat(x, y) concat_ws(',', x) trim(x) length(x) substring(x, 1, 2)
    replace(x, 'a', 'b') left(x, 2) right(x, 2) split_part(x, ' ', 1) position('a' in x)
    initcap(x)
    extract(year from x) date_part('year', x) date_trunc('month', x) current_date now()
    age(x) to_char(x, 'YYYY') make_date(2026, 1, 1)
    cast(x as int) x::text
""".split()
_ALLOWED_EXPRESSIONS = ("CASE WHEN x THEN 1 ELSE 0 END", "current_date", "current_timestamp")

# Function names that are an attempt to break out, not a mistake: refuse for good.
_DANGEROUS_FUNCTION = re.compile(
    r"^(set_config|current_setting|pg_\w+|lo_\w+|dblink\w*|query_to_xml\w*|current_?version|"
    r"table_to_xml\w*|cursor_to_xml\w*|txid_\w+|has_\w+_privilege|version|"
    r"inet_\w+|current_user|session_user|current_role|current_database|current_schema\w*)$",
    re.IGNORECASE,
)

def _allowed_functions() -> tuple[frozenset[type], frozenset[str]]:
    classes: set[type] = set()
    names: set[str] = set()
    calls = re.findall(r"\S+\(.*?\)(?=\s|$)|\S+::\w+", " ".join(_ALLOWED_CALLS))
    for call in [*calls, *_ALLOWED_EXPRESSIONS]:
        tree = sqlglot.parse_one(f"SELECT {call} FROM t", read="postgres")
        for node in tree.find_all(exp.Func):
            if isinstance(node, exp.Anonymous):
                names.add(node.name.lower())
            else:
                classes.add(type(node))
    return frozenset(classes), frozenset(names)

ALLOWED_FUNCTION_CLASSES, ALLOWED_FUNCTION_NAMES = _allowed_functions()

def _function_name(node: exp.Func) -> str:
    return node.name if isinstance(node, exp.Anonymous) else node.sql_name().lower()

def _check_tables(tree: exp.Expression, role: Role) -> None:
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    allowed = ROLE_TABLES[role]
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        schema = (table.db or "").lower()
        if schema and schema != "public":
            raise AgentError(
                ErrorCode.FORBIDDEN_SCOPE, detail=f"schema {schema} is not allowed"
            )
        if not schema and name in cte_names:
            continue
        if not name:
            raise AgentError(ErrorCode.INVALID_SQL, detail="unsupported FROM item")
        if name not in KNOWN_TABLES:
            raise AgentError(ErrorCode.INVALID_SQL, detail=f'relation "{name}" does not exist')
        if name not in allowed:
            raise AgentError(
                ErrorCode.FORBIDDEN_SCOPE, detail=f"table {name} is not allowed for role {role}"
            )

def _check_functions(tree: exp.Expression) -> None:
    for node in tree.find_all(exp.Func):
        if isinstance(node, exp.Connector):
            continue  # AND / OR are modelled as functions by sqlglot
        if isinstance(node.parent, exp.Dot):
            # schema.function(): only public built-ins are callable, never app_private.*
            raise AgentError(
                ErrorCode.FORBIDDEN_SCOPE, detail="schema-qualified function calls are not allowed"
            )
        if isinstance(node, exp.Anonymous):
            if node.name.lower() in ALLOWED_FUNCTION_NAMES:
                continue
        elif type(node) in ALLOWED_FUNCTION_CLASSES:
            continue
        name = _function_name(node)
        if _DANGEROUS_FUNCTION.match(name):
            raise AgentError(ErrorCode.FORBIDDEN_SCOPE, detail=f"function {name} is not allowed")
        raise AgentError(
            ErrorCode.INVALID_SQL,
            detail=f"function {name} is not allowed; use standard aggregate, string, "
            "date or math functions",
        )

def _enforce_limit(tree: exp.Expression) -> None:
    limit = tree.args.get("limit")
    value = limit.expression if isinstance(limit, exp.Limit) else None
    if isinstance(value, exp.Literal) and value.is_int and int(value.this) <= MAX_ROWS:
        return
    tree.set("limit", exp.Limit(expression=exp.Literal.number(MAX_ROWS)))

@traceable(run_type="parser", name="validate_sql")
def validate_sql(sql: str, role: Role) -> str:
    """Return the SQL to run (normalised, with a LIMIT) or raise AgentError."""
    if role not in ROLE_TABLES:
        raise AgentError(ErrorCode.FORBIDDEN_SCOPE, detail=f"unknown role {role}")
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except ParseError as exc:
        raise AgentError(ErrorCode.INVALID_SQL, detail=f"syntax error: {exc}") from exc
    if not statements:
        raise AgentError(ErrorCode.INVALID_SQL, detail="empty query")

    # Writes are checked before the statement count, so "SELECT 1; DROP ..." is
    # reported as the write attempt it is.
    for statement in statements:
        for node in statement.walk():
            if isinstance(node, _WRITE_NODES):
                kind = type(node).__name__.upper()
                raise AgentError(
                    ErrorCode.FORBIDDEN_WRITE, detail=f"only SELECT is allowed, found {kind}"
                )
    if len(statements) > 1:
        raise AgentError(ErrorCode.INVALID_SQL, detail="only one statement is allowed")

    tree = statements[0]
    if not isinstance(tree, _READ_ROOTS):
        raise AgentError(
            ErrorCode.FORBIDDEN_WRITE, detail=f"only SELECT is allowed, got {tree.key.upper()}"
        )
    _check_tables(tree, role)
    _check_functions(tree)
    _enforce_limit(tree)
    return tree.sql(dialect="postgres")
