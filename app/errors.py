"""Error codes returned to users when the agent refuses or fails."""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    FORBIDDEN_WRITE = "FORBIDDEN_WRITE"
    FORBIDDEN_SCOPE = "FORBIDDEN_SCOPE"
    INVALID_SQL = "INVALID_SQL"
    QUERY_TIMEOUT = "QUERY_TIMEOUT"
    SESSION_NOT_OWNED = "SESSION_NOT_OWNED"


# Refusals caused by the request itself, as opposed to failures while answering it.
DENIED_CODES = {ErrorCode.FORBIDDEN_WRITE, ErrorCode.FORBIDDEN_SCOPE, ErrorCode.SESSION_NOT_OWNED}

DEFAULT_MESSAGES = {
    ErrorCode.FORBIDDEN_WRITE: (
        "Hệ thống chỉ cho phép tra cứu, không thể thêm, sửa hoặc xóa dữ liệu."
    ),
    ErrorCode.FORBIDDEN_SCOPE: "Bạn không có quyền xem dữ liệu này.",
    ErrorCode.INVALID_SQL: (
        "Không tạo được truy vấn hợp lệ cho câu hỏi này. Bạn thử diễn đạt lại nhé."
    ),
    ErrorCode.QUERY_TIMEOUT: "Truy vấn chạy quá lâu nên đã bị dừng. Bạn thử thu hẹp câu hỏi nhé.",
    ErrorCode.SESSION_NOT_OWNED: "Phiên hội thoại này không thuộc về bạn.",
}


class AgentError(Exception):
    """A refusal or failure with a stable code.

    ``message`` is shown to the user (Vietnamese); ``detail`` is technical and is
    only given to the LLM (so it can fix its SQL) and to logs.
    """

    def __init__(self, code: ErrorCode, message: str | None = None, detail: str | None = None):
        self.code = code
        self.message = message or DEFAULT_MESSAGES[code]
        self.detail = detail
        super().__init__(f"{code}: {detail or self.message}")

    @property
    def status(self) -> str:
        return "denied" if self.code in DENIED_CODES else "error"

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "code": str(self.code), "message": self.message}
