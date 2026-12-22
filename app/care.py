"""Chăm sóc & mở rộng khách: chân dung khách hàng · chiến dịch tặng quà · chiến dịch đi tương tác."""
import json
import re
import time
import unicodedata
from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from . import db
from .main_auth import current_user, scope, allowed, is_mgr, team_names
from .reports import sale_expr

router = APIRouter(prefix="/api/care")

# Các mục của bảng Chân dung khách hàng (theo file "CHÂN DUNG KHÁCH HÀNG" của phòng sale)
PF = [("group", "Nhóm khách", "Chung"), ("address", "Địa chỉ", "Chung"), ("area", "Khu vực", "Chung"),
      ("ctype", "Phân loại (công ty / HKD)", "Chung"), ("tax", "Mã số thuế", "Chung"), ("company", "Tên công ty / HKD", "Chung"),
      ("email", "Email", "Chung"), ("birth", "Ngày sinh", "Chung"), ("age", "Độ tuổi", "Chung"), ("gender", "Giới tính", "Chung"),
      ("handover", "Sale bàn giao", "Chung"),
      ("care_channel", "Kênh công ty chăm khách", "Kênh"), ("care_link", "Link nhóm chăm", "Kênh"),
      ("sell_channel", "Khách bán hàng qua kênh", "Kênh"), ("sell_link", "Link kênh bán", "Kênh"),
      ("kpi", "KPI", "Mua hàng"), ("dtype", "Data", "Mua hàng"), ("status", "Tình trạng hiện tại", "Mua hàng"),
      ("freq", "Tần suất lấy hàng", "Mua hàng"), ("order_value", "Giá trị đơn", "Mua hàng"),
      ("items", "Mặt hàng hay lấy + sản lượng", "Mua hàng"),
      ("portrait", "Chân dung khách", "Chân dung"), ("goods", "Hàng hoá (lấy luôn / khảo giá, nhóm hàng)", "Chân dung"),
      ("temper", "Tính cách", "Chân dung"), ("debt", "Công nợ", "Chân dung"),
      ("care", "Chăm sóc khách hàng (chính sách, chương trình)", "Chân dung"), ("note", "Ghi chú", "Chân dung")]
PF_KEYS = [k for k, _, _ in PF]
# Câu hỏi con của các mục chân dung — đúng tiêu đề cột file "Chân dung khách hàng"; câu trả lời ghi "1. … 2. …" theo thứ tự này
PF_Q = {
    "goods": ["Mỗi hàng lấy luôn hay phải khảo giá?", "Khách lấy các mặt hàng nào? (Độc quyền / Thị trường / Hệ thống)",
              "Khi lấy sản phẩm: số lượng, đơn giá, tần suất?", "Ưu tiên thương hiệu nào?", "Nhập hàng mới nhanh hay chờ phản hồi thị trường?",
              "Quan tâm giá, chất lượng hay mẫu mã?", "Có nhập nhiều khi khuyến mãi không?", "Mặt hàng bán chạy nhất?"],
    "temper": ["Khó tính hay dễ tính?", "Có dễ chào hàng không?", "Thích gọi điện hay nhắn tin?", "Quyết định nhanh hay suy nghĩ lâu?",
               "Thích tư vấn chi tiết hay ngắn gọn?", "Khi có vấn đề: dễ thông cảm hay khó chịu?"],
    "debt": ["Hạn mức nợ?", "Thu hồi công nợ: nhanh hay chậm?", "Tần suất trả nợ thế nào?", "Trung bình trả bao nhiêu mỗi lần?",
             "Hay trả đúng hẹn hay thường trễ?", "Có báo trước khi khó khăn không?", "Trả gộp nhiều đơn hay từng đơn nhỏ?",
             "Thanh toán tiền mặt hay chuyển khoản?", "Có từng nợ xấu chưa?"],
    "care": ["Chính sách, chương trình hàng độc quyền đã báo khách trong tháng", "Doanh số chạy chương trình đã báo khách chưa?",
             "Công nợ khách (lần khớp gần nhất, công nợ đến hiện tại)", "Tương tác trong tháng (gọi bao nhiêu lần)",
             "Đề xuất trong tháng mới với khách"],
}
# không bắt buộc khi sửa chân dung: thông tin cá nhân (ngày sinh, tuổi, giới tính, email, MST, tên công ty), link, bàn giao, ghi chú
PF_OPT = {"birth", "age", "gender", "email", "tax", "company", "care_link", "sell_link", "handover", "note"}
PF_REQ = [k for k in PF_KEYS if k not in PF_OPT]


def _qa(text, n):
    """Tách câu trả lời "1. … 2. …" theo đúng số câu hỏi (giống carePfQA ở giao diện): số tăng dần, được bỏ câu, "5.000" không
    phải số câu; không đánh số mà gạch đầu dòng thì lấy theo thứ tự dòng. Trả (danh sách câu trả lời, phần ghi thêm)."""
    s = str(text or "").replace("\r", "").strip()
    out = [""] * n
    if not s:
        return out, ""
    marks, last = [], 0
    for m in re.finditer(r"(^|\s)(\d{1,2})\s*[.)](?!\d)\s*", s):
        k = int(m.group(2))
        if last < k <= n:
            marks.append((k, m.start() + len(m.group(1)), m.end()))
            last = k
    if len(marks) >= 2 or (len(marks) == 1 and (marks[0][1] == 0 or s[marks[0][1] - 1] == "\n")):   # một câu duy nhất: ở đầu dòng
        for i, (k, _, b) in enumerate(marks):
            out[k - 1] = s[b:marks[i + 1][1] if i + 1 < len(marks) else len(s)].strip()
        return out, s[:marks[0][1]].strip()
    lines = [x.strip() for x in s.split("\n") if x.strip()]
    if len(lines) > 1 and all(re.match(r"[-•+*]", x) for x in lines):
        for i, x in enumerate(lines[:n]):
            out[i] = re.sub(r"^[-•+*]\s*", "", x)
        return out, "\n".join(lines[n:])
    return out, s


def pf_missing(data):
    """Mục bắt buộc còn trống — khoá mục, hoặc "khoá.số câu" với các mục có câu hỏi con."""
    miss = []
    for k in PF_REQ:
        if k in PF_Q:
            out, _ = _qa((data or {}).get(k), len(PF_Q[k]))
            miss += [f"{k}.{i + 1}" for i, v in enumerate(out) if not v]
        elif not str((data or {}).get(k) or "").strip():
            miss.append(k)
    return miss


PF_HINT = {"portrait": "Tính cách (thích nhắn tin hay gọi điện? nhắn nhóm hay cá nhân? dễ hay khó tính?…) – tình trạng công nợ",
           "items": "Mặt hàng hay lấy + sản lượng, hoặc trung bình đơn (cập nhật mỗi ngày)"}
PF_SHORT = ["group", "area", "ctype", "gender", "age", "care_channel", "sell_channel", "kpi", "dtype", "status", "freq", "order_value"]
GIFT_STEPS = [("banner", "Đã làm banner"), ("sent", "Đã gửi quà"), ("greet", "Đã nhắn chúc"), ("book", "Đã hẹn gặp"), ("met", "Đã gặp")]
# Đi tương tác: gặp ở sự kiện / đại lý nhãn khác → sếp vào tương tác → chia sale → sale làm quen → có Zalo → trao đổi bán → có đơn
ENG_STAGES = [("plan", "Sẽ tương tác"), ("boss", "Sếp đã tương tác"), ("assign", "Đã chia sale"), ("touch", "Sale đang làm quen"),
              ("zalo", "Đã có Zalo"), ("talk", "Đang trao đổi bán hàng"), ("order", "Có đơn (thành khách)"), ("drop", "Dừng")]
ENG_ORDER = [k for k, _ in ENG_STAGES]
ENG_OLD = {"reply": "touch", "pool": "touch", "met": "talk"}          # mã bước của bản trước
TOUCH_KINDS = [("like", "Thả tim / like"), ("cmt", "Bình luận"), ("msg", "Nhắn tin"), ("call", "Gọi / gặp")]
ENG_PF = [("who", "Khách là ai (spa, shop, KOL, đại lý…)"), ("area", "Khu vực"), ("scale", "Quy mô / kênh bán"),
          ("need", "Quan tâm sản phẩm gì"), ("potential", "Mức tiềm năng")]
POTENTIAL = ["Cao", "Trung bình", "Thấp"]
PHASES = [("se", "Sẽ"), ("dang", "Đang")]
KIND_LABEL = {"new": "Khách mới", "won": "Mới → đã có đơn", "old": "Khách cũ", "staff": "Nhân viên", "other": "Đối tác / khác"}
CTYPES = ("new", "old", "staff", "other")       # loại sale chọn tay khi thêm / sửa khách (rỗng = CRM tự nhận)
KINDS = ("gift", "engage")


def eng_phase(stage):
    return "se" if stage in ("plan", "boss") else "da" if stage == "order" else "dung" if stage == "drop" else "dang"


def gift_phase(steps):
    return "da" if steps.get("met") else "dang" if any(steps.get(k) for k, _ in GIFT_STEPS) else "se"


def phase_of(kind):
    """Trạng thái chăm chỉ có hai: Sẽ = khách mới (gom link Facebook, chia sale làm quen) chưa có đơn;
    Đang = khách cũ, đối tác, và khách mới đã có đơn đầu tiên."""
    return "se" if kind == "new" else "dang"


def _first_buy(cids):
    """Ngày mua đầu tiên của từng khách KiotViet."""
    out, cids = {}, [c for c in set(cids) if c]
    for i in range(0, len(cids), 400):
        part = cids[i:i + 400]
        for r in db.rows(f"""SELECT customer_id c, MIN(substr(purchase_date,1,10)) d FROM invoices WHERE status=1
                             AND customer_id IN ({','.join('?' * len(part))}) GROUP BY 1""", tuple(part)):
            out[r["c"]] = r["d"]
    return out


def kind_of(ctype, customer_id, first_d, since, camp_kind="engage", staff=False):
    """Khách cũ = đã có đơn trên KiotViet trước khi vào chiến dịch; khách mới có đơn đầu tiên sau đó = 'won' (tính là khách cũ).
    Nhân viên công ty (sale ghi NỘI BỘ / tên trùng danh sách nhân sự) = 'staff'. Chưa ghép được KiotViet: ở chiến dịch đi tương tác
    là khách mới; ở chiến dịch tặng quà là đối tác / khác (KOL, mối quan hệ của sếp…) — tặng quà chỉ gồm khách cũ và nhân viên."""
    if ctype in ("staff", "other"):
        return ctype
    if staff:
        return "staff"
    if customer_id and first_d:
        return "old" if not since or first_d < since[:10] else "won"
    if ctype == "old":
        return "old"
    return "other" if camp_kind == "gift" else "new"


def _staff_names():
    """Tên nhân viên (bảng công + tài khoản CRM), chỉ lấy tên từ 2 chữ trở lên để tránh trùng nhầm."""
    names = {_nm(r["name"]) for r in db.rows("SELECT name FROM ts_people")}
    names |= {_nm(r["display_name"]) for r in db.rows("SELECT display_name FROM crm_users")}
    return {n for n in names if len(n.split()) >= 2}


def _is_staff(m, names):
    if m.get("ctype") in ("staff", "other"):        # sale đã chọn tay
        return m["ctype"] == "staff"
    return _nm(m["sale"]) == "noi bo" or (not m["customer_id"] and _nm(m["name"]) in names)


def _now():
    from .work import now
    return now().isoformat(timespec="minutes")


def _today():
    from .work import now
    return now().date()


def _ph(s):
    d = re.sub(r"\D", "", str(s or ""))
    if d.startswith("84") and len(d) >= 11:
        d = d[2:]
    return d.lstrip("0")


def _nm(s):
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn")).strip()


def _d(s):
    """Ngày nhập tự do (dd/mm/yyyy, yyyy-mm-dd, dd/mm) -> 'YYYY-MM-DD' hoặc ''."""
    s = str(s or "").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.match(r"^(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?$", s)
        if m:
            y = int(m[3]) if m[3] else _today().year
            return date(y + 2000 if y < 100 else y, int(m[2]), int(m[1])).isoformat()
    except ValueError:
        pass
    return ""


def _num(v):
    try:
        return float(re.sub(r"[^\d.\-]", "", str(v or "").replace(",", "")) or 0)
    except ValueError:
        return 0.0


_CI = {"at": 0.0}


def _cust_index():
    """Tra khách KiotViet theo mã / SĐT / tên (làm mới mỗi 5 phút)."""
    if time.time() - _CI["at"] > 300:
        code, phone, name = {}, {}, {}
        for r in db.rows(f"""SELECT c.id, c.code, c.name, c.contact_number phone, c.address, {sale_expr()} sale, c.total_invoiced
                             FROM customers c ORDER BY c.is_active, c.id"""):
            if r["code"]:
                code[r["code"].strip().upper()] = r
            p = _ph(r["phone"])
            if len(p) >= 8:
                phone[p] = r
            n = _nm(r["name"])
            if n:
                name[n] = None if n in name else r      # trùng tên -> không ghép theo tên
        _CI.update(at=time.time(), code=code, phone=phone, name=name, id={r["id"]: r for r in code.values()})
    return _CI


def _match(code=None, phone=None, name=None, by_name=True):
    ix = _cust_index()
    c = ix["code"].get(str(code or "").strip().upper()) if code else None
    if not c and len(_ph(phone)) >= 8:
        c = ix["phone"].get(_ph(phone))
    if not c and by_name and name:
        c = ix["name"].get(_nm(name))
    return c


def _sales_seen(user, sale=None):
    """Tập tên sale người này được xem (None = tất cả), có tính ô lọc sale."""
    s = scope(user, sale)
    if s is None:
        return None
    return set(s) if isinstance(s, (list, tuple)) else {s}


def _my_sale(user):
    return user.get("sale_name") if team_names(user) is not None else None


def _can_row(user, sale, created_by=None):
    """Quản lý, sale phụ trách (hoặc trưởng nhóm), người thêm khách; khách chưa chia sale thì ai có trang này cũng sửa được."""
    return is_mgr(user) or not (sale or "").strip() or allowed(user, sale) or (created_by and created_by == user.get("username"))


def _sums(cids, f, t):
    """Doanh số (đã trừ hàng trả) theo khách và theo ngày trong [f, t] -> {cid: [(ngày, tiền, số đơn)]}."""
    out = {}
    cids = [c for c in set(cids) if c]
    for i in range(0, len(cids), 400):
        part = cids[i:i + 400]
        q = ",".join("?" * len(part))
        for r in db.rows(f"""SELECT customer_id c, substr(purchase_date,1,10) d, SUM(COALESCE(net_total,total)) v, COUNT(*) n
                FROM invoices WHERE status=1 AND customer_id IN ({q}) AND purchase_date BETWEEN ? AND ? GROUP BY 1,2""",
                         tuple(part) + (f, t + " 23:59:59")):
            out.setdefault(r["c"], []).append((r["d"], r["v"] or 0, r["n"]))
        for r in db.rows(f"""SELECT customer_id c, substr(return_date,1,10) d, SUM(total) v FROM returns
                WHERE customer_id IN ({q}) AND return_date BETWEEN ? AND ? GROUP BY 1,2""", tuple(part) + (f, t + " 23:59:59")):
            out.setdefault(r["c"], []).append((r["d"], -(r["v"] or 0), 0))
    return out


def _win(lst, f, t):
    v = n = 0
    for d, x, k in lst or ():
        if f <= d <= t:
            v += x
            n += k
    return round(v), n


# ===========================================================================
# Chiến dịch (tặng quà / đi tương tác)
# ===========================================================================
def _camp(cid):
    c = db.one("SELECT * FROM care_campaigns WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404, "Không tìm thấy chiến dịch")
    return c


@router.get("/meta")
def meta(user=Depends(current_user)):
    return {"pf": PF, "pf_short": PF_SHORT, "pf_q": PF_Q, "pf_hint": PF_HINT, "pf_req": PF_REQ, "gift_steps": GIFT_STEPS, "eng_stages": ENG_STAGES, "touch_kinds": TOUCH_KINDS, "eng_pf": ENG_PF,
            "potential": POTENTIAL, "phases": PHASES, "kinds": KIND_LABEL, "mgr": is_mgr(user), "my_sale": _my_sale(user),
            "me": user["username"]}


@router.get("/camps")
def camps(kind: str = "gift", user=Depends(current_user)):
    seen = _sales_seen(user)
    rows = db.rows("SELECT * FROM care_campaigns WHERE kind=? ORDER BY closed, COALESCE(start_d,'') DESC, id DESC", (kind,))
    cnt = {}
    staff = _staff_names()
    for m in db.rows("SELECT camp_id, sale, stage, steps, name, customer_id, ctype FROM care_members"):
        if (seen is not None and (m["sale"] or "") not in seen) or _is_staff(m, staff):
            continue
        c = cnt.setdefault(m["camp_id"], {"n": 0, "done": 0})
        c["n"] += 1
        st = json.loads(m["steps"] or "{}")
        if m["stage"] == "order" or st.get("met"):
            c["done"] += 1
    for r in rows:
        r.update(cnt.get(r["id"], {"n": 0, "done": 0}))
    return rows


@router.post("/camps")
async def camp_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    with db.cursor() as con:
        if b.get("id"):
            c = _camp(b["id"])
            if not (is_mgr(user) or c["created_by"] == user["username"]):
                raise HTTPException(403, "Chỉ quản lý hoặc người tạo mới sửa được chiến dịch")
            if b.get("delete"):
                con.execute("DELETE FROM care_touch WHERE member_id IN (SELECT id FROM care_members WHERE camp_id=?)", (c["id"],))
                con.execute("DELETE FROM care_members WHERE camp_id=?", (c["id"],))
                con.execute("DELETE FROM care_campaigns WHERE id=?", (c["id"],))
                return {"ok": True}
            con.execute("UPDATE care_campaigns SET name=?, start_d=?, end_d=?, budget=?, note=?, closed=? WHERE id=?",
                        ((b.get("name") or c["name"]).strip(), _d(b.get("start_d")) or c["start_d"], _d(b.get("end_d")),
                         _num(b.get("budget")), b.get("note") or "", 1 if b.get("closed") else 0, c["id"]))
            return {"ok": True, "id": c["id"]}
        if b.get("kind") not in KINDS or not (b.get("name") or "").strip():
            raise HTTPException(400, "Cần tên chiến dịch")
        cur = con.execute("INSERT INTO care_campaigns(kind,name,start_d,end_d,budget,note,closed,created,created_by) VALUES(?,?,?,?,?,?,0,?,?)",
                          (b["kind"], b["name"].strip(), _d(b.get("start_d")) or _today().isoformat(), _d(b.get("end_d")),
                           _num(b.get("budget")), b.get("note") or "", _now(), user["username"]))
        return {"ok": True, "id": cur.lastrowid}


def _relink(members):
    """Ghép khách chưa gắn KiotViet theo SĐT (khách mới vừa được tạo trên KiotViet)."""
    fix = []
    for m in members:
        if not m["customer_id"] and len(_ph(m["phone"])) >= 8:
            c = _match(phone=m["phone"], by_name=False)
            if c:
                m["customer_id"], m["code"] = c["id"], c["code"]
                fix.append((c["id"], c["code"], m["id"]))
    if fix:
        with db.cursor() as con:
            con.executemany("UPDATE care_members SET customer_id=?, code=? WHERE id=?", fix)


def _auto_order(ms, since):
    """Doanh số từ khi vào chiến dịch (since = {member id: ngày}); khách mới có đơn đầu tiên trên KiotViet thì tự chuyển bước Có đơn."""
    today = _today().isoformat()
    starts = [since[m["id"]][:10] for m in ms if m["customer_id"]]
    S = _sums([m["customer_id"] for m in ms], min(starts), today) if starts else {}
    upd = []
    for m in ms:
        lst = sorted(S.get(m["customer_id"]) or [])
        m["rev_since"], m["n_since"] = _win(lst, since[m["id"]][:10], today)
        if m["n_since"] and m["kind"] != "old" and m["stage"] not in ("order", "drop"):
            m["stage"] = "order"
            m["steps"]["order"] = next((d for d, v, k in lst if k and d >= since[m["id"]][:10]), today)
            upd.append((json.dumps(m["steps"]), m["id"]))
    if upd:
        with db.cursor() as con:
            con.executemany("UPDATE care_members SET stage='order', steps=? WHERE id=?", upd)


@router.get("/camps/{cid}")
def camp_detail(cid: int, sale: str = None, win: int = 30, user=Depends(current_user)):
    c = _camp(cid)
    win = win if win in (30, 60, 90) else 30
    seen = _sales_seen(user, sale)
    ms = [m for m in db.rows("SELECT * FROM care_members WHERE camp_id=? ORDER BY id", (cid,))
          if seen is None or (m["sale"] or "") in seen or m["created_by"] == user["username"]]
    _relink(ms)
    today = _today()
    start = c["start_d"] or today.isoformat()
    for m in ms:
        m["steps"] = json.loads(m["steps"] or "{}")
        m["data"] = json.loads(m["data"] or "{}")
    cids = [m["customer_id"] for m in ms]
    first, staff = _first_buy(cids), _staff_names()
    for m in ms:
        m["kind"] = kind_of(m["ctype"], m["customer_id"], first.get(m["customer_id"]), start,
                            "engage" if m["from_id"] else c["kind"], _is_staff(m, staff))     # from_id: đưa sang từ chiến dịch tương tác
        m["phase"] = phase_of(m["kind"])
    hidden = sum(1 for m in ms if m["kind"] == "staff")         # nhân viên công ty: không thuộc Khách tiềm năng, chỉ báo số đã ẩn
    ms = [m for m in ms if m["kind"] != "staff"]
    cids = [m["customer_id"] for m in ms]
    if c["kind"] == "gift":
        anchors = [m["anchor_d"] or start for m in ms] or [start]
        f = (date.fromisoformat(min(anchors)) - timedelta(days=win)).isoformat()
        S = _sums(cids, f, today.isoformat())
        for m in ms:
            a = date.fromisoformat(m["anchor_d"] or start)
            days = max(0, min(win, (today - a).days + 1))            # số ngày đã trôi qua sau khi tặng (tối đa = kỳ so sánh)
            m["days"] = days
            lst = S.get(m["customer_id"])
            m["rev_before"], m["n_before"] = _win(lst, (a - timedelta(days=days)).isoformat(), (a - timedelta(days=1)).isoformat()) if days else (0, 0)
            m["rev_after"], m["n_after"] = _win(lst, a.isoformat(), (a + timedelta(days=days - 1)).isoformat()) if days else (0, 0)
        steps = [k for k, _ in GIFT_STEPS]
        def agg(rows):
            n = len(rows)
            o = {"n": n, "cost": round(sum(m["cost"] or 0 for m in rows)), "rev_before": sum(m["rev_before"] for m in rows),
                 "rev_after": sum(m["rev_after"] for m in rows), "bought": sum(1 for m in rows if m["n_after"]),
                 "linked": sum(1 for m in rows if m["customer_id"]), "other": sum(1 for m in rows if m["kind"] == "other")}
            for k in steps:
                o[k] = sum(1 for m in rows if m["steps"].get(k))
            o["diff"] = o["rev_after"] - o["rev_before"]
            return o
    else:
        _auto_order(ms, {m["id"]: start for m in ms})
        def agg(rows):
            o = {"n": len(rows), "new": sum(1 for m in rows if m["kind"] != "old"),
                 "rev": sum(m["rev_since"] for m in rows if m["kind"] != "old"),
                 "won": sum(1 for m in rows if m["kind"] == "won")}
            for k in ENG_ORDER:
                o[k] = sum(1 for m in rows if m["stage"] == k)
            for k, _ in PHASES:
                o[k] = sum(1 for m in rows if m["phase"] == k)
            return o
    by = {}
    for m in ms:
        by.setdefault(m["sale"] or "(Chưa gán)", []).append(m)
    by_sale = [dict(agg(v), sale=k) for k, v in sorted(by.items(), key=lambda kv: -len(kv[1]))]
    return {"camp": c, "members": ms, "summary": dict(agg(ms), staff_hidden=hidden), "by_sale": by_sale, "win": win, "today": today.isoformat(),
            "can_edit": is_mgr(user) or c["created_by"] == user["username"]}


M_COLS = ("name", "phone", "address", "sale", "ctype", "brand", "link", "gift", "note")


def _member_vals(b, user, camp, old=None):
    c = _match(b.get("code"), b.get("phone"), b.get("name")) if not (old and old["customer_id"]) or b.get("code") else None
    v = {k: (str(b[k]).strip() if b.get(k) is not None else (old or {}).get(k) or "") for k in M_COLS}
    v["customer_id"] = c["id"] if c else (old or {}).get("customer_id")
    v["code"] = c["code"] if c else (old or {}).get("code") or (b.get("code") or "").strip()
    if c:
        v["name"] = v["name"] or c["name"]
        v["phone"] = v["phone"] or c["phone"] or ""
        v["address"] = v["address"] or c["address"] or ""
        v["sale"] = v["sale"] or (c["sale"] if c["sale"] != "(Chưa gán)" else "")
    v["sale"] = v["sale"] or (_my_sale(user) if not old else "") or ""     # nhận khách chưa chia: dùng nút Tôi nhận chăm (/claim)
    if v["ctype"] not in CTYPES:
        v["ctype"] = ""
    if not v["ctype"]:
        v["ctype"] = "old" if c and (c["total_invoiced"] or 0) > 0 else "new"
    v["cost"] = _num(b["cost"]) if b.get("cost") is not None else (old or {}).get("cost") or 0
    v["anchor_d"] = _d(b["anchor_d"]) if b.get("anchor_d") is not None else (old or {}).get("anchor_d") or ""
    data = json.loads((old or {}).get("data") or "{}")
    for k in ("inner", "excl", "status", "photo", "zalo", "profile", "gift_at") + tuple(k for k, _ in ENG_PF):
        if b.get(k) is not None:
            data[k] = str(b[k]).strip()[:300]
    v["data"] = json.dumps(data, ensure_ascii=False)
    return v


def _dup(con, camp_id, v, skip_id=None):
    for m in con.execute("SELECT id, customer_id, phone, name FROM care_members WHERE camp_id=?", (camp_id,)).fetchall():
        if m["id"] == skip_id:
            continue
        if (v["customer_id"] and m["customer_id"] == v["customer_id"]) or (len(_ph(v["phone"])) >= 8 and _ph(m["phone"]) == _ph(v["phone"])) \
                or (not v["customer_id"] and not _ph(v["phone"]) and _nm(m["name"]) == _nm(v["name"])):
            return m["id"]
    return None


def _insert(con, camp, v, user, steps=None, stage=None, from_id=None):
    cur = con.execute("""INSERT INTO care_members(camp_id,customer_id,code,name,phone,address,sale,ctype,brand,link,gift,cost,stage,steps,
        anchor_d,note,data,from_id,created,created_by,updated,updated_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (camp["id"], v["customer_id"], v["code"], v["name"], v["phone"], v["address"], v["sale"], v["ctype"], v["brand"], v["link"],
                       v["gift"], v["cost"], stage or ("plan" if camp["kind"] == "engage" else ""),
                       json.dumps(steps or ({"plan": _today().isoformat()} if camp["kind"] == "engage" else {})),
                       v["anchor_d"], v["note"], v["data"], from_id, _now(), user["username"], _now(), user["username"]))
    return cur.lastrowid


@router.post("/camps/{cid}/members")
async def member_save(cid: int, request: Request, user=Depends(current_user)):
    camp = _camp(cid)
    b = await request.json()
    with db.cursor() as con:
        if b.get("id"):
            old = db.one("SELECT * FROM care_members WHERE id=? AND camp_id=?", (b["id"], cid))
            if not old:
                raise HTTPException(404)
            if not _can_row(user, old["sale"], old["created_by"]):
                raise HTTPException(403, "Khách này thuộc sale khác")
            if b.get("delete"):
                con.execute("DELETE FROM care_touch WHERE member_id=?", (old["id"],))
                con.execute("DELETE FROM care_members WHERE id=?", (old["id"],))
                return {"ok": True}
            v = _member_vals(b, user, camp, old)
            if not v["name"]:
                raise HTTPException(400, "Cần tên khách")
            con.execute("""UPDATE care_members SET customer_id=?,code=?,name=?,phone=?,address=?,sale=?,ctype=?,brand=?,link=?,gift=?,cost=?,
                anchor_d=?,note=?,data=?,updated=?,updated_by=? WHERE id=?""",
                        (v["customer_id"], v["code"], v["name"], v["phone"], v["address"], v["sale"], v["ctype"], v["brand"], v["link"], v["gift"],
                         v["cost"], v["anchor_d"], v["note"], v["data"], _now(), user["username"], old["id"]))
            return {"ok": True, "id": old["id"]}
        v = _member_vals(b, user, camp)
        if not v["name"]:
            raise HTTPException(400, "Cần tên khách")
        if _dup(con, cid, v):
            raise HTTPException(400, f"{v['name']} đã có trong chiến dịch này")
        return {"ok": True, "id": _insert(con, camp, v, user)}


@router.post("/camps/{cid}/members/bulk")
async def member_bulk(cid: int, request: Request, user=Depends(current_user)):
    """Thêm nhiều khách: dán từ sheet (items) hoặc chọn từ bảng Chân dung (codes)."""
    camp = _camp(cid)
    b = await request.json()
    items = list(b.get("items") or [])[:2000] + [{"code": c} for c in (b.get("codes") or [])[:2000]]
    made = skipped = unmatched = 0
    with db.cursor() as con:
        for it in items:
            if it.get("code") and not it.get("name") and not _match(code=it["code"]):     # mã chỉ có trong bảng Chân dung
                p = con.execute("SELECT name, phone, sale, data FROM cust_profiles WHERE code=?", (str(it["code"]).strip().upper(),)).fetchone()
                if p:
                    it = dict(it, name=p["name"], phone=p["phone"], sale=p["sale"], address=json.loads(p["data"] or "{}").get("address", ""))
            v = _member_vals(it, user, camp)
            if not v["name"]:
                skipped += 1
                continue
            if _dup(con, cid, v):
                skipped += 1
                continue
            steps = {}
            if camp["kind"] == "gift":
                if v["anchor_d"]:
                    steps["sent"] = v["anchor_d"]
                steps = steps or None
            _insert(con, camp, v, user, steps=steps)
            made += 1
            unmatched += 0 if v["customer_id"] else 1
    return {"ok": True, "created": made, "skipped": skipped, "unmatched": unmatched}


def _member(mid, user):
    m = db.one("SELECT * FROM care_members WHERE id=?", (mid,))
    if not m:
        raise HTTPException(404)
    if not _can_row(user, m["sale"], m["created_by"]):
        raise HTTPException(403, "Khách này thuộc sale khác")
    return m


@router.post("/members/{mid}/step")
async def member_step(mid: int, request: Request, user=Depends(current_user)):
    """Tặng quà: bật / tắt một bước chăm. Tương tác: chuyển bước."""
    m = _member(mid, user)
    b = await request.json()
    steps = json.loads(m["steps"] or "{}")
    today = _today().isoformat()
    stage, anchor = m["stage"], m["anchor_d"]
    if b.get("stage"):
        if b["stage"] not in [k for k, _ in ENG_STAGES]:
            raise HTTPException(400)
        stage = b["stage"]
        steps[stage] = _d(b.get("d")) or today
    else:
        k = b.get("key")
        if k not in [x for x, _ in GIFT_STEPS]:
            raise HTTPException(400)
        if b.get("on"):
            steps[k] = _d(b.get("d")) or today
            if k == "sent" and not anchor:
                anchor = steps[k]
        else:
            steps.pop(k, None)
    with db.cursor() as con:
        con.execute("UPDATE care_members SET steps=?, stage=?, anchor_d=?, updated=?, updated_by=? WHERE id=?",
                    (json.dumps(steps), stage, anchor, _now(), user["username"], mid))
    return {"ok": True, "steps": steps, "stage": stage, "anchor_d": anchor}


@router.post("/members/{mid}/copy")
async def member_copy(mid: int, request: Request, user=Depends(current_user)):
    """Đưa khách từ chiến dịch tương tác sang một chiến dịch tặng quà (vào tệp)."""
    m = _member(mid, user)
    b = await request.json()
    camp = _camp(int(b.get("camp_id") or 0))
    v = {k: m[k] or "" for k in M_COLS}
    v.update(customer_id=m["customer_id"], code=m["code"] or "", cost=0, anchor_d="", data="{}")
    with db.cursor() as con:
        if _dup(con, camp["id"], v):
            raise HTTPException(400, f"{m['name']} đã có trong {camp['name']}")
        nid = _insert(con, camp, v, user, from_id=mid)
        steps = json.loads(m["steps"] or "{}")          # vào tệp quà / hẹn gặp là nhánh phụ: giữ nguyên bước đang tương tác
        steps["pool"] = steps.get("pool") or _today().isoformat()
        con.execute("UPDATE care_members SET steps=?, updated=?, updated_by=? WHERE id=?", (json.dumps(steps), _now(), user["username"], mid))
    return {"ok": True, "id": nid}


@router.post("/members/{mid}/lead")
async def member_lead(mid: int, user=Depends(current_user)):
    """Đưa khách tương tác vào phễu Khách tiềm năng để sale theo tới khi chốt."""
    m = _member(mid, user)
    if m["lead_id"] and db.one("SELECT id FROM leads WHERE id=?", (m["lead_id"],)):
        raise HTTPException(400, "Khách này đã có trong phễu khách tiềm năng")
    camp = _camp(m["camp_id"])
    with db.cursor() as con:
        cur = con.execute("""INSERT INTO leads(name,phone,source,sale,status,note,address,product_interest,created,updated,created_by)
            VALUES(?,?,?,?,'contacted',?,?,?,?,?,?)""",
                          (m["name"], m["phone"] or "", "Tương tác: " + camp["name"], m["sale"] or "",
                           "\n".join(x for x in (m["note"], m["link"]) if x), m["address"] or "", m["brand"] or "", _now(), _now(), user["username"]))
        con.execute("UPDATE care_members SET lead_id=? WHERE id=?", (cur.lastrowid, mid))
    return {"ok": True, "lead_id": cur.lastrowid}


# ===========================================================================
# Chân dung khách hàng
# ===========================================================================
def _profile_rows(user, sale=None):
    seen = _sales_seen(user, sale)
    rows = db.rows(f"""SELECT p.code, p.customer_id, COALESCE(c.name, p.name) name, COALESCE(NULLIF(c.contact_number,''), p.phone) phone,
        CASE WHEN c.id IS NOT NULL THEN {sale_expr()} ELSE COALESCE(p.sale,'') END sale, p.sale sale_sheet, p.data, p.updated, p.updated_by,
        c.total_revenue, c.debt cur_debt FROM cust_profiles p LEFT JOIN customers c ON c.id=p.customer_id ORDER BY p.code""")
    return [r for r in rows if seen is None or (r["sale"] or "") in seen]


@router.get("/profiles")
def profiles(sale: str = None, user=Depends(current_user)):
    rows = _profile_rows(user, sale)
    f90 = (_today() - timedelta(days=90)).isoformat()
    buy = {r["c"]: r for r in db.rows("""SELECT customer_id c, MAX(substr(purchase_date,1,10)) last_d,
        SUM(CASE WHEN purchase_date>=? THEN COALESCE(net_total,total) END) rev90 FROM invoices WHERE status=1 GROUP BY 1""", (f90,))}
    out = []
    for r in rows:
        d = json.loads(r.pop("data") or "{}")
        b = buy.get(r["customer_id"]) or {}
        r.update({k: d.get(k, "") for k in PF_SHORT})
        r.update(filled=sum(1 for k in PF_KEYS if str(d.get(k) or "").strip()), last_d=b.get("last_d") or "", rev90=round(b.get("rev90") or 0))
        out.append(r)
    n_cust = db.one("SELECT COUNT(*) n FROM customers WHERE is_active=1")["n"]
    return {"rows": out, "total_fields": len(PF_KEYS), "customers": n_cust}


@router.get("/profiles/{code}")
def profile_one(code: str, user=Depends(current_user)):
    code = code.strip().upper()
    p = db.one("SELECT * FROM cust_profiles WHERE code=?", (code,))
    c = _match(code=code)
    if not p and not c:
        raise HTTPException(404, "Không tìm thấy khách")
    sale = (c["sale"] if c else (p or {}).get("sale")) or ""
    if not _can_row(user, sale):
        raise HTTPException(403, "Khách này thuộc sale khác")
    return {"code": code, "customer_id": c["id"] if c else None, "name": (c or p)["name"], "phone": (c or p)["phone"], "sale": sale,
            "data": json.loads((p or {}).get("data") or "{}"), "updated": (p or {}).get("updated"), "updated_by": (p or {}).get("updated_by"),
            "in": db.rows("""SELECT k.id, k.kind, k.name, m.stage, m.steps FROM care_members m JOIN care_campaigns k ON k.id=m.camp_id
                             WHERE m.code=? OR (m.customer_id IS NOT NULL AND m.customer_id=?) ORDER BY k.id DESC""", (code, c["id"] if c else -1))}


def _put_profile(con, code, name, phone, sale, data, user, merge=True):
    code = str(code or "").strip().upper()
    if not code:
        return False
    c = _match(code=code)
    old = con.execute("SELECT data FROM cust_profiles WHERE code=?", (code,)).fetchone()
    d = json.loads(old["data"] or "{}") if old and merge else {}
    for k in PF_KEYS:
        v = str((data or {}).get(k) or "").strip()
        if v or not merge:
            d[k] = v
    vals = (c["id"] if c else None, (name or (c or {}).get("name") or "").strip(), str(phone or (c or {}).get("phone") or "").strip(),
            (sale or "").strip(), json.dumps(d, ensure_ascii=False), _now(), user["username"], code)
    if old:
        con.execute("UPDATE cust_profiles SET customer_id=?, name=?, phone=?, sale=COALESCE(NULLIF(?,''),sale), data=?, updated=?, updated_by=? WHERE code=?", vals)
    else:
        con.execute("INSERT INTO cust_profiles(customer_id,name,phone,sale,data,updated,updated_by,code) VALUES(?,?,?,?,?,?,?,?)", vals)
    return True


@router.post("/profiles")
async def profile_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    code = str(b.get("code") or "").strip().upper()
    c = _match(code=code)
    p = db.one("SELECT sale FROM cust_profiles WHERE code=?", (code,))
    if not code or not (c or p or is_mgr(user)):
        raise HTTPException(400, "Cần mã khách có trên KiotViet")
    if not _can_row(user, (c["sale"] if c else (p or {}).get("sale")) or ""):
        raise HTTPException(403, "Khách này thuộc sale khác")
    with db.cursor() as con:
        if b.get("delete"):
            if not is_mgr(user):
                raise HTTPException(403)
            con.execute("DELETE FROM cust_profiles WHERE code=?", (code,))
        else:
            miss = pf_missing(b.get("data") or {})          # sửa tay: phải điền đủ các mục bắt buộc (nhập từ sheet thì không bắt)
            if miss:                                        # giao diện tự tô đỏ từng ô thiếu; đây chỉ chặn khi lách giao diện
                raise HTTPException(400, f"Còn {len(miss)} ô bắt buộc chưa điền — tải lại trang (F5) để thấy các ô viền đỏ")
            _put_profile(con, code, b.get("name"), b.get("phone"), b.get("sale"), b.get("data") or {}, user, merge=False)
    return {"ok": True}


@router.post("/profiles/import")
async def profile_import(request: Request, user=Depends(current_user)):
    """Nhập từ file Chân dung khách hàng (dán từ Google Sheet). Ô trống không ghi đè dữ liệu đã có;
    replace=true thì chân dung của các khách trong lần nhập được thay hẳn bằng dữ liệu nhập (ô trống = xoá)."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý mới nhập hàng loạt")
    b = await request.json()
    n = linked = 0
    with db.cursor() as con:
        for r in list(b.get("rows") or [])[:1000]:
            if _put_profile(con, r.get("code"), r.get("name"), r.get("phone"), r.get("sale"), r.get("data") or {}, user,
                            merge=not b.get("replace")):
                n += 1
                linked += 1 if _match(code=r.get("code")) else 0
    return {"ok": True, "saved": n, "linked": linked}


# ===========================================================================
# Danh sách khách chung (tab Chân dung KH): mỗi khách một dòng. Khách cũ có chân dung 26 mục; khách mới lấy chân dung rút gọn
# ghi khi đi tương tác. Kèm loại khách (mới / cũ) và trạng thái chăm (sẽ / đang / đã / dừng) gộp qua mọi chiến dịch.
# ===========================================================================


def _sees(m, seen, sale, me):
    """Khách trong phạm vi xem: sale của mình / team; khách chưa chia sale và khách mình thêm thì ai cũng thấy,
    trừ khi đang lọc theo sale cụ thể (ô Sale trên thanh trên cùng)."""
    return seen is None or (m["sale"] or "") in seen or (not sale and (not m["sale"] or m["created_by"] == me))


@router.get("/people")
def people(sale: str = None, user=Depends(current_user)):
    seen = _sales_seen(user, sale)
    me = user["username"]
    camps = {c["id"]: c for c in db.rows("SELECT * FROM care_campaigns")}
    ms = [m for m in db.rows("SELECT * FROM care_members ORDER BY id") if m["camp_id"] in camps and _sees(m, seen, sale, me)]
    _relink(ms)
    P = {}

    def person(cid, code, phone, name, sale_):
        k = f"c{cid}" if cid else (f"p{_ph(phone)}" if len(_ph(phone)) >= 8 else f"n{_nm(name)}")
        p = P.get(k)
        if not p:
            p = P[k] = {"key": k, "customer_id": cid, "code": "", "name": name or "", "phone": phone or "", "sale": "",
                        "camps": [], "ctype": "", "since": "", "filled": 0, "has_profile": False, "pf": {}, "staff": False}
        p["sale"] = p["sale"] or sale_ or ""
        p["code"] = p["code"] or code or ""
        return p

    staff = _staff_names()
    for m in ms:
        c = camps[m["camp_id"]]
        p = person(m["customer_id"], m["code"], m["phone"], m["name"], m["sale"])
        p["staff"] = p["staff"] or _is_staff(m, staff)
        steps, data = json.loads(m["steps"] or "{}"), json.loads(m["data"] or "{}")
        stage = ENG_OLD.get(m["stage"], m["stage"]) or "plan"
        p["camps"].append({"id": m["id"], "camp_id": c["id"], "camp": c["name"], "kind": c["kind"], "closed": c["closed"],
                           "phase": gift_phase(steps) if c["kind"] == "gift" else eng_phase(stage), "stage": stage, "steps": steps,
                           "start_d": c["start_d"] or "", "sale": m["sale"] or "", "note": m["note"] or "", "gift": m["gift"] or ""})
        p["ctype"] = next((k for k in ("staff", "other", "old") if k in (p["ctype"], m["ctype"])), m["ctype"] or p["ctype"])
        p["since"] = min(x for x in (p["since"], c["start_d"] or "9") if x)
        for k in [k for k, _ in ENG_PF] + ["address"]:
            v = data.get(k) if k != "address" else m["address"]
            if v and not p["pf"].get(k):
                p["pf"][k] = v
    for r in _profile_rows(user, sale):
        d = json.loads(r["data"] or "{}")
        p = person(r["customer_id"], r["code"], r["phone"], r["name"], r["sale"])
        p.update(has_profile=True, filled=sum(1 for k in PF_KEYS if str(d.get(k) or "").strip()))
        for k in PF_SHORT + ["address"]:
            if d.get(k):
                p["pf"][k] = d[k]
    rows = list(P.values())
    cids = [p["customer_id"] for p in rows if p["customer_id"]]
    first = _first_buy(cids)
    f90 = (_today() - timedelta(days=90)).isoformat()
    buy = {}
    for i in range(0, len(cids), 400):
        part = cids[i:i + 400]
        for r in db.rows(f"""SELECT customer_id c, MAX(substr(purchase_date,1,10)) last_d,
                SUM(CASE WHEN purchase_date>=? THEN COALESCE(net_total,total) END) rev90 FROM invoices
                WHERE status=1 AND customer_id IN ({','.join('?' * len(part))}) GROUP BY 1""", (f90,) + tuple(part)):
            buy[r["c"]] = r
    for p in rows:
        p["since"] = "" if p["since"] == "9" else p["since"]
        b = buy.get(p["customer_id"]) or {}
        p["last_d"], p["rev90"] = b.get("last_d") or "", round(b.get("rev90") or 0)
        only_gift = bool(p["camps"]) and all(x["kind"] == "gift" for x in p["camps"])
        p["kind"] = kind_of(p["ctype"], p["customer_id"], first.get(p["customer_id"]), p["since"], "gift" if only_gift else "engage", p["staff"])
        eng = [x["stage"] for x in p["camps"] if x["kind"] == "engage"]
        dropped = bool(eng) and len(eng) == len(p["camps"]) and all(st == "drop" for st in eng)
        p["phase"], p["dropped"] = phase_of(p["kind"]), dropped
    rows = [p for p in rows if p["kind"] != "staff"]          # nhân viên công ty không thuộc Khách tiềm năng
    order = {"se": 0, "dang": 1}                                # khách mới cần làm quen lên đầu
    rows.sort(key=lambda p: (order[p["phase"]], p["dropped"], _nm(p["name"])))
    summ = {"n": len(rows), "kind": {k: sum(1 for p in rows if p["kind"] == k) for k in KIND_LABEL if k != "staff"},
            "phase": {k: sum(1 for p in rows if p["phase"] == k) for k, _ in PHASES},
            "profiles": sum(1 for p in rows if p["has_profile"])}
    return {"rows": rows, "summary": summ, "total_fields": len(PF_KEYS),
            "customers": db.one("SELECT COUNT(*) n FROM customers WHERE is_active=1")["n"]}


# ===========================================================================
# Đi tương tác: một bảng gộp khách của mọi chiến dịch tương tác đang mở (mỗi sự kiện / mỗi đợt đi tương tác = một chiến dịch).
# Khách gặp ở sự kiện → sếp vào tương tác → chia sale → sale làm quen → có Zalo → trao đổi bán hàng → có đơn.
# ===========================================================================
def _fb_link(s):
    """Chuẩn hoá link Facebook để so trùng: bỏ tham số theo dõi, m./mbasic./web. -> www."""
    s = str(s or "").strip()
    m = re.search(r"https?://[^\s<>\"']+", s)
    if not m:
        return ""
    u = m.group(0).rstrip(".,;)")
    if not re.match(r"https?://([a-z0-9-]+\.)*(facebook\.com|fb\.com|fb\.watch|fb\.me)(/|$)", u, re.I):
        return ""
    u = re.sub(r"^https?://(m|mbasic|web|touch|l)\.facebook\.com", "https://www.facebook.com", u, flags=re.I)
    u = re.sub(r"^http://", "https://", u)
    base, _, qs = u.partition("?")
    keep = [p for p in qs.split("&") if p.split("=")[0] in ("story_fbid", "id", "fbid", "v", "set")]
    return (base.rstrip("/") + ("?" + "&".join(keep) if keep else ""))[:500]


def _days(a, b):
    try:
        return max(0, (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days)
    except (TypeError, ValueError):
        return None


@router.get("/engage")
def engage(camp: int = 0, closed: int = 0, sale: str = None, user=Depends(current_user)):
    """Bảng khách đi tương tác. camp = một chiến dịch (0 = mọi chiến dịch đang mở); closed=1 gồm cả chiến dịch đã đóng."""
    camps = {c["id"]: c for c in db.rows("SELECT * FROM care_campaigns WHERE kind='engage' ORDER BY closed, COALESCE(start_d,'') DESC, id DESC")}
    pick = [camp] if camp in camps else [k for k, c in camps.items() if closed or not c["closed"]]
    me, mgr, my = user["username"], bool(is_mgr(user)), user.get("sale_name") or ""
    seen = _sales_seen(user, sale)
    ms = db.rows(f"SELECT * FROM care_members WHERE camp_id IN ({','.join('?' * len(pick))}) ORDER BY id DESC", pick) if pick else []
    ms = [m for m in ms if _sees(m, seen, sale, me)]
    _relink(ms)
    T = {}
    ids = [m["id"] for m in ms]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for t in db.rows(f"SELECT * FROM care_touch WHERE member_id IN ({','.join('?' * len(part))}) ORDER BY d, id", part):
            T.setdefault(t["member_id"], []).append(t)
    first, staff = _first_buy([m["customer_id"] for m in ms]), _staff_names()
    today = _today().isoformat()
    for m in ms:
        c = camps[m["camp_id"]]
        m["steps"], m["data"] = json.loads(m["steps"] or "{}"), json.loads(m["data"] or "{}")
        m["stage"] = ENG_OLD.get(m["stage"], m["stage"]) or "plan"
        m["camp"] = c["name"]
        m["kind"] = kind_of(m["ctype"], m["customer_id"], first.get(m["customer_id"]), c["start_d"], "engage", _is_staff(m, staff))
        m["phase"] = phase_of(m["kind"])
        tl = T.get(m["id"], [])
        m["touches"], m["n_touch"] = tl, len(tl)
        m["who"] = sorted({t["name"] for t in tl})
        m["mine_today"] = any(t["username"] == me and t["d"][:10] == today for t in tl)
        m["first"] = ((tl[0]["d"] if tl else "") or m["steps"].get("plan") or m["created"] or today)[:10]
        z = m["steps"].get("zalo")
        m["days_zalo"] = _days(m["first"], z) if z else None
        m["days_open"] = None if z else _days(m["first"], today)
        m["n_before_zalo"] = sum(1 for t in tl if z and t["d"][:10] <= z)
        m["can_edit"] = bool(_can_row(user, m["sale"], m["created_by"]))
    ms = [m for m in ms if m["kind"] != "staff"]
    _auto_order(ms, {m["id"]: camps[m["camp_id"]]["start_d"] or m["created"] or today for m in ms})
    zs = [m for m in ms if m["days_zalo"] is not None]
    live = [m for m in ms if m["stage"] != "drop"]
    by = {}
    for m in ms:
        o = by.setdefault(m["sale"] or "(Chưa chia)", {"n": 0, "se": 0, "dang": 0, "drop": 0, "won": 0, "rev": 0, "touch": 0})
        o["n"] += 1
        o[m["phase"]] += 1
        o["drop"] += m["stage"] == "drop"
        o["touch"] += m["n_touch"]
        if m["kind"] == "won":
            o["won"] += 1
            o["rev"] += m["rev_since"]
    stats = {"total": len(live), "stage": {k: sum(1 for m in ms if m["stage"] == k) for k in ENG_ORDER},
             "phase": {k: sum(1 for m in ms if m["phase"] == k) for k, _ in PHASES},
             "wait": sum(1 for m in live if not m["sale"] and m["stage"] != "order"),
             "new": sum(1 for m in live if m["kind"] == "new"), "old": sum(1 for m in live if m["kind"] == "old"),
             "won": sum(1 for m in ms if m["kind"] == "won"), "won_rev": sum(m["rev_since"] for m in ms if m["kind"] == "won"),
             "zalo": len(zs), "avg_days": round(sum(m["days_zalo"] for m in zs) / len(zs), 1) if zs else None,
             "avg_touch": round(sum(m["n_before_zalo"] for m in zs) / len(zs), 1) if zs else None}
    n = {r["camp_id"]: r["n"] for r in db.rows("SELECT camp_id, COUNT(*) n FROM care_members GROUP BY camp_id")}
    return {"rows": ms, "camps": [dict(c, n=n.get(k, 0), can_edit=mgr or c["created_by"] == me) for k, c in camps.items()],
            "camp": camp if camp in camps else 0, "stages": ENG_STAGES, "touch_kinds": TOUCH_KINDS, "pf": ENG_PF, "potential": POTENTIAL,
            "mgr": mgr, "me": me, "my_sale": my, "stats": stats,
            "by_sale": [dict(v, sale=k) for k, v in sorted(by.items(), key=lambda kv: -kv[1]["n"])]}


@router.post("/camps/{cid}/links")
async def add_links(cid: int, request: Request, user=Depends(current_user)):
    """Đưa link bài viết Facebook của khách vào chiến dịch tương tác (dán nhiều dòng; mỗi dòng một link, có thể kèm tên khách)."""
    camp = _camp(cid)
    if camp["kind"] != "engage":
        raise HTTPException(400, "Chỉ chiến dịch đi tương tác mới nhận link")
    b = await request.json()
    note = str(b.get("note") or "").strip()[:500]
    today = _today().isoformat()
    boss = bool(b.get("boss"))               # sếp đã vào thả tim / bình luận các bài này trước khi gom link
    added, dups, bad = [], [], []
    with db.cursor() as con:
        have = {r["link"]: dict(r) for r in con.execute("""SELECT m.id, m.name, m.link, c.name camp FROM care_members m JOIN care_campaigns c
                                                           ON c.id=m.camp_id WHERE c.kind='engage' AND COALESCE(m.link,'')<>''""").fetchall()}
        for line in str(b.get("links") or "").replace("\r", "").split("\n"):
            line = line.strip()
            if not line:
                continue
            link = _fb_link(line)
            if not link:
                bad.append(line[:80])
                continue
            if link in have:
                r = have[link]
                dups.append({"id": r["id"], "name": r["name"] or link, "camp": r["camp"]})
                continue
            name = (re.sub(r"https?://\S+", "", line).strip(" -–|\t,;") or str(b.get("name") or "").strip())[:120]
            v = {k: "" for k in M_COLS}
            v.update(name=name or "(chưa có tên)", link=link, note=note, ctype="new", customer_id=None, code="", cost=0, anchor_d="", data="{}")
            added.append(_insert(con, camp, v, user, steps={"plan": today, "boss": today} if boss else None, stage="boss" if boss else None))
            have[link] = {"id": added[-1], "name": name, "camp": camp["name"]}
    return {"ok": True, "added": len(added), "ids": added, "dups": dups, "bad": bad}


@router.post("/members/{mid}/touch")
async def member_touch(mid: int, request: Request, user=Depends(current_user)):
    """Ghi một lần tương tác của người đang đăng nhập (ai có trang Khách tiềm năng cũng ghi được, kể cả khách sale khác chăm).
    Sếp (Ban giám đốc) tương tác khách đang "Sẽ tương tác" → "Sếp đã tương tác"; sale phụ trách tương tác → "Sale đang làm quen"."""
    m = db.one("SELECT * FROM care_members WHERE id=?", (mid,))
    if not m:
        raise HTTPException(404, "Không có khách này")
    b = await request.json()
    with db.cursor() as con:
        if b.get("delete"):
            t = con.execute("SELECT * FROM care_touch WHERE id=? AND member_id=?", (b["delete"], mid)).fetchone()
            if t and (t["username"] == user["username"] or is_mgr(user)):
                con.execute("DELETE FROM care_touch WHERE id=?", (t["id"],))
            return {"ok": True}
        kind = b.get("kind") if b.get("kind") in dict(TOUCH_KINDS) else "like"
        d = _d(b.get("d")) or _today().isoformat()
        con.execute("INSERT INTO care_touch(member_id,username,name,kind,d,note,created) VALUES(?,?,?,?,?,?,?)",
                    (mid, user["username"], user.get("display_name") or user["username"], kind, d, str(b.get("note") or "").strip()[:300], _now()))
        stage, steps = ENG_OLD.get(m["stage"], m["stage"]) or "plan", json.loads(m["steps"] or "{}")
        new = stage
        if stage == "plan" and user.get("role") in ("admin", "bgd"):
            new = "boss"
        elif stage in ("plan", "boss", "assign") and m["sale"] and m["sale"] == user.get("sale_name"):
            new = "touch"
        if new != stage:
            steps[new] = steps.get(new) or d
        con.execute("UPDATE care_members SET stage=?, steps=?, updated=?, updated_by=? WHERE id=?", (new, json.dumps(steps), _now(), user["username"], mid))
    return {"ok": True, "stage": new}


@router.post("/members/{mid}/claim")
async def member_claim(mid: int, request: Request, user=Depends(current_user)):
    """Chia khách cho sale: quản lý chia cho bất kỳ ai; sale tự nhận khách chưa có ai chăm, hoặc trả lại khách của mình."""
    m = db.one("SELECT * FROM care_members WHERE id=?", (mid,))
    if not m:
        raise HTTPException(404, "Không có khách này")
    b = await request.json()
    sale, my, cur = str(b.get("sale") or "").strip()[:80], user.get("sale_name") or "", m["sale"] or ""
    if not is_mgr(user) and not ((not cur and sale and sale == my) or (cur and cur == my and not sale)):
        raise HTTPException(403, "Chỉ quản lý chia khách cho sale khác; bạn chỉ tự nhận khách chưa có ai chăm")
    stage, steps = ENG_OLD.get(m["stage"], m["stage"]) or "plan", json.loads(m["steps"] or "{}")
    if sale and stage in ("plan", "boss"):
        stage = "assign"
        steps["assign"] = _today().isoformat()
    with db.cursor() as con:
        con.execute("UPDATE care_members SET sale=?, stage=?, steps=?, updated=?, updated_by=? WHERE id=?",
                    (sale, stage, json.dumps(steps), _now(), user["username"], mid))
    return {"ok": True, "sale": sale, "stage": stage}


# ===========================================================================
# Nâng cấp dữ liệu bản trước (chạy mỗi lần khởi động; chạy lại không sinh trùng)
# ===========================================================================
_FB_STAGE = {"new": "plan", "boss": "boss", "touch": "touch", "zalo": "zalo", "care": "talk", "gift": "talk", "drop": "drop"}
FB_CAMP = "Khách gặp ở sự kiện"


def upgrade():
    """1) Mã bước cũ của chiến dịch tương tác (reply / pool / met) → bước mới.
    2) Bảng "Khách mới từ sự kiện" (care_fb) → chiến dịch đi tương tác theo từng sự kiện, kèm lịch sử tương tác. Bảng cũ giữ nguyên."""
    n = 0
    with db.cursor() as con:
        for m in con.execute("""SELECT m.id, m.stage FROM care_members m JOIN care_campaigns c ON c.id=m.camp_id
                                WHERE c.kind='engage' AND m.stage IN ('reply','pool','met')""").fetchall():
            con.execute("UPDATE care_members SET stage=? WHERE id=?", (ENG_OLD[m["stage"]], m["id"]))
        done = {r["src"] for r in con.execute("SELECT src FROM care_members WHERE src LIKE 'fb:%'")}
        fbs = [dict(r) for r in con.execute("SELECT * FROM care_fb ORDER BY id").fetchall() if f"fb:{r['id']}" not in done]
        if not fbs:
            return 0
        T = {}
        for t in con.execute("SELECT * FROM care_fb_touch ORDER BY d, id").fetchall():
            T.setdefault(t["fb_id"], []).append(dict(t))
        ev = lambda r: (r["event"] or "").strip() or FB_CAMP
        bosses = {u["username"] for u in con.execute("SELECT username FROM crm_users WHERE role IN ('admin','bgd')")}
        cids = {}
        for r in fbs:
            e = ev(r)
            if e not in cids:
                c = con.execute("SELECT id FROM care_campaigns WHERE kind='engage' AND name=?", (e,)).fetchone()
                start = min((x["created"] or "")[:10] for x in fbs if ev(x) == e) or _today().isoformat()
                cids[e] = c["id"] if c else con.execute(
                    """INSERT INTO care_campaigns(kind,name,start_d,end_d,budget,note,closed,created,created_by)
                       VALUES('engage',?,?,'',0,'Chuyển từ tab Khách mới từ sự kiện',0,?,'Tự chuyển')""", (e, start, _now())).lastrowid
            tl = T.get(r["id"], [])
            old = json.loads(r["data"] or "{}")
            data = {k: v for k, v in {"who": old.get("ctype"), "area": old.get("area"), "scale": old.get("scale"), "need": old.get("need"),
                                      "potential": old.get("potential"), "zalo": r["zalo"], "profile": r["profile"], "gift_at": r["gift_at"]}.items() if v}
            st = "drop" if r["status"] == "drop" else "gift" if r["gift_at"] else "care" if r["sale"] else "zalo" if r["zalo_at"] else "touch" if tl else "new"
            if st == "touch" and all(t["username"] in bosses for t in tl):      # mới chỉ có sếp vào tương tác
                st = "boss"
            steps = {"plan": (r["created"] or "")[:10]}
            for k, v in (("boss" if st == "boss" else "touch", tl[0]["d"] if tl else ""), ("zalo", r["zalo_at"]), ("assign", r["assigned_at"]), ("pool", r["gift_at"])):
                if v:
                    steps[k] = v[:10]
            c = _match(phone=r["phone"], by_name=False) if r["phone"] else None
            mid = con.execute("""INSERT INTO care_members(camp_id,customer_id,code,name,phone,address,sale,ctype,brand,link,gift,cost,stage,steps,
                    anchor_d,note,data,created,created_by,updated,updated_by,src) VALUES(?,?,?,?,?,'',?,?,'',?,?,0,?,?,'',?,?,?,?,?,?,?)""",
                              (cids[ev(r)], c["id"] if c else None, c["code"] if c else "", r["name"] or "(chưa có tên)", r["phone"] or "",
                               r["sale"] or "", "old" if c and (c["total_invoiced"] or 0) > 0 else "new", r["link"] or "", r["gift"] or "",
                               _FB_STAGE[st], json.dumps(steps), r["note"] or "", json.dumps(data, ensure_ascii=False), r["created"], r["created_by"],
                               r["updated"], r["created_by"], f"fb:{r['id']}")).lastrowid
            con.executemany("INSERT INTO care_touch(member_id,username,name,kind,d,note,created) VALUES(?,?,?,?,?,?,?)",
                            [(mid, t["username"], t["name"], t["kind"], t["d"], t["note"], t["created"]) for t in tl])
            n += 1
    return n


@router.post("/members/claim_bulk")
async def member_claim_bulk(request: Request, user=Depends(current_user)):
    """Chia đều nhiều khách chưa có ai chăm cho các sale (quản lý): {ids: [...], sales: ["Sales A", "Sales B"]}."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý chia khách hàng loạt")
    b = await request.json()
    ids = [int(x) for x in (b.get("ids") or [])][:2000]
    sales = list(dict.fromkeys(str(s).strip()[:80] for s in (b.get("sales") or []) if str(s).strip()))
    if not ids or not sales:
        raise HTTPException(400, "Chọn khách và ít nhất một sale")
    today, by = _today().isoformat(), {s: 0 for s in sales}
    with db.cursor() as con:
        rows = con.execute(f"""SELECT m.* FROM care_members m JOIN care_campaigns c ON c.id=m.camp_id WHERE c.kind='engage'
                               AND m.id IN ({','.join('?' * len(ids))}) AND COALESCE(m.sale,'')='' AND COALESCE(m.stage,'') NOT IN ('order','drop')
                               ORDER BY m.id""", ids).fetchall()
        for i, m in enumerate(rows):
            sale = sales[i % len(sales)]
            stage, steps = ENG_OLD.get(m["stage"], m["stage"]) or "plan", json.loads(m["steps"] or "{}")
            if stage in ("plan", "boss"):
                stage, steps["assign"] = "assign", today
            con.execute("UPDATE care_members SET sale=?, stage=?, steps=?, updated=?, updated_by=? WHERE id=?",
                        (sale, stage, json.dumps(steps), _now(), user["username"], m["id"]))
            by[sale] += 1
    return {"ok": True, "n": len(rows), "by": by}
