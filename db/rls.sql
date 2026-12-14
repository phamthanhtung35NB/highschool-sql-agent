-- Row-level security support for the agent roles created in roles.sh.
--
-- Identity: the application sets app.user_id in every transaction with
-- set_config('app.user_id', <id>, true). Policies never read RLS-protected
-- tables directly (that recurses); they call SECURITY DEFINER helpers in
-- app_private, which run as the owner and therefore bypass RLS.
-- If app.user_id is not set, the helpers return nothing.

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

COMMIT;
