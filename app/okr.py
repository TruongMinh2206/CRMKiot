"""Mục tiêu OKR (Objectives & Key Results) của LB Global.

Cách làm theo bài học của Intel / Google / Spotify:
- Hai cấp: Công ty và Phòng ban, theo chu kỳ (thường là quý). Không bắt buộc OKR cá nhân; việc hằng ngày ở Giao việc & KPI.
- Mỗi Mục tiêu (O) có 2–4 Kết quả then chốt (KR) đo được. KR có thể tự lấy số từ CRM (doanh số, khách mới, khách có mua,
  việc đã duyệt, đơn đóng ở kho) hoặc nhập tay khi check-in.
- Mục tiêu "Cam kết" phải đạt 100%; "Thách thức" đạt ~70% là tốt. OKR tách khỏi lương thưởng (KPI vẫn ở trang KPI).
- Check-in hằng tuần: số hiện tại + độ tự tin 1–10 + ghi chú. Mọi người xem được OKR của nhau (minh bạch);
  số doanh số chỉ hiện với người được xem doanh số, người khác thấy phần trăm.
"""
import json
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, work
from .main_auth import current_user, is_admin, can

router = APIRouter(prefix="/api/okr")
LEVELS = {"company": "Công ty", "dept": "Phòng ban"}
KINDS = {"committed": "Cam kết", "aspirational": "Thách thức"}
# Chỉ số tự lấy từ CRM cho KR: (tên, đơn vị, nhạy cảm — chỉ người xem doanh số thấy số)
METRICS = {
    "manual": ("Nhập tay khi check-in", "", False),
    "revenue": ("Doanh số (hoá đơn hoàn thành, theo người bán)", "đ", True),
    "buyers": ("Số khách có mua", "khách", False),
    "new_customers": ("Khách mới tạo trên KiotViet", "khách", False),
    "work_done": ("Việc nội bộ đã duyệt", "việc", False),
    "pack_orders": ("Đơn đóng hàng đã quét ở kho", "đơn", False),
}
REVENUE_PAGES = {"overview", "board", "kpi", "sales", "customers", "trend", "debts", "campaign"}


def _boss(user):
    return is_admin(user) or can(user, "task_all")          # quản trị / Ban giám đốc


def _sees_money(user):
    return _boss(user) or bool(set(user.get("pages") or []) & REVENUE_PAGES)


def _can_obj(user, o):
    """Sửa mục tiêu / KR: BGĐ mọi mục tiêu; trưởng phòng mục tiêu của phòng mình; người phụ trách mục tiêu của mình."""
    if _boss(user):
        return True
    if o["level"] == "dept" and can(user, "work_manage") and (user.get("dept") or "") == o["dept"]:
        return True
    return o["owner"] == user["username"]


def _can_checkin(user, o, kr):
    return _can_obj(user, o) or kr["owner"] == user["username"]


def _period(cycle):
    t = min(cycle["end_d"], date.today().isoformat())
    return cycle["start_d"], t


def _measure(metric, params, cycle):
    """Số hiện tại của KR tự động trong kỳ của chu kỳ."""
    f, t = _period(cycle)
    if t < f:
        return 0
    p = params or {}
    sales = [s for s in (p.get("sales") or []) if s]
    q = ",".join("?" * len(sales))
    if metric == "revenue":
        w = f" AND sold_by_name IN ({q})" if sales else ""
        return db.one(f"SELECT COALESCE(SUM(COALESCE(net_total,total)),0) v FROM invoices WHERE status=1 AND purchase_date BETWEEN ? AND ?{w}",
                      (f, t + " 23:59:59", *sales))["v"]
    if metric == "buyers":
        w = f" AND sold_by_name IN ({q})" if sales else ""
        return db.one(f"SELECT COUNT(DISTINCT customer_id) v FROM invoices WHERE status=1 AND customer_id IS NOT NULL AND purchase_date BETWEEN ? AND ?{w}",
                      (f, t + " 23:59:59", *sales))["v"]
    if metric == "new_customers":
        from .reports import sale_expr
        w = f" AND {sale_expr()} IN ({q})" if sales else ""
        return db.one(f"SELECT COUNT(*) v FROM customers c WHERE c.created_date BETWEEN ? AND ?{w}", (f, t + " 23:59:59", *sales))["v"]
    if metric == "work_done":
        w, a = "", []
        if p.get("dept"):
            w += " AND dept=?"
            a.append(p["dept"])
        if p.get("who"):
            w += " AND assignee=?"
            a.append(p["who"])
        return db.one(f"SELECT COUNT(*) v FROM work_items WHERE status='approved' AND substr(COALESCE(approved_at,done_at),1,10) BETWEEN ? AND ?{w}",
                      (f, t, *a))["v"]
    if metric == "pack_orders":
        w, a = ("", []) if not p.get("who") else (" AND username=?", [p["who"]])
        return db.one(f"SELECT COUNT(*) v FROM pack_scans WHERE step='packed' AND void=0 AND at BETWEEN ? AND ?{w}", (f, t + " 23:59:59", *a))["v"]
    return None


def _pct(start, target, cur):
    if cur is None or target is None or target == start:
        return None
    return round((cur - (start or 0)) / (target - (start or 0)) * 100, 1)


def _load(cycle, user):
    names = {p["username"]: p["name"] for p in work.people()}
    money = _sees_money(user)
    objs = db.rows("SELECT * FROM okr_objectives WHERE cycle_id=? ORDER BY level='dept', dept, position, id", (cycle["id"],))
    krs = db.rows("SELECT k.* FROM okr_krs k JOIN okr_objectives o ON o.id=k.obj_id WHERE o.cycle_id=? ORDER BY k.position, k.id", (cycle["id"],))
    last = {r["kr_id"]: r for r in db.rows("""SELECT c.* FROM okr_checkins c JOIN (SELECT kr_id, MAX(id) mid FROM okr_checkins GROUP BY kr_id) m
                                              ON m.mid=c.id""")}
    by = {}
    for k in krs:
        params = json.loads(k["params"] or "{}")
        cur = _measure(k["metric"], params, cycle) if k["metric"] != "manual" else k["current"]
        pct = _pct(k["start_val"], k["target"], cur)
        lc = last.get(k["id"])
        sens = METRICS.get(k["metric"], ("", "", False))[2]
        hide = sens and not money and k["owner"] != user["username"]
        by.setdefault(k["obj_id"], []).append({
            "id": k["id"], "title": k["title"], "owner": k["owner"], "owner_name": names.get(k["owner"], k["owner"] or ""),
            "unit": k["unit"] or METRICS.get(k["metric"], ("", ""))[1], "metric": k["metric"], "params": params,
            "start": None if hide else k["start_val"], "target": None if hide else k["target"], "current": None if hide else cur,
            "pct": pct, "hidden": hide, "confidence": lc["confidence"] if lc else None, "last_at": lc["at"] if lc else None,
            "last_note": lc["note"] if lc else ""})
    out = []
    for o in objs:
        L = by.get(o["id"], [])
        ps = [max(0, min(100, k["pct"])) for k in L if k["pct"] is not None]
        conf = [k["confidence"] for k in L if k["confidence"] is not None]
        out.append({**{x: o[x] for x in ("id", "level", "dept", "owner", "title", "note", "parent_id", "kind", "position")},
                    "owner_name": names.get(o["owner"], o["owner"] or ""), "krs": L,
                    "pct": round(sum(ps) / len(ps), 1) if ps else None,
                    "confidence": round(sum(conf) / len(conf), 1) if conf else None,
                    "can_edit": _can_obj(user, o),
                    "can_checkin": [k["id"] for k in L if _can_checkin(user, o, k)]})
    return out


def _cycle(cid=None):
    if cid:
        c = db.one("SELECT * FROM okr_cycles WHERE id=?", (cid,))
    else:
        today = date.today().isoformat()
        c = (db.one("SELECT * FROM okr_cycles WHERE start_d<=? AND end_d>=? ORDER BY start_d DESC LIMIT 1", (today, today))
             or db.one("SELECT * FROM okr_cycles ORDER BY start_d DESC LIMIT 1"))
    return c


@router.get("")
def overview(cycle: int = None, user=Depends(current_user)):
    cycles = db.rows("SELECT * FROM okr_cycles ORDER BY start_d DESC")
    c = _cycle(cycle)
    objs = _load(c, user) if c else []
    krs = [k for o in objs for k in o["krs"]]
    week = date.today().isocalendar()[:2]
    def this_week(s):
        try:
            return datetime.fromisoformat(s[:10]).date().isocalendar()[:2] == week
        except (TypeError, ValueError):
            return False
    comp = [o["pct"] for o in objs if o["level"] == "company" and o["pct"] is not None]
    mine_depts = sorted({d["code"] for d in work.depts()} if _boss(user) else
                        ({user.get("dept")} if can(user, "work_manage") and user.get("dept") else set()))
    return {"cycles": cycles, "cycle": c, "objectives": objs,
            "summary": {"company_pct": round(sum(comp) / len(comp), 1) if comp else None, "objectives": len(objs), "krs": len(krs),
                        "risk": sum(1 for k in krs if (k["confidence"] is not None and k["confidence"] <= 4)),
                        "checked_week": sum(1 for k in krs if this_week(k["last_at"])), "manual": sum(1 for k in krs if k["metric"] == "manual")},
            "me": {"username": user["username"], "boss": _boss(user), "dept": user.get("dept") or "", "money": _sees_money(user),
                   "dept_edit": mine_depts},
            "people": [{"username": p["username"], "name": p["name"], "dept": p["dept"]} for p in work.people()],
            "depts": [{"code": d["code"], "name": d["name"]} for d in work.depts()],
            "metrics": {k: {"name": v[0], "unit": v[1]} for k, v in METRICS.items()},
            "levels": LEVELS, "kinds": KINDS}


def _now():
    return work._iso(work.now())


@router.post("/cycle")
async def cycle_save(request: Request, user=Depends(current_user)):
    if not _boss(user):
        raise HTTPException(403, "Chỉ Ban giám đốc / quản trị tạo chu kỳ OKR")
    b = await request.json()
    name, s, e = str(b.get("name") or "").strip(), str(b.get("start") or "")[:10], str(b.get("end") or "")[:10]
    if not name or not s or not e or e < s:
        raise HTTPException(400, "Nhập tên chu kỳ, ngày bắt đầu và kết thúc")
    with db.cursor() as con:
        if b.get("id"):
            con.execute("UPDATE okr_cycles SET name=?, start_d=?, end_d=? WHERE id=?", (name, s, e, int(b["id"])))
            cid = int(b["id"])
        else:
            cid = con.execute("INSERT INTO okr_cycles(name,start_d,end_d,created,created_by) VALUES(?,?,?,?,?)",
                              (name, s, e, _now(), user["username"])).lastrowid
    return {"ok": True, "id": cid}


@router.post("/objective")
async def objective_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        if b.get("id"):
            o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (int(b["id"]),)).fetchone()
            if not o:
                raise HTTPException(404, "Không thấy mục tiêu")
            if not _can_obj(user, o):
                raise HTTPException(403, "Bạn không sửa được mục tiêu này")
            if b.get("delete"):
                con.execute("DELETE FROM okr_checkins WHERE kr_id IN (SELECT id FROM okr_krs WHERE obj_id=?)", (o["id"],))
                con.execute("DELETE FROM okr_krs WHERE obj_id=?", (o["id"],))
                con.execute("UPDATE okr_objectives SET parent_id=NULL WHERE parent_id=?", (o["id"],))
                con.execute("DELETE FROM okr_objectives WHERE id=?", (o["id"],))
                return {"ok": True}
        level = b.get("level") if b.get("level") in LEVELS else "dept"
        dept = (b.get("dept") or "").strip() if level == "dept" else ""
        title = str(b.get("title") or "").strip()
        if not title:
            raise HTTPException(400, "Nhập nội dung mục tiêu")
        probe = {"level": level, "dept": dept, "owner": b.get("owner") or user["username"]}
        can_set = _boss(user) or (level == "dept" and can(user, "work_manage") and (user.get("dept") or "") == dept)
        same_place = b.get("id") and o["level"] == level and (o["dept"] or "") == dept and o["owner"] == user["username"]
        if not (can_set or same_place):
            raise HTTPException(403, "Mục tiêu công ty do Ban giám đốc đặt; mục tiêu phòng do trưởng phòng của phòng đó đặt")
        vals = (int(b.get("cycle_id") or 0), level, dept, probe["owner"], title[:300], str(b.get("note") or "")[:2000],
                int(b["parent_id"]) if b.get("parent_id") else None, b.get("kind") if b.get("kind") in KINDS else "aspirational")
        if not vals[0] or not con.execute("SELECT 1 FROM okr_cycles WHERE id=?", (vals[0],)).fetchone():
            raise HTTPException(400, "Chưa chọn chu kỳ")
        if b.get("id"):
            con.execute("UPDATE okr_objectives SET cycle_id=?, level=?, dept=?, owner=?, title=?, note=?, parent_id=?, kind=? WHERE id=?",
                        vals + (int(b["id"]),))
            oid = int(b["id"])
        else:
            oid = con.execute("""INSERT INTO okr_objectives(cycle_id,level,dept,owner,title,note,parent_id,kind,created,created_by)
                                 VALUES(?,?,?,?,?,?,?,?,?,?)""", vals + (_now(), user["username"])).lastrowid
    return {"ok": True, "id": oid}


def _num(v):
    try:
        return float(str(v).replace(",", ".")) if v not in (None, "") else None
    except ValueError:
        raise HTTPException(400, "Số không hợp lệ")


@router.post("/kr")
async def kr_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        kr = con.execute("SELECT * FROM okr_krs WHERE id=?", (int(b["id"]),)).fetchone() if b.get("id") else None
        oid = kr["obj_id"] if kr else int(b.get("obj_id") or 0)
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (oid,)).fetchone()
        if not o:
            raise HTTPException(404, "Không thấy mục tiêu")
        if not _can_obj(user, o):
            raise HTTPException(403, "Bạn không sửa được KR của mục tiêu này")
        if kr and b.get("delete"):
            con.execute("DELETE FROM okr_checkins WHERE kr_id=?", (kr["id"],))
            con.execute("DELETE FROM okr_krs WHERE id=?", (kr["id"],))
            return {"ok": True}
        title = str(b.get("title") or "").strip()
        target = _num(b.get("target"))
        if not title or target is None:
            raise HTTPException(400, "Nhập nội dung KR và chỉ tiêu cần đạt")
        metric = b.get("metric") if b.get("metric") in METRICS else "manual"
        params = b.get("params") if isinstance(b.get("params"), dict) else {}
        vals = (oid, title[:300], b.get("owner") or o["owner"], str(b.get("unit") or "")[:20], _num(b.get("start")) or 0, target, metric,
                json.dumps(params, ensure_ascii=False))
        if kr:
            con.execute("UPDATE okr_krs SET obj_id=?, title=?, owner=?, unit=?, start_val=?, target=?, metric=?, params=? WHERE id=?",
                        vals + (kr["id"],))
            kid = kr["id"]
        else:
            kid = con.execute("INSERT INTO okr_krs(obj_id,title,owner,unit,start_val,target,metric,params,current,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                              vals + (_num(b.get("start")) or 0, _now())).lastrowid
    return {"ok": True, "id": kid}


@router.post("/kr/{kid}/checkin")
async def checkin(kid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        kr = con.execute("SELECT * FROM okr_krs WHERE id=?", (kid,)).fetchone()
        if not kr:
            raise HTTPException(404, "Không thấy KR")
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (kr["obj_id"],)).fetchone()
        if not _can_checkin(user, o, kr):
            raise HTTPException(403, "Chỉ người phụ trách KR / mục tiêu hoặc trưởng phòng check-in được")
        conf = int(b.get("confidence") or 0)
        if not 1 <= conf <= 10:
            raise HTTPException(400, "Chọn độ tự tin từ 1 đến 10")
        val = _num(b.get("value"))
        if kr["metric"] == "manual":
            if val is None:
                raise HTTPException(400, "Nhập số hiện tại")
            con.execute("UPDATE okr_krs SET current=? WHERE id=?", (val, kid))
        else:
            c = con.execute("SELECT * FROM okr_cycles WHERE id=?", (o["cycle_id"],)).fetchone()
            val = _measure(kr["metric"], json.loads(kr["params"] or "{}"), dict(c))
        con.execute("INSERT INTO okr_checkins(kr_id,at,by,value,confidence,note) VALUES(?,?,?,?,?,?)",
                    (kid, _now(), user["username"], val, conf, str(b.get("note") or "")[:1000]))
    return {"ok": True}


@router.get("/kr/{kid}/history")
def history(kid: int, user=Depends(current_user)):
    kr = db.one("SELECT k.*, o.owner o_owner FROM okr_krs k JOIN okr_objectives o ON o.id=k.obj_id WHERE k.id=?", (kid,))
    if not kr:
        raise HTTPException(404, "Không thấy KR")
    names = {p["username"]: p["name"] for p in work.people()}
    hide = METRICS.get(kr["metric"], ("", "", False))[2] and not _sees_money(user) and kr["owner"] != user["username"]
    rows = db.rows("SELECT * FROM okr_checkins WHERE kr_id=? ORDER BY id DESC LIMIT 100", (kid,))
    for r in rows:
        r["by_name"] = names.get(r["by"], r["by"])
        if hide:
            r["value"] = None
    return {"rows": rows}
