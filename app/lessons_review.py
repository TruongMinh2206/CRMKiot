"""Duyệt từng ý kinh nghiệm (ls_ideas) → lưu ý hiện ở đúng bước của phiếu (ls_notes).

Mỗi ý có kết quả riêng: pending (chờ xét, có thể kèm bản nháp) → approved | rejected | build (chờ xây dựng quy trình) | merged (trùng, gộp
vào lưu ý đang áp dụng của ý khác ở cùng bước; ls_merges). Ý đã gộp không có lưu ý riêng và chỉ gộp được vào ý có lưu ý, nên không gộp vòng.
Nguồn của ý (ls_ideas.src): form = người gửi viết theo ba nhóm, có ngay khi gửi; body = cả một bài cũ / góp ý được đưa vào xử lý (take);
trống = LB AI tách. Kết quả xử lý thêm: noted (ghi nhận) | ask (chờ người gửi bổ sung; ls_replies) | improve (đề nghị cải tiến) |
dup (trùng một ý khác; cũng ghi ở ls_merges). Ý đã xét (noted / improve) mới đi tiếp: thêm lưu ý vào bước, hoặc đề nghị sửa / tạo quy trình
(ls_proposals, trạng thái build) chờ BA — đề nghị không sửa hay phát hành quy trình và không tính là đã áp dụng.
BA xử lý đề nghị (ls_proposals.status, API /ideas/{id}/proposal): wait → got → doing → done; hoãn (hold) rồi tiếp tục; từ chối (declined).
Khi xong, ý sang done / declined. applied = 1 chỉ khi BA xác nhận đã áp dụng thực tế và chỉ ra quy trình; đóng đề nghị không tự tính là áp dụng.
Từ lúc BA tiếp nhận, người quản lý bài không rút hay đổi đề nghị được nữa.

Đề xuất gốc của LB AI trong ls_ideas không bao giờ bị sửa; phần người duyệt chỉnh nằm ở ls_reviews; mọi quyết định ghi vào ls_audit.
Không ghi vào hướng dẫn, phiên bản quy trình hay phiếu. Ý đã ghi nhận còn chia sẻ được ở Thư viện và đưa vào bài học của sự kiện: app/lessons_share.py.

Quyền: phải quản lý được bài nguồn (lessons.can_manage_post) VÀ là quản trị của quy trình đích (workflow.is_admin — đúng người được sửa
hướng dẫn bước). Đổi sang quy trình khác thì phải là quản trị của cả nơi cũ lẫn nơi mới. Ý chưa có quy trình đích: từ chối / chuyển chờ
xây dựng cần quyền Quản lý quy trình. Chỉ được xem bài thì không duyệt được.

Xử lý ban đầu (ghi nhận, hỏi thêm, đề nghị, trùng, và không áp dụng với ý người gửi viết) chỉ cần quản lý được bài nguồn. BA = quản trị của quy
trình đích, hoặc người Quản lý quy trình với đề nghị tạo mới: đọc được nội dung đề nghị, không đọc được bài nguồn nếu không quản lý bài đó.

Lưu ý gắn theo ID bước + dấu nội dung bước (lessons_ai._fp) lúc duyệt. Phiếu chỉ hiện lưu ý khi bước của chính phiên bản phiếu đó có
cùng ID và cùng nội dung: đổi thứ tự vẫn đúng, bước đổi nghĩa hoặc bị bỏ thì tự ẩn cho tới khi được xác minh lại.
"""
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, lessons, lessons_ai, lessons_form, lessons_link, lessons_share, workflow
from .main_auth import current_user

router = APIRouter(prefix="/api/wf/lessons")

NOTE_LEN, REASON_LEN, MAX_ROWS = 500, 1000, 100
STATES = {"pending": "Chờ duyệt", "read": "Để đọc", "ask": "Chờ bổ sung", "noted": "Đã duyệt", "improve": "Đề nghị cải tiến", "stale": "Cần xác minh lại", "build": "Chờ BA xử lý",
          "done": "BA đã hoàn thành", "declined": "BA từ chối",
          "approved": "Đang áp dụng", "merged": "Đã gộp", "dup": "Trùng ý khác", "rejected": "Từ chối"}
# read: không phải trạng thái lưu trong ls_ideas mà suy ra từ pending (lessons_form.READ); chỉ Đề xuất, và ý không thuộc nhóm nào, mới phải xét
# NO: ý bị từ chối, kể cả ý trùng với một ý đã bị từ chối
NO = """i.state='rejected' OR i.state='dup' AND EXISTS(SELECT 1 FROM ls_merges m JOIN ls_ideas o ON o.id=m.into_id WHERE m.idea_id=i.id AND o.state='rejected')"""
IDEAS = f"SELECT i.*, ({lessons_form.READ}) rd, ({NO}) refused FROM ls_ideas i"
OPEN = ("pending", "noted", "improve")               # chưa có kết quả cuối
SEEN = ("noted", "improve")                          # đã xét, đi tiếp được
KINDS = {"edit": "Đề nghị sửa quy trình", "new": "Đề nghị tạo quy trình mới"}
BA = {"wait": "Chờ tiếp nhận", "got": "Đã tiếp nhận", "doing": "Đang thực hiện", "hold": "Tạm hoãn", "done": "Đã hoàn thành", "declined": "Từ chối"}
BA_STATES = ("build", "done", "declined")            # trạng thái của ý khi đề nghị đang / đã ở chỗ BA
BA_STEPS = {"accept": (("wait",), "got"), "start": (("got",), "doing"), "hold": (("got", "doing"), "hold"), "resume": (("hold",), None),
            "take": (("got", "doing", "hold"), None), "decline": (("wait", "got", "doing", "hold"), "declined"), "finish": (("doing",), "done"),
            "apply": (("done",), "done")}            # None = giữ bước đang có (take) hoặc về bước trước khi hoãn (resume)
TARGET = ("tpl", "tver", "step_id", "step_name", "fp")


def _all_tpls():
    return {t["code"]: workflow._tpl_row(t) for t in db.rows("SELECT * FROM wf_templates")}


def for_step(tpl, st):
    """Lưu ý đang áp dụng cho một bước, theo nội dung bước trong phiên bản của phiếu. Chỉ trả chữ đã duyệt, không kèm nguồn."""
    return [r["body"] for r in db.rows("SELECT body FROM ls_notes WHERE tpl=? AND step_id=? AND fp=? AND active=1 ORDER BY at DESC, idea_id DESC",
                                       (tpl, st.get("id"), lessons_ai._fp(st)))]


def tip_src(user, tpl, st):
    """Số bài nguồn của từng lưu ý trong for_step (cùng thứ tự); None = người này không quản lý bài đó nên không được truy ngược."""
    L = db.rows("""SELECT p.* FROM ls_notes n JOIN ls_ideas i ON i.id=n.idea_id JOIN ls_posts p ON p.id=i.post_id
                   WHERE n.tpl=? AND n.step_id=? AND n.fp=? AND n.active=1 ORDER BY n.at DESC, n.idea_id DESC""", (tpl, st.get("id"), lessons_ai._fp(st)))
    ac = Access(user) if L else None
    return [p["id"] if ac.source(p) else None for p in L]


def fill():
    """Bài theo ba nhóm gửi từ trước khi có xử lý từng ý: ghi các ý ra để xử lý được. Chạy lại không sinh trùng."""
    with db.cursor() as con:
        for p in con.execute("SELECT id, parts FROM ls_posts p WHERE parts IS NOT NULL AND NOT EXISTS(SELECT 1 FROM ls_ideas i WHERE i.post_id=p.id)").fetchall():
            lessons_form.add_ideas(con, p["id"], lessons_form.load(p["parts"]) or {})
        # "chuyển chờ xây dựng" từ trước khi có danh sách đề nghị: ghi thành đề nghị để BA xử lý được
        for i in con.execute("SELECT * FROM ls_ideas i WHERE state='build' AND NOT EXISTS(SELECT 1 FROM ls_proposals p WHERE p.idea_id=i.id)").fetchall():
            rv = con.execute("SELECT * FROM ls_reviews WHERE idea_id=?", (i["id"],)).fetchone()
            post = con.execute("SELECT * FROM ls_posts WHERE id=?", (i["post_id"],)).fetchone()
            if rv and post:
                _put_prop(con, i["id"], _build_prop(dict(i), dict(rv), dict(post), rv["reason"]), rv["at"], rv["by"])


# ---------------------------------------------------------------------------
# Quyền
# ---------------------------------------------------------------------------
class Access:
    """Quyền của một người trong một lượt gọi: đọc bài nguồn và quản trị quy trình đích."""

    def __init__(self, user, tpls=None):
        self.user, self.tpls = user, tpls or _all_tpls()
        self.own = {c for c, t in self.tpls.items() if workflow.is_admin(user, t)}      # quản trị quy trình: đọc và xét được góp ý từ phiếu
        self.adm = {c for c, t in self.tpls.items() if c in self.own or workflow.can_design(user, t)}      # phụ trách nội dung quy trình: gồm cả BA
        self.scope, self.rsc, self.mgr, self.new = lessons._scope(user), lessons._rev_scope(user), workflow.is_manager(user), workflow.can_add(user)
        self.any = bool(self.adm) or self.new or self.rsc != set()       # có việc gì để xử lý không

    def source(self, post):
        """Đọc được bài nguồn. BA không vì phụ trách quy trình mà đọc được bài."""
        return lessons.can_manage_post(self.user, post, self.scope, self.own)

    def manage(self, post):
        """Xét được bài nguồn."""
        return lessons.can_manage_post(self.user, post, self.rsc, self.own)

    def edit(self, post, cur):
        """Được chọn đích và duyệt (đích mới còn được kiểm riêng)."""
        return self.manage(post) and (cur in self.adm if cur else bool(self.adm))

    def close(self, post, cur):
        """Được từ chối / chuyển chờ xây dựng / mở lại / ngừng áp dụng."""
        return self.manage(post) and (cur in self.adm if cur else self.mgr)

    def triage(self, post, cur):
        """Được xử lý ban đầu: xét được bài nguồn, và ý không gắn vào quy trình mà người này không được xem."""
        return self.manage(post) and (cur not in self.tpls or workflow.can_view(self.user, self.tpls[cur]))

    def ba(self, prop):
        """Được đọc và xử lý đề nghị này với vai BA. Không cần xem được bài nguồn."""
        return prop["tpl"] in self.adm if prop["kind"] == "edit" and prop["tpl"] in self.tpls else self.new if prop["kind"] == "new" else self.mgr

    def ba_acts(self, prop):
        """Thao tác BA người này làm được lúc này. Đã có người phụ trách thì người khác phải nhận thay trước."""
        st, mine = prop["status"] or "wait", prop["owner"] == self.user["username"]
        return [a for a, (frm, _) in BA_STEPS.items() if st in frm and (not mine if a == "take" else not prop["applied"] if a == "apply" else st == "wait" or mine)] \
            if self.ba(prop) else []

    def targets(self):
        return [{"code": c, "name": t["name"], "ver": t["ver"], "steps": [{"id": s["id"], "name": s["name"], "guide": s.get("guide") or ""} for s in t["steps"]]}
                for c, t in self.tpls.items() if c in self.adm and t["active"] == 1]


def _cur(idea, rv, note, post):
    """Quy trình đang gắn: lưu ý đã duyệt → bản nháp → đề xuất của AI → quy trình của phiếu (góp ý)."""
    return note and note["tpl"] or rv and rv["tpl"] or idea["tpl"] or (post["tpl"] if post["kind"] == "improve" else None)


ACTS = ("draft", "approve", "reject", "build", "reopen", "verify", "stop", "merge", "ack", "ask", "improve", "dup", "propose")


def _can(ac, act, idea, post, cur, prop):
    """Quyền làm một thao tác, chưa xét trạng thái."""
    st, tri = idea["state"], ac.triage(post, cur)
    if act in ("draft", "approve", "verify"):
        return ac.edit(post, cur)
    if act in ("ack", "ask", "improve", "dup", "propose") or act == "reopen" and (st in ("noted", "ask", "improve", "dup") or prop and st in BA_STATES):
        return tri
    return ac.close(post, cur) or bool(tri and idea["src"] and act in ("reject", "reopen") and st != "merged")


def _locked(idea, prop):
    """BA đã tiếp nhận: người quản lý bài không rút, đổi hướng hay từ chối thay BA nữa."""
    return idea["state"] == "build" and bool(prop) and (prop["status"] or "wait") != "wait"


def _fit(act, idea, note, tpls, prop=None):
    """Trạng thái hiện tại có cho phép thao tác này không. Ý người gửi viết phải được xét (ghi nhận / đề nghị) rồi mới duyệt thành lưu ý."""
    st, on = idea["state"], bool(note and note["active"])
    if _locked(idea, prop):
        return False
    return {"draft": st in OPEN or st == "build", "approve": st in SEEN or st == "build" or st == "pending" and not idea["src"],
            "reject": st in OPEN or st in ("build", "ask"), "build": st == "pending" and not idea["src"], "merge": st in OPEN,
            "reopen": st in ("rejected", "build", "merged", "noted", "ask", "improve", "dup", "declined"), "stop": on, "verify": on and bool(_stale(tpls, note)),
            "ack": st in ("pending", "ask", "improve"), "ask": st in OPEN, "improve": st in ("pending", "noted"), "dup": st in OPEN,
            "propose": st in SEEN}[act]


# ---------------------------------------------------------------------------
# Thẻ
# ---------------------------------------------------------------------------
def _by(table, ids):
    return {r["idea_id"]: r for r in db.rows(f"SELECT * FROM {table} WHERE idea_id IN ({','.join('?' * len(ids))})", tuple(ids))} if ids else {}


def _stale(tpls, r):
    """Vì sao đích đã lưu không còn dùng thẳng được; rỗng = vẫn đúng."""
    tp = tpls.get(r["tpl"])
    s = lessons_ai._step(tp, r["step_id"])[1]
    return "Quy trình đã đóng" if not tp or tp["active"] != 1 else "Bước này nay đã bỏ khỏi quy trình" if not s else \
        "Nội dung bước đã đổi" if lessons_ai._fp(s) != r["fp"] else ""


def _target(tpls, r):
    tp = tpls.get(r["tpl"])
    i, s = lessons_ai._step(tp, r["step_id"])
    return {"tpl": r["tpl"], "tpl_name": tp["name"] if tp else r["tpl"], "step_id": r["step_id"], "step_name": s["name"] if s else r["step_name"],
            "step_no": i + 1 if s else None, "ver": r["tver"], "stale": _stale(tpls, r)}


def _live(tpls, note):
    """Lưu ý đang hiện ở phiếu mới: chưa ngừng và bước còn đúng nội dung lúc duyệt."""
    return bool(note and note["active"]) and not _stale(tpls, note)


def real(tpls, p):
    """Đề nghị đã áp dụng thực tế và quy trình đó còn đang dùng; chỉ đóng đề nghị thì không tính."""
    return bool(p and p["applied"]) and (tpls.get(p["rtpl"]) or {}).get("active") == 1


def results(tpls, ideas):
    """Kết quả của một nhóm ý, mỗi ý chỉ nằm ở một số: ý chờ xét, đề nghị ở chỗ BA, lưu ý đang hiện ở bước, cải tiến BA xác nhận đã áp dụng.
    Đề nghị đã đóng mà chưa áp dụng đếm riêng (ba_closed). Ý gộp / trùng không đếm thêm."""
    notes, props = _by_all("ls_notes"), _by_all("ls_proposals")
    n = lambda f: sum(bool(f(r)) for r in ideas)  # noqa: E731
    return {"wait": n(lambda r: r["state"] == "pending" and not r["rd"]), "ask": n(lambda r: r["state"] == "ask"), "ba": n(lambda r: r["state"] == "build"),
            "notes": n(lambda r: r["state"] == "approved" and _live(tpls, notes.get(r["id"]))), "stale": n(lambda r: _bucket(r, notes.get(r["id"]), tpls) == "stale"),
            "ba_applied": n(lambda r: r["state"] == "done" and real(tpls, props.get(r["id"]))),
            "ba_closed": n(lambda r: r["state"] == "done" and not real(tpls, props.get(r["id"])))}


def _fits(tpls, idea, rv, note):
    """Ý này gộp được vào lưu ý này: lưu ý còn hiệu lực ở phiên bản quy trình hiện tại, ý gắn đúng bước đó và cùng nội dung bước."""
    r = rv if rv and rv["step_id"] else idea
    return note["idea_id"] != idea["id"] and all(r[k] and r[k] == note[k] for k in ("tpl", "step_id", "fp")) and _live(tpls, note)


def _shown(ac, js):
    """Nội dung trước / sau trong lịch sử; đích là quy trình người xem không được xem thì chỉ còn trạng thái."""
    x = {k: v for k, v in json.loads(js).items() if k not in ("into", "ptpl")}      # ý đích có thể thuộc bài người này không quản lý
    tp = ac.tpls.get(x["tpl"])
    return {"state": x["state"], "note": "", "tpl_name": None, "step_name": None} if tp and not workflow.can_view(ac.user, tp) else \
        {**x, "tpl_name": tp["name"] if tp else x["tpl"]}


def cards(rows, posts, ac):
    """Các ý để hiển thị: đề xuất gốc của AI, bản nháp, kết quả và người đang xem được làm gì. rows: ls_ideas; posts: {id: bài}."""
    ids = [r["id"] for r in rows]
    rd = {r["id"] for r in db.rows(f"SELECT i.id FROM ls_ideas i WHERE i.id IN ({','.join('?' * len(ids))}) AND {lessons_form.READ}", tuple(ids))} if ids else set()
    rvs, notes, names, logs = _by("ls_reviews", ids), _by("ls_notes", ids), workflow._names(), {}
    if ids:
        for a in db.rows(f"SELECT * FROM ls_audit WHERE idea_id IN ({','.join('?' * len(ids))}) ORDER BY id", tuple(ids)):
            logs.setdefault(a["idea_id"], []).append(a)
    state = {r["id"]: r["state"] for r in rows}
    allin = {k: v["into_id"] for k, v in _by("ls_merges", ids).items()}
    into, dups = ({k: v for k, v in allin.items() if (state[k] == "dup") == d} for d in (False, True))
    props, thread = _by("ls_proposals", ids), {}
    if ids:
        for t in db.rows(f"SELECT * FROM ls_replies WHERE idea_id IN ({','.join('?' * len(ids))}) ORDER BY id", tuple(ids)):
            thread.setdefault(t["idea_id"], []).append({"kind": t["kind"], "body": t["body"], "at": t["at"], "by": names.get(t["by"], t["by"])})
    orig = {o["iid"]: o for o in db.rows(f"SELECT i.id iid, i.issue iissue, i.state istate, p.* FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id "
                                         f"WHERE i.id IN ({','.join('?' * len(dups))})", tuple(dups.values()))} if dups else {}
    marks = lessons_share.Marks(ac.user, ids, posts)
    dest, act = _by("ls_notes", list(set(into.values()))), _targets_for(ac) if any(r["state"] in OPEN for r in rows) and ac.adm else []
    out = []
    for r in rows:
        post, rv, note, prop = posts[r["post_id"]], rvs.get(r["id"]), notes.get(r["id"]), props.get(r["id"])
        cur = _cur(r, rv, note, post)
        if not ac.source(post):                                 # BA không quản lý bài nguồn: chỉ có nội dung đề nghị
            out.append(_ba_card(ac, r, rv, prop, names, logs.get(r["id"], [])))
            continue
        x, mine = lessons_ai._idea(r, ac.tpls, ac.user), ac.manage(post)
        x.update(post_id=r["post_id"], read=r["id"] in rd, look=r["src"] == "form" and r["grp"] in ("good", "bad"), rev=rv["rev"] if rv else 0, can_edit=ac.edit(post, cur), can_close=ac.close(post, cur), hidden=False,
                 draft=None, applied=None, reason_out=None, history=[], thread=[], prop=None, dup=None, acts=[], share=None, can_share=False, event=None,
                 ok_at=next((a["at"] for a in reversed(logs.get(r["id"], [])) if a["action"] in ("approve", "verify")), None))
        tp = ac.tpls.get(cur)
        if not x["can_edit"]:                                  # đọc được bài nhưng không duyệt được: nói rõ thiếu gì
            x["why_ro"] = "Chỉ xem: bạn chưa được phân quyền xét bài này" if not mine else "Chỉ xem: bạn chưa là người quản trị của " + (f"quy trình “{tp['name']}”" if tp and workflow.can_view(ac.user, tp) else
                                                                       "quy trình này" if tp else "quy trình nào")
        if tp and not workflow.can_view(ac.user, tp):           # đích là quy trình người này không được xem: chỉ biết trạng thái
            x["hidden"] = True
            out.append(_ba_card(ac, r, rv, prop, names, logs.get(r["id"], [])) if prop and r["state"] in BA_STATES and ac.ba(prop) else x)
            continue
        if rv and mine:                                         # lưu ý chưa duyệt và ghi chú nội bộ: chỉ người xét bài
            x["draft"] = {"note": rv["note"], "target": _target(ac.tpls, rv) if rv["step_id"] else None}
            x["reason_out"] = rv["reason"]
        x["thread"], x["prop"] = thread.get(r["id"], []), _prop(ac, prop, names) if prop else None
        x["acts"] = [a for a in ACTS if _can(ac, a, r, post, cur, prop) and _fit(a, r, note, ac.tpls, prop)]
        if x["read"]:                                          # Làm tốt / Chưa tốt chỉ để đọc
            x["acts"] = []
        marks.add(x, r, post, mine)
        if r["id"] in dups:
            o = orig.get(dups[r["id"]])
            x["dup"] = {"id": o["iid"], "issue": o["iissue"], "post_id": o["id"], "post_name": o["name"], "state": STATES[o["istate"]]} if o and ac.source(o) else {"hidden": True}
        if r["id"] in into:
            d = dest.get(into[r["id"]])
            on = _live(ac.tpls, d)                 # lưu ý đã ngừng thì không còn công khai, chỉ báo là đã ngừng
            x["merged"] = {"note": d["body"] if on else "", "target": _target(ac.tpls, d) if d else None, "active": on}
        x["can_merge"] = "merge" in x["acts"] and any(_fits(ac.tpls, r, rv, n) for n in act)
        if note:
            x["applied"] = {"note": note["body"], "active": bool(note["active"]), "target": _target(ac.tpls, note),
                            "stop_reason": note["stop_reason"]}
        x["history"] = [{"at": a["at"], "by": names.get(a["by"], a["by"]), "action": a["action"], "reason": a["reason"],
                         "before": _shown(ac, a["before"]), "after": _shown(ac, a["after"])} for a in logs.get(r["id"], [])] if mine else \
            _ba_log(logs.get(r["id"], []), names) if prop and r["state"] in BA_STATES and ac.ba(prop) else []
        out.append(x)
    return out


def _prop(ac, p, names):
    tp = ac.tpls.get(p["tpl"]) if p["tpl"] else None
    see = tp and workflow.can_view(ac.user, tp)
    i, s = lessons_ai._step(tp, p["step_id"]) if see else (None, None)
    st, rt = p.get("status") or "wait", ac.tpls.get(p.get("rtpl"))
    rsee = rt and workflow.can_view(ac.user, rt)
    ri, rs = lessons_ai._step(rt, p["rstep_id"]) if rsee else (None, None)
    more = {"status": st, "status_name": BA[st], "owner": names.get(p.get("owner"), p.get("owner")), "acts": ac.ba_acts(p) if "status" in p else [],
            "reply": p.get("reply"), "result": p.get("result"), "applied": bool(p.get("applied")), "times": _times(p),
            "result_to": None if not p.get("rtpl") else {"tpl": p["rtpl"], "tpl_name": rt["name"], "step_no": ri + 1 if rs else None,
                                                         "step_name": rs["name"] if rs else p["rstep_name"]} if rsee else {"hidden": True}}
    return {**more, "tpl": p["tpl"] if see else None, "kind": p["kind"], "label": KINDS[p["kind"]], "title": p["title"], "body": p["body"], "at": p["at"], "by": names.get(p["by"], p["by"]),
            "tpl_name": None if not p["tpl"] else tp["name"] if see else "Quy trình bạn không được xem" if tp else p["tpl"], "ver": p["tver"],
            "ver_now": tp["ver"] if see else None, "step_no": i + 1 if s else None, "step_name": (s["name"] if s else p["step_name"]) if see or not tp else None,
            "step_gone": bool(see and p["step_id"] and not s)}


def _times(p):
    """Các mốc đã qua của một đề nghị."""
    end = "Từ chối" if p.get("status") == "declined" else "Hoàn thành"
    return [{"name": n, "at": p[k]} for k, n in (("got_at", "Tiếp nhận"), ("start_at", "Bắt đầu làm"), ("end_at", end), ("applied_at", "Áp dụng thực tế")) if p.get(k)]


def _ba_log(logs, names):
    """Lịch sử của riêng đề nghị đang có, cho BA không quản lý bài nguồn: không kèm gì về ý, bài hay các lượt xét trước đó."""
    k = max((i for i, a in enumerate(logs) if a["action"] in ("propose", "build")), default=len(logs))
    none = {"note": "", "tpl_name": None, "step_name": None}
    return [{"at": a["at"], "by": names.get(a["by"], a["by"]), "action": a["action"], "reason": "" if a["action"] in ("propose", "build") else a["reason"],
             "before": none, "after": {**none, "memo": json.loads(a["after"]).get("memo")}} for a in logs[k:] if a["action"] in ("propose", "build") or a["action"][3:] in BA_STEPS]


def _ba_card(ac, r, rv, prop, names, logs):
    return {"id": r["id"], "no": r["no"], "post_id": None, "ba_only": True, "quote": "", "issue": prop["title"], "reason": "", "note": "", "new_name": "", "state": r["state"],
            "src": None, "grp": None, "status": "own", "link": None, "why": [], "rev": rv["rev"] if rv else 0, "can_edit": False, "can_close": False, "can_merge": False,
            "hidden": False, "draft": None, "applied": None, "reason_out": None, "history": _ba_log(logs, names), "thread": [], "dup": None, "acts": [],
            "share": None, "can_share": False, "event": None,
            "prop": _prop(ac, prop, names)}


def _targets_for(ac):
    """Lưu ý còn hiệu lực mà người này được gộp ý khác vào: quản lý được bài nguồn của lưu ý và là quản trị quy trình của nó."""
    notes = [n for n in db.rows("SELECT * FROM ls_notes WHERE active=1 ORDER BY at DESC, idea_id DESC") if n["tpl"] in ac.adm and _live(ac.tpls, n)]
    posts = {p["idea_id"]: p for p in db.rows("SELECT i.id idea_id, p.* FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id JOIN ls_notes n ON n.idea_id=i.id")}
    return [n for n in notes if n["idea_id"] in posts and ac.close(posts[n["idea_id"]], n["tpl"])]


def _bucket(r, note, tpls):
    return "stale" if r["state"] == "approved" and note and note["active"] and _stale(tpls, note) else "read" if r["rd"] else r["state"]


def told():
    """Các bài đã báo người gửi là đã xem."""
    return {r["post_id"] for r in db.rows("SELECT post_id FROM ls_told")}


def unread(buckets, pid, seen):
    """Bài không có ý nào phải xét: chờ người quản lý đọc rồi bấm Đã đọc."""
    return bool(buckets) and pid not in seen and all(b == "read" for b in buckets)


def index(tpls):
    """Mọi ý theo bài: {số bài: [(ý, nhóm trạng thái, quy trình đang gắn)]}. Người gọi tự lọc bài theo quyền."""
    posts = {p["id"]: p for p in db.rows("SELECT id, kind, tpl FROM ls_posts")}
    rvs, notes, out = _by_all("ls_reviews"), _by_all("ls_notes"), {}
    for r in db.rows(IDEAS + " ORDER BY i.post_id, i.no"):
        if r["post_id"] in posts:
            n = notes.get(r["id"])
            out.setdefault(r["post_id"], []).append((r, _bucket(r, n, tpls), _cur(r, rvs.get(r["id"]), n, posts[r["post_id"]])))
    return out


def _by_all(table):
    return {r["idea_id"]: r for r in db.rows(f"SELECT * FROM {table}")}


def _queue(ac, view=False):
    """Các ý người này xử lý được (view: gồm cả ý chỉ được biết trạng thái) và đề nghị chờ người này với vai BA, mới nhất trước:
    [(ý, bài, nhóm trạng thái, quy trình đích)]."""
    if not ac.any and ac.scope == set():
        return [], {}
    rows = db.rows(IDEAS + " ORDER BY i.post_id DESC, i.no")
    posts = {p["id"]: p for p in db.rows(lessons.POST_SQL + " WHERE p.id IN (SELECT post_id FROM ls_ideas)")}
    rvs, notes, props = (_by_all(t) for t in ("ls_reviews", "ls_notes", "ls_proposals"))
    out = []
    for r in rows:
        p, n = posts.get(r["post_id"]), notes.get(r["id"])
        cur = p and _cur(r, rvs.get(r["id"]), n, p)
        if p and (ac.triage(p, cur) or view and ac.source(p) or r["id"] in props and r["state"] in BA_STATES and ac.ba(props[r["id"]])):
            out.append((r, p, _bucket(r, n, ac.tpls), cur))
    return out, posts


def work(user):
    """Việc đang chờ người này: (số ý, số bài còn ý chờ xét, số việc BA). Việc BA = đề nghị chờ tiếp nhận hoặc do người này đang làm, và lưu ý
    cần xác minh lại. Số ý gồm cả hai loại; None = không quản lý bài nào và không quản trị quy trình nào. Số việc BA là None khi không phụ trách quy trình."""
    ac, props = Access(user), _by_all("ls_proposals")
    if not ac.any:
        return None, 0, None
    Q = _queue(ac)[0]
    ba = sum(b == "stale" and c in ac.adm or b == "build" and r["id"] in props and ac.ba(props[r["id"]]) and
             ((props[r["id"]]["status"] or "wait") == "wait" or props[r["id"]]["owner"] == user["username"] and props[r["id"]]["status"] != "hold")
             for r, _, b, c in Q)
    wait, by, seen = [p["id"] for _, p, b, _ in Q if b == "pending"], {}, told()
    for _, p, b, _ in Q:
        by.setdefault(p["id"], []).append(b)
    new = sum(unread(B, pid, seen) for pid, B in by.items())
    return len(wait) + new + ba, len(set(wait)) + new + len(_raw(ac)), ba if ac.adm or ac.new or ac.mgr else None


def badge(user):
    """Số trên menu: ideas = số ý; lswait = số bài còn ý chờ xét + số đề nghị chờ BA, bằng tổng hai con số trên tab Bài gửi và Đề nghị quy trình.
    Trang mở từ bản CRM trước vẫn đọc ideas."""
    n, posts, ba = work(user)
    return {"ideas": n, "lswait": None if n is None else posts + (ba or 0)}


def _raw(ac):
    """Bài cũ và góp ý từ phiếu chưa tách thành ý nào (LB AI chưa chạy hoặc lỗi): người quản lý đưa cả bài vào xử lý được."""
    return [p for p in db.rows(lessons.POST_SQL + """ WHERE NOT EXISTS(SELECT 1 FROM ls_ideas i WHERE i.post_id=p.id)
                AND NOT EXISTS(SELECT 1 FROM ls_ai a WHERE a.post_id=p.id AND a.status='done') ORDER BY p.id DESC""") if ac.manage(p)]


@router.get("/ideas")
def queue(state: str = "pending", tpl: str = "", view: int = 0, show: str = "", dept: str = "", event: str = "", ba: str = "", user=Depends(current_user)):
    """Hàng chờ xử lý, đếm theo Ý (posts = số bài có ý đang hiện). tpl: quy trình của ý hoặc của bài, '-' = chưa có quy trình.
    ba: bước BA đang làm (chỉ với state=build). show: 'free' | 'improve' | số của đợt. view=1: gồm cả ý thuộc quy trình không được xem (chỉ biết trạng thái)."""
    ac = Access(user)
    view = bool(view) and ac.scope != set()
    if not ac.any and ac.scope == set():
        raise HTTPException(403, "Bạn chưa được phân quyền xử lý bài học")
    if state not in STATES or ba and ba not in BA or show not in ("", "free", "improve") and not show.isdecimal():
        raise HTTPException(400, "Bộ lọc không hợp lệ")
    Q, posts = _queue(ac, view)
    see = lambda c: not c or c not in ac.tpls or workflow.can_view(ac.user, ac.tpls[c])  # noqa: E731
    if tpl and not see(tpl):
        raise HTTPException(403, "Bạn không được xem quy trình này")
    vw, dept, props = lessons_link.Viewer(user, ac.tpls), dept.strip().upper(), _by_all("ls_proposals")
    full, rounds, depts, seen, evs = [], {}, set(), {}, {}
    for q in Q:
        p = q[1]
        if not ac.source(p):                         # đề nghị xem với vai BA: không có gì của bài nguồn để lọc
            pt = props[q[0]["id"]]["tpl"]
            if pt in ac.tpls:
                seen[pt] = ac.tpls[pt]["name"]
            if not (show or dept or event) and (not tpl or tpl == (pt or "-")):
                full.append(q)
            continue
        t, e = lessons.refs(vw, p, q[3])
        seen.update(t if t else {q[3] if q[3] and see(q[3]) else "-": "Chưa có quy trình" if not q[3] else q[3]} if see(q[3]) else {})
        evs.update(e)
        depts.add(p["dept"])
        if p["round_id"]:
            rounds[p["round_id"]] = p["round_title"]
        if (not tpl or tpl in t or tpl == "-" and not t and not q[3]) and (not event or event in {str(k) for k in e}) and (not dept or p["dept"] == dept) and \
                (not show or (p["kind"] == "improve" if show == "improve" else p["kind"] == "lesson" and not p["round_id"] if show == "free" else p["round_id"] == int(show))):
            full.append(q)
    Q = full
    L, step = [q[0] for q in Q if q[2] == state], lambda r: (props[r["id"]]["status"] or "wait") if r["id"] in props else "wait"
    steps = [{"key": k, "name": BA[k], "n": sum(step(r) == k for r in L)} for k in ("wait", "got", "doing", "hold")] if state == "build" else []
    if ba and state == "build":
        L = [r for r in L if step(r) == ba]
    items = cards(L[:MAX_ROWS], posts, ac)
    mock = {r["post_id"] for r in db.rows("SELECT post_id FROM ls_ai WHERE mock=1")}
    for x in items:
        if x.get("ba_only"):
            x.update(mock=False, post_name="", post_at="", round_title=None)
            continue
        p = posts[x["post_id"]]
        x.update(mock=x["post_id"] in mock, post_name=p["name"], post_at=p["at"], round_title=p.get("round_title"))
    raw = _raw(ac)
    return {"raw": [{"id": p["id"], "name": p["name"], "dept": p["dept"], "at": p["at"], "kind": p["kind"], "body": p["body"][:300]} for p in raw[:MAX_ROWS]], "raw_n": len(raw),
            "ba": steps, "posts": len({r["post_id"] for r in L}), "rounds": [{"code": str(k), "name": v} for k, v in sorted(rounds.items(), reverse=True)],
            "depts": sorted(depts - {None, ""}), "events": lessons._opts(evs), "items": items, "total": len(L), "counts": [{"key": k, "name": n, "n": sum(q[2] == k for q in Q)} for k, n in STATES.items()],
            "tpls": lessons._opts(seen), "targets": ac.targets(), "viewable": viewable(ac), "readonly": not ac.adm}


def viewable(ac):
    """Quy trình đang mở mà người này xem được, để chọn khi đề nghị sửa quy trình."""
    return [{"code": c, "name": t["name"], "ver": t["ver"], "steps": [{"id": s["id"], "name": s["name"]} for s in t["steps"]]}
            for c, t in ac.tpls.items() if t["active"] == 1 and workflow.can_view(ac.user, t)]


@router.post("/posts/{pid}/take")
def take(pid: int, user=Depends(current_user)):
    """Đưa cả một bài cũ / góp ý chưa tách ý vào xử lý như một ý, không cần LB AI. Bấm hai lần vẫn chỉ có một ý."""
    p = lessons_ai._post(pid, user, act=True)
    src = lessons_ai._source(p, _all_tpls())         # góp ý từ phiếu: gợi ý đúng bước nguồn nếu bước còn
    tp, s = (_all_tpls()[src[0]], src[1]) if src else (None, None)
    row = {"post_id": pid, "no": 1, "quote": p["body"], "issue": lessons_form.title(p["body"]), "kind": "own", "new_name": "", "reason": "", "note": "", "state": "pending",
           "flags": "src_changed" if src and src[2] else "", "src": "body"}
    if s:
        row.update(tpl=tp["code"], tver=tp["ver"], step_id=s["id"], step_no=lessons_ai._step(tp, s["id"])[0] + 1, step_name=s["name"], fp=lessons_ai._fp(s))
    with lessons_ai._lock, db.cursor() as con:       # cùng khoá với lúc bắt đầu phân tích
        con.execute("BEGIN IMMEDIATE")
        have = con.execute("SELECT id FROM ls_ideas WHERE post_id=? ORDER BY no", (pid,)).fetchone()
        if have:
            return {"ok": True, "id": have["id"], "dup": True}
        a = con.execute("SELECT status, run FROM ls_ai WHERE post_id=?", (pid,)).fetchone()
        if a and (a["status"] == "done" or a["status"] == "running" and a["run"] in lessons_ai._running):
            raise HTTPException(409, "LB AI đang phân tích bài này, chờ xong rồi xử lý" if a["status"] == "running" else "LB AI đã phân tích bài này và không thấy ý cụ thể nào")
        iid = con.execute(f"INSERT INTO ls_ideas({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values())).lastrowid
    return {"ok": True, "id": iid, "dup": False}


def _words(t):
    return {w for w in re.findall(r"\w+", (t or "").lower()) if len(w) > 1}


@router.get("/ideas/{iid}/dups")
def dup_list(iid: int, q: str = "", user=Depends(current_user)):
    """Các ý khác người này xử lý được, giống ý này nhất trước, để chọn ý gốc khi đánh dấu trùng. q: tìm theo chữ."""
    ac = Access(user)
    Q, _ = _queue(ac)
    me = next((x for x in Q if x[0]["id"] == iid and ac.manage(x[1])), None)
    if not me:
        raise HTTPException(403, "Bạn không có quyền xử lý ý này")
    mine, find = _words(me[0]["quote"]), q.strip().casefold()
    L = [(len(mine & w) / (len(mine | w) or 1), r, p) for r, p, _, _ in Q if r["id"] != iid and r["state"] not in ("dup", "merged") and ac.source(p)
         and (not find or find in f"{r['quote']} {r['issue']} {p['name']}".casefold()) for w in [_words(r["quote"])]]
    L.sort(key=lambda x: (-x[0], -x[1]["id"]))
    return {"total": len(L), "items": [{"id": r["id"], "issue": r["issue"], "quote": r["quote"][:300], "post_name": p["name"], "at": p["at"], "state": STATES[r["state"]], "near": s >= .3}
                                       for s, r, p in L[:30]]}


@router.get("/ideas/{iid}/merge")
def merge_list(iid: int, user=Depends(current_user)):
    """Các lưu ý đang áp dụng ở đúng bước của ý này mà người duyệt được gộp vào. Không kèm người viết hay bài nguồn của lưu ý."""
    idea = db.one("SELECT * FROM ls_ideas WHERE id=?", (iid,))
    if not idea:
        raise HTTPException(404, "Không tìm thấy ý này")
    ac, rv = Access(user), db.one("SELECT * FROM ls_reviews WHERE idea_id=?", (iid,))
    post, note = db.one("SELECT * FROM ls_posts WHERE id=?", (idea["post_id"],)), db.one("SELECT * FROM ls_notes WHERE idea_id=?", (iid,))
    if not ac.close(post, _cur(idea, rv, note, post)):
        raise HTTPException(403, "Bạn không có quyền xét ý này")
    L = [n for n in _targets_for(ac) if _fits(ac.tpls, idea, rv, n)] if idea["state"] in OPEN else []
    revs = _by("ls_reviews", [n["idea_id"] for n in L])
    return {"items": [{"id": n["idea_id"], "rev": revs[n["idea_id"]]["rev"], "note": n["body"], "at": n["at"][:10], "ver": ac.tpls[n["tpl"]]["ver"],
                       "target": _target(ac.tpls, n)} for n in L]}


# ---------------------------------------------------------------------------
# Quyết định
# ---------------------------------------------------------------------------
def _str(body, k, limit, need=""):
    v = body.get(k)
    v = v.strip() if isinstance(v, str) else ""
    if need and not v:
        raise HTTPException(400, need)
    if len(v) > limit:
        raise HTTPException(400, f"Nội dung tối đa {limit} ký tự")
    return v


def _pick(ac, body):
    """Bước đích người duyệt chọn, kiểm lại với quy trình hiện tại: quyền, phiên bản đang nhìn thấy, ID bước."""
    code, sid = body.get("tpl"), body.get("step_id")
    if not isinstance(code, str) or not isinstance(sid, str) or not code or not sid:
        raise HTTPException(400, "Chọn quy trình và bước")
    if code not in ac.adm:
        raise HTTPException(403, "Bạn không phải quản trị hay người thiết kế của quy trình này")
    tp = ac.tpls[code]
    if tp["active"] != 1:
        raise HTTPException(409, "Quy trình này đã đóng")
    if body.get("ver") != tp["ver"]:
        raise HTTPException(409, "Quy trình vừa được sửa. Tải lại rồi kiểm tra bước trước khi lưu")
    s = lessons_ai._step(tp, sid)[1]
    if not s:
        raise HTTPException(400, "Bước này không có trong quy trình")
    return {"tpl": code, "tver": tp["ver"], "step_id": sid, "step_name": s["name"], "fp": lessons_ai._fp(s)}


def _snap(state, note, t):
    return {"state": state, "note": note or "", **{k: t[k] if t else None for k in ("tpl", "tver", "step_id", "step_name")}}


def _preview(ac, tg, note, found):
    tp = ac.tpls[tg["tpl"]]
    i, s = lessons_ai._step(tp, tg["step_id"])
    return {"ok": True, "preview": {"tpl_name": tp["name"], "step_no": i + 1, "step_name": s["name"], "guide": s.get("guide") or "", "note": note, "found": found}}


def _personal(note):
    """Chữ trong lưu ý có vẻ là tên người, khách, số điện thoại, mã đơn (nhận diện tối đa có thể, không bảo đảm đủ)."""
    m = lessons_ai.Masker()
    m.mask(note)
    return list(m.map)


def _open(con, iid, body):
    """Đọc ý, bản nháp, lưu ý trong giao dịch đang giữ khoá ghi; chặn người đang nhìn bản cũ."""
    one = lambda q, a: (lambda r: dict(r) if r else None)(con.execute(q, a).fetchone())  # noqa: E731
    idea = one("SELECT * FROM ls_ideas WHERE id=?", (iid,))
    if not idea:
        raise HTTPException(404, "Không tìm thấy ý này")
    rv, note = one("SELECT * FROM ls_reviews WHERE idea_id=?", (iid,)), one("SELECT * FROM ls_notes WHERE idea_id=?", (iid,))
    return idea, rv, note, one("SELECT * FROM ls_posts WHERE id=?", (idea["post_id"],)), (rv["rev"] if rv else 0) == body.get("rev")


def _must_confirm(ac, idea, rv, tg):
    """Phải xác nhận đã kiểm tra bước, trừ khi đúng bước AI đề xuất và cả đề xuất lẫn bản nháp đều còn khớp."""
    same = lambda r: r and r["tpl"] == tg["tpl"] and r["step_id"] == tg["step_id"]  # noqa: E731
    return not same(idea) or lessons_ai._idea(idea, ac.tpls, ac.user)["status"] != "linked" or bool(same(rv) and rv["fp"] != tg["fp"])


def _merge_into(con, ac, idea, rv, body):
    """Lưu ý đích của lượt gộp, đọc trong giao dịch đang giữ khoá: kiểm quyền cả bên đích, đúng bước, và đúng bản người duyệt đang nhìn thấy."""
    iid = body.get("into")
    if not isinstance(iid, int) or isinstance(iid, bool):
        raise HTTPException(400, "Chọn lưu ý để gộp vào")
    row = lambda q: (lambda r: dict(r) if r else None)(con.execute(q, (iid,)).fetchone())  # noqa: E731
    n = row("SELECT * FROM ls_notes WHERE idea_id=?")
    post = row("SELECT p.* FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id WHERE i.id=?")
    if not n or not post or not ac.close(post, n["tpl"]):       # không có và không được phép trả cùng một câu, để không dò được
        raise HTTPException(403, "Bạn không gộp được vào lưu ý này")
    if not _live(ac.tpls, n) or row("SELECT rev FROM ls_reviews WHERE idea_id=?")["rev"] != body.get("into_rev") or \
            ac.tpls[n["tpl"]]["ver"] != body.get("ver"):
        raise HTTPException(409, "Lưu ý hoặc quy trình vừa thay đổi. Tải lại rồi chọn lại")
    if not _fits(ac.tpls, idea, rv, n):
        raise HTTPException(400, "Chỉ gộp được vào lưu ý của đúng quy trình và bước này")
    return n


def _dup_into(con, ac, idea, body):
    """Ý gốc của lượt đánh dấu trùng: phải quản lý được cả bài của nó; ý gốc không được là ý trùng, để không nối vòng."""
    into, iid = body.get("into"), idea["id"]
    if type(into) is not int or into == iid:
        raise HTTPException(400, "Chọn ý gốc mà ý này bị trùng")
    o = con.execute("SELECT i.state, i.issue, i.quote, i.src, p.* FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id WHERE i.id=?", (into,)).fetchone()
    if not o or not ac.source(dict(o)):              # không có và không được phép trả cùng một câu, để không dò được
        raise HTTPException(403, "Bạn không chọn được ý này làm ý gốc")
    if o["state"] in ("dup", "merged"):
        raise HTTPException(409, "Ý đó cũng đã được đánh dấu trùng. Chọn ý gốc của nó")
    if con.execute("SELECT 1 FROM ls_merges WHERE into_id=?", (iid,)).fetchone():
        raise HTTPException(409, "Đang có ý khác trùng với ý này nên ý này là ý gốc. Đánh dấu ngược lại, hoặc đưa các ý kia về chờ duyệt trước")
    return {"id": into, "issue": o["issue"], "quote": o["quote"], "post_name": o["name"]}


def _proposal(ac, body, idea):
    """Nội dung đề nghị gửi BA. Sửa quy trình: phải chọn quy trình đang mở mà mình xem được, bước không bắt buộc. Không đụng tới quy trình."""
    kind = body.get("kind")
    if kind not in KINDS:
        raise HTTPException(400, "Chọn đề nghị sửa quy trình hoặc tạo quy trình mới")
    row = {"kind": kind, "tpl": None, "tver": None, "step_id": None, "step_name": None,
           "title": _str(body, "title", 160, "Nhập tên đề nghị"), "body": _str(body, "reason", REASON_LEN, "Mô tả điều cần BA làm")}
    if kind == "edit":
        tp = ac.tpls.get(body.get("tpl")) if isinstance(body.get("tpl"), str) else None
        if not tp or tp["active"] != 1 or not workflow.can_view(ac.user, tp):
            raise HTTPException(400, "Chọn quy trình cần sửa")
        if body.get("ver") != tp["ver"]:
            raise HTTPException(409, "Quy trình vừa được sửa. Tải lại rồi kiểm tra bước trước khi gửi")
        row.update(tpl=tp["code"], tver=tp["ver"])
        if body.get("step_id"):
            s = lessons_ai._step(tp, body["step_id"])[1]
            if not s:
                raise HTTPException(400, "Bước này không có trong quy trình")
            row.update(step_id=s["id"], step_name=s["name"])
    return row


def _build_prop(idea, rv, post, body):
    """Đề nghị tạo từ thao tác "chuyển chờ xây dựng" (ý do LB AI tách). Tên lấy từ gợi ý tên quy trình, không lấy câu trong bài gốc."""
    cur, t = _cur(idea, rv, None, post), rv if rv and rv["step_id"] else idea
    mine = t if cur and t["tpl"] == cur else dict.fromkeys(TARGET)
    return {"kind": "edit" if cur else "new", "tpl": cur, "tver": mine["tver"], "step_id": mine["step_id"], "step_name": mine["step_name"],
            "title": idea["new_name"] or ("Bổ sung quy trình theo bài học" if cur else "Xây dựng quy trình mới theo bài học"), "body": body or ""}


def _put_prop(con, iid, pr, now, who):
    con.execute(f"INSERT OR REPLACE INTO ls_proposals(idea_id,{','.join(pr)},at,by) VALUES({','.join('?' * (len(pr) + 3))})", (iid, *pr.values(), now, who))


def _bas(ac, prop):
    """Tài khoản nhận đề nghị, đúng như Access.ba: quản lý quy trình, BA (với quy trình được giao hoặc quy trình mới), quản trị riêng của quy trình cần sửa."""
    tp = ac.tpls.get(prop["tpl"]) if prop["tpl"] else None
    cfg = (tp or {}).get("cfg") or {}
    return [p for p in workflow.people() if p["page"] and (p["manage"] or p["ba_all"] or p["ba"] and (not prop["tpl"] or workflow._in(p, cfg.get("designers")))
                                                           or workflow._in(p, cfg.get("admins")))]


def _same_note(con, iid, tg, note):
    """Bước này đã có lưu ý y hệt đang áp dụng (từ ý khác)."""
    n = " ".join(note.split()).casefold()
    return any(" ".join(r["body"].split()).casefold() == n for r in con.execute(
        "SELECT body FROM ls_notes WHERE tpl=? AND step_id=? AND fp=? AND active=1 AND idea_id<>?", (tg["tpl"], tg["step_id"], tg["fp"], iid)))


def _put_note(con, iid, tg, note, who, now):
    row = {"idea_id": iid, **tg, "body": note, "active": 1, "at": now, "by": who}
    con.execute(f"INSERT OR REPLACE INTO ls_notes({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))


def _log(con, iid, who, now, action, before, after, reason=""):
    con.execute("INSERT INTO ls_audit(idea_id,at,by,action,before,after,reason) VALUES(?,?,?,?,?,?,?)",
                (iid, now, who, action, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), reason))


@router.post("/ideas/{iid}")
def decide(iid: int, body: dict, user=Depends(current_user), request: Request = None):
    """Xử lý ban đầu: ack (ghi nhận) | ask (hỏi thêm người gửi) | improve (đề nghị cải tiến) | dup (trùng ý into) | reject (không áp dụng) | reopen.
    Đi tiếp từ ý đã xét: propose (kind edit / new, chờ BA). Duyệt thành lưu ý: draft | approve | reject | build | reopen | verify (xác minh lại lưu ý) | stop (ngừng áp dụng) | merge (gộp vào lưu ý của ý into).
    ack kèm event = true và task / step / level (xem lessons_share.put_event): đưa luôn vào giải pháp của sự kiện mà bài gắn với, cùng câu chữ text.
    ack kèm share = true, text: chia sẻ luôn câu chữ đó ở Thư viện; chữ có vẻ còn thông tin riêng thì chưa lưu mà trả found, gửi lại kèm pii_ok.
    dry = true với approve / verify / merge / dup / propose: chỉ kiểm tra và trả nội dung xem trước, không lưu."""
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")               # giữ khoá ghi từ lúc đọc: hai người cùng bấm thì người sau thấy kết quả của người trước
        return _decide(con, iid, body, user, request)


@router.post("/posts/{pid}/ack")
def ack_all(pid: int, body: dict, user=Depends(current_user), request: Request = None):
    """Ghi nhận nhiều ý của một bài trong một lượt: items = [{id, rev, share, text}]."""
    return _many(pid, "ack", body, user, request)


@router.post("/posts/{pid}/reject")
def reject_all(pid: int, body: dict, user=Depends(current_user), request: Request = None):
    """Không áp dụng nhiều ý của một bài với cùng lý do và phản hồi: items = [{id, rev}], reason, reply."""
    return _many(pid, "reject", body, user, request)


@router.post("/posts/{pid}/reopen")
def reopen_all(pid: int, body: dict, user=Depends(current_user), request: Request = None):
    """Đưa nhiều ý của một bài về chờ duyệt: items = [{id, rev}]."""
    return _many(pid, "reopen", body, user, request)


@router.post("/posts/{pid}/read")
def read_post(pid: int, request: Request, user=Depends(current_user)):
    """Bài chỉ có điểm tốt / chưa tốt: đánh dấu đã đọc và báo người gửi một lần."""
    post = lessons_ai._post(pid, user, act=True)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute(f"SELECT COUNT(*) n FROM ls_ideas i WHERE i.post_id=? AND NOT ({lessons_form.READ})", (pid,)).fetchone()["n"]:
            raise HTTPException(409, "Bài này còn ý chờ duyệt. Tải lại để xem")
        if con.execute("INSERT OR IGNORE INTO ls_told(post_id,n,at) VALUES(?,0,?)", (pid, lessons._now())).rowcount:
            lessons_share.note_sender(request, post, user["username"], "Bài học bạn gửi đã được xem")
    return {"ok": True}


def _many(pid, act, body, user, request):
    """Xử lý nhiều ý của một bài. Một ý không được thì không ghi ý nào."""
    lessons_ai._post(pid, user, act=True)
    items = body.get("items")
    if not isinstance(items, list) or not items or len(items) > 100 or not all(isinstance(x, dict) and type(x.get("id")) is int for x in items):
        raise HTTPException(400, "Chọn ít nhất một ý")
    same = {k: body.get(k) for k in ("pii_ok", "reason", "reply")}
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        have = {r["id"] for r in con.execute("SELECT id FROM ls_ideas WHERE post_id=?", (pid,))}
        if {x["id"] for x in items} - have:
            raise HTTPException(400, "Có ý không thuộc bài này")
        found = {str(x["id"]): r["found"] for x in items if (r := _decide(con, x["id"], {**x, "action": act, **same}, user, request)).get("found")}
        if found:
            con.rollback()                           # còn chữ cần xem lại: chưa ghi nhận ý nào
            request.state.live = None
            return {"ok": False, "found": found}
    return {"ok": True, "n": len(items)}


def _decide(con, iid, body, user, request):
    act = body.get("action")
    if act not in ACTS:
        raise HTTPException(400, "Thao tác không hợp lệ")
    publish = act in ("approve", "verify")
    text = _str(body, "note", NOTE_LEN, "Nhập lưu ý cho người làm" if publish else "")
    reason = _str(body, "reason", REASON_LEN, {"reject": "Nhập lý do từ chối", "ask": "Nhập điều cần người gửi bổ sung", "build": "Nhập ghi chú cho người xây dựng quy trình",
                                                "stop": "Nhập lý do ngừng áp dụng"}.get(act, ""))
    reply = _str(body, "reply", REASON_LEN)          # chỉ với reject: phản hồi người gửi đọc được; reason vẫn là ghi chú nội bộ
    pub, to_ev = (act == "ack" and body.get(k) is True for k in ("share", "event"))
    share = _str(body, "text", lessons_share.LEN, "Nhập nội dung chia sẻ") if pub or to_ev else ""
    found = _personal(text or share) if publish or share else []
    who, now = user["username"], lessons._now()
    idea, rv, note, post, fresh = _open(con, iid, body)
    ac = Access(user)
    cur, prop = _cur(idea, rv, note, post), con.execute("SELECT * FROM ls_proposals WHERE idea_id=?", (iid,)).fetchone()
    if not _can(ac, act, idea, post, cur, prop):
        raise HTTPException(403, "Bạn không có quyền xét ý này")
    st = idea["state"]
    if fresh and act == "approve" and st == "pending" and idea["src"]:
        raise HTTPException(409, "Duyệt ý này trước, rồi mới thêm lưu ý vào bước")
    if fresh and _locked(idea, prop):
        raise HTTPException(409, "BA đã tiếp nhận đề nghị này nên không rút hay đổi được nữa")
    if not fresh or not _fit(act, idea, note, ac.tpls, prop):
        raise HTTPException(409, "Ý này vừa được người khác xử lý hoặc sửa. Tải lại để xem kết quả mới nhất")
    old = note if act in ("verify", "stop") else rv if rv and rv["step_id"] else idea
    before = _snap(st, note["body"] if act in ("verify", "stop") else rv["note"] if rv else idea["note"], old)
    tg = _pick(ac, body) if publish or act == "draft" and body.get("step_id") else None
    if publish:
        if body.get("confirm") is not True and (act == "verify" or _must_confirm(ac, idea, rv, tg)):
            raise HTTPException(400, "Đọc hướng dẫn hiện hành của bước rồi tích xác nhận đúng bước")
        if _same_note(con, iid, tg, text):
            raise HTTPException(409, "Bước này đang có lưu ý giống hệt. Gộp ý này vào lưu ý đó, hoặc sửa lại câu chữ")
        if body.get("dry") is True:
            return _preview(ac, tg, text, found)
        if found and body.get("pii_ok") is not True:
            raise HTTPException(400, "Lưu ý có vẻ còn thông tin cá nhân: " + ", ".join(found[:5]))
        _put_note(con, iid, tg, text, who, now)
    elif act == "merge":
        into = _merge_into(con, ac, idea, rv, body)
        if body.get("dry") is True:
            return {"ok": True, "preview": {"quote": idea["quote"], "note": into["body"], "target": _target(ac.tpls, into)}}
        con.execute("INSERT INTO ls_merges(idea_id,into_id,at,by) VALUES(?,?,?,?)", (iid, into["idea_id"], now, who))
    elif act == "dup":
        org = _dup_into(con, ac, idea, body)
        if body.get("dry") is True:
            return {"ok": True, "preview": {"quote": idea["quote"], "into": org}}
        con.execute("INSERT INTO ls_merges(idea_id,into_id,at,by) VALUES(?,?,?,?)", (iid, org["id"], now, who))
    elif act == "propose":
        pr = _proposal(ac, body, idea)
        ba = _bas(ac, pr)
        if body.get("dry") is True:
            return {"ok": True, "preview": {**_prop(ac, {**pr, "at": now, "by": who}, workflow._names()), "to": [p["name"] for p in ba]}}
        _put_prop(con, iid, pr, now, who)
        workflow.lesson_live(request, "Có đề nghị về quy trình chờ BA xử lý", [p["username"] for p in ba if p["username"] != who], "lsr")
    elif act == "build":
        _put_prop(con, iid, _build_prop(idea, rv, post, reason), now, who)
    elif act == "reject" and reply:
        con.execute("INSERT INTO ls_replies(idea_id,kind,body,at,by) VALUES(?,'info',?,?,?)", (iid, reply, now, who))
    elif act == "ask":
        con.execute("INSERT INTO ls_replies(idea_id,kind,body,at,by) VALUES(?,'ask',?,?,?)", (iid, reason, now, who))
        workflow.lesson_live(request, "Người quản lý cần bạn bổ sung một ý trong bài học đã gửi", [post["username"]] if post["username"] != who else [])
    elif act == "reopen":
        con.execute("DELETE FROM ls_merges WHERE idea_id=?", (iid,))
        con.execute("DELETE FROM ls_proposals WHERE idea_id=?", (iid,))
        con.execute("UPDATE ls_shares SET active=0 WHERE idea_id=?", (iid,))     # ghi nhận lại thì người xét chọn lại có chia sẻ hay không
        lessons_share.drop_event(con, iid)
    elif act == "ack" and share:
        if found and body.get("pii_ok") is not True:
            return {"ok": False, "found": found}
        if pub:
            lessons_share.put(con, iid, share, True, who, now)
    elif act == "stop":
        con.execute("UPDATE ls_notes SET active=0, stopped=?, stopped_by=?, stop_reason=? WHERE idea_id=?", (now, who, reason, iid))
    new = {"draft": st, "approve": "approved", "verify": "approved", "stop": "approved", "reject": "rejected", "build": "build", "reopen": "pending", "merge": "merged",
           "ack": "noted", "ask": "ask", "improve": "improve", "dup": "dup", "propose": "build"}[act]
    keep = publish or act == "draft"             # còn lại: giữ nguyên bản nháp đang có
    t2 = tg if keep else rv and rv["step_id"] and {k: rv[k] for k in TARGET} or None
    n2 = text if keep else rv["note"] if rv else None
    row = {"idea_id": iid, "rev": (rv["rev"] if rv else 0) + 1, **(t2 or dict.fromkeys(TARGET)), "note": n2,
           "reason": reason or (None if act in ("reopen", "approve", "merge", "ack", "improve", "dup") else rv and rv["reason"]), "at": now, "by": who}
    con.execute(f"INSERT OR REPLACE INTO ls_reviews({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
    con.execute("UPDATE ls_ideas SET state=? WHERE id=?", (new, iid))
    after = _snap(new, text, tg) if keep else {**_snap(new, into["body"], into), "into": into["idea_id"]} if act == "merge" else {**before, "state": new}
    if act == "dup":
        after["into"] = org["id"]
    if act == "propose":
        after.update(kind=pr["kind"], ptpl=pr["tpl"], title=pr["title"])
    _log(con, iid, who, now, act, before, after, reason)
    if to_ev:
        lessons_share.put_event(con, iid, post, share, user, body)
        _log(con, iid, who, now, "event", after, after, share)
    if st in ("pending", "ask") and new not in ("pending", "ask"):
        lessons_share.tell(con, request, post, who)
    if act == "approve":
        lessons_share.note_sender(request, post, who, "Một ý bạn góp đã thành lưu ý cho người làm quy trình")
    return {"ok": True, "state": new, "rev": row["rev"]}


@router.post("/mine/ideas/{iid}")
def supply(iid: int, body: dict, request: Request, user=Depends(current_user)):
    """Người gửi bổ sung cho ý được hỏi thêm; ý quay lại chờ xét. Bài gốc giữ nguyên văn, phần bổ sung lưu riêng ở ls_replies."""
    text, who, now = _str(body, "body", 3000, "Nhập phần bổ sung"), user["username"], lessons._now()
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        idea = con.execute("SELECT i.* FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id WHERE i.id=? AND p.username=?", (iid, who)).fetchone()
        if not idea:                                 # ý của người khác và ý không có trả giống nhau
            raise HTTPException(404, "Không tìm thấy ý của bạn")
        rv = con.execute("SELECT * FROM ls_reviews WHERE idea_id=?", (iid,)).fetchone()
        if idea["state"] != "ask" or rv["rev"] != body.get("rev"):
            raise HTTPException(409, "Ý này không còn chờ bổ sung hoặc câu hỏi vừa đổi. Tải lại để xem")
        con.execute("INSERT INTO ls_replies(idea_id,kind,body,at,by) VALUES(?,'reply',?,?,?)", (iid, text, now, who))
        con.execute("UPDATE ls_reviews SET rev=rev+1, reason=NULL, at=?, by=? WHERE idea_id=?", (now, who, iid))
        con.execute("UPDATE ls_ideas SET state='pending' WHERE id=?", (iid,))
        b = _snap("ask", rv["note"] or "", dict(rv) if rv["step_id"] else None)
        _log(con, iid, who, now, "reply", b, {**b, "state": "pending"}, text)
        workflow.lesson_live(request, "Người gửi đã bổ sung một ý trong bài học", [rv["by"]] if rv["by"] != who else [], "lsp")
    return {"ok": True}


# ---------------------------------------------------------------------------
# BA xử lý đề nghị
# ---------------------------------------------------------------------------
def _result(ac, body, need):
    """Quy trình / bước của kết quả: không bắt buộc, trừ khi báo đã áp dụng thực tế. Chỉ là liên kết để tra, không ghi gì vào quy trình."""
    code = body.get("tpl")
    if not code:
        if need:
            raise HTTPException(400, "Đã áp dụng thực tế thì chọn quy trình đã áp dụng")
        return {"rtpl": None, "rver": None, "rstep_id": None, "rstep_name": None}
    tp = ac.tpls.get(code) if isinstance(code, str) else None
    if not tp or tp["active"] != 1 or not workflow.can_view(ac.user, tp):
        raise HTTPException(400, "Chọn quy trình đang mở mà bạn được xem")
    if body.get("ver") != tp["ver"]:
        raise HTTPException(409, "Quy trình vừa được sửa. Tải lại rồi kiểm tra trước khi lưu")
    s = lessons_ai._step(tp, body["step_id"])[1] if body.get("step_id") else None
    if body.get("step_id") and not s:
        raise HTTPException(400, "Bước này không có trong quy trình")
    return {"rtpl": code, "rver": tp["ver"], "rstep_id": s["id"] if s else None, "rstep_name": s["name"] if s else None}


@router.post("/ideas/{iid}/proposal")
def ba_step(iid: int, body: dict, user=Depends(current_user), request: Request = None):
    """BA xử lý đề nghị. action: accept (tiếp nhận) | start | hold (hoãn) | resume | take (nhận thay người phụ trách) | decline | finish | apply (đã đóng, nay áp dụng thật).
    reason = lý do hoãn / từ chối và result = kết quả: người góp ý đọc được. note = ghi chú nội bộ. applied = đã áp dụng thực tế.
    Không sửa hay phát hành quy trình, không đụng tới phiếu."""
    act = body.get("action")
    if act not in BA_STEPS:
        raise HTTPException(400, "Thao tác không hợp lệ")
    reason = _str(body, "reason", REASON_LEN, {"hold": "Nhập lý do tạm hoãn", "decline": "Nhập lý do từ chối"}.get(act, ""))
    memo, who, now = _str(body, "note", REASON_LEN), user["username"], lessons._now()
    result = _str(body, "result", REASON_LEN, "Nhập kết quả cụ thể" if act == "finish" else "")
    if act == "finish" and not isinstance(body.get("applied"), bool):
        raise HTTPException(400, "Chọn đã áp dụng thực tế hay chỉ đóng đề nghị")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")               # hai BA cùng bấm: người sau thấy kết quả của người trước
        ac, p = Access(user), con.execute("SELECT * FROM ls_proposals WHERE idea_id=?", (iid,)).fetchone()
        p = p and dict(p)
        if not p or not ac.ba(p):                    # không có và không được phép trả cùng một câu, để không dò được
            raise HTTPException(403, "Bạn không có quyền xử lý đề nghị này")
        idea, rv, _, post, fresh = _open(con, iid, body)
        st = p["status"] or "wait"
        if not fresh or idea["state"] not in BA_STATES or st not in BA_STEPS[act][0]:
            raise HTTPException(409, f"Đề nghị này đang ở bước “{BA[st]}” hoặc vừa được người khác xử lý. Tải lại để xem mới nhất")
        if act not in ac.ba_acts(p):
            raise HTTPException(409, "Đề nghị này đã được ghi nhận áp dụng" if act == "apply" else "Bạn đang phụ trách đề nghị này" if act == "take" else
                                f"{workflow._names().get(p['owner'], p['owner'])} đang phụ trách đề nghị này. Bấm Nhận thay trước khi xử lý")
        up = {"status": BA_STEPS[act][1] or (p["back"] if act == "resume" else st)}
        if act in ("accept", "take") or act == "decline" and st == "wait":
            up["owner"] = who
        if act == "accept":
            up["got_at"] = now
        elif act == "start":
            up["start_at"] = now
        elif act == "hold":
            up.update(back=st, reply=reason)
        elif act == "resume":
            up.update(back=None, reply=None)
        elif act == "decline":
            up.update(back=None, reply=reason, end_at=now)
        elif act in ("finish", "apply"):
            real = act == "apply" or body["applied"]
            up.update(_result(ac, body, real))
            if real and p["kind"] == "edit" and up["rtpl"] == p["tpl"] and up["rver"] == p["tver"] and body.get("confirm") is not True:
                raise HTTPException(400, "Quy trình chưa có phiên bản mới từ lúc đề nghị. Tích xác nhận nếu thay đổi đã áp dụng theo cách khác")
            if act == "finish":
                up.update(result=result, end_at=now)
            elif result:
                up["result"] = result
            if real:
                up.update(applied=1, applied_at=now)
        con.execute(f"UPDATE ls_proposals SET {','.join(k + '=?' for k in up)} WHERE idea_id=?", (*up.values(), iid))
        new = up["status"] if up["status"] in BA_STATES else "build"
        con.execute("UPDATE ls_ideas SET state=? WHERE id=?", (new, iid))
        con.execute("UPDATE ls_reviews SET rev=rev+1 WHERE idea_id=?", (iid,))
        b = _snap(idea["state"], rv["note"], dict(rv) if rv["step_id"] else None)
        _log(con, iid, who, now, "ba_" + act, {**b, "ba": st}, {**b, "state": new, "ba": up["status"], "memo": memo, **({"applied": True} if up.get("applied") else {})}, reason or result)
        if up.get("applied"):
            lessons_share.note_sender(request, post, who, "Đề xuất từ ý bạn góp đã được áp dụng vào quy trình")
    return {"ok": True, "state": new, "status": up["status"], "rev": rv["rev"] + 1}
