-- Privileges and row-level security for the agent roles created in roles.sh.
--
-- Identity: the application sets app.user_id in every transaction with
-- set_config('app.user_id', <id>, true). Policies never read RLS-protected
-- tables directly (that recurses); they call SECURITY DEFINER helpers in
-- app_private, which run as the owner and therefore bypass RLS.
-- If app.user_id is not set, the helpers return nothing and policies match no
-- rows: the default is to see nothing.

BEGIN;

-- ---------------------------------------------------------------------------
-- Identity helpers
-- ---------------------------------------------------------------------------

CREATE SCHEMA app_private;
REVOKE ALL ON SCHEMA app_private FROM PUBLIC;

CREATE FUNCTION app_private.current_user_id() RETURNS BIGINT
    LANGUAGE sql STABLE
    AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::BIGINT $$;

CREATE FUNCTION app_private.current_student_id() RETURNS BIGINT
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$ SELECT id FROM students WHERE user_id = app_private.current_user_id() $$;

CREATE FUNCTION app_private.current_teacher_id() RETURNS BIGINT
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$ SELECT id FROM teachers WHERE user_id = app_private.current_user_id() $$;

-- Classes the current teacher is homeroom teacher of (all school years).
CREATE FUNCTION app_private.teacher_homeroom_class_ids() RETURNS SETOF BIGINT
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$ SELECT id FROM classes WHERE homeroom_teacher_id = app_private.current_teacher_id() $$;

-- Teaching assignments of the current teacher (all semesters).
CREATE FUNCTION app_private.teacher_assignment_ids() RETURNS SETOF BIGINT
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$ SELECT id FROM teaching_assignments WHERE teacher_id = app_private.current_teacher_id() $$;

-- Classes the current teacher teaches or is homeroom teacher of.
CREATE FUNCTION app_private.teacher_class_ids() RETURNS SETOF BIGINT
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT class_id FROM teaching_assignments
        WHERE teacher_id = app_private.current_teacher_id()
        UNION
        SELECT app_private.teacher_homeroom_class_ids()
    $$;

-- Students enrolled in any of those classes.
CREATE FUNCTION app_private.teacher_student_ids() RETURNS SETOF BIGINT
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
    AS $$
        SELECT DISTINCT student_id FROM class_students
        WHERE class_id IN (SELECT app_private.teacher_class_ids())
    $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA app_private FROM PUBLIC;
GRANT USAGE ON SCHEMA app_private TO agent_teacher, agent_student;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA app_private TO agent_teacher, agent_student;

-- ---------------------------------------------------------------------------
-- Database and schema access
-- ---------------------------------------------------------------------------

-- No TEMP and no CONNECT for PUBLIC; only the application logins may connect.
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format(
        'GRANT CONNECT ON DATABASE %I TO agent_admin, agent_teacher, agent_student, auth_reader',
        current_database()
    );
END
$$;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO agent_admin, agent_teacher, agent_student, auth_reader;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- Table privileges (SELECT only; no role may read users)
-- ---------------------------------------------------------------------------

GRANT SELECT ON departments, subjects, semesters, classes, teaching_assignments, teachers,
                students, class_students, scores, attendance, fee_invoices, payments
    TO agent_admin;

GRANT SELECT ON departments, subjects, semesters, classes, teaching_assignments,
                students, class_students, scores, attendance
    TO agent_teacher, agent_student;

-- Teachers' contact details stay with the administration.
GRANT SELECT (id, department_id, teacher_code, full_name, gender) ON teachers
    TO agent_teacher, agent_student;

GRANT SELECT ON fee_invoices, payments TO agent_student;

GRANT SELECT (id, username, password_hash, role, is_active) ON users TO auth_reader;

-- ---------------------------------------------------------------------------
-- Row-level security (SELECT policies only: there is nothing to write)
-- ---------------------------------------------------------------------------
-- Helpers are wrapped in sub-selects so each runs once per query, not per row.

ALTER TABLE students ENABLE ROW LEVEL SECURITY;
CREATE POLICY admin_all ON students FOR SELECT TO agent_admin USING (true);
CREATE POLICY teacher_own_classes ON students FOR SELECT TO agent_teacher
    USING (id IN (SELECT app_private.teacher_student_ids()));
CREATE POLICY student_self ON students FOR SELECT TO agent_student
    USING (id = (SELECT app_private.current_student_id()));

ALTER TABLE class_students ENABLE ROW LEVEL SECURITY;
CREATE POLICY admin_all ON class_students FOR SELECT TO agent_admin USING (true);
CREATE POLICY teacher_own_classes ON class_students FOR SELECT TO agent_teacher
    USING (class_id IN (SELECT app_private.teacher_class_ids()));
CREATE POLICY student_self ON class_students FOR SELECT TO agent_student
    USING (student_id = (SELECT app_private.current_student_id()));

-- Subject teachers see their own assignments; homeroom teachers see every
-- subject of their homeroom class.
ALTER TABLE scores ENABLE ROW LEVEL SECURITY;
CREATE POLICY admin_all ON scores FOR SELECT TO agent_admin USING (true);
CREATE POLICY teacher_taught_or_homeroom ON scores FOR SELECT TO agent_teacher
    USING (
        assignment_id IN (SELECT app_private.teacher_assignment_ids())
        OR class_id IN (SELECT app_private.teacher_homeroom_class_ids())
    );
CREATE POLICY student_self ON scores FOR SELECT TO agent_student
    USING (student_id = (SELECT app_private.current_student_id()));

ALTER TABLE attendance ENABLE ROW LEVEL SECURITY;
CREATE POLICY admin_all ON attendance FOR SELECT TO agent_admin USING (true);
CREATE POLICY teacher_homeroom ON attendance FOR SELECT TO agent_teacher
    USING (class_id IN (SELECT app_private.teacher_homeroom_class_ids()));
CREATE POLICY student_self ON attendance FOR SELECT TO agent_student
    USING (student_id = (SELECT app_private.current_student_id()));

ALTER TABLE fee_invoices ENABLE ROW LEVEL SECURITY;
CREATE POLICY admin_all ON fee_invoices FOR SELECT TO agent_admin USING (true);
CREATE POLICY student_self ON fee_invoices FOR SELECT TO agent_student
    USING (student_id = (SELECT app_private.current_student_id()));

-- fee_invoices is itself filtered by RLS, so this only reaches own invoices.
ALTER TABLE payments ENABLE ROW LEVEL SECURITY;
CREATE POLICY admin_all ON payments FOR SELECT TO agent_admin USING (true);
CREATE POLICY student_self ON payments FOR SELECT TO agent_student
    USING (invoice_id IN (SELECT id FROM fee_invoices));

COMMIT;
