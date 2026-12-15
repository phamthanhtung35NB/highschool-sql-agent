"""What each role may query, shared by the validator, the guard and the prompt.

Table lists mirror the GRANTs in db/rls.sql; the database stays the final check.
"""

from __future__ import annotations

from app.config import Role

PUBLIC_TABLES = frozenset(
    {"departments", "subjects", "semesters", "classes", "teaching_assignments", "teachers"}
)
STUDENT_DATA_TABLES = frozenset({"students", "class_students", "scores", "attendance"})
FEE_TABLES = frozenset({"fee_invoices", "payments"})

ROLE_TABLES: dict[Role, frozenset[str]] = {
    "admin": PUBLIC_TABLES | STUDENT_DATA_TABLES | FEE_TABLES,
    "teacher": PUBLIC_TABLES | STUDENT_DATA_TABLES,
    "student": PUBLIC_TABLES | STUDENT_DATA_TABLES | FEE_TABLES,
}

# Every table in the school schema. A name outside this set is a typo (retryable);
# a name inside it but missing from ROLE_TABLES is a permission problem (final).
KNOWN_TABLES = PUBLIC_TABLES | STUDENT_DATA_TABLES | FEE_TABLES | {"users"}

MAX_ROWS = 100
