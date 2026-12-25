# CRM bổ trợ KiotViet

Ứng dụng web nhỏ, tự đồng bộ dữ liệu từ KiotViet (Public API) về cơ sở dữ liệu riêng và
tính sẵn các báo cáo mà kế toán đang phải làm tay:

| Trang | Nội dung |
|---|---|
| Tổng quan | Doanh số, số hoá đơn, khách có mua, đơn hàng trong kỳ; so với kỳ trước; sinh nhật 7 ngày tới |
| Khách theo sale | Mỗi sale: tổng khách, khách mới, khách có mua, khách mất, khách ngừng mua, doanh số, so kỳ trước |
| Biến động KH | Theo tháng: khách mới / quay lại / ngừng mua, tăng giảm ròng, doanh số |
| Doanh số KH | Từng khách: doanh số kỳ này vs kỳ trước, phân nhóm (VIP, giảm mua, ngừng mua, mua lần đầu), công nợ |
| Hàng nhanh/chậm | Từng mặt hàng: SL bán, tốc độ bán/ngày, tồn kho, số ngày tồn còn, vốn đọng, phân loại nhanh/chậm/không bán |
| Hành trình đơn | Phễu đơn hàng → hoá đơn → giao hàng, thời gian xử lý, đơn đang kẹt, theo sale, theo kênh |
| Sinh nhật KH | Khách có sinh nhật trong N ngày tới, kèm sale phụ trách, SĐT, mua gần nhất |
| Bảng doanh số | Mô phỏng bảng Excel của cửa hàng: nhóm theo team, tách khách sếp khỏi khách sale, chia nhóm hàng (thông thường / độc quyền mới / độc quyền cũ / tồn lâu - cận date), doanh số bán cho khách mới, % KPI, ĐẠT / K ĐẠT |
| Công việc | 3 tab: **Việc cần làm** (lọc quá hạn / hôm nay / sắp tới; bấm vòng tròn để ghi kết quả, bấm dòng việc để dời hạn hoặc bỏ), **Gợi ý từ hệ thống** (thêm từng khách hoặc cả nhóm), **Đã xong**. Gợi ý tự động: sinh nhật, đến kỳ mua lại (theo chu kỳ mua TB của từng khách), khách giá trị đang ngừng mua |
| KPI sale | Chỉ tiêu tháng (doanh số, KH mới, KH có mua), % đạt, dự báo cuối tháng, bảng xếp hạng |
| Khách tiềm năng | Lead chưa có trên KiotViet: nguồn, sale, phễu Mới → Đã liên hệ → Đang tư vấn → Chốt/Thất bại, lý do thất bại, tỷ lệ chốt theo sale/nguồn, dán từ Excel, tự nhận diện khi SĐT đã có trên KiotViet |
| Sự kiện | 2 tab. **Lặp lại**: hoạt động làm đi làm lại — Hỗ trợ khách (đi điểm bán, tặng quà trải nghiệm, khách lên VP ký HĐ: chi phí và doanh số mua lại sau đó), Chiến dịch banner (khách đã được gửi content, link bài khách đăng). **Một lần**: điều phối liên phòng ban cho một sự kiện (vd RCD, sự kiện Hàn Quốc): mục tiêu chung + chỉ tiêu (data mới, khách mua, doanh số, bài hashtag, trần chi phí) tự tính số thực tế; 6 bước, mỗi việc ghi phải chờ việc nào của phòng khác và góp vào chỉ tiêu nào; xong việc tự ghi **bàn giao** cho phòng nhận; **cổng duyệt** của BGĐ chặn chuyển bước; bảng "các phòng đang ở đâu", điểm nghẽn, trao đổi ngay trong việc, ngân sách theo phòng, bài học và nhân bản quy trình cho sự kiện sau; khách sau sự kiện nối KiotViet theo SĐT. Việc trễ hạn hiện ở trang Tổng quan |
| Giao việc & KPI | Giao việc nội bộ theo phòng (bật sẵn HCNS, MKT; quản trị bật thêm phòng), làm theo bảng HCNS: mỗi việc có độ khó 1–5 × thời lượng chuẩn (giờ); bảng **Kanban** Mới giao → Đang làm → Chờ duyệt → Đã xong, kéo thả để nhận việc / báo hoàn thành (kèm link kết quả) / duyệt, trả về cần sửa có lý do; tự tạo việc khi sếp giao miệng; việc định kỳ hằng ngày / tuần / tháng tự sinh; **KPI năng suất** = giờ đã làm ÷ giờ khoán (8 giờ T2–T6, 4 giờ T7), xếp loại A–D, điểm năng lực L1–L5, điểm thực tế theo hệ số hạn / số lần sửa / hoàn thành tốt, quản lý cộng % giờ nhân viên. Nhân viên chỉ thấy việc & KPI của mình; Trưởng phòng (quyền *Quản lý giao việc*) thấy và duyệt cả phòng; BGĐ / Quản trị thấy mọi phòng. Các phòng: HCNS, Marketing, Kế toán, Kho / Thu mua, Kinh doanh (BGĐ / Quản trị chọn phòng trên bảng và KPI). **Chạy song song với Google Sheet**: dán link file vào Cài đặt phòng (chia sẻ quyền Xem cho service account) → CRM đọc tab GIAO VIỆC (cả việc cũ CU-…) và VIỆC ĐỊNH KỲ, tự đồng bộ 30 phút một lần; việc lấy từ sheet chỉ xem + tính KPI trên CRM, mẫu định kỳ lấy về ở trạng thái tắt; tên người trong sheet tự khớp tài khoản (không phân biệt dấu, Ms./Sếp), tên lạ thì ghép tay. Không ghi gì sang sheet |
| Công cụ ngoại vi | Các công cụ nhỏ chạy ở nơi khác (Sáng kiến & Cảm ơn, Ghép thư mời, Ảnh sang link, Form RCD, Tìm ảnh AI, Báo cáo TikTok…) gom về một tab; mọi tài khoản đều dùng được, mở ngay trong CRM (trang chặn nhúng thì mở tab mới). Quản trị thêm / sửa danh sách. Có sẵn công cụ nội bộ **Đặt lịch phòng họp**: tình trạng từng phòng lúc này, lịch tuần (bấm ô trống để đặt), chặn trùng giờ cùng phòng và báo ai đã đặt, lặp hằng tuần, người đặt / quản trị sửa – huỷ, quản trị thêm phòng |

Mọi báo cáo đều **xuất Excel** (nút ⬇ Excel), lọc theo khoảng ngày và theo sale.
Bấm vào tên khách để xem hồ sơ: lịch sử hoá đơn, hàng hay mua, doanh số theo tháng, ghi chú CRM, gán lại sale.

## Cài đặt (Windows, không cần Docker)

1. Cài Python 3.11+ từ https://www.python.org/downloads/ (tick "Add Python to PATH").
2. Giải nén thư mục này, mở file `.env` (copy từ `.env.example` nếu chưa có) và điền:
   - `KIOT_RETAILER`, `KIOT_CLIENT_ID`, `KIOT_CLIENT_SECRET` — lấy ở KiotViet: Thiết lập → Kết nối API
   - `ADMIN_USER` / `ADMIN_PASSWORD` — tài khoản quản trị CRM
   - `MONEY_UNIT=1000` nếu cửa hàng nhập giá theo nghìn đồng (như hiện tại)
3. Chạy `run.bat`. Trình duyệt sẽ mở http://localhost:8000 — đăng nhập bằng tài khoản quản trị.
4. Lần đầu CRM tự tải toàn bộ dữ liệu (khoảng 10–15 phút với ~30.000 hoá đơn), sau đó tự đồng bộ
   phần thay đổi theo chu kỳ chọn ở trang Cài đặt (5–60 phút, mặc định `SYNC_INTERVAL_MIN` = 30). Có thể bấm "Đồng bộ ngay" ở trang Cài đặt.

Để nhiều người cùng dùng, chạy trên 1 máy luôn bật (hoặc VPS) rồi mọi người vào `http://<ip-máy-đó>:8000`.

## Cài bằng Docker (máy chủ / VPS)

```bash
cp .env.example .env   # rồi sửa .env
docker compose up -d --build
```

## Tài khoản & phân quyền

Quản trị tạo tài khoản cho từng người ở **Cài đặt → Tài khoản** (tên đăng nhập, nhóm quyền, phòng ban, tên sale, khoá / mở, đặt lại mật khẩu).
Mỗi người tự đổi mật khẩu ở góc dưới menu. Tài khoản quản trị gốc nằm trong `.env` (`ADMIN_USER` / `ADMIN_PASSWORD`), dùng để cứu hộ.

Quyền gắn theo **nhóm quyền**, chỉnh ở **Cài đặt → Phân quyền theo nhóm**:
- **Trang được xem**: tích từng trang trong menu; API của trang không được tích bị chặn ở máy chủ.
- **Phạm vi dữ liệu theo sale**: *Tất cả* · *Team của mình* (theo Xếp team) · *Chỉ của mình* (theo tên sale của tài khoản).
- **Việc của từng người** (trang Công việc, ai cũng có): mỗi người chỉ thấy việc được giao cho mình; Trưởng nhóm (phạm vi *Team*) thấy thêm việc cả team; tích quyền *Xem việc của mọi người* (mặc định: Quản trị, Ban giám đốc) mới thấy tất cả. Chỉ được giao việc cho người trong phạm vi của mình, sửa / xong / dời việc của người ngoài phạm vi bị chặn ở máy chủ.
- **Thao tác**: quản lý dữ liệu (KPI, gán sale, xếp team, khách sếp, thưởng chiến dịch), điều phối sự kiện, xuất Excel, đồng bộ KiotViet.

Nhóm có sẵn: Quản trị, Ban giám đốc, Kế toán, Trưởng nhóm sale, Sale, Marketing, Kho / Thu mua, HCNS — sửa được, thêm được nhóm mới.
Đổi quyền, khoá tài khoản có hiệu lực ngay; đổi / đặt lại mật khẩu thì các phiên đăng nhập cũ bị đăng xuất.
Sai mật khẩu 5 lần liền thì tài khoản bị tạm khoá đăng nhập 5 phút. Mật khẩu lưu dạng băm PBKDF2.

## Cách CRM xác định "sale phụ trách"

Theo quy ước của cửa hàng, sale được ghi ở **đuôi tên khách** sau dấu `-`
(vd `Vip Chị Xuân - My Lybyn` → sale **My**; `Minh Phúc-TLL LB` → **TLL**).
Các từ `Lybyn`, `LB` được bỏ qua. Khách không có đuôi tên → lấy nhân viên bán nhiều hoá đơn nhất cho khách đó.
Tại Cài đặt → **Bí danh sale**, gộp các cách viết khác nhau (`Linh`, `TLL`, `Linh Lybyn`) về một tên.
Có thể gán tay từng khách trong hồ sơ khách (ưu tiên cao nhất).

## Hai cách tính doanh số sale

- **Theo sale phụ trách khách** (đuôi tên khách): doanh số của khách thuộc về sale phụ trách, bất kể ai lên hoá đơn.
- **Theo người bán trên hoá đơn** (`soldByName` của KiotViet): giống cách bảng Excel của cửa hàng đang tính.

Chuyển qua lại bằng ô chọn ở đầu trang **Bảng doanh số**; lựa chọn được ghi nhớ.

Trong Cài đặt còn có: **Xếp team** (gom sale thành team), **Khách sếp** (đánh dấu khách tách riêng khỏi doanh số sale),
và **Nhóm hàng cho báo cáo** (ánh xạ Nhãn hiệu của KiotViet sang 4 cột nhóm hàng).

"Bán cho khách mới" = doanh số từ khách có hoá đơn **đầu tiên** rơi vào kỳ đang xem.

Đổi cách nhận diện bằng `SALE_SOURCE` trong `.env`: `auto` (mặc định) | `name` | `group` | `created_by` | `invoice` | `manual`.

## Định nghĩa chỉ số

- **Kỳ trước** = khoảng ngày có cùng độ dài ngay trước kỳ đang chọn.
- **KH có mua** = có ít nhất 1 hoá đơn *Hoàn thành* trong kỳ. **KH mất** = có mua kỳ trước nhưng không mua kỳ này.
- **KH ngừng mua** = lần mua gần nhất cách đầu kỳ quá `CHURN_DAYS` ngày (mặc định 90).
- **Hàng nhanh (sắp hết)**: tồn < 14 ngày bán. **Chậm**: tồn > 90 ngày bán. **Tồn không bán**: còn tồn nhưng không bán trong kỳ.
- **Vốn đọng** = tồn × giá vốn (hoặc giá bán nếu không có giá vốn).
- Hoá đơn *Đã hủy* không tính vào doanh số.

## Cấu trúc

```
app/main.py      API web (FastAPI) + đăng nhập + xuất Excel
app/sync.py      Đồng bộ KiotViet → SQLite (tăng dần, tự chạy theo lịch)
app/kiot.py      Client KiotViet Public API
app/reports.py   Toàn bộ công thức báo cáo (SQL)
app/static/      Giao diện (1 file HTML + Chart.js)
data/crm.db      Cơ sở dữ liệu (SQLite) — sao lưu file này là đủ
```

## Dữ liệu nhập tay

Ghi chú, công việc, KPI, khách tiềm năng, sự kiện (việc, khách, ngân sách, trao đổi), bí danh sale, tài khoản CRM đều lưu trong `data/crm.db`.
Trên Render gói Free, ổ đĩa bị xoá mỗi lần deploy → cần gắn **Disk** (Mount Path `/opt/render/project/src/data`) để giữ lại.

## Bảo mật

- Không chia sẻ `.env` (chứa Client Secret). Nếu đã lộ, vào KiotViet → Kết nối API → Chỉnh sửa → tạo mã mới.
- Đổi `SECRET_KEY` thành chuỗi ngẫu nhiên trước khi dùng thật.
- Nếu mở ra Internet, đặt sau HTTPS (Caddy/Nginx) hoặc dùng VPN.
