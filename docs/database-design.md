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

## 4. Ràng buộc toàn vẹn

### 4.1 Ràng buộc trong một dòng (`CHECK`)

| Bất biến | Cách ép |
| --- | --- |
| Năm học là hai năm liên tiếp, dạng `YYYY-YYYY` | Domain `school_year_text` |
| Học kỳ là 1 hoặc 2; ngày kết thúc sau ngày bắt đầu | `CHECK` |
| Khối 10–12; tên lớp bắt đầu bằng khối (`11A2` thuộc khối 11) | `CHECK` |
| Điểm từ 0 đến 10 | `CHECK` |
| Chỉ có một điểm giữa kỳ và một điểm cuối kỳ mỗi môn mỗi học kỳ | `CHECK (score_type = 'regular' OR attempt = 1)` |
| Không điểm danh vào Chủ nhật | `CHECK` trên `extract(ISODOW FROM date)` |
| Số tiền phải thu ≥ 0; mỗi lần nộp > 0 | `CHECK` |
| Vai trò, giới tính, trạng thái, loại điểm, loại khoản thu, hình thức nộp thuộc danh sách cho trước | `CHECK (... IN (...))` |

### 4.2 Ràng buộc duy nhất (`UNIQUE`)

| Bất biến | Khóa |
| --- | --- |
| Mỗi học sinh một lớp trong một năm học | `class_students (student_id, school_year)` |
| Tên lớp không trùng trong một năm học | `classes (name, school_year)` |
| Mỗi giáo viên chủ nhiệm tối đa một lớp mỗi năm | `classes (homeroom_teacher_id, school_year)` |
| Một môn ở một lớp trong một học kỳ do một giáo viên dạy | `teaching_assignments (class_id, subject_id, semester_id)` |
| Không trùng cột điểm | `scores (student_id, assignment_id, score_type, attempt)` |
| Mỗi học sinh một bản ghi chuyên cần mỗi ngày | `attendance (student_id, date)` |
| Mỗi loại khoản thu một lần mỗi học sinh mỗi học kỳ | `fee_invoices (student_id, semester_id, fee_type)` |

### 4.3 Ràng buộc xuyên bảng bằng khóa ngoại kép

`CHECK` của PostgreSQL không chứa được truy vấn con, nên các bất biến xuyên bảng được ép bằng **khóa ngoại nhiều cột**. Bảng đích khai báo thêm `UNIQUE (id, ...)` để làm đích cho khóa ngoại.

| Bất biến | Cách ép |
| --- | --- |
| Năm học của `class_students` khớp năm học của lớp | FK `(class_id, school_year)` → `classes (id, school_year)` |
| Lớp và học kỳ của một phân công cùng năm học | FK `(class_id, school_year)` → `classes`; FK `(semester_id, school_year)` → `semesters` |
| Lớp ghi trên điểm đúng là lớp của phân công | FK `(assignment_id, class_id)` → `teaching_assignments (id, class_id)` |
| Học sinh có điểm phải học lớp đó | FK `(class_id, student_id)` → `class_students` |
| Học sinh được điểm danh phải học lớp đó | FK `(class_id, student_id)` → `class_students` |

Cái giá là vài cột lặp lại (`school_year`, `class_id`). Đổi lại, dữ liệu mâu thuẫn không thể tồn tại, và agent có sẵn `class_id` trên bảng điểm nên viết truy vấn theo lớp ngắn hơn.

### 4.4 Bất biến chưa ép ở database

| Bất biến | Lý do chưa ép | Hiện xử lý ở |
| --- | --- | --- |
| Tổng tiền đã nộp không vượt số phải thu | Cần trigger tính tổng | Script seed |
| `role` của tài khoản khớp với loại hồ sơ (giáo viên / học sinh) | Cần thêm cột hằng hoặc trigger | Script seed |
| Học kỳ trong cùng năm học không chồng ngày | Cần extension `btree_gist` | Script seed |

Agent chỉ đọc dữ liệu, nên các bất biến này không bị phá trong lúc vận hành. Đây là hướng cải thiện nếu hệ thống có chức năng ghi.

## 5. Quy ước nghiệp vụ

- **Điểm trung bình môn học kỳ** theo Thông tư 22/2021/TT-BGDĐT:

  ```text
  ĐTBmhk = (tổng ĐĐGtx + 2 × ĐĐGgk + 3 × ĐĐGck) / (số ĐĐGtx + 5)
  ```

  Trong đó `regular` là ĐĐGtx, `midterm` là ĐĐGgk, `final` là ĐĐGck. Thiếu điểm cuối kỳ thì chưa tính được điểm trung bình.
- **Điểm trung bình không lưu trong database.** Đây là giá trị tính từ điểm thô; lưu sẵn sẽ lệch khi điểm thô thay đổi.
- **Công nợ** = `fee_invoices.amount` − tổng `payments.amount` của khoản đó. Không lưu cột trạng thái "đã nộp" vì nó lặp lại thông tin của `payments` và có thể lệch.
- **Chuyên cần** chỉ lưu ngoại lệ: vắng có phép, vắng không phép, đi muộn. Không có dòng nghĩa là có mặt.
- **"Học kỳ này"** là học kỳ có khoảng ngày chứa ngày hiện tại.

## 6. Quyết định thiết kế

1. **Khóa chính `BIGINT GENERATED ALWAYS AS IDENTITY`**, không dùng `SERIAL`: chuẩn SQL, không ghi đè được giá trị khóa.
2. **Điểm `NUMERIC(3,1)`**: thang 10 cho phép điểm lẻ như 7.5; kiểu số thực dấu phẩy động sẽ sai khi so sánh bằng.
3. **Tiền `BIGINT` theo đơn vị VND**: tiền Việt không có phần lẻ.
4. **Cột `attempt` nằm trong khóa duy nhất của điểm**: một học kỳ có nhiều điểm thường xuyên, thiếu cột này thì điểm thường xuyên thứ hai sẽ trùng khóa với điểm đầu tiên.
5. **Giá trị liệt kê dùng `TEXT` + `CHECK`** thay vì `ENUM`: dễ thêm giá trị, và LLM đọc được danh sách giá trị hợp lệ ngay trong định nghĩa ràng buộc.
6. **Mô tả nghiệp vụ đặt trong `COMMENT`** của bảng và cột: tool `get_table_schema` đọc trực tiếp, nên mô tả luôn đi cùng schema, không cần tài liệu riêng cho agent. Comment cũng là nguồn để agent **chọn bảng theo câu hỏi** (`system-design.md` mục 3.5), nên viết theo quy ước: phần trong ngoặc đầu tiên của comment bảng liệt kê các cách người dùng gọi bảng đó (`Subjects graded by score (môn, môn học): ...`), và ghi luôn lưu ý khi truy vấn (`attendance` không có `semester_id`, lọc theo ngày; `fee_invoices` LEFT JOIN `payments`).
7. **Múi giờ `Asia/Ho_Chi_Minh`** cho database: `CURRENT_DATE` trong truy vấn "học kỳ này" phải theo giờ Việt Nam.

## 7. Chỉ mục

Ngoài chỉ mục tự sinh của khóa chính và `UNIQUE`, thêm chỉ mục cho các khóa ngoại thường dùng để `JOIN` hoặc lọc:

- `teachers (department_id)`, `subjects (department_id)`
- `teaching_assignments (teacher_id, semester_id)`, `teaching_assignments (semester_id)`: lọc theo giáo viên, phục vụ cả chính sách phân quyền của giáo viên.
- `scores (assignment_id)`, `scores (class_id)`
- `attendance (class_id, date)`
- `fee_invoices (semester_id)`, `payments (invoice_id)`

## 8. Dữ liệu mẫu

Sinh bằng Faker (locale `vi_VN`) với random seed cố định để mọi lần chạy cho cùng dữ liệu, và đáp án của bộ câu hỏi đánh giá không đổi.

| Thành phần | Quy mô |
| --- | --- |
| Năm học | 2025-2026 (đủ hai học kỳ), 2026-2027 (đang ở học kỳ 1) |
| Lớp | Khoảng 12 lớp mỗi năm, 4 lớp mỗi khối |
| Học sinh | 420 mỗi năm học (35 mỗi lớp), tổng khoảng 560: khối 10, 11 lên lớp; khối 12 năm trước đã tốt nghiệp; một số chuyển trường hoặc thôi học; khối 10 mới nhập học |
| Giáo viên | 30, chia theo 5 tổ bộ môn |
| Chuyên cần, khoản thu | Phân bố có chủ đích: một số học sinh vắng nhiều, một số khoản thu học kỳ hiện tại chưa nộp hoặc nộp thiếu |
| Môn tính điểm | 10 môn |
| Điểm | Học kỳ đã kết thúc có đủ thường xuyên, giữa kỳ, cuối kỳ; học kỳ hiện tại chưa có điểm cuối kỳ |
| Tài khoản demo | `admin`, `gv01` (giáo viên), `hs001`, `hs002` (học sinh) |

Dữ liệu được sinh theo một "ngày hiện tại" cố định thay vì ngày chạy script, nên chạy lại vào hôm khác vẫn cho cùng dữ liệu. Toàn bộ là dữ liệu giả.
