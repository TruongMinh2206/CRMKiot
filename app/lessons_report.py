"""Báo cáo một đợt góp bài học (người quản lý) và Kho bài học (mọi người). Chỉ đọc kết quả đã lưu: không gọi AI, không ghi gì.

Gom vấn đề lặp lại (_themes) cố ý bảo thủ, thà để rời còn hơn gom nhầm. Hai ý chỉ vào cùng một nhóm khi:
  - LB AI gắn cùng một bước, hoặc cùng chưa gắn bước nào; VÀ
  - câu nêu vấn đề trùng phần lớn chữ có nghĩa (SAME) và ít nhất 2 chữ; VÀ
  - giống nhau về chữ đổi nghĩa (chưa / không, thiếu / thừa, muộn / sớm…) và con số.
Mỗi ý mới phải giống MỌI ý đã có trong nhóm. Riêng ý đã được người duyệt gộp (ls_merges) thì luôn chung nhóm với ý đích.
Nhóm chỉ để đếm và xem; không hợp nhất, xoá hay duyệt ý nào.
Số người = số tài khoản khác nhau, một người nêu nhiều lần vẫn là một.

Thư viện có hai loại: ý đã ghi nhận được chia sẻ (app/lessons_share.py), cả công ty đều đọc được; và lưu ý đang áp dụng, đúng ID và nội dung bước
hiện tại, của bước mà người đó xem được. Một ý vừa chia sẻ vừa đang áp dụng chỉ hiện một lần. Không trả bài gốc hay trích dẫn; riêng người quản lý
được bài gốc có thêm số bài để truy ngược.
"""
import re
import unicodedata

from fastapi import APIRouter, Depends, HTTPException

from . import db, lessons, lessons_ai, lessons_form, lessons_review, lessons_share, workflow
from .main_auth import current_user

router = APIRouter(prefix="/api/wf/lessons")

SAME = 0.6
RULE = "Gom khi LB AI gắn cùng bước, câu nêu vấn đề trùng phần lớn chữ có nghĩa và không trái nghĩa. Cùng bước nhưng khác vấn đề thì để riêng. " \
       "Ý đã được người duyệt gộp thì đếm chung. Đây chỉ là gợi ý để đếm, có thể sót ý diễn đạt khác; từng ý vẫn được giữ và duyệt riêng."
_FILLER = set("và là thì mà bị được rất quá của do vì nên cho các những một này đó ở tại trong khi với để có cũng lại đã đang sẽ hơi khá bởi nữa".split())
_TURN = {w: k for k, ws in {"không": "không chưa chẳng quên đừng", "thiếu": "thiếu hụt", "thừa": "thừa dư", "muộn": "muộn trễ chậm", "sớm": "sớm nhanh",
                            "nhiều": "nhiều", "ít": "ít", "tăng": "tăng", "giảm": "giảm", "đủ": "đủ", "đúng": "đúng", "sai": "sai nhầm", "hết": "hết", "còn": "còn",
                            "trước": "trước", "sau": "sau"}.items() for w in ws.split()}


# ---------------------------------------------------------------------------
# Gom vấn đề
# ---------------------------------------------------------------------------
def _sig(text):
    """Câu nêu vấn đề → (chữ có nghĩa, chữ đổi nghĩa và con số)."""
    w = re.findall(r"\w+", re.sub(r"\[[^\]]*\]", " ", unicodedata.normalize("NFC", text or "").lower()))
    return {x for x in w if x not in _FILLER and x not in _TURN and not x.isdecimal()}, {_TURN.get(x, x) for x in w if x in _TURN or x.isdecimal()}


def _same(a, b):
    both = a[0] & b[0]
    return a[1] == b[1] and len(both) >= 2 and len(both) >= SAME * len(a[0] | b[0])


def _themes(items):
    """items: [(khoá bước, câu vấn đề, dữ liệu)] → các nhóm dữ liệu."""
    groups = []
    for key, text, x in items:
        s = _sig(text)
        g = next((g for g in groups if g[0] == key and all(_same(s, o) for o in g[1])), None)
        if not g:
            groups.append(g := (key, [], []))
        g[1].append(s)
        g[2].append(x)
    return [g[2] for g in groups]


def _join(groups, into):
    """Nhập các nhóm mà người duyệt đã gộp ý với nhau. into: {ý đã gộp: ý đích}."""
    for a, b in into.items():
        ga, gb = (next((g for g in groups if any(x["id"] == i for x in g)), None) for i in (a, b))
        if ga and gb and ga is not gb:
            gb += ga
            groups.remove(ga)
    return groups


# ---------------------------------------------------------------------------
# Báo cáo đợt
# ---------------------------------------------------------------------------
STATES = {**{k: lessons_review.STATES[k] for k in ("pending", "read", "ask", "noted", "improve")}, "approved": "Đang áp dụng",
          **{k: lessons_review.STATES[k] for k in ("stale", "merged", "dup", "build", "done", "declined", "rejected")}, "stopped": "Ngừng áp dụng"}


def _state(x):
    ap = x["applied"]
    if x.get("read"):
        return "read"
    return x["state"] if x["state"] != "approved" or not ap else "stopped" if not ap["active"] else "stale" if ap["target"]["stale"] else "approved"


def _count(L, keys):
    return {k: n for k in keys if (n := sum(x["st"] == k for x in L))}


@router.get("/rounds/{rid}/report")
def report(rid: int, dept: str = "", user=Depends(current_user)):
    """Đợt, phòng và bài gửi trong phạm vi được xem lấy đúng như trang Tổng hợp; bài tự do ngoài đợt không tính."""
    if lessons._scope(user) == set():             # người chỉ tạo đợt: xem tiến độ gửi ở Tổng hợp, không có số liệu từ nội dung bài
        raise HTTPException(403, "Bạn chưa được phân quyền xem bài của đợt này")
    S = lessons.collect(str(rid), dept, user)
    posts = {p["id"]: p for p in S["posts"]}
    runs = {r["post_id"]: r for r in db.rows("SELECT post_id, status, mock FROM ls_ai") if r["post_id"] in posts}
    done = {i for i, r in runs.items() if r["status"] == "done"}
    raw = [r for r in db.rows("SELECT * FROM ls_ideas ORDER BY post_id, no") if r["post_id"] in posts]
    have = done | {r["post_id"] for r in raw}                                  # bài đã có ý: LB AI tách, hoặc người gửi viết theo nhóm
    ac, props = lessons_review.Access(user), lessons_review._by("ls_proposals", [r["id"] for r in raw])
    L = []
    for r, x in zip(raw, lessons_review.cards(raw, posts, ac)):
        p, ap, mg = posts[r["post_id"]], x["applied"], x.get("merged")
        hidden = x["hidden"] or bool(r["step_id"] and not x["link"])           # gắn quy trình người xem không được xem: chỉ biết trạng thái
        # cards không phân biệt "đã ngừng" khi đích bị ẩn; trạng thái chung vẫn đúng là đã duyệt
        L.append({"id": x["id"], "post_id": p["id"], "user": p["username"], "name": p["name"], "dept": p["dept"], "quote": x["quote"], "issue": x["issue"],
                  "st": _state(x), "hidden": hidden, "target": None if hidden else (ap or mg or {}).get("target") or x["link"], "kind": x["status"],
                  "new_name": x["new_name"], "ba": ((x["prop"] or {}).get("body") or x["reason_out"]) if x["state"] == "build" else None, "note": (ap or mg or {}).get("note"),
                  "merged_off": bool(mg) and not mg["active"], "real": r["state"] == "done" and lessons_review.real(ac.tpls, props.get(r["id"])),
                  "at": x.get("ok_at"),
                  "key": (r["tpl"], r["step_id"]) if r["step_id"] else None})
    themes = []
    for g in _join(_themes([(x["key"], x["issue"], x) for x in L]), {m["idea_id"]: m["into_id"] for m in db.rows("SELECT * FROM ls_merges")}):
        tg = {(x["target"]["tpl"], x["target"]["step_id"]): x["target"] for x in g if x["target"]}
        themes.append({"title": g[0]["issue"], "people": len({x["user"] for x in g}), "times": len(g), "targets": list(tg.values()),
                       "hidden": any(x["hidden"] for x in g), "states": _count(g, STATES), "ids": [x["id"] for x in g]})
    themes.sort(key=lambda t: (-t["people"], -t["times"]))
    people = {i: t["people"] for t in themes for i in t["ids"]}
    items = [{k: v for k, v in x.items() if k not in ("user", "key")} | {"people": people[x["id"]]} for x in L]
    st = ["done" if i in have else runs[i]["status"] if i in runs else "" for i in posts]
    return {"round": S["round"], "rounds": [{k: r[k] for k in ("id", "title", "closed")} for r in S["rounds"]], "depts": S["depts"],
            "posts": {"n": len(posts), "todo": sum(s != "done" for s in st), "error": st.count("error"), "empty": len(done - {x["post_id"] for x in L})},
            "states": [{"key": k, "name": n, "n": sum(x["st"] == k for x in L)} for k, n in STATES.items()], "ideas": len(L), "res": S["res"],
            "applied_tpls": len({x["target"]["tpl"] for x in L if x["st"] == "approved" and x["target"]}), "hidden": sum(x["hidden"] for x in L),
            "mock": sum(bool(runs[i]["mock"]) for i in done), "themes": themes, "items": items, "rule": RULE}


# ---------------------------------------------------------------------------
# Kho bài học
# ---------------------------------------------------------------------------
def _ticket_steps(user, tpls):
    """Bước của các phiếu đang mở mà người này xem được: ngoài nhóm được xem quy trình vẫn thấy lưu ý của bước đó, như khi mở phiếu."""
    if not tpls:
        return set()
    out, ppl = set(), workflow.people()
    for t in db.rows(f"SELECT * FROM wf_tickets WHERE status='open' AND tpl IN ({','.join('?' * len(tpls))})", tuple(tpls)):
        tp = tpls[t["tpl"]]
        st = workflow._cur(workflow._load(t), workflow.steps_of(t, tp))
        if st and workflow.visible(user, t, st, ppl, tp):
            out.add((t["tpl"], st["id"], lessons_ai._fp(st)))
    return out


def _visible(user, tpls):
    """Lưu ý đang áp dụng mà người này xem được: bước của quy trình họ được xem, hoặc của phiếu đang mở họ thấy được."""
    notes = [n for n in db.rows("SELECT * FROM ls_notes WHERE active=1 ORDER BY at DESC, idea_id DESC") if lessons_review._live(tpls, n)]
    seen = {c for c in {n["tpl"] for n in notes} if workflow.can_view(user, tpls[c])}
    mine = _ticket_steps(user, {n["tpl"]: tpls[n["tpl"]] for n in notes if n["tpl"] not in seen})
    return [n for n in notes if n["tpl"] in seen or (n["tpl"], n["step_id"], n["fp"]) in mine]


@router.get("/library")
def library(user=Depends(current_user)):
    ac = lessons_review.Access(user)
    posts = {r["idea_id"]: r for r in db.rows("SELECT i.id idea_id, p.* FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id")}
    out = lessons_share.shared(user, ac)
    for n in _visible(user, ac.tpls):
        i, s = lessons_ai._step(ac.tpls[n["tpl"]], n["step_id"])
        x = {"note": n["body"], "tpl": n["tpl"], "tpl_name": ac.tpls[n["tpl"]]["name"], "step_id": n["step_id"], "step_no": i + 1, "step_name": s["name"]}
        p = posts.get(n["idea_id"])
        if n["idea_id"] in out:
            out[n["idea_id"]].update(x)
            continue
        out[n["idea_id"]] = {"id": n["idea_id"], **x, "at": n["at"][:10], **({"post_id": p["id"]} if p and ac.source(p) else {})}
    return {"items": lessons_share.useful(user, list(out.values())), "left": lessons_share.left_by_event(ac), "rejected": lessons_share.rejected(user, ac)}


# ---------------------------------------------------------------------------
# Bài của tôi: từng ý đi tới đâu
# ---------------------------------------------------------------------------
MINE = {"sent": "Đã gửi", "pending": "Chờ duyệt", "read": "Đã xem", "applied": "Đã áp dụng", "merged": "Đã gộp", "build": "Chờ BA xử lý", "rejected": "Từ chối",
        "got": "BA đã tiếp nhận", "doing": "BA đang thực hiện", "hold": "BA tạm hoãn", "done": "BA đã xử lý xong", "ba_applied": "Đã áp dụng vào quy trình", "declined": "BA không thực hiện",
        "ask": "Cần bạn bổ sung", "noted": "Đã duyệt", "improve": "Đang đề nghị cải tiến", "dup": "Trùng ý khác",
        "paused": "Tạm ngừng, chờ kiểm tra lại", "stopped": "Ngừng áp dụng"}


def stats(username):
    """Số bài đã gửi, số ý, số ý được ghi nhận và số ý thực sự áp dụng của một người. Ý đã gộp tính theo ý gốc, ý trùng không tính thêm."""
    tpls, notes, props = lessons_review._all_tpls(), lessons_review._by_all("ls_notes"), lessons_review._by_all("ls_proposals")
    L = db.rows("""SELECT i.id, i.state, m.into_id FROM ls_ideas i JOIN ls_posts p ON p.id=i.post_id LEFT JOIN ls_merges m ON m.idea_id=i.id WHERE p.username=?""", (username,))
    root = lambda r: r["into_id"] if r["state"] == "merged" and r["into_id"] else r["id"]  # noqa: E731
    live = lambda r: lessons_review.real(tpls, props.get(r["id"])) if r["state"] == "done" else \
        r["state"] in ("approved", "merged") and lessons_review._live(tpls, notes.get(root(r)))  # noqa: E731
    return {"posts": db.one("SELECT COUNT(*) n FROM ls_posts WHERE username=?", (username,))["n"], "ideas": len(L),
            "noted": len({root(r) for r in L if r["state"] in lessons_share.KEPT}), "applied": len({root(r) for r in L if live(r)})}


def _ba_for_sender(user, tpls, p):
    """Tiến độ và kết quả của BA cho người góp ý: không kèm tên BA, nội dung đề nghị hay ghi chú nội bộ; quy trình chỉ nêu tên khi họ được xem."""
    st, tp = p["status"], tpls.get(p["rtpl"])
    x = {"times": lessons_review._times(p), "reply": p["reply"] if st in ("hold", "declined") else None, "result": p["result"] if st == "done" else None,
         "applied": lessons_review.real(tpls, p)}
    if st == "done" and tp and tp["active"] == 1 and workflow.can_view(user, tp):
        i, s = lessons_ai._step(tp, p["rstep_id"])
        x.update(tpl=tp["code"], tpl_name=tp["name"], step_no=i + 1 if s else None, step_name=s["name"] if s else None)
    return x


@router.get("/mine/{pid}")
def my_post(pid: int, user=Depends(current_user)):
    """Trạng thái từng ý trong bài của chính người hỏi. Chỉ trả câu trích từ bài đó, trạng thái, và lưu ý công khai nếu họ xem được ở kho;
    với đề nghị ở chỗ BA thì thêm các mốc, kết quả và lý do viết cho người góp ý. Không trả lý do nội bộ, ghi chú BA, người duyệt, hay bất cứ gì của ý / bài khác."""
    p = db.one("SELECT id FROM ls_posts WHERE id=? AND username=?", (pid, user["username"]))
    if not p:                                        # bài người khác và bài không có trả giống nhau
        raise HTTPException(404, "Không tìm thấy bài của bạn")
    tpls = lessons_review._all_tpls()
    seen = {n["idea_id"] for n in _visible(user, tpls)}
    run, out = db.one("SELECT status FROM ls_ai WHERE post_id=?", (pid,)), []
    L = db.rows(f"""SELECT i.id, i.no, i.quote, i.state, i.grp, ({lessons_form.READ}) rd, m.into_id, (SELECT rev FROM ls_reviews v WHERE v.idea_id=i.id) rev
                   FROM ls_ideas i LEFT JOIN ls_merges m ON m.idea_id=i.id WHERE i.post_id=? ORDER BY i.no""", (pid,))
    props, pub, evs = (lessons_review._by(t, [r["id"] for r in L]) for t in ("ls_proposals", "ls_shares", "ls_to_event"))
    seen_post = pid in lessons_review.told()
    done = bool(L) or bool(run) and run["status"] == "done"
    for r in L:
        n = db.one("SELECT * FROM ls_notes WHERE idea_id=?", (r["into_id"] or r["id"],)) if r["state"] in ("approved", "merged") else None
        st = r["state"] if r["state"] not in ("approved", "merged") else "stopped" if not n or not n["active"] else \
            "paused" if not lessons_review._live(tpls, n) else "merged" if r["state"] == "merged" else "applied"
        p = props.get(r["id"]) if st in lessons_review.BA_STATES else None
        if p and p["status"] and p["status"] != "wait":
            st = "ba_applied" if lessons_review.real(tpls, p) else p["status"]
        if r["rd"]:                                  # điểm tốt / chưa tốt chỉ để đọc, không có kết quả xét
            st = "read" if seen_post else "sent"
        x = {"no": r["no"], "quote": r["quote"], "status": st, "label": MINE[st]}
        if p and p["status"] and p["status"] != "wait":
            x["ba"] = _ba_for_sender(user, tpls, p)
        if r["grp"]:
            x["grp"] = r["grp"]
        if r["state"] in lessons_share.LIVE:
            if r["id"] in pub and pub[r["id"]]["active"]:
                x["shared"] = pub[r["id"]]["body"]    # câu chữ mọi người đang đọc ở Thư viện
            if r["id"] in evs:
                x["event"] = True                     # đã đưa vào bài học của sự kiện
        if th := db.rows("SELECT kind, body, at FROM ls_replies WHERE idea_id=? ORDER BY id", (r["id"],)):
            x["thread"] = th                         # câu hỏi thêm và phần đã bổ sung; không kèm tên người hỏi
        if st == "ask":
            x.update(id=r["id"], rev=r["rev"])
        if st in ("applied", "merged") and n["idea_id"] in seen:
            i, s = lessons_ai._step(tpls[n["tpl"]], n["step_id"])
            x.update(note=n["body"], tpl_name=tpls[n["tpl"]]["name"], step_no=i + 1, step_name=s["name"])
        out.append(x)
    return {"status": "done" if done else "sent", "label": "" if done else MINE["sent"], "ideas": out}
