#!/usr/bin/env bash
# Separate database for conversation memory (LangGraph checkpoints, chat sessions).
# The agent logins have no access to it, and its owner has no access to the school
# data, so the agent's database connections stay strictly read-only.
# Runs once, on an empty data volume.
set -euo pipefail

: "${MEMORY_DB_PASSWORD:?}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v memory_pw="$MEMORY_DB_PASSWORD" <<'EOSQL'
CREATE ROLE memory_owner LOGIN PASSWORD :'memory_pw' CONNECTION LIMIT 10;
CREATE DATABASE agent_memory OWNER memory_owner;
REVOKE ALL ON DATABASE agent_memory FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE agent_memory TO memory_owner;
EOSQL

# Tables are created by the application at start-up (CREATE TABLE IF NOT EXISTS),
# as memory_owner, so they belong to it.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname agent_memory <<'EOSQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO memory_owner;
EOSQL
