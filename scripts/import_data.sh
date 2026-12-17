#!/usr/bin/env bash
# Restore data exported by export_data.sh into a fresh deployment.
#
# Order on the new server:
#   1. docker compose up -d db          (empty volume: init scripts create the schema,
#                                        roles, RLS and the empty agent_memory database)
#   2. scripts/import_data.sh <dir>     (this script)
#   3. docker compose up -d --build api web
#
# Refuses to run when the school tables already hold data or agent_memory already has
# tables, so it never mixes two data sets.
set -euo pipefail
cd "$(dirname "$0")/.."

DIR=${1:?usage: scripts/import_data.sh <export dir>}
DB_CONTAINER=${DB_CONTAINER:-hs-sql-agent-db}
set -a; . ./.env; set +a
SCHOOL_DB=${SCHOOL_DB:-${POSTGRES_DB:-school}}
MEMORY_DB=${MEMORY_DB:-agent_memory}

pg() { docker exec -i -e PGPASSWORD="$POSTGRES_PASSWORD" "$DB_CONTAINER" "$@"; }
q() { pg psql -U "$POSTGRES_USER" -d "$1" -tA -c "$2"; }

# On a fresh volume the init scripts first run on a temporary server that only listens
# on the local socket; wait for the real server (TCP) and for the last init script
# (db/memory.sh creates agent_memory) before touching anything.
db_ready() {
    pg pg_isready -q -h 127.0.0.1 -U "$POSTGRES_USER" -d "$SCHOOL_DB" 2>/dev/null || return 1
    [ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$MEMORY_DB'" 2>/dev/null)" = "1" ]
}
echo "waiting for the database to finish initialising"
tries=0
until db_ready; do
    tries=$((tries + 1))
    if [ "$tries" -ge 60 ]; then
        echo "database not ready after 3 minutes: see docker compose logs db" >&2
        exit 1
    fi
    sleep 3
done

existing=$(q "$SCHOOL_DB" "SELECT count(*) FROM users")
if [ "$existing" != "0" ]; then
    echo "school database already has data ($existing users); restore needs a fresh volume" >&2
    exit 1
fi
tables=$(q "$MEMORY_DB" "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
if [ "$tables" != "0" ]; then
    echo "$MEMORY_DB already has tables; import before the API first starts" >&2
    exit 1
fi

echo "restoring school data"
# Owner (superuser) restore: triggers off so foreign keys load in any order.
pg pg_restore -U "$POSTGRES_USER" -d "$SCHOOL_DB" --data-only --disable-triggers \
    --single-transaction < "$DIR/school.dump"

echo "restoring conversation memory as memory_owner"
docker exec -i -e PGPASSWORD="$MEMORY_DB_PASSWORD" "$DB_CONTAINER" \
    pg_restore -U memory_owner -d "$MEMORY_DB" --no-owner --no-privileges \
    --single-transaction < "$DIR/agent_memory.dump"

echo "checking row counts against the export"
count_rows() {
    q "$1" "
        SELECT c.relname, (xpath('/row/n/text()',
               query_to_xml(format('SELECT count(*) AS n FROM public.%I', c.relname), false, true, '')))[1]::text
        FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
        ORDER BY 1" | tr '|' ' ' | sed "s/^/$2 /"
}
# Compare under the exported database names, whatever the target names are.
src_school=$(awk 'NR==1{print $1}' "$DIR/counts.txt")
{ count_rows "$SCHOOL_DB" "$src_school"; count_rows "$MEMORY_DB" agent_memory; } > /tmp/import_counts.txt
if diff <(sort "$DIR/counts.txt") <(sort /tmp/import_counts.txt); then
    echo "ok: every table has the same number of rows as the export"
else
    echo "row counts differ (see above)" >&2
    exit 1
fi
