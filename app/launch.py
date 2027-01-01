"""Ra mắt sản phẩm (trang 'launch', API /api/launch).

Mỗi lần ra mắt một hay nhiều sản phẩm có NGÀY RA MẮT (ngày D) và các việc theo VAI — Thu mua (đầu mối) → Kinh doanh (người điều phối)
→ Quà tặng / Sếp (BGĐ) → Marketing — với hạn TƯƠNG ĐỐI so với ngày D (off = số ngày: D-60 = -60). Bảng riêng, không dùng chung với Sự kiện lớn.

  - Tạo lần ra mắt = chép khung mẫu (meta launch_frame, có rev) vào launch_tasks; người phụ trách lấy theo vai (cài đặt vai ở meta
    launch_roles → launches.roles của lần đó). Đổi ngày D thì mọi hạn dời theo, việc đã xong giữ nguyên. Sửa khung chỉ ảnh hưởng lần tạo sau.
  - Loại việc: task (việc phải đánh xong), remind (mốc nhắc — D-90, D-75: chỉ nhắc, không có nút xong), ms (mốc, vd ngày ra mắt).
    ms = nhánh mốc trên mindmap, start / off = ngày bắt đầu / hạn (số ngày so với D).
  - Việc chờ việc trước (deps = id các việc phải xong trước): chưa xong việc trước thì việc sau "đang chờ" — không chặn cứng nút xong,
    chỉ hỏi lại và ghi nhật ký. Xong / bỏ qua việc trước → chuông bàn giao cho người phụ trách các việc vừa hết phải chờ.
    Thiếu tệp bắt buộc (need = loại tệp mỗi sản phẩm phải có) thì khi bấm xong hỏi lại "Còn thiếu: … — vẫn đánh xong?".
  - Nhắc (remind, vòng nền app/push.py, 8h–20h giờ VN): sắp tới hạn (còn ≤ 3 ngày), hôm nay hạn, trễ (mỗi ngày một lần, báo thêm người điều
    phối + tài khoản vai BGĐ của lần đó, trùng người thì một tin); việc đang chờ không nhắc; mốc nhắc báo đúng ngày, một lần, không gửi bù.
    Dấu đã nhắc ở cột told theo (loại, ngày hạn) nên đổi ngày D / đổi hạn thì hạn mới được nhắc lại. Lần Đã ra mắt / Dừng không nhắc.
    Việc có hạn ĐÃ QUA ngay lúc tạo lần ra mắt / lúc đổi ngày D: told = "old:<ngày hạn>" — vẫn hiện trễ nhưng không nhắc trễ hằng ngày
    (tránh dồn chuông vì lịch bắt đầu muộn; hộp tạo / đổi ngày đã cảnh báo). Đổi hạn riêng của việc đó → hạn khác → nhắc bình thường.
    Trên màn hình việc đó vẫn là việc trễ phải xử lý: đếm vào Việc cần làm / Việc của tôi / số trên menu như việc trễ khác (_due);
    chỉ tin gửi đi hằng ngày bỏ qua (remind không nhắc trễ, bản tin 8h không kể — push.brief_count).
  - Phạm vi xem (thông tin sản phẩm chưa ra mắt): quản trị / quyền launch_edit / BGĐ xem mọi lần; người khác chỉ lần mình là người điều phối,
    người tạo, phụ trách ít nhất một việc hoặc được gán một vai. Lọc ở máy chủ cho danh sách, chi tiết, tệp, việc của tôi (trợ lý gọi cùng API).
  - Sửa: launch_edit (tạo lần ra mắt, khung mẫu, cài đặt vai, sửa mọi lần) · người điều phối / người tạo sửa lần của mình ·
    người phụ trách đánh xong / mở lại / ghi chú / nộp tệp việc của mình · ai xem được thì trao đổi được.
  - Tệp: ảnh (jpg, png, webp), PDF, Excel / Word (xlsx, docx) ≤ 10 MB, kiểm nội dung; lưu cùng kho tệp (files.DIR, Postgres crm_files khi có)
    với mã riêng "lc.…" nên GET /api/files/… không mở được — chỉ tải qua /api/launch/{id}/file/{fid} (kiểm phạm vi xem).
    Tệp lớn hơn / file thiết kế gốc (ai, psd): dán link https. Xoá tệp là xoá mềm.
"""
import base64
import io
import json
import logging
import re
import secrets
import unicodedata
import zipfile
from datetime import date, timedelta
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from . import backup, config, db, files, live, work      # work.now() gọi qua module (bài kiểm tra vá work.now)
from .main_auth import can, current_user, is_admin, resolve

log = logging.getLogger("launch")
router = APIRouter(prefix="/api/launch")

SOON = 3                                   # còn ≤ 3 ngày là "sắp tới hạn"
MAX_BYTES = 10 * 1024 * 1024               # tệp tối đa 10 MB (riêng module này; app/files.py vẫn 4 MB cho chỗ khác)
MAX_BODY = MAX_BYTES * 4 // 3 + 256 * 1024  # thân request base64 của một tệp 10 MB
MAX_PRODUCTS, MAX_TASKS, MAX_ROLES, MAX_FILES = 30, 80, 12, 300
MAX_LAUNCH_BYTES = 1024 ** 3               # mỗi lần ra mắt lưu tối đa 1 GB tệp trên máy chủ, tính cả tệp đã xoá mềm (vẫn nằm trên ổ đĩa)
LO, HI = -365, 60                          # hạn / mốc / ngày bắt đầu: từ D-365 tới D+60
STATUS = {"run": "Đang chạy", "done": "Đã ra mắt", "stop": "Dừng"}
TASK_STATUS = {"todo": "Chưa làm", "done": "Xong", "skip": "Bỏ qua"}
KINDS = {"task": "Việc", "remind": "Mốc nhắc", "ms": "Mốc"}
STATES = {"done": "Xong", "skip": "Bỏ qua", "late": "Trễ hạn", "soon": "Sắp tới hạn", "wait": "Đang chờ", "todo": "Chưa làm",
          "remind": "Mốc nhắc", "ms": "Mốc"}
FILE_KINDS = {"anh": "Hình ảnh", "mau": "Mẫu", "tp": "Bảng thành phần", "tk": "Bảng thiết kế", "cb": "Hồ sơ công bố",
              "banner": "Banner", "tt": "Tư liệu truyền thông", "ct": "Chương trình bán hàng", "khac": "Khác"}
MIME = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "pdf": "application/pdf",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
EXT = {v: k for k, v in MIME.items()} | {"image/jpg": "jpg", "image/pjpeg": "jpg"}
MAGIC = {"jpg": b"\xff\xd8\xff", "png": b"\x89PNG", "webp": b"RIFF", "pdf": b"%PDF", "xlsx": b"PK\x03\x04", "docx": b"PK\x03\x04"}
INLINE = {"jpg", "png", "webp", "pdf"}     # xem ngay trong trình duyệt; Excel / Word luôn tải về
TYPES_TXT = "ảnh (JPG, PNG, WEBP), PDF, Excel (.xlsx), Word (.docx)"
_FID = re.compile(r"lc\.[A-Za-z0-9_-]{20,40}\.(jpg|png|webp|pdf|xlsx|docx)")   # có dấu chấm sau "lc": không khớp mẫu của /api/files

# Vai mặc định (code chỉ có VAI; tài khoản gán ở Khung mẫu → Cài đặt vai, và riêng từng lần ra mắt)
ROLES = [("TM", "Thu mua", "Đầu mối: hồ sơ sản phẩm, bàn giao Kinh doanh"),
         ("KD", "Kinh doanh", "Người điều phối lần ra mắt"),
         ("QT", "Quà tặng", "Tìm, chốt quà tặng, quà về đủ"),
         ("BGD", "Sếp / BGĐ", "Chương trình bán hàng; nhận báo việc trễ"),
         ("MKT", "Marketing", "Banner, tư liệu truyền thông, chiến dịch")]
BUILTIN = [c for c, _, _ in ROLES]
LEAD_ROLE, BOSS_ROLE, SOURCE_ROLE = "KD", "BGD", "TM"

# Khung mẫu mặc định: (mã, mốc, bắt đầu, hạn, vai, loại, việc, chờ việc, tệp cần nộp theo từng sản phẩm) — số ngày so với ngày ra mắt D.
# Hạn 2 ngày sau mốc cho việc bàn giao của Kinh doanh (t60b/c/d = D-58, t45c = D-43) là mặc định tự đặt, sửa được ở Khung mẫu.
_FRAME = [
    ("r90", -90, None, -90, "TM", "remind", "Chuẩn bị hồ sơ sản phẩm cho hạn D-60: hồ sơ công bố, bảng thiết kế, bảng thành phần", (), ()),
    ("r75", -75, None, -75, "TM", "remind", "Còn 15 ngày tới hạn nộp hồ sơ D-60", (), ()),
    ("t60a", -60, -90, -60, "TM", "task", "Nộp hồ sơ công bố, bảng thiết kế, bảng thành phần từng sản phẩm → bàn giao Kinh doanh", (), ("cb", "tk", "tp")),
    ("t60b", -60, -60, -58, "KD", "task", "Nhận tên sản phẩm + bảng thành phần; đặt hình ảnh sản phẩm", ("t60a",), ("anh",)),
    ("t60c", -60, -60, -58, "KD", "task", "Chuyển thông tin sản phẩm cho Quà tặng: tìm quà tặng VP", ("t60a",), ()),
    ("t60d", -60, -60, -58, "KD", "task", "Đặt Sếp chương trình bán hàng", ("t60a",), ()),
    ("t45a", -45, -58, -45, "QT", "task", "Chốt quà tặng (mẫu, số lượng)", ("t60c",), ()),
    ("t45b", -45, -58, -45, "BGD", "task", "Xong chương trình bán hàng", ("t60d",), ("ct",)),
    ("t45c", -45, -45, -43, "KD", "task", "Thông báo sản phẩm, quà tặng, chương trình bán hàng cho Marketing và các phòng", ("t45a", "t45b"), ()),
    ("t30a", -30, -43, -30, "MKT", "task", "Xong banner + tư liệu truyền thông (KPI Marketing)", ("t45c",), ("banner", "tt")),
    ("t30b", -30, -45, -30, "QT", "task", "Quà tặng về đủ, sẵn sàng", ("t45a",), ()),
    ("t30c", -30, -30, -1, "MKT", "task", "Giai đoạn 2: chạy chiến dịch cho sản phẩm từ D-30 tới D-1", ("t30a",), ()),
    ("t15", -15, -30, -15, "KD", "task", "Giới thiệu sản phẩm cho sale (đào tạo)", ("t45c",), ()),
    ("d0", 0, None, 0, "", "ms", "Ngày ra mắt", (), ()),
]


def default_frame():
    return [{"code": c, "ms": ms, "start": st, "off": off, "role": role, "kind": k, "text": t, "deps": list(dp), "need": list(nd)}
            for c, ms, st, off, role, k, t, dp, nd in _FRAME]


def default_roles():
    return [{"code": c, "name": n, "note": note, "user": ""} for c, n, note in ROLES]


# ---------------------------------------------------------------------------
# Tiện ích
# ---------------------------------------------------------------------------
def _bad(msg, code=400):
    raise HTTPException(code, msg)


def _loads(v, default):
    try:
        x = json.loads(v) if v else default
    except (TypeError, ValueError):
        return default
    return x if isinstance(x, type(default)) else default


def _today():
    return work.now().date()               # giờ Việt Nam (máy chủ chạy giờ UTC); không dùng date.today()


def _now():
    return work._iso(work.now())


def _short(s, n=80):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _text(v, name, most, need=False):
    """Chữ một dòng (gộp khoảng trắng / xuống dòng)."""
    v = " ".join(v.split()) if isinstance(v, str) else ""
    if need and not v:
        _bad(f"Nhập {name}")
    if len(v) > most:
        _bad(f"{name[:1].upper() + name[1:]}: tối đa {most} ký tự")
    return v


def _para(v, name, most):
    """Ghi chú nhiều dòng: bỏ ký tự điều khiển (giữ xuống dòng)."""
    v = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", v.replace("\r\n", "\n")).strip() if isinstance(v, str) else ""
    if len(v) > most:
        _bad(f"{name[:1].upper() + name[1:]}: tối đa {most} ký tự")
    return v


def _int(v, name, null=False):
    """Số ngày so với ngày D (D-60 = -60), từ D-365 tới D+60."""
    if v is None or v == "":
        if null:
            return None
        _bad(f"Nhập {name} (số ngày so với ngày ra mắt D)")
    if isinstance(v, bool):
        _bad(f"{name[:1].upper() + name[1:]} chưa đúng")
    try:
        x = int(v) if isinstance(v, int) else int(str(v).strip())
    except (TypeError, ValueError):
        _bad(f"{name[:1].upper() + name[1:]} chưa đúng")
    if not LO <= x <= HI:
        _bad(f"{name[:1].upper() + name[1:]} tính bằng số ngày so với ngày D, từ D{LO} tới D+{HI}")
    return x


def _date(v, name="Ngày ra mắt"):
    s = str(v or "").strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            raise ValueError
        d = date.fromisoformat(s)
    except ValueError:
        _bad(f"{name} chưa đúng")
    if abs((d - _today()).days) > 1500:
        _bad(f"{name} quá xa hôm nay")
    return d


def _dm(d):
    return d.strftime("%d/%m")


def _dmy(d):
    return d.strftime("%d/%m/%Y")


def _label(off):
    return "D" if not off else f"D{off:+d}"


def _who(user):
    return (user or {}).get("display_name") or (user or {}).get("username") or "CRM"


def _link(lid, tid=None):
    return f"#launch?id={lid}" + (f"&task={tid}" if tid else "")


def _names(con):
    N = {r["username"]: r["display_name"] or r["username"] for r in con.execute("SELECT username, display_name FROM crm_users")}
    N.setdefault(config.ADMIN_USER, "Quản trị")
    return N


def _meta(con, key):
    r = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return _loads(r["value"], {}) if r else {}


def _put_meta(con, key, value):
    con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)))


def _log(con, lid, user, kind, content, task_id=None):
    con.execute("INSERT INTO launch_log(launch_id,task_id,kind,content,username,author,at) VALUES(?,?,?,?,?,?,?)",
                (lid, task_id, kind, str(content)[:2000], (user or {}).get("username"), _who(user), _now()))


def _tell(msgs, by=None):
    """msgs: [(tài khoản, chữ, link)] — chuông + thông báo đẩy (notify._record → push.send, bản thử không gửi). Gọi SAU khi đã ghi xong
    (notify mở kết nối DB riêng để ghi chuông: gọi trong giao dịch BEGIN IMMEDIATE sẽ phải chờ chính nó). Tài khoản đã khoá / không còn trang
    Ra mắt sản phẩm thì bỏ qua (điện thoại của người đã nghỉ không nhận tên sản phẩm chưa ra mắt)."""
    for u, text, link in msgs:
        try:
            if not can_open(u):
                continue
            live.emit("launch", (by or {}).get("username"), (by or {}).get("display_name"), text=_short(text, 490), notify=[u], data={"link": link})
        except Exception:
            log.exception("báo chuông ra mắt sản phẩm")


def _merge(msgs):
    """Một người nhiều câu báo trong cùng MỘT thao tác trên một lần ra mắt → một chuông (nối câu, giữ link của câu đầu).
    Không dùng cho vòng nhắc (mỗi người một tin mỗi lần ra mắt)."""
    out = {}
    for u, text, link in msgs:
        if u in out:
            out[u] = (u, out[u][1].rstrip(". ") + ". " + text, out[u][2])
        else:
            out[u] = (u, text, link)
    return list(out.values())


def _live(request, mem, user, lid, tid=None):
    """Nút nhỏ "Có cập nhật mới" cho người trong lần ra mắt đang mở trang (sự kiện không chữ: không thành chuông, không tự tải lại)."""
    request.state.live = {"notify": sorted(set(mem) - {user["username"]}), "data": {"link": _link(lid, tid), "id": lid}}


# ---------------------------------------------------------------------------
# Quyền, phạm vi xem
# ---------------------------------------------------------------------------
def sees_all(user):
    """Quản trị, quyền launch_edit, Ban giám đốc: xem mọi lần ra mắt."""
    return is_admin(user) or can(user, "launch_edit") or user.get("role") == "bgd"


def can_open(username):
    """Tài khoản đang mở và vào được trang Ra mắt sản phẩm, không thì None."""
    r = resolve(username) if isinstance(username, str) and username else None
    return r if r and "launch" in r["pages"] else None


def _account(v):
    """'' / None = bỏ trống; còn lại phải là tài khoản đang mở được trang Ra mắt sản phẩm."""
    if v in (None, ""):
        return None
    if not isinstance(v, str) or not can_open(v):
        _bad("Tài khoản này không mở được trang Ra mắt sản phẩm. Chọn người khác")
    return v


def _need_edit(user):
    if not can(user, "launch_edit"):
        _bad("Chưa được cấp quyền “Ra mắt sản phẩm: tạo / sửa” (nhờ quản trị tích ở Cài đặt → Phân quyền)", 403)


def _roles_map(L):
    return {k: v for k, v in _loads(L["roles"], {}).items() if isinstance(k, str) and isinstance(v, str) and v}


def _lead(L):
    """Người điều phối: lead_user, trống thì tài khoản vai Kinh doanh của lần đó."""
    return L["lead_user"] or _roles_map(L).get(LEAD_ROLE)


def _members(L, tasks):
    m = {L["lead_user"], L["created_by"], *_roles_map(L).values(), *(t["owner_user"] for t in tasks)}
    return {x for x in m if x}


def manager(user, L):
    """Sửa được lần ra mắt này: quản trị, launch_edit, người điều phối (như _lead — ai nhận cảnh báo với tư cách người điều phối thì
    sửa được lần đó), người tạo."""
    return can(user, "launch_edit") or user["username"] in (_lead(L), L["created_by"])


def _visible_ids(con, user):
    """Id các lần ra mắt người này xem được (None = mọi lần)."""
    if sees_all(user):
        return None
    me = user["username"]
    ids = {r["id"] for r in con.execute("SELECT id, lead_user, created_by, roles FROM launches")
           if me in (r["lead_user"], r["created_by"]) or me in _roles_map(r).values()}
    return ids | {r["launch_id"] for r in con.execute("SELECT DISTINCT launch_id FROM launch_tasks WHERE owner_user=? AND removed=0", (me,))}


def _get(con, lid, user, manage=False):
    """(lần ra mắt, việc còn hiệu lực, người trong lần đó). Không xem được thì 404 như không có (không lộ tên sản phẩm chưa ra mắt)."""
    r = con.execute("SELECT * FROM launches WHERE id=?", (lid,)).fetchone()
    if not r:
        _bad("Không tìm thấy lần ra mắt này (có thể đã bị xoá). Tải lại để xem", 404)
    L = dict(r)
    tasks = [dict(t) for t in con.execute("SELECT * FROM launch_tasks WHERE launch_id=? AND removed=0 ORDER BY position, id", (lid,))]
    mem = _members(L, tasks)
    if not (sees_all(user) or user["username"] in mem):
        _bad("Không tìm thấy lần ra mắt này (có thể đã bị xoá). Tải lại để xem", 404)
    if manage and not manager(user, L):
        _bad("Chỉ người điều phối, người tạo lần ra mắt hoặc người có quyền “Ra mắt sản phẩm: tạo / sửa” mới sửa được", 403)
    return L, tasks, mem


def _id(v):
    """Mã số dòng gửi lên (số hoặc chuỗi chữ số); không có / sai thì None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if v > 0 else None
    return int(v) if isinstance(v, str) and v.strip().isdigit() and int(v) > 0 else None


def _task(tasks, tid):
    t = next((x for x in tasks if x["id"] == tid), None)
    if not t:
        _bad("Không tìm thấy việc này (có thể đã bị xoá). Tải lại để xem", 404)
    return t


# ---------------------------------------------------------------------------
# Khung mẫu + cài đặt vai (meta, có rev chống ghi đè)
# ---------------------------------------------------------------------------
def frame_of(con):
    m = _meta(con, "launch_frame")
    tasks = m.get("tasks") if isinstance(m.get("tasks"), list) and m.get("tasks") else None
    return {"rev": int(m.get("rev") or 0), "tasks": tasks or default_frame(), "updated": m.get("updated") or "", "by": m.get("by") or "",
            "custom": bool(tasks)}


def roles_of(con):
    m = _meta(con, "launch_roles")
    roles = [r for r in m.get("roles") or [] if isinstance(r, dict) and r.get("code")] if isinstance(m.get("roles"), list) else []
    have = {r["code"] for r in roles}
    roles = roles + [r for r in default_roles() if r["code"] not in have]          # vai có sẵn luôn còn
    return {"rev": int(m.get("rev") or 0), "roles": roles, "updated": m.get("updated") or "", "by": m.get("by") or ""}


def _no_cycle(graph, label):
    for k in graph:
        stack, seen = list(graph[k]), set()
        while stack:
            x = stack.pop()
            if x == k:
                _bad(f"“{_short(label(k), 60)}” đang chờ vòng tròn: việc nó chờ cũng (gián tiếp) chờ chính nó")
            if x not in seen:
                seen.add(x)
                stack.extend(graph.get(x, []))


def _strs(v):
    return [str(x).strip() for x in v if isinstance(x, (str, int)) and not isinstance(x, bool)] if isinstance(v, list) else []


def _need_of(v):
    return [k for k in dict.fromkeys(x.lower() for x in _strs(v)) if k in FILE_KINDS]


def _clean_frame(v, roles):
    """Danh sách việc mẫu: mã duy nhất, loại, mốc / hạn / bắt đầu, vai, nội dung, chờ việc (mã việc khác), tệp cần nộp."""
    if not isinstance(v, list) or any(not isinstance(x, dict) for x in v):
        _bad("Dữ liệu không hợp lệ. Tải lại trang rồi thử lại")
    if not v:
        _bad("Khung mẫu cần ít nhất một việc")
    if len(v) > MAX_TASKS:
        _bad(f"Khung mẫu tối đa {MAX_TASKS} việc")
    out, codes = [], set()
    for t in v:
        code = str(t.get("code") or "").strip().lower() or "x" + secrets.token_hex(3)
        if not re.fullmatch(r"[a-z0-9_]{1,12}", code) or code in codes:
            _bad("Mã việc chỉ gồm chữ thường không dấu / số, tối đa 12 ký tự, không trùng. Tải lại trang rồi thử lại")
        codes.add(code)
        kind = t.get("kind") or "task"
        if not isinstance(kind, str) or kind not in KINDS:          # kiểm kiểu trước khi tra (mảng / object → 400, không 500)
            _bad("Chọn loại cho việc (việc / mốc nhắc / mốc)")
        text = _text(t.get("text"), "nội dung việc", 300, True)
        off = _int(t.get("off"), f"hạn của “{_short(text, 40)}”")
        ms = _int(t.get("ms"), f"mốc của “{_short(text, 40)}”", null=True)
        start = _int(t.get("start"), f"ngày bắt đầu của “{_short(text, 40)}”", null=True) if kind == "task" else None
        if start is not None and start > off:
            _bad(f"“{_short(text, 60)}”: ngày bắt đầu phải trước hoặc trùng hạn")
        role = str(t.get("role") or "").strip().upper() if kind != "ms" else ""
        if kind != "ms" and role not in roles:
            _bad(f"“{_short(text, 60)}”: chọn vai phụ trách")
        out.append({"code": code, "ms": off if ms is None else ms, "start": start, "off": off, "role": role, "kind": kind, "text": text,
                    "deps": [x.lower() for x in _strs(t.get("deps"))] if kind == "task" else [],
                    "need": _need_of(t.get("need")) if kind == "task" else []})
    by = {t["code"]: t for t in out}
    for t in out:
        t["deps"] = [c for c in dict.fromkeys(t["deps"]) if c in by and c != t["code"] and by[c]["kind"] == "task"]
    _no_cycle({t["code"]: t["deps"] for t in out}, lambda c: by[c]["text"])
    return out


def _clean_roles(v):
    if not isinstance(v, list) or any(not isinstance(x, dict) for x in v):
        _bad("Dữ liệu không hợp lệ. Tải lại trang rồi thử lại")
    if len(v) > MAX_ROLES:
        _bad(f"Tối đa {MAX_ROLES} vai")
    out, seen = [], set()
    for r in v:
        code = str(r.get("code") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9_]{1,8}", code) or code in seen:
            _bad("Mã vai chỉ gồm chữ không dấu / số, tối đa 8 ký tự, không trùng")
        seen.add(code)
        out.append({"code": code, "name": _text(r.get("name"), "tên vai", 40, True), "note": _text(r.get("note"), "ghi chú của vai", 160),
                    "user": _account(r.get("user")) or ""})
    miss = [c for c in BUILTIN if c not in seen]
    if miss:
        _bad(f"Không bỏ được vai có sẵn: {', '.join(miss)} (đổi tên được)")
    return out


def _ms(t):
    return t["ms"] if t.get("ms") is not None else t["off"]


def _late_at(tasks, d, today):
    """Việc chưa làm có hạn đã qua nếu ngày ra mắt là d (tính lúc tạo lần ra mắt)."""
    return [t for t in tasks if t["kind"] == "task" and (t.get("status") or "todo") == "todo" and d + timedelta(days=t["off"]) < today]


def _date_quiet(tasks, old_d, d, today):
    """Đổi ngày D old_d → d. Trả (quiet, keep):
    - quiet: việc sẽ "không nhắc trễ" (told "old:<hạn mới>") — việc TRỞ THÀNH trễ vì chính lần đổi này (hạn cũ ≥ hôm nay > hạn mới) và việc
      vốn đã "không nhắc trễ" (told "old:<hạn cũ>") mà hạn mới vẫn đã qua;
    - keep: việc ĐÃ TRỄ từ trước (đang được nhắc mỗi sáng, kèm người điều phối + BGĐ) mà hạn mới vẫn đã qua — vẫn nhắc trễ như R4 (dời ngày D
      không tắt cảnh báo lên Sếp); hôm nay đã nhắc thì dời dấu sang hạn mới để khỏi nhắc lần hai trong ngày."""
    quiet, keep = [], []
    if d == old_d:
        return quiet, keep
    for t in tasks:
        if t["kind"] != "task" or (t.get("status") or "todo") != "todo":
            continue
        od, nd = old_d + timedelta(days=t["off"]), d + timedelta(days=t["off"])
        if nd >= today:
            continue
        if od >= today or (t.get("told") or "") == f"old:{od.isoformat()}":
            quiet.append(t)
        else:
            keep.append(t)
    return quiet, keep


def _late_msg(n, after="tạo"):
    return (f"{n} việc có hạn đã qua — hiện là trễ nhưng CRM không nhắc. Sau khi {after}: đánh xong / bỏ qua, hoặc đặt hạn mới để CRM nhắc."
            if n else "")


def _preview(tasks, d, today, after="tạo", old_d=None):
    """Ngày thật của từng mốc theo ngày D; việc có hạn đã qua mà CRM không nhắc trễ (told "old:…"): lúc tạo = mọi việc có hạn đã qua;
    lúc đổi ngày D (old_d) = theo _date_quiet (việc đã trễ từ trước vẫn được nhắc, không tính)."""
    late = _late_at(tasks, d, today) if old_d is None else _date_quiet(tasks, old_d, d, today)[0]
    M = []
    for m in sorted({_ms(t) for t in tasks}):
        x = d + timedelta(days=m)
        M.append({"ms": m, "label": _label(m), "date": x.isoformat(), "dm": _dm(x), "dmy": _dmy(x), "days_left": (x - today).days,
                  "past": x < today, "tasks": sum(1 for t in tasks if _ms(t) == m and t["kind"] == "task"),
                  "reminds": sum(1 for t in tasks if _ms(t) == m and t["kind"] == "remind")})
    return {"d": d.isoformat(), "d_dmy": _dmy(d), "days_left": (d - today).days, "milestones": M, "late": len(late),
            "late_tasks": [_short(t["text"], 80) for t in late[:10]], "message": _late_msg(len(late), after)}


# ---------------------------------------------------------------------------
# Trạng thái tính sẵn
# ---------------------------------------------------------------------------
def _views(L, tasks, today, N, RN):
    """Mỗi việc kèm hạn thật, số ngày còn lại, trạng thái: done | skip | wait (việc trước chưa xong) | late | soon (≤ 3 ngày) | todo;
    mốc nhắc = remind, mốc = ms."""
    d0 = date.fromisoformat(L["d"])
    by = {t["id"]: t for t in tasks}
    waits = {t["id"]: [by[i] for i in _loads(t["deps"], []) if i in by and by[i]["kind"] == "task" and by[i]["status"] == "todo"]
             for t in tasks if t["kind"] == "task" and t["status"] == "todo"}
    blocks = {}
    for W in waits.values():
        for w in W:
            blocks[w["id"]] = blocks.get(w["id"], 0) + 1
    out = []
    for t in tasks:
        due = d0 + timedelta(days=t["off"] or 0)
        dl = (due - today).days
        st = t["status"] or "todo"
        if t["kind"] in ("ms", "remind"):
            state = t["kind"]
        elif st in ("done", "skip"):
            state = st
        elif waits.get(t["id"]):
            state = "wait"
        elif dl < 0:
            state = "late"
        elif dl <= SOON:
            state = "soon"
        else:
            state = "todo"
        start = d0 + timedelta(days=t["start"]) if t["start"] is not None else None
        out.append({"id": t["id"], "code": t["code"], "kind": t["kind"], "kind_vn": KINDS.get(t["kind"], ""), "ms": t["ms"], "ms_label": _label(t["ms"]),
                    "start": t["start"], "start_date": start.isoformat() if start else None, "start_dm": _dm(start) if start else "",
                    "off": t["off"], "off_label": _label(t["off"]), "due": due.isoformat(), "due_dm": _dm(due), "days_left": dl,
                    "role": t["role"] or "", "role_name": RN.get(t["role"], t["role"] or ""), "owner_user": t["owner_user"],
                    "owner_name": N.get(t["owner_user"], t["owner_user"] or ""), "text": t["text"], "note": t["note"] or "",
                    "deps": [i for i in _loads(t["deps"], []) if i in by], "need": _loads(t["need"], []),
                    "need_vn": [FILE_KINDS.get(k, k) for k in _loads(t["need"], [])],
                    "status": st, "status_vn": TASK_STATUS.get(st, ""), "state": state, "state_vn": STATES[state],
                    "overdue": t["kind"] == "task" and st == "todo" and dl < 0, "today": dl == 0,
                    "quiet": t["kind"] == "task" and st == "todo" and dl < 0 and (t.get("told") or "") == f"old:{due.isoformat()}",
                    "reminded": t["kind"] == "remind" and (t.get("told") or "") == f"remind:{due.isoformat()}",     # mốc nhắc đã gửi đúng ngày
                    "wait_on": [{"id": w["id"], "text": w["text"], "owner_user": w["owner_user"], "owner_name": N.get(w["owner_user"], w["owner_user"] or "")}
                                for w in waits.get(t["id"], [])],
                    "blocks": blocks.get(t["id"], 0), "done_at": t["done_at"], "done_by": t["done_by"],
                    "done_name": N.get(t["done_by"], t["done_by"] or ""), "position": t["position"]})
    return out


def _milestones(views, d0, today):
    out = []
    for m in sorted({v["ms"] for v in views}):
        x = d0 + timedelta(days=m)
        V = [v for v in views if v["ms"] == m and v["kind"] == "task"]
        out.append({"ms": m, "label": _label(m), "date": x.isoformat(), "dm": _dm(x), "dmy": _dmy(x), "days_left": (x - today).days, "past": x < today,
                    "total": len(V), "done": sum(1 for v in V if v["status"] != "todo"), "late": sum(1 for v in V if v["state"] == "late"),
                    "soon": sum(1 for v in V if v["state"] == "soon"), "wait": sum(1 for v in V if v["state"] == "wait"),
                    "wait_late": sum(1 for v in V if v["state"] == "wait" and v["overdue"]),
                    "reminds": [v["id"] for v in views if v["ms"] == m and v["kind"] == "remind"], "current": False})
    cur = next((x for x in out if x["days_left"] >= 0), out[-1] if out else None)      # mốc đang hướng tới: mốc gần nhất chưa qua
    if cur:
        cur["current"] = True
    return out, cur


def _summary(views):
    V = [v for v in views if v["kind"] == "task"]
    n, done, skip = len(V), sum(1 for v in V if v["status"] == "done"), sum(1 for v in V if v["status"] == "skip")
    # late = trễ hạn (không chờ ai) · wait_late = quá hạn nhưng đang chờ việc trước (late + wait_late = overdue: mọi việc chưa làm đã qua hạn)
    return {"total": n, "done": done + skip, "skip": skip, "late": sum(1 for v in V if v["state"] == "late"),
            "soon": sum(1 for v in V if v["state"] == "soon"), "wait": sum(1 for v in V if v["state"] == "wait"),
            "wait_late": sum(1 for v in V if v["state"] == "wait" and v["overdue"]),
            "overdue": sum(1 for v in V if v["overdue"]), "quiet": sum(1 for v in V if v["quiet"]),
            "pct": round(100 * (done + skip) / n) if n else 0}


def _have(prods, fls):
    pids = {p["id"] for p in prods}
    per, common = set(), set()
    for f in fls:
        if f["product_id"] in pids:
            per.add((f["product_id"], f["kind"]))
        elif f["product_id"] is None:
            common.add(f["kind"])          # tệp chung cả lần ra mắt (vd một chương trình bán hàng cho mọi sản phẩm) đủ cho mọi sản phẩm
    return per, common


def _missing(need, prods, have):
    """Tệp bắt buộc còn thiếu theo từng sản phẩm: [{product_id, product, kinds, kinds_vn}]. Chưa có sản phẩm thì xét tệp chung."""
    per, common = have
    if not need:
        return []
    if not prods:
        kinds = [k for k in need if k not in common and not any(pk == k for _, pk in per)]
        return [{"product_id": None, "product": "", "kinds": kinds, "kinds_vn": [FILE_KINDS.get(k, k) for k in kinds]}] if kinds else []
    out = []
    for p in prods:
        kinds = [k for k in need if (p["id"], k) not in per and k not in common]
        if kinds:
            out.append({"product_id": p["id"], "product": p["name"], "kinds": kinds, "kinds_vn": [FILE_KINDS.get(k, k) for k in kinds]})
    return out


def _miss_text(missing):
    return "; ".join((f"{m['product']}: " if m["product"] else "") + ", ".join(k.lower() for k in m["kinds_vn"]) for m in missing)


def _prods(con, lid):
    return [dict(r) for r in con.execute("SELECT * FROM launch_products WHERE launch_id=? AND removed=0 ORDER BY position, id", (lid,))]


def _files(con, lid):
    return [dict(r) for r in con.execute("SELECT * FROM launch_files WHERE launch_id=? AND removed=0 ORDER BY id", (lid,))]


def _role_names(con):
    return {r["code"]: r["name"] for r in roles_of(con)["roles"]}


# ---------------------------------------------------------------------------
# Câu báo ở chuông
# ---------------------------------------------------------------------------
def _items(V, fmt, most=3):
    s = "; ".join(fmt(v) for v in V[:most])
    return s + (f" và {len(V) - most} việc nữa" if len(V) > most else "")


def _head(L, today):
    d0 = date.fromisoformat(L["d"])
    n = (d0 - today).days
    when = f"còn {n} ngày" if n > 0 else "hôm nay ra mắt" if n == 0 else "đã qua ngày ra mắt"
    return f"Ra mắt “{_short(L['name'], 60)}” ({_dmy(d0)}, {when})"


def _day_over(now=None):
    """Đã hết giờ vòng nhắc hôm nay (8h–20h): mốc nhắc rơi vào hôm nay sẽ không còn được gửi."""
    return (now or work.now()).hour >= 20


def _remind_to(L, t, ok=None):
    """Người nhận mốc nhắc: người phụ trách, không có (hoặc đã khoá / mất trang) thì tài khoản vai, không có nữa thì người điều phối."""
    ok = ok or can_open
    return next((u for u in (t["owner_user"], _roles_map(L).get(t["role"]), _lead(L)) if u and ok(u)), None)


def _remind_now(L, tasks, views, day_over):
    """Mốc nhắc đúng HÔM NAY mà vòng nhắc đã hết giờ (sau 20h, vd vừa tạo / vừa đổi ngày D): ghi luôn nội dung vào chuông của thao tác này
    (không thì mốc mất hẳn — vòng nhắc không gửi bù). Trả ([(người nhận, câu, id việc)], [(dấu told, id việc)])."""
    if not day_over:
        return [], []
    V = {v["id"]: v for v in views}
    out, marks = [], []
    for t in tasks:
        v = V.get(t["id"])
        if not v or t["kind"] != "remind" or v["days_left"] != 0 or (t.get("told") or "") == f"remind:{v['due']}":
            continue
        u = _remind_to(L, t)
        if u:
            out.append((u, f"Ra mắt “{_short(L['name'], 60)}” — mốc nhắc {v['ms_label']} hôm nay ({v['due_dm']}): {_short(v['text'], 140)}", t["id"]))
        marks.append((f"remind:{v['due']}", t["id"]))
        t["told"] = f"remind:{v['due']}"
    return out, marks


def _assign_msgs(L, views, actor, today, only=None, day_over=False):
    """Báo người được giao việc (trừ người thao tác): một tin mỗi người, liệt kê việc + hạn; việc đã trễ thì nói rõ.
    Lúc tạo (only=None) kèm các mốc nhắc CÒN TỚI của người đó (ngày sau hôm nay, hoặc hôm nay khi vòng nhắc chưa hết giờ)."""
    by = {}
    for v in views:
        if v["kind"] == "task" and v["status"] == "todo" and v["owner_user"] and v["owner_user"] != actor and (only is None or v["id"] in only):
            by.setdefault(v["owner_user"], []).append(v)
    out = []
    for u, V in by.items():
        V.sort(key=lambda v: (v["off"], v["id"]))
        rem = [v for v in views if v["kind"] == "remind" and v["owner_user"] == u and (v["days_left"] > 0 or v["days_left"] == 0 and not day_over)]
        tail = (". CRM sẽ nhắc bạn ở mốc " + ", ".join(f"{v['ms_label']} ({v['due_dm']})" for v in rem)) if rem and only is None else ""
        lst = _items(V, lambda v: f"“{_short(v['text'], 70)}” ({'đã trễ hạn' if v['days_left'] < 0 else 'hạn'} {v['due_dm']})")
        out.append((u, f"Bạn được giao {len(V)} việc ở lần ra mắt “{_short(L['name'], 60)}” (ra mắt {_dmy(date.fromisoformat(L['d']))}): {lst}{tail}",
                    _link(L["id"], V[0]["id"] if len(V) == 1 else None)))
    return out


HANDOFF = {"done": ("Bàn giao", "Đã nhận bàn giao “{t}” ({who})"), "skip": ("Bỏ qua", "“{t}” được bỏ qua ({who})"),
           "gone": ("Bỏ", "“{t}” đã được bỏ khỏi lần ra mắt ({who})")}


def _handoff(con, L, t, user, N, how="done", missing=None):
    """Việc t vừa xong / bỏ qua / bị bỏ khỏi lần ra mắt (how = done | skip | gone): việc đang chờ t mà nay hết phải chờ → báo người phụ trách
    (chưa giao ai thì báo người điều phối). Việc vừa hết chờ đã quá hạn thì ghi "đã trễ hạn"; việc trước đánh xong khi còn thiếu tệp
    (missing) thì nhắc người nhận — khỏi tưởng hồ sơ đã đủ."""
    tasks = [dict(r) for r in con.execute("SELECT * FROM launch_tasks WHERE launch_id=? AND removed=0 ORDER BY position, id", (L["id"],))]
    by = {x["id"]: x for x in tasks}
    free = []
    for x in tasks:
        raw = _loads(x["deps"], [])
        if x["kind"] != "task" or x["status"] != "todo" or x["id"] == t["id"] or t["id"] not in raw:
            continue
        deps = [by[i] for i in raw if i in by and i != t["id"] and by[i]["kind"] == "task"]      # việc bị bỏ (gone) không còn trong by
        if all(d["status"] != "todo" for d in deps):
            free.append(x)
    d0, me, groups, today = date.fromisoformat(L["d"]), user["username"], {}, _today()
    verb, head = HANDOFF[how]
    for x in free:
        a, b, w = _short(t["text"], 80), _short(x["text"], 80), N.get(x["owner_user"]) or "chưa giao ai"
        _log(con, L["id"], user, "handoff", f"Bàn giao “{a}” → “{b}” ({w})" if how == "done" else f"{verb} “{a}” → “{b}” hết phải chờ ({w})", x["id"])
        to = x["owner_user"] or _lead(L)
        if to and to != me:
            groups.setdefault(to, []).append(x)
    note = f" — lưu ý: đánh xong khi còn thiếu tệp ({_short(_miss_text(missing), 90)})" if missing else ""     # đầu câu: không bị cắt ở chuông dài
    out = []
    for u, X in groups.items():
        def item(x, u=u):
            due = d0 + timedelta(days=x["off"])
            return (f"“{_short(x['text'], 70)}”" + ("" if x["owner_user"] == u else " (chưa giao ai)")
                    + (f", đã trễ hạn {_dm(due)}" if due < today else f", hạn {_dm(due)}"))
        out.append((u, f"{head.format(t=_short(t['text'], 70), who=_who(user))}{note} — tới lượt bạn: {_items(X, item)}. Ra mắt “{_short(L['name'], 60)}”",
                     _link(L["id"], X[0]["id"] if len(X) == 1 else None)))
    return out


def _reopen_msgs(L, tasks, t, user):
    """Việc t sắp được mở lại (tasks: trạng thái TRƯỚC khi mở): việc chờ trực tiếp t, chưa làm, đã hết phải chờ (đã được bàn giao — mọi việc
    trước đều xong / bỏ qua) nay phải chờ lại → báo người phụ trách (chưa giao ai: người điều phối). Việc vẫn đang chờ việc khác: không đổi gì."""
    by = {x["id"]: x for x in tasks}
    me, groups = user["username"], {}
    for x in tasks:
        raw = _loads(x["deps"], [])
        if x["kind"] != "task" or x["status"] != "todo" or t["id"] not in raw:
            continue
        if all(by[i]["status"] != "todo" for i in raw if i in by and by[i]["kind"] == "task"):
            to = x["owner_user"] or _lead(L)
            if to and to != me:
                groups.setdefault(to, []).append(x)
    return [(u, f"“{_short(t['text'], 70)}” được mở lại ({_who(user)}) — việc của bạn phải chờ việc đó xong lại: "
                f"{_items(X, lambda x: '“' + _short(x['text'], 70) + '”')}. Ra mắt “{_short(L['name'], 60)}”",
             _link(L["id"], X[0]["id"] if len(X) == 1 else t["id"])) for u, X in groups.items()]


# ---------------------------------------------------------------------------
# Đọc
# ---------------------------------------------------------------------------
def _due(r):
    """Việc được ĐẾM trên màn hình (Việc cần làm, Việc của tôi, số trên menu, thẻ lần ra mắt): còn ≤ 3 ngày hoặc trễ, không đang chờ — KỂ CẢ
    việc "CRM không nhắc" (quiet: hạn đã qua ngay lúc tạo / đổi ngày D, Q7): vẫn là việc trễ phải xử lý (đánh xong / bỏ qua / đặt hạn mới).
    Q7 chỉ bỏ TIN NHẮC gửi đi: remind không nhắc trễ việc đó, bản tin 8h không kể (my_tasks trả riêng số quiet, push.brief_count trừ ra)."""
    return r["state"] in ("late", "soon")


def my_tasks(user, today=None):
    """Việc của tôi chưa xong ở các lần ra mắt đang chạy. count = việc còn ≤ 3 ngày hoặc trễ, không đang chờ, kể cả việc "CRM không nhắc"
    (cộng vào Việc cần làm); quiet = số việc trong count mà CRM không nhắc (bản tin 8h không kể). Thứ tự: việc được đếm trước (trễ /
    sắp tới hạn theo hạn — việc "không nhắc" xếp chung với việc trễ khác), rồi việc còn xa, việc đang chờ cuối."""
    today, me, rows = today or _today(), user["username"], []
    with db.cursor() as con:
        Ls = [dict(r) for r in con.execute("""SELECT l.* FROM launches l WHERE l.status='run' AND EXISTS (SELECT 1 FROM launch_tasks t
                  WHERE t.launch_id=l.id AND t.owner_user=? AND t.removed=0 AND t.kind='task' AND t.status='todo') ORDER BY l.d, l.id""", (me,))]
        if Ls:
            N, RN = _names(con), _role_names(con)
        for L in Ls:
            tasks = [dict(t) for t in con.execute("SELECT * FROM launch_tasks WHERE launch_id=? AND removed=0 ORDER BY position, id", (L["id"],))]
            d0 = date.fromisoformat(L["d"])
            for v in _views(L, tasks, today, N, RN):
                if v["kind"] == "task" and v["status"] == "todo" and v["owner_user"] == me:
                    rows.append({**{k: v[k] for k in ("id", "code", "text", "role", "role_name", "ms", "ms_label", "off", "off_label", "due", "due_dm",
                                                      "days_left", "state", "state_vn", "overdue", "quiet", "today", "wait_on", "blocks", "note")},
                                 "launch_id": L["id"], "launch": L["name"], "d": L["d"], "d_dmy": _dmy(d0), "link": _link(L["id"], v["id"])})
    rows.sort(key=lambda r: (not _due(r), r["state"] == "wait", r["due"], r["id"]))
    due = [r for r in rows if _due(r)]
    return {"today": today.isoformat(), "rows": rows, "count": len(due), "quiet": sum(1 for r in due if r["quiet"])}


def inbox_box(user):
    """Khối "Ra mắt sản phẩm" ở Công việc › Việc cần làm (extras.inbox): việc của tôi chưa xong; việc ≤ 3 ngày / trễ, không đang chờ được
    đếm (kể cả việc "CRM không nhắc" — quiet: bản tin 8h trừ ra)."""
    if "launch" not in (user.get("pages") or []):
        return {}
    return my_tasks(user)


@router.get("")
def listing(status: str = "run", user=Depends(current_user)):
    """Danh sách lần ra mắt xem được. status = run (mặc định) | done | stop | all. Kèm "Việc của tôi" (mine) cho đầu trang."""
    st = status if status in STATUS or status == "all" else "run"
    today = _today()
    with db.cursor() as con:
        vis = _visible_ids(con, user)
        Ls = [dict(r) for r in con.execute("SELECT * FROM launches ORDER BY d, id") if vis is None or r["id"] in vis]
        counts = {k: sum(1 for L in Ls if L["status"] == k) for k in STATUS}
        Ls = [L for L in Ls if st == "all" or L["status"] == st]
        T, P = {}, {}
        if Ls:
            q = ",".join("?" * len(Ls))
            for t in con.execute(f"SELECT * FROM launch_tasks WHERE removed=0 AND launch_id IN ({q}) ORDER BY position, id", [L["id"] for L in Ls]):
                T.setdefault(t["launch_id"], []).append(dict(t))
            for p in con.execute(f"SELECT launch_id, name FROM launch_products WHERE removed=0 AND launch_id IN ({q}) ORDER BY position, id", [L["id"] for L in Ls]):
                P.setdefault(p["launch_id"], []).append(p["name"])
        N, RN = _names(con), _role_names(con)
    me, rows = user["username"], []
    for L in Ls:
        d0 = date.fromisoformat(L["d"])
        V = _views(L, T.get(L["id"], []), today, N, RN)
        M, cur = _milestones(V, d0, today)
        mine = [v for v in V if v["kind"] == "task" and v["status"] == "todo" and v["owner_user"] == me]
        lead = _lead(L)
        rows.append({"id": L["id"], "name": L["name"], "d": L["d"], "d_dmy": _dmy(d0), "days_left": (d0 - today).days, "status": L["status"],
                     "status_vn": STATUS.get(L["status"], ""), "lead_user": lead, "lead_name": N.get(lead, lead or ""),
                     "products": len(P.get(L["id"], [])), "product_names": P.get(L["id"], [])[:6], **_summary(V),
                     "next": {k: cur[k] for k in ("ms", "label", "date", "dm", "days_left")} if cur else None,
                     "mine": len(mine), "mine_due": sum(1 for v in mine if _due(v)), "can_manage": manager(user, L)})
    run = [r for r in rows if r["status"] == "run"]
    rest = sorted([r for r in rows if r["status"] != "run"], key=lambda r: (r["d"], r["id"]), reverse=True)
    return {"today": today.isoformat(), "status": st, "counts": counts, "rows": run + rest, "can_create": can(user, "launch_edit"),
            "can_frame": can(user, "launch_edit"), "mine": my_tasks(user, today)}


@router.get("/mine")
def mine(user=Depends(current_user)):
    return my_tasks(user)


@router.get("/people")
def people(user=Depends(current_user)):
    """Tài khoản đang mở để gán vai / người phụ trách; on = mở được trang Ra mắt sản phẩm (giao việc được)."""
    return [{"username": r["username"], "name": r["display_name"] or r["username"], "dept": (r["dept"] or "").upper(), "on": bool(can_open(r["username"]))}
            for r in db.rows("SELECT username, display_name, dept FROM crm_users WHERE COALESCE(active,1)=1 ORDER BY display_name, username")]


@router.get("/frame")
def frame(user=Depends(current_user)):
    """Khung mẫu (việc mẫu) + cài đặt vai. Ai có trang đều xem được; sửa cần launch_edit (can_edit)."""
    with db.cursor() as con:
        F, R, N = frame_of(con), roles_of(con), _names(con)
    return {"rev": F["rev"], "tasks": F["tasks"], "updated": F["updated"], "by": F["by"], "custom": F["custom"],
            "roles": [{**r, "user_name": N.get(r["user"], r["user"]) if r["user"] else ""} for r in R["roles"]], "roles_rev": R["rev"],
            "kinds": KINDS, "file_kinds": FILE_KINDS, "can_edit": can(user, "launch_edit"), "range": [LO, HI]}


@router.get("/preview")
def preview(d: str = "", lid: int = Query(0, alias="id"), user=Depends(current_user)):
    """Xem trước ngày thật từng mốc theo ngày D và số việc có hạn đã qua (hiện trễ, CRM không nhắc). Chỉ đọc.
    Không id: khung mẫu (hộp tạo lần ra mắt). Có id: các việc của lần ra mắt đó (hộp đổi ngày D; chỉ việc chưa làm mới tính trễ)."""
    dd = _date(d)
    with db.cursor() as con:
        if lid:
            L, tasks, mem = _get(con, lid, user)
            return _preview(tasks, dd, _today(), "đổi ngày", old_d=date.fromisoformat(L["d"]))
        F = frame_of(con)
    return _preview(F["tasks"], dd, _today())


@router.get("/{lid:int}")
def detail(lid: int, user=Depends(current_user)):
    today = _today()
    with db.cursor() as con:
        L, tasks, mem = _get(con, lid, user)
        prods, fls = _prods(con, lid), _files(con, lid)
        logs = [dict(r) for r in con.execute("SELECT * FROM launch_log WHERE launch_id=? AND kind<>'comment_del' ORDER BY id DESC LIMIT 300", (lid,))]
        N, R = _names(con), roles_of(con)
    RN = {r["code"]: r["name"] for r in R["roles"]}
    d0, me, mgr = date.fromisoformat(L["d"]), user["username"], manager(user, L)
    V = _views(L, tasks, today, N, RN)
    off_users = {u for u in {v["owner_user"] for v in V} if u and not can_open(u)}     # người phụ trách đã khoá / mất trang: không nhận được nhắc
    for v in V:
        v["owner_off"] = v["owner_user"] in off_users
    pids = {p["id"] for p in prods}
    fls = [f for f in fls if f["product_id"] is None or f["product_id"] in pids]
    have = _have(prods, fls)
    nfile = {}
    for f in fls:
        if f["task_id"]:
            nfile[f["task_id"]] = nfile.get(f["task_id"], 0) + 1
    for v in V:
        own = v["owner_user"] == me
        is_task = v["kind"] == "task"
        v["missing"] = _missing(v["need"], prods, have) if is_task else []
        v["files"] = nfile.get(v["id"], 0)
        v["can"] = {"done": is_task and v["status"] == "todo" and (mgr or own),
                    "reopen": is_task and (v["status"] == "done" and (mgr or own) or v["status"] == "skip" and mgr),
                    "skip": is_task and v["status"] == "todo" and mgr, "edit": mgr, "note": mgr or own, "upload": mgr or own}
    M, cur = _milestones(V, d0, today)
    roles = _roles_map(L)
    rl = [{"code": r["code"], "name": r["name"], "note": r.get("note") or "", "user": roles.get(r["code"]) or "",
           "user_name": N.get(roles.get(r["code"]), roles.get(r["code"]) or "")} for r in R["roles"]]
    rl += [{"code": c, "name": c, "note": "", "user": u, "user_name": N.get(u, u)} for c, u in roles.items() if c not in RN]
    lead = _lead(L)
    return {"launch": {"id": L["id"], "name": L["name"], "d": L["d"], "d_dmy": _dmy(d0), "days_left": (d0 - today).days, "status": L["status"],
                       "status_vn": STATUS.get(L["status"], ""), "lead_user": lead, "lead_name": N.get(lead, lead or ""),
                       "lead_role": not L["lead_user"],          # người điều phối đang theo vai Kinh doanh (chưa đặt riêng)
                       "roles": rl, "note": L["note"] or "", "rev": L["rev"], "created": L["created"], "created_by": L["created_by"],
                       "created_name": N.get(L["created_by"], L["created_by"] or ""), "updated": L["updated"], "updated_by": L["updated_by"]},
            "products": [{k: p[k] for k in ("id", "name", "code", "note", "position")} for p in prods],
            "tasks": V, "milestones": M, "current": cur["ms"] if cur else None, "summary": _summary(V),
            "files": [{"id": f["id"], "product_id": f["product_id"], "task_id": f["task_id"], "kind": f["kind"], "kind_vn": FILE_KINDS.get(f["kind"], f["kind"]),
                       "name": f["name"] or "", "mime": f["mime"] or "", "bytes": f["bytes"] or 0, "link": not f["file_id"],
                       "url": f["url"] if not f["file_id"] else f"/api/launch/{lid}/file/{f['id']}", "by": f["by_user"],
                       "by_name": f["by_name"] or N.get(f["by_user"], f["by_user"] or ""), "at": f["at"], "can_remove": mgr or f["by_user"] == me}
                      for f in fls],
            "log": [{"id": g["id"], "task_id": g["task_id"], "kind": g["kind"], "content": g["content"], "username": g["username"], "author": g["author"],
                     "at": g["at"], "can_delete": g["kind"] == "comment" and (g["username"] == me or is_admin(user))} for g in logs],
            "can": {"manage": mgr, "frame": can(user, "launch_edit"), "delete": is_admin(user), "comment": True},
            "me": me, "today": today.isoformat(), "kinds": KINDS, "file_kinds": FILE_KINDS, "statuses": STATUS, "states": STATES}


# ---------------------------------------------------------------------------
# Khung mẫu, cài đặt vai (launch_edit)
# ---------------------------------------------------------------------------
@router.post("/frame")
def frame_save(body: dict, user=Depends(current_user)):
    """{rev, tasks: [...]} lưu khung mẫu; {rev, reset: true} về khung mặc định. Rev cũ → 409. Chỉ ảnh hưởng lần ra mắt tạo sau."""
    _need_edit(user)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        F, R = frame_of(con), roles_of(con)
        if body.get("rev") != F["rev"]:
            _bad("Khung mẫu vừa có người khác sửa. Tải lại rồi sửa tiếp", 409)
        tasks = default_frame() if body.get("reset") else _clean_frame(body.get("tasks"), {r["code"] for r in R["roles"]})
        _put_meta(con, "launch_frame", {"rev": F["rev"] + 1, "tasks": tasks, "updated": _now(), "by": _who(user)})
    return {"ok": True, "rev": F["rev"] + 1}


@router.post("/roles")
def roles_save(body: dict, user=Depends(current_user)):
    """{rev, roles: [{code, name, note, user}]} — 5 vai có sẵn (TM, KD, QT, BGD, MKT) luôn còn; tài khoản mặc định cho lần tạo sau."""
    _need_edit(user)
    roles = _clean_roles(body.get("roles"))
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        R, F = roles_of(con), frame_of(con)
        if body.get("rev") != R["rev"]:
            _bad("Cài đặt vai vừa có người khác sửa. Tải lại rồi sửa tiếp", 409)
        used = sorted({t["role"] for t in F["tasks"] if t.get("role")} - {r["code"] for r in roles})
        if used:
            _bad(f"Vai {', '.join(used)} còn việc trong khung mẫu: đổi vai của các việc đó trước")
        _put_meta(con, "launch_roles", {"rev": R["rev"] + 1, "roles": roles, "updated": _now(), "by": _who(user)})
    return {"ok": True, "rev": R["rev"] + 1}


# ---------------------------------------------------------------------------
# Lần ra mắt
# ---------------------------------------------------------------------------
def _products_in(v):
    if v is None:
        return []
    if not isinstance(v, list):
        _bad("Dữ liệu không hợp lệ. Tải lại trang rồi thử lại")
    out = []
    for p in v:
        p = {"name": p} if isinstance(p, str) else p if isinstance(p, dict) else {}
        name = _text(p.get("name"), "tên sản phẩm", 120)
        if not name:
            continue
        if any(x["name"].casefold() == name.casefold() for x in out):
            _bad(f"Sản phẩm “{name}” bị nhập hai lần")
        out.append({"name": name, "code": _text(p.get("code"), "mã sản phẩm", 40), "note": _para(p.get("note"), "ghi chú sản phẩm", 1000)})
    if len(out) > MAX_PRODUCTS:
        _bad(f"Tối đa {MAX_PRODUCTS} sản phẩm mỗi lần ra mắt")
    return out


def _roles_in(v, base):
    """Gán vai → tài khoản cho một lần ra mắt: {mã vai: tài khoản | ''}; mã lạ bỏ qua."""
    out = dict(base)
    if isinstance(v, dict):
        for code, u in v.items():
            if code in out:
                out[code] = _account(u)
    elif v is not None:
        _bad("Dữ liệu không hợp lệ. Tải lại trang rồi thử lại")
    return out


@router.post("")
def create(body: dict, request: Request, user=Depends(current_user)):
    """Tạo lần ra mắt từ khung mẫu: {name, d, products: [{name, code, note}], roles?: {mã vai: tài khoản}, lead_user?, note?, force?}.
    Có việc hạn đã qua mà chưa force → 200 {ok: false, confirm: true, message, late, preview} (giao diện hỏi lại rồi gửi force)."""
    _need_edit(user)
    name = _text(body.get("name"), "tên lần ra mắt", 120, True)
    d = _date(body.get("d"))
    prods = _products_in(body.get("products"))
    note = _para(body.get("note"), "ghi chú", 2000)
    with db.cursor() as con:
        F, R = frame_of(con), roles_of(con)
    roles = _roles_in(body.get("roles"), {r["code"]: (r["user"] if can_open(r["user"]) else None) for r in R["roles"]})
    lead = _account(body.get("lead_user")) if "lead_user" in body else roles.get(LEAD_ROLE)
    today = _today()
    pv = _preview(F["tasks"], d, today)
    if pv["late"] and not body.get("force"):
        return {"ok": False, "confirm": True, "late": pv["late"], "late_tasks": pv["late_tasks"], "message": pv["message"], "preview": pv}
    now, me = _now(), user["username"]
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        lid = con.execute("""INSERT INTO launches(name,d,status,lead_user,roles,note,rev,created,created_by,updated,updated_by)
                             VALUES(?,?,'run',?,?,?,0,?,?,?,?)""",
                          (name, d.isoformat(), lead, json.dumps({k: v for k, v in roles.items() if v}, ensure_ascii=False), note, now, me, now, me)).lastrowid
        for i, p in enumerate(prods):
            con.execute("INSERT INTO launch_products(launch_id,name,code,note,position,removed,created,created_by) VALUES(?,?,?,?,?,0,?,?)",
                        (lid, p["name"], p["code"], p["note"], i, now, me))
        ids, old = {}, {id(t) for t in _late_at(F["tasks"], d, today)}
        for i, t in enumerate(F["tasks"]):
            owner = roles.get(t["role"]) if t["kind"] != "ms" else None
            told = f"old:{(d + timedelta(days=t['off'])).isoformat()}" if id(t) in old else None     # hạn đã qua lúc tạo: hiện trễ, không nhắc trễ
            ids[t["code"]] = con.execute("""INSERT INTO launch_tasks(launch_id,code,kind,ms,start,off,role,owner_user,text,note,deps,need,status,told,
                                            position,removed,updated,updated_by) VALUES(?,?,?,?,?,?,?,?,?,'','[]',?,'todo',?,?,0,?,?)""",
                                         (lid, t["code"], t["kind"], t["ms"], t["start"], t["off"], t["role"] or "", owner, t["text"],
                                          json.dumps(t["need"]), told, i, now, me)).lastrowid
        for t in F["tasks"]:
            if t["deps"]:
                con.execute("UPDATE launch_tasks SET deps=? WHERE id=?", (json.dumps([ids[c] for c in t["deps"] if c in ids]), ids[t["code"]]))
        _log(con, lid, user, "create", f"Tạo lần ra mắt “{name}”, ngày ra mắt {_dmy(d)}, {len(prods)} sản phẩm"
             + (f" ({pv['late']} việc có hạn đã qua lúc tạo — hiện trễ, CRM không nhắc)" if pv["late"] else ""))
        L, tasks, mem = _get(con, lid, user)
        V, over = _views(L, tasks, today, _names(con), _role_names(con)), _day_over()
        msgs = _assign_msgs(L, V, me, today, day_over=over)
        rn, marks = _remind_now(L, tasks, V, over)            # tạo sau 20h mà có mốc nhắc đúng hôm nay: vòng nhắc không gửi nữa → báo luôn
        con.executemany("UPDATE launch_tasks SET told=? WHERE id=?", marks)
        msgs += [(u, x, _link(lid, tid)) for u, x, tid in rn if u != me]
    _live(request, mem, user, lid)
    _tell(_merge(msgs), user)
    return {"ok": True, "id": lid}


def _keep_told(told):
    """Đổi người phụ trách: người mới nhận lại nhắc sắp tới hạn / hôm nay / mốc nhắc; giữ dấu "không nhắc trễ" (old:) và dấu đã nhắc trễ
    (late:<hạn>:<ngày>) — hôm nay đã nhắc trễ (kèm người điều phối + BGĐ) thì không nhắc lần hai trong ngày; người mới đã có chuông giao việc
    ghi "đã trễ hạn"."""
    s = str(told or "")
    return told if s.startswith(("old:", "late:")) else None


def _move_late(told, old_due, new_due, today):
    """Hạn đổi (sửa hạn việc / đổi ngày D) mà việc vẫn trễ: hôm nay đã nhắc trễ thì dời dấu sang hạn mới (khỏi nhắc lần hai trong ngày)."""
    if told == f"late:{old_due.isoformat()}:{today.isoformat()}" and new_due < today:
        return f"late:{new_due.isoformat()}:{today.isoformat()}"
    return None


@router.post("/{lid:int}")
def edit(lid: int, body: dict, request: Request, user=Depends(current_user)):
    """Sửa đầu lần ra mắt: {rev, name?, d?, lead_user?, roles?: {mã vai: tài khoản}, note?, force?}. Rev cũ → 409.
    Đổi ngày D: mọi hạn dời theo (việc xong giữ nguyên), ghi nhật ký, báo người phụ trách việc chưa xong + người điều phối.
    Ngày mới làm việc chưa làm TRỞ THÀNH trễ (hạn cũ chưa qua, hạn mới đã qua) mà chưa force → 200 {ok: false, confirm: true, late, late_tasks,
    message} (không ghi gì); force → các việc đó told "old:<hạn mới>" (hiện trễ, CRM không nhắc trễ). Việc ĐÃ TRỄ từ trước vẫn nhắc trễ như cũ
    (kèm người điều phối + BGĐ: dời ngày D không tắt cảnh báo lên Sếp); việc vốn "không nhắc trễ" vẫn không nhắc.
    Đổi tài khoản một vai: việc chưa xong của vai đó đang là người cũ (hoặc chưa giao ai) chuyển sang người mới, báo người mới. Vai Kinh doanh
    đổi người mà người điều phối đang là người cũ → người điều phối đổi theo. Vai Ban giám đốc (nhận cảnh báo trễ) chỉ launch_edit đổi được."""
    name = _text(body.get("name"), "tên lần ra mắt", 120, True) if "name" in body else None
    d = _date(body.get("d")) if "d" in body else None
    note = _para(body.get("note"), "ghi chú", 2000) if "note" in body else None
    lead = _account(body.get("lead_user")) if "lead_user" in body else ...
    new_roles = {c: _account(u) for c, u in body["roles"].items() if isinstance(c, str)} if isinstance(body.get("roles"), dict) else None
    today, me, msgs = _today(), user["username"], []
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem0 = _get(con, lid, user, manage=True)
        if body.get("rev") != L["rev"]:
            _bad("Lần ra mắt vừa có người khác sửa. Tải lại rồi sửa tiếp", 409)
        N, RN = _names(con), _role_names(con)
        old_d, roles, changed, old_lead = date.fromisoformat(L["d"]), _roles_map(L), [], _lead(L)
        if new_roles is not None and BOSS_ROLE in new_roles and new_roles[BOSS_ROLE] != roles.get(BOSS_ROLE) and not can(user, "launch_edit"):
            _bad(f"Vai {RN.get(BOSS_ROLE, BOSS_ROLE)} nhận cảnh báo việc trễ: chỉ người có quyền “Ra mắt sản phẩm: tạo / sửa” đổi được", 403)
        date_changed = d is not None and d != old_d
        quiet, keep = _date_quiet(tasks, old_d, d, today) if date_changed else ([], [])
        if quiet and not body.get("force"):
            return {"ok": False, "confirm": True, "late": len(quiet), "late_tasks": [_short(t["text"], 80) for t in quiet[:10]],
                    "message": _late_msg(len(quiet), "đổi ngày")}
        if name is not None and name != L["name"]:
            changed.append(f"đổi tên “{L['name']}” → “{name}”")
            L["name"] = name
        if lead is not ...:
            L["lead_user"] = lead
        if note is not None:
            L["note"] = note
        moved = {}
        if new_roles is not None:
            for code, u in new_roles.items():
                if code not in RN and code not in roles:
                    continue
                old = roles.get(code)
                if (u or None) == old:
                    continue
                changed.append(f"vai {RN.get(code, code)}: {N.get(old, old or 'chưa có')} → {N.get(u, u or 'chưa có')}")
                roles = {**roles, code: u} if u else {k: v for k, v in roles.items() if k != code}
                if code == LEAD_ROLE and lead is ... and old and L["lead_user"] == old:
                    L["lead_user"] = u                 # người điều phối đang là người của vai Kinh doanh → đổi theo vai
                for t in tasks:
                    if t["role"] == code and t["kind"] != "ms" and t["status"] == "todo" and t["owner_user"] in (old, None):
                        t["owner_user"], t["told"] = u, _keep_told(t.get("told"))
                        moved[t["id"]] = u
                        con.execute("UPDATE launch_tasks SET owner_user=?, told=?, updated=?, updated_by=? WHERE id=?", (u, t["told"], _now(), me, t["id"]))
            L["roles"] = json.dumps(roles, ensure_ascii=False)
        new_lead = _lead(L)
        if new_lead != old_lead:
            changed.append(f"người điều phối: {N.get(old_lead, old_lead or 'chưa có')} → {N.get(new_lead, new_lead or 'chưa có')}")
        if date_changed:
            _log(con, lid, user, "date", f"Đổi ngày ra mắt {_dmy(old_d)} → {_dmy(d)}: mọi hạn dời theo {(d - old_d).days:+d} ngày (việc đã xong giữ nguyên)"
                 + (f"; {len(quiet)} việc có hạn đã qua — hiện trễ, CRM không nhắc" if quiet else "")
                 + (f"; {len(keep)} việc đã trễ từ trước vẫn nhắc trễ" if keep else ""))
            L["d"] = d.isoformat()
            marks = [(f"old:{(d + timedelta(days=t['off'])).isoformat()}", t) for t in quiet]
            marks += [(m, t) for t in keep if (m := _move_late(t.get("told"), old_d + timedelta(days=t["off"]), d + timedelta(days=t["off"]), today))]
            for m, t in marks:
                t["told"] = m
            con.executemany("UPDATE launch_tasks SET told=? WHERE id=?", [(m, t["id"]) for m, t in marks])
        if changed:
            _log(con, lid, user, "edit", "Sửa lần ra mắt: " + "; ".join(changed))
        V = _views(L, tasks, today, N, RN)
        if date_changed:
            rn, rmarks = _remind_now(L, tasks, V, _day_over())          # mốc nhắc dời đúng vào hôm nay khi vòng nhắc đã hết giờ: báo luôn
            con.executemany("UPDATE launch_tasks SET told=? WHERE id=?", rmarks)
            to = {}
            for v in V:
                if v["kind"] == "task" and v["status"] == "todo" and v["owner_user"] and v["id"] not in moved:
                    to.setdefault(v["owner_user"], []).append(v)
            if new_lead:
                to.setdefault(new_lead, [])
            for u, X in to.items():
                if u == me:
                    continue
                X.sort(key=lambda v: (v["off"], v["id"]))
                mine = (f" Việc của bạn gần nhất: “{_short(X[0]['text'], 70)}”, hạn {X[0]['due_dm']}" + (f" (và {len(X) - 1} việc nữa)" if len(X) > 1 else "")) if X else ""
                msgs.append((u, f"Lần ra mắt “{_short(L['name'], 60)}” đổi ngày ra mắt {_dmy(old_d)} → {_dmy(d)}: hạn mọi việc dời theo.{mine}", _link(lid)))
            msgs += [(u, x, _link(lid, tid)) for u, x, tid in rn if u != me]
        if new_lead != old_lead and new_lead and new_lead != me:
            msgs.append((new_lead, f"Bạn là người điều phối lần ra mắt “{_short(L['name'], 60)}” (ra mắt {_dmy(date.fromisoformat(L['d']))}, {_who(user)} giao):"
                                   " theo dõi việc trễ, giao việc chưa có người, sửa lần ra mắt", _link(lid)))
        if moved:
            msgs += _assign_msgs(L, V, me, today, only=set(moved))
        con.execute("UPDATE launches SET name=?, d=?, lead_user=?, roles=?, note=?, rev=rev+1, updated=?, updated_by=? WHERE id=?",
                    (L["name"], L["d"], L["lead_user"], L["roles"], L["note"], _now(), me, lid))
        mem = _members(L, tasks) | mem0
    _live(request, mem, user, lid)
    _tell(_merge(msgs), user)
    return {"ok": True, "rev": L["rev"] + 1}


@router.post("/{lid:int}/status")
def set_status(lid: int, body: dict, request: Request, user=Depends(current_user)):
    """{status: run | done | stop} — Đang chạy / Đã ra mắt / Dừng (hai trạng thái sau thôi nhắc việc)."""
    st = body.get("status")
    if not isinstance(st, str) or st not in STATUS:
        _bad("Chọn trạng thái: Đang chạy, Đã ra mắt hoặc Dừng")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user, manage=True)
        if st != L["status"]:
            con.execute("UPDATE launches SET status=?, rev=rev+1, updated=?, updated_by=? WHERE id=?", (st, _now(), user["username"], lid))
            _log(con, lid, user, "status", f"Chuyển trạng thái: {STATUS.get(L['status'], L['status'])} → {STATUS[st]}")
    _live(request, mem, user, lid)
    return {"ok": True}


@router.post("/{lid:int}/delete")
def delete(lid: int, request: Request, user=Depends(current_user)):
    """Xoá hẳn một lần ra mắt (tạo nhầm) — chỉ quản trị. Muốn thôi làm thì chuyển Dừng. Tệp trên ổ đĩa giữ nguyên."""
    if not is_admin(user):
        _bad("Chỉ quản trị xoá được lần ra mắt (muốn thôi làm thì chuyển sang Dừng)", 403)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user)
        for t in ("launch_tasks", "launch_products", "launch_files", "launch_log"):
            con.execute(f"DELETE FROM {t} WHERE launch_id=?", (lid,))
        con.execute("DELETE FROM launches WHERE id=?", (lid,))
    log.info("xoá lần ra mắt %s “%s” (%s)", lid, L["name"], user["username"])
    _live(request, mem, user, lid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Sản phẩm
# ---------------------------------------------------------------------------
@router.post("/{lid:int}/product")
def product_save(lid: int, body: dict, request: Request, user=Depends(current_user)):
    """{id?, name, code?, note?} thêm (không id) / sửa sản phẩm — người sửa được lần ra mắt."""
    name = _text(body.get("name"), "tên sản phẩm", 120, True)
    code, note = _text(body.get("code"), "mã sản phẩm", 40), _para(body.get("note"), "ghi chú sản phẩm", 1000)
    pid = _id(body.get("id"))
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user, manage=True)
        P = _prods(con, lid)
        if any(p["name"].casefold() == name.casefold() and p["id"] != pid for p in P):
            _bad("Đã có sản phẩm tên này")
        if pid:
            p = next((x for x in P if x["id"] == pid), None)
            if not p:
                _bad("Không tìm thấy sản phẩm này (có thể đã bị xoá). Tải lại để xem", 404)
            con.execute("UPDATE launch_products SET name=?, code=?, note=? WHERE id=?", (name, code, note, pid))
            if (p["name"], p["code"] or "") != (name, code):
                _log(con, lid, user, "product", f"Sửa sản phẩm “{p['name']}” → “{name}”" + (f" (mã {code})" if code else ""))
        else:
            if len(P) >= MAX_PRODUCTS:
                _bad(f"Tối đa {MAX_PRODUCTS} sản phẩm mỗi lần ra mắt")
            pid = con.execute("INSERT INTO launch_products(launch_id,name,code,note,position,removed,created,created_by) VALUES(?,?,?,?,?,0,?,?)",
                              (lid, name, code, note, max([p["position"] or 0 for p in P] + [-1]) + 1, _now(), user["username"])).lastrowid
            _log(con, lid, user, "product", f"Thêm sản phẩm “{name}”" + (f" (mã {code})" if code else ""))
    _live(request, mem, user, lid)
    return {"ok": True, "id": pid}


@router.post("/{lid:int}/product/{pid:int}/delete")
def product_delete(lid: int, pid: int, request: Request, user=Depends(current_user)):
    """Bỏ sản phẩm khỏi lần ra mắt (xoá mềm; tệp của sản phẩm đó thôi hiện)."""
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user, manage=True)
        p = next((x for x in _prods(con, lid) if x["id"] == pid), None)
        if not p:
            _bad("Không tìm thấy sản phẩm này (có thể đã bị xoá). Tải lại để xem", 404)
        con.execute("UPDATE launch_products SET removed=1 WHERE id=?", (pid,))
        _log(con, lid, user, "product", f"Bỏ sản phẩm “{p['name']}”")
    _live(request, mem, user, lid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Việc
# ---------------------------------------------------------------------------
@router.post("/{lid:int}/task")
def task_save(lid: int, body: dict, request: Request, user=Depends(current_user)):
    """Thêm việc riêng (không id) / sửa việc (id) — người sửa được lần ra mắt. Chỉ đổi trường có trong body:
    text, kind (chỉ khi thêm: task | remind | ms), ms, start, off, role, owner_user, deps (id việc cùng lần), need (loại tệp), note.
    Đổi người phụ trách → báo người mới (trừ chính mình), nhắc hạn lại từ đầu."""
    tid = _id(body.get("id"))
    owner = _account(body.get("owner_user")) if "owner_user" in body else ...
    today, me, msgs = _today(), user["username"], []
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user, manage=True)
        N, RN = _names(con), _role_names(con)
        if tid:
            t = dict(_task(tasks, tid))
            kind = t["kind"]
        else:
            kind = body.get("kind") or "task"
            if not isinstance(kind, str) or kind not in KINDS:
                _bad("Chọn loại cho việc (việc / mốc nhắc / mốc)")
            if len(tasks) >= MAX_TASKS:
                _bad(f"Tối đa {MAX_TASKS} việc mỗi lần ra mắt")
            t = {"id": None, "kind": kind, "text": "", "ms": None, "start": None, "off": None, "role": "", "owner_user": None, "deps": "[]",
                 "need": "[]", "note": "", "status": "todo"}
        old = dict(t)
        if "text" in body or not tid:
            t["text"] = _text(body.get("text"), "nội dung việc", 300, True)
        if "off" in body or not tid:
            t["off"] = _int(body.get("off"), "hạn")
        if "ms" in body or not tid:
            t["ms"] = _int(body.get("ms"), "mốc", null=True)
            if t["ms"] is None:
                t["ms"] = t["off"]
        if kind == "task" and ("start" in body or not tid):
            t["start"] = _int(body.get("start"), "ngày bắt đầu", null=True)
        if t["start"] is not None and t["start"] > t["off"]:
            if "start" in body:
                _bad("Ngày bắt đầu phải trước hoặc trùng hạn")
            t["start"] = t["off"]                    # chỉ dời hạn sớm hơn ngày bắt đầu: bắt đầu dời theo
        if kind != "ms" and ("role" in body or not tid):
            t["role"] = str(body.get("role") or "").strip().upper()
            if t["role"] not in RN and t["role"] not in _roles_map(L):
                _bad("Chọn vai phụ trách")
        if kind != "ms" and owner is not ...:
            t["owner_user"] = owner
        elif kind != "ms" and not tid:
            t["owner_user"] = _roles_map(L).get(t["role"])
        if kind == "task" and "deps" in body:
            ok = {x["id"] for x in tasks if x["kind"] == "task"}
            ids = []
            for x in body.get("deps") if isinstance(body.get("deps"), list) else []:
                x = _id(x)
                if x in ok and x != tid and x not in ids:
                    ids.append(x)
            graph = {x["id"]: [i for i in _loads(x["deps"], []) if i in ok] for x in tasks if x["kind"] == "task"}
            graph[tid or 0] = ids
            _no_cycle(graph, lambda k: next((x["text"] for x in tasks if x["id"] == k), t["text"]))
            t["deps"] = json.dumps(ids)
        if kind == "task" and "need" in body:
            t["need"] = json.dumps(_need_of(body.get("need")))
        if "note" in body:
            t["note"] = _para(body.get("note"), "ghi chú", 2000)
        now = _now()
        if not tid:
            codes = {x["code"] for x in tasks}
            n = len(tasks) + 1
            while f"x{n}" in codes:
                n += 1
            pos = max([x["position"] or 0 for x in tasks] + [-1]) + 1
            tid = con.execute("""INSERT INTO launch_tasks(launch_id,code,kind,ms,start,off,role,owner_user,text,note,deps,need,status,position,removed,
                                 updated,updated_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'todo',?,0,?,?)""",
                              (lid, f"x{n}", kind, t["ms"], t["start"], t["off"], t["role"], t["owner_user"], t["text"], t["note"], t["deps"], t["need"],
                               pos, now, me)).lastrowid
            _log(con, lid, user, "task", f"Thêm {KINDS[kind].lower()} “{_short(t['text'], 100)}” ({_label(t['off'])})", tid)
        else:
            told, d0 = old.get("told"), date.fromisoformat(L["d"])
            if old["off"] != t["off"]:
                # hạn mới: nhắc bình thường theo hạn mới (kể cả việc "không nhắc trễ" lúc tạo); hôm nay đã nhắc trễ mà vẫn trễ thì không nhắc lần hai
                told = _move_late(told, d0 + timedelta(days=old["off"]), d0 + timedelta(days=t["off"]), today)
            elif old["owner_user"] != t["owner_user"]:
                told = _keep_told(told)              # người mới: nhắc sắp tới hạn / mốc nhắc lại từ đầu; dấu trễ / "không nhắc trễ" giữ nguyên
            t["told"] = told
            con.execute("""UPDATE launch_tasks SET text=?, ms=?, start=?, off=?, role=?, owner_user=?, deps=?, need=?, note=?, told=?, updated=?,
                           updated_by=? WHERE id=?""",
                        (t["text"], t["ms"], t["start"], t["off"], t["role"], t["owner_user"], t["deps"], t["need"], t["note"], told, now, me, tid))
            what = []
            if old["owner_user"] != t["owner_user"]:
                what.append(f"người phụ trách {N.get(old['owner_user'], old['owner_user'] or 'chưa giao ai')} → {N.get(t['owner_user'], t['owner_user'] or 'chưa giao ai')}")
            if old["off"] != t["off"]:
                d0 = date.fromisoformat(L["d"])
                what.append(f"hạn {_label(old['off'])} ({_dm(d0 + timedelta(days=old['off']))}) → {_label(t['off'])} ({_dm(d0 + timedelta(days=t['off']))})")
            if (old["text"], old["ms"], old["start"], old["role"], old["deps"], old["need"]) != (t["text"], t["ms"], t["start"], t["role"], t["deps"], t["need"]):
                what.append("sửa nội dung / mốc / vai / việc chờ / tệp cần nộp")
            if old["note"] != t["note"]:
                what.append("ghi chú")
            if what:
                _log(con, lid, user, "task", f"Sửa “{_short(t['text'], 100)}”: " + "; ".join(what), tid)
        tasks = [dict(x) for x in con.execute("SELECT * FROM launch_tasks WHERE launch_id=? AND removed=0 ORDER BY position, id", (lid,))]
        V = _views(L, tasks, today, N, RN)
        if kind == "task" and t["owner_user"] and t["owner_user"] != old["owner_user"]:
            msgs = _assign_msgs(L, V, me, today, only={tid})
        if kind == "remind":                         # mốc nhắc đặt / dời đúng vào hôm nay sau 20h: vòng nhắc không gửi nữa → báo luôn
            rn, marks = _remind_now(L, [x for x in tasks if x["id"] == tid], V, _day_over())
            con.executemany("UPDATE launch_tasks SET told=? WHERE id=?", marks)
            msgs += [(u, x, _link(lid, i)) for u, x, i in rn if u != me]
        mem = mem | _members(L, tasks)
    _live(request, mem, user, lid, tid)
    _tell(msgs, user)
    return {"ok": True, "id": tid}


def _opt(body):
    return body if isinstance(body, dict) else {}


@router.post("/{lid:int}/task/{tid:int}/done")
def task_done(lid: int, tid: int, request: Request, body: dict | None = None, user=Depends(current_user)):
    """Đánh xong việc — người phụ trách hoặc người sửa được lần ra mắt. Còn việc trước chưa xong / thiếu tệp bắt buộc mà chưa force
    → 200 {ok: false, confirm: true, message: "Còn thiếu: … — vẫn đánh xong?", missing, waiting}. Xong → chuông bàn giao."""
    body = _opt(body)
    today, me = _today(), user["username"]
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user)
        t = _task(tasks, tid)
        if t["kind"] != "task":
            _bad("Mốc không cần đánh xong")
        if not (manager(user, L) or t["owner_user"] == me):
            _bad("Chỉ người phụ trách việc này hoặc người điều phối đánh xong được", 403)
        if t["status"] != "todo":
            _bad("Việc này đã xong" if t["status"] == "done" else "Việc này đã bỏ qua — mở lại trước", 409)
        N, RN = _names(con), _role_names(con)
        v = next(x for x in _views(L, tasks, today, N, RN) if x["id"] == tid)
        prods = _prods(con, lid)
        missing = _missing(_loads(t["need"], []), prods, _have(prods, _files(con, lid)))
        if (missing or v["wait_on"]) and not body.get("force"):
            parts = (["Còn thiếu: " + _miss_text(missing)] if missing else []) + \
                    (["Việc trước chưa xong: " + "; ".join(f"“{_short(w['text'], 60)}” của {w['owner_name'] or 'chưa giao ai'}" for w in v["wait_on"])] if v["wait_on"] else [])
            return {"ok": False, "confirm": True, "message": ". ".join(parts) + " — vẫn đánh xong?", "missing": missing, "waiting": v["wait_on"]}
        now = _now()
        con.execute("UPDATE launch_tasks SET status='done', done_at=?, done_by=?, updated=?, updated_by=? WHERE id=?", (now, me, now, me, tid))
        extra = ([f"còn thiếu tệp: {_miss_text(missing)}"] if missing else []) + \
                ([f"khi việc trước chưa xong: {'; '.join(_short(w['text'], 60) for w in v['wait_on'])}"] if v["wait_on"] else [])
        _log(con, lid, user, "done", f"Đánh xong “{_short(t['text'], 100)}”" + (" (" + "; ".join(extra) + ")" if extra else ""), tid)
        msgs = _handoff(con, L, t, user, N, "done", missing)
    _live(request, mem, user, lid, tid)
    _tell(msgs, user)
    return {"ok": True}


@router.post("/{lid:int}/task/{tid:int}/reopen")
def task_reopen(lid: int, tid: int, request: Request, user=Depends(current_user)):
    """Mở lại việc đã xong (người phụ trách / người sửa được lần ra mắt) hoặc đã bỏ qua (chỉ người sửa được lần ra mắt).
    Việc sau đã được bàn giao (tới lượt) nay phải chờ lại → báo người phụ trách việc sau."""
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user)
        t = _task(tasks, tid)
        if t["kind"] != "task" or t["status"] == "todo":
            _bad("Việc này đang chưa làm", 409)
        if not (manager(user, L) or t["status"] == "done" and t["owner_user"] == user["username"]):
            _bad("Chỉ người phụ trách việc này hoặc người điều phối mở lại được" if t["status"] == "done" else "Chỉ người điều phối mở lại được việc đã bỏ qua", 403)
        msgs = _reopen_msgs(L, tasks, t, user)        # tính trên trạng thái trước khi mở lại
        con.execute("UPDATE launch_tasks SET status='todo', done_at=NULL, done_by=NULL, updated=?, updated_by=? WHERE id=?", (_now(), user["username"], tid))
        _log(con, lid, user, "reopen", f"Mở lại “{_short(t['text'], 100)}”", tid)
    _live(request, mem, user, lid, tid)
    _tell(msgs, user)
    return {"ok": True}


@router.post("/{lid:int}/task/{tid:int}/skip")
def task_skip(lid: int, tid: int, request: Request, body: dict | None = None, user=Depends(current_user)):
    """Bỏ qua việc không cần làm ở lần này ({reason?}) — người sửa được lần ra mắt. Việc đang chờ nó được bàn giao như khi xong."""
    reason = _text(_opt(body).get("reason"), "lý do", 300)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user, manage=True)
        t = _task(tasks, tid)
        if t["kind"] != "task":
            _bad("Mốc không cần bỏ qua")
        if t["status"] != "todo":
            _bad("Việc này đã xong hoặc đã bỏ qua", 409)
        now = _now()
        con.execute("UPDATE launch_tasks SET status='skip', done_at=?, done_by=?, updated=?, updated_by=? WHERE id=?", (now, user["username"], now, user["username"], tid))
        _log(con, lid, user, "skip", f"Bỏ qua “{_short(t['text'], 100)}”" + (f": {reason}" if reason else ""), tid)
        msgs = _handoff(con, L, t, user, _names(con), "skip")
    _live(request, mem, user, lid, tid)
    _tell(msgs, user)
    return {"ok": True}


@router.post("/{lid:int}/task/{tid:int}/note")
def task_note(lid: int, tid: int, body: dict, request: Request, user=Depends(current_user)):
    """{note} ghi chú của việc — người phụ trách hoặc người sửa được lần ra mắt."""
    note = _para(body.get("note"), "ghi chú", 2000)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user)
        t = _task(tasks, tid)
        if not (manager(user, L) or t["owner_user"] == user["username"]):
            _bad("Chỉ người phụ trách việc này hoặc người điều phối sửa ghi chú được", 403)
        if note != (t["note"] or ""):
            con.execute("UPDATE launch_tasks SET note=?, updated=?, updated_by=? WHERE id=?", (note, _now(), user["username"], tid))
            _log(con, lid, user, "note", f"Ghi chú “{_short(t['text'], 80)}”: {_short(note, 300) or '(xoá ghi chú)'}", tid)
    _live(request, mem, user, lid, tid)
    return {"ok": True}


@router.post("/{lid:int}/task/{tid:int}/delete")
def task_delete(lid: int, tid: int, request: Request, user=Depends(current_user)):
    """Bỏ việc khỏi lần ra mắt này (xoá mềm) — người sửa được lần ra mắt. Việc đang chờ nó thôi phải chờ: báo người phụ trách việc đó
    như khi bàn giao (việc bị bỏ đang chưa làm; việc đã xong / bỏ qua thì việc sau đã được báo từ trước)."""
    msgs = []
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user, manage=True)
        t = _task(tasks, tid)
        con.execute("UPDATE launch_tasks SET removed=1, updated=?, updated_by=? WHERE id=?", (_now(), user["username"], tid))
        _log(con, lid, user, "task", f"Bỏ {KINDS.get(t['kind'], 'việc').lower()} “{_short(t['text'], 100)}”", tid)
        if t["kind"] == "task" and t["status"] == "todo":
            msgs = _handoff(con, L, t, user, _names(con), "gone")
    _live(request, mem, user, lid)
    _tell(msgs, user)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Trao đổi
# ---------------------------------------------------------------------------
@router.post("/{lid:int}/comment")
def comment(lid: int, body: dict, request: Request, user=Depends(current_user)):
    """{text, task_id?} — ai xem được lần ra mắt đều trao đổi được. Báo người phụ trách việc + người điều phối (trừ người viết)."""
    text = _para(body.get("text"), "nội dung trao đổi", 2000)
    if not text:
        _bad("Nhập nội dung trao đổi")
    tid = _id(body.get("task_id"))
    me, msgs = user["username"], []
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user)
        t = _task(tasks, tid) if tid else None
        cid = con.execute("INSERT INTO launch_log(launch_id,task_id,kind,content,username,author,at) VALUES(?,?,'comment',?,?,?,?)",
                          (lid, tid if t else None, text, me, _who(user), _now())).lastrowid
        for u in dict.fromkeys(x for x in ((t or {}).get("owner_user"), _lead(L)) if x and x != me):
            where = f"ở việc “{_short(t['text'], 60)}” " if t else ""
            msgs.append((u, f"{_who(user)} trao đổi {where}(ra mắt “{_short(L['name'], 50)}”): {_short(text, 200)}", _link(lid, t["id"] if t else None)))
    _live(request, mem, user, lid, tid if t else None)
    _tell(msgs, user)
    return {"ok": True, "id": cid}


@router.post("/{lid:int}/comment/{cid:int}/delete")
def comment_delete(lid: int, cid: int, request: Request, user=Depends(current_user)):
    """Xoá lời trao đổi của chính mình (quản trị xoá được mọi lời). Xoá mềm: lời đó thôi hiện (kind 'comment_del', vẫn lưu trong DB để tra
    lại khi cần), nhật ký ghi một dòng "đã xoá trao đổi" — không mất dấu ai nói gì về việc trễ."""
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user)
        c = con.execute("SELECT * FROM launch_log WHERE id=? AND launch_id=? AND kind='comment'", (cid, lid)).fetchone()
        if not c:
            _bad("Không tìm thấy lời trao đổi này. Tải lại để xem", 404)
        if c["username"] != user["username"] and not is_admin(user):
            _bad("Chỉ người viết xoá được lời trao đổi này", 403)
        con.execute("UPDATE launch_log SET kind='comment_del' WHERE id=?", (cid,))
        t = next((x for x in tasks if x["id"] == c["task_id"]), None)
        at = str(c["at"] or "")
        whose = "của mình" if c["username"] == user["username"] else f"của {c['author'] or c['username'] or ''}"
        _log(con, lid, user, "uncomment", f"Xoá một lời trao đổi {whose}" + (f" (viết lúc {at[11:16]} {at[8:10]}/{at[5:7]})" if len(at) >= 16 else "")
             + (f" ở việc “{_short(t['text'], 80)}”" if t else ""), c["task_id"])
    _live(request, mem, user, lid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Tệp
# ---------------------------------------------------------------------------
def _fname(v, ext=""):
    """Tên tệp gốc: chỉ phần tên (bỏ đường dẫn), bỏ ký tự điều khiển / nháy kép, tối đa 150 ký tự (giữ đuôi).
    ext (đuôi đúng với nội dung đã kiểm): đuôi tên tệp khác thì thay bằng ext — tải về không thành tệp chạy được (vd ảnh PNG đặt tên .bat)."""
    s = re.sub(r"[\x00-\x1f\x7f\"\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", re.split(r"[\\/]", str(v or ""))[-1]).strip().rstrip(". ")
    if ext and s:
        stem, dot, e = s.rpartition(".")
        if not dot or not stem.strip():
            stem = s
        if not dot or e.lower() not in ({ext, "jpeg"} if ext == "jpg" else {ext}):
            s = f"{stem}.{ext}"
    if len(s) > 150:
        stem, dot, e = s.rpartition(".")
        s = stem[:149 - len(e)] + "." + e if dot and 0 < len(e) <= 10 else s[:150]
    return s


def _disp(kind, name):
    """inline / attachment kèm tên gốc: filename= (bỏ dấu, cho trình duyệt cũ) và filename*= (UTF-8, giữ tên tiếng Việt)."""
    name = name or "tep"
    a = unicodedata.normalize("NFKD", name.replace("đ", "d").replace("Đ", "D")).encode("ascii", "ignore").decode()
    a = re.sub(r"[^A-Za-z0-9._() -]", "_", a).strip() or "tep"
    return f"{kind}; filename=\"{a}\"; filename*=UTF-8''{quote(name, safe='')}"


def _url(v):
    u = str(v or "").strip()
    if len(u) > 2000 or not re.fullmatch(r"https://[^\s<>\"']+", u, re.I) or not urlparse(u).hostname:
        _bad("Link phải bắt đầu bằng https:// (vd link Google Drive)")
    return u


def _ext_of(b):
    """Đuôi tệp theo loại trình duyệt gửi (mime), không rõ thì theo đuôi tên tệp."""
    m = str(b.get("mime") or "").strip().lower()
    if m in EXT:
        return EXT[m]
    e = str(b.get("name") or "").rsplit(".", 1)[-1].lower() if "." in str(b.get("name") or "") else ""
    e = "jpg" if e == "jpeg" else e
    if e in MIME and m in ("", "application/octet-stream", "application/zip", "application/x-zip-compressed"):
        return e
    _bad(f"Chỉ nhận {TYPES_TXT}. Tệp khác hoặc lớn hơn 10 MB (file thiết kế .ai / .psd…): tải lên Drive rồi dán link")


def _office(data, ext):
    """Excel / Word thật là gói zip có [Content_Types].xml và thư mục xl/ hoặc word/ (không giải nén, chỉ đọc mục lục)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
    except Exception:          # noqa: BLE001 — tệp hỏng / không phải zip
        return False
    return "[Content_Types].xml" in names and any(n.startswith("xl/" if ext == "xlsx" else "word/") for n in names)


def _decode(b):
    ext = _ext_of(b)
    raw = str(b.get("data") or "")
    if raw.startswith("data:") and "base64," in raw[:200]:
        raw = raw.split("base64,", 1)[1]
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception:          # noqa: BLE001
        _bad("Tệp tải lên không hợp lệ")
    if not data:
        _bad("Tệp trống")
    if len(data) > MAX_BYTES:
        _bad("Tệp lớn hơn 10 MB — tải lên Drive rồi dán link")
    if not data.startswith(MAGIC[ext]) or ext == "webp" and data[8:12] != b"WEBP" or ext in ("xlsx", "docx") and not _office(data, ext):
        _bad("Nội dung tệp không đúng với loại tệp")
    return ext, data


def _store(data, ext, name, owner):
    """Lưu tệp: Postgres crm_files (khi có sao lưu, bản thử không ghi) + ổ đĩa files.DIR (sao lưu VPS gồm thư mục này). Trả mã tệp."""
    fid = f"lc.{secrets.token_urlsafe(18)}.{ext}"
    if backup.can_write():
        import psycopg2
        con = files._pg()
        try:
            con.cursor().execute("INSERT INTO crm_files(id,mime,bytes,name,owner,data) VALUES(%s,%s,%s,%s,%s,%s)",
                                 (fid, MIME[ext], len(data), name, owner, psycopg2.Binary(data)))
            con.commit()
        finally:
            con.close()
    files.DIR.mkdir(parents=True, exist_ok=True)
    (files.DIR / fid).write_bytes(data)
    return fid


def _load(fid):
    if not _FID.fullmatch(fid or ""):
        return None
    p = files.DIR / fid
    if p.exists():
        return p.read_bytes()
    if backup.enabled():
        con = files._pg()
        try:
            cur = con.cursor()
            cur.execute("SELECT data FROM crm_files WHERE id=%s", (fid,))
            row = cur.fetchone()
        finally:
            con.close()
        if row:
            data = bytes(row[0])
            try:
                files.DIR.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            except OSError:
                pass
            return data
    return None


def _file_add(lid, b, user):
    kind = b.get("kind") or "khac"
    if not isinstance(kind, str) or kind not in FILE_KINDS:
        _bad("Chọn loại tệp")
    pid, tid = _id(b.get("product_id")), _id(b.get("task_id"))
    me = user["username"]
    with db.cursor() as con:                       # kiểm quyền trước (chỉ đọc), ghi tệp xong mới mở giao dịch ghi
        L, tasks, mem = _get(con, lid, user)
        if pid and not any(p["id"] == pid for p in _prods(con, lid)):
            _bad("Không tìm thấy sản phẩm này (có thể đã bị xoá). Tải lại để xem", 404)
        t = _task(tasks, tid) if tid else None
        if not (manager(user, L) or t is not None and t["owner_user"] == me
                or t is None and any(x["owner_user"] == me and kind in _loads(x["need"], []) for x in tasks)):
            _bad("Chỉ người phụ trách việc cần tệp này hoặc người điều phối nộp tệp được", 403)
        if con.execute("SELECT COUNT(*) n FROM launch_files WHERE launch_id=? AND removed=0", (lid,)).fetchone()["n"] >= MAX_FILES:
            _bad(f"Mỗi lần ra mắt tối đa {MAX_FILES} tệp")
        used = con.execute("SELECT COALESCE(SUM(bytes),0) n FROM launch_files WHERE launch_id=? AND file_id IS NOT NULL", (lid,)).fetchone()["n"]
    if b.get("url"):
        url, fid, ext, data = _url(b.get("url")), None, None, b""
        name = _text(b.get("name"), "tên link", 150) or (urlparse(url).hostname or "link")
    else:
        ext, data = _decode(b)
        if used + len(data) > MAX_LAUNCH_BYTES:      # tính cả tệp đã xoá (xoá mềm: vẫn nằm trên ổ đĩa máy chủ)
            gb = MAX_LAUNCH_BYTES / 1024 ** 3
            _bad(f"Lần ra mắt này đã lưu đủ {f'{gb:g} GB' if gb >= 1 else f'{MAX_LAUNCH_BYTES // 1024 ** 2} MB'} tệp trên máy chủ (kể cả tệp đã xoá)."
                 " Tệp mới: tải lên Drive rồi dán link")
        name = _fname(b.get("name"), ext) or f"{FILE_KINDS[kind]}.{ext}"
        url, fid = None, _store(data, ext, name, me)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        if not con.execute("SELECT 1 FROM launches WHERE id=?", (lid,)).fetchone():
            _bad("Không tìm thấy lần ra mắt này (có thể đã bị xoá). Tải lại để xem", 404)
        rid = con.execute("""INSERT INTO launch_files(launch_id,product_id,task_id,kind,file_id,url,name,mime,bytes,by_user,by_name,at,removed)
                             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0)""",
                          (lid, pid, tid, kind, fid, url, name, MIME.get(ext) if ext else None, len(data), me, _who(user), _now())).lastrowid
        p = next((x["name"] for x in _prods(con, lid) if x["id"] == pid), "") if pid else ""
        _log(con, lid, user, "file", f"{'Dán link' if url else 'Nộp tệp'} {FILE_KINDS[kind].lower()}" + (f" — {p}" if p else "") + f": {name}", tid)
    return {"ok": True, "id": rid, "_mem": mem}


@router.post("/{lid:int}/file")
async def file_add(lid: int, request: Request, user=Depends(current_user)):
    """Nộp tệp {kind, product_id?, task_id?, name, mime, data (base64)} hoặc dán link {kind, product_id?, task_id?, url, name?}.
    Người sửa được lần ra mắt; người phụ trách việc đó (task_id) hoặc việc cần loại tệp này."""
    big = "Tệp lớn hơn 10 MB — tải lên Drive rồi dán link"
    cl = request.headers.get("content-length") or ""
    if cl.isdigit() and int(cl) > MAX_BODY:
        _bad(big)
    buf = bytearray()
    async for chunk in request.stream():          # đọc dần, quá cỡ thì dừng (kể cả request không ghi Content-Length)
        buf += chunk
        if len(buf) > MAX_BODY:
            _bad(big)
    try:
        b = json.loads(bytes(buf))
    except ValueError:
        _bad("Dữ liệu không hợp lệ. Tải lại trang rồi thử lại")
    if not isinstance(b, dict):
        _bad("Dữ liệu không hợp lệ. Tải lại trang rồi thử lại")
    res = await run_in_threadpool(_file_add, lid, b, user)        # giải mã / ghi ổ đĩa ở luồng riêng, không chặn máy chủ
    _live(request, res.pop("_mem"), user, lid, _id(b.get("task_id")))
    return res


@router.post("/{lid:int}/file/{fid:int}/remove")
def file_remove(lid: int, fid: int, request: Request, user=Depends(current_user)):
    """Xoá mềm một tệp / link — người nộp hoặc người sửa được lần ra mắt."""
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        L, tasks, mem = _get(con, lid, user)
        f = con.execute("SELECT * FROM launch_files WHERE id=? AND launch_id=? AND removed=0", (fid, lid)).fetchone()
        if not f:
            _bad("Không tìm thấy tệp này (có thể đã bị xoá). Tải lại để xem", 404)
        if not (manager(user, L) or f["by_user"] == user["username"]):
            _bad("Chỉ người nộp tệp hoặc người điều phối xoá được", 403)
        con.execute("UPDATE launch_files SET removed=1, removed_by=?, removed_at=? WHERE id=?", (user["username"], _now(), fid))
        _log(con, lid, user, "file", f"Xoá {'link' if not f['file_id'] else 'tệp'} {FILE_KINDS.get(f['kind'], '').lower()}: {f['name']}", f["task_id"])
    _live(request, mem, user, lid)
    return {"ok": True}


@router.get("/{lid:int}/file/{fid:int}")
def file_get(lid: int, fid: int, dl: int = 0, user=Depends(current_user)):
    """Tải / xem tệp — chỉ người xem được lần ra mắt. Excel / Word luôn tải về; ảnh / PDF xem ngay (dl=1: tải về)."""
    with db.cursor() as con:
        _get(con, lid, user)
        f = con.execute("SELECT * FROM launch_files WHERE id=? AND launch_id=? AND removed=0", (fid, lid)).fetchone()
    if not f or not f["file_id"]:
        _bad("Không tìm thấy tệp này (có thể đã bị xoá)", 404)
    data = _load(f["file_id"])
    if data is None:
        _bad("Không tìm thấy tệp này trên máy chủ", 404)
    ext = f["file_id"].rsplit(".", 1)[-1]
    return Response(data, media_type=MIME[ext], headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": _disp("inline" if ext in INLINE and not dl else "attachment", _fname(f["name"], ext) or f"tep.{ext}")})


# ---------------------------------------------------------------------------
# Nhắc theo mốc (vòng nền app/push.py)
# ---------------------------------------------------------------------------
def _remind_text(L, b, today, N):
    """Một tin mỗi người mỗi lần ra mắt: việc của mình (trễ / hôm nay hạn / sắp tới hạn / mốc nhắc) + việc trễ cần theo dõi (người điều phối, BGĐ)."""
    own, watch = b["own"], b["watch"]
    parts = []
    late = [v for k, v in own if k == "late"]
    if late:
        parts.append("Trễ hạn: " + _items(late, lambda v: f"“{_short(v['text'], 70)}” (hạn {v['due_dm']}, trễ {-v['days_left']} ngày"
                                          + (f", đang làm chậm {v['blocks']} việc sau" if v["blocks"] else "") + ")"))
    td = [v for k, v in own if k == "today"]
    if td:
        parts.append("Hôm nay hạn: " + _items(td, lambda v: f"“{_short(v['text'], 70)}”"))
    sn = [v for k, v in own if k == "soon"]
    if sn:
        parts.append("Sắp tới hạn: " + _items(sn, lambda v: f"“{_short(v['text'], 70)}” ({v['due_dm']}, còn {v['days_left']} ngày)"))
    for k, v in own:
        if k == "remind":
            parts.append(f"Mốc nhắc {v['ms_label']}: {_short(v['text'], 140)}")
    wl = [v for k, v in watch if k == "late"]
    if wl:
        parts.append("Việc trễ cần theo dõi: " + _items(wl, lambda v: f"“{_short(v['text'], 60)}” — {N.get(v['owner_user']) or 'chưa giao ai'} (trễ {-v['days_left']} ngày"
                                                       + (f", đang làm chậm {v['blocks']} việc sau" if v["blocks"] else "") + ")"))
    wn = [v for k, v in watch if k != "late" and not v["owner_user"]]
    if wn:
        parts.append("Việc chưa giao ai sắp tới hạn: " + _items(wn, lambda v: f"“{_short(v['text'], 60)}” ({v['due_dm']})"))
    wo = [v for k, v in watch if k != "late" and v["owner_user"]]
    if wo:
        parts.append("Việc của tài khoản đã khoá / không mở được trang, sắp tới hạn — giao người khác: "
                     + _items(wo, lambda v: f"“{_short(v['text'], 60)}” ({v['due_dm']}, {N.get(v['owner_user'], v['owner_user'])})"))
    return _head(L, today) + ". " + ". ".join(parts)


def remind(now=None):
    """Nhắc việc ra mắt sản phẩm: sắp tới hạn (còn ≤ 3 ngày) / hôm nay hạn / trễ (mỗi ngày một lần, kèm người điều phối + vai BGĐ), mốc nhắc
    đúng ngày (không gửi bù). Việc đang chờ việc trước không nhắc. Chỉ lần Đang chạy, 8h–20h giờ VN, mỗi người một tin mỗi lần ra mắt.
    Người phụ trách đã khoá / mất trang: coi như chưa giao ai (sắp tới hạn / hôm nay báo người điều phối; mốc nhắc báo tài khoản vai / người
    điều phối). Đánh dấu told trong cùng giao dịch, gửi chuông sau khi ghi xong. Bản thử (TEST_MODE) không chạy. Trả số tin đã gửi."""
    if config.TEST_MODE:
        return 0
    now = now or work.now()
    if not 8 <= now.hour < 20:
        return 0
    today, out, wrote, opened = now.date(), [], False, {}

    def ok(u):                                       # tài khoản mở được trang (nhớ trong một vòng)
        if u not in opened:
            opened[u] = bool(can_open(u))
        return opened[u]
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        Ls = [dict(r) for r in con.execute("SELECT * FROM launches WHERE status='run' AND COALESCE(d,'')<>'' ORDER BY d, id")]
        N = _names(con) if Ls else {}
        RN = _role_names(con) if Ls else {}
        for L in Ls:
            tasks = [dict(t) for t in con.execute("SELECT * FROM launch_tasks WHERE launch_id=? AND removed=0 ORDER BY position, id", (L["id"],))]
            try:
                V = {v["id"]: v for v in _views(L, tasks, today, N, RN)}
            except (TypeError, ValueError):
                log.warning("lần ra mắt %s có ngày D hỏng: %r", L["id"], L["d"])
                continue
            roles, lead, box, marks = _roles_map(L), _lead(L), {}, []
            for t in tasks:
                v = V[t["id"]]
                if t["kind"] == "remind":
                    key = f"remind:{v['due']}"
                    if v["days_left"] == 0 and t["told"] != key:          # đúng ngày mốc, một lần; ngày đã qua thì thôi (không gửi bù)
                        marks.append((key, t["id"]))
                        to = _remind_to(L, t, ok)
                        if to:
                            box.setdefault(to, {"own": [], "watch": []})["own"].append(("remind", v))
                    continue
                if t["kind"] != "task" or t["status"] != "todo" or v["state"] == "wait":
                    continue
                dl = v["days_left"]
                kind = "late" if dl < 0 else "today" if dl == 0 else "soon" if dl <= SOON else None
                if not kind:
                    continue
                if kind == "late" and t["told"] == f"old:{v['due']}":
                    continue                                # hạn đã qua ngay lúc tạo / đổi ngày D: hiện trễ, không nhắc trễ
                key = f"late:{v['due']}:{today.isoformat()}" if kind == "late" else f"{kind}:{v['due']}"
                if t["told"] == key:
                    continue
                marks.append((key, t["id"]))
                owner = t["owner_user"] if t["owner_user"] and ok(t["owner_user"]) else None     # đã khoá / mất trang = như chưa giao ai
                if owner:
                    box.setdefault(owner, {"own": [], "watch": []})["own"].append((kind, v))
                watchers = {lead, roles.get(BOSS_ROLE)} if kind == "late" else ({lead} if not owner else set())
                for w in watchers - {owner, None, ""}:
                    box.setdefault(w, {"own": [], "watch": []})["watch"].append((kind, v))
            if marks:
                con.executemany("UPDATE launch_tasks SET told=? WHERE id=?", marks)
                wrote = True
            for u, b in box.items():
                if ok(u):
                    X = {v["id"] for _, v in b["own"] + b["watch"]}
                    out.append((u, _remind_text(L, b, today, N), _link(L["id"], next(iter(X)) if len(X) == 1 else None)))
    _tell(out)
    if wrote:
        backup.save()
    return len(out)
