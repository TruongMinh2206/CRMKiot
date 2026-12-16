"""Cảnh báo chỉ số và bản tin sáng của Trợ lý ảo LB.

- metric_alerts(user): các chỉ số cần chú ý, tính thẳng từ dữ liệu (không qua AI) theo phạm vi xem của người hỏi:
  doanh số chậm so với chỉ tiêu / tụt so với kỳ trước, công nợ quá hạn, hàng cận date / hết hàng, khách giá trị ngừng mua,
  việc giao nội bộ quá hạn, khách mới chờ chia sale, đơn từ chờ duyệt, hợp đồng sắp hết hạn.
- Bản tin sáng: mỗi ngày từ giờ cài đặt (mặc định 8h) CRM gom số liệu + cảnh báo, nhờ Claude viết thành bản tin ngắn cho
  từng người nhận (meta brief_users), lưu bảng ai_brief, hiện trong khung trợ lý và gửi Zalo (các cuộc trò chuyện đã nhắn
  "bản tin" cho bot, meta brief_zalo). Chưa có khoá API thì vẫn có bản tin dạng liệt kê.
"""
import calendar
import json
import logging
import re
import threading
import time
from datetime import timedelta

from . import db, reports, work
from .main_auth import resolve

log = logging.getLogger("ai_brief")
LEVELS = {"bad": 0, "warn": 1, "info": 2}


def _vnd(v):
    v = float(v or 0)
    if abs(v) >= 1e9:
        return f"{v / 1e9:.2f} tỷ".replace(".", ",")
    if abs(v) >= 1e6:
        return f"{v / 1e6:.1f} triệu".replace(".", ",")
    return f"{v:,.0f} đ".replace(",", ".")


# ---------------------------------------------------------------------------
# Cảnh báo chỉ số
# ---------------------------------------------------------------------------
def _pace_alerts(today):
    """Doanh số tháng này so với chỉ tiêu theo tiến độ ngày, và so với cùng kỳ trước."""
    out = []
    m1 = today.replace(day=1)
    days = calendar.monthrange(today.year, today.month)[1]
    pace = today.day / days
    b = reports.sales_board(m1.isoformat(), today.isoformat(), db.get_meta("report_basis") or "accounting")
    tot = sum(r.get("total") or 0 for r in b["rows"])
    tg = sum(r.get("target") or 0 for r in b["rows"])
    if tg and today.day >= 5:
        pct = tot / tg * 100
        if pct < pace * 100 * 0.9:
            out.append({"key": "pace_all", "level": "bad" if pct < pace * 100 * 0.75 else "warn", "href": "#board",
                        "title": "Doanh số tháng đang chậm so với chỉ tiêu",
                        "note": f"đạt {pct:.0f}% chỉ tiêu ({_vnd(tot)} / {_vnd(tg)}), theo tiến độ ngày {today.day}/{days} phải khoảng {pace * 100:.0f}%"})
    slow = []
    for g in b.get("teams") or []:
        if g.get("target") and today.day >= 5 and (g.get("pct") or 0) < pace * 100 * 0.8:
            slow.append(f"{g['team']} {g.get('pct') or 0:.0f}%")
    if slow:
        out.append({"key": "pace_team", "level": "warn", "n": len(slow), "href": "#board", "title": "Team chậm tiến độ chỉ tiêu",
                    "note": f"phải khoảng {pace * 100:.0f}% theo ngày: " + ", ".join(slow[:6])})
    drop = [g for g in b.get("teams") or [] if g.get("growth") is not None and g["growth"] <= -20 and (g.get("prev") or 0) > 0]
    if drop:
        out.append({"key": "team_drop", "level": "warn", "n": len(drop), "href": "#board", "title": "Team giảm doanh số so với kỳ trước",
                    "note": ", ".join(f"{g['team']} {g['growth']:.0f}%" for g in sorted(drop, key=lambda g: g["growth"])[:6])})
    return out


def _engage_wait(today, seen=None):
    """Khách mới gom từ Facebook quá 2 ngày chưa chia sale."""
    rows = db.rows("""SELECT m.id FROM care_members m JOIN care_campaigns c ON c.id=m.camp_id
                      WHERE c.kind='engage' AND COALESCE(c.closed,0)=0 AND COALESCE(m.sale,'')=''
                      AND COALESCE(m.stage,'') NOT IN ('order','drop') AND substr(COALESCE(m.created,''),1,10) <= ?""",
                   ((today - timedelta(days=2)).isoformat(),))
    if not rows:
        return []
    return [{"key": "engage_wait", "level": "warn", "n": len(rows), "href": "#leads", "title": "Khách mới chờ chia sale",
             "note": "gom vào từ hơn 2 ngày trước, chưa có sale làm quen"}]


def _work_overdue(user):
    """Việc giao nội bộ quá hạn (người xem được việc cả công ty thấy theo phòng, còn lại thấy phòng mình)."""
    now = work.now().strftime("%Y-%m-%dT%H:%M")
    q = "SELECT dept, COUNT(*) n FROM work_items WHERE status IN ('new','doing','revise') AND COALESCE(due_at,'')<>'' AND due_at < ?"
    p = [now]
    if not work._see_all(user):
        q += " AND dept=?"
        p.append(user.get("dept") or "-")
    rows = db.rows(q + " GROUP BY dept ORDER BY n DESC", p)
    n = sum(r["n"] for r in rows)
    if not n:
        return []
    return [{"key": "work_overdue", "level": "bad" if n >= 10 else "warn", "n": n, "href": "#work", "title": "Việc giao nội bộ quá hạn",
             "note": ", ".join(f"{r['dept']} {r['n']}" for r in rows[:6])}]


def _hr_alerts(user, today):
    from . import timesheet
    if not timesheet.mgr(user):
        return []
    out = []
    n = db.one("SELECT COUNT(*) n FROM ts_requests WHERE status='pending'")["n"]
    if n:
        out.append({"key": "ts_req", "level": "warn", "n": n, "href": "#timesheet", "title": "Đơn từ chờ duyệt",
                    "note": "nghỉ phép / đi muộn / quên chấm công chưa xử lý"})
    try:
        c = db.one("""SELECT COUNT(*) n FROM hr_contracts WHERE COALESCE("end",'')<>'' AND "end" BETWEEN ? AND ?
                      AND COALESCE(status,'') NOT IN ('ended','cancelled','Đã kết thúc')""",
                   (today.isoformat(), (today + timedelta(days=30)).isoformat()))["n"]
    except Exception:
        c = 0
    if c:
        out.append({"key": "contract", "level": "warn", "n": c, "href": "#hrm", "title": "Hợp đồng sắp hết hạn", "note": "trong 30 ngày tới"})
    return out


def metric_alerts(user):
    """Danh sách cảnh báo cho một người dùng, nặng trước nhẹ sau. Mỗi phần lỗi thì bỏ qua phần đó."""
    from . import ai, extras
    today = work.now().date()
    out = []
    parts = []
    if ai.biz(user):
        if ai.sees_all(user) and ai.has_page(user, "board", "overview", "kpi"):      # doanh số toàn công ty
            parts.append(lambda: _pace_alerts(today))
        parts.append(lambda: extras.alerts(user=user))
        parts.append(lambda: _engage_wait(today))
    parts += [lambda: _work_overdue(user), lambda: _hr_alerts(user, today)]
    for f in parts:
        try:
            out += f() or []
        except Exception:
            log.exception("metric alert")
    out.sort(key=lambda a: LEVELS.get(a.get("level"), 3))
    return out


def alerts_text(items):
    if not items:
        return "Không có cảnh báo nào."
    lines = []
    for a in items:
        x = a["title"] + (f": {a['n']}" if a.get("n") else "")
        if a.get("amount"):
            x += f" ({_vnd(a['amount'])})"
        if a.get("note"):
            x += f" — {a['note']}"
        lines.append(("🔴 " if a.get("level") == "bad" else "🟠 " if a.get("level") == "warn" else "🔵 ") + x)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Bản tin sáng
# ---------------------------------------------------------------------------
def recipients():
    try:
        u = json.loads(db.get_meta("brief_users") or "null")
    except ValueError:
        u = None
    if u is None:                                   # chưa cài: ban giám đốc
        u = [r["username"] for r in db.rows("SELECT username FROM crm_users WHERE role='bgd' AND COALESCE(active,1)=1")]
    return [x for x in u if x]


def zalo_chats():
    try:
        return json.loads(db.get_meta("brief_zalo") or "[]")
    except ValueError:
        return []


def _facts(user, today):
    """Số liệu cốt lõi gửi kèm cho Claude viết bản tin (chỉ phần người nhận được xem)."""
    from . import ai
    y = today - timedelta(days=1)
    m1 = today.replace(day=1)
    f = {"ngay": today.isoformat(), "thu": ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật"][today.weekday()]}
    if ai.sees_all(user) and ai.has_page(user, "board", "overview"):     # doanh số toàn công ty: chỉ người xem được toàn bộ
        try:
            b = reports.sales_board(m1.isoformat(), y.isoformat() if y >= m1 else today.isoformat(), db.get_meta("report_basis") or "accounting")
            f["doanh_so_thang_den_hom_qua"] = {"tong": sum(r.get("total") or 0 for r in b["rows"]),
                                               "chi_tieu": sum(r.get("target") or 0 for r in b["rows"]),
                                               "teams": [{k: g.get(k) for k in ("team", "total", "target", "pct", "growth")} for g in b.get("teams") or []]}
        except Exception:
            log.exception("brief board")
        try:
            s = reports.revenue_summary(y.isoformat(), y.isoformat(), None)
            f["hom_qua"] = {k: s.get(k) for k in ("revenue", "invoices", "customers", "returned") if k in s}
        except Exception:
            log.exception("brief yesterday")
    return f


BRIEF_GUIDE = """Bạn là Trợ lý ảo LB, viết BẢN TIN SÁNG cho lãnh đạo công ty LB Global (bán sỉ mỹ phẩm).
Viết tiếng Việt, xưng "em", gọi "anh/chị". Tối đa khoảng 15 dòng, đọc trong 1 phút trên điện thoại:
1. Một dòng chào kèm thứ, ngày.
2. Kết quả hôm qua và lũy kế tháng so chỉ tiêu (nếu có số liệu), team nổi bật / team chậm.
3. Các cảnh báo quan trọng nhất (tối đa 5), mỗi cảnh báo một dòng có con số cụ thể.
4. 2–3 việc nên làm hôm nay, cụ thể, dựa trên cảnh báo.
Chỉ dùng số liệu được cung cấp, không bịa. Tiền viết gọn (vd "156,2 triệu"). Không dùng bảng markdown; dùng gạch đầu dòng."""


def _write(user, facts, alerts):
    from . import ai
    data = json.dumps({"so_lieu": facts, "canh_bao": alerts}, ensure_ascii=False, default=str)
    if db.get_meta("ai_key"):
        try:
            return ai.complete(BRIEF_GUIDE, f"Người nhận: {user.get('display_name')}.\nDữ liệu (JSON):\n{data}", max_tokens=3000)
        except Exception:
            log.exception("brief write")
    d = facts.get("ngay", "")
    t = facts.get("thu", "") + " " + (f"{d[8:10]}/{d[5:7]}/{d[:4]}" if len(d) == 10 else d)
    lines = [f"Bản tin sáng {t}"]
    ds = facts.get("doanh_so_thang_den_hom_qua")
    if ds:
        lines.append(f"- Doanh số tháng đến hôm qua: {_vnd(ds['tong'])}" + (f" / chỉ tiêu {_vnd(ds['chi_tieu'])}" if ds.get("chi_tieu") else ""))
    lines.append(alerts_text(alerts))
    return "\n".join(lines)


def generate(username, force=False, user=None):
    """Tạo bản tin hôm nay cho một người (đã có thì trả lại, trừ khi force). Trả về dòng ai_brief.
    user: truyền sẵn khi người đó là tài khoản quản trị gốc (không có trong crm_users)."""
    today = work.now().date()
    old = db.one("SELECT * FROM ai_brief WHERE username=? AND d=? ORDER BY id DESC LIMIT 1", (username, today.isoformat()))
    if old and not force:
        return old
    user = user or resolve(username)
    if not user:
        return None
    alerts = metric_alerts(user)
    facts = _facts(user, today)
    text = _write(user, facts, alerts)
    with db.cursor() as con:
        bid = con.execute("INSERT INTO ai_brief(d,username,text,data,created) VALUES(?,?,?,?,?)",
                          (today.isoformat(), username, text, json.dumps({"alerts": alerts, "facts": facts}, ensure_ascii=False, default=str),
                           work.now().isoformat(timespec="minutes"))).lastrowid
    try:
        from . import live
        live.emit("ai", None, "Trợ lý ảo LB", "Bản tin sáng đã sẵn sàng — mở khung Trợ lý ảo LB để xem", username, notify=[username])
    except Exception:
        pass
    return db.one("SELECT * FROM ai_brief WHERE id=?", (bid,))


def _plain(text):
    """Bỏ định dạng markdown cho tin Zalo."""
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", text or "")
    t = re.sub(r"^#+\s*", "", t, flags=re.M)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", t)
    return t.strip()


def send_zalo(text):
    """Gửi bản tin tới các cuộc trò chuyện Zalo đã đăng ký. Trả về số tin gửi được."""
    from . import camnghi
    tok = db.get_meta("cn_token") or ""
    if not tok:
        return 0
    n = 0
    body = _plain(text)
    for c in zalo_chats():
        for i in range(0, len(body), 1900):                       # Zalo giới hạn độ dài một tin
            r = camnghi._zalo(tok, "sendMessage", {"chat_id": c["chat_id"], "text": body[i:i + 1900]})
            if not r.get("ok"):
                log.warning("zalo brief %s: %s", c.get("chat_id"), r)
                break
        else:
            n += 1
    return n


def hour():
    try:
        return max(0, min(23, int(db.get_meta("brief_hour") or 8)))
    except ValueError:
        return 8


def tick():
    """Gọi định kỳ: tới giờ thì tạo bản tin hôm nay cho từng người nhận và gửi Zalo một lần mỗi ngày."""
    if (db.get_meta("brief_on") or "1") != "1":
        return 0
    now = work.now()
    if now.hour < hour() or now.weekday() == 6:                    # Chủ nhật nghỉ
        return 0
    made = 0
    users = recipients()
    for u in users:
        if not db.one("SELECT 1 FROM ai_brief WHERE username=? AND d=?", (u, now.date().isoformat())):
            if generate(u):
                made += 1
    sent_key = now.date().isoformat()
    if users and zalo_chats() and db.get_meta("brief_zalo_sent") != sent_key:
        b = db.one("SELECT text FROM ai_brief WHERE username=? AND d=? ORDER BY id DESC LIMIT 1", (users[0], sent_key))
        if b:
            send_zalo(b["text"])
            db.set_meta("brief_zalo_sent", sent_key)
    return made


def start():
    def loop():
        time.sleep(60)
        while True:
            try:
                tick()
            except Exception:
                log.exception("brief tick")
            time.sleep(300)
    threading.Thread(target=loop, daemon=True, name="ai-brief").start()


def zalo_register(chat_id, name):
    """Ai nhắn "bản tin" cho bot Zalo (chat riêng) thì cuộc trò chuyện đó nhận bản tin sáng."""
    L = zalo_chats()
    if not any(c["chat_id"] == chat_id for c in L):
        L.append({"chat_id": chat_id, "name": name or chat_id, "at": work.now().isoformat(timespec="minutes")})
        db.set_meta("brief_zalo", json.dumps(L, ensure_ascii=False))
        return True
    return False
