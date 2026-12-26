"""Đăng bài: AI soạn bài cho fanpage công ty và bài nhóm Facebook của sale → người duyệt bấm Duyệt → tới giờ CRM tự đăng
lên fanpage (Graph API) và nhắc sale đăng vào nhóm (chuông + thông báo đẩy). Sale đăng tay rồi dán link bài để được tính.

Meta không cho đăng vào nhóm / trang cá nhân bằng API (trang cá nhân từ 2018, nhóm từ 2024) → KHÔNG tự đăng bài nhóm Facebook,
không dùng cookie / giả lập trình duyệt bằng nick của sale. Bài fanpage luôn phải được duyệt trước khi tự đăng.
Nơi đăng thêm "Nhóm Zalo" (zalo.py): bài đã duyệt chọn nick Zalo công ty + các nhóm, tới giờ CRM gửi qua máy Zalo (không bao giờ đăng
lên trang cá nhân Zalo; bản thử không gửi; giới hạn lượt / nick / ngày ở Zalo sale › ⚙).

Người duyệt: bài nhóm → trưởng nhóm cùng team (bảng Xếp team) hoặc người có quyền quản lý; bài fanpage → quản trị,
người có quyền quản lý, hoặc người có tên trong "người được duyệt" của page.
Hàng hoá lấy từ bảng products (KiotViet). Nhãn tự suy: nhãn hiệu KiotViet theo cat_map (độc quyền mới / cũ, tồn lâu – cận date),
lô còn hạn dưới 6 tháng (cận date), top bán chạy 30 ngày (hot); nhãn + ghi chú bán hàng nhập thêm ở fbp_products.
Khoá bí mật (App Secret, token Facebook) ở meta / fbp_pages, chỉ quản trị dán; không trả ra giao diện."""
import json
import logging
import random
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from . import config, db, live, work
from .main_auth import can, current_user, is_admin, team_names

router = APIRouter(prefix="/api/dangbai")
log = logging.getLogger("dangbai")

GRAPH = "https://graph.facebook.com"
DEFAULTS = {"auto_draft": 1, "draft_hour": 16, "days_off": "", "group_approve": 1, "show_price": 0,
            "brand_info": "", "brand_tone": "", "fb_version": "v24.0"}
TAGS = {"hot": "Hàng hot", "moi": "Hàng mới", "docquyen": "Hàng độc quyền", "candate": "Cận date – giá tốt", "tonlau": "Đang xả tồn"}
TAG_WEIGHT = {"hot": 3, "docquyen": 3, "moi": 2, "candate": 2, "tonlau": 2}
STATUS = {"draft": "Chờ duyệt", "approved": "Đã duyệt", "posting": "Đang đăng", "posted": "Đã đăng", "failed": "Lỗi", "skipped": "Bỏ qua"}
GAP_DAYS = 7                       # không đăng lại một sản phẩm ở cùng một nơi trong 7 ngày
LATE_HOURS = 3                     # máy chủ tắt quá 3 tiếng so với giờ hẹn → không đăng bù bài fanpage
NEAR_DAYS = 180                    # lô còn hạn dưới 6 tháng = cận date
HOT_DAYS, HOT_TOP = 30, 30
AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
_lock = threading.Lock()


class FBError(Exception):
    pass


def _now():
    return work.now()


def _iso(d):
    return d.strftime("%Y-%m-%dT%H:%M")


def _j(s, default=None):
    try:
        v = json.loads(s) if s else None
    except (TypeError, ValueError):
        v = None
    return default if v is None else v


def cfg():
    c = _j(db.get_meta("fbp_cfg"), {})
    return {**DEFAULTS, **(c if isinstance(c, dict) else {})}


def fold(s):
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def parse_slots(s):
    """'9:00, 20h30' → ['09:00', '20:30'] (bỏ giờ sai, sắp xếp, bỏ trùng)."""
    out = set()
    for x in re.split(r"[,;\s]+", str(s or "")):
        m = re.fullmatch(r"(\d{1,2})(?:[:hH.](\d{2})?)?", x.strip())
        if m and int(m.group(1)) < 24 and int(m.group(2) or 0) < 60:
            out.add(f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}")
    return sorted(out)


def _csv(s):
    return {x.strip() for x in str(s or "").split(",") if x.strip()}


# ---------------------------------------------------------------------------
# Quyền
# ---------------------------------------------------------------------------
def full(u):
    return is_admin(u) or can(u, "manage")


def _sale_of(username):
    r = db.one("SELECT sale_name FROM crm_users WHERE username=?", (username,))
    return ((r or {}).get("sale_name") or "").strip()


def _team_users(u):
    """Tài khoản trưởng nhóm được duyệt bài nhóm (cả team, trừ chính mình). None = mọi người."""
    if full(u):
        return None
    if (u.get("scope") or "") != "team":
        return set()
    me = (u.get("sale_name") or "").strip()
    names = {n for n in (team_names(u) or []) if n and n != me}
    if not names:
        return set()
    q = ",".join("?" * len(names))
    return {r["username"] for r in db.rows(f"SELECT username FROM crm_users WHERE TRIM(COALESCE(sale_name,'')) IN ({q})", tuple(names))}


def _my_pages(u):
    return {p["page_id"] for p in db.rows("SELECT page_id, approvers FROM fbp_pages") if u["username"] in _csv(p["approvers"])}


def staff(u):
    """Người duyệt / soạn bài (thấy trang Lịch đăng)."""
    return full(u) or (u.get("scope") or "") == "team" or bool(_my_pages(u))


def can_approve(u, p):
    if full(u):
        return True
    if p["kind"] == "page":
        return p["target"] in _my_pages(u)
    team = _team_users(u)
    return team is None or p["target"] in team


def can_view(u, p):
    return can_approve(u, p) or (p["kind"] == "group" and p["target"] == u["username"])


def can_edit(u, p):
    """Sửa nội dung / giờ: người duyệt, hoặc chính sale khi bài nhóm của mình còn chờ duyệt."""
    if p["status"] in ("posting", "posted"):
        return False
    return can_approve(u, p) or (p["kind"] == "group" and p["target"] == u["username"] and p["status"] == "draft")


def _need_full(u):
    if not full(u):
        raise HTTPException(403, "Chỉ quản trị / người có quyền quản lý dữ liệu được làm việc này")


# ---------------------------------------------------------------------------
# Hàng hoá
# ---------------------------------------------------------------------------
def products(include_off=False):
    """Hàng đang bán trên KiotViet kèm nhãn (tự suy + nhập tay), ghi chú bán hàng, ảnh."""
    from . import reports
    today = _now().date()
    cmap = reports.cat_map()
    hot = {r["product_id"] for r in db.rows(
        f"""SELECT d.product_id, SUM(d.quantity) q FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
            WHERE {reports.INV_OK} AND i.purchase_date>=? GROUP BY 1 HAVING q>0 ORDER BY q DESC LIMIT {HOT_TOP}""",
        ((today - timedelta(days=HOT_DAYS)).isoformat(),))}
    near = {r["product_id"] for r in db.rows(
        "SELECT DISTINCT product_id FROM product_batches WHERE on_hand>0 AND expire_date>=? AND expire_date<?",
        (today.isoformat(), (today + timedelta(days=NEAR_DAYS)).isoformat()))}
    notes = {r["code"]: r for r in db.rows("SELECT * FROM fbp_products")}
    out = []
    for p in db.rows("""SELECT id, code, name, full_name, category_name, base_price, on_hand, trade_mark, images FROM products
                        WHERE COALESCE(is_active,1)=1 AND COALESCE(code,'')<>'' ORDER BY name"""):
        if reports.is_gift(p["name"] or ""):
            continue
        auto = set()
        c = cmap.get(p.get("trade_mark") or "", "normal")
        if c == "excl_new":
            auto |= {"docquyen", "moi"}
        elif c == "excl_old":
            auto.add("docquyen")
        elif c == "slow":
            auto.add("tonlau")
        if p["id"] in near:
            auto.add("candate")
        if p["id"] in hot:
            auto.add("hot")
        n = notes.get(p["code"]) or {}
        if n.get("off") and not include_off:
            continue
        manual = {t for t in _csv(n.get("tags")) if t in TAGS}
        out.append({"code": p["code"], "name": p["full_name"] or p["name"], "category": p["category_name"] or "",
                    "price": p["base_price"], "on_hand": p["on_hand"], "trade_mark": p.get("trade_mark") or "",
                    "tags": sorted(auto | manual), "auto_tags": sorted(auto), "my_tags": sorted(manual),
                    "note": n.get("note") or "", "off": 1 if n.get("off") else 0,
                    "images": _j(n.get("images"), []) or _j(p.get("images"), [])})
    return out


def matches(p, topic):
    kws = [fold(k).strip() for k in re.split(r"[,;\n]", topic or "") if k.strip()]
    if not kws:
        return True
    hay = fold(" ".join([p.get("name") or "", p.get("category") or "", p.get("trade_mark") or "", " ".join(p.get("tags") or []),
                         p.get("code") or ""]))
    return any(k in hay for k in kws)


def pool(items, topic):
    """Hàng hợp từ khoá và còn tồn (hết tồn chỉ đăng khi có nhãn)."""
    return [p for p in items if matches(p, topic) and ((p.get("on_hand") or 0) > 0 or p["tags"])]


def last_posted(kind, target):
    return {r["product"]: r["d"] for r in db.rows(
        "SELECT product, MAX(d) d FROM fbp_posts WHERE kind=? AND target=? AND status<>'skipped' AND product<>'' GROUP BY product",
        (kind, target))}


def pick(items, n, recent, used_today, day, rng):
    """Chọn n sản phẩm khác nhau: ưu tiên hàng có nhãn và lâu chưa đăng; tránh trùng với nơi khác trong ngày."""
    d0 = date.fromisoformat(day)
    scored = []
    for p in items:
        last = recent.get(p["code"])
        gap = (d0 - date.fromisoformat(last)).days if last else 999
        if gap < GAP_DAYS:
            continue                                   # vừa đăng ở nơi này (hoặc đã lên lịch ngày sau)
        s = sum(TAG_WEIGHT.get(t, 0) for t in p["tags"]) + min(gap, 30) / 10 + rng.random()
        if p["code"] in used_today:
            s -= 6
        scored.append((s, p))
    scored.sort(key=lambda x: -x[0])
    return [p for _, p in scored[:n]]


def template(kind, p, show_price):
    """Bài mẫu khi chưa có / lỗi AI."""
    lines = [("🔥 " if "hot" in p["tags"] else "✨ ") + p["name"]]
    if p["tags"]:
        lines.append(" · ".join(TAGS[t] for t in p["tags"]))
    if p.get("note"):
        lines.append(p["note"].strip())
    if show_price and p.get("price"):
        lines.append(f"💰 Giá: {int(p['price']):,}đ".replace(",", "."))
    lines.append("📩 Inbox ngay để được tư vấn và báo giá sỉ!" if kind == "page"
                 else "Ai cần lấy hàng cứ bình luận hoặc nhắn mình nhé 👇")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# AI soạn bài (Claude, khoá + model quản trị chọn ở trợ lý ảo)
# ---------------------------------------------------------------------------
AI_SCHEMA = {"type": "object", "properties": {"posts": {"type": "array", "items": {
    "type": "object", "properties": {"code": {"type": "string"}, "text": {"type": "string"}},
    "required": ["code", "text"], "additionalProperties": False}}}, "required": ["posts"], "additionalProperties": False}
AI_SYSTEM = """Bạn viết bài Facebook cho một công ty phân phối mỹ phẩm ở Việt Nam.
Viết tiếng Việt có dấu, tự nhiên, dễ đọc trên điện thoại: câu ngắn, xuống dòng hợp lý, emoji vừa phải (2–5 cái).
Mỗi bài 60–150 chữ, viết riêng cho đúng một sản phẩm được giao.

Quy tắc bắt buộc:
- Chỉ dùng thông tin có trong dữ liệu sản phẩm (tên, nhóm hàng, đặc điểm, giá nếu có, ghi chú bán hàng). KHÔNG bịa công dụng,
  thành phần, xuất xứ, chứng nhận, khuyến mãi, quà tặng hay số liệu không được cho.
- Không cam kết chữa / trị bệnh, không nói "trị dứt điểm", "hiệu quả 100%", không so sánh hạ thấp sản phẩm khác.
- Không ghi giá nếu dữ liệu không có giá.
- Các bài trong cùng một lần phải khác nhau rõ về câu mở đầu, cách viết và lời kêu gọi.
- Trả về đúng mỗi sản phẩm một bài, giữ nguyên mã sản phẩm (code)."""


def _brief(t, c):
    lines = [f"Giới thiệu công ty: {c['brand_info']}"] if c["brand_info"] else []
    if t["kind"] == "page":
        lines.append(f"Đăng trên fanpage của công ty: {t['who']}. Giọng thương hiệu, chuyên nghiệp, thân thiện; "
                     "kết bằng lời mời nhắn tin / gọi đặt hàng và 3–5 hashtag.")
    else:
        lines.append(f"Đây là bài sale {t['who']} tự đăng vào các nhóm Facebook (chợ sỉ, cộng đồng). Viết ở ngôi thứ nhất "
                     "như một người bán thật đang chia sẻ, không quá quảng cáo, không hashtag dày; mời bình luận / nhắn tin "
                     "để nhận giá. Mỗi sale có giọng riêng – không lặp câu chữ quen thuộc.")
    if c["brand_tone"]:
        lines.append(f"Giọng văn chung: {c['brand_tone']}")
    if t.get("style"):
        lines.append(f"Yêu cầu riêng: {t['style']}")
    if t.get("footer"):
        lines.append(f"Không tự viết chân bài – hệ thống sẽ tự thêm phần này sau bài: {t['footer']}")
    return "\n".join(lines)


def write_posts(t, items, c):
    """Soạn mỗi sản phẩm một bài. Trả dict code → nội dung. Lỗi → HTTPException (nơi gọi dùng bài mẫu)."""
    from . import ai
    data = []
    for p in items:
        x = {"code": p["code"], "ten": p["name"], "nhom_hang": p["category"], "dac_diem": [TAGS[k] for k in p["tags"]],
             "ghi_chu_ban_hang": p.get("note") or ""}
        if c["show_price"] and p.get("price"):
            x["gia_ban_le"] = f"{int(p['price']):,}đ".replace(",", ".")
        data.append(x)
    out, _model, _i, _o = ai.structured(AI_SYSTEM, _brief(t, c) + "\n\nDữ liệu sản phẩm (JSON):\n"
                                        + json.dumps(data, ensure_ascii=False, indent=1), AI_SCHEMA)
    return {str(x["code"]): x["text"].strip() for x in (out or {}).get("posts") or []
            if isinstance(x, dict) and x.get("code") and str(x.get("text") or "").strip()}


# ---------------------------------------------------------------------------
# Soạn lịch một ngày
# ---------------------------------------------------------------------------
def targets(only=None):
    out = []
    for p in db.rows("SELECT * FROM fbp_pages WHERE active=1 ORDER BY name"):
        out.append({"kind": "page", "target": p["page_id"], "who": p["name"], "slots": parse_slots(p["slots"]),
                    "topic": p["topic"], "style": p["style"], "footer": p["footer"]})
    for u in db.rows("""SELECT f.*, COALESCE(NULLIF(c.display_name,''), c.username) nm FROM fbp_people f
                        JOIN crm_users c ON c.username=f.username WHERE f.active=1 AND COALESCE(c.active,1)=1 ORDER BY nm"""):
        out.append({"kind": "group", "target": u["username"], "who": u["nm"], "slots": parse_slots(u["slots"]),
                    "topic": u["topic"], "style": "", "footer": u["signature"]})
    if only is not None:
        out = [t for t in out if t["target"] in only]
    return [t for t in out if t["slots"]]


def plan_day(day, only=None, force=False, by="tự động"):
    """Soạn bài cho ngày `day`. force: xoá bài chờ duyệt cũ của ngày đó rồi soạn lại (bài đã duyệt / đã đăng giữ nguyên).
    Gọi Claude ngoài giao dịch ghi. Trả {created, items:[{who, n, note}]}."""
    from . import ai as _ai  # noqa: F401  (nạp sớm để lỗi import hiện ngay, không lẫn vào lỗi soạn bài)
    c = cfg()
    rng = random.Random(f"{day}|{time.time()}")
    items_all = products()
    used = {r["product"] for r in db.rows("SELECT product FROM fbp_posts WHERE d=? AND status<>'skipped'", (day,))}
    use_ai = bool(db.get_meta("ai_key"))
    created, report = 0, []
    for t in targets(only):
        if force:
            with db.cursor() as con:
                con.execute("DELETE FROM fbp_posts WHERE kind=? AND target=? AND d=? AND status='draft'", (t["kind"], t["target"], day))
        taken = {r["at"][11:16] for r in db.rows("SELECT at FROM fbp_posts WHERE kind=? AND target=? AND d=? AND status<>'skipped'",
                                                 (t["kind"], t["target"], day))}
        slots = [s for s in t["slots"] if s not in taken]
        if not slots:
            report.append({"who": t["who"], "n": 0, "note": "đã có bài"})
            continue
        chosen = pick(pool(items_all, t["topic"]), len(slots), last_posted(t["kind"], t["target"]), used, day, rng)
        if not chosen:
            report.append({"who": t["who"], "n": 0, "note": "không còn sản phẩm phù hợp (xem tab Sản phẩm)"})
            continue
        texts, note = {}, ""
        if use_ai:
            try:
                texts = write_posts(t, chosen, c)
            except HTTPException as e:
                note = f"AI lỗi, dùng bài mẫu: {e.detail}"
                log.warning("dangbai AI %s: %s", t["who"], e.detail)
        now = _iso(_now())
        status = "approved" if t["kind"] == "group" and not c["group_approve"] else "draft"
        with db.cursor() as con:
            for slot, p in zip(slots, chosen):
                body = texts.get(p["code"]) or template(t["kind"], p, c["show_price"])
                if t["footer"]:
                    body = body.rstrip() + "\n\n" + t["footer"].strip()
                con.execute("""INSERT INTO fbp_posts(kind,target,d,at,product,text,images,status,ai,created,created_by,approved,approved_by)
                               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (t["kind"], t["target"], day, f"{day}T{slot}", p["code"], body, json.dumps(p["images"][:4]), status,
                             1 if p["code"] in texts else 0, now, by, now if status == "approved" else "",
                             "tự động" if status == "approved" else ""))
                used.add(p["code"])
                created += 1
        report.append({"who": t["who"], "n": len(chosen), "note": note})
    return {"created": created, "items": report}


def approvers_of(kind, target):
    """Tài khoản cần báo khi có bài chờ duyệt / đăng lỗi."""
    if kind == "page":
        p = db.one("SELECT approvers FROM fbp_pages WHERE page_id=?", (target,))
        who = _csv((p or {}).get("approvers"))
    else:
        sale = _sale_of(target)
        team = db.one("SELECT team FROM teams WHERE sale=?", (sale,)) if sale else None
        who = set()
        if team and (team["team"] or "").strip():
            who = {r["username"] for r in db.rows(
                """SELECT u.username FROM crm_users u JOIN teams t ON TRIM(t.sale)=TRIM(u.sale_name)
                   WHERE u.role='lead' AND COALESCE(u.active,1)=1 AND TRIM(t.team)=? AND u.username<>?""", (team["team"].strip(), target))}
    if not who:
        who = {r["username"] for r in db.rows("SELECT username FROM crm_users WHERE role='admin' AND COALESCE(active,1)=1")}
    return who


# ---------------------------------------------------------------------------
# Facebook Graph API (chỉ fanpage)
# ---------------------------------------------------------------------------
def _explain(j, status):
    e = (j or {}).get("error") or {}
    code, msg = e.get("code"), e.get("message") or f"HTTP {status}"
    if code == 190:
        return "Token Facebook hết hạn hoặc bị thu hồi – quản trị vào Đăng bài › Cài đặt kết nối lại. (" + msg + ")"
    if code in (10, 200) or (isinstance(code, int) and 200 <= code < 300):
        return "Thiếu quyền đăng bài trên page (cần pages_manage_posts và là quản trị page). (" + msg + ")"
    if code in (4, 17, 32, 613):
        return "Facebook đang giới hạn số lần gọi – thử lại sau ít phút. (" + msg + ")"
    if code == 368:
        return "Facebook chặn tạm thời vì nghi spam – giảm số bài / đổi nội dung. (" + msg + ")"
    if code == 324 or (code == 100 and "image" in msg.lower()):
        return "Facebook không đọc được ảnh – kiểm tra ảnh của bài. (" + msg + ")"
    return msg


def _fb(method, path, data=None, files=None, params=None):
    """Mọi lệnh gọi Graph API đi qua đây. Bản thử không gọi Facebook."""
    if config.TEST_MODE:
        raise FBError("Bản thử không gọi Facebook")
    try:
        r = httpx.request(method, f"{GRAPH}/{cfg()['fb_version']}/{path.lstrip('/')}", data=data, files=files, params=params, timeout=120)
    except httpx.HTTPError as e:
        raise FBError(f"Không kết nối được Facebook: {e}") from e
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code >= 400 or (isinstance(j, dict) and j.get("error")):
        raise FBError(_explain(j, r.status_code))
    return j


def fb_connect(app_id, app_secret, user_token):
    """Token người dùng → token dài hạn → danh sách page + token page (không hết hạn). Gọi mạng xong mới ghi DB."""
    tok = user_token
    if app_id and app_secret:
        tok = _fb("GET", "oauth/access_token", params={"grant_type": "fb_exchange_token", "client_id": app_id,
                                                      "client_secret": app_secret, "fb_exchange_token": user_token}).get("access_token")
        if not tok:
            raise FBError("Facebook không trả token dài hạn")
    pages, params = [], {"fields": "id,name,access_token,tasks", "limit": 100, "access_token": tok}
    for _ in range(20):
        j = _fb("GET", "me/accounts", params=params)
        pages += [p for p in j.get("data") or [] if p.get("id")]
        after = ((j.get("paging") or {}).get("cursors") or {}).get("after")
        if not after or not (j.get("paging") or {}).get("next"):
            break
        params = dict(params, after=after)
    if not pages:
        raise FBError("Tài khoản này không quản lý page nào, hoặc token chưa có quyền pages_show_list")
    db.set_meta("fbp_app", json.dumps({"app_id": app_id, "app_secret": app_secret}))
    db.set_meta("fbp_user_token", tok)
    t = _iso(_now())
    with db.cursor() as con:
        for p in pages:
            con.execute("""INSERT INTO fbp_pages(page_id,name,token,active,updated) VALUES(?,?,?,0,?)
                           ON CONFLICT(page_id) DO UPDATE SET name=excluded.name, token=excluded.token, updated=excluded.updated""",
                        (str(p["id"]), p.get("name") or "", p.get("access_token") or "", t))
    return [{"id": str(p["id"]), "name": p.get("name") or "", "can_post": "CREATE_CONTENT" in (p.get("tasks") or ["CREATE_CONTENT"])}
            for p in pages]


def _photo(img):
    """Ảnh link http(s) → Facebook tự tải; ảnh tải lên CRM (/api/files/…) → gửi tệp."""
    from . import files
    m = re.fullmatch(r"/api/files/([A-Za-z0-9_-]{20,40}\.(?:jpg|png|webp))", img)
    if m:
        p = files.DIR / m.group(1)
        if not p.is_file():
            raise FBError("Ảnh của bài không còn trên máy chủ")
        return {}, {"source": (p.name, p.read_bytes())}
    return {"url": img}, None


def fb_publish(page, text, images):
    """Đăng một bài lên page. Trả (post_id, link)."""
    tok = page.get("token") or ""
    if not tok:
        raise FBError("Page chưa có token – quản trị kết nối lại Facebook")
    images = [i for i in images or [] if i][:10]
    if not images:
        pid = _fb("POST", f"{page['page_id']}/feed", data={"message": text, "access_token": tok}).get("id")
    elif len(images) == 1:
        data, files = _photo(images[0])
        j = _fb("POST", f"{page['page_id']}/photos", data={**data, "message": text, "access_token": tok}, files=files)
        pid = j.get("post_id") or j.get("id")
    else:
        data = {"message": text, "access_token": tok}
        for i, img in enumerate(images):              # ảnh chưa đăng, gom vào một bài nhiều ảnh
            d, files = _photo(img)
            fid = _fb("POST", f"{page['page_id']}/photos", data={**d, "published": "false", "access_token": tok}, files=files)["id"]
            data[f"attached_media[{i}]"] = json.dumps({"media_fbid": fid})
        pid = _fb("POST", f"{page['page_id']}/feed", data=data).get("id")
    if not pid:
        raise FBError("Facebook không trả mã bài viết")
    link = ""
    try:
        link = _fb("GET", str(pid), params={"fields": "permalink_url", "access_token": tok}).get("permalink_url") or ""
    except FBError as e:
        log.info("permalink %s: %s", pid, e)
    return str(pid), link or f"https://www.facebook.com/{pid}"


# ---------------------------------------------------------------------------
# Đăng / nhắc theo giờ (vòng nền; bản thử không chạy vòng nền)
# ---------------------------------------------------------------------------
def publish(post_id, by="tự động"):
    """Đăng một bài fanpage. Giữ chỗ bằng UPDATE … WHERE status IN (approved, failed) để không đăng trùng."""
    with db.cursor() as con:
        if not con.execute("UPDATE fbp_posts SET status='posting', error='' WHERE id=? AND kind='page' AND status IN ('approved','failed')",
                           (post_id,)).rowcount:
            return None
    p = db.one("SELECT * FROM fbp_posts WHERE id=?", (post_id,))
    page = db.one("SELECT * FROM fbp_pages WHERE page_id=?", (p["target"],))
    try:
        if not page:
            raise FBError("Page không còn trong danh sách – kết nối lại Facebook")
        if config.TEST_MODE:
            fid, link, note = f"THU-{post_id}", "", "Bản thử – không đăng thật lên Facebook"
        else:
            (fid, link), note = fb_publish(page, p["text"], _j(p["images"], [])), ""
        t = _iso(_now())
        with db.cursor() as con:
            con.execute("UPDATE fbp_posts SET status='posted', fb_id=?, link=?, error=?, posted=?, updated=?, updated_by=? WHERE id=?",
                        (fid, link, note, t, t, by, post_id))
        return True
    except FBError as e:
        t = _iso(_now())
        with db.cursor() as con:
            con.execute("UPDATE fbp_posts SET status='failed', error=?, updated=?, updated_by=? WHERE id=?", (str(e)[:500], t, by, post_id))
        live.emit("dangbai", text=f"Đăng bài lên {(page or {}).get('name') or 'fanpage'} lỗi: {e}"[:300],
                  notify=sorted(approvers_of("page", p["target"])))
        return False


def publish_due(now=None):
    now = now or _now()
    with db.cursor() as con:
        con.execute("UPDATE fbp_posts SET status='failed', error=? WHERE kind='page' AND status='approved' AND at<?",
                    (f"Quá giờ đăng hơn {LATE_HOURS} tiếng (máy chủ tắt?) – chọn giờ mới rồi duyệt lại", _iso(now - timedelta(hours=LATE_HOURS))))
    n = 0
    for p in db.rows("SELECT id FROM fbp_posts WHERE kind='page' AND status='approved' AND at<=? ORDER BY at", (_iso(now),)):
        if publish(p["id"]):
            n += 1
    return n


def remind_due(now=None):
    now = now or _now()
    rows = db.rows("""SELECT p.*, COALESCE(pr.full_name, pr.name, '') pname FROM fbp_posts p LEFT JOIN products pr ON pr.code=p.product
                      WHERE p.kind='group' AND p.status='approved' AND COALESCE(p.reminded,'')='' AND p.at<=? AND p.at>=? ORDER BY p.at""",
                   (_iso(now), _iso(now - timedelta(hours=LATE_HOURS))))
    for p in rows:
        with db.cursor() as con:
            con.execute("UPDATE fbp_posts SET reminded=? WHERE id=?", (_iso(now), p["id"]))
        live.emit("dangbai", text=f"⏰ Tới giờ đăng bài nhóm ({p['at'][11:16]}){': ' + p['pname'] if p['pname'] else ''} – "
                                  "mở Đăng bài › Bài của tôi để chép nội dung và ảnh", notify=[p["target"]])
    return len(rows)


def auto_plan(now=None):
    """Tới giờ soạn (mặc định 16h): soạn bài nháp cho NGÀY MAI một lần, báo người duyệt."""
    now, c = now or _now(), cfg()
    if not c["auto_draft"] or now.hour < int(c["draft_hour"]):
        return None
    day = (now.date() + timedelta(days=1)).isoformat()
    if str(date.fromisoformat(day).isoweekday()) in str(c["days_off"]) or (db.get_meta("fbp_planned_day") or "") >= day:
        return None
    db.set_meta("fbp_planned_day", day)            # đánh dấu trước: lỗi giữa chừng cũng không soạn lặp
    res = plan_day(day)
    if res["created"]:
        who = set()
        for r in db.rows("SELECT DISTINCT kind, target FROM fbp_posts WHERE d=? AND status='draft'", (day,)):
            who |= approvers_of(r["kind"], r["target"])
        if who:
            live.emit("dangbai", text=f"Có {res['created']} bài đăng ngày {day[8:10]}/{day[5:7]} chờ duyệt", notify=sorted(who))
    return res


def zalo_due(now=None):
    """Bài đã duyệt có nơi đăng "Nhóm Zalo": tới giờ gửi qua máy Zalo (zalo.py; bản thử không gửi)."""
    from . import zalo
    return zalo.post_due(now)


def tick(zalo=True):
    with _lock:
        for fn in (auto_plan, publish_due, remind_due):
            try:
                fn()
            except Exception:                          # một phần lỗi không làm dừng phần khác
                log.exception("dangbai %s", fn.__name__)
    if zalo:                                           # gửi nhóm Zalo chạy lâu (vài phút / bài): ngoài _lock, không làm trễ đăng fanpage
        try:
            zalo_due()
        except Exception:
            log.exception("dangbai zalo_due")


def start():
    def loop():
        time.sleep(90)
        while True:
            tick(zalo=False)
            time.sleep(60)

    def zloop():                                       # luồng riêng gửi bài vào nhóm Zalo (một bài có thể mất vài phút)
        time.sleep(100)
        while True:
            try:
                zalo_due()
            except Exception:
                log.exception("dangbai zalo_due")
            time.sleep(60)
    threading.Thread(target=loop, daemon=True, name="dangbai").start()
    threading.Thread(target=zloop, daemon=True, name="dangbai-zalo").start()


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def _names():
    pages = {p["page_id"]: p["name"] for p in db.rows("SELECT page_id, name FROM fbp_pages")}
    users = {u["username"]: u["display_name"] or u["username"] for u in db.rows("SELECT username, display_name FROM crm_users")}
    prods = {p["code"]: p["full_name"] or p["name"] for p in db.rows("SELECT code, name, full_name FROM products WHERE COALESCE(code,'')<>''")}
    return pages, users, prods


def _out(p, u, names):
    pages, users, prods = names
    return {**p, "images": _j(p["images"], []), "status_text": STATUS.get(p["status"], p["status"]),
            "zl_groups": _j(p.get("zl_groups"), []) or [], "zl_result": _j(p.get("zl_result"), []) or [],
            "target_name": pages.get(p["target"], p["target"]) if p["kind"] == "page" else users.get(p["target"], p["target"]),
            "product_name": prods.get(p["product"], ""), "can_edit": can_edit(u, p), "can_approve": can_approve(u, p),
            "can_done": p["kind"] == "group" and (p["target"] == u["username"] or can_approve(u, p))}


def _get(pid, u):
    p = db.one("SELECT * FROM fbp_posts WHERE id=?", (pid,))
    if not p or not can_view(u, p):
        raise HTTPException(404, "Không tìm thấy bài")
    return p


def _images(v):
    out = []
    for x in v or []:
        x = str(x).strip()
        if re.fullmatch(r"/api/files/[A-Za-z0-9_-]{20,40}\.(jpg|png|webp)", x) or re.match(r"^https://\S+$", x):
            out.append(x[:1000])
    return out[:10]


@router.get("")
def home(user=Depends(current_user)):
    c = cfg()
    me = db.one("SELECT * FROM fbp_people WHERE username=?", (user["username"],))
    return {"staff": staff(user), "full": full(user), "admin": is_admin(user), "ai": bool(db.get_meta("ai_key")), "test_mode": config.TEST_MODE,
            "status": STATUS, "tags": TAGS, "draft_hour": c["draft_hour"], "group_approve": bool(c["group_approve"]),
            "me": {"in": bool(me and me["active"]), "signature": (me or {}).get("signature") or "", "groups": (me or {}).get("groups") or "",
                   "slots": (me or {}).get("slots") or ""},
            "pages": [{"page_id": p["page_id"], "name": p["name"], "active": p["active"]}
                      for p in db.rows("SELECT page_id, name, active FROM fbp_pages ORDER BY name")],
            "people": [{"username": r["username"], "name": r["nm"]} for r in db.rows(
                """SELECT f.username, COALESCE(NULLIF(c.display_name,''), c.username) nm FROM fbp_people f
                   JOIN crm_users c ON c.username=f.username WHERE f.active=1 ORDER BY nm""")]}


@router.put("/me")
async def me_save(request: Request, user=Depends(current_user)):
    """Người tham gia tự sửa chữ ký cuối bài và danh sách nhóm hay đăng."""
    b = await request.json()
    with db.cursor() as con:
        if not con.execute("UPDATE fbp_people SET signature=?, groups=?, updated=?, updated_by=? WHERE username=?",
                           (str(b.get("signature") or "")[:500], str(b.get("groups") or "")[:4000], _iso(_now()), user["username"],
                            user["username"])).rowcount:
            raise HTTPException(400, "Bạn chưa có trong danh sách đăng bài nhóm – nhờ quản lý thêm ở tab Cài đặt")
    return {"ok": True}


@router.get("/posts")
def posts_list(request: Request, user=Depends(current_user)):
    q = request.query_params
    d1 = q.get("from") or _now().date().isoformat()
    d2 = q.get("to") or d1
    sql, args = "SELECT * FROM fbp_posts WHERE d BETWEEN ? AND ?", [d1, d2]
    if q.get("kind") in ("page", "group"):
        sql += " AND kind=?"
        args.append(q["kind"])
    if q.get("mine"):
        sql += " AND kind='group' AND target=?"
        args.append(user["username"])
    names = _names()
    return {"posts": [_out(p, user, names) for p in db.rows(sql + " ORDER BY at, id", args) if can_view(user, p)]}


@router.post("/posts")
async def post_create(request: Request, user=Depends(current_user)):
    b = await request.json()
    kind, target, at = b.get("kind"), str(b.get("target") or ""), str(b.get("at") or "")
    if not staff(user):
        kind, target = "group", user["username"]          # sale chỉ tự thêm bài nhóm của mình
    if kind == "page" and not db.one("SELECT 1 FROM fbp_pages WHERE page_id=?", (target,)):
        raise HTTPException(400, "Fanpage không tồn tại")
    if kind == "group" and not db.one("SELECT 1 FROM crm_users WHERE username=? AND COALESCE(active,1)=1", (target,)):
        raise HTTPException(400, "Nhân viên không tồn tại")
    if kind not in ("page", "group"):
        raise HTTPException(400, "Loại bài không đúng")
    if not AT_RE.match(at):
        raise HTTPException(400, "Giờ đăng không đúng")
    p = {"kind": kind, "target": target, "status": "draft"}
    if not can_edit(user, p):
        raise HTTPException(403, "Bạn không thêm bài cho nơi này được")
    text = str(b.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Chưa có nội dung")
    t = _iso(_now())
    with db.cursor() as con:
        pid = con.execute("""INSERT INTO fbp_posts(kind,target,d,at,product,text,images,status,created,created_by)
                             VALUES(?,?,?,?,?,?,?,'draft',?,?)""",
                          (kind, target, at[:10], at, str(b.get("product") or "")[:60], text[:6000], json.dumps(_images(b.get("images"))),
                           t, user["username"])).lastrowid
    return {"ok": True, "id": pid}


@router.put("/posts/{pid}")
async def post_update(pid: int, request: Request, user=Depends(current_user)):
    p, b = _get(pid, user), await request.json()
    if not can_edit(user, p):
        raise HTTPException(403, "Không sửa được bài này")
    at = str(b.get("at") or p["at"])
    if not AT_RE.match(at):
        raise HTTPException(400, "Giờ đăng không đúng")
    text = str(b["text"] if b.get("text") is not None else p["text"]).strip()
    if not text:
        raise HTTPException(400, "Chưa có nội dung")
    imgs = _images(b["images"]) if "images" in b else _j(p["images"], [])
    status = "draft" if p["status"] == "failed" or not can_approve(user, p) else p["status"]   # sale sửa → duyệt lại
    with db.cursor() as con:
        con.execute("""UPDATE fbp_posts SET at=?, d=?, text=?, images=?, product=?, status=?, error=CASE WHEN ?='draft' THEN '' ELSE error END,
                       reminded=CASE WHEN at<>? THEN '' ELSE reminded END, updated=?, updated_by=? WHERE id=?""",
                    (at, at[:10], text[:6000], json.dumps(imgs), str(b.get("product", p["product"]) or "")[:60], status, status, at,
                     _iso(_now()), user["username"], pid))
    return {"ok": True}


@router.post("/posts/delete/{pid}")
def post_delete(pid: int, user=Depends(current_user)):
    p = _get(pid, user)
    if p["status"] in ("posting", "posted") or not can_edit(user, p):
        raise HTTPException(403, "Không xoá được bài này")
    with db.cursor() as con:
        con.execute("DELETE FROM fbp_posts WHERE id=?", (pid,))
    return {"ok": True}


def _approve(p, u):
    if not can_approve(u, p):
        raise HTTPException(403, "Bạn không có quyền duyệt bài này")
    if p["status"] not in ("draft", "failed"):
        raise HTTPException(400, f"Bài đang ở trạng thái {STATUS.get(p['status'])}")
    if p["kind"] == "page" and p["at"] < _iso(_now() - timedelta(minutes=5)):
        raise HTTPException(400, "Giờ đăng đã qua – sửa giờ rồi duyệt lại (hoặc bấm Đăng ngay)")
    with db.cursor() as con:
        con.execute("UPDATE fbp_posts SET status='approved', error='', approved=?, approved_by=? WHERE id=?",
                    (_iso(_now()), u["username"], p["id"]))


@router.post("/posts/approve")
async def posts_approve(request: Request, user=Depends(current_user)):
    ok, errs = 0, []
    for pid in (await request.json()).get("ids") or []:
        p = db.one("SELECT * FROM fbp_posts WHERE id=?", (int(pid),))
        if not p:
            continue
        try:
            _approve(p, user)
            ok += 1
        except HTTPException as e:
            errs.append(f"{p['at'][11:16]} {e.detail}")
    return {"ok": ok, "errors": errs}


@router.post("/posts/{pid}/{action}")
async def post_action(pid: int, action: str, request: Request, user=Depends(current_user)):
    p = _get(pid, user)
    try:
        b = await request.json()
    except ValueError:
        b = {}
    t = _iso(_now())
    mine = p["kind"] == "group" and p["target"] == user["username"]
    with db.cursor() as con:
        if action == "approve":
            pass
        elif action == "unapprove":
            if not can_approve(user, p) or p["status"] != "approved":
                raise HTTPException(400, "Không bỏ duyệt được")
            con.execute("UPDATE fbp_posts SET status='draft', approved='', approved_by='' WHERE id=?", (pid,))
        elif action == "skip":
            if not (can_edit(user, p) or mine) or p["status"] in ("posting", "posted"):
                raise HTTPException(400, "Không bỏ qua được bài này")
            con.execute("UPDATE fbp_posts SET status='skipped', error=?, updated=?, updated_by=? WHERE id=?",
                        (str(b.get("reason") or "")[:300], t, user["username"], pid))
        elif action == "restore":
            if not can_approve(user, p) or p["status"] != "skipped":
                raise HTTPException(400, "Không khôi phục được")
            con.execute("UPDATE fbp_posts SET status='draft', error='' WHERE id=?", (pid,))
        elif action == "done":                         # sale báo đã đăng vào nhóm
            if p["kind"] != "group" or not (mine or can_approve(user, p)):
                raise HTTPException(403, "Không có quyền")
            if p["status"] not in ("approved", "posted"):
                raise HTTPException(400, "Bài chưa được duyệt")
            link = str(b.get("link") or "").strip()
            if not re.match(r"^https?://\S+$", link):
                raise HTTPException(400, "Dán link bài đã đăng (bắt đầu bằng https://)")
            con.execute("UPDATE fbp_posts SET status='posted', link=?, posted=?, updated=?, updated_by=? WHERE id=?",
                        (link[:1000], t, t, user["username"], pid))
        elif action == "undone":
            if p["kind"] != "group" or p["status"] != "posted" or not (mine or can_approve(user, p)):
                raise HTTPException(400, "Không đổi được")
            con.execute("UPDATE fbp_posts SET status='approved', link='', posted='' WHERE id=?", (pid,))
        elif action != "publish":
            raise HTTPException(404, "Thao tác không có")
    if action == "approve":
        _approve(p, user)
    elif action == "publish":                          # đăng ngay lên fanpage
        if p["kind"] != "page" or not can_approve(user, p):
            raise HTTPException(403, "Không có quyền đăng bài này")
        if p["status"] not in ("draft", "approved", "failed"):
            raise HTTPException(400, f"Bài đang ở trạng thái {STATUS.get(p['status'])}")
        with db.cursor() as con:
            con.execute("UPDATE fbp_posts SET status='approved', approved=?, approved_by=? WHERE id=?", (t, user["username"], pid))
        ok = publish(pid, by=user["username"])
        q = db.one("SELECT error, link FROM fbp_posts WHERE id=?", (pid,))
        if not ok:
            raise HTTPException(502, q["error"] or "Đăng không thành công")
        return {"ok": True, "link": q["link"], "note": q["error"]}
    return {"ok": True}


@router.post("/plan")
async def plan(request: Request, user=Depends(current_user)):
    if not staff(user):
        raise HTTPException(403, "Chỉ người duyệt bài được soạn bài")
    b = await request.json()
    day = str(b.get("d") or (_now().date() + timedelta(days=1)).isoformat())
    try:
        date.fromisoformat(day)
    except ValueError:
        raise HTTPException(400, "Ngày không đúng")
    if day < _now().date().isoformat():
        raise HTTPException(400, "Không soạn cho ngày đã qua")
    only = None
    if not full(user):                                 # trưởng nhóm / người duyệt page: chỉ nơi mình phụ trách
        only = _my_pages(user) | (_team_users(user) or set())
        if not only:
            raise HTTPException(403, "Bạn chưa phụ trách page / sale nào")
    return plan_day(day, only=only, force=bool(b.get("force")), by=user["username"])


@router.get("/stats")
def stats(request: Request, user=Depends(current_user)):
    q, today = request.query_params, _now().date()
    d1 = q.get("from") or (today - timedelta(days=today.weekday())).isoformat()
    d2 = q.get("to") or today.isoformat()
    now = _iso(_now())
    pages, users, _ = _names()
    sales, pgs = {}, {}
    for p in db.rows("SELECT * FROM fbp_posts WHERE d BETWEEN ? AND ? AND status<>'skipped'", (d1, d2)):
        if not can_view(user, p):
            continue
        if p["kind"] == "group":
            r = sales.setdefault(p["target"], {"who": users.get(p["target"], p["target"]), "total": 0, "posted": 0, "missed": 0, "draft": 0})
        else:
            r = pgs.setdefault(p["target"], {"who": pages.get(p["target"], p["target"]), "total": 0, "posted": 0, "failed": 0, "draft": 0})
        r["total"] += 1
        if p["status"] == "posted":
            r["posted"] += 1
        elif p["status"] == "draft":
            r["draft"] += 1
        elif p["kind"] == "page" and p["status"] == "failed":
            r["failed"] += 1
        elif p["kind"] == "group" and p["status"] == "approved" and p["at"] < now:
            r["missed"] += 1
    key = lambda r: fold(r["who"])                      # noqa: E731
    return {"from": d1, "to": d2, "sales": sorted(sales.values(), key=key), "pages": sorted(pgs.values(), key=key)}


@router.get("/products")
def products_list(request: Request, user=Depends(current_user)):
    if not staff(user):
        raise HTTPException(403, "Chỉ người duyệt bài xem được")
    q = fold(request.query_params.get("q") or "").strip()
    tag = request.query_params.get("tag") or ""
    items = [p for p in products(include_off=True)
             if (not q or q in fold(f"{p['name']} {p['code']} {p['category']} {p['trade_mark']}")) and (not tag or tag in p["tags"])]
    lim = max(1, min(2000, int(request.query_params.get("limit") or 300)))
    return {"products": items[:lim], "total": len(items)}


@router.post("/products")
async def products_save(request: Request, user=Depends(current_user)):
    """Ghi chú bán hàng / nhãn thêm / tắt đăng / ảnh riêng cho một mã hàng (tên, giá, tồn theo KiotViet)."""
    if not staff(user):
        raise HTTPException(403, "Chỉ người duyệt bài sửa được")
    b = await request.json()
    code = str(b.get("code") or "").strip()
    if not db.one("SELECT 1 FROM products WHERE code=?", (code,)):
        raise HTTPException(404, "Không có mã hàng này")
    tags = ",".join(sorted(t for t in _csv(b.get("tags")) if t in TAGS))
    with db.cursor() as con:
        con.execute("""INSERT INTO fbp_products(code,note,tags,off,images,updated,updated_by) VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(code) DO UPDATE SET note=excluded.note, tags=excluded.tags, off=excluded.off, images=excluded.images,
                       updated=excluded.updated, updated_by=excluded.updated_by""",
                    (code, str(b.get("note") or "")[:2000], tags, 1 if b.get("off") else 0, json.dumps(_images(b.get("images"))),
                     _iso(_now()), user["username"]))
    return {"ok": True}


# ---- Cài đặt (quản trị / quyền quản lý dữ liệu; kết nối Facebook chỉ quản trị) ----
@router.get("/setup")
def setup(user=Depends(current_user)):
    _need_full(user)
    app_ = _j(db.get_meta("fbp_app"), {}) or {}
    people = {r["username"]: r for r in db.rows("SELECT * FROM fbp_people")}
    cand = db.rows("""SELECT username, COALESCE(NULLIF(display_name,''), username) name, role, sale_name FROM crm_users
                      WHERE COALESCE(active,1)=1 AND role IN ('sale','lead') ORDER BY name""")
    cand += [{"username": u, "name": u, "role": "", "sale_name": ""} for u in people if u not in {c["username"] for c in cand}]
    teams = {r["sale"]: r["team"] for r in db.rows("SELECT sale, team FROM teams")}
    return {"cfg": cfg(), "app_id": app_.get("app_id", ""), "has_secret": bool(app_.get("app_secret")),
            "pages": [{k: p[k] for k in ("page_id", "name", "active", "slots", "topic", "style", "footer", "approvers", "updated")}
                      | {"has_token": bool(p["token"])} for p in db.rows("SELECT * FROM fbp_pages ORDER BY name")],
            "people": [{**c, "team": teams.get(c.get("sale_name") or "", ""), "in": bool(people.get(c["username"], {}).get("active")),
                        **{k: (people.get(c["username"]) or {}).get(k) or "" for k in ("slots", "topic", "signature", "groups")}}
                       for c in cand],
            "approvers": db.rows("""SELECT username, COALESCE(NULLIF(display_name,''), username) name FROM crm_users
                                    WHERE COALESCE(active,1)=1 AND role<>'sale' ORDER BY name""")}


@router.put("/setup/cfg")
async def setup_cfg(request: Request, user=Depends(current_user)):
    _need_full(user)
    b, c = await request.json(), cfg()
    for k in ("auto_draft", "group_approve", "show_price"):
        if k in b:
            c[k] = 1 if b[k] else 0
    if "draft_hour" in b:
        try:
            c["draft_hour"] = max(0, min(23, int(b["draft_hour"])))
        except (TypeError, ValueError):
            raise HTTPException(400, "Giờ soạn không đúng")
    if "days_off" in b:
        c["days_off"] = "".join(sorted({ch for ch in str(b["days_off"]) if ch in "1234567"}))
    for k in ("brand_info", "brand_tone"):
        if k in b:
            c[k] = str(b[k] or "").strip()[:2000]
    if b.get("fb_version") and re.fullmatch(r"v\d{2}\.\d", str(b["fb_version"])):
        c["fb_version"] = b["fb_version"]
    db.set_meta("fbp_cfg", json.dumps(c, ensure_ascii=False))
    return {"ok": True}


@router.put("/setup/page/{page_id}")
async def setup_page(page_id: str, request: Request, user=Depends(current_user)):
    _need_full(user)
    b = await request.json()
    with db.cursor() as con:
        if not con.execute("""UPDATE fbp_pages SET active=?, slots=?, topic=?, style=?, footer=?, approvers=?, updated=?, updated_by=?
                              WHERE page_id=?""",
                           (1 if b.get("active") else 0, ",".join(parse_slots(b.get("slots"))), str(b.get("topic") or "")[:500],
                            str(b.get("style") or "")[:1000], str(b.get("footer") or "")[:1000], ",".join(sorted(_csv(b.get("approvers")))),
                            _iso(_now()), user["username"], page_id)).rowcount:
            raise HTTPException(404, "Không có page này")
    return {"ok": True}


@router.post("/setup/page/{page_id}/delete")
def setup_page_delete(page_id: str, user=Depends(current_user)):
    if not is_admin(user):
        raise HTTPException(403, "Chỉ quản trị gỡ page")
    if db.one("SELECT 1 FROM fbp_posts WHERE kind='page' AND target=? AND status IN ('approved','posting')", (page_id,)):
        raise HTTPException(400, "Page còn bài đã duyệt chờ đăng – bỏ duyệt các bài đó trước")
    with db.cursor() as con:
        con.execute("DELETE FROM fbp_posts WHERE kind='page' AND target=? AND status IN ('draft','failed','skipped')", (page_id,))
        con.execute("DELETE FROM fbp_pages WHERE page_id=?", (page_id,))
    return {"ok": True}


@router.put("/setup/people")
async def setup_people(request: Request, user=Depends(current_user)):
    """Thêm / sửa một người đăng bài nhóm: bật, giờ đăng, nhóm hàng, chữ ký, nhóm hay đăng."""
    _need_full(user)
    b = await request.json()
    u = str(b.get("username") or "")
    if not db.one("SELECT 1 FROM crm_users WHERE username=?", (u,)):
        raise HTTPException(404, "Không có tài khoản này")
    with db.cursor() as con:
        con.execute("""INSERT INTO fbp_people(username,active,slots,topic,signature,groups,updated,updated_by) VALUES(?,?,?,?,?,?,?,?)
                       ON CONFLICT(username) DO UPDATE SET active=excluded.active, slots=excluded.slots, topic=excluded.topic,
                       signature=excluded.signature, groups=excluded.groups, updated=excluded.updated, updated_by=excluded.updated_by""",
                    (u, 1 if b.get("in") else 0, ",".join(parse_slots(b.get("slots"))), str(b.get("topic") or "")[:500],
                     str(b.get("signature") or "")[:500], str(b.get("groups") or "")[:4000], _iso(_now()), user["username"]))
    return {"ok": True}


@router.post("/fb/connect")
async def fb_connect_api(request: Request, user=Depends(current_user)):
    if not is_admin(user):
        raise HTTPException(403, "Chỉ quản trị kết nối Facebook")
    b = await request.json()
    old = _j(db.get_meta("fbp_app"), {}) or {}
    app_id = str(b.get("app_id") or old.get("app_id") or "").strip()
    secret = str(b.get("app_secret") or old.get("app_secret") or "").strip()
    tok = str(b.get("user_token") or "").strip()
    if not tok:
        raise HTTPException(400, "Dán token người dùng lấy ở Graph API Explorer")
    try:
        return {"ok": True, "pages": fb_connect(app_id, secret, tok)}
    except FBError as e:
        raise HTTPException(400, str(e))
