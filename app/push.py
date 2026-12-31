"""Thông báo đẩy (Web Push) ra máy tính / điện thoại — hiện kể cả khi không mở CRM — và bản tin việc cần làm đầu ngày.

* Khoá VAPID tự sinh lần đầu, lưu meta push_vapid (sao lưu Postgres, không có trong code).
* Mỗi trình duyệt / điện thoại bấm "Bật thông báo" là một dòng push_subs (endpoint + khoá) của tài khoản đó.
* Mọi thông báo ghi vào chuông (notify._record) đều gửi đẩy tới thiết bị của người nhận, ở luồng nền; thiết bị đã gỡ / hết hạn
  (404, 410) thì xoá đăng ký. Bản thử (TEST_MODE): không gửi ra ngoài.
* iPhone: chỉ nhận được khi CRM đã "Thêm vào MH chính" (iOS 16.4+) và bấm bật thông báo từ biểu tượng đó.
* Bản tin đầu ngày: 8h sáng thứ Hai – thứ Bảy, ai có việc cần làm (extras.inbox) nhận một thông báo tóm tắt. Việc ra mắt sản phẩm
  "CRM không nhắc" (hạn đã qua ngay lúc tạo / đổi ngày D) có trong số Việc cần làm trên màn hình nhưng bản tin không kể (brief_count).
"""
import base64
import json
import logging
import os
import re
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from . import config, db, live, work
from .main_auth import current_user

router = APIRouter(prefix="/api/push")
log = logging.getLogger("push")
# liên hệ của bên gửi (VAPID "sub"): dịch vụ đẩy (Apple / Google…) chỉ nhận mailto: hoặc https://tên-miền (không có đường dẫn) —
# lấy tên miền công khai Railway cấp, không có thì một tên miền chung
_dom = (os.environ.get("RAILWAY_PUBLIC_DOMAIN") or "").strip().strip("/")
SUB = f"https://{_dom}" if re.fullmatch(r"[\w-]+(\.[\w-]+)+", _dom) else "https://github.com"
BRIEF_HOUR = 8
PUSH_HOSTS = ("fcm.googleapis.com", "android.googleapis.com", "push.services.mozilla.com", "web.push.apple.com", "notify.windows.com")
MAX_DEVICES = 10
_lock = threading.Lock()


def keys():
    """(khoá bí mật PEM, khoá công khai base64url) — tự sinh lần đầu."""
    with _lock:
        try:
            v = json.loads(db.get_meta("push_vapid") or "{}")
            if v.get("private") and v.get("public"):
                return v["private"], v["public"]
        except ValueError:
            pass
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        k = ec.generate_private_key(ec.SECP256R1())
        priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        raw = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        pub = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        db.set_meta("push_vapid", json.dumps({"private": priv, "public": pub}))
        return priv, pub


@router.get("/key")
def get_key(user=Depends(current_user)):
    n = db.one("SELECT COUNT(*) n FROM push_subs WHERE username=?", (user["username"],))["n"]
    return {"key": keys()[1], "devices": n, "test": config.TEST_MODE}


@router.post("/subscribe")
async def subscribe(request: Request, user=Depends(current_user)):
    b = await request.json()
    ep, k = str(b.get("endpoint") or ""), b.get("keys") or {}
    if not ep.startswith("https://") or not k.get("p256dh") or not k.get("auth"):
        raise HTTPException(400, "Trình duyệt chưa gửi đủ thông tin để bật thông báo")
    from urllib.parse import urlparse
    host = (urlparse(ep).hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in PUSH_HOSTS):     # máy chủ chỉ gửi tới dịch vụ thông báo thật
        raise HTTPException(400, "Trình duyệt này dùng dịch vụ thông báo CRM chưa hỗ trợ")
    with db.cursor() as con:
        con.execute("""INSERT INTO push_subs(username,endpoint,p256dh,auth,ua,created) VALUES(?,?,?,?,?,?)
                       ON CONFLICT(endpoint) DO UPDATE SET username=excluded.username, p256dh=excluded.p256dh, auth=excluded.auth,
                       ua=excluded.ua""",
                    (user["username"], ep[:1000], str(k["p256dh"])[:300], str(k["auth"])[:100],
                     (request.headers.get("user-agent") or "")[:300], work._iso(work.now())))
        con.execute("""DELETE FROM push_subs WHERE username=? AND id NOT IN
                       (SELECT id FROM push_subs WHERE username=? ORDER BY id DESC LIMIT ?)""", (user["username"], user["username"], MAX_DEVICES))
    return {"ok": True}


@router.post("/unsubscribe")
async def unsubscribe(request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        con.execute("DELETE FROM push_subs WHERE username=? AND endpoint=?", (user["username"], str(b.get("endpoint") or "")))
    return {"ok": True}


@router.post("/test")
def test(user=Depends(current_user)):
    """Gửi thử một thông báo tới mọi thiết bị đã bật của chính mình (chờ gửi xong để báo kết quả)."""
    if config.TEST_MODE:
        raise HTTPException(400, "Bản thử không gửi thông báo ra ngoài")
    subs = db.rows("SELECT * FROM push_subs WHERE username=?", (user["username"],))
    if not subs:
        raise HTTPException(400, "Máy này chưa bật thông báo")
    errs = []
    ok = _deliver(subs, {"title": "LB Global CRM", "body": "Thông báo thử: thiết bị này đã nhận được thông báo của CRM ✓", "url": "/#tasks"},
                  errors=errs)
    return {"ok": True, "sent": ok, "devices": len(subs), "error": errs[0] if errs and not ok else ""}


def send(usernames, text, link=""):
    """Gửi đẩy một thông báo tới các thiết bị của những người nhận (luồng nền, không làm chậm thao tác)."""
    if config.TEST_MODE or not usernames or not text:
        return
    us = sorted(set(usernames))
    subs = db.rows(f"SELECT * FROM push_subs WHERE username IN ({','.join('?' * len(us))})", tuple(us))
    if not subs:
        return
    unread = {r["username"]: r["n"] for r in db.rows(
        f"""SELECT username, COUNT(*) n FROM notifications WHERE read_at IS NULL AND username IN ({','.join('?' * len(us))})
            GROUP BY 1""", tuple(us))}
    _spawn(_deliver, subs, {"title": "LB Global CRM", "body": str(text)[:300], "url": "/" + (link or "")}, unread)


def _spawn(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True, name="push").start()


def _deliver(subs, payload, unread=None, errors=None):
    errors = [] if errors is None else errors
    try:
        from py_vapid import Vapid02
        from pywebpush import WebPushException, webpush
    except ImportError:
        log.warning("Chưa cài thư viện pywebpush — bỏ qua thông báo đẩy")
        errors.append("máy chủ chưa cài thư viện gửi thông báo")
        return 0
    vapid, ok, gone = Vapid02.from_pem(keys()[0].encode()), 0, []
    for s in subs:
        data = dict(payload, unread=(unread or {}).get(s["username"]))
        try:
            webpush({"endpoint": s["endpoint"], "keys": {"p256dh": s["p256dh"], "auth": s["auth"]}}, json.dumps(data, ensure_ascii=False),
                    vapid_private_key=vapid, vapid_claims={"sub": SUB}, ttl=86400, timeout=10)
            ok += 1
        except WebPushException as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code in (404, 410):
                gone.append(s["endpoint"])
                errors.append("thiết bị đã gỡ đăng ký — bật lại thông báo trên máy này")
            else:
                log.warning("gửi thông báo đẩy lỗi (%s): %s", code, str(e)[:200])
                errors.append(f"dịch vụ thông báo trả lỗi {code}")
        except Exception as e:
            log.exception("gửi thông báo đẩy")
            errors.append(str(e)[:120])
    if gone:
        with db.cursor() as con:
            con.executemany("DELETE FROM push_subs WHERE endpoint=?", [(g,) for g in gone])
    return ok


# ---------------------------------------------------------------------------
# Bản tin việc cần làm đầu ngày (8h, thứ Hai – thứ Bảy)
# ---------------------------------------------------------------------------
def _quiet(box):
    """Việc ra mắt sản phẩm "CRM không nhắc" (hạn đã qua ngay lúc tạo / đổi ngày D — launch Q7): có trong số Việc cần làm trên màn hình
    nhưng bản tin gửi đi hằng ngày không kể, không đếm."""
    return (box.get("launch") or {}).get("quiet") or 0


def brief_count(box):
    """Số việc bản tin 8h báo: số Việc cần làm trừ việc ra mắt sản phẩm "CRM không nhắc"."""
    return box["count"] - _quiet(box)


def brief_text(box):
    parts = []
    od = sum(1 for t in box["tasks"] if t["overdue"])
    td = sum(1 for t in box["tasks"] if t["today"])
    if od:
        parts.append(f"{od} việc quá hạn")
    if td:
        parts.append(f"{td} việc được giao hôm nay")
    if box["todo"] and box["todo"]["left"]:
        parts.append(f"to-do còn {box['todo']['left']} việc chưa báo")
    bd = sum(1 for b in box["birthdays"] if b["days"] == 0)
    if bd:
        parts.append(f"{bd} khách sinh nhật hôm nay")
    if box["pos_today"]:
        parts.append(f"{len(box['pos_today'])} lịch hỗ trợ khách")
    if box["pos_soon"]:
        parts.append(f"{len(box['pos_soon'])} lần hỗ trợ sắp hết hạn chưa đạt")
    if box["rq_wait"]:
        parts.append(f"{box['rq_wait']} đề xuất chờ bạn duyệt")
    if box["rq_back"]:
        parts.append(f"{len(box['rq_back'])} đề xuất bị trả lại")
    if box.get("newdata"):
        from . import lead_data
        parts += lead_data.brief_parts(box["newdata"])
    ln = ((box.get("launch") or {}).get("count") or 0) - _quiet(box)
    if ln:
        parts.append(f"{ln} việc ra mắt sản phẩm sắp tới hạn / trễ")
    return f"Hôm nay bạn có {brief_count(box)} việc cần làm: " + ", ".join(parts) + "."


def morning_brief(now=None):
    """Tới 8h (thứ Hai – thứ Bảy) thì gửi mỗi người có việc cần làm một thông báo tóm tắt — mỗi ngày một lần (đánh dấu bằng chính
    thông báo khu vực "brief" trong chuông). Trả số người đã gửi."""
    from . import backup, extras
    from .main_auth import resolve
    now = now or work.now()
    d, n = now.date().isoformat(), 0
    if now.hour < BRIEF_HOUR or now.weekday() == 6 or db.get_meta("push_brief_day") == d:
        return 0
    db.set_meta("push_brief_day", d)                  # đánh dấu trước, có sao lưu: khởi động lại / cập nhật trong ngày không gửi lại
    backup.save()
    for u in db.rows("SELECT username FROM crm_users WHERE COALESCE(active,1)=1 ORDER BY username"):
        user = resolve(u["username"])
        if not user or "tasks" not in (user.get("pages") or []):
            continue
        try:
            box = extras.inbox(user)
        except Exception:
            log.exception("bản tin việc cần làm %s", u["username"])
            continue
        if not brief_count(box):                   # chỉ còn việc ra mắt "CRM không nhắc": không gửi bản tin
            continue
        live.emit("brief", text=brief_text(box), notify=[u["username"]])
        n += 1
    return n


def start():
    def loop():
        time.sleep(90)
        while True:
            try:
                morning_brief()
            except Exception:
                log.exception("bản tin việc cần làm")
            try:
                from . import lessons
                lessons.remind()                      # đợt góp bài học còn 1 ngày: nhắc người chưa gửi
            except Exception:
                log.exception("nhắc hạn góp bài học")
            try:
                from . import events
                events.remind()                       # việc sự kiện sắp đến hạn / trễ hạn: nhắc người phụ trách
            except Exception:
                log.exception("nhắc việc sự kiện")
            try:
                from . import launch
                launch.remind()                       # Ra mắt sản phẩm: sắp tới hạn / hôm nay / trễ (+ người điều phối, BGĐ), mốc nhắc D-90 / D-75
            except Exception:
                log.exception("nhắc việc ra mắt sản phẩm")
            try:
                from . import todo_lead
                todo_lead.settle()                    # To-do leader: chốt kết quả tự chấm vừa hết hạn (không đợi có người mở trang)
                todo_lead.remind()                    # To-do leader: chỉ tiêu / kế hoạch tháng, kế hoạch tuần, check-in, bài học sắp tới hạn
            except Exception:
                log.exception("nhắc To-do leader")
            time.sleep(300)
    threading.Thread(target=loop, daemon=True, name="inbox-brief").start()
