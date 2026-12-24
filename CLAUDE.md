# CLAUDE.md – CRM LB Global (CRM bổ trợ KiotViet)

Bối cảnh đầy đủ, lịch sử quyết định và việc tồn: xem `HANDOFF.md` (file cục bộ, **không commit** – đã loại trong `.git/info/exclude`).
Toàn cảnh hệ thống (module, trang, quyền, luồng dữ liệu, cách tính số): `docs/TONG_QUAN.md` — thêm / đổi module thì cập nhật file này.

## Đọc trước
1. Repo **công khai**. Bản thật **hiện chạy tạm trên Railway**: https://crmkiot-production.up.railway.app (gói dùng thử, hết ~12/01/2027).
   Render (https://kiotviet-crm.onrender.com) đã hết hạn, không dùng. Chỉ bản thật ghi sao lưu Postgres: CRM chạy với `CRM_ENV=test`
   hoặc trên Render tự ở chế độ thử chỉ đọc (`config.TEST_MODE`). Chi tiết hạ tầng, việc còn tồn: `HANDOFF.md` §8.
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
  - **Không tự tải lại / vẽ lại cả trang** khi có bản mới hay đồng bộ xong (người dùng phàn nàn bị reload): chỉ hiện nút nhỏ (`liveChip`,
    `verChip`); bản mới nạp ở lần chuyển trang; chỉ trang xem số `LIVE_AUTO` tự áp dụng khi để yên ≥ 10 phút (`liveTick`). Kiểm tra: `tests/test_noreload.py`.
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
- Người dùng nói "đẩy lên" → `git push origin main`, rồi:
  - **Railway** (bản thật): không tự deploy → Railway → service CRMKiot → Settings → **Check for updates** → **Update**.
    Lệnh khởi động và healthcheck `/health` đặt trong Settings của Railway (Railway bỏ qua `railway.json`); build bằng `Dockerfile`.
  - **Máy chủ riêng** (Oracle / VPS, nếu chuyển): `deploy/setup.sh` cài lần đầu, `deploy/update.sh` cập nhật.
- **Chế độ thử** (`config.TEST_MODE`, `detect_test_mode`): bật khi `CRM_ENV=test`, hoặc khi chạy trên Render mà không đặt `CRM_ENV=prod`
  (không đoán theo nhánh: bản thật nhận nhầm là bản thử thì ngừng ghi sao lưu). Lúc khởi động nạp dữ liệu thật từ bản sao lưu (chỉ đọc); **không** ghi sao lưu Postgres (`backup.can_write`),
  không gửi / đổi webhook bot Zalo (`camnghi._zalo`), không ghi Google Sheet (`gsheet._client`), không gửi thông báo đẩy (`push.send`),
  ảnh tải lên chỉ lưu ổ đĩa, không tự đồng bộ KiotViet / gửi bản tin sáng / bản tin việc cần làm 8h; trang có dải "BẢN THỬ". Dùng khi chạy thử trên máy với dữ liệu thật
  (`CRM_ENV=test` + `DATABASE_URL`). **Thêm chỗ gửi dữ liệu ra ngoài mới → chặn khi TEST_MODE.**
- Máy chủ khởi động lại ~1 phút: nạp bản chụp từ Postgres rồi đồng bộ bù KiotViet. `/health` trả `last_sync`, `syncing`.
- Trang tĩnh có chứa tên hàm mới nghĩa là bản deploy đã lên.
- Băng thông: mọi dữ liệu gửi sang Postgres (nằm ngoài nhà cung cấp) đều tính phí / hạn mức — giữ sao lưu chỉ gửi bảng thay đổi, bản chụp toàn bộ ≤ 1 lần/ngày.
- Đổi địa chỉ CRM → mọi người phải kéo lại nút dấu trang (chấm công, Facebook), sửa Apps Script HCNS, bật lại webhook bot Zalo.
