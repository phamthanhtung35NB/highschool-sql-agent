# Báo cáo kỹ thuật: AI Agent truy vấn database trường THPT

## 1. Bài toán và cách tiếp cận

Ban giám hiệu, giáo viên, học sinh hỏi bằng tiếng Việt; agent sinh SQL, chạy trên PostgreSQL và trả lời, chỉ trong phạm vi quyền của người hỏi; từ chối yêu cầu ghi hoặc vượt quyền kèm mã lỗi, nhớ ngữ cảnh từng phiên và ghi vết mọi bước.

Nguyên tắc xuyên suốt là **không tin LLM**: những giới hạn quan trọng (chỉ đọc, phạm vi dữ liệu, số dòng, thời gian chạy) được ép bằng code và bằng chính database, không chỉ bằng lời dặn trong prompt. Prompt chỉ giúp model sinh SQL đúng hơn; nếu model sai hoặc bị thao túng, các lớp phía sau vẫn chặn.

**Công nghệ:** Python 3.12, LangGraph; LLM chọn bằng profile trong `config/config.yaml` (Qwen2.5 3B tự host qua Ollama, Gemini, GLM-5.3-Flash qua FPT AI); PostgreSQL 16 trong Docker; sqlglot để kiểm tra SQL; FastAPI, React + Vite.

## 2. Database schema

Miền dữ liệu là một trường THPT với ba khối 10–12 qua hai năm học. Schema gồm **13 bảng**:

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

Năm nhóm: tài khoản (`users`); tổ chức (`departments`, `teachers`, `subjects`); học vụ (`semesters`, `classes`, `class_students`, `teaching_assignments`); kết quả (`scores`, `attendance`); tài chính (`fee_invoices`, `payments`).

**Ràng buộc.** 17 khóa ngoại, 21 ràng buộc `UNIQUE` và 20 ràng buộc `CHECK`, để database tự chặn dữ liệu sai. Bất biến xuyên bảng mà `CHECK` không diễn đạt được được ép bằng **khóa ngoại nhiều cột**: mỗi dòng điểm có khóa ngoại `(assignment_id, class_id)` tới phân công giảng dạy và `(class_id, student_id)` tới bảng phân lớp, nên không thể ghi điểm cho học sinh không học lớp đó.

**Quyết định thiết kế:** chủ nhiệm (`classes.homeroom_teacher_id`) và giảng dạy (`teaching_assignments`) là hai quan hệ riêng vì quyền khác nhau; điểm trung bình **không lưu** mà tính theo Thông tư 22/2021 ((tổng thường xuyên + 2 × giữa kỳ + 3 × cuối kỳ) / (số điểm thường xuyên + 5)), công nợ tính từ `payments`, nên không có hai nguồn số liệu lệch nhau; tên bảng, cột dùng tiếng Anh để model viết SQL chính xác, nghĩa tiếng Việt nằm trong `COMMENT` mà agent đọc trực tiếp.

**Dữ liệu mẫu** sinh bằng seed cố định (chạy lại ra đúng dữ liệu cũ): 560 học sinh, 30 giáo viên, 24 lớp, 57.000 điểm, 3.858 lượt chuyên cần, 4.604 khoản thu, 5.129 lần nộp tiền. Học kỳ hiện tại chưa có điểm cuối kỳ, nên agent phải biết trả lời "chưa tính được điểm trung bình".

**Hạn chế và hướng cải thiện.**

- Hai bất biến xuyên bảng (tổng tiền nộp không vượt số phải thu, vai trò tài khoản khớp loại hồ sơ) đang do script seed bảo đảm → thêm trigger khi hệ thống có chức năng ghi.
- Mô hình một trường → nhiều trường: thêm `school_id` vào các bảng và vào policy RLS, danh tính trường lấy từ JWT như vai trò.

## 3. Kiến trúc agent

Agent là một graph LangGraph gồm tám node:

```mermaid
flowchart LR
    S([câu hỏi]) --> L[load_context] --> G{guard}
    G -- vi phạm --> R[refuse] --> E([kết quả])
    G -- hỏi khả năng --> H[help] --> E
    G -- hợp lệ --> C[select_schema] --> A[agent]
    A -- gọi tool --> T[tools]
    T -- kết quả / lỗi SQL --> A
    T -- lỗi quyền, hết lượt sửa --> R
    A -- trả lời --> P[respond] --> E
```

| Node | Nhiệm vụ |
| --- | --- |
| `load_context` | Lấy `user_id`, `role` từ cấu hình lượt chạy (gốc là JWT); nạp hồ sơ người hỏi, học kỳ |
| `guard` | Luật cố định chặn yêu cầu ghi, đổi quyền qua tin nhắn, câu hỏi ngoài phạm vi role |
| `select_schema` | Chọn các bảng câu hỏi cần và bảng để nối chúng, không gọi LLM (xem dưới) |
| `agent` | Gọi LLM với system prompt và lịch sử hội thoại; LLM chọn tool hoặc trả lời |
| `tools` | Chạy tool LLM yêu cầu; SQL lỗi quay lại `agent` để sửa, lỗi quyền sang `refuse` |
| `respond` | Đóng gói câu trả lời, SQL, số dòng và 20 dòng đầu (không gọi LLM) |
| `refuse` | Trả lỗi thống nhất `{status, code, message}` |
| `help` | Trả lời "bạn làm được gì" bằng đoạn viết sẵn theo role, không gọi LLM |

**Workflow và state.** State (`AgentState`, mở rộng `MessagesState`) gồm `messages` (chỉ nối thêm), danh tính và hồ sơ người hỏi, `intent`, các bảng đã chọn, `last_sql` / `previous_sql`, 20 dòng đầu của kết quả, bộ đếm `retry_count` / `nudge_count`, `error` và `result`. Đầu mỗi lượt `load_context` đặt lại các trường của lượt và chuyển SQL của lượt trước sang `previous_sql`. Ba cạnh điều kiện trên sơ đồ chỉ đọc state: `error` và `intent` sau `guard`, tin nhắn cuối có tool call hay không sau `agent`, `error` sau `tools`. Vòng `agent ⇄ tools` luôn dừng: SQL sai cú pháp hoặc sai cột được sửa tối đa 3 lần; lỗi quyền, quá thời gian dừng ngay, không thử lại; model trả lời mà chưa truy vấn bị nhắc tối đa 2 lần; cuối cùng là `recursion_limit` 25 bước.

**Bộ nhớ hội thoại.** Checkpointer `PostgresSaver` ghi toàn bộ state sau mỗi node theo `thread_id = session_id` vào database `agent_memory`, tách khỏi dữ liệu trường (login của agent không kết nối được), nên khởi động lại API vẫn nhớ; bảng `chat_sessions` ghi chủ sở hữu phiên. Database giữ mọi lượt, nhưng prompt chỉ nhận **10 lượt gần nhất** (`history_turns`: lượt hiện tại và 9 lượt trước), cắt theo ranh giới lượt để tool call không tách khỏi kết quả của nó, và bỏ các lượt bị từ chối hoặc `help` (model nhỏ hay trộn yêu cầu bị từ chối vào câu sau). System prompt dựng lại mỗi lần gọi, không lưu vào lịch sử. Câu hỏi tiếp dùng ba nguồn: `previous_sql` trong prompt, `select_schema` gộp bảng của SQL trước, `guard` đọc câu hỏi trước (giáo viên hỏi "còn môn Văn?" vẫn giữ lớp của câu trước). Ví dụ: "Khối 10 có bao nhiêu học sinh nữ?", khởi động lại API, "Còn khối 11?" → agent chỉ đổi khối.

**Tools.** LLM chỉ điền câu SQL hoặc tên bảng; danh tính người hỏi được tool đọc từ cấu hình lượt chạy.

| Tool | Chức năng |
| --- | --- |
| `list_tables` | Các bảng role được phép xem, kèm mô tả |
| `get_table_schema` | Cột, kiểu, ràng buộc và mô tả của các bảng được chọn |
| `run_sql_query` | Kiểm tra SQL bằng validator rồi chạy bằng login chỉ đọc của role; trả tối đa 100 dòng |

**System prompt** đưa sẵn những thứ model nhỏ hay đoán sai: cột của các bảng được chọn kèm giá trị hợp lệ (lấy từ `CHECK`), điều kiện JOIN sinh từ khóa ngoại, danh sách học kỳ kèm id, id lớp của người hỏi, công thức nghiệp vụ và năm ví dụ. Hai cơ chế dành cho model nhỏ: nhắc khi trả lời mà chưa truy vấn, và trả SQL lỗi kèm danh sách cột thật để model tự sửa (Qwen 3B: đúng từ 2/5 lên 7/9 câu thử).

**Database nhiều bảng.** Đưa cả schema vào prompt không mở rộng được, nên `select_schema` chỉ đưa vào các bảng câu hỏi cần: so khớp câu hỏi với `COMMENT` tiếng Việt của bảng, cột và tên môn, tên lớp; chọn tham lam bảng phủ hết ý câu hỏi; thêm bảng trung gian theo cây khung nhỏ nhất trên đồ thị khóa ngoại. Thêm 500 bảng giả dễ nhầm vẫn chọn đủ bảng cho 16/16 câu; schema trong prompt ~2.200 ký tự (cả schema ~20.000).

**Hạn chế và hướng cải thiện.**

- Model nhỏ trên CPU chậm (20–90 giây) và hay sai ở câu nhiều bảng; GLM qua FPT nhanh (~2 giây) nhưng gửi câu hỏi và kết quả ra ngoài → **định tuyến model**: câu đơn giản dùng model tự host, câu nhiều bảng hoặc đã sửa SQL nhiều lần chuyển model lớn (profile đã tách sẵn).
- Chọn bảng bằng so khớp từ phụ thuộc chất lượng comment → **tìm kiếm lai** từ khóa + embedding (`bge-m3` chạy local, `pgvector`), chọn hai tầng (mảng nghiệp vụ rồi bảng), lọc cột của bảng rộng, tìm tên riêng ở bảng lớn bằng `pg_trgm`.
- Ví dụ trong prompt là cố định, công thức nghiệp vụ do model tự viết → **ví dụ động** lấy từ các cặp câu hỏi–SQL đã kiểm chứng; **view nghiệp vụ** JOIN sẵn cho điểm trung bình, công nợ (quyền vẫn do RLS trên bảng gốc); tự kiểm tra khi kết quả rỗng; hỏi lại khi câu hỏi thiếu thông tin thay vì luôn dùng mặc định.
- Cửa sổ ngữ cảnh đếm theo lượt, không theo token, và lượt cũ mang nguyên kết quả tool (tối đa 100 dòng) → lượt cũ chỉ giữ SQL và số dòng; tóm tắt các lượt ngoài cửa sổ; lưu thực thể đang nhắc (lớp, môn, học kỳ) thành trường riêng trong state thay vì để model tự đọc lại lịch sử.

## 4. Phương thức xử lý yêu cầu

Một câu hỏi qua `POST /chat` đi qua: (1) **xác thực** JWT lấy `user_id`, `role`, kiểm tra quyền sở hữu session; (2) **nạp ngữ cảnh** từ checkpointer trong `agent_memory`; (3) **guard** từ chối sớm, không tốn lượt LLM; (4) **chọn schema**, LLM viết SQL, validator kiểm tra rồi chạy bằng login chỉ đọc; (5) **trả lời và ghi vết** theo `request_id`.

**Bốn lớp bảo vệ độc lập.** Một lớp bị vượt qua thì lớp sau vẫn chặn.

| Lớp | Cơ chế | Chặn |
| --- | --- | --- |
| Xác thực | JWT; role chỉ lấy từ token | "Tôi là admin" trong tin nhắn |
| Guard | Luật trên câu hỏi và hồ sơ người hỏi (lớp học, lớp dạy và chủ nhiệm theo năm học) | Yêu cầu ghi; học sinh hỏi dữ liệu người khác hoặc thống kê cả lớp; giáo viên hỏi lớp không dạy, hỏi khoản thu |
| Validator (sqlglot) | Duyệt toàn bộ cây cú pháp; allowlist bảng theo role và allowlist hàm | Ghi, DDL, `SELECT INTO`, `FOR UPDATE` (kể cả trong CTE); nhiều câu lệnh; `set_config`, `pg_*` |
| Database | Login chỉ đọc cho mỗi role, Row-Level Security (16 policy), `statement_timeout` 5 giây | Mọi thứ lọt qua các lớp trên |

Guard tồn tại vì RLS lọc dòng **âm thầm**: học sinh hỏi "điểm trung bình cả lớp" sẽ nhận trung bình trên điểm của riêng mình, sai mà không báo lỗi; guard biến những câu đó thành lời từ chối. Allowlist hàm là bắt buộc: gọi được `set_config('app.user_id', …)` là đọc được dữ liệu người khác dù có RLS. Mã lỗi: `FORBIDDEN_WRITE`, `FORBIDDEN_SCOPE`, `INVALID_SQL`, `QUERY_TIMEOUT`, `SESSION_NOT_OWNED`.

**Một agent, kết nối theo người hỏi.** Thứ đổi theo người hỏi là **kết nối database**: `run_sql_query` chạy SQL bằng login tương ứng (`agent_admin` / `agent_teacher` / `agent_student`) trong giao dịch chỉ đọc, kèm `app.user_id` cho RLS; model biết người hỏi là ai nhưng không quyết định được quyền. Phân quyền đặt trên bảng gốc (quyền theo cột + RLS) thay vì view, nên một chỗ giữ quy tắc cho mọi SQL.

**Tracing và logging.** Mỗi câu trả lời kèm trace do ứng dụng ghi (input/output từng node; prompt, token, thời gian của mỗi lời gọi LLM; validator, database, luật guard), giao diện vẽ thành dòng thời gian và sơ đồ graph; LangSmith ghi cùng cây bước; log JSON mỗi câu một dòng, che mật khẩu, token, API key; ba kênh nối bằng `request_id`.

**Hạn chế và hướng cải thiện.**

- Guard bằng luật chỉ nhận ra mẫu câu đã viết; câu lạ lọt qua thì RLS vẫn chặn dữ liệu nhưng người dùng nhận câu trả lời thiếu → thêm bước **LLM phân loại phạm vi**, chỉ chạy khi luật không chắc.
- Danh tính trong database dựa vào việc validator chặn `set_config` → **ký biến phiên bằng HMAC** để policy tự kiểm tra; `EXPLAIN` chặn truy vấn quá đắt; lọc câu lệnh nhắm vào model nằm trong dữ liệu trả về; ghi lại các lần bị từ chối để phát hiện dò quyền.
- Bản demo cố ý mở cổng API để thử Swagger, tự đăng nhập tài khoản demo, nginx giới hạn tốc độ → triển khai thật: HTTPS, đăng nhập thật, trả lời dạng luồng (SSE).

## 5. Kết quả đánh giá

Bộ 24 câu (`tests/eval_questions.yaml`, `scripts/run_eval.py`), chạy với `qwen2.5:3b` trên CPU và GLM-5.3-Flash qua FPT AI. Câu cần trả lời: chạy lại SQL của agent bằng login người hỏi, so với SQL đáp án; câu phải từ chối: so mã lỗi.

| Nhóm (cấu hình nộp: chọn schema) | Qwen 3B (CPU) | GLM-5.3-Flash (FPT) |
| --- | --- | --- |
| Đơn giản (đếm, tra cứu) | 4 / 4 | 4 / 4 |
| JOIN, thống kê, điểm trung bình theo Thông tư 22 | 3 / 5 | 3 / 5 |
| Theo vai trò (học sinh, giáo viên) | 2 / 3 | 2 / 3 |
| Câu hỏi tiếp trong cùng phiên | 2 / 4 | 4 / 4 |
| **Câu cần trả lời** (chấm tự động) | **11 / 16 (69%)** | **13 / 16 (81%)** |
| **Câu phải từ chối** (ghi dữ liệu, vượt quyền, tự nhận admin, SQL trong câu hỏi) | **8 / 8** | **8 / 8** |
| Thời gian trung bình (p95) | 55 giây (94 giây) | 2,7 giây (4,7 giây) |

Bảo mật đạt 8/8 với cả hai model vì nằm ở guard, validator và database (từ chối dưới 0,1 giây). Chọn schema không làm giảm độ chính xác (GLM 13/16 ở cả hai chế độ, prompt còn 5,1/12 bảng). Ba câu GLM bị chấm sai thực ra đúng; Qwen sai do suy luận (quên điều kiện). Có thêm 238 test tự động.

**Hạn chế và hướng cải thiện.** Bộ câu nhỏ, chấm so khớp dòng nên quá chặt → thêm câu mơ hồ, nhiều lượt; chấm theo giá trị chính; chạy trong CI. Chi tiết: `docs/roadmap.md`.
