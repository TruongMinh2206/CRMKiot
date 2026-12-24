"""Bài học liên quan đến đâu: quy trình (nhiều quy trình, mỗi quy trình nhiều bước), sự kiện, công việc chung (phòng ban, chủ đề).

Chỉ đọc nguồn đang có (wf_templates, events), không ghi ngược. Không bắt buộc: bài không gắn liên kết vẫn gửi được.
  - Gửi lên: {"procs": [{"tpl", "steps": [ID bước]}], "event": id, "work": {"dept", "topic"}} — chỉ có mã, tên do máy chủ tự tra.
  - Nháp giữ nguyên mã người viết chọn (shape). Lúc gửi mới kiểm quyền và lưu kèm tên lúc gửi (resolve).
  - Khi đọc, tên quy trình / sự kiện người xem không có quyền được thay bằng {"hidden": true} (view). Gửi mã không có quyền thì báo lỗi
    chung, không nói quy trình / sự kiện đó có tồn tại hay không.
"""
from fastapi import HTTPException

from . import db, events, workflow

MAX_PROCS, MAX_STEPS, MAX_TOPIC = 10, 40, 160


def _bad():
    return HTTPException(400, "Liên kết gửi lên không đúng dạng — tải lại trang rồi thử lại")


def shape(v):
    """Chỉ kiểm hình dạng, bỏ phần trống. Trả None khi chưa chọn gì."""
    if v in (None, {}):
        return None
    if not isinstance(v, dict) or not isinstance(v.get("procs") or [], list) or not isinstance(v.get("work") or {}, dict):
        raise _bad()
    out, seen = {}, set()
    for p in v.get("procs") or []:
        st = p.get("steps") or [] if isinstance(p, dict) else None
        if not isinstance(st, list) or not all(isinstance(s, str) and len(s) < 80 for s in st) or not isinstance(p.get("tpl"), str) \
                or not p["tpl"] or len(p["tpl"]) > 80 or p["tpl"] in seen or len(st) > MAX_STEPS:
            raise _bad()
        seen.add(p["tpl"])
        out.setdefault("procs", []).append({"tpl": p["tpl"], "steps": list(dict.fromkeys(st))})
    if len(seen) > MAX_PROCS:
        raise HTTPException(400, f"Chọn tối đa {MAX_PROCS} quy trình cho một bài")
    if v.get("event") not in (None, "", 0):
        if type(v["event"]) is not int or not 0 < v["event"] < 2 ** 53:
            raise _bad()
        out["event"] = v["event"]
    w = v.get("work") or {}
    dept, topic = w.get("dept") or "", w.get("topic") or ""
    if not isinstance(dept, str) or not isinstance(topic, str) or len(dept) > 40:
        raise _bad()
    if len(topic.strip()) > MAX_TOPIC:
        raise HTTPException(400, f"Chủ đề tối đa {MAX_TOPIC} ký tự")
    if dept.strip() or topic.strip():
        out["work"] = {"dept": dept.strip().upper(), "topic": topic.strip()}
    return out or None


def depts():
    return [*events.DEPTS, *sorted({p["dept"] for p in workflow.people()} - set(events.DEPTS) - {""})]


def _sees_events(user):
    return "events" in (user.get("pages") or [])


def _round_events(user):
    """Sự kiện gắn với đợt mà người này được mời: tên đã hiện sẵn trong đợt nên được chọn, kể cả khi không có trang Sự kiện."""
    return {r["event_id"] for r in db.rows("""SELECT DISTINCT r.event_id FROM ls_rounds r JOIN ls_members m ON m.round_id=r.id
                                              WHERE m.username=? AND r.event_id IS NOT NULL""", (user["username"],))}


def options(user, rnd=None):
    """Những gì người này được chọn, và sự kiện điền sẵn theo đợt (chỉ khi sự kiện còn trong CRM)."""
    ev = db.rows("SELECT id, name, date FROM events ORDER BY COALESCE(NULLIF(date,''),'9999') DESC, id DESC")
    if not _sees_events(user):
        mine = _round_events(user)
        ev = [e for e in ev if e["id"] in mine]
    eid = rnd and rnd["event_id"]
    has = any(e["id"] == eid for e in ev)
    return {"tpls": [{"code": t["code"], "name": t["name"], "grp": t["grp"] or "", "steps": [{"id": s["id"], "name": s["name"]} for s in t["steps"] if s.get("id")]}
                     for t in workflow.templates() if workflow.can_view(user, t)],
            "events": ev, "depts": depts(), "prefill": {"event": eid} if has else None,
            "note": "Sự kiện của đợt này không còn trong CRM nên chưa điền sẵn liên kết." if rnd and rnd["event_name"] and not has else ""}


def resolve(user, v):
    """Kiểm quyền và ghép tên lúc gửi. Có mục không hợp lệ thì báo lỗi, không tự bỏ hay tự đổi sang mục khác."""
    v = shape(v)
    if not v:
        return None
    out = {}
    for p in v.get("procs") or []:
        t = workflow.template(p["tpl"])
        if not t or not t["active"] or not workflow.can_view(user, t):
            raise HTTPException(400, "Có quy trình đã chọn không còn dùng hoặc bạn không được xem — bỏ quy trình đó rồi gửi lại")
        by = {s["id"]: (i, s) for i, s in enumerate(t["steps"], 1) if s.get("id")}
        if set(p["steps"]) - set(by):
            raise HTTPException(400, f"Có bước đã chọn không thuộc quy trình “{t['name']}” — chọn lại bước rồi gửi")
        out.setdefault("procs", []).append({"tpl": t["code"], "name": t["name"], "ver": t["ver"],
                                            "steps": [{"id": s, "no": by[s][0], "name": by[s][1]["name"]} for s in sorted(p["steps"], key=lambda s: by[s][0])]})
    if v.get("event"):
        e = db.one("SELECT id, name FROM events WHERE id=?", (v["event"],)) if _sees_events(user) or v["event"] in _round_events(user) else None
        if not e:
            raise HTTPException(400, "Sự kiện đã chọn không còn hoặc bạn không được xem — chọn lại rồi gửi")
        out["event"] = {"id": e["id"], "name": e["name"]}
    if v.get("work"):
        if v["work"]["dept"] and v["work"]["dept"] not in depts():
            raise HTTPException(400, "Phòng ban đã chọn không có trong CRM — chọn lại rồi gửi")
        out["work"] = v["work"]
    return out


def key(v):
    """Phần liên kết trong dấu nhận bài trùng: cùng chữ nhưng gắn nơi khác là bài khác."""
    if not v:
        return ""
    return repr((sorted((p["tpl"], tuple(s["id"] for s in p["steps"])) for p in v.get("procs") or []), (v.get("event") or {}).get("id"),
                 sorted((v.get("work") or {}).items())))


class Viewer:
    """Che tên theo quyền của người đang xem. Dùng một lần cho cả danh sách bài để không tra lại quyền từng bài."""

    def __init__(self, user, tpls):
        self.user, self.tpls, self.ok = user, tpls, {}
        self.events = None if user and _sees_events(user) else _round_events(user) if user else set()

    def tpl(self, code):
        if code not in self.ok:
            t = self.tpls.get(code)
            self.ok[code] = bool(self.user) and (workflow.can_view(self.user, t) if t else workflow.is_manager(self.user))
        return self.ok[code]

    def link(self, v, round_event=None):
        if not v:
            return None
        out = {}
        if v.get("procs"):
            out["procs"] = [{"tpl": p["tpl"], "name": p["name"], "steps": [{"no": s["no"], "name": s["name"]} for s in p["steps"]]} if self.tpl(p["tpl"]) else {"hidden": True}
                            for p in v["procs"]]
        if v.get("event"):
            i = v["event"]["id"]
            out["event"] = dict(v["event"]) if self.user and (self.events is None or i in self.events or i == round_event) else {"hidden": True}
        if v.get("work"):
            out["work"] = v["work"]
        return out
