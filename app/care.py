"""Chăm sóc & mở rộng khách: chân dung khách hàng · chiến dịch tặng quà · chiến dịch đi tương tác."""
import json
import re
import time
import unicodedata
from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from . import db
from .main_auth import current_user, scope, allowed, is_mgr, team_names
from .reports import sale_expr

router = APIRouter(prefix="/api/care")

# Các mục của bảng Chân dung khách hàng (theo file "CHÂN DUNG KHÁCH HÀNG" của phòng sale)
PF = [("group", "Nhóm khách", "Chung"), ("address", "Địa chỉ", "Chung"), ("area", "Khu vực", "Chung"),
      ("ctype", "Phân loại (công ty / HKD)", "Chung"), ("tax", "Mã số thuế", "Chung"), ("company", "Tên công ty / HKD", "Chung"),
      ("email", "Email", "Chung"), ("birth", "Ngày sinh", "Chung"), ("age", "Độ tuổi", "Chung"), ("gender", "Giới tính", "Chung"),
      ("care_channel", "Kênh công ty chăm khách", "Kênh"), ("care_link", "Link nhóm chăm", "Kênh"),
      ("sell_channel", "Khách bán hàng qua kênh", "Kênh"), ("sell_link", "Link kênh bán", "Kênh"),
      ("kpi", "KPI", "Mua hàng"), ("dtype", "Data", "Mua hàng"), ("status", "Tình trạng hiện tại", "Mua hàng"),
      ("freq", "Tần suất lấy hàng", "Mua hàng"), ("order_value", "Giá trị đơn", "Mua hàng"),
      ("items", "Mặt hàng hay lấy + sản lượng", "Mua hàng"),
      ("portrait", "Chân dung khách", "Chân dung"), ("goods", "Hàng hoá (lấy luôn / khảo giá, nhóm hàng)", "Chân dung"),
      ("temper", "Tính cách", "Chân dung"), ("debt", "Công nợ", "Chân dung"),
      ("care", "Chăm sóc khách hàng (chính sách, chương trình)", "Chân dung"), ("note", "Ghi chú", "Chân dung")]
PF_KEYS = [k for k, _, _ in PF]
PF_SHORT = ["group", "area", "ctype", "gender", "age", "care_channel", "sell_channel", "kpi", "dtype", "status", "freq", "order_value"]
GIFT_STEPS = [("sent", "Đã gửi quà"), ("greet", "Đã nhắn chúc"), ("book", "Đã hẹn gặp"), ("met", "Đã gặp")]
ENG_STAGES = [("touch", "Đã tương tác"), ("reply", "Khách tương tác lại"), ("pool", "Vào tệp quà / hẹn gặp"),
              ("met", "Đã gặp"), ("order", "Phát sinh đơn"), ("drop", "Dừng")]
KINDS = ("gift", "engage")


def _now():
    from .work import now
    return now().isoformat(timespec="minutes")


def _today():
    from .work import now
    return now().date()


def _ph(s):
    d = re.sub(r"\D", "", str(s or ""))
    if d.startswith("84") and len(d) >= 11:
        d = d[2:]
    return d.lstrip("0")


def _nm(s):
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn")).strip()


def _d(s):
    """Ngày nhập tự do (dd/mm/yyyy, yyyy-mm-dd, dd/mm) -> 'YYYY-MM-DD' hoặc ''."""
    s = str(s or "").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.match(r"^(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?$", s)
        if m:
            y = int(m[3]) if m[3] else _today().year
            return date(y + 2000 if y < 100 else y, int(m[2]), int(m[1])).isoformat()
    except ValueError:
        pass
    return ""


def _num(v):
    try:
        return float(re.sub(r"[^\d.\-]", "", str(v or "").replace(",", "")) or 0)
    except ValueError:
        return 0.0


_CI = {"at": 0.0}


def _cust_index():
    """Tra khách KiotViet theo mã / SĐT / tên (làm mới mỗi 5 phút)."""
    if time.time() - _CI["at"] > 300:
        code, phone, name = {}, {}, {}
        for r in db.rows(f"""SELECT c.id, c.code, c.name, c.contact_number phone, c.address, {sale_expr()} sale, c.total_invoiced
                             FROM customers c ORDER BY c.is_active, c.id"""):
            if r["code"]:
                code[r["code"].strip().upper()] = r
            p = _ph(r["phone"])
            if len(p) >= 8:
                phone[p] = r
            n = _nm(r["name"])
            if n:
                name[n] = None if n in name else r      # trùng tên -> không ghép theo tên
        _CI.update(at=time.time(), code=code, phone=phone, name=name, id={r["id"]: r for r in code.values()})
    return _CI


def _match(code=None, phone=None, name=None, by_name=True):
    ix = _cust_index()
    c = ix["code"].get(str(code or "").strip().upper()) if code else None
    if not c and len(_ph(phone)) >= 8:
        c = ix["phone"].get(_ph(phone))
    if not c and by_name and name:
        c = ix["name"].get(_nm(name))
    return c


def _sales_seen(user, sale=None):
    """Tập tên sale người này được xem (None = tất cả), có tính ô lọc sale."""
    s = scope(user, sale)
    if s is None:
        return None
    return set(s) if isinstance(s, (list, tuple)) else {s}


def _my_sale(user):
    return user.get("sale_name") if team_names(user) is not None else None


def _can_row(user, sale, created_by=None):
    return is_mgr(user) or allowed(user, sale) or (created_by and created_by == user.get("username"))


def _sums(cids, f, t):
    """Doanh số (đã trừ hàng trả) theo khách và theo ngày trong [f, t] -> {cid: [(ngày, tiền, số đơn)]}."""
    out = {}
    cids = [c for c in set(cids) if c]
    for i in range(0, len(cids), 400):
        part = cids[i:i + 400]
        q = ",".join("?" * len(part))
        for r in db.rows(f"""SELECT customer_id c, substr(purchase_date,1,10) d, SUM(COALESCE(net_total,total)) v, COUNT(*) n
                FROM invoices WHERE status=1 AND customer_id IN ({q}) AND purchase_date BETWEEN ? AND ? GROUP BY 1,2""",
                         tuple(part) + (f, t + " 23:59:59")):
            out.setdefault(r["c"], []).append((r["d"], r["v"] or 0, r["n"]))
        for r in db.rows(f"""SELECT customer_id c, substr(return_date,1,10) d, SUM(total) v FROM returns
                WHERE customer_id IN ({q}) AND return_date BETWEEN ? AND ? GROUP BY 1,2""", tuple(part) + (f, t + " 23:59:59")):
            out.setdefault(r["c"], []).append((r["d"], -(r["v"] or 0), 0))
    return out


def _win(lst, f, t):
    v = n = 0
    for d, x, k in lst or ():
        if f <= d <= t:
            v += x
            n += k
    return round(v), n


# ===========================================================================
# Chiến dịch (tặng quà / đi tương tác)
# ===========================================================================
def _camp(cid):
    c = db.one("SELECT * FROM care_campaigns WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404, "Không tìm thấy chiến dịch")
    return c


@router.get("/meta")
def meta(user=Depends(current_user)):
    return {"pf": PF, "pf_short": PF_SHORT, "gift_steps": GIFT_STEPS, "eng_stages": ENG_STAGES, "mgr": is_mgr(user), "my_sale": _my_sale(user)}


@router.get("/camps")
def camps(kind: str = "gift", user=Depends(current_user)):
    seen = _sales_seen(user)
    rows = db.rows("SELECT * FROM care_campaigns WHERE kind=? ORDER BY closed, COALESCE(start_d,'') DESC, id DESC", (kind,))
    cnt = {}
    for m in db.rows("SELECT camp_id, sale, stage, steps FROM care_members"):
        if seen is not None and (m["sale"] or "") not in seen:
            continue
        c = cnt.setdefault(m["camp_id"], {"n": 0, "done": 0})
        c["n"] += 1
        st = json.loads(m["steps"] or "{}")
        if m["stage"] == "order" or st.get("met"):
            c["done"] += 1
    for r in rows:
        r.update(cnt.get(r["id"], {"n": 0, "done": 0}))
    return rows


@router.post("/camps")
async def camp_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        if b.get("id"):
            c = _camp(b["id"])
            if not (is_mgr(user) or c["created_by"] == user["username"]):
                raise HTTPException(403, "Chỉ quản lý hoặc người tạo mới sửa được chiến dịch")
            if b.get("delete"):
                con.execute("DELETE FROM care_members WHERE camp_id=?", (c["id"],))
                con.execute("DELETE FROM care_campaigns WHERE id=?", (c["id"],))
                return {"ok": True}
            con.execute("UPDATE care_campaigns SET name=?, start_d=?, end_d=?, budget=?, note=?, closed=? WHERE id=?",
                        ((b.get("name") or c["name"]).strip(), _d(b.get("start_d")) or c["start_d"], _d(b.get("end_d")),
                         _num(b.get("budget")), b.get("note") or "", 1 if b.get("closed") else 0, c["id"]))
            return {"ok": True, "id": c["id"]}
        if b.get("kind") not in KINDS or not (b.get("name") or "").strip():
            raise HTTPException(400, "Cần tên chiến dịch")
        cur = con.execute("INSERT INTO care_campaigns(kind,name,start_d,end_d,budget,note,closed,created,created_by) VALUES(?,?,?,?,?,?,0,?,?)",
                          (b["kind"], b["name"].strip(), _d(b.get("start_d")) or _today().isoformat(), _d(b.get("end_d")),
                           _num(b.get("budget")), b.get("note") or "", _now(), user["username"]))
        return {"ok": True, "id": cur.lastrowid}


def _relink(members):
    """Ghép khách chưa gắn KiotViet theo SĐT (khách mới vừa được tạo trên KiotViet)."""
    fix = []
    for m in members:
        if not m["customer_id"] and len(_ph(m["phone"])) >= 8:
            c = _match(phone=m["phone"], by_name=False)
            if c:
                m["customer_id"], m["code"] = c["id"], c["code"]
                fix.append((c["id"], c["code"], m["id"]))
    if fix:
        with db.cursor() as con:
            con.executemany("UPDATE care_members SET customer_id=?, code=? WHERE id=?", fix)


@router.get("/camps/{cid}")
def camp_detail(cid: int, sale: str = None, win: int = 30, user=Depends(current_user)):
    c = _camp(cid)
    win = win if win in (30, 60, 90) else 30
    seen = _sales_seen(user, sale)
    ms = [m for m in db.rows("SELECT * FROM care_members WHERE camp_id=? ORDER BY id", (cid,))
          if seen is None or (m["sale"] or "") in seen or m["created_by"] == user["username"]]
    _relink(ms)
    today = _today()
    start = c["start_d"] or today.isoformat()
    for m in ms:
        m["steps"] = json.loads(m["steps"] or "{}")
        m["data"] = json.loads(m["data"] or "{}")
    cids = [m["customer_id"] for m in ms]
    if c["kind"] == "gift":
        anchors = [m["anchor_d"] or start for m in ms] or [start]
        f = (date.fromisoformat(min(anchors)) - timedelta(days=win)).isoformat()
        S = _sums(cids, f, today.isoformat())
        for m in ms:
            a = date.fromisoformat(m["anchor_d"] or start)
            days = max(0, min(win, (today - a).days + 1))            # số ngày đã trôi qua sau khi tặng (tối đa = kỳ so sánh)
            m["days"] = days
            lst = S.get(m["customer_id"])
            m["rev_before"], m["n_before"] = _win(lst, (a - timedelta(days=days)).isoformat(), (a - timedelta(days=1)).isoformat()) if days else (0, 0)
            m["rev_after"], m["n_after"] = _win(lst, a.isoformat(), (a + timedelta(days=days - 1)).isoformat()) if days else (0, 0)
        steps = [k for k, _ in GIFT_STEPS]
        def agg(rows):
            n = len(rows)
            o = {"n": n, "cost": round(sum(m["cost"] or 0 for m in rows)), "rev_before": sum(m["rev_before"] for m in rows),
                 "rev_after": sum(m["rev_after"] for m in rows), "bought": sum(1 for m in rows if m["n_after"]),
                 "linked": sum(1 for m in rows if m["customer_id"])}
            for k in steps:
                o[k] = sum(1 for m in rows if m["steps"].get(k))
            o["diff"] = o["rev_after"] - o["rev_before"]
            return o
    else:
        S = _sums(cids, start, today.isoformat())
        upd = []
        for m in ms:
            lst = sorted(S.get(m["customer_id"]) or [])
            m["rev_since"], m["n_since"] = _win(lst, start, today.isoformat())
            if m["n_since"] and m["ctype"] != "old" and m["stage"] not in ("order", "drop"):
                first = next((d for d, v, k in lst if k), today.isoformat())
                m["stage"] = "order"
                m["steps"]["order"] = first
                upd.append((json.dumps(m["steps"]), m["id"]))
        if upd:
            with db.cursor() as con:
                con.executemany("UPDATE care_members SET stage='order', steps=? WHERE id=?", upd)
        order = [k for k, _ in ENG_STAGES]
        def agg(rows):
            o = {"n": len(rows), "new": sum(1 for m in rows if m["ctype"] != "old"),
                 "rev": sum(m["rev_since"] for m in rows if m["ctype"] != "old"),
                 "won": sum(1 for m in rows if m["stage"] == "order" and m["ctype"] != "old")}
            for k in order:
                o[k] = sum(1 for m in rows if m["stage"] == k)
            # đã đi tới ít nhất bước này (không tính Dừng)
            o["reach"] = {k: sum(1 for m in rows if m["stage"] != "drop" and order.index(m["stage"] or "touch") >= i)
                          for i, k in enumerate(order[:-1])}
            return o
    by = {}
    for m in ms:
        by.setdefault(m["sale"] or "(Chưa gán)", []).append(m)
    by_sale = [dict(agg(v), sale=k) for k, v in sorted(by.items(), key=lambda kv: -len(kv[1]))]
    return {"camp": c, "members": ms, "summary": agg(ms), "by_sale": by_sale, "win": win, "today": today.isoformat(),
            "can_edit": is_mgr(user) or c["created_by"] == user["username"]}


M_COLS = ("name", "phone", "address", "sale", "ctype", "brand", "link", "gift", "note")


def _member_vals(b, user, camp, old=None):
    c = _match(b.get("code"), b.get("phone"), b.get("name")) if not (old and old["customer_id"]) or b.get("code") else None
    v = {k: (str(b[k]).strip() if b.get(k) is not None else (old or {}).get(k) or "") for k in M_COLS}
    v["customer_id"] = c["id"] if c else (old or {}).get("customer_id")
    v["code"] = c["code"] if c else (old or {}).get("code") or (b.get("code") or "").strip()
    if c:
        v["name"] = v["name"] or c["name"]
        v["phone"] = v["phone"] or c["phone"] or ""
        v["address"] = v["address"] or c["address"] or ""
        v["sale"] = v["sale"] or (c["sale"] if c["sale"] != "(Chưa gán)" else "")
    v["sale"] = v["sale"] or _my_sale(user) or ""
    if not v["ctype"]:
        v["ctype"] = "old" if c and (c["total_invoiced"] or 0) > 0 else "new"
    v["cost"] = _num(b["cost"]) if b.get("cost") is not None else (old or {}).get("cost") or 0
    v["anchor_d"] = _d(b["anchor_d"]) if b.get("anchor_d") is not None else (old or {}).get("anchor_d") or ""
    data = json.loads((old or {}).get("data") or "{}")
    for k in ("inner", "excl", "status", "photo"):
        if b.get(k) is not None:
            data[k] = str(b[k]).strip()
    v["data"] = json.dumps(data, ensure_ascii=False)
    return v


def _dup(con, camp_id, v, skip_id=None):
    for m in con.execute("SELECT id, customer_id, phone, name FROM care_members WHERE camp_id=?", (camp_id,)).fetchall():
        if m["id"] == skip_id:
            continue
        if (v["customer_id"] and m["customer_id"] == v["customer_id"]) or (len(_ph(v["phone"])) >= 8 and _ph(m["phone"]) == _ph(v["phone"])) \
                or (not v["customer_id"] and not _ph(v["phone"]) and _nm(m["name"]) == _nm(v["name"])):
            return m["id"]
    return None


def _insert(con, camp, v, user, steps=None, stage=None, from_id=None):
    cur = con.execute("""INSERT INTO care_members(camp_id,customer_id,code,name,phone,address,sale,ctype,brand,link,gift,cost,stage,steps,
        anchor_d,note,data,from_id,created,created_by,updated,updated_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (camp["id"], v["customer_id"], v["code"], v["name"], v["phone"], v["address"], v["sale"], v["ctype"], v["brand"], v["link"],
                       v["gift"], v["cost"], stage or ("touch" if camp["kind"] == "engage" else ""),
                       json.dumps(steps or ({"touch": _today().isoformat()} if camp["kind"] == "engage" else {})),
                       v["anchor_d"], v["note"], v["data"], from_id, _now(), user["username"], _now(), user["username"]))
    return cur.lastrowid


@router.post("/camps/{cid}/members")
async def member_save(cid: int, request: Request, user=Depends(current_user)):
    camp = _camp(cid)
    b = await request.json()
    with db.cursor() as con:
        if b.get("id"):
            old = db.one("SELECT * FROM care_members WHERE id=? AND camp_id=?", (b["id"], cid))
            if not old:
                raise HTTPException(404)
            if not _can_row(user, old["sale"], old["created_by"]):
                raise HTTPException(403, "Khách này thuộc sale khác")
            if b.get("delete"):
                con.execute("DELETE FROM care_members WHERE id=?", (old["id"],))
                return {"ok": True}
            v = _member_vals(b, user, camp, old)
            if not v["name"]:
                raise HTTPException(400, "Cần tên khách")
            con.execute("""UPDATE care_members SET customer_id=?,code=?,name=?,phone=?,address=?,sale=?,ctype=?,brand=?,link=?,gift=?,cost=?,
                anchor_d=?,note=?,data=?,updated=?,updated_by=? WHERE id=?""",
                        (v["customer_id"], v["code"], v["name"], v["phone"], v["address"], v["sale"], v["ctype"], v["brand"], v["link"], v["gift"],
                         v["cost"], v["anchor_d"], v["note"], v["data"], _now(), user["username"], old["id"]))
            return {"ok": True, "id": old["id"]}
        v = _member_vals(b, user, camp)
        if not v["name"]:
            raise HTTPException(400, "Cần tên khách")
        if _dup(con, cid, v):
            raise HTTPException(400, f"{v['name']} đã có trong chiến dịch này")
        return {"ok": True, "id": _insert(con, camp, v, user)}


@router.post("/camps/{cid}/members/bulk")
async def member_bulk(cid: int, request: Request, user=Depends(current_user)):
    """Thêm nhiều khách: dán từ sheet (items) hoặc chọn từ bảng Chân dung (codes)."""
    camp = _camp(cid)
    b = await request.json()
    items = list(b.get("items") or [])[:2000] + [{"code": c} for c in (b.get("codes") or [])[:2000]]
    made = skipped = unmatched = 0
    with db.cursor() as con:
        for it in items:
            if it.get("code") and not it.get("name") and not _match(code=it["code"]):     # mã chỉ có trong bảng Chân dung
                p = con.execute("SELECT name, phone, sale, data FROM cust_profiles WHERE code=?", (str(it["code"]).strip().upper(),)).fetchone()
                if p:
                    it = dict(it, name=p["name"], phone=p["phone"], sale=p["sale"], address=json.loads(p["data"] or "{}").get("address", ""))
            v = _member_vals(it, user, camp)
            if not v["name"]:
                skipped += 1
                continue
            if _dup(con, cid, v):
                skipped += 1
                continue
            steps = {}
            if camp["kind"] == "gift":
                if v["anchor_d"]:
                    steps["sent"] = v["anchor_d"]
                steps = steps or None
            _insert(con, camp, v, user, steps=steps)
            made += 1
            unmatched += 0 if v["customer_id"] else 1
    return {"ok": True, "created": made, "skipped": skipped, "unmatched": unmatched}


def _member(mid, user):
    m = db.one("SELECT * FROM care_members WHERE id=?", (mid,))
    if not m:
        raise HTTPException(404)
    if not _can_row(user, m["sale"], m["created_by"]):
        raise HTTPException(403, "Khách này thuộc sale khác")
    return m


@router.post("/members/{mid}/step")
async def member_step(mid: int, request: Request, user=Depends(current_user)):
    """Tặng quà: bật / tắt một bước chăm. Tương tác: chuyển bước."""
    m = _member(mid, user)
    b = await request.json()
    steps = json.loads(m["steps"] or "{}")
    today = _today().isoformat()
    stage, anchor = m["stage"], m["anchor_d"]
    if b.get("stage"):
        if b["stage"] not in [k for k, _ in ENG_STAGES]:
            raise HTTPException(400)
        stage = b["stage"]
        steps[stage] = _d(b.get("d")) or today
    else:
        k = b.get("key")
        if k not in [x for x, _ in GIFT_STEPS]:
            raise HTTPException(400)
        if b.get("on"):
            steps[k] = _d(b.get("d")) or today
            if k == "sent" and not anchor:
                anchor = steps[k]
        else:
            steps.pop(k, None)
    with db.cursor() as con:
        con.execute("UPDATE care_members SET steps=?, stage=?, anchor_d=?, updated=?, updated_by=? WHERE id=?",
                    (json.dumps(steps), stage, anchor, _now(), user["username"], mid))
    return {"ok": True, "steps": steps, "stage": stage, "anchor_d": anchor}


@router.post("/members/{mid}/copy")
async def member_copy(mid: int, request: Request, user=Depends(current_user)):
    """Đưa khách từ chiến dịch tương tác sang một chiến dịch tặng quà (vào tệp)."""
    m = _member(mid, user)
    b = await request.json()
    camp = _camp(int(b.get("camp_id") or 0))
    v = {k: m[k] or "" for k in M_COLS}
    v.update(customer_id=m["customer_id"], code=m["code"] or "", cost=0, anchor_d="", data="{}")
    with db.cursor() as con:
        if _dup(con, camp["id"], v):
            raise HTTPException(400, f"{m['name']} đã có trong {camp['name']}")
        nid = _insert(con, camp, v, user, from_id=mid)
        if m["stage"] in ("touch", "reply"):
            steps = json.loads(m["steps"] or "{}")
            steps["pool"] = _today().isoformat()
            con.execute("UPDATE care_members SET stage='pool', steps=?, updated=?, updated_by=? WHERE id=?",
                        (json.dumps(steps), _now(), user["username"], mid))
    return {"ok": True, "id": nid}


@router.post("/members/{mid}/lead")
async def member_lead(mid: int, user=Depends(current_user)):
    """Đưa khách tương tác vào phễu Khách tiềm năng để sale theo tới khi chốt."""
    m = _member(mid, user)
    if m["lead_id"] and db.one("SELECT id FROM leads WHERE id=?", (m["lead_id"],)):
        raise HTTPException(400, "Khách này đã có trong phễu khách tiềm năng")
    camp = _camp(m["camp_id"])
    with db.cursor() as con:
        cur = con.execute("""INSERT INTO leads(name,phone,source,sale,status,note,address,product_interest,created,updated,created_by)
            VALUES(?,?,?,?,'contacted',?,?,?,?,?,?)""",
                          (m["name"], m["phone"] or "", "Tương tác: " + camp["name"], m["sale"] or "",
                           "\n".join(x for x in (m["note"], m["link"]) if x), m["address"] or "", m["brand"] or "", _now(), _now(), user["username"]))
        con.execute("UPDATE care_members SET lead_id=? WHERE id=?", (cur.lastrowid, mid))
    return {"ok": True, "lead_id": cur.lastrowid}


# ===========================================================================
# Chân dung khách hàng
# ===========================================================================
def _profile_rows(user, sale=None):
    seen = _sales_seen(user, sale)
    rows = db.rows(f"""SELECT p.code, p.customer_id, COALESCE(c.name, p.name) name, COALESCE(NULLIF(c.contact_number,''), p.phone) phone,
        CASE WHEN c.id IS NOT NULL THEN {sale_expr()} ELSE COALESCE(p.sale,'') END sale, p.sale sale_sheet, p.data, p.updated, p.updated_by,
        c.total_revenue, c.debt cur_debt FROM cust_profiles p LEFT JOIN customers c ON c.id=p.customer_id ORDER BY p.code""")
    return [r for r in rows if seen is None or (r["sale"] or "") in seen]


@router.get("/profiles")
def profiles(sale: str = None, user=Depends(current_user)):
    rows = _profile_rows(user, sale)
    f90 = (_today() - timedelta(days=90)).isoformat()
    buy = {r["c"]: r for r in db.rows("""SELECT customer_id c, MAX(substr(purchase_date,1,10)) last_d,
        SUM(CASE WHEN purchase_date>=? THEN COALESCE(net_total,total) END) rev90 FROM invoices WHERE status=1 GROUP BY 1""", (f90,))}
    out = []
    for r in rows:
        d = json.loads(r.pop("data") or "{}")
        b = buy.get(r["customer_id"]) or {}
        r.update({k: d.get(k, "") for k in PF_SHORT})
        r.update(filled=sum(1 for k in PF_KEYS if str(d.get(k) or "").strip()), last_d=b.get("last_d") or "", rev90=round(b.get("rev90") or 0))
        out.append(r)
    n_cust = db.one("SELECT COUNT(*) n FROM customers WHERE is_active=1")["n"]
    return {"rows": out, "total_fields": len(PF_KEYS), "customers": n_cust}


@router.get("/profiles/{code}")
def profile_one(code: str, user=Depends(current_user)):
    code = code.strip().upper()
    p = db.one("SELECT * FROM cust_profiles WHERE code=?", (code,))
    c = _match(code=code)
    if not p and not c:
        raise HTTPException(404, "Không tìm thấy khách")
    sale = (c["sale"] if c else (p or {}).get("sale")) or ""
    if not _can_row(user, sale):
        raise HTTPException(403, "Khách này thuộc sale khác")
    return {"code": code, "customer_id": c["id"] if c else None, "name": (c or p)["name"], "phone": (c or p)["phone"], "sale": sale,
            "data": json.loads((p or {}).get("data") or "{}"), "updated": (p or {}).get("updated"), "updated_by": (p or {}).get("updated_by"),
            "in": db.rows("""SELECT k.id, k.kind, k.name, m.stage, m.steps FROM care_members m JOIN care_campaigns k ON k.id=m.camp_id
                             WHERE m.code=? OR (m.customer_id IS NOT NULL AND m.customer_id=?) ORDER BY k.id DESC""", (code, c["id"] if c else -1))}


def _put_profile(con, code, name, phone, sale, data, user, merge=True):
    code = str(code or "").strip().upper()
    if not code:
        return False
    c = _match(code=code)
    old = con.execute("SELECT data FROM cust_profiles WHERE code=?", (code,)).fetchone()
    d = json.loads(old["data"] or "{}") if old and merge else {}
    for k in PF_KEYS:
        v = str((data or {}).get(k) or "").strip()
        if v or not merge:
            d[k] = v
    vals = (c["id"] if c else None, (name or (c or {}).get("name") or "").strip(), str(phone or (c or {}).get("phone") or "").strip(),
            (sale or "").strip(), json.dumps(d, ensure_ascii=False), _now(), user["username"], code)
    if old:
        con.execute("UPDATE cust_profiles SET customer_id=?, name=?, phone=?, sale=COALESCE(NULLIF(?,''),sale), data=?, updated=?, updated_by=? WHERE code=?", vals)
    else:
        con.execute("INSERT INTO cust_profiles(customer_id,name,phone,sale,data,updated,updated_by,code) VALUES(?,?,?,?,?,?,?,?)", vals)
    return True


@router.post("/profiles")
async def profile_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    code = str(b.get("code") or "").strip().upper()
    c = _match(code=code)
    p = db.one("SELECT sale FROM cust_profiles WHERE code=?", (code,))
    if not code or not (c or p or is_mgr(user)):
        raise HTTPException(400, "Cần mã khách có trên KiotViet")
    if not _can_row(user, (c["sale"] if c else (p or {}).get("sale")) or ""):
        raise HTTPException(403, "Khách này thuộc sale khác")
    with db.cursor() as con:
        if b.get("delete"):
            if not is_mgr(user):
                raise HTTPException(403)
            con.execute("DELETE FROM cust_profiles WHERE code=?", (code,))
        else:
            _put_profile(con, code, b.get("name"), b.get("phone"), b.get("sale"), b.get("data") or {}, user, merge=False)
    return {"ok": True}


@router.post("/profiles/import")
async def profile_import(request: Request, user=Depends(current_user)):
    """Nhập từ file Chân dung khách hàng (dán từ Google Sheet). Ô trống không ghi đè dữ liệu đã có."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý mới nhập hàng loạt")
    b = await request.json()
    n = linked = 0
    with db.cursor() as con:
        for r in list(b.get("rows") or [])[:1000]:
            if _put_profile(con, r.get("code"), r.get("name"), r.get("phone"), r.get("sale"), r.get("data") or {}, user):
                n += 1
                linked += 1 if _match(code=r.get("code")) else 0
    return {"ok": True, "saved": n, "linked": linked}


# ===========================================================================
# Luồng chăm sóc: một khách = một dòng, đi từ tương tác -> vào tệp -> tặng quà -> hẹn gặp -> có đơn
# ===========================================================================
FLOW_STEPS = [("touch", "Đi tương tác"), ("reply", "Khách tương tác lại"), ("pool", "Vào tệp quà / hẹn gặp"), ("sent", "Đã tặng quà"),
              ("book", "Đã hẹn gặp"), ("met", "Đã gặp"), ("order", "Thành khách mới (có đơn)")]
FLOW_PHASE = [("se", "Sẽ – đang đi tương tác"), ("dang", "Đang chăm (trong tệp quà / hẹn gặp)"), ("da", "Đã gặp / đã thành khách"),
              ("dung", "Dừng"), ("cu", "Khách cũ chưa vào đợt chăm nào")]


@router.get("/flow")
def flow(sale: str = None, user=Depends(current_user)):
    seen = _sales_seen(user, sale)
    today = _today().isoformat()
    camps = {c["id"]: c for c in db.rows("SELECT * FROM care_campaigns")}
    ms = db.rows("SELECT * FROM care_members ORDER BY id")
    _relink(ms)
    P = {}

    def person(cid, code, phone, name, sale_):
        k = f"c{cid}" if cid else (f"p{_ph(phone)}" if len(_ph(phone)) >= 8 else f"n{_nm(name)}")
        p = P.get(k)
        if not p:
            p = P[k] = {"key": k, "customer_id": cid, "code": code or "", "name": name or "", "phone": phone or "", "sale": sale_ or "",
                        "eng": [], "gift": [], "ctype": "", "filled": 0, "status": "", "group": "", "has_profile": False}
        p["sale"] = p["sale"] or sale_ or ""
        return p

    for m in ms:
        if seen is not None and (m["sale"] or "") not in seen:
            continue
        c = camps.get(m["camp_id"])
        if not c:
            continue
        p = person(m["customer_id"], m["code"], m["phone"], m["name"], m["sale"])
        steps = json.loads(m["steps"] or "{}")
        it = {"id": m["id"], "camp_id": c["id"], "camp": c["name"], "start_d": c["start_d"], "steps": steps, "note": m["note"] or "", "sale": m["sale"] or ""}
        if c["kind"] == "engage":
            it.update(stage=m["stage"] or "touch", brand=m["brand"] or "", link=m["link"] or "")
            p["eng"].append(it)
            p["ctype"] = p["ctype"] or m["ctype"] or "new"
        else:
            it.update(gift=m["gift"] or "", cost=m["cost"] or 0, anchor_d=m["anchor_d"] or "")
            p["gift"].append(it)
    for r in _profile_rows(user, sale):
        d = json.loads(r["data"] or "{}")
        p = person(r["customer_id"], r["code"], r["phone"], r["name"], r["sale"])
        p.update(has_profile=True, filled=sum(1 for k in PF_KEYS if str(d.get(k) or "").strip()), status=d.get("status", ""), group=d.get("group", ""),
                 code=p["code"] or r["code"], name=p["name"] or r["name"] or "")
    # ngày bắt đầu được chăm = mốc sớm nhất trong luồng
    for p in P.values():
        ds = [x["start_d"] for x in p["eng"] + p["gift"] if x["start_d"]] + [d for x in p["eng"] + p["gift"] for d in x["steps"].values() if d]
        p["since"] = min(ds) if ds else ""
    cids = [p["customer_id"] for p in P.values() if p["customer_id"]]
    sinces = [p["since"] for p in P.values() if p["since"] and p["customer_id"]]
    S = _sums([p["customer_id"] for p in P.values() if p["since"]], min(sinces), today) if sinces else {}
    f90 = (_today() - timedelta(days=90)).isoformat()
    buy = {}
    for i in range(0, len(cids), 400):
        part = cids[i:i + 400]
        for r in db.rows(f"""SELECT customer_id c, MAX(substr(purchase_date,1,10)) last_d, MIN(substr(purchase_date,1,10)) first_d,
            SUM(CASE WHEN purchase_date>=? THEN COALESCE(net_total,total) END) rev90 FROM invoices
            WHERE status=1 AND customer_id IN ({','.join('?' * len(part))}) GROUP BY 1""", (f90,) + tuple(part)):
            buy[r["c"]] = r
    order = [k for k, _ in FLOW_STEPS]
    for p in P.values():
        b = buy.get(p["customer_id"]) or {}
        p["last_d"], p["rev90"] = b.get("last_d") or "", round(b.get("rev90") or 0)
        p["rev_since"], p["n_since"] = _win(S.get(p["customer_id"]), p["since"], today) if p["since"] else (0, 0)
        if not p["ctype"]:
            # chỉ có trong đợt tặng quà = khách cũ đang chăm, trừ khi đơn đầu tiên phát sinh sau khi vào luồng
            p["ctype"] = "new" if p["gift"] and b.get("first_d") and p["since"] and b["first_d"] >= p["since"] else "old"
        reach = {}
        for e in p["eng"]:
            for k in ("touch", "reply", "pool", "met", "order"):
                if e["steps"].get(k):
                    reach[k] = min(reach.get(k) or "9", e["steps"][k])
            for k in {"reply": ["touch"], "pool": ["touch", "reply"], "met": ["touch", "reply", "pool"], "order": ["touch"]}.get(e["stage"], []) + \
                    ([e["stage"]] if e["stage"] != "drop" else []):      # tới bước sau thì coi như đã qua các bước trước
                reach.setdefault(k, e["steps"].get(k) or "")
        for g in p["gift"]:
            reach.setdefault("pool", g["start_d"] or "")
            for k in ("sent", "book", "met"):
                if g["steps"].get(k):
                    reach[k] = min(reach.get(k) or "9", g["steps"][k])
        if p["ctype"] == "new" and p["n_since"]:
            reach.setdefault("order", "")
        p["reach"] = reach
        p["step"] = max([order.index(k) + 1 for k in reach] or [0])
        dropped = p["eng"] and all(e["stage"] == "drop" for e in p["eng"]) and not p["gift"]
        p["phase"] = "cu" if not (p["eng"] or p["gift"]) else "dung" if dropped else "se" if p["step"] <= 2 else "dang" if p["step"] <= 5 else "da"
    rows = sorted(P.values(), key=lambda p: (p["phase"] == "cu", -p["step"], p["name"]))
    inflow = [p for p in rows if p["phase"] != "cu"]
    summ = {"n": len(inflow), "reach": {k: sum(1 for p in inflow if k in p["reach"]) for k in order},
            "phase": {k: sum(1 for p in rows if p["phase"] == k) for k, _ in FLOW_PHASE},
            "new": sum(1 for p in inflow if p["ctype"] == "new"), "won": sum(1 for p in inflow if p["ctype"] == "new" and p["n_since"]),
            "won_rev": sum(p["rev_since"] for p in inflow if p["ctype"] == "new"), "old_rev": sum(p["rev_since"] for p in inflow if p["ctype"] != "new")}
    by = {}
    for p in inflow:
        o = by.setdefault(p["sale"] or "(Chưa gán)", {"n": 0, "se": 0, "dang": 0, "da": 0, "dung": 0, "won": 0, "won_rev": 0, "old_rev": 0})
        o["n"] += 1
        o[p["phase"]] += 1
        if p["ctype"] == "new":
            o["won"] += 1 if p["n_since"] else 0
            o["won_rev"] += p["rev_since"]
        else:
            o["old_rev"] += p["rev_since"]
    return {"rows": rows, "summary": summ, "by_sale": [dict(v, sale=k) for k, v in sorted(by.items(), key=lambda kv: -kv[1]["n"])],
            "steps": FLOW_STEPS, "phases": FLOW_PHASE, "camps": [{"id": c["id"], "kind": c["kind"], "name": c["name"]} for c in camps.values()]}


# ===========================================================================
# Khách mới từ sự kiện / Facebook: link bài viết -> các sale vào tương tác -> kết bạn Zalo -> chia sale chăm -> tặng quà
# ===========================================================================
FB_TOUCH = [("like", "Thả tim / like"), ("cmt", "Bình luận"), ("msg", "Nhắn tin"), ("call", "Gọi / gặp")]
FB_STAGES = [("new", "Mới đưa vào"), ("touch", "Đang tương tác"), ("zalo", "Đã kết bạn Zalo · chờ chia"),
             ("care", "Sale đang chăm"), ("gift", "Đã tặng quà"), ("drop", "Dừng")]
FB_PF = [("ctype", "Khách là ai (spa, shop, KOL, đại lý…)"), ("area", "Khu vực"), ("scale", "Quy mô / kênh bán"),
         ("need", "Quan tâm sản phẩm gì"), ("potential", "Mức tiềm năng")]
FB_POTENTIAL = ["Cao", "Trung bình", "Thấp"]


def _fb_link(s):
    """Chuẩn hoá link Facebook để so trùng: bỏ tham số theo dõi, m./mbasic./web. -> www."""
    s = str(s or "").strip()
    m = re.search(r"https?://[^\s<>\"']+", s)
    if not m:
        return ""
    u = m.group(0).rstrip(".,;)")
    if not re.match(r"https?://([a-z0-9-]+\.)*(facebook\.com|fb\.com|fb\.watch|fb\.me)(/|$)", u, re.I):
        return ""
    u = re.sub(r"^https?://(m|mbasic|web|touch|l)\.facebook\.com", "https://www.facebook.com", u, flags=re.I)
    u = re.sub(r"^http://", "https://", u)
    base, _, qs = u.partition("?")
    keep = [p for p in qs.split("&") if p.split("=")[0] in ("story_fbid", "id", "fbid", "v", "set")]
    return (base.rstrip("/") + ("?" + "&".join(keep) if keep else ""))[:500]


def _fb_stage(r, n_touch):
    if r["status"] == "drop":
        return "drop"
    if r["gift_at"]:
        return "gift"
    if r["sale"]:
        return "care"
    if r["zalo_at"]:
        return "zalo"
    return "touch" if n_touch else "new"


def _fb_days(a, b):
    try:
        return max(0, (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days)
    except (TypeError, ValueError):
        return None


@router.get("/fb")
def fb_list(user=Depends(current_user)):
    rows = db.rows("SELECT * FROM care_fb ORDER BY id DESC")
    T = {}
    for t in db.rows("SELECT * FROM care_fb_touch ORDER BY d, id"):
        T.setdefault(t["fb_id"], []).append(t)
    me, mgr = user["username"], bool(is_mgr(user))
    today = _today().isoformat()
    out, to_zalo, n_before = [], [], []
    for r in rows:
        tl = T.get(r["id"], [])
        r["data"] = json.loads(r["data"] or "{}")
        r["touches"] = tl
        r["n_touch"] = len(tl)
        r["who"] = sorted({t["name"] for t in tl})
        r["mine"] = sum(1 for t in tl if t["username"] == me)
        r["mine_today"] = any(t["username"] == me and t["d"][:10] == today for t in tl)
        r["stage"] = _fb_stage(r, len(tl))
        first = (tl[0]["d"] if tl else r["created"]) or r["created"]
        r["first"] = first[:10]
        r["last"] = (tl[-1]["d"] if tl else "")[:10]
        r["days_zalo"] = _fb_days(first, r["zalo_at"]) if r["zalo_at"] else None
        r["days_open"] = _fb_days(first, today) if not r["zalo_at"] else None
        if r["zalo_at"]:
            if r["days_zalo"] is not None:
                to_zalo.append(r["days_zalo"])
            n_before.append(sum(1 for t in tl if t["d"][:10] <= r["zalo_at"][:10]))
        c = _match(phone=r["phone"], by_name=False) if r["phone"] else None
        r["kiot"] = {"id": c["id"], "code": c["code"], "name": c["name"]} if c else None
        r["can_edit"] = bool(mgr or r["created_by"] == me or not r["sale"] or r["sale"] == user.get("sale_name"))
        out.append(r)
    cnt = {k: sum(1 for r in out if r["stage"] == k) for k, _ in FB_STAGES}
    events = sorted({r["event"] for r in out if r["event"]})
    try:
        events = sorted(set(events) | {e["name"] for e in db.rows("SELECT name FROM events ORDER BY id DESC LIMIT 30")})
    except Exception:
        pass
    return {"rows": out, "stages": FB_STAGES, "touch_kinds": FB_TOUCH, "pf": FB_PF, "potential": FB_POTENTIAL, "mgr": mgr, "me": me,
            "my_sale": user.get("sale_name") or "", "events": events, "count": cnt,
            "stats": {"total": len(out), "zalo": len(to_zalo), "avg_days": round(sum(to_zalo) / len(to_zalo), 1) if to_zalo else None,
                      "avg_touch": round(sum(n_before) / len(n_before), 1) if n_before else None}}


@router.post("/fb")
async def fb_add(request: Request, user=Depends(current_user)):
    """Đưa link bài viết vào (dán nhiều dòng; mỗi dòng: link, có thể kèm tên khách phía trước hoặc sau)."""
    b = await request.json()
    event = str(b.get("event") or "").strip()[:120]
    name1 = str(b.get("name") or "").strip()[:120]
    note = str(b.get("note") or "").strip()[:500]
    t = _now()
    added, dups, bad = [], [], []
    with db.cursor() as con:
        for line in str(b.get("links") or "").replace("\r", "").split("\n"):
            line = line.strip()
            if not line:
                continue
            link = _fb_link(line)
            if not link:
                bad.append(line[:80])
                continue
            name = (re.sub(r"https?://\S+", "", line).strip(" -–|\t,;") or name1)[:120]
            old = con.execute("SELECT id, name FROM care_fb WHERE link=?", (link,)).fetchone()
            if old:
                dups.append({"id": old["id"], "name": old["name"] or link})
                continue
            cur = con.execute("""INSERT INTO care_fb(link,name,event,note,status,data,created,created_by,created_name,updated)
                                 VALUES(?,?,?,?,'open','{}',?,?,?,?)""",
                              (link, name, event, note, t, user["username"], user.get("display_name") or user["username"], t))
            added.append(cur.lastrowid)
    return {"ok": True, "added": len(added), "ids": added, "dups": dups, "bad": bad}


def _fb_row(con, fid):
    r = con.execute("SELECT * FROM care_fb WHERE id=?", (fid,)).fetchone()
    if not r:
        raise HTTPException(404, "Không có khách này")
    return dict(r)


@router.post("/fb/{fid}")
async def fb_save(fid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    mgr = is_mgr(user)
    t = _now()
    with db.cursor() as con:
        r = _fb_row(con, fid)
        mine = r["created_by"] == user["username"] or (r["sale"] and r["sale"] == user.get("sale_name"))
        if b.get("delete"):
            if not (mgr or r["created_by"] == user["username"]):
                raise HTTPException(403, "Chỉ quản lý hoặc người đưa link vào mới xoá được")
            con.execute("DELETE FROM care_fb_touch WHERE fb_id=?", (fid,))
            con.execute("DELETE FROM care_fb WHERE id=?", (fid,))
            return {"ok": True}
        upd = {}
        if "sale" in b:                                   # chia khách cho sale: quản lý chia; sale tự nhận khi khách chưa có ai chăm
            sale = str(b.get("sale") or "").strip()[:80]
            if not mgr and not ((not r["sale"] and sale == (user.get("sale_name") or "")) or (r["sale"] == user.get("sale_name") and not sale)):
                raise HTTPException(403, "Chỉ quản lý chia khách cho sale khác; bạn chỉ tự nhận khách chưa có ai chăm")
            upd["sale"] = sale
            upd["assigned_at"] = t[:10] if sale else None
        if r["sale"] and not (mgr or mine) and any(k in b for k in ("gift", "gift_at", "data", "status")):
            raise HTTPException(403, f"Khách này {r['sale']} đang chăm")
        for k, n in (("name", 120), ("event", 120), ("phone", 30), ("zalo", 120), ("profile", 300), ("gift", 200), ("note", 1000)):
            if k in b:
                upd[k] = str(b.get(k) or "").strip()[:n]
        for k in ("zalo_at", "gift_at"):
            if k in b:
                v = str(b.get(k) or "").strip()
                upd[k] = (_d(v) or None) if v else None
                if v and not upd[k]:
                    raise HTTPException(400, "Ngày chưa đúng")
        if "status" in b:
            upd["status"] = "drop" if b.get("status") == "drop" else "open"
        if "data" in b and isinstance(b["data"], dict):
            data = json.loads(r["data"] or "{}")
            for k, _ in FB_PF:
                if k in b["data"]:
                    data[k] = str(b["data"][k] or "").strip()[:200]
            upd["data"] = json.dumps(data, ensure_ascii=False)
        if "link" in b:
            link = _fb_link(b.get("link"))
            if not link:
                raise HTTPException(400, "Link Facebook chưa đúng")
            if con.execute("SELECT 1 FROM care_fb WHERE link=? AND id<>?", (link, fid)).fetchone():
                raise HTTPException(400, "Link này đã có trong danh sách")
            upd["link"] = link
        if not upd:
            return {"ok": True}
        upd["updated"] = t
        con.execute(f"UPDATE care_fb SET {','.join(k + '=?' for k in upd)} WHERE id=?", list(upd.values()) + [fid])
    return {"ok": True}


@router.post("/fb/{fid}/touch")
async def fb_touch(fid: int, request: Request, user=Depends(current_user)):
    """Ghi một lần tương tác của người đang đăng nhập (ai có trang Khách tiềm năng cũng ghi được)."""
    b = await request.json()
    with db.cursor() as con:
        _fb_row(con, fid)
        if b.get("delete"):
            t = con.execute("SELECT * FROM care_fb_touch WHERE id=? AND fb_id=?", (b["delete"], fid)).fetchone()
            if t and (t["username"] == user["username"] or is_mgr(user)):
                con.execute("DELETE FROM care_fb_touch WHERE id=?", (t["id"],))
            return {"ok": True}
        kind = b.get("kind") if b.get("kind") in dict(FB_TOUCH) else "like"
        d = _d(b.get("d")) or _today().isoformat()
        con.execute("INSERT INTO care_fb_touch(fb_id,username,name,kind,d,note,created) VALUES(?,?,?,?,?,?,?)",
                    (fid, user["username"], user.get("display_name") or user["username"], kind, d, str(b.get("note") or "").strip()[:300], _now()))
        con.execute("UPDATE care_fb SET updated=? WHERE id=?", (_now(), fid))
    return {"ok": True}
