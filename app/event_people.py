"""Người phụ trách việc của Sự Kiện Lớn: tài khoản nào giao được, gắn tên gõ tay vào tài khoản, và câu chữ báo ở chuông."""
from datetime import date, timedelta

from . import db, live
from .main_auth import resolve


def short(s, n=80):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def same(s):
    return " ".join(str(s or "").casefold().split())


def due(d, off):
    try:
        return (date.fromisoformat(d) + timedelta(days=int(off or 0))).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def can_open(username):
    """Tài khoản đang mở và vào được trang Sự kiện, không thì None."""
    r = resolve(username) if isinstance(username, str) else None
    return r if r and "events" in r["pages"] else None


def names():
    return {r["username"]: r["display_name"] or r["username"] for r in db.rows("SELECT username, display_name FROM crm_users")}


def accounts():
    """Mọi tài khoản để hiện tên; on = giao việc được."""
    return [{"username": r["username"], "name": r["display_name"] or r["username"], "dept": (r["dept"] or "").upper(), "on": bool(can_open(r["username"]))}
            for r in db.rows("SELECT username, display_name, dept FROM crm_users ORDER BY display_name, username")]


def match(text):
    """Tài khoản ứng với một tên gõ tay (tên hiển thị, tên sale hoặc tên đăng nhập); chỉ nhận khi khớp đúng một người và người đó giao được."""
    if not same(text):
        return None
    hit = [r["username"] for r in db.rows("SELECT username, display_name, sale_name FROM crm_users WHERE COALESCE(active,1)=1")
           if same(text) in {same(v) for v in r.values()}]
    return hit[0] if len(hit) == 1 and can_open(hit[0]) else None


# ---------------------------------------------------------------------------
# Chuông
# ---------------------------------------------------------------------------
def mark(d, off, today):
    """Dấu đã nhắc của một hạn: 'tre:ngày' khi đã trễ, 'gan:ngày' khi đến hạn hôm nay hoặc ngày mai, None khi còn xa. Đổi hạn thì dấu đổi, nhắc lại được."""
    x = due(d, off)
    if not x or x > (today + timedelta(days=1)).isoformat():
        return None
    return ("tre:" if x < today.isoformat() else "gan:") + x


def dm(iso):
    return f"{iso[8:10]}/{iso[5:7]}"


def listing(e, tasks, most=3):
    """“việc” (hạn); … tối đa `most` việc."""
    out = [f"“{short(t['text'], 70)}”" + (f" ({dm(due(e['date'], t['off']))})" if due(e["date"], t["off"]) else "") for t in tasks[:most]]
    return "; ".join(out) + (f" và {len(tasks) - most} việc nữa" if len(tasks) > most else "")


def message(con, head, tasks):
    """Câu báo kèm lưu ý của các việc, quan trọng trước, tối đa 3 câu. Chuông cắt ở 500 ký tự nên rút phần đầu chứ không cắt lưu ý. Bỏ câu đã tích Đã làm và câu đã thành chính việc đó."""
    q = ",".join("?" * len(tasks))
    L = con.execute(f"""SELECT l.body FROM event_lessons l JOIN event_tasks t ON t.id=l.task_id WHERE l.task_id IN ({q}) AND l.done_at IS NULL
                        AND TRIM(l.body)<>TRIM(t.text) ORDER BY l.level DESC, l.id LIMIT 3""", [t["id"] for t in tasks]).fetchall()
    tail = ". Lưu ý: " + "; ".join(short(r["body"], 70) for r in L) if L else ""
    return short(head, 480 - len(tail)) + tail


def title(e):
    """Tên sự kiện trong câu báo, không lặp chữ khi tên đã bắt đầu bằng "Sự kiện"."""
    n = short(e["name"], 60)
    return n if same(n).startswith("sự kiện") else f"sự kiện {n}"


def link(eid, tasks):
    return f"#events?tab=su-kien-lon&ev={eid}" + (f"&task={tasks[0]['id']}" if len(tasks) == 1 else "")


def tell(username, text, url, by=None):
    live.emit("events", (by or {}).get("username"), (by or {}).get("display_name"), text=text, notify=[username], data={"link": url})
