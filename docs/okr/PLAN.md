# Module OKR — kế hoạch & checklist

Nguồn đặc tả: `LB-OKR-Master-Prompt.md` + `LB-OKR.html` (bản demo tham chiếu). File này để tiếp tục khi hết ngữ cảnh.

## Điểm tích hợp trong repo

| Việc | Ở đâu |
|---|---|
| Stack | FastAPI + SQLite (WAL) + sao lưu Postgres (`app/backup.py`), giao diện một file `app/static/index.html` |
| Đăng nhập / quyền | `app/main_auth.py` (`current_user`, `can`, `is_admin`, `PERMS`: `task_all` = BGĐ, `work_manage` = trưởng phòng / leader) |
| Nhân sự / phòng ban | `crm_users.dept`, `work.people()`, `work.depts()` (HCNS, MKT, KT, KHO, TM, SALE) ; HCNS = `timesheet.mgr()` |
| Lịch / múi giờ | `work.now()` (giờ VN), `work._iso` |
| Thông báo trong app | `live.emit(area, text=…, notify=[username…])` |
| Tác vụ nền | `sync.start_scheduler()` → vòng `fast` (≤ 10 phút) gọi `okr.remind()` |
| Sao lưu bảng mới | `backup.TABLES` |
| Trợ lý ảo | `ai_view.VIEWS["okr"]` (nội bộ) |
| Kiểm thử | `tests/` (pytest, SQLite tạm, `conftest.add_user/login`) |

## Mô hình dữ liệu (`app/db.py`)

`okr_cycles` (năm / quý, cha, trạng thái, cài đặt nhắc), `okr_objectives` (cấp công ty / phòng / cá nhân, trạng thái duyệt, chia sẻ, trọng số, phiên bản),
`okr_krs` (loại số / mốc / nhị phân, B → T, nguồn, từ điển đo lường, trọng số, phiên bản), `okr_alignments` (đóng góp phụ),
`okr_checkins` (nối tiếp, điều chỉnh có lý do, chống gửi trùng), `okr_milestones`, `okr_approvals`, `okr_revisions`, `okr_comments`,
`okr_evidence`, `okr_support`, `okr_reminders`, `okr_snapshots`, `okr_audit`, `okr_delegations`.

## Checklist

- [x] Đọc đặc tả, phân tích repo
- [x] Mô hình dữ liệu + quyền phía máy chủ (xem, sửa, duyệt, không tự duyệt, ủy quyền, ẩn số nhạy cảm, không lộ qua số đếm)
- [x] Vòng đời: Nháp → Chờ duyệt → Đang thực hiện → Chờ tổng kết → Đã khóa; trả về có lý do; phiên bản đề xuất khi đổi đích / trọng số / owner / nguồn
- [x] Tính điểm một nguồn phía máy chủ (tăng / giảm, mốc, nhị phân, trọng số, độ phủ, kế hoạch tuyến tính, sức khỏe)
- [x] Check-in nối tiếp: lý do khi giảm bất lợi / rủi ro, yêu cầu hỗ trợ, điều chỉnh, chống trùng, phiên bản
- [x] Liên kết cha chính + đóng góp phụ, cấm chu trình
- [x] Thư viện mẫu Q1/2027 (xem trước, nhân bản thành nháp, chọn owner)
- [ ] Giao diện: tab Của tôi / Phòng ban / Công ty / Tất cả / Sơ đồ / Lịch sử / Báo cáo, thẻ lọc, bảng cây, ngăn chi tiết 480px, tạo theo bước, check-in nhanh, lọc trên URL, mobile
- [x] API báo cáo tuần, tổng kết cuối quý, xuất CSV (UTF-8, chống công thức) — còn giao diện
- [x] Nhắc check-in thứ Sáu 16h / hạn thứ Bảy 10h (trong app, mỗi mốc một lần)
- [x] Khóa kỳ (snapshot bất biến), mở lại có quyền + lý do + audit, chuyển kỳ tạo nháp liên kết
- [ ] Kiểm thử: công thức, quyền, vòng đời, trùng, đồng thời, khóa, export; xem desktop / mobile
- [ ] Seed demo chỉ cho môi trường dev (`scripts/okr_seed_demo.py`, tên giả)
