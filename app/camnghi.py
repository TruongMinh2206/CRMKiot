"""Cảm nghĩ video hằng tuần của sale.

Sếp gửi video (TikTok…) vào nhóm Zalo, sale viết cảm nghĩ. Bot Zalo trong nhóm chuyển các tin có @nhắc bot về đây
(webhook), CRM ghi lại theo tuần và hiện ở tab Công việc > Cảm nghĩ. Sale cũng có thể viết thẳng trên CRM.

Bot Zalo chỉ nhận được tin trong nhóm khi tin đó @nhắc bot (hoặc trả lời tin của bot) — tin thường trong nhóm bot không thấy.
"""
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from . import config, db, work
from .main_auth import current_user, can, is_mgr

router = APIRouter(prefix="/api/camnghi")
def _fold(s):
    import unicodedata
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


ZALO_API = "https://bot-api.zaloplatforms.com/bot"
URL_RE = re.compile(r"https?://\S+", re.I)
VIDEO_RE = re.compile(r"https?://\S*(tiktok\.com|douyin\.com|youtube\.com|youtu\.be|facebook\.com|fb\.watch)\S*", re.I)


# ---------------------------------------------------------------------------
def week_of(dt):
    y, w, _ = dt.isocalendar()
    return f"{y}-W{w:02d}"


def week_range(week):
    y, w = int(week[:4]), int(week[6:])
    mon = datetime.fromisocalendar(y, w, 1)
    return mon.date(), (mon + timedelta(days=6)).date()


def _manager(user):
    """Người xem được ai chưa nộp, ghép tên, sửa chủ đề: quản trị / BGĐ / kế toán / trưởng nhóm sale."""
    return is_mgr(user) or user.get("role") == "lead" or can(user, "task_all")


def _sales():
    """Những người phải viết cảm nghĩ: tài khoản phòng Kinh doanh đang mở."""
    return [p for p in work.people() if (p["dept"] or "").upper() == "SALE"]


def _clean(text):
    """Bỏ phần @nhắc bot / #camnghi ở đầu tin để còn lại đúng nội dung."""
    t = (text or "").strip()
    bot = (db.get_meta("cn_bot_name") or "").strip()
    if bot:
        t = re.sub(r"@\s*" + re.escape(bot), " ", t, flags=re.I)
    t = re.sub(r"(?i)(^|\s)[@#]\s*c[aả]m\s*_?\s*ngh[iĩỉ]\b:?", " ", t)
    t = re.sub(r"(?i)^\s*@\S+\s*", "", t) if t.lstrip().startswith("@") else t
    return re.sub(r"[ \t]+", " ", t).strip(" :-–\n")


def _who(zalo_id, zalo_name):
    """Mã Zalo của người gửi → tài khoản CRM (nhớ lại sau lần đầu). Chưa khớp thì trả None, quản lý ghép tay."""
    with db.cursor() as con:
        r = con.execute("SELECT username FROM cn_people WHERE zalo_id=?", (zalo_id,)).fetchone()
        if r:
            if zalo_name:
                con.execute("UPDATE cn_people SET zalo_name=? WHERE zalo_id=?", (zalo_name, zalo_id))
            return r["username"] or None
        P = work.people()
        u = work.match_name(zalo_name, P, {}, "SALE") if zalo_name else None
        con.execute("INSERT OR REPLACE INTO cn_people(zalo_id,zalo_name,username) VALUES(?,?,?)", (zalo_id, zalo_name, u or ""))
        return u


def take(msg):
    """Nhận một tin từ bot. Trả về 'topic' | 'note' | lý do bỏ qua."""
    frm, chat = msg.get("from") or {}, msg.get("chat") or {}
    if frm.get("is_bot"):
        return "bot"
    raw = str(msg.get("text") or "").strip()
    if not raw:
        return "empty"                                     # ảnh / tin thoại: bot không đọc được nội dung
    chat_id, zid = str(chat.get("id") or ""), str(frm.get("id") or "")
    zname = str(frm.get("display_name") or frm.get("name") or frm.get("first_name") or "").strip()
    dm = chat_id == zid or str(chat.get("chat_type") or chat.get("type") or "").upper() in ("PRIVATE", "USER")
    if dm and chat_id and re.sub(r"[^a-z]", "", _fold(raw)) in ("bantin", "nhanbantin", "dangkybantin"):
        from . import ai_brief                             # nhắn riêng "bản tin" cho bot → nhận bản tin sáng của trợ lý qua Zalo
        new = ai_brief.zalo_register(chat_id, zname)
        tok = db.get_meta("cn_token") or ""
        if tok:
            _zalo(tok, "sendMessage", {"chat_id": chat_id, "text": "Đã đăng ký nhận bản tin sáng của Trợ lý ảo LB. Mỗi sáng em sẽ gửi tóm tắt số liệu và cảnh báo vào đây."
                                       if new else "Cuộc trò chuyện này đã đăng ký nhận bản tin sáng rồi ạ."})
        return "brief"
    locked = db.get_meta("cn_chat_id") or ""
    mention = raw.startswith("@") or bool(re.search(r"(?i)[@#]\s*c[aả]m\s*_?\s*ngh[iĩỉ]", raw))
    is_group = chat_id != zid and str(chat.get("chat_type") or chat.get("type") or "").upper() not in ("PRIVATE", "USER")
    if locked:
        if chat_id != locked:
            return "other_chat"
    elif mention and is_group and chat_id:
        db.set_meta("cn_chat_id", chat_id)                 # nhóm đầu tiên @nhắc bot là nhóm cảm nghĩ
    elif not mention:
        return "no_mention"
    text = _clean(raw)
    t = work.now()
    if msg.get("date"):
        try:
            ts = float(msg["date"])
            t = (datetime.utcfromtimestamp(ts / 1000 if ts > 1e11 else ts) + timedelta(hours=7)).replace(second=0, microsecond=0)
        except (TypeError, ValueError, OSError, OverflowError):
            pass
    mid = str(msg.get("message_id") or msg.get("msg_id") or f"{chat_id}:{zid}:{t.isoformat()}")
    video = VIDEO_RE.search(text)
    kind = "topic" if video else "note"
    if kind == "note" and len(text) < 2:
        return "empty"
    url = video.group(0).rstrip(".,)") if video else ""
    body = URL_RE.sub("", text).strip(" :-–\n") if video else text
    user = _who(zid, zname) if zid else None
    with db.cursor() as con:
        if con.execute("SELECT 1 FROM cn_posts WHERE msg_id=?", (mid,)).fetchone():
            return "dup"
        con.execute("""INSERT INTO cn_posts(msg_id,chat_id,zalo_id,zalo_name,username,text,at,week,kind,url,src)
                       VALUES(?,?,?,?,?,?,?,?,?,?,'zalo')""",
                    (mid, chat_id, zid, zname, user or "", body, t.strftime("%Y-%m-%dT%H:%M"), week_of(t), kind, url))
    return kind


# ---------------------------------------------------------------------------
@router.post("/hook/{key}")
async def hook(key: str, request: Request):
    """Zalo Bot gọi vào đây mỗi khi bot nhận tin. Không cần đăng nhập — xác thực bằng khoá bí mật trong đường dẫn."""
    real = db.get_meta("cn_hook_key") or ""
    if not real or not hmac.compare_digest(key, real):
        raise HTTPException(403, "forbidden")
    sec = request.headers.get("x-bot-api-secret-token")
    if sec and not hmac.compare_digest(sec, real):
        raise HTTPException(403, "forbidden")
    try:
        body = json.loads((await request.body()) or b"{}")
    except ValueError:
        return {"ok": True}
    u = body.get("result") if isinstance(body.get("result"), dict) else body
    msg = (u or {}).get("message")
    res = "none"
    if isinstance(msg, dict):
        try:
            res = take(msg)
        except Exception as e:                            # không để Zalo gửi lại mãi vì một tin lỗi
            res = f"error: {e}"
    db.set_meta("cn_last_hook", json.dumps({"at": work._iso(work.now()), "result": res,
                                            "keys": sorted((msg or {}).keys())[:12] if isinstance(msg, dict) else []}))
    return {"ok": True}


@router.get("")
def listing(week: str = None, user=Depends(current_user)):
    now = work.now()
    cur = week_of(now)
    weeks = sorted({r["week"] for r in db.rows("SELECT DISTINCT week FROM cn_posts")} | {cur}, reverse=True)[:30]
    week = week if week and re.fullmatch(r"\d{4}-W\d{2}", week) else cur
    d1, d2 = week_range(week)
    names = work._names()
    rows = db.rows("SELECT * FROM cn_posts WHERE week=? ORDER BY at", (week,))
    mgr = _manager(user)
    me = user["username"]
    topic = next((r for r in reversed(rows) if r["kind"] == "topic"), None)
    posts = [{"id": r["id"], "username": r["username"], "name": names.get(r["username"]) or r["zalo_name"] or "(chưa rõ)",
              "matched": bool(r["username"]), "text": r["text"], "at": r["at"], "src": r["src"],
              "mine": r["username"] == me, "can_delete": mgr or r["username"] == me}
             for r in rows if r["kind"] == "note"]
    out = {"week": week, "weeks": [{"week": w, "from": week_range(w)[0].isoformat(), "to": week_range(w)[1].isoformat()} for w in weeks],
           "from": d1.isoformat(), "to": d2.isoformat(), "current": week == cur,
           "topic": {"id": topic["id"], "title": topic["text"], "url": topic["url"], "at": topic["at"],
                     "by": names.get(topic["username"]) or topic["zalo_name"]} if topic else None,
           "posts": posts, "me": {"manage": mgr, "admin": user.get("role") == "admin", "username": me,
                                  "is_sale": (user.get("dept") or "").upper() == "SALE", "done": any(p["mine"] for p in posts)}}
    sales = _sales()
    done = {p["username"] for p in posts if p["username"]}
    out["count"] = {"done": len([s for s in sales if s["username"] in done]), "total": len(sales)}
    if mgr:
        out["missing"] = [s["name"] for s in sales if s["username"] not in done]
        out["unmatched"] = db.rows("SELECT zalo_id, zalo_name FROM cn_people WHERE COALESCE(username,'')='' ORDER BY zalo_name")
        out["people"] = [{"username": s["username"], "name": s["name"]} for s in work.people()]
    if user.get("role") == "admin":
        try:
            last = json.loads(db.get_meta("cn_last_hook") or "null")
        except ValueError:
            last = None
        out["setup"] = {"has_token": bool(db.get_meta("cn_token")), "hook_on": db.get_meta("cn_hook_on") == "1",
                        "bot_name": db.get_meta("cn_bot_name") or "", "chat_locked": bool(db.get_meta("cn_chat_id")), "last": last}
    return out


@router.post("")
async def save(request: Request, user=Depends(current_user)):
    """Viết cảm nghĩ thẳng trên CRM / xoá / quản lý đặt chủ đề tuần / ghép tên Zalo với tài khoản."""
    b = await request.json()
    me, t = user["username"], work.now()
    mgr = _manager(user)
    with db.cursor() as con:
        if b.get("delete"):
            r = con.execute("SELECT * FROM cn_posts WHERE id=?", (b["delete"],)).fetchone()
            if not r or not (mgr or r["username"] == me):
                raise HTTPException(403, "Không xoá được mục này")
            con.execute("DELETE FROM cn_posts WHERE id=?", (b["delete"],))
            return {"ok": True}
        if b.get("map"):                                   # {zalo_id, username}
            if not mgr:
                raise HTTPException(403, "Chỉ quản lý")
            zid, u = str(b["map"].get("zalo_id") or ""), str(b["map"].get("username") or "")
            con.execute("UPDATE cn_people SET username=? WHERE zalo_id=?", (u, zid))
            con.execute("UPDATE cn_posts SET username=? WHERE zalo_id=?", (u, zid))
            return {"ok": True}
        week = b.get("week") if re.fullmatch(r"\d{4}-W\d{2}", str(b.get("week") or "")) else week_of(t)
        if b.get("topic") is not None:
            if not mgr:
                raise HTTPException(403, "Chỉ quản lý đặt chủ đề tuần")
            title, url = str(b["topic"].get("title") or "").strip(), str(b["topic"].get("url") or "").strip()
            if url and not re.match(r"https?://", url, re.I):
                raise HTTPException(400, "Link video phải bắt đầu bằng http")
            if not title and not url:
                raise HTTPException(400, "Nhập tên hoặc link video")
            at = t if week == week_of(t) else datetime.combine(week_range(week)[0], datetime.min.time())
            con.execute("INSERT INTO cn_posts(msg_id,chat_id,zalo_id,zalo_name,username,text,at,week,kind,url,src) VALUES(?,?,?,?,?,?,?,?,'topic',?,'crm')",
                        (f"crm:{secrets.token_hex(8)}", "", "", "", me, title, at.strftime("%Y-%m-%dT%H:%M"), week, url))
            return {"ok": True}
        text = str(b.get("text") or "").strip()
        if len(text) < 2:
            raise HTTPException(400, "Viết cảm nghĩ trước khi gửi")
        if week != week_of(t):
            raise HTTPException(400, "Chỉ viết được cảm nghĩ cho tuần này")
        con.execute("INSERT INTO cn_posts(msg_id,chat_id,zalo_id,zalo_name,username,text,at,week,kind,url,src) VALUES(?,?,?,?,?,?,?,?,'note','','crm')",
                    (f"crm:{secrets.token_hex(8)}", "", "", user.get("display_name") or me, me, text[:4000], t.strftime("%Y-%m-%dT%H:%M"), week))
    return {"ok": True}


def _zalo(token, method, data=None):
    if config.TEST_MODE:                      # bản thử không gửi tin / không đổi webhook của bot Zalo thật
        return {"ok": False, "description": "Bản thử không gọi bot Zalo"}
    try:
        r = httpx.post(f"{ZALO_API}{token}/{method}", json=data or {}, timeout=20)
        return r.json()
    except Exception as e:
        return {"ok": False, "description": str(e)}


@router.post("/setup")
async def setup(request: Request, user=Depends(current_user)):
    """Quản trị: dán token bot, bật / tắt nhận tin, bỏ khoá nhóm."""
    if user.get("role") != "admin":
        raise HTTPException(403, "Chỉ quản trị")
    b = await request.json()
    a = b.get("action")
    if a == "token":
        tok = str(b.get("token") or "").strip()
        if len(tok) < 20 or " " in tok:
            raise HTTPException(400, "Token chưa đúng — dán nguyên token Zalo gửi khi tạo bot")
        me = _zalo(tok, "getMe")
        if not me.get("ok"):
            raise HTTPException(400, "Zalo không nhận token này: " + str(me.get("description") or me)[:160])
        res = me.get("result") or {}
        db.set_meta("cn_token", tok)
        db.set_meta("cn_bot_name", str(res.get("display_name") or res.get("account_name") or ""))
        return {"ok": True, "bot_name": db.get_meta("cn_bot_name")}
    tok = db.get_meta("cn_token") or ""
    if a == "on":
        if not tok:
            raise HTTPException(400, "Dán token bot trước")
        key = db.get_meta("cn_hook_key") or secrets.token_urlsafe(24)
        db.set_meta("cn_hook_key", key)
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        url = f"https://{host}/api/camnghi/hook/{key}"
        r = _zalo(tok, "setWebhook", {"url": url, "secret_token": key})
        if not r.get("ok"):
            raise HTTPException(400, "Zalo chưa bật được nhận tin: " + str(r.get("description") or r)[:200])
        db.set_meta("cn_hook_on", "1")
        return {"ok": True}
    if a == "off":
        if tok:
            _zalo(tok, "deleteWebhook")
        db.set_meta("cn_hook_on", "")
        return {"ok": True}
    if a == "unlock":
        db.set_meta("cn_chat_id", "")
        return {"ok": True}
    raise HTTPException(400, "Thao tác không hợp lệ")
