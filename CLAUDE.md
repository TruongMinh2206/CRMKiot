# CLAUDE.md – CRM LB Global (CRM bổ trợ KiotViet)

Bối cảnh đầy đủ, lịch sử quyết định và việc tồn: xem `HANDOFF.md` (file cục bộ, **không commit** – đã loại trong `.git/info/exclude`).

## Đọc trước
1. Repo **công khai**, Render tự deploy nhánh `main` (~5 phút). Bản thật: https://kiotviet-crm.onrender.com
2. **Không commit** dữ liệu khách, tên/thông tin nhân viên, khoá API, token, mật khẩu, ID sheet nội bộ.
3. Ổ đĩa Render Free bị xoá mỗi lần khởi động lại → dữ liệu nhập tay sống nhờ sao lưu Postgres (`app/backup.py`).
   - Thêm **bảng nhập tay mới** → khai báo trong `backup.TABLES`.
   - Thêm **khoá `meta` mới** → khai báo trong `backup.SETTING_KEYS`.
   - Quên = mất dữ liệu sau lần deploy tiếp theo.
4. Người dùng là nhân viên văn phòng: mọi chữ trên giao diện **bằng tiếng Việt**, thao tác ít bước.
5. CRM **chỉ đọc** KiotViet và Base Workflow – không bao giờ ghi ngược.

## Kiến trúc
- Python 3.12, FastAPI, uvicorn, **SQLite** (`data/crm.db`, WAL) + sao lưu Postgres qua `DATABASE_URL`.
- Không ORM. Schema ở hằng `SCHEMA` trong `app/db.py`; thêm cột bằng `ALTER TABLE` ngay dưới `executescript(SCHEMA)`. Ngày giờ là chuỗi ISO giờ Việt Nam (`work.now()`).
- Giao diện là **một file** `app/static/index.html` (CSS + HTML + JS thuần, không build, định tuyến bằng `location.hash`).
  - Mỗi trang một hàm cùng tên khoá trang (`timesheet()`, `hrm()`…); hàm con có tiền tố riêng (`ts…`, `wk…`, `hm…`, `fbk…`, `tsReg…`).
  - Mọi hàm đều toàn cục → **kiểm tra trùng tên trước khi thêm** (`hm…` = Nhân sự, `hr…` = Báo cáo nhân sự ngày).
- Quyền: `app/main_auth.py` (`PAGES`, `PERMS`, `DEFAULT_ROLES`, `API_PAGES`, `can`, `is_admin`, `is_mgr`, `scope`). Mọi API ghi phải kiểm quyền phía máy chủ; không làm yếu kiểm tra quyền.
- Đồng bộ KiotViet (`app/sync.py`): gom dữ liệu vào bộ nhớ rồi mới mở giao dịch ghi – **không giữ khoá ghi SQLite khi đang gọi mạng**.
- API báo cáo có bộ nhớ đệm `_RC` 120 giây – khi kiểm tra sau khi ghi, thêm `?_=timestamp`.
- Sale hiệu lực = `COALESCE(sale_manual, sale_name, '(Chưa gán)')` (`reports.sale_expr`); gộp/ẩn tên qua meta `sale_map`.
- Khoá bí mật (Claude API, bot Zalo, service account Google) nằm ở bảng `meta`, do quản trị dán trên giao diện – không đưa vào code/env mẫu.
- Trợ lý ảo LB: `app/ai.py` (vòng hỏi – đáp, gọi Claude bằng SDK `anthropic`, model do quản trị chọn), `app/ai_view.py` (công cụ `crm_view`:
  gọi GET API của trang bằng phiên người hỏi + sổ tay CRM), `app/ai_brief.py` (cảnh báo chỉ số, bản tin sáng, gửi Zalo), `app/ai_act.py` (thao tác soạn sẵn).
  Thêm trang / báo cáo mới → khai báo trong `ai_view.VIEWS` (trang nội bộ thêm vào `INTERNAL`) và cập nhật `SO_TAY` nếu có cách tính mới.
  Kiểm tra trợ lý bằng Claude giả lập (`tests/test_ai.py`), không gọi API thật.

## Chạy trên máy
```bash
pip install -r requirements.txt
ADMIN_USER=admin ADMIN_PASSWORD=admin DB_PATH=/tmp/crm.db DATABASE_URL= python -m uvicorn app.main:app --port 8077
```
Không có thông tin KiotViet thì đồng bộ báo lỗi, các phần nội bộ vẫn chạy.

## Kiểm tra trước khi push
```bash
pip install -r requirements-dev.txt
python -m pytest -q          # bộ kiểm tra trong tests/ – mỗi bài chạy trên SQLite tạm, không gọi KiotViet / Postgres / Google
```
- `tests/test_frontend.py` chạy `node --check` cho phần `<script>` của `index.html` và bắt tên hàm toàn cục trùng.
- `tests/test_settings.py` bắt khoá `meta` mới chưa khai báo trong `backup.SETTING_KEYS`.
- Sửa logic quyền / công / lịch làm / gộp tên sale thì thêm bài kiểm tra tương ứng.
- Sửa giao diện thì chạy máy và mở trình duyệt xem luồng vừa sửa. Hạn chế tạo dữ liệu thật trên bản thật.
- Code phải chạy được trên Python 3.11 (máy chạy thử) lẫn 3.12 (Render).

## Deploy
`git push origin main` → Render tự deploy (~5 phút), máy chủ khởi động lại ~1 phút rồi đồng bộ KiotViet.
Trang tĩnh có chứa tên hàm mới nghĩa là bản deploy đã lên.
