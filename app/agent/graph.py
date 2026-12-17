"""LangGraph workflow.

START -> load_context -> guard -> (refuse | help | select_schema)
select_schema -> agent
agent -> (tools | respond)
tools -> (agent | refuse)
refuse -> END ; help -> END ; respond -> END
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from app.agent.context import load_profile
from app.agent.help import help_text
from app.agent.models import AgentResult, Profile
from app.agent.prompts import (
    NUDGE_AFTER_ERROR,
    NUDGE_NO_QUERY,
    build_system_prompt,
    full_schema_block,
    retrieved_schema_block,
)
from app.agent.state import AgentState
from app.agent.tools import SchemaCatalog, identity, make_tools
from app.agent.trace import EVENT_GUARD, EVENT_NUDGE, TraceRecorder, emit
from app.config import Settings, get_settings
from app.db import Database
from app.errors import AgentError, ErrorCode
from app.llm import build_chat_model
from app.observability import log_request
from app.security.guard import check_request

log = logging.getLogger("app.agent")

# Reminders per question when the model answers in text instead of querying.
MAX_NUDGES = 2

# Names of the AI messages written by `refuse` and `explain`; prompts skip those turns.
REFUSAL = "refusal"
HELP = "help"

# Rows of the last query result returned to the caller for display.
PREVIEW_ROWS = 20


class Agent:
    def __init__(
        self,
        settings: Settings | None = None,
        db: Database | None = None,
        llm: BaseChatModel | None = None,
        checkpointer: BaseCheckpointSaver | None = None,
    ):
        self.settings = settings or get_settings()
        self.db = db or Database(self.settings)
        self.catalog = SchemaCatalog(self.db)
        self.tools = {t.name: t for t in make_tools(self.db, self.catalog)}
        self.llm = (llm or build_chat_model(self.settings)).bind_tools(list(self.tools.values()))
        self.graph = self._build().compile(checkpointer=checkpointer)

    # -- nodes ------------------------------------------------------------------

    def load_context(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        role, user_id = identity(config)
        return {
            "user_id": user_id,
            "role": role,
            "session_id": config.get("configurable", {}).get("thread_id"),
            # Stored as a dict: the checkpointer persists the state.
            "profile": load_profile(self.db, role, user_id).model_dump(),
            "intent": None,
            "schema": None,
            "retry_count": 0,
            "nudge_count": 0,
            # SQL of this turn starts empty; the last SQL that ran moves to previous_sql
            # so follow-up questions can build on it.
            "previous_sql": state.get("last_sql") or state.get("previous_sql"),
            "last_sql": None,
            "last_row_count": None,
            "last_preview": None,
            "error": None,
            "result": None,
        }

    def guard(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        started = time.perf_counter()
        humans = [m for m in state["messages"] if isinstance(m, HumanMessage)]
        question = str(humans[-1].content) if humans else ""
        previous = str(humans[-2].content) if len(humans) > 1 else ""
        profile = Profile.model_validate(state["profile"])
        decision = check_request(question, state["role"], profile, previous)
        event: dict[str, Any] = {
            "ms": round((time.perf_counter() - started) * 1000),
            "intent": "refused" if decision.error else decision.intent,
            "rule": decision.rule,
        }
        if decision.error is not None:
            event.update(denied=str(decision.error.code), message=decision.error.message)
        emit(EVENT_GUARD, event, config)
        if decision.error is not None:
            return {"intent": "refused", "error": decision.error.to_dict()}
        return {"intent": decision.intent}

    def select_schema(self, state: AgentState) -> dict[str, Any]:
        """Tables this question needs (schema_mode retrieve), or all of them (full)."""
        role, user_id = state["role"], state["user_id"]
        tables = list(self.catalog.tables(role, user_id))
        if self.settings.schema_mode == "full":
            return {"schema": {"mode": "full", "tables": tables}}
        humans = [m for m in state["messages"] if isinstance(m, HumanMessage)]
        question = str(humans[-1].content) if humans else ""
        previous = str(humans[-2].content) if len(humans) > 1 else ""
        selection = self.catalog.index(role, user_id).select(
            question, previous, state.get("previous_sql"), self.settings.schema_top_k
        )
        return {
            "schema": {
                "mode": "retrieve",
                "tables": selection.tables,
                "matched": selection.matched,
                "referenced": selection.referenced,
                "added_for_joins": selection.added_for_joins,
                "joins": selection.joins,
                "fallback": selection.fallback,
                "visible": len(tables),
            }
        }

    def _schema_block(self, state: AgentState) -> str:
        role, user_id = state["role"], state["user_id"]
        schema = state.get("schema") or {}
        if schema.get("mode") != "retrieve" or schema.get("fallback"):
            return full_schema_block(self.catalog.overview(role, user_id))
        return retrieved_schema_block(
            self.catalog.table_lines(role, user_id),
            self.catalog.tables(role, user_id),
            schema["tables"],
            schema["joins"],
            self.catalog.index(role, user_id).sql_aliases,
        )

    def agent(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        system = SystemMessage(
            build_system_prompt(
                Profile.model_validate(state["profile"]),
                self._schema_block(state),
                state.get("previous_sql"),
            )
        )
        history = [system, *prompt_history(state["messages"], self.settings.history_turns)]
        reply = self.llm.invoke(history, config)
        nudge = self._nudge_for(state, reply)
        if nudge is None:
            return {"messages": [reply]}
        # Ask once more; the rejected reply and the reminder are not kept in history.
        reason = "no_query" if nudge == NUDGE_NO_QUERY else "sql_error"
        emit(EVENT_NUDGE, {"reason": reason}, config)
        retry = self.llm.invoke([*history, reply, HumanMessage(nudge)], config)
        return {"messages": [retry], "nudge_count": state.get("nudge_count", 0) + 1}

    def _nudge_for(self, state: AgentState, reply: Any) -> str | None:
        """Reminder for small models that answer in text instead of querying.

        Returns None when the reply is acceptable: it calls a tool, the turn is not a
        data question, the reminder budget is spent, or a query already succeeded.
        """
        if not isinstance(reply, AIMessage) or reply.tool_calls:
            return None
        if state.get("intent") != "query" or state.get("nudge_count", 0) >= MAX_NUDGES:
            return None
        sql_results = [
            m
            for m in _messages_since_last_question(state)
            if isinstance(m, ToolMessage) and m.name == "run_sql_query"
        ]
        if not sql_results:
            return NUDGE_NO_QUERY
        error = _tool_error(sql_results[-1])
        if (
            error
            and error.get("error") == ErrorCode.INVALID_SQL
            and state.get("retry_count", 0) < self.settings.max_sql_retries
        ):
            return NUDGE_AFTER_ERROR.format(detail=error.get("detail") or error["error"])
        return None

    def call_tools(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        update: dict[str, Any] = {"messages": []}
        retries = state.get("retry_count", 0)
        for call in last.tool_calls:
            tool = self.tools.get(call["name"])
            if call["name"] == "run_sql_query":
                # Recorded before running, so refused or failing SQL is still reported.
                update["last_sql"] = call["args"].get("sql")
                update["last_row_count"] = None
                update["last_preview"] = None
            started = time.perf_counter()
            error_code = None
            try:
                if tool is None:
                    raise AgentError(ErrorCode.INVALID_SQL, detail=f"unknown tool {call['name']}")
                content = tool.invoke(call["args"], config)
                if call["name"] == "run_sql_query":
                    payload = json.loads(content)
                    update["last_row_count"] = payload["row_count"]
                    update["last_preview"] = {
                        "columns": payload["columns"],
                        "rows": payload["rows"][:PREVIEW_ROWS],
                        "truncated": payload["truncated"],
                    }
            except (AgentError, ValidationError) as exc:
                err = (
                    exc
                    if isinstance(exc, AgentError)
                    else AgentError(ErrorCode.INVALID_SQL, detail=f"invalid tool arguments: {exc}")
                )
                content = json.dumps(
                    {"error": str(err.code), "detail": err.detail}, ensure_ascii=False
                )
                error_code = str(err.code)
                if err.code == ErrorCode.INVALID_SQL:
                    retries += 1
                    if retries >= self.settings.max_sql_retries:
                        update["error"] = err.to_dict()
                else:
                    update["error"] = err.to_dict()  # permission or timeout: stop, no retry
            log.debug(
                "tool_call",
                extra={"fields": {
                    "tool": call["name"],
                    "args": call["args"],
                    "error_code": error_code,
                    "ms": round((time.perf_counter() - started) * 1000),
                }},
            )
            update["messages"].append(
                ToolMessage(content, tool_call_id=call["id"], name=call["name"])
            )
        update["retry_count"] = retries
        return update

    def respond(self, state: AgentState) -> dict[str, Any]:
        answer = str(state["messages"][-1].content).strip()
        return {
            "result": {
                "status": "ok",
                "answer": answer,
                "sql": state.get("last_sql"),
                "row_count": state.get("last_row_count"),
                "preview": state.get("last_preview"),
            }
        }

    def explain(self, state: AgentState) -> dict[str, Any]:
        answer = help_text(state["role"], Profile.model_validate(state["profile"]))
        return {
            # Named so later prompts leave this long fixed text out.
            "messages": [AIMessage(answer, name=HELP)],
            "result": {"status": "ok", "answer": answer},
        }

    def refuse(self, state: AgentState) -> dict[str, Any]:
        error = state["error"] or AgentError(ErrorCode.INVALID_SQL).to_dict()
        return {
            # Named so later prompts can leave the refused exchange out.
            "messages": [AIMessage(error["message"], name=REFUSAL)],
            "result": {**error, "sql": state.get("last_sql")},
        }

    # -- routing ------------------------------------------------------------------

    @staticmethod
    def _after_guard(state: AgentState) -> str:
        if state.get("error"):
            return "refuse"
        return "help" if state.get("intent") == "help" else "select_schema"

    @staticmethod
    def _after_agent(state: AgentState) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else "respond"

    @staticmethod
    def _after_tools(state: AgentState) -> str:
        return "refuse" if state.get("error") else "agent"

    def _build(self) -> StateGraph:
        graph = StateGraph(AgentState)
        graph.add_node("load_context", self.load_context)
        graph.add_node("guard", self.guard)
        graph.add_node("select_schema", self.select_schema)
        graph.add_node("agent", self.agent)
        graph.add_node("tools", self.call_tools)
        graph.add_node("respond", self.respond)
        graph.add_node("refuse", self.refuse)
        graph.add_node("help", self.explain)
        graph.add_edge(START, "load_context")
        graph.add_edge("load_context", "guard")
        graph.add_conditional_edges(
            "guard", self._after_guard, ["select_schema", "help", "refuse"]
        )
        graph.add_edge("select_schema", "agent")
        graph.add_conditional_edges("agent", self._after_agent, ["tools", "respond"])
        graph.add_conditional_edges("tools", self._after_tools, ["agent", "refuse"])
        graph.add_edge("respond", END)
        graph.add_edge("refuse", END)
        graph.add_edge("help", END)
        return graph

    # -- entry point --------------------------------------------------------------

    def ask(
        self,
        question: str,
        user_id: int,
        role: str,
        thread_id: str = "default",
        request_id: str | None = None,
    ) -> AgentResult:
        """Answer one question and write one summary log line for it."""
        request_id = request_id or uuid.uuid4().hex
        recorder = TraceRecorder()
        config: RunnableConfig = {
            "callbacks": [recorder],
            "configurable": {"user_id": user_id, "role": role, "thread_id": thread_id},
            "recursion_limit": 25,
            # LangSmith: one named trace per question, filterable by role and session.
            "run_name": "school-agent",
            "tags": [f"role:{role}"],
            "metadata": {
                "request_id": request_id,
                "session_id": thread_id,
                "user_id": user_id,
                "role": role,
            },
        }
        summary: dict[str, Any] = {
            "request_id": request_id,
            "session_id": thread_id,
            "user_id": user_id,
            "role": role,
            "question": question[:500],
        }
        started = time.perf_counter()
        try:
            state = self.graph.invoke({"messages": [HumanMessage(question)]}, config)
        except Exception:
            summary.update(status="error", error_code="INTERNAL")
            summary["latency_ms"] = round((time.perf_counter() - started) * 1000)
            log.exception("agent failed", extra={"fields": summary})
            log_request(summary)
            raise
        result = AgentResult.model_validate(state["result"])
        result.trace = recorder.trace(self.settings.llm_label())
        preview = state.get("last_preview") or {}
        summary.update(
            intent=state.get("intent"),
            status=result.status,
            error_code=result.code,
            sql=state.get("last_sql"),
            row_count=state.get("last_row_count"),
            truncated=preview.get("truncated"),
            retries=state.get("retry_count", 0),
            nudges=state.get("nudge_count", 0),
            llm_calls=result.trace.llm_calls,
            llm_ms=result.trace.llm_ms,
            db_ms=result.trace.db_ms,
            latency_ms=round((time.perf_counter() - started) * 1000),
        )
        log_request(summary)
        return result


def prompt_history(messages: list[Any], max_turns: int) -> list[Any]:
    """The conversation as the model sees it: the last `max_turns` turns, refusals left out.

    A turn starts at a user message, so a tool call is never cut off from its result.
    Refused turns are dropped: a small model otherwise mixes the refused request
    (e.g. another student's code) into the next answer.
    """
    turns: list[list[Any]] = []
    for message in messages:
        if isinstance(message, HumanMessage) or not turns:
            turns.append([])
        turns[-1].append(message)
    kept = [
        turn
        for turn in turns[:-1]
        if not any(isinstance(m, AIMessage) and m.name in (REFUSAL, HELP) for m in turn)
    ]
    kept = kept[-(max_turns - 1) :] if max_turns > 1 else []
    return [m for turn in [*kept, turns[-1]] for m in turn] if turns else []

def _messages_since_last_question(state: AgentState) -> list[Any]:
    messages = state["messages"]
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return messages[index + 1 :]
    return list(messages)

def _tool_error(message: ToolMessage) -> dict[str, Any] | None:
    try:
        payload = json.loads(str(message.content))
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) and "error" in payload else None
