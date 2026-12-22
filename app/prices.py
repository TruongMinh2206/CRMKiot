"""Giá riêng: bảng giá theo nhóm khách (Chung, A2, Megalive, A1, A, VVIP/VIP) và giá riêng từng khách (khách live / sỉ chạy
hàng độc quyền). Nạp MỘT LẦN từ sheet kế toán (dán bảng), sau đó quản lý sửa thẳng trên CRM: giá riêng từng khách, thêm / bỏ
khách, bảng giá nền riêng của khách, giá các bảng nhóm. Không đọc lại sheet nữa.
Meta: price_book (bảng giá + giá riêng), price_group_map (nhóm khách KiotViet → bảng giá), price_cust_tier (bảng giá nền đặt
riêng cho từng khách). Khách thuộc nhiều nhóm → bảng rẻ nhất. CRM chỉ đọc KiotViet."""
import json
import logging
import re
import threading

from fastapi import APIRouter, Depends, HTTPException, Request, Query

from . import db, reports, work
from .main_auth import current_user, is_mgr, scope

log = logging.getLogger("prices")
router = APIRouter(prefix="/api/prices")
CODE_RE = re.compile(r"SP\d{3,}")
CUST_RE = re.compile(r"KH\w{3,}")
_lock = threading.Lock()


def _proposal(name):
    """Hàng đề xuất chưa duyệt (VD "GIÁ KHÁCH LIVE TIỀM NĂNG (XIN SẾP DUYỆT)") không phải bảng giá nhóm."""
    up = (name or "").upper()
    return "TIỀM NĂNG" in up or "DUYỆT" in up


# ---------------------------------------------------------------------------
# Đọc bảng giá từ sheet
# ---------------------------------------------------------------------------
def _num(s):
    """'1.680' (nghìn đồng, phần bảng giá nhóm) → 1 680 000; '550.000' (đồng, phần khách) → 550 000."""
    d = re.sub(r"[^\d]", "", str(s or ""))
    if not d:
        return None
    v = int(d)
    return v * 1000 if v < 10000 else v


def _cell(rows, r, c):
    if r is None or c is None or r < 0 or r >= len(rows) or c < 0 or c >= len(rows[r]):
        return ""
    return str(rows[r][c] or "").strip()


def _find(rows, label, start=0):
    for r in range(start, len(rows)):
        for c, v in enumerate(rows[r]):
            if str(v or "").strip().upper() == label:
                return r, c
    return None, None


def _words(s):
    return {w for w in re.findall(r"\w{4,}", (s or "").lower()) if w not in ("tint",)}


def parse(rows):
    """Bảng sheet → {products, tiers, custom}. Phần trên: hàng "MÃ SP" (thương hiệu ở hàng trên, tên ở hàng dưới) rồi các hàng
    "GIÁ …" / "BẢNG GIÁ …" (nghìn đồng). Phần dưới: hàng tiêu đề "MÃ KH", hàng mã hàng (SP…), hàng tên hàng, rồi mỗi khách một hàng."""
    rows = [[str(x or "") for x in r] for r in rows]
    width = max((len(r) for r in rows), default=0)
    hr, hc = _find(rows, "MÃ SP")
    if hr is None:
        raise ValueError("Không thấy ô “MÃ SP” — hàng mã sản phẩm của bảng giá")
    prods, brand = [], ""
    for c in range(hc + 1, width):
        brand = _cell(rows, hr - 1, c) or brand
        code, name = _cell(rows, hr, c), _cell(rows, hr + 1, c)
        if not code and not name:
            continue
        is_code = bool(CODE_RE.fullmatch(code.upper()))
        prods.append({"col": c, "key": code.upper() if is_code else (code or name), "code": code.upper() if is_code else "",
                      "name": name or code, "brand": brand,
                      "vat": _cell(rows, hr + 2, c).upper() == "TRUE" if _cell(rows, hr + 2, hc).upper() == "VAT" else None})
    kr, kc = _find(rows, "MÃ KH")
    tiers = []
    for r in range(hr + 1, kr if kr is not None else len(rows)):
        lab = _cell(rows, r, hc)
        up = lab.upper()
        if "GIÁ" not in up or "CHÊNH" in up or _proposal(up):
            continue
        p = {x["key"]: v for x in prods if (v := _num(_cell(rows, r, x["col"])))}
        if p:
            tiers.append({"name": lab, "prices": p})
    custom = []
    if kr is not None:
        hdr = [x.strip().upper() for x in rows[kr]]
        name_c = hdr.index("TÊN KH") if "TÊN KH" in hdr else kc + 1
        grp_c = hdr.index("NHÓM KH") if "NHÓM KH" in hdr else None
        code_r = next((r for r in range(kr, min(kr + 6, len(rows))) if sum(bool(CODE_RE.fullmatch(v.strip().upper())) for v in rows[r]) >= 3), None)
        owner_c = next((c for r in range(kr, min(kr + 6, len(rows))) for c, v in enumerate(rows[r]) if v.strip().upper() == "NGƯỜI PHỤ TRÁCH"), None)
        if code_r is not None:
            name_r = code_r + 1
            start = max(x for x in (kc, name_c, grp_c, owner_c) if x is not None) + 1
            cols, loose = {}, []
            known = {p["key"] for p in prods}
            for c in range(start, width):
                code, nm = _cell(rows, code_r, c).upper(), _cell(rows, name_r, c)
                if CODE_RE.fullmatch(code):
                    cols[c] = code
                    if code not in known:
                        prods.append({"col": None, "key": code, "code": code, "name": nm, "brand": "", "vat": None})
                        known.add(code)
                elif nm:
                    loose.append((c, nm))
            # cột không có mã (son Tiptoe…): ghép với hàng cùng tên ở bảng giá nhóm; còn đúng một cặp thì ghép với nhau
            free = [p for p in prods if not p["code"]]
            left = []
            for c, nm in loose:
                p = next((p for p in free if _words(p["name"]) & _words(nm)), None)
                if p:
                    cols[c] = p["key"]
                    free.remove(p)
                else:
                    left.append((c, nm))
            if len(left) == 1 and len(free) == 1:
                cols[left[0][0]] = free[0]["key"]
            else:
                for c, nm in left:
                    cols[c] = nm
                    prods.append({"col": None, "key": nm, "code": "", "name": nm, "brand": "", "vat": None})
            for p in prods:                       # tên đầy đủ hơn ở phần khách (VD "Son Tint Blurlet") ghi kèm
                alt = next((_cell(rows, name_r, c) for c, k in cols.items() if k == p["key"]), "")
                if alt and alt.lower() != p["name"].lower():
                    p["alt"] = alt
            for r in range(name_r + 1, len(rows)):
                code = _cell(rows, r, kc).upper()
                if not CUST_RE.fullmatch(code):
                    continue
                pr = {k: v for c, k in cols.items() if (v := _num(_cell(rows, r, c)))}
                custom.append({"code": code, "name": _cell(rows, r, name_c), "group": _cell(rows, r, grp_c),
                               "owner": _cell(rows, r, owner_c), "prices": pr})
    if not tiers and not custom:
        raise ValueError("Không đọc được bảng giá nào — kiểm tra lại sheet")
    for p in prods:
        p.pop("col", None)
    return {"products": prods, "tiers": tiers, "custom": custom}


def book():
    try:
        B = json.loads(db.get_meta("price_book") or "null") or {}
    except ValueError:
        return {}
    if B.get("tiers"):
        B["tiers"] = [t for t in B["tiers"] if not _proposal(t["name"])]   # bảng nạp trước khi bỏ hàng đề xuất
    return B


def _save(b, source, who):
    b.update(at=work._iso(work.now()), source=source, by=who)
    db.set_meta("price_book", json.dumps(b, ensure_ascii=False))
    return b


# ---------------------------------------------------------------------------
# Nhóm khách KiotViet → bảng giá
# ---------------------------------------------------------------------------
def _groups(s):
    return [g.strip() for g in str(s or "").split("|") if g.strip()]


def _default_tier(group, names):
    g = group.lower().replace(".", " ").strip()
    if "vip" in g:
        return next((n for n in names if "VIP" in n.upper()), None)
    m = re.search(r"\b(a\d?)$", g)                      # "Nhóm Khách A1" → "GIÁ A1"
    if m:
        tok = m.group(1).upper()
        return next((n for n in names if re.search(rf"\bGIÁ {tok}$", n.upper())), None)
    return None


def group_map(B=None):
    """{nhóm khách: tên bảng giá | None (bảng chung)} — thiết lập trên trang, chưa đặt thì đoán theo tên (VIP → bảng VIP, A1 → GIÁ A1…)."""
    B = B if B is not None else book()
    names = [t["name"] for t in B.get("tiers", [])]
    try:
        saved = json.loads(db.get_meta("price_group_map") or "{}")
    except ValueError:
        saved = {}
    out = {}
    for r in db.rows("SELECT DISTINCT groups FROM customers WHERE COALESCE(groups,'')<>''"):
        for g in _groups(r["groups"]):
            out[g] = saved[g] if saved.get(g) in names else (None if g in saved else _default_tier(g, names))
    return out


def _base(B):
    names = [t["name"] for t in B.get("tiers", [])]
    return next((n for n in names if "CHUNG" in n.upper()), names[0] if names else None)


def tier_of(groups, gm, B):
    """Bảng giá của khách theo nhóm KiotViet: thuộc nhiều nhóm thì lấy bảng rẻ nhất (bảng nằm dưới trong sheet)."""
    rank = {t["name"]: i for i, t in enumerate(B.get("tiers", []))}
    got = [gm.get(g) for g in _groups(groups) if gm.get(g) in rank]
    return max(got, key=rank.get) if got else _base(B)


def cust_tiers(B=None):
    """{mã KH: tên bảng giá} — bảng giá nền đặt riêng cho từng khách trên CRM (ưu tiên hơn nhóm khách KiotViet)."""
    names = {t["name"] for t in (B if B is not None else book()).get("tiers", [])}
    try:
        v = json.loads(db.get_meta("price_cust_tier") or "{}")
    except ValueError:
        v = {}
    return {k: t for k, t in v.items() if t in names}


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def _scope_sql(user, sale):
    return reports._sale_filter(scope(user, sale))


@router.get("")
def overview(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, user=Depends(current_user)):
    B = book()
    gm = group_map(B)
    f, t = (from_d or work.now().strftime("%Y-%m-01")) + " 00:00:00", (to_d or work.now().strftime("%Y-%m-%d")) + " 23:59:59"
    sf, sp = _scope_sql(user, sale)
    ov = cust_tiers(B)
    cust_codes = {c["code"]: c for c in B.get("custom", [])}
    rev = {r["cid"]: r for r in db.rows(f"""SELECT i.customer_id cid, SUM({reports.REV}) rev, COUNT(*) n FROM invoices i
                                            WHERE {reports.INV_OK} AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (f, t))}
    rows = []
    for c in db.rows(f"""SELECT c.id, c.code, c.name, c.groups, COALESCE(c.is_boss,0) boss, {reports.sale_expr()} sale FROM customers c
                         WHERE COALESCE(c.is_active,1)=1 AND (COALESCE(c.total_invoiced,0)>0 OR COALESCE(c.groups,'')<>'' OR c.code IN
                         ({','.join('?' * len(cust_codes)) or "''"})) {sf} ORDER BY c.name""", tuple(cust_codes) + sp):
        r = rev.get(c["id"]) or {}
        rows.append({"id": c["id"], "code": c["code"], "name": c["name"], "sale": c["sale"], "boss": bool(c["boss"]), "groups": c["groups"] or "",
                     "tier": ov.get(c["code"]) or tier_of(c["groups"], gm, B), "tier_set": c["code"] in ov,
                     "custom": c["code"] in cust_codes, "rev": r.get("rev") or 0, "n": r.get("n") or 0})
    byc = {r["code"]: r for r in rows}
    # 15 khách giá riêng: doanh thu, hàng bán chạy (chỉ những khách người xem được)
    keys = {p["code"] for p in B.get("products", []) if p["code"]}
    cust = []
    for x in B.get("custom", []):
        r = byc.get(x["code"])
        if not r:
            continue
        cust.append(dict(r, sheet_name=x["name"], sheet_group=x.get("group") or "", owner=x.get("owner") or "", n_prices=len(x["prices"]),
                         crm=bool(x.get("crm")), edited_by=x.get("by"), edited_at=x.get("at")))
    ids = [c["id"] for c in cust] or [-1]
    top = db.rows(f"""SELECT COALESCE(p.code, d.product_code) code, MAX(COALESCE(p.name, d.product_name)) name, SUM(d.quantity) qty, SUM(d.sub_total) rev,
                             SUM(CASE WHEN COALESCE(c.is_boss,0)=1 THEN d.sub_total ELSE 0 END) boss_rev, COUNT(DISTINCT i.customer_id) custs
                      FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id LEFT JOIN products p ON p.id=d.product_id
                      LEFT JOIN customers c ON c.id=i.customer_id
                      WHERE {reports.INV_OK} AND i.purchase_date BETWEEN ? AND ? AND i.customer_id IN ({','.join('?' * len(ids))})
                      GROUP BY 1 ORDER BY rev DESC LIMIT 30""", (f, t, *ids))
    in_book = {r["cid"]: r["rev"] for r in db.rows(f"""SELECT i.customer_id cid, SUM(d.sub_total) rev FROM invoice_details d
                      JOIN invoices i ON i.id=d.invoice_id LEFT JOIN products p ON p.id=d.product_id
                      WHERE {reports.INV_OK} AND i.purchase_date BETWEEN ? AND ? AND i.customer_id IN ({','.join('?' * len(ids))})
                        AND COALESCE(p.code, d.product_code) IN ({','.join('?' * len(keys)) or "''"}) GROUP BY 1""", (f, t, *ids, *keys))}
    for c in cust:
        c["rev_book"] = in_book.get(c["id"], 0)
        c["tier_name"] = c.pop("tier")
    for r in top:
        r["in_book"] = r["code"] in keys
    try:
        saved = json.loads(db.get_meta("price_group_map") or "{}")
    except ValueError:
        saved = {}
    gcount = {}
    for r in rows:
        for g in _groups(r["groups"]):
            gcount[g] = gcount.get(g, 0) + 1
    return {"from": f[:10], "to": t[:10], "has_book": bool(B.get("tiers") or B.get("custom")), "at": B.get("at"), "source": B.get("source"),
            "products": B.get("products", []), "tiers": [{"name": x["name"], "n": len(x["prices"])} for x in B.get("tiers", [])],
            "base": _base(B), "custom": cust, "custom_total": len(B.get("custom", [])), "top": top, "customers": rows,
            "groups": sorted(({"group": g, "n": n, "tier": gm.get(g), "set": g in saved} for g, n in gcount.items()), key=lambda x: -x["n"]),
            "can_edit": is_mgr(user), "edited": bool(B.get("edited")), "edited_at": B.get("edited_at"), "edited_by": B.get("edited_by")}


@router.get("/customer/{key}")
def customer(key: str, from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), user=Depends(current_user)):
    """Bảng giá từng sản phẩm của một khách: giá áp dụng (riêng / theo bảng nhóm), so với giá VIP và giá chung, giá bán thực tế trong kỳ."""
    B = book()
    sf, sp = _scope_sql(user, None)
    c = db.one(f"""SELECT c.id, c.code, c.name, c.groups, COALESCE(c.is_boss,0) boss, {reports.sale_expr()} sale FROM customers c
                   WHERE {'c.id=?' if key.isdigit() else 'c.code=?'} {sf}""", (int(key) if key.isdigit() else key, *sp))   # mã số khách hoặc mã KH
    if not c:
        raise HTTPException(404, "Không có khách này hoặc bạn không xem được khách này")
    tiers = {x["name"]: x["prices"] for x in B.get("tiers", [])}
    auto = tier_of(c["groups"], group_map(B), B)
    tier = cust_tiers(B).get(c["code"]) or auto
    vip = next((n for n in tiers if "VIP" in n.upper()), None)
    base = _base(B)
    cx = next((x for x in B.get("custom", []) if x["code"] == c["code"]), None)
    f, t = (from_d or work.now().strftime("%Y-%m-01")) + " 00:00:00", (to_d or work.now().strftime("%Y-%m-%d")) + " 23:59:59"
    sold = {r["code"]: r for r in db.rows(f"""SELECT COALESCE(p.code, d.product_code) code, SUM(d.quantity) qty, SUM(d.sub_total) rev
                      FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id LEFT JOIN products p ON p.id=d.product_id
                      WHERE {reports.INV_OK} AND i.customer_id=? AND i.purchase_date BETWEEN ? AND ? GROUP BY 1""", (c["id"], f, t))}
    names = {r["code"]: r["name"] for r in db.rows("SELECT code, name FROM products WHERE code IS NOT NULL")}
    out = []
    for p in B.get("products", []):
        k = p["key"]
        own = (cx or {}).get("prices", {}).get(k)
        tp = tiers.get(tier, {}).get(k)
        s = sold.get(p["code"]) if p["code"] else None
        out.append({"key": k, "code": p["code"], "name": names.get(p["code"]) or p.get("alt") or p["name"], "short": p["name"], "brand": p["brand"],
                    "vat": p.get("vat"), "price": own or tp, "own": own, "src": "riêng" if own else tier, "tier_price": tp,
                    "vip": tiers.get(vip, {}).get(k) if vip else None, "base": tiers.get(base, {}).get(k) if base else None,
                    "qty": (s or {}).get("qty") or 0, "rev": (s or {}).get("rev") or 0,
                    "avg": round(s["rev"] / s["qty"]) if s and s["qty"] else None})
    return {"customer": dict(c, boss=bool(c["boss"])), "tier": tier, "tier_auto": auto, "tier_set": c["code"] in cust_tiers(B),
            "tiers": list(tiers), "vip": vip, "base": base, "custom": cx, "rows": out, "can_edit": is_mgr(user), "from": f[:10], "to": t[:10]}


def _need_mgr(user):
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ người có quyền quản lý dữ liệu được nạp / sửa bảng giá")


@router.post("/import")
async def import_paste(request: Request, user=Depends(current_user)):
    """Nạp bảng giá MỘT LẦN: dán cả sheet (Ctrl+A, Ctrl+C). Đã có bảng giá thì không nạp đè — sửa trên CRM."""
    _need_mgr(user)
    b = await request.json()
    if book().get("tiers") or book().get("custom"):
        raise HTTPException(409, "Đã có bảng giá trên CRM — sửa giá, thêm khách ngay trên CRM, không nạp lại từ sheet")
    rows = [line.split("\t") for line in str(b.get("text") or "").replace("\r", "").split("\n")]
    try:
        B = _save(parse(rows), "paste", user["username"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "tiers": len(B["tiers"]), "custom": len(B["custom"]), "products": len(B["products"])}


@router.post("/map")
async def save_map(request: Request, user=Depends(current_user)):
    """{map: {nhóm khách: tên bảng giá | "" | "auto"}} — "" = bảng giá chung, "auto" = đoán theo tên nhóm (VIP → bảng VIP…)."""
    _need_mgr(user)
    b = await request.json()
    names = {t["name"] for t in book().get("tiers", [])}
    m = {str(g): (v if v in names else None) for g, v in (b.get("map") or {}).items() if str(g).strip() and v != "auto"}   # auto = đoán theo tên
    db.set_meta("price_group_map", json.dumps(m, ensure_ascii=False))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Sửa trên CRM (quản lý dữ liệu)
# ---------------------------------------------------------------------------
def _money(v):
    d = re.sub(r"[^\d]", "", str(v if v is not None else ""))
    return int(d) if d and int(d) > 0 else None


def _edit(fn, who):
    """Đọc – sửa – ghi bảng giá dưới khoá; đánh dấu đã sửa trên CRM (từ đây không tự đọc lại sheet)."""
    with _lock:
        B = book()
        if not B.get("tiers") and not B.get("custom"):
            raise HTTPException(400, "Chưa có bảng giá — nạp từ Google Sheet trước")
        fn(B)
        B.update(edited=True, edited_at=work._iso(work.now()), edited_by=who)
        db.set_meta("price_book", json.dumps(B, ensure_ascii=False))
    return B


def _cust_row(code):
    c = db.one("SELECT id, code, name FROM customers WHERE code=?", (code,))
    if not c:
        raise HTTPException(404, "Không có khách này trên KiotViet")
    return c


@router.post("/customer/{code}/prices")
async def set_prices(code: str, request: Request, user=Depends(current_user)):
    """Đặt giá riêng của một khách: {prices: {mã hàng: giá | "" (bỏ)}, owner?}. Khách chưa có trong danh sách thì thêm vào."""
    _need_mgr(user)
    b = await request.json()
    c = _cust_row(code)

    def fn(B):
        keys = {p["key"] for p in B.get("products", [])}
        L = B.setdefault("custom", [])
        x = next((x for x in L if x["code"] == c["code"]), None)
        if not x:
            x = {"code": c["code"], "name": c["name"], "group": "", "owner": "", "prices": {}, "crm": True}
            L.append(x)
        for k, v in (b.get("prices") or {}).items():
            if k not in keys:
                continue
            m = _money(v)
            if m:
                x["prices"][k] = m
            else:
                x["prices"].pop(k, None)
        if "owner" in b:
            x["owner"] = str(b.get("owner") or "").strip()[:80]
        x.update(by=user["username"], at=work._iso(work.now()))
    B = _edit(fn, user["username"])
    x = next(x for x in B["custom"] if x["code"] == c["code"])
    return {"ok": True, "n": len(x["prices"])}


@router.post("/customer/{code}/remove")
async def remove_customer(code: str, user=Depends(current_user)):
    """Bỏ khách khỏi danh sách giá riêng (khách quay về bảng giá nền)."""
    _need_mgr(user)
    _edit(lambda B: B.update(custom=[x for x in B.get("custom", []) if x["code"] != code]), user["username"])
    return {"ok": True}


@router.post("/customer/{code}/tier")
async def set_tier(code: str, request: Request, user=Depends(current_user)):
    """Bảng giá nền riêng của khách: {tier: tên bảng giá | "" (theo nhóm khách KiotViet)}."""
    _need_mgr(user)
    b = await request.json()
    _cust_row(code)
    names = {t["name"] for t in book().get("tiers", [])}
    t = str(b.get("tier") or "")
    if t and t not in names:
        raise HTTPException(400, "Không có bảng giá này")
    with _lock:
        try:
            v = json.loads(db.get_meta("price_cust_tier") or "{}")
        except ValueError:
            v = {}
        if t:
            v[code] = t
        else:
            v.pop(code, None)
        db.set_meta("price_cust_tier", json.dumps(v, ensure_ascii=False))
    return {"ok": True}


@router.post("/tiers")
async def set_tiers(request: Request, user=Depends(current_user)):
    """Sửa giá các bảng giá nhóm: {tiers: {tên bảng: {mã hàng: giá | "" (bỏ)}}}."""
    _need_mgr(user)
    b = await request.json()

    def fn(B):
        keys = {p["key"] for p in B.get("products", [])}
        B["tiers"] = [t for t in B.get("tiers", []) if not _proposal(t["name"])]
        for t in B.get("tiers", []):
            for k, v in ((b.get("tiers") or {}).get(t["name"]) or {}).items():
                if k not in keys:
                    continue
                m = _money(v)
                if m:
                    t["prices"][k] = m
                else:
                    t["prices"].pop(k, None)
    _edit(fn, user["username"])
    return {"ok": True}


@router.get("/book")
def get_book(user=Depends(current_user)):
    """Bảng giá nhóm đầy đủ (để sửa trên CRM)."""
    _need_mgr(user)
    B = book()
    return {"products": B.get("products", []), "tiers": B.get("tiers", [])}
