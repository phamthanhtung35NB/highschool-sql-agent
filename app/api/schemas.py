"""Request and response models of the HTTP API, with the descriptions shown in Swagger."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.models import AgentResult

Role = Literal["admin", "teacher", "student"]

# -- system ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: Literal["ok"]


# -- auth -------------------------------------------------------------------------------


class LoginRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"username": "admin", "password": "demo123"},
                {"username": "gv01", "password": "demo123"},
                {"username": "hs001", "password": "demo123"},
            ]
        }
    )

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserInfo(BaseModel):
    username: str
    role: Role


class LoginResponse(BaseModel):
    access_token: str = Field(
        description="JWT. Gửi kèm mọi request sau: header `Authorization: Bearer <token>`."
    )
    token_type: Literal["bearer"]
    user: UserInfo


class MeResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "username": "gv01",
                    "role": "teacher",
                    "name": "Nguyễn Hoàng Hiếu",
                    "class_name": None,
                    "homeroom": ["11A1"],
                    "teaching": ["10A1 - Toán", "11A1 - Toán"],
                    "scope": "Chủ nhiệm: 11A1. Đang dạy: 10A1 - Toán, 11A1 - Toán. Xem điểm lớp "
                    "mình dạy, chuyên cần lớp chủ nhiệm; không xem khoản thu.",
                    "school_year": "2026-2027",
                    "semester": "học kỳ 1 năm học 2026-2027 (2026-09-05 → 2027-01-15)",
                }
            ]
        }
    )

    username: str
    role: Role
    name: str
    class_name: str | None = Field(None, description="Lớp năm học hiện tại (chỉ học sinh).")
    homeroom: list[str] = Field([], description="Lớp chủ nhiệm năm học hiện tại (giáo viên).")
    teaching: list[str] = Field([], description="Lớp và môn đang dạy năm học hiện tại (giáo viên).")
    scope: str = Field(description="Phạm vi dữ liệu người này được xem, diễn đạt bằng lời.")
    school_year: str | None = None
    semester: str | None = None


# -- sessions -----------------------------------------------------------------------------


class SessionCreated(BaseModel):
    session_id: str = Field(description="Dùng cho `POST /chat`.")
    created_at: datetime


class SessionInfo(BaseModel):
    session_id: str
    title: str = Field(description="Câu hỏi đầu tiên của phiên.")
    created_at: datetime
    message_count: int


# -- chat -----------------------------------------------------------------------------------


class ChatRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "session_id": "<id từ POST /sessions>",
                    "message": "Khối 10 năm nay có bao nhiêu học sinh nữ?",
                },
                {"session_id": "<id từ POST /sessions>", "message": "Còn khối 11 thì sao?"},
                {"session_id": "<id từ POST /sessions>", "message": "Cho tôi xem điểm của hs002"},
            ]
        }
    )

    session_id: str = Field(
        min_length=1,
        max_length=64,
        description="Id phiên lấy từ `POST /sessions`; phải thuộc người gọi.",
    )
    message: str = Field(min_length=1, max_length=1000, description="Câu hỏi bằng tiếng Việt.")


class ChatResponse(AgentResult):
    """AgentResult plus the request id and timing added by the API."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "status": "ok",
                    "answer": "Khối 10 năm nay có 77 học sinh nữ.",
                    "sql": "SELECT COUNT(*) FROM class_students cs "
                    "JOIN classes c ON c.id = cs.class_id "
                    "JOIN students st ON st.id = cs.student_id "
                    "WHERE c.grade_level = 10 AND c.school_year = '2026-2027' "
                    "AND st.gender = 'F' LIMIT 1",
                    "row_count": 1,
                    "preview": {"columns": ["count"], "rows": [[77]], "truncated": False},
                    "request_id": "443a62bb49e644569eabaf6e00b472b6",
                    "latency_ms": 46700,
                },
                {
                    "status": "denied",
                    "code": "FORBIDDEN_SCOPE",
                    "message": "Bạn chỉ được xem dữ liệu của chính mình.",
                    "sql": None,
                    "request_id": "238b50522f024f6ab78e404958a50349",
                    "latency_ms": 5,
                },
            ]
        }
    )

    request_id: str | None = Field(
        None, description="Id của câu hỏi; trùng với dòng log JSON và trace LangSmith."
    )
    latency_ms: int | None = Field(None, description="Thời gian xử lý, mili giây.")


class MessageItem(BaseModel):
    question: str
    result: ChatResponse


# -- errors ----------------------------------------------------------------------------------


class HttpError(BaseModel):
    detail: str


class DeniedError(BaseModel):
    status: Literal["denied"]
    code: Literal["SESSION_NOT_OWNED"]
    message: str


UNAUTHORIZED = {
    401: {
        "model": HttpError,
        "description": "Thiếu token, token sai hoặc đã hết hạn.",
        "content": {
            "application/json": {
                "example": {"detail": "Phiên đăng nhập không hợp lệ hoặc đã hết hạn."}
            }
        },
    }
}
NOT_OWNED = {
    403: {
        "model": DeniedError,
        "description": "Phiên không tồn tại hoặc thuộc người khác.",
        "content": {
            "application/json": {
                "example": {
                    "status": "denied",
                    "code": "SESSION_NOT_OWNED",
                    "message": "Phiên hội thoại này không thuộc về bạn.",
                }
            }
        },
    }
}
