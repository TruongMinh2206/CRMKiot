"""Zalo sale: kiểm soát tin nhắn của sale trên nick Zalo công ty cấp, tự điền số to-do Zalo, đo tốc độ trả lời khách và đăng bài
vào NHÓM Zalo từ trang Đăng bài.

Máy Zalo (ZL-CRM, chạy ẩn trên cùng VPS, không có tên miền, không ai đăng nhập) giữ phiên Zalo của các nick. CRM KÉO số từ máy Zalo
(GET /api/public/lb/…, khoá đọc), không chờ máy Zalo đẩy sang. CRM chỉ lưu metadata (giờ nhắn, ai gửi, loại tin, tên khách) — KHÔNG lưu
nội dung tin; người được xem mở hội thoại thì CRM lấy nội dung từ máy Zalo lúc đó và trả thẳng cho trình duyệt.

* Vòng nền (không chạy ở bản thử): mỗi 5 phút trong khung giờ kéo số (mặc định 06:30–22:00) lấy danh sách nick, lịch kết nối, tin mới
  LƯU từ lần trước (capturedAfter = mốc lưu lần trước − 2 phút, giờ gửi tới 7 ngày trước — tin máy Zalo nạp bù sau khi nick kết nối lại
  vẫn được đọc và ngày của nó được tính lại; mốc lưu ở meta zl_cursor), bạn mới; gom hết vào bộ nhớ rồi mới ghi (không giữ khoá ghi SQLite
  khi gọi mạng). 06:30 chốt ngày hôm qua: lấy lại đủ tin của ngày đó, tính lần cuối số to-do. Nick bị gỡ khỏi máy Zalo: đánh dấu gone.
* Lượt khách: chat 1-1 (trừ hội thoại gắn thẻ nội bộ ở ⚙) và NHÓM KHÁCH (nhóm gắn thẻ Zalo nhóm khách — mặc định thẻ có chữ "KHÁCH"),
  tin đầu tiên của khách sau tin của nick (hoặc đầu hội thoại); trong nhóm khách, "khách" = thành viên không phải nick công ty (senderUid
  khác mọi zaloUid của máy Zalo). Trả lời = tin đầu tiên sau đó do sale gửi (senderType self, sentVia user — tin tự động không tính); trong
  nhóm khách, tin của nick công ty khác (quản lý / nick khác cùng nhóm, trừ bài tự đăng) cũng là công ty đã trả lời.
  Nhóm cộng đồng / nhóm khác không ghi nhận: CRM chỉ lấy tin của chính nick trong các nhóm đó (đếm "Nhóm cộng đồng Zalo"), không lưu tin
  của thành viên khác — đọc /messages bằng groupSelfOnly + fullGroupIds = id các NHÓM khách (groups của thẻ, không phải UID khách 1-1). Độ trễ tính bằng PHÚT LÀM VIỆC của sale: ca ở Bảng công (hoặc giờ cố định ở
  ⚙), trừ nghỉ trưa, bỏ ngày lễ / ngày nghỉ cả ngày, nghỉ nửa ngày thì chỉ nửa còn lại; khách nhắn ngoài giờ thì đồng hồ chạy từ lúc vào
  ca kế tiếp. ≤ 30 phút làm việc = đúng hạn, quá = chậm (cả khi chưa trả lời mà đã quá hạn). Nick mất kết nối trong lúc đang chờ thì
  "thiếu dữ liệu" (có thể sale đã trả lời trên điện thoại mà máy Zalo không nhận được), không bao giờ tính chậm. Quản lý / trưởng nhóm
  miễn được một lượt (ghi lý do).
* To-do: việc ⚡ (zsrc) tự điền số đã làm (greet = số khách 1-1 khác nhau sale tự nhắn, trừ hội thoại gắn thẻ nội bộ; group = số NHÓM
  CỘNG ĐỒNG khác nhau sale nhắn / đăng ít nhất 1 tin; friend = số bạn mới; call = số khách gọi qua Zalo; fanpage = bài đăng qua trang Đăng
  bài) — trạng thái "đã báo", người chấm / quy tắc 48 giờ như việc báo tay; ô người đã chấm hoặc đã sửa số tay thì không đụng tới. Nick mất
  kết nối quá lâu trong giờ làm mà số chưa đủ KPI thì không tự điền (sale báo tay). Các việc khác (nhóm Facebook, bài sản phẩm, nhóm sỉ…)
  sale báo tay.
* KPI "Trả lời KH" (kpi_score) từ tháng kpi_from (≥ 01/2027): % lượt khách được trả lời đúng hạn; tháng đã chốt giữ bản chụp.
* Thẻ phân loại Zalo của nick (Nội Bộ Cty, KHÁCH VIP, NHÓM CỘNG ĐỒNG CHÀO HÀNG…; GET /labels, chỉ đọc — bộ nhớ đệm zl_labels, đọc lại mỗi
  15 phút): tab Tin nhắn lọc theo loại hội thoại (khách chat riêng / nhóm / tất cả) và theo thẻ; ⚙ chọn ba bộ thẻ (Rules): thẻ nội bộ
  "không tính" (skip_labels — thắng mọi bộ khác), thẻ nhóm khách cần theo dõi trả lời (cust_labels, None = thẻ có chữ "KHÁCH"), thẻ nhóm
  cộng đồng (comm_labels, None = thẻ có chữ "CỘNG ĐỒNG"; nick chưa có thẻ nào như vậy thì mọi nhóm trừ nhóm khách / nội bộ là nhóm cộng
  đồng). Lượt khách của hội thoại gắn thẻ nội bộ / của nhóm thôi gắn thẻ nhóm khách được đánh dấu (zl_turns.skip_label), không bao giờ là
  chậm, không vào KPI; áp cho tháng này và tháng trước nếu chưa chốt KPI; số to-do tính lại cho các ngày chưa chốt.
* HAI PHẦN TÍNH TÁCH BẠCH:
  A. KPI / To-do (HOẠT ĐỘNG) = đủ mọi việc sale làm trên nick, KHÔNG BAO GIỜ lọc theo nhóm của ai / Chọn nhóm / bộ lọc tab Tin nhắn: Zalo
     cá nhân (khách 1-1 khác nhau sale nhắn, trừ hội thoại gắn thẻ nội bộ), Nhóm cộng đồng Zalo (số nhóm cộng đồng khác nhau đã nhắn — theo
     thẻ), Kết bạn, Gọi điện (cuộc gọi Zalo), Fanpage (Đăng bài) và Nhóm tư liệu ảnh = số bài sale đăng vào nhóm có chữ «TƯ LIỆU» trong TÊN
     nhóm (không cần cài đặt; nick không ở nhóm tư liệu nào thì sale báo tay).
  B. TRẢ LỜI KHÁCH (Trả lời chậm, % đúng hạn, KPI Trả lời KH) = CHỈ khách của chính sale đó: chat 1-1 (trừ thẻ nội bộ) + nhóm khách CỦA
     SALE ĐÓ. Nhóm của ai tự nhận theo TÊN nhóm (owner_short): tên kết thúc bằng «– <tên viết tắt> LyByn» là nhóm của sale có tên viết tắt
     đó (tên sale, tên gọi ở sale_aliases, hoặc quản lý ghép một lần ở zl_owner_alias) — chỉ nick của sale đó có lượt khách, nick khác trong
     nhóm thì không (nick công ty khác trả lời vẫn là công ty đã trả lời). Nhóm không có đuôi tên đó (hoặc tên viết tắt chưa nhận ra / ⚙ tắt
     owner_by_name): theo thẻ nhóm khách của nick như trên. Nhóm cộng đồng / nhóm tư liệu không bao giờ tính trả lời. Nick Zalo › Sửa ngoại lệ
     (zl_group_pick, quản lý, dùng chung) chỉ để SỬA NGOẠI LỆ cho từng nick: include = tính cho nick này (nick khác chỉ tính tự động thì thôi
     tính nhóm đó; hai nick cùng include thì mỗi nick tính lượt riêng), exclude = không tính cho nick này; thẻ nội bộ thắng tất cả. Nhóm mới
     tính được đọc bù như nhóm mới gắn thẻ; nhóm thôi tính như nhóm thôi gắn thẻ. Tên nhóm của mọi nhóm lấy từ GET /groups (bộ nhớ đệm
     zl_groups, đọc lại mỗi LABEL_PULL phút).
* Đăng bài → nhóm Zalo: bài đã duyệt có thêm nơi đăng "Nhóm Zalo" (nick + các nhóm), tới giờ CRM gọi POST /groups/post bằng khoá gửi;
  bản thử chặn; giới hạn số lượt / nick / ngày, số nhóm / lượt, khoảng cách giữa hai lượt. Không bao giờ đăng lên trang cá nhân.
Khoá đọc / khoá gửi do quản trị dán (meta), không bao giờ trả ra giao diện."""
import asyncio
import json
import logging
import os
import re
import threading
import unicodedata
import uuid
import time as _time
from datetime import date, datetime, time, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from . import config, db, live, work
from .main_auth import can, current_user, is_admin, team_names

router = APIRouter(prefix="/api/zalo")
post_router = APIRouter(prefix="/api/dangbai/zalo")       # nơi đăng "Nhóm Zalo" của trang Đăng bài (quyền trang dangbai)
log = logging.getLogger("zalo")

DEFAULT_BASE = "http://zl-engine:3000"                     # máy Zalo trên mạng Docker chung của VPS
API = "/api/public/lb"
VN = timezone(timedelta(hours=7))
KEEP_DAYS = 45                 # giữ metadata tin nhắn (không có nội dung) 45 ngày
OPEN_DAYS = 3                  # tối đa 3 ngày chưa chốt được tính lại mỗi lượt
CLOSE_AT = "06:30"             # chốt ngày hôm qua
EVERY = 300                    # vòng nền 5 phút
PAGE = 1000
MAX_PAGES = 40                 # mỗi lượt tối đa 40 trang × 1000 tin (còn nữa thì lượt sau đọc tiếp từ con trỏ)
LATE_DAYS = 7                  # tin lưu muộn có giờ gửi tới 7 ngày trước vẫn được đọc, ngày đó được tính lại
CAP_OVERLAP = 120              # giây: đọc lại phần lưu sát mốc lần trước (máy Zalo ghi xong giao dịch chậm vài giây)
TODO_EMIT_EVERY = 30           # phút: báo "có số to-do mới" cho trình duyệt tối đa 30 phút / lần (lấy số tay / chốt ngày thì báo ngay)
SENDING_STALE = 20             # phút: bài kẹt "đang gửi" quá lâu (máy chủ khởi động lại giữa chừng) → báo lỗi, gửi lại không trùng
MIN_KEY = 24                   # khoá máy Zalo tối thiểu 24 ký tự (máy Zalo từ chối khoá ngắn hơn)
HORIZON = 21                   # tìm giờ làm việc kế tiếp trong 21 ngày (sale nghỉ dài)
LATE_HOURS = 3                 # bài Zalo quá giờ hẹn 3 tiếng (máy chủ tắt) thì không đăng bù
ENGINE_MAX_GROUPS = 50
CONV_DAYS = 90                 # danh sách hội thoại ở tab Tin nhắn: 90 ngày gần nhất
CONV_FETCH = 500               # tab Tin nhắn: mỗi loại (chat riêng / nhóm) lấy tối đa 500 hội thoại mới nhất từ máy Zalo để đếm và lọc
CONV_TTL = 20                  # giây: danh sách hội thoại của nick giữ trong bộ nhớ khi chỉ đổi bộ lọc / gõ tìm (mở tab = hỏi lại máy Zalo)
LABEL_TTL = 120                # giây: thẻ phân loại của nick đọc lại từ máy Zalo tối đa 2 phút / lần khi xem (bảng zl_labels làm bộ nhớ đệm)
LABEL_PULL = 15                # phút: vòng lấy số đọc lại thẻ của các nick (nhóm khách / nhóm cộng đồng / nội bộ)
LABEL_REF_GAP = 20             # giây: hai lần bấm "Lấy thẻ mới" của một nick (máy Zalo hỏi lại Zalo) cách nhau ít nhất
MAX_SKIP_LABELS = 20           # ⚙: tối đa 20 tên thẻ mỗi bộ (nội bộ / nhóm khách / nhóm cộng đồng)
CUST_WORD, COMM_WORD = "KHÁCH", "CỘNG ĐỒNG"   # mặc định (⚙ chưa chọn thẻ cụ thể): thẻ có chữ này (không phân biệt dấu, hoa thường)
GROUP_OFF = "-"                # zl_turns.skip_label của lượt trong nhóm đã thôi gắn thẻ nhóm khách (không theo dõi trả lời nữa)
BACKFILL_PAGES = 10            # nhóm vừa gắn thẻ nhóm khách: đọc lại tin của nhóm từ đầu khoảng chưa chốt (10 trang / lượt, chưa hết thì
                               # lượt sau đọc tiếp từ con trỏ — chỉ coi là đã đọc khi hết trang)
FULL_GROUPS_MAX = 400          # máy Zalo nhận tối đa 400 id nhóm / lần ở fullGroupIds (nhiều hơn: chia lượt đọc theo nick)
FULL_GROUPS_VER = (3, 3, 4, 4)  # máy Zalo từ bản 3.3.4-lb.4 có senderUid + groupSelfOnly&fullGroupIds (bản cũ: đọc cả tin nhóm như trước)
CO_REPLY_GAP = 120             # giây: tin nick công ty khác trong nhóm khách trùng (± 2 phút) bài tự đăng của nick đó → không phải trả lời
LABEL_NAME_MAX = 100           # tên thẻ Zalo tối đa 100 ký tự (cùng giới hạn khi đọc thẻ từ máy Zalo và khi lưu ⚙)
MAX_PICK = 2000                # Nick Zalo › Sửa ngoại lệ: tối đa 2000 nhóm sửa tay (thêm / bỏ) / nick
GROUP_NAME_MAX = 200           # tên nhóm Zalo lưu tối đa 200 ký tự
MODES = ("include", "exclude")  # zl_group_pick.mode: include = tính trả lời cho nick này, exclude = không tính cho nick này
OWNER_RE = re.compile(r"[\-‐-―]\s*([^\-‐-―]*?\S)\s*ly\s?byn[\W_]*$", re.I)   # «… – Tèo LyByn» → "Tèo"
OWNER_TAG = "LyByn"            # chữ cuối tên nhóm khách theo quy ước đặt tên (không phân biệt hoa thường)
PHOTO_WORD = "TƯ LIỆU"         # nhóm có chữ này trong tên = nhóm tư liệu ảnh (to-do "Nhóm tư liệu ảnh SP đẹp" tự đếm số bài)
PHOTO_GAP = 5                  # phút: các tin sale gửi vào nhóm tư liệu cách nhau không quá 5 phút là MỘT bài (ảnh + chữ của một bài)
SHORT_MAX = 40                 # tên viết tắt của sale trong tên nhóm tối đa 40 ký tự
KINDS = {"user": "Khách (chat riêng)", "group": "Nhóm", "all": "Tất cả"}
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{3,8}$")
POST_OK = ("approved", "posting", "posted", "failed")     # bài đã duyệt (fanpage đăng lỗi vẫn gửi nhóm Zalo — hai nơi đăng độc lập)
POST_SQL = ",".join(f"'{x}'" for x in POST_OK)
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
GROUP_ID_RE = re.compile(r"^[0-9A-Za-z_-]{1,64}$")   # id nhóm máy Zalo nhận ở fullGroupIds (sai dạng → 400 cả lượt đọc: bỏ id lạ)
KEY_SRC = {"zl_greet": "greet", "zl_group": "group", "add_zl": "friend",        # việc mặc định ⚡ → chỉ số tự đếm
           "call_cust": "call", "post_page": "fanpage", "grp_photo": "photo"}
# Định nghĩa từng chỉ số (hiện ở tên cột / ô / hộp báo cáo To-do); {…} điền theo ⚙ — xem defs()
ZSRC = {"greet": "Số khách khác nhau sale tự nhắn trong ngày (chat 1-1 trên nick công ty, tin do sale gửi — tin tự động, cuộc gọi{internal} "
                 "không tính)",
        "group": "Số nhóm cộng đồng Zalo khác nhau sale nhắn / đăng ít nhất 1 tin trong ngày (nick công ty; tính đủ, không phụ thuộc nhóm của "
                 "ai). Nhóm cộng đồng = nhóm gắn {comm}; nick chưa có thẻ đó thì tính mọi nhóm, trừ nhóm khách ({cust} hoặc tên nhóm "
                 "«… – tên LyByn»), nhóm tư liệu{internal_g}",
        "friend": "Số người đã đồng ý kết bạn Zalo với nick công ty trong ngày — là số tối thiểu: sale gửi lời mời nhiều hơn (người chưa "
                  "đồng ý) thì ghi số lời mời đã gửi, lớn hơn",
        "call": "Số khách khác nhau sale gọi qua Zalo trong ngày (cuộc gọi đi từ nick công ty, kể cả khách không nghe máy) — là số tối "
                "thiểu: gọi thêm bằng điện thoại thì sale ghi số lớn hơn",
        "fanpage": "Số bài fanpage đã đăng qua trang Đăng bài trong ngày do chính sale tạo — là số tối thiểu: đăng thêm ngoài CRM thì sale "
                   "ghi số lớn hơn",
        "photo": "Số bài sale đăng trong ngày vào nhóm Zalo có chữ «TƯ LIỆU» trong tên nhóm (nick công ty; các tin gửi cách nhau không quá "
                 "{photo_gap} phút là một bài) — là số tối thiểu: đăng thêm bằng Zalo khác thì sale ghi số lớn hơn. Nick không ở trong nhóm tư "
                 "liệu nào thì sale báo tay"}
# "min": số tự đếm là tối thiểu, sale ghi số lớn hơn được (ô thành báo tay, trưởng nhóm chấm); còn lại: không sửa số. Kết bạn Zalo: CRM chỉ
# thấy người đã đồng ý, sale ghi số lời mời đã gửi được (người dùng chốt 29/12/2026)
ZMODE = {"call": "min", "fanpage": "min", "photo": "min", "friend": "min"}
ZMETA = {k: {"mode": ZMODE.get(k, "lock"), "from": "Đăng bài" if k == "fanpage" else "Zalo"} for k in ZSRC}
NODATA_FREE = ("fanpage",)                       # số không phụ thuộc nick đang kết nối (bài fanpage): nick mất kết nối vẫn tự điền
AUTO_TAGS = ("zalo", "dangbai")                  # todo_checks.auto_src: số do CRM tự điền
# Hết ngày làm việc, CRM tự chấm ô ⚡ còn số tự đếm (số ≥ KPI của việc → ĐẠT, thiếu → CHƯA ĐẠT) — người dùng chốt 29/12/2026 "CRM tự chấm
# luôn; phần nào chưa đếm được thì đếm tay như cũ". todo_checks.reviewed_by = tên dưới đây, auto_grade = nguồn số.
AUTO_GRADER = {"zalo": "CRM tự chấm (Zalo)", "dangbai": "CRM tự chấm (Đăng bài)"}


def rule_txt(names, word):
    """Bộ thẻ ở ⚙ → chữ cho người dùng: None = mặc định theo chữ trong tên thẻ."""
    if names is None:
        return f"thẻ có chữ «{word}»"
    return "thẻ " + ", ".join(f"«{n}»" for n in names) if names else "(chưa chọn thẻ nào)"


def defs(c=None):
    """Định nghĩa từng chỉ số tự đếm theo cài đặt hiện tại (bộ thẻ nhóm cộng đồng / nhóm khách / nội bộ)."""
    c = c or cfg()
    sk = ", ".join(f"«{n}»" for n in c["skip_labels"])
    rep = {"{internal}": f", hội thoại gắn thẻ {sk}" if sk else "", "{internal_g}": f" và nhóm gắn thẻ {sk}" if sk else "",
           "{comm}": rule_txt(c["comm_labels"], COMM_WORD), "{cust}": rule_txt(c["cust_labels"], CUST_WORD), "{photo_gap}": str(PHOTO_GAP)}
    out = {}
    for k, v in ZSRC.items():
        for a, b in rep.items():
            v = v.replace(a, b)
        out[k] = v
    return out


STATES = {"ontime": "Đúng hạn", "slow": "Chậm", "wait": "Đang chờ", "nodata": "Thiếu dữ liệu"}
DEFAULT_CFG = {"threshold": 30, "lunch": "12:00-13:30", "hours_src": "timesheet", "hours": "08:00-17:30", "workdays": "123456",
               "skip_types": ["sticker", "call", "reminder"], "kpi_from": "2027-01", "todo_from": "2027-01-01", "offline_max": 30,
               "pull_hours": "06:30-22:00", "post_on": 1, "post_cap": 3, "post_max_groups": 20, "post_gap": 60,
               "skip_labels": [], "cust_labels": None, "comm_labels": None, "owner_by_name": 1}
MIN_KPI_FROM = "2027-01"       # tháng 12/2026 trở về trước giữ cách chấm cũ
MIN_TODO_FROM = "2027-01-01"   # tự điền to-do không chạm tháng 12/2026 (tháng đang mở, chấm theo cách cũ)
# Loại tin của khách không cần trả lời (cài đặt chọn bằng ô tích) — mã của máy Zalo → chữ hiện cho người dùng
SKIP_TYPES = {"sticker": "Sticker", "call": "Cuộc gọi", "reminder": "Nhắc hẹn", "gif": "Ảnh động GIF", "image": "Ảnh", "video": "Video",
              "voice": "Tin nhắn thoại", "file": "Tệp", "link": "Link", "location": "Vị trí", "contact_card": "Danh thiếp", "poll": "Bình chọn",
              "rich": "Tin có định dạng", "note": "Ghi chú nhóm"}
# Mã lỗi máy Zalo → câu tiếng Việt cho nhân viên văn phòng (Đăng bài, hộp quét QR, thông báo)
ERR_VI = {
    "account_not_connected": "Nick Zalo đang mất kết nối – quét lại QR (Zalo sale › Nick Zalo) rồi gửi lại",
    "account_not_found": "Máy Zalo không còn nick này (đã gỡ) – chọn nick khác",
    "account_archived": "Nick này đã bị gỡ khỏi máy Zalo",
    "too_soon": "Nick vừa đăng xong – chờ vài phút rồi gửi lại",
    "daily_limit": "Nick đã đủ số lượt đăng nhóm hôm nay của máy Zalo – mai gửi tiếp",
    "busy": "Nick đang đăng một bài khác – chờ vài phút rồi gửi lại",
    "engine_busy": "Máy Zalo đang đăng bài khác – chờ vài phút rồi gửi lại",
    "duplicate_in_progress": "Máy Zalo đang gửi chính bài này – chờ vài phút, CRM tự cập nhật kết quả",
    "unknown_groups": "Nick không còn trong (một số) nhóm đã chọn – sửa lại nhóm của bài",
    "empty_post": "Bài không có chữ cũng không có ảnh",
    "group_post_disabled": "Máy Zalo đang tắt đăng bài nhóm (quản trị máy chủ)",
    "too_many_groups": "Quá số nhóm cho một lượt đăng",
    "too_many_images": "Bài quá 10 ảnh",
    "image_too_large": "Ảnh quá lớn cho máy Zalo",
    "invalid_image_type": "Ảnh không phải jpg / png / webp",
    "invalid_image_url": "Link ảnh không phải https",
    "text_too_long": "Bài quá dài (tối đa 5000 ký tự)",
    "post_failed": "Máy Zalo không tải được ảnh của bài",
    "already_connected": "Nick đang kết nối – bấm Quét lại QR để thay phiên",
    "reconnecting": "Nick đang tự kết nối lại – chờ 1–2 phút rồi bấm Quét lại QR",
    "too_many_qr_sessions": "Đang có nhiều phiên quét QR cùng lúc – đóng bớt rồi thử lại",
    "invalid_name": "Tên nick tối đa 80 ký tự",
    "monitor_only": "Máy Zalo chỉ giám sát, không làm thao tác này",
}
_pull_lock = threading.Lock()
_post_lock = threading.Lock()


class EngineError(Exception):
    pass


# ---------------------------------------------------------------------------
# Thời gian: máy Zalo trả ISO-8601 UTC; CRM lưu giờ Việt Nam (chuỗi ISO không múi giờ, tới giây)
# ---------------------------------------------------------------------------
def _now():
    return work.now()


def _s(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S") if dt else None


def _p(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s)[:19])
    except ValueError:
        return None


def from_utc(v):
    if not v:
        return None
    s = str(v).strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(VN).replace(tzinfo=None, microsecond=0)


def to_utc(dt):
    return dt.replace(tzinfo=VN).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _hm(s):
    m = re.fullmatch(r"\s*(\d{1,2})[:hH.](\d{2})\s*", str(s or ""))
    if not m or int(m.group(1)) > 24 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def _span(s):
    """'12:00-13:30' → (720, 810); trống / sai → None."""
    a, _, b = str(s or "").partition("-")
    x, y = _hm(a), _hm(b)
    return (x, y) if x is not None and y is not None and y > x else None


def _j(s, default=None):
    try:
        v = json.loads(s) if s else None
    except (TypeError, ValueError):
        v = None
    return default if v is None else v


def _lname(s):
    """Tên thẻ phân loại Zalo đã làm gọn (Unicode NFC, một dấu cách giữa các chữ, bỏ ký tự điều khiển)."""
    s = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(s or "")))
    return "".join(ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cs")).strip()


def _lkey(s):
    """Khoá so tên thẻ: không phân biệt hoa thường ("Nội Bộ Cty" = "NỘI BỘ CTY")."""
    return _lname(s).lower()


def _fold(s):
    """Chữ thường bỏ dấu (tìm tên khách / nhóm: "nguyen" khớp "Nguyễn")."""
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


class Rules:
    """Vai trò của một thẻ phân loại Zalo theo ⚙: "skip" = thẻ nội bộ / không tính (thắng mọi vai khác), "cust" = nhóm khách cần theo dõi
    trả lời, "comm" = nhóm cộng đồng (đếm to-do "Nhóm cộng đồng Zalo"). cust / comm = None: mặc định theo chữ trong tên thẻ (KHÁCH, CỘNG
    ĐỒNG — không phân biệt dấu, hoa thường)."""

    def __init__(self, c):
        self.skip = {_lkey(x) for x in c["skip_labels"]}
        self.cust = None if c["cust_labels"] is None else {_lkey(x) for x in c["cust_labels"]}
        self.comm = None if c["comm_labels"] is None else {_lkey(x) for x in c["comm_labels"]}

    def kinds(self, name):
        k = _lkey(name)
        if not k:
            return set()
        if k in self.skip:
            return {"skip"}
        f, out = _fold(name), set()
        if (_fold(CUST_WORD) in f) if self.cust is None else k in self.cust:
            out.add("cust")
        if (_fold(COMM_WORD) in f) if self.comm is None else k in self.comm:
            out.add("comm")
        return out


def _threads(v):
    """threads của một thẻ (JSON hoặc mảng) → các mã hội thoại; nhóm Zalo ghi dạng g<id> thì nhận cả <id> (máy Zalo đã bỏ chữ g)."""
    out = set()
    for t in (_j(v, []) if isinstance(v, str) else v) or []:
        t = str(t).strip()
        if t:
            out.add(t)
            if re.fullmatch(r"g\d+", t):
                out.add(t[1:])
    return out


def _gthreads(v):
    """Phần mã hội thoại của thẻ là NHÓM: groups máy Zalo gửi (từ bản 3.3.4-lb.5) + mã dạng g<id> trong threads."""
    out = {t[1:] for t in _threads(v.get("threads") if isinstance(v, dict) else None) if re.fullmatch(r"g\d+", t)}
    return out | _threads(v.get("groups") if isinstance(v, dict) else None)


TRACKED = ("include", "name", "label")     # lý do (T["why"]) một nhóm được tính trả lời cho nick


def _gk(e):
    """Mã nhóm chuẩn: thẻ Zalo ghi nhóm dạng g<id> → <id> (= groupId / externalThreadId máy Zalo trả về)."""
    e = str(e or "")
    return e[1:] if re.fullmatch(r"g\d+", e) else e


def _skey(s):
    """Khoá so tên viết tắt của sale: chữ thường bỏ dấu, một dấu cách ("Tèo" = "TEO")."""
    return re.sub(r"\s+", " ", _fold(_lname(s))).strip()


def owner_short(name):
    """Tên nhóm theo quy ước đặt tên nhóm khách «… – <tên viết tắt của sale> LyByn» (gạch ngang / gạch dài, LyByn / Lybyn không phân biệt hoa
    thường) → (tên viết tắt như trong tên nhóm, khoá so); không theo quy ước → None."""
    m = OWNER_RE.search(_lname(name))
    if not m:
        return None
    s = re.sub(r"^[\W\d_]+", "", m.group(1)).strip()[:SHORT_MAX].strip()   # «… 0912-345-678 Tèo LyByn» → "Tèo" (tên sale không bắt đầu bằng số)
    k = _skey(s)
    return (s, k) if k else None


def is_tulieu(name):
    """Nhóm tư liệu ảnh: tên nhóm có chữ «TƯ LIỆU» (không phân biệt dấu, hoa thường)."""
    return _skey(PHOTO_WORD) in _skey(name)


def owner_book(con=None):
    """Tên viết tắt → sale CRM {khoá: tên sale}: tên sale (tài khoản CRM đang hoạt động, Xếp team), tên gọi ở sale_aliases (Cài đặt), tên đã gộp
    (sale_map) thì về tên mới, tên đã bỏ thì không nhận; một khoá trùng hai sale khác nhau = chưa nhận ra. Quản lý ghép tay ở Nick Zalo › Chọn
    nhóm (zl_owner_alias) thắng — sale '' = "không phải tên sale" (nhóm đó theo thẻ). Chỉ là dữ liệu: không có tên người trong code."""
    from . import reports
    mg, hid, cand = reports.merged_sales(), set(reports.hidden_sales()), {}

    def add(k, sale):
        sale = (sale or "").strip()
        sale = mg.get(sale, sale)
        if k and sale and sale not in hid:
            cand.setdefault(k, set()).add(sale)
    for r in _q(con, "SELECT TRIM(sale_name) s FROM crm_users WHERE COALESCE(sale_name,'')<>'' AND COALESCE(active,1)=1"):
        add(_skey(r["s"]), r["s"])
    for r in _q(con, "SELECT TRIM(sale) s FROM teams WHERE COALESCE(sale,'')<>''"):
        add(_skey(r["s"]), r["s"])
    for r in _q(con, "SELECT alias, sale_name FROM sale_aliases"):
        add(_skey(r["alias"]), r["sale_name"])
    book = {k: next(iter(v)) for k, v in cand.items() if len(v) == 1}
    for r in _q(con, "SELECT short, sale FROM zl_owner_alias"):
        s = (r["sale"] or "").strip()
        book[r["short"]] = mg.get(s, s)
    return book


def owner_of(name, book):
    """Nhóm của ai theo tên nhóm → {short, key, state, sale}: state sale = nhóm của sale đó; none = quản lý đã ghi "không phải tên sale"; unknown
    = tên viết tắt chưa nhận ra (hiện ở Chọn nhóm để quản lý ghép một lần). Tên không theo quy ước → None."""
    o = owner_short(name)
    if not o:
        return None
    s = book.get(o[1])
    return {"short": o[0], "key": o[1], "state": "unknown" if s is None else "sale" if s else "none", "sale": s or ""}


def _modes(v):
    """Sửa tay của một nick → {id nhóm chuẩn: include | exclude} (tập hợp id kiểu cũ = include)."""
    if isinstance(v, dict):
        return {_gk(g): (m if m in MODES else "include") for g, m in v.items()}
    return {_gk(g): "include" for g in (v or ())}


def track_map(rows, c, known_groups=(), picks=None, names=None, nick_sale=None, book=None):
    """Thẻ đang lưu của các nick (dòng zl_labels: account_id, name, threads, groups) + tên nhóm → T:
    excl {(nick, mã hội thoại): tên thẻ nội bộ}; comm / has_comm (thẻ nhóm cộng đồng); cust_l = (nick, mã) gắn thẻ nhóm khách THEO THẺ (cả UID
    khách 1-1 như KHÁCH VIP) — phần A (đếm Nhóm cộng đồng Zalo, is_comm) chỉ dùng các bộ theo thẻ này, KHÔNG BAO GIỜ đổi theo nhóm của ai / sửa tay;
    phần B (trả lời khách): why {(nick, id nhóm): (lý do, thêm)} cho mọi nhóm CRM biết của từng nick, cust = (nick, mã) có lượt khách (UID 1-1 gắn
    thẻ nhóm khách + nhóm đang tính), cust_g = nhóm đang tính (chỉ các id này vào fullGroupIds), own {id nhóm: owner_of}, photo {(nick, id nhóm)}
    nhóm tư liệu, named {(nick, id nhóm)} tên theo quy ước nhóm khách «… – tên LyByn» (phần A: không phải nhóm cộng đồng khi nick chưa có thẻ
    nhóm cộng đồng — không phụ thuộc nhóm đó của ai), picked {nick có sửa tay}.
    Lý do (theo thứ tự ưu tiên): skip = thẻ nội bộ (thắng tất cả); exclude / include = quản lý sửa tay cho nick này; other_pick = nhóm sửa tay
    "tính" cho nick khác (thêm = các nick đó) — nick này chỉ tính tự động thì thôi tính; name = tên nhóm là nhóm của sale của nick này; name_other
    = tên nhóm là nhóm của sale khác (thêm = sale đó) — không tính cho nick này dù gắn thẻ nhóm khách; comm = nhóm của sale này theo tên nhưng
    nick gắn thẻ nhóm cộng đồng (nhóm sỉ / nhóm chào hàng riêng của sale) — không tính; label = theo thẻ nhóm khách của nick (tên nhóm không
    theo quy ước, tên viết tắt chưa nhận ra, hoặc ⚙ tắt nhận theo tên); none = không tính. tulieu = nhóm tư liệu (tên có chữ TƯ LIỆU) — không
    tính tự động, kể cả khi gắn thẻ nhóm khách (đứng trước name / label).
    picks {nick: {id nhóm: include | exclude}} (zl_group_pick); names {(nick, id nhóm): tên} (zl_groups + zl_convs); nick_sale {nick: sale};
    book = owner_book() (None = không nhận theo tên)."""
    R = Rules(c)
    T = {"excl": {}, "cust": set(), "cust_g": set(), "comm": set(), "has_comm": set(), "cust_l": set(), "picked": set(), "why": {}, "own": {},
         "photo": set(), "named": set()}
    groups = {(a, _gk(t)) for a, t in known_groups}
    for r in rows:
        ks = R.kinds(r["name"])
        if not ks:
            continue
        aid = r["account_id"]
        groups |= {(aid, _gk(t)) for t in _gthreads({"threads": r["threads"], "groups": _row_get(r, "groups")})}
        if "comm" in ks:
            T["has_comm"].add(aid)
        for t in _threads(r["threads"]):
            if "skip" in ks:
                T["excl"].setdefault((aid, t), r["name"])
            if "cust" in ks:
                T["cust"].add((aid, t))
            if "comm" in ks:
                T["comm"].add((aid, t))
    T["cust"] -= set(T["excl"])
    T["comm"] -= set(T["excl"])
    T["cust_l"] = set(T["cust"])
    names = {(a, _gk(g)): n or "" for (a, g), n in (names or {}).items()}
    groups |= set(names)
    picks = {a: _modes(v) for a, v in (picks or {}).items() if v}
    T["picked"] = set(picks)
    inc = {}
    for a, v in picks.items():
        groups |= {(a, g) for g in v}
        for g, m in v.items():
            if m == "include":
                inc.setdefault(g, set()).add(a)
    gname = {}
    for (a, g), n in sorted(names.items()):
        if n:
            gname.setdefault(g, n)
            if is_tulieu(n):
                T["photo"].add((a, g))
            elif owner_short(n):
                T["named"].add((a, g))      # tên theo quy ước nhóm khách: không bao giờ là nhóm cộng đồng (kể cả khi ⚙ tắt nhận theo tên)
    if book is not None and c.get("owner_by_name", 1):
        T["own"] = {g: o for g, n in gname.items() if not is_tulieu(n) for o in (owner_of(n, book),) if o}
    ns = nick_sale or {}

    def has(S, a, g):
        return (a, g) in S or (a, "g" + g) in S
    tracked = set()
    for a, g in groups:
        o, mode = T["own"].get(g), picks.get(a, {}).get(g)
        if has(T["excl"], a, g):
            why = ("skip", T["excl"].get((a, g)) or T["excl"].get((a, "g" + g)))
        elif mode:
            why = (mode, "")
        elif inc.get(g, set()) - {a}:
            why = ("other_pick", sorted(inc[g] - {a}))
        elif (a, g) in T["photo"]:
            why = ("tulieu", "")            # nhóm tư liệu không bao giờ tính trả lời tự động (kể cả khi gắn thẻ nhóm khách); quản lý thêm tay được
        elif o and o["state"] == "sale":
            why = ("name_other", o["sale"]) if o["sale"] != ns.get(a, "") else \
                ("comm", o["sale"]) if has(T["comm"], a, g) and not has(T["cust_l"], a, g) else ("name", o["sale"])
        elif has(T["cust_l"], a, g):
            why = ("label", "")
        else:
            why = ("none", "")
        T["why"][(a, g)] = why
        if why[0] in TRACKED:
            tracked.add((a, g))
    gl = {(a, t) for a, g in groups for t in (g, "g" + g)}
    T["cust"] = {k for k in T["cust_l"] if k not in gl} | tracked | {(a, "g" + g) for a, g in tracked if (a, "g" + g) in T["cust_l"]}
    T["cust_g"] = tracked
    return T


def _row_get(r, k):
    try:
        return r[k]
    except (KeyError, IndexError):
        return None


def _q(con, sql, args=()):
    return con.execute(sql, args).fetchall() if con is not None else db.rows(sql, args)


def _known_groups(con=None):
    """Nhóm CRM đã thấy tin (zl_convs.thread = group) {(nick, mã nhóm)} — máy Zalo bản cũ chưa gửi groups trong /labels."""
    q = "SELECT DISTINCT account_id, ext_id FROM zl_convs WHERE thread='group' AND COALESCE(ext_id,'')<>''"
    return {(r["account_id"], r["ext_id"]) for r in _q(con, q)}


def _group_names(con=None):
    """Nhóm của từng nick CRM biết + tên {(nick, id nhóm chuẩn): tên}: danh sách nhóm máy Zalo trả về (zl_groups, đọc lại mỗi LABEL_PULL phút)
    và hội thoại nhóm đã thấy tin (zl_convs)."""
    out = {}
    for r in _q(con, "SELECT account_id, ext_id, name FROM zl_convs WHERE thread='group' AND COALESCE(ext_id,'')<>''"):
        out[(r["account_id"], _gk(r["ext_id"]))] = r["name"] or ""
    for r in _q(con, "SELECT account_id, group_id, name FROM zl_groups"):
        k = (r["account_id"], _gk(r["group_id"]))
        out[k] = r["name"] or out.get(k, "")
    return out


def _nick_sale():
    """{nick: sale đang ghép} (nick không theo dõi / đã gỡ khỏi máy Zalo: ''); tên sale đã gộp (Cài đặt) về tên mới — so được với owner_book."""
    from . import reports
    mg = reports.merged_sales()
    return {a: (mg.get(x["sale"], x["sale"]) if x["active"] and not x["gone"] else "") for a, x in _accounts().items()}


def _picks(con=None):
    """Sửa tay ở Nick Zalo › Sửa ngoại lệ (zl_group_pick) → {nick: {id nhóm: include | exclude}} (nick không sửa tay thì không có trong dict)."""
    out = {}
    for r in _q(con, "SELECT account_id, group_id, COALESCE(mode,'include') mode FROM zl_group_pick"):
        out.setdefault(r["account_id"], {})[r["group_id"]] = r["mode"] if r["mode"] in MODES else "include"
    return out


def picks_of(aid):
    """{id nhóm: include | exclude} sửa tay của một nick."""
    return _picks().get(aid, {})


def picked(P, ext):
    """Nhóm (mã hội thoại ext) nằm trong P (tập / dict id nhóm; nhận cả dạng g<id> như thẻ Zalo)."""
    ext = str(ext or "")
    return bool(ext) and (ext in P or (re.fullmatch(r"g\d+", ext) is not None and ext[1:] in P) or "g" + ext in P)


def owners(picks, ext, but=None):
    """Các nick (trừ nick but) quản lý đã sửa tay "tính" nhóm ext (Nick Zalo › Sửa ngoại lệ)."""
    return sorted(a for a, v in picks.items() if a != but and v and _modes(v).get(_gk(ext)) == "include")


def who(a):
    """Tên hiện cho "đang tính cho …": sale đang ghép với nick, chưa ghép / không theo dõi thì tên nick."""
    a = a or {}
    return a.get("sale") or a.get("name") or a.get("account_id") or ""


def _ctx(con=None):
    """Dữ liệu track_map cần (chỉ đọc DB, không gọi máy Zalo) → (dòng thẻ, tham số)."""
    rows = _q(con, "SELECT account_id, name, threads, groups FROM zl_labels ORDER BY account_id, pos")
    return rows, {"known_groups": _known_groups(con), "picks": _picks(con), "names": _group_names(con), "nick_sale": _nick_sale(),
                  "book": owner_book(con)}


def _track(con=None, c=None):
    rows, kw = _ctx(con)
    return track_map(rows, c or cfg(), **kw)


def is_comm(T, aid, ext):
    """Nhóm (nick, mã nhóm) là nhóm cộng đồng (phần A — to-do Nhóm cộng đồng Zalo): nick có thẻ nhóm cộng đồng thì chỉ nhóm gắn thẻ đó; chưa có
    thì mọi nhóm trừ nhóm khách THEO THẺ (cust_l), nhóm có tên theo quy ước nhóm khách «… – tên LyByn» (named) và nhóm tư liệu (đếm riêng ở
    to-do Nhóm tư liệu ảnh). Không phụ thuộc nhóm đó của ai / sửa tay ở Chọn nhóm. Nhóm gắn thẻ nội bộ không bao giờ là nhóm cộng đồng."""
    k = (aid, ext)
    if k in T["excl"]:
        return False
    if aid in T["has_comm"]:
        return k in T["comm"]
    g = (aid, _gk(ext))
    return k not in T.get("cust_l", T["cust"]) and g not in T.get("photo", ()) and g not in T.get("named", ())


# ---------------------------------------------------------------------------
# Cài đặt
# ---------------------------------------------------------------------------
def _names(sl, what, strict=False):
    """Danh sách tên thẻ Zalo ở ⚙ (chuỗi cách nhau bằng dấu phẩy / chấm phẩy / xuống dòng, hoặc mảng) → tên đã làm gọn, bỏ trùng (không phân
    biệt hoa thường), tối đa MAX_SKIP_LABELS tên, mỗi tên ≤ LABEL_NAME_MAX ký tự (cùng giới hạn với thẻ đọc từ máy Zalo — thẻ nào ⚙ cho
    tick cũng lưu được; phần tử mảng giữ nguyên, kể cả tên có dấu phẩy), không ký tự điều khiển."""
    if isinstance(sl, str):
        sl = re.split(r"[\n;,]+", sl)
    if not isinstance(sl, (list, tuple)):
        if strict:
            raise HTTPException(400, f"Danh sách {what} không hợp lệ")
        sl = []
    names, seen = [], set()
    for x in sl:
        raw = str(x) if isinstance(x, (str, int, float)) and not isinstance(x, bool) else ""
        n = _lname(raw)
        if not n:
            continue
        if len(n) > LABEL_NAME_MAX or any(unicodedata.category(ch) in ("Cc", "Cs") and not ch.isspace() for ch in raw):
            if strict:
                raise HTTPException(400, f"Tên thẻ Zalo «{n[:60]}» không hợp lệ (tối đa {LABEL_NAME_MAX} ký tự, không ký tự điều khiển)")
            continue
        if n.lower() not in seen:
            seen.add(n.lower())
            names.append(n)
    if len(names) > MAX_SKIP_LABELS:
        if strict:
            raise HTTPException(400, f"Chọn tối đa {MAX_SKIP_LABELS} {what}")
        names = names[:MAX_SKIP_LABELS]
    return names


def _clean_cfg(c, strict=False):
    out = dict(DEFAULT_CFG)

    def num(k, lo, hi):
        try:
            v = int(round(float(str(c.get(k, out[k])).replace(",", "."))))
        except (TypeError, ValueError):
            if strict:
                raise HTTPException(400, f"Ô {k} phải là số")
            return out[k]
        if not lo <= v <= hi:
            if strict:
                raise HTTPException(400, f"Ô {k} phải từ {lo} đến {hi}")
            v = min(hi, max(lo, v))
        return v
    out["threshold"] = num("threshold", 5, 240)
    out["offline_max"] = num("offline_max", 0, 600)
    out["post_cap"] = num("post_cap", 0, 20)
    out["post_max_groups"] = num("post_max_groups", 1, ENGINE_MAX_GROUPS)
    out["post_gap"] = num("post_gap", 0, 600)
    out["post_on"] = 1 if c.get("post_on", out["post_on"]) not in (0, "0", False, "", None) else 0
    out["owner_by_name"] = 1 if c.get("owner_by_name", out["owner_by_name"]) not in (0, "0", False, "", None) else 0   # nhóm của ai theo tên nhóm
    lunch = str(c.get("lunch", out["lunch"]) or "").strip()
    if lunch and not _span(lunch):
        if strict:
            raise HTTPException(400, "Giờ nghỉ trưa dạng 12:00-13:30 (để trống = không trừ)")
        lunch = out["lunch"]
    out["lunch"] = lunch
    for k in ("hours", "pull_hours"):
        v = str(c.get(k, out[k]) or "").strip()
        if not _span(v):
            if strict:
                raise HTTPException(400, f"Khung giờ {'làm việc' if k == 'hours' else 'lấy số'} dạng 08:00-17:30")
            v = out[k]
        out[k] = v
    out["hours_src"] = c.get("hours_src") if c.get("hours_src") in ("timesheet", "fixed") else out["hours_src"]
    wd = "".join(sorted({ch for ch in str(c.get("workdays", out["workdays"]) or "") if ch in "1234567"}))
    out["workdays"] = wd or out["workdays"]
    st = c.get("skip_types", out["skip_types"])
    if isinstance(st, str):
        st = re.split(r"[,;\s]+", st)
    out["skip_types"] = sorted({re.sub(r"[^a-z_]", "", str(x).lower()) for x in (st or []) if str(x).strip()} - {""})[:20]
    kf = str(c.get("kpi_from", out["kpi_from"]) or "")[:7]
    if not re.fullmatch(r"\d{4}-\d{2}", kf):
        if strict:
            raise HTTPException(400, "Tháng bắt đầu tính KPI dạng 2027-01")
        kf = out["kpi_from"]
    out["kpi_from"] = max(kf, MIN_KPI_FROM)                  # không bao giờ đổi điểm tháng 12/2026 trở về trước
    tf = str(c.get("todo_from", out["todo_from"]) or "")[:10]
    try:
        date.fromisoformat(tf)
    except ValueError:
        if strict:
            raise HTTPException(400, "Ngày bắt đầu tự điền to-do dạng 2027-01-01")
        tf = out["todo_from"]
    out["todo_from"] = max(tf, MIN_TODO_FROM)                # không tự điền vào tháng 12/2026 (tháng đang mở, chấm theo cách cũ)
    out["skip_labels"] = _names(c.get("skip_labels", out["skip_labels"]), "thẻ nội bộ (không tính)", strict)
    for k, what in (("cust_labels", "thẻ nhóm khách"), ("comm_labels", "thẻ nhóm cộng đồng")):
        v = c.get(k, out[k])
        out[k] = None if v is None or v == "auto" else _names(v, what, strict)     # None = mặc định theo chữ trong tên thẻ
    return out


def cfg():
    v = _j(db.get_meta("zl_cfg"), {})
    return _clean_cfg(v if isinstance(v, dict) else {})


def base_url():
    return (db.get_meta("zl_base_url") or os.environ.get("ZL_BASE_URL", "").strip() or DEFAULT_BASE).rstrip("/")


def read_key():
    """Khoá đọc của máy Zalo: quản trị dán ở ⚙ Cài đặt, hoặc đặt sẵn biến môi trường ZL_READ_KEY trên máy chủ (không hiện ra giao diện)."""
    return db.get_meta("zl_read_key") or os.environ.get("ZL_READ_KEY", "").strip() or None


def send_key():
    return db.get_meta("zl_send_key") or os.environ.get("ZL_SEND_KEY", "").strip() or None


def configured():
    return bool(read_key())


# ---------------------------------------------------------------------------
# Gọi máy Zalo (mọi lệnh đi qua _get / _post; bản thử không bao giờ gửi lệnh POST)
# ---------------------------------------------------------------------------
def _http(timeout=30):
    return httpx.Client(timeout=timeout)


def err_vi(code, extra=None):
    """Mã lỗi máy Zalo → câu tiếng Việt (mã lạ: giữ nguyên, kèm chữ "Máy Zalo báo")."""
    code = str(code or "").strip()
    if code in ERR_VI:
        return ERR_VI[code] + (f": {extra}" if extra else "")
    return f"Máy Zalo báo lỗi: {code[:200]}" if code else "Máy Zalo báo lỗi không rõ"


def _call(method, path, key, params=None, body=None, timeout=30, raw=False):
    """raw=True: trả (mã HTTP, JSON) thay vì báo lỗi khi máy Zalo trả 4xx/5xx (trừ 401). Lỗi mạng: EngineError, .sent = có thể máy Zalo
    đã nhận lệnh (hết giờ chờ trả lời) hay chắc chắn chưa (không kết nối được)."""
    if not key:
        raise EngineError("Chưa nhập khoá " + ("đọc" if method == "GET" else "gửi") + " của máy Zalo (Zalo sale › ⚙ Cài đặt)")
    try:
        with _http(timeout) as cli:
            r = cli.request(method, base_url() + API + path, params=params, json=body, headers={"X-API-Key": key})
    except httpx.HTTPError as e:
        err = EngineError(f"Không kết nối được máy Zalo ({base_url()}): {e.__class__.__name__}")
        err.sent = not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
        raise err from e
    try:
        j = r.json()
    except ValueError:
        j = None
    if r.status_code == 401:
        raise EngineError("Máy Zalo từ chối khoá (401) – kiểm tra khoá đọc / khoá gửi ở ⚙ Cài đặt")
    if raw:
        return r.status_code, j if isinstance(j, (dict, list)) else {}
    if r.status_code >= 400:
        code = ((j or {}).get("error") or (j or {}).get("message") or (j or {}).get("detail")) if isinstance(j, dict) else None
        raise EngineError(err_vi(code) if code else f"Máy Zalo báo lỗi {r.status_code}")
    return j


def _get(path, params=None, timeout=30):
    return _call("GET", path, read_key(), params={k: v for k, v in (params or {}).items() if v is not None}, timeout=timeout)


def _post(path, body, timeout=120, raw=False):
    if config.TEST_MODE:
        raise EngineError("Bản thử: không gửi lệnh sang máy Zalo (không đăng nhóm, không quét QR)")
    return _call("POST", path, send_key(), body=body, timeout=timeout, raw=raw)


# ---------------------------------------------------------------------------
# Thẻ phân loại Zalo của nick (GET /labels, khoá đọc; refresh=1: máy Zalo hỏi lại Zalo — vẫn chỉ đọc, không bao giờ đổi thẻ)
# ---------------------------------------------------------------------------
def _label_clean(x, pos):
    """Một thẻ máy Zalo trả về → {id, name, color, emoji, threads, groups, n, pos} (màu chỉ nhận mã hex — chèn vào CSS; tên bỏ ký tự điều
    khiển, ≤ LABEL_NAME_MAX như ⚙ nhận; groups = phần của threads là nhóm — máy Zalo từ bản 3.3.4-lb.5 gửi kèm, mã dạng g<id> cũng là nhóm)."""
    if not isinstance(x, dict):
        return None
    lid = x.get("labelId", x.get("id"))
    lid = str(lid).strip()[:40] if isinstance(lid, (str, int)) and not isinstance(lid, bool) else ""
    if not lid or not ID_RE.match(lid):
        return None

    def ids(v):
        v = v if isinstance(v, list) else []
        return {str(t).strip()[:80] for t in v if isinstance(t, (str, int)) and not isinstance(t, bool) and str(t).strip()}
    threads = sorted(ids(x.get("threads")))[:50000]
    groups = sorted(_threads(threads) & _gthreads({"threads": threads, "groups": sorted(ids(x.get("groups")))}))
    n = x.get("count")
    n = int(n) if isinstance(n, (int, float)) and not isinstance(n, bool) and n >= 0 else len(threads)
    color = str(x.get("color") or "").strip()
    emoji = "".join(ch for ch in str(x.get("emoji") or "") if unicodedata.category(ch) not in ("Cc", "Cs"))[:16]
    return {"id": lid, "name": _lname(x.get("name"))[:LABEL_NAME_MAX].strip() or f"Thẻ {lid}", "color": color if COLOR_RE.match(color) else "",
            "emoji": emoji, "threads": threads, "groups": groups, "n": n, "pos": pos}


def _labels_fetch(aid, refresh=False, timeout=30):
    """GET /labels của một nick → (thẻ, máy Zalo có thẻ hay không). Máy Zalo bản cũ chưa có /labels (404 không kèm mã lỗi đã biết) →
    ([], False): trang chỉ lọc theo loại hội thoại, không bỏ lượt khách theo thẻ."""
    params = {"accountId": aid, **({"refresh": 1} if refresh else {})}
    code, j = _call("GET", "/labels", read_key(), params=params, timeout=timeout, raw=True)
    err = j.get("error") if isinstance(j, dict) else None
    if code == 404 and err not in ERR_VI:
        return [], False
    if code >= 400:
        raise EngineError(err_vi(err) if err else f"Máy Zalo báo lỗi {code}")
    L = j if isinstance(j, list) else (j.get("labels") or []) if isinstance(j, dict) else []
    out, seen = [], set()
    for i, x in enumerate(L if isinstance(L, list) else []):
        y = _label_clean(x, i)
        if y and y["id"] not in seen:
            seen.add(y["id"])
            out.append(y)
    return out, True


def _labels_store(con, aid, labels, ok, now, refresh=False):
    """Ghi thẻ vừa đọc của nick vào bộ nhớ đệm (thay toàn bộ thẻ cũ của nick)."""
    t = _s(now)
    con.execute("DELETE FROM zl_labels WHERE account_id=?", (aid,))
    for x in labels:
        con.execute("""INSERT OR REPLACE INTO zl_labels(account_id,label_id,name,color,emoji,threads,groups,n,pos,at)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (aid, x["id"], x["name"], x["color"], x["emoji"], json.dumps(x["threads"]), json.dumps(x.get("groups") or []), x["n"],
                     x["pos"], t))
    con.execute("UPDATE zl_accounts SET labels_at=?, labels_ok=?" + (", labels_ref=?" if refresh else "") + " WHERE account_id=?",
                (t, 1 if ok else 0, *((t,) if refresh else ()), aid))


def _labels_rows(aid):
    return [{"id": r["label_id"], "name": r["name"], "color": r["color"], "emoji": r["emoji"], "count": r["n"], "pos": r["pos"],
             "threads": _j(r["threads"], [])} for r in db.rows("SELECT * FROM zl_labels WHERE account_id=? ORDER BY pos, name", (aid,))]


def labels_for(aid, refresh=False, now=None):
    """Thẻ phân loại của nick → {labels, ok, at, fetched, throttled}. Đọc lại từ máy Zalo khi bộ nhớ đệm quá LABEL_TTL giây; refresh = bấm
    "Lấy thẻ mới" (máy Zalo hỏi lại Zalo, tối đa một lần / LABEL_REF_GAP giây / nick). Máy Zalo lỗi mà đã có thẻ cũ: dùng thẻ cũ (trừ khi
    người dùng bấm lấy mới — báo lỗi)."""
    now = now or _now()
    a = db.one("SELECT labels_at, labels_ok, labels_ref FROM zl_accounts WHERE account_id=?", (aid,)) or {}
    at, ref = _p(a.get("labels_at")), _p(a.get("labels_ref"))

    def age(x):
        return (now - x).total_seconds() if x and x <= now else None
    throttled = bool(refresh and age(ref) is not None and age(ref) < LABEL_REF_GAP)
    refresh = refresh and not throttled
    fetched = False
    if refresh or age(at) is None or age(at) >= LABEL_TTL:
        try:
            L, ok = _labels_fetch(aid, refresh)
        except EngineError:
            if refresh or not at:
                raise
        else:
            with db.cursor() as con:
                _labels_store(con, aid, L, ok, now, refresh)
            a, fetched = {"labels_at": _s(now), "labels_ok": 1 if ok else 0}, True
            if refresh:
                with _conv_lock:
                    _conv_cache.pop((config.DB_PATH, aid), None)     # hội thoại mang mã thẻ của máy Zalo: lần xem sau hỏi lại
    ok = bool(a.get("labels_ok"))
    return {"labels": _labels_rows(aid) if ok else [], "ok": ok, "at": a.get("labels_at") or "", "fetched": fetched, "throttled": throttled}


def _labels_pull(now, accounts):
    """Vòng lấy số: đọc thẻ của các nick đang theo dõi đã quá LABEL_PULL phút → [(nick, thẻ, có thẻ)] (thẻ quyết định nhóm khách cần theo dõi
    trả lời, nhóm cộng đồng, hội thoại nội bộ). Không hỏi lại Zalo (máy Zalo tự đồng bộ thẻ cùng danh bạ). Một nick lỗi thì bỏ qua nick đó,
    giữ thẻ cũ."""
    known = {r["account_id"]: r for r in db.rows("SELECT account_id, active, labels_at FROM zl_accounts")}
    out = []
    for a in accounts if isinstance(accounts, list) else []:
        aid = str(a.get("id") or "")[:80] if isinstance(a, dict) else ""
        k = known.get(aid) or {}
        if not ID_RE.match(aid) or (k and not k.get("active")):
            continue
        last = _p(k.get("labels_at"))
        if last and last <= now and (now - last).total_seconds() < LABEL_PULL * 60:
            continue
        try:
            L, ok = _labels_fetch(aid, timeout=20)
        except EngineError as e:
            log.warning("zalo: không lấy được thẻ phân loại của nick %s: %s", aid, e)
            continue
        out.append((aid, L, ok))
    return out


def known_labels(now=None):
    """Tên các thẻ đang có trên các nick (⚙ chọn thẻ nội bộ / nhóm khách / nhóm cộng đồng): đọc lại thẻ của nick quá LABEL_PULL phút (máy Zalo
    lỗi thì dừng, dùng thẻ đã lưu) → ([{name, color, nicks, auto: {cust, comm}}], có nick nào máy Zalo gửi thẻ). auto = thẻ thuộc bộ mặc định
    (tên có chữ KHÁCH / CỘNG ĐỒNG) — ⚙ hiện trước khi quản trị chọn thẻ cụ thể."""
    now = now or _now()
    got = []
    for a in sorted(_accounts().values(), key=lambda x: x["account_id"]):
        if not a["active"] or a["gone"]:
            continue
        last = _p(a.get("labels_at"))
        if last and last <= now and (now - last).total_seconds() < LABEL_PULL * 60:
            continue
        try:
            got.append((a["account_id"], *_labels_fetch(a["account_id"], timeout=10)))
        except EngineError as e:
            log.warning("zalo: không lấy được thẻ phân loại của nick %s: %s", a["account_id"], e)
            break
    if got:
        with db.cursor() as con:
            for aid, L, ok in got:
                _labels_store(con, aid, L, ok, now)
    agg = {}
    for r in db.rows("""SELECT l.account_id, l.name, l.color FROM zl_labels l JOIN zl_accounts a ON a.account_id=l.account_id
                        WHERE a.active=1 AND COALESCE(a.gone,'')='' ORDER BY l.pos, l.account_id"""):
        x = agg.setdefault(_lkey(r["name"]), {"name": r["name"], "color": r["color"], "nicks": set()})
        x["nicks"].add(r["account_id"])
    R = Rules({"skip_labels": [], "cust_labels": None, "comm_labels": None})
    names = sorted(({"name": x["name"], "color": x["color"], "nicks": len(x["nicks"]),
                     "auto": {k: k in R.kinds(x["name"]) for k in ("cust", "comm")}} for x in agg.values()), key=lambda x: x["name"].lower())
    any_ok = bool(db.one("SELECT 1 FROM zl_accounts WHERE active=1 AND labels_ok=1 LIMIT 1"))
    return names, any_ok


# ---------------------------------------------------------------------------
# Danh sách nhóm của nick (GET /groups, khoá đọc) — bộ nhớ đệm zl_groups: tên nhóm cho "nhóm của ai theo tên nhóm" (phần trả lời khách) và nhóm
# tư liệu (to-do Nhóm tư liệu ảnh). Đọc lại mỗi LABEL_PULL phút ở vòng lấy số và mỗi lần quản lý mở Chọn nhóm.
# ---------------------------------------------------------------------------
def _groups_clean(L):
    """Danh sách nhóm máy Zalo trả về → [{id, name, members}] (bỏ mã lạ / trùng, tên ≤ GROUP_NAME_MAX)."""
    out, seen = [], set()
    for g in L if isinstance(L, list) else []:
        gid = str(g.get("groupId") or "") if isinstance(g, dict) else ""
        if not GROUP_ID_RE.match(gid) or gid in seen:
            continue
        seen.add(gid)
        n = g.get("membersCount")
        out.append({"id": gid, "name": _gname(g.get("name")), "members": int(n) if isinstance(n, (int, float)) and not isinstance(n, bool) and n >= 0 else 0})
    return out


def _groups_store(con, aid, G, now):
    """Ghi danh sách nhóm vừa đọc của nick (thay toàn bộ; máy Zalo trả danh sách rỗng mà CRM đã có nhóm thì giữ danh sách cũ — tránh mất tên
    nhóm khi máy Zalo vừa khởi động lại)."""
    t = _s(now)
    if G or not con.execute("SELECT 1 FROM zl_groups WHERE account_id=? LIMIT 1", (aid,)).fetchone():
        con.execute("DELETE FROM zl_groups WHERE account_id=?", (aid,))
        con.executemany("INSERT OR REPLACE INTO zl_groups(account_id,group_id,name,members,at) VALUES(?,?,?,?,?)",
                        [(aid, g["id"], g["name"], g["members"], t) for g in G])
    con.execute("UPDATE zl_accounts SET groups_at=? WHERE account_id=?", (t, aid))


def _groups_pull(now, accounts):
    """Vòng lấy số: đọc danh sách nhóm của các nick đang theo dõi đã quá LABEL_PULL phút → [(nick, nhóm)]. Không hỏi lại Zalo. Một nick lỗi
    (máy Zalo bản cũ / không trả lời) thì bỏ qua nick đó, giữ danh sách cũ."""
    known = {r["account_id"]: r for r in db.rows("SELECT account_id, active, groups_at FROM zl_accounts")}
    out = []
    for a in accounts if isinstance(accounts, list) else []:
        aid = str(a.get("id") or "")[:80] if isinstance(a, dict) else ""
        k = known.get(aid) or {}
        if not ID_RE.match(aid) or (k and not k.get("active")):
            continue
        last = _p(k.get("groups_at"))
        if last and last <= now and (now - last).total_seconds() < LABEL_PULL * 60:
            continue
        try:
            L = _get("/groups", {"accountId": aid}, timeout=30)
        except EngineError as e:
            log.warning("zalo: không lấy được danh sách nhóm của nick %s: %s", aid, e)
            continue
        out.append((aid, _groups_clean(L)))
    return out


def _groups_rows(aid):
    return [{"id": r["group_id"], "name": r["name"] or "", "members": r["members"] or 0}
            for r in db.rows("SELECT * FROM zl_groups WHERE account_id=? ORDER BY name, group_id", (aid,))]


_conv_cache = {}                       # (DB, nick) → (lúc lấy, {"user": [...], "group": [...]}) — tab Tin nhắn, CONV_TTL giây
_conv_lock = threading.Lock()


def _conv_lists(aid, now, fresh=False):
    """Hội thoại CONV_DAYS ngày của nick từ máy Zalo, mỗi loại (chat riêng / nhóm) tối đa CONV_FETCH, mới nhất trước — nhiều nhóm cộng đồng
    không đẩy mất chat riêng của khách. Giữ CONV_TTL giây trong bộ nhớ để đổi bộ lọc / gõ tìm không hỏi lại máy Zalo (fresh: hỏi lại)."""
    key = (config.DB_PATH, aid)
    with _conv_lock:
        hit = _conv_cache.get(key)
    if hit and not fresh and 0 <= (now - hit[0]).total_seconds() < CONV_TTL:
        return hit[1]
    rng = {"accountId": aid, "limit": CONV_FETCH, "from": to_utc(now - timedelta(days=CONV_DAYS)), "to": to_utc(now + timedelta(minutes=1))}
    out = {}
    for th in ("user", "group"):
        L = _get("/conversations", {**rng, "threadType": th})
        out[th] = [c for c in (L if isinstance(L, list) else []) if isinstance(c, dict)]
    with _conv_lock:
        if len(_conv_cache) > 50:
            _conv_cache.clear()
        _conv_cache[key] = (now, out)
    return out


# ---------------------------------------------------------------------------
# Giờ làm việc của sale (Bảng công) → cửa sổ làm việc từng ngày
# ---------------------------------------------------------------------------
class Hours:
    """Cửa sổ làm việc [(bắt đầu, kết thúc)] của từng tài khoản CRM theo ngày: ca ở Bảng công (nối ts_people.username) hoặc giờ cố định
    ở ⚙; bỏ ngày lễ, ngày nghỉ cả ngày (loại ngày P / KL / L / OFF, đăng ký nghỉ cả ngày khi HCNS chưa đặt loại ngày và không chấm công);
    S / PC chỉ buổi sáng, C / PS chỉ buổi chiều; trừ giờ nghỉ trưa. Tài khoản chưa nối Bảng công: giờ cố định, chỉ bỏ ngày lễ."""

    def __init__(self, c, d1, d2, usernames):
        from .kpi_score import OFF_KINDS
        from .timesheet import REG_LEAVE, REG_OFF
        self.c, self.off_kinds, self.reg_leave, self.reg_off = c, set(OFF_KINDS), set(REG_LEAVE), set(REG_OFF)
        self.lunch, self.fixed = _span(c["lunch"]), _span(c["hours"])
        self.hol = {r["d"] for r in db.rows("SELECT d FROM ts_holidays WHERE d BETWEEN ? AND ?", (d1.isoformat(), d2.isoformat()))}
        self.shifts = {s["id"]: s for s in db.rows("SELECT * FROM ts_shifts")}
        users = sorted({u for u in usernames if u})
        self.person = {}
        if users:
            for r in db.rows(f"SELECT * FROM ts_people WHERE COALESCE(active,1)=1 AND username IN ({','.join('?' * len(users))}) ORDER BY id",
                             tuple(users)):
                self.person.setdefault(r["username"], r)
        pids = [p["id"] for p in self.person.values()]
        self.days, self.reg = {}, {}
        if pids:
            q, a = ",".join("?" * len(pids)), (*pids, d1.isoformat(), d2.isoformat())
            self.days = {(r["person_id"], r["d"]): r for r in db.rows(f"SELECT * FROM ts_days WHERE person_id IN ({q}) AND d BETWEEN ? AND ?", a)}
            self.reg = {(r["person_id"], r["d"]): r["code"] for r in db.rows(
                f"SELECT person_id, d, code FROM ts_reg WHERE person_id IN ({q}) AND d BETWEEN ? AND ?", a)}
        self._cache = {}

    def day(self, user, d):
        k = (user, d)
        if k in self._cache:
            return self._cache[k]
        ds, out = d.isoformat(), []
        p = self.person.get(user)
        row = (self.days.get((p["id"], ds)) if p else None) or {}
        kind = row.get("kind") or ""
        # đăng ký ở lịch làm chỉ dùng khi HCNS chưa đặt loại ngày — riêng P2 (nghỉ nửa ngày) vẫn đọc đăng ký để biết nghỉ buổi nào
        reg = (self.reg.get((p["id"], ds)) if p else None) if not kind or kind == "P2" else None
        se = None
        if ds not in self.hol and kind != "OFF" and reg not in self.reg_off:
            sid = (row.get("shift_id") or p.get("shift_id")) if p else None
            if self.c["hours_src"] == "timesheet" and sid:          # ca của người đó ở Bảng công (như timesheet.calc)
                work_day = str(d.isoweekday()) in (p.get("workdays") or "123456") or reg == "F"
                sh = self.shifts.get(sid) if row.get("shift_id") or work_day else None
                if sh and _hm(sh["start"]) is not None and _hm(sh["end"]) is not None:
                    se = (_hm(sh["start"]), _hm(sh["end"]))
            else:                                                  # giờ cố định ở ⚙ (hoặc chưa xếp ca ở Bảng công)
                days = p.get("workdays") if p and self.c["hours_src"] == "timesheet" else self.c["workdays"]
                if str(d.isoweekday()) in (days or "123456") or reg == "F":
                    se = self.fixed
        leave = kind in self.off_kinds or (reg in self.reg_leave and not (row.get("cin") or row.get("cout")))
        if se and se[1] > se[0] and not leave:
            a, b = se
            mid = (self.lunch[0], self.lunch[1]) if self.lunch and a < self.lunch[0] < b else ((a + b) // 2, (a + b) // 2)
            half = reg if reg in ("S", "PC", "C", "PS") else None
            if kind == "P2" and not half:                          # nghỉ nửa ngày, không rõ buổi: theo giờ chấm công, không có thì buổi sáng
                cin, cout = _hm(str(row.get("cin") or "")[-5:]), _hm(str(row.get("cout") or "")[-5:])
                half = "C" if (cin is not None and cin >= mid[0]) or (cin is None and cout is not None and cout > mid[1] + 60) else "S"
            segs = [(a, mid[0])] if half in ("S", "PC") else [(mid[1], b)] if half in ("C", "PS") else [(a, b)]
            if self.lunch:
                ls, le = self.lunch
                segs = [x for s, e in segs for x in ((s, min(e, ls)), (max(s, le), e))]
            base = datetime.combine(d, time())
            out = [(base + timedelta(minutes=s), base + timedelta(minutes=e)) for s, e in segs if e > s]
        self._cache[k] = out
        return out

    def minutes(self, user, t1, t2):
        if not t1 or not t2 or t2 <= t1:
            return 0.0
        tot, d = 0.0, t1.date()
        while d <= t2.date():
            for a, b in self.day(user, d):
                lo, hi = max(a, t1), min(b, t2)
                if hi > lo:
                    tot += (hi - lo).total_seconds() / 60
            d += timedelta(days=1)
        return tot

    def due(self, user, t1, mins):
        """Thời điểm đủ mins phút làm việc kể từ t1 (None = không có giờ làm trong HORIZON ngày tới)."""
        left, d = float(mins), t1.date()
        for _ in range(HORIZON + 1):
            for a, b in self.day(user, d):
                lo = max(a, t1)
                if b <= lo:
                    continue
                span = (b - lo).total_seconds() / 60
                if span >= left:
                    return lo + timedelta(seconds=round(left * 60))
                left -= span
            d += timedelta(days=1)
        return None

    def start(self, user, t1):
        """Lúc đồng hồ bắt đầu chạy: t1 nếu đang trong giờ làm, không thì đầu ca kế tiếp."""
        d = t1.date()
        for _ in range(HORIZON + 1):
            for a, b in self.day(user, d):
                if b > t1:
                    return max(a, t1)
            d += timedelta(days=1)
        return None


# ---------------------------------------------------------------------------
# Kết nối của nick: khoảng mất kết nối từ lịch trạng thái
# ---------------------------------------------------------------------------
def offline_spans(rows, now, current=None):
    """rows = [{status, started, ended}] của một nick → [(từ, đến)] không kết nối. Trước khoảng đầu tiên: trạng thái ngược lại
    (khoảng "connected" bắt đầu lúc T nghĩa là trước T chưa kết nối); khe trống giữa hai khoảng: coi như mất kết nối (không chắc → thiếu
    dữ liệu, không tính chậm). Chưa có lịch nào: theo trạng thái hiện tại."""
    iv = sorted(((_p(r["started"]), _p(r["ended"]) or now, r["status"] == "connected") for r in rows if _p(r["started"])), key=lambda x: x[0])
    lo = datetime(2000, 1, 1)
    if not iv:
        return [] if current == "connected" else [(lo, now)]
    out = [(lo, iv[0][0])] if iv[0][2] else []
    out += [(s, e) for s, e, on in iv if not on]                 # khoảng không kết nối (kể cả nằm chồng trong khoảng "connected")
    cur_end = iv[0][0]
    for s, e, _ in iv:
        if s > cur_end:
            out.append((cur_end, s))                             # khe trống giữa hai khoảng
        cur_end = max(cur_end, e)
    if cur_end < now:                                            # khoảng cuối đã kết thúc mà chưa có khoảng mới
        out.append((cur_end, now))
    out.sort()
    merged = []
    for s, e in out:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        elif e > s:
            merged.append((s, e))
    return merged


def _overlap(spans, t1, t2):
    return any(s < t2 and e > t1 for s, e in spans)


# ---------------------------------------------------------------------------
# Tính lượt khách, chỉ số ngày
# ---------------------------------------------------------------------------
def build_turns(msgs, skip_types, cur=None, others=None, auto=None):
    """msgs của một hội thoại (chat 1-1 hoặc nhóm khách, đã sắp theo giờ) → [{in_id, in_at, out_at}]. Lượt mở ở tin đầu tiên của khách (loại
    tin cần trả lời, chưa thu hồi) khi chưa có lượt đang mở; đóng ở tin đầu tiên sau đó do sale gửi (self + user, chưa thu hồi). cur = lượt cũ
    chưa trả lời của hội thoại này (khách nhắn trước khoảng đang tính): tin khách tiếp theo là cùng lượt đó, không mở lượt mới. others = mã
    Zalo của các nick công ty: trong nhóm, tin của nick công ty khác là TIN CÔNG TY — không mở lượt, và đóng lượt đang chờ (khách đã được công
    ty trả lời: quản lý / nick khác cùng nhóm trả lời thì sale không bị tính chậm, hai nick cùng gắn thẻ một nhóm không bị chậm đôi) — trừ tin
    đã thu hồi và bài tự đăng của nick đó (auto(m) = True: Đăng bài không phải trả lời)."""
    out = []
    cur = {"in_id": cur["in_id"], "in_at": cur["in_at"], "out_at": None} if cur else None
    for m in msgs:
        if m["sender"] == "contact":
            if others and (m.get("sender_uid") or "") in others:
                if cur is not None and not m.get("deleted") and not (auto and auto(m)):
                    cur["out_at"] = m["at"]
                    out.append(cur)
                    cur = None
                continue
            if cur is None and not m.get("deleted") and (m.get("ctype") or "") not in skip_types:
                cur = {"in_id": m["id"], "in_at": m["at"], "out_at": None}
        elif m["sender"] == "self" and (m.get("via") or "user") == "user" and not m.get("deleted"):
            if cur is not None:                                    # tin sale đã thu hồi không tính là trả lời
                cur["out_at"] = m["at"]
                out.append(cur)
                cur = None
    if cur is not None:
        out.append(cur)
    return out


def judge(turn, user, H, thr, offline, now):
    """→ dict(d, due_at, wmin, state). wmin = phút làm việc tới lúc trả lời (chưa trả lời: tới bây giờ)."""
    t_in, t_out = _p(turn["in_at"]), _p(turn["out_at"])
    st = H.start(user, t_in)
    due = H.due(user, t_in, thr)
    wm = H.minutes(user, t_in, t_out or now)
    if t_out and wm <= thr + 1e-6:
        state = "ontime"
    elif t_out or (due and now >= due):
        state = "slow"                                           # trả lời muộn, hoặc quá hạn mà chưa trả lời
    else:
        state = "wait"
    if state == "slow" and _overlap(offline, t_in, due or now):
        state = "nodata"                                         # nick mất kết nối trong lúc khách chờ: có thể đã trả lời trên điện thoại
    return {"d": (st or t_in).date().isoformat(), "due_at": _s(due), "wmin": int(round(wm)), "state": state}


def _offline_minutes(spans, off, now):
    tot = 0.0
    for a, b in spans:
        b = min(b, now)
        for s, e in off:
            lo, hi = max(a, s), min(b, e)
            if hi > lo:
                tot += (hi - lo).total_seconds() / 60
    return tot


def _accounts():
    """{account_id: nick kèm username / sale đang ghép}. gone = lúc nick biến mất khỏi máy Zalo (đã gỡ / lưu trữ): số các ngày trước đó vẫn
    tính cho sale, từ ngày sau đó không tính nữa; không chọn để đăng nhóm."""
    out = {}
    for r in db.rows("""SELECT a.*, TRIM(COALESCE(u.sale_name,'')) sale, COALESCE(NULLIF(u.display_name,''), u.username, '') uname
                        FROM zl_accounts a LEFT JOIN crm_users u ON u.username=a.username"""):
        if not r["active"] or not r["username"]:
            r["sale"] = ""
        r["gone"] = r.get("gone") or ""
        out[r["account_id"]] = r
    return out


def _sale_on(a, d):
    """Sale được tính số của nick a ngày d (nick đã gỡ khỏi máy Zalo: chỉ các ngày tới hôm gỡ)."""
    if not a or (a.get("gone") and d > a["gone"][:10]):
        return ""
    return a.get("sale") or ""


def recompute(now, days_from, final_days=(), keep_before=None):
    """Tính lại lượt khách và số từng ngày [days_from .. hôm nay] từ metadata đã lưu, rồi ghi một giao dịch ngắn. keep_before: ngày trước
    mốc này đã chốt (tính lại chỉ vì có tin lưu muộn) — giữ sale lúc đó (nick chuyển người khác không đổi số cũ). Thẻ Zalo (track_map): chat
    1-1 luôn tính lượt khách (thẻ nội bộ thì đánh dấu "không tính" ở _apply_skip), nhóm chỉ tính khi gắn thẻ nhóm khách; Zalo cá nhân bỏ
    hội thoại gắn thẻ nội bộ; Nhóm cộng đồng Zalo = số nhóm cộng đồng khác nhau sale nhắn / đăng (is_comm)."""
    keep = (keep_before or days_from).isoformat()
    c = cfg()
    thr, today = c["threshold"], now.date()
    acc = _accounts()
    own = {a["zalo_uid"] for a in acc.values() if a.get("zalo_uid")}
    T = _track(c=c)
    start = datetime.combine(days_from - timedelta(days=2), time())
    w = db.one("SELECT MIN(in_at) t FROM zl_turns WHERE state='wait' AND in_at>=?", (_s(now - timedelta(days=KEEP_DAYS - 1)),))
    if w and w["t"] and _p(w["t"]) < start:
        start = _p(w["t"])
    msgs = db.rows("SELECT * FROM zl_msgs WHERE at>=? ORDER BY conv_id, at, id", (_s(start),))
    open_old = {}                                                 # lượt chưa trả lời bắt đầu trước khoảng đang tính (khách chờ lâu)
    for r in db.rows("SELECT conv_id, in_id, in_at FROM zl_turns WHERE out_at IS NULL AND in_at<? AND in_at>=? ORDER BY in_at",
                     (_s(start), _s(now - timedelta(days=KEEP_DAYS)))):
        open_old.setdefault(r["conv_id"], r)
    convs = {r["conv_id"]: r for r in db.rows("SELECT conv_id, account_id, ext_id, thread, name FROM zl_convs")}
    status = {}
    for r in db.rows("SELECT * FROM zl_status"):
        status.setdefault(r["account_id"], []).append(r)
    off = {a: offline_spans(status.get(a, []), now, (acc.get(a) or {}).get("status")) for a in set(acc) | set(status)}
    H = Hours(c, start.date() - timedelta(days=1), today + timedelta(days=HORIZON + 1), [a["username"] for a in acc.values()])
    skip = set(c["skip_types"])
    turns, touched, by_conv = [], set(), {}
    uid_acc = {a["zalo_uid"]: aid for aid, a in acc.items() if a.get("zalo_uid")}
    posted = {}                                                   # (nick, mã nhóm) → giờ các bài tự đăng (Đăng bài) của nick đó
    for m in msgs:
        by_conv.setdefault(m["conv_id"], []).append(m)
        if m["thread"] == "group" and m["sender"] == "self" and (m.get("via") or "user") != "user" and _p(m["at"]):
            posted.setdefault((m["account_id"], m.get("ext_id") or ""), []).append(_p(m["at"]))

    def auto_of(ext):
        """Tin nick công ty khác trong nhóm ext là bài tự đăng của nick đó (bản self của nick kia sentVia khác user, lệch ≤ CO_REPLY_GAP giây)."""
        def f(m):
            t, L = _p(m["at"]), posted.get((uid_acc.get(m.get("sender_uid") or ""), ext)) or ()
            return bool(t) and any(abs((t - x).total_seconds()) <= CO_REPLY_GAP for x in L)
        return f
    for cid, L in by_conv.items():
        th = L[0]["thread"]
        ext = (convs.get(cid) or {}).get("ext_id") or L[0].get("ext_id") or ""
        aid = L[0]["account_id"]
        if th == "user" and ext and ext in own:
            continue                                              # hội thoại giữa các nick công ty: không phải khách
        touched.add(cid)
        if th == "group" and (aid, ext) not in T["cust"]:
            continue                                              # nhóm cộng đồng / nhóm khác: không ghi nhận lượt khách
        a = acc.get(aid) or {}
        user = a.get("username") if a.get("active") else ""
        grp = th == "group"
        for t in build_turns(L, skip, open_old.get(cid), own if grp else None, auto_of(ext) if grp else None):
            t.update(account_id=aid, conv_id=cid, thread=th, **judge(t, user, H, thr, off.get(aid, []), now))
            t["sale"] = _sale_on(a, t["d"])
            turns.append(t)
    # số từng ngày theo nick
    d0 = datetime.combine(days_from, time())
    daily = {}
    for a in acc:
        for i in range((today - days_from).days + 1):
            daily[((days_from + timedelta(days=i)).isoformat(), a)] = {"greet": set(), "cg": set(), "friends": 0, "in": 0, "out": 0, "calls": set(),
                                                                        "photo": {}}
    # nhóm tư liệu (tên nhóm có chữ TƯ LIỆU): nick ở trong nhóm tư liệu nào thì to-do Nhóm tư liệu ảnh tự đếm số bài, không thì sale báo tay
    tl_conv = {cid for cid, r in convs.items() if r["thread"] == "group" and (is_tulieu(r["name"]) or (r["account_id"], _gk(r["ext_id"])) in T["photo"])}
    tl_nick = {a for a, _ in T["photo"]} | {convs[cid]["account_id"] for cid in tl_conv}
    for m in msgs:
        t = _p(m["at"])
        if not t or t < d0:
            continue
        k = (t.date().isoformat(), m["account_id"])
        if k not in daily:
            continue
        x, ext = daily[k], (convs.get(m["conv_id"]) or {}).get("ext_id") or m.get("ext_id") or ""
        if m["thread"] == "group":
            if m["sender"] == "self" and (m.get("via") or "user") in ("user", "automation"):
                if is_comm(T, m["account_id"], ext):
                    x["cg"].add(m["conv_id"])                     # nhóm cộng đồng sale đã nhắn / đăng hôm đó (tin đăng qua Đăng bài cũng tính)
                if m["conv_id"] in tl_conv and not m.get("deleted"):
                    x["photo"].setdefault(m["conv_id"], []).append(t)     # tin sale gửi vào nhóm tư liệu → số bài (rounds)
        elif not (ext and ext in own):
            if m["sender"] == "self":
                x["out"] += 1
                if (m.get("ctype") or "") == "call":
                    x["calls"].add(m["conv_id"])                  # cuộc gọi đi (kể cả khách không nghe máy)
                elif (m.get("via") or "user") == "user" and (m["account_id"], ext) not in T["excl"]:
                    x["greet"].add(m["conv_id"])                  # chào hàng: bỏ hội thoại gắn thẻ nội bộ
            elif m["sender"] == "contact":
                x["in"] += 1
    for r in db.rows("SELECT account_id, at FROM zl_friends WHERE at>=?", (_s(d0),)):
        k = (r["at"][:10], r["account_id"])
        if k in daily:
            daily[k]["friends"] += 1
    at = _s(now)
    with db.cursor() as con:
        old = {(r["account_id"], r["conv_id"], r["in_id"]): r for r in con.execute(
            "SELECT * FROM zl_turns WHERE in_at>=?", (_s(start),)).fetchall()}
        keys = set()
        for t in turns:
            k = (t["account_id"], t["conv_id"], t["in_id"])
            keys.add(k)
            o = old.get(k)
            if o and o["d"] and o["d"] < keep:
                t["sale"] = o["sale"]                                 # ngày đã chốt: giữ sale lúc đó (nick chuyển người khác không đổi số cũ)
            if o and (o["sale"], o["d"], o["in_at"], o["due_at"], o["out_at"], o["wmin"], o["state"], o["thread"] or "user") == \
                    (t["sale"], t["d"], t["in_at"], t["due_at"], t["out_at"], t["wmin"], t["state"], t["thread"]):
                continue
            con.execute("""INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,due_at,out_at,wmin,state,thread,updated)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(account_id,conv_id,in_id) DO UPDATE SET sale=excluded.sale, d=excluded.d, in_at=excluded.in_at,
                           due_at=excluded.due_at, out_at=excluded.out_at, wmin=excluded.wmin, state=excluded.state, thread=excluded.thread,
                           updated=excluded.updated""",
                        (*k, t["sale"], t["d"], t["in_at"], t["due_at"], t["out_at"], t["wmin"], t["state"], t["thread"], at))
        stale = [o["id"] for k, o in old.items() if k not in keys and o["conv_id"] in touched and not o["exempt"]]
        for i in range(0, len(stale), 500):
            con.execute(f"DELETE FROM zl_turns WHERE id IN ({','.join('?' * len(stale[i:i + 500]))})", tuple(stale[i:i + 500]))
        sk_from = _apply_skip(con, today, T)                     # thẻ nội bộ / nhóm thôi gắn thẻ nhóm khách: đánh dấu lượt "không tính"
        for (d, aid), x in daily.items():
            a = acc.get(aid) or {}
            spans = H.day(a.get("username") if a.get("active") else "", date.fromisoformat(d))
            offm = _offline_minutes(spans, off.get(aid, []), now)
            wmin = sum((e - s).total_seconds() for s, e in spans) / 60          # phút làm việc của ngày (0 = ngày nghỉ / lễ / CN)
            con.execute("""INSERT INTO zl_daily(d,account_id,sale,greet,cgroups,friends,calls,msg_in,msg_out,offline_min,work_min,final,at,photos,photo_ok)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(d,account_id) DO UPDATE SET sale=CASE WHEN zl_daily.d<? THEN zl_daily.sale ELSE excluded.sale END,
                           greet=excluded.greet, cgroups=excluded.cgroups, photos=excluded.photos, photo_ok=excluded.photo_ok,
                           friends=excluded.friends, calls=excluded.calls, msg_in=excluded.msg_in, msg_out=excluded.msg_out,
                           offline_min=excluded.offline_min, work_min=excluded.work_min, final=MAX(final, excluded.final), at=excluded.at""",
                        (d, aid, _sale_on(a, d), len(x["greet"]), len(x["cg"]), x["friends"], len(x["calls"]), x["in"],
                         x["out"], int(round(offm)), int(round(wmin)), 1 if d in final_days else 0, at,
                         sum(rounds(ts, PHOTO_GAP) for ts in x["photo"].values()), 1 if aid in tl_nick else 0, keep))
        _daily_counts(con, min(days_from.isoformat(), sk_from or "9"))
    return {"turns": len(turns), "days": len({d for d, _ in daily})}


def rounds(times, gap_min):
    """Số bài: các tin cách tin trước không quá gap_min phút là cùng một bài (một bài nhiều ảnh + chữ)."""
    n, last = 0, None
    for t in sorted(times):
        if last is None or (t - last).total_seconds() > gap_min * 60:
            n += 1
        last = t
    return n


def _skip_from(today):
    """Lượt khách được đánh dấu lại theo thẻ: từ đầu tháng trước (tháng đã chốt KPI thì bỏ qua cả tháng)."""
    m = date(today.year, today.month, 1) - timedelta(days=1)
    return date(m.year, m.month, 1).isoformat()


def _apply_skip(con, today, T):
    """Đánh dấu / bỏ đánh dấu lượt khách "không tính" (zl_turns.skip_label) theo thẻ đang lưu, cho tháng này và tháng trước — tháng đã chốt
    KPI giữ nguyên: hội thoại (1-1 hoặc nhóm) gắn thẻ nội bộ → tên thẻ; lượt trong nhóm đã thôi gắn thẻ nhóm khách → GROUP_OFF. Không gọi
    máy Zalo. Trả ngày sớm nhất có thay đổi (đếm lại zl_daily) hoặc None."""
    lo = _skip_from(today)
    if not T["excl"] and not con.execute("""SELECT 1 FROM zl_turns WHERE d>=? AND (COALESCE(skip_label,'')<>'' OR thread='group')
                                             LIMIT 1""", (lo,)).fetchone():
        return None
    shut = {r["ym"] for r in con.execute("SELECT ym FROM kpi_close").fetchall()}
    first = None
    for r in con.execute("""SELECT t.id, t.account_id, t.d, COALESCE(t.skip_label,'') sk, COALESCE(t.thread,'user') th,
                                   COALESCE(NULLIF(cv.ext_id,''), (SELECT x.ext_id FROM zl_msgs x WHERE x.id=t.in_id), '') ext
                            FROM zl_turns t LEFT JOIN zl_convs cv ON cv.conv_id=t.conv_id WHERE t.d>=?""", (lo,)).fetchall():
        if (r["d"] or "")[:7] in shut:
            continue                                              # tháng đã chốt KPI: không đổi
        k = (r["account_id"], r["ext"])
        new = (T["excl"].get(k) if r["ext"] else "") or ""
        if not new and r["th"] == "group" and k not in T["cust"]:
            new = GROUP_OFF
        if new != r["sk"]:
            con.execute("UPDATE zl_turns SET skip_label=? WHERE id=?", (new, r["id"]))
            first = min(first or r["d"], r["d"])
    return first


def _daily_counts(con, d_from, account_id=None):
    """Đếm lại lượt khách theo trạng thái vào zl_daily (từ zl_turns: lượt được miễn đếm riêng, không vào các trạng thái; lượt của hội thoại
    gắn thẻ "không tính" chỉ đếm vào skipped — không phải lượt khách)."""
    q, a = "", [d_from]
    if account_id:
        q, a = " AND account_id=?", [d_from, account_id]
    con.execute(f"UPDATE zl_daily SET turns=0, ontime=0, slow=0, wait=0, nodata=0, exempt=0, skipped=0 WHERE d>=?{q}", a)
    for r in con.execute(f"""SELECT d, account_id, SUM(sk='') n, SUM(sk<>'') skp, SUM(sk='' AND exempt=1) ex, SUM(sk='' AND exempt=0 AND state='ontime') ok,
                             SUM(sk='' AND exempt=0 AND state='slow') sl, SUM(sk='' AND exempt=0 AND state='wait') wt,
                             SUM(sk='' AND exempt=0 AND state='nodata') nd
                             FROM (SELECT *, COALESCE(skip_label,'') sk FROM zl_turns WHERE d>=?{q}) GROUP BY 1, 2""", a).fetchall():
        con.execute("UPDATE zl_daily SET turns=?, ontime=?, slow=?, wait=?, nodata=?, exempt=?, skipped=? WHERE d=? AND account_id=?",
                    (r["n"] or 0, r["ok"] or 0, r["sl"] or 0, r["wt"] or 0, r["nd"] or 0, r["ex"] or 0, r["skp"] or 0, r["d"], r["account_id"]))


# ---------------------------------------------------------------------------
# Kéo số từ máy Zalo
# ---------------------------------------------------------------------------
def _closed_to():
    v = db.get_meta("zl_closed_to") or ""
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def window_from(today, closed_to=None):
    """Ngày đầu chưa chốt (tối đa OPEN_DAYS ngày)."""
    if not closed_to:
        return today
    return max(closed_to + timedelta(days=1), today - timedelta(days=OPEN_DAYS - 1))


def _fetch(params, after=None, max_pages=None):
    """Đọc /messages theo trang → (tin, con trỏ, còn trang). Còn trang (quá MAX_PAGES) thì lượt sau đọc tiếp từ con trỏ với đúng tham số
    này. Máy Zalo trả next cả ở trang cuối cũng không lặp vô hạn (trang rỗng / next không đổi là hết)."""
    out = []
    for _ in range(max_pages or MAX_PAGES):
        p = dict(params)
        if after:
            p["after"] = after
        r = _get("/messages", p, timeout=60)
        r = r if isinstance(r, dict) else {}
        items = [m for m in (r.get("items") or []) if isinstance(m, dict)]
        out += items
        nxt = r.get("next")
        if not items or not nxt or nxt == after:
            return out, after, False
        after = nxt
    return out, after, True


def _msg_row(m):
    t = from_utc(m.get("sentAt"))
    if not t or not m.get("id") or not m.get("conversationId"):
        return None
    sender = m.get("senderType") if m.get("senderType") in ("self", "contact") else "contact"
    thread = "group" if m.get("threadType") == "group" else "user"
    return {"id": str(m["id"])[:80], "account_id": str(m.get("accountId") or "")[:80], "conv_id": str(m["conversationId"])[:80], "thread": thread,
            "ext_id": str(m.get("externalThreadId") or "")[:80], "contact_id": str(m.get("contactId") or "")[:80], "sender": sender,
            "via": str(m.get("sentVia") or "user")[:20], "ctype": str(m.get("contentType") or "text")[:30], "at": _s(t),
            "deleted": 1 if m.get("isDeleted") else 0, "backfill": 1 if m.get("isBackfill") else 0,
            "sender_uid": str(m.get("senderUid") or "")[:80],          # mã Zalo người gửi (nhóm khách: biết tin của nick công ty khác)
            "name": str((m.get("groupName") if thread == "group" else m.get("contactName")) or "")[:200],
            "phone": str(m.get("contactPhone") or "")[:30] if thread == "user" else ""}


def pull(now=None, close_days=(), by="tự động"):
    """Một lượt kéo số (gọi mạng xong mới ghi). close_days: các ngày cần chốt — đọc lại đủ tin của ngày đó."""
    if not _pull_lock.acquire(timeout=120):
        raise EngineError("Đang có lượt lấy số khác chạy – thử lại sau ít phút")
    try:
        return _pull(now or _now(), sorted(set(close_days)), by)
    except EngineError as e:
        db.set_meta("zl_last_pull", json.dumps({"at": _s(_now()), "ok": False, "error": str(e)[:400], "by": by}, ensure_ascii=False))
        raise
    finally:
        _pull_lock.release()


def _track_now(lbl, grp=()):
    """Thẻ (track_map) theo thẻ (lbl) và danh sách nhóm (grp) vừa đọc ở lượt này + phần đã lưu của các nick khác + nhóm CRM đã biết."""
    fresh = {aid for aid, _, _ in lbl}
    rows, kw = _ctx()
    rows = [r for r in rows if r["account_id"] not in fresh]
    rows += [{"account_id": aid, "name": x["name"], "threads": x["threads"], "groups": x.get("groups") or []} for aid, L, ok in lbl if ok for x in L]
    for aid, G in grp:
        for g in G:
            kw["names"][(aid, g["id"])] = g["name"] or kw["names"].get((aid, g["id"]), "")
    return track_map(rows, cfg(), **kw)


def _ver(v):
    """"3.3.4-lb.5" → (3, 3, 4, 5); không đọc được → (0,)."""
    m = re.match(r"\s*(\d+)\.(\d+)\.(\d+)(?:-lb\.(\d+))?", str(v or ""))
    return tuple(int(x or 0) for x in m.groups()) if m else (0,)


def _full_groups_ok():
    """Máy Zalo hiểu groupSelfOnly&fullGroupIds (bản ≥ 3.3.4-lb.4, theo /health). Không hỏi được → coi như bản cũ (có nhóm khách thì đọc cả
    tin nhóm — đúng nhưng nặng, một lượt)."""
    try:
        h = _get("/health", timeout=10)
    except EngineError:
        return False
    return isinstance(h, dict) and _ver(h.get("version")) >= FULL_GROUPS_VER


STREAM_KEYS = ("accountId", "threadType", "groupSelfOnly", "fullGroupIds")


def _streams(groups, account_ids, full_ok):
    """Tham số các luồng đọc /messages của một lượt (mỗi luồng một con trỏ). groups = {nick: {id nhóm khách}}. Nhóm: chỉ tin của chính nick
    (groupSelfOnly) — trừ nhóm khách theo dõi trả lời (fullGroupIds: đủ tin mọi thành viên); nhóm cộng đồng không bao giờ kéo cả luồng tin về.
    Quá FULL_GROUPS_MAX id nhóm: chia theo nick (nick nào quá nữa thì thêm luồng chỉ đọc nhóm). Máy Zalo bản cũ (không hiểu fullGroupIds): có
    nhóm khách thì đọc cả tin nhóm như trước (CRM chỉ giữ tin của nhóm khách), không có thì groupSelfOnly."""
    allg = sorted({g for v in groups.values() for g in v})
    if not full_ok:
        return [{}] if allg else [{"groupSelfOnly": 1}]
    if len(allg) <= FULL_GROUPS_MAX:
        return [{"groupSelfOnly": 1, **({"fullGroupIds": ",".join(allg)} if allg else {})}]
    out = []
    for aid in sorted(set(account_ids) | set(groups)):
        g = sorted(groups.get(aid, ()))
        out.append({"accountId": aid, "groupSelfOnly": 1, **({"fullGroupIds": ",".join(g[:FULL_GROUPS_MAX])} if g else {})})
        for i in range(FULL_GROUPS_MAX, len(g), FULL_GROUPS_MAX):
            out.append({"accountId": aid, "threadType": "group", "groupSelfOnly": 1, "fullGroupIds": ",".join(g[i:i + FULL_GROUPS_MAX])})
    return out


def _stream_p(p):
    return {k: p[k] for k in STREAM_KEYS if isinstance(p, dict) and k in p}


def _pull(now, close_days, by):
    today = now.date()
    days_from = window_from(today, _closed_to())
    if close_days:
        days_from = min(days_from, close_days[0])
    d0 = datetime.combine(days_from, time())
    accounts = _get("/accounts") or []
    status = _get("/status-log", {"from": to_utc(d0 - timedelta(days=1)), "to": to_utc(now)}) or []
    friends = _get("/friends", {"from": to_utc(d0), "to": to_utc(now)}) or []
    lbl = _labels_pull(now, accounts)                            # thẻ phân loại: nhóm khách theo dõi trả lời, nhóm cộng đồng, nội bộ
    grp = _groups_pull(now, accounts)                            # tên nhóm: nhóm của sale nào (theo tên nhóm), nhóm tư liệu
    Tn = _track_now(lbl, grp)
    tracked = Tn["cust"]                                          # (nick, mã) có lượt khách: UID khách 1-1 gắn thẻ nhóm khách + nhóm khách
    by_acc = {}                                                   # tính cho sale của nick (theo tên nhóm / thẻ / sửa tay ở Chọn nhóm)
    for aid, ext in Tn["cust_g"]:                                 # chỉ id NHÓM khách vào fullGroupIds (không đưa hàng nghìn UID khách 1-1)
        if GROUP_ID_RE.match(ext):
            by_acc.setdefault(aid, set()).add(ext)
    full_ok = _full_groups_ok()
    listed_ids = [str(a.get("id") or "")[:80] for a in accounts if isinstance(a, dict) and ID_RE.match(str(a.get("id") or "")[:80])] \
        if isinstance(accounts, list) else []
    streams = _streams(by_acc, listed_ids, full_ok)
    prev = {r["account_id"]: set(_j(r["grp_track"], [])) for r in db.rows("SELECT account_id, grp_track FROM zl_accounts")}
    # Tin mới LƯU kể từ lần trước (capturedAfter): gồm cả tin máy Zalo lưu muộn có giờ gửi cũ (nạp bù sau khi nick kết nối lại, quét lại
    # nhóm) — đọc theo giờ gửi thì tin đó nằm sau con trỏ, bị bỏ sót tới lúc chốt ngày. Mốc lưu = lúc bắt đầu lượt đọc (đồng hồ VPS chung),
    # lần sau đọc lùi CAP_OVERLAP giây; trùng thì ON CONFLICT bỏ. Lượt đọc chưa hết (quá MAX_PAGES): lần sau đọc tiếp từ con trỏ của từng
    # luồng chưa hết, cùng tham số. Nhóm: chỉ tin của chính nick + đủ tin của nhóm khách (_streams).
    cur = _j(db.get_meta("zl_cursor"), {}) or {}
    cur = cur if isinstance(cur, dict) else {}
    cap = from_utc(cur.get("cap"))
    left = cur.get("left") if isinstance(cur.get("left"), list) else None
    if left is None and cur.get("after"):                         # con trỏ bản trước (một luồng)
        left = [{"p": {"groupSelfOnly": 1} if cur.get("gso", 1) else {}, "after": cur["after"]}]
    if left and cur.get("seq") and cur.get("from"):
        started = from_utc(cur["seq"]) or now
        base = {"from": cur["from"], **({"capturedAfter": cur["ca"]} if cur.get("ca") else {})}
        todo = [(_stream_p(x.get("p")), x.get("after")) for x in left if isinstance(x, dict)]
    else:
        started = now
        if cap:
            frm = max(cap - timedelta(days=LATE_DAYS), now - timedelta(days=30))
            base = {"from": to_utc(frm), "capturedAfter": to_utc(cap - timedelta(seconds=CAP_OVERLAP))}
        else:
            base = {"from": to_utc(d0)}                         # lần đầu: cả khoảng chưa chốt
        todo = [(p, None) for p in streams]
    to = to_utc(now + timedelta(minutes=1))
    per = max(1, MAX_PAGES // max(1, len(todo)))
    items, rest = [], []
    for p, after in todo:
        x, after, more_ = _fetch({**base, **p, "to": to, "limit": PAGE, "withContent": 0}, after, max_pages=per)
        items += x
        if more_:
            rest.append({"p": p, "after": after})
    more = bool(rest)
    for d in close_days:                                          # chốt ngày: đọc lại đủ tin của ngày đó
        a = datetime.combine(d, time())
        for p in streams:
            x, _, _ = _fetch({**p, "from": to_utc(a), "to": to_utc(a + timedelta(days=1)), "limit": PAGE, "withContent": 0})
            items += x
    # Nhóm vừa gắn thẻ nhóm khách / vừa được chọn ở Nick Zalo › Sửa ngoại lệ: tin cũ của thành viên đã qua mốc capturedAfter → đọc riêng các
    # nhóm đó từ đầu khoảng chưa chốt (chỉ tin nhóm của nick + đủ tin các nhóm mới). Đọc chưa hết (quá BACKFILL_PAGES) thì lượt sau đọc tiếp
    # từ con trỏ (zl_cursor.bf); nhóm chỉ vào grp_track (đã đọc) khi đọc hết trang — không bao giờ mất tin vì luồng tin nhóm khác lấp đầy
    # các trang. Nhóm bỏ chọn / thôi gắn thẻ ra khỏi grp_track: chọn lại thì đọc bù lại.
    bf_old = cur.get("bf") if isinstance(cur.get("bf"), dict) else {}
    bf_new, done = {}, {}
    for aid, gs in sorted(by_acc.items()):
        pend = bf_old.get(aid) if isinstance(bf_old.get(aid), dict) else {}
        ids = [g for g in (pend.get("ids") or []) if g in gs] if pend.get("from") else []
        if ids:
            frm, after = pend["from"], pend.get("after")
        else:
            ids, frm, after = sorted(gs - prev.get(aid, set()))[:FULL_GROUPS_MAX], to_utc(d0), None
        if not ids:
            continue
        x, after, more_ = _fetch({"accountId": aid, "threadType": "group", "from": frm, "to": to, "limit": PAGE, "withContent": 0,
                                  **({"groupSelfOnly": 1, "fullGroupIds": ",".join(ids)} if full_ok else {})}, after, max_pages=BACKFILL_PAGES)
        want = set(ids)
        items += [m for m in x if isinstance(m, dict) and str(m.get("externalThreadId") or "") in want]
        if more_ and after:
            bf_new[aid] = {"ids": ids, "from": frm, "after": after}
        else:
            done[aid] = want
    new_cur = ({"cap": cur.get("cap"), "seq": to_utc(started), "from": base["from"], "ca": base.get("capturedAfter"), "left": rest}
               if more else {"cap": to_utc(started)})
    if bf_new:
        new_cur["bf"] = bf_new
    track_new = {aid: (prev.get(aid, set()) & by_acc.get(aid, set())) | done.get(aid, set()) for aid in set(by_acc) | set(prev)}
    rows, seen = [], set()
    for r in (_msg_row(m) for m in items if isinstance(m, dict)):
        if not r or r["id"] in seen:
            continue
        if r["thread"] == "group" and r["sender"] != "self" and (r["account_id"], r["ext_id"]) not in tracked:
            continue                                              # tin thành viên của nhóm cộng đồng / nhóm khác: không lưu
        seen.add(r["id"])
        rows.append(r)
    # ngày có tin lưu muộn (trước khoảng chưa chốt, tối đa LATE_DAYS ngày): tính lại cả ngày đó
    late = min((r["at"][:10] for r in rows if r["at"][:10] < days_from.isoformat()), default=None)
    rc_from = max(date.fromisoformat(late), today - timedelta(days=LATE_DAYS)) if late else days_from
    rc_from = min(rc_from, days_from)
    t = _s(now)
    listed = []
    with db.cursor() as con:
        for a in accounts if isinstance(accounts, list) else []:
            aid = str(a.get("id") or "")[:80]
            if not ID_RE.match(aid):
                continue
            listed.append(aid)
            con.execute("""INSERT INTO zl_accounts(account_id,name,phone,zalo_uid,status,last_connected,active,seen,updated,gone) VALUES(?,?,?,?,?,?,1,?,?,'')
                           ON CONFLICT(account_id) DO UPDATE SET name=excluded.name, phone=excluded.phone, zalo_uid=excluded.zalo_uid,
                           status=excluded.status, last_connected=excluded.last_connected, seen=excluded.seen, gone=''""",
                        (aid, str(a.get("name") or "")[:120], str(a.get("phone") or "")[:30], str(a.get("zaloUid") or "")[:80],
                         str(a.get("status") or "")[:30], _s(from_utc(a.get("lastConnectedAt"))) or "", t, t))
        if listed:                                                # nick không còn trên máy Zalo (đã gỡ / lưu trữ, QR mới không thành)
            con.execute(f"""UPDATE zl_accounts SET gone=?, status='removed' WHERE COALESCE(gone,'')='' AND account_id NOT IN ({','.join('?' * len(listed))})""",
                        (t, *listed))
        for aid, L, ok in lbl:
            _labels_store(con, aid, L, ok, now)
        for aid, G in grp:
            _groups_store(con, aid, G, now)
        for aid, g in track_new.items():                         # nhóm khách đã đọc hết tin (lần sau chỉ đọc lại nhóm mới gắn thẻ)
            if g != prev.get(aid, set()):
                con.execute("UPDATE zl_accounts SET grp_track=? WHERE account_id=?", (json.dumps(sorted(g)), aid))
        for s in status if isinstance(status, list) else []:
            st = from_utc(s.get("startedAt"))
            if not st or not s.get("accountId"):
                continue
            con.execute("""INSERT INTO zl_status(account_id,status,started,ended,reason) VALUES(?,?,?,?,?)
                           ON CONFLICT(account_id,started) DO UPDATE SET status=excluded.status, ended=excluded.ended, reason=excluded.reason""",
                        (str(s["accountId"])[:80], str(s.get("status") or "")[:30], _s(st), _s(from_utc(s.get("endedAt"))),
                         str(s.get("reason") or "")[:200]))
        for f in friends if isinstance(friends, list) else []:
            ft = from_utc(f.get("becameFriendAt"))
            if not ft or not f.get("accountId") or not f.get("contactId"):
                continue
            con.execute("""INSERT INTO zl_friends(account_id,contact_id,name,at) VALUES(?,?,?,?)
                           ON CONFLICT(account_id,contact_id) DO UPDATE SET name=excluded.name, at=excluded.at""",
                        (str(f["accountId"])[:80], str(f["contactId"])[:80], str(f.get("contactName") or "")[:200], _s(ft)))
        for r in rows:
            con.execute("""INSERT INTO zl_convs(conv_id,account_id,thread,ext_id,name,phone,last_at) VALUES(?,?,?,?,?,?,?)
                           ON CONFLICT(conv_id) DO UPDATE SET account_id=excluded.account_id, thread=excluded.thread, ext_id=excluded.ext_id,
                           name=CASE WHEN excluded.name<>'' THEN excluded.name ELSE zl_convs.name END,
                           phone=CASE WHEN excluded.phone<>'' THEN excluded.phone ELSE zl_convs.phone END,
                           last_at=MAX(COALESCE(zl_convs.last_at,''), excluded.last_at)""",
                        (r["conv_id"], r["account_id"], r["thread"], r["ext_id"], r["name"], r["phone"], r["at"]))
            con.execute("""INSERT INTO zl_msgs(id,account_id,conv_id,thread,ext_id,contact_id,sender,via,ctype,at,deleted,backfill,sender_uid)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET at=excluded.at, deleted=excluded.deleted, via=excluded.via, ctype=excluded.ctype,
                           sender_uid=CASE WHEN excluded.sender_uid<>'' THEN excluded.sender_uid ELSE zl_msgs.sender_uid END""",
                        (r["id"], r["account_id"], r["conv_id"], r["thread"], r["ext_id"], r["contact_id"], r["sender"], r["via"], r["ctype"],
                         r["at"], r["deleted"], r["backfill"], r["sender_uid"]))
        con.execute("INSERT INTO meta(key,value) VALUES('zl_cursor',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(new_cur),))
        if close_days:
            con.execute("DELETE FROM zl_msgs WHERE at<?", (_s(now - timedelta(days=KEEP_DAYS)),))
            con.execute("DELETE FROM zl_status WHERE ended IS NOT NULL AND ended<?", (_s(now - timedelta(days=KEEP_DAYS)),))
    res = recompute(now, rc_from, {d.isoformat() for d in close_days}, keep_before=days_from)
    n_todo = todo_fill(now, rc_from, {d.isoformat() for d in close_days})
    alerts = _offline_alerts(now)
    state = {"at": t, "ok": True, "msgs": len(rows), "accounts": len(accounts) if isinstance(accounts, list) else 0, "turns": res["turns"],
             "todo": n_todo, "from": rc_from.isoformat(), "by": by, "more": more, "offline_alerts": len(alerts)}
    db.set_meta("zl_last_pull", json.dumps(state, ensure_ascii=False))
    if rows or n_todo or close_days:
        live.emit("zalo", who=None if by == "tự động" else by, data={"pull": t})   # người bấm Lấy số ngay: trang tự vẽ lại, không hiện nút "cập nhật mới"
    if n_todo and _todo_emit_due(now, by != "tự động" or bool(close_days)):
        live.emit("todo", who="zalo")
    return state


def _todo_emit_due(now, force=False):
    """Báo trình duyệt "có số to-do mới" tối đa TODO_EMIT_EVERY phút / lần (mỗi 5 phút lấy số là số chào hàng lại tăng)."""
    last = _p(db.get_meta("zl_todo_emit"))
    if not force and last and last <= now and (now - last).total_seconds() < TODO_EMIT_EVERY * 60:
        return False
    db.set_meta("zl_todo_emit", _s(now))
    return True


def _offline_alerts(now):
    """Nick đã ghép đang mất kết nối, hôm nay mất quá offline_max phút làm việc → báo sale + trưởng nhóm (một lần / nick / ngày): lúc mất kết
    nối CRM không đo được trả lời khách (lượt khách thành "thiếu dữ liệu", không vào KPI) và to-do Zalo không tự điền."""
    from . import dangbai
    c, today = cfg(), now.date().isoformat()
    sent = {k: v for k, v in (_j(db.get_meta("zl_offline_alert"), {}) or {}).items() if v == today}
    out = []
    for r in db.rows("""SELECT d.account_id, d.offline_min, a.name, a.username, a.status FROM zl_daily d JOIN zl_accounts a ON a.account_id=d.account_id
                        WHERE d.d=? AND d.sale<>'' AND a.active=1 AND COALESCE(a.username,'')<>'' AND COALESCE(a.gone,'')=''
                        AND COALESCE(a.status,'')<>'connected' AND d.offline_min>?""", (today, c["offline_max"])):
        if r["account_id"] in sent:
            continue
        who = {r["username"]} | set(dangbai.approvers_of("group", r["username"]))
        live.emit("zalo", text=(f"Nick Zalo {r['name'] or r['account_id']} mất kết nối {r['offline_min']} phút trong giờ làm – quét lại QR (Zalo sale › "
                                f"Nick Zalo). Lúc mất kết nối CRM không đo được trả lời khách, to-do Zalo không tự điền.")[:300], notify=sorted(who))
        sent[r["account_id"]] = today
        out.append(r["account_id"])
    if out:
        db.set_meta("zl_offline_alert", json.dumps(sent))
    return out


def close_due(now):
    """Ngày cần chốt lúc này (06:30 trở đi: hôm qua và các ngày trước đó chưa chốt, tối đa OPEN_DAYS)."""
    if now.strftime("%H:%M") < CLOSE_AT:
        return []
    y, ct = now.date() - timedelta(days=1), _closed_to()
    first = max(ct + timedelta(days=1), y - timedelta(days=OPEN_DAYS - 1)) if ct else y
    return [first + timedelta(days=i) for i in range((y - first).days + 1)]


def tick(now=None):
    now = now or _now()
    if not configured():
        return None
    days = close_due(now)
    if days:
        res = pull(now, close_days=days)
        db.set_meta("zl_closed_to", days[-1].isoformat())
        return res
    ph = _span(cfg()["pull_hours"])
    m = now.hour * 60 + now.minute
    if ph and ph[0] <= m <= ph[1]:
        return pull(now)
    return None


def start():
    reset_sending()                     # tiến trình vừa khởi động: không còn lượt gửi nào đang chạy
    def loop():
        _time.sleep(120)
        while True:
            try:
                tick()
            except EngineError as e:
                log.warning("zalo: %s", e)
            except Exception:
                log.exception("zalo tick")
            _time.sleep(EVERY)
    threading.Thread(target=loop, daemon=True, name="zalo").start()


# ---------------------------------------------------------------------------
# To-do: tự điền số việc ⚡ (Zalo: chào hàng, nhóm, kết bạn, cuộc gọi, nhóm đã ghép; Đăng bài: bài fanpage)
# ---------------------------------------------------------------------------
def zsrc(it):
    """Chỉ số tự đếm của một việc to-do (None = việc báo tay)."""
    if not isinstance(it, dict) or it.get("auto") not in AUTO_TAGS:
        return None
    v = it.get("zsrc") or KEY_SRC.get(it.get("k"))
    return v if v in ZSRC else None


def _day_vals(d1, d2, sales=None):
    """{(sale, ngày): {greet, group, friend, call, photo, photo_ok, offline_min, at, accounts}} cộng các nick của sale."""
    q, a = "SELECT * FROM zl_daily WHERE d BETWEEN ? AND ? AND sale<>''", [d1, d2]
    if sales is not None:
        if not sales:
            return {}
        q += f" AND sale IN ({','.join('?' * len(sales))})"
        a += list(sales)
    out = {}
    for r in db.rows(q, a):
        x = out.setdefault((r["sale"], r["d"]), {"greet": 0, "group": 0, "friend": 0, "call": 0, "photo": 0, "photo_ok": 0, "offline_min": 0,
                                                 "at": "", "accounts": 0, "final": 1})
        x["greet"] += r["greet"] or 0
        x["photo"] += r["photos"] or 0
        x["photo_ok"] = max(x["photo_ok"], r["photo_ok"] or 0)          # có nick ở trong nhóm tư liệu: tự đếm số bài
        x["group"] += r["cgroups"] or 0
        x["friend"] += r["friends"] or 0
        x["call"] += r["calls"] or 0
        x["offline_min"] = max(x["offline_min"], r["offline_min"] or 0)
        x["at"] = max(x["at"], r["at"] or "")
        x["accounts"] += 1
        x["final"] = min(x["final"], r["final"] or 0)
    return out


def _days(d1, d2):
    a, b = date.fromisoformat(d1), date.fromisoformat(d2)
    return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def _fanpage_vals(d1, d2, sales=None):
    """Bài fanpage đã đăng qua trang Đăng bài, tính cho người tạo bài (tài khoản có tên sale) → {(sale, ngày): số bài}."""
    users = {r["username"]: r["sale"] for r in db.rows("""SELECT username, TRIM(sale_name) sale FROM crm_users
                                                         WHERE COALESCE(sale_name,'')<>'' AND COALESCE(active,1)=1""")}
    out = {}
    for r in db.rows("""SELECT created_by u, COALESCE(NULLIF(substr(posted,1,10),''), d) day, COUNT(*) n FROM fbp_posts
                        WHERE kind='page' AND status='posted' AND COALESCE(NULLIF(substr(posted,1,10),''), d) BETWEEN ? AND ? GROUP BY 1, 2""",
                     (d1, d2)):
        s = users.get(r["u"])
        if s and (sales is None or s in sales):
            out[(s, r["day"])] = out.get((s, r["day"]), 0) + r["n"]
    return out


def auto_vals(d1, d2, sales=None, its=None):
    """Số tự đếm của các việc ⚡ → {(sale, ngày): {at, offline_min, nodata, zalo, vals: {việc: số}}}. Việc theo Zalo chỉ có số khi sale có
    nick đã ghép (ngày đó có số Zalo); bài fanpage cho mọi sale (sales cho trước: kể cả 0)."""
    from . import todo
    c = cfg()
    its = its if its is not None else [(it["k"], zsrc(it)) for it in todo.items() if zsrc(it)]
    if not its:
        return {}
    has_fp = any(src == "fanpage" for _, src in its)
    zl = _day_vals(d1, d2, sales)
    fp = _fanpage_vals(d1, d2, sales) if has_fp else {}
    keys = set(zl) | set(fp)
    if sales is not None and has_fp:
        keys |= {(s, d) for s in sales for d in _days(d1, d2)}
    out = {}
    for key in keys:
        z = zl.get(key)
        x = {"at": z["at"] if z else "", "offline_min": z["offline_min"] if z else 0, "zalo": bool(z),
             "nodata": bool(z) and z["offline_min"] > c["offline_max"], "vals": {}}
        for k, src in its:
            if src == "fanpage":
                x["vals"][k] = fp.get(key, 0)
            elif src == "photo":
                if z and z["photo_ok"]:                            # nick không ở trong nhóm tư liệu nào: sale báo tay
                    x["vals"][k] = z["photo"]
            elif z:
                x["vals"][k] = z[src]
        if x["vals"]:
            out[key] = x
    return out


def crm_graded(r):
    """Ô do CRM tự chấm mà chưa ai sửa kết quả (trưởng nhóm / kế toán chấm lại thì thôi là của CRM)."""
    return bool(r) and r["status"] in ("pass", "fail") and (r["auto_grade"] or "") in AUTO_GRADER \
        and r["reviewed_by"] == AUTO_GRADER[r["auto_grade"]]


def _clear(con, r):
    """Bỏ số tự điền của một ô (ô chỉ có số tự điền thì về "chưa báo"; có ghi chú / ảnh thì giữ trạng thái). Ô CRM đã tự chấm: bỏ luôn
    kết quả tự chấm (không còn số tự đếm để chấm — sale báo tay, trưởng nhóm chấm như cũ)."""
    if crm_graded(r):
        con.execute("""UPDATE todo_checks SET value=NULL, auto_src='', auto_grade='', reviewed_by=NULL, reviewed_at=NULL, review_note='',
                       status=CASE WHEN COALESCE(note,'')<>'' OR COALESCE(proof,'[]')<>'[]' THEN 'sent' ELSE '' END WHERE id=?""", (r["id"],))
        return
    con.execute("""UPDATE todo_checks SET value=NULL, auto_src='',
                   status=CASE WHEN COALESCE(note,'')<>'' OR COALESCE(proof,'[]')<>'[]' THEN status ELSE '' END WHERE id=?""", (r["id"],))


def _auto_grade(con, r, kpi, tag, nodata, t):
    """Hết ngày làm việc: CRM tự chấm ô ⚡ còn số tự đếm — số ≥ KPI của việc → ĐẠT, thiếu → CHƯA ĐẠT (người chấm = AUTO_GRADER).
    Không đụng: ô người đã chấm, ô số do người nhập (auto_src khác), ô người đã bỏ chấm sau khi CRM chấm, việc không có số KPI; ngày nick mất
    kết nối mà chưa đủ KPI thì để sale báo tay. Ô CRM đã chấm: chấm lại khi số đổi. Trả 1 nếu đã ghi."""
    if kpi in (None, "") or not r or (r["auto_src"] or "") != tag or r["value"] is None:
        return 0
    try:
        k = float(kpi)
    except (TypeError, ValueError):
        return 0
    mine = crm_graded(r)
    if not mine and (r["status"] != "sent" or r["auto_grade"]):
        return 0                                                   # người đã chấm / đã bỏ chấm kết quả của CRM: để người chấm
    x = float(r["value"])
    if nodata and x < k:
        return 0
    st, note = ("pass" if x >= k else "fail"), f"Số tự đếm {x:g} / KPI {k:g}"
    if mine and r["status"] == st and r["review_note"] == note:
        return 0
    con.execute("UPDATE todo_checks SET status=?, review_note=?, reviewed_by=?, reviewed_at=?, auto_grade=? WHERE id=?",
                (st, note, AUTO_GRADER[tag], t, tag, r["id"]))
    return 1


def _fill_one(con, r, key, src, kpi, tag, val, nodata, final, t):
    """Ghi số tự đếm vào một ô to-do (xem todo_fill). Trả 1 nếu đã ghi."""
    d, sale, k = key
    mine = bool(r) and (r["auto_src"] or "") in AUTO_TAGS
    if ZMODE.get(src) == "min":                        # số tối thiểu: người nhập số lớn hơn thì giữ
        if mine and r["value"] == val:
            return 0
        if not mine and (val <= 0 or (r and r["value"] is not None and r["value"] >= val)):
            return 0
        if mine and val <= 0:
            _clear(con, r)
            return 1
    elif r and r["value"] is not None and not mine:
        return 0                                       # số do người nhập
    elif nodata and src not in NODATA_FREE and kpi not in (None, "") and val < float(kpi):
        if mine:                                       # nick mất kết nối: bỏ số tự điền, để sale báo tay
            _clear(con, r)
            return 1
        return 0
    elif not final and val <= 0 and not r:
        return 0                                       # sáng sớm chưa làm gì: chưa tạo ô
    elif mine and r["value"] == val and (r["status"] == "sent" or crm_graded(r)):
        return 0
    if r:                                              # ô CRM đã tự chấm: giữ kết quả, _auto_grade chấm lại theo số mới
        con.execute("UPDATE todo_checks SET value=?, status=?, auto_src=?, updated=?, updated_by=? WHERE id=?",
                    (val, r["status"] if crm_graded(r) else "sent", tag, t, tag, r["id"]))
    else:
        con.execute("""INSERT INTO todo_checks(d,sale,item,status,value,note,proof,updated,updated_by,auto_src)
                       VALUES(?,?,?,'sent',?,'','[]',?,?,?)""", (d, sale, k, val, t, tag, tag))
    return 1


def todo_fill(now, days_from, final_days=()):
    """Ghi số việc ⚡ của các ngày chưa chốt (từ todo_from, thứ 2 – thứ 7, không phải ngày lễ / ngày nghỉ của sale, tháng chưa chốt KPI).
    Ô đã có người chấm (pass / fail) thì giữ nguyên. Việc "khoá" (chào hàng, nhóm cộng đồng, kết bạn): số do người nhập thì giữ nguyên;
    nick mất kết nối quá lâu mà chưa đủ KPI thì không tự điền. Việc "tối thiểu" (cuộc gọi Zalo, bài fanpage): chỉ nâng số lên bằng số tự
    đếm, số người nhập lớn hơn thì giữ. Hết ngày làm việc (ngày đã qua / ngày chốt): CRM tự chấm ô còn số tự đếm (_auto_grade); ô CRM đã
    tự chấm vẫn nhận số đến muộn và chấm lại. Trả số ô đã ghi."""
    from . import kpi_score, todo
    c = cfg()
    items = {it["k"]: (zsrc(it), it.get("kpi")) for it in todo.items() if zsrc(it)}
    if not items:
        return 0
    today = now.date()
    first = max(days_from, date.fromisoformat(c["todo_from"]))
    days = [first + timedelta(days=i) for i in range((today - first).days + 1)]
    days = [d for d in days if d.weekday() != 6]
    if not days:
        return 0
    ds = [d.isoformat() for d in days]
    shut = {r["ym"] for r in db.rows("SELECT ym FROM kpi_close")}
    hol = kpi_score.holidays(ds)
    ds = [d for d in ds if d not in hol and d[:7] not in shut]
    vals = auto_vals(min(ds), max(ds), its=[(k, v[0]) for k, v in items.items()]) if ds else {}
    in_team = {s["sale"] for s in todo._sales(None)}
    leads = todo.auto_sales()
    sales = sorted({s for s, _ in vals if s in in_team and s not in leads})
    off = kpi_score.off_days(sales, ds)
    t = work._iso(now)
    n = 0
    with db.cursor() as con:
        for (sale, d), v in vals.items():
            if sale not in sales or d not in ds or (sale, d) in off:
                continue
            final = d in final_days or d < today.isoformat()
            for k, val in v["vals"].items():
                src, kpi = items[k]
                tag, val = ("dangbai" if src == "fanpage" else "zalo"), float(val)
                q = ("SELECT * FROM todo_checks WHERE d=? AND sale=? AND item=?", (d, sale, k))
                r = con.execute(*q).fetchone()
                if r and r["status"] in ("pass", "fail") and not crm_graded(r):
                    continue                                       # người đã chấm: không đụng
                w = _fill_one(con, r, (d, sale, k), src, kpi, tag, val, v["nodata"], final, t)
                n += w
                if final:                                          # hết ngày làm việc: CRM tự chấm
                    n += _auto_grade(con, con.execute(*q).fetchone() if w else r, kpi, tag, v["nodata"] and src not in NODATA_FREE, t)
    return n


def todo_info(d, sales):
    """Phần tự đếm của To-do list ngày d: {sale: {at, nodata, offline_min, zalo, vals: {việc: số}}}."""
    c = cfg()
    if not sales or d < c["todo_from"]:
        return {}
    return {s: x for (s, _), x in auto_vals(d, d, list(sales)).items()}


def todo_ctx():
    """Cho câu giải thích ⚡ ở To-do list: ngày bắt đầu tự đếm (trước ngày đó sale báo tay như cũ) và các sale đang có nick Zalo công ty
    ghép trong CRM (chưa có số tự đếm thì nói đúng lý do: trước ngày bắt đầu / chưa ghép nick / chưa có số)."""
    from . import reports
    mg = reports.merged_sales()
    nicks = {x["sale"] for x in _accounts().values() if x["sale"] and x["active"] and not x["gone"]}
    return {"from": cfg()["todo_from"], "nicks": sorted(nicks | {mg.get(s, s) for s in nicks})}


def _num(v):
    try:
        return None if v in (None, "") else float(str(v).replace(",", "."))
    except ValueError:
        return None


def todo_locked(d, sale, item_key, value=None):
    """Sale báo số việc ⚡: việc "khoá" không sửa tay khi ngày đó đã có số tự đếm (trừ ngày nick mất kết nối); việc "tối thiểu" không ghi
    nhỏ hơn số tự đếm. Trả lý do từ chối, hoặc None."""
    from . import todo
    it = next((i for i in todo.items() if i.get("k") == item_key), None)
    src = zsrc(it)
    if not src or d < cfg()["todo_from"]:
        return None
    info = todo_info(d, [sale]).get(sale)
    if not info or item_key not in info["vals"]:
        return None
    v, frm = float(info["vals"][item_key]), ZMETA[src]["from"]
    if ZMODE.get(src) == "min":
        x = _num(value)
        if v > 0 and (x is None or x < v):
            return (f"Số đã làm không nhỏ hơn {v:g} – số CRM tự đếm từ {frm}"
                    + {"call": " (gọi thêm bằng điện thoại thì ghi tổng số, lớn hơn)",
                       "friend": " (số người đã đồng ý kết bạn; ghi số lời mời đã gửi nếu lớn hơn)"}.get(src, " (đăng thêm ngoài CRM thì ghi tổng số, lớn hơn)"))
        return None
    if info["nodata"] and src not in NODATA_FREE:
        return None
    return f"Số của việc này tự lấy từ {frm} (nick công ty) – không sửa tay; vẫn thêm ghi chú / ảnh được"


def todo_auto_keys(sale, d):
    """Việc ⚡ "khoá" đã có số tự đếm cho sale ngày d (bỏ khỏi "chưa báo" ở Việc cần làm / bản tin 8h). Việc "tối thiểu" vẫn nhắc."""
    from . import todo
    if not sale:
        return set()
    info = todo_info(d, [sale]).get(sale)
    if not info:
        return set()
    src = {it["k"]: zsrc(it) for it in todo.items() if zsrc(it)}
    return {k for k in info["vals"] if ZMODE.get(src.get(k)) != "min" and (not info["nodata"] or src.get(k) in NODATA_FREE)}


def manual_tag(d, sale, item_key):
    """Sale tự nhập số của việc ⚡ "khoá" vào ngày nick mất kết nối (CRM không tự điền được): đánh dấu để người chấm biết là số báo tay."""
    from . import todo
    it = next((i for i in todo.items() if i.get("k") == item_key), None)
    src = zsrc(it)
    if not src or ZMODE.get(src) == "min" or src in NODATA_FREE or d < cfg()["todo_from"]:
        return ""
    info = todo_info(d, [sale]).get(sale)
    return "nodata" if info and info["nodata"] else ""


# ---------------------------------------------------------------------------
# KPI "Trả lời KH"
# ---------------------------------------------------------------------------
def kpi_applies(ym):
    return str(ym)[:7] >= cfg()["kpi_from"]


def reply_days(sales, ds):
    """{(sale, ngày): (lượt đúng hạn, lượt được tính)} cho các (sale, ngày) có số Zalo (nick đã ghép). Lượt được tính = đúng hạn + chậm,
    bỏ lượt được miễn, đang chờ (chưa tới hạn), thiếu dữ liệu và lượt của hội thoại gắn thẻ "không tính" (⚙)."""
    if not sales or not ds:
        return {}
    q, qs = ",".join("?" * len(ds)), ",".join("?" * len(sales))
    out = {(r["sale"], r["d"]): [0, 0] for r in db.rows(
        f"SELECT DISTINCT sale, d FROM zl_daily WHERE d IN ({q}) AND sale IN ({qs})", (*ds, *sales))}
    for r in db.rows(f"""SELECT sale, d, SUM(state='ontime') ok, COUNT(*) n FROM zl_turns WHERE exempt=0 AND state IN ('ontime','slow')
                         AND COALESCE(skip_label,'')='' AND d IN ({q}) AND sale IN ({qs}) GROUP BY 1, 2""", (*ds, *sales)):
        if (r["sale"], r["d"]) in out:
            out[(r["sale"], r["d"])] = [r["ok"] or 0, r["n"] or 0]
    return {k: tuple(v) for k, v in out.items()}


def reply_gaps(sales, ds):
    """{(sale, ngày): (lượt thiếu dữ liệu, phút mất kết nối trong giờ làm)} — hiện cạnh % Trả lời KH (lượt thiếu dữ liệu không vào KPI)."""
    if not sales or not ds:
        return {}
    out = {}
    for r in db.rows(f"""SELECT sale, d, SUM(nodata) nd, MAX(offline_min) off FROM zl_daily WHERE d IN ({','.join('?' * len(ds))})
                         AND sale IN ({','.join('?' * len(sales))}) GROUP BY 1, 2""", (*ds, *sales)):
        out[(r["sale"], r["d"])] = (r["nd"] or 0, r["off"] or 0)
    return out


# ---------------------------------------------------------------------------
# Quyền
# ---------------------------------------------------------------------------
def _mgr(u):
    return is_admin(u) or can(u, "manage")


def _need_mgr(u):
    if not _mgr(u):
        raise HTTPException(403, "Chỉ quản trị / người có quyền quản lý dữ liệu được làm việc này")


def _need_admin(u):
    if not is_admin(u):
        raise HTTPException(403, "Chỉ quản trị đổi kết nối máy Zalo")


def visible_accounts(u):
    """Nick người này được xem: quản lý / BGĐ (phạm vi tất cả) mọi nick, kể cả chưa ghép; trưởng nhóm nick của team; sale nick của mình."""
    see = team_names(u)
    acc = _accounts()
    if see is None:
        return acc
    see = set(see)
    return {k: a for k, a in acc.items() if a["active"] and a["sale"] and a["sale"] in see}


def _can_exempt(u, sale):
    from . import todo
    rv = todo._review(u)
    return rv is None or sale in rv


def _range(q):
    t = _now().date()
    try:
        d1 = date.fromisoformat(str(q.get("from") or t.isoformat())[:10])
        d2 = date.fromisoformat(str(q.get("to") or d1.isoformat())[:10])
    except ValueError:
        raise HTTPException(400, "Ngày không hợp lệ")
    if d2 < d1:
        d1, d2 = d2, d1
    if (d2 - d1).days > 92:
        raise HTTPException(400, "Chọn tối đa 3 tháng")
    return d1, d2


# ---------------------------------------------------------------------------
# API trang Zalo sale
# ---------------------------------------------------------------------------
def _engine_state():
    last = _j(db.get_meta("zl_last_pull"), {}) or {}
    return {"configured": configured(), "last": last, "test_mode": config.TEST_MODE, "base": base_url() if configured() else ""}


@router.get("")
def overview(request: Request, user=Depends(current_user)):
    """Bảng theo sale: nick, to-do Zalo so KPI, % trả lời đúng hạn, khách đang chờ quá hạn (từ / tới ngày, mặc định hôm nay)."""
    from . import todo
    d1, d2 = _range(request.query_params)
    now, c = _now(), cfg()
    see = team_names(user)
    acc = visible_accounts(user)
    sales = todo._sales(None if see is None else set(see))
    known = {s["sale"] for s in sales}
    for a in acc.values():
        if a["sale"] and a["sale"] not in known:
            sales.append({"sale": a["sale"], "team": "(Chưa xếp team)"})
            known.add(a["sale"])
    nicks = {}
    for a in acc.values():
        nicks.setdefault(a["sale"] or "", []).append({"account_id": a["account_id"], "name": a["name"], "phone": a["phone"],
                                                      "status": "removed" if a["gone"] else a["status"], "last_connected": a["last_connected"]})
    day, t0 = {}, now.date().isoformat()
    for r in db.rows("SELECT * FROM zl_daily WHERE d BETWEEN ? AND ?", (d1.isoformat(), d2.isoformat())):
        if r["account_id"] not in acc:
            continue
        k = r["sale"] if r["sale"] in known else ("" if see is None and not r["sale"] else None)
        if k is None:
            continue
        x = day.setdefault(k, {"greet": 0, "group": 0, "friend": 0, "call": 0, "photo": 0, "photo_ok": 0, "msg_in": 0, "msg_out": 0, "ontime": 0,
                               "slow": 0, "wait": 0, "nodata": 0, "exempt": 0, "skipped": 0, "offline_min": 0, "days": set(), "wdays": set(),
                               "avg": {"greet": 0, "group": 0, "friend": 0, "call": 0, "photo": 0}})
        x["photo_ok"] = max(x["photo_ok"], r["photo_ok"] or 0)               # nick ở trong nhóm tư liệu: Tư liệu tự đếm, không thì sale báo tay
        for f, g in (("greet", "greet"), ("group", "cgroups"), ("friend", "friends"), ("call", "calls"), ("photo", "photos"),
                     ("msg_in", "msg_in"), ("msg_out", "msg_out"),
                     ("ontime", "ontime"), ("slow", "slow"), ("wait", "wait"), ("nodata", "nodata"), ("exempt", "exempt"), ("skipped", "skipped"),
                     ("offline_min", "offline_min")):
            x[f] += r[g] or 0
        x["days"].add(r["d"])
        if (r["work_min"] or 0) > 0 and r["d"] < t0:              # trung bình: chỉ ngày làm việc đã qua (bỏ CN, lễ, ngày nghỉ, hôm nay)
            x["wdays"].add(r["d"])
            for f, g in (("greet", "greet"), ("group", "cgroups"), ("friend", "friends"), ("call", "calls"), ("photo", "photos")):
                x["avg"][f] += r[g] or 0
    waiting = {}
    for r in db.rows("""SELECT t.sale, t.account_id, t.in_at, t.due_at FROM zl_turns t WHERE t.out_at IS NULL AND t.exempt=0 AND t.state='slow'
                        AND COALESCE(t.skip_label,'')='' AND t.in_at>=?""", (_s(now - timedelta(days=7)),)):
        if r["account_id"] not in acc:
            continue
        w = waiting.setdefault(r["sale"] or "", {"n": 0, "oldest": None})
        w["n"] += 1
        w["oldest"] = min(w["oldest"] or r["in_at"], r["in_at"])
    zk = {}
    for it in todo.items():
        if zsrc(it) in ("greet", "group", "friend", "call", "photo") and zsrc(it) not in zk:
            zk[zsrc(it)] = it.get("kpi")
    leads = todo.auto_sales()
    rows = []
    for s in sales + ([{"sale": "", "team": ""}] if see is None and "" in (set(day) | set(nicks) | set(waiting)) else []):
        x = day.get(s["sale"]) or {}
        n_days, wd = len(x.get("days") or ()), len(x.get("wdays") or ())
        counted = (x.get("ontime") or 0) + (x.get("slow") or 0)
        rows.append({"sale": s["sale"], "team": s["team"], "lead": s["sale"] in leads, "nicks": nicks.get(s["sale"], []), "days": n_days,
                     "wdays": wd, "avg": {f: round(v / wd, 1) for f, v in (x.get("avg") or {}).items()} if wd else None,
                     **{k: x.get(k, 0) for k in ("greet", "group", "friend", "call", "photo", "photo_ok", "msg_in", "msg_out", "ontime", "slow", "wait",
                                                 "nodata", "exempt", "skipped", "offline_min")},
                     "pct": round(100 * x["ontime"] / counted, 1) if counted else None,
                     "waiting": (waiting.get(s["sale"]) or {}).get("n", 0), "waiting_oldest": (waiting.get(s["sale"]) or {}).get("oldest")})
    return {"from": d1.isoformat(), "to": d2.isoformat(), "rows": rows, "kpi": zk, "defs": defs(c), "threshold": c["threshold"],
            "kpi_from": c["kpi_from"], "todo_from": c["todo_from"], "lunch": c["lunch"], "hours_src": c["hours_src"], "hours": c["hours"],
            "skip_labels": c["skip_labels"], "cust_rule": rule_txt(c["cust_labels"], CUST_WORD), "comm_rule": rule_txt(c["comm_labels"], COMM_WORD),
            "pick_nicks": len(set(_picks()) & set(acc)), "owner_by_name": c["owner_by_name"], "owner_tag": OWNER_TAG,
            "engine": _engine_state(), "states": STATES,
            "me": {"admin": is_admin(user), "mgr": _mgr(user), "full": see is None, "sale": (user.get("sale_name") or "").strip(),
                   "exempt": todo._review(user) is None or bool(todo._review(user))}}


@router.get("/turns")
def turns_list(request: Request, user=Depends(current_user)):
    """Danh sách lượt khách (mặc định: chậm + đang chờ) theo phạm vi xem — tên khách, giờ nhắn, hạn trả lời, giờ trả lời, phút làm việc."""
    q = request.query_params
    d1, d2 = _range(q)
    acc = visible_accounts(user)
    if not acc:
        return {"turns": [], "states": STATES}
    state = q.get("state") or "late"
    sql = """SELECT t.*, c.name contact, c.phone FROM zl_turns t LEFT JOIN zl_convs c ON c.conv_id=t.conv_id
             WHERE t.d BETWEEN ? AND ?"""
    args = [d1.isoformat(), d2.isoformat()]
    if state == "skip":                                           # hội thoại gắn thẻ "không tính" (⚙)
        sql += " AND COALESCE(t.skip_label,'')<>''"
    elif state != "all":
        sql += " AND COALESCE(t.skip_label,'')=''"
    if state == "late":
        sql += " AND (t.state='slow' OR (t.state='wait' AND t.out_at IS NULL))"
    elif state in STATES:
        sql += " AND t.state=?"
        args.append(state)
    if q.get("sale") is not None and q.get("sale") != "__all__":
        sql += " AND t.sale=?"
        args.append(q.get("sale") or "")
    if q.get("exempt") == "0":
        sql += " AND t.exempt=0"
    out = []
    for r in db.rows(sql + " ORDER BY t.in_at DESC LIMIT 2000", args):
        a = acc.get(r["account_id"])
        if not a:
            continue
        r["nick"] = a["name"]
        r["can_exempt"] = bool(r["sale"]) and _can_exempt(user, r["sale"])
        r["replied"] = bool(r["out_at"])
        out.append(r)
        if len(out) >= 500:
            break
    return {"turns": out, "states": STATES}


@router.post("/exempt")
async def exempt(request: Request, user=Depends(current_user)):
    """Quản lý / trưởng nhóm (thành viên team, trừ chính mình) miễn một lượt khách không cần trả lời (khách nhắn "ok", đã gọi điện…)."""
    b = await request.json()
    try:
        tid = int(b.get("id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Thiếu lượt cần miễn")
    t = db.one("SELECT * FROM zl_turns WHERE id=?", (tid,))
    if not t or t["account_id"] not in visible_accounts(user):
        raise HTTPException(404, "Không thấy lượt này")
    if not t["sale"] or not _can_exempt(user, t["sale"]):
        raise HTTPException(403, "Chỉ quản lý / BGĐ / trưởng nhóm của sale này được miễn")
    if (t["d"] or "")[:7] in {r["ym"] for r in db.rows("SELECT ym FROM kpi_close")}:
        raise HTTPException(409, "Tháng này đã chốt KPI – không miễn được nữa")
    undo = bool(b.get("undo"))
    note = str(b.get("note") or "").strip()[:300]
    if not undo and not note:
        raise HTTPException(400, "Ghi lý do miễn (VD: khách chỉ nhắn cảm ơn, đã gọi điện cho khách)")
    with db.cursor() as con:
        con.execute("UPDATE zl_turns SET exempt=?, exempt_by=?, exempt_note=?, exempt_at=? WHERE id=?",
                    (0 if undo else 1, "" if undo else user["username"], "" if undo else note, "" if undo else work._iso(_now()), tid))
        _daily_counts(con, t["d"], t["account_id"])
    return {"ok": True}


def _conv_item(c, th, by_id, by_thread):
    """Một hội thoại máy Zalo trả về → dòng của tab Tin nhắn (labels = mã thẻ của nick: labelIds của máy Zalo; máy Zalo chưa gửi labelIds thì
    so mã hội thoại với các hội thoại của từng thẻ)."""
    cid = str(c.get("conversationId") or "")
    t = "group" if c.get("threadType") == "group" else "user"
    if t != th or not ID_RE.match(cid):
        return None                                               # máy Zalo cũ bỏ qua threadType: loại khác lấy ở lượt của loại đó
    ext = str(c.get("externalThreadId") or "")[:80]
    if isinstance(c.get("labelIds"), list):
        ids = {str(x) for x in c["labelIds"] if isinstance(x, (str, int)) and not isinstance(x, bool)}
    else:
        ids = set(by_thread.get(ext, ())) | (set(by_thread.get("g" + ext, ())) if t == "group" and ext else set())
    un = c.get("unread")
    un = int(un) if isinstance(un, (int, float)) and not isinstance(un, bool) and un > 0 else 0
    name = str((c.get("groupName") if t == "group" else c.get("contactName")) or "")[:200]
    return {"id": cid, "thread": t, "name": name, "phone": str(c.get("contactPhone") or "")[:30] if t == "user" else "",
            "last_at": _s(from_utc(c.get("lastMessageAt"))), "unread": un, "labels": sorted((i for i in ids if i in by_id), key=lambda i: by_id[i]["pos"]),
            "ext": ext}


@router.get("/convs")
def convs(request: Request, user=Depends(current_user)):
    """Hội thoại của một nick (lấy từ máy Zalo lúc xem, không lưu nội dung), lọc ở máy chủ: kind = user (khách chat riêng, mặc định) | group |
    all; lab = tên thẻ chỉ xem (lặp lại được; thẻ nick không có thì bỏ qua), untagged=1 = cả hội thoại chưa gắn thẻ; hide = tên thẻ ẩn;
    q = tìm tên / SĐT (không dấu). Trả kèm số hội thoại + số có tin chưa đọc theo từng loại (sau khi ẩn thẻ) và theo từng thẻ (trong loại đang
    xem). fresh=1: hỏi lại máy Zalo (không thì dùng danh sách vừa lấy trong CONV_TTL giây). Mọi nhóm đều hiện, mỗi nhóm có role: cust = nhóm
    khách tính trả lời cho sale của nick (why = name theo tên nhóm / label theo thẻ / include quản lý thêm tay), other = nhóm của sale khác
    (why name_other theo tên nhóm / other_pick quản lý thêm tay cho nick khác; for = sale đó) — nick này không trả lời ở đó là bình thường,
    comm = nhóm cộng đồng, skip = nội bộ. cust=1: chỉ nhóm khách tính trả lời (cust_n = số nhóm như vậy sau khi ẩn thẻ; other = số nhóm của
    sale khác trong loại đang xem)."""
    q = request.query_params
    aid = str(q.get("account") or "")
    if aid not in visible_accounts(user):
        raise HTTPException(404, "Không thấy nick này")
    try:
        lim = max(1, min(200, int(q.get("limit") or 100)))
    except ValueError:
        lim = 100
    kind = q.get("kind") if q.get("kind") in KINDS else "user"
    show = {_lkey(x) for x in q.getlist("lab")[:30] if _lname(x)}
    hide = {_lkey(x) for x in q.getlist("hide")[:30] if _lname(x)}
    untagged = q.get("untagged") == "1"
    text = _fold(_lname(q.get("q"))[:100])
    now = _now()
    try:                                                      # 90 ngày gần nhất (máy Zalo mặc định chỉ 7 ngày), mỗi loại tối đa 500
        lists = _conv_lists(aid, now, fresh=q.get("fresh") == "1")
    except EngineError as e:
        raise HTTPException(502, str(e))
    try:
        lb = labels_for(aid, now=now)
    except EngineError as e:                                  # thẻ lỗi: vẫn hiện hội thoại, chỉ lọc theo loại
        log.warning("zalo: không lấy được thẻ phân loại của nick %s: %s", aid, e)
        lb = {"labels": [], "ok": False, "at": ""}
    by_id = {x["id"]: x for x in lb["labels"]}
    by_thread = {}
    for x in lb["labels"]:
        for t in x["threads"]:
            by_thread.setdefault(t, []).append(x["id"])
    c0 = cfg()
    R = Rules(c0)
    kinds_of = {i: R.kinds(x["name"]) for i, x in by_id.items()}
    T, acc_all = _track(c=c0), _accounts()
    only_cust = q.get("cust") == "1"
    items, seen = [], set()
    for th in ("user", "group"):
        for c in lists.get(th) or []:
            it = _conv_item(c, th, by_id, by_thread)
            if it and it["id"] not in seen:
                seen.add(it["id"])
                ks = set().union(*(kinds_of[i] for i in it["labels"])) if it["labels"] else set()
                why = T["why"].get((aid, _gk(it["ext"]))) if th == "group" else None
                if th == "group" and not why:                      # nhóm CRM chưa biết tên / thẻ (vừa vào nhóm): theo thẻ đang có
                    why = ("skip", "") if "skip" in ks else ("label", "") if "cust" in ks else ("none", "")
                # role: skip = gắn thẻ nội bộ (không tính trả lời / chào hàng); cust = nhóm khách tính trả lời cho sale của nick; other = nhóm
                # của sale khác (theo tên nhóm / sửa tay tính cho nick khác) — nick này không có lượt khách ở nhóm đó; comm = nhóm cộng đồng
                if "skip" in ks or (why and why[0] == "skip"):
                    it["role"] = "skip"
                elif th == "user":
                    it["role"] = ""
                elif why[0] in TRACKED:
                    it["role"] = "cust"
                elif why[0] in ("name_other", "other_pick"):
                    it["role"] = "other"
                else:
                    it["role"] = "comm" if "comm" in ks and is_comm(T, aid, it["ext"]) else ""
                if th == "group" and it["role"] in ("cust", "other"):
                    it["why"] = why[0]
                if it["role"] == "other":
                    it["for"] = why[1] if why[0] == "name_other" else ", ".join(sorted({who(acc_all.get(x) or {"account_id": x}) for x in why[1]}))
                items.append(it)
    hid = {i for i, x in by_id.items() if _lkey(x["name"]) in hide}
    sel = {i for i, x in by_id.items() if _lkey(x["name"]) in show}

    def hidden(c):
        return any(i in hid for i in c["labels"])

    def cnt(L):
        return {"n": len(L), "unread": sum(1 for c in L if c["unread"])}
    kinds = {}
    for k in ("user", "group"):
        kinds[k] = {**cnt([c for c in items if c["thread"] == k and not hidden(c)]), "more": len(lists.get(k) or []) >= CONV_FETCH}
    kinds["all"] = {"n": kinds["user"]["n"] + kinds["group"]["n"], "unread": kinds["user"]["unread"] + kinds["group"]["unread"],
                    "more": kinds["user"]["more"] or kinds["group"]["more"]}
    pool = [c for c in items if (kind == "all" or c["thread"] == kind) and (not only_cust or c["thread"] == "user" or c["role"] == "cust")]
    labels = [{"id": x["id"], "name": x["name"], "color": x["color"], "emoji": x["emoji"], "total": x["count"],
               **cnt([c for c in pool if x["id"] in c["labels"]])} for x in lb["labels"]]
    pick = bool(sel) or untagged
    L = [c for c in pool if not hidden(c) and (not pick or any(i in sel for i in c["labels"]) or (untagged and not c["labels"]))
         and (not text or text in _fold(c["name"] + " " + c["phone"]))]
    L.sort(key=lambda c: c["last_at"] or "", reverse=True)
    if kind == "group":                                       # tab Nhóm: nhóm khách đang theo dõi trả lời lên trước
        L.sort(key=lambda c: c["role"] != "cust")
    out = L[:lim]
    with db.cursor() as con:                                  # chỉ các hội thoại trả về (mở được tin nhắn — kiểm quyền theo nick)
        for c in out:
            con.execute("""INSERT INTO zl_convs(conv_id,account_id,thread,ext_id,name,phone,last_at) VALUES(?,?,?,?,?,?,?)
                           ON CONFLICT(conv_id) DO UPDATE SET account_id=excluded.account_id, thread=excluded.thread,
                           ext_id=CASE WHEN excluded.ext_id<>'' THEN excluded.ext_id ELSE zl_convs.ext_id END,
                           name=CASE WHEN excluded.name<>'' THEN excluded.name ELSE zl_convs.name END""",
                        (c["id"], aid, c["thread"], c["ext"], c["name"], c["phone"], c["last_at"]))
    return {"convs": [{k: v for k, v in c.items() if k != "ext"} for c in out], "total": len(L), "kind": kind, "kinds": kinds,
            "cust_n": sum(1 for c in items if c["thread"] == "group" and c["role"] == "cust" and not hidden(c)), "only_cust": only_cust,
            "owner_by_name": c0["owner_by_name"], "other": sum(1 for c in pool if c["role"] == "other"),
            "labels": labels, "labels_ok": lb["ok"], "labels_at": lb["at"], "untagged": cnt([c for c in pool if not c["labels"]]),
            "active": {"show": [by_id[i]["name"] for i in sorted(sel, key=lambda i: by_id[i]["pos"])],
                       "hide": [by_id[i]["name"] for i in sorted(hid, key=lambda i: by_id[i]["pos"])], "untagged": untagged}}


@router.get("/labels")
def labels_get(request: Request, user=Depends(current_user)):
    """Thẻ phân loại Zalo của một nick trong phạm vi xem (Nội Bộ Cty, KHÁCH VIP…). refresh=1 (nút "Lấy thẻ mới"): máy Zalo hỏi lại Zalo —
    chỉ đọc, tối đa một lần / LABEL_REF_GAP giây / nick; thẻ mới áp ngay cho lượt khách (nhóm khách, nội bộ) và số to-do các ngày chưa chốt."""
    q = request.query_params
    aid = str(q.get("account") or "")
    if aid not in visible_accounts(user):
        raise HTTPException(404, "Không thấy nick này")
    refresh = q.get("refresh") == "1"
    try:
        r = labels_for(aid, refresh=refresh)
    except EngineError as e:
        raise HTTPException(502, str(e))
    if r["fetched"] and refresh:
        try:
            if refresh_local(wait=5) is not None:
                live.emit("zalo", who=user["username"])
        except Exception:
            log.exception("zalo refresh_local")
    return {"labels": [{k: x[k] for k in ("id", "name", "color", "emoji", "count")} for x in r["labels"]], "ok": r["ok"], "at": r["at"],
            "throttled": r["throttled"]}


def _jload(v):
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v) if isinstance(v, str) and v.strip()[:1] in "{[" else None
    except ValueError:
        return None


def pretty_msg(kind, content):
    """Tin không phải chữ thường (cuộc gọi, thông báo kết bạn, liên kết, nhắc hẹn…) máy Zalo trả về dạng JSON thô
    → câu tiếng Việt ngắn để người xem đọc được. Trả (loại, nội dung)."""
    kind = str(kind or "text")
    o = _jload(content)
    if not isinstance(o, dict):
        return kind, str(content or "")
    prm = _jload(o.get("params")) or {}
    act = str(o.get("action") or "")
    title = str(o.get("title") or "").strip()
    desc = str(o.get("description") or "").strip()
    if kind == "call" or act.startswith("recommened.call") or "callId" in prm or "callid" in {k.lower() for k in prm}:
        dur = prm.get("duration")
        try:
            dur = int(float(dur))
        except (TypeError, ValueError):
            dur = None
        way = "Gọi đi" if str(prm.get("isCaller", "1")) in ("1", "True", "true") else "Gọi đến"
        if dur == 0:
            txt = way + " · không nghe máy" if way == "Gọi đi" else "Cuộc gọi nhỡ"
        elif dur:
            txt = f"{way} · {dur // 60} phút {dur % 60} giây" if dur >= 60 else f"{way} · {dur} giây"
        else:
            txt = way
        if str(prm.get("calltype", "0")) not in ("0", ""):
            txt += " (video)"
        return "call", txt
    if act == "msginfo.actionlist" or "highLightsV2" in prm or "simpleInfos" in prm:
        msg = prm.get("msg") or {}
        tpl = str((msg.get("vi") if isinstance(msg, dict) else "") or "")
        names = [str(x.get("dpn") or "") for x in (prm.get("highLightsV2") or prm.get("simpleInfos") or []) if isinstance(x, dict)]
        if tpl and names:
            for i, n in enumerate(names, 1):
                tpl = tpl.replace(f"%{i}$s", n)
            return "system", tpl
        return "system", title or desc or "Thông báo của Zalo"
    if kind == "link":
        href = str(o.get("href") or "")
        return "link", " — ".join(x for x in (title or desc, href if href.startswith("https://") else "") if x) or "Liên kết"
    # ảnh / tệp / danh thiếp…: giữ loại, chỉ lấy chú thích (không hiện đường dẫn thô; tệp đính kèm có link riêng)
    cap = next((x for x in (title, desc) if x and not x.startswith(("http://", "https://"))), "")
    return kind, cap


@router.get("/convs/{cid}/messages")
def conv_messages(cid: str, request: Request, user=Depends(current_user)):
    """Tin nhắn của một hội thoại (nội dung lấy từ máy Zalo lúc xem, không lưu ở CRM)."""
    if not ID_RE.match(cid):
        raise HTTPException(404, "Không thấy hội thoại")
    c = db.one("SELECT * FROM zl_convs WHERE conv_id=?", (cid,))
    acc = visible_accounts(user)
    if not c or c["account_id"] not in acc:
        raise HTTPException(404, "Không thấy hội thoại")
    q = request.query_params
    try:
        lim = max(1, min(200, int(q.get("limit") or 60)))
    except ValueError:
        lim = 60
    before = q.get("before") or None
    try:
        L = _get(f"/conversations/{cid}/messages", {"before": before, "limit": lim})
    except EngineError as e:
        raise HTTPException(502, str(e))
    log.info("zalo: %s xem hội thoại %s (nick %s)", user["username"], cid, c["account_id"])
    out = []
    for m in L if isinstance(L, list) else []:
        kind, text = pretty_msg(m.get("contentType") or "text", m.get("content"))
        out.append({"id": str(m.get("id") or ""), "self": m.get("senderType") == "self", "sender": str(m.get("senderName") or "")[:200],
                    "type": str(kind)[:30], "content": str(text or "")[:8000],
                    "at": _s(from_utc(m.get("sentAt"))), "raw_at": m.get("sentAt"),
                    "files": [{"type": str(x.get("type") or "")[:20], "url": str(x.get("url") or "") if re.match(r"^https://", str(x.get("url") or "")) else "",
                               "name": str(x.get("name") or "")[:200]} for x in (m.get("attachments") or []) if isinstance(x, dict)][:10]})
    out.sort(key=lambda m: m["at"] or "")
    return {"conv": {"id": cid, "name": c["name"], "phone": c["phone"], "thread": c["thread"], "nick": acc[c["account_id"]]["name"]},
            "messages": out}


# ---- Nick Zalo, kết nối, cài đặt (quản trị / quản lý dữ liệu; khoá chỉ quản trị) ----
def _digits(s):
    d = re.sub(r"\D", "", str(s or ""))
    return "0" + d[2:] if d.startswith("84") and len(d) >= 11 else d


def _suggest(a, users, phones):
    """Gợi ý tài khoản CRM cho một nick (theo SĐT hồ sơ nhân sự, rồi theo tên) — chỉ gợi ý, quản lý bấm Ghép mới áp."""
    p = _digits(a.get("phone"))
    if len(p) >= 9 and phones.get(p):
        return phones[p], "SĐT"
    from .work import match_name
    u = match_name(a.get("name") or "", users, {}, "SALE")
    return (u, "tên") if u else (None, None)


@router.get("/setup")
def setup_get(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    from .work import people
    acc = _accounts()
    users = [p for p in people()]
    cand = db.rows("""SELECT username, COALESCE(NULLIF(display_name,''), username) name, role, TRIM(COALESCE(sale_name,'')) sale FROM crm_users
                      WHERE COALESCE(active,1)=1 AND role<>'admin' ORDER BY (role NOT IN ('sale','lead')), name""")
    phones = {}
    for r in db.rows("SELECT username, phone FROM hr_profiles WHERE COALESCE(username,'')<>'' AND COALESCE(phone,'')<>''"):
        phones.setdefault(_digits(r["phone"]), r["username"])
    out = []
    npick = {}                                                 # sửa tay ở Chọn nhóm: số nhóm thêm / bỏ
    for r in db.rows("SELECT account_id, COALESCE(mode,'include') mode, COUNT(*) n FROM zl_group_pick GROUP BY 1, 2"):
        npick.setdefault(r["account_id"], {"include": 0, "exclude": 0})[r["mode"] if r["mode"] in MODES else "include"] += r["n"]
    ntr, unk, T = {}, {}, _track()                             # nhóm khách đang tính trả lời cho nick: theo tên nhóm / theo thẻ / thêm tay
    for (n, g), why in T["why"].items():
        if why[0] in TRACKED:
            x = ntr.setdefault(n, {"name": 0, "label": 0, "include": 0})
            x[why[0]] += 1
        o, a = T["own"].get(g), acc.get(n) or {}
        if o and o["state"] == "unknown" and a.get("active") and not a.get("gone"):   # tên viết tắt chưa nhận ra: hiện ngay ở tab Nick Zalo
            u = unk.setdefault(o["key"], {"short": o["short"], "key": o["key"], "g": set(), "nicks": set()})
            u["g"].add(g)
            u["nicks"].add(n)
    unknown = sorted(({"short": u["short"], "key": u["key"], "n": len(u["g"]), "nicks": sorted(u["nicks"])} for u in unk.values()),
                     key=lambda u: (-u["n"], u["key"]))
    for a in sorted(acc.values(), key=lambda x: (x["name"] or "").lower()):
        sug, why = (None, None) if a["username"] else _suggest(a, users, phones)
        out.append({k: a[k] for k in ("account_id", "name", "phone", "zalo_uid", "status", "last_connected", "username", "active", "seen", "updated")}
                   | {"sale": a["sale"], "user_name": a["uname"], "suggest": sug, "suggest_why": why,
                      "picks": npick.get(a["account_id"], {"include": 0, "exclude": 0}),
                      "track": ntr.get(a["account_id"], {"name": 0, "label": 0, "include": 0})})
    health = None
    if configured():
        try:
            h = _get("/health", timeout=5) or {}
            health = {k: h.get(k) for k in ("ok", "version", "monitorOnly", "groupPostEnabled", "accounts")}
        except EngineError as e:
            health = {"ok": False, "error": str(e)[:300]}
    labels = None
    if request.query_params.get("labels") == "1":             # ⚙ Cài đặt: tên thẻ Zalo đang có trên các nick (chọn bộ thẻ)
        names, any_ok = known_labels() if health and health.get("ok") is not False else ([], False)
        labels = {"names": names, "ok": any_ok}
    return {"cfg": cfg(), "defaults": DEFAULT_CFG, "base_url": base_url(), "has_read": bool(read_key()),
            "has_send": bool(send_key()), "accounts": out, "users": cand, "engine": _engine_state(), "admin": is_admin(user),
            "closed_to": db.get_meta("zl_closed_to") or "", "health": health, "skip_types": SKIP_TYPES, "min_key": MIN_KEY, "labels": labels,
            "words": {"cust": CUST_WORD, "comm": COMM_WORD}, "unknown": unknown, "sales": _sale_names() if unknown else [], "owner_tag": OWNER_TAG}


@router.post("/setup")
async def setup_save(request: Request, user=Depends(current_user)):
    """Quản trị: địa chỉ máy Zalo, khoá đọc / khoá gửi (để trống = giữ, clear_* = xoá) và cách tính."""
    _need_admin(user)
    b = await request.json()
    if "base_url" in b:
        u = str(b.get("base_url") or "").strip().rstrip("/")
        if u and not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{2,5})?", u):
            raise HTTPException(400, "Địa chỉ máy Zalo dạng http://zl-engine:3000 (không có đường dẫn)")
        db.set_meta("zl_base_url", u or DEFAULT_BASE)
    for k, meta in (("read_key", "zl_read_key"), ("send_key", "zl_send_key")):
        v = str(b.get(k) or "").strip()
        if b.get("clear_" + k):
            db.set_meta(meta, "")
        elif v:
            if len(v) < MIN_KEY or len(v) > 300 or re.search(r"\s", v):
                raise HTTPException(400, f"Khoá phải từ {MIN_KEY} ký tự, không có dấu cách (đúng khoá LB_READ_KEY / LB_SEND_KEY của máy Zalo)")
            db.set_meta(meta, v)
    unknown = []
    if isinstance(b.get("cfg"), dict):
        keys = ("skip_labels", "cust_labels", "comm_labels")

        def sets(c):
            return [None if c[k] is None else [_lkey(x) for x in c[k]] for k in keys] + [c["owner_by_name"]]
        before = cfg()
        db.set_meta("zl_cfg", json.dumps(_clean_cfg({**before, **b["cfg"]}, strict=True), ensure_ascii=False))
        after = cfg()
        if sets(before) != sets(after):
            have = {_lkey(r["name"]) for r in db.rows("SELECT DISTINCT name FROM zl_labels")}
            unknown = [n for k in keys for n in (after[k] or []) if _lkey(n) not in have]   # chưa thấy trên nick nào: có thể gõ sai tên
            # (bật / tắt nhận nhóm của ai theo tên nhóm cũng tính lại ngay như đổi bộ thẻ)
            try:
                if refresh_local(wait=20) is not None:                    # áp ngay: lượt khách tháng này / tháng trước, số to-do ngày chưa chốt
                    live.emit("zalo", who=user["username"])
            except Exception:
                log.exception("zalo refresh_local")
    return {"ok": True, "cfg": cfg(), "unknown_labels": unknown}


@router.post("/accounts")
async def account_map(request: Request, user=Depends(current_user)):
    """Ghép một nick với tài khoản CRM (sale / trưởng nhóm). username trống = bỏ ghép; active=0 = không theo dõi nick này."""
    _need_mgr(user)
    b = await request.json()
    aid = str(b.get("account_id") or "")
    if not db.one("SELECT 1 FROM zl_accounts WHERE account_id=?", (aid,)):
        raise HTTPException(404, "Không thấy nick này")
    un = str(b.get("username") or "").strip()
    if un and not db.one("SELECT 1 FROM crm_users WHERE username=? AND COALESCE(active,1)=1", (un,)):
        raise HTTPException(400, "Tài khoản CRM không tồn tại / đã khoá")
    active = 0 if b.get("active") in (0, False, "0") else 1
    with db.cursor() as con:
        con.execute("UPDATE zl_accounts SET username=?, active=?, updated=?, updated_by=? WHERE account_id=?",
                    (un, active, work._iso(_now()), user["username"], aid))
    return {"ok": True}


# ---- Chọn nhóm của nick (quản lý, dùng chung cho mọi người xem) = NGOẠI LỆ của phần trả lời khách: nhóm khách tính trả lời cho sale của nick.
# Bình thường không phải làm gì: CRM tự nhận nhóm của ai theo tên nhóm (… – <tên viết tắt> LyByn), không theo quy ước thì theo thẻ nhóm khách.
# KPI / to-do (chào hàng, nhóm cộng đồng, kết bạn, gọi điện, tư liệu) không phụ thuộc màn hình này. ----
def _gname(v):
    """Tên nhóm Zalo đã làm gọn (bỏ ký tự điều khiển, tối đa GROUP_NAME_MAX ký tự)."""
    return _lname(v if isinstance(v, str) else "")[:GROUP_NAME_MAX].strip()


def _trackers(T, acc, but):
    """Nick khác (≠ but) đang tính trả lời từng nhóm (track_map T) → {id nhóm: {nick: lý do}} (include = quản lý sửa tay, name = theo tên nhóm,
    label = theo thẻ nhóm khách; nick không theo dõi / đã gỡ khỏi máy Zalo chỉ còn sửa tay)."""
    out = {}
    for (n, g), why in T["why"].items():
        if n == but or why[0] not in TRACKED:
            continue
        a = acc.get(n) or {"account_id": n}
        if why[0] != "include" and (not a.get("active") or a.get("gone")):
            continue
        out.setdefault(g, {})[n] = why[0]
    return out


def _sale_names():
    """Tên sale CRM để ghép tên viết tắt trong tên nhóm (tài khoản sale đang hoạt động + Xếp team; tên đã gộp về tên mới, tên đã bỏ không có)."""
    from . import reports
    mg, hid = reports.merged_sales(), set(reports.hidden_sales())
    S = {r["s"] for r in db.rows("SELECT TRIM(sale_name) s FROM crm_users WHERE COALESCE(sale_name,'')<>'' AND COALESCE(active,1)=1")}
    S |= {r["s"] for r in db.rows("SELECT TRIM(sale) s FROM teams WHERE COALESCE(sale,'')<>''")}
    return sorted({mg.get(x, x) for x in S if x} - hid, key=_fold)


@router.get("/group-pick")
def group_pick_get(request: Request, user=Depends(current_user)):
    """Mọi nhóm của một nick (GET /groups của máy Zalo — refresh=1: máy Zalo hỏi lại Zalo; máy Zalo lỗi: danh sách đã lưu zl_groups) kèm kết quả
    TỰ ĐỘNG của phần trả lời khách cho nick này (auto: name = nhóm của sale này theo tên nhóm, name_other = nhóm của sale khác, label = theo thẻ
    nhóm khách, comm = nhóm của sale này nhưng gắn thẻ nhóm cộng đồng, other_pick = quản lý đã sửa tay tính cho nick khác, skip = thẻ nội bộ,
    tulieu = nhóm tư liệu, none = không tính), sửa tay (mode include | exclude), thẻ Zalo của nhóm (mã thẻ), tên viết tắt đọc được (short, ostate sale | unknown |
    none, owner = sale), nick khác đang tính nhóm đó (others [{nick, sale, by}]). unknown = tên viết tắt chưa nhận ra (quản lý ghép một lần),
    aliases = các tên đã ghép tay, sales = tên sale CRM để ghép. Nhóm có sửa tay mà máy Zalo không còn trả về vẫn có trong danh sách (gone).
    Quyền như ghép nick (quản trị / quản lý dữ liệu)."""
    _need_mgr(user)
    q = request.query_params
    aid = str(q.get("account") or "")
    a = db.one("SELECT account_id, name FROM zl_accounts WHERE account_id=?", (aid,)) if ID_RE.match(aid) else None
    if not a:
        raise HTTPException(404, "Không thấy nick này")
    err, now = "", _now()
    try:
        L = _get("/groups", {"accountId": aid, "refresh": 1 if q.get("refresh") == "1" else None}, timeout=60)
    except EngineError as e:
        err, L = str(e)[:300], None
    if L is not None:
        with db.cursor() as con:
            _groups_store(con, aid, _groups_clean(L), now)
    G = _groups_rows(aid)
    c = cfg()
    rows, kw = _ctx()
    T = track_map(rows, c, **kw)
    mine = kw["picks"].get(aid, {})
    Ta = track_map(rows, c, **{**kw, "picks": {k: v for k, v in kw["picks"].items() if k != aid}}) if mine else T   # tự động (bỏ sửa tay của nick này)
    acc = _accounts()
    me = acc.get(aid) or {}
    tr = _trackers(T, acc, aid)
    R = Rules(c)
    labs = _labels_rows(aid)
    lth = [(x, _threads(x["threads"]), R.kinds(x["name"])) for x in labs]
    with_nick = {s for s in kw["nick_sale"].values() if s}      # sale có nick đang theo dõi (tên đã gộp — so với owner_book)
    saved = {r["group_id"]: r for r in db.rows("SELECT * FROM zl_group_pick WHERE account_id=?", (aid,))}
    out, seen = [], set()

    def item(g, gone):
        gid = g["id"]
        ls = [(x, ks) for x, th, ks in lth if gid in th or "g" + gid in th]
        au = Ta["why"].get((aid, gid)) or ("none", "")
        o = T["own"].get(gid) or (owner_of(g["name"], kw["book"]) if c["owner_by_name"] and not is_tulieu(g["name"]) else None)
        ax = ", ".join(sorted({who(acc.get(n) or {"account_id": n}) for n in au[1]}, key=_fold)) if au[0] == "other_pick" else au[1] or ""
        oth = [{"nick": (acc.get(n) or {}).get("name") or n, "sale": (acc.get(n) or {}).get("sale") or "", "by": by}
               for n, by in sorted(tr.get(gid, {}).items())]
        return {"id": gid, "name": g["name"], "members": g.get("members") or 0, "gone": gone, "labels": [x["id"] for x, _ in ls],
                "auto": au[0], "auto_x": ax if isinstance(ax, str) else "", "mode": mine.get(gid, ""),
                "short": (o or {}).get("short", ""), "ostate": (o or {}).get("state", ""), "owner": (o or {}).get("sale", ""),
                "owner_nick": bool(o and o["state"] == "sale" and o["sale"] in with_nick), "tulieu": is_tulieu(g["name"]),
                "others": sorted(oth, key=lambda x: (x["by"] != "include", _fold(x["sale"] or x["nick"])))}
    for g in G:
        if g["id"] not in seen:
            seen.add(g["id"])
            out.append(item(g, False))
    for gid, r in saved.items():
        if gid not in seen:
            out.append(item({"id": gid, "name": r["name"] or "", "members": 0}, True))
    out.sort(key=lambda x: (_fold(x["name"]) or "~", x["id"]))
    unk = {}
    for x in out:
        if x["ostate"] == "unknown":
            k = _skey(x["short"])
            u = unk.setdefault(k, {"short": x["short"], "key": k, "n": 0})
            u["n"] += 1
    al = [{"key": r["short"], "short": r["name"] or r["short"], "sale": r["sale"] or "", "by": r["by"] or "", "at": r["at"] or ""}
          for r in db.rows("SELECT * FROM zl_owner_alias ORDER BY short")]
    return {"account": {"id": a["account_id"], "name": a["name"], "sale": me.get("sale") or ""}, "groups": out,
            "labels": [{k: x[k] for k in ("id", "name", "color", "emoji")} for x in labs],
            "unknown": sorted(unk.values(), key=lambda u: (-u["n"], u["key"])), "aliases": al, "sales": _sale_names(),
            "owner_by_name": c["owner_by_name"], "tag": OWNER_TAG, "cust_rule": rule_txt(c["cust_labels"], CUST_WORD),
            "error": err, "max": MAX_PICK}


@router.post("/group-pick")
async def group_pick_save(request: Request, user=Depends(current_user)):
    """Lưu sửa tay (ngoại lệ) của một nick: groups [{id, name, mode}] — mode include = tính trả lời cho nick này (thiếu mode = include, như bản
    trước), exclude = không tính cho nick này; nhóm không có trong danh sách = theo tự động (tên nhóm / thẻ); trống = bỏ hết sửa tay. Nhóm mới
    tính: lượt lấy số kế tiếp đọc bù tin của nhóm từ đầu khoảng chưa chốt; nhóm thôi tính: lượt khách các ngày chưa chốt tính lại ngay (tháng đã
    chốt KPI giữ nguyên) — cho mọi nick (nick khác đang tính tự động nhóm vừa "tính" cho nick này thì thôi tính). Trả kèm shared = số nhóm cũng
    đang sửa tay tính cho nick khác (mỗi nick tính lượt riêng), moved / moved_from = số nhóm nick khác đang tính tự động nay chỉ tính cho nick
    này + tên sale đó. Quyền như ghép nick. Ghi + tính lại chạy ở luồng riêng (không chặn máy chủ của mọi người khác)."""
    _need_mgr(user)
    b = await request.json()
    return await asyncio.to_thread(_group_pick_save, b if isinstance(b, dict) else {}, user)


def _group_pick_save(b, user):
    aid = str(b.get("account_id") or "")
    if not ID_RE.match(aid) or not db.one("SELECT 1 FROM zl_accounts WHERE account_id=?", (aid,)):
        raise HTTPException(404, "Không thấy nick này")
    G = b.get("groups")
    if not isinstance(G, list):
        raise HTTPException(400, "Danh sách nhóm không hợp lệ")
    want = {}
    for g in G:
        gid = g.get("id") if isinstance(g, dict) else None
        if not isinstance(gid, (str, int)) or isinstance(gid, bool) or not GROUP_ID_RE.match(str(gid)):
            raise HTTPException(400, "Mã nhóm Zalo không hợp lệ")
        raw, mode = g.get("name"), g.get("mode", "include")
        if raw is not None and not isinstance(raw, str):
            raise HTTPException(400, "Tên nhóm Zalo không hợp lệ")
        if mode not in MODES:
            raise HTTPException(400, "Cách tính của nhóm không hợp lệ (tính / không tính)")
        want.setdefault(str(gid), (_gname(raw), mode))
        if len(want) > MAX_PICK:                                  # dừng ngay, không duyệt hết danh sách quá dài
            raise HTTPException(400, f"Mỗi nick sửa tay tối đa {MAX_PICK} nhóm")
    acc, mine = _accounts(), picks_of(aid)
    tr = _trackers(_track(), acc, aid)
    inc = [g for g, (_, m) in want.items() if m == "include"]
    shared = [g for g in inc if "include" in tr.get(g, {}).values()]                 # cũng sửa tay tính cho nick khác: mỗi nick tính lượt riêng
    mv = [g for g in inc if mine.get(g) != "include" and {"name", "label"} & set(tr.get(g, {}).values())]   # nick khác đang tính tự động → thôi
    moved_from = sorted({who(acc.get(n)) for g in mv for n, by in tr[g].items() if by in ("name", "label")}, key=_fold)
    t = work._iso(_now())
    with db.cursor() as con:
        old = {r["group_id"]: (r["name"] or "", r["mode"] if r["mode"] in MODES else "include") for r in con.execute(
            "SELECT group_id, name, mode FROM zl_group_pick WHERE account_id=?", (aid,)).fetchall()}
        gone = [g for g in old if g not in want]
        for i in range(0, len(gone), 500):
            con.execute(f"DELETE FROM zl_group_pick WHERE account_id=? AND group_id IN ({','.join('?' * len(gone[i:i + 500]))})",
                        (aid, *gone[i:i + 500]))
        for gid, (name, mode) in want.items():
            if gid not in old:
                con.execute("INSERT INTO zl_group_pick(account_id,group_id,name,picked_by,picked_at,mode) VALUES(?,?,?,?,?,?)",
                            (aid, gid, name, user["username"], t, mode))
            elif mode != old[gid][1]:
                con.execute("UPDATE zl_group_pick SET mode=?, name=COALESCE(NULLIF(?,''),name), picked_by=?, picked_at=? WHERE account_id=? AND group_id=?",
                            (mode, name, user["username"], t, aid, gid))
            elif name and name != old[gid][0]:
                con.execute("UPDATE zl_group_pick SET name=? WHERE account_id=? AND group_id=?", (name, aid, gid))
    added = [g for g in want if g not in old]
    changed = [g for g in want if g in old and want[g][1] != old[g][1]]
    applied = None
    if added or gone or changed:
        log.info("zalo: %s sửa nhóm tính trả lời nick %s: +%d −%d đổi %d (còn %d)", user["username"], aid, len(added), len(gone), len(changed), len(want))
        try:
            applied = refresh_local(wait=20)                      # áp ngay: lượt khách các ngày chưa chốt, đánh dấu "không tính" nhóm thôi tính
            if applied is not None:
                live.emit("zalo", who=user["username"])
        except Exception:
            log.exception("zalo refresh_local")
    return {"ok": True, "picked": len(want), "include": len(inc), "exclude": len(want) - len(inc), "added": len(added), "removed": len(gone),
            "changed": len(changed), "applied": applied is not None, "shared": len(shared), "moved": len(mv), "moved_from": moved_from}


@router.post("/owner-alias")
async def owner_alias_save(request: Request, user=Depends(current_user)):
    """Ghép một tên viết tắt trong tên nhóm («… – <tên> LyByn») với sale CRM: short, sale (tên sale CRM; '' = không phải tên sale — nhóm đó
    theo thẻ nhóm khách), delete = bỏ ghép. Lưu là dữ liệu (zl_owner_alias), dùng cho mọi nick; áp ngay cho lượt khách các ngày chưa chốt.
    Quyền như ghép nick."""
    _need_mgr(user)
    b = await request.json()
    return await asyncio.to_thread(_owner_alias_save, b if isinstance(b, dict) else {}, user)


def _owner_alias_save(b, user):
    raw = b.get("short")
    n = _lname(raw) if isinstance(raw, str) else ""
    if not n or len(n) > SHORT_MAX or any(unicodedata.category(ch) in ("Cc", "Cs") and not ch.isspace() for ch in raw):
        raise HTTPException(400, f"Tên viết tắt không hợp lệ (tối đa {SHORT_MAX} ký tự)")
    k = _skey(n)
    if b.get("delete"):
        with db.cursor() as con:
            con.execute("DELETE FROM zl_owner_alias WHERE short=?", (k,))
    else:
        sale = b.get("sale")
        if not isinstance(sale, str):
            raise HTTPException(400, "Chọn sale cho tên viết tắt")
        sale = sale.strip()
        if sale and sale not in _sale_names():
            raise HTTPException(400, "Không thấy sale này trong CRM (Xếp team / tài khoản sale)")
        with db.cursor() as con:
            con.execute("""INSERT INTO zl_owner_alias(short,name,sale,by,at) VALUES(?,?,?,?,?) ON CONFLICT(short) DO UPDATE SET
                           name=excluded.name, sale=excluded.sale, by=excluded.by, at=excluded.at""", (k, n, sale, user["username"], work._iso(_now())))
    log.info("zalo: %s ghép tên viết tắt nhóm «%s» → %s", user["username"], n, "(bỏ)" if b.get("delete") else b.get("sale") or "(không phải sale)")
    applied = None
    try:
        applied = refresh_local(wait=20)
        if applied is not None:
            live.emit("zalo", who=user["username"])
    except Exception:
        log.exception("zalo refresh_local")
    return {"ok": True, "applied": applied is not None}


def refresh_local(now=None, wait=60):
    """Tính lại lượt khách / số to-do từ dữ liệu đã lấy (không gọi máy Zalo) — sau khi đổi bộ thẻ ở ⚙ hoặc lấy thẻ mới: lượt khách các ngày chưa
    chốt, đánh dấu "không tính" tháng này + tháng trước (chưa chốt KPI), số Zalo cá nhân / Nhóm cộng đồng Zalo. Đang có lượt lấy số chạy quá
    wait giây thì thôi (lượt đó tự áp) → None; xong → số ô to-do đã ghi."""
    now = now or _now()
    if not _pull_lock.acquire(timeout=wait):
        return None
    try:
        df = window_from(now.date(), _closed_to())
        recompute(now, df)
        n = todo_fill(now, df)
    finally:
        _pull_lock.release()
    if n:
        live.emit("todo", who="zalo")
    return n


@router.post("/pull")
def pull_now(user=Depends(current_user)):
    """Lấy số ngay (chỉ đọc máy Zalo — bản thử cũng dùng được)."""
    _need_mgr(user)
    if not configured():
        raise HTTPException(400, "Chưa nhập khoá đọc của máy Zalo")
    try:
        return pull(by=user["username"])
    except EngineError as e:
        raise HTTPException(502, str(e))


@router.post("/qr")
async def qr_start(request: Request, user=Depends(current_user)):
    """Bắt đầu đăng nhập nick bằng QR: account_id = quét lại nick đang có (thay phiên đang chạy, force); name = tên nick mới.
    allow_change = quản lý xác nhận nick này đổi sang một tài khoản Zalo khác (máy Zalo báo different_account ở lần quét trước)."""
    _need_mgr(user)
    b = await request.json()
    aid, name = str(b.get("account_id") or "").strip(), str(b.get("name") or "").strip()[:80]
    if aid and not db.one("SELECT 1 FROM zl_accounts WHERE account_id=?", (aid,)):
        raise HTTPException(404, "Không thấy nick này")
    if not aid and not name:
        raise HTTPException(400, "Đặt tên cho nick mới (VD: Zalo sale – Team A – 01)")
    body = ({"accountId": aid, "force": True, **({"allowAccountChange": True} if b.get("allow_change") else {})} if aid else {"name": name})
    try:
        r = _post("/accounts/qr", body, timeout=60) or {}
    except EngineError as e:
        raise HTTPException(409 if config.TEST_MODE else 502, str(e))
    nid = str(r.get("accountId") or aid)
    if not ID_RE.match(nid):
        raise HTTPException(502, "Máy Zalo không trả mã nick")
    with db.cursor() as con:
        con.execute("""INSERT INTO zl_accounts(account_id,name,status,active,updated,updated_by,gone) VALUES(?,?,'qr_pending',1,?,?,'')
                       ON CONFLICT(account_id) DO UPDATE SET status='qr_pending', updated=excluded.updated, updated_by=excluded.updated_by""",
                    (nid, name, work._iso(_now()), user["username"]))
    log.info("zalo: %s mở phiên quét QR cho nick %s", user["username"], nid)
    return {"ok": True, "account_id": nid}


QR_TERMINAL = ("connected", "expired", "declined", "error", "none")


def _qr_text(st, err, scanned, other):
    """Trạng thái phiên quét QR của máy Zalo → câu tiếng Việt."""
    who = f" («{scanned}»)" if scanned else ""
    if st == "connected":
        return "Đã kết nối" + (f" bằng Zalo «{scanned}»" if scanned else "")
    if st == "scanned":
        return f"Đã quét bằng Zalo{who} – bấm Đăng nhập / Xác nhận trên điện thoại"
    if st == "qr_ready":
        return "Mở Zalo trên điện thoại của nick này → biểu tượng quét mã QR → quét mã bên trên"
    if st in ("starting", ""):
        return "Đang tạo mã QR…"
    if st == "expired":
        return "Mã QR đã hết hạn – đóng hộp và bấm Quét lại QR"
    if st == "declined":
        return "Điện thoại đã từ chối đăng nhập – đóng hộp và bấm Quét lại QR nếu muốn thử lại"
    if st == "none":
        return "Máy Zalo không còn phiên quét QR này (có thể vừa khởi động lại) – đóng hộp và bấm Quét lại QR"
    if err == "wrong_account":
        return (f"Zalo vừa quét{who} đang là nick «{other or 'khác'}» trên máy Zalo – nick này giữ nguyên (nick «{other or 'kia'}» được kết nối lại "
                f"bằng phiên vừa quét). Quét bằng điện thoại của đúng nick này.")
    if err == "different_account":
        return (f"Zalo vừa quét{who} không phải tài khoản Zalo đang gắn với nick này – nick giữ nguyên. Nếu nick này đã đổi sang số Zalo mới, "
                f"bấm «Đổi nick sang Zalo này» rồi quét lại.")
    if err == "timeout":
        return "Quá lâu không quét – đóng hộp và bấm Quét lại QR"
    return "Quét QR lỗi" + (f": {err}" if err else "") + " – đóng hộp và thử lại"


@router.get("/qr/{aid}")
def qr_poll(aid: str, user=Depends(current_user)):
    """Ảnh QR / trạng thái đăng nhập của nick (trình duyệt hỏi lại vài giây một lần khi hộp quét QR còn mở, dừng khi done). Chỉ ghi
    trạng thái nick khi đã kết nối (trạng thái phiên QR không phải trạng thái kết nối của nick)."""
    _need_mgr(user)
    if not ID_RE.match(aid) or not db.one("SELECT 1 FROM zl_accounts WHERE account_id=?", (aid,)):
        raise HTTPException(404, "Không thấy nick này")
    try:
        r = _get(f"/accounts/{aid}/qr", timeout=15) or {}
    except EngineError as e:
        raise HTTPException(502, str(e))
    img = str(r.get("qrImage") or "")
    st = str(r.get("status") or "")[:30]
    nid = str(r.get("accountId") or aid)
    nid = nid if ID_RE.match(nid) else aid
    scanned, err = str(r.get("scannedName") or "")[:120], str(r.get("error") or "")[:200]
    other = str(r.get("otherName") or r.get("otherAccountId") or "")[:120]
    merged = st == "connected" and nid != aid
    if st == "connected":
        t = work._iso(_now())
        with db.cursor() as con:
            if merged:                                       # nick mới (chỗ trống) quét bằng Zalo của nick có sẵn → máy Zalo gộp vào nick đó
                con.execute("""INSERT INTO zl_accounts(account_id,name,status,active,updated,gone) VALUES(?,'','connected',1,?,'')
                               ON CONFLICT(account_id) DO UPDATE SET status='connected', gone=''""", (nid, t))
                row = con.execute("SELECT username FROM zl_accounts WHERE account_id=?", (aid,)).fetchone()
                if row and not row["username"] and not con.execute("SELECT 1 FROM zl_msgs WHERE account_id=? LIMIT 1", (aid,)).fetchone():
                    con.execute("DELETE FROM zl_accounts WHERE account_id=?", (aid,))
                    con.execute("DELETE FROM zl_daily WHERE account_id=?", (aid,))
                else:
                    con.execute("UPDATE zl_accounts SET gone=?, status='removed' WHERE account_id=?", (t, aid))
            else:
                con.execute("UPDATE zl_accounts SET status='connected', gone='' WHERE account_id=?", (aid,))
    return {"status": st, "qr": img if st == "qr_ready" and img.startswith("data:image/") and len(img) < 400000 else None,
            "expires": _s(from_utc(r.get("expiresAt"))), "text": _qr_text(st, err, scanned, other), "done": st in QR_TERMINAL,
            "account_id": nid, "merged": merged, "scanned": scanned, "can_change": st == "error" and err == "different_account"}


# ---------------------------------------------------------------------------
# Đăng bài → nhóm Zalo
# ---------------------------------------------------------------------------
def _usable(u):
    """Nick người này được chọn để đăng nhóm (nick đang theo dõi, chưa gỡ khỏi máy Zalo): quản trị / quản lý dữ liệu — mọi nick; trưởng
    nhóm — nick của team (như phạm vi xem tin nhắn); người khác (sale, người duyệt fanpage) — nick ghép với chính mình."""
    from . import dangbai
    acc = {k: a for k, a in _accounts().items() if a["active"] and not a["gone"]}
    if dangbai.full(u):
        return acc
    if (u.get("scope") or "") == "team":
        vis = visible_accounts(u)
        return {k: a for k, a in acc.items() if k in vis}
    return {k: a for k, a in acc.items() if a["username"] == u["username"]}


def _post_images(images):
    """Ảnh của bài → (link https, ảnh gửi kèm [{dataBase64}], lỗi). Ảnh tải lên CRM (/api/files/…) không có link công khai cho máy Zalo
    tải về → gửi kèm nội dung tệp (như đăng fanpage). Ảnh không còn trên máy chủ thì báo lỗi, không lặng lẽ bỏ ảnh."""
    import base64
    from . import files
    urls, inline = [], []
    for i in [x for x in images or [] if isinstance(x, str)][:10]:
        if re.match(r"^https://\S+$", i):
            urls.append(i)
            continue
        m = re.fullmatch(r"/api/files/([A-Za-z0-9_-]{20,40}\.(?:jpg|png|webp))", i)
        if m:
            f = files.DIR / m.group(1)
            if not f.is_file():
                return urls, inline, "Ảnh tải lên của bài không còn trên máy chủ – sửa bài, chọn lại ảnh rồi gửi lại"
            inline.append({"dataBase64": base64.b64encode(f.read_bytes()).decode()})
    return urls, inline, ""


@post_router.get("")
def post_home(user=Depends(current_user)):
    c = cfg()
    return {"on": bool(c["post_on"]) and bool(send_key()), "configured": configured(), "test_mode": config.TEST_MODE,
            "cap": c["post_cap"], "max_groups": c["post_max_groups"], "gap": c["post_gap"],
            "nicks": [{"account_id": a["account_id"], "name": a["name"], "status": a["status"], "sale": a["sale"], "username": a["username"]}
                      for a in sorted(_usable(user).values(), key=lambda x: (x["name"] or "").lower())]}


@post_router.get("/groups")
def post_groups(request: Request, user=Depends(current_user)):
    aid = str(request.query_params.get("account") or "")
    if aid not in _usable(user):
        raise HTTPException(404, "Không thấy nick này")
    try:
        L = _get("/groups", {"accountId": aid, "refresh": 1 if request.query_params.get("refresh") else None}, timeout=60)
    except EngineError as e:
        raise HTTPException(502, str(e))
    return {"groups": sorted([{"id": str(g.get("groupId") or ""), "name": str(g.get("name") or "")[:200], "members": g.get("membersCount") or 0}
                              for g in (L if isinstance(L, list) else []) if ID_RE.match(str(g.get("groupId") or ""))],
                             key=lambda g: g["name"].lower())}


@post_router.put("/post/{pid}")
async def post_target(pid: int, request: Request, user=Depends(current_user)):
    """Đặt / bỏ nơi đăng "Nhóm Zalo" của một bài: account_id + groups [{id, name}] (trống = bỏ). Bài nhóm của sale: chỉ nick của chính sale
    đó (trừ quản trị / quản lý dữ liệu). Người không được duyệt bài sửa bài đã duyệt thì bài về lại Chờ duyệt (như sửa nội dung)."""
    from . import dangbai
    p = dangbai._get(pid, user)
    if not dangbai.can_edit(user, p):
        raise HTTPException(403, "Không sửa được bài này")
    b = await request.json()
    groups, seen = [], set()
    for g in b.get("groups") or []:
        gid = str((g or {}).get("id") or "")
        if ID_RE.match(gid) and gid not in seen:
            seen.add(gid)
            groups.append({"id": gid, "name": str(g.get("name") or "")[:200]})
    aid = str(b.get("account_id") or "")
    c = cfg()
    if groups:
        usable = _usable(user)
        if aid not in usable:
            raise HTTPException(403, "Bạn không dùng được nick này")
        if p["kind"] == "group" and not dangbai.full(user) and usable[aid]["username"] != p["target"]:
            raise HTTPException(403, "Bài nhóm của sale nào thì đăng bằng nick Zalo của chính sale đó")
        if len(groups) > c["post_max_groups"]:
            raise HTTPException(400, f"Mỗi lượt tối đa {c['post_max_groups']} nhóm (đổi ở Zalo sale › ⚙)")
    status = p["status"]
    if p["status"] == "approved" and not dangbai.can_approve(user, p):
        status = "draft"
    with db.cursor() as con:
        con.execute("""UPDATE fbp_posts SET zl_account=?, zl_groups=?, zl_state=?, zl_result='', zl_error='', zl_ref='', status=?, updated=?, updated_by=?
                       WHERE id=?""",
                    (aid if groups else "", json.dumps(groups, ensure_ascii=False) if groups else "", "wait" if groups else "", status,
                     work._iso(_now()), user["username"], pid))
    return {"ok": True, "status": status}


def _cap_left(con, aid, now, c):
    n = con.execute("SELECT COUNT(*) n FROM zl_posts WHERE account_id=? AND d=?", (aid, now.date().isoformat())).fetchone()["n"]
    last = con.execute("SELECT MAX(at) t FROM zl_posts WHERE account_id=?", (aid,)).fetchone()["t"]
    return c["post_cap"] - n, last


TRANSIENT = ("busy", "engine_busy", "too_soon", "duplicate_in_progress")      # máy Zalo bận / vừa đăng: thử lại sau, không tính lượt


def send_post(pid, now=None, by="tự động", manual=False):
    """Gửi bài pid vào các nhóm Zalo đã chọn. Trả (trạng thái, lỗi). Giữ chỗ bằng UPDATE … WHERE zl_state để không gửi trùng; khoá _post_lock
    chỉ giữ lúc kiểm tra / ghi kết quả (không giữ trong lúc chờ máy Zalo đăng — người khác bấm gửi bài khác không bị treo).
    Mỗi lượt gửi kèm externalRef (zl_ref): máy Zalo chưa trả lời kịp (có thể đã đăng) thì giữ mã, lần gửi lại máy Zalo trả kết quả cũ thay
    vì đăng trùng. Máy Zalo từ chối hẳn (nick mất kết nối, đủ lượt…) thì không tính vào lượt / nick / ngày."""
    now, c = now or _now(), cfg()
    with _post_lock:
        p = db.one("SELECT * FROM fbp_posts WHERE id=?", (pid,))
        if not p or not p["zl_account"] or p["zl_state"] not in ("wait", "failed", "part", "blocked"):
            return None, "Bài không có nhóm Zalo chờ gửi"
        if p["status"] not in POST_OK:
            return None, "Bài chưa được duyệt"
        groups = _j(p["zl_groups"], []) or []
        if p["zl_state"] == "part":                                  # gửi lại: chỉ các nhóm lỗi
            done = {r["id"] for r in _j(p["zl_result"], []) or [] if r.get("ok")}
            groups = [g for g in groups if g["id"] not in done]
        groups = groups[:min(c["post_max_groups"], ENGINE_MAX_GROUPS)]
        t = work._iso(now)

        def fail(state, msg):
            with db.cursor() as con:
                con.execute("UPDATE fbp_posts SET zl_state=?, zl_error=?, updated=? WHERE id=?", (state, msg[:500], t, pid))
            return state, msg
        if config.TEST_MODE:
            return fail("blocked", "Bản thử – không gửi bài vào nhóm Zalo")
        if not c["post_on"]:
            return fail("blocked", "Quản trị đang tắt đăng bài nhóm Zalo (Zalo sale › ⚙ Cài đặt)")
        if not groups:
            return fail("failed", "Chưa chọn nhóm Zalo")
        a = _accounts().get(p["zl_account"])
        if not a or a["gone"]:
            return fail("failed", "Nick Zalo của bài đã bị gỡ khỏi máy Zalo – chọn nick khác")
        with db.cursor() as con:
            left, last = _cap_left(con, p["zl_account"], now, c)
        if left <= 0:
            return fail("failed", f"Nick đã đăng đủ {c['post_cap']} lượt nhóm hôm nay (giới hạn ở Zalo sale › ⚙)")
        if not manual and last and _p(last) and (now - _p(last)).total_seconds() < c["post_gap"] * 60:
            return "wait", "Chờ đủ khoảng cách giữa hai lượt đăng của nick"
        urls, inline, ierr = _post_images(_j(p["images"], []))
        if ierr:
            return fail("failed", ierr)
        ref = p.get("zl_ref") or f"crm-{pid}-{uuid.uuid4().hex[:10]}"
        with db.cursor() as con:
            if not con.execute("UPDATE fbp_posts SET zl_state='sending', zl_ref=?, zl_try_at=? WHERE id=? AND zl_state=?",
                               (ref, t, pid, p["zl_state"])).rowcount:
                return None, "Bài đang được gửi"
    body = {"accountId": p["zl_account"], "groupIds": [g["id"] for g in groups], "text": p["text"] or "", "imageUrls": urls, "externalRef": ref}
    if inline:
        body["images"] = inline
    names = {g["id"]: g["name"] for g in groups}
    res, err, code, ecode = [], "", None, ""
    sent = keep_ref = False                  # sent: máy Zalo đã nhận lệnh (tính lượt); keep_ref: chưa rõ đã đăng → gửi lại dùng mã cũ
    try:
        code, j = _post("/groups/post", body, timeout=60 + 20 * len(groups), raw=True)
    except EngineError as e:
        j = {}
        sent = keep_ref = bool(getattr(e, "sent", False))
        err = ("Máy Zalo chưa trả lời kịp (có thể đã đăng) – xem nhóm Zalo; bấm Gửi Zalo ngay sẽ không đăng trùng nhóm đã nhận"
               if sent else str(e))
    if code is not None:
        ecode = str((j or {}).get("error") or "")
        if code == 200 or (code == 409 and ecode == "duplicate"):
            sent = True                       # 409 duplicate: lệnh lần trước (cùng mã) đã đăng xong — lấy kết quả đó, không đăng lại
            res = [{"id": str(x.get("groupId") or ""), "name": names.get(str(x.get("groupId") or ""), ""), "ok": bool(x.get("ok")),
                    "error": str(x.get("error") or "")[:300]} for x in (j or {}).get("results") or [] if isinstance(x, dict)]
        elif code in (409, 429) and ecode in TRANSIENT:
            keep_ref = ecode == "duplicate_in_progress"                  # máy Zalo đang đăng đúng bài này: lần sau hỏi lại bằng cùng mã
            back = "wait" if not manual else p["zl_state"]
            with _post_lock, db.cursor() as con:
                con.execute("UPDATE fbp_posts SET zl_state=?, zl_error=?, zl_ref=?, updated=? WHERE id=?",
                            (back, err_vi(ecode)[:500], ref if keep_ref else "", work._iso(_now()), pid))
            return "wait", err_vi(ecode)
        else:
            sent = keep_ref = code >= 500                                 # 5xx: không rõ máy Zalo đã đăng chưa
            extra = ", ".join(names.get(g) or g for g in (j or {}).get("groupIds") or []) if ecode == "unknown_groups" else None
            err = err_vi(ecode, extra) if ecode else f"Máy Zalo báo lỗi {code}"
    if p["zl_state"] == "part":
        keep = [x for x in _j(p["zl_result"], []) or [] if x.get("ok")]
        res = keep + res
    ok = sum(1 for x in res if x["ok"])
    total = len(_j(p["zl_groups"], []) or [])
    state = "done" if res and ok >= total else "part" if ok else "blocked" if ecode == "group_post_disabled" else "failed"
    if not err and state != "done":
        err = "; ".join(f"{x['name'] or x['id']}: {x['error'] or 'lỗi'}" for x in res if not x["ok"])[:500] or "Máy Zalo không trả kết quả"
    t2 = work._iso(_now())
    with _post_lock, db.cursor() as con:
        con.execute("UPDATE fbp_posts SET zl_state=?, zl_result=?, zl_error=?, zl_at=?, zl_ref=?, updated=? WHERE id=?",
                    (state, json.dumps(res, ensure_ascii=False), err, t2, ref if keep_ref and not res else "", t2, pid))
        dup = code == 409 and con.execute("SELECT 1 FROM zl_posts WHERE post_id=? AND d=?", (pid, now.date().isoformat())).fetchone()
        if sent and not dup:                                         # máy Zalo đã nhận lệnh (hoặc có thể đã đăng): tính vào lượt / nick / ngày
            con.execute("INSERT INTO zl_posts(post_id,account_id,d,at,groups,ok,result,by_user) VALUES(?,?,?,?,?,?,?,?)",
                        (pid, p["zl_account"], now.date().isoformat(), _s(now), len(groups), ok, json.dumps(res, ensure_ascii=False)[:20000], by))
    if state != "done":
        from . import dangbai
        live.emit("dangbai", text=f"Đăng bài vào nhóm Zalo {'chưa đủ' if state == 'part' else 'lỗi'}: {err}"[:300],
                  notify=sorted(dangbai.approvers_of(p["kind"], p["target"])))
    return state, err


def reset_sending(older_than=None):
    """Bài kẹt "đang gửi" (máy chủ khởi động lại / tắt giữa lúc gửi; chạy lúc khởi động và trong vòng gửi với bài quá SENDING_STALE phút)
    → "Gửi lỗi – không rõ đã xong chưa". Mã chống trùng (zl_ref) giữ nguyên: bấm Gửi Zalo ngay, máy Zalo trả kết quả cũ nếu đã đăng."""
    q, a = "UPDATE fbp_posts SET zl_state='failed', zl_error=? WHERE zl_state='sending'", [
        "Không rõ đã gửi xong chưa (máy chủ khởi động lại lúc đang gửi) – xem nhóm Zalo rồi bấm Gửi Zalo ngay; nhóm đã nhận không bị đăng trùng"]
    if older_than:
        q += " AND COALESCE(zl_try_at,'')<?"
        a.append(work._iso(older_than))
    with db.cursor() as con:
        return con.execute(q, a).rowcount


def post_due(now=None):
    """Vòng gửi nhóm Zalo (luồng riêng, mỗi phút): gửi bài đã duyệt tới giờ; quá LATE_HOURS thì báo lỗi, không đăng bù; bài kẹt "đang gửi"."""
    now = now or _now()
    if config.TEST_MODE:
        return 0
    reset_sending(now - timedelta(minutes=SENDING_STALE))
    with db.cursor() as con:
        con.execute(f"""UPDATE fbp_posts SET zl_state='failed', zl_error=? WHERE zl_state='wait' AND status IN ({POST_SQL}) AND at<?""",
                    (f"Quá giờ đăng hơn {LATE_HOURS} tiếng (máy chủ tắt?) – bấm Gửi Zalo ngay nếu vẫn muốn đăng", work._iso(now - timedelta(hours=LATE_HOURS))))
    n = 0
    for p in db.rows(f"SELECT id FROM fbp_posts WHERE zl_state='wait' AND status IN ({POST_SQL}) AND at<=? ORDER BY at, id",
                     (work._iso(now),)):
        st, _ = send_post(p["id"], now)
        n += st == "done"
    return n


@post_router.post("/post/{pid}/send")
def post_send_now(pid: int, user=Depends(current_user)):
    """Người duyệt gửi ngay bài đã duyệt vào nhóm Zalo (gửi lại các nhóm lỗi)."""
    from . import dangbai
    p = dangbai._get(pid, user)
    if not dangbai.can_approve(user, p):
        raise HTTPException(403, "Chỉ người duyệt bài gửi ngay được")
    if p["status"] not in POST_OK:
        raise HTTPException(400, "Duyệt bài trước rồi mới gửi vào nhóm Zalo")
    if p["zl_state"] == "done":
        raise HTTPException(400, "Bài đã gửi đủ các nhóm Zalo")
    if p["zl_state"] == "sending":
        raise HTTPException(409, "Bài đang được gửi")
    if p["zl_account"] and p["zl_state"] in ("", None):
        with db.cursor() as con:
            con.execute("UPDATE fbp_posts SET zl_state='wait' WHERE id=?", (pid,))
    st, err = send_post(pid, by=user["username"], manual=True)
    if st != "done":
        raise HTTPException(409 if st in ("blocked", "wait", None) else 502, err or "Chưa gửi được")
    return {"ok": True}
