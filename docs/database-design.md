# Thiết kế database

Tài liệu phân tích và thiết kế cơ sở dữ liệu quản lý trường THPT, làm nền cho agent truy vấn bằng ngôn ngữ tự nhiên.

## 1. Mục tiêu và phạm vi

Database phải đủ phong phú để agent trả lời được các nhóm câu hỏi thường gặp ở một trường THPT:

- **Tra cứu**: học sinh lớp nào, giáo viên chủ nhiệm là ai, ai dạy môn gì.
- **Học tập**: điểm từng bài, điểm trung bình môn học kỳ, xếp hạng trong lớp hoặc khối.
- **Chuyên cần**: số buổi vắng có phép, không phép, đi muộn.
- **Tài chính**: khoản phải thu, đã nộp, còn nợ theo học kỳ.
- **Thống kê**: so sánh giữa lớp, khối, học kỳ, năm học.

Yêu cầu kỹ thuật:

- Trên 10 bảng, có quan hệ và ràng buộc dữ liệu thật sự (không chỉ khóa chính).
- Dữ liệu sai phải bị **database chặn**, không phụ thuộc code ứng dụng nhớ kiểm tra.
- Tên bảng, cột và giá trị dùng tiếng Anh để LLM sinh SQL chính xác; mô tả tiếng Việt đặt trong `COMMENT` để agent hiểu thuật ngữ người dùng gõ.

Ngoài phạm vi: phụ huynh, thời khóa biểu, hạnh kiểm, nhiều trường. Các phần này không cần để chứng minh năng lực của agent và làm tăng độ phức tạp phân quyền.

## 2. Thực thể và quan hệ

```mermaid
erDiagram
    users ||--o| teachers : "account of"
    users ||--o| students : "account of"
    departments ||--o{ teachers : "employs"
    departments ||--o{ subjects : "manages"
    teachers ||--o{ classes : "homeroom of"
    classes ||--o{ class_students : "enrols"
    students ||--o{ class_students : "enrolled in"
    teachers ||--o{ teaching_assignments : "teaches"
    classes ||--o{ teaching_assignments : "has"
    subjects ||--o{ teaching_assignments : "taught in"
    semesters ||--o{ teaching_assignments : "during"
    teaching_assignments ||--o{ scores : "graded under"
    class_students ||--o{ scores : "belongs to"
    class_students ||--o{ attendance : "belongs to"
    students ||--o{ fee_invoices : "owes"
    semesters ||--o{ fee_invoices : "billed in"
    fee_invoices ||--o{ payments : "paid by"
```

13 bảng chia thành 5 nhóm:

| Nhóm | Bảng | Vai trò |
| --- | --- | --- |
| Tài khoản | `users` | Đăng nhập, vai trò `admin` / `teacher` / `student` |
| Tổ chức | `departments`, `teachers`, `subjects` | Tổ bộ môn, giáo viên, môn học tính điểm |
| Học vụ | `semesters`, `classes`, `class_students`, `teaching_assignments` | Học kỳ, lớp theo năm học, phân lớp, phân công giảng dạy |
| Kết quả | `scores`, `attendance` | Điểm và chuyên cần |
| Tài chính | `fee_invoices`, `payments` | Khoản thu và các lần nộp |

Các quan hệ chính:

- **Tài khoản tách khỏi hồ sơ.** `teachers.user_id` và `students.user_id` trỏ tới `users`. Học sinh có thể tồn tại trước khi được cấp tài khoản, nên `students.user_id` cho phép `NULL`.
- **Lớp gắn với năm học.** Lớp 10A1 năm 2025-2026 và 10A1 năm 2026-2027 là hai dòng khác nhau. Học sinh lên lớp qua `class_students`, mỗi năm học đúng một lớp.
- **Chủ nhiệm và giảng dạy là hai quan hệ khác nhau.** `classes.homeroom_teacher_id` là giáo viên chủ nhiệm (GVCN). `teaching_assignments` cho biết giáo viên nào dạy môn nào, ở lớp nào, học kỳ nào. Một giáo viên có thể chủ nhiệm 11A2 và dạy Toán ở 10A1. Gộp hai quan hệ sẽ cho giáo viên bộ môn quyền của GVCN, hoặc bắt GVCN dạy đủ mọi môn.
- **Điểm gắn với phân công giảng dạy**, không gắn trực tiếp với môn. Từ một dòng điểm suy ra được môn, lớp, học kỳ và người dạy.

## 3. Mô tả bảng

| Bảng | Cột chính | Ghi chú |
| --- | --- | --- |
| `users` | `username`, `password_hash`, `role`, `is_active` | `username` viết thường, duy nhất |
| `departments` | `code`, `name` | Tổ bộ môn, ví dụ Tổ Toán - Tin |
| `teachers` | `user_id`, `department_id`, `teacher_code`, `full_name`, `gender` | Mỗi giáo viên thuộc một tổ |
| `students` | `user_id`, `student_code`, `full_name`, `gender`, `date_of_birth`, `status` | `status`: đang học, chuyển trường, thôi học, đã tốt nghiệp |
| `subjects` | `department_id`, `code`, `name` | Chỉ các môn tính điểm số |
| `semesters` | `school_year`, `term`, `start_date`, `end_date` | Năm học dạng `2025-2026`, học kỳ 1 hoặc 2 |
| `classes` | `name`, `grade_level`, `school_year`, `homeroom_teacher_id` | Khối 10–12 |
| `class_students` | `class_id`, `student_id`, `school_year` | Bảng nối lớp – học sinh |
| `teaching_assignments` | `teacher_id`, `class_id`, `subject_id`, `semester_id`, `school_year` | Phân công giảng dạy |
| `scores` | `student_id`, `assignment_id`, `class_id`, `score_type`, `attempt`, `score` | Thang 0–10, một chữ số thập phân |
| `attendance` | `student_id`, `class_id`, `date`, `status` | Chỉ lưu vắng và đi muộn |
| `fee_invoices` | `student_id`, `semester_id`, `fee_type`, `amount`, `due_date` | Số tiền phải thu (VND) |
| `payments` | `invoice_id`, `amount`, `paid_at`, `method` | Một khoản thu có thể nộp nhiều lần |
