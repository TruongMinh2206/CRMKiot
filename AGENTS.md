# AGENTS.md – quy tắc mặc định khi kiểm thử

Áp dụng cho mọi trợ lý AI làm việc trong repo này. Kiến trúc, quyền, cách deploy: đọc `CLAUDE.md`.

## Chỉ một bản localhost
- Mọi lần chạy thử dùng đúng **một** bản: http://127.0.0.1:8078. Không mở thêm bản ở cổng khác, không tách nhiều bản.
- Cần bản code mới: dừng đúng bản thử do mình bật rồi bật lại trên cổng 8078, giữ nguyên dữ liệu demo.
- Cổng đang bị chương trình khác dùng: báo người dùng, không tự tắt chương trình đó.
- Bản thử chạy `CRM_ENV=test`, DB và kho tệp riêng nằm ngoài repo, dữ liệu giả.

## Dọn ổ cứng sau mỗi lần kiểm thử
Kiểm thử xong là dọn ngay, trước khi báo kết quả:
- Bản chép mã nguồn và thư mục tạm của pytest (`--basetemp`, `pytest-of-*`), kể cả khi có bài trượt (đọc lỗi xong thì xoá).
- `__pycache__`, `.pytest_cache`, hồ sơ trình duyệt tạm, ảnh chụp nháp.
- Chạy với `PYTHONDONTWRITEBYTECODE=1` và `-p no:cacheprovider` để khỏi sinh cache trong repo.

Chỉ xoá thứ do chính lần kiểm thử tạo ra. Giữ lại DB demo của bản 8078, `.venv`, `data/` và mọi tệp của người dùng.
Khi báo kết quả, ghi rõ đã dọn gì và ổ còn trống bao nhiêu.
