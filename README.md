# Highschool SQL Agent

AI Agent cho phép người dùng đặt câu hỏi bằng tiếng Việt để truy vấn dữ liệu của một trường trung học phổ thông. Agent phân tích yêu cầu, xác định dữ liệu cần lấy, sinh và thực thi SQL thông qua các tool, đồng thời từ chối mọi yêu cầu vượt quyền hoặc làm thay đổi dữ liệu.

## Domain: quản lý trường THPT

Hệ thống mô phỏng một trường THPT với ba khối lớp 10, 11, 12 qua hai năm học. Dữ liệu bao gồm:

| Nhóm | Bảng | Nội dung |
| --- | --- | --- |
| Tài khoản | `users` | Đăng nhập và vai trò (`admin`, `teacher`, `student`) |
| Tổ chức | `departments`, `teachers`, `subjects` | Tổ bộ môn, giáo viên, môn học |
| Học sinh & lớp | `students`, `classes`, `class_students` | Hồ sơ học sinh, lớp học, phân lớp theo năm học |
| Học vụ | `semesters`, `teaching_assignments` | Học kỳ, phân công giảng dạy (giáo viên – lớp – môn – học kỳ) |
| Kết quả | `scores`, `attendance` | Điểm thường xuyên, giữa kỳ, cuối kỳ; điểm danh |
| Tài chính | `fee_invoices`, `payments` | Khoản thu theo học kỳ và các lần nộp tiền |

Tổng cộng 13 bảng, có khóa ngoại, ràng buộc `UNIQUE` và `CHECK` (ví dụ: điểm trong khoảng 0–10, mỗi học sinh chỉ thuộc một lớp trong một năm học). Dữ liệu mẫu được sinh bằng Faker với random seed cố định, hoàn toàn là dữ liệu giả.

### Quy ước nghiệp vụ

- **Điểm trung bình môn học kỳ** theo Thông tư 22/2021/TT-BGDĐT:
  `(tổng điểm thường xuyên + 2 × giữa kỳ + 3 × cuối kỳ) / (số điểm thường xuyên + 5)`.
  Thiếu điểm cuối kỳ thì chưa tính được điểm trung bình.
- **Công nợ** = tổng số tiền phải thu − tổng số tiền đã nộp.
- **"Học kỳ này"** là học kỳ chứa ngày hiện tại.

### Vai trò và phạm vi dữ liệu

| Dữ liệu | Admin | Giáo viên | Học sinh |
| --- | --- | --- | --- |
| Môn, tổ bộ môn, học kỳ, lớp, tên giáo viên | Đọc | Đọc | Đọc |
| Hồ sơ học sinh | Tất cả | Lớp mình dạy hoặc chủ nhiệm | Của mình |
| Điểm | Tất cả | Môn và lớp mình dạy; GVCN xem mọi môn của lớp chủ nhiệm | Của mình |
| Chuyên cần | Tất cả | Lớp chủ nhiệm | Của mình |
| Khoản thu, thanh toán | Tất cả | Không | Của mình |
| Thêm, sửa, xóa dữ liệu | Không | Không | Không |

## Công nghệ

| Thành phần | Lựa chọn | Vai trò |
| --- | --- | --- |
| Ngôn ngữ | Python 3.12 | Toàn bộ backend và agent |
| Agent framework | LangGraph, LangChain | Xây dựng workflow agent dạng graph, quản lý tool calling |
| LLM | Ollama tự host (`langchain-ollama`), mặc định `qwen2.5:3b`; đổi sang Google Gemini bằng `LLM_PROVIDER=gemini` | Hiểu câu hỏi, sinh SQL, diễn đạt câu trả lời |
| Database | PostgreSQL 16 (Docker) | Lưu dữ liệu trường học; Row-Level Security và role chỉ đọc |
| SQL validation | sqlglot | Phân tích cú pháp SQL, chặn câu lệnh ghi, DDL và hàm ngoài allowlist |
| Memory | LangGraph `PostgresSaver` | Lưu hội thoại theo từng session trên database riêng |
| API | FastAPI | Endpoint đăng nhập, tạo session, chat |
| Xác thực | JWT | Định danh người dùng và vai trò cho mỗi request |
| Tracing | LangSmith | Theo dõi workflow, tool call, SQL, latency |
| Logging | JSON log | Log cục bộ cho từng request |
| Quản lý package | uv | Cài đặt và khóa phiên bản dependency |
| Kiểm thử | pytest | Test validator, phân quyền và bộ câu hỏi đánh giá |

## Kiến trúc tổng quan

```text
load_context -> guard --(vi phạm)--> refuse
                  |
                  v
                agent <----> tools
                  |
                  v
               respond
```

- **load_context**: nạp thông tin người dùng, vai trò và lịch sử hội thoại của session.
- **guard**: phân loại yêu cầu và từ chối sớm các yêu cầu ghi dữ liệu hoặc vượt quyền.
- **agent / tools**: LLM chọn tool (`list_tables`, `get_table_schema`, `run_sql_query`), sinh SQL và đọc kết quả.
- **respond / refuse**: trả câu trả lời kèm phạm vi dữ liệu, hoặc trả lỗi có mã rõ ràng.

Bảo mật được thực hiện nhiều lớp: vai trò lấy từ JWT (không lấy từ nội dung chat), guard phân loại yêu cầu, SQL validator nằm bên trong tool thực thi, và ở tầng database mỗi vai trò dùng một login chỉ có quyền `SELECT` kết hợp Row-Level Security.

## Tài liệu

- [Tổng quan dự án](docs/overview.md): bài toán, người dùng, luồng xử lý, các khối công việc.
- [Thiết kế database](docs/database-design.md): sơ đồ quan hệ, ràng buộc toàn vẹn, quy ước nghiệp vụ, dữ liệu mẫu.
- [Thiết kế hệ thống](docs/system-design.md): kiến trúc agent, phân quyền và bảo mật, ngữ cảnh hội thoại, tracing, API.
