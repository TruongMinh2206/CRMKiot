"""Xoá bài góp đã bị từ chối, khôi phục được trong 30 ngày, và danh sách mục Từ chối ở Bài gửi.

Bài xoá được chuyển nguyên vẹn (bài, ý, lịch sử, trả lời…) sang ls_trash dưới dạng JSON, nên không nơi nào còn đọc hay đếm thấy bài đó:
người gửi trở lại là chưa gửi. Khôi phục ghi lại đúng số bài, số ý cũ.

Chỉ xoá cả bài, không xoá lẻ từng ý; chỉ khi mọi ý phải xét của bài đều bị từ chối (lessons_review.NO) và không ý nào đang được dùng ở nơi khác.
Quyền: quản trị và người quản lý bài của mọi phòng (lesson_all). Trưởng phòng chỉ từ chối.
"""
import json
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException

from . import db, lessons, lessons_ai, lessons_review, workflow
from .main_auth import can, current_user

router = APIRouter(prefix="/api/wf/lessons")

DAYS = 30
BY_POST = ("ls_ai", "ls_told")
BY_IDEA = ("ls_reviews", "ls_notes", "ls_audit", "ls_merges", "ls_replies", "ls_shares", "ls_useful", "ls_proposals")


def allowed(user):
    return can(user, "lesson_all")


def _need(user):
    if not allowed(user):
        raise HTTPException(403, "Chỉ quản trị hoặc người quản lý bài của mọi phòng được xoá bài")


def _old():
    return workflow._iso(workflow._now() - timedelta(days=DAYS))


def purge(con):
    """Bỏ hẳn các bài đã xoá quá 30 ngày."""
    con.execute("DELETE FROM ls_trash WHERE at<?", (_old(),))


def listing():
    """Các bài đã xoá còn khôi phục được, mới xoá trước."""
    names, out = workflow._names(), []
    for r in db.rows("SELECT * FROM ls_trash WHERE at>=? ORDER BY at DESC, post_id DESC", (_old(),)):
        d = json.loads(r["data"])
        p, no = d["ls_posts"][0], "; ".join(" ".join(i["quote"].split()) for i in d["ls_ideas"] if i["state"] in ("rejected", "dup"))
        out.append({"id": r["post_id"], "name": p["name"], "text": no[:200], "at": r["at"], "by": names.get(r["by"], r["by"])})
    return out


def refused(user, rows, hits, see, tpls, whole):
    """Mục Từ chối: mỗi bài một thẻ, gồm các ý bị từ chối. Bài còn ý được duyệt thì chỉ ý bị từ chối nằm ở đây và không xoá được."""
    ac, posts, may = lessons_review.Access(user, tpls), {p["id"]: p for p in rows}, allowed(user)
    ideas = {p["id"]: [r for _, r in hits[p["id"]] if r["refused"]] for p in rows}
    acts = {x["id"]: x for x in lessons_review.cards([r for L in ideas.values() for r in L], posts, ac)}
    out = []
    for p in rows:
        every = [r for _, r in hits[p["id"]]] if p["id"] in whole else []
        out.append({"post_id": p["id"], "name": p["name"], "where": lessons._where(see, p)[1], "del": p["id"] in whole and may,
                    "good": sum(r["grp"] == "good" and not r["refused"] for r in every), "bad": sum(r["grp"] == "bad" and not r["refused"] for r in every),
                    "ideas": [{"id": r["id"], "rev": acts[r["id"]]["rev"], "text": r["quote"], "again": "reopen" in acts[r["id"]]["acts"]} for r in ideas[p["id"]]]})
    return out


def _log(con, pid, who, action):
    for i in con.execute(lessons_review.IDEAS + " WHERE i.post_id=?", (pid,)).fetchall():
        if i["refused"]:
            rv = con.execute("SELECT * FROM ls_reviews WHERE idea_id=?", (i["id"],)).fetchone()
            b = lessons_review._snap(i["state"], rv["note"] if rv else "", dict(rv) if rv and rv["step_id"] else None)
            lessons_review._log(con, i["id"], who, lessons._now(), action, b, b)


@router.post("/posts/{pid}/trash")
def trash(pid: int, user=Depends(current_user)):
    """Xoá một bài đã bị từ chối."""
    _need(user)
    lessons_ai._post(pid, user, act=True)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        purge(con)
        L = [dict(r) for r in con.execute(lessons_review.IDEAS + " WHERE i.post_id=?", (pid,)).fetchall()]
        must = [r for r in L if not r["rd"]]
        if not must or not all(r["refused"] for r in must):
            raise HTTPException(409, "Chỉ xoá được bài đã bị từ chối. Tải lại để xem kết quả mới nhất")
        mine = "SELECT id FROM ls_ideas WHERE post_id=?"
        if con.execute(f"SELECT 1 FROM ls_to_event WHERE idea_id IN ({mine})", (pid,)).fetchone() or \
                con.execute(f"SELECT 1 FROM ls_notes WHERE active=1 AND idea_id IN ({mine})", (pid,)).fetchone():
            raise HTTPException(409, "Bài này có ý đang dùng trong sự kiện hoặc quy trình. Gỡ ý đó ra trước khi xoá")
        if con.execute(f"SELECT 1 FROM ls_merges WHERE into_id IN ({mine}) AND idea_id NOT IN ({mine})", (pid, pid)).fetchone():
            raise HTTPException(409, "Có bài khác được đánh dấu trùng với bài này. Xoá bài đó trước")
        _log(con, pid, user["username"], "trash")
        q = {"ls_posts": "id=?", "ls_ideas": "post_id=?", **dict.fromkeys(BY_POST, "post_id=?"), **dict.fromkeys(BY_IDEA, f"idea_id IN ({mine})")}
        data = {t: [dict(r) for r in con.execute(f"SELECT * FROM {t} WHERE {w}", (pid,)).fetchall()] for t, w in q.items()}
        if not data["ls_posts"]:
            raise HTTPException(404, "Không tìm thấy bài")
        con.execute("INSERT OR REPLACE INTO ls_trash(post_id,at,by,data) VALUES(?,?,?,?)", (pid, lessons._now(), user["username"], json.dumps(data, ensure_ascii=False)))
        for t in (*BY_IDEA, *BY_POST, "ls_ideas", "ls_posts"):      # ý xoá sau cùng: các bảng theo ý còn cần danh sách ý
            con.execute(f"DELETE FROM {t} WHERE {q[t]}", (pid,))
    return {"ok": True}


@router.post("/trash/{pid}/restore")
def restore(pid: int, user=Depends(current_user)):
    """Khôi phục nguyên vẹn một bài đã xoá trong 30 ngày."""
    _need(user)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        r = con.execute("SELECT * FROM ls_trash WHERE post_id=? AND at>=?", (pid, _old())).fetchone()
        if not r:
            raise HTTPException(404, "Bài này đã được khôi phục hoặc đã quá 30 ngày")
        data = json.loads(r["data"])
        p, own = data["ls_posts"][0], {i["id"] for i in data["ls_ideas"]}
        if con.execute("SELECT 1 FROM ls_posts WHERE id=? OR username=? AND scope_key=? AND hash=?", (pid, p["username"], p["scope_key"], p["hash"])).fetchone():
            raise HTTPException(409, "Người gửi đã gửi lại đúng bài này nên không cần khôi phục")
        if any(m["into_id"] not in own and not con.execute("SELECT 1 FROM ls_ideas WHERE id=?", (m["into_id"],)).fetchone() for m in data["ls_merges"]):
            raise HTTPException(409, "Bài này được đánh dấu trùng với một bài khác cũng đã xoá. Khôi phục bài đó trước")
        for t, L in data.items():
            for x in L:
                con.execute(f"INSERT INTO {t}({','.join(x)}) VALUES({','.join('?' * len(x))})", tuple(x.values()))
        con.execute("DELETE FROM ls_trash WHERE post_id=?", (pid,))
        _log(con, pid, user["username"], "restore")
    return {"ok": True}
