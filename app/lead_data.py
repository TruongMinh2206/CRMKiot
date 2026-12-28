"""Data khách mới — tab "Data khách mới" trong trang Khách tiềm năng (thay sheet theo dõi khách mới các bộ phận phân bổ cho sale).

Luồng: bộ phận nhận khách (sếp, hotline, marketing, HCNS, trợ lý…) nhập tay hoặc dán từ Excel / Google Sheet → kế toán (quyền
`data_assign`) chia cho team → trưởng nhóm giao lại cho sale trong team → sale chăm, ghi trạng thái (chưa liên hệ · đang chăm · đã lấy
hàng · chưa lấy hàng), lý do, giải pháp, link nhóm Zalo. Chia team / giao sale có thông báo trong CRM cho người nhận (qua live.emit →
chuông + thông báo đẩy; bản thử không đẩy ra ngoài).

Tự đo chuyển đổi (thay tab "DL ĐO LƯỜNG KH" của sheet): CRM tự khớp khách KiotViet theo mã KH, không có thì theo 9 số cuối SĐT (lưu
customer_id; dòng chưa khớp được khớp lại mỗi lần đọc; customer_id = 0 là quản lý đã bỏ khớp tay). Khách có hoá đơn hoàn thành > 0đ từ
ngày nhận trở đi = ĐÃ LẤY HÀNG (đè trạng thái sale chọn); giá trị = tổng tiền hàng các hoá đơn đó tới nay, trừ hàng trả của chính các
hoá đơn đó. Một khách có nhiều dòng data thì mỗi hoá đơn chỉ tính cho dòng có ngày nhận gần nhất trước hoá đơn (báo cáo không cộng
trùng). Không khớp KiotViet / chưa có đơn: theo trạng thái + giá trị sale nhập tay. Tính lúc đọc, không chạy nền.

Xem (kiểm ở máy chủ): quyền data_assign, hoặc phạm vi "Tất cả" có trang Khách tiềm năng (BGĐ…) → mọi data; trưởng nhóm (phạm vi Team)
→ data của team mình; sale → data giao cho mình; ai cũng thấy data mình nhập (MKT, HCNS… xem tiến độ, kết quả).
Sửa: người nhập sửa / xoá data của mình khi chưa chia team / sale; data_assign sửa / xoá mọi data. Chia team: data_assign. Giao sale:
data_assign (mọi team) hoặc trưởng nhóm (data của team mình, cho sale trong team). Cập nhật chăm sóc: sale được giao, trưởng nhóm của
team đó, data_assign.
"""
import csv
import hashlib
import io
import json
import re
import time
import unicodedata
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from . import config, db, live, reports, work
from .main_auth import can, current_user

router = APIRouter(prefix="/api/leaddata")

ST = {"open": "Chưa liên hệ", "care": "Đang chăm", "won": "Đã lấy hàng", "lost": "Chưa lấy hàng"}
STAGE = {"chua-chia": "Chưa chia", "cho-giao": "Chờ giao sale", **ST}
LATE_ASSIGN_H, LATE_OPEN_H = 4, 24      # chưa chia / chờ giao sale quá 4 giờ, sale chưa liên hệ quá 24 giờ → đỏ ở Việc cần làm
DUP_DAYS, MAX_ROWS, LIST_LIM = 90, 2000, 200
SKIP_TEAMS = {"Kế toán", "Khác"}        # như todo.SKIP_TEAMS: không phải team sale
SOURCES = ["Sếp", "Hotline", "Marketing", "HCNS", "Trợ lý"]        # gợi ý ô Nguồn nhận (cộng các nguồn đã dùng)
DEPT_SOURCE = {"MKT": "Marketing", "HCNS": "HCNS", "BGD": "Sếp"}
# Cột của sheet cũ, đúng thứ tự — dán không có dòng tiêu đề thì đọc theo thứ tự này
COLS = [("stt", "STT"), ("code", "MÃ KH (NẾU CÓ)"), ("name", "TÊN KHÁCH HÀNG"), ("phone", "SĐT"), ("fb", "LINK FACEBOOK"),
        ("source", "NGUỒN NHẬN"), ("src_from", "TỪ PAGE/SĐT NÀO"), ("team", "TEAM"), ("sale", "NGƯỜI NHẬN KHÁCH"),
        ("by", "KẾ TOÁN PHÂN BỔ"), ("interest", "KHÁCH ĐANG QUAN TÂM MÃ NÀO"), ("received", "NGÀY NHẬN KHÁCH"), ("status", "TRẠNG THÁI"),
        ("value", "TỈ LỆ CHUYỂN ĐỔI (GIÁ TRỊ LẤY HÀNG)"), ("reason", "LÝ DO CHƯA LẤY HÀNG"), ("solution", "GIẢI PHÁP"), ("zalo", "LINK NHÓM")]
COL_NAME = dict(COLS)
# Nhận cột theo chữ tiêu đề (đã bỏ dấu, chữ thường), xét lần lượt: "TỈ LỆ CHUYỂN ĐỔI (SAU KHI LẤY HÀNG…)" và "NẾU CHƯA LẤY HÀNG THÌ TẠI
# SAO…" có chữ "lấy hàng" nên xét trước trạng thái; "TỪ PAGE/SĐT NÀO" có chữ "sđt" nên xét trước SĐT; "quan tâm mã nào" không phải mã KH
HEAD = [("stt", r"^(stt|so tt|tt)$"), ("reason", r"tai sao|ly do"), ("solution", r"giai phap"),
        ("value", r"chuyen doi|gia tri|doanh so|thanh tien"), ("src_from", r"tu page|tu sdt|page ?/ ?sdt|\bkenh\b"),
        ("zalo", r"link nhom|nhom zalo"), ("fb", r"facebook|\bfb\b"), ("code", r"\bma kh\b|ma khach"),
        ("by", r"ke toan|phan bo|nguoi chia"), ("sale", r"nguoi nhan|sale nhan|sale phu trach|^sales?$"),
        ("received", r"\bngay\b"), ("interest", r"quan tam|san pham"), ("source", r"\bnguon\b"), ("team", r"\bteam\b|^nhom$"),
        ("status", r"trang thai|tinh trang"), ("phone", r"\bsdt\b|dien thoai|phone"), ("name", r"\bten\b|khach hang|ho ten"),
        ("note", r"ghi chu")]
FIELDS = ("code", "name", "phone", "fb", "source", "src_from", "team", "sale", "by", "interest", "received", "status", "value",
          "reason", "solution", "zalo", "note")
LIM = {"name": 200, "phone": 100, "code": 50, "fb": 500, "source": 100, "src_from": 200, "team": 100, "sale": 100, "by": 100,
       "interest": 300, "received": 40, "status": 60, "value": 40, "reason": 1000, "solution": 1000, "zalo": 500, "note": 1000}
MULTI = {"reason", "solution", "note"}                # ô giữ xuống dòng
ASSIGN_COLS = ("team", "sale", "by")                  # chỉ người có quyền chia data mới lưu khi dán
CARE_COLS = ("status", "value", "reason", "solution")   # chăm sóc do sale / kế toán cập nhật — người khác dán thì bỏ qua
PFX = {"sale", "sales", "team", "nvkd", "kd", "nhom", "leader"}     # tiền tố bỏ khi so tên team / sale ("SALE AN" ≈ "An")
# SĐT Việt Nam trong ô có thể ghi nhiều số, có dấu cách / chấm / gạch giữa các chữ số: 0 hoặc 84 + 9 số (máy bàn 02x: 10 số)
PHONE_RE = re.compile(r"(?<!\d)(?:\+?84|0)[ .\-]?(?:2(?:[ .\-]?\d){9}|[1-9](?:[ .\-]?\d){8})(?!\d)")
_KV = {"sig": None}
_DONE = {}                                            # (tài khoản, mã băm bảng dán) → lúc lưu: bấm Lưu hai lần không nhập trùng


# ---------------------------------------------------------------------------
# Chuẩn hoá
# ---------------------------------------------------------------------------
def _now():
    return work._iso(work.now())


def _fold(s):
    """Bỏ dấu, đ → d, chữ thường, gộp khoảng trắng."""
    s = unicodedata.normalize("NFD", str(s or "").replace("đ", "d").replace("Đ", "D").lower())
    return " ".join("".join(c for c in s if unicodedata.category(c) != "Mn").split())


def _nkey(s):
    """Khoá so tên team / sale: bỏ dấu, chữ thường, bỏ tiền tố sale / sales / team / nvkd…"""
    w = re.sub(r"[^a-z0-9]+", " ", _fold(s)).split()
    while len(w) > 1 and w[0] in PFX:
        w = w[1:]
    return " ".join(w)


def _phones(s):
    """Các SĐT trong một ô → 9 số cuối của từng số (khoá so khớp). Không thấy số dạng 0… / 84… (Excel bỏ số 0 đầu) thì lấy theo từng
    đoạn cách nhau dấu phẩy / chấm phẩy / gạch chéo có 9–12 chữ số."""
    s, out = str(s or ""), []
    for m in PHONE_RE.finditer(s):
        d = re.sub(r"\D", "", m.group(0))[-9:]
        if d not in out:
            out.append(d)
    if not out:
        for part in re.split(r"[,;/|\n]+", s):
            d = re.sub(r"\D", "", part)
            if 9 <= len(d) <= 12 and d[-9:] not in out:
                out.append(d[-9:])
    return out


def _txt(v, k):
    s = str(v if v is not None else "").strip()
    s = "\n".join(" ".join(x.split()) for x in s.splitlines()).strip() if k in MULTI else " ".join(s.split())
    return s[:LIM.get(k, 200)]


def _money(v):
    """'39.480.000' / '39480000' / '3,5tr' / 3.5e6 → (số đồng hoặc None nếu trống / 0, đọc được?)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return (float(round(v)) if v > 0 else None), v >= 0
    s = _fold(v).replace(" ", "")
    if s in ("", "0", "-", "0d", "0đ"):
        return None, True
    m = re.fullmatch(r"([\d.,]+)(ty|tr|trieu|k|nghin|d|dong|vnd)?", s)
    if not m:
        return None, False
    mul = {"ty": 1e9, "tr": 1e6, "trieu": 1e6, "k": 1e3, "nghin": 1e3}.get(m[2] or "", 1)
    num = m[1]
    try:
        if mul > 1:
            x = float(num.replace(",", "."))
        elif re.fullmatch(r"\d+[.,]\d{1,2}", num):          # 1234.5 (số thập phân kiểu Excel)
            x = float(num.replace(",", "."))
        else:
            x = float(re.sub(r"\D", "", num) or 0)           # 39.480.000 → 39480000
    except ValueError:
        return None, False
    x = round(x * mul)
    return (float(x) if x > 0 else None), True


def _day(s, today):
    """Ngày nhập tự do → 'YYYY-MM-DD'; trống → ''; không đọc được → None. 'dd/mm' không có năm: năm nay (quá hôm nay hơn 1 tháng
    thì năm trước — sheet cũ ghi '23/09' cho tháng 9 vừa qua)."""
    s = str(s or "").strip()
    if not s:
        return ""
    try:
        m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.match(r"^(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?(?:\s.*)?$", s)
        if m:
            if m[3]:
                y = int(m[3])
                return date(y + 2000 if y < 100 else y, int(m[2]), int(m[1])).isoformat()
            d = date(today.year, int(m[2]), int(m[1]))
            if d > today + timedelta(days=31):
                d = date(today.year - 1, d.month, d.day)
            return d.isoformat()
        if re.fullmatch(r"\d{5}", s) and 30000 <= int(s) <= 70000:      # số ngày kiểu Excel
            return (date(1899, 12, 30) + timedelta(days=int(s))).isoformat()
    except ValueError:
        pass
    return None


def _dmy(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d and len(d) >= 10 else ""


def _status(s, reason="", solution=""):
    """Chữ trạng thái trong sheet → mã; trống mà đã ghi lý do / giải pháp = đang chăm; None = không hiểu."""
    f = _fold(s)
    if not f:
        return "care" if (reason or solution) else "open"
    if f in ST:
        return f
    if re.search(r"\bda (lay|mua|chot)|da ra don|\bchot\b", f):
        return "won"
    if re.search(r"chua (lay|mua)|khong (lay|mua)|that bai|tu choi", f):
        return "lost"
    if re.search(r"\bdang\b|cham|tu van|bao gia", f):
        return "care"
    if re.search(r"chua lien he|\bmoi\b", f):
        return "open"
    return None


def _src_key(s):
    return _fold(s) or ""


def _start(r):
    """Ngày bắt đầu tính đơn của một dòng data: ngày nhận, không có thì ngày nhập vào CRM."""
    return (r.get("received") or "") or (r.get("created") or "")[:10]


def _age_h(s, now):
    try:
        d = work._dt(s) if s else None
    except ValueError:
        d = None
    return max(0.0, (now - d).total_seconds() / 3600) if d else 0.0


def _log(old, by, text):
    try:
        L = json.loads(old or "[]")
    except ValueError:
        L = []
    L = (L if isinstance(L, list) else []) + [{"at": _now(), "by": by, "t": text}]
    return json.dumps(L[-40:], ensure_ascii=False)


async def _body(request):
    try:
        b = await request.json()
    except ValueError:
        raise HTTPException(400, "Dữ liệu gửi lên không hợp lệ")
    if not isinstance(b, dict):
        raise HTTPException(400, "Dữ liệu gửi lên không hợp lệ")
    return b


def _ids(v, low=1):
    """Danh sách số nguyên ≥ low (mã data: ≥ 1; số thứ tự dòng của bảng dán: ≥ 0), bỏ trùng."""
    out = []
    for x in v if isinstance(v, list) else [v]:
        if isinstance(x, bool):
            continue
        try:
            i = int(x)
        except (TypeError, ValueError):
            continue
        if i >= low and i not in out:
            out.append(i)
    return out[:5000]


# ---------------------------------------------------------------------------
# Team / sale trong CRM (Xếp team + tài khoản) — để chia, để khớp tên dán từ sheet, để biết ai là trưởng nhóm
# ---------------------------------------------------------------------------
def _people():
    hid, mg = set(reports.hidden_sales()), reports.merged_sales()

    def fix(s):
        s = (s or "").strip()
        return mg.get(s, s)
    team_of, teams = {}, []
    for r in db.rows("SELECT sale, team FROM teams ORDER BY position, team, sale"):
        t, s = (r["team"] or "").strip(), fix(r["sale"])
        if not t or t in SKIP_TEAMS or not s or s in hid:
            continue
        team_of.setdefault(s, t)
        if t not in teams:
            teams.append(t)
    sales = set(team_of)
    leads, users = {}, {}
    for r in db.rows("""SELECT u.username, u.sale_name, COALESCE(ro.scope,'') scope FROM crm_users u LEFT JOIN roles ro ON ro.code=u.role
                        WHERE COALESCE(u.active,1)=1 AND COALESCE(u.sale_name,'')<>''"""):
        s = fix(r["sale_name"])
        if not s or s in hid:
            continue
        sales.add(s)
        users.setdefault(s, []).append(r["username"])
        if r["scope"] == "team" and team_of.get(s):
            leads.setdefault(team_of[s], []).append({"sale": s, "username": r["username"]})
    return {"team_of": team_of, "teams": teams, "sales": sorted(sales, key=_fold), "leads": leads, "users": users}


def _matcher(P):
    """Khớp mềm tên team / sale dán từ sheet (bỏ dấu, bỏ tiền tố "sale"…): trả hàm team(chữ), sale(chữ) → (tên trong CRM | None, lý do)."""
    sale_k = {}
    for s in P["sales"]:
        sale_k.setdefault(_nkey(s), set()).add(s)
    lv = [{}, {}, {}]                 # tên team · tên trưởng nhóm · tên thành viên → team
    for t in P["teams"]:
        lv[0].setdefault(_nkey(t), set()).add(t)
    for t, L in P["leads"].items():
        for x in L:
            lv[1].setdefault(_nkey(x["sale"]), set()).add(t)
    for s, t in P["team_of"].items():
        lv[2].setdefault(_nkey(s), set()).add(t)

    def sale(x):
        c = sale_k.get(_nkey(x)) or set()
        if len(c) == 1:
            return next(iter(c)), ""
        return None, ("trùng nhiều sale: " + ", ".join(sorted(c))) if c else "không có sale này trong CRM"

    def team(x):
        k = _nkey(x)
        for d in lv:
            c = d.get(k)
            if c:
                return (next(iter(c)), "") if len(c) == 1 else (None, "trùng nhiều team: " + ", ".join(sorted(c)))
        return None, "không có team này ở Xếp team"
    return team, sale


# ---------------------------------------------------------------------------
# Phạm vi xem & quyền từng dòng
# ---------------------------------------------------------------------------
def _ctx(user, P=None):
    P = P or _people()
    assign = can(user, "data_assign")
    me = (user.get("sale_name") or "").strip()
    me = reports.merged_sales().get(me, me)
    lead_team = P["team_of"].get(me) if user.get("scope") == "team" and me else None
    members = {s for s, t in P["team_of"].items() if t == lead_team} | {me} if lead_team else set()
    return {"user": user, "username": user.get("username") or "", "name": user.get("display_name") or user.get("username") or "",
            "assign": assign, "full": assign or (user.get("scope") == "all" and "leads" in (user.get("pages") or [])),
            "me": me, "lead_team": lead_team, "members": members, "P": P}


def _where(c):
    if c["full"]:
        return "", ()
    cond, p = ["created_by=?"], [c["username"]]
    if c["lead_team"]:
        cond.append("team=?")
        p.append(c["lead_team"])
        cond.append(f"sale IN ({','.join('?' * len(c['members']))})")
        p += sorted(c["members"])
    if c["me"]:
        cond.append("sale=?")
        p.append(c["me"])
    return " AND (" + " OR ".join(cond) + ")", tuple(p)


def _sees(c, r):
    if c["full"] or r["created_by"] == c["username"]:
        return True
    if c["lead_team"] and (r["team"] == c["lead_team"] or (r["sale"] and r["sale"] in c["members"])):
        return True
    return bool(c["me"]) and r["sale"] == c["me"]


def _can(c, r):
    """Quyền trên một dòng: e sửa thông tin, d xoá, t chia team, s giao sale, c cập nhật chăm sóc."""
    edit = c["assign"] or (r["created_by"] == c["username"] and not r["team"] and not r["sale"])
    lead = bool(c["lead_team"]) and (r["team"] == c["lead_team"] or bool(r["sale"] and r["sale"] in c["members"]))
    f = {"e": edit, "d": edit, "t": c["assign"], "s": c["assign"] or (bool(c["lead_team"]) and r["team"] == c["lead_team"]),
         "c": c["assign"] or lead or (bool(c["me"]) and r["sale"] == c["me"])}
    return "".join(k for k, v in f.items() if v)


def _norm(r):
    if r:
        for k in ("team", "sale", "code", "name", "phone", "created_by"):
            r[k] = r.get(k) or ""
        r["status"] = r.get("status") if r.get("status") in ST else "open"
    return r


def _row(lid):
    return _norm(db.one("SELECT * FROM lead_data WHERE id=?", (lid,))) if lid else None


def _get(lid, c):
    r = _row(lid)
    if not r or not _sees(c, r):
        raise HTTPException(404, "Không tìm thấy data này (đã xoá hoặc không thuộc phạm vi của bạn)")
    return r


# ---------------------------------------------------------------------------
# Khớp KiotViet + tự đo chuyển đổi
# ---------------------------------------------------------------------------
def _kv_index():
    """Tra khách KiotViet theo mã KH / 9 số cuối SĐT (ưu tiên khách đang mở). Dựng lại khi bảng khách đổi."""
    s = db.one("""SELECT COUNT(*) n, MAX(id) m, MAX(COALESCE(modified_date,'')) md,
                  SUM(LENGTH(COALESCE(code,'')) + LENGTH(COALESCE(contact_number,'')) + LENGTH(COALESCE(name,''))) l FROM customers""") or {}
    sig = (config.DB_PATH, s.get("n"), s.get("m"), s.get("md"), s.get("l"))
    if _KV.get("sig") == sig:
        return _KV
    code, phone, ids = {}, {}, {}

    def put(d, k, e):
        o = d.get(k)
        if o is None or (not o["a"] and e["a"]):
            d[k] = e
    for c in db.rows("SELECT id, code, name, contact_number, COALESCE(is_active,1) a FROM customers ORDER BY id"):
        e = {"id": c["id"], "code": c["code"] or "", "name": c["name"] or "", "a": 1 if c["a"] else 0}
        ids[c["id"]] = e
        k = (c["code"] or "").strip().upper()
        if k:
            put(code, k, e)
        for p in _phones(c["contact_number"]):
            put(phone, p, e)
    _KV.update(sig=sig, code=code, phone=phone, id=ids)
    return _KV


def _kv_find(ix, code, phone):
    k = str(code or "").strip().upper()
    if k and k in ix["code"]:
        return ix["code"][k]
    for p in _phones(phone):
        if p in ix["phone"]:
            return ix["phone"][p]
    return None


def _kv_sales(cids):
    out = {}
    cids = [c for c in set(cids) if c]
    for i in range(0, len(cids), 400):
        part = cids[i:i + 400]
        for r in db.rows(f"SELECT c.id, {reports.sale_expr()} s FROM customers c WHERE c.id IN ({','.join('?' * len(part))})", tuple(part)):
            out[r["id"]] = r["s"]
    return out


def _rematch(rows):
    """Dòng chưa khớp khách KiotViet (customer_id trống) mà có mã KH / SĐT: khớp lại (khách mới tạo trên KiotViet sau khi nhận data)."""
    todo = [r for r in rows if r.get("customer_id") is None and ((r.get("code") or "").strip() or _phones(r.get("phone")))]
    if not todo:
        return
    ix, hits = _kv_index(), []
    for r in todo:
        k = _kv_find(ix, r.get("code"), r.get("phone"))
        if k:
            r["customer_id"] = k["id"]
            hits.append((k["id"], r["id"]))
    if hits:
        with db.cursor() as con:
            con.executemany("UPDATE lead_data SET customer_id=? WHERE id=? AND customer_id IS NULL", hits)


def _measure(rows):
    """Hoá đơn KiotViet tính cho từng dòng: hoá đơn hoàn thành > 0đ của khách đã khớp, từ ngày nhận; khách có nhiều dòng data thì mỗi hoá
    đơn tính cho dòng có ngày nhận gần nhất trước hoá đơn (xét mọi dòng của khách, kể cả dòng người xem không thấy)."""
    for r in rows:
        r["_inv"], r["_ret"] = [], 0.0
    byid = {r["id"]: r for r in rows}
    cids = sorted({r["customer_id"] for r in rows if (r.get("customer_id") or 0) > 0})
    for i in range(0, len(cids), 400):
        part = cids[i:i + 400]
        q = ",".join("?" * len(part))
        own = {}
        for x in db.rows(f"""SELECT id, customer_id c, COALESCE(NULLIF(received,''), substr(created,1,10)) s FROM lead_data
                             WHERE customer_id IN ({q})""", tuple(part)):
            own.setdefault(x["c"], []).append(((x["s"] or ""), x["id"]))
        if not own:
            continue
        for L in own.values():
            L.sort()
        first = min(L[0][0] for L in own.values()) or "0000-00-00"
        got = {}
        for v in db.rows(f"""SELECT i.id, i.customer_id c, i.code, substr(i.purchase_date,1,10) d, {reports.REV} v FROM invoices i
                             WHERE {reports.INV_OK} AND i.customer_id IN ({q}) AND i.purchase_date >= ? AND {reports.REV} > 0
                             ORDER BY i.purchase_date, i.id""", tuple(part) + (first,)):
            pick = None
            for s, lid in own.get(v["c"], ()):
                if s <= v["d"]:
                    pick = lid
            if pick in byid:
                got[v["id"]] = pick
                byid[pick]["_inv"].append({"id": v["id"], "code": v["code"], "d": v["d"], "v": v["v"] or 0})
        inv = list(got)
        for j in range(0, len(inv), 400):
            sub = inv[j:j + 400]
            for x in db.rows(f"SELECT invoice_id, SUM(total) v FROM returns WHERE invoice_id IN ({','.join('?' * len(sub))}) GROUP BY 1", tuple(sub)):
                byid[got[x["invoice_id"]]]["_ret"] += x["v"] or 0


def _compute(rows, now=None):
    """Gắn cho mỗi dòng: kết quả (res: won / lost / ''), giá trị, tự khớp KiotViet (auto), giai đoạn (stage) và trễ hạn (late)."""
    now = now or work.now()
    _rematch(rows)
    _measure(rows)
    for r in rows:
        for k in ("team", "sale", "status", "code", "name", "phone"):
            r[k] = r.get(k) or ""
        if r["status"] not in ST:
            r["status"] = "open"
        inv = r["_inv"]
        auto = bool(inv)
        r["auto"] = auto
        r["inv_n"] = len(inv)
        r["first_d"] = inv[0]["d"] if inv else ""
        r["auto_value"] = max(0.0, sum(x["v"] for x in inv) - r["_ret"]) if auto else 0.0
        r["res"] = "won" if auto or r["status"] == "won" else "lost" if r["status"] == "lost" else ""
        r["value"] = r["auto_value"] if auto else (r.get("value_manual") or 0.0) if r["status"] == "won" else 0.0
        if r["res"] == "won":
            r["stage"] = "won"
        elif not r["sale"]:
            r["stage"] = "cho-giao" if r["team"] else "chua-chia"
        else:
            r["stage"] = r["status"]
        if r["stage"] == "chua-chia":
            h, lim = _age_h(r.get("created"), now), LATE_ASSIGN_H
        elif r["stage"] == "cho-giao":
            h, lim = _age_h(r.get("team_at") or r.get("created"), now), LATE_ASSIGN_H
        elif r["stage"] == "open":
            h, lim = _age_h(r.get("sale_at") or r.get("created"), now), LATE_OPEN_H
        else:
            h, lim = 0.0, 0
        r["age_h"] = round(h, 1)
        r["late"] = bool(lim) and h > lim
    return rows


# ---------------------------------------------------------------------------
# Đọc danh sách + báo cáo
# ---------------------------------------------------------------------------
def _ymd(s, name):
    s = (s or "").strip()
    if s and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        raise HTTPException(400, f"{name} không hợp lệ (YYYY-MM-DD)")
    return s


def _load(c, f="", t=""):
    w, p = _where(c)
    cond = ""
    if f:
        cond += " AND COALESCE(NULLIF(received,''), substr(created,1,10)) >= ?"
        p += (f,)
    if t:
        cond += " AND COALESCE(NULLIF(received,''), substr(created,1,10)) <= ?"
        p += (t,)
    rows = db.rows(f"""SELECT * FROM lead_data WHERE 1=1{w}{cond}
                       ORDER BY COALESCE(NULLIF(received,''), substr(created,1,10)) DESC, id DESC""", p)
    return _compute(rows)


def _filt(rows, source="", team="", sale=""):
    sk = _src_key(source)
    out = []
    for r in rows:
        if source and (_src_key(r.get("source")) != sk if source != "__none__" else bool(r.get("source"))):
            continue
        if team and (r["team"] != team if team != "__none__" else bool(r["team"])):
            continue
        if sale and (r["sale"] != sale if sale != "__none__" else bool(r["sale"])):
            continue
        out.append(r)
    return out


def _hit(r, qf, qd):
    if qd and len(qd) >= 3 and qd in re.sub(r"\D", "", r.get("phone") or ""):
        return True
    hay = _fold(" ".join(str(r.get(k) or "") for k in ("name", "code", "phone", "source", "src_from", "interest", "team", "sale", "fb", "zalo")))
    return bool(qf) and qf in hay


def _pc(a, b):
    return round(a * 100.0 / b, 1) if b else None


def _labels(rows, key):
    """Chữ hiện cho mỗi nhóm nguồn (gộp hoa / thường, có dấu / không dấu): chữ dùng nhiều nhất."""
    cnt = {}
    for r in rows:
        v = (r.get(key) or "").strip()
        if v:
            d = cnt.setdefault(_src_key(v), {})
            d[v] = d.get(v, 0) + 1
    return {k: max(d.items(), key=lambda x: (x[1], x[0]))[0] for k, d in cnt.items()}


NO_SRC, NO_TEAM, NO_SALE, OTHER_SRC = "(Chưa ghi nguồn)", "(Chưa chia team)", "(Chưa giao sale)", "Khác / thiếu nguồn"


def _report(rows):
    """Như tab BÁO CÁO của sheet cũ: ô tổng + bảng theo nguồn / team / sale (đã phân = đã có sale nhận; ra đơn = đã lấy hàng)."""
    lab = _labels(rows, "source")
    src = lambda r: lab.get(_src_key(r.get("source")), "") or NO_SRC          # noqa: E731
    tot = len(rows)
    asg = sum(1 for r in rows if r["sale"])
    won = sum(1 for r in rows if r["res"] == "won")
    won_asg = sum(1 for r in rows if r["res"] == "won" and r["sale"])      # % ra đơn / đã phân: chỉ đơn của data đã có sale (CRM tự thấy
    lost = sum(1 for r in rows if r["res"] == "lost")                      # đơn cả ở data chưa giao — không để tỉ lệ vượt 100%)
    cnt = {}
    for r in rows:
        cnt[src(r)] = cnt.get(src(r), 0) + 1
    top = [k for k, _ in sorted(cnt.items(), key=lambda x: (-x[1], _fold(x[0]))) if k != NO_SRC][:4]

    def grp(key, cols=False):
        g = {}
        for r in rows:
            k = key(r)
            x = g.setdefault(k, {"k": k, "n": 0, "assigned": 0, "won": 0, "lost": 0, "value": 0.0, "by_src": [0] * (len(top) + 1)})
            x["n"] += 1
            x["assigned"] += 1 if r["sale"] else 0
            x["won"] += 1 if r["res"] == "won" else 0
            x["lost"] += 1 if r["res"] == "lost" else 0
            x["value"] += r["value"]
            s = src(r)
            x["by_src"][top.index(s) if s in top else len(top)] += 1
        out = sorted(g.values(), key=lambda x: (x["k"].startswith("("), -x["n"], _fold(x["k"])))
        for x in out:
            x["assigned_pct"], x["won_pct"], x["value"] = _pc(x["assigned"], x["n"]), _pc(x["won"], x["n"]), round(x["value"])
            x["share"] = _pc(x["assigned"], asg)
            if not cols:
                x.pop("by_src")
        return out
    return {"total": {"total": tot, "assigned": asg, "unassigned": tot - asg, "assigned_pct": _pc(asg, tot), "won": won, "lost": lost,
                      "pending": tot - won - lost, "care": sum(1 for r in rows if r["stage"] == "care"),
                      "no_team": sum(1 for r in rows if r["stage"] == "chua-chia"), "no_sale": sum(1 for r in rows if r["stage"] == "cho-giao"),
                      "won_pct": _pc(won, tot), "won_pct_assigned": _pc(won_asg, asg), "value": round(sum(r["value"] for r in rows)),
                      "auto": sum(1 for r in rows if r["auto"]), "auto_value": round(sum(r["auto_value"] for r in rows))},
            "by_source": grp(src), "by_team": grp(lambda r: r["team"] or NO_TEAM, True),
            "by_sale": grp(lambda r: r["sale"] or NO_SALE, True), "src_cols": top + [OTHER_SRC]}


def _meta(c, rows):
    P = c["P"]
    teams = P["teams"] if c["assign"] else ([c["lead_team"]] if c["lead_team"] else [])
    T = [{"team": t, "sales": sorted([s for s, x in P["team_of"].items() if x == t], key=_fold),
          "leads": [x["sale"] for x in P["leads"].get(t, [])]} for t in teams]
    used = db.rows("""SELECT source s, COUNT(*) n FROM lead_data WHERE COALESCE(source,'')<>'' GROUP BY 1 ORDER BY 2 DESC LIMIT 40""")
    seen, sources = set(), []
    for s in [x["s"] for x in used] + SOURCES:
        k = _src_key(s)
        if k and k not in seen:
            seen.add(k)
            sources.append(s.strip())
    frm = [x["s"] for x in db.rows("""SELECT src_from s, COUNT(*) n FROM lead_data WHERE COALESCE(src_from,'')<>'' GROUP BY 1 ORDER BY 2 DESC LIMIT 40""")]
    last = db.one("SELECT source FROM lead_data WHERE created_by=? AND COALESCE(source,'')<>'' ORDER BY id DESC LIMIT 1", (c["username"],))
    return {"can": {"assign": c["assign"], "lead": c["lead_team"], "bulk": c["assign"] or bool(c["lead_team"]), "full": c["full"]},
            "me": c["me"], "teams": T,
            "no_team_sales": [s for s in P["sales"] if s not in P["team_of"]] if c["assign"] else [],
            "sources": sources, "src_from": frm,
            "my_source": (last or {}).get("source") or DEPT_SOURCE.get((c["user"].get("dept") or "").upper(), ""),
            "f_teams": sorted({r["team"] for r in rows if r["team"]}, key=_fold), "f_sales": sorted({r["sale"] for r in rows if r["sale"]}, key=_fold),
            "cols": [n for _, n in COLS], "stages": STAGE, "late": {"assign": LATE_ASSIGN_H, "open": LATE_OPEN_H}}


LIST_KEYS = ("id", "code", "name", "phone", "fb", "source", "src_from", "interest", "received", "team", "sale", "status", "zalo",
             "created_name", "created", "stage", "res", "value", "auto", "late", "age_h", "first_d", "inv_n")


def _slim(c, r, kv=None):
    out = {k: r.get(k) for k in LIST_KEYS}
    out["value"] = round(out["value"] or 0)
    out["reason"] = (r.get("reason") or "")[:200]
    out["solution"] = (r.get("solution") or "")[:200]
    out["can"] = _can(c, r)
    if kv and (r.get("customer_id") or 0) > 0 and r["customer_id"] in kv:
        e = kv[r["customer_id"]]
        out["kv"] = [e["code"], e["name"]]
    return out


@router.get("")
def data_list(from_d: str = Query("", alias="from"), to_d: str = Query("", alias="to"), source: str = "", team: str = "", sale: str = "",
              state: str = "", q: str = "", lim: int = LIST_LIM, user=Depends(current_user)):
    """Danh sách data trong phạm vi xem (kỳ theo ngày nhận) + số theo tình trạng + báo cáo + thông tin để chia / lọc."""
    c = _ctx(user)
    f, t = _ymd(from_d, "Từ ngày"), _ymd(to_d, "Đến ngày")
    base = _load(c, f, t)
    rows = _filt(base, source, team, sale)
    qf, qd = _fold(q), re.sub(r"\D", "", q or "")
    hits = [r for r in rows if _hit(r, qf, qd)] if (q or "").strip() else rows
    counts = {k: 0 for k in STAGE}
    for r in hits:
        counts[r["stage"]] += 1
    counts["all"] = len(hits)
    counts["late"] = sum(1 for r in hits if r["late"])
    show = [r for r in hits if not state or r["stage"] == state or (state == "late" and r["late"])]
    lim = max(20, min(int(lim or LIST_LIM), 5000))
    kv = _kv_index()["id"]
    meta = _meta(c, base)                       # danh sách team / sale của ô lọc: theo cả kỳ, không theo ô đang lọc
    return {"rows": [_slim(c, r, kv) for r in show[:lim]], "n": len(show),
            "ids": [r["id"] for r in show if set(_can(c, r)) & {"t", "s"}] if meta["can"]["bulk"] else [],
            "counts": counts, "report": _report(rows), "meta": meta, "from": f, "to": t}


@router.get("/report")
def data_report(from_d: str = Query("", alias="from"), to_d: str = Query("", alias="to"), source: str = "", team: str = "", sale: str = "",
                user=Depends(current_user)):
    """Báo cáo data khách mới (như tab BÁO CÁO của sheet cũ) theo kỳ ngày nhận, đúng phạm vi xem."""
    c = _ctx(user)
    f, t = _ymd(from_d, "Từ ngày"), _ymd(to_d, "Đến ngày")
    return {"from": f, "to": t, **_report(_filt(_load(c, f, t), source, team, sale))}


@router.get("/{lid}")
def data_one(lid: int, user=Depends(current_user)):
    c = _ctx(user)
    r = _compute([_get(lid, c)])[0]
    out = {k: v for k, v in r.items() if not k.startswith("_") and k != "log"}
    out["value"], out["auto_value"] = round(r["value"]), round(r["auto_value"])
    out["can"] = _can(c, r)
    out["inv"] = r["_inv"][-50:]
    out["returned"] = round(r["_ret"])
    try:
        out["log"] = json.loads(r.get("log") or "[]")
    except ValueError:
        out["log"] = []
    cid = r.get("customer_id") or 0
    if cid > 0:
        e = _kv_index()["id"].get(cid)
        if e:
            out["kv"] = {"id": cid, "code": e["code"], "name": e["name"], "sale": _kv_sales([cid]).get(cid, ""), "active": bool(e["a"])}
    out["kv_off"] = r.get("customer_id") == 0
    out["meta"] = {"can": {"assign": c["assign"], "lead": c["lead_team"]}}
    return out


# ---------------------------------------------------------------------------
# Thêm / sửa / xoá
# ---------------------------------------------------------------------------
def _recent(today, skip_id=None):
    """Data đã có trong 90 ngày (theo ngày nhận / ngày nhập): tra trùng SĐT, mã KH; dòng không có SĐT / mã thì theo tên + ngày nhận."""
    since = (today - timedelta(days=DUP_DAYS)).isoformat()
    p, cd, nm = {}, {}, {}
    for r in db.rows("""SELECT id, code, name, phone, received, created, team, sale FROM lead_data
                        WHERE COALESCE(NULLIF(received,''), substr(created,1,10)) >= ? ORDER BY id""", (since,)):
        if r["id"] == skip_id:
            continue
        for x in _phones(r["phone"]):
            p.setdefault(x, r)
        k = (r["code"] or "").strip().upper()
        if k:
            cd.setdefault(k, r)
        if not _phones(r["phone"]) and not k and (r["name"] or "").strip():
            nm.setdefault((_fold(r["name"]), _start(r)), r)
    return {"p": p, "c": cd, "n": nm}


def _dup_of(rec, code, phone, name, day):
    for x in _phones(phone):
        if x in rec["p"]:
            return rec["p"][x]
    k = (code or "").strip().upper()
    if k and k in rec["c"]:
        return rec["c"][k]
    if not _phones(phone) and not k and name:
        return rec["n"].get((_fold(name), day))
    return None


def _dup_text(d):
    who = d.get("sale") or d.get("team") or "chưa chia"
    return f"Trùng data đã có: {d.get('name') or d.get('phone') or ''} · nhận {_dmy(_start(d))} · {who}"


def _clean(b, today):
    f = {k: _txt(b.get(k), k) for k in ("code", "name", "phone", "fb", "source", "src_from", "interest", "note")}
    day = _day(b.get("received"), today)
    if day is None:
        raise HTTPException(400, "Ngày nhận khách chưa đúng (ngày / tháng / năm)")
    f["received"] = day or today.isoformat()
    return f


def _leader_users(P, team):
    return [x["username"] for x in P["leads"].get(team, [])]


def _tell(c, msgs):
    """Gửi thông báo trong CRM (chuông + thông báo đẩy) — gọi SAU khi giao dịch ghi đã xong (notify ghi bảng thông báo bằng kết nối khác)."""
    for text, to in msgs:
        to = sorted(set(to) - {c["username"], ""})
        if to and text:
            live.emit("newdata", c["username"], c["name"], text, notify=to)


def _assign(con, c, rows, team=None, sale=None):
    """Chia team (team không None; '' = bỏ chia) hoặc giao sale (sale không None; '' = bỏ giao) cho các dòng đã kiểm quyền; ghi ai đổi,
    lúc nào vào nhật ký dòng. Đổi team mà sale đang giữ thuộc team khác → bỏ sale; bỏ chia → bỏ cả sale. Giao sale → team theo Xếp team
    của sale đó; đổi sang sale khác → về Chưa liên hệ (trừ data đã lấy hàng). Trả (số dòng đã đổi, thông báo cần gửi sau khi lưu)."""
    P, now, by = c["P"], _now(), c["name"]
    done = []
    for r in rows:
        upd, notes = {}, []
        if team is not None:
            if team == r["team"]:
                continue
            upd.update(team=team, team_by=by if team else "", team_at=now if team else "")
            notes.append(f"Chia cho team {team}" if team else f"Bỏ chia team {r['team']}")
            st = P["team_of"].get(r["sale"]) if r["sale"] else None
            if r["sale"] and (not team or (st and st != team)):
                upd.update(sale="", sale_by="", sale_at="")
                notes.append(f"bỏ sale {r['sale']}" + (" (không thuộc team mới)" if team else ""))
        else:
            if sale == r["sale"]:
                continue
            upd.update(sale=sale, sale_by=by if sale else "", sale_at=now if sale else "")
            notes.append(f"Giao cho sale {sale}" if sale else f"Bỏ giao sale {r['sale']}")
            st = P["team_of"].get(sale) if sale else None
            if st and st != r["team"]:
                upd.update(team=st, team_by=by, team_at=now)
                notes.append(f"team {st}")
            if sale and r["status"] != "won":
                upd["status"] = "open"
        upd["log"] = _log(r.get("log"), c["name"], " · ".join(notes))
        upd["updated"], upd["updated_by"] = now, c["username"]
        con.execute(f"UPDATE lead_data SET {', '.join(k + '=?' for k in upd)} WHERE id=?", tuple(upd.values()) + (r["id"],))
        r.update(upd)
        done.append(r)
    msgs = []
    one = (done[0].get("name") or done[0].get("phone") or "") if len(done) == 1 else ""
    if done and team:
        msgs.append((f"{c['name']} chia {len(done)} data khách mới cho team {team}" + (f": {one}" if one else "") + " — giao cho sale trong team",
                     _leader_users(P, team)))
    elif done and sale:
        msgs.append((f"{c['name']} giao {len(done)} data khách mới cho bạn" + (f": {one}" if one else "") + " — liên hệ khách trong 24 giờ",
                     P["users"].get(sale, [])))
    return len(done), msgs


@router.post("")
async def data_save(request: Request, user=Depends(current_user)):
    """Thêm một data (form) hoặc sửa thông tin gốc ({id, …}). Trùng SĐT / mã KH với data 90 ngày gần đây thì hỏi lại (force=true để vẫn lưu)."""
    b = await _body(request)
    c = _ctx(user)
    today = work.now().date()
    f = _clean(b, today)
    if not f["name"] and not f["phone"]:
        raise HTTPException(400, "Nhập tên hoặc SĐT khách")
    lid = _ids(b.get("id"))
    old = _get(lid[0], c) if lid else None
    if old and "e" not in _can(c, old):
        raise HTTPException(403, "Data đã chia cho team / sale — chỉ kế toán (quyền chia data) sửa được thông tin")
    team, sale = _txt(b.get("team"), "team"), _txt(b.get("sale"), "sale")
    if not old and (team or sale) and not c["assign"]:
        raise HTTPException(403, "Chỉ kế toán (quyền chia data) chia data cho team / sale")
    P = c["P"]
    if team and team not in P["teams"]:
        raise HTTPException(400, "Không có team này ở Xếp team")
    if sale and sale not in P["sales"]:
        raise HTTPException(400, "Không có sale này trong CRM")
    if not b.get("force"):
        d = _dup_of(_recent(today, old["id"] if old else None), f["code"], f["phone"], f["name"], f["received"])
        if d and not (old and d["id"] == old["id"]):
            return {"ok": False, "dup": True, "message": _dup_text(d)}
    kv = _kv_find(_kv_index(), f["code"], f["phone"])
    now, msgs = _now(), []
    with db.cursor() as con:
        if old:
            cid = old["customer_id"]
            if f["code"] != (old["code"] or "") or _phones(f["phone"]) != _phones(old["phone"]):
                cid = kv["id"] if kv else None                       # đổi mã / SĐT: khớp lại KiotViet
            con.execute("""UPDATE lead_data SET code=?, name=?, phone=?, fb=?, source=?, src_from=?, interest=?, received=?, note=?, customer_id=?,
                           log=?, updated=?, updated_by=? WHERE id=?""",
                        (f["code"], f["name"], f["phone"], f["fb"], f["source"], f["src_from"], f["interest"], f["received"], f["note"], cid,
                         _log(old.get("log"), c["name"], "Sửa thông tin"), now, c["username"], old["id"]))
            rid = old["id"]
        else:
            rid = con.execute("""INSERT INTO lead_data(code,name,phone,fb,source,src_from,interest,received,note,status,customer_id,log,
                                 created,created_by,created_name,updated,updated_by) VALUES(?,?,?,?,?,?,?,?,?,'open',?,?,?,?,?,?,?)""",
                              (f["code"], f["name"], f["phone"], f["fb"], f["source"], f["src_from"], f["interest"], f["received"], f["note"],
                               kv["id"] if kv else None, _log("[]", c["name"], "Thêm data"), now, c["username"], c["name"], now,
                               c["username"])).lastrowid
            if team or sale:
                r = _norm(dict(con.execute("SELECT * FROM lead_data WHERE id=?", (rid,)).fetchone()))
                for kw in ({"team": team}, {"sale": sale}):
                    if next(iter(kw.values())):
                        msgs += _assign(con, c, [r], **kw)[1]
    _tell(c, msgs)
    info = ""
    if kv:
        info = f"Đã là khách KiotViet: {kv['code']} · {kv['name']} (sale {_kv_sales([kv['id']]).get(kv['id'], '')})"
    return {"ok": True, "id": rid, "info": info}


@router.post("/delete")
async def data_delete(request: Request, user=Depends(current_user)):
    """Xoá hẳn data ({ids}): người nhập (data chưa chia) hoặc người có quyền chia data."""
    b = await _body(request)
    c = _ctx(user)
    ids = _ids(b.get("ids") if "ids" in b else b.get("id"))
    rows = [r for r in (_row(i) for i in ids) if r and _sees(c, r)]
    ok = [r["id"] for r in rows if "d" in _can(c, r)]
    if not ok:
        raise HTTPException(403 if rows else 404, "Chỉ người nhập (khi data chưa chia) hoặc kế toán xoá được data này" if rows else "Không tìm thấy data")
    with db.cursor() as con:
        con.execute(f"DELETE FROM lead_data WHERE id IN ({','.join('?' * len(ok))})", tuple(ok))
    return {"ok": True, "n": len(ok), "skipped": len(ids) - len(ok)}


@router.post("/assign")
async def data_assign(request: Request, user=Depends(current_user)):
    """{ids, team} chia cho team (quyền data_assign; team '' = bỏ chia) · {ids, sale} giao cho sale (data_assign mọi team; trưởng nhóm data
    của team mình cho sale trong team; sale '' = bỏ giao)."""
    b = await _body(request)
    c = _ctx(user)
    P = c["P"]
    ids = _ids(b.get("ids"))
    if "team" in b and not c["assign"]:
        raise HTTPException(403, "Chỉ kế toán / người có quyền chia data mới chia data cho team")
    if "team" not in b and "sale" in b and not c["assign"] and not c["lead_team"]:
        raise HTTPException(403, "Chỉ trưởng nhóm hoặc kế toán giao data cho sale")
    if not ids:
        raise HTTPException(400, "Chọn data cần chia")
    rows = [r for r in (_row(i) for i in ids) if r and _sees(c, r)]
    if not rows:
        raise HTTPException(404, "Không tìm thấy data")
    skipped = []
    if "team" in b:
        team = _txt(b.get("team"), "team")
        if team and team not in P["teams"]:
            raise HTTPException(400, "Không có team này ở Xếp team")
        ok = rows
    elif "sale" in b:
        sale = _txt(b.get("sale"), "sale")
        if sale and sale not in (P["sales"] if c["assign"] else c["members"]):
            raise HTTPException(403 if not c["assign"] else 400,
                                "Sale này không thuộc team của bạn" if not c["assign"] else "Không có sale này trong CRM")
        ok = [r for r in rows if "s" in _can(c, r)]
        skipped = [{"id": r["id"], "why": "data không thuộc team của bạn"} for r in rows if r not in ok]
        if not ok:
            raise HTTPException(403, "Data này không thuộc team của bạn — chỉ giao được data đã chia cho team mình")
    else:
        raise HTTPException(400, "Chọn team hoặc sale")
    with db.cursor() as con:
        n, msgs = _assign(con, c, ok, team=team) if "team" in b else _assign(con, c, ok, sale=sale)
    _tell(c, msgs)
    return {"ok": True, "n": n, "skipped": skipped}


@router.post("/care")
async def data_care(request: Request, user=Depends(current_user)):
    """Cập nhật chăm sóc: {id, status (open|care|won|lost), reason, solution, zalo, note, value (giá trị lấy hàng khi không tự khớp KiotViet)}."""
    b = await _body(request)
    c = _ctx(user)
    r = _get((_ids(b.get("id")) or [0])[0], c)
    if "c" not in _can(c, r):
        raise HTTPException(403, "Chỉ sale được giao, trưởng nhóm của team hoặc kế toán cập nhật chăm sóc data này")
    upd, notes = {}, []
    if "status" in b:
        st = str(b.get("status") or "")
        if st not in ST:
            raise HTTPException(400, "Trạng thái không hợp lệ")
        if st != (r["status"] or "open"):
            upd["status"] = st
            notes.append(f"{ST.get(r['status'] or 'open', '')} → {ST[st]}")
    for k in ("reason", "solution", "zalo", "note"):
        if k in b:
            v = _txt(b.get(k), k)
            if v != (r.get(k) or ""):
                upd[k] = v
                notes.append({"reason": "lý do", "solution": "giải pháp", "zalo": "link nhóm", "note": "ghi chú"}[k])
    if "value" in b:
        v, ok = _money(b.get("value"))
        if not ok:
            raise HTTPException(400, "Giá trị lấy hàng chưa đúng (vd 3.500.000)")
        if v != r.get("value_manual"):
            upd["value_manual"] = v
            notes.append("giá trị " + (f"{v:,.0f}".replace(",", ".") if v else "trống"))
    if not upd:
        return {"ok": True, "changed": 0}
    upd["log"] = _log(r.get("log"), c["name"], "Cập nhật: " + ", ".join(notes))
    upd["updated"], upd["updated_by"] = _now(), c["username"]
    with db.cursor() as con:
        con.execute(f"UPDATE lead_data SET {', '.join(k + '=?' for k in upd)} WHERE id=?", tuple(upd.values()) + (r["id"],))
    return {"ok": True, "changed": len(notes)}


@router.post("/unmatch")
async def data_unmatch(request: Request, user=Depends(current_user)):
    """Kế toán bỏ khớp khách KiotViet CRM tự khớp nhầm ({id, off: true}) hoặc cho khớp lại ({id, off: false})."""
    b = await _body(request)
    c = _ctx(user)
    if not c["assign"]:
        raise HTTPException(403, "Chỉ kế toán (quyền chia data) bỏ / khớp lại khách KiotViet")
    r = _get((_ids(b.get("id")) or [0])[0], c)
    off = b.get("off", True) is not False
    with db.cursor() as con:
        con.execute("UPDATE lead_data SET customer_id=?, log=?, updated=?, updated_by=? WHERE id=?",
                    (0 if off else None, _log(r.get("log"), c["name"], "Bỏ khớp khách KiotViet" if off else "Khớp lại khách KiotViet"),
                     _now(), c["username"], r["id"]))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Dán từ Excel / Google Sheet: Xem trước (chưa lưu) → bỏ tích dòng không muốn → Lưu (máy chủ đọc lại chính bảng dán)
# ---------------------------------------------------------------------------
def _grid(text):
    text = str(text or "")
    if len(text) > 3_000_000:
        raise HTTPException(400, "Dữ liệu dán quá lớn — chia làm nhiều lần")
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    try:
        return [r for r in ([x.strip() for x in row] for row in csv.reader(io.StringIO(text), delimiter="\t", strict=False)) if any(r)]
    except csv.Error:
        raise HTTPException(400, "Không đọc được bảng dán — chép lại từ Excel / Google Sheet rồi dán")


def _keys(cells):
    out, used = [], set()
    for cell in cells:
        f, k = _fold(cell), None
        if f:
            for key, rx in HEAD:
                if re.search(rx, f):
                    k = key
                    break
        if k in used:
            k = None
        if k:
            used.add(k)
        out.append(k)
    return out


def _layout(grid):
    """(có dòng tiêu đề?, khoá từng cột, các dòng dữ liệu). Tìm dòng tiêu đề trong 3 dòng đầu (bỏ dòng tên báo cáo phía trên);
    không có thì đọc theo thứ tự cột của sheet — cột đầu không phải số thứ tự thì hiểu là dán từ cột Mã KH."""
    for i, cells in enumerate(grid[:3]):
        ks = _keys(cells)
        got = {k for k in ks if k}
        if got & {"name", "phone", "code"} and (len(got) >= 3 or (len(got) == 2 and not any(_phones(x) for x in cells))):
            return True, ks, grid[i + 1:]                    # 2 cột (vd "Tên khách · SĐT") cũng là tiêu đề nếu dòng không có SĐT nào
    keys = [k for k, _ in COLS]
    if grid and not all(re.fullmatch(r"\d{0,5}", (r[0] if r else "").strip()) for r in grid):
        keys = keys[1:]
    return False, keys, grid


def _read(text, c):
    """Đọc + kiểm từng dòng của bảng dán. Dùng chung cho Xem trước và Lưu."""
    today = work.now().date()
    head, keys, data = _layout(_grid(text))
    idx = {k: i for i, k in enumerate(keys) if k}
    rows = []
    for cells in data:
        d = {k: _txt(cells[idx[k]] if k in idx and idx[k] < len(cells) else "", k) for k in FIELDS}
        if any(d.values()):
            rows.append(d)
    if not rows:
        raise HTTPException(400, "Chưa đọc được dòng nào — chép các dòng trong sheet (Ctrl + C) rồi dán vào ô")
    if len(rows) > MAX_ROWS:
        raise HTTPException(400, f"Mỗi lần dán tối đa {MAX_ROWS} dòng — chia làm nhiều lần")
    assign = c["assign"]
    P = c["P"]
    tm, sm = _matcher(P) if assign else (None, None)
    ignored = [] if assign else [COL_NAME[k] for k in ASSIGN_COLS + CARE_COLS if k in idx and any(r[k] for r in rows)]
    ix, rec = _kv_index(), _recent(today)
    seen = {"p": {}, "c": {}, "n": {}}
    out, last = [], ""
    for i, d in enumerate(rows):
        warn, err = [], ""

        def w(k, t):
            warn.append({"k": k, "t": t})
        if not (d["name"] or d["phone"] or d["code"]):
            err = "Thiếu tên, SĐT và mã KH"
        if d["phone"] and re.search(r"[^\d\s.,;/+()\-–]", d["phone"]):
            w("cols", "Ô SĐT có chữ — kiểm tra thứ tự cột (nên chép cả dòng tiêu đề)")
        if d["name"] and re.fullmatch(r"[\d\s.+()\-]{9,}", d["name"]):
            w("cols", "Ô tên giống SĐT — kiểm tra thứ tự cột (nên chép cả dòng tiêu đề)")
        day = _day(d["received"], today)
        if day is None:
            fb = last or today.isoformat()
            w("date", f"Ngày nhận “{d['received']}” không đọc được — lấy {_dmy(fb)}")
            day = fb
        elif not day:
            day = last or today.isoformat()
            w("date", f"Không ghi ngày nhận — lấy {'ngày của dòng trên' if last else 'hôm nay'} {_dmy(day)}")
        else:
            last = day
            if day > today.isoformat():
                w("date", "Ngày nhận sau hôm nay")
        team = sale = ""
        extra = []
        status, value = "open", None
        if assign:
            if d["team"]:
                team, why = tm(d["team"])
                if not team:
                    team = ""
                    w("team", f"TEAM “{d['team']}” {why} — để trống, chia sau")
                    extra.append(f"TEAM trong sheet: {d['team']}")
            if d["sale"]:
                sale, why = sm(d["sale"])
                if not sale:
                    sale = ""
                    w("sale", f"Người nhận “{d['sale']}” {why} — để trống, giao sau")
                    extra.append(f"Người nhận trong sheet: {d['sale']}")
            st = P["team_of"].get(sale) if sale else None
            if st:
                if team and team != st:
                    w("team", f"{sale} đang ở team {st} (Xếp team) — CRM ghi team {st}")
                team = st
            status = _status(d["status"], d["reason"], d["solution"])
            if status is None:
                w("status", f"Trạng thái “{d['status']}” không rõ — để Chưa liên hệ")
                status = "open"
            value, ok = _money(d["value"])
            if not ok:
                w("value", f"Giá trị “{d['value']}” không đọc được — bỏ trống")
        dup = _dup_of(rec, d["code"], d["phone"], d["name"], day)
        if dup:
            w("dup", _dup_text(dup))
        twin = _dup_of(seen, d["code"], d["phone"], d["name"], day)
        if twin is not None:
            w("dup_paste", f"Trùng dòng {twin['i'] + 1} trong bảng dán")
        me = {"i": i, "name": d["name"], "phone": d["phone"], "received": day, "sale": sale, "team": team}
        for x in _phones(d["phone"]):
            seen["p"].setdefault(x, me)
        if d["code"]:
            seen["c"].setdefault(d["code"].strip().upper(), me)
        if not _phones(d["phone"]) and not d["code"] and d["name"]:
            seen["n"].setdefault((_fold(d["name"]), day), me)
        k = _kv_find(ix, d["code"], d["phone"])
        if d["code"] and not (k and k["code"].strip().upper() == d["code"].strip().upper()):
            w("code", f"Mã KH {d['code']} chưa có trên KiotViet")
        note = "\n".join(x for x in [d["note"]] + extra if x)
        out.append({"i": i, "pick": not err and not dup and twin is None, "err": err, "warn": warn, "name": d["name"], "phone": d["phone"],
                    "code": d["code"], "fb": d["fb"], "source": d["source"], "src_from": d["src_from"], "interest": d["interest"],
                    "received": day, "team": team, "sale": sale, "by": d["by"] if assign else "", "status": status,
                    "status_label": ST[status], "value": value, "reason": d["reason"] if assign else "", "solution": d["solution"] if assign else "",
                    "zalo": d["zalo"], "note": note[:LIM["note"]], "_cid": k["id"] if k else None, "_kv": k})
    sales = _kv_sales([x["_cid"] for x in out if x["_cid"]])
    for x in out:
        k = x["_kv"]
        if k:
            x["warn"].append({"k": "kiot", "t": f"Đã là khách KiotViet: {k['code']} · {k['name']} · sale {sales.get(k['id'], '')}"})
    return {"head": head, "cols": [COL_NAME.get(k, "") if k else "" for k in keys], "ignored": ignored, "rows": out, "assign": assign}


def _pub(res):
    return {**res, "rows": [{k: v for k, v in x.items() if not k.startswith("_")} for x in res["rows"]]}


@router.post("/preview")
async def data_preview(request: Request, user=Depends(current_user)):
    """Xem trước bảng dán (chưa lưu): từng dòng đọc được gì, trùng data / khách KiotViet, TEAM / người nhận không khớp, ngày sai."""
    b = await _body(request)
    return _pub(_read(b.get("text"), _ctx(user)))


@router.post("/import")
async def data_import(request: Request, user=Depends(current_user)):
    """Lưu bảng dán: {text, skip: [số thứ tự dòng bỏ tích]}. Máy chủ đọc lại chính bảng dán (không dùng bản trình duyệt đã tách).
    Người có quyền chia data: giữ TEAM / người nhận / trạng thái / giá trị / lý do / giải pháp (chuyển dữ liệu cũ của sheet); người khác chỉ
    lưu thông tin khách. Data cũ đã có team / sale không báo ai; data nhận hôm nay / hôm qua thì báo trưởng nhóm / sale nhận."""
    b = await _body(request)
    c = _ctx(user)
    skip = set(_ids(b.get("skip") or [], low=0))
    key = (c["username"], hashlib.sha1((str(b.get("text") or "") + json.dumps(sorted(skip))).encode("utf-8")).hexdigest())
    t0 = time.time()
    for k, at in list(_DONE.items()):
        if t0 - at > 120:
            _DONE.pop(k, None)
    if key in _DONE:
        raise HTTPException(409, "Bảng này vừa được lưu — mở lại tab để xem data đã nhập")
    res = _read(b.get("text"), c)
    today = work.now().date()
    fresh = (today - timedelta(days=1)).isoformat()
    now, made, tell = _now(), 0, {}
    with db.cursor() as con:
        for x in res["rows"]:
            if x["i"] in skip or x["err"]:
                continue
            at = now if x["received"] >= fresh else x["received"] + "T00:00"
            by = x["by"] or c["name"]
            log = _log("[]", c["name"], "Dán từ Excel" + (f" · team {x['team']}" if x["team"] else "") + (f" · sale {x['sale']}" if x["sale"] else ""))
            con.execute("""INSERT INTO lead_data(code,name,phone,fb,source,src_from,interest,received,team,team_by,team_at,sale,sale_by,sale_at,
                           status,reason,solution,zalo,value_manual,customer_id,note,log,created,created_by,created_name,updated,updated_by)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (x["code"], x["name"], x["phone"], x["fb"], x["source"], x["src_from"], x["interest"], x["received"],
                         x["team"], by if x["team"] else "", at if x["team"] else "", x["sale"], by if x["sale"] else "", at if x["sale"] else "",
                         x["status"], x["reason"], x["solution"], x["zalo"], x["value"], x["_cid"], x["note"], log,
                         now, c["username"], c["name"], now, c["username"]))
            made += 1
            if x["received"] >= fresh and (x["team"] or x["sale"]):
                to = tuple(c["P"]["users"].get(x["sale"], [])) if x["sale"] else tuple(_leader_users(c["P"], x["team"]))
                tell.setdefault((x["sale"] and "s:" + x["sale"]) or "t:" + x["team"], [to, 0])[1] += 1
    _DONE[key] = t0
    _tell(c, [((f"{c['name']} giao {n} data khách mới cho bạn — liên hệ khách trong 24 giờ" if k[:2] == "s:"
                else f"{c['name']} chia {n} data khách mới cho team {k[2:]} — giao cho sale trong team"), to) for k, (to, n) in tell.items()])
    return {"ok": True, "created": made, "skipped": len(res["rows"]) - made}


# ---------------------------------------------------------------------------
# Việc cần làm (extras.inbox): người có quyền chia data → data chưa chia; trưởng nhóm → data của team chưa giao sale; sale → data giao
# cho mình chưa liên hệ (bỏ data đã tự khớp đơn KiotViet)
# ---------------------------------------------------------------------------
def inbox_box(user):
    c = _ctx(user)
    cond, p = [], []
    if c["assign"]:
        cond.append("(COALESCE(team,'')='' AND COALESCE(sale,'')='')")
    if c["lead_team"]:
        cond.append("(team=? AND COALESCE(sale,'')='')")
        p.append(c["lead_team"])
    if c["me"]:
        cond.append("(sale=? AND COALESCE(status,'open')='open')")
        p.append(c["me"])
    if not cond:
        return {}
    rows = _compute(db.rows(f"SELECT * FROM lead_data WHERE {' OR '.join(cond)} ORDER BY COALESCE(NULLIF(sale_at,''), created), id", tuple(p)))
    box = {}
    if c["assign"]:
        L = [r for r in rows if r["stage"] == "chua-chia"]
        if L:
            box.update(unassigned=len(L), unassigned_late=sum(1 for r in L if r["late"]))
    if c["lead_team"]:
        L = [r for r in rows if r["stage"] == "cho-giao" and r["team"] == c["lead_team"]]
        if L:
            box.update(team=c["lead_team"], team_wait=len(L), team_late=sum(1 for r in L if r["late"]))
    if c["me"]:
        L = [r for r in rows if r["stage"] == "open" and r["sale"] == c["me"]]
        if L:
            L.sort(key=lambda r: (not r["late"], r.get("sale_at") or r.get("created") or ""))
            box.update(mine_open=len(L), mine_late=sum(1 for r in L if r["late"]),
                       mine_rows=[{"id": r["id"], "name": r["name"], "phone": r["phone"], "source": r.get("source") or "",
                                   "interest": r.get("interest") or "", "received": r.get("received") or "", "late": r["late"]} for r in L[:5]])
    return box


def inbox_count(box):
    """Số cộng vào "việc cần làm": mỗi khối chia / giao là 1 việc, mỗi data sale chưa liên hệ là 1 việc."""
    return (1 if box.get("unassigned") else 0) + (1 if box.get("team_wait") else 0) + int(box.get("mine_open") or 0)


def brief_parts(box):
    out = []
    if box.get("unassigned"):
        out.append(f"{box['unassigned']} data khách mới chưa chia team")
    if box.get("team_wait"):
        out.append(f"{box['team_wait']} data của team chờ giao sale")
    if box.get("mine_open"):
        out.append(f"{box['mine_open']} data khách mới chưa liên hệ")
    return out
