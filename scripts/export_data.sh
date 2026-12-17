#!/usr/bin/env bash
# Export the data of a running deployment so another server can be restored to the
# same state: school data (data only: schema, roles and RLS come from the db/ init
# scripts) and the conversation memory (chat sessions, messages, checkpoints).
#
# Usage: scripts/export_data.sh [output dir]     (default: backup/<timestamp>)
# Output: school.dump, agent_memory.dump (pg_dump custom format), counts.txt
# Secrets (.env) are never exported; copy that file to the server separately.
set -euo pipefail
cd "$(dirname "$0")/.."

DB_CONTAINER=${DB_CONTAINER:-hs-sql-agent-db}
set -a; . ./.env; set +a
SCHOOL_DB=${SCHOOL_DB:-${POSTGRES_DB:-school}}
MEMORY_DB=${MEMORY_DB:-agent_memory}
OUT=${1:-backup/$(date +%Y%m%d-%H%M)}
mkdir -p "$OUT"

pg() { docker exec -e PGPASSWORD="$POSTGRES_PASSWORD" "$DB_CONTAINER" "$@"; }

echo "school data -> $OUT/school.dump"
pg pg_dump -U "$POSTGRES_USER" -d "$SCHOOL_DB" --data-only --schema=public -Fc > "$OUT/school.dump"

echo "conversation memory -> $OUT/agent_memory.dump"
# No --schema here: naming public would add CREATE SCHEMA public, which already exists
# on the new server. Leftover test schemas are skipped.
pg pg_dump -U "$POSTGRES_USER" -d "$MEMORY_DB" --exclude-schema=test_memory --no-owner --no-privileges -Fc \
    > "$OUT/agent_memory.dump"

# Row counts, compared by import_data.sh after restoring.
count_rows() {
    pg psql -U "$POSTGRES_USER" -d "$1" -tA -F ' ' -c "
        SELECT c.relname, (xpath('/row/n/text()',
               query_to_xml(format('SELECT count(*) AS n FROM public.%I', c.relname), false, true, '')))[1]::text
        FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
        ORDER BY 1" | sed "s/^/$1 /"
}
{ count_rows "$SCHOOL_DB"; count_rows "$MEMORY_DB"; } > "$OUT/counts.txt"

echo "done: $(du -sh "$OUT" | cut -f1) in $OUT"
cat "$OUT/counts.txt"
