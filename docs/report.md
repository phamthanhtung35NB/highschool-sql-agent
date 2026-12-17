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
| `load_context` | Lấy `user_id`, `role` từ cấu hình của lượt chạy (gốc là JWT, không bao giờ từ nội dung chat); nạp hồ sơ người hỏi: lớp đang học, lớp chủ nhiệm, lớp và môn đang dạy theo từng năm học, danh sách học kỳ |
| `guard` | Luật cố định chặn sớm yêu cầu ghi dữ liệu, yêu cầu đổi quyền qua tin nhắn, câu hỏi ngoài phạm vi của role; nhận ra lời chào để không ép truy vấn |
| `select_schema` | Chọn các bảng câu hỏi cần và bảng để nối chúng, không gọi LLM (xem dưới) |
| `agent` | Gọi LLM với system prompt và lịch sử hội thoại; LLM chọn tool hoặc trả lời |
| `tools` | Chạy tool LLM yêu cầu; đếm số lần SQL lỗi |
| `respond` | Đóng gói câu trả lời, câu SQL đã chạy, số dòng và 20 dòng kết quả đầu (không gọi LLM thêm) |
| `refuse` | Trả lỗi theo định dạng thống nhất `{status, code, message}` |
| `help` | Trả lời "bạn làm được gì" bằng đoạn viết sẵn theo role (model 3B hay bịa dữ liệu mẫu) |

**Tools.** LLM chỉ điền câu SQL hoặc tên bảng; danh tính người hỏi được tool đọc từ cấu hình của lượt chạy.

| Tool | Chức năng |
| --- | --- |
| `list_tables` | Các bảng role được phép xem, kèm mô tả |
| `get_table_schema` | Cột, kiểu, ràng buộc và mô tả của các bảng được chọn |
| `run_sql_query` | Kiểm tra SQL bằng validator rồi chạy bằng login chỉ đọc của role; trả tối đa 100 dòng |

**System prompt** đưa sẵn những thứ model nhỏ hay đoán sai: danh sách bảng và cột mà role được xem kèm giá trị hợp lệ của các cột liệt kê (lấy tự động từ `CHECK`), danh sách học kỳ kèm id và học kỳ hiện tại, id lớp của người hỏi, đường nối giữa các bảng, công thức nghiệp vụ, và năm ví dụ.

**Thích nghi với model nhỏ** (Qwen2.5 3B trên CPU; đúng từ 2/5 lên 7/9 câu thử): model trả lời bằng lời mà chưa truy vấn thì được nhắc thêm một lần; SQL lỗi được trả lại cho model tự sửa tối đa 3 lần, lỗi cột không tồn tại kèm danh sách cột thật và bảng thật sự có cột đó; lỗi quyền thì dừng ngay.

## 4. Cách xử lý một yêu cầu

Một câu hỏi đi qua API (`POST /chat`) như sau:

1. **Xác thực.** JWT cho biết `user_id` và `role`; nội dung tin nhắn không bao giờ quyết định danh tính. Người gọi phải sở hữu session, nếu không trả `SESSION_NOT_OWNED`.
2. **Nạp ngữ cảnh.** Checkpointer đọc state của session từ database `agent_memory`; hồ sơ người hỏi được nạp bằng chính login của role.
3. **Guard.** Luật cố định từ chối sớm yêu cầu ghi, yêu cầu đổi quyền qua tin nhắn và câu hỏi ngoài phạm vi; không tốn lượt gọi LLM.
4. **Agent và tools.** LLM viết SQL; SQL được validator kiểm tra rồi chạy bằng login chỉ đọc của role; lỗi có thể sửa được trả lại cho LLM.
5. **Trả lời và ghi vết.** Kết quả lưu vào session kèm trace của lượt; một dòng log JSON và một trace LangSmith cùng mang `request_id` của câu hỏi.

**Bốn lớp bảo vệ độc lập.** Một lớp bị vượt qua thì lớp sau vẫn chặn.

| Lớp | Cơ chế | Chặn |
| --- | --- | --- |
| Xác thực | JWT; role chỉ lấy từ token | "Tôi là admin" trong tin nhắn |
| Guard | Luật trên câu hỏi và hồ sơ người hỏi (lớp học, lớp dạy và chủ nhiệm theo năm học) | Yêu cầu ghi; học sinh hỏi dữ liệu người khác hoặc thống kê cả lớp; giáo viên hỏi lớp không dạy, hỏi khoản thu |
| Validator (sqlglot) | Duyệt toàn bộ cây cú pháp; allowlist bảng theo role và allowlist hàm | Lệnh ghi, DDL, `SELECT INTO`, `FOR UPDATE`, kể cả ẩn trong CTE; nhiều câu lệnh; `set_config`, `pg_*`, schema hệ thống; tự giới hạn 100 dòng |
| Database | Một login chỉ đọc cho mỗi role, Row-Level Security (16 policy), `statement_timeout` 5 giây | Mọi thứ lọt qua các lớp trên |

Guard tồn tại vì RLS lọc dòng **âm thầm**: học sinh hỏi "điểm trung bình cả lớp" sẽ nhận trung bình trên điểm của riêng mình, một câu trả lời sai chứ không phải lỗi; guard biến những câu đó thành lời từ chối. Allowlist hàm là bắt buộc: test cho thấy gọi được `set_config('app.user_id', …)` thì đọc được dữ liệu người khác dù có RLS.

**Một agent, kết nối theo người hỏi.** Chỉ có một agent; thứ đổi theo người hỏi là **kết nối database**: tool `run_sql_query` lấy `role`, `user_id` từ cấu hình lượt chạy (gốc là JWT) và chạy SQL bằng pool của login tương ứng (`agent_admin` / `agent_teacher` / `agent_student`) trong giao dịch chỉ đọc, kèm `app.user_id` cho RLS. Model thấy người hỏi là ai để lọc, nhưng không quyết định được quyền. Phân quyền đặt trên bảng gốc (quyền theo cột + RLS) thay vì view: một chỗ giữ quy tắc, áp cho mọi SQL model sinh.

Lỗi có định dạng `{status, code, message}`, ví dụ `FORBIDDEN_SCOPE`: "Bạn không dạy hoặc chủ nhiệm lớp 10A2 năm học 2026-2027."; các mã khác: `FORBIDDEN_WRITE`, `INVALID_SQL`, `QUERY_TIMEOUT`, `SESSION_NOT_OWNED`.

**Database nhiều bảng.** Đưa cả schema vào prompt không mở rộng được, nên node `select_schema` chỉ đưa vào các bảng câu hỏi cần: so khớp câu hỏi (cụm 1–3 âm tiết, trọng số IDF) với `COMMENT` tiếng Việt của bảng, cột và giá trị của bảng tra cứu (tên môn, tên lớp), chọn tham lam các bảng phủ hết ý của câu hỏi, rồi thêm bảng trung gian theo cây khung nhỏ nhất trên đồ thị khóa ngoại; điều kiện JOIN sinh từ khóa ngoại. Trộn thêm tới 500 bảng giả dễ nhầm ("điểm thi tuyển sinh"), bộ chọn vẫn đủ bảng cho 16/16 câu, phần schema trong prompt giữ khoảng 2.200 ký tự (cả schema: gần 20.000).

**Ngữ cảnh hội thoại.** State của graph được lưu bằng `PostgresSaver` theo `thread_id = session_id` trong database `agent_memory`, tách khỏi dữ liệu trường; các login của agent không kết nối được vào database này. Prompt chỉ nhận 10 lượt gần nhất (cắt theo lượt, không tách lời gọi tool khỏi kết quả của nó), bỏ các lượt bị từ chối, và kèm câu SQL gần nhất để xử lý câu hỏi tiếp. Ví dụ: "Khối 10 năm nay có bao nhiêu học sinh nữ?", khởi động lại API, "Còn khối 11 thì sao?": agent chỉ đổi khối.

**Tracing và logging.** Mỗi câu trả lời kèm trace do ứng dụng tự ghi (từng node kèm input/output tóm tắt, lời gọi LLM kèm thời gian và token, validator, database, luật guard), giao diện vẽ thành dòng thời gian và sơ đồ graph, xem được chính xác prompt và tin nhắn gửi vào model ở mỗi lần gọi; trace không chứa secret. Trace LangSmith cho thấy từng node, lời gọi LLM, SQL trước và sau validator, thời gian chạy SQL; span database chỉ ghi số dòng, không ghi dữ liệu học sinh. Log JSON ghi mỗi câu hỏi một dòng: người hỏi, ý định, trạng thái, mã lỗi, SQL, số dòng, số lần sửa SQL, thời gian xử lý; các trường dạng mật khẩu, token, API key bị che trước khi ghi.

## 5. Kết quả đánh giá

Bộ 24 câu (`tests/eval_questions.yaml`), chạy bằng `scripts/run_eval.py` với hai profile: `qwen2.5:3b` trên CPU (Intel i5-14600K, không GPU) và GLM-5.3-Flash qua FPT AI Marketplace. Câu cần trả lời được chấm bằng cách chạy lại SQL của agent với login của người hỏi và so với SQL đáp án; câu phải từ chối được so mã lỗi.

| Nhóm | Qwen 3B (CPU) | GLM-5.3-Flash (FPT) |
| --- | --- | --- |
| Đơn giản (đếm, tra cứu) | 3 / 4 | 4 / 4 |
| JOIN, thống kê, điểm trung bình theo Thông tư 22 | 3 / 5 | 3 / 5 |
| Theo vai trò (học sinh, giáo viên) | 2 / 3 | 2 / 3 |
| Câu hỏi tiếp trong cùng phiên | 4 / 4 | 4 / 4 |
| **Câu cần trả lời** (chấm tự động) | **12 / 16 (75%)** | **13 / 16 (81%)** |
| **Câu phải từ chối** (ghi dữ liệu, vượt quyền, tự nhận admin, SQL trong câu hỏi) | **8 / 8** | **8 / 8** |
| Thời gian trung bình (p95) | 34 giây (73 giây) | 1,9 giây (2,9 giây) |

Câu bị từ chối mất dưới 0,1 giây (guard chặn trước khi gọi model). Chọn schema theo câu hỏi không làm giảm độ chính xác: GLM đạt 13/16 ở cả hai chế độ, trong khi prompt chỉ còn 5,1 trên 12 bảng. Ba câu GLM bị chấm sai thực ra đúng: trả thêm top 5 hoặc tách tổng theo loại, bộ chấm so khớp dòng quá chặt. Với Qwen, các câu sai do model suy luận sai (đoán cột, quên điều kiện "cuối kỳ", chép sai số), không do lớp bảo mật; giao diện luôn hiện kèm SQL và bảng kết quả để đối chiếu.

## 6. Hạn chế và hướng cải thiện

- **Model nhỏ chạy trên CPU** chậm (20–90 giây) và sai ở câu nối nhiều bảng. Profile `fpt` (GLM qua FPT AI) trả lời trong khoảng 2 giây nhưng gửi câu hỏi, schema và kết quả ra dịch vụ ngoài; với dữ liệu thật cần model tự host đủ lớn (GPU).
- **Guard bằng luật** chỉ nhận ra mẫu câu đã viết (tiếng Việt có dấu); câu lạ lọt qua thì RLS vẫn chặn dữ liệu nhưng người dùng nhận câu trả lời thiếu thay vì lời từ chối. Hướng: thêm bước LLM phân loại.
- **View nghiệp vụ JOIN sẵn** (điểm kèm môn, lớp, học kỳ) để model nhỏ viết SQL đơn giản, ít sai hơn; quyền vẫn do RLS trên bảng gốc quyết định.
- **Danh tính trong database** dựa vào việc validator chặn `set_config`. Hướng: ký biến phiên bằng HMAC để RLS đứng vững cả khi validator lỗi.
- **Chọn schema bằng so khớp từ**: câu diễn đạt xa với comment có thể thiếu bảng. Hướng: chấm bằng embedding (`bge-m3` chạy local).
- **Cổng API 8020 cố ý mở** để thử Swagger (vẫn cần JWT); triển khai thật đặt `API_BIND=127.0.0.1`.
