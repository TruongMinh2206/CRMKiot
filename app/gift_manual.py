"""Hàng tặng — sửa tay / thêm tay / ẩn dòng của bảng kết quả (bảng gift_manual), để kế toán bỏ hẳn file theo dõi hàng tặng.

Kế toán / BGĐ / quản trị (quyền Quản lý dữ liệu — main_auth.is_mgr, kiểm ở app/gifts.py) sửa ngay trên CRM:
  * code — dòng mã quà của một ngày (bảng Theo mã hàng = một dòng tab ngày của file theo dõi): SL tặng, KD lên đơn, ghi chú, KM,
           kết quả. rkey "<ngày>|<mã quà>" (mã quà đúng như cột Mã hàng của bảng).
  * inv  — dòng mã quà của một hoá đơn (bảng Theo hoá đơn): KD lên đơn, ghi chú, KM, kết quả. rkey = ikey "<mã HĐ gốc>|<mã quà>": mã gốc
           (bỏ đuôi .01) của hoá đơn đầu tiên trong nhóm có mã quà đó — không đổi khi đơn sửa .01 hay khi nhóm hoá đơn gộp khác đi.
  * add  — dòng thêm tay của một ngày: mã hàng (phải có trên KiotViet), SL, KD lên đơn, hoá đơn (không bắt buộc), ghi chú, KM, kết quả.
  * hidden = "Không phải quà": code = mã đó trên mọi hoá đơn của ngày, inv = mã đó trên một hoá đơn; gifts._day bỏ trước khi chấm.
data chỉ giữ các ô khác giá trị CRM tự điền; orig = giá trị CRM tự điền lúc sửa (so với bây giờ → "CRM đã tính lại khác lúc sửa").
Áp vào kết quả ở gifts._day nên trang và Excel cùng một nguồn. Module này đọc / ghi bảng và kiểm dữ liệu vào (sai → HTTPException 400 / 404).
"""
import json
import math
import re
import secrets
import threading
import unicodedata

from fastapi import HTTPException

from . import backup, config, db, work
from . import gifts_core as gc

FIELDS = {"code": ("qty", "sellers", "note", "km", "verdict"), "inv": ("sellers", "note", "km", "verdict")}
MAX_QTY = 1_000_000
MAX_NOTE = 2000            # ký tự ô Ghi chú
MAX_WHY = 300              # ký tự ô Lý do
MAX_NAME = 60              # ký tự một tên ở cột KD lên đơn
MAX_NAMES = 10
MAX_INV = 60
KM_KEY = {unicodedata.normalize("NFC", v): k for k, v in gc.KM_VN.items()}      # chữ ô chọn KM → khoá ("" = để trống → none)
V_KEY = {v: k for k, v in gc.VERDICT_VN.items()}


def now_iso():
    """Giờ Việt Nam như các bảng nhập tay khác (gift_fixes): 2026-12-11T09:00."""
    return work.now().strftime("%Y-%m-%dT%H:%M")


def ikey(g, code):
    """Khoá dòng Theo hoá đơn của mã quà `code` trong nhóm g (gifts_core.load_groups): mã HĐ gốc của hoá đơn đầu tiên (theo giờ) có quà
    này + "|" + mã quà. Không dùng khoá nhóm (đổi khi nhóm gộp khác đi / thêm "#2")."""
    ivs = (g.get("gifts", {}).get(code) or {}).get("invoices") or ()
    head = gc.base_code(ivs[0]) if ivs else str(g.get("key") or "")[2:]
    return f"{head}|{code}"


def rkey(kind, day, key):
    return f"{day}|{key}" if kind == "code" else key


# ---------------------------------------------------------------------------
# kiểm dữ liệu vào
# ---------------------------------------------------------------------------
def _plain(v, label):
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        raise HTTPException(400, f"{label} không hợp lệ")
    return unicodedata.normalize("NFC", str(v))


def text(v, n, label, lines=False):
    """Chữ sạch: NFC, bỏ khoảng trắng hai đầu (lines: giữ xuống dòng, bỏ khoảng trắng cuối dòng; không thì gộp về một dòng)."""
    if v is None:
        return ""
    s = _plain(v, label).replace("\r\n", "\n").replace("\r", "\n")
    s = "\n".join(x.rstrip() for x in s.split("\n")).strip() if lines else re.sub(r"\s+", " ", s).strip()
    if len(s) > n:
        raise HTTPException(400, f"{label} dài quá {n} ký tự")
    return s


def km(v):
    """Ô KM → khoá (hang / dq / vp / sep / none). Nhận đúng chữ một mục của ô chọn KM trong file theo dõi (gifts_core.KM_VN, chữ trống =
    để trống) hoặc khoá; chữ khác — kể cả "CHƯƠNG TRÌNH" có dấu (ô chọn của file là "TRINH" không dấu) — → 400."""
    s = _plain("" if v is None else v, "KM").strip()
    if s in gc.KM_VN:
        return s
    if s in KM_KEY:
        return KM_KEY[s]
    raise HTTPException(400, "KM phải đúng một mục của ô chọn KM trong file theo dõi: "
                             + ", ".join(x for x in gc.KM_VN.values() if x) + " (hoặc để trống)")


def verdict(v):
    s = _plain("" if v is None else v, "Kết quả").strip()
    if s in gc.VERDICT_VN:
        return s
    if s in V_KEY:
        return V_KEY[s]
    raise HTTPException(400, "Kết quả chưa đúng: " + " / ".join(gc.VERDICT_VN[k] for k in reversed(gc.VERDICTS)))


def qty(v, positive=False):
    """SL tặng: số từ 0 (dòng thêm tay: lớn hơn 0) tới 1.000.000; nhận "2,5"."""
    if isinstance(v, bool) or v is None or (isinstance(v, str) and not v.strip()):
        raise HTTPException(400, "SL tặng phải là số")
    try:
        x = float(str(v).strip().replace(",", "."))
    except ValueError:
        raise HTTPException(400, "SL tặng phải là số")
    if not math.isfinite(x) or x < 0 or x > MAX_QTY or (positive and x <= 0):
        raise HTTPException(400, "SL tặng phải lớn hơn 0 (tối đa 1.000.000)" if positive else "SL tặng phải từ 0 tới 1.000.000")
    return gc._n(x)


def names(v):
    """Cột KD lên đơn → danh sách tên (chuỗi cách nhau dấu phẩy / chấm phẩy / xuống dòng, hoặc danh sách), bỏ trùng, giữ thứ tự."""
    if v is None:
        return []
    out = []
    for x in v if isinstance(v, list) else [v]:
        for p in re.split(r"[,;\n]+", _plain(x, "KD lên đơn")):
            s = re.sub(r"\s+", " ", p).strip()
            if len(s) > MAX_NAME:
                raise HTTPException(400, f"Tên ở cột KD lên đơn dài quá {MAX_NAME} ký tự")
            if s and s not in out:
                out.append(s)
    if len(out) > MAX_NAMES:
        raise HTTPException(400, f"KD lên đơn tối đa {MAX_NAMES} tên")
    return out


def clean(kind, data):
    """Các ô sửa tay của một dòng code / inv → {ô: giá trị đã kiểm}. Ô không gửi (hoặc null) = giữ CRM tự điền."""
    if not isinstance(data, dict):
        raise HTTPException(400, "Dữ liệu sửa không hợp lệ")
    if kind == "inv" and data.get("qty") not in (None, ""):
        raise HTTPException(400, "SL tặng sửa ở bảng Theo mã hàng (dòng mã quà của ngày), không sửa ở từng hoá đơn")
    out = {}
    for k in FIELDS[kind]:
        v = data.get(k)
        if v is None:
            continue
        out[k] = (qty(v) if k == "qty" else names(v) if k == "sellers" else text(v, MAX_NOTE, "Ghi chú", True) if k == "note"
                  else km(v) if k == "km" else verdict(v))
    return out


def same(k, a, b):
    """Giá trị sửa tay a có trùng giá trị CRM tự điền b không (trùng thì không lưu ô đó)."""
    if k == "qty":
        return abs(gc._num(a) - gc._num(b)) < gc.EPS
    if k == "sellers":
        return list(a or []) == list(b or [])
    if k == "note":
        return (a or "") == text(b or "", 10 ** 7, "", True)
    return (a or "") == (b or "")


def clean_add(data):
    """Dòng thêm tay → {code, name, qty, sellers, inv, note, verdict[, km]}. Mã hàng phải có trên KiotViet (bảng products); không chọn KM
    (hoặc "*") thì CRM tự chọn theo file luật lúc xem (gifts._auto_km)."""
    if not isinstance(data, dict):
        raise HTTPException(400, "Dữ liệu dòng thêm tay không hợp lệ")
    code = gc._code(_plain(data.get("code") or "", "Mã hàng"))
    if not code:
        raise HTTPException(400, "Chọn mã hàng (mã KiotViet) cho dòng thêm tay")
    p = products([code]).get(code)
    if not p:
        raise HTTPException(400, f"Mã hàng {code} chưa có trên KiotViet — gõ mã hoặc tên rồi chọn trong danh sách gợi ý")
    out = {"code": code, "name": p["name"] or code, "qty": qty(data.get("qty"), positive=True), "sellers": names(data.get("sellers")),
           "inv": text(data.get("inv"), MAX_INV, "Hoá đơn").upper(), "note": text(data.get("note"), MAX_NOTE, "Ghi chú", True),
           "verdict": verdict(data["verdict"]) if data.get("verdict") not in (None, "") else "ok"}
    if data.get("km") is not None and data.get("km") != "*":
        out["km"] = km(data["km"])
    return out


# ---------------------------------------------------------------------------
# giá trị CRM tự điền của một dòng, chú thích "sửa tay"
# ---------------------------------------------------------------------------
def _km_of(kind, x):
    if kind == "inv":
        return x.get("km") or "none"
    L = [s for s in str(x.get("km_text") or "").split(", ") if s]        # dòng mã hàng: các nhãn KM theo thứ tự dòng ghi chú
    if len(L) > 1:
        return ", ".join(L)                                               # nhiều nhãn: so như chữ (một khoá KM luôn khác)
    return KM_KEY.get(L[0], L[0]) if L else "none"


def snap(kind, x):
    """Giá trị CRM tự điền của một dòng (đã áp sửa tay ở bảng Theo hoá đơn, chưa áp sửa tay của chính dòng này) + tên hàng."""
    m = x.get("manual") or {}
    if m.get("orig") and m.get("id"):
        return dict(m["orig"])
    out = {"name": x.get("name") or ""}
    for k in FIELDS[kind]:
        out[k] = (_km_of(kind, x) if k == "km" else list(x.get("sellers") or []) if k == "sellers"
                  else x.get(k) if k == "qty" else x.get(k) or ("ok" if k == "verdict" else ""))
    return out


def info(rec, orig, kind):
    """Cờ "sửa tay" trả kèm dòng: ai sửa, lúc nào, lý do, các ô đã sửa, giá trị CRM tự điền bây giờ (orig) và lúc sửa (then)."""
    d, then = rec["data"], rec["orig"]
    fs = [k for k in FIELDS[kind] if k in d]
    return {"id": rec["id"], "day": rec["day"], "by": rec["updated_by"] or rec["created_by"] or "", "at": rec["updated"] or rec["created"] or "",
            "created_by": rec["created_by"] or "", "created": rec["created"] or "", "why": rec["reason"] or "", "fields": fs,
            "orig": orig, "then": {k: then[k] for k in fs if k in then},
            "stale": any(k in then and not same(k, then[k], orig.get(k)) for k in fs)}


# ---------------------------------------------------------------------------
# đọc / ghi bảng gift_manual
# ---------------------------------------------------------------------------
def _js(x):
    return json.dumps(x or {}, ensure_ascii=False)


def _row(r):
    r = dict(r)
    for k in ("data", "orig"):
        try:
            x = json.loads(r.get(k) or "{}")
        except ValueError:
            x = {}
        r[k] = x if isinstance(x, dict) else {}
    return r


def load(frm, to, ikeys=()):
    """Sửa tay áp cho khoảng ngày: {"code": {(ngày, mã quà): dòng}, "inv": {ikey: dòng}, "add": [dòng thêm tay theo ngày, id]}.
    code / add lọc theo ngày của dòng; inv theo khoá hoá đơn của các nhóm đang xem (ngày của nhóm có thể đổi khi gộp khác đi)."""
    out = {"code": {}, "inv": {}, "add": []}
    for r in db.rows("SELECT * FROM gift_manual WHERE kind IN ('code','add') AND day >= ? AND day <= ? ORDER BY day, id",
                     (str(frm)[:10], str(to)[:10])):
        r = _row(r)
        if r["kind"] == "code":
            out["code"][(r["day"], r["rkey"][11:])] = r
        else:
            out["add"].append(r)
    for part in gc._chunks(sorted(set(ikeys))):
        for r in db.rows(f"SELECT * FROM gift_manual WHERE kind='inv' AND rkey IN ({','.join('?' * len(part))})", tuple(part)):
            out["inv"][r["rkey"]] = _row(r)
    return out


def is_hidden(kind, rk):
    return bool(db.one("SELECT 1 x FROM gift_manual WHERE kind=? AND rkey=? AND hidden=1", (kind, rk)))


def save(kind, rk, day, data, orig, reason, by):
    """Lưu sửa tay một dòng code / inv (data = các ô khác CRM tự điền). data rỗng = trả về CRM tự điền. Trả về id (None khi không còn gì)."""
    if not data:
        reset(kind, rk, by)
        return None
    now = now_iso()
    with db.cursor() as con:
        con.execute("""INSERT INTO gift_manual(day,kind,rkey,data,hidden,reason,orig,created,created_by,updated,updated_by)
                       VALUES(?,?,?,?,0,?,?,?,?,?,?)
                       ON CONFLICT(kind,rkey) DO UPDATE SET day=excluded.day, data=excluded.data, reason=excluded.reason,
                       orig=excluded.orig, updated=excluded.updated, updated_by=excluded.updated_by""",
                    (day, kind, rk, _js(data), reason, _js(orig), now, by, now, by))
        mid = con.execute("SELECT id FROM gift_manual WHERE kind=? AND rkey=?", (kind, rk)).fetchone()["id"]
    backup.save()
    return mid


def reset(kind, rk, by):
    """"Trả về CRM tự điền": bỏ mọi ô sửa tay của dòng (dòng đang ẩn thì vẫn ẩn)."""
    with db.cursor() as con:
        con.execute("DELETE FROM gift_manual WHERE kind=? AND rkey=? AND hidden=0", (kind, rk))
        con.execute("UPDATE gift_manual SET data='{}', updated=?, updated_by=? WHERE kind=? AND rkey=? AND data<>'{}'", (now_iso(), by, kind, rk))
    backup.save()


def hide(kind, rk, day, orig, reason, by):
    """"Không phải quà": ẩn dòng (giữ các ô đã sửa, bỏ ẩn thì dùng lại)."""
    now = now_iso()
    with db.cursor() as con:
        con.execute("""INSERT INTO gift_manual(day,kind,rkey,data,hidden,reason,orig,created,created_by,updated,updated_by)
                       VALUES(?,?,?,'{}',1,?,?,?,?,?,?)
                       ON CONFLICT(kind,rkey) DO UPDATE SET hidden=1, reason=excluded.reason, updated=excluded.updated,
                       updated_by=excluded.updated_by""",
                    (day, kind, rk, reason, _js(orig), now, by, now, by))
        mid = con.execute("SELECT id FROM gift_manual WHERE kind=? AND rkey=?", (kind, rk)).fetchone()["id"]
    backup.save()
    return mid


def unhide(mid, by):
    with db.cursor() as con:
        r = con.execute("SELECT data FROM gift_manual WHERE id=? AND hidden=1", (mid,)).fetchone()
        if not r:
            raise HTTPException(404, "Không thấy dòng đã ẩn này — tải lại trang")
        if (r["data"] or "{}") in ("{}", ""):
            con.execute("DELETE FROM gift_manual WHERE id=?", (mid,))
        else:
            con.execute("UPDATE gift_manual SET hidden=0, updated=?, updated_by=? WHERE id=?", (now_iso(), by, mid))
    backup.save()


def add(day, data, reason, by):
    now = now_iso()
    with db.cursor() as con:
        mid = con.execute("""INSERT INTO gift_manual(day,kind,rkey,data,hidden,reason,orig,created,created_by,updated,updated_by)
                             VALUES(?,'add',?,?,0,?,'',?,?,?,?)""",
                          (day, "add:" + secrets.token_hex(8), _js(data), reason, now, by, now, by)).lastrowid
    backup.save()
    return mid


def update_add(mid, day, data, reason, by):
    with db.cursor() as con:
        n = con.execute("UPDATE gift_manual SET day=?, data=?, reason=?, updated=?, updated_by=? WHERE id=? AND kind='add'",
                        (day, _js(data), reason, now_iso(), by, mid)).rowcount
    if not n:
        raise HTTPException(404, "Không thấy dòng thêm tay này — tải lại trang")
    backup.save()


def delete_add(mid):
    with db.cursor() as con:
        n = con.execute("DELETE FROM gift_manual WHERE id=? AND kind='add'", (mid,)).rowcount
    if not n:
        raise HTTPException(404, "Không thấy dòng thêm tay này — tải lại trang")
    backup.save()


# ---------------------------------------------------------------------------
# hàng hoá KiotViet cho dòng thêm tay
# ---------------------------------------------------------------------------
def products(codes):
    """{MÃ: {code, name, cat, tm, cost}} của các mã (so như gifts._stock: viết hoa, bỏ khoảng trắng hai đầu)."""
    out = {}
    for part in gc._chunks(sorted({gc._code(c) for c in codes if gc._code(c)})):
        for r in db.rows(f"""SELECT UPPER(TRIM(code)) c, code, name, category_name cat, trade_mark tm, cost FROM products
                             WHERE UPPER(TRIM(code)) IN ({','.join('?' * len(part))}) ORDER BY COALESCE(is_active,0) DESC, id""",
                         tuple(part)):
            out.setdefault(r["c"], r)
    return out


_cat = {"k": None, "rows": []}
_cat_lock = threading.Lock()


def _catalog():
    """Danh sách hàng (mã, tên đã bỏ dấu) giữ trong bộ nhớ tới khi bảng products đổi (đồng bộ KiotViet) — ô tìm gọi mỗi lần gõ."""
    st = db.one("SELECT COUNT(*) n, MAX(id) m, MAX(COALESCE(modified_date,'')) d FROM products") or {}
    k = (config.DB_PATH, st.get("n"), st.get("m"), st.get("d"))
    with _cat_lock:
        if _cat["k"] != k:
            rows = db.rows("SELECT code, name, category_name cat, trade_mark tm, is_active a FROM products WHERE COALESCE(TRIM(code),'')<>''")
            _cat["rows"] = [(r, gc._fold(f"{r['code']} {r['name'] or ''}")) for r in rows]
            _cat["k"] = k
        return _cat["rows"]


def find_products(q, limit=30):
    """Tìm mã hàng theo mã / tên (không phân biệt hoa thường, dấu; đủ mọi chữ): trùng mã trước, rồi mã bắt đầu bằng chữ gõ, hàng đang bán.
    Không trả giá vốn."""
    toks = gc._fold(q).split()
    if len("".join(toks)) < 2:
        return []
    qc = gc._code(q)
    hit = [r for r, h in _catalog() if all(t in h for t in toks)]
    hit.sort(key=lambda r: (gc._code(r["code"]) != qc, not gc._code(r["code"]).startswith(qc), not r["a"], r["name"] or "", r["code"]))
    return [{"code": gc._code(r["code"]), "name": r["name"] or r["code"], "group": r["cat"] or "", "brand": r["tm"] or ""}
            for r in hit[:limit]]
