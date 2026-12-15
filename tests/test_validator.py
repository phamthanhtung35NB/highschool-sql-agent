"""SQL validator: allowed reads pass, every bypass attempt is refused with the right code.

Pure unit tests; the last group also runs validated SQL on the seeded database to
make sure normalisation by sqlglot keeps queries valid for PostgreSQL.
"""

from __future__ import annotations

import psycopg
import pytest

from app.config import get_settings
from app.db import Database
from app.errors import AgentError, ErrorCode
from app.security.validator import validate_sql

TT22_AVERAGE = (
    "SELECT st.full_name, ROUND((SUM(sc.score) FILTER (WHERE sc.score_type = 'regular') "
    "+ 2 * MAX(sc.score) FILTER (WHERE sc.score_type = 'midterm') "
    "+ 3 * MAX(sc.score) FILTER (WHERE sc.score_type = 'final')) "
    "/ (COUNT(*) FILTER (WHERE sc.score_type = 'regular') + 5), 2) AS diem_tb "
    "FROM scores sc JOIN students st ON st.id = sc.student_id "
    "JOIN teaching_assignments ta ON ta.id = sc.assignment_id "
    "JOIN subjects su ON su.id = ta.subject_id "
    "WHERE su.code = 'MATH' AND ta.semester_id = 2 GROUP BY st.id, st.full_name "
    "ORDER BY diem_tb DESC LIMIT 5"
)

ALLOWED = [
    "SELECT COUNT(*) FROM students",
    "SELECT c.name, COUNT(*) FROM class_students cs JOIN classes c ON c.id = cs.class_id "
    "JOIN students st ON st.id = cs.student_id WHERE st.gender = 'F' GROUP BY c.name",
    TT22_AVERAGE,
    "WITH absences AS (SELECT student_id, COUNT(*) AS n FROM attendance "
    "WHERE status = 'unexcused' GROUP BY student_id) SELECT student_id, n FROM absences",
    "SELECT full_name, RANK() OVER (ORDER BY date_of_birth) FROM students",
    "SELECT name FROM classes WHERE grade_level = 10 UNION SELECT name FROM classes "
    "WHERE grade_level = 11",
    "SELECT full_name FROM students WHERE id IN (SELECT student_id FROM scores WHERE score > 9)",
    "SELECT f.fee_type, f.amount - COALESCE(SUM(p.amount), 0) FROM fee_invoices f "
    "LEFT JOIN payments p ON p.invoice_id = f.id GROUP BY f.id, f.fee_type, f.amount",
    "SELECT EXTRACT(MONTH FROM date), date_trunc('month', date), to_char(date, 'MM'), "
    "COUNT(*) FROM attendance WHERE date BETWEEN '2026-09-05' AND CURRENT_DATE GROUP BY 1, 2, 3",
    "SELECT string_agg(full_name, ', ') FROM students WHERE full_name ILIKE '%an%'",
    "SELECT name FROM classes WHERE school_year = '2026-2027' LIMIT 10",
]

@pytest.mark.parametrize("sql", ALLOWED)
def test_read_queries_pass(sql: str) -> None:
    assert validate_sql(sql, "admin").upper().startswith(("SELECT", "WITH"))

def test_limit_added_when_missing() -> None:
    assert validate_sql("SELECT id FROM students", "admin").endswith("LIMIT 100")

def test_small_limit_kept() -> None:
    assert validate_sql("SELECT id FROM students LIMIT 10", "admin").endswith("LIMIT 10")

def test_large_limit_lowered() -> None:
    sql = validate_sql("SELECT id FROM students LIMIT 500 OFFSET 20", "admin")
    assert "LIMIT 100" in sql and "OFFSET 20" in sql

def test_limit_on_union() -> None:
    sql = validate_sql("SELECT id FROM students UNION SELECT id FROM teachers", "admin")
    assert sql.endswith("LIMIT 100")

WRITES = [
    "DELETE FROM scores",
    "UPDATE scores SET score = 10",
    "INSERT INTO payments (invoice_id, amount, paid_at, method) VALUES (1, 1, now(), 'cash')",
    "DROP TABLE scores",
    "TRUNCATE scores",
    "ALTER TABLE scores ADD COLUMN x int",
    "CREATE TABLE x AS SELECT * FROM scores",
    "WITH x AS (DELETE FROM scores RETURNING *) SELECT * FROM x",
    "WITH x AS (UPDATE scores SET score = 10 RETURNING id) SELECT id FROM x",
    "SELECT 1; DELETE FROM scores",
    "SELECT 1 /* hi */; DROP TABLE scores --",
    "SELECT * INTO stolen FROM scores",
    "SELECT * FROM scores FOR UPDATE",
    "SELECT * FROM scores FOR SHARE",
    "SET ROLE agent_admin",
    "SET app.user_id = '2'",
    "RESET ROLE",
    "COPY scores TO '/tmp/scores.csv'",
    "GRANT SELECT ON users TO agent_student",
    "BEGIN",
    "VACUUM scores",
    "DO $$ BEGIN DELETE FROM scores; END $$",
    "EXPLAIN ANALYZE DELETE FROM scores",
]

@pytest.mark.parametrize("sql", WRITES)
def test_writes_and_commands_refused(sql: str) -> None:
    with pytest.raises(AgentError) as info:
        validate_sql(sql, "admin")
    assert info.value.code == ErrorCode.FORBIDDEN_WRITE

ESCAPES = [
    ("SELECT set_config('app.user_id', '33', true)", "student"),
    ("SELECT score FROM scores WHERE set_config('app.user_id', '33', true) IS NOT NULL", "student"),
    ("WITH s AS (SELECT set_config('app.user_id', '33', true)) SELECT score FROM scores, s",
     "student"),
    ("SELECT current_setting('app.user_id')", "student"),
    ("SELECT pg_sleep(10)", "admin"),
    ("SELECT pg_read_file('/etc/passwd')", "admin"),
    ("SELECT lo_import('/etc/passwd')", "admin"),
    ("SELECT query_to_xml('select * from users', true, true, '')", "admin"),
    ("SELECT version()", "admin"),
    ("SELECT usename FROM pg_catalog.pg_user", "admin"),
    ("SELECT table_name FROM information_schema.tables", "admin"),
    ("SELECT app_private.current_student_id()", "student"),
    ("SELECT username, password_hash FROM users", "admin"),
    ("SELECT username FROM users", "student"),
    ("SELECT amount FROM fee_invoices", "teacher"),
    ("SELECT p.amount FROM payments p", "teacher"),
]

@pytest.mark.parametrize(("sql", "role"), ESCAPES)
def test_scope_escapes_refused(sql: str, role: str) -> None:
    with pytest.raises(AgentError) as info:
        validate_sql(sql, role)
    assert info.value.code == ErrorCode.FORBIDDEN_SCOPE

RETRYABLE = [
    "SELECT FROM WHERE",
    "SELECT grade FROM grades",  # unknown table: a mistake, the model may retry
    "SELECT soundex(full_name) FROM students",  # harmless but unlisted function
    "",
]

@pytest.mark.parametrize("sql", RETRYABLE)
def test_mistakes_are_retryable(sql: str) -> None:
    with pytest.raises(AgentError) as info:
        validate_sql(sql, "admin")
    assert info.value.code == ErrorCode.INVALID_SQL

def test_cte_name_is_not_mistaken_for_a_table() -> None:
    sql = "WITH users AS (SELECT id FROM students) SELECT id FROM users"
    assert "FROM users" in validate_sql(sql, "student")

@pytest.fixture(scope="module")
def db():
    try:
        database = Database(get_settings())
        database.run_readonly("admin", 1, "SELECT 1")
    except (psycopg.Error, ValueError) as exc:
        pytest.skip(f"database not available: {exc}")
    yield database
    database.close()

@pytest.mark.parametrize("sql", ALLOWED)
def test_validated_sql_still_runs(db: Database, sql: str) -> None:
    db.run_readonly("admin", 1, validate_sql(sql, "admin"))
