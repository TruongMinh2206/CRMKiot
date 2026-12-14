"""Nhập dữ liệu cũ của trang Hỗ trợ khách từ 3 file Google Sheet đang theo dõi tay (tải về dạng .xlsx rồi tải lên CRM).

Mỗi file một bố cục; một lần hỗ trợ bắt đầu ở dòng có STT + ngày, các dòng sau (STT trống) là thêm quà / chi phí / khách.
  * store  — "SUPPORT KHÁCH TẠI ĐIỂM BÁN", tab THEO DÕI DS SAU SỰ KIỆN:
      STT | Ngày | Phụ trách | Khách | Mã SP | Tên SP | Nhóm hàng | SL | Giá | Thành tiền | Tổng | Chi phí phát sinh | Số tiền
  * gift   — "TẶNG QUÀ CHO KHÁCH TRẢI NGHIỆM", tab CHI PHÍ:
      STT | Ngày | Phụ trách | Khách | Tên SP | Nhóm hàng | SL | Giá | Thành tiền
  * office — "SỰ KIỆN MỜI KHÁCH LÊN VĂN PHÒNG KÝ HĐ", tab CHI PHÍ:
      STT | Ngày | Phụ trách | Khách | Người đi kèm | Tên SP | SL | Giá | Thành tiền | Chi tại VP | Tiền | Người chi | Chi ngoài VP | Tiền
Khách có mã KH… thì nối với KiotViet; chỉ có tên thì ghi tên (không tự đoán khách, tránh nối nhầm).
Doanh số không lấy từ sheet mà CRM tự tính lại từ hoá đơn KiotViet.
"""
import json
import re
from datetime import datetime

from . import db

TABS = {"store": "THEO DÕI DS SAU SỰ KIỆN", "gift": "CHI PHÍ", "office": "CHI PHÍ"}
# cột (đếm từ 0) của từng file
COLS = {"store": {"owner": 2, "cust": 3, "code": 4, "name": 5, "brand": 6, "qty": 7, "price": 8, "amt": 9, "costs": [(11, 12)]},
        "gift": {"owner": 2, "cust": 3, "name": 4, "brand": 5, "qty": 6, "price": 7, "amt": 8, "costs": []},
        "office": {"owner": 2, "cust": 3, "with": 4, "name": 5, "qty": 6, "price": 7, "amt": 8, "costs": [(9, 10), (12, 13)]}}
BRAND_ALIAS = {"wb": "Wonder Bath", "dmxl": "Dermaxilic", "nghe": "Nghệ"}


def _cell(row, i):
    return str(row[i]).strip() if i is not None and i < len(row) and row[i] is not None else ""


def _money(s):
    """'1.080.000' / '95.000' / '4.607.333' -> số; ô trống / chữ -> 0."""
    s = re.sub(r"[^\d]", "", str(s or ""))
    return float(s) if s else 0.0


def _qty(s):
    s = str(s or "").strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _day(s):
    m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})", s or "")
    if not m:
        return None
    try:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1))).strftime("%Y-%m-%d")
    except ValueError:
        return None


def _people(text, fallback=True):
    """Ô khách / người đi kèm -> danh sách {code, name}; bỏ số thứ tự, dòng ghi chú (lần gặp, số người, không đến)."""
    out, notes = [], []
    for part in re.split(r"[\n\r]+", text or ""):
        p = re.sub(r"^\s*\d+\s*[.)]\s*", "", part).strip(" -–\t")
        if not p:
            continue
        f = p.lower()
        if re.match(r"^(lần gặp|\d+\s*người|ca (sáng|chiều)\s*:?$)", f) or re.match(r"^(tặng|gửi tặng|sếp|mã đề xuất)", f):
            notes.append(p)
            continue
        if "không đến" in f or "không đi" in f:
            continue
        for q in [x.strip() for x in re.split(r",\s*", p)] if "," in p and not re.search(r"KH\d", p) else [p]:
            m = re.search(r"\b(KH\d{4,})\b", q, re.I)
            if m:
                name = re.sub(r"\s*[-–]\s*$|^\s*[-–]\s*", "", q.replace(m.group(1), "")).strip(" -–")
                out.append({"code": m.group(1).upper(), "name": name})
            elif q:
                out.append({"code": "", "name": q})
    if fallback and not out and notes:          # cả ô chỉ một dòng kiểu "Gửi tặng Chu Thanh Huyền live": coi là tên khách
        out, notes = [{"code": "", "name": notes[0]}], notes[1:]
    return out, notes


def _brands(text, gift_names):
    got = []
    for t in re.split(r"[+,\n;/]| và ", text or ""):
        t = t.strip()
        if not t:
            continue
        t = BRAND_ALIAS.get(t.lower(), t)
        if t.lower() not in [g.lower() for g in got]:
            got.append(t)
    if not got:
        from .pos import BRANDS, _fold
        names = _fold(" ".join(gift_names))
        got = [b for b in BRANDS if _fold(b) in names]
    return got


def parse(kind, rows):
    """Các dòng của một file -> danh sách lần hỗ trợ (dict sẵn để ghi vào pos_support) kèm cảnh báo."""
    C = COLS[kind]
    recs, cur, warn = [], None, []
    for i, row in enumerate(rows, 1):
        stt, day = _cell(row, 0), _day(_cell(row, 1))
        if re.fullmatch(r"\d+", stt) and day:
            cur = {"row": i, "day": day, "owner": _cell(row, C["owner"]), "customers": [], "notes": [], "gifts": [], "costs": [],
                   "brand_text": _cell(row, C.get("brand"))}
            recs.append(cur)
        elif re.fullmatch(r"\d+", stt) or stt.lower().startswith("tháng"):
            cur = None                          # STT chưa có ngày / dòng tiêu đề tháng: hết lần hỗ trợ trước
            continue
        if cur is None:
            continue
        for key in ("cust", "with"):
            if C.get(key) is not None:
                ppl, notes = _people(_cell(row, C[key]), fallback=key == "cust")
                cur["customers"] += [p for p in ppl if p not in cur["customers"]]
                cur["notes"] += notes
        name = _cell(row, C["name"])
        code = _cell(row, C.get("code"))
        qty, price, amt = _qty(_cell(row, C["qty"])), _money(_cell(row, C["price"])), _money(_cell(row, C["amt"]))
        if (name or code) and name != "0" and (qty or amt):
            if not qty and amt:
                qty, price = 1, amt
            cur["gifts"].append({"code": code if re.fullmatch(r"SP\w+", code, re.I) else "", "name": name or code, "qty": qty, "price": price})
        for nc, ac in C["costs"]:
            cn, ca = _cell(row, nc), _money(_cell(row, ac))
            if ca:
                cur["costs"].append({"name": re.sub(r"\s+", " ", cn) or "Chi phí khác", "amount": ca})
    out = []
    for k, r in enumerate(recs):
        if not r["customers"] and k and any("lần gặp" in x.lower() for x in r["notes"]):
            r["customers"] = [dict(c) for c in recs[k - 1]["customers"]]      # "Lần gặp 2": cùng khách với lần trước
        if not r["customers"]:
            warn.append(f"Dòng {r['row']}: không có tên khách — bỏ qua")
            continue
        if not r["gifts"] and not r["costs"]:
            warn.append(f"Dòng {r['row']}: chưa có quà / chi phí — bỏ qua")
            continue
        brands = ["Krlab"] if kind == "office" else _brands(r["brand_text"], [g["name"] for g in r["gifts"]])
        out.append({"row": r["row"], "kind": kind, "day": r["day"], "owner": r["owner"], "title": "; ".join(r["notes"])[:200],
                    "customers": r["customers"], "gifts": r["gifts"], "costs": r["costs"],
                    "brands": ", ".join(brands), "dqm": 1 if kind == "office" else 0})
    return out, warn


def _guess(name, custs):
    """Khách KiotViet có tên chứa đúng tên ghi trong sheet — chỉ khi khớp đúng một khách (tránh nối nhầm)."""
    from .pos import _fold
    n = re.sub(r"^(chi|c|anh|a|em|team|nhom kh|nhom|khach hang|khach|kh|mp)\s+", "", _fold(name)).strip(" .-")
    n = re.sub(r"\s+", " ", n)
    if len(n.split()) >= 2:
        pat = re.compile(r"(^|[^a-z0-9])" + re.escape(n) + r"($|[^a-z0-9])")
        hits = [c for c in custs if pat.search(c["f"])]
    elif len(n) >= 5:
        hits = [c for c in custs if n in c["f"]]
    else:
        return None
    return hits[0] if len(hits) == 1 else None


def save(kind, sid, recs, by):
    """Ghi vào pos_support; nhập lại cùng file thì cập nhật đúng dòng cũ (khoá src = loại:file:dòng)."""
    codes = {c["code"] for r in recs for c in r["customers"] if c["code"]}
    known = {}
    if codes:
        q = ",".join("?" * len(codes))
        known = {r["code"]: r["name"] for r in db.rows(f"SELECT code, name FROM customers WHERE code IN ({q})", tuple(codes))}
    from .pos import _fold
    custs = [dict(c, f=_fold(c["name"])) for c in db.rows("SELECT code, name FROM customers WHERE is_active=1")]
    now = datetime.now().isoformat(timespec="seconds")
    added = updated = unlinked = 0
    auto = []
    with db.cursor() as con:
        for r in recs:
            for c in r["customers"]:
                if c["code"] and c["code"] not in known:       # mã không còn trên KiotViet: giữ tên
                    c["name"], c["code"] = c["name"] or c["code"], ""
                elif c["code"]:
                    c["name"] = known[c["code"]]
                if not c["code"]:
                    g = _guess(c["name"], custs)
                    if g:
                        auto.append(f"{c['name']} → {g['code']} {g['name']}")
                        c["code"], c["name"] = g["code"], g["name"]
            unlinked += sum(1 for c in r["customers"] if not c["code"])
            src = f"{kind}:{sid}:{r['row']}"
            v = {"kind": kind, "day": r["day"], "owner": r["owner"], "title": r["title"],
                 "customers": json.dumps(r["customers"], ensure_ascii=False), "gifts": json.dumps(r["gifts"], ensure_ascii=False),
                 "costs": json.dumps(r["costs"], ensure_ascii=False), "brands": r["brands"], "dqm": r["dqm"], "updated": now}
            old = con.execute("SELECT id FROM pos_support WHERE src=?", (src,)).fetchone()
            if old:
                con.execute(f"UPDATE pos_support SET {','.join(k + '=?' for k in v)} WHERE id=?", tuple(v.values()) + (old["id"],))
                updated += 1
            else:
                v.update(src=src, factor=100, created_by=by, created=now)
                con.execute(f"INSERT INTO pos_support({','.join(v)}) VALUES({','.join('?' * len(v))})", tuple(v.values()))
                added += 1
    return {"added": added, "updated": updated, "unlinked": unlinked, "auto": auto}


def _txt(v):
    """Giá trị ô Excel -> chữ giống Google Sheet hiển thị (ngày dd/mm/yyyy, số không có phần lẻ thừa)."""
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, float):
        return str(int(round(v))) if v.is_integer() or abs(v) >= 100 else str(v)
    return str(v)


def rows_from_xlsx(data, kind):
    """File Excel tải từ Google Sheet (Tệp → Tải xuống → .xlsx) -> các dòng của tab cần đọc."""
    from io import BytesIO
    from openpyxl import load_workbook
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ValueError("File không phải Excel (.xlsx)")
    if TABS[kind] not in wb.sheetnames:
        raise ValueError(f"File không có tab \"{TABS[kind]}\"")
    return [[_txt(v) for v in row] for row in wb[TABS[kind]].iter_rows(max_col=19, values_only=True)]


def run(files, by):
    """files: {store|gift|office: nội dung file .xlsx}. Nhập lại cùng loại chỉ cập nhật đúng dòng cũ."""
    out = {}
    for kind, data in files.items():
        recs, warn = parse(kind, rows_from_xlsx(data, kind))
        out[kind] = {**save(kind, "xlsx", recs, by), "n": len(recs), "warn": warn[:30]}
    return out
