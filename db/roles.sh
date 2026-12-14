#!/usr/bin/env bash
# Login roles used by the application. Passwords come from the environment so
# they never appear in SQL files. Runs once, on an empty data volume.
set -euo pipefail

: "${AGENT_ADMIN_PASSWORD:?}" "${AGENT_TEACHER_PASSWORD:?}" "${AGENT_STUDENT_PASSWORD:?}"
: "${AUTH_READER_PASSWORD:?}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v admin_pw="$AGENT_ADMIN_PASSWORD" \
    -v teacher_pw="$AGENT_TEACHER_PASSWORD" \
    -v student_pw="$AGENT_STUDENT_PASSWORD" \
    -v auth_pw="$AUTH_READER_PASSWORD" <<'EOSQL'
-- One login per agent role: the database, not the application, limits what
-- each role can read.
CREATE ROLE agent_admin   LOGIN PASSWORD :'admin_pw'   CONNECTION LIMIT 10;
CREATE ROLE agent_teacher LOGIN PASSWORD :'teacher_pw' CONNECTION LIMIT 10;
CREATE ROLE agent_student LOGIN PASSWORD :'student_pw' CONNECTION LIMIT 10;

-- Reads credentials for /auth/login and nothing else.
CREATE ROLE auth_reader LOGIN PASSWORD :'auth_pw' CONNECTION LIMIT 5;

-- Agent sessions are read-only by default and cannot run long queries.
ALTER ROLE agent_admin   SET default_transaction_read_only = on;
ALTER ROLE agent_teacher SET default_transaction_read_only = on;
ALTER ROLE agent_student SET default_transaction_read_only = on;
ALTER ROLE agent_admin   SET statement_timeout = '5s';
ALTER ROLE agent_teacher SET statement_timeout = '5s';
ALTER ROLE agent_student SET statement_timeout = '5s';
ALTER ROLE agent_admin   SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE agent_teacher SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE agent_student SET idle_in_transaction_session_timeout = '10s';
EOSQL
