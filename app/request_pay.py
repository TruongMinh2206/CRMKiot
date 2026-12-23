"""Đề xuất — tài khoản nguồn chi và quy tắc chọn nguồn chi (dùng trong app/request.py).

Ba khái niệm tách riêng: nguồn chi (tài khoản công ty chi tiền ra, danh mục ở đây) · người nhận (ô nhập của đề xuất) ·
người chi (người thực hiện, một bước trong chuỗi duyệt).

Danh mục tài khoản nằm ở meta "rq_accounts" chứ không phải bảng riêng: trợ lý ảo có công cụ SQL đọc được các bảng nghiệp vụ,
còn meta thì bị chặn sẵn. Số tài khoản đầy đủ chỉ trả cho người có quyền Quản lý đề xuất khi mở form sửa; mọi nơi khác
(form tạo, chi tiết, lịch sử, bản chụp lúc gửi) chỉ có bản che. Không ghi số tài khoản vào log hay thông báo lỗi.
"""
import json
import re

from fastapi import HTTPException

KEY = "rq_accounts"
KINDS = {"company": "Công ty", "personal": "Cá nhân"}
PAY_TYPES = {"vat": "Có / không VAT", "account": "Tài khoản nguồn chi"}      # chỉ dùng khi bật quy tắc nguồn chi
VAT = ["Có", "Không"]
LIMIT = 2_000_000
MAX_VND = 10 ** 12


# ---------------------------------------------------------------------------
# Số tiền VND
# ---------------------------------------------------------------------------
def parse_vnd(v):
    """Số tiền chính: đồng nguyên dương. Chỉ nhận số liền hoặc ngăn nghìn đúng nhóm 3 số (2.000.000 / 2,000,000);
    còn lại (1999999.999, 2tr, 1.5, số âm, 0) báo sai thay vì đoán. Trả None khi không hiểu."""
    if isinstance(v, bool):
        return None
    if isinstance(v, float):
        if v != v or v != int(v):
            return None
        v = int(v)
    s = re.sub(r"\s*(đ|₫|vnđ|vnd)$", "", str(v).strip(), flags=re.I)
    if not re.fullmatch(r"[1-9][0-9]*|[1-9][0-9]{0,2}(\.[0-9]{3})+|[1-9][0-9]{0,2}(,[0-9]{3})+", s):
        return None
    n = int(re.sub(r"[.,]", "", s))
    return n if n <= MAX_VND else None


# ---------------------------------------------------------------------------
# Danh mục tài khoản
# ---------------------------------------------------------------------------
def load(con):
    r = con.execute("SELECT value FROM meta WHERE key=?", (KEY,)).fetchone()
    try:
        d = json.loads(r["value"]) if r else {}
    except ValueError:
        d = {}
    return {int(a["id"]): a for a in d.get("items") or []} if isinstance(d, dict) else {}


def _store(con, accts):
    con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (KEY, json.dumps({"items": list(accts.values())}, ensure_ascii=False)))


def mask(number):
    n = str(number or "")
    return "•••• " + n[-4:] if len(n) >= 8 else "••••"


def text(a):
    """Tên hiển thị an toàn: ngân hàng + 4 số cuối."""
    return f"{a['bank']} {mask(a['number'])}"


def public(a):
    return {**{k: a.get(k) for k in ("id", "bank", "holder", "kind", "active", "rev", "updated", "updated_by")}, "mask": mask(a["number"])}


def full(a):
    """Bản đầy đủ cho form sửa (chỉ người quản lý đề xuất)."""
    return {**public(a), "number": a["number"], "log": a.get("log") or []}


def _txt(body, key, label, n):
    v = body.get(key)
    v = re.sub(r"\s+", " ", v).strip() if isinstance(v, str) else ""
    if not v:
        raise HTTPException(400, f"Nhập {label}")
    if len(v) > n:
        raise HTTPException(400, f"{label[0].upper() + label[1:]} quá dài")
    return v


def _number(v):
    """Số tài khoản luôn là chuỗi (giữ số 0 đầu); gửi dạng số thì từ chối vì đã mất số 0."""
    if not isinstance(v, str):
        raise HTTPException(400, "Số tài khoản phải gửi dạng chữ để giữ số 0 đầu")
    s = re.sub(r"[\s.\-]", "", v)
    if not re.fullmatch(r"[0-9A-Za-z]{4,30}", s):
        raise HTTPException(400, "Số tài khoản chỉ gồm chữ và số, dài 4–30 ký tự")
    return s


def _note(a, at, who, action, detail=""):
    a["log"] = ((a.get("log") or []) + [{"at": at, "who": who, "action": action, "detail": detail}])[-100:]


def _check_rev(a, body):
    try:
        same = int(body.get("rev")) == int(a["rev"])
    except (TypeError, ValueError):
        same = False
    if not same:
        raise HTTPException(409, "Tài khoản vừa được người khác sửa — tải lại để xem bản mới nhất")


def get(accts, aid):
    if aid not in accts:
        raise HTTPException(404, "Không tìm thấy tài khoản")
    return accts[aid]


def save(con, body, who, at, aid=None):
    """Thêm / sửa một tài khoản. Sửa thì bản cũ giữ trong hist (theo rev) để đối chiếu đề xuất đã gửi."""
    accts = load(con)
    a = get(accts, aid) if aid else None
    if a:
        _check_rev(a, body)
    x = {"bank": _txt(body, "bank", "tên ngân hàng", 80), "number": _number(body.get("number")),
         "holder": _txt(body, "holder", "chủ tài khoản", 120), "kind": body.get("kind")}
    if x["kind"] not in KINDS:
        raise HTTPException(400, "Chọn loại tài khoản: công ty hoặc cá nhân")
    if re.search(r"\d{6,}", re.sub(r"[\s.\-]", "", x["bank"])):
        raise HTTPException(400, "Tên ngân hàng không được chứa số tài khoản")
    if any(o["id"] != aid and o["number"] == x["number"] and o["bank"].lower() == x["bank"].lower() for o in accts.values()):
        raise HTTPException(400, "Tài khoản này đã có trong danh mục")
    if a is None:
        a = {"id": max(accts, default=0) + 1, "active": 1, "rev": 1, "created": at, "created_by": who, "hist": [], **x}
        _note(a, at, who, "create")
    else:
        names = {"bank": "ngân hàng", "number": "số tài khoản", "holder": "chủ tài khoản", "kind": "loại"}
        diff = [k for k in names if a[k] != x[k]]
        if not diff:
            return a
        show = {k: (mask(a[k]), mask(x[k])) if k == "number" else (KINDS[a[k]], KINDS[x[k]]) if k == "kind" else (a[k], x[k]) for k in diff}
        a["hist"] = (a.get("hist") or []) + [{**{k: a[k] for k in names}, "rev": a["rev"], "to": at, "by": who}]
        a.update(x, rev=a["rev"] + 1)
        _note(a, at, who, "edit", "; ".join(f"{names[k]}: {o} → {n}" for k, (o, n) in show.items()))
    a.update(updated=at, updated_by=who)
    accts[a["id"]] = a
    _store(con, accts)
    return a


def set_active(con, aid, body, who, at):
    accts = load(con)
    a = get(accts, aid)
    _check_rev(a, body)
    on = {"close": 0, "open": 1}.get(body.get("action"))
    if on is None:
        raise HTTPException(400, "Thao tác không hợp lệ")
    if a["active"] != on:
        a.update(active=on, rev=a["rev"] + 1, updated=at, updated_by=who)
        _note(a, at, who, "open" if on else "close")
        _store(con, accts)
    return a


# ---------------------------------------------------------------------------
# Quy tắc nguồn chi của một nhóm đề xuất: cfg.pay = {on, vat, amount, src (mã ô), company [id], a, b, limit}
# ---------------------------------------------------------------------------
def rule(g):
    p = (g.get("cfg") or {}).get("pay") or {}
    return p if p.get("on") else None


def _id(v):
    try:
        return int(v) if v not in (None, "", 0) and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None


def clean_rule(p, fields, accts):
    """Làm sạch cấu hình quy tắc, sửa fields tại chỗ (3 ô của quy tắc luôn bắt buộc). Trả None khi nhóm không dùng quy tắc.
    Thiếu tài khoản vẫn lưu được (xem gaps): đề xuất lưu nháp được nhưng chưa gửi được."""
    p = p if isinstance(p, dict) else {}
    special = {t: [f for f in fields if f["type"] == t] for t in PAY_TYPES}
    if not p.get("on"):
        if any(special.values()):
            raise HTTPException(400, "Ô VAT / Tài khoản nguồn chi chỉ dùng khi bật quy tắc nguồn chi")
        return None
    if len(special["vat"]) != 1 or len(special["account"]) != 1:
        raise HTTPException(400, "Quy tắc nguồn chi cần đúng một ô VAT và một ô Tài khoản nguồn chi")
    if any(f["key"] == "tk_chi" and f["type"] != "account" for f in fields):
        raise HTTPException(400, "Ô \"Tài khoản chi\" kiểu cũ phải chuyển thành ô Tài khoản nguồn chi")
    amount = next((f for f in fields if f["key"] == str(p.get("amount") or "") and f["type"] == "money"), None)
    if not amount:
        raise HTTPException(400, "Chọn ô Số tiền đề nghị thanh toán dùng để xét ngưỡng")
    vat, src = special["vat"][0], special["account"][0]
    for f in (vat, src, amount):
        f["req"] = True
    comp = list(dict.fromkeys(i for i in map(_id, p.get("company") or []) if i))
    a, b = _id(p.get("a")), _id(p.get("b"))
    for i, kind in [(i, "company") for i in comp] + [(i, "personal") for i in (a, b) if i]:
        if i not in accts:
            raise HTTPException(400, "Tài khoản trong quy tắc không còn trong danh mục")
        if accts[i]["kind"] != kind:
            raise HTTPException(400, f"{text(accts[i])} không phải tài khoản {KINDS[kind].lower()}")
    if a and b and (a == b or accts[a]["number"] == accts[b]["number"]):
        raise HTTPException(400, "Tài khoản cá nhân A và B phải khác nhau")
    limit = LIMIT if p.get("limit") in (None, "") else parse_vnd(p["limit"])
    if not limit:
        raise HTTPException(400, "Ngưỡng phải là số tiền nguyên dương")
    return {"on": True, "vat": vat["key"], "amount": amount["key"], "src": src["key"], "company": comp, "a": a, "b": b, "limit": limit}


def _live(ids, kind, accts):
    return [i for i in ids if i in accts and accts[i]["active"] == 1 and accts[i]["kind"] == kind]


def _slots(p, accts):
    return {"company": _live(p.get("company") or [], "company", accts), "a": _live([p.get("a")], "personal", accts),
            "b": _live([p.get("b")], "personal", accts)}


def gaps(p, accts):
    """Phần cấu hình còn thiếu (chưa chọn, hoặc tài khoản đã ngừng dùng / đổi loại)."""
    names = {"company": "tài khoản công ty", "a": "tài khoản cá nhân A", "b": "tài khoản cá nhân B"}
    s = _slots(p, accts)
    return [names[k] for k in names if not s[k]]


def options(p, vat, amount, accts):
    """(các tài khoản được phép, tên quy tắc áp dụng, lý do chưa chọn được). VAT xét trước, rồi mới tới số tiền."""
    if vat not in VAT or not amount:
        return [], "", "Chọn VAT và nhập số tiền trước khi chọn nguồn chi"
    k = "company" if vat == VAT[0] else "a" if amount <= p["limit"] else "b"
    lim = f"{p['limit']:,}".replace(",", ".")
    why = {"company": "có VAT chỉ dùng tài khoản công ty", "a": f"không VAT, từ {lim} đ trở xuống dùng tài khoản cá nhân A",
           "b": f"không VAT, trên {lim} đ dùng tài khoản cá nhân B"}[k]
    ids = _slots(p, accts)[k]
    return ids, why, "" if ids else f"Chưa cấu hình tài khoản nguồn chi ({why}) — báo quản trị đề xuất. Vẫn lưu nháp được"


def apply(p, fields, out, submit, keep, accts):
    """Kiểm nguồn chi trong các giá trị đã làm sạch (out). Gửi duyệt: sai thì báo lỗi. Lưu nháp: nguồn sai bị bỏ khỏi nháp."""
    label = next((f["label"] for f in fields if f["key"] == p["src"]), "Tài khoản nguồn chi")
    ids, why, miss = options(p, out.get(p["vat"]), out.get(p["amount"]), accts)
    src = out.get(p["src"])
    if not submit:
        if src is not None and src not in ids and not keep:
            out.pop(p["src"])
        return
    if miss:
        raise HTTPException(400, miss)
    if src is None:
        raise HTTPException(400, f"Chưa chọn \"{label}\" ({why})")
    if src not in ids:
        off = src in accts and accts[src]["active"] != 1
        raise HTTPException(400, f"\"{label}\" đã ngừng dùng — chọn lại ({why})" if off else f"\"{label}\" không đúng quy tắc: {why}")


def view(p, accts):
    """Quy tắc cho form tạo đề xuất: chỉ tài khoản đang dùng, số tài khoản đã che."""
    s = _slots(p, accts)
    return {**{k: p[k] for k in ("vat", "amount", "src", "limit")}, "gaps": gaps(p, accts),
            **{k: [{"id": i, "text": text(accts[i])} for i in s[k]] for k in s}}


def source(p, data, accts):
    """Bản chụp nguồn chi lúc gửi: số đã che + rev, bản đầy đủ đối chiếu ở hist của danh mục."""
    a = accts.get(data.get(p["src"]))
    return {"id": a["id"], "rev": a["rev"], "text": text(a), "kind": a["kind"], "vat": data.get(p["vat"]), "limit": p["limit"]} if a else None


# ---------------------------------------------------------------------------
# Lịch sử trước / sau
# ---------------------------------------------------------------------------
def show(f, v, accts):
    if v in (None, ""):
        return ""
    if f["type"] == "money":
        return f"{v:,}".replace(",", ".") + " đ" if isinstance(v, (int, float)) else str(v)
    if f["type"] == "account":
        return text(accts[v]) if v in accts else "(tài khoản không còn)"
    return str(v)[:1000]


def diff(fields, old, new, accts):
    """Các ô đổi giá trị: [{k, l (tên ô), t (kiểu), o (cũ), n (mới)}]. fields: ô của mẫu cũ và mẫu mới."""
    fs, out = {}, []
    for f in fields:
        fs[f["key"]] = f
    for k in list(dict.fromkeys([*fs, *old, *new])):
        if old.get(k) != new.get(k):
            f = fs.get(k) or {"key": k, "label": k, "type": "text"}
            out.append({"k": k, "l": f["label"], "t": f["type"], "o": show(f, old.get(k), accts), "n": show(f, new.get(k), accts)})
    return out


def hide_numbers(s):
    """Che dãy số dài (số tài khoản người nhận, điện thoại) trong giá trị cũ / mới của lịch sử."""
    return re.sub(r"\d(?:[\s.\-]?\d){6,}", lambda m: mask(re.sub(r"\D", "", m.group()).rjust(8, "0")), s or "")
