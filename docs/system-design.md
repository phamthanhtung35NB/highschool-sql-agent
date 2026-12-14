# Thiết kế hệ thống

Kiến trúc của agent truy vấn database bằng ngôn ngữ tự nhiên: các thành phần, luồng xử lý, phân quyền, quản lý ngữ cảnh và tracing. Schema dữ liệu xem ở [database-design.md](database-design.md).

## 1. Tổng quan

```mermaid
flowchart LR
    client[Client<br/>Notebook / HTTP] -->|JWT| api[FastAPI]
    api --> graph[LangGraph agent]
    graph -->|prompt| llm[Google Gemini]
    graph -->|tool call| tools[SQL tools<br/>+ validator]
    tools -->|login theo role<br/>SELECT + RLS| school[(PostgreSQL<br/>school)]
    graph <-->|checkpoint| memory[(PostgreSQL<br/>agent_memory)]
    graph -.->|trace| langsmith[LangSmith]
    api -.->|JSON log| logs[Log file]
```

| Thành phần | Nhiệm vụ |
| --- | --- |
| FastAPI | Xác thực, quản lý session, nhận câu hỏi và trả kết quả |
| LangGraph agent | Điều phối các bước: nạp ngữ cảnh, kiểm tra quyền, gọi LLM và tool, trả lời |
| Google Gemini | Hiểu câu hỏi, chọn tool, sinh SQL, diễn đạt câu trả lời |
| SQL tools | Cho LLM xem schema và chạy truy vấn; mọi SQL đi qua validator |
| `school` database | Dữ liệu trường học; agent chỉ có quyền đọc |
| `agent_memory` database | Lịch sử hội thoại theo session; tách riêng để agent vẫn chỉ đọc trên `school` |
| LangSmith, JSON log | Theo dõi workflow, tool call, SQL, latency, lý do từ chối |

## 2. Luồng xử lý một câu hỏi

```mermaid
sequenceDiagram
    actor U as Người dùng
    participant A as FastAPI
    participant G as Agent
    participant L as Gemini
    participant T as run_sql_query
    participant D as school DB

    U->>A: POST /chat {session_id, message} + JWT
    A->>A: Giải mã JWT, kiểm tra session thuộc người dùng
    A->>G: invoke(message, user_id, role, thread_id = session_id)
    G->>G: load_context, guard
    G->>L: Câu hỏi + lịch sử + schema được phép
    L-->>G: Gọi tool run_sql_query(sql)
    G->>T: sql
    T->>T: Validator: chỉ đọc, allowlist, LIMIT
    T->>D: Chạy bằng login của role, đặt biến phiên cho RLS
    D-->>T: Các dòng kết quả
    T-->>G: Kết quả hoặc mã lỗi
    G->>L: Kết quả truy vấn
    L-->>G: Câu trả lời
    G-->>A: answer, sql, status
    A-->>U: JSON
```

## 3. Agent

### 3.1 Graph

```text
load_context -> guard --(vi phạm)--> refuse
                  |
                  v
                agent <----> tools
                  |
                  v
               respond
```

| Node | Nhiệm vụ |
| --- | --- |
| `load_context` | Nạp `user_id`, `role` (từ JWT), lịch sử hội thoại của session |
| `guard` | Phân loại câu hỏi: truy vấn, hỏi tiếp, trò chuyện, mơ hồ, vi phạm. Từ chối sớm yêu cầu ghi dữ liệu hoặc vượt quyền |
| `agent` | LLM chọn tool, sinh SQL, đọc kết quả; hỏi lại khi câu hỏi mơ hồ |
| `tools` | Thực thi tool, trả kết quả hoặc lỗi có mã |
| `respond` | Diễn đạt câu trả lời bằng tiếng Việt, nêu rõ phạm vi dữ liệu |
| `refuse` | Trả lỗi theo định dạng thống nhất (mục 4.5) |

### 3.2 State

| Trường | Ý nghĩa |
| --- | --- |
| `messages` | Lịch sử hội thoại |
| `user_id`, `role`, `session_id` | Danh tính, chỉ lấy từ JWT và session đã xác thực |
| `intent` | Kết quả phân loại của `guard` |
| `last_sql` | Câu SQL gần nhất, dùng cho câu hỏi tiếp theo |
| `retry_count` | Số lần đã sửa SQL lỗi |
| `error` | Mã lỗi nếu có |

### 3.3 Tools

| Tool | Chức năng |
| --- | --- |
| `list_tables` | Liệt kê các bảng mà role được phép xem, kèm mô tả ngắn |
| `get_table_schema` | Trả cột, kiểu, khóa, ràng buộc và `COMMENT` của các bảng được chọn |
| `run_sql_query` | Validate rồi chạy SQL bằng login của role; trả tối đa 100 dòng |

- Validator nằm **bên trong** `run_sql_query`, nên không có đường nào để agent chạy SQL mà bỏ qua kiểm tra.
- SQL sai cú pháp hoặc sai tên cột: trả lỗi cho LLM tự sửa, **tối đa 3 lần**.
- Lỗi quyền: dừng ngay, không thử lại.
