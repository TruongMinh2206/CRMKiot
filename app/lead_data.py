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
Chống dò doanh số khách bất kỳ (nhập mã KH / SĐT + lùi ngày nhận): người không có data_assign chỉ ghi ngày nhận trong 31 ngày trước ngày
nhập (BACK_DAYS); tên, sale phụ trách, từng hoá đơn của khách đã khớp chỉ hiện cho người xem được hồ sơ khách đó (_kv_see) — người khác chỉ
thấy tình trạng + tổng giá trị. Thông báo chia / giao không ghi tên / SĐT khách (sự kiện tức thì tới mọi người có trang newdata).

Giao diện dạng bảng như sheet cũ (14 cột, đúng thứ tự): danh sách có lọc từng cột nhiều giá trị (tham số cf, như bộ lọc của Google Sheet) kèm
số đếm từng giá trị (facets — số của một cột không tính bộ lọc của chính cột đó), STT theo ngày nhận; sửa từng ô bằng POST /cell — mỗi ô kiểm
đúng quyền như form / chia / giao / chăm sóc (e · t · s · c), chỉ ghi đúng cột đó, không đè các cột khác.
"""
import csv
import hashlib
import io
import json
import math
import re
import time
import unicodedata
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from . import config, db, live, reports, work
from .main_auth import CUSTOMER_PAGES, can, current_user, is_admin, team_names

router = APIRouter(prefix="/api/leaddata")

ST = {"open": "Chưa liên hệ", "care": "Đang chăm", "won": "Đã lấy hàng", "lost": "Chưa lấy hàng"}
STAGE = {"chua-chia": "Chưa chia", "cho-giao": "Chờ giao sale", **ST}
LATE_ASSIGN_H, LATE_OPEN_H = 4, 24      # chưa chia / chờ giao sale quá 4 giờ, sale chưa liên hệ quá 24 giờ → đỏ ở Việc cần làm
DUP_DAYS, MAX_ROWS, LIST_LIM = 90, 2000, 200
# Người không có quyền chia data chỉ nhập data có ngày nhận không sớm hơn ngày nhập vào CRM quá 31 ngày (data cũ hơn — vd chuyển sheet cũ —
# do kế toán nhập): CRM tính đơn KiotViet từ ngày nhận, lùi ngày tuỳ ý thì dò được hoá đơn cũ của khách bất kỳ
BACK_DAYS = 31
SRC_COLS = 8                            # bảng theo team / sale: tối đa 8 cột nguồn (nhiều data nhất trước), còn lại gộp "Khác / thiếu nguồn"
STD_STATUS = {"da lay hang": "won", "chua lay hang": "lost"}      # hai chữ chuẩn của cột TRẠNG THÁI trong sheet cũ (đã bỏ dấu)
URL_RE = re.compile(r"https?://|www\.|\b[a-z0-9-]+\.(com|vn|me|net|org|ly|link)\b", re.I)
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
# Bảng dạng sheet: cột lọc được (nhiều giá trị), cột so không dấu / không phân biệt hoa thường (như nguồn), "__none__" = ô trống
FCOLS = ("source", "src_from", "team", "sale", "interest", "stage")
FOLD_COLS = {"source", "src_from", "interest"}
NONE = "__none__"
# Sửa từng ô (POST /cell): cột → chữ quyền của _can (e thông tin · t chia team · s giao sale · c chăm sóc) — đúng quyền form / chia / giao / chăm sóc
INFO = ("code", "name", "phone", "fb", "source", "src_from", "interest", "received")
CARE = ("status", "value", "reason", "solution", "zalo", "note")
CELL = {**dict.fromkeys(INFO, "e"), "team": "t", "sale": "s", **dict.fromkeys(CARE, "c")}
CELL_LBL = {"code": "mã KH", "name": "tên khách", "phone": "SĐT", "fb": "link Facebook", "source": "nguồn nhận", "src_from": "từ page / SĐT",
            "interest": "mã quan tâm", "received": "ngày nhận"}
CELL_DENY = {"e": "Data đã chia cho team / sale — chỉ kế toán (quyền chia data) sửa được thông tin",
             "t": "Chỉ kế toán / người có quyền chia data mới chia data cho team",
             "s": "Data này không thuộc team của bạn — chỉ trưởng nhóm của team hoặc kế toán giao sale",
             "c": "Chỉ sale được giao, trưởng nhóm của team hoặc kế toán cập nhật chăm sóc data này"}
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


def _num(num):
    """Chuỗi chỉ có chữ số / dấu chấm / dấu phẩy → số, None = không đọc chắc được. Dấu chia nhóm nghìn: 39.480.000 · 39,480,000; nhóm nghìn
    kèm phần lẻ (định dạng Số của Google Sheets / Excel): 39.480.000,00 · 39,480,000.00; số thập phân kiểu Excel: 1234.5 · 3,5. Dấu lẻ trùng
    dấu nhóm (39.480.000.00) hoặc nhóm lẫn dấu (39.480,000) → None để Xem trước báo, không tự bỏ dấu rồi nhân sai 100 lần."""
    if re.fullmatch(r"\d+", num):
        return float(num)
    m = re.fullmatch(r"(\d{1,3}([.,])\d{3}(?:\2\d{3})*)(?:([.,])(\d{1,2}))?", num)
    if m:
        whole = re.sub(r"\D", "", m[1])
        if not m[3]:
            return float(whole)
        return float(whole + "." + m[4]) if m[3] != m[2] else None
    m = re.fullmatch(r"(\d+)[.,](\d{1,2})", num)
    return float(m[1] + "." + m[2]) if m else None


def _money(v):
    """'39.480.000' / '39.480.000,00' / '39480000' / '3,5tr' / 3.5e6 → (số đồng hoặc None nếu trống / 0, đọc được?)."""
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
        x = float(num.replace(",", ".")) if mul > 1 else _num(num)      # 3,5tr · 1.5tr
    except ValueError:
        return None, False
    if x is None:
        return None, False
    x = round(x * mul)
    return (float(x) if x > 0 else None), True


def _day(s, today):
    """Ngày nhập tự do → 'YYYY-MM-DD'; trống → ''; không đọc được (hoặc năm ngoài 2000–2100) → None. 'dd/mm' không có năm: năm nay
    (quá hôm nay hơn 1 tháng thì năm trước — sheet cũ ghi '23/09' cho tháng 9 vừa qua)."""
    s = str(s or "").strip()
    if not s:
        return ""
    d = None
    try:
        m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
        n = re.match(r"^(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?(?:\s.*)?$", s)
        if m:
            d = date(int(m[1]), int(m[2]), int(m[3]))
        elif n and n[3]:
            y = int(n[3])
            d = date(y + 2000 if y < 100 else y, int(n[2]), int(n[1]))
        elif n:
            d = date(today.year, int(n[2]), int(n[1]))
            if d > today + timedelta(days=31):
                d = date(today.year - 1, d.month, d.day)
        elif re.fullmatch(r"\d{5}", s) and 30000 <= int(s) <= 70000:      # số ngày kiểu Excel
            d = date(1899, 12, 30) + timedelta(days=int(s))
    except ValueError:
        return None
    return d.isoformat() if d and 2000 <= d.year <= 2100 else None


def _shift(d, n):
    """'YYYY-MM-DD' ± n ngày (không tràn lịch)."""
    try:
        return (date.fromisoformat(d[:10]) + timedelta(days=n)).isoformat()
    except (OverflowError, TypeError, ValueError):
        return "0001-01-01" if n < 0 else "9999-12-31"


def _dmy(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d and len(d) >= 10 else ""


def _status_key(s):
    """Chữ trạng thái đã bỏ dấu, chữ thường, chỉ còn chữ / số cách nhau một dấu cách."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _fold(s)).split())


def _status(s, reason="", solution=""):
    """Chữ trạng thái trong sheet → mã; trống mà đã ghi lý do / giải pháp = đang chăm; None = không hiểu. Câu phủ định xét trước ("chưa chốt",
    "không chốt được", "chưa lấy", "mua bên khác" = chưa lấy hàng; "lấy mẫu" = đang chăm); chỉ nhận Đã lấy hàng khi ghi rõ đã lấy / mua hàng,
    đã chốt (đơn), đã ra / lên đơn, hoặc bắt đầu bằng "chốt đơn" — chữ "chốt" đứng riêng không đủ (không đội số ra đơn khi chuyển sheet cũ)."""
    if not _fold(s):
        return "care" if (reason or solution) else "open"
    f = _status_key(s)
    if f in ST:
        return f
    if f in STD_STATUS:
        return STD_STATUS[f]
    if (re.search(r"\b(chua|khong|ko|kg|k|chang|cha)( duoc)? (chot|lay|mua|ra don|len don|dat|order)\b", f)
            or re.search(r"\b(o|ben|cho|noi) khac\b|\bben kia\b|that bai|tu choi|\bhuy\b|\bboom\b|\bbom hang\b", f)):
        return "lost"
    if re.search(r"\blay mau\b|\bmau thu\b|\bdung thu\b|\bxin mau\b", f):
        return "care"
    if re.search(r"\bda (lay|mua) hang\b|^(khach )?da (lay|mua)( roi)?$|\bda chot\b|\bda (ra|len) don\b|^chot don\b", f):
        return "won"
    if re.search(r"\bdang\b|cham|tu van|bao gia|\bhen\b|suy nghi|can nhac", f):
        return "care"
    if re.search(r"chua lien he|\bmoi\b", f):
        return "open"
    return None


def _src_key(s):
    return _fold(s) or ""


def _toks(s):
    """Ô "khách đang quan tâm mã nào" ghi nhiều mã như ô chọn nhiều của sheet ("DERMAXILIC, KRLAB") → từng mã, bỏ trùng (không dấu)."""
    out, seen = [], set()
    for t in re.split(r"[,;\n]+", str(s or "")):
        t = " ".join(t.split())
        k = _fold(t)
        if k and k not in seen:
            seen.add(k)
            out.append(t)
    return out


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

    alias = {}                        # tên cũ đã gộp sang tên khác (Cài đặt gộp tên sale) → tên mới đang có trong CRM
    for old, new in reports.merged_sales().items():
        if new in P["sales"]:
            alias.setdefault(_nkey(old), set()).add(new)

    def sale(x):
        k = _nkey(x)
        c = sale_k.get(k) or set()
        if len(c) == 1:
            return next(iter(c)), ""
        if c:
            return None, "trùng nhiều sale: " + ", ".join(sorted(c))
        a = alias.get(k) or set()
        if len(a) == 1:
            return next(iter(a)), "tên đã gộp trong Cài đặt"
        p = {s for kk, ss in sale_k.items() if k and kk.startswith(k + " ") for s in ss}     # "Ngân" → "Ngân Bi": chỉ nhận khi đúng một người
        if len(p) == 1:
            return next(iter(p)), "khớp gần đúng theo tên đầu"
        if p:
            return None, "trùng nhiều sale: " + ", ".join(sorted(p))
        return None, "không có sale này trong CRM"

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


def _kv_see(c, cids):
    """Khách KiotViet (id) người xem được thấy chi tiết — tên, sale phụ trách, từng hoá đơn — như hồ sơ khách /api/customers/{id}: người có
    quyền chia data / phạm vi "Tất cả" có trang Khách tiềm năng thấy hết; người khác cần một trang về khách (CUSTOMER_PAGES) và khách thuộc
    phạm vi sale của mình. Người không thấy chỉ biết tình trạng (đã lấy hàng) và tổng giá trị của data mình xem được — nhập mã KH / SĐT của
    khách bất kỳ không đọc được hoá đơn, tên, sale phụ trách của khách đó."""
    cids = {x for x in cids if x and x > 0}
    if not cids or c["full"]:
        return cids
    u = c["user"]
    if not (is_admin(u) or set(u.get("pages") or []) & set(CUSTOMER_PAGES)):
        return set()
    names = team_names(u)
    if names is None:
        return cids
    sales = _kv_sales(cids)
    return {x for x in cids if sales.get(x) in names}


def _kv_line(k, sale=None):
    """Câu "Đã là khách KiotViet…" (Xem trước / thêm data). sale None = người xem không được xem khách này (_kv_see): không ghi tên, sale."""
    if sale is None:
        return "Đã là khách KiotViet (khách ngoài phạm vi xem của bạn — kế toán chia cho sale phù hợp)"
    return f"Đã là khách KiotViet: {k['code']} · {k['name']} · sale {sale}"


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


def _cf(raw, source="", team="", sale="", state=""):
    """Bộ lọc từng cột như bộ lọc của Google Sheet: cf = JSON {cột: [giá trị…]} (cột trong FCOLS, "__none__" = ô trống, stage nhận thêm "late"
    = quá hạn) + tham số cũ một giá trị source / team / sale / state (link thông báo, trợ lý). Trả (cột → tập khoá đã chuẩn hoá, cột → chữ gốc)."""
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        raise HTTPException(400, "Bộ lọc cột không hợp lệ")
    if not isinstance(d, dict):
        raise HTTPException(400, "Bộ lọc cột không hợp lệ")
    picked = {}
    for k in FCOLS:
        v = d.get(k)
        v = [v] if isinstance(v, str) else v if isinstance(v, list) else []
        v = [str(x).strip()[:300] for x in v if isinstance(x, (str, int, float)) and not isinstance(x, bool) and str(x).strip()][:300]
        if v:
            picked[k] = v
    for k, v in (("source", source), ("team", team), ("sale", sale), ("stage", state)):
        if (v or "").strip() and k not in picked:
            picked[k] = [v.strip()]
    sets = {k: {("" if x == NONE else _fold(x) if k in FOLD_COLS else x) for x in v} for k, v in picked.items()}
    return sets, picked


def _fkeys(r, k):
    """Khoá của một dòng ở cột k để so với bộ lọc cột (ô "quan tâm" nhiều mã → mỗi mã một khoá; trống → '')."""
    if k == "interest":
        return {_fold(t) for t in _toks(r.get("interest"))} or {""}
    if k == "stage":
        return {r["stage"], "late"} if r["late"] else {r["stage"]}
    return {_fold(r.get(k))} if k in FOLD_COLS else {r.get(k) or ""}


def _facet(k, rows, picked, lab):
    """Số data theo từng giá trị của cột k: [[giá trị gửi lại khi lọc, số], …] nhiều trước, ô trống ("__none__") cuối; giá trị đang lọc mà
    không còn data vẫn có (số 0) để bỏ tích được. lab: khoá không dấu → chữ hiện (chữ dùng nhiều nhất)."""
    cnt = {}
    for r in rows:
        for x in _fkeys(r, k):
            cnt[x] = cnt.get(x, 0) + 1
    for v in picked:
        x = "" if v == NONE else _fold(v) if k in FOLD_COLS else v
        cnt.setdefault(x, 0)
        if k in FOLD_COLS and x:
            lab.setdefault(x, v)
    out = [[(lab.get(x) or x) if k in FOLD_COLS and x else x or NONE, n] for x, n in cnt.items()]
    return sorted(out, key=lambda e: (e[0] == NONE, -e[1], _fold(e[0])))


def _tok_labels(rows):
    """Chữ hiện cho mỗi mã quan tâm (gộp hoa / thường, có dấu / không dấu): chữ dùng nhiều nhất."""
    cnt = {}
    for r in rows:
        for t in _toks(r.get("interest")):
            d = cnt.setdefault(_fold(t), {})
            d[t] = d.get(t, 0) + 1
    return {k: max(d.items(), key=lambda x: (x[1], x[0]))[0] for k, d in cnt.items()}


def _hit(r, qf, qd):
    """Ô tìm: tên / mã / nguồn… (bỏ dấu) hoặc chữ số của SĐT. SĐT so như báo trùng / khớp KiotViet: gõ đủ số (0912…, +84 912…) thì so 9 số
    cuối; gõ một đoạn thì bỏ số 0 / 84 đầu rồi tìm trong số đã lưu — data dán từ Excel mất số 0 đầu hoặc ghi +84 vẫn tìm ra."""
    if qd and len(qd) >= 3:
        ph = re.sub(r"\D", "", r.get("phone") or "")
        if qd in ph or (len(qd) >= 9 and qd[-9:] in _phones(r.get("phone"))):
            return True
        q2 = re.sub(r"^(84|0)", "", qd)
        if len(q2) >= 3 and q2 != qd and q2 in ph:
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
    top = [k for k, _ in sorted(cnt.items(), key=lambda x: (-x[1], _fold(x[0]))) if k != NO_SRC][:SRC_COLS]   # mọi nguồn có data (≤ 8 cột)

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
    # gợi ý ô "quan tâm mã nào" (như nguồn / page: các mã đã dùng, nhiều trước) — mỗi ô có thể ghi nhiều mã cách nhau dấu phẩy
    tk = {}
    for x in db.rows("SELECT interest s FROM lead_data WHERE COALESCE(interest,'')<>'' ORDER BY id DESC LIMIT 3000"):
        for t in _toks(x["s"]):
            d = tk.setdefault(_fold(t), {})
            d[t] = d.get(t, 0) + 1
    interest = [max(d.items(), key=lambda y: (y[1], y[0]))[0] for _, d in sorted(tk.items(), key=lambda e: (-sum(e[1].values()), e[0]))][:40]
    last = db.one("SELECT source FROM lead_data WHERE created_by=? AND COALESCE(source,'')<>'' ORDER BY id DESC LIMIT 1", (c["username"],))
    return {"can": {"assign": c["assign"], "lead": c["lead_team"], "bulk": c["assign"] or bool(c["lead_team"]), "full": c["full"]},
            "me": c["me"], "teams": T,
            "no_team_sales": [s for s in P["sales"] if s not in P["team_of"]] if c["assign"] else [],
            "sources": sources, "src_from": frm, "interest": interest,
            "my_source": (last or {}).get("source") or DEPT_SOURCE.get((c["user"].get("dept") or "").upper(), ""),
            "f_teams": sorted({r["team"] for r in rows if r["team"]}, key=_fold), "f_sales": sorted({r["sale"] for r in rows if r["sale"]}, key=_fold),
            "cols": [n for _, n in COLS], "stages": STAGE, "late": {"assign": LATE_ASSIGN_H, "open": LATE_OPEN_H},
            "back_days": 0 if c["assign"] else BACK_DAYS}           # ngày nhận sớm nhất = ngày nhập − back_days (0 = không giới hạn)


LIST_KEYS = ("id", "code", "name", "phone", "fb", "source", "src_from", "interest", "received", "team", "sale", "team_by", "status", "zalo",
             "created_name", "created", "stage", "res", "value", "value_manual", "auto", "late", "age_h", "first_d", "inv_n")


def _slim(c, r, kv=None, see=()):
    """Một dòng của danh sách. kv: khách KiotViet theo id; see: id khách người xem được thấy chi tiết (_kv_see) — khách khác chỉ còn tình
    trạng + tổng giá trị (không mã / tên khách, ngày đơn đầu, số hoá đơn). team_by = cột KẾ TOÁN PHÂN BỔ (người chia team)."""
    out = {k: r.get(k) for k in LIST_KEYS}
    out["value"] = round(out["value"] or 0)
    out["value_manual"] = round(out["value_manual"]) if out["value_manual"] else None
    out["team_by"] = out["team_by"] or ""
    out["reason"] = (r.get("reason") or "")[:200]
    out["solution"] = (r.get("solution") or "")[:200]
    out["can"] = _can(c, r)
    cid = r.get("customer_id") or 0
    if cid > 0 and cid in see:
        if kv and cid in kv:
            out["kv"] = [kv[cid]["code"], kv[cid]["name"]]
    else:
        out["first_d"], out["inv_n"] = "", 0
    return out


@router.get("")
def data_list(from_d: str = Query("", alias="from"), to_d: str = Query("", alias="to"), source: str = "", team: str = "", sale: str = "",
              state: str = "", q: str = "", lim: int = LIST_LIM, cf: str = "", user=Depends(current_user)):
    """Danh sách data trong phạm vi xem (kỳ theo ngày nhận) + số theo tình trạng + báo cáo + thông tin để chia / lọc.
    Lọc từng cột (cf, _cf): số theo tình trạng (counts) và số theo giá trị từng cột (facets) tính theo ô tìm + bộ lọc các cột khác, không tính
    bộ lọc của chính cột đó; báo cáo theo bộ lọc các cột trừ tình trạng, không theo ô tìm (như trước). rows: mới nhất trước, tối đa lim dòng;
    no = STT của dòng trong cả kỳ (cũ nhất = 1, không đổi khi lọc cột — như số dòng của sheet)."""
    c = _ctx(user)
    f, t = _ymd(from_d, "Từ ngày"), _ymd(to_d, "Đến ngày")
    base = _load(c, f, t)
    F, picked = _cf(cf, source, team, sale, state)
    qf, qd = _fold(q), re.sub(r"\D", "", q or "")
    qok = [_hit(r, qf, qd) for r in base] if (q or "").strip() else [True] * len(base)
    keys = [{k: _fkeys(r, k) for k in F} for r in base]

    def ok(i, skip=None):
        return all(keys[i][k] & F[k] for k in F if k != skip)
    show = [r for i, r in enumerate(base) if qok[i] and ok(i)]
    counts = {k: 0 for k in STAGE}
    hits = [r for i, r in enumerate(base) if qok[i] and ok(i, "stage")]
    for r in hits:
        counts[r["stage"]] += 1
    counts["all"] = len(hits)
    counts["late"] = sum(1 for r in hits if r["late"])
    lab = {"source": _labels(base, "source"), "src_from": _labels(base, "src_from"), "interest": _tok_labels(base)}
    facets = {k: _facet(k, [r for i, r in enumerate(base) if qok[i] and ok(i, k)], picked.get(k, []), lab.get(k, {}))
              for k in FCOLS if k != "stage"}
    lim = max(20, min(int(lim or LIST_LIM), 5000))
    kv = _kv_index()["id"]
    see = _kv_see(c, [r.get("customer_id") for r in show[:lim]])
    no = {r["id"]: len(base) - i for i, r in enumerate(base)}
    meta = _meta(c, base)                       # danh sách team / sale của ô lọc: theo cả kỳ, không theo ô đang lọc
    return {"rows": [{**_slim(c, r, kv, see), "no": no[r["id"]]} for r in show[:lim]], "n": len(show), "total": len(base),
            "ids": [r["id"] for r in show if set(_can(c, r)) & {"t", "s"}] if meta["can"]["bulk"] else [],
            "counts": counts, "facets": facets, "cf": picked,
            "report": _report([r for i, r in enumerate(base) if ok(i, "stage")]), "meta": meta, "from": f, "to": t}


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
    try:
        out["log"] = json.loads(r.get("log") or "[]")
    except ValueError:
        out["log"] = []
    cid = r.get("customer_id") or 0
    see = cid in _kv_see(c, [cid])
    # Khách người xem không được xem (khách của sale khác, người không có trang về khách…): chỉ tình trạng + tổng giá trị, không hoá đơn / tên
    out["inv"], out["returned"] = (r["_inv"][-50:], round(r["_ret"])) if see else ([], 0)
    if cid > 0 and see:
        e = _kv_index()["id"].get(cid)
        if e:
            out["kv"] = {"id": cid, "code": e["code"], "name": e["name"], "sale": _kv_sales([cid]).get(cid, ""), "active": bool(e["a"])}
    elif cid > 0:
        out["kv"] = {"hidden": True}
        out["customer_id"], out["first_d"], out["inv_n"] = None, "", 0
    out["kv_off"] = r.get("customer_id") == 0
    out["meta"] = {"can": {"assign": c["assign"], "lead": c["lead_team"]}}
    return out


# ---------------------------------------------------------------------------
# Thêm / sửa / xoá
# ---------------------------------------------------------------------------
def _near(a, b):
    """Hai ngày nhận cách nhau không quá 90 ngày (cùng một lượt khách → trùng data)."""
    try:
        return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days) <= DUP_DAYS
    except (TypeError, ValueError):
        return True


def _dup_add(rec, r, code, phone, name, day):
    """Thêm một dòng vào bảng tra trùng (SĐT · mã KH · tên + ngày nhận khi không có SĐT / mã)."""
    r["_d"] = day
    ps, k = _phones(phone), (code or "").strip().upper()
    for x in ps:
        rec["p"].setdefault(x, []).append(r)
    if k:
        rec["c"].setdefault(k, []).append(r)
    if not ps and not k and (name or "").strip():
        rec["n"].setdefault((_fold(name), day), []).append(r)


def _recent(days, skip_id=None):
    """Data đã có để tra trùng SĐT, mã KH (dòng không có SĐT / mã thì theo tên + ngày nhận): các dòng có ngày nhận cách ngày nhận của dòng mới
    (days: các ngày nhận cần so) không quá 90 ngày. So theo ngày nhận của chính dòng mới, không theo hôm nay — dán lại dữ liệu cũ của sheet
    (ngày nhận đã quá 90 ngày) vẫn bị báo trùng, không nhập đôi."""
    rec = {"p": {}, "c": {}, "n": {}}
    days = sorted(d for d in days if d)
    if not days:
        return rec
    for r in db.rows("""SELECT id, code, name, phone, received, created, team, sale FROM lead_data
                        WHERE COALESCE(NULLIF(received,''), substr(created,1,10)) BETWEEN ? AND ? ORDER BY id""",
                     (_shift(days[0], -DUP_DAYS), _shift(days[-1], DUP_DAYS))):
        if r["id"] != skip_id:
            _dup_add(rec, r, r["code"], r["phone"], r["name"], _start(r))
    return rec


def _dup_of(rec, code, phone, name, day):
    for x in _phones(phone):
        for r in rec["p"].get(x, ()):
            if _near(r["_d"], day):
                return r
    k = (code or "").strip().upper()
    for r in rec["c"].get(k, ()) if k else ():
        if _near(r["_d"], day):
            return r
    if not _phones(phone) and not k and name:
        return next(iter(rec["n"].get((_fold(name), day), ())), None)
    return None


def _dup_text(d):
    who = d.get("sale") or d.get("team") or "chưa chia"
    return f"Trùng data đã có: {d.get('name') or d.get('phone') or ''} · nhận {_dmy(_start(d))} · {who}"


def _back_lo(c, today, old=None):
    """Ngày nhận sớm nhất người này được ghi ('' = không giới hạn — người có quyền chia data, vd kế toán chuyển dữ liệu cũ của sheet). Người
    khác: ngày nhập vào CRM (hôm nay; data đang sửa thì ngày đã nhập) lùi 31 ngày — xem BACK_DAYS."""
    if c["assign"]:
        return ""
    try:
        base = date.fromisoformat((old.get("created") or "")[:10]) if old else today
    except ValueError:
        base = today
    return _shift(base.isoformat(), -BACK_DAYS)


def _back_text(lo):
    return (f"Ngày nhận sớm nhất ghi được là {_dmy(lo)} ({BACK_DAYS} ngày trước ngày nhập) — data nhận trước đó nhờ kế toán "
            "(người có quyền chia data) nhập")


def _clean(b, today, c, old=None):
    f = {k: _txt(b.get(k), k) for k in ("code", "name", "phone", "fb", "source", "src_from", "interest", "note")}
    day = _day(b.get("received"), today)
    if day is None:
        raise HTTPException(400, "Ngày nhận khách chưa đúng (ngày / tháng / năm)")
    f["received"] = day or today.isoformat()
    lo = _back_lo(c, today, old)
    if lo and f["received"] < lo and not (old and f["received"] == (old.get("received") or "")):
        raise HTTPException(400, _back_text(lo))
    return f


def _leader_users(P, team):
    return [x["username"] for x in P["leads"].get(team, [])]


def _link(f, **kw):
    """Link mở tab Data khách mới đúng bộ lọc (ndGo ở giao diện): f = tình trạng, s = sale, t = team."""
    return f"#newdata?f={f}" + "".join(f"&{k}={quote(v, safe='')}" for k, v in kw.items() if v)


def _tell(c, msgs):
    """Gửi thông báo trong CRM (chuông + thông báo đẩy) — gọi SAU khi giao dịch ghi đã xong (notify ghi bảng thông báo bằng kết nối khác).
    msgs: (chữ, người nhận, link). Chữ không có tên / SĐT khách: sự kiện cập nhật tức thì tới mọi người có trang Data khách mới (live._visible),
    người nhận bấm link để xem chi tiết."""
    for text, to, link in msgs:
        to = sorted(set(to) - {c["username"], ""})
        if to and text:
            live.emit("newdata", c["username"], c["name"], text, notify=to, data={"link": link})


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
    if done and team:
        msgs.append(_msg_team(c, team, len(done)))
    elif done and sale:
        msgs.append(_msg_sale(c, sale, len(done)))
    return len(done), msgs


def _msg_team(c, team, n):
    """Thông báo cho trưởng nhóm của team: số data + team, không tên / SĐT khách (xem _tell); link mở data chờ giao sale của team."""
    return (f"{c['name']} chia {n} data khách mới cho team {team} — giao cho sale trong team", _leader_users(c["P"], team),
            _link("cho-giao", t=team))


def _msg_sale(c, sale, n):
    return (f"{c['name']} giao {n} data khách mới cho bạn — liên hệ khách trong 24 giờ", c["P"]["users"].get(sale, []), _link("open", s=sale))


@router.post("")
async def data_save(request: Request, user=Depends(current_user)):
    """Thêm một data (form) hoặc sửa thông tin gốc ({id, …}). Trùng SĐT / mã KH với data nhận cách ≤ 90 ngày thì hỏi lại (force=true để vẫn
    lưu). Người không có quyền chia data: ngày nhận không sớm hơn ngày nhập quá 31 ngày (_back_lo)."""
    b = await _body(request)
    c = _ctx(user)
    today = work.now().date()
    lid = _ids(b.get("id"))
    old = _get(lid[0], c) if lid else None
    if old and "e" not in _can(c, old):
        raise HTTPException(403, "Data đã chia cho team / sale — chỉ kế toán (quyền chia data) sửa được thông tin")
    f = _clean(b, today, c, old)
    if not f["name"] and not f["phone"]:
        raise HTTPException(400, "Nhập tên hoặc SĐT khách")
    team, sale = _txt(b.get("team"), "team"), _txt(b.get("sale"), "sale")
    if not old and (team or sale) and not c["assign"]:
        raise HTTPException(403, "Chỉ kế toán (quyền chia data) chia data cho team / sale")
    P = c["P"]
    if team and team not in P["teams"]:
        raise HTTPException(400, "Không có team này ở Xếp team")
    if sale and sale not in P["sales"]:
        raise HTTPException(400, "Không có sale này trong CRM")
    if not b.get("force"):
        d = _dup_of(_recent([f["received"]], old["id"] if old else None), f["code"], f["phone"], f["name"], f["received"])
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
                if team:
                    m = _assign(con, c, [r], team=team)[1]
                    msgs += [] if sale else m          # đã chọn cả sale: chỉ báo sale nhận (như dán Excel), không nhắc trưởng nhóm giao sale
                if sale:
                    msgs += _assign(con, c, [r], sale=sale)[1]
    _tell(c, msgs)
    info = ""
    if kv:
        info = _kv_line(kv, _kv_sales([kv["id"]]).get(kv["id"], "") if kv["id"] in _kv_see(c, [kv["id"]]) else None)
    return {"ok": True, "id": rid, "info": info, "row": _row_out(c, rid)}


def _row_out(c, lid):
    """Dòng danh sách (như GET "") của một data sau khi ghi — bảng dạng sheet thay đúng dòng đó, không tải lại cả bảng. None: không còn
    trong phạm vi xem của người vừa sửa."""
    r = _row(lid)
    if not r or not _sees(c, r):
        return None
    r = _compute([r])[0]
    return _slim(c, r, _kv_index()["id"], _kv_see(c, [r.get("customer_id")]))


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
        raise HTTPException(403, CELL_DENY["c"])
    return {"ok": True, "changed": _care_upd(c, r, b)}


def _care_upd(c, r, b):
    """Ghi các ô chăm sóc có trong b (status, reason, solution, zalo, note, value) của dòng r đã kiểm quyền c; trả số mục đã đổi."""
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
        return 0
    upd["log"] = _log(r.get("log"), c["name"], "Cập nhật: " + ", ".join(notes))
    upd["updated"], upd["updated_by"] = _now(), c["username"]
    with db.cursor() as con:
        con.execute(f"UPDATE lead_data SET {', '.join(k + '=?' for k in upd)} WHERE id=?", tuple(upd.values()) + (r["id"],))
    return len(notes)


@router.post("/cell")
async def data_cell(request: Request, user=Depends(current_user)):
    """Sửa một ô của bảng dạng sheet: {id, k, v, force?}. Mỗi cột kiểm đúng quyền như chỗ sửa cũ (CELL: thông tin = e như form Sửa thông tin,
    team = t như chia team, sale = s như giao sale, trạng thái / giá trị / lý do… = c như cập nhật chăm sóc) và chỉ ghi đúng cột đó (form ghi
    cả 9 cột thông tin). Ô thông tin: cùng luật form — cần tên hoặc SĐT, ngày nhận không lùi quá 31 ngày (người không có quyền chia data),
    đổi mã KH / SĐT / tên / ngày nhận thì báo trùng (force=true để vẫn lưu) và đổi mã / SĐT thì khớp lại KiotViet; team / sale qua _assign
    (thông báo như chia / giao). Trả {ok, changed, row (dòng mới như danh sách, None nếu ngoài phạm vi xem), info}."""
    b = await _body(request)
    c = _ctx(user)
    k = str(b.get("k") or "")
    if k not in CELL:
        raise HTTPException(400, "Ô này không sửa được")
    r = _get((_ids(b.get("id")) or [0])[0], c)
    if CELL[k] not in _can(c, r):
        raise HTTPException(403, CELL_DENY[CELL[k]])
    v, n, info = b.get("v"), 0, ""
    if CELL[k] == "e":
        if k == "received" and not str(v or "").strip():
            raise HTTPException(400, "Nhập ngày nhận khách")          # form để trống = hôm nay; sửa ô thì không tự đổi ngày
        f = _clean({**{x: r.get(x) or "" for x in INFO}, "note": r.get("note") or "", k: v}, work.now().date(), c, r)
        if f[k] != (r.get(k) or ""):
            if k in ("name", "phone") and not f["name"] and not f["phone"]:
                raise HTTPException(400, "Nhập tên hoặc SĐT khách")
            if k in ("code", "phone", "name", "received") and not b.get("force"):
                d = _dup_of(_recent([f["received"]], r["id"]), f["code"], f["phone"], f["name"], f["received"])
                if d:
                    return {"ok": False, "dup": True, "message": _dup_text(d)}
            upd = {k: f[k]}
            if k in ("code", "phone") and (f["code"] != (r["code"] or "") or _phones(f["phone"]) != _phones(r["phone"])):
                kv = _kv_find(_kv_index(), f["code"], f["phone"])            # đổi mã / SĐT: khớp lại KiotViet (như form)
                upd["customer_id"] = kv["id"] if kv else None
                if kv:
                    info = _kv_line(kv, _kv_sales([kv["id"]]).get(kv["id"], "") if kv["id"] in _kv_see(c, [kv["id"]]) else None)
            upd["log"] = _log(r.get("log"), c["name"], "Sửa " + CELL_LBL[k])
            upd["updated"], upd["updated_by"] = _now(), c["username"]
            with db.cursor() as con:
                con.execute(f"UPDATE lead_data SET {', '.join(x + '=?' for x in upd)} WHERE id=?", tuple(upd.values()) + (r["id"],))
            n = 1
    elif CELL[k] in ("t", "s"):
        val, P = _txt(v, k), c["P"]
        if k == "team" and val and val not in P["teams"]:
            raise HTTPException(400, "Không có team này ở Xếp team")
        if k == "sale" and val and val not in (P["sales"] if c["assign"] else c["members"]):
            raise HTTPException(400 if c["assign"] else 403, "Không có sale này trong CRM" if c["assign"] else "Sale này không thuộc team của bạn")
        with db.cursor() as con:
            n, msgs = _assign(con, c, [r], **{k: val})
        _tell(c, msgs)
    else:
        n = _care_upd(c, r, {k: v})
    return {"ok": True, "changed": n, "row": _row_out(c, r["id"]), "info": info}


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


def _col_fit(ks, below, key, test):
    """Cột dòng tiêu đề gọi là `key` có đúng kiểu dữ liệu ở các dòng dưới (xét 20 dòng)? True: có; False: không có, mà kiểu dữ liệu đó nằm ở
    cột khác (dòng "tiêu đề" là dòng dữ liệu đọc nhầm); None: không xét được (không có cột này / các dòng dưới không có dữ liệu kiểu đó)."""
    if key not in ks:
        return None
    j, hit, other = ks.index(key), False, False
    for r in below[:300]:          # sheet thật: 20 dòng đầu cột SĐT trống, SĐT ghi lẫn trong ô tên — xét rộng để không bỏ sót
        for i, x in enumerate(r):
            if x.strip() and test(x):
                hit, other = hit or i == j, other or i != j
    return True if hit else (False if other else None)


def _head_keys(cells, below, today):
    """Khoá từng cột nếu dòng này là dòng tiêu đề, không thì None. Ô dữ liệu thường cũng chứa chữ của tên cột ("SĐT CÔNG TY" ở cột Từ page,
    lý do "hẹn ngày khác", link facebook…) nên chỉ nhận là tiêu đề khi: dòng không có dữ liệu (không ô nào có SĐT, đọc được thành ngày hay là
    link), có cột tên / SĐT / mã KH, ít nhất 2 ô khớp tên cột, cột "SĐT" (không có thì cột "ngày nhận") của các dòng dưới đúng là SĐT (ngày)
    nếu xét được, và 60% số ô có chữ khớp tên cột — hoặc các dòng dưới khớp đúng cột SĐT / ngày nhận (tiêu đề có nhiều cột lạ)."""
    vals = [x for x in cells if x.strip()]
    if len(vals) < 2 or any(_phones(x) or URL_RE.search(x) or _day(x, today) for x in vals):
        return None
    ks = _keys(cells)
    hit = sum(1 for x, k in zip(cells, ks) if k and x.strip())
    if not {k for k in ks if k} & {"name", "phone", "code"} or hit < 2:
        return None
    if hit >= 6 and hit >= math.ceil(len(vals) * 0.6):       # khớp rõ nhiều tên cột (như dòng tiêu đề của sheet): nhận luôn
        return ks
    fit = _col_fit(ks, below, "phone", lambda x: bool(_phones(x)))
    if fit is None:
        fit = _col_fit(ks, below, "received", lambda x: bool(_day(x, today)))
    if fit is False:
        return None
    return ks if fit or hit >= math.ceil(len(vals) * 0.6) else None


def _layout(grid, today):
    """(có dòng tiêu đề?, khoá từng cột, các dòng dữ liệu, các dòng bỏ phía trên tiêu đề). Tìm dòng tiêu đề trong 3 dòng đầu (bỏ dòng tên báo
    cáo phía trên); không có thì đọc theo thứ tự cột của sheet — cột đầu không phải số thứ tự thì hiểu là dán từ cột Mã KH."""
    for i, cells in enumerate(grid[:3]):
        ks = _head_keys(cells, grid[i + 1:], today)
        if ks:
            return True, ks, grid[i + 1:], grid[:i]
    keys = [k for k, _ in COLS]
    if grid and not all(re.fullmatch(r"\d{0,5}", (r[0] if r else "").strip()) for r in grid):
        keys = keys[1:]
    return False, keys, grid, []


def _days(rows, today):
    """Ngày nhận từng dòng của bảng dán + câu báo: trống / không đọc được thì lấy ngày của dòng trên (không có thì hôm nay)."""
    out, last = [], ""
    for d in rows:
        day, note = _day(d["received"], today), ""
        if day is None:
            fb = last or today.isoformat()
            day, note = fb, f"Ngày nhận “{d['received']}” không đọc được — lấy {_dmy(fb)}"
        elif not day:
            day = last or today.isoformat()
            note = f"Không ghi ngày nhận — lấy {'ngày của dòng trên' if last else 'hôm nay'} {_dmy(day)}"
        else:
            last = day
            if day > today.isoformat():
                note = "Ngày nhận sau hôm nay"
        out.append((day, note))
    return out


def _read(text, c):
    """Đọc + kiểm từng dòng của bảng dán. Dùng chung cho Xem trước và Lưu."""
    today = work.now().date()
    head, keys, data, top = _layout(_grid(text), today)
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
    days = _days(rows, today)
    lo = _back_lo(c, today)
    ix, rec = _kv_index(), _recent([x for x, _ in days])
    seen = {"p": {}, "c": {}, "n": {}}
    out = []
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
        day, note = days[i]
        if note:
            w("date", note)
        if lo and day < lo:
            err = err or (f"Ngày nhận {_dmy(day)} sớm hơn {_dmy(lo)} ({BACK_DAYS} ngày trước hôm nay) — data nhận trước đó nhờ kế toán "
                          "(người có quyền chia data) dán")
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
                elif why:                                                    # gộp tên / khớp gần đúng: báo để người dán kiểm lại
                    w("sale", f"Người nhận “{d['sale']}” → {sale} ({why})")
            st = P["team_of"].get(sale) if sale else None
            if st:
                if team and team != st:
                    w("team", f"{sale} đang ở team {st} (Xếp team) — CRM ghi team {st}")
                team = st
            status = _status(d["status"], d["reason"], d["solution"])
            sk = _status_key(d["status"])
            if status is None:
                w("status", f"Trạng thái “{d['status']}” không rõ — để Chưa liên hệ")
                status = "open"
            elif sk and sk not in STD_STATUS and sk not in ST:        # khác hai chữ chuẩn của sheet: ghi rõ CRM hiểu thành gì
                w("status", f"Trạng thái “{d['status']}” → CRM hiểu là {ST[status]}")
            value, ok = _money(d["value"])
            if not ok:
                w("value", f"Giá trị “{d['value']}” không đọc được — bỏ trống")
        dup = _dup_of(rec, d["code"], d["phone"], d["name"], day)
        if dup:
            w("dup", _dup_text(dup))
        twin = _dup_of(seen, d["code"], d["phone"], d["name"], day)
        if twin is not None:
            w("dup_paste", f"Trùng dòng {twin['i'] + 1} trong bảng dán")
        _dup_add(seen, {"i": i, "name": d["name"], "phone": d["phone"], "received": day, "sale": sale, "team": team},
                 d["code"], d["phone"], d["name"], day)
        k = _kv_find(ix, d["code"], d["phone"])
        if d["code"] and not (k and k["code"].strip().upper() == d["code"].strip().upper()):
            w("code", f"Mã KH {d['code']} chưa có trên KiotViet")
        note = "\n".join(x for x in [d["note"]] + extra if x)
        out.append({"i": i, "pick": not err and not dup and twin is None, "err": err, "warn": warn, "name": d["name"], "phone": d["phone"],
                    "code": d["code"], "fb": d["fb"], "source": d["source"], "src_from": d["src_from"], "interest": d["interest"],
                    "received": day, "team": team, "sale": sale, "by": d["by"] if assign else "", "status": status,
                    "status_label": ST[status], "value": value, "reason": d["reason"] if assign else "", "solution": d["solution"] if assign else "",
                    "zalo": d["zalo"], "note": note[:LIM["note"]], "_cid": k["id"] if k else None, "_kv": k})
    cids = [x["_cid"] for x in out if x["_cid"]]
    sales, see = _kv_sales(cids), _kv_see(c, cids)
    for x in out:
        k = x["_kv"]
        if k:
            x["warn"].append({"k": "kiot", "t": _kv_line(k, sales.get(k["id"], "") if k["id"] in see else None)})
    return {"head": head, "cols": [COL_NAME.get(k, "") if k else "" for k in keys], "ignored": ignored, "rows": out, "assign": assign,
            "top": [" · ".join(x for x in r if x)[:160] for r in top]}       # dòng phía trên dòng tiêu đề (tên báo cáo…) — không đọc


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
            by = x["by"] or (c["name"] if x["received"] >= fresh else "")     # data cũ sheet không ghi người phân bổ: để trống như sheet (người dán không phải người chia)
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
                k = ("s", x["sale"]) if x["sale"] else ("t", x["team"])
                tell[k] = tell.get(k, 0) + 1
    _DONE[key] = t0
    _tell(c, [_msg_sale(c, v, n) if k == "s" else _msg_team(c, v, n) for (k, v), n in tell.items()])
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
            box.update(mine_open=len(L), mine_late=sum(1 for r in L if r["late"]), mine_sale=c["me"],     # link lọc đúng sale (trưởng nhóm cũng là sale)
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
