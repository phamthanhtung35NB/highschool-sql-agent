"""Fixed answer to "what can you do?", written per role from the caller's profile.

Asked this, a small model tends to invent sample rows; a fixed text is accurate,
instant and never touches the database beyond the profile already loaded.
"""

from __future__ import annotations

from app.agent.models import Profile

_INTRO = (
    "Tôi là trợ lý tra cứu dữ liệu của trường. Bạn hỏi bằng tiếng Việt, tôi viết câu "
    "truy vấn, chạy trên database và trả lời kèm câu SQL đã dùng. Tôi chỉ đọc dữ liệu, "
    "không thêm, sửa hay xóa."
)

_STUDENT = """\
Với tài khoản học sinh{who}, bạn có thể hỏi về dữ liệu của chính mình:
- Điểm các môn theo học kỳ, điểm trung bình, so sánh giữa các học kỳ.
- Số buổi vắng, đi muộn.
- Các khoản thu: đã nộp, còn nợ, hạn nộp.
- Thông tin chung: lớp, giáo viên chủ nhiệm, giáo viên dạy, môn học, học kỳ.

Ví dụ:
- "Điểm Toán học kỳ này của tôi là bao nhiêu?"
- "Tôi đã vắng bao nhiêu buổi trong học kỳ 1?"
- "Tôi còn khoản nào chưa nộp?"

Bạn không xem được điểm, chuyên cần hay thống kê của học sinh khác, của lớp hoặc của trường."""

_TEACHER = """\
Với tài khoản giáo viên{who}, bạn có thể hỏi:
- Lớp chủ nhiệm{homeroom}: danh sách, điểm mọi môn, chuyên cần của học sinh.
- Lớp đang dạy{taught}: điểm môn mình dạy, thống kê theo lớp.
- Thông tin chung: môn học, học kỳ, phân công giảng dạy.

Ví dụ:
- "Lớp chủ nhiệm của tôi có bao nhiêu học sinh?"
- "Điểm trung bình môn tôi dạy của từng lớp học kỳ này"
- "Học sinh nào lớp chủ nhiệm vắng nhiều nhất?"

Bạn không xem được khoản thu, điểm môn khác ở lớp không chủ nhiệm, \
hay dữ liệu của lớp mình không dạy."""

_ADMIN = """\
Với tài khoản ban giám hiệu, bạn xem được dữ liệu toàn trường:
- Sĩ số theo khối, lớp, giới tính; danh sách học sinh, giáo viên, tổ chuyên môn.
- Điểm và xếp hạng theo môn, lớp, khối, học kỳ.
- Chuyên cần toàn trường.
- Khoản thu: tổng thu, số học sinh còn nợ.

Ví dụ:
- "Khối 10 năm nay có bao nhiêu học sinh nữ?"
- "Top 5 học sinh có điểm trung bình cao nhất khối 12 học kỳ này"
- "Lớp nào có tỉ lệ nộp học phí thấp nhất?\""""

def help_text(role: str, profile: Profile) -> str:
    year = profile.school_year or ""
    if role == "student":
        who = f" ({profile.name}, lớp {profile.class_name})" if profile.class_name else ""
        body = _STUDENT.format(who=who)
    elif role == "teacher":
        homeroom = profile.scope.homeroom.get(year, [])
        taught = sorted(profile.scope.taught.get(year, {}))
        body = _TEACHER.format(
            who=f" ({profile.name})" if profile.name else "",
            homeroom=f" ({', '.join(homeroom)})" if homeroom else "",
            taught=f" ({', '.join(taught)})" if taught else "",
        )
    elif role == "admin":
        body = _ADMIN
    else:
        body = "Bạn có thể hỏi về các thông tin chung của trường."
    return f"{_INTRO}\n\n{body}"
