"""Cập nhật tức thì giữa các tài khoản (Server-Sent Events).

Mỗi thao tác ghi thành công (POST /api/...) sinh một "sự kiện" {khu vực, ai làm, nội dung}. Trình duyệt nào đang mở CRM
giữ kết nối GET /api/live và nhận ngay sự kiện của những khu vực mình được xem → xoá dữ liệu nhớ tạm, tự tải lại phần đang
xem, và (nếu có nội dung) hiện thông báo nhỏ. Mất kết nối thì trình duyệt hỏi GET /api/live/poll?since=… mỗi 30 giây.

Chỉ chạy trong một tiến trình (uvicorn một worker trên Render) nên giữ sự kiện trong bộ nhớ là đủ.
"""
import asyncio
import json
import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from .main_auth import current_user

router = APIRouter(prefix="/api/live")


def _app_ver():
    """Dấu phiên bản giao diện: đổi khi index.html đổi (mỗi lần triển khai) → trình duyệt đang mở bản cũ tự tải lại."""
    import hashlib
    from pathlib import Path
    try:
        return hashlib.sha256((Path(__file__).parent / "static" / "index.html").read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


APP_VER = _app_ver()
_events = deque(maxlen=300)
_subs = set()
_seq = [int(time.time())]          # bắt đầu theo thời gian để trình duyệt nhận ra máy chủ vừa khởi động lại
_lock = threading.Lock()
_loop = [None]
_hooks = []

# khu vực → các trang được báo (người không có trang nào trong đó thì không nhận). None = mọi người.
AREA_PAGES = {
    "training": {"training"}, "dangbai": {"dangbai"}, "zalo": {"zalo"},
    "rooms": None, "work": None, "ts": None, "tools": None, "settings": None, "kiot": None, "wf": {"workflow"}, "ls": {"workflow"}, "lsr": {"workflow"}, "lsp": {"workflow"}, "rq": None,
    "tasks": {"tasks", "debts", "leads", "customers", "overview"}, "camnghi": {"tasks"}, "todo": {"tasks", "overview"}, "todolead": {"tasks", "kpi"},
    "leads": {"leads"}, "events": {"events"}, "campaign": {"campaign"},
    "customers": {"customers", "sales", "debts", "birthdays", "board", "overview", "trend", "journey"},
    "debts": {"debts"}, "kpi": {"kpi", "board"}, "birthdays": {"birthdays"}, "gifts": {"gifts"},
    "newdata": {"newdata"}, "postrack": {"tasks"}, "launch": {"launch"},
    "debtspv": {"debts"},
}
PATH_AREA = (("/api/training", "training"), ("/api/dangbai", "dangbai"), ("/api/zalo", "zalo"), ("/api/rooms", "rooms"), ("/api/ts", "ts"), ("/api/wkgoal", "wkgoal"), ("/api/work", "work"), ("/api/tasks", "tasks"), ("/api/camnghi", "camnghi"), ("/api/todolead", "todolead"),
             ("/api/leads", "leads"), ("/api/care", "leads"), ("/api/events", "events"), ("/api/campaign", "campaign"), ("/api/customers", "customers"),
             ("/api/debts", "debts"), ("/api/kpi", "kpi"), ("/api/report/birthdays", "birthdays"), ("/api/birthday", "birthdays"),
             ("/api/tools", "tools"), ("/api/files", "tools"), ("/api/sync", "kiot"), ("/api/wf", "wf"), ("/api/rq", "rq"), ("/api/pos", "pos"), ("/api/gifts", "gifts"),
             ("/api/leaddata", "newdata"), ("/api/launch", "launch"))
# khu vực chỉ một nhóm người được nhận (ngoài người được báo trong notify / target), dù có trang: To-do leader — lời BGĐ chấm, nhắc việc
# của trưởng nhóm không gửi tới sale / trưởng nhóm khác (sale cũng có trang Công việc, KPI sale), chỉ BGĐ / quản lý (todo.full)
# Chấm công nợ › Xem trước (debtspv): chuông "Gửi cho sale" / "đã có danh sách xem trước" mang số tiền phạt dự kiến của từng sale / cả công
# ty → chỉ đúng người được báo (notify / target) nhận sự kiện, không ai khác (kể cả người có trang Công nợ)
AREA_WHO = {"todolead": lambda u: u.get("role") == "admin" or bool({"manage", "task_all"} & set(u.get("perms") or [])),
            # Hỗ trợ khách vừa duyệt xong chi phí → vào Việc cần làm của sale phụ trách (pos.on_approved): chỉ người trong notify nhận
            "postrack": lambda u: False,
            # Ra mắt sản phẩm (thông tin sản phẩm chưa ra mắt): ngoài người trong lần ra mắt (notify) chỉ quản trị / quyền launch_edit / BGĐ nhận
            "launch": lambda u: u.get("role") in ("admin", "bgd") or "launch_edit" in (u.get("perms") or []),
            "debtspv": lambda u: False}
SKIP = ("/api/login", "/api/logout", "/api/me", "/api/notif", "/api/ai/ask", "/api/ai/feedback", "/api/ai/action", "/api/live", "/api/export",
        "/api/push", "/api/leaddata/preview",         # Xem trước bảng dán Data khách mới: chỉ đọc
        "/api/debts/score/terms/preview",             # Xem trước nhập hạn nợ (Chấm công nợ): chỉ đọc
        "/api/debts/score/preview/compute")           # Tính lại xem trước đợt sắp chấm: không ghi gì (người khác không cần nút cập nhật)


def _now():
    from .work import now          # giờ Việt Nam (máy chủ Render chạy giờ UTC)
    return now().isoformat(timespec="seconds")


def area_of(path):
    if path.startswith(SKIP):
        return None
    for p, a in PATH_AREA:
        if path.startswith(p):
            return a
    return "settings"


def on_emit(fn):
    _hooks.append(fn)


def bind_loop():
    try:
        _loop[0] = asyncio.get_running_loop()
    except RuntimeError:
        pass


def emit(area, who=None, who_name=None, text=None, target=None, data=None, notify=None):
    """Gọi được từ mọi luồng (kể cả luồng đồng bộ KiotViet). notify: các tài khoản cần hiện thông báo (ngoài target)."""
    with _lock:
        _seq[0] += 1
        ev = {"seq": _seq[0], "area": area, "who": who, "name": who_name, "text": text, "target": target,
              "notify": list(notify or []), "at": _now(), "data": data}
        _events.append(ev)
    for fn in _hooks:
        try:
            fn(ev)
        except Exception:
            pass
    loop = _loop[0]
    if loop:
        for q in list(_subs):
            try:
                loop.call_soon_threadsafe(q.put_nowait, ev)
            except Exception:
                pass
    return ev


def _visible(ev, user):
    if ev.get("target") and ev["target"] == user.get("username") or user.get("username") in (ev.get("notify") or []):
        return True
    who = AREA_WHO.get(ev["area"])
    if who and not who(user):
        return False
    need = AREA_PAGES.get(ev["area"])
    if need is None:
        return True
    return user.get("role") == "admin" or bool(need & set(user.get("pages") or []))


def _since(user, since):
    return [e for e in list(_events) if e["seq"] > since and _visible(e, user)]


@router.get("/poll")
def poll(since: int = 0, user=Depends(current_user)):
    cur = _seq[0]
    if since and since < (_events[0]["seq"] - 1 if _events else cur):
        return {"seq": cur, "reset": True, "events": [], "ver": APP_VER}     # đã quá xa / máy chủ khởi động lại → tải lại toàn bộ
    return {"seq": cur, "events": _since(user, since) if since else [], "ver": APP_VER}


@router.get("")
async def stream(request: Request, since: int = 0, user=Depends(current_user)):
    bind_loop()
    q = asyncio.Queue()
    _subs.add(q)

    async def gen():
        try:
            cur = _seq[0]
            yield f"retry: 5000\nevent: hello\ndata: {json.dumps({'seq': cur, 'ver': APP_VER})}\n\n"
            if since:
                if _events and since < _events[0]["seq"] - 1:
                    yield f"event: reset\ndata: {json.dumps({'seq': cur})}\n\n"
                else:
                    for e in _since(user, since):
                        yield f"id: {e['seq']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    e = await asyncio.wait_for(q.get(), timeout=20)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if _visible(e, user):
                    yield f"id: {e['seq']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
        finally:
            _subs.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})
