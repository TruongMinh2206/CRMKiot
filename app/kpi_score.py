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

Từ tháng kpi_close.RULES_FROM (01/2027) — tháng trước đó tính đúng như cũ:
* Việc to-do đã báo mà chưa ai chấm: trong auto_hours giờ (mặc định 48, tính từ lần báo / sửa cuối — cột updated) là "chờ soát",
  không tính vào mẫu số ngày đó; quá hạn thì tự tính theo auto_rule ("kpi": số đã làm ≥ KPI của việc → ĐẠT, thiếu → CHƯA ĐẠT,
  việc không có số KPI → ĐẠT; "all": mọi việc đã báo đều ĐẠT). Không ghi DB: người chấm vẫn chấm đè được. Lúc chốt tháng
  (final) mọi việc đã báo chưa chấm tính luôn theo quy tắc này. Việc chưa báo của ngày đã qua tính 0.
* Không tính to-do: hôm nay, ngày lễ (Bảng công), ngày sale nghỉ cả ngày theo Bảng công, trưởng nhóm sale, sale chưa xếp team.
  Ngày lễ không tính cả Công nợ; ngày nghỉ của sale vẫn tính Công nợ.
* % tháng mỗi phần = trung bình các ngày được tính của phần đó (mỗi phần một mẫu số, trả kèm *_days).
* Từ tháng kpi_close.LEAD_TODO_FROM (01/2027): ba phần to-do của trưởng nhóm sale (đã xếp team) = % To-do leader của tháng
  (app/todo_lead.py: việc ĐẠT / việc đã chấm; lúc chốt tháng việc chờ duyệt tính luôn), dòng có thêm lead_todo; theo ngày vẫn "na".
* Tháng đã chốt (kpi_close): trang đọc bản chụp, không tính lại.
* Từ tháng zl_cfg.kpi_from (≥ 01/2027): sale có nick Zalo công ty đã ghép (zalo.py) thì "Trả lời KH" = % lượt khách nhắn được trả lời
  trong 30 phút làm việc — ngày = đúng hạn / (đúng hạn + chậm) của ngày đó, tháng = tổng lượt đúng hạn / tổng lượt cả tháng (bỏ lượt được
  miễn, chưa tới hạn, thiếu dữ liệu vì nick mất kết nối; không tính hôm nay, ngày lễ, ngày nghỉ, trưởng nhóm). Sale chưa có nick: như trên.
"""
import json
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, kpi_close, reports, todo, work
from .main_auth import current_user, team_names

router = APIRouter(prefix="/api/kpiscore")
PARTS = [("debt", "Công nợ"), ("reply", "Trả lời KH"), ("teamwork", "Làm việc nhóm"), ("list", "List công việc")]
TODO_PARTS = ("reply", "teamwork", "list")              # ba phần lấy từ to-do list (trưởng nhóm / sale chưa xếp team: không chấm)
DEFAULT_CFG = {"weights": {"debt": 30, "reply": 20, "teamwork": 20, "list": 30}, "rule": "and", "auto_hours": 48, "auto_rule": "kpi"}
AUTO_HOURS = (12, 168)                                  # [MẶC ĐỊNH] đã báo chưa chấm sau bao nhiêu giờ thì tự tính (giới hạn đặt được)
OFF_KINDS = ("P", "KL", "L", "OFF")                     # Bảng công: nghỉ cả ngày → không tính to-do (KP, CT, nửa ngày vẫn tính)


def cfg():
    try:
        v = json.loads(db.get_meta("kpi_score_cfg") or "{}")
    except ValueError:
        v = {}
    w = {**DEFAULT_CFG["weights"], **(v.get("weights") or {})}
    try:
        ah = int(round(float(v.get("auto_hours", DEFAULT_CFG["auto_hours"]))))
    except (TypeError, ValueError):
        ah = DEFAULT_CFG["auto_hours"]
    return {"weights": {k: float(w.get(k) or 0) for k, _ in PARTS}, "rule": v.get("rule") if v.get("rule") in ("and", "or") else "and",
            "exclude": [str(x) for x in (v.get("exclude") or []) if str(x).strip()],        # sale chưa lên chính thức: không chấm KPI
            "auto_hours": min(AUTO_HOURS[1], max(AUTO_HOURS[0], ah)),                      # to-do đã báo chưa chấm: sau ngần này giờ thì tự tính
            "auto_rule": v.get("auto_rule") if v.get("auto_rule") in ("kpi", "all") else "kpi"}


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


def holidays(ds):
    """Ngày lễ (Bảng công › Ngày lễ, bảng ts_holidays) trong danh sách ngày ds (chuỗi ISO)."""
    if not ds:
        return set()
    return {r["d"] for r in db.rows(f"SELECT d FROM ts_holidays WHERE d IN ({','.join('?' * len(ds))})", tuple(ds))}


def off_days(sales, ds):
    """{(sale, ngày)} sale nghỉ cả ngày theo Bảng công: loại ngày P / KL / L / OFF, hoặc mã đăng ký lịch làm nghỉ cả ngày
    (N / P / Ô / CĐ / TS / L / NB / NT / OF) khi ngày đó HCNS chưa đặt loại ngày và không chấm công (như bảng công tự đọc).
    Nối tài khoản CRM (crm_users.sale_name) với người trong Bảng công qua ts_people.username — chưa nối thì không biết ngày nghỉ."""
    if not sales or not ds:
        return set()
    from .timesheet import REG_LEAVE, REG_OFF
    reg_off = set(REG_LEAVE) | set(REG_OFF)
    link = {}
    for r in db.rows(f"""SELECT TRIM(u.sale_name) s, p.id pid FROM crm_users u JOIN ts_people p ON p.username=u.username
                         WHERE COALESCE(u.sale_name,'')<>'' AND TRIM(u.sale_name) IN ({','.join('?' * len(sales))})""", tuple(sales)):
        link.setdefault(r["pid"], set()).add(r["s"])
    if not link:
        return set()
    pq, want = ",".join("?" * len(link)), set(ds)
    rng = (*link, min(ds), max(ds))
    days = {(r["person_id"], r["d"]): r for r in db.rows(
        f"SELECT person_id, d, kind, cin, cout FROM ts_days WHERE person_id IN ({pq}) AND d BETWEEN ? AND ?", rng)}
    out = set()
    for (pid, d), r in days.items():
        if d in want and (r["kind"] or "") in OFF_KINDS:
            out |= {(s, d) for s in link[pid]}
    for r in db.rows(f"SELECT person_id, d, code FROM ts_reg WHERE person_id IN ({pq}) AND d BETWEEN ? AND ?", rng):
        t = days.get((r["person_id"], r["d"])) or {}
        if r["d"] in want and r["code"] in reg_off and not (t.get("kind") or t.get("cin") or t.get("cout")):
            out |= {(s, r["d"]) for s in link[r["person_id"]]}
    return out


def _sent_at(r):
    """Lúc báo / sửa cuối của một việc to-do (cột updated); trống hoặc sai → cuối ngày d (23:59 giờ VN)."""
    for s in (r.get("updated") or "", f"{r.get('d') or ''}T23:59"):
        s = str(s).strip().replace(" ", "T")[:16]
        if not s or s.startswith("T"):
            continue
        try:
            return datetime.fromisoformat(s)
        except ValueError:
            continue
    return None


def effective(r, kpi, now_iso, hours=48, rule="kpi", final=False):
    """Kết quả một việc to-do dùng cho KPI từ RULES_FROM → (kết quả, tự tính?, hạn tự tính). Không ghi DB nên người chấm luôn đổi được.
    pass / fail: người chấm. sent (đã báo, chưa chấm): trước hạn (lần báo / sửa cuối + hours giờ) → "wait" (chưa tính);
    quá hạn, hoặc final (lúc chốt tháng) → tự tính: rule "kpi" = số đã làm ≥ KPI của việc thì ĐẠT (việc không có số KPI → ĐẠT),
    thiếu → CHƯA ĐẠT; rule "all" = mọi việc đã báo đều ĐẠT. Chưa báo → ''."""
    st = (r or {}).get("status") or ""
    if st in ("pass", "fail"):
        return st, False, None
    if st != "sent":
        return "", False, None
    at = _sent_at(r)
    due = work._iso(at + timedelta(hours=hours)) if at else None
    if not final and due and due > now_iso:
        return "wait", False, due
    v = r.get("value")
    ok = rule == "all" or kpi is None or (v is not None and v >= kpi)
    return ("pass" if ok else "fail"), True, due


def _kpi_of():
    """KPI (số) của từng việc to-do; việc không có số KPI → None."""
    out = {}
    for it in todo.items():
        try:
            out[it["k"]] = None if it.get("kpi") in (None, "") else float(it["kpi"])
        except (TypeError, ValueError):
            out[it["k"]] = None
    return out


def _todo_eval(sales, ds, final=False):
    """{(sale, ngày): {"pass": {việc}, "fail": {việc}, "wait": {việc}, "auto": {việc tự tính}}} — kết quả to-do cho KPI (effective)."""
    if not sales or not ds:
        return {}
    c, kpi, now_iso = cfg(), _kpi_of(), work._iso(_now())
    out = {}
    for r in db.rows(f"""SELECT d, sale, item, status, value, updated FROM todo_checks WHERE status IN ('pass','fail','sent')
                         AND d IN ({','.join('?' * len(ds))}) AND sale IN ({','.join('?' * len(sales))})""", (*ds, *sales)):
        st, auto, _ = effective(r, kpi.get(r["item"]), now_iso, c["auto_hours"], c["auto_rule"], final)
        if not st:
            continue
        e = out.setdefault((r["sale"], r["d"]), {"pass": set(), "fail": set(), "wait": set(), "auto": set()})
        e[st].add(r["item"])
        if auto:
            e["auto"].add(r["item"])
    return out


def _todo_na(sale, d, leads, in_team):
    """Không chấm to-do của sale ngày d: trưởng nhóm sale (từ todo.LEAD_AUTO_FROM) hoặc sale chưa xếp team (không có dòng để báo)."""
    return (sale in leads and d >= todo.LEAD_AUTO_FROM) or sale not in in_team


def _daily_v2(sales, y, m, final=False):
    """daily() từ RULES_FROM. Mỗi ngày thêm: off = "holiday" | "leave", today, na (không chấm to-do), wait (số việc chờ soát),
    auto (số việc tự tính). Phần không tính của ngày đó = None (không vào mẫu số)."""
    today = _now().date()
    days = workdays(y, m, upto=today, since=started())
    if not days or not sales:
        return {}, days
    ds = [d.isoformat() for d in days]
    q, qs = ",".join("?" * len(ds)), ",".join("?" * len(sales))
    debt = {(r["sale"], r["d"]): r for r in db.rows(f"SELECT d, sale, owing, overdue FROM kpi_debt_daily WHERE d IN ({q}) AND sale IN ({qs})",
                                                    (*ds, *sales))}
    snap_days = {r["d"] for r in db.rows(f"SELECT DISTINCT d FROM kpi_debt_daily WHERE d IN ({q})", tuple(ds))}
    hol, off = holidays(ds), off_days(sales, ds)
    have = {d.isoformat() for d in data_days(days, sent=True)}
    ev = _todo_eval(sales, ds, final)
    G = _groups()
    allk = {it["k"] for it in todo.items()}
    leads, in_team = todo.auto_sales(), {s["sale"] for s in todo._sales(None)}
    manual = {(r["sale"], r["d"], r["part"]): r["pct"] for r in db.rows(
        f"SELECT d, sale, part, pct FROM kpi_day_manual WHERE d IN ({q}) AND sale IN ({qs})", (*ds, *sales))}
    from . import zalo
    zr = zalo.reply_days(sales, ds) if zalo.kpi_applies(f"{y:04d}-{m:02d}") else {}
    zg = zalo.reply_gaps(sales, ds) if zr else {}                           # lượt thiếu dữ liệu, phút mất kết nối (hiện cạnh %)
    zs = {s for s, _ in zr}                                                 # sale có nick Zalo đã ghép trong tháng: Trả lời KH theo Zalo
    t0 = today.isoformat()
    out = {}
    for s in sales:
        for d in ds:
            row = {}
            if d in hol:                                                    # ngày lễ: không tính phần nào
                row.update({k: None for k, _ in PARTS}, off="holiday")
                out.setdefault(s, {})[d] = row
                continue
            dd = debt.get((s, d))
            if dd:
                row["owing"], row["overdue"] = dd["owing"], dd["overdue"]
                row["debt"] = (1 - dd["overdue"] / dd["owing"]) if dd["owing"] else (0 if dd["overdue"] else 1)
            elif d in snap_days:
                row["owing"], row["overdue"], row["debt"] = 0, 0, 1.0      # ngày đã chốt mà sale không có khách nợ
            else:
                row["debt"] = None                                          # chưa có số chốt ngày đó: không tính (không phải 0%)
            na = _todo_na(s, d, leads, in_team)
            e = ev.get((s, d)) or {}
            if na:
                row["na"] = True
            else:
                row["wait"] = len(e.get("wait", set()) & allk)
                if d == t0 and not final:
                    row["today"] = True                                     # hôm nay: chưa tính to-do (Công nợ vẫn tính)
                elif (s, d) in off:
                    row["off"] = "leave"                                    # sale nghỉ cả ngày (Bảng công): không tính to-do
            if na or row.get("today") or row.get("off") or d not in have:
                for k in G:
                    row[k] = None
            else:
                wait = e.get("wait", set())
                for k, items in G.items():
                    den = set(items) - wait                                 # việc còn trong hạn chờ soát: chưa vào mẫu số
                    row[k] = (len(e.get("pass", set()) & den) / len(den)) if den else None
                row["auto"] = len(e.get("auto", set()) & allk)
            if not na:
                for k in G:
                    if (s, d, k) in manual:                                 # số cũ nhập từ sheet KPI
                        row[k] = manual[(s, d, k)]
            if s in zs and not (na or row.get("today") or row.get("off")):
                ok, n = zr.get((s, d), (0, 0))                              # % lượt khách trả lời đúng hạn (zalo.py); ngày không có lượt = None
                nd, offm = zg.get((s, d), (0, 0))
                row.update(reply=(ok / n) if n else None, reply_ok=ok, reply_n=n, reply_src="zalo", reply_nodata=nd, reply_off=offm)
            out.setdefault(s, {})[d] = row
    return out, days


def daily(sales, y, m, final=False):
    """{sale: {ngày: {debt, reply, teamwork, list, owing, overdue}}} cho các ngày làm việc đã qua của tháng."""
    if f"{y:04d}-{m:02d}" >= kpi_close.RULES_FROM:
        return _daily_v2(sales, y, m, final)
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


def data_days(days, sent=False):
    """Ngày làm việc có số liệu (đã chốt công nợ, có to-do đã chấm hoặc số nhập từ sheet) — ngày trống hoàn toàn
    (máy chủ tắt, sheet cũ không điền) không đưa vào mẫu số; ngày có số mà sale không làm vẫn tính 0%.
    sent=True (từ RULES_FROM): ngày có việc đã báo chờ soát cũng là ngày có số liệu."""
    if not days:
        return []
    ds = [d.isoformat() for d in days]
    q = ",".join("?" * len(ds))
    st = "'pass','fail','sent'" if sent else "'pass','fail'"
    have = {r["d"] for r in db.rows(f"""SELECT DISTINCT d FROM kpi_debt_daily WHERE d IN ({q})
                                         UNION SELECT DISTINCT d FROM todo_checks WHERE status IN ({st}) AND d IN ({q})
                                         UNION SELECT DISTINCT d FROM kpi_day_manual WHERE d IN ({q})""", (*ds, *ds, *ds))}
    return [d for d in days if d.isoformat() in have]


def _month_report_v2(sales, ym, final=False):
    """month_report() từ RULES_FROM: mỗi phần một mẫu số = số ngày được tính của phần đó (k_days); hàng có thêm lead, na (phần không
    chấm), wait (việc chờ soát), auto (việc đã tự tính), off_days (ngày nghỉ theo Bảng công). Tổng KPI chấm điểm = trung bình có trọng số
    các phần có số (phần không chấm chia lại trọng số)."""
    y, m = int(ym[:4]), int(ym[5:7])
    today = _now().date()
    all_days = workdays(y, m, since=started())
    hol = holidays([d.isoformat() for d in all_days])
    current = (y, m) == (today.year, today.month)
    D, days = daily([s["sale"] for s in sales], y, m, final=final)
    have = [d for d in data_days(days, sent=True) if d.isoformat() not in hol]
    c = cfg()
    leads, in_team = todo.auto_sales(), {s["sale"] for s in todo._sales(None)}
    lt = {}
    if ym >= kpi_close.LEAD_TODO_FROM:                                     # trưởng nhóm sale: to-do = % To-do leader của tháng
        from . import todo_lead
        lt = todo_lead.month_pcts([s["sale"] for s in sales if s["sale"] in leads and s["sale"] in in_team], ym, final=final)
    rows = []
    for s in sales:
        per = D.get(s["sale"], {})
        lead = s["sale"] in leads
        ld = lt.get(s["sale"]) if lead and s["sale"] in in_team else None
        na = list(TODO_PARTS) if (lead and ld is None) or s["sale"] not in in_team else []
        r = {"sale": s["sale"], "team": s["team"], "lead": lead, "na": na, "na_why": ("lead" if lead else "no_team") if na else None}
        for k, _ in PARTS:
            vals = [v[k] for v in per.values() if v.get(k) is not None]
            r[k] = round(sum(vals) / len(vals) * 100, 1) if vals else None
            r[k + "_days"] = len(vals)
        if ld is not None:
            for k in TODO_PARTS:                                           # cùng một % cho cả ba phần to-do; *_days = số việc đã chấm
                r[k], r[k + "_days"] = ld["pct"], ld["n"]
            r["lead_todo"] = {f: ld[f] for f in ("pass", "fail", "wait", "todo", "n", "pct")}
        zd = [v for v in per.values() if v.get("reply_src") == "zalo"] if ld is None else []
        if zd:                                                              # Trả lời KH theo Zalo: tổng lượt đúng hạn / tổng lượt cả tháng
            ok, n = sum(v["reply_ok"] for v in zd), sum(v["reply_n"] for v in zd)
            r.update(reply=round(ok / n * 100, 1) if n else None, reply_days=sum(1 for v in zd if v["reply_n"]), reply_src="zalo",
                     reply_ok=ok, reply_n=n, reply_nodata=sum(v.get("reply_nodata") or 0 for v in zd),
                     reply_off=sum(v.get("reply_off") or 0 for v in zd))
        r["wait"] = sum(v.get("wait") or 0 for v in per.values())
        r["auto"] = sum(v.get("auto") or 0 for v in per.values())
        r["off_days"] = sum(1 for v in per.values() if v.get("off") == "leave")
        ws = [(c["weights"][k], r[k]) for k, _ in PARTS if r[k] is not None and c["weights"][k] > 0]
        r["total"] = round(sum(w * v for w, v in ws) / sum(w for w, _ in ws), 1) if ws else None
        rows.append(r)
    st = started()
    return {"ym": ym, "rows": rows, "workdays": len([d for d in all_days if d.isoformat() not in hol]),
            "elapsed": len([d for d in days if d.isoformat() not in hol]), "current": current, "base": len(have),
            "no_data": [d.isoformat() for d in days if d not in have and d.isoformat() not in hol],
            "since": st.isoformat() if st and st > date(y, m, 1) else None,
            "rules": "v2", "rules_from": kpi_close.RULES_FROM, "lead_from": kpi_close.LEAD_TODO_FROM, "holidays": sorted(hol), "auto_hours": c["auto_hours"],
            "auto_rule": c["auto_rule"], "today": today.isoformat() if current and not final else None, "final": bool(final)}


def month_report(sales, ym, final=False):
    if kpi_close.rules(ym) == "v2":
        return _month_report_v2(sales, ym, final)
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
            "since": st.isoformat() if st and st > date(y, m, 1) else None, "rules": "v1", "rules_from": kpi_close.RULES_FROM}


def todo_waiting(sales, ym):
    """Việc to-do đã báo mà chưa ai chấm của tháng ym: {sale: {"sent": số việc, "wait": số việc còn trong hạn chờ soát}} — dùng cho
    danh sách kiểm tra trước khi chốt. Từ RULES_FROM chỉ đếm ngày được tính (bỏ ngày lễ, ngày nghỉ, trưởng nhóm, sale chưa xếp team);
    tháng trước đó: mọi ngày thứ Hai – thứ Bảy (trừ ngày trưởng nhóm tự ĐẠT)."""
    if not sales:
        return {}
    y, m = int(ym[:4]), int(ym[5:7])
    days = workdays(y, m, upto=_now().date())
    ds = [d.isoformat() for d in days]
    if not ds:
        return {}
    v2 = kpi_close.rules(ym) == "v2"
    leads, in_team = todo.auto_sales(), {s["sale"] for s in todo._sales(None)}
    hol, off = (holidays(ds), off_days(sales, ds)) if v2 else (set(), set())
    c, kpi, now_iso = cfg(), _kpi_of(), work._iso(_now())
    out = {}
    for r in db.rows(f"""SELECT d, sale, item, status, value, updated FROM todo_checks WHERE status='sent'
                         AND d IN ({','.join('?' * len(ds))}) AND sale IN ({','.join('?' * len(sales))})""", (*ds, *sales)):
        s, d = r["sale"], r["d"]
        if v2 and (d in hol or (s, d) in off or _todo_na(s, d, leads, in_team)):
            continue
        if not v2 and s in leads and d >= todo.LEAD_AUTO_FROM:
            continue
        a = out.setdefault(s, {"sent": 0, "wait": 0})
        a["sent"] += 1
        if v2 and effective(r, kpi.get(r["item"]), now_iso, c["auto_hours"], c["auto_rule"])[0] == "wait":
            a["wait"] += 1
    return out


def _see(user):
    return None if todo.full(user) else team_names(user, team=True)


def _view(ym, see, final=False):
    """Số liệu trang KPI chấm điểm tháng ym cho những sale trong phạm vi see (None = tất cả)."""
    all_sales = todo._sales(see)
    ex = set(cfg()["exclude"])
    sales = [s for s in all_sales if s["sale"] not in ex]
    r = month_report(sales, ym, final=final)
    r["excluded"] = [s["sale"] for s in all_sales if s["sale"] in ex]
    r["all_sales"] = [s["sale"] for s in all_sales]
    r.update(cfg=cfg(), parts=[{"k": k, "name": n} for k, n in PARTS],
             teams=list(dict.fromkeys(s["team"] for s in sales)),
             snap_at=(db.one("SELECT MAX(at) at FROM kpi_debt_daily") or {}).get("at"))
    return r


def close_view(ym):
    """KPI chấm điểm cả tháng ym của mọi sale (chưa lọc theo người xem), tính như lúc chốt (việc đã báo chưa chấm tự tính theo
    quy tắc) — phần "score" của bản chốt tháng (kpi_close)."""
    return _view(ym, None, final=True)


def _closed_score(ym):
    """Phần KPI chấm điểm trong bản chốt của tháng ym (None = tháng chưa chốt)."""
    if not kpi_close.closed(ym):
        return None
    return (kpi_close.snapshot(ym) or {}).get("score")


@router.get("")
def overview(ym: str = None, user=Depends(current_user)):
    ym = (ym or _now().strftime("%Y-%m"))[:7]
    see = _see(user)
    snap = _closed_score(ym)
    if snap:                                        # tháng đã chốt: đọc bản chụp, lọc theo người xem
        vis = None if see is None else set(see)
        r = snap
        r["rows"] = [x for x in r.get("rows") or [] if vis is None or x["sale"] in vis]
        r["excluded"] = [n for n in r.get("excluded") or [] if vis is None or n in vis]
        r["all_sales"] = [n for n in r.get("all_sales") or [] if vis is None or n in vis]
        r["teams"] = list(dict.fromkeys(x["team"] for x in r["rows"]))
        r["cfg_closed"], r["cfg"] = r.get("cfg"), cfg()          # cfg: cài đặt hiện tại (để sửa); cfg_closed: cài đặt lúc chốt
        r["current"] = False
    else:
        r = _view(ym, see)
    r["full"] = todo.full(user)
    r["closed"] = kpi_close.closed(ym)
    return r


@router.get("/sale")
def sale_detail(sale: str, ym: str = None, user=Depends(current_user)):
    ym = (ym or _now().strftime("%Y-%m"))[:7]
    sales = [s for s in todo._sales(_see(user)) if s["sale"] == sale]
    if not sales:
        raise HTTPException(404, "Không thấy sale")
    D, days = daily([sale], int(ym[:4]), int(ym[5:7]))
    c = cfg()
    v2 = kpi_close.rules(ym) == "v2"
    rows = []
    for d in days:
        v = D.get(sale, {}).get(d.isoformat(), {})
        if v2:                                      # KPI ngày = trung bình có trọng số các phần có số của ngày đó
            ws = [(c["weights"][k], v[k]) for k, _ in PARTS if v.get(k) is not None and c["weights"][k] > 0]
            kd = sum(w * x for w, x in ws) / sum(w for w, _ in ws) if ws else None
            rows.append({"d": d.isoformat(), **{k: (None if v.get(k) is None else round(v[k] * 100, 1)) for k, _ in PARTS},
                         "owing": v.get("owing"), "overdue": v.get("overdue"), "kpi": None if kd is None else round(kd * 100, 1),
                         "off": v.get("off"), "today": bool(v.get("today")), "na": bool(v.get("na")),
                         "wait": v.get("wait") or 0, "auto": v.get("auto") or 0,
                         **({"reply_ok": v["reply_ok"], "reply_n": v["reply_n"], "reply_nodata": v.get("reply_nodata") or 0,
                             "reply_off": v.get("reply_off") or 0} if v.get("reply_src") == "zalo" else {})})
            continue
        kd = sum(c["weights"][k] * (v.get(k) or 0) / 100 for k, _ in PARTS)
        rows.append({"d": d.isoformat(), **{k: (None if v.get(k) is None else round(v[k] * 100, 1)) for k, _ in PARTS},
                     "owing": v.get("owing"), "overdue": v.get("overdue"), "kpi": round(kd * 100, 1)})
    last = db.one("SELECT d, detail FROM kpi_debt_daily WHERE sale=? ORDER BY d DESC LIMIT 1", (sale,))
    closed = kpi_close.closed(ym)
    rep = next((x for x in (_closed_score(ym) or {}).get("rows") or [] if x.get("sale") == sale), None) if closed else None
    out = {"sale": sale, "ym": ym, "rows": rows, "cfg": c, "parts": [{"k": k, "name": n} for k, n in PARTS],
           "overdue_list": json.loads(last["detail"] or "[]") if last else [], "overdue_d": last["d"] if last else None,
           "report": rep or month_report(sales, ym)["rows"][0], "closed": closed, "rules": kpi_close.rules(ym)}
    if closed:
        out["note"] = ("Đã chốt KPI tháng — % tháng lấy theo bản chốt" if rep else "Sale này không có trong bản chốt — % tháng là số hiện tại") + \
            "; chi tiết từng ngày là số hiện tại (có thể khác bản chốt nếu dữ liệu đổi sau khi chốt)."
    return out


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
    cur = cfg()
    ex = b.get("exclude") if isinstance(b.get("exclude"), list) else cur["exclude"]
    ah = cur["auto_hours"]                          # không gửi thì giữ cài đặt cũ
    if b.get("auto_hours") not in (None, ""):
        try:
            ah = float(str(b["auto_hours"]).replace(",", "."))
        except ValueError:
            raise HTTPException(400, "Số giờ chờ soát phải là số")
        if not AUTO_HOURS[0] <= ah <= AUTO_HOURS[1]:
            raise HTTPException(400, f"Số giờ chờ soát trước khi tự tính phải từ {AUTO_HOURS[0]} đến {AUTO_HOURS[1]}")
        ah = int(round(ah))
    ar = b.get("auto_rule") if b.get("auto_rule") in ("kpi", "all") else cur["auto_rule"]
    db.set_meta("kpi_score_cfg", json.dumps({"weights": weights, "rule": "or" if b.get("rule") == "or" else "and",
                                             "exclude": [str(x).strip() for x in ex if str(x).strip()][:100],
                                             "auto_hours": ah, "auto_rule": ar}, ensure_ascii=False))
    return {"ok": True, "cfg": cfg()}


@router.post("/import")
async def import_history(request: Request, user=Depends(current_user)):
    """Nhập lịch sử từ sheet KPI SALE cũ (chỉ quản lý): rows = [{d, sale, owing, overdue, reply, teamwork, list}] — % dạng 0–1,
    thiếu cột nào thì bỏ qua cột đó. Ngày đã có số chốt tự động thì số công nợ trong sheet ghi đè (sheet là số kế toán đã chốt).
    Dòng thuộc tháng đã chốt KPI thì bỏ qua (trả số dòng locked)."""
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ nhập lịch sử KPI")
    b = await request.json()
    now = work._iso(_now())
    shut = {r["ym"] for r in db.rows("SELECT ym FROM kpi_close")}
    n_debt = n_part = locked = 0
    with db.cursor() as con:
        for r in (b.get("rows") or [])[:20000]:
            try:
                d = date.fromisoformat(str(r.get("d"))[:10]).isoformat()
            except ValueError:
                continue
            sale = str(r.get("sale") or "").strip()
            if not sale:
                continue
            if d[:7] in shut:
                locked += 1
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
    out = {"ok": True, "debt_days": n_debt, "part_days": n_part}
    if locked:
        out["locked"] = locked                      # dòng thuộc tháng đã chốt: không nhập
    return out


@router.post("/snapshot")
def snapshot_now(user=Depends(current_user)):
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ chốt lại công nợ")
    return {"ok": True, "sales": snapshot(force=True)}
