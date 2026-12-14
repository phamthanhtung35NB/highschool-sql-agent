"""LangGraph workflow.

START -> load_context -> guard -> (refuse | agent)
agent -> (tools | respond)
tools -> (agent | refuse)
refuse -> END ; respond -> END
"""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from app.agent.context import load_profile
from app.agent.prompts import build_system_prompt
from app.agent.state import AgentState
from app.agent.tools import SchemaCatalog, identity, make_tools
from app.config import Settings, get_settings
from app.db import Database
from app.errors import AgentError, ErrorCode
from app.llm import build_chat_model

# Interim write filter; replaced by the full guard in the security phase.
_WRITE_INTENT = re.compile(
    r"\b(insert|update|delete|drop|truncate|alter|grant)\b"
    r"|^\s*(?:hãy\s+|giúp\s+(?:tôi|em|mình)\s+|làm ơn\s+)?"
    r"(?:xóa|xoá|sửa|cập nhật|thêm|chỉnh|đổi)\b",
    re.IGNORECASE,
)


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
            "profile": load_profile(self.db, role, user_id),
            "intent": None,
            "retry_count": 0,
            "error": None,
            "result": None,
        }

    def guard(self, state: AgentState) -> dict[str, Any]:
        question = _last_human_text(state)
        if _WRITE_INTENT.search(question):
            return {"intent": "write", "error": AgentError(ErrorCode.FORBIDDEN_WRITE).to_dict()}
        return {"intent": "query"}

    def agent(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        schema = self.catalog.overview(state["role"], state["user_id"])
        system = SystemMessage(build_system_prompt(state["profile"], schema, state.get("last_sql")))
        reply = self.llm.invoke([system, *state["messages"]], config)
        return {"messages": [reply]}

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
            try:
                if tool is None:
                    raise AgentError(ErrorCode.INVALID_SQL, detail=f"unknown tool {call['name']}")
                content = tool.invoke(call["args"], config)
                if call["name"] == "run_sql_query":
                    update["last_row_count"] = json.loads(content)["row_count"]
            except (AgentError, ValidationError) as exc:
                err = (
                    exc
                    if isinstance(exc, AgentError)
                    else AgentError(ErrorCode.INVALID_SQL, detail=f"invalid tool arguments: {exc}")
                )
                content = json.dumps(
                    {"error": str(err.code), "detail": err.detail}, ensure_ascii=False
                )
                if err.code == ErrorCode.INVALID_SQL:
                    retries += 1
                    if retries >= self.settings.max_sql_retries:
                        update["error"] = err.to_dict()
                else:
                    update["error"] = err.to_dict()  # permission or timeout: stop, no retry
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
            }
        }

    def refuse(self, state: AgentState) -> dict[str, Any]:
        error = state["error"] or AgentError(ErrorCode.INVALID_SQL).to_dict()
        return {
            "messages": [AIMessage(error["message"])],
            "result": {**error, "sql": state.get("last_sql")},
        }

    # -- routing ------------------------------------------------------------------

    @staticmethod
    def _after_guard(state: AgentState) -> str:
        return "refuse" if state.get("error") else "agent"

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
        graph.add_node("agent", self.agent)
        graph.add_node("tools", self.call_tools)
        graph.add_node("respond", self.respond)
        graph.add_node("refuse", self.refuse)
        graph.add_edge(START, "load_context")
        graph.add_edge("load_context", "guard")
        graph.add_conditional_edges("guard", self._after_guard, ["agent", "refuse"])
        graph.add_conditional_edges("agent", self._after_agent, ["tools", "respond"])
        graph.add_conditional_edges("tools", self._after_tools, ["agent", "refuse"])
        graph.add_edge("respond", END)
        graph.add_edge("refuse", END)
        return graph

    # -- entry point --------------------------------------------------------------

    def ask(self, question: str, user_id: int, role: str, thread_id: str = "default") -> dict:
        config: RunnableConfig = {
            "configurable": {"user_id": user_id, "role": role, "thread_id": thread_id},
            "recursion_limit": 25,
        }
        state = self.graph.invoke({"messages": [HumanMessage(question)]}, config)
        return state["result"]


def _last_human_text(state: AgentState) -> str:
    for message in reversed(state["messages"]):
        if isinstance(message, HumanMessage):
            return str(message.content)
    return ""
