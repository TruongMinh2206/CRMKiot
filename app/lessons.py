"""Kinh nghiệm (tab trong trang Quy trình).

  - Đợt góp kinh nghiệm (ls_rounds): người có quyền tạo, chọn phòng / người tham gia, hạn gửi, có thể gắn với một sự kiện.
    Danh sách người tham gia chốt lúc tạo (ls_members) để biết ai đã gửi / chưa gửi.
  - Bài gửi (ls_posts): "lesson" = gửi theo đợt hoặc tự nguyện (round_id trống); "improve" = góp ý cải tiến từ một phiếu,
    gắn phiếu, quy trình, phiên bản và ID bước (không đổi khi bước đổi thứ tự — xem workflow.fill_step_ids).

Bài gửi giữ nguyên văn: không có API sửa / xoá, không cắt bớt chữ. Gửi trùng (cùng người, cùng chỗ, cùng nội dung) chỉ giữ một bài.
Góp ý chỉ được lưu lại; không tự đưa vào hướng dẫn của bước. Không dùng chung với events.lessons (bài học chung của sự kiện).

Quyền xem (kiểm ở máy chủ): ai cũng xem được bài của mình; lesson_manage xem phòng mình; lesson_all xem mọi phòng;
người quản trị một quy trình xem góp ý của quy trình đó.
"""
import hashlib
import unicodedata
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, workflow
from .main_auth import can, current_user

router = APIRouter(prefix="/api/wf/lessons")

MAX_LEN = 10000          # quá dài thì báo lỗi, không tự cắt (giữ nguyên văn)
MAX_ROWS = 300


def _now():
    return workflow._iso(workflow._now())


def _dept(user):
    return (user.get("dept") or "").strip().upper()


def _scope(user):
    """Phòng được xem bài gửi: None = mọi phòng, tập rỗng = không phòng nào."""
    if can(user, "lesson_all"):
        return None
    return {_dept(user)} if can(user, "lesson_manage") and _dept(user) else set()


def _can_create(user):
    return _scope(user) != set()


def _in_scope(scope, dept):
    return scope is None or dept in scope


def _admin_tpls(user):
    """Quy trình mà người này là quản trị (xem được góp ý của quy trình đó)."""
    return {t["code"] for t in db.rows("SELECT * FROM wf_templates") if workflow.is_admin(user, workflow._tpl_row(t))}


def can_manage_post(user, p, scope=..., adm=None):
    """Người quản lý đọc được bài này: đúng phạm vi phòng, hoặc quản trị quy trình của góp ý. (Bài của chính mình không tính là quản lý.)"""
    scope = _scope(user) if scope is ... else scope
    return scope is None or bool(p["dept"]) and p["dept"] in scope or \
        p["kind"] == "improve" and p["tpl"] in (_admin_tpls(user) if adm is None else adm)


def _text(body):
    """Nội dung bài gửi, giữ đúng nguyên văn người viết."""
    v = body.get("body")
    if not isinstance(v, str) or not v.strip():
        raise HTTPException(400, "Nhập nội dung")
    if len(v) > MAX_LEN:
        raise HTTPException(400, f"Nội dung dài quá {MAX_LEN} ký tự — chia thành nhiều bài")
    return v


def _insert(user, kind, text, scope_key, **kw):
    """Lưu bài. Trùng (cùng người, cùng đợt / bước, cùng nội dung) thì trả lại bài đã có — chặn ở chỉ mục UNIQUE nên bấm hai lần
    liền nhau cũng chỉ ra một bài."""
    h = hashlib.sha256(" ".join(unicodedata.normalize("NFC", text).split()).encode()).hexdigest()
    row = {"kind": kind, "username": user["username"], "name": user.get("display_name") or user["username"], "dept": _dept(user),
           "at": _now(), "body": text, "scope_key": scope_key, "hash": h, **kw}
    with db.cursor() as con:
        cur = con.execute(f"INSERT OR IGNORE INTO ls_posts({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
        dup = cur.rowcount == 0
        pid = con.execute("SELECT id FROM ls_posts WHERE username=? AND scope_key=? AND hash=?", (user["username"], scope_key, h)).fetchone()["id"]
    return {"ok": True, "id": pid, "dup": dup}


def _round(rid):
    r = db.one("SELECT * FROM ls_rounds WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404, "Không tìm thấy đợt góp kinh nghiệm")
    return r


def _title(body):
    v = str(body.get("title") or "").strip()
    if not v or len(v) > 160:
        raise HTTPException(400, "Nhập tên đợt (tối đa 160 ký tự)")
    return v


def _note(body):
    v = str(body.get("note") or "").strip()
    if len(v) > 2000:
        raise HTTPException(400, "Gợi ý nội dung tối đa 2000 ký tự")
    return v


def _deadline(body):
    try:
        d = date.fromisoformat(str(body.get("deadline") or ""))
    except ValueError:
        raise HTTPException(400, "Chọn hạn gửi")
    if d < workflow._now().date():
        raise HTTPException(400, "Hạn gửi phải từ hôm nay trở đi")
    return d.isoformat()


def _late(at, deadline):
    return bool(at and deadline and at[:10] > deadline)


def _posts(rows, tpls=None):
    """Bài gửi để hiển thị; góp ý kèm vị trí hiện nay của bước (tìm theo ID bước trong phiên bản mới nhất)."""
    tpls = tpls if tpls is not None else {t["code"]: workflow._tpl_row(t) for t in db.rows("SELECT * FROM wf_templates")}
    out = []
    for p in rows:
        x = {k: p[k] for k in ("id", "kind", "username", "name", "dept", "at", "body", "round_id")}
        x["round_title"], x["late"] = p.get("round_title"), _late(p["at"], p.get("deadline"))
        if p["kind"] == "improve":
            tp = tpls.get(p["tpl"]) or {}
            now = next((i for i, s in enumerate(tp.get("steps") or []) if s.get("id") == p["step_id"]), None)
            x.update({k: p[k] for k in ("ticket_id", "ticket_code", "tpl", "tver", "step_id", "step_no", "step_name")},
                     tpl_name=tp.get("name") or p["tpl"], step_now=now, ver_now=tp.get("ver"))
        out.append(x)
    return out


POST_SQL = "SELECT p.*, r.title round_title, r.deadline FROM ls_posts p LEFT JOIN ls_rounds r ON r.id=p.round_id"


# ---------------------------------------------------------------------------
# Của tôi
# ---------------------------------------------------------------------------
def pending(username):
    """Số đợt đang mở mà người này chưa gửi bài nào."""
    return db.one("""SELECT COUNT(*) n FROM ls_members m JOIN ls_rounds r ON r.id=m.round_id WHERE m.username=? AND r.closed IS NULL
                     AND NOT EXISTS(SELECT 1 FROM ls_posts p WHERE p.round_id=r.id AND p.username=m.username)""", (username,))["n"]


def _my_rounds(me, extra="", order="r.closed IS NOT NULL, r.deadline, r.id"):
    """Các đợt người này được mời, kèm số bài họ đã gửi. over = quá hạn mà chưa gửi (vẫn gửi được cho tới khi đợt đóng)."""
    today = workflow._now().date().isoformat()
    rounds = db.rows(f"""SELECT * FROM (SELECT r.id, r.title, r.note, r.event_name, r.deadline, r.closed,
                         (SELECT COUNT(*) FROM ls_posts p WHERE p.round_id=r.id AND p.username=m.username) sent
                         FROM ls_members m JOIN ls_rounds r ON r.id=m.round_id WHERE m.username=?) r {extra} ORDER BY {order}""", (me,))
    for r in rounds:
        r["over"] = not r["closed"] and not r["sent"] and today > r["deadline"]
    return rounds


@router.get("/todo")
def todo(user=Depends(current_user)):
    """Đợt đang mở mà người hỏi được mời và chưa gửi, hạn gần nhất trước (thẻ Cần gửi kinh nghiệm ở Tổng quan). Không tính bài tự do."""
    return {"items": _my_rounds(user["username"], "WHERE r.closed IS NULL AND r.sent=0", "r.deadline, r.id")}


@router.get("")
def mine(user=Depends(current_user)):
    from . import lessons_review     # lessons_review dùng lại lessons nên nạp ở đây
    me = user["username"]
    rounds = _my_rounds(me)
    scope, create = _scope(user), _can_create(user)
    events = db.rows("SELECT id, name, date FROM events ORDER BY COALESCE(NULLIF(date,''),'9999') DESC, id DESC LIMIT 100") \
        if create and "events" in (user.get("pages") or []) else []
    return {"rounds": rounds, "posts": _posts(db.rows(POST_SQL + " WHERE p.username=? ORDER BY p.id DESC LIMIT ?", (me, MAX_ROWS))),
            "can": {"create": create, "all": scope is None, "summary": create or bool(_admin_tpls(user)), "dept": _dept(user),
                    "review": lessons_review.badge(user)},            # số ý chờ người này duyệt; None = không có quyền duyệt
            "track": True,                                            # máy chủ có GET /mine/{bài}: giao diện hiện nút Xem bài
            "events": events}


@router.post("")
def send(body: dict, user=Depends(current_user)):
    """Gửi bài theo đợt (round_id) hoặc tự nguyện (không có round_id). Chỉ nội dung là bắt buộc; người gửi, phòng, giờ lấy từ hệ thống."""
    text, rid = _text(body), body.get("round_id")
    if rid in (None, ""):
        return _insert(user, "lesson", text, "free")
    r = _round(rid)
    if not db.one("SELECT 1 FROM ls_members WHERE round_id=? AND username=?", (r["id"], user["username"])):
        raise HTTPException(403, "Bạn không có trong danh sách tham gia đợt này")
    if r["closed"]:
        raise HTTPException(400, "Đợt này đã đóng — bạn vẫn gửi được bài tự nguyện")
    return _insert(user, "lesson", text, f"round:{r['id']}", round_id=r["id"])


@router.post("/tickets/{tid}")
def improve(tid: int, body: dict, user=Depends(current_user)):
    """Góp ý cải tiến từ phiếu. Phiếu, quy trình, phiên bản, tên bước do máy chủ tự gắn; step_id = bước người viết đang nhìn thấy
    (phiếu có thể vừa sang bước khác trong lúc viết), phải thuộc đúng phiên bản của phiếu."""
    t = workflow._ticket(tid)
    tp = workflow.template(t["tpl"])
    if not workflow.can_see(user, t, tp):
        raise HTTPException(403, "Bạn không có quyền xem phiếu này")
    text, steps = _text(body), workflow.steps_of(t, tp)
    sid = body.get("step_id")
    i = min(t["step"], len(steps) - 1) if not sid else next((k for k, s in enumerate(steps) if s.get("id") == sid), None)
    if i is None:
        raise HTTPException(400, "Bước này không có trong phiên bản quy trình của phiếu — mở lại phiếu rồi gửi")
    st = steps[i]
    return _insert(user, "improve", text, f"ticket:{tid}:{st['id']}", ticket_id=tid, ticket_code=t["code"], tpl=t["tpl"], tver=t["tver"],
                   step_id=st["id"], step_no=i + 1, step_name=st["name"])


# ---------------------------------------------------------------------------
# Đợt góp kinh nghiệm (người có quyền)
# ---------------------------------------------------------------------------
@router.post("/rounds")
def create_round(body: dict, request: Request, user=Depends(current_user)):
    scope = _scope(user)
    if scope == set():
        raise HTTPException(403, "Bạn chưa được phân quyền tạo đợt góp kinh nghiệm")
    title, note, deadline = _title(body), _note(body), _deadline(body)
    lst = lambda k: {str(x) for x in body[k]} if isinstance(body.get(k), list) else set()  # noqa: E731
    ppl = workflow.people()
    users, depts = lst("users"), {d.strip().upper() for d in lst("depts") if d.strip()}
    if scope is not None and depts - scope or users - {p["username"] for p in ppl if _in_scope(scope, p["dept"])}:
        raise HTTPException(403 if scope is not None else 400, "Có phòng / người ngoài phạm vi bạn được chọn")
    who = [p for p in ppl if p["username"] in users or p["dept"] and p["dept"] in depts]
    if not who:
        raise HTTPException(400, "Chọn ít nhất một phòng hoặc một người tham gia")
    ev = None
    if body.get("event_id"):
        ev = db.one("SELECT id, name FROM events WHERE id=?", (body["event_id"],)) if "events" in (user.get("pages") or []) else None
        if not ev:
            raise HTTPException(400, "Không tìm thấy sự kiện")
    with db.cursor() as con:
        rid = con.execute("INSERT INTO ls_rounds(title,note,event_id,event_name,deadline,created,created_by) VALUES(?,?,?,?,?,?,?)",
                          (title, note, ev and ev["id"], ev and ev["name"], deadline, _now(), user["username"])).lastrowid
        con.executemany("INSERT INTO ls_members(round_id,username,name,dept) VALUES(?,?,?,?)",
                        [(rid, p["username"], p["name"], p["dept"]) for p in who])
    workflow._set_live(request, "Có đợt góp kinh nghiệm mới cần bạn gửi", None, [p["username"] for p in who if p["username"] != user["username"]])
    return {"ok": True, "id": rid, "members": len(who)}


@router.post("/rounds/{rid}")
def edit_round(rid: int, body: dict, user=Depends(current_user)):
    """Sửa tên, gợi ý, hạn; đóng / mở lại đợt. Người tham gia giữ nguyên như lúc tạo."""
    r = _round(rid)
    if not (can(user, "lesson_all") or _can_create(user) and r["created_by"] == user["username"]):
        raise HTTPException(403, "Chỉ người tạo đợt hoặc người quản lý kinh nghiệm toàn công ty được sửa")
    if "title" in body:
        r["title"] = _title(body)
    if "note" in body:
        r["note"] = _note(body)
    if "deadline" in body and body["deadline"] != r["deadline"]:
        r["deadline"] = _deadline(body)
    if "closed" in body:
        r["closed"] = (r["closed"] or _now()) if body["closed"] else None
    with db.cursor() as con:
        con.execute("UPDATE ls_rounds SET title=?, note=?, deadline=?, closed=? WHERE id=?", (r["title"], r["note"], r["deadline"], r["closed"], rid))
    return {"ok": True}


@router.get("/summary")
def summary(show: str = "", dept: str = "", user=Depends(current_user)):
    r = collect(show, dept, user)
    return {**r, "posts": r["posts"][:MAX_ROWS]}


def collect(show, dept, user):
    """Tổng hợp trong phạm vi được xem. show: '' = tất cả, 'free' = tự nguyện, 'improve' = góp ý cải tiến, hoặc số của một đợt."""
    scope, adm, me = _scope(user), _admin_tpls(user), user["username"]
    if scope == set() and not adm:
        raise HTTPException(403, "Bạn chưa được phân quyền xem tổng hợp")
    dept = dept.strip().upper()
    if show not in ("", "free", "improve") and not show.isdecimal():
        raise HTTPException(400, "Bộ lọc không hợp lệ")
    mem = [m for m in db.rows("""SELECT m.*, (SELECT MIN(at) FROM ls_posts p WHERE p.round_id=m.round_id AND p.username=m.username) sent_at,
                                 (SELECT COUNT(*) FROM ls_posts p WHERE p.round_id=m.round_id AND p.username=m.username) posts
                                 FROM ls_members m ORDER BY m.name""") if _in_scope(scope, m["dept"])]
    by = {}
    for m in mem:
        by.setdefault(m["round_id"], []).append(m)
    today, rounds = workflow._now().date().isoformat(), []
    for r in db.rows("SELECT * FROM ls_rounds ORDER BY closed IS NOT NULL, id DESC"):
        own = scope != set() and r["created_by"] == me
        if scope is None or own or r["id"] in by:
            ms = [m for m in by.get(r["id"], []) if not dept or m["dept"] == dept]
            rounds.append({**{k: r[k] for k in ("id", "title", "note", "event_name", "deadline", "closed")}, "total": len(ms),
                           "sent": sum(1 for m in ms if m["posts"]), "edit": scope is None or own, "over": not r["closed"] and today > r["deadline"]})
    cur, members = None, []
    if show.isdecimal():
        cur = next((r for r in rounds if r["id"] == int(show)), None)
        if not cur:
            raise HTTPException(404, "Không tìm thấy đợt góp kinh nghiệm")
        live = {p["username"] for p in workflow.people()}
        members = [{"username": m["username"], "name": m["name"], "dept": m["dept"], "sent_at": m["sent_at"], "posts": m["posts"],
                    "late": _late(m["sent_at"], cur["deadline"]), "off": m["username"] not in live}
                   for m in by.get(cur["id"], []) if not dept or m["dept"] == dept]
    q, a = " WHERE 1=1", []
    if show:
        q += {"free": " AND p.kind='lesson' AND p.round_id IS NULL", "improve": " AND p.kind='improve'"}.get(show, " AND p.round_id=?")
        a += [int(show)] if show.isdecimal() else []
    if dept:
        q, a = q + " AND p.dept=?", a + [dept]
    rows = [p for p in db.rows(POST_SQL + q + " ORDER BY p.id DESC", a)
            if can_manage_post(user, p, scope, adm)]
    # phòng để lọc: chỉ những phòng có trong phần được xem
    depts = sorted(scope) if scope else sorted({p["dept"] for p in workflow.people()} | {m["dept"] for m in mem} - {""}) if scope is None else \
        sorted({p["dept"] for p in rows if p["dept"]})
    posts = _posts(rows)
    done = {r["post_id"]: r["n"] for r in db.rows("SELECT post_id, (SELECT COUNT(*) FROM ls_ideas i WHERE i.post_id=a.post_id) n FROM ls_ai a WHERE status='done'")}
    for p in posts:
        p["ideas"] = done.get(p["id"])               # số ý LB AI đã tách; None = chưa phân tích
    return {"rounds": rounds, "round": cur, "members": members, "posts": posts, "total": len(rows),
            "depts": [d for d in depts if d], "improve_only": scope == set()}
