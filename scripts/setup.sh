#!/usr/bin/env bash
# One-command setup on a new machine: .env with random secrets, the containers, and the
# sample high-school data. Safe to run again: an existing .env and existing data are kept.
#
# Usage:
#   scripts/setup.sh                        model: local Ollama (profile local-cpu)
#   FPT_API_KEY=<key> scripts/setup.sh      model: GLM through FPT AI (profile fpt)
#   scripts/setup.sh --env-only             only create .env, to edit it before starting
set -euo pipefail
cd "$(dirname "$0")/.."

set_env() { # KEY VALUE: replace an active KEY= line in .env, or append one
    if grep -q "^$1=" .env; then
        sed -i.bak "s|^$1=.*|$1=$2|" .env && rm -f .env.bak
    else
        printf '%s=%s\n' "$1" "$2" >> .env
    fi
}

if [ -f .env ]; then
    echo ".env already exists: kept as is"
else
    command -v openssl >/dev/null || { echo "openssl is needed to generate secrets" >&2; exit 1; }
    cp .env.example .env
    for key in POSTGRES_PASSWORD AGENT_ADMIN_PASSWORD AGENT_TEACHER_PASSWORD \
               AGENT_STUDENT_PASSWORD AUTH_READER_PASSWORD MEMORY_DB_PASSWORD; do
        set_env "$key" "$(openssl rand -hex 16)"
    done
    set_env JWT_SECRET "$(openssl rand -hex 32)"
    if [ -n "${FPT_API_KEY:-}" ]; then
        set_env FPT_API_KEY "$FPT_API_KEY"
        set_env LLM_PROFILE fpt
        echo ".env created (model: GLM via FPT AI)"
    else
        set_env LLM_PROFILE local-cpu
        echo ".env created (model: local Ollama qwen2.5:3b; set FPT_API_KEY to use FPT AI)"
    fi
    chmod 600 .env
fi
[ "${1:-}" = "--env-only" ] && { echo "edit .env if needed, then run scripts/setup.sh again"; exit 0; }

command -v docker >/dev/null && docker compose version >/dev/null \
    || { echo "Docker with the compose plugin is needed" >&2; exit 1; }
set -a; . ./.env; set +a

wait_healthy() { # service
    for _ in $(seq 1 60); do
        status=$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q "$1")" 2>/dev/null || true)
        [ "$status" = "healthy" ] && return 0
        sleep 3
    done
    echo "$1 did not become healthy; see: docker compose logs $1" >&2
    exit 1
}

echo "starting the database"
docker compose up -d db
wait_healthy db

users=$(docker compose exec -T db psql -U "${POSTGRES_USER:-school_owner}" -d "${POSTGRES_DB:-school}" \
    -tAc "SELECT count(*) FROM users")
if [ "$users" = "0" ]; then
    echo "loading the sample high-school data (fixed seed: same data on every machine)"
    docker compose --profile seed run --rm seed
else
    echo "database already has data ($users accounts): not reloaded"
fi

echo "building and starting the API and the web UI"
docker compose up -d --build api web
wait_healthy api

echo
echo "Ready:"
echo "  Web UI   http://localhost:${WEB_PORT:-8030}"
echo "  Swagger  http://localhost:${API_PORT:-8020}/docs"
echo "  Demo accounts (password ${SEED_DEMO_PASSWORD:-demo123}): admin, gv01, hs001, hs002"
