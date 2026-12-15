# Báo cáo kỹ thuật: AI Agent truy vấn database trường THPT

## 1. Bài toán và cách tiếp cận

Người dùng của một trường THPT (ban giám hiệu, giáo viên, học sinh) đặt câu hỏi bằng tiếng Việt; agent tự tìm hiểu schema, sinh câu SQL, chạy trên PostgreSQL và trả lời. Agent chỉ được đọc dữ liệu trong phạm vi quyền của người hỏi, phải từ chối mọi yêu cầu ghi hoặc vượt quyền kèm mã lỗi rõ ràng, nhớ ngữ cảnh trong từng phiên hội thoại, và để lại dấu vết cho mọi bước xử lý.

Nguyên tắc xuyên suốt là **không tin LLM**: những giới hạn quan trọng (chỉ đọc, phạm vi dữ liệu, số dòng, thời gian chạy) được ép bằng code và bằng chính database, không chỉ bằng lời dặn trong prompt. Prompt chỉ giúp model sinh SQL đúng hơn; nếu model sai hoặc bị thao túng, các lớp phía sau vẫn chặn.

| Thành phần | Công nghệ |
| --- | --- |
| Agent | Python 3.12, LangGraph |
| LLM | Qwen2.5 3B tự host qua Ollama (mặc định), hoặc Google Gemini; chọn bằng biến môi trường |
| Database | PostgreSQL 16 trong Docker |
| Kiểm tra SQL | sqlglot |
| API, giao diện | FastAPI, React + Vite |

## 2. Database schema

Miền dữ liệu là một trường THPT với ba khối 10–12 qua hai năm học. Schema gồm **13 bảng** chia năm nhóm:

```mermaid
erDiagram
    users ||--o| teachers : ""
    users ||--o| students : ""
    departments ||--o{ teachers : ""
    departments ||--o{ subjects : ""
    teachers ||--o{ classes : "chủ nhiệm"
    classes ||--o{ class_students : ""
    students ||--o{ class_students : ""
    teachers ||--o{ teaching_assignments : "dạy"
    classes ||--o{ teaching_assignments : ""
    subjects ||--o{ teaching_assignments : ""
    semesters ||--o{ teaching_assignments : ""
    teaching_assignments ||--o{ scores : ""
    class_students ||--o{ scores : ""
    class_students ||--o{ attendance : ""
    students ||--o{ fee_invoices : ""
    semesters ||--o{ fee_invoices : ""
    fee_invoices ||--o{ payments : ""
```

| Nhóm | Bảng |
| --- | --- |
| Tài khoản | `users` |
| Tổ chức | `departments`, `teachers`, `subjects` |
| Học vụ | `semesters`, `classes`, `class_students`, `teaching_assignments` |
| Kết quả | `scores`, `attendance` |
| Tài chính | `fee_invoices`, `payments` |

**Ràng buộc.** Schema có 17 khóa ngoại, 21 ràng buộc `UNIQUE` và 20 ràng buộc `CHECK`, để database tự chặn dữ liệu sai thay vì dựa vào code ứng dụng. Các bất biến xuyên bảng mà `CHECK` không diễn đạt được (vì `CHECK` không chứa truy vấn con) được ép bằng **khóa ngoại nhiều cột**. Ví dụ, mỗi dòng điểm mang `class_id` và có hai khóa ngoại: `(assignment_id, class_id)` tới phân công giảng dạy, `(class_id, student_id)` tới bảng phân lớp. Nhờ vậy không thể ghi điểm cho học sinh không học lớp đó, hay ghi điểm vào phân công của lớp khác.

**Quyết định thiết kế chính:**

- Chủ nhiệm (`classes.homeroom_teacher_id`) và giảng dạy (`teaching_assignments`) là hai quan hệ riêng, vì quyền của giáo viên chủ nhiệm và giáo viên bộ môn khác nhau.
- Điểm trung bình môn **không lưu** mà tính khi truy vấn theo Thông tư 22/2021: (tổng điểm thường xuyên + 2 × giữa kỳ + 3 × cuối kỳ) / (số điểm thường xuyên + 5). Tương tự, khoản thu không có cột "đã nộp": công nợ tính từ bảng `payments`. Không lưu giá trị suy ra thì không có hai nơi lệch nhau.
- Tên bảng, cột và giá trị liệt kê dùng tiếng Anh để LLM sinh SQL chính xác; nghĩa tiếng Việt nằm trong `COMMENT` của bảng và cột, được tool của agent đọc trực tiếp.

**Dữ liệu mẫu** sinh bằng script có random seed cố định (chạy lại ra đúng dữ liệu cũ, nên đáp án của bộ câu hỏi đánh giá không đổi): 560 học sinh, 30 giáo viên, 24 lớp, 57.000 điểm, 3.858 lượt vắng hoặc đi muộn, 4.604 khoản thu và 5.129 lần nộp tiền. Học sinh lên lớp giữa hai năm học; học kỳ hiện tại chưa có điểm cuối kỳ, nên agent phải biết trả lời "chưa tính được điểm trung bình".
