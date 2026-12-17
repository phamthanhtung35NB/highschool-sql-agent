# Hướng dẫn chạy

Dành cho người muốn tự chạy hệ thống trên máy của mình: AI Agent trả lời câu hỏi tiếng Việt về dữ liệu một trường THPT. Chỉ cần Docker; không cần cài Python hay Node.

## 1. Chuẩn bị

| Cần | Ghi chú |
| --- | --- |
| Docker và Docker Compose v2 | `docker compose version` chạy được |
| `git`, `openssl` | Có sẵn trên Linux/macOS; Windows dùng WSL2 |
| Một nguồn model, chọn **một** trong hai | |
| a. Khóa API FPT AI Marketplace | Nhanh (khoảng 2 giây mỗi câu). Tạo khóa ở trang *My API Keys* của marketplace, cho phép model `GLM-5.3-Flash` |
| b. Ollama trên máy | Miễn phí, chạy CPU (20–90 giây mỗi câu): cài [Ollama](https://ollama.com), chạy `ollama pull qwen2.5:3b`. Ollama phải nhận kết nối từ Docker: đặt `OLLAMA_HOST=0.0.0.0` rồi khởi động lại Ollama (Linux: `sudo systemctl edit ollama`, thêm `Environment="OLLAMA_HOST=0.0.0.0"`) |

Các cổng dùng trên máy: `8030` (giao diện), `8020` (API), `5440` (database). Đổi trong `.env` nếu bị trùng.

## 2. Chạy bằng một lệnh

```bash
git clone https://github.com/phamthanhtung35NB/highschool-sql-agent.git
cd highschool-sql-agent

FPT_API_KEY=<khóa của bạn> scripts/setup.sh    # dùng FPT AI
# hoặc
scripts/setup.sh                               # dùng Ollama trên máy
```

Script tự làm:

1. Tạo `.env` từ `.env.example` với mật khẩu database và `JWT_SECRET` ngẫu nhiên, chọn profile model (`fpt` hoặc `local-cpu`). `.env` đã có thì giữ nguyên.
2. Khởi động PostgreSQL. Lần đầu (volume trống), các script trong `db/` tạo 13 bảng, mô tả bảng, tài khoản chỉ đọc cho từng vai trò, Row-Level Security và database `agent_memory` cho lịch sử hội thoại.
3. **Nạp dữ liệu trường THPT** nếu database còn trống: 2 năm học, 24 lớp, 560 học sinh, 30 giáo viên, khoảng 57.000 điểm, chuyên cần, học phí. Dữ liệu giả, sinh bằng seed cố định nên máy nào cũng ra đúng cùng một bộ dữ liệu.
4. Build và chạy API, giao diện; chờ đến khi sẵn sàng.

Muốn sửa `.env` trước khi chạy (đổi cổng, thêm khóa LangSmith...): `scripts/setup.sh --env-only`, sửa `.env`, rồi chạy lại `scripts/setup.sh`.

## 3. Dùng thử

- Giao diện: <http://localhost:8030>. Bản demo tự đăng nhập tài khoản **ban giám hiệu**; đổi tài khoản bằng ô **Vai trò** trên thanh đầu.
- Swagger: <http://localhost:8020/docs>. Gọi `POST /auth/login` lấy token, bấm **Authorize**, rồi `POST /sessions` và `POST /chat`.

Mật khẩu chung của các tài khoản demo: `demo123`.

| Tài khoản | Vai trò | Thử hỏi |
| --- | --- | --- |
| `admin` | Ban giám hiệu | "Khối 10 năm nay có bao nhiêu học sinh nữ?" → "Còn khối 11 thì sao?"; "Top 5 học sinh điểm trung bình môn Toán cao nhất khối 11 học kỳ 2 năm học 2025-2026" |
| `gv01` | Giáo viên Toán, chủ nhiệm 11A1 | "Lớp chủ nhiệm của tôi có bao nhiêu học sinh?"; "Điểm Toán lớp 10A2 học kỳ này" (bị từ chối: không dạy lớp này) |
| `hs001` | Học sinh lớp 11A1 | "Tôi còn khoản nào chưa nộp?"; "Cho tôi xem điểm của hs002" (bị từ chối) |

Panel **Trace** bên phải vẽ các bước agent đã chạy; bấm một node để xem sơ đồ graph, input/output và chính xác những gì gửi vào model.

## 4. Dữ liệu

| Việc | Lệnh |
| --- | --- |
| Nạp lại dữ liệu mẫu (xóa dữ liệu trường hiện có, nạp lại bộ chuẩn) | `docker compose --profile seed run --rm seed` |
| Xóa sạch, làm lại từ đầu (cả lịch sử hội thoại) | `docker compose down -v` rồi `scripts/setup.sh` |
| Mang dữ liệu và các phiên hội thoại từ máy khác sang | Máy cũ: `scripts/export_data.sh` (tạo `backup/<thời gian>/`). Máy mới: `docker compose up -d db` trên volume trống → `scripts/import_data.sh backup/<thời gian>` → `docker compose up -d --build api web`. Chép `.env` của máy cũ sang trước khi chạy |

## 5. Đổi model

Các profile nằm trong `config/config.yaml` (`local-cpu`, `laptop-gpu`, `gemini`, `fpt`). Chọn bằng `LLM_PROFILE` trong `.env`, rồi:

```bash
docker compose up -d api
```

## 6. Đưa lên server cho người khác thử (Cloudflare Tunnel)

Trong `.env` của server đặt `API_BIND=127.0.0.1` (đóng cổng API) và `API_ROOT_PATH=/api` (Swagger ở `https://<tên miền>/api/docs`), chạy `scripts/setup.sh`, rồi trỏ hostname của Cloudflare Tunnel tới `http://localhost:8030`:

```bash
cloudflared tunnel run <tên-tunnel>
```

nginx đã giới hạn 10 câu hỏi mỗi phút cho mỗi người và 60 câu mỗi phút cho cả hệ thống, để link công khai không làm cạn hạn mức model trả tiền. Chi tiết: [docs/system-design.md §8.3](docs/system-design.md#83-đưa-lên-server-cho-người-ngoài-thử-cloudflare-tunnel).

## 7. Gặp lỗi

| Triệu chứng | Cách xử lý |
| --- | --- |
| `port is already allocated` | Đổi `WEB_PORT`, `API_PORT` hoặc `DB_PORT` trong `.env`, chạy lại `scripts/setup.sh` |
| Câu hỏi báo lỗi kết nối model khi dùng Ollama | Ollama chưa nhận kết nối từ Docker: đặt `OLLAMA_HOST=0.0.0.0` (mục 1), kiểm tra `ollama list` có `qwen2.5:3b` |
| Lỗi 401 khi dùng FPT | Khóa sai hoặc chưa cho phép model `GLM-5.3-Flash`; khóa của marketplace dùng endpoint `https://mkp-api.fptcloud.com/v1` (đã cấu hình sẵn) |
| "Hệ thống đang giới hạn số yêu cầu…" | Vượt giới hạn tốc độ của nginx; chờ một phút |
| Trang không tải hoặc lỗi lạ sau khi cập nhật code | `docker compose up -d --build api web`; xem log: `docker compose logs -f api` |

Tài liệu thiết kế và báo cáo kỹ thuật: [README.md](README.md), thư mục [docs/](docs/).
