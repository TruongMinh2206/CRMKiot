"""Đối chiếu VAT: hàng có hoá đơn VAT (sổ kế toán MISA) so với hàng thực tế trên KiotViet, theo từng kỳ (tab trong trang Hàng hoá).

- MISA chỉ có hàng có hoá đơn VAT; KiotViet là hàng thực tế (có VAT lẫn không VAT). CRM không nối thẳng được MISA: kế toán xuất báo cáo
  "Tổng hợp tồn kho" (Mã hàng · Tên hàng · ĐVT · Đầu kỳ · Nhập kho · Xuất kho · Cuối kỳ, mỗi nhóm Số lượng + Giá trị) rồi tải lên.
  Kỳ đọc từ dòng "Từ ngày … đến ngày …" của file; tải lại cùng nguồn cùng kỳ thì thay file cũ.
- Tồn KiotViet cuối kỳ, theo thứ tự: file "Xuất nhập tồn" KiotViet có cùng ngày cuối kỳ (kế toán tải lên) → bản CRM tự lưu đúng ngày đó
  (bảng kv_stock_daily, ghi ở mỗi lượt đồng bộ hàng hoá, sync.py) → tồn hiện tại nếu kỳ kết thúc hôm nay hoặc sau hôm nay → ước tính:
  tính ngược từ bản tự lưu gần nhất sau ngày đó / tồn hiện tại bằng hoá đơn, trả hàng, phiếu nhập và trả hàng nhập KiotViet (kv_moves,
  lấy ở lượt đồng bộ nặng — chỉ đọc); chưa tính kiểm kho / xuất huỷ vì API KiotViet không có (trang ghi "ước tính").
- Bán KiotViet trong kỳ = số lượng trên hoá đơn hoàn thành − số lượng trả (trả chưa huỷ), gồm cả dòng 0 đồng vì MISA xuất kho cả hàng tặng.
- Ghép mã MISA → KiotViet: kế toán ghép tay / bỏ qua (vat_map) → trùng mã KiotViet → bỏ đuôi MISA tự đặt ("_ vat cũ", "_cũ", ".1", "- …").
  Nhiều mã MISA về cùng một mã KiotViet thì cộng dồn. Quy đổi: 1 đơn vị KiotViet = factor đơn vị MISA (vd 1 set = 10 miếng); chưa đặt thì
  đoán từ tên KiotViet "(10M/Set)" khi ĐVT MISA là miếng / cái / ống… (ghi "CRM đoán" để kế toán xác nhận).
- Mỗi mã (đơn vị KiotViet): bán có VAT = min(bán Kiot, xuất MISA), bán không VAT = phần còn lại của bán Kiot, MISA xuất dư = phần xuất MISA
  vượt bán Kiot; tồn có VAT = min(tồn Kiot, tồn MISA), tồn không VAT = phần tồn Kiot vượt MISA, MISA dư = phần tồn MISA vượt tồn Kiot (hàng
  VAT trên sổ mà kho không có). 100% = tổng bán / tổng tồn KiotViet (không tính nhóm hàng / mã kế toán loại ra như Tem phụ — trừ khi có trên MISA).
- Nhãn trên tên hàng KiotViet: "XVAT" = hàng bắt buộc xuất hoá đơn VAT, "(VAT)" = hàng có VAT (người dùng chốt 28/12/2026) — cả hai là hàng VAT:
  trang cảnh báo mã XVAT bán không VAT / còn hàng mà MISA hết VAT, mã (VAT) còn hàng mà MISA hết VAT.
Quyền: trang `vat` (main_auth.API_PAGES chặn sẵn); tải / xoá file, ghép mã, cài đặt: quyền Quản lý dữ liệu (`manage`); Excel: quyền `export`.
"""
import base64
import json
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from . import db, excel
from .main_auth import can, current_user

router = APIRouter(prefix="/api/vat")
VN = timezone(timedelta(hours=7))
SRC = {"misa": "MISA", "kiot": "KiotViet"}
MAX_BYTES = 15_000_000
DEFAULT_CFG = {"skip_cats": ["Tem Phụ"], "skip_codes": []}
EPS = 1e-6
# nhóm tồn của một mã (cần tồn KiotViet cuối kỳ); nostock = chưa có tồn KiotViet của kỳ, unmatched = mã MISA chưa ghép
GROUPS = {"both": "Còn cả MISA và KiotViet", "kiot_novat": "KiotViet còn, MISA hết VAT", "kiot_only": "KiotViet còn, không có trên MISA",
          "misa_only": "MISA còn, KiotViet hết", "none": "Hết cả hai", "nostock": "Chưa có tồn KiotViet", "unmatched": "Mã MISA chưa ghép"}
FLAGS = {"xvat_novat": "XVAT (bắt buộc xuất VAT) nhưng có bán không VAT", "xvat_none": "XVAT (bắt buộc xuất VAT) nhưng MISA hết VAT",
         "vat_none": "Tên ghi (VAT) nhưng MISA không còn VAT",
         "unit": "Nghi lệch đơn vị", "guess": "Quy đổi CRM đoán", "neg": "Tồn KiotViet âm"}
LABELS = {"xvat": "XVAT (bắt buộc xuất VAT)", "vat": "Ghi (VAT)", "": "Không ghi"}
MUST = ("xvat", "vat")                                   # nhãn tên = hàng phải có VAT
_cache = {}
_clock = threading.Lock()
_rev = [0]


# ---------------------------------------------------------------------------
# Chữ, số, ngày
# ---------------------------------------------------------------------------
def _na(s):
    """Bỏ dấu, chữ thường, gọn khoảng trắng."""
    s = unicodedata.normalize("NFD", str(s if s is not None else "").replace("đ", "d").replace("Đ", "D"))
    return re.sub(r"\s+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn")).strip().lower()


def _up(c):
    return re.sub(r"\s+", "", str(c or "")).upper()


def _strip(c):
    """Mã MISA bỏ đuôi tự đặt: "SP508192_ cũ" → SP508192, "5061014610765- Vat cũ" → 5061014610765, "SP509488.01" → SP509488."""
    m = re.match(r"\s*([A-Za-z]*\d+)", str(c or ""))
    return m.group(1).upper() if m else _up(c)


def _num(v):
    """Ô số của file Excel → float (None = không đọc được). Nhận cả chữ "1.234", "1,234", "1.234,5", "(12)"."""
    if v is None or v == "":
        return 0.0
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("\xa0", "").replace(" ", "")
    if s in ("", "-", "–"):
        return 0.0
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        p = s.split(",")
        s = s.replace(",", "") if all(len(x) == 3 for x in p[1:]) else s.replace(",", ".")
    elif "." in s:
        p = s.split(".")
        if len(p) > 2 or len(p[1]) == 3:
            s = s.replace(".", "")
    try:
        x = float(s)
    except ValueError:
        return None
    return -x if neg else x


def _today():
    return datetime.now(VN).date().isoformat()


def _iso(d, m, y):
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _day(s):
    s = str(s or "").strip()[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return None


def _next(d):
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


def _label(name):
    """Nhãn trên tên hàng KiotViet: xvat = ghi XVAT (bắt buộc xuất VAT), vat = ghi (VAT) / Tem-VAT (có VAT), '' = không ghi."""
    n = _na(name)
    if re.search(r"(?<![a-z])x\s*-?\s*vat|(?<![a-z])xat(?![a-z])", n):
        return "xvat"
    return "vat" if re.search(r"(?<![a-z])vat(?![a-z])", n) else ""


def _guess_factor(misa_unit, kiot_name):
    """1 đơn vị KiotViet = ? đơn vị MISA, đoán từ tên KiotViet "(10M/Set)", "(10 ống/hộp)" khi MISA tính theo miếng / cái / ống…"""
    if _na(misa_unit) not in ("mieng", "cai", "chiec", "ong", "vien"):       # MISA tính theo gói / túi / hộp = cùng đơn vị với KiotViet
        return None
    m = re.search(r"\(\s*(\d+)\s*(m|mieng|o|ong|v|vien)\s*/\s*(?:1\s*)?(set|bich|hop|tui|h|goi|vi|lo)(?![a-z])", _na(kiot_name))
    n = int(m.group(1)) if m else 0
    return n if 1 < n <= 1000 else None


# ---------------------------------------------------------------------------
# Đọc file Excel (MISA "Tổng hợp tồn kho", KiotViet "Xuất nhập tồn" / danh sách hàng có cột Tồn kho)
# ---------------------------------------------------------------------------
_QCOLS = ("q0", "v0", "qi", "vi", "qo", "vo", "q1", "v1")


def _is_val(lbl):
    return any(w in lbl for w in ("gia tri", "thanh tien", "tien", "gia von", "don gia"))


def _parse_rows(rows):
    d1 = d2 = None
    for r in rows[:10]:
        txt = " ".join(c.strftime("%d/%m/%Y") if isinstance(c, (datetime, date)) else str(c) for c in r if c not in (None, ""))
        ds = [x for x in (_iso(*t) for t in re.findall(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", txt)) if x]
        if len(ds) >= 2:
            d1, d2 = ds[0], ds[1]
            break
    is_code = lambda c: _na(c).startswith("ma hang") or _na(c) in ("ma sp", "ma san pham", "ma vat tu", "ma vt")
    hi = next((i for i, r in enumerate(rows[:40]) if any(is_code(c) for c in r)), None)
    if hi is None:
        raise ValueError("Không thấy dòng tiêu đề có cột \"Mã hàng\"")
    head, sub = rows[hi], rows[hi + 1] if hi + 1 < len(rows) else []
    two = any(_na(c) in ("so luong", "sl", "gia tri", "thanh tien") for c in sub)
    labels, grp = [], ""
    for j in range(max(len(head), len(sub) if two else 0)):
        h = _na(head[j]) if j < len(head) else ""
        if two:
            grp = h or grp
            s = _na(sub[j]) if j < len(sub) else ""
            labels.append(f"{grp} {s}".strip() if s else h)
        else:
            labels.append(h)

    def find(pred, prefer=None):
        idx = [j for j, lb in enumerate(labels) if lb and pred(lb)]
        best = [j for j in idx if prefer and prefer(labels[j])]
        return (best or idx or [None])[0]
    opening = lambda lb: "dau ky" in lb or "ton dau" in lb
    closing = lambda lb: "cuoi ky" in lb or "ton cuoi" in lb or lb in ("ton kho", "so luong ton", "ton")
    total = lambda lb: "tong" in lb or lb in ("nhap kho so luong", "xuat kho so luong", "sl nhap", "sl xuat", "so luong nhap", "so luong xuat")
    col = {"code": find(is_code),
           "name": find(lambda lb: lb.startswith(("ten hang", "ten san pham", "ten vat tu"))),
           "unit": find(lambda lb: lb in ("dvt", "don vi", "don vi tinh") or lb.startswith(("dvt", "don vi tinh"))),
           "q0": find(lambda lb: opening(lb) and not _is_val(lb)), "v0": find(lambda lb: opening(lb) and _is_val(lb)),
           "qi": find(lambda lb: "nhap" in lb and not _is_val(lb), total), "vi": find(lambda lb: "nhap" in lb and _is_val(lb), total),
           "qo": find(lambda lb: "xuat" in lb and not _is_val(lb), total), "vo": find(lambda lb: "xuat" in lb and _is_val(lb), total),
           "q1": find(lambda lb: closing(lb) and not _is_val(lb)), "v1": find(lambda lb: closing(lb) and _is_val(lb))}
    if col["q1"] is None:
        raise ValueError("Không thấy cột tồn cuối kỳ (số lượng) — cần cột \"Cuối kỳ\" / \"Tồn cuối kỳ\" / \"Tồn kho\"")
    out, warn = {}, []
    for r in rows[hi + (2 if two else 1):]:
        get = lambda k: r[col[k]] if col[k] is not None and col[k] < len(r) else None
        c = get("code")
        code = str(int(c)) if isinstance(c, float) and c.is_integer() else str(c).strip() if c is not None else ""
        n = _na(code)
        if not code or n.startswith(("so dong", "tong", "cong")) or is_code(code):
            continue
        vals = {k: _num(get(k)) for k in _QCOLS}
        if any(v is None for v in vals.values()):
            warn.append(f"Mã {code}: có ô số không đọc được (tính 0)")
            vals = {k: v or 0.0 for k, v in vals.items()}
        if code in out:                                 # trùng mã (file theo từng kho / lô): cộng dồn
            for k in _QCOLS:
                out[code][k] += vals[k]
        else:
            out[code] = {"code": code, "name": str(get("name") or "").strip(), "unit": str(get("unit") or "").strip(), **vals}
    if not out:
        raise ValueError("File không có dòng hàng nào dưới dòng tiêu đề")
    miss = [{"qi": "Nhập", "qo": "Xuất", "q0": "Đầu kỳ"}[k] for k in ("q0", "qi", "qo") if col[k] is None]
    if miss:
        warn.insert(0, "File không có cột " + ", ".join(miss) + " (để 0)")
    return {"d1": d1, "d2": d2, "rows": list(out.values()), "warn": warn[:30]}


def parse(data):
    """Nội dung file .xlsx → {d1, d2 (None nếu file không ghi kỳ), rows, warn}. Lấy trang tính có nhiều dòng hàng nhất."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ValueError("File không phải Excel .xlsx (MISA / KiotViet: chọn Xuất khẩu → Excel)")
    best, err = None, None
    for ws in wb.worksheets:
        try:
            got = _parse_rows([list(r) for r in ws.iter_rows(values_only=True)])
        except ValueError as e:
            err = err or e
            continue
        if not best or len(got["rows"]) > len(best["rows"]):
            best = got
    wb.close()
    if not best:
        raise err or ValueError("File không có trang tính nào")
    return best


def save_file(src, name, parsed, user):
    """Ghi file đã đọc; cùng nguồn cùng kỳ thì thay file cũ. → id file mới."""
    d1, d2 = parsed["d1"], parsed["d2"]
    with db.cursor() as con:
        for r in con.execute("SELECT id FROM vat_files WHERE src=? AND d1=? AND d2=?", (src, d1, d2)).fetchall():
            con.execute("DELETE FROM vat_rows WHERE file_id=?", (r["id"],))
            con.execute("DELETE FROM vat_files WHERE id=?", (r["id"],))
        fid = con.execute("INSERT INTO vat_files(src,d1,d2,name,n,at,by,by_name,warn) VALUES(?,?,?,?,?,?,?,?,?)",
                          (src, d1, d2, str(name or "")[:200], len(parsed["rows"]), datetime.now(VN).replace(tzinfo=None).isoformat(timespec="seconds"),
                           user["username"], user.get("display_name") or user["username"], json.dumps(parsed["warn"], ensure_ascii=False))).lastrowid
        con.executemany("INSERT INTO vat_rows(file_id,code,name,unit,q0,v0,qi,vi,qo,vo,q1,v1) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        [(fid, r["code"], r["name"], r["unit"], *[r[k] for k in _QCOLS]) for r in parsed["rows"]])
    _bump()
    return fid


# ---------------------------------------------------------------------------
# Dữ liệu KiotViet
# ---------------------------------------------------------------------------
def cfg():
    try:
        c = json.loads(db.get_meta("vat_cfg") or "{}")
    except ValueError:
        c = {}
    return {k: [str(x) for x in (c.get(k) if isinstance(c.get(k), list) else v)] for k, v in DEFAULT_CFG.items()}


def _sold(d1, d2):
    """Mã KiotViet (chữ hoa) → (số lượng, doanh thu) bán ròng trong [d1, d2]: hoá đơn hoàn thành − hàng trả chưa huỷ."""
    t = _next(d2)
    q, a = {}, {}
    for r in db.rows("""SELECT UPPER(TRIM(d.product_code)) c, SUM(d.quantity) q, SUM(d.sub_total) a FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
                        WHERE i.status=1 AND i.purchase_date >= ? AND i.purchase_date < ? GROUP BY 1""", (d1, t)):
        q[r["c"]], a[r["c"]] = r["q"] or 0, r["a"] or 0
    for r in db.rows("""SELECT UPPER(TRIM(d.product_code)) c, SUM(d.quantity) q, SUM(d.sub_total) a FROM return_details d JOIN returns x ON x.id=d.return_id
                        WHERE COALESCE(x.status,0)<>2 AND x.return_date >= ? AND x.return_date < ? GROUP BY 1""", (d1, t)):
        q[r["c"]] = q.get(r["c"], 0) - (r["q"] or 0)
        a[r["c"]] = a.get(r["c"], 0) - (r["a"] or 0)
    return q, a


def _kiot_stock(d2, today):
    """Tồn KiotViet cuối ngày d2: ({src: file | snap | live | est, q: {mã: SL}, names, file, at, est}, lý do chưa có).
    Thứ tự: file kế toán tải > bản CRM tự lưu đúng ngày > tồn hiện tại (kỳ chưa kết thúc) > ước tính tính ngược."""
    f = db.one("SELECT id, d1, d2, name, at, by_name FROM vat_files WHERE src='kiot' AND d2=? ORDER BY id DESC LIMIT 1", (d2,))
    if f:
        q, names, v = {}, {}, {}
        for r in db.rows("SELECT code, name, q1, v1 FROM vat_rows WHERE file_id=?", (f["id"],)):
            c = _up(r["code"])
            q[c] = q.get(c, 0) + (r["q1"] or 0)
            v[c] = v.get(c, 0) + (r["v1"] or 0)
            names.setdefault(c, r["name"])
        return {"src": "file", "q": q, "names": names, "file": f, "cost": {c: v[c] / q[c] for c in q if q[c] > EPS and v[c] > 0}}, None
    if d2 >= today:
        q = {}
        for r in db.rows("SELECT code, on_hand FROM products WHERE on_hand IS NOT NULL AND on_hand<>0"):
            q[_up(r["code"])] = q.get(_up(r["code"]), 0) + r["on_hand"]
        return {"src": "live", "q": q, "names": {}, "at": db.get_meta("stock_at") or db.get_meta("last_sync")}, None
    snap = db.rows("SELECT code, on_hand FROM kv_stock_daily WHERE d=?", (d2,))
    if snap:
        q = {}
        for r in snap:
            q[_up(r["code"])] = q.get(_up(r["code"]), 0) + (r["on_hand"] or 0)
        return {"src": "snap", "q": q, "names": {}, "at": d2}, None
    return _est_stock(d2, today)


# ---------------------------------------------------------------------------
# Tồn KiotViet của ngày đã qua: tính ngược (ước tính)
# ---------------------------------------------------------------------------
# KiotViet chỉ cho đọc tồn hiện tại. Ngày đã qua mà chưa có file / bản CRM tự lưu thì tính ngược từ bản tự lưu gần nhất sau ngày đó
# (hoặc tồn hiện tại): + bán (hoá đơn hoàn thành) − khách trả − nhập hàng + trả hàng nhập. API KiotViet không có kiểm kho / xuất huỷ
# (đã thử 29/12/2026: 404) nên chưa tính; chuyển kho giữa chi nhánh không đổi tổng tồn.
MOVES = {"nhap": ("purchaseorders", "purchaseOrderDetails", "purchaseDate", "fromPurchaseDate", 3, {"includePurchaseOrderDetail": "true"}),
         "tra_nhap": ("purchasereturns", "purchaseReturnDetails", "returnDate", "fromReturnDate", 1, {})}   # status: 3 đã nhập (4 huỷ) · 1 đã trả (2 huỷ)
_mlock = threading.Lock()


def _moves_state():
    try:
        return json.loads(db.get_meta("kv_moves") or "{}")
    except ValueError:
        return {}


def _moves_need():
    """Ngày đầu cần phiếu nhập: ngày sau ngày cuối kỳ sớm nhất của các file MISA (tối đa 400 ngày trước)."""
    r = db.one("SELECT MIN(d2) d FROM vat_files WHERE src='misa'")
    if not r or not r["d"]:
        return None
    return max(_next(r["d"]), (date.fromisoformat(_today()) - timedelta(days=400)).isoformat())


def _sdt(s):
    return str(s).replace("T", " ")[:19] if s else None


def sync_moves(k=None, full=False):
    """Lấy phiếu nhập hàng / trả hàng nhập KiotViet (chỉ đọc). Mỗi ngày lấy lại toàn bộ từ ngày cần (bắt kịp phiếu huỷ / sửa), các lượt khác
    chỉ lấy phiếu 3 ngày gần đây và phiếu sửa từ lần trước. Tải xong rồi mới mở giao dịch ghi."""
    need = _moves_need()
    if not need or not _mlock.acquire(blocking=False):
        return None
    try:
        if k is None:
            from .kiot import KiotClient
            k = KiotClient()
        st, today = _moves_state(), _today()
        whole = full or not st.get("from") or need < st["from"] or st.get("day") != today
        recent = (date.fromisoformat(today) - timedelta(days=3)).isoformat()
        docs = {}
        for kind, (path, _det, _dk, fk, _ok, extra) in MOVES.items():
            qs = [{fk: need}] if whole else [{fk: recent}] + ([{"lastModifiedFrom": st["at"][:10]}] if st.get("at") else [])
            for q in qs:
                for x in k.iter_pages(path, {**extra, **q}):
                    docs[(kind, x["id"])] = x
        lines = []
        for (kind, did), x in docs.items():
            _p, det, dk, *_ = MOVES[kind]
            at = _sdt(x.get(dk) or x.get("createdDate"))
            lines += [(kind, did, i, x.get("code"), at, x.get("status"), x.get("branchId"), ln.get("productId"), _up(ln.get("productCode")),
                       ln.get("quantity") or 0) for i, ln in enumerate(x.get(det) or [])]
        with db.cursor() as con:
            if whole:
                con.execute("DELETE FROM kv_moves WHERE at >= ? OR at IS NULL", (need,))
            con.executemany("DELETE FROM kv_moves WHERE kind=? AND doc_id=?", list(docs))
            con.executemany("INSERT OR REPLACE INTO kv_moves(kind,doc_id,line,doc_code,at,status,branch_id,product_id,code,qty) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?)", lines)
        st["at"] = datetime.now(VN).isoformat(timespec="seconds")
        if whole:
            st.update({"from": need, "day": today})
        db.set_meta("kv_moves", json.dumps(st))
        _bump()
        return {"docs": len(docs), "lines": len(lines), "whole": whole}
    finally:
        _mlock.release()


def moves_async():
    """Có file MISA kỳ cũ mà chưa lấy phiếu nhập tới ngày đó: lấy ngay ở luồng nền (không chờ lượt đồng bộ sau)."""
    from . import config
    need, st = _moves_need(), _moves_state()
    if not need or (st.get("from") and st["from"] <= need) or not config.KIOT_CLIENT_ID or _mlock.locked():
        return False

    def run():
        try:
            sync_moves()
        except Exception as e:                           # đồng bộ nặng 30 phút / lần sẽ thử lại
            import logging
            logging.getLogger("vat").warning("Phiếu nhập KiotViet: %s", e)
    threading.Thread(target=run, daemon=True).start()
    return True


def _est_stock(d2, today):
    """Ước tính tồn KiotViet cuối ngày d2. None + lý do nếu chưa tính được (chưa lấy phiếu nhập tới ngày đó, chưa có tồn KiotViet)."""
    from . import config
    t0, st = _next(d2), _moves_state()
    if not st.get("from") or st["from"] > t0:
        return None, ("wait" if config.KIOT_CLIENT_ID else None)      # chưa lấy phiếu nhập tới ngày đó (không có KiotViet: nhắc tải file)
    ref = db.one("SELECT MIN(d) d FROM kv_stock_daily WHERE d > ? AND d < ?", (d2, today))
    q = {}
    if ref and ref["d"]:
        for r in db.rows("SELECT code, on_hand FROM kv_stock_daily WHERE d=?", (ref["d"],)):
            q[_up(r["code"])] = q.get(_up(r["code"]), 0) + (r["on_hand"] or 0)
        base, t1 = {"ref": "snap", "ref_at": ref["d"]}, _next(ref["d"])
    else:
        at = db.get_meta("stock_at")
        if not at:
            return None, "nostock"
        for r in db.rows("SELECT code, on_hand FROM products WHERE on_hand IS NOT NULL AND on_hand<>0"):
            q[_up(r["code"])] = q.get(_up(r["code"]), 0) + r["on_hand"]
        base, t1 = {"ref": "live", "ref_at": at}, _sdt(at)
    adj, nd = {}, {"nhap": 0, "tra_nhap": 0}

    def add(sql, sign, args):
        for r in db.rows(sql, args):
            adj[r["c"]] = adj.get(r["c"], 0) + sign * (r["q"] or 0)
    add("""SELECT UPPER(TRIM(d.product_code)) c, SUM(d.quantity) q FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
           WHERE i.status=1 AND i.purchase_date >= ? AND i.purchase_date < ? GROUP BY 1""", 1, (t0, t1))
    add("""SELECT UPPER(TRIM(d.product_code)) c, SUM(d.quantity) q FROM return_details d JOIN returns x ON x.id=d.return_id
           WHERE COALESCE(x.status,0)<>2 AND x.return_date >= ? AND x.return_date < ? GROUP BY 1""", -1, (t0, t1))
    for kind, sign in (("nhap", -1), ("tra_nhap", 1)):
        ok = MOVES[kind][4]
        add("SELECT code c, SUM(qty) q FROM kv_moves WHERE kind=? AND status=? AND at >= ? AND at < ? GROUP BY 1", sign, (kind, ok, t0, t1))
        nd[kind] = (db.one("SELECT COUNT(DISTINCT doc_id) n FROM kv_moves WHERE kind=? AND status=? AND at >= ? AND at < ?",
                           (kind, ok, t0, t1)) or {}).get("n") or 0
    svc = {_up(r["code"]) for r in db.rows("SELECT code FROM products WHERE kind=3 AND code IS NOT NULL")}   # dịch vụ: không có tồn
    out, neg, neg_q = {}, 0, 0.0
    for c in set(q) | set(adj):
        if c in svc:
            continue
        v = q.get(c, 0) + adj.get(c, 0)
        if v < -EPS:                                     # âm: thường do kiểm kho / xuất huỷ chưa tính — lấy 0
            neg, neg_q = neg + 1, neg_q - v
            continue
        if v > EPS:
            out[c] = v
    return {"src": "est", "q": out, "names": {}, "at": base["ref_at"],
            "est": {**base, "from": t0, "docs_nhap": nd["nhap"], "docs_tra_nhap": nd["tra_nhap"], "neg": neg, "neg_q": round(neg_q, 2)}}, None


def _products():
    by = {}
    for p in db.rows("SELECT code, name, unit, category_name cat, is_active, cost FROM products WHERE code IS NOT NULL AND code<>''"):
        c = _up(p["code"])
        if c not in by or (p["is_active"] and not by[c]["is_active"]):
            by[c] = p
    return by


# ---------------------------------------------------------------------------
# Tính đối chiếu một kỳ
# ---------------------------------------------------------------------------
def _bump():
    with _clock:
        _rev[0] += 1
        _cache.clear()


def compute(fid):
    """Đối chiếu kỳ của file MISA fid (đã nhớ tạm 120 giây, xoá khi có file / ghép mã / cài đặt mới)."""
    key = (fid, _rev[0], db.get_meta("last_sync"), db.get_meta("stock_at"), _today())
    with _clock:
        hit = _cache.get(fid)
        if hit and hit[0] == key and time.monotonic() - hit[1] < 120:
            return hit[2]
    out = _compute(fid)
    with _clock:
        _cache[fid] = (key, time.monotonic(), out)
    return out


def _new_row(code, p, names):
    name = (p or {}).get("name") or names.get(code) or ""
    return {"code": code, "name": name, "cat": (p or {}).get("cat") or "", "unit": (p or {}).get("unit") or "", "label": _label(name),
            "known": bool(p), "misa": [], "m_q0": 0.0, "m_qi": 0.0, "m_qo": 0.0, "m_q1": 0.0, "m_v1": 0.0}


def _compute(fid):
    f = db.one("SELECT * FROM vat_files WHERE id=? AND src='misa'", (fid,))
    if not f:
        raise HTTPException(404, "Không có file MISA này")
    d1, d2, today = f["d1"], f["d2"], _today()
    P = _products()
    maps = {r["misa_code"]: r for r in db.rows("SELECT * FROM vat_map")}
    st, wait = _kiot_stock(d2, today)
    kq, names = (st["q"], st["names"]) if st else ({}, {})
    sold, amt = _sold(d1, d2)
    fcost = (st or {}).get("cost") or {}
    c = cfg()
    skip_cats, skip_codes = {_na(x) for x in c["skip_cats"]}, {_up(x) for x in c["skip_codes"]}
    R, unmatched, ignored = {}, [], []
    for m in db.rows("SELECT code, name, unit, q0, qi, qo, q1, v1 FROM vat_rows WHERE file_id=? ORDER BY rowid", (fid,)):
        mc, mp = m["code"], maps.get(m["code"]) or {}
        if mp.get("skip"):
            ignored.append({**m, "note": mp.get("note") or ""})
            continue
        kc, how = (_up(mp["kiot_code"]), "map") if mp.get("kiot_code") else (None, None)
        if not kc:
            if _up(mc) in P or _up(mc) in kq:
                kc, how = _up(mc), "same"
            elif _strip(mc) in P or _strip(mc) in kq:
                kc, how = _strip(mc), "strip"
        if not kc:
            unmatched.append({**m, "note": mp.get("note") or "", "factor": mp.get("factor")})
            continue
        p = P.get(kc)
        fac, guess = mp.get("factor"), False
        if not fac:
            g = _guess_factor(m["unit"], (p or {}).get("name") or names.get(kc))
            fac, guess = (g, True) if g else (1.0, False)
        row = R.setdefault(kc, _new_row(kc, p, names))
        row["misa"].append({"code": mc, "name": m["name"], "unit": m["unit"], "factor": fac, "guess": guess, "set": bool(mp.get("factor")),
                            "how": how, "q1": m["q1"], "qo": m["qo"], "note": mp.get("note") or ""})
        for k in ("q0", "qi", "qo", "q1"):
            row["m_" + k] += (m[k] or 0) / fac
        row["m_v1"] += m["v1"] or 0
    excluded = {"n": 0, "k1": 0.0, "ks": 0.0}
    for kc in set(kq) | set(sold):
        if kc in R or (abs(kq.get(kc, 0)) < EPS and abs(sold.get(kc, 0)) < EPS):
            continue
        p = P.get(kc)
        if kc in skip_codes or (p and _na(p["cat"]) in skip_cats):
            excluded["n"] += 1
            excluded["k1"] += max(kq.get(kc, 0), 0)
            excluded["ks"] += max(sold.get(kc, 0), 0)
            continue
        R[kc] = _new_row(kc, p, names)
    rows = []
    for kc, r in R.items():
        K1, ks = (kq.get(kc, 0.0) if st else None), sold.get(kc, 0.0)
        p = P.get(kc) or {}
        r.update(amt=amt.get(kc, 0.0), cost=p.get("cost") or fcost.get(kc))       # doanh thu ròng trong kỳ, giá vốn đơn vị (xem theo tiền)
        M1, mo, in_m = r["m_q1"], r["m_qo"], bool(r["misa"])
        sk, smo = max(ks, 0), max(mo, 0)
        r.update(k1=K1, ks=ks, s_vat=min(sk, smo))
        r.update(s_novat=sk - r["s_vat"], s_extra=smo - r["s_vat"])
        if K1 is None:
            grp = "nostock"
            r.update(t_vat=None, t_novat=None, t_extra=None)
        else:
            k1, m1 = max(K1, 0), max(M1, 0)
            r.update(t_vat=min(k1, m1))
            r.update(t_novat=k1 - r["t_vat"], t_extra=m1 - r["t_vat"])
            grp = ("both" if M1 > EPS else "kiot_novat" if in_m else "kiot_only") if K1 > EPS else ("misa_only" if M1 > EPS else "none")
        fl = []
        if r["label"] == "xvat" and r["s_novat"] > EPS:                       # bắt buộc xuất VAT mà bán nhiều hơn MISA xuất
            fl.append("xvat_novat")
        if r["label"] in ("xvat", "vat") and K1 is not None and K1 > EPS and M1 <= EPS:
            fl.append("xvat_none" if r["label"] == "xvat" else "vat_none")
        r["unit_hint"] = None
        if in_m and not any(x["set"] for x in r["misa"]) and sk > EPS and smo >= 3 * sk and smo - sk >= 30:
            fl.append("unit")
            k = smo / sk                                 # xuất MISA gấp đúng N lần bán KiotViet → gợi ý 1 đơn vị KiotViet = N đơn vị MISA
            r["unit_hint"] = round(k) if abs(k - round(k)) <= 0.05 * k else None
        if any(x["guess"] for x in r["misa"]):
            fl.append("guess")
        if K1 is not None and K1 < -EPS:
            fl.append("neg")
        r.update(grp=grp, flags=fl)
        rows.append(r)
    rows.sort(key=lambda r: (-(r["k1"] or 0) - r["ks"], r["code"]))
    for m in unmatched:
        rows.append({"code": "", "name": m["name"], "cat": "", "unit": "", "label": "", "known": False,
                     "misa": [{"code": m["code"], "name": m["name"], "unit": m["unit"], "factor": m["factor"] or 1, "guess": False,
                               "set": bool(m["factor"]), "how": None, "q1": m["q1"], "qo": m["qo"], "note": m["note"]}],
                     "m_q0": m["q0"] or 0, "m_qi": m["qi"] or 0, "m_qo": m["qo"] or 0, "m_q1": m["q1"] or 0, "m_v1": m["v1"] or 0,
                     "k1": None, "ks": 0.0, "s_vat": 0.0, "s_novat": 0.0, "s_extra": 0.0, "t_vat": None, "t_novat": None, "t_extra": None,
                     "grp": "unmatched", "flags": [], "unit_hint": None, "amt": 0.0, "cost": None})
    stock = {"src": st["src"], "at": st.get("at") or (st.get("file") or {}).get("at"), "est": st.get("est"),
             "file": {k: st["file"][k] for k in ("id", "d1", "d2", "name", "at", "by_name")} if st.get("file") else None} if st else None
    return {"file": {k: f[k] for k in ("id", "d1", "d2", "name", "n", "at", "by_name")}, "warn": json.loads(f["warn"] or "[]"),
            "stock": stock, "stock_wait": wait, "rows": rows, "ignored": ignored, "excluded": excluded, "totals": _totals(rows, st is not None),
            "groups": _groups(rows), "labels": _labels(rows, st is not None), "today": today}


def _pc(a, b):
    return round(a / b * 100, 1) if b and b > EPS else None


def _totals(rows, has_stock):
    R = [r for r in rows if r["grp"] != "unmatched"]
    t = {"sold": sum(max(r["ks"], 0) for r in R), "s_vat": sum(r["s_vat"] for r in R), "s_novat": sum(r["s_novat"] for r in R),
         "s_extra": sum(r["s_extra"] for r in R), "misa_out": sum(max(r["m_qo"], 0) for r in R), "has_stock": has_stock,
         "unmatched": sum(1 for r in rows if r["grp"] == "unmatched"), "unmatched_q1": sum(max(r["m_q1"], 0) for r in rows if r["grp"] == "unmatched"),
         "misa_codes": sum(len(r["misa"]) for r in rows), "misa_value": sum(r["m_v1"] for r in rows),
         "flags": {k: sum(1 for r in R if k in r["flags"]) for k in FLAGS}}
    t["s_vat_pct"] = _pc(t["s_vat"], t["sold"])
    t["s_novat_pct"] = _pc(t["s_novat"], t["sold"])
    M = [r for r in R if r["label"] in MUST]                 # theo nhãn tên KiotViet: XVAT (bắt buộc xuất VAT) + (VAT) = hàng phải có VAT
    t.update(s_must=sum(max(r["ks"], 0) for r in M), s_must_novat=sum(r["s_novat"] for r in M))
    t["s_must_pct"], t["s_must_novat_pct"] = _pc(t["s_must"], t["sold"]), _pc(t["s_must_novat"], t["sold"])
    if has_stock:
        t.update(stock=sum(max(r["k1"], 0) for r in R), t_vat=sum(r["t_vat"] for r in R), t_novat=sum(r["t_novat"] for r in R),
                 t_extra=sum(r["t_extra"] for r in R), misa_stock=sum(max(r["m_q1"], 0) for r in R),
                 codes_stock=sum(1 for r in R if r["k1"] > EPS), codes_vat=sum(1 for r in R if r["k1"] > EPS and r["m_q1"] > EPS))
        t["t_vat_pct"] = _pc(t["t_vat"], t["stock"])
        t["t_novat_pct"] = _pc(t["t_novat"], t["stock"])
        t["codes_vat_pct"] = _pc(t["codes_vat"], t["codes_stock"])
        t["t_must"] = sum(max(r["k1"], 0) for r in M)
        t["t_must_pct"] = _pc(t["t_must"], t["stock"])
    return t


def _groups(rows):
    g = {k: {"n": 0, "k1": 0.0, "m1": 0.0} for k in GROUPS}
    for r in rows:
        x = g[r["grp"]]
        x["n"] += 1
        x["k1"] += max(r["k1"] or 0, 0)
        x["m1"] += max(r["m_q1"], 0)
    return g


def _labels(rows, has_stock):
    """Theo nhãn trên tên KiotViet: mã còn tồn, bao nhiêu mã thật sự còn VAT trên MISA, tồn / bán có VAT bao nhiêu %."""
    out = []
    for k, name in LABELS.items():
        R = [r for r in rows if r["grp"] != "unmatched" and r["label"] == k]
        x = {"key": k, "name": name, "sold": sum(max(r["ks"], 0) for r in R), "s_vat": sum(r["s_vat"] for r in R)}
        x["s_vat_pct"] = _pc(x["s_vat"], x["sold"])
        if has_stock:
            S = [r for r in R if r["k1"] > EPS]
            x.update(codes=len(S), codes_vat=sum(1 for r in S if r["m_q1"] > EPS), stock=sum(r["k1"] for r in S), t_vat=sum(r["t_vat"] for r in S))
            x["codes_vat_pct"] = _pc(x["codes_vat"], x["codes"])
            x["t_vat_pct"] = _pc(x["t_vat"], x["stock"])
        out.append(x)
    return out


def periods():
    """Mọi kỳ có file MISA (cũ → mới), kèm số tóm tắt để xem tỉ lệ qua các kỳ."""
    out = []
    for f in db.rows("SELECT id, d1, d2 FROM vat_files WHERE src='misa' ORDER BY d2, d1, id"):
        t = compute(f["id"])["totals"]
        d = compute(f["id"])
        out.append({"id": f["id"], "d1": f["d1"], "d2": f["d2"], "sold": t["sold"], "s_vat_pct": t["s_vat_pct"], "has_stock": t["has_stock"],
                    "stock_src": (d["stock"] or {}).get("src"), "s_must_pct": t["s_must_pct"],
                    "stock": t.get("stock"), "t_vat_pct": t.get("t_vat_pct"), "t_extra": t.get("t_extra"), "unmatched": t["unmatched"]})
    return out


def _f(n):
    return f"{round(n or 0):,}".replace(",", ".")


def _dmy(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d else ""


def conclude(d, trend):
    """Kết luận nhanh 3–6 dòng cho trang (cấp: good / bad / warn / info như Tổng quan)."""
    t, f, L = d["totals"], d["file"], []
    prev = next((p for p in reversed([p for p in trend if p["d2"] < f["d2"] or (p["d2"] == f["d2"] and p["id"] < f["id"])])), None)
    if t["sold"] > EPS:
        s = f"Bán trong kỳ {_f(t['sold'])} (đơn vị KiotViet): {t['s_vat_pct']:.0f}% có VAT (khớp xuất kho MISA), {t['s_novat_pct']:.0f}% không VAT"
        if prev and prev["s_vat_pct"] is not None and t["s_vat_pct"] is not None:     # tỉ lệ VAT tăng / giảm không tự là tốt / xấu: chỉ nêu số
            dd = t["s_vat_pct"] - prev["s_vat_pct"]
            s += (f" — {'tăng' if dd > 0 else 'giảm'} {abs(dd):.1f} điểm".replace(".", ",") + f" so kỳ {_dmy(prev['d1'])}–{_dmy(prev['d2'])}"
                  if abs(dd) >= 0.05 else " — như kỳ trước")
        L.append({"level": "info", "text": s + "."})
        if t["s_must_pct"] is not None:
            L.append({"level": "warn" if t["s_must_novat"] > EPS else "good",
                      "text": f"Theo nhãn tên KiotViet, hàng phải có VAT (XVAT + (VAT)) chiếm {t['s_must_pct']:.0f}% bán; theo MISA đã xuất VAT "
                              f"{t['s_vat_pct']:.0f}%. " + (f"Hàng phải có VAT mà chưa xuất VAT: {_f(t['s_must_novat'])} "
                                                          f"({t['s_must_novat_pct']:.1f}".replace(".", ",") + "% bán)."
                                                          if t["s_must_novat"] > EPS else "Hàng phải có VAT đều đã xuất VAT.")})
    else:
        L.append({"level": "info", "text": "KiotViet không có hàng bán trong kỳ này."})
    e = (d["stock"] or {}).get("est")
    if not t["has_stock"]:
        L.append({"level": "warn", "text": f"Đang lấy phiếu nhập hàng KiotViet để ước tính tồn ngày {_dmy(f['d2'])} — có sau vài phút (phần bán vẫn tính)."
                  if d.get("stock_wait") == "wait" else
                  f"Chưa có tồn KiotViet ngày {_dmy(f['d2'])}: tải file Xuất nhập tồn KiotViet cùng kỳ để xem tồn có / không VAT (phần bán vẫn tính)."})
    elif e:
        L.append({"level": "info", "text": f"Tồn KiotViet ngày {_dmy(f['d2'])} là ước tính: tính ngược từ "
                  f"{'tồn CRM lưu ngày ' + _dmy(e['ref_at']) if e['ref'] == 'snap' else 'tồn hiện tại'} (+ bán − khách trả − {e['docs_nhap']} phiếu nhập "
                  f"+ {e['docs_tra_nhap']} phiếu trả hàng nhập); chưa tính kiểm kho / xuất huỷ"
                  + (f", {e['neg']} mã tính ra âm lấy 0" if e["neg"] else "") + ". Cần số chính xác thì tải file Xuất nhập tồn KiotViet cùng ngày."})
    if t["has_stock"] and t["stock"] > EPS:
        L.append({"level": "info", "text": f"Tồn KiotViet cuối kỳ {_f(t['stock'])}: {t['t_vat_pct']:.0f}% có VAT, {t['t_novat_pct']:.0f}% không VAT; "
                  f"{t['codes_vat']}/{t['codes_stock']} mã còn tồn có VAT trên MISA."})
        if t["t_extra"] > EPS:
            n = d["groups"]["misa_only"]["n"]
            L.append({"level": "warn", "text": f"MISA còn {_f(t['t_extra'])} hàng VAT trên sổ mà kho KiotViet không có ({n} mã MISA còn – KiotViet hết, "
                      "còn lại là mã MISA nhiều hơn KiotViet)."})
    fl = t["flags"]
    xv = next((x for x in d["labels"] if x["key"] == "xvat"), {})
    if fl["xvat_novat"] or fl["xvat_none"]:
        bits = ([f"bán không VAT {_f(xv.get('sold', 0) - xv.get('s_vat', 0))} ({fl['xvat_novat']} mã, KiotViet bán nhiều hơn MISA xuất)"] if fl["xvat_novat"] else []) + \
                ([f"{fl['xvat_none']} mã còn hàng mà MISA hết VAT"] if fl["xvat_none"] else [])
        L.append({"level": "bad", "text": "Hàng XVAT (bắt buộc xuất VAT): " + "; ".join(bits) + "."})
    if fl["vat_none"]:
        L.append({"level": "warn", "text": f"{fl['vat_none']} mã ghi (VAT) còn hàng trên KiotViet nhưng MISA không còn tồn VAT."})
    if t["unmatched"] or fl["unit"]:
        bits = ([f"{t['unmatched']} mã MISA chưa ghép với KiotViet"] if t["unmatched"] else []) + ([f"{fl['unit']} mã nghi lệch đơn vị"] if fl["unit"] else [])
        L.append({"level": "warn", "text": " · ".join(bits) + " — lọc ở bảng dưới để ghép / đặt quy đổi."})
    return L


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def _need(user, perm="manage"):
    if not can(user, perm):
        raise HTTPException(403, "Chỉ kế toán / quản lý dữ liệu được sửa đối chiếu VAT" if perm == "manage" else "Chưa được cấp quyền xuất Excel")


@router.get("/files")
def files(user=Depends(current_user)):
    F = db.rows("SELECT id, src, d1, d2, name, n, at, by_name, warn FROM vat_files ORDER BY d2 DESC, d1 DESC, id DESC")
    for x in F:
        x["warn"] = json.loads(x["warn"] or "[]")
    snap = db.rows("SELECT d, COUNT(*) n FROM kv_stock_daily GROUP BY d ORDER BY d DESC LIMIT 60")
    return {"files": F, "cfg": cfg(), "can_edit": can(user, "manage"), "today": _today(), "snaps": [s["d"] for s in snap], "moves": _moves_state()}


@router.post("/upload")
async def upload(request: Request, user=Depends(current_user)):
    _need(user)
    b = await request.json()
    src = b.get("src")
    if src not in SRC:
        raise HTTPException(400, "Chọn file MISA hay KiotViet")
    try:
        data = base64.b64decode(b.get("data") or "", validate=True)
    except Exception:
        raise HTTPException(400, "File tải lên không hợp lệ")
    if not data:
        raise HTTPException(400, "Chọn file Excel")
    if len(data) > MAX_BYTES:
        raise HTTPException(400, "File lớn hơn 15 MB")
    try:
        p = parse(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    note = []
    if not (p["d1"] and p["d2"]):
        p["d1"], p["d2"] = _day(b.get("d1")), _day(b.get("d2"))
        if not (p["d1"] and p["d2"]):
            raise HTTPException(400, "File không ghi kỳ (Từ ngày … đến ngày …): chọn ngày bắt đầu và ngày cuối của file")
    elif (_day(b.get("d1")), _day(b.get("d2"))) not in ((None, None), (p["d1"], p["d2"])):
        note.append(f"Kỳ lấy theo file: {_dmy(p['d1'])} → {_dmy(p['d2'])}")
    if p["d1"] > p["d2"]:
        raise HTTPException(400, "Ngày bắt đầu sau ngày cuối kỳ")
    if src == "kiot":
        P = _products()
        miss = [r["code"] for r in p["rows"] if _up(r["code"]) not in P]
        if P and len(miss) > max(5, len(p["rows"]) * 0.2):
            note.append(f"{len(miss)} / {len(p['rows'])} mã không có trên KiotViet — kiểm tra đúng là file KiotViet chưa (vd {', '.join(miss[:3])})")
    p["warn"] = note + p["warn"]
    fid = save_file(src, b.get("name"), p, user)
    if src == "misa":
        moves_async()                                    # kỳ cũ: lấy phiếu nhập KiotViet để ước tính tồn cuối kỳ
    return {"id": fid, "src": src, "d1": p["d1"], "d2": p["d2"], "n": len(p["rows"]), "warn": p["warn"]}


@router.delete("/files/{fid}")
def delete_file(fid: int, user=Depends(current_user)):
    _need(user)
    with db.cursor() as con:
        if not con.execute("SELECT 1 FROM vat_files WHERE id=?", (fid,)).fetchone():
            raise HTTPException(404, "Không có file này")
        con.execute("DELETE FROM vat_rows WHERE file_id=?", (fid,))
        con.execute("DELETE FROM vat_files WHERE id=?", (fid,))
    _bump()
    return {"ok": True}


def _pick(file):
    if file:
        return file
    f = db.one("SELECT id FROM vat_files WHERE src='misa' ORDER BY d2 DESC, d1 DESC, id DESC LIMIT 1")
    return f["id"] if f else None


@router.get("/report")
def report(file: int = None, user=Depends(current_user)):
    fid = _pick(file)
    if not fid:
        return {"empty": True, "can_edit": can(user, "manage"), "today": _today()}
    d = dict(compute(fid))
    if d.get("stock_wait") == "wait":
        moves_async()
    trend = periods()
    return {**d, "trend": trend, "concl": conclude(d, trend), "can_edit": can(user, "manage")}


@router.get("/products")
def products(q: str = "", user=Depends(current_user)):
    q = q.strip()
    if len(q) < 2:
        return []
    like = f"%{q}%"
    return db.rows("""SELECT code, name, on_hand, category_name cat FROM products WHERE code LIKE ? OR name LIKE ?
                      ORDER BY (UPPER(code)=UPPER(?)) DESC, is_active DESC, (code LIKE ?) DESC, name LIMIT 30""", (like, like, q, like))


@router.post("/map")
async def set_map(request: Request, user=Depends(current_user)):
    """Ghép tay một mã MISA: mã KiotViet, quy đổi (1 đơn vị KiotViet = factor đơn vị MISA), bỏ qua (không phải hàng bán). Để trống hết = trả về CRM tự ghép."""
    _need(user)
    b = await request.json()
    mc = str(b.get("misa_code") or "").strip()
    if not mc:
        raise HTTPException(400, "Thiếu mã MISA")
    kc = _up(b.get("kiot_code"))
    fac = b.get("factor")
    if fac in (None, ""):
        fac = None
    else:
        fac = _num(fac)
        if fac is None or not 0 < fac <= 100000:
            raise HTTPException(400, "Quy đổi phải là số lớn hơn 0")
        fac = None if abs(fac - 1) < EPS and not b.get("keep_one") else fac
    skip = 1 if b.get("skip") else 0
    note = str(b.get("note") or "").strip()[:300]
    if kc and not db.one("SELECT 1 x FROM products WHERE UPPER(code)=?", (kc,)):
        raise HTTPException(400, f"KiotViet không có mã {kc}")
    with db.cursor() as con:
        if not (kc or fac or skip or note):
            con.execute("DELETE FROM vat_map WHERE misa_code=?", (mc,))
        else:
            con.execute("""INSERT INTO vat_map(misa_code,kiot_code,factor,skip,note,at,by) VALUES(?,?,?,?,?,?,?)
                           ON CONFLICT(misa_code) DO UPDATE SET kiot_code=excluded.kiot_code, factor=excluded.factor, skip=excluded.skip,
                           note=excluded.note, at=excluded.at, by=excluded.by""",
                        (mc, kc or None, fac, skip, note, datetime.now(VN).replace(tzinfo=None).isoformat(timespec="seconds"), user["username"]))
    _bump()
    return {"ok": True}


@router.post("/cfg")
async def set_cfg(request: Request, user=Depends(current_user)):
    """Nhóm hàng / mã KiotViet không tính (Tem phụ, USD…): skip_cats = cả danh sách, add_code / remove_code = thêm / bỏ một mã."""
    _need(user)
    b = await request.json()
    c = cfg()
    if isinstance(b.get("skip_cats"), list):
        c["skip_cats"] = sorted({str(x).strip() for x in b["skip_cats"] if str(x).strip()})
    if b.get("add_code"):
        c["skip_codes"] = sorted(set(c["skip_codes"]) | {_up(b["add_code"])})
    if b.get("remove_code"):
        c["skip_codes"] = [x for x in c["skip_codes"] if _up(x) != _up(b["remove_code"])]
    db.set_meta("vat_cfg", json.dumps(c, ensure_ascii=False))
    _bump()
    return c


def _row_out(r):
    m = r["misa"]
    return {"code": r["code"], "name": r["name"], "cat": r["cat"], "label": LABELS[r["label"]],
            "misa_codes": ", ".join(x["code"] for x in m), "misa_name": "; ".join(dict.fromkeys(x["name"] for x in m if x["name"])),
            "misa_unit": ", ".join(dict.fromkeys(x["unit"] for x in m if x["unit"])),
            "factor": ", ".join(dict.fromkeys(f"1 = {x['factor']:g}" + (" (CRM đoán)" if x["guess"] else "") for x in m if abs(x["factor"] - 1) > EPS)),
            "ks": r["ks"], "m_qo": r["m_qo"], "s_vat": r["s_vat"], "s_novat": r["s_novat"], "s_extra": r["s_extra"],
            "k1": r["k1"], "m_q1": r["m_q1"], "t_vat": r["t_vat"], "t_novat": r["t_novat"], "t_extra": r["t_extra"], "m_v1": r["m_v1"],
            "grp": GROUPS[r["grp"]], "flags": "; ".join(FLAGS[k] for k in r["flags"])}


@router.get("/export")
def export(file: int = None, grp: str = "", flag: str = "", user=Depends(current_user)):
    _need(user, "export")
    fid = _pick(file)
    if not fid:
        raise HTTPException(404, "Chưa có file MISA nào")
    d = compute(fid)
    R = [r for r in d["rows"] if (not grp or r["grp"] == grp) and (not flag or flag in r["flags"])]
    t, f, Q = d["totals"], d["file"], "#,##0.##"
    cols = [("code", "Mã KiotViet"), ("name", "Tên hàng KiotViet"), ("cat", "Nhóm hàng"), ("label", "Nhãn tên"), ("misa_codes", "Mã MISA"),
            ("misa_name", "Tên MISA"), ("misa_unit", "ĐVT MISA"), ("factor", "Quy đổi (1 ĐV KiotViet = … ĐV MISA)"),
            ("ks", "Bán KiotViet", Q), ("m_qo", "Xuất MISA (quy đổi)", Q), ("s_vat", "Bán có VAT", Q), ("s_novat", "Bán không VAT", Q),
            ("s_extra", "MISA xuất dư", Q), ("k1", "Tồn KiotViet", Q), ("m_q1", "Tồn MISA (quy đổi)", Q), ("t_vat", "Tồn có VAT", Q),
            ("t_novat", "Tồn không VAT", Q), ("t_extra", "MISA dư", Q), ("m_v1", "Giá trị tồn MISA", excel.MONEY), ("grp", "Nhóm"), ("flags", "Cần xem")]
    pc = lambda v: "" if v is None else f"{v:.1f}%"
    summ = [{"k": "Kỳ MISA", "v": f"{_dmy(f['d1'])} → {_dmy(f['d2'])}"},
            {"k": "Tồn KiotViet cuối kỳ", "v": {"file": "file Xuất nhập tồn KiotViet", "snap": "CRM tự lưu ngày cuối kỳ", "live": "tồn hiện tại",
                                             "est": "ước tính (tính ngược, chưa tính kiểm kho / xuất huỷ)"}.get((d["stock"] or {}).get("src"), "chưa có")},
            {"k": "Bán KiotViet", "v": t["sold"]}, {"k": "Bán có VAT", "v": t["s_vat"], "p": pc(t["s_vat_pct"])},
            {"k": "Bán không VAT", "v": t["s_novat"], "p": pc(t["s_novat_pct"])}, {"k": "MISA xuất dư", "v": t["s_extra"]}]
    if t["has_stock"]:
        summ += [{"k": "Tồn KiotViet", "v": t["stock"]}, {"k": "Tồn có VAT", "v": t["t_vat"], "p": pc(t["t_vat_pct"])},
                 {"k": "Tồn không VAT", "v": t["t_novat"], "p": pc(t["t_novat_pct"])}, {"k": "MISA dư (VAT trên sổ, kho không có)", "v": t["t_extra"]}]
    summ += [{"k": GROUPS[k], "v": g["n"], "p": "mã"} for k, g in d["groups"].items() if g["n"]]
    summ += [{"k": f"{x['name']}: còn VAT trên MISA", "v": x.get("codes_vat"), "p": f"/ {x.get('codes')} mã còn tồn" if t["has_stock"] else ""} for x in d["labels"]]
    sheets = [("Doi chieu VAT", cols, [_row_out(r) for r in R]),
              ("Tong hop", [("k", "Mục"), ("v", "Số", Q), ("p", "Tỉ lệ / ghi chú")], summ)]
    if d["ignored"]:
        sheets.append(("Ma MISA bo qua", [("code", "Mã MISA"), ("name", "Tên MISA"), ("unit", "ĐVT"), ("q1", "Tồn MISA", Q), ("note", "Ghi chú")], d["ignored"]))
    buf = excel.to_xlsx(sheets)
    fn = f"Doi-chieu-VAT-{f['d1']}_{f['d2']}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}"})
