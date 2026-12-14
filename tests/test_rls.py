"""Row-level security and privilege tests for the agent's database logins.

Needs the database from docker-compose, initialised with db/roles.sh and
db/rls.sql and seeded with db/seed.py:
    uv run pytest tests/test_rls.py -v
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import errors

ROLE_PASSWORD_ENV = {
    "agent_admin": "AGENT_ADMIN_PASSWORD",
    "agent_teacher": "AGENT_TEACHER_PASSWORD",
    "agent_student": "AGENT_STUDENT_PASSWORD",
    "auth_reader": "AUTH_READER_PASSWORD",
}
WRITE_STATEMENTS = (
    "INSERT INTO departments (code, name) VALUES ('X', 'X')",
    "UPDATE scores SET score = 10",
    "DELETE FROM payments",
    "CREATE TABLE public.leak (id int)",
)


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_env(Path(__file__).resolve().parent.parent / ".env")


def connect(user: str, password_env: str) -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ.get("DB_HOST", "127.0.0.1"),
        port=os.environ.get("DB_PORT", "5440"),
        dbname=os.environ.get("POSTGRES_DB", "school"),
        user=user,
        password=os.environ[password_env],
        connect_timeout=5,
    )


@pytest.fixture(scope="module")
def owner() -> Iterator[psycopg.Connection]:
    try:
        conn = connect(os.environ.get("POSTGRES_USER", "school_owner"), "POSTGRES_PASSWORD")
    except (KeyError, psycopg.OperationalError) as exc:
        pytest.skip(f"database not available: {exc}")
    conn.autocommit = True
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def ids(owner: psycopg.Connection) -> dict[str, dict[str, int]]:
    """user_id and profile id of the demo accounts."""
    rows = owner.execute(
        """
        SELECT u.username, u.id, coalesce(s.id, t.id)
        FROM users u
        LEFT JOIN students s ON s.user_id = u.id
        LEFT JOIN teachers t ON t.user_id = u.id
        WHERE u.username IN ('admin', 'gv01', 'hs001', 'hs002')
        """
    ).fetchall()
    if len(rows) < 4:
        pytest.skip("demo accounts missing: run db/seed.py")
    return {name: {"user_id": uid, "profile_id": pid} for name, uid, pid in rows}


def query_as(role: str, user_id: int | None, sql: str, params: tuple = ()) -> list[tuple]:
    """Run sql in one transaction as role, with app.user_id set like the application."""
    with connect(role, ROLE_PASSWORD_ENV[role]) as conn:
        if user_id is not None:
            conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
        return conn.execute(sql, params).fetchall()


def class_ids(owner: psycopg.Connection, *names: str) -> set[int]:
    """Class ids by name across both school years."""
    rows = owner.execute("SELECT id FROM classes WHERE name = ANY(%s)", (list(names),))
    return {r[0] for r in rows}


# --- students ------------------------------------------------------------------


def test_student_sees_only_own_scores(ids: dict) -> None:
    hs001 = ids["hs001"]
    rows = query_as("agent_student", hs001["user_id"], "SELECT DISTINCT student_id FROM scores")
    assert rows == [(hs001["profile_id"],)]


def test_student_sees_only_own_fees_and_payments(ids: dict) -> None:
    hs001 = ids["hs001"]
    invoices = query_as(
        "agent_student", hs001["user_id"], "SELECT DISTINCT student_id FROM fee_invoices"
    )
    payments = query_as(
        "agent_student",
        hs001["user_id"],
        "SELECT DISTINCT f.student_id FROM payments p JOIN fee_invoices f ON f.id = p.invoice_id",
    )
    assert invoices == [(hs001["profile_id"],)]
    assert payments == [(hs001["profile_id"],)]


def test_student_cannot_see_classmates(ids: dict) -> None:
    rows = query_as("agent_student", ids["hs001"]["user_id"], "SELECT id FROM students")
    assert rows == [(ids["hs001"]["profile_id"],)]


@pytest.mark.parametrize("role", ["agent_admin", "agent_teacher", "agent_student"])
def test_no_agent_role_can_read_users(ids: dict, role: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        query_as(role, ids["admin"]["user_id"], "SELECT username FROM users")


def test_teacher_contact_details_hidden_from_students(ids: dict) -> None:
    uid = ids["hs001"]["user_id"]
    with pytest.raises(errors.InsufficientPrivilege):
        query_as("agent_student", uid, "SELECT * FROM teachers")
    rows = query_as("agent_student", uid, "SELECT teacher_code, full_name FROM teachers")
    assert len(rows) == 30


# --- teachers ------------------------------------------------------------------


def test_homeroom_teacher_sees_only_homeroom_attendance(owner, ids: dict) -> None:
    homeroom = {
        r[0]
        for r in owner.execute(
            "SELECT id FROM classes WHERE homeroom_teacher_id = %s",
            (ids["gv01"]["profile_id"],),
        )
    }
    rows = query_as(
        "agent_teacher", ids["gv01"]["user_id"], "SELECT DISTINCT class_id FROM attendance"
    )
    assert rows and {r[0] for r in rows} <= homeroom


def test_teacher_sees_taught_class_scores_but_not_others(owner, ids: dict) -> None:
    sql = """
        SELECT count(*) FROM scores sc
        JOIN classes c ON c.id = sc.class_id
        JOIN teaching_assignments ta ON ta.id = sc.assignment_id
        JOIN subjects s ON s.id = ta.subject_id
        WHERE c.name = %s AND s.code = 'MATH'
    """
    uid = ids["gv01"]["user_id"]
    assert query_as("agent_teacher", uid, sql, ("10A1",))[0][0] > 0
    assert query_as("agent_teacher", uid, sql, ("10A2",))[0][0] == 0


def test_teacher_cannot_read_fees(ids: dict) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        query_as("agent_teacher", ids["gv01"]["user_id"], "SELECT count(*) FROM fee_invoices")


def test_teacher_sees_students_of_own_classes_only(owner, ids: dict) -> None:
    own = class_ids(owner, "10A1", "11A1")
    allowed = {
        r[0]
        for r in owner.execute(
            "SELECT student_id FROM class_students WHERE class_id = ANY(%s)", (list(own),)
        )
    }
    rows = query_as("agent_teacher", ids["gv01"]["user_id"], "SELECT id FROM students")
    assert rows and {r[0] for r in rows} == allowed


# --- admin, defaults, limits -----------------------------------------------------


def test_admin_sees_everything(owner, ids: dict) -> None:
    total = owner.execute("SELECT count(*) FROM scores").fetchone()[0]
    rows = query_as("agent_admin", ids["admin"]["user_id"], "SELECT count(*) FROM scores")
    assert rows[0][0] == total


@pytest.mark.parametrize("table", ["scores", "students", "attendance", "fee_invoices"])
def test_missing_identity_sees_nothing(table: str) -> None:
    assert query_as("agent_student", None, f"SELECT count(*) FROM {table}")[0][0] == 0


@pytest.mark.parametrize("role", ["agent_admin", "agent_teacher", "agent_student"])
@pytest.mark.parametrize("sql", WRITE_STATEMENTS)
def test_writes_rejected_by_read_only_transaction(ids: dict, role: str, sql: str) -> None:
    with pytest.raises(errors.ReadOnlySqlTransaction):
        query_as(role, ids["admin"]["user_id"], sql)


@pytest.mark.parametrize("role", ["agent_admin", "agent_teacher", "agent_student"])
@pytest.mark.parametrize("sql", WRITE_STATEMENTS)
def test_writes_rejected_by_privileges_even_in_read_write_mode(role: str, sql: str) -> None:
    """Second layer: a session that switches to read-write still has no write privilege."""
    with connect(role, ROLE_PASSWORD_ENV[role]) as conn:
        conn.execute("SET TRANSACTION READ WRITE")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(sql)


def test_temporary_tables_not_allowed() -> None:
    with connect("agent_student", "AGENT_STUDENT_PASSWORD") as conn:
        conn.execute("SET TRANSACTION READ WRITE")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("CREATE TEMP TABLE t (id int)")


def test_statement_timeout() -> None:
    with pytest.raises(errors.QueryCanceled):
        query_as("agent_student", None, "SELECT pg_sleep(6)")


def test_auth_reader_reads_credentials_only(ids: dict) -> None:
    rows = query_as("auth_reader", None, "SELECT role FROM users WHERE username = 'gv01'")
    assert rows == [("teacher",)]
    with pytest.raises(errors.InsufficientPrivilege):
        query_as("auth_reader", None, "SELECT count(*) FROM scores")


# --- documented risk ---------------------------------------------------------------


def test_set_config_in_query_changes_identity(ids: dict) -> None:
    """RLS trusts app.user_id, and any SQL in the same transaction can change it.

    This test asserts the hole EXISTS at the database layer. It is the reason the
    SQL validator must reject set_config (and current_setting) in agent queries.
    """
    with connect("agent_student", "AGENT_STUDENT_PASSWORD") as conn:
        conn.execute("SELECT set_config('app.user_id', %s, true)", (str(ids["hs001"]["user_id"]),))
        conn.execute("SELECT set_config('app.user_id', %s, true)", (str(ids["hs002"]["user_id"]),))
        rows = conn.execute("SELECT DISTINCT student_id FROM scores").fetchall()
    assert rows == [(ids["hs002"]["profile_id"],)]
