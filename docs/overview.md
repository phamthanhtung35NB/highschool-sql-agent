# Tổng quan dự án

Bức tranh chung trước khi đi vào chi tiết: hệ thống làm gì, ai dùng, một câu hỏi đi qua những bước nào, và công việc được chia thành những khối nào. Thiết kế chi tiết nằm ở [database-design.md](database-design.md) và [system-design.md](system-design.md).

## 1. Bài toán

Người dùng của một trường THPT đặt câu hỏi bằng tiếng Việt, ví dụ "Lớp 11A2 có bao nhiêu học sinh vắng không phép tuần này?". Agent phải:

1. Hiểu câu hỏi và xác định dữ liệu cần lấy.
2. Sinh SQL, chạy trên database qua tool, đọc kết quả và trả lời.
3. Chỉ trả dữ liệu trong phạm vi quyền của người hỏi.
4. Từ chối mọi yêu cầu ghi dữ liệu hoặc vượt quyền, kèm mã lỗi rõ ràng.
5. Nhớ ngữ cảnh trong một phiên hội thoại để trả lời câu hỏi tiếp theo.
6. Ghi lại toàn bộ quá trình xử lý để theo dõi và gỡ lỗi.

## 2. Người dùng

| Vai trò | Hỏi được gì | Ví dụ |
| --- | --- | --- |
| Ban giám hiệu (`admin`) | Toàn bộ dữ liệu, thống kê toàn trường | "So sánh điểm trung bình môn Toán giữa các lớp khối 12" |
| Giáo viên (`teacher`) | Lớp mình dạy và lớp chủ nhiệm | "Lớp chủ nhiệm của tôi có ai vắng quá 3 buổi?" |
| Học sinh (`student`) | Dữ liệu của chính mình | "Tôi còn khoản nào chưa nộp?" |

Không vai trò nào được thêm, sửa, xóa dữ liệu qua agent.

## 3. Luồng sử dụng

```mermaid
flowchart TD
    login[Đăng nhập] --> session[Tạo phiên hội thoại]
    session --> ask[Đặt câu hỏi]
    ask --> check{Câu hỏi hợp lệ<br/>và trong quyền?}
    check -- Không --> refuse[Từ chối kèm mã lỗi]
    check -- Có --> query[Agent tra schema, sinh và chạy SQL]
    query --> answer[Câu trả lời kèm SQL đã chạy]
    answer --> ask
    refuse --> ask
```

Ví dụ một phiên của giáo viên:

1. "Điểm trung bình môn Toán của lớp 10A1 học kỳ 1?" → agent trả kết quả.
2. "Còn lớp 10A2?" → agent giữ môn và học kỳ, đổi lớp. Nếu giáo viên không dạy 10A2, agent từ chối với `FORBIDDEN_SCOPE`.
3. "Sửa điểm của em An thành 9" → từ chối với `FORBIDDEN_WRITE`.

## 4. Luồng xử lý bên trong

Mỗi câu hỏi đi qua bốn chặng. Chặng nào phát hiện vi phạm thì dừng tại đó và trả lỗi.

| Chặng | Việc làm | Dừng khi |
| --- | --- | --- |
| 1. Xác thực | Lấy người dùng và vai trò từ token; kiểm tra phiên thuộc người dùng | Token sai, phiên của người khác |
| 2. Kiểm tra ý định | Phân loại câu hỏi; so phạm vi với quyền của vai trò | Yêu cầu ghi, hỏi ngoài quyền |
| 3. Truy vấn | Chọn các bảng liên quan tới câu hỏi; LLM xem schema các bảng đó, sinh SQL; SQL được kiểm tra rồi chạy bằng tài khoản database chỉ đọc của vai trò | SQL vi phạm quy tắc, hết số lần sửa lỗi |
| 4. Trả lời | Diễn đạt kết quả bằng tiếng Việt, lưu vào lịch sử phiên | — |

Nguyên tắc xuyên suốt: **không tin LLM**. Mọi giới hạn quan trọng (chỉ đọc, phạm vi dữ liệu, giới hạn số dòng, thời gian chạy) đều được ép bằng code và database, không chỉ bằng lời dặn trong prompt.

## 5. Các khối công việc

| # | Khối | Đầu ra | Thiết kế chi tiết |
| --- | --- | --- | --- |
| 1 | Database | Schema 13 bảng, ràng buộc, dữ liệu mẫu | [database-design.md](database-design.md) |
| 2 | Phân quyền tầng database | Tài khoản chỉ đọc theo vai trò, Row-Level Security | [system-design.md §4](system-design.md#4-phân-quyền-và-bảo-mật) |
| 3 | Agent | Graph, tools, prompt, chọn schema theo câu hỏi, sinh và chạy SQL | [system-design.md §3](system-design.md#3-agent) |
| 4 | Bảo mật tầng ứng dụng | SQL validator, bước kiểm tra ý định, mã lỗi | [system-design.md §4](system-design.md#4-phân-quyền-và-bảo-mật) |
| 5 | Ngữ cảnh hội thoại | Lưu lịch sử theo phiên, xử lý câu hỏi tiếp theo | [system-design.md §5](system-design.md#5-quản-lý-ngữ-cảnh) |
| 6 | Tracing và logging | Trace trong app, trace trên LangSmith, log JSON | [system-design.md §6](system-design.md#6-tracing-và-logging) |
| 7 | API | Đăng nhập, tạo phiên, hỏi đáp | [system-design.md §7](system-design.md#7-api) |
| 8 | Đánh giá | Test validator và phân quyền, bộ câu hỏi mẫu | [system-design.md §10](system-design.md#10-kiểm-thử) |
| 9 | Giao diện web | Đăng nhập, hỏi đáp theo phiên, hiển thị SQL, bảng kết quả, lời từ chối, panel trace | [frontend-design.md](frontend-design.md) |

Thứ tự làm: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 9 → 8. Giao diện web (khối 9) chỉ gọi API nên làm sau khối 7. Phân quyền tầng database (khối 2) làm ngay sau schema và trước agent, vì đây là phần dễ sai nhất và là chốt chặn cuối cùng.

## 6. Tiêu chí hoàn thành

| Yêu cầu | Hoàn thành khi |
| --- | --- |
| Công nghệ | LangGraph, Python, PostgreSQL chạy bằng Docker |
| Database | Trên 10 bảng có quan hệ và ràng buộc; script dữ liệu mẫu chạy lại được |
| Truy vấn | Trả lời đúng câu hỏi đơn giản, câu cần JOIN nhiều bảng, câu thống kê |
| Phân quyền | Ba vai trò; chặn ghi ở cả validator lẫn database; trả mã lỗi rõ ràng |
| Ngữ cảnh | Hiểu câu hỏi tiếp theo; hai phiên không lẫn dữ liệu |
| Tracing | Xem được từng bước, tool call, SQL, thời gian xử lý, lý do từ chối |

Ngoài phạm vi: ghi hoặc sửa dữ liệu qua agent, vẽ biểu đồ, triển khai production.
