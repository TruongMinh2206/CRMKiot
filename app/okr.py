"""Mục tiêu OKR của LB Global — theo đặc tả LB-OKR-Master-Prompt (docs/okr/PLAN.md).

Cấp: Công ty → Phòng ban → Cá nhân. Vòng đời: Nháp → Chờ duyệt → Đang thực hiện → Chờ tổng kết → Đã khóa.
Quyền kế thừa CRM: BGĐ / quản trị (task_all), trưởng phòng / leader (work_manage + phòng), HCNS (timesheet.mgr) điều phối chu kỳ.
Điểm tính ở okr_score (một nguồn). Mọi kiểm tra quyền làm ở máy chủ; danh sách / số đếm / xuất CSV chỉ gồm thứ người hỏi xem được.
"""
import csv
import io
import json
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from . import db, work
from . import okr_score as S
from .main_auth import current_user, is_admin, can

router = APIRouter(prefix="/api/okr")
LEVELS = {"company": "Công ty", "dept": "Phòng ban", "person": "Cá nhân"}
KINDS = {"committed": "Cam kết", "aspirational": "Thách thức"}
STATUS = {"draft": "Nháp", "pending": "Chờ duyệt", "active": "Đang thực hiện", "review": "Chờ tổng kết", "locked": "Đã khóa"}
VIS = {"private": "Riêng (người phụ trách và cấp quản lý)", "dept": "Trong phòng", "company": "Toàn công ty"}
KR_KINDS = {"number": "Chỉ số", "milestone": "Mốc hoàn thành", "binary": "Đạt / không đạt"}
APPROVED = ("active", "review", "locked")
KEY_FIELDS = ("target", "start_val", "weight", "owner", "metric", "params")       # đổi sau khi duyệt → phiên bản đề xuất
# Nguồn số tự động (đã kết nối dữ liệu CRM). Nguồn khác: "Chưa kết nối" → nhập tay kèm minh chứng.
METRICS = {
    "manual": ("Nhập tay khi check-in (kèm minh chứng)", "", False),
    "revenue": ("Doanh thu hoá đơn hoàn thành (theo người bán, chưa trừ trả hàng)", "đ", True),
    "buyers": ("Số khách / đại lý có đơn hợp lệ", "đại lý", False),
    "repurchase": ("Tỷ lệ đại lý mua lại (có đơn kỳ trước và kỳ này / có đơn kỳ trước)", "%", False),
    "reactivated": ("Đại lý quay lại sau ≥ 90 ngày không nhập", "đại lý", False),
    "reactivated_revenue": ("Doanh thu từ đại lý quay lại sau ≥ 90 ngày", "đ", True),
    "new_customers": ("Khách mới tạo trên KiotViet", "khách", False),
    "work_done": ("Việc nội bộ đã duyệt (Giao việc)", "việc", False),
    "pack_orders": ("Đơn đóng hàng đã quét ở kho", "đơn", False),
}
REVENUE_PAGES = {"overview", "board", "kpi", "sales", "customers", "trend", "debts", "campaign"}


# ---------------------------------------------------------------------------
# Người & quyền
# ---------------------------------------------------------------------------
def _now():
    return work.now()


def _iso():
    return work._iso(_now())


def boss(u):
    return is_admin(u) or can(u, "task_all")


def mgr_of(u, dept):
    return boss(u) or (can(u, "work_manage") and (u.get("dept") or "") == (dept or ""))


def hr(u):
    from .timesheet import mgr
    return mgr(u)


def sees_money(u):
    return boss(u) or bool(set(u.get("pages") or []) & REVENUE_PAGES)


def _delegators(u):
    """Người đã ủy quyền duyệt cho u (còn hạn)."""
    return [r["from_user"] for r in db.rows("SELECT from_user FROM okr_delegations WHERE to_user=? AND until_d>=?",
                                            (u["username"], _now().date().isoformat()))]


def can_view(u, o, kr_owners=()):
    if boss(u) or o["owner"] == u["username"] or o["created_by"] == u["username"] or u["username"] in kr_owners:
        return True
    if o["status"] in ("draft", "pending"):
        return mgr_of(u, o["dept"]) if o["level"] != "company" else False
    if o["visibility"] == "company":
        return True
    if o["visibility"] == "dept":
        return (u.get("dept") or "") == o["dept"] or mgr_of(u, o["dept"])
    return mgr_of(u, o["dept"])


def can_create(u, level, dept, owner):
    if level == "company":
        return boss(u)
    if level == "dept":
        return mgr_of(u, dept)
    return (owner == u["username"] and (u.get("dept") or "") == dept) or mgr_of(u, dept)


def can_edit(u, o):
    """Sửa nội dung — người phụ trách, người tạo, quản lý cấp duyệt (không sửa khi đã khóa)."""
    if o["status"] == "locked":
        return False
    if o["level"] == "company":
        return boss(u)
    return o["owner"] == u["username"] or o["created_by"] == u["username"] or mgr_of(u, o["dept"])


def can_approve(u, o):
    """Người duyệt: cá nhân → trưởng phòng / leader của phòng; phòng & công ty → BGĐ. Cấm tự duyệt (người gửi / người phụ trách)."""
    if u["username"] in (o["submitted_by"], o["owner"]):
        return False

    def has(x):
        return mgr_of(x, o["dept"]) if o["level"] == "person" else boss(x)
    if has(u):
        return True
    from .main_auth import resolve
    for d in _delegators(u):
        x = resolve(d)
        if x and d not in (o["submitted_by"], o["owner"]) and has(x):
            return True
    return False


def can_checkin(u, o, kr):
    if o["status"] != "active":
        return False
    return (u["username"] in (kr["owner"], o["owner"]) or u["username"] in json.loads(kr["collaborators"] or "[]")
            or mgr_of(u, o["dept"]))


def _audit(con, entity, eid, action, by, detail=None):
    con.execute("INSERT INTO okr_audit(entity,entity_id,action,by,at,detail) VALUES(?,?,?,?,?,?)",
                (entity, eid, action, by, _iso(), json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None))


def _bump(con, table, row, body):
    """Chống ghi đè: client gửi version đang thấy; khác thì từ chối."""
    v = body.get("version")
    if v is not None and int(v) != int(row["version"] or 1):
        raise HTTPException(409, "Dữ liệu vừa được người khác cập nhật — tải lại rồi thử lại")
    con.execute(f"UPDATE {table} SET version=COALESCE(version,1)+1, updated=? WHERE id=?", (_iso(), row["id"]))


# ---------------------------------------------------------------------------
# Nguồn số tự động
# ---------------------------------------------------------------------------
def measure(metric, params, f, t):
    """Số của nguồn tự động trong [f, t]. None = chưa có số (vd mẫu số 0)."""
    if t < f:
        return None
    p = params or {}
    sales = [s for s in (p.get("sales") or []) if s]
    q = ",".join("?" * len(sales))
    sw = f" AND i.sold_by_name IN ({q})" if sales else ""
    T = t + " 23:59:59"
    if metric == "revenue":
        return db.one(f"SELECT COALESCE(SUM(COALESCE(i.net_total,i.total)),0) v FROM invoices i WHERE i.status=1 AND i.purchase_date BETWEEN ? AND ?{sw}",
                      (f, T, *sales))["v"]
    if metric == "buyers":
        return db.one(f"SELECT COUNT(DISTINCT i.customer_id) v FROM invoices i WHERE i.status=1 AND i.customer_id IS NOT NULL AND i.purchase_date BETWEEN ? AND ?{sw}",
                      (f, T, *sales))["v"]
    if metric == "repurchase":
        days = (date.fromisoformat(t) - date.fromisoformat(f)).days + 1
        pf = (date.fromisoformat(f) - timedelta(days=days)).isoformat()
        prev = {r["c"] for r in db.rows(f"SELECT DISTINCT i.customer_id c FROM invoices i WHERE i.status=1 AND i.customer_id IS NOT NULL AND i.purchase_date >= ? AND i.purchase_date < ?{sw}",
                                        (pf, f, *sales))}
        if not prev:
            return None
        cur = {r["c"] for r in db.rows(f"SELECT DISTINCT i.customer_id c FROM invoices i WHERE i.status=1 AND i.purchase_date BETWEEN ? AND ?{sw}",
                                       (f, T, *sales))}
        return round(len(prev & cur) / len(prev) * 100, 2)
    if metric in ("reactivated", "reactivated_revenue"):
        rows = db.rows(f"""SELECT i.customer_id c, MIN(i.purchase_date) first_in, SUM(COALESCE(i.net_total,i.total)) rev,
                             (SELECT MAX(j.purchase_date) FROM invoices j WHERE j.customer_id=i.customer_id AND j.status=1 AND j.purchase_date < ?) last_before
                           FROM invoices i WHERE i.status=1 AND i.customer_id IS NOT NULL AND i.purchase_date BETWEEN ? AND ?{sw} GROUP BY 1""",
                       (f, f, T, *sales))
        back = [r for r in rows if r["last_before"] and
                (datetime.fromisoformat(r["first_in"][:10]) - datetime.fromisoformat(r["last_before"][:10])).days >= 90]
        return len(back) if metric == "reactivated" else sum(r["rev"] or 0 for r in back)
    if metric == "new_customers":
        from .reports import sale_expr
        w = f" AND {sale_expr()} IN ({q})" if sales else ""
        return db.one(f"SELECT COUNT(*) v FROM customers c WHERE c.created_date BETWEEN ? AND ?{w}", (f, T, *sales))["v"]
    if metric == "work_done":
        w, a = "", []
        if p.get("dept"):
            w, a = w + " AND dept=?", a + [p["dept"]]
        if p.get("who"):
            w, a = w + " AND assignee=?", a + [p["who"]]
        return db.one(f"SELECT COUNT(*) v FROM work_items WHERE status='approved' AND substr(COALESCE(approved_at,done_at),1,10) BETWEEN ? AND ?{w}",
                      (f, t, *a))["v"]
    if metric == "pack_orders":
        w, a = ("", []) if not p.get("who") else (" AND username=?", [p["who"]])
        return db.one(f"SELECT COUNT(*) v FROM pack_scans WHERE step='packed' AND void=0 AND at BETWEEN ? AND ?{w}", (f, T, *a))["v"]
    return None


def kr_value(kr, cycle, as_of=None):
    """Giá trị hiện tại (hoặc tại ngày as_of) của KR."""
    t = min(cycle["end_d"], (as_of or _now().date()).isoformat())
    if kr["metric"] and kr["metric"] != "manual":
        return measure(kr["metric"], json.loads(kr["params"] or "{}"), cycle["start_d"], t)
    if as_of is None:
        return kr["current"]
    r = db.one("SELECT value FROM okr_checkins WHERE kr_id=? AND substr(at,1,10)<=? AND value IS NOT NULL ORDER BY id DESC LIMIT 1", (kr["id"], t))
    return r["value"] if r else kr["start_val"]


# ---------------------------------------------------------------------------
# Tính toán một chu kỳ (một nguồn cho bảng, thẻ, báo cáo, CSV, snapshot)
# ---------------------------------------------------------------------------
def _cycle(cid=None):
    if cid:
        return db.one("SELECT * FROM okr_cycles WHERE id=?", (cid,))
    today = _now().date().isoformat()
    return (db.one("SELECT * FROM okr_cycles WHERE kind='quarter' AND start_d<=? AND end_d>=? ORDER BY start_d DESC LIMIT 1", (today, today))
            or db.one("SELECT * FROM okr_cycles WHERE start_d<=? AND end_d>=? ORDER BY start_d DESC LIMIT 1", (today, today))
            or db.one("SELECT * FROM okr_cycles ORDER BY start_d DESC LIMIT 1"))


def compute(cycle, user=None, as_of=None):
    """Mọi mục tiêu của chu kỳ (lọc theo quyền nếu có user) kèm KR, điểm, sức khỏe, cờ."""
    today = as_of or _now().date()
    names = {p["username"]: p["name"] for p in work.people()}
    objs = db.rows("""SELECT * FROM okr_objectives WHERE cycle_id=?
                      ORDER BY CASE level WHEN 'company' THEN 0 WHEN 'dept' THEN 1 ELSE 2 END, dept, position, id""", (cycle["id"],))
    ids = [o["id"] for o in objs] or [0]
    q = ",".join("?" * len(ids))
    krs = db.rows(f"SELECT * FROM okr_krs WHERE obj_id IN ({q}) ORDER BY position, id", tuple(ids))
    kids = [k["id"] for k in krs] or [0]
    qk = ",".join("?" * len(kids))
    ms = {}
    for m in db.rows(f"SELECT * FROM okr_milestones WHERE kr_id IN ({qk}) ORDER BY position, id", tuple(kids)):
        ms.setdefault(m["kr_id"], []).append(m)
    last = {r["kr_id"]: r for r in db.rows(f"""SELECT c.* FROM okr_checkins c JOIN (SELECT kr_id, MAX(id) mid FROM okr_checkins
                                               WHERE kr_id IN ({qk}) GROUP BY kr_id) m ON m.mid=c.id""", tuple(kids))}
    support = {s["kr_id"]: s["n"] for s in db.rows(f"SELECT kr_id, COUNT(*) n FROM okr_support WHERE status='open' AND kr_id IN ({qk}) GROUP BY kr_id",
                                                   tuple(kids))}
    pend_rev = {r["obj_id"] for r in db.rows(f"SELECT DISTINCT obj_id FROM okr_revisions WHERE status='pending' AND obj_id IN ({q})", tuple(ids))}
    align = {}
    for a in db.rows(f"SELECT * FROM okr_alignments WHERE obj_id IN ({q})", tuple(ids)):
        align.setdefault(a["obj_id"], []).append(a["parent_id"])
    by = {}
    for k in krs:
        by.setdefault(k["obj_id"], []).append(k)
    plan_c = S.plan_pct(cycle["start_d"], cycle["end_d"], today)
    ended = today.isoformat() > cycle["end_d"]
    week0 = (today - timedelta(days=today.weekday())).isoformat()
    money = sees_money(user) if user else True
    out = []
    for o in objs:
        K = by.get(o["id"], [])
        if user is not None and not can_view(user, o, {k["owner"] for k in K}):
            continue
        kr_out, items = [], []
        for k in K:
            k = dict(k, current=kr_value(k, cycle, as_of))
            raw, sc = S.kr_score(k, ms.get(k["id"]))
            due = k["due_d"] or cycle["end_d"]
            plan = S.plan_pct(cycle["start_d"], due, today) if plan_c is not None else None
            hcode, why = (S.health(sc, plan, True, ended, k["kind"] or "number", today.isoformat() > due) if o["status"] in APPROVED
                          else ("not_started", "Mục tiêu " + STATUS[o["status"]].lower() + " — chưa tính sức khỏe"))
            lc = last.get(k["id"])
            stale = o["status"] == "active" and (not lc or lc["at"][:10] < week0)
            sens = METRICS.get(k["metric"] or "manual", ("", "", False))[2]
            hide = sens and not money and user is not None and user["username"] not in (k["owner"], o["owner"])
            w = S.D(k["weight"]) if k["weight"] is not None else (S.D(100) / len(K) if K else S.D(0))
            items.append((sc, w))
            kr_out.append({
                "id": k["id"], "title": k["title"], "owner": k["owner"], "owner_name": names.get(k["owner"], k["owner"] or ""),
                "kind": k["kind"] or "number", "unit": k["unit"] or METRICS.get(k["metric"] or "manual", ("", ""))[1],
                "metric": k["metric"] or "manual", "params": json.loads(k["params"] or "{}"),
                "connected": (k["metric"] or "manual") != "manual", "weight": S.fmt(w, 2), "weight_set": k["weight"] is not None,
                "start": None if hide else k["start_val"], "target": None if hide else k["target"],
                "current": None if hide else k["current"], "hidden": hide,
                "raw": S.fmt(raw), "score": S.fmt(sc), "plan": S.fmt(plan), "health": hcode, "health_why": why,
                "confidence": lc["confidence"] if lc else None, "last_at": lc["at"] if lc else None,
                "last_by": names.get(lc["by"], lc["by"]) if lc else None,
                "stale": stale, "low_conf": bool(lc and lc["confidence"] is not None and lc["confidence"] <= 4),
                "support_open": support.get(k["id"], 0), "due": due, "version": k["version"] or 1,
                "milestones": [{"id": m["id"], "title": m["title"], "weight": m["weight"], "done": bool(m["verified_by"])} for m in ms.get(k["id"], [])],
                "binary_done": bool(k["binary_done"]), "dict": json.loads(k["dict"] or "{}"),
                "collaborators": json.loads(k["collaborators"] or "[]")})
        score, cov, complete = S.weighted(items) if items else (None, S.D(0), False)
        hcode, why = S.health(score, plan_c, complete, ended) if o["status"] in APPROVED else ("not_started", STATUS[o["status"]])
        wsum = sum(i[1] for i in items)
        out.append({
            **{x: o[x] for x in ("id", "level", "dept", "owner", "title", "note", "parent_id", "kind", "status", "visibility", "created_by",
                                 "submitted_by", "approved_by", "approved_at", "prev_id")},
            "version": o["version"] or 1, "weight": o["weight"], "owner_name": names.get(o["owner"], o["owner"] or ""),
            "status_name": STATUS[o["status"]], "review": json.loads(o["review"] or "{}"), "aligned": align.get(o["id"], []),
            "krs": kr_out, "score": S.fmt(score), "coverage": S.fmt(cov), "complete": complete, "plan": S.fmt(plan_c),
            "health": hcode, "health_why": why, "weight_ok": bool(items) and abs(wsum - 100) < S.D("0.01"),
            "rev_pending": o["id"] in pend_rev,
            "stale": any(k["stale"] for k in kr_out), "low_conf": any(k["low_conf"] for k in kr_out),
            "perm": ({"edit": can_edit(user, o), "approve": o["status"] == "pending" and can_approve(user, o),
                      "checkin": [k["id"] for k in K if can_checkin(user, o, k)],
                      "manage": mgr_of(user, o["dept"]) if o["level"] != "company" else boss(user)} if user else {})})
    return out


def summary(objs):
    """Thẻ đầu trang: trung bình danh sách (đồng trọng số, chỉ mục tiêu có số) tách khỏi điểm công ty (mục tiêu công ty đã duyệt)."""
    cnt = {k: 0 for k in S.HEALTH}
    for o in objs:
        cnt[o["health"]] = cnt.get(o["health"], 0) + 1
    have = [S.D(o["score"]) for o in objs if o["score"] is not None]
    comp = [o for o in objs if o["level"] == "company" and o["status"] in APPROVED]
    citems = [(S.D(o["score"]) if o["score"] is not None else None,
               S.D(o["weight"]) if o["weight"] is not None else S.D(100) / len(comp)) for o in comp]
    cs, ccov, cfull = S.weighted(citems) if citems else (None, S.D(0), False)
    return {"list_avg": S.fmt(sum(have) / len(have)) if have else None, "list_n": len(objs), "list_missing": len(objs) - len(have),
            "company_score": S.fmt(cs), "company_coverage": S.fmt(ccov), "company_n": len(comp), "counts": cnt,
            "stale": sum(1 for o in objs if o["stale"]), "low_conf": sum(1 for o in objs if o["low_conf"])}


# ---------------------------------------------------------------------------
# Đọc
# ---------------------------------------------------------------------------
@router.get("")
def overview(cycle: int = None, user=Depends(current_user)):
    cycles = db.rows("SELECT * FROM okr_cycles ORDER BY start_d DESC, kind")
    c = _cycle(cycle)
    objs = compute(c, user) if c else []
    me = user["username"]
    days_left = (date.fromisoformat(c["end_d"]) - _now().date()).days if c else None
    return {"cycles": cycles, "cycle": c, "days_left": days_left, "objectives": objs, "summary": summary(objs),
            "me": {"username": me, "name": user.get("display_name") or me, "dept": user.get("dept") or "", "boss": boss(user),
                   "manager": can(user, "work_manage"), "hr": hr(user), "money": sees_money(user), "admin": is_admin(user),
                   "default_tab": "company" if boss(user) else "dept" if can(user, "work_manage") else "mine"},
            "people": [{"username": p["username"], "name": p["name"], "dept": p["dept"]} for p in work.people()],
            "depts": [{"code": d["code"], "name": d["name"]} for d in work.depts()],
            "metrics": {k: {"name": v[0], "unit": v[1]} for k, v in METRICS.items()},
            "levels": LEVELS, "kinds": KINDS, "status": STATUS, "vis": VIS, "kr_kinds": KR_KINDS, "health": S.HEALTH,
            "support": _support_list(user, c) if c else []}


def _support_list(user, c):
    return db.rows("""SELECT s.*, k.title kr_title, o.id obj_id FROM okr_support s JOIN okr_krs k ON k.id=s.kr_id JOIN okr_objectives o ON o.id=k.obj_id
                      WHERE o.cycle_id=? AND s.status='open' AND (s.to_user=? OR s.from_user=?) ORDER BY s.id DESC""",
                   (c["id"], user["username"], user["username"]))


def _obj(oid):
    o = db.one("SELECT * FROM okr_objectives WHERE id=?", (oid,))
    if not o:
        raise HTTPException(404, "Không thấy mục tiêu")
    return o


def _see(user, o):
    owners = {r["owner"] for r in db.rows("SELECT owner FROM okr_krs WHERE obj_id=?", (o["id"],))}
    if not can_view(user, o, owners):
        raise HTTPException(404, "Không thấy mục tiêu")          # không phân biệt "không có" với "không được xem"


@router.get("/obj/{oid}")
def detail(oid: int, user=Depends(current_user)):
    o = _obj(oid)
    _see(user, o)
    c = db.one("SELECT * FROM okr_cycles WHERE id=?", (o["cycle_id"],))
    allv = compute(c, user)
    one = next((x for x in allv if x["id"] == oid), None)
    names = {p["username"]: p["name"] for p in work.people()}
    kids = [k["id"] for k in one["krs"]] or [0]
    q = ",".join("?" * len(kids))
    hidden = {k["id"] for k in one["krs"] if k["hidden"]}
    ch = db.rows(f"SELECT * FROM okr_checkins WHERE kr_id IN ({q}) ORDER BY id DESC", tuple(kids))
    for r in ch:
        r["by_name"] = names.get(r["by"], r["by"])
        if r["kr_id"] in hidden:
            r["value"] = r["prev_value"] = None

    def nm(rows, *keys):
        for r in rows:
            for k in keys:
                r[k + "_name"] = names.get(r[k], r[k])
        return rows
    return {"objective": one, "cycle": c, "checkins": ch,
            "approvals": nm(db.rows("SELECT * FROM okr_approvals WHERE obj_id=? ORDER BY id DESC", (oid,)), "by"),
            "revisions": nm(db.rows("SELECT * FROM okr_revisions WHERE obj_id=? ORDER BY id DESC", (oid,)), "by", "decided_by"),
            "comments": nm(db.rows("SELECT * FROM okr_comments WHERE obj_id=? ORDER BY id", (oid,)), "by"),
            "evidence": nm(db.rows(f"SELECT * FROM okr_evidence WHERE kr_id IN ({q}) ORDER BY id DESC", tuple(kids)), "by"),
            "support": nm(db.rows(f"SELECT * FROM okr_support WHERE kr_id IN ({q}) ORDER BY id DESC", tuple(kids)), "from_user", "to_user"),
            "children": [x["id"] for x in allv if x["parent_id"] == oid or oid in x["aligned"]],
            "can_revise": can_approve(user, dict(o, submitted_by=None)) if o["status"] in APPROVED else False,
            "audit": nm(db.rows("SELECT * FROM okr_audit WHERE entity='obj' AND entity_id=? ORDER BY id DESC LIMIT 50", (oid,)), "by")}


# ---------------------------------------------------------------------------
# Chu kỳ
# ---------------------------------------------------------------------------
@router.post("/cycle")
async def cycle_save(request: Request, user=Depends(current_user)):
    if not (boss(user) or hr(user)):
        raise HTTPException(403, "Chỉ Ban giám đốc / HCNS / quản trị tạo và sửa chu kỳ")
    b = await request.json()
    name, s, e = str(b.get("name") or "").strip(), str(b.get("start") or "")[:10], str(b.get("end") or "")[:10]
    if not name or not s or not e or e < s:
        raise HTTPException(400, "Nhập tên chu kỳ, ngày bắt đầu và kết thúc hợp lệ")
    kind = b.get("kind") if b.get("kind") in ("quarter", "year") else "quarter"
    rem = b.get("remind") or {}
    vals = (name, kind, int(b["parent_id"]) if b.get("parent_id") else None, s, e, 1 if rem.get("on", True) else 0,
            int(rem.get("dow", 4)), int(rem.get("hour", 16)), int(rem.get("due_dow", 5)), int(rem.get("due_hour", 10)),
            json.dumps([str(x)[:10] for x in (rem.get("holidays") or [])]))
    with db.cursor() as con:
        if b.get("id"):
            c = con.execute("SELECT * FROM okr_cycles WHERE id=?", (int(b["id"]),)).fetchone()
            if not c:
                raise HTTPException(404, "Không thấy chu kỳ")
            if c["status"] == "locked":
                raise HTTPException(409, "Chu kỳ đã khóa")
            con.execute("""UPDATE okr_cycles SET name=?, kind=?, parent_id=?, start_d=?, end_d=?, remind_on=?, remind_dow=?, remind_hour=?,
                           due_dow=?, due_hour=?, holidays=? WHERE id=?""", vals + (c["id"],))
            cid = c["id"]
        else:
            cid = con.execute("""INSERT INTO okr_cycles(name,kind,parent_id,start_d,end_d,remind_on,remind_dow,remind_hour,due_dow,due_hour,holidays,
                                 status,created,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,'open',?,?)""", vals + (_iso(), user["username"])).lastrowid
        _audit(con, "cycle", cid, "save", user["username"], {"name": name, "start": s, "end": e})
    return {"ok": True, "id": cid}


@router.post("/cycle/{cid}/status")
async def cycle_status(cid: int, request: Request, user=Depends(current_user)):
    """review: mục tiêu đang thực hiện → Chờ tổng kết · lock: khóa + snapshot bất biến · reopen: chỉ quản trị, cần lý do."""
    b = await request.json()
    act, reason = b.get("action"), str(b.get("reason") or "").strip()
    c = db.one("SELECT * FROM okr_cycles WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404, "Không thấy chu kỳ")
    if act == "reopen":
        if not is_admin(user):
            raise HTTPException(403, "Chỉ quản trị mở lại chu kỳ đã khóa")
        if not reason:
            raise HTTPException(400, "Nhập lý do mở lại")
    elif not boss(user):
        raise HTTPException(403, "Chỉ Ban giám đốc / quản trị chuyển trạng thái chu kỳ")
    snap = compute(dict(c)) if act == "lock" else None
    with db.cursor() as con:
        if act == "review":
            con.execute("UPDATE okr_objectives SET status='review' WHERE cycle_id=? AND status='active'", (cid,))
            con.execute("UPDATE okr_cycles SET status='review' WHERE id=?", (cid,))
        elif act == "lock":
            if c["status"] == "locked":
                raise HTTPException(409, "Chu kỳ đã khóa")
            con.execute("INSERT INTO okr_snapshots(cycle_id,data,at,by,reason) VALUES(?,?,?,?,?)",
                        (cid, json.dumps(snap, ensure_ascii=False, default=str), _iso(), user["username"], reason or "Khóa kỳ"))
            con.execute("UPDATE okr_objectives SET status='locked' WHERE cycle_id=? AND status IN ('active','review')", (cid,))
            con.execute("UPDATE okr_cycles SET status='locked' WHERE id=?", (cid,))
        elif act == "reopen":
            con.execute("UPDATE okr_objectives SET status='review' WHERE cycle_id=? AND status='locked'", (cid,))
            con.execute("UPDATE okr_cycles SET status='review' WHERE id=?", (cid,))
        else:
            raise HTTPException(400, "Thao tác không hợp lệ")
        _audit(con, "cycle", cid, act, user["username"], {"reason": reason})
    return {"ok": True}


# ---------------------------------------------------------------------------
# Mục tiêu
# ---------------------------------------------------------------------------
def _cycle_open(con, cid):
    c = con.execute("SELECT * FROM okr_cycles WHERE id=?", (cid,)).fetchone()
    if not c:
        raise HTTPException(400, "Chưa chọn chu kỳ")
    if c["status"] == "locked":
        raise HTTPException(409, "Chu kỳ đã khóa — không sửa được")
    return c


def _check_parent(con, oid, parent_id):
    """Cấm chu trình liên kết cha."""
    seen, p = {oid}, parent_id
    while p:
        if p in seen:
            raise HTTPException(400, "Liên kết tạo vòng lặp — chọn mục tiêu cha khác")
        seen.add(p)
        r = con.execute("SELECT parent_id FROM okr_objectives WHERE id=?", (p,)).fetchone()
        p = r["parent_id"] if r else None


def _kr_owners(con, oid):
    return {r["owner"] for r in con.execute("SELECT owner FROM okr_krs WHERE obj_id=?", (oid,)).fetchall()}


@router.post("/obj")
async def obj_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    me = user["username"]
    with db.cursor() as con:
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (int(b["id"]),)).fetchone() if b.get("id") else None
        if o:
            if not can_view(user, o, _kr_owners(con, o["id"])):
                raise HTTPException(404, "Không thấy mục tiêu")
            if o["status"] == "locked":
                raise HTTPException(409, "Mục tiêu đã khóa")
            if not can_edit(user, o):
                raise HTTPException(403, "Bạn không sửa được mục tiêu này")
            if b.get("delete"):
                if o["status"] != "draft":
                    raise HTTPException(409, "Chỉ xoá được mục tiêu ở trạng thái Nháp")
                for t in ("okr_checkins", "okr_milestones", "okr_evidence", "okr_support"):
                    con.execute(f"DELETE FROM {t} WHERE kr_id IN (SELECT id FROM okr_krs WHERE obj_id=?)", (o["id"],))
                con.execute("DELETE FROM okr_krs WHERE obj_id=?", (o["id"],))
                con.execute("DELETE FROM okr_alignments WHERE obj_id=? OR parent_id=?", (o["id"], o["id"]))
                con.execute("UPDATE okr_objectives SET parent_id=NULL WHERE parent_id=?", (o["id"],))
                con.execute("DELETE FROM okr_objectives WHERE id=?", (o["id"],))
                _audit(con, "obj", o["id"], "delete", me)
                return {"ok": True}
        cid = int(b.get("cycle_id") or (o["cycle_id"] if o else 0))
        _cycle_open(con, cid)
        level = b.get("level") if b.get("level") in LEVELS else (o["level"] if o else "person")
        dept = "" if level == "company" else str(b.get("dept") or (o["dept"] if o else user.get("dept") or "")).strip()
        owner = b.get("owner") or (o["owner"] if o else me)
        title = str(b.get("title") or "").strip()
        if not title:
            raise HTTPException(400, "Nhập nội dung mục tiêu")
        if not o and not can_create(user, level, dept, owner):
            raise HTTPException(403, "Mục tiêu công ty do Ban giám đốc đặt; mục tiêu phòng do trưởng phòng; mục tiêu cá nhân của chính bạn (hoặc quản lý tạo cho nhân viên)")
        if o and (level != o["level"] or dept != (o["dept"] or "")) and not can_create(user, level, dept, owner):
            raise HTTPException(403, "Bạn không chuyển được mục tiêu sang cấp / phòng này")
        parent = int(b["parent_id"]) if b.get("parent_id") and level != "company" else None
        vis = b.get("visibility") if b.get("visibility") in VIS else (o["visibility"] if o else {"company": "company", "dept": "dept"}.get(level, "private"))
        vals = dict(cycle_id=cid, level=level, dept=dept, owner=owner, title=title[:300], note=str(b.get("note") or "")[:2000], parent_id=parent,
                    kind=b.get("kind") if b.get("kind") in KINDS else "aspirational", visibility=vis,
                    weight=float(b["weight"]) if b.get("weight") not in (None, "") else None)
        if o:
            if o["status"] in APPROVED:                 # sau khi duyệt: đổi trọng số / owner → phiên bản đề xuất, giữ bản cũ đến khi duyệt
                key = {k: vals[k] for k in ("owner", "weight") if str(vals[k]) != str(o[k])}
                vals = {k: vals[k] for k in ("title", "note", "visibility", "parent_id")}
                if key:
                    con.execute("INSERT INTO okr_revisions(obj_id,kr_id,changes,status,by,at,note) VALUES(?,NULL,?,'pending',?,?,?)",
                                (o["id"], json.dumps(key, ensure_ascii=False), me, _iso(), str(b.get("reason") or "")[:500]))
            _check_parent(con, o["id"], vals.get("parent_id"))
            _bump(con, "okr_objectives", o, b)
            con.execute(f"UPDATE okr_objectives SET {','.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), o["id"]))
            oid = o["id"]
            _audit(con, "obj", oid, "update", me, vals)
        else:
            oid = con.execute(f"""INSERT INTO okr_objectives({','.join(vals)},status,version,created,created_by,updated)
                                  VALUES({','.join('?' * len(vals))},'draft',1,?,?,?)""", (*vals.values(), _iso(), me, _iso())).lastrowid
            _check_parent(con, oid, parent)
            _audit(con, "obj", oid, "create", me, {"title": title, "level": level})
        if isinstance(b.get("aligned"), list):
            con.execute("DELETE FROM okr_alignments WHERE obj_id=?", (oid,))
            for p in {int(x) for x in b["aligned"] if str(x).isdigit()} - {oid, parent}:
                _check_parent(con, oid, p)
                con.execute("INSERT INTO okr_alignments(obj_id,parent_id) VALUES(?,?)", (oid, p))
    return {"ok": True, "id": oid}


@router.post("/obj/{oid}/action")
async def obj_action(oid: int, request: Request, user=Depends(current_user)):
    """submit (gửi duyệt) · approve · return (trả về nháp, cần lý do) · carry (chuyển sang chu kỳ khác thành nháp mới)."""
    b = await request.json()
    act, note, me = b.get("action"), str(b.get("note") or "").strip(), user["username"]
    with db.cursor() as con:
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (oid,)).fetchone()
        if not o or not can_view(user, o, _kr_owners(con, oid)):
            raise HTTPException(404, "Không thấy mục tiêu")
        if act == "carry":
            target = int(b.get("cycle_id") or 0)
            _cycle_open(con, target)
            if not can_create(user, o["level"], o["dept"], o["owner"]):
                raise HTTPException(403, "Bạn không tạo được mục tiêu này ở chu kỳ mới")
            nid = con.execute("""INSERT INTO okr_objectives(cycle_id,level,dept,owner,title,note,parent_id,kind,visibility,weight,status,version,prev_id,created,created_by,updated)
                                 VALUES(?,?,?,?,?,?,NULL,?,?,?,'draft',1,?,?,?,?)""",
                              (target, o["level"], o["dept"], o["owner"], o["title"], o["note"], o["kind"], o["visibility"], o["weight"], oid,
                               _iso(), me, _iso())).lastrowid
            for k in con.execute("SELECT * FROM okr_krs WHERE obj_id=? ORDER BY position, id", (oid,)).fetchall():
                con.execute("""INSERT INTO okr_krs(obj_id,title,owner,unit,kind,start_val,target,current,metric,params,weight,dict,collaborators,version,position,created,updated)
                               VALUES(?,?,?,?,?,?,?,NULL,?,?,?,?,?,1,?,?,?)""",
                            (nid, k["title"], k["owner"], k["unit"], k["kind"], k["start_val"], k["target"], k["metric"], k["params"], k["weight"],
                             k["dict"], k["collaborators"], k["position"], _iso(), _iso()))      # không sao chép số thực hiện
            _audit(con, "obj", nid, "carry_from", me, {"from": oid})
            return {"ok": True, "id": nid}
        _cycle_open(con, o["cycle_id"])
        if act == "submit":
            if o["status"] != "draft":
                raise HTTPException(409, "Mục tiêu đã được gửi duyệt")
            if not can_edit(user, o):
                raise HTTPException(403, "Bạn không gửi duyệt được mục tiêu này")
            krs = con.execute("SELECT * FROM okr_krs WHERE obj_id=?", (oid,)).fetchall()
            if not krs:
                raise HTTPException(400, "Mục tiêu cần ít nhất 1 KR trước khi gửi duyệt")
            ws = [k["weight"] for k in krs]
            total = sum(S.D(w) for w in ws) if all(w is not None for w in ws) else (S.D(100) if all(w is None for w in ws) else S.D(-1))
            if abs(total - 100) >= S.D("0.01"):
                raise HTTPException(400, "Tổng trọng số KR phải đúng 100%" + (f" (hiện {S.fmt(total, 2)}%)" if total >= 0 else " (đặt trọng số cho mọi KR)"))
            for k in krs:
                if (k["kind"] or "number") == "number" and (k["target"] is None or k["target"] == k["start_val"]):
                    raise HTTPException(400, f"KR “{k['title']}”: đích phải khác giá trị đầu kỳ")
            new = "pending"
            con.execute("UPDATE okr_objectives SET status='pending', submitted_by=?, version=COALESCE(version,1)+1 WHERE id=?", (me, oid))
        elif act in ("approve", "return"):
            if o["status"] != "pending":
                raise HTTPException(409, "Mục tiêu không ở trạng thái Chờ duyệt")
            if not can_approve(user, o):
                raise HTTPException(403, "Bạn không có quyền duyệt mục tiêu này (không được tự duyệt)")
            if act == "return" and not note:
                raise HTTPException(400, "Nhập lý do trả về")
            new = "active" if act == "approve" else "draft"
            con.execute("UPDATE okr_objectives SET status=?, approved_by=?, approved_at=?, version=COALESCE(version,1)+1 WHERE id=?",
                        (new, me if act == "approve" else None, _iso() if act == "approve" else None, oid))
        else:
            raise HTTPException(400, "Thao tác không hợp lệ")
        con.execute("INSERT INTO okr_approvals(obj_id,action,by,note,at) VALUES(?,?,?,?,?)", (oid, act, me, note, _iso()))
        _audit(con, "obj", oid, act, me, {"note": note})
    _notify_action(dict(o, submitted_by=me if act == "submit" else o["submitted_by"]), act, me, note)
    return {"ok": True, "status": new}


def _notify_action(o, act, me, note):
    try:
        from . import live
        if act == "submit":
            if o["level"] == "person":
                who = [p["username"] for p in work.people() if p["manager"] and p["dept"] == o["dept"] and p["username"] != me]
            else:
                from .main_auth import resolve
                who = [p["username"] for p in work.people() if p["username"] != me and (lambda r: r and boss(r))(resolve(p["username"]))]
            live.emit("okr", who=me, text=f"Mục tiêu chờ duyệt: {o['title'][:60]}", notify=who)
        elif act in ("approve", "return"):
            live.emit("okr", who=me, text=("Đã duyệt: " if act == "approve" else "Trả về sửa: ") + o["title"][:60] + (f" — {note}" if note else ""),
                      notify=[x for x in {o["owner"], o["submitted_by"]} if x and x != me])
    except Exception:
        pass


@router.post("/obj/{oid}/review")
async def obj_review(oid: int, request: Request, user=Depends(current_user)):
    """Tổng kết cuối quý: kết quả, nguyên nhân, bài học, quyết định chuyển tiếp."""
    b = await request.json()
    with db.cursor() as con:
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (oid,)).fetchone()
        if not o or not can_view(user, o, _kr_owners(con, oid)):
            raise HTTPException(404, "Không thấy mục tiêu")
        if o["status"] not in ("active", "review"):
            raise HTTPException(409, "Chỉ tổng kết mục tiêu đang thực hiện / chờ tổng kết")
        if not can_edit(user, o):
            raise HTTPException(403, "Bạn không tổng kết được mục tiêu này")
        rv = {k: str(b.get(k) or "")[:2000] for k in ("result", "cause", "lesson")}
        rv["decision"] = b.get("decision") if b.get("decision") in ("done", "carry", "drop") else ""
        _bump(con, "okr_objectives", o, b)
        con.execute("UPDATE okr_objectives SET review=? WHERE id=?", (json.dumps(rv, ensure_ascii=False), oid))
        _audit(con, "obj", oid, "review", user["username"], rv)
    return {"ok": True}


# ---------------------------------------------------------------------------
# KR
# ---------------------------------------------------------------------------
def _num(v):
    try:
        return float(str(v).replace(",", ".")) if v not in (None, "") else None
    except ValueError:
        raise HTTPException(400, "Số không hợp lệ")


@router.post("/kr")
async def kr_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    me = user["username"]
    with db.cursor() as con:
        kr = con.execute("SELECT * FROM okr_krs WHERE id=?", (int(b["id"]),)).fetchone() if b.get("id") else None
        oid = kr["obj_id"] if kr else int(b.get("obj_id") or 0)
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (oid,)).fetchone()
        if not o or not can_view(user, o, _kr_owners(con, oid)):
            raise HTTPException(404, "Không thấy mục tiêu")
        if o["status"] == "locked":
            raise HTTPException(409, "Mục tiêu đã khóa")
        if not can_edit(user, o):
            raise HTTPException(403, "Bạn không sửa được KR của mục tiêu này")
        _cycle_open(con, o["cycle_id"])
        if kr and b.get("delete"):
            if o["status"] != "draft":
                raise HTTPException(409, "Chỉ xoá KR khi mục tiêu còn là Nháp")
            for t in ("okr_checkins", "okr_milestones", "okr_evidence", "okr_support"):
                con.execute(f"DELETE FROM {t} WHERE kr_id=?", (kr["id"],))
            con.execute("DELETE FROM okr_krs WHERE id=?", (kr["id"],))
            _audit(con, "obj", oid, "kr_delete", me, {"kr": kr["title"]})
            return {"ok": True}
        title = str(b.get("title") or "").strip()
        kind = b.get("kind") if b.get("kind") in KR_KINDS else "number"
        target, start = _num(b.get("target")), _num(b.get("start")) or 0
        if not title:
            raise HTTPException(400, "Nhập nội dung KR")
        if kind == "number" and (target is None or target == start):
            raise HTTPException(400, "Đích phải khác giá trị đầu kỳ")
        metric = b.get("metric") if b.get("metric") in METRICS else "manual"
        vals = dict(obj_id=oid, title=title[:300], owner=b.get("owner") or o["owner"], unit=str(b.get("unit") or "")[:20], kind=kind,
                    start_val=start if kind == "number" else 0, target=target if kind == "number" else 100,
                    metric=metric if kind == "number" else "manual",
                    params=json.dumps(b.get("params") if isinstance(b.get("params"), dict) else {}, ensure_ascii=False),
                    weight=_num(b.get("weight")), due_d=str(b.get("due") or "")[:10] or None,
                    dict=json.dumps(b.get("dict") if isinstance(b.get("dict"), dict) else {}, ensure_ascii=False),
                    collaborators=json.dumps([str(x) for x in (b.get("collaborators") or [])][:20]))
        if kr:
            if o["status"] in APPROVED:
                key = {k: vals[k] for k in KEY_FIELDS if str(vals[k]) != str(kr[k])}
                if key:                                 # giữ bản cũ đến khi duyệt
                    con.execute("INSERT INTO okr_revisions(obj_id,kr_id,changes,status,by,at,note) VALUES(?,?,?,'pending',?,?,?)",
                                (oid, kr["id"], json.dumps(key, ensure_ascii=False), me, _iso(), str(b.get("reason") or "")[:500]))
                    vals = {k: v for k, v in vals.items() if k not in KEY_FIELDS}
            _bump(con, "okr_krs", kr, b)
            con.execute(f"UPDATE okr_krs SET {','.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), kr["id"]))
            kid = kr["id"]
            _audit(con, "obj", oid, "kr_update", me, {"kr": title})
        else:
            if o["status"] != "draft":
                raise HTTPException(409, "Chỉ thêm KR khi mục tiêu còn là Nháp (trả về nháp để thêm)")
            pos = (con.execute("SELECT COALESCE(MAX(position),0) FROM okr_krs WHERE obj_id=?", (oid,)).fetchone()[0] or 0) + 1
            kid = con.execute(f"""INSERT INTO okr_krs({','.join(vals)},current,version,position,created,updated)
                                  VALUES({','.join('?' * len(vals))},?,1,?,?,?)""",
                              (*vals.values(), start if metric == "manual" and kind == "number" else None, pos, _iso(), _iso())).lastrowid
            _audit(con, "obj", oid, "kr_create", me, {"kr": title})
        if kind == "milestone" and isinstance(b.get("milestones"), list) and o["status"] == "draft":
            con.execute("DELETE FROM okr_milestones WHERE kr_id=?", (kid,))
            for i, m in enumerate(b["milestones"][:20]):
                if str(m.get("title") or "").strip():
                    con.execute("INSERT INTO okr_milestones(kr_id,title,weight,position) VALUES(?,?,?,?)",
                                (kid, str(m["title"])[:200], _num(m.get("weight")) or 0, i))
    return {"ok": True, "id": kid}


@router.post("/revision/{rid}/decide")
async def revision_decide(rid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        r = con.execute("SELECT * FROM okr_revisions WHERE id=?", (rid,)).fetchone()
        if not r or r["status"] != "pending":
            raise HTTPException(409, "Đề xuất không còn chờ duyệt")
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (r["obj_id"],)).fetchone()
        if not can_approve(user, dict(o, submitted_by=r["by"])):
            raise HTTPException(403, "Bạn không duyệt được đề xuất này (không được tự duyệt)")
        _cycle_open(con, o["cycle_id"])
        ok = bool(b.get("approve"))
        if ok:
            ch = json.loads(r["changes"])
            table, eid = ("okr_krs", r["kr_id"]) if r["kr_id"] else ("okr_objectives", r["obj_id"])
            con.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in ch)}, version=COALESCE(version,1)+1 WHERE id=?", (*ch.values(), eid))
        con.execute("UPDATE okr_revisions SET status=?, decided_by=?, decided_at=?, note=COALESCE(note,'') || ? WHERE id=?",
                    ("approved" if ok else "rejected", user["username"], _iso(), (" · " + str(b.get("note"))) if b.get("note") else "", rid))
        _audit(con, "obj", r["obj_id"], "revision_" + ("approve" if ok else "reject"), user["username"], json.loads(r["changes"]))
    return {"ok": True}


@router.post("/kr/{kid}/checkin")
async def checkin(kid: int, request: Request, user=Depends(current_user)):
    """Check-in nối tiếp. Bắt buộc lý do khi số giảm bất lợi hoặc tự tin ≤ 4. Điều chỉnh sai = bản ghi mới có correction_of + lý do."""
    b = await request.json()
    me = user["username"]
    helper = str(b.get("support_user") or "").strip()
    with db.cursor() as con:
        kr = con.execute("SELECT * FROM okr_krs WHERE id=?", (kid,)).fetchone()
        if not kr:
            raise HTTPException(404, "Không thấy KR")
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (kr["obj_id"],)).fetchone()
        if not can_view(user, o, _kr_owners(con, o["id"])):
            raise HTTPException(404, "Không thấy KR")
        if not can_checkin(user, o, kr):
            raise HTTPException(409 if o["status"] != "active" else 403,
                                "Chỉ check-in được mục tiêu đang thực hiện, bởi người phụ trách / phối hợp KR, người phụ trách mục tiêu hoặc trưởng phòng")
        nonce = str(b.get("nonce") or "")[:64] or None
        if nonce and con.execute("SELECT 1 FROM okr_checkins WHERE nonce=?", (nonce,)).fetchone():
            return {"ok": True, "duplicate": True}
        conf = int(b.get("confidence") or 0)
        if not 1 <= conf <= 10:
            raise HTTPException(400, "Chọn mức tự tin từ 1 đến 10")
        c = con.execute("SELECT * FROM okr_cycles WHERE id=?", (o["cycle_id"],)).fetchone()
        prev = kr_value(kr, dict(c))
        kind = kr["kind"] or "number"
        if kind == "number" and (kr["metric"] or "manual") == "manual":
            val = _num(b.get("value"))
            if val is None:
                raise HTTPException(400, "Nhập giá trị mới")
        elif kind == "binary":
            val = 100.0 if b.get("done") else 0.0
        else:
            val = prev                                   # nguồn tự động / mốc: số do hệ thống tính, không nhập tay đè
        reason = str(b.get("reason") or "").strip()
        worse = prev is not None and val is not None and kind == "number" and (
            (kr["target"] >= kr["start_val"] and val < prev) or (kr["target"] < kr["start_val"] and val > prev))
        if (worse or conf <= 4 or b.get("correction_of")) and not reason:
            raise HTTPException(400, "Nhập lý do (số đi xuống, mức tự tin thấp hoặc điều chỉnh số đã nhập)")
        if kind == "number" and (kr["metric"] or "manual") == "manual":
            con.execute("UPDATE okr_krs SET current=?, version=COALESCE(version,1)+1, updated=? WHERE id=?", (val, _iso(), kid))
        if kind == "binary":
            con.execute("UPDATE okr_krs SET binary_done=?, verified_by=? WHERE id=?", (1 if b.get("done") else 0, me if b.get("done") else None, kid))
        cid = con.execute("""INSERT INTO okr_checkins(kr_id,at,by,value,prev_value,confidence,result,obstacle,next_step,reason,link,correction_of,nonce)
                             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (kid, _iso(), me, val, prev, conf, str(b.get("result") or "")[:1000], str(b.get("obstacle") or "")[:1000],
                           str(b.get("next_step") or "")[:1000], reason[:1000], str(b.get("link") or "")[:500],
                           int(b["correction_of"]) if b.get("correction_of") else None, nonce)).lastrowid
        if b.get("link"):
            con.execute("INSERT INTO okr_evidence(kr_id,checkin_id,url,name,by,at) VALUES(?,?,?,?,?,?)",
                        (kid, cid, str(b["link"])[:500], str(b.get("link_name") or "")[:200], me, _iso()))
        if helper:
            con.execute("INSERT INTO okr_support(kr_id,checkin_id,from_user,to_user,text,due_d,status,at) VALUES(?,?,?,?,?,?,'open',?)",
                        (kid, cid, me, helper, str(b.get("support_text") or b.get("obstacle") or "")[:1000],
                         str(b.get("support_due") or "")[:10] or None, _iso()))
        _audit(con, "obj", o["id"], "checkin", me, {"kr": kr["title"], "value": val, "confidence": conf})
    if helper:
        try:
            from . import live
            live.emit("okr", who=me, text=f"Cần bạn hỗ trợ KR: {kr['title'][:60]}", notify=[helper])
        except Exception:
            pass
    return {"ok": True, "id": cid}


@router.post("/kr/{kid}/milestone/{mid}")
async def milestone_verify(kid: int, mid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        kr = con.execute("SELECT * FROM okr_krs WHERE id=?", (kid,)).fetchone()
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (kr["obj_id"],)).fetchone() if kr else None
        if not o or not can_checkin(user, o, kr):
            raise HTTPException(403, "Bạn không xác minh được mốc của KR này")
        m = con.execute("SELECT * FROM okr_milestones WHERE id=? AND kr_id=?", (mid, kid)).fetchone()
        if not m:
            raise HTTPException(404, "Không thấy mốc")
        done = bool(b.get("done"))
        con.execute("UPDATE okr_milestones SET verified_by=?, verified_at=? WHERE id=?", (user["username"] if done else None, _iso() if done else None, mid))
        _audit(con, "obj", o["id"], "milestone", user["username"], {"milestone": m["title"], "done": done})
    return {"ok": True}


# ---------------------------------------------------------------------------
# Bình luận, hỗ trợ, ủy quyền
# ---------------------------------------------------------------------------
@router.post("/comment")
async def comment(request: Request, user=Depends(current_user)):
    b = await request.json()
    o = _obj(int(b.get("obj_id") or 0))
    _see(user, o)
    text = str(b.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Nhập nội dung bình luận")
    with db.cursor() as con:
        con.execute("INSERT INTO okr_comments(obj_id,kr_id,by,text,at) VALUES(?,?,?,?,?)",
                    (o["id"], int(b["kr_id"]) if b.get("kr_id") else None, user["username"], text[:2000], _iso()))
    return {"ok": True}


@router.post("/support/{sid}")
async def support_answer(sid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        s = con.execute("SELECT * FROM okr_support WHERE id=?", (sid,)).fetchone()
        if not s:
            raise HTTPException(404, "Không thấy yêu cầu")
        kr = con.execute("SELECT * FROM okr_krs WHERE id=?", (s["kr_id"],)).fetchone()
        o = con.execute("SELECT * FROM okr_objectives WHERE id=?", (kr["obj_id"],)).fetchone()
        if user["username"] not in (s["to_user"], s["from_user"]) and not mgr_of(user, o["dept"]):
            raise HTTPException(403, "Bạn không xử lý được yêu cầu này")
        resolve = bool(b.get("resolve"))
        con.execute("UPDATE okr_support SET response=?, status=?, resolved_by=?, resolved_at=? WHERE id=?",
                    (str(b.get("response") or s["response"] or "")[:1000], "resolved" if resolve else "open",
                     user["username"] if resolve else None, _iso() if resolve else None, sid))
        _audit(con, "obj", o["id"], "support_" + ("resolve" if resolve else "reply"), user["username"], {"response": b.get("response")})
    try:
        from . import live
        live.emit("okr", who=user["username"], text=f"Phản hồi yêu cầu hỗ trợ: {kr['title'][:60]}", notify=[x for x in (s["from_user"],) if x != user["username"]])
    except Exception:
        pass
    return {"ok": True}


@router.post("/delegate")
async def delegate(request: Request, user=Depends(current_user)):
    """Ủy quyền duyệt OKR có thời hạn (vd khi đi công tác)."""
    b = await request.json()
    to, until = str(b.get("to") or "").strip(), str(b.get("until") or "")[:10]
    if not (boss(user) or can(user, "work_manage")):
        raise HTTPException(403, "Chỉ người có quyền duyệt mới ủy quyền được")
    if not to or not until or to == user["username"]:
        raise HTTPException(400, "Chọn người nhận ủy quyền và ngày hết hạn")
    with db.cursor() as con:
        con.execute("INSERT INTO okr_delegations(from_user,to_user,until_d,at,by) VALUES(?,?,?,?,?)",
                    (user["username"], to, until, _iso(), user["username"]))
        _audit(con, "user", 0, "delegate", user["username"], {"to": to, "until": until})
    return {"ok": True}


# ---------------------------------------------------------------------------
# Thư viện mẫu Q1/2027 (đề xuất — cần người có thẩm quyền duyệt trước khi áp dụng)
# ---------------------------------------------------------------------------
TEMPLATES = [
    ("C1", "company", "", "Tăng trưởng bền vững từ đại lý", [
        ("Doanh thu thuần B2B", 0, 30_000_000_000, "đ", "revenue", 40), ("Tỷ lệ đại lý mua lại", 50, 70, "%", "repurchase", 30),
        ("Tỷ lệ dư nợ quá hạn", 12, 6, "%", "manual", 30)]),
    ("C2", "company", "", "Giao hàng đáng tin cậy", [("Đơn giao đủ, đúng hẹn", 88, 98, "%", "manual", 60), ("Đơn bị khiếu nại", 4, 1, "%", "manual", 40)]),
    ("C3", "company", "", "Giúp nhân sự mới sớm làm chủ vị trí", [("Trung vị ngày đạt chuẩn", 45, 30, "ngày", "manual", 50),
                                                                   ("Tỷ lệ đạt thử việc", 80, 95, "%", "manual", 50)]),
    ("KD", "dept", "SALE", "Khôi phục đại lý ngừng nhập", [("Đại lý quay lại sau 90 ngày", 0, 60, "đại lý", "reactivated", 50),
                                                            ("Doanh thu nhóm đại lý quay lại", 0, 3_000_000_000, "đ", "reactivated_revenue", 50)]),
    ("MKT", "dept", "MKT", "Giúp đại lý có đơn sau chiến dịch", [("Đại lý phát sinh đơn trong 30 ngày sau chiến dịch", 0, 80, "đại lý", "manual", 50),
                                                                  ("Đại lý sử dụng bộ nội dung", 30, 80, "%", "manual", 50)]),
    ("KT", "dept", "KT", "Thu hồi nợ nhanh hơn", [("Nợ quá hạn trên 30 ngày", 5_000_000_000, 2_000_000_000, "đ", "manual", 50),
                                                  ("Thời gian thu tiền bình quân", 45, 30, "ngày", "manual", 50)]),
    ("KHO", "dept", "KHO", "Giảm lỗi xuất hàng", [("Đơn soạn sai SKU", 2, 0.5, "%", "manual", 50), ("Đơn bàn giao đúng giờ", 90, 98, "%", "manual", 50)]),
    ("TM", "dept", "TM", "Đảm bảo nguồn hàng chủ lực", [("Ngày thiếu hàng nhóm A", 15, 3, "ngày", "manual", 50), ("Lô về đúng hẹn", 75, 95, "%", "manual", 50)]),
    ("NS", "dept", "HCNS", "Chuẩn hóa hướng dẫn thử việc", [("Nhân viên mới đạt chuẩn ngày 30", 60, 85, "%", "manual", 50),
                                                             ("Thời gian chờ cấp đủ công cụ", 3, 1, "ngày", "manual", 50)]),
    ("CN-KD", "person", "SALE", "Tái kích hoạt đại lý được giao", [("Đại lý quay lại", 0, 15, "đại lý", "reactivated", 50),
                                                                    ("Doanh thu nhóm tái kích hoạt", 0, 650_000_000, "đ", "reactivated_revenue", 50)]),
    ("CN-MKT", "person", "MKT", "Tăng mức sử dụng tài liệu bán hàng", [("Đại lý dùng nội dung được giao", 0, 35, "đại lý", "manual", 50),
                                                                        ("Tỷ lệ dùng lại trong 30 ngày", 20, 45, "%", "manual", 50)]),
]


@router.get("/templates")
def templates(user=Depends(current_user)):
    return [{"code": c, "level": lv, "dept": d, "title": t,
             "krs": [{"title": k[0], "start": k[1], "target": k[2], "unit": k[3], "metric": k[4], "weight": k[5],
                      "source": METRICS[k[4]][0] if k[4] != "manual" else "Chưa kết nối — nhập tay kèm minh chứng"} for k in krs]}
            for c, lv, d, t, krs in TEMPLATES]


@router.post("/templates/clone")
async def template_clone(request: Request, user=Depends(current_user)):
    """Nhân bản mẫu thành nháp (chọn người phụ trách, phòng, mục tiêu cha; sửa tiếp sau khi tạo)."""
    b = await request.json()
    t = next((x for x in TEMPLATES if x[0] == b.get("code")), None)
    if not t:
        raise HTTPException(404, "Không thấy mẫu")
    code, level, dept, title, krs = t
    dept = "" if level == "company" else (b.get("dept") or dept)
    owner = b.get("owner") or user["username"]
    with db.cursor() as con:
        _cycle_open(con, int(b.get("cycle_id") or 0))
    if not can_create(user, level, dept, owner):
        raise HTTPException(403, "Bạn không tạo được mục tiêu ở cấp / phòng này")
    with db.cursor() as con:
        oid = con.execute("""INSERT INTO okr_objectives(cycle_id,level,dept,owner,title,note,parent_id,kind,visibility,status,version,created,created_by,updated)
                             VALUES(?,?,?,?,?,?,?,?,?,'draft',1,?,?,?)""",
                          (int(b["cycle_id"]), level, dept, owner, b.get("title") or title, f"Tạo từ mẫu {code}",
                           int(b["parent_id"]) if b.get("parent_id") and level != "company" else None, "aspirational",
                           {"company": "company", "dept": "dept"}.get(level, "private"), _iso(), user["username"], _iso())).lastrowid
        for i, (kt, ks, ktg, ku, km, kw) in enumerate(krs):
            con.execute("""INSERT INTO okr_krs(obj_id,title,owner,unit,kind,start_val,target,current,metric,params,weight,dict,collaborators,version,position,created,updated)
                           VALUES(?,?,?,?,'number',?,?,?,?,'{}',?,?,'[]',1,?,?,?)""",
                        (oid, kt, owner, ku, ks, ktg, ks if km == "manual" else None, km, kw,
                         json.dumps({"source": METRICS[km][0] if km != "manual" else "Chưa kết nối",
                                     "period": "Lũy kế quý" if ks == 0 else "So với kỳ trước tương đương"}, ensure_ascii=False),
                         i, _iso(), _iso()))
        _audit(con, "obj", oid, "create_from_template", user["username"], {"code": code})
    return {"ok": True, "id": oid}


# ---------------------------------------------------------------------------
# Báo cáo & xuất CSV
# ---------------------------------------------------------------------------
@router.get("/report/weekly")
def report_weekly(cycle: int = None, user=Depends(current_user)):
    c = _cycle(cycle)
    if not c:
        return {"rows": [], "late": [], "stale": [], "support": []}
    now = compute(c, user)
    ago = {o["id"]: o for o in compute(c, user, as_of=_now().date() - timedelta(days=7))}
    rows = [{"id": o["id"], "title": o["title"], "level": o["level"], "dept": o["dept"], "owner_name": o["owner_name"], "score": o["score"],
             "score_7d": ago.get(o["id"], {}).get("score"), "health": o["health"]} for o in now if o["status"] in APPROVED]
    late = [dict(k, obj=o["title"], obj_id=o["id"]) for o in now for k in o["krs"] if k["health"] == "risk"]
    stale = [dict(k, obj=o["title"], obj_id=o["id"]) for o in now for k in o["krs"] if k["stale"]]
    vis = {k["id"] for o in now for k in o["krs"]}
    sup = [s for s in db.rows("""SELECT s.*, k.title kr_title FROM okr_support s JOIN okr_krs k ON k.id=s.kr_id JOIN okr_objectives o ON o.id=k.obj_id
                                 WHERE o.cycle_id=? AND s.status='open' ORDER BY s.id""", (c["id"],)) if s["kr_id"] in vis]
    names = {p["username"]: p["name"] for p in work.people()}
    for s in sup:
        s["from_name"], s["to_name"] = names.get(s["from_user"], s["from_user"]), names.get(s["to_user"], s["to_user"])
    return {"cycle": c, "rows": rows, "late": late, "stale": stale, "support": sup}


@router.get("/history")
def history(cycle: int = None, user=Depends(current_user)):
    """Dòng thời gian: check-in, duyệt / trả về, đề xuất thay đổi của các mục tiêu người hỏi xem được (mới nhất trước)."""
    c = _cycle(cycle)
    if not c:
        return {"rows": []}
    objs = {o["id"]: o for o in compute(c, user)}
    if not objs:
        return {"rows": []}
    hidden = {k["id"] for o in objs.values() for k in o["krs"] if k["hidden"]}
    krt = {k["id"]: (k["title"], o["id"]) for o in objs.values() for k in o["krs"]}
    names = {p["username"]: p["name"] for p in work.people()}
    q = ",".join("?" * len(objs))
    rows = []
    kq = ",".join("?" * len(krt)) if krt else "0"
    for r in db.rows(f"SELECT * FROM okr_checkins WHERE kr_id IN ({kq}) ORDER BY id DESC LIMIT 150", tuple(krt)):
        t, oid = krt[r["kr_id"]]
        rows.append({"at": r["at"], "kind": "checkin", "obj_id": oid, "obj": objs[oid]["title"], "kr": t, "by": names.get(r["by"], r["by"]),
                     "value": None if r["kr_id"] in hidden else r["value"], "prev": None if r["kr_id"] in hidden else r["prev_value"],
                     "confidence": r["confidence"], "text": r["result"] or r["reason"] or ""})
    for r in db.rows(f"SELECT * FROM okr_approvals WHERE obj_id IN ({q}) ORDER BY id DESC LIMIT 100", tuple(objs)):
        rows.append({"at": r["at"], "kind": r["action"], "obj_id": r["obj_id"], "obj": objs[r["obj_id"]]["title"], "by": names.get(r["by"], r["by"]),
                     "text": r["note"] or ""})
    rows.sort(key=lambda x: x["at"] or "", reverse=True)
    return {"cycle": c, "rows": rows[:200]}


@router.get("/report/quarter")
def report_quarter(cycle: int = None, user=Depends(current_user)):
    c = _cycle(cycle)
    objs = compute(c, user) if c else []
    return {"cycle": c, "summary": summary(objs),
            "rows": [{"id": o["id"], "title": o["title"], "level": o["level"], "dept": o["dept"], "owner_name": o["owner_name"], "score": o["score"],
                      "coverage": o["coverage"], "health": o["health"], "status": o["status"], "review": o["review"]} for o in objs]}


@router.get("/participation")
def participation(cycle: int = None, user=Depends(current_user)):
    """HCNS / BGĐ / trưởng phòng: tỷ lệ cập nhật tuần theo người (chỉ số đếm, không lộ số liệu KR)."""
    if not (boss(user) or hr(user) or can(user, "work_manage")):
        raise HTTPException(403, "Chỉ HCNS / quản lý xem mức độ tham gia")
    c = _cycle(cycle)
    if not c:
        return {"rows": []}
    today = _now().date()
    week0 = (today - timedelta(days=today.weekday())).isoformat()
    rows = db.rows("""SELECT k.owner, o.dept, COUNT(*) n,
                        SUM(CASE WHEN (SELECT MAX(at) FROM okr_checkins ci WHERE ci.kr_id=k.id) >= ? THEN 1 ELSE 0 END) upd
                      FROM okr_krs k JOIN okr_objectives o ON o.id=k.obj_id WHERE o.cycle_id=? AND o.status='active' GROUP BY 1, 2""", (week0, c["id"]))
    if not (boss(user) or hr(user)):
        rows = [r for r in rows if r["dept"] == user.get("dept")]
    names = {p["username"]: p["name"] for p in work.people()}
    for r in rows:
        r["name"] = names.get(r["owner"], r["owner"])
    return {"cycle": c, "week0": week0, "rows": rows}


def _safe(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s        # chống chèn công thức khi mở bằng Excel


@router.get("/export.csv")
def export_csv(cycle: int = None, ids: str = "", user=Depends(current_user)):
    c = _cycle(cycle)
    objs = compute(c, user) if c else []
    if ids:
        keep = {int(x) for x in ids.split(",") if x.isdigit()}
        objs = [o for o in objs if o["id"] in keep]
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf)
    w.writerow(["Chu kỳ", "Cấp", "Phòng", "Mục tiêu", "Trạng thái", "Người phụ trách", "Điểm mục tiêu", "Độ phủ (%)", "Sức khỏe",
                "KR", "Người phụ trách KR", "Đơn vị", "Đầu kỳ", "Hiện tại", "Đích", "Trọng số", "Điểm KR", "Kế hoạch (%)", "Sức khỏe KR",
                "Tự tin", "Cập nhật gần nhất", "Nguồn"])
    for o in objs:
        for k in o["krs"] or [None]:
            krc = ([k["title"], k["owner_name"], k["unit"], k["start"], k["current"], k["target"], k["weight"], k["score"], k["plan"],
                    S.HEALTH.get(k["health"]), k["confidence"], k["last_at"], METRICS.get(k["metric"], ("",))[0]] if k else [""] * 13)
            w.writerow([_safe(x) for x in [c["name"], LEVELS[o["level"]], o["dept"], o["title"], STATUS[o["status"]], o["owner_name"], o["score"],
                                            o["coverage"], S.HEALTH.get(o["health"]), *krc]])
    from urllib.parse import quote
    fn = f"OKR-{(c or {}).get('name', '')}.csv".replace("/", "-")
    return StreamingResponse(iter([buf.getvalue().encode("utf-8")]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}"})


# ---------------------------------------------------------------------------
# Nhắc check-in (trong app). Gọi từ vòng nền sync.start_scheduler mỗi ≤ 10 phút.
# ---------------------------------------------------------------------------
def remind(now=None):
    now = now or _now()
    today = now.date().isoformat()
    sent = 0
    for c in db.rows("SELECT * FROM okr_cycles WHERE status='open' AND remind_on=1 AND start_d<=? AND end_d>=?", (today, today)):
        if today in json.loads(c["holidays"] or "[]"):
            continue
        slots = []
        if now.weekday() == (c["remind_dow"] if c["remind_dow"] is not None else 4) and now.hour >= (c["remind_hour"] if c["remind_hour"] is not None else 16):
            slots.append(("remind", "Nhắc check-in OKR tuần này"))
        if now.weekday() == (c["due_dow"] if c["due_dow"] is not None else 5) and now.hour >= (c["due_hour"] if c["due_hour"] is not None else 10):
            slots.append(("due", "Đến hạn check-in OKR"))
        if not slots:
            continue
        week = "%d-W%02d" % now.isocalendar()[:2]
        week0 = (now.date() - timedelta(days=now.weekday())).isoformat()
        krs = db.rows("""SELECT k.id, k.owner, k.title FROM okr_krs k JOIN okr_objectives o ON o.id=k.obj_id
                         WHERE o.cycle_id=? AND o.status='active'
                           AND NOT EXISTS (SELECT 1 FROM okr_checkins ci WHERE ci.kr_id=k.id AND ci.at >= ?)""", (c["id"], week0))
        for key, text in slots:
            who = {}
            with db.cursor() as con:
                for k in krs:
                    slot = f"{key}:{week}"
                    if con.execute("SELECT 1 FROM okr_reminders WHERE kr_id=? AND slot=?", (k["id"], slot)).fetchone():
                        continue
                    con.execute("INSERT INTO okr_reminders(kr_id,slot,at) VALUES(?,?,?)", (k["id"], slot, work._iso(now)))
                    who.setdefault(k["owner"], []).append(k["title"])
            for u, titles in who.items():
                sent += 1
                try:
                    from . import live
                    live.emit("okr", text=f"{text}: {len(titles)} KR chưa cập nhật ({titles[0][:40]}…)", notify=[u])
                except Exception:
                    pass
    return sent
