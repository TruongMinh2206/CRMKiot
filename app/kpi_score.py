"""KPI chấm điểm của sale (thay sheet "KPI SALE"): Công nợ · Trả lời KH · Làm việc nhóm · List công việc, mỗi phần có trọng số.

* % ngày Công nợ = 1 − khách quá hạn / tổng khách đang nợ của sale (không nợ ai = 100%). Số liệu chốt mỗi ngày từ công nợ
  KiotViet (bảng kpi_debt_daily, vòng nền cập nhật tối đa mỗi giờ; ngày đã qua giữ nguyên). Khách quá hạn (quy tắc "and",
  theo kế toán): vừa quá ngày nợ (nợ quá hạn như trang Công nợ — hạn chung 30 ngày) vừa vượt giới hạn tiền được nợ đã đăng ký
  (debt_terms.limit_amount); khách chưa đăng ký giới hạn tiền thì không tính. Quy tắc "or": một trong hai.
* % ngày Trả lời KH / Làm việc nhóm / List công việc = số việc ĐẠT / số việc của nhóm đó trong To-do list sale (todo.py,
  mỗi việc có trường group = reply | team | list).
* % tháng = tổng % các ngày làm việc (thứ Hai – thứ Bảy) / số ngày làm việc có số liệu — như NETWORKDAYS.INTL của sheet,
  nhưng bỏ ngày trống hoàn toàn (trước ngày bắt đầu dùng, máy chủ tắt, sheet cũ không điền).
  Tháng đang chạy chia cho số ngày làm việc đã qua (tạm tính); tháng đã qua chia cho cả tháng.
* Tổng KPI tháng = Σ trọng số × % tháng. Trọng số ở meta kpi_score_cfg.
"""
import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, reports, todo, work
from .main_auth import current_user, team_names

router = APIRouter(prefix="/api/kpiscore")
PARTS = [("debt", "Công nợ"), ("reply", "Trả lời KH"), ("teamwork", "Làm việc nhóm"), ("list", "List công việc")]
DEFAULT_CFG = {"weights": {"debt": 30, "reply": 20, "teamwork": 20, "list": 30}, "rule": "and"}


def cfg():
    try:
        v = json.loads(db.get_meta("kpi_score_cfg") or "{}")
    except ValueError:
        v = {}
    w = {**DEFAULT_CFG["weights"], **(v.get("weights") or {})}
    return {"weights": {k: float(w.get(k) or 0) for k, _ in PARTS}, "rule": v.get("rule") if v.get("rule") in ("and", "or") else "and",
            "exclude": [str(x) for x in (v.get("exclude") or []) if str(x).strip()]}       # sale chưa lên chính thức: không chấm KPI


def _now():
    return work.now()


def started():
    """Ngày bắt đầu dùng KPI chấm điểm (ngày chốt công nợ đầu tiên): các ngày trước đó không tính vào % tháng."""
    r = db.one("SELECT MIN(d) d FROM kpi_debt_daily")
    return date.fromisoformat(r["d"]) if r and r["d"] else None


def workdays(y, m, upto=None, since=None):
    d, out = max(date(y, m, 1), since) if since else date(y, m, 1), []
    while d.month == m and (upto is None or d <= upto):
        if d.weekday() != 6:                   # Chủ nhật nghỉ (như "0000001" trong sheet)
            out.append(d)
        d += timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# Chốt công nợ theo ngày
# ---------------------------------------------------------------------------
def snapshot(day=None, force=False):
    """Ghi số khách đang nợ / quá hạn của từng sale cho ngày hôm nay (cập nhật lại tối đa mỗi giờ trong ngày)."""
    day = day or _now().date()
    d = day.isoformat()
    last = db.one("SELECT MAX(at) at FROM kpi_debt_daily WHERE d=?", (d,))
    if not force and last and last["at"] and last["at"] > work._iso(_now() - timedelta(hours=1)):
        return 0
    rule = cfg()["rule"]
    limits = {r["customer_id"]: r["limit_amount"] for r in db.rows("SELECT customer_id, limit_amount FROM debt_terms WHERE limit_amount > 0")}
    agg = {}
    for c in reports.debt_aging()["rows"]:
        if c["debt"] <= 0.5:
            continue
        lim = limits.get(c["id"])
        late = c["overdue_days"] > 0
        over = lim is not None and c["debt"] > lim
        bad = (late and over) if rule == "and" else (late or over)      # "and": quá hạn (30 ngày) VÀ vượt giới hạn tiền đã đăng ký
        g = agg.setdefault(c["sale"], {"owing": 0, "overdue": 0, "list": []})
        g["owing"] += 1
        if bad:
            g["overdue"] += 1
            g["list"].append({"code": c["code"], "name": c["name"], "debt": round(c["debt"]), "days": c["overdue_days"], "limit": lim})
    now = work._iso(_now())
    with db.cursor() as con:
        con.execute("DELETE FROM kpi_debt_daily WHERE d=?", (d,))
        for s, g in agg.items():
            con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES(?,?,?,?,?,?)",
                        (d, s, g["owing"], g["overdue"], json.dumps(g["list"][:200], ensure_ascii=False), now))
    return len(agg)


def tick():
    """Gọi từ vòng nền: chốt công nợ hôm nay (mỗi giờ một lần, bỏ Chủ nhật)."""
    try:
        if _now().weekday() != 6:
            snapshot()
    except Exception:
        import logging
        logging.getLogger("kpi_score").exception("chốt công nợ KPI")


# ---------------------------------------------------------------------------
# Tính KPI
# ---------------------------------------------------------------------------
def _groups():
    g = {"reply": [], "teamwork": [], "list": []}          # nhóm "team" của to-do list = phần "Làm việc nhóm" (teamwork)
    for it in todo.items():
        g.get({"team": "teamwork"}.get(it.get("group"), it.get("group") or "list"), g["list"]).append(it["k"])
    return g


def daily(sales, y, m):
    """{sale: {ngày: {debt, reply, teamwork, list, owing, overdue}}} cho các ngày làm việc đã qua của tháng."""
    today = _now().date()
    days = workdays(y, m, upto=today, since=started())
    if not days or not sales:
        return {}, days
    ds = [d.isoformat() for d in days]
    q, qs = ",".join("?" * len(ds)), ",".join("?" * len(sales))
    debt = {(r["sale"], r["d"]): r for r in db.rows(f"SELECT d, sale, owing, overdue FROM kpi_debt_daily WHERE d IN ({q}) AND sale IN ({qs})",
                                                    (*ds, *sales))}
    snap_days = {r["d"] for r in db.rows(f"SELECT DISTINCT d FROM kpi_debt_daily WHERE d IN ({q})", tuple(ds))}
    passed = {}
    for r in db.rows(f"SELECT d, sale, item FROM todo_checks WHERE status='pass' AND d IN ({q}) AND sale IN ({qs})", (*ds, *sales)):
        passed.setdefault((r["sale"], r["d"]), set()).add(r["item"])
    G = _groups()
    auto, allk = todo.auto_sales(), {it["k"] for it in todo.items()}      # trưởng nhóm sale: to-do tự ĐẠT
    manual = {(r["sale"], r["d"], r["part"]): r["pct"] for r in db.rows(
        f"SELECT d, sale, part, pct FROM kpi_day_manual WHERE d IN ({q}) AND sale IN ({qs})", (*ds, *sales))}
    out = {}
    for s in sales:
        for d in ds:
            row = {}
            dd = debt.get((s, d))
            if dd:
                row["owing"], row["overdue"] = dd["owing"], dd["overdue"]
                row["debt"] = (1 - dd["overdue"] / dd["owing"]) if dd["owing"] else (0 if dd["overdue"] else 1)
            elif d in snap_days:
                row["owing"], row["overdue"], row["debt"] = 0, 0, 1.0      # ngày đã chốt mà sale không có khách nợ
            else:
                row["debt"] = None                                          # chưa có số chốt ngày đó
            p = allk if s in auto and d >= todo.LEAD_AUTO_FROM else passed.get((s, d), set())
            for k, items in G.items():
                row[k] = (len(p & set(items)) / len(items)) if items else None
                if (s, d, k) in manual:                                     # số cũ nhập từ sheet KPI
                    row[k] = manual[(s, d, k)]
            out.setdefault(s, {})[d] = row
    return out, days


def data_days(days):
    """Ngày làm việc có số liệu (đã chốt công nợ, có to-do đã chấm hoặc số nhập từ sheet) — ngày trống hoàn toàn
    (máy chủ tắt, sheet cũ không điền) không đưa vào mẫu số; ngày có số mà sale không làm vẫn tính 0%."""
    if not days:
        return []
    ds = [d.isoformat() for d in days]
    q = ",".join("?" * len(ds))
    have = {r["d"] for r in db.rows(f"""SELECT DISTINCT d FROM kpi_debt_daily WHERE d IN ({q})
                                         UNION SELECT DISTINCT d FROM todo_checks WHERE status IN ('pass','fail') AND d IN ({q})
                                         UNION SELECT DISTINCT d FROM kpi_day_manual WHERE d IN ({q})""", (*ds, *ds, *ds))}
    return [d for d in days if d.isoformat() in have]


def month_report(sales, ym):
    y, m = int(ym[:4]), int(ym[5:7])
    today = _now().date()
    all_days = workdays(y, m, since=started())
    current = (y, m) == (today.year, today.month)
    D, days = daily([s["sale"] for s in sales], y, m)
    have = data_days(days)
    base = len(have)                                    # chỉ ngày có số liệu (xem data_days)
    c = cfg()
    rows = []
    for s in sales:
        per = D.get(s["sale"], {})
        r = {"sale": s["sale"], "team": s["team"]}
        for k, _ in PARTS:
            vals = [v[k] for v in per.values() if v.get(k) is not None]
            r[k] = round(sum(vals) / base * 100, 1) if base and vals else None
        r["total"] = round(sum(c["weights"][k] * (r[k] or 0) / 100 for k, _ in PARTS), 1) if any(r[k] is not None for k, _ in PARTS) else None
        rows.append(r)
    st = started()
    return {"ym": ym, "rows": rows, "workdays": len(all_days), "elapsed": len(days), "current": current, "base": base,
            "no_data": [d.isoformat() for d in days if d not in have],
            "since": st.isoformat() if st and st > date(y, m, 1) else None}


def _see(user):
    return None if todo.full(user) else team_names(user, team=True)


@router.get("")
def overview(ym: str = None, user=Depends(current_user)):
    ym = (ym or _now().strftime("%Y-%m"))[:7]
    all_sales = todo._sales(_see(user))
    ex = set(cfg()["exclude"])
    sales = [s for s in all_sales if s["sale"] not in ex]
    r = month_report(sales, ym)
    r["excluded"] = [s["sale"] for s in all_sales if s["sale"] in ex]
    r["all_sales"] = [s["sale"] for s in all_sales]
    r.update(cfg=cfg(), parts=[{"k": k, "name": n} for k, n in PARTS], full=todo.full(user),
             teams=list(dict.fromkeys(s["team"] for s in sales)),
             snap_at=(db.one("SELECT MAX(at) at FROM kpi_debt_daily") or {}).get("at"))
    return r


@router.get("/sale")
def sale_detail(sale: str, ym: str = None, user=Depends(current_user)):
    ym = (ym or _now().strftime("%Y-%m"))[:7]
    sales = [s for s in todo._sales(_see(user)) if s["sale"] == sale]
    if not sales:
        raise HTTPException(404, "Không thấy sale")
    D, days = daily([sale], int(ym[:4]), int(ym[5:7]))
    c = cfg()
    rows = []
    for d in days:
        v = D.get(sale, {}).get(d.isoformat(), {})
        kd = sum(c["weights"][k] * (v.get(k) or 0) / 100 for k, _ in PARTS)
        rows.append({"d": d.isoformat(), **{k: (None if v.get(k) is None else round(v[k] * 100, 1)) for k, _ in PARTS},
                     "owing": v.get("owing"), "overdue": v.get("overdue"), "kpi": round(kd * 100, 1)})
    last = db.one("SELECT d, detail FROM kpi_debt_daily WHERE sale=? ORDER BY d DESC LIMIT 1", (sale,))
    return {"sale": sale, "ym": ym, "rows": rows, "cfg": c, "parts": [{"k": k, "name": n} for k, n in PARTS],
            "overdue_list": json.loads(last["detail"] or "[]") if last else [], "overdue_d": last["d"] if last else None,
            "report": month_report(sales, ym)["rows"][0]}


@router.post("/settings")
async def settings(request: Request, user=Depends(current_user)):
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ đổi cách tính KPI")
    b = await request.json()
    w = b.get("weights") or {}
    try:
        weights = {k: max(0.0, float(w.get(k, 0))) for k, _ in PARTS}
    except (TypeError, ValueError):
        raise HTTPException(400, "Trọng số phải là số")
    if abs(sum(weights.values()) - 100) > 0.01:
        raise HTTPException(400, f"Tổng trọng số phải bằng 100% (hiện {sum(weights.values()):g}%)")
    ex = b.get("exclude") if isinstance(b.get("exclude"), list) else cfg()["exclude"]
    db.set_meta("kpi_score_cfg", json.dumps({"weights": weights, "rule": "or" if b.get("rule") == "or" else "and",
                                             "exclude": [str(x).strip() for x in ex if str(x).strip()][:100]}, ensure_ascii=False))
    return {"ok": True, "cfg": cfg()}


@router.post("/import")
async def import_history(request: Request, user=Depends(current_user)):
    """Nhập lịch sử từ sheet KPI SALE cũ (chỉ quản lý): rows = [{d, sale, owing, overdue, reply, teamwork, list}] — % dạng 0–1,
    thiếu cột nào thì bỏ qua cột đó. Ngày đã có số chốt tự động thì số công nợ trong sheet ghi đè (sheet là số kế toán đã chốt)."""
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ nhập lịch sử KPI")
    b = await request.json()
    now = work._iso(_now())
    n_debt = n_part = 0
    with db.cursor() as con:
        for r in (b.get("rows") or [])[:20000]:
            try:
                d = date.fromisoformat(str(r.get("d"))[:10]).isoformat()
            except ValueError:
                continue
            sale = str(r.get("sale") or "").strip()
            if not sale:
                continue
            if r.get("owing") not in (None, "") and r.get("overdue") not in (None, ""):
                con.execute("""INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES(?,?,?,?,'[]',?)
                               ON CONFLICT(d,sale) DO UPDATE SET owing=excluded.owing, overdue=excluded.overdue, at=excluded.at""",
                            (d, sale, int(float(r["owing"])), int(float(r["overdue"])), now))
                n_debt += 1
            for k in ("reply", "teamwork", "list"):
                v = r.get(k)
                if v in (None, ""):
                    continue
                v = max(0.0, min(1.0, float(v)))
                con.execute("""INSERT INTO kpi_day_manual(d,sale,part,pct,source,at) VALUES(?,?,?,?,'sheet',?)
                               ON CONFLICT(d,sale,part) DO UPDATE SET pct=excluded.pct, at=excluded.at""", (d, sale, k, v, now))
                n_part += 1
    return {"ok": True, "debt_days": n_debt, "part_days": n_part}


@router.post("/snapshot")
def snapshot_now(user=Depends(current_user)):
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ chốt lại công nợ")
    return {"ok": True, "sales": snapshot(force=True)}
