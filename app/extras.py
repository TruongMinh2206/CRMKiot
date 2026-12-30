"""KPI theo sale · Công việc & nhắc việc · Khách tiềm năng."""
import math
import re
from datetime import date, datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from starlette.concurrency import run_in_threadpool
from . import db, reports, config, work                  # work.now() gọi qua module (bài kiểm tra vá work.now)
from .main_auth import current_user, scope, allowed, col_in, is_mgr, can, team_names, task_names, task_cond, task_key, sees_customers, is_admin

router = APIRouter(prefix="/api")

LEAD_STATUS = ["new", "contacted", "consulting", "won", "lost"]
LEAD_LABEL = {"new": "Mới", "contacted": "Đã liên hệ", "consulting": "Đang tư vấn", "won": "Đã chốt", "lost": "Thất bại"}
TASK_TYPES = {"call": "Gọi điện", "visit": "Ghé thăm", "message": "Nhắn tin", "birthday": "Chúc sinh nhật",
              "reorder": "Nhắc mua lại", "winback": "Kéo lại KH", "debt": "Nhắc công nợ", "other": "Khác"}


def _now():
    return datetime.now().isoformat(timespec="minutes")


def _is_mgr(user):
    return is_mgr(user)


def _my_sale(user):
    """Tên sale của chính người đăng nhập — dùng làm mặc định khi giao việc, tạo lead."""
    return user.get("sale_name") if team_names(user) is not None else None


# ===========================================================================
# KPI
# ===========================================================================
YM_RE = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def _ym_ok(ym):
    return bool(YM_RE.fullmatch(str(ym or "")))


def _kpi_ym(ym):
    """Tháng xem ở trang KPI: mặc định tháng hiện tại theo giờ Việt Nam; sai định dạng → 400."""
    ym = (ym or work.now().strftime("%Y-%m"))[:7]
    if not _ym_ok(ym):
        raise HTTPException(400, "Tháng không hợp lệ (YYYY-MM)")
    return ym


def _mm(ym):
    return f"{ym[5:7]}/{ym[:4]}"


def kpi_sales():
    """Những người được đặt / xếp hạng KPI: tên sale của các tài khoản Sale và Trưởng nhóm sale đang mở."""
    return sorted({r["sale_name"] for r in db.rows("""SELECT sale_name FROM crm_users WHERE COALESCE(active,1)=1
        AND role IN ('sale','lead') AND COALESCE(sale_name,'')<>''""")})


def kpi_report(ym):
    """Số thực đạt + chỉ tiêu doanh số / KH mới / KH có mua tháng ym của mọi người được đặt KPI (kpi_sales), xếp hạng, dự báo.
    * Từ tháng kpi_close.DEF_FROM ("def": "v2"): doanh số = cột TỔNG của Bảng doanh số theo cách tính đang chọn ở Xếp team
      (report_basis, chưa chọn = theo sale phụ trách khách, như trang Bảng doanh số); KH mới = khách mua lần đầu (hoá đơn > 0đ đầu
      tiên trong lịch sử CRM, không tính khách sếp); KH có mua = khách có hoá đơn > 0đ trong tháng; cả hai tính cho người được
      tính doanh số (reports.kpi_actuals).
    * Tháng trước mốc ("v1"): giữ cách cũ (reports.customers_by_sale: khách đang mở theo sale phụ trách, KH mới = thẻ khách tạo
      trong tháng, KH có mua tính cả hoá đơn 0đ; cách tính "như kế toán" tính như theo sale phụ trách).
    unassigned: doanh số không về tài khoản sale nào (VD người bán "Kế toán bán hàng", "(Không rõ)", tên sale cũ) để soát trước khi
    chốt tháng. Mỗi dòng có target_by / target_at: ai đặt chỉ tiêu (tên hiển thị), lúc nào (kpi_targets.set_by / set_at)."""
    from . import kpi_close
    first = date.fromisoformat(ym + "-01")
    last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    today = work.now().date()
    to_d = min(last, today) if first <= today else first
    v2 = ym >= kpi_close.DEF_FROM
    basis = db.get_meta("report_basis") or "customer"
    if v2:
        actual = reports.kpi_actuals(first.isoformat(), to_d.isoformat(), basis)
        cats = reports.kpi_cats(first.isoformat(), to_d.isoformat(), basis)
    else:
        basis = "invoice" if basis == "invoice" else "customer"
        actual = {r["sale"]: r for r in reports.customers_by_sale(first.isoformat(), to_d.isoformat())}
        cats = {s: a.get("cats") for s, a in actual.items()}
    targets = {r["sale"]: r for r in db.rows("SELECT * FROM kpi_targets WHERE ym=?", (ym,))}
    who = {u["username"]: u["display_name"] or u["username"] for u in db.rows("SELECT username, display_name FROM crm_users")}
    who.setdefault(config.ADMIN_USER, "Quản trị")                     # tài khoản quản trị đặt bằng biến môi trường
    only = set(kpi_sales())
    sales = only or (set(actual) | set(targets))
    days_total = (last - first).days + 1
    days_passed = max(1, min(days_total, (today - first).days + 1)) if first <= today else 0
    out = []
    for s in sales:
        a = actual.get(s, {})
        t = targets.get(s, {})
        row = {"sale": s, "revenue": a.get("revenue", 0), "new_customers": a.get("new_customers", 0),
               "buying_customers": a.get("buying_customers", 0), "invoices": a.get("invoices", 0), "cats": cats.get(s),
               "revenue_target": t.get("revenue_target") or 0, "new_customers_target": t.get("new_customers_target") or 0,
               "buying_customers_target": t.get("buying_customers_target") or 0,
               "target_by": who.get(t.get("set_by"), t.get("set_by")), "target_at": t.get("set_at")}
        for k in ("revenue", "new_customers", "buying_customers"):
            tg = row[k + "_target"]
            row[k + "_pct"] = round(row[k] / tg * 100, 1) if tg else None
        # dự báo cuối tháng theo tốc độ hiện tại
        row["revenue_forecast"] = round(row["revenue"] / days_passed * days_total) if days_passed else 0
        row["forecast_pct"] = round(row["revenue_forecast"] / row["revenue_target"] * 100, 1) if row["revenue_target"] else None
        out.append(row)
    out.sort(key=lambda r: (-(r["revenue_pct"] or -1), -r["revenue"]))
    for i, r in enumerate(out, 1):
        r["rank"] = i
    unassigned = sorted(({"sale": s, "revenue": a.get("revenue") or 0} for s, a in actual.items()
                         if only and s not in only and round(a.get("revenue") or 0)), key=lambda x: -x["revenue"])
    return {"ym": ym, "days_total": days_total, "days_passed": days_passed, "rows": out, "sales": sorted(sales),
            "time_pct": round(days_passed / days_total * 100) if days_total else 0,
            "def": "v2" if v2 else "v1", "def_from": kpi_close.DEF_FROM, "basis": basis, "unassigned": unassigned}


def kpi_view(ym):
    """Tab Doanh số & chỉ tiêu tháng ym cho mọi người (chưa lọc theo người xem, chưa có cờ sửa): kpi_report + team của từng dòng
    (row["team"]) và teams theo thứ tự bảng Xếp team. Bản chốt tháng (kpi_close, snapshot["rev"]) lưu đúng kết quả này."""
    r = kpi_report(ym)
    tm = {t["sale"]: (t["team"] or "").strip() for t in db.rows("SELECT sale, team FROM teams ORDER BY position, team")}
    for x in r["rows"]:
        x["team"] = tm.get(x["sale"], "")
    r["teams"] = list(dict.fromkeys(t for t in tm.values() if t and t in {x["team"] for x in r["rows"]}))   # thứ tự như bảng Xếp team
    return r


def _edit_flags(user, ym):
    """(edit_sales, edit_lock) của người xem cho tháng ym. edit_sales: None = đặt được cho mọi sale, [] = chỉ xem;
    edit_lock: lý do tháng này đang khoá đặt chỉ tiêu với người này (đã chốt / đã qua / quá hạn của trưởng nhóm) — chỉ báo cho
    người có quyền đặt; có lý do thì edit_sales = []."""
    from . import kpi_close
    ed = kpi_editable(user)
    lock = kpi_close.target_lock(user, ym) if ed is None or ed else None
    return ([] if lock else (None if ed is None else sorted(ed))), lock


@router.get("/kpi")
def kpi_get(ym: str = None, user=Depends(current_user)):
    """Tab Doanh số & chỉ tiêu. Tháng đã chốt KPI đọc bản chốt (kpi_close), không tính lại; closed = ai chốt, lúc nào, ghi chú."""
    from . import kpi_close
    ym = _kpi_ym(ym)
    c = kpi_close.closed(ym)
    snap = (kpi_close.snapshot(ym) or {}) if c else {}
    r = snap.get("rev") or kpi_view(ym)
    r["rows"] = [x for x in r["rows"] if allowed(user, x["sale"])]
    vis = {x.get("team") for x in r["rows"]}
    r["teams"] = [t for t in r.get("teams") or [] if t in vis]
    r["edit_sales"], r["edit_lock"] = _edit_flags(user, ym)
    r["closed"] = c
    if team_names(user) is not None:                 # doanh số chưa về sale nào: chỉ người xem được mọi sale
        r["unassigned"] = []
    return r


def kpi_editable(user):
    """Ai đặt chỉ tiêu cho ai: quyền quản lý dữ liệu (kế toán, BGĐ, quản trị) → mọi sale, kể cả trưởng nhóm (None);
    trưởng nhóm sale → thành viên trong team mình, KHÔNG gồm chính mình và trưởng nhóm khác (chỉ tiêu trưởng nhóm do quản lý đặt);
    còn lại → không ai (tập rỗng). Tháng nào được đặt: kpi_close.target_lock."""
    if _is_mgr(user):
        return None
    if (user.get("scope") or "") != "team":
        return set()
    from . import todo                               # import trong hàm, tránh vòng import
    me, leads = (user.get("sale_name") or "").strip(), todo.auto_sales()
    return {n for n in (team_names(user) or []) if n and n.strip() != me and n.strip() not in leads}


def _tnum(v, cast, what):
    try:
        x = cast(float(str(v).replace(",", ".")) if v not in (None, "") else 0)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{what} phải là số")
    if x < 0:
        raise HTTPException(400, f"{what} không được âm")
    return x


@router.post("/kpi")
async def kpi_set(request: Request, user=Depends(current_user)):
    """Đặt chỉ tiêu doanh số / KH mới / KH có mua: rows = [{sale, ym, revenue_target, new_customers_target, buying_customers_target}].
    Kế toán / BGĐ / quản trị: mọi sale, mọi tháng chưa chốt. Trưởng nhóm sale: thành viên trong team (không cho chính mình và trưởng
    nhóm khác), tháng này tới hết ngày lead_day (⚙ KPI tổng hợp), tháng sau lúc nào cũng được — tháng khoá → 409 cho cả lần lưu
    (kpi_close.check_target_edit). Dòng không được đặt trả lại trong skipped [{sale, ym, why}]. Chỉ ghi (kèm người đặt set_by,
    lúc đặt set_at) dòng có số đổi."""
    from . import kpi_close, todo
    ed = kpi_editable(user)
    if ed is not None and not ed:
        raise HTTPException(403, "Chỉ kế toán / BGĐ hoặc trưởng nhóm sale (cho thành viên trong team) đặt chỉ tiêu")
    b = await request.json()
    rows = [r for r in (b.get("rows") or [b]) if isinstance(r, dict) and str(r.get("sale") or "").strip()]
    yms = sorted({str(r.get("ym") or "") for r in rows})
    if any(not _ym_ok(m) for m in yms):
        raise HTTPException(400, "Tháng không hợp lệ (YYYY-MM)")
    for m in yms:
        kpi_close.check_target_edit(user, m)
    only = set(kpi_sales())
    me, leads = (user.get("sale_name") or "").strip(), (todo.auto_sales() if ed is not None else set())
    old = {(r["sale"], r["ym"]): _kpi_vals(r) for r in db.rows(
        f"SELECT * FROM kpi_targets WHERE ym IN ({','.join('?' * len(yms))})", tuple(yms))} if yms else {}
    put, changed, skipped = [], [], []
    for r in rows:
        s, m = str(r["sale"]), str(r["ym"])
        why = ("không phải tài khoản sale" if only and s not in only
               else None if ed is None or s in ed
               else "chỉ tiêu trưởng nhóm do kế toán / BGĐ đặt" if s.strip() == me or s.strip() in leads
               else "ngoài team của bạn")
        if why:
            skipped.append({"sale": s, "ym": m, "why": why})
            continue
        v = (_tnum(r.get("revenue_target"), float, f"Doanh số của {s}"), _tnum(r.get("new_customers_target"), int, f"KH mới của {s}"),
             _tnum(r.get("buying_customers_target"), int, f"KH có mua của {s}"))
        if v != old.get((s, m), (0.0, 0, 0)):          # chỉ ghi khi số đổi: lưu lại cả bảng không đổi người đặt
            old[(s, m)] = v
            put.append((s, m) + v)
            changed.append((s, m, _kpi_text(v)))
    by, at = user["username"], work._iso(work.now())
    with db.cursor() as con:
        for x in put:
            con.execute("""INSERT INTO kpi_targets(sale,ym,revenue_target,new_customers_target,buying_customers_target,set_by,set_at)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(sale,ym) DO UPDATE SET revenue_target=excluded.revenue_target,
                new_customers_target=excluded.new_customers_target,buying_customers_target=excluded.buying_customers_target,
                set_by=excluded.set_by,set_at=excluded.set_at""", x + (by, at))
    kpi_notify(user, changed)
    return {"ok": True, "skipped": skipped}


def _kpi_vals(r):
    return (float(r["revenue_target"] or 0), int(r["new_customers_target"] or 0), int(r["buying_customers_target"] or 0))


def _vnd(v):
    return f"{int(round(v or 0)):,}".replace(",", ".") + "đ"


def _kpi_text(v):
    return f"doanh số {_vnd(v[0])} · KH mới {v[1]} · KH có mua {v[2]}"


def kpi_notify(user, changes, note=""):
    """Báo từng sale vừa được đặt / đổi chỉ tiêu (chuông + đẩy ra máy tính / điện thoại). changes: [(sale, ym, nội dung)].
    Người tự đặt cho mình thì không tự báo (notify bỏ người thao tác)."""
    from . import live, notify
    who = user.get("display_name") or user["username"]
    for sale, ym, text in changes:
        to = notify.users_of(sale)
        if to:
            live.emit("kpi", who=user["username"], who_name=who, notify=to,
                      text=f"{who} đặt chỉ tiêu tháng {ym[5:7]}/{ym[:4]} cho bạn{note}: {text}")


@router.post("/kpi/copy")
async def kpi_copy(request: Request, user=Depends(current_user)):
    """Chép chỉ tiêu tháng `from` sang tháng `to` cho người tháng `to` chưa có chỉ tiêu (trưởng nhóm: chỉ thành viên trong team,
    không gồm chính mình và trưởng nhóm khác). Tháng `to` khoá với người này (đã chốt / đã qua / quá hạn của trưởng nhóm) → 409.
    Trả {ok, n: số người được chép, warn}: warn khi chép chỉ tiêu KH mới / KH có mua qua mốc đổi cách đếm (kpi_close.DEF_FROM)."""
    from . import kpi_close
    ed = kpi_editable(user)
    if ed is not None and not ed:
        raise HTTPException(403, "Chỉ kế toán / BGĐ hoặc trưởng nhóm sale chép chỉ tiêu")
    b = await request.json()
    src, dst = str(b.get("from") or ""), str(b.get("to") or "")
    if not (_ym_ok(src) and _ym_ok(dst)):
        raise HTTPException(400, "Tháng không hợp lệ (YYYY-MM)")
    kpi_close.check_target_edit(user, dst)
    lim, lp = ("", ()) if ed is None else (f" AND sale IN ({','.join('?' * len(ed))})", tuple(ed))
    had = {r["sale"] for r in db.rows("SELECT sale FROM kpi_targets WHERE ym=?", (dst,))}
    with db.cursor() as con:
        con.execute(f"""INSERT OR IGNORE INTO kpi_targets(sale,ym,revenue_target,new_customers_target,buying_customers_target,set_by,set_at)
                       SELECT sale,?,revenue_target,new_customers_target,buying_customers_target,?,? FROM kpi_targets WHERE ym=?{lim}""",
                    (dst, user["username"], work._iso(work.now()), src) + lp)
    new = [r for r in db.rows("SELECT * FROM kpi_targets WHERE ym=?", (dst,)) if r["sale"] not in had]
    kpi_notify(user, [(r["sale"], dst, _kpi_text(_kpi_vals(r))) for r in new if any(_kpi_vals(r))], " (chép từ tháng trước)")
    warn = None
    if src < kpi_close.DEF_FROM <= dst and any((r["new_customers_target"] or 0) or (r["buying_customers_target"] or 0) for r in new):
        warn = (f"Chỉ tiêu KH mới / KH có mua tháng {_mm(src)} đặt theo cách đếm cũ (thẻ tạo mới, tính cả hoá đơn 0đ) — "
                f"xem lại cho tháng {_mm(dst)}.")
    return {"ok": True, "n": len(new), "warn": warn}


# ---------------------------------------------------------------------------
# Đề xuất KPI theo số liệu: doanh số, khách mới, khách có mua của từng sale cho một tháng
def _m_add(d, k):
    """Ngày đầu tháng cách d k tháng."""
    m = d.month - 1 + k
    return date(d.year + m // 12, m % 12 + 1, 1)


def _m_range(d):
    return d.isoformat(), (_m_add(d, 1) - timedelta(days=1)).isoformat()


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def kpi_suggest(ym, growth=0.10, cap=0.50):
    """Đề xuất chỉ tiêu tháng `ym` cho từng sale / trưởng nhóm, cùng cách tính số thực đạt mà trang KPI dùng cho tháng `ym`: tháng
    đích từ kpi_close.DEF_FROM → reports.kpi_actuals (doanh số = TỔNG Bảng doanh số, KH mới = mua lần đầu > 0đ, KH có mua = có hoá
    đơn > 0đ, khách còn mua cũng chỉ tính hoá đơn > 0đ, cùng người được tính doanh số) áp cho cả các tháng lịch sử; trước mốc →
    customers_by_sale như cũ. Không đọc bản chốt tháng (số nhìn về phía trước).

    * Theo lịch sử: doanh số 3 tháng trọn gần nhất (trọng số 0,5 · 0,3 · 0,2, tháng gần nhất nặng nhất), không thấp hơn trung bình
      6 tháng; nhân hệ số mùa vụ (tháng này năm ngoái so với 3 tháng trước đó năm ngoái, toàn công ty, giới hạn 0,7 – 1,5) và tăng
      trưởng mong muốn.
    * Theo số khách: khách còn mua trong 6 tháng × tỉ lệ khách có mua mỗi tháng của mức chung công ty (trung vị các sale); nếu sale
      đang thấp hơn mức chung thì nâng KH có mua lên, nhiều nhất `cap` so với hiện tại. Doanh số theo số khách = KH có mua đề xuất ×
      doanh số / khách mua của chính sale × mùa vụ.
    * Đề xuất doanh số = số lớn hơn của hai cách; khách mới = trung bình gần đây × tăng trưởng.
    """
    from . import kpi_close
    target = date.fromisoformat(ym + "-01")
    cur = date.today().replace(day=1)
    h1 = _m_add(min(target, cur), -1)                   # tháng trọn gần nhất trước tháng đặt chỉ tiêu
    hs = [h1, _m_add(h1, -1), _m_add(h1, -2)]
    v2 = ym >= kpi_close.DEF_FROM
    if v2:
        basis = db.get_meta("report_basis") or "customer"
        fb = reports.first_buys(basis)                  # mua lần đầu của mọi khách: tính một lần, đếm cho từng kỳ
        tot = {r["s"]: r["n"] for r in db.rows(f"SELECT {reports.sale_expr()} s, COUNT(*) n FROM customers c WHERE c.is_active=1 GROUP BY 1")}

        def get(f, t):
            out = reports.kpi_actuals(f, t, basis, fb)
            for s, n in tot.items():
                out.setdefault(s, {"revenue": 0, "buying_customers": 0, "new_customers": 0, "invoices": 0})["total_customers"] = n
            return out
    else:
        get = lambda f, t: {r["sale"]: r for r in reports.customers_by_sale(f, t)}   # noqa: E731
    mon = [get(*_m_range(m)) for m in hs]
    six = get(_m_add(h1, -5).isoformat(), _m_range(h1)[1])
    ly = get(*_m_range(_m_add(target, -12)))
    ly3 = get(_m_add(h1, -14).isoformat(), _m_range(_m_add(h1, -12))[1])
    rev_ly, rev_ly3 = sum(r["revenue"] for r in ly.values()), sum(r["revenue"] for r in ly3.values()) / 3
    season = round(min(1.5, max(0.7, rev_ly / rev_ly3)), 2) if rev_ly > 0 and rev_ly3 > 0 else 1.0
    ref = min(target, cur)
    if v2:                                              # khách còn mua 6 tháng: có hoá đơn > 0đ, theo người được tính doanh số
        warm = reports.buyers((ref - timedelta(days=180)).isoformat(), (ref - timedelta(days=1)).isoformat(), basis)
    else:
        warm = {r["s"]: r["n"] for r in db.rows(f"""SELECT {reports.sale_expr()} s, COUNT(*) n FROM customers c WHERE c.is_active=1
            AND EXISTS (SELECT 1 FROM invoices i WHERE i.customer_id=c.id AND {reports.INV_OK} AND i.purchase_date >= ? AND i.purchase_date < ?)
            GROUP BY 1""", ((ref - timedelta(days=180)).isoformat(), ref.isoformat()))}
    targets = {r["sale"]: r for r in db.rows("SELECT * FROM kpi_targets WHERE ym=?", (ym,))}
    # sale mới chưa có doanh số 3 tháng trọn: lấy tốc độ bán của tháng đang chạy (khi đặt chỉ tiêu cho tháng sau, đã qua ≥ 7 ngày)
    pace, today = {}, date.today()
    if target > cur and (today - cur).days + 1 >= 7:
        passed, total = (today - cur).days + 1, (_m_add(cur, 1) - timedelta(days=1)).day
        pace = {s: (r["revenue"] or 0) / passed * total for s, r in get(cur.isoformat(), today.isoformat()).items()}
    w = (0.5, 0.3, 0.2)
    sales = kpi_sales()
    base = {}
    for s in sales:
        rv = [m.get(s, {}).get("revenue", 0) or 0 for m in mon]
        bu = [m.get(s, {}).get("buying_customers", 0) or 0 for m in mon]
        nw = [m.get(s, {}).get("new_customers", 0) or 0 for m in mon]
        base[s] = {"rev": rv, "buy": bu, "new": nw, "warm": warm.get(s, 0),
                   "rev6": (six.get(s, {}).get("revenue", 0) or 0) / 6, "new6": (six.get(s, {}).get("new_customers", 0) or 0) / 6,
                   "wrev": sum(a * b for a, b in zip(w, rv)), "wbuy": sum(a * b for a, b in zip(w, bu)),
                   "wnew": sum(a * b for a, b in zip(w, nw)), "total": max([m.get(s, {}).get("total_customers", 0) or 0 for m in mon] + [0])}
    acts = [b["wbuy"] / b["warm"] for b in base.values() if b["warm"] >= 20]
    bench = _median(acts)
    arpus = [sum(b["rev"]) / sum(b["buy"]) for b in base.values() if sum(b["buy"]) >= 10 and sum(b["rev"]) > 0]
    arpu_mid = _median(arpus) or 0
    mlab = lambda d: f"{d.month:02d}/{d.year}"                       # noqa: E731
    money = lambda v: f"{v / 1e6:,.1f} tr".replace(",", "X").replace(".", ",").replace("X", ".")  # noqa: E731
    rows = []
    for s in sales:
        b = base[s]
        hist_rev = max(b["wrev"], b["rev6"])
        by_pace = hist_rev <= 0 and pace.get(s, 0) > 0
        if by_pace:
            hist_rev = pace[s]
        if hist_rev <= 0 and not b["warm"] and not sum(b["buy"]):
            rows.append({"sale": s, "enough": False, "warm": b["warm"], "total": b["total"], "hist": b,
                         "current": {k: (targets.get(s) or {}).get(k) or 0 for k in ("revenue_target", "new_customers_target", "buying_customers_target")},
                         "reasons": ["Chưa có doanh số / khách mua 6 tháng gần đây — chưa đủ dữ liệu để đề xuất, đặt theo kế hoạch riêng."]})
            continue
        act = b["wbuy"] / b["warm"] if b["warm"] else None
        buy_hist = b["wbuy"] * (1 + growth)
        pot = bench * b["warm"] if bench and b["warm"] else 0
        buy_t = math.ceil(max(buy_hist, min(pot, b["wbuy"] * (1 + cap))))
        own_arpu = sum(b["rev"]) > 0 and sum(b["buy"]) > 0
        arpu = sum(b["rev"]) / sum(b["buy"]) if own_arpu else arpu_mid
        rev_hist = hist_rev * season * (1 + growth)
        rev_cust = buy_t * arpu * season
        rev_t = math.ceil(max(rev_hist, rev_cust) / 1e6) * 1e6
        new_t = math.ceil(max(b["wnew"], b["new6"]) * (1 + growth)) if max(b["wnew"], b["new6"]) > 0 else 0
        cur_t = {k: (targets.get(s) or {}).get(k) or 0 for k in ("revenue_target", "new_customers_target", "buying_customers_target")}
        why = [f"Doanh số {mlab(hs[2])} · {mlab(hs[1])} · {mlab(hs[0])}: {money(b['rev'][2])} · {money(b['rev'][1])} · {money(b['rev'][0])}"
               f" (bình quân có trọng số {money(b['wrev'])}, trung bình 6 tháng {money(b['rev6'])})"
               + (f" — chưa có doanh số 3 tháng trọn, lấy tốc độ bán tháng {mlab(cur)} quy ra cả tháng: {money(hist_rev)}." if by_pace
                  else f" → lấy {money(hist_rev)}.")]
        if season != 1:
            why.append(f"Mùa vụ: tháng {target.month:02d} năm ngoái doanh số toàn công ty bằng {season * 100:.0f}% so với 3 tháng trước đó → nhân {season:.2f}.".replace(".", ",", 1))
        why.append(f"Tăng trưởng mong muốn {growth * 100:.0f}% → theo lịch sử: {money(rev_hist)}.")
        if b["warm"]:
            line = f"{b['warm']} khách còn mua trong 6 tháng, mỗi tháng khoảng {b['wbuy']:.0f} khách mua ({(act or 0) * 100:.0f}%)"
            if bench:
                line += f", mức chung {bench * 100:.0f}%"
                line += " → đang thấp hơn mức chung, nâng KH có mua" if pot > buy_hist else ""
            why.append(line + f" → đề xuất {buy_t} khách có mua.")
        why.append(f"Doanh số / khách mua {money(arpu)}" + ("" if own_arpu else " (mức chung công ty — sale chưa có doanh số đứng tên 3 tháng)")
                   + f" → theo số khách: {buy_t} × {money(arpu)}" + (" × mùa vụ" if season != 1 else "") + f" = {money(rev_cust)}.")
        why.append(f"Khách mới: trung bình gần đây {max(b['wnew'], b['new6']):.1f} khách/tháng × tăng trưởng → {new_t}.")
        gap = {k: (round((cur_t[k] - v) / v, 4) if v and cur_t[k] else None)
               for k, v in (("revenue_target", rev_t), ("new_customers_target", new_t), ("buying_customers_target", buy_t))}
        if cur_t["revenue_target"] and gap["revenue_target"] is not None and gap["revenue_target"] <= -0.2:
            why.append(f"KPI doanh số đang đặt {money(cur_t['revenue_target'])} — thấp hơn đề xuất {-gap['revenue_target'] * 100:.0f}%.")
        rows.append({"sale": s, "enough": True, "warm": b["warm"], "total": b["total"], "activation": round(act, 4) if act else None,
                     "arpu": round(arpu), "hist_rev": round(hist_rev), "rev_hist": round(rev_hist), "rev_cust": round(rev_cust),
                     "revenue_ly": (ly.get(s) or {}).get("revenue", 0) or 0, "hist": b,
                     "suggest": {"revenue_target": rev_t, "new_customers_target": new_t, "buying_customers_target": buy_t},
                     "current": cur_t, "gap": gap, "reasons": why})
    rows.sort(key=lambda r: -((r.get("suggest") or {}).get("revenue_target") or 0))
    return {"ym": ym, "growth": growth, "cap": cap, "season": season, "bench": round(bench, 4) if bench else None,
            "months": [m.strftime("%Y-%m") for m in hs], "rows": rows}


@router.get("/kpi/suggest")
def kpi_suggest_get(ym: str = None, growth: float = 10, cap: float = 50, user=Depends(current_user)):
    """Đề xuất KPI theo số liệu cho tháng ym (growth, cap tính bằng %). Ai xem được trang KPI thì xem được đề xuất của người mình xem
    được; lưu chỉ tiêu vẫn qua POST /kpi (kiểm quyền đặt chỉ tiêu ở đó). Tháng đang khoá đặt chỉ tiêu với người xem (đã chốt / đã
    qua / quá hạn của trưởng nhóm) → edit_sales = [] kèm edit_lock (lý do)."""
    ym = ym if ym and _ym_ok(ym) else work.now().strftime("%Y-%m")
    d = kpi_suggest(ym, max(0.0, min(1.0, growth / 100)), max(0.0, min(2.0, cap / 100)))
    d["rows"] = [r for r in d["rows"] if allowed(user, r["sale"])]
    d["edit_sales"], d["edit_lock"] = _edit_flags(user, ym)
    return d


# ===========================================================================
# Công việc & nhắc việc
# ===========================================================================
def _no_phone(user, rows):
    """Việc gắn khách / lead: người không có trang về khách (vd chỉ có Công việc, hay quyền "xem việc mọi người") chỉ thấy tên / mã như ô chọn
    khách rút gọn, không thấy SĐT."""
    if not sees_customers(user):
        for r in rows:
            r["contact_number"] = r["lead_phone"] = None
    return rows


@router.get("/tasks")
def tasks_list(status: str = "open", sale: str = None, days: int = 7, user=Depends(current_user)):
    cond, p = task_cond(user, "t.assigned_to", sale)
    if status == "open":
        rows = db.rows(f"""SELECT t.*, c.name customer_name, c.contact_number, c.code customer_code, l.name lead_name, l.phone lead_phone
            FROM tasks t LEFT JOIN customers c ON c.id=t.customer_id LEFT JOIN leads l ON l.id=t.lead_id
            WHERE t.status='open' {cond} ORDER BY t.due_date, t.priority DESC, t.id""", p)
    else:
        rows = db.rows(f"""SELECT t.*, c.name customer_name, c.contact_number, c.code customer_code, l.name lead_name, l.phone lead_phone
            FROM tasks t LEFT JOIN customers c ON c.id=t.customer_id LEFT JOIN leads l ON l.id=t.lead_id
            WHERE t.status<>'open' {cond} ORDER BY t.done_at DESC LIMIT 300""", p)
    today = date.today().isoformat()
    _no_phone(user, rows)
    for r in rows:
        r["overdue"] = r["status"] == "open" and r["due_date"] and r["due_date"] < today
        r["today"] = r["due_date"] == today
        r["type_label"] = TASK_TYPES.get(r["type"], r["type"])
    return rows


def _can_pick(user):
    """Được chọn khách KiotViet cho việc: có trang về khách, hoặc trang Công việc (ô chọn khách ở ＋ Thêm việc, chỉ thấy mã / tên / sale)."""
    return sees_customers(user) or "tasks" in (user.get("pages") or [])


def _task_target(user, customer_ids=(), lead_ids=()):
    """Việc gắn khách KiotViet / khách tiềm năng: người tạo phải được chọn khách (_can_pick) và khách trong phạm vi sale của mình (như mở
    hồ sơ); gắn lead cần trang Khách tiềm năng và lead trong phạm vi sale (như danh sách lead). Trước đây gắn được mã số bất kỳ rồi đọc tên /
    SĐT ở danh sách việc."""
    try:
        ids = sorted({int(x) for x in customer_ids if x})
    except (TypeError, ValueError):
        raise HTTPException(400, "Mã khách không hợp lệ")
    if ids:
        if not _can_pick(user):
            raise HTTPException(403, "Tài khoản chưa được cấp quyền gắn khách vào việc")
        got = {r["id"]: r["sale"] for r in db.rows(f"SELECT c.id, {reports.sale_expr()} sale FROM customers c WHERE c.id IN ({','.join('?' * len(ids))})", tuple(ids))}
        if len(got) < len(ids):
            raise HTTPException(404, "Không có khách này")
        if not all(allowed(user, v) for v in got.values()):
            raise HTTPException(403, "Khách ngoài phạm vi của bạn")
    try:
        lids = sorted({int(x) for x in lead_ids if x})
    except (TypeError, ValueError):
        raise HTTPException(400, "Mã khách tiềm năng không hợp lệ")
    if lids:
        if not (is_admin(user) or "leads" in (user.get("pages") or [])):
            raise HTTPException(403, "Tài khoản chưa được cấp quyền gắn khách tiềm năng vào việc")
        got = {r["id"]: r["sale"] for r in db.rows(f"SELECT id, COALESCE(sale,'') sale FROM leads WHERE id IN ({','.join('?' * len(lids))})", tuple(lids))}
        if len(got) < len(lids):
            raise HTTPException(404, "Không có khách tiềm năng này")
        if not all(allowed(user, v) for v in got.values()):
            raise HTTPException(403, "Khách tiềm năng ngoài phạm vi của bạn")


@router.post("/tasks")
async def tasks_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    names = task_names(user)
    with db.cursor() as con:
        if b.get("id"):
            old = con.execute("SELECT assigned_to FROM tasks WHERE id=?", (b["id"],)).fetchone()
            if not old:
                raise HTTPException(404, "Không có việc này")
            if names is not None and (old["assigned_to"] or "") not in names:
                raise HTTPException(403, "Đây không phải việc của bạn")
            if b.get("status") in ("done", "cancelled"):
                con.execute("UPDATE tasks SET status=?, result=?, done_at=? WHERE id=?",
                            (b["status"], b.get("result"), _now(), b["id"]))
            elif b.get("status") == "open":
                con.execute("UPDATE tasks SET status='open', done_at=NULL WHERE id=?", (b["id"],))
            else:
                if names is not None and (b.get("assigned_to") or "") not in names and not _is_mgr(user):
                    raise HTTPException(403, "Không giao việc cho người ngoài phạm vi của bạn")
                con.execute("UPDATE tasks SET title=?, type=?, due_date=?, assigned_to=?, priority=? WHERE id=?",
                            (b.get("title"), b.get("type", "call"), b.get("due_date"), b.get("assigned_to"), int(b.get("priority") or 0), b["id"]))
            return {"ok": True, "id": b["id"]}
        assigned = b.get("assigned_to") or task_key(user)
        _task_target(user, [b.get("customer_id")], [b.get("lead_id")])
        # kế toán / quản lý dữ liệu nhắc việc cho sale (nhắc công nợ ở trang Công nợ, hoặc "Nhắc việc" ở trang Công việc)
        mgr_ok = _is_mgr(user)
        if names is not None and assigned not in names and not mgr_ok:
            raise HTTPException(403, "Không giao việc cho người ngoài phạm vi của bạn")
        title = b.get("title") or TASK_TYPES.get(b.get("type"), "Việc")
        if str(b.get("auto_key") or "").startswith("debt:") and b.get("customer_id") and con.execute(
                "SELECT 1 FROM tasks WHERE status='open' AND customer_id=? AND (auto_key LIKE 'debt:%' OR type='debt')", (b["customer_id"],)).fetchone():
            return {"ok": True, "id": None, "exists": True}       # "+ Nhắc nợ": khách đang có việc nhắc công nợ mở (cả việc tháng trước / CRM tự tạo)
        cur = con.execute("""INSERT OR IGNORE INTO tasks(customer_id,lead_id,title,type,due_date,assigned_to,status,created,created_by,auto_key,priority)
            VALUES(?,?,?,?,?,?,'open',?,?,?,?)""",
                          (b.get("customer_id"), b.get("lead_id"), title, b.get("type", "call"),
                           b.get("due_date") or date.today().isoformat(), assigned, _now(), user["display_name"], b.get("auto_key"), int(b.get("priority") or 0)))
        if cur.rowcount and assigned not in (task_key(user), user.get("display_name")):     # giao cho người khác → báo người nhận
            from . import notify
            request.state.live = {"text": f"{user['display_name']} giao việc cho bạn: {title}", "notify": notify.users_of(assigned)}
        return {"ok": True, "id": cur.lastrowid}


@router.post("/tasks/bulk")
async def tasks_bulk(request: Request, user=Depends(current_user)):
    """Tạo nhiều việc từ gợi ý (bỏ qua việc đã tồn tại nhờ auto_key)."""
    b = await request.json()
    n = 0
    names = task_names(user)
    _task_target(user, [t.get("customer_id") for t in b.get("items", [])])
    with db.cursor() as con:
        for t in b.get("items", []):
            who = t.get("assigned_to") or task_key(user)
            if names is not None and who not in names:
                who = task_key(user)
            cur = con.execute("""INSERT OR IGNORE INTO tasks(customer_id,title,type,due_date,assigned_to,status,created,created_by,auto_key,priority)
                VALUES(?,?,?,?,?,'open',?,?,?,?)""",
                              (t.get("customer_id"), t.get("title"), t.get("type", "call"), t.get("due_date"), who,
                               _now(), user["display_name"], t.get("auto_key"), int(t.get("priority") or 0)))
            n += cur.rowcount
    return {"ok": True, "created": n}


@router.get("/tasks/people")
def tasks_people(user=Depends(current_user)):
    """Những người có thể xem / giao việc: {me, people:[{value,label}]}. Giá trị là tên ghi ở cột assigned_to."""
    names = task_names(user)
    label = {}
    for u in db.rows("SELECT display_name, username, sale_name FROM crm_users WHERE active IS NOT 0"):
        label[u["sale_name"] or u["display_name"] or u["username"]] = u["display_name"] or u["username"]
    if names is None or _is_mgr(user):                       # quản lý / kế toán nhắc việc được cho mọi người
        for r in db.rows("SELECT DISTINCT assigned_to a FROM tasks WHERE assigned_to<>''"):
            label.setdefault(r["a"], r["a"])
        for s in reports.sales_list():
            label.setdefault(s, s)
        label.pop("(Chưa gán)", None)
        vals = sorted(label, key=lambda v: label[v].lower())
    else:
        vals = [v for v in names if v == task_key(user) or v != user["display_name"]]
    me = task_key(user)
    vals = [me] + [v for v in vals if v != me]
    return {"me": me, "all": names is None, "default": "" if names is None or user.get("scope") == "team" else me,
            "people": [{"value": v, "label": label.get(v) or v} for v in vals],
            "view": None if names is None else [v for v in names if v]}     # xem được việc của ai (khác với giao được cho ai)


# ---------------------------------------------------------------------------
# Việc cần làm hôm nay: gom việc của chính người đang đăng nhập từ các nơi — việc được giao / nhắc (kế toán, trưởng nhóm,
# hồ sơ khách, trợ lý ảo), to-do list chưa báo, sinh nhật khách, Hỗ trợ khách (lịch hôm nay + lần sắp hết hạn chưa đạt),
# đề xuất chờ mình duyệt / bị trả lại, Data khách mới (lead_data.inbox_box); quản lý thấy thêm việc mình đã nhắc người khác mà chưa xong.
# ---------------------------------------------------------------------------
BD_AHEAD = 2                 # sinh nhật hôm nay, ngày mai, ngày kia
POS_SOON = 7                 # lần hỗ trợ còn ≤ 7 ngày là hết hạn mà chưa đạt doanh số


def _fold(s):
    return " ".join(str(s or "").casefold().split())


def inbox(user):
    from . import lead_data, pos, request as rq, todo
    today = date.today()
    t = today.isoformat()
    me = task_key(user)
    mine = {me, user.get("display_name") or ""} - {""}
    rows = db.rows(f"""SELECT t.*, c.name customer_name, c.contact_number, c.code customer_code, l.name lead_name, l.phone lead_phone
        FROM tasks t LEFT JOIN customers c ON c.id=t.customer_id LEFT JOIN leads l ON l.id=t.lead_id
        WHERE t.status='open' AND t.assigned_to IN ({','.join('?' * len(mine))}) ORDER BY t.due_date, t.priority DESC, t.id""", tuple(mine))
    _no_phone(user, rows)
    for r in rows:
        r["overdue"] = bool(r["due_date"] and r["due_date"] < t)
        r["today"] = r["due_date"] == t
        r["type_label"] = TASK_TYPES.get(r["type"], r["type"])
    sent = []
    if _is_mgr(user) or user.get("scope") == "team":          # việc mình đã nhắc / giao cho người khác, chưa xong
        sent = db.rows("""SELECT t.id, t.title, t.type, t.due_date, t.assigned_to, c.name customer_name FROM tasks t
                          LEFT JOIN customers c ON c.id=t.customer_id WHERE t.status='open' AND t.created_by=? AND t.assigned_to NOT IN (?, ?)
                          ORDER BY t.due_date, t.id LIMIT 100""", (user.get("display_name") or "", me, user.get("display_name") or ""))
        for r in sent:
            r["overdue"] = bool(r["due_date"] and r["due_date"] < t)
    sale = (user.get("sale_name") or "").strip()
    todo_box, bds, pos_today, pos_soon = None, [], [], []
    if sale:
        if today.weekday() != 6 and sale in {s["sale"] for s in todo._sales(None)} and sale not in todo.auto_sales():
            from . import zalo
            auto = zalo.todo_auto_keys(sale, t)                     # việc ⚡ tự lấy số từ nick Zalo công ty: không nhắc báo
            items = [i for i in todo.items() if i["k"] not in auto]
            done = {r["item"] for r in db.rows("SELECT item FROM todo_checks WHERE d=? AND sale=? AND status IN ('sent','pass','fail')", (t, sale))}
            left = [i for i in items if i["k"] not in done]
            todo_box = {"total": len(items), "left": len(left), "names": [i["name"] for i in left[:8]]}
        wished = {r["auto_key"] for r in db.rows("SELECT auto_key FROM tasks WHERE auto_key LIKE 'bd:%'")}   # đã chúc, hoặc đã thành việc từ gợi ý
        for b in reports.birthdays(BD_AHEAD, sale):
            key = f"bd:{b['id']}:{b['next_birthday']}"
            if not {key, f"bd:{b['id']}:{today.year}", f"bd:{b['id']}:{b['next_birthday'][:4]}"} & wished:
                bds.append({"id": b["id"], "code": b["code"], "name": b["name"], "phone": b["contact_number"] if sees_customers(user) else None, "days": b["days_until"],
                            "age": b["age"], "key": key, "last": b["last_purchase"]})
        names = {_fold(sale), _fold(user.get("display_name"))} - {""}
        soon = (today + timedelta(days=POS_SOON)).isoformat()
        cand = [r for r in db.rows("""SELECT * FROM pos_support WHERE COALESCE(stopped,0)=0 AND (day=? OR (COALESCE(end_day,'')<>'' AND end_day BETWEEN ? AND ?))""",
                                   (t, t, soon)) if _fold(r["owner"]) in names]
        for r in pos.compute(cand) if cand else []:
            row = {"id": r["id"], "kind": r["kind"], "kind_vn": r["kind_vn"], "customers": [c.get("name") or c.get("code") for c in r["customers"]],
                   "title": r.get("title") or "", "end_day": r.get("end_day") or "", "target": r["target"], "revenue": r["revenue"],
                   "missing": r["missing"], "pct": r["pct"]}
            if r["day"] == t:
                pos_today.append(row)
            elif r["status"] == "run" and r["target"]:
                row["days_left"] = (date.fromisoformat(r["end_day"]) - today).days
                pos_soon.append(row)
    wait = rq.count(user)["todo"]
    back = db.rows("""SELECT r.id, r.code, r.title, r.updated, r.grp, p.id pos_id FROM rq_requests r LEFT JOIN pos_support p ON p.rq_id=r.id
                      WHERE r.created_by=? AND r.status='returned' ORDER BY r.updated DESC LIMIT 50""", (user["username"],))
    # Data khách mới: chưa chia (người có quyền chia data) · chờ giao sale (trưởng nhóm) · chưa liên hệ (sale)
    nd = lead_data.inbox_box(user) if "newdata" in (user.get("pages") or []) else {}
    due = sum(1 for r in rows if r["overdue"] or r["today"])
    count = (due + (1 if todo_box and todo_box["left"] else 0) + sum(1 for b in bds if b["days"] == 0) + len(pos_today) + len(pos_soon) + wait + len(back)
             + lead_data.inbox_count(nd))
    return {"today": t, "me": me, "count": count, "tasks": rows, "sent": sent, "todo": todo_box, "birthdays": bds,
            "pos_today": pos_today, "pos_soon": pos_soon, "rq_wait": wait, "rq_back": back, "newdata": nd,
            "can_assign": _is_mgr(user) or user.get("scope") == "team" or task_names(user) is None}


@router.get("/tasks/today")
def tasks_today(user=Depends(current_user)):
    return inbox(user)


@router.post("/tasks/auto_done")
async def tasks_auto_done(request: Request, user=Depends(current_user)):
    """Đánh dấu xong một việc tự sinh (VD đã chúc sinh nhật khách): ghi một dòng việc đã xong theo khoá để khỏi hiện lại."""
    b = await request.json()
    key = str(b.get("key") or "")
    if not re.fullmatch(r"bd:\d+:\d{4}-\d{2}-\d{2}", key):
        raise HTTPException(400, "Khoá việc không hợp lệ")
    cid = int(key.split(":")[1])
    if not _can_pick(user):                 # như tạo việc gắn khách: trước Marketing / HCNS (phạm vi tất cả) gắn được mọi khách rồi đọc SĐT
        raise HTTPException(403, "Tài khoản chưa được cấp quyền gắn khách vào việc")
    c = db.one(f"SELECT {reports.sale_expr()} sale FROM customers c WHERE c.id=?", (cid,))
    if not c or not allowed(user, c["sale"]):
        raise HTTPException(403, "Không phải khách của bạn")
    with db.cursor() as con:
        con.execute("""INSERT OR IGNORE INTO tasks(customer_id,title,type,due_date,assigned_to,status,created,created_by,auto_key,done_at,result)
                       VALUES(?,?,'birthday',?,?,'done',?,?,?,?,?)""",
                    (cid, str(b.get("title") or "Chúc sinh nhật khách")[:200], key.split(":")[2], task_key(user), _now(),
                     user["display_name"], key, _now(), str(b.get("result") or "")[:500]))
    return {"ok": True}


@router.get("/tasks/suggest")
def tasks_suggest(sale: str = None, user=Depends(current_user)):
    """Gợi ý việc tự động: sinh nhật, ngừng mua, đến kỳ mua lại — chỉ cho những người mà tài khoản này được xem việc."""
    if not sees_customers(user):            # gợi ý có SĐT, sale, doanh số, công nợ: chỉ người có trang về khách (vd quyền "xem việc mọi người" thôi thì không)
        return []
    names = task_names(user)
    if names is None:                       # quyền "xem việc mọi người": gợi ý vẫn chỉ khách trong phạm vi xem (phạm vi Tất cả: mọi khách)
        names = team_names(user)
    s = (sale or None) if names is None else (names[0] if len(names) == 1 else names)
    sf, sp = reports._sale_filter(s)
    today = date.today()
    out = []
    existing = {r["auto_key"] for r in db.rows("SELECT auto_key FROM tasks WHERE auto_key IS NOT NULL AND status='open'")}

    # 1. Sinh nhật 7 ngày tới
    for b in reports.birthdays(7, s):
        key = f"bd:{b['id']}:{today.year}"
        out.append({"kind": "birthday", "customer_id": b["id"], "customer_name": b["name"], "phone": b["contact_number"], "sale": b["sale"],
                    "reason": f"Sinh nhật {b['birthday_ddmm']} ({'hôm nay' if b['days_until']==0 else str(b['days_until'])+' ngày nữa'})",
                    "due_date": b["next_birthday"], "type": "birthday", "title": f"Chúc sinh nhật {b['name']}", "auto_key": key,
                    "exists": key in existing, "priority": 1, "revenue": b["lifetime_revenue"]})

    # 2. Chu kỳ mua: khách có >=3 HĐ, quá hạn mua lại (so với chu kỳ TB) từ 0-30 ngày
    rows = db.rows(f"""SELECT c.id, c.name, c.contact_number, {reports.sale_expr()} sale, COUNT(*) n, MIN(i.purchase_date) f, MAX(i.purchase_date) l,
            SUM(i.total) rev FROM invoices i JOIN customers c ON c.id=i.customer_id WHERE i.status=1 {sf}
            GROUP BY c.id HAVING n>=3""", sp)
    for r in rows:
        f, l = datetime.fromisoformat(r["f"]), datetime.fromisoformat(r["l"])
        cycle = (l - f).days / (r["n"] - 1)
        if cycle < 3:
            continue
        expected = l + timedelta(days=cycle)
        overdue = (datetime.now() - expected).days
        if 0 <= overdue <= 30:
            key = f"re:{r['id']}:{l.date().isoformat()}"
            out.append({"kind": "reorder", "customer_id": r["id"], "customer_name": r["name"], "phone": r["contact_number"], "sale": r["sale"],
                        "reason": f"Chu kỳ mua TB {round(cycle)} ngày, lần cuối {l.strftime('%d/%m')}, quá kỳ {overdue} ngày",
                        "due_date": today.isoformat(), "type": "reorder", "title": f"Nhắc mua lại: {r['name']}", "auto_key": key,
                        "exists": key in existing, "priority": 2 if r["rev"] > 50_000_000 else 1, "revenue": r["rev"]})

    # 3. Khách giá trị đang ngừng mua (90-180 ngày) – ưu tiên doanh số tích luỹ cao
    churn_from = (today - timedelta(days=180)).isoformat()
    churn_to = (today - timedelta(days=config.CHURN_DAYS)).isoformat()
    rows = db.rows(f"""SELECT c.id, c.name, c.contact_number, {reports.sale_expr()} sale, MAX(i.purchase_date) l, SUM(i.total) rev, COUNT(*) n
            FROM invoices i JOIN customers c ON c.id=i.customer_id WHERE i.status=1 {sf} GROUP BY c.id
            HAVING l BETWEEN ? AND ? AND n>=2 ORDER BY rev DESC LIMIT 60""", sp + (churn_from, churn_to))
    for r in rows:
        key = f"wb:{r['id']}:{r['l'][:10]}"
        out.append({"kind": "winback", "customer_id": r["id"], "customer_name": r["name"], "phone": r["contact_number"], "sale": r["sale"],
                    "reason": f"Không mua từ {r['l'][8:10]}/{r['l'][5:7]}, DS tích luỹ {round(r['rev']/1e6)} tr, {r['n']} HĐ",
                    "due_date": today.isoformat(), "type": "winback", "title": f"Kéo lại KH: {r['name']}", "auto_key": key,
                    "exists": key in existing, "priority": 1, "revenue": r["rev"]})

    # 4. Công nợ quá hạn: mỗi khách nhắc một lần mỗi tháng. Đã có = đang có việc nhắc nợ mở (tháng nào cũng vậy, kể cả việc CRM tự tạo)
    #    hoặc tháng này đã có việc (xong / huỷ) — như debt_remind.run, để bấm "+ Thêm việc" không sinh việc thứ hai
    from . import debt_remind
    taken = debt_remind.taken(today.strftime("%Y-%m"))
    debts = [c for c in reports.debt_aging(s)["rows"] if c["overdue"] > 0]
    debts.sort(key=lambda c: -c["overdue"])
    for c in debts[:60]:
        key = f"debt:{c['id']}:{today.strftime('%Y-%m')}"
        out.append({"kind": "debt", "customer_id": c["id"], "customer_name": c["name"], "phone": c["contact_number"], "sale": c["sale"],
                    "reason": f"Nợ quá hạn {round(c['overdue']/1e6, 1)} tr / tổng nợ {round(c['debt']/1e6, 1)} tr"
                              + (f", khoản cũ nhất {c['oldest_days']} ngày" if c["oldest_days"] is not None else ""),
                    "due_date": today.isoformat(), "type": "debt", "title": f"Nhắc công nợ: {c['name']}", "auto_key": key,
                    "exists": key in existing or c["id"] in taken, "priority": 2 if c["risk"] else 1, "revenue": c["overdue"]})
    return out


# ===========================================================================
# Khách tiềm năng
# ===========================================================================
@router.get("/leads")
def leads_list(status: str = None, sale: str = None, q: str = "", user=Depends(current_user)):
    cond, p = [], []
    c0, p0 = col_in("sale", scope(user, sale))
    if c0:
        cond.append(c0[5:]); p += list(p0)
    if status:
        cond.append("status=?"); p.append(status)
    if q:
        cond.append("(name LIKE ? OR phone LIKE ?)"); p += [f"%{q}%", f"%{q}%"]
    where = (" WHERE " + " AND ".join(cond)) if cond else ""
    rows = db.rows(f"SELECT * FROM leads{where} ORDER BY updated DESC LIMIT 1000", tuple(p))
    for r in rows:
        r["status_label"] = LEAD_LABEL.get(r["status"], r["status"])
    return rows


@router.get("/leads/stats")
def leads_stats(from_d: str = None, to_d: str = None, sale: str = None, user=Depends(current_user)):
    f = from_d or (date.today() - timedelta(days=90)).isoformat()
    t = (to_d or date.today().isoformat()) + "T23:59"
    cond, p0 = col_in("sale", scope(user, sale))
    p = (f, t) + p0
    by = lambda col: db.rows(f"""SELECT COALESCE({col},'(trống)') k, COUNT(*) n, SUM(status='won') won, SUM(status='lost') lost,
        COALESCE(SUM(CASE WHEN status='won' THEN value END),0) won_value FROM leads WHERE created BETWEEN ? AND ? {cond} GROUP BY 1 ORDER BY n DESC""", p)
    funnel = db.one(f"""SELECT COUNT(*) total, SUM(status='new') new, SUM(status='contacted') contacted, SUM(status='consulting') consulting,
        SUM(status='won') won, SUM(status='lost') lost FROM leads WHERE created BETWEEN ? AND ? {cond}""", p)
    reasons = db.rows(f"SELECT COALESCE(lost_reason,'(không ghi)') k, COUNT(*) n FROM leads WHERE status='lost' AND created BETWEEN ? AND ? {cond} GROUP BY 1 ORDER BY n DESC", p)
    return {"funnel": funnel, "by_sale": by("sale"), "by_source": by("source"), "lost_reasons": reasons}


@router.post("/leads")
async def leads_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    sale = b.get("sale") or _my_sale(user) or ""
    with db.cursor() as con:
        if b.get("delete") and b.get("id"):
            if not _is_mgr(user):
                raise HTTPException(403)
            con.execute("DELETE FROM leads WHERE id=?", (b["id"],))
            return {"ok": True}
        if b.get("id"):
            con.execute("""UPDATE leads SET name=?,phone=?,source=?,sale=?,status=?,value=?,note=?,lost_reason=?,address=?,product_interest=?,
                next_action=?,next_date=?,updated=? WHERE id=?""",
                        (b.get("name"), b.get("phone"), b.get("source"), sale, b.get("status", "new"), float(b.get("value") or 0), b.get("note"),
                         b.get("lost_reason"), b.get("address"), b.get("product_interest"), b.get("next_action"), b.get("next_date"), _now(), b["id"]))
            return {"ok": True, "id": b["id"]}
        if not b.get("name"):
            raise HTTPException(400, "Thiếu tên")
        cur = con.execute("""INSERT INTO leads(name,phone,source,sale,status,value,note,address,product_interest,next_action,next_date,created,updated,created_by)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (b.get("name"), b.get("phone"), b.get("source"), sale, b.get("status", "new"), float(b.get("value") or 0), b.get("note"),
                           b.get("address"), b.get("product_interest"), b.get("next_action"), b.get("next_date"), _now(), _now(), user["display_name"]))
        return {"ok": True, "id": cur.lastrowid}


@router.post("/leads/status")
async def leads_status(request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        val = float(b["value"]) if b.get("value") else None      # giá trị thực khi chốt
        con.execute("UPDATE leads SET status=?, lost_reason=COALESCE(?,lost_reason), value=COALESCE(?,value), updated=? WHERE id=?",
                    (b["status"], b.get("lost_reason"), val, _now(), b["id"]))
    return {"ok": True}


@router.post("/leads/import")
async def leads_import(request: Request, user=Depends(current_user)):
    """Nhập từ bảng dán (tab/csv): tên, sđt, nguồn, sale, ghi chú."""
    b = await request.json()
    n = 0
    with db.cursor() as con:
        for line in (b.get("text") or "").splitlines():
            parts = [x.strip() for x in (line.split("\t") if "\t" in line else line.split(","))]
            if not parts or not parts[0]:
                continue
            parts += [""] * (5 - len(parts))
            con.execute("INSERT INTO leads(name,phone,source,sale,note,status,created,updated,created_by) VALUES(?,?,?,?,?,'new',?,?,?)",
                        (parts[0], parts[1], parts[2], parts[3] or _my_sale(user) or "", parts[4], _now(), _now(), user["display_name"]))
            n += 1
    return {"ok": True, "created": n}


@router.get("/leads/{lid}")
def lead_detail(lid: int, user=Depends(current_user)):
    l = db.one("SELECT * FROM leads WHERE id=?", (lid,))
    if not l:
        raise HTTPException(404)
    if not allowed(user, l.get("sale") or ""):      # như danh sách lead (lọc theo sale của lead): trước mở được lead của sale khác theo mã số
        raise HTTPException(403)
    match = None
    if l.get("phone"):
        digits = "".join(ch for ch in l["phone"] if ch.isdigit())[-9:]
        if len(digits) >= 8:
            match = db.one("SELECT id, code, name FROM customers WHERE replace(replace(contact_number,' ',''),'.','') LIKE ? LIMIT 1", (f"%{digits}%",))
    return {"lead": l, "notes": db.rows("SELECT * FROM notes WHERE lead_id=? ORDER BY created DESC", (lid,)),
            "tasks": db.rows("SELECT * FROM tasks WHERE lead_id=? ORDER BY due_date", (lid,)), "kiot_match": match}


@router.post("/leads/{lid}/notes")
async def lead_note(lid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        con.execute("INSERT INTO notes(lead_id,created,author,content) VALUES(?,?,?,?)", (lid, _now(), user["display_name"], b.get("content", "")))
    return {"ok": True}


@router.post("/leads/{lid}/convert")
async def lead_convert(lid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        con.execute("UPDATE leads SET status='won', converted_customer_id=?, updated=? WHERE id=?", (b.get("customer_id"), _now(), lid))
    return {"ok": True}


# ===========================================================================
# Bảng doanh số theo mẫu Excel: team · khách sếp · nhóm hàng
# ===========================================================================
@router.get("/board")
def board(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), basis: str = None, weekly: int = 0, user=Depends(current_user)):
    from datetime import date as _d
    today = _d.today()
    f = from_d or today.replace(day=1).isoformat()
    t = to_d or today.isoformat()
    basis = basis or db.get_meta("report_basis") or "customer"
    b = reports.sales_board(f, t, basis, weekly=bool(weekly))
    b["cancelled_list"] = reports.cancelled_invoices(f, t)
    b["boss_daily"] = reports.boss_daily(f, t)
    if team_names(user) is not None:        # phạm vi team / của mình: chỉ giữ dòng được xem
        b["rows"] = [r for r in b["rows"] if allowed(user, r["sale"])]
        b["teams"] = [g for g in b["teams"] if any(r["team"] == g["team"] for r in b["rows"])]
        b["cancelled_list"] = [r for r in b["cancelled_list"] if allowed(user, r["sale"])]
        bd = b["boss_daily"]
        bd["rows"] = [r for r in bd["rows"] if allowed(user, r["sale"])]
        cnt = bd["rows"]
        bd["day_total"] = [sum(r["daily"][i] for r in cnt) for i in range(len(bd["days"]))]
        bd["total"] = sum(r["total"] for r in cnt)
    return b


@router.get("/teams")
def teams_get(user=Depends(current_user)):
    """Danh sách người để xếp team, sắp theo doanh số 12 tháng (người bán nhiều lên đầu)."""
    rev = {}
    for r in db.rows("""SELECT sold_by_name s, SUM(total) v FROM invoices
                        WHERE status=1 AND purchase_date >= date('now','-365 days')
                          AND sold_by_name IS NOT NULL AND sold_by_name<>'' GROUP BY 1"""):
        rev[r["s"]] = r["v"] or 0
    for r in db.rows(f"""SELECT {reports.sale_expr()} s, SUM(i.total) v FROM invoices i
                         JOIN customers c ON c.id=i.customer_id
                         WHERE i.status=1 AND i.purchase_date >= date('now','-365 days') GROUP BY 1"""):
        rev[r["s"]] = max(rev.get(r["s"], 0), r["v"] or 0)
    rev.pop("(Chưa gán)", None)
    for h in reports.hidden_sales():                 # tên sale đã bỏ: không cho xếp team nữa
        for k in [k for k in rev if (k or "").strip() == h]:
            rev.pop(k, None)
    people = [{"name": n, "revenue": v} for n, v in rev.items()]
    people.sort(key=lambda x: -x["revenue"])
    return {"teams": db.rows("SELECT sale, team FROM teams ORDER BY team, sale"),
            "people": people, "basis": db.get_meta("report_basis") or "customer", "seller_rules": reports.seller_rules()}


@router.post("/teams")
async def teams_save(request: Request, user=Depends(current_user)):
    if not _is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    with db.cursor() as con:
        if b.get("replace") is not None:
            con.execute("DELETE FROM teams")
            for it in b["replace"]:
                if it.get("sale"):
                    con.execute("INSERT OR REPLACE INTO teams(sale,team) VALUES(?,?)", (it["sale"], (it.get("team") or "").strip()))
        elif b.get("sale"):
            if (b.get("team") or "").strip():
                con.execute("INSERT OR REPLACE INTO teams(sale,team) VALUES(?,?)", (b["sale"], b["team"].strip()))
            else:
                con.execute("DELETE FROM teams WHERE sale=?", (b["sale"],))
    if b.get("basis") in ("customer", "invoice", "accounting"):
        db.set_meta("report_basis", b["basis"])
    if isinstance(b.get("seller_rules"), list):      # đơn do người bán X lên thì tính cho X (không cho sale phụ trách khách)
        import json as _j
        rules = [{"seller": str(x.get("seller") or "").strip(), "sales": [str(s).strip() for s in (x.get("sales") or []) if str(s).strip()]}
                 for x in b["seller_rules"] if isinstance(x, dict) and str(x.get("seller") or "").strip()]
        db.set_meta("seller_rules", _j.dumps(rules, ensure_ascii=False))
    if "basis" in b or "seller_rules" in b:
        from . import live
        live.emit("settings")                        # xoá bộ nhớ đệm báo cáo để số đổi ngay
    return {"ok": True}


@router.get("/catmap")
def catmap_get(user=Depends(current_user)):
    return {"marks": reports.trade_marks(), "cats": reports.CAT_KEYS, "alloc": reports.kpi_alloc()}


@router.post("/catmap")
async def catmap_save(request: Request, user=Depends(current_user)):
    if not _is_mgr(user):
        raise HTTPException(403)
    import json as _j
    b = await request.json()
    if b.get("map") is not None:
        db.set_meta("cat_map", _j.dumps(b["map"], ensure_ascii=False))
    if b.get("alloc") is not None:
        db.set_meta("kpi_alloc", _j.dumps(b["alloc"], ensure_ascii=False))
    return {"ok": True}


@router.get("/boss")
def boss_list(user=Depends(current_user)):
    if not _is_mgr(user):                   # như POST /boss; danh sách có SĐT + doanh số 12 tháng của mọi khách sếp
        raise HTTPException(403)
    rows = db.rows(f"""SELECT c.id, c.code, c.name, c.contact_number, COALESCE(c.boss_no_kpi,0) boss_no_kpi,
        COALESCE((SELECT SUM(i.total) FROM invoices i WHERE i.customer_id=c.id AND i.status=1
                  AND i.purchase_date >= date('now','-365 days')),0) rev
        FROM customers c WHERE COALESCE(c.is_boss,0)=1 ORDER BY rev DESC""")
    return rows


@router.post("/boss")
async def boss_save(request: Request, user=Depends(current_user)):
    """Đánh dấu / bỏ đánh dấu khách sếp. Nhận id lẻ hoặc danh sách mã KH dán từ Excel."""
    if not _is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    n = 0
    with db.cursor() as con:
        if b.get("id") is not None:
            if "no_kpi" in b:
                con.execute("UPDATE customers SET boss_no_kpi=? WHERE id=?", (1 if b.get("no_kpi") else 0, b["id"]))
            else:
                con.execute("UPDATE customers SET is_boss=? WHERE id=?", (1 if b.get("on") else 0, b["id"]))
            n = 1
        elif b.get("codes"):
            if b.get("reset"):
                con.execute("UPDATE customers SET is_boss=0, boss_no_kpi=0")
            for line in str(b["codes"]).replace(",", "\n").replace("\t", "\n").splitlines():
                v = line.strip()
                if not v:
                    continue
                cur = con.execute("UPDATE customers SET is_boss=1 WHERE code=? OR name=?", (v, v))
                n += cur.rowcount
    return {"ok": True, "updated": n}


# ===========================================================================
# Công nợ & tuổi nợ
# ===========================================================================
@router.get("/debts")
def debts_get(sale: str = None, ym: str = None, user=Depends(current_user)):
    d = reports.debt_aging(scope(user, sale), ym)
    for r in d["rows"]:
        r.pop("open_invoices", None)             # chi tiết từng hoá đơn chỉ tải khi mở một khách
    return d


@router.get("/debts/ratio")
def debts_ratio(sale: str = None, ym: str = None, full: int = 0, user=Depends(current_user)):
    """Tỉ lệ công nợ / doanh số theo sale + team và 6 tháng gần nhất. full=1: bảng Team → sale trang Công nợ — thêm số khách quá hạn,
    số cuối tháng trước từng phần, nhãn nợ xấu đi / giữ mức / tốt lên (reports.debt_ratio); ngưỡng nhãn cả phạm vi 10 tr khi xem
    cả công ty, 5 tr khi trong phạm vi sale / team. Không full: y như trước."""
    s = scope(user, sale)
    if not full:
        return reports.debt_ratio(s, ym)
    T = reports.DEBT_TREND
    return reports.debt_ratio(s, ym, full=True, least_total=T["least_co"] if s is None else T["least_sale"])


@router.get("/debts/ratio/customers")
def debts_ratio_customers(sale: str = None, ym: str = None, all_: int = Query(0, alias="all"), user=Depends(current_user)):
    """Từng khách của một sale (bấm vào sale trong khối tỉ lệ công nợ / doanh số). all=1: mọi khách trong phạm vi người xem
    (trang Công nợ khi xem tháng cũ: số cuối tháng từng khách) — vẫn đi qua scope()."""
    if not sale and not all_:
        raise HTTPException(400, "Chọn sale")
    return reports.debt_ratio_customers(scope(user, sale), ym)


@router.get("/debts/customer/{cid}")
def debts_customer(cid: int, ym: str = None, user=Depends(current_user)):
    d = reports.debt_detail(cid, ym)
    if not d or not allowed(user, d["customer"]["sale"]):
        raise HTTPException(404, "Không tìm thấy khách")
    return d


@router.post("/debts/term")
async def debts_term(request: Request, user=Depends(current_user)):
    """Hạn nợ chung (30/60/90 ngày) hoặc hạn riêng của một khách (customer_id + days; days trống = dùng lại hạn chung)."""
    if not is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    try:
        v = int(b.get("days"))
    except (TypeError, ValueError):
        v = None
    cid = b.get("customer_id")
    if cid:
        if v is not None and not 0 <= v <= 365:
            raise HTTPException(400, "Hạn nợ riêng từ 0 đến 365 ngày")
        from . import debt_score
        with db.cursor() as con:
            old = con.execute("SELECT * FROM debt_terms WHERE customer_id=?", (cid,)).fetchone()
            lim = _money(b.get("limit")) if "limit" in b else (old["limit_amount"] if old else None)
            if v is None and not lim and not (old and old["pen_days"] is not None):
                con.execute("DELETE FROM debt_terms WHERE customer_id=?", (cid,))
            else:                                   # giữ số ngày chấm phạt (pen_days — tab Chấm công nợ) nếu khách đã có
                con.execute("""INSERT INTO debt_terms(customer_id,days,note,limit_amount,updated,updated_by) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(customer_id) DO UPDATE SET days=excluded.days, note=excluded.note, limit_amount=excluded.limit_amount,
                    updated=excluded.updated, updated_by=excluded.updated_by""",
                            (cid, v, (b.get("note") or "").strip(), lim or None, _now(), user["display_name"]))
            debt_score.log_terms(con, [(cid, "days", old["days"] if old else None, v),
                                       (cid, "limit_amount", old["limit_amount"] if old else None, lim or None)], "tay", user)
        # hạn mức dùng chung với Chấm công nợ: đổi hạn mức → tính lại dòng của khách này ở các đợt NHÁP (số ngày ở đây không dùng để chấm)
        if ((old["limit_amount"] if old else None) or None) != (lim or None):
            await run_in_threadpool(debt_score.recompute_drafts, user, "Đổi hạn mức ở tab Công nợ", int(cid))
        return {"ok": True}
    if v not in (30, 60, 90):
        raise HTTPException(400, "Hạn nợ chung chỉ nhận 30, 60 hoặc 90 ngày")
    db.set_meta("debt_term_days", str(v))
    return {"ok": True, "term": v}


def _money(v):
    """'3.000.000' / '3000000' / 3e6 → số (đồng); có đơn vị: '50TR' = 50.000.000, '1T2' = 1,2 tỷ, '900TR', '500K' (debt_score.parse_money —
    trước đây chỉ giữ chữ số nên '50TR' thành 50đ, 3e6 thành 30 triệu); trống → None. Chữ không đọc được: giữ cách cũ (lấy các chữ số)."""
    from . import debt_score
    try:
        return debt_score.parse_money(v)
    except ValueError:
        s = "".join(ch for ch in str(v if v is not None else "") if ch.isdigit())
        return float(s) if s else None


@router.post("/debts/terms/import")
async def debts_terms_import(request: Request, user=Depends(current_user)):
    """Dán nhiều dòng từ sheet công nợ: Mã KH · số ngày được nợ · hạn mức tiền (cách nhau Tab, | hoặc ;). Thiếu cột nào thì giữ nguyên."""
    if not is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    import re
    from . import debt_score
    done, missing, lim_changed = 0, [], False
    text = str(b.get("text") or "")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    folded = debt_score._fold(text[:2000])
    if ("ngay no sep duyet" in folded or "gioi han tien duoc no" in folded
            or sum(1 for ln in lines if len([p for p in re.split(r"\t|\||;", ln) if p.strip()]) >= 5) * 2 > len(lines) > 0):
        # file "Đăng ký thời hạn thu công nợ" (5 cột, hạn mức nghìn đồng) dán nhầm vào nút cũ: không nhập — số ngày ở đây là hạn nợ tab
        # Công nợ, hạn mức tính bằng đồng (lệch 1000 lần), cột tên / người phụ trách sẽ rơi vào ô số
        raise HTTPException(400, "Đây là file Đăng ký thời hạn thu công nợ — nhập ở tab Chấm công nợ, nút “Nhập hạn chấm phạt (file đăng ký)”")
    codes = {r["code"].upper(): r["id"] for r in db.rows("SELECT id, code FROM customers WHERE code IS NOT NULL")}

    def days_of(x):                                  # 30 / "30 ngày" / mã N3 · N7 · N15 · NT (= 30); không đọc được: cách cũ (lấy chữ số)
        try:
            return debt_score.parse_days(x)
        except ValueError:
            v = _money(x)
            return int(v) if v is not None and v <= 365 else None
    with db.cursor() as con:
        changes = []
        for line in text.splitlines():
            parts = [p.strip() for p in re.split(r"\t|\||;", line)]       # giữ vị trí cột: cột trống = giữ nguyên giá trị cũ
            if not parts or not parts[0]:
                continue
            cid = codes.get(parts[0].upper())
            if not cid:
                if re.match(r"^[A-Za-z]{2,4}\d+$", parts[0]):
                    missing.append(parts[0])
                continue
            days = days_of(parts[1]) if len(parts) > 1 and parts[1] else None
            lim = _money(parts[2]) if len(parts) > 2 and parts[2] else None
            old = con.execute("SELECT * FROM debt_terms WHERE customer_id=?", (cid,)).fetchone()
            days = days if days is not None else (old["days"] if old else None)
            lim = lim if lim is not None else (old["limit_amount"] if old else None)
            con.execute("""INSERT INTO debt_terms(customer_id,days,note,limit_amount,updated,updated_by) VALUES(?,?,?,?,?,?)
                ON CONFLICT(customer_id) DO UPDATE SET days=excluded.days, limit_amount=excluded.limit_amount, updated=excluded.updated,
                updated_by=excluded.updated_by""", (cid, days, old["note"] if old else "", lim, _now(), user["display_name"]))
            changes += [(cid, "days", old["days"] if old else None, days), (cid, "limit_amount", old["limit_amount"] if old else None, lim)]
            lim_changed = lim_changed or ((old["limit_amount"] if old else None) or None) != (lim or None)
            done += 1
        debt_score.log_terms(con, changes, "sheet", user)
    if lim_changed:                                  # hạn mức dùng chung với Chấm công nợ: các đợt NHÁP tính lại theo hạn mức mới
        await run_in_threadpool(debt_score.recompute_drafts, user, f"Nhập hạn nợ ở tab Công nợ ({done} khách)")
    return {"ok": True, "updated": done, "missing": missing[:50]}


@router.get("/debts/sheet")
def debts_sheet_status(user=Depends(current_user)):
    from . import debt_sheet
    return debt_sheet.status()


@router.post("/debts/sheet")
async def debts_sheet(request: Request, user=Depends(current_user)):
    """Xuất công nợ của tháng đang xem ra file Google Sheet riêng (ghi đè tab của tháng đó)."""
    from . import debt_sheet, gsheet
    if not can(user, "export"):
        raise HTTPException(403, "Tài khoản chưa được cấp quyền xuất dữ liệu")
    b = await request.json()
    if b.get("action") == "config":
        if not is_mgr(user):
            raise HTTPException(403)
        db.set_meta("debt_sheet_id", (b.get("sheet") or "").strip())
        return debt_sheet.status()
    try:
        return debt_sheet.run(b.get("ym"), scope(user, b.get("sale")))
    except gsheet.ConfigError as e:
        raise HTTPException(400, str(e))


# ===========================================================================
# Cảnh báo đầu ngày ở trang Tổng quan
# ===========================================================================
@router.get("/alerts")
def alerts(user=Depends(current_user)):
    s = scope(user)
    today = date.today()
    out = []

    if today.day >= reports.BIRTHDAY_PLAN_DAY and "birthdays" in (user.get("pages") or []):
        b = reports.birthday_month(None, s)
        if b["planning"] and b["totals"]["customers"] and not b["totals"]["gifts"]:
            out.append({"key": "bdgift", "level": "warn", "n": b["totals"]["customers"], "href": "#birthdays",
                        "title": f"Chọn khách tặng quà sinh nhật tháng {b['ym'][5:]}/{b['ym'][:4]}",
                        "note": "khách có sinh nhật tháng sau · chưa tick khách nào được tặng quà"})

    d = reports.debt_aging(s)
    if d["overdue_customers"]:
        out.append({"key": "debt", "level": "bad", "n": d["overdue_customers"], "amount": d["overdue"], "href": "#debts",
                    "title": "Khách nợ quá hạn", "note": f"quá {d['term']} ngày"
                    + (f" · {d['risk_customers']} khách đã ngừng mua trên 60 ngày" if d["risk_customers"] else "")})

    if "products" in (user.get("pages") or []):
        w = reports.stock_watch()
        near = [b for b in w["batches"] if b["band"] in ("expired", "m3", "m6")]
        if near:
            exp = sum(1 for b in near if b["band"] == "expired")
            out.append({"key": "expiry", "level": "bad" if exp else "warn", "n": len(near), "amount": sum(b["value"] for b in near),
                        "href": "#products", "title": "Lô hàng cận date",
                        "note": "còn hạn dưới 6 tháng" + (f" · {exp} lô đã hết hạn" if exp else "") + " · số tiền là giá trị tồn"})

    c, p = task_cond(user, "assigned_to")
    n = db.one(f"SELECT COUNT(*) n FROM tasks WHERE status='open' AND due_date<? {c}", (today.isoformat(),) + p)["n"]
    if n:
        out.append({"key": "tasks", "level": "bad", "n": n, "href": "#tasks", "title": "Việc quá hạn", "note": "chưa đánh dấu xong"})

    sug = [x for x in tasks_suggest(sale=None, user=user) if not x["exists"]]
    wb = [x for x in sug if x["kind"] == "winback"]
    if wb:
        out.append({"key": "winback", "level": "warn", "n": len(wb), "amount": sum(x["revenue"] or 0 for x in wb), "href": "#tasks",
                    "title": "Khách giá trị đang ngừng mua", "note": "chưa có việc chăm sóc · số tiền là doanh số tích luỹ"})
    ro = [x for x in sug if x["kind"] == "reorder"]
    if ro:
        out.append({"key": "reorder", "level": "info", "n": len(ro), "href": "#tasks",
                    "title": "Khách đến kỳ mua lại", "note": "quá chu kỳ mua trung bình, chưa có việc nhắc"})

    c, p = col_in("sale", s)
    stale = db.one(f"""SELECT COUNT(*) n, COALESCE(SUM(value),0) v FROM leads
        WHERE status NOT IN ('won','lost') AND updated < ? {c}""", ((today - timedelta(days=7)).isoformat(),) + p)
    if stale["n"]:
        out.append({"key": "leads", "level": "warn", "n": stale["n"], "amount": stale["v"] or None, "href": "#leads",
                    "title": "Khách tiềm năng bị bỏ quên", "note": "hơn 7 ngày chưa cập nhật"})

    f30 = (today - timedelta(days=29)).isoformat()
    pv = reports.product_velocity(f30, today.isoformat())
    oos = [r for r in pv if r["speed"] == "Hết hàng"]
    low = [r for r in pv if r["speed"] == "Nhanh (sắp hết)"]
    if oos:
        out.append({"key": "oos", "level": "bad", "n": len(oos), "amount": sum(r["revenue"] for r in oos), "href": "#products",
                    "title": "Mặt hàng đang bán đã hết tồn", "note": "số tiền là doanh số 30 ngày qua của các mã này"})
    if low:
        out.append({"key": "low", "level": "warn", "n": len(low), "href": "#products",
                    "title": "Mặt hàng sắp hết", "note": "tồn còn dưới 14 ngày bán"})
    from . import events
    out.extend(events.alerts())
    return out
