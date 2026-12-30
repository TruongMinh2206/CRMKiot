"""KPI chỉ tiêu theo tuần (mỗi người một bộ chỉ tiêu mỗi tháng, tự điền kết quả từng tuần) và bảng Phân công mảng việc của phòng.
Làm theo các tab "KPI mm.yyyy" và "PHÂN CÔNG" trong file Google Sheet của phòng HCNS."""
import json
from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from . import db, work
from .main_auth import current_user

router = APIRouter(prefix="/api/wkgoal")
BONUS = 10                                  # điểm cộng vào KPI tháng cho người có tổng CV cao nhất phòng
MODES = ("manual", "count", "minus")        # gõ tay / tự cộng từ minh chứng / mục tiêu trừ điểm lỗi
CAP = 1.3                                   # % hoàn thành tối đa của một chỉ tiêu (130%)
RANKS = [(85, "Đạt"), (70, "Cần cải thiện"), (0, "Không đạt")]
MGR_DEFAULT = [{"name": "Kết quả KPI bình quân nhân viên", "weight": 100, "auto": "avg"}]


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


def _dept(user, dept, kpi=False):
    """Phòng được xem; kpi=True (KPI chỉ tiêu, nhật ký, điểm danh đăng bài): người có quyền xem KPI mọi phòng hoặc đặt chỉ tiêu KPI
    mọi phòng cũng xem được (sửa kết quả / nhật ký / khoá tháng vẫn theo work._mgr_of, đặt chỉ tiêu theo _goal_editor)."""
    dept = dept or user.get("dept") or ""
    if not (((work.kpi_all(user) or work.kpi_goal_all(user)) if kpi else work._see_all(user)) or user.get("dept") == dept):
        raise HTTPException(403, "Bạn chỉ xem được phòng của mình")
    return dept


def _goal_editor(user, dept):
    """Ai đặt được chỉ tiêu của phòng (định nghĩa chỉ tiêu: thêm / sửa / xoá / chép, KPI trưởng phòng — không phải kết quả):
    "mgr" = quản lý phòng (work._mgr_of, gồm cả BGĐ / quản trị); "all" = người có quyền đặt chỉ tiêu KPI mọi phòng ban (kpi_goal_all,
    mặc định Trưởng phòng HCNS) với phòng đang bật Giao việc; None = không được. Kết quả tuần, ghi chú, minh chứng / lỗi trừ điểm,
    khoá tháng, nạp cả tháng (/import) vẫn chỉ quản lý phòng."""
    if work._mgr_of(user, dept):
        return "mgr"
    if dept and work.kpi_goal_all(user) and any(d["code"] == dept for d in work.depts()):
        return "all"
    return None


def _need_goal(user, dept, ym):
    """Kiểm quyền đặt chỉ tiêu của phòng trong tháng ym (trả "mgr" / "all"). Tháng đã khoá: chỉ quản lý phòng sửa được —
    người đặt chỉ tiêu mọi phòng nhờ trưởng phòng mở khoá."""
    who = _goal_editor(user, dept)
    if not who:
        raise HTTPException(403, "Chỉ quản lý phòng mới sửa được phần này")
    _ym(ym)
    if who == "all" and (_doc(dept, "kpi:" + ym, {}) or {}).get("locked"):
        raise HTTPException(409, f"Tháng {ym[5:7]}/{ym[:4]} của phòng này đã khoá — nhờ trưởng phòng mở khoá rồi mới sửa chỉ tiêu")
    return who


def _in_dept(username, dept):
    """Tài khoản đang mở thuộc phòng này (người đặt chỉ tiêu mọi phòng chỉ đặt cho nhân sự của chính phòng đó)."""
    return any(p["username"] == username and p["dept"] == dept for p in work.people())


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
    dept = _dept(user, dept, kpi=True)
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
    weeks = weeks_of(ym)
    today = t.date().isoformat()
    logs = {}
    if goals:
        for l in db.rows(f"SELECT goal_id, week, kind, amount, void FROM kpi_logs WHERE goal_id IN ({q})", [g["id"] for g in goals]):
            logs.setdefault(l["goal_id"], []).append(l)
    for g in goals:
        g["vals"] = vals.get(g["id"], {})
        _auto(g, weeks, logs.get(g["id"], []), today)
    cfg = _doc(dept, "kpi:" + ym, {}) or {}
    ged = _goal_editor(user, dept)
    goal_ok = ged == "mgr" or (ged == "all" and not cfg.get("locked"))      # được đặt chỉ tiêu tháng này (tháng đã khoá: chỉ quản lý phòng)
    # KPI năng suất (giờ đã duyệt / giờ khoán) của cùng tháng, lấy từ Giao việc
    prod = {}
    try:
        if first <= t.date():
            prod = {r["username"]: r["kpi_pct"] for r in work.kpi_rows(dept, first, min(last, t.date()), t)}
    except Exception:
        prod = {}
    by = {}
    for g in goals:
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
                       "prod": pr, "base": round(total * 0.5 + pr * 0.5, 1) if total is not None and pr is not None else None,
                       "can_edit": mgr or (u == me and not cfg.get("locked"))})
    top = max((p["info_total"] or 0 for p in people), default=0)
    for p in people:
        # Thưởng: người có tổng CV cao nhất phòng được cộng BONUS điểm vào KPI tháng (đồng hạng thì cùng được)
        p["top"] = bool(top) and p["info_total"] == top
        p["bonus"] = BONUS if p["top"] else 0
        p["month"] = None if p["base"] is None else round(p["base"] + p["bonus"], 1)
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
    return {"dept": dept, "ym": ym, "weeks": weeks, "bonus": BONUS, "today": today, "people": people, "locked": bool(cfg.get("locked")), "months": months,
            "mgr": {"items": items, "total": round(tot, 1) if ok and items else None, "rank": rank_of(tot) if ok and items else None,
                    "avg_users": avg_users, "show": bool(cfg.get("mgr")) or mgr or goal_ok},
            # manage: quản lý phòng (điền kết quả, nhật ký, khoá tháng); goal: thêm / sửa / xoá / chép chỉ tiêu, sửa KPI trưởng phòng;
            # goal_locked: người đặt chỉ tiêu mọi phòng gặp tháng đã khoá (nhờ trưởng phòng mở khoá)
            "can": {"manage": mgr, "goal": goal_ok, "goal_locked": ged == "all" and bool(cfg.get("locked"))},
            "me": me, "cap": int(CAP * 100), "ranks": RANKS,
            "staff": [{"username": p["username"], "name": p["name"], "manager": p["manager"]} for p in P.values() if p["dept"] == dept]}


def _is_auto(g, w):
    """Tuần này của chỉ tiêu có tự tính từ nhật ký không (thay vì gõ tay)."""
    return (g.get("mode") or "manual") != "manual" and (not g.get("auto_from") or w["to"] >= g["auto_from"])


def _auto(g, weeks, logs, today):
    """Đếm nhật ký theo tuần và tính số cho các tuần tự tính:
    - count: số tuần = tổng số lượng của các dòng minh chứng (không tính dòng quản lý đã gạch)
    - minus: số tuần = mục tiêu − tổng điểm lỗi quản lý ghi (không âm)
    Tuần đã qua mà không có dòng nào: count = 0, minus = đủ mục tiêu. Tuần chưa hết và chưa có dòng nào thì để trống."""
    g["mode"] = g.get("mode") or "manual"
    cnt, proof, minus = {}, {}, {}
    for l in logs:
        c = cnt.setdefault(l["week"], {"proof": 0, "minus": 0})
        if l["kind"] == "minus":
            c["minus"] += 1
            minus[l["week"]] = minus.get(l["week"], 0) + (l["amount"] or 0)
        else:
            c["proof"] += 1
            if not l["void"]:
                proof[l["week"]] = proof.get(l["week"], 0) + (l["amount"] or 0)
    g["logs"] = cnt
    g["minus"] = minus
    g["auto"] = [w["n"] for w in weeks if _is_auto(g, w)]
    for w in weeks:
        n = w["n"]
        if n not in g["auto"]:
            continue
        ended = w["to"] < today
        if g["mode"] == "count":
            v = proof.get(n, 0) if (n in cnt and cnt[n]["proof"]) or ended else None
        else:
            v = max((g["target"] or 0) - minus.get(n, 0), 0) if n in minus or ended else None
        if v is None:
            g["vals"].pop(n, None)
        else:
            g["vals"][n] = round(v, 4)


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
        if _is_auto(g, weeks_of(g["ym"])[week - 1]):
            raise HTTPException(400, "Ô này tự tính từ nhật ký minh chứng / lỗi, không gõ tay được")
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
    """Thêm / sửa / xoá một chỉ tiêu: quản lý phòng, hoặc người đặt chỉ tiêu KPI mọi phòng ban (tháng chưa khoá, chỉ cho nhân sự
    đang ở phòng đó)."""
    b = await request.json()
    with db.cursor() as con:
        if b.get("id"):
            g = _goal(con, b["id"])
            who = _need_goal(user, g["dept"], g["ym"])
            if b.get("delete"):
                con.execute("DELETE FROM kpi_vals WHERE goal_id=?", (g["id"],))
                con.execute("DELETE FROM kpi_logs WHERE goal_id=?", (g["id"],))
                con.execute("DELETE FROM kpi_goals WHERE id=?", (g["id"],))
                return {"ok": True}
            nu = b.get("username")
            if who == "all" and nu and nu != g["username"] and not _in_dept(nu, g["dept"]):
                raise HTTPException(400, "Chọn nhân sự đang ở phòng này")
        else:
            g = {"dept": b.get("dept"), "ym": str(b.get("ym") or "")[:7], "username": b.get("username")}
            who = _need_goal(user, g["dept"], g["ym"])
            if not g["username"]:
                raise HTTPException(400, "Chọn nhân sự")
            if who == "all" and not _in_dept(g["username"], g["dept"]):
                raise HTTPException(400, "Chọn nhân sự đang ở phòng này")
        name = (b.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "Nhập tên chỉ tiêu")
        kind = "info" if b.get("kind") == "info" else "kpi"
        target, weight = _num(b.get("target")), _num(b.get("weight"))
        if kind == "kpi" and (not target or target <= 0):
            raise HTTPException(400, "Mục tiêu mỗi tuần phải lớn hơn 0")
        if kind == "kpi" and (weight is None or weight < 0):
            raise HTTPException(400, "Nhập trọng số")
        mode = b.get("mode") if b.get("mode") in MODES else (g.get("mode") or "manual")
        if mode == "minus" and kind != "kpi":
            raise HTTPException(400, "Kiểu trừ điểm lỗi chỉ dùng cho chỉ tiêu tính điểm")
        step = _num(b.get("step")) if "step" in b else g.get("step")
        auto_from = g.get("auto_from")
        if mode != "manual" and "auto_week" in b:                      # tự tính từ tuần thứ mấy của tháng
            ws = weeks_of(g["ym"])
            k = min(max(int(b.get("auto_week") or 1), 1), len(ws))
            auto_from = None if k == 1 else ws[k - 1]["from"]
        extra = (mode, step or 0, auto_from if mode != "manual" else None)
        row = (name, target, (b.get("unit") or "").strip(), 1 if b.get("is_pct") else 0, weight or 0, kind, int(b.get("pos") or g.get("pos") or 0))   # sửa mà không gửi pos thì giữ thứ tự cũ
        if b.get("id"):
            con.execute("UPDATE kpi_goals SET name=?,target=?,unit=?,is_pct=?,weight=?,kind=?,pos=?,username=?,mode=?,step=?,auto_from=? WHERE id=?",
                        row + (b.get("username") or g["username"],) + extra + (g["id"],))
            return {"ok": True, "id": g["id"]}
        pos = con.execute("SELECT COALESCE(MAX(pos),0)+1 p FROM kpi_goals WHERE dept=? AND ym=? AND username=?",
                          (g["dept"], g["ym"], g["username"])).fetchone()["p"]
        cur = con.execute("INSERT INTO kpi_goals(name,target,unit,is_pct,weight,kind,pos,dept,ym,username,created,created_by,mode,step,auto_from) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          row[:6] + (b.get("pos") or pos, g["dept"], g["ym"], g["username"], _now(), user["username"]) + extra)
        return {"ok": True, "id": cur.lastrowid}


@router.post("/copy")
async def copy(request: Request, user=Depends(current_user)):
    """Chép bộ chỉ tiêu (không chép kết quả) từ một tháng sang tháng khác đang trống: quản lý phòng, hoặc người đặt chỉ tiêu KPI
    mọi phòng ban (tháng đích chưa khoá)."""
    b = await request.json()
    dept, src, dst = b.get("dept"), str(b.get("from_ym") or "")[:7], str(b.get("to_ym") or "")[:7]
    who = _need_goal(user, dept, dst)
    _ym(src)
    with db.cursor() as con:
        if con.execute("SELECT 1 FROM kpi_goals WHERE dept=? AND ym=? LIMIT 1", (dept, dst)).fetchone():
            raise HTTPException(400, "Tháng này đã có chỉ tiêu — sửa trực tiếp hoặc xoá hết rồi mới chép")
        rows = con.execute("SELECT * FROM kpi_goals WHERE dept=? AND ym=? ORDER BY username, pos, id", (dept, src)).fetchall()
        if not rows:
            raise HTTPException(400, "Tháng nguồn chưa có chỉ tiêu nào")
        for g in rows:
            con.execute("INSERT INTO kpi_goals(name,target,unit,is_pct,weight,kind,pos,dept,ym,username,created,created_by,mode,step) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (g["name"], g["target"], g["unit"], g["is_pct"], g["weight"], g["kind"], g["pos"], dept, dst, g["username"], _now(), user["username"],
                         g["mode"] or "manual", g["step"] or 0))
        old = _doc(dept, "kpi:" + src, {}) or {}
        if old.get("mgr") or old.get("avg_users"):
            new = {"mgr": [dict(x, result=None) if not x.get("auto") else x for x in old.get("mgr") or []], "avg_users": old.get("avg_users")}
            if who == "all":            # người đặt chỉ tiêu mọi phòng: không đè KPI trưởng phòng (kết quả đã điền) tháng đích đang có
                new.update(_doc(dept, "kpi:" + dst, {}) or {})
            _put_doc(con, dept, "kpi:" + dst, new, user["username"])
    return {"ok": True, "copied": len(rows)}


def _old_result(items, i):
    """Kết quả đã lưu của tiêu chí KPI trưởng phòng ở dòng thứ i (None: dòng mới, tiêu chí tự tính hoặc chưa điền)."""
    try:
        i = int(i)
    except (TypeError, ValueError):
        return None
    x = items[i] if 0 <= i < len(items) and isinstance(items[i], dict) else {}
    return None if x.get("auto") else x.get("result")


@router.post("/month")
async def month_save(request: Request, user=Depends(current_user)):
    """Khoá / mở tháng: chỉ quản lý phòng. KPI trưởng phòng (tiêu chí, trọng số) và danh sách người tính vào bình quân: quản lý phòng,
    hoặc người đặt chỉ tiêu KPI mọi phòng ban khi tháng chưa khoá — người này không sửa kết quả tiêu chí trưởng phòng đã điền
    (giữ số của đúng dòng cũ theo vị trí i giao diện gửi kèm; dòng mới để trống)."""
    b = await request.json()
    dept, ym = b.get("dept"), str(b.get("ym") or "")[:7]
    if "locked" in b:
        _need_mgr(user, dept)
    who = _need_goal(user, dept, ym)
    cfg = _doc(dept, "kpi:" + ym, {}) or {}
    if "locked" in b:
        cfg["locked"] = bool(b["locked"])
    if "avg_users" in b:
        cfg["avg_users"] = [str(u) for u in (b["avg_users"] or [])]
    if "mgr" in b:
        old = cfg.get("mgr") or MGR_DEFAULT
        items = []
        for x in (b["mgr"] or [])[:12]:
            nm = (x.get("name") or "").strip()
            if nm:
                res = ({"auto": "avg"} if x.get("auto") == "avg" else {"result": _num(x.get("result"))} if who == "mgr"
                       else {"result": _old_result(old, x.get("i"))})
                items.append({"name": nm, "weight": _num(x.get("weight")) or 0, **res})
        cfg["mgr"] = items
    with db.cursor() as con:
        _put_doc(con, dept, "kpi:" + ym, cfg, user["username"])
    return {"ok": True}


@router.post("/import")
async def import_month(request: Request, user=Depends(current_user)):
    """Nạp cả tháng từ bảng tính cũ: thay toàn bộ chỉ tiêu + kết quả của tháng đó. Chỉ quản lý phòng — không mở cho người đặt chỉ tiêu
    mọi phòng (kpi_goal_all) vì thay cả kết quả tuần, nhật ký minh chứng / lỗi, ghi chú và cấu hình tháng (kể cả khoá)."""
    b = await request.json()
    dept, ym = b.get("dept"), str(b.get("ym") or "")[:7]
    _need_mgr(user, dept)
    _ym(ym)
    nw = len(weeks_of(ym))
    n = 0
    with db.cursor() as con:
        con.execute("DELETE FROM kpi_vals WHERE goal_id IN (SELECT id FROM kpi_goals WHERE dept=? AND ym=?)", (dept, ym))
        con.execute("DELETE FROM kpi_logs WHERE goal_id IN (SELECT id FROM kpi_goals WHERE dept=? AND ym=?)", (dept, ym))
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
# Nhật ký của chỉ tiêu: minh chứng (link bài đăng, tin tuyển dụng…) và lỗi bị trừ điểm — thay cho việc báo lên nhóm Zalo
# ---------------------------------------------------------------------------
@router.get("/logs")
def logs(dept: str = None, ym: str = None, goal_id: int = None, user=Depends(current_user)):
    dept = _dept(user, dept, kpi=True)
    ym = (ym or work.now().strftime("%Y-%m"))[:7]
    _ym(ym)
    sql, args = "SELECT l.*, g.name goal, g.username, g.mode, g.kind gkind FROM kpi_logs l JOIN kpi_goals g ON g.id=l.goal_id WHERE g.dept=? AND g.ym=?", [dept, ym]
    if goal_id:
        sql, args = sql + " AND l.goal_id=?", args + [goal_id]
    rows = db.rows(sql + " ORDER BY l.d DESC, l.id DESC", args)
    P = {p["username"]: p["name"] for p in work.people()}
    mgr = bool(work._mgr_of(user, dept))
    locked = bool((_doc(dept, "kpi:" + ym, {}) or {}).get("locked"))
    for r in rows:
        r["name"] = P.get(r["username"], r["username"])
        r["by"] = P.get(r["created_by"], r["created_by"])
        r["can_del"] = mgr or (r["kind"] == "proof" and r["created_by"] == user["username"] and not locked)
    return {"rows": rows, "can": {"manage": mgr}, "me": user["username"], "locked": locked}


@router.post("/log")
async def log_save(request: Request, user=Depends(current_user)):
    """Thêm dòng minh chứng (chủ chỉ tiêu hoặc quản lý) / dòng lỗi trừ điểm (chỉ quản lý); xoá; quản lý gạch một dòng minh chứng không hợp lệ."""
    b = await request.json()
    me = user["username"]
    with db.cursor() as con:
        if b.get("id"):
            l = con.execute("SELECT * FROM kpi_logs WHERE id=?", (b["id"],)).fetchone()
            if not l:
                raise HTTPException(404, "Dòng này đã bị xoá")
            g = _goal(con, l["goal_id"])
            mgr = work._mgr_of(user, g["dept"])
            locked = (_doc(g["dept"], "kpi:" + g["ym"], {}) or {}).get("locked")
            if b.get("delete"):
                if not (mgr or (l["kind"] == "proof" and l["created_by"] == me and not locked)):
                    raise HTTPException(403, "Chỉ người ghi dòng này hoặc quản lý mới xoá được" if l["kind"] == "proof" else "Chỉ quản lý mới xoá được dòng lỗi")
                con.execute("DELETE FROM kpi_logs WHERE id=?", (l["id"],))
            elif "void" in b:
                _need_mgr(user, g["dept"])
                con.execute("UPDATE kpi_logs SET void=? WHERE id=?", (1 if b["void"] else 0, l["id"]))
            return {"ok": True}
        g = _goal(con, b.get("goal_id"))
        mgr = work._mgr_of(user, g["dept"])
        kind = "minus" if b.get("kind") == "minus" else "proof"
        if kind == "minus":
            _need_mgr(user, g["dept"])
        elif not mgr:
            if g["username"] != me:
                raise HTTPException(403, "Đây là chỉ tiêu của người khác")
            if (_doc(g["dept"], "kpi:" + g["ym"], {}) or {}).get("locked"):
                raise HTTPException(403, "Tháng này quản lý đã khoá, không thêm được nữa")
        ws = weeks_of(g["ym"])
        d = str(b.get("d") or work.now().date().isoformat())[:10]
        wk = next((w["n"] for w in ws if w["from"] <= d <= (date.fromisoformat(w["to"]) + timedelta(days=1)).isoformat()), None)   # chủ nhật tính vào tuần vừa qua
        if not wk:
            raise HTTPException(400, f"Ngày {d[8:]}/{d[5:7]} không thuộc tuần nào của tháng {g['ym'][5:]}/{g['ym'][:4]} ({ws[0]['label'].split(' – ')[0]} – {ws[-1]['label'].split(' – ')[1]})")
        text = (b.get("text") or "").strip()[:500]
        links = [x.strip()[:600] for x in str(b.get("link") or "").replace(",", "\n").split() if x.strip()][:30]
        amount = _num(b.get("amount"))
        if kind == "minus":
            if not text:
                raise HTTPException(400, "Ghi rõ lỗi gì")
            amount = amount if amount is not None else (g.get("step") or 0)
            if amount < 0:
                raise HTTPException(400, "Điểm trừ không được âm")
            items = [(" ".join(links), amount)]
        else:
            if not text and not links:
                raise HTTPException(400, "Nhập nội dung hoặc dán link")
            if amount is not None and amount <= 0:
                raise HTTPException(400, "Số lượng phải lớn hơn 0")
            # nhiều link = mỗi link một dòng, mỗi dòng tính 1
            items = [(x, 1) for x in links] if len(links) > 1 else [(links[0] if links else "", amount if amount is not None else 1)]
        for link, am in items:
            con.execute("INSERT INTO kpi_logs(goal_id,week,kind,d,text,link,amount,created,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                        (g["id"], wk, kind, d, text, link, am, _now(), me))
    return {"ok": True, "added": len(items), "week": wk}


# ---------------------------------------------------------------------------
# Bảng điểm danh đăng bài: MỘT bảng chung của phòng, do người tổng hợp (và quản lý) nhập cho mọi người — không tách theo chỉ tiêu
# ---------------------------------------------------------------------------
BOARD_DEFAULT = {"HCNS": {"editors": ["hcns.huyen"],
                          "channels": ["Fanpage Tuyển dụng Global", "TikTok Mầm non LB Global", "TikTok Phát triển cùng LB GLOBAL",
                                       "Instagram/Threads", "Video viral"]}}


def _board_cfg(dept):
    c = _doc(dept, "board", None) or BOARD_DEFAULT.get(dept) or {}
    return {"editors": list(c.get("editors") or []), "channels": list(c.get("channels") or [])}


def _board_can(user, dept, cfg=None):
    return bool(work._mgr_of(user, dept)) or user["username"] in (cfg or _board_cfg(dept))["editors"]


@router.get("/board")
def board(dept: str = None, ym: str = None, user=Depends(current_user)):
    dept = _dept(user, dept, kpi=True)
    ym = (ym or work.now().strftime("%Y-%m"))[:7]
    ws = weeks_of(ym)
    d1, d2 = ws[0]["from"], (date.fromisoformat(ws[-1]["to"]) + timedelta(days=1)).isoformat()
    cfg = _board_cfg(dept)
    P = {p["username"]: p["name"] for p in work.people()}
    rows = db.rows("SELECT * FROM kpi_board WHERE dept=? AND d>=? AND d<=? ORDER BY d DESC, channel, id", (dept, d1, d2))
    order = {c: i for i, c in enumerate(cfg["channels"])}
    summ = {}
    for r in rows:
        r["name"] = P.get(r["username"], r["username"])
        r["by"] = P.get(r["updated_by"] or r["created_by"], r["updated_by"] or r["created_by"])
        r["week"] = next((w["n"] for w in ws if w["from"] <= r["d"] <= (date.fromisoformat(w["to"]) + timedelta(days=1)).isoformat()), None)
        s = summ.setdefault(r["username"], {})
        s[r["week"]] = round(s.get(r["week"], 0) + (r["amount"] or 0), 2)
    rows.sort(key=lambda r: (r["d"], -order.get(r["channel"], 99), -r["id"]), reverse=True)
    return {"dept": dept, "ym": ym, "weeks": ws, "rows": rows, "sum": summ, "channels": cfg["channels"], "editors": cfg["editors"],
            "can": {"edit": _board_can(user, dept, cfg), "manage": bool(work._mgr_of(user, dept))}, "today": work.now().date().isoformat(),
            "staff": [{"username": p["username"], "name": p["name"]} for p in work.people() if p["dept"] == dept]}


@router.post("/board")
async def board_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    me = user["username"]
    with db.cursor() as con:
        old = None
        if b.get("id"):
            old = con.execute("SELECT * FROM kpi_board WHERE id=?", (b["id"],)).fetchone()
            if not old:
                raise HTTPException(404, "Dòng này đã bị xoá")
        dept = old["dept"] if old else b.get("dept")
        if not _board_can(user, dept):
            raise HTTPException(403, "Chỉ người tổng hợp điểm danh và quản lý phòng mới sửa được bảng này")
        if old and b.get("delete"):
            con.execute("DELETE FROM kpi_board WHERE id=?", (old["id"],))
            return {"ok": True}
        try:
            d = date.fromisoformat(str(b.get("d") or "")[:10]).isoformat()
        except ValueError:
            raise HTTPException(400, "Chọn ngày")
        channel = (b.get("channel") or "").strip()[:120]
        who = b.get("username") or ""
        if not channel:
            raise HTTPException(400, "Chọn kênh")
        if who not in {p["username"] for p in work.people() if p["dept"] == dept}:
            raise HTTPException(400, "Chọn người đăng")
        text = (b.get("text") or "").strip()[:500]
        link = "\n".join(x.strip()[:600] for x in str(b.get("link") or "").split() if x.strip())[:6000]
        amount = _num(b.get("amount"))
        if amount is None:
            amount = max(len(link.split()), 1)
        if amount < 0:
            raise HTTPException(400, "Số bài không được âm")
        if old:
            con.execute("UPDATE kpi_board SET d=?,channel=?,username=?,amount=?,text=?,link=?,updated=?,updated_by=? WHERE id=?",
                        (d, channel, who, amount, text, link, _now(), me, old["id"]))
            return {"ok": True, "id": old["id"]}
        cur = con.execute("INSERT INTO kpi_board(dept,d,channel,username,amount,text,link,created,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                          (dept, d, channel, who, amount, text, link, _now(), me))
        return {"ok": True, "id": cur.lastrowid}


@router.get("/board/day")
def board_day(dept: str = None, d: str = None, user=Depends(current_user)):
    """Điểm danh đăng bài của một ngày: một ô chữ tự do do người tổng hợp gõ tay."""
    dept = _dept(user, dept, kpi=True)
    try:
        d = date.fromisoformat(str(d or work.now().date().isoformat())[:10]).isoformat()
    except ValueError:
        raise HTTPException(400, "Ngày không hợp lệ")
    cfg = _board_cfg(dept)
    r = db.one("SELECT data, updated, updated_by FROM dept_docs WHERE dept=? AND key=?", (dept, "board:" + d)) or {}
    P = {p["username"]: p["name"] for p in work.people()}
    return {"dept": dept, "d": d, "text": (json.loads(r["data"]) if r.get("data") else {}).get("text", ""), "updated": r.get("updated"),
            "by": P.get(r.get("updated_by"), r.get("updated_by")), "channels": cfg["channels"], "editors": cfg["editors"],
            "can": {"edit": _board_can(user, dept, cfg), "manage": bool(work._mgr_of(user, dept))}, "today": work.now().date().isoformat(),
            "staff": [{"username": p["username"], "name": p["name"]} for p in work.people() if p["dept"] == dept]}


@router.post("/board/day")
async def board_day_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    dept = b.get("dept")
    if not _board_can(user, dept):
        raise HTTPException(403, "Chỉ người tổng hợp điểm danh và quản lý phòng mới sửa được")
    try:
        d = date.fromisoformat(str(b.get("d") or "")[:10]).isoformat()
    except ValueError:
        raise HTTPException(400, "Ngày không hợp lệ")
    text = str(b.get("text") or "").strip()[:20000]
    with db.cursor() as con:
        if text:
            _put_doc(con, dept, "board:" + d, {"text": text}, user["username"])
        else:
            con.execute("DELETE FROM dept_docs WHERE dept=? AND key=?", (dept, "board:" + d))
    return {"ok": True}


@router.post("/board/cfg")
async def board_cfg(request: Request, user=Depends(current_user)):
    """Danh sách kênh (người tổng hợp hoặc quản lý sửa) và ai là người tổng hợp (chỉ quản lý đặt)."""
    b = await request.json()
    dept = b.get("dept")
    cfg = _board_cfg(dept)
    if not _board_can(user, dept, cfg):
        raise HTTPException(403, "Chỉ người tổng hợp điểm danh và quản lý phòng mới sửa được")
    if "channels" in b:
        seen = []
        for c in b["channels"] or []:
            c = str(c).strip()[:120]
            if c and c not in seen:
                seen.append(c)
        cfg["channels"] = seen[:40]
    if "editors" in b:
        _need_mgr(user, dept)
        ok = {p["username"] for p in work.people() if p["dept"] == dept}
        cfg["editors"] = [u for u in (b["editors"] or []) if u in ok]
    with db.cursor() as con:
        _put_doc(con, dept, "board", cfg, user["username"])
    return {"ok": True, **cfg}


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
