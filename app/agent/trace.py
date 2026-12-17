"""In-app trace of one question: the timed steps the UI draws as a timeline.

A LangChain callback handler attached to the run config by Agent.ask(). LangGraph
reports each node as a child run of the graph, the model and the tools as child
runs of their node; the guard, the validator and the database report through
custom events (`emit`). Only names, timings, counts, SQL and error codes are
kept: never the system prompt, message text or result rows.
"""

from __future__ import annotations

import threading
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler, dispatch_custom_event
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import LLMResult
from langchain_core.runnables import RunnableConfig

from app.agent.models import TraceStep, TurnTrace

# Custom event names; the payload of each becomes the detail of one step.
EVENT_GUARD = "trace:guard"
EVENT_VALIDATOR = "trace:validator"
EVENT_DB = "trace:db"
EVENT_NUDGE = "trace:nudge"

_EVENT_KIND = {EVENT_GUARD: "guard", EVENT_VALIDATOR: "validator", EVENT_DB: "db"}

# Longest string kept in a step detail (SQL, tool arguments, error details).
MAX_TEXT = 2000

# Longest message text kept in a node input or output.
MAX_MESSAGE = 600

# Longest message text kept for what a model call was sent and returned.
MAX_LLM_MESSAGE = 1500

# Longest system prompt kept (stored once per turn).
MAX_SYSTEM_PROMPT = 20_000

# Most items kept in a list of a step detail (messages sent to the model...).
MAX_ITEMS = 60

# State fields shown in node inputs and outputs, besides messages and profile.
_STATE_FIELDS = (
    "user_id", "role", "session_id", "intent", "last_sql", "previous_sql",
    "retry_count", "nudge_count", "last_row_count", "error", "schema",
)
_PROFILE_FIELDS = ("who", "school_year", "semester", "class_name", "homeroom", "teaching")


def emit(name: str, data: dict[str, Any], config: RunnableConfig) -> None:
    """Report a step from inside a node or tool. Never fails the caller."""
    try:
        dispatch_custom_event(name, data, config=config)
    except Exception:  # noqa: BLE001 - tracing must not break a run (e.g. no parent run)
        pass


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + "…"
    if isinstance(value, dict):
        return {k: _clip(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip(v) for v in value[:MAX_ITEMS]]
    return value


def _short(text: str, limit: int = MAX_MESSAGE) -> str:
    return text if len(text) <= limit else text[:limit] + "…"

def _message(message: BaseMessage, limit: int = MAX_MESSAGE) -> dict[str, Any]:
    item: dict[str, Any] = {"type": message.type}
    if isinstance(message, ToolMessage):
        item["tool"] = message.name
    elif message.name:
        item["name"] = message.name
    content = str(message.content)
    if content:
        item["content"] = _short(content, limit)
    if isinstance(message, AIMessage) and message.tool_calls:
        item["tool_calls"] = [{"name": c["name"], "args": c["args"]} for c in message.tool_calls]
    return item

def _preview(value: Any) -> Any:
    """Column names and row count only: the rows themselves stay out of the trace."""
    if not isinstance(value, dict):
        return value
    rows = value.get("rows")
    return {
        "columns": value.get("columns"),
        "rows": len(rows) if isinstance(rows, list) else rows,
        "truncated": value.get("truncated"),
    }

def summarize_state(value: Any, *, is_input: bool) -> dict[str, Any]:
    """What a node received (the state) or returned (its update), kept short.

    Inputs keep only the messages of the current question; outputs keep the
    messages the node added. The system prompt is never part of the state.
    """
    if not isinstance(value, dict):
        return {}
    summary: dict[str, Any] = {}
    messages = [m for m in value.get("messages") or [] if isinstance(m, BaseMessage)]
    if messages:
        if is_input:
            start = max(
                (i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0
            )
            summary["messages_total"] = len(messages)
            messages = messages[start:]
        summary["messages"] = [_message(m) for m in messages]
    # Identity and the chosen schema are shown where they are produced (output only).
    fields = _STATE_FIELDS if not is_input else [f for f in _STATE_FIELDS[3:] if f != "schema"]
    for key in fields:
        if value.get(key) is not None:
            summary[key] = value[key]
    if not is_input and isinstance(value.get("profile"), dict):
        profile = value["profile"]
        summary["profile"] = {k: profile[k] for k in _PROFILE_FIELDS if profile.get(k)}
    if value.get("last_preview") is not None:
        summary["last_preview"] = _preview(value["last_preview"])
    if isinstance(value.get("result"), dict):
        result = {k: v for k, v in value["result"].items() if v is not None and k != "trace"}
        if "preview" in result:
            result["preview"] = _preview(result["preview"])
        summary["result"] = result
    return summary

def _ns_to_ms(value: Any) -> int | None:
    return round(value / 1_000_000) if isinstance(value, int | float) else None


class TraceRecorder(BaseCallbackHandler):
    """Collects the steps of one graph run; read the result with `trace()`."""

    raise_error = False  # a tracing bug must never fail the answer

    def __init__(self) -> None:
        self._t0 = time.perf_counter()
        self._lock = threading.Lock()
        self._root: UUID | None = None
        self._parents: dict[UUID, UUID | None] = {}  # every run seen -> its parent run
        self._open: dict[UUID, tuple[int, float]] = {}  # run -> (step index, start)
        self._step_of: dict[UUID, int] = {}
        self._llm_in_node: dict[int, int] = {}  # node step -> LLM calls so far
        self.steps: list[TraceStep] = []
        self.nudges = 0
        self.system_prompt: str | None = None

    # -- helpers ------------------------------------------------------------------

    def _ms(self, at: float | None = None) -> int:
        return round(((at or time.perf_counter()) - self._t0) * 1000)

    def _parent_step(self, run_id: UUID | None) -> int | None:
        """Nearest ancestor run that has a step (runs like the tool binding have none)."""
        seen = 0
        while run_id is not None and seen < 50:
            if run_id in self._step_of:
                return self._step_of[run_id]
            run_id = self._parents.get(run_id)
            seen += 1
        return None

    def _start(
        self, run_id: UUID, parent_run_id: UUID | None, kind: str, name: str, **detail: Any
    ) -> int:
        now = time.perf_counter()
        step = TraceStep(
            kind=kind,  # type: ignore[arg-type]
            name=name,
            start_ms=self._ms(now),
            duration_ms=0,
            parent=self._parent_step(parent_run_id),
            detail=_clip(detail),
        )
        self.steps.append(step)
        index = len(self.steps) - 1
        self._parents[run_id] = parent_run_id
        self._step_of[run_id] = index
        self._open[run_id] = (index, now)
        return index

    def _end(self, run_id: UUID, error: BaseException | None = None, **detail: Any) -> None:
        opened = self._open.pop(run_id, None)
        if opened is None:
            return
        index, started = opened
        step = self.steps[index]
        step.duration_ms = round((time.perf_counter() - started) * 1000)
        if error is not None:
            step.status = "error"
            code = getattr(error, "code", None)
            detail.setdefault("error", str(code) if code else type(error).__name__)
        step.detail.update(_clip(detail))

    # -- graph and nodes ----------------------------------------------------------------

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: Any,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        with self._lock:
            if self._root is None and parent_run_id is None:
                self._root = run_id
                return
            if parent_run_id is not None and parent_run_id == self._root:
                name = (metadata or {}).get("langgraph_node") or kwargs.get("name") or "node"
                self._start(
                    run_id, parent_run_id, "node", str(name),
                    input=summarize_state(inputs, is_input=True),
                )
            else:
                self._parents[run_id] = parent_run_id  # routing functions, sequences

    def on_chain_end(self, outputs: Any, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            if run_id in self._open and self.steps[self._open[run_id][0]].kind == "node":
                self._end(run_id, output=summarize_state(outputs, is_input=False))
            else:
                self._end(run_id)

    def on_chain_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            self._end(run_id, error)

    # -- model ----------------------------------------------------------------------

    def on_chat_model_start(
        self,
        serialized: dict[str, Any] | None,
        messages: list[list[Any]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        sent: list[dict[str, Any]] = []
        for message in messages[0] if messages else []:
            if isinstance(message, SystemMessage):
                # The full text is kept once per turn; each call only refers to it.
                if self.system_prompt is None:
                    self.system_prompt = _short(str(message.content), MAX_SYSTEM_PROMPT)
                sent.append({"type": "system", "chars": len(str(message.content))})
            else:
                sent.append(_message(message, MAX_LLM_MESSAGE))
        tools = [
            (t.get("function") or {}).get("name") or t.get("name")
            for t in (kwargs.get("invocation_params") or {}).get("tools") or []
            if isinstance(t, dict)
        ]
        with self._lock:
            node = self._parent_step(parent_run_id)
            calls = self._llm_in_node.get(node, 0) if node is not None else 0
            if node is not None:
                self._llm_in_node[node] = calls + 1
            self._start(
                run_id,
                parent_run_id,
                "llm",
                # A second call inside the same agent step is the retry after a reminder.
                "llm (sau nhắc)" if calls else "llm",
                messages=len(sent),
                sent=sent,
                tools=tools,
            )

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        detail: dict[str, Any] = {}
        generation = response.generations[0][0] if response.generations else None
        message = getattr(generation, "message", None)
        if message is not None:
            usage = getattr(message, "usage_metadata", None) or {}
            detail["tokens_in"] = usage.get("input_tokens")
            detail["tokens_out"] = usage.get("output_tokens")
            calls = getattr(message, "tool_calls", None) or []
            if calls:
                detail["tool_calls"] = [
                    {"name": c["name"], "args": c.get("args", {})} for c in calls
                ]
            else:
                detail["answer_chars"] = len(str(message.content))
            if str(message.content):
                detail["content"] = _short(str(message.content), MAX_LLM_MESSAGE)
            meta = getattr(message, "response_metadata", None) or {}
            # Ollama reports where the time went, in nanoseconds.
            for key, label in (
                ("load_duration", "load_ms"),
                ("prompt_eval_duration", "prompt_ms"),
                ("eval_duration", "generate_ms"),
            ):
                value = _ns_to_ms(meta.get(key))
                if value is not None:
                    detail[label] = value
        with self._lock:
            self._end(run_id, **{k: v for k, v in detail.items() if v is not None})

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            self._end(run_id, error)

    # -- tools ------------------------------------------------------------------------

    def on_tool_start(
        self,
        serialized: dict[str, Any] | None,
        input_str: str,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        name = (serialized or {}).get("name") or kwargs.get("name") or "tool"
        args = {k: v for k, v in (inputs or {}).items() if k != "config"}
        with self._lock:
            # run_sql_query's SQL is shown by its validator step.
            self._start(run_id, parent_run_id, "tool", str(name), **(
                {} if name == "run_sql_query" else {"args": args}
            ))

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            self._end(run_id)

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            self._end(run_id, error)

    # -- events from nodes and tools ----------------------------------------------------

    def on_custom_event(
        self, name: str, data: Any, *, run_id: UUID, **kwargs: Any
    ) -> None:
        if name == EVENT_NUDGE:
            with self._lock:
                self.nudges += 1
            return
        kind = _EVENT_KIND.get(name)
        if kind is None or not isinstance(data, dict):
            return
        detail = dict(data)
        duration = int(detail.pop("ms", 0) or 0)
        status = "error" if detail.get("error") else "ok"
        with self._lock:
            parent = self._parent_step(run_id)
            # Tools receive their node's config, so events arrive with the node as
            # parent: attach them to the tool still running under that node.
            running = [
                index
                for index, _ in self._open.values()
                if self.steps[index].kind == "tool" and self.steps[index].parent == parent
            ]
            if running:
                parent = max(running)
            start = max(self._ms() - duration, 0)
            if parent is not None:
                start = max(start, self.steps[parent].start_ms)  # never before its parent
            self.steps.append(
                TraceStep(
                    kind=kind,  # type: ignore[arg-type]
                    name=kind,
                    start_ms=start,
                    duration_ms=duration,
                    status=status,
                    parent=parent,
                    detail=_clip(detail),
                )
            )

    # -- result ---------------------------------------------------------------------------

    def trace(self, model: str) -> TurnTrace:
        with self._lock:
            steps = sorted(self.steps, key=lambda s: s.start_ms)
            # Sorting moves steps: remap parent indexes to the new positions.
            position = {id(step): i for i, step in enumerate(steps)}
            original = list(self.steps)
            steps = [
                step.model_copy(
                    update={
                        "parent": position[id(original[step.parent])]
                        if step.parent is not None
                        else None
                    }
                )
                for step in steps
            ]
            llm = [s for s in steps if s.kind == "llm"]
            db = [s for s in steps if s.kind == "db"]
            return TurnTrace(
                model=model,
                total_ms=self._ms(),
                path=[s.name for s in steps if s.kind == "node"],
                llm_calls=len(llm),
                llm_ms=sum(s.duration_ms for s in llm),
                db_ms=sum(s.duration_ms for s in db),
                tokens_in=sum(int(s.detail.get("tokens_in") or 0) for s in llm),
                tokens_out=sum(int(s.detail.get("tokens_out") or 0) for s in llm),
                sql_runs=len(db),
                sql_errors=sum(
                    1 for s in steps if s.kind in ("validator", "db") and s.status == "error"
                ),
                nudges=self.nudges,
                system_prompt=self.system_prompt,
                steps=steps,
            )
