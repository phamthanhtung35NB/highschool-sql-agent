# Hướng phát triển

Những hướng đã cân nhắc trong lúc thiết kế nhưng chưa làm vì giới hạn thời gian của bài test. Với mỗi hướng: vấn đề, cách làm dự kiến, vì sao chưa làm, và hệ thống hiện tại đã chừa sẵn gì để làm tiếp. Thiết kế hiện tại xem ở [system-design.md](system-design.md).

## 1. Database lớn hơn nữa (hàng nghìn bảng, nhiều schema)

Hiện tại `select_schema` chọn bảng bằng so khớp từ trên `COMMENT` và giá trị bảng tra cứu, đo đủ bảng 16/16 câu khi trộn tới 512 bảng (`system-design.md` mục 3.5). Khi lớn hơn nữa:

| Vấn đề | Cách làm dự kiến | Đã có sẵn |
| --- | --- | --- |
| Câu hỏi diễn đạt khác hẳn comment ("bạn nào học dốt nhất" so với "điểm trung bình") | **Tìm kiếm lai**: điểm so khớp từ (BM25) cộng điểm embedding (`bge-m3` chạy local qua Ollama), lưu vector trong `pgvector`; reranker cho vài chục bảng ứng viên | Phần chấm điểm tách riêng trong `SchemaIndex.cover()`, phần nối bảng giữ nguyên |
| Hàng nghìn bảng thuộc nhiều mảng (học vụ, tài chính, nhân sự, thư viện...) | **Chọn hai tầng**: chọn mảng/schema trước (theo mô tả mảng), rồi chọn bảng trong mảng; mỗi mảng một chỉ mục nhỏ | Chỉ mục đã lưu đệm theo role; thêm một tầng theo schema PostgreSQL |
| Bảng rộng hàng trăm cột | **Lọc cột**: chỉ đưa vào prompt các cột khớp câu hỏi cùng khóa chính, khóa ngoại; model gọi `get_table_schema` khi cần thêm | Tool `get_table_schema` đã có |
| Ứng viên mơ hồ (hai bảng cùng điểm) | Bước **LLM chọn bảng** trên danh sách ngắn (schema linking), chỉ chạy khi điểm sát nhau, để không tốn lượt LLM cho câu dễ | Trace đã ghi bảng nào khớp cụm từ nào; thêm điểm số để đặt ngưỡng |
| Tên riêng trong câu hỏi thuộc bảng lớn ("bạn Lan", "thầy An") | **Chỉ mục giá trị** cho cột tên của bảng lớn bằng `pg_trgm` (tìm gần đúng), thay vì chỉ bảng ≤ 200 dòng như hiện tại | `_lookup_values` đọc giá trị bằng login của role, RLS vẫn áp dụng |
| Đường nối giữa các bảng ở xa nhau | Tăng giới hạn số bước nối (`max_hops`), ưu tiên đường đi qua bảng nối đã được dùng trong các truy vấn đúng trước đó | Cây khung nhỏ nhất đã có trong `connect()` |

Chưa làm vì: với 13 bảng của bài, cách hiện tại đã đủ bảng 16/16 câu; embedding và hai tầng chỉ có giá trị đo được khi có database thật lớn và bộ câu hỏi lớn tương ứng.

## 2. Độ chính xác của SQL

| Hướng | Cách làm dự kiến |
| --- | --- |
| **Ví dụ động** | Lưu các cặp câu hỏi và SQL đã kiểm chứng; mỗi câu hỏi lấy 3–5 cặp gần nhất (theo embedding) làm ví dụ trong prompt, thay cho 5 ví dụ cố định |
| **Lớp ngữ nghĩa** | Định nghĩa sẵn các chỉ số nghiệp vụ (điểm trung bình theo Thông tư 22, công nợ, tỉ lệ chuyên cần) thành view hoặc đoạn SQL có tên; model ghép chỉ số thay vì tự viết công thức. Quyền vẫn do RLS trên bảng gốc quyết định |
| **Tự kiểm tra** | Sau khi chạy: kết quả rỗng hoặc bất thường thì cho model xem lại SQL; hoặc sinh 2–3 câu SQL rồi chọn theo kết quả trùng nhau (self-consistency) khi dùng model mạnh |
| **Hỏi lại khi mơ hồ** | Node `clarify` hỏi lại khi câu hỏi thiếu thông tin quan trọng (ví dụ "lớp nào?"), thay vì luôn dùng mặc định "năm nay, học kỳ này" |
| **Định tuyến model** | Câu đơn giản dùng model nhỏ tự host, câu nhiều bảng hoặc đã sửa SQL nhiều lần chuyển sang model lớn; profile đã tách sẵn trong `config/config.yaml` |
| **Đánh giá tốt hơn** | Bộ câu lớn hơn (câu mơ hồ, ngoài phạm vi, nhiều lượt), chấm theo giá trị chính thay vì so khớp từng dòng (bộ chấm hiện quá chặt: 3 câu đúng bị tính sai), chạy tự động trong CI |

## 3. Bảo mật

| Hướng | Cách làm dự kiến |
| --- | --- |
| **Ký biến phiên** | Danh tính cho RLS (`app.user_id`) kèm chữ ký HMAC, policy kiểm tra chữ ký; RLS đứng vững kể cả khi validator có lỗi để lọt `set_config` |
| **Guard có LLM** | Thêm bước phân loại phạm vi bằng LLM cho câu diễn đạt lạ mà luật bỏ sót, chỉ chạy khi luật không chắc; luật cố định vẫn chạy trước |
| **Che cột nhạy cảm** | Che một phần ngày sinh, địa chỉ theo role (column masking) thay vì chỉ ẩn hẳn cột |
| **Prompt injection qua dữ liệu** | Dữ liệu trong bảng (tên, ghi chú) có thể chứa câu lệnh nhắm vào model; đánh dấu kết quả tool là dữ liệu, cắt hoặc lọc chuỗi bất thường trước khi đưa vào prompt |
| **Giới hạn và kiểm toán** | Giới hạn số câu hỏi theo người dùng; bảng ghi các lần bị từ chối để phát hiện dò quyền; `EXPLAIN` trước khi chạy để chặn truy vấn quá đắt, ngoài `statement_timeout` |

## 4. Ngữ cảnh hội thoại

| Hướng | Cách làm dự kiến |
| --- | --- |
| **Tóm tắt lượt cũ** | Phiên dài: tóm tắt các lượt ngoài cửa sổ 10 lượt thay vì bỏ hẳn, giữ lại bộ lọc quan trọng (lớp, môn, học kỳ đang nói tới) |
| **Ngữ cảnh có cấu trúc** | Lưu các thực thể đang được nhắc (lớp 10A1, môn Toán, học kỳ 1) thành trường riêng trong state, để câu hỏi tiếp dựa vào đó thay vì chỉ dựa vào SQL trước |

## 5. Vận hành và sản phẩm

| Hướng | Cách làm dự kiến |
| --- | --- |
| **Trả lời dạng luồng** | Endpoint SSE gửi từng bước (đang chọn bảng, đang chạy SQL, câu trả lời) ngay khi có, trace trong app đã có đủ dữ liệu cho việc này |
| **Nhiều trường** | Thêm `school_id` vào các bảng và vào policy RLS, hoặc mỗi trường một schema; danh tính trường lấy từ JWT như role |
| **Triển khai thật** | API sau reverse proxy HTTPS, đóng cổng 8020 (`API_BIND=127.0.0.1`), bí mật trong secret manager, bỏ tự đăng nhập demo ở giao diện |
| **Theo dõi** | Dashboard từ log JSON: thời gian theo phần (LLM, database), tỉ lệ từ chối, tỉ lệ SQL lỗi theo model |
| **Ghi dữ liệu có duyệt** | Ngoài phạm vi bài; nếu cần, dùng `interrupt` của LangGraph để người có quyền duyệt từng thay đổi trước khi chạy bằng một login riêng có quyền ghi |
