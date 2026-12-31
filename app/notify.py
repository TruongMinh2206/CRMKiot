"""Hồ sơ cá nhân + thông báo trong CRM.

- Hồ sơ (bảng user_profiles): mỗi tài khoản tự sửa ảnh đại diện, số điện thoại, email, ngày sinh, địa chỉ, giới thiệu.
  Tên hiển thị, vai trò, phòng ban vẫn do quản trị đặt (nhiều phần của CRM dựa vào tên hiển thị).
- Thông báo (bảng notifications): mọi sự kiện cập nhật tức thì có người nhận cụ thể (live.emit target / notify — giao việc,
  duyệt việc, đề nghị giao đồng cấp, việc chăm sóc khách, lịch phòng họp báo HCNS…) được ghi lại cho từng người nhận
  (trừ người thao tác), để xem lại ở chuông thông báo kể cả khi lúc đó không mở CRM.
"""
import re

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, live, work
from .main_auth import current_user

router = APIRouter(prefix="/api")
FILE_RE = re.compile(r"/api/files/[A-Za-z0-9_-]{20,40}\.(jpg|png|webp)")
FIELDS = ("phone", "email", "birth", "address", "bio")
KEEP_DAYS = 30                       # thông báo giữ 30 ngày (không sao lưu từng lần ghi — chỉ nằm trong bản chụp hằng ngày)
AREA_LINK = {"work": "#work", "wkgoal": "#work", "rooms": "#tools", "tasks": "#tasks", "wf": "#workflow", "ls": "#workflow/lessons/mine", "lsr": "#workflow/lessons/rev", "lsp": "#workflow/lessons/sum", "rq": "#request", "ts": "#timesheet",
             "events": "#events?tab=su-kien-lon", "leads": "#leads", "debts": "#debts", "campaign": "#campaign", "okr": "#okr", "banner": "#banner",
             "todo": "#tasks", "todolead": "#tasks?tab=tdl", "camnghi": "#tasks", "kpi": "#kpi", "brief": "#tasks", "pos": "#pos", "postrack": "#tasks", "dangbai": "#dangbai", "zalo": "#zalo", "debtspv": "#debts?tab=cham&v=xem",
             "newdata": "#newdata?f=", "launch": "#launch"}
# Hỗ trợ khách, Chiến dịch banner là tab con của trang Sự kiện → Lặp lại: giao diện tự chuyển #pos / #banner tới đúng tab (posGo / bnGo);
# sự kiện liên phòng ban ở tab Sự Kiện Lớn. Data khách mới là tab trong trang Khách tiềm năng: #newdata?f=… (ndGo; f trống = bỏ bộ lọc cũ).
# Khớp UX_LINK trong index.html. Sự kiện có data.link (chuỗi bắt đầu bằng #) thì dùng link đó (vd chia / giao data: mở đúng bộ lọc; một việc của sự kiện).
# Ra mắt sản phẩm: #launch; chuông của một lần ra mắt / một việc mang data.link #launch?id=…&task=… (app/launch.py).


def _link(ev):
    d = ev.get("data")
    x = d.get("link") if isinstance(d, dict) else None
    return x[:300] if isinstance(x, str) and x.startswith("#") else AREA_LINK.get(ev.get("area"), "")


# ---------------------------------------------------------------------------
# Hồ sơ cá nhân
# ---------------------------------------------------------------------------
def profile(username):
    r = db.one("SELECT * FROM user_profiles WHERE username=?", (username,))
    return dict(r) if r else {"username": username, "avatar": "", **{k: "" for k in FIELDS}}


@router.get("/me/profile")
def get_profile(user=Depends(current_user)):
    p = profile(user["username"])
    return {**p, "display_name": user.get("display_name"), "role_name": user.get("role_name") or user.get("role"),
            "dept": user.get("dept") or "", "sale_name": user.get("sale_name") or "", "username": user["username"], "env": bool(user.get("env"))}


@router.post("/me/profile")
async def save_profile(request: Request, user=Depends(current_user)):
    """Tự sửa hồ sơ: {avatar?, phone, email, birth, address, bio}. Ảnh đại diện là file đã tải lên CRM (/api/files/…)."""
    b = await request.json()
    p = profile(user["username"])
    if "avatar" in b:
        a = str(b.get("avatar") or "")
        if a and not FILE_RE.fullmatch(a):
            raise HTTPException(400, "Ảnh đại diện không hợp lệ")
        p["avatar"] = a
    for k in FIELDS:
        if k in b:
            p[k] = str(b.get(k) or "").strip()[:500 if k == "bio" else 200]
    if p.get("email") and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", p["email"]):
        raise HTTPException(400, "Email chưa đúng")
    with db.cursor() as con:
        con.execute("""INSERT INTO user_profiles(username,avatar,phone,email,birth,address,bio,updated) VALUES(?,?,?,?,?,?,?,?)
                       ON CONFLICT(username) DO UPDATE SET avatar=excluded.avatar, phone=excluded.phone, email=excluded.email,
                       birth=excluded.birth, address=excluded.address, bio=excluded.bio, updated=excluded.updated""",
                    (user["username"], p.get("avatar") or "", *(p.get(k) or "" for k in FIELDS), work._iso(work.now())))
    return {"ok": True}


def avatars():
    """{tên đăng nhập: ảnh đại diện} — để hiện ảnh của người khác (người giao việc, người gửi thông báo…)."""
    return {r["username"]: r["avatar"] for r in db.rows("SELECT username, avatar FROM user_profiles WHERE COALESCE(avatar,'')<>''")}


# ---------------------------------------------------------------------------
# Thông báo
# ---------------------------------------------------------------------------
def _record(ev):
    """Ghi thông báo cho từng người nhận cụ thể của sự kiện (không ghi cho chính người thao tác)."""
    to = ({ev.get("target")} if ev.get("target") else set()) | set(ev.get("notify") or [])
    to.discard(ev.get("who"))
    to.discard(None)
    if not ev.get("text") or not to:
        return
    link = _link(ev)
    try:
        with db.cursor() as con:
            for u in sorted(to):
                con.execute("INSERT INTO notifications(username,at,area,text,link,by,by_name) VALUES(?,?,?,?,?,?,?)",
                            (u, ev.get("at") or work._iso(work.now()), ev.get("area") or "", str(ev["text"])[:500],
                             link, ev.get("who") or "", ev.get("name") or ""))
    except Exception:
        return
    try:                                 # đẩy ra máy tính / điện thoại của người nhận (luồng nền; bản thử không gửi)
        from . import push
        push.send(sorted(to), str(ev["text"]), link)
    except Exception:
        pass


live.on_emit(_record)


def cleanup():
    with db.cursor() as con:
        con.execute("DELETE FROM notifications WHERE substr(at,1,10) < date('now', ?)", (f"-{KEEP_DAYS} days",))


@router.get("/notif")
def notif_list(user=Depends(current_user)):
    me = user["username"]
    rows = db.rows("SELECT id, at, area, text, link, by, by_name, read_at FROM notifications WHERE username=? ORDER BY id DESC LIMIT 40", (me,))
    unread = db.one("SELECT COUNT(*) n FROM notifications WHERE username=? AND read_at IS NULL", (me,))["n"]
    av = avatars()
    for r in rows:
        r["avatar"] = av.get(r["by"], "")
    return {"rows": rows, "unread": unread}


@router.post("/notif/read")
async def notif_read(request: Request, user=Depends(current_user)):
    """{ids: [...]} đánh dấu đã đọc vài thông báo; {all: true} đánh dấu tất cả."""
    b = await request.json()
    now = work._iso(work.now())
    with db.cursor() as con:
        if b.get("all"):
            con.execute("UPDATE notifications SET read_at=? WHERE username=? AND read_at IS NULL", (now, user["username"]))
        else:
            ids = [int(i) for i in (b.get("ids") or []) if str(i).isdigit()][:200]
            if ids:
                con.execute(f"UPDATE notifications SET read_at=? WHERE username=? AND read_at IS NULL AND id IN ({','.join('?' * len(ids))})",
                            (now, user["username"], *ids))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Người nhận theo nhóm
# ---------------------------------------------------------------------------
def hcns_users(exclude=None):
    """Tài khoản phòng HCNS (phòng HCNS hoặc vai trò HCNS / trưởng phòng HCNS) — nhận báo lịch phòng họp."""
    return [r["username"] for r in db.rows("""SELECT username FROM crm_users WHERE COALESCE(active,1)=1
               AND (UPPER(COALESCE(dept,''))='HCNS' OR role IN ('hcns','hcns_lead'))""") if r["username"] != exclude]


def users_of(name):
    """Tài khoản ứng với một tên người nhận việc (tên sale hoặc tên hiển thị hoặc tên đăng nhập)."""
    if not name:
        return []
    return [r["username"] for r in db.rows("""SELECT username FROM crm_users WHERE COALESCE(active,1)=1
               AND (sale_name=? OR display_name=? OR username=?)""", (name, name, name))]
