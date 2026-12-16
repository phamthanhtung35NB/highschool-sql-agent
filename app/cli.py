"""Ask the agent from the terminal, as one of the demo accounts.

    uv run python -m app.cli --user hs001 "Tôi còn khoản nào chưa nộp?"
    uv run python -m app.cli --user admin          # interactive, keeps context

Looks the account up with the read-only auth login; no password check, so this
is a development tool only.
"""

from __future__ import annotations

import argparse
import uuid

import psycopg
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.graph import Agent
from app.config import get_settings
from app.observability import configure_tracing, setup_logging


def lookup_user(username: str) -> tuple[int, str]:
    settings = get_settings()
    if settings.auth_reader_password is None:
        raise SystemExit("AUTH_READER_PASSWORD is not set")
    conninfo = settings.conninfo("auth_reader", settings.auth_reader_password.get_secret_value())
    with psycopg.connect(conninfo) as conn:
        row = conn.execute(
            "SELECT id, role FROM users WHERE username = %s AND is_active", (username,)
        ).fetchone()
    if row is None:
        raise SystemExit(f"Unknown or inactive user: {username}")
    return row[0], row[1]


def show(result: dict) -> None:
    if result.get("sql"):
        print(f"\n[SQL] {result['sql']}")
    if result["status"] == "ok":
        print(f"[{result.get('row_count')} dòng]\n{result['answer']}\n")
    else:
        print(f"[{result['status']} {result['code']}] {result['message']}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user", default="admin", help="demo username, e.g. admin, gv01, hs001")
    parser.add_argument("question", nargs="*", help="question; omit for interactive mode")
    args = parser.parse_args()

    setup_logging(get_settings())
    configure_tracing(get_settings())
    user_id, role = lookup_user(args.user)
    agent = Agent(checkpointer=InMemorySaver())
    thread = str(uuid.uuid4())
    settings = agent.settings
    model = settings.ollama_model if settings.llm_provider == "ollama" else settings.gemini_model
    print(f"user={args.user} role={role} llm={settings.llm_provider}:{model}")
    try:
        if args.question:
            show(agent.ask(" ".join(args.question), user_id, role, thread))
            return
        while True:
            try:
                question = input("> ").strip()
            except EOFError:
                break
            if question:
                show(agent.ask(question, user_id, role, thread))
    finally:
        agent.db.close()


if __name__ == "__main__":
    main()
