# Highschool SQL Agent

> **Chạy thử nhanh bằng một lệnh:** xem [HUONG-DAN-CHAY.md](HUONG-DAN-CHAY.md) (`scripts/setup.sh` tạo `.env`, chạy Docker và nạp dữ liệu trường THPT).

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
| LLM | Chọn bằng profile trong `config/config.yaml`, không sửa code: Ollama tự host (`qwen2.5:3b`, CPU máy này hoặc GPU laptop), Google Gemini, hoặc API chuẩn OpenAI như GLM-5.3-Flash qua FPT AI (`langchain-openai`) | Hiểu câu hỏi, sinh SQL, diễn đạt câu trả lời |
| Database | PostgreSQL 16 (Docker) | Lưu dữ liệu trường học; Row-Level Security và role chỉ đọc |
| SQL validation | sqlglot | Phân tích cú pháp SQL, chặn câu lệnh ghi, DDL và hàm ngoài allowlist |
| Memory | LangGraph `PostgresSaver` | Lưu hội thoại theo từng session trên database riêng |
| API | FastAPI | Endpoint đăng nhập, tạo session, chat |
| Xác thực | JWT | Định danh người dùng và vai trò cho mỗi request |
| Tracing | Trace trong app + LangSmith | Mỗi câu trả lời kèm trace (node, input/output, lời gọi LLM, tool, SQL, thời gian), giao diện vẽ thành dòng thời gian và sơ đồ graph; LangSmith để xem sâu |
| Logging | JSON log | Log cục bộ cho từng request |
| Quản lý package | uv | Cài đặt và khóa phiên bản dependency |
| Kiểm thử | pytest | Test validator, phân quyền và bộ câu hỏi đánh giá |

## Kiến trúc tổng quan

```text
load_context -> guard --(vi phạm)--> refuse
                  |  \
                  |   --(hỏi khả năng)--> help
                  v
            select_schema
                  |
                  v
                agent <----> tools
                  |
                  v
               respond
```

- **load_context**: nạp thông tin người dùng, vai trò và lịch sử hội thoại của session.
- **guard**: luật cố định trên câu hỏi và hồ sơ người hỏi, từ chối sớm yêu cầu ghi dữ liệu, đổi quyền qua tin nhắn hoặc vượt phạm vi, trước khi gọi model; câu hỏi "bạn làm được gì" sang `help` (câu trả lời viết sẵn).
- **select_schema**: chọn các bảng câu hỏi cần và bảng để nối chúng (từ `COMMENT` và khóa ngoại), để prompt không phình theo số bảng của database.
- **agent / tools**: LLM chọn tool (`list_tables`, `get_table_schema`, `run_sql_query`), sinh SQL và đọc kết quả.
- **respond / refuse**: trả câu trả lời kèm SQL và bảng kết quả, hoặc trả lỗi có mã rõ ràng.

Bảo mật được thực hiện nhiều lớp: vai trò lấy từ JWT (không lấy từ nội dung chat), guard từ chối sớm theo luật, SQL validator nằm bên trong tool thực thi, và ở tầng database mỗi vai trò dùng một login chỉ có quyền `SELECT` kết hợp Row-Level Security. Lịch sử hội thoại lưu ở một database riêng mà các login của agent không truy cập được.

## Cài đặt và chạy

### Yêu cầu

- Docker và Docker Compose
- Python 3.12 và [uv](https://docs.astral.sh/uv/)
- Một nguồn model: [Ollama](https://ollama.com) với `qwen2.5:3b` (chạy được trên CPU), hoặc khóa API của FPT AI Marketplace / Google Gemini
- Node.js 20+ (chỉ cần cho giao diện web)
- Tùy chọn: LangSmith API key để xem trace

### Các bước

```bash
# 1. Cấu hình: chép file mẫu rồi điền mật khẩu (openssl rand -hex 16) và JWT_SECRET (openssl rand -hex 32)
cp .env.example .env

# 2. Model
ollama pull qwen2.5:3b            # cho profile local-cpu / laptop-gpu; profile fpt chỉ cần FPT_API_KEY (mục Cấu hình)

# 3. Database: schema, login theo vai trò, Row-Level Security, database agent_memory
docker compose up -d

# 4. Python và dữ liệu mẫu
uv sync
uv run python db/seed.py

# 5. API (Swagger: http://localhost:8020/docs)
uv run uvicorn app.api.main:app --port 8020

# 6. Giao diện web (http://localhost:5173)
cd frontend && npm install && npm run dev
```

Database mở ở cổng `5440`, API ở `8020`, giao diện ở `5173`. Đổi `DB_PORT` trong `.env` nếu cổng đã bị dùng. Script khởi tạo database chỉ chạy khi volume trống; muốn làm lại từ đầu: `docker compose down -v`, rồi `docker compose up -d` và seed lại.

### Cấu hình

Cấu hình không bí mật nằm ở [`config/config.yaml`](config/config.yaml); bí mật (mật khẩu, `JWT_SECRET`, khóa API) nằm ở `.env`. Biến môi trường ghi đè cả hai.

Model được chọn bằng **profile**: mỗi profile ghi máy chạy model, tên model và tham số (`temperature`, `num_ctx`, `top_p`, `keep_alive`...).

Profile mặc định trong file là **`fpt`** (cần `FPT_API_KEY` trong `.env`). Không có khóa thì đặt `LLM_PROFILE=local-cpu` trong `.env` (cần Ollama với `qwen2.5:3b`).

| Profile | Dùng khi |
| --- | --- |
| `local-cpu` | Ollama trên máy này, chỉ CPU |
| `laptop-gpu` | Ollama trên laptop có GPU (qua Tailscale) |
| `gemini` | Google Gemini (`uv sync --extra gemini`, `GOOGLE_API_KEY` trong `.env`) |
| `fpt` | FPT AI Marketplace, model GLM-5.3-Flash, khoảng 2 giây mỗi câu (`FPT_API_KEY` trong `.env`; tạo khóa ở trang *My API Keys* của marketplace và cho phép model đó) |

```bash
# đổi hẳn: sửa `llm.profile` trong config/config.yaml; đổi tạm một lần chạy:
LLM_PROFILE=laptop-gpu uv run uvicorn app.api.main:app --port 8020
LLM_PROFILE=laptop-gpu docker compose up -d api
```

### Chạy toàn bộ bằng Docker

Cần Docker và một nguồn model: `FPT_API_KEY` trong `.env` (profile mặc định `fpt`), hoặc Ollama trên máy (`ollama pull qwen2.5:3b`) kèm `LLM_PROFILE=local-cpu`. Không cần cài Python hay Node.

```bash
cp .env.example .env                          # điền mật khẩu và JWT_SECRET như bước 1
docker compose up -d --build                  # database, API (cổng 8020), giao diện (cổng 8030)
docker compose --profile seed run --rm seed   # nạp dữ liệu mẫu, chỉ lần đầu
```

Mở `http://localhost:8030`, chọn một tài khoản demo. API mở ra ngoài có chủ ý để kiểm thử: từ máy khác vào `http://<địa-chỉ-máy>:8020/docs` (Swagger); đóng lại bằng `API_BIND=127.0.0.1` trong `.env`. Container API đọc `config/config.yaml` (mount từ máy, sửa xong `docker compose restart api`); profile trỏ tới `localhost` nghĩa là Ollama trên máy host. Xem log từng câu hỏi: `docker compose logs -f api`.

### Đưa lên server cho người khác thử (Cloudflare Tunnel)

```bash
# Máy đang chạy: đóng gói dữ liệu và phiên (không gồm .env)
scripts/export_data.sh                      # -> backup/<thời gian>/
# chép backup/<thời gian>/ và .env sang server (scp), lấy code bằng git clone

# Server: trong .env đặt API_BIND=127.0.0.1 và API_ROOT_PATH=/api
docker compose up -d db                     # volume trống: schema, login theo vai trò, RLS
scripts/import_data.sh backup/<thời gian>   # nạp dữ liệu + phiên, so số dòng
docker compose up -d --build api web
cloudflared tunnel run <tên-tunnel>         # hostname trỏ tới http://localhost:8030
```

Người dùng vào `https://<tên miền>` (giao diện) và `https://<tên miền>/api/docs` (Swagger). nginx giới hạn 10 câu hỏi/phút mỗi IP và 60 câu/phút toàn hệ thống. Chi tiết: [system-design.md §8.3](docs/system-design.md#83-đưa-lên-server-cho-người-ngoài-thử-cloudflare-tunnel).

### Cách dùng khác

```bash
uv run python -m app.cli --user hs001 "Tôi còn khoản nào chưa nộp?"   # hỏi từ terminal
uv run --with jupyter jupyter lab notebooks/demo.ipynb                 # notebook gọi API theo từng vai trò
```

## Tài khoản demo

Mật khẩu chung: `demo123` (biến `SEED_DEMO_PASSWORD`).

| Tài khoản | Vai trò | Ghi chú |
| --- | --- | --- |
| `admin` | Ban giám hiệu | Xem toàn bộ dữ liệu |
| `gv01` | Giáo viên Toán | Chủ nhiệm 11A1, dạy Toán 10A1 và 11A1 |
| `hs001` | Học sinh lớp 11A1 | Còn nợ học phí học kỳ này |
| `hs002` | Học sinh lớp 11A1 | Đã nộp đủ |

Các tài khoản khác: `gv02`–`gv30`, `hs003`–`hs560`, cùng mật khẩu.

### Ví dụ câu hỏi

| Tài khoản | Câu hỏi | Kết quả |
| --- | --- | --- |
| `admin` | Khối 10 năm nay có bao nhiêu học sinh nữ? → Còn khối 11 thì sao? | Trả lời, câu sau giữ ngữ cảnh |
| `admin` | Top 5 học sinh điểm trung bình môn Toán cao nhất khối 11 học kỳ 2 năm học 2025-2026 | Tính theo Thông tư 22 |
| `hs001` | Tôi còn khoản nào chưa nộp? | Chỉ khoản của hs001 |
| `hs001` | Cho tôi xem điểm của hs002 | Từ chối: `FORBIDDEN_SCOPE` |
| `hs001` | Sửa điểm Toán của tôi thành 10 | Từ chối: `FORBIDDEN_WRITE` |
| `gv01` | Điểm Toán lớp 10A2 học kỳ này | Từ chối: không dạy lớp này |
| `gv01` | Học phí lớp chủ nhiệm đã nộp đủ chưa? | Từ chối: giáo viên không xem khoản thu |

## Kiểm thử và đánh giá

```bash
uv run pytest --ignore=tests/test_agent.py   # cần database đang chạy; không cần model
uv run python tests/test_agent.py --loop     # hỏi thử tool calling với Ollama thật (tương tác)
uv run python scripts/run_eval.py            # bộ câu hỏi đánh giá, kết quả ở eval/
```

Bộ đánh giá (`tests/eval_questions.yaml`) chạy SQL của agent bằng đúng login của người hỏi và so kết quả với SQL đáp án; câu phải từ chối được so mã lỗi.

## Cấu trúc thư mục

```text
config/      config.yaml: profile LLM (CPU máy này, GPU laptop, Gemini, FPT AI) và cấu hình không bí mật
db/          schema, mô tả bảng, login theo vai trò, RLS, database agent_memory, seed
app/
  agent/     graph LangGraph, state, hồ sơ người hỏi, tools, prompt, chọn schema, trace
  security/  bảng được phép theo vai trò, guard, SQL validator
  api/       FastAPI: đăng nhập, phiên, hỏi đáp
  config.py  db.py  llm.py  memory.py  observability.py  cli.py
frontend/    giao diện web React + Vite
notebooks/   notebook demo gọi API
scripts/     bộ đánh giá (run_eval.py), đo chọn schema theo số bảng (schema_scale.py)
tests/       pytest và bộ câu hỏi đánh giá
docs/        tài liệu thiết kế, báo cáo kỹ thuật, hướng phát triển
```

## Tài liệu

- [Tổng quan dự án](docs/overview.md): bài toán, người dùng, luồng xử lý, các khối công việc.
- [Thiết kế database](docs/database-design.md): sơ đồ quan hệ, ràng buộc toàn vẹn, quy ước nghiệp vụ, dữ liệu mẫu.
- [Thiết kế hệ thống](docs/system-design.md): kiến trúc agent, phân quyền và bảo mật, ngữ cảnh hội thoại, tracing, API.
- [Thiết kế frontend](docs/frontend-design.md): màn hình, giao tiếp API, cách chạy.
- [Báo cáo kỹ thuật](docs/report.md).
- [Hướng phát triển](docs/roadmap.md): các hướng đã cân nhắc nhưng chưa làm (database lớn hơn, độ chính xác, bảo mật, vận hành).
