# Thiết kế frontend

Giao diện web để hỏi đáp với agent theo từng vai trò. Frontend chỉ gọi API (xem [system-design.md §7](system-design.md#7-api)); mọi kiểm soát quyền vẫn nằm ở backend và database.

## 1. Mục tiêu và phạm vi

- Người dùng đăng nhập, hỏi bằng tiếng Việt, xem câu trả lời kèm SQL đã chạy và bảng kết quả.
- Thấy rõ phân quyền: mỗi vai trò thấy phạm vi dữ liệu của mình; yêu cầu bị từ chối hiện mã lỗi.
- Quản lý phiên hội thoại: tạo phiên mới, mở lại phiên cũ, hỏi tiếp trong cùng phiên.

Ngoài phạm vi: thêm, sửa, xóa dữ liệu; biểu đồ; quản trị tài khoản; ứng dụng di động cài đặt (PWA).

## 2. Công nghệ

| Thành phần | Lựa chọn | Lý do |
| --- | --- | --- |
| Thư viện UI | React 19 | Phổ biến, hệ sinh thái lớn |
| Công cụ build | Vite 8 | Khởi động nhanh, cấu hình ít; proxy API khi phát triển |
| Điều hướng | React Router 7 | Hai màn hình chính, bảo vệ route theo trạng thái đăng nhập |
| Ngôn ngữ | JavaScript (JSX) | Giao diện nhỏ; tránh thêm bước kiểm tra kiểu |
| Giao diện | CSS thuần với biến CSS | Không thêm framework CSS; dễ đổi màu chủ đạo |
| Kiểm tra mã | oxlint (mặc định của template Vite), chỉ bật luật bắt lỗi chạy thật (`no-undef`, `rules-of-hooks`...) | `vite build` không bắt biến chưa khai báo; `npm run build` chạy lint trước |
| Phục vụ bản build | nginx trong Docker, chuyển tiếp `/api` tới backend | Cùng origin nên không cần CORS |

Không thêm thư viện hiển thị: câu trả lời được render bằng một bộ Markdown nhỏ tự viết (`Markdown.jsx`: đoạn văn, in đậm, `code`, danh sách, bảng; dựng phần tử React, không chèn HTML nên output của model không chèn được mã), SQL được tô màu bằng một hàm tách token nhỏ.

## 3. Màn hình

### 3.1 Đăng nhập (`/dang-nhap`)

- Form tên đăng nhập, mật khẩu.
- Các thẻ tài khoản demo (Ban giám hiệu, Giáo viên, hai Học sinh), bấm là đăng nhập thật bằng tài khoản đó (mật khẩu demo của dữ liệu mẫu); vai trò vẫn đến từ JWT, giao diện không tự gửi vai trò.
- Bản demo: khi chưa có token, giao diện **tự đăng nhập tài khoản demo đầu tiên (admin)** để mở thẳng màn hỏi đáp; đổi tài khoản bằng ô chọn trên thanh đầu. Chỉ hợp với dữ liệu giả; bản thật bỏ bước này và luôn qua màn đăng nhập.

### 3.2 Hỏi đáp (`/`)

```text
┌────────────┬─────────────────────────────────────────┬───────────────┐
│ + Phiên mới│ Tên · Vai trò · [Vai trò: ▾]  [Ẩn log] │ Trace [lượt▾] │
│            │ Phạm vi dữ liệu được xem                │               │
│ Danh sách  ├─────────────────────────────────────────┤ Tổng hợp      │
│ phiên      │ Câu hỏi (bấm để xem trace lượt này)     │ Đường đi      │
│            │ Câu trả lời                             │ 1 load_context│
│            │   ▸ SQL đã chạy · ▸ Bảng kết quả        │ → 2 guard → … │
│            │ Thẻ từ chối: mã lỗi + thông báo         │ Dòng thời gian│
│            ├─────────────────────────────────────────┤ (thác nước)   │
│            │ [Gợi ý câu hỏi theo vai trò]            │               │
│            │ [ Nhập câu hỏi…                 ] [Gửi] │ model · id    │
└────────────┴─────────────────────────────────────────┴───────────────┘
```

| Thành phần | Nội dung |
| --- | --- |
| Thanh đầu | Tên, vai trò, lớp (học sinh) hoặc lớp chủ nhiệm / lớp đang dạy (giáo viên) |
| Danh sách phiên | Tạo phiên mới; chọn phiên cũ để xem lại và hỏi tiếp. "Phiên mới" chỉ là màn hình trống, phiên được tạo trên server khi gửi câu hỏi đầu, nên không sinh phiên rỗng; nút bị khóa khi phiên hiện tại chưa có câu hỏi. Phiên chưa có câu hỏi (do bản cũ tạo) bị ẩn |
| Tin nhắn trả lời | Câu trả lời render Markdown cơ bản (model hay trả bảng, in đậm); khối thu gọn "SQL đã chạy" có tô màu cú pháp; bảng kết quả (tối đa 20 dòng đầu); số dòng, thời gian xử lý |
| Thẻ từ chối | Màu cam khi `status = denied`, đỏ khi `error`; hiện mã lỗi (`FORBIDDEN_WRITE`, `FORBIDDEN_SCOPE`...) và thông báo |
| Gợi ý câu hỏi | Theo vai trò, gồm cả câu minh họa bị từ chối |
| Trạng thái chờ | Đồng hồ đếm giây và nút hủy (mục 6) |
| Panel trace | Cột bên phải, ẩn/hiện được; vẽ `result.trace` của lượt đang chọn (mục 3.3) |
| Đổi vai trò | Ô chọn tài khoản demo trên thanh đầu, đăng nhập lại bằng tài khoản đó để thử phân quyền nhanh |

### 3.3 Panel trace

Vẽ đúng dữ liệu backend ghi (`system-design.md` mục 6.1), không tự suy luận bước nào.

| Phần | Nội dung |
| --- | --- |
| Chọn lượt | Danh sách câu hỏi của phiên; mặc định lượt mới nhất; bấm vào câu hỏi trong khung chat cũng chọn lượt đó |
| Tổng hợp | Tổng thời gian; thanh tỉ lệ LLM / database / còn lại; số lời gọi LLM, token vào/ra, số câu SQL, số lần sửa, số lần nhắc; tên model |
| Đường đi | Từng node theo đúng thứ tự đã chạy, đánh số (`1 load_context → 2 guard → 3 select_schema → 4 agent → 5 tools → 6 agent…`), không gộp node lặp lại. Bấm một node để mở dialog chi tiết |
| Thác nước | Mỗi bước một dòng: tên (thụt lề theo bước cha), thanh đặt theo `start_ms` và `duration_ms` trên trục thời gian của lượt, màu theo loại (node, LLM, tool, validator, database, guard), đỏ khi lỗi |
| Chi tiết | Bấm dòng của bước con (LLM, tool, validator, database, guard) để mở chi tiết ngay dưới dòng: SQL, token, mã lỗi, luật guard. Bấm dòng node thì mở dialog chi tiết node (dưới) |

Lượt đang chờ hiện đồng hồ; lượt cũ không có trace hiện "Lượt này chưa có trace".

**Dialog chi tiết node** (mở khi bấm node ở đường đi hoặc dòng node ở thác nước; đóng bằng Esc hoặc bấm nền):

| Phần | Nội dung |
| --- | --- |
| Sơ đồ graph | Vẽ đủ 8 node và các cạnh của graph (SVG). Node và cạnh lượt này đi qua được tô màu, kèm số lần chạy; node chưa chạy mờ đi. Bấm node để chọn |
| Các lần chạy | Dãy node theo thứ tự đã chạy (agent lần 1, 2, 3…), nút trước/sau |
| Gửi vào model (chỉ `agent`) | Mỗi lời gọi model: system prompt (thu gọn, mở ra xem toàn bộ), từng tin nhắn gửi vào theo vai (người hỏi, model, tool, lời nhắc), tool được gắn; rồi thứ model trả về (nội dung hoặc tool call kèm SQL), token, thời gian |
| Bước con (`tools`) | Tool, validator (SQL sau chuẩn hóa), PostgreSQL (thời gian, số dòng), lỗi |
| Bảng được chọn (chỉ `select_schema`) | Số bảng đưa vào prompt trên số bảng role được xem; bảng khớp câu hỏi kèm cụm từ đã khớp, bảng được comment nhắc tới, bảng thêm để nối; các điều kiện JOIN sinh từ khóa ngoại |
| Input / Output | Hai cột: state node nhận và phần state node cập nhật |

## 4. Cấu trúc thư mục

```text
frontend/
  index.html
  package.json, package-lock.json
  vite.config.js         # alias @ → src, proxy /api khi phát triển
  .oxlintrc.json
  Dockerfile             # build bằng Node, phục vụ bằng nginx
  nginx.conf             # file tĩnh + chuyển tiếp /api
  src/
    main.jsx  App.jsx
    config/api.js        # fetchJson: gắn token, xử lý 401, timeout, hủy
    config/demo.js       # tài khoản demo, câu hỏi gợi ý theo vai trò
    context/AuthContext.jsx
    features/
      auth/LoginPage.jsx         # thẻ chọn vai trò + form đăng nhập
      chat/ChatPage.jsx          # danh sách phiên, tin nhắn, gợi ý, ô nhập, trạng thái chờ
      chat/ResultParts.jsx       # thẻ trả lời, thẻ từ chối, khối SQL, bảng kết quả
      chat/Markdown.jsx          # render Markdown cơ bản của câu trả lời, không chèn HTML
      chat/LogPanel.jsx          # panel trace: tổng hợp, đường đi, thác nước
      chat/NodeDialog.jsx        # dialog node: sơ đồ graph, các lần chạy, gửi vào model, bảng được chọn
      chat/TraceParts.jsx        # khối dùng chung: định dạng, tin nhắn, input/output
      chat/api.js
    utils/format.js      # định dạng số, thời gian; tách token SQL
    styles/              # base.css (biến màu), app.css
```

## 5. Giao tiếp với API

| Endpoint | Dùng ở | Ghi chú |
| --- | --- | --- |
| `POST /auth/login` | Đăng nhập | Trả JWT |
| `GET /me` | Thanh đầu | Tên, vai trò, phạm vi dữ liệu |
| `POST /sessions` | Phiên mới | |
| `GET /sessions` | Danh sách phiên | |
| `GET /sessions/{id}/messages` | Mở lại phiên | Chỉ chủ phiên được đọc |
| `POST /chat` | Gửi câu hỏi | Trả `preview` (`columns`, tối đa 20 `rows`), `row_count`, `latency_ms`, `trace` để hiển thị |

Frontend không bao giờ gửi `role` hay `user_id`: backend lấy từ JWT.

## 6. Xác thực và chờ phản hồi

- Token lưu trong `sessionStorage` (mất khi đóng tab); API trả 401 thì xóa token và về trang đăng nhập (bản demo tự đăng nhập lại tài khoản demo khi tải lại trang).
- Model chạy trên CPU có thể mất 20–90 giây mỗi câu: hiện đồng hồ đếm giây, cho phép hủy (`AbortController`), timeout phía trình duyệt 180 giây.
- nginx: `proxy_read_timeout` dài hơn timeout của trình duyệt để không trả 504 khi backend vẫn đang xử lý.
- Không lưu câu trả lời hay dữ liệu học sinh vào `localStorage`.

## 7. Chạy và triển khai

| Môi trường | Cách chạy |
| --- | --- |
| Phát triển | API: `uv run uvicorn app.api.main:app --port 8020`; giao diện: `cd frontend && npm install && npm run dev` rồi mở `http://localhost:5173`. Vite chuyển tiếp `/api` tới `http://127.0.0.1:8020` (đổi bằng `VITE_API_TARGET`) |
| Docker | Build ảnh từ `frontend/Dockerfile`; nginx phục vụ bản build và chuyển tiếp `/api` tới service API trong `docker-compose.yml`. nginx giới hạn tốc độ `/api/chat` và `/api/auth/login` theo IP (lấy từ `CF-Connecting-IP` khi chạy sau Cloudflare Tunnel), trả 429 kèm thông báo JSON mà giao diện hiện như lỗi thường (`system-design.md` mục 8.3) |

## 8. Kiểm thử

- `npm run build` chạy oxlint rồi mới build.
- Danh sách kiểm tra tay theo vai trò (đăng nhập, hỏi, hỏi tiếp, bị từ chối, đổi phiên, hết hạn token) — dùng lại kịch bản video.
