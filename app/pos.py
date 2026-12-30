"""Hỗ trợ khách: chi phí bỏ ra cho khách và doanh số khách mua lại sau đó.

Thay 3 file Google Sheet đang theo dõi tay:
  * đi điểm bán / cửa hàng của khách (support tại điểm bán),
  * tặng quà cho khách trải nghiệm sản phẩm,
  * mời khách lên văn phòng ký hợp đồng (một buổi có thể nhiều khách).

Mỗi lần hỗ trợ: quà tặng (mã hàng × số lượng × đơn giá) + chi phí phát sinh (xăng xe, ăn uống, hoa…) = tổng chi phí.
Doanh số cần bán = tổng chi phí × hệ số (mặc định 100, tức chi phí chiếm 1% doanh số).
Doanh số sau hỗ trợ lấy từ hoá đơn KiotViet của các khách đó, từ ngày hỗ trợ, chỉ tính nhóm hàng đã chọn
(mặc định nhóm hàng đã tặng: tặng gì tính doanh số hàng ấy), trừ hàng trả, bỏ dòng hàng tặng 0 đồng.
"""
import json
import re
import unicodedata
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, excel, reports, pos_import
from .main_auth import current_user, is_mgr, can, scope
APPROVAL_SINCE = "2026-12-24"     # bắt đầu duyệt chi phí: lần hỗ trợ tạo trước ngày này / nhập từ sheet cũ (src) giữ như cũ

router = APIRouter(prefix="/api/pos")

KINDS = {"store": "Đi điểm bán", "gift": "Tặng quà trải nghiệm", "office": "Khách lên VP ký HĐ"}
STATUS = {"run": "Đang theo dõi", "done": "Đạt", "expired": "Hết hạn", "stopped": "Đã dừng"}
FACTOR = 100
# Hạn theo dõi khi để trống ô "Hạn đạt": None = không có hạn, theo dõi đến khi đạt (đúng như ô nhập ghi). Đặt số ngày (vd 60) thì hạn =
# ngày hỗ trợ + số ngày đó — đổi cả trạng thái Hết hạn, doanh số tính tới hạn và mục "sắp hết hạn" ở Việc cần làm (deadline());
# đổi thì sửa cả câu "Hạn theo dõi" trong ai_view.SO_TAY và chữ gợi ý ô Hạn đạt ở giao diện.
DEFAULT_DAYS = None
# Việc cần làm › "Hỗ trợ khách đang theo dõi" của sale phụ trách: chỉ lần có đề xuất chi phí đã duyệt xong (kế toán bán hàng + sếp).
# False: lần không có đề xuất (nhập từ sheet cũ, tạo trước khi có duyệt, không chi phí) không vào khối này. True = thêm cả các lần đó.
POS_TRACK_OLD = False
COUNTED = (1, 3)                   # hoá đơn hoàn thành (giống Thưởng chiến dịch)
# Nhóm hàng hay tặng: giao diện tự gợi ý từ tên mã hàng tặng (khớp theo tên hàng, giống Thưởng chiến dịch)
BRANDS = ["Dermaxilic", "Wonder Bath", "Krlab", "Eundan", "Nghệ"]


def _fold(s):
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _num(v):
    try:
        return float(str(v).replace(",", "").replace(" ", "") or 0) if not isinstance(v, (int, float)) else float(v)
    except ValueError:
        raise HTTPException(400, f"Số chưa đúng: {v}")


def _load(r):
    for k in ("customers", "gifts", "costs"):
        try:
            r[k] = json.loads(r.get(k) or "[]")
        except ValueError:
            r[k] = []
    r["brands"] = [b.strip() for b in (r.get("brands") or "").split(",") if b.strip()]
    r["gift_total"] = round(sum((g.get("qty") or 0) * (g.get("price") or 0) for g in r["gifts"]))
    r["cost_total"] = round(sum(c.get("amount") or 0 for c in r["costs"]))
    r["total"] = r["gift_total"] + r["cost_total"]
    r["target"] = round(r["total"] * (r.get("factor") or FACTOR))
    r["kind_vn"] = KINDS.get(r["kind"], r["kind"])
    return r


def _cust_map(codes):
    if not codes:
        return {}
    q = ",".join("?" * len(codes))
    return {c["code"]: c for c in db.rows(f"SELECT id, code, name, {reports.sale_expr()} sale FROM customers c WHERE c.code IN ({q})", tuple(codes))}


def name_key(name):
    """Tên ghi trong sheet -> phần để dò tên khách KiotViet (bỏ chị / c / team / vip / live / N7…)."""
    n, old = re.sub(r"\s+", " ", _fold(name)).strip(" .-"), None
    while n != old:
        old = n
        n = re.sub(r"^(chi|c|anh|a|em|team|nhom kh|nhom|khach hang|khach|kh|mp|vip|vvip|live|nt|n\d+)\s+", "", n).strip(" .-")
    return n


def match_name(key, custs):
    """Khách KiotViet có tên chứa đúng cụm tên này (2 chữ trở lên khớp nguyên cụm; 1 chữ thì từ 5 ký tự)."""
    if len(key.split()) >= 2:
        pat = re.compile(r"(^|[^a-z0-9])" + re.escape(key) + r"($|[^a-z0-9])")
        return [c for c in custs if pat.search(c["f"])]
    return [c for c in custs if c["f"].find(key) >= 0] if len(key) >= 5 else []


def pick_name(key, custs):
    """Tên ghi trong sheet -> đúng một khách KiotViet: bỏ khách chỉ mang tên đó kiểu "Team C <tên>"; còn nhiều khách trùng tên
    thì chọn khách mua nhiều nhất. Trả (khách, số khách trùng tên) hoặc (None, 0)."""
    hits = match_name(key, custs)
    if len(hits) > 1:
        team = re.compile(r"(team|nhom)\s+((c|chi|a|anh|em)\s+)?" + re.escape(key))
        own = [c for c in hits if not team.search(c["f"])]
        hits = own or hits
    if not hits:
        return None, 0
    return max(hits, key=lambda c: c.get("total_revenue") or 0), len(hits)


def _by_name(names):
    """Khách ghi bằng tên (không có mã) -> khách KiotViet mang đúng tên đó (mỗi tên một khách).
    Ô ghi nhiều người cách nhau dấu " - " (vd "Mai Anh - Thu Hà") thì ghép từng người."""
    if not names:
        return {}
    custs = db.rows(f"SELECT id, code, name, total_revenue, {reports.sale_expr()} sale FROM customers c WHERE c.is_active=1")
    for c in custs:
        c["f"] = _fold(c["name"])
    out = {}
    for n in names:
        got = {}
        for part in re.split(r"\s+[-–]\s+|\s*;\s*", n):
            c, dup = pick_name(name_key(part), custs)
            if c and c["id"] not in got:
                got[c["id"]] = {"id": c["id"], "code": c["code"], "name": c["name"], "sale": c["sale"], "part": part.strip(), "dup": dup}
        if got:
            out[n] = list(got.values())
    return out


def _lines(ids, since):
    """Dòng hàng có tiền (bán: +, trả: −) của các khách từ ngày since; kèm nhãn hiệu KiotViet để xét hàng độc quyền mới."""
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    out = db.rows(f"""SELECT i.customer_id cid, i.code, i.purchase_date d, d.product_code pc, d.product_name pn, d.quantity q, d.sub_total amt,
            COALESCE(NULLIF(d.trade_mark,''), p.trade_mark, '') tm, 'sale' kind
        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id LEFT JOIN products p ON p.id=d.product_id
        WHERE i.status IN ({",".join(map(str, COUNTED))}) AND i.customer_id IN ({q}) AND d.sub_total > 0 AND i.purchase_date >= ?""",
                  tuple(ids) + (since,))
    out += db.rows(f"""SELECT x.customer_id cid, x.code, x.return_date d, rd.product_code pc, rd.product_name pn, -rd.quantity q, -rd.sub_total amt,
            COALESCE(NULLIF(rd.trade_mark,''), p.trade_mark, '') tm, 'return' kind
        FROM return_details rd JOIN returns x ON x.id=rd.return_id LEFT JOIN products p ON p.id=rd.product_id
        WHERE x.customer_id IN ({q}) AND rd.sub_total > 0 AND x.return_date >= ?""", tuple(ids) + (since,))
    return sorted(out, key=lambda r: r["d"] or "")


def _match(line, brands, dqm, cmap):
    """Dòng hàng có tính vào doanh số sau hỗ trợ không: không chọn nhóm nào = mọi mặt hàng."""
    if not brands and not dqm:
        return True
    n = _fold(line["pn"])
    if any(_fold(b) in n for b in brands):
        return True
    return bool(dqm) and cmap.get(line["tm"] or "") == "excl_new"


def deadline(r):
    """Hạn theo dõi của một lần hỗ trợ (chuỗi ngày hoặc None): ô Hạn đạt đã nhập; để trống thì ngày hỗ trợ + DEFAULT_DAYS
    (DEFAULT_DAYS = None: không có hạn, theo dõi đến khi đạt)."""
    if r.get("end_day"):
        return str(r["end_day"])[:10]
    if DEFAULT_DAYS and r.get("day"):
        try:
            return (date.fromisoformat(str(r["day"])[:10]) + timedelta(days=DEFAULT_DAYS)).isoformat()
        except ValueError:
            return None
    return None


def compute(rows, with_lines=False):
    """Tính doanh số sau hỗ trợ, % đạt, ngày đạt và trạng thái cho từng lần hỗ trợ."""
    rows = [_load(dict(r)) for r in rows]
    codes = sorted({c["code"] for r in rows for c in r["customers"] if c.get("code")})
    cust = _cust_map(codes)
    groups = _by_name(sorted({c["name"] for r in rows for c in r["customers"] if not c.get("code") and c.get("name")}))
    since = min((r["day"] for r in rows if r.get("day")), default=None)
    ids = sorted({c["id"] for c in cust.values()} | {g["id"] for L in groups.values() for g in L})
    lines = _lines(ids, since) if since else []
    cmap = reports.cat_map()
    today = date.today().isoformat()
    for r in rows:
        dl = deadline(r)
        mine, sales = set(), set()
        for c in r["customers"]:
            k = cust.get(c.get("code"))
            c["sale"] = k["sale"] if k else ""
            c["linked"] = bool(k)
            c["group"] = [] if c.get("code") else [{x: g[x] for x in ("code", "name", "sale", "part", "dup")} for g in groups.get(c.get("name"), [])]
            if k:
                mine.add(k["id"])
                sales.add(k["sale"])
            for g in groups.get(c.get("name"), []) if not c.get("code") else []:
                mine.add(g["id"])
                sales.add(g["sale"])
        r["sales"] = sorted(x for x in sales if x)
        got, run, reached, per = [], 0, None, {}
        for ln in lines:
            if ln["cid"] not in mine or (ln["d"] or "")[:10] < r["day"] or (dl and (ln["d"] or "")[:10] > dl):
                continue
            if not _match(ln, r["brands"], r.get("dqm"), cmap):
                continue
            run += ln["amt"] or 0
            per[ln["cid"]] = per.get(ln["cid"], 0) + (ln["amt"] or 0)
            if reached is None and r["target"] and run >= r["target"]:
                reached = (ln["d"] or "")[:10]
            if with_lines:
                got.append(dict(ln, running=round(run)))
        r["revenue"] = round(run)
        for c in r["customers"]:                 # doanh số từng khách (cùng cách tính, cộng lại = Đã bán)
            k = cust.get(c.get("code"))
            c["revenue"] = round(per.get(k["id"], 0)) if k else None
            for g in c["group"]:
                g["revenue"] = round(per.get(next((x["id"] for x in groups.get(c.get("name"), []) if x["code"] == g["code"]), None), 0))
        r["pct"] = round(run / r["target"] * 100, 1) if r["target"] else None
        r["missing"] = max(0, r["target"] - r["revenue"])
        r["reached_at"] = reached if r["target"] and run >= r["target"] else None
        r["deadline"] = dl                       # hạn theo dõi (deadline()); None = theo dõi đến khi đạt
        r["days_left"] = (date.fromisoformat(dl) - date.fromisoformat(today)).days if dl else None
        r["status"] = ("stopped" if r.get("stopped") else "done" if r["reached_at"] else
                       "expired" if dl and today > dl else "run")
        r["status_vn"] = STATUS[r["status"]]
        if with_lines:
            r["lines"] = got
    return rows


def _visible(user, r, sc, book=None):
    """Người xem thấy lần hỗ trợ này không: phạm vi sale của khách, hoặc chính mình tạo / phụ trách. "Mình phụ trách" khớp tên như
    Việc cần làm (is_owner) để lần hỗ trợ hiện ở Việc cần làm của sale luôn bấm mở được (ô ghi khác hoa thường / dấu cách, tên hiển thị)."""
    if r.get("created_by") == user["username"]:
        return True
    if sc is None:
        return True
    names = [sc] if isinstance(sc, str) else list(sc)
    return any(s in names for s in r["sales"]) or (r.get("owner") or "") in names or is_owner(user, r.get("owner"), book)


def _can_edit(user, r):
    return is_mgr(user) or r.get("created_by") == user["username"]


def _attach_rq(rows):
    """Trạng thái đề xuất duyệt chi phí của từng lần hỗ trợ (rq: {code, status, status_vn, step} hoặc None)."""
    from . import request as rq
    m = rq.brief([r.get("rq_id") for r in rows])
    for r in rows:
        r["rq"] = m.get(r.get("rq_id"))
    return rows


def _list(user, sale=None):
    sc = scope(user, sale)
    rows = compute(db.rows("SELECT * FROM pos_support ORDER BY day DESC, id DESC"))
    book = owner_book() if sc is not None and (user.get("sale_name") or "").strip() else {}
    out = []
    for r in rows:
        if _visible(user, r, sc, book):
            r["can_edit"] = _can_edit(user, r)
            out.append(r)
    return _attach_rq(out)


# ---------------------------------------------------------------------------
# Việc cần làm của sale phụ trách (extras.inbox): lịch hôm nay · sắp hết hạn chưa đạt · đang theo dõi (đề xuất chi phí đã duyệt)
# ---------------------------------------------------------------------------
def owner_book():
    """Tên ghi ở ô Người phụ trách (đã gọn: chữ thường, bỏ dấu cách thừa) → tên sale, đúng như KPI tổng hợp đếm Hỗ trợ khách
    (kpi_total._known_sales: tên sale ở Xếp team / tài khoản). KHÔNG dùng bí danh sale (sale_aliases) vì KPI không dùng: ô ghi bí danh / viết tắt
    là "không khớp tên sale nào" ở KPI tổng hợp — quản lý gán tên ở đó (owner_fix ghi lại ô đúng tên sale) thì KPI, trang Sự kiện và
    Việc cần làm cùng nhận."""
    from . import kpi_total
    return kpi_total._known_sales()


def is_owner(user, owner, book=None):
    """Tài khoản này có phải sale phụ trách lần hỗ trợ không (chỉ tài khoản có tên sale): tên ở ô Người phụ trách khớp một sale (owner_book)
    thì đúng sale đó; không khớp sale nào thì so với tên hiển thị của chính tài khoản (như trước). Người khác không thấy."""
    from .kpi_total import _fold as F
    me, k = F(user.get("sale_name")), F(owner)
    if not me or not k:
        return False
    s = (owner_book() if book is None else book).get(k)
    return F(s) == me if s is not None else k == F(user.get("display_name"))


def owner_users(owner, book=None):
    """Tài khoản đang mở là sale phụ trách của tên này (để báo khi đề xuất chi phí duyệt xong)."""
    book = owner_book() if book is None else book
    return [u["username"] for u in db.rows("SELECT username, sale_name, display_name FROM crm_users WHERE COALESCE(active,1)=1 ORDER BY username")
            if is_owner(u, owner, book)]


def _tracked(r, approved):
    """Lần hỗ trợ vào khối "đang theo dõi": đề xuất chi phí đã duyệt xong; lần không có đề xuất theo POS_TRACK_OLD. Chờ duyệt / bị trả lại /
    từ chối / đã rút thì không (chờ duyệt, bị trả lại đã có ở mục Đề xuất)."""
    return r.get("rq_id") in approved if r.get("rq_id") else POS_TRACK_OLD


def _custs_of(r):
    """Khách của một lần hỗ trợ đã tính (compute): [{name, code, sale}] — khách có mã KiotViet, khách ghi bằng tên thì từng khách đã ghép."""
    out = []
    for c in r["customers"]:
        if c.get("linked"):
            out.append({"name": c.get("name") or c.get("code"), "code": c.get("code"), "sale": c.get("sale")})
        elif c.get("group"):
            out += [{"name": g["name"], "code": g["code"], "sale": g.get("sale")} for g in c["group"]]
        else:
            out.append({"name": c.get("name") or c.get("code"), "code": None, "sale": None})
    return out


def _track_custs(user, rows):
    """Khách của các dòng Việc cần làm: {id lần hỗ trợ: [{name, id}]} — id hồ sơ khách chỉ khi người xem mở được hồ sơ đó (có trang về khách,
    khách thuộc phạm vi sale được xem), không thì chỉ tên. Một truy vấn cho mọi dòng, phạm vi sale tính một lần (không N+1)."""
    from .main_auth import sees_customers, team_names
    got = {r["id"]: _custs_of(r) for r in rows}
    see = sees_customers(user)
    codes = sorted({c["code"] for L in got.values() for c in L if c["code"]}) if see else []
    ids = {x["code"]: x["id"] for x in db.rows(f"SELECT id, code FROM customers WHERE code IN ({','.join('?' * len(codes))})", tuple(codes))} if codes else {}
    names = team_names(user) if codes else None
    ok = (lambda s: True) if names is None else (lambda s: s in names)          # noqa: E731 — như main_auth.allowed
    return {k: [{"name": c["name"], "id": ids.get(c["code"]) if c["code"] and ok(c["sale"]) else None} for c in L] for k, L in got.items()}


def inbox(user, today, soon_days=7):
    """Hỗ trợ khách ở Việc cần làm của sale phụ trách → (pos_today, pos_soon, pos_track):
      * pos_today: lịch hỗ trợ hôm nay; pos_soon: còn ≤ soon_days ngày là hết hạn theo dõi (deadline) mà chưa đạt — hai loại này cộng vào số việc;
      * pos_track: đề xuất chi phí đã duyệt xong (kế toán bán hàng + sếp), đang theo dõi doanh số (chưa đạt, chưa hết hạn, chưa dừng) — thanh
        tiến độ Đã bán / Cần bán, KHÔNG cộng vào số việc (ngày nào cũng có thì số việc cần làm mất nghĩa).
    Tính lại mỗi lần mở, không tạo dòng trong bảng tasks: đạt / hết hạn / dừng là tự biến mất, không cần đóng tay."""
    t, soon = today.isoformat(), (today + timedelta(days=soon_days)).isoformat()
    book = owner_book()
    raw = [r for r in db.rows("SELECT * FROM pos_support WHERE COALESCE(stopped,0)=0 ORDER BY day DESC, id DESC") if is_owner(user, r["owner"], book)]
    rq_ids = [r["rq_id"] for r in raw if r.get("rq_id")]
    approved = {x["id"] for x in db.rows(f"SELECT id FROM rq_requests WHERE status='approved' AND id IN ({','.join('?' * len(rq_ids))})",
                                         tuple(rq_ids))} if rq_ids else set()
    def want(r):                                  # lọc trước khi tính doanh số: lần đã quá hạn theo dõi (Hết hạn) không vào khối nào
        dl = deadline(r)
        if r["day"] == t:
            return True
        if dl and dl < t:
            return False
        return _tracked(r, approved) or bool(dl and dl <= soon)
    cand = [r for r in raw if want(r)]
    p_today, p_soon, track = [], [], []
    for r in compute(cand) if cand else []:
        row = {"id": r["id"], "kind": r["kind"], "kind_vn": r["kind_vn"], "customers": [c.get("name") or c.get("code") for c in r["customers"]],
               "title": r.get("title") or "", "end_day": r.get("end_day") or "", "deadline": r["deadline"] or "", "target": r["target"],
               "revenue": r["revenue"], "missing": r["missing"], "pct": r["pct"]}
        run = r["status"] == "run" and r["target"]
        if r["day"] == t:
            p_today.append(row)
        elif run and r["deadline"] and t <= r["deadline"] <= soon:
            p_soon.append(dict(row, days_left=r["days_left"]))
        if run and _tracked(r, approved):
            track.append((r, {**row, "day": r["day"], "days_left": r["days_left"], "today": r["day"] == t,
                              "soon": r["days_left"] is not None and r["days_left"] <= soon_days,
                              "status": r["status"], "status_vn": r["status_vn"]}))
    custs = _track_custs(user, [r for r, _ in track])
    p_track = [dict(x, customers=custs[r["id"]]) for r, x in track]
    # lần đang được đếm vào số việc (hôm nay / sắp hết hạn) lên đầu, rồi hạn gần trước, không hạn cuối; cùng hạn: lần mới trước (thứ tự raw)
    p_track.sort(key=lambda x: (not (x["today"] or x["soon"]), x["days_left"] is None, x["days_left"] or 0))
    return p_today, p_soon, p_track


def on_approved(q, user, told=()):
    """Đề xuất chi phí q (id, code, title) của một lần hỗ trợ vừa duyệt xong (request.decide): lần đó vào Việc cần làm của sale phụ trách
    (inbox tính lại mỗi lần mở). Báo các tài khoản sale phụ trách qua live (khu vực 'postrack', chỉ người được báo nhận): chuông + thông báo
    đẩy (notify._record → push.send, bản thử không đẩy) mở Công việc › Việc cần làm, ai đang mở trang Công việc thấy nút nhỏ "Có cập nhật
    mới" (không tự tải lại). Sale phụ trách đã có trong told (người tạo / người theo dõi, sắp nhận "đã được chấp thuận") thì chuông đó gộp vào
    đây — một chuông, mở Việc cần làm thay vì trang Đề xuất. Trả các tài khoản đã báo để request.decide bỏ họ khỏi chuông của đề xuất."""
    r = db.one("SELECT * FROM pos_support WHERE rq_id=?", (q["id"],))
    if not r or r.get("stopped"):
        return set()
    x = compute([r])[0]
    if x["status"] != "run" or not x["target"]:      # đã đạt / hết hạn trước khi duyệt xong: không vào khối đang theo dõi
        return set()
    me = user["username"]
    who = [u for u in owner_users(r["owner"]) if u != me]
    if not who:
        return set()
    names = [c.get("name") or c.get("code") for c in x["customers"]]
    cust = (names[0] if names else "") + (f" +{len(names) - 1}" if len(names) > 1 else "")
    track = "cần bán " + f"{x['target']:,}".replace(",", ".") + "đ, theo dõi tiến độ ở Công việc › Việc cần làm"
    new, old = [u for u in who if u not in told], [u for u in who if u in told]
    from . import live
    if new:                                          # sale phụ trách khác người tạo: chưa biết đề xuất này
        live.emit("postrack", me, user.get("display_name"), f"Hỗ trợ khách đã duyệt chi phí: {x['kind_vn']} · {cust} — {track}",
                  notify=new, data={"link": "#tasks"})
    if old:                                          # người tạo chính là sale phụ trách (thường gặp): chuông "đã được chấp thuận" mở Việc cần làm
        live.emit("postrack", me, user.get("display_name"), f"{q.get('code') or ''}: đã được chấp thuận · {(q.get('title') or '')[:80]} — {track}",
                  notify=old, data={"link": "#tasks"})
    return set(who)


@router.get("")
def pos_list(sale: str = None, user=Depends(current_user)):
    rows = _list(user, sale)
    tot = sum(r["total"] for r in rows)
    rev = sum(r["revenue"] for r in rows)
    need = sum(r["target"] for r in rows)
    return {"rows": rows, "kinds": KINDS, "status": STATUS, "factor": FACTOR, "brands": BRANDS,
            "summary": {"n": len(rows), "done": sum(1 for r in rows if r["status"] == "done"), "cost": tot, "target": need,
                        "revenue": rev, "pct": round(rev / need * 100, 1) if need else None}}


@router.get("/products")
def pos_products(q: str = "", user=Depends(current_user)):
    """Tìm mã hàng để ghi quà tặng (đơn giá gợi ý = giá bán KiotViet, sửa được)."""
    q = q.strip()
    if len(q) < 2:
        return []
    like = f"%{q}%"
    return db.rows("""SELECT code, name, base_price price, cost FROM products WHERE is_active=1 AND (code LIKE ? OR name LIKE ?)
                      ORDER BY (code LIKE ?) DESC, name LIMIT 30""", (like, like, like))


@router.post("/import")
async def pos_import_run(request: Request, user=Depends(current_user)):
    """Nhập (hoặc nhập lại) dữ liệu cũ từ file Excel của 3 sheet cũ; nhập lại không tạo trùng."""
    import base64
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý được nhập dữ liệu cũ")
    b = await request.json()
    files = {}
    for k in pos_import.TABS:
        if (b.get(k) or {}).get("data"):
            try:
                files[k] = base64.b64decode(b[k]["data"], validate=True)
            except Exception:
                raise HTTPException(400, "File tải lên không hợp lệ")
            if len(files[k]) > 15_000_000:
                raise HTTPException(400, "File lớn hơn 15 MB")
    if not files:
        raise HTTPException(400, "Chọn ít nhất một file")
    try:
        return pos_import.run(files, user["username"])
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/{pid}")
def pos_detail(pid: int, user=Depends(current_user)):
    r = db.one("SELECT * FROM pos_support WHERE id=?", (pid,))
    if not r:
        raise HTTPException(404, "Không thấy lần hỗ trợ này")
    r = compute([r], with_lines=True)[0]
    if not _visible(user, r, scope(user)):
        raise HTTPException(403, "Không có quyền xem lần hỗ trợ này")
    r["can_edit"] = _can_edit(user, r)
    return _attach_rq([r])[0]


def _clean(b):
    kind = b.get("kind")
    if kind not in KINDS:
        raise HTTPException(400, "Chọn loại hỗ trợ")
    day = (b.get("day") or "")[:10]
    try:
        date.fromisoformat(day)
    except ValueError:
        raise HTTPException(400, "Ngày chưa đúng")
    end_day = (b.get("end_day") or "")[:10] or None
    if end_day:
        try:
            date.fromisoformat(end_day)
        except ValueError:
            raise HTTPException(400, "Hạn chưa đúng")
        if end_day < day:
            raise HTTPException(400, "Hạn phải sau ngày hỗ trợ")
    customers = []
    for c in b.get("customers") or []:
        code, name = str(c.get("code") or "").strip(), str(c.get("name") or "").strip()
        if code or name:
            customers.append({"code": code, "name": name})
    if not customers:
        raise HTTPException(400, "Nhập ít nhất một khách")
    known = _cust_map([c["code"] for c in customers if c["code"]])
    for c in customers:
        if c["code"] and c["code"] not in known:
            raise HTTPException(400, f"Không thấy khách mã {c['code']} trên KiotViet")
        if c["code"]:
            c["name"] = known[c["code"]]["name"]
    gifts = []
    for g in b.get("gifts") or []:
        name = str(g.get("name") or "").strip()
        if not name and not g.get("code"):
            continue
        qty, price = _num(g.get("qty") or 0), _num(g.get("price") or 0)
        if qty < 0 or price < 0:
            raise HTTPException(400, "Số lượng / đơn giá không được âm")
        gifts.append({"code": str(g.get("code") or "").strip(), "name": name, "qty": qty, "price": price})
    costs = []
    for c in b.get("costs") or []:
        name = str(c.get("name") or "").strip()
        amount = _num(c.get("amount") or 0)
        if not name and not amount:
            continue
        if amount < 0:
            raise HTTPException(400, "Chi phí không được âm")
        costs.append({"name": name or "Chi phí khác", "amount": amount})
    factor = _num(b.get("factor") or FACTOR)
    if factor <= 0:
        raise HTTPException(400, "Hệ số phải lớn hơn 0")
    brands = ",".join(x.strip() for x in re.split(r"[,;\n]", str(b.get("brands") or "")) if x.strip())
    return {"kind": kind, "day": day, "end_day": end_day, "owner": str(b.get("owner") or "").strip(), "title": str(b.get("title") or "").strip(),
            "customers": json.dumps(customers, ensure_ascii=False), "gifts": json.dumps(gifts, ensure_ascii=False),
            "costs": json.dumps(costs, ensure_ascii=False), "factor": factor, "brands": brands, "dqm": 1 if b.get("dqm") else 0,
            "stopped": 1 if b.get("stopped") else 0}


@router.post("")
async def pos_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    v = _clean(b)
    from . import kpi_total
    fixed = kpi_total.owner_ok(v["owner"])           # khác hoa thường / dấu cách: ghi đúng tên sale
    if fixed:
        v["owner"] = fixed
    now = datetime.now().isoformat(timespec="seconds")
    pid = b.get("id")
    new = _load(dict(v))
    old, rq_old, st = None, None, None
    if pid:
        old = db.one("SELECT * FROM pos_support WHERE id=?", (pid,))
        if not old:
            raise HTTPException(404, "Không thấy lần hỗ trợ này")
        if not _can_edit(user, dict(old)):
            raise HTTPException(403, "Chỉ người tạo hoặc quản lý được sửa")
        rq_old = old.get("rq_id")
        st = (db.one("SELECT status FROM rq_requests WHERE id=?", (rq_old,)) or {}).get("status") if rq_old else None
        if st in ("pending", "approved") and _load(dict(old))["total"] != new["total"]:
            raise HTTPException(400, "Chi phí " + ("đang chờ duyệt" if st == "pending" else "đã được duyệt") +
                                " nên không sửa được số tiền — muốn đổi thì rút đề xuất ở trang Đề xuất (đang chờ duyệt) hoặc tạo lần hỗ trợ mới")
    with db.cursor() as con:
        if pid:
            con.execute(f"UPDATE pos_support SET {','.join(k + '=?' for k in v)}, updated=? WHERE id=?", tuple(v.values()) + (now, pid))
        else:
            v.update(created_by=user["username"], created=now, updated=now)
            pid = con.execute(f"INSERT INTO pos_support({','.join(v)}) VALUES({','.join('?' * len(v))})", tuple(v.values())).lastrowid
    out = {"ok": True, "id": pid}
    if not fixed:
        out["owner_warn"] = f"Người phụ trách “{v['owner'] or '(trống)'}” không khớp tên sale nào nên lần hỗ trợ này chưa tính KPI — chọn đúng tên sale trong danh sách"
    legacy = bool(old) and not rq_old and (bool(old.get("src")) or (old.get("created") or "") < APPROVAL_SINCE)
    if new["total"] > 0 and not legacy:              # có chi phí → cần duyệt (lần cũ trước khi có duyệt thì giữ như cũ)
        owner = user                                 # đề xuất luôn đứng tên người tạo lần hỗ trợ (sale), kể cả khi quản lý sửa
        if old and old.get("created_by") and old["created_by"] != user["username"]:
            from . import config
            from .main_auth import resolve
            owner = resolve(old["created_by"], env=old["created_by"] == config.ADMIN_USER)
        if st in ("rejected", "cancelled") and _load(dict(old))["total"] == new["total"]:
            out["rq"] = {"id": rq_old, "status": st, "created": False}      # sửa chỗ khác: không tạo lại đề xuất đã bị từ chối / đã rút
        else:
            out["rq"] = (_ask_approval(request, owner, pid, new, rq_old) if owner
                         else {"error": "người tạo lần hỗ trợ không còn tài khoản"})
    return out


def _ask_approval(request, user, pid, r, rq_old):
    """Gửi (hoặc gửi lại) đề xuất duyệt chi phí: Kế toán bán hàng duyệt lần 1, sếp duyệt lần 2 (nhóm Đề xuất "Chi phí hỗ trợ khách",
    quản trị đổi người duyệt ở trang Đề xuất). Người duyệt nhận thông báo; lỗi gửi thì lần hỗ trợ vẫn lưu, báo lại cho người lưu."""
    from . import request as rq
    names = [c.get("name") or c.get("code") for c in r["customers"]]
    lines = [f"{g.get('name') or g.get('code')} × {g.get('qty')} ({round((g.get('qty') or 0) * (g.get('price') or 0)):,}đ)" for g in r["gifts"]]
    lines += [f"{c.get('name')}: {round(c.get('amount') or 0):,}đ" for c in r["costs"]]
    data = {"loai": r["kind_vn"], "khach": "; ".join(n for n in names if n) or "(chưa ghi)", "ngay": r["day"], "so_tien": int(r["total"]),
            "noi_dung": "\n".join(lines).replace(",", "."), "ma_ho_tro": f"HT-{pid}"}
    title = f"Chi phí hỗ trợ khách · {r['kind_vn']} · {(names[0] if names else '')}{' +' + str(len(names) - 1) if len(names) > 1 else ''}"
    try:
        x = rq.auto_submit(user, "ho_tro_khach", title, data, request, rid=rq_old)
    except HTTPException as e:
        return {"error": str(e.detail)}
    if x and x["id"] != rq_old:
        with db.cursor() as con:
            con.execute("UPDATE pos_support SET rq_id=? WHERE id=?", (x["id"], pid))
    return x


@router.post("/{pid}/delete")
def pos_delete(pid: int, user=Depends(current_user)):
    r = db.one("SELECT * FROM pos_support WHERE id=?", (pid,))
    if not r:
        raise HTTPException(404, "Không thấy lần hỗ trợ này")
    if not _can_edit(user, r):
        raise HTTPException(403, "Chỉ người tạo hoặc quản lý được xoá")
    from . import request as rq
    q = db.one("SELECT id, code, status FROM rq_requests WHERE id=?", (r["rq_id"],)) if r.get("rq_id") else None
    if q and q["status"] == "approved" and not can(user, "manage"):
        raise HTTPException(400, f"Chi phí lần hỗ trợ này đã được duyệt ({q['code']}) nên không xoá được — cần xoá thì nhờ quản lý")
    with db.cursor() as con:
        if q and q["status"] in rq.OPEN:             # đề xuất đang chờ / bị trả lại: rút luôn, người duyệt khỏi phải duyệt việc đã xoá
            rq.auto_cancel(con, q["id"], user, "Lần hỗ trợ đã bị xoá")
        con.execute("DELETE FROM pos_support WHERE id=?", (pid,))
    return {"ok": True}


@router.get("/export/xlsx")
def pos_export(sale: str = None, user=Depends(current_user)):
    """Excel một trang tính: mỗi lần hỗ trợ một dòng, đủ quà, chi phí, doanh số cần bán / đã bán."""
    from fastapi.responses import StreamingResponse
    from urllib.parse import quote
    if not can(user, "export"):
        raise HTTPException(403, "Chưa được cấp quyền xuất Excel")
    rows = _list(user, sale)
    data = [{"day": r["day"], "kind": r["kind_vn"], "owner": r["owner"], "cust": "; ".join(c["name"] or c["code"] for c in r["customers"]),
             "sale": ", ".join(r["sales"]), "title": r["title"] or "",
             "gifts": "; ".join(f"{g['name'] or g['code']} × {g['qty']:g}" for g in r["gifts"]), "gift_total": r["gift_total"],
             "costs": "; ".join(f"{c['name']} {c['amount']:,.0f}" for c in r["costs"]), "cost_total": r["cost_total"],
             "total": r["total"], "factor": r["factor"], "target": r["target"],
             "brands": ", ".join(r["brands"] + (["Hàng độc quyền mới"] if r.get("dqm") else [])) or "Mọi mặt hàng",
             "revenue": r["revenue"], "pct": (r["pct"] or 0) / 100 if r["pct"] is not None else None, "missing": r["missing"],
             "status": r["status_vn"], "reached": r["reached_at"] or ""} for r in rows]
    M, P = excel.MONEY, "0.0%"
    cols = [("day", "Ngày"), ("kind", "Loại"), ("owner", "Người phụ trách"), ("cust", "Khách hàng"), ("sale", "Sale của khách"), ("title", "Nội dung"),
            ("gifts", "Quà tặng"), ("gift_total", "Tiền quà", M), ("costs", "Chi phí phát sinh"), ("cost_total", "Tiền chi phí", M),
            ("total", "Tổng chi phí", M), ("factor", "Hệ số"), ("target", "Doanh thu cần bán", M), ("brands", "Tính doanh số nhóm hàng"),
            ("revenue", "Doanh số sau hỗ trợ", M), ("pct", "Tỷ lệ chuyển đổi", P), ("missing", "Còn thiếu", M), ("status", "Trạng thái"),
            ("reached", "Ngày đạt")]
    buf = excel.to_xlsx([("Ho tro khach", cols, data)])
    fn = f"Ho-tro-khach-{date.today().strftime('%d%m%Y')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}"})
