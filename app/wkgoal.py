"""KPI chỉ tiêu theo tuần (mỗi người một bộ chỉ tiêu mỗi tháng, tự điền kết quả từng tuần) và bảng Phân công mảng việc của phòng.
Làm theo các tab "KPI mm.yyyy" và "PHÂN CÔNG" trong file Google Sheet của phòng HCNS."""
import json
from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from . import db, work
from .main_auth import current_user

router = APIRouter(prefix="/api/wkgoal")
CAP = 1.3                                   # % hoàn thành tối đa của một chỉ tiêu (130%)
RANKS = [(85, "Đạt"), (70, "Cần cải thiện"), (0, "Không đạt")]
MGR_DEFAULT = [{"name": "Kết quả KPI bình quân nhân viên", "weight": 70, "auto": "avg"},
               {"name": "Tiến độ / điều phối công việc phòng", "weight": 15, "result": None},
               {"name": "Báo cáo & chủ động quản lý", "weight": 15, "result": None}]


def _now():
    return work.now().isoformat(timespec="minutes")


def _ym(s):
    try:
        y, m = str(s or "")[:7].split("-")
        return date(int(y), int(m), 1)
    except Exception:
        raise HTTPException(400, "Tháng không hợp lệ")


def weeks_of(ym):
    """Các tuần (thứ 2 → thứ 7) của tháng. Tuần vắt qua hai tháng thuộc về tháng chứa ngày thứ 5 của tuần đó
    (vd tuần 30/11–05/12 tính cho tháng 12), khớp cách phòng HCNS đang chia."""
    first = _ym(ym)
    d = first - timedelta(days=first.weekday())            # thứ 2 của tuần chứa ngày 1
    out = []
    while True:
        thu = d + timedelta(days=3)
        if (thu.year, thu.month) == (first.year, first.month):
            sat = d + timedelta(days=5)
            out.append({"n": len(out) + 1, "from": d.isoformat(), "to": sat.isoformat(), "label": f"{d:%d/%m} – {sat:%d/%m}"})
        elif thu > first:
            break
        d += timedelta(days=7)
    return out


def _dept(user, dept):
    dept = dept or user.get("dept") or ""
    if not (work._see_all(user) or user.get("dept") == dept):
        raise HTTPException(403, "Bạn chỉ xem được phòng của mình")
    return dept


def _doc(dept, key, default=None):
    r = db.one("SELECT data FROM dept_docs WHERE dept=? AND key=?", (dept, key))
    return json.loads(r["data"]) if r and r["data"] else default


def _put_doc(con, dept, key, data, who):
    con.execute("""INSERT INTO dept_docs(dept,key,data,updated,updated_by) VALUES(?,?,?,?,?)
                   ON CONFLICT(dept,key) DO UPDATE SET data=excluded.data, updated=excluded.updated, updated_by=excluded.updated_by""",
                (dept, key, json.dumps(data, ensure_ascii=False), _now(), who))


def _num(v):
    if v is None or str(v).strip() == "":
        return None
    try:
        return float(str(v).replace("%", "").replace(" ", "").replace(",", "."))
    except ValueError:
        raise HTTPException(400, f"“{v}” không phải là số")


def rank_of(pct):
    return None if pct is None else next(l for lo, l in RANKS if pct >= lo)


def calc(goals):
    """Điền KQ TB, % hoàn thành, điểm cho từng chỉ tiêu; trả tổng điểm (%) của người đó.
    Tổng = Σ điểm / Σ trọng số, chỉ tính các chỉ tiêu đã có ít nhất một tuần có số."""
    pts = wts = 0.0
    filled = 0
    for g in goals:
        vs = [v for v in g["vals"].values() if v is not None]
        g["avg"] = sum(vs) / len(vs) if vs else None
        g["sum"] = sum(vs) if vs else None
        g["pct"] = g["point"] = None
        if g["kind"] != "kpi" or g["avg"] is None or not g["target"]:
            continue
        g["pct"] = min(g["avg"] / g["target"], CAP)
        g["point"] = g["pct"] * (g["weight"] or 0)
        pts += g["point"]
        wts += g["weight"] or 0
        filled += 1
    return (round(pts / wts * 100, 1) if wts else None), filled


@router.get("")
def month(dept: str = None, ym: str = None, user=Depends(current_user)):
    dept = _dept(user, dept)
    t = work.now()
    ym = (ym or t.strftime("%Y-%m"))[:7]
    first = _ym(ym)
    last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    mgr = bool(work._mgr_of(user, dept))
    me = user["username"]
    P = {p["username"]: p for p in work.people()}
    goals = db.rows("SELECT * FROM kpi_goals WHERE dept=? AND ym=? ORDER BY username, pos, id", (dept, ym))
    vals = {}
    if goals:
        q = ",".join("?" * len(goals))
        for v in db.rows(f"SELECT goal_id, week, value FROM kpi_vals WHERE goal_id IN ({q})", [g["id"] for g in goals]):
            vals.setdefault(v["goal_id"], {})[v["week"]] = v["value"]
    cfg = _doc(dept, "kpi:" + ym, {}) or {}
    # KPI năng suất (giờ đã duyệt / giờ khoán) của cùng tháng, lấy từ Giao việc
    prod = {}
    try:
        if first <= t.date():
            prod = {r["username"]: r["kpi_pct"] for r in work.kpi_rows(dept, first, min(last, t.date()), t)}
    except Exception:
        prod = {}
    by = {}
    for g in goals:
        g["vals"] = vals.get(g["id"], {})
        by.setdefault(g["username"], []).append(g)
    order = [p["username"] for p in P.values() if p["dept"] == dept and not p["manager"]] + \
            [p["username"] for p in P.values() if p["dept"] == dept and p["manager"]]
    people = []
    for u in sorted(by, key=lambda u: (order.index(u) if u in order else 99, u)):
        total, filled = calc(by[u])
        kpis = [g for g in by[u] if g["kind"] == "kpi"]
        cv = sum(g["sum"] or 0 for g in by[u] if g["kind"] == "info")
        pr = prod.get(u)
        people.append({"username": u, "name": P[u]["name"] if u in P else u, "manager": bool(P.get(u, {}).get("manager")),
                       "goals": by[u], "total": total, "rank": rank_of(total), "filled": filled, "n_kpi": len(kpis),
                       "weight_sum": round(sum(g["weight"] or 0 for g in kpis), 4), "info_total": cv if any(g["kind"] == "info" for g in by[u]) else None,
                       "prod": pr, "month": round(total * 0.5 + pr * 0.5, 1) if total is not None and pr is not None else None,
                       "can_edit": mgr or (u == me and not cfg.get("locked"))})
    top = max((p["info_total"] or 0 for p in people), default=0)
    for p in people:
        p["top"] = bool(top) and p["info_total"] == top
    # KPI trưởng phòng: dòng "bình quân nhân viên" tự tính từ những người được chọn (mặc định: nhân viên có chỉ tiêu)
    avg_users = cfg.get("avg_users") or [p["username"] for p in people if not p["manager"]]
    sc = [p["total"] for p in people if p["username"] in avg_users and p["total"] is not None]
    avg = round(sum(sc) / len(sc), 1) if sc else None
    items = [dict(x) for x in (cfg.get("mgr") or MGR_DEFAULT)]
    tot, ok = 0.0, True
    for it in items:
        if it.get("auto") == "avg":
            it["result"] = avg
        it["point"] = round(it["result"] * (it.get("weight") or 0) / 100, 1) if it.get("result") is not None else None
        if it["point"] is None:
            ok = False
        else:
            tot += it["point"]
    months = [r["ym"] for r in db.rows("SELECT DISTINCT ym FROM kpi_goals WHERE dept=? ORDER BY ym DESC", (dept,))]
    return {"dept": dept, "ym": ym, "weeks": weeks_of(ym), "people": people, "locked": bool(cfg.get("locked")), "months": months,
            "mgr": {"items": items, "total": round(tot, 1) if ok and items else None, "rank": rank_of(tot) if ok and items else None,
                    "avg_users": avg_users, "show": bool(cfg.get("mgr")) or mgr},
            "can": {"manage": mgr}, "me": me, "cap": int(CAP * 100), "ranks": RANKS,
            "staff": [{"username": p["username"], "name": p["name"], "manager": p["manager"]} for p in P.values() if p["dept"] == dept]}


def _goal(con, gid):
    g = con.execute("SELECT * FROM kpi_goals WHERE id=?", (gid,)).fetchone()
    if not g:
        raise HTTPException(404, "Không có chỉ tiêu này")
    return dict(g)


@router.post("/val")
async def val(request: Request, user=Depends(current_user)):
    """Điền kết quả một tuần của một chỉ tiêu (để trống = xoá số)."""
    b = await request.json()
    with db.cursor() as con:
        g = _goal(con, b.get("goal_id"))
        mgr = work._mgr_of(user, g["dept"])
        if not mgr:
            if g["username"] != user["username"]:
                raise HTTPException(403, "Đây là chỉ tiêu của người khác")
            if (_doc(g["dept"], "kpi:" + g["ym"], {}) or {}).get("locked"):
                raise HTTPException(403, "Tháng này quản lý đã khoá, không sửa được nữa")
        week = int(b.get("week") or 0)
        if not 1 <= week <= len(weeks_of(g["ym"])):
            raise HTTPException(400, "Tuần không hợp lệ")
        v = _num(b.get("value"))
        if v is None:
            con.execute("DELETE FROM kpi_vals WHERE goal_id=? AND week=?", (g["id"], week))
        else:
            con.execute("""INSERT INTO kpi_vals(goal_id,week,value,updated,updated_by) VALUES(?,?,?,?,?)
                           ON CONFLICT(goal_id,week) DO UPDATE SET value=excluded.value, updated=excluded.updated, updated_by=excluded.updated_by""",
                        (g["id"], week, v, _now(), user["username"]))
    return {"ok": True}


@router.post("/note")
async def note(request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        g = _goal(con, b.get("goal_id"))
        if not (work._mgr_of(user, g["dept"]) or g["username"] == user["username"]):
            raise HTTPException(403, "Đây là chỉ tiêu của người khác")
        con.execute("UPDATE kpi_goals SET note=? WHERE id=?", ((b.get("note") or "").strip()[:500], g["id"]))
    return {"ok": True}


def _need_mgr(user, dept):
    if not work._mgr_of(user, dept):
        raise HTTPException(403, "Chỉ quản lý phòng mới sửa được phần này")


@router.post("/goal")
async def goal(request: Request, user=Depends(current_user)):
    """Thêm / sửa / xoá một chỉ tiêu (quản lý phòng)."""
    b = await request.json()
    with db.cursor() as con:
        if b.get("id"):
            g = _goal(con, b["id"])
            _need_mgr(user, g["dept"])
            if b.get("delete"):
                con.execute("DELETE FROM kpi_vals WHERE goal_id=?", (g["id"],))
                con.execute("DELETE FROM kpi_goals WHERE id=?", (g["id"],))
                return {"ok": True}
        else:
            g = {"dept": b.get("dept"), "ym": str(b.get("ym") or "")[:7], "username": b.get("username")}
            _need_mgr(user, g["dept"])
            _ym(g["ym"])
            if not g["username"]:
                raise HTTPException(400, "Chọn nhân sự")
        name = (b.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "Nhập tên chỉ tiêu")
        kind = "info" if b.get("kind") == "info" else "kpi"
        target, weight = _num(b.get("target")), _num(b.get("weight"))
        if kind == "kpi" and (not target or target <= 0):
            raise HTTPException(400, "Mục tiêu mỗi tuần phải lớn hơn 0")
        if kind == "kpi" and (weight is None or weight < 0):
            raise HTTPException(400, "Nhập trọng số")
        row = (name, target, (b.get("unit") or "").strip(), 1 if b.get("is_pct") else 0, weight or 0, kind, int(b.get("pos") or 0))
        if b.get("id"):
            con.execute("UPDATE kpi_goals SET name=?,target=?,unit=?,is_pct=?,weight=?,kind=?,pos=?,username=? WHERE id=?",
                        row + (b.get("username") or g["username"], g["id"]))
            return {"ok": True, "id": g["id"]}
        pos = con.execute("SELECT COALESCE(MAX(pos),0)+1 p FROM kpi_goals WHERE dept=? AND ym=? AND username=?",
                          (g["dept"], g["ym"], g["username"])).fetchone()["p"]
        cur = con.execute("INSERT INTO kpi_goals(name,target,unit,is_pct,weight,kind,pos,dept,ym,username,created,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                          row[:6] + (b.get("pos") or pos, g["dept"], g["ym"], g["username"], _now(), user["username"]))
        return {"ok": True, "id": cur.lastrowid}


@router.post("/copy")
async def copy(request: Request, user=Depends(current_user)):
    """Chép bộ chỉ tiêu (không chép kết quả) từ một tháng sang tháng khác đang trống."""
    b = await request.json()
    dept, src, dst = b.get("dept"), str(b.get("from_ym") or "")[:7], str(b.get("to_ym") or "")[:7]
    _need_mgr(user, dept)
    _ym(src), _ym(dst)
    with db.cursor() as con:
        if con.execute("SELECT 1 FROM kpi_goals WHERE dept=? AND ym=? LIMIT 1", (dept, dst)).fetchone():
            raise HTTPException(400, "Tháng này đã có chỉ tiêu — sửa trực tiếp hoặc xoá hết rồi mới chép")
        rows = con.execute("SELECT * FROM kpi_goals WHERE dept=? AND ym=? ORDER BY username, pos, id", (dept, src)).fetchall()
        if not rows:
            raise HTTPException(400, "Tháng nguồn chưa có chỉ tiêu nào")
        for g in rows:
            con.execute("INSERT INTO kpi_goals(name,target,unit,is_pct,weight,kind,pos,dept,ym,username,created,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (g["name"], g["target"], g["unit"], g["is_pct"], g["weight"], g["kind"], g["pos"], dept, dst, g["username"], _now(), user["username"]))
        old = _doc(dept, "kpi:" + src, {}) or {}
        if old.get("mgr") or old.get("avg_users"):
            _put_doc(con, dept, "kpi:" + dst, {"mgr": [dict(x, result=None) if not x.get("auto") else x for x in old.get("mgr") or []],
                                               "avg_users": old.get("avg_users")}, user["username"])
    return {"ok": True, "copied": len(rows)}


@router.post("/month")
async def month_save(request: Request, user=Depends(current_user)):
    """Khoá / mở tháng, KPI trưởng phòng, danh sách người tính vào bình quân."""
    b = await request.json()
    dept, ym = b.get("dept"), str(b.get("ym") or "")[:7]
    _need_mgr(user, dept)
    _ym(ym)
    cfg = _doc(dept, "kpi:" + ym, {}) or {}
    if "locked" in b:
        cfg["locked"] = bool(b["locked"])
    if "avg_users" in b:
        cfg["avg_users"] = [str(u) for u in (b["avg_users"] or [])]
    if "mgr" in b:
        items = []
        for x in (b["mgr"] or [])[:12]:
            nm = (x.get("name") or "").strip()
            if nm:
                items.append({"name": nm, "weight": _num(x.get("weight")) or 0, **({"auto": "avg"} if x.get("auto") == "avg" else {"result": _num(x.get("result"))})})
        cfg["mgr"] = items
    with db.cursor() as con:
        _put_doc(con, dept, "kpi:" + ym, cfg, user["username"])
    return {"ok": True}


@router.post("/import")
async def import_month(request: Request, user=Depends(current_user)):
    """Nạp cả tháng từ bảng tính cũ: thay toàn bộ chỉ tiêu + kết quả của tháng đó. Chỉ quản lý phòng."""
    b = await request.json()
    dept, ym = b.get("dept"), str(b.get("ym") or "")[:7]
    _need_mgr(user, dept)
    _ym(ym)
    nw = len(weeks_of(ym))
    n = 0
    with db.cursor() as con:
        con.execute("DELETE FROM kpi_vals WHERE goal_id IN (SELECT id FROM kpi_goals WHERE dept=? AND ym=?)", (dept, ym))
        con.execute("DELETE FROM kpi_goals WHERE dept=? AND ym=?", (dept, ym))
        for p in b.get("people") or []:
            for i, g in enumerate(p.get("goals") or []):
                cur = con.execute("INSERT INTO kpi_goals(name,target,unit,is_pct,weight,kind,pos,dept,ym,username,note,created,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                  (g["name"].strip(), _num(g.get("target")), g.get("unit") or "", 1 if g.get("is_pct") else 0, _num(g.get("weight")) or 0,
                                   "info" if g.get("kind") == "info" else "kpi", i + 1, dept, ym, p["username"], g.get("note") or "", _now(), user["username"]))
                n += 1
                for w, v in enumerate((g.get("vals") or [])[:nw], 1):
                    v = _num(v)
                    if v is not None:
                        con.execute("INSERT INTO kpi_vals(goal_id,week,value,updated,updated_by) VALUES(?,?,?,?,?)", (cur.lastrowid, w, v, _now(), user["username"]))
        if b.get("cfg") is not None:
            _put_doc(con, dept, "kpi:" + ym, b["cfg"], user["username"])
    return {"ok": True, "goals": n}


# ---------------------------------------------------------------------------
# Phân công mảng việc của phòng
# ---------------------------------------------------------------------------
ROLES = ["Chính", "Hỗ trợ", "Phê duyệt", "Quản lý/Phê duyệt", "Định hướng", "Đồng phụ trách", "Theo dõi chi phí"]


@router.get("/assign")
def assign(dept: str = None, user=Depends(current_user)):
    dept = _dept(user, dept)
    d = _doc(dept, "assign", None) or {"cols": [], "rows": []}
    r = db.one("SELECT updated, updated_by FROM dept_docs WHERE dept=? AND key='assign'", (dept,)) or {}
    return {"dept": dept, "cols": d["cols"], "rows": d["rows"], "roles": ROLES, "can": {"manage": bool(work._mgr_of(user, dept))},
            "me": user["username"], "updated": r.get("updated"), "updated_by": r.get("updated_by"),
            "staff": [{"username": p["username"], "name": p["name"]} for p in work.people() if p["dept"] == dept]}


@router.post("/assign")
async def assign_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    dept = b.get("dept")
    _need_mgr(user, dept)
    cols = [{"key": str(c.get("key") or f"c{i}")[:20], "label": (c.get("label") or "").strip()[:80], "username": c.get("username") or ""}
            for i, c in enumerate((b.get("cols") or [])[:12]) if (c.get("label") or "").strip()]
    keys = {c["key"] for c in cols}
    rows = [{"name": (r.get("name") or "").strip()[:200], "group": bool(r.get("group")), "hl": bool(r.get("hl")),
             "roles": {k: str(v).strip()[:40] for k, v in (r.get("roles") or {}).items() if k in keys and str(v or "").strip()}}
            for r in (b.get("rows") or [])[:400] if (r.get("name") or "").strip()]
    with db.cursor() as con:
        _put_doc(con, dept, "assign", {"cols": cols, "rows": rows}, user["username"])
    return {"ok": True, "rows": len(rows)}
