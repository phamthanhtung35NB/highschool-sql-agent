"""Interactive tool-calling runner against a self-hosted Ollama model.

Configuration (environment or .env):
    OLLAMA_BASE_URL   default http://localhost:11434
    OLLAMA_MODEL      default qwen2.5:3b

Run an interactive Q&A loop:
    uv run python tests/test_agent.py
    uv run python tests/test_agent.py --loop
Try a single question by hand:
    uv run python tests/test_agent.py "Tính giúp tôi 15 cộng 27 bằng bao nhiêu?"
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from langchain_ollama import ChatOllama


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_env(Path(__file__).resolve().parent.parent / ".env")
BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")


@tool
def tinh_tong(a: int, b: int) -> int:
    """Cộng hai số nguyên a và b."""
    return a + b


@tool
def run_sql_query(sql: str) -> str:
    """Chạy một câu SQL SELECT trên database trường học (PostgreSQL) và trả kết quả JSON.

    Bảng students(id, student_code, full_name, gender, date_of_birth, status).
    """
    return json.dumps({"columns": ["count"], "rows": [[560]]})


TOOLS = {t.name: t for t in (tinh_tong, run_sql_query)}


def make_llm() -> ChatOllama:
    return ChatOllama(model=MODEL, base_url=BASE_URL, temperature=0, num_ctx=4096)


def run_tool_loop(llm: ChatOllama, question: str, max_steps: int = 3) -> tuple[list, str]:
    """Let the model call tools until it answers. Returns (tool calls, final text)."""
    bound = llm.bind_tools(list(TOOLS.values()))
    messages: list = [HumanMessage(question)]
    calls: list = []
    for _ in range(max_steps):
        reply = bound.invoke(messages)
        messages.append(reply)
        if not reply.tool_calls:
            return calls, str(reply.content)
        for call in reply.tool_calls:
            calls.append(call)
            result = TOOLS[call["name"]].invoke(call["args"])
            messages.append(ToolMessage(str(result), tool_call_id=call["id"]))
    return calls, ""


def _ask_and_print(llm: ChatOllama, question: str) -> None:
    calls, answer = run_tool_loop(llm, question)
    for call in calls:
        print(f"tool_call: {call['name']}({call['args']})")
    print(f"answer: {answer}")


def run_interactive_loop(llm: ChatOllama, initial_question: str = "") -> None:
    """Continuously prompt for questions and print tool calls and answers."""
    print("Interactive mode (type 'exit' or 'quit', or press Ctrl+D to stop).")
    pending = initial_question.strip()
    while True:
        if pending:
            question = pending
            pending = ""
            print(f"\n> {question}")
        else:
            try:
                question = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not question:
                continue
            if question.lower() in {"exit", "quit", "q", "/exit", "/quit"}:
                break
        try:
            _ask_and_print(llm, question)
        except Exception as exc:
            print(f"error: {exc}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run manual questions against the Ollama agent.")
    parser.add_argument("question", nargs="*", help="Single question to ask (omit for loop mode).")
    parser.add_argument(
        "-l",
        "--loop",
        "-i",
        "--interactive",
        action="store_true",
        help="Stay in an interactive loop to ask questions continuously.",
    )
    args = parser.parse_args()

    question = " ".join(args.question).strip()
    print(f"model={MODEL} base_url={BASE_URL}")
    client = make_llm()
    if args.loop or not question:
        run_interactive_loop(client, initial_question=question)
    else:
        _ask_and_print(client, question)
