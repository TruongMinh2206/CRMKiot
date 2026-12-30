"""Chấm công nợ (tab "Chấm công nợ" của trang Công nợ, #debts?tab=cham): phạt sale theo nợ quá hạn của khách, 2 đợt mỗi tháng.

Quy tắc (người dùng chốt 29/12/2026 theo file "Đăng ký thời hạn thu công nợ"; số mặc định ở DEFAULT, kế toán đổi ở ⚙ — meta debt_score_cfg):
* Đợt: Lần 1 mốc ngày 15, Lần 2 mốc ngày cuối tháng (28/29/30/31). Mốc = 23:59 giờ Việt Nam của ngày đó; đếm ngày lịch, không dời
  mốc khi trùng cuối tuần / lễ. Mã đợt (rid) "YYYY-MM-1" | "YYYY-MM-2".
* Nợ tại mốc = reports.debt_at(mốc): nợ hiện tại − hoá đơn hoàn thành sau mốc + trả hàng sau mốc + phiếu thu sau mốc — cùng cách tính
  "Còn nợ cuối tháng" của trang Công nợ (Lần 2 khớp đúng số đó).
* Ân hạn grace_days ngày (mặc định 7): phiếu thu của khách (sổ quỹ — cùng nguồn "Đã thanh toán" của trang Công nợ, cộng trừ phiếu chi
  trả lại khách, không âm) và phiếu trả hàng không huỷ có ngày trong (mốc, mốc + ân hạn] được trừ → "Thanh toán trong ân hạn". Hoá đơn
  mới sau mốc không cộng; tiền về sau ân hạn không trừ. Nợ thực tế = nợ tại mốc − thanh toán trong ân hạn − điều chỉnh tay (kế toán nhập
  tiền đã nhận chưa lên KiotViet, bắt buộc ghi chú). Nợ thực tế ≤ 0 → không phạt.
* Ngày HĐ gần nhất = hoá đơn hoàn thành có tiền (total > 0) mới nhất tới hết ngày mốc — hoá đơn 0đ không làm mới hạn. Hạn trả = ngày đó
  + số ngày được nợ; số ngày quá hạn = ngày mốc − hạn trả (ngày lịch, ≤ 0 là chưa quá hạn). Mỗi đợt đếm lại từ hạn trả (không nhớ đợt trước).
  Không có hoá đơn nào trong dữ liệu CRM (nợ từ trước khi CRM có lịch sử): số ngày quá hạn tối thiểu = mốc − ngày đầu lịch sử − số ngày
  được nợ (vào danh sách kiểm).
* Hạn của khách: số ngày được nợ = debt_terms.pen_days (cột RIÊNG cho chấm phạt — debt_terms.days vẫn là hạn nợ của trang Công nợ /
  Nhắc công nợ / KPI), hạn mức = debt_terms.limit_amount (đồng). Chưa có số ngày → 0 ngày; chưa có hạn mức (trống / 0) → hạn mức 0
  (cả nợ thực tế bị tính); cả hai vào danh sách kiểm trước khi chốt.
* Số tiền quá hạn = max(0, nợ thực tế − hạn mức). Chỉ phạt khi số ngày quá hạn > 0 VÀ số tiền quá hạn > 0.
* Mức: 1–5 ngày 5%, 6–15 ngày 8%, 16–30 ngày 15% — tiền phạt = số tiền quá hạn × % ÷ 30 × số ngày quá hạn, làm tròn nửa lên tới đồng
  từng dòng (tổng = cộng các dòng đã làm tròn). Từ 31 ngày (mục 6.2): phạt cố định mỗi đợt theo NỢ THỰC TẾ — tới 5 triệu (kể cả dưới
  1 triệu) 200.000, trên 5 tới 10 triệu 500.000, trên 10 triệu 1.000.000 — lặp lại mỗi đợt khi còn quá hạn và còn vượt hạn mức.
  Mục 6.1 (kế toán bấm "Áp mục 6.1" ở một dòng, bắt buộc lý do): cố định theo số tiền quá hạn — dưới 200 triệu 100.000, 200–500 triệu
  200.000, trên 500 triệu 500.000.
* Phạm vi: khách có nợ tại mốc > 0 mà sale tại mốc thuộc "sale thuộc diện chấm" (mặc định: sale ở Xếp team, trừ team Kế toán / Khác;
  kế toán sửa ở ⚙). Sale tại mốc = sale hiệu lực (reports.sale_expr), lùi theo cust_sale_log nếu khách đổi sale sau mốc. Khách
  "(Chưa gán)" vào danh sách kiểm, chưa tính — kế toán gán sale chịu phạt ở từng dòng (bắt buộc lý do) thì mới tính.
* Khách sếp (customers.is_boss): tính như khách thường theo hạn mức đã đăng ký, gắn nhãn, vào danh sách kiểm.
* Sửa tay theo khách (bảng debt_score_edits, giữ khi tính lại; mọi lần sửa ghi debt_score_log): điều chỉnh (+ ghi chú), miễn (lý do trong
  EXEMPT, "Khác" bắt buộc ghi chú), áp mục 6.1 (+ lý do), sửa tiền phạt (+ lý do), đổi sale chịu phạt (+ lý do), ghi chú. Dòng vẫn giữ
  tiền phạt CRM tính (fine_auto) để so. KiotViet không có cờ COD dùng được → COD chỉ qua miễn tay; dòng có ghi chú hoá đơn chứa cod / ship
  được gợi ý.
* Vòng đời: đợt tự tạo NHÁP khi ngày Việt Nam > mốc + ân hạn (sáng hôm sau ngày hết ân hạn, sau một lượt đồng bộ KiotViet — tick() chạy
  sau mỗi lượt đồng bộ thành công, đợt lỡ thì làm bù); nháp tự tính lại sau mỗi lượt đồng bộ (giữ phần sửa tay). Kế toán (quyền quản lý
  dữ liệu): Tính lại, Chốt (khoá; bản chụp từng dòng gồm cả số ngày / hạn mức đang dùng), Mở lại (bắt buộc lý do; bản đã chốt lưu vào
  nhật ký). Bản thử (config.TEST_MODE) không tự chạy — nút "Tính đợt ngay" vẫn chạy được. Tính hết (chỉ đọc) rồi mới mở một giao dịch
  ghi ngắn; số không đổi thì không ghi. Ghi xong live.emit("debts"); đợt mới có nháp → chuông cho người có quyền quản lý dữ liệu (bản
  thử không đẩy ra điện thoại — push.send tự chặn).
* Tính chính thức từ đợt cfg.start (mặc định Lần 1 tháng 01/2027, mốc 15/01/2027). Đợt trước đó tính thử được (nút, đánh dấu "thử")
  để so — không chốt, không tự tính lại, không vào tổng chính thức.
* Quyền: API dưới /api/debts/score… (trang 'debts'); xem theo phạm vi (sale chỉ thấy dòng của mình — nháp ghi rõ NHÁP, trưởng nhóm thấy
  team, kế toán / BGĐ / quản trị thấy tất cả); ghi / chốt / mở lại / nhập hạn chỉ quyền quản lý dữ liệu; Excel theo phạm vi người xem.
* Hạn nợ đã đăng ký (mục con của tab, GET /api/debts/score/terms): khách có số ngày được nợ chấm phạt hoặc hạn mức — Mã KH, tên khách và
  sale phụ trách LẤY TỪ CRM (file đăng ký khớp theo Mã KH; tên / "Người phụ trách" trong file chỉ hiện ở Xem trước khi lệch, để đối
  chiếu), số ngày, hạn mức, cập nhật lúc / bởi; xem theo phạm vi như trên; kế toán sửa từng dòng / thêm theo mã (POST /term). Hạn mức dưới
  1 triệu bị nhắc kiểm tra đơn vị (nút nhập cũ từng biến "50TR" thành 50đ; file ghi nghìn đồng).
"""
import base64
import hashlib
import json
import logging
import math
import re
import threading
import unicodedata
from datetime import date, datetime, timedelta
from fractions import Fraction
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import config, db, reports, work                  # work.now() gọi qua module (bài kiểm tra vá work.now)
from .main_auth import can, current_user, is_mgr, scope, team_names

router = APIRouter(prefix="/api/debts/score")
log = logging.getLogger("debt_score")

BY = "CRM tự động"
UNASSIGNED = "(Chưa gán)"
NO_TEAM = "Chưa xếp team"
SKIP_TEAMS = ("Kế toán", "Khác")                  # như todo.SKIP_TEAMS: team không chấm
START = "2027-01-1"                               # đợt chính thức đầu tiên (người dùng chốt): Lần 1 tháng 01/2027, mốc 15/01/2027
TRIAL_BACK = 3                                    # số đợt trước đợt bắt đầu hiện ở ô chọn đợt để tính thử
MAX_XLSX = 5 * 1024 * 1024
BIG_LIMIT = 10_000_000_000                        # hạn mức trên 10 tỷ: nhắc kiểm tra đơn vị (file công ty ghi nghìn đồng)
SMALL_LIMIT = 1_000_000                           # hạn mức dưới 1 triệu: nhắc kiểm tra đơn vị (nhập cũ "50TR" → 50đ; "50000" nghìn đồng → 50.000đ)
DEFAULT = {
    "grace_days": 7,
    # bậc % theo số ngày quá hạn (tới "to" ngày, ascending); quá bậc cuối → mục 6.2
    "tiers": [{"to": 5, "pct": 5}, {"to": 15, "pct": 8}, {"to": 30, "pct": 15}],
    # mục 6.2 (từ 31 ngày): cố định mỗi đợt theo nợ thực tế — "le": tới hết số đó
    "f62": [{"le": 5_000_000, "fine": 200_000}, {"le": 10_000_000, "fine": 500_000}, {"fine": 1_000_000}],
    # mục 6.1 (kế toán áp tay): cố định theo số tiền quá hạn — "lt": dưới số đó, "le": tới hết số đó
    "f61": [{"lt": 200_000_000, "fine": 100_000}, {"le": 500_000_000, "fine": 200_000}, {"fine": 500_000}],
    "sales": None,                                # None = theo Xếp team (trừ team Kế toán / Khác); danh sách = kế toán chọn
    "start": START,
}
EXEMPT = (("cod", "Thu COD / ship thu tiền"), ("boss_order", "Đơn do sếp / người khác lên"), ("no_debt", "Không tính công nợ"),
          ("hold", "Hàng chưa giao / giữ kho"), ("live", "Ký gửi live"), ("schedule", "Lịch thanh toán cố định"),
          ("return", "Trả hàng / hoàn hàng / phí ship"), ("unmatched", "Tiền chuyển chưa đối chiếu"), ("promise", "Khách hẹn trả"),
          ("other", "Khác"))
EXEMPT_LABEL = dict(EXEMPT)
STATUS = {"fined": "Bị phạt", "over": "Chưa quá ngày được nợ (vượt hạn mức)", "late": "Quá ngày, còn trong hạn mức",
          "ok": "Chưa đến hạn", "paid": "Đã trả trong ân hạn / hết nợ", "exempt": "Miễn", "unassigned": "Chưa gán sale — chưa tính"}
# phiếu trả hàng không huỷ (KiotViet: 1 đã trả, 2 đã huỷ)
RET_OK = "COALESCE(status,1)<>2 AND COALESCE(status_value,'') NOT LIKE '%hủy%' AND COALESCE(status_value,'') NOT LIKE '%huỷ%'"
COD_RE = re.compile(r"\b(cod|ship\w*|thu\s*h[ộo])\b", re.I)
_lock = threading.RLock()                          # vòng sau đồng bộ và nút bấm không tính chồng; RLock: tick → compute cùng luồng


class Closed(Exception):
    """Đợt đã chốt: không tính lại / sửa được (API trả 409)."""


# ---------------------------------------------------------------------------
# Đọc số tiền / số ngày từ file Excel, ô nhập
# ---------------------------------------------------------------------------
def _fold(s):
    """Chữ thường, bỏ dấu, gộp khoảng trắng — so tên cột / tên team không phân biệt cách gõ."""
    s = unicodedata.normalize("NFD", str(s or "")).replace("đ", "d").replace("Đ", "D")
    return " ".join("".join(ch for ch in s if unicodedata.category(ch) != "Mn").casefold().split())


def parse_money(v, unit=1):
    """Số tiền (đồng) từ ô Excel / chữ dán. Số trơn × unit (file đăng ký hạn nợ của công ty ghi NGHÌN đồng: unit=1000 → 50000 = 50 triệu);
    chữ có đơn vị không nhân unit: "50TR" / "50 triệu" = 50.000.000, "1T" / "1 tỷ" = 1.000.000.000, "1T2" = 1,2 tỷ, "1T5" = 1,5 tỷ,
    "900TR", "1TR5" = 1,5 triệu, "500K" = 500.000; "3.000.000" / "3,000,000" / "3 000 000 đ" = 3.000.000 (× unit). Trống → None,
    không đọc được / âm → ValueError."""
    if v is None or isinstance(v, bool):
        if isinstance(v, bool):
            raise ValueError(v)
        return None
    if isinstance(v, (int, float)):
        if v != v or v < 0 or math.isinf(v):
            raise ValueError(v)
        return float(round(v * unit))
    s = unicodedata.normalize("NFC", str(v)).strip().upper()
    if not s:
        return None
    for a, b in (("TRIỆU", "TR"), ("TRIEU", "TR"), ("TỶ", "TY"), ("TỈ", "TY"), ("NGHÌN", "K"), ("NGÀN", "K"), ("NGHIN", "K"), ("NGAN", "K")):
        s = s.replace(a, b)
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"(VNĐ|VND|Đ|D)$", "", s)
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)(TR|TY|T|K)(\d*)", s)
    if m:
        num, mult, tail = m.group(1).replace(",", "."), {"TR": 1e6, "TY": 1e9, "T": 1e9, "K": 1e3}[m.group(2)], m.group(3)
        if tail:                                 # 1T2 = 1,2 tỷ; 1TR5 = 1,5 triệu
            if "." in num:
                raise ValueError(v)
            num = num + "." + tail
        return float(round(Fraction(num) * Fraction(int(mult))))
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+|\d+", s):
        return float(int(re.sub(r"[.,]", "", s)) * unit)
    raise ValueError(v)


def parse_days(v):
    """Số ngày được nợ: số (3 / 7 / 15 / 30) hoặc mã N3 / N7 / N15 / NT (= 30 ngày), "30 ngày". Trống → None, sai → ValueError."""
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError(v)
    if isinstance(v, (int, float)):
        if v != v or v != int(v) or not 0 <= v <= 365:
            raise ValueError(v)
        return int(v)
    s = _fold(v).upper().replace("NGAY", "").replace(" ", "")
    if not s:
        return None
    if s == "NT":
        return 30
    m = re.fullmatch(r"N?(\d{1,3})N?", s)
    if m and int(m.group(1)) <= 365:
        return int(m.group(1))
    raise ValueError(v)


def _signed_money(v):
    """Điều chỉnh tay: số tiền có thể âm ("-500.000", "−2TR")."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return 0
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(round(v))
    s = str(v).strip().replace("−", "-")
    neg = s.startswith("-")
    x = parse_money(s.lstrip("-+").strip())
    return -int(x or 0) if neg else int(x or 0)


# ---------------------------------------------------------------------------
# Đợt, mốc, cài đặt
# ---------------------------------------------------------------------------
def parse_rid(rid):
    m = re.fullmatch(r"(\d{4})-(\d{2})-([12])", str(rid or "").strip())
    if not m or not 1 <= int(m.group(2)) <= 12 or not 2020 <= int(m.group(1)) <= 2100:
        raise ValueError("Mã đợt không hợp lệ")
    return f"{m.group(1)}-{m.group(2)}", int(m.group(3))


def mark_of(ym, part):
    """Ngày mốc: Lần 1 = ngày 15, Lần 2 = ngày cuối tháng."""
    y, m = int(ym[:4]), int(ym[5:7])
    if part == 1:
        return date(y, m, 15)
    return date(y + (m == 12), 1 if m == 12 else m + 1, 1) - timedelta(days=1)


def next_rid(rid):
    ym, p = parse_rid(rid)
    return f"{ym}-2" if p == 1 else f"{reports._ym_next_first(ym)[:7]}-1"


def prev_rid(rid):
    ym, p = parse_rid(rid)
    return f"{ym}-1" if p == 2 else f"{reports._ym_prev(ym)}-2"


def label(rid):
    ym, p = parse_rid(rid)
    return f"Lần {p} · tháng {ym[5:]}/{ym[:4]}"


def _dmy(d):
    s = str(d or "")[:10]
    return f"{s[8:10]}/{s[5:7]}/{s[:4]}" if len(s) == 10 else ""


def _fine_list(v, keys, name):
    """Bậc phạt cố định [{lt|le: số, fine: số}, …, {fine: số}] — đúng số bậc, ngưỡng tăng dần, tiền ≥ 0."""
    if not isinstance(v, list) or len(v) != len(keys) + 1:
        raise ValueError(f"{name}: cần đủ {len(keys) + 1} bậc")
    out, last = [], -1
    for i, t in enumerate(v):
        if not isinstance(t, dict):
            raise ValueError(f"{name}: bậc {i + 1} không hợp lệ")
        fine = parse_money(t.get("fine"))
        if fine is None or fine < 0:
            raise ValueError(f"{name}: thiếu tiền phạt bậc {i + 1}")
        x = {"fine": int(fine)}
        if i < len(keys):
            lim = parse_money(t.get(keys[i]))
            if lim is None or lim <= last:
                raise ValueError(f"{name}: ngưỡng bậc {i + 1} phải lớn hơn bậc trước")
            x[keys[i]] = int(lim)
            last = lim
        out.append(x)
    return out


def clean_cfg(v, strict=False):
    """Cài đặt hợp lệ (thiếu / sai → mặc định; strict = báo lỗi thay vì lặng lẽ dùng mặc định — dùng lúc kế toán lưu)."""
    out = json.loads(json.dumps(DEFAULT))
    if not isinstance(v, dict):
        if strict:
            raise ValueError("Cài đặt không hợp lệ")
        return out

    def take(key, fn):
        if key not in v or v[key] is None and key != "sales":
            return
        try:
            out[key] = fn(v[key])
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            if strict:
                raise ValueError(str(e) if isinstance(e, ValueError) and str(e) else f"Cài đặt “{key}” không hợp lệ")

    def grace(x):
        x = int(x)
        if not 0 <= x <= 60:
            raise ValueError("Ân hạn từ 0 đến 60 ngày")
        return x

    def tiers(x):
        if not isinstance(x, list) or not 1 <= len(x) <= 6:
            raise ValueError("Bậc %: từ 1 đến 6 bậc")
        res, last = [], 0
        for t in x:
            to, pct = int(t["to"]), float(str(t["pct"]).replace(",", "."))
            if to <= last or to > 365 or not 0 <= pct <= 100:
                raise ValueError("Bậc %: số ngày tăng dần, % từ 0 đến 100")
            res.append({"to": to, "pct": int(pct) if pct == int(pct) else pct})
            last = to
        return res

    def sales(x):
        if x is None:
            return None
        if not isinstance(x, list):
            raise ValueError("Danh sách sale không hợp lệ")
        return sorted({str(s).strip() for s in x if str(s or "").strip() and str(s).strip() != UNASSIGNED})

    def start(x):
        parse_rid(x)
        return str(x).strip()

    take("grace_days", grace)
    take("tiers", tiers)
    take("f62", lambda x: _fine_list(x, ("le", "le"), "Mục 6.2"))
    take("f61", lambda x: _fine_list(x, ("lt", "le"), "Mục 6.1"))
    take("sales", sales)
    take("start", start)
    return out


def cfg():
    try:
        v = json.loads(db.get_meta("debt_score_cfg") or "{}")
    except ValueError:
        v = {}
    return clean_cfg(v)


def _teams():
    """({sale: team}, {team: thứ tự}, {sale: thứ tự}) theo Xếp team."""
    rows = db.rows("SELECT sale, team, position FROM teams ORDER BY position, team, sale")
    team, to, so = {}, {}, {}
    for i, r in enumerate(rows):
        s, t = (r["sale"] or "").strip(), (r["team"] or "").strip()
        if not s:
            continue
        team[s] = t or NO_TEAM
        to.setdefault(team[s], len(to))
        so.setdefault(s, i)
    return team, to, so


def default_sales():
    """Sale thuộc diện chấm mặc định: có trong Xếp team (team không trống), trừ team Kế toán / Khác."""
    skip = {_fold(t) for t in SKIP_TEAMS}
    return {(r["sale"] or "").strip() for r in db.rows("SELECT sale, team FROM teams")
            if (r["sale"] or "").strip() and (r["team"] or "").strip() and _fold(r["team"]) not in skip}


def scope_sales(c=None):
    c = c or cfg()
    return set(c["sales"]) if c["sales"] is not None else default_sales()


# ---------------------------------------------------------------------------
# Tính một đợt
# ---------------------------------------------------------------------------
def _sale_at(day, cur):
    """cur {id: sale hiệu lực hiện tại} → {id: sale lúc 23:59 ngày `day`}: khách đổi sale sau mốc (cust_sale_log) thì lấy sale cũ của lần
    đổi đầu tiên sau mốc. Tên đã gộp ở Cài đặt (sale_map) tính theo tên mới, tên đã bỏ → (Chưa gán)."""
    mg, hid = reports.merged_sales(), set(reports.hidden_sales())

    def canon(n):
        n = (n or "").strip()
        n = mg.get(n, n)
        return UNASSIGNED if not n or n in hid else n
    out, seen = dict(cur), set()
    for r in db.rows("SELECT customer_id, old_sale FROM cust_sale_log WHERE replace(at,'T',' ') > ? ORDER BY at, id", (f"{day} 23:59:59",)):
        cid = r["customer_id"]
        if cid in out and cid not in seen:
            seen.add(cid)
            out[cid] = canon(r["old_sale"])
    return out


def _fine_pct(over, pct, days):
    """Số tiền quá hạn × % ÷ 30 × số ngày, làm tròn nửa lên tới đồng (tính phân số đúng, không sai số dấu phẩy động)."""
    x = Fraction(int(over)) * Fraction(str(pct)) * int(days) / 3000
    return int(math.floor(x + Fraction(1, 2)))


def _fixed(tiers, amount):
    for t in tiers:
        if "lt" in t:
            if amount < t["lt"]:
                return t["fine"]
        elif "le" in t:
            if amount <= t["le"]:
                return t["fine"]
        else:
            return t["fine"]
    return tiers[-1]["fine"]


def fine_rule(late, over, actual, c):
    """(mã mức, %, tiền phạt, chữ mức) khi đã quá hạn và vượt hạn mức."""
    lo = 1
    for t in c["tiers"]:
        if late <= t["to"]:
            pct = t["pct"]
            return f"p{pct}", pct, _fine_pct(over, pct, late), f"{str(pct).replace('.', ',')}% · {lo}–{t['to']} ngày"
        lo = t["to"] + 1
    return "f62", None, _fixed(c["f62"], actual), f"Mục 6.2 · từ {lo} ngày"


def _build(rid, c):
    """Số gốc của từng khách trong đợt (chỉ đọc, chưa áp sửa tay): nợ tại mốc, thanh toán trong ân hạn, hạn, ngày HĐ gần nhất, quá hạn…
    → (dòng, thông tin đợt)."""
    ym, part = parse_rid(rid)
    mk = mark_of(ym, part)
    ge = mk + timedelta(days=c["grace_days"])
    day, a, b = mk.isoformat(), (mk + timedelta(days=1)).isoformat(), (ge + timedelta(days=1)).isoformat()
    bal = reports.debt_at(day)
    owing = {cid: v for cid, v in bal.items() if v > 0.5}
    info = {"mark": day, "grace_end": ge.isoformat(), "excluded": {}}
    if not owing:
        return [], info
    cust = {}
    ids = sorted(owing)
    for i in range(0, len(ids), 500):
        part_ids = ids[i:i + 500]
        for r in db.rows(f"""SELECT c.id, c.code, c.name, {reports.sale_expr()} sale, COALESCE(c.is_boss,0) is_boss FROM customers c
                             WHERE c.id IN ({','.join('?' * len(part_ids))})""", tuple(part_ids)):
            cust[r["id"]] = r
    sale = _sale_at(day, {cid: (r["sale"] or "").strip() or UNASSIGNED for cid, r in cust.items()})
    keep = scope_sales(c)
    rows_ids = []
    for cid in ids:
        s = sale.get(cid, UNASSIGNED)
        if s == UNASSIGNED or s in keep:
            rows_ids.append(cid)
        else:
            info["excluded"][s] = info["excluded"].get(s, 0) + 1
    if not rows_ids:
        return [], info
    pay = {r["cid"]: r["v"] or 0 for r in db.rows(
        "SELECT partner_id cid, SUM(amount) v FROM cashflow WHERE status=0 AND trans_date >= ? AND trans_date < ? GROUP BY 1", (a, b))}
    ret = {r["cid"]: r["v"] or 0 for r in db.rows(
        f"SELECT customer_id cid, SUM(total) v FROM returns WHERE return_date >= ? AND return_date < ? AND {RET_OK} GROUP BY 1", (a, b))}
    ret_cancel = {r["cid"]: r["n"] for r in db.rows(
        f"SELECT customer_id cid, COUNT(*) n FROM returns WHERE return_date >= ? AND NOT ({RET_OK}) GROUP BY 1", (a,))}
    terms = {r["customer_id"]: r for r in db.rows("SELECT customer_id, pen_days, limit_amount FROM debt_terms")}
    invs = {}
    for i in range(0, len(rows_ids), 500):
        part_ids = rows_ids[i:i + 500]
        for r in db.rows(f"""SELECT i.customer_id cid, i.code, substr(i.purchase_date,1,10) d, i.total, COALESCE(i.description,'') note
            FROM invoices i WHERE {reports.INV_OK} AND i.total > 0 AND i.purchase_date < ? AND i.customer_id IN ({','.join('?' * len(part_ids))})
            ORDER BY i.customer_id, i.purchase_date DESC, i.id DESC""", (a,) + tuple(part_ids)):
            invs.setdefault(r["cid"], []).append(r)
    hist = reports.history_start()
    out = []
    for cid in rows_ids:
        cu, debt = cust[cid], int(round(owing[cid]))
        t = terms.get(cid) or {}
        pen = t.get("pen_days")
        lim = t.get("limit_amount") or 0
        mine = invs.get(cid, [])
        last_inv = mine[0]["d"] if mine else None
        left, oldest, cod = owing[cid], None, ""
        for r in mine:                                # như trang Công nợ: tiền trả tính cho hoá đơn cũ trước → nợ nằm ở HĐ mới nhất
            if left <= 0.5:
                break
            if not cod and COD_RE.search(r["note"]):
                cod = f"HĐ {r['code']}: {' '.join(r['note'].split())[:80]}"
            oldest = r["d"]
            left -= min(left, r["total"])
        inv_old, due, late = not last_inv, None, None
        if last_inv:
            due = date.fromisoformat(last_inv) + timedelta(days=pen or 0)
            late = (mk - due).days
        elif hist and hist <= day:                    # không có hoá đơn nào trong dữ liệu CRM: quá hạn tối thiểu tính từ ngày đầu lịch sử
            late = (mk - date.fromisoformat(hist)).days - (pen or 0)
        gp, gr = max(0, int(round(pay.get(cid, 0)))), max(0, int(round(ret.get(cid, 0))))
        out.append({"customer_id": cid, "code": cu["code"] or "", "name": cu["name"] or "", "is_boss": int(bool(cu["is_boss"])),
                    "sale_auto": sale.get(cid, UNASSIGNED), "debt_mark": debt, "grace_pay": gp, "grace_ret": gr, "grace_paid": gp + gr,
                    "pen_days": pen if pen is not None else 0, "days_missing": int(pen is None),
                    "limit_amount": int(round(lim)) if lim > 0 else 0, "limit_missing": int(not lim or lim <= 0),
                    "limit_small": int(0 < lim < SMALL_LIMIT),
                    "last_inv": last_inv, "inv_old": int(inv_old), "hist_start": (hist or None) if inv_old else None,
                    "due_d": due.isoformat() if due else None, "late_days": late,
                    "oldest_d": oldest, "oldest_days": (mk - date.fromisoformat(oldest)).days if oldest else None, "older": int(left > 0.5),
                    "cod_hint": cod, "ret_cancel": int(ret_cancel.get(cid, 0))})
    return out, info


def _finish(b, e, c, teams):
    """Áp sửa tay `e` lên số gốc `b` → dòng cuối: nợ thực tế, số tiền quá hạn, mức, tiền phạt, trạng thái."""
    e = {k: v for k, v in (e or {}).items() if v not in (None, "", 0, False) or k == "fine_set" and v is not None}
    r = {k: b[k] for k in ("customer_id", "code", "name", "is_boss", "sale_auto", "debt_mark", "grace_pay", "grace_ret", "grace_paid",
                           "pen_days", "days_missing", "limit_amount", "limit_missing", "limit_small", "last_inv", "inv_old", "hist_start",
                           "due_d", "late_days", "oldest_d", "oldest_days", "older", "cod_hint", "ret_cancel") if k in b}
    sale = (e.get("sale_set") or "").strip() or b["sale_auto"]
    adj = int(e.get("adjust") or 0)
    actual = b["debt_mark"] - b["grace_paid"] - adj
    over = max(0, actual - (b["limit_amount"] or 0)) if actual > 0 else 0
    late = b["late_days"]
    tier, rate, auto, tier_txt = "", None, 0, ""
    if sale == UNASSIGNED:
        st = "unassigned"
    elif actual <= 0:
        st = "paid"
    elif late is not None and late > 0 and over > 0:
        st = "fined"
        tier, rate, auto, tier_txt = fine_rule(late, over, actual, c)
    elif over > 0:
        st = "over"
    elif late is not None and late > 0:
        st = "late"
    else:
        st = "ok"
    fine = auto
    if st == "unassigned":
        fine = 0
    elif e.get("exempt"):
        st, fine = "exempt", 0
    elif e.get("fine_set") is not None:
        fine, tier, tier_txt = int(e["fine_set"]), "set", "Kế toán sửa"
        st = "fined" if fine > 0 else st
    elif e.get("s61") and over > 0:
        fine, tier, rate, tier_txt = _fixed(c["f61"], over), "f61", None, "Mục 6.1 · kế toán áp"
        st = "fined"
    r.update(sale=sale, team=teams.get(sale) or NO_TEAM, adjust=adj, actual=actual, over_amount=over, tier=tier, rate=rate,
             tier_label=tier_txt, fine_auto=auto, fine=fine, status=st, exempt=e.get("exempt") or "",
             exempt_label=EXEMPT_LABEL.get(e.get("exempt") or "", ""), note=e.get("note") or "", edit=e or None, manual=int(bool(e)))
    r["review"] = int(st == "unassigned" or bool(b["is_boss"] or b["days_missing"] or b["limit_missing"] or b.get("limit_small")
                                                 or b["cod_hint"] or b["inv_old"] or b["ret_cancel"] or e))
    return r


def _summary(rows, info=None):
    by = {}
    for r in rows:
        g = by.setdefault(r["sale"], {"fine": 0, "n": 0, "rows": 0, "team": r["team"]})
        g["rows"] += 1
        g["fine"] += r["fine"]
        g["n"] += 1 if r["fine"] > 0 else 0
    return {"rows": len(rows), "fine": sum(r["fine"] for r in rows), "n": sum(1 for r in rows if r["fine"] > 0),
            "by_sale": by, "excluded": (info or {}).get("excluded") or {}}


def _hash(rows, c):
    return hashlib.sha1(json.dumps([rows, c], sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def _edits(rid):
    out = {}
    for r in db.rows("SELECT customer_id, data, by_name, at FROM debt_score_edits WHERE rid=?", (rid,)):
        try:
            e = json.loads(r["data"] or "{}")
        except ValueError:
            e = {}
        if isinstance(e, dict) and e:
            e["by_name"], e["at"] = r["by_name"] or "", r["at"] or ""
            out[r["customer_id"]] = e
    return out


def _closed_text(r):
    at = r.get("closed_at") or ""
    return (f"{label(r['rid'])} đã chốt ngày {_dmy(at)} ({r.get('closed_by_name') or r.get('closed_by') or ''}) — không sửa / tính lại "
            "được nữa. Cần sửa thì kế toán bấm Mở lại (ghi lý do).")


def _log(con, rid, action, user=None, note="", data=None, cid=None):
    con.execute("INSERT INTO debt_score_log(rid,customer_id,action,by_user,by_name,at,note,data) VALUES(?,?,?,?,?,?,?,?)",
                (rid, cid, action, (user or {}).get("username") or BY, (user or {}).get("display_name") or BY, work._iso(work.now()),
                 note or "", json.dumps(data, ensure_ascii=False, default=str) if data is not None else None))


def compute(rid, user=None, auto=False, sync_at=None, wait=None):
    """Tính (tính lại) đợt `rid`: chưa có thì tạo NHÁP. Đã chốt → Closed; chưa qua mốc → ValueError. auto = vòng nền / tính lại ngầm
    (không ghi nhật ký "tính lại"); wait = chờ lượt khác tính xong (mặc định: bấm tay thì chờ, vòng nền thì thôi).
    Tính hết (chỉ đọc) rồi mới mở một giao dịch ghi ngắn; số không đổi thì chỉ ghi lần kiểm tra. → {rid, created, changed, rows, sum}."""
    ym, part = parse_rid(rid)
    if work.now().date() <= mark_of(ym, part):
        raise ValueError(f"{label(rid)} chưa qua mốc {_dmy(mark_of(ym, part))}")
    wait = (not auto) if wait is None else wait
    acquired = _lock.acquire(timeout=120) if wait else _lock.acquire(blocking=False)
    if not acquired:
        return {"rid": rid, "busy": True}
    try:
        cur = db.one("SELECT * FROM debt_score_rounds WHERE rid=?", (rid,))
        if cur and cur["status"] == "closed":
            raise Closed(_closed_text(cur))
        c = cfg()
        base, info = _build(rid, c)
        teams = _teams()[0]
        edits = _edits(rid)
        rows = [_finish(b, edits.get(b["customer_id"]), c, teams) for b in base]
        summ = _summary(rows, info)
        used = {k: c[k] for k in ("grace_days", "tiers", "f62", "f61", "start")}
        used["sales"] = sorted(scope_sales(c))
        h = _hash(rows, used)
        now = work._iso(work.now())
        trial = int(rid < c["start"])
        sync_at = sync_at or db.get_meta("last_sync") or ""
        with db.cursor() as con:
            con.execute("BEGIN IMMEDIATE")
            old = con.execute("SELECT status, hash FROM debt_score_rounds WHERE rid=?", (rid,)).fetchone()
            if old and old["status"] == "closed":
                raise Closed(_closed_text(dict(con.execute("SELECT * FROM debt_score_rounds WHERE rid=?", (rid,)).fetchone())))
            created, changed = old is None, old is None or old["hash"] != h
            if created:
                con.execute("""INSERT INTO debt_score_rounds(rid,ym,part,mark_d,grace_end,trial,status,cfg,sum,hash,sync_at,computed_at,checked_at,
                               created_at,created_by) VALUES(?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?)""",
                            (rid, ym, part, info["mark"], info["grace_end"], trial, json.dumps(used, ensure_ascii=False),
                             json.dumps(summ, ensure_ascii=False), h, sync_at, now, now, now, (user or {}).get("display_name") or BY))
            elif changed:
                con.execute("""UPDATE debt_score_rounds SET mark_d=?, grace_end=?, trial=?, cfg=?, sum=?, hash=?, sync_at=?, computed_at=?, checked_at=?
                               WHERE rid=?""", (info["mark"], info["grace_end"], trial, json.dumps(used, ensure_ascii=False),
                                                json.dumps(summ, ensure_ascii=False), h, sync_at, now, now, rid))
            else:
                con.execute("UPDATE debt_score_rounds SET sync_at=?, checked_at=?, trial=? WHERE rid=?", (sync_at, now, trial, rid))
            if changed:
                con.execute("DELETE FROM debt_score_rows WHERE rid=?", (rid,))
                con.executemany("INSERT INTO debt_score_rows(rid,customer_id,sale,team,status,fine,data) VALUES(?,?,?,?,?,?,?)",
                                [(rid, r["customer_id"], r["sale"], r["team"], r["status"], r["fine"], json.dumps(r, ensure_ascii=False))
                                 for r in rows])
            if created or not auto:
                _log(con, rid, "create" if created else "recompute", user,
                     data={"rows": summ["rows"], "fine": summ["fine"], "n": summ["n"], "changed": changed})
        return {"rid": rid, "created": created, "changed": changed, "rows": len(rows), "sum": summ}
    finally:
        _lock.release()


def _mgr_users():
    """Tài khoản có quyền quản lý dữ liệu (kế toán, BGĐ, quản trị) — nhận chuông khi có đợt nháp mới."""
    out = {config.ADMIN_USER}
    for u in db.rows("""SELECT u.username, u.role, r.perms FROM crm_users u LEFT JOIN roles r ON r.code=u.role
                        WHERE COALESCE(u.active,1)=1"""):
        try:
            perms = json.loads(u["perms"] or "[]")
        except ValueError:
            perms = []
        if u["role"] == "admin" or "manage" in perms:
            out.add(u["username"])
    return sorted(x for x in out if x)


def _new_text(rid):
    return f"Chấm công nợ {label(rid)}: CRM đã tính bản NHÁP — kiểm tra danh sách kiểm rồi chốt"


def _link(rid):
    return f"#debts?tab=cham&rid={rid}"


def tick(auto=True, sync_at=None):
    """Sau mỗi lượt đồng bộ KiotViet: tạo NHÁP cho đợt chính thức đã hết ân hạn mà chưa có (đợt lỡ thì làm bù), tính lại mọi nháp chính
    thức (giữ sửa tay). Bản thử không tự chạy. → {created: [rid], changed: [rid], skipped}."""
    if auto and config.TEST_MODE:
        return {"created": [], "changed": [], "skipped": "test"}
    if not (_lock.acquire(blocking=False) if auto else _lock.acquire(timeout=120)):
        return {"created": [], "changed": [], "skipped": "busy"}
    created, changed = [], []
    try:
        c = cfg()
        today = work.now().date()
        have = {r["rid"]: r for r in db.rows("SELECT rid, status, trial FROM debt_score_rounds")}
        todo, rid = [], c["start"]
        for _ in range(48):                           # đợt chính thức đã hết ân hạn (cũ → mới)
            ym, p = parse_rid(rid)
            if today <= mark_of(ym, p) + timedelta(days=c["grace_days"]):
                break
            if rid not in have:
                todo.append(rid)
            rid = next_rid(rid)
        todo += [r for r, x in sorted(have.items()) if x["status"] == "draft" and r >= c["start"] and r not in todo]
        for rid in todo:
            try:
                res = compute(rid, auto=True, sync_at=sync_at)
            except Closed:
                continue
            except Exception:
                log.exception("chấm công nợ %s", rid)
                continue
            if res.get("created"):
                created.append(rid)
            elif res.get("changed"):
                changed.append(rid)
    finally:
        _lock.release()
    if created or changed:
        log.info("chấm công nợ: tạo nháp %s, tính lại %s", created, changed)
        try:
            from . import backup, live
            backup.save()                             # chỉ máy chủ ổ tạm có DATABASE_URL; VPS / bản thử tự bỏ qua
            for rid in created:                       # chuông cho kế toán / BGĐ / quản trị (bản thử: push.send không đẩy)
                live.emit("debts", None, BY, _new_text(rid), notify=_mgr_users(), data={"link": _link(rid)})
            if changed and not created:
                live.emit("debts")                    # không kèm chữ: không chuông; trang đang mở chỉ hiện nút cập nhật
        except Exception:
            log.exception("debt score notify failed")
    return {"created": created, "changed": changed, "skipped": None}


def recompute_drafts(user=None):
    """Sau khi đổi hạn nợ / cài đặt: tính lại mọi đợt nháp (cả đợt thử) để thấy ngay số mới. Trả các đợt đã đổi."""
    out = []
    for r in db.rows("SELECT rid FROM debt_score_rounds WHERE status='draft' ORDER BY rid"):
        try:
            res = compute(r["rid"], user=None, auto=True, wait=True)
            if res.get("changed"):
                out.append(r["rid"])
        except (Closed, ValueError):
            continue
        except Exception:
            log.exception("tính lại %s", r["rid"])
    return out


# ---------------------------------------------------------------------------
# Xem đợt
# ---------------------------------------------------------------------------
def _vn(s):
    """Giờ ghi bằng giờ máy chủ (last_sync: datetime.now()) → giờ Việt Nam, dạng ISO đến giây."""
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(str(s))
    except ValueError:
        return ""
    if d.tzinfo is None:
        d = d.astimezone()
    return d.astimezone(work.VN).replace(tzinfo=None).isoformat(timespec="seconds")


def round_list(c=None, today=None):
    c = c or cfg()
    today = today or work.now().date()
    have = {r["rid"]: r for r in db.rows("SELECT rid, status, trial FROM debt_score_rounds")}
    first = c["start"]
    for _ in range(TRIAL_BACK):
        first = prev_rid(first)
    out, rid = [], first
    for _ in range(240):
        ym, p = parse_rid(rid)
        if mark_of(ym, p) >= today:
            break
        out.append(rid)
        rid = next_rid(rid)
    if len(out) > 30:                                 # lâu năm: chỉ giữ 24 đợt gần nhất (đợt đã tính vẫn hiện)
        out = out[-24:]
    res = []
    for rid in sorted(set(out) | set(have)):
        ym, p = parse_rid(rid)
        mk = mark_of(ym, p)
        ge = mk + timedelta(days=c["grace_days"])
        h = have.get(rid) or {}
        res.append({"rid": rid, "label": label(rid), "mark": mk.isoformat(), "grace_end": ge.isoformat(), "status": h.get("status"),
                    "trial": rid < c["start"], "reached": today > mk, "due": today > ge})
    return res


def _default_rid(rounds, c):
    due = [r["rid"] for r in rounds if r["due"]]
    made = [r["rid"] for r in rounds if r["status"] and r["rid"] >= c["start"]]
    cand = due[-1:] + made[-1:]
    if cand:
        return max(cand)
    reached = [r["rid"] for r in rounds if r["reached"]]
    return reached[-1] if reached else c["start"]


def _visible(user, sale=None):
    """(tên sale người này được xem — None = tất cả, bộ lọc sale đang chọn — None = không lọc)."""
    names = team_names(user)
    s = scope(user, sale)
    pick = None if s is None else {s} if isinstance(s, str) else set(s)
    return (None if names is None else {n.strip() for n in names}), (None if pick is None else {p.strip() for p in pick})


def _rows_of(rid):
    out = []
    for r in db.rows("SELECT data FROM debt_score_rows WHERE rid=?", (rid,)):
        try:
            out.append(json.loads(r["data"]))
        except ValueError:
            continue
    return out


def _agg_sum(rnd, names, pick):
    """Tổng theo sale của một đợt khác (đọc bản tóm tắt) trong phạm vi người xem → {sale: {fine, n}}."""
    if not rnd:
        return {}
    try:
        by = (json.loads(rnd["sum"] or "{}") or {}).get("by_sale") or {}
    except ValueError:
        return {}
    return {s: g for s, g in by.items() if (names is None or s in names) and (pick is None or s in pick)}


def checklist(rnd, rows, today):
    """Danh sách kiểm trước khi chốt (kế toán / quản lý)."""
    items = []
    ge = rnd["grace_end"]
    if today.isoformat() <= ge:
        items.append({"key": "grace", "level": "warn", "n": 0, "ids": [],
                      "label": f"Chưa hết ân hạn (tới hết ngày {_dmy(ge)}): thanh toán trong ân hạn còn thay đổi — chưa chốt được"})
    last = max(_vn(db.get_meta("last_sync")), _vn(rnd.get("sync_at")))
    ok = bool(last) and last > f"{ge}T23:59:59"
    items.append({"key": "sync", "level": "ok" if ok else "warn", "n": 0, "ids": [],
                  "label": (f"Đã đồng bộ KiotViet sau khi hết ân hạn (lần gần nhất {_dmy(last)} {last[11:16]})" if ok else
                            f"Chưa có lượt đồng bộ KiotViet nào sau khi hết ân hạn ({_dmy(ge)}) — phiếu thu cuối ân hạn có thể còn thiếu")})

    def add(key, txt, pred, level="warn"):
        ids = [r["customer_id"] for r in rows if pred(r)]
        items.append({"key": key, "level": level if ids else "ok", "n": len(ids), "ids": ids, "label": txt})
    live_ = lambda r: r["status"] not in ("exempt", "unassigned", "paid")          # noqa: E731
    add("days", "Khách chưa có số ngày được nợ (đang tính 0 ngày)", lambda r: r["days_missing"] and live_(r))
    add("limit", "Khách chưa có hạn mức tiền (đang tính hạn mức 0 — cả nợ thực tế bị tính)", lambda r: r["limit_missing"] and live_(r))
    add("small", "Hạn mức dưới 1 triệu — kiểm tra đơn vị (nút nhập cũ từng biến “50TR” thành 50đ; file đăng ký ghi nghìn đồng: 50000 = "
        "50 triệu) — nhập lại file hạn nợ hoặc sửa ở Hạn nợ đã đăng ký", lambda r: r.get("limit_small") and live_(r))
    add("unassigned", "Khách (Chưa gán) sale — chưa tính, gán sale chịu phạt ở từng dòng", lambda r: r["status"] == "unassigned")
    add("boss", "Khách sếp — kiểm tra hạn mức đã đăng ký", lambda r: r["is_boss"], "info")
    add("cod", "Gợi ý COD / ship: ghi chú hoá đơn còn nợ có chữ cod / ship — miễn nếu ship thu tiền",
        lambda r: r["cod_hint"] and r["status"] != "exempt")
    add("old", "Nợ không có hoá đơn trong dữ liệu CRM (nợ từ trước khi CRM có lịch sử) — số ngày quá hạn là số tối thiểu",
        lambda r: r["inv_old"])
    add("retc", "Có phiếu trả hàng đã huỷ sau mốc — nợ tại mốc (như trang Công nợ) có thể cao hơn thực tế, kiểm tra / điều chỉnh tay",
        lambda r: r["ret_cancel"])
    add("manual", "Dòng đã sửa tay (điều chỉnh, miễn, 6.1, sửa tiền phạt, đổi sale, ghi chú)", lambda r: r["manual"], "info")
    have = {r["customer_id"] for r in rows}
    gone = [cid for cid in _edits(rnd["rid"]) if cid not in have]
    if gone:
        names = {r["id"]: f"{r['code']} · {r['name']}" for r in db.rows(
            f"SELECT id, code, name FROM customers WHERE id IN ({','.join('?' * len(gone))})", tuple(gone))}
        items.append({"key": "gone", "level": "info", "n": len(gone), "ids": [], "names": [names.get(x, str(x)) for x in gone][:30],
                      "label": "Khách đã sửa tay nhưng không còn trong đợt (hết nợ tại mốc / không thuộc diện chấm) — phần sửa giữ lại, không tính"})
    try:
        ex = (json.loads(rnd.get("sum") or "{}") or {}).get("excluded") or {}
    except ValueError:
        ex = {}
    if ex:
        items.append({"key": "scope", "level": "info", "n": sum(ex.values()), "ids": [],
                      "names": [f"{s}: {n} khách" for s, n in sorted(ex.items(), key=lambda x: -x[1])][:30],
                      "label": "Khách của sale không thuộc diện chấm (không tính — đổi ở ⚙ Quy tắc nếu cần)"})
    return items


def view(user, rid=None, sale=None):
    c = cfg()
    today = work.now().date()
    rounds = round_list(c, today)
    rid = rid or _default_rid(rounds, c)
    ym, part = parse_rid(rid)
    mk = mark_of(ym, part)
    rnd = db.one("SELECT * FROM debt_score_rounds WHERE rid=?", (rid,))
    rc = c
    if rnd:
        try:
            rc = clean_cfg(json.loads(rnd["cfg"] or "{}"))
        except ValueError:
            rc = c
    ge = date.fromisoformat(rnd["grace_end"]) if rnd else mk + timedelta(days=c["grace_days"])
    names, pick = _visible(user, sale)
    rows = _rows_of(rid) if rnd else []
    mine = [r for r in rows if names is None or r["sale"] in names]
    vis = [r for r in mine if pick is None or r["sale"] in pick]
    team, t_ord, s_ord = _teams()
    vis.sort(key=lambda r: (t_ord.get(r["team"], 999), r["team"], s_ord.get(r["sale"], 9999), r["sale"], -r["fine"], -r["debt_mark"]))
    prid = prev_rid(rid)
    prnd = db.one("SELECT rid, status, trial, sum FROM debt_score_rounds WHERE rid=?", (prid,))
    prev = _agg_sum(prnd, names, pick)
    trial = (rnd["trial"] == 1) if rnd else rid < c["start"]
    mrids = [f"{ym}-1", f"{ym}-2"]
    mrnd = {x: (rnd if x == rid else db.one("SELECT rid, status, trial, sum FROM debt_score_rounds WHERE rid=?", (x,))) for x in mrids}
    # tổng tháng = Lần 1 + Lần 2 cùng loại: đợt thử không cộng vào tổng của đợt chính thức (và ngược lại) — đợt bắt đầu là Lần 2 thì Lần 1
    # của tháng đó chỉ là số thử
    counted = {x: bool(r) and (x == rid or bool(r["trial"]) == trial) for x, r in mrnd.items()}
    month = {}
    for x, r in mrnd.items():
        if not r or x == rid or not counted[x]:
            continue
        for s, g in _agg_sum(r, names, pick).items():
            m = month.setdefault(s, {"fine": 0, "n": 0, "team": g.get("team")})
            m["fine"] += g["fine"]
            m["n"] += g["n"]
    sales = {}
    for r in vis:
        g = sales.setdefault(r["sale"], {"sale": r["sale"], "team": r["team"], "fine": 0, "n": 0, "rows": 0, "debt": 0, "over": 0})
        g["fine"] += r["fine"]
        g["n"] += 1 if r["fine"] > 0 else 0
        g["rows"] += 1
        g["debt"] += r["debt_mark"]
        g["over"] += r["over_amount"]
    for s, g in list(prev.items()) + list(month.items()):   # sale chỉ có ở đợt trước / đợt kia của tháng: vẫn hiện (▲▼, tổng tháng)
        if s not in sales:
            sales[s] = {"sale": s, "team": team.get(s) or g.get("team") or NO_TEAM, "fine": 0, "n": 0, "rows": 0, "debt": 0, "over": 0}
    for s, g in sales.items():
        p = prev.get(s)
        g["prev_fine"], g["prev_n"] = (p["fine"], p["n"]) if p else (None, None)
        g["month_fine"] = g["fine"] + month.get(s, {}).get("fine", 0)
    S = sorted(sales.values(), key=lambda g: (t_ord.get(g["team"], 999), g["team"], s_ord.get(g["sale"], 9999), g["sale"]))
    teams = {}
    for g in S:
        t = teams.setdefault(g["team"], {"team": g["team"], "fine": 0, "n": 0, "rows": 0, "prev_fine": None, "prev_n": None, "month_fine": 0})
        for k in ("fine", "n", "rows", "month_fine"):
            t[k] += g[k]
        if g["prev_fine"] is not None:
            t["prev_fine"] = (t["prev_fine"] or 0) + g["prev_fine"]
            t["prev_n"] = (t["prev_n"] or 0) + g["prev_n"]
    T = {"fine": sum(r["fine"] for r in vis), "n": sum(1 for r in vis if r["fine"] > 0), "rows": len(vis),
         "debt": sum(r["debt_mark"] for r in vis), "actual": sum(max(0, r["actual"]) for r in vis),
         "over": sum(r["over_amount"] for r in vis), "prev_fine": sum(g["fine"] for g in prev.values()) if prnd else None,
         "prev_n": sum(g["n"] for g in prev.values()) if prnd else None}
    T["month_fine"] = T["fine"] + sum(m["fine"] for m in month.values())
    mgr, status = is_mgr(user), rnd["status"] if rnd else None
    why = ""
    if status == "draft":
        why = ("Đợt tính thử không chốt" if trial else f"Chưa hết ân hạn (tới hết ngày {_dmy(ge)})" if today <= ge else "")
    out = {"rid": rid, "label": label(rid), "ym": ym, "part": part, "mark": mk.isoformat(), "grace_end": ge.isoformat(),
           "grace_days": rc["grace_days"], "auto_from": (ge + timedelta(days=1)).isoformat(), "trial": trial, "start": c["start"],
           "start_label": label(c["start"]), "status": status, "exists": bool(rnd), "today": today.isoformat(),
           "reached": today > mk, "due": today > ge, "hash": rnd["hash"] if rnd else None,
           "computed_at": rnd["computed_at"] if rnd else None, "checked_at": rnd["checked_at"] if rnd else None,
           "sync_at": _vn(rnd["sync_at"]) if rnd else None, "closed_at": rnd["closed_at"] if rnd else None,
           "closed_by_name": rnd["closed_by_name"] if rnd else None, "created_by": rnd["created_by"] if rnd else None,
           "can_edit": mgr, "can_export": can(user, "export"),
           "can_compute": mgr and today > mk and status != "closed", "can_close": mgr and status == "draft" and not why, "close_why": why,
           "can_reopen": mgr and status == "closed",
           "rows": vis, "sales": S, "teams": list(teams.values()), "total": T,
           "prev": {"rid": prid, "label": label(prid), "exists": bool(prnd), "trial": bool(prnd and prnd["trial"]),
                    "status": prnd["status"] if prnd else None},
           "month": [{"rid": x, "label": label(x), "exists": bool(mrnd[x]), "status": mrnd[x]["status"] if mrnd[x] else None,
                      "trial": bool(mrnd[x] and mrnd[x]["trial"]), "counted": counted[x]} for x in mrids],
           "rounds": rounds, "cfg": {k: rc[k] for k in ("grace_days", "tiers", "f62", "f61")}, "reasons": [list(x) for x in EXEMPT],
           "statuses": STATUS, "checklist": None, "scope_sales": None}
    if mgr and rnd:
        out["checklist"] = checklist(dict(rnd), mine, today)
    if mgr:
        out["scope_sales"] = sorted(scope_sales(c))
    return out


# ---------------------------------------------------------------------------
# Sửa tay, chốt, mở lại
# ---------------------------------------------------------------------------
def _need_mgr(user):
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ kế toán / quản lý dữ liệu được sửa chấm công nợ")


def _rid(v):
    try:
        parse_rid(v)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return str(v).strip()


def _round(rid):
    r = db.one("SELECT * FROM debt_score_rounds WHERE rid=?", (rid,))
    if not r:
        raise HTTPException(404, f"{label(rid)} chưa tính")
    return r


def _txt(b, k, n=300):
    return " ".join(str(b.get(k) or "").split())[:n]


def save_edit(rid, cid, b, user):
    """Sửa tay một dòng (đợt nháp). Mỗi phần có lý do bắt buộc; trường gửi lên rỗng = bỏ phần sửa đó."""
    with _lock:
        rnd = _round(rid)
        if rnd["status"] == "closed":
            raise HTTPException(409, _closed_text(rnd))
        row = db.one("SELECT data FROM debt_score_rows WHERE rid=? AND customer_id=?", (rid, cid))
        if not row:
            raise HTTPException(404, "Khách không có trong đợt này")
        base = json.loads(row["data"])
        old = {k: v for k, v in (_edits(rid).get(cid) or {}).items() if k not in ("by_name", "at")}
        new = dict(old)
        if "adjust" in b:
            try:
                v = _signed_money(b.get("adjust"))
            except ValueError:
                raise HTTPException(400, "Số tiền điều chỉnh chưa đúng")
            note = _txt(b, "adjust_note")
            if v and not note:
                raise HTTPException(400, "Điều chỉnh tay cần ghi chú (vd: khách đã chuyển khoản ngày …, chưa lên KiotViet)")
            new["adjust"], new["adjust_note"] = (v, note) if v else (0, "")
        if "exempt" in b:
            code, note = str(b.get("exempt") or "").strip(), _txt(b, "exempt_note")
            if code and code not in EXEMPT_LABEL:
                raise HTTPException(400, "Lý do miễn không hợp lệ")
            if code == "other" and not note:
                raise HTTPException(400, "Miễn với lý do Khác cần ghi rõ lý do")
            new["exempt"], new["exempt_note"] = (code, note) if code else ("", "")
        if "s61" in b:
            on, note = bool(b.get("s61")), _txt(b, "s61_note")
            if on and not note:
                raise HTTPException(400, "Áp mục 6.1 cần ghi lý do")
            new["s61"], new["s61_note"] = (1, note) if on else (0, "")
        if "fine_set" in b:
            v, note = b.get("fine_set"), _txt(b, "fine_note")
            if v in (None, ""):
                new["fine_set"], new["fine_note"] = None, ""
            else:
                try:
                    v = parse_money(v)
                except ValueError:
                    v = None
                if v is None or v < 1:
                    raise HTTPException(400, "Tiền phạt sửa tay phải lớn hơn 0 (không phạt thì dùng Miễn, kèm lý do)")
                if not note:
                    raise HTTPException(400, "Sửa tiền phạt cần ghi lý do")
                new["fine_set"], new["fine_note"] = int(v), note
        if "sale_set" in b:
            s, note = str(b.get("sale_set") or "").strip(), _txt(b, "sale_note")
            if s and s != base["sale_auto"]:
                if s not in scope_sales() and s not in default_sales():
                    raise HTTPException(400, "Chọn một sale thuộc diện chấm")
                if not note:
                    raise HTTPException(400, "Đổi sale chịu phạt cần ghi lý do")
                new["sale_set"], new["sale_note"] = s, note
            else:
                new["sale_set"], new["sale_note"] = "", ""
        if "note" in b:
            new["note"] = _txt(b, "note", 500)
        new = {k: v for k, v in new.items() if v not in (None, "", 0) or k == "fine_set" and v is not None}
        try:
            rc = clean_cfg(json.loads(rnd["cfg"] or "{}"))
        except ValueError:
            rc = cfg()
        teams = _teams()[0]
        now = work._iso(work.now())
        r = _finish(base, dict(new, by_name=user.get("display_name") or "", at=now) if new else None, rc, teams)
        if new.get("s61") and r["tier"] != "f61" and not new.get("exempt") and new.get("fine_set") is None:
            raise HTTPException(400, "Dòng này không có số tiền quá hạn — không áp mục 6.1 được")
        # cùng thứ tự với compute (theo id khách) → cùng dấu số: lượt tính lại ngầm sau đó không thấy "đổi" giả, không báo nút cập nhật
        rows = sorted([x for x in _rows_of(rid) if x["customer_id"] != cid] + [r], key=lambda x: x["customer_id"])
        summ = _summary(rows, json.loads(rnd["sum"] or "{}"))
        h = _hash(rows, json.loads(rnd["cfg"] or "{}"))
        with db.cursor() as con:
            con.execute("BEGIN IMMEDIATE")
            st = con.execute("SELECT status FROM debt_score_rounds WHERE rid=?", (rid,)).fetchone()
            if not st or st["status"] == "closed":
                raise HTTPException(409, _closed_text(dict(rnd, status="closed")) if st else f"{label(rid)} chưa tính")
            if new:
                con.execute("""INSERT INTO debt_score_edits(rid,customer_id,data,by_user,by_name,at) VALUES(?,?,?,?,?,?)
                               ON CONFLICT(rid, customer_id) DO UPDATE SET data=excluded.data, by_user=excluded.by_user,
                               by_name=excluded.by_name, at=excluded.at""",
                            (rid, cid, json.dumps(new, ensure_ascii=False), user.get("username"), user.get("display_name"), now))
            else:
                con.execute("DELETE FROM debt_score_edits WHERE rid=? AND customer_id=?", (rid, cid))
            con.execute("UPDATE debt_score_rows SET sale=?, team=?, status=?, fine=?, data=? WHERE rid=? AND customer_id=?",
                        (r["sale"], r["team"], r["status"], r["fine"], json.dumps(r, ensure_ascii=False), rid, cid))
            con.execute("UPDATE debt_score_rounds SET sum=?, hash=? WHERE rid=?", (json.dumps(summ, ensure_ascii=False), h, rid))
            _log(con, rid, "edit", user, data={"before": old, "after": new, "fine_before": base.get("fine"), "fine_after": r["fine"],
                                                "fine_auto": r["fine_auto"]}, cid=cid)
        return r


def close(rid, user, seen_hash=None):
    with _lock:
        rnd = _round(rid)
        if rnd["status"] == "closed":
            raise HTTPException(409, _closed_text(rnd))
        if rnd["trial"]:
            raise HTTPException(409, "Đợt tính thử (trước đợt chính thức đầu tiên) không chốt")
        if work.now().date().isoformat() <= rnd["grace_end"]:
            raise HTTPException(409, f"Chưa hết ân hạn (tới hết ngày {_dmy(rnd['grace_end'])}) — chưa chốt được")
        if seen_hash and seen_hash != rnd["hash"]:
            raise HTTPException(409, "Số của đợt vừa được tính lại (có đồng bộ / sửa mới) — tải lại để xem số mới rồi hãy chốt")
        now = work._iso(work.now())
        summ = json.loads(rnd["sum"] or "{}")
        with db.cursor() as con:
            con.execute("BEGIN IMMEDIATE")
            cur = con.execute("UPDATE debt_score_rounds SET status='closed', closed_at=?, closed_by=?, closed_by_name=? WHERE rid=? AND status='draft'",
                              (now, user.get("username"), user.get("display_name"), rid))
            if not cur.rowcount:
                raise HTTPException(409, "Đợt đã được chốt")
            _log(con, rid, "close", user, data={"rows": summ.get("rows"), "fine": summ.get("fine"), "n": summ.get("n"), "hash": rnd["hash"]})
        return {"ok": True, "rid": rid, "closed_at": now}


def reopen(rid, user, reason):
    reason = " ".join(str(reason or "").split())[:500]
    if len(reason) < 3:
        raise HTTPException(400, "Mở lại đợt đã chốt cần ghi lý do")
    with _lock:
        rnd = _round(rid)
        if rnd["status"] != "closed":
            raise HTTPException(409, "Đợt chưa chốt")
        snap = {"round": {k: rnd[k] for k in ("rid", "closed_at", "closed_by_name", "hash", "sum", "cfg", "computed_at", "sync_at")},
                "rows": _rows_of(rid)}
        with db.cursor() as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("""UPDATE debt_score_rounds SET status='draft', closed_at=NULL, closed_by=NULL, closed_by_name=NULL,
                           reopen_n=COALESCE(reopen_n,0)+1 WHERE rid=?""", (rid,))
            _log(con, rid, "reopen", user, reason, snap)
    try:
        res = compute(rid, user)                      # tính lại theo số mới, giữ phần sửa tay
    except (Closed, ValueError):
        res = {}
    return {"ok": True, "rid": rid, "changed": bool(res.get("changed"))}


# ---------------------------------------------------------------------------
# Hạn nợ chấm phạt (debt_terms.pen_days + limit_amount): nhập file đăng ký / dán từ Excel, sửa từng khách — có nhật ký
# ---------------------------------------------------------------------------
def log_terms(con, changes, src, user):
    """changes: [(id khách, cột, cũ, mới)] → debt_terms_log."""
    now = work._iso(work.now())
    con.executemany("INSERT INTO debt_terms_log(customer_id,field,old,new,src,by_user,by_name,at) VALUES(?,?,?,?,?,?,?,?)",
                    [(cid, f, o, n, src, (user or {}).get("username"), (user or {}).get("display_name"), now) for cid, f, o, n in changes
                     if o != n])


def _header_map(cells):
    """Vị trí cột theo tiêu đề file công ty: Mã kh | Tên khách hàng | Người phụ trách | NGÀY NỢ SẾP DUYỆT | GIỚI HẠN TIỀN ĐƯỢC NỢ."""
    m = {}
    for i, v in enumerate(cells):
        f = _fold(v)
        if not f:
            continue
        if "code" not in m and re.match(r"^ma\s*(kh|khach)", f):
            m["code"] = i
        elif "name" not in m and f.startswith("ten"):
            m["name"] = i
        elif "owner" not in m and ("phu trach" in f or f.startswith("nguoi") or f == "sale"):
            m["owner"] = i
        elif "days" not in m and "ngay" in f:
            m["days"] = i
        elif "limit" not in m and ("gioi han" in f or "han muc" in f or "tien" in f):
            m["limit"] = i
    return m if "code" in m and ("days" in m or "limit" in m) else None


def _table_rows(data=None, text=None):
    """Bảng (danh sách dòng ô) từ file .xlsx (base64) hoặc chữ dán từ Excel → (dòng, cột, nguồn)."""
    if data:
        try:
            raw = base64.b64decode(data, validate=True)
        except Exception:
            raise HTTPException(400, "File tải lên không hợp lệ")
        if len(raw) > MAX_XLSX:
            raise HTTPException(400, "File lớn hơn 5 MB")
        from openpyxl import load_workbook
        try:
            wb = load_workbook(BytesIO(raw), read_only=True, data_only=True)
        except Exception:
            raise HTTPException(400, "File không phải Excel (.xlsx)")
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(max_col=30, values_only=True)]
            for i, r in enumerate(rows[:15]):
                hm = _header_map(r)
                if hm:
                    return rows[i + 1:], hm, "file", i + 2
        raise HTTPException(400, "Không thấy dòng tiêu đề (Mã kh · NGÀY NỢ SẾP DUYỆT · GIỚI HẠN TIỀN ĐƯỢC NỢ) trong file")
    lines = [ln for ln in str(text or "").replace("\r", "").split("\n")]
    rows = [re.split(r"\t|\||;", ln) for ln in lines]
    for i, r in enumerate(rows[:5]):
        hm = _header_map(r)
        if hm:
            return rows[i + 1:], hm, "paste", i + 2
    width = max((len([x for x in r]) for r in rows if any(str(x).strip() for x in r)), default=0)
    if width >= 5:
        return rows, {"code": 0, "name": 1, "owner": 2, "days": 3, "limit": 4}, "paste", 1
    if width >= 2:
        return rows, {"code": 0, "days": 1, "limit": 2}, "paste", 1
    raise HTTPException(400, "Dán các dòng có cột Mã kh · số ngày được nợ · hạn mức (copy từ file đăng ký hạn nợ)")


def parse_terms(data=None, text=None, unit=1000):
    """Đọc file / bảng dán → [{line, code, name, owner, days, limit, err}] (chưa ghi gì)."""
    rows, hm, src, first = _table_rows(data, text)
    out = []

    def cell(r, k):
        i = hm.get(k)
        if i is None or i >= len(r):
            return None
        v = r[i]
        return v.strip() if isinstance(v, str) else v
    for n, r in enumerate(rows):
        code = cell(r, "code")
        code = str(code).strip().upper() if code not in (None, "") else ""
        if isinstance(cell(r, "code"), float) and code.endswith(".0"):
            code = code[:-2]
        if not code:
            continue
        x = {"line": first + n, "code": code, "name": str(cell(r, "name") or "")[:120], "owner": str(cell(r, "owner") or "")[:60],
             "days": None, "limit": None, "err": ""}
        dv, lv = cell(r, "days"), cell(r, "limit")
        try:
            x["days"] = parse_days(dv)
        except ValueError:
            x["err"] = f"Số ngày “{dv}” không đọc được (cần 3 / 7 / 15 / 30 hoặc N3 / N7 / N15 / NT)"
        try:
            x["limit"] = parse_money(lv, unit)
        except ValueError:
            x["err"] = (x["err"] + " · " if x["err"] else "") + f"Hạn mức “{lv}” không đọc được (vd 50000, 50TR, 1T2)"
        out.append(x)
    return out, src


_PREFIX = re.compile(r"^(nvkd|nv|sales?|kd)\s+")


def _same_txt(a, b, alias=None):
    """Chữ trong file có khớp chữ trên CRM không: bỏ dấu, hoa thường, bỏ tiền tố NVKD / Sale…; một bên chứa bên kia cũng là khớp; tên gọi
    ở Cài đặt (sale_aliases) trỏ đúng sale cũng là khớp. File để trống → không có gì để đối chiếu (khớp)."""
    fa, fb = _fold(a), _fold(b)
    if not fa:
        return True
    if alias and fa in alias and _fold(alias[fa]) == fb:
        return True
    fa, fb = _PREFIX.sub("", fa), _PREFIX.sub("", fb)
    if not fb:
        return False
    return fa == fb or (min(len(fa), len(fb)) >= 3 and (fa in fb or fb in fa))


def terms_diff(parsed):
    """So với hạn đang có → {new / changed / same (dòng sẽ ghi / giống), missing, errors…}. KHỚP THEO MÃ KH: tên khách và sale phụ trách lấy
    từ CRM (sale hiệu lực hiện tại); tên / "Người phụ trách" ghi trong file không dùng — chỉ trả về (file_name / file_owner) khi lệch với CRM
    để kế toán đối chiếu."""
    codes = {(r["code"] or "").strip().upper(): r for r in db.rows(
        f"SELECT c.id, c.code, c.name, {reports.sale_expr()} sale FROM customers c WHERE COALESCE(c.code,'')<>''")}
    terms = {r["customer_id"]: r for r in db.rows("SELECT customer_id, pen_days, limit_amount FROM debt_terms")}
    alias = {_fold(r["alias"]): r["sale_name"] for r in db.rows("SELECT alias, sale_name FROM sale_aliases") if r["alias"] and r["sale_name"]}
    seen, res = {}, {"new": [], "changed": [], "same": [], "missing": [], "missing_names": {}, "errors": [], "empty": [], "dup": [], "big": [],
                     "small": [], "no_days": [], "no_limit": [], "owner_diff": [], "n_name_diff": 0}
    for x in parsed:
        if x["code"] in seen:
            res["dup"].append(x["code"])
        seen[x["code"]] = x                            # mã lặp: dòng sau cùng thắng
    for code, x in seen.items():
        c = codes.get(code)
        if x["err"]:
            res["errors"].append({"line": x["line"], "code": code, "msg": x["err"], "name": c["name"] if c else ""})
            continue
        if not c:
            res["missing"].append(code)
            if x["name"]:
                res["missing_names"][code] = x["name"]     # mã không có trên CRM: tên trong file giúp tìm lại khách (gõ sai mã…)
            continue
        if x["days"] is None and x["limit"] is None:
            res["empty"].append(code)
            continue
        t = terms.get(c["id"]) or {}
        od, ol = t.get("pen_days"), t.get("limit_amount")
        nd = x["days"] if x["days"] is not None else od
        nl = x["limit"] if x["limit"] is not None else ol
        sale = (c["sale"] or "").strip() or UNASSIGNED
        fname = "" if _same_txt(x["name"], c["name"]) else x["name"]
        fown = "" if _same_txt(x["owner"], "" if sale == UNASSIGNED else sale, alias) else x["owner"]
        item = {"customer_id": c["id"], "code": c["code"], "name": c["name"], "sale": sale, "file_name": fname, "file_owner": fown,
                "line": x["line"], "old_days": od, "new_days": nd, "old_limit": ol, "new_limit": nl}
        res["n_name_diff"] += 1 if fname else 0
        if fown:
            res["owner_diff"].append({"code": c["code"], "name": c["name"], "sale": sale, "file_owner": fown})
        if nl and nl > BIG_LIMIT:
            res["big"].append(code)
        if nl and 0 < nl < SMALL_LIMIT:
            res["small"].append(code)
        if nd is None:                                 # sau khi lưu vẫn chưa có số ngày → tính 0 ngày (danh sách kiểm)
            res["no_days"].append(code)
        if not nl:
            res["no_limit"].append(code)
        if od is None and not ol:
            res["new"].append(item)
        elif od != nd or (ol or 0) != (nl or 0):
            res["changed"].append(item)
        else:
            res["same"].append(item)
    return res


def _terms_payload(b):
    unit = b.get("unit", 1000)
    try:
        unit = int(unit)
    except (TypeError, ValueError):
        unit = 1000
    if unit not in (1, 1000):
        raise HTTPException(400, "Đơn vị hạn mức chỉ nhận đồng hoặc nghìn đồng")
    if not b.get("data") and not str(b.get("text") or "").strip():
        raise HTTPException(400, "Chọn file đăng ký hạn nợ (.xlsx) hoặc dán bảng từ Excel")
    parsed, src = parse_terms(b.get("data"), b.get("text"), unit)
    if not parsed:
        raise HTTPException(400, "Không có dòng nào có mã khách")
    return parsed, src, unit


def _preview_out(res, parsed, unit):
    cut = lambda L: L[:400]                           # noqa: E731
    miss = res["missing"][:200]
    return {"lines": len(parsed), "unit": unit, "n_new": len(res["new"]), "n_changed": len(res["changed"]), "n_same": len(res["same"]),
            "n_missing": len(res["missing"]), "n_errors": len(res["errors"]), "n_empty": len(res["empty"]),
            "new": cut(res["new"]), "changed": cut(res["changed"]), "missing": miss,
            "missing_names": {k: res["missing_names"][k] for k in miss if k in res["missing_names"]}, "errors": res["errors"][:100],
            "empty": res["empty"][:100], "dup": sorted(set(res["dup"]))[:100], "big": res["big"][:50], "small": res["small"][:100],
            "no_days": res["no_days"][:200], "no_limit": res["no_limit"][:200],
            "n_owner_diff": len(res["owner_diff"]), "owner_diff": res["owner_diff"][:300], "n_name_diff": res["n_name_diff"]}


def save_terms(res, src, user):
    now = work._iso(work.now())
    items = res["new"] + res["changed"]
    with db.cursor() as con:
        changes = []
        for x in items:
            con.execute("""INSERT INTO debt_terms(customer_id,pen_days,limit_amount,updated,updated_by) VALUES(?,?,?,?,?)
                           ON CONFLICT(customer_id) DO UPDATE SET pen_days=excluded.pen_days, limit_amount=excluded.limit_amount,
                           updated=excluded.updated, updated_by=excluded.updated_by""",
                        (x["customer_id"], x["new_days"], x["new_limit"], now, user.get("display_name")))
            changes += [(x["customer_id"], "pen_days", x["old_days"], x["new_days"]), (x["customer_id"], "limit_amount", x["old_limit"], x["new_limit"])]
        log_terms(con, changes, src, user)
    return len(items)


REG_KINDS = {"no_days": "Chưa có số ngày được nợ", "no_limit": "Chưa có hạn mức", "small": "Hạn mức dưới 1 triệu (kiểm tra đơn vị)"}


def terms_view(user, sale=None, q="", kind=""):
    """Bảng "Hạn nợ đã đăng ký" (mục con của tab Chấm công nợ): khách có số ngày được nợ chấm phạt (pen_days) hoặc hạn mức tiền. Mã KH, tên
    khách và sale phụ trách lấy từ CRM (sale hiệu lực hiện tại — không dùng tên / người phụ trách ghi trong file đăng ký); cập nhật lúc / bởi
    = lần đổi số ngày / hạn mức gần nhất trong nhật ký (chưa có nhật ký thì lần ghi gần nhất của dòng). Theo phạm vi người xem: sale chỉ
    thấy khách của mình, trưởng nhóm cả team, kế toán / BGĐ / quản trị tất cả. q = tìm theo mã / tên (không phân biệt dấu), kind = no_days |
    no_limit | small. Số đếm (total, stats) tính trên cả phạm vi, trước khi tìm / lọc."""
    names, pick = _visible(user, sale)
    team, t_ord, s_ord = _teams()
    last = {r["customer_id"]: r for r in db.rows("""SELECT l.customer_id, l.at, l.by_name FROM debt_terms_log l JOIN (SELECT customer_id,
        MAX(id) id FROM debt_terms_log WHERE field IN ('pen_days','limit_amount') GROUP BY customer_id) m ON m.id=l.id""")}
    fq, kind = _fold(q), (kind if kind in REG_KINDS else "")
    allr, stats = [], {k: 0 for k in REG_KINDS}
    for r in db.rows(f"""SELECT t.customer_id, c.code, c.name, {reports.sale_expr()} sale, COALESCE(c.is_boss,0) is_boss, t.pen_days,
                                t.limit_amount, t.updated, t.updated_by FROM debt_terms t JOIN customers c ON c.id=t.customer_id
                         WHERE t.pen_days IS NOT NULL OR COALESCE(t.limit_amount,0) > 0"""):
        s = (r["sale"] or "").strip() or UNASSIGNED
        if (names is not None and s not in names) or (pick is not None and s not in pick):
            continue
        lim = r["limit_amount"] or 0
        lg = last.get(r["customer_id"]) or {}
        x = {"customer_id": r["customer_id"], "code": r["code"] or "", "name": r["name"] or "", "sale": s, "team": team.get(s) or NO_TEAM,
             "is_boss": int(bool(r["is_boss"])), "pen_days": r["pen_days"], "limit_amount": int(round(lim)) if lim > 0 else None,
             "no_days": int(r["pen_days"] is None), "no_limit": int(lim <= 0), "small": int(0 < lim < SMALL_LIMIT),
             "at": lg.get("at") or r["updated"] or "", "by": lg.get("by_name") or r["updated_by"] or ""}
        for k in stats:
            stats[k] += x[k]
        allr.append(x)
    allr.sort(key=lambda x: (t_ord.get(x["team"], 999), x["team"], s_ord.get(x["sale"], 9999), x["sale"], x["code"]))
    sales = list(dict.fromkeys(x["sale"] for x in allr))
    rows = [x for x in allr if (not kind or x[kind]) and (not fq or fq in _fold(x["code"]) or fq in _fold(x["name"]))]
    return {"rows": rows, "total": len(allr), "stats": stats, "kinds": REG_KINDS, "sales": sales, "can_edit": is_mgr(user),
            "small_limit": SMALL_LIMIT}


# ---------------------------------------------------------------------------
# Xuất Excel
# ---------------------------------------------------------------------------
def export_xlsx(d, user):
    from . import excel
    M = "#,##0"
    st = d["statuses"]
    rows = []
    for r in d["rows"]:
        why = r.get("exempt_label") or ""
        if r.get("exempt_label") and (r.get("edit") or {}).get("exempt_note"):
            why += ": " + r["edit"]["exempt_note"]
        e = r.get("edit") or {}
        notes = [x for x in (r.get("note"), e.get("adjust_note") and "Điều chỉnh: " + e["adjust_note"],
                             e.get("s61_note") and "6.1: " + e["s61_note"], e.get("fine_note") and "Sửa tiền phạt: " + e["fine_note"],
                             e.get("sale_note") and f"Đổi sale ({r['sale_auto']} → {r['sale']}): " + e["sale_note"]) if x]
        warn = []
        if r.get("older"):
            warn.append("nợ có từ trước dữ liệu CRM")
        elif r.get("oldest_days") is not None:
            warn.append(f"HĐ cũ nhất còn nợ {r['oldest_days']} ngày")
        if r.get("cod_hint"):
            warn.append("gợi ý COD: " + r["cod_hint"])
        if r.get("limit_small"):
            warn.append("hạn mức dưới 1 triệu — kiểm tra đơn vị")
        rows.append({"code": r["code"], "name": r["name"], "sale": r["sale"], "team": r["team"], "boss": "Khách sếp" if r.get("is_boss") else "",
                     "last_inv": _dmy(r["last_inv"]) if r.get("last_inv") else ("trước " + _dmy(r.get("hist_start")) if r.get("inv_old") else ""),
                     "debt_mark": r["debt_mark"], "grace_paid": r["grace_paid"], "adjust": r["adjust"] or None, "actual": r["actual"],
                     "pen_days": r["pen_days"] if not r.get("days_missing") else None, "limit": r["limit_amount"] if not r.get("limit_missing") else None,
                     "due": _dmy(r["due_d"]) if r.get("due_d") else "", "late": r["late_days"], "over": r["over_amount"],
                     "tier": r.get("tier_label") or "", "fine": r["fine"], "fine_auto": r["fine_auto"],
                     "status": st.get(r["status"], r["status"]) + (f" — {why}" if why else "") + (" · sửa tay" if r.get("manual") else ""),
                     "note": " · ".join(notes), "warn": " · ".join(warn)})
    cols = [("code", "Mã KH"), ("name", "Tên KH"), ("sale", "Sale"), ("team", "Team"), ("boss", "Khách sếp"), ("last_inv", "Ngày HĐ gần nhất"),
            ("debt_mark", "Nợ tại mốc", M), ("grace_paid", "Thanh toán trong ân hạn", M), ("adjust", "Điều chỉnh", M),
            ("actual", "Nợ thực tế", M), ("pen_days", "Số ngày được nợ"), ("limit", "Hạn mức tiền", M), ("due", "Hạn trả"),
            ("late", "Số ngày quá hạn"), ("over", "Số tiền quá hạn", M), ("tier", "Mức"), ("fine", "Tiền phạt", M),
            ("fine_auto", "Tiền phạt CRM tính", M), ("status", "Trạng thái / lý do", None, {"wrap": True, "width": 34}),
            ("note", "Ghi chú", None, {"wrap": True, "width": 40}), ("warn", "Cảnh báo", None, {"wrap": True, "width": 34})]
    srows = [{"team": g["team"], "sale": g["sale"], "n": g["n"], "fine": g["fine"], "prev": g["prev_fine"], "month": g["month_fine"]} for g in d["sales"]]
    tag = "ĐÃ CHỐT" if d["status"] == "closed" else "THỬ" if d["trial"] else "NHÁP"
    info = [{"k": "Đợt", "v": d["label"] + f" ({tag})"}, {"k": "Mốc", "v": _dmy(d["mark"]) + " 23:59"},
            {"k": "Ân hạn", "v": f"{d['grace_days']} ngày — tới hết {_dmy(d['grace_end'])}"},
            {"k": "Tính lúc", "v": (d.get("computed_at") or "").replace("T", " ")},
            {"k": "Chốt", "v": f"{(d.get('closed_at') or '').replace('T', ' ')} · {d.get('closed_by_name') or ''}" if d["status"] == "closed" else "chưa chốt"},
            {"k": "Tổng tiền phạt", "v": d["total"]["fine"]}, {"k": "Số khách bị phạt", "v": d["total"]["n"]},
            {"k": "Người xuất", "v": f"{user.get('display_name')} · {work._iso(work.now()).replace('T', ' ')}"}]
    sheets = [("Chi tiet", cols, rows),
              ("Theo sale", [("team", "Team"), ("sale", "Sale"), ("n", "Số KH bị phạt"), ("fine", "Tiền phạt", M),
                             ("prev", "Đợt trước", M), ("month", "Tổng tháng (Lần 1 + Lần 2)", M)], srows),
              ("Thong tin", [("k", "Mục"), ("v", "Giá trị", None, {"width": 60})], info)]
    return excel.to_xlsx(sheets), f"cham-cong-no-{d['rid']}-{'chot' if d['status'] == 'closed' else 'thu' if d['trial'] else 'nhap'}.xlsx"


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
async def _body(request):
    try:
        b = await request.json()
    except Exception:
        b = None
    if not isinstance(b, dict):
        raise HTTPException(400, "Dữ liệu không hợp lệ")
    return b


@router.get("")
def score_get(rid: str = None, sale: str = None, user=Depends(current_user)):
    """Một đợt chấm công nợ theo phạm vi người xem (sale chỉ thấy dòng của mình; nháp ghi rõ NHÁP)."""
    if rid:
        _rid(rid)
    return view(user, rid, sale)


@router.post("/compute")
async def score_compute(request: Request, user=Depends(current_user)):
    """Tính đợt ngay / Tính lại (kế toán): đợt chưa có → tạo nháp (đợt trước đợt bắt đầu = tính thử). Chạy cả ở bản thử."""
    _need_mgr(user)
    b = await _body(request)
    rid = _rid(b.get("rid"))
    try:
        r = await run_in_threadpool(compute, rid, user)
    except Closed as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if r.get("busy"):
        raise HTTPException(409, "CRM đang tính đợt khác, thử lại sau ít phút")
    if r.get("created") and rid >= cfg()["start"]:    # đợt chính thức có nháp mới: chuông cho kế toán / quản lý khác (bấm mở đúng đợt)
        request.state.live = {"area": "debts", "text": _new_text(rid), "notify": [u for u in _mgr_users() if u != user.get("username")],
                              "data": {"link": _link(rid)}}
    return {"ok": True, **{k: r[k] for k in ("rid", "created", "changed", "rows")}}


@router.post("/edit")
async def score_edit(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await _body(request)
    rid = _rid(b.get("rid"))
    try:
        cid = int(b.get("customer_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Thiếu khách")
    r = await run_in_threadpool(save_edit, rid, cid, b, user)
    return {"ok": True, "row": r}


@router.post("/close")
async def score_close(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await _body(request)
    return await run_in_threadpool(close, _rid(b.get("rid")), user, b.get("hash"))


@router.post("/reopen")
async def score_reopen(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await _body(request)
    return await run_in_threadpool(reopen, _rid(b.get("rid")), user, b.get("reason"))


@router.get("/log")
def score_log(rid: str, user=Depends(current_user)):
    _need_mgr(user)
    rid = _rid(rid)
    rows = db.rows("""SELECT l.id, l.customer_id, l.action, l.by_name, l.at, l.note, l.data, c.code, c.name FROM debt_score_log l
                      LEFT JOIN customers c ON c.id=l.customer_id WHERE l.rid=? ORDER BY l.id DESC LIMIT 300""", (rid,))
    out = []
    for r in rows:
        try:
            d = json.loads(r.pop("data") or "null")
        except ValueError:
            d = None
        if isinstance(d, dict) and "rows" in d and isinstance(d["rows"], list):       # bản đã chốt lưu lúc mở lại: chỉ báo số dòng
            r["snapshot"] = {"rows": len(d["rows"]), "fine": sum((x or {}).get("fine") or 0 for x in d["rows"])}
            d = None
        r["data"] = d
        out.append(r)
    return {"rid": rid, "rows": out}


@router.get("/export")
def score_export(rid: str = None, sale: str = None, user=Depends(current_user)):
    if not can(user, "export"):
        raise HTTPException(403, "Tài khoản chưa được cấp quyền xuất Excel")
    if rid:
        _rid(rid)
    d = view(user, rid, sale)
    if not d["exists"]:
        raise HTTPException(404, f"{d['label']} chưa tính")
    buf, name = export_xlsx(d, user)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename={name}"})


@router.get("/cfg")
def score_cfg_get(user=Depends(current_user)):
    c = cfg()
    team = _teams()[0]
    keep = scope_sales(c)
    names = sorted(set(team) | keep, key=lambda s: (team.get(s) or "~", s))
    return {"cfg": c, "default": DEFAULT, "auto_sales": c["sales"] is None, "can_edit": is_mgr(user),
            "sales": [{"sale": s, "team": team.get(s) or NO_TEAM, "on": s in keep, "default": s in default_sales()} for s in names]}


@router.post("/cfg")
async def score_cfg_post(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await _body(request)
    cur = cfg()
    merged = dict(cur, **{k: b[k] for k in ("grace_days", "tiers", "f62", "f61", "sales", "start") if k in b})
    try:
        c = clean_cfg(merged, strict=True)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if c["start"] != cur["start"] and db.one("SELECT 1 x FROM debt_score_rounds WHERE status='closed' AND rid < ?", (c["start"],)):
        raise HTTPException(409, "Đã có đợt chốt trước đợt bắt đầu mới — mở lại đợt đó trước khi lùi đợt bắt đầu")
    db.set_meta("debt_score_cfg", json.dumps(c, ensure_ascii=False))
    changed = await run_in_threadpool(recompute_drafts, user)
    return {"ok": True, "cfg": c, "recomputed": changed}


@router.get("/terms")
def score_terms_get(sale: str = None, q: str = "", kind: str = "", user=Depends(current_user)):
    """Hạn nợ đã đăng ký (mục con của tab Chấm công nợ) theo phạm vi người xem: mã / tên / sale lấy từ CRM, số ngày được nợ, hạn mức."""
    return terms_view(user, sale, q, kind)


@router.post("/term")
async def score_term(request: Request, user=Depends(current_user)):
    """Hạn chấm phạt của một khách (sửa từng dòng ở Hạn nợ đã đăng ký / cửa sổ chi tiết dòng của đợt, thêm khách theo mã):
    {customer_id | code (Mã KH), pen_days (số / N3 / NT; trống = chưa có), limit (đồng — số hoặc 50TR / 1T2; trống / 0 = không có)}; khoá
    nào không gửi thì giữ số cũ. Tên khách, sale trả về lấy từ CRM."""
    _need_mgr(user)
    b = await _body(request)
    code = str(b.get("code") or "").strip().upper()
    if b.get("customer_id") not in (None, ""):
        try:
            cid = int(b.get("customer_id"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Thiếu khách")
    elif code:
        r = db.one("SELECT id FROM customers WHERE UPPER(TRIM(code))=?", (code,))
        if not r:
            raise HTTPException(404, f"Không thấy mã khách “{code[:30]}” trên CRM")
        cid = r["id"]
    else:
        raise HTTPException(400, "Nhập mã khách")
    cust = db.one(f"SELECT c.id, c.code, c.name, {reports.sale_expr()} sale FROM customers c WHERE c.id=?", (cid,))
    if not cust:
        raise HTTPException(404, "Không tìm thấy khách")
    old = db.one("SELECT * FROM debt_terms WHERE customer_id=?", (cid,)) or {}
    days, lim = old.get("pen_days"), old.get("limit_amount")
    if "pen_days" in b:                              # trống = chưa có số ngày (tính 0 ngày, vào danh sách kiểm)
        try:
            days = parse_days(b.get("pen_days"))
        except ValueError:
            raise HTTPException(400, "Số ngày được nợ: 0–365 hoặc N3 / N7 / N15 / NT")
    if "limit" in b:
        try:
            lim = parse_money(b.get("limit"))
        except ValueError:
            raise HTTPException(400, "Hạn mức chưa đúng (vd 50.000.000, 50TR, 1T2)")
    now = work._iso(work.now())
    with db.cursor() as con:
        if days is None and not lim and old.get("days") is None and not (old.get("note") or "").strip():
            # bỏ đăng ký hết (không còn số ngày chấm phạt, hạn mức, hạn nợ tab Công nợ, ghi chú): xoá dòng — như "Dùng hạn chung" ở tab Công nợ
            con.execute("DELETE FROM debt_terms WHERE customer_id=?", (cid,))
        else:
            con.execute("""INSERT INTO debt_terms(customer_id,pen_days,limit_amount,updated,updated_by) VALUES(?,?,?,?,?)
                           ON CONFLICT(customer_id) DO UPDATE SET pen_days=excluded.pen_days, limit_amount=excluded.limit_amount,
                           updated=excluded.updated, updated_by=excluded.updated_by""", (cid, days, lim or None, now, user.get("display_name")))
        log_terms(con, [(cid, "pen_days", old.get("pen_days"), days), (cid, "limit_amount", old.get("limit_amount"), lim or None)], "tay", user)
    changed = await run_in_threadpool(recompute_drafts, user)
    return {"ok": True, "customer_id": cid, "code": cust["code"] or "", "name": cust["name"] or "", "sale": cust["sale"],
            "pen_days": days, "limit": lim or None, "recomputed": changed}


@router.post("/terms/preview")
async def score_terms_preview(request: Request, user=Depends(current_user)):
    """Xem trước nhập hạn nợ (không ghi): số khách mới / đổi / giống / mã không có / lỗi."""
    _need_mgr(user)
    b = await _body(request)
    parsed, src, unit = await run_in_threadpool(_terms_payload, b)
    res = await run_in_threadpool(terms_diff, parsed)
    return _preview_out(res, parsed, unit)


@router.post("/terms/save")
async def score_terms_save(request: Request, user=Depends(current_user)):
    """Lưu hạn nợ đã xem trước (gửi lại đúng file / bảng dán): ghi pen_days + limit_amount, nhật ký debt_terms_log, tính lại các đợt nháp."""
    _need_mgr(user)
    b = await _body(request)
    parsed, src, unit = await run_in_threadpool(_terms_payload, b)
    res = await run_in_threadpool(terms_diff, parsed)
    n = await run_in_threadpool(save_terms, res, src, user)
    changed = await run_in_threadpool(recompute_drafts, user) if n else []
    return {"ok": True, "saved": n, "recomputed": changed, **_preview_out(res, parsed, unit)}


@router.get("/terms/log")
def score_terms_log(user=Depends(current_user)):
    _need_mgr(user)
    return {"rows": db.rows("""SELECT l.id, l.customer_id, c.code, c.name, l.field, l.old, l.new, l.src, l.by_name, l.at FROM debt_terms_log l
                               LEFT JOIN customers c ON c.id=l.customer_id ORDER BY l.id DESC LIMIT 300""")}
