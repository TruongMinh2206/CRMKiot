"""Sự Kiện Lớn: quy trình liên phòng ban (vd RCD) từ lên kế hoạch tới tổng kết, mỗi bước có cách làm, lưu ý và việc
của từng phòng ban; bước, việc và trường thông tin chép từ khung mẫu (event_frames.py) lúc tạo, sau đó sửa riêng được; sau sự kiện mỗi khách là một thẻ đi qua các bước chăm sóc (làm quen, mời đăng bài
kèm hashtag, chốt đơn). Khách được nối với khách KiotViet theo số điện thoại để biết khách cũ/mới và
doanh số mua sau sự kiện.

Các phòng làm việc nối với nhau qua:
  - mục tiêu chung của sự kiện (data mới, khách mua, doanh số, bài hashtag, trần chi phí) — số thực tế tự tính;
  - mỗi việc ghi rõ phục vụ chỉ tiêu nào và phải chờ việc nào (thường của phòng khác) xong trước;
  - việc xong thì ghi "bàn giao" cho các việc vừa hết phải chờ, phòng nhận thấy ngay trên trang;
  - các việc "cổng duyệt" của BGĐ chặn chuyển sang bước sau khi chưa duyệt;
  - ngân sách theo phòng, trao đổi ngay trong từng việc, bài học để nhân bản cho sự kiện sau.
"""
import json
import re
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import backup, db, event_frames as frames, event_people as people, work
from .event_frames import DEPTS, FLOW, GATES, KPI_KEYS
from .event_people import due as _due, same as _same, short as _short
from .main_auth import current_user, is_mgr, is_admin, can, team_names

router = APIRouter(prefix="/api")

STEPS = ["s0", "s1", "s2", "s3", "s4", "s5", "sx"]
STATUS = ["todo", "doing", "done"]
STATUS_VN = {"todo": "Cần làm", "doing": "Đang làm", "done": "Xong"}


def _now():
    return datetime.now(work.VN).replace(tzinfo=None).isoformat(timespec="seconds")


def _who(user):
    return user.get("display_name") or user.get("username") or ""


def _can_edit(user):
    return can(user, "event_edit")


def _json(v, default):
    try:
        return json.loads(v) if v else default
    except (TypeError, ValueError):
        return default


def _num(v):
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def norm_phone(p):
    p = re.sub(r"\D", "", str(p or ""))
    if p.startswith("84") and len(p) >= 11:
        p = "0" + p[2:]
    return p


def _phone_index():
    """SĐT (chuẩn hoá) -> khách KiotViet. Một khách có thể ghi nhiều số, cách nhau bởi dấu phẩy / gạch."""
    idx = {}
    for c in db.rows("SELECT id, code, name, contact_number FROM customers WHERE contact_number IS NOT NULL AND contact_number<>''"):
        for part in re.split(r"[,;/\s-]+(?=\+?\d{8,})", c["contact_number"]):
            n = norm_phone(part)
            if len(n) >= 9:
                idx.setdefault(n, c)
    return idx


def _visible(user, sale):
    names = team_names(user)
    return names is None or not sale or sale in names


def _event(eid):
    e = db.one("SELECT * FROM events WHERE id=?", (eid,))
    if not e:
        raise HTTPException(404, "Không tìm thấy sự kiện")
    return e


def _log(con, eid, kind, content, user, task_id=None):
    """Nhật ký sự kiện: bàn giao, đổi trạng thái, chuyển bước, trao đổi."""
    con.execute("INSERT INTO event_activity(event_id,task_id,kind,author,username,content,created) VALUES(?,?,?,?,?,?,?)",
                (eid, task_id, kind, _who(user), user.get("username") or "", content, _now()))


def _link(con, eid=None):
    """Gắn việc phải chờ / chỉ tiêu / cổng duyệt cho việc mẫu chưa có (sự kiện mới, hoặc tạo trước bản này)."""
    w, p = (" AND event_id=?", (eid,)) if eid else ("", ())
    rows = con.execute("SELECT id, event_id, tid FROM event_tasks WHERE deps IS NULL" + w, p).fetchall()
    if not rows:
        return
    ids = {(r["event_id"], r["tid"]): r["id"] for r in con.execute("SELECT id, event_id, tid FROM event_tasks WHERE tid<>'c'" + w, p)}
    for r in rows:
        deps, kpi = FLOW.get(r["tid"], ("", ""))
        dl = [ids[(r["event_id"], d)] for d in deps.split() if (r["event_id"], d) in ids]
        con.execute("UPDATE event_tasks SET deps=?, kpi=COALESCE(kpi, ?), gate=? WHERE id=?",
                    (json.dumps(dl), kpi, int(r["tid"] in GATES), r["id"]))


def upgrade():
    """Chạy lúc khởi động: nối chuỗi bàn giao cho các sự kiện tạo từ bản cũ; ý đã đưa vào bài học của sự kiện trước khi có event_lessons
    thì thêm thành giải pháp đã chốt (ô bài học cũ giữ nguyên); sự kiện chưa có danh sách bước thì ghi 6 bước có sẵn;
    tên người phụ trách gõ tay khớp đúng một tài khoản thì gắn tài khoản đó."""
    who = {r["owner"]: people.match(r["owner"]) for r in db.rows("SELECT DISTINCT owner FROM event_tasks WHERE owner_user IS NULL AND COALESCE(owner,'')<>''")}
    with db.cursor() as con:
        frames.seed(con)
        con.execute("UPDATE events SET steps=? WHERE steps IS NULL", (json.dumps(frames.default_steps(), ensure_ascii=False),))
        _link(con)
        con.executemany("UPDATE event_tasks SET owner_user=? WHERE owner=? AND owner_user IS NULL", [(u, name) for name, u in who.items() if u])
        con.execute("""INSERT INTO event_lessons(event_id,body,idea_id,at,by) SELECT t.event_id, t.body, t.idea_id, t.at, t.by FROM ls_to_event t
                       WHERE t.event_id IN (SELECT id FROM events) AND NOT EXISTS(SELECT 1 FROM event_lessons e WHERE e.idea_id=t.idea_id)
                       AND NOT EXISTS(SELECT 1 FROM event_ideas x WHERE x.idea_id=t.idea_id)""")      # gộp vào lưu ý khác thì không thành lưu ý riêng


# ---------------------------------------------------------------------------
# Giải pháp đã chốt: gắn vào việc, và mang sang sự kiện tạo sau
# ---------------------------------------------------------------------------
LESSON_LEN = frames.NOTE_LEN


def _task(con, eid, task_id):
    if not task_id:
        return {"id": None, "tid": None, "text": None}
    t = con.execute("SELECT id, tid, text FROM event_tasks WHERE id=? AND event_id=? AND custom>=0", (task_id, eid)).fetchone() if type(task_id) is int else None
    if not t:
        raise HTTPException(400, "Việc này không còn trong sự kiện. Tải lại rồi chọn việc khác")
    return t


def _step(con, eid, sid):
    if sid and sid not in {s["sid"] for s in frames.steps_of(con.execute("SELECT steps FROM events WHERE id=?", (eid,)).fetchone()["steps"])}:
        raise HTTPException(400, "Bước này không còn trong sự kiện. Tải lại rồi chọn bước khác")
    return sid or None


def put_lesson(con, eid, body, who, task_id=None, idea_id=None, step=None, level=0):
    """Lưu ý của một việc (task_id), của cả bước (step) hoặc chung cả sự kiện. level 1 = quan trọng."""
    t = _task(con, eid, task_id)
    return con.execute("INSERT INTO event_lessons(event_id,task_id,tid,task,step,level,body,idea_id,at,by) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (eid, t["id"], t["tid"], t["text"], None if t["id"] else _step(con, eid, step), int(bool(level)), body, idea_id, _now(), who)).lastrowid


def _place(r, steps):
    """Bước của một lưu ý: theo việc nếu việc còn, không thì bước đã ghi; None = chung cả sự kiện."""
    if r["phase"] is not None and r["phase"] < len(steps):
        return steps[r["phase"]]["sid"]
    return r["step"] if any(s["sid"] == r["step"] for s in steps) else None


LESSONS = """SELECT l.*, t.phase, e.name, e.date, e.steps FROM event_lessons l JOIN events e ON e.id=l.event_id
             LEFT JOIN event_tasks t ON t.id=l.task_id AND t.custom>=0"""


def free_ideas(con, note):
    """Trước khi xoá một lưu ý: góp ý gốc quay lại Chờ chốt, ý từ Bài Học đưa lại vào sự kiện được."""
    con.execute("DELETE FROM ls_to_event WHERE idea_id=? OR idea_id IN (SELECT idea_id FROM event_ideas WHERE lesson_id=?)", (note["idea_id"], note["id"]))
    con.execute("DELETE FROM event_ideas WHERE lesson_id=? AND idea_id IS NOT NULL", (note["id"],))
    con.execute("UPDATE event_ideas SET state='open', lesson_id=NULL, done_by=NULL, done_at=NULL WHERE lesson_id=?", (note["id"],))


def _solutions():
    """Giải pháp đã chốt ở mọi sự kiện, sự kiện gần nhất trước; câu giống hệt nhau chỉ lấy một. id = giải pháp gốc.
    Đã lọc ở Tổng kết (keep) thì theo lần lọc của sự kiện gần nhất: thôi mang sang, hoặc mang câu và chỗ đặt như ở sự kiện đó."""
    rows = db.rows(LESSONS + " WHERE COALESCE(l.from_id,1)<>0 ORDER BY COALESCE(NULLIF(e.date,''),'9999') DESC, e.id DESC, l.id")
    last, roots = {}, {r["id"]: r["name"] for r in rows if r["from_id"] is None}
    for r in rows:
        if r["keep"] is not None:
            last.setdefault(r["from_id"] or r["id"], r)
    out, seen = [], set()
    for r in rows:
        root = r["from_id"] or r["id"]
        v = last.get(root)
        if r["from_id"] is not None and (root in roots or r is not v) or v and not v["keep"]:      # sự kiện gốc đã xoá: còn bản đã được giữ
            continue
        r = {**(v or r), "id": root, "name": roots.get(root) or r["src"]}
        if _same(r["body"]) not in seen:
            seen.add(_same(r["body"]))
            out.append(r)
    return out


def _carry(con, eid, ids, rows, who):
    """Chép các giải pháp được chọn sang sự kiện mới, gắn vào đúng việc nếu sự kiện mới có việc đó: theo mã việc mẫu, không thì theo chữ của việc.
    Không có việc đó thì gắn vào bước cùng mã, không thì cùng tên. Câu mà khung mẫu đã có sẵn thì bỏ qua."""
    steps = frames.steps_of(con.execute("SELECT steps FROM events WHERE id=?", (eid,)).fetchone()["steps"])
    names, have = {_same(s["name"]): s["sid"] for s in steps}, {_same(r["body"]) for r in con.execute("SELECT body FROM event_lessons WHERE event_id=?", (eid,))}
    tasks = con.execute("SELECT id, tid, text FROM event_tasks WHERE event_id=? AND custom>=0", (eid,)).fetchall()
    tid, text = {t["tid"]: t for t in tasks if t["tid"] and t["tid"] != "c"}, {_same(t["text"]): t for t in tasks}
    for r in rows:
        if r["id"] in ids and _same(r["body"]) not in have:
            t, old = tid.get(r["tid"]) or (text.get(_same(r["task"])) if r["task"] else None), frames.steps_of(r["steps"])
            sid = _place(r, old)
            if sid and not any(s["sid"] == sid for s in steps):
                sid = names.get(_same(next(s["name"] for s in old if s["sid"] == sid)))
            con.execute("INSERT INTO event_lessons(event_id,task_id,tid,task,step,level,body,from_id,src,at,by) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (eid, t["id"] if t else None, r["tid"], r["task"], sid, r["level"] or 0, r["body"], r["id"], r["name"], _now(), who))


def _apply(con, eid, f, who):
    """Chép khung mẫu vào sự kiện vừa tạo."""
    con.execute("UPDATE events SET steps=?, fields=? WHERE id=?",
                (json.dumps([{k: s[k] for k in ("sid", "name", "when", "desc", "guide")} for s in f["steps"]], ensure_ascii=False), json.dumps(f["fields"], ensure_ascii=False), eid))
    ids = {}
    for p, s in enumerate(f["steps"]):
        for t in s["tasks"]:
            ids[t["tid"]] = con.execute("INSERT INTO event_tasks(event_id,tid,phase,dept,text,start,off,custom,status,kpi,gate) VALUES(?,?,?,?,?,?,?,0,'todo',?,?)",
                                        (eid, t["tid"], p, t["dept"], t["text"], t.get("start"), t["off"], t["kpi"], t["gate"])).lastrowid
    for s in f["steps"]:
        for t in s["tasks"]:
            con.execute("UPDATE event_tasks SET deps=? WHERE id=?", (json.dumps([ids[d] for d in t["deps"] if d in ids]), ids[t["tid"]]))
        for n in s["notes"]:                     # from_id 0 = có sẵn trong khung, không tính là giải pháp chốt ở sự kiện này
            t = next((t for t in s["tasks"] if t["tid"] == n["tid"]), None)
            con.execute("INSERT INTO event_lessons(event_id,task_id,tid,task,step,level,body,from_id,at,by) VALUES(?,?,?,?,?,?,?,0,?,?)",
                        (eid, t and ids[t["tid"]], t and t["tid"], t and t["text"], s["sid"], n["level"], n["body"], _now(), who))


def _deps(con, eid, tid, v):
    """Danh sách việc phải chờ: chỉ nhận việc cùng sự kiện, không tự chờ mình, không tạo vòng lặp."""
    live = {r["id"]: _json(r["deps"], []) for r in con.execute("SELECT id, deps FROM event_tasks WHERE event_id=? AND custom>=0", (eid,))}
    out = []
    for d in v if isinstance(v, list) else []:
        try:
            d = int(d)
        except (TypeError, ValueError):
            continue
        if d in live and d != tid and d not in out:
            out.append(d)
    stack, seen = list(out), set()
    while tid and stack:
        x = stack.pop()
        if x == tid:
            raise HTTPException(400, "Không chọn được: việc kia đang (gián tiếp) chờ chính việc này, sẽ thành vòng lặp")
        if x not in seen:
            seen.add(x)
            stack.extend(live.get(x, []))
    return out


def _handoff(con, eid, tid, user):
    """Việc vừa xong: ghi bàn giao cho các việc đã hết phải chờ (thường là việc của phòng khác)."""
    rows = con.execute("SELECT id, dept, text, deps, status FROM event_tasks WHERE event_id=? AND custom>=0", (eid,)).fetchall()
    st = {r["id"]: r["status"] for r in rows}
    me = next((r for r in rows if r["id"] == tid), None)
    for r in rows if me else ():
        deps = [d for d in _json(r["deps"], []) if d in st]
        if tid in deps and r["status"] != "done" and all(st[d] == "done" for d in deps):
            _log(con, eid, "handoff", f"{DEPTS.get(me['dept'], me['dept'])} xong “{_short(me['text'], 60)}” → "
                                      f"{DEPTS.get(r['dept'], r['dept'])} bắt đầu được “{_short(r['text'], 60)}”", user, r["id"])


def _at(steps, b):
    """Thứ tự bước mà trang gửi lên: theo mã bước (step) nếu có, vì thứ tự có thể vừa bị người khác đổi; trang mở từ bản cũ chỉ gửi phase."""
    if "step" in b:
        i = next((i for i, s in enumerate(steps) if s["sid"] == b["step"]), None)
        if i is None:
            raise HTTPException(409, "Bước này vừa bị xoá khỏi sự kiện. Tải lại rồi chọn bước khác")
        return i
    if not 0 <= int(b.get("phase") or 0) < len(steps):
        raise HTTPException(400, "Bước này không còn trong sự kiện. Tải lại rồi chọn bước khác")
    return int(b.get("phase") or 0)


def _set_phase(con, eid, b, user):
    old = con.execute("SELECT phase, steps FROM events WHERE id=?", (eid,)).fetchone()
    if not old:
        raise HTTPException(404, "Không tìm thấy sự kiện")
    steps = frames.steps_of(old["steps"])
    old, new = old["phase"] or 0, _at(steps, b)
    if new > old:
        gates = con.execute("""SELECT text FROM event_tasks WHERE event_id=? AND gate=1 AND custom>=0 AND status<>'done'
                               AND phase>=? AND phase<? ORDER BY phase, off""", (eid, old, new)).fetchall()
        if gates and not (b.get("force") and is_admin(user)):
            raise HTTPException(400, "Chưa qua cổng duyệt: " + "; ".join(g["text"] for g in gates))
    con.execute("UPDATE events SET phase=? WHERE id=?", (new, eid))
    if new != old:
        _log(con, eid, "phase", f"Chuyển sang bước {new + 1}: {steps[new]['name']}", user)
    return {"ok": True}


def _clone(con, src, eid):
    """Nhân bản quy trình từ sự kiện cũ: giữ việc (cả việc tự thêm), người phụ trách, chuỗi chờ, ngân sách dự kiến."""
    _link(con, src)
    con.execute("UPDATE events SET (steps, fields)=(SELECT steps, fields FROM events WHERE id=?) WHERE id=?", (src, eid))
    old = con.execute("SELECT * FROM event_tasks WHERE event_id=? AND custom>=0 ORDER BY id", (src,)).fetchall()
    ids, on = {}, {u: u if people.can_open(u) else None for u in {t["owner_user"] for t in old}}
    for t in old:
        cur = con.execute("""INSERT INTO event_tasks(event_id,tid,phase,dept,text,start,off,custom,status,owner,owner_user,note,deps,kpi,gate)
                             VALUES(?,?,?,?,?,?,?,?,'todo',?,?,'','[]',?,?)""",
                          (eid, t["tid"], t["phase"], t["dept"], t["text"], t["start"], t["off"], t["custom"], t["owner"] or "", on[t["owner_user"]], t["kpi"] or "", t["gate"] or 0))
        ids[t["id"]] = cur.lastrowid
    for t in old:
        con.execute("UPDATE event_tasks SET deps=? WHERE id=?", (json.dumps([ids[d] for d in _json(t["deps"], []) if d in ids]), ids[t["id"]]))
    for r in con.execute("SELECT * FROM event_lessons WHERE event_id=? AND from_id=0 ORDER BY id", (src,)).fetchall():      # lưu ý có sẵn của khung mẫu
        con.execute("INSERT INTO event_lessons(event_id,task_id,tid,task,step,level,body,from_id,at,by) VALUES(?,?,?,?,?,?,?,0,?,?)",
                    (eid, ids.get(r["task_id"]), r["tid"], r["task"], r["step"], r["level"] or 0, r["body"], _now(), r["by"]))
    for r in con.execute("SELECT dept, item, planned, note FROM event_budget WHERE event_id=? ORDER BY id", (src,)).fetchall():
        con.execute("INSERT INTO event_budget(event_id,dept,item,planned,actual,note,updated) VALUES(?,?,?,?,0,?,?)",
                    (eid, r["dept"], r["item"], r["planned"], r["note"], _now()))


def _targets(v):
    return {k: _num(v[k]) for k in KPI_KEYS if _num(v.get(k))} if isinstance(v, dict) else {}


@router.get("/events")
def events_list(user=Depends(current_user)):
    rows = db.rows("SELECT * FROM events ORDER BY COALESCE(NULLIF(date,''),'9999') DESC, id DESC")
    for e in rows:
        t = db.one("SELECT COUNT(*) n, SUM(status='done') d FROM event_tasks WHERE event_id=? AND custom>=0", (e["id"],))
        e["tasks"], e["done"] = t["n"], t["d"] or 0
        e["customers"] = db.one("SELECT COUNT(*) n FROM event_customers WHERE event_id=?", (e["id"],))["n"]
        e["targets"], e["fields"] = _json(e["targets"], {}), _json(e["fields"], [])
        steps = frames.steps_of(e.pop("steps"))
        e["step"] = steps[min(e["phase"] or 0, len(steps) - 1)]["name"]
    return rows


@router.post("/events")
async def events_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    eid = b.get("id")
    carry = {i for i in b["carry"] if type(i) is int} if not eid and isinstance(b.get("carry"), list) else set()
    sols, src = _solutions() if carry else [], None
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        if eid and b.get("delete"):
            if not is_admin(user):
                raise HTTPException(403, "Chỉ quản trị mới xoá được sự kiện")
            for t in ("event_tasks", "event_customers", "event_budget", "event_activity", "event_lessons", "event_ideas", "event_sugs"):
                con.execute(f"DELETE FROM {t} WHERE event_id=?", (eid,))
            con.execute("DELETE FROM events WHERE id=?", (eid,))
            return {"ok": True}
        if not _can_edit(user):
            raise HTTPException(403, "Chỉ quản lý / trưởng nhóm được tạo, sửa hoặc chuyển bước sự kiện")
        if eid and ("phase" in b or "step" in b) and set(b) <= {"id", "phase", "step", "force"}:
            return _set_phase(con, eid, b, user)
        if eid and "lessons" in b and set(b) <= {"id", "lessons", "was"}:
            # was = chữ lúc mở trang: mục Bài Học có thể vừa thêm ý vào ô này, không để bản cũ ghi đè mất
            cur = con.execute("SELECT lessons FROM events WHERE id=?", (eid,)).fetchone()
            if "was" in b and cur and (cur["lessons"] or "").strip() != (b["was"] or "").strip():
                raise HTTPException(409, "Bài học của sự kiện vừa có người thêm. Chép phần bạn đang viết, mở lại sự kiện rồi lưu")
            con.execute("UPDATE events SET lessons=? WHERE id=?", ((b.get("lessons") or "").strip(), eid))
            return {"ok": True}
        name = (b.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "Nhập tên sự kiện")
        vals = (name, (b.get("date") or "")[:10], (b.get("place") or "").strip(), (b.get("hashtag") or "").strip(),
                (b.get("goal") or "").strip(), json.dumps(_targets(b.get("targets"))))
        if eid:
            if "info" in b:
                cur = con.execute("SELECT fields, rev FROM events WHERE id=?", (eid,)).fetchone()
                if not cur:
                    raise HTTPException(404, "Không tìm thấy sự kiện")
                _same_rev(cur, b)
                con.execute("UPDATE events SET info=?, rev=COALESCE(rev,0)+1 WHERE id=?", (json.dumps(frames.clean_info(_json(cur["fields"], []), b["info"]), ensure_ascii=False), eid))
            con.execute("UPDATE events SET name=?, date=?, place=?, hashtag=?, goal=?, targets=? WHERE id=?", vals + (eid,))
        else:
            src = con.execute("SELECT id, name, fields FROM events WHERE id=?", (b["clone_from"],)).fetchone() if b.get("clone_from") else None
            f = None if src else frames.pick(con, b.get("frame"))
            info = frames.clean_info(_json(src["fields"], []) if src else f["fields"], b.get("info"))
            cur = con.execute("""INSERT INTO events(name,date,place,hashtag,goal,targets,phase,created,created_by,source_id,info)
                                 VALUES(?,?,?,?,?,?,0,?,?,?,?)""", vals + (_now(), _who(user), src["id"] if src else None, json.dumps(info, ensure_ascii=False)))
            eid = cur.lastrowid
            if src:
                _clone(con, src["id"], eid)
            else:
                _apply(con, eid, f, user["username"])
            _carry(con, eid, carry, sols, user["username"])
            _log(con, eid, "phase", "Tạo sự kiện theo " + (f"quy trình của “{src['name']}”" if src else f"khung mẫu “{f['name']}”"), user)
    if src:
        _assigned(eid, [t["id"] for t in db.rows("SELECT id FROM event_tasks WHERE event_id=?", (eid,))], user)
    return {"ok": True, "id": eid}


def _same_rev(e, b):
    """rev = số lần sửa bước, trường và thông tin; khác nghĩa là có người vừa lưu trước."""
    if b.get("rev") != (e["rev"] or 0):
        raise HTTPException(409, "Sự kiện vừa có người khác sửa. Tải lại rồi sửa tiếp")


@router.post("/events/{eid}/setup")
def event_setup(eid: int, body: dict, user=Depends(current_user)):
    """Sửa bước (steps) và trường thông tin (fields) của riêng một sự kiện, kèm rev. Việc và bước đang làm đi theo mã bước."""
    if not _can_edit(user):
        raise HTTPException(403, "Chỉ quản lý / trưởng nhóm được sửa bước của sự kiện")
    steps, fields = (clean(body[k]) if k in body else None for k, clean in (("steps", frames.clean_steps), ("fields", frames.clean_fields)))
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        e = con.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
        if not e:
            raise HTTPException(404, "Không tìm thấy sự kiện")
        _same_rev(e, body)
        if fields is not None:
            con.execute("UPDATE events SET fields=?, info=? WHERE id=?", (json.dumps(fields, ensure_ascii=False),
                        json.dumps(frames.keep_info(fields, _json(e["info"], {})), ensure_ascii=False), eid))
        if steps is not None:
            old, pos = frames.steps_of(e["steps"]), {s["sid"]: i for i, s in enumerate(steps)}
            tasks = con.execute("SELECT id, phase, custom FROM event_tasks WHERE event_id=?", (eid,)).fetchall()
            for i, s in enumerate(old):
                if s["sid"] not in pos and any(t["phase"] == i and t["custom"] >= 0 for t in tasks):
                    raise HTTPException(400, f"Bước “{s['name']}” còn việc. Chuyển hoặc xoá các việc đó trước")
            to = {i: pos.get(s["sid"]) for i, s in enumerate(old)}
            con.executemany("UPDATE event_tasks SET phase=? WHERE id=?", [(to.get(t["phase"]) or 0, t["id"]) for t in tasks])
            cur = to.get(e["phase"] or 0)
            con.execute("UPDATE events SET steps=?, phase=? WHERE id=?",
                        (json.dumps(steps, ensure_ascii=False), min(e["phase"] or 0, len(steps) - 1) if cur is None else cur, eid))
        con.execute("UPDATE events SET rev=COALESCE(rev,0)+1 WHERE id=?", (eid,))
        _log(con, eid, "task", "Sửa các bước của sự kiện" if steps is not None else "Sửa trường thông tin của sự kiện", user)
    return {"ok": True, "rev": body["rev"] + 1}


@router.get("/events/people")
def event_people(user=Depends(current_user)):
    """Tài khoản để chọn người phụ trách (on) và để hiện tên."""
    return people.accounts()


@router.get("/events/carry")
def carry_list(user=Depends(current_user)):
    """Giải pháp đã chốt ở các sự kiện trước, để chọn mang sang sự kiện sắp tạo."""
    if not _can_edit(user):
        raise HTTPException(403, "Chỉ quản lý / trưởng nhóm được tạo sự kiện")
    return [{"id": r["id"], "body": r["body"], "task": r["task"], "event": r["name"]} for r in _solutions()]


@router.post("/events/{eid}/lesson")
def event_lesson(eid: int, body: dict, user=Depends(current_user)):
    """Lưu ý / giải pháp của sự kiện: thêm (text, level, task_id hoặc step), sửa (id kèm phần muốn đổi), bỏ (id, delete)."""
    _event(eid)
    if not _can_edit(user):
        raise HTTPException(403, "Chỉ quản lý / trưởng nhóm được sửa giải pháp của sự kiện")
    text = str(body.get("text") or "").strip()
    if len(text) > LESSON_LEN:
        raise HTTPException(400, f"Tối đa {LESSON_LEN} ký tự")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        if not body.get("id"):
            if not text:
                raise HTTPException(400, "Nhập giải pháp")
            _log(con, eid, "lesson", f"Chốt giải pháp “{_short(text)}”", user)
            return {"ok": True, "id": put_lesson(con, eid, text, user["username"], body.get("task_id"), None, body.get("step"), body.get("level"))}
        old = con.execute("SELECT * FROM event_lessons WHERE id=? AND event_id=?", (body["id"], eid)).fetchone()
        if not old:
            raise HTTPException(404, "Giải pháp này vừa được bỏ. Tải lại để xem")
        if body.get("delete") is True:
            free_ideas(con, old)
            con.execute("DELETE FROM event_lessons WHERE id=?", (old["id"],))
            _log(con, eid, "lesson", f"Bỏ giải pháp “{_short(old['body'])}”", user)
            return {"ok": True}
        if "text" in body and not text:
            raise HTTPException(400, "Nhập giải pháp")
        if "task_id" in body or "step" in body:
            t = _task(con, eid, body.get("task_id"))
            con.execute("UPDATE event_lessons SET task_id=?, tid=?, task=?, step=? WHERE id=?",
                        (t["id"], t["tid"], t["text"], None if t["id"] else _step(con, eid, body.get("step")), old["id"]))
            if t["id"] != old["task_id"]:            # sang việc khác thì người làm việc đó phải tích lại
                con.execute("UPDATE event_lessons SET done_by=NULL, done_at=NULL WHERE id=?", (old["id"],))
        if "level" in body:
            con.execute("UPDATE event_lessons SET level=? WHERE id=?", (int(bool(body["level"])), old["id"]))
        if text:
            con.execute("UPDATE event_lessons SET body=? WHERE id=?", (text, old["id"]))
    return {"ok": True}


@router.get("/events/{eid}")
def event_detail(eid: int, user=Depends(current_user)):
    e = _event(eid)
    e["targets"], e["fields"], e["info"], e["rev"] = _json(e["targets"], {}), _json(e["fields"], []), _json(e["info"], {}), e["rev"] or 0
    e["steps"] = frames.steps_of(e["steps"])
    tasks = db.rows("SELECT * FROM event_tasks WHERE event_id=? AND custom>=0 ORDER BY phase, off, id", (eid,))
    live, names = {t["id"]: t for t in tasks}, people.names()
    for t in tasks:
        t.pop("told")
        t["owner"] = names.get(t["owner_user"]) or t["owner"]
        t["deps"] = [d for d in _json(t["deps"], []) if d in live and d != t["id"]]
        t["waiting"] = [d for d in t["deps"] if live[d]["status"] != "done"]
        t["blocks"] = []
    for t in tasks:
        if t["status"] != "done":
            for d in t["deps"]:
                live[d]["blocks"].append(t["id"])
    allc = db.rows("SELECT * FROM event_customers WHERE event_id=? ORDER BY updated DESC, id DESC", (eid,))
    # doanh số mua trên KiotViet từ ngày sự kiện (khách đã nối được theo SĐT)
    ids = sorted({c["customer_id"] for c in allc if c["customer_id"]})
    after, kv = {}, {}
    if ids:
        q = ",".join("?" * len(ids))
        if e["date"]:
            for r in db.rows(f"""SELECT customer_id cid, SUM(COALESCE(net_total,total)) rev, COUNT(*) n, MAX(purchase_date) last
                                 FROM invoices WHERE status=1 AND customer_id IN ({q}) AND purchase_date>=? GROUP BY 1""", (*ids, e["date"])):
                after[r["cid"]] = r
        kv = {r["id"]: r for r in db.rows(f"SELECT id, code, name FROM customers WHERE id IN ({q})", tuple(ids))}
    for c in allc:
        c["history"] = json.loads(c["history"] or "[]")
        a = after.get(c["customer_id"]) or {}
        c["rev_after"], c["inv_after"], c["last_buy"] = a.get("rev") or 0, a.get("n") or 0, a.get("last")
        k = kv.get(c["customer_id"])
        c["kv_code"], c["kv_name"] = (k["code"], k["name"]) if k else (None, None)
    budget = db.rows("SELECT * FROM event_budget WHERE event_id=? ORDER BY dept, id", (eid,))
    # số thực tế của chỉ tiêu chung tính trên toàn bộ khách sự kiện (không lọc theo sale đang xem)
    goals = {"data_new": sum(c["kind"] == "moi" for c in allc), "buyers": sum(c["rev_after"] > 0 for c in allc),
             "revenue": sum(c["rev_after"] for c in allc), "posts": sum(bool((c["post"] or "").strip()) for c in allc),
             "budget": sum(r["actual"] or 0 for r in budget)}
    src = db.one("SELECT id, name, date, lessons FROM events WHERE id=?", (e["source_id"],)) if e.get("source_id") else None
    sols = [{"id": r["id"], "body": r["body"], "task_id": r["task_id"] if r["task_id"] in live else None, "step": _place(r, e["steps"]), "level": r["level"] or 0,
             "done": {"by": names.get(r["done_by"], r["done_by"]), "at": r["done_at"]} if r["done_at"] else None,
             "own": r["from_id"] is None, "src": r["src"], "base": r["from_id"] == 0, "keep": None if r["keep"] is None else bool(r["keep"])} for r in db.rows(LESSONS + " WHERE l.event_id=? ORDER BY l.level DESC, l.id", (eid,))]
    return {"event": e, "tasks": tasks, "solutions": sols, "customers": [c for c in allc if _visible(user, c["sale"])], "depts": DEPTS,
            "goals": goals, "budget": budget, "source": src, "mgr": is_mgr(user), "edit": _can_edit(user),
            "activity": db.rows("SELECT * FROM event_activity WHERE event_id=? ORDER BY id DESC LIMIT 300", (eid,))}


@router.post("/events/{eid}/keep")
def event_keep(eid: int, body: dict, user=Depends(current_user)):
    """Lọc lưu ý ở Tổng kết: keep = {số lưu ý: có / không mang sang sự kiện sau}, chỉ các ô người dùng vừa đổi; lưu ý chưa lọc lần nào
    thì thành giữ. Lưu ý vẫn ở lại sự kiện này."""
    _event(eid)
    if not _can_edit(user):
        raise HTTPException(403, "Chỉ quản lý / trưởng nhóm được lọc lưu ý của sự kiện")
    v = body.get("keep")
    if not isinstance(v, dict) or not all(isinstance(x, bool) for x in v.values()):
        raise HTTPException(400, "Danh sách lưu ý không hợp lệ")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        ids = {str(r["id"]) for r in con.execute("SELECT id FROM event_lessons WHERE event_id=? AND COALESCE(from_id,1)<>0", (eid,))}
        if set(v) - ids:
            raise HTTPException(409, "Có lưu ý vừa bị bỏ khỏi sự kiện. Tải lại để xem danh sách mới")
        con.executemany("UPDATE event_lessons SET keep=? WHERE id=?", [(int(x), int(i)) for i, x in v.items()])
        con.execute("UPDATE event_lessons SET keep=1 WHERE event_id=? AND keep IS NULL AND COALESCE(from_id,1)<>0", (eid,))
        n = con.execute("SELECT SUM(keep) g, COUNT(*) t FROM event_lessons WHERE event_id=? AND COALESCE(from_id,1)<>0", (eid,)).fetchone()
        _log(con, eid, "lesson", f"Lọc lưu ý cho sự kiện sau: giữ {n['g'] or 0}, bỏ {n['t'] - (n['g'] or 0)}", user)
    return {"ok": True}


def _day(v):
    try:
        if abs(int(v)) <= 730:
            return int(v)
    except (TypeError, ValueError):
        pass
    raise HTTPException(400, "Ngày của việc chưa đúng, tối đa 730 ngày so với ngày sự kiện")


def _span(b, old):
    """Ngày bắt đầu và hạn (số ngày so với ngày D). Trang mở từ bản cũ chỉ gửi hạn: ngày bắt đầu đang có không được vượt hạn mới."""
    off = _day(b.get("off") or 0) if "off" in b or not old else old["off"]
    if "start" in b:
        start = None if b["start"] in (None, "") else _day(b["start"])
        if start is not None and start > off:
            raise HTTPException(400, "Ngày bắt đầu phải trước hoặc trùng hạn")
    else:
        start = old["start"] if old else None
        start = off if start is not None and start > off else start
    return {"start": start, "off": off}


def _owner(b, old):
    """Người phụ trách theo dữ liệu gửi lên: owner_user = tài khoản, trống = bỏ giao; owner = chữ tên, từ trang mở trước khi chọn tài khoản."""
    now = old["owner_user"] if old else None
    if "owner_user" in b:
        u = b["owner_user"]
        if u and u == now:
            return {}
        r = people.can_open(u) if u else None
        if u and not r:
            raise HTTPException(400, "Tài khoản này không mở được trang Sự kiện. Chọn người khác")
        return {"owner": r["display_name"] if r else "", "owner_user": u or None, "told": None}
    if "owner" not in b:
        return {}
    name = str(b["owner"] or "").strip()
    return {} if now and _same(name) == _same(people.names().get(now)) else {"owner": name, "owner_user": people.match(name), "told": None}


def _tick(con, t, ticks, user):
    """ticks = {số lưu ý: có / không}, chỉ gồm ô người dùng vừa đổi, để không xoá dấu của người khác. Trả các câu quan trọng còn chưa tích Đã làm."""
    left, ticks = [], ticks if isinstance(ticks, dict) else {}
    for n in con.execute("SELECT id, body, done_at FROM event_lessons WHERE task_id=? AND level=1 AND TRIM(body)<>TRIM(?) ORDER BY id", (t["id"], t["text"])).fetchall():
        on = bool(ticks.get(str(n["id"]), n["done_at"]))
        if on != bool(n["done_at"]):
            con.execute("UPDATE event_lessons SET done_by=?, done_at=? WHERE id=?", (*((user["username"], _now()) if on else (None, None)), n["id"]))
        if not on:
            left.append(n["body"])
    return left


@router.post("/events/{eid}/task")
async def event_task(eid: int, request: Request, user=Depends(current_user)):
    _event(eid)
    b = await request.json()
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        out, given = _save_task(con, eid, b, user)
    if given:
        _assigned(eid, [given], user)
    return out


def _assigned(eid, ids, user):
    """Báo người được giao các việc này, mỗi người một tin; không báo người đang thao tác và việc đã xong."""
    out, today = [], work.now().date()
    with db.cursor() as con:
        e = con.execute("SELECT id, name, date FROM events WHERE id=?", (eid,)).fetchone()
        by = {}
        for t in con.execute(f"""SELECT * FROM event_tasks WHERE id IN ({','.join('?' * len(ids))}) AND custom>=0 AND status<>'done'
                                 AND owner_user IS NOT NULL AND owner_user<>? ORDER BY off, id""", (*ids, user["username"])).fetchall():
            by.setdefault(t["owner_user"], []).append(t)
            con.execute("UPDATE event_tasks SET told=? WHERE id=?", (people.mark(e["date"], t["off"], today), t["id"]))
        for u, L in by.items():
            d = _due(e["date"], L[0]["off"])
            head = (f"Bạn được giao việc “{_short(L[0]['text'])}” ở {people.title(e)}" + (f", {'đã trễ hạn' if d < today.isoformat() else 'hạn'} {people.dm(d)}" if d else "") if len(L) == 1
                    else f"Bạn được giao {len(L)} việc ở {people.title(e)}: {people.listing(e, L)}")
            out.append((u, people.message(con, head, L), people.link(eid, L)))
    for x in out:
        people.tell(*x, user)


def remind(now=None):
    """Nhắc người phụ trách việc đến hạn hôm nay / ngày mai hoặc đã trễ, mỗi hạn một lần, gộp theo sự kiện. Gọi định kỳ từ app/push.py, chỉ nhắc
    từ 8h tới 20h. Sự kiện đã sang bước cuối thì chỉ nhắc việc của bước cuối. Trả số tin đã gửi."""
    now, out = now or work.now(), []
    if not 8 <= now.hour < 20:
        return 0
    today = now.date()
    old = (today - timedelta(days=60)).isoformat()    # quá hạn lâu hơn thì thôi
    with db.cursor() as con:                          # đánh dấu trước, có sao lưu: khởi động lại không nhắc lần nữa
        for e in con.execute("SELECT id, name, date, phase, steps FROM events WHERE COALESCE(date,'')<>''").fetchall():
            last, by = len(frames.steps_of(e["steps"])) - 1, {}
            for t in con.execute("SELECT * FROM event_tasks WHERE event_id=? AND custom>=0 AND status<>'done' AND owner_user IS NOT NULL ORDER BY off, id", (e["id"],)).fetchall():
                k = people.mark(e["date"], t["off"], today)
                if k and k[4:] >= old and k != t["told"] and (t["phase"] >= last or (e["phase"] or 0) < last):
                    by.setdefault(t["owner_user"], []).append((k, t))
            for u, L in by.items():
                if people.can_open(u):
                    con.executemany("UPDATE event_tasks SET told=? WHERE id=?", [(k, t["id"]) for k, t in L])
                    parts = [f"{name}: {people.listing(e, G)}" for name, x in (("Trễ hạn", "tre"), ("Sắp đến hạn", "gan")) if (G := [t for k, t in L if k.startswith(x)])]
                    T, name = [t for _, t in L], people.title(e)
                    out.append((u, people.message(con, name[0].upper() + name[1:] + ". " + ". ".join(parts), T), people.link(e["id"], T)))
    for x in out:
        people.tell(*x)
    if out:
        backup.save()
    return len(out)


def _save_task(con, eid, b, user):
    """Lưu một việc trong giao dịch đang giữ khoá ghi. Trả (kết quả, số việc nếu vừa giao cho người khác)."""
    tid = b.get("id")
    e = con.execute("SELECT steps FROM events WHERE id=?", (eid,)).fetchone()
    steps = frames.steps_of(e and e["steps"])
    if "phase" in b or "step" in b:
        b["phase"] = _at(steps, b)
    old = con.execute("SELECT * FROM event_tasks WHERE id=? AND event_id=?", (tid, eid)).fetchone() if tid else None
    if tid and not old:
        raise HTTPException(404, "Không tìm thấy việc")
    if old and not old["custom"] and not _can_edit(user) and (b.get("delete") or {"text", "dept", "phase", "off", "start"} & set(b)):
        raise HTTPException(403, "Chỉ quản lý / trưởng nhóm được sửa nội dung hoặc xoá việc của quy trình")
    if old and b.get("delete"):
        con.execute("UPDATE event_tasks SET custom=-1 WHERE id=?", (tid,))
        con.execute("UPDATE event_lessons SET step=? WHERE event_id=? AND task_id=?", (steps[min(old["phase"], len(steps) - 1)]["sid"], eid, tid))
        _log(con, eid, "task", f"Xoá việc “{_short(old['text'])}” của {DEPTS.get(old['dept'], old['dept'])}", user, tid)
        return {"ok": True}, None
    own, span = _owner(b, old), _span(b, old)
    kpi = b.get("kpi") if b.get("kpi") in KPI_KEYS else ""
    if not old:
        text = (b.get("text") or "").strip()
        if not text or b.get("dept") not in DEPTS:
            raise HTTPException(400, "Nhập nội dung việc và chọn phòng ban")
        status = b.get("status") if b.get("status") in STATUS else "todo"
        cur = con.execute("""INSERT INTO event_tasks(event_id,tid,phase,dept,text,start,off,custom,status,owner,owner_user,note,deps,kpi,gate,done_at,updated,updated_by)
                             VALUES(?,?,?,?,?,?,?,1,?,?,?,?,?,?,?,?,?,?)""",
                          (eid, "c", int(b.get("phase") or 0), b["dept"], text, span["start"], span["off"], status,
                           own.get("owner") or "", own.get("owner_user"), (b.get("note") or "").strip(), json.dumps(_deps(con, eid, None, b.get("deps"))),
                           kpi, int(bool(b.get("gate")) and _can_edit(user)), _now() if status == "done" else None, _now(), _who(user)))
        _log(con, eid, "task", f"Thêm việc “{_short(text)}” cho {DEPTS[b['dept']]}", user, cur.lastrowid)
        return {"ok": True, "id": cur.lastrowid}, cur.lastrowid if own.get("owner_user") else None
    sets, vals = [], []
    for k in ("status", "note", "text", "dept", "phase"):
        if k in b:
            v = b[k]
            if k == "status" and v not in STATUS:
                continue
            if k == "dept" and v not in DEPTS:
                continue
            sets.append(f"{k}=?")
            vals.append(int(v or 0) if k == "phase" else (v or "").strip() if isinstance(v, str) else v)
    for k, v in {**own, **(span if {"off", "start"} & set(b) else {})}.items():
        sets.append(f"{k}=?")
        vals.append(v)
    if "deps" in b:
        sets.append("deps=?")
        vals.append(json.dumps(_deps(con, eid, tid, b["deps"])))
    if "kpi" in b:
        sets.append("kpi=?")
        vals.append(kpi)
    if "gate" in b and _can_edit(user):
        sets.append("gate=?")
        vals.append(int(bool(b["gate"])))
    moved = b.get("status") in STATUS and b["status"] != old["status"]
    left = _tick(con, old, b.get("ticks"), user)
    if moved and b["status"] == "done" and left:
        raise HTTPException(400, "Tích “Đã làm” ở lưu ý quan trọng trước khi hoàn thành: " + "; ".join(_short(x) for x in left))
    if moved:
        sets.append("done_at=?")
        vals.append(_now() if b["status"] == "done" else None)
    if sets:
        con.execute(f"UPDATE event_tasks SET {', '.join(sets)}, updated=?, updated_by=? WHERE id=? AND event_id=?",
                    (*vals, _now(), _who(user), tid, eid))
    if moved:
        _log(con, eid, "status", f"{DEPTS.get(old['dept'], old['dept'])}: “{_short(old['text'])}” → {STATUS_VN[b['status']]}", user, tid)
        if b["status"] == "done":
            _handoff(con, eid, tid, user)
    reopened = moved and old["status"] == "done"
    return {"ok": True}, tid if own.get("owner_user") or reopened else None


@router.post("/events/{eid}/comment")
async def event_comment(eid: int, request: Request, user=Depends(current_user)):
    """Trao đổi giữa các phòng ngay trong từng việc (hoặc trao đổi chung của sự kiện)."""
    _event(eid)
    b = await request.json()
    with db.cursor() as con:
        if b.get("delete"):
            r = con.execute("SELECT username FROM event_activity WHERE id=? AND event_id=? AND kind='comment'", (b["delete"], eid)).fetchone()
            if not r:
                raise HTTPException(404, "Không tìm thấy trao đổi")
            if r["username"] != user.get("username") and not is_admin(user):
                raise HTTPException(403, "Chỉ xoá được trao đổi của mình")
            con.execute("DELETE FROM event_activity WHERE id=?", (b["delete"],))
            return {"ok": True}
        text = (b.get("content") or "").strip()
        if not text:
            raise HTTPException(400, "Nhập nội dung trao đổi")
        tid = b.get("task_id") or None
        if tid and not con.execute("SELECT 1 FROM event_tasks WHERE id=? AND event_id=?", (tid, eid)).fetchone():
            raise HTTPException(404, "Không tìm thấy việc")
        _log(con, eid, "comment", text[:2000], user, tid)
    return {"ok": True}


@router.post("/events/{eid}/budget")
async def event_budget(eid: int, request: Request, user=Depends(current_user)):
    """Ngân sách theo phòng ban: dự kiến và thực chi từng hạng mục."""
    _event(eid)
    if not _can_edit(user):
        raise HTTPException(403, "Chỉ quản lý / kế toán / trưởng nhóm được sửa ngân sách")
    b = await request.json()
    bid = b.get("id")
    with db.cursor() as con:
        if bid and b.get("delete"):
            con.execute("DELETE FROM event_budget WHERE id=? AND event_id=?", (bid, eid))
            return {"ok": True}
        item = (b.get("item") or "").strip()
        if not item or b.get("dept") not in DEPTS:
            raise HTTPException(400, "Nhập hạng mục và chọn phòng ban")
        vals = (b["dept"], item, _num(b.get("planned")), _num(b.get("actual")), (b.get("note") or "").strip(), _now(), _who(user))
        if bid:
            con.execute("UPDATE event_budget SET dept=?, item=?, planned=?, actual=?, note=?, updated=?, updated_by=? WHERE id=? AND event_id=?",
                        vals + (bid, eid))
        else:
            bid = con.execute("INSERT INTO event_budget(dept,item,planned,actual,note,updated,updated_by,event_id) VALUES(?,?,?,?,?,?,?,?)",
                              vals + (eid,)).lastrowid
    return {"ok": True, "id": bid}


def alerts():
    """Cảnh báo ở trang Tổng quan: việc sự kiện trễ hạn (sự kiện gần đây, chưa sang bước Tổng kết)."""
    today = date.today()
    out = []
    for e in db.rows("SELECT id, name, date, phase, steps FROM events WHERE date>=?", ((today - timedelta(days=60)).isoformat(),)):
        if (e["phase"] or 0) >= len(frames.steps_of(e["steps"])) - 1:        # đã sang bước cuối
            continue
        late = [t for t in db.rows("SELECT dept, off FROM event_tasks WHERE event_id=? AND custom>=0 AND status<>'done'", (e["id"],))
                if (_due(e["date"], t["off"]) or "9999") < today.isoformat()]
        if late:
            depts = sorted({DEPTS.get(t["dept"], t["dept"]) for t in late})
            out.append({"key": f"event{e['id']}", "level": "bad", "n": len(late), "href": "#events?tab=su-kien-lon",
                        "title": f"Việc sự kiện trễ hạn · {e['name']}", "note": "phòng đang chậm: " + ", ".join(depts)})
    return out


def _kind_auto(con, cid, date):
    if not cid:
        return "moi"
    if not date:
        return "cu"
    r = con.execute("SELECT 1 FROM invoices WHERE customer_id=? AND status=1 AND purchase_date<? LIMIT 1", (cid, date)).fetchone()
    return "cu" if r else "moi"


@router.post("/events/{eid}/customer")
async def event_customer(eid: int, request: Request, user=Depends(current_user)):
    e = _event(eid)
    b = await request.json()
    cid = b.get("id")
    with db.cursor() as con:
        old = con.execute("SELECT * FROM event_customers WHERE id=? AND event_id=?", (cid, eid)).fetchone() if cid else None
        if cid and not old:
            raise HTTPException(404, "Không tìm thấy khách")
        if old and not _visible(user, old["sale"]):
            raise HTTPException(403, "Khách này do sale khác phụ trách")
        if old and b.get("delete"):
            con.execute("DELETE FROM event_customers WHERE id=?", (cid,))
            return {"ok": True}
        merged = {**(dict(old) if old else {"kind": "", "step": "s0", "sale": "", "history": "[]"}), **b}
        step = merged.get("step") if merged.get("step") in STEPS else "s0"
        if step == "s3" and not (merged.get("post") or "").strip():
            raise HTTPException(400, "Bước “Đã đăng bài” cần link bài đăng của khách")
        phone = (merged.get("phone") or "").strip()
        np_ = norm_phone(phone)
        if np_:
            for r in con.execute("SELECT id, phone FROM event_customers WHERE event_id=?", (eid,)).fetchall():
                if r["id"] != cid and norm_phone(r["phone"]) == np_:
                    raise HTTPException(400, "SĐT này đã có trong danh sách sự kiện")
        kv = _phone_index().get(np_) if np_ else None
        kvid = kv["id"] if kv else None
        kind = merged.get("kind") if merged.get("kind") in ("moi", "cu") else _kind_auto(con, kvid, e["date"])
        hist = json.loads(old["history"] or "[]") if old else []
        if not old or old["step"] != step:
            hist = (hist + [{"step": step, "at": _now(), "by": _who(user)}])[-30:]
        sale = (merged.get("sale") or "").strip()
        if not _visible(user, sale):
            raise HTTPException(403, "Chỉ giao được cho sale trong nhóm của bạn")
        vals = ((merged.get("name") or "").strip() or (kv["name"] if kv else ""), phone, kind, sale, step,
                (merged.get("photo") or "").strip(), (merged.get("post") or "").strip(), (merged.get("note") or "").strip(),
                kvid, json.dumps(hist, ensure_ascii=False), _now(), _who(user))
        if not vals[0] and not phone:
            raise HTTPException(400, "Nhập tên hoặc SĐT khách")
        if old:
            con.execute("""UPDATE event_customers SET name=?, phone=?, kind=?, sale=?, step=?, photo=?, post=?, note=?,
                           customer_id=?, history=?, updated=?, updated_by=? WHERE id=?""", vals + (cid,))
        else:
            cur = con.execute("""INSERT INTO event_customers(name,phone,kind,sale,step,photo,post,note,customer_id,history,updated,updated_by,
                                 event_id,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals + (eid, _now()))
            cid = cur.lastrowid
    return {"ok": True, "id": cid}


@router.post("/events/{eid}/import")
async def event_import(eid: int, request: Request, user=Depends(current_user)):
    """Nhập nhiều khách một lúc (dán từ Google Sheet / Excel). SĐT trùng trong sự kiện thì bỏ qua."""
    e = _event(eid)
    b = await request.json()
    rows = b.get("rows") or []
    if not isinstance(rows, list) or len(rows) > 3000:
        raise HTTPException(400, "Danh sách không hợp lệ (tối đa 3.000 dòng)")
    idx = _phone_index()
    mine = None if team_names(user) is None else user.get("sale_name")
    added = dup = 0
    with db.cursor() as con:
        have = {norm_phone(r["phone"]) for r in con.execute("SELECT phone FROM event_customers WHERE event_id=?", (eid,)).fetchall()}
        have.discard("")
        for r in rows:
            name, phone = (r.get("name") or "").strip(), (r.get("phone") or "").strip()
            n = norm_phone(phone)
            if not name and not n:
                continue
            if n and n in have:
                dup += 1
                continue
            if n:
                have.add(n)
            kv = idx.get(n) if n else None
            kvid = kv["id"] if kv else None
            kind = r.get("kind") if r.get("kind") in ("moi", "cu") else _kind_auto(con, kvid, e["date"])
            sale = (r.get("sale") or "").strip() or (mine or "")
            now = _now()
            con.execute("""INSERT INTO event_customers(event_id,name,phone,kind,sale,step,photo,post,note,customer_id,history,created,updated,updated_by)
                           VALUES(?,?,?,?,?,'s0','','',?,?,?,?,?,?)""",
                        (eid, name or (kv["name"] if kv else ""), phone, kind, sale, (r.get("note") or "").strip(), kvid,
                         json.dumps([{"step": "s0", "at": now, "by": _who(user)}], ensure_ascii=False), now, now, _who(user)))
            added += 1
    return {"added": added, "dup": dup}


# ---------------------------------------------------------------------------
# Bài đăng hashtag của khách & tương tác của sếp
# ---------------------------------------------------------------------------
PLATFORMS = {"fb": "Facebook", "tiktok": "TikTok", "ig": "Instagram", "zalo": "Zalo", "khac": "Khác"}
BOSS_ACTS = {"like": "Thả tim / thích", "cmt": "Bình luận", "share": "Chia sẻ"}


def _bosses():
    v = db.get_meta("post_bosses") or "Sếp Nam, Sếp Ly"
    return [x.strip() for x in v.split(",") if x.strip()]


def _platform(url, given=None):
    if given in PLATFORMS:
        return given
    u = (url or "").lower()
    for k, keys in (("tiktok", ("tiktok.",)), ("ig", ("instagram.", "instagr.am")), ("zalo", ("zalo.",)),
                    ("fb", ("facebook.", "fb.com", "fb.watch", "m.me"))):
        if any(x in u for x in keys):
            return k
    return "khac"


def _norm_name(s):
    import unicodedata
    s = unicodedata.normalize("NFD", str(s or "")).replace("đ", "d").replace("Đ", "D")
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn").lower()).strip()


def _match_ec(con, eid, name=None, phone=None):
    """Tìm khách trong danh sách sự kiện theo SĐT, rồi theo tên (khớp đúng hoặc chứa nhau, chỉ khi duy nhất)."""
    rows = [dict(r) for r in con.execute("SELECT id, name, phone, customer_id FROM event_customers WHERE event_id=?", (eid,))]
    np_ = norm_phone(phone) if phone else None
    if np_:
        for r in rows:
            if norm_phone(r["phone"]) == np_:
                return r
    n = _norm_name(name)
    if not n:
        return None
    ex = [r for r in rows if _norm_name(r["name"]) == n]
    if len(ex) == 1:
        return ex[0]
    part = [r for r in rows if _norm_name(r["name"]) and (n in _norm_name(r["name"]) or _norm_name(r["name"]) in n)]
    return part[0] if len(part) == 1 else None


def _int(v):
    try:
        s = re.sub(r"[^\d.,kKmM]", "", str(v or ""))
        if not s:
            return None
        mul = 1000 if s[-1] in "kK" else 1_000_000 if s[-1] in "mM" else 1
        s = s.rstrip("kKmM").replace(",", ".")
        return int(round(float(s) * mul)) if mul > 1 else int(float(s.replace(".", "")))
    except ValueError:
        return None


def _save_post(con, eid, b, user, source="tay"):
    url = (b.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "Dán link bài đăng")
    old = con.execute("SELECT * FROM event_posts WHERE event_id=? AND (id=? OR url=?)", (eid, int(b.get("id") or 0), url)).fetchone()
    old = dict(old) if old else None
    ec = None
    if b.get("ec_id"):
        ec = con.execute("SELECT id, name, customer_id FROM event_customers WHERE id=? AND event_id=?", (int(b["ec_id"]), eid)).fetchone()
        ec = dict(ec) if ec else None
    elif not (old and old.get("ec_id")):
        ec = _match_ec(con, eid, b.get("author") or b.get("name"), b.get("phone"))
    boss = b.get("boss") if isinstance(b.get("boss"), dict) else _json(old["boss"], {}) if old else {}
    boss = {k: [a for a in v if a in BOSS_ACTS] for k, v in boss.items() if isinstance(v, list)}
    boss = {k: v for k, v in boss.items() if v}
    vals = {"ec_id": ec["id"] if ec else (old or {}).get("ec_id"), "customer_id": ec["customer_id"] if ec else (old or {}).get("customer_id"),
            "author": (b.get("author") or b.get("name") or (old or {}).get("author") or (ec or {}).get("name") or "").strip()[:120],
            "platform": _platform(url, b.get("platform") or (old or {}).get("platform")), "url": url,
            "posted_at": (b.get("posted_at") or (old or {}).get("posted_at") or "").strip()[:16],
            "hashtags": (b.get("hashtags") if b.get("hashtags") is not None else (old or {}).get("hashtags") or "").strip()[:300],
            "content": (b.get("content") if b.get("content") is not None else (old or {}).get("content") or "").strip()[:1000],
            "likes": _int(b["likes"]) if "likes" in b else (old or {}).get("likes"),
            "comments": _int(b["comments"]) if "comments" in b else (old or {}).get("comments"),
            "shares": _int(b["shares"]) if "shares" in b else (old or {}).get("shares"),
            "views": _int(b["views"]) if "views" in b else (old or {}).get("views"),
            "boss": json.dumps(boss, ensure_ascii=False),
            "note": (b.get("note") if b.get("note") is not None else (old or {}).get("note") or "").strip()[:500],
            "updated": _now(), "updated_by": _who(user)}
    if old:
        con.execute(f"UPDATE event_posts SET {', '.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), old["id"]))
        pid = old["id"]
    else:
        vals.update({"event_id": eid, "source": source, "created": _now(), "created_by": _who(user)})
        cur = con.execute(f"INSERT INTO event_posts({', '.join(vals)}) VALUES({', '.join('?' * len(vals))})", tuple(vals.values()))
        pid = cur.lastrowid
    if vals["ec_id"]:                       # khách đã có bài: ghi link vào thẻ khách nếu thẻ chưa có (để chỉ tiêu "bài hashtag" khớp)
        con.execute("UPDATE event_customers SET post=? WHERE id=? AND COALESCE(post,'')=''", (url, vals["ec_id"]))
    return pid, not old


@router.get("/events/{eid}/posts")
def event_posts(eid: int, user=Depends(current_user)):
    e = _event(eid)
    posts = db.rows("SELECT * FROM event_posts WHERE event_id=? ORDER BY COALESCE(posted_at,created) DESC, id DESC", (eid,))
    ecs = {c["id"]: c for c in db.rows("SELECT id, name, phone, sale, kind, post, customer_id FROM event_customers WHERE event_id=?", (eid,))}
    bosses = _bosses()
    for p in posts:
        p["boss"] = _json(p["boss"], {})
        c = ecs.get(p["ec_id"]) or {}
        p["customer"], p["sale"] = c.get("name"), c.get("sale")
    with_post = {p["ec_id"] for p in posts if p["ec_id"]}
    no_post = [c for c in ecs.values() if c["id"] not in with_post and not (c["post"] or "").strip()]
    summ = {"posts": len(posts), "customers": len(with_post), "unmatched": sum(1 for p in posts if not p["ec_id"]),
            "by_platform": {k: sum(1 for p in posts if p["platform"] == k) for k in PLATFORMS},
            "boss": {b: sum(1 for p in posts if p["boss"].get(b)) for b in bosses},
            "need_boss": sum(1 for p in posts if not p["boss"]),
            "likes": sum(p["likes"] or 0 for p in posts), "comments": sum(p["comments"] or 0 for p in posts),
            "shares": sum(p["shares"] or 0 for p in posts), "views": sum(p["views"] or 0 for p in posts),
            "ec_total": len(ecs)}
    return {"event": {"id": e["id"], "name": e["name"], "hashtag": e["hashtag"], "date": e["date"]}, "posts": posts,
            "no_post": sorted(no_post, key=lambda c: (c["sale"] or "", c["name"] or "")), "summary": summ,
            "bosses": bosses, "platforms": PLATFORMS, "acts": BOSS_ACTS,
            "customers": sorted(({"id": c["id"], "name": c["name"], "sale": c["sale"]} for c in ecs.values()), key=lambda c: c["name"] or "")}


@router.post("/events/{eid}/posts")
async def event_post_save(eid: int, request: Request, user=Depends(current_user)):
    _event(eid)
    b = await request.json()
    with db.cursor() as con:
        if b.get("delete") and b.get("id"):
            r = con.execute("SELECT created_by FROM event_posts WHERE id=? AND event_id=?", (int(b["id"]), eid)).fetchone()
            if not r:
                raise HTTPException(404, "Không thấy bài")
            if r["created_by"] != _who(user) and not (is_mgr(user) or _can_edit(user)):
                raise HTTPException(403, "Chỉ người thêm hoặc quản lý xoá được")
            con.execute("DELETE FROM event_posts WHERE id=?", (int(b["id"]),))
            return {"ok": True}
        pid, new = _save_post(con, eid, b, user)
    return {"ok": True, "id": pid, "new": new}


@router.post("/events/{eid}/posts/bulk")
async def event_post_bulk(eid: int, request: Request, user=Depends(current_user)):
    """Thêm / cập nhật nhiều bài một lúc (dán danh sách link, hoặc kết quả quét trang hashtag). Trùng link thì cập nhật."""
    _event(eid)
    b = await request.json()
    items = b.get("items") or []
    if not isinstance(items, list) or len(items) > 500:
        raise HTTPException(400, "Danh sách không hợp lệ (tối đa 500 bài)")
    n_new = n_upd = 0
    errs = []
    with db.cursor() as con:
        for it in items:
            try:
                _, new = _save_post(con, eid, it if isinstance(it, dict) else {"url": str(it)}, user, source=b.get("source") or "dan")
                n_new += new
                n_upd += not new
            except HTTPException as ex:
                errs.append(ex.detail)
    request.state.live = {"text": f"{_who(user)} cập nhật {n_new + n_upd} bài đăng hashtag"}
    return {"ok": True, "new": n_new, "updated": n_upd, "errors": errs[:20]}


@router.post("/events/posts/bosses")
async def post_bosses(request: Request, user=Depends(current_user)):
    if not (is_mgr(user) or _can_edit(user)):
        raise HTTPException(403)
    b = await request.json()
    names = [x.strip() for x in str(b.get("bosses") or "").split(",") if x.strip()][:6]
    db.set_meta("post_bosses", ", ".join(names) or "Sếp Nam, Sếp Ly")
    return {"ok": True, "bosses": _bosses()}
