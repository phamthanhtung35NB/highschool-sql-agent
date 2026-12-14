"""Seed the school database with deterministic fake data.

Usage:
    uv run python db/seed.py

The script truncates every table and inserts the same data on every run:
random generators use a fixed seed and "today" is the constant AS_OF, not the
date the script runs. Connection settings come from the environment or .env.
"""

from __future__ import annotations

import math
import os
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import bcrypt
import psycopg
from faker import Faker

SEED = 42
AS_OF = date(2026, 12, 12)  # "today" for generated data
TZ = ZoneInfo("Asia/Ho_Chi_Minh")

PREVIOUS_YEAR = "2025-2026"
CURRENT_YEAR = "2026-2027"
GRADES = (10, 11, 12)
SECTIONS = ("A1", "A2", "A3", "A4")
CLASS_SIZE = 35

TABLES = tuple(
    "payments fee_invoices attendance scores teaching_assignments class_students classes"
    " semesters subjects students teachers departments users".split()
)

DEPARTMENTS = (
    ("TOAN_TIN", "Tổ Toán - Tin"),
    ("NGU_VAN", "Tổ Ngữ văn"),
    ("NGOAI_NGU", "Tổ Ngoại ngữ"),
    ("KHTN", "Tổ Khoa học tự nhiên"),
    ("KHXH", "Tổ Khoa học xã hội"),
)

# code, name, department, regular scores per semester, difficulty offset
SUBJECTS = (
    ("MATH", "Toán", "TOAN_TIN", 4, -0.3),
    ("IT", "Tin học", "TOAN_TIN", 3, 0.4),
    ("LIT", "Ngữ văn", "NGU_VAN", 4, -0.1),
    ("ENG", "Tiếng Anh", "NGOAI_NGU", 4, 0.0),
    ("PHY", "Vật lý", "KHTN", 3, -0.2),
    ("CHEM", "Hóa học", "KHTN", 3, -0.3),
    ("BIO", "Sinh học", "KHTN", 3, 0.1),
    ("HIS", "Lịch sử", "KHXH", 3, 0.2),
    ("GEO", "Địa lý", "KHXH", 3, 0.3),
    ("ECOLAW", "Giáo dục kinh tế và pháp luật", "KHXH", 3, 0.5),
)

# Subject taught by each teacher, in teacher-code order. GV001 (gv01) teaches MATH.
TEACHER_COUNTS = "MATH:6 IT:2 LIT:5 ENG:5 PHY:2 CHEM:2 BIO:3 HIS:2 GEO:2 ECOLAW:1"
TEACHER_SUBJECTS = [
    code for item in TEACHER_COUNTS.split() for code, n in [item.split(":")] for _ in range(int(n))
]

# school_year, term, start, end
SEMESTERS = (
    (PREVIOUS_YEAR, 1, date(2025, 9, 5), date(2026, 1, 15)),
    (PREVIOUS_YEAR, 2, date(2026, 1, 19), date(2026, 5, 31)),
    (CURRENT_YEAR, 1, date(2026, 9, 5), date(2027, 1, 15)),
    (CURRENT_YEAR, 2, date(2027, 1, 18), date(2027, 5, 31)),
)

HOLIDAYS = {
    date(2026, 1, 1),
    date(2026, 4, 27),
    date(2026, 4, 30),
    date(2026, 5, 1),
    *(date(2026, 2, 14) + timedelta(days=i) for i in range(9)),  # Tết 2026
}

TUITION_BY_GRADE = {10: 1_200_000, 11: 1_300_000, 12: 1_400_000}
FACILITIES_FEE = 300_000
ACTIVITIES_FEE = 250_000
HEALTH_INSURANCE_FEE = 884_520  # billed once per year, in term 1

FAMILY_NAMES = "Nguyễn Trần Lê Phạm Hoàng Huỳnh Phan Vũ Võ Đặng Bùi Đỗ Hồ Ngô Dương Lý".split()
FAMILY_WEIGHTS = (30, 11, 9, 7, 5, 4, 4, 4, 3, 2, 2, 2, 2, 2, 1, 1)
MIDDLE_NAMES = {
    "M": ("Văn", "Đức", "Minh", "Quang", "Hoàng", "Gia", "Thành", "Hữu", "Anh", "Tuấn"),
    "F": ("Thị", "Ngọc", "Thu", "Phương", "Khánh", "Bảo", "Minh", "Thanh", "Mai", "Hà"),
}
GIVEN_NAMES = {
    "M": tuple(
        "An Bình Cường Dũng Duy Đạt Hải Hiếu Hoàng Huy Khang Khoa Kiên Long Minh Nam Nghĩa"
        " Phong Phúc Quân Sơn Tài Thắng Thành Trung Tuấn Việt Vinh".split()
    ),
    "F": tuple(
        "An Anh Chi Diệp Dung Giang Hà Hân Hằng Hoa Hương Lan Linh Mai My Ngân Ngọc Nhi Như"
        " Phương Quỳnh Thảo Trang Uyên Vy Yến".split()
    ),
}
WARDS = tuple(
    "Cầu Giấy, Đống Đa, Ba Đình, Thanh Xuân, Hai Bà Trưng, Hoàng Mai, Long Biên, Tây Hồ,"
    " Hoàn Kiếm, Nghĩa Đô".split(", ")
)
EXCUSED_NOTES = ("Ốm", "Việc gia đình", "Khám bệnh", "Có giấy phép của phụ huynh")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def load_env(path: Path) -> None:
    """Load KEY=VALUE lines from .env without overriding the real environment."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


def school_days(start: date, end: date) -> list[date]:
    """Monday to Saturday between start and end (inclusive), excluding holidays."""
    days = []
    day = start
    while day <= end:
        if day.isoweekday() != 7 and day not in HOLIDAYS:
            days.append(day)
        day += timedelta(days=1)
    return days


@dataclass(frozen=True)
class Semester:
    id: int
    school_year: str
    term: int
    start: date
    end: date

    @property
    def has_data(self) -> bool:
        return self.start <= AS_OF

    @property
    def data_end(self) -> date:
        """Last day that may carry scores, attendance or payments."""
        return min(self.end, AS_OF)

    @property
    def finished(self) -> bool:
        return self.end < AS_OF


@dataclass
class Student:
    id: int
    gender: str
    ability: float
    birth: date
    status: str = "studying"


class Generator:
    def __init__(self, demo_password_hash: str) -> None:
        self.rng = random.Random(SEED)
        self.fake = Faker("vi_VN")
        self.fake.seed_instance(SEED)
        self.password_hash = demo_password_hash
        self.rows: dict[str, list[tuple]] = {table: [] for table in TABLES}

    # -- small generators ---------------------------------------------------

    def full_name(self, gender: str) -> str:
        family = self.rng.choices(FAMILY_NAMES, FAMILY_WEIGHTS)[0]
        middle = self.rng.choice(MIDDLE_NAMES[gender])
        given = self.rng.choice(GIVEN_NAMES[gender])
        return f"{family} {middle} {given}"

    def birth_date(self, year: int) -> date:
        return date(year, 1, 1) + timedelta(days=self.rng.randrange(365))

    def address(self) -> str:
        number = self.rng.randint(1, 200)
        return f"{number} {self.fake.street_name()}, phường {self.rng.choice(WARDS)}, Hà Nội"

    def phone(self) -> str:
        return "09" + "".join(str(self.rng.randrange(10)) for _ in range(8))

    def poisson(self, mean: float) -> int:
        limit, k, p = math.exp(-mean), 0, 1.0
        while True:
            p *= self.rng.random()
            if p <= limit:
                return k
            k += 1

    def add_user(self, username: str, role: str) -> int:
        user_id = len(self.rows["users"]) + 1
        self.rows["users"].append(
            (user_id, username, self.password_hash, role, True, at(date(2025, 8, 15), 8))
        )
        return user_id

    # -- organisation ---------------------------------------------------------

    def build(self) -> dict[str, list[tuple]]:
        self.add_user("admin", "admin")
        self.build_organisation()
        self.build_calendar()
        self.build_classes_and_students()
        self.build_teaching_assignments()
        self.build_scores()
        self.build_attendance()
        self.build_fees()
        return self.rows

    def build_organisation(self) -> None:
        self.department_ids = {}
        for i, (code, name) in enumerate(DEPARTMENTS, start=1):
            self.rows["departments"].append((i, code, name))
            self.department_ids[code] = i

        self.subject_ids, self.subject_info = {}, {}
        for i, (code, name, dept, regular_count, offset) in enumerate(SUBJECTS, start=1):
            self.rows["subjects"].append((i, self.department_ids[dept], code, name))
            self.subject_ids[code] = i
            self.subject_info[code] = (regular_count, offset)

        self.teachers_by_subject: dict[str, list[int]] = {code: [] for code, *_ in SUBJECTS}
        for i, subject in enumerate(TEACHER_SUBJECTS, start=1):
            gender = self.rng.choice("MF")
            user_id = self.add_user(f"gv{i:02d}", "teacher")
            dept = next(d for code, _, d, *_ in SUBJECTS if code == subject)
            self.rows["teachers"].append(
                (
                    i,
                    user_id,
                    self.department_ids[dept],
                    f"GV{i:03d}",
                    self.full_name(gender),
                    gender,
                    self.birth_date(self.rng.randint(1972, 1996)),
                    f"gv{i:02d}@school.example",
                    self.phone(),
                )
            )
            self.teachers_by_subject[subject].append(i)

    def build_calendar(self) -> None:
        self.semesters = []
        for i, (year, term, start, end) in enumerate(SEMESTERS, start=1):
            self.rows["semesters"].append((i, year, term, start, end))
            self.semesters.append(Semester(i, year, term, start, end))

    # -- classes, students, enrolment ----------------------------------------

    def build_classes_and_students(self) -> None:
        """Two school years. Cohorts move up one grade; grade 12 graduates."""
        self.class_ids: dict[tuple[str, str], int] = {}
        self.class_grade: dict[int, int] = {}
        self.enrolment: dict[int, list[Student]] = {}  # class_id -> students

        # Homeroom teachers follow their cohort: 10A1's teacher takes 11A1 next year.
        teacher_ids = list(range(2, len(TEACHER_SUBJECTS) + 1))
        self.rng.shuffle(teacher_ids)
        homeroom_prev = {f"{g}{s}": None for g in GRADES for s in SECTIONS}
        names = list(homeroom_prev)
        homeroom_prev.update(zip(names, [1] + teacher_ids[:11], strict=True))  # gv01 → 10A1
        homeroom_curr = {}
        for section in SECTIONS:
            homeroom_curr[f"11{section}"] = homeroom_prev[f"10{section}"]
            homeroom_curr[f"12{section}"] = homeroom_prev[f"11{section}"]
            homeroom_curr[f"10{section}"] = homeroom_prev[f"12{section}"]

        for year, homerooms in ((PREVIOUS_YEAR, homeroom_prev), (CURRENT_YEAR, homeroom_curr)):
            for grade in GRADES:
                for section in SECTIONS:
                    name = f"{grade}{section}"
                    class_id = len(self.rows["classes"]) + 1
                    self.rows["classes"].append((class_id, name, grade, year, homerooms[name]))
                    self.class_ids[(year, name)] = class_id
                    self.class_grade[class_id] = grade
                    self.enrolment[class_id] = []

        # Cohorts by grade in the previous year; student 1 and 2 (hs001, hs002) land in 10A1.
        cohorts = {
            grade: self.new_students(len(SECTIONS) * CLASS_SIZE, 2025 - (grade - 10) - 15)
            for grade in GRADES
        }
        new_grade_10 = self.new_students(len(SECTIONS) * CLASS_SIZE, 2011)

        leavers = self.rng.sample([s for s in cohorts[10] + cohorts[11] if s.id > 2], 4)
        for student, status in zip(
            leavers, ("transferred", "transferred", "dropped_out", "dropped_out"), strict=True
        ):
            student.status = status
        for student in cohorts[12]:
            student.status = "graduated"

        for grade, cohort in cohorts.items():
            self.enrol(PREVIOUS_YEAR, grade, cohort)
            if grade < 12:
                self.enrol(CURRENT_YEAR, grade + 1, cohort, skip={s.id for s in leavers})
        self.enrol(CURRENT_YEAR, 10, new_grade_10)

        for student in [s for c in cohorts.values() for s in c] + new_grade_10:
            user_id = self.add_user(f"hs{student.id:03d}", "student")
            self.rows["students"].append(
                (
                    student.id,
                    user_id,
                    f"HS{student.id:04d}",
                    self.full_name(student.gender),
                    student.gender,
                    student.birth,
                    self.address(),
                    student.status,
                )
            )

    def new_students(self, count: int, birth_year: int) -> list[Student]:
        start = getattr(self, "_next_student_id", 1)
        self._next_student_id = start + count
        students = []
        for sid in range(start, start + count):
            gender = self.rng.choice("MF")
            ability = min(9.3, max(3.5, self.rng.gauss(6.8, 1.2)))
            students.append(Student(sid, gender, ability, self.birth_date(birth_year)))
        return students

    def enrol(
        self, year: str, grade: int, cohort: list[Student], skip: set[int] | None = None
    ) -> None:
        """Fill sections in order: the first CLASS_SIZE students go to A1, and so on."""
        for index, student in enumerate(cohort):
            if skip and student.id in skip:
                continue
            class_id = self.class_ids[(year, f"{grade}{SECTIONS[index // CLASS_SIZE]}")]
            self.enrolment[class_id].append(student)
            self.rows["class_students"].append((class_id, student.id, year))

    # -- teaching ---------------------------------------------------------------

    def build_teaching_assignments(self) -> None:
        """One teacher per class and subject for the whole year, load split evenly.

        gv01 (teacher 1) always teaches MATH in 10A1 and 11A1, and nowhere else.
        """
        self.assignments: list[tuple[int, int, str, Semester]] = []  # id, class, subject, sem
        for year in (PREVIOUS_YEAR, CURRENT_YEAR):
            classes = [self.class_ids[(year, f"{g}{s}")] for g in GRADES for s in SECTIONS]
            for subject, teachers in self.teachers_by_subject.items():
                ordered = list(classes)
                pool = list(teachers)
                if subject == "MATH":
                    first = [self.class_ids[(year, "10A1")], self.class_ids[(year, "11A1")]]
                    ordered = first + [c for c in classes if c not in first]
                    rest = pool[1:]
                    self.rng.shuffle(rest)
                    pool = [1] + rest
                else:
                    self.rng.shuffle(pool)
                per_teacher = math.ceil(len(ordered) / len(pool))
                teacher_of = {c: pool[i // per_teacher] for i, c in enumerate(ordered)}
                for semester in (s for s in self.semesters if s.school_year == year):
                    for class_id in classes:
                        assignment_id = len(self.rows["teaching_assignments"]) + 1
                        self.rows["teaching_assignments"].append(
                            (
                                assignment_id,
                                teacher_of[class_id],
                                class_id,
                                self.subject_ids[subject],
                                semester.id,
                                year,
                            )
                        )
                        self.assignments.append((assignment_id, class_id, subject, semester))

    # -- results ---------------------------------------------------------------

    def build_scores(self) -> None:
        affinity: dict[tuple[int, str], float] = {}
        for assignment_id, class_id, subject, semester in self.assignments:
            if not semester.has_data:
                continue
            regular_count, offset = self.subject_info[subject]
            if not semester.finished:
                regular_count = 2  # term in progress: two regular scores so far
            span = (semester.data_end - semester.start).days
            for student in self.enrolment[class_id]:
                key = (student.id, subject)
                if key not in affinity:
                    affinity[key] = self.rng.gauss(0, 0.6)
                base = student.ability + offset + affinity[key]

                def score(noise: float, step: float, _base: float = base) -> float:
                    value = min(10.0, max(0.0, _base + self.rng.gauss(0, noise)))
                    return round(round(value / step) * step, 1)

                entries = [
                    (
                        "regular",
                        n,
                        score(0.9, 0.5),
                        semester.start + timedelta(days=span * n // (regular_count + 1)),
                    )
                    for n in range(1, regular_count + 1)
                ]
                entries.append(("midterm", 1, score(0.8, 0.1), semester.start + timedelta(weeks=8)))
                if semester.finished:
                    entries.append(("final", 1, score(0.8, 0.1), semester.end - timedelta(days=14)))
                for score_type, attempt, value, day in entries:
                    self.rows["scores"].append(
                        (
                            len(self.rows["scores"]) + 1,
                            student.id,
                            assignment_id,
                            class_id,
                            score_type,
                            attempt,
                            value,
                            at(day, 8 + self.rng.randrange(9), self.rng.randrange(60)),
                        )
                    )

    def build_attendance(self) -> None:
        current = next(s for s in self.semesters if s.school_year == CURRENT_YEAR and s.term == 1)
        current_classes = [cid for (year, _), cid in self.class_ids.items() if year == CURRENT_YEAR]
        chronic = set(
            self.rng.sample(
                [s.id for cid in current_classes for s in self.enrolment[cid] if s.id > 2], 8
            )
        )
        statuses, weights = ("excused", "late", "unexcused"), (5, 3, 2)

        for semester in (s for s in self.semesters if s.has_data):
            days = school_days(semester.start, semester.data_end)
            for (year, _), class_id in self.class_ids.items():
                if year != semester.school_year:
                    continue
                for student in self.enrolment[class_id]:
                    count = self.poisson(3)
                    if semester is current and student.id in chronic:
                        count = max(count, 8 + self.poisson(4))
                    if semester is current and student.id == 1:
                        count = max(count, 2)  # hs001 has some attendance records
                    for day in sorted(self.rng.sample(days, count)):
                        status = self.rng.choices(statuses, weights)[0]
                        note = self.rng.choice(EXCUSED_NOTES) if status == "excused" else None
                        self.rows["attendance"].append(
                            (
                                len(self.rows["attendance"]) + 1,
                                student.id,
                                class_id,
                                day,
                                status,
                                note,
                            )
                        )

    # -- fees ---------------------------------------------------------------------

    def build_fees(self) -> None:
        for semester in (s for s in self.semesters if s.has_data):
            due = semester.start + timedelta(days=30)
            for (year, _), class_id in self.class_ids.items():
                if year != semester.school_year:
                    continue
                grade = self.class_grade[class_id]
                fees = [
                    ("tuition", TUITION_BY_GRADE[grade]),
                    ("facilities", FACILITIES_FEE),
                    ("activities", ACTIVITIES_FEE),
                ]
                if semester.term == 1:
                    fees.append(("health_insurance", HEALTH_INSURANCE_FEE))
                for student in self.enrolment[class_id]:
                    for fee_type, amount in fees:
                        invoice_id = len(self.rows["fee_invoices"]) + 1
                        self.rows["fee_invoices"].append(
                            (
                                invoice_id,
                                student.id,
                                semester.id,
                                fee_type,
                                amount,
                                due,
                                at(semester.start, 7),
                            )
                        )
                        self.add_payments(
                            invoice_id,
                            amount,
                            semester,
                            due,
                            self.payment_outcome(student.id, fee_type, semester),
                        )

    def payment_outcome(self, student_id: int, fee_type: str, semester: Semester) -> str:
        if student_id == 2:
            return "full"  # hs002 always pays in full
        if not semester.finished:
            if student_id == 1 and fee_type == "facilities":
                return "none"  # hs001 owes the current facilities fee
            return self.rng.choices(("full", "partial", "none"), (70, 15, 15))[0]
        return self.rng.choices(("full", "partial"), (95, 5))[0]

    def add_payments(
        self, invoice_id: int, amount: int, semester: Semester, due: date, outcome: str
    ) -> None:
        if outcome == "none" or amount == 0:
            return
        if outcome == "full":
            parts = [amount] if self.rng.random() < 0.8 else self.split(amount)
        else:
            parts = [round(amount * self.rng.uniform(0.3, 0.8), -3)]
        last_day = min(due + timedelta(days=20), semester.data_end)
        window = max(0, (last_day - semester.start).days)
        days = sorted(semester.start + timedelta(days=self.rng.randint(0, window)) for _ in parts)
        for part, day in zip(parts, days, strict=True):
            method = "bank_transfer" if self.rng.random() < 0.6 else "cash"
            self.rows["payments"].append(
                (
                    len(self.rows["payments"]) + 1,
                    invoice_id,
                    int(part),
                    at(day, 8 + self.rng.randrange(10), self.rng.randrange(60)),
                    method,
                )
            )

    def split(self, amount: int) -> list[int]:
        first = int(round(amount * self.rng.uniform(0.3, 0.7), -3))
        return [first, amount - first]


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

COLUMNS = {
    table: tuple(columns.split())
    for table, columns in {
        "users": "id username password_hash role is_active created_at",
        "departments": "id code name",
        "teachers": "id user_id department_id teacher_code full_name gender date_of_birth"
        " email phone",
        "students": "id user_id student_code full_name gender date_of_birth address status",
        "subjects": "id department_id code name",
        "semesters": "id school_year term start_date end_date",
        "classes": "id name grade_level school_year homeroom_teacher_id",
        "class_students": "class_id student_id school_year",
        "teaching_assignments": "id teacher_id class_id subject_id semester_id school_year",
        "scores": "id student_id assignment_id class_id score_type attempt score recorded_at",
        "attendance": "id student_id class_id date status note",
        "fee_invoices": "id student_id semester_id fee_type amount due_date created_at",
        "payments": "id invoice_id amount paid_at method",
    }.items()
}


def copy_rows(
    cur: psycopg.Cursor, table: str, columns: Sequence[str], rows: Iterable[tuple]
) -> None:
    # COPY writes identity values as given, like INSERT ... OVERRIDING SYSTEM VALUE.
    with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)


def main() -> None:
    load_env(Path(__file__).resolve().parent.parent / ".env")
    password = os.environ.get("SEED_DEMO_PASSWORD", "demo123")
    password_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

    rows = Generator(password_hash).build()
    insert_order = list(reversed(TABLES))  # parents before children

    conninfo = {
        "host": os.environ.get("DB_HOST", "127.0.0.1"),
        "port": os.environ.get("DB_PORT", "5440"),
        "dbname": os.environ["POSTGRES_DB"],
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
    }
    with psycopg.connect(**conninfo) as conn, conn.cursor() as cur:
        cur.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
        for table in insert_order:
            copy_rows(cur, table, COLUMNS[table], rows[table])
            if "id" in COLUMNS[table]:
                cur.execute(
                    "SELECT setval(pg_get_serial_sequence(%s, 'id'), %s)",
                    (table, max(len(rows[table]), 1)),
                )
        conn.commit()

    width = max(map(len, insert_order))
    for table in insert_order:
        print(f"{table:<{width}}  {len(rows[table]):>7,}")


if __name__ == "__main__":
    main()
