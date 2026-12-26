"""Hàng tặng: gom hoá đơn có dòng 0 đồng thành nhóm để chấm, chấm theo luật quà tặng, tổng hợp theo mã hàng (suggest: tra quà, chưa có giao diện).
Chỉ để theo dõi quà có tặng đúng sản phẩm không — không tính thưởng / phạt, không lưu kết quả (app/gifts.py tính lại mỗi lần xem; sửa tay /
thêm tay / ẩn dòng của kế toán nằm ở bảng gift_manual, app/gifts.py áp lên kết quả của module này — xem app/gift_manual.py).

Dòng quà = invoice_details có sub_total = 0 và quantity > 0 (giá > 0 mà chiết khấu 100% vẫn là quà); dòng có tiền (sub_total > 0) = hàng mua.
Nhóm chấm = một hoá đơn có quà, gộp thêm (đơn gộp của kế toán "HDa+HDb"):
  * hoá đơn mà ghi chú KiotViet nhắc mã HĐ khác ("GỘP CÙNG HDx", "Gộp đơn kho B mã HDx", "Quà của HDx"…; đơn đã sửa thì lấy bản .01),
    trừ khi hai HĐ khác ngày và HĐ nào cũng có hàng mua lẫn quà riêng (hai đơn trọn vẹn — _own);
  * HĐ *chỉ có quà* của khách (không phải khách lẻ) + các HĐ cùng khách cùng ngày chỉ có hàng mua (không có quà riêng); khách không có HĐ
    như vậy thì gộp với mọi HĐ có tiền của khách ngày đó;
  * HĐ chỉ có hàng mua cách HĐ có quà gần nhất của cùng khách ≤ MERGE_MIN phút (đơn tách làm hai).
Đơn sửa (mã gốc + .01 .02 …): khoá nhóm theo mã gốc, chấm theo luật của ngày sớm nhất trong chuỗi sửa (rule_day).

Chấm từng mã quà s (B = số mua từng mã đã trừ trả, G = số quà đã trừ trả; luật = gift_rules.load(rule_day) + mã tương đương):
  1. Không có dòng luật đang chạy cho hàng đã mua → tên hàng KiotViet có "(Mua N tặng M …)" thì theo đó; không thì Cần xem (file luật
     chưa có hàng đã mua — thường là sheet chưa đổi mã) / Sai quà (dòng kế toán đã tắt) / Hết chương trình / Chưa có chương trình.
  2. Dễ: tối đa = Σ sàn(B[p] ÷ N) × M (sàn từng mã mua rồi mới cộng); vượt → Tặng thừa (đúng với mọi cách hiểu luật) — trừ khi HĐ có hàng
     cùng dòng mà file luật chưa ghi (khi đó Cần xem).
  3. Chặt: các lựa chọn cùng (mã mua, khối, nhóm A/B…) chia nhau số mua; một bộ quà (cùng "set") tính một lần.
     Một mã mua: Σ N·U ≤ B; nhiều mã mua: tìm cách chia (giới hạn số bước → Cần xem).
     Không chia được: khối đã xác nhận cách tặng → Tặng thừa, chưa xác nhận → Cần xem (+ block_todo).
KM (cột KM của file theo dõi, đúng chữ trong ô chọn của file — KM_VN): mã quà ở tab HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG →
HÀNG TẶNG THEO CHƯƠNG TRINH, ở tab HÀNG TẶNG ĐỘC QUYỀN → HÀNG TẶNG ĐỘC QUYỀN; khách HÀNG MANG SANG VP → HÀNG MANG SANG VP; khách sếp
(mã khách ở Cài đặt) mà ghi chú HĐ có chữ "tặng" → HÀNG TẶNG SẾP YÊU CẦU; không thuộc nhóm nào → để trống.
check() / suggest() / summary() thuần (không đọc DB): check chạy cho từng nhóm mỗi lần mở trang nên phải nhanh.
"""
import hashlib
import math
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, timedelta

from . import db, reports

VERDICTS = ("over", "wrong", "ended", "none", "review", "ok")          # nặng → nhẹ
VERDICT_VN = {"ok": "Đúng", "over": "Tặng thừa", "wrong": "Sai quà", "ended": "Hết chương trình",
              "none": "Chưa có chương trình", "review": "Cần xem"}
# đúng từng chữ các giá trị của ô chọn KM trong file theo dõi (ô chọn chặn chữ khác: "THEO CHƯƠNG TRINH" không dấu là chữ của file);
# "none" (không thuộc nhóm nào) để trống vì ô chọn không có mục "chưa có chương trình"
KM_VN = {"hang": "HÀNG TẶNG THEO CHƯƠNG TRINH", "dq": "HÀNG TẶNG ĐỘC QUYỀN", "none": "",
         "vp": "HÀNG MANG SANG VP", "sep": "HÀNG TẶNG SẾP YÊU CẦU"}
KM_ORDER = ("hang", "dq", "vp", "sep", "none")                        # hoà số lần: nhãn có chương trình trước
SPECIAL_WHY = {"vp": "hàng mang sang VP — không theo chương trình", "sep": "sếp tặng khách — không theo chương trình"}
_TANG = re.compile(r"\btang\b")


def special(customer, cfg=None, desc=""):
    """Khách đặc biệt trên KiotViet: quà trên HĐ của khách này không theo chương trình và không tính lỗi.
    "vp" = hàng mang sang văn phòng: mã khách trong Cài đặt (vp) hoặc tên khách có "mang sang VP".
    "sep" = sếp tặng khách: mã khách nằm trong danh sách "Mã khách sếp" ở Cài đặt (sep) *và* ghi chú hoá đơn (desc) có chữ "tặng"
    (không phân biệt dấu). Chỉ theo mã khách — không đoán theo tên (khách tên "Sếp …" hay có đuôi tên sale không phải khách sếp).
    HĐ của khách sếp mà ghi chú không có "tặng" → None: chấm như khách thường (KM theo tab luật)."""
    c, cfg = customer or {}, cfg or {}
    code, nm = _code(c.get("code")), _fold(c.get("name"))
    if (code and code in {_code(x) for x in cfg.get("vp") or ()}) or "mang sang vp" in nm:
        return "vp"
    if code and code in {_code(x) for x in cfg.get("sep") or ()} and _TANG.search(_fold(desc)):
        return "sep"
    return None

BUDGET = 20000            # số bước tối đa khi tìm cách chia số mua (vượt → Cần xem "quá nhiều cách chia")
EPS = 1e-9
EDIT_RE = re.compile(r"(\.\d{2})+$")          # đuôi đơn sửa .01 / .01.01
_RANK = {v: i for i, v in enumerate(VERDICTS)}


# ---------------------------------------------------------------------------
# tiện ích
# ---------------------------------------------------------------------------
def is_gift_line(sub_total, quantity) -> bool:
    """Dòng hàng tặng: thành tiền 0 (kể cả giá > 0 mà chiết khấu 100%), số lượng > 0."""
    return (sub_total or 0) == 0 and (quantity or 0) > 0


def base_code(code) -> str:
    """Mã hoá đơn gốc: bỏ đuôi đơn sửa (.01, .02, .01.01 …)."""
    return EDIT_RE.sub("", str(code or "").strip())


def _code(c):
    """Mã hàng để so khớp với luật: viết hoa, bỏ mọi khoảng trắng."""
    return re.sub(r"\s+", "", str(c or "")).upper()


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _fl(x):
    return int(math.floor(x + EPS))


def _cl(x):
    return int(math.ceil(x - EPS))


def _n(x):
    """Số gọn cho JSON: 3.0 → 3."""
    x = float(x or 0)
    return int(round(x)) if abs(x - round(x)) < EPS else round(x, 3)


def _q(x):
    """Số lượng trong lời giải: 1.000 · 2,5."""
    x = float(x or 0)
    if abs(x - round(x)) < EPS:
        return f"{int(round(x)):,}".replace(",", ".")
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _dm(d):
    return f"{d[8:10]}/{d[5:7]}" if d and len(d) >= 10 else (d or "")


def _fold(s):
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return re.sub(r"\s+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn")).strip()


_PAREN = re.compile(r"\s*\((?=[^()]*(?:tặng|tang|không bán|khong ban))[^()]*\)", re.I)


def _short(name):
    """Tên gọn cho lời giải: bỏ phần "(Hàng tặng …)" trong tên KiotViet."""
    s = re.sub(r"\s+", " ", _PAREN.sub("", str(name or ""))).strip(" -")
    return s or str(name or "").strip()


_SIZE_IN = re.compile(r"\s*\d+(?:[.,]\d+)?\s*(?:ml|g|gr|l|kg)\s*", re.I)
_TAIL = re.compile(r"(?:^|(?<=[\s)]))(?:X?VAT|XAT|MÓP|\(D\)|\(C\))\s*$", re.I)


def note_name(name):
    """Tên hàng như kế toán ghi trong cột Ghi chú: cắt từ dấu "(" đầu tiên (ngoặc chỉ có dung tích như "(50ml)" thì giữ, cắt ở
    ngoặc sau), bỏ đuôi VAT / XVAT / XAT / MÓP, gộp khoảng trắng; giữ "MẪU MỚI", dung tích và chữ hoa / thường như KiotViet.
    "Gội Xả Rosemine Tím 1000ml MẪU MỚI VAT (18C/TH)(Tặng …) (D)" → "Gội Xả Rosemine Tím 1000ml MẪU MỚI"."""
    raw = unicodedata.normalize("NFC", str(name or "")).strip()
    s, i = raw, 0
    while True:
        j = s.find("(", i)
        if j < 0:
            break
        k = s.find(")", j)
        if k > j and _SIZE_IN.fullmatch(s[j + 1:k]):
            i = k + 1
            continue
        s = s[:j]
        break
    for _ in range(4):
        t = _TAIL.sub("", s.rstrip()).rstrip()
        if t == s.rstrip():
            break
        s = t
    s = re.sub(r"\s+", " ", s).strip(" -")
    return s or re.sub(r"\s+", " ", raw)


# so tên hàng (mã cũ ↔ mã "Mẫu Mới", hàng cùng dòng): bỏ ngoặc quy cách, "Mẫu Mới", dung tích, VAT; viết tắt quen dùng → chữ đầy đủ
_SYN = ((r"\bkcn\b", "kem chong nang"), (r"\btpcn\b", "thuc pham chuc nang"), (r"\bsrm\b", "sua rua mat"), (r"\bmn\b", "mat na"),
        (r"\bgx\b", "goi xa"), (r"\bbroad spectrum\b", "pho rong"), (r"\b([a-z]{2,})(b\d)\b", r"\1 \2"), (r"\bkr lab\b", "krlab"))
_PSTOP = {"vat", "xvat", "xat", "mop", "hhk", "hang", "tang", "loai", "va", "mau", "moi", "set"}
_PSIZE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(ml|g|gr|l|kg)\b")


def ptoks(name):
    """Tên hàng → (tập từ khoá, tập dung tích). "Serum Exosome HAB5 Plus Dermaxilic Mẫu Mới 100ml (40H/TH) (D)" →
    ({serum, exosome, ha, b5, plus, dermaxilic}, {"100ml"})."""
    s = _fold(name)
    s = re.sub(r"\([^()]*\)?", " ", s)
    for a, b in _SYN:
        s = re.sub(a, b, s)
    sizes = {f"{float(n.replace(',', '.')):g}{'g' if u == 'gr' else u}" for n, u in _PSIZE.findall(s)}
    s = _PSIZE.sub(" ", s)
    return {t for t in re.findall(r"[a-z0-9]+", s) if t not in _PSTOP and not (len(t) == 1 and t.isalpha())}, sizes


def psim(a, b):
    """Độ giống tên hai mặt hàng (0..1, không phụ thuộc thứ tự từ): Jaccard từ khoá; khác dung tích (cả hai đều ghi) → 0."""
    (A, sa), (B, sb) = (a if isinstance(a, tuple) else ptoks(a)), (b if isinstance(b, tuple) else ptoks(b))
    if not A or not B or (sa and sb and not sa & sb):
        return 0.0
    return len(A & B) / len(A | B)


# từ chỉ loại hàng / màu (không phải tên hãng, tên dòng): hai tên chỉ chung các từ này thì không phải cùng dòng hàng
# ("Gội Xả Hãng R Tím" và "Gội Xả Hãng B Màu Tím" chung "gội xả tím" nhưng khác hãng)
_PGEN = set("""goi xa dau sua tam rua mat kem serum tinh chat duong da toc u xit khoang chong nang nuoc hoa son phan tay trang body
lotion toner mask na gel bot thuc pham chuc vien uong hop qua tui combo tone nen cushion lam sach ve sinh dung dich phuc hoi tri mun
ngua gay rung min mem muot sang cap am lan nach khu mui bong chai goi tuyp lo mini plus new hong xanh do tim vang nau den cam bac xam
be kids""".split())


def pfamily(a, b):
    """Cùng dòng hàng (khác dung tích / mẫu vẫn tính): phần chung ≥ 60 % tập từ khoá nhỏ hơn, ≥ 2 từ, và có ít nhất một từ riêng
    (tên hãng / tên dòng — không chỉ là loại hàng, màu như "gội xả tím")."""
    (A, _), (B, _) = (a if isinstance(a, tuple) else ptoks(a)), (b if isinstance(b, tuple) else ptoks(b))
    k = len(A & B)
    return k >= 2 and k >= 0.6 * min(len(A), len(B)) and bool((A & B) - _PGEN)


def _line1(text, n=80):
    s = next((x.strip() for x in str(text or "").splitlines() if x.strip()), "")
    return s if len(s) <= n else s[:n - 1] + "…"


def _sts(statuses):
    out = sorted({int(s) for s in (statuses or ()) if str(s).strip().isdigit()})
    return ",".join(map(str, out or (1, 3)))


def _chunks(xs, n=400):
    xs = list(xs)
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def _next_day(d):
    return (date.fromisoformat(str(d)[:10]) + timedelta(days=1)).isoformat()


# luật: đọc trường an toàn (luật dựng tay trong bài kiểm tra có thể thiếu khoá)
def _on(r):
    return r.get("state") == "on" and bool(_code(r.get("gift_code"))) and _num(r.get("n")) > 0 and _num(r.get("m")) > 0


def _manual(r):
    """Luật cần xem tay: chưa đọc được tỉ lệ (hoặc 'đang chạy' mà thiếu N / M)."""
    return bool(_code(r.get("gift_code"))) and (r.get("state") == "manual" or (r.get("state") == "on" and not _on(r)))


def _grp(r):
    return str(r.get("grp") or "A")


def _set(r):
    return str(r.get("set") or _code(r.get("gift_code")) or r.get("rkey") or r.get("id"))


def _title(rr):
    """Tên khối cho lời nhắc xác nhận: hãng (tab độc quyền) hoặc tên hàng mua (tab hãng)."""
    r = rr[0]
    return r.get("brand") or _short(r.get("buy_name")) or r.get("buy_code") or r.get("block") or ""


# ---------------------------------------------------------------------------
# đọc DB: nhóm hoá đơn có quà
# ---------------------------------------------------------------------------
def _chains(bases):
    """Mọi hoá đơn cùng chuỗi sửa (mã gốc và các bản .01 .02 …) của từng mã gốc: {gốc: [{code, pd, status}]}.
    Dò theo khoảng mã [gốc, gốc + "/") để dùng chỉ mục ix_inv_code ("." đứng ngay trước "/")."""
    want, out = set(bases), defaultdict(list)
    for part in _chunks(sorted(want), 200):
        where = " OR ".join(["(code >= ? AND code < ?)"] * len(part))
        for r in db.rows(f"SELECT code, purchase_date pd, status FROM invoices WHERE {where}",
                         tuple(v for b in part for v in (b, b + "/"))):
            b = base_code(r["code"])
            if b in want:
                out[b].append(r)
    return out


def _cost_by_code(codes):
    """Giá vốn / nhóm hàng / thương hiệu theo mã (dòng hoá đơn không có product_id)."""
    out = {}
    for part in _chunks(sorted(codes)):
        for r in db.rows(f"""SELECT UPPER(TRIM(code)) c, cost, category_name cat, trade_mark tm FROM products
                             WHERE UPPER(TRIM(code)) IN ({",".join("?" * len(part))})""", tuple(part)):
            out.setdefault(r["c"], r)
    return out


def load_groups(frm: str, to: str, statuses=(1, 3), ignore=()) -> list:
    """Nhóm hoá đơn có quà, ngày mua (giờ VN) trong [frm, to]. Xem docstring đầu file và gift_contract (Group)."""
    frm, to = str(frm)[:10], str(to)[:10]
    if frm > to:
        frm, to = to, frm
    lo, hi, st = frm, _next_day(to), _sts(statuses)
    ign = sorted({_code(c) for c in (ignore or ()) if _code(c)})
    ig_sql = f" AND UPPER(TRIM(COALESCE(d.product_code,''))) NOT IN ({','.join('?' * len(ign))})" if ign else ""
    cand = db.rows(f"""SELECT i.id, i.customer_id cid, substr(i.purchase_date,1,10) day, COALESCE(i.description,'') descr,
            MAX(CASE WHEN COALESCE(d.sub_total,0)=0 AND d.quantity>0{ig_sql} THEN 1 ELSE 0 END) g,
            MAX(CASE WHEN d.sub_total>0 THEN 1 ELSE 0 END) p
        FROM invoices i JOIN invoice_details d ON d.invoice_id=i.id
        WHERE i.purchase_date >= ? AND i.purchase_date < ? AND i.status IN ({st})
        GROUP BY i.id HAVING g=1""", tuple(ign) + (lo, hi))
    if not cand:
        return []
    # khách có hoá đơn có quà trong ngày → lấy các hoá đơn của khách ngày đó để gộp (khách lẻ không gộp; xem _parts)
    pairs = {(r["cid"], r["day"]) for r in cand if r["cid"]}
    ids = {r["id"] for r in cand}
    for part in _chunks(sorted({c for c, _ in pairs})):
        for r in db.rows(f"""SELECT id, customer_id cid, substr(purchase_date,1,10) day FROM invoices
                WHERE customer_id IN ({",".join("?" * len(part))}) AND purchase_date >= ? AND purchase_date < ? AND status IN ({st})""",
                         tuple(part) + (lo, hi)):
            if (r["cid"], r["day"]) in pairs:
                ids.add(r["id"])
    # ghi chú HĐ có quà nhắc mã HĐ khác ("GỘP CÙNG HD000123", "Quà của HD000120.01") → lấy HĐ đó (cùng khoảng ngày) để gộp
    # (đơn được nhắc đã sửa thành .01 → lấy bản đang hiệu lực; HĐ được nhắc ngoài khoảng ngày (≤ 7 ngày) chỉ lấy hàng mua, không lấy quà)
    refs = {r["id"]: [base_code(c.upper()) for c in _REF.findall(r["descr"])] for r in cand if _REF.search(r["descr"] or "")}
    want = sorted({c for cs in refs.values() for c in cs})
    ref_id, outside = defaultdict(list), set()
    wlo = (date.fromisoformat(lo) - timedelta(days=7)).isoformat()
    whi = (date.fromisoformat(hi) + timedelta(days=7)).isoformat()
    for part in _chunks(want, 200):
        where = " OR ".join(["(UPPER(code) >= ? AND UPPER(code) < ?)"] * len(part))
        for r in db.rows(f"""SELECT id, UPPER(code) c, purchase_date pd FROM invoices WHERE ({where})
                AND purchase_date >= ? AND purchase_date < ? AND status IN ({st})""",
                         tuple(v for b in part for v in (b, b + "/")) + (wlo, whi)):
            b = base_code(r["c"])
            if b in part:
                ref_id[b].append(r["id"])
                ids.add(r["id"])
                if not lo <= (r["pd"] or "") < hi:
                    outside.add(r["id"])
    seller, igs = reports.inv_seller("i"), set(ign)
    inv = {}
    for part in _chunks(sorted(ids)):
        q = ",".join("?" * len(part))
        for r in db.rows(f"""SELECT i.id, i.code, i.purchase_date pd, i.status, COALESCE(i.branch_name,'') branch, {seller} seller,
                i.customer_id cid, i.customer_code ccode, i.customer_name cname, i.total, COALESCE(i.description,'') descr
                FROM invoices i WHERE i.id IN ({q})""", tuple(part)):
            r.update(code=r["code"] or f"#{r['id']}", pd=r["pd"] or "", lines=[], rets=[], gift=False, paid=False, has0=False)
            r["day"] = r["pd"][:10]
            inv[r["id"]] = r
        for d in db.rows(f"""SELECT d.invoice_id iid, d.product_code pc, d.product_name pn, d.quantity q, d.price, d.sub_total st,
                COALESCE(NULLIF(d.category_name,''), p.category_name, '') cat, COALESCE(NULLIF(d.trade_mark,''), p.trade_mark, '') tm,
                p.cost FROM invoice_details d LEFT JOIN products p ON p.id=d.product_id
                WHERE d.invoice_id IN ({q}) ORDER BY d.invoice_id, d.line""", tuple(part)):
            v = inv.get(d["iid"])
            if v is None:
                continue
            d["code"] = _code(d["pc"]) or f"({(d['pn'] or '').strip()})"
            d["is_gift"] = is_gift_line(d["st"], d["q"]) and d["iid"] not in outside
            d["ignored"] = d["is_gift"] and d["code"] in igs
            v["gift"] = v["gift"] or (d["is_gift"] and not d["ignored"])
            v["paid"] = v["paid"] or (d["st"] or 0) > 0
            v["has0"] = v["has0"] or (is_gift_line(d["st"], d["q"]) and d["code"] not in igs)   # có quà riêng (kể cả HĐ ngoài khoảng ngày)
            v["lines"].append(d)
        # trả hàng của các hoá đơn này (trả sau ngày mua nên lọc theo ngày trả để dùng chỉ mục)
        for x in db.rows(f"""SELECT x.code rcode, x.invoice_id iid, x.return_date rd, rd.product_code pc, rd.product_name pn,
                rd.quantity q, rd.price, rd.sub_total st FROM returns x JOIN return_details rd ON rd.return_id=x.id
                WHERE x.return_date >= ? AND x.invoice_id IN ({q}) AND COALESCE(x.status,0)<>2
                ORDER BY x.return_date, x.id, rd.line""", (lo,) + tuple(part)):
            if x["iid"] in inv:
                inv[x["iid"]]["rets"].append(x)
    # giá vốn theo mã cho dòng quà không nối được product_id
    miss = {d["code"] for v in inv.values() for d in v["lines"] if d["is_gift"] and d["cost"] is None and d["pc"]}
    by_code = _cost_by_code(miss) if miss else {}
    for v in inv.values():
        for d in v["lines"]:
            p = by_code.get(d["code"]) if d["cost"] is None else None
            if p:
                d["cost"], d["cat"], d["tm"] = p["cost"], d["cat"] or p["cat"] or "", d["tm"] or p["tm"] or ""
    parts = _parts(inv, refs, ref_id)
    edited = {base_code(v["code"]) for p in parts for v in p if v["gift"] and EDIT_RE.search(v["code"])}
    chains = _chains(edited) if edited else {}
    stset = {int(x) for x in _sts(statuses).split(",")}
    out = [_build(p, chains, stset, igs) for p in parts]
    out.sort(key=lambda g: (g["day"], g["time"], g["key"]))
    seen = Counter()
    for g in out:                    # khoá trùng (bất thường: hai nhóm cùng mã gốc) → thêm số thứ tự
        seen[g["key"]] += 1
        if seen[g["key"]] > 1:
            g["key"] += f"#{seen[g['key']]}"
    return out


_REF = re.compile(r"\bHD\d{3,}(?:\.\d{2})*", re.I)
MERGE_MIN = 30                     # HĐ chỉ có hàng mua cách HĐ có quà của cùng khách ≤ 30 phút → cùng đơn (kế toán ghi "HDa+HDb")


def _mins(pd):
    try:
        return int(pd[11:13]) * 60 + int(pd[14:16])
    except (TypeError, ValueError):
        return 0


def _own(a, b):
    """Hai HĐ khác ngày mà mỗi HĐ đều có hàng mua và quà riêng: hai đơn trọn vẹn (VD đơn sửa .01 hôm sau ghi "gộp cùng" đơn hôm trước
    đã tặng đủ) → không gộp theo ghi chú, để hàng mua của đơn trước không bị tính lại cho quà của đơn sau."""
    return b is not None and a["day"] != b["day"] and a["paid"] and b["paid"] and a["has0"] and b["has0"]


def _parts(inv, refs, by_code):
    """Gom hoá đơn thành nhóm chấm (mỗi nhóm có ít nhất một HĐ có quà), HĐ trong nhóm xếp theo giờ. Xem docstring đầu file."""
    root = {i: i for i in inv}

    def find(x):
        while root[x] != x:
            root[x] = root[root[x]]
            x = root[x]
        return x

    def join(a, b):
        if a in root and b in root:
            root[find(a)] = find(b)

    day = defaultdict(list)                         # (khách, ngày) → HĐ
    for v in inv.values():
        if v["cid"]:
            day[(v["cid"], v["day"])].append(v)
    for v in inv.values():
        same = [x for x in day[(v["cid"], v["day"])] if x is not v] if v["cid"] else []
        if v["gift"] and not v["paid"] and v["cid"]:  # HĐ chỉ có quà → HĐ chỉ có hàng mua cùng khách cùng ngày (không có: mọi HĐ có tiền)
            paid = [x for x in same if x["paid"]]
            for x in [x for x in paid if not x["gift"]] or paid:
                join(x["id"], v["id"])
        elif v["paid"] and not v["gift"] and v["cid"]:   # HĐ chỉ có hàng mua → HĐ có quà gần nhất cùng khách (≤ MERGE_MIN phút): đơn tách
            near = sorted((abs(_mins(x["pd"]) - _mins(v["pd"])), x["pd"], x["id"]) for x in same if x["gift"])
            if near and near[0][0] <= MERGE_MIN and not any(x["gift"] and not x["paid"] for x in same):
                join(near[0][2], v["id"])
        for c in refs.get(v["id"], ()):             # ghi chú nhắc mã HĐ khác (mọi bản đang hiệu lực của chuỗi sửa)
            for o in by_code.get(c, ()):
                if o != v["id"] and not _own(v, inv.get(o)):
                    join(o, v["id"])
    comp = defaultdict(list)
    for v in sorted(inv.values(), key=lambda v: (v["pd"], v["code"])):
        comp[find(v["id"])].append(v)
    return [p for p in comp.values() if any(v["gift"] for v in p)]


def _build(invs, chains, stset, igs):
    """Một nhóm chấm từ các hoá đơn (đã xếp theo giờ)."""
    gi = [v for v in invs if v["gift"]]
    k0 = gi[0]
    # khoá = mã gốc của HĐ có quà sớm nhất; đơn sửa mà bản trước trong chuỗi còn hiệu lực (bất thường) → giữ nguyên mã
    key = base_code(k0["code"])
    if EDIT_RE.search(k0["code"]):
        mine = (k0["pd"], len(k0["code"]), k0["code"])
        if any(x["status"] in stset and ((x["pd"] or ""), len(x["code"]), x["code"]) < mine for x in chains.get(key, [])):
            key = k0["code"]
    rule_day = k0["day"]
    for v in gi:
        d = v["day"]
        if EDIT_RE.search(v["code"]):
            d = min([d] + [(x["pd"] or "")[:10] for x in chains.get(base_code(v["code"]), []) if x["pd"]])
        rule_day = min(rule_day, d)
    buys, gifts, lines, rets, sig = {}, {}, [], [], []
    paid_of, gift_of = defaultdict(set), defaultdict(set)
    scls = lambda s: 1 if s in (1, 3) else s        # noqa: E731  Đang xử lý → Hoàn thành không coi là đổi HĐ
    for v in invs:
        for d in v["lines"]:
            c, q = d["code"], d["q"] or 0
            sig.append(f"{v['code']}|{scls(v['status'])}|{c}|{q:g}|{int(d['is_gift'])}")
            lines.append({"inv": v["code"], "code": c, "name": d["pn"] or "", "qty": _n(q), "price": d["price"], "sub_total": d["st"],
                          "gift": d["is_gift"] and not d["ignored"], "ignored": d["ignored"]})
            if d["is_gift"] and not d["ignored"]:
                e = gifts.setdefault(c, {"qty": 0, "sold": 0, "returned": 0, "name": d["pn"] or c, "cost": d["cost"],
                                         "group": d["cat"] or "", "brand": d["tm"] or "", "invoices": []})
                e["sold"] += q
                if e["cost"] is None:
                    e["cost"] = d["cost"]
                if v["code"] not in e["invoices"]:
                    e["invoices"].append(v["code"])
                gift_of[v["id"]].add(c)
            elif (d["st"] or 0) > 0:
                e = buys.setdefault(c, {"qty": 0, "sold": 0, "returned": 0, "name": d["pn"] or c, "invoices": []})
                e["sold"] += q
                if v["code"] not in e["invoices"]:
                    e["invoices"].append(v["code"])
                paid_of[v["id"]].add(c)
    # trả hàng: mã chỉ tặng → trừ quà; chỉ bán → trừ hàng mua; vừa bán vừa tặng → dòng trả giá 0 trừ quà, còn lại trừ hàng mua
    for v in invs:
        for x in v["rets"]:
            c, q = _code(x["pc"]) or f"({(x['pn'] or '').strip()})", x["q"] or 0
            zero = not (x["price"] or 0) and not (x["st"] or 0)
            sig.append(f"R|{x['rcode']}|{v['code']}|{c}|{q:g}|{int(zero)}")
            g, p = c in gift_of[v["id"]], c in paid_of[v["id"]]
            to = "gift" if g and (not p or zero) else "buy" if p and not (c in igs and zero) else ""
            if to:
                (gifts if to == "gift" else buys)[c]["returned"] += q
            rets.append({"code": x["rcode"], "inv": v["code"], "day": (x["rd"] or "")[:10], "pc": c, "name": x["pn"] or "",
                         "qty": _n(q), "to": to})
    for e in list(gifts.values()) + list(buys.values()):
        e["qty"] = _n(max(0.0, e["sold"] - e["returned"]))
        e["sold"], e["returned"] = _n(e["sold"]), _n(e["returned"])
    sellers = []
    for v in gi + [v for v in invs if not v["gift"]]:
        if v["seller"] and v["seller"] not in sellers:
            sellers.append(v["seller"])
    return {
        "key": "i:" + key, "day": k0["day"], "time": k0["pd"][11:16], "rule_day": rule_day,
        "invoices": [{"id": v["id"], "code": v["code"], "status": v["status"], "day": v["day"], "time": v["pd"][11:16],
                      "branch": v["branch"], "seller": v["seller"], "customer_code": v["ccode"] or "",
                      "customer_name": v["cname"] or "", "total": v["total"], "gift": v["gift"],
                      "desc": (v.get("descr") or "").strip()[:400]} for v in invs],
        "customer": {"id": k0["cid"], "code": k0["ccode"] or "", "name": k0["cname"] or ("" if k0["cid"] else "Khách lẻ")},
        "branch": k0["branch"], "sellers": sellers, "buys": buys, "gifts": gifts,
        "sig": hashlib.md5("\n".join(sorted(sig)).encode("utf-8")).hexdigest()[:12],
        "edited": any(EDIT_RE.search(v["code"]) for v in invs), "lines": lines, "returns": rets,
    }


def buy_totals(frm, to, codes, statuses=(1, 3)) -> dict:
    """SL bán (dòng có tiền, chưa trừ trả) và số HĐ của các mã trong khoảng ngày, trên mọi hoá đơn: {mã: {qty, invoices, name}}.
    codes = None → mọi mã."""
    frm, to = str(frm)[:10], str(to)[:10]
    if frm > to:
        frm, to = to, frm
    want = None if codes is None else sorted({_code(c) for c in codes if _code(c)})
    if want == []:
        return {}
    out = {}
    for part in ([None] if want is None else _chunks(want)):
        cond = f" AND UPPER(TRIM(d.product_code)) IN ({','.join('?' * len(part))})" if part else ""
        for r in db.rows(f"""SELECT UPPER(TRIM(d.product_code)) c, MAX(d.product_name) name, SUM(d.quantity) q, COUNT(DISTINCT d.invoice_id) n
                FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
                WHERE i.purchase_date >= ? AND i.purchase_date < ? AND i.status IN ({_sts(statuses)}) AND d.sub_total > 0{cond}
                GROUP BY 1""", (frm, _next_day(to)) + tuple(part or ())):
            if r["c"]:
                out[r["c"]] = {"qty": _n(r["q"]), "invoices": r["n"], "name": r["name"] or ""}
    return out


# ---------------------------------------------------------------------------
# chia số mua cho các lựa chọn quà
#   caps: [số mua của từng "nhóm sức chứa" cg = (mã mua, khối, nhóm)]
#   opts: [(U, [(chỉ số cg, n), …])] — lựa chọn cần U suất, mỗi suất lấy từ cg nào thì tốn n sp của cg đó
# ---------------------------------------------------------------------------
class _Stop(Exception):
    pass


def _solve(caps, opts, budget=None):
    """→ (True, [{cg: b}] theo thứ tự opts) | (False, None) | (None, None) khi quá nhiều cách chia."""
    if not opts:
        return True, []
    if len(caps) == 1:
        used = sum(U * el[0][1] for U, el in opts)
        return (True, [{0: U} for U, _ in opts]) if used <= caps[0] + EPS else (False, None)
    budget = budget or BUDGET
    ok, alloc = _dfs(caps, opts, budget)
    if ok is None:                       # tìm theo lựa chọn quá lâu → quy hoạch theo từng mã mua (chính xác, cũng có giới hạn)
        ok, alloc = _dp(caps, opts, 2 * budget)
    return ok, alloc


def _dfs(caps, opts, budget):
    """Tìm theo từng lựa chọn (ít cg trước, U lớn trước); chia U của lựa chọn cho các cg (n rẻ trước, b từ lớn xuống),
    cắt nhánh khi chỗ còn lại không đủ."""
    order = sorted(range(len(opts)), key=lambda k: (len(opts[k][1]), -opts[k][0]))
    O = [(opts[k][0], sorted(opts[k][1], key=lambda e: e[1])) for k in order]
    left = [float(c) for c in caps]
    pick = [[0] * len(el) for _, el in O]
    cnt = [0]

    def room(el, j):
        return sum(_fl(left[c] / n) for c, n in el[j:])

    def fits(i):
        # điều kiện cần cho các lựa chọn từ i: từng lựa chọn đủ chỗ; tổng sp tối thiểu ≤ tổng sp còn lại
        need, cgs = 0.0, set()
        for U, el in O[i:]:
            if room(el, 0) < U:
                return False
            need += U * min(n for _, n in el)
            cgs.update(c for c, _ in el)
        return need <= sum(left[c] for c in cgs) + EPS

    def go(i, j, need):
        if need <= 0:
            i, j = i + 1, 0
            if i == len(O):
                return True
            if not fits(i):
                return False
            need = O[i][0]
        cnt[0] += 1
        if cnt[0] > budget:
            raise _Stop
        el = O[i][1]
        if room(el, j) < need:
            return False
        c, n = el[j]
        hi = min(need, _fl(left[c] / n))
        lo = need if j == len(el) - 1 else 0
        for b in range(hi, lo - 1, -1):
            left[c] -= b * n
            pick[i][j] = b
            if go(i, j + 1, need - b):
                return True
            left[c] += b * n
        pick[i][j] = 0
        return False

    try:
        ok = fits(0) and go(0, 0, O[0][0])
    except _Stop:
        return None, None
    if not ok:
        return False, None
    alloc = [None] * len(opts)
    for i, k in enumerate(order):
        alloc[k] = {c: b for (c, _), b in zip(O[i][1], pick[i]) if b}
    return True, alloc


def _splits(st, E, cap, last_greedy):
    """Các cách chia sức chứa cap của một cg cho các lựa chọn E = [(vị trí trong trạng thái, n)] còn thiếu."""
    E = [(i, n) for i, n in E if st[i] > 0]

    def rec(j, rem, acc):
        if j == len(E):
            yield acc, rem
            return
        i, n = E[j]
        hi = min(st[i], _fl(rem / n))
        if last_greedy and j == len(E) - 1:          # lựa chọn cuối ở cg này: lấy hết chỗ còn lại là tốt nhất
            yield acc + [(i, hi)], rem - hi * n
            return
        for b in range(hi, -1, -1):
            yield from rec(j + 1, rem - b * n, acc + [(i, b)])

    yield from rec(0, cap, [])


def _pareto(states, with_val):
    """Bỏ trạng thái bị trội (thiếu nhiều hơn mà không được gì hơn) để bảng không phình."""
    if not states:
        return states
    d = len(next(iter(states)))
    if d == 1:
        keep, best = {}, None
        for s in sorted(states):
            v = states[s][0]
            if best is None or (with_val and v > best):
                keep[s], best = states[s], v
        return keep
    if d == 2 and not with_val:
        keep, low = {}, None
        for s in sorted(states):
            if low is None or s[1] < low:
                keep[s], low = states[s], s[1]
        return keep
    return states


def _dp(caps, opts, budget, t=None):
    """Quy hoạch theo từng cg; trạng thái = số suất còn thiếu của các lựa chọn (trừ t).
    t None → (True, alloc) | (False, None) | (None, None); t = chỉ số lựa chọn → số suất tối đa của t khi các lựa chọn khác giữ nguyên
    (−1: các lựa chọn khác đã không đủ chỗ; None: quá nhiều cách chia)."""
    fixed = [k for k in range(len(opts)) if k != t]
    pos = {k: i for i, k in enumerate(fixed)}
    at = [[] for _ in caps]
    for k, (_, el) in enumerate(opts):
        for c, n in el:
            at[c].append((k, n))
    zero = (0,) * len(fixed)
    layer = {tuple(opts[k][0] for k in fixed): (0, None, None)}
    hist, work = [], 0
    for c, cap in enumerate(caps):
        E = [(pos[k], n) for k, n in at[c] if k != t]
        nt = next((n for k, n in at[c] if k == t), None)
        nxt = {}
        for s, (val, _, _) in layer.items():
            for picks, rem in _splits(s, E, float(cap), nt is None):
                work += 1
                if work > budget:
                    return None if t is not None else (None, None)
                ns = list(s)
                for i, b in picks:
                    ns[i] -= b
                ns = tuple(ns)
                nv = val + (_fl(rem / nt) if nt else 0)
                cur = nxt.get(ns)
                if cur is None or nv > cur[0]:
                    nxt[ns] = (nv, s, picks)
        layer = _pareto(nxt, t is not None)
        hist.append(layer)
        if t is None and zero in layer:
            break
    if t is not None:
        return layer[zero][0] if zero in layer else -1
    if zero not in layer:
        return False, None
    alloc, s = [dict() for _ in opts], zero
    for c in range(len(hist) - 1, -1, -1):
        _, prev, picks = hist[c][s]
        for i, b in picks or ():
            if b:
                alloc[fixed[i]][c] = b
        s = prev
    return True, alloc


# ---------------------------------------------------------------------------
# chấm một nhóm
# ---------------------------------------------------------------------------
def check(group: dict, rules: dict, cfg: dict | None = None) -> dict:
    """Chấm một nhóm theo luật của ngày rule_day: rules = gift_rules.load(rule_day) = {"active": [Rule], "expired": [Rule]}.
    Thuần, không đọc DB. Kết quả: verdict, gifts [{code,name,qty,km,verdict,max,over,rules,why}], explain, spare, block_todo."""
    cfg = cfg or {}
    ign = {_code(c) for c in (cfg.get("ignore") or ()) if _code(c)}
    act = list((rules or {}).get("active") or [])
    exp = list((rules or {}).get("expired") or [])
    buys = {_code(p): v for p, v in (group.get("buys") or {}).items()}
    B = {p: max(0.0, _num(v.get("qty"))) for p, v in buys.items()}
    ret = {p: _num(v.get("returned")) for p, v in buys.items()}
    gl = [(_code(s), v) for s, v in (group.get("gifts") or {}).items() if _code(s) not in ign]
    G = {s: max(0.0, _num(v.get("qty"))) for s, v in gl}
    by_gift, exp_gift = defaultdict(list), defaultdict(list)
    for r in act:
        by_gift[_code(r.get("gift_code"))].append(r)
    for r in exp:
        exp_gift[_code(r.get("gift_code"))].append(r)
    mine_rules = [r for r in act if _code(r.get("buy_code")) in B]
    # tên gọn trong lời giải: ưu tiên tên trong sheet luật (ngắn hơn tên KiotViet)
    bnm, gnm = {}, {}
    for r in sorted(act, key=lambda r: (r.get("sheet_row") or 0, str(r.get("id")))):
        if r.get("buy_name") and _code(r.get("buy_code")) in B:
            bnm.setdefault(_code(r["buy_code"]), _short(r["buy_name"]))
        if r.get("gift_name") and _code(r.get("gift_code")):
            gnm.setdefault(_code(r["gift_code"]), _short(r["gift_name"]))
    for p, v in buys.items():
        bnm.setdefault(p, _short(v.get("name")) or p)
    for s, v in gl:
        gnm.setdefault(s, _short(v.get("name")) or s)
    gname = lambda s: gnm.get(s) or s           # noqa: E731
    bname = lambda p: bnm.get(p) or p           # noqa: E731
    desc = "\n".join(str(i.get("desc") or "") for i in group.get("invoices") or ())
    sp = special(group.get("customer"), cfg, desc)
    if sp:                                      # hàng mang sang VP / sếp tặng khách: ghi đúng nhãn KM, không chấm theo luật
        gifts = []
        for s, v in gl:
            gifts.append({"code": s, "name": v.get("name") or s, "qty": _n(G[s]), "km": sp, "km_vn": KM_VN[sp], "verdict": "ok",
                          "verdict_vn": VERDICT_VN["ok"], "max": None, "over": 0, "rules": [], "why": SPECIAL_WHY[sp], "ties": [],
                          "alias": [], "missing": []})
        return {"verdict": "ok", "verdict_vn": VERDICT_VN["ok"], "gifts": gifts,
                "explain": f"{(group.get('customer') or {}).get('name') or ''}: {SPECIAL_WHY[sp]}".strip(": ") if gifts else "Không có hàng tặng",
                "spare": [], "block_todo": [], "block_titles": {}, "programs": {}}
    tabs_g, tabs_b = defaultdict(Counter), defaultdict(Counter)     # mã nằm ở tab luật nào (cột quà / cột hàng mua)
    for r in act + exp:
        if not r.get("alias_of"):
            if _code(r.get("gift_code")):
                tabs_g[_code(r["gift_code"])][r.get("src") or "hang"] += 1
            if _code(r.get("buy_code")):
                tabs_b[_code(r["buy_code"])][r.get("src") or "hang"] += 1
    fam = {p: ptoks(v.get("name")) for p, v in buys.items()}

    # --- 1 + 2: từng mã quà — có luật đang chạy cho hàng đã mua thì kiểm dễ (sàn từng mã rồi cộng), không thì phân loại ---
    res, man_of, lmax = {}, {}, {}
    for s, v in gl:
        g, rows = G[s], by_gift.get(s, [])
        mine = [r for r in rows if _code(r.get("buy_code")) in B]
        Rs = [r for r in mine if _on(r)]
        man = man_of[s] = [r for r in mine if _manual(r)]
        e = res[s] = {"code": s, "name": v.get("name") or s, "qty": _n(g), "km": "none", "verdict": "ok", "max": 0, "over": 0,
                      "rules": [], "why": "", "ties": [], "alias": [], "missing": []}
        if Rs:
            mx, why, km = _lenient(Rs, B, ret, bname)
            lmax[s] = mx
            e.update(max=_n(mx), km=km, rules=[r.get("id") for r in Rs], ties=[_tie(r) for r in Rs + man])
            e["alias"] = [{"code": _code(r["buy_code"]), "old": r["alias_of"]} for r in Rs if r.get("alias_of")]
            miss = _missing(rows, B, buys, fam) if g > mx + EPS else []
            if g <= EPS:
                e["why"] = "đã trả lại hết"
            elif g > mx + EPS and man:
                e.update(verdict="review", rules=e["rules"] + [r.get("id") for r in man],
                         why=f"{why} — còn luật cần xem tay: {_line1(man[0].get('text'), 60)} (dòng {man[0].get('sheet_row') or '?'})")
            elif g > mx + EPS and miss and mx + sum(_fl(B[p] / _num(r["n"])) * _num(r["m"]) for p, r in miss) + EPS >= g:
                # HĐ có hàng cùng dòng mà file luật chưa ghi cho quà này (VD bản 960ml của chai 500ml): chưa kết luận thừa
                e.update(verdict="review", missing=[{"code": p, "name": buys[p].get("name") or p, "like": _code(r.get("buy_code"))}
                                                    for p, r in miss],
                         why=f"{why} — file luật chưa có {', '.join(f'{bname(p)} ({p})' for p, _ in miss)} cho quà này; "
                             f"nếu có thì đủ")
            elif g > mx + EPS:
                e.update(verdict="over", over=_n(g - mx), why=f"{why} → thừa {_q(g - mx)}")
            else:
                e["why"] = why
            if e["alias"]:
                e["why"] += " · khớp luật qua mã cũ " + ", ".join(dict.fromkeys(f"{a['old']} (= {a['code']})" for a in e["alias"]))
        elif g <= EPS:
            e["why"] = "đã trả lại hết"
        elif man:                               # luật cần xem tay đứng trước tên hàng KiotViet; tên hàng (nếu có tỉ lệ) chỉ để ghi chú / tham khảo
            _classify(e, v, rows, mine, man, exp_gift.get(s, []), B, bname, mine_rules, buys, fam)
            t = dict(e)
            if _named(t, s, v, buys, B, bname):
                e.update(ties=t["ties"], max=t["max"], why=e["why"] + " · " + t["why"].split(" — ")[0])
        elif not _named(e, s, v, buys, B, bname):
            _classify(e, v, rows, mine, man, exp_gift.get(s, []), B, bname, mine_rules, buys, fam)
        if e["km"] == "none":                   # KM theo tab luật có mã quà (cột quà, rồi cột hàng mua), hàng độc quyền
            e["km"] = _tab_km(s, v, tabs_g, tabs_b)

    # --- 3: chặt — lựa chọn = (khối, nhóm, bộ); các lựa chọn cùng (mã mua, khối, nhóm) = cg chia nhau số mua của mã đó ---
    opts = {}
    for r in mine_rules:
        if not _on(r):
            continue
        k = (r.get("block") or "", _grp(r), _set(r))
        o = opts.get(k)
        if o is None:
            o = opts[k] = {"block": k[0], "grp": k[1], "n": {}, "m": {}, "rules": [], "bad": False, "ok": True, "U": 0, "gifts": []}
        p, s, n, m = _code(r["buy_code"]), _code(r["gift_code"]), _num(r["n"]), _num(r["m"])
        o["n"][p] = max(o["n"].get(p, 0), n)                 # bộ quà mà N khác nhau: lấy N lớn nhất
        if s in o["m"] and abs(o["m"][s] - m) > EPS:
            o["bad"] = True                                  # M khác nhau theo mã mua: chỉ kiểm theo từng chương trình
        o["m"].setdefault(s, m)
        o["rules"].append(r)
        o["ok"] = o["ok"] and bool(r.get("ok"))
    order = {s: i for i, (s, _) in enumerate(gl)}
    gift_opts = defaultdict(list)
    for o in opts.values():
        for s in o["m"]:
            gift_opts[s].append(o)
    cross = {s for s, L in gift_opts.items() if len(L) > 1}          # một quà ở nhiều khối: chỉ kiểm theo từng chương trình
    for o in opts.values():
        o["gifts"] = sorted((s for s in o["m"] if s in lmax and G.get(s, 0) > EPS and s not in cross), key=order.get)
        if not o["bad"] and o["gifts"]:
            o["U"] = max(_cl(G[s] / o["m"][s]) for s in o["gifts"])
    good = [o for o in opts.values() if not o["bad"]]
    cg_opts = defaultdict(list)
    for o in good:
        for p in o["n"]:
            cg_opts[(p, o["block"], o["grp"])].append(o)
    skip_cg = {(p, o["block"], o["grp"]) for o in opts.values() if o["bad"] for p in o["n"]}
    skip_cg |= {(p, o["block"], o["grp"]) for s in cross if G.get(s, 0) > EPS for o in gift_opts[s] for p in o["n"]}
    for s, L in gift_opts.items():          # bỏ phần chặt mà lẽ ra cần (cùng cg còn lựa chọn khác có tặng) → ghi chú
        if s in res and s in lmax and G.get(s, 0) > EPS and (s in cross or any(o["bad"] for o in L)) and \
                any(o2 is not o and o2["U"] > 0 for o in L for p in o["n"] for o2 in cg_opts.get((p, o["block"], o["grp"]), [])):
            res[s]["why"] += " (kiểm theo từng chương trình)"
    # thành phần liên thông: các cg nối với nhau qua lựa chọn có nhiều mã mua
    root = {}

    def find(x):
        while root[x] != x:
            root[x] = root[root[x]]
            x = root[x]
        return x

    for o in good:
        cgs = [(p, o["block"], o["grp"]) for p in o["n"]]
        for c in cgs:
            root.setdefault(c, c)
        for c in cgs[1:]:
            root[find(c)] = find(cgs[0])
    comps = defaultdict(list)
    for c in root:
        comps[find(c)].append(c)
    spare, todo, titles, texts, comp_of = [], [], {}, [], {}
    for cgs in comps.values():
        cgs.sort(key=lambda c: (-B.get(c[0], 0), c))
        idx = {c: i for i, c in enumerate(cgs)}
        copts = []
        for c in cgs:
            copts += [o for o in cg_opts[c] if o not in copts]
        dem = sorted((o for o in copts if o["U"] > 0), key=lambda o: order[o["gifts"][0]])
        caps = [B[c[0]] for c in cgs]
        sol = [(o["U"], [(idx[(p, o["block"], o["grp"])], o["n"][p]) for p in o["n"]]) for o in dem]
        ok, alloc = _solve(caps, sol)
        left = list(caps)
        for (_, el), a in zip(sol, alloc or ()):
            for c, n in el:
                left[c] -= a.get(c, 0) * n
        if any(v >= 2 for v in Counter(c for _, el in sol for c, _ in el).values()):     # có cg chia cho ≥ 2 lựa chọn
            blk_ok = all(o["ok"] for o in copts)
            has_man = any(man_of.get(s) for o in dem for s in o["gifts"])
            title = _title(copts[0]["rules"])
            if not blk_ok and ok is not True and copts[0]["block"] not in todo:
                todo.append(copts[0]["block"])
                titles[copts[0]["block"]] = title
            units = _units(caps, sol, ok, left)
            texts.append(_explain(cgs, caps, dem, sol, ok, alloc, units, blk_ok, has_man, title, bname, gname))
            for o, u in zip(dem, units):
                um = None if u is None else max(0, u)
                for s in o["gifts"]:
                    e = res[s]
                    e["why"], comp_of[s] = texts[-1], len(texts) - 1
                    if um is not None:
                        e["max"] = _n(min(lmax[s], um * o["m"][s]))
                    if e["verdict"] == "over":                    # đã thừa theo từng chương trình: thừa so với phần chia được
                        e["over"] = _n(max(_num(e["over"]), G[s] - _num(e["max"])))
                    elif ok is not True and e["verdict"] == "ok" and not (um is not None and G[s] <= um * o["m"][s] + EPS):
                        if ok is False and blk_ok and not has_man and um is not None:
                            e.update(verdict="over", over=_n(G[s] - _num(e["max"])))
                        else:
                            e["verdict"] = "review"            # khối chưa xác nhận / còn luật xem tay / quá nhiều cách chia
        if ok is not True:
            continue
        # còn dư số mua → "còn được tặng thêm" (chỉ là thông tin, không phải lỗi)
        for c in cgs:
            if c in skip_cg or len(spare) >= 10:
                continue
            r_ = left[idx[c]]
            ex = [_olabel(o, _fl(r_ / o["n"][c[0]]), gname)
                  for o in sorted(cg_opts[c], key=lambda o: (o["n"][c[0]], min(order.get(s, 99) for s in o["m"])))
                  if _fl(r_ / o["n"][c[0]]) >= 1]
            if ex:
                spare.append(f"Còn được tặng thêm {' hoặc '.join(ex)} (dư {_q(r_)} {bname(c[0])})")

    # --- kết quả ---
    gifts, parts, shown = [], [], set()
    for s, _ in gl:
        e = res[s]
        e["verdict_vn"], e["km_vn"] = VERDICT_VN[e["verdict"]], KM_VN.get(e["km"], "")
        gifts.append(e)
        if s in comp_of:
            if comp_of[s] not in shown:
                shown.add(comp_of[s])
                parts.append(texts[comp_of[s]])
        elif e["why"]:
            parts.append(f"{_q(G[s])} {gname(s)}: {e['why']}")
    worst = min((e["verdict"] for e in gifts), key=_RANK.get, default="ok")
    progs = defaultdict(list)
    for r in mine_rules:
        if _on(r) or _manual(r):
            progs[_code(r["buy_code"])].append(r.get("id"))
    return {"verdict": worst, "verdict_vn": VERDICT_VN[worst], "gifts": gifts,
            "explain": " · ".join(parts) if parts else "Không có hàng tặng",
            "spare": spare, "block_todo": todo, "block_titles": titles, "programs": dict(progs)}


def _lenient(Rs, B, ret, bname):
    """Tối đa theo từng chương trình: các mã mua cùng tỉ lệ N:M với quà này cộng chung số mua rồi mới chia (như kế toán: 25 + 10 + 5 sữa
    tắm ba mùi, mua 2 tặng 1 → 20 hộp), khác tỉ lệ thì cộng các phần: Σ sàn(ΣB ÷ N) × M → (tối đa, lời giải, nguồn KM góp nhiều nhất)."""
    terms, mx, by_src, pool = [], 0.0, Counter(), {}
    for r in sorted(Rs, key=lambda r: (r.get("src") or "", r.get("sheet_row") or 0, str(r.get("id")))):
        e = pool.setdefault((_num(r["n"]), _num(r["m"])), {"ps": [], "src": Counter()})
        if _code(r["buy_code"]) not in e["ps"]:
            e["ps"].append(_code(r["buy_code"]))
        e["src"][r.get("src") or "hang"] += 1
    for (n, m), e in pool.items():
        ps = e["ps"]
        c = _fl(sum(B[p] for p in ps) / n) * m
        mx += c
        for k, v in e["src"].items():
            by_src[k] += v * (c + EPS)
        items = " + ".join(f"{_q(B[p])} {bname(p)}" for p in ps)
        t = (f"({items})" if len(ps) > 1 else items) + f" ÷ {_q(n)}" + (f" × {_q(m)}" if abs(m - 1) > EPS else "")
        rp = [f"{_q(ret[p])}" for p in ps if ret.get(p)]
        if rp:
            t += f", đã trừ {' + '.join(rp)} trả lại"
        terms.append((c, t))
    km = max(by_src, key=lambda k: (by_src[k], k == "hang"))
    why = (f"tối đa {_q(mx)} ({terms[0][1]})" if len(terms) == 1 else
           f"tối đa {_q(mx)} = " + " + ".join(f"{_q(c)} ({t})" for c, t in terms))
    return mx, why, km


def _tie(r, buy=None, via=None):
    """Hàng mua mà quà thuộc về (cho ghi chú "mua … tặng … (CT mua N tặng M)"): mã mua, tỉ lệ, đường khớp."""
    on = _on(r)
    return {"buy": buy or _code(r.get("buy_code")), "n": _n(r["n"]) if on else None, "m": _n(r["m"]) if on else None,
            "unit": r.get("unit") or "", "text": "" if on else _line1(r.get("text"), 60), "rule": r.get("id"),
            "via": via or ("alias" if r.get("alias_of") else "rule"), "old": r.get("alias_of") or ""}


def _missing(rows, B, buys, fam):
    """Hàng trên HĐ chưa có trong file luật của quà này nhưng cùng dòng với một hàng có trong luật (khác dung tích / mẫu):
    [(mã, dòng luật giống nhất)] — để không kết luận "Tặng thừa" khi có thể chỉ là sheet thiếu mã."""
    listed = {_code(r.get("buy_code")) for r in rows}
    out = []
    for p in B:
        if p in listed or B[p] <= EPS:
            continue
        best = max((r for r in rows if _on(r) and r.get("buy_name")), key=lambda r: psim(fam[p], ptoks(r["buy_name"])), default=None)
        if best is not None and pfamily(fam[p], ptoks(best["buy_name"])):
            out.append((p, best))
    return out


_ANN = re.compile(r"\(\s*(?:mua\s*(\d+)?\s*(?:cap|thung)?\s*)?tang\s*(\d+)\s*([^()]*)\)?")


def _named(e, s, v, buys, B, bname):
    """Không có dòng luật: tên hàng mua trên KiotViet có "(Mua N tặng M <quà>)" khớp tên quà → chấm theo tỉ lệ đó (KM theo chương
    trình). Vượt thì Cần xem (tên hàng chỉ là ghi chú của KiotViet). Trả về True khi đã chấm."""
    gt = ptoks(v.get("name"))
    ties = []
    for p, b in buys.items():
        if B.get(p, 0) <= EPS:
            continue
        for m in _ANN.finditer(_fold(b.get("name"))):
            n, mm = int(m.group(1) or 1), int(m.group(2))
            for part in re.split(r"[+/]", m.group(3)):
                pt = ptoks(part)
                if pt[0] and n > 0 and mm > 0 and len(pt[0] & gt[0]) >= max(1, 0.5 * len(pt[0])) and not (pt[1] and gt[1] and not pt[1] & gt[1]):
                    ties.append({"buy": p, "n": n, "m": mm, "unit": "", "text": "", "rule": None, "via": "name", "old": ""})
                    break
            else:
                continue
            break
    if not ties:
        return False
    mx = sum(_fl(B[t["buy"]] / t["n"]) * t["m"] for t in ties)
    parts = ", ".join(f"{bname(t['buy'])}: mua {t['n']} tặng {t['m']}" for t in ties)
    why = f"tối đa {_q(mx)} theo tên hàng trên KiotViet ({parts})"
    e.update(km="hang", ties=ties, max=_n(mx))
    if e["qty"] > mx + EPS:
        e.update(verdict="review", why=why + " — file luật chưa có chương trình này, cần xem")
    else:
        e["why"] = why + " — file luật chưa có chương trình này"
    return True


def _tab_km(s, v, tabs_g, tabs_b):
    """KM khi quà không khớp luật nào: tab có mã quà ở cột quà → cột hàng mua → hàng độc quyền (thương hiệu / nhãn KiotViet) → chưa có."""
    for t in (tabs_g.get(s), tabs_b.get(s)):
        if t:
            return max(t, key=lambda k: (t[k], k == "hang"))
    tm = _fold(v.get("brand"))
    if "doc quyen" in tm or tm == "qua tang" or reports.excl_brand(v.get("name")) != "Khác":
        return "dq"
    return "none"


def _classify(e, v, rows, mine, man, expd, B, bname, mine_rules, buys=None, fam=None):
    """Quà không có dòng luật đang chạy cho hàng đã mua: Cần xem / Sai quà / Hết chương trình / Chưa có chương trình."""
    bn = lambda r: bname(_code(r.get("buy_code")))      # noqa: E731
    buys, fam = buys or {}, fam or {}
    if man:
        r = man[0]
        e.update(verdict="review", km=r.get("src") or "none", rules=[x.get("id") for x in man], ties=[_tie(x) for x in man],
                 why=f"luật cần xem tay: {_line1(r.get('text'), 60) or '(trống)'} (dòng {r.get('sheet_row') or '?'})")
        return
    fg = _fold(v.get("name"))
    nocode = [r for r in mine_rules if not _code(r.get("gift_code")) and r.get("state") in ("on", "manual")
              and len(_fold(r.get("gift_name"))) >= 5 and (_fold(r.get("gift_name")) in fg or (fg and fg in _fold(r.get("gift_name"))))]
    if nocode:                                   # dòng luật thiếu mã quà nhưng tên quà khớp (sheet chỉ ghi tên quà)
        r = nocode[0]
        e.update(verdict="review", km=r.get("src") or "none", rules=[x.get("id") for x in nocode],
                 why=f"dòng {r.get('sheet_row') or '?'} chưa có mã quà ({r.get('gift_name')}) — xem có phải quà này")
        return
    off = [r for r in mine if r.get("state") == "off"]
    if off:                                      # kế toán đã tắt dòng này cho hàng đã mua (VD cốc cũ với Tinh Nghệ)
        r = off[0]
        e.update(verdict="wrong", rules=[x.get("id") for x in off],
                 why=f"không tặng với {bn(r)} (dòng đã tắt)" + (f": {_line1(r.get('note'), 60)}" if r.get("note") else ""))
        return
    ended = [r for r in mine if r.get("state") == "ended"]
    gone = sorted((r for r in expd if _code(r.get("buy_code")) in B), key=lambda r: r.get("valid_to") or "", reverse=True)
    if gone or ended:
        e.update(verdict="ended", rules=[x.get("id") for x in gone + ended],
                 why=(f"chương trình cho {bn(gone[0])} kết thúc {_dm(gone[0].get('valid_to'))} theo sheet" if gone else
                      f"chương trình cho {bn(ended[0])} đã kết thúc (tình trạng trên sheet)"))
        return
    later = [r for r in mine if r.get("state") == "not_started"]
    if later:
        e.update(verdict="none", rules=[x.get("id") for x in later], why=f"chương trình cho {bn(later[0])} chưa chạy (theo sheet)")
        return
    if not B:                                    # HĐ chỉ có quà (tặng khách, sự kiện…): ngoài chương trình, không phải sai quà
        e.update(verdict="none", why="HĐ chỉ có quà, không có hàng mua — ngoài chương trình")
        return
    other = [r for r in rows if _on(r) and _code(r.get("buy_code")) not in B]
    if other:                                    # quà của hàng khác: thường do file luật chưa đổi sang mã đang bán → Cần xem, không kết luận sai
        names = []
        for r in other:
            nm = _short(r.get("buy_name")) or _code(r.get("buy_code"))
            if nm not in names:
                names.append(nm)
        km = Counter(r.get("src") or "hang" for r in other)
        e.update(verdict="review", km=max(km, key=lambda k: (km[k], k == "hang")), rules=[x.get("id") for x in other[:20]])
        miss = _missing(other, B, buys, fam) if fam else []
        if miss:                                 # hàng đã mua cùng dòng với hàng có trong luật: tạm tính theo dòng luật đó
            mx = sum(_fl(B[p] / _num(r["n"])) * _num(r["m"]) for p, r in miss)
            e.update(max=_n(mx), ties=[_tie(r, buy=p, via="like") for p, r in miss],
                     missing=[{"code": p, "name": buys[p].get("name") or p, "like": _code(r.get("buy_code"))} for p, r in miss])
            like = "; ".join(f"{bname(p)} ({p}) giống {_short(r.get('buy_name')) or _code(r.get('buy_code'))} "
                             f"({_code(r.get('buy_code')) or 'chưa có mã'}) mua {_q(r['n'])} tặng {_q(r['m'])}" for p, r in miss)
            e["why"] = (f"file luật chưa có {', '.join(f'{bname(p)} ({p})' for p, _ in miss)} cho quà này — {like}: "
                        f"tính như vậy thì tối đa {_q(mx)}")
        else:
            e["why"] = f"file luật chưa có hàng nào của HĐ này cho quà này — quà đang đi với: {', '.join(names[:3])}{' …' if len(names) > 3 else ''}"
        return
    e.update(verdict="none", why="không có chương trình cho hàng đã mua" if B else "HĐ chỉ có quà, không có hàng mua")


def _units(caps, sol, ok, left):
    """Số suất tối đa của từng lựa chọn khi các lựa chọn khác giữ nguyên số đã tặng.
    −1 = các lựa chọn khác đã không đủ chỗ; None = không tính được (quá nhiều cách chia)."""
    if len(caps) == 1:
        tot = sum(U * el[0][1] for U, el in sol)
        out = []
        for U, el in sol:
            room = caps[0] - (tot - U * el[0][1])
            out.append(_fl(room / el[0][1]) if room >= -EPS else -1)
        return out
    if ok is True:                       # cận dưới theo cách chia đã tìm: cộng phần dư ở các cg của lựa chọn
        return [U + sum(_fl(left[c] / n) for c, n in el) for U, el in sol]
    if ok is False:
        return [_dp(caps, sol, BUDGET, t=t) for t in range(len(sol))]
    return [None] * len(sol)


def _lbl(o, gs, gname):
    """Một suất của lựa chọn: "Máy" · "2 Sữa tắm" · "Ủ tóc + Hộp"."""
    return " + ".join((_q(o["m"][s]) + " " if abs(o["m"][s] - 1) > EPS else "") + gname(s) for s in gs)


def _many(o, k, gs, gname):
    """k suất: "3 Máy" (một quà, M = 1) · "2 suất (Ủ tóc + Hộp)"."""
    if len(gs) == 1 and abs(o["m"][gs[0]] - 1) < EPS:
        return f"{_q(k)} {gname(gs[0])}"
    return f"{_q(k)} suất ({_lbl(o, gs, gname)})"


def _olabel(o, u, gname):
    """Gợi ý tặng thêm u suất: một quà thì ghi thẳng số quà ("4 Sữa tắm"), bộ quà ghi số suất."""
    gs = sorted(o["m"])
    if len(gs) == 1:
        return f"{_q(u * o['m'][gs[0]])} {gname(gs[0])}"
    return f"{_q(u)} suất ({_lbl(o, gs, gname)})"


def _explain(cgs, caps, dem, sol, ok, alloc, units, blk_ok, has_man, title, bname, gname):
    """Lời giải phần chặt, VD "34 Serum X: 3 Máy × 8 + 2 Cọ × 5 = 34/34"."""
    tail = (f" nếu các quà chọn chung số mua — cần xác nhận cách tặng của {title}" if not blk_ok else
            " — còn luật cần xem tay" if has_man else " (các quà chọn chung số mua)")
    fix = blk_ok and not has_man
    if len(caps) == 1:
        p, cap = cgs[0][0], caps[0]
        used = sum(U * el[0][1] for U, el in sol)
        head = f"{_q(cap)} {bname(p)}: " + " + ".join(f"{_many(o, U, o['gifts'], gname)} × {_q(el[0][1])}"
                                                      for o, (U, el) in zip(dem, sol))
        if ok:
            return f"{head} = {_q(used)}/{_q(cap)}"
        cuts = [_many(o, _cl((used - cap) / el[0][1]), o["gifts"], gname) for o, (U, el) in zip(dem, sol)
                if _cl((used - cap) / el[0][1]) <= U] if fix else []
        return f"{head} = {_q(used)} > {_q(cap)}{tail}" + (" → bớt " + " hoặc bớt ".join(cuts) if cuts else "")
    if ok:
        out = []
        for i, c in enumerate(cgs):
            items = [(o, a[i], n) for o, (_, el), a in zip(dem, sol, alloc) for ci, n in el if ci == i and a.get(i)]
            if items:
                used = sum(b * n for _, b, n in items)
                out.append(f"{_q(caps[i])} {bname(c[0])}: " + " + ".join(f"{_many(o, b, o['gifts'], gname)} × {_q(n)}" for o, b, n in items)
                           + f" = {_q(used)}/{_q(caps[i])}")
        return "; ".join(out)
    buys = ", ".join(f"{_q(caps[i])} {bname(c[0])}" for i, c in enumerate(cgs) if caps[i] > EPS) or "không có hàng mua"
    need = " + ".join(_many(o, U, o["gifts"], gname) for o, (U, _) in zip(dem, sol))
    if ok is None:
        return f"{buys}: {need} — quá nhiều cách chia, cần xem tay"
    cuts = [_many(o, U - u, o["gifts"], gname) for o, (U, _), u in zip(dem, sol, units) if u is not None and 0 <= u < U] if fix else []
    return f"{buys}: {need} — không chia đủ số mua{tail}" + (" → bớt " + " hoặc bớt ".join(cuts) if cuts else "")


# ---------------------------------------------------------------------------
# tra quà, tổng hợp theo mã
# ---------------------------------------------------------------------------
def suggest(rules_active: list, buy_code: str, qty: float) -> dict:
    """Tra quà: mua `qty` mã `buy_code` thì được tặng gì, tối đa bao nhiêu, trộn thế nào (theo luật đang chạy)."""
    p, q = _code(buy_code), max(0.0, _num(qty))
    mine = [r for r in rules_active or () if _code(r.get("buy_code")) == p]
    name = next((r.get("buy_name") for r in mine if r.get("buy_name")), "")
    grouped = {}
    for r in sorted(mine, key=lambda r: (r.get("sheet_row") or 0, str(r.get("id")))):
        if _on(r):
            grouped.setdefault((r.get("block") or "", _grp(r)), {}).setdefault(_set(r), []).append(r)
    blocks = []
    for (blk, grp), sets in grouped.items():
        rr = [r for v in sets.values() for r in v]
        options = []
        for sk, v in sets.items():
            n = max(_num(r["n"]) for r in v)
            u = _fl(q / n)
            options.append({"gifts": [{"code": _code(r["gift_code"]), "name": r.get("gift_name") or _code(r["gift_code"]),
                                       "m": _n(r["m"]), "max": _n(u * _num(r["m"]))} for r in v],
                            "n": _n(n), "max": u, "set": sk, "text": _line1(v[0].get("text")), "rules": [r.get("id") for r in v]})
        options.sort(key=lambda o: (o["n"], o["gifts"][0]["name"]))
        mix = ""
        if len(options) > 1:
            lbl = lambda o: (" + ".join(g["name"] for g in o["gifts"]) if len(o["gifts"]) > 1 else    # noqa: E731
                             (f"{_q(o['gifts'][0]['m'])} " if o["gifts"][0]["m"] != 1 else "") + o["gifts"][0]["name"])
            mix = "trộn được: " + ", ".join(f"mỗi {'suất ' if len(o['gifts']) > 1 else ''}{lbl(o)} tính {_q(o['n'])} sp" for o in options)
        src = rr[0].get("src") or "hang"
        blocks.append({"block": blk, "src": src, "km": src, "km_vn": KM_VN.get(src, ""),
                       "title": rr[0].get("brand") or _line1(rr[0].get("text"), 60) or name or blk,
                       "ok": all(bool(r.get("ok")) for r in rr), "options": options, "mix": mix, "grp": grp})
    blocks.sort(key=lambda b: (b["src"] != "hang", b["block"], b["grp"]))
    manual = [{"block": r.get("block") or "", "title": r.get("brand") or name, "text": r.get("text") or "", "sheet_row": r.get("sheet_row"),
               "gifts": [{"code": _code(r.get("gift_code")), "name": r.get("gift_name") or ""}]} for r in mine if _manual(r)]
    return {"code": p, "name": name, "qty": _n(q), "blocks": blocks, "none": not blocks and not manual, "manual": manual}


def summary(groups: list, results: list, buy_tot: dict, rules_active: list) -> dict:
    """Theo mã hàng: hàng tặng (SL tặng, SL trả, số HĐ, giá vốn, KM, số nhóm sai) và hàng mua có chương trình.
    qty = SL tặng (chưa trừ trả, như cột "SL Bán" KiotViet), net = sau trả; cost = net × giá vốn hiện tại (None: chưa có giá vốn);
    km = nhãn KM gặp nhiều nhóm nhất (hoà thì theo chương trình > độc quyền > chưa có), km_all = mọi nhãn đã gặp theo thứ tự đó;
    verdict = kết quả nặng nhất qua các nhóm; verdicts / bad đếm hoá đơn có mã này (theo kết quả của nhóm / chưa Đúng) để so với invoices."""
    gifts, inv_buy = {}, defaultdict(set)
    for g, rs in zip(groups, results):
        rmap = {x["code"]: x for x in (rs or {}).get("gifts", [])}
        for s, v in (g.get("gifts") or {}).items():
            s = _code(s)
            x = rmap.get(s)
            if x is None:                           # mã bỏ qua (không phải quà) trong lúc chấm
                continue
            e = gifts.get(s)
            if e is None:
                e = gifts[s] = {"code": s, "name": v.get("name") or s, "group": v.get("group") or "", "brand": v.get("brand") or "",
                                "qty": 0.0, "returned": 0.0, "net": 0.0, "invoices": set(), "unit_cost": v.get("cost"), "km": Counter(),
                                "bad": 0, "verdicts": Counter()}
            e["qty"] += _num(v.get("sold", v.get("qty")))
            e["returned"] += _num(v.get("returned"))
            e["net"] += _num(v.get("qty"))
            ivs = set(v.get("invoices") or [g.get("key")])     # nhóm gộp: mọi HĐ của nhóm có mã này mang kết quả của nhóm
            e["invoices"].update(ivs)
            if e["unit_cost"] is None:
                e["unit_cost"] = v.get("cost")
            e["km"][x.get("km") or "none"] += 1
            e["verdicts"][x.get("verdict") or "ok"] += len(ivs)
            e["bad"] += len(ivs) if x.get("verdict") != "ok" else 0
        for p, v in (g.get("buys") or {}).items():
            inv_buy[_code(p)].update(v.get("invoices") or [g.get("key")])
    out_g = []
    for e in gifts.values():
        kms = sorted(e["km"], key=lambda k: (-e["km"][k], KM_ORDER.index(k) if k in KM_ORDER else len(KM_ORDER))) or ["none"]
        worst = min(e["verdicts"], key=_RANK.get, default="ok")
        uc = e["unit_cost"]
        out_g.append({"code": e["code"], "name": e["name"], "group": e["group"], "brand": e["brand"], "qty": _n(e["qty"]),
                      "returned": _n(e["returned"]), "net": _n(e["net"]), "invoices": len(e["invoices"]),
                      "cost": round(e["net"] * uc) if uc is not None else None, "unit_cost": uc, "km": kms[0],
                      "km_vn": KM_VN.get(kms[0], ""), "km_all": kms, "bad": e["bad"], "verdicts": dict(e["verdicts"]),
                      "verdict": worst, "verdict_vn": VERDICT_VN.get(worst, worst)})
    out_g.sort(key=lambda e: (e["group"], e["brand"], e["name"], e["code"]))
    progs, names = defaultdict(list), {}
    for r in sorted(rules_active or (), key=lambda r: (r.get("src") or "", r.get("sheet_row") or 0, str(r.get("id")))):
        p = _code(r.get("buy_code"))
        if not p:
            continue
        names.setdefault(p, r.get("buy_name") or "")
        if _on(r):
            t = f"Mua {_q(r['n'])} tặng {_q(r['m'])} {_short(r.get('gift_name')) or _code(r.get('gift_code'))}"
        elif _manual(r):
            t = f"{_line1(r.get('text'), 60) or 'Luật chưa đọc được'} (cần xem)"
        else:
            continue
        if t not in progs[p]:
            progs[p].append(t)
    out_b = []
    for c, t in (buy_tot or {}).items():
        c = _code(c)
        out_b.append({"code": c, "name": t.get("name") or names.get(c, ""), "qty": _n(t.get("qty")), "invoices": t.get("invoices") or 0,
                      "with_gift": len(inv_buy.get(c, ())), "programs": progs.get(c, [])})
    out_b.sort(key=lambda b: (-_num(b["qty"]), b["name"], b["code"]))
    return {"gifts": out_g, "buys": out_b}
