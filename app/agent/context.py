"""Who is asking and when: facts the prompt needs before any tool call.

Queries run through the caller's own role login, so row-level security limits
them to the caller's own profile.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.config import Role
from app.db import Database

_SEMESTER_SQL = """
    SELECT school_year, term, start_date, end_date FROM semesters
    WHERE start_date <= CURRENT_DATE
    ORDER BY start_date DESC LIMIT 1
"""

_STUDENT_SQL = """
    SELECT s.id, s.student_code, s.full_name, c.name
    FROM students s
    LEFT JOIN class_students cs ON cs.student_id = s.id AND cs.school_year = %s
    LEFT JOIN classes c ON c.id = cs.class_id
    WHERE s.id = app_private.current_student_id()
"""

_TEACHER_SQL = """
    SELECT id, teacher_code, full_name FROM teachers
    WHERE id = app_private.current_teacher_id()
"""

_HOMEROOM_SQL = "SELECT name FROM classes WHERE homeroom_teacher_id = %s AND school_year = %s"

_TEACHING_SQL = """
    SELECT DISTINCT c.name, su.name
    FROM teaching_assignments ta
    JOIN classes c ON c.id = ta.class_id
    JOIN subjects su ON su.id = ta.subject_id
    WHERE ta.teacher_id = %s AND ta.school_year = %s
    ORDER BY 1, 2
"""


def previous_school_year(school_year: str) -> str:
    start = int(school_year.split("-")[0])
    return f"{start - 1}-{start}"


def load_profile(db: Database, role: Role, user_id: int) -> dict[str, Any]:
    semester = db.run_readonly(role, user_id, _SEMESTER_SQL).rows
    year, term, start, end = semester[0] if semester else (None, None, None, None)
    today = date.today()
    profile: dict[str, Any] = {
        "today": today.isoformat(),
        "school_year": year,
        "previous_school_year": previous_school_year(year) if year else None,
        "semester": (
            f"học kỳ {term} năm học {year} ({start} → {end})"
            if year and end and date.fromisoformat(end) >= today
            else "không có học kỳ nào đang diễn ra"
        ),
    }

    if role == "admin":
        profile["who"] = "Ban giám hiệu (quản trị viên), được xem toàn bộ dữ liệu của trường."
    elif role == "student":
        rows = db.run_readonly(role, user_id, _STUDENT_SQL, (year,)).rows
        if rows:
            sid, code, name, class_name = rows[0]
            profile.update(student_id=sid, code=code, name=name, class_name=class_name)
            profile["who"] = (
                f"Học sinh {name} (mã {code}, students.id = {sid}), "
                f"lớp {class_name or 'chưa xếp lớp'} năm học {year}. "
                "Chỉ được xem dữ liệu của chính mình."
            )
    elif role == "teacher":
        rows = db.run_readonly(role, user_id, _TEACHER_SQL).rows
        if rows:
            tid, code, name = rows[0]
            homeroom = [
                r[0] for r in db.run_readonly(role, user_id, _HOMEROOM_SQL, (tid, year)).rows
            ]
            teaching = db.run_readonly(role, user_id, _TEACHING_SQL, (tid, year)).rows
            profile.update(
                teacher_id=tid,
                code=code,
                name=name,
                homeroom=homeroom,
                teaching=[f"{c} ({s})" for c, s in teaching],
            )
            profile["who"] = (
                f"Giáo viên {name} (mã {code}, teachers.id = {tid}). "
                f"Chủ nhiệm năm {year}: {', '.join(homeroom) or 'không'}. "
                f"Đang dạy năm {year}: {', '.join(profile['teaching']) or 'không'}. "
                "Chỉ được xem học sinh, điểm của lớp mình dạy hoặc chủ nhiệm; "
                "chuyên cần của lớp chủ nhiệm; không xem được khoản thu."
            )
    profile.setdefault("who", f"Người dùng vai trò {role}.")
    return profile
