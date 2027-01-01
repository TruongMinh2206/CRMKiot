"""Tổng quan cho sếp — 2 tab con. CHỈ ĐỌC (không ghi DB, không gửi ra ngoài).
/api/dash/business: tab Kinh doanh (mọi người có trang Tổng quan, máy chủ lọc theo phạm vi)
/api/dash/people, /api/dash/person: tab Con người (quản trị / task_all)
KPI sale chỉ đọc qua kpi_total.report(ym) — không sửa kpi_total / kpi_score / todo / extras.

Mỗi phần tự kiểm lại quyền của nguồn (gọi thẳng hàm thì bỏ qua cửa của API nguồn): công nợ cần trang `debts`, chỉ tiêu / KPI sale
cần trang `kpi` (dòng lọc bằng allowed()), đánh giá từng sale cần trang `sales`, chuyên cần + dòng nhân sự cần timesheet.mgr,
KPI tháng (wkgoal) đi qua wkgoal._dept bằng chính người xem, chi tiết một người phòng nội bộ cần work._mgr_of.
Kết luận / đánh giá tính ở máy chủ (team_eval, sale_eval, work_eval — hàm thuần, có bài kiểm tra) để trang và trợ lý ảo cùng một câu trả lời.
"""
import logging
import re
import time
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query

from . import config, db, kpi_close, kpi_total, live, reports, timesheet, todo, wkgoal, work
from .main_auth import PAGES, allowed, can, current_user, is_admin, scope, task_cond, team_names

log = logging.getLogger("dash")
router = APIRouter(prefix="/api/dash")

DEPT_ORDER = ("KT", "KHO", "TM", "MKT", "HCNS")            # SALE chấm bằng KPI tổng hợp; BGD không chấm
NOT_SCORED = ("SALE", "BGD")
TH = dict(rel=0.05, rev_team=5e6, rev_co=10e6, buy=3, own_new=2, over_team=5e6, over_co=10e6, pace_up=1.0, pace_down=0.9,
          pace_bad=0.75, min_day=5, tg_up=100, tg_down=80, kpi_pt=5, ontime_pt=10, ontime_min=3, khoan_min=16, review_h=8,
          late_n=3, self_share=0.5, cover_min=50, review_days=3, max_span=400, list_max=20)
NO_CHANGE = "Chưa có thay đổi đáng kể so với kỳ trước"
EV_NAME = {"grow": "Phát triển", "stable": "Ổn định", "warn": "Cần chú ý", "na": "Chưa đủ số"}
GROUP_NAME = {"none": "Chưa xếp team", "other": "Tài khoản khác (không phải sale)", "rest": "Khách lẻ / chưa gán sale / khách đã khoá"}

RULES_BUSINESS = [
    "Kỳ trước = cùng số ngày ngay trước kỳ đang xem (VD 01/12 → 25/12 so với 06/11 → 30/11). Nợ quá hạn so với cuối tháng trước.",
    "Ô Doanh số = mọi hoá đơn hoàn thành trong kỳ (cả khách lẻ, khách chưa gán sale, khách đã khoá; hàng trả ghi riêng). Bảng theo team "
    "tính doanh số khách đang phụ trách cho CẢ HAI kỳ (như tab Chia khách) nên chia lại khách không làm số tăng giả; dòng "
    "\"Khách lẻ / chưa gán sale / khách đã khoá\" là phần chênh để tổng các dòng khớp ô Doanh số.",
    "Khách có mua = số khách có hoá đơn trong kỳ; mua lần đầu = khách có hoá đơn đầu tiên trong kỳ (không tính theo ngày tạo hồ sơ KiotViet).",
    "Chỉ tiêu tháng = Σ doanh số ÷ Σ chỉ tiêu của các sale đã có chỉ tiêu (KPI tổng hợp); tháng đang chạy so với % thời gian đã qua, "
    "dự kiến cuối tháng = thực tế ÷ số ngày đã qua × số ngày của tháng.",
    "Cách chấm: mỗi tín hiệu tốt +1, xấu −1 — ▲ tốt lên · ▼ xấu đi · • ghi chú, không chấm. Tổng từ +2 mà doanh số không giảm: "
    "Phát triển; từ −2 mà doanh số không tăng: Cần chú ý; còn lại: Ổn định.",
    "Team: doanh số khách lệch từ 5% và 5 triệu (chỉ số chính); khách có mua lệch từ 5% và 3 khách; khách mới tự phát triển lệch từ "
    "2 khách; nợ quá hạn lệch từ 5% và 5 triệu (tăng là xấu); chỉ tiêu tháng: tháng đang chạy từ ngày 5, đạt từ 100% tiến độ thời gian "
    "là tốt, dưới 90% là xấu; tháng đã qua từ 100% là tốt, dưới 80% là xấu.",
    "Từng sale chấm như tab Chia khách: doanh số khách lệch từ 5% và 1 triệu, khách có mua lệch từ 5% và 2 khách, khách mới tự phát "
    "triển, khách được chia giữ / tăng hay giảm / ngừng mua.",
    "Kết luận nhanh: doanh số lệch từ 5% và 10 triệu (xem theo team / sale: 5 triệu); nợ quá hạn lệch từ 5% và 10 triệu. "
    "Nhóm khác (team Kế toán / Khác, tài khoản không phải sale, khách lẻ) không chấm.",
]
RULES_PEOPLE = [
    "Xem theo tháng: tháng đang chạy tính tới hôm nay (tạm tính), so với cả tháng trước; việc quá hạn so với cuối tháng trước; "
    "chuyên cần so với cùng số ngày đầu tháng trước.",
    "Mỗi tín hiệu tốt +1, xấu −1 — ▲ tốt lên · ▼ xấu đi · • ghi chú, không chấm. Tổng từ +2 và chỉ số chính không giảm: Phát triển; "
    "từ −2 và chỉ số chính không tăng: Cần chú ý; còn lại: Ổn định.",
    "Phòng nội bộ — chỉ số chính KPI năng suất = (giờ việc đã duyệt + giờ quản lý) ÷ giờ khoán, như Giao việc & KPI: lệch từ 5 điểm; "
    "cả hai tháng cần khoán từ 16 giờ và có việc.",
    "Không chấm giảm KPI năng suất khi: tháng này nhiều ngày lễ hơn (tính theo phần ngày làm, khoán không trừ ngày lễ), người đó nghỉ "
    "phép / không lương nhiều hơn tháng trước từ 1 ngày, hoặc còn từ 8 giờ việc chờ duyệt (duyệt chậm). Không chấm tăng khi phòng "
    "không cần duyệt mà hơn nửa giờ đã duyệt là việc tự tạo.",
    "Việc quá hạn đang mở: từ 2 việc và nhiều hơn cuối tháng trước là xấu; cuối tháng trước từ 2 việc, nay hết là tốt. % đúng hạn lệch "
    "từ 10 điểm (mỗi tháng từ 3 việc đã duyệt). KPI tháng (phòng có chỉ tiêu tuần) lệch từ 5 điểm.",
    "Chuyên cần (chỉ người xem được bảng công): nghỉ không phép từ 1 ngày, hoặc đi muộn từ 3 lần và nhiều hơn cùng kỳ tháng trước là "
    "xấu. Chỉ đếm ngày có giờ vào và ngày HCNS ghi nghỉ không phép, nên chưa nhập file chấm công không làm điểm xấu đi.",
    "Chưa đủ số: chưa có việc trên Giao việc trong tháng, hoặc khoán dưới 16 giờ (mấy ngày đầu tháng). Trung bình phòng không tính "
    "người chưa có việc (khác tab Toàn công ty ở Giao việc & KPI).",
    "Kinh doanh — chỉ số chính doanh số so chỉ tiêu: tháng đang chạy từ ngày 5, đạt từ 100% tiến độ thời gian là tốt, dưới 90% là xấu; "
    "tháng đã qua từ 100% là tốt, dưới 80% là xấu. KPI tổng hợp chỉ so khi tháng đã qua (tháng đang chạy là tạm tính). Nhóm KPI chấm "
    "điểm lệch từ 5 điểm; trưởng nhóm không so phần này tới hết 01/2027 (to-do tự ĐẠT từ 21/12/2026; từ 01/2027 to-do trưởng nhóm = "
    "% To-do leader nên tháng 01 không so với tháng 12). Chưa đủ số: chưa có điểm, hoặc mới có số dưới 50% trọng số.",
]

# ---------------------------------------------------------------------------
# KPI sale: một lần tính kpi_total.report dùng chung cho mọi người xem và cả 2 tab (KHÔNG sửa dict trả về)
# ---------------------------------------------------------------------------
_MEMO = {}
_CLEAR_AREAS = {"kpi", "todo", "pos", "banner", "settings", "customers", "debts"}   # chỉ tiêu / kế hoạch, to-do, hỗ trợ khách, banner, team, hạn nợ…


def _kt(ym, cur_ym):
    key = (config.DB_PATH, ym)
    hit = _MEMO.get(key)
    if hit and time.time() - hit[0] < (300 if ym == cur_ym else 900):
        return hit[1]
    v = kpi_total.report(ym)
    if len(_MEMO) > 40:
        _MEMO.clear()
    _MEMO[key] = (time.time(), v)
    return v


def _on_event(ev):
    a = ev.get("area")
    if a in _CLEAR_AREAS or (a == "kiot" and (ev.get("data") or {}).get("fresh", True)):
        _MEMO.clear()


live.on_emit(_on_event)


# ---------------------------------------------------------------------------
# Tiện ích
# ---------------------------------------------------------------------------
def _trim(s):
    return s.rstrip("0").rstrip(".") if "." in s else s


def _money(v):
    """2,15 tỷ / 120 tr / 12,5 tr / 850 k / 500 đ (dấu phẩy thập phân)."""
    if v is None:
        return "–"
    a = abs(float(v))
    if a >= 999.5e6:
        s = _trim(f"{a / 1e9:.2f}") + " tỷ"
    elif a >= 99.95e6:
        s = f"{a / 1e6:.0f} tr"
    elif a >= 999.5e3:
        s = _trim(f"{a / 1e6:.1f}") + " tr"
    elif a >= 999.5:
        s = f"{a / 1e3:.0f} k"
    else:
        s = f"{a:.0f} đ"
    neg = float(v) < 0 and s.split(" ")[0] != "0"
    return ("−" if neg else "") + s.replace(".", ",")


def _pc(v, d=1):
    """8,2% (dấu phẩy thập phân, bỏ số 0 thừa)."""
    if v is None:
        return "–"
    s = f"{float(v):.{d}f}"
    return (_trim(s) if d else s).replace(".", ",") + "%"


def _pt(v):
    return _trim(f"{abs(float(v)):.1f}").replace(".", ",")


def _n(v):
    return f"{int(round(float(v or 0))):,}".replace(",", ".")


def _dmy(s):
    return f"{s[8:10]}/{s[5:7]}/{s[:4]}" if s and len(s) >= 10 else (s or "")


def _mm(ym):
    return f"{ym[5:7]}/{ym[:4]}"


def _pages(user):
    return set(PAGES) if is_admin(user) else set(user.get("pages") or [])


def _boss(user):
    return is_admin(user) or can(user, "task_all")


def _need_boss(user):
    if not _boss(user):
        raise HTTPException(403, "Chỉ Ban giám đốc / quản trị xem tab Con người")


def _in(s, name):
    """Tên này có nằm trong kết quả của scope() không (None = tất cả)."""
    if s is None:
        return True
    if isinstance(s, (list, tuple, set)):
        return name in s
    return name == s


def _sset(s):
    return None if s is None else frozenset(s) if isinstance(s, (list, tuple, set)) else frozenset([s])


def _dates(f, t):
    """Khoảng ngày của tab Kinh doanh; mặc định tháng hiện tại tới hôm nay (giờ Việt Nam)."""
    today = work.now().date()
    try:
        d2 = date.fromisoformat(str(t)[:10]) if t else today
        d1 = date.fromisoformat(str(f)[:10]) if f else d2.replace(day=1)
    except ValueError:
        raise HTTPException(400, "Ngày không hợp lệ (dạng YYYY-MM-DD)")
    if d1 > d2:
        raise HTTPException(400, "Từ ngày phải trước đến ngày")
    if (d2 - d1).days + 1 > TH["max_span"]:
        raise HTTPException(400, f"Chỉ xem được tối đa {TH['max_span']} ngày một lần")
    return d1, d2


def _ym(ym):
    """(tháng đang xem, tháng hiện tại) theo giờ Việt Nam; tháng chưa tới → 400."""
    cur = work.now().strftime("%Y-%m")
    ym = (ym or cur)[:7]
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", ym):
        raise HTTPException(400, "Tháng không hợp lệ (dạng YYYY-MM)")
    if ym > cur:
        raise HTTPException(400, "Tháng này chưa tới")
    return ym, cur


def _bounds(ym):
    first = date(int(ym[:4]), int(ym[5:7]), 1)
    last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return first, last


def _month(ym, cur_ym, today):
    """Tháng đang chạy hay đã qua, số ngày đã qua, % thời gian — tính theo giờ Việt Nam (kpi_total dùng ngày máy chủ UTC)."""
    first, last = _bounds(ym)
    total = (last - first).days + 1
    current = ym == cur_ym
    passed = max(1, min(total, (today - first).days + 1)) if current else total
    return {"ym": ym, "current": current, "days_passed": passed, "days_total": total,
            "time_pct": round(passed / total * 100, 1), "first": first, "last": last}


def _rev_key(rep):
    return next((i["k"] for i in rep.get("items") or [] if i.get("kind") == "target" and i.get("unit") == "đ"), "rev")


def _grp(rep):
    return next((i.get("group") for i in rep.get("items") or [] if i.get("kind") == "pct"), None)


def _ov(x):
    return (x.get("o30") or 0) + (x.get("o90") or 0) + (x.get("o90p") or 0) if x else 0


def _first(why, mark):
    """Lý do đầu tiên có dấu mark (▲ / ▼), bỏ dấu."""
    return next((w[2:] for w in why or [] if w.startswith(mark)), None)


def _avg(vals):
    v = [x for x in vals if x is not None]
    return round(sum(v) / len(v), 1) if v else None


# ---------------------------------------------------------------------------
# Hàm chấm thuần (không đọc DB) — dùng chung cho danh sách và cửa sổ chi tiết
# ---------------------------------------------------------------------------
def _status(tot, main):
    if tot >= 2 and main >= 0:
        return "grow"
    if tot <= -2 and main <= 0:
        return "warn"
    return "stable"


def _comp(why, label, a, b, least, inv=False, fmt=None, prev="kỳ trước"):
    """Lệch từ 5% và ít nhất `least` (như ho_status): +1 tốt lên / −1 xấu đi / 0. inv: tăng là xấu (nợ, quá hạn)."""
    fmt = fmt or _n
    a, b = float(a or 0), float(b or 0)
    if abs(a - b) < least:
        return 0
    if b > 0.5:
        c = (a - b) / b
        if abs(c) < TH["rel"]:
            return 0
        up = c > 0
        txt = f"{label} {'tăng' if up else 'giảm'} {_pc(abs(c) * 100, 0)} ({fmt(a)}, {prev} {fmt(b)})"
    elif a > 0.5:
        up = True
        txt = f"{label} {fmt(a)} ({prev} chưa có)"
    else:
        return 0
    good = up != inv
    why.append(("▲ " if good else "▼ ") + txt)
    return 1 if good else -1


def _pdiff(label, a, b, least, prev="tháng trước"):
    """Chỉ số điểm % (0–100): (hướng +1 / −1 / 0, câu mô tả) khi lệch từ `least` điểm."""
    if a is None or b is None:
        return 0, ""
    d = round(float(a) - float(b), 6)
    if abs(d) < least:
        return 0, ""
    return (1 if d > 0 else -1), f"{label} {_pc(a)} ({'tăng' if d > 0 else 'giảm'} {_pt(d)} điểm, {prev} {_pc(b)})"


def _target(why, tg, ctx, label="Doanh số"):
    """Doanh số so chỉ tiêu tháng: tháng đang chạy (từ ngày 5) so % đạt với % thời gian đã qua; tháng đã qua so 100% / 80%."""
    if tg is None:
        return 0
    if not tg.get("target"):
        why.append(f"• Chưa đặt chỉ tiêu {label.lower()}")
        return 0
    pct = tg.get("pct")
    if pct is None:
        pct = (tg.get("actual") or 0) / tg["target"] * 100
    if ctx.get("current"):
        tp = ctx.get("time_pct") or 0
        if (ctx.get("days_passed") or 0) < TH["min_day"] or tp <= 0:
            return 0
        pace = pct / tp
        if pace >= TH["pace_up"]:
            why.append(f"▲ {label} đạt {_pc(pct)} chỉ tiêu khi đã qua {_pc(tp)} tháng")
            return 1
        if pace < TH["pace_down"]:
            why.append(f"▼ {label} mới đạt {_pc(pct)} chỉ tiêu khi đã qua {_pc(tp)} tháng")
            return -1
        return 0
    if pct >= TH["tg_up"]:
        why.append(f"▲ {label} đạt {_pc(pct)} chỉ tiêu tháng")
        return 1
    if pct < TH["tg_down"]:
        why.append(f"▼ {label} chỉ đạt {_pc(pct)} chỉ tiêu tháng")
        return -1
    return 0


def _att(why, cur, prev):
    """Chuyên cần (tối đa −1): nghỉ không phép từ 1 ngày; không thì đi muộn từ 3 lần và nhiều hơn cùng kỳ tháng trước."""
    if not cur:
        return 0
    ab = cur.get("absent") or 0
    if ab >= 1:
        why.append(f"▼ Nghỉ không phép {_pt(ab)} ngày")
        return -1
    late, late_p = cur.get("late") or 0, (prev or {}).get("late") or 0
    if late >= TH["late_n"] and late > late_p:
        why.append(f"▼ Đi muộn {late} lần (cùng kỳ tháng trước {late_p})")
        return -1
    return 0


def team_eval(g, ctx):
    """Một team (hoặc nhóm chưa xếp team) trên tab Kinh doanh, so kỳ trước cùng số ngày, trên khách đang phụ trách.
    g = {rev, rev_p, buyers, buyers_p, own_new, own_new_p, debt:{over, over_p}|None, tg:{pct, target}|None};
    ctx = {current, days_passed, time_pct, least_rev, least_over}. Trả (status, why, điểm)."""
    why = []
    main = _comp(why, "Doanh số khách", g.get("rev"), g.get("rev_p"), ctx.get("least_rev", TH["rev_team"]), fmt=_money)
    tot = main + _comp(why, "Khách có mua", g.get("buyers"), g.get("buyers_p"), TH["buy"])
    a, b = g.get("own_new"), g.get("own_new_p")
    if a is not None and b is not None and abs(a - b) >= TH["own_new"]:
        good = a > b
        why.append(f"{'▲' if good else '▼'} Khách mới tự phát triển {a} (kỳ trước {b})")
        tot += 1 if good else -1
    d = g.get("debt")
    if d:
        tot += _comp(why, "Nợ quá hạn", d.get("over"), d.get("over_p"), ctx.get("least_over", TH["over_team"]), inv=True,
                     fmt=_money, prev="cuối tháng trước")
    tot += _target(why, g.get("tg"), ctx)
    return _status(tot, main), why or [NO_CHANGE], tot


def sale_eval(r, p, ctx):
    """Một sale trên tab Con người, đọc dòng kpi_total.report tháng này (r) và tháng trước (p).
    ctx = {current, days_passed, time_pct, rev_key, grp, lead_auto, att:{cur, prev}|None}. Trả (status, why, điểm)."""
    if r.get("score") is None:
        return "na", ["• Chưa đủ số: chưa có điểm KPI tổng hợp tháng này"], 0
    if (r.get("coverage") or 0) < TH["cover_min"]:
        return "na", [f"• Chưa đủ số: mới có số {_n(r.get('coverage'))}% trọng số KPI tổng hợp"], 0
    p = p or {}
    why = []
    main = _target(why, (r.get("items") or {}).get(ctx.get("rev_key") or "rev") or {}, ctx)
    tot = main
    if not ctx.get("current"):                        # tháng đang chạy là tạm tính: không so điểm với tháng đã chốt
        s, txt = _pdiff("KPI tổng hợp", r.get("score"), p.get("score"), TH["kpi_pt"])
        if s:
            why.append(("▲ " if s > 0 else "▼ ") + txt)
            tot += s
    g = ctx.get("grp")
    if g:
        if r.get("lead") and ctx.get("lead_auto"):
            why.append(f"• {g}: trưởng nhóm tính to-do theo To-do leader từ tháng này (tháng trước tự ĐẠT), không so với tháng trước"
                       if ctx.get("lead_new") else f"• {g}: trưởng nhóm tự ĐẠT to-do từ {_dmy(todo.LEAD_AUTO_FROM)}, không so với tháng trước")
        else:
            s, txt = _pdiff(g, (r.get("groups") or {}).get(g), (p.get("groups") or {}).get(g), TH["kpi_pt"])
            if s:
                why.append(("▲ " if s > 0 else "▼ ") + txt)
                tot += s
    att = ctx.get("att") or {}
    tot += _att(why, att.get("cur"), att.get("prev"))
    return _status(tot, main), why or [NO_CHANGE], tot


def _drop_guard(c, p, ctx):
    """Lý do không chấm KPI năng suất giảm (lễ, nghỉ phép, việc chờ duyệt) — rỗng = chấm."""
    out = []
    if "hol_cur_share" in ctx:
        more = (ctx.get("hol_cur_share") or 0) > (ctx.get("hol_prev_share") or 0) + 1e-9
    else:
        more = (ctx.get("hol_cur") or 0) > (ctx.get("hol_prev") or 0)
    if more:
        out.append("tháng này nhiều ngày lễ hơn tháng trước (khoán không trừ ngày lễ)")
    ca, pa = c.get("att"), p.get("att")
    if ca is not None and pa is not None and (ca.get("leave") or 0) - (pa.get("leave") or 0) >= 1:
        out.append(f"nghỉ phép / không lương nhiều hơn tháng trước {_pt((ca.get('leave') or 0) - (pa.get('leave') or 0))} ngày")
    if (c.get("hours_review") or 0) >= TH["review_h"]:
        out.append(f"còn {_pt(c['hours_review'])} giờ việc chờ duyệt (chưa tính KPI)")
    return "; ".join(out)


def work_eval(c, p, ctx):
    """Một người phòng nội bộ trên tab Con người. c / p = tháng này / tháng trước:
    {kpi, khoan, n_total, overdue, tasks, ontime, month, hours_review, att:{late, absent, leave}|None};
    ctx = {hol_cur, hol_prev (số ngày lễ T2–T7; có hol_cur_share / hol_prev_share thì so theo phần ngày làm), self_share}."""
    p = p or {}
    if not c.get("n_total"):
        return "na", ["• Chưa đủ số: chưa có việc trên Giao việc tháng này"], 0
    if (c.get("khoan") or 0) < TH["khoan_min"]:
        return "na", [f"• Chưa đủ số: giờ khoán mới {_pt(c.get('khoan') or 0)} giờ (mấy ngày đầu tháng)"], 0
    why, main = [], 0
    if (p.get("khoan") or 0) >= TH["khoan_min"] and (p.get("n_total") or 0) >= 1:
        s, txt = _pdiff("KPI năng suất", c.get("kpi"), p.get("kpi"), TH["kpi_pt"])
        if s < 0:
            guard = _drop_guard(c, p, ctx)
            if guard:
                why.append(f"• {txt} — không chấm giảm: {guard}")
            else:
                why.append("▼ " + txt)
                main = -1
        elif s > 0:
            if (ctx.get("self_share") or 0) > TH["self_share"]:
                why.append(f"• {txt} — không chấm tăng: hơn nửa giờ đã duyệt là việc tự tạo (phòng không cần duyệt)")
            else:
                why.append("▲ " + txt)
                main = 1
    else:
        why.append("• Tháng trước chưa có việc trên Giao việc: chưa so KPI năng suất")
    tot = main
    o, op = c.get("overdue") or 0, p.get("overdue") or 0
    if o >= 2 and o > op:
        why.append(f"▼ {o} việc quá hạn đang mở (cuối tháng trước {op})")
        tot -= 1
    elif op >= 2 and o == 0:
        why.append(f"▲ Hết việc quá hạn (cuối tháng trước {op})")
        tot += 1
    if (c.get("tasks") or 0) >= TH["ontime_min"] and (p.get("tasks") or 0) >= TH["ontime_min"]:
        s, txt = _pdiff("% đúng hạn", c.get("ontime"), p.get("ontime"), TH["ontime_pt"])
        if s:
            why.append(("▲ " if s > 0 else "▼ ") + txt)
            tot += s
    s, txt = _pdiff("KPI tháng", c.get("month"), p.get("month"), TH["kpi_pt"])
    if s:
        why.append(("▲ " if s > 0 else "▼ ") + txt)
        tot += s
    tot += _att(why, c.get("att"), p.get("att"))
    return _status(tot, main), why or [NO_CHANGE], tot


# ---------------------------------------------------------------------------
# Tab Kinh doanh
# ---------------------------------------------------------------------------
def _series(d1, d2, pd1, cur, prev):
    """Doanh số theo ngày kỳ này / kỳ trước xếp theo thứ tự ngày; trên 62 ngày gộp tuần, trên 200 ngày gộp khối 30 ngày."""
    span = (d2 - d1).days + 1
    gran, blk = ("day", 1) if span <= 62 else ("week", 7) if span <= 200 else ("month", 30)
    fm = "%d/%m/%y" if gran == "month" else "%d/%m"
    labels, plabels, C, P = [], [], [], []
    for i in range(span):
        a, b = d1 + timedelta(days=i), pd1 + timedelta(days=i)
        if i % blk == 0:
            labels.append(a.strftime(fm))
            plabels.append(b.strftime(fm))
            C.append(0.0)
            P.append(0.0)
        C[-1] += cur.get(a.isoformat(), 0) or 0
        P[-1] += prev.get(b.isoformat(), 0) or 0
    return {"gran": gran, "labels": labels, "prev_labels": plabels, "cur": [round(x) for x in C], "prev": [round(x) for x in P]}


def _tg_sum(rows):
    """Σ thực tế / Σ chỉ tiêu của những người đã có chỉ tiêu (> 0)."""
    have = [r["tg"] for r in rows if r.get("tg") and (r["tg"].get("target") or 0) > 0]
    if not have:
        return None
    a, t = sum(x.get("actual") or 0 for x in have), sum(x["target"] for x in have)
    return {"actual": a, "target": t, "pct": round(a / t * 100, 1), "n": len(have)}


def _names_line(n, label, names):
    return f"{n} {label}: " + ", ".join(names[:3]) + (f" và {n - 3} người khác" if n > 3 else "")


@router.get("/business")
def business_view(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None,
                  user=Depends(current_user)):
    pg = _pages(user)
    today = work.now().date()
    cur_ym = today.strftime("%Y-%m")
    d1, d2 = _dates(from_d, to_d)
    f0, t1 = d1.isoformat(), d2.isoformat()
    s = scope(user, sale)
    names = team_names(user)
    sk = "all" if names is None else "own" if len(names) == 1 else "team"
    filtered = _sset(s) != _sset(scope(user, None))
    f, T, pf, PT = reports._period(f0, t1)
    sf, sp = reports._sale_filter(s)
    join = "JOIN customers c ON c.id=i.customer_id" if s else "LEFT JOIN customers c ON c.id=i.customer_id"
    rjoin = "JOIN customers c ON c.id=r.customer_id" if s else "LEFT JOIN customers c ON c.id=r.customer_id"
    ok = reports.INV_OK
    summ = reports.revenue_summary(f0, t1, s)
    prev_daily = {r["d"]: r["v"] or 0 for r in db.rows(
        f"""SELECT substr(i.purchase_date,1,10) d, SUM(COALESCE(i.net_total, i.total)) v FROM invoices i {join}
            WHERE {ok} AND i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1""", (pf, PT) + sp)}
    ret_p = db.one(f"SELECT COALESCE(SUM(r.total),0) v FROM returns r {rjoin} WHERE r.return_date BETWEEN ? AND ? {sf}", (pf, PT) + sp)["v"]
    fb = db.one(f"""WITH fb AS (SELECT customer_id cid, MIN(purchase_date) d FROM invoices i WHERE {ok} GROUP BY 1)
        SELECT COALESCE(SUM(CASE WHEN fb.d BETWEEN ? AND ? THEN 1 ELSE 0 END),0) n,
               COALESCE(SUM(CASE WHEN fb.d BETWEEN ? AND ? THEN 1 ELSE 0 END),0) np
        FROM fb JOIN customers c ON c.id=fb.cid WHERE fb.d >= ? {sf}""", (f, T, pf, PT, pf) + sp)
    company = {"revenue": summ["revenue"], "revenue_p": summ["revenue_prev"], "invoices": summ["invoices"],
               "invoices_p": summ["invoices_prev"], "buyers": summ["customers"], "buyers_p": summ["customers_prev"],
               "first": fb["n"], "first_p": fb["np"], "returned": summ["returned"], "returned_p": ret_p,
               "cats": summ["cats"], "cats_p": summ["cats_prev"]}
    series = _series(d1, d2, date.fromisoformat(pf), {r["d"]: r["rev"] for r in summ["daily"]}, prev_daily)

    # --- một bản ghi cho mỗi tên sale: Chia khách (doanh số khách đang phụ trách 2 kỳ) ∪ KPI ∪ công nợ
    ev_on = "sales" in pg
    ho = reports.handover(s, f0, t1)
    acc = db.rows("""SELECT TRIM(sale_name) s, role FROM crm_users WHERE role IN ('sale','lead') AND COALESCE(active,1)=1
                     AND COALESCE(sale_name,'')<>''""")
    sale_acc, leads = {r["s"] for r in acc}, {r["s"] for r in acc if r["role"] == "lead"}
    team_of = {r["sale"]: (r["team"] or "").strip() for r in db.rows("SELECT sale, team FROM teams")}
    rec = {}

    def R(nm):
        r = rec.get(nm)
        if r is None:
            tm = team_of.get(nm, "")
            kind = ("rest" if nm == "(Chưa gán)" else ("skip" if tm in todo.SKIP_TEAMS else "team") if tm
                    else "none" if nm in sale_acc else "other")
            r = rec[nm] = {"sale": nm, "team": tm or None, "kind": kind, "lead": nm in leads, "is_sale": nm in sale_acc,
                           "customers": 0, "rev": 0.0, "rev_p": 0.0, "buyers": 0, "buyers_p": 0,
                           "own_new": 0 if ev_on else None, "own_new_p": 0 if ev_on else None,
                           "tg": None, "debt": None, "status": None, "why": [], "_d": None}
        return r

    for h in ho["rows"]:
        r = R(h["sale"])
        r.update(customers=h["total"], rev=(h["rev_s"] or 0) + (h["rev_o"] or 0), rev_p=(h["rev_s_p"] or 0) + (h["rev_o_p"] or 0),
                 buyers=h["buyers"], buyers_p=h["buyers_p"])
        if ev_on:
            r.update(own_new=h["own_new"], own_new_p=h["own_new_p"])
            if r["kind"] in ("team", "none"):          # nhóm khác (Kế toán / Khác, tài khoản không phải sale) không chấm
                r.update(status=h["status"], why=list(h["why"]))

    ym = min(t1[:7], cur_ym)
    M = _month(ym, cur_ym, today)
    target = None
    if "kpi" in pg:
        try:
            rep, repp = _kt(ym, cur_ym), _kt(reports._ym_prev(ym), cur_ym)
        except Exception:                            # KPI tổng hợp lỗi không làm hỏng cả trang Tổng quan
            log.exception("kpi_total.report")
            rep = repp = None
        if rep:
            rk = _rev_key(rep)
            pr = {x["sale"]: x for x in (repp or {}).get("rows") or []}
            for x in rep.get("rows") or []:
                nm = x["sale"]
                if not (allowed(user, nm) and _in(s, nm)):
                    continue
                it = (x.get("items") or {}).get(rk) or {}
                pit = ((pr.get(nm) or {}).get("items") or {}).get(rk) or {}
                R(nm)["tg"] = {"actual": it.get("actual") or 0, "target": it.get("target") or 0, "pct": it.get("pct"),
                               "pct_p": pit.get("pct")}
            cur_t = _tg_sum(list(rec.values()))
            if cur_t:
                prev_t = _tg_sum([{"tg": {"actual": ((x.get("items") or {}).get(rk) or {}).get("actual"),
                                          "target": ((x.get("items") or {}).get(rk) or {}).get("target")}}
                                  for x in (repp or {}).get("rows") or [] if allowed(user, x["sale"]) and _in(s, x["sale"])])
                fc = cur_t["actual"] / M["days_passed"] * M["days_total"] if M["current"] else cur_t["actual"]
                target = {"ym": ym, "current": M["current"], "days_passed": M["days_passed"], "days_total": M["days_total"],
                          "time_pct": M["time_pct"], "actual": cur_t["actual"], "target": cur_t["target"], "pct": cur_t["pct"],
                          "forecast": round(fc), "forecast_pct": round(fc / cur_t["target"] * 100, 1), "n_sales": cur_t["n"],
                          "prev": {"ym": reports._ym_prev(ym), "actual": prev_t["actual"], "target": prev_t["target"],
                                   "pct": prev_t["pct"]} if prev_t else None}

    debt = None
    if "debts" in pg:
        dr = reports.debt_ratio(s, ym)
        dym, pm = dr["ym"], dr.get("prev")
        custs, st = reports._debt_by_month(sf, sp, [pm, dym] if pm else [dym])
        over, over_p, top = {}, {}, []
        for (cid, m), x in st.items():
            nm, o = custs[cid]["sale"], _ov(x)
            (over if m == dym else over_p)[nm] = (over if m == dym else over_p).get(nm, 0) + o
            if m == dym and o > 0.5:
                top.append((o, cid, x))
        top.sort(key=lambda z: (-z[0], z[1]))
        for x in dr["rows"]:
            r = R(x["sale"])
            r["_d"] = (x["revenue"] or 0, x["prev_debt"] or 0, x["prev_revenue"] or 0)
            r["debt"] = {"debt": x["debt"], "over": over.get(x["sale"], 0), "over_p": over_p.get(x["sale"], 0),
                         "ratio": x["ratio"], "ratio_p": x["prev_ratio"]}
        for nm in set(over) | set(over_p):
            if (over.get(nm, 0) > 0.5 or over_p.get(nm, 0) > 0.5) and R(nm)["debt"] is None:
                R(nm)["debt"] = {"debt": 0, "over": over.get(nm, 0), "over_p": over_p.get(nm, 0), "ratio": None, "ratio_p": None}
        col = db.one(f"""SELECT COALESCE(SUM(CASE WHEN f.trans_date BETWEEN ? AND ? THEN f.amount END),0) a,
                                COALESCE(SUM(CASE WHEN f.trans_date BETWEEN ? AND ? THEN f.amount END),0) b
                         FROM cashflow f JOIN customers c ON c.id=f.partner_id
                         WHERE f.status=0 AND f.trans_date BETWEEN ? AND ? {sf}""", (f, T, pf, PT, pf, T) + sp)
        tot, ptot = dr["total"], dr.get("prev_total")
        debt = {"ym": dym, "prev_ym": pm, "is_current": dym == cur_ym, "term": dr["term"], "debt": tot["debt"], "ok": tot["ok"],
                "o30": tot["o30"], "o90": tot["o90"], "o90p": tot["o90p"], "over": _ov(tot), "owing": tot["owing"], "ratio": tot["ratio"],
                "prev": {"debt": ptot["debt"], "over": _ov(ptot), "ratio": ptot["ratio"]} if ptot else None,
                "collected": col["a"], "collected_p": col["b"],
                "series": [{"ym": x["ym"], "revenue": x["revenue"], "debt": x["debt"], "over": _ov(x), "ratio": x["ratio"]}
                           for x in dr["series"]],
                "top": [{"id": cid, "code": custs[cid]["code"], "name": custs[cid]["name"], "sale": custs[cid]["sale"],
                         "over": round(o), "debt": round(x["debt"]), "late": x["late"]} for o, cid, x in top[:10]]}

    # --- gom nhóm: team theo thứ tự Cài đặt → còn lại A→Z → chưa xếp team → team không chấm → tài khoản khác → khách lẻ
    order = [t for t in ho.get("team_order") or []]
    pos = {t: i for i, t in enumerate(order)}
    G = {}
    for r in rec.values():
        k = r["kind"]
        if k == "rest":
            continue
        key = {"team": "t:", "skip": "s:"}.get(k, "") + (r["team"] if k in ("team", "skip") else k)
        G.setdefault(key, {"key": key, "kind": k, "team": r["team"] if k in ("team", "skip") else None,
                           "name": r["team"] if k in ("team", "skip") else GROUP_NAME[k], "m": []})["m"].append(r)
    rank = {"team": 0, "none": 2, "skip": 3, "other": 4}
    keys = sorted(G, key=lambda k: (rank[G[k]["kind"]] + (1 if G[k]["kind"] == "team" and G[k]["team"] not in pos else 0),
                                     pos.get(G[k]["team"], 10 ** 6), G[k]["name"]))
    ctx = {"current": M["current"], "days_passed": M["days_passed"], "time_pct": M["time_pct"],
           "least_rev": TH["rev_team"], "least_over": TH["over_team"]}
    groups = []
    for k in keys:
        g, m = G[k], G[k]["m"]
        dd = [x for x in m if x["debt"]]
        dsum = None
        if dd:
            rv = sum((x["_d"] or (0, 0, 0))[0] for x in dd)
            pd_, pr_ = sum((x["_d"] or (0, 0, 0))[1] for x in dd), sum((x["_d"] or (0, 0, 0))[2] for x in dd)
            dsum = {"debt": sum(x["debt"]["debt"] or 0 for x in dd), "over": sum(x["debt"]["over"] for x in dd),
                    "over_p": sum(x["debt"]["over_p"] for x in dd)}
            dsum["ratio"] = round(dsum["debt"] / rv, 4) if rv > 0.5 else None
            dsum["ratio_p"] = round(pd_ / pr_, 4) if pr_ > 0.5 else None
        tg = _tg_sum(m)
        out = {"key": k, "name": g["name"], "team": g["team"], "kind": g["kind"], "n_sales": len(m),
               "customers": sum(x["customers"] for x in m), "rev": sum(x["rev"] for x in m), "rev_p": sum(x["rev_p"] for x in m),
               "buyers": sum(x["buyers"] for x in m), "buyers_p": sum(x["buyers_p"] for x in m),
               "own_new": sum(x["own_new"] for x in m) if ev_on else None,
               "own_new_p": sum(x["own_new_p"] for x in m) if ev_on else None,
               "tg": {k2: tg[k2] for k2 in ("actual", "target", "pct")} if tg else None, "debt": dsum,
               "ev": None, "status": None, "why": []}
        if ev_on and g["kind"] in ("team", "none"):
            out["ev"] = {e: sum(1 for x in m if x["status"] == e) for e in ("grow", "stable", "warn")}
            if sk != "own":                          # sale chỉ xem của mình: đánh giá theo cách tab Chia khách ở ô "Kết quả của bạn"
                out["status"], out["why"], _ = team_eval(out, ctx)
        m.sort(key=lambda x: (not x["lead"], -x["rev"], x["sale"]))
        out["sales"] = [{k2: v for k2, v in x.items() if not k2.startswith("_") and k2 != "kind"} for x in m]
        groups.append(out)
    rest = {"rev": (company["revenue"] or 0) - sum(r["rev"] for r in rec.values()),
            "rev_p": (company["revenue_p"] or 0) - sum(r["rev_p"] for r in rec.values())}
    rr = rec.get("(Chưa gán)")
    if abs(rest["rev"]) > 0.5 or abs(rest["rev_p"]) > 0.5 or (rr and rr["debt"]):
        rd = rr["debt"] if rr and rr["debt"] else None
        groups.append({"key": "rest", "name": GROUP_NAME["rest"], "team": None, "kind": "rest", "n_sales": 0, "customers": None,
                       "rev": rest["rev"], "rev_p": rest["rev_p"], "buyers": None, "buyers_p": None, "own_new": None, "own_new_p": None,
                       "tg": None, "debt": {"debt": rd["debt"], "over": rd["over"], "over_p": rd["over_p"], "ratio": rd["ratio"],
                                            "ratio_p": rd["ratio_p"]} if rd else None,
                       "ev": None, "status": None, "why": [], "sales": []})

    tc, tp = task_cond(user, "assigned_to")
    td = today.isoformat()
    tasks = {"today": db.one(f"SELECT COUNT(*) n FROM tasks WHERE status='open' AND due_date=? {tc}", (td,) + tp)["n"],
             "overdue": db.one(f"SELECT COUNT(*) n FROM tasks WHERE status='open' AND due_date<? {tc}", (td,) + tp)["n"],
             "who": "all" if can(user, "task_all") else "team" if user.get("scope") == "team" else "mine"}
    me = None
    if sk == "own":
        x = rec.get(s if isinstance(s, str) else "")
        me = {k2: v for k2, v in x.items() if not k2.startswith("_") and k2 != "kind"} if x else None
    return {"period": {"from": f0, "to": t1, "prev_from": pf, "prev_to": PT[:10], "days": (d2 - d1).days + 1},
            "asof": db.get_meta("last_sync"), "at": work.now().isoformat(timespec="minutes"),
            "scope": sk, "filtered": filtered, "company": company, "series": series, "target": target, "debt": debt,
            "groups": groups, "me": me, "tasks": tasks, "eval": ev_on,
            "conclusions": _concl_business(company, sk, filtered, groups, target, debt, tasks, pg, ev_on, me),
            "rules": RULES_BUSINESS}


def _concl_business(co, sk, filtered, groups, target, debt, tasks, pg, ev_on, me):
    out = []
    a, b = co["revenue"] or 0, co["revenue_p"] or 0
    least = TH["rev_co"] if sk == "all" and not filtered else TH["rev_team"]
    lab = ("Doanh số khách của bạn" if sk == "own" else "Doanh số (đang lọc sale)" if filtered    # trưởng nhóm lọc 1 sale: không ghi "của team"
           else "Doanh số khách của team" if sk == "team" else "Doanh số")
    if b > 0.5:
        c = (a - b) / b
        if abs(a - b) >= least and abs(c) >= TH["rel"]:
            lvl, txt = ("good" if c > 0 else "bad"), f"{lab} {_money(a)}, {'tăng' if c > 0 else 'giảm'} {_pc(abs(c) * 100)} so kỳ trước ({_money(b)})"
        else:
            lvl, txt = "info", f"{lab} {_money(a)}, gần bằng kỳ trước ({_money(b)})"
    elif a > 0.5:
        lvl, txt = "info", f"{lab} {_money(a)} (kỳ trước chưa có)"
    else:
        lvl, txt = "info", f"{lab}: chưa có hoá đơn trong kỳ"
    teams = [g for g in groups if g["kind"] == "team"]
    if len(teams) >= 2:
        mv = sorted((g["rev"] - g["rev_p"], g["name"]) for g in teams)
        parts = []
        if mv[-1][0] >= TH["rev_team"]:
            parts.append(f"{mv[-1][1]} +{_money(mv[-1][0])}")
        if mv[0][0] <= -TH["rev_team"]:
            parts.append(f"{mv[0][1]} −{_money(-mv[0][0])}")
        if parts:
            txt += " — " + ", ".join(parts)
    out.append({"level": lvl, "text": txt, "href": "#sales/handover" if "sales" in pg else None})

    if target:
        mm = _mm(target["ym"])
        if target["current"] and target["days_passed"] < TH["min_day"]:
            lvl = "info"
            txt = f"Chỉ tiêu tháng {mm}: đạt {_pc(target['pct'])} — mới qua {target['days_passed']} ngày, chưa so tiến độ"
        elif target["current"]:
            pace = target["pct"] / target["time_pct"] if target["time_pct"] else 0
            lvl = "good" if pace >= TH["pace_up"] else "info" if pace >= TH["pace_down"] else "warn" if pace >= TH["pace_bad"] else "bad"
            txt = (f"Chỉ tiêu tháng {mm}: đạt {_pc(target['pct'])} khi đã qua {_pc(target['time_pct'])} thời gian — "
                   f"dự kiến cuối tháng {_pc(target['forecast_pct'])}")
        else:
            p = target["pct"]
            lvl = "good" if p >= TH["tg_up"] else "bad" if p < TH["tg_down"] else "warn"
            txt = f"Chỉ tiêu tháng {mm}: đạt {_pc(p)} ({_money(target['actual'])} / {_money(target['target'])})"
        out.append({"level": lvl, "text": txt, "href": "#kpi" if "kpi" in pg else None})

    if debt:
        o, po = debt["over"] or 0, (debt["prev"] or {}).get("over")
        least = TH["over_co"] if sk == "all" and not filtered else TH["over_team"]
        if po is None:
            lvl, txt = "info", f"Nợ quá hạn {_money(o)}"
        elif o <= 0.5 and po <= 0.5:
            lvl, txt = "good", "Không có nợ quá hạn"
        else:
            dl = o - po
            if abs(dl) >= least and (po <= 0.5 or abs(dl) / po >= TH["rel"]):
                lvl = "bad" if dl > 0 else "good"
                txt = f"Nợ quá hạn {_money(o)}, {'tăng' if dl > 0 else 'giảm'} {_money(abs(dl))} so cuối tháng trước ({_money(po)})"
            else:
                lvl, txt = "info", f"Nợ quá hạn {_money(o)}, gần bằng cuối tháng trước ({_money(po)})"
        gs = [g for g in groups if g["kind"] in ("team", "none") and g["debt"] and g["debt"]["over"] > 0.5]
        if len(gs) >= 2 and o > 0.5:
            tg = max(gs, key=lambda g: g["debt"]["over"])
            txt += f" — {_pc(tg['debt']['over'] / o * 100, 0)} ở {tg['name']}"
        out.append({"level": lvl, "text": txt, "href": "#debts"})

    if ev_on:
        href = "#sales/handover"
        if sk == "own":
            if me and me.get("status"):
                st = me["status"]
                why = _first(me["why"], "▼" if st == "warn" else "▲") or (me["why"][0] if me["why"] else "")
                out.append({"level": {"grow": "good", "warn": "bad"}.get(st, "info"),
                            "text": f"Đánh giá của bạn: {EV_NAME[st]}" + (f" — {why}" if why else ""), "href": href})
        else:
            mem = [(x, g) for g in groups if g["kind"] in ("team", "none") for x in g["sales"]]
            for st, lvl in (("warn", "bad"), ("grow", "good")):
                L = [f"{x['sale']} ({g['name']})" for x, g in mem if x["status"] == st]
                if L:
                    out.append({"level": lvl, "text": _names_line(len(L), "sale " + EV_NAME[st], L), "href": href})

    if tasks["overdue"] or tasks["today"]:
        who = {"all": " (toàn công ty)", "team": " của team", "mine": " của bạn"}[tasks["who"]]
        if tasks["overdue"]:
            lvl, txt = "warn", f"{tasks['overdue']} việc chăm sóc khách quá hạn{who} · hôm nay {tasks['today']} việc"
        else:
            lvl, txt = "info", f"Hôm nay có {tasks['today']} việc chăm sóc khách{who}"
        out.append({"level": lvl, "text": txt, "href": "#tasks" if "tasks" in pg else None})
    return out[:5]


# ---------------------------------------------------------------------------
# Tab Con người
# ---------------------------------------------------------------------------
def _win(ym, cur_ym):
    today = work.now().date()
    M = _month(ym, cur_ym, today)
    d1, d2 = M["first"], (today if M["current"] else M["last"])
    pym = reports._ym_prev(ym)
    p1, p2 = _bounds(pym)
    a2p = min(p2, p1 + (d2 - d1)) if M["current"] else p2     # chuyên cần: cùng số ngày đầu tháng trước
    return dict(M, d1=d1, d2=d2, prev_ym=pym, p1=p1, p2=p2, a2p=a2p, today=today)


def _hol(d1, d2):
    """(số ngày lễ T2–T7 trong [d1, d2], phần ngày làm bị mất vì lễ: T7 tính nửa ngày như giờ khoán)."""
    n, lost = 0, 0.0
    for r in db.rows("SELECT d FROM ts_holidays WHERE d BETWEEN ? AND ?", (d1.isoformat(), d2.isoformat())):
        try:
            wd = date.fromisoformat(str(r["d"])[:10]).weekday()
        except ValueError:
            continue
        if wd < 6:
            n += 1
            lost += 1 if wd < 5 else 0.5
    days = work.workdays(d1, d2)
    return n, (lost / days if days else 0.0)


def _att_map(a1, a2, users=None):
    """{tài khoản: tổng chấm công (timesheet._sum)} trong [a1, a2] của nhân sự đang làm có tài khoản — cách tính của bảng công cả công ty."""
    ppl = [p for p in db.rows("SELECT * FROM ts_people WHERE active=1 AND COALESCE(username,'')<>'' ORDER BY position, name")
           if users is None or p["username"] in users]
    if not ppl or a2 < a1:
        return {}
    shifts, hol, rows, grace, reg = timesheet._ctx(a1, a2, [p["id"] for p in ppl] if users is not None else None)
    today = work.now().date()
    out = {}
    for p in ppl:
        days, d = [], a1
        while d <= a2:
            k = (p["id"], d.isoformat())
            days.append(timesheet.calc(p, d, rows.get(k), shifts, hol, grace, today, reg.get(k)))
            d += timedelta(days=1)
        out.setdefault(p["username"], timesheet._sum(days))
    return out


def _att_short(t):
    return None if t is None else {"late": t["late_n"], "absent": t["absent"], "leave": round((t["leave"] or 0) + (t["unpaid"] or 0), 2)}


def _att_row(c, p):
    if c is None:
        return None
    p = p or {}
    return {"late": c["late_n"], "late_p": p.get("late_n", 0), "late_min": c["late"], "absent": c["absent"], "absent_p": p.get("absent", 0),
            "leave": round((c["leave"] or 0) + (c["unpaid"] or 0), 2),
            "leave_p": round((p.get("leave") or 0) + (p.get("unpaid") or 0), 2), "work": c["work"], "none": c["none"]}


def _att_full(t):
    keys = ("work", "leave", "unpaid", "absent", "late_n", "late", "early_n", "ot", "none")
    return None if t is None else {k: t.get(k, 0) for k in keys}


def _sale_users():
    out = {}
    for r in db.rows("""SELECT username, TRIM(sale_name) s FROM crm_users WHERE COALESCE(active,1)=1 AND COALESCE(sale_name,'')<>''
                        ORDER BY username"""):
        out.setdefault(r["s"], r["username"])
    return out


def _sale_ctx(W, rep):
    return {"current": W["current"], "days_passed": W["days_passed"], "time_pct": W["time_pct"], "rev_key": _rev_key(rep),
            "grp": _grp(rep), "lead_auto": todo.LEAD_AUTO_FROM[:7] <= W["ym"] <= kpi_close.LEAD_TODO_FROM,     # tháng đầu To-do leader: tháng trước tự ĐẠT
            "lead_new": W["ym"] == kpi_close.LEAD_TODO_FROM}


def _sale_person(r, p, ctx, att):
    s_, why, _ = sale_eval(r, p, dict(ctx, att=att))
    rk, g = ctx["rev_key"], ctx["grp"]
    it, pit = (r.get("items") or {}).get(rk) or {}, ((p or {}).get("items") or {}).get(rk) or {}
    pace = None
    if ctx["current"] and it.get("pct") is not None and ctx["time_pct"]:
        pace = round(it["pct"] / ctx["time_pct"], 3)
    return {"key": r["sale"], "name": r["sale"], "team": r.get("team"), "lead": bool(r.get("lead")), "score": r.get("score"),
            "score_p": (p or {}).get("score"), "coverage": r.get("coverage"), "rev_pct": it.get("pct"), "rev_pct_p": pit.get("pct"),
            "pace": pace, "grp": (r.get("groups") or {}).get(g) if g else None,
            "grp_p": ((p or {}).get("groups") or {}).get(g) if g else None, "grp_name": g, "status": s_, "why": why}


def _sales_block(user, W, cur_ym, att_c, att_p):
    rep, repp = _kt(W["ym"], cur_ym), _kt(W["prev_ym"], cur_ym)
    rows = [r for r in rep.get("rows") or [] if allowed(user, r["sale"])]
    prev = {r["sale"]: r for r in (repp or {}).get("rows") or []}
    ctx = _sale_ctx(W, rep)
    su = _sale_users()
    torder = {t["team"]: i for i, t in enumerate(rep.get("teams") or [])}
    idx = {r["sale"]: i for i, r in enumerate(rows)}
    rows.sort(key=lambda r: (torder.get(r.get("team"), 10 ** 6), not r.get("lead"), idx[r["sale"]]))
    people = []
    for r in rows:
        u = su.get(r["sale"])
        att = {"cur": _att_short(att_c.get(u)), "prev": _att_short(att_p.get(u))} if att_c is not None and u in att_c else None
        x = _sale_person(r, prev.get(r["sale"]), ctx, att)
        x["att"] = _att_row(att_c.get(u), att_p.get(u)) if att else None
        people.append(x)
    vis = {r.get("team") for r in rows}
    pteam = {t["team"]: t for t in (repp or {}).get("teams") or []}
    teams = [{"team": t["team"], "n": t.get("n"), "avg": t.get("avg"), "avg_p": (pteam.get(t["team"]) or {}).get("avg"),
              "lead": t.get("lead"), "lead_score": t.get("lead_score")} for t in rep.get("teams") or [] if t["team"] in vis]
    return {"code": "SALE", "name": "Kinh doanh", "kind": "sale", "metric": "KPI tổng hợp",
            "avg": _avg(r.get("score") for r in rows),
            "avg_p": _avg(r.get("score") for r in (repp or {}).get("rows") or [] if allowed(user, r["sale"])),
            "counts": {k: sum(1 for x in people if x["status"] == k) for k in ("grow", "stable", "warn", "na")},
            "teams": teams, "people": people, "rev_key": ctx["rev_key"], "grp_name": ctx["grp"]}


def _work_depts():
    D = [d for d in work.depts() if d["code"] not in NOT_SCORED]
    return sorted(D, key=lambda d: (DEPT_ORDER.index(d["code"]) if d["code"] in DEPT_ORDER else len(DEPT_ORDER), d["name"] or d["code"]))


def _goals(user, code, ym, pym):
    """KPI tháng (wkgoal) từng người của phòng ở 2 tháng — chỉ khi phòng có chỉ tiêu tuần ở một trong hai tháng."""
    if not db.one("SELECT 1 x FROM kpi_goals WHERE dept=? AND ym IN (?,?) LIMIT 1", (code, ym, pym)):
        return None, None
    out = []
    for m in (ym, pym):
        try:
            out.append({p["username"]: p for p in wkgoal.month(dept=code, ym=m, user=user)["people"]})
        except HTTPException:
            raise
        except Exception:
            log.exception("wkgoal.month %s %s", code, m)
            out.append({})
    return out[0], out[1]


def _goal_month(user, code, m, who, ym, gc, gp):
    """KPI tháng (wkgoal) của một người trong tháng m cho biểu đồ 6 tháng; tháng đang xem / tháng trước dùng lại số đã tính."""
    if m == ym and gc is not None:
        return (gc.get(who) or {}).get("month")
    if m == reports._ym_prev(ym) and gp is not None:
        return (gp.get(who) or {}).get("month")
    try:
        return next((p.get("month") for p in wkgoal.month(dept=code, ym=m, user=user)["people"] if p["username"] == who), None)
    except Exception:
        log.exception("wkgoal.month %s %s", code, m)
        return None


def _self_share(code, d1, d2):
    """Phòng không cần duyệt: phần giờ đã duyệt trong kỳ là việc tự tạo, theo người."""
    out = {}
    for r in db.rows("""SELECT assignee, SUM(hours) h, SUM(CASE WHEN source='self' THEN hours ELSE 0 END) hs FROM work_items
                        WHERE dept=? AND status='approved' AND done_at >= ? AND done_at < ? GROUP BY 1""",
                     (code, d1.isoformat(), (d2 + timedelta(days=1)).isoformat())):
        if (r["h"] or 0) > 0:
            out[r["assignee"]] = (r["hs"] or 0) / r["h"]
    return out


def _work_c(r, g):
    return {"kpi": r.get("kpi_pct"), "khoan": r.get("khoan"), "n_total": r.get("n_total") or 0, "overdue": r.get("overdue_open") or 0,
            "tasks": r.get("tasks") or 0, "ontime": r.get("ontime_pct"), "month": (g or {}).get("month"),
            "hours_review": r.get("hours_review") or 0}


def _work_person(r, pr, gc, gp, att_c, att_p, ctx):
    """Dòng một người phòng nội bộ + đánh giá — dùng chung cho danh sách và cửa sổ chi tiết (cùng câu trả lời)."""
    u = r["username"]
    c, p = _work_c(r, gc), _work_c(pr or {"khoan": 0}, gp)
    c["att"], p["att"] = _att_short(att_c.get(u)) if att_c else None, _att_short(att_p.get(u)) if att_p else None
    st, why, _ = work_eval(c, p, ctx)
    return {"key": u, "name": r["name"], "manager": bool(r.get("manager")), "kpi": r.get("kpi_pct"), "kpi_p": (pr or {}).get("kpi_pct"),
            "rank": r.get("rank"), "hours": round((r.get("hours_done") or 0) + (r.get("mgr_hours") or 0), 2), "khoan": r.get("khoan"),
            "hours_review": r.get("hours_review") or 0, "n_total": r.get("n_total") or 0, "n_total_p": (pr or {}).get("n_total") or 0,
            "overdue": r.get("overdue_open") or 0, "overdue_p": (pr or {}).get("overdue_open") or 0, "tasks": r.get("tasks") or 0,
            "tasks_p": (pr or {}).get("tasks") or 0, "ontime": r.get("ontime_pct"), "ontime_p": (pr or {}).get("ontime_pct"),
            "month": (gc or {}).get("month"), "month_p": (gp or {}).get("month"), "goal_rank": (gc or {}).get("rank"),
            "att": _att_row(att_c.get(u), att_p.get(u)) if att_c and u in att_c else None, "status": st, "why": why}


def _work_ctx(hol, share, u):
    return {"hol_cur": hol["cur"][0], "hol_prev": hol["prev"][0], "hol_cur_share": hol["cur"][1], "hol_prev_share": hol["prev"][1],
            "self_share": share.get(u) if share is not None else None}


def _work_block(user, d, W, hol, att_c, att_p, t):
    code, cfg = d["code"], d["cfg"]
    rows = work.kpi_rows(code, W["d1"], W["d2"], t)
    if not rows:
        return None
    prow = {r["username"]: r for r in work.kpi_rows(code, W["p1"], W["p2"], t)}
    gc, gp = _goals(user, code, W["ym"], W["prev_ym"])
    share = _self_share(code, W["d1"], W["d2"]) if cfg.get("no_approve") else None
    people = [_work_person(r, prow.get(r["username"]), (gc or {}).get(r["username"]), (gp or {}).get(r["username"]), att_c, att_p,
                           _work_ctx(hol, share, r["username"])) for r in rows]
    people.sort(key=lambda x: (x["status"] == "na", -(x["kpi"] or 0), x["name"]))
    rv = db.rows("SELECT done_at FROM work_items WHERE dept=? AND status='review'", (code,))
    ages = [(t - work._dt(r["done_at"])).days for r in rv if r["done_at"]]
    have = [x for x in people if x["n_total"]]
    havep = [x for x in people if x["n_total_p"]]
    return {"code": code, "name": d["name"], "kind": "work", "metric": "KPI năng suất",
            "approver": bool(cfg.get("no_approve")) or any(p["manager"] and p["dept"] == code for p in work.people()),
            "no_approve": bool(cfg.get("no_approve")), "goals": gc is not None,
            "avg": _avg(x["kpi"] for x in have), "avg_p": _avg(x["kpi_p"] for x in havep),
            "month_avg": _avg(x["month"] for x in people) if gc is not None else None,
            "month_avg_p": _avg(x["month_p"] for x in people) if gc is not None else None,
            "counts": {k: sum(1 for x in people if x["status"] == k) for k in ("grow", "stable", "warn", "na")},
            "review": len(rv), "review_old": sum(1 for a in ages if a >= TH["review_days"]), "people": people}


@router.get("/people")
def people_view(ym: str = None, user=Depends(current_user)):
    _need_boss(user)
    ym, cur_ym = _ym(ym)
    W = _win(ym, cur_ym)
    t = work.now()
    cans = {"sales": "kpi" in _pages(user), "attendance": bool(timesheet.mgr(user))}
    hol = {"cur": _hol(W["d1"], W["d2"]), "prev": _hol(W["p1"], W["p2"])}
    att_c = _att_map(W["d1"], W["d2"]) if cans["attendance"] else None
    att_p = _att_map(W["p1"], W["a2p"]) if cans["attendance"] else None
    depts = []
    if cans["sales"]:
        try:
            b = _sales_block(user, W, cur_ym, att_c, att_p or {})
            if b["people"]:
                depts.append(b)
        except HTTPException:
            raise
        except Exception:                            # KPI tổng hợp lỗi: vẫn xem được các phòng nội bộ
            log.exception("kpi_total.report")
    for d in _work_depts():
        b = _work_block(user, d, W, hol, att_c, att_p or {}, t)
        if b:
            depts.append(b)
    allp = [x for b in depts for x in b["people"]]
    work_d = [b for b in depts if b["kind"] == "work"]
    sb = next((b for b in depts if b["kind"] == "sale"), None)
    wp = [x for b in work_d for x in b["people"]]
    summary = {"people": len(allp), **{k: sum(1 for x in allp if x["status"] == k) for k in ("grow", "stable", "warn", "na")},
               "sales_avg": sb["avg"] if sb else None, "sales_avg_p": sb["avg_p"] if sb else None,
               "prod_avg": _avg(b["avg"] for b in work_d), "prod_avg_p": _avg(b["avg_p"] for b in work_d),
               "overdue": sum(x["overdue"] for x in wp), "overdue_p": sum(x["overdue_p"] for x in wp),
               "late": sum(v["late_n"] for v in att_c.values()) if att_c is not None else None,
               "late_p": sum(v["late_n"] for v in (att_p or {}).values()) if att_c is not None else None,
               "absent": sum(v["absent"] for v in att_c.values()) if att_c is not None else None,
               "absent_p": sum(v["absent"] for v in (att_p or {}).values()) if att_c is not None else None}
    return {"ym": ym, "prev_ym": W["prev_ym"], "current": W["current"], "days_passed": W["days_passed"], "days_total": W["days_total"],
            "time_pct": W["time_pct"],
            "period": {"from": W["d1"].isoformat(), "to": W["d2"].isoformat(), "prev_from": W["p1"].isoformat(),
                       "prev_to": W["p2"].isoformat(), "att_prev_to": W["a2p"].isoformat()},
            "asof": db.get_meta("last_sync"), "at": t.isoformat(timespec="minutes"), "can": cans,
            "holidays": {"cur": hol["cur"][0], "prev": hol["prev"][0]}, "summary": summary, "depts": depts,
            "conclusions": _concl_people(W, depts, hol, cans), "rules": RULES_PEOPLE}


def _concl_people(W, depts, hol, cans):
    out = []
    lab = {}
    for b in depts:
        for x in b["people"]:
            lab[(b["code"], x["key"])] = (x["team"] or "Kinh doanh") if b["kind"] == "sale" else b["name"]
    warn = [(b, x) for b in depts for x in b["people"] if x["status"] == "warn"]
    if warn:
        parts = [f"{x['name']} ({lab[(b['code'], x['key'])]}): {_first(x['why'], '▼') or x['why'][0]}" for b, x in warn[:3]]
        out.append({"level": "bad", "text": f"{len(warn)} người Cần chú ý — " + "; ".join(parts)
                    + (f"; và {len(warn) - 3} người khác" if len(warn) > 3 else ""), "href": None})
    grow = [(b, x) for b in depts for x in b["people"] if x["status"] == "grow"]
    if grow:
        out.append({"level": "good", "text": _names_line(len(grow), "người Phát triển",
                                                         [f"{x['name']} ({lab[(b['code'], x['key'])]})" for b, x in grow]), "href": None})
    sb = next((b for b in depts if b["kind"] == "sale"), None)
    if sb and sb["avg"] is not None:
        if W["current"]:
            slow = sum(1 for x in sb["people"] if x["pace"] is not None and x["pace"] < TH["pace_down"])
            slow = slow if W["days_passed"] >= TH["min_day"] else 0
            out.append({"level": "warn" if slow else "info",
                        "text": f"Kinh doanh: KPI tổng hợp TB {_pc(sb['avg'])} (tạm tính)"
                        + (f" — {slow} sale chậm tiến độ doanh số" if slow else ""), "href": "#kpi"})
        else:
            s, txt = _pdiff("KPI tổng hợp TB", sb["avg"], sb["avg_p"], TH["kpi_pt"])
            if sb["avg_p"] is None:                  # tháng trước chưa có điểm: không nói "gần bằng tháng trước"
                txt = f"KPI tổng hợp TB {_pc(sb['avg'])} (tháng trước chưa có số)"
            out.append({"level": "good" if s > 0 else "bad" if s < 0 else "info",
                        "text": "Kinh doanh: " + (txt or f"KPI tổng hợp TB {_pc(sb['avg'])}, gần bằng tháng trước ({_pc(sb['avg_p'])})"),
                        "href": "#kpi"})
    more_hol = hol["cur"][1] > hol["prev"][1] + 1e-9
    mv = []
    for b in depts:
        if b["kind"] != "work":
            continue
        s, _ = _pdiff(b["name"], b["avg"], b["avg_p"], TH["kpi_pt"])
        if s:
            mv.append((s, f"{b['name']} {_pc(b['avg'])} ({'tăng' if s > 0 else 'giảm'} {_pt(b['avg'] - b['avg_p'])} điểm)"))
    if mv:
        down = any(s < 0 for s, _ in mv)
        out.append({"level": "good" if not down else "info" if more_hol else "warn",
                    "text": "KPI năng suất so tháng trước: " + ", ".join(t for _, t in mv)
                    + (" — tháng này nhiều ngày lễ hơn, phần giảm không chấm" if down and more_hol else ""), "href": "#work"})
    old = [(b["name"], b["review_old"]) for b in depts if b["kind"] == "work" and b["review_old"]]
    if old:
        out.append({"level": "warn", "text": f"{sum(n for _, n in old)} việc chờ duyệt quá {TH['review_days']} ngày ("
                    + ", ".join(f"{nm} {n}" for nm, n in old) + ")", "href": "#work"})
    if hol["cur"][0] or hol["prev"][0]:
        out.append({"level": "info", "text": f"Tháng này có {hol['cur'][0]} ngày lễ (tháng trước {hol['prev'][0]})"
                    + (": KPI năng suất giảm không bị chấm Cần chú ý" if more_hol else ""), "href": None})
    if cans["attendance"]:
        hp = db.rows("SELECT status, join_date, leave_date FROM hr_profiles")
        if hp:
            act = sum(1 for p in hp if p["status"] != "left")
            jn = sum(1 for p in hp if (p["join_date"] or "")[:7] == W["ym"])
            lf = sum(1 for p in hp if p["status"] == "left" and (p["leave_date"] or "")[:7] == W["ym"])
            out.append({"level": "info", "text": f"Nhân sự hiện có {act} người · tháng {_mm(W['ym'])} vào {jn}, nghỉ {lf}", "href": "#hrm"})
    return out[:6]


@router.get("/person")
def person_view(ym: str = None, kind: str = None, who: str = None, user=Depends(current_user)):
    _need_boss(user)
    if kind not in ("sale", "work"):
        raise HTTPException(400, "kind phải là sale hoặc work")
    if not who:
        raise HTTPException(400, "Thiếu người cần xem (who)")
    ym, cur_ym = _ym(ym)
    W = _win(ym, cur_ym)
    t = work.now()
    att_ok = bool(timesheet.mgr(user))
    if kind == "sale":
        if "kpi" not in _pages(user) or not allowed(user, who):
            raise HTTPException(403, "Không xem được KPI của sale này")
        rep, repp = _kt(ym, cur_ym), _kt(W["prev_ym"], cur_ym)
        r = next((x for x in rep.get("rows") or [] if x["sale"] == who), None)
        if not r:
            raise HTTPException(404, f"Không thấy {who} trong KPI tổng hợp tháng {_mm(ym)}")
        p = next((x for x in (repp or {}).get("rows") or [] if x["sale"] == who), None) or {}
        u = _sale_users().get(who)
        ac = _att_map(W["d1"], W["d2"], {u}) if att_ok and u else {}
        ap = _att_map(W["p1"], W["a2p"], {u}) if att_ok and u else {}
        att = {"cur": _att_short(ac.get(u)), "prev": _att_short(ap.get(u))} if u in ac else None
        x = _sale_person(r, p, _sale_ctx(W, rep), att)
        items = []
        for i in rep.get("items") or []:
            a, b = (r.get("items") or {}).get(i["k"]) or {}, (p.get("items") or {}).get(i["k"]) or {}
            items.append({"k": i["k"], "name": i.get("name"), "group": i.get("group"), "unit": i.get("unit"), "kind": i.get("kind"),
                          "page": i.get("page"), "weight": a.get("weight", i.get("weight")), "actual": a.get("actual"),
                          "target": a.get("target"), "pct": a.get("pct"), "score": a.get("score"), "actual_p": b.get("actual"),
                          "target_p": b.get("target"), "pct_p": b.get("pct")})
        return {"kind": "sale", "ym": ym, "prev_ym": W["prev_ym"], "current": W["current"], "time_pct": W["time_pct"],
                "days_passed": W["days_passed"], "name": who, "team": r.get("team"), "lead": bool(r.get("lead")),
                "status": x["status"], "why": x["why"], "score": r.get("score"), "score_p": p.get("score"), "own": r.get("own"),
                "team_avg": r.get("team_avg"), "coverage": r.get("coverage"), "rev_pct": x["rev_pct"], "pace": x["pace"],
                "cfg": {"cap": (rep.get("cfg") or {}).get("cap"), "lead": (rep.get("cfg") or {}).get("lead")}, "items": items,
                "groups": [{"name": g, "v": (r.get("groups") or {}).get(g), "v_p": (p.get("groups") or {}).get(g)}
                           for g in rep.get("groups") or []],
                "att": {"cur": _att_full(ac.get(u)), "prev": _att_full(ap.get(u))} if u in ac else None}
    P = {p["username"]: p for p in work.people()}
    pp = P.get(who)
    D = {d["code"]: d for d in _work_depts()}
    if not pp or pp["dept"] not in D:
        raise HTTPException(404, "Không thấy nhân sự này ở phòng giao việc nào (phòng Kinh doanh xem theo KPI tổng hợp)")
    code, d = pp["dept"], D[pp["dept"]]
    if not work._mgr_of(user, code):
        raise HTTPException(403, "Không xem được KPI của phòng này")
    cur = work.kpi_rows(code, W["d1"], W["d2"], t, only=who, detail=True)
    if not cur:
        raise HTTPException(404, "Không thấy nhân sự trong phòng này")
    r = cur[0]
    pr = (work.kpi_rows(code, W["p1"], W["p2"], t, only=who) or [None])[0]
    gc, gp = _goals(user, code, ym, W["prev_ym"])
    share = _self_share(code, W["d1"], W["d2"]) if d["cfg"].get("no_approve") else None
    ac = _att_map(W["d1"], W["d2"], {who}) if att_ok else None
    ap = _att_map(W["p1"], W["a2p"], {who}) if att_ok else None
    hol = {"cur": _hol(W["d1"], W["d2"]), "prev": _hol(W["p1"], W["p2"])}
    row = _work_person(r, pr, (gc or {}).get(who), (gp or {}).get(who), ac, ap or {}, _work_ctx(hol, share, who))
    keys = ("kpi_pct", "rank", "mgr_hours", "khoan", "hours_review", "n_total", "n_done", "n_doing", "overdue_open",
            "not_accepted", "tasks", "ontime_pct", "level", "points_real")

    def summ(x):
        if not x:
            return None
        o = {k: x.get(k) for k in keys}
        o["kpi"], o["overdue"], o["ontime"] = o.pop("kpi_pct"), o.pop("overdue_open"), o.pop("ontime_pct")
        o["hours"] = round((x.get("hours_done") or 0) + (x.get("mgr_hours") or 0), 2)
        o["hours_done"] = x.get("hours_done")
        return o
    gm = {r["ym"] for r in db.rows("SELECT DISTINCT ym FROM kpi_goals WHERE dept=? AND username=?", (code, who))}
    series, m = [], ym
    for _ in range(6):
        a, b = _bounds(m)
        b = min(b, W["today"])
        x = (work.kpi_rows(code, a, b, t, only=who) or [{}])[0] if a <= b else {}
        idle = not x.get("n_total") and not x.get("mgr_hours")      # tháng chưa có việc nào (vd chưa dùng Giao việc): không vẽ cột 0%
        series.append({"ym": m, "kpi": None if idle else x.get("kpi_pct"), "rank": None if idle else x.get("rank"),
                       "n_total": x.get("n_total"), "month": _goal_month(user, code, m, who, ym, gc, gp) if m in gm else None})
        m = reports._ym_prev(m)
    series.reverse()
    names = work._names()
    lim = TH["list_max"]
    over = [{"code": i["code"], "title": i["title"], "due_at": i["due_at"], "assigner_name": names.get(i["assigner"], i["assigner"] or ""),
             "late_hours": i.get("late_hours")} for i in r.get("items_over") or []][:lim]
    unacc = [{"code": i["code"], "title": i["title"], "due_at": i["due_at"], "assigner_name": names.get(i["assigner"], i["assigner"] or ""),
              "late_hours": i.get("late_hours")} for i in r.get("items_unacc") or []][:lim]
    done = [{"code": i["code"], "title": i["title"], "hours_in": round(i.get("hours_in") or 0, 2), "due_state": i.get("due_state"),
             "done_at": i.get("done_at"), "status": i.get("status")} for i in reversed(r.get("items_done") or [])][:lim]
    goals = None
    g, gq = (gc or {}).get(who), (gp or {}).get(who)
    if g or gq:
        goals = {"total": (g or {}).get("total"), "rank": (g or {}).get("rank"), "month": (g or {}).get("month"),
                 "total_p": (gq or {}).get("total"), "month_p": (gq or {}).get("month"),
                 "items": [{"name": x.get("name"), "kind": x.get("kind"), "target": x.get("target"), "unit": x.get("unit"),
                            "avg": x.get("avg"), "pct": None if x.get("pct") is None else round(x["pct"] * 100, 1),
                            "weight": x.get("weight")} for x in (g or {}).get("goals") or []]}
    return {"kind": "work", "ym": ym, "prev_ym": W["prev_ym"], "current": W["current"], "username": who, "name": pp["name"],
            "dept": code, "dept_name": d["name"], "manager": bool(pp.get("manager")), "status": row["status"], "why": row["why"],
            "cur": summ(r), "prev": summ(pr), "series": series, "over": over, "unacc": unacc, "done": done, "goals": goals,
            "att": {"cur": _att_full((ac or {}).get(who)), "prev": _att_full((ap or {}).get(who))} if ac and who in ac else None,
            "links": {"work": {"dept": code, "from": W["d1"].isoformat(), "to": W["d2"].isoformat()}}}
