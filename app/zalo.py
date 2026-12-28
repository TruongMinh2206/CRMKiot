"""Zalo sale: kiểm soát tin nhắn của sale trên nick Zalo công ty cấp, tự điền số to-do Zalo, đo tốc độ trả lời khách và đăng bài
vào NHÓM Zalo từ trang Đăng bài.

Máy Zalo (ZL-CRM, chạy ẩn trên cùng VPS, không có tên miền, không ai đăng nhập) giữ phiên Zalo của các nick. CRM KÉO số từ máy Zalo
(GET /api/public/lb/…, khoá đọc), không chờ máy Zalo đẩy sang. CRM chỉ lưu metadata (giờ nhắn, ai gửi, loại tin, tên khách) — KHÔNG lưu
nội dung tin; người được xem mở hội thoại thì CRM lấy nội dung từ máy Zalo lúc đó và trả thẳng cho trình duyệt.

* Vòng nền (không chạy ở bản thử): mỗi 5 phút trong khung giờ kéo số (mặc định 06:30–22:00) lấy danh sách nick, lịch kết nối, tin mới
  LƯU từ lần trước (capturedAfter = mốc lưu lần trước − 2 phút, giờ gửi tới 7 ngày trước — tin máy Zalo nạp bù sau khi nick kết nối lại
  vẫn được đọc và ngày của nó được tính lại; mốc lưu ở meta zl_cursor), bạn mới; gom hết vào bộ nhớ rồi mới ghi (không giữ khoá ghi SQLite
  khi gọi mạng). 06:30 chốt ngày hôm qua: lấy lại đủ tin của ngày đó, tính lần cuối số to-do. Nick bị gỡ khỏi máy Zalo: đánh dấu gone.
* Lượt khách: chat 1-1, tin đầu tiên của khách sau tin của nick (hoặc đầu hội thoại); trả lời = tin đầu tiên sau đó do sale gửi
  (senderType self, sentVia user — tin tự động không tính). Độ trễ tính bằng PHÚT LÀM VIỆC của sale: ca ở Bảng công (hoặc giờ cố định ở
  ⚙), trừ nghỉ trưa, bỏ ngày lễ / ngày nghỉ cả ngày, nghỉ nửa ngày thì chỉ nửa còn lại; khách nhắn ngoài giờ thì đồng hồ chạy từ lúc vào
  ca kế tiếp. ≤ 30 phút làm việc = đúng hạn, quá = chậm (cả khi chưa trả lời mà đã quá hạn). Nick mất kết nối trong lúc đang chờ thì
  "thiếu dữ liệu" (có thể sale đã trả lời trên điện thoại mà máy Zalo không nhận được), không bao giờ tính chậm. Quản lý / trưởng nhóm
  miễn được một lượt (ghi lý do).
* To-do: việc ⚡ (zsrc) tự điền số đã làm (greet = số khách 1-1 khác nhau sale tự nhắn; group = số lượt đăng nhóm, các tin cách nhau
  ≤ 30 phút là một lượt; friend = số bạn mới) — trạng thái "đã báo", người chấm / quy tắc 48 giờ như việc báo tay; ô người đã chấm hoặc
  đã sửa số tay thì không đụng tới. Nick mất kết nối quá lâu trong giờ làm mà số chưa đủ KPI thì không tự điền (sale báo tay).
* KPI "Trả lời KH" (kpi_score) từ tháng kpi_from (≥ 01/2027): % lượt khách được trả lời đúng hạn; tháng đã chốt giữ bản chụp.
* Đăng bài → nhóm Zalo: bài đã duyệt có thêm nơi đăng "Nhóm Zalo" (nick + các nhóm), tới giờ CRM gọi POST /groups/post bằng khoá gửi;
  bản thử chặn; giới hạn số lượt / nick / ngày, số nhóm / lượt, khoảng cách giữa hai lượt. Không bao giờ đăng lên trang cá nhân.
Khoá đọc / khoá gửi do quản trị dán (meta), không bao giờ trả ra giao diện."""
import json
import logging
import os
import re
import threading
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
MEMBERS_EVERY = 30             # phút: hỏi Zalo số thành viên mới nhất của nhóm ghép to-do (giữa hai lần chỉ đọc số máy Zalo đã lưu)
TODO_EMIT_EVERY = 30           # phút: báo "có số to-do mới" cho trình duyệt tối đa 30 phút / lần (lấy số tay / chốt ngày thì báo ngay)
SENDING_STALE = 20             # phút: bài kẹt "đang gửi" quá lâu (máy chủ khởi động lại giữa chừng) → báo lỗi, gửi lại không trùng
MIN_KEY = 24                   # khoá máy Zalo tối thiểu 24 ký tự (máy Zalo từ chối khoá ngắn hơn)
HORIZON = 21                   # tìm giờ làm việc kế tiếp trong 21 ngày (sale nghỉ dài)
LATE_HOURS = 3                 # bài Zalo quá giờ hẹn 3 tiếng (máy chủ tắt) thì không đăng bù
ENGINE_MAX_GROUPS = 50
CONV_DAYS = 90                 # danh sách hội thoại ở tab Tin nhắn: 90 ngày gần nhất
POST_OK = ("approved", "posting", "posted", "failed")     # bài đã duyệt (fanpage đăng lỗi vẫn gửi nhóm Zalo — hai nơi đăng độc lập)
POST_SQL = ",".join(f"'{x}'" for x in POST_OK)
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
KEY_SRC = {"zl_greet": "greet", "zl_group": "group", "add_zl": "friend",        # việc mặc định ⚡ → chỉ số tự đếm
           "call_cust": "call", "grp_si": "members", "grp_content": "members", "grp_photo": "photo", "post_page": "fanpage"}
ZSRC = {"greet": "Số khách khác nhau sale tự nhắn trong ngày (chat 1-1 trên nick công ty, tin do sale gửi — tin tự động, cuộc gọi không tính)",
        "group": "Số lượt đăng vào nhóm Zalo trong ngày (các tin sale gửi vào nhóm cách nhau không quá {group_gap} phút tính là một lượt)",
        "friend": "Số người mới thành bạn Zalo của nick trong ngày (đã chấp nhận kết bạn)",
        "call": "Số khách khác nhau sale gọi qua Zalo trong ngày (cuộc gọi đi từ nick công ty, kể cả khách không nghe máy) — là số tối "
                "thiểu: gọi thêm bằng điện thoại thì sale ghi số lớn hơn",
        "members": "Số thành viên tăng thêm trong ngày của các nhóm Zalo quản lý đã ghép cho việc này (Zalo sale › Nhóm to-do; CRM chụp số "
                   "thành viên mỗi lần lấy số, không tính âm)",
        "photo": "Số bài sale đăng vào nhóm Zalo quản lý đã ghép cho việc này trong ngày (các tin sale gửi cách nhau không quá {photo_gap} phút tính "
                 "là một bài)",
        "fanpage": "Số bài fanpage đã đăng qua trang Đăng bài trong ngày do chính sale tạo — là số tối thiểu: đăng thêm ngoài CRM thì sale "
                   "ghi số lớn hơn"}
ZMODE = {"call": "min", "fanpage": "min"}        # "min": số tự đếm là tối thiểu, sale ghi số lớn hơn được; còn lại: sale không sửa số
GROUP_SRC = ("members", "photo")                 # cần quản lý ghép nhóm Zalo cho từng sale × việc (zl_todo_groups)
ZMETA = {k: {"mode": ZMODE.get(k, "lock"), "from": "Đăng bài" if k == "fanpage" else "Zalo", "groups": k in GROUP_SRC} for k in ZSRC}
NODATA_FREE = ("members", "fanpage")             # số không phụ thuộc nick đang kết nối (số thành viên nhóm, bài fanpage): nick mất kết nối vẫn tự điền
AUTO_TAGS = ("zalo", "dangbai")                  # todo_checks.auto_src: số do CRM tự điền


def defs(c=None):
    """Định nghĩa từng chỉ số tự đếm (theo cài đặt hiện tại: khoảng cách giữa hai lượt đăng nhóm / hai bài)."""
    c = c or cfg()
    return {k: v.replace("{group_gap}", str(c["group_gap"])).replace("{photo_gap}", str(c["photo_gap"])) for k, v in ZSRC.items()}
STATES = {"ontime": "Đúng hạn", "slow": "Chậm", "wait": "Đang chờ", "nodata": "Thiếu dữ liệu"}
DEFAULT_CFG = {"threshold": 30, "lunch": "12:00-13:30", "hours_src": "timesheet", "hours": "08:00-17:30", "workdays": "123456",
               "skip_types": ["sticker", "call", "reminder"], "kpi_from": "2027-01", "todo_from": "2027-01-01", "offline_max": 30,
               "group_gap": 30, "photo_gap": 5, "pull_hours": "06:30-22:00",
               "post_on": 1, "post_cap": 3, "post_max_groups": 20, "post_gap": 60}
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


# ---------------------------------------------------------------------------
# Cài đặt
# ---------------------------------------------------------------------------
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
    out["group_gap"] = num("group_gap", 5, 240)
    out["photo_gap"] = num("photo_gap", 1, 120)
    out["post_cap"] = num("post_cap", 0, 20)
    out["post_max_groups"] = num("post_max_groups", 1, ENGINE_MAX_GROUPS)
    out["post_gap"] = num("post_gap", 0, 600)
    out["post_on"] = 1 if c.get("post_on", out["post_on"]) not in (0, "0", False, "", None) else 0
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
def build_turns(msgs, skip_types, cur=None):
    """msgs của một hội thoại 1-1 (đã sắp theo giờ) → [{in_id, in_at, out_at}]. Lượt mở ở tin đầu tiên của khách (loại tin cần trả lời,
    chưa thu hồi) khi chưa có lượt đang mở; đóng ở tin đầu tiên sau đó do sale gửi (self + user, chưa thu hồi). cur = lượt cũ chưa trả lời của hội
    thoại này (khách nhắn trước khoảng đang tính): tin khách tiếp theo là cùng lượt đó, không mở lượt mới."""
    out = []
    cur = {"in_id": cur["in_id"], "in_at": cur["in_at"], "out_at": None} if cur else None
    for m in msgs:
        if m["sender"] == "contact":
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


def rounds(times, gap_min):
    """Số lượt đăng nhóm: các tin cách tin trước không quá gap_min phút là cùng một lượt."""
    n, last = 0, None
    for t in sorted(times):
        if last is None or (t - last).total_seconds() > gap_min * 60:
            n += 1
        last = t
    return n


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
    mốc này đã chốt (tính lại chỉ vì có tin lưu muộn) — giữ sale lúc đó (nick chuyển người khác không đổi số cũ)."""
    keep = (keep_before or days_from).isoformat()
    c = cfg()
    thr, today = c["threshold"], now.date()
    acc = _accounts()
    own = {a["zalo_uid"] for a in acc.values() if a.get("zalo_uid")}
    start = datetime.combine(days_from - timedelta(days=2), time())
    w = db.one("SELECT MIN(in_at) t FROM zl_turns WHERE state='wait' AND in_at>=?", (_s(now - timedelta(days=KEEP_DAYS - 1)),))
    if w and w["t"] and _p(w["t"]) < start:
        start = _p(w["t"])
    msgs = db.rows("SELECT * FROM zl_msgs WHERE at>=? ORDER BY conv_id, at, id", (_s(start),))
    open_old = {}                                                 # lượt chưa trả lời bắt đầu trước khoảng đang tính (khách chờ lâu)
    for r in db.rows("SELECT conv_id, in_id, in_at FROM zl_turns WHERE out_at IS NULL AND in_at<? AND in_at>=? ORDER BY in_at",
                     (_s(start), _s(now - timedelta(days=KEEP_DAYS)))):
        open_old.setdefault(r["conv_id"], r)
    convs = {r["conv_id"]: r for r in db.rows("SELECT conv_id, ext_id, thread FROM zl_convs")}
    status = {}
    for r in db.rows("SELECT * FROM zl_status"):
        status.setdefault(r["account_id"], []).append(r)
    off = {a: offline_spans(status.get(a, []), now, (acc.get(a) or {}).get("status")) for a in set(acc) | set(status)}
    H = Hours(c, start.date() - timedelta(days=1), today + timedelta(days=HORIZON + 1), [a["username"] for a in acc.values()])
    skip = set(c["skip_types"])
    turns, touched, by_conv = [], set(), {}
    for m in msgs:
        by_conv.setdefault(m["conv_id"], []).append(m)
    for cid, L in by_conv.items():
        if L[0]["thread"] != "user":
            continue
        ext = (convs.get(cid) or {}).get("ext_id") or L[0].get("ext_id") or ""
        if ext and ext in own:
            continue                                              # hội thoại giữa các nick công ty: không phải khách
        aid = L[0]["account_id"]
        a = acc.get(aid) or {}
        user = a.get("username") if a.get("active") else ""
        touched.add(cid)
        for t in build_turns(L, skip, open_old.get(cid)):
            t.update(account_id=aid, conv_id=cid, **judge(t, user, H, thr, off.get(aid, []), now))
            t["sale"] = _sale_on(a, t["d"])
            turns.append(t)
    # số từng ngày theo nick
    d0 = datetime.combine(days_from, time())
    daily = {}
    for a in acc:
        for i in range((today - days_from).days + 1):
            daily[((days_from + timedelta(days=i)).isoformat(), a)] = {"greet": set(), "grp": [], "friends": 0, "in": 0, "out": 0, "calls": set()}
    mapped = {(r["account_id"], r["group_id"]) for r in db.rows("SELECT DISTINCT account_id, group_id FROM zl_todo_groups")}
    gposts = {}                                                   # (ngày, nick, nhóm đã ghép cho to-do) → giờ các tin sale gửi vào nhóm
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
                x["grp"].append(t)
                if (m["account_id"], ext) in mapped:
                    gposts.setdefault((k[0], m["account_id"], ext), []).append(t)
        elif not (ext and ext in own):
            if m["sender"] == "self":
                x["out"] += 1
                if (m.get("ctype") or "") == "call":
                    x["calls"].add(m["conv_id"])                  # cuộc gọi đi (kể cả khách không nghe máy)
                elif (m.get("via") or "user") == "user":
                    x["greet"].add(m["conv_id"])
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
            if o and (o["sale"], o["d"], o["in_at"], o["due_at"], o["out_at"], o["wmin"], o["state"]) == \
                    (t["sale"], t["d"], t["in_at"], t["due_at"], t["out_at"], t["wmin"], t["state"]):
                continue
            con.execute("""INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,due_at,out_at,wmin,state,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(account_id,conv_id,in_id) DO UPDATE SET sale=excluded.sale, d=excluded.d, in_at=excluded.in_at,
                           due_at=excluded.due_at, out_at=excluded.out_at, wmin=excluded.wmin, state=excluded.state, updated=excluded.updated""",
                        (*k, t["sale"], t["d"], t["in_at"], t["due_at"], t["out_at"], t["wmin"], t["state"], at))
        stale = [o["id"] for k, o in old.items() if k not in keys and o["conv_id"] in touched and not o["exempt"]]
        for i in range(0, len(stale), 500):
            con.execute(f"DELETE FROM zl_turns WHERE id IN ({','.join('?' * len(stale[i:i + 500]))})", tuple(stale[i:i + 500]))
        for (d, aid), x in daily.items():
            a = acc.get(aid) or {}
            spans = H.day(a.get("username") if a.get("active") else "", date.fromisoformat(d))
            offm = _offline_minutes(spans, off.get(aid, []), now)
            wmin = sum((e - s).total_seconds() for s, e in spans) / 60          # phút làm việc của ngày (0 = ngày nghỉ / lễ / CN)
            con.execute("""INSERT INTO zl_daily(d,account_id,sale,greet,rounds,friends,calls,msg_in,msg_out,offline_min,work_min,final,at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(d,account_id) DO UPDATE SET sale=CASE WHEN zl_daily.d<? THEN zl_daily.sale ELSE excluded.sale END,
                           greet=excluded.greet, rounds=excluded.rounds,
                           friends=excluded.friends, calls=excluded.calls, msg_in=excluded.msg_in, msg_out=excluded.msg_out,
                           offline_min=excluded.offline_min, work_min=excluded.work_min, final=MAX(final, excluded.final), at=excluded.at""",
                        (d, aid, _sale_on(a, d), len(x["greet"]), rounds(x["grp"], c["group_gap"]), x["friends"], len(x["calls"]), x["in"],
                         x["out"], int(round(offm)), int(round(wmin)), 1 if d in final_days else 0, at, keep))
        con.execute("UPDATE zl_group_days SET posts=0 WHERE d>=?", (days_from.isoformat(),))
        for (d, aid, gid), ts in gposts.items():                 # bài sale đăng vào nhóm đã ghép cho to-do (Nhóm tư liệu ảnh…)
            con.execute("""INSERT INTO zl_group_days(d,account_id,group_id,posts,at) VALUES(?,?,?,?,?)
                           ON CONFLICT(d,account_id,group_id) DO UPDATE SET posts=excluded.posts, at=excluded.at""",
                        (d, aid, gid, rounds(ts, c["photo_gap"]), at))
        _daily_counts(con, days_from.isoformat())
    return {"turns": len(turns), "days": len({d for d, _ in daily})}


def _daily_counts(con, d_from, account_id=None):
    """Đếm lại lượt khách theo trạng thái vào zl_daily (từ zl_turns: lượt được miễn đếm riêng, không vào các trạng thái)."""
    q, a = "", [d_from]
    if account_id:
        q, a = " AND account_id=?", [d_from, account_id]
    con.execute(f"UPDATE zl_daily SET turns=0, ontime=0, slow=0, wait=0, nodata=0, exempt=0 WHERE d>=?{q}", a)
    for r in con.execute(f"""SELECT d, account_id, COUNT(*) n, SUM(exempt=1) ex, SUM(exempt=0 AND state='ontime') ok, SUM(exempt=0 AND state='slow') sl,
                             SUM(exempt=0 AND state='wait') wt, SUM(exempt=0 AND state='nodata') nd FROM zl_turns WHERE d>=?{q} GROUP BY 1, 2""", a).fetchall():
        con.execute("UPDATE zl_daily SET turns=?, ontime=?, slow=?, wait=?, nodata=?, exempt=? WHERE d=? AND account_id=?",
                    (r["n"], r["ok"] or 0, r["sl"] or 0, r["wt"] or 0, r["nd"] or 0, r["ex"] or 0, r["d"], r["account_id"]))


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


def _pull(now, close_days, by):
    today = now.date()
    days_from = window_from(today, _closed_to())
    if close_days:
        days_from = min(days_from, close_days[0])
    d0 = datetime.combine(days_from, time())
    accounts = _get("/accounts") or []
    status = _get("/status-log", {"from": to_utc(d0 - timedelta(days=1)), "to": to_utc(now)}) or []
    friends = _get("/friends", {"from": to_utc(d0), "to": to_utc(now)}) or []
    members = _member_counts(now, force=bool(close_days))
    # Tin mới LƯU kể từ lần trước (capturedAfter): gồm cả tin máy Zalo lưu muộn có giờ gửi cũ (nạp bù sau khi nick kết nối lại, quét lại
    # nhóm) — đọc theo giờ gửi thì tin đó nằm sau con trỏ, bị bỏ sót tới lúc chốt ngày. Mốc lưu = lúc bắt đầu lượt đọc (đồng hồ VPS chung),
    # lần sau đọc lùi CAP_OVERLAP giây; trùng thì ON CONFLICT bỏ. Lượt đọc chưa hết (quá MAX_PAGES): lần sau đọc tiếp từ con trỏ, cùng tham số.
    cur = _j(db.get_meta("zl_cursor"), {}) or {}
    cap = from_utc(cur.get("cap"))
    after = None
    if cur.get("seq") and cur.get("after") and cur.get("from"):
        started, after = from_utc(cur["seq"]) or now, cur["after"]
        base = {"from": cur["from"], "capturedAfter": cur.get("ca")}
    else:
        started = now
        if cap:
            frm = max(cap - timedelta(days=LATE_DAYS), now - timedelta(days=30))
            base = {"from": to_utc(frm), "capturedAfter": to_utc(cap - timedelta(seconds=CAP_OVERLAP))}
        else:
            base = {"from": to_utc(d0)}                         # lần đầu: cả khoảng chưa chốt
    base.update({"to": to_utc(now + timedelta(minutes=1)), "limit": PAGE, "withContent": 0, "groupSelfOnly": 1})
    items, after, more = _fetch(base, after)
    for d in close_days:                                          # chốt ngày: đọc lại đủ tin của ngày đó
        a = datetime.combine(d, time())
        x, _, _ = _fetch({"from": to_utc(a), "to": to_utc(a + timedelta(days=1)), "limit": PAGE, "withContent": 0, "groupSelfOnly": 1})
        items += x
    new_cur = ({"cap": cur.get("cap"), "seq": to_utc(started), "after": after, "from": base["from"], "ca": base.get("capturedAfter")}
               if more else {"cap": to_utc(started)})
    rows = [x for x in (_msg_row(m) for m in items if isinstance(m, dict)) if x]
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
            if r["thread"] == "group" and r["sender"] != "self":
                continue                                          # tin người khác trong nhóm: không cần (chỉ đếm lượt sale đăng nhóm)
            con.execute("""INSERT INTO zl_msgs(id,account_id,conv_id,thread,ext_id,contact_id,sender,via,ctype,at,deleted,backfill) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET at=excluded.at, deleted=excluded.deleted, via=excluded.via, ctype=excluded.ctype""",
                        (r["id"], r["account_id"], r["conv_id"], r["thread"], r["ext_id"], r["contact_id"], r["sender"], r["via"], r["ctype"],
                         r["at"], r["deleted"], r["backfill"]))
        for aid, gid, n in members:                              # số thành viên nhóm đã ghép cho to-do: lần chụp đầu / cuối trong ngày
            con.execute("""INSERT INTO zl_group_days(d,account_id,group_id,m_first,m_last,at) VALUES(?,?,?,?,?,?)
                           ON CONFLICT(d,account_id,group_id) DO UPDATE SET m_first=COALESCE(zl_group_days.m_first, excluded.m_first),
                           m_last=excluded.m_last, at=excluded.at""", (today.isoformat(), aid, gid, n, n, t))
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


def _member_counts(now, force=False):
    """Số thành viên hiện tại của các nhóm Zalo đã ghép cho to-do (GET /groups của từng nick, chỉ đọc) → [(nick, nhóm, số)]. Mỗi
    MEMBERS_EVERY phút (và lúc chốt ngày) hỏi Zalo số mới nhất (refresh=1, chỉ các nhóm đã ghép — số trong máy Zalo chỉ đổi khi nhóm có tin
    mới nên nhóm im lặng bị cũ); giữa hai lần chỉ đọc số máy Zalo đã lưu. Một nick lỗi thì bỏ qua nick đó, không hỏng cả lượt lấy số."""
    want = {}
    for r in db.rows("SELECT DISTINCT account_id, group_id FROM zl_todo_groups"):
        want.setdefault(r["account_id"], set()).add(r["group_id"])
    if not want:
        return []
    last = _p(db.get_meta("zl_members_at"))
    refresh = force or not last or last > now or (now - last).total_seconds() >= MEMBERS_EVERY * 60
    out = []
    for aid, gids in sorted(want.items()):
        ids = sorted(gids)
        for i in range(0, len(ids), 50):
            try:
                L = _get("/groups", {"accountId": aid, "groupIds": ",".join(ids[i:i + 50]), "refresh": 1 if refresh else None}, timeout=60)
            except EngineError as e:
                log.warning("zalo: không lấy được số thành viên nhóm của nick %s: %s", aid, e)
                break
            for g in L if isinstance(L, list) else []:
                gid, n = str(g.get("groupId") or ""), g.get("membersCount")
                if gid in gids and isinstance(n, (int, float)) and not isinstance(n, bool) and n >= 0:
                    out.append((aid, gid, int(n)))
    if refresh:
        db.set_meta("zl_members_at", _s(now))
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
    """{(sale, ngày): {greet, group, friend, call, offline_min, at, accounts}} cộng các nick của sale."""
    q, a = "SELECT * FROM zl_daily WHERE d BETWEEN ? AND ? AND sale<>''", [d1, d2]
    if sales is not None:
        if not sales:
            return {}
        q += f" AND sale IN ({','.join('?' * len(sales))})"
        a += list(sales)
    out = {}
    for r in db.rows(q, a):
        x = out.setdefault((r["sale"], r["d"]), {"greet": 0, "group": 0, "friend": 0, "call": 0, "offline_min": 0, "at": "", "accounts": 0,
                                                 "final": 1})
        x["greet"] += r["greet"] or 0
        x["group"] += r["rounds"] or 0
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


def todo_groups(sales=None):
    """Nhóm Zalo đã ghép cho việc to-do: {(sale, việc): [{account_id, group_id, name}]}."""
    q, a = "SELECT * FROM zl_todo_groups", ()
    if sales is not None:
        if not sales:
            return {}
        q, a = q + f" WHERE sale IN ({','.join('?' * len(sales))})", tuple(sales)
    out = {}
    for r in db.rows(q + " ORDER BY sale, item, name", a):
        out.setdefault((r["sale"], r["item"]), []).append({"account_id": r["account_id"], "group_id": r["group_id"], "name": r["name"]})
    return out


def _group_vals(d1, d2, sales, its):
    """Việc theo nhóm đã ghép → {(sale, ngày): {việc: số}}. members = thành viên tăng trong ngày (lần chụp cuối − lần chụp cuối của ngày
    trước trong 3 ngày, không có thì − lần chụp đầu trong ngày; không âm; ngày chưa chụp được số thành viên = chưa có số);
    photo = số bài sale đăng (lượt cách nhau ≤ photo_gap phút)."""
    want = {k: src for k, src in its if src in GROUP_SRC}
    acc = _accounts()
    # chỉ nhóm của nick đang ghép với đúng sale đó (nick chuyển sang người khác thì nhóm cũ không tính cho ai)
    maps = {key: [g for g in L if (acc.get(g["account_id"]) or {}).get("sale") == key[0]] for key, L in todo_groups(sales).items() if key[1] in want}
    maps = {k: L for k, L in maps.items() if L}
    if not maps:
        return {}
    pairs = sorted({(g["account_id"], g["group_id"]) for L in maps.values() for g in L})
    lo = (date.fromisoformat(d1) - timedelta(days=3)).isoformat()
    gd = {}
    for i in range(0, len(pairs), 200):
        part = pairs[i:i + 200]
        cond = " OR ".join("(account_id=? AND group_id=?)" for _ in part)
        for r in db.rows(f"SELECT * FROM zl_group_days WHERE d BETWEEN ? AND ? AND ({cond})", (lo, d2, *[x for p in part for x in p])):
            gd[(r["d"], r["account_id"], r["group_id"])] = r
    out = {}
    for d in _days(d1, d2):
        prev = [(date.fromisoformat(d) - timedelta(days=i)).isoformat() for i in (1, 2, 3)]
        for (sale, k), L in maps.items():
            tot = None
            for g in L:
                r = gd.get((d, g["account_id"], g["group_id"]))
                if want[k] == "photo":
                    v = (r or {}).get("posts") or 0
                elif not r or r["m_last"] is None:
                    continue
                else:
                    base = next((gd[(p, g["account_id"], g["group_id"])]["m_last"] for p in prev
                                 if (gd.get((p, g["account_id"], g["group_id"])) or {}).get("m_last") is not None), None)
                    v = max(0, r["m_last"] - (r["m_first"] if base is None else base))
                tot = (tot or 0) + v
            if tot is not None:
                out.setdefault((sale, d), {})[k] = tot
    return out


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
    nick đã ghép (ngày đó có số Zalo); việc theo nhóm chỉ khi quản lý đã ghép nhóm; bài fanpage cho mọi sale (sales cho trước: kể cả 0)."""
    from . import todo
    c = cfg()
    its = its if its is not None else [(it["k"], zsrc(it)) for it in todo.items() if zsrc(it)]
    if not its:
        return {}
    has_fp = any(src == "fanpage" for _, src in its)
    zl = _day_vals(d1, d2, sales)
    gv = _group_vals(d1, d2, sales, its)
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
            elif not z:
                continue
            elif src in GROUP_SRC:
                v = (gv.get(key) or {}).get(k)
                if v is not None:
                    x["vals"][k] = v
            else:
                x["vals"][k] = z[src]
        if x["vals"]:
            out[key] = x
    return out


def _clear(con, r):
    """Bỏ số tự điền của một ô (ô chỉ có số tự điền thì về "chưa báo"; có ghi chú / ảnh thì giữ trạng thái)."""
    con.execute("""UPDATE todo_checks SET value=NULL, auto_src='',
                   status=CASE WHEN COALESCE(note,'')<>'' OR COALESCE(proof,'[]')<>'[]' THEN status ELSE '' END WHERE id=?""", (r["id"],))


def todo_fill(now, days_from, final_days=()):
    """Ghi số việc ⚡ của các ngày chưa chốt (từ todo_from, thứ 2 – thứ 7, không phải ngày lễ / ngày nghỉ của sale, tháng chưa chốt KPI).
    Ô đã có người chấm (pass / fail) thì giữ nguyên. Việc "khoá" (chào hàng, nhóm, kết bạn, nhóm đã ghép): số do người nhập thì giữ nguyên;
    nick mất kết nối quá lâu mà chưa đủ KPI thì không tự điền. Việc "tối thiểu" (cuộc gọi Zalo, bài fanpage): chỉ nâng số lên bằng số tự
    đếm, số người nhập lớn hơn thì giữ. Trả số ô đã ghi."""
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
                r = con.execute("SELECT * FROM todo_checks WHERE d=? AND sale=? AND item=?", (d, sale, k)).fetchone()
                if r and r["status"] in ("pass", "fail"):
                    continue                                       # đã chấm: không đụng
                mine = bool(r) and (r["auto_src"] or "") in AUTO_TAGS
                if ZMODE.get(src) == "min":                        # số tối thiểu: người nhập số lớn hơn thì giữ
                    if mine and r["value"] == val:
                        continue
                    if not mine and (val <= 0 or (r and r["value"] is not None and r["value"] >= val)):
                        continue
                    if mine and val <= 0:
                        _clear(con, r)
                        n += 1
                        continue
                elif r and r["value"] is not None and not mine:
                    continue                                       # số do người nhập
                elif v["nodata"] and src not in NODATA_FREE and kpi not in (None, "") and val < float(kpi):
                    if mine:                                       # nick mất kết nối: bỏ số tự điền, để sale báo tay
                        _clear(con, r)
                        n += 1
                    continue
                elif not final and val <= 0 and not r:
                    continue                                       # sáng sớm chưa làm gì: chưa tạo ô
                elif mine and r["value"] == val and r["status"] == "sent":
                    continue
                if r:
                    con.execute("UPDATE todo_checks SET value=?, status='sent', auto_src=?, updated=?, updated_by=? WHERE id=?",
                                (val, tag, t, tag, r["id"]))
                else:
                    con.execute("""INSERT INTO todo_checks(d,sale,item,status,value,note,proof,updated,updated_by,auto_src)
                                   VALUES(?,?,?,'sent',?,'','[]',?,?,?)""", (d, sale, k, val, t, tag, tag))
                n += 1
    return n


def todo_info(d, sales):
    """Phần tự đếm của To-do list ngày d: {sale: {at, nodata, offline_min, zalo, vals: {việc: số}}}."""
    c = cfg()
    if not sales or d < c["todo_from"]:
        return {}
    return {s: x for (s, _), x in auto_vals(d, d, list(sales)).items()}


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
                    + (" (gọi thêm bằng điện thoại thì ghi tổng số, lớn hơn)" if src == "call" else " (đăng thêm ngoài CRM thì ghi tổng số, lớn hơn)"))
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
    bỏ lượt được miễn, đang chờ (chưa tới hạn) và thiếu dữ liệu."""
    if not sales or not ds:
        return {}
    q, qs = ",".join("?" * len(ds)), ",".join("?" * len(sales))
    out = {(r["sale"], r["d"]): [0, 0] for r in db.rows(
        f"SELECT DISTINCT sale, d FROM zl_daily WHERE d IN ({q}) AND sale IN ({qs})", (*ds, *sales))}
    for r in db.rows(f"""SELECT sale, d, SUM(state='ontime') ok, COUNT(*) n FROM zl_turns WHERE exempt=0 AND state IN ('ontime','slow')
                         AND d IN ({q}) AND sale IN ({qs}) GROUP BY 1, 2""", (*ds, *sales)):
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
        x = day.setdefault(k, {"greet": 0, "group": 0, "friend": 0, "call": 0, "msg_in": 0, "msg_out": 0, "ontime": 0, "slow": 0, "wait": 0, "nodata": 0,
                               "exempt": 0, "offline_min": 0, "days": set(), "wdays": set(), "avg": {"greet": 0, "group": 0, "friend": 0, "call": 0}})
        for f, g in (("greet", "greet"), ("group", "rounds"), ("friend", "friends"), ("call", "calls"), ("msg_in", "msg_in"), ("msg_out", "msg_out"),
                     ("ontime", "ontime"), ("slow", "slow"), ("wait", "wait"), ("nodata", "nodata"), ("exempt", "exempt"), ("offline_min", "offline_min")):
            x[f] += r[g] or 0
        x["days"].add(r["d"])
        if (r["work_min"] or 0) > 0 and r["d"] < t0:              # trung bình: chỉ ngày làm việc đã qua (bỏ CN, lễ, ngày nghỉ, hôm nay)
            x["wdays"].add(r["d"])
            for f, g in (("greet", "greet"), ("group", "rounds"), ("friend", "friends"), ("call", "calls")):
                x["avg"][f] += r[g] or 0
    waiting = {}
    for r in db.rows("""SELECT t.sale, t.account_id, t.in_at, t.due_at FROM zl_turns t WHERE t.out_at IS NULL AND t.exempt=0 AND t.state='slow'
                        AND t.in_at>=?""", (_s(now - timedelta(days=7)),)):
        if r["account_id"] not in acc:
            continue
        w = waiting.setdefault(r["sale"] or "", {"n": 0, "oldest": None})
        w["n"] += 1
        w["oldest"] = min(w["oldest"] or r["in_at"], r["in_at"])
    zk = {}
    for it in todo.items():
        if zsrc(it) in ("greet", "group", "friend", "call") and zsrc(it) not in zk:
            zk[zsrc(it)] = it.get("kpi")
    leads = todo.auto_sales()
    rows = []
    for s in sales + ([{"sale": "", "team": ""}] if see is None and "" in (set(day) | set(nicks) | set(waiting)) else []):
        x = day.get(s["sale"]) or {}
        n_days, wd = len(x.get("days") or ()), len(x.get("wdays") or ())
        counted = (x.get("ontime") or 0) + (x.get("slow") or 0)
        rows.append({"sale": s["sale"], "team": s["team"], "lead": s["sale"] in leads, "nicks": nicks.get(s["sale"], []), "days": n_days,
                     "wdays": wd, "avg": {f: round(v / wd, 1) for f, v in (x.get("avg") or {}).items()} if wd else None,
                     **{k: x.get(k, 0) for k in ("greet", "group", "friend", "call", "msg_in", "msg_out", "ontime", "slow", "wait", "nodata", "exempt", "offline_min")},
                     "pct": round(100 * x["ontime"] / counted, 1) if counted else None,
                     "waiting": (waiting.get(s["sale"]) or {}).get("n", 0), "waiting_oldest": (waiting.get(s["sale"]) or {}).get("oldest")})
    return {"from": d1.isoformat(), "to": d2.isoformat(), "rows": rows, "kpi": zk, "defs": defs(c), "threshold": c["threshold"],
            "kpi_from": c["kpi_from"], "todo_from": c["todo_from"], "lunch": c["lunch"], "hours_src": c["hours_src"], "hours": c["hours"],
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


@router.get("/convs")
def convs(request: Request, user=Depends(current_user)):
    """Hội thoại của một nick (lấy từ máy Zalo lúc xem, không lưu nội dung)."""
    q = request.query_params
    aid = str(q.get("account") or "")
    if aid not in visible_accounts(user):
        raise HTTPException(404, "Không thấy nick này")
    try:
        lim = max(1, min(200, int(q.get("limit") or 100)))
    except ValueError:
        lim = 100
    now = _now()
    try:                                                      # 90 ngày gần nhất (máy Zalo mặc định chỉ 7 ngày)
        L = _get("/conversations", {"accountId": aid, "limit": lim, "from": to_utc(now - timedelta(days=CONV_DAYS)), "to": to_utc(now + timedelta(minutes=1))})
    except EngineError as e:
        raise HTTPException(502, str(e))
    out = []
    with db.cursor() as con:
        for c in L if isinstance(L, list) else []:
            cid = str(c.get("conversationId") or "")
            if not ID_RE.match(cid):
                continue
            th = "group" if c.get("threadType") == "group" else "user"
            name = str((c.get("groupName") if th == "group" else c.get("contactName")) or "")[:200]
            con.execute("""INSERT INTO zl_convs(conv_id,account_id,thread,ext_id,name,phone,last_at) VALUES(?,?,?,'',?,?,?)
                           ON CONFLICT(conv_id) DO UPDATE SET account_id=excluded.account_id, thread=excluded.thread,
                           name=CASE WHEN excluded.name<>'' THEN excluded.name ELSE zl_convs.name END""",
                        (cid, aid, th, name, str(c.get("contactPhone") or "")[:30] if th == "user" else "", _s(from_utc(c.get("lastMessageAt")))))
            out.append({"id": cid, "thread": th, "name": name, "phone": c.get("contactPhone") or "" if th == "user" else "",
                        "last_at": _s(from_utc(c.get("lastMessageAt"))), "unread": c.get("unread") or 0})
    return {"convs": out}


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
def setup_get(user=Depends(current_user)):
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
    for a in sorted(acc.values(), key=lambda x: (x["name"] or "").lower()):
        sug, why = (None, None) if a["username"] else _suggest(a, users, phones)
        out.append({k: a[k] for k in ("account_id", "name", "phone", "zalo_uid", "status", "last_connected", "username", "active", "seen", "updated")}
                   | {"sale": a["sale"], "user_name": a["uname"], "suggest": sug, "suggest_why": why})
    health = None
    if configured():
        try:
            h = _get("/health", timeout=5) or {}
            health = {k: h.get(k) for k in ("ok", "version", "monitorOnly", "groupPostEnabled", "accounts")}
        except EngineError as e:
            health = {"ok": False, "error": str(e)[:300]}
    return {"cfg": cfg(), "defaults": DEFAULT_CFG, "base_url": base_url(), "has_read": bool(read_key()),
            "has_send": bool(send_key()), "accounts": out, "users": cand, "engine": _engine_state(), "admin": is_admin(user),
            "closed_to": db.get_meta("zl_closed_to") or "", "health": health, "skip_types": SKIP_TYPES, "min_key": MIN_KEY}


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
    if isinstance(b.get("cfg"), dict):
        db.set_meta("zl_cfg", json.dumps(_clean_cfg({**cfg(), **b["cfg"]}, strict=True), ensure_ascii=False))
    return {"ok": True, "cfg": cfg()}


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
    old = db.one("SELECT username, active FROM zl_accounts WHERE account_id=?", (aid,))
    with db.cursor() as con:
        con.execute("UPDATE zl_accounts SET username=?, active=?, updated=?, updated_by=? WHERE account_id=?",
                    (un, active, work._iso(_now()), user["username"], aid))
        n = 0
        if (old["username"] or "") != un or not active:     # nick đổi người / bỏ ghép / thôi theo dõi: nhóm to-do đã ghép theo nick này bỏ luôn
            n = con.execute("DELETE FROM zl_todo_groups WHERE account_id=?", (aid,)).rowcount
    return {"ok": True, "groups_removed": n}


def refresh_local(now=None):
    """Tính lại lượt khách / số to-do từ dữ liệu đã lấy (không gọi máy Zalo) — sau khi ghép nhóm cho to-do."""
    now = now or _now()
    if not _pull_lock.acquire(timeout=60):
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


@router.get("/groups")
def groups_of(request: Request, user=Depends(current_user)):
    """Nhóm Zalo của một nick (đọc từ máy Zalo) để quản lý ghép nhóm cho việc to-do."""
    _need_mgr(user)
    aid = str(request.query_params.get("account") or "")
    if aid not in _accounts():
        raise HTTPException(404, "Không thấy nick này")
    try:
        L = _get("/groups", {"accountId": aid, "refresh": 1 if request.query_params.get("refresh") else None}, timeout=60)
    except EngineError as e:
        raise HTTPException(502, str(e))
    return {"groups": sorted([{"id": str(g.get("groupId") or ""), "name": str(g.get("name") or "")[:200], "members": g.get("membersCount")}
                              for g in (L if isinstance(L, list) else []) if ID_RE.match(str(g.get("groupId") or ""))],
                             key=lambda g: g["name"].lower())}


@router.get("/todo-groups")
def todo_groups_get(user=Depends(current_user)):
    """Việc to-do tính theo nhóm Zalo (Nhóm sỉ riêng, Nhóm content, Nhóm tư liệu ảnh…) × từng sale: nhóm đã ghép, số hôm nay."""
    _need_mgr(user)
    from . import todo
    its = [{"k": it["k"], "name": it.get("name") or it["k"], "cat": it.get("cat") or "", "src": zsrc(it), "kpi": it.get("kpi"), "unit": it.get("unit") or ""}
           for it in todo.items() if zsrc(it) in GROUP_SRC]
    nicks = {}
    for a in _accounts().values():
        if a["active"] and a["sale"] and not a["gone"]:
            nicks.setdefault(a["sale"], []).append({"account_id": a["account_id"], "name": a["name"], "status": a["status"]})
    sales = todo._sales(None)
    known = {s["sale"] for s in sales}
    sales += [{"sale": s, "team": "(Chưa xếp team)"} for s in sorted(nicks) if s not in known]
    maps = todo_groups()
    t = _now().date().isoformat()
    vals = auto_vals(t, t, [s["sale"] for s in sales], its=[(i["k"], i["src"]) for i in its]) if its else {}
    rows = [{"sale": s["sale"], "team": s["team"], "nicks": nicks.get(s["sale"], []),
             "map": {i["k"]: maps.get((s["sale"], i["k"]), []) for i in its},
             "today": {i["k"]: ((vals.get((s["sale"], t)) or {}).get("vals") or {}).get(i["k"]) for i in its}} for s in sales]
    d = defs()
    return {"items": its, "rows": rows, "defs": {k: d[k] for k in GROUP_SRC}, "d": t}


@router.put("/todo-groups")
async def todo_groups_put(request: Request, user=Depends(current_user)):
    """Ghép nhóm Zalo (của nick sale) cho một việc to-do của sale: groups [{account_id, group_id, name}] (trống = bỏ ghép, việc về báo tay)."""
    _need_mgr(user)
    from . import todo
    b = await request.json()
    sale, item = str(b.get("sale") or "").strip(), str(b.get("item") or "")
    it = next((i for i in todo.items() if i.get("k") == item), None)
    if zsrc(it) not in GROUP_SRC:
        raise HTTPException(400, "Việc này không tính theo nhóm Zalo (To-do list › ⚙ Danh sách việc › cột ⚡)")
    mine = {aid for aid, a in _accounts().items() if a["active"] and not a["gone"] and a["sale"] == sale}
    groups, seen = [], set()
    for g in b.get("groups") or []:
        aid, gid = str((g or {}).get("account_id") or ""), str((g or {}).get("group_id") or "")
        if aid not in mine or not ID_RE.match(gid):
            raise HTTPException(400, "Nhóm không thuộc nick Zalo của sale này")
        if (aid, gid) not in seen:
            seen.add((aid, gid))
            groups.append((aid, gid, str(g.get("name") or "")[:200]))
    if not sale or (groups and not mine):
        raise HTTPException(400, "Sale này chưa có nick Zalo đã ghép")
    if len(groups) > 20:
        raise HTTPException(400, "Mỗi việc tối đa 20 nhóm")
    t = work._iso(_now())
    with db.cursor() as con:
        con.execute("DELETE FROM zl_todo_groups WHERE sale=? AND item=?", (sale, item))
        for aid, gid, name in groups:
            con.execute("INSERT INTO zl_todo_groups(sale,item,account_id,group_id,name,updated,updated_by) VALUES(?,?,?,?,?,?,?)",
                        (sale, item, aid, gid, name, t, user["username"]))
    try:
        refresh_local()                                    # số bài trong nhóm tính lại ngay; số thành viên từ lần lấy số kế tiếp
    except Exception:
        log.exception("zalo refresh_local")
    return {"ok": True, "n": len(groups)}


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
