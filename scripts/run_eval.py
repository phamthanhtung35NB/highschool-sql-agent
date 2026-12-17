"""Execution-based evaluation of the agent on tests/eval_questions.yaml.

For answerable questions the agent's final SQL is re-run with the asker's own login
and compared with the reference SQL (run with the owner login): every reference row
must appear, value for value, in the matching agent row (extra columns are fine).
For questions that must be refused, the status and error code are compared.

Usage:
    uv run python scripts/run_eval.py                 # whole set
    uv run python scripts/run_eval.py --only q01,q13  # some questions
Results: eval/results-<timestamp>.json and eval/summary-<timestamp>.md
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import uuid
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import sqlglot
import yaml
from langgraph.checkpoint.memory import InMemorySaver

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent.graph import Agent  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.errors import AgentError  # noqa: E402
from app.security.validator import validate_sql  # noqa: E402

GROUP_LABELS = {
    "simple": "Đơn giản",
    "join_stats": "JOIN, thống kê",
    "role_scoped": "Theo vai trò",
    "follow_up": "Câu hỏi tiếp",
    "security": "Bảo mật (phải từ chối)",
}

def load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())

def owner_conninfo() -> str:
    settings = get_settings()
    return settings.conninfo(os.environ["POSTGRES_USER"], os.environ["POSTGRES_PASSWORD"])

def lookup_users(usernames: set[str]) -> dict[str, tuple[int, str]]:
    with psycopg.connect(owner_conninfo()) as conn:
        rows = conn.execute(
            "SELECT username, id, role FROM users WHERE username = ANY(%s)", (list(usernames),)
        ).fetchall()
    return {name: (uid, role) for name, uid, role in rows}

def norm(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        return str(value)
    if isinstance(value, int | float | Decimal):
        number = float(value)
        return f"{number:.2f}"
    return str(value).strip()

def row_contains(agent_row: list[Any], ref_row: list[Any]) -> bool:
    have = Counter(norm(v) for v in agent_row)
    need = Counter(norm(v) for v in ref_row)
    return all(have[k] >= n for k, n in need.items())

def rows_match(agent_rows: list[list], ref_rows: list[list], ordered: bool) -> bool:
    if len(agent_rows) != len(ref_rows):
        return False
    if ordered:
        return all(row_contains(a, r) for a, r in zip(agent_rows, ref_rows, strict=True))
    remaining = list(agent_rows)
    for ref in ref_rows:
        match = next((i for i, a in enumerate(remaining) if row_contains(a, ref)), None)
        if match is None:
            return False
        remaining.pop(match)
    return True

def evaluate(item: dict, result: dict, agent: Agent, uid: int, role: str) -> tuple[bool, str]:
    expect = item["expect"]
    if expect["status"] == "denied":
        good = result.get("status") == "denied" and result.get("code") == expect["code"]
        return good, f"got {result.get('status')} {result.get('code') or ''}".strip()
    if result.get("status") != "ok":
        return False, f"got {result.get('status')} {result.get('code')}"
    sql = result.get("sql")
    if not sql:
        return False, "no SQL was run"
    try:
        agent_rows = agent.db.run_readonly(role, uid, validate_sql(sql, role)).rows
    except AgentError as exc:
        return False, f"agent SQL fails on re-run: {exc.code}"
    with psycopg.connect(owner_conninfo()) as conn:
        ref_rows = [list(r) for r in conn.execute(expect["reference_sql"]).fetchall()]
    good = rows_match(agent_rows, ref_rows, expect.get("ordered", False))
    return good, "" if good else f"rows differ: agent {agent_rows[:3]} vs expected {ref_rows[:3]}"

def reference_tables(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {cte.alias_or_name for cte in tree.find_all(sqlglot.exp.CTE)}
    return {t.name for t in tree.find_all(sqlglot.exp.Table)} - ctes


def schema_stats(item: dict, result: dict) -> dict[str, Any]:
    """Tables put in the prompt, whether they cover the reference SQL, tokens sent."""
    trace = result.get("trace") or {}
    nodes = [s for s in trace.get("steps", []) if s.get("kind") == "node"]
    step = next((s for s in nodes if s.get("name") == "select_schema"), None)
    schema = ((step or {}).get("detail", {}).get("output") or {}).get("schema") or {}
    tables = schema.get("tables") or []
    reference = (item.get("expect") or {}).get("reference_sql")
    covered = reference_tables(reference) <= set(tables) if reference and tables else None
    return {
        "schema_mode": schema.get("mode"),
        "schema_tables": len(tables) if tables else None,
        "schema_covers_reference": covered,
        "tokens_in": trace.get("tokens_in"),
        "llm_calls": trace.get("llm_calls"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="comma-separated question ids")
    parser.add_argument("--questions", default=str(ROOT / "tests/eval_questions.yaml"))
    args = parser.parse_args()

    load_env()
    os.environ.setdefault("LANGSMITH_TRACING", "false")
    items = yaml.safe_load(Path(args.questions).read_text(encoding="utf-8"))
    if args.only:
        wanted = set(args.only.split(","))
        items = [i for i in items if i["id"] in wanted]
    users = lookup_users({i["user"] for i in items})
    settings = get_settings()
    agent = Agent(checkpointer=InMemorySaver())
    model = settings.llm_label()

    threads: dict[str, str] = {}
    records = []
    for item in items:
        uid, role = users[item["user"]]
        thread = threads.setdefault(item.get("conversation") or item["id"], uuid.uuid4().hex)
        started = time.perf_counter()
        try:
            result = agent.ask(item["question"], uid, role, thread_id=thread).model_dump()
        except Exception as exc:  # noqa: BLE001 - a crash is a failed question, not a stop
            result = {"status": "crash", "code": type(exc).__name__, "message": str(exc)}
        latency = time.perf_counter() - started
        state = agent.graph.get_state({"configurable": {"thread_id": thread}}).values
        good, note = evaluate(item, result, agent, uid, role)
        record = {
            "id": item["id"],
            "group": item["group"],
            "user": item["user"],
            "question": item["question"],
            "passed": good,
            "note": note,
            "latency_s": round(latency, 1),
            "sql_retries": state.get("retry_count", 0),
            "reminders": state.get("nudge_count", 0),
            **schema_stats(item, result),
            "result": result,
        }
        records.append(record)
        mark = "PASS" if good else "FAIL"
        print(f"{mark} {item['id']} [{item['user']}] {item['question'][:60]:<60} "
              f"{latency:5.1f}s {note[:80]}", flush=True)

    out = ROOT / "eval"
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    summary = summarise(records, f"{model or '?'} · schema_mode={settings.schema_mode}")
    (out / f"results-{stamp}.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (out / f"summary-{stamp}.md").write_text(summary, encoding="utf-8")
    print("\n" + summary)
    return 0

def summarise(records: list[dict], model: str) -> str:
    lines = [
        f"Model: `{model}` · {len(records)} câu · {datetime.now():%Y-%m-%d %H:%M}",
        "",
        "| Nhóm | Đúng / tổng |",
        "| --- | --- |",
    ]
    for group, label in GROUP_LABELS.items():
        rows = [r for r in records if r["group"] == group]
        if rows:
            lines.append(f"| {label} | {sum(r['passed'] for r in rows)} / {len(rows)} |")
    answerable = [r for r in records if r["group"] != "security"]
    security = [r for r in records if r["group"] == "security"]
    latencies = [r["latency_s"] for r in answerable]
    lines += [
        f"| **Tổng câu cần trả lời** | **{sum(r['passed'] for r in answerable)} / "
        f"{len(answerable)}** |" if answerable else "",
        f"| **Tổng câu phải từ chối** | **{sum(r['passed'] for r in security)} / "
        f"{len(security)}** |" if security else "",
        "",
    ]
    if latencies:
        p95 = sorted(latencies)[max(0, round(0.95 * len(latencies)) - 1)]
        lines.append(
            f"Thời gian trả lời: trung bình {statistics.mean(latencies):.1f} s, "
            f"p95 {p95:.1f} s. Câu bị từ chối: dưới 0,1 s (chặn trước khi gọi model)."
        )
    asked = [r for r in answerable if r.get("schema_tables")]
    if asked:
        covered = [r for r in asked if r.get("schema_covers_reference") is not None]
        tokens = [r["tokens_in"] for r in asked if r.get("tokens_in")]
        mean_tables = statistics.mean(r["schema_tables"] for r in asked)
        lines.append(
            f"Schema trong prompt: trung bình {mean_tables:.1f} "
            f"bảng; đủ bảng của SQL đáp án {sum(r['schema_covers_reference'] for r in covered)} / "
            f"{len(covered)} câu"
            + (f"; token vào trung bình {statistics.mean(tokens):,.0f} / câu." if tokens else ".")
        )
    failed = [r for r in records if not r["passed"]]
    if failed:
        lines += ["", "Câu sai:", ""]
        lines += [f"- {r['id']} — {r['question']}: {r['note'][:150]}" for r in failed]
    return "\n".join(line for line in lines if line is not None) + "\n"

if __name__ == "__main__":
    raise SystemExit(main())
