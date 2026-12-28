# CLAUDE.md – CRM LB Global (CRM bổ trợ KiotViet)

Bối cảnh đầy đủ, lịch sử quyết định và việc tồn: xem `HANDOFF.md` (file cục bộ, **không commit** – đã loại trong `.git/info/exclude`).
Toàn cảnh hệ thống (module, trang, quyền, luồng dữ liệu, cách tính số): `docs/TONG_QUAN.md` — thêm / đổi module thì cập nhật file này.

Quy tắc kiểm thử (một bản localhost, dọn ổ cứng sau khi thử):
@AGENTS.md

## Đọc trước
1. Repo **công khai**. Bản thật chạy trên **VPS riêng: https://crm.lbglobal.vn** (từ 25/12/2026, Docker + Caddy).
   Railway (crmkiot-production.up.railway.app) đã tắt sau khi chuyển; Render đã hết hạn — không dùng cả hai.
   Chi tiết hạ tầng, việc còn tồn: `HANDOFF.md` §8.
2. **Không commit** dữ liệu khách, tên/thông tin nhân viên, khoá API, token, mật khẩu, ID sheet nội bộ.
3. Trên VPS dữ liệu nằm cố định ở `/opt/lbglobal/data` (SQLite + `files/`), sao lưu bằng `lb-backup.sh` (xem Deploy).
   Bản VPS **không** dùng sao lưu Postgres (`DATABASE_URL` để rỗng có chủ ý). Cơ chế Postgres (`app/backup.py`) vẫn giữ cho máy chủ ổ tạm, nên vẫn:
   - Thêm **bảng nhập tay mới** → khai báo trong `backup.TABLES`.
   - Thêm **khoá `meta` mới** → khai báo trong `backup.SETTING_KEYS` (`tests/test_settings.py` bắt lỗi quên).
4. Người dùng là nhân viên văn phòng: mọi chữ trên giao diện **bằng tiếng Việt**, thao tác ít bước.
5. CRM **chỉ đọc** KiotViet và Base Workflow – không bao giờ ghi ngược.

## Kiến trúc
- Python 3.12, FastAPI, uvicorn, **SQLite** (`data/crm.db`, WAL); sao lưu Postgres qua `DATABASE_URL` chỉ dùng khi chạy trên ổ tạm.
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
- Code phải chạy được trên Python 3.11 (máy chạy thử) lẫn 3.12 (ảnh Docker trên VPS).

## Deploy
- Người dùng nói "đẩy lên" → `git push origin main`, rồi cập nhật VPS qua SSH (quyền SSH do người phụ trách cấp; không lưu khoá, IP, mật khẩu trong repo):
  ```bash
  cd /opt/lbglobal/v4/src && git fetch -q origin main && git checkout -q --detach <sha> && docker build -q -t lb-crm:<sha> .
  cd /opt/lbglobal/crm && CRM_IMAGE=lb-crm:<sha> CRM_ENV_FILE=/opt/lbglobal/crm.env CRM_DATA=/opt/lbglobal/data docker compose -p lbglobal up -d
  ```
  - `compose.yaml` lấy từ `deploy/vps/` (nhánh `infra/vps-deployment`): chạy UID 10001, read-only, cổng `127.0.0.1:8000`, ép `DATABASE_URL` rỗng.
    Caddy (`/etc/caddy/Caddyfile`) chuyển tiếp https://crm.lbglobal.vn vào cổng đó; trang chờ cũ lưu ở `/opt/lbglobal/backups/Caddyfile.trang-cho`.
  - Bộ tự cập nhật `lb-v3.timer` (`/opt/lbglobal/v3`) đang **tắt** — chỉ bật khi người dùng đồng ý. Khởi động lại chỉ vài giây, dữ liệu giữ nguyên.
  - Biến môi trường ở `/opt/lbglobal/crm.env` (chỉ root đọc, người dùng tự dán). `SECRET_KEY` **không được đổi**: mật khẩu băm bằng `sha256(SECRET_KEY + mật khẩu)`.
  - Mở `crm.db` bằng root (sqlite3, python) sẽ sinh `-wal`/`-shm` thuộc root → CRM báo "readonly database". Đọc DB bằng `docker exec`, hoặc `chown -R 10001:10001 /opt/lbglobal/data` sau đó.
- **Sao lưu VPS**: cron `/etc/cron.d/lb-crm-backup` gọi `/usr/local/sbin/lb-verify-backup` (kiểm ổ trống, chạy `lb-backup.sh` — SQLite Online Backup bằng
  UID 10001 — rồi xác minh SHA-256 + khôi phục thử): 05:30, 11:30, 17:30 chỉ DB, 23:30 DB + tệp đính kèm, vào `/opt/lbglobal/backups` (giữ 14 ngày,
  `SHA256SUMS`), nhật ký `/opt/lbglobal/logs/backup.log`. Video Đào tạo: liên kết cứng ở `backups/training` (không tốn thêm ổ, tài liệu đã xoá giữ 30 ngày).
  Theo dõi: `lb-monitor.timer` (mỗi phút: CPU / RAM / ổ, HTTPS, hạn sao lưu), `lb-maintain.timer` (hằng tuần dọn cache build). Chưa có bản ngoài VPS.
- **Chế độ thử** (`config.TEST_MODE`, `detect_test_mode`): bật khi `CRM_ENV=test`, hoặc khi chạy trên Render mà không đặt `CRM_ENV=prod`
  (không đoán theo nhánh). **Không** ghi sao lưu Postgres (`backup.can_write`), không gửi / đổi webhook bot Zalo (`camnghi._zalo`), không ghi Google Sheet (`gsheet._client`),
  không gửi thông báo đẩy (`push.send`), ảnh tải lên chỉ lưu ổ đĩa, không tự đồng bộ KiotViet / gửi bản tin sáng / bản tin việc cần làm 8h; trang có dải "BẢN THỬ".
  **Thêm chỗ gửi dữ liệu ra ngoài mới → chặn khi TEST_MODE.**
- Thử trên máy với dữ liệu thật: chép một bản `crm-*.db.gz` từ `/opt/lbglobal/backups` về, giải nén, chạy `CRM_ENV=test DB_PATH=<file> DATABASE_URL=`.
  Postgres cũ dừng ở 25/12/2026 (lúc chuyển) — **không** dùng làm nguồn dữ liệu thật nữa, và không để bản nào ghi vào đó.
- `/health` trả `last_sync`, `syncing`. Trang tĩnh có chứa tên hàm mới nghĩa là bản deploy đã lên (`curl https://crm.lbglobal.vn/ | grep <tên hàm>`).
- Đổi địa chỉ CRM → mọi người phải kéo lại nút dấu trang (chấm công, Facebook), sửa Apps Script HCNS, bật lại webhook bot Zalo, thêm lại biểu tượng CRM trên iPhone (thông báo đẩy).

## Agent skills

### Issue tracker
Đặc tả và đầu việc là file markdown cục bộ trong `.scratch/` (không commit – repo công khai). See `docs/agents/issue-tracker.md`.

### Triage labels
Dùng 5 nhãn mặc định, ghi ở dòng `Status:` của mỗi file việc. See `docs/agents/triage-labels.md`.

### Domain docs
Single-context: `GLOSSARY.md` + `docs/adr/` ở gốc repo. See `docs/agents/domain.md`.
