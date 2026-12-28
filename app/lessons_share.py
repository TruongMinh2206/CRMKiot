"""Ý đã ghi nhận đi tiếp tới đâu: Thư viện cho cả công ty, bài học của sự kiện, và tin báo lại cho người góp.

  - Thư viện (ls_shares): câu chữ người xét đã xem lại, tách khỏi bài gốc. Chỉ hiện khi active = 1 VÀ ý đang ở trạng thái đã ghi nhận trở đi
    (LIVE), nên đưa ý về chờ xét hay không áp dụng là tự biến khỏi Thư viện. Ý ghi nhận từ trước khi có bảng này không tự hiện.
  - Thư viện không trả bài gốc, trạng thái xét, lý do nội bộ hay người xét. Tên người góp chỉ hiện khi chính họ chọn lúc gửi (ls_posts.named).
    Tên sự kiện chỉ hiện với người được xem sự kiện đó hoặc được mời vào đợt của nó, giống mọi chỗ khác của Bài Học.
  - Giải pháp của sự kiện (event_lessons, đánh dấu ở ls_to_event): không kèm tên người góp, gắn được vào một việc của sự kiện, và được gợi ý khi
    tạo sự kiện sau. Mỗi ý một lần; hoàn tác ghi nhận thì rút khỏi sự kiện. Đưa từ Bài Học cần quyền sửa sự kiện VÀ quyền xét bài;
    người điều phối cũng chốt được câu đang chia sẻ ở Thư viện ngay trong sự kiện (event_ideas.settle), chỉ cần quyền sửa sự kiện.
  - Hữu ích (ls_useful): mỗi người một lượt cho một ý, không tính cho ý của mình.
  - Báo người góp (ls_told): một tin khi cả bài đã xét xong, không báo từng ý; ghi lại số ý đã báo để hoàn tác rồi ghi nhận lại không báo lần nữa.
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, event_frames, events, lessons, lessons_form, lessons_link, workflow
from .main_auth import current_user

router = APIRouter(prefix="/api/wf/lessons")

LEN = 2000
LIVE = ("noted", "improve", "build", "done", "declined", "approved")          # đã được ghi nhận; ý gộp / trùng thì xem ở ý gốc
KEPT = (*LIVE, "merged")                                                       # đếm là "được ghi nhận" cho người góp


def _in(vals):
    return ",".join("?" * len(vals))


# ---------------------------------------------------------------------------
# Dùng trong lúc xét (app/lessons_review.py), trong giao dịch đang giữ khoá ghi
# ---------------------------------------------------------------------------
def put(con, iid, text, on, who, now):
    con.execute("INSERT OR REPLACE INTO ls_shares(idea_id,body,active,at,by) VALUES(?,?,?,?,?)", (iid, text, int(on), now, who))


def tell(con, request, post, who):
    """Cả bài đã xét xong và có thêm ý được ghi nhận: báo người góp một tin."""
    r = con.execute(f"SELECT SUM(i.state IN ('pending','ask') AND NOT ({lessons_form.READ})) cho, SUM(i.state IN ({_in(KEPT)})) nhan FROM ls_ideas i WHERE i.post_id=?", (*KEPT, post["id"])).fetchone()
    old = con.execute("SELECT n FROM ls_told WHERE post_id=?", (post["id"],)).fetchone()
    if r["cho"] or r["nhan"] <= (old["n"] if old else 0):
        return
    con.execute("INSERT OR REPLACE INTO ls_told(post_id,n,at) VALUES(?,?,?)", (post["id"], r["nhan"], lessons._now()))
    note_sender(request, post, who, f"Bài học bạn gửi đã được xem, {r['nhan']} ý được duyệt")


def note_sender(request, post, who, text):
    if post["username"] != who:
        workflow.lesson_live(request, text, [post["username"]])


# ---------------------------------------------------------------------------
# Đọc
# ---------------------------------------------------------------------------
def event_id(p):
    """Sự kiện của bài: người gửi chọn, không thì sự kiện của đợt. p lấy bằng lessons.POST_SQL."""
    v = lessons_form.load(p.get("link")) or {} if isinstance(p.get("link"), str) else {}
    return (v.get("event") or {}).get("id") or p.get("event_id")


def edits_events(user):
    return lessons_link._sees_events(user) and events._can_edit(user)


class Marks:
    """Phần chia sẻ và sự kiện của nhiều ý, cho người đang xét bài."""

    def __init__(self, user, ids, posts):
        q = lambda t: {r["idea_id"]: r for r in db.rows(f"SELECT * FROM {t} WHERE idea_id IN ({_in(ids)})", tuple(ids))} if ids else {}  # noqa: E731
        self.shares, self.sent, self.edit = q("ls_shares"), q("ls_to_event"), edits_events(user)
        self.eids = {k: event_id(p) for k, p in posts.items()}
        want = tuple({e for e in self.eids.values() if e})
        self.names = {e["id"]: e["name"] for e in db.rows(f"SELECT id, name FROM events WHERE id IN ({_in(want)})", want)} if want and self.edit else {}

    def add(self, x, idea, post, manage):
        live = idea["state"] in LIVE
        s, e, eid = self.shares.get(idea["id"]), self.sent.get(idea["id"]), self.eids.get(post["id"])
        x["share"] = {"on": bool(s["active"]), "text": s["body"]} if s and manage else None
        x["can_share"] = manage and live
        x["event"] = {"id": eid, "name": self.names.get(eid, ""), "text": e["body"] if e else None, "can": manage and live and not e and eid in self.names} if manage and (e or eid in self.names) else None


def _event(see, names, r):
    """Sự kiện của bài, chỉ khi người xem được biết tên."""
    eid = event_id(r)
    name = eid and (see.events is None or eid in see.events) and \
        (names.get(eid) or ((lessons_form.load(r["link"]) or {}).get("event") or {}).get("name") or r["event_name"])
    return {"id": eid, "name": name} if name else None


def rejected(user, ac):
    """Các ý bị từ chối, chỉ trong những bài người này được giao xem. None = không phải người quản lý bài (giao diện không có mục này).
    Lý do là ghi chú nội bộ nên chỉ kèm cho người xét được bài."""
    from . import lessons_review
    if ac.scope == set() and not ac.own:
        return None
    rows = [r for r in db.rows("""SELECT i.id iid, i.quote, i.grp, i.tpl itpl, v.tpl vtpl, v.reason, v.at vat, p.*, r.event_id, r.event_name FROM ls_ideas i
                                 JOIN ls_posts p ON p.id=i.post_id LEFT JOIN ls_reviews v ON v.idea_id=i.id LEFT JOIN ls_rounds r ON r.id=p.round_id
                                 WHERE i.state='rejected' ORDER BY v.at DESC, i.id DESC""") if ac.source(r)]
    see, names = lessons_link.Viewer(user, ac.tpls), {e["id"]: e["name"] for e in db.rows("SELECT id, name FROM events")} if rows else {}
    out = []
    for r in rows:
        cur = lessons_review._cur({"tpl": r["itpl"]}, {"tpl": r["vtpl"]}, None, r)
        out.append({"id": r["iid"], "text": r["quote"], "grp": r["grp"], "dept": r["dept"], "at": (r["vat"] or r["at"])[:10], "by": r["name"], "post_id": r["id"],
                    "event": _event(see, names, r), "reason": r["reason"] if ac.triage(r, cur) else None})
    return out


def shared(user, ac, only=None):
    """Các ý đang chia sẻ trong Thư viện: {số ý: thẻ}. only = một ý."""
    from . import lessons_review
    see, out = lessons_link.Viewer(user, ac.tpls), {}
    rows = db.rows(f"""SELECT s.idea_id iid, s.body text, s.at sat, i.grp, i.tpl itpl, p.*, r.event_id, r.event_name FROM ls_shares s JOIN ls_ideas i ON i.id=s.idea_id
                       JOIN ls_posts p ON p.id=i.post_id LEFT JOIN ls_rounds r ON r.id=p.round_id
                       WHERE s.active=1 AND i.state IN ({_in(LIVE)}){' AND s.idea_id=?' if only else ''} ORDER BY s.at DESC, s.idea_id DESC""", (*LIVE, *([only] if only else [])))
    names = {e["id"]: e["name"] for e in db.rows("SELECT id, name FROM events")} if rows else {}
    edit = bool(rows) and not only and edits_events(user)
    rvs, notes, sent = (lessons_review._by_all(t) if edit else {} for t in ("ls_reviews", "ls_notes", "ls_to_event"))
    for r in rows:
        eid = event_id(r)
        x = {"id": r["iid"], "text": r["text"], "grp": r["grp"], "dept": r["dept"], "at": r["sat"][:10], "by": r["name"] if r["named"] else None,
             "event": _event(see, names, r)}
        if ac.source(r):
            x["post_id"] = r["id"]
        rv = rvs.get(r["iid"])
        if rv and eid in names and ac.triage(r, lessons_review._cur({"tpl": r["itpl"]}, rv, notes.get(r["iid"]), r)):
            x["to_event"] = {"in": r["iid"] in sent, "rev": rv["rev"]}
        out[r["iid"]] = x
    return out


def useful(user, items):
    """Thêm số lượt Hữu ích, ý mình đã bấm, ý của chính mình; nhiều lượt lên trước, rồi tới mới hơn."""
    n = {r["idea_id"]: r for r in db.rows("SELECT idea_id, COUNT(*) n, SUM(username=?) me FROM ls_useful GROUP BY idea_id", (user["username"],))}
    own = {r["id"] for r in db.rows("SELECT i.id FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id WHERE p.username=?", (user["username"],))}
    for x in items:
        r = n.get(x["id"])
        x.update(useful=r["n"] if r else 0, me=bool(r and r["me"]), own=x["id"] in own)
    items.sort(key=lambda x: (x["useful"], x["at"], x["id"]), reverse=True)
    return items


def left_by_event(ac):
    """Với người quản lý bài: mỗi sự kiện còn bao nhiêu ý chưa xét, và bao nhiêu ý đã ghi nhận mà chưa chia sẻ (nên chưa có ở trang tổng kết)."""
    if ac.scope == set() and not ac.own:
        return {}
    out, on = {}, {r["idea_id"] for r in db.rows("SELECT idea_id FROM ls_shares WHERE active=1")}
    posts = {p["id"]: p for p in db.rows(lessons.POST_SQL) if event_id(p) and ac.source(p)}
    for i in db.rows(f"SELECT i.id, i.post_id, i.state, ({lessons_form.READ}) rd FROM ls_ideas i"):
        if i["post_id"] in posts:
            c = out.setdefault(str(event_id(posts[i["post_id"]])), {"wait": 0, "off": 0})
            c["wait"] += i["state"] == "pending" and not i["rd"]
            c["off"] += i["state"] in LIVE and i["id"] not in on
    return out


# ---------------------------------------------------------------------------
# Thao tác
# ---------------------------------------------------------------------------
def _change(iid, body, user, need=""):
    """Phần kiểm chung cho chia sẻ và đưa vào sự kiện: (chữ, chữ có vẻ là thông tin riêng)."""
    from . import lessons_review
    text = lessons_review._str(body, "text", LEN, need)
    return text, [] if body.get("pii_ok") is True or not text else lessons_review._personal(text)


def _locked_idea(con, iid, body, user):
    from . import lessons_review
    idea, rv, note, post, fresh = lessons_review._open(con, iid, body)
    post = dict(con.execute(lessons.POST_SQL + " WHERE p.id=?", (post["id"],)).fetchone())
    ac = lessons_review.Access(user)
    if not ac.triage(post, lessons_review._cur(idea, rv, note, post)):
        raise HTTPException(403, "Bạn không có quyền xét ý này")
    if not fresh or not rv or idea["state"] not in LIVE:
        raise HTTPException(409, "Ý này vừa được người khác xử lý hoặc chưa được duyệt. Tải lại để xem kết quả mới nhất")
    return idea, rv, post


def _done(con, idea, rv, who, action, text):
    """Ghi lịch sử và đổi rev, để người đang nhìn bản cũ không ghi chồng."""
    from . import lessons_review
    con.execute("UPDATE ls_reviews SET rev=rev+1 WHERE idea_id=?", (idea["id"],))
    b = lessons_review._snap(idea["state"], rv["note"], rv if rv["step_id"] else None)
    lessons_review._log(con, idea["id"], who, lessons._now(), action, b, b, text)
    return {"ok": True, "state": idea["state"], "rev": rv["rev"] + 1}


@router.post("/ideas/{iid}/share")
def share(iid: int, body: dict, user=Depends(current_user)):
    """Chia sẻ, sửa câu chữ hoặc ẩn (on = false) một ý đã ghi nhận trong Thư viện. Bài gốc giữ nguyên.
    Chữ có vẻ còn thông tin riêng thì chưa lưu mà trả found, người xét xem lại rồi gửi pii_ok."""
    on = body.get("on") is True
    text, found = _change(iid, body, user, "Nhập nội dung chia sẻ" if on else "")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        idea, rv, _ = _locked_idea(con, iid, body, user)
        if on and found:
            return {"ok": False, "found": found}
        if on:
            put(con, iid, text, True, user["username"], lessons._now())
        else:
            con.execute("UPDATE ls_shares SET active=0 WHERE idea_id=?", (iid,))
        return _done(con, idea, rv, user["username"], "share" if on else "hide", text if on else "")


def put_event(con, iid, post, text, user, at):
    """Thêm một ý đã ghi nhận vào giải pháp của sự kiện mà bài gắn với, trong giao dịch đang giữ khoá ghi.
    at: nơi áp dụng, lấy từ dữ liệu gửi lên: task (số việc) hoặc step (mã bước), trống cả hai = chung; level 1 = quan trọng."""
    if not edits_events(user):
        raise HTTPException(403, "Cần quyền sửa sự kiện để đưa bài học vào sự kiện")
    post = con.execute(lessons.POST_SQL + " WHERE p.id=?", (post["id"],)).fetchone()
    e = con.execute("SELECT id FROM events WHERE id=?", (event_id(dict(post)),)).fetchone()
    if not e:
        raise HTTPException(400, "Bài này không gắn sự kiện, hoặc sự kiện đã bị xoá")
    if con.execute("SELECT 1 FROM ls_to_event WHERE idea_id=?", (iid,)).fetchone():
        raise HTTPException(409, "Ý này đã có trong bài học của sự kiện")
    con.execute("DELETE FROM event_ideas WHERE idea_id=?", (iid,))       # từng bị bỏ ở danh sách Chờ chốt của sự kiện
    events.put_lesson(con, e["id"], text, user["username"], at.get("task"), iid, at.get("step"), at.get("level"))
    con.execute("INSERT INTO ls_to_event(idea_id,event_id,body,at,by) VALUES(?,?,?,?,?)", (iid, e["id"], text, lessons._now(), user["username"]))
    events._log(con, e["id"], "lesson", "Thêm bài học từ mục Bài Học", user)


def drop_event(con, iid):
    """Rút ý khỏi giải pháp của sự kiện. Bản đã mang sang sự kiện khác giữ nguyên; lưu ý còn góp ý khác thì ở lại."""
    con.execute("DELETE FROM event_ideas WHERE idea_id=?", (iid,))
    for n in con.execute("SELECT id FROM event_lessons WHERE idea_id=?", (iid,)).fetchall():
        left = con.execute("SELECT idea_id FROM event_ideas WHERE lesson_id=? ORDER BY idea_id DESC", (n["id"],)).fetchone()
        if left:
            con.execute("UPDATE event_lessons SET idea_id=? WHERE id=?", (left["idea_id"], n["id"]))
        else:
            con.execute("DELETE FROM event_lessons WHERE id=?", (n["id"],))
    con.execute("DELETE FROM ls_to_event WHERE idea_id=?", (iid,))


@router.post("/ideas/{iid}/event")
def to_event(iid: int, body: dict, request: Request, user=Depends(current_user)):
    """Thêm một ý đã ghi nhận vào giải pháp của sự kiện (task, step, level như put_event). Không đụng tới phần khác của sự kiện."""
    text, found = _change(iid, body, user, "Nhập nội dung đưa vào sự kiện")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        idea, rv, post = _locked_idea(con, iid, body, user)
        put_event(con, iid, post, text, user, body)
        if found:
            con.rollback()
            return {"ok": False, "found": found}
        note_sender(request, post, user["username"], "Một ý bạn góp đã được đưa vào bài học của sự kiện")
        return _done(con, idea, rv, user["username"], "event", text)


@router.get("/events/{eid}/tasks")
def event_tasks(eid: int, user=Depends(current_user)):
    """Các bước và việc của sự kiện để chọn nơi áp dụng giải pháp."""
    if not edits_events(user):
        raise HTTPException(403, "Cần quyền sửa sự kiện để đưa bài học vào sự kiện")
    e = db.one("SELECT steps FROM events WHERE id=?", (eid,))
    return {"steps": [{k: s[k] for k in ("sid", "name")} for s in event_frames.steps_of(e and e["steps"])],
            "tasks": db.rows("SELECT id, text, phase, dept FROM event_tasks WHERE event_id=? AND custom>=0 ORDER BY phase, off, id", (eid,))}


@router.put("/library/{iid}/useful")
def mark_useful(iid: int, body: dict, user=Depends(current_user)):
    """Bấm / bỏ Hữu ích. Dùng PUT để không báo "có thay đổi" cho mọi người đang mở trang (app/live.py)."""
    from . import lessons_report, lessons_review
    ac, me = lessons_review.Access(user), user["username"]
    if not shared(user, ac, iid) and iid not in {n["idea_id"] for n in lessons_report._visible(user, ac.tpls)}:
        raise HTTPException(404, "Bài học này không còn trong Thư viện")
    if db.one("SELECT 1 FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id WHERE i.id=? AND p.username=?", (iid, me)):
        raise HTTPException(400, "Đây là ý của bạn")
    with db.cursor() as con:
        if body.get("on") is True:
            con.execute("INSERT OR IGNORE INTO ls_useful(idea_id,username,at) VALUES(?,?,?)", (iid, me, lessons._now()))
        else:
            con.execute("DELETE FROM ls_useful WHERE idea_id=? AND username=?", (iid, me))
        n = con.execute("SELECT COUNT(*) n FROM ls_useful WHERE idea_id=?", (iid,)).fetchone()["n"]
    lessons.save_soon()
    return {"ok": True, "useful": n, "me": body.get("on") is True}
