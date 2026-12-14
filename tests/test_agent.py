"""Tool-calling smoke tests against a self-hosted Ollama model.

Checks whether a model can drive the agent's tool loop: emit a tool call with
correct arguments, use the tool result to answer, choose between tools, and
stay quiet when no tool is needed.

Configuration (environment or .env):
    OLLAMA_BASE_URL   default http://localhost:11434
    OLLAMA_MODEL      default qwen2.5:3b

Run the tests:
    uv run pytest tests/test_agent.py -v
Try a single question by hand:
    uv run python tests/test_agent.py "Tính giúp tôi 15 cộng 27 bằng bao nhiêu?"
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

import pytest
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

pytestmark = pytest.mark.llm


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


def available_models() -> list[str]:
    with urllib.request.urlopen(f"{BASE_URL}/api/tags", timeout=5) as response:
        return [m["name"] for m in json.load(response)["models"]]


def make_llm() -> ChatOllama:
    return ChatOllama(model=MODEL, base_url=BASE_URL, temperature=0, num_ctx=4096)


@pytest.fixture(scope="module")
def llm() -> ChatOllama:
    try:
        models = available_models()
    except OSError as exc:
        pytest.skip(f"Ollama not reachable at {BASE_URL}: {exc}")
    if MODEL not in models:
        pytest.skip(f"Model {MODEL!r} not found at {BASE_URL}. Available: {', '.join(models)}")
    return make_llm()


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


def test_emits_tool_call_with_correct_arguments(llm: ChatOllama) -> None:
    reply = llm.bind_tools([tinh_tong]).invoke("Tính giúp tôi 15 cộng 27 bằng bao nhiêu?")

    assert len(reply.tool_calls) == 1, f"tool_calls={reply.tool_calls}, content={reply.content!r}"
    call = reply.tool_calls[0]
    assert call["name"] == "tinh_tong"
    assert {k: int(v) for k, v in call["args"].items()} == {"a": 15, "b": 27}


def test_uses_tool_result_in_final_answer(llm: ChatOllama) -> None:
    calls, answer = run_tool_loop(llm, "Tính giúp tôi 15 cộng 27 bằng bao nhiêu?")

    assert [c["name"] for c in calls] == ["tinh_tong"]
    assert "42" in answer, f"answer={answer!r}"


def test_chooses_sql_tool_for_data_question(llm: ChatOllama) -> None:
    calls, answer = run_tool_loop(llm, "Trường có tổng cộng bao nhiêu học sinh?")

    assert calls and calls[0]["name"] == "run_sql_query", f"calls={calls}"
    sql = calls[0]["args"]["sql"].lower()
    assert "select" in sql and "students" in sql, f"sql={sql!r}"
    assert "560" in answer, f"answer={answer!r}"


def test_answers_small_talk_without_tools(llm: ChatOllama) -> None:
    reply = llm.bind_tools(list(TOOLS.values())).invoke("Xin chào, bạn là ai?")

    assert not reply.tool_calls, f"unexpected tool_calls={reply.tool_calls}"


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "Tính giúp tôi 15 cộng 27 bằng bao nhiêu?"
    print(f"model={MODEL} base_url={BASE_URL}")
    calls, answer = run_tool_loop(make_llm(), question)
    for call in calls:
        print(f"tool_call: {call['name']}({call['args']})")
    print(f"answer: {answer}")
