# Frontend

Giao diện web hỏi đáp với agent: React + Vite. Thiết kế: [docs/frontend-design.md](../docs/frontend-design.md).

## Chạy khi phát triển

```bash
# 1. API (từ thư mục gốc dự án)
uv run uvicorn app.api.main:app --port 8020

# 2. Giao diện
cd frontend
npm install
npm run dev        # http://localhost:5173
```

Vite chuyển tiếp `/api/*` tới `http://127.0.0.1:8020`; đổi bằng biến `VITE_API_TARGET`.
Bản demo tự đăng nhập tài khoản `admin` khi chưa có token; đổi tài khoản bằng ô **Vai trò** trên thanh đầu (màn `/dang-nhap` vẫn dùng được, có sẵn các tài khoản demo). Panel **Trace** bên phải vẽ các bước của từng lượt hỏi; bấm một node để mở sơ đồ graph và input/output.

## Build

```bash
npm run build      # oxlint rồi vite build, kết quả ở dist/
```
