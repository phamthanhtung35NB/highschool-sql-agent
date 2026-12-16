"""Typed values exchanged between the agent and its callers.

The graph state stores their plain-dict form (model_dump) so the checkpointer can
persist it; these classes are used at the boundaries: load_profile() returns a
Profile, Agent.ask() returns an AgentResult.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class TeacherScope(BaseModel):
    """Classes a teacher heads or teaches, per school year; used by the guard."""

    # school year -> class names
    homeroom: dict[str, list[str]] = Field(default_factory=dict)
    # school year -> class name -> subject codes
    taught: dict[str, dict[str, list[str]]] = Field(default_factory=dict)

class Profile(BaseModel):
    """Who is asking and when: what the prompt and the guard need before any tool call."""

    today: str
    who: str  # description of the caller written for the prompt
    # Calendar
    school_year: str | None = None
    previous_school_year: str | None = None
    semester: str = ""
    semester_lines: str = ""  # every semester with its id, current one marked
    current_semester_id: int | None = None
    current_start: str = ""
    current_end: str = ""
    previous_year_term2_id: int | None = None
    # Students and teachers
    code: str | None = None
    name: str | None = None
    # Students
    student_id: int | None = None
    class_name: str | None = None
    # Teachers
    teacher_id: int | None = None
    homeroom: list[str] = Field(default_factory=list)
    teaching: list[str] = Field(default_factory=list)
    scope: TeacherScope = Field(default_factory=TeacherScope)

class ResultPreview(BaseModel):
    columns: list[str] = Field(description="Tên cột của kết quả truy vấn.")
    rows: list[list[Any]] = Field(description="Tối đa 20 dòng đầu của kết quả.")
    truncated: bool = Field(description="`true` nếu truy vấn trả nhiều hơn 100 dòng và đã bị cắt.")

class TraceStep(BaseModel):
    """One timed step of a turn: a graph node, an LLM call, a tool, the validator..."""

    kind: Literal["node", "guard", "llm", "tool", "validator", "db"]
    name: str
    start_ms: int = Field(description="Thời điểm bắt đầu, tính từ đầu lượt (ms).")
    duration_ms: int
    status: Literal["ok", "error"] = "ok"
    parent: int | None = Field(None, description="Chỉ số của bước cha trong `steps`.")
    detail: dict[str, Any] = Field(default_factory=dict)

class TurnTrace(BaseModel):
    """The steps of one question, recorded in the app for the UI timeline."""

    model: str = Field(description="Profile và model LLM đã dùng.")
    total_ms: int
    path: list[str] = Field(description="Các node đã chạy theo thứ tự.")
    llm_calls: int = 0
    llm_ms: int = 0
    db_ms: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    sql_runs: int = Field(0, description="Số câu SQL đã gửi tới database.")
    sql_errors: int = Field(0, description="Số câu SQL bị validator hoặc database trả lỗi.")
    nudges: int = Field(0, description="Số lần nhắc model chạy truy vấn.")
    system_prompt: str | None = Field(
        None, description="System prompt gửi cho model ở lượt này (lưu một lần)."
    )
    steps: list[TraceStep] = Field(default_factory=list)

class AgentResult(BaseModel):
    """The outcome of one question: an answer, or a refusal / failure with a code."""

    status: Literal["ok", "denied", "error"] = Field(
        description="`ok`: có câu trả lời. `denied`: bị từ chối (ghi dữ liệu, vượt quyền). "
        "`error`: không trả lời được (SQL lỗi sau 3 lần sửa, truy vấn quá lâu, sự cố)."
    )
    answer: str | None = Field(None, description="Câu trả lời bằng tiếng Việt (khi `ok`).")
    sql: str | None = Field(None, description="Câu SQL đã chạy (hoặc bị chặn) cho câu hỏi này.")
    row_count: int | None = Field(None, description="Số dòng truy vấn trả về.")
    preview: ResultPreview | None = Field(None, description="Các dòng đầu của kết quả.")
    code: str | None = Field(
        None,
        description="Mã lỗi khi `denied`/`error`: `FORBIDDEN_WRITE`, `FORBIDDEN_SCOPE`, "
        "`INVALID_SQL`, `QUERY_TIMEOUT`, `INTERNAL`.",
    )
    message: str | None = Field(None, description="Thông báo khi bị từ chối hoặc lỗi.")
    trace: TurnTrace | None = Field(
        None, description="Các bước của lượt này, để vẽ dòng thời gian."
    )
