"""Thao tác của Trợ lý ảo LB (đặt phòng, giao việc, cập nhật việc, việc chăm sóc khách, ghi chú khách, khách tiềm năng).

Trợ lý KHÔNG tự ghi dữ liệu. Khi Claude gọi một công cụ thao tác, CRM chỉ soạn "đề xuất" (bảng ai_actions, trạng thái
pending) và hiện thẻ xác nhận cho người hỏi. Người hỏi bấm Xác nhận thì CRM mới gọi đúng API sẵn có của trang tương ứng,
bằng chính phiên đăng nhập của họ — nên mọi kiểm tra quyền, trùng lịch… giống hệt khi họ tự bấm trên giao diện.
"""
import json
import re
from datetime import date, datetime, timedelta

import httpx
from fastapi import HTTPException

from . import db, reports, work
from .main_auth import COOKIE, team_names, task_key, is_admin, sees_customers

EXPIRE_MIN = 30


def _fold(s):
    import unicodedata
    s = unicodedata.normalize("NFD", (s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _person(q):
    P = work.people()
    f = _fold(q).strip()
    exact = [p for p in P if f in (_fold(p["username"]), _fold(p["name"]))]
    if exact:
        return exact
    words = f.split()
    return [p for p in P if words and all(w in _fold(p["name"] + " " + p["username"]) for w in words)]


def _one_person(q):
    found = _person(q or "")
    if not found:
        raise ValueError(f"Không thấy nhân sự nào tên '{q}'")
    if len(found) > 1:
        raise ValueError("Có nhiều người khớp tên '" + q + "': " + ", ".join(f"{p['name']} ({p['username']}, {p['dept']})" for p in found[:8])
                         + " — hỏi lại người dùng là ai")
    return found[0]


def _customer(user, q):
    names = team_names(user)
    s = None if names is None else (names[0] if len(names) == 1 else names)
    q = (q or "").strip()
    found = reports.search_customers(q, s, 8, full=sees_customers(user))   # như ô tìm khách: không có trang về khách thì không tìm theo SĐT
    exact = [c for c in found if _fold(c["name"]) == _fold(q) or c["code"].lower() == q.lower()]
    if exact:
        return exact[0]
    if not found:
        raise ValueError(f"Không thấy khách nào khớp '{q}' (trong phạm vi khách anh/chị được xem)")
    if len(found) > 1:
        raise ValueError("Có nhiều khách khớp: " + "; ".join(f"{c['name']} ({c['code']})" for c in found[:6]) + " — hỏi lại người dùng khách nào")
    return found[0]


def _day(s):
    s = (s or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        raise ValueError("Ngày phải dạng YYYY-MM-DD")
    return s


def _hm(s):
    m = re.fullmatch(r"(\d{1,2})(?:[:hg](\d{2})?)?", (s or "").strip().lower())
    if not m:
        raise ValueError("Giờ phải dạng HH:MM")
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if h > 23 or mi > 59:
        raise ValueError("Giờ không hợp lệ")
    return f"{h:02d}:{mi:02d}"


def _dmy(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}"


# ---------------------------------------------------------------------------
# Soạn đề xuất: trả về (tóm tắt các dòng, method, path, body)
# ---------------------------------------------------------------------------
def p_book_room(user, title, date_, start, end=None, room=None, attendees=None, note=None, repeat_weeks=1):
    d, s = _day(date_), _hm(start)
    e = _hm(end) if end else (datetime.strptime(s, "%H:%M") + timedelta(hours=1)).strftime("%H:%M")
    rooms = db.rows("SELECT * FROM rooms WHERE active=1 ORDER BY position, id")
    if not rooms:
        raise ValueError("Chưa có phòng họp nào")
    r = None
    if room:
        r = next((x for x in rooms if _fold(room) in _fold(x["name"])), None)
        if not r:
            raise ValueError("Không thấy phòng '" + room + "'. Các phòng: " + ", ".join(x["name"] for x in rooms))
    cands = [r] if r else rooms
    free = None
    for x in cands:
        clash = db.one("SELECT title, booked_name, start_at, end_at FROM room_bookings WHERE room_id=? AND status='ok' AND start_at<? AND end_at>?",
                       (x["id"], f"{d}T{e}", f"{d}T{s}"))
        if not clash:
            free = x
            break
    if not free:
        c = clash
        raise ValueError(f"{cands[0]['name']} đã có lịch trùng: “{c['title']}” {c['start_at'][11:]}–{c['end_at'][11:]} ({c['booked_name']}). "
                         "Gợi ý người dùng chọn giờ khác" + (" hoặc phòng khác" if len(rooms) > 1 else ""))
    wk = max(1, min(12, int(repeat_weeks or 1)))
    lines = [f"Đặt {free['name']}", f"{_dmy(d)} · {s}–{e}" + (f" · lặp {wk} tuần" if wk > 1 else ""), f"Nội dung: {title}"]
    if attendees:
        lines.append(f"Người tham gia: {attendees}")
    return lines, "POST", "/api/rooms/book", {"room_id": free["id"], "title": title, "date": d, "start": s, "end": e,
                                              "attendees": attendees or "", "note": note or "", "repeat": wk}


def p_cancel_room(user, date_, start=None, title=None):
    d = _day(date_)
    rows = db.rows("""SELECT b.*, r.name room FROM room_bookings b JOIN rooms r ON r.id=b.room_id
                      WHERE b.status='ok' AND substr(b.start_at,1,10)=? ORDER BY b.start_at""", (d,))
    if not is_admin(user):
        rows = [b for b in rows if b["booked_by"] == user["username"]]
    if start:
        s = _hm(start)
        rows = [b for b in rows if b["start_at"][11:16] == s]
    if title:
        rows = [b for b in rows if _fold(title) in _fold(b["title"])] or rows
    if not rows:
        raise ValueError(f"Không thấy lịch phòng họp nào của anh/chị ngày {_dmy(d)}" + (f" lúc {start}" if start else ""))
    if len(rows) > 1:
        raise ValueError("Có nhiều lịch: " + "; ".join(f"{b['start_at'][11:16]} {b['title']} ({b['room']})" for b in rows[:6]) + " — hỏi lại lịch nào")
    b = rows[0]
    return [f"Huỷ lịch {b['room']}", f"{_dmy(d)} · {b['start_at'][11:16]}–{b['end_at'][11:16]}", f"Nội dung: {b['title']}"], \
        "POST", "/api/rooms/book", {"id": b["id"], "cancel": 1}


def p_assign_work(user, assignee, title, due, difficulty=1, hours=1, note=None):
    p = _one_person(assignee)
    due = (due or "").strip().replace(" ", "T")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(T\d{1,2}:\d{2})?", due):
        raise ValueError("Hạn phải dạng YYYY-MM-DD hoặc YYYY-MM-DD HH:MM")
    diff = max(1, min(5, int(difficulty or 1)))
    hrs = float(hours or 1)
    me = p["username"] == user["username"]
    lines = [("Tự tạo việc cho mình" if me else f"Giao việc cho {p['name']} ({p['dept']})"), f"Việc: {title}",
             f"Hạn: {_dmy(due[:10])}" + (f" {due[11:]}" if "T" in due else " (giờ hạn mặc định của phòng)"),
             f"Độ khó L{diff} · {hrs:g} giờ chuẩn"]
    if note:
        lines.append(f"Ghi chú: {note}")
    return lines, "POST", "/api/work", {"assignee": p["username"], "title": title, "due_at": due, "difficulty": diff, "hours": hrs,
                                        "note": note or ""}


ACT_LABEL = {"accept": "Nhận việc", "done": "Báo hoàn thành", "pause": "Tạm dừng", "resume": "Làm tiếp",
             "approve": "Duyệt", "revise": "Trả lại cần sửa", "reject": "Không duyệt"}


def p_update_work(user, codes, action, link=None, reason=None, good=False):
    if action not in ACT_LABEL:
        raise ValueError("Thao tác phải là: " + ", ".join(ACT_LABEL))
    if isinstance(codes, str):
        codes = [c.strip() for c in re.split(r"[,\s]+", codes) if c.strip()]
    codes = codes[:30]
    if not codes:
        raise ValueError("Thiếu mã việc")
    items = []
    for c in codes:
        if "-" in c:
            it = db.one("SELECT id, code, title, status, assignee FROM work_items WHERE UPPER(code)=UPPER(?)", (c,))
        else:
            it = db.one("SELECT id, code, title, status, assignee FROM work_items WHERE UPPER(code) LIKE ? ORDER BY id DESC", ("%-" + c.upper(),))
        if not it:
            raise ValueError(f"Không thấy việc mã {c}")
        items.append(it)
    if action in ("revise", "reject") and not (reason or "").strip():
        raise ValueError("Trả lại / không duyệt cần lý do — hỏi người dùng lý do")
    names = {p["username"]: p["name"] for p in work.people()}
    lines = [f"{ACT_LABEL[action]} {len(items)} việc" + (" (đánh dấu hoàn thành tốt)" if action == "approve" and good else "")]
    lines += [f"• {i['code']} — {i['title']} ({names.get(i['assignee'], i['assignee'])}, {work.STATUS.get(i['status'], i['status'])})" for i in items[:10]]
    if len(items) > 10:
        lines.append(f"… và {len(items) - 10} việc khác")
    if link:
        lines.append(f"Link kết quả: {link}")
    if reason:
        lines.append(f"Lý do: {reason}")
    body = {"action": action, "link": link, "reason": reason, "good": bool(good)}
    return lines, "MULTI", [f"/api/work/{i['id']}/act" for i in items], body


TASK_TYPES = {"call": "Gọi điện", "visit": "Ghé thăm", "message": "Nhắn tin", "birthday": "Chúc sinh nhật",
              "reorder": "Nhắc mua lại", "winback": "Kéo lại KH", "debt": "Nhắc công nợ", "other": "Khác"}


def p_customer_task(user, title, due_date, customer=None, type="call"):
    d = _day(due_date)
    c = _customer(user, customer) if customer else None
    t = type if type in TASK_TYPES else "other"
    lines = ["Tạo việc chăm sóc khách (trang Công việc)", f"Việc: {title} · {TASK_TYPES[t]}", f"Hạn: {_dmy(d)}"]
    if c:
        lines.append(f"Khách: {c['name']} ({c['code']})")
    return lines, "POST", "/api/tasks", {"title": title, "type": t, "due_date": d, "customer_id": c["id"] if c else None,
                                         "assigned_to": task_key(user)}


def p_customer_note(user, customer, content):
    c = _customer(user, customer)
    if not (content or "").strip():
        raise ValueError("Thiếu nội dung ghi chú")
    return [f"Ghi chú vào hồ sơ khách {c['name']} ({c['code']})", f"Nội dung: {content.strip()}"], \
        "POST", f"/api/customers/{c['id']}/notes", {"content": content.strip()}


def p_add_lead(user, name, phone=None, product_interest=None, note=None, source=None, next_action=None, next_date=None):
    if not (name or "").strip():
        raise ValueError("Thiếu tên khách")
    if phone:
        dup = db.one("SELECT name, sale FROM leads WHERE REPLACE(phone,' ','')=?", (re.sub(r"\s", "", phone),))
        if dup:
            raise ValueError(f"Số {phone} đã có trong khách tiềm năng: {dup['name']} (sale {dup['sale'] or 'chưa gán'}) — báo người dùng")
    lines = [f"Thêm khách tiềm năng: {name.strip()}"]
    for lb, v in (("SĐT", phone), ("Quan tâm", product_interest), ("Nguồn", source), ("Ghi chú", note), ("Việc tiếp theo", next_action),
                  ("Ngày hẹn", _dmy(next_date) if next_date else None)):
        if v:
            lines.append(f"{lb}: {v}")
    return lines, "POST", "/api/leads", {"name": name.strip(), "phone": phone or "", "product_interest": product_interest or "",
                                         "note": note or "", "source": source or "", "next_action": next_action or "",
                                         "next_date": next_date or None, "status": "new"}


def r_rooms(user, date_):
    d = _day(date_)
    rooms = db.rows("SELECT id, name, capacity FROM rooms WHERE active=1 ORDER BY position, id")
    bk = db.rows("""SELECT b.room_id, b.title, b.booked_name, substr(b.start_at,12,5) s, substr(b.end_at,12,5) e FROM room_bookings b
                    WHERE b.status='ok' AND substr(b.start_at,1,10)=? ORDER BY b.start_at""", (d,))
    return {"date": d, "rooms": [{"name": r["name"], "capacity": r["capacity"],
                                  "booked": [f"{b['s']}–{b['e']} {b['title']} ({b['booked_name']})" for b in bk if b["room_id"] == r["id"]]}
                                 for r in rooms]}


S = {"type": "string"}
ACT_TOOLS = {
    "book_room": (p_book_room, "THAO TÁC: đặt phòng họp (cần người dùng bấm Xác nhận). Không nói phòng thì tự chọn phòng trống. Không nói giờ kết thúc thì 1 tiếng.",
                  {"title": S, "date": {"type": "string", "description": "YYYY-MM-DD"}, "start": {"type": "string", "description": "HH:MM"},
                   "end": {"type": "string", "description": "HH:MM"}, "room": S, "attendees": S, "note": S,
                   "repeat_weeks": {"type": "integer", "description": "lặp hằng tuần, 1–12"}}, ["title", "date", "start"]),
    "cancel_room": (p_cancel_room, "THAO TÁC: huỷ lịch phòng họp của chính người dùng (cần Xác nhận).",
                    {"date": S, "start": {"type": "string", "description": "HH:MM"}, "title": S}, ["date"]),
    "assign_work": (p_assign_work, "THAO TÁC: giao việc nội bộ cho một nhân sự, hoặc tự tạo việc cho mình (cần Xác nhận). "
                    "Độ khó 1–5 (mặc định 1), giờ chuẩn mặc định 1. Hạn bắt buộc.",
                    {"assignee": {"type": "string", "description": "tên hoặc tài khoản người nhận; chính mình thì ghi tài khoản của người hỏi"},
                     "title": S, "due": {"type": "string", "description": "YYYY-MM-DD hoặc YYYY-MM-DD HH:MM"},
                     "difficulty": {"type": "integer"}, "hours": {"type": "number"}, "note": S}, ["assignee", "title", "due"]),
    "update_work": (p_update_work, "THAO TÁC: cập nhật trạng thái một hoặc nhiều việc nội bộ theo mã việc (cần Xác nhận): "
                    "accept = nhận việc, done = báo hoàn thành, pause, resume, approve = duyệt, revise = trả lại cần sửa, reject = không duyệt. "
                    "Muốn duyệt hết việc chờ duyệt của ai thì tra work_tasks (status=review) lấy mã trước.",
                    {"codes": {"type": "array", "items": S, "description": "mã việc, vd HCNS-2612-C011"},
                     "action": {"type": "string", "enum": list(ACT_LABEL)}, "link": S, "reason": S, "good": {"type": "boolean"}}, ["codes", "action"]),
    "create_customer_task": (p_customer_task, "THAO TÁC: tạo việc chăm sóc khách / nhắc việc cho chính người hỏi ở trang Công việc (cần Xác nhận).",
                             {"title": S, "due_date": {"type": "string", "description": "YYYY-MM-DD"}, "customer": {"type": "string", "description": "tên / mã / SĐT khách"},
                              "type": {"type": "string", "enum": list(TASK_TYPES)}}, ["title", "due_date"]),
    "add_customer_note": (p_customer_note, "THAO TÁC: ghi chú vào hồ sơ một khách hàng (cần Xác nhận).",
                          {"customer": S, "content": S}, ["customer", "content"]),
    "add_lead": (p_add_lead, "THAO TÁC: thêm khách tiềm năng (cần Xác nhận).",
                 {"name": S, "phone": S, "product_interest": S, "note": S, "source": S, "next_action": S,
                  "next_date": {"type": "string", "description": "YYYY-MM-DD"}}, ["name"]),
}
READ_TOOLS = {"rooms_schedule": (r_rooms, "Lịch các phòng họp trong một ngày (phòng nào trống, ai đặt giờ nào).", {"date": S}, ["date"])}


def tool_defs():
    return [{"name": n, "description": d, "input_schema": {"type": "object", "properties": p, "required": r}}
            for n, (_, d, p, r) in {**ACT_TOOLS, **READ_TOOLS}.items()]


def _arg(a):
    a = dict(a or {})
    if "date" in a:
        a["date_"] = a.pop("date")
    return a


def run(user, name, args, actions):
    """Gọi từ vòng lặp của trợ lý. Công cụ đọc → trả số liệu; công cụ thao tác → lưu đề xuất, trả lời cho Claude là đang chờ xác nhận."""
    try:
        if name in READ_TOOLS:
            return json.dumps(READ_TOOLS[name][0](user, **_arg(args)), ensure_ascii=False)
        lines, method, path, body = ACT_TOOLS[name][0](user, **_arg(args))
    except (ValueError, TypeError) as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)
    with db.cursor() as con:
        aid = con.execute("INSERT INTO ai_actions(username,tool,summary,method,path,body,status,created) VALUES(?,?,?,?,?,?,'pending',?)",
                          (user["username"], name, json.dumps(lines, ensure_ascii=False), method, json.dumps(path), json.dumps(body, ensure_ascii=False),
                           datetime.now().isoformat(timespec="seconds"))).lastrowid
    actions.append({"id": aid, "lines": lines, "status": "pending"})
    return json.dumps({"status": "ĐÃ SOẠN, CHƯA LÀM — đang chờ người dùng bấm nút Xác nhận trên thẻ bên dưới câu trả lời",
                       "preview": lines}, ensure_ascii=False)


async def execute(request, user, aid, ok):
    a = db.one("SELECT * FROM ai_actions WHERE id=?", (aid,))
    if not a or a["username"] != user["username"]:
        raise HTTPException(404, "Không thấy thao tác này")
    if a["status"] != "pending":
        raise HTTPException(409, "Thao tác này đã " + {"done": "thực hiện", "cancelled": "huỷ", "error": "lỗi"}.get(a["status"], a["status"]))
    if not ok:
        db.rows("UPDATE ai_actions SET status='cancelled', done_at=? WHERE id=?", (datetime.now().isoformat(timespec="seconds"), aid))
        return {"status": "cancelled", "message": "Đã huỷ, không thay đổi gì"}
    if datetime.now() - datetime.fromisoformat(a["created"]) > timedelta(minutes=EXPIRE_MIN):
        db.rows("UPDATE ai_actions SET status='cancelled', result='hết hạn' WHERE id=?", (aid,))
        raise HTTPException(410, f"Đề xuất đã quá {EXPIRE_MIN} phút — hỏi lại trợ lý để soạn mới")
    from .main import app
    paths = json.loads(a["path"])
    paths = paths if isinstance(paths, list) else [paths]
    body = json.loads(a["body"])
    ok_n, errs = 0, []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://crm.local",
                                 cookies={COOKIE: request.cookies.get(COOKIE, "")}, timeout=60) as cl:
        for p in paths:
            r = await cl.post(p, json=body)
            if r.status_code == 200:
                ok_n += 1
            else:
                try:
                    d = r.json().get("detail")
                except Exception:
                    d = r.text[:200]
                errs.append(str(d))
    status = "done" if ok_n and not errs else "error" if not ok_n else "partial"
    msg = ("Đã thực hiện" + (f" {ok_n}/{len(paths)}" if len(paths) > 1 else "")) if ok_n else "Không thực hiện được"
    if errs:
        msg += ": " + "; ".join(dict.fromkeys(errs))[:400]
    db.rows("UPDATE ai_actions SET status=?, result=?, done_at=? WHERE id=?", (status, msg, datetime.now().isoformat(timespec="seconds"), aid))
    return {"status": status, "message": msg}
