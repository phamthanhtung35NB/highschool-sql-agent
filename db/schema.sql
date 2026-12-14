-- High school management schema (grades 10-12).
-- Cross-table consistency is enforced with composite foreign keys where
-- possible, so the database itself rejects inconsistent rows.

BEGIN;

-- "2025-2026": two consecutive years.
CREATE DOMAIN school_year_text AS TEXT
    CHECK (
        VALUE ~ '^[0-9]{4}-[0-9]{4}$'
        AND split_part(VALUE, '-', 2)::INT = split_part(VALUE, '-', 1)::INT + 1
    );

-- ---------------------------------------------------------------------------
-- Accounts and organisation
-- ---------------------------------------------------------------------------

CREATE TABLE users (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE CHECK (username = lower(username)),
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'teacher', 'student')),
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE departments (
    id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE teachers (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id       BIGINT NOT NULL UNIQUE REFERENCES users (id),
    department_id BIGINT NOT NULL REFERENCES departments (id),
    teacher_code  TEXT NOT NULL UNIQUE,
    full_name     TEXT NOT NULL,
    gender        CHAR(1) NOT NULL CHECK (gender IN ('M', 'F')),
    date_of_birth DATE,
    email         TEXT UNIQUE,
    phone         TEXT
);
CREATE INDEX idx_teachers_department ON teachers (department_id);

CREATE TABLE students (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id       BIGINT UNIQUE REFERENCES users (id),
    student_code  TEXT NOT NULL UNIQUE,
    full_name     TEXT NOT NULL,
    gender        CHAR(1) NOT NULL CHECK (gender IN ('M', 'F')),
    date_of_birth DATE NOT NULL,
    address       TEXT,
    status        TEXT NOT NULL DEFAULT 'studying'
                  CHECK (status IN ('studying', 'transferred', 'dropped_out', 'graduated'))
);

CREATE TABLE subjects (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    department_id BIGINT NOT NULL REFERENCES departments (id),
    code          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL UNIQUE
);
CREATE INDEX idx_subjects_department ON subjects (department_id);

-- ---------------------------------------------------------------------------
-- Academic calendar, classes and enrolment
-- ---------------------------------------------------------------------------

CREATE TABLE semesters (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    school_year school_year_text NOT NULL,
    term        SMALLINT NOT NULL CHECK (term IN (1, 2)),
    start_date  DATE NOT NULL,
    end_date    DATE NOT NULL,
    CHECK (end_date > start_date),
    UNIQUE (school_year, term),
    UNIQUE (id, school_year)  -- target of composite FKs
);

CREATE TABLE classes (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name                TEXT NOT NULL,
    grade_level         SMALLINT NOT NULL CHECK (grade_level BETWEEN 10 AND 12),
    school_year         school_year_text NOT NULL,
    homeroom_teacher_id BIGINT NOT NULL REFERENCES teachers (id),
    CHECK (left(name, 2) = grade_level::TEXT),  -- "11A2" belongs to grade 11
    UNIQUE (name, school_year),
    UNIQUE (homeroom_teacher_id, school_year),  -- one homeroom class per teacher per year
    UNIQUE (id, school_year)                    -- target of composite FKs
);

CREATE TABLE class_students (
    class_id    BIGINT NOT NULL,
    student_id  BIGINT NOT NULL REFERENCES students (id),
    school_year school_year_text NOT NULL,
    PRIMARY KEY (class_id, student_id),
    UNIQUE (student_id, school_year),  -- one class per student per year
    FOREIGN KEY (class_id, school_year) REFERENCES classes (id, school_year)
);

CREATE TABLE teaching_assignments (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    teacher_id  BIGINT NOT NULL REFERENCES teachers (id),
    class_id    BIGINT NOT NULL,
    subject_id  BIGINT NOT NULL REFERENCES subjects (id),
    semester_id BIGINT NOT NULL,
    school_year school_year_text NOT NULL,
    UNIQUE (class_id, subject_id, semester_id),  -- one teacher per subject per class per term
    UNIQUE (id, class_id),                       -- target of composite FK from scores
    -- Class and semester must belong to the same school year.
    FOREIGN KEY (class_id, school_year) REFERENCES classes (id, school_year),
    FOREIGN KEY (semester_id, school_year) REFERENCES semesters (id, school_year)
);
CREATE INDEX idx_assignments_teacher ON teaching_assignments (teacher_id, semester_id);
CREATE INDEX idx_assignments_semester ON teaching_assignments (semester_id);

COMMIT;
