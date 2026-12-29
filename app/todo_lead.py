"""To-do leader: việc riêng của trưởng nhóm sale theo 4 bước quản lý đội nhóm (khác To-do list sale — app/todo.py).

1. Thiết lập mục tiêu — tháng, hạn ngày lead_day (mặc định 05, ⚙ KPI tổng hợp): mọi sale trong team (không gồm trưởng nhóm, trưởng nhóm khác,
   sale không chấm KPI) đã có chỉ tiêu tháng ở KPI sale (kpi_targets, đặt trước hạn) → CRM tự chấm. Kết quả chốt lúc hết hạn (bảng tdl_auto):
   kế toán sửa chỉ tiêu sau đó không làm đổi kết quả.
2. Lên kế hoạch — kế hoạch tháng (hạn ngày 05: mục tiêu team, trọng tâm, phân việc từng sale) và kế hoạch tuần (thứ Hai) → BGĐ duyệt.
3. Bám sát & điều chỉnh — mỗi ngày làm việc: (a) to-do sale của team đã báo được chấm trong auto_hours giờ (⚙ KPI chấm điểm, mặc định 48;
   tính từ lần báo / sửa cuối như kpi_score, cộng một ngày cho mỗi ngày lễ / ngày trưởng nhóm nghỉ trong khoảng đó; theo lần chấm đầu —
   todo_checks.first_reviewed_at — nên chấm lại / sửa kết quả sau đó không thành trễ) → tự chấm, chốt vào tdl_auto khi ngày đó xong (hết hạn
   chấm và sale hết sửa báo cáo — đổi team sau đó không đổi kết quả); (b) xem báo cáo ngày của team (doanh số hôm qua so chỉ tiêu, tiến độ KPI, khách chờ
   trả lời chậm) và bấm "Đã xem" ngay trong ngày → tự chấm; thứ Sáu: check-in tuần (số tuần của team CRM điền sẵn, trưởng nhóm nhận xét +
   điều chỉnh) → BGĐ duyệt.
4. Review & rút kinh nghiệm — mỗi tuần: buổi review 1-1 với từng thành viên và / hoặc họp team (CRM đếm số thành viên đã 1-1) → BGĐ duyệt;
   mỗi tháng: gửi ít nhất một bài ở Bài Học (ls_posts) → tự chấm.

Ngày làm việc: thứ Hai – thứ Bảy, trừ ngày lễ và ngày trưởng nhóm nghỉ cả ngày (Bảng công) — như to-do / KPI sale (kpi_score.holidays,
off_days). Việc hằng ngày không tính ngày nghỉ; hạn tuần / tháng rơi vào ngày nghỉ thì lùi sang ngày làm việc kế tiếp trong kỳ, hết kỳ thì về
ngày làm việc gần nhất trước đó (review hạn thứ Bảy, nghỉ thứ Bảy → thứ Sáu; nghỉ cả kỳ thì không tính). Riêng đặt chỉ tiêu: hạn là ngày làm
việc gần nhất tới ngày lead_day (không lùi sang sau — sau ngày đó KPI sale khoá trưởng nhóm), đặt tới hết ngày lead_day vẫn tính kịp.
Trạng thái: na (không tính) | todo (còn hạn) | wait (đã nộp chờ duyệt / tự chấm còn chờ) | pass | fail.
BGĐ chấm đè được mọi việc (cả việc tự chấm; việc còn hạn chưa làm thì chưa chấm — chấm sớm sẽ khoá mẫu), CHƯA ĐẠT phải
ghi lý do. Mẫu đã nộp mà chưa ai duyệt sau auto_hours giờ tính từ
hạn (hoặc lúc nộp, nếu nộp sau hạn): nộp đúng hạn → tự ĐẠT, nộp trễ → CHƯA ĐẠT; review tuần cần 1-1 đủ thành viên hoặc có họp team.
% To-do leader tháng = ĐẠT / (ĐẠT + CHƯA ĐẠT). KPI: từ kpi_close.LEAD_TODO_FROM (01/2027) ba phần to-do của trưởng nhóm sale trong KPI
chấm điểm = % này (kpi_score); tháng trước đó giữ nguyên (to-do của trưởng nhóm tự ĐẠT). Danh sách việc ở meta todo_lead_cfg (quản lý sửa;
from = ngày bắt đầu tính chung, lead_from = ngày bắt đầu tính riêng của trưởng nhóm mới lên giữa tháng — việc có hạn trước đó không tính).
Quyền: trưởng nhóm sale xem / làm việc của mình; quản lý (todo.full — cả kế toán) xem mọi trưởng nhóm; CHỈ BGĐ + quản trị duyệt / chấm và sửa
danh sách việc (không tự chấm mình) — người dùng chốt 29/12 "CRM tự chấm + BGĐ duyệt", kế toán chỉ xem; sale không xem.
Nhắc (chuông + đẩy, không gửi Zalo; bản thử không nhắc): ngày 03 – 05 đặt chỉ tiêu và kế hoạch tháng, thứ Hai kế hoạch tuần, thứ Sáu check-in,
3 ngày cuối tháng bài học. Vòng nền (settle) chốt kết quả tự chấm vừa hết hạn mỗi 5 phút, không đợi có người mở trang.
"""
import json
import logging
import re
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import config, db, kpi_score, todo, work
from .main_auth import current_user, is_admin

log = logging.getLogger("todo_lead")
router = APIRouter(prefix="/api/todolead")
START = "2026-12-28"          # [MẶC ĐỊNH] bắt đầu tính To-do leader (⚙ sửa được) — việc có hạn trước ngày này không tính
STEPS = [(1, "Thiết lập mục tiêu"), (2, "Lên kế hoạch"), (3, "Bám sát & điều chỉnh"), (4, "Review & rút kinh nghiệm")]
FREQ = {"day": "Hằng ngày", "week": "Hằng tuần", "month": "Hằng tháng"}
WD = ["thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu", "thứ Bảy", "Chủ nhật"]
DEFAULT_ITEMS = [
    {"k": "targets", "step": 1, "freq": "month", "due": 5, "mode": "auto", "rule": "targets", "name": "Đặt chỉ tiêu tháng cho từng sale",
     "req": "Đặt chỉ tiêu tháng (doanh số / KH mới / KH có mua) cho mọi sale trong team ở KPI sale › Doanh số & chỉ tiêu — không gồm trưởng nhóm"},
    {"k": "plan_month", "step": 2, "freq": "month", "due": 5, "mode": "form", "form": "plan_month", "name": "Kế hoạch tháng của team",
     "req": "Mục tiêu team; sản phẩm / nhóm khách / chương trình trọng tâm; phân việc từng sale"},
    {"k": "plan_week", "step": 2, "freq": "week", "due": 0, "mode": "form", "form": "plan_week", "name": "Kế hoạch tuần",
     "req": "Thứ Hai: trọng tâm tuần của team và việc chính từng sale"},
    {"k": "grade_todo", "step": 3, "freq": "day", "mode": "auto", "rule": "grade", "name": "Chấm to-do của team trong 48 giờ",
     "req": "Mọi việc sale trong team đã báo ở To-do list sale được chấm ĐẠT / CHƯA ĐẠT trong 48 giờ"},
    {"k": "daily_report", "step": 3, "freq": "day", "mode": "auto", "rule": "confirm", "name": "Xem báo cáo ngày của team",
     "req": "Xem doanh số hôm qua so chỉ tiêu, tiến độ KPI, khách chờ trả lời chậm của team rồi bấm Đã xem ngay trong ngày"},
    {"k": "checkin", "step": 3, "freq": "week", "due": 4, "mode": "form", "form": "checkin", "name": "Check-in tuần",
     "req": "Thứ Sáu: xem số tuần của team (CRM điền sẵn), ghi nhận xét và điều chỉnh tuần tới"},
    {"k": "review", "step": 4, "freq": "week", "due": 5, "mode": "form", "form": "review", "name": "Review 1-1 / họp team",
     "req": "Trong tuần: review 1-1 với từng thành viên và / hoặc họp team, ghi nội dung và việc thống nhất"},
    {"k": "lesson", "step": 4, "freq": "month", "due": 0, "mode": "auto", "rule": "lesson", "name": "Bài học trong tháng",
     "req": "Gửi ít nhất 1 bài ở Quy trình › Bài Học trong tháng (rút kinh nghiệm của team)"},
]
# ô của từng mẫu: (khoá, nhãn, bắt buộc khi nộp). Kế hoạch tháng có thêm "assign" = {thành viên: việc} (cần ít nhất một dòng)
FIELDS = {"plan_month": [("goal", "Mục tiêu team tháng", True), ("focus", "Sản phẩm / nhóm khách / chương trình trọng tâm", True)],
          "plan_week": [("focus", "Trọng tâm tuần", True), ("tasks", "Việc chính từng sale", False), ("support", "Cần hỗ trợ", False)],
          "checkin": [("comment", "Nhận xét kết quả tuần", True), ("adjust", "Điều chỉnh tuần tới", True)],
          "note": [("content", "Nội dung", True)]}
REMIND = {"targets": (3, 9), "plan_month": (3, 9), "plan_week": (1, 9), "checkin": (1, 14), "lesson": (3, 9)}   # số ngày nhắc tới hạn (cả ngày hạn), giờ
LINK = "#tasks?tab=tdl"
MAX_TXT = 3000


# ---------------------------------------------------------------------------
# Tiện ích
# ---------------------------------------------------------------------------
def _dmy(s):
    s = str(s or "")
    return f"{s[8:10]}/{s[5:7]}" if len(s) >= 10 else s


def _mm(ym):
    return f"{ym[5:7]}/{ym[:4]}"


def monday(d):
    return d - timedelta(days=d.weekday())


def _month(ym):
    first = date.fromisoformat(ym + "-01")
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _plus(iso, hours):
    return work._iso(datetime.fromisoformat(iso[:16]) + timedelta(hours=hours))


def _day(s):
    try:
        return date.fromisoformat(str(s)[:10]) if s else work.now().date()
    except ValueError:
        raise HTTPException(400, "Ngày không hợp lệ")


def _ym(s):
    s = str(s or work.now().strftime("%Y-%m"))[:7]
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", s):
        raise HTTPException(400, "Tháng không hợp lệ (YYYY-MM)")
    return s


def _txt(v, n=MAX_TXT):
    return str(v or "").strip()[:n]


# ---------------------------------------------------------------------------
# Danh sách việc (meta todo_lead_cfg — quản lý sửa ở ⚙)
# ---------------------------------------------------------------------------
def _due_ok(freq, v, default):
    if freq == "day":
        return None
    try:
        x = int(float(v))
    except (TypeError, ValueError):
        return default
    return min(5, max(0, x)) if freq == "week" else min(28, max(0, x))


def _step(v):
    try:
        return min(4, max(1, int(v)))
    except (TypeError, ValueError):
        return 3


def _raw_cfg():
    try:
        v = json.loads(db.get_meta("todo_lead_cfg") or "{}")
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def cfg():
    """{items: [việc], from: ngày bắt đầu tính}. Việc có sẵn (builtin) sửa được tên, yêu cầu, bật / tắt, hạn (trừ việc hằng ngày và
    đặt chỉ tiêu — hạn theo lead_day ở ⚙ KPI tổng hợp); quản lý thêm được việc riêng (mẫu một ô Nội dung, BGĐ duyệt)."""
    v = _raw_cfg()
    saved = [x for x in (v.get("items") or []) if isinstance(x, dict)]
    by = {x.get("k"): x for x in saved}
    from . import kpi_total
    ld = kpi_total.cfg()["lead_day"] or DEFAULT_ITEMS[0]["due"]
    out = []
    for d in DEFAULT_ITEMS:
        s = by.get(d["k"]) or {}
        it = dict(d, on=s.get("on") is not False, builtin=True, team=d["k"] != "lesson")
        for f, n in (("name", 80), ("req", 400)):
            t = _txt(s.get(f), n)
            if t:
                it[f] = t
        if d.get("rule") == "targets":
            it["due"] = ld
        elif d["freq"] != "day":
            it["due"] = _due_ok(d["freq"], s.get("due"), d["due"])
        out.append(it)
    for s in saved:
        k = str(s.get("k") or "")
        name = _txt(s.get("name"), 80)
        if not re.fullmatch(r"c\d{1,3}", k) or not name:
            continue
        freq = s.get("freq") if s.get("freq") in FREQ else "week"
        out.append({"k": k, "step": _step(s.get("step")), "freq": freq, "due": _due_ok(freq, s.get("due"), 5 if freq == "month" else 4),
                    "mode": "form", "form": "note", "name": name, "req": _txt(s.get("req"), 400), "on": s.get("on") is not False,
                    "builtin": False, "team": False})
    out.sort(key=lambda i: i["step"])
    try:
        start = date.fromisoformat(str(v.get("from") or "")[:10]).isoformat()
    except ValueError:
        start = START
    return {"items": out, "from": start, "lead_from": _lead_from(v.get("lead_from"))}


def _lead_from(v):
    """{tên sale trưởng nhóm: ngày bắt đầu tính riêng} — trưởng nhóm mới lên giữa tháng: việc có hạn trước ngày đó không tính."""
    out = {}
    for s, d in (v.items() if isinstance(v, dict) else ()):
        try:
            if str(s).strip():
                out[str(s).strip()[:80]] = date.fromisoformat(str(d or "")[:10]).isoformat()
        except ValueError:
            continue
    return out


def due_text(it):
    if it["freq"] == "day":
        return "mỗi ngày làm việc"
    if it["freq"] == "week":
        return "hạn " + WD[it["due"] or 0]
    return "hạn cuối tháng" if not it["due"] else f"hạn ngày {it['due']:02d}"


# ---------------------------------------------------------------------------
# Trưởng nhóm, quyền
# ---------------------------------------------------------------------------
def leaders(only=None):
    """Trưởng nhóm sale đang hoạt động (tài khoản vai trò "Trưởng nhóm sale" có tên sale — todo.auto_sales): [{sale, name, team, users,
    members}] theo thứ tự bảng Xếp team (chưa xếp team ở cuối). members = sale cùng team, trừ chính mình và trưởng nhóm khác."""
    acc = {}
    for r in db.rows("""SELECT username, display_name, TRIM(sale_name) s FROM crm_users WHERE role='lead' AND COALESCE(active,1)=1
                        AND COALESCE(sale_name,'')<>'' ORDER BY username"""):
        a = acc.setdefault(r["s"], {"users": [], "name": r["display_name"] or r["s"]})
        a["users"].append(r["username"])
    rows = todo._sales(None)
    team = {r["sale"]: r["team"] for r in rows}
    order = [r["sale"] for r in rows if r["sale"] in acc] + sorted(s for s in acc if s not in team)
    out = []
    for s in order:
        if only is not None and s not in only:
            continue
        t = team.get(s) or ""
        out.append({"sale": s, "name": acc[s]["name"], "team": t, "users": acc[s]["users"],
                    "members": [r["sale"] for r in rows if t and r["team"] == t and r["sale"] != s and r["sale"] not in acc]})
    return out


def _me(user):
    """Tên sale của người xem nếu là trưởng nhóm sale (None nếu không)."""
    me = (user.get("sale_name") or "").strip()
    return me if me and user.get("role") == "lead" and me in todo.auto_sales() else None


def viewer(user):
    """Xem To-do leader của mọi trưởng nhóm: BGĐ, quản trị, quản lý (kế toán)."""
    return todo.full(user)


def grader(user):
    """Duyệt / chấm To-do leader, sửa danh sách việc: chỉ BGĐ (vai trò bgd) và quản trị — kế toán chỉ xem."""
    return is_admin(user) or user.get("role") == "bgd"


def _see(user):
    """Trưởng nhóm người này được xem: None = tất cả (BGĐ / quản lý), {tên} = chính mình. Sale / người khác: 403."""
    if viewer(user):
        return None
    me = _me(user)
    if not me:
        raise HTTPException(403, "To-do leader dành cho trưởng nhóm sale và BGĐ / quản lý")
    return {me}


def _leader(name, see):
    if see is not None and name not in see:
        raise HTTPException(403, "Bạn chỉ xem To-do leader của chính mình")
    L = leaders({name})
    if not L:
        raise HTTPException(404, "Không thấy trưởng nhóm này")
    return L[0]


def _own(user):
    me = _me(user)
    if not me:
        raise HTTPException(403, "Chỉ trưởng nhóm sale làm To-do leader của mình")
    L = leaders({me})
    if not L:
        raise HTTPException(404, "Không thấy trưởng nhóm")
    return L[0]


def _item(k, items=None):
    it = next((i for i in (items or cfg()["items"]) if i["k"] == k), None)
    if not it or not it["on"]:
        raise HTTPException(404, "Việc không có trong To-do leader")
    return it


def _period(it, s):
    """Chuẩn hoá kỳ của việc: ngày (YYYY-MM-DD), tuần (thứ Hai của tuần), tháng (YYYY-MM)."""
    if it["freq"] == "month":
        return _ym(s)
    d = _day(s)
    return (monday(d) if it["freq"] == "week" else d).isoformat()


# ---------------------------------------------------------------------------
# Chấm: nạp dữ liệu một lần cho cả khoảng tháng, rồi tính từng việc
# ---------------------------------------------------------------------------
class _Ctx:
    def __init__(self, L, months, now=None):
        from . import extras
        self.now = now or work.now()
        self.now_iso, self.today = work._iso(self.now), self.now.date()
        c = cfg()
        self.items, self.start, self.lead_from = [i for i in c["items"] if i["on"]], c["from"], c["lead_from"]
        self.H = kpi_score.cfg()["auto_hours"]
        self.freeze = []
        months = sorted(set(months))
        self.months = months
        first, last = _month(months[0])[0] - timedelta(days=6), _month(months[-1])[1] + timedelta(days=6)
        ds = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
        sales = [x["sale"] for x in L] or ["__none__"]
        q, lo, hi = ",".join("?" * len(sales)), first.isoformat()[:7], last.isoformat()
        self.hol = kpi_score.holidays(ds)
        self.off = kpi_score.off_days(sales, ds)
        args = (*sales, lo, hi)
        self.forms = {(r["leader"], r["item"], r["period"]): r for r in db.rows(
            f"SELECT * FROM tdl_forms WHERE leader IN ({q}) AND period BETWEEN ? AND ?", args)}
        self.grades = {(r["leader"], r["item"], r["period"]): r for r in db.rows(
            f"SELECT * FROM tdl_grades WHERE leader IN ({q}) AND period BETWEEN ? AND ?", args)}
        self.frozen = {(r["leader"], r["item"], r["period"]): r for r in db.rows(
            f"SELECT * FROM tdl_auto WHERE leader IN ({q}) AND period BETWEEN ? AND ?", args)}
        self.confirms = {(r["leader"], r["d"]): r for r in db.rows(
            f"SELECT * FROM tdl_confirms WHERE leader IN ({q}) AND d BETWEEN ? AND ?", (*sales, first.isoformat(), hi))}
        self.reviews = {}
        for r in db.rows(f"SELECT * FROM tdl_reviews WHERE leader IN ({q}) AND week BETWEEN ? AND ? ORDER BY d, id", args):
            self.reviews.setdefault((r["leader"], r["week"]), []).append(r)
        mq = ",".join("?" * len(months))
        self.targets = {}
        for r in db.rows(f"SELECT * FROM kpi_targets WHERE ym IN ({mq})", tuple(months)):
            self.targets.setdefault(r["ym"], {})[(r["sale"] or "").strip()] = r
        only, ex = set(extras.kpi_sales()), set(kpi_score.cfg()["exclude"])
        self.kpi_ok = lambda s: (not only or s in only) and s not in ex
        mem = sorted({m for x in L for m in x["members"]}) or ["__none__"]
        self.checks, self.crm = {}, {}
        for r in db.rows(f"""SELECT d, sale, item, status, value, updated, reviewed_at, reviewed_by, first_reviewed_at, auto_src, auto_grade
                             FROM todo_checks WHERE d BETWEEN ? AND ? AND sale IN ({','.join('?' * len(mem))}) AND status IN ('sent','pass','fail')
                             AND COALESCE(reviewed_by,'')<>'sheet'""", (first.isoformat(), hi, *mem)):
            # ô ⚡ CRM tự chấm (hoặc sẽ tự chấm lúc hết ngày hôm nay): không bắt trưởng nhóm chấm, không tính trễ
            if r["auto_grade"] or (r["status"] == "sent" and (r["auto_src"] or "") in ("zalo", "dangbai") and r["d"] >= self.today.isoformat()):
                self.crm.setdefault(r["d"], []).append(r)
                continue
            self.checks.setdefault(r["d"], []).append(r)
        users = sorted({u for x in L for u in x["users"]}) or ["__none__"]
        self.posts = {}
        for r in db.rows(f"""SELECT username, at, body FROM ls_posts WHERE kind='lesson' AND username IN ({','.join('?' * len(users))})
                             AND substr(at,1,7) IN ({mq}) ORDER BY at""", (*users, *months)):        # bài học (tự do / theo đợt), không tính góp ý bước quy trình
            self.posts.setdefault((r["username"], str(r["at"])[:7]), []).append(r)

    def workday(self, sale, d):
        return d.weekday() != 6 and d.isoformat() not in self.hol and (sale, d.isoformat()) not in self.off


def _due_week(ctx, sale, mon, wd):
    """Hạn của việc tuần: thứ wd của tuần; ngày nghỉ thì lùi sang ngày làm việc kế tiếp trong tuần, hết tuần thì về ngày làm việc gần
    nhất trước đó (review hạn thứ Bảy mà nghỉ thứ Bảy → thứ Sáu); nghỉ cả tuần → None (không tính)."""
    wd = wd or 0
    for i in list(range(wd, 6)) + list(range(wd - 1, -1, -1)):
        x = mon + timedelta(days=i)
        if ctx.workday(sale, x):
            return x
    return None


def _due_month(ctx, sale, ym, due):
    first, last = _month(ym)
    if due:
        nom = first.replace(day=min(due, last.day))
        seq = [nom + timedelta(days=i) for i in range((last - nom).days + 1)] + [nom - timedelta(days=i) for i in range(1, nom.day)]
    else:
        seq = [last - timedelta(days=i) for i in range(last.day)]
    return next((x for x in seq if ctx.workday(sale, x)), None)


def _due_targets(ctx, sale, ym, due):
    """Hạn đặt chỉ tiêu: ngày làm việc gần nhất tới ngày lead_day — không lùi sang sau, vì sau ngày đó KPI sale không cho trưởng nhóm đặt
    chỉ tiêu tháng này nữa (kpi_close.target_lock). Nghỉ cả ngày 01 – lead_day → None (không tính)."""
    first, last = _month(ym)
    nom = first.replace(day=min(due or 5, last.day))
    return next((nom - timedelta(days=i) for i in range(nom.day) if ctx.workday(sale, nom - timedelta(days=i))), None)


def due_of(ctx, L, it, period):
    if it["freq"] == "day":
        return date.fromisoformat(period)
    if it["freq"] == "week":
        return _due_week(ctx, L["sale"], date.fromisoformat(period), it["due"])
    if it.get("rule") == "targets":
        return _due_targets(ctx, L["sale"], period, it["due"])
    return _due_month(ctx, L["sale"], period, it["due"])


def instances(ctx, L, ym):
    """Mọi việc của trưởng nhóm L thuộc tháng ym: [(việc, kỳ, hạn | None)]. Việc tuần thuộc tháng có hạn của tuần đó."""
    first, last = _month(ym)
    out = []
    for it in ctx.items:
        if it["freq"] == "day":
            out += [(it, (first + timedelta(days=i)).isoformat(), first + timedelta(days=i)) for i in range(last.day)
                    if (first + timedelta(days=i)).weekday() != 6]
        elif it["freq"] == "week":
            m = monday(first)
            while m <= last:
                due = _due_week(ctx, L["sale"], m, it["due"])
                if (due or m + timedelta(days=it["due"] or 0)).strftime("%Y-%m") == ym:
                    out.append((it, m.isoformat(), due))
                m += timedelta(days=7)
        else:
            out.append((it, ym, due_of(ctx, L, it, ym)))
    return out


def _na(why):
    return {"status": "na", "why": why}


def _rule_targets(ctx, L, it, ym, due, final):
    s = L["sale"]
    need = [m for m in L["members"] if ctx.kpi_ok(m)]
    if not need:
        return _na("Team không có sale nào cần đặt chỉ tiêu")
    fz = ctx.frozen.get((s, it["k"], ym))
    if fz:
        return {"status": fz["status"], "why": (fz["why"] or "") + " — kết quả chốt lúc hết hạn", "frozen": True}
    lock = _month(ym)[0].replace(day=min(it["due"] or 5, _month(ym)[1].day))
    due_end = f"{max(due, lock).isoformat()}T23:59"            # hạn hiển thị là ngày làm việc; đặt tới hết ngày lead_day vẫn kịp
    T = ctx.targets.get(ym, {})
    miss, late = [], []
    for m in need:
        t = T.get(m)
        has = t and ((t["revenue_target"] or 0) > 0 or (t["new_customers_target"] or 0) > 0 or (t["buying_customers_target"] or 0) > 0)
        if not has:
            miss.append(m)
        elif t["set_at"] and str(t["set_at"])[:16] > due_end:
            late.append(f"{m} (đặt {_dmy(t['set_at'])})")
    over = ctx.now_iso > due_end
    if not miss and not late:
        out = {"status": "pass", "why": f"Đã đặt chỉ tiêu cho đủ {len(need)}/{len(need)} sale trước hạn {_dmy(due.isoformat())}"}
    elif not over and not final:
        out = {"status": "todo", "why": f"Còn thiếu {len(miss)}/{len(need)} sale: {', '.join(miss)} — hạn {_dmy(due.isoformat())}"}
    else:
        parts = ([f"chưa đặt: {', '.join(miss)}"] if miss else []) + ([f"đặt sau hạn: {', '.join(late)}"] if late else [])
        out = {"status": "fail", "why": f"Thiếu chỉ tiêu {len(miss) + len(late)}/{len(need)} sale — " + "; ".join(parts)}
    if over:
        ctx.freeze.append((s, it["k"], ym, out["status"], out["why"]))
    return out


def _grade_dl(ctx, sale, at):
    """Hạn chấm một việc to-do của team: lần báo / sửa cuối + auto_hours giờ, cộng thêm một ngày cho mỗi ngày lễ / ngày trưởng nhóm nghỉ cả
    ngày (Bảng công) nằm trong khoảng đó — trưởng nhóm nghỉ phép không bị tính chấm trễ."""
    end = at + timedelta(hours=ctx.H)
    x = at.date()
    while x <= end.date():
        if x.isoformat() in ctx.hol or (sale, x.isoformat()) in ctx.off:
            end += timedelta(days=1)
        x += timedelta(days=1)
    return work._iso(end)


def _rule_grade(ctx, L, it, d, final):
    fz = ctx.frozen.get((L["sale"], it["k"], d))
    if fz:                                     # ngày đã xong (hết hạn chấm, sale không còn sửa báo cáo): đổi team / chấm lại sau đó không đổi kết quả
        return {"status": fz["status"], "why": fz["why"] or "", "frozen": True}
    rows = [r for r in ctx.checks.get(d, []) if r["sale"] in set(L["members"])]
    if not rows:
        if d >= ctx.today.isoformat() and not final:
            return {"status": "todo", "why": "Chờ sale báo to-do"}
        if any(r["sale"] in set(L["members"]) for r in ctx.crm.get(d, [])):
            return _na("Chỉ có việc ⚡ CRM tự chấm (Zalo / Đăng bài) — không cần chấm")
        return _na("Team không báo việc nào ngày này — không có gì để chấm")
    ok = pend = 0
    late, nxt, last = {}, None, ""
    for r in rows:
        at = kpi_score._sent_at(r)
        dl = _grade_dl(ctx, L["sale"], at) if at else f"{d}T23:59"
        last = max(last, dl)
        rv = str(r.get("first_reviewed_at") or r["reviewed_at"] or "")[:16]     # lần chấm đầu: chấm lại / sửa kết quả sau đó không tính là trễ
        if r["status"] == "sent":
            if ctx.now_iso > dl:
                late[r["sale"]] = late.get(r["sale"], 0) + 1
            elif final:
                ok += 1
            else:
                pend += 1
                nxt = min(nxt or dl, dl)
        elif rv and rv > dl:
            late[r["sale"]] = late.get(r["sale"], 0) + 1
        else:
            ok += 1
    n = len(rows)
    if late:
        out = {"status": "fail", "why": f"{sum(late.values())}/{n} việc chấm trễ hoặc quá {ctx.H} giờ chưa chấm: "
                                        + ", ".join(f"{k} ({v})" for k, v in sorted(late.items()))}
    elif pend:
        return {"status": "wait", "why": f"Đã chấm {ok}/{n} việc — còn {pend} việc chờ chấm (hạn sớm nhất {nxt[11:16]} {_dmy(nxt)})"}
    else:
        nc = sum(1 for r in ctx.crm.get(d, []) if r["sale"] in set(L["members"]))
        out = {"status": "pass", "why": f"Đã chấm đủ {n} việc trong {ctx.H} giờ" + (f" (thêm {nc} việc ⚡ CRM tự chấm)" if nc else "")}
    shut = (date.fromisoformat(d) + timedelta(days=todo.EDIT_DAYS)).isoformat() + "T00:00"     # sale hết sửa báo cáo ngày d
    if ctx.now_iso > max(last, shut):
        ctx.freeze.append((L["sale"], it["k"], d, out["status"], out["why"]))
    return out


def _rule_confirm(ctx, L, d, final):
    c = ctx.confirms.get((L["sale"], d))
    if c:
        return {"status": "pass", "why": f"Đã xem lúc {str(c['at'])[11:16]}" + (f" — {c['note']}" if c["note"] else "")}
    if d > ctx.today.isoformat() or (d == ctx.today.isoformat() and not final):
        return {"status": "todo", "why": "Xem báo cáo ngày của team rồi bấm Đã xem trong hôm nay"}
    return {"status": "fail", "why": "Không bấm Đã xem báo cáo ngày trong ngày"}


def _rule_lesson(ctx, L, ym, due, final):
    P = [p for u in L["users"] for p in ctx.posts.get((u, ym), [])]
    if P:
        t = " ".join(str(P[0]["body"] or "").split())
        t = t if len(t) <= 60 else t[:60].rsplit(" ", 1)[0] + "…"
        return {"status": "pass", "why": f"Đã gửi {len(P)} bài" + (f": «{t}» ({_dmy(P[0]['at'])})" if t else "")}
    if not final and ctx.today <= _month(ym)[1]:
        return {"status": "todo", "why": f"Gửi ít nhất 1 bài ở Bài Học trước hết tháng {_mm(ym)}"}
    return {"status": "fail", "why": f"Tháng {_mm(ym)} chưa gửi bài học nào"}


def _review_cover(ctx, L, period, until=None):
    """(buổi, thành viên đã 1-1, số buổi họp team, đủ chưa). until: chỉ tính buổi ghi tới lúc đó (CRM tự chấm chỉ tính buổi ghi đúng hạn)."""
    E = [e for e in ctx.reviews.get((L["sale"], period), []) if not until or str(e["created"] or "")[:16] <= until]
    mem = set(L["members"])
    met = {x for e in E if e["kind"] == "1-1" for x in json.loads(e["sales"] or "[]")} & mem
    meet = sum(1 for e in E if e["kind"] == "team")
    return E, met, meet, bool(meet) or bool(mem and mem <= met)


def _form(ctx, L, it, period, due, final):
    s, due_end = L["sale"], f"{due.isoformat()}T23:59"
    f = ctx.forms.get((s, it["k"], period))
    out = {"form": f["status"] if f else None}
    rv = it["form"] == "review"
    if rv:
        E, met, meet, cover_all = _review_cover(ctx, L, period)
        cover = _review_cover(ctx, L, period, due_end)[3]          # tự chấm: chỉ buổi ghi tới hạn (ghi sau hạn thì BGĐ xem và duyệt)
        out.update(n11=len(met), team_n=len(L["members"]), meet=meet, entries=len(E))
        sub = min((str(e["created"])[:16] for e in E), default=None)
        head = f"1-1: {len(met)}/{len(L['members'])} thành viên · họp team: {meet} buổi — "
    else:
        sub = str(f["submitted_at"])[:16] if f and f["status"] == "sent" and f["submitted_at"] else None
        cover, head = True, ""
    verb = "ghi" if rv else "nộp"
    if rv and sub and not cover_all and not final and ctx.today <= due:      # còn trong tuần, chưa đủ: vẫn là việc phải làm (hiện còn ai)
        miss = [m for m in L["members"] if m not in met]
        out.update(status="todo", why=head + f"Còn 1-1 với {', '.join(miss)} (hoặc ghi một buổi họp team) — hạn {WD[due.weekday()]} "
                                              f"{_dmy(due.isoformat())}")
    elif sub:
        late = sub > due_end
        auto_at = _plus(max(sub, due_end), ctx.H)
        out.update(submitted_at=sub, late=late)
        if final or ctx.now_iso > auto_at:
            ok = not late and cover
            why = (f"{verb.capitalize()} trễ hạn ({sub[11:16]} {_dmy(sub)})" if late else
                   "Tới hạn chưa 1-1 đủ thành viên và không có buổi họp team (buổi ghi sau hạn chỉ tính khi BGĐ duyệt)" if not cover else
                   f"{verb.capitalize()} đúng hạn — quá {ctx.H} giờ chưa ai duyệt nên tự ĐẠT")
            out.update(status="pass" if ok else "fail", auto=True, why=head + why)
        else:
            out.update(status="wait", why=head + f"Đã {verb} {sub[11:16]} {_dmy(sub)}{' (trễ hạn)' if late else ''} — chờ BGĐ duyệt"
                                             f" (chưa duyệt thì tự tính lúc {auto_at[11:16]} {_dmy(auto_at)})")
    elif not final and ctx.today <= due:
        out.update(status="todo", why=head + f"Hạn {WD[due.weekday()]} {_dmy(due.isoformat())}" + (" · có bản nháp" if f else ""))
    else:
        out.update(status="fail", why=head + f"Quá hạn ({_dmy(due.isoformat())}) chưa {verb}" + (" — mới có bản nháp" if f else ""))
    return out


def evaluate(ctx, L, it, period, due, final=False):
    """Kết quả một việc: {k, period, due, status, why, auto, …}. final=True (lúc chốt KPI tháng): việc chờ duyệt / chờ chấm tính luôn."""
    s = L["sale"]
    r = {"k": it["k"], "period": period, "due": due.isoformat() if due else None, "auto": it["mode"] == "auto"}
    if it["freq"] == "day" and due and due.weekday() == 6:
        x = _na("Chủ nhật")
    elif it["freq"] == "day" and period in ctx.hol:
        x = _na("Ngày lễ")
    elif it["freq"] == "day" and (s, period) in ctx.off:
        x = _na("Ngày nghỉ (Bảng công)")
    elif due is None:
        x = _na("Không còn ngày làm việc trong kỳ (lễ / nghỉ)")
    elif due.isoformat() < ctx.start:
        x = _na(f"Trước ngày bắt đầu tính To-do leader ({_dmy(ctx.start)}/{ctx.start[:4]})")
    elif due.isoformat() < ctx.lead_from.get(s, ""):
        st = ctx.lead_from[s]
        x = _na(f"Trước ngày bắt đầu tính của trưởng nhóm này ({_dmy(st)}/{st[:4]} — ⚙ Danh sách việc)")
    elif it.get("team") and not L["members"]:
        x = _na("Team chưa có thành viên (Bảng doanh số › Xếp team)")
    elif it["mode"] == "form":
        x = _form(ctx, L, it, period, due, final)
    elif it["rule"] == "targets":
        x = _rule_targets(ctx, L, it, period, due, final)
    elif it["rule"] == "grade":
        x = _rule_grade(ctx, L, it, period, final)
    elif it["rule"] == "confirm":
        x = _rule_confirm(ctx, L, period, final)
    else:
        x = _rule_lesson(ctx, L, period, due, final)
    r.update(x)
    g = ctx.grades.get((s, it["k"], period))
    if g and r["status"] != "na":
        r.update(crm_status=r["status"], crm_why=r.get("why"), status=g["status"], graded=True, grade_note=g["note"] or "",
                 graded_by=g["by_name"] or g["by"], graded_at=g["at"])
    return r


def flush(ctx):
    """Ghi kết quả tự chấm đã chốt lúc hết hạn (đặt chỉ tiêu) — giao dịch nhỏ riêng, lỗi thì bỏ qua (lần sau ghi lại)."""
    if not ctx.freeze:
        return
    try:
        with db.cursor() as con:
            for x in ctx.freeze:
                con.execute("INSERT OR IGNORE INTO tdl_auto(leader,item,period,status,why,at) VALUES(?,?,?,?,?,?)", (*x, ctx.now_iso))
    except Exception:
        log.exception("chốt kết quả To-do leader")
    ctx.freeze = []


def summary(R):
    c = {k: 0 for k in ("pass", "fail", "wait", "todo", "na")}
    for r in R:
        c[r["status"]] += 1
    c["n"] = c["pass"] + c["fail"]
    c["pct"] = round(c["pass"] / c["n"] * 100, 1) if c["n"] else None
    return c


def month_eval(ctx, L, ym, final=False):
    return [evaluate(ctx, L, it, p, due, final) for it, p, due in instances(ctx, L, ym)]


def month_pcts(sales, ym, final=False):
    """% To-do leader tháng ym của các trưởng nhóm (tên sale) → {tên: {pass, fail, wait, todo, na, n, pct}} — dùng cho KPI chấm điểm."""
    L = leaders(set(sales))
    if not L:
        return {}
    ctx = _Ctx(L, [ym])
    out = {x["sale"]: summary(month_eval(ctx, x, ym, final)) for x in L}
    flush(ctx)
    return out


def waiting(ym):
    """Việc To-do leader tháng ym còn chờ (mẫu chờ BGĐ duyệt, to-do team còn trong hạn chấm): {trưởng nhóm: số việc} — danh sách kiểm tra
    trước khi chốt KPI tháng (lúc chốt các việc này tính luôn: nộp đúng hạn = ĐẠT, nộp trễ = CHƯA ĐẠT)."""
    L = leaders()
    if not L:
        return {}
    ctx = _Ctx(L, [ym])
    out = {}
    for x in L:
        n = sum(1 for r in month_eval(ctx, x, ym) if r["status"] == "wait")
        if n:
            out[x["sale"]] = n
    flush(ctx)
    return out


def _defs(items):
    st = dict(STEPS)
    return [dict(i, step_name=st[i["step"]], freq_name=FREQ[i["freq"]], due_text=due_text(i)) for i in items]


def _meta(user):
    me = _me(user)
    from . import kpi_close
    return {"sale": me, "leader": bool(me), "grader": grader(user), "all": viewer(user), "hours": kpi_score.cfg()["auto_hours"],
            "kpi_from": kpi_close.LEAD_TODO_FROM, "steps": [{"n": n, "name": x} for n, x in STEPS]}


# ---------------------------------------------------------------------------
# API xem
# ---------------------------------------------------------------------------
@router.get("")
def day_view(d: str = None, user=Depends(current_user)):
    """Việc của từng trưởng nhóm trong ngày d: việc hằng ngày của ngày d, việc tuần của tuần chứa d, việc tháng của tháng chứa d."""
    see = _see(user)
    day = _day(d)
    mon = monday(day)
    L = leaders(see)
    back = (day - timedelta(days=4)).isoformat()          # hôm nay: kèm to-do team của mấy ngày trước còn chờ chấm (hạn chấm chưa qua)
    months = {day.strftime("%Y-%m"), mon.strftime("%Y-%m"), (mon + timedelta(days=5)).strftime("%Y-%m"), back[:7]}
    ctx = _Ctx(L, months)
    out = []
    for x in L:
        R = []
        for m in sorted(months):
            for it, p, due in instances(ctx, x, m):
                if p == (day.isoformat() if it["freq"] == "day" else mon.isoformat() if it["freq"] == "week" else day.strftime("%Y-%m")):
                    R.append(evaluate(ctx, x, it, p, due))
                elif day == ctx.today and it.get("rule") == "grade" and back <= p < day.isoformat():
                    r = evaluate(ctx, x, it, p, due)
                    if r["status"] == "wait":
                        R.append(r)
        out.append({**x, "items": R, "sum": summary(R)})
    flush(ctx)
    c = cfg()
    return {"d": day.isoformat(), "week": mon.isoformat(), "today": ctx.today.isoformat(), "from": c["from"],
            "items": _defs([i for i in c["items"] if i["on"]]), "leaders": out, "me": _meta(user)}


@router.get("/week")
def week_view(w: str = None, user=Depends(current_user)):
    """Lưới tuần (thứ Hai – thứ Bảy): việc hằng ngày theo từng ngày, việc tuần của tuần đó, việc tháng có hạn trong tuần."""
    see = _see(user)
    mon = monday(_day(w))
    days = [(mon + timedelta(days=i)).isoformat() for i in range(6)]
    L = leaders(see)
    months = {mon.strftime("%Y-%m"), (mon + timedelta(days=5)).strftime("%Y-%m")}
    ctx = _Ctx(L, months)
    out = []
    for x in L:
        R = []
        for m in sorted(months):
            for it, p, due in instances(ctx, x, m):
                if (it["freq"] == "day" and p in days) or (it["freq"] == "week" and p == mon.isoformat()) or \
                        (it["freq"] == "month" and due and due.isoformat() in days):
                    R.append(evaluate(ctx, x, it, p, due))
        out.append({**x, "items": R, "sum": summary(R)})
    flush(ctx)
    c = cfg()
    return {"week": mon.isoformat(), "days": days, "today": ctx.today.isoformat(), "from": c["from"],
            "items": _defs([i for i in c["items"] if i["on"]]), "leaders": out, "me": _meta(user)}


@router.get("/month")
def month_view(ym: str = None, user=Depends(current_user)):
    """Tổng hợp tháng: % ĐẠT của từng trưởng nhóm (ĐẠT / (ĐẠT + CHƯA ĐẠT)), theo bước, theo việc, 3 tháng trước (xu hướng), việc chưa đạt."""
    from . import kpi_close
    see = _see(user)
    ym = _ym(ym)
    first = _month(ym)[0]
    prev = []
    for i in (3, 2, 1):
        x = first
        for _ in range(i):
            x = (x - timedelta(days=1)).replace(day=1)
        prev.append(x.strftime("%Y-%m"))
    L = leaders(see)
    ctx = _Ctx(L, prev + [ym])
    snap = (kpi_close.snapshot(ym) or {}).get("score") if kpi_close.closed(ym) else None
    closed = {r["sale"]: r.get("lead_todo") for r in (snap or {}).get("rows") or [] if r.get("lead_todo")}
    defs = {i["k"]: i for i in ctx.items}
    out = []
    for x in L:
        inst = instances(ctx, x, ym)
        R = [evaluate(ctx, x, it, p, due) for it, p, due in inst]
        by_step, by_item = {}, {}
        for r, (it, _, _) in zip(R, inst):
            for box, key in ((by_step, it["step"]), (by_item, it["k"])):
                b = box.setdefault(key, {"pass": 0, "fail": 0, "wait": 0, "todo": 0, "na": 0})
                b[r["status"]] += 1
        for b in list(by_step.values()) + list(by_item.values()):
            n = b["pass"] + b["fail"]
            b["pct"] = round(b["pass"] / n * 100, 1) if n else None
        bad = [dict(r, name=defs[r["k"]]["name"]) for r in R if r["status"] in ("fail", "wait")]
        trend = [{"ym": m, "pct": summary(month_eval(ctx, x, m))["pct"]} for m in prev]
        out.append({**x, "sum": summary(R), "by_step": by_step, "by_item": by_item, "bad": bad[-60:], "trend": trend,
                    "kpi": closed.get(x["sale"])})
    flush(ctx)
    c = cfg()
    return {"ym": ym, "today": ctx.today.isoformat(), "from": c["from"], "items": _defs([i for i in c["items"] if i["on"]]),
            "leaders": out, "closed": bool(snap), "kpi_applies": ym >= kpi_close.LEAD_TODO_FROM, "me": _meta(user)}


# ---------------------------------------------------------------------------
# Báo cáo ngày của team, số tuần (điền sẵn check-in), chỉ tiêu tháng (điền sẵn kế hoạch tháng)
# ---------------------------------------------------------------------------
def _rev(d1, d2):
    """Doanh số theo người được tính (cột TỔNG Bảng doanh số, cách tính đang chọn) trong khoảng ngày."""
    from . import reports
    basis = db.get_meta("report_basis") or "customer"
    f, t, _, _ = reports._period(d1, d2)
    totals, rets = reports.board_totals(f, t, basis)
    out = {}
    for s in set(totals) | set(rets):
        tt, rr = totals.get(s) or {}, rets.get(s) or {}
        out[s] = (tt.get("rev_sale") or 0) + (tt.get("rev_boss") or 0) - (rr.get("ret_boss") or 0)
    return out


def _workdays(y, m):
    wd = kpi_score.workdays(y, m)
    hol = kpi_score.holidays([x.isoformat() for x in wd])
    return [x for x in wd if x.isoformat() not in hol]


def _prev_workday(d):
    hol = kpi_score.holidays([(d - timedelta(days=i)).isoformat() for i in range(1, 15)])
    for i in range(1, 15):
        x = d - timedelta(days=i)
        if x.weekday() != 6 and x.isoformat() not in hol:
            return x
    return d - timedelta(days=1)


def _turns(people, d1, d2):
    """{sale: [đúng hạn, chậm]} lượt khách Zalo trong khoảng ngày (bỏ lượt được miễn / không tính) — như KPI Trả lời KH."""
    if not people:
        return {}
    out = {}
    for r in db.rows(f"""SELECT sale, SUM(state='ontime') ok, SUM(state='slow') slow FROM zl_turns WHERE d BETWEEN ? AND ? AND exempt=0
                         AND COALESCE(skip_label,'')='' AND sale IN ({','.join('?' * len(people))}) GROUP BY sale""", (d1, d2, *people)):
        out[r["sale"]] = [r["ok"] or 0, r["slow"] or 0]
    return out


def team_report(L, day=None):
    """Báo cáo ngày của team cho trưởng nhóm L, xem vào ngày day (mặc định hôm nay): doanh số ngày làm việc trước đó so chỉ tiêu ngày
    (chỉ tiêu tháng ÷ số ngày làm việc của tháng), luỹ kế tháng so chỉ tiêu và % thời gian (KPI sale), lượt khách Zalo đúng hạn / chậm
    hôm đó, khách đang chờ trả lời quá hạn, to-do hôm đó (đã báo / chờ chấm)."""
    from . import extras
    now = work.now()
    today = day or now.date()
    prev = _prev_workday(today)
    p = prev.isoformat()
    ym = prev.strftime("%Y-%m")
    people = [L["sale"]] + L["members"]
    kr = extras.kpi_report(ym)
    K = {r["sale"]: r for r in kr["rows"]}
    nwd = len(_workdays(prev.year, prev.month)) or 1
    rv = _rev(p, p)
    zt = _turns(people, p, p)
    wait = {}
    for r in db.rows(f"""SELECT sale, COUNT(*) n, MIN(in_at) oldest FROM zl_turns WHERE out_at IS NULL AND exempt=0 AND state='slow'
                         AND COALESCE(skip_label,'')='' AND in_at>=? AND sale IN ({','.join('?' * len(people))}) GROUP BY sale""",
                     (zl_since(now), *people)):
        wait[r["sale"]] = (r["n"] or 0, r["oldest"])
    td = {}
    for r in db.rows(f"SELECT sale, status, COUNT(*) n FROM todo_checks WHERE d=? AND sale IN ({','.join('?' * len(people))}) GROUP BY 1, 2",
                     (p, *people)):
        td.setdefault(r["sale"], {})[r["status"] or ""] = r["n"]
    rows = []
    for s in people:
        k = K.get(s) or {}
        tg_m = k.get("revenue_target") or 0
        tg_d = tg_m / nwd if tg_m else 0
        ok, slow = zt.get(s, [0, 0])
        t = td.get(s, {})
        rows.append({"sale": s, "lead": s == L["sale"], "rev_day": round(rv.get(s, 0)), "target_day": round(tg_d),
                     "pct_day": round(rv.get(s, 0) / tg_d * 100, 1) if tg_d else None,
                     "rev_month": round(k.get("revenue") or 0), "target_month": round(tg_m), "pct_month": k.get("revenue_pct"),
                     "forecast_pct": k.get("forecast_pct"), "z_ok": ok, "z_slow": slow, "z_pct": round(ok / (ok + slow) * 100, 1) if ok + slow else None,
                     "waiting": (wait.get(s) or (0, None))[0], "waiting_oldest": (wait.get(s) or (0, None))[1],
                     "todo_sent": sum(t.values()), "todo_wait": t.get("sent", 0), "todo_pass": t.get("pass", 0), "todo_fail": t.get("fail", 0)})
    tot = {f: sum(r[f] for r in rows) for f in ("rev_day", "target_day", "rev_month", "target_month", "z_ok", "z_slow", "waiting", "todo_wait")}
    tot["pct_day"] = round(tot["rev_day"] / tot["target_day"] * 100, 1) if tot["target_day"] else None
    tot["pct_month"] = round(tot["rev_month"] / tot["target_month"] * 100, 1) if tot["target_month"] else None
    tot["z_pct"] = round(tot["z_ok"] / (tot["z_ok"] + tot["z_slow"]) * 100, 1) if tot["z_ok"] + tot["z_slow"] else None
    return {"leader": L["sale"], "team": L["team"], "d": p, "today": today.isoformat(), "ym": ym, "time_pct": kr["time_pct"],
            "workdays": nwd, "rows": rows, "total": tot}


def zl_since(now):
    return (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")


def week_numbers(L, mon, today=None):
    """Số tuần của team (điền sẵn check-in): doanh số tuần so chỉ tiêu tuần (chỉ tiêu ngày × ngày làm việc của tuần), % to-do ĐẠT (ô việc ĐẠT
    / ô việc phải làm của các thành viên, không tính ngày lễ / ngày nghỉ), % trả lời Zalo đúng hạn."""
    today = today or work.now().date()
    days = [mon + timedelta(days=i) for i in range(6)]
    upto = min(days[-1], today)
    people = [L["sale"]] + L["members"]
    hol = kpi_score.holidays([x.isoformat() for x in days])
    wds = [x for x in days if x.isoformat() not in hol]
    tg = {}
    for ym in sorted({x.strftime("%Y-%m") for x in wds}):
        nwd = len(_workdays(int(ym[:4]), int(ym[5:7]))) or 1
        n = sum(1 for x in wds if x.strftime("%Y-%m") == ym)
        for r in db.rows(f"SELECT sale, revenue_target FROM kpi_targets WHERE ym=? AND sale IN ({','.join('?' * len(people))})", (ym, *people)):
            tg[r["sale"]] = tg.get(r["sale"], 0) + (r["revenue_target"] or 0) / nwd * n
    rv = _rev(mon.isoformat(), upto.isoformat()) if upto >= mon else {}
    ds = [x.isoformat() for x in wds if x <= upto and x < today]          # to-do: như KPI, chưa tính hôm nay (sale còn báo, còn chấm)
    off = kpi_score.off_days(L["members"], ds)
    keys = [i["k"] for i in todo.items()]
    need = sum(1 for m in L["members"] for d in ds if (m, d) not in off) * len(keys)
    passed = 0
    if ds and L["members"]:
        for r in db.rows(f"""SELECT sale, d FROM todo_checks WHERE status='pass' AND d IN ({','.join('?' * len(ds))})
                             AND sale IN ({','.join('?' * len(L['members']))}) AND item IN ({','.join('?' * len(keys))})""",
                         (*ds, *L["members"], *keys)):
            passed += (r["sale"], r["d"]) not in off
    zt = _turns(people, mon.isoformat(), upto.isoformat())
    ok, slow = sum(v[0] for v in zt.values()), sum(v[1] for v in zt.values())
    rows = [{"sale": s, "rev": round(rv.get(s, 0)), "target": round(tg.get(s, 0)),
             "pct": round(rv.get(s, 0) / tg[s] * 100, 1) if tg.get(s) else None,
             "z_pct": round(zt[s][0] / sum(zt[s]) * 100, 1) if s in zt and sum(zt[s]) else None} for s in people]
    rt, tt = sum(r["rev"] for r in rows), sum(r["target"] for r in rows)
    return {"week": mon.isoformat(), "to": upto.isoformat(), "rev": rt, "target": tt, "rev_pct": round(rt / tt * 100, 1) if tt else None,
            "todo_pass": passed, "todo_need": need, "todo_pct": round(passed / need * 100, 1) if need else None, "todo_to": ds[-1] if ds else None,
            "z_ok": ok, "z_slow": slow, "z_pct": round(ok / (ok + slow) * 100, 1) if ok + slow else None, "rows": rows}


def month_targets(L, ym):
    """Chỉ tiêu tháng của từng người trong team (KPI sale) — điền sẵn ô Mục tiêu của kế hoạch tháng."""
    people = [L["sale"]] + L["members"]
    T = {r["sale"]: r for r in db.rows(f"SELECT * FROM kpi_targets WHERE ym=? AND sale IN ({','.join('?' * len(people))})", (ym, *people))}
    rows = [{"sale": s, "revenue": (T.get(s) or {}).get("revenue_target") or 0, "new": (T.get(s) or {}).get("new_customers_target") or 0,
             "buy": (T.get(s) or {}).get("buying_customers_target") or 0} for s in people]
    return {"rows": rows, "revenue": sum(r["revenue"] for r in rows), "new": sum(r["new"] for r in rows), "buy": sum(r["buy"] for r in rows)}


@router.get("/report")
def report_get(leader: str = None, d: str = None, user=Depends(current_user)):
    see = _see(user)
    L = _leader(leader or _me(user) or "", see)
    return team_report(L, _day(d))


# ---------------------------------------------------------------------------
# Mẫu: kế hoạch tháng / tuần, check-in tuần, việc riêng; review 1-1 / họp team
# ---------------------------------------------------------------------------
def _one(L, it, period):
    """(ctx, kết quả) của một việc — dùng khi mở / lưu / chấm."""
    months = {period[:7]}
    if it["freq"] == "week":
        months.add((date.fromisoformat(period) + timedelta(days=5)).strftime("%Y-%m"))
    ctx = _Ctx([L], months)
    return ctx, evaluate(ctx, L, it, period, due_of(ctx, L, it, period))


@router.get("/form")
def form_get(leader: str, item: str, period: str, user=Depends(current_user)):
    see = _see(user)
    L = _leader(leader, see)
    it = _item(item)
    period = _period(it, period)
    ctx, inst = _one(L, it, period)
    flush(ctx)
    f = ctx.forms.get((L["sale"], it["k"], period))
    data = json.loads(f["data"] or "{}") if f else {}
    pre = {}
    if it.get("form") == "plan_month":
        pre["targets"] = month_targets(L, period)
    elif it.get("form") == "checkin":
        pre["nums"] = data.get("nums") if f and f["status"] == "sent" and data.get("nums") else week_numbers(L, date.fromisoformat(period))
    elif it.get("form") == "review":
        E = ctx.reviews.get((L["sale"], period), [])
        pre["entries"] = [dict(e, sales=json.loads(e["sales"] or "[]")) for e in E]
    own = _me(user) == L["sale"]
    g = ctx.grades.get((L["sale"], it["k"], period))
    return {"leader": L, "item": _defs([it])[0], "period": period, "inst": inst, "data": data, "pre": pre,
            "form": {"status": f["status"], "submitted_at": f["submitted_at"], "updated": f["updated"]} if f else None,
            "grade": dict(g) if g else None,
            "editable": own and it["mode"] == "form" and inst["status"] != "na" and not g and not inst.get("auto"),
            "can_grade": grader(user) and not own and inst["status"] != "na" and (inst["status"] != "todo" or bool(g)), "me": _meta(user)}


def _clean(it, data, L):
    data = data if isinstance(data, dict) else {}
    out = {k: _txt(data.get(k)) for k, _, _ in FIELDS.get(it["form"], [])}
    if it["form"] == "plan_month":
        a = data.get("assign") if isinstance(data.get("assign"), dict) else {}
        out["assign"] = {m: _txt(a.get(m), 1000) for m in L["members"] if _txt(a.get(m), 1000)}
    return out


def _period_open(it, period, today):
    """Chỉ nộp cho kỳ đã tới hoặc kỳ ngay sau (lên kế hoạch trước) — không nộp quá xa."""
    if it["freq"] == "month":
        nxt = (_month(today.strftime("%Y-%m"))[1] + timedelta(days=1)).strftime("%Y-%m")
        return period <= nxt
    if it["freq"] == "week":
        return period <= (monday(today) + timedelta(days=7)).isoformat()
    return period <= today.isoformat()


@router.post("/form")
async def form_save(request: Request, user=Depends(current_user)):
    """Trưởng nhóm lưu nháp / nộp mẫu: {item, period, data, submit}. Đã nộp thì giữ giờ nộp đầu tiên (đúng / trễ hạn tính theo lần đó);
    BGĐ đã chấm thì không sửa nữa."""
    L = _own(user)
    b = await request.json()
    it = _item(str(b.get("item") or ""))
    if it["mode"] != "form" or it["form"] == "review":
        raise HTTPException(400, "Việc này không có mẫu để nộp")
    period = _period(it, b.get("period"))
    today = work.now().date()
    if not _period_open(it, period, today):
        raise HTTPException(400, "Chưa tới kỳ này — chỉ nộp cho kỳ hiện tại hoặc kỳ ngay sau")
    ctx, inst = _one(L, it, period)
    if inst["status"] == "na":
        raise HTTPException(409, f"Việc này không tính ở kỳ này: {inst['why']}")
    if inst.get("graded"):
        raise HTTPException(409, "BGĐ đã chấm việc này — không sửa được nữa")
    if inst.get("auto"):
        raise HTTPException(409, "Việc này đã có kết quả (quá hạn duyệt nên CRM tự tính) — không sửa được nữa")
    data = _clean(it, b.get("data"), L)
    submit = bool(b.get("submit"))
    if submit:
        miss = [lb for k, lb, req in FIELDS[it["form"]] if req and not data.get(k)]
        if it["form"] == "plan_month" and L["members"] and not data.get("assign"):
            miss.append("Phân việc từng sale (ít nhất một người)")
        if miss:
            raise HTTPException(400, "Điền trước khi nộp: " + ", ".join(miss))
        if it["form"] == "checkin":
            data["nums"] = week_numbers(L, date.fromisoformat(period))      # số tuần lúc nộp (tính xong mới mở giao dịch ghi)
    now = work._iso(work.now())
    with db.cursor() as con:
        r = con.execute("SELECT * FROM tdl_forms WHERE leader=? AND item=? AND period=?", (L["sale"], it["k"], period)).fetchone()
        sent = bool(r) and r["status"] == "sent"
        if sent and it["form"] == "checkin":                 # đã nộp: sửa lời nhận xét vẫn giữ số tuần lúc nộp lần đầu (BGĐ duyệt theo số đó)
            data["nums"] = json.loads(r["data"] or "{}").get("nums") or data.get("nums")
        status = "sent" if submit or sent else "draft"
        sub_at = (r["submitted_at"] if sent else None) or (now if submit else None)
        js = json.dumps(data, ensure_ascii=False)
        if r:
            con.execute("UPDATE tdl_forms SET data=?, status=?, submitted_at=?, updated=?, by=? WHERE id=?",
                        (js, status, sub_at, now, user["username"], r["id"]))
        else:
            con.execute("""INSERT INTO tdl_forms(leader,item,period,data,status,submitted_at,created,updated,by) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (L["sale"], it["k"], period, js, status, sub_at, now, now, user["username"]))
    return {"ok": True, "status": status, "submitted_at": sub_at}


@router.post("/review")
async def review_add(request: Request, user=Depends(current_user)):
    """Trưởng nhóm ghi một buổi review: {d (ngày gặp, trong tuần, không sau hôm nay), kind: 1-1 | team, sales: [thành viên], content, agreed}."""
    L = _own(user)
    b = await request.json()
    it = _item("review")
    d = _day(b.get("d"))
    today = work.now().date()
    if d > today:
        raise HTTPException(400, "Ngày gặp không được sau hôm nay")
    if monday(d) < monday(today) - timedelta(days=7):
        raise HTTPException(400, "Chỉ ghi buổi review của tuần này hoặc tuần trước")
    week = monday(d).isoformat()
    kind = "team" if b.get("kind") == "team" else "1-1"
    sales = [str(x) for x in (b.get("sales") or []) if str(x) in L["members"]]
    if kind == "1-1" and len(sales) != 1:
        raise HTTPException(400, "Chọn một thành viên trong team cho buổi 1-1")
    content = _txt(b.get("content"))
    if not content:
        raise HTTPException(400, "Ghi nội dung đã trao đổi")
    ctx, inst = _one(L, it, week)
    if inst["status"] == "na":
        raise HTTPException(409, f"Review tuần này không tính: {inst['why']}")
    if inst.get("graded"):
        raise HTTPException(409, "BGĐ đã chấm review tuần này — không thêm được nữa")
    if inst.get("auto"):
        raise HTTPException(409, "Review tuần này đã có kết quả (quá hạn duyệt nên CRM tự tính) — không thêm được nữa")
    with db.cursor() as con:
        rid = con.execute("INSERT INTO tdl_reviews(leader,week,kind,sales,d,content,agreed,created,by) VALUES(?,?,?,?,?,?,?,?,?)",
                          (L["sale"], week, kind, json.dumps(sales, ensure_ascii=False), d.isoformat(), content, _txt(b.get("agreed")),
                           work._iso(work.now()), user["username"])).lastrowid
    return {"ok": True, "id": rid, "week": week}


@router.post("/review/del")
async def review_del(request: Request, user=Depends(current_user)):
    L = _own(user)
    b = await request.json()
    r = db.one("SELECT * FROM tdl_reviews WHERE id=?", (int(b.get("id") or 0),))
    if not r or r["leader"] != L["sale"]:
        raise HTTPException(404, "Không thấy buổi review")
    if db.one("SELECT 1 x FROM tdl_grades WHERE leader=? AND item='review' AND period=?", (L["sale"], r["week"])):
        raise HTTPException(409, "BGĐ đã chấm review tuần này — không xoá được")
    if _one(L, _item("review"), r["week"])[1].get("auto"):
        raise HTTPException(409, "Review tuần này đã có kết quả — không xoá được")
    with db.cursor() as con:
        con.execute("DELETE FROM tdl_reviews WHERE id=?", (r["id"],))
    return {"ok": True}


@router.post("/confirm")
async def confirm(request: Request, user=Depends(current_user)):
    """Trưởng nhóm bấm "Đã xem" báo cáo ngày của team (chỉ cho hôm nay), kèm ghi chú (không bắt buộc). Bấm lại chỉ sửa ghi chú."""
    L = _own(user)
    b = await request.json()
    today = work.now().date().isoformat()
    if b.get("d") and str(b["d"])[:10] != today:
        raise HTTPException(409, "Chỉ bấm Đã xem cho báo cáo của hôm nay")
    note = _txt(b.get("note"), 1000)
    rep = team_report(L)
    snap = json.dumps({"d": rep["d"], "total": rep["total"], "time_pct": rep["time_pct"]}, ensure_ascii=False)
    now = work._iso(work.now())
    with db.cursor() as con:
        con.execute("""INSERT INTO tdl_confirms(leader,d,at,note,snap,by) VALUES(?,?,?,?,?,?)
                       ON CONFLICT(leader,d) DO UPDATE SET note=excluded.note""", (L["sale"], today, now, note, snap, user["username"]))
    return {"ok": True, "d": today}


@router.post("/grade")
async def grade(request: Request, user=Depends(current_user)):
    """BGĐ chấm một việc của trưởng nhóm: {leader, item, period, status: pass | fail | '' (bỏ chấm, về kết quả CRM), note}.
    CHƯA ĐẠT phải ghi lý do. Không tự chấm mình. Trưởng nhóm nhận thông báo."""
    if not grader(user):
        raise HTTPException(403, "Chỉ BGĐ duyệt To-do leader (kế toán / quản lý chỉ xem)")
    b = await request.json()
    L = _leader(str(b.get("leader") or ""), None)
    if _me(user) == L["sale"]:
        raise HTTPException(403, "Không tự chấm To-do leader của chính mình")
    it = _item(str(b.get("item") or ""))
    period = _period(it, b.get("period"))
    st = b.get("status")
    if st not in ("pass", "fail", ""):
        raise HTTPException(400, "Chọn ĐẠT hoặc CHƯA ĐẠT")
    note = _txt(b.get("note"), 1000)
    if st == "fail" and not note:
        raise HTTPException(400, "Ghi lý do CHƯA ĐẠT để trưởng nhóm biết cần sửa gì")
    ctx, inst = _one(L, it, period)
    if inst["status"] == "na":
        raise HTTPException(409, f"Việc này không tính ở kỳ này: {inst['why']}")
    if st and inst["status"] == "todo" and not inst.get("graded"):      # chấm sớm thì trưởng nhóm không nộp / sửa được nữa
        raise HTTPException(409, f"Việc này còn hạn — chờ trưởng nhóm làm xong hoặc hết hạn rồi chấm ({inst['why']})")
    who = user.get("display_name") or user["username"]
    with db.cursor() as con:
        if not st:
            con.execute("DELETE FROM tdl_grades WHERE leader=? AND item=? AND period=?", (L["sale"], it["k"], period))
        else:
            con.execute("""INSERT INTO tdl_grades(leader,item,period,status,note,by,by_name,at) VALUES(?,?,?,?,?,?,?,?)
                           ON CONFLICT(leader,item,period) DO UPDATE SET status=excluded.status, note=excluded.note, by=excluded.by,
                           by_name=excluded.by_name, at=excluded.at""",
                        (L["sale"], it["k"], period, st, note, user["username"], who, work._iso(work.now())))
    if st:
        when = _dmy(period) if it["freq"] != "month" else _mm(period)
        request.state.live = {"text": f"{who} chấm To-do leader «{it['name']}» {'tuần ' if it['freq'] == 'week' else ''}{when}: "
                                      f"{'ĐẠT' if st == 'pass' else 'CHƯA ĐẠT'}{' — ' + note if note else ''}",
                              "notify": L["users"], "area": "todolead"}
    return {"ok": True}


@router.get("/items")
def items_get(user=Depends(current_user)):
    """Danh sách việc đầy đủ (cả việc đang tắt) để quản lý sửa ở ⚙."""
    if not grader(user):
        raise HTTPException(403, "Chỉ BGĐ sửa danh sách việc của To-do leader")
    c = cfg()
    return {"items": _defs(c["items"]), "from": c["from"],
            "leaders": [{"sale": x["sale"], "team": x["team"], "from": c["lead_from"].get(x["sale"], "")} for x in leaders()]}


@router.post("/items")
async def items_save(request: Request, user=Depends(current_user)):
    """Quản lý / BGĐ sửa danh sách việc: {items: [{k, name, req, on, due, step, freq}], from: ngày bắt đầu tính,
    lead_from: {trưởng nhóm: ngày bắt đầu tính riêng | ''} (trưởng nhóm mới lên giữa tháng)}."""
    if not grader(user):
        raise HTTPException(403, "Chỉ BGĐ sửa danh sách việc của To-do leader")
    b = await request.json()
    base = {d["k"]: d for d in DEFAULT_ITEMS}
    out, n = [], 0
    for x in (b.get("items") or [])[:40]:
        if not isinstance(x, dict):
            continue
        k = str(x.get("k") or "")
        if k in base:
            d = base[k]
            out.append({"k": k, "name": _txt(x.get("name"), 80), "req": _txt(x.get("req"), 400), "on": x.get("on") is not False,
                        **({"due": _due_ok(d["freq"], x.get("due"), d["due"])} if d["freq"] != "day" and d.get("rule") != "targets" else {})})
            continue
        name = _txt(x.get("name"), 80)
        if not name:
            continue
        n += 1
        freq = x.get("freq") if x.get("freq") in FREQ else "week"
        out.append({"k": k if re.fullmatch(r"c\d{1,3}", k) else "", "name": name, "req": _txt(x.get("req"), 400), "on": x.get("on") is not False,
                    "step": _step(x.get("step")), "freq": freq, "due": _due_ok(freq, x.get("due"), 5 if freq == "month" else 4)})
    used = {o["k"] for o in out if o["k"]}
    i = 1
    for o in out:
        if o["k"] == "":
            while f"c{i}" in used:
                i += 1
            o["k"] = f"c{i}"
            used.add(o["k"])
    if n > 20:
        raise HTTPException(400, "Tối đa 20 việc riêng")
    v = _raw_cfg()
    v["items"] = out
    if b.get("from"):
        try:
            v["from"] = date.fromisoformat(str(b["from"])[:10]).isoformat()
        except ValueError:
            raise HTTPException(400, "Ngày bắt đầu tính không hợp lệ")
    if isinstance(b.get("lead_from"), dict):
        lf = {str(s).strip(): str(x or "").strip()[:10] for s, x in b["lead_from"].items() if str(s).strip()}
        bad = [s for s, x in lf.items() if x and not _lead_from({s: x})]
        if bad:
            raise HTTPException(400, "Ngày bắt đầu tính của trưởng nhóm không hợp lệ: " + ", ".join(bad))
        v["lead_from"] = _lead_from({s: x for s, x in lf.items() if x})
    db.set_meta("todo_lead_cfg", json.dumps(v, ensure_ascii=False))
    return {"ok": True, "cfg": cfg()}


# ---------------------------------------------------------------------------
# Nhắc việc (vòng nền push.start mỗi 5 phút): chuông + đẩy ra điện thoại, mỗi mốc một lần; bản thử không nhắc; không gửi Zalo
# ---------------------------------------------------------------------------
def _remind_text(k, inst, it, ym):
    due = _dmy(inst["due"])
    return {"targets": f"To-do leader: đặt chỉ tiêu tháng {_mm(ym)} cho team ở KPI sale — {inst.get('why') or ''} (hạn {due})",
            "plan_month": f"To-do leader: nộp kế hoạch tháng {_mm(ym)} của team (mục tiêu, trọng tâm, phân việc từng sale) — hạn {due}",
            "plan_week": "To-do leader: hôm nay lên kế hoạch tuần (trọng tâm tuần, việc chính từng sale) cho team",
            "checkin": "To-do leader: chiều nay làm check-in tuần — xem số tuần của team, ghi nhận xét và điều chỉnh tuần tới",
            "lesson": f"To-do leader: tháng {_mm(ym)} bạn chưa gửi bài học nào — gửi ít nhất 1 bài ở Bài Học trước hết tháng"}.get(k, it["name"])


def settle(now=None):
    """Vòng nền (mỗi 5 phút): chốt ngay các kết quả tự chấm vừa hết hạn (đặt chỉ tiêu sau ngày 05, chấm to-do team khi hết hạn chấm) của
    tháng này và tháng trước (tới ngày 07) vào tdl_auto — không phải đợi có người mở trang; sửa chỉ tiêu, đổi team sau đó không đổi kết quả.
    Chỉ ghi DB nội bộ. Trả số dòng chờ chốt."""
    now = now or work.now()
    L = leaders()
    if not L:
        return 0
    months = {now.strftime("%Y-%m")}
    if now.day <= 7:
        months.add((now.date().replace(day=1) - timedelta(days=1)).strftime("%Y-%m"))
    ctx = _Ctx(L, months, now)
    for x in L:
        for m in sorted(months):
            for it, p, due in instances(ctx, x, m):
                if it["mode"] == "auto" and it["rule"] in ("targets", "grade") and due and due <= ctx.today:
                    evaluate(ctx, x, it, p, due)
    n = len(ctx.freeze)
    flush(ctx)
    return n


def remind(now=None):
    """Nhắc trưởng nhóm việc sắp tới hạn chưa làm: ngày 03 – 05 (3 ngày tới hạn) đặt chỉ tiêu và kế hoạch tháng, thứ Hai kế hoạch tuần,
    thứ Sáu (14h) check-in tuần, 3 ngày cuối tháng bài học. Không nhắc ngày nghỉ / lễ / ngày trưởng nhóm nghỉ. Trả số thông báo đã gửi."""
    if config.TEST_MODE:
        return 0
    now = now or work.now()
    today = now.date()
    if today.weekday() == 6:
        return 0
    L = [x for x in leaders() if x["users"]]
    if not L:
        return 0
    ym = today.strftime("%Y-%m")
    mon = monday(today)
    months = {ym, mon.strftime("%Y-%m"), (mon + timedelta(days=5)).strftime("%Y-%m")}
    ctx = _Ctx(L, months, now)
    sent = 0
    from . import live
    for x in L:
        if not ctx.workday(x["sale"], today):
            continue
        for m in sorted(months):
            for it, p, due in instances(ctx, x, m):
                key = it["k"] if it["k"] in REMIND else None
                if not key or not due or it["freq"] == "day":
                    continue
                if it["freq"] == "week" and p != mon.isoformat():
                    continue
                days, hour = REMIND[key]
                if not (due - timedelta(days=days - 1) <= today <= due) or now.hour < hour:
                    continue
                inst = evaluate(ctx, x, it, p, due)
                if inst["status"] != "todo":
                    continue
                slot = f"{it['k']}:{p}:{today.isoformat()}:{x['sale']}"
                with db.cursor() as con:
                    if con.execute("SELECT 1 FROM tdl_remind WHERE slot=?", (slot,)).fetchone():
                        continue
                    con.execute("INSERT INTO tdl_remind(slot,at) VALUES(?,?)", (slot, work._iso(now)))
                live.emit("todolead", text=_remind_text(key, inst, it, m), notify=x["users"], data={"link": LINK})
                sent += 1
    flush(ctx)
    return sent
