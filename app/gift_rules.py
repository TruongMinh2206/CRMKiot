"""Hàng tặng: luật quà tặng đọc từ Google Sheet "HÀNG HÓA & CHÍNH SÁCH BÁN HÀNG" (Thu mua sửa, CRM chỉ đọc).

* Hai tab: "HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG" (src hang) và "HÀNG TẶNG ĐỘC QUYỀN" (src dq). Ô trống = như dòng trên
  (từng cột, trong khối hãng); mỗi mã mua × mã quà là một dòng luật "mua N tặng M" (parse, ratio: hàm thuần, có bài kiểm tra).
* Sheet xoá thẳng chương trình đã hết → CRM giữ phiên bản (valid_from / valid_to) để chấm đơn cũ theo luật của ngày đó
  (sync_rules). Tự đọc mỗi auto_min phút lúc 7h–21h; sheet đổi nhiều / thiếu tab thì không áp, chờ người bấm "Đọc lại".
* Kế toán sửa trong CRM (bảng gift_fixes, áp ngay lúc nạp luật — load):
    row:<rkey>   {n, m, gift_code, buy_code, off, text}: chỉ áp khi chữ chương trình trên sheet còn đúng "text" lúc sửa;
    block:<khối> {grp: {mã quà / tên bộ: A–D}, set: {mã quà: tên bộ}, ok: 1}: cùng nhóm = chọn 1, chia nhau số lượng mua;
                 khác nhóm = tặng thêm; cùng bộ = tặng cùng lúc; ok = đã xác nhận cách tặng của khối.
Chỉ để theo dõi hàng tặng có đúng sản phẩm không (app/gifts.py) — không tính thưởng / phạt.
"""
import hashlib
import json
import logging
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from . import backup, db, gsheet, live, work
from . import gifts_core as gc

log = logging.getLogger("gift_rules")

DEF_CFG = {"statuses": [1, 3], "auto_min": 60, "tabs": {"hang": "", "dq": ""}, "ignore": [],
           "vp": [], "sep": [],       # mã khách "hàng mang sang VP" (ngoài tên khách có "mang sang VP") / mã khách sếp (chỉ theo mã)
           "nick": {}}                # tên người bán KiotViet → tên kế toán ghi trong ghi chú / cột KD lên đơn ("Sales X" → "X")
SRCS = ("hang", "dq")
SRC_VN = {"hang": "HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG", "dq": "HÀNG TẶNG ĐỘC QUYỀN"}
STATUSES = (1, 2, 3, 5)            # hoá đơn: 1 Hoàn thành, 2 Đã huỷ, 3 Đang xử lý, 5 Không giao được
GRPS = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
RANGE = "A1:Z1000"
GUARD = 0.3                        # tự đọc: hơn 30 % dòng đang chạy biến mất khỏi sheet → không áp, chờ bấm "Đọc lại"
AUTO_BY = "tự động"
# chỉ để biết, không tính vào "cần xem": giới hạn số quà (chưa đếm); nhiều quà cho 1 hàng (CRM tự hiểu cách tặng từ chữ chương trình,
# không hiểu được thì đơn tự ra Cần xem — xác nhận cách tặng của khối là tuỳ chọn); "Mua Tặng 1 X" không ghi số mua (tính mỗi 1 hàng)
INFO_WARN = {"quota", "nhieu_qua", "khong_so_mua"}
# sửa dòng đã áp = kế toán đã xem dòng đó → bỏ các cảnh báo của riêng dòng (thiếu mã chỉ bỏ khi sửa có ghi mã)
FIX_CLEARS = {"khong_doc_duoc", "khong_so_mua", "m_chia", "trung_dong", "don_vi", "note", "ke_thua_qua_dong_trong"}
UNIT_VN = {"cap": "cặp", "thung": "thùng"}
_COLS = ("rkey", "src", "block", "brand", "buy_code", "buy_name", "gift_code", "gift_name", "n", "m", "unit", "state",
         "text", "note", "sheet_row", "warn", "sig")
_COS = ("brand", "buy_name", "gift_name", "note", "sheet_row", "warn")     # đổi mấy cột này = sửa tại chỗ, không ra phiên bản mới
_RULE = ("id", "rkey", "src", "block", "brand", "buy_code", "buy_name", "gift_code", "gift_name", "n", "m", "unit", "state",
         "text", "note", "sheet_row", "warn", "valid_from", "valid_to")
_sync_lock = threading.Lock()      # mỗi lúc một lượt đọc sheet (nút bấm + tự đọc)
_auto_lock = threading.Lock()      # tự đọc: không chạy chồng luồng nền


# ---------------------------------------------------------------------------
# Làm sạch ô
# ---------------------------------------------------------------------------
_ZW = dict.fromkeys(map(ord, "​‌‍⁠﻿­"))
_SP = re.compile(r"[ \t\f   -   　]+")
_CODE = re.compile(r"[A-Z0-9][A-Z0-9._\-]{1,39}")
_STRONG = re.compile(r"SP\d{3,}|\d{8,14}")


def _fold(s):
    """'Tặng  Cốc ĐỎ' → 'tang coc do' (thường, bỏ dấu, đ→d, gộp khoảng trắng)."""
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    return re.sub(r"\s+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn")).strip()


def _key(name):
    return "ten:" + _fold(name).replace("|", "/")


def _nk(s):
    """Khoá so khớp mã / tên bộ: bỏ khoảng trắng, viết hoa."""
    return re.sub(r"\s+", "", str(s or "")).upper()


def _val(v):
    """Số nguyên (kể cả mã vạch đọc ra 8.930000000055e12) → chữ đủ chữ số; giá trị khác giữ nguyên."""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, int) and not isinstance(v, bool):
        return str(v)
    return v


def _cell(v):
    """Ô sheet → chữ sạch: NFC, xuống dòng \\n, tab / NBSP thành dấu cách, bỏ ký tự vô hình, gộp khoảng trắng, bỏ dòng trống."""
    if v is None or isinstance(v, bool):
        return ""
    s = unicodedata.normalize("NFC", str(_val(v))).translate(_ZW)
    for a in ("\r\n", "\r", "\v", " ", " "):
        s = s.replace(a, "\n")
    return "\n".join(x for x in (_SP.sub(" ", ln).strip() for ln in s.split("\n")) if x)


def _codes(v):
    """Ô mã hàng → các mã: viết hoa, bỏ khoảng trắng; một ô nhiều mã (xuống dòng , ; /) thì tách. Chữ không phải mã thì bỏ."""
    out = []
    for part in re.split(r"[\n,;/]+", _cell(v).upper()):
        bits = part.split()
        toks = bits if len(bits) > 1 and all(_STRONG.fullmatch(b) for b in bits) else ["".join(bits)]   # "SP1 SP2" cách dấu cách
        for t in toks:
            if _CODE.fullmatch(t) and t not in out:
                out.append(t)
    return out


def _code_list(v):
    if isinstance(v, (str, int, float)) and not isinstance(v, bool):
        v = [v]
    out = []
    for x in v if isinstance(v, (list, tuple)) else []:
        for c in _codes(x):
            if c not in out:
                out.append(c)
    return out


def _num(v):
    if v is None or v == "":
        return None
    v = float(v)
    return int(v) if v.is_integer() else v


def _wl(v):
    """Cột warn (JSON) → danh sách."""
    if isinstance(v, list):
        return list(v)
    try:
        x = json.loads(v or "[]")
    except (TypeError, ValueError):
        return []
    return [str(w) for w in x] if isinstance(x, list) else []


def _now_iso():
    return work.now().strftime("%Y-%m-%dT%H:%M")


def _day(day):
    if day is None or day == "":
        return work.now().date().isoformat()
    if isinstance(day, (date, datetime)):
        return day.isoformat()[:10]
    s = str(day)[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        raise ValueError(f"Ngày không hợp lệ: {day!r}")
    return s


# ---------------------------------------------------------------------------
# Cài đặt: link file luật + gift_cfg
# ---------------------------------------------------------------------------
def _clamp(v, d, lo, hi):
    try:
        return min(hi, max(lo, int(float(v))))
    except (TypeError, ValueError, OverflowError):
        return d


def cfg():
    """meta gift_cfg ghép lên DEF_CFG, giá trị lạ / ngoài khoảng thì kẹp lại (tự đọc 15–1440 phút, trạng thái hoá đơn
    ⊆ {1,2,3,5}, mã 0 đồng không phải quà viết hoa); khoá lạ (bản cũ: mức phạt, hạn sửa) bỏ qua."""
    try:
        v = json.loads(db.get_meta("gift_cfg") or "{}")
    except ValueError:
        v = {}
    v = v if isinstance(v, dict) else {}
    out = json.loads(json.dumps(DEF_CFG))
    out["auto_min"] = _clamp(v.get("auto_min", out["auto_min"]), out["auto_min"], 15, 1440)
    st = set()
    for x in v.get("statuses") if isinstance(v.get("statuses"), list) else []:
        x = _clamp(x, None, -1, 99)
        if x in STATUSES:
            st.add(x)
    out["statuses"] = sorted(st) or list(DEF_CFG["statuses"])
    tb = v.get("tabs") if isinstance(v.get("tabs"), dict) else {}
    out["tabs"] = {s: _cell(tb.get(s)).replace("\n", " ") for s in SRCS}
    out["ignore"] = _code_list(v.get("ignore"))
    out["vp"], out["sep"] = _code_list(v.get("vp")), _code_list(v.get("sep"))
    out["nick"] = _nicks(v.get("nick"))
    return out


_SALES = re.compile(r"^\s*sales\s+", re.I)       # tên gọi mặc định = tên KiotViet bỏ chữ "Sales " (như gifts._sn)


def _nicks(v):
    """Tên gọi người bán trong ghi chú: {tên KiotViet: tên gọi} hoặc chữ nhiều dòng "Sales Nhân Viên A = NVA" → dict sạch (bỏ dòng hỏng)."""
    if isinstance(v, str):
        pairs = [ln.split("=", 1) for ln in v.replace("\r", "").split("\n") if "=" in ln]
    elif isinstance(v, dict):
        pairs = list(v.items())
    else:
        pairs = []
    out = {}
    for a, b in pairs:
        a, b = _cell(a).replace("\n", " ")[:60], _cell(b).replace("\n", " ")[:40]
        if a and b:
            out[a] = b
    return out


def _int_in(v, label, lo, hi):
    s = re.sub(r"\s+", "", str(v))
    if isinstance(v, bool):
        raise HTTPException(400, f"{label} phải là số")
    if isinstance(v, (int, float)):
        x = float(v)
    elif re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):             # 100.000 / 1,000,000
        x = float(re.sub(r"[.,]", "", s))
    elif re.fullmatch(r"\d+([.,]\d+)?", s):
        x = float(s.replace(",", "."))
    else:
        raise HTTPException(400, f"{label} phải là số không âm")
    if x != x or x in (float("inf"), float("-inf")):
        raise HTTPException(400, f"{label} phải là số")
    x = round(x)
    if not lo <= x <= hi:
        raise HTTPException(400, f"{label} phải từ {lo:,} đến {hi:,}".replace(",", "."))
    return int(x)


def save_cfg(d):
    """Lưu các mục có trong d (mục vắng / rỗng giữ như cũ, khoá lạ bỏ qua); sai thì báo lỗi 400 bằng tiếng Việt. Trả về cfg() mới."""
    d = d if isinstance(d, dict) else {}
    out = cfg()
    if d.get("auto_min") not in (None, ""):
        out["auto_min"] = _int_in(d["auto_min"], "Chu kỳ tự đọc luật (phút)", 15, 1440)
    if d.get("statuses") is not None:
        raw = d["statuses"] if isinstance(d["statuses"], (list, tuple)) else re.split(r"[\s,;]+", str(d["statuses"]))
        try:
            st = sorted({int(str(x).strip()) for x in raw if str(x).strip()})
        except ValueError:
            st = None
        if not st or any(x not in STATUSES for x in st):
            raise HTTPException(400, "Trạng thái hoá đơn chỉ gồm 1 (Hoàn thành), 2 (Đã huỷ), 3 (Đang xử lý), 5 (Không giao được)")
        out["statuses"] = st
    if isinstance(d.get("tabs"), dict):
        out["tabs"] = {s: _cell(d["tabs"].get(s, out["tabs"][s])).replace("\n", " ") for s in SRCS}
    if d.get("ignore") is not None:
        out["ignore"] = _code_list(d["ignore"])
    for k in ("vp", "sep"):
        if d.get(k) is not None:
            out[k] = _code_list(d[k])
    if d.get("nick") is not None:               # dòng "tên KiotViet = tên mặc định" (chưa đổi) không lưu
        out["nick"] = {a: b for a, b in _nicks(d["nick"]).items() if b != (_SALES.sub("", a).strip() or a)}
    db.set_meta("gift_cfg", json.dumps(out, ensure_ascii=False))
    return cfg()


def sheet_id():
    """ID file luật (meta gift_sheet_id, đã tách sẵn khỏi link)."""
    return work._sheet_id(db.get_meta("gift_sheet_id") or "")


def parse_sheet(link):
    """Link Google Sheet / mã file → mã file (chuỗi rỗng = bỏ liên kết); sai dạng → HTTPException 400. Không ghi gì."""
    sid = work._sheet_id(_cell(link).replace("\n", ""))
    if sid and not re.fullmatch(r"[A-Za-z0-9_-]{20,}", sid):
        raise HTTPException(400, "Link file luật chưa đúng — dán link Google Sheet (…/spreadsheets/d/<mã file>/edit) hoặc mã file.")
    return sid


def set_sheet(link):
    """Dán link Google Sheet hoặc ID file; chuỗi rỗng = bỏ liên kết. Trả về ID đã lưu."""
    sid = parse_sheet(link)
    if sid != sheet_id():
        db.set_meta("gift_sheet_id", sid)
        _save_st({})                   # file khác: trạng thái lần đọc trước không còn đúng; lượt tự đọc sau chạy ngay
    return sid


# ---------------------------------------------------------------------------
# Tỉ lệ "mua N tặng M"
# ---------------------------------------------------------------------------
_RX = re.compile(r"\bmua\s*(\d+)?\s*(?:(cap|thung)\b)?\D{0,25}?tang\s*(\d+)")
_OR = re.compile(r"\bmua\s*\d+\s*(?:hoac|/|-|~)\s*\d+")         # "mua 3 hoặc 4": tỉ lệ tuỳ lô
_QUOTA = re.compile(r"(co han|gioi han|toi da)\D{0,12}\d+")
_NOT_YET = re.compile(r"\bchua (ra|co)\b")


def _ratio(text, unit=None):
    """(kết quả như ratio(), số cụm "mua … tặng …" tìm thấy)."""
    lines = [x for x in (_fold(ln) for ln in str(text or "").split("\n")) if x]
    hits = [(int(h.group(1)) if h.group(1) else None, h.group(2), int(h.group(3))) for ln in lines for h in _RX.finditer(ln)]
    words = {w for _, w, _ in hits if w}
    word = next(iter(words)) if len(words) == 1 else None
    fu = _fold(unit)
    warn = {"quota"} if any(_QUOTA.search(ln) for ln in lines) else set()
    if word == "thung" and "thung" not in fu or word == "cap" and fu and "cap" not in fu:
        warn.add("don_vi")
    res = {"n": None, "m": None, "unit": UNIT_VN.get(word), "state": "manual", "warn": []}
    pairs = {(1 if n is None else n, m) for n, _, m in hits}
    if not hits or len(pairs) > 1 or len(words) > 1 or any(_OR.search(ln) for ln in lines) or min(min(p) for p in pairs) < 1:
        res["warn"] = sorted(warn | {"khong_doc_duoc"})
        return res, len(hits)
    if word == "thung" and "thung" not in fu:       # mua theo thùng mà hàng không bán theo thùng: không quy đổi được → xem tay
        res["warn"] = sorted(warn)
        return res, len(hits)
    (n, m), = pairs
    if any(x is None for x, _, _ in hits):
        warn.add("khong_so_mua")                    # "Mua Tặng 1 Hộp Quà": tính mỗi 1 hàng
    res.update(n=n, m=m, state="on", warn=sorted(warn))
    return res, len(hits)


def ratio(text, unit=None):
    """Chữ chương trình → {"n", "m", "unit", "state", "warn"}. "Mua 3 tặng 2" → 3 : 2; không ghi số mua → N = 1 (cảnh báo
    khong_so_mua); nhiều dòng cùng tỉ lệ → lấy tỉ lệ đó; khác tỉ lệ / "3 hoặc 4" / bậc thang / không đọc được → manual
    (khong_doc_duoc); "thùng" mà đơn vị hàng (unit = products.unit) không phải thùng → manual; "cặp" mà đơn vị khác "Cặp"
    → chỉ cảnh báo don_vi; "có hạn (50)" → cảnh báo quota (v1 chưa đếm)."""
    return dict(_ratio(text, unit)[0])


# ---------------------------------------------------------------------------
# Đọc lưới ô của một tab → dòng luật
# ---------------------------------------------------------------------------
def _header(grid):
    """Dòng tiêu đề trong 10 dòng đầu (có ô "Mã hàng…" và ô chứa "chương trình") → (chỉ số dòng, {trường: cột}).
    Cột xếp theo vị trí: "Mã hàng" thứ nhất = mã mua, "Mã hàng tặng" hoặc "Mã hàng" thứ hai = mã quà."""
    for i, row in enumerate((grid or [])[:10]):
        f = [_fold(_cell(c)) for c in row or []]
        if not (any(x.startswith("ma hang") for x in f) and any("chuong trinh" in x for x in f)):
            continue
        col = {}
        for j, x in enumerate(f):
            if not x:
                continue
            if x.startswith(("nhom hang", "thuong hieu")):
                col.setdefault("brand", j)
            elif x.startswith("ma hang"):
                col.setdefault("gift" if "tang" in x or "buy" in col else "buy", j)
            elif x.startswith("ten"):
                col.setdefault("gift_name" if "tang" in x or "buy_name" in col else "buy_name", j)
            elif "chuong trinh" in x:
                col.setdefault("text", j)
            elif x.startswith("tinh trang"):
                col.setdefault("status", j)
            elif x.startswith(("note", "ghi chu")):
                col.setdefault("note", j)
        return i, col
    return None, {}


def _status_state(s):
    """Cột TÌNH TRẠNG: trống / ĐANG DIỄN RA → on; CHƯA / SẮP DIỄN RA → not_started; chữ khác (KẾT THÚC…) → ended."""
    f = _fold(s)
    if not f or any(x in f for x in ("dang dien ra", "dang chay", "dang ap dung")):
        return "on"
    return "not_started" if re.search(r"\b(chua|sap)\b", f) else "ended"


_NOTE_RX = re.compile(r"(^|[^a-z0-9])(k|ko|kh|khong|chi)\s+(tang|ap dung)\b")
_NUM_NOTE = re.compile(r"[\d\s.,:%/+\-*=()]+")
_NO_GIFT = {"code": "", "name": "", "key": "ten:", "sheet": False}


def _sig(r):
    """Chữ ký phần quyết định cách chấm; đổi = phiên bản luật mới (tên hàng, ghi chú, số dòng sheet, cảnh báo thì không)."""
    v = [r["block"], r["buy_code"], r["gift_code"], r["n"], r["m"], r["unit"], r["state"], r["text"]]
    return hashlib.md5(json.dumps(v, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def parse(src, grid, prods=None):
    """Lưới ô một tab luật → dòng luật (mỗi mã mua × mã quà một dòng). Hàm thuần, không đọc DB.

    src "hang" (tab HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG) | "dq" (tab HÀNG TẶNG ĐỘC QUYỀN); grid = các dòng ô (từ A1).
    prods = {mã: {"name", "unit", "active", "brand"}} (không bắt buộc): cảnh báo mã không có / ngừng kinh doanh, dò mã theo
    tên khi sheet thiếu mã, kiểm đơn vị "cặp" / "thùng", thương hiệu của dòng tab hãng.
    Trả về [{rkey, src, block, brand, buy_code, buy_name, gift_code, gift_name, n, m, unit, state, text, note, sheet_row,
    warn: [...], sig}]; state: on | manual (xem tay) | ended | not_started."""
    if src not in SRCS:
        raise ValueError(f"src phải là hang hoặc dq, nhận {src!r}")
    grid = list(grid or [])
    hi, col = _header(grid)
    if hi is None:
        return []
    P = prods or {}
    names, rcache = {}, {}

    def by_name(name):                  # mã KiotViet có tên (đã gấp) trùng đúng, chỉ nhận khi duy nhất
        if not P:
            return ""
        if not names:
            for c, p in P.items():
                names.setdefault(_fold(p.get("name")), []).append(c)
        hit = names.get(_fold(name)) or []
        if len(hit) > 1:
            hit = [c for c in hit if P[c].get("active", True)]
        return hit[0] if len(hit) == 1 else ""

    def items(codes, name):             # một ô nhiều mã: tên theo thứ tự dòng nếu đủ dòng
        if codes:
            nl = name.split("\n") if name else []
            return [{"code": c, "name": nl[k] if len(nl) == len(codes) else name.replace("\n", " "), "key": c, "sheet": True}
                    for k, c in enumerate(codes)]
        return [{"code": by_name(name), "name": name.replace("\n", " "), "key": _key(name), "sheet": False}]

    def get(row, k):
        j = col.get(k)
        return row[j] if j is not None and j < len(row) else ""

    def new_ctx(brand):
        return {"brand": brand, "buys": [], "text": "", "gifts": [], "status": "", "blank": False}

    ctx, out = new_ctx(""), []
    for i in range(hi + 1, len(grid)):
        row = list(grid[i] or [])
        brand = _cell(get(row, "brand")).replace("\n", " ")
        bc, bn = _codes(get(row, "buy")), _cell(get(row, "buy_name"))
        gc, gn = _codes(get(row, "gift")), _cell(get(row, "gift_name"))
        if brand:                                   # ô hãng có chữ: sang khối mới, không lấy gì của khối trên
            ctx = new_ctx(brand)
        if not (bc or bn or gc or gn):              # dòng trống / chỉ có STT
            ctx["blank"] = ctx["blank"] or not brand
            continue
        inh = False
        if bc or bn:                                # dòng hàng mua (có tên mà thiếu mã: không lấy mã dòng trên)
            buys = items(bc, bn)
        else:                                       # dòng nối tiếp: chỉ có quà → quà thêm của hàng mua phía trên
            buys, inh = ctx["buys"] or [dict(_NO_GIFT)], True
        text = _cell(get(row, "text"))
        if not text and ctx["text"]:
            text, inh = ctx["text"], True
        ns = bool(gn) and not gc and bool(_NOT_YET.search(_fold(gn)))    # "CHƯA RA CHƯƠNG TRÌNH TẶNG": chưa chạy
        if gc or gn:
            gifts = [{"code": "", "name": gn.replace("\n", " "), "key": _key(gn), "sheet": False}] if ns else items(gc, gn)
        elif ctx["gifts"]:                          # dòng mua trống quà: như dòng trên (nhiều hàng chung một quà)
            gifts, inh = ctx["gifts"], True
        else:
            gifts = [dict(_NO_GIFT)]
        status = _cell(get(row, "status")) or ctx["status"]
        note = _cell(get(row, "note"))
        nf, warn = _fold(note), []
        if nf and _NUM_NOTE.fullmatch(nf):          # số nháp kế hoạch (K, K ÷ N) → bỏ
            note = ""
        elif _NOTE_RX.search(nf):                   # "Tặng cốc mới k tặng cốc cũ": kế toán tắt dòng bằng Sửa dòng
            warn.append("note")
        if inh and ctx["blank"]:
            warn.append("ke_thua_qua_dong_trong")
        ctx.update(buys=buys, text=text, status=status, blank=False, gifts=[] if ns else gifts)
        base = _status_state(status)
        for b in buys:
            for g in gifts:
                if len(buys) == 1 and b["sheet"] and g["sheet"] and b["code"] == g["code"]:
                    continue                        # dòng tiêu đề bộ quà (mã mua = mã quà): chỉ làm ngữ cảnh cho dòng dưới
                p = P.get(b["code"]) or {}
                ck = (text, p.get("unit"))
                if ck not in rcache:
                    rcache[ck] = _ratio(text, p.get("unit"))
                rt, hits = rcache[ck]
                w, state = warn + rt["warn"], rt["state"]
                if ns:
                    state = "not_started"
                elif base != "on":
                    state = base
                elif state == "manual" and not hits and _NOT_YET.search(_fold(text)):
                    state, w = "not_started", [x for x in w if x != "khong_doc_duoc"]
                if not b["sheet"]:
                    w.append("thieu_ma_mua")
                if not g["sheet"] and not ns:
                    w.append("thieu_ma_qua")
                out.append({"rkey": f"{src}|{b['key']}|{g['key']}", "src": src,
                            "block": "dq:" + _fold(ctx["brand"]).replace("|", "/") if src == "dq" else "hang:" + b["key"],
                            "brand": ctx["brand"] if src == "dq" else (p.get("brand") or ""),
                            "buy_code": b["code"], "buy_name": b["name"], "gift_code": g["code"], "gift_name": g["name"],
                            "n": rt["n"], "m": rt["m"], "unit": rt["unit"], "state": state, "text": text, "note": note,
                            "sheet_row": i + 1, "warn": w, "_bk": b["key"]})

    # trùng mã mua + mã quà: cùng tỉ lệ → bỏ dòng sau (trùng y hệt); khác tỉ lệ → xem tay
    res, seen = [], {}
    for r in out:
        o = seen.get(r["rkey"])
        if o is None:
            seen[r["rkey"]] = r
            res.append(r)
        elif (o["n"], o["m"], o["state"]) != (r["n"], r["m"], r["state"]):
            if "on" in (o["state"], r["state"]) or "manual" in (o["state"], r["state"]):
                o.update(state="manual", n=None, m=None)
            o["warn"].append("trung_dong")
    # một hàng mua có ≥ 2 quà trong khối: cần xác nhận chọn 1 hay tặng kèm; "tặng k" cho k quà khác nhau → mỗi quà 1
    per = defaultdict(list)
    for r in res:
        if r["state"] in ("on", "manual"):
            per[(r["block"], r["_bk"])].append(r)
    for rs in per.values():
        k = len({r["gift_code"] or r["rkey"] for r in rs})
        if k < 2:
            continue
        for r in rs:
            r["warn"].append("nhieu_qua")
        if all(r["state"] == "on" for r in rs) and len({r["text"] for r in rs}) == 1 and {r["m"] for r in rs} == {k}:
            for r in rs:
                r["m"] = 1
                r["warn"].append("m_chia")
    if P:
        for r in res:
            for c in (r["buy_code"], r["gift_code"]):
                if c and c not in P:
                    r["warn"].append("ma_khong_co")
                elif c and not P[c].get("active", True):
                    r["warn"].append("ngung_kd")
    for r in res:
        r.pop("_bk")
        r["warn"] = sorted(set(r["warn"]))
        r["sig"] = _sig(r)
    return res


# ---------------------------------------------------------------------------
# Đọc file + ghi phiên bản
# ---------------------------------------------------------------------------
def _st():
    try:
        v = json.loads(db.get_meta("gift_rules_sync") or "{}")
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def _save_st(st):
    db.set_meta("gift_rules_sync", json.dumps(st, ensure_ascii=False))


def _fail(by, msg):
    st = {k: v for k, v in _st().items() if k != "pending"}
    st.update(at=_now_iso(), by=by, error=msg)
    _save_st(st)


def _tab_ok(src, f):
    if any(x in f for x in ("luu tru", "ban sao", "copy")):       # tab lưu trữ / bản sao không phải luật đang dùng
        return False
    return "hang tang" in f and ("khuyen mai" in f if src == "hang" else "doc quyen" in f)


def _tabs(titles, over=None):
    """{src: tên tab} — tên đặt trong Cài đặt nếu có; không thì dò theo tên (bỏ dấu), ưu tiên đúng tên chuẩn."""
    out = {}
    for s in SRCS:
        o = ((over or {}).get(s) or "").strip()
        if o:
            out[s] = next((t for t in titles if t == o), None) or next((t for t in titles if _fold(t) == _fold(o)), None)
            continue
        c = [t for t in titles if _tab_ok(s, _fold(t))]
        out[s] = next((t for t in c if _fold(t) == _fold(SRC_VN[s])), None) or (c[0] if c else None)
    return out


def _rng(title):
    return "'" + title.replace("'", "''") + "'!" + RANGE


def _prods():
    P = {}
    for r in db.rows("SELECT code, name, unit, is_active, trade_mark FROM products WHERE code IS NOT NULL AND code<>''"):
        P[_nk(r["code"])] = {"name": r["name"] or "", "unit": r["unit"] or "", "brand": r["trade_mark"] or "",
                             "active": r["is_active"] is None or bool(r["is_active"])}
    return P


def _cos(r):
    return tuple(json.dumps(sorted(_wl(r[k]))) if k == "warn" else (r[k] if k == "sheet_row" else r[k] or "") for k in _COS)


def _plan(parsed, cur_rows):
    cur, dup = {}, []
    for r in cur_rows:                  # ORDER BY id: bản mới nhất thắng; bản thừa (dữ liệu lệch) đóng lại
        if r["rkey"] in cur:
            dup.append(cur[r["rkey"]])
        cur[r["rkey"]] = r
    plan = {"add": [], "change": [], "same": [], "touch": [], "close": []}
    for s, rows in parsed.items():
        seen = set()
        for p in rows:
            seen.add(p["rkey"])
            o = cur.get(p["rkey"])
            if o is None:
                plan["add"].append(p)
            elif o["sig"] != p["sig"]:
                plan["change"].append((o, p))
            else:
                plan["same"].append(o)
                if _cos(o) != _cos(p):
                    plan["touch"].append((o, p))
        plan["close"] += [o for o in cur.values() if o["src"] == s and o["rkey"] not in seen]
    plan["close"] += [o for o in dup if o["src"] in parsed]
    return plan


def _dbv(p, k):
    return json.dumps(p["warn"], ensure_ascii=False) if k == "warn" else p[k]


def _ins(con, p, vf):
    con.execute(f"INSERT INTO gift_rules({','.join(_COLS)},valid_from,valid_to) VALUES({','.join('?' * len(_COLS))},?,NULL)",
                [_dbv(p, k) for k in _COLS] + [vf])


def _upd(con, rid, p, cols):
    con.execute(f"UPDATE gift_rules SET {','.join(k + '=?' for k in cols)} WHERE id=?", [_dbv(p, k) for k in cols] + [rid])


def _apply(con, plan, first, d0, d1):
    """Ghi theo kế hoạch: luật đổi → bản cũ hết hạn hôm qua, bản mới từ hôm nay; dòng biến mất → hết hạn hôm nay;
    lần đầu đọc tab → valid_from trống (áp cho mọi đơn cũ)."""
    for p in plan["add"]:
        z = con.execute("SELECT id, sig FROM gift_rules WHERE rkey=? AND valid_to>=? ORDER BY id DESC LIMIT 1",
                        (p["rkey"], d0)).fetchone()
        if z and z["sig"] == p["sig"]:              # vừa đóng hôm nay rồi lại có trên sheet: mở lại đúng phiên bản đó
            con.execute("UPDATE gift_rules SET valid_to=NULL WHERE id=?", (z["id"],))
            _upd(con, z["id"], p, _COS)
            continue
        if z:                                       # đóng hôm nay rồi quay lại với tỉ lệ khác: bản mới thay từ hôm nay
            con.execute("UPDATE gift_rules SET valid_to=? WHERE id=?", (d1, z["id"]))
        _ins(con, p, None if first.get(p["src"]) and not z else d0)
    for o, p in plan["change"]:
        if o["valid_from"] == d0:                   # phiên bản mở hôm nay: sửa thẳng
            _upd(con, o["id"], p, _COLS)
        else:
            con.execute("UPDATE gift_rules SET valid_to=? WHERE id=?", (d1, o["id"]))
            _ins(con, p, d0)
    for o, p in plan["touch"]:
        _upd(con, o["id"], p, _COS)
    for o in plan["close"]:
        con.execute("UPDATE gift_rules SET valid_to=? WHERE id=?", (d0, o["id"]))


def sync_rules(by="", manual=True):
    """Đọc 2 tab luật, so với luật đang chạy rồi ghi phiên bản. manual=False (tự đọc): sheet thiếu tab / tab trống / hơn 30 %
    dòng đang chạy biến mất thì không áp, ghi lỗi chờ bấm "Đọc lại". Trả về trạng thái (meta gift_rules_sync).
    Lỗi chưa có file / chưa có tài khoản dịch vụ / chưa chia sẻ → gsheet.ConfigError (câu tiếng Việt)."""
    sid = sheet_id()
    if not sid:
        raise gsheet.ConfigError("Chưa dán link file luật quà tặng (Hàng hoá › Hàng tặng › Cài đặt).")
    if not _sync_lock.acquire(timeout=120):
        raise gsheet.ConfigError("CRM đang đọc file luật — thử lại sau ít phút.")
    try:
        return _sync(sid, by or (AUTO_BY if not manual else ""), manual)
    finally:
        _sync_lock.release()


def _sync(sid, by, manual):
    C, at = cfg(), _now_iso()
    try:                                            # đọc mạng trước, chưa mở giao dịch ghi
        titles = gsheet.tab_titles(sid)
        tabs = _tabs(titles, C["tabs"])
        rng = {s: _rng(t) for s, t in tabs.items() if t}
        got = gsheet.read_ranges(sid, list(rng.values())) if rng else {}
    except gsheet.ConfigError as e:
        _fail(by, str(e))
        raise
    except Exception as e:
        log.exception("đọc file luật quà tặng thất bại")
        msg = f"Không đọc được file luật quà tặng ({type(e).__name__}: {e})"
        _fail(by, msg)
        raise gsheet.ConfigError(msg)
    P = _prods()
    parsed, miss = {}, {}
    for s in SRCS:
        t = tabs.get(s)
        if not t:
            miss[s] = f"không thấy tab “{C['tabs'].get(s) or SRC_VN[s]}”"
            continue
        grid = [[_val(v) for v in row or []] for row in got.get(rng[s]) or []]
        if _header(grid)[0] is None:
            miss[s] = f"tab “{t}” không có dòng tiêu đề (cần cột Mã hàng và Chương trình)"
            continue
        parsed[s] = parse(s, grid, P)
    if not parsed:
        msg = "Không đọc được luật quà tặng: " + "; ".join(miss.values()) + ". Các tab trong file: " + (", ".join(titles) or "(không có)")
        _fail(by, msg)
        raise gsheet.ConfigError(msg)
    today = work.now().date()
    d0, d1 = today.isoformat(), (today - timedelta(days=1)).isoformat()
    refuse = None
    with db.cursor() as con:
        cur_rows = [dict(r) for r in con.execute("SELECT * FROM gift_rules WHERE valid_to IS NULL ORDER BY id")]
        have = Counter(r["src"] for r in cur_rows)
        problems = [f"{why} — giữ luật cũ của tab này" for s, why in miss.items() if have[s]]
        plan = _plan(parsed, cur_rows)
        if not manual:
            why = problems + [f"tab “{tabs[s]}” trống" for s, rows in parsed.items() if not rows and have[s]]
            if not why and cur_rows and len(plan["close"]) > GUARD * len(cur_rows):
                why = [f"sẽ đóng {len(plan['close'])}/{len(cur_rows)} dòng luật"]
            if why:
                refuse = why
        if refuse is None:
            first = {s: not con.execute("SELECT 1 FROM gift_rules WHERE src=? LIMIT 1", (s,)).fetchone() for s in parsed}
            _apply(con, plan, first, d0, d1)
            n_open = con.execute("SELECT COUNT(*) FROM gift_rules WHERE valid_to IS NULL").fetchone()[0]
    if refuse is not None:
        st = {k: v for k, v in _st().items() if k != "pending"}
        st.update(at=at, by=by, manual=False, error="Sheet thay đổi nhiều / thiếu tab — bấm Đọc lại để áp dụng (" + "; ".join(refuse) + ")",
                  pending={"added": len(plan["add"]), "closed": len(plan["close"]), "changed": len(plan["change"])})
        _save_st(st)
        return st
    warned = [r for rows in parsed.values() for r in rows if r["warn"]]
    st = {"at": at, "ok_at": at, "by": by, "error": "; ".join(problems), "added": len(plan["add"]), "closed": len(plan["close"]),
          "changed": len(plan["change"]), "unchanged": len(plan["same"]), "warn": len(warned),
          "warns": dict(Counter(w for r in warned for w in r["warn"])), "rows": n_open,
          "tabs": {s: tabs.get(s) or "" for s in SRCS}, "manual": bool(manual)}
    _save_st(st)
    if plan["add"] or plan["change"] or plan["close"] or plan["touch"]:
        _ALIAS.clear()
        backup.save()
        live.emit("gifts")
    return st


def _spawn(fn):
    threading.Thread(target=fn, daemon=True, name="gift-rules-sync").start()


def autosync():
    """Bộ lập lịch gọi mỗi 5 phút: có link file, lần đọc trước cũ hơn auto_min phút, đang 7h–21h (giờ VN) → đọc nền
    (sync_rules(manual=False)), mỗi lúc một luồng. Không bao giờ ném lỗi."""
    try:
        if not sheet_id():
            return
        t = work.now()
        if not 7 <= t.hour <= 21:
            return
        last = _st().get("at")
        try:
            if last and datetime.fromisoformat(str(last)[:16]) > t - timedelta(minutes=cfg()["auto_min"]):
                return
        except ValueError:
            pass
        if not _auto_lock.acquire(blocking=False):
            return
    except Exception:
        log.exception("tự đọc luật quà tặng: kiểm tra lịch lỗi")
        return

    def run():
        try:
            sync_rules(AUTO_BY, manual=False)
        except Exception as e:                       # lỗi đã ghi vào trạng thái (gift_rules_sync)
            log.warning("tự đọc luật quà tặng: %s", e)
        finally:
            _auto_lock.release()
    try:
        _spawn(run)
    except Exception:
        _auto_lock.release()
        log.exception("tự đọc luật quà tặng: không mở được luồng")


# ---------------------------------------------------------------------------
# Sửa tay + nạp luật cho ngày chấm
# ---------------------------------------------------------------------------
def _fixes(con):
    out = {}
    for r in con.execute("SELECT fkey, data FROM gift_fixes").fetchall():
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        if isinstance(d, dict):
            out[r["fkey"]] = d
    return out


def fixes():
    """{fkey: data} của mọi sửa tay (row:<rkey> / block:<khối>)."""
    with db.cursor() as con:
        return _fixes(con)


def _pos(v, label):
    try:
        x = float(str(v).strip().replace(",", "."))
    except ValueError:
        raise HTTPException(400, f"{label} phải là số")
    if not 0 < x <= 1_000_000:
        raise HTTPException(400, f"{label} phải lớn hơn 0")
    return int(x) if x.is_integer() else x


def _clean_row_fix(rkey, d):
    r = db.one("SELECT text FROM gift_rules WHERE rkey=? ORDER BY (valid_to IS NULL) DESC, id DESC LIMIT 1", (rkey,))
    if not r:
        raise HTTPException(404, "Không thấy dòng luật này — bấm Đọc lại sheet rồi sửa lại")
    out = {}
    for k, label in (("n", "Số lượng mua (N)"), ("m", "Số quà (M)")):
        if d.get(k) not in (None, ""):
            out[k] = _pos(d[k], label)
    for k in ("gift_code", "buy_code"):
        if d.get(k) not in (None, ""):
            c = _codes(d[k])
            if len(c) != 1:
                raise HTTPException(400, "Mã hàng chưa đúng (một mã KiotViet, ví dụ SP000123)")
            out[k] = c[0]
    if d.get("off"):
        out["off"] = 1
    if not out:
        return None                                 # không còn gì để sửa → bỏ sửa tay
    out["text"] = _cell(d["text"]) if d.get("text") is not None else (r["text"] or "")
    return out


def _clean_block_fix(block, d):
    if not db.one("SELECT 1 x FROM gift_rules WHERE block=? LIMIT 1", (block,)):
        raise HTTPException(404, "Không thấy nhóm quà này — bấm Đọc lại sheet rồi sửa lại")
    grp, st = {}, {}
    for k, v in (d.get("grp") or {}).items() if isinstance(d.get("grp"), dict) else ():
        g = str(v or "").strip().upper()
        if g not in GRPS:
            raise HTTPException(400, "Nhóm quà là một chữ cái A–Z (VD A, B, C)")
        if str(k).strip():
            grp[str(k).strip()] = g
    for k, v in (d.get("set") or {}).items() if isinstance(d.get("set"), dict) else ():
        lbl = _cell(v).replace("\n", " ")[:40]
        if lbl and str(k).strip():
            st[str(k).strip()] = lbl
    ok = 1 if d.get("ok") else 0
    if not grp and not st and not ok:
        return None
    return {"grp": grp, "set": st, "ok": ok}


def set_fix(fkey, data, by="", note=""):
    """Kế toán sửa trong CRM. "row:<rkey>" {n, m, gift_code, buy_code, off, text} (text mặc định = chữ chương trình hiện tại
    của dòng); "block:<khối>" {grp: {mã quà / tên bộ: "A".."D"}, set: {mã quà: tên bộ}, ok: 1}. data None = bỏ sửa tay.
    Sai dữ liệu → HTTPException 400 / 404 bằng tiếng Việt."""
    kind, _, key = str(fkey or "").strip().partition(":")
    key = key.strip()
    if kind not in ("row", "block") or not key:
        raise HTTPException(400, "Khoá sửa không hợp lệ (row:<dòng luật> hoặc block:<nhóm quà>)")
    fk = f"{kind}:{key}"
    if data is not None and not isinstance(data, dict):
        raise HTTPException(400, "Dữ liệu sửa không hợp lệ")
    clean = None if data is None else (_clean_row_fix(key, data) if kind == "row" else _clean_block_fix(key, data))
    with db.cursor() as con:
        if clean is None:
            con.execute("DELETE FROM gift_fixes WHERE fkey=?", (fk,))
        else:
            con.execute("""INSERT INTO gift_fixes(fkey,data,note,updated,updated_by) VALUES(?,?,?,?,?)
                           ON CONFLICT(fkey) DO UPDATE SET data=excluded.data, note=excluded.note, updated=excluded.updated,
                           updated_by=excluded.updated_by""",
                        (fk, json.dumps(clean, ensure_ascii=False), _cell(note), _now_iso(), by or ""))
    backup.save()


def _order(x):
    return (0 if x["src"] == "hang" else 1, x.get("sheet_row") or 0, x.get("id") or 0)


def _row_fix(x, fx):
    w = set(x["warn"]) - FIX_CLEARS
    if fx.get("buy_code"):
        x["buy_code"] = fx["buy_code"]
        w.discard("thieu_ma_mua")
    if fx.get("gift_code"):
        x["gift_code"] = fx["gift_code"]
        w.discard("thieu_ma_qua")
    for k in ("n", "m"):
        if fx.get(k) is not None:
            x[k] = _num(fx[k])
    if x["state"] == "manual" and x["n"] and x["m"] and (fx.get("n") is not None or fx.get("m") is not None):
        x["state"] = "on"
    if fx.get("off"):
        x["state"] = "off"
    x["warn"], x["fixed"] = list(w), True


def _letters():
    """A, B, …, Z, AA, AB … (tên nhóm quà tự đặt)."""
    k = 0
    while True:
        s, n = "", k
        while True:
            s = chr(65 + n % 26) + s
            n = n // 26 - 1
            if n < 0:
                break
        yield s
        k += 1


_MUA = re.compile(r"\bmua\s*\d*\s*(?:cap|thung)?\b")


def _phrase(p):
    """Một vế chữ chương trình → tên quà: bỏ "mua N", "tặng", số lượng đầu vế. "mua 1 tang 1 u toc 120ml" → "u toc 120ml"."""
    p = _MUA.sub(" ", p)
    p = re.sub(r"\btang\b", " ", p)
    p = re.sub(r"^\s*\d+(?:[.,]\d+)?\s*", "", p.strip())
    return re.sub(r"\s+", " ", p).strip(" .,;:-")


def _structure(text, names):
    """Cách tặng nhiều quà của một hàng theo chữ chương trình. names = {khoá quà: tên quà} (≥ 2 quà).
    Xuống dòng / "hoặc" = các phương án chọn 1; "+" = tặng kèm (một bộ); "/" trong một vế = chọn 1 trong vế đó.
      "Mua 1 Tặng 1 Ủ Tóc 120ml+ Hộp Quà Trong\\nMua 1 Tặng 1 sữa tắm" → (Ủ Tóc + Hộp Quà) hoặc Sữa tắm: cùng nhóm, bộ "Ủ Tóc + Hộp";
      "Mua Tặng 1 Test 50ml /Gội 300ml + Hộp Quà" → (Test hoặc Gội 300ml) + Hộp: Test, Gội nhóm 0 (chọn 1), Hộp nhóm 1 (tặng thêm);
      "Mua 1 tặng 1 test" cho 2 mã test → chọn 1 trong 2 mã.
    → {khoá quà: (số thứ tự nhóm, tên bộ)}; không ghép được quà với chữ (thiếu tên, trùng nghĩa) → None (để quản lý xác nhận)."""
    alts = []
    for a in (y for x in str(text or "").split("\n") for y in re.split(r"\bhoac\b", _fold(x))):
        comps = [[o for o in (_phrase(x) for x in c.split("/")) if o] for c in a.split("+")]
        comps = [c for c in comps if c]
        if comps:
            alts.append(comps)
    phrases = [(ai, ci, o) for ai, comps in enumerate(alts) for ci, opts in enumerate(comps) for o in opts]
    if len(phrases) <= 1:
        return {k: (0, k) for k in names} if phrases else None
    pts = [gc.ptoks(o) for _, _, o in phrases]
    pick = {}
    for k, nm in names.items():
        gt, gs = gc.ptoks(gc.note_name(nm))
        sc = []
        for pt, ps in pts:
            s = len(pt & gt) / len(pt) if pt else 0.0
            if ps and gs:
                s = s + 0.5 if ps & gs else s - 1
            sc.append(s)
        best = max(sc)
        if best <= 0 or sc.count(best) > 1:
            return None
        pick[k] = phrases[sc.index(best)]
    if len(alts) == 1:                              # một phương án: mỗi vế "+" một nhóm (tặng kèm), "/" trong vế = chọn 1
        return {k: (ci, k) for k, (_, ci, _) in pick.items()}
    out, members = {}, defaultdict(list)
    for k, (ai, _, _) in pick.items():              # nhiều phương án (chọn 1): cùng nhóm, mỗi phương án nhiều vế là một bộ
        comps = alts[ai]
        if len(comps) > 1 and any(len(c) > 1 for c in comps):
            return None
        members[ai].append(k)
    for ai, ks in members.items():
        lbl = "Bộ " + " + ".join(gc.note_name(names[k]) or k for k in ks) if len(alts[ai]) > 1 and len(ks) > 1 else None
        for k in ks:
            out[k] = (0, lbl or k)
    return out


def _auto(xs):
    """Cách tặng mặc định của một khối khi quản lý chưa sửa nhóm quà (đặt grp / set cho từng dòng) → True nếu hiểu được hết.
    Tab độc quyền: mỗi quà là một chương trình riêng — các quà của cùng hàng mua tặng chồng, không chia nhau số mua (như kế toán:
    10 kem → 2 bông tắm (5:1) và 3 hộp quà (3:1)). Tab các hãng: mỗi chữ chương trình riêng là một chương trình; một chữ cho nhiều quà
    thì đọc "+" / "/" / xuống dòng (_structure); không đọc được thì các quà chọn 1, chia nhau số mua và cần xác nhận (False)."""
    let, ok = _letters(), True

    def letter(L, k):
        if k not in L:
            L[k] = next(let)
        return L[k]
    if xs and xs[0]["src"] == "dq":
        L = {}
        for x in xs:
            gk = x["gift_code"] or x["rkey"]
            x["grp"], x["set"] = letter(L, gk), gk
        return True
    grp = defaultdict(list)
    for x in xs:
        grp[(x["buy_code"] or x["rkey"].split("|")[1], x["text"] or "")].append(x)
    for (_, text), rs in grp.items():
        names = {}
        for x in rs:
            if x["state"] in ("on", "manual"):
                names.setdefault(x["gift_code"] or x["rkey"], x["gift_name"] or x["gift_code"] or "")
        st = _structure(text, names) if len(names) > 1 else {k: (0, k) for k in names}
        if st is None:
            ok = False
            st = {k: (0, k) for k in names}
        L = {}
        for x in rs:
            gk = x["gift_code"] or x["rkey"]
            ci, lbl = st.get(gk, (("x", gk), gk))
            x["grp"], x["set"] = letter(L, ci), lbl
    return ok


def _rules(rows, F):
    out = []
    for r in rows:
        x = {k: r[k] for k in _RULE}
        x["n"], x["m"], x["warn"], x["fixed"] = _num(x["n"]), _num(x["m"]), _wl(x["warn"]), False
        fx = F.get("row:" + x["rkey"])
        if fx:
            if (fx.get("text") or "") == (x["text"] or ""):
                _row_fix(x, fx)
            else:                                   # Thu mua đã sửa chữ chương trình sau lần sửa tay → bỏ qua, báo xem lại
                x["warn"].append("sua_tay_cu")
        out.append(x)
    out.sort(key=_order)
    blk = defaultdict(list)
    for x in out:
        blk[x["block"]].append(x)
    for b, xs in blk.items():
        bf = F.get("block:" + b) or {}
        need = defaultdict(set)
        for x in xs:
            if x["state"] in ("on", "manual"):
                need[x["buy_code"] or x["rkey"].split("|")[1]].add(x["gift_code"] or x["rkey"])
        multi = any(len(v) > 1 for v in need.values())
        if not bf:                                  # chưa sửa nhóm quà: CRM tự hiểu cách tặng (auto) — xem _auto
            ok = _auto(xs)
            for x in xs:
                x["ok"], x["auto"] = ok or not multi, multi and ok
            continue
        G = {_nk(k): str(v).upper() for k, v in (bf.get("grp") or {}).items() if str(v).upper() in GRPS}
        S = {_nk(k): _cell(v).replace("\n", " ") for k, v in (bf.get("set") or {}).items() if _cell(v)}
        ok, labels, grp = bool(bf.get("ok")), {}, {}
        for x in xs:
            gk = x["gift_code"] or x["rkey"]
            lbl = S.get(_nk(gk)) or gk
            x["set"] = labels.setdefault(_nk(lbl), lbl)     # cùng tên bộ (không phân biệt hoa thường) = một bộ
        for x in xs:                                # cả bộ một nhóm: lấy nhóm khai báo đầu tiên của bộ
            g = G.get(_nk(x["gift_code"] or x["rkey"])) or G.get(_nk(x["set"]))
            if g:
                grp.setdefault(x["set"], g)
        for x in xs:
            x["grp"] = grp.get(x["set"], "A")
            x["ok"], x["auto"] = ok or not multi, False
            if ok and "nhieu_qua" in x["warn"]:
                x["warn"].remove("nhieu_qua")
    for x in out:
        x["warn"] = sorted(set(x["warn"]))
    return out


def load(day=None):
    """Luật để chấm hoá đơn của ngày `day` (ISO, None = hôm nay giờ VN), đã áp sửa tay.
    {"active": phiên bản còn hiệu lực ngày đó, "expired": bản mới nhất của mỗi rkey đã hết trước ngày đó (không còn bản chạy)}.
    Mỗi Rule = cột gift_rules + grp ("A" mặc định: các quà cùng nhóm chia nhau số mua; khác nhóm cộng chồng),
    set (tên bộ: quà cùng bộ tặng cùng lúc, mặc định = mã quà hoặc rkey), ok (khối đã xác nhận hoặc mỗi hàng ≤ 1 quà),
    fixed (đã áp sửa dòng); state thêm "off" khi kế toán tắt dòng."""
    d = _day(day)
    with db.cursor() as con:
        now_rows = con.execute("""SELECT * FROM gift_rules WHERE (valid_from IS NULL OR valid_from<=?)
                                  AND (valid_to IS NULL OR valid_to>=?) ORDER BY id""", (d, d)).fetchall()
        old_rows = con.execute("SELECT * FROM gift_rules WHERE valid_to<? ORDER BY valid_to, id", (d,)).fetchall()
        F = _fixes(con)
    act = {r["rkey"]: r for r in now_rows}         # một rkey một bản trong ngày (phòng dữ liệu lệch): bản mới nhất
    exp = {}
    for r in old_rows:
        if r["rkey"] not in act:
            exp[r["rkey"]] = r
    return {"active": _rules(act.values(), F), "expired": _rules(exp.values(), F)}


_STATE_RANK = {"on": 0, "manual": 1, "off": 2, "ended": 3, "not_started": 4}


def blocks(rules):
    """Gom luật theo khối cho giao diện (Luật tặng › Sửa nhóm quà): [{block, src, brand, title, buys: [{code, name, n}],
    gifts: [{key, code, name, m, grp, set, active, state}], rows, multi (có hàng ≥ 2 quà), ok, confirmed, needs_confirm}].
    n / m = tỉ lệ chung của hàng / quà trong khối, khác nhau theo cặp thì None (xem từng dòng)."""
    B, out = {}, []
    for r in rules:
        b = B.get(r["block"])
        if b is None:
            b = B[r["block"]] = {"block": r["block"], "src": r["src"], "brand": r.get("brand") or "", "title": "", "buys": {},
                                 "gifts": {}, "rows": 0, "_ok": True, "_need": defaultdict(set)}
            out.append(b)
        b["rows"] += 1
        bk = r.get("buy_code") or r["rkey"].split("|")[1]
        gk = r.get("gift_code") or r["rkey"]
        y = b["buys"].setdefault(bk, {"code": r.get("buy_code") or "", "name": r.get("buy_name") or "", "_n": set()})
        z = b["gifts"].setdefault(gk, {"key": gk, "code": r.get("gift_code") or "", "name": r.get("gift_name") or "",
                                       "grp": r.get("grp") or "A", "set": r.get("set") or gk, "_m": set(), "_st": set()})
        z["_st"].add(r.get("state"))
        if r.get("state") in ("on", "manual"):
            y["_n"].add(r.get("n"))
            z["_m"].add(r.get("m"))
            b["_need"][bk].add(gk)
        b["_ok"] = b["_ok"] and bool(r.get("ok", True))
        b["_auto"] = b.get("_auto", False) or bool(r.get("auto"))
    for b in out:
        multi, ok, auto = any(len(v) > 1 for v in b.pop("_need").values()), b.pop("_ok"), b.pop("_auto")
        buys = list(b["buys"].values())
        b["title"] = b["brand"] if b["src"] == "dq" and b["brand"] else (buys[0]["name"] or buys[0]["code"]) if buys else b["block"]
        b["buys"] = [{"code": y["code"], "name": y["name"], "n": next(iter(y["_n"])) if len(y["_n"]) == 1 else None} for y in buys]
        b["gifts"] = [{"key": z["key"], "code": z["code"], "name": z["name"], "m": next(iter(z["_m"])) if len(z["_m"]) == 1 else None,
                       "grp": z["grp"], "set": z["set"], "active": bool(z["_st"] & {"on", "manual"}),
                       "state": min(z["_st"], key=lambda s: _STATE_RANK.get(s, 9))} for z in b["gifts"].values()]
        b.update(multi=multi, ok=ok or not multi, confirmed=multi and ok and not auto, needs_confirm=multi and not ok,
                 auto=multi and ok and auto)
    return out


def needs_review(r):
    """Dòng luật (đã nạp qua load) cần người xem: chưa đọc được tỉ lệ (xem tay) hoặc đang chạy mà còn cảnh báo."""
    return r["state"] == "manual" or r["state"] == "on" and bool(set(r["warn"]) - INFO_WARN)


def last_sync():
    """Kết quả lần đọc file luật gần nhất (meta gift_rules_sync), không kèm số dòng — nhẹ, cho trang Cài đặt."""
    return _st()


def status():
    """Trạng thái lần đọc gần nhất (meta gift_rules_sync: at, by, error, added, closed, changed, unchanged, warn…)
    + configured (đã dán link), rows (số dòng luật đang chạy), review (dòng đang chạy cần xem: xem tay / còn cảnh báo)."""
    s = _st()
    act = [r for r in load()["active"] if r["valid_to"] is None]
    s.update(configured=bool(sheet_id()), rows=len(act), review=sum(1 for r in act if needs_review(r)))
    return s


# ---------------------------------------------------------------------------
# Mã tương đương: mã cũ trong file luật ↔ mã đang bán (thường là bản "Mẫu Mới" — sheet quên đổi mã)
#   Tự dò (detect_aliases, hàm thuần): mã hàng mua trong luật đã ngừng kinh doanh / không bán ALIAS_DAYS ngày ↔ mã đang bán có tên giống
#   nhất (không phụ thuộc thứ tự từ, bỏ "Mẫu Mới", dung tích, quy cách, VAT; KCN = Kem Chống Nắng, HAB5 = HA B5…); chỉ nhận khi giống
#   ≥ ALIAS_MIN, hơn cặp thứ hai ≥ ALIAS_GAP và cùng nhóm hàng. Dòng luật chỉ có tên (thiếu mã) ↔ mã đang bán duy nhất có đủ các từ của
#   tên (và tên thương hiệu của khối độc quyền). Quản lý bỏ cặp sai / thêm cặp tay (meta gift_alias, sao lưu cùng cài đặt).
#   Áp dụng (with_aliases): luật ghi cho mã nào cũng áp cho mã kia, cả hai chiều, mọi ngày — kết quả ghi rõ "khớp qua mã cũ".
# ---------------------------------------------------------------------------
ALIAS_DAYS, ALIAS_MIN, ALIAS_GAP = 60, 0.75, 0.15
_ALIAS = {}                        # bộ nhớ đệm cặp mã (xoá khi đọc lại sheet / sửa cặp)
_ALIAS_TTL = 600


def alias_cfg():
    """meta gift_alias → {"add": [[mã cũ, mã mới]], "reject": [[mã cũ, mã mới]]} (mã cũ có thể là "ten:<tên>" của dòng thiếu mã)."""
    try:
        v = json.loads(db.get_meta("gift_alias") or "{}")
    except ValueError:
        v = {}
    v = v if isinstance(v, dict) else {}
    out = {}
    for k in ("add", "reject"):
        out[k] = [[str(x[0]), str(x[1])] for x in v.get(k) or () if isinstance(x, (list, tuple)) and len(x) == 2 and x[0] and x[1]]
    return out


def detect_aliases(rule_buys, prods, last, today, days=ALIAS_DAYS):
    """Hàm thuần. rule_buys = [{"key", "code", "name", "brand"}] (hàng mua trong luật; code "" = dòng chỉ có tên, key = "ten:…");
    prods = {mã: {"name", "active", "cat"}}; last = {mã: ngày bán có tiền gần nhất "YYYY-MM-DD"}; today = date.
    → [{"old", "new", "old_name", "new_name", "score", "how": "ma_cu" | "ten"}]."""
    cutoff = (today - timedelta(days=days)).isoformat()
    fresh = {c: gc.ptoks(p.get("name")) for c, p in prods.items() if p.get("active", True) and (last.get(c) or "") >= cutoff}
    out, seen = [], set()
    listed = {rb.get("code") for rb in rule_buys if rb.get("code")}
    by_name = defaultdict(list)                     # mã đang bán chưa có trong luật, theo tên đã chuẩn hoá (bản móp, bản đóng gói khác…)
    for c, (ft, fs) in fresh.items():
        if c not in listed and ft:
            by_name[(frozenset(ft), frozenset(fs))].append(c)
    for rb in rule_buys:                            # 1) mã trong luật ↔ mã đang bán trùng hẳn tên (bỏ Mẫu Mới, móp, quy cách, VAT)
        o = rb.get("code") or ""
        p = prods.get(o)
        if not o or p is None or ("same", o) in seen:
            continue
        seen.add(("same", o))
        ot, os_ = gc.ptoks(p.get("name"))
        for c in by_name.get((frozenset(ot), frozenset(os_)), ()):
            if c != o and (not p.get("cat") or not prods[c].get("cat") or p["cat"] == prods[c]["cat"]):
                out.append({"old": o, "new": c, "old_name": p.get("name") or "", "new_name": prods[c].get("name") or "",
                            "score": 1.0, "how": "cung_ten"})
    for rb in rule_buys:                            # 2) mã cũ trong luật (ngừng kinh doanh / lâu không bán) ↔ mã đang bán giống nhất
        o = rb.get("code") or ""
        key = o or rb.get("key") or ""
        if not key or key in seen:
            continue
        seen.add(key)
        if o:
            p = prods.get(o)
            if p is None or (p.get("active", True) and (last.get(o) or "") >= cutoff):
                continue                            # mã không có trên KiotViet / vẫn đang bán: không phải mã cũ
            ot = [gc.ptoks(p.get("name"))] + ([gc.ptoks(rb["name"])] if rb.get("name") else [])
            sc = sorted(((max(gc.psim(t, ft) for t in ot), c) for c, ft in fresh.items()
                         if c != o and (not p.get("cat") or not prods[c].get("cat") or p["cat"] == prods[c]["cat"])), reverse=True)
            if not sc or sc[0][0] < ALIAS_MIN:
                continue
            top = [x for x in sc if x[0] >= sc[0][0] - 0.01]
            if len(top) > 1 and (sc[0][0] < 0.95 or len(top) > 3):
                continue                            # nhiều mã giống ngang nhau: chỉ nhận khi tên trùng hẳn (bản thường + bản móp…)
            rest = sc[len(top)] if len(sc) > len(top) else None
            if rest is not None and rest[0] > sc[0][0] - ALIAS_GAP:
                continue
            for s, c in top:
                out.append({"old": o, "new": c, "old_name": p.get("name") or rb.get("name") or "",
                            "new_name": prods[c].get("name") or "", "score": round(s, 2), "how": "ma_cu"})
        else:
            rt = gc.ptoks(rb.get("name"))[0]
            bt = gc.ptoks(rb.get("brand"))[0]
            if len(rt) < 2:
                continue
            hit = [c for c, (ft, _) in fresh.items() if rt <= ft and bt <= ft]
            if len(hit) == 1:
                out.append({"old": key, "new": hit[0], "old_name": rb.get("name") or "", "new_name": prods[hit[0]].get("name") or "",
                            "score": 1.0, "how": "ten"})
    uniq = {}
    for x in out:
        uniq.setdefault((x["old"], x["new"]), x)
    return list(uniq.values())


SUGGEST_MIN, SUGGEST_TOP = 0.6, 3


def suggest_aliases(rule_buys, prods, last, sold, today, skip=(), days=ALIAS_DAYS):
    """Hàm thuần. Gợi ý cặp mã cho quản lý bấm "Dùng cặp này" (không tự áp): mã hàng mua trong luật đã ngừng bán / lâu không bán ↔ mã
    đang bán cùng nhóm hàng, chưa có trong file luật, tên giống ≥ SUGGEST_MIN (tên khác chữ nên không tự ghép được, VD "Curcumin" ↔
    "Turmeric"); mỗi mã cũ tối đa SUGGEST_TOP gợi ý, giống nhiều trước. sold = {mã: SL bán có tiền ALIAS_DAYS ngày}; skip = cặp
    (cũ, mới) đã áp / đã bỏ. → [{"old", "new", "old_name", "new_name", "score", "sold"}]."""
    cutoff = (today - timedelta(days=days)).isoformat()
    listed = {rb.get("code") for rb in rule_buys if rb.get("code")}
    fresh = {c: gc.ptoks(p.get("name")) for c, p in prods.items()
             if c not in listed and p.get("active", True) and (last.get(c) or "") >= cutoff}
    skip, out, seen = set(map(tuple, skip)), [], set()
    for rb in rule_buys:
        o = rb.get("code") or ""
        p = prods.get(o)
        if not o or o in seen or p is None or (p.get("active", True) and (last.get(o) or "") >= cutoff):
            continue
        seen.add(o)
        ot = gc.ptoks(p.get("name"))
        sc = sorted(((gc.psim(ot, ft), c) for c, ft in fresh.items() if (o, c) not in skip and (c, o) not in skip
                     and (not p.get("cat") or not prods[c].get("cat") or p["cat"] == prods[c]["cat"])), key=lambda x: (-x[0], x[1]))
        for s, c in [x for x in sc if x[0] >= SUGGEST_MIN][:SUGGEST_TOP]:
            out.append({"old": o, "new": c, "old_name": p.get("name") or rb.get("name") or "", "new_name": prods[c].get("name") or "",
                        "score": round(s, 2), "sold": gc._n(sold.get(c, 0))})
    return out


def _alias_inputs():
    rb = [{"key": r["rkey"].split("|")[1], "code": r["buy_code"] or "", "name": r["buy_name"] or "",
           "brand": r["brand"] if r["src"] == "dq" else ""}
          for r in db.rows("SELECT rkey, src, buy_code, buy_name, brand FROM gift_rules WHERE state IN ('on','manual') ORDER BY id")]
    prods = {}
    for r in db.rows("SELECT code, name, is_active, category_name FROM products WHERE code IS NOT NULL AND code<>''"):
        prods[_nk(r["code"])] = {"name": r["name"] or "", "active": r["is_active"] is None or bool(r["is_active"]),
                                 "cat": r["category_name"] or ""}
    since = (work.now().date() - timedelta(days=ALIAS_DAYS)).isoformat()
    last, sold = {}, {}
    for r in db.rows("""SELECT UPPER(TRIM(d.product_code)) c, MAX(i.purchase_date) d,
                               SUM(CASE WHEN i.purchase_date >= ? THEN d.quantity ELSE 0 END) q
                        FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
                        WHERE d.sub_total>0 AND i.status IN (1,3) GROUP BY 1""", (since,)):
        last[r["c"]], sold[r["c"]] = (r["d"] or "")[:10], r["q"] or 0
    return rb, prods, last, sold


def aliases():
    """{"pairs": cặp đang áp [{old, new, old_name, new_name, score, how, auto, rules}], "rejected": cặp quản lý đã bỏ}. Có bộ nhớ đệm."""
    n = db.one("SELECT COUNT(*) n, COALESCE(MAX(id),0) m FROM gift_rules") or {}
    k = (work.now().date().isoformat(), db.get_meta("gift_alias") or "", n.get("n"), n.get("m"))
    hit = _ALIAS.get("v")
    if hit and hit[0] == k and hit[1] > time.monotonic():
        return hit[2]
    rb, prods, last, sold = _alias_inputs()
    A = alias_cfg()
    rej = {tuple(x) for x in A["reject"]}
    auto = [dict(x, auto=True) for x in detect_aliases(rb, prods, last, work.now().date()) if (x["old"], x["new"]) not in rej]
    names = {x["key"]: x["name"] for x in rb}
    have = {(x["old"], x["new"]) for x in auto}
    man = [{"old": o, "new": nw, "old_name": (prods.get(o) or {}).get("name") or names.get(o, ""),
            "new_name": (prods.get(nw) or {}).get("name") or "", "score": None, "how": "tay", "auto": False}
           for o, nw in A["add"] if (o, nw) not in have and (o, nw) not in rej]
    used = Counter(x["key"] for x in rb)
    pairs = [dict(x, rules=used.get(x["old"], 0)) for x in auto + man]
    skip = rej | {(x["old"], x["new"]) for x in pairs}
    out = {"pairs": pairs, "rejected": [{"old": o, "new": nw, "old_name": (prods.get(o) or {}).get("name") or names.get(o, ""),
                                         "new_name": (prods.get(nw) or {}).get("name") or ""} for o, nw in A["reject"]],
           "suggest": [dict(x, rules=used.get(x["old"], 0)) for x in suggest_aliases(rb, prods, last, sold, work.now().date(), skip)]}
    _ALIAS["v"] = (k, time.monotonic() + _ALIAS_TTL, out)
    return out


def set_alias(old, new, action, by=""):
    """Quản lý sửa cặp mã: action "add" (thêm cặp tay), "reject" (không phải cùng hàng — bỏ cặp tự dò / cặp tay), "restore" (dùng lại
    cặp đã bỏ). Sai dữ liệu → HTTPException 400."""
    o = str(old or "").strip()
    o = o if o.startswith("ten:") else _nk(o)
    n = _nk(new)
    if not o or not n or o == n:
        raise HTTPException(400, "Nhập mã cũ trong file luật và mã đang bán (hai mã khác nhau)")
    if action not in ("add", "reject", "restore"):
        raise HTTPException(400, "Thao tác không hợp lệ")
    if action == "add":
        listed = {_nk(r["buy_code"]) for r in db.rows("SELECT buy_code FROM gift_rules WHERE state IN ('on','manual') AND valid_to IS NULL")}
        listed |= {r["rkey"].split("|")[1] for r in db.rows("SELECT rkey FROM gift_rules WHERE COALESCE(buy_code,'')='' AND valid_to IS NULL")}
        if o not in listed and n in listed and not o.startswith("ten:"):
            o, n = n, o                             # nhập ngược hai ô: mã có trong file luật là "mã cũ"
        if o not in listed:
            raise HTTPException(400, f"Mã {o} không có ở cột mã hàng mua của file luật (luật đang chạy) — ô đầu là mã trong file luật")
        if not db.one("SELECT 1 x FROM products WHERE UPPER(TRIM(code))=?", (n,)):
            raise HTTPException(400, f"Không thấy mã {n} trên KiotViet")
    A = alias_cfg()
    pair = [o, n]
    A["add"] = [x for x in A["add"] if x != pair]
    A["reject"] = [x for x in A["reject"] if x != pair]
    if action == "add":
        A["add"].append(pair)
    elif action == "reject":
        A["reject"].append(pair)
    db.set_meta("gift_alias", json.dumps(A, ensure_ascii=False))
    _ALIAS.clear()
    log.info("cặp mã hàng tặng %s %s → %s (%s)", action, o, n, by)
    backup.save()


def with_aliases(R, pairs):
    """Luật của ngày (load) + bản sao luật cho mã tương đương: dòng ghi mã cũ áp cho mã mới và ngược lại (mọi ngày, kể cả trước khi
    sheet đổi mã). Bản sao: id "<id>~<mã>", buy_code = mã kia, alias_of = mã ghi trên sheet (dòng chỉ có tên: "chưa có mã: <tên>")."""
    eq = defaultdict(set)
    for p in pairs or ():
        eq[p["old"]].add(p["new"])
        eq[p["new"]].add(p["old"])
    if not eq:
        return R

    def key(r):                                     # mã hàng mua; dòng chỉ có tên → "ten:<tên>" như trong rkey
        return _nk(r.get("buy_code")) or (str(r.get("rkey") or "").split("|") + ["", ""])[1]

    act = list(R.get("active") or [])
    have = {(r.get("block"), key(r), _nk(r.get("gift_code"))) for r in act}
    extra = []
    for r in act:
        for other in sorted(eq.get(key(r), ())):
            kk = (r.get("block"), other, _nk(r.get("gift_code")))
            if other.startswith("ten:") or kk in have:
                continue                            # chỉ áp sang mã thật; mã kia đã có dòng riêng thì giữ dòng đó
            have.add(kk)
            extra.append(dict(r, id=f"{r.get('id')}~{other}", buy_code=other,
                              alias_of=_nk(r.get("buy_code")) or f"chưa có mã: {r.get('buy_name') or ''}".strip()))
    return {**R, "active": act + extra}


# ---------------------------------------------------------------------------
# Thay đổi luật gần đây (phiên bản theo ngày): "Chương trình mới — áp dụng từ hôm nay" (mặc định, giữ lịch sử) hoặc
# "Sửa nhầm trong file — áp dụng cho cả các ngày trước" (backdate: dòng mới lấy valid_from của dòng cũ, dòng cũ xoá khỏi lịch sử).
# ---------------------------------------------------------------------------
CHANGE_DAYS = 30


def _rule_brief(r):
    return {"id": r["id"], "src": r["src"], "sheet_row": r["sheet_row"], "buy_code": r["buy_code"] or "", "buy_name": r["buy_name"] or "",
            "gift_code": r["gift_code"] or "", "gift_name": r["gift_name"] or "", "n": _num(r["n"]), "m": _num(r["m"]),
            "text": r["text"] or "", "state": r["state"], "valid_from": r["valid_from"], "valid_to": r["valid_to"]}


def changes(days=CHANGE_DAYS):
    """Các thay đổi do đọc sheet trong `days` ngày gần đây, chưa áp cho ngày trước:
    [{key, kind: change (đổi tỉ lệ / chữ) | replace (dòng sheet đổi mã → dòng mới thay dòng cũ) | add | close, day, new, old}]."""
    since = (work.now().date() - timedelta(days=days)).isoformat()
    rows = [dict(r) for r in db.rows("SELECT * FROM gift_rules WHERE valid_from>=? OR valid_to>=? ORDER BY id", (since, since))]
    new = [r for r in rows if r["valid_from"] and r["valid_from"] >= since]
    old = [r for r in rows if r["valid_to"] and r["valid_to"] >= since]
    used, out = set(), []
    for b in new:
        prev = (date.fromisoformat(b["valid_from"]) - timedelta(days=1)).isoformat()
        a = next((r for r in old if r["id"] not in used and r["id"] != b["id"] and r["rkey"] == b["rkey"]
                  and r["valid_to"] in (prev, b["valid_from"])), None)
        kind = "change" if a else ""
        if not a:                                   # cùng dòng sheet, cùng quà (hoặc cùng hàng mua), đổi mã → dòng mới thay dòng cũ
            a = next((r for r in old if r["id"] not in used and r["src"] == b["src"] and r["sheet_row"] == b["sheet_row"]
                      and r["valid_to"] == b["valid_from"] and r["rkey"] != b["rkey"]
                      and (_nk(r["gift_code"]) == _nk(b["gift_code"]) or _nk(r["buy_code"]) == _nk(b["buy_code"]))), None)
            kind = "replace" if a else "add"
        if a:
            used.add(a["id"])
        out.append({"key": f"{kind}:{b['id']}" + (f":{a['id']}" if a else ""), "kind": kind, "day": b["valid_from"],
                    "new": _rule_brief(b), "old": _rule_brief(a) if a else None})
    open_keys = {r["rkey"] for r in rows if r["valid_to"] is None}
    for a in old:
        if a["id"] in used or a["rkey"] in open_keys:
            continue
        out.append({"key": f"close:{a['id']}", "kind": "close", "day": a["valid_to"], "new": None, "old": _rule_brief(a)})
    out.sort(key=lambda x: (x["day"] or "", x["key"]), reverse=True)
    return out


def backdate(keys, by=""):
    """Quản lý chọn "Sửa nhầm trong file — áp dụng cho cả các ngày trước" cho các thay đổi `keys` (khoá trong changes(); "all" = tất cả).
    change / replace: dòng mới lấy valid_from của dòng cũ, dòng cũ xoá; add: dòng mới áp từ đầu (valid_from trống); close: xoá dòng
    (không áp cho ngày nào). → số thay đổi đã áp."""
    cur = {c["key"]: c for c in changes()}
    pick = list(cur) if keys == "all" else [k for k in (keys or ()) if k in cur]
    if not pick:
        raise HTTPException(400, "Không còn thay đổi nào để áp cho các ngày trước — bấm Đọc lại sheet rồi chọn lại")
    with db.cursor() as con:
        for k in pick:
            c = cur[k]
            if c["kind"] in ("change", "replace"):
                con.execute("UPDATE gift_rules SET valid_from=? WHERE id=?", (c["old"]["valid_from"], c["new"]["id"]))
                con.execute("DELETE FROM gift_rules WHERE id=?", (c["old"]["id"],))
            elif c["kind"] == "add":
                con.execute("UPDATE gift_rules SET valid_from=NULL WHERE id=?", (c["new"]["id"],))
            else:
                con.execute("DELETE FROM gift_rules WHERE id=?", (c["old"]["id"],))
    log.info("luật hàng tặng: %s thay đổi áp cho cả ngày trước (%s)", len(pick), by)
    _ALIAS.clear()
    backup.save()
    live.emit("gifts")
    return len(pick)
