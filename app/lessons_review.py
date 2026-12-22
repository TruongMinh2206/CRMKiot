"""Duyệt từng ý kinh nghiệm (ls_ideas) → lưu ý hiện ở đúng bước của phiếu (ls_notes).

Mỗi ý có kết quả riêng: pending (chờ xét, có thể kèm bản nháp) → approved | rejected | build (chờ xây dựng quy trình) | merged (trùng, gộp
vào lưu ý đang áp dụng của ý khác ở cùng bước; ls_merges). Ý đã gộp không có lưu ý riêng và chỉ gộp được vào ý có lưu ý, nên không gộp vòng.
Đề xuất gốc của LB AI trong ls_ideas không bao giờ bị sửa; phần người duyệt chỉnh nằm ở ls_reviews; mọi quyết định ghi vào ls_audit.
Không ghi vào hướng dẫn, phiên bản quy trình hay phiếu.

Quyền: phải quản lý được bài nguồn (lessons.can_manage_post) VÀ là quản trị của quy trình đích (workflow.is_admin — đúng người được sửa
hướng dẫn bước). Đổi sang quy trình khác thì phải là quản trị của cả nơi cũ lẫn nơi mới. Ý chưa có quy trình đích: từ chối / chuyển chờ
xây dựng cần quyền Quản lý quy trình. Chỉ được xem bài thì không duyệt được.

Lưu ý gắn theo ID bước + dấu nội dung bước (lessons_ai._fp) lúc duyệt. Phiếu chỉ hiện lưu ý khi bước của chính phiên bản phiếu đó có
cùng ID và cùng nội dung: đổi thứ tự vẫn đúng, bước đổi nghĩa hoặc bị bỏ thì tự ẩn cho tới khi được xác minh lại.
"""
import json

from fastapi import APIRouter, Depends, HTTPException

from . import db, lessons, lessons_ai, workflow
from .main_auth import current_user

router = APIRouter(prefix="/api/wf/lessons")

NOTE_LEN, REASON_LEN, MAX_ROWS = 500, 1000, 100
STATES = {"pending": "Chờ xét", "stale": "Cần xác minh lại", "build": "Chờ xây dựng", "approved": "Đã duyệt", "merged": "Đã gộp", "rejected": "Từ chối"}
TARGET = ("tpl", "tver", "step_id", "step_name", "fp")


def _all_tpls():
    return {t["code"]: workflow._tpl_row(t) for t in db.rows("SELECT * FROM wf_templates")}


def for_step(tpl, st):
    """Lưu ý đang áp dụng cho một bước, theo nội dung bước trong phiên bản của phiếu. Chỉ trả chữ đã duyệt, không kèm nguồn."""
    return [r["body"] for r in db.rows("SELECT body FROM ls_notes WHERE tpl=? AND step_id=? AND fp=? AND active=1 ORDER BY at DESC, idea_id DESC",
                                       (tpl, st.get("id"), lessons_ai._fp(st)))]


# ---------------------------------------------------------------------------
# Quyền
# ---------------------------------------------------------------------------
class Access:
    """Quyền của một người trong một lượt gọi: đọc bài nguồn và quản trị quy trình đích."""

    def __init__(self, user, tpls=None):
        self.user, self.tpls = user, tpls or _all_tpls()
        self.adm = {c for c, t in self.tpls.items() if workflow.is_admin(user, t)}
        self.scope, self.mgr = lessons._scope(user), workflow.is_manager(user)

    def source(self, post):
        return lessons.can_manage_post(self.user, post, self.scope, self.adm)

    def edit(self, post, cur):
        """Được chọn đích và duyệt (đích mới còn được kiểm riêng)."""
        return self.source(post) and (cur in self.adm if cur else bool(self.adm))

    def close(self, post, cur):
        """Được từ chối / chuyển chờ xây dựng / mở lại / ngừng áp dụng."""
        return self.source(post) and (cur in self.adm if cur else self.mgr)

    def targets(self):
        return [{"code": c, "name": t["name"], "ver": t["ver"], "steps": [{"id": s["id"], "name": s["name"], "guide": s.get("guide") or ""} for s in t["steps"]]}
                for c, t in self.tpls.items() if c in self.adm and t["active"] == 1]


def _cur(idea, rv, note, post):
    """Quy trình đang gắn: lưu ý đã duyệt → bản nháp → đề xuất của AI → quy trình của phiếu (góp ý)."""
    return note and note["tpl"] or rv and rv["tpl"] or idea["tpl"] or (post["tpl"] if post["kind"] == "improve" else None)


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


def _fits(tpls, idea, rv, note):
    """Ý này gộp được vào lưu ý này: lưu ý còn hiệu lực ở phiên bản quy trình hiện tại, ý gắn đúng bước đó và cùng nội dung bước."""
    r = rv if rv and rv["step_id"] else idea
    return note["idea_id"] != idea["id"] and all(r[k] and r[k] == note[k] for k in ("tpl", "step_id", "fp")) and _live(tpls, note)


def _shown(ac, js):
    """Nội dung trước / sau trong lịch sử; đích là quy trình người xem không được xem thì chỉ còn trạng thái."""
    x = {k: v for k, v in json.loads(js).items() if k != "into"}      # ý đích có thể thuộc bài người này không quản lý
    tp = ac.tpls.get(x["tpl"])
    return {"state": x["state"], "note": "", "tpl_name": None, "step_name": None} if tp and not workflow.can_view(ac.user, tp) else \
        {**x, "tpl_name": tp["name"] if tp else x["tpl"]}


def cards(rows, posts, ac):
    """Các ý để hiển thị: đề xuất gốc của AI, bản nháp, kết quả và người đang xem được làm gì. rows: ls_ideas; posts: {id: bài}."""
    ids = [r["id"] for r in rows]
    rvs, notes, names, logs = _by("ls_reviews", ids), _by("ls_notes", ids), workflow._names(), {}
    if ids:
        for a in db.rows(f"SELECT * FROM ls_audit WHERE idea_id IN ({','.join('?' * len(ids))}) ORDER BY id", tuple(ids)):
            logs.setdefault(a["idea_id"], []).append(a)
    into = {k: v["into_id"] for k, v in _by("ls_merges", ids).items()}
    dest, act = _by("ls_notes", list(set(into.values()))), _targets_for(ac) if any(r["state"] == "pending" for r in rows) and ac.adm else []
    out = []
    for r in rows:
        post, rv, note = posts[r["post_id"]], rvs.get(r["id"]), notes.get(r["id"])
        cur = _cur(r, rv, note, post)
        x = lessons_ai._idea(r, ac.tpls, ac.user)
        x.update(post_id=r["post_id"], rev=rv["rev"] if rv else 0, can_edit=ac.edit(post, cur), can_close=ac.close(post, cur), hidden=False,
                 draft=None, applied=None, reason_out=None, history=[])
        tp = ac.tpls.get(cur)
        if not x["can_edit"]:                                  # đọc được bài nhưng không duyệt được: nói rõ thiếu gì
            x["why_ro"] = "Chỉ xem: bạn chưa là người quản trị của " + (f"quy trình “{tp['name']}”" if tp and workflow.can_view(ac.user, tp) else
                                                                       "quy trình này" if tp else "quy trình nào")
        if tp and not workflow.can_view(ac.user, tp):           # đích là quy trình người này không được xem: chỉ biết trạng thái
            x["hidden"] = True
            out.append(x)
            continue
        if rv:
            x["draft"] = {"note": rv["note"], "target": _target(ac.tpls, rv) if rv["step_id"] else None}
            x["reason_out"] = rv["reason"]
        if r["id"] in into:
            d = dest.get(into[r["id"]])
            on = _live(ac.tpls, d)                 # lưu ý đã ngừng thì không còn công khai, chỉ báo là đã ngừng
            x["merged"] = {"note": d["body"] if on else "", "target": _target(ac.tpls, d) if d else None, "active": on}
        x["can_merge"] = r["state"] == "pending" and x["can_close"] and any(_fits(ac.tpls, r, rv, n) for n in act)
        if note:
            x["applied"] = {"note": note["body"], "active": bool(note["active"]), "target": _target(ac.tpls, note),
                            "stop_reason": note["stop_reason"]}
        x["history"] = [{"at": a["at"], "by": names.get(a["by"], a["by"]), "action": a["action"], "reason": a["reason"],
                         "before": _shown(ac, a["before"]), "after": _shown(ac, a["after"])} for a in logs.get(r["id"], [])]
        out.append(x)
    return out


def _targets_for(ac):
    """Lưu ý còn hiệu lực mà người này được gộp ý khác vào: quản lý được bài nguồn của lưu ý và là quản trị quy trình của nó."""
    notes = [n for n in db.rows("SELECT * FROM ls_notes WHERE active=1 ORDER BY at DESC, idea_id DESC") if n["tpl"] in ac.adm and _live(ac.tpls, n)]
    posts = {p["idea_id"]: p for p in db.rows("SELECT i.id idea_id, p.* FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id JOIN ls_notes n ON n.idea_id=i.id")}
    return [n for n in notes if n["idea_id"] in posts and ac.close(posts[n["idea_id"]], n["tpl"])]


def _bucket(r, note, tpls):
    return "stale" if r["state"] == "approved" and note and note["active"] and _stale(tpls, note) else r["state"]


def _queue(ac, view=False):
    """Các ý người này có quyền xét (view: được xem), mới nhất trước: [(ý, bài, nhóm trạng thái, quy trình đích)]."""
    if not ac.adm and not view:
        return [], {}
    rows = db.rows("SELECT * FROM ls_ideas ORDER BY post_id DESC, no")
    posts = {p["id"]: p for p in db.rows(lessons.POST_SQL + " WHERE p.id IN (SELECT post_id FROM ls_ideas)")}
    rvs, notes = ({r["idea_id"]: r for r in db.rows(f"SELECT * FROM {t}")} for t in ("ls_reviews", "ls_notes"))
    out = []
    for r in rows:
        p, n = posts.get(r["post_id"]), notes.get(r["id"])
        cur = p and _cur(r, rvs.get(r["id"]), n, p)
        if p and (ac.source(p) if view else ac.edit(p, cur)):
            out.append((r, p, _bucket(r, n, ac.tpls), cur))
    return out, posts


def badge(user):
    """Số ý đang chờ người này xét; None = không có quyền duyệt quy trình nào."""
    ac = Access(user)
    return sum(b in ("pending", "stale") for _, _, b, _ in _queue(ac)[0]) if ac.adm else None


@router.get("/ideas")
def queue(state: str = "pending", tpl: str = "", view: int = 0, user=Depends(current_user)):
    """Hàng chờ xét. tpl: mã quy trình đích, '-' = chưa có quy trình. view=1: chỉ xem, cho người quản lý bài gửi chưa được chỉ định duyệt."""
    ac = Access(user)
    view = bool(view) and ac.scope != set()
    if not ac.adm and not view:
        raise HTTPException(403, "Bạn chưa được chỉ định quản trị quy trình nào nên không duyệt được")
    if state not in STATES:
        raise HTTPException(400, "Bộ lọc không hợp lệ")
    Q, posts = _queue(ac, view)
    see = lambda c: not c or c not in ac.tpls or workflow.can_view(ac.user, ac.tpls[c])  # noqa: E731
    if tpl and not see(tpl):
        raise HTTPException(403, "Bạn không được xem quy trình này")
    seen = {c for *_, c in Q if see(c)}
    Q = [q for q in Q if not tpl or (q[3] or "-") == tpl]
    L = [q[0] for q in Q if q[2] == state]
    items = cards(L[:MAX_ROWS], posts, ac)
    mock = {r["post_id"] for r in db.rows("SELECT post_id FROM ls_ai WHERE mock=1")}
    for x in items:
        p = posts[x["post_id"]]
        x.update(mock=x["post_id"] in mock, post_name=p["name"], post_at=p["at"], round_title=p.get("round_title"))
    return {"items": items, "total": len(L), "counts": [{"key": k, "name": n, "n": sum(q[2] == k for q in Q)} for k, n in STATES.items()],
            "tpls": [{"code": c or "-", "name": ac.tpls[c]["name"] if c in ac.tpls else c or "Chưa có quy trình"} for c in sorted(seen, key=lambda c: c or "")],
            "targets": ac.targets(), "readonly": not ac.adm}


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
    L = [n for n in _targets_for(ac) if _fits(ac.tpls, idea, rv, n)] if idea["state"] == "pending" else []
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
        raise HTTPException(403, "Bạn không phải quản trị của quy trình này")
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


def _put_note(con, iid, tg, note, who, now):
    row = {"idea_id": iid, **tg, "body": note, "active": 1, "at": now, "by": who}
    con.execute(f"INSERT OR REPLACE INTO ls_notes({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))


def _log(con, iid, who, now, action, before, after, reason=""):
    con.execute("INSERT INTO ls_audit(idea_id,at,by,action,before,after,reason) VALUES(?,?,?,?,?,?,?)",
                (iid, now, who, action, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), reason))


@router.post("/ideas/{iid}")
def decide(iid: int, body: dict, user=Depends(current_user)):
    """action: draft | approve | reject | build | reopen | verify (xác minh lại lưu ý) | stop (ngừng áp dụng) | merge (gộp vào lưu ý của ý into).
    dry = true với approve / verify / merge: chỉ kiểm tra và trả nội dung xem trước, không lưu."""
    act = body.get("action")
    if act not in ("draft", "approve", "reject", "build", "reopen", "verify", "stop", "merge"):
        raise HTTPException(400, "Thao tác không hợp lệ")
    publish = act in ("approve", "verify")
    text = _str(body, "note", NOTE_LEN, "Nhập lưu ý cho người làm" if publish else "")
    reason = _str(body, "reason", REASON_LEN, {"reject": "Nhập lý do từ chối", "build": "Nhập ghi chú cho người xây dựng quy trình",
                                                "stop": "Nhập lý do ngừng áp dụng"}.get(act, ""))
    found = _personal(text) if publish else []
    who, now = user["username"], lessons._now()
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")               # giữ khoá ghi từ lúc đọc: hai người cùng bấm thì người sau thấy kết quả của người trước
        idea, rv, note, post, fresh = _open(con, iid, body)
        ac = Access(user)
        cur = _cur(idea, rv, note, post)
        if not (ac.edit if act in ("draft", "approve", "verify") else ac.close)(post, cur):
            raise HTTPException(403, "Bạn không có quyền xét ý này")
        st = idea["state"]
        ok = {"draft": st in ("pending", "build"), "approve": st in ("pending", "build"), "reject": st in ("pending", "build"), "build": st == "pending",
              "merge": st == "pending",
              "reopen": st in ("rejected", "build", "merged"), "stop": bool(note and note["active"]), "verify": bool(note and note["active"] and _stale(ac.tpls, note))}[act]
        if not ok or not fresh:
            raise HTTPException(409, "Ý này vừa được người khác xử lý hoặc sửa. Tải lại để xem kết quả mới nhất")
        old = note if act in ("verify", "stop") else rv if rv and rv["step_id"] else idea
        before = _snap(st, note["body"] if act in ("verify", "stop") else rv["note"] if rv else idea["note"], old)
        tg = _pick(ac, body) if publish or act == "draft" and body.get("step_id") else None
        if publish:
            if body.get("confirm") is not True and (act == "verify" or _must_confirm(ac, idea, rv, tg)):
                raise HTTPException(400, "Đọc hướng dẫn hiện hành của bước rồi tích xác nhận đúng bước")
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
        elif act == "reopen":
            con.execute("DELETE FROM ls_merges WHERE idea_id=?", (iid,))
        elif act == "stop":
            con.execute("UPDATE ls_notes SET active=0, stopped=?, stopped_by=?, stop_reason=? WHERE idea_id=?", (now, who, reason, iid))
        new = {"draft": st, "approve": "approved", "verify": "approved", "stop": "approved", "reject": "rejected", "build": "build", "reopen": "pending", "merge": "merged"}[act]
        keep = publish or act == "draft"             # còn lại: giữ nguyên bản nháp đang có
        t2 = tg if keep else rv and rv["step_id"] and {k: rv[k] for k in TARGET} or None
        n2 = text if keep else rv["note"] if rv else None
        row = {"idea_id": iid, "rev": (rv["rev"] if rv else 0) + 1, **(t2 or dict.fromkeys(TARGET)), "note": n2,
               "reason": reason or (None if act in ("reopen", "approve", "merge") else rv and rv["reason"]), "at": now, "by": who}
        con.execute(f"INSERT OR REPLACE INTO ls_reviews({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
        con.execute("UPDATE ls_ideas SET state=? WHERE id=?", (new, iid))
        after = _snap(new, text, tg) if keep else {**_snap(new, into["body"], into), "into": into["idea_id"]} if act == "merge" else {**before, "state": new}
        _log(con, iid, who, now, act, before, after, reason)
    return {"ok": True, "state": new, "rev": row["rev"]}
