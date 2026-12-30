"""Nhắc công nợ tự động (trang Công nợ › khối "Nhắc công nợ tự động").

CRM tự tạo việc "Nhắc công nợ" trong Việc cần làm (bảng tasks) của người phụ trách khi khách có nợ quá hạn
(reports.debt_aging: overdue > 0) — không phải chờ ai bấm "+ Thêm việc" ở gợi ý hay "+ Nhắc nợ" ở trang Công nợ.

* Người nhận: sale hiệu lực của khách trùng tên sale / tên hiển thị của một tài khoản CRM đang mở có trang Công việc (nơi có Việc
  cần làm) → assigned_to = tên việc của tài khoản đó (như main_auth.task_key: tên sale, không có thì tên hiển thị) nên việc hiện ngay
  ở Việc cần làm của họ. Không trùng ("(Chưa gán)", sale đã nghỉ, tên người bán KiotViet không có tài khoản như "Kế toán bán hàng",
  tài khoản không có trang Công việc) → người nhận mặc định do quản lý chọn; chưa chọn thì không tạo việc cho các khách đó (khối cài
  đặt báo số khách chưa có người nhận).
* Mỗi khách tối đa một việc nhắc công nợ đang mở, tháng nào cũng vậy (việc tạo tay / từ gợi ý / trợ lý cũng tính); mỗi tháng tối
  đa một việc (auto_key "debt:<id>:<YYYY-MM>", cùng khoá với nút "+ Nhắc nợ" và gợi ý): làm xong / huỷ / CRM tự đóng trong tháng
  nào (theo done_at) thì tháng đó không nhắc thêm, sang tháng sau mới nhắc lại.
* Chuyển người nhận: việc CRM tạo mà chưa ai giao lại (assigned_to = auto_to, cột ghi người CRM đã giao) khi người nhận đổi (khách
  chuyển sale, đổi người nhận mặc định); và việc khoá "debt:…" đang giao cho tên không ai thấy (sale nghỉ, nút "+ Nhắc nợ" giao cho
  "Kế toán bán hàng") → chuyển sang người nhận hiện tại của khách. Việc đã có người giao lại cho người thấy được thì để yên.
* Tự đóng: việc CRM tạo (created_by = BY) khi khách hết nợ quá hạn; việc người tạo (khoá "debt:…") chỉ khi khách đã trả hết nợ —
  việc kế toán nhắc trước hạn không bị đóng nhầm.
* Bắt đầu từ ngày đặt trong cài đặt (mặc định START: người dùng chốt nhắc ngay từ 25/12/2026); trước ngày đó không tạo / đóng gì.
* Chạy: lúc khởi động và sau mỗi lượt đồng bộ KiotViet thành công (vòng nền ở sync.py; bản thử không tự chạy), hoặc quản lý bấm
  "Tạo việc nhắc ngay" (chạy cả ở bản thử: chỉ ghi DB của CRM). Tính hết trước rồi mới mở một giao dịch ghi ngắn; chạy lại bao
  nhiêu lần cũng không sinh trùng. Không gửi gì ra ngoài (không Zalo, không thông báo đẩy mới): việc nằm ở Việc cần làm, bản tin 8h
  sẵn có tự đếm.
Cài đặt: meta "debt_remind" = {"on": true, "to": "<tên việc của người nhận mặc định>", "from": "YYYY-MM-DD"} (backup.SETTING_KEYS).
"""
import json
import logging
import re
import threading
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import config, db, reports, work                  # work.now() gọi qua module (bài kiểm tra vá work.now)
from .main_auth import current_user, is_mgr

router = APIRouter(prefix="/api")
log = logging.getLogger("debt_remind")

BY = "CRM tự động"               # created_by của việc CRM tạo: không lọt vào "Việc bạn đã nhắc / giao" của ai
START = "2026-12-25"             # ngày bắt đầu tự nhắc mặc định (người dùng chốt: nhắc ngay, không đợi năm sau)
CLOSE_OVER = "CRM tự đóng: khách đã hết nợ quá hạn"
CLOSE_PAID = "CRM tự đóng: khách đã trả hết nợ"
# việc nhắc công nợ đang mở: khoá "debt:<id>:…" (CRM, nút "+ Nhắc nợ", gợi ý) hoặc việc loại Nhắc công nợ gắn khách (giao tay, trợ lý)
OPEN_SQL = """SELECT id, customer_id, auto_key, created_by, assigned_to, auto_to FROM tasks
              WHERE status='open' AND (auto_key LIKE 'debt:%' OR (type='debt' AND customer_id IS NOT NULL))"""
# việc nhắc công nợ đã đóng (xong / huỷ / CRM tự đóng) trong một tháng: tháng đó coi như đã nhắc khách này
DONE_SQL = """SELECT customer_id, auto_key FROM tasks WHERE status<>'open' AND substr(COALESCE(done_at,''),1,7)=?
              AND (auto_key LIKE 'debt:%' OR (type='debt' AND customer_id IS NOT NULL))"""
_lock = threading.Lock()         # lượt sau đồng bộ, lúc khởi động và nút bấm không chạy chồng
_last = {}                       # lần chạy gần nhất (chỉ trong bộ nhớ, để hiện ở trang Công nợ)


def _fold(s):
    """So tên không phân biệt hoa thường / khoảng trắng thừa (tên người bán KiotViet hay dư dấu cách)."""
    return " ".join(str(s or "").casefold().split())


def _date_ok(s):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(s or "")):
        return False
    try:
        date.fromisoformat(s)
    except ValueError:
        return False
    return True


def cfg():
    """Cài đặt đang dùng; chưa đặt / hỏng thì theo mặc định: bật, chưa chọn người nhận, bắt đầu từ START."""
    try:
        v = json.loads(db.get_meta("debt_remind") or "{}")
    except ValueError:
        v = {}
    if not isinstance(v, dict):
        v = {}
    frm = str(v.get("from") or "")
    return {"on": bool(v.get("on", True)), "to": str(v.get("to") or "").strip(), "from": frm if _date_ok(frm) else START}


def _accounts():
    """Tài khoản đang mở thấy được trang Công việc (nơi có Việc cần làm): quản trị, hoặc vai trò có trang 'tasks'."""
    out = []
    for u in db.rows("""SELECT u.username, u.sale_name, u.display_name, u.role, r.name role_name, r.scope, r.pages FROM crm_users u
                        LEFT JOIN roles r ON r.code=u.role WHERE u.active IS NOT 0 ORDER BY u.username"""):
        try:
            pg = json.loads(u["pages"] or "[]")
        except ValueError:
            pg = []
        if u["role"] == "admin" or "tasks" in pg:
            out.append(u)
    return out


def seen():
    """Tên ghi ở assigned_to mà có người thấy ở Việc cần làm (inbox so đúng tên sale / tên hiển thị của tài khoản), kể cả tài khoản
    quản trị gốc đặt bằng biến môi trường (tên hiển thị "Quản trị", không nằm trong crm_users)."""
    return {n for u in _accounts() for n in (u["sale_name"], u["display_name"]) if n} | {"Quản trị"}


def people():
    """Tài khoản CRM đang mở có trang Công việc → ([{value: tên ghi ở assigned_to, label, wide: xem được mọi khách}], {tên đã gập: tên việc}).
    Bảng tên dùng để ghép sale của khách: tên sale ưu tiên hơn tên hiển thị khi hai tài khoản trùng tên."""
    rows = _accounts()
    out, match = {}, {}
    for u in rows:
        shown = u["display_name"] or u["username"]
        key = u["sale_name"] or shown
        out.setdefault(key, {"value": key, "label": shown + (f" · {u['role_name']}" if u["role_name"] else ""),
                             "wide": u["role"] == "admin" or u["scope"] == "all"})
        match.setdefault(_fold(shown), key)
    for u in rows:
        if u["sale_name"]:
            match[_fold(u["sale_name"])] = u["sale_name"]
    return sorted(out.values(), key=lambda p: (not p["wide"], p["label"].casefold())), match


def plan(c=None):
    """Khách đang nợ quá hạn (cả công ty) kèm người nhận việc nhắc; to = None là chưa có người nhận. Chỉ đọc."""
    c = c or cfg()
    lst, match = people()
    to = c["to"] if c["to"] in {p["value"] for p in lst} else ""      # người nhận mặc định đã khoá / đổi tên = chưa chọn
    rows = []
    for x in reports.debt_aging()["rows"]:
        if x["overdue"] <= 0:
            continue
        own = match.get(_fold(x["sale"]))
        rows.append({"id": x["id"], "name": x["name"], "sale": x["sale"], "risk": x["risk"], "own": bool(own), "to": own or to or None})
    return {"rows": rows, "people": lst, "to": to}


def _cid(t):
    """Mã khách của một việc nhắc công nợ: lấy từ khoá "debt:<id>:…", không có thì cột customer_id."""
    k = t["auto_key"] or ""
    if k.startswith("debt:"):
        try:
            return int(k.split(":")[1])
        except (IndexError, ValueError):
            pass
    return t["customer_id"]


def taken(ym):
    """Khách đã có việc nhắc công nợ: đang mở (tháng nào cũng vậy) hoặc tháng ym đã có việc (xong / huỷ cũng tính) — cho gợi ý."""
    out = {_cid(t) for t in db.rows(OPEN_SQL)} | {_cid(t) for t in db.rows(DONE_SQL, (ym,))}
    out |= {_cid(t) for t in db.rows("SELECT customer_id, auto_key FROM tasks WHERE auto_key LIKE ?", (f"debt:%:{ym}",))}
    return out - {None}


def _skip(why):
    return {"created": 0, "closed": 0, "moved": 0, "skipped": why}


def run(auto=False):
    """Tạo việc nhắc cho khách nợ quá hạn chưa có việc, đóng việc đã hết lý do nhắc. auto = vòng nền (lúc khởi động, sau đồng bộ):
    bản thử thì bỏ qua, đang có lượt khác thì thôi. Trả {created, closed, skipped: None | 'test' | 'off' | 'wait' | 'busy'}."""
    if auto and config.TEST_MODE:
        return _skip("test")
    c = cfg()
    if not c["on"]:
        return _skip("off")
    today = work.now().date()                            # ngày giờ Việt Nam (máy chủ chạy giờ UTC): việc tạo lúc 0h–7h không mang hạn hôm qua
    if today.isoformat() < c["from"]:
        return _skip("wait")
    if not (_lock.acquire(blocking=False) if auto else _lock.acquire(timeout=60)):
        return _skip("busy")
    try:
        p = plan(c)                                       # tính hết trước (chỉ đọc), rồi mới mở giao dịch ghi
        has_data = bool(db.one("SELECT 1 x FROM customers LIMIT 1")) and bool(db.one("SELECT 1 x FROM invoices LIMIT 1"))   # chưa nạp dữ liệu: không đóng hàng loạt
        ym, day, now = today.strftime("%Y-%m"), today.isoformat(), work._iso(work.now())
        over = {r["id"] for r in p["rows"]}
        want, vis = {r["id"]: r["to"] for r in p["rows"] if r["to"]}, seen()
        created = closed = moved = 0
        with db.cursor() as con:
            con.execute("BEGIN IMMEDIATE")                # đọc việc đang mở và ghi liền một mạch
            opened = con.execute(OPEN_SQL).fetchall()
            busy = {_cid(t) for t in opened} | {_cid(t) for t in con.execute(DONE_SQL, (ym,))}   # làm xong trong tháng: tháng sau mới nhắc lại
            for t in opened:
                to = want.get(_cid(t))
                if not (t["auto_key"] or "").startswith("debt:") or not to or t["assigned_to"] == to:
                    continue
                # chuyển khi: việc CRM giao mà chưa ai giao lại (assigned_to = auto_to) và người nhận đã đổi (khách chuyển sale, đổi
                # người nhận mặc định), hoặc việc đang nằm ở tên không ai thấy (sale nghỉ, tên người bán KiotViet…). Đã có người giao lại → để yên
                if (t["created_by"] == BY and t["auto_to"] and t["assigned_to"] == t["auto_to"]) or t["assigned_to"] not in vis:
                    con.execute("UPDATE tasks SET assigned_to=?, auto_to=CASE WHEN created_by=? THEN ? ELSE auto_to END WHERE id=?", (to, BY, to, t["id"]))
                    moved += 1
            for r in p["rows"]:
                if not r["to"] or r["id"] in busy:
                    continue
                cur = con.execute("""INSERT OR IGNORE INTO tasks(customer_id,title,type,due_date,assigned_to,auto_to,status,created,created_by,auto_key,priority)
                    VALUES(?,?,'debt',?,?,?,'open',?,?,?,?)""",
                                  (r["id"], f"Nhắc công nợ: {r['name']}", day, r["to"], r["to"], now, BY, f"debt:{r['id']}:{ym}", 2 if r["risk"] else 1))
                created += cur.rowcount
            if has_data:
                keyed = [t for t in opened if (t["auto_key"] or "").startswith("debt:")]   # việc không có khoá "debt:" là việc giao tay: để yên
                hand = sorted({_cid(t) for t in keyed if t["created_by"] != BY} - {None})
                paid = {x["id"] for x in con.execute(
                    f"SELECT id FROM customers WHERE COALESCE(debt,0)<=0.5 AND id IN ({','.join('?' * len(hand))})", hand)} if hand else set()
                for t in keyed:
                    cid = _cid(t)
                    if t["created_by"] == BY:
                        why = CLOSE_OVER if cid not in over else None
                    else:
                        why = CLOSE_PAID if cid in paid else None
                    if why:
                        con.execute("UPDATE tasks SET status='done', done_at=?, result=? WHERE id=?", (now, why, t["id"]))
                        closed += 1
        res = {"created": created, "closed": closed, "moved": moved, "skipped": None}
        _last.clear()
        _last.update(res, at=now, auto=auto, no_owner=sum(1 for r in p["rows"] if not r["to"]))
    finally:
        _lock.release()
    if created or closed or moved:
        log.info("nhắc công nợ: tạo %d việc, đóng %d việc, chuyển %d việc", created, closed, moved)
        if auto:                                          # bấm nút: backup_after_write tự sao lưu + báo trang đang mở
            try:
                from . import backup, live
                backup.save()                             # chỉ máy chủ ổ tạm có DATABASE_URL; VPS / bản thử tự bỏ qua
                live.emit("tasks")                        # không kèm chữ: không chuông, không đẩy; trang đang mở chỉ hiện nút cập nhật
            except Exception:
                log.exception("debt remind notify failed")
    return res


def summary(user, lite=False):
    """Khối cài đặt ở trang Công nợ. Người không có quyền quản lý dữ liệu chỉ nhận trạng thái bật / tắt và ngày bắt đầu.
    lite: dòng trạng thái ở chân bảng trang Công nợ (bật / tắt, lần chạy gần nhất) — không chạy plan() (không tính công nợ cả công ty).
    Lần chạy gần nhất (last) có số toàn công ty (tạo / đóng / chuyển bao nhiêu việc, bao nhiêu khách chưa có người nhận): chỉ quản lý dữ liệu
    nhận đủ; người khác chỉ nhận giờ chạy {at}."""
    c = cfg()
    out = {"on": c["on"], "from": c["from"], "started": work.now().date().isoformat() >= c["from"], "can_edit": is_mgr(user)}
    if lite:
        last = dict(_last) or None
        out["last"] = last if out["can_edit"] or not last else {"at": last.get("at")}
        return out
    if not out["can_edit"]:
        return out
    p = plan(c)
    lab = {x["value"]: x["label"] for x in p["people"]}
    unmatched = {}
    for r in p["rows"]:
        if not r["own"]:
            unmatched[r["sale"]] = unmatched.get(r["sale"], 0) + 1
    out.update(to=c["to"], to_ok=not c["to"] or c["to"] in lab, to_label=lab.get(c["to"], ""), overdue=len(p["rows"]),
               open=len(db.rows(OPEN_SQL)), no_owner=sum(1 for r in p["rows"] if not r["to"]),
               unmatched=sorted(({"sale": s, "n": n} for s, n in unmatched.items()), key=lambda x: (-x["n"], x["sale"])),
               people=p["people"], by=BY, last=dict(_last) or None)
    return out


@router.get("/debts/remind")
def remind_get(lite: int = 0, user=Depends(current_user)):
    """lite=1: {on, from, started, can_edit, last} — chân bảng trang Công nợ (last đủ số chỉ cho quản lý dữ liệu, người khác chỉ {at});
    khối cài đặt (đủ số) chỉ tải khi mở."""
    return summary(user, lite=bool(lite))


@router.post("/debts/remind")
async def remind_post(request: Request, user=Depends(current_user)):
    """Quản lý dữ liệu (như hạn nợ chung): {on?, to?, from?} lưu cài đặt; {action: "run"} tạo / đóng việc nhắc ngay."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ kế toán / quản lý dữ liệu được đổi cài đặt nhắc công nợ")
    b = await request.json()
    if not isinstance(b, dict):
        raise HTTPException(400, "Dữ liệu không hợp lệ")
    if b.get("action") == "run":                         # chạy ở luồng phụ: chờ khoá / tính công nợ không chặn máy chủ
        r = await run_in_threadpool(run)
        request.state.live = {"area": "tasks"}           # trang Công việc / Công nợ của người khác hiện nút cập nhật
        return {"ok": True, **r, "summary": await run_in_threadpool(summary, user)}
    c = cfg()
    if "on" in b:
        c["on"] = bool(b["on"])
    if "to" in b:
        to = str(b.get("to") or "").strip()
        if to and to not in {p["value"] for p in people()[0]}:
            raise HTTPException(400, "Người nhận phải là một tài khoản CRM đang hoạt động")
        c["to"] = to
    if "from" in b:
        frm = str(b.get("from") or "").strip()
        if not _date_ok(frm):
            raise HTTPException(400, "Ngày bắt đầu không hợp lệ")
        c["from"] = frm
    db.set_meta("debt_remind", json.dumps(c, ensure_ascii=False))
    return {"ok": True, "summary": await run_in_threadpool(summary, user)}
