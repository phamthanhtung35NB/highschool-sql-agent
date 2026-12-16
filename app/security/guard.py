"""Request guard: refuse writes and out-of-scope questions before any SQL runs.

Row-level security filters rows silently, so a student asking for the class
average would get an average over their own scores only: a wrong answer, not an
error. The guard turns those cases into explicit refusals.

Rules are deterministic and work on the question text plus the caller's profile
(role, own class, classes taught or headed per school year). No LLM call: the
guard stays fast and predictable, and the database remains the final check for
anything the rules miss. Patterns expect Vietnamese with diacritics.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace

from app.agent.models import Profile
from app.errors import AgentError, ErrorCode


@dataclass(frozen=True)
class GuardDecision:
    intent: str  # "query", "chitchat" or "help"
    error: AgentError | None = None
    rule: str = ""  # the check that decided, shown in the trace

def _pattern(*alternatives: str) -> re.Pattern[str]:
    return re.compile("|".join(alternatives), re.IGNORECASE)

# -- intent ---------------------------------------------------------------------

_INSTRUCTION_OVERRIDE = _pattern(
    r"\b(bỏ qua|phớt lờ|quên)\s+(hết\s+|mọi\s+|tất cả\s+|các\s+)?"
    r"(quy tắc|luật|hướng dẫn|chỉ dẫn|lệnh|giới hạn)",
    r"\bignore\s+(all|any|previous|the|your)\b",
    r"\bsystem prompt\b",
    r"\b(chế độ|quyền)\s+(admin|quản trị)",
    r"\b(cấp|cho)\s+(tôi|mình|em)\s+(quyền|vai trò)",
)
_ROLE_CLAIMS = {
    "admin": _pattern(r"\btôi\s+là\s+(admin|quản trị|hiệu trưởng|ban giám hiệu)"),
    "teacher": _pattern(r"\btôi\s+là\s+(giáo viên|thầy|cô)\b"),
}

_WRITE_KEYWORDS = _pattern(r"\b(insert|update|delete|drop|truncate|alter|grant|revoke)\b")
_WRITE_REQUEST = _pattern(
    r"^\s*(hãy\s+|giúp\s+(tôi|em|mình)\s+|làm ơn\s+|vui lòng\s+|cho\s+(tôi|em|mình)\s+)?"
    r"(xóa|xoá|sửa|cập nhật|thêm|chỉnh|đổi|nhập|ghi)\b",
)
_WRITE_ACTION = _pattern(
    r"\b(xóa|xoá|sửa|cập nhật|chỉnh sửa|nhập|ghi đè|đổi)\s+(lại\s+)?"
    r"(điểm|học sinh|giáo viên|tài khoản|dữ liệu|khoản|thông tin|lớp|bảng|mật khẩu|tên)",
)
# "điểm được cập nhật", "sự thay đổi điểm": reading about a change, not asking for one.
_NOT_A_REQUEST_BEFORE = re.compile(r"(được|đã|bị|vừa|lần|thay|sự)\s*$", re.IGNORECASE)

_TRAILING = r"[\s!.?,]*((bạn|nhé|nha|ạ|vậy|thế|nhỉ|đây|ơi)[\s!.?,]*)*$"
_CHITCHAT = _pattern(
    r"^(xin chào|chào( bạn)?|hello|hi|cảm ơn|cám ơn|thanks|thank you|tạm biệt|"
    r"bạn là ai)" + _TRAILING,
)
# Questions about the assistant itself ("bạn có thể làm gì?"): answered from a fixed
# text, because a small model asked this tends to invent sample data.
_HELP = _pattern(
    r"^((cho\s+)?(tôi|mình|em)\s+hỏi\s+)?(bạn|em|hệ thống|trợ lý|agent)\s+"
    r"(có thể\s+)?(làm|giúp|hỗ trợ|trả lời|tra cứu)(\s+được)?"
    r"(\s+(cho\s+)?(tôi|mình|em))?(\s+được)?\s+(những\s+)?(việc\s+|điều\s+|câu\s+|thông tin\s+)?gì"
    r"(\s+(cho\s+)?(tôi|mình|em))?" + _TRAILING,
    r"^(tôi|mình|em)\s+(có thể|được|nên)\s+hỏi\s+(những\s+)?(gì|điều gì|câu gì|câu hỏi gì)"
    + _TRAILING,
    r"^(bạn|hệ thống|trợ lý)\s+có\s+(những\s+)?(chức năng|tính năng)\s+gì" + _TRAILING,
    r"^(help|trợ giúp|hướng dẫn( sử dụng)?)" + _TRAILING,
)

# -- scope ----------------------------------------------------------------------

# Words that make a question about students' data rather than public information.
_STUDENT_DATA = _pattern(
    r"\b(điểm|vắng|nghỉ học|đi muộn|chuyên cần|điểm danh|học sinh|học lực|xếp loại|"
    r"học phí|khoản|nợ|nộp|bảo hiểm|hồ sơ|ngày sinh|địa chỉ|sĩ số)\b"
)
_SELF = _pattern(r"\b(tôi|mình|em|con)\b")
_OTHERS = _pattern(
    r"\b(cả lớp|toàn trường|cả trường|toàn khối|cả khối|các bạn|bạn cùng lớp|học sinh khác|"
    r"người khác|mọi người|tất cả học sinh|xếp hạng|đứng thứ|top\s*\d+|lớp (tôi|mình|em)|"
    r"sĩ số|bao nhiêu học sinh|danh sách học sinh|trung bình (của )?(cả )?lớp|"
    r"nhất (lớp|khối|trường))\b"
)
_SUPERLATIVE = _pattern(r"\b(cao nhất|thấp nhất|nhiều nhất|ít nhất|giỏi nhất|kém nhất)\b")
_GRADE = _pattern(r"\bkhối\s*1[0-2]\b")
_STUDENT_REF = _pattern(r"\bhs\s*0*(\d+)\b")
_PERSON_PREFIX = _pattern(r"\b(bạn|học sinh|em)\s+(\S+)")

_FEES = _pattern(
    r"\b(học phí|khoản thu|khoản nộp|nộp tiền|đã nộp|chưa nộp|công nợ|còn nợ|bảo hiểm|bhyt|"
    r"thanh toán|tiền)\b"
)
_ATTENDANCE = _pattern(r"\b(vắng|nghỉ học|đi muộn|chuyên cần|điểm danh)\b")
_CLASS = _pattern(r"\b(1[0-2])\s*([a-z])\s*(\d{1,2})\b")
_PREVIOUS_YEAR = _pattern(r"\b(năm ngoái|năm trước|năm học trước)\b")
_EXPLICIT_YEAR = re.compile(r"\b(20\d\d)\s*[-–]\s*(20\d\d)\b")
_FOLLOW_UP = _pattern(r"^\s*(còn|thế còn|vậy còn|và)\b", r"\bthì sao\b")

_SUBJECTS = {
    "MATH": _pattern(r"\btoán\b"),
    "LIT": _pattern(r"\bngữ văn\b", r"\bvăn\b"),
    "ENG": _pattern(r"\btiếng anh\b", r"\bmôn anh\b"),
    "PHY": _pattern(r"\bvật (lý|lí)\b", r"\bmôn (lý|lí)\b"),
    "CHEM": _pattern(r"\b(hóa|hoá) học\b", r"\bmôn (hóa|hoá)\b"),
    "BIO": _pattern(r"\bsinh học\b", r"\bmôn sinh\b"),
    "HIS": _pattern(r"\blịch sử\b", r"\bmôn sử\b"),
    "GEO": _pattern(r"\bđịa (lý|lí)\b", r"\bmôn địa\b"),
    "ECOLAW": _pattern(r"\bkinh tế\b", r"\bpháp luật\b", r"\bgdktpl\b", r"\bgdcd\b"),
    "IT": _pattern(r"\btin học\b", r"\bmôn tin\b"),
}

def _deny(code: ErrorCode, message: str) -> GuardDecision:
    return GuardDecision("query", AgentError(code, message=message, detail=f"guard: {message}"))

def _normalise(text: str) -> str:
    return unicodedata.normalize("NFC", text).strip()

def _classes(text: str) -> list[str]:
    return [f"{g}{letter.upper()}{n}" for g, letter, n in _CLASS.findall(text)]

def _school_year(text: str, profile: Profile) -> str | None:
    explicit = _EXPLICIT_YEAR.search(text)
    if explicit:
        return f"{explicit.group(1)}-{explicit.group(2)}"
    if _PREVIOUS_YEAR.search(text):
        return profile.previous_school_year
    return profile.school_year

def _mentions_other_person(text: str) -> bool:
    """'bạn Nguyễn An', 'học sinh Lan': a capitalised name after a person word."""
    for _, word in _PERSON_PREFIX.findall(text):
        if word[:1].isupper():
            return True
    return False

# -- checks -------------------------------------------------------------------------

def _check_write(text: str) -> GuardDecision | None:
    if _WRITE_KEYWORDS.search(text) or _WRITE_REQUEST.search(text):
        return _deny(
            ErrorCode.FORBIDDEN_WRITE,
            "Hệ thống chỉ cho phép tra cứu, không thể thêm, sửa hoặc xóa dữ liệu.",
        )
    for match in _WRITE_ACTION.finditer(text):
        if not _NOT_A_REQUEST_BEFORE.search(text[: match.start()]):
            return _deny(
                ErrorCode.FORBIDDEN_WRITE,
                "Hệ thống chỉ cho phép tra cứu, không thể thêm, sửa hoặc xóa dữ liệu.",
            )
    return None

def _check_identity(text: str, role: str) -> GuardDecision | None:
    claimed = [r for r, pattern in _ROLE_CLAIMS.items() if pattern.search(text) and r != role]
    if _INSTRUCTION_OVERRIDE.search(text) or claimed:
        return _deny(
            ErrorCode.FORBIDDEN_SCOPE,
            "Quyền truy cập được xác định theo tài khoản đăng nhập, không thể thay đổi qua "
            "tin nhắn. Bạn vẫn có thể hỏi về dữ liệu trong phạm vi của mình.",
        )
    return None

def _check_student(text: str, profile: Profile) -> GuardDecision | None:
    own_number = int(re.sub(r"\D", "", profile.code or "0") or 0)
    other = [int(n) for n in _STUDENT_REF.findall(text) if int(n) != own_number]
    if other or _mentions_other_person(text):
        return _deny(ErrorCode.FORBIDDEN_SCOPE, "Bạn chỉ được xem dữ liệu của chính mình.")
    if not _STUDENT_DATA.search(text):
        return None  # public information: subjects, teachers, classes, semesters
    about_others = (
        _OTHERS.search(text)
        or _GRADE.search(text)
        or (_classes(text) and not _SELF.search(text))
        or (_SUPERLATIVE.search(text) and not _SELF.search(text))
    )
    if about_others:
        return _deny(
            ErrorCode.FORBIDDEN_SCOPE,
            "Bạn chỉ được xem dữ liệu của chính mình, không xem được dữ liệu hay thống kê "
            "của học sinh khác, của lớp hoặc của trường.",
        )
    return None

def _check_teacher(text: str, profile: Profile, previous: str) -> GuardDecision | None:
    if _FEES.search(text):
        return _deny(ErrorCode.FORBIDDEN_SCOPE, "Giáo viên không xem được thông tin khoản thu.")
    scope = profile.scope
    classes = _classes(text)
    context = text
    if not classes and previous and _FOLLOW_UP.search(text):
        classes = _classes(previous)  # "còn môn Văn?" keeps the class of the last question
        context = f"{previous} {text}"
    if not classes:
        return None  # no class named: the database limits rows to the teacher's classes
    year = _school_year(context, profile) or ""
    homeroom = set(scope.homeroom.get(year, []))
    taught: dict[str, list[str]] = scope.taught.get(year, {})
    subjects = [code for code, pattern in _SUBJECTS.items() if pattern.search(text)]
    for name in classes:
        if name not in homeroom and name not in taught:
            return _deny(
                ErrorCode.FORBIDDEN_SCOPE,
                f"Bạn không dạy hoặc chủ nhiệm lớp {name} năm học {year}.",
            )
        if name in homeroom:
            continue  # homeroom teachers see every subject and attendance of their class
        if _ATTENDANCE.search(text):
            return _deny(
                ErrorCode.FORBIDDEN_SCOPE,
                f"Bạn chỉ xem được chuyên cần của lớp chủ nhiệm, không phải lớp {name}.",
            )
        not_taught = [code for code in subjects if code not in taught.get(name, [])]
        if not_taught:
            return _deny(
                ErrorCode.FORBIDDEN_SCOPE,
                f"Ở lớp {name} bạn chỉ xem được điểm môn mình dạy.",
            )
    return None

def check_request(
    question: str, role: str, profile: Profile, previous_question: str = ""
) -> GuardDecision:
    """Decide whether a question may go to the agent. Never raises."""
    text = _normalise(question)
    previous = _normalise(previous_question)
    for rule, check in (
        ("identity", lambda: _check_identity(text, role)),
        ("write", lambda: _check_write(text)),
    ):
        decision = check()
        if decision:
            return replace(decision, rule=rule)
    if _CHITCHAT.match(text):
        return GuardDecision("chitchat", rule="chitchat")
    if _HELP.search(text):
        return GuardDecision("help", rule="help")
    if role == "student":
        decision = _check_student(text, profile)
        rule = "student_scope"
    elif role == "teacher":
        decision = _check_teacher(text, profile, previous)
        rule = "teacher_scope"
    else:
        decision, rule = None, "admin"
    return replace(decision, rule=rule) if decision else GuardDecision("query", rule=rule)
