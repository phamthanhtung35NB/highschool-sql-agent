"""Who is asking and when: facts the prompt needs before any tool call.

Queries run through the caller's own role login, so row-level security limits
them to the caller's own profile.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.agent.models import Profile
from app.config import Role
from app.db import Database

_SEMESTERS_SQL = """
    SELECT id, school_year, term, start_date, end_date FROM semesters
    ORDER BY start_date
"""

_STUDENT_SQL = """
    SELECT s.id, s.student_code, s.full_name, c.name, c.id
    FROM students s
    LEFT JOIN class_students cs ON cs.student_id = s.id AND cs.school_year = %s
    LEFT JOIN classes c ON c.id = cs.class_id
    WHERE s.id = app_private.current_student_id()
"""

_TEACHER_SQL = """
    SELECT id, teacher_code, full_name FROM teachers
    WHERE id = app_private.current_teacher_id()
"""

_HOMEROOM_SQL = """
    SELECT name, id FROM classes WHERE homeroom_teacher_id = %s AND school_year = %s
"""

_TEACHING_SQL = """
    SELECT DISTINCT c.name, su.name, c.id
    FROM teaching_assignments ta
    JOIN classes c ON c.id = ta.class_id
    JOIN subjects su ON su.id = ta.subject_id
    WHERE ta.teacher_id = %s AND ta.school_year = %s
    ORDER BY 1, 2
"""


# Every year, for the guard: which classes the teacher may ask about, and which subjects.
_HOMEROOM_ALL_SQL = "SELECT name, school_year FROM classes WHERE homeroom_teacher_id = %s"
_TAUGHT_ALL_SQL = """
    SELECT c.name, c.school_year, su.code
    FROM teaching_assignments ta
    JOIN classes c ON c.id = ta.class_id
    JOIN subjects su ON su.id = ta.subject_id
    WHERE ta.teacher_id = %s
"""

def teacher_scope(db: Database, role: Role, user_id: int, teacher_id: int) -> dict[str, Any]:
    """Classes a teacher heads or teaches, per school year (JSON-friendly)."""
    homeroom: dict[str, list[str]] = {}
    for name, year in db.run_readonly(role, user_id, _HOMEROOM_ALL_SQL, (teacher_id,)).rows:
        homeroom.setdefault(year, []).append(name)
    taught: dict[str, dict[str, list[str]]] = {}
    rows = db.run_readonly(role, user_id, _TAUGHT_ALL_SQL, (teacher_id,), max_rows=1000).rows
    for name, year, subject in rows:
        subjects = taught.setdefault(year, {}).setdefault(name, [])
        if subject not in subjects:
            subjects.append(subject)
    return {"homeroom": homeroom, "taught": taught}

def previous_school_year(school_year: str) -> str:
    start = int(school_year.split("-")[0])
    return f"{start - 1}-{start}"


def semester_facts(rows: list[list[Any]], today: date) -> dict[str, Any]:
    """Current semester (the latest one already started) and a listing with ids.

    Small models pick the wrong year or term when they have to derive it, so the
    prompt names every semester id and marks the current one explicitly.
    """
    started = [r for r in rows if date.fromisoformat(str(r[3])) <= today]
    current = started[-1] if started else (rows[0] if rows else None)
    facts: dict[str, Any] = {"semester_lines": "", "current_semester_id": None}
    if current is None:
        facts.update(school_year=None, previous_school_year=None, semester="không rõ học kỳ")
        return facts
    sem_id, year, term, start, end = current
    in_progress = date.fromisoformat(str(end)) >= today
    facts.update(
        school_year=year,
        previous_school_year=previous_school_year(year),
        current_semester_id=sem_id,
        current_start=str(start),
        current_end=str(end),
        semester=(
            f"học kỳ {term} năm học {year} ({start} → {end})"
            if in_progress
            else f"đang nghỉ, học kỳ gần nhất là học kỳ {term} năm học {year}"
        ),
    )
    lines = []
    for r_id, r_year, r_term, r_start, r_end in rows:
        if r_id == sem_id:
            mark = "  ← HỌC KỲ NÀY" if in_progress else "  ← học kỳ gần nhất"
        elif date.fromisoformat(str(r_start)) > today:
            mark = "  (chưa bắt đầu, chưa có dữ liệu)"
        else:
            mark = ""
        lines.append(f"- id={r_id}: học kỳ {r_term} năm học {r_year} ({r_start} → {r_end}){mark}")
        if r_year == facts["previous_school_year"] and r_term == 2:
            facts["previous_year_term2_id"] = r_id
    facts["semester_lines"] = "\n".join(lines)
    facts.setdefault("previous_year_term2_id", sem_id)
    return facts

def load_profile(db: Database, role: Role, user_id: int) -> Profile:
    today = date.today()
    rows = db.run_readonly(role, user_id, _SEMESTERS_SQL).rows
    profile: dict[str, Any] = {"today": today.isoformat(), **semester_facts(rows, today)}
    year = profile["school_year"]

    if role == "admin":
        profile["who"] = "Ban giám hiệu (quản trị viên), được xem toàn bộ dữ liệu của trường."
    elif role == "student":
        rows = db.run_readonly(role, user_id, _STUDENT_SQL, (year,)).rows
        if rows:
            sid, code, name, class_name, class_id = rows[0]
            profile.update(student_id=sid, code=code, name=name, class_name=class_name)
            in_class = "chưa xếp lớp"
            if class_name:
                in_class = f"lớp {class_name} (classes.id = {class_id})"
            profile["who"] = (
                f"Học sinh {name} (mã {code}, students.id = {sid}), {in_class} năm học {year}. "
                f"Chỉ được xem dữ liệu của chính mình: lọc st.id = {sid} hoặc student_id = {sid}."
            )
    elif role == "teacher":
        rows = db.run_readonly(role, user_id, _TEACHER_SQL).rows
        if rows:
            tid, code, name = rows[0]
            homeroom = [
                f"{name} (classes.id = {cid})"
                for name, cid in db.run_readonly(role, user_id, _HOMEROOM_SQL, (tid, year)).rows
            ]
            teaching = db.run_readonly(role, user_id, _TEACHING_SQL, (tid, year)).rows
            profile.update(
                teacher_id=tid,
                code=code,
                name=name,
                homeroom=homeroom,
                teaching=[f"{c} - {s} (classes.id = {cid})" for c, s, cid in teaching],
                scope=teacher_scope(db, role, user_id, tid),
            )
            profile["who"] = (
                f"Giáo viên {name} (mã {code}, teachers.id = {tid}). "
                f"Chủ nhiệm năm {year}: {', '.join(homeroom) or 'không'}. "
                f"Đang dạy năm {year}: {', '.join(profile['teaching']) or 'không'}. "
                "Chỉ được xem học sinh, điểm của lớp mình dạy hoặc chủ nhiệm; "
                "chuyên cần của lớp chủ nhiệm; không xem được khoản thu."
            )
    profile.setdefault("who", f"Người dùng vai trò {role}.")
    return Profile(**profile)
