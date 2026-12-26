"""Bài Học (tab trong trang Quy trình; tên cũ: Kinh nghiệm, Đúc rút).

  - Đợt góp bài học (ls_rounds): người có quyền tạo, chọn phòng / người tham gia, hạn gửi, có thể gắn với một sự kiện.
    Danh sách người tham gia chốt lúc tạo (ls_members) để biết ai đã gửi / chưa gửi.
  - Bài gửi (ls_posts): "lesson" = gửi theo đợt hoặc tự nguyện (round_id trống); "improve" = góp ý cải tiến từ một phiếu,
    gắn phiếu, quy trình, phiên bản và ID bước (không đổi khi bước đổi thứ tự — xem workflow.fill_step_ids).

    Bài theo ba nhóm ý lưu thêm `parts` (xem app/lessons_form.py); bài cũ chỉ có `body`.
  - Nháp (ls_drafts): mỗi người một nháp cho mỗi đợt và một nháp ngoài đợt, chỉ chính người viết đọc được. `rev` đổi sau mỗi lần lưu:
    lưu hoặc gửi bằng rev cũ thì máy chủ không ghi đè mà trả bản đang có (conflict) để người viết chọn.
  - Liên kết (cột `link`, app/lessons_link.py): bài liên quan quy trình / bước, sự kiện, công việc chung nào; không bắt buộc.

Bài gửi giữ nguyên văn: không có API sửa, không cắt bớt chữ; chỉ bài đã bị từ chối mới xoá được (app/lessons_trash.py). Gửi trùng (cùng người, cùng chỗ, cùng nội dung) chỉ giữ một bài.
Góp ý chỉ được lưu lại; không tự đưa vào hướng dẫn của bước. Không dùng chung với events.lessons (bài học chung của sự kiện).

Quyền (kiểm ở máy chủ), xem và thao tác tách riêng; ai cũng gửi được bài và xem được bài của mình:
  - Xem bài (_scope): lesson_view_team / _dept / _all.      - Xét từng ý (_rev_scope): lesson_review, trong phạm vi được xem.
  - Tạo đợt (_round_scope): lesson_round_dept / _all; người tạo thấy ai đã gửi, không vì thế mà đọc được bài.
  - Trọn gói cả ba (có từ trước): lesson_manage = phòng mình, lesson_all = mọi phòng.
Người quản trị một quy trình xem và xét góp ý của quy trình đó.
"""
import hashlib
import json
import re
import secrets
import unicodedata
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import backup, db, lessons_form, lessons_link, live, workflow
from .main_auth import can, current_user

router = APIRouter(prefix="/api/wf/lessons")

MAX_LEN = 10000          # quá dài thì báo lỗi, không tự cắt (giữ nguyên văn)
MAX_ROWS = 300


def _now():
    return workflow._iso(workflow._now())


def save_soon():
    """Hẹn sao lưu cho các API dùng PUT; đã hẹn rồi thì thôi, để nhiều người cùng bấm vẫn sao lưu đúng nhịp."""
    if not (backup._timer[0] and backup._timer[0].is_alive()):
        backup.save()


def _dept(user):
    return (user.get("dept") or "").strip().upper()


def _by_dept(user, *perms):
    return {_dept(user)} if _dept(user) and any(can(user, p) for p in perms) else set()


def _scope(user):
    """Phạm vi được XEM bài gửi: None = mọi phòng, tập rỗng = không có. Phần tử là mã phòng, hoặc "@tài khoản" (team; chưa xếp team thì rỗng)."""
    if can(user, "lesson_all") or can(user, "lesson_view_all"):
        return None
    out = _by_dept(user, "lesson_manage", "lesson_view_dept")
    return out | {"@" + u for u in workflow.team_users(user)} if can(user, "lesson_view_team") else out


def _rev_scope(user):
    """Phạm vi được XÉT bài (không bao giờ rộng hơn phạm vi xem)."""
    if can(user, "lesson_all"):
        return None
    return _scope(user) if can(user, "lesson_review") else _by_dept(user, "lesson_manage")


def _round_scope(user):
    """Phạm vi được mời vào đợt do mình tạo."""
    if can(user, "lesson_all") or can(user, "lesson_round_all"):
        return None
    return _by_dept(user, "lesson_manage", "lesson_round_dept")


def _can_create(user):
    return _round_scope(user) != set()


def _in_scope(scope, dept, username=None):
    return scope is None or bool(dept) and dept in scope or "@" + str(username) in scope


def _admin_tpls(user):
    """Quy trình mà người này là quản trị (xem được góp ý của quy trình đó)."""
    return {t["code"] for t in db.rows("SELECT * FROM wf_templates") if workflow.is_admin(user, workflow._tpl_row(t))}


def can_manage_post(user, p, scope=..., adm=None):
    """Đọc được bài này (scope = _scope) hoặc xét được bài này (scope = _rev_scope): đúng phạm vi, hoặc quản trị quy trình của góp ý.
    (Bài của chính mình không tính là quản lý.)"""
    scope = _scope(user) if scope is ... else scope
    return _in_scope(scope, p["dept"], p["username"]) or \
        p["kind"] == "improve" and p["tpl"] in (_admin_tpls(user) if adm is None else adm)


def _text(body):
    """Nội dung bài gửi, giữ đúng nguyên văn người viết."""
    v = body.get("body")
    if not isinstance(v, str) or not v.strip():
        raise HTTPException(400, "Nhập nội dung")
    if len(v) > MAX_LEN:
        raise HTTPException(400, f"Nội dung dài quá {MAX_LEN} ký tự — chia thành nhiều bài")
    return v


def _insert(user, kind, text, scope_key, draft=None, mark="", **kw):
    """Lưu bài. Trùng (cùng người, cùng đợt / bước, cùng nội dung) thì trả lại bài đã có — chặn ở chỉ mục UNIQUE nên bấm hai lần
    liền nhau cũng chỉ ra một bài. draft = (khoá, rev): bài viết từ nháp; gửi xong thì xoá đúng nháp đó trong cùng giao dịch,
    nháp đã đổi ở nơi khác thì không gửi mà báo lại. mark: phần ngoài nội dung cũng tính khi so trùng (liên kết)."""
    h = hashlib.sha256(" ".join(unicodedata.normalize("NFC", text).split()).encode() + mark.encode()).hexdigest()
    row = {"kind": kind, "username": user["username"], "name": user.get("display_name") or user["username"], "dept": _dept(user),
           "at": _now(), "body": text, "scope_key": scope_key, "hash": h, **kw}
    find = "SELECT id FROM ls_posts WHERE username=? AND scope_key=? AND hash=?", (user["username"], scope_key, h)
    with db.cursor() as con:
        if draft:
            con.execute("BEGIN IMMEDIATE")                       # so rev của nháp và ghi bài phải liền một mạch
            cur = con.execute("SELECT * FROM ls_drafts WHERE username=? AND key=?", (user["username"], draft[0])).fetchone()
            if not con.execute(*find).fetchone() and (cur["rev"] if cur else "") != draft[1]:
                return {"ok": False, "conflict": True, "draft": _draft_out(cur)}
        cur = con.execute(f"INSERT OR IGNORE INTO ls_posts({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
        dup = cur.rowcount == 0
        pid = con.execute(*find).fetchone()["id"]
        if not dup and kw.get("parts"):
            lessons_form.add_ideas(con, pid, json.loads(kw["parts"]))
        if draft:
            con.execute("DELETE FROM ls_drafts WHERE username=? AND key=? AND rev=?", (user["username"], *draft))
    return {"ok": True, "id": pid, "dup": dup}


# ---------------------------------------------------------------------------
# Nháp
# ---------------------------------------------------------------------------
def _draft_key(rid):
    return f"round:{rid}" if rid else "free"


def _draft_out(d):
    return {"rev": d["rev"], "at": d["at"], "round_id": d["round_id"], **json.loads(d["data"])} if d else None


def _member(rid, user):
    r = _round(rid)
    if not db.one("SELECT 1 FROM ls_members WHERE round_id=? AND username=?", (r["id"], user["username"])):
        raise HTTPException(403, "Bạn không có trong danh sách tham gia đợt này")
    return r


def _draft_sent(body):
    """Nháp mà bài này được viết từ đó: {"round_id", "rev"}; không gửi kèm = bài không có nháp."""
    d = body.get("draft")
    if not isinstance(d, dict):
        return None
    rid = d.get("round_id")
    return _draft_key(int(rid) if str(rid or "").isdecimal() else None), str(d.get("rev") or "")


def _round(rid):
    r = db.one("SELECT * FROM ls_rounds WHERE id=?", (rid,)) if isinstance(rid, (int, str)) else None
    if not r:
        raise HTTPException(404, "Không tìm thấy đợt góp bài học")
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


def _due(deadline):
    """Hạn gửi tới phút (YYYY-MM-DDTHH:MM). Đợt cũ chỉ có ngày: tính tới hết ngày đó."""
    return deadline if len(deadline or "") > 10 else f"{deadline}T23:59"


def _due_text(deadline):
    d = datetime.fromisoformat(_due(deadline))
    return f"{d:%H:%M} ngày {d:%d/%m/%Y}"


def _past(at, deadline):
    """Lúc at đã qua hạn chưa; đúng phút của hạn vẫn là còn hạn."""
    return bool(at and deadline) and at[:16] > _due(deadline)


def _deadline(body):
    """Hạn gửi: ngày kèm giờ; chỉ có ngày thì tính tới hết ngày."""
    raw = str(body.get("deadline") or "")
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", raw):
            if datetime.fromisoformat(raw) <= workflow._now():
                raise HTTPException(400, "Hạn gửi phải sau thời điểm hiện tại")
            return raw
        d = date.fromisoformat(raw)
    except ValueError:
        raise HTTPException(400, "Chọn ngày và giờ hạn gửi")
    if d < workflow._now().date():
        raise HTTPException(400, "Hạn gửi phải từ hôm nay trở đi")
    return d.isoformat()


def _posts(rows, tpls=None, user=None):
    """Bài gửi để hiển thị; góp ý kèm vị trí hiện nay của bước (tìm theo ID bước trong phiên bản mới nhất).
    user = người đang xem, để che tên quy trình / sự kiện liên kết mà họ không có quyền (không truyền = che hết)."""
    tpls = tpls if tpls is not None else {t["code"]: workflow._tpl_row(t) for t in db.rows("SELECT * FROM wf_templates")}
    out, see = [], lessons_link.Viewer(user, tpls)
    for p in rows:
        x = {k: p[k] for k in ("id", "kind", "username", "name", "dept", "at", "body", "round_id")}
        x["round_title"], x["late"] = p.get("round_title"), _past(p["at"], p.get("deadline"))
        x["parts"] = lessons_form.load(p.get("parts"))              # các ý theo nhóm; None = bài cũ, đọc theo body
        x["link"], x["named"] = see.link(lessons_form.load(p.get("link")), p.get("event_id")), bool(p.get("named"))
        if p["kind"] == "improve":
            tp = tpls.get(p["tpl"]) or {}
            now = next((i for i, s in enumerate(tp.get("steps") or []) if s.get("id") == p["step_id"]), None)
            x.update({k: p[k] for k in ("ticket_id", "ticket_code", "tpl", "tver", "step_id", "step_no", "step_name")},
                     tpl_name=tp.get("name") or p["tpl"], step_now=now, ver_now=tp.get("ver"))
        out.append(x)
    return out


POST_SQL = "SELECT p.*, r.title round_title, r.deadline, r.event_id, r.event_name FROM ls_posts p LEFT JOIN ls_rounds r ON r.id=p.round_id"


def refs(see, p, cur=None):
    """Quy trình và sự kiện của một bài (thêm cur = quy trình đang gắn của một ý) mà người xem được biết tên: ({mã: tên}, {id: tên}).
    Dùng cho bộ lọc; phần bị che không có ở đây nên không dò ra được qua bộ lọc."""
    link = see.link(lessons_form.load(p.get("link")), p.get("event_id")) or {}
    tp = {x["tpl"]: x["name"] for x in link.get("procs") or [] if not x.get("hidden")}
    ev = {e["id"]: e["name"] for e in [link.get("event") or {"hidden": True}] if not e.get("hidden")}
    for c in {cur, p["tpl"] if p["kind"] == "improve" else None, *tp} - {None}:
        if c in see.tpls and see.tpl(c):
            tp[c] = see.tpls[c]["name"]
    if p.get("event_id"):
        ev[p["event_id"]] = p["event_name"]
    return tp, ev


def _opts(d):
    return [{"code": str(k), "name": v} for k, v in sorted(d.items(), key=lambda kv: str(kv[1]).casefold())]


# ---------------------------------------------------------------------------
# Của tôi
# ---------------------------------------------------------------------------
def asks(username):
    """Số ý đang chờ chính người này bổ sung."""
    return db.one("SELECT COUNT(*) n FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id WHERE i.state='ask' AND p.username=?", (username,))["n"]


def pending(username):
    """Số đợt đang mở mà người này chưa gửi bài nào."""
    return db.one("""SELECT COUNT(*) n FROM ls_members m JOIN ls_rounds r ON r.id=m.round_id WHERE m.username=? AND r.closed IS NULL
                     AND NOT EXISTS(SELECT 1 FROM ls_posts p WHERE p.round_id=r.id AND p.username=m.username)""", (username,))["n"]


def _my_rounds(me, extra="", order="r.closed IS NOT NULL, r.deadline, r.id"):
    """Các đợt người này được mời, kèm số bài họ đã gửi. over = quá hạn mà chưa gửi (vẫn gửi được cho tới khi đợt đóng)."""
    now = _now()
    rounds = db.rows(f"""SELECT * FROM (SELECT r.id, r.title, r.note, r.event_name, r.deadline, r.closed,
                         (SELECT COUNT(*) FROM ls_posts p WHERE p.round_id=r.id AND p.username=m.username) sent
                         FROM ls_members m JOIN ls_rounds r ON r.id=m.round_id WHERE m.username=?) r {extra} ORDER BY {order}""", (me,))
    for r in rounds:
        r["over"] = not r["closed"] and not r["sent"] and _past(now, r["deadline"])
    return rounds


@router.get("/todo")
def todo(user=Depends(current_user)):
    """Đợt đang mở mà người hỏi được mời và chưa gửi, hạn gần nhất trước (thẻ Cần gửi bài học ở Tổng quan). Không tính bài tự do."""
    return {"items": _my_rounds(user["username"], "WHERE r.closed IS NULL AND r.sent=0", "r.deadline, r.id")}


@router.get("")
def mine(user=Depends(current_user)):
    from . import lessons_report, lessons_review     # hai mô-đun này dùng lại lessons nên nạp ở đây
    me = user["username"]
    rounds = _my_rounds(me)
    scope, create, (badge, n_posts, n_ba) = _scope(user), _can_create(user), lessons_review.work(user)
    read = scope != set() or bool(_admin_tpls(user))
    events = db.rows("SELECT id, name, date FROM events ORDER BY COALESCE(NULLIF(date,''),'9999') DESC, id DESC LIMIT 100") \
        if create and "events" in (user.get("pages") or []) else []
    drafts = [_draft_out(d) for d in db.rows("SELECT * FROM ls_drafts WHERE username=? ORDER BY at DESC", (me,))]
    ask = db.rows("""SELECT i.id, i.no, i.quote, i.post_id, (SELECT body FROM ls_replies r WHERE r.idea_id=i.id AND r.kind='ask' ORDER BY r.id DESC LIMIT 1) ask
                     FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id WHERE i.state='ask' AND p.username=? ORDER BY i.id""", (me,))
    return {"rounds": rounds, "drafts": drafts, "asks": ask, "stats": lessons_report.stats(me), "posts": _posts(db.rows(POST_SQL + " WHERE p.username=? ORDER BY p.id DESC LIMIT ?", (me, MAX_ROWS)), user=user),
            "can": {"create": create, "all": _round_scope(user) is None, "summary": create or read, "dept": _dept(user), "queue": read or badge is not None,
                    "review": badge,             # số ý chờ người này duyệt; None = không có quyền duyệt
                    "posts": n_posts, "ba": n_ba},          # số bài còn ý chờ người này xét; số việc BA chờ người này (None = không có mục Đề nghị quy trình)
            "track": True,                                            # máy chủ có GET /mine/{bài}: giao diện hiện nút Xem bài
            "people": [{k: p[k] for k in ("username", "name", "dept")} for p in workflow.people()] if create else [],     # chọn người tham gia đợt
            "events": events}


@router.get("/draft")
def draft_get(round_id: int = 0, user=Depends(current_user)):
    """Nháp của chính người hỏi cho một đợt (0 = ngoài đợt)."""
    if round_id:
        _member(round_id, user)
    return {"draft": _draft_out(db.one("SELECT * FROM ls_drafts WHERE username=? AND key=?", (user["username"], _draft_key(round_id))))}


@router.get("/links")
def links(round_id: int = 0, user=Depends(current_user)):
    """Quy trình và bước, sự kiện, phòng ban mà người hỏi được chọn cho bài; kèm phần điền sẵn khi viết từ một đợt."""
    return lessons_link.options(user, _member(round_id, user) if round_id else None)


@router.put("/draft")
def draft_save(body: dict, user=Depends(current_user)):
    """Lưu nháp. rev = bản người viết đang mở ("" = chưa có nháp). Khác bản trên máy chủ thì không ghi, trả bản đang có để chọn.
    Hết chữ và hết liên kết thì bỏ nháp. Dùng PUT để mỗi lần tự lưu không báo "có thay đổi" cho mọi người đang mở trang Quy trình (app/live.py)."""
    rid = body.get("round_id") or None
    if rid:
        rid = _member(rid, user)["id"]                        # đợt vừa đóng vẫn lưu được nháp, để không mất phần đang viết
    data = {"ideas": lessons_form.ideas(body.get("ideas"), MAX_LEN), "link": lessons_link.shape(body.get("link")) or {}, "named": body.get("named") is True}
    me, key, old, rev, at = user["username"], _draft_key(rid), str(body.get("rev") or ""), secrets.token_hex(8), _now()
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        cur = con.execute("SELECT * FROM ls_drafts WHERE username=? AND key=?", (me, key)).fetchone()
        if (cur["rev"] if cur else "") != old:
            return {"ok": False, "conflict": True, "draft": _draft_out(cur)}
        if not lessons_form.filled(data["ideas"]) and not data["link"]:
            rev = ""
            con.execute("DELETE FROM ls_drafts WHERE username=? AND key=?", (me, key))
        else:
            con.execute("INSERT OR REPLACE INTO ls_drafts(username,key,round_id,rev,data,at) VALUES(?,?,?,?,?,?)",
                        (me, key, rid, rev, json.dumps(data, ensure_ascii=False), at))
    save_soon()
    return {"ok": True, "rev": rev, "at": at}


@router.post("")
def send(body: dict, user=Depends(current_user)):
    """Gửi bài theo đợt (round_id) hoặc tự nguyện (không có round_id). Chỉ nội dung là bắt buộc; người gửi, phòng, giờ lấy từ hệ thống.
    Nội dung: `ideas` (ý theo nhóm, cần ít nhất một ý) hoặc `body` (chữ thường, như trước).
    `link`: bài liên quan đến đâu (app/lessons_link.py), không bắt buộc. `named`: cho hiện tên ở Thư viện khi ý được ghi nhận."""
    kw, rid = {"draft": _draft_sent(body), "named": int(body.get("named") is True)}, body.get("round_id")
    if "ideas" in body:
        parts = lessons_form.filled(lessons_form.ideas(body["ideas"], MAX_LEN))
        if not parts:
            raise HTTPException(400, "Viết ít nhất một ý rồi gửi")
        text, kw["parts"] = lessons_form.compose(parts), json.dumps(parts, ensure_ascii=False)
    else:
        text = _text(body)
    link = lessons_link.resolve(user, body.get("link"))
    if link:
        kw["link"], kw["mark"] = json.dumps(link, ensure_ascii=False), lessons_link.key(link)
    if rid in (None, ""):
        return _insert(user, "lesson", text, "free", **kw)
    r = _member(rid, user)
    if r["closed"]:
        raise HTTPException(400, "Đợt này đã đóng — bạn vẫn gửi được bài ngoài đợt")
    return _insert(user, "lesson", text, f"round:{r['id']}", round_id=r["id"], **kw)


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
# Đợt góp bài học (người có quyền)
# ---------------------------------------------------------------------------
@router.post("/rounds")
def create_round(body: dict, request: Request, user=Depends(current_user)):
    scope = _round_scope(user)
    if scope == set():
        raise HTTPException(403, "Bạn chưa được phân quyền tạo đợt góp bài học")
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
    workflow.lesson_live(request, f"Mời bạn góp bài học: {title}. Hạn gửi {_due_text(deadline)}", [p["username"] for p in who if p["username"] != user["username"]])
    return {"ok": True, "id": rid, "members": len(who)}


@router.post("/rounds/{rid}")
def edit_round(rid: int, body: dict, request: Request, user=Depends(current_user)):
    """Sửa tên, gợi ý, hạn; đóng / mở lại đợt. Người tham gia giữ nguyên như lúc tạo. Đổi hạn hoặc mở lại thì báo người chưa gửi."""
    r = _round(rid)
    was = r["deadline"], r["closed"]
    if not (can(user, "lesson_all") or _can_create(user) and r["created_by"] == user["username"]):
        raise HTTPException(403, "Chỉ người tạo đợt hoặc người quản lý bài học toàn công ty được sửa")
    if "title" in body:
        r["title"] = _title(body)
    if "note" in body:
        r["note"] = _note(body)
    if "deadline" in body and _due(str(body["deadline"] or "")) != _due(r["deadline"]):
        r["deadline"] = _deadline(body)
    if "closed" in body:
        r["closed"] = (r["closed"] or _now()) if body["closed"] else None
    with db.cursor() as con:
        con.execute("UPDATE ls_rounds SET title=?, note=?, deadline=?, closed=? WHERE id=?", (r["title"], r["note"], r["deadline"], r["closed"], rid))
    if not r["closed"] and (r["deadline"], r["closed"]) != was:
        with db.cursor() as con:
            con.execute("UPDATE ls_rounds SET pinged=? WHERE id=?", (_now(), rid))
        workflow.lesson_live(request, f"Đợt góp bài học “{r['title']}” {'mở lại' if was[1] else 'đổi hạn'}: hạn gửi {_due_text(r['deadline'])}",
                             [u for u in _unsent(rid) if u != user["username"]])
    return {"ok": True}


def _unsent(rid):
    return [m["username"] for m in db.rows("""SELECT username FROM ls_members m WHERE round_id=?
                AND NOT EXISTS(SELECT 1 FROM ls_posts p WHERE p.round_id=m.round_id AND p.username=m.username) ORDER BY username""", (rid,))]


def remind(now=None):
    """Nhắc trước hạn 1 ngày, chỉ người chưa gửi, mỗi hạn một lần (reminded = hạn đã nhắc; đổi hạn thì nhắc theo hạn mới). Gọi định kỳ từ app/push.py.
    Chỉ nhắc từ 8h tới 20h, và cách lần báo tạo đợt / đổi hạn gần nhất ít nhất 12 tiếng để không báo dồn. Trả số người đã nhắc."""
    now, n, did = now or workflow._now(), 0, False
    if not 8 <= now.hour < 20:
        return 0
    live_ = {p["username"] for p in workflow.people()}
    for r in db.rows("SELECT * FROM ls_rounds WHERE closed IS NULL AND deadline IS NOT NULL AND COALESCE(reminded,'')<>deadline ORDER BY id"):
        due = datetime.fromisoformat(_due(r["deadline"]))
        if now >= due or now.date() < due.date() - timedelta(days=1) or now - datetime.fromisoformat(r["pinged"] or r["created"]) < timedelta(hours=12):
            continue
        with db.cursor() as con:                      # đánh dấu trước, có sao lưu: khởi động lại không nhắc lần nữa
            did = con.execute("UPDATE ls_rounds SET reminded=deadline WHERE id=?", (r["id"],)).rowcount > 0
        left = [u for u in _unsent(r["id"]) if u in live_]
        if left:
            live.emit("ls", text=f"Bạn chưa góp bài học: {r['title']}. Hạn gửi {_due_text(r['deadline'])}", notify=left)
            n += len(left)
    if did:
        backup.save()
    return n


@router.get("/summary")
def summary(show: str = "", dept: str = "", tpl: str = "", event: str = "", state: str = "", xet: str = "", user=Depends(current_user)):
    """xet: 'todo' = bài chưa xét xong (gồm bài đang chờ người gửi trả lời), 'ok' = đã duyệt hoặc đã đọc, 'no' = từ chối. `views` đếm bài của từng
    mục sau các bộ lọc khác; bài vừa có ý được duyệt vừa có ý bị từ chối thì nằm ở cả 'ok' và 'no'.
    Với 'ok', `groups` gộp ý của mọi bài theo sự kiện, không có sự kiện thì theo đợt. Với 'no', `refused` là các ý bị từ chối theo từng bài,
    `trash` là bài đã xoá còn khôi phục được (chỉ người được xoá). 'done' = 'ok', cho trang mở từ bản CRM trước."""
    xet = "ok" if xet == "done" else xet
    if xet not in ("", "todo", "ok", "no"):
        raise HTTPException(400, "Bộ lọc không hợp lệ")
    r = collect(show, dept, user, tpl, event, state, xet)
    L = [p for p in r["posts"] if not xet or xet in p["tabs"]]
    return {**r, "posts": L[:MAX_ROWS], "total": len(L), "views": {"": len(r["posts"]), **{k: sum(k in p["tabs"] for p in r["posts"]) for k in ("todo", "ok", "no")}}}


def _where(see, p):
    """Bài thuộc sự kiện nào, không có thì đợt nào: (khoá, tên). Tên sự kiện chỉ khi người xem được biết."""
    from . import lessons_share
    eid, ev = lessons_share.event_id(p), refs(see, p)[1]
    return (f"e{eid}", ev[eid]) if eid in ev else (f"r{p['round_id']}", p["round_title"] or "Đợt góp bài học") if p["round_id"] else ("", "")


def _groups(rows, hits, see):
    """Mục Đã duyệt: ý của các bài đã xét, gộp theo sự kiện / đợt, không gồm ý bị từ chối. Ý trùng nhập vào ý gốc cùng nhóm.
    rows: bài, mới nhất trước; hits: {số bài: [(trạng thái, ý)]}. label chỉ có khi ý chưa phải là ý được duyệt (trùng ý ở nhóm khác…)."""
    from . import lessons_review, lessons_share
    out, into = {}, {r["idea_id"]: r["into_id"] for r in db.rows("SELECT * FROM ls_merges")}
    for p in rows:
        key, name = _where(see, p)
        g = out.setdefault(key, {"key": key, "name": name or "Khác", "who": set(), "ideas": []})
        g["who"].add(p["username"])
        base = {"post_id": p["id"], "who": {p["username"]: p["name"]}}
        for b, r in hits[p["id"]]:
            if r["refused"]:
                continue
            ok = b in lessons_share.KEPT or b == "stale"
            g["ideas"].append({**base, "who": dict(base["who"]), "id": r["id"], "grp": r["grp"] or "", "text": r["quote"], "dup": into.get(r["id"]) if b == "dup" else None,
                               "label": None if ok or r["grp"] in ("good", "bad") else lessons_review.STATES[b]})
        if not hits[p["id"]]:                    # bài không có ý cụ thể vẫn phải thấy
            g["ideas"].append({**base, "id": 0, "grp": "", "text": p["body"], "dup": None, "label": None})
    for g in out.values():
        by = {x["id"]: x for x in g["ideas"]}
        for x in g["ideas"]:
            if x["dup"] in by:
                by[x["dup"]]["who"].update(x["who"])
        g["people"] = len(g.pop("who"))
        g["ideas"] = [{**{k: x[k] for k in ("id", "post_id", "grp", "text", "label")}, "by": list(x["who"].values())} for x in g["ideas"] if x["dup"] not in by]
    return sorted(out.values(), key=lambda g: g["key"] == "")      # nhóm Khác nằm cuối


def collect(show, dept, user, tpl="", event="", state="", tab=""):
    """Tổng hợp trong phạm vi được xem. show: '' = tất cả, 'free' = tự nguyện, 'improve' = góp ý cải tiến, hoặc số của một đợt.
    tpl / event / state lọc thêm bài và ý: `total` đếm BÀI, `ideas_n` đếm Ý, mỗi bài và mỗi ý tính một lần dù gắn nhiều quy trình."""
    from . import lessons_review, lessons_trash     # hai mô-đun này dùng lại lessons nên nạp ở đây
    if state and state != "none" and state not in lessons_review.STATES:
        raise HTTPException(400, "Bộ lọc không hợp lệ")
    scope, adm, me, rsc = _scope(user), _admin_tpls(user), user["username"], _round_scope(user)
    if scope == set() and not adm and rsc == set():
        raise HTTPException(403, "Bạn chưa được phân quyền xem tổng hợp")
    dept = dept.strip().upper()
    if show not in ("", "free", "improve") and not show.isdecimal():
        raise HTTPException(400, "Bộ lọc không hợp lệ")
    made = {r["id"] for r in db.rows("SELECT id FROM ls_rounds WHERE created_by=?", (me,))} if rsc != set() else set()
    # đợt mình tạo: thấy tiến độ gửi của người mình mời được, kể cả khi không được đọc bài
    mem = [m for m in db.rows("""SELECT m.*, (SELECT MIN(at) FROM ls_posts p WHERE p.round_id=m.round_id AND p.username=m.username) sent_at,
                                 (SELECT COUNT(*) FROM ls_posts p WHERE p.round_id=m.round_id AND p.username=m.username) posts
                                 FROM ls_members m ORDER BY m.name""") if _in_scope(scope, m["dept"], m["username"]) or m["round_id"] in made and _in_scope(rsc, m["dept"])]
    by = {}
    for m in mem:
        by.setdefault(m["round_id"], []).append(m)
    now, rounds = _now(), []
    for r in db.rows("SELECT * FROM ls_rounds ORDER BY closed IS NOT NULL, id DESC"):
        own = r["id"] in made
        if scope is None or own or r["id"] in by:
            ms = [m for m in by.get(r["id"], []) if not dept or m["dept"] == dept]
            rounds.append({**{k: r[k] for k in ("id", "title", "note", "event_name", "deadline", "closed")}, "total": len(ms),
                           "sent": sum(1 for m in ms if m["posts"]), "edit": can(user, "lesson_all") or own, "over": not r["closed"] and _past(now, r["deadline"])})
    cur, members = None, []
    if show.isdecimal():
        cur = next((r for r in rounds if r["id"] == int(show)), None)
        if not cur:
            raise HTTPException(404, "Không tìm thấy đợt góp bài học")
        live = {p["username"] for p in workflow.people()}
        members = [{"username": m["username"], "name": m["name"], "dept": m["dept"], "sent_at": m["sent_at"], "posts": m["posts"],
                    "late": _past(m["sent_at"], cur["deadline"]), "off": m["username"] not in live}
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
    depts = sorted({p["dept"] for p in workflow.people()} | {m["dept"] for m in mem} - {""}) if scope is None else \
        sorted({d for d in scope if d[0] != "@"} | {x["dept"] for x in (*rows, *mem) if x["dept"]})
    tpls = lessons_review._all_tpls()
    see, idx = lessons_link.Viewer(user, tpls), lessons_review.index(tpls)
    seen_t, seen_e, keep, n_ideas, cnt, got, hits = {}, {}, [], {}, {}, [], {}
    for p in rows:
        t0, ev = refs(see, p)
        mine_ = [(b, refs(see, p, c)[0], r) for r, b, c in idx.get(p["id"], [])]
        seen_e.update(ev)
        for t in (t0, *(t for _, t, _ in mine_)):
            seen_t.update(t)
        hit = [(b, r) for b, t, r in mine_ if (not tpl or tpl in t) and (not state or b == state)]
        L = [b for b, _ in hit]
        if event and event not in {str(k) for k in ev} or not L and (tpl and tpl not in t0 or state == "none" and mine_ or state not in ("", "none")):
            continue
        keep.append(p)
        hits[p["id"]] = hit
        got += [r for _, r in hit]
        n_ideas[p["id"]] = {b: L.count(b) for b in lessons_review.STATES if b in L}
        for b in L:
            cnt[b] = cnt.get(b, 0) + 1
    rows = keep
    posts, seen = _posts(rows, tpls, user), lessons_review.told()
    done = {r["post_id"]: r["n"] for r in db.rows("SELECT post_id, (SELECT COUNT(*) FROM ls_ideas i WHERE i.post_id=a.post_id) n FROM ls_ai a WHERE status='done'")}
    for p in posts:
        p["ideas"] = len(idx[p["id"]]) if p["id"] in idx else done.get(p["id"])       # số ý của bài; None = bài cũ chưa tách thành ý
        p["states"] = n_ideas[p["id"]]               # số ý theo trạng thái, chỉ tính ý khớp bộ lọc
        B = [b for _, b, _ in idx.get(p["id"], [])]
        p["left"], p["asks"] = B.count("pending"), B.count("ask")
        p["unread"] = lessons_review.unread(B, p["id"], seen)
        p["todo"] = p["ideas"] is None or p["left"] > 0 or p["unread"]
        must, hit = [r for r, b, _ in idx.get(p["id"], []) if b != "read"], [r["refused"] for _, r in hits[p["id"]]]
        p["no"], p["ok"] = bool(must) and all(r["refused"] for r in must), any(not r["refused"] for r in must)
        p["tabs"] = ["todo"] if p["todo"] or p["asks"] else ["no"] if p["no"] else [k for k, on in (("ok", not all(hit) or not hit), ("no", any(hit))) if on]
    in_ = {p["id"] for p in posts if tab in p["tabs"]}
    shown = [p for p in rows if p["id"] in in_]
    whole = {p["id"] for p in posts if p["no"]}
    return {"rounds": rounds, "round": cur, "members": members, "posts": posts, "total": len(rows), "ideas_n": sum(cnt.values()), "res": lessons_review.results(tpls, got),
            "states": [{"key": k, "name": n, "n": cnt.get(k, 0)} for k, n in lessons_review.STATES.items()], "tpls": _opts(seen_t), "events": _opts(seen_e),
            "depts": [d for d in depts if d], "improve_only": scope == set() and rsc == set(),
            "groups": _groups(shown, hits, see) if tab == "ok" else None,
            "refused": lessons_trash.refused(user, shown[:MAX_ROWS], hits, see, tpls, whole) if tab == "no" else None,
            "trash": lessons_trash.listing() if tab == "no" and lessons_trash.allowed(user) else [],
            "read": scope != set() or bool(adm)}          # False: chỉ tạo đợt, thấy tiến độ gửi nhưng không đọc bài
