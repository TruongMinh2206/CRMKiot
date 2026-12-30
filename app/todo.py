"""To-do list hằng ngày của sale (thay sheet "Báo cáo công việc hằng ngày của sale").

Mỗi ngày, mỗi sale có một dòng gồm các việc (chào hàng Zalo / Facebook, đăng bài, gọi điện, kết bạn…). Sale tự báo số đã làm
và tải ảnh minh chứng ngay trên CRM; kế toán / quản lý / trưởng nhóm soát lại, chấm ĐẠT hoặc CHƯA ĐẠT, ghi đánh giá.
Danh sách việc, yêu cầu, KPI lưu ở meta todo_items (quản lý sửa trên giao diện). Việc ⚡ (auto="zalo" / "dangbai", chỉ số ở zsrc — xem
zalo.ZSRC) tự điền số (app/zalo.py): từ nick Zalo công ty của sale (Zalo cá nhân = khách 1-1 đã nhắn, Nhóm cộng đồng Zalo = số nhóm cộng đồng
đã nhắn, Kết bạn Zalo = bạn mới; cuộc gọi Zalo là số tối thiểu) hoặc từ trang Đăng bài (bài fanpage, số tối thiểu); sale không sửa tay số
"khoá", người chấm vẫn chấm như việc báo tay. Nhóm tư liệu ảnh = số bài sale đăng vào nhóm Zalo có chữ TƯ LIỆU trong tên (tối thiểu). Các việc
khác (nhóm Facebook, bài sản phẩm, nhóm sỉ riêng / content…) sale báo tay.
Quyền: sale xem cả team, sửa phần báo cáo của mình (trong 3 ngày gần nhất); trưởng nhóm chấm team mình; quản lý / BGĐ tất cả.
Trưởng nhóm sale: to-do list ở đây tự ĐẠT từ LEAD_AUTO_FROM; từ 01/2027 việc của trưởng nhóm nằm ở To-do leader (app/todo_lead.py).
"""
import json
import re
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, work
from .main_auth import can, current_user, is_admin, team_names

router = APIRouter(prefix="/api/todo")
FILE_RE = re.compile(r"/api/files/[A-Za-z0-9_-]{20,40}\.(jpg|png|webp|pdf)")
EDIT_DAYS = 3                        # sale sửa báo cáo của mình trong 3 ngày gần nhất
LEAD_AUTO_FROM = "2026-12-22"        # trưởng nhóm sale lo đào tạo team: to-do list của trưởng nhóm tự ĐẠT từ ngày này (ngày trước giữ nguyên)
SKIP_TEAMS = {"Kế toán", "Khác"}
DEFAULT_ITEMS = [   # theo sheet "TO DO LIST CÔNG VIỆC HẰNG NGÀY CỦA SALE"
    {"k": "zl_greet", "cat": "Chào hàng", "name": "Zalo cá nhân", "req": "Chào 50 người/lần – 1 lần/ngày", "kpi": 50, "unit": "KH", "auto": "zalo"},
    {"k": "zl_group", "cat": "Chào hàng", "name": "Nhóm cộng đồng Zalo", "req": "Full nhóm – 5 lần/ngày", "kpi": 5, "unit": "lần", "auto": "zalo"},
    {"k": "fb_friend", "cat": "Chào hàng", "name": "Bạn bè Facebook", "req": "Chào 5 người/ngày", "kpi": 5, "unit": "KH"},
    {"k": "fb_group", "cat": "Chào hàng", "name": "Nhóm cộng đồng Facebook", "req": "Chào & tìm hàng 5 lần/ngày (data NCC chuyển thu mua)", "kpi": 5, "unit": "lần"},
    {"k": "post_page", "cat": "Đăng bài", "name": "Fanpage", "req": "Mỗi thành viên đăng 2 bài/ngày lên fanpage của team", "kpi": 2, "unit": "bài",
     "auto": "dangbai"},
    {"k": "post_product", "cat": "Đăng bài", "name": "Sản phẩm",
     "req": "Zalo 8 bài – FB 8 bài – nhóm sỉ riêng 8 bài: 2 bài hàng độc quyền mới, 2 độc quyền cũ, 2 tồn kho / cận date, 2 hàng hot", "kpi": 24, "unit": "bài"},
    {"k": "call_cust", "cat": "Gọi điện", "name": "Khách hàng", "req": "Gọi 5 khách/ngày (5 khách cũ + 5 khách mới)", "kpi": 5, "unit": "KH", "auto": "zalo"},
    {"k": "call_detail", "cat": "Gọi điện", "name": "Chi tiết cuộc gọi", "req": "Ghi rõ khách nào, nội dung gì (mời hàng, công nợ, kết thân, check giá, khiếu nại…)", "kpi": None, "unit": "ghi chú"},
    {"k": "add_fb", "cat": "Kết bạn", "name": "Facebook", "req": "Kết bạn 10 người/ngày, ghi số người chấp nhận", "kpi": 10, "unit": "người"},
    {"k": "add_zl", "cat": "Kết bạn", "name": "Zalo", "req": "Kết bạn 10 người/ngày, ghi số người chấp nhận", "kpi": 10, "unit": "người", "auto": "zalo"},
    {"k": "grp_si", "cat": "Kết bạn", "name": "Nhóm sỉ riêng của NVKD", "req": "Add tối thiểu 50 người/ngày", "kpi": 50, "unit": "người"},
    {"k": "grp_content", "cat": "Kết bạn", "name": "Nhóm content", "req": "Add tối thiểu 50 người/ngày", "kpi": 50, "unit": "người"},
    {"k": "grp_photo", "cat": "Đăng bài", "name": "Nhóm tư liệu ảnh SP đẹp",
     "req": "Linh Bé: 3 sp tồn lâu/ngày · Vân Anh: 3 sp cận date/ngày · TL Linh: 3 bài sp độc quyền", "kpi": 3, "unit": "bài",
     "auto": "zalo"},     # ⚡ số bài sale đăng vào nhóm Zalo có chữ TƯ LIỆU trong tên (tối thiểu; nick không ở nhóm tư liệu nào: báo tay)
    # tính vào phần "Trả lời KH" và "Làm việc trên nhóm" của KPI chấm điểm (kpi_score.py); các việc trên tính vào "List công việc"
    {"k": "reply_cust", "cat": "Trả lời KH", "name": "Trả lời khách hàng", "req": "Trả lời tin nhắn / cuộc gọi của khách đầy đủ, kịp thời trong ngày",
     "kpi": None, "unit": "", "group": "reply"},
    {"k": "team_work", "cat": "Làm việc nhóm", "name": "Làm việc trên nhóm", "req": "Tương tác, báo cáo, hỗ trợ trong nhóm sale theo yêu cầu",
     "kpi": None, "unit": "", "group": "team"},
]


def items():
    try:
        v = json.loads(db.get_meta("todo_items") or "null")
    except ValueError:
        v = None
    return v if isinstance(v, list) and v else DEFAULT_ITEMS


def _lead_from():
    """Ngày đầu tháng trưởng nhóm sale chuyển sang To-do leader (app/todo_lead.py) — giao diện thay dòng "tự ĐẠT" bằng liên kết."""
    from .kpi_close import LEAD_TODO_FROM
    return LEAD_TODO_FROM + "-01"


def full(u):
    return is_admin(u) or can(u, "manage") or can(u, "task_all")


def _see(u):
    return None if full(u) else team_names(u, team=True)


def auto_sales():
    """Tên sale của các trưởng nhóm sale (tài khoản vai trò "Trưởng nhóm sale" đang hoạt động) — to-do list tự ĐẠT."""
    return {r["sale_name"].strip() for r in db.rows("""SELECT sale_name FROM crm_users WHERE role='lead'
                                                      AND COALESCE(active,1)=1 AND COALESCE(sale_name,'')<>''""")}


def _review(u):
    """Tên sale được chấm (None = tất cả): quản lý / BGĐ tất cả; trưởng nhóm cả team (trừ chính mình); còn lại không ai."""
    if full(u):
        return None
    if (u.get("scope") or "") != "team":
        return set()
    me = (u.get("sale_name") or "").strip()
    return {n for n in (team_names(u) or []) if n != me}


def _day(s):
    try:
        return date.fromisoformat(str(s)[:10]) if s else work.now().date()
    except ValueError:
        raise HTTPException(400, "Ngày không hợp lệ")


def _sales(see):
    """Sale có trong bảng Xếp team (trừ Kế toán / Khác), theo thứ tự team."""
    rows = db.rows("SELECT sale, team FROM teams WHERE COALESCE(team,'')<>'' ORDER BY position, team, sale")
    return [{"sale": r["sale"], "team": r["team"]} for r in rows
            if r["team"] not in SKIP_TEAMS and (see is None or r["sale"] in see)]


def _out(r):
    r = dict(r)
    r["proof"] = json.loads(r["proof"] or "[]")
    return r


@router.get("")
def day_view(d: str = None, user=Depends(current_user)):
    day = _day(d)
    see, rv = _see(user), _review(user)
    sales = _sales(see)
    names = [s["sale"] for s in sales] or ["__none__"]
    checks = {}
    for r in db.rows(f"SELECT * FROM todo_checks WHERE d=? AND sale IN ({','.join('?' * len(names))})", (day.isoformat(), *names)):
        checks.setdefault(r["sale"], {})[r["item"]] = _out(r)
    auto = (auto_sales() & {s["sale"] for s in sales}) if day.isoformat() >= LEAD_AUTO_FROM else set()
    for s in auto:                                   # trưởng nhóm: mọi việc ĐẠT (vẫn báo số / ảnh được nếu muốn)
        for it in items():
            c = checks.setdefault(s, {}).get(it["k"]) or {"d": day.isoformat(), "sale": s, "item": it["k"], "value": None, "note": "", "proof": []}
            c.update(status="pass", auto=True)
            checks[s][it["k"]] = c
    me = (user.get("sale_name") or "").strip()
    can_edit_day = (work.now().date() - day).days < EDIT_DAYS and day <= work.now().date()
    from . import zalo
    return {"d": day.isoformat(), "items": items(), "sales": sales, "checks": checks, "auto": sorted(auto),
            "zalo": zalo.todo_info(day.isoformat(), [s["sale"] for s in sales]), "zdefs": zalo.defs(), "zmeta": zalo.ZMETA,
            "ztodo": zalo.todo_ctx(),
            "lead_from": _lead_from(),
            "me": {"sale": me, "full": full(user), "review": None if rv is None else sorted(rv),
                   "edit_day": can_edit_day, "edit_days": EDIT_DAYS}}


@router.get("/month")
def month_view(ym: str = None, user=Depends(current_user)):
    ym = (ym or work.now().strftime("%Y-%m"))[:7]
    see = _see(user)
    sales = _sales(see)
    names = [s["sale"] for s in sales] or ["__none__"]
    from .kpi_score import workdays
    auto = auto_sales() & set(names)
    agg = {}
    for r in db.rows(f"SELECT sale, item, d, status FROM todo_checks WHERE substr(d,1,7)=? AND sale IN ({','.join('?' * len(names))})",
                     (ym, *names)):
        if r["sale"] in auto and r["d"] >= LEAD_AUTO_FROM:
            continue                                 # ngày trưởng nhóm tự ĐẠT: đếm bên dưới
        a = agg.setdefault(r["sale"], {}).setdefault(r["item"], {"pass": 0, "fail": 0, "sent": 0})
        if r["status"] in a:
            a[r["status"]] += 1
    if auto:
        n = len([d for d in workdays(int(ym[:4]), int(ym[5:7]), upto=work.now().date()) if d.isoformat() >= LEAD_AUTO_FROM])
        for s in auto:
            for it in items():
                agg.setdefault(s, {}).setdefault(it["k"], {"pass": 0, "fail": 0, "sent": 0})["pass"] += n
    return {"ym": ym, "items": items(), "sales": sales, "agg": agg, "auto": sorted(auto), "lead_from": _lead_from()}


def _check(con, day, sale, item):
    r = con.execute("SELECT * FROM todo_checks WHERE d=? AND sale=? AND item=?", (day, sale, item)).fetchone()
    if r:
        return r
    con.execute("INSERT INTO todo_checks(d,sale,item,status,proof,updated) VALUES(?,?,?,'','[]',?)", (day, sale, item, work._iso(work.now())))
    return con.execute("SELECT * FROM todo_checks WHERE d=? AND sale=? AND item=?", (day, sale, item)).fetchone()


def _valid(b):
    day = _day(b.get("d")).isoformat()
    sale = str(b.get("sale") or "").strip()
    item = str(b.get("item") or "").strip()
    if not sale or item not in {i["k"] for i in items()}:
        raise HTTPException(400, "Thiếu sale hoặc việc không hợp lệ")
    return day, sale, item


def _emit(by):
    try:
        from . import live
        live.emit("todo", who=by)
    except Exception:
        pass


@router.post("/report")
async def report(request: Request, user=Depends(current_user)):
    """Sale báo việc đã làm: số đạt được, ghi chú, ảnh minh chứng. Quản lý / trưởng nhóm cũng sửa hộ được."""
    b = await request.json()
    day, sale, item = _valid(b)
    me = (user.get("sale_name") or "").strip()
    rv = _review(user)
    is_rev = rv is None or sale in rv
    if not is_rev:
        if sale != me:
            raise HTTPException(403, "Bạn chỉ báo cáo việc của chính mình")
        if (work.now().date() - date.fromisoformat(day)).days >= EDIT_DAYS or date.fromisoformat(day) > work.now().date():
            raise HTTPException(409, f"Chỉ báo cáo trong {EDIT_DAYS} ngày gần nhất — nhờ trưởng nhóm / kế toán sửa hộ")
        if "value" in b:
            from . import zalo
            why = zalo.todo_locked(day, sale, item, b.get("value"))
            if why:
                raise HTTPException(409, why)
    tag = ""
    if "value" in b:
        from . import zalo
        tag = zalo.manual_tag(day, sale, item)           # đọc trước khi mở giao dịch ghi
    with db.cursor() as con:
        r = _check(con, day, sale, item)
        vals = {}
        proof = json.loads(r["proof"] or "[]")
        add = b.get("proof_add")
        if add:                                  # một ảnh hoặc danh sách ảnh (tải nhiều ảnh một lần)
            for u in ([add] if isinstance(add, str) else list(add))[:12]:
                u = str(u)
                if not FILE_RE.fullmatch(u):
                    raise HTTPException(400, "Ảnh minh chứng không hợp lệ")
                if u not in proof:
                    proof.append(u)
            vals["proof"] = json.dumps(proof[-12:])
        if b.get("proof_remove"):
            vals["proof"] = json.dumps([x for x in proof if x != b["proof_remove"]])
        if "value" in b:
            v = b.get("value")
            try:
                vals["value"] = None if v in (None, "") else max(0.0, float(str(v).replace(",", ".")))
            except ValueError:
                raise HTTPException(400, "Số đã làm không hợp lệ")
            if vals["value"] != r["value"]:
                vals["auto_src"] = tag                   # người nhập số: CRM không tự điền đè nữa; việc ⚡ ngày nick mất kết nối → đánh dấu báo tay
                from . import zalo
                if zalo.crm_graded(r):                   # ô CRM đã tự chấm mà người nhập đè số: bỏ kết quả tự chấm, chờ trưởng nhóm chấm như cũ
                    vals.update(status="sent", reviewed_by=None, reviewed_at=None, review_note="", auto_grade="")
        if "note" in b:
            vals["note"] = str(b.get("note") or "")[:2000]
        if not vals:
            return {"ok": True, "check": _out(r)}
        if not r["status"] or r["status"] == "sent":
            vals["status"] = "sent"                      # đã báo, chờ soát
        vals.update(updated=work._iso(work.now()), updated_by=user["username"])
        con.execute(f"UPDATE todo_checks SET {','.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), r["id"]))
        out = _out(con.execute("SELECT * FROM todo_checks WHERE id=?", (r["id"],)).fetchone())
    _emit(user["username"])
    return {"ok": True, "check": out}


@router.post("/review")
async def review(request: Request, user=Depends(current_user)):
    """Kế toán / quản lý / trưởng nhóm chấm: status pass | fail | '' (bỏ chấm); items = [..] để chấm nhiều việc một lần."""
    b = await request.json()
    day, sale, item0 = _valid(dict(b, item=b.get("item") or (b.get("items") or [None])[0]))
    rv = _review(user)
    if rv is not None and sale not in rv:
        raise HTTPException(403, "Chỉ kế toán / quản lý / trưởng nhóm của sale này được chấm")
    if day >= LEAD_AUTO_FROM and sale in auto_sales():
        raise HTTPException(409, "To-do list của trưởng nhóm sale tự ĐẠT — không cần chấm")
    st = b.get("status") if b.get("status") in ("pass", "fail", "") else None
    if st is None:
        raise HTTPException(400, "Chọn ĐẠT hoặc CHƯA ĐẠT")
    keys = {i["k"] for i in items()}
    targets = [x for x in (b.get("items") or [item0]) if x in keys]
    now = work._iso(work.now())
    with db.cursor() as con:
        for it in targets:
            r = _check(con, day, sale, it)
            new = st or ("sent" if (r["value"] is not None or json.loads(r["proof"] or "[]") or r["note"]) else "")
            note = str(b.get("review_note") or "")[:1000] if "review_note" in b else r["review_note"]
            con.execute("""UPDATE todo_checks SET status=?, review_note=?, reviewed_by=?, reviewed_at=?,
                           first_reviewed_at=COALESCE(first_reviewed_at, ?) WHERE id=?""",     # lần chấm đầu (To-do leader: chấm trong 48 giờ)
                        (new, note, user["username"] if st else None, now if st else None, now if st else None, r["id"]))
    _emit(user["username"])
    return {"ok": True, "n": len(targets)}


@router.post("/import")
async def import_history(request: Request, user=Depends(current_user)):
    """Nhập kết quả to-do list cũ từ sheet (chỉ quản lý): rows = [{d, sale, item, status: pass|fail}].
    Ô đã có người chấm trên CRM thì giữ nguyên, không ghi đè."""
    if not full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ nhập lịch sử to-do list")
    b = await request.json()
    keys = {i["k"] for i in items()}
    now = work._iso(work.now())
    n = kept = 0
    with db.cursor() as con:
        for r in (b.get("rows") or [])[:50000]:
            try:
                d = date.fromisoformat(str(r.get("d"))[:10]).isoformat()
            except ValueError:
                continue
            sale, item, st = str(r.get("sale") or "").strip(), str(r.get("item") or ""), r.get("status")
            if not sale or item not in keys or st not in ("pass", "fail"):
                continue
            old = con.execute("SELECT reviewed_by FROM todo_checks WHERE d=? AND sale=? AND item=?", (d, sale, item)).fetchone()
            if old and old["reviewed_by"] and old["reviewed_by"] != "sheet":
                kept += 1
                continue
            con.execute("""INSERT INTO todo_checks(d,sale,item,status,proof,reviewed_by,reviewed_at,updated,updated_by) VALUES(?,?,?,?,'[]','sheet',?,?,'sheet')
                           ON CONFLICT(d,sale,item) DO UPDATE SET status=excluded.status, reviewed_by='sheet', reviewed_at=excluded.reviewed_at""",
                        (d, sale, item, st, now, now))
            n += 1
    return {"ok": True, "imported": n, "kept": kept}


def _auto(it, k):
    """Cờ ⚡ của việc khi lưu danh sách: chỉ số tự đếm hợp lệ (zalo.ZSRC; việc mặc định chưa ghi thì theo mã việc) → auto + zsrc;
    không rõ chỉ số (kể cả chỉ số đã bỏ như thành viên / bài của nhóm đã ghép) → việc báo tay, bỏ cờ ⚡."""
    from .zalo import AUTO_TAGS, KEY_SRC, ZSRC
    if it.get("auto") not in AUTO_TAGS:
        return {}
    v = it.get("zsrc") or KEY_SRC.get(k)
    if v not in ZSRC:
        return {}
    return {"auto": "dangbai" if v == "fanpage" else "zalo", "zsrc": v}


@router.post("/items")
async def items_save(request: Request, user=Depends(current_user)):
    if not full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ sửa danh sách việc")
    b = await request.json()
    out, seen = [], set()
    for i, it in enumerate(b.get("items") or []):
        name = str(it.get("name") or "").strip()[:80]
        if not name:
            continue
        k = re.sub(r"[^a-z0-9_]", "", str(it.get("k") or "").lower())[:30] or f"item{i + 1}"
        while k in seen:
            k += "x"
        seen.add(k)
        kpi = it.get("kpi")
        try:
            kpi = None if kpi in (None, "") else float(kpi)
        except ValueError:
            kpi = None
        out.append({"k": k, "cat": str(it.get("cat") or "Khác").strip()[:40], "name": name, "req": str(it.get("req") or "")[:400],
                    "kpi": kpi, "unit": str(it.get("unit") or "")[:20], "group": it.get("group") if it.get("group") in ("reply", "team") else "list",
                    **_auto(it, k)})
    if not out:
        raise HTTPException(400, "Cần ít nhất một việc")
    db.set_meta("todo_items", json.dumps(out, ensure_ascii=False))
    _emit(user["username"])
    return {"ok": True, "items": out}
