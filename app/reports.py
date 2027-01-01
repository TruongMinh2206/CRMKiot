"""Các báo cáo CRM tính từ SQLite. Tất cả hàm nhận (from_date, to_date, sale=None) dạng 'YYYY-MM-DD'."""
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from . import db, config, work              # ngày / giờ VN: work.today(), work.now_s() (máy chủ chạy giờ UTC)

INV_OK = "i.status = 1"  # hoá đơn hoàn thành
# phiếu trả hàng không huỷ (KiotViet: 1 đã trả, 2 đã huỷ) — công nợ KiotViet không trừ phiếu trả đã huỷ, nên mọi chỗ tính lùi nợ (debt_at,
# debt_aging, _debt_by_month, debt_detail, Chấm công nợ) chỉ cộng / trừ phiếu không huỷ
RET_OK = "COALESCE(status,1)<>2 AND COALESCE(status_value,'') NOT LIKE '%hủy%' AND COALESCE(status_value,'') NOT LIKE '%huỷ%'"
REV = "COALESCE(i.net_total, i.total)"  # tiền hàng (không gồm phụ thu) — khớp báo cáo KiotViet

# Hàng trả phải trừ khỏi mọi con số doanh số, nếu không báo cáo sẽ cao hơn KiotViet.
RET_BY_CUST = "SELECT r.customer_id cid, SUM(r.total) v FROM returns r WHERE r.return_date BETWEEN ? AND ? GROUP BY 1"
RET_BY_CUST_ALL = "SELECT r.customer_id cid, SUM(r.total) v FROM returns r GROUP BY 1"


def _period(from_d, to_d):
    f = datetime.fromisoformat(from_d)
    t = datetime.fromisoformat(to_d)
    days = (t - f).days + 1
    pf = f - timedelta(days=days)
    pt = f - timedelta(days=1)
    return f.strftime("%Y-%m-%d"), t.strftime("%Y-%m-%d") + " 23:59:59", pf.strftime("%Y-%m-%d"), pt.strftime("%Y-%m-%d") + " 23:59:59"


def sale_expr():
    return "COALESCE(NULLIF(c.sale_manual,''), NULLIF(c.sale_name,''), '(Chưa gán)')"


def _sale_filter(sale, alias="c"):
    if not sale:
        return "", ()
    expr = f"COALESCE(NULLIF({alias}.sale_manual,''), NULLIF({alias}.sale_name,''), '(Chưa gán)')"
    if isinstance(sale, (list, tuple)):          # trưởng nhóm: cả team
        return f" AND {expr} IN ({','.join('?' * len(sale))})", tuple(sale)
    return f" AND {expr} = ?", (sale,)


def hidden_sales():
    """Tên sale quản trị đã bỏ (Cài đặt gộp tên sale, tên mới để trống): không hiện ở đâu nữa, số liệu về "(Chưa gán)"."""
    import json
    try:
        m = json.loads(db.get_meta("sale_map") or "{}")
    except ValueError:
        return []
    return sorted({k.strip() for k, v in m.items() if k.strip() and not (v or "").strip()})


def merged_sales():
    """Tên sale đã gộp sang tên khác (Cài đặt gộp tên sale): {tên cũ: tên mới}."""
    import json
    try:
        m = json.loads(db.get_meta("sale_map") or "{}")
    except ValueError:
        return {}
    return {k.strip(): v.strip() for k, v in m.items() if k.strip() and (v or "").strip() and v.strip() != k.strip()}


def inv_seller(alias="i", unknown="(Không rõ)"):
    """Người bán trên hoá đơn; tên đã bỏ thì quy về "(Chưa gán)", tên đã gộp thì tính cho tên mới
    (VD sale nghỉ, chuyển hết sang trưởng nhóm: hoá đơn cũ đứng tên người nghỉ cũng tính cho trưởng nhóm)."""
    col = f"{alias}.sold_by_name"
    hid, mg = hidden_sales(), merged_sales()
    base = f"COALESCE(NULLIF({col},''),'{unknown}')"
    if not hid and not mg:
        return base
    sq = lambda x: "'" + x.replace("'", "''") + "'"         # noqa: E731
    whens = [f"WHEN TRIM({col}) IN ({','.join(sq(h) for h in hid)}) THEN '(Chưa gán)'"] if hid else []
    whens += [f"WHEN TRIM({col}) = {sq(o)} THEN {sq(n)}" for o, n in mg.items()]
    return f"(CASE {' '.join(whens)} ELSE {base} END)"


def sales_list():
    r = db.rows(f"SELECT DISTINCT {sale_expr()} AS s FROM customers c ORDER BY 1")
    return [x["s"] for x in r]


# ---------------------------------------------------------------------------
# 1. Khách hàng theo sale
# ---------------------------------------------------------------------------
def customers_by_sale(from_d, to_d):
    f, t, pf, pt = _period(from_d, to_d)
    churn = (datetime.fromisoformat(from_d) - timedelta(days=config.CHURN_DAYS)).strftime("%Y-%m-%d")
    sql = f"""
    WITH c2 AS (SELECT c.id, {sale_expr()} AS sale, c.created_date FROM customers c WHERE c.is_active=1),
    cur AS (SELECT i.customer_id, SUM(COALESCE(i.net_total, i.total)) rev, COUNT(*) n FROM invoices i WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? GROUP BY 1),
    prev AS (SELECT i.customer_id, SUM(COALESCE(i.net_total, i.total)) rev, COUNT(*) n FROM invoices i WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? GROUP BY 1),
    curr AS ({RET_BY_CUST}),
    prevr AS ({RET_BY_CUST}),
    lastbuy AS (SELECT i.customer_id, MAX(i.purchase_date) d FROM invoices i WHERE {INV_OK} GROUP BY 1),
    firstbuy AS (SELECT i.customer_id, MIN(i.purchase_date) d FROM invoices i WHERE {INV_OK} GROUP BY 1)
    SELECT c2.sale,
      COUNT(*) AS total_customers,
      SUM(CASE WHEN c2.created_date BETWEEN ? AND ? THEN 1 ELSE 0 END) AS new_customers,
      SUM(CASE WHEN c2.created_date BETWEEN ? AND ? THEN 1 ELSE 0 END) AS new_customers_prev,
      SUM(CASE WHEN cur.customer_id IS NOT NULL THEN 1 ELSE 0 END) AS buying_customers,
      SUM(CASE WHEN prev.customer_id IS NOT NULL THEN 1 ELSE 0 END) AS buying_customers_prev,
      SUM(CASE WHEN firstbuy.d BETWEEN ? AND ? THEN 1 ELSE 0 END) AS first_time_buyers,
      SUM(CASE WHEN lastbuy.d IS NOT NULL AND lastbuy.d < ? THEN 1 ELSE 0 END) AS churned,
      SUM(CASE WHEN prev.customer_id IS NOT NULL AND cur.customer_id IS NULL THEN 1 ELSE 0 END) AS lost_vs_prev,
      SUM(CASE WHEN prev.customer_id IS NULL AND cur.customer_id IS NOT NULL THEN 1 ELSE 0 END) AS gained_vs_prev,
      COALESCE(SUM(cur.rev),0) AS revenue,
      COALESCE(SUM(prev.rev),0) AS revenue_prev,
      COALESCE(SUM(curr.v),0) AS returned,
      COALESCE(SUM(cur.n),0) AS invoices, COALESCE(SUM(prev.n),0) AS invoices_prev
    FROM c2 LEFT JOIN cur ON cur.customer_id=c2.id LEFT JOIN prev ON prev.customer_id=c2.id
      LEFT JOIN curr ON curr.cid=c2.id LEFT JOIN prevr ON prevr.cid=c2.id
      LEFT JOIN lastbuy ON lastbuy.customer_id=c2.id LEFT JOIN firstbuy ON firstbuy.customer_id=c2.id
    GROUP BY c2.sale ORDER BY revenue DESC"""
    rows = db.rows(sql, (f, t, pf, pt, f, t, pf, pt, f, t, pf, pt, f, t, churn))
    j = "JOIN customers c ON c.id=i.customer_id"
    gx = sale_expr()
    basis = db.get_meta("report_basis") or "customer"
    if basis == "invoice" or seller_rules():
        # Cài đặt "theo người bán trên hoá đơn": doanh số mỗi đơn tính cho người bán; còn lại: theo sale phụ trách khách,
        # trừ đơn do người bán trong quy tắc (seller_rules) lên. Số khách / khách có mua vẫn đếm theo sale phụ trách khách.
        gx = inv_seller("i") if basis == "invoice" else cust_expr("i")
        by = {r["sale"]: r for r in rows}
        for a, b, kr, kn in ((f, t, "revenue", "invoices"), (pf, pt, "revenue_prev", "invoices_prev")):
            for m in db.rows(f"""SELECT {gx} eff, {sale_expr()} orig, SUM(COALESCE(i.net_total, i.total)) v, COUNT(*) n
                                 FROM invoices i {j} WHERE {INV_OK} AND c.is_active=1 AND i.purchase_date BETWEEN ? AND ?
                                 GROUP BY 1, 2 HAVING eff <> orig""", (a, b)):
                for name, sign in ((m["orig"], -1), (m["eff"], 1)):
                    r = by.get(name)
                    if r is None:
                        r = by[name] = {k: 0 for k in rows[0]} if rows else {}
                        r["sale"] = name
                        rows.append(r)
                    r[kr] = (r.get(kr) or 0) + sign * (m["v"] or 0)
                    r[kn] = (r.get(kn) or 0) + sign * m["n"]
        rows.sort(key=lambda r: -(r.get("revenue") or 0))
    cw, pw = cat_weights(gx, f, t, j, "AND c.is_active=1"), cat_weights(gx, pf, pt, j, "AND c.is_active=1")
    for r in rows:
        r["cats"], r["cats_prev"] = cw.get(r["sale"]), pw.get(r["sale"])
        r["revenue_growth"] = _growth(r["revenue"], r["revenue_prev"])
        r["customer_growth"] = _growth(r["buying_customers"], r["buying_customers_prev"])
        r["avg_invoice"] = r["revenue"] / r["invoices"] if r["invoices"] else 0
    return rows


def _growth(a, b):
    if not b:
        return None
    return round((a - b) / b * 100, 1)


# ---------------------------------------------------------------------------
# 2. Biến động khách hàng theo tháng
# ---------------------------------------------------------------------------
def customer_trend(months=12, sale=None):
    sf, sp = _sale_filter(sale)
    today = work.today()
    start = (today.replace(day=1) - timedelta(days=31 * (months - 1))).replace(day=1).isoformat()
    sql = f"""
    WITH cust AS (SELECT c.id, c.created_date FROM customers c WHERE 1=1 {sf}),
    buys AS (SELECT i.customer_id, substr(i.purchase_date,1,7) ym, SUM(COALESCE(i.net_total, i.total)) rev FROM invoices i
             JOIN cust ON cust.id=i.customer_id WHERE {INV_OK} GROUP BY 1,2),
    firstbuy AS (SELECT customer_id, MIN(ym) ym FROM buys GROUP BY 1),
    m AS (SELECT DISTINCT ym FROM buys WHERE ym >= substr(?,1,7) UNION SELECT DISTINCT substr(created_date,1,7) FROM cust WHERE created_date >= ?)
    SELECT m.ym,
      (SELECT COUNT(*) FROM cust WHERE substr(created_date,1,7)=m.ym) AS new_customers,
      (SELECT COUNT(*) FROM buys WHERE buys.ym=m.ym) AS active_customers,
      (SELECT COUNT(*) FROM firstbuy WHERE firstbuy.ym=m.ym) AS first_buyers,
      (SELECT COALESCE(SUM(rev),0) FROM buys WHERE buys.ym=m.ym) AS revenue,
      (SELECT COUNT(*) FROM cust WHERE created_date < m.ym||'-01') AS cumulative_customers,
      (SELECT COUNT(*) FROM buys b1 WHERE b1.ym = m.ym AND EXISTS (SELECT 1 FROM buys b2 WHERE b2.customer_id=b1.customer_id AND b2.ym < b1.ym)) AS returning_customers
    FROM m WHERE m.ym <= ? ORDER BY m.ym"""
    rows = db.rows(sql, sp + (start, start, today.strftime("%Y-%m")))      # tháng hiện tại theo giờ VN (giờ của SQLite là UTC)
    ret = {r["ym"]: r["v"] for r in db.rows(
        f"""SELECT substr(r.return_date,1,7) ym, SUM(r.total) v FROM returns r
            JOIN customers c ON c.id=r.customer_id WHERE 1=1 {sf} GROUP BY 1""", sp)}
    cw = cat_weights("substr(i.purchase_date,1,7)", start, today.isoformat() + " 23:59:59",
                     "JOIN customers c ON c.id=i.customer_id", sf, sp)
    for r in rows:
        r["returned"] = ret.get(r["ym"], 0)
        r["cats"] = cw.get(r["ym"])
    # KH ngừng mua trong tháng m = khách có lần mua cuối + CHURN_DAYS rơi vào tháng m (và đã thực sự quá hạn tính đến hôm nay)
    cutoff = (today - timedelta(days=config.CHURN_DAYS)).isoformat()
    lost = {}
    for r in db.rows(f"""SELECT substr(date(MAX(i.purchase_date), '+{config.CHURN_DAYS} days'),1,7) ym, COUNT(*) n
                         FROM invoices i JOIN customers c ON c.id=i.customer_id WHERE {INV_OK} {sf}
                         GROUP BY i.customer_id HAVING MAX(i.purchase_date) < ?""", sp + (cutoff,)):
        lost[r["ym"]] = lost.get(r["ym"], 0) + 1
    # cách trên trả về 1 dòng / khách; gom lại theo tháng
    for r in rows:
        r["lost_customers"] = lost.get(r["ym"], 0)
        r["net_change"] = r["new_customers"] - r["lost_customers"]
        r["churn_pending"] = r["ym"] == today.strftime("%Y-%m")
    return rows


TREND_KINDS = {"new": "KH mới (tạo trong tháng)", "first": "Mua lần đầu", "active": "KH có mua",
               "returning": "KH quay lại", "lost": "KH ngừng mua"}


def trend_list(ym, kind, sale=None):
    """Danh sách khách đứng sau một con số của trang Biến động KH (cùng cách đếm với customer_trend)."""
    if kind not in TREND_KINDS:
        raise ValueError(kind)
    sf, sp = _sale_filter(sale)
    cond = {"new": "substr(c.created_date,1,7) = ?",
            "first": "substr(allb.first_d,1,7) = ?",
            "active": "m.cid IS NOT NULL",
            "returning": "m.cid IS NOT NULL AND substr(allb.first_d,1,7) < ?",
            "lost": f"allb.last_d < ? AND substr(date(allb.last_d, '+{config.CHURN_DAYS} days'),1,7) = ?"}[kind]
    today = work.today()
    cutoff = (today - timedelta(days=config.CHURN_DAYS)).isoformat()
    cp = {"active": (), "lost": (cutoff, ym)}.get(kind, (ym,))
    order = "allb.rev DESC" if kind == "lost" else "COALESCE(m.rev,0) DESC, c.created_date DESC"
    return db.rows(f"""
    WITH buys AS (SELECT i.customer_id cid, substr(i.purchase_date,1,7) ym, SUM({REV}) rev, COUNT(*) n
                  FROM invoices i WHERE {INV_OK} GROUP BY 1,2),
    allb AS (SELECT i.customer_id cid, MIN(i.purchase_date) first_d, MAX(i.purchase_date) last_d, SUM({REV}) rev, COUNT(*) n
             FROM invoices i WHERE {INV_OK} GROUP BY 1)
    SELECT c.id, c.code, c.name, c.contact_number, {sale_expr()} AS sale, c.created_date, c.debt,
      COALESCE(m.rev,0) revenue, COALESCE(m.n,0) invoices, allb.first_d first_purchase, allb.last_d last_purchase,
      COALESCE(allb.rev,0) lifetime_revenue, COALESCE(allb.n,0) lifetime_invoices,
      CAST(julianday(?) - julianday(allb.last_d) AS INTEGER) AS days_since_last
    FROM customers c LEFT JOIN buys m ON m.cid=c.id AND m.ym=? LEFT JOIN allb ON allb.cid=c.id
    WHERE {cond} {sf} ORDER BY {order}""", (today.isoformat(), ym) + cp + sp)


# ---------------------------------------------------------------------------
# Biến động khách (bản chi tiết): dòng khách theo tháng / quý, lọc team · nhóm khách · tỉnh · nhóm KiotViet
TF_KINDS = {"created": "KH tạo mới", "new": "Khách mới", "first": "Mua lần đầu", "newh": "Khách cũ giao lại (nghỉ trên 6 tháng)",
            "active": "KH có mua", "returning": "KH quay lại", "regular": "Quay lại đều", "reactivated": "Tái kích hoạt",
            "lost": "KH ngừng mua", "alive": "KH còn mua đầu kỳ"}
TF_MAX = 36                                          # tối đa 36 kỳ trên một màn hình


def _prov(loc):
    """Tỉnh / thành từ ô khu vực KiotViet ("Hà Nội - Quận Cầu Giấy")."""
    return (loc or "").split(" - ")[0].strip()


def _cgroups(g):
    return [x.strip() for x in re.split(r"[|,;]", g or "") if x.strip()]


def trend_base(sale=None, boss="", prov="", cgroup=""):
    """Khách đã lọc + ngày mua của từng khách (hoá đơn hoàn thành) + danh sách lựa chọn cho các ô lọc.
    Trả về (khách {id: dòng}, mua {id: (ngày[], cộng dồn tiền[])}, lựa chọn)."""
    sf, sp = _sale_filter(sale)
    custs, provs, groups = {}, {}, {}
    for c in db.rows(f"""SELECT c.id, c.code, c.name, c.contact_number, {sale_expr()} sale, substr(c.created_date,1,10) created,
                         COALESCE(c.is_boss,0) is_boss, c.location_name, c.groups, COALESCE(c.debt,0) debt
                         FROM customers c WHERE 1=1 {sf}""", sp):
        p, gs = _prov(c["location_name"]), _cgroups(c["groups"])
        if p:
            provs[p] = provs.get(p, 0) + 1
        for g in gs:
            groups[g] = groups.get(g, 0) + 1
        if (boss == "boss" and not c["is_boss"]) or (boss == "sale" and c["is_boss"]):
            continue
        if (prov and p != prov) or (cgroup and cgroup not in gs):
            continue
        c["prov"] = p
        custs[c["id"]] = c
    raw = {}
    if custs:
        for r in db.rows(f"""SELECT i.customer_id cid, substr(i.purchase_date,1,10) d, {REV} v, {inv_seller("i")} sl FROM invoices i
                             JOIN customers c ON c.id=i.customer_id WHERE {INV_OK} {sf} ORDER BY i.purchase_date, i.id""", sp):
            if r["cid"] in custs:
                raw.setdefault(r["cid"], []).append((r["d"], r["v"] or 0, r["sl"]))
    buys = {}
    for cid, L in raw.items():
        cum = [0]
        for x in L:
            cum.append(cum[-1] + x[1])
        buys[cid] = ([x[0] for x in L], cum, [x[2] for x in L])
    opts = {"provinces": [k for k, _ in sorted(provs.items(), key=lambda x: -x[1])][:60],
            "groups": [k for k, _ in sorted(groups.items(), key=lambda x: -x[1])][:60]}
    return custs, buys, opts


def _flow(custs, buys, s, e, churn, today, per_cust=False):
    """Các nhóm khách trong khoảng ngày [s, e]: {nhóm: set id} + doanh số (cả kỳ / mua lần đầu / tái kích hoạt / quay lại đều).
    * mua lần đầu: hoá đơn đầu tiên của khách nằm trong khoảng; khách cũ giao lại (newh): nghỉ quá NEW_IDLE_DAYS ngày rồi người
      bán khác bán lại — cùng mua lần đầu tính là KHÁCH MỚI (new); quay lại: còn lại có mua trong khoảng và đã từng mua trước đó;
      tái kích hoạt: quay lại sau hơn `churn` ngày không mua; còn quay lại đều.
    * còn mua đầu kỳ: có mua trong `churn` ngày ngay trước ngày đầu khoảng.
    * ngừng mua: lần mua cuối + `churn` ngày rơi vào khoảng và tới hôm nay vẫn chưa mua lại (như trang cũ)."""
    import bisect
    out = {k: set() for k in TF_KINDS}
    rev = {"all": 0, "first": 0, "newh": 0, "reactivated": 0, "regular": 0}
    orders, cust_rev = 0, {}
    sd, ed = date.fromisoformat(s), date.fromisoformat(e)
    alive_from = (sd - timedelta(days=churn)).isoformat()
    lost_hi = (ed - timedelta(days=churn)).isoformat()
    churned = (today - timedelta(days=churn)).isoformat()
    for cid, c in custs.items():
        if c["created"] and s <= c["created"] <= e:
            out["created"].add(cid)
        b = buys.get(cid)
        if not b:
            continue
        ds, cum, sl = b
        i0, i1 = bisect.bisect_left(ds, s), bisect.bisect_right(ds, e)
        prev = ds[i0 - 1] if i0 else None
        if prev and prev >= alive_from:
            out["alive"].add(cid)
        if alive_from <= ds[-1] <= lost_hi and ds[-1] < churned:
            out["lost"].add(cid)
        if i1 <= i0:
            continue
        v = cum[i1] - cum[i0]
        out["active"].add(cid)
        rev["all"] += v
        orders += i1 - i0
        if per_cust:
            cust_rev[cid] = (v, i1 - i0)
        # doanh số khách mới chỉ tính trong tháng khách là khách mới (như Bảng doanh số); phần còn lại tính vào quay lại đều
        in_months = lambda ms: sum(cum[k + 1] - cum[k] for k in range(i0, i1) if ds[k][:7] in ms)      # noqa: E731
        D = date.fromisoformat
        hand = {ds[k][:7] for k in range(max(i0, 1), i1)                  # nghỉ quá 6 tháng, người bán khác bán lại
                if (D(ds[k]) - D(ds[k - 1])).days > NEW_IDLE_DAYS and sl[k] != sl[k - 1]}
        rev["newh"] += in_months(hand)
        if not prev:                                                      # mua lần đầu trong khoảng (đếm vào mua lần đầu)
            out["first"].add(cid)
            rev["first"] += in_months({ds[0][:7]})
            continue
        if hand:
            out["newh"].add(cid)
        elif (D(ds[i0]) - D(prev)).days > churn:
            out["returning"].add(cid)
            out["reactivated"].add(cid)
            rev["reactivated"] += v
        else:
            out["returning"].add(cid)
            out["regular"].add(cid)
    out["new"] = out["first"] | out["newh"]
    rev["regular"] = rev["all"] - rev["first"] - rev["newh"] - rev["reactivated"]
    return out, rev, orders, cust_rev


def _tf_buckets(fm, tm, gran, today):
    y, m = int(fm[:4]), int(fm[5:7])
    y2, m2 = int(tm[:4]), int(tm[5:7])
    step = 3 if gran == "quarter" else 1
    if step == 3:
        m = (m - 1) // 3 * 3 + 1
    out = []
    while (y, m) <= (y2, m2) and len(out) < TF_MAX:
        s = date(y, m, 1)
        ny, nm = y + (m + step - 1) // 12, (m + step - 1) % 12 + 1
        e = date(ny, nm, 1) - timedelta(days=1)
        q = (m - 1) // 3 + 1
        out.append({"key": f"{y}-Q{q}" if step == 3 else f"{y}-{m:02d}", "label": f"Q{q}/{y}" if step == 3 else f"{m:02d}/{y}",
                    "start": s.isoformat(), "end": min(e, today).isoformat(), "partial": e > today})
        y, m = ny, nm
    return out


def _tf_stats(o, rev, orders):
    n = {k: len(v) for k, v in o.items()}
    a = n["active"]
    return {**n, "revenue": rev["all"], "rev_first": rev["first"], "rev_newh": rev["newh"], "rev_new": rev["first"] + rev["newh"],
            "rev_reactivated": rev["reactivated"], "rev_regular": rev["regular"],
            "orders": orders, "arpu": round(rev["all"] / a) if a else 0, "freq": round(orders / a, 2) if a else 0,
            "churn_rate": round(n["lost"] / n["alive"], 4) if n["alive"] else None}


def trend_flow(sale=None, fm=None, tm=None, gran="month", boss="", prov="", cgroup=""):
    """Biến động khách chi tiết theo tháng / quý: từng kỳ, cả khoảng so với khoảng ngay trước, theo sale, giữ chân theo tháng mua đầu."""
    today = work.today()
    churn = config.CHURN_DAYS
    gran = "quarter" if gran == "quarter" else "month"
    ok = lambda v: bool(v and re.fullmatch(r"\d{4}-\d{2}", v))      # noqa: E731
    tm = tm if ok(tm) and tm <= today.strftime("%Y-%m") else today.strftime("%Y-%m")
    if not ok(fm) or fm > tm:
        d0 = date(int(tm[:4]), int(tm[5:]), 1)
        for _ in range(11):
            d0 = (d0 - timedelta(days=1)).replace(day=1)
        fm = d0.strftime("%Y-%m")
    custs, buys, opts = trend_base(sale, boss, prov, cgroup)
    B = _tf_buckets(fm, tm, gran, today)
    first_s = date.fromisoformat(B[0]["start"])
    pb = _tf_buckets((first_s - timedelta(days=1)).strftime("%Y-%m"), (first_s - timedelta(days=1)).strftime("%Y-%m"), gran, today)
    prev_active = _flow(custs, buys, pb[0]["start"], pb[0]["end"], churn, today)[0]["active"] if pb else set()
    periods = []
    for b in B:
        o, rev, orders, _ = _flow(custs, buys, b["start"], b["end"], churn, today)
        st = _tf_stats(o, rev, orders)
        st["retention"] = round(len(o["active"] & prev_active) / len(prev_active), 4) if prev_active else None
        periods.append({**b, **st})
        prev_active = o["active"]
    rs, re_ = B[0]["start"], B[-1]["end"]
    span = (date.fromisoformat(re_) - date.fromisoformat(rs)).days + 1
    ps, pe = (date.fromisoformat(rs) - timedelta(days=span)).isoformat(), (date.fromisoformat(rs) - timedelta(days=1)).isoformat()
    oR, revR, ordR, cr = _flow(custs, buys, rs, re_, churn, today, per_cust=True)
    oP, revP, ordP, _ = _flow(custs, buys, ps, pe, churn, today)
    R, P = _tf_stats(oR, revR, ordR), _tf_stats(oP, revP, ordP)
    R["retention"] = round(len(oR["active"] & oP["active"]) / len(oP["active"]), 4) if oP["active"] else None
    by = {}
    team = {r["sale"]: (r["team"] or "").strip() for r in db.rows("SELECT sale, team FROM teams")}
    for cid, c in custs.items():
        s = c["sale"]
        g = by.setdefault(s, {"sale": s, "team": team.get(s, ""), "customers": 0, **{k: 0 for k in TF_KINDS},
                              "revenue": 0, "orders": 0, "prev_active": 0, "kept": 0})
        g["customers"] += 1
        for k in TF_KINDS:
            if cid in oR[k]:
                g[k] += 1
        if cid in cr:
            g["revenue"] += cr[cid][0]
            g["orders"] += cr[cid][1]
        if cid in oP["active"]:
            g["prev_active"] += 1
            g["kept"] += 1 if cid in oR["active"] else 0
    by_sale = []
    for g in by.values():
        if not (g["active"] or g["lost"] or g["created"] or g["prev_active"]):
            continue
        g["arpu"] = round(g["revenue"] / g["active"]) if g["active"] else 0
        g["churn_rate"] = round(g["lost"] / g["alive"], 4) if g["alive"] else None
        g["retention"] = round(g["kept"] / g["prev_active"], 4) if g["prev_active"] else None
        by_sale.append(g)
    by_sale.sort(key=lambda g: -g["revenue"])
    # giữ chân theo tháng mua đầu tiên: 12 tháng mua đầu gần nhất (tính tới tháng cuối của khoảng)
    months = {cid: {d[:7] for d in b[0]} for cid, b in buys.items()}       # b = (ngày, cộng dồn tiền, người bán)
    end_m = date(int(tm[:4]), int(tm[5:]), 1)
    coh_months = []
    d0 = end_m
    for _ in range(12):
        coh_months.append(d0.strftime("%Y-%m"))
        d0 = (d0 - timedelta(days=1)).replace(day=1)
    coh_months.reverse()

    def add_m(ym, k):
        y, m = int(ym[:4]), int(ym[5:]) + k
        return f"{y + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}"
    cur_m = today.strftime("%Y-%m")
    cohorts = []
    for cm in coh_months:
        mem = [cid for cid, b in buys.items() if b[0][0][:7] == cm]
        if not mem:
            cohorts.append({"cohort": cm, "size": 0, "pct": []})
            continue
        pct = []
        for k in range(12):
            mk = add_m(cm, k)
            if mk > cur_m:
                break
            pct.append(round(sum(1 for cid in mem if mk in months[cid]) / len(mem), 4))
        cohorts.append({"cohort": cm, "size": len(mem), "pct": pct})
    opts["teams"] = sorted({t for t in team.values() if t})
    return {"from": fm, "to": tm, "gran": gran, "churn": churn, "periods": periods, "range": {**R, "start": rs, "end": re_},
            "prev": {**P, "start": ps, "end": pe}, "by_sale": by_sale, "cohorts": cohorts, "options": opts,
            "customers": len(custs)}


def trend_flow_list(kind, start, end, sale=None, boss="", prov="", cgroup="", by_sale=None):
    """Danh sách khách đứng sau một con số của trang Biến động KH (cùng cách đếm với trend_flow)."""
    if kind not in TF_KINDS:
        raise ValueError(kind)
    today = work.today()
    custs, buys, _ = trend_base(sale, boss, prov, cgroup)
    o, _, _, cr = _flow(custs, buys, start, end, config.CHURN_DAYS, today, per_cust=True)
    out = []
    for cid in o[kind]:
        c = custs[cid]
        if by_sale and c["sale"] != by_sale:
            continue
        b = buys.get(cid)
        ds, cum = (b[0], b[1]) if b else ([], [0])
        v, n = cr.get(cid, (0, 0))
        out.append({"id": cid, "code": c["code"], "name": c["name"], "contact_number": c["contact_number"], "sale": c["sale"],
                    "created_date": c["created"], "prov": c["prov"], "revenue": v, "invoices": n,
                    "first_purchase": ds[0] if ds else None, "last_purchase": ds[-1] if ds else None,
                    "days_since_last": (today - date.fromisoformat(ds[-1])).days if ds else None,
                    "lifetime_revenue": cum[-1], "lifetime_invoices": len(ds), "debt": c["debt"]})
    out.sort(key=lambda r: (-(r["lifetime_revenue"] if kind == "lost" else r["revenue"]), r["name"] or ""))
    return out


# ---------------------------------------------------------------------------
# 3. Doanh số khách hàng (top, giảm, RFM)
# ---------------------------------------------------------------------------
def customer_revenue(from_d, to_d, sale=None, limit=4000):
    f, t, pf, pt = _period(from_d, to_d)
    sf, sp = _sale_filter(sale)
    today = work.today().isoformat()
    sql = f"""
    WITH cur AS (SELECT customer_id, SUM(COALESCE(net_total,total)) rev, COUNT(*) n FROM invoices i WHERE {INV_OK} AND purchase_date BETWEEN ? AND ? GROUP BY 1),
    prev AS (SELECT customer_id, SUM(COALESCE(net_total,total)) rev, COUNT(*) n FROM invoices i WHERE {INV_OK} AND purchase_date BETWEEN ? AND ? GROUP BY 1),
    allb AS (SELECT customer_id, SUM(COALESCE(net_total,total)) rev, COUNT(*) n, MAX(purchase_date) last_d, MIN(purchase_date) first_d FROM invoices i WHERE {INV_OK} GROUP BY 1),
    curr AS ({RET_BY_CUST}), prevr AS ({RET_BY_CUST}), allr AS ({RET_BY_CUST_ALL})
    SELECT c.id, c.code, c.name, c.contact_number, c.groups, {sale_expr()} AS sale, c.debt,
      COALESCE(cur.rev,0) revenue, COALESCE(cur.n,0) invoices,
      COALESCE(prev.rev,0) revenue_prev, COALESCE(prev.n,0) invoices_prev,
      COALESCE(curr.v,0) returned,
      COALESCE(allb.rev,0) lifetime_revenue, COALESCE(allb.n,0) lifetime_invoices,
      allb.last_d last_purchase, allb.first_d first_purchase,
      CAST(julianday(?) - julianday(allb.last_d) AS INTEGER) AS days_since_last
    FROM customers c LEFT JOIN cur ON cur.customer_id=c.id LEFT JOIN prev ON prev.customer_id=c.id LEFT JOIN allb ON allb.customer_id=c.id
      LEFT JOIN curr ON curr.cid=c.id LEFT JOIN prevr ON prevr.cid=c.id LEFT JOIN allr ON allr.cid=c.id
    WHERE c.is_active=1 AND (cur.customer_id IS NOT NULL OR prev.customer_id IS NOT NULL OR allb.last_d >= ?) {sf}
    ORDER BY revenue DESC, lifetime_revenue DESC LIMIT ?"""
    year_ago = (work.today() - timedelta(days=365)).isoformat()
    rows = db.rows(sql, (f, t, pf, pt, f, t, pf, pt, today, year_ago) + sp + (limit,))
    for r in rows:
        r["growth"] = _growth(r["revenue"], r["revenue_prev"])
        r["segment"] = _segment(r)
    _cust_cats(rows, f, t, pf, pt)
    return rows


def cat_weights(group_expr, f, t, joins="", where="", params=()):
    """{nhóm: [thông thường, độc quyền mới, độc quyền cũ, tồn lâu]} — tiền dòng hàng theo nhóm hàng (ánh xạ nhãn hiệu ở Cài đặt).
    Giao diện dùng làm tỷ trọng để chia số doanh số đang hiện khi rê chuột."""
    cm = cat_map()
    keys = [k for k, _ in CAT_KEYS]
    out = {}
    for r in db.rows(f"""SELECT {group_expr} g, COALESCE(NULLIF(d.trade_mark,''), p.trade_mark, '') tm, SUM(d.sub_total) v
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id LEFT JOIN products p ON p.id=d.product_id {joins}
        WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? AND d.sub_total > 0 {where} GROUP BY 1, 2""", (f, t) + tuple(params)):
        v = out.setdefault(r["g"], [0.0] * len(keys))
        v[keys.index(cm.get(r["tm"] or "", "normal"))] += r["v"] or 0
    return {g: [round(x) for x in v] for g, v in out.items()}


def _cust_cats(rows, f, t, pf, pt):
    """Doanh số từng khách chia theo nhóm hàng (CAT_KEYS, theo ánh xạ nhãn hiệu ở Cài đặt): r["cats"] / r["cats_prev"] là
    [thông thường, độc quyền mới, độc quyền cũ, tồn lâu – cận date]. Chia theo tiền từng dòng hàng rồi quy theo tỷ lệ cho khớp
    cột Doanh số (chiết khấu cả hoá đơn được chia đều theo tỷ lệ)."""
    cm = cat_map()
    keys = [k for k, _ in CAT_KEYS]
    for name, a, b, total in (("cats", f, t, "revenue"), ("cats_prev", pf, pt, "revenue_prev")):
        got = {}
        for r in db.rows(f"""SELECT i.customer_id cid, COALESCE(NULLIF(d.trade_mark,''), p.trade_mark, '') tm, SUM(d.sub_total) v
            FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id LEFT JOIN products p ON p.id=d.product_id
            WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? AND d.sub_total > 0 GROUP BY 1, 2""", (a, b)):
            v = got.setdefault(r["cid"], [0.0] * len(keys))
            v[keys.index(cm.get(r["tm"] or "", "normal"))] += r["v"] or 0
        for r in rows:
            v, tot = got.get(r["id"]), r[total] or 0
            if not tot:
                continue
            s = sum(v) if v else 0
            r[name] = [round(x * tot / s) for x in v] if s else [round(tot), 0, 0, 0]


def customer_counts(from_d, to_d, sale=None):
    """Số khách cho trang Doanh số KH: cùng điều kiện với customer_revenue nhưng không giới hạn số dòng."""
    f, t, pf, pt = _period(from_d, to_d)
    sf, sp = _sale_filter(sale)
    year_ago = (work.today() - timedelta(days=365)).isoformat()
    r = db.one(f"""
    WITH cur AS (SELECT DISTINCT customer_id FROM invoices i WHERE {INV_OK} AND purchase_date BETWEEN ? AND ?),
    prev AS (SELECT DISTINCT customer_id FROM invoices i WHERE {INV_OK} AND purchase_date BETWEEN ? AND ?),
    last AS (SELECT customer_id, MAX(purchase_date) d FROM invoices i WHERE {INV_OK} GROUP BY 1)
    SELECT COUNT(*) listed, COUNT(cur.customer_id) buyers
    FROM customers c LEFT JOIN cur ON cur.customer_id=c.id LEFT JOIN prev ON prev.customer_id=c.id LEFT JOIN last ON last.customer_id=c.id
    WHERE c.is_active=1 AND (cur.customer_id IS NOT NULL OR prev.customer_id IS NOT NULL OR last.d >= ?) {sf}""", (f, t, pf, pt, year_ago) + sp)
    total = db.one(f"SELECT COUNT(*) n FROM customers c WHERE c.is_active=1 {sf}", sp)["n"]
    return {"total": total, "listed": r["listed"], "buyers": r["buyers"]}


def _segment(r):
    d = r.get("days_since_last")
    if r["lifetime_invoices"] == 0:
        return "Chưa mua"
    if d is not None and d > config.CHURN_DAYS:
        return "Ngừng mua"
    if r["revenue_prev"] and r["revenue"] < r["revenue_prev"] * 0.7:
        return "Giảm mua"
    if r["lifetime_invoices"] == 1:
        return "Mua lần đầu"
    if r["lifetime_invoices"] >= 5 and (d or 0) <= 30:
        return "VIP/Trung thành"
    return "Bình thường"


def revenue_summary(from_d, to_d, sale=None):
    f, t, pf, pt = _period(from_d, to_d)
    sf, sp = _sale_filter(sale)
    join = "JOIN customers c ON c.id=i.customer_id" if sale else "LEFT JOIN customers c ON c.id=i.customer_id"
    rjoin = "JOIN customers c ON c.id=r.customer_id" if sale else "LEFT JOIN customers c ON c.id=r.customer_id"
    cur = db.one(f"SELECT COALESCE(SUM(COALESCE(i.net_total, i.total)),0) rev, COUNT(*) n, COUNT(DISTINCT i.customer_id) cust FROM invoices i {join} WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? {sf}", (f, t) + sp)
    prev = db.one(f"SELECT COALESCE(SUM(COALESCE(i.net_total, i.total)),0) rev, COUNT(*) n, COUNT(DISTINCT i.customer_id) cust FROM invoices i {join} WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? {sf}", (pf, pt) + sp)
    # trừ hàng trả
    retc = db.one(f"SELECT COALESCE(SUM(r.total),0) v FROM returns r {rjoin} WHERE r.return_date BETWEEN ? AND ? {sf}", (f, t) + sp)["v"]
    retp = db.one(f"SELECT COALESCE(SUM(r.total),0) v FROM returns r {rjoin} WHERE r.return_date BETWEEN ? AND ? {sf}", (pf, pt) + sp)["v"]
    daily = db.rows(f"SELECT substr(i.purchase_date,1,10) d, SUM(COALESCE(i.net_total, i.total)) rev, COUNT(*) n FROM invoices i {join} WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1 ORDER BY 1", (f, t) + sp)
    dret = {r["d"]: r["v"] for r in db.rows(f"SELECT substr(r.return_date,1,10) d, SUM(r.total) v FROM returns r {rjoin} WHERE r.return_date BETWEEN ? AND ? {sf} GROUP BY 1", (f, t) + sp)}
    for r in daily:
        r["returned"] = dret.get(r["d"], 0)
    cats = cat_weights("1", f, t, join, sf, sp).get(1)
    cats_prev = cat_weights("1", pf, pt, join, sf, sp).get(1)
    return {"revenue": cur["rev"], "invoices": cur["n"], "customers": cur["cust"], "returned": retc, "cats": cats, "cats_prev": cats_prev,
            "revenue_prev": prev["rev"], "invoices_prev": prev["n"], "customers_prev": prev["cust"],
            "revenue_growth": _growth(cur["rev"], prev["rev"]), "daily": daily,
            "total_customers": db.one(f"SELECT COUNT(*) n FROM customers c WHERE c.is_active=1 {sf}", sp)["n"],
            "new_customers": db.one(f"SELECT COUNT(*) n FROM customers c WHERE c.created_date BETWEEN ? AND ? {sf}", (f, t) + sp)["n"],
            "new_customers_prev": db.one(f"SELECT COUNT(*) n FROM customers c WHERE c.created_date BETWEEN ? AND ? {sf}", (pf, pt) + sp)["n"]}


# ---------------------------------------------------------------------------
# 4. Hàng nhanh / chậm
# ---------------------------------------------------------------------------
def product_velocity(from_d, to_d, sale=None):
    f, t, pf, pt = _period(from_d, to_d)
    days = (datetime.fromisoformat(to_d) - datetime.fromisoformat(from_d)).days + 1
    sf, sp = _sale_filter(sale)
    join = "JOIN customers c ON c.id=i.customer_id" if sale else ""
    rjoin, rsf = ("JOIN customers c ON c.id=r.customer_id", sf) if sale else ("", "")
    sql = f"""
    WITH cur AS (SELECT d.product_id, SUM(d.quantity) qty, SUM(d.sub_total) rev, COUNT(DISTINCT d.invoice_id) n
                 FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id {join} WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1),
    prev AS (SELECT d.product_id, SUM(d.quantity) qty, SUM(d.sub_total) rev
             FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id {join} WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1),
    lastsold AS (SELECT d.product_id, MAX(i.purchase_date) d FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id WHERE {INV_OK} GROUP BY 1),
    curr AS (SELECT rd.product_id, SUM(rd.quantity) qty, SUM(rd.sub_total) rev FROM return_details rd
             JOIN returns r ON r.id=rd.return_id {rjoin} WHERE r.return_date BETWEEN ? AND ? {rsf} GROUP BY 1),
    prevr AS (SELECT rd.product_id, SUM(rd.quantity) qty, SUM(rd.sub_total) rev FROM return_details rd
              JOIN returns r ON r.id=rd.return_id {rjoin} WHERE r.return_date BETWEEN ? AND ? {rsf} GROUP BY 1)
    SELECT p.id, p.code, p.name, p.category_name, p.base_price, p.cost, p.on_hand,
      COALESCE(cur.qty,0) qty, COALESCE(cur.rev,0) revenue, COALESCE(cur.n,0) invoices,
      COALESCE(curr.qty,0) qty_returned, COALESCE(curr.rev,0) returned,
      COALESCE(prev.qty,0) qty_prev, COALESCE(prev.rev,0) revenue_prev, lastsold.d last_sold
    FROM products p LEFT JOIN cur ON cur.product_id=p.id LEFT JOIN prev ON prev.product_id=p.id LEFT JOIN lastsold ON lastsold.product_id=p.id
      LEFT JOIN curr ON curr.product_id=p.id LEFT JOIN prevr ON prevr.product_id=p.id
    WHERE p.is_active=1 AND (cur.product_id IS NOT NULL OR prev.product_id IS NOT NULL OR COALESCE(p.on_hand,0) > 0)"""
    rp = sp if sale else ()
    rows = db.rows(sql, (f, t) + sp + (pf, pt) + sp + (f, t) + rp + (pf, pt) + rp)
    today = work.today()
    for r in rows:
        r["qty_per_day"] = round(r["qty"] / days, 2) if days else 0
        r["days_of_stock"] = round(r["on_hand"] / r["qty_per_day"]) if r["qty_per_day"] and r["on_hand"] else None
        r["growth"] = _growth(r["qty"], r["qty_prev"])
        r["days_since_sold"] = (today - datetime.fromisoformat(r["last_sold"]).date()).days if r["last_sold"] else None
        r["stock_value"] = (r["on_hand"] or 0) * (r["cost"] or r["base_price"] or 0)
        # Phân loại
        # nhập thêm bao nhiêu để đủ bán 30 ngày theo tốc độ hiện tại
        need = r["qty_per_day"] * 30 - (r["on_hand"] or 0)
        r["reorder_qty"] = int(-(-need // 1)) if need > 0 and r["qty"] > 0 else 0
        if r["qty"] > 0 and (r["on_hand"] or 0) <= 0:
            r["speed"] = "Hết hàng"
        elif r["qty"] == 0 and (r["on_hand"] or 0) > 0:
            r["speed"] = "Tồn không bán"
        elif r["days_of_stock"] is not None and r["days_of_stock"] > 90:
            r["speed"] = "Chậm"
        elif r["days_of_stock"] is not None and r["days_of_stock"] < 14:
            r["speed"] = "Nhanh (sắp hết)"
        elif r["qty"] > 0 and r["qty_prev"] == 0:
            r["speed"] = "Mới bán"
        elif r["growth"] is not None and r["growth"] >= 30:
            r["speed"] = "Tăng tốc"
        elif r["growth"] is not None and r["growth"] <= -30:
            r["speed"] = "Giảm tốc"
        else:
            r["speed"] = "Ổn định"
    rows.sort(key=lambda r: -r["revenue"])
    return rows


EXPIRY_BANDS = [("expired", "Đã hết hạn", -10**6, 0), ("m3", "Còn dưới 3 tháng", 0, 90), ("m6", "Còn 3–6 tháng", 90, 180),
                ("m12", "Còn 6–12 tháng", 180, 365), ("ok", "Còn trên 12 tháng", 365, 10**6)]
STALE_DAYS = 60


def stock_watch():
    """Hàng cận date (theo lô / hạn sử dụng trên KiotViet) và hàng tồn lâu (còn tồn nhưng quá 60 ngày không bán).

    Với mỗi lô còn tồn: số ngày còn hạn, và theo tốc độ bán 30 ngày gần nhất thì có kịp bán hết trước hạn không
    (các lô của cùng mã hàng bán theo thứ tự hết hạn trước - xuất trước). Hạn từ năm 2040 trở đi là hạn nhập tạm,
    coi như chưa có hạn."""
    today = work.today()
    since = (today - timedelta(days=30)).isoformat()
    prods = {p["id"]: p for p in db.rows("""SELECT p.id, p.code, p.name, p.category_name, p.trade_mark, p.on_hand, p.cost, p.base_price,
        p.created_date FROM products p WHERE p.is_active=1 AND COALESCE(p.on_hand,0) > 0""")}
    sold = {r["pid"]: r for r in db.rows(f"""SELECT d.product_id pid, MAX(i.purchase_date) last,
        SUM(CASE WHEN i.purchase_date >= ? THEN d.quantity ELSE 0 END) q30
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id WHERE {INV_OK} GROUP BY 1""", (since,))}
    for p in prods.values():
        s = sold.get(p["id"]) or {}
        p["price"] = p["cost"] or p["base_price"] or 0
        p["qty_per_day"] = round((s.get("q30") or 0) / 30, 2)
        p["last_sold"] = (s.get("last") or "")[:10] or None
        p["days_since_sold"] = (today - date.fromisoformat(p["last_sold"])).days if p["last_sold"] else None

    batches, has_batch = [], set()
    for b in db.rows("""SELECT product_id, batch_name, expire_date, SUM(on_hand) on_hand FROM product_batches
                        WHERE on_hand > 0 GROUP BY 1,2,3 ORDER BY product_id, expire_date"""):
        p = prods.get(b["product_id"])
        if not p:
            continue
        has_batch.add(p["id"])
        real = bool(b["expire_date"]) and b["expire_date"][:4] < "2040"
        left = (date.fromisoformat(b["expire_date"]) - today).days if real else None
        band = next((k for k, _, lo, hi in EXPIRY_BANDS if left is not None and lo <= left < hi), "none")
        if left is not None and left < 0:
            band = "expired"
        batches.append({"product_id": p["id"], "code": p["code"], "name": p["name"], "category_name": p["category_name"],
                        "trade_mark": p["trade_mark"] or "", "batch": b["batch_name"] or "", "expire_date": b["expire_date"] if real else None,
                        "days_left": left, "band": band, "on_hand": b["on_hand"], "value": b["on_hand"] * p["price"],
                        "qty_per_day": p["qty_per_day"], "last_sold": p["last_sold"], "days_since_sold": p["days_since_sold"]})
    # có kịp bán hết trước hạn không: cộng dồn tồn của các lô hết hạn sớm hơn (bán lô cũ trước)
    cum = {}
    for b in batches:
        if b["days_left"] is None:
            b["sell_days"], b["unsold"] = None, 0
            continue
        ahead = cum.get(b["product_id"], 0)
        cum[b["product_id"]] = ahead + b["on_hand"]
        q = b["qty_per_day"]
        b["sell_days"] = round((ahead + b["on_hand"]) / q) if q else None
        can_sell = max(0, q * max(b["days_left"], 0) - ahead)
        b["unsold"] = max(0, round(b["on_hand"] - can_sell, 1))            # số dự kiến còn lại khi lô hết hạn
        b["unsold_value"] = b["unsold"] * (b["value"] / b["on_hand"] if b["on_hand"] else 0)
    batches.sort(key=lambda b: (b["days_left"] is None, b["days_left"] if b["days_left"] is not None else 0, -b["value"]))

    stale = []
    for p in prods.values():
        d = p["days_since_sold"]
        if d is None or d > STALE_DAYS:
            nearest = min((b["expire_date"] for b in batches if b["product_id"] == p["id"] and b["expire_date"]), default=None)
            stale.append({"product_id": p["id"], "code": p["code"], "name": p["name"], "category_name": p["category_name"],
                          "trade_mark": p["trade_mark"] or "", "on_hand": p["on_hand"], "value": p["on_hand"] * p["price"],
                          "last_sold": p["last_sold"], "days_since_sold": d, "created_date": (p["created_date"] or "")[:10],
                          "expire_date": nearest})
    stale.sort(key=lambda r: -r["value"])
    no_batch = [{"code": p["code"], "name": p["name"], "on_hand": p["on_hand"], "value": p["on_hand"] * p["price"],
                 "trade_mark": p["trade_mark"] or ""} for p in prods.values() if p["id"] not in has_batch]
    no_batch.sort(key=lambda r: -r["value"])
    bands = {k: {"label": lab, "n": 0, "qty": 0, "value": 0} for k, lab, _, _ in EXPIRY_BANDS}
    bands["none"] = {"label": "Lô chưa có hạn thật", "n": 0, "qty": 0, "value": 0}
    for b in batches:
        g = bands[b["band"]]
        g["n"] += 1
        g["qty"] += b["on_hand"]
        g["value"] += b["value"]
    for b in batches:                               # chỉ cảnh báo "không kịp bán" với lô còn hạn dưới 12 tháng
        b["wont_sell"] = bool(b["unsold"] > 0 and b["band"] in ("m3", "m6", "m12"))
    late = [b for b in batches if b["wont_sell"]]
    return {"batches": batches, "stale": stale, "no_batch": no_batch, "bands": bands, "stale_days": STALE_DAYS,
            "stale_value": sum(r["value"] for r in stale), "wont_sell": len(late), "wont_sell_value": sum(b.get("unsold_value", 0) for b in late),
            "as_of": db.get_meta("stock_at") or db.get_meta("last_sync"), "has_batches": bool(db.one("SELECT 1 x FROM product_batches LIMIT 1"))}


BIRTHDAY_PLAN_DAY = 20


def birthday_month(ym=None, sale=None):
    """Khách có sinh nhật trong tháng (xem được cả tháng sắp tới), kèm theo dõi quà tặng và chi phí của năm đó."""
    today = work.today()
    try:
        y, m = (int(x) for x in (ym or "").split("-"))
        date(y, m, 1)
    except (ValueError, TypeError):
        # từ ngày 20 trở đi mặc định mở tháng sau để chọn trước khách được tặng quà
        nxt = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        y, m = (nxt.year, nxt.month) if today.day >= BIRTHDAY_PLAN_DAY else (today.year, today.month)
    sf, sp = _sale_filter(sale)
    since = (today - timedelta(days=365)).isoformat()
    rows = db.rows(f"""SELECT c.id, c.code, c.name, c.contact_number, c.birth_date, {sale_expr()} AS sale,
        COALESCE(c.is_boss,0) is_boss,
        (SELECT MAX(purchase_date) FROM invoices i WHERE i.customer_id=c.id AND {INV_OK}) last_purchase,
        (SELECT COALESCE(SUM({REV}),0) FROM invoices i WHERE i.customer_id=c.id AND {INV_OK}) lifetime_revenue,
        (SELECT COALESCE(SUM({REV}),0) FROM invoices i WHERE i.customer_id=c.id AND {INV_OK} AND i.purchase_date >= ?) revenue_12m,
        g.gift, g.gift_name, g.budget, g.spent, g.vat, g.photo, g.invoice_link, g.note, g.updated, g.updated_by
        FROM customers c LEFT JOIN birthday_gifts g ON g.customer_id=c.id AND g.year=?
        WHERE c.is_active=1 AND c.birth_date IS NOT NULL AND substr(c.birth_date,1,4) > '1900'
          AND CAST(substr(c.birth_date,6,2) AS INTEGER)=? {sf}""", (since, y, m) + sp)
    for r in rows:
        r["day"] = int(r["birth_date"][8:10])
        r["birthday_ddmm"] = f"{r['day']:02d}/{m:02d}"
        r["age"] = y - int(r["birth_date"][:4])
        for k in ("gift", "vat"):
            r[k] = int(r[k] or 0)
        for k in ("budget", "spent"):
            r[k] = r[k] or 0
        for k in ("gift_name", "photo", "invoice_link", "note"):
            r[k] = r[k] or ""
    rows.sort(key=lambda r: (r["day"], r["name"] or ""))
    gifts = [r for r in rows if r["gift"]]
    months = []
    cur = date(today.year, today.month, 1)
    for i in range(-2, 13):                       # 2 tháng tới và 12 tháng trước
        mm, yy = (cur.month - 1 + (-i)) % 12 + 1, cur.year + (cur.month - 1 + (-i)) // 12
        months.append(f"{yy}-{mm:02d}")
    return {"ym": f"{y}-{m:02d}", "months": months, "rows": rows, "plan_day": BIRTHDAY_PLAN_DAY,
            "planning": f"{y}-{m:02d}" > today.strftime("%Y-%m"),      # đang chọn trước cho tháng chưa tới
            "totals": {"customers": len(rows), "gifts": len(gifts), "budget": sum(r["budget"] for r in gifts),
                       "spent": sum(r["spent"] for r in gifts), "spent_vat": sum(r["spent"] for r in gifts if r["vat"]),
                       "with_vat": sum(1 for r in gifts if r["vat"]), "no_invoice": sum(1 for r in gifts if r["spent"] and not r["invoice_link"]),
                       "no_photo": sum(1 for r in gifts if not r["photo"])}}


# ---------------------------------------------------------------------------
# 5. Hành trình đơn hàng
# ---------------------------------------------------------------------------
ORDER_STATUS = {1: "Phiếu tạm", 2: "Đang giao hàng", 3: "Hoàn thành", 4: "Đã hủy", 5: "Đã xác nhận"}
INVOICE_STATUS = {1: "Hoàn thành", 2: "Đã hủy", 3: "Đang xử lý", 5: "Không giao được"}


def order_journey(from_d, to_d, sale=None):
    f, t, pf, pt = _period(from_d, to_d)
    sf, sp = _sale_filter(sale)
    join = "JOIN customers c ON c.id=o.customer_id" if sale else ""
    joini = "JOIN customers c ON c.id=i.customer_id" if sale else ""
    now_vn = work.now_s().isoformat(sep=" ")      # tuổi đơn / hoá đơn tính tới giờ VN (máy chủ chạy UTC)
    orders = db.rows(f"SELECT o.status, COALESCE(o.status_value, '') sv, COUNT(*) n, COALESCE(SUM(o.total),0) total FROM orders o {join} WHERE o.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1,2 ORDER BY 1", (f, t) + sp)
    for r in orders:
        r["label"] = r["sv"] or ORDER_STATUS.get(r["status"], str(r["status"]))
    invs = db.rows(f"SELECT i.status, COALESCE(i.status_value,'') sv, COUNT(*) n, COALESCE(SUM(COALESCE(i.net_total, i.total)),0) total FROM invoices i {joini} WHERE i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1,2 ORDER BY 1", (f, t) + sp)
    for r in invs:
        r["label"] = r["sv"] or INVOICE_STATUS.get(r["status"], str(r["status"]))
    delivery = db.rows(f"SELECT COALESCE(i.delivery_status_value, 'Không giao hàng') label, COUNT(*) n, COALESCE(SUM(COALESCE(i.net_total, i.total)),0) total FROM invoices i {joini} WHERE i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1 ORDER BY 2 DESC", (f, t) + sp)
    # Đơn đang kẹt: phiếu tạm / đã xác nhận / đang giao quá 3 ngày
    stuck = db.rows(f"""SELECT o.code, o.purchase_date, o.customer_name, o.sold_by_name, o.total, COALESCE(o.status_value,'') status,
        CAST(julianday(?) - julianday(o.purchase_date) AS INTEGER) age_days, o.delivery_status_value
        FROM orders o {join} WHERE o.status IN (1,2,5) {sf} ORDER BY o.purchase_date LIMIT 300""", (now_vn,) + tuple(sp))
    # Thời gian từ đơn -> hoá đơn
    lead = db.one(f"""SELECT AVG(julianday(i.purchase_date) - julianday(o.purchase_date)) * 24 AS hours, COUNT(*) n
        FROM invoices i JOIN orders o ON o.code = i.order_code {joini} WHERE i.purchase_date BETWEEN ? AND ? {sf}""", (f, t) + sp)
    funnel_total = sum(r["n"] for r in orders)
    done = sum(r["n"] for r in orders if r["status"] == 3)
    cancel = sum(r["n"] for r in orders if r["status"] == 4)
    by_sale = db.rows(f"""SELECT {inv_seller('o')} sale, COUNT(*) n,
        SUM(CASE WHEN o.status=3 THEN 1 ELSE 0 END) done, SUM(CASE WHEN o.status=4 THEN 1 ELSE 0 END) cancelled,
        SUM(CASE WHEN o.status IN (1,2,5) THEN 1 ELSE 0 END) pending, COALESCE(SUM(CASE WHEN o.status=3 THEN o.total END),0) total
        FROM orders o {join} WHERE o.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1 ORDER BY n DESC""", (f, t) + sp)
    channels = db.rows(f"SELECT COALESCE(o.sale_channel,'Trực tiếp') channel, COUNT(*) n, COALESCE(SUM(o.total),0) total FROM orders o {join} WHERE o.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1 ORDER BY 2 DESC", (f, t) + sp)
    # Hành trình theo hoá đơn (cửa hàng xuất hoá đơn trực tiếp, ít dùng đơn đặt)
    inv_funnel = db.one(f"""SELECT COUNT(*) total, SUM(CASE WHEN i.status=1 THEN 1 ELSE 0 END) done,
        SUM(CASE WHEN i.status=2 THEN 1 ELSE 0 END) cancelled, SUM(CASE WHEN i.status NOT IN (1,2) THEN 1 ELSE 0 END) pending,
        SUM(CASE WHEN i.status=1 AND i.total_payment >= COALESCE(i.net_total,i.total) - 1 THEN 1 ELSE 0 END) paid_full,
        SUM(CASE WHEN i.status=1 AND i.total_payment < COALESCE(i.net_total,i.total) - 1 THEN 1 ELSE 0 END) unpaid,
        COALESCE(SUM(CASE WHEN i.status=1 THEN COALESCE(i.net_total,i.total) - i.total_payment END),0) unpaid_amount,
        SUM(CASE WHEN i.using_cod=1 THEN 1 ELSE 0 END) cod,
        SUM(CASE WHEN i.delivery_status IS NOT NULL THEN 1 ELSE 0 END) with_delivery
        FROM invoices i {joini} WHERE i.purchase_date BETWEEN ? AND ? {sf}""", (f, t) + sp)
    inv_by_sale = db.rows(f"""SELECT {inv_seller('i')} sale, COUNT(*) n,
        SUM(CASE WHEN i.status=1 THEN 1 ELSE 0 END) done, SUM(CASE WHEN i.status=2 THEN 1 ELSE 0 END) cancelled,
        COALESCE(SUM(CASE WHEN i.status=1 THEN COALESCE(i.net_total,i.total) END),0) total,
        COALESCE(SUM(CASE WHEN i.status=1 THEN COALESCE(i.net_total,i.total) - i.total_payment END),0) unpaid,
        COUNT(DISTINCT i.customer_id) customers
        FROM invoices i {joini} WHERE i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1 ORDER BY total DESC""", (f, t) + sp)
    by_branch = db.rows(f"""SELECT COALESCE(i.branch_name,'?') branch, COUNT(*) n, COALESCE(SUM(CASE WHEN i.status=1 THEN COALESCE(i.net_total,i.total) END),0) total
        FROM invoices i {joini} WHERE i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1 ORDER BY 2 DESC""", (f, t) + sp)
    sw = cat_weights(inv_seller("i"), f, t, joini, sf, sp)
    bw = cat_weights("COALESCE(i.branch_name,'?')", f, t, joini, sf, sp)
    for r in inv_by_sale:
        r["cats"] = sw.get(r["sale"])
    for r in by_branch:
        r["cats"] = bw.get(r["branch"])
    by_hour = db.rows(f"""SELECT CAST(substr(i.purchase_date,12,2) AS INTEGER) h, COUNT(*) n FROM invoices i {joini}
        WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1 ORDER BY 1""", (f, t) + sp)
    by_dow = db.rows(f"""SELECT CAST(strftime('%w', i.purchase_date) AS INTEGER) d, COUNT(*) n, COALESCE(SUM(COALESCE(i.net_total, i.total)),0) total FROM invoices i {joini}
        WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? {sf} GROUP BY 1 ORDER BY 1""", (f, t) + sp)
    unpaid_list = db.rows(f"""SELECT i.code, i.purchase_date, i.customer_name, i.sold_by_name, COALESCE(i.net_total,i.total) total, i.total_payment, COALESCE(i.net_total,i.total) - i.total_payment remain,
        CAST(julianday(?) - julianday(i.purchase_date) AS INTEGER) age_days
        FROM invoices i {joini} WHERE i.status=1 AND i.total_payment < COALESCE(i.net_total,i.total) - 1 {sf} ORDER BY remain DESC LIMIT 200""", (now_vn,) + tuple(sp))
    base_data = None
    try:
        from . import base as base_wf
        base_data = base_wf.journey(f, t, sf, sp)
    except Exception:  # noqa: BLE001 — Base lỗi thì trang vẫn hiện phần KiotViet
        import logging
        logging.getLogger("base").exception("base journey failed")
    return {"base": base_data, "orders": orders, "invoices": invs, "delivery": delivery, "stuck": stuck,
            "inv_funnel": inv_funnel, "inv_by_sale": inv_by_sale, "by_branch": by_branch, "by_hour": by_hour, "by_dow": by_dow, "unpaid_list": unpaid_list,
            "lead_hours": round(lead["hours"], 1) if lead and lead["hours"] is not None else None, "lead_n": lead["n"] if lead else 0,
            "funnel": {"total": funnel_total, "done": done, "cancelled": cancel, "pending": funnel_total - done - cancel,
                       "completion_rate": round(done / funnel_total * 100, 1) if funnel_total else None},
            "by_sale": by_sale, "channels": channels}


# ---------------------------------------------------------------------------
# 6. Sinh nhật
# ---------------------------------------------------------------------------
def birthdays(days_ahead=30, sale=None):
    sf, sp = _sale_filter(sale)
    today = work.today()
    sql = f"""SELECT c.id, c.code, c.name, c.contact_number, c.birth_date, c.gender, {sale_expr()} AS sale,
        (SELECT MAX(purchase_date) FROM invoices i WHERE i.customer_id=c.id AND {INV_OK}) last_purchase,
        (SELECT COALESCE(SUM(total),0) FROM invoices i WHERE i.customer_id=c.id AND {INV_OK}) lifetime_revenue
        FROM customers c WHERE c.is_active=1 AND c.birth_date IS NOT NULL AND c.birth_date <> '' AND substr(c.birth_date,1,4) > '1900' {sf}"""
    out = []
    for r in db.rows(sql, sp):
        try:
            bd = datetime.fromisoformat(r["birth_date"][:10]).date()
        except Exception:
            continue
        nxt = bd.replace(year=today.year) if not (bd.month == 2 and bd.day == 29) else date(today.year, 2, 28)
        if nxt < today:
            nxt = nxt.replace(year=today.year + 1)
        delta = (nxt - today).days
        if delta <= days_ahead:
            r["days_until"] = delta
            r["next_birthday"] = nxt.isoformat()
            r["age"] = nxt.year - bd.year
            r["birthday_ddmm"] = bd.strftime("%d/%m")
            out.append(r)
    out.sort(key=lambda r: (r["days_until"], r["name"] or ""))
    return out


# ---------------------------------------------------------------------------
def customer_detail(cid):
    c = db.one(f"SELECT c.*, {sale_expr()} AS sale FROM customers c WHERE id=?", (cid,))
    if not c:
        return None
    c.pop("raw", None)
    invs = db.rows("SELECT id, code, purchase_date, sold_by_name, COALESCE(net_total,total) total, status_value, delivery_status_value, branch_name FROM invoices WHERE customer_id=? ORDER BY purchase_date DESC LIMIT 100", (cid,))
    items = db.rows(f"""SELECT d.product_name, SUM(d.quantity) qty, SUM(d.sub_total) rev, MAX(i.purchase_date) last_d FROM invoice_details d
        JOIN invoices i ON i.id=d.invoice_id WHERE i.customer_id=? AND {INV_OK} GROUP BY d.product_id ORDER BY rev DESC LIMIT 50""", (cid,))
    monthly = db.rows(f"SELECT substr(purchase_date,1,7) ym, SUM(COALESCE(net_total,total)) rev, COUNT(*) n FROM invoices i WHERE customer_id=? AND {INV_OK} GROUP BY 1 ORDER BY 1 DESC LIMIT 24", (cid,))
    ret = {r["ym"]: r["v"] for r in db.rows(
        "SELECT substr(return_date,1,7) ym, SUM(total) v FROM returns WHERE customer_id=? GROUP BY 1", (cid,))}
    for m in monthly:
        m["returned"] = ret.get(m["ym"], 0)
    notes = db.rows("SELECT * FROM notes WHERE customer_id=? ORDER BY created DESC", (cid,))
    return {"customer": c, "invoices": invs, "items": items, "monthly": monthly[::-1], "notes": notes}


def search_customers(q, sale=None, limit=50, full=True):
    """Tìm khách đang hoạt động theo tên / mã / SĐT trong phạm vi sale. full=False (người chỉ có trang chọn khách — main.c_search):
    dòng rút gọn mã số, mã, tên, sale; không SĐT, doanh số, công nợ, nhóm; không tìm theo SĐT; xếp theo tên (không lộ thứ hạng doanh số)."""
    sf, sp = _sale_filter(sale)
    like = f"%{q}%"
    if not full:
        return db.rows(f"""SELECT c.id, c.code, c.name, {sale_expr()} sale FROM customers c
            WHERE c.is_active=1 AND (c.name LIKE ? OR c.code LIKE ?) {sf} ORDER BY c.name COLLATE NOCASE, c.code LIMIT ?""",
                       (like, like) + sp + (limit,))
    return db.rows(f"""SELECT c.id, c.code, c.name, c.contact_number, {sale_expr()} sale, c.total_revenue, c.debt, c.groups
        FROM customers c WHERE c.is_active=1 AND (c.name LIKE ? OR c.code LIKE ? OR c.contact_number LIKE ?) {sf} ORDER BY c.total_revenue DESC LIMIT ?""",
                   (like, like, like) + sp + (limit,))


# ---------------------------------------------------------------------------
# BẢNG DOANH SỐ (mô phỏng bảng Excel của cửa hàng)
# ---------------------------------------------------------------------------
CAT_KEYS = [("normal", "Hàng thông thường"), ("excl_new", "Hàng hoá độc quyền mới"),
            ("excl_old", "Hàng hoá độc quyền cũ"), ("slow", "Hàng tồn lâu - cận date")]
DEFAULT_CAT_MAP = {
    "ĐỘC QUYỀN MỚI": "excl_new",
    "ĐỘC QUYỀN CŨ": "excl_old", "Độc Quyền": "excl_old",
    "HÀNG TỒN LÂU": "slow", "HÀNG CẬN DATE": "slow",
}


def cat_map():
    """Ánh xạ nhãn hiệu KiotViet -> cột nhóm hàng trong báo cáo (sửa được trong Cài đặt)."""
    import json
    raw = db.get_meta("cat_map")
    if raw:
        try:
            return json.loads(raw)
        except Exception:
            pass
    return dict(DEFAULT_CAT_MAP)


def trade_marks():
    """Danh sách nhãn hiệu đang có kèm doanh số 12 tháng, để cấu hình ánh xạ."""
    rows = db.rows(f"""SELECT COALESCE(p.trade_mark,'') tm, SUM(d.sub_total) rev, COUNT(DISTINCT p.id) n
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id LEFT JOIN products p ON p.id=d.product_id
        WHERE {INV_OK} AND i.purchase_date >= date('now','-365 days') GROUP BY 1 ORDER BY 2 DESC""")
    m = cat_map()
    for r in rows:
        r["cat"] = m.get(r["tm"], "normal")
    return rows


CUST_EXPR = "COALESCE(NULLIF(c.sale_manual,''), NULLIF(c.sale_name,''), '(Chưa gán)')"
INV_EXPR = "COALESCE(NULLIF(i.sold_by_name,''),'(Không rõ)')"


SPLIT_SALES_DEFAULT = ["Kế toán bán hàng"]


def split_sales():
    """Tên sale dùng chung cho nhiều người (vd "Kế toán bán hàng" = KT Hạnh + KT Hoàn): trên bảng doanh số,
    khách của các tên này tính cho đúng người xuất hoá đơn chứ không gộp vào tên chung. Đổi ở meta split_sales (JSON)."""
    import json
    try:
        v = json.loads(db.get_meta("split_sales") or "null")
    except ValueError:
        v = None
    return [str(x) for x in v] if isinstance(v, list) else list(SPLIT_SALES_DEFAULT)


def seller_rules():
    """Đơn do những người bán này lên thì tính doanh số cho chính họ, không cho sale phụ trách khách.
    meta seller_rules (JSON): [{"seller": tên người bán trên hoá đơn, "sales": [chỉ khách của các sale này; rỗng = mọi khách]}]."""
    import json
    try:
        v = json.loads(db.get_meta("seller_rules") or "[]")
    except ValueError:
        return []
    return [{"seller": str(x.get("seller") or "").strip(), "sales": [str(s) for s in (x.get("sales") or []) if str(s).strip()]}
            for x in v if isinstance(x, dict) and str(x.get("seller") or "").strip()]


def _q(names):
    return ",".join("'" + str(x).replace("'", "''") + "'" for x in names)


def cust_expr(alias="i"):
    """Sale phụ trách khách; riêng khách của tên sale dùng chung thì lấy người bán trên hoá đơn (alias) nếu có;
    đơn do người bán trong seller_rules lên thì tính cho người bán đó."""
    conds = []
    sp = split_sales()
    if sp:
        conds.append(f"({CUST_EXPR} IN ({_q(sp)}) AND COALESCE(TRIM({alias}.sold_by_name),'') <> '')")
    for r in seller_rules():
        c = f"TRIM(COALESCE({alias}.sold_by_name,'')) = {_q([r['seller']])}"
        if r["sales"]:
            c += f" AND {CUST_EXPR} IN ({_q(r['sales'])})"
        conds.append(f"({c})")
    if not conds:
        return CUST_EXPR
    return f"(CASE WHEN {' OR '.join(conds)} THEN {inv_seller(alias)} ELSE {CUST_EXPR} END)"


def _seller_expr(basis, boss=False):
    """basis: customer | invoice | accounting (giống cách kế toán đang tính tay).
    Chế độ 'accounting': khách sale tính theo người bán trên hoá đơn,
    khách sếp tính theo sale phụ trách khách (như BẢNG 1 + BẢNG 2 của kế toán)."""
    if basis == "accounting":
        return cust_expr() if boss else inv_seller()
    if basis == "invoice":
        return inv_seller()
    return cust_expr()


DEFAULT_ALLOC = {"normal": 35, "excl_new": 20, "excl_old": 30, "slow": 10, "new_customer": 5}


def kpi_alloc():
    """Phân bổ chỉ tiêu theo nhóm hàng (%). Theo quy trình: 35/20/30/10 + khách mới 5%."""
    import json
    raw = db.get_meta("kpi_alloc")
    if raw:
        try:
            return {**DEFAULT_ALLOC, **json.loads(raw)}
        except Exception:
            pass
    return dict(DEFAULT_ALLOC)


def _weeks(from_d, to_d, n=4):
    """Chia khoảng ngày đã chọn thành tối đa 4 cột tuần.

    Bảng của kế toán cắt tuần theo chủ nhật, và mốc đổi theo từng tháng
    (T9: 01-06, T10: 01-05, T11: 01-08), nên không thể cố định theo ngày
    trong tháng. Ở đây tuần kết thúc vào chủ nhật; tuần đầu có thể ngắn,
    tuần cuối gom hết phần còn lại của khoảng đã chọn.
    """
    f = datetime.fromisoformat(from_d).date()
    t = datetime.fromisoformat(to_d).date()
    if t < f:
        return []
    cuts, a = [], f
    while a <= t and len(cuts) < n - 1:
        b = a + timedelta(days=(6 - a.weekday()) % 7)   # chủ nhật của tuần chứa a
        if (b - a).days < 2 and a == f:                 # tuần đầu quá ngắn thì gộp sang tuần sau
            b = b + timedelta(days=7)
        b = min(b, t)
        cuts.append((a, b))
        a = b + timedelta(days=1)
    if a <= t:
        cuts.append((a, t))
    return [{"week": i, "from": a.isoformat(), "to": b.isoformat(),
             "label": f"TUẦN {i} ({a.day:02d} - {b.day:02d})"}
            for i, (a, b) in enumerate(cuts, 1)]


def cancelled_invoices(from_d, to_d, limit=500):
    """Hoá đơn bị huỷ trong kỳ. CRM không tính vào doanh số; bảng gõ tay thì
    hay còn sót nếu hoá đơn bị huỷ sau khi đã điền số."""
    f, t, _, _ = _period(from_d, to_d)
    return db.rows("""SELECT i.code, substr(i.purchase_date,1,10) d, i.sold_by_name sale,
        COALESCE(c.name,'') customer, COALESCE(c.is_boss,0) is_boss,
        COALESCE(i.net_total, i.total) total
        FROM invoices i LEFT JOIN customers c ON c.id=i.customer_id
        WHERE i.status = 2 AND i.purchase_date BETWEEN ? AND ?
        ORDER BY total DESC LIMIT ?""", (f, t, limit))


NEW_IDLE_DAYS = 180       # khách nghỉ quá 6 tháng, giao cho sale mới và sale đó bán được → tính là khách mới của sale đó


def new_months_cte():
    """CTE `fb(customer_id, m)`: các tháng khách được tính là KHÁCH MỚI — tháng mua lần đầu, hoặc tháng khách quay lại sau hơn
    NEW_IDLE_DAYS ngày không mua và người bán khác người bán đơn trước (giao cho sale mới). Người bán theo hoá đơn (đã gộp / bỏ tên)."""
    sl = inv_seller("i")
    return f"""WITH seq AS (SELECT i.customer_id cid, i.purchase_date d, {sl} s,
            LAG(i.purchase_date) OVER w pd, LAG({sl}) OVER w ps
            FROM invoices i WHERE {INV_OK} WINDOW w AS (PARTITION BY i.customer_id ORDER BY i.purchase_date, i.id)),
        fb AS (SELECT DISTINCT cid customer_id, substr(d,1,7) m FROM seq WHERE pd IS NULL
            OR (julianday(substr(d,1,10)) - julianday(substr(pd,1,10)) > {NEW_IDLE_DAYS} AND s <> ps))"""


def new_customer_rev(sx, f, t):
    """Doanh số bán cho khách mới theo người chịu trách nhiệm `sx`: trong tháng khách được tính là khách mới (mua lần đầu, hoặc
    nghỉ quá 6 tháng rồi sale mới bán lại) thì MỌI hoá đơn của khách trong cả tháng đó là doanh số khách mới — xét theo tháng của
    từng hoá đơn nên xem tuần / vài ngày / cả quý đều đúng. Chỉ khách sale (khách sếp tính riêng), như cột "HÀNG HÓA BÁN CHO KHÁCH MỚI"."""
    return {r["s"]: r["rev"] or 0 for r in db.rows(f"""{new_months_cte()}
        SELECT {sx} s, SUM(COALESCE(i.net_total, i.total)) rev FROM invoices i
        LEFT JOIN customers c ON c.id=i.customer_id JOIN fb ON fb.customer_id=i.customer_id AND fb.m = substr(i.purchase_date,1,7)
        WHERE {INV_OK} AND COALESCE(c.is_boss,0)=0 AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (f, t))}


def _board_exprs(basis):
    """Người chịu trách nhiệm trên Bảng doanh số: (khách sale, khách sếp, phiếu trả khách sale, phiếu trả khách sếp)."""
    sx = _seller_expr(basis)
    bx = _seller_expr(basis, boss=True)
    # người chịu trách nhiệm của phiếu trả: theo khách, hoặc theo người bán hoá đơn gốc
    # hàng trả của khách sale phải quy theo đúng trục với doanh số khách sale
    rx = (inv_seller("oi", "(Trả hàng cũ)")
          if basis in ("invoice", "accounting") else cust_expr("oi"))
    # hàng trả của khách sếp quy theo trục của khách sếp
    brx0 = (inv_seller("oi", "(Trả hàng cũ)") if basis == "invoice" else cust_expr("oi"))
    return sx, bx, rx, brx0


def board_totals(f, t, basis="customer"):
    """Doanh số và hàng trả của Bảng doanh số theo người chịu trách nhiệm (f, t: mốc SQL, t gồm giờ 23:59:59) → (totals, rets):
    totals[tên] = {rev_sale, rev_boss, invoices, customers, gross}; rets[tên] = {ret_sale, ret_boss, ret_n, ret_total}.
    Cột TỔNG = rev_sale + rev_boss − ret_boss (hàng trả chỉ trừ ở khách sếp). Dùng chung cho sales_board và KPI doanh số
    (kpi_actuals) để hai nơi luôn ra cùng một số."""
    sx, bx, rx, brx0 = _board_exprs(basis)
    totals = {}
    for r in db.rows(f"""SELECT {sx} s, SUM(COALESCE(i.net_total, i.total)) rev_sale, COUNT(*) invoices, COUNT(DISTINCT i.customer_id) customers
        FROM invoices i LEFT JOIN customers c ON c.id=i.customer_id
        WHERE {INV_OK} AND COALESCE(c.is_boss,0)=0 AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (f, t)):
        totals[r["s"]] = {"rev_sale": r["rev_sale"] or 0, "rev_boss": 0,
                          "invoices": r["invoices"], "customers": r["customers"]}
    for r in db.rows(f"""SELECT {bx} s, SUM(COALESCE(i.net_total, i.total)) rev_boss, COUNT(*) invoices
        FROM invoices i JOIN customers c ON c.id=i.customer_id
        WHERE {INV_OK} AND COALESCE(c.is_boss,0)=1
          AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (f, t)):
        d0 = totals.setdefault(r["s"], {"rev_sale": 0, "rev_boss": 0, "invoices": 0, "customers": 0})
        d0["rev_boss"] = r["rev_boss"] or 0
        d0["invoices"] += r["invoices"]
    for v in totals.values():
        v["gross"] = v["rev_sale"] + v["rev_boss"]

    # hàng trả trong kỳ: chỉ trừ khỏi doanh số khách sếp; khách sale để gộp
    rets = {}
    for r in db.rows(f"""SELECT {rx} s, SUM(r.total) ret_sale, COUNT(*) ret_n
        FROM returns r LEFT JOIN customers c ON c.id=r.customer_id
        LEFT JOIN invoices oi ON oi.id=r.invoice_id
        WHERE COALESCE(c.is_boss,0)=0 AND r.return_date BETWEEN ? AND ? GROUP BY 1""", (f, t)):
        rets[r["s"]] = {"ret_sale": r["ret_sale"] or 0, "ret_boss": 0, "ret_n": r["ret_n"]}
    for r in db.rows(f"""SELECT {brx0} s, SUM(r.total) ret_boss, COUNT(*) ret_n
        FROM returns r JOIN customers c ON c.id=r.customer_id
        LEFT JOIN invoices oi ON oi.id=r.invoice_id
        WHERE COALESCE(c.is_boss,0)=1
          AND r.return_date BETWEEN ? AND ? GROUP BY 1""", (f, t)):
        d0 = rets.setdefault(r["s"], {"ret_sale": 0, "ret_boss": 0, "ret_n": 0})
        d0["ret_boss"] = r["ret_boss"] or 0
        d0["ret_n"] += r["ret_n"]
    for v in rets.values():
        v["ret_total"] = v["ret_sale"] + v["ret_boss"]
    return totals, rets


def sales_board(from_d, to_d, basis="customer", ym=None, weekly=False):
    """Bảng doanh số: theo sale/team, tách khách sếp, tách nhóm hàng, so chỉ tiêu.

    Hàng trả chỉ trừ khỏi doanh số khách sếp; doanh số khách sale để gộp, đúng
    cách kế toán lên sheet "BẢNG TỔNG DOANH SỐ KHÁCH SẾP KHÁCH SALE".
    """
    f, t, pf, pt = _period(from_d, to_d)
    ym = ym or from_d[:7]
    sx, bx, _, brx0 = _board_exprs(basis)
    cm = cat_map()
    totals, rets = board_totals(f, t, basis)

    # hoá đơn đã huỷ: không tính vào doanh số, nhưng phải hiện ra để đối chiếu
    # với bảng kế toán gõ tay (hoá đơn huỷ sau khi gõ là nguồn lệch thường gặp)
    canc = {}
    for r in db.rows(f"""SELECT {sx} s, COUNT(*) n, SUM(COALESCE(i.net_total, i.total)) v
        FROM invoices i LEFT JOIN customers c ON c.id=i.customer_id
        WHERE i.status = 2 AND COALESCE(c.is_boss,0)=0 AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (f, t)):
        canc[r["s"]] = {"cancelled": r["v"] or 0, "cancelled_n": r["n"]}
    for r in db.rows(f"""SELECT {bx} s, COUNT(*) n, SUM(COALESCE(i.net_total, i.total)) v
        FROM invoices i JOIN customers c ON c.id=i.customer_id
        WHERE i.status = 2 AND COALESCE(c.is_boss,0)=1 AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (f, t)):
        d0 = canc.setdefault(r["s"], {"cancelled": 0, "cancelled_n": 0})
        d0["cancelled"] += r["v"] or 0
        d0["cancelled_n"] += r["n"]

    prev = {}
    for r in db.rows(f"""SELECT {sx} s, SUM(COALESCE(i.net_total, i.total)) v FROM invoices i LEFT JOIN customers c ON c.id=i.customer_id
        WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (pf, pt)):
        prev[r["s"]] = r["v"] or 0
    for r in db.rows(f"""SELECT {brx0} s, SUM(r.total) v FROM returns r JOIN customers c ON c.id=r.customer_id
        LEFT JOIN invoices oi ON oi.id=r.invoice_id
        WHERE c.is_boss=1 AND r.return_date BETWEEN ? AND ? GROUP BY 1""", (pf, pt)):
        prev[r["s"]] = prev.get(r["s"], 0) - (r["v"] or 0)

    # nhóm hàng (chỉ trên khách sale) — tính gộp, không trừ hàng trả (theo cách kế toán lên bảng)
    cats = {}

    def addcat(sale, tm, amount):
        key = cm.get(tm or "", "normal")
        cats.setdefault(sale, {}).setdefault(key, 0)
        cats[sale][key] += amount

    for r in db.rows(f"""SELECT {sx} s, COALESCE(NULLIF(d.trade_mark,''), p.trade_mark, '') tm, SUM(d.sub_total) rev
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
        LEFT JOIN customers c ON c.id=i.customer_id LEFT JOIN products p ON p.id=d.product_id
        WHERE {INV_OK} AND COALESCE(c.is_boss,0)=0 AND i.purchase_date BETWEEN ? AND ? GROUP BY 1,2""", (f, t)):
        addcat(r["s"], r["tm"], r["rev"] or 0)
    newc = new_customer_rev(sx, f, t)

    targets = {r["sale"]: r for r in db.rows("SELECT * FROM kpi_targets WHERE ym=?", (ym,))}
    team_of = {r["sale"]: r["team"] for r in db.rows("SELECT sale, team FROM teams")}
    alloc = kpi_alloc()

    weeks = _weeks(from_d, to_d) if weekly else []
    wk = {}
    if weekly:
        for w in weeks:
            wf, wt = w["from"], w["to"] + " 23:59:59"
            for r in db.rows(f"""SELECT {sx} s, SUM(COALESCE(i.net_total, i.total)) v FROM invoices i LEFT JOIN customers c ON c.id=i.customer_id
                WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (wf, wt)):
                wk.setdefault(r["s"], {})[w["week"]] = r["v"] or 0
            for r in db.rows(f"""SELECT {brx0} s, SUM(r.total) v FROM returns r JOIN customers c ON c.id=r.customer_id
                LEFT JOIN invoices oi ON oi.id=r.invoice_id
                WHERE c.is_boss=1 AND r.return_date BETWEEN ? AND ? GROUP BY 1""", (wf, wt)):
                d0 = wk.setdefault(r["s"], {})
                d0[w["week"]] = d0.get(w["week"], 0) - (r["v"] or 0)

    out = []
    for s in set(totals) | set(targets) | set(rets):
        tt = totals.get(s) or {}
        rr = rets.get(s) or {}
        c = cats.get(s, {})
        tg = (targets.get(s) or {}).get("revenue_target") or 0
        rev_sale = tt.get("rev_sale") or 0
        rev_boss = (tt.get("rev_boss") or 0) - (rr.get("ret_boss") or 0)
        row = {"sale": s, "team": team_of.get(s) or "(Chưa xếp team)",
               "gross": tt.get("gross", 0) or 0, "returns": rr.get("ret_total", 0) or 0,
               "returns_n": rr.get("ret_n", 0) or 0,
               "rev_sale": rev_sale, "rev_boss": rev_boss, "total": rev_sale + rev_boss,
               "invoices": tt.get("invoices", 0) or 0, "customers": tt.get("customers", 0) or 0,
               "prev": prev.get(s, 0) or 0, "new_customer_rev": newc.get(s, 0) or 0, "target": tg,
               "cancelled": (canc.get(s) or {}).get("cancelled", 0),
               "cancelled_n": (canc.get(s) or {}).get("cancelled_n", 0)}
        for k, _ in CAT_KEYS:
            row[k] = c.get(k, 0)
            row[k + "_target"] = round(tg * alloc.get(k, 0) / 100)
            row[k + "_pct"] = round(row[k] / row[k + "_target"] * 100, 1) if row[k + "_target"] else None
        row["new_customer_target"] = round(tg * alloc.get("new_customer", 0) / 100)
        row["new_customer_pct"] = (round(row["new_customer_rev"] / row["new_customer_target"] * 100, 1)
                                   if row["new_customer_target"] else None)
        row["pct"] = round(row["total"] / tg * 100, 1) if tg else None
        row["status"] = None if tg == 0 else ("ĐẠT" if row["total"] >= tg else "K ĐẠT")
        row["growth"] = _growth(row["total"], row["prev"])
        if weekly:
            row["weeks"] = [wk.get(s, {}).get(w["week"], 0) for w in weeks]
        if row["gross"] or row["returns"] or row["cancelled"] or tg:
            out.append(row)
    out.sort(key=lambda r: (r["team"], -r["total"]))

    SUMK = ["target", "rev_sale", "rev_boss", "total", "prev", "new_customer_rev", "gross", "returns",
            "cancelled", "cancelled_n", "new_customer_target"] + [k for k, _ in CAT_KEYS] + [k + "_target" for k, _ in CAT_KEYS]
    teams = {}
    for r in out:
        g = teams.setdefault(r["team"], {"team": r["team"], **{k: 0 for k in SUMK},
                                         "weeks": [0] * len(weeks)})
        for k in SUMK:
            g[k] += r[k]
        if weekly:
            g["weeks"] = [a + b for a, b in zip(g["weeks"], r["weeks"])]
    for g in teams.values():
        g["pct"] = round(g["total"] / g["target"] * 100, 1) if g["target"] else None
        g["status"] = None if not g["target"] else ("ĐẠT" if g["total"] >= g["target"] else "K ĐẠT")
        for k, _ in CAT_KEYS:
            g[k + "_pct"] = round(g[k] / g[k + "_target"] * 100, 1) if g[k + "_target"] else None
        g["new_customer_pct"] = (round(g["new_customer_rev"] / g["new_customer_target"] * 100, 1)
                                 if g["new_customer_target"] else None)
    return {"basis": basis, "ym": ym, "from": from_d, "to": to_d, "rows": out,
            "teams": sorted([g for g in teams.values() if g["total"] or g["target"] or g["returns"]],
                            key=lambda g: -g["total"]), "cats": CAT_KEYS,
            "alloc": alloc, "weeks": weeks}


# ---------------------------------------------------------------------------
# KPI sale từ tháng kpi_close.DEF_FROM (01/2027): Doanh số = cột TỔNG Bảng doanh số; KH mới = khách mua lần đầu (hoá đơn > 0đ đầu
# tiên); KH có mua = khách có hoá đơn > 0đ trong kỳ — tính cho đúng người được tính doanh số (report_basis). Tháng trước mốc vẫn
# tính như cũ (customers_by_sale, extras.kpi_report). Khách theo sale / Chia khách không đổi.
# ---------------------------------------------------------------------------
POS = "COALESCE(i.net_total, i.total) > 0"     # hoá đơn có tiền hàng > 0đ (net_total = Σ dòng hàng): đơn quà 0đ không tính là mua


def history_start():
    """Ngày CRM bắt đầu có lịch sử hoá đơn hoàn thành liền mạch (đồng bộ lùi SYNC_HISTORY_DAYS ngày) — "mua lần đầu" chỉ chứng minh
    được từ ngày này. = hoá đơn sớm nhất của tháng đầu tiên có số hoá đơn ≥ 1/5 trung vị các tháng: vài hoá đơn cũ hơn lọt về
    (KiotViet sửa / thu nợ đơn cũ thì đơn đó được đồng bộ lại) không kéo mốc lùi về trước."""
    ms = db.rows(f"""SELECT substr(i.purchase_date,1,7) m, COUNT(*) n, MIN(i.purchase_date) d FROM invoices i
                     WHERE {INV_OK} AND COALESCE(i.purchase_date,'')<>'' GROUP BY 1 ORDER BY 1""")
    if not ms:
        return ""
    med = sorted(r["n"] for r in ms)[len(ms) // 2]
    return next(((r["d"] or "")[:10] for r in ms if r["n"] * 5 >= med), "")


def first_buys(basis="customer", from_d=None, to_d=None):
    """KH mới của KPI sale: [(ngày, người được tính)], mỗi khách một dòng — ngày của hoá đơn hoàn thành > 0đ đầu tiên của khách trong
    lịch sử CRM, tính cho người được tính doanh số của chính hoá đơn đó (như Bảng doanh số, theo basis).
    Đơn quà 0đ trước đó không chặn; thẻ tạo mà chưa mua không tính; khách sếp không tính; thẻ khách tạo trước ngày CRM có lịch sử
    hoá đơn (history_start) không chứng minh được là mua lần đầu nên không tính.
    Có from_d / to_d: chỉ khách mua lần đầu trong kỳ (nhanh cho một tháng); không có: cả lịch sử — tính một lần rồi đếm cho nhiều kỳ
    (kpi_actuals(..., fb=first_buys(basis)))."""
    hs = history_start()
    if not hs:
        return []
    cand, p = "", ()
    if from_d:
        f, t, _, _ = _period(from_d, to_d or from_d)
        cand = """AND i.customer_id IN (SELECT j.customer_id FROM invoices j WHERE j.status=1 AND COALESCE(j.net_total, j.total) > 0
                  AND j.purchase_date BETWEEN ? AND ?)"""
        p = (f, t)
    rows = db.rows(f"""WITH fp AS (SELECT i.id iid, ROW_NUMBER() OVER (PARTITION BY i.customer_id ORDER BY i.purchase_date, i.id) rn
            FROM invoices i WHERE {INV_OK} AND {POS} AND i.customer_id IS NOT NULL {cand})
        SELECT substr(i.purchase_date,1,10) d, {_seller_expr(basis)} s FROM fp JOIN invoices i ON i.id=fp.iid JOIN customers c ON c.id=i.customer_id
        WHERE fp.rn=1 AND COALESCE(c.is_boss,0)=0 AND substr(COALESCE(c.created_date,''),1,10) >= ?""", p + (hs,))
    if from_d:
        rows = [r for r in rows if f[:10] <= r["d"] <= t[:10]]
    return [(r["d"], r["s"]) for r in rows]


def buyers(from_d, to_d, basis="customer"):
    """KH có mua của KPI sale: {người được tính: số khách có hoá đơn hoàn thành > 0đ trong kỳ} — khách sale theo người được tính
    doanh số (như Bảng doanh số, theo basis), khách sếp theo sale phụ trách; khách mua của hai người thì tính cho cả hai; khách lẻ
    (không có thẻ khách) không tính; đơn quà 0đ không tính."""
    f, t, _, _ = _period(from_d, to_d)
    return {r["s"]: r["n"] for r in db.rows(f"""SELECT s, COUNT(DISTINCT cid) n FROM (
        SELECT {_seller_expr(basis)} s, i.customer_id cid FROM invoices i JOIN customers c ON c.id=i.customer_id
         WHERE {INV_OK} AND COALESCE(c.is_boss,0)=0 AND {POS} AND i.purchase_date BETWEEN ? AND ?
        UNION ALL
        SELECT {_seller_expr(basis, boss=True)} s, i.customer_id cid FROM invoices i JOIN customers c ON c.id=i.customer_id
         WHERE {INV_OK} AND COALESCE(c.is_boss,0)=1 AND {POS} AND i.purchase_date BETWEEN ? AND ?) GROUP BY s""", (f, t, f, t))}


def kpi_actuals(from_d, to_d, basis=None, fb=None):
    """Số thực đạt KPI sale từ 01/2027 trong kỳ from_d – to_d (YYYY-MM-DD): {tên: {revenue, buying_customers, new_customers,
    invoices}}, gồm cả tên không phải tài khoản sale (VD người bán "Kế toán bán hàng", "(Không rõ)", "(Chưa gán)").
    * revenue = cột TỔNG Bảng doanh số = khách sale + khách sếp − hàng trả khách sếp (board_totals), gồm khách lẻ và thẻ đã khoá;
    * buying_customers = buyers(); new_customers = số khách mua lần đầu trong kỳ (first_buys; fb = first_buys(basis) tính sẵn khi
      đếm nhiều kỳ, phải cùng basis); invoices = số hoá đơn hoàn thành như Bảng doanh số.
    basis: cách tính doanh số (customer | invoice | accounting), mặc định report_basis (chưa đặt = customer, như trang Bảng doanh số)."""
    basis = basis or db.get_meta("report_basis") or "customer"
    f, t, _, _ = _period(from_d, to_d)
    totals, rets = board_totals(f, t, basis)
    out = {}

    def row(s):
        return out.setdefault(s, {"revenue": 0, "buying_customers": 0, "new_customers": 0, "invoices": 0})
    for s in set(totals) | {s for s, v in rets.items() if v["ret_boss"]}:
        tt, rr = totals.get(s) or {}, rets.get(s) or {}
        rev_sale = tt.get("rev_sale") or 0
        rev_boss = (tt.get("rev_boss") or 0) - (rr.get("ret_boss") or 0)       # đúng thứ tự cộng như cột TỔNG của sales_board
        r = row(s)
        r["revenue"], r["invoices"] = rev_sale + rev_boss, tt.get("invoices", 0) or 0
    for s, n in buyers(from_d, to_d, basis).items():
        row(s)["buying_customers"] = n
    a, b = f[:10], t[:10]
    for d, s in (first_buys(basis, from_d, to_d) if fb is None else fb):
        if a <= d <= b:
            row(s)["new_customers"] += 1
    return out


def kpi_cats(from_d, to_d, basis="customer"):
    """Tỷ trọng nhóm hàng của doanh số KPI từ 01/2027 (rê chuột ở tab Doanh số & chỉ tiêu), cùng người được tính với kpi_actuals."""
    f, t, _, _ = _period(from_d, to_d)
    g = f"(CASE WHEN COALESCE(c.is_boss,0)=1 THEN {_seller_expr(basis, boss=True)} ELSE {_seller_expr(basis)} END)"
    return cat_weights(g, f, t, "LEFT JOIN customers c ON c.id=i.customer_id")


# ---------------------------------------------------------------------------
# CÔNG NỢ & TUỔI NỢ
# ---------------------------------------------------------------------------
def debt_term():
    """Số ngày cho nợ trước khi coi là quá hạn (30/60/90, đặt ở trang Công nợ)."""
    try:
        v = int(db.get_meta("debt_term_days") or 30)
    except ValueError:
        v = 30
    return v if v in (30, 60, 90) else 30


def _month_range(ym=None):
    """(ngày đầu tháng, ngày đầu tháng sau, 'YYYY-MM') — mặc định tháng hiện tại (giờ VN)."""
    today = work.today()
    try:
        y, m = (int(x) for x in (ym or "").split("-"))
        first = date(y, m, 1)
    except (ValueError, TypeError):
        first = today.replace(day=1)
    if first > today:
        first = today.replace(day=1)
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first.isoformat(), nxt.isoformat(), first.strftime("%Y-%m")


def debt_months():
    """Các tháng xem được biến động công nợ: từ tháng đầu tiên có đủ phiếu thu trong CRM tới nay."""
    lo = (db.one("SELECT MIN(trans_date) d FROM cashflow") or {}).get("d")
    today = work.today()
    out, cur = [], today.replace(day=1)
    lo_m = (date.fromisoformat(lo[:10]).replace(day=1) + timedelta(days=32)).replace(day=1) if lo else cur
    while cur >= lo_m and len(out) < 12:
        out.append(cur.strftime("%Y-%m"))
        cur = (cur - timedelta(days=1)).replace(day=1)
    return out or [today.strftime("%Y-%m")]


DEBT_SOON = 7                                    # "Sắp đến hạn": phần nợ chưa quá hạn đến hạn trong 7 ngày tới (kể cả hôm nay)
PREPAID_MAX = 2000                               # số dòng khách trả trước tối đa trả về (chip "Trả trước" trang Công nợ)


def debt_aging(sale=None, ym=None, cid=None):
    """Công nợ từng khách: tuổi nợ, hạn nợ, quá hạn và biến động trong tháng.

    * Tuổi nợ: KiotViet chỉ cho biết tổng nợ hiện tại của khách, không cho biết hoá đơn nào còn nợ.
      Coi tiền khách trả là trả cho hoá đơn cũ trước, nên phần còn nợ nằm ở các hoá đơn mới nhất:
      đi ngược từ hoá đơn mới về cũ cho tới khi đủ số nợ. "Ngày nợ" là ngày của hoá đơn cũ nhất còn nợ.
    * Hạn nợ: số ngày được nợ, riêng từng khách (bảng debt_terms) hoặc hạn chung. Quá hạn = phần nợ nằm ở
      các hoá đơn đã quá số ngày đó; số ngày quá hạn tính theo hoá đơn cũ nhất còn nợ.
    * Trong tháng: nợ cuối = nợ đầu + mua − trả hàng − đã thanh toán. Đã kiểm với KiotViet: nợ hiện tại
      = tổng hoá đơn hoàn thành − trả hàng − phiếu thu của khách, nên nợ đầu tháng tính lùi từ nợ hiện tại.
    * Chia nợ theo số ngày quá hạn (cùng cách với khối tỉ lệ / Tổng quan, _debt_by_month), tính tới hôm nay trên nợ hiện tại:
      late = tuổi HĐ − hạn nợ của khách; ≤ 0 → ok (trong hạn), ≤ 30 → o30, ≤ 90 → o90, còn lại o90p; nợ có từ trước dữ liệu CRM
      (older, số tiền older_amt) vào o90p. ok + o30 + o90 + o90p = nợ (khách đang nợ); o30 + o90 + o90p = overdue.
      due_soon = phần chưa quá hạn sẽ đến hạn trong DEBT_SOON ngày (−7 ≤ late ≤ 0; late = 0 là đến hạn hôm nay);
      next_due = ngày đến hạn gần nhất của phần chưa quá hạn (None khi đã quá hạn hết / hết nợ).
      Các số b0…b3 (tuổi theo ngày HĐ) giữ nguyên cho Excel / Google Sheet.
    * prepaid_rows: khách đang trả trước (nợ < 0, cùng điều kiện ô prepaid), không có SĐT, tối đa PREPAID_MAX dòng.
    * cid: chỉ tính một khách (cửa sổ chi tiết khách — debt_detail) — mọi câu SQL lọc theo khách đó, số ra giống hệt dòng của khách
      khi tính cả công ty.
    """
    sf, sp = _sale_filter(sale)
    if cid is not None:                          # một khách: mọi câu SQL lọc theo khách đó
        sf, sp = sf + " AND c.id = ?", tuple(sp) + (cid,)
    one = lambda col: (f" AND {col} = ?", (cid,)) if cid is not None else ("", ())     # noqa: E731
    today = work.today()                         # tuổi nợ theo ngày VN (máy chủ chạy UTC: 0h–7h giờ VN vẫn là hôm qua)
    term = debt_term()
    m0, m1, ym = _month_range(ym)

    def by_cust(sql, params):
        return {r["cid"]: r for r in db.rows(sql, params)}

    def moves(since, until=None):
        """Mua / trả hàng / đã trả của từng khách trong [since, until)."""
        hi, hp = (" AND {col} < ?", (until,)) if until else ("", ())
        (ci, cp), (cc, _) = one("customer_id"), one("partner_id")
        inv = by_cust(f"SELECT customer_id cid, SUM(total) v FROM invoices i WHERE {INV_OK} AND purchase_date >= ?"
                      + hi.format(col="purchase_date") + ci + " GROUP BY 1", (since,) + hp + cp)
        ret = by_cust(f"SELECT customer_id cid, SUM(total) v FROM returns WHERE {RET_OK} AND return_date >= ?"
                      + hi.format(col="return_date") + ci + " GROUP BY 1", (since,) + hp + cp)
        pay = by_cust("SELECT partner_id cid, SUM(amount) v, MAX(trans_date) last FROM cashflow WHERE status=0 AND trans_date >= ?"
                      + hi.format(col="trans_date") + cc + " GROUP BY 1", (since,) + hp + cp)
        return inv, ret, pay

    inv_m, ret_m, pay_m = moves(m0, m1)            # trong tháng đang xem
    inv_a, ret_a, pay_a = moves(m1)                # sau tháng đang xem (để lùi về số nợ cuối tháng đó)
    lc, lp = one("partner_id")
    last_pay = by_cust(f"SELECT partner_id cid, MAX(trans_date) v FROM cashflow WHERE status=0 AND amount>0{lc} GROUP BY 1", lp)
    v = lambda d, cid: (d.get(cid) or {}).get("v") or 0
    active = set(inv_m) | set(ret_m) | set(pay_m) | set(inv_a) | set(ret_a) | set(pay_a)

    tc, tp = one("customer_id")
    terms = {r["customer_id"]: r for r in db.rows(f"SELECT customer_id, days, note, limit_amount FROM debt_terms WHERE 1=1{tc}", tp)}
    custs = []
    for c in db.rows(f"""SELECT c.id, c.code, c.name, c.contact_number, {sale_expr()} sale, COALESCE(c.debt,0) debt,
        COALESCE(c.is_boss,0) is_boss FROM customers c WHERE 1=1 {sf} ORDER BY c.debt DESC""", sp):
        xid = c["id"]                             # không đặt tên cid: trùng tham số cid
        if c["debt"] <= 0.5 and xid not in active:
            continue
        c["bought"], c["returned"], c["paid"] = v(inv_m, xid), v(ret_m, xid), v(pay_m, xid)
        c["closing"] = c["debt"] - v(inv_a, xid) + v(ret_a, xid) + v(pay_a, xid)
        c["opening"] = c["closing"] - c["bought"] + c["returned"] + c["paid"]
        for k in ("opening", "closing"):
            if abs(c[k]) < 0.5:
                c[k] = 0
        if c["debt"] <= 0.5 and c["opening"] <= 0.5 and c["closing"] <= 0.5:
            continue                                # mua và trả ngay, không phát sinh nợ
        custs.append(c)
    ids = [c["id"] for c in custs if c["debt"] > 0.5]
    invs = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in db.rows(f"""SELECT i.customer_id cid, i.code, substr(i.purchase_date,1,10) d, i.total FROM invoices i
            WHERE {INV_OK} AND i.total > 0 AND i.customer_id IN ({",".join("?" * len(part))})
            ORDER BY i.customer_id, i.purchase_date DESC""", tuple(part)):
            invs.setdefault(r["cid"], []).append(r)

    keys = ("b0", "b1", "b2", "b3")
    for c in custs:
        t = terms.get(c["id"])
        c["term"], c["term_custom"], c["term_note"] = (t["days"], True, t["note"] or "") if t and t["days"] is not None else (term, False, "")
        c["limit"] = (t["limit_amount"] or None) if t else None              # hạn mức tiền được nợ (nếu đặt)
        c.update(b0=0, b1=0, b2=0, b3=0, oldest_days=None, oldest_date=None, due_date=None, overdue=0, overdue_days=0,
                 older=False, open_invoices=[], last_pay=((last_pay.get(c["id"]) or {}).get("v") or "")[:10] or None,
                 ok=0, o30=0, o90=0, o90p=0, older_amt=0, due_soon=0, next_due=None)
        left = c["debt"]
        mine = invs.get(c["id"], [])
        c["last_purchase"] = mine[0]["d"] if mine else None
        c["days_since_last"] = (today - date.fromisoformat(mine[0]["d"])).days if mine else None
        for i in mine:
            if left <= 0.5:
                break
            take = min(left, i["total"])
            age = (today - date.fromisoformat(i["d"])).days
            late = age - c["term"]                   # số ngày quá hạn của HĐ (≤ 0: chưa tới hạn, 0 = đến hạn hôm nay)
            due = (date.fromisoformat(i["d"]) + timedelta(days=c["term"])).isoformat()
            c["b0" if age <= 30 else "b1" if age <= 60 else "b2" if age <= 90 else "b3"] += take
            c["ok" if late <= 0 else "o30" if late <= 30 else "o90" if late <= 90 else "o90p"] += take
            if age > c["term"]:
                c["overdue"] += take
            else:
                c["next_due"] = due                  # đi từ HĐ mới về cũ: dừng ở HĐ cũ nhất chưa quá hạn = hạn gần nhất
                if late >= -DEBT_SOON:
                    c["due_soon"] += take
            c["oldest_days"], c["oldest_date"] = age, i["d"]
            c["open_invoices"].append({"code": i["code"], "date": i["d"], "total": i["total"], "owed": take, "age": age,
                                       "due": due, "late": max(0, late)})
            left -= take
        if left > 0.5:                       # nợ có từ trước khoảng dữ liệu CRM đang giữ
            c["b3"] += left
            c["o90p"] += left
            c["overdue"] += left
            c["older"] = True
            c["older_amt"] = left
        if c["oldest_date"]:
            c["due_date"] = (date.fromisoformat(c["oldest_date"]) + timedelta(days=c["term"])).isoformat()
            c["overdue_days"] = max(0, c["oldest_days"] - c["term"]) if c["overdue"] > 0 else 0
        # nợ quá hạn mà đã lâu không mua nữa thì khả năng mất cao
        c["risk"] = bool(c["overdue"] > 0 and (c["days_since_last"] is None or c["days_since_last"] > 60))

    owing = [c for c in custs if c["debt"] > 0.5]
    by_sale = {}
    for c in custs:
        g = by_sale.setdefault(c["sale"], {"sale": c["sale"], "customers": 0, "debt": 0, "overdue": 0, "b0": 0, "b1": 0,
                                           "b2": 0, "b3": 0, "opening": 0, "bought": 0, "returned": 0, "paid": 0, "closing": 0})
        g["customers"] += 1 if c["debt"] > 0.5 else 0
        for k in ("overdue", "opening", "bought", "returned", "paid", "closing") + keys:
            g[k] += c[k]
        g["debt"] += max(c["debt"], 0)
    pre = db.one(f"SELECT COUNT(*) n, COALESCE(SUM(c.debt),0) v FROM customers c WHERE c.debt < 0 {sf}", sp)
    prepaid_rows = [dict(r, last_pay=((last_pay.get(r["id"]) or {}).get("v") or "")[:10] or None) for r in db.rows(
        f"""SELECT c.id, c.code, c.name, {sale_expr()} sale, c.debt FROM customers c WHERE c.debt < 0 {sf}
            ORDER BY c.debt, c.id LIMIT {PREPAID_MAX}""", sp)]        # không lấy SĐT
    tot = lambda k: sum(c[k] for c in custs)
    return {"term": term, "ym": ym, "months": debt_months(), "is_current": ym == today.strftime("%Y-%m"),
            "rows": custs, "by_sale": sorted(by_sale.values(), key=lambda g: -g["debt"]),
            "total": sum(c["debt"] for c in owing), "owing": len(owing), "overdue": sum(c["overdue"] for c in owing),
            "overdue_customers": sum(1 for c in owing if c["overdue"] > 0),
            "risk_customers": sum(1 for c in owing if c["risk"]),
            "buckets": {k: sum(c[k] for c in owing) for k in keys},
            "month": {"opening": tot("opening"), "bought": tot("bought"), "returned": tot("returned"), "paid": tot("paid"),
                      "closing": tot("closing"), "payers": sum(1 for c in custs if c["paid"] > 0)},
            "has_payments": bool(db.one("SELECT 1 x FROM cashflow LIMIT 1")),
            "prepaid": {"n": pre["n"], "v": -pre["v"]}, "prepaid_rows": prepaid_rows, "as_of": db.get_meta("last_sync")}


DEBT_BUCKETS = ("ok", "o30", "o90", "o90p")       # trong hạn · quá hạn tới 30 ngày · 31–90 ngày · trên 90 ngày


def _ym_prev(m):
    y, mo = int(m[:4]), int(m[5:])
    return f"{y - (mo == 1)}-{12 if mo == 1 else mo - 1:02d}"


def _ym_next_first(m):
    y, mo = int(m[:4]), int(m[5:])
    return f"{y + (mo == 12)}-{1 if mo == 12 else mo + 1:02d}-01"


def _debt_by_month(sf, sp, months):
    """Nợ cuối từng tháng trong `months` của từng khách, chia trong hạn / quá hạn như bảng công nợ (debt_aging):
    nợ nằm ở các hoá đơn mới nhất tính tới cuối tháng đó; quá hạn = hoá đơn đã quá hạn nợ của khách tính tới cuối tháng
    (tháng hiện tại: tới hôm nay). Nợ cuối tháng trước tính lùi từ nợ hiện tại: trừ mua, cộng trả hàng và đã thanh toán.
    Trả về (khách {id: dòng}, {(id, tháng): {"debt", "ok", "o30", "o90", "o90p", "late", "older"}})."""
    today = work.today()
    walk, m = [], today.strftime("%Y-%m")            # mọi tháng từ tháng hiện tại lùi về tháng đầu cần xem
    while m >= months[0]:
        walk.append(m)
        m = _ym_prev(m)
    since = months[0] + "-01"
    net = {}                                         # (khách, tháng) -> mua − trả hàng − đã thanh toán
    for sql, sign in ((f"SELECT customer_id cid, substr(purchase_date,1,7) m, SUM(total) v FROM invoices i WHERE {INV_OK} AND purchase_date >= ? GROUP BY 1,2", 1),
                      (f"SELECT customer_id cid, substr(return_date,1,7) m, SUM(total) v FROM returns WHERE {RET_OK} AND return_date >= ? GROUP BY 1,2", -1),
                      ("SELECT partner_id cid, substr(trans_date,1,7) m, SUM(amount) v FROM cashflow WHERE status=0 AND trans_date >= ? GROUP BY 1,2", -1)):
        for r in db.rows(sql, (since,)):
            net[(r["cid"], r["m"])] = net.get((r["cid"], r["m"]), 0) + sign * (r["v"] or 0)
    custs = {c["id"]: c for c in db.rows(
        f"SELECT c.id, c.code, c.name, {sale_expr()} sale, COALESCE(c.debt,0) debt FROM customers c WHERE 1=1 {sf}", sp)}
    bal_at = {}
    for c in custs.values():
        bal = c["debt"]
        for m in walk:
            if m in months and bal > 0.5:
                bal_at[(c["id"], m)] = bal
            bal -= net.get((c["id"], m), 0)
    ids = sorted({cid for cid, _ in bal_at})
    invs = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in db.rows(f"""SELECT i.customer_id cid, substr(i.purchase_date,1,10) d, i.total FROM invoices i
            WHERE {INV_OK} AND i.total > 0 AND i.customer_id IN ({",".join("?" * len(part))})
            ORDER BY i.customer_id, i.purchase_date DESC""", tuple(part)):
            invs.setdefault(r["cid"], []).append(r)
    terms = {r["customer_id"]: r["days"] for r in db.rows("SELECT customer_id, days FROM debt_terms WHERE days IS NOT NULL")}
    dflt = debt_term()
    out = {}
    for (cid, m), bal in bal_at.items():
        end = _ym_next_first(m)
        asof = min(date.fromisoformat(end) - timedelta(days=1), today)
        term = terms.get(cid, dflt)
        st = {"debt": bal, "ok": 0, "o30": 0, "o90": 0, "o90p": 0, "late": 0, "older": False, "term": term}
        left = bal
        for r in invs.get(cid, ()):
            if left <= 0.5:
                break
            if r["d"] >= end:                        # hoá đơn sau tháng đang xét
                continue
            take = min(left, r["total"])
            late = (asof - date.fromisoformat(r["d"])).days - term
            st["ok" if late <= 0 else "o30" if late <= 30 else "o90" if late <= 90 else "o90p"] += take
            st["late"] = max(st["late"], late)
            left -= take
        if left > 0.5:                               # nợ có từ trước khoảng dữ liệu CRM đang giữ
            st["o90p"] += left
            st["older"] = True
        out[(cid, m)] = st
    return custs, out


def debt_at(day):
    """Nợ của từng khách lúc 23:59 ngày `day` (giờ Việt Nam — 'YYYY-MM-DD' hoặc date, do nơi gọi truyền vào), tính lùi từ nợ hiện tại
    đúng cách debt_aging / _debt_by_month: nợ hiện tại − hoá đơn hoàn thành sau ngày đó + trả hàng sau ngày đó + phiếu thu (sổ quỹ,
    status 0) sau ngày đó — phiếu trả hàng đã huỷ không tính (KiotViet không trừ chúng khỏi nợ). `day` là ngày cuối tháng → đúng số "Còn nợ
    cuối tháng" của trang Công nợ. Ngày giờ trong CRM là giờ KiotViet
    (giờ Việt Nam) nên "sau ngày đó" = từ 00:00 ngày hôm sau. Trả {id khách: số nợ} cho mọi khách (kể cả nợ ≤ 0) — Chấm công nợ
    (debt_score.py) dùng làm "Nợ tại mốc"."""
    after = (date.fromisoformat(str(day)[:10]) + timedelta(days=1)).isoformat()
    out = {r["id"]: r["debt"] for r in db.rows("SELECT id, COALESCE(debt,0) debt FROM customers")}
    for sql, sign in ((f"SELECT customer_id cid, SUM(total) v FROM invoices i WHERE {INV_OK} AND purchase_date >= ? GROUP BY 1", -1),
                      (f"SELECT customer_id cid, SUM(total) v FROM returns WHERE {RET_OK} AND return_date >= ? GROUP BY 1", 1),
                      ("SELECT partner_id cid, SUM(amount) v FROM cashflow WHERE status=0 AND trans_date >= ? GROUP BY 1", 1)):
        for r in db.rows(sql, (after,)):
            if r["cid"] in out:
                out[r["cid"]] += sign * (r["v"] or 0)
    return out


def debt_on(day):
    """Công nợ từng khách lúc 23:59 ngày `day` ('YYYY-MM-DD' hoặc date, ngày đã qua hoặc hôm nay) tính như debt_aging() nhưng tại ngày đó —
    KPI chấm điểm tính bù ngày thiếu số chốt công nợ (kpi_score.rebuild). Chỉ đọc DB, không gọi KiotViet.
    * Nợ = debt_at(day): nợ hiện tại − hoá đơn hoàn thành sau ngày đó + trả hàng không huỷ sau ngày đó + phiếu thu sau ngày đó.
    * Tuổi nợ như debt_aging nhưng tính tới ngày đó: đi từ hoá đơn mới về cũ (chỉ hoá đơn tới hết ngày đó); nợ có từ trước dữ liệu CRM
      tính là quá hạn (older); overdue_days = tuổi hoá đơn cũ nhất còn nợ − hạn nợ, khi có phần quá hạn.
    * Hạn nợ (debt_terms.days, trống = debt_term()), hạn mức (debt_terms.limit_amount) và số ngày được nợ chấm phạt (debt_terms.pen_days —
      KPI từ kpi_score.DEBT_RULE_FROM) là số hiện tại lùi theo debt_terms_log: có lần ghi sau ngày đó thì lấy giá trị cũ (old) của lần ghi đầu
      tiên sau ngày đó.
    * last_inv = ngày hoá đơn hoàn thành có tiền (total > 0) gần nhất tới hết ngày đó (None = không có hoá đơn nào trong dữ liệu CRM).
    * Sale = sale hiệu lực hiện tại (sale_expr) lùi theo cust_sale_log: khách đổi sale sau ngày đó thì về sale cũ (old_sale) của lần đổi
      đầu tiên sau ngày đó; tên đã gộp ở Cài đặt (sale_map) tính theo tên mới, tên đã bỏ → "(Chưa gán)" (như debt_score._sale_at).
      Lượt đổi hàng loạt (> sync.SALE_LOG_MAX khách) và lượt về "(Chưa gán)" không có trong nhật ký nên không lùi được.
    Trả [{id, code, name, sale, debt, term, limit, overdue, overdue_days, older, pen_days, last_inv}] của khách nợ > 0,5đ (limit: None = chưa
    đặt hạn mức; pen_days: None = chưa đăng ký). Tính tại hôm nay ra đúng như các dòng debt_aging() (nợ, hạn nợ, hạn mức, overdue_days, sale)."""
    day = date.fromisoformat(str(day)[:10])
    after, end = (day + timedelta(days=1)).isoformat(), f"{day.isoformat()} 23:59:59"
    bal = {cid: v for cid, v in debt_at(day).items() if v > 0.5}
    if not bal:
        return []
    terms = {r["customer_id"]: {"days": r["days"], "limit_amount": r["limit_amount"], "pen_days": r["pen_days"]}
             for r in db.rows("SELECT customer_id, days, limit_amount, pen_days FROM debt_terms")}
    seen = set()
    for r in db.rows("""SELECT customer_id, field, old FROM debt_terms_log WHERE field IN ('days','limit_amount','pen_days')
                        AND replace(at,'T',' ') > ? ORDER BY at, id""", (end,)):
        if (r["customer_id"], r["field"]) not in seen:     # lần ghi đầu tiên sau ngày đó: giá trị cũ = giá trị tại ngày đó
            seen.add((r["customer_id"], r["field"]))
            terms.setdefault(r["customer_id"], {"days": None, "limit_amount": None, "pen_days": None})[r["field"]] = r["old"]
    mg, hid = merged_sales(), set(hidden_sales())

    def canon(n):
        n = (n or "").strip()
        n = mg.get(n, n)
        return "(Chưa gán)" if not n or n in hid else n
    moved = {}
    for r in db.rows("SELECT customer_id, old_sale FROM cust_sale_log WHERE replace(at,'T',' ') > ? ORDER BY at, id", (end,)):
        moved.setdefault(r["customer_id"], canon(r["old_sale"]))
    ids = sorted(bal)
    custs, invs = {}, {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = ",".join("?" * len(part))
        for c in db.rows(f"SELECT c.id, c.code, c.name, {sale_expr()} sale FROM customers c WHERE c.id IN ({q})", tuple(part)):
            custs[c["id"]] = c
        for r in db.rows(f"""SELECT i.customer_id cid, substr(i.purchase_date,1,10) d, i.total FROM invoices i
            WHERE {INV_OK} AND i.total > 0 AND i.purchase_date < ? AND i.customer_id IN ({q})
            ORDER BY i.customer_id, i.purchase_date DESC""", (after, *part)):
            invs.setdefault(r["cid"], []).append(r)
    dflt = debt_term()
    out = []
    for cid in ids:
        c = custs.get(cid)
        if not c:
            continue
        t = terms.get(cid) or {}
        term = int(t["days"]) if t.get("days") is not None else dflt
        lim = t.get("limit_amount") or None
        left = debt = bal[cid]
        overdue, oldest = 0, None
        for i in invs.get(cid, ()):
            if left <= 0.5:
                break
            take = min(left, i["total"])
            age = (day - date.fromisoformat(i["d"])).days
            if age > term:
                overdue += take
            oldest = age
            left -= take
        older = left > 0.5                              # nợ có từ trước khoảng dữ liệu CRM đang giữ: quá hạn
        if older:
            overdue += left
        out.append({"id": cid, "code": c["code"], "name": c["name"], "sale": moved.get(cid, c["sale"]), "debt": debt, "term": term,
                    "limit": lim, "overdue": overdue, "older": older,
                    "overdue_days": max(0, oldest - term) if oldest is not None and overdue > 0 else 0,
                    "pen_days": int(t["pen_days"]) if t.get("pen_days") is not None else None,
                    "last_inv": invs[cid][0]["d"] if invs.get(cid) else None})
    return out


DEBT_TREND = {"rel": 0.05, "least_sale": 5e6, "least_co": 10e6}   # nhãn nợ: lệch từ 5% và 5 tr (sale / team) · 10 tr (cả công ty) — như dash.TH
DEBT_KIND_RANK = {"team": 0, "none": 2, "skip": 3, "rest": 4}     # thứ tự nhóm ở bảng Team → sale (team ngoài team_order: +1)


def _rhu(x, n):
    """Làm tròn n chữ số thập phân, số đúng giữa hai mức thì làm tròn LÊN — y như toFixed của trình duyệt (cnvK ở trang Công nợ). Định dạng
    f"{x:.1f}" của Python làm tròn về số chẵn (12,25 → 12,2 trong khi trang ghi 12,3): câu lý do nhãn và ô số trên cùng trang sẽ lệch nhau."""
    return str(Decimal(x).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))


def _vnd(v):
    """2,15 tỷ / 120 tr / 12,5 tr / 850 k / 500 đ (dấu phẩy thập phân — như dash._money; làm tròn như cnvK của trang Công nợ: _rhu)."""
    a = abs(float(v or 0))
    trim = lambda x: x.rstrip("0").rstrip(".") if "." in x else x      # noqa: E731
    if a >= 999.5e6:
        t = trim(_rhu(a / 1e9, 2)) + " tỷ"
    elif a >= 99.95e6:
        t = _rhu(a / 1e6, 0) + " tr"
    elif a >= 999.5e3:
        t = trim(_rhu(a / 1e6, 1)) + " tr"
    elif a >= 999.5:
        t = _rhu(a / 1e3, 0) + " k"
    else:
        t = _rhu(a, 0) + " đ"
    return ("−" if float(v or 0) < 0 and t.split(" ")[0] != "0" else "") + t.replace(".", ",")


def debt_trend(cur, prev, least):
    """Nhãn nợ của một sale / team / cả phạm vi so cuối tháng trước (hàm thuần, có bài kiểm tra) — bảng Team → sale trang Công nợ.
    cur / prev = {ok, o30, o90, o90p} (prev None = không có tháng trước để so). Một số chỉ coi là đổi khi lệch từ DEBT_TREND["rel"] (5%)
    và từ `least` đồng (như nợ quá hạn ở Tổng quan, dash.TH); tháng trước chưa có mà nay từ `least` là tăng.
    Trả (status, why): bad = nợ quá hạn (o30 + o90 + o90p) hoặc phần quá hạn trên 90 ngày (o90p) tăng; good = nợ quá hạn giảm và
    o90p không tăng; flat = còn lại; na = không có tháng trước."""
    if prev is None:
        return "na", ["Chưa có số cuối tháng trước để so"]
    rel = DEBT_TREND["rel"]
    over = lambda x: sum(float(x.get(k) or 0) for k in ("o30", "o90", "o90p"))      # noqa: E731

    def move(a, b):
        if abs(a - b) < least:
            return 0, ""
        if b > 0.5:
            c = (a - b) / b
            if abs(c) < rel:
                return 0, ""
            if b < least:        # cuối tháng trước gần như không có (dưới ngưỡng): % rất lớn khó đọc ("tăng 23583%") — ghi số tiền tăng thêm
                return 1, f"tăng thêm {_vnd(a - b)} ({_vnd(a)}, cuối tháng trước {_vnd(b)})"
            return (1 if c > 0 else -1), f"{'tăng' if c > 0 else 'giảm'} {_rhu(abs(c) * 100, 0)}% ({_vnd(a)}, cuối tháng trước {_vnd(b)})"
        if a > 0.5:
            return 1, f"{_vnd(a)} (cuối tháng trước chưa có)"
        return 0, ""
    a, b = over(cur), over(prev)
    mo, to = move(a, b)
    m9, t9 = move(float(cur.get("o90p") or 0), float(prev.get("o90p") or 0))
    if mo > 0 or m9 > 0:
        why = (["▼ Nợ quá hạn " + to] if mo > 0 else []) + (["▼ Nợ quá hạn trên 90 ngày " + t9] if m9 > 0 else [])
        if mo < 0:
            why.append("• Nợ quá hạn " + to)                  # tổng quá hạn giảm nhưng phần trên 90 ngày tăng: vẫn xấu đi
        return "bad", why
    if mo < 0:
        return "good", ["▲ Nợ quá hạn " + to] + (["▲ Nợ quá hạn trên 90 ngày " + t9] if m9 < 0 else [])
    if a <= 0.5 and b <= 0.5:
        return "flat", ["Không có nợ quá hạn"]
    return "flat", [f"Nợ quá hạn {_vnd(a)}, cuối tháng trước {_vnd(b)} — lệch chưa tới {rel * 100:.0f}% và {_vnd(least)}"]


def _team_order():
    """Thứ tự team như Cài đặt (vị trí nhỏ nhất của các sale trong team, rồi tên) — Chia khách, Tổng quan, bảng Team → sale Công nợ."""
    return [r["team"] for r in db.rows("""SELECT TRIM(team) team, MIN(COALESCE(position,0)) p FROM teams
                                          WHERE TRIM(COALESCE(team,''))<>'' GROUP BY 1 ORDER BY 2, 1""")]


def _debt_kind(sale, team):
    """Nhóm của một sale ở bảng Team → sale (như dash.business_view): team | skip (team Kế toán / Khác, không chấm) | none (chưa xếp
    team) | rest (khách chưa gán sale, không chấm)."""
    from .todo import SKIP_TEAMS                                   # nạp muộn: todo → main_auth, tránh vòng nạp
    return "rest" if sale == "(Chưa gán)" else ("skip" if team in SKIP_TEAMS else "team") if team else "none"


def debt_ratio(sale=None, ym=None, n=6, full=False, least_total=None):
    """Tỉ lệ công nợ / doanh số theo sale và team: nợ cuối tháng ÷ doanh số trong tháng, kèm n tháng gần nhất.

    * Chia theo sale phụ trách khách (cùng cách chia với bảng công nợ), cả doanh số lẫn công nợ.
    * Doanh số = tổng hoá đơn hoàn thành trong tháng (như "Khách theo sale").
    * Nợ cuối tháng = phần khách còn nợ (khách trả trước không trừ vào), chia trong hạn / quá hạn theo _debt_by_month.
    * full (bảng Team → sale → khách của trang Công nợ — không full thì trả y như trước):
      - giữ cả sale tháng trước còn nợ mà nay đã hết nợ (Σ prev_debt các team = prev_total.debt);
      - mỗi dòng sale / team thêm kind (_debt_kind), over_n / prev_over_n (số khách quá hạn cuối tháng này / tháng trước),
        prev_ok / prev_o30 / prev_o90 / prev_o90p, status / why (debt_trend, ngưỡng DEBT_TREND["least_sale"]; kind skip / rest
        không chấm: status None);
      - teams chia theo nhóm (key "t:<team>" | "s:<team>" | "none" | "rest"; khách chưa gán sale tách khỏi "chưa xếp team"),
        xếp theo team_order → team khác A→Z → chưa xếp team → team không chấm → chưa gán sale;
      - series (cả total / prev_total) thêm over_n; kèm total_status / total_why (debt_trend cả phạm vi, ngưỡng least_total —
        mặc định least_co khi xem cả công ty, least_sale khi lọc sale / team) và team_order (cùng câu SQL với handover; trong phạm vi
        sale / team chỉ gồm team có trong kết quả).
    """
    sf, sp = _sale_filter(sale)
    _, _, ym = _month_range(ym)
    allm = debt_months()
    months = sorted(m for m in allm if m <= ym)[-n:] or [ym]
    if months[-1] != ym:
        months.append(ym)
    custs, st = _debt_by_month(sf, sp, months)
    keys = ("debt",) + DEBT_BUCKETS
    agg, on = {}, {}                                 # (sale, tháng) -> nợ + từng phần + số khách nợ · số khách quá hạn (full)
    for (cid, m), s in st.items():
        a = agg.setdefault((custs[cid]["sale"], m), dict.fromkeys(keys + ("owing",), 0))
        for k in keys:
            a[k] += s[k]
        a["owing"] += 1
        if full and s["o30"] + s["o90"] + s["o90p"] > 0.5:
            on[(custs[cid]["sale"], m)] = on.get((custs[cid]["sale"], m), 0) + 1
    rev = {(r["sale"], r["m"]): r["v"] or 0 for r in db.rows(
        f"""SELECT {sale_expr()} sale, substr(i.purchase_date,1,7) m, SUM(COALESCE(i.net_total, i.total)) v
            FROM invoices i JOIN customers c ON c.id=i.customer_id WHERE {INV_OK} AND i.purchase_date >= ? {sf} GROUP BY 1,2""",
        (months[0] + "-01",) + tuple(sp))}
    ratio = lambda d, r: round(d / r, 4) if r > 0.5 else None          # noqa: E731
    zero = dict.fromkeys(keys + ("owing",), 0)
    prev = months[-2] if len(months) > 1 else None
    team = {r["sale"]: (r["team"] or "").strip() for r in db.rows("SELECT sale, team FROM teams")}
    least = DEBT_TREND["least_sale"]
    pk = tuple("prev_" + k for k in DEBT_BUCKETS)
    rows = []
    for s in sorted({s for s, m in list(agg) + list(rev) if m in (ym, prev)}):
        a, r = agg.get((s, ym), zero), rev.get((s, ym), 0)
        pa, pr = (agg.get((s, prev), zero), rev.get((s, prev), 0)) if prev else (zero, 0)
        if a["debt"] <= 0.5 and r <= 0.5 and not (full and pa["owing"]):     # full: giữ sale tháng trước còn nợ, nay hết nợ
            continue
        x = {"sale": s, "team": team.get(s, ""), "revenue": r, **a, "ratio": ratio(a["debt"], r),
             "prev_debt": pa["debt"], "prev_revenue": pr, "prev_ratio": ratio(pa["debt"], pr) if prev else None}
        if full:
            x.update(kind=_debt_kind(s, x["team"]), over_n=on.get((s, ym), 0), prev_over_n=on.get((s, prev), 0),
                     **{"prev_" + k: pa[k] for k in DEBT_BUCKETS})
            x["status"], x["why"] = debt_trend(a, pa if prev else None, least) if x["kind"] in ("team", "none") else (None, [])
        rows.append(x)
    rows.sort(key=lambda x: -x["debt"])
    teams = {}
    for x in rows:
        if full:
            gk = {"team": "t:", "skip": "s:"}.get(x["kind"], "") + (x["team"] if x["kind"] in ("team", "skip") else x["kind"])
            t = teams.get(gk)
            if t is None:
                t = teams[gk] = dict({"team": x["team"] if x["kind"] in ("team", "skip") else "", "key": gk, "kind": x["kind"],
                                      "revenue": 0, "prev_revenue": 0, "prev_debt": 0, "over_n": 0, "prev_over_n": 0},
                                     **zero, **dict.fromkeys(pk, 0))
            for k in ("over_n", "prev_over_n") + pk:
                t[k] += x[k]
        else:
            t = teams.setdefault(x["team"], dict({"team": x["team"], "revenue": 0, "prev_revenue": 0, "prev_debt": 0}, **zero))
        for k in keys + ("owing", "revenue", "prev_revenue", "prev_debt"):
            t[k] += x[k]
    for t in teams.values():
        t["ratio"] = ratio(t["debt"], t["revenue"])
        t["prev_ratio"] = ratio(t["prev_debt"], t["prev_revenue"]) if prev else None
        if full:
            pt = {k: t["prev_" + k] for k in DEBT_BUCKETS} if prev else None
            t["status"], t["why"] = debt_trend(t, pt, least) if t["kind"] in ("team", "none") else (None, [])
    series = []
    for m in months:
        a = dict(zero)
        for (s, mm), v in agg.items():
            if mm == m:
                for k in keys + ("owing",):
                    a[k] += v[k]
        r = sum(v for (s, mm), v in rev.items() if mm == m)
        series.append({"ym": m, "revenue": r, **a, "ratio": ratio(a["debt"], r)})
        if full:
            series[-1]["over_n"] = sum(v for (s, mm), v in on.items() if mm == m)
    if full:
        order = _team_order()
        if sale:                 # đang trong phạm vi sale / team (hoặc lọc sale): chỉ tên team có trong kết quả, không lộ tên team khác
            have = {t["team"] for t in teams.values() if t["team"]}
            order = [t for t in order if t in have]
        pos = {t: i for i, t in enumerate(order)}
        tl = sorted(teams.values(), key=lambda t: (DEBT_KIND_RANK[t["kind"]] + (1 if t["kind"] == "team" and t["team"] not in pos else 0),
                                                   pos.get(t["team"], 10 ** 6), t["team"]))
    else:
        tl = sorted(teams.values(), key=lambda t: (t["team"] == "", -t["debt"]))
    out = {"ym": ym, "prev": prev, "is_current": ym == work.today().strftime("%Y-%m"), "months": allm,
           "term": debt_term(), "rows": rows, "teams": tl,
           "series": series, "total": series[-1], "prev_total": series[-2] if len(series) > 1 else None}
    if full:
        lt = least_total if least_total is not None else (DEBT_TREND["least_sale"] if sale else DEBT_TREND["least_co"])
        out["total_status"], out["total_why"] = debt_trend(out["total"], out["prev_total"], lt)
        out["team_order"] = order
    return out


def debt_ratio_customers(sale=None, ym=None):
    """Từng khách của một sale trong tháng: doanh số, nợ cuối tháng chia trong hạn / quá hạn, tỉ lệ nợ / doanh số."""
    sf, sp = _sale_filter(sale)
    m0, m1, ym = _month_range(ym)
    custs, st = _debt_by_month(sf, sp, [ym])
    rev = {r["cid"]: r["v"] or 0 for r in db.rows(
        f"""SELECT i.customer_id cid, SUM(COALESCE(i.net_total, i.total)) v FROM invoices i JOIN customers c ON c.id=i.customer_id
            WHERE {INV_OK} AND i.purchase_date >= ? AND i.purchase_date < ? {sf} GROUP BY 1""", (m0, m1) + tuple(sp))}
    rows = []
    for cid in set(rev) | {c for c, _ in st}:
        c = custs.get(cid)
        if not c:
            continue
        s = st.get((cid, ym)) or {"debt": 0, "ok": 0, "o30": 0, "o90": 0, "o90p": 0, "late": 0, "older": False, "term": None}
        r = rev.get(cid, 0)
        if s["debt"] <= 0.5 and r <= 0.5:
            continue
        rows.append({"id": cid, "code": c["code"], "name": c["name"], "sale": c["sale"], "revenue": r, **s,
                     "ratio": round(s["debt"] / r, 4) if r > 0.5 else None})
    rows.sort(key=lambda x: (-x["debt"], -x["revenue"]))
    return {"ym": ym, "rows": rows}


HO_LIST_MAX = 1500


def ho_status(g):
    """Đánh giá một sale cho trang Chia khách, so với kỳ trước cùng độ dài, trên cùng danh sách khách đang phụ trách: mỗi tín hiệu
    tốt +1, xấu −1 — doanh số khách (ai bán cũng tính: khách còn mua như trước không; ±5%, lệch ít nhất 1 triệu), khách có mua (±5%,
    lệch ít nhất 2 khách), khách mới tự phát triển, khách được chia trong kỳ (giữ / tăng nhiều hơn hay giảm / ngừng / người khác
    vẫn bán nhiều hơn). Từ +2: Phát triển; từ −2: Cần chú ý; còn lại: Ổn định — doanh số khách giảm thì không xếp Phát triển,
    tăng thì không xếp Cần chú ý (doanh số là chỉ số chính).
    Không chấm theo doanh số sale tự bán / % sale tự bán (chỉ để xem): sale vừa nhận khách thì hai số này luôn tăng vọt vì trước
    đó leader bán — là kết quả của việc chia khách, không phải sale bán tốt hơn."""
    pc = lambda v: f"{v * 100:.0f}%".replace(".", ",")              # noqa: E731
    share = lambda a, b: a / (a + b) if a + b > 0.5 else None      # noqa: E731
    g["share"], g["share_p"] = share(g["rev_s"], g["rev_o"]), share(g["rev_s_p"], g["rev_o_p"])
    ups, downs, why = 0, 0, []

    def comp(label, a, b, least):                # lệch từ 5% và ít nhất `least` (bỏ dao động nhỏ); trả +1 / −1 / 0
        nonlocal ups, downs
        if abs(a - b) < least:
            return 0
        if b > 0.5:
            c = (a - b) / b
            if c >= 0.05:
                ups += 1
                why.append(f"▲ {label} tăng {pc(c)} so kỳ trước")
                return 1
            if c <= -0.05:
                downs += 1
                why.append(f"▼ {label} giảm {pc(-c)} so kỳ trước")
                return -1
        elif a > 0.5:
            ups += 1
            why.append(f"▲ {label}: kỳ trước chưa có, kỳ này có")
            return 1
        return 0
    rev = comp("Doanh số khách đang phụ trách", g["rev_s"] + g["rev_o"], g["rev_s_p"] + g["rev_o_p"], 1e6)
    comp("Khách có mua", g["buyers"], g["buyers_p"], 2)
    if g["own_new"] > g["own_new_p"]:
        ups += 1
        why.append(f"▲ Khách mới tự phát triển {g['own_new']} (kỳ trước {g['own_new_p']})")
    elif g["own_new"] < g["own_new_p"]:
        downs += 1
        why.append(f"▼ Khách mới tự phát triển {g['own_new']} (kỳ trước {g['own_new_p']})")
    good, bad = g["up"] + g["keep"], g["down"] + g["stop"] + g["shared"]
    if good > bad:
        ups += 1
        why.append(f"▲ Khách được chia: {good} giữ / tăng, {bad} giảm / ngừng")
    elif bad > good:
        downs += 1
        why.append(f"▼ Khách được chia: {bad} giảm / ngừng / người khác vẫn bán, {good} giữ / tăng")
    g["score"] = ups - downs
    g["status"] = "grow" if g["score"] >= 2 and rev >= 0 else "warn" if g["score"] <= -2 and rev <= 0 else "stable"
    g["why"] = why or ["Chưa có thay đổi đáng kể so với kỳ trước"]
    for k in ("share", "share_p"):
        g[k] = round(g[k], 4) if g[k] is not None else None


def handover(sale=None, from_d=None, to_d=None, lead_only=False):
    """Chia khách — khách của từng sale nằm ở đâu, khách được chia có được sale khai thác không.

    * Khách đang phụ trách (khớp "Tổng KH" ở Khách theo sale: khách đang mở, theo sale phụ trách) chia 4 nhóm theo người bán trên
      hoá đơn KiotViet (đã gộp / bỏ tên như Cài đặt): tự phát triển (đơn đầu tiên do chính sale bán) · được chia (các đơn đầu do
      người khác bán, sau đó sale bán) · người khác bán (có mua nhưng chưa đơn nào do sale bán) · chưa mua lần nào.
      KH có mua trong kỳ cũng tách theo 4 nhóm đó (buy_own / buy_handed / buy_other / buy_never — buy_never: chỉ có đơn 0 đồng),
      cộng lại đúng `buyers` (biểu đồ tròn "Khách có mua trong kỳ đến từ đâu").
    * Trong kỳ (from – to): doanh số khách của sale chia phần sale tự bán / người khác bán; khách được chia có ngày nhận trong kỳ;
      khách tự phát triển có đơn đầu trong kỳ.
    * Ngày nhận = ngày đổi sale CRM ghi lại (cust_sale_log) nếu có, không thì giữa đơn cuối của người cũ và đơn đầu của sale
      (lấy đúng ngày đơn đầu thì khoảng "sau" luôn mở đầu bằng một đơn, số "sau" bị đẩy lên).
    * So doanh số TB/tháng: trước = khách mua trong 90 ngày ngay trước ngày nhận (người cũ bán); sau = phần CHÍNH SALE bán trong
      90 ngày từ ngày nhận (nhận chưa đủ 90 ngày thì so cùng số ngày). Ngừng mua: quá số ngày cài đặt không mua; người khác vẫn
      bán chính: sau khi nhận khách vẫn mua nhưng sale bán dưới một nửa; tăng / giảm: lệch từ 10%; nhận chưa đủ 30 ngày: mới nhận.
    """
    sf, sp = _sale_filter(sale)
    today = work.today()
    t = (to_d or today.isoformat())[:10]
    f = (from_d or today.replace(day=1).isoformat())[:10]
    churn = config.CHURN_DAYS
    span = (date.fromisoformat(t) - date.fromisoformat(f)).days + 1
    pt = (date.fromisoformat(f) - timedelta(days=1)).isoformat()
    pf = (date.fromisoformat(f) - timedelta(days=span)).isoformat()
    custs = {c["id"]: c for c in db.rows(
        f"SELECT c.id, c.code, c.name, {sale_expr()} sale FROM customers c WHERE c.is_active=1 {sf}", sp)}
    invs, buy, buy_p = {}, set(), set()
    for r in db.rows(f"""SELECT i.customer_id cid, substr(i.purchase_date,1,10) d, {inv_seller("i")} s, COALESCE(i.net_total, i.total) v
            FROM invoices i JOIN customers c ON c.id=i.customer_id WHERE {INV_OK} AND c.is_active=1 {sf}
            ORDER BY i.customer_id, i.purchase_date""", sp):
        if f <= r["d"] <= t:
            buy.add(r["cid"])                        # KH có mua trong kỳ: đếm như Khách theo sale (cả đơn 0 đồng)
        elif pf <= r["d"] <= pt:
            buy_p.add(r["cid"])
        if (r["v"] or 0) > 0:                        # đơn 0 đồng (quà tặng) không tính là mua / đổi người bán
            invs.setdefault(r["cid"], []).append(r)
    rx_sql = f"""SELECT {inv_seller("i")} s, SUM(COALESCE(i.net_total, i.total)) v FROM invoices i JOIN customers c ON c.id=i.customer_id
            WHERE {INV_OK} AND c.is_active=1 AND substr(i.purchase_date,1,10) BETWEEN ? AND ?
              AND {inv_seller("i")} <> {sale_expr()} GROUP BY 1"""
    rev_x = {r["s"]: r["v"] or 0 for r in db.rows(rx_sql, (f, t))}      # sale bán cho khách của người khác (khách theo sale khác / chưa gán)
    rev_x_p = {r["s"]: r["v"] or 0 for r in db.rows(rx_sql, (pf, pt))}
    sales = {r["s"] for r in db.rows("""SELECT TRIM(sale_name) s FROM crm_users WHERE role IN ('sale','lead') AND COALESCE(active,1)=1
                                        AND COALESCE(sale_name,'')<>''""")}
    team_order = _team_order()
    logs = {}
    for r in db.rows("SELECT customer_id cid, old_sale, new_sale, substr(at,1,10) d FROM cust_sale_log ORDER BY at, id"):
        logs.setdefault(r["cid"], []).append(r)
    leads = {r["s"] for r in db.rows("""SELECT TRIM(sale_name) s FROM crm_users WHERE role='lead' AND COALESCE(active,1)=1
                                        AND COALESCE(sale_name,'')<>''""")}
    team = {r["sale"]: (r["team"] or "").strip() for r in db.rows("SELECT sale, team FROM teams")}
    D = date.fromisoformat
    handed, pending, own_new, others, agg = [], [], [], [], {}

    def row(s):
        return agg.setdefault(s, {"sale": s, "team": team.get(s, ""), "lead": s in leads,
                                  "total": 0, "own": 0, "handed": 0, "other": 0, "never": 0,       # khách đang phụ trách ở đâu
                                  "buyers": 0, "rev_s": 0, "rev_o": 0, "rev_x": rev_x.get(s, 0),  # trong kỳ: sale bán / người khác bán / bán khách khác
                                  "n": 0, "from": {}, "eval": 0, "before_m": 0, "after_m": 0,       # khách được chia trong kỳ
                                  "up": 0, "keep": 0, "down": 0, "stop": 0, "new": 0, "shared": 0,
                                  "pending": 0, "own_new": 0, "own_active": 0, "sellers": {},
                                  "is_sale": s in sales, "buyers_p": 0, "rev_s_p": 0, "rev_o_p": 0,           # kỳ trước cùng độ dài
                                  "rev_x_p": rev_x_p.get(s, 0), "own_new_p": 0,
                                  "buy_own": 0, "buy_handed": 0, "buy_other": 0, "buy_never": 0})   # KH có mua trong kỳ theo 4 nhóm trên

    for cid, c in custs.items():
        S = c["sale"]
        if not S or S == "(Chưa gán)":
            continue
        g = row(S)
        g["total"] += 1
        L = invs.get(cid, [])
        per = [r for r in L if f <= r["d"] <= t]
        if cid in buy:
            g["buyers"] += 1
        g["buyers_p"] += 1 if cid in buy_p else 0
        for r in per:
            g["rev_s" if r["s"] == S else "rev_o"] += r["v"]
        for r in L:
            if pf <= r["d"] <= pt:
                g["rev_s_p" if r["s"] == S else "rev_o_p"] += r["v"]
        b1 = 1 if cid in buy else 0
        if not L:
            g["never"] += 1
            g["buy_never"] += b1                     # chỉ có đơn 0 đồng (quà tặng) trong kỳ
            continue
        idx = next((i for i, r in enumerate(L) if r["s"] == S), None)
        lg = [x for x in logs.get(cid, ()) if x["new_sale"] == S]
        log_d = lg[-1]["d"] if lg else None
        if idx == 0:                                 # đơn đầu tiên đã do chính sale này bán
            g["own"] += 1
            g["buy_own"] += b1
            g["own_active"] += 1 if (today - D(L[-1]["d"])).days <= churn else 0
            g["own_new_p"] += 1 if pf <= L[0]["d"] <= pt else 0
            if f <= L[0]["d"] <= t:
                g["own_new"] += 1
                own_new.append({"id": cid, "code": c["code"], "name": c["name"], "sale": S, "first": L[0]["d"],
                                "revenue": sum(r["v"] for r in L), "orders": len(L), "last": L[-1]["d"],
                                "rev_s": sum(r["v"] for r in per if r["s"] == S)})
            continue
        if idx is None:                              # có mua nhưng chưa đơn nào do sale này bán
            g["other"] += 1
            g["buy_other"] += b1
            by = {}
            for r in L:
                by[r["s"]] = by.get(r["s"], 0) + r["v"]
            main = max(by, key=by.get)
            g["sellers"][main] = g["sellers"].get(main, 0) + 1
            others.append({"id": cid, "code": c["code"], "name": c["name"], "sale": S, "main": main, "main_lead": main in leads,
                           "last": L[-1]["d"], "last_by": L[-1]["s"], "rev": sum(r["v"] for r in per), "orders": len(per)})
            if log_d and f <= log_d <= t:            # CRM ghi ngày đổi sale: nhận rồi mà chưa bán được
                prev = lg[-1]["old_sale"]
                if not lead_only or prev in leads:
                    hd = D(log_d)
                    b0 = (hd - timedelta(days=90)).isoformat()
                    g["pending"] += 1
                    pending.append({"id": cid, "code": c["code"], "name": c["name"], "sale": S, "from": prev, "from_lead": prev in leads,
                                    "date": log_d, "days": (today - hd).days,
                                    "before_m": sum(r["v"] for r in L if b0 <= r["d"] < log_d) / 3,
                                    "last": L[-1]["d"], "last_by": L[-1]["s"]})
            continue
        g["handed"] += 1                             # khách được chia (mọi lúc)
        g["buy_handed"] += b1
        prior, d1 = L[:idx], L[idx]["d"]
        p_old = prior[-1]["d"]                       # đơn cuối của người cũ
        if log_d and p_old <= log_d <= d1:           # CRM có ghi ngày đổi sale
            hd = D(log_d)
        else:                                        # giữa đơn cuối người cũ và đơn đầu của sale: mỗi bên có đúng một đơn sát mốc
            hd = D(p_old) + (D(d1) - D(p_old)) / 2
            hd = date(hd.year, hd.month, hd.day)
        h = hd.isoformat()
        if not (f <= h <= t):
            continue
        win_d = max(1, min(90, (today - hd).days))   # chưa đủ 90 ngày thì so cùng số ngày trước / sau
        b0, a1 = (hd - timedelta(days=win_d)).isoformat(), (hd + timedelta(days=win_d)).isoformat()
        win = [r for r in L if b0 <= r["d"] < h]
        by = {}
        for r in win:
            by[r["s"]] = by.get(r["s"], 0) + r["v"]
        prev = max(by, key=by.get) if by else prior[-1]["s"]
        if lead_only and prev not in leads:
            continue
        aft = [r for r in L if h <= r["d"] < a1]
        before = sum(by.values())
        after_all = sum(r["v"] for r in aft)
        after = sum(r["v"] for r in aft if r["s"] == S)          # phần chính sale bán
        bm, am = before / win_d * 30, after / win_d * 30
        share = round(after / after_all, 4) if after_all > 0.5 else None
        last = L[-1]
        if (today - D(last["d"])).days > churn:
            st = "stop"
        elif win_d < 30:
            st = "new"
        elif share is not None and share < 0.5:
            st = "shared"                            # khách vẫn mua nhưng chủ yếu người khác bán
        elif bm <= 0.5:
            st = "up" if am > 0.5 else "keep"
        else:
            ch = (am - bm) / bm
            st = "up" if ch >= 0.1 else "down" if ch <= -0.1 else "keep"
        g["n"] += 1
        g["from"][prev] = g["from"].get(prev, 0) + 1
        g[st] += 1
        if st != "new":
            g["eval"] += 1
            g["before_m"] += bm
            g["after_m"] += am
        handed.append({"id": cid, "code": c["code"], "name": c["name"], "sale": S, "from": prev, "from_lead": prev in leads,
                       "date": h, "days": (today - hd).days, "from_log": h == log_d, "last_old": p_old, "first_new": d1,
                       "window": win_d, "before": before, "after": after, "after_all": after_all,
                       "before_m": bm, "after_m": am, "after_all_m": after_all / win_d * 30,
                       "change": round((am - bm) / bm, 4) if bm > 0.5 else None, "own_share": share,
                       "orders_before": len(win), "orders_after": sum(1 for r in aft if r["s"] == S), "orders_after_all": len(aft),
                       "last": last["d"], "last_by": last["s"], "status": st})
    rows = []
    for g in agg.values():
        if not g["total"]:
            continue
        g["from"] = [{"name": k, "n": v, "lead": k in leads} for k, v in sorted(g["from"].items(), key=lambda x: -x[1])]
        g["sellers"] = [{"name": k, "n": v, "lead": k in leads} for k, v in sorted(g["sellers"].items(), key=lambda x: -x[1])]
        g["change"] = round((g["after_m"] - g["before_m"]) / g["before_m"], 4) if g["before_m"] > 0.5 else None
        ho_status(g)
        rows.append(g)
    rows.sort(key=lambda g: (-g["total"], g["sale"]))
    keys = ("total", "own", "handed", "other", "never", "buyers", "rev_s", "rev_o", "rev_x", "n", "eval", "before_m", "after_m",
            "up", "keep", "down", "stop", "new", "shared", "pending", "own_new", "own_active",
            "buyers_p", "rev_s_p", "rev_o_p", "rev_x_p", "own_new_p", "buy_own", "buy_handed", "buy_other", "buy_never")
    tot = {k: sum(g[k] for g in rows) for k in keys}
    tot["change"] = round((tot["after_m"] - tot["before_m"]) / tot["before_m"], 4) if tot["before_m"] > 0.5 else None
    tot["sales"] = sum(1 for g in rows if g["n"])
    for k in ("share", "share_p"):
        a, b = ("rev_s", "rev_o") if k == "share" else ("rev_s_p", "rev_o_p")
        tot[k] = round(tot[a] / (tot[a] + tot[b]), 4) if tot[a] + tot[b] > 0.5 else None
    tot["from_n"] = len({x["from"] for x in handed})
    handed.sort(key=lambda x: x["date"], reverse=True)
    own_new.sort(key=lambda x: x["first"], reverse=True)
    pending.sort(key=lambda x: x["date"], reverse=True)
    others.sort(key=lambda x: x["last"], reverse=True)
    others.sort(key=lambda x: -x["rev"])                     # mua nhiều trong kỳ lên đầu, rồi tới mua gần đây
    first_log = db.one("SELECT MIN(at) d FROM cust_sale_log")
    first_inv = db.one(f"SELECT MIN(substr(purchase_date,1,10)) d FROM invoices i WHERE {INV_OK}")
    return {"from": f, "to": t, "prev": {"from": pf, "to": pt}, "team_order": team_order, "churn": churn,
            "lead_only": lead_only, "rows": rows, "totals": tot,
            "handed": handed[:HO_LIST_MAX], "pending": pending[:HO_LIST_MAX], "own_new": own_new[:HO_LIST_MAX],
            "others": others[:HO_LIST_MAX * 2],
            "cut": max(len(handed), len(pending), len(own_new), len(others) // 2) > HO_LIST_MAX,
            "log_from": (first_log or {}).get("d"), "hist_from": (first_inv or {}).get("d")}


def debt_detail(cid, ym=None):
    """Diễn biến công nợ của một khách trong tháng: nợ đầu tháng, từng lần mua / trả hàng / thanh toán, nợ còn lại."""
    c = db.one(f"SELECT c.id, c.code, c.name, c.contact_number, {sale_expr()} sale, COALESCE(c.debt,0) debt FROM customers c WHERE id=?", (cid,))
    if not c:
        return None
    m0, m1, ym = _month_range(ym)
    ev = []
    for r in db.rows(f"SELECT code, purchase_date d, total v FROM invoices i WHERE {INV_OK} AND customer_id=? AND purchase_date>=?", (cid, m0)):
        ev.append({"d": r["d"], "kind": "inv", "code": r["code"], "amount": r["v"] or 0})
    for r in db.rows(f"SELECT code, return_date d, total v FROM returns WHERE {RET_OK} AND customer_id=? AND return_date>=?", (cid, m0)):
        ev.append({"d": r["d"], "kind": "ret", "code": r["code"], "amount": -(r["v"] or 0)})
    for r in db.rows("SELECT code, trans_date d, amount v, method, cash_group FROM cashflow WHERE status=0 AND partner_id=? AND trans_date>=?", (cid, m0)):
        ev.append({"d": r["d"], "kind": "pay", "code": r["code"], "amount": -(r["v"] or 0),
                   "note": " · ".join(x for x in ({"Cash": "Tiền mặt", "Transfer": "Chuyển khoản", "Card": "Thẻ"}.get(r["method"], r["method"] or ""), r["cash_group"] or "") if x)})
    ev.sort(key=lambda e: e["d"] or "")
    opening = c["debt"] - sum(e["amount"] for e in ev)
    bal, rows = opening, []
    for e in ev:
        bal += e["amount"]
        e["balance"] = bal
        if e["d"] < m1:
            rows.append(e)
    closing = rows[-1]["balance"] if rows else opening
    info = next((r for r in debt_aging(None, ym, cid=cid)["rows"] if r["id"] == cid), None) or {}     # chỉ tính khách này
    return {"customer": c, "ym": ym, "opening": opening if abs(opening) >= 0.5 else 0, "closing": closing if abs(closing) >= 0.5 else 0,
            "rows": rows, "open_invoices": info.get("open_invoices", []), "term": info.get("term", debt_term()),
            "term_custom": info.get("term_custom", False), "term_note": info.get("term_note", ""),
            "overdue": info.get("overdue", 0), "overdue_days": info.get("overdue_days", 0), "due_date": info.get("due_date"),
            "limit": info.get("limit"), **{k: info.get(k, 0) for k in DEBT_BUCKETS}}


# ---------------------------------------------------------------------------
# Doanh số từng khách sếp theo ngày (bảng doanh số)
# ---------------------------------------------------------------------------
def boss_daily(from_d, to_d):
    """Doanh số từng khách sếp theo từng ngày trong kỳ, đã trừ hàng trả — cùng cách tính
    với cột "DS khách sếp" của bảng doanh số. Khách đánh dấu "K áp KPI" vẫn hiện nhưng
    không cộng vào tổng (giống bảng doanh số)."""
    from .sheet_template import B2_CODES
    f, t, _, _ = _period(from_d, to_d)
    d0, d1 = date.fromisoformat(from_d[:10]), date.fromisoformat(to_d[:10])
    days = [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]
    custs = db.rows(f"""SELECT c.id, c.code, c.name, {sale_expr()} sale, COALESCE(c.boss_no_kpi,0) no_kpi
        FROM customers c WHERE COALESCE(c.is_boss,0)=1""")
    order = {code: i for i, code in enumerate(B2_CODES)}
    custs.sort(key=lambda c: (order.get(c["code"], 999), c["name"] or ""))
    sold, ret, inv = {}, {}, {}
    for r in db.rows(f"""SELECT i.customer_id cid, substr(i.purchase_date,1,10) d, SUM({REV}) v, COUNT(*) n
        FROM invoices i JOIN customers c ON c.id=i.customer_id
        WHERE {INV_OK} AND COALESCE(c.is_boss,0)=1 AND i.purchase_date BETWEEN ? AND ? GROUP BY 1,2""", (f, t)):
        sold.setdefault(r["cid"], {})[r["d"]] = r["v"] or 0
        inv[r["cid"]] = inv.get(r["cid"], 0) + r["n"]
    for r in db.rows("""SELECT r.customer_id cid, substr(r.return_date,1,10) d, SUM(r.total) v
        FROM returns r JOIN customers c ON c.id=r.customer_id
        WHERE COALESCE(c.is_boss,0)=1 AND r.return_date BETWEEN ? AND ? GROUP BY 1,2""", (f, t)):
        ret.setdefault(r["cid"], {})[r["d"]] = r["v"] or 0
    rows = []
    for c in custs:
        s, rt = sold.get(c["id"], {}), ret.get(c["id"], {})
        daily = [(s.get(d, 0) or 0) - (rt.get(d, 0) or 0) for d in days]
        rows.append({"code": c["code"], "name": c["name"], "sale": c["sale"], "no_kpi": bool(c["no_kpi"]),
                     "id": c["id"], "daily": daily, "gross": sum(s.values()), "returns": sum(rt.values()),
                     "total": sum(daily), "invoices": inv.get(c["id"], 0)})
    counted = rows   # khách sếp có doanh số là vẫn tính, kể cả khách đánh dấu "K áp KPI"
    return {"days": days, "rows": rows,
            "day_total": [sum(r["daily"][i] for r in counted) for i in range(len(days))],
            "total": sum(r["total"] for r in counted), "gross": sum(r["gross"] for r in counted),
            "returns": sum(r["returns"] for r in counted)}


# ---------------------------------------------------------------------------
# HÀNG ĐỘC QUYỀN: số lượng + doanh thu độc quyền mới / cũ — tổng, theo tháng, theo mã, theo team -> sale
#   Nhóm hàng lấy theo nhãn hiệu KiotViet (ánh xạ trong Cài đặt), sale = sale phụ trách khách.
#   Doanh thu là tiền hàng trên hoá đơn hoàn thành (chưa trừ hàng trả; hàng trả hiện riêng).
# ---------------------------------------------------------------------------
EXCL_BRANDS = (("Dermaxilic", ("dermaxilic",)), ("Krlab", ("krlab", "kr lab")), ("Nghệ", ("turmeric", "nghệ", "curcumin")),
               ("Eundan", ("eundan",)), ("Medianswer", ("medianswer",)), ("Tiptoe", ("tiptoe", "son tint", "son thỏi")),
               ("Wonder Bath", ("wonder bath",)), ("Enzym", ("enzym",)), ("Inner", ("inner",)), ("Ronas", ("ronas",)),
               ("Arbutin", ("arbutin",)))
EXCL_LABEL = {"excl_new": "Độc quyền mới", "excl_old": "Độc quyền cũ"}


def is_gift(name):
    """Hàng tặng kèm (túi, bông tắm "hàng tặng Dermaxilic"…): mang tên thương hiệu nhưng không phải sản phẩm của dòng hàng."""
    return "hàng tặng" in (name or "").lower()


def excl_brand(name):
    n = (name or "").lower()
    for brand, keys in EXCL_BRANDS:
        if any(k in n for k in keys):
            return brand
    return "Khác"


# tên dòng hàng như sheet "TOP 10 KH CÓ DOANH SỐ CAO NHẤT" của kế toán
EXCL_BRAND_LABEL = {"Krlab": "KRLAB", "Nghệ": "NGHỆ 365", "Dermaxilic": "DERMAXILIC", "Eundan": "EUNDAN VTM C", "Enzym": "ENZYM",
                    "Wonder Bath": "WONDER BATH", "Tiptoe": "TIPTOE"}


def excl_brand_groups():
    """Thương hiệu độc quyền kèm nhóm ĐQ mới / cũ và cờ ẩn (trang Khách mục tiêu). Nhóm theo thiết lập (meta excl_brand_cfg,
    quản lý dữ liệu sửa trên trang); chưa thiết lập thì theo nhãn KiotViet của đa số mã hàng thuộc thương hiệu."""
    import json
    cm = cat_map()
    cnt = {}
    for r in db.rows("SELECT name, trade_mark FROM products"):
        g = cm.get(r["trade_mark"] or "")
        if g in EXCL_LABEL and not is_gift(r["name"]):
            c = cnt.setdefault(excl_brand(r["name"]), {})
            c[g] = c.get(g, 0) + 1
    try:
        cfg = json.loads(db.get_meta("excl_brand_cfg") or "{}")
    except Exception:
        cfg = {}
    out = []
    for i, b in enumerate([x for x, _ in EXCL_BRANDS] + ["Khác"]):
        c, s = cnt.get(b) or {}, cfg.get(b) or {}
        auto = max(sorted(c), key=c.get) if c else "excl_old"
        g = s.get("group") if s.get("group") in EXCL_LABEL else auto
        out.append({"code": b, "name": EXCL_BRAND_LABEL.get(b, b.upper()), "group": g, "group_label": EXCL_LABEL[g], "auto": auto,
                    "fixed": g != auto or s.get("group") in EXCL_LABEL, "hide": bool(s.get("hide")), "ci": i})
    return out


def save_excl_brands(brands):
    """Lưu thiết lập thương hiệu: {mã: {"group": "excl_new" | "excl_old" | "" (theo KiotViet), "hide": bool}}."""
    import json
    known = {x for x, _ in EXCL_BRANDS} | {"Khác"}
    cfg = {}
    for b, s in (brands or {}).items():
        if b not in known or not isinstance(s, dict):
            continue
        v = {}
        if s.get("group") in EXCL_LABEL:
            v["group"] = s["group"]
        if s.get("hide"):
            v["hide"] = True
        if v:
            cfg[b] = v
    db.set_meta("excl_brand_cfg", json.dumps(cfg, ensure_ascii=False))
    return cfg


def exclusive_top(from_d, to_d, sale=None, boss="all", limit=10, grp="all"):
    """Top khách theo từng dòng hàng độc quyền (KRLAB, NGHỆ 365, DERMAXILIC, EUNDAN VTM C…; dòng hàng = thương hiệu nhận
    từ tên hàng, như bảng "Theo thương hiệu"; cùng điều kiện với exclusive): mỗi dòng có tổng doanh thu, top `limit` khách
    kèm tỷ trọng doanh thu của khách trong tổng của dòng, và phần "khách khác". Dòng xếp theo doanh thu giảm dần.
    Mã có tên thuộc một dòng hàng (VD "Tinh Nghệ Today Curcumin 365", hàng MÓP) vẫn tính vào dòng đó dù trên KiotViet không gắn
    nhãn độc quyền; hàng tặng kèm ("hàng tặng Dermaxilic") không tính.
    Thương hiệu bị ẩn (thiết lập) không tính; grp = excl_new | excl_old chỉ lấy thương hiệu thuộc nhóm đó."""
    f, t = from_d + " 00:00:00", to_d + " 23:59:59"
    cm = cat_map()
    marks = [k for k, v in cm.items() if v in EXCL_LABEL] or ["-"]
    ph = ",".join("?" * len(marks))
    tm = "COALESCE(NULLIF(d.trade_mark,''), p.trade_mark, '')"
    sf, sp = _sale_filter(sale)
    bf = {"sale": " AND COALESCE(c.is_boss,0)=0", "boss": " AND COALESCE(c.is_boss,0)=1"}.get(boss, "")
    # mã thuộc dòng hàng theo tên (không phụ thuộc nhãn KiotViet), lọc bằng Python vì LIKE của SQLite không phân biệt hoa / thường tiếng Việt
    by_name = [r["id"] for r in db.rows("SELECT id, name FROM products")
               if excl_brand(r["name"]) != "Khác" and not is_gift(r["name"])] or [-1]
    rows = db.rows(f"""SELECT d.product_id pid, MAX(COALESCE(p.code, d.product_code)) pcode, MAX(COALESCE(p.name, d.product_name)) pname,
            MAX({tm}) tm, i.customer_id cid, MAX(COALESCE(c.code, i.customer_code)) ccode, MAX(COALESCE(c.name, i.customer_name)) cname,
            MAX({CUST_EXPR}) sale, SUM(d.quantity) qty, SUM(d.sub_total) rev
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
        LEFT JOIN customers c ON c.id=i.customer_id LEFT JOIN products p ON p.id=d.product_id
        WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ?
          AND ({tm} IN ({ph}) OR d.product_id IN ({",".join("?" * len(by_name))})) {sf} {bf}
        GROUP BY d.product_id, i.customer_id""", (f, t) + tuple(marks) + tuple(by_name) + sp)
    rows = [r for r in rows if not is_gift(r["pname"])]
    prods = {}
    for r in rows:
        b = excl_brand(r["pname"])
        P = prods.setdefault(b, {"code": b, "name": EXCL_BRAND_LABEL.get(b, b.upper()), "rev": 0, "qty": 0, "custs": {}, "items": set()})
        P["rev"] += r["rev"] or 0
        P["qty"] += r["qty"] or 0
        P["items"].add(r["pcode"])
        c = P["custs"].setdefault(r["cid"], {"id": r["cid"], "code": r["ccode"] or "", "name": r["cname"] or "(khách lẻ)", "sale": r["sale"],
                                            "qty": 0, "rev": 0})
        c["qty"] += r["qty"] or 0
        c["rev"] += r["rev"] or 0
    G = {g["code"]: g for g in excl_brand_groups()}
    for g in G.values():
        g["rev"] = prods[g["code"]]["rev"] if g["code"] in prods else 0
    prods = {b: P for b, P in prods.items() if not G[b]["hide"] and (grp not in EXCL_LABEL or G[b]["group"] == grp)}
    for b, P in prods.items():
        P.update(group=G[b]["group"], group_label=G[b]["group_label"], ci=G[b]["ci"])
    # khách × thương hiệu: tổng doanh thu của khách và phần ở từng dòng hàng
    allc, all_items = {}, set()
    for P in prods.values():
        all_items |= P["items"]
        for c in P["custs"].values():
            a = allc.setdefault(c["id"], {"id": c["id"], "code": c["code"], "name": c["name"], "sale": c["sale"], "qty": 0, "rev": 0, "by": {}})
            a["qty"] += c["qty"]
            a["rev"] += c["rev"]
            a["by"][P["code"]] = a["by"].get(P["code"], 0) + c["rev"]
    if prods:
        prods["__all__"] = {"code": "__all__", "name": {"excl_new": "TỔNG ĐỘC QUYỀN MỚI", "excl_old": "TỔNG ĐỘC QUYỀN CŨ"}.get(grp, "TỔNG TẤT CẢ THƯƠNG HIỆU"),
                            "group": "", "group_label": "", "ci": -1, "rev": sum(p["rev"] for p in prods.values()),
                            "qty": sum(p["qty"] for p in prods.values()), "items": all_items,
                            "custs": {k: {x: v[x] for x in ("id", "code", "name", "sale", "qty", "rev")} for k, v in allc.items()}}
    out = []
    for P in sorted(prods.values(), key=lambda x: (x["code"] != "__all__", x["group"] != "excl_new", x["code"] == "Khác", -x["rev"])):
        cs = sorted(P.pop("custs").values(), key=lambda x: -x["rev"])
        P["items"] = len(P["items"])                 # số mã hàng của dòng có bán trong kỳ
        for c in cs[:limit]:
            c["by"] = allc[c["id"]]["by"]            # cơ cấu thương hiệu của khách (mọi dòng hàng)
        tot = P["rev"] or 0
        for c in cs:
            c["share"] = round(c["rev"] / tot * 100, 1) if tot else 0
        rest = cs[limit:]
        P.update(customers=len(cs), top=cs[:limit], others={"n": len(rest), "qty": sum(c["qty"] for c in rest),
                                                               "rev": sum(c["rev"] for c in rest),
                                                               "share": round(sum(c["rev"] for c in rest) / tot * 100, 1) if tot else 0})
        out.append(P)
    total = out[0]["rev"] if out else 0                  # dòng "__all__" luôn đứng đầu
    for p in out:
        p["share"] = round(p["rev"] / total * 100, 1) if total else 0
    custs = sorted(allc.values(), key=lambda x: -x["rev"])
    for c in custs:
        c["share"] = round(c["rev"] / total * 100, 2) if total else 0
    return {"from": from_d, "to": to_d, "total": total, "products": out, "brands": [p["code"] for p in out if p["code"] != "__all__"],
            "customers": custs[:2000], "customers_n": len(custs), "grp": grp if grp in EXCL_LABEL else "all",
            "brand_cfg": sorted(G.values(), key=lambda g: (g["group"] != "excl_new", -g["rev"], g["ci"]))}


def exclusive(from_d, to_d, sale=None, boss="all"):
    """Doanh thu = mọi hoá đơn HOÀN THÀNH trong kỳ (kể cả đơn sửa .01), KHÔNG trừ hàng trả.
    Hàng trả và đơn huỷ chỉ hiện thêm cột để xem, không cộng / trừ vào doanh thu."""
    f, t = from_d + " 00:00:00", to_d + " 23:59:59"
    cm = cat_map()
    marks = [k for k, v in cm.items() if v in EXCL_LABEL]
    if not marks:
        marks = ["-"]
    ph = ",".join("?" * len(marks))
    tm = "COALESCE(NULLIF(d.trade_mark,''), p.trade_mark, '')"
    sf, sp = _sale_filter(sale)
    bf = {"sale": " AND COALESCE(c.is_boss,0)=0", "boss": " AND COALESCE(c.is_boss,0)=1"}.get(boss, "")
    rows = db.rows(f"""SELECT substr(i.purchase_date,1,7) ym, {CUST_EXPR} s, {tm} tm, d.product_id pid,
            MAX(COALESCE(p.code, d.product_code)) code, MAX(COALESCE(p.name, d.product_name)) name,
            SUM(d.quantity) qty, SUM(d.sub_total) rev, COUNT(DISTINCT i.id) ni,
            SUM(CASE WHEN COALESCE(c.is_boss,0)=1 THEN d.sub_total ELSE 0 END) boss_rev
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
        LEFT JOIN customers c ON c.id=i.customer_id LEFT JOIN products p ON p.id=d.product_id
        WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? AND {tm} IN ({ph}) {sf} {bf}
        GROUP BY 1,2,3,4""", (f, t) + tuple(marks) + sp)
    rets = db.rows(f"""SELECT substr(r.return_date,1,7) ym, {CUST_EXPR} s, {tm} tm, d.product_id pid,
            MAX(COALESCE(p.code, d.product_code)) code, MAX(COALESCE(p.name, d.product_name)) name,
            SUM(d.quantity) qty, SUM(d.sub_total) rev
        FROM return_details d JOIN returns r ON r.id=d.return_id LEFT JOIN customers c ON c.id=r.customer_id
        LEFT JOIN products p ON p.id=d.product_id
        WHERE r.return_date BETWEEN ? AND ? AND {tm} IN ({ph}) {sf} {bf} GROUP BY 1,2,3,4""", (f, t) + tuple(marks) + sp)
    cans = db.rows(f"""SELECT i.id iid, i.code inv, i.purchase_date d, i.customer_name cust, substr(i.purchase_date,1,7) ym, {CUST_EXPR} s,
            {tm} tm, d.product_id pid, MAX(COALESCE(p.code, d.product_code)) code, MAX(COALESCE(p.name, d.product_name)) name,
            SUM(d.quantity) qty, SUM(d.sub_total) rev
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
        LEFT JOIN customers c ON c.id=i.customer_id LEFT JOIN products p ON p.id=d.product_id
        WHERE i.status = 2 AND i.purchase_date BETWEEN ? AND ? AND {tm} IN ({ph}) {sf} {bf}
        GROUP BY i.id, d.product_id""", (f, t) + tuple(marks) + sp)
    custs = db.rows(f"""SELECT {tm} tm, COUNT(DISTINCT i.customer_id) n FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
        LEFT JOIN customers c ON c.id=i.customer_id LEFT JOIN products p ON p.id=d.product_id
        WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? AND {tm} IN ({ph}) {sf} {bf} GROUP BY 1""", (f, t) + tuple(marks) + sp)
    team_of = {r["sale"]: r["team"] for r in db.rows("SELECT sale, team FROM teams")}

    def blank():
        return {"new_qty": 0, "new_rev": 0, "old_qty": 0, "old_rev": 0, "qty": 0, "rev": 0,
                "ret_qty": 0, "ret_rev": 0, "can_rev": 0, "can_n": 0, "_can": set()}

    def add(o, g, q, v):
        k = "new" if g == "excl_new" else "old"
        o[k + "_qty"] += q
        o[k + "_rev"] += v
        o["qty"] += q
        o["rev"] += v

    def add_ret(o, q, v):
        o["ret_qty"] += q
        o["ret_rev"] += v

    def add_can(o, iid, v):
        o["can_rev"] += v
        o["_can"].add(iid)

    groups = {k: dict(blank(), key=k, label=l, codes=set(), customers=0) for k, l in EXCL_LABEL.items()}
    months, brands, prods, sales = {}, {}, {}, {}

    def month(ym):
        return months.setdefault(ym, dict(blank(), ym=ym))

    def brand(g, name, pid):
        b = excl_brand(name)
        B = brands.setdefault((g, b), dict(blank(), group=g, group_label=EXCL_LABEL[g], brand=b, codes=set()))
        return B

    def prod(g, r):
        return prods.setdefault(r["pid"], dict(blank(), code=r["code"], name=r["name"], group=g, group_label=EXCL_LABEL[g],
                                               brand=excl_brand(r["name"]), invoices=0))

    def person(s):
        return sales.setdefault(s, dict(blank(), sale=s, team=team_of.get(s) or "Chưa xếp team", boss_rev=0, by_month={}))

    for r in rows:
        g, q, v = cm[r["tm"]], r["qty"] or 0, r["rev"] or 0
        G = groups[g]
        add(G, g, q, v)
        G["codes"].add(r["pid"])
        add(month(r["ym"]), g, q, v)
        B = brand(g, r["name"], r["pid"])
        add(B, g, q, v)
        B["codes"].add(r["pid"])
        P = prod(g, r)
        add(P, g, q, v)
        P["invoices"] += r["ni"]
        S = person(r["s"])
        add(S, g, q, v)
        S["boss_rev"] += r["boss_rev"] or 0
        add(S["by_month"].setdefault(r["ym"], blank()), g, q, v)
    for r in rets:
        g, q, v = cm[r["tm"]], r["qty"] or 0, r["rev"] or 0
        S = person(r["s"])
        for o in (groups[g], month(r["ym"]), brand(g, r["name"], r["pid"]), prod(g, r), S, S["by_month"].setdefault(r["ym"], blank())):
            add_ret(o, q, v)
    # đơn huỷ: có đơn sửa thay thế (cùng mã gốc, đuôi .01 .02 … lớn hơn) hay không
    base = lambda c: re.sub(r"\.\d+$", "", c or "")
    suf = lambda c: int(c.rsplit(".", 1)[1]) if re.search(r"\.\d+$", c or "") else 0
    later = {}
    bases = sorted({base(r["inv"]) for r in cans})
    for i in range(0, len(bases), 400):
        part = bases[i:i + 400]
        for x in db.rows(f"SELECT code, status FROM invoices WHERE {' OR '.join(['code=? OR code LIKE ?'] * len(part))}",
                         tuple(v for b in part for v in (b, b + ".%"))):
            later.setdefault(base(x["code"]), []).append(x)
    clist = {}
    for r in cans:
        g, q, v = cm[r["tm"]], r["qty"] or 0, r["rev"] or 0
        S = person(r["s"])
        for o in (groups[g], month(r["ym"]), brand(g, r["name"], r["pid"]), prod(g, r), S, S["by_month"].setdefault(r["ym"], blank())):
            add_can(o, r["iid"], v)
        C = clist.get(r["iid"])
        if not C:
            rep = sorted((x for x in later.get(base(r["inv"]), []) if suf(x["code"]) > suf(r["inv"])),
                         key=lambda x: (x["status"] != 1, -suf(x["code"])))
            C = clist[r["iid"]] = {"code": r["inv"], "date": r["d"], "customer": r["cust"], "sale": r["s"],
                                   "qty": 0, "rev": 0, "replaced_by": rep[0]["code"] if rep else ""}
        C["qty"] += q
        C["rev"] += v
    for r in custs:
        groups[cm[r["tm"]]]["customers"] += r["n"]
    teams = {}
    for S in sales.values():
        T = teams.setdefault(S["team"], dict(blank(), team=S["team"], boss_rev=0, sales=[]))
        for k in ("new_qty", "new_rev", "old_qty", "old_rev", "qty", "rev", "ret_qty", "ret_rev", "can_rev", "boss_rev"):
            T[k] += S[k]
        T["_can"] |= S["_can"]
        T["sales"].append(S)
    total = blank()
    for G in groups.values():
        for k in ("new_qty", "new_rev", "old_qty", "old_rev", "qty", "rev", "ret_qty", "ret_rev", "can_rev"):
            total[k] += G[k]
        total["_can"] |= G["_can"]

    def done(o):
        o["can_n"] = len(o.pop("_can", set()))
        if "codes" in o:
            o["products"] = len(o.pop("codes"))
        for m in (o.get("by_month") or {}).values():
            done(m)
        return o

    for coll in (groups.values(), months.values(), brands.values(), prods.values(), sales.values(), teams.values()):
        for o in coll:
            done(o)
    done(total)
    for P in prods.values():
        P["price"] = round(P["rev"] / P["qty"]) if P["qty"] else 0
    for T in teams.values():
        T["sales"].sort(key=lambda s: -s["rev"])
    cl = sorted(clist.values(), key=lambda c: c["date"] or "")
    return {"from": from_d, "to": to_d, "groups": [groups["excl_new"], groups["excl_old"]], "total": total,
            "months": [months[k] for k in sorted(months)],
            "brands": sorted(brands.values(), key=lambda b: (b["group"], -b["rev"])),
            "products": sorted(prods.values(), key=lambda p: (p["group"], -p["rev"])),
            "teams": sorted(teams.values(), key=lambda x: (x["team"] in ("Chưa xếp team", "Khác", "Kế toán"), -x["rev"])),
            "cancelled": cl, "cancelled_replaced": sum(1 for c in cl if c["replaced_by"]), "marks": marks}


# ---------------------------------------------------------------------------
# TỈ TRỌNG HÀNG HOÁ (Hàng hoá → tab Tỉ trọng hàng hoá): tổng → ĐQ mới / ĐQ cũ / thông thường / tồn lâu → thương hiệu → mã hàng,
#   kỳ đang xem và kỳ trước cùng số ngày. Nhóm hàng theo nhãn hiệu KiotViet của từng dòng (ánh xạ ở Cài đặt), thương hiệu nhận từ
#   tên hàng (chỉ trong hai nhóm độc quyền, giữ theo nhãn của từng mã: một thương hiệu có thể có ở cả ĐQ mới lẫn ĐQ cũ) — như
#   exclusive(). Tiền = tiền hàng các dòng > 0đ trên hoá đơn hoàn thành, chưa trừ hàng trả; số lượng tính trên chính các dòng đó
#   (dòng 0đ / hàng tặng không tính cả tiền lẫn số lượng). Không áp thiết lập ẩn / đổi nhóm thương hiệu của trang Khách mục tiêu.
# ---------------------------------------------------------------------------
MIX_GROUPS = (("excl_new", "Độc quyền mới"), ("excl_old", "Độc quyền cũ"), ("normal", "Hàng thông thường"),
              ("slow", "Tồn lâu – cận date"))
MIX_OTHER_BRAND = "Thương hiệu khác"         # tên hiện của thương hiệu "Khác" (tên hàng không khớp thương hiệu nào)


def _qty(x):
    """Số lượng: nguyên thì trả int, có lẻ (kg, lít…) thì làm tròn 3 chữ số cho khỏi sai số cộng số thực."""
    x = round(float(x or 0), 3)
    return int(x) if x.is_integer() else x


def product_mix(from_d, to_d, sale=None, boss="all"):
    """Tỉ trọng hàng hoá: 4 nhóm theo thứ tự cố định (MIX_GROUPS, nhóm không có số vẫn trả về với số 0); nhóm độc quyền chia
    theo thương hiệu → mã hàng, nhóm khác chia thẳng theo mã hàng. Mỗi mức có rev / qty kỳ này và prev_rev / prev_qty kỳ trước
    (reports._period: cùng số ngày ngay trước); mã chỉ bán ở một trong hai kỳ vẫn có dòng. items = số mã có bán trong kỳ.
    Số của mỗi mức là tổng của các dòng con đã làm tròn, nên con luôn cộng đúng bằng cha. sale / boss lọc như exclusive()."""
    f, t, pf, pt = _period(from_d, to_d)
    cm = cat_map()
    valid = {k for k, _ in CAT_KEYS}
    tm = "COALESCE(NULLIF(d.trade_mark,''), p.trade_mark, '')"
    sf, sp = _sale_filter(sale)
    bf = {"sale": " AND COALESCE(c.is_boss,0)=0", "boss": " AND COALESCE(c.is_boss,0)=1"}.get(boss, "")
    sql = f"""SELECT {tm} tm, d.product_id pid, MAX(COALESCE(p.code, d.product_code)) code, MAX(COALESCE(p.name, d.product_name)) name,
            SUM(d.quantity) qty, SUM(d.sub_total) rev
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
        LEFT JOIN customers c ON c.id=i.customer_id LEFT JOIN products p ON p.id=d.product_id
        WHERE {INV_OK} AND i.purchase_date BETWEEN ? AND ? AND d.sub_total > 0 {sf} {bf}
        GROUP BY 1, COALESCE(d.product_id, 'code:' || COALESCE(d.product_code, ''))"""   # dòng thiếu mã KiotViet: tách theo mã hàng
    order = [b for b, _ in EXCL_BRANDS] + ["Khác"]
    prods = {k: {} for k, _ in MIX_GROUPS}          # nhóm -> mã hàng -> dòng (một mã có thể nằm ở hai nhóm nếu nhãn từng dòng khác nhau)
    seen = {"": set(), "prev_": set()}               # mã có bán trong từng kỳ (đếm một lần dù nằm ở hai nhóm)
    for pre, a, b in (("", f, t), ("prev_", pf, pt)):
        for r in db.rows(sql, (a, b) + sp):
            g = cm.get(r["tm"] or "", "normal")
            g = g if g in valid else "normal"
            key = r["pid"] if r["pid"] is not None else "code:" + str(r["code"] or "")
            P = prods[g].get(key)
            if P is None:
                P = prods[g][key] = {"pid": r["pid"], "code": r["code"] or "", "name": r["name"] or r["code"] or "",
                                     "brand": excl_brand(r["name"]) if g in EXCL_LABEL else "",
                                     "rev": 0.0, "qty": 0.0, "prev_rev": 0.0, "prev_qty": 0.0}
            P[pre + "rev"] += r["rev"] or 0
            P[pre + "qty"] += r["qty"] or 0
            seen[pre].add(key)

    def roll(L):
        return {"rev": sum(x["rev"] for x in L), "qty": _qty(sum(x["qty"] for x in L)), "items": sum(1 for x in L if x["rev"] > 0),
                "prev_rev": sum(x["prev_rev"] for x in L), "prev_qty": _qty(sum(x["prev_qty"] for x in L)),
                "prev_items": sum(1 for x in L if x["prev_rev"] > 0)}

    def by_rev(x):
        return -x["rev"], -x["prev_rev"], x.get("name") or ""

    groups = []
    for k, label in MIX_GROUPS:
        P = []
        for x in prods[k].values():
            x.update(rev=round(x["rev"]), prev_rev=round(x["prev_rev"]), qty=_qty(x["qty"]), prev_qty=_qty(x["prev_qty"]))
            P.append(x)
        P.sort(key=by_rev)
        G = {"key": k, "label": label, **roll(P), "brands": [], "products": P}
        if k in EXCL_LABEL:
            by = {}
            for x in P:
                by.setdefault(x["brand"], []).append(x)
            G["brands"] = sorted(({"code": b, "name": MIX_OTHER_BRAND if b == "Khác" else b, "ci": order.index(b), **roll(L), "products": L}
                                  for b, L in by.items()), key=by_rev)
        groups.append(G)
    total = {"rev": sum(g["rev"] for g in groups), "qty": _qty(sum(g["qty"] for g in groups)), "items": len(seen[""])}
    prev_total = {"rev": sum(g["prev_rev"] for g in groups), "qty": _qty(sum(g["prev_qty"] for g in groups)), "items": len(seen["prev_"])}
    return {"from": from_d, "to": to_d, "prev_from": pf[:10], "prev_to": pt[:10], "total": total, "prev_total": prev_total,
            "groups": groups, "brand_order": order}
