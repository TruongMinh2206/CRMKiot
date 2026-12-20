"""Check-in tuần và buổi review 1-1 của OKR.

Nhịp: chiều thứ Sáu mỗi người hoàn thiện một bản check-in nháp của tuần (việc đã làm, khó khăn, tiến độ và % tự tin
từng KR) rồi gửi trưởng phòng. Buổi 1-1 trưởng phòng mở chính bản đó, hai bên trao đổi, chỉnh số nếu cần, trưởng phòng
ghi nhận xét / mức tự tin của mình / việc cần làm rồi bấm Chốt → số trở thành check-in chính thức của KR.
Nhân viên xem lại và xác nhận. Người duyệt: trưởng phòng / leader cùng phòng; trưởng phòng do Ban giám đốc review.
"""
import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, okr, work
from .main_auth import can, current_user

router = APIRouter(prefix="/api/okr/weekly", dependencies=[Depends(okr.gate)])
STATUS = {"none": "Chưa làm", "draft": "Nháp", "submitted": "Đã gửi — chờ 1-1", "reviewed": "Đã review 1-1", "confirmed": "Đã xác nhận"}
REVIEW_DOW, REVIEW_HOUR = 0, 9          # nhắc trưởng phòng review: thứ Hai 9h


def monday(d):
    return d - timedelta(days=d.weekday())


def default_week(today=None):
    """Tuần đang cần làm / review: từ thứ Sáu tính tuần này; thứ Hai – thứ Năm là tuần trước (buổi 1-1 đầu tuần)."""
    today = today or okr._now().date()
    return monday(today) if today.weekday() >= 4 else monday(today) - timedelta(days=7)


def _week(s):
    try:
        return monday(date.fromisoformat(str(s)[:10])) if s else default_week()
    except ValueError:
        raise HTTPException(400, "Ngày không hợp lệ")


def _conf10(pct):
    """% tự tin (0–100) → thang 1–10 lưu ở check-in KR."""
    return max(1, min(10, round((pct or 0) / 10)))


def is_lead(u):
    return can(u, "work_manage")


def can_review(u, owner_user, dept):
    """Trưởng phòng / leader cùng phòng review nhân viên; trưởng phòng (hoặc người không có cấp trên trong phòng) do BGĐ review."""
    if not owner_user or u["username"] == owner_user["username"]:
        return False
    if okr.boss(u):
        return True
    return is_lead(u) and (u.get("dept") or "") == (dept or "") and not is_lead(owner_user)


def _user(username):
    from .main_auth import resolve
    return resolve(username)


def my_krs(cycle, viewer, username):
    """KR đang thực hiện mà username phụ trách / phối hợp / là chủ mục tiêu cá nhân — theo quyền xem của viewer."""
    out = []
    for o in okr.compute(cycle, viewer):
        if o["status"] != "active":
            continue
        for k in o["krs"]:
            if k["owner"] == username or username in (k["collaborators"] or []) or (o["owner"] == username and o["level"] == "person"):
                out.append(dict(k, obj_id=o["id"], obj=o["title"], obj_level=o["level"]))
    return out


def _load(cid, username, week):
    return db.one("SELECT * FROM okr_weekly WHERE cycle_id=? AND username=? AND week_d=?", (cid, username, week.isoformat()))


def _out(r):
    if not r:
        return None
    r = dict(r)
    for k in ("items", "mgr_items"):
        r[k] = json.loads(r[k] or "[]")
    r["status_name"] = STATUS.get(r["status"], r["status"])
    return r


def _blank(krs):
    return {"id": None, "status": "none", "status_name": STATUS["none"], "done_text": "", "obstacle": "", "support": "", "next_plan": "",
            "confidence": None, "version": 0, "mgr_items": [], "mgr_note": "", "actions": "", "reviewer": None, "staff_reply": "",
            "items": [{"kr_id": k["id"], "value": k["current"], "done": k["binary_done"],
                       "confidence": k["confidence"] * 10 if k["confidence"] else None, "note": ""} for k in krs]}


def _merge(rec, krs):
    """Bản đã lưu + KR mới thêm sau khi lưu (KR bị bỏ khỏi chu kỳ thì không hiện)."""
    have = {i["kr_id"]: i for i in rec["items"]}
    rec["items"] = [have.get(k["id"]) or {"kr_id": k["id"], "value": k["current"], "done": k["binary_done"],
                                          "confidence": k["confidence"] * 10 if k["confidence"] else None, "note": ""} for k in krs]
    return rec


def _items(body_items, krs):
    ids = {k["id"]: k for k in krs}
    out = []
    for i in body_items or []:
        try:
            kid = int(i.get("kr_id"))
        except (TypeError, ValueError):
            continue
        if kid not in ids:
            continue
        conf = i.get("confidence")
        conf = None if conf in (None, "") else max(0, min(100, int(float(conf))))
        val = i.get("value")
        out.append({"kr_id": kid, "value": okr._num(val) if val not in (None, "") else None, "done": bool(i.get("done")),
                    "confidence": conf, "note": str(i.get("note") or "")[:1000]})
    return out


def _worse(k, v):
    if v is None or k["current"] is None or k["kind"] != "number" or k["start"] is None or k["target"] is None:
        return False
    return v < k["current"] if k["target"] >= k["start"] else v > k["current"]


def _cyc(cycle):
    c = okr._cycle(cycle)
    if not c:
        raise HTTPException(404, "Chưa có chu kỳ OKR")
    return c


# ---------------------------------------------------------------------------
# Nhân viên: bản check-in của mình
# ---------------------------------------------------------------------------
@router.get("/me")
def me(week: str = None, cycle: int = None, user=Depends(current_user)):
    c = _cyc(cycle)
    w = _week(week)
    krs = my_krs(c, user, user["username"])
    rec = _out(_load(c["id"], user["username"], w))
    rec = _merge(rec, krs) if rec else _blank(krs)
    if rec.get("reviewer"):
        rec["reviewer_name"] = {p["username"]: p["name"] for p in work.people()}.get(rec["reviewer"], rec["reviewer"])
    return {"cycle": c, "week": w.isoformat(), "week_end": (w + timedelta(days=6)).isoformat(), "default_week": default_week().isoformat(),
            "rec": rec, "krs": krs, "editable": rec["status"] in ("none", "draft", "submitted") and c["status"] != "locked"}


@router.post("/save")
async def save(request: Request, user=Depends(current_user)):
    b = await request.json()
    c = _cyc(b.get("cycle_id"))
    if c["status"] == "locked":
        raise HTTPException(409, "Chu kỳ đã khóa")
    w = _week(b.get("week"))
    krs = my_krs(c, user, user["username"])
    if not krs:
        raise HTTPException(400, "Bạn chưa phụ trách KR nào đang thực hiện trong chu kỳ này")
    items = _items(b.get("items"), krs)
    f = {k: str(b.get(k) or "")[:3000] for k in ("done_text", "obstacle", "support", "next_plan")}
    conf = b.get("confidence")
    conf = None if conf in (None, "") else max(0, min(100, int(float(conf))))
    submit = bool(b.get("submit"))
    if submit:
        if not f["done_text"].strip():
            raise HTTPException(400, "Ghi những công việc đã làm trong tuần trước khi gửi")
        kmap = {k["id"]: k for k in krs}
        if any(i["confidence"] is None for i in items):
            raise HTTPException(400, "Kéo % tự tin cho mọi KR trước khi gửi")
        need = [kmap[i["kr_id"]]["title"] for i in items if (i["confidence"] <= 40 or _worse(kmap[i["kr_id"]], i["value"]))
                and not (i["note"].strip() or f["obstacle"].strip())]
        if need:
            raise HTTPException(400, f"Ghi khó khăn / lý do cho KR tự tin ≤ 40% hoặc số đi xuống: {need[0]}")
    now = okr._iso()
    with db.cursor() as con:
        r = con.execute("SELECT * FROM okr_weekly WHERE cycle_id=? AND username=? AND week_d=?", (c["id"], user["username"], w.isoformat())).fetchone()
        if r and r["status"] in ("reviewed", "confirmed"):
            raise HTTPException(409, "Bản check-in tuần này đã được chốt sau 1-1 — không sửa được")
        if r and b.get("version") not in (None, "") and int(b["version"]) != (r["version"] or 1):
            raise HTTPException(409, "Bản này vừa được sửa ở nơi khác — tải lại trang")
        status = "submitted" if submit else (r["status"] if r else "draft")
        vals = dict(f, confidence=conf, items=json.dumps(items, ensure_ascii=False), status=status, updated=now)
        if submit:
            vals["submitted_at"] = now
        if r:
            con.execute(f"UPDATE okr_weekly SET {','.join(k + '=?' for k in vals)}, version=COALESCE(version,1)+1 WHERE id=?", (*vals.values(), r["id"]))
            rid = r["id"]
        else:
            rid = con.execute(f"""INSERT INTO okr_weekly(cycle_id,username,dept,week_d,created,version,{','.join(vals)})
                                  VALUES(?,?,?,?,?,1,{','.join('?' * len(vals))})""",
                              (c["id"], user["username"], user.get("dept") or "", w.isoformat(), now, *vals.values())).lastrowid
        okr._audit(con, "weekly", rid, "submit" if submit else "save", user["username"])
    if submit:
        _notify(reviewers(user), f"{user.get('display_name') or user['username']} đã gửi check-in tuần — sẵn sàng review 1-1", user["username"])
    v = db.one("SELECT version FROM okr_weekly WHERE id=?", (rid,))["version"]
    return {"ok": True, "id": rid, "status": status, "version": v}


def reviewers(owner_user):
    out = []
    for p in work.people():
        u = _user(p["username"])
        if u and can_review(u, owner_user, owner_user.get("dept")) and (not okr.boss(u) or is_lead(owner_user) or not _has_lead(owner_user)):
            out.append(p["username"])
    return out


def _has_lead(owner_user):
    return any(p["username"] != owner_user["username"] and p["dept"] == owner_user.get("dept") and p.get("manager") for p in work.people())


def _notify(who, text, by):
    try:
        from . import live
        if who:
            live.emit("okr", who=by, text=text, notify=[x for x in who if x != by])
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Trưởng phòng: danh sách review 1-1 và màn hình 1-1
# ---------------------------------------------------------------------------
@router.get("/team")
def team(week: str = None, cycle: int = None, user=Depends(current_user)):
    if not (okr.boss(user) or is_lead(user)):
        raise HTTPException(403, "Chỉ trưởng phòng / leader / Ban giám đốc review 1-1")
    c = _cyc(cycle)
    w = _week(week)
    owners = {}
    for o in okr.compute(c, user):
        if o["status"] != "active":
            continue
        for k in o["krs"]:
            for u in {k["owner"], *(k["collaborators"] or []), *([o["owner"]] if o["level"] == "person" else [])}:
                if u:
                    owners.setdefault(u, 0)
                    owners[u] += 1
    recs = {r["username"]: r for r in db.rows("SELECT * FROM okr_weekly WHERE cycle_id=? AND week_d=?", (c["id"], w.isoformat()))}
    rows = []
    for p in work.people():
        if p["username"] not in owners and p["username"] not in recs:
            continue
        pu = _user(p["username"])
        if not pu or not can_review(user, pu, p["dept"]):
            continue
        r = recs.get(p["username"])
        items = json.loads(r["items"] or "[]") if r else []
        confs = [i["confidence"] for i in items if i.get("confidence") is not None]
        rows.append({"username": p["username"], "name": p["name"], "dept": p["dept"], "krs": owners.get(p["username"], 0),
                     "id": r["id"] if r else None, "status": r["status"] if r else "none",
                     "status_name": STATUS[r["status"] if r else "none"], "submitted_at": r["submitted_at"] if r else None,
                     "reviewed_at": r["reviewed_at"] if r else None, "low_conf": any(x <= 40 for x in confs),
                     "confidence": round(sum(confs) / len(confs)) if confs else None})
    order = {"submitted": 0, "draft": 1, "none": 2, "reviewed": 3, "confirmed": 4}
    rows.sort(key=lambda x: (order[x["status"]], x["dept"] or "", x["name"]))
    cnt = {k: sum(1 for x in rows if x["status"] == k) for k in STATUS}
    return {"cycle": c, "week": w.isoformat(), "week_end": (w + timedelta(days=6)).isoformat(), "rows": rows, "counts": cnt, "status": STATUS}


@router.get("/person")
def person(username: str, week: str = None, cycle: int = None, user=Depends(current_user)):
    """Màn hình 1-1: bản check-in của một người (tạo khung trống nếu người đó chưa làm — vẫn ngồi 1-1 được)."""
    c = _cyc(cycle)
    w = _week(week)
    pu = _user(username)
    if not pu or not (username == user["username"] or can_review(user, pu, pu.get("dept"))):
        raise HTTPException(404, "Không thấy")
    krs = my_krs(c, user, username)
    rec = _out(_load(c["id"], username, w))
    rec = _merge(rec, krs) if rec else _blank(krs)
    names = {p["username"]: p["name"] for p in work.people()}
    prev = _out(_load(c["id"], username, w - timedelta(days=7)))
    return {"cycle": c, "week": w.isoformat(), "week_end": (w + timedelta(days=6)).isoformat(), "username": username,
            "name": names.get(username, username), "dept": pu.get("dept") or "", "rec": rec, "krs": krs,
            "reviewer_name": names.get(rec.get("reviewer")) if rec.get("reviewer") else None,
            "prev_actions": prev["actions"] if prev else "", "can_review": can_review(user, pu, pu.get("dept")) and c["status"] != "locked"}


@router.post("/review")
async def review(request: Request, user=Depends(current_user)):
    b = await request.json()
    c = _cyc(b.get("cycle_id"))
    if c["status"] == "locked":
        raise HTTPException(409, "Chu kỳ đã khóa")
    w = _week(b.get("week"))
    username = str(b.get("username") or "")
    pu = _user(username)
    if not pu or not can_review(user, pu, pu.get("dept")):
        raise HTTPException(403, "Bạn không review được người này")
    krs = my_krs(c, user, username)
    kmap = {k["id"]: k for k in krs}
    items = _items(b.get("items"), krs)
    mgr_items = [{"kr_id": i["kr_id"], "confidence": i["confidence"], "note": i["note"]} for i in _items(b.get("mgr_items"), krs)]
    finalize = bool(b.get("finalize"))
    now = okr._iso()
    with db.cursor() as con:
        r = con.execute("SELECT * FROM okr_weekly WHERE cycle_id=? AND username=? AND week_d=?", (c["id"], username, w.isoformat())).fetchone()
        if r and r["status"] in ("reviewed", "confirmed"):
            raise HTTPException(409, "Buổi 1-1 tuần này đã chốt")
        if r and b.get("version") not in (None, "") and int(b["version"]) != (r["version"] or 1):
            raise HTTPException(409, "Bản này vừa được sửa ở nơi khác — tải lại")
        if finalize:
            have = {i["kr_id"]: i for i in items}
            if any(have.get(k["id"], {}).get("confidence") is None for k in krs):
                raise HTTPException(400, "Mỗi KR cần % tự tin trước khi chốt")
        vals = {"items": json.dumps(items, ensure_ascii=False), "mgr_items": json.dumps(mgr_items, ensure_ascii=False),
                "mgr_note": str(b.get("mgr_note") or "")[:3000], "actions": str(b.get("actions") or "")[:3000], "updated": now}
        for k in ("done_text", "obstacle", "support", "next_plan"):
            if k in b:
                vals[k] = str(b.get(k) or "")[:3000]
        if finalize:
            vals.update(status="reviewed", reviewer=user["username"], reviewed_at=now)
        if r:
            con.execute(f"UPDATE okr_weekly SET {','.join(k + '=?' for k in vals)}, version=COALESCE(version,1)+1 WHERE id=?", (*vals.values(), r["id"]))
            rid = r["id"]
        else:
            vals.setdefault("status", "draft")
            rid = con.execute(f"""INSERT INTO okr_weekly(cycle_id,username,dept,week_d,created,version,{','.join(vals)})
                                  VALUES(?,?,?,?,?,1,{','.join('?' * len(vals))})""",
                              (c["id"], username, pu.get("dept") or "", w.isoformat(), now, *vals.values())).lastrowid
        if finalize:
            rr = con.execute("SELECT * FROM okr_weekly WHERE id=?", (rid,)).fetchone()
            _post_checkins(con, c, rr, items, kmap, user)
        okr._audit(con, "weekly", rid, "review_final" if finalize else "review_save", user["username"])
    if finalize:
        _notify([username], f"Trưởng phòng đã chốt buổi 1-1 tuần {w.strftime('%d/%m')} — xem nhận xét và xác nhận", user["username"])
    return {"ok": True, "id": rid}


def _post_checkins(con, c, rec, items, kmap, by):
    """Chốt 1-1 → mỗi KR một check-in chính thức (chống ghi trùng bằng nonce)."""
    reason = f"Chốt sau 1-1 tuần {rec['week_d']}"
    for i in items:
        k = kmap.get(i["kr_id"])
        if not k:
            continue
        nonce = f"wk{rec['id']}-{k['id']}"
        if con.execute("SELECT 1 FROM okr_checkins WHERE nonce=?", (nonce,)).fetchone():
            continue
        kr = con.execute("SELECT * FROM okr_krs WHERE id=?", (k["id"],)).fetchone()
        prev = okr.kr_value(kr, dict(c))
        kind, manual = kr["kind"] or "number", (kr["metric"] or "manual") == "manual"
        val = prev
        if kind == "number" and manual and i["value"] is not None:
            val = i["value"]
            con.execute("UPDATE okr_krs SET current=?, version=COALESCE(version,1)+1, updated=? WHERE id=?", (val, okr._iso(), kr["id"]))
        elif kind == "binary":
            val = 100.0 if i["done"] else 0.0
            con.execute("UPDATE okr_krs SET binary_done=?, verified_by=? WHERE id=?", (1 if i["done"] else 0, by["username"] if i["done"] else None, kr["id"]))
        con.execute("""INSERT INTO okr_checkins(kr_id,at,by,value,prev_value,confidence,result,obstacle,next_step,reason,link,correction_of,nonce)
                       VALUES(?,?,?,?,?,?,?,?,?,?,'',NULL,?)""",
                    (kr["id"], okr._iso(), rec["username"], val, prev, _conf10(i["confidence"]), (i["note"] or rec["done_text"] or "")[:1000],
                     (rec["obstacle"] or "")[:1000], (rec["actions"] or rec["next_plan"] or "")[:1000], reason, nonce))


@router.post("/confirm")
async def confirm(request: Request, user=Depends(current_user)):
    b = await request.json()
    r = db.one("SELECT * FROM okr_weekly WHERE id=?", (int(b.get("id") or 0),))
    if not r or r["username"] != user["username"]:
        raise HTTPException(404, "Không thấy")
    if r["status"] != "reviewed":
        raise HTTPException(409, "Chỉ xác nhận sau khi trưởng phòng chốt 1-1")
    with db.cursor() as con:
        con.execute("UPDATE okr_weekly SET status='confirmed', confirmed_at=?, staff_reply=?, version=COALESCE(version,1)+1 WHERE id=?",
                    (okr._iso(), str(b.get("reply") or "")[:2000], r["id"]))
        okr._audit(con, "weekly", r["id"], "confirm", user["username"])
    if b.get("reply"):
        _notify([r["reviewer"]], f"{user.get('display_name') or user['username']} đã xác nhận buổi 1-1 và có ý kiến", user["username"])
    return {"ok": True}


# ---------------------------------------------------------------------------
# Nhắc lịch (gọi từ okr.remind trong vòng nền ≤ 10 phút; mỗi người một lần mỗi mốc)
# ---------------------------------------------------------------------------
def _once(con, slot, now):
    if con.execute("SELECT 1 FROM okr_reminders WHERE kr_id=0 AND slot=?", (slot,)).fetchone():
        return False
    con.execute("INSERT INTO okr_reminders(kr_id,slot,at) VALUES(0,?,?)", (slot, work._iso(now)))
    return True


def remind(now=None):
    now = now or okr._now()
    today = now.date()
    sent = 0
    for c in db.rows("SELECT * FROM okr_cycles WHERE status='open' AND remind_on=1 AND start_d<=? AND end_d>=?", (today.isoformat(), today.isoformat())):
        if today.isoformat() in json.loads(c["holidays"] or "[]"):
            continue
        owners = {r["u"] for r in db.rows("""SELECT k.owner u FROM okr_krs k JOIN okr_objectives o ON o.id=k.obj_id
                                             WHERE o.cycle_id=? AND o.status='active' AND k.owner IS NOT NULL
                                             UNION SELECT o.owner FROM okr_objectives o WHERE o.cycle_id=? AND o.status='active' AND o.level='person'""",
                                          (c["id"], c["id"]))}
        w = monday(today)
        slots = []
        if now.weekday() == (c["remind_dow"] if c["remind_dow"] is not None else 4) and now.hour >= (c["remind_hour"] if c["remind_hour"] is not None else 14):
            slots.append(("wk-draft", "Chiều nay hoàn thiện bản check-in OKR tuần (việc đã làm, khó khăn, tiến độ, % tự tin) và gửi trưởng phòng"))
        if now.weekday() == (c["due_dow"] if c["due_dow"] is not None else 4) and now.hour >= (c["due_hour"] if c["due_hour"] is not None else 18):
            slots.append(("wk-late", "Đến hạn gửi check-in OKR tuần — bạn chưa gửi"))
        if slots:
            done = {r["username"] for r in db.rows("SELECT username FROM okr_weekly WHERE cycle_id=? AND week_d=? AND status!='draft'",
                                                   (c["id"], w.isoformat()))}
            for key, text in slots:
                for u in sorted(owners - done):
                    with db.cursor() as con:
                        ok = _once(con, f"{key}:{w}:{u}", now)
                    if ok:
                        sent += 1
                        _notify([u], text, None)
        if now.weekday() == REVIEW_DOW and now.hour >= REVIEW_HOUR:
            pw = (w - timedelta(days=7)).isoformat()
            waiting = {}
            for r in db.rows("SELECT username FROM okr_weekly WHERE cycle_id=? AND week_d=? AND status='submitted'", (c["id"], pw)):
                ou = _user(r["username"])
                if ou:
                    for m in reviewers(ou):
                        waiting.setdefault(m, []).append(r["username"])
            for m, L in waiting.items():
                with db.cursor() as con:
                    ok = _once(con, f"wk-review:{pw}:{m}", now)
                if ok:
                    sent += 1
                    _notify([m], f"Hôm nay review 1-1 OKR: {len(L)} người đã gửi check-in tuần trước", None)
    return sent
