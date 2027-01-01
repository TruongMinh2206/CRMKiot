# Tổng quan dự án CRM LB Global (CRM bổ trợ KiotViet)

Tài liệu này giúp người mới (hoặc Claude chat) nắm toàn cảnh dự án trước khi đọc code. Quy tắc làm việc bắt buộc nằm ở
`CLAUDE.md`; tài liệu này mô tả **hệ thống đang chạy như thế nào**. Mọi tên người / khách / số liệu trong ví dụ đều là giả.

---

## 1. CRM này làm gì, cho ai

- Công ty bán buôn mỹ phẩm (hàng độc quyền nhập khẩu) quản lý bán hàng trên **KiotViet**. CRM là công cụ **bổ trợ**: đọc dữ
  liệu KiotViet (khách, hàng, hoá đơn, trả hàng, đặt hàng, sổ quỹ, tồn kho) rồi làm các báo cáo, quy trình và công việc nội bộ
  mà KiotViet không có, thay cho rất nhiều file Google Sheet nhập tay trước đây.
- **Chỉ đọc** KiotViet và Base Workflow (base.vn) — không bao giờ ghi ngược.
- Người dùng là **nhân viên văn phòng** (sale, trưởng nhóm sale, kế toán, kho, thu mua, marketing, HCNS, ban giám đốc):
  mọi chữ trên giao diện bằng **tiếng Việt**, thao tác ít bước.
- Repo **công khai** → không bao giờ đưa dữ liệu khách, tên nhân viên, khoá API, token, mật khẩu, ID sheet nội bộ vào code.

## 2. Công nghệ & hạ tầng

| Thành phần | Chi tiết |
|---|---|
| Máy chủ | Python 3.12 (chạy được cả 3.11), **FastAPI** + uvicorn, không ORM |
| CSDL làm việc | **SQLite** (`data/crm.db`, chế độ WAL). Schema ở hằng `SCHEMA` trong `app/db.py`; thêm cột bằng `ALTER TABLE` ngay dưới `executescript(SCHEMA)` |
| Sao lưu | **Postgres** (biến `DATABASE_URL`) giữ bản sao các bảng nhập tay + khoá cài đặt, và một bản chụp toàn bộ DB ≤ 1 lần/ngày (`app/backup.py`) |
| Giao diện | **Một file** `app/static/index.html` (CSS + HTML + JS thuần, không build), định tuyến bằng `location.hash` |
| Triển khai | Bản thật trên **Railway** (nhánh `main`, build bằng `Dockerfile`, healthcheck `/health`); Render đã hết hạn; chế độ thử `config.TEST_MODE` (`CRM_ENV=test` hoặc chạy trên Render): chỉ đọc bản sao lưu, không gửi Zalo / Google Sheet, dải "BẢN THỬ"; có sẵn script cho máy chủ riêng ở `deploy/` |
| Dịch vụ ngoài | KiotViet Public API, Base Workflow API, Google Sheets API (service account), bot Zalo, Claude API (trợ lý ảo) |

Ngày giờ lưu dạng chuỗi ISO **giờ Việt Nam**, không lưu UTC. Máy chủ bản thật (VPS, Docker) **chạy giờ UTC** (không đặt múi giờ cho máy /
container), nên giờ / ngày nghiệp vụ luôn lấy qua `work.now()` (đến phút), `work.now_s()` (đến giây — `last_sync`, nhật ký đồng bộ, đăng
nhập…) và `work.today()` (ngày VN — 0h–7h sáng giờ VN, ngày của máy UTC vẫn là hôm qua); cả ba suy ra từ một điểm đồng hồ `work._utc()`
(vài module có hàm riêng `datetime.now(VN)` có múi giờ — cũng đúng).
Không dùng giờ máy trần (`datetime.now` / `date.today` không múi giờ, `fromtimestamp` không múi giờ) và không dùng `'now'` / `'localtime'`
của SQLite (luôn UTC / giờ máy) cho ngày nghiệp vụ — truyền ngày giờ VN làm tham số. Chuỗi không múi giờ đọc ra coi là giờ VN, không quy
đổi theo múi giờ máy. `tests/test_gio_vn.py` dò mã (chỗ cố ý dùng giờ máy ghi trong `GIU` kèm lý do) và giả lập máy chủ UTC lúc 18:30 UTC
(= 01:30 sáng hôm sau giờ VN).

## 3. Cấu trúc thư mục

```
app/
  main.py          khởi động app, đăng nhập, báo cáo chính (/api/report/*), xuất Excel, bộ nhớ đệm báo cáo _RC
  main_auth.py     phân quyền: trang, quyền thao tác, vai trò mặc định, phạm vi sale, map API → trang
  db.py            SCHEMA SQLite + nâng cấp cột
  config.py        biến môi trường (.env)
  kiot.py          client KiotViet Public API
  sync.py          đồng bộ KiotViet → SQLite + các vòng chạy nền
  backup.py        sao lưu / khôi phục Postgres
  reports.py       hàm tính báo cáo (doanh số, khách, hàng, công nợ, hàng độc quyền…)
  <module>.py      mỗi tính năng một file, mỗi file một APIRouter (xem mục 7)
  static/index.html  toàn bộ giao diện
tests/             pytest — mỗi bài chạy trên SQLite tạm, không gọi KiotViet / Postgres / Google / Claude thật
docs/              tài liệu (docs/okr/PLAN.md: đặc tả OKR)
deploy/            setup.sh / update.sh / Caddyfile / crm.service cho máy chủ riêng
Dockerfile, requirements*.txt
```

## 4. Luồng dữ liệu

```
KiotViet API ──(sync.py, chu kỳ chọn ở Cài đặt + đồng bộ nhanh)──► SQLite (customers, products, invoices, invoice_details,
                                                          returns, orders, cashbook, cashflow, product_stock, product_batches…)
Base Workflow ──(base.py / wf_base.py, chỉ đọc)──────────► base_jobs → phiếu ở trang Quy trình
Người dùng ──(giao diện)──► API FastAPI ──► SQLite (bảng nhập tay) ──(backup.py)──► Postgres
Google Sheet ◄──(gsheet.py: xuất bảng doanh số, thưởng chiến dịch, công nợ)   ──► (đọc: giao việc phòng, luật hàng tặng, mục cài đặt)
Bot Zalo ──(webhook camnghi.py)──► cảm nghĩ video;  CRM ──► Zalo (bản tin sáng ai_brief.py)
Máy Zalo (ZL-CRM ẩn trên VPS, nick công ty) ──(zalo.py kéo 5 phút / lần, khoá đọc, chỉ metadata)──► zl_* → to-do ⚡, KPI Trả lời KH
CRM ──(zalo.py, khoá gửi; bản thử chặn)──► máy Zalo: đăng bài đã duyệt vào nhóm Zalo, quét QR nick; nội dung tin chỉ đọc lúc người xem mở
Claude API ◄── ai.py (trợ lý hỏi đáp số liệu, chỉ đọc; thao tác phải người dùng xác nhận)
```

**Zalo sale** (`zalo.py`): máy Zalo (ZL-CRM v3.3, zca-js) chạy ẩn trên cùng VPS (mạng Docker chung, mặc định
`http://zl-engine:3000`, không có tên miền, không ai đăng nhập); CRM **kéo** số qua `GET /api/public/lb/…` (`/accounts`, `/status-log`,
`/messages`, `/friends`), gom vào bộ nhớ rồi mới ghi. Tin đọc theo **lúc máy Zalo lưu** (`capturedAfter` = mốc lưu lần trước − 2 phút,
giờ gửi tới 7 ngày trước; meta `zl_cursor`): tin lưu muộn (nạp bù sau khi nick kết nối lại) có ngay ở lượt sau, ngày của nó được tính lại
(ngày đã chốt giữ sale lúc đó); `groupSelfOnly=1` (nhóm chỉ tin của nick) — trừ khi có **nhóm khách** đang theo dõi: đọc cả tin thành viên nhưng
chỉ lưu tin của nhóm khách (`senderUid` vào `zl_msgs.sender_uid`), nhóm vừa gắn thẻ nhóm khách thì đọc lại tin của nhóm từ đầu khoảng chưa chốt
(`zl_accounts.grp_track`). Thẻ phân loại Zalo của nick (`GET /labels`, chỉ đọc) lưu ở `zl_labels`, đọc lại 15 phút / lần (xem mục 8). 06:30 chốt ngày hôm qua (đọc lại đủ tin của ngày đó). Nick không
còn trên máy Zalo → `zl_accounts.gone` (số các ngày trước đó vẫn của sale; không chọn để đăng nhóm). Nick đã ghép mất kết nối quá
`offline_max` phút làm việc trong ngày → báo sale + trưởng nhóm (một lần / nick / ngày). CRM **không lưu nội dung tin** — chỉ giờ nhắn, ai gửi, loại tin, tên khách; người được xem mở hội thoại thì CRM lấy nội dung
từ máy Zalo (`/conversations/:id/messages`) và trả thẳng cho trình duyệt. Hai khoá ở meta (`zl_read_key` chỉ GET, `zl_send_key` cho
POST), quản trị dán, không bao giờ trả ra giao diện.

**Đồng bộ KiotViet** (`sync.py`): gom dữ liệu vào bộ nhớ rồi mới mở giao dịch ghi — **không giữ khoá ghi SQLite khi đang gọi
mạng**. Đồng bộ tăng dần theo `lastModifiedFrom` (KiotViet đọc chuỗi không múi giờ là giờ VN): mốc = `last_sync` (giờ VN lúc bắt đầu lượt
trước) − 60 phút (`LOOKBACK_MIN`), đồng bộ nhanh cho Quy trình = max(`wf_fast_from`, `last_sync`) − 30 phút (`FAST_LOOKBACK_MIN`). Các
bản trước ghi `last_sync` bằng giờ máy (UTC): giá trị cũ cứ đọc như giờ VN → lượt đầu sau khi lên bản tải thừa thêm 7 giờ một lần, không sót;
**không** cộng 7 giờ vào giá trị cũ. Ngày tải lại đủ khách (`cust_full_day`) và khoảng ngày sổ quỹ theo ngày VN. Lịch sử mặc định 730 ngày
(`SYNC_HISTORY_DAYS`). Sale phụ trách khách được
suy ra từ KiotViet (`sale_name`) và có thể gán tay trên CRM (`sale_manual`, ưu tiên hơn).

## 5. Lưu trữ, sao lưu, khởi động

- Ổ đĩa máy chủ có thể bị xoá mỗi lần khởi động lại → dữ liệu nhập tay sống nhờ Postgres:
  - `backup.TABLES`: danh sách **bảng nhập tay** được sao lưu (tài khoản, vai trò, việc, lead, sự kiện, bảng công, OKR,
    to-do, banner, KPI…). **Thêm bảng nhập tay mới → phải khai báo ở đây.**
  - `backup.SETTING_KEYS`: các khoá trong bảng `meta` được sao lưu. **Thêm khoá meta mới → phải khai báo ở đây**
    (`tests/test_settings.py` bắt lỗi quên khai báo).
  - Chỉ gửi bảng thay đổi; bản chụp toàn bộ DB ≤ 1 lần/ngày (băng thông ra ngoài nhà cung cấp tính phí).
- Thứ tự khởi động (`main.startup`): khôi phục DB từ bản chụp nếu ổ trống → `db.init()` → khôi phục bảng nhập tay →
  `seed_roles()` (vai trò + các bước nâng cấp "một lần" đánh dấu bằng khoá meta `*_v1`) → seed các module → bật vòng nền.
- Vòng nền (`sync.start_scheduler`):
  - vòng chính: đồng bộ KiotViet theo chu kỳ quản trị chọn ở Cài đặt (5 / 10 / 15 / 30 / 60 phút, meta `sync_minutes`; chưa chọn thì
    `SYNC_INTERVAL_MIN` = 30). Chu kỳ < 30 phút: lượt ngắn chỉ lấy khách / hoá đơn / đơn / trả hàng thay đổi; phần nặng (toàn bộ hàng hoá +
    tồn kho, sổ quỹ 40 ngày, Base, gán lại sale gán tay từ bản sao Postgres) vẫn tối đa 30 phút / lần (`HEAVY_EVERY_MIN`). Sinh việc định kỳ,
    lấy việc từ sheet giao việc giữ nhịp `SYNC_INTERVAL_MIN`; cùng nhịp đó tự đọc lại luật hàng tặng (`gift_rules.autosync`: lần đọc trước
    cũ hơn `auto_min` phút, mặc định 60, chỉ 7h–21h, luồng nền);
  - nhắc công nợ tự động (`debt_remind.run`): lúc vòng nền bắt đầu và sau mỗi lượt đồng bộ KiotViet thành công (sau khi gán sale, trước khi
    báo "kiot"); bản thử không tự chạy (vòng nền không bật, lượt đồng bộ bấm tay cũng bỏ qua);
  - chấm công nợ (`debt_score.tick`): ngay sau nhắc công nợ, sau mỗi lượt đồng bộ KiotViet thành công — tạo bản NHÁP cho đợt chính thức đã
    hết ân hạn mà chưa có (đợt lỡ thì làm bù, chuông cho người có quyền quản lý dữ liệu) và tính lại mọi đợt nháp chính thức (số không đổi
    thì không ghi, không báo); rồi `debt_score.preview_notice`: từ ngày báo trước (⚙: Lần 1 từ ngày 10, Lần 2 từ ngày 25) tới hết ngày mốc,
    đợt chính thức sắp chấm được lập danh sách xem trước và báo chuông người có quyền quản lý dữ liệu MỘT lần mỗi đợt (dấu trong
    `debt_score_log` action `preview_notice`); bản thử không tự chạy (nút "Tính đợt ngay" / "Tính lại xem trước" vẫn chạy);
  - vòng nhanh: nhắc check-in OKR, chốt số công nợ cho KPI chấm điểm (mỗi giờ), lấy hoá đơn mới cho trang Quy trình.
- `/health` trả `last_sync`, `syncing`. Máy chủ khởi động lại mất ~1 phút.
- Khoá bí mật (Claude API, bot Zalo, service account Google) nằm trong bảng `meta`, do quản trị dán trên giao diện.
- **Tệp Đào tạo** (`app/training.py`): video / tài liệu học nằm ở `<thư mục DB>/training` (VPS: `/opt/lbglobal/data/training`, trong container
  `/app/data/training`), tên trên đĩa là chuỗi ngẫu nhiên, tối đa 2 GB / tệp; chỉ thông tin (bảng `training_courses`, `training_items`) đi theo DB.
  Không lên Postgres, **không nằm trong gói tệp hằng ngày** (`files-*.tar.gz`); thay vào đó mỗi lượt sao lưu trên VPS (`lb-backup.sh`, script không
  có trong repo) giữ một **liên kết cứng** của tệp đã tải xong ở `/opt/lbglobal/backups/training` — cùng ổ nên không tốn thêm dung lượng; tài liệu
  bị xoá trong CRM thì bản ở đó vẫn còn, giữ thêm 30 ngày. Vẫn chưa có bản ngoài VPS (ổ hỏng là mất). Bản thử chép DB từ bản thật về thì tài
  liệu vẫn hiện nhưng tệp báo "Tệp không còn trên máy chủ". Bộ tự cập nhật `lb-v3` (đang tắt) chép cả `data/` mỗi lần deploy → bật lại thì để ý ổ đĩa.

## 6. Phân quyền (`app/main_auth.py`)

- **Trang** (`PAGES`): mỗi vai trò có danh sách trang được xem. Một số trang ai cũng có (Giao việc, Bảng công,
  Công cụ ngoại vi); trang Nhân sự theo phòng HCNS; trang OKR hiện chỉ quản trị.
- **Quyền thao tác** (`PERMS`): `manage` (quản lý dữ liệu: đặt KPI, gán sale, xếp team, khách sếp, bảng giá…), `event_edit`,
  `task_all` (xem việc mọi người — BGĐ), `work_assign`, `work_manage` (quản lý giao việc của phòng), `kpi_all` (xem KPI mọi phòng
  ở Giao việc & KPI — tab Toàn công ty, KPI năng suất kèm chi tiết / Excel, KPI chỉ tiêu kèm nhật ký / điểm danh đăng bài; chỉ xem, duyệt / sửa
  vẫn theo `work._mgr_of`; Phân công, việc của phòng khác không mở; trợ lý đọc `work_kpi` mọi phòng. Kiểm ở `work.kpi_all`, `wkgoal._dept(kpi=True)`.
  Bước nâng cấp một lần `kpi_all_v1` (dấu có trong `backup.SETTING_KEYS`) cấp cho nhóm Trưởng phòng HCNS `hcns_lead`), `kpi_goal_all`
  (đặt chỉ tiêu KPI mọi phòng ở tab KPI chỉ tiêu, kèm xem tab đó của mọi phòng: thêm / sửa / xoá chỉ tiêu — chỉ cho nhân sự đang ở phòng
  đó, phòng đang bật Giao việc —, chép chỉ tiêu từ tháng khác sang tháng trống, KPI trưởng phòng: tên / trọng số / thêm bớt tiêu chí, người tính
  bình quân, kết quả tiêu chí điền tay giữ số trưởng phòng đã điền theo vị trí dòng `i`. Không điền kết quả tuần, ghi chú, minh chứng / lỗi trừ
  điểm thay, không khoá / mở tháng, không nạp cả tháng `/import` (thay cả kết quả), điểm danh đăng bài, Phân công; tháng đã khoá trả 409 — nhờ
  trưởng phòng mở khoá. Kiểm ở `work.kpi_goal_all`, `wkgoal._goal_editor` / `_need_goal`; `/api/work/meta` trả `me.kpi_goal_all`, `/api/wkgoal`
  trả `can.goal`, `can.goal_locked`. Bước nâng cấp một lần `kpi_goal_all_v1` (dấu có trong `backup.SETTING_KEYS`) cấp cho `hcns_lead`), `cashbook_all`,
  `wf_manage`, `export`, `sync`, `training_manage` (Đào tạo: tạo khoá học, đăng / sửa / xoá tài liệu — mặc định BGĐ, quản trị).
- **Trang Đào tạo** (`training`): mọi nhóm quyền có sẵn (kể cả nhóm tự tạo, bước nâng cấp `training_page_v1` — dấu có trong
  `backup.SETTING_KEYS`); quản trị bỏ tích ở Phân quyền thì khởi động lại không tự thêm lại.
- **Data khách mới** (trang `newdata`, quyền `data_assign`): trang riêng nhưng **không có mục menu** — là tab thứ 4 của Khách tiềm năng
  (giao diện: `canPage('leads')` đúng khi có `newdata`; người chỉ có `newdata` như MKT, HCNS chỉ thấy tab này, không gọi API của trang `leads`).
  Mọi nhóm quyền có trang này (mỗi bộ phận tự nhập data khách của mình); bước nâng cấp một lần `newdata_page_v1` (cuối `seed_roles`, sau
  `work_roles_v2`; dấu có trong `backup.SETTING_KEYS`) thêm trang cho mọi nhóm đang có kể cả nhóm tự tạo và quyền `data_assign` cho Ban giám
  đốc, Kế toán — quản trị bỏ ở Phân quyền thì không tự thêm lại. API `/api/leaddata…` thuộc trang `newdata` (`API_PAGES`). Luật máy chủ:
  ai có trang nhập / dán và xem data mình nhập, sửa / xoá data mình nhập khi chưa chia; `data_assign` (hoặc phạm vi "Tất cả" có trang
  `leads`, vd BGĐ) xem mọi data, `data_assign` chia team / giao sale / sửa xoá mọi data; trưởng nhóm (phạm vi Team) xem data của team, giao
  cho sale trong team; sale xem data giao cho mình; cập nhật chăm sóc: sale được giao, trưởng nhóm của team, `data_assign`. Quyền từng
  dòng máy chủ trả trong `can` (e sửa · d xoá · t chia team · s giao sale · c chăm sóc); sửa từng ô của bảng (`POST /api/leaddata/cell`,
  `lead_data.CELL`) kiểm đúng chữ đó theo cột — thông tin = e, TEAM = t, NGƯỜI NHẬN = s, trạng thái / giá trị / lý do = c — và chỉ ghi đúng
  cột đó (cùng luật trùng / lùi ngày / khớp KiotViet như form; team / sale qua `_assign`, thông báo như chia / giao). Người không có `data_assign`: ngày nhận không
  sớm hơn ngày nhập quá 31 ngày (`lead_data.BACK_DAYS`; thêm / sửa / dán — data cũ hơn do kế toán nhập), vì CRM đo đơn KiotViet từ ngày
  nhận. Chi tiết khách KiotViet đã khớp (tên, sale phụ trách, từng hoá đơn; câu "Đã là khách KiotViet…" khi thêm / dán) chỉ hiện cho người
  xem được hồ sơ khách đó (`lead_data._kv_see`, như `/api/customers/{id}`: có trang về khách và khách trong phạm vi sale; `data_assign` /
  phạm vi "Tất cả" có trang `leads` xem hết) — người khác chỉ thấy tình trạng và tổng giá trị. Thông báo chia / giao không ghi tên / SĐT
  khách (sự kiện tức thì tới mọi người có trang `newdata`), mang link riêng `data.link` mở đúng bộ lọc (`#newdata?f=cho-giao&t=<team>` cho
  trưởng nhóm, `#newdata?f=open&s=<sale>` cho sale; `notify._link` dùng cho chuông + thông báo đẩy, giao diện `liveToast`).
- **Ra mắt sản phẩm** (trang `launch`, quyền `launch_edit`, `app/launch.py`): trang có cho mọi nhóm quyền (ai cũng có thể được gán việc) — bước
  nâng cấp một lần `launch_v1` (cuối `seed_roles`, dấu có trong `backup.SETTING_KEYS`; quản trị bỏ ở Phân quyền thì không tự thêm lại) thêm trang
  cho mọi nhóm đang có kể cả nhóm tự tạo, và `launch_edit` (tạo lần ra mắt, sửa khung mẫu + cài đặt vai, sửa mọi lần) cho Ban giám đốc.
  **Phạm vi xem** (thông tin sản phẩm chưa ra mắt) lọc ở máy chủ cho danh sách, chi tiết, tệp, việc của tôi, trợ lý: quản trị / `launch_edit` /
  nhóm `bgd` xem mọi lần (`launch.sees_all`); người khác chỉ lần mình là người điều phối, người tạo, được gán một vai hoặc phụ trách ít nhất
  một việc (`_visible_ids`) — lần không xem được trả 404 như không có. Trong một lần: người điều phối / người tạo sửa lần đó (tên, ngày D, sản
  phẩm, gán vai / người, thêm / sửa / bỏ việc, bỏ qua việc, trạng thái); người phụ trách đánh xong / mở lại / ghi chú / nộp tệp việc của mình;
  ai xem được thì trao đổi được; xoá hẳn một lần chỉ quản trị. Người phụ trách / vai phải là tài khoản mở được trang `launch`.
  **Người điều phối** = `lead_user` đặt riêng, trống thì theo tài khoản vai Kinh doanh (`launch._lead`; giao diện "Theo vai Kinh doanh"); đổi
  tài khoản vai Kinh doanh mà người điều phối đang là người cũ → người điều phối đổi theo, CRM báo người điều phối mới. **Vai Ban giám đốc**
  (nhận cảnh báo việc trễ) chỉ người có `launch_edit` đổi được (người điều phối đổi → 403; ô vai BGĐ khoá trên giao diện). Tài khoản đã khoá /
  không mở được trang coi như chưa giao ai: CRM nhắc người điều phối "giao người khác", không ghi chuông cho tài khoản đó (`owner_off` ở chi tiết).
- **Quy trình và Bài Học**: ô Quy trình (`workflow`) chỉ có hiệu lực khi quản trị bật ở Cài đặt → Phân quyền (khoá meta `wf_access` = `on`,
  API `/api/wf/access`: xem trước ai được thêm / bớt quyền, bật, quay lại bảng cũ chụp ở `wf_access_old`).
  Bảng Phân quyền chỉ có hai ô chọn mỗi nhóm, khai ở `main_auth.LEVELS`: Quy trình (Không vào, Làm việc được giao, Xem phiếu phòng mình, Thiết kế quy trình, Quản lý toàn bộ),
  Bài Học (Góp bài, Quản lý phòng mình, Quản lý mọi phòng); mỗi mức là một gói quyền, bộ quyền không khớp gói nào hiện "Giữ như đang đặt" (`level_of`, `set_levels`). Máy chủ vẫn kiểm theo từng quyền dưới đây. Chưa bật: mọi tài khoản vào được, phòng BGD tự xem mọi phiếu như trước.
  Bài Học không theo ô này: tài khoản nào cũng gửi được bài và xem bài của mình (`pages_for` bỏ qua `/api/wf/lessons`), nhóm không tích thì menu chỉ có mục Bài Học.
  Đợt góp bài có hạn tới phút (đợt cũ chỉ có ngày thì tính hết ngày); tạo đợt, đổi hạn, mở lại đợt thì báo chuông và đẩy ra thiết bị (`workflow.lesson_live`);
  trước hạn 1 ngày nhắc một lần những người chưa gửi (`lessons.remind`, chạy trong luồng của `push.py`, 8h đến 20h).
  Thư viện (`lessons_share.py`): ý đã duyệt và được chọn chia sẻ thì mọi tài khoản đọc được, không kèm bài gốc, lý do nội bộ hay tên người góp (trừ khi họ chọn hiện tên);
  tên sự kiện chỉ hiện với người xem được sự kiện; lưu ý trong quy trình vẫn theo quyền xem quy trình. Ý duyệt từ trước khi có Thư viện chung không tự hiện.
  Mục Từ chối của Thư viện (`lessons_share.rejected`): chỉ người quản lý bài thấy, trong phạm vi bài họ được xem; người khác máy chủ trả `None`. Lý do nội bộ chỉ kèm cho người xét được bài.
  Xem tách khỏi thao tác: xem phiếu + báo cáo `wf_view_team|dept|all` (không cho làm / duyệt / điều phối);
  xem bài `lesson_view_team|dept|all`; tạo đợt `lesson_round_dept|all` (thấy tiến độ gửi, không đọc bài); xét bài `lesson_review` (trong phạm vi được xem).
  BA `wf_ba` (quy trình có tên ở `cfg.designers`) / `wf_ba_all`: sửa bước và ô nhập, tạo quy trình, xử lý đề nghị; không điều phối phiếu, không đọc bài gốc,
  không đổi được phân quyền. Trọn gói có từ trước: `wf_manage`, `lesson_manage` (phòng mình), `lesson_all`. Áp dụng lưu ý cần quyền xét bài nguồn **và**
  quản trị / thiết kế quy trình đích. Mức team tính theo bảng Xếp team; chưa có tên sale hoặc chưa xếp team thì không thấy thêm gì.
- **Phạm vi dữ liệu** (`scope`): `all` | `team` (trưởng nhóm sale: cả team theo bảng Xếp team) | `own` (sale: chỉ khách
  của mình). Hàm `scope(user, sale)` trả bộ lọc sale cho mọi báo cáo.
- **Vai trò mặc định** (`DEFAULT_ROLES`): Quản trị, Ban giám đốc, Kế toán, Trưởng nhóm sale, Sale, Marketing, Kho / Thu mua,
  HCNS, Trưởng phòng, Leader Kho… (quản trị thêm / sửa vai trò trong Cài đặt → Phân quyền).
- `API_PAGES`: mỗi tiền tố API thuộc trang nào; người không có trang đó nhận 403. **Mọi API ghi đều kiểm quyền phía máy chủ.**
- Khách KiotViet (`pages_for`): mọi đường `/api/customers/…` (hồ sơ, ghi chú, gán sale; đường chỉ nhận chữ số `{cid:int}`) cần một trang về khách
  (`CUSTOMER_PAGES`), ghi chú thêm kiểm phạm vi sale như mở hồ sơ; `page_guard` xét `scope["path"]` (đường bộ định tuyến khớp, không theo Host).
  Danh sách khách sếp `GET /api/boss` chỉ quản lý dữ liệu; việc gắn khách (`/api/tasks`, `/tasks/bulk`, `/tasks/auto_done` — nút Đã chúc sinh nhật) chỉ
  khách trong phạm vi sale của người tạo và người có trang về khách / trang Công việc, gắn lead cần trang Khách tiềm năng + lead trong phạm vi
  (`extras._task_target`); danh sách việc / Việc cần làm không trả SĐT khách / lead cho người không có trang về khách (`_no_phone`); gợi ý việc
  `/tasks/suggest` chỉ người có trang về khách, trong phạm vi xem (quyền "xem việc mọi người" không mở rộng); `GET /api/leads/{id}` lọc theo sale
  của lead như danh sách. Ô tìm `/api/customers/search` cần trang về khách
  hoặc trang có ô chọn khách (`CUSTOMER_FIND_PAGES`: Chiến dịch banner, Giá riêng, Công việc). Người chỉ có trang chọn khách (vd Marketing) nhận dòng rút gọn
  mã số / mã / tên / sale — không SĐT, doanh số, công nợ, không tìm theo SĐT (`sees_customers`); HCNS / Trưởng phòng nhận 403. Ctrl+K chỉ tìm khách khi có trang về khách.
- Khoá trang không có mục menu riêng (hiện thành tab của trang khác, vẫn bật / tắt riêng cho từng nhóm quyền): `pos` (Hỗ trợ khách) và
  `banner` (Chiến dịch banner) — tab con của **Sự kiện → Lặp lại**: mục Sự kiện hiện khi có `events`, `pos` hoặc `banner`; tab Sự Kiện Lớn chỉ khi
  có `events` (`/api/events` trả 403 nếu không có), nên người chỉ có `pos` / `banner` (vd Marketing) không còn vào trang Công việc;
  `gifts` (Hàng tặng, trong Hàng hoá — mặc định cho nhóm có cả Hàng hoá lẫn Khách hàng, bước nâng cấp `gifts_page_v1`),
  `vat` (Đối chiếu VAT, trong Hàng hoá — mặc định Kế toán, BGĐ, bước nâng cấp `vat_page_v1`).
- Tổng quan 2 tab: `/api/dash` thuộc trang `overview`; tab Con người (`/api/dash/people`, `/api/dash/person`) chỉ quản trị / `task_all`.
  `dash.py` gọi thẳng hàm của nguồn nên tự kiểm lại quyền từng phần: công nợ (cả thu nợ, top khách nợ) cần trang `debts`, chỉ tiêu / KPI sale
  cần trang `kpi` (dòng lọc bằng `allowed()`), đánh giá từng sale cần trang `sales`, chuyên cần + dòng nhân sự cần `timesheet.mgr`, KPI tháng
  qua `wkgoal._dept` bằng chính người xem, chi tiết một người phòng nội bộ cần `work._mgr_of`.
- **Zalo sale** (`zalo`, bước nâng cấp `zalo_page_v1`): Ban giám đốc, Trưởng nhóm sale, Sale — không cho Kế toán (cả nhóm quyền mặc định),
  Marketing / Kho / HCNS / Trưởng phòng (nội dung tin nhắn của khách; KPI Trả lời KH vẫn ở trang KPI). Xem số / lượt khách / tin nhắn theo
  `team_names` (sale: nick của mình; trưởng nhóm: nick của team; phạm vi tất cả: mọi nick, kể cả nick chưa ghép). Miễn một lượt: như người
  chấm to-do (`todo._review`). Ghép nick, quét QR, lấy số ngay: quản trị / `manage`; địa chỉ + khoá máy Zalo, cách tính: chỉ quản trị. Nơi
  đăng "Nhóm Zalo" ở Đăng bài theo quyền sửa / duyệt bài (`/api/dangbai/zalo/*` thuộc trang `dangbai`; `zalo._usable`): quản trị / `manage`
  mọi nick; trưởng nhóm nick của team; người khác nick ghép với chính mình; bài nhóm của sale chỉ đăng bằng nick của chính sale đó.
- Thêm trang mới: thêm vào `PAGES` (máy chủ) + `PAGES`/`NAV_GROUPS` (giao diện) + `API_PAGES` + một bước nâng cấp
  "một lần" cấp trang cho các vai trò phù hợp.

## 7. Các trang và module

Menu trái chia nhóm (`NAV_GROUPS` trong `index.html`). Hàm giao diện của mỗi trang trùng tên khoá trang; hàm con có tiền tố riêng.

| Nhóm | Trang (khoá) | Máy chủ | Nội dung chính |
|---|---|---|---|
| — | Tổng quan (`overview`) | dash.py (`/api/dash/*`, chỉ đọc), reports.py, main.py | 2 tab con (`#overview` · `#overview?tab=nguoi`, đổi tab bằng `history.replaceState`). **Kinh doanh** (`/api/dash/business`, ai có trang Tổng quan, máy chủ lọc theo phạm vi; mặc định): kết luận nhanh 3–5 dòng, ô số có ▲▼ + số kỳ trước (doanh số, chỉ tiêu tháng so % thời gian đã qua + dự kiến cuối tháng, khách có mua + mua lần đầu, nợ quá hạn so cuối tháng trước + thu nợ trong kỳ + top 10 khách nợ quá hạn, thu − chi), bảng theo team → sale theo thứ tự Xếp team (doanh số khách đang phụ trách cho cả hai kỳ như Chia khách nên chia lại khách không làm tăng giả; nhóm khác không chấm: team Kế toán / Khác, tài khoản không phải sale, dòng "Khách lẻ / chưa gán sale / khách đã khoá" để tổng các dòng khớp ô Doanh số), mỗi team / sale Phát triển / Ổn định / Cần chú ý kèm lý do, 2 biểu đồ so kỳ trước, Công nợ chi tiết / Sổ quỹ thu gọn ở dưới. **Con người** (`/api/dash/people`, chi tiết một người `/api/dash/person`; chỉ quản trị / `task_all`): theo tháng so tháng trước — Kinh doanh theo team bằng KPI tổng hợp (đọc `kpi_total.report`, nhớ tạm 5–15 phút), các phòng nội bộ bằng KPI năng suất (+ KPI tháng nếu có chỉ tiêu tuần), việc quá hạn, % đúng hạn, chuyên cần (người xem được bảng công); bấm một người: từng mục KPI tháng này / tháng trước, 6 tháng KPI năng suất (tháng chưa có việc để trống; thêm đường KPI tháng nếu có chỉ tiêu tuần), việc quá hạn / chưa nhận, bảng công. Không bảng / khoá `meta` mới |
| — | Khách mục tiêu (`top10`) | reports.exclusive_top | Top 10 khách theo từng thương hiệu độc quyền và tổng; khách × thương hiệu; thiết lập thương hiệu ẩn/hiện, nhóm ĐQ mới/cũ |
| — | Mục tiêu OKR (`okr`) | okr.py, okr_weekly.py, okr_score.py | OKR công ty → phòng → cá nhân, check-in tuần, review 1-1 (đang chạy thử, chỉ quản trị) |
| — | Bảng doanh số (`board`) | extras.py, reports.sales_board / new_customer_rev, sheet_export.py, gsheet.py | Bảng doanh số khách sếp / khách sale theo mẫu kế toán, xuất Google Sheet; **Bán cho KH mới** = mọi hoá đơn của khách sale trong tháng khách là khách mới — tháng mua lần đầu, hoặc tháng quay lại sau hơn 6 tháng nghỉ mà người bán khác bán (`reports.new_months_cte`; xét theo tháng của từng hoá đơn, xem tuần / quý đều đúng) |
| — | KPI sale (`kpi`) | extras.py (kpi_suggest), kpi_score.py, kpi_total.py | Tab **KPI tổng hợp** (mặc định): một điểm mỗi sale mỗi tháng gộp chỉ tiêu DS / KH mới / KH có mua, KPI chấm điểm, Hỗ trợ khách (số lần đi điểm bán / tặng quà / lên VP ký HĐ theo người phụ trách), banner (khách đã đăng); trọng số + chỉ tiêu chung theo tháng (`kpi_plan`, tháng chưa đặt dùng tháng gần nhất, nút ⚙), mọi chỉ tiêu từng người ở nút ✎ (doanh số / KH mới / KH có mua ghi vào `kpi_targets` kèm người đặt / lúc đặt `set_by`, `set_at`; trưởng nhóm đặt cho thành viên team, không cho chính mình), tab KPI chấm điểm chỉ còn xem chi tiết (không còn điểm tổng riêng), mục đếm chưa có chỉ tiêu vẫn hiện số đã làm, tên người phụ trách Hỗ trợ khách không khớp sale thì quản lý chọn sale để sửa tận gốc (`/api/kpitotal/owner_fix`); đặt / chép / đổi chỉ tiêu (cả chỉ tiêu riêng, chỉ tiêu chung) → sale nhận thông báo (`extras.kpi_notify`, chỉ khi số thay đổi), trưởng nhóm 50% cá nhân + 50% TB team, so sánh theo team; thêm đầu việc mới = thêm dòng `ITEMS` + nhánh đếm `_actuals`. Chỉ tiêu theo sale/team (trưởng nhóm đặt cho thành viên); **Đề xuất KPI** theo số liệu (DS 3 tháng trọng số / TB 6 tháng × mùa vụ năm ngoái × tăng trưởng; khách còn mua 6 tháng × tỉ lệ khách có mua mức chung × DS/khách — lấy số lớn hơn, có lý do từng dòng, cảnh báo KPI thấp hơn đề xuất; tháng đích từ 01/2027 tính lịch sử theo định nghĩa mới); KPI chấm điểm: Công nợ · Trả lời KH · Làm việc nhóm · List công việc (mỗi phần một mẫu số = ngày phần đó có số; 12/2026: to-do từ 21/12 tính như 01/2027, ngày thiếu số công nợ tính bù được từ lịch sử KiotViet; kế toán / BGĐ / quản trị sửa được % Công nợ đạt cả tháng từng sale, bắt buộc lý do — xem mục KPI chấm điểm bên dưới). **Từ KPI tháng 01/2027** (`kpi_close.RULES_FROM`, `DEF_FROM`; tháng trước giữ cách cũ): to-do đã báo chưa chấm không tính 0 — quá 48 giờ (⚙ Quy tắc) chưa ai chấm thì tự tính (đủ KPI = ĐẠT, thiếu = CHƯA ĐẠT), người chấm vẫn đổi được; không tính hôm nay, ngày lễ, ngày nghỉ của sale (Bảng công); trưởng nhóm sale không chấm to-do (trọng số chia lại); **Doanh số = cột TỔNG Bảng doanh số** (cùng cách tính ở Xếp team, `reports.board_totals`), **KH mới = mua lần đầu** (hoá đơn > 0đ đầu tiên trong lịch sử CRM; không tính khách sếp, thẻ tạo trước khi CRM có lịch sử hoá đơn), **KH có mua = có hoá đơn > 0đ**, cả hai tính cho người được tính doanh số (`reports.kpi_actuals`), kèm danh sách doanh số chưa về sale nào; Hỗ trợ khách có chi phí chỉ tính khi đã duyệt. Trưởng nhóm không tự đặt chỉ tiêu (kế toán / BGĐ đặt), không sửa tháng đã qua, tháng này tới hết ngày 05 (⚙ `lead_day`), tháng sau lúc nào cũng được; chép chỉ tiêu 12/2026 → 01/2027 có cảnh báo đổi cách đếm KH mới / KH có mua. Trần / phần team lưu theo tháng. **Chốt tháng** (`kpi_close.py`, `/api/kpitotal/close`): kế toán / BGĐ / quản trị chốt từ ngày 3 tháng sau → ba tab KPI đọc bản chụp (bảng `kpi_close`), đặt chỉ tiêu / trọng số của tháng đó trả 409, nhập lịch sử KPI / sửa tên người phụ trách bỏ qua tháng đó (to-do, Hỗ trợ khách vẫn sửa được nhưng không làm đổi số đã chốt); mở lại phải ghi lý do (`kpi_close_log`); KPI tổng hợp nhắc quản lý chốt từ ngày 1 |
| Khách hàng | Khách theo sale (`sales`) | reports.py (customers_by_sale, handover) | Doanh số, khách có mua theo từng sale; mục con **Chia khách** (`#sales/handover`, theo ô ngày chung) có 3 tab — **Tổng quan phát triển** (mặc định, gom theo team: doanh số khách, khách có mua, % sale tự bán, khách mới tự phát triển, khách được chia, so với cùng số ngày ngay trước; mỗi sale Phát triển / Ổn định / Cần chú ý kèm lý do, `reports.ho_status`), **Khách nằm ở đâu**, **Khách được chia**: khách đang phụ trách chia 4 nhóm cộng đúng Tổng KH (tự phát triển / được chia / người khác bán / chưa mua), doanh số trong kỳ sale tự bán vs người khác bán; khách được chia trong kỳ: DS TB/tháng 3 tháng trước ngày nhận vs phần sale tự bán sau, tăng / giữ / giảm / người khác vẫn bán chính / ngừng mua, nhận chưa bán (người bán theo hoá đơn + `cust_sale_log`). Giao diện (29/12/2026): mỗi tab mở đầu bằng 3 ô số chính (▲▼ so kỳ trước) và 2 biểu đồ tròn của phạm vi đang chọn — nút Toàn công ty → team (thứ tự Cài đặt) → từng người, đổi phạm vi chỉ vẽ lại từ số đã tải — Tổng quan phát triển: sale Phát triển / Ổn định / Cần chú ý + khách có mua đến từ đâu (`buy_own/buy_handed/buy_other/buy_never`, cộng đúng KH có mua); Khách nằm ở đâu: 4 nhóm khách + doanh số sale tự bán / người khác bán; Khách được chia: 6 kết quả + doanh số sau khi nhận sale tự bán / người khác vẫn bán. Bấm lát / dòng chú thích lọc danh sách ngay dưới (từng team / người xếp theo lát, hoặc từng khách); bảng số cũ thu gọn trong "Xem bảng số chi tiết" (nhớ mở / đóng ở trình duyệt, khoá `crm-ho-bang`) |
| | Doanh số KH (`customers`) | reports.py | Doanh số từng khách, phân nhóm VIP / giảm mua / ngừng mua |
| | Giá riêng (`prices`) | prices.py | Bảng giá theo nhóm khách (Chung, A2, Megalive, A1, A, VVIP/VIP), khách giá riêng, popup giá từng sản phẩm, sửa giá / thêm khách trên CRM |
| | Biến động KH (`trend`) | reports.py (trend_flow, trend_flow_list) | Dòng khách theo tháng / quý: khách mới (= mua lần đầu + khách cũ nghỉ trên 6 tháng được sale mới bán lại, `NEW_IDLE_DAYS`), quay lại đều, tái kích hoạt (quay lại sau hơn số ngày ngừng mua), ngừng mua, tỷ lệ rời bỏ, giữ chân so kỳ trước, doanh số theo nhóm khách, DS/khách; theo sale; giữ chân theo tháng mua đầu; lọc team · khách sếp/sale · tỉnh · nhóm KiotViet; bấm số ra danh sách khách |
| | Khách tiềm năng (`leads`) | extras.py, care.py, lead_data.py | Lead, chăm sóc, chiến dịch tặng quà / đi tương tác; tab **Data khách mới** (trang riêng `newdata`, `lead_data.py`, API `/api/leaddata`; thay sheet theo dõi khách mới các bộ phận phân bổ cho sale) hiện **như sheet cũ**: một bảng 14 cột đúng thứ tự sheet (STT · MÃ KH · TÊN · SĐT · LINK FACEBOOK · NGUỒN NHẬN · TỪ PAGE/SĐT NÀO · TEAM · NGƯỜI NHẬN KHÁCH · KẾ TOÁN PHÂN BỔ · QUAN TÂM MÃ NÀO · NGÀY NHẬN · TRẠNG THÁI · TỈ LỆ CHUYỂN ĐỔI), cũ trên mới dưới, tiêu đề + STT + Tên dính khi cuộn, cuộn ngang trong khung; bấm ô để sửa tại chỗ (ô chọn có màu cố định theo giá trị, gõ được giá trị mới ở nguồn / page / mã quan tâm; ô chữ Enter lưu, Esc huỷ), mỗi ô lưu riêng qua `POST /api/leaddata/cell` (ô không có quyền nền xám, chỉ xem); dòng trống cuối bảng gõ tên / SĐT là thêm data; lọc từng cột như bộ lọc sheet (tích nhiều giá trị, có số đếm — máy chủ lọc + đếm, tham số `cf`), chip đếm theo Trạng thái (hoặc theo cột đang nhóm), nhóm theo Team / Người nhận / Trạng thái; STT = thứ tự theo ngày nhận trong kỳ, không đổi khi lọc; báo cáo sau nút **Báo cáo** (đóng sẵn); bấm số STT mở cửa sổ chi tiết (chăm sóc, lý do, giải pháp, link nhóm Zalo, lịch sử). Bộ phận nhận khách (sếp, hotline, marketing, HCNS, trợ lý…) thêm từng khách hoặc **dán từ Excel / Google Sheet** (có dòng tiêu đề thì ghép cột theo tên tiêu đề, không có thì theo đúng 17 cột của sheet cũ; **Xem trước** do máy chủ kiểm — trùng SĐT / mã KH với data có ngày nhận cách ≤ 90 ngày (so theo ngày nhận của chính dòng dán, dán lại dữ liệu cũ vẫn bị báo) hoặc trong bảng dán, đã là khách KiotViet (tên, sale đang phụ trách — chỉ khi người dán xem được khách đó), TEAM / người nhận không khớp, ngày sai, trạng thái khác hai chữ chuẩn của sheet (ghi rõ CRM hiểu thành gì; câu phủ định "chưa chốt", "mua bên khác" là chưa lấy hàng, "lấy mẫu" là đang chăm), giá trị không đọc chắc (39.480.000,00 đọc đúng) — bỏ tích dòng không muốn rồi Lưu; máy chủ đọc lại chính bảng dán. Dòng tiêu đề chỉ nhận khi không chứa dữ liệu (SĐT, ngày, link) và cột "SĐT" / "ngày nhận" của các dòng dưới đúng kiểu; dòng phía trên tiêu đề bị bỏ thì Xem trước ghi rõ). Người có quyền chia data dán thì giữ TEAM / người nhận / kế toán phân bổ / trạng thái / giá trị / lý do / giải pháp (chuyển dữ liệu cũ của sheet; khớp mềm tên team / sale: bỏ dấu, bỏ tiền tố "sale"…, tên không khớp để trống và ghi chữ gốc vào ghi chú; sale đang ở team khác theo Xếp team thì ghi team của sale), người khác dán thì bỏ các cột đó. Kế toán chia cho team (ô TEAM ngay trên bảng, hoặc tích ô STT / “Chọn cả … data đang lọc” để chia nhiều dòng một lúc) → báo mọi trưởng nhóm của team; trưởng nhóm giao sale trong team → báo sale; sale cập nhật trạng thái (chưa liên hệ / đang chăm / đã lấy hàng / chưa lấy hàng), lý do, giải pháp, link nhóm Zalo, giá trị khi chưa khớp KiotViet. Nhật ký chia / giao / cập nhật ở cột `log`. Báo cáo (nút Báo cáo, theo bộ lọc cột trừ Trạng thái) như tab BÁO CÁO của sheet (ô tổng + theo nguồn / team / sale, kèm số data theo từng nguồn); cách tính ở mục 8 |
| | Sinh nhật KH (`birthdays`) | reports.py | Khách sắp sinh nhật, quà sinh nhật |
| | Công nợ (`debts`) | reports.debt_aging, reports.debt_ratio (+ `debt_trend`), extras.py, debt_sheet.py, debt_remind.py | Tab **Công nợ** ("Công nợ gọn", hàm `cnv…`, trạng thái `state.cnv` giữ qua `loadPage`): tải song song một lần `/api/debts`, `/api/debts/ratio?full=1`, (tháng cũ) `/api/debts/ratio/customers?all=1`, `/api/debts/remind?lite=1` rồi vẽ một lần. Từ trên xuống: **Kết luận nhanh** (câu bấm được, câu ① nợ quá hạn luôn đầu, các câu sau câu xấu trước, tối đa 5: nợ quá hạn so cuối tháng trước theo `total_status` kèm lý do khi nhãn xấu đi dù quá hạn giảm, sale nợ xấu đi / tốt lên, 3 khách quá hạn nhiều nhất, khách quá hạn đã ngừng mua, khách chưa có sale đang quá hạn; phạm vi own: khách cần đòi trước + sắp đến hạn) → thẻ **Sức khoẻ công nợ** (Tổng nợ phải thu · Nợ quá hạn · Nợ / doanh số có ▲▼ so cuối tháng trước — tháng đang chạy không so Nợ / DS; thanh + 4 ô chia theo **số ngày quá hạn** trong hạn / ≤30 / 31–90 / >90 (`DB_K`); dòng tiền tháng cộng khớp Nợ đầu tháng (= cuối tháng trước) + Mua − Trả hàng − Đã thu + Khách trả dư = Còn nợ (= Tổng nợ); Cần chú ý tính tới hôm nay (sắp đến hạn 7 ngày, vượt hạn mức, quá hạn đã ngừng mua, nợ trước dữ liệu CRM, chưa có sale, trả trước); 6 tháng cột chồng, bấm cột = đổi tháng) → **một bảng Team → sale → khách** (số dòng team / sale luôn đủ từ `full=1`, nhãn Nợ xấu đi / Giữ mức / Nợ tốt lên + một câu lý do (cuối tháng trước dưới ngưỡng thì ghi "tăng thêm X", không ghi %), team Kế toán / Khác và chưa gán sale không xếp nhãn, Kế toán / Khác thu gọn sẵn; cột dòng tiền dòng team / sale cộng phần dương như Tổng nợ (Còn nợ cuối tháng = Tổng nợ, Σ Nợ đầu tháng = ô Nợ đầu tháng), dòng khách nợ âm ghi "dư X"; bấm số / chip / tìm / sắp xếp lọc ngay trên trình duyệt, không gọi máy chủ; thanh "Đang xem … — khớp ô …", dòng Tổng = đúng số vừa bấm, đổi lọc thì bảng về đầu; bấm tên team ở Kết luận = quá hạn của team đó; bấm sale đã hết quá hạn = khách còn nợ của sale kèm câu "không còn nợ quá hạn"; tháng cũ cột "Trả / mua gần nhất (tới hôm nay)", biểu đồ vẫn hiện tới tháng này; chip có số đếm + "Thêm ▾"; Team → sale | Không gom, Gọn | Đủ cột nhớ ở localStorage `crm-cnv:<tài khoản>`; quá 300 dòng khách có Hiện thêm; phạm vi own mặc định Không gom + Còn nợ) → **⚙ Cài đặt công nợ** thu gọn (chỉ quản lý dữ liệu: hạn nợ chung có hỏi lại, Nhập hạn nợ & hạn mức từ sheet, khối Nhắc công nợ tự động — chỉ tải khi khối mở và cuộn tới; người khác chỉ thấy giờ chạy nhắc nợ, không thấy số việc toàn công ty) → **Cách tính & cách chấm** thu gọn. Trên màn hình không còn ô "Trên 90 ngày" theo tuổi hoá đơn: b0…b3 chỉ còn ở Excel / Google Sheet và chip "HĐ trên 90 ngày tuổi". Liên kết `#debts?xem=qua-han` (cả `con-no`, `tren-90`, `sap-den-han`, `vuot-han-muc`, `ngung-mua`, `tra-truoc`) mở thẳng chip rồi bỏ khỏi địa chỉ — Tổng quan → "Xem tất cả ở trang Công nợ" dùng `xem=qua-han`. Cửa sổ chi tiết khách (`debtDetail`, dùng chung với Tổng quan): thêm "+ Nhắc nợ" (`debtTask(id, info)`; tạo xong chỉ đổi nút tại chỗ), thanh nợ hôm nay theo số ngày quá hạn, dòng "mở từ"; lưu hạn riêng giữ lọc / nhóm mở / chỗ cuộn. Khối tỉ lệ dùng chung (`debtDash`, `table.ddt`) chỉ còn ở Tổng quan. Khối **Nhắc công nợ tự động** (`GET/POST /api/debts/remind`, meta `debt_remind` = `{on, to, from}`): bật / tắt (mặc định bật), ngày bắt đầu (mặc định 25/12/2026), người nhận khách chưa có sale / sale không có tài khoản CRM có trang Công việc, dòng "khách nợ quá hạn · việc nhắc đang mở · khách chưa có người nhận", nút Tạo việc nhắc ngay; sửa = quyền quản lý dữ liệu (như hạn nợ chung), người khác chỉ thấy dòng trạng thái ở chân bảng. Quy tắc ở mục 8. Hai tab (`#debts` · `#debts?tab=cham&rid=YYYY-MM-1` hoặc `-2`, đổi tab bằng `history.replaceState`): **Công nợ** (như trên) và **Chấm công nợ** (`debt_score.py`, `/api/debts/score…`, quy tắc ở mục 8): chọn đợt (tháng + Lần 1 / Lần 2, nhãn NHÁP / ĐÃ CHỐT / THỬ), tiền phạt + số khách bị phạt ▲▼ so đợt trước, tổng tháng (Lần 1 + Lần 2), bảng team → sale, danh sách kiểm trước khi chốt (bấm để lọc), bảng từng khách gom theo sale tô màu trạng thái (phẳng nhạt + viền trái, có chú giải; mặc định chỉ dòng bị phạt / cần xem), Excel theo phạm vi. Kế toán (quyền `manage`): Tính đợt ngay / Tính lại, Chốt (gửi kèm dấu số đang xem — số vừa tính lại thì 409), Mở lại (lý do), sửa tay từng dòng (điều chỉnh, miễn, mục 6.1, sửa tiền phạt, số ngày quá hạn tới mốc, đổi sale chịu phạt — mỗi phần bắt buộc lý do), sửa hạn chấm phạt từng khách, ⚙ Quy tắc (meta `debt_score_cfg`), **Nhập hạn nợ** (file "Đăng ký thời hạn thu công nợ" .xlsx hoặc dán từ Excel: Mã kh · NGÀY NỢ SẾP DUYỆT 3 / 7 / 15 / 30 hoặc N3 / N7 / N15 / NT · GIỚI HẠN TIỀN ĐƯỢC NỢ số nghìn đồng hoặc 50TR / 1T2 — xem trước mới / đổi / giống / mã không có / lỗi / khách vẫn thiếu hạn rồi mới lưu, ghi `debt_terms.pen_days` + `limit_amount`, nhật ký `debt_terms_log`; khớp theo Mã KH — tên khách, sale lấy từ CRM, tên / người phụ trách trong file chỉ hiện khi lệch), Nhật ký đợt. Sale chỉ thấy dòng của mình (nháp ghi rõ NHÁP), trưởng nhóm thấy team. Tab Chấm công nợ có 3 mục con: **Đợt chấm** (như trên; mỗi dòng nút "✎ Sửa" cho kế toán — đợt đã chốt nhắc Mở lại), **Xem trước đợt sắp chấm** (`#debts?tab=cham&v=xem[&rid=…]`, `GET /api/debts/score/preview`, `POST …/preview/compute`, `POST …/preview/send`, `GET …/preview/export` — nhãn XEM TRƯỚC xanh ngọc phẳng; quy tắc ở mục 8) và **Hạn nợ đã đăng ký** (`#debts?tab=cham&v=han`, `GET /api/debts/score/terms`): khách có số ngày được nợ chấm phạt hoặc hạn mức — Mã KH · tên (CRM) · sale (CRM, sale hiệu lực hiện tại) · số ngày được nợ · hạn mức · cập nhật lúc / bởi (lần đổi gần nhất trong `debt_terms_log`); tìm theo mã / tên, lọc sale / chưa có số ngày / chưa có hạn mức / hạn mức dưới 1 triệu / trên 10 tỷ (nghi sai đơn vị) / **đang nợ ở đợt gần nhất, chưa đăng ký** (`kind=unreg` — đúng nhóm cần nhập, mỗi dòng nút Thêm); sale thấy khách của mình, trưởng nhóm cả team; kế toán sửa từng dòng, thêm khách theo mã, bỏ đăng ký (`POST /api/debts/score/term`, có nhật ký; các đợt NHÁP tính lại ngay). Nút cũ ở tab Công nợ (nay tên "Nhập hạn nợ & hạn mức từ sheet", cột `days`) đọc được 50TR / 1T2 / N3 / NT (trước đây "50TR" thành 50đ), đổi hạn mức ở đó tính lại các đợt nháp chấm công nợ; nút nhập file đăng ký ở tab Chấm tên "Nhập hạn chấm phạt (file đăng ký)", nằm ở mục Hạn nợ đã đăng ký (chỉ dùng khi hạn nợ / hạn mức thay đổi — mỗi đợt CRM tự tính, không cần nhập file); đầu Đợt chấm chỉ còn Tính lại · Quy tắc · Nhật ký · Chốt / Mở lại |
| | Thưởng chiến dịch (`campaign`) | campaign*.py | Tự tính tiến độ thưởng từng khách theo hoá đơn; người phụ trách chọn theo tài khoản CRM (tên gõ tay từ sheet ghép một lần qua khung “Đổi theo tài khoản CRM”) |
| Công việc | Công việc (`tasks`) | extras.py (inbox), todo.py, todo_lead.py, pos.py (lịch Hỗ trợ khách ở Việc cần làm), camnghi.py | Việc hằng ngày của sale, 4 tab (tab To-do leader chỉ trưởng nhóm sale và BGĐ / quản lý thấy). Tab mặc định **Việc cần làm** (`/api/tasks/today`) gom việc trong ngày của chính mình: việc được giao / nhắc (kế toán, quản lý nhắc được cho mọi sale, có thông báo; việc **Nhắc công nợ** CRM tự tạo khi khách nợ quá hạn — người tạo "CRM tự động", không có thông báo riêng), to-do list chưa báo, sinh nhật khách (hôm nay → 2 ngày tới, bấm Đã chúc), Hỗ trợ khách (lịch hôm nay + sắp hết hạn theo dõi chưa đạt, bấm mở lần hỗ trợ), **Hỗ trợ khách đang theo dõi** (`pos.inbox` → `pos_track`: lần mình phụ trách có đề xuất chi phí đã duyệt xong — kế toán bán hàng + sếp — chưa Đạt / Hết hạn / Đã dừng; mỗi dòng chip loại, khách (bấm mở hồ sơ nếu xem được khách đó), ngày hỗ trợ, thanh tiến độ cùng dòng Đã bán / Cần bán, còn thiếu (khi đã bán được), "hạn dd/mm · còn N ngày" — đỏ khi còn ≤ 7 ngày; bấm dòng (hoặc Enter) mở lần hỗ trợ `posOpen`; khối đứng sau Đề xuất / Việc đã nhắc, hiện 5 dòng — các lần đang được đếm (hôm nay / sắp hết hạn) lên đầu và luôn hiện — còn lại "Xem thêm"; tính lại mỗi lần mở, không tạo dòng `tasks`; sửa / dừng / xoá lần hỗ trợ ngay tại trang thì danh sách nạp lại (`posTkSync`); **không** cộng vào số việc cần làm, số việc vẫn chỉ cộng lịch hôm nay + sắp hết hạn; lần cũ không có đề xuất không vào khối này — `pos.POS_TRACK_OLD`; người phụ trách khớp tài khoản đúng như KPI tổng hợp — tên sale ở Xếp team / tài khoản, khác hoa thường / dấu cách, quản lý gán tên ở KPI tổng hợp; không dùng bí danh sale — `pos.is_owner`; lần mình phụ trách luôn mở được ở Sự kiện — `pos._visible`), đề xuất chờ duyệt / bị trả lại, **Data khách mới** (`lead_data.inbox_box`: kế toán thấy data chưa chia team — quá 4 giờ đỏ; trưởng nhóm data của team chưa giao sale; sale data giao cho mình chưa liên hệ, bỏ data đã tự khớp đơn — quá 24 giờ đỏ; bấm mở tab Data khách mới đúng bộ lọc qua `#newdata?f=…`; mỗi khối chia / giao +1 việc, mỗi data sale chưa liên hệ +1 việc), việc mình đã nhắc người khác; gợi ý hệ thống và việc đã xong thu gọn ở cuối. Các tab còn lại: **To-do list sale** (báo số + ảnh, chấm ĐẠT; từ 01/2027 dòng trưởng nhóm sale thành liên kết sang To-do leader), **To-do leader** (`todo_lead.py`, `/api/todolead`, chỉ trưởng nhóm sale và BGĐ / quản lý thấy — BGĐ chưa có trang Công việc thì trang chỉ có tab này; xem mục 8), cảm nghĩ video. Hỗ trợ khách, Chiến dịch banner đã chuyển sang **Sự kiện → Lặp lại** (link cũ `#pos`, `#banner`, và `#tasks` của người không có trang Công việc, tự mở đúng tab mới); KPI sale chỉ để theo dõi tổng |
| | Giao việc & KPI (`work`) | work.py, wkgoal.py, wkpub.py | Giao việc nội bộ, độ khó × giờ chuẩn, duyệt, việc định kỳ, giao đồng cấp, KPI năng suất, chỉ tiêu tuần. Việc của tôi / cả phòng xem dạng Bảng (kanban), Timeline (thanh từ ngày bắt đầu — trống thì ngày giao — tới hạn, kéo để dời) hoặc Lịch tháng / tuần (việc nằm ở ngày hạn, kéo sang ngày khác = dời hạn); hai dạng này mặc định ẩn việc đã xong và hiện mờ các lần việc định kỳ tuần / tháng sắp tới (`/work/recur_plan` — CRM chỉ sinh việc định kỳ trước hạn ≤ 6 ngày); `start_at` không bắt buộc, có thì workload chia từ ngày đó |
| | Bảng công (`timesheet`) | timesheet.py | Lịch ca, chấm công, đơn từ, công tháng |
| | Nhân sự (`hrm`) | hrm.py | Hồ sơ, hợp đồng, tuyển dụng, đánh giá định kỳ |
| | Sự kiện (`events`) | events.py, event_frames.py, event_people.py, event_ideas.py, pos.py, pos_import.py, banner.py | 2 tab trên cùng (hàm vỏ `evk…`; địa chỉ `#events?tab=pos` / `banner` / `su-kien-lon`, `lap-lai` = Lặp lại với tab con đã chọn; đổi tab bằng `history.replaceState` như Tổng quan; nhớ tab đã chọn ở localStorage `crm-evk`, lần đầu mở Lặp lại nếu có `pos` / `banner`; người chỉ có một loại không thấy thanh tab thừa). **Lặp lại** — hoạt động làm đi làm lại: tab con Hỗ trợ khách (`pos`, bộ lọc sale ở thanh trên) và Chiến dịch banner (`banner`), mỗi tab con theo quyền trang riêng. **Sự Kiện Lớn** — sự kiện liên phòng ban (vd RCD, sự kiện Hàn Quốc), chỉ khi có `events`: màn Quy trình (flowchart các bước, cách làm, điều cần chú ý, việc), Timeline (mỗi việc một thanh từ ngày bắt đầu tới hạn, theo bước hoặc theo người), tổng quan, ngân sách, khách sau sự kiện, bài đăng. Bước và trường thông tin là dữ liệu của từng sự kiện (`events.steps`, `events.fields`, `events.info`), chép từ **khung mẫu** (`event_frames`, mỗi loại sự kiện một khung: bước, việc, lưu ý, trường cần điền) lúc tạo; sửa khung chỉ ảnh hưởng sự kiện tạo sau. `event_tasks.phase` là thứ tự bước trong `events.steps`; đổi bước phải qua `POST /api/events/{id}/setup` để việc đi theo. Lưu ý (`event_lessons`) gắn vào một việc, một bước (`step`) hoặc để chung, `level` 1 = quan trọng; tạo sự kiện mới thì chọn lưu ý của các sự kiện trước để mang sang đúng việc, đúng bước; lưu ý quan trọng của việc phải tích Đã làm (`done_by`, `done_at`) thì việc mới Xong được. **Góp ý** (`event_ideas.py`): ai xem được sự kiện thì góp ý ở từng bước (`event_ideas`); người điều phối chốt thành lưu ý hoặc bỏ ở danh sách Chờ chốt, gồm cả đề xuất đã duyệt ở Bài Học của sự kiện mà chưa đưa vào; LB AI chỉ đề xuất gộp ý, chỗ đặt, mức (`event_sugs`), chạy khi bấm, chung công tắc với Bài Học. Bước cuối: chọn lưu ý mang sang sự kiện sau (`event_lessons.keep`), sự kiện sau lấy theo lần lọc gần nhất. Ngày của việc (`start`, `off`) là số ngày so với ngày sự kiện nên tự dời khi đổi ngày. Người phụ trách là tài khoản (`owner_user`, `event_people.py`); tên gõ tay cũ giữ ở `owner`, chỉ tự gắn khi khớp đúng một người. Chuông: báo khi được giao việc; `events.remind` nhắc việc đến hạn hôm nay / ngày mai và việc trễ, mỗi hạn một lần (`told`), 8h–20h, link mở thẳng việc `#events?tab=su-kien-lon&ev=…&task=…` |
| | Hỗ trợ khách (`pos`, Sự kiện → Lặp lại) | pos.py, pos_import.py | Chi phí hỗ trợ khách và doanh số mua lại sau đó; số lần trong tháng tính vào KPI tổng hợp của người phụ trách. Lần hỗ trợ có chi phí (tạo từ 24/12/2026, không phải dòng nhập từ sheet cũ) tự tạo đề xuất nhóm **Chi phí hỗ trợ khách** (Kế toán bán hàng duyệt → sếp duyệt, `request.auto_submit`, cột `pos_support.rq_id`), luôn đứng tên người tạo lần hỗ trợ; nhóm này không tạo tay / không sửa ở trang Đề xuất (`request.AUTO_GROUPS`); bị trả lại thì sửa lần hỗ trợ là gửi lại, bị từ chối thì đổi chi phí là tạo đề xuất mới, đang chờ / đã duyệt thì khoá số tiền, xoá lần hỗ trợ thì rút đề xuất đang mở (đã duyệt thì chỉ quản lý xoá được); tên người phụ trách khớp sale mới tính KPI (lưu tên lạ thì CRM nhắc); KPI từ 01/2027 chỉ đếm lần không có chi phí, dòng nhập từ sheet cũ hoặc đã duyệt chi phí (chờ duyệt chưa tính, bị từ chối không tính). **Hạn theo dõi** (`pos.deadline`, `compute` trả `deadline`, `days_left`) = ô Hạn đạt; để trống = theo dõi đến khi đạt (`pos.DEFAULT_DAYS = None`; đặt số ngày thì hạn = ngày hỗ trợ + số ngày). Đề xuất chi phí duyệt xong (`request.decide` → `pos.on_approved`) → lần đó vào Việc cần làm của sale phụ trách (khối Hỗ trợ khách đang theo dõi); sự kiện live `postrack` chỉ gửi sale phụ trách (nút nhỏ "Có cập nhật mới" ở trang Công việc, không tự tải lại); sale phụ trách nhận chuông + thông báo đẩy (bản thử không đẩy) mở `#tasks` — khác người tạo: chuông "Hỗ trợ khách đã duyệt chi phí…"; chính là người tạo (hay gặp): chuông "DX-…: đã được chấp thuận" của đề xuất gộp vào đây, mở Việc cần làm thay vì trang Đề xuất (`request.decide` bỏ họ khỏi chuông `rq`; lỗi thì ghi nhật ký `request`, chuông cũ giữ nguyên). Lưu / xoá từ Việc cần làm không chuyển trang |
| | Chiến dịch banner (`banner`, Sự kiện → Lặp lại) | banner.py | Mỗi chiến dịch một tab, chia theo team như sheet cũ; sale ghi khách đã được gửi content (ảnh minh chứng — bấm dòng khách rồi Ctrl+V để dán ảnh chụp màn hình) và link bài khách đăng; sale thấy khách cả team, sửa khách mình phụ trách; trưởng nhóm sửa cả team; `manage` / `task_all` và tài khoản phạm vi Tất cả (vd Marketing) thấy, sửa mọi dòng; tạo / sửa / đóng chiến dịch cần `manage`, `task_all` hoặc `event_edit` (`banner.full` / `banner.manager`); số khách đã đăng (có link bài) trong tháng tính vào KPI tổng hợp theo sale của khách |
| | Ra mắt sản phẩm (`launch`) | launch.py | Lộ trình chuẩn bị ra mắt sản phẩm mới theo mốc D-90 … D (D = ngày ra mắt), bảng riêng, không dùng chung Sự kiện lớn. Mỗi lần ra mắt (`launches`: tên, ngày D, trạng thái Đang chạy / Đã ra mắt / Dừng, người điều phối, gán vai → tài khoản, `rev` chống ghi đè) có nhiều sản phẩm (`launch_products`) và việc (`launch_tasks`) chép từ **khung mẫu** (meta `launch_frame`, có `rev`; sửa khung chỉ ảnh hưởng lần tạo sau) theo **vai** — Thu mua (đầu mối) → Kinh doanh (người điều phối) → Quà tặng / Sếp (BGĐ) → Marketing; tài khoản mặc định của từng vai ở meta `launch_roles` (code chỉ có vai, tên người gán trên giao diện). Hạn lưu **tương đối** (`off`, `start`, `ms` = số ngày so với D) nên đổi ngày D thì mọi hạn dời theo, việc đã xong giữ nguyên. Loại việc: `task` (đánh xong), `remind` (mốc nhắc D-90 / D-75 — chỉ nhắc Thu mua chuẩn bị hồ sơ), `ms` (mốc, vd ngày ra mắt). Phụ thuộc (`deps`): việc trước chưa xong thì việc sau "đang chờ" (không chặn cứng, hỏi lại rồi ghi nhật ký); xong / bỏ qua → chuông bàn giao "Đã nhận bàn giao … — tới lượt bạn: …, hạn dd/mm" tới người làm việc vừa hết phải chờ. Tệp cần nộp theo từng sản phẩm (`need`; tệp chung cả lần đủ cho mọi sản phẩm): thiếu thì hỏi lại "Còn thiếu: … — vẫn đánh xong?". Tệp (`launch_files`): ảnh / PDF / Excel / Word ≤ 10 MB kiểm nội dung, mã riêng `lc.…` ở `files.DIR` (+ Postgres khi có) chỉ tải qua `/api/launch/{id}/file/{fid}` có kiểm phạm vi; tệp lớn / file thiết kế gốc dán link https; xoá mềm. Nhật ký + trao đổi ở `launch_log`. Trạng thái tính sẵn: xong / bỏ qua / trễ / sắp tới hạn (≤ 3 ngày) / đang chờ / chưa làm. **Nhắc** `launch.remind` (vòng `push.py`, 8h–20h, bản thử không chạy): xem đoạn "Các module nền khác". Việc của tôi ở Công việc › Việc cần làm (khối `launch` của `extras.inbox`, đếm việc ≤ 3 ngày / trễ không đang chờ, kể cả việc "CRM không nhắc") và đầu trang `#launch`; thẻ lần ra mắt ghi "N việc của bạn · M trễ / sắp tới hạn" (`mine_due`, cùng số với Việc của tôi); chuông mở `#launch?id=…&task=…`. Giao diện (hàm `lch…`, `state.lch`): danh sách thẻ + lọc trạng thái + hộp tạo (xem trước ngày từng mốc, cảnh báo việc có hạn đã qua, vai → tài khoản lấy mặc định); chi tiết 4 màn **Mindmap** (mặc định: gốc → mốc → việc, máy tính cây trái → phải tính sẵn toạ độ, ≤ 760px cây dọc mở / gập) · Lộ trình (`&v=lo-trinh`) · Sản phẩm & tệp (`&v=san-pham`) · Nhật ký (`&v=nhat-ky`); bấm việc → cửa sổ chi tiết; Khung mẫu + cài đặt vai ở `#launch?v=khung` (lưu kèm `rev`, 409 → tải lại khung). Cập nhật từ người khác chỉ hiện nút nhỏ "Có cập nhật mới" (`lchLive` lọc đúng lần đang xem). Menu có số việc ra mắt của mình trễ / sắp tới hạn (`lchCount` → `/api/launch/mine`, lúc vào CRM và khi có thay đổi khu `launch`); "Chỉ việc của tôi" lọc mindmap / lộ trình; ô thiếu tệp (cửa sổ việc và tab Sản phẩm & tệp cùng một quy tắc `lchLack`): đỏ "Còn thiếu" chỉ khi việc cần tệp còn ≤ 3 ngày / đã trễ, còn xa ghi "Cần nộp · hạn dd/mm", việc cần đã xong mà chưa có tệp ghi "Chưa có tệp", việc đã bỏ qua không đánh dấu; cửa sổ việc có bảng tệp nới tới 960px, cột chia đều, tên tệp co lại "…" (máy tính ≥ 1280px thấy đủ 3 loại tệp không cuộn ngang; ≤ 760px xếp dọc); Cài đặt vai: cột cố định, mọi ô chọn tài khoản cùng bề rộng; Sửa lần ra mắt: người không phải quản trị không có nút Xoá hẳn, có dòng gợi ý bấm Dừng. Tệp lưu tên theo đuôi thật (`launch._fname`), mỗi lần ra mắt tối đa 1 GB trên máy chủ kể cả tệp đã xoá (`MAX_LAUNCH_BYTES`, quá thì dán link Drive). Xoá trao đổi là xoá mềm (`comment_del`), nhật ký ghi "Xoá một lời trao đổi …" (`uncomment`) |
| | Quy trình (`workflow`) | workflow.py, wf_short.py, wf_merge.py, wf_base.py, base.py | 13 quy trình mặc định đang mở đúng như Base, 4 nhóm (Đơn hàng; Khách hàng và thưởng; Kho và mua hàng; Kế toán và nội bộ); cạnh tên là các phòng tham gia, tính từ người tạo và người làm các bước (`workflow.depts_of`), không ghi tay. Một quy trình phục vụ được nhiều loại phiếu: ô nhập kiểu Chọn từ danh sách có `split` thì mỗi bước chọn chạy cho loại nào (`only`); `wf_tickets.step` là vị trí trong đường đi riêng của phiếu (`workflow.steps_of`), không phải vị trí cột trên bảng. Ô nhập có thêm kiểu số tiền, ngày. `wf_merge.py` gộp quy trình trùng trên dữ liệu đang có, chạy một lần (meta `wf_gop_v1`): trả thưởng giữ 4 quy trình riêng như Base; quy trình cũ thêm chữ (cũ), không tạo phiếu mới, phiếu dở làm nốt rồi tự ẩn, xem lại ở nút Phiếu cũ; quy trình không có trên Base (`wf_merge.OFF`) cũng ẩn theo cách đó (`cfg.off`), hiện lại ở Quản lý. Mỗi quy trình có ba mục: Phiếu (mở ra thấy đầu tiên: bảng kéo thả song song Base Workflow hoặc danh sách; nút ? ở đầu cột hiện cách làm của bước), Hướng dẫn (`#workflow/board/<mã>/huong-dan`: sơ đồ tự vẽ từ các bước, mỗi phòng một hàng theo `workflow.step_depts`; nhân viên thấy hàng phòng mình tô màu và ai làm, người quản lý thấy số phiếu và số trễ; bấm bước hiện cách làm và xong thì chuyển cho ai; người thiết kế sửa cách làm và tên ngắn tại chỗ, phiếu đang chạy cũng hiện cách làm mới nhất; mỗi dòng cách làm gắn được ảnh, tối đa 8 ảnh một bước, lưu ở `pics` của bước, đổi ảnh không tạo phiên bản mới), Báo cáo; tên ngắn mặc định của bước, vai người làm và nhãn rẽ nhánh ở `wf_short.py`; ngăn chi tiết phiếu; Bài Học (`lessons*.py`: đợt góp bài và bài ngoài đợt; ý theo 3 nhóm, nháp tự lưu ở `lessons_form.py`; liên kết quy trình / bước, sự kiện, việc chung ở `lessons_link.py`, che tên theo quyền người xem; xử lý từng ý không cần LB AI ở `lessons_review.py`: duyệt, hỏi bổ sung (`ls_replies`), trùng, từ chối; trong bài thì chọn ý rồi bấm ở thanh cuối bài; ý đã xét thành lưu ý ở đúng bước hoặc đề nghị sửa / tạo quy trình chờ BA (`ls_proposals`, không tự sửa quy trình); BA tiếp nhận → làm → hoàn thành, hoãn hoặc từ chối, đóng đề nghị khác với đã áp dụng thực tế; người góp ý thấy kết quả và số ý được áp dụng ở `lessons_report.py`; số kết quả ở Báo cáo đợt lấy từ `lessons_review.results`; người quản lý đọc và xét ngay trong bài ở mục Bài gửi, BA có mục Đề nghị quy trình; `lessons_share.py`: Thư viện chung (`ls_shares`), Hữu ích (`ls_useful`), đưa ý vào giải pháp của sự kiện (`ls_to_event`, `event_lessons`, cần quyền sửa sự kiện), báo người góp một lần khi xét xong cả bài (`ls_told`); chỉ Đề xuất phải xét, Làm tốt / Chưa tốt để đọc (`lessons_form.READ`), bài không có đề xuất thì bấm Đã đọc; Bài gửi có bốn mục Tất cả · Chờ duyệt · Đã duyệt · Từ chối: Đã duyệt gộp ý của mọi người theo sự kiện / đợt, đề xuất nằm trên cùng (`lessons._groups`); Từ chối gồm bài bị từ chối hết và các ý bị từ chối lẻ, quản trị và người quản lý mọi phòng xoá được cả bài đã bị từ chối, khôi phục trong 30 ngày, `lessons_trash.py`, `ls_trash`). Mọi lệnh sửa phiếu phải gửi `rev`, ghi qua `_tx` / `_update`: hai người cùng thao tác thì chỉ một người được nhận |
| | Đào tạo (`training`) | training.py | Tài liệu học theo khoá (`training_courses` → `training_items`, thứ tự đổi bằng ↑ ↓, chuyển tài liệu sang khoá khác): video / âm thanh / PDF / Word / Excel / PowerPoint / ảnh / tệp nén tải lên máy chủ (tối đa 2 GB / tệp, đuôi khác như exe, html, svg bị chặn), hoặc link ngoài (chỉ http / https). Ai có trang cũng xem và tải về; tạo khoá, đăng / sửa / xoá cần `training_manage` (kiểm ở máy chủ). **Tải lên từng khúc 8 MB**: `PUT /api/training/upload` (bắt đầu, kiểm loại / cỡ / chỗ trống: ổ phải còn ≥ cỡ tệp + 2 GB, trừ phần các lượt đang dở) → `PUT /api/training/upload/{uid}?offset=` (thân thô, ghi thẳng vào `<uid>.part` bằng `request.stream()` — không qua `/tmp`, không cần python-multipart; lệch offset → 409 kèm `received`; 30 giây không thêm byte → 408) → `POST …/finish` (đủ cỡ thì đổi tên + tạo tài liệu); huỷ `DELETE …/{uid}`; lượt bỏ dở quá 24 giờ tự dọn lúc có lượt mới. Bắt đầu / khúc / huỷ dùng PUT / DELETE để không sinh sự kiện live và lần sao lưu cho mỗi khúc. **Xem / tải** `GET /api/training/file/{id}` (+HEAD): `FileResponse` của Starlette có Range 206 (tua video, iPhone phát được), lớp `_Media` ngừng đọc tệp khi người xem ngắt; chỉ video / âm thanh / PDF / ảnh png·jpg·gif·webp mở xem ngay, loại khác luôn tải về; `?dl=1` tải về với tên gốc (`filename*` UTF-8); `nosniff`. Giao diện: `#training` / `#training?k=ID` (mở khoá bằng `history.pushState`), hàng đợi tải lên vẫn chạy khi chuyển trang, đang tải thì chặn tải lại trang (`state.dtUp` trong `appCanReload`, `beforeunload`). Trợ lý ảo đọc qua `crm_view` trang `dao_tao` |
| | Đề xuất (`request`) | request.py, request_pay.py | Đề xuất theo mẫu và chuỗi duyệt; mẫu có nháp / phiên bản, đề xuất giữ bản chụp lúc gửi; danh mục tài khoản nguồn chi và quy tắc VAT / ngưỡng bật riêng từng mẫu |
| Mạng xã hội | Zalo sale (`zalo`) | zalo.py | Nick Zalo công ty cấp cho sale (máy Zalo ẩn, mục 4). Tab **Theo sale** (`/api/zalo?from&to`): nick + trạng thái kết nối, to-do ⚡ tự đếm (khách 1-1 sale tự nhắn, số nhóm cộng đồng khác nhau đã nhắn, bạn mới, khách đã gọi Zalo) so KPI, lượt khách đúng hạn / chậm / chờ / thiếu dữ liệu, % đúng hạn, khách đang chờ quá hạn ngay lúc này · **Trả lời chậm** (`/api/zalo/turns`, miễn có lý do `/api/zalo/exempt`) · **Tin nhắn** (hội thoại + tin lấy từ máy Zalo lúc xem; `/api/zalo/convs` lọc ở máy chủ: loại Khách chat riêng (mặc định) / Nhóm (nhóm khách lên trước) / Tất cả, thẻ Zalo chỉ xem / ẩn, tìm không dấu, số chưa đọc theo loại / thẻ; danh sách giữ 20 giây, thẻ 2 phút; `/api/zalo/labels?refresh=1` = ↻ Lấy thẻ mới; bộ lọc nhớ theo người xem ở localStorage) · **Nick Zalo** (ghép nick ↔ tài khoản CRM, gợi ý theo SĐT hồ sơ nhân sự / tên nick nhưng không tự áp; quét QR nick mới / quét lại: `POST /api/zalo/qr` — quét lại gửi `force` thay phiên đang chạy; hộp QR hỏi lại `GET /api/zalo/qr/{id}` 2,5 giây một lần khi còn mở tới khi xong (`done`), câu trạng thái tiếng Việt; Zalo vừa quét là nick khác (`wrong_account`) / không phải Zalo đang gắn (`different_account` — quản lý bấm "Đổi nick sang Zalo này" thì gửi `allowAccountChange`); nick mới gộp vào nick cũ cùng Zalo thì bỏ dòng chỗ trống; **Sửa ngoại lệ** — nhóm khách tính trả lời của nick, xem mục 8) · **⚙ Cài đặt** (quản trị: địa chỉ, khoá, cách tính `zl_cfg`, ba bộ thẻ phân loại Zalo — nhóm khách / nhóm cộng đồng / nội bộ). Vòng nền `zalo.start` (không chạy ở bản thử; bấm Lấy số ngay vẫn được vì chỉ đọc). Trợ lý đọc `zalo_sale` (không có nội dung tin) |
| | Đăng bài (`dangbai`) | dangbai.py, zalo.py | AI soạn bài fanpage công ty và bài nhóm Facebook của sale; nơi đăng thêm **Nhóm Zalo** (`fbp_posts.zl_*`: nick + các nhóm lấy từ máy Zalo): bài đã duyệt tới giờ CRM gửi `POST /groups/post` bằng khoá gửi (luồng riêng `dangbai-zalo`, `zalo.post_due` — không làm trễ đăng fanpage; bản thử không gửi; giới hạn lượt / nick / ngày, nhóm / lượt, khoảng cách hai lượt; quá giờ 3 tiếng không đăng bù; kết quả từng nhóm, gửi lại nhóm lỗi; không bao giờ đăng trang cá nhân). Ảnh tải lên CRM (`/api/files/…`) gửi kèm nội dung (`images`), ảnh https gửi link. Mỗi lượt kèm `externalRef` (`fbp_posts.zl_ref`): chưa rõ máy Zalo đã đăng chưa (hết giờ chờ) thì giữ mã, gửi lại máy Zalo trả kết quả cũ (409 `duplicate`) — không đăng trùng; máy Zalo từ chối hẳn (nick mất kết nối, đủ lượt, nhóm lạ) không tính lượt; bận (`busy` / `engine_busy` / `too_soon`) thì để lượt sau; bài kẹt "đang gửi" (máy chủ khởi động lại) → lỗi "không rõ đã gửi xong chưa" (`zalo.reset_sending`). Mã lỗi máy Zalo → câu tiếng Việt (`zalo.ERR_VI`). **16h** (meta `fbp_cfg.draft_hour`) vòng nền `dangbai.start` soạn nháp cho **ngày mai** theo giờ đăng của từng page (`fbp_pages.slots`) và từng người đăng bài nhóm (`fbp_people.slots`), báo người duyệt (chuông + thông báo đẩy, khu vực `dangbai`). Chọn hàng: `products` đang bán (bỏ hàng tặng `reports.is_gift`), hợp từ khoá page / người, còn tồn (hết tồn chỉ đăng khi có nhãn), không lặp ở cùng nơi trong 7 ngày, ưu tiên nhãn; nhãn tự suy từ nhãn hiệu KiotViet qua `reports.cat_map` (độc quyền mới / cũ, tồn lâu – cận date), lô còn hạn < 6 tháng (`product_batches`), top 30 bán chạy 30 ngày; nhãn thêm + ghi chú bán hàng + tắt đăng ở `fbp_products`; ảnh từ cột `products.images` (đồng bộ từ KiotViet). AI: `ai.structured` (khoá / model của trợ lý ảo), lỗi hoặc chưa có khoá → bài mẫu. **Duyệt**: bài nhóm → trưởng nhóm cùng team (bảng Xếp team, trừ chính mình) hoặc quyền `manage`; bài page → quản trị / `manage` / người có tên trong `fbp_pages.approvers`. Bài **fanpage** đã duyệt tới giờ CRM đăng qua Graph API (`_fb`, bản thử không gọi; quá giờ > 3 tiếng thì báo lỗi, không đăng bù); bài **nhóm** tới giờ nhắc sale, sale tự đăng rồi dán link (Meta không cho API đăng nhóm / trang cá nhân — không làm cookie / giả lập). Kết nối Facebook (App ID + Secret + token người dùng → token page không hết hạn, lưu `fbp_pages.token`, meta `fbp_app` / `fbp_user_token`) chỉ quản trị. Tab: Lịch đăng · Bài của tôi · Thống kê · Sản phẩm · Cài đặt. Trợ lý đọc `lich_dang_bai`, `thong_ke_dang_bai` |
| Kho & hàng hoá | Kho (`pack`) | kho.py | Tồn theo kho, quét mã đóng hàng / giao vận chuyển |
| | Hàng nhanh / chậm (`products`) | reports.py | Bán nhanh/chậm, hàng độc quyền mới/cũ, cận date, tồn lâu. Tab **Tỉ trọng hàng hoá** (`reports.product_mix`, `/api/report/products/mix`, giao diện `mx…`, trạng thái `state.mx`): 5 biểu đồ tròn — tổng hàng hoá theo 4 nhóm cố định (ĐQ mới / ĐQ cũ / thông thường / tồn lâu – cận date), ĐQ mới · ĐQ cũ, ĐQ mới theo thương hiệu, ĐQ cũ theo thương hiệu, hàng thông thường top 10 mã + "Hàng khác"; bấm lát / tên thẻ mở khung **Chi tiết** đi sâu (tổng → nhóm → thương hiệu → mã; nút nào quá 10 con thì 10 lát lớn nhất + lát "Khác" bấm tiếp được; bảng luôn đủ mọi dòng), đổi Doanh thu ↔ Số lượng vẽ lại tại chỗ, đổi ngày / lọc giữ nhánh đang xem nếu còn; kết luận nhanh, ▲▼ điểm so kỳ trước cùng số ngày; lọc khách sale / khách sếp như tab Hàng độc quyền. Màu nhóm theo token, màu thương hiệu cố định từng thương hiệu (bản sáng / tối, đã kiểm bằng validator của skill dataviz), mã hàng = dải một màu của cha |
| | Hàng tặng (`gifts`, tab trong Hàng hoá) | gifts.py, gift_rules.py, gifts_core.py, gift_manual.py | Theo dõi quà có tặng đúng theo sản phẩm không — **chỉ theo dõi, không tính thưởng / phạt**; làm thay phần kế toán gõ tay ở từng tab ngày của file theo dõi hàng tặng (cột KD lên đơn, Ghi chú, KM). Dòng 0 đồng trên hoá đơn KiotViet = hàng tặng (`gifts_core.load_groups`: HĐ chỉ có quà gộp với HĐ cùng khách cùng ngày, gộp theo ghi chú KiotViet "GỘP CÙNG HDx", đơn sửa `.01` chấm theo luật ngày đơn gốc, trừ hàng trả); luật đọc từ 2 tab của file "HÀNG HÓA & CHÍNH SÁCH BÁN HÀNG" (`gift_rules`: link dán ở ⚙ — meta `gift_sheet_id`, cài đặt `gift_cfg`, service account chỉ cần quyền Xem; ô trống = như dòng trên; tỉ lệ "mua N tặng M"; có phiên bản `valid_from` / `valid_to` vì sheet xoá thẳng chương trình đã hết; tự đọc mỗi giờ 7h–21h nhưng không áp khi sheet mất tab / hơn 30% dòng biến mất, nút **Đọc lại sheet** tối đa 1 lần / phút; trạng thái lần đọc ở meta `gift_rules_sync`), kế toán sửa tay dòng luật (`gift_fixes`). Chấm `gifts_core.check`: Đúng / Tặng thừa / Sai quà / Hết chương trình / Chưa có chương trình / Cần xem. `/api/gifts/day`: **Theo mã hàng** (mỗi mã quà một dòng như tab ngày: SL tặng / trả, KD lên đơn, ghi chú "KD … lên đơn … mua … tặng … (CT mua N tặng M)", KM, thuộc quà của hàng nào, kết quả + ghi chú CRM riêng), **Theo hoá đơn** (mỗi mã quà của một HĐ một dòng: ghi chú, KM, kết quả); `/api/gifts/rules` (Luật tặng, tồn quà, mã tương đương, thay đổi gần đây — `POST /rules/alias`, `POST /rules/backdate`); Excel đúng cột tab ngày + cột Kết quả CRM. Kết quả tính lại mỗi lần xem, không lưu; quản lý dữ liệu sửa luật / cài đặt, người khác xem theo phạm vi người bán. **Sửa tay / thêm tay / ẩn dòng** (`gift_manual.py`, bảng `gift_manual`, `POST /api/gifts/manual`, ô tìm mã `GET /api/gifts/products`) — để kế toán bỏ hẳn file theo dõi: kế toán / BGĐ / quản trị (quyền `manage`, máy chủ kiểm, người khác 403) bấm ✎ sửa dòng ở **cả hai bảng** (Theo mã hàng: SL tặng, KD lên đơn, ghi chú, KM, kết quả của mã quà cả ngày; Theo hoá đơn: KD, ghi chú, KM, kết quả của mã quà trên một HĐ), "Trả về CRM tự điền", **＋ Thêm dòng** (mã hàng KiotViet, SL, KD, HĐ tuỳ chọn, ghi chú, KM — không chọn thì CRM tự chọn theo file luật — kết quả), **Không phải quà** (ẩn dòng; mục gập "Dòng đã ẩn" có Bỏ ẩn). KM chỉ nhận đúng chữ ô chọn (`KM_VN`). Dòng có nhãn "sửa tay" (ai, lúc nào, lý do, giá trị CRM tự điền; CRM tính lại khác lúc sửa → "xem lại") / "thêm tay"; trang, Excel (cột Kết quả CRM thêm "· sửa tay: lý do") và trợ lý cùng một số |
| | Đối chiếu VAT (`vat`, tab trong Hàng hoá) | vat.py | Hàng có VAT (sổ kế toán MISA) so với hàng thực tế KiotViet theo từng kỳ — mặc định cho Kế toán, BGĐ (bước nâng cấp `vat_page_v1`). CRM không nối thẳng MISA: kế toán tải file **Tổng hợp tồn kho** MISA (.xlsx, kỳ đọc từ dòng "Từ ngày … đến ngày …"; tải lại cùng kỳ thì thay) — bảng `vat_files` / `vat_rows`. Tồn KiotViet cuối kỳ: file **Xuất nhập tồn** KiotViet có cùng ngày cuối (tải lên, `src=kiot`) → bản CRM tự lưu ngày đó (`kv_stock_daily`, ghi ở mỗi lượt đồng bộ hàng hoá, `sync.py`) → tồn hiện tại nếu kỳ chưa kết thúc → **ước tính**: tính ngược từ bản tự lưu gần nhất sau ngày đó / tồn hiện tại (+ bán − khách trả − phiếu nhập hàng + phiếu trả hàng nhập; phiếu lấy từ KiotViet vào `kv_moves` ở lượt đồng bộ nặng và ngay khi tải file MISA kỳ cũ — chỉ đọc; API KiotViet không có kiểm kho / xuất huỷ nên chưa tính, mã tính ra âm lấy 0; dịch vụ `products.kind = 3` không có tồn); trang ghi "ước tính". Chưa lấy kịp phiếu nhập thì phần tồn tạm trống, phần bán vẫn tính. Bán KiotViet = hoá đơn hoàn thành − hàng trả (gồm dòng 0 đồng). Ghép mã MISA → KiotViet: ghép tay (`vat_map`: mã KiotViet, quy đổi 1 đơn vị KiotViet = N đơn vị MISA, bỏ qua) → trùng mã → bỏ đuôi MISA (`_ vat cũ`, `_cũ`, `.1`); chưa đặt quy đổi thì đoán từ tên KiotViet "(10M/Set)" khi ĐVT MISA là miếng / cái / ống. Mỗi mã: bán có VAT = min(bán Kiot, xuất MISA), tồn có VAT = min(tồn Kiot, tồn MISA), không VAT = phần KiotViet vượt MISA, MISA dư = phần MISA vượt KiotViet; 100% = tổng bán / tồn KiotViet (không tính nhóm / mã loại ra ở meta `vat_cfg`, mặc định nhóm Tem Phụ, trừ khi MISA có mã đó). Nhóm mã: còn cả hai / Kiot còn – MISA hết VAT / không có trên MISA / MISA còn – Kiot hết / hết cả hai / mã MISA chưa ghép; cờ: hàng XVAT (= bắt buộc xuất VAT) bán không VAT / còn hàng mà MISA hết VAT, hàng ghi "(VAT)" còn hàng mà MISA hết VAT, nghi lệch đơn vị (xuất MISA ≥ 3× bán Kiot), quy đổi CRM đoán. Trang: kết luận nhanh, mỗi thẻ bán / tồn có 2 vòng tròn cùng 100% KiotViet — theo MISA (có – không VAT) và theo nhãn tên (XVAT + (VAT) = phải có VAT, không ghi = không VAT), kèm dòng so "phải có VAT theo nhãn" với "đã xuất VAT theo MISA" (`totals.s_must`, `s_must_novat`, `t_must`) — đổi Số lượng ↔ Giá trị: bán = doanh thu chia theo tỉ lệ có / không VAT của mã, tồn = số lượng × giá vốn KiotViet), khung **Phần không VAT nằm ở đâu** (theo lý do: không có trên MISA / có trên MISA nhưng kỳ này không xuất hoá đơn / xuất ít hơn bán — tồn: không có trên MISA / MISA hết VAT / KiotViet nhiều hơn MISA; theo nhãn tên; 8 nhóm hàng và 10 mã lớn nhất; bấm lát / dòng lọc bảng từng mã — tính ở trình duyệt từ `rows`, không thêm API), ô nhóm bấm để lọc, bảng tỉ lệ qua các kỳ (▲▼ điểm so kỳ trước), bảng theo nhãn tên, bảng từng mã (bấm mã MISA để ghép tay), Excel. API `/api/vat/*`: `files`, `report?file=`, `export` (quyền `export`); `upload`, `files/{id}` DELETE, `map`, `cfg` (quyền `manage`) |
| | Hành trình đơn (`journey`) | reports.py | Đặt hàng → hoá đơn → giao hàng, ghép Base |
| Hệ thống | Công cụ ngoại vi (`tools`) | tools.py, rooms.py | Công cụ nhỏ nhúng vào CRM, đặt phòng họp |
| | Cài đặt (`settings`) | main.py, main_auth.py | Người dùng, vai trò, gộp tên sale, ánh xạ nhãn hàng, Google Sheet, trợ lý ảo… |

Các module nền khác: `live.py` (cập nhật tức thì qua Server-Sent Events — giao diện **không bao giờ tự tải lại / vẽ lại cả trang** khi
người dùng đang làm: có bản mới (deploy) hay đồng bộ KiotViet xong thì chỉ hiện nút nhỏ ở góc — `verChip` "CRM có bản mới", `kvFresh`
"Có số liệu KiotViet mới"; bấm là cập nhật tại chỗ giữ vị trí cuộn. Bản mới tự nạp ở lần chuyển sang trang khác (giữ bộ lọc ngày / sale);
chỉ trang xem số `LIVE_AUTO` (Tổng quan, Bảng doanh số — hay để trên màn hình treo tường) tự áp dụng khi không ai đụng tới ≥ 10 phút;
không bao giờ tự áp dụng khi đang mở bảng nhập, đã gõ / tích gì trong trang, còn ghi chú phiếu chưa gửi / ảnh đang tải — `liveTick`.
"Có số liệu KiotViet mới" chỉ hiện khi số thật sự đổi: `sync._fingerprint` so dấu hoá đơn / đơn / trả hàng / công nợ / phiếu thu), `notify.py` (hồ sơ cá nhân — ảnh đại diện, liên hệ — và
chuông thông báo ở góc trên bên phải: mọi sự kiện `live.emit` có người nhận cụ thể được ghi vào bảng `notifications`; đặt phòng họp báo
HCNS, giao việc / nhắc nợ báo người nhận), `push.py` (thông báo đẩy Web Push ra máy tính / điện thoại kể cả khi không mở CRM: mọi
thông báo ghi vào chuông được đẩy tới thiết bị đã bật của người nhận — bảng `push_subs`, khoá VAPID tự sinh ở meta `push_vapid`,
service worker `/sw.js`, manifest `/manifest.webmanifest` để thêm vào màn hình chính (iPhone cần); bật ở menu ảnh đại diện → "Thông báo
trên máy này"; 8h sáng thứ Hai – thứ Bảy ai có việc cần làm nhận một thông báo tóm tắt; bản thử không gửi; cùng vòng 5 phút còn gọi
`events.remind`, `lessons.remind` và `launch.remind` — Ra mắt sản phẩm, 8h–20h giờ VN, mỗi người một tin mỗi lần ra mắt: việc chưa xong không
đang chờ báo người làm khi còn 3 ngày (`soon:<hạn>`) và đúng ngày hạn (`today:<hạn>`); trễ thì mỗi ngày một lần (`late:<hạn>:<ngày>`) báo người
làm + người điều phối + tài khoản vai BGĐ của lần đó (trùng người thì một tin; việc chặn việc khác ghi "đang làm chậm N việc sau"); mốc nhắc
D-90 / D-75 báo vai Thu mua đúng ngày một lần, không gửi bù; việc có hạn đã qua ngay lúc tạo / đổi ngày D thì `told = old:<hạn>` — vẫn hiện trễ
nhưng không nhắc trễ (đặt hạn mới thì nhắc lại theo hạn mới) — đổi ngày D: chỉ việc MỚI thành quá hạn vì đổi ngày mới thôi nhắc; việc đã trễ
từ trước vẫn nhắc trễ (dấu `late:` dời theo hạn mới, đổi người / vai / hạn trong ngày không nhắc trễ lần hai), việc vốn không nhắc vẫn không
nhắc; việc "CRM không nhắc" vẫn là việc trễ phải xử lý: đếm vào số Việc cần làm / Việc của tôi / số trên menu / thẻ lần ra mắt như việc trễ
khác (`launch._due`, xếp chung theo hạn), chỉ không có tin nhắc trễ và bản tin 8h không kể (`my_tasks` trả `quiet`, `push.brief_count` trừ ra;
chỉ còn việc đó thì không gửi bản tin); mốc nhắc đúng ngày mà tạo / đổi sau 20h
thì gửi ngay lúc đó (`remind:<hạn>`), người nhận = người phụ trách → tài khoản vai → người điều phối (người không mở được trang thì bỏ qua);
bàn giao cả khi việc trước bị bỏ khỏi lần ra mắt, ghi "đã trễ hạn" và "lưu ý: đánh xong khi còn thiếu tệp"; mở lại việc → báo người làm việc
sau phải chờ lại; lần Đã ra mắt / Dừng không nhắc; dấu `told` theo ngày hạn nên đổi D / đổi hạn nhắc lại đúng), `files.py` (ảnh / PDF tải lên, lưu Postgres),
`excel.py` (xuất Excel), `ai*.py` (trợ lý ảo, mục 10).

## 8. Quy tắc tính số quan trọng

- **Doanh thu** = hoá đơn **hoàn thành** (`invoices.status = 1`), tiền hàng `COALESCE(net_total, total)`. Hàng trả: Bảng doanh số
  (và KPI doanh số từ 01/2027) chỉ trừ hàng trả của khách sếp — khách sale tính gộp như bảng kế toán; KPI doanh số tháng 12/2026 trở
  về trước không trừ hàng trả. Đơn sửa trên KiotViet = huỷ đơn cũ + đơn mới đuôi `.01`.
- **Sale hiệu lực của khách** = `COALESCE(sale_manual, sale_name, '(Chưa gán)')` (`reports.sale_expr`). Meta `sale_map` gộp /
  ẩn tên sale (sale nghỉ chuyển khách sang người khác; tên ẩn về "(Chưa gán)").
- **Data khách mới** (`lead_data.py`, tính lúc đọc): khớp khách KiotViet theo mã KH, không có thì 9 số cuối SĐT (ưu tiên khách đang mở;
  lưu `customer_id`, dòng chưa khớp được khớp lại mỗi lần đọc — khách tạo trên KiotViet sau khi nhận data; `customer_id = 0` = kế toán bỏ
  khớp tay). **Đã lấy hàng** = có hoá đơn hoàn thành > 0đ của khách đó **từ ngày nhận** trở đi (đè trạng thái sale chọn, nhãn "tự khớp
  KiotViet"); **giá trị** = tổng tiền hàng các hoá đơn đó tới nay, trừ hàng trả của chính các hoá đơn; một khách có nhiều dòng data thì mỗi
  hoá đơn tính cho dòng có ngày nhận gần nhất trước hoá đơn (xét mọi dòng của khách, báo cáo không cộng trùng). Không khớp / chưa có đơn:
  theo trạng thái + giá trị sale nhập. Báo cáo (kỳ theo ngày nhận, đúng phạm vi xem): **đã phân bổ** = đã có sale nhận; % ra đơn / tổng =
  đã lấy hàng ÷ tổng data; % ra đơn / đã phân = đã lấy hàng của data đã có sale ÷ đã phân bổ; chưa cập nhật = tổng − đã lấy − chưa lấy;
  % nhận data của sale = data sale nhận ÷ tổng đã phân bổ. Giai đoạn (ô lọc + Việc cần làm): đã lấy hàng → không có sale: chờ giao sale (có
  team) / chưa chia → còn lại theo trạng thái. Giao sale khác → về chưa liên hệ (trừ đã lấy hàng); đổi team mà sale đang giữ thuộc team khác →
  bỏ sale. Gộp tên sale (`sale_map`) đổi luôn `lead_data.sale`; đổi tên team ở Xếp team thì **không** đổi `lead_data.team`.
- **Doanh số tính cho ai** (`report_basis`, chọn ở Xếp team → cách tính): theo sale phụ trách khách (`customer` — mặc định khi chưa
  đặt), theo người bán trên hoá đơn (`invoice`), hoặc "như kế toán" (`accounting`: khách sale theo người bán, khách sếp theo sale phụ
  trách); khách của tên dùng chung (`split_sales`, mặc định "Kế toán bán hàng") và đơn của người bán trong `seller_rules` tính cho người
  bán. Bảng doanh số và KPI sale từ 01/2027 dùng chung một hàm (`reports.board_totals`) nên luôn ra cùng số.
- **Hàng độc quyền**: nhóm "độc quyền mới / cũ" theo **nhãn hiệu mã hàng trên KiotViet** (ánh xạ meta `cat_map`); thương hiệu
  (KRLAB, NGHỆ 365, DERMAXILIC, EUNDAN VTM C…) nhận từ tên hàng (`reports.EXCL_BRANDS`); hàng tặng không tính.
- **Tỉ trọng hàng hoá** (`reports.product_mix`): nhóm của từng dòng hoá đơn = `cat_map` theo nhãn hiệu của dòng (không có thì của mã;
  nhãn lạ → hàng thông thường), thương hiệu theo tên hàng chỉ trong hai nhóm độc quyền (giữ theo nhãn từng mã — Krlab có cả ở ĐQ mới
  lẫn ĐQ cũ), **không** áp thiết lập ẩn / đổi nhóm thương hiệu của Khách mục tiêu. Doanh thu = tiền các dòng > 0đ trên hoá đơn hoàn
  thành, chưa trừ hàng trả; số lượng cũng chỉ tính các dòng đó (quà 0đ không tính) — doanh thu nhóm / thương hiệu khớp tab Hàng độc
  quyền (tab đó cộng thêm vài dòng tiền âm hiếm gặp), số lượng thấp hơn tab đó đúng bằng số quà 0đ. Tỉ trọng = phần ÷ tổng mức cha;
  "điểm" = tỉ trọng kỳ này − kỳ trước (`_period`); lát "Khác" / "Hàng khác" không có ▲▼ (10 lát lớn chọn theo kỳ này nên phần còn lại
  gần như luôn "giảm"), kỳ này tổng 0 thì không chia tỉ trọng. Dòng hoá đơn thiếu mã KiotViet (`product_id`) tách theo mã hàng.
- **Công nợ**: tuổi nợ tính tiền trả cho hoá đơn cũ trước; quá hạn khi quá số ngày được nợ (hạn chung hoặc hạn riêng của
  khách); hạn mức tiền từng khách ở bảng `debt_terms`.
  - Chia nợ theo **số ngày quá hạn** (late = tuổi HĐ − hạn nợ của khách): `ok` (≤ 0, trong hạn) · `o30` (1–30) · `o90` (31–90) · `o90p`
    (trên 90 ngày; cả phần nợ có từ trước dữ liệu CRM — `older`, số tiền `older_amt`). `/api/debts` tính tới hôm nay trên nợ hiện tại
    (ok + o30 + o90 + o90p = nợ; o30 + o90 + o90p = `overdue`), cùng cách với `_debt_by_month` (khối tỉ lệ / Tổng quan) nên phần quá
    hạn tháng này khớp `/api/debts/ratio`. `due_soon` = phần chưa quá hạn đến hạn trong 7 ngày tới (−7 ≤ late ≤ 0, late 0 = đến hạn hôm
    nay; `reports.DEBT_SOON`), `next_due` = ngày đến hạn gần nhất của phần chưa quá hạn. `b0…b3` (tuổi theo ngày HĐ) chỉ còn cho Excel /
    Google Sheet. `prepaid_rows` = khách trả trước (không SĐT, lọc theo phạm vi, tối đa 2000). Cửa sổ một khách (`debt_detail`) chỉ tính
    khách đó (`debt_aging(cid=)`), trả thêm ok / o30 / o90 / o90p.
  - `/api/debts/ratio?full=1` (bảng Team → sale): giữ cả sale tháng trước còn nợ nay hết nợ (Σ `prev_debt` các team = `prev_total.debt`);
    dòng sale / team thêm `kind` (team · skip = team Kế toán / Khác · none = chưa xếp team · rest = chưa gán sale), `over_n` /
    `prev_over_n`, `prev_ok…prev_o90p`, nhãn `status` + `why` (`reports.debt_trend`): **bad** Nợ xấu đi = nợ quá hạn hoặc phần trên 90
    ngày tăng, **good** Nợ tốt lên = nợ quá hạn giảm và phần trên 90 ngày không tăng, **flat** Giữ mức, **na** chưa có tháng trước — lệch
    từ 5% và 5 triệu (`DEBT_TREND`, bằng `dash.TH`; cả phạm vi `total_status` / `total_why` 10 triệu khi xem cả công ty); skip / rest không
    chấm. Teams xếp theo `team_order` (cùng câu SQL với Chia khách). Không có `full` thì trả y như cũ (Tổng quan dùng).
  - `/api/debts/ratio/customers?all=1`: mọi khách trong phạm vi người xem (số cuối tháng, dùng khi xem tháng cũ); thiếu cả sale lẫn all → 400.
    `/api/debts/remind?lite=1`: chỉ trạng thái `{on, from, started, can_edit, last}`, không tính công nợ cả công ty (`plan()`).
- **Nhắc công nợ tự động** (`debt_remind.py`): khách có nợ quá hạn (`debt_aging`: overdue > 0) → việc "Nhắc công nợ: <khách>" (loại `debt`,
  hạn hôm nay, ưu tiên cao nếu đã ngừng mua > 60 ngày, `created_by` = "CRM tự động", khoá `debt:<id>:<YYYY-MM>` như nút "+ Nhắc nợ").
  Người nhận = sale hiệu lực nếu trùng tên sale / tên hiển thị (không phân biệt hoa thường, khoảng trắng thừa) của một tài khoản CRM đang mở có trang Công việc;
  không trùng ("(Chưa gán)", sale đã khoá tài khoản, tên người bán KiotViet không có tài khoản, tài khoản không có trang Công việc) → người
  nhận mặc định, chưa chọn thì không tạo. Việc CRM tạo mà người nhận đã đổi, và việc khoá `debt:` giao cho tên không ai thấy (vd nút "+ Nhắc nợ"
  giao cho tên người bán KiotViet) → tự chuyển sang người nhận hiện tại. Mặc định bắt đầu từ 25/12/2026 (đổi được ở khối cài đặt).
  Mỗi khách tối đa 1 việc nhắc công nợ đang mở (khoá `debt:` tháng nào cũng vậy, hoặc việc loại Nhắc công nợ gắn khách); mỗi tháng tối đa
  1 việc — đã xong / huỷ trong tháng thì tháng sau mới nhắc lại. Tự đóng (status `done`, result "CRM tự đóng: …"): việc CRM tạo khi khách
  hết nợ quá hạn; việc người tạo có khoá `debt:` chỉ khi khách đã trả hết nợ; việc không có khoá để người làm tự đóng. Trước ngày bắt đầu
  hoặc khi tắt: không tạo, không đóng. Không gửi Zalo / thông báo đẩy mới (bản tin 8h sẵn có tự đếm việc). Gợi ý "Công nợ quá hạn" ở trang
  Công việc coi khách đã có việc theo cùng quy tắc.
- **Chấm công nợ** (`debt_score.py`, tab Chấm công nợ của trang Công nợ — phạt sale theo nợ quá hạn của khách; số mặc định, kế toán đổi ở
  ⚙ — meta `debt_score_cfg`): 2 đợt / tháng — Lần 1 mốc ngày 15, Lần 2 mốc ngày cuối tháng (mã đợt `YYYY-MM-1` / `YYYY-MM-2`); mốc = 23:59 giờ
  Việt Nam, đếm ngày lịch, không dời khi trùng cuối tuần / lễ. **Nợ tại mốc** = `reports.debt_at(mốc)`: nợ hiện tại − hoá đơn hoàn thành sau
  mốc + trả hàng sau mốc + phiếu thu sau mốc (cùng cách "Còn nợ cuối tháng" của tab Công nợ — Lần 2 khớp đúng số đó). **Ân hạn** 7 ngày: phiếu
  thu (sổ quỹ, status 0, cộng trừ phiếu chi trả khách, không âm) và phiếu trả hàng không huỷ có ngày trong (mốc, mốc + 7] được trừ → "Thanh
  toán trong ân hạn"; hoá đơn mới sau mốc không cộng, tiền về sau ân hạn không trừ. **Nợ thực tế** = nợ tại mốc − thanh toán trong ân hạn −
  điều chỉnh tay (kế toán: tiền đã nhận chưa lên KiotViet, có ghi chú); ≤ 0 → không phạt. **Ngày HĐ gần nhất** = hoá đơn hoàn thành
  `total > 0` mới nhất tới hết ngày mốc (hoá đơn 0đ không làm mới hạn); **hạn trả** = ngày đó + số ngày được nợ; **số ngày quá hạn** = mốc −
  hạn trả (≤ 0 = chưa quá hạn; mỗi đợt đếm lại); không có hoá đơn nào trong dữ liệu CRM → số ngày tối thiểu tính từ ngày đầu lịch sử
  (`reports.history_start`). Số ngày được nợ = `debt_terms.pen_days` (**cột riêng cho chấm phạt** — `days` vẫn là hạn nợ của tab Công nợ /
  Nhắc công nợ / KPI), hạn mức = `debt_terms.limit_amount` (đồng); chưa có số ngày → 0 ngày, chưa có hạn mức (trống / 0) → hạn mức 0 (cả nợ
  thực tế bị tính) — cả hai vào danh sách kiểm. **Số tiền quá hạn** = max(0, nợ thực tế − hạn mức); chỉ phạt khi số ngày quá hạn > 0 VÀ số
  tiền quá hạn > 0. **Mức**: 1–5 ngày 5%, 6–15 ngày 8%, 16–30 ngày 15% → tiền phạt = số tiền quá hạn × % ÷ 30 × số ngày quá hạn, làm tròn
  nửa lên tới đồng từng dòng (tính phân số đúng; tổng = cộng các dòng đã làm tròn); từ 31 ngày (**mục 6.2**) phạt cố định mỗi đợt theo
  NỢ THỰC TẾ: tới 5 triệu (kể cả dưới 1 triệu) 200.000 · trên 5 tới 10 triệu 500.000 · trên 10 triệu 1.000.000, lặp lại mỗi đợt khi còn
  quá hạn và vượt hạn mức; **mục 6.1** (kế toán áp tay, có lý do) theo số tiền quá hạn: dưới 200 triệu 100.000 · 200–500 triệu 200.000 ·
  trên 500 triệu 500.000. **Phạm vi**: khách có nợ tại mốc > 0 của "sale thuộc diện chấm" (mặc định sale ở Xếp team trừ team Kế toán / Khác;
  ⚙ chọn được); sale tại mốc = sale hiệu lực, lùi theo `cust_sale_log` nếu khách đổi sale sau mốc (tên gộp / bỏ theo `sale_map`); khách
  "(Chưa gán)" vào danh sách kiểm, chưa tính — kế toán gán sale chịu phạt ở từng dòng (lý do) thì mới tính; khách sếp tính như khách thường,
  gắn nhãn, vào danh sách kiểm. **Trạng thái** (CRM tự gán): Bị phạt · Chưa quá ngày được nợ (vượt hạn mức) · Quá ngày, còn trong hạn mức ·
  Chưa đến hạn · Đã trả trong ân hạn / hết nợ · Miễn + lý do (Thu COD / ship thu tiền — màu cam, Đơn do sếp / người khác lên, Không tính công
  nợ, Hàng chưa giao / giữ kho, Ký gửi live, Lịch thanh toán cố định, Trả hàng / hoàn hàng / phí ship, Tiền chuyển chưa đối chiếu, Khách hẹn
  trả, Khác — bắt buộc ghi chú) · Chưa gán sale · **Nợ lẻ — không tính** (nợ thực tế > 0 nhưng dưới `min_debt`, mặc định 100.000đ — tiền
  lẻ, phí ship còn sót; ⚙ đổi được, 0 = chấm hết; vào danh sách kiểm "nên xử lý / xoá trên KiotViet"). Dòng bị phạt mà khách chưa đăng ký số
  ngày / hạn mức ghi rõ "do chưa đăng ký hạn" (ô tổng: "trong đó X đ của N khách chưa đăng ký hạn"). Một bộ chữ trạng thái (`STATUS`, trả ở
  `statuses`) cho chú giải, bộ lọc, ô bảng, cửa sổ chi tiết và Excel. KiotViet không có cờ COD dùng được → COD chỉ qua miễn tay; dòng có ghi chú hoá đơn còn nợ
  chứa cod / ship được gợi ý. Sửa tay theo khách (`debt_score_edits`, giữ khi tính lại; dòng vẫn giữ `fine_auto` = số CRM tính): thứ tự áp
  Miễn > Sửa tiền phạt (> 0) > Mục 6.1 > quy tắc. Cảnh báo "HĐ cũ nhất còn nợ N ngày" (tiền trả tính cho hoá đơn cũ trước như tab Công nợ)
  khi hoá đơn mới làm mới hạn trả mà hoá đơn cũ chưa trả. **Sửa số ngày quá hạn tới mốc** (người dùng chốt 31/12/2026; `late_set` + lý do
  `late_note` trong `debt_score_edits`, chỉ đợt đó — đợt sau CRM lại tự tính): số nguyên 0–3650 (`LATE_MAX`), trống = theo CRM, 0 = coi như
  chưa quá hạn (0 là số sửa, không bị bộ lọc "0 = bỏ sửa" xoá — `KEEP0`); số sửa tay thay số CRM tính khi xét trạng thái, bậc %, mục 6.2 và
  công thức, hạn trả (`due_d`) vẫn là ngày thật, Miễn / Sửa tiền phạt / 6.1 vẫn đè lên; dòng có sửa thêm `late_auto` (số CRM tính) + cờ
  `late_manual` (dòng không sửa giữ nguyên — cùng dấu số như trước). Bảng, thẻ điện thoại, công thức, Excel (cột "… CRM tính (khi kế toán
  sửa)" + ghi chú lý do), nhật ký (trước → sau + số CRM tính) đều ghi ✎ "kế toán sửa — CRM tính N ngày". Sửa được ở cửa sổ khách của Đợt
  chấm (nháp) và của Xem trước — **kể cả khi đợt chưa có bản nháp** (`_save_pv_edit`: chỉ ghi `debt_score_edits` theo rid, chỉ đợt sắp chấm /
  đợt còn ân hạn, khách phải có trong bản xem trước, đã hết ân hạn mà chưa có nháp → 409 "bấm Tính đợt ngay rồi sửa ở đó"; nháp tạo sau tự
  áp). Khách có cảnh báo "HĐ cũ nhất còn nợ": nút "Tính từ HĐ cũ nhất → X ngày" (X = N − số ngày được nợ) điền sẵn số + lý do mẫu, vẫn bấm
  Lưu; nút và số CRM tính theo ô Số ngày được nợ đang gõ (đọc như `parse_days`; đọc không được thì khoá nút), Lưu gửi hạn (`/term`) trước
  rồi mới `/edit`; gõ số là thấy bậc % / tiền phạt dự kiến theo quy tắc của đợt (`d.cfg`; đang sửa phần khác — kể cả Sale chịu phạt, hạn
  mức — thì để máy chủ tính khi Lưu); dòng có sửa trả `fine_late_crm` (tiền phạt nếu theo số CRM tính) để so. **Căn cứ lúc sửa**
  (`late_base` trong `debt_score_edits.data`: số CRM tính, HĐ cũ nhất còn nợ, HĐ gần nhất, nợ, pha, ngày): số sửa tay giữ tới khi chốt, kể
  cả khi khách trả HĐ cũ / mua thêm; số CRM tính hoặc HĐ cũ nhất còn nợ đã khác lúc sửa → `late_stale`, mục kiểm mức cần xem ở Đợt chấm
  (`late_stale`) và Xem trước, cửa sổ khách ghi "Lúc sửa: nợ X · CRM tính Y" + khung "Căn cứ lúc sửa đã đổi"; giữ số = bấm Lưu (`late_ok`:
  ghi căn cứ mới), theo CRM = xoá số rồi Lưu. Khách có số sửa mà rời bản xem trước / rời đợt: mục kiểm `late_gone` (Xem trước, nút Bỏ sửa)
  / `gone` (Đợt chấm); gửi `late_set` trống vẫn bỏ được (có nhật ký). Lưu không đổi gì không ghi nhật ký. **Vòng đời**: đợt tự tạo NHÁP khi ngày Việt Nam > mốc + ân hạn (sáng hôm sau ngày
  hết ân hạn, sau một lượt đồng bộ; đợt lỡ làm bù tối đa 4 đợt / lượt, luôn gồm đợt mới nhất, một chuông); vòng nền tính lại 3 đợt nháp
  chính thức mới nhất sau mỗi lượt đồng bộ (mỗi đợt giữ khoá riêng, chờ tối đa 30 giây); đọc số trong MỘT giao dịch đọc (`db.snapshot`); kế toán
  bấm Tính lại / Chốt khi đang đồng bộ → 409; sửa / chốt / mở lại chờ lượt tính khác tối đa 20 giây rồi 409 "thử lại". Đổi hạn một khách
  (Hạn nợ đã đăng ký, cửa sổ chi tiết, ô hạn mức tab Công nợ) chỉ tính lại dòng của khách đó ở các đợt nháp; nhập file / đổi quy tắc tính lại
  mọi nháp (đang đồng bộ thì hoãn tới vòng nền cuối lượt đồng bộ). Tính lại làm đổi tiền phạt → nhật ký đợt ghi khách nào đổi (cũ → mới) và
  lý do (sau đồng bộ, đổi hạn nợ, đổi quy tắc); đổi quy tắc có nhật ký riêng (`debt_score_log` rid `cfg`: ai, lúc nào, cũ → mới — hiện ở ⚙).
  **Chốt** chỉ khi đã hết ân hạn (đợt thử không chốt), số của đợt đã tính từ một lượt đồng bộ BẮT ĐẦU sau ngày hết ân hạn (`sync_at` của đợt,
  không lấy `last_sync` toàn hệ thống), không đang đồng bộ, đúng dấu số đang xem, và kế toán tích "đã nhập đủ phiếu thu tới hết ân hạn, kể cả
  phiếu lập lùi ngày" (`confirm_pay`); khoá bản chụp từng dòng (gồm số ngày / hạn mức đang dùng) và quy tắc lúc tính; Mở lại bắt buộc lý do,
  bản đã chốt lưu vào `debt_score_log`. **Sale tại mốc** ghi ở lần tính đầu (`debt_score_rounds.sale_keep`) và giữ khi tính lại nếu không có
  lịch sử đổi sale sau mốc (đổi hàng loạt > 300 khách và đổi về "(Chưa gán)" không vào `cust_sale_log`). Danh sách kiểm (tính trên CẢ đợt; mục
  đạt chỉ ghi câu ngắn, gom vào "Các mục đã đạt"): số của đợt đã tính sau lượt đồng bộ sau ân hạn chưa, phiếu thu lập LÙI NGÀY (mang ngày tới
  hết ân hạn mà CRM thấy sau khi hết ân hạn — `cashflow.seen_at`; mới về trong 24 giờ là "cần xem": đợi nhập xong rồi chốt), hoá đơn ngày tới
  mốc bị huỷ / sửa sau mốc (KiotViet sửa HĐ = huỷ HĐ gốc + tạo HĐ .01 mang ngày sửa: nợ tại mốc thiếu phần HĐ gốc, HĐ .01 làm mới Ngày HĐ gần
  nhất — kèm mã HĐ thay, gồm cả khách đã rơi khỏi đợt; kế toán điều chỉnh tay), khách thiếu số ngày / hạn mức, hạn mức dưới 1 triệu / trên 10 tỷ
  (nghi sai đơn vị), (Chưa gán), khách sếp, gợi ý COD, nợ lẻ, nợ không có hoá đơn trong dữ liệu CRM, phiếu trả hàng đã huỷ sau mốc (chỉ để biết
  — mọi chỗ tính lùi nợ đều bỏ phiếu huỷ, `reports.RET_OK`), dòng đã sửa tay, khách đã sửa tay nhưng không còn trong đợt, khách của sale không
  thuộc diện chấm, mốc trước ngày đầu có lịch sử đổi sale (tính theo sale hiện tại). Tính chính thức từ đợt `start` (mặc định Lần 1 tháng 01/2027,
  mốc 15/01/2027); đợt trước đó tính thử được (nút, nhãn THỬ — không chốt, không tự tính lại, không vào tổng chính thức). Nhập hạn mức ở đây
  cũng là hạn mức của KPI công nợ (`kpi_score`, quy tắc "and": khách chưa có hạn mức thì không tính quá hạn; từ 01/01/2027 số ngày được nợ
  chấm phạt và mức nợ lẻ ở đây cũng là cách đếm KPI công nợ — `kpi_score.debt_count`). Giao diện: bảng từng khách cột
  tên cố định khi cuộn ngang (Khách → Trạng thái / lý do + ghi chú → Tiền phạt → Số ngày / Số tiền quá hạn → Nợ thực tế → …), điện thoại
  (≤ 760px) mỗi khách một thẻ; sale / trưởng nhóm thấy dải "BẢN NHÁP" / "TÍNH THỬ" và ô "Tiền phạt dự kiến (NHÁP)"; Excel có dòng đầu ghi
  NHÁP / THỬ / ĐÃ CHỐT, ngày là kiểu ngày, số ngày quá hạn ≤ 0 để trống; tab Chấm không dùng ô sale trên thanh đầu (lọc sale trong bảng); lưu
  sửa tay giữ vị trí cuộn của bảng và tô sáng dòng vừa sửa; cửa sổ chi tiết một nút Lưu (sửa tay + hạn của khách — chỉ gửi trường đã đổi),
  dòng phép tính ra tiền phạt, nút "Miễn: Thu COD / ship" ở dòng có gợi ý COD. Nút cũ ở tab Công nợ đổi tên "Nhập hạn nợ & hạn mức từ sheet"; dán
  file đăng ký (tiêu đề NGÀY NỢ SẾP DUYỆT / GIỚI HẠN TIỀN ĐƯỢC NỢ, hoặc ≥ 5 cột) vào nút đó thì chuyển sang "Nhập hạn chấm phạt (file đăng ký)"
  (máy chủ cũng từ chối). Xem trước nhập hạn có cảnh báo (trên 10 tỷ, dưới 1 triệu, dòng lỗi) thì phải tích "đã kiểm tra đơn vị" mới lưu được.
  Ô tiền (⚙, hạn mức, điều chỉnh) hiện ngay số CRM đọc được ("= 50.000 đ — dưới 1 triệu, kiểm tra đơn vị").
  **Sửa tay sau ân hạn**: ân hạn chỉ vài ngày (`grace_days`, mặc định 7), nhưng ở đợt NHÁP kế toán vẫn bấm "✎ Sửa" một dòng → ô Điều chỉnh ("Khách đã trả thêm / tiền chưa
  lên KiotViet (kể cả trả sau ân hạn) — trừ vào nợ thực tế, tính lại phạt ngay", bắt buộc ghi chú) — gõ số thấy ngay nợ thực tế / số tiền quá
  hạn sau điều chỉnh; cửa sổ gợi ý số khách đã trả trên KiotViet SAU ân hạn (`after_pay`: phiếu thu + trả hàng từ ngày hết ân hạn + 1, chỉ kế
  toán thấy, CRM không tự trừ). Tiền trả sau ân hạn có thể là cho HĐ mới mua sau mốc: `after_pay.new_inv` = HĐ hoàn thành sau mốc, gợi ý trừ
  = `net` (tiền trả − HĐ mới sau mốc, giao diện giới hạn ở nợ thực tế) kèm câu "kiểm trước khi trừ"; nút "Thêm vào Điều chỉnh" — ô đang trống
  thì điền, đang có số thì hỏi "Thay bằng …" / "Cộng thêm → …" (không ghi đè lặng lẽ), ghi chú luôn nối thêm câu mô tả khoản này. Dòng "Sau
  điều chỉnh…" nói cả nợ lẻ / chưa quá hạn (`debtScAdjTxt`). Lưu xong bảng cập nhật tại chỗ, giữ vị trí cuộn, báo tiền phạt cũ → mới.
  Đợt đã chốt: cửa sổ nhắc "Mở lại (ghi lý do) để sửa".
- **Xem trước đợt sắp chấm** (`debt_score.preview_view` / `_pv_compute`; mục con của tab Chấm công nợ): ngày xuất chính thức vẫn là mốc 15 /
  cuối tháng; trước đó kế toán gửi sale danh sách "nếu chốt tại mốc với nợ như bây giờ" để sale đòi kịp. Đợt sắp chấm = đợt có mốc chưa tới
  (`upcoming_rid`: ngày ≤ 15 → Lần 1, còn lại → Lần 2). Tính bằng ĐÚNG hàm của đợt thật (`_build` + `_finish`) với: nợ tại mốc = nợ HIỆN TẠI
  (`customers.debt` sau lượt đồng bộ gần nhất), thanh toán ân hạn = 0, ngày HĐ gần nhất = HĐ có tiền mới nhất tới hiện tại (HĐ 0đ không làm
  mới hạn), số ngày quá hạn tính TỚI NGÀY MỐC; cùng bậc %, 6.2, nợ lẻ, phạm vi sale, (Chưa gán), khách sếp, khách thiếu hạn (tính như 0 ngày /
  hạn mức 0, nhãn "chưa đăng ký hạn — nhờ kế toán bổ sung"). Mỗi dòng thêm `late_now` (quá hạn hôm nay), `need` = CẦN THU TỐI THIỂU để khỏi
  phạt (đưa nợ về ≤ hạn mức; hạn mức 0 thì về dưới ngưỡng nợ lẻ — lấy số nhỏ hơn của hai cách; làm tròn LÊN tới nghìn đồng, `need_kind`
  limit / tiny / all), hạn chót thu = hết ngày mốc + ân hạn. **Qua mốc mà còn ân hạn** (`pv_phase` = grace, đúng lúc sale đòi nợ tới hạn chót
  ghi trong chuông): trang vẫn mở cho đợt đó (mặc định khi không chọn đợt; ô chọn đợt `choices`), tính như đợt thật tới hôm nay — nợ tại mốc
  (`debt_at`) trừ tiền đã về trong ân hạn tới nay, áp sửa tay nếu kế toán đã tính nháp, sale tại mốc như nháp; cần thu = phần còn thiếu; kế
  toán vẫn Tính lại / Gửi lại được (chuông "đã qua mốc … còn dự kiến bị phạt"). Hết ân hạn (`passed`) → số ở mục Đợt chấm. Cả hai giai đoạn
  đều áp sửa tay của đợt (`_edits(rid)`) — trước mốc chỉ có số ngày quá hạn kế toán sửa ngay ở cửa sổ khách của Xem trước (mục "Sửa số ngày
  quá hạn (chỉ {đợt})", một nút Lưu: số ngày → `/edit`, hạn của khách → `/term`, chỉ phần đã đổi); quá hạn hôm nay của dòng đã sửa = số sửa tay
  − số ngày còn tới mốc. `preview_view` trả `cfg` (bậc %, 6.2, 6.1, nợ lẻ) để cửa sổ khách tính trước tiền phạt khi gõ số ngày. Dòng xem
  trước gửi cho sale / trưởng nhóm không có ghi chú / lý do sửa tay, người sửa, căn cứ (`_pv_hide` — giao diện, Excel, trợ lý ảo đều không
  có); lý do sale xem ở Đợt chấm khi đợt đã tính (như các sửa tay khác — cửa sổ khách nhắc kế toán). Kế toán có nút Nhật ký ở Xem trước
  (đọc theo mã đợt, cả khi đợt chưa có nháp) và lọc "Kế toán đã sửa số ngày quá hạn".
  Không lưu bản chụp: mỗi lần xem tính lại (bộ nhớ đệm 60 giây, xoá khi đồng bộ / đổi hạn / quy tắc / gửi), khách trả bớt là số giảm. Kế toán
  (quyền `manage`) mở lúc nào cũng được, bấm "Tính lại xem trước", "Gửi cho sale" (hộp xác nhận từng sale: số khách, dự kiến phạt, cần thu, tài
  khoản nhận chuông): mỗi sale có khách dự kiến bị phạt nhận chuông "Chấm công nợ {đợt} (mốc dd/mm): N khách của bạn dự kiến bị phạt X — thu
  trước hết ngày dd/mm để được trừ" (đẩy qua `push.send`, bản thử không đẩy; sự kiện live khu vực riêng `debtspv` — `live.AREA_WHO` chỉ cho
  người được báo nhận, số tiền phạt từng sale / tổng cả công ty không tới sale khác qua /api/live; người nhận ghép theo ĐÚNG tên sale của tài
  khoản như `team_names`, tài khoản còn đứng tên cũ đã gộp chỉ ghi ở danh sách kiểm); gửi lại được, mỗi lần ghi `debt_score_log` action `preview_send`
  (sale, số khách, tiền, sale chưa có tài khoản). Sale / trưởng nhóm chỉ xem được SAU lần gửi đầu (trước đó "kế toán chưa gửi danh sách xem
  trước"), theo phạm vi (sale: khách mình, trưởng nhóm: team), số luôn mới nhất. Đợt thử (trước `start`) xem được, không gửi, không tự báo;
  đợt đã hết ân hạn → dùng Đợt chấm. Bộ nhớ đệm có số thế hệ (`_PV_GEN`): bản tính bắt đầu trước lần xoá (đổi hạn / sửa tay giữa chừng) không
  được ghi vào bộ nhớ. Danh sách kiểm của kế toán: khách chưa đăng ký hạn, (Chưa gán), hạn mức nghi sai đơn vị, khách sếp, sale
  chưa có tài khoản CRM, khách của sale ngoài diện chấm. Excel theo phạm vi người xem (`xem-truoc-cham-cong-no-<đợt>.xlsx`). ⚙ Quy tắc có
  `pre1` (1–15) / `pre2` (16–31) — ngày bắt đầu lập danh sách (đổi có nhật ký; đổi riêng hai số này không tính lại các đợt nháp).
  File đăng ký hạn nợ **khớp theo Mã KH**: tên khách và sale phụ trách lấy từ CRM — tên / "Người phụ trách" ghi trong file không dùng,
  chỉ hiện ở Xem trước khi lệch với CRM (để đối chiếu; khi so bỏ dấu, bỏ tiền tố NVKD / Sale, nhận tên gọi ở Cài đặt `sale_aliases`); mã không
  có trên CRM hiện kèm tên trong file. Hạn mức dưới 1 triệu → nhắc kiểm tra đơn vị (danh sách kiểm của đợt, bảng Hạn nợ đã đăng ký, Xem
  trước nhập) — nút nhập cũ ở tab Công nợ từng biến "50TR" thành 50đ, file đăng ký ghi nghìn đồng. Tổng tháng = Lần 1 + Lần 2 **cùng loại**:
  đợt thử không cộng vào tổng của đợt chính thức (đợt bắt đầu là Lần 2 thì Lần 1 tháng đó chỉ là số thử). Sửa tay một dòng giữ nguyên
  thứ tự dòng khi tính dấu số → lượt tính lại ngầm sau đồng bộ không báo "có cập nhật" giả.
- **KPI chấm điểm** (`kpi_score.py`): % Công nợ ngày = 1 − khách quá hạn / tổng khách đang nợ; ba phần còn lại (Trả lời KH, Làm
  việc nhóm, List công việc) lấy từ to-do ĐẠT. Mọi tháng: mỗi phần một mẫu số = số ngày phần đó có số của sale (`*_days`) — ngày không có
  số liệu không tính, không phải 0% (Công nợ: ngày không có dòng `kpi_debt_daily` nào; ngày CRM đã chốt / tính bù mà sale không nợ ai =
  100%; ngày mà mọi dòng là số nhập từ sheet KPI cũ / file KPI của kế toán — `src = 'sheet'`, hoặc dòng sheet nhập trước khi có cột `src`
  (nhận ra vì ghi sau ngày đó từ 2 ngày); một cách nhận diện cho mọi chỗ: `kpi_score._SHEET` — sheet / file chỉ có một số sale — thì sale
  không có dòng là không có số liệu, không phải 100%; trang ghi nhãn "số kế toán", tháng trả `debt_sheet`; ngày lẫn số file và số CRM —
  `debt_sheet_some` — tính như ngày CRM chốt). Dòng giải thích tháng liệt kê ngày số kế toán ở một chỗ (`kpsDebtRule`, ngày liền nhau gộp
  thành khoảng).
  **Cách đếm công nợ từ 01/01/2027** (`kpi_score.DEBT_RULE_FROM`, người dùng chọn "Đếm như kế toán"; ngày trước mốc giữ cách cũ):
  `kpi_score.debt_count` — một hàm cho chốt hằng ngày (`snapshot`, sale hiệu lực hiện tại) và tính bù (`rebuild`, sale lùi theo
  `cust_sale_log`), đọc `reports.debt_on`: KH đang nợ = nợ từ mức nợ lẻ của Chấm công nợ (`debt_score.cfg()["min_debt"]`, mặc định
  100.000đ); KH quá hạn = quá hạn chấm phạt (`debt_score.late_of`, cùng cách của đợt chấm: ngày − (hoá đơn hoàn thành có tiền gần nhất +
  hạn) > 0 — hoá đơn 0đ không làm mới hạn, không có hoá đơn nào thì tính từ `reports.history_start()`; hạn = `debt_terms.pen_days`, chưa
  đăng ký → `debt_terms.days` / hạn chung; `pen_days` lùi theo `debt_terms_log` khi tính bù; không ân hạn) kết hợp hạn mức theo ⚙ Quy tắc
  ("and": quá hạn VÀ nợ > hạn mức đã đăng ký, chưa đặt hạn mức → không tính quá hạn; "or": một trong hai). `detail` mỗi khách quá hạn: mã,
  tên, nợ, số ngày quá hạn chấm phạt, hạn mức, ngày HĐ gần nhất, hạn đã dùng. Trước mốc: nợ quá hạn như trang Công nợ (tuổi hoá đơn cũ nhất
  còn nợ, hạn nợ của khách / hạn chung) và vượt hạn mức; mọi khoản nợ > 0,5đ đều là khách đang nợ. Bảng khách quá hạn của cửa sổ sale chọn
  cột theo dạng dòng chốt (có `term` = cách mới), không theo ngày. Giao diện Công nợ / Chấm công nợ ghi rõ số ngày được nợ chấm phạt và mức
  nợ lẻ cũng là cách đếm KPI từ 01/2027 (chỉ chữ, cách tính hai trang không đổi).
  Tới 12/2026 (`rules` v1): to-do trước `kpi_score.TODO_CRM_FROM` (21/12/2026, ngày CRM bắt đầu nhận báo to-do) tính như sheet cũ (việc ĐẠT,
  số sheet KPI cũ `kpi_day_manual` ghi đè, chưa chấm = không đạt; ngày sale không có việc nào đã báo / đã chấm thì phần nào sheet cũ không
  có số được bỏ qua — VD sheet chỉ ghi List công việc thì Trả lời KH / Làm việc nhóm ngày đó không có số liệu); từ mốc đó tính như
  01/2027 (chờ soát / tự tính, không tính hôm nay, ngày nghỉ cả ngày của sale) nhưng trưởng nhóm sale vẫn tự ĐẠT to-do (`todo.LEAD_AUTO_FROM`).
  **Tính bù công nợ** (`kpi_score.rebuild` — quản lý, không có nút: xem trước `GET /api/kpiscore/rebuild?from=&to=`, ghi
  `POST /api/kpiscore/rebuild` kèm `write: true`, gỡ `POST /api/kpiscore/rebuild/undo`): ngày làm việc đã qua chưa có số chốt nào (từ tháng
  bắt đầu dùng KPI chấm điểm) thì tính lùi từ lịch sử KiotViet trong DB (`reports.debt_on`: nợ = nợ hiện tại − hoá đơn + trả hàng + phiếu
  thu sau ngày đó, tuổi nợ như trang Công nợ; hạn nợ / hạn mức lùi theo `debt_terms_log`, sale lùi theo `cust_sale_log`), ghi
  `kpi_debt_daily.src = 'rebuild'` (`''` = CRM tự chốt, `'sheet'` = nhập từ sheet KPI cũ / file KPI của kế toán; dòng sheet nhập trước khi
  có cột nhận ra vì ghi sau ngày đó từ 2 ngày) + nhật ký `kpi_close_log` (`rebuild_debt`, gỡ: `rebuild_debt_undo`); ngày từ 01/01/2027
  tính bù bằng `debt_count` (như chốt hằng ngày), ngày trước đó như cũ; không bao giờ ghi đè ngày đã có số, bỏ Chủ nhật / hôm nay /
  tương lai / tháng đã chốt / ngày không khách nào nợ; đang đồng bộ KiotViet (hoặc đồng bộ chạy xen vào lúc tính) thì trả 409, không ghi —
  chạy sau một lượt đồng bộ đầy đủ. Trang hiện "tính bù" và "không có số liệu".
  **Từ 01/2027** (`kpi_close.RULES_FROM`): mỗi phần một mẫu số = số ngày được tính của phần đó; to-do đã báo chưa chấm là "chờ soát"
  (chưa tính) trong 48 giờ kể từ lần báo / sửa cuối (⚙ Quy tắc `auto_hours`), quá hạn thì tự tính (`auto_rule` "kpi": đủ KPI của việc
  = ĐẠT, thiếu = CHƯA ĐẠT; không ghi DB nên người chấm vẫn đổi được); không tính hôm nay, ngày lễ (`ts_holidays`, mọi phần), ngày
  nghỉ cả ngày của sale ở Bảng công (chỉ to-do); ngày đã qua không báo = 0%; ngày thiếu số chốt công nợ không tính 0; sale chưa xếp
  team không chấm to-do (KPI tổng hợp chia lại trọng số); trưởng nhóm sale: ba phần to-do = % To-do leader cả tháng (`kpi_close.LEAD_TODO_FROM`
  = 01/2027, dòng có `lead_todo`; trước mốc này — tới 12/2026 — trưởng nhóm sale tự ĐẠT to-do từ 21/12/2026, `todo.LEAD_AUTO_FROM`). Tháng
  đã chốt đọc bản chụp `kpi_close`.
  **Kế toán sửa % Công nợ đạt cả tháng** (cửa sổ từng sale › "Sửa % Công nợ đạt tháng MM/YYYY", `POST /api/kpiscore/manual`
  `{ym, sale, part: 'debt', pct, note}` — quyền như ⚙ Quy tắc (`todo.full`: kế toán / BGĐ / quản trị), mọi tháng v1 lẫn v2, không sửa tháng
  tương lai, tháng đã chốt 409 → mở chốt trước): số 0–100, tối đa 1 chữ số thập phân (nhận dấu phẩy / chấm), đặt số thì bắt buộc lý do;
  `pct` trống = bỏ sửa (về số CRM). Lưu ở `kpi_month_manual` (ym, sale, part); `kpi_score.month_report` áp số sửa ở MỘT chỗ
  (`_apply_manual`, tổng KPI chấm điểm tính lại bằng `score_total`) nên bảng KPI theo sale, trung bình team, thẻ số, cửa sổ từng sale,
  KPI tổng hợp (`items.debt.manual` / `auto`), bản chốt (giữ cả số sửa lẫn `debt_auto`) và trợ lý đều theo; dòng có sửa trả kèm
  `debt_auto` (số CRM tính, `null` = CRM chưa có số) và `debt_manual {pct, note, by, at}`; ô hiện ✎ + "CRM tính X%". Bảng từng ngày vẫn
  là số CRM. Mỗi lần sửa / bỏ sửa ghi `kpi_month_manual_log` (số cũ → mới, số CRM lúc đó, lý do, ai, lúc nào; xem ở
  `GET /api/kpiscore/manual/log?ym=&sale=`, ai xem được trang thì xem được sale trong phạm vi của mình). Bỏ sửa: lý do không bắt buộc —
  ô Lý do còn nguyên lý do điền sẵn của lần sửa trước thì giao diện không gửi lại (nhật ký không ghi lý do đặt số thành lý do bỏ sửa).
  Danh sách kiểm tra trước khi chốt ghi các sale đang có số sửa (`manual_debt`). Sửa và chốt cùng lúc không lệch nhau: lưu số sửa kiểm lại
  "đã chốt" trong giao dịch ghi (409); chốt tháng đọc dấu nhật ký sửa (`kpi_score.manual_mark`) trước khi tính bản chụp và đọc lại trong
  giao dịch ghi — có người sửa / bỏ sửa trong lúc tính thì không chốt, trả 409 "bấm Chốt lại".
- **To-do leader** (`todo_lead.py`, tab trong Công việc): việc riêng của trưởng nhóm sale theo 4 bước. Trưởng nhóm = tài khoản vai trò
  Trưởng nhóm sale có tên sale (`todo.auto_sales`); thành viên = sale cùng team ở Xếp team, trừ chính mình và trưởng nhóm khác.
  1. *Đặt chỉ tiêu tháng* — mọi thành viên (chấm KPI) có chỉ tiêu ở `kpi_targets` đặt trước hết hạn `lead_day` (mặc định 05) → tự chấm;
  kết quả chốt lúc hết hạn vào `tdl_auto` (sửa chỉ tiêu sau đó không đổi). 2. *Kế hoạch tháng* (hạn 05: mục tiêu team, trọng tâm, phân việc
  từng sale, CRM hiện sẵn chỉ tiêu) và *kế hoạch tuần* (thứ Hai) → BGĐ duyệt. 3. *Chấm to-do team trong 48 giờ* (⚙ `auto_hours`
  của KPI chấm điểm; việc đã báo của thành viên, tính từ lần báo / sửa cuối tới lần chấm đầu `todo_checks.first_reviewed_at` — chấm lại
  không thành trễ; mỗi ngày lễ / ngày trưởng nhóm nghỉ trong khoảng đó cộng thêm một ngày) → tự chấm, chốt vào `tdl_auto` khi ngày đó xong
  (hết hạn chấm và sale hết sửa báo cáo — đổi team sau đó không đổi kết quả); *xem báo cáo ngày* (doanh số ngày làm việc trước so
  chỉ tiêu ngày = chỉ tiêu tháng ÷ ngày làm việc, luỹ kế tháng, Zalo đúng hạn, khách chờ quá hạn, to-do chờ chấm) và bấm Đã xem ngay trong ngày
  (`tdl_confirms`, lưu số lúc bấm) → tự chấm; *check-in tuần* thứ Sáu (CRM điền sẵn và lưu lúc nộp: doanh số tuần so chỉ tiêu, % to-do ĐẠT,
  % Zalo đúng hạn) → BGĐ duyệt. 4. *Review 1-1 / họp team* trong tuần (`tdl_reviews`, cần 1-1 đủ thành viên hoặc có họp team, hạn thứ Bảy)
  → BGĐ duyệt; *bài học trong tháng* (`ls_posts` kind lesson của trưởng nhóm) → tự chấm. Ngày làm việc thứ Hai – thứ Bảy trừ ngày lễ và ngày
  trưởng nhóm nghỉ cả ngày (`kpi_score.holidays`, `off_days`); hạn rơi vào ngày nghỉ thì lùi sang ngày làm việc kế tiếp trong kỳ, hết kỳ thì
  về ngày làm việc trước đó (nghỉ cả kỳ thì không tính); hạn đặt chỉ tiêu là ngày làm việc gần nhất tới `lead_day` (không lùi sang sau vì
  KPI sale khoá trưởng nhóm sau ngày đó, đặt tới hết ngày `lead_day` vẫn kịp); việc có hạn trước
  ngày bắt đầu tính (`todo_lead_cfg.from`, mặc định 28/12/2026; trưởng nhóm mới lên giữa tháng có ngày riêng `todo_lead_cfg.lead_from`,
  đặt ở ⚙ Danh sách việc) không tính. Mẫu đã nộp (`tdl_forms`, giữ giờ nộp đầu) chưa ai duyệt sau 48 giờ
  kể từ hạn (hoặc lúc nộp nếu trễ): đúng hạn = ĐẠT, trễ = CHƯA ĐẠT. Chỉ BGĐ (vai trò `bgd`) + quản trị (`todo_lead.grader`) duyệt / chấm đè mọi việc và sửa ⚙ Danh sách việc; quản lý khác (`todo.full`, vd kế toán) chỉ xem mọi trưởng nhóm. BGĐ chấm đè (`tdl_grades`, CHƯA ĐẠT phải
  ghi lý do, trưởng nhóm nhận thông báo; việc còn hạn chưa làm thì chưa chấm được — chấm sớm sẽ khoá mẫu), không tự chấm mình. % tháng = ĐẠT ÷ (ĐẠT + CHƯA ĐẠT); lúc chốt KPI tháng việc đang chờ tính luôn
  (danh sách kiểm tra chốt có dòng "To-do leader chờ duyệt"). Danh sách việc (đổi tên, yêu cầu, hạn, bật / tắt, thêm việc riêng một ô Nội dung)
  ở meta `todo_lead_cfg`. Vòng nền `push.start` mỗi 5 phút: `todo_lead.settle` chốt kết quả tự chấm vừa hết hạn (không đợi có người mở trang).
  Nhắc (`todo_lead.remind`, cùng vòng nền, chuông + đẩy, không Zalo, bản thử không nhắc; mỗi mốc
  một lần — `tdl_remind`): ngày 03 – 05 chỉ tiêu và kế hoạch tháng chưa xong, thứ Hai kế hoạch tuần, thứ Sáu 14h check-in, 3 ngày cuối tháng
  bài học. Quyền: trưởng nhóm xem / làm việc của mình, BGĐ / quản lý xem mọi trưởng nhóm, sale và người khác 403 (`/api/todolead` cần trang
  Công việc hoặc KPI sale); sự kiện cập nhật tức thì khu vực `todolead` (lời chấm, nhắc) chỉ tới người được báo và BGĐ / quản lý
  (`live.AREA_WHO`), sale / trưởng nhóm khác không nhận.
- **KPI sale – Doanh số & chỉ tiêu** (`extras.kpi_report`): tới 12/2026 theo `customers_by_sale` (khách đang mở theo sale phụ
  trách, KH mới = thẻ khách tạo trong tháng, KH có mua tính cả hoá đơn 0đ); từ 01/2027 (`kpi_close.DEF_FROM`) theo
  `reports.kpi_actuals` (xem dòng KPI sale ở mục 7). Đề xuất KPI chọn cách tính theo tháng đích.
- **Giá riêng** (`prices.py`): giá áp dụng = giá riêng của khách nếu có, không thì theo bảng giá nền (đặt riêng cho khách,
  hoặc theo nhóm khách KiotViet — thuộc nhiều nhóm thì lấy bảng rẻ nhất).
- **Hàng tặng** (`gifts_core.py`): dòng hoá đơn thành tiền 0 (kể cả giá > 0 chiết khấu 100%), SL > 0, hoá đơn Hoàn thành + Đang xử lý (đổi ở
  ⚙; mã 0 đồng không phải quà như bao bì / phí khai ở `gift_cfg.ignore`). Được tặng tối đa = Σ sàn(ΣSL mua ÷ N) × M — **các mã cùng tỉ lệ
  N:M cộng chung số mua** (như kế toán: 25 + 10 + 5 sữa tắm, mua 2 tặng 1 → 20). Cách tặng mặc định (`gift_rules._auto`): tab độc quyền mỗi quà
  một chương trình riêng (tặng chồng); tab các hãng đọc chữ chương trình — "A + B" tặng kèm (một bộ), xuống dòng / "/" / "hoặc" chọn 1 (chia
  nhau số mua); đọc không ra thì chọn 1 và để Cần xem tới khi quản lý xác nhận. Mã tương đương (`gift_rules.aliases`, meta `gift_alias`): mã
  cũ trong file luật (ngừng bán / 60 ngày không bán) ↔ mã đang bán giống tên nhất, mã cùng tên (bản móp…), dòng chỉ có tên ↔ mã duy nhất đủ từ
  — luật áp cho cả hai mã mọi ngày. Quà của hàng khác → Cần xem ("file luật chưa có …"), không kết luận Sai quà; Tặng thừa chỉ khi luật rõ
  ràng ít hơn. KM (đúng chữ ô chọn KM của file theo dõi — `gifts_core.KM_VN`, ô chọn chặn chữ khác): mã quà ở tab hãng → HÀNG TẶNG THEO
  CHƯƠNG TRINH, tab độc quyền → HÀNG TẶNG ĐỘC QUYỀN; khách HÀNG MANG SANG VP → HÀNG MANG SANG VP; khách sếp (chỉ theo mã khách ở ⚙
  `gift_cfg.sep`, không đoán theo tên) mà ghi chú hoá đơn có "tặng" → HÀNG TẶNG SẾP YÊU CẦU; không thuộc nhóm nào → để trống. Quà ngoài
  chương trình: lý do trung tính theo từ khoá ghi chú KiotViet (`gifts._reason`), không chép tên / số điện thoại / địa chỉ người nhận.
  Mã tương đương quản lý thêm tay (Luật tặng › Thêm cặp mã, hoặc "Dùng cặp này" ở Gợi ý cặp mã — `gift_rules.suggest_aliases`). Ghi chú như kế toán:
  "KD <tên gọi> lên đơn HĐ mua <SL> <tên gọn>[+ …] tặng <SL> <quà> (CT mua N tặng M)" (tên gọi ở `gift_cfg.nick`, tên gọn `gifts_core.note_name`).
  Đổi luật trên sheet: mặc định áp từ hôm nay; quản lý chọn "sửa nhầm" (`gift_rules.backdate`) để dòng mới thay dòng cũ cho mọi ngày.
  **Sửa tay** (`gift_manual`, áp trong `gifts._day` mỗi lần xem, nên trang và Excel cùng số): khoá dòng mã hàng = `<ngày>|<mã quà>` (kind
  `code`), dòng hoá đơn = `<mã HĐ gốc bỏ .01>|<mã quà>` (kind `inv`, mã HĐ đầu tiên có quà đó — không đổi khi đơn sửa .01 hay nhóm gộp khác
  đi), dòng thêm tay kind `add` theo ngày; `data` chỉ giữ ô khác giá trị CRM tự điền, `orig` = giá trị CRM lúc sửa. Thứ tự áp: (1) ẩn dòng
  **trước khi chấm** (bỏ mã quà khỏi nhóm — các quà còn lại của HĐ chấm lại phần số mua dùng chung; nhóm hết quà thì bỏ); (2) sửa dòng hoá
  đơn (ghi cả vào kết quả chấm → dòng mã hàng gom lại đúng: KM nhiều nhãn, kết quả nặng nhất, số HĐ chưa đúng; đổi kết quả tay thì bỏ ý
  "tặng thừa… / cần xem…" của CRM, tính lại kết quả và ghi chú của nhóm); (3) gom bảng mã hàng rồi áp sửa dòng mã hàng của ngày + dòng thêm
  tay — chỉ khi xem mọi hoá đơn, mọi chi nhánh (sửa dòng mã hàng là số của cả ngày; đang lọc sale / chi nhánh thì giữ số CRM tự tính của phần
  đang lọc, cờ `manual_full_only`); sửa dòng hoá đơn và ẩn dòng áp ở mọi phạm vi. Khoảng nhiều ngày: mã có ngày đã sửa = cộng từng ngày (mỗi
  ngày theo bản sửa của ngày đó); dòng thêm tay chỉ vào khoảng có ngày của nó. Excel: dòng thêm tay SL Trả = 0 và có ở sheet Chi tiết hoá đơn.
  Lưu ✎ (`gift_manual.merge`): giao diện chỉ gửi ô vừa đổi so với lúc mở cửa sổ (ô không gửi giữ bản sửa cũ — kèm giá trị CRM lúc sửa ô đó,
  nên "xem lại" vẫn đúng); gửi kèm `base` = giá trị các ô đó lúc mở, CRM đã tính lại khác (đồng bộ thêm hoá đơn, nhóm gộp khác, người khác vừa
  sửa) → 409, giao diện mở lại dòng với số mới (giữ các ô khác đã sửa). Giới hạn độ dài chỉ kiểm ô vừa đổi khác CRM, nới theo chữ CRM tự điền
  của chính dòng (`gift_manual.limits`: dòng mã quà cả ngày / thêm tay 20.000 ký tự, 50 tên; dòng hoá đơn 2.000 ký tự, 10 tên) — ngày đông
  đơn vẫn sửa được. Nhóm có quà sửa tay kết quả: `crm_verdict` = kết quả CRM trước khi sửa; chi tiết hoá đơn tô hộp lời giải theo kết quả
  CRM, ghi "CRM tính:" và dòng ai sửa thành gì (Excel cột Lời giải cũng ghi "CRM tính:").
- **Bộ nhớ đệm báo cáo** `_RC`: 120 giây theo từng tài khoản; mọi thao tác ghi xoá bộ đệm. Kiểm tra số sau khi ghi thì thêm
  `?_=timestamp`.
- **Đánh giá Phát triển / Ổn định / Cần chú ý ở Tổng quan** (`dash.team_eval`, `dash.sale_eval`, `dash.work_eval` — hàm thuần, ghi nguyên văn ở mục
  "Cách chấm" của trang): mỗi tín hiệu so kỳ trước +1 / −1 (lý do bắt đầu bằng ▲ tốt lên, ▼ xấu đi, • ghi chú không chấm); tổng từ +2 mà chỉ số
  chính không giảm: Phát triển; từ −2 mà chỉ số chính không tăng: Cần chú ý; còn lại Ổn định; Chưa đủ số khi thiếu số.
  - Team (tab Kinh doanh, kỳ trước = cùng số ngày ngay trước): doanh số khách đang phụ trách (chỉ số chính) ±5% và 5 triệu, khách có mua ±5% và
    3 khách, khách mới tự phát triển lệch từ 2, nợ quá hạn so cuối tháng trước ±5% và 5 triệu (tăng là xấu), chỉ tiêu tháng = Σ thực tế ÷ Σ chỉ tiêu
    (tháng đang chạy từ ngày 5: đạt từ 100% tiến độ thời gian tốt, dưới 90% xấu; tháng đã qua từ 100% tốt, dưới 80% xấu). Từng sale: như Chia khách.
    Kết luận nhanh cấp công ty: doanh số / nợ quá hạn ±5% và 10 triệu.
  - Sale (tab Con người, theo tháng): chỉ số chính doanh số so chỉ tiêu (như trên); KPI tổng hợp ±5 điểm chỉ khi tháng đã qua (tháng đang chạy là
    tạm tính, không so với tháng đã chốt); nhóm KPI chấm điểm ±5 điểm, trưởng nhóm không so phần này (to-do tự ĐẠT từ `todo.LEAD_AUTO_FROM`);
    Chưa đủ số khi chưa có điểm hoặc độ phủ dưới 50% trọng số.
  - Phòng nội bộ: KPI năng suất (chỉ số chính, cùng định nghĩa mọi phòng nên so được giữa các phòng) ±5 điểm, cả hai tháng cần khoán từ 16 giờ và
    có việc — không chấm giảm khi tháng nhiều ngày lễ hơn (tính theo phần ngày làm, khoán không trừ lễ), người đó nghỉ phép / không lương nhiều
    hơn từ 1 ngày, hoặc còn từ 8 giờ chờ duyệt; không chấm tăng khi phòng không cần duyệt mà hơn nửa giờ đã duyệt là việc tự tạo. Việc quá hạn
    đang mở (từ 2 và nhiều hơn cuối tháng trước: xấu; cuối tháng trước từ 2, nay hết: tốt), % đúng hạn ±10 điểm (mỗi tháng từ 3 việc đã duyệt),
    KPI tháng ±5 điểm. Trung bình phòng bỏ người chưa có việc.
  - Chuyên cần (chỉ người xem được bảng công, tối đa −1): nghỉ không phép từ 1 ngày, hoặc đi muộn từ 3 lần và nhiều hơn cùng số ngày đầu tháng
    trước; chỉ đếm ngày có giờ vào và ngày HCNS ghi KP nên chưa nhập file chấm công không làm điểm xấu đi.

- **Zalo sale — thẻ phân loại** (`zalo.Rules`, `zalo.track_map`): ba bộ thẻ ở ⚙ (`zl_cfg`, so tên không phân biệt hoa thường):
  `skip_labels` nội bộ (VD Nội Bộ Cty, KHÁCH TEAM — thắng hai bộ kia; mặc định trống), `cust_labels` nhóm khách cần theo dõi trả lời
  (`null` = thẻ có chữ "KHÁCH", không phân biệt dấu), `comm_labels` nhóm cộng đồng (`null` = thẻ có chữ "CỘNG ĐỒNG"). Đổi bộ thẻ / bấm Lấy
  thẻ mới → `zalo.refresh_local` tính lại ngay các ngày chưa chốt (lượt khách, số to-do) và đánh dấu "không tính" tháng này + tháng trước.
  Đọc tin (`zalo._streams`): `groupSelfOnly=1` + `fullGroupIds` = chỉ id **nhóm** khách (`groups` của thẻ từ máy Zalo ≥ 3.3.4-lb.5, hoặc nhóm
  đã thấy ở `zl_convs` — không đưa UID khách 1-1 của thẻ KHÁCH VIP…), quá 400 nhóm thì chia theo nick; máy Zalo < 3.3.4-lb.4 (theo `/health`)
  thì như cũ. Nhóm mới gắn thẻ nhóm khách: đọc bù riêng nhóm đó từ đầu khoảng chưa chốt, chưa hết trang thì lượt sau đọc tiếp
  (`zl_cursor.bf`), chỉ vào `zl_accounts.grp_track` khi đọc hết.
- **Zalo sale — HAI PHẦN TÍNH TÁCH BẠCH** (28/12/2026): (A) **KPI / to-do = hoạt động, tính đủ** — Zalo cá nhân, Nhóm cộng đồng Zalo,
  Kết bạn, Gọi điện, Fanpage, Nhóm tư liệu ảnh; không bao giờ lọc theo nhóm của ai / sửa tay / bộ lọc Tin nhắn (`is_comm` chỉ dùng thẻ:
  `cust_l`, `comm`; nick chưa có thẻ nhóm cộng đồng thì bỏ cả nhóm tư liệu — đếm riêng — và nhóm có tên theo quy ước nhóm khách `named`
  «… – tên LyByn», không phụ thuộc nhóm đó của ai hay công tắc ⚙). (B) **Trả lời khách** (lượt khách, Trả lời chậm, % đúng hạn, KPI Trả lời KH) = chỉ khách
  của **chính sale đó**: chat 1-1 (trừ thẻ nội bộ) + nhóm khách của sale đó. Nhóm của ai tự nhận theo **tên nhóm** (`zalo.owner_short`,
  `owner_of`): tên kết thúc bằng «– <tên viết tắt> LyByn» (gạch ngang / gạch dài, LyByn / Lybyn) là nhóm của sale có tên viết tắt đó
  (`zalo.owner_book`: tên sale ở tài khoản CRM / Xếp team, tên gọi `sale_aliases`, tên gộp `sale_map` về tên mới — sale của nick cũng so
  theo tên đã gộp; phần số đứng trước tên viết tắt (SĐT) bỏ đi; quản lý ghép tay
  `zl_owner_alias` thắng — sale '' = "không phải tên sale") → chỉ nick của sale đó có lượt khách, nick khác trong nhóm không (nick công ty
  khác trả lời vẫn đóng lượt). Nhóm không theo quy ước, tên viết tắt chưa nhận ra, hoặc ⚙ tắt `zl_cfg.owner_by_name` → theo thẻ nhóm khách
  của nick. Nhóm của sale này mà nick gắn thẻ nhóm cộng đồng (nhóm sỉ riêng) và nhóm tư liệu không nhận theo tên. Tên mọi nhóm lấy từ
  `GET /groups` (bộ nhớ đệm `zl_groups`, không sao lưu; vòng lấy số đọc lại mỗi 15 phút / nick, `zl_accounts.groups_at`) + `zl_convs`.
  `zalo.track_map` trả `why[(nick, nhóm)]` = skip | include | exclude | other_pick | tulieu | name | name_other | comm | label | none; nhóm đang tính
  (`include` / `name` / `label`) vào `fullGroupIds`, nhóm mới tính đọc bù như nhóm mới gắn thẻ, nhóm thôi tính đánh dấu `-`.
- **Zalo sale — Nick Zalo › Sửa ngoại lệ** (`zl_group_pick` + cột `mode`, quản trị / `manage`, dùng chung cho mọi người xem): chỉ sửa ngoại
  lệ của phần (B). `GET /api/zalo/group-pick?account&refresh=1` = mọi nhóm của nick (máy Zalo lỗi: danh sách đã lưu `zl_groups`) + kết quả tự
  động cho nick (`auto`, `auto_x`, `owner`, `short`, `ostate`) + sửa tay (`mode`) + thẻ + `others`; `unknown` = tên viết tắt chưa nhận ra,
  `aliases`, `sales`. `POST /api/zalo/group-pick` {account_id, groups [{id, name, mode include | exclude}]} thay toàn bộ sửa tay của nick
  (thiếu mode = include; dòng của bản trước chưa có cột mode = include) — include = tính cho nick này (nick khác chỉ tính tự động thì thôi
  tính nhóm đó; hai nick cùng include thì mỗi nick tính riêng), exclude = không tính cho nick này; thẻ nội bộ thắng. `POST
  /api/zalo/owner-alias` {short, sale | delete} ghép tên viết tắt — tab Nick Zalo hiện ngay tên chưa nhận ra của mọi nick (`/api/zalo/setup`
  → `unknown`, `sales`) để ghép không cần mở từng nick. Lưu chạy ở luồng riêng + `refresh_local`. Hộp: thẻ Zalo lọc giống hệt tab
  Tin nhắn (chip `zslab`: chỉ xem → ẩn → bỏ chọn, số nhóm + số đang tính), lọc theo cách tính / tìm tên, "Tính / Bỏ tất cả đang hiện", "Xoá
  sửa tay đang hiện" áp cho mọi nhóm khớp bộ lọc — "Tính tất cả" không lấy nhóm của sale khác / nhóm tư liệu (Lưu thì sale đó mất nhóm)
  trừ khi đang lọc "Nhóm của sale khác"; vẽ từng 100 dòng; Đóng / Esc / bấm nền khi còn sửa tay chưa lưu thì hỏi trước (`zsGpKeep`, bắt ở pha capture — không đổi `closeModal` chung). Tin nhắn ›
  Nhóm hiện mọi nhóm với vai trò (tính trả lời / nhóm của … / cộng đồng / nội bộ), nút "Chỉ nhóm khách của sale" (`cust=1`, nhớ cùng bộ lọc
  Tin nhắn). Bản chốt KPI ghi `inputs.zl_cfg.owner_by_name` và số nhóm sửa tay
  (`group_pick`).
- **Zalo sale — lượt khách & Trả lời KH** (`zalo.py`): lượt = tin đầu tiên của khách sau tin của nick — chat 1-1 và **nhóm khách** (nhóm
  gắn thẻ nhóm khách; khách = thành viên có `senderUid` khác mọi `zaloUid` nick công ty — tin nick công ty khác không mở lượt mà **đóng**
  lượt đang chờ: công ty đã trả lời, trừ tin thu hồi và bài tự đăng của nick đó — bản self `sentVia` ≠ user lệch ≤ 2 phút);
  nhóm cộng đồng / nhóm khác không ghi nhận; bỏ loại tin
  ở `zl_cfg.skip_types` — mặc định sticker / cuộc gọi / nhắc hẹn, tin đã thu hồi, hội thoại giữa các nick công ty. Hội thoại gắn thẻ nội
  bộ / nhóm đã thôi gắn thẻ nhóm khách: lượt đánh dấu `zl_turns.skip_label` (tên thẻ / `-`), không bao giờ chậm, không vào KPI, đếm riêng
  `zl_daily.skipped` (tháng đã chốt KPI giữ nguyên); `zl_turns.thread` = user | group. Trả lời = tin đầu
  tiên sau đó do sale gửi (`senderType` self, `sentVia` user, chưa thu hồi). Độ trễ = **phút làm việc** (`zalo.Hours`): ca ở Bảng công (hoặc giờ cố
  định ⚙), trừ nghỉ trưa (mặc định 12:00–13:30), bỏ ngày lễ (`ts_holidays`) / ngày nghỉ cả ngày (như `kpi_score.off_days`), S / PC chỉ
  buổi sáng, C / PS chỉ buổi chiều, P2 (nghỉ nửa ngày) theo đăng ký buổi / giờ chấm công (không rõ: làm buổi chiều nghỉ, tính buổi sáng);
  nhắn ngoài giờ tính từ đầu ca kế tiếp (ngày của lượt = ngày đồng hồ bắt đầu chạy). ≤ 30′ đúng hạn;
  trả lời muộn hoặc quá hạn chưa trả lời = chậm; nick mất kết nối trong lúc chờ (từ `zl_status`; khe trống coi như mất kết nối) = thiếu
  dữ liệu, không tính chậm. KPI "Trả lời KH" từ `zl_cfg.kpi_from` (sớm nhất 01/2027; tháng đã chốt giữ bản chụp, cách tính ghi vào
  `inputs.zl_cfg`): sale có số Zalo trong tháng → ngày = đúng hạn / (đúng hạn + chậm), tháng = tổng lượt đúng hạn / tổng lượt (bỏ lượt
  miễn, đang chờ, thiếu dữ liệu; không tính hôm nay, ngày lễ, ngày nghỉ, trưởng nhóm); sale chưa có nick tính theo to-do như cũ. Trang KPI
  hiện cạnh % số lượt thiếu dữ liệu và phút mất kết nối (`zalo.reply_gaps`). Trang Zalo sale: khoảng nhiều ngày lấy trung bình trên ngày
  làm việc đã qua (`zl_daily.work_min` > 0, trước hôm nay).
- **To-do ⚡ tự điền** (`zalo.todo_fill`, `zalo.auto_vals`): việc có `auto: zalo` / `dangbai` + `zsrc` (việc mặc định theo mã,
  `zalo.KEY_SRC`; bước nâng cấp `todo_auto2_v1` bật cho danh sách đã lưu) từ `zl_cfg.todo_from`, thứ 2 – thứ 7, không phải ngày lễ / ngày
  nghỉ của sale, tháng chưa chốt KPI: ghi số + trạng thái "đã báo" (`todo_checks.auto_src = 'zalo'` / `'dangbai'`); ô người đã chấm không
  đụng. **CRM tự chấm** (từ 29/12/2026, người dùng chốt "phần nào chưa đếm được thì đếm tay như cũ"; `zalo._auto_grade`): hết ngày làm việc
  (ngày đã qua / lúc chốt ngày 06:30) ô còn số tự đếm → số ≥ KPI của việc = ĐẠT, thiếu = CHƯA ĐẠT (`reviewed_by` = `zalo.AUTO_GRADER` "CRM tự
  chấm (Zalo)" / "(Đăng bài)", `review_note` "Số tự đếm x / KPI y", `auto_grade` = nguồn); số đến muộn thì CRM chấm lại. Không tự chấm: việc
  không có số KPI, ô số do người nhập (`auto_src` khác — kể cả ô 'nodata' ngày nick mất kết nối), ngày nick mất kết nối mà chưa đủ KPI, ô
  người đã chấm / đã bỏ chấm kết quả CRM. Trưởng nhóm / kế toán sửa kết quả được (giữ `auto_grade`); sale nhập đè số (số tối thiểu) → bỏ kết
  quả tự chấm, về "đã báo" chờ chấm tay. To-do leader: ô `auto_grade` (và ô ⚡ hôm nay chưa hết ngày) không tính vào "Chấm to-do của team
  trong 48 giờ"; ngày chỉ có ô ⚡ → không tính (–). Chỉ số (`zalo.ZSRC`, định nghĩa hiện ở tên cột / ô / hộp báo cáo):
  - "khoá" — sale không sửa số (409), vẫn thêm ghi chú / ảnh; số do người chấm nhập thì không ghi đè; nick mất kết nối quá `offline_max`
    phút trong giờ làm mà chưa đủ KPI → không tự điền, sale báo tay (ô đánh dấu `auto_src = 'nodata'`, hiện ⚠): `greet` Zalo cá nhân = số
    khách 1-1 khác nhau sale tự nhắn (không tính tin tự động, cuộc gọi, hội thoại gắn thẻ nội bộ); `group` Nhóm cộng đồng Zalo = số **nhóm
    cộng đồng khác nhau** sale nhắn / đăng ít nhất 1 tin trong ngày (`zl_daily.cgroups`; nick có thẻ nhóm cộng đồng → chỉ nhóm gắn thẻ đó,
    chưa có → mọi nhóm trừ nhóm khách theo thẻ / nhóm tư liệu / nội bộ; tin đăng qua Đăng bài cũng tính). (`friend` Kết bạn Zalo chuyển
    sang "tối thiểu" 29/12/2026.) Tab "Nhóm to-do" (ghép nhóm cho Nhóm sỉ riêng / Nhóm content / Nhóm tư liệu ảnh) đã bỏ 28/12/2026 (`todo_auto3_v1`; `zl_todo_groups`,
    `zl_group_days` giữ dữ liệu cũ, không dùng nữa).
  - "tối thiểu" — số tự đếm là sàn: sale ghi số nhỏ hơn bị từ chối, số lớn hơn thì giữ (ô thành báo tay, trưởng nhóm chấm — CRM không tự
    chấm); số tự đếm tăng quá số đã ghi thì nâng lên: `friend` Kết bạn Zalo = số người đã đồng ý kết bạn với nick (`zl_friends`, ngày theo
    lúc thành bạn; sale gửi lời mời nhiều hơn thì ghi số lời mời đã gửi);
    `call` Gọi điện khách hàng = số khách khác nhau sale gọi qua Zalo (tin `contentType` call do nick gửi, kể cả khách không nghe máy;
    gọi điện thoại thì sale cộng thêm); `fanpage` Đăng bài Fanpage = số bài fanpage `posted` qua trang Đăng bài do chính sale tạo
    (`fbp_posts.created_by`, ngày theo giờ đăng; không cần nick Zalo); `photo` Nhóm tư liệu ảnh SP đẹp = số bài sale đăng vào nhóm Zalo có
    chữ «TƯ LIỆU» trong tên (`zl_daily.photos`; tin cách nhau ≤ 5 phút là một bài, tin thu hồi không tính, bài qua Đăng bài có tính; không cần
    cài đặt — nick không ở nhóm tư liệu nào (`zl_daily.photo_ok` = 0) thì sale báo tay; bước nâng cấp `todo_auto4_v1` bật ⚡ cho danh sách
    đã lưu).
  - Vẫn báo tay (không có nguồn số): Sản phẩm 24 bài (bài Zalo timeline / tường Facebook), việc Facebook cá nhân, Nhóm sỉ riêng, Nhóm
    content, Chi tiết cuộc gọi, Trả lời
    KH (KPI tính theo Zalo, xem trên), Làm việc nhóm. Việc "khoá" đã có số không nhắc "chưa báo" ở Việc cần làm / bản tin 8h; việc "tối
    thiểu" vẫn nhắc.

## 9. Giao diện (`app/static/index.html`)

- Một file ~1 MB: CSS ở đầu, khung HTML, rồi toàn bộ JS. Định tuyến `#trang` (`hashPage()`), `loadPage()` gọi hàm trùng tên
  khoá trang.
- **Mọi hàm đều toàn cục** → kiểm tra trùng tên trước khi thêm (`tests/test_frontend.py` bắt trùng và chạy `node --check`).
  Tiền tố ví dụ: `ts…` bảng công, `wk…` giao việc, `hm…` nhân sự, `hr…` báo cáo nhân sự ngày, `tdo…` to-do, `tdl…` To-do leader, `bn…` banner, `ev…` sự kiện,
  `evk…` vỏ 2 tab của trang Sự kiện (Lặp lại / Sự Kiện Lớn),
  `kps…` KPI chấm điểm, `xtop…` khách mục tiêu, `prc…` giá riêng, `okr…` OKR, `dt…` đào tạo, `nd…` Data khách mới (tab trong Khách
  tiềm năng, dạng sheet: `ND_COLS` 14 cột đúng thứ tự sheet, `ndMain` vẽ tab (lần "Có cập nhật mới" → `ndReload`), `ndReload` / `ndDraw` cập nhật
  bảng tại chỗ bằng `morphKids` (giữ chỗ cuộn khung, ô đang sửa; đang sửa ô thì chờ — `state.ndEd`), `ndTr` / `ndCell` vẽ dòng / ô (sửa được theo
  `ndCan` = chữ quyền r.can của cột), `ndInOpen` / `ndInDone` ô chữ, `ndPopEdit` / `ndPopSet` ô chọn nổi gắn vào body (`ndHue` màu cố định theo giá
  trị), `ndSaveCell` lưu một ô (`/leaddata/cell`), `ndFilt` / `ndFT` lọc cột (`state.nd.cf`), `ndBar` chip đếm, `ndGroups` nhóm, `ndNewRow` /
  `ndCreate` dòng trống cuối bảng, `ndRep` báo cáo (nút Báo cáo), `ndView` cửa sổ chi tiết, `ndForm` / `ndSave` thêm / sửa,
  `ndImp` / `ndImpPrev` / `ndImpGo` dán Excel, `ndAssign` / `ndBulkBar` chia team / giao sale — trên điện thoại thanh nổi 2 hàng ở đáy màn hình, `#ndList` không giữ transform của hiệu ứng hiện trang, `ndGo` mở từ link `#newdata?f=…&s=…&t=…&id=…`; đổi tài khoản thì `boot()` bỏ `state.nd…`).
- Tiện ích dùng chung: `api(path, {method, body, quiet, done})` (có bộ nhớ tạm cho GET, POST xoá bộ nhớ), `topbar()` +
  `bindTopbar()` (lọc ngày / sale / xuất Excel), `qs()` (tham số from/to/sale), `evModal()` / `closeModal()`, `toast()`,
  `chart()` / `pieChart()` (Chart.js), `sortable()`, `fUpload()` (nén ảnh trước khi tải), `hasPg()`, `can()`, `isMgr()`.
- Cập nhật tức thì: `LIVE_PAGES` ánh xạ khu vực sự kiện (`live.emit(area)`) → trang cần tải lại. `pos`, `banner` → trang Sự kiện, chỉ
  hiện nút "Có cập nhật mới" khi đang xem đúng tab con đó (`evkLive`, cùng cách `ovLive` của Tổng quan); `events` chỉ báo ở tab Sự Kiện Lớn.
  Middleware `backup_after_write` phát một sự kiện cho mỗi thao tác ghi; lưu Hỗ trợ khách có chi phí thì sự kiện đó là khu vực `rq` (báo
  người duyệt), nên đề xuất tự tạo (`request.AUTO_LIVE`) khi gửi / được duyệt / trả lại / từ chối / rút phát thêm `pos` không chữ
  (`request._live_src`) — tab Hỗ trợ khách hiện nút, Tổng quan bỏ số KPI nhớ tạm (`dash._CLEAR_AREAS`). Duyệt xong chi phí hỗ trợ khách
  phát thêm `postrack` (`pos.on_approved`, `live.AREA_WHO`: chỉ tài khoản sale phụ trách trong notify nhận) → trang Công việc hiện nút.
- Tab trong trang ghi vào địa chỉ bằng `history.replaceState` (không gán `location.hash`, không sinh `hashchange`): `#overview?tab=nguoi`,
  `#events?tab=pos` / `banner` / `su-kien-lon` (`mot-lan` là địa chỉ cũ). Link cũ `#pos`, `#banner` (thông báo, Ctrl+K, nút Xem ở KPI tổng hợp) đi qua `posGo` / `bnGo`.
  Data khách mới: link `#newdata?f=<tình trạng>&s=<sale>&t=<team>&id=<data>` (thông báo, chuông, Ctrl+K, Việc cần làm; dựng bằng `ndLnk`) đi qua `ndGo` → có `f` thì bỏ bộ lọc cũ, lọc đúng cột TRẠNG THÁI / NGƯỜI NHẬN / TEAM của bảng (`state.nd.cf`; `f=late` = quá hạn) → `state.ldTab='data-moi'` rồi `#leads`; sự
  kiện khu vực `newdata` chỉ hiện nút cập nhật khi đang xem tab đó hoặc trang Công việc (`ndLive`, `LIVE_PAGES.newdata`).

## 10. Trợ lý ảo LB (Claude)

- `ai.py`: vòng hỏi – đáp, gọi Claude qua SDK `anthropic`, model do quản trị chọn; công cụ chỉ đọc.
- `ai_view.py`: công cụ `crm_view` gọi đúng GET API của từng trang **bằng phiên của người hỏi** (số khớp màn hình, đúng
  quyền). Danh sách `VIEWS` (+ `INTERNAL`) và sổ tay `SO_TAY`. **Thêm trang / báo cáo mới → khai báo vào `VIEWS`.**
- `ai_act.py`: thao tác (giao việc, đặt phòng, ghi chú khách…) chỉ tạo đề xuất, người hỏi bấm Xác nhận mới ghi.
- `ai_brief.py`: cảnh báo chỉ số, bản tin sáng, gửi Zalo.
- Kiểm thử bằng Claude giả lập (`tests/test_ai.py`), không gọi API thật.

## 11. Nhóm bảng dữ liệu chính (`app/db.py`)

| Nhóm | Bảng |
|---|---|
| Từ KiotViet | `customers`, `products`, `invoices`, `invoice_details`, `returns`, `return_details`, `orders`, `cashbook`, `cashflow`, `product_stock`, `product_batches`, `branches`, `users` |
| Tài khoản & quyền | `crm_users`, `roles`, `sale_aliases`, `teams` |
| Khách & bán hàng | `notes`, `leads`, `lead_data` (Data khách mới: data các bộ phận nhập, team / sale được chia, chăm sóc, khách KiotViet đã khớp, nhật ký; sao lưu), `tasks`, `kpi_targets`, `campaign_entries`, `debt_terms` (`days` hạn nợ tab Công nợ, `pen_days` số ngày được nợ chấm phạt, `limit_amount` hạn mức), `debt_terms_log` (nhật ký đổi hạn nợ), `debt_score_rounds` / `debt_score_rows` / `debt_score_edits` / `debt_score_log` (Chấm công nợ: đợt, bản chụp từng khách, sửa tay, nhật ký — sao lưu), `birthday_gifts`, `pos_support`, `cust_profiles`, `care_*`, `cust_sale_log` (lịch sử đổi sale), `gift_rules` (luật hàng tặng đọc từ sheet, theo phiên bản), `gift_fixes` (sửa tay luật hàng tặng), `gift_manual` (sửa tay / thêm tay / ẩn dòng của bảng hàng tặng) |
| Công việc sale | `todo_checks`, `tdl_forms` / `tdl_grades` / `tdl_confirms` / `tdl_reviews` / `tdl_auto` / `tdl_remind` (To-do leader: mẫu, BGĐ chấm, Đã xem báo cáo ngày, review 1-1, kết quả tự chấm đã chốt, dấu đã nhắc — sao lưu), `kpi_debt_daily`, `kpi_day_manual`, `kpi_plan` (trọng số / chỉ tiêu chung / trần theo tháng), `kpi_close` (bản chốt KPI tháng), `kpi_close_log` (nhật ký chốt / mở lại), `kpi_month_manual` / `kpi_month_manual_log` (kế toán sửa % Công nợ đạt cả tháng từng sale + nhật ký — sao lưu), `banner_campaigns`, `banner_rows` (Chiến dịch banner, hiện ở Sự kiện → Lặp lại), `cn_posts`, `cn_people` |
| Nội bộ | `work_*`, `kpi_goals`, `kpi_vals`, `kpi_logs`, `kpi_board`, `dept_docs`, `ts_*`, `hr_*`, `rooms`, `room_bookings`, `tools`, `training_courses`, `training_items`, `fbp_pages`, `fbp_people`, `fbp_products`, `fbp_posts` (Đăng bài) (tệp ở thư mục `training/`, xem mục 5) |
| Sự kiện & quy trình | `events`, `event_*`, `wf_templates`, `wf_tickets`, `wf_log`, `wf_files`, `base_stages`, `base_jobs`, `pack_scans` |
| Ra mắt sản phẩm | `launches` (lần ra mắt: ngày D, trạng thái, người điều phối, vai → tài khoản, `rev`), `launch_products`, `launch_tasks` (việc / mốc nhắc / mốc: vai, người phụ trách, hạn tương đối, phụ thuộc, tệp cần nộp, `told` dấu đã nhắc), `launch_files` (tệp `lc.…` hoặc link, xoá mềm), `launch_log` (nhật ký + trao đổi; trao đổi đã xoá = `comment_del`, không hiện) — sao lưu cả 5, trợ lý không đọc thẳng (`ai.DENY_TABLES`, chỉ qua `/api/launch`; bảng chuông `notifications` cũng chặn — chuông có tên sản phẩm chưa ra mắt, nội dung trao đổi); meta `launch_frame` (khung mẫu), `launch_roles` (cài đặt vai), `launch_v1` |
| Đề xuất | `rq_groups`, `rq_requests`, `rq_log`, `rq_files`, `rq_versions`, `rq_drafts`, `rq_rounds`, `rq_changes`; tài khoản nguồn chi ở `meta` khoá `rq_accounts` (không để ở bảng: trợ lý ảo đọc được bảng) |
| OKR | `okr_*` |
| Zalo sale | `zl_accounts` (nick ↔ tài khoản CRM, ghép tay; `gone` = lúc nick biến mất khỏi máy Zalo), `zl_msgs` (metadata tin, không nội dung, giữ 45 ngày), `zl_convs`, `zl_status`, `zl_friends`, `zl_turns` (lượt khách, miễn), `zl_daily` (số ngày × nick, sale chụp tại ngày đó, cả số khách đã gọi Zalo), `zl_posts` (lượt đăng nhóm Zalo), `zl_labels` (bộ nhớ đệm thẻ phân loại Zalo của nick, không sao lưu — đọc lại được), `zl_group_pick` (sửa tay ngoại lệ nhóm tính trả lời từng nick, `mode` include / exclude, nhập tay), `zl_owner_alias` (tên viết tắt của sale trong tên nhóm ghép tay), `zl_groups` (bộ nhớ đệm danh sách nhóm của nick, không sao lưu), `zl_todo_groups` / `zl_group_days` (tab Nhóm to-do cũ, đã bỏ — giữ dữ liệu cũ); sao lưu: `zl_accounts`, `zl_turns`, `zl_daily`, `zl_posts`, `zl_group_pick`, `zl_owner_alias`, `zl_todo_groups`, `zl_group_days`; meta `zl_base_url`, `zl_read_key`, `zl_send_key`, `zl_cfg`, `todo_auto2_v1`, `todo_auto3_v1`, `todo_auto4_v1` |
| Khác | `meta` (cài đặt dạng khoá – giá trị JSON), `sync_log`, `ai_log`, `ai_brief`, `ai_actions` |

## 12. Chạy, kiểm thử, triển khai

```bash
pip install -r requirements.txt
ADMIN_USER=admin ADMIN_PASSWORD=admin DB_PATH=/tmp/crm.db DATABASE_URL= python -m uvicorn app.main:app --port 8077
pip install -r requirements-dev.txt
python -m pytest -q
```

- Không có thông tin KiotViet thì đồng bộ báo lỗi, các phần nội bộ vẫn chạy.
- Sửa logic quyền / công / lịch / gộp tên sale → thêm bài kiểm tra; sửa giao diện → chạy máy, mở trình duyệt xem luồng vừa sửa.
- Triển khai: `git push origin main` → Railway: Settings → Check for updates → Update (Railway không tự deploy). Trang tĩnh có
  tên hàm mới nghĩa là bản mới đã lên. Chỉ bản thật ghi sao lưu Postgres; CRM chạy với `CRM_ENV=test` hoặc trên
  Render tự ở chế độ thử chỉ đọc.
- Đổi địa chỉ CRM → mọi người kéo lại nút dấu trang (chấm công, Facebook), sửa Apps Script HCNS, bật lại webhook bot Zalo.

## 13. Thuật ngữ

| Từ | Nghĩa |
|---|---|
| Khách sếp / khách sale | Khách do ban giám đốc trực tiếp chăm (`customers.is_boss`) / khách của sale |
| Hàng ĐQ mới / cũ | Hàng độc quyền mới / cũ theo nhãn hiệu mã hàng trên KiotViet |
| Team | Nhóm sale theo trưởng nhóm (bảng `teams`, Bảng doanh số → Xếp team) |
| To-do list sale | Danh sách việc hằng ngày của sale (chào hàng, đăng bài, gọi điện, kết bạn…), chấm ĐẠT / CHƯA ĐẠT |
| To-do leader | Việc của trưởng nhóm sale theo 4 bước: mục tiêu, kế hoạch, bám sát & điều chỉnh, review & rút kinh nghiệm; tính vào KPI từ 01/2027 |
| Bảng giá nền | Bảng giá nhóm mà khách đang theo (Chung, A2, Megalive, A1, A, VVIP/VIP) |
| Base | Base Workflow (base.vn) — hệ thống quy trình đơn hàng đang dùng song song |
