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
* Nợ lẻ: nợ thực tế > 0 nhưng dưới cfg.min_debt (mặc định 100.000đ — tiền lẻ làm tròn, phí ship còn sót; sheet chấm tay chưa từng chấm khoản
  này) → trạng thái "Nợ lẻ — không tính", phạt 0, vào danh sách kiểm (nên xử lý / xoá trên KiotViet). 0 = chấm mọi khoản nợ.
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
  EXEMPT, "Khác" bắt buộc ghi chú), áp mục 6.1 (+ lý do), sửa tiền phạt (+ lý do), đổi sale chịu phạt (+ lý do), ghi chú, số ngày quá hạn
  tới mốc (late_set + lý do late_note — người dùng chốt 31/12/2026: số nguyên 0–LATE_MAX, 0 = coi như chưa quá hạn, trống = theo CRM; chỉ
  đợt đó, đợt sau CRM lại tự tính). Số ngày sửa tay thay số CRM tính khi xét trạng thái, bậc %, mục 6.2 và công thức; dòng giữ số CRM tính
  (late_auto, cờ late_manual = 1) để so; hạn trả (due_d) vẫn là ngày thật; Miễn / Sửa tiền phạt / 6.1 vẫn đè lên. Sửa được từ cửa sổ khách của
  Xem trước kể cả khi đợt CHƯA có bản nháp (chỉ ghi debt_score_edits theo rid — đợt nháp tạo sau tự áp). Số sửa tay giữ tới khi chốt, kể cả
  khi khách trả HĐ cũ / mua HĐ mới: phần sửa lưu căn cứ lúc sửa (late_base — số CRM tính, HĐ cũ nhất còn nợ, nợ), căn cứ đổi thì dòng có
  late_stale = 1 và vào mục kiểm (cảnh báo) để kế toán kiểm lại (giữ số = Lưu lại, theo CRM = xoá số). Dòng vẫn giữ tiền phạt CRM tính
  (fine_auto) để so. KiotViet không có cờ COD dùng được → COD chỉ qua miễn tay; dòng có ghi chú hoá đơn chứa cod / ship được gợi ý.
* Vòng đời: đợt tự tạo NHÁP khi ngày Việt Nam > mốc + ân hạn (sáng hôm sau ngày hết ân hạn, sau một lượt đồng bộ KiotViet — tick() chạy
  sau mỗi lượt đồng bộ thành công, đợt lỡ thì làm bù, tối đa MAX_CATCHUP đợt / lượt, luôn gồm đợt mới nhất); vòng nền tính lại AUTO_DRAFTS
  đợt nháp chính thức mới nhất sau mỗi lượt đồng bộ (giữ phần sửa tay; nhả khoá giữa các đợt). Kế toán (quyền quản lý dữ liệu): Tính lại,
  Chốt (khoá; bản chụp từng dòng gồm cả số ngày / hạn mức đang dùng — chỉ chốt được khi số của đợt đã tính từ một lượt đồng bộ sau ngày hết
  ân hạn, không đang đồng bộ, và kế toán xác nhận đã nhập đủ phiếu thu tới hết ân hạn: phiếu thu hay được lập LÙI NGÀY vài ngày sau),
  Mở lại (bắt buộc lý do; bản đã chốt lưu vào nhật ký). Bản thử (config.TEST_MODE) không tự chạy — nút "Tính đợt ngay" vẫn chạy được.
  Tính hết (chỉ đọc, một giao dịch đọc — db.snapshot) rồi mới mở một giao dịch ghi ngắn; số không đổi thì không ghi; tính lại làm đổi tiền
  phạt thì nhật ký ghi khách nào đổi. Ghi xong live.emit("debts"); đợt mới có nháp → chuông cho người có quyền quản lý dữ liệu (bản thử không
  đẩy ra điện thoại — push.send tự chặn).
* Sale tại mốc ghi lại ở lần tính đầu (debt_score_rounds.sale_keep) và giữ khi tính lại nếu không có lịch sử đổi sale sau mốc — đổi hàng
  loạt (> sync.SALE_LOG_MAX khách) và đổi về "(Chưa gán)" không có trong cust_sale_log. Lịch sử đổi sale chỉ có từ ngày CRM bắt đầu ghi:
  đợt có mốc trước ngày đó tính theo sale hiện tại (danh sách kiểm ghi rõ).
* Tính chính thức từ đợt cfg.start (mặc định Lần 1 tháng 01/2027, mốc 15/01/2027). Đợt trước đó tính thử được (nút, đánh dấu "thử")
  để so — không chốt, không tự tính lại, không vào tổng chính thức.
* Quyền: API dưới /api/debts/score… (trang 'debts'); xem theo phạm vi (sale chỉ thấy dòng của mình — nháp ghi rõ NHÁP, trưởng nhóm thấy
  team, kế toán / BGĐ / quản trị thấy tất cả); ghi / chốt / mở lại / nhập hạn chỉ quyền quản lý dữ liệu; Excel theo phạm vi người xem.
* Hạn nợ đã đăng ký (mục con của tab, GET /api/debts/score/terms): khách có số ngày được nợ chấm phạt hoặc hạn mức — Mã KH, tên khách và
  sale phụ trách LẤY TỪ CRM (file đăng ký khớp theo Mã KH; tên / "Người phụ trách" trong file chỉ hiện ở Xem trước khi lệch, để đối
  chiếu), số ngày, hạn mức, cập nhật lúc / bởi; xem theo phạm vi như trên; kế toán sửa từng dòng / thêm theo mã (POST /term). Hạn mức dưới
  1 triệu bị nhắc kiểm tra đơn vị (nút nhập cũ từng biến "50TR" thành 50đ; file ghi nghìn đồng).
* Xem trước đợt sắp chấm (mục con #debts?tab=cham&v=xem, GET /api/debts/score/preview — người dùng chốt 30/12/2026: ngày xuất chính thức
  vẫn là mốc 15 / cuối tháng, nhưng kế toán báo trước cho sale vài ngày để đòi nợ kịp): đợt có mốc CHƯA tới (đợt sắp chấm của hôm nay), tính
  "nếu chốt tại mốc với nợ như bây giờ" — nợ = nợ HIỆN TẠI (customers.debt sau lượt đồng bộ gần nhất), thanh toán trong ân hạn 0, còn lại
  đúng _build / _finish của đợt thật (HĐ có tiền gần nhất tới nay — HĐ 0đ không làm mới hạn, hạn trả, số ngày quá hạn TÍNH TỚI NGÀY MỐC, bậc %,
  mục 6.2, nợ lẻ, phạm vi sale, (Chưa gán), khách sếp; sửa tay của đợt — kế toán sửa số ngày quá hạn ngay ở Xem trước). Mỗi dòng thêm số
  ngày quá hạn hôm nay (đã sửa tay: số sửa tay − số ngày còn tới mốc), CẦN THU TỐI THIỂU để khỏi bị phạt (đưa nợ về
  ≤ hạn mức, hạn mức 0 thì về dưới min_debt) và hạn chót thu = hết ngày mốc + ân hạn (tiền về tới lúc đó được trừ ở đợt thật). Khách thiếu
  hạn nợ / hạn mức gắn nhãn "chưa đăng ký hạn — nhờ kế toán bổ sung", vào danh sách kiểm của kế toán. Không lưu bản chụp: tính mỗi lần xem
  (bộ nhớ PV_TTL giây, xoá khi đồng bộ / đổi hạn / quy tắc). Từ ngày cfg.pre1 (Lần 1, mặc định 10) / cfg.pre2 (Lần 2, mặc định 25) tới hết
  ngày mốc, vòng nền sau đồng bộ báo chuông cho kế toán MỘT lần mỗi đợt chính thức (debt_score_log action preview_notice; bản thử không
  chạy). Kế toán xem lúc nào cũng được ("Tính lại xem trước"), rồi bấm "Gửi cho sale": chuông cho từng sale có khách dự kiến bị phạt
  (debt_score_log action preview_send, gửi lại được). Sale / trưởng nhóm chỉ mở được trang xem trước của đợt SAU lần gửi đầu, thấy số tính
  lại mới nhất trong phạm vi của mình. Qua mốc mà CÒN ÂN HẠN (mốc < hôm nay ≤ mốc + ân hạn — đúng lúc sale đòi nợ tới hạn chót thu ghi trong
  chuông): trang xem trước của đợt đó vẫn mở (mặc định khi không chọn đợt), tính như đợt thật tới hôm nay — nợ tại mốc (debt_at) trừ tiền đã
  về trong ân hạn tới nay, áp sửa tay nếu kế toán đã tính nháp; cần thu = phần còn thiếu; kế toán vẫn Gửi / Gửi lại được. Hết ân hạn → số ở
  mục Đợt chấm. Chuông xem trước đi qua khu vực live riêng "debtspv" (chỉ người được báo nhận sự kiện — số tiền phạt từng sale không tới
  sale khác). Cần thu tối thiểu làm tròn lên nghìn đồng.
"""
import base64
import hashlib
import json
import logging
import math
import re
import threading
import time
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from fractions import Fraction
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import config, db, live, reports, work            # work.now() gọi qua module (bài kiểm tra vá work.now)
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
MIN_DEBT = 100_000                                # nợ lẻ mặc định (tiền lẻ, phí ship sót): dưới mức này không chấm — kế toán đổi ở ⚙ (0 = chấm hết)
MAX_CATCHUP = 4                                   # mỗi lượt đồng bộ tạo bù tối đa 4 đợt chưa có (luôn gồm đợt mới nhất)
AUTO_DRAFTS = 3                                   # vòng nền chỉ tính lại 3 đợt nháp chính thức mới nhất (đợt cũ hơn: kế toán bấm Tính lại)
LOCK_WAIT = 20                                    # giây chờ lượt tính khác xong khi kế toán sửa / chốt / mở lại (hết giờ → 409 "thử lại")
LATE_MAX = 3650                                   # số ngày quá hạn kế toán sửa tay: 0 (= chưa quá hạn) tới 3650 ngày (10 năm)
# các phần sửa tay một dòng (debt_score_edits.data) — late_set: số ngày quá hạn tới mốc kế toán sửa (0 là số thật, không phải "bỏ sửa")
EDIT_KEYS = ("adjust", "adjust_note", "exempt", "exempt_note", "s61", "s61_note", "fine_set", "fine_note", "sale_set", "sale_note", "note",
             "late_set", "late_note")
KEEP0 = ("fine_set", "late_set")                  # phần sửa mà 0 vẫn là giá trị (không bị bộ lọc "0 = bỏ sửa" xoá)
# phần "số ngày quá hạn" của một lần sửa: số, lý do, căn cứ lúc sửa (late_base — _late_basis; số CRM tính / HĐ cũ nhất còn nợ đổi → late_stale)
LATE_KEYS = ("late_set", "late_note", "late_base")
LATE_STALE_TXT = ("Số ngày quá hạn sửa tay mà căn cứ lúc sửa đã đổi (số CRM tính / HĐ cũ nhất còn nợ khác lúc sửa — vd khách trả HĐ cũ, mua "
                  "HĐ mới): số sửa tay vẫn đang áp — mở từng khách: giữ số thì bấm Lưu, theo CRM thì xoá số rồi Lưu")
DEFAULT = {
    "grace_days": 7,
    "min_debt": MIN_DEBT,                         # nợ thực tế dưới số này = nợ lẻ, không chấm
    # bậc % theo số ngày quá hạn (tới "to" ngày, ascending); quá bậc cuối → mục 6.2
    "tiers": [{"to": 5, "pct": 5}, {"to": 15, "pct": 8}, {"to": 30, "pct": 15}],
    # mục 6.2 (từ 31 ngày): cố định mỗi đợt theo nợ thực tế — "le": tới hết số đó
    "f62": [{"le": 5_000_000, "fine": 200_000}, {"le": 10_000_000, "fine": 500_000}, {"fine": 1_000_000}],
    # mục 6.1 (kế toán áp tay): cố định theo số tiền quá hạn — "lt": dưới số đó, "le": tới hết số đó
    "f61": [{"lt": 200_000_000, "fine": 100_000}, {"le": 500_000_000, "fine": 200_000}, {"fine": 500_000}],
    "sales": None,                                # None = theo Xếp team (trừ team Kế toán / Khác); danh sách = kế toán chọn
    "start": START,
    # Xem trước đợt sắp chấm: từ ngày này của tháng (tới hết ngày mốc) CRM tự lập danh sách xem trước và báo chuông kế toán (một lần / đợt)
    "pre1": 10,                                   # Lần 1 (mốc ngày 15): từ ngày 10
    "pre2": 25,                                   # Lần 2 (mốc cuối tháng): từ ngày 25 (tháng ngắn hơn: tối đa ngày mốc)
}
EXEMPT = (("cod", "Thu COD / ship thu tiền"), ("boss_order", "Đơn do sếp / người khác lên"), ("no_debt", "Không tính công nợ"),
          ("hold", "Hàng chưa giao / giữ kho"), ("live", "Ký gửi live"), ("schedule", "Lịch thanh toán cố định"),
          ("return", "Trả hàng / hoàn hàng / phí ship"), ("unmatched", "Tiền chuyển chưa đối chiếu"), ("promise", "Khách hẹn trả"),
          ("other", "Khác"))
EXEMPT_LABEL = dict(EXEMPT)
# một bộ chữ cho chú giải, bộ lọc, ô trạng thái, cửa sổ chi tiết và Excel (giao diện đọc d.statuses)
STATUS = {"fined": "Bị phạt", "over": "Chưa quá ngày được nợ (vượt hạn mức)", "late": "Quá ngày, còn trong hạn mức",
          "ok": "Chưa đến hạn", "paid": "Đã trả trong ân hạn / hết nợ", "tiny": "Nợ lẻ — không tính", "exempt": "Miễn",
          "unassigned": "Chưa gán sale — chưa tính"}
# phiếu trả hàng không huỷ (KiotViet: 1 đã trả, 2 đã huỷ)
RET_OK = reports.RET_OK
COD_RE = re.compile(r"\b(cod|ship\w*|thu\s*h[ộo])\b", re.I)
_lock = threading.RLock()                          # vòng sau đồng bộ và nút bấm không tính chồng (mỗi lần tính một đợt giữ khoá)
_tick_lock = threading.Lock()                      # hai vòng nền không chạy chồng
_dirty = {"all": False}                            # đổi hạn / quy tắc lúc đang đồng bộ hoặc đang bận: vòng nền sau tính lại mọi nháp (cả thử)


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


def _vnd(v):
    """12345678 → "12.345.678đ"."""
    return f"{int(round(v or 0)):,}".replace(",", ".") + "đ"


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
        if isinstance(x, str) and not x.strip():
            raise ValueError("Nhập số ngày ân hạn (0–60)")
        x = int(str(x).strip()) if isinstance(x, str) else int(x)
        if not 0 <= x <= 60:
            raise ValueError("Ân hạn từ 0 đến 60 ngày")
        return x

    def min_debt(x):
        v = parse_money(x)
        if v is None:
            raise ValueError("Nhập nợ tối thiểu để chấm (0 = chấm mọi khoản nợ)")
        if v > 100_000_000:
            raise ValueError("Nợ tối thiểu để chấm tối đa 100 triệu")
        return int(v)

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

    def pre(lo, hi, name):
        def f(x):
            try:
                v = None if isinstance(x, bool) else float(str(x).strip().replace(",", "."))
            except ValueError:
                v = None
            if v is None or v != v or math.isinf(v) or v != int(v) or not lo <= v <= hi:
                raise ValueError(f"{name}: ngày lập danh sách xem trước là một ngày từ {lo} đến {hi}")
            return int(v)
        return f

    take("grace_days", grace)
    take("min_debt", min_debt)
    take("tiers", tiers)
    take("f62", lambda x: _fine_list(x, ("le", "le"), "Mục 6.2"))
    take("f61", lambda x: _fine_list(x, ("lt", "le"), "Mục 6.1"))
    take("sales", sales)
    take("start", start)
    take("pre1", pre(1, 15, "Lần 1"))
    take("pre2", pre(16, 31, "Lần 2"))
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
def _sale_at(day, cur, keep=None):
    """cur {id: sale hiệu lực hiện tại} → {id: sale lúc 23:59 ngày `day`}: khách đổi sale sau mốc (cust_sale_log) thì lấy sale cũ của lần
    đổi đầu tiên sau mốc; không có lịch sử đổi sau mốc mà đã có sale ghi ở lần tính đầu của đợt (keep) thì giữ sale đó — lượt đổi hàng loạt
    và lượt về "(Chưa gán)" (sale nghỉ) không ghi vào cust_sale_log. Tên đã gộp ở Cài đặt (sale_map) tính theo tên mới, tên đã bỏ → (Chưa gán)."""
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
    for cid, s in (keep or {}).items():
        if cid in out and cid not in seen:
            out[cid] = canon(s)
    return out


def sale_log_from():
    """Ngày đầu có lịch sử đổi sale (cust_sale_log) — đợt có mốc trước ngày này không lùi được sale (tính theo sale hiện tại)."""
    r = db.one("SELECT MIN(substr(replace(at,'T',' '),1,10)) d FROM cust_sale_log")
    return (r or {}).get("d") or ""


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


def late_of(day, last_inv, days, hist=None):
    """Số ngày quá hạn chấm phạt tại hết ngày `day` (date) = day − (ngày HĐ có tiền gần nhất `last_inv` + `days` ngày được nợ); ≤ 0 = chưa quá
    hạn. Không có hoá đơn nào trong dữ liệu CRM: số tối thiểu tính từ ngày đầu lịch sử `hist` (reports.history_start()); không biết → None.
    Dùng chung cho đợt chấm (_build) và KPI Công nợ từ kpi_score.DEBT_RULE_FROM (kpi_score.debt_count)."""
    if last_inv:
        return (day - (date.fromisoformat(last_inv) + timedelta(days=days or 0))).days
    if hist and hist <= day.isoformat():
        return (day - date.fromisoformat(hist)).days - (days or 0)
    return None


def _build(rid, c, keep=None, only=None, bal=None, grace=True):
    """Số gốc của từng khách trong đợt (chỉ đọc, chưa áp sửa tay): nợ tại mốc, thanh toán trong ân hạn, hạn, ngày HĐ gần nhất, quá hạn…
    → (dòng, thông tin đợt — sale_at = sale tại mốc của mọi khách đang nợ). only = chỉ một khách (đổi hạn một khách).
    Xem trước đợt sắp chấm (preview_data): bal = nợ HIỆN TẠI {id khách: nợ} thay cho nợ tại mốc, grace=False = thanh toán trong ân hạn 0
    (chưa tới mốc) — còn lại (HĐ gần nhất, hạn trả, số ngày quá hạn tới mốc, phạm vi sale…) dùng đúng cách tính của đợt thật."""
    ym, part = parse_rid(rid)
    mk = mark_of(ym, part)
    ge = mk + timedelta(days=c["grace_days"])
    day, a, b = mk.isoformat(), (mk + timedelta(days=1)).isoformat(), (ge + timedelta(days=1)).isoformat()
    bal = reports.debt_at(day) if bal is None else bal
    owing = {cid: v for cid, v in bal.items() if v > 0.5 and (only is None or cid == only)}
    info = {"mark": day, "grace_end": ge.isoformat(), "excluded": {}, "sale_at": {}}
    if not owing:
        return [], info
    cust = {}
    ids = sorted(owing)
    for i in range(0, len(ids), 500):
        part_ids = ids[i:i + 500]
        for r in db.rows(f"""SELECT c.id, c.code, c.name, {reports.sale_expr()} sale, COALESCE(c.is_boss,0) is_boss FROM customers c
                             WHERE c.id IN ({','.join('?' * len(part_ids))})""", tuple(part_ids)):
            cust[r["id"]] = r
    sale = _sale_at(day, {cid: (r["sale"] or "").strip() or UNASSIGNED for cid, r in cust.items()}, keep)
    info["sale_at"] = {cid: sale.get(cid, UNASSIGNED) for cid in ids if cid in cust}
    inscope = scope_sales(c)
    rows_ids = []
    for cid in ids:
        s = sale.get(cid, UNASSIGNED)
        if s == UNASSIGNED or s in inscope:
            rows_ids.append(cid)
        else:
            info["excluded"][s] = info["excluded"].get(s, 0) + 1
    if not rows_ids:
        return [], info
    pay, ret, ret_cancel = {}, {}, {}
    if grace:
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
        inv_old = not last_inv
        due = date.fromisoformat(last_inv) + timedelta(days=pen or 0) if last_inv else None
        late = late_of(mk, last_inv, pen, hist)       # không có hoá đơn nào trong dữ liệu CRM: quá hạn tối thiểu tính từ ngày đầu lịch sử
        gp, gr = max(0, int(round(pay.get(cid, 0)))), max(0, int(round(ret.get(cid, 0))))
        out.append({"customer_id": cid, "code": cu["code"] or "", "name": cu["name"] or "", "is_boss": int(bool(cu["is_boss"])),
                    "sale_auto": sale.get(cid, UNASSIGNED), "debt_mark": debt, "grace_pay": gp, "grace_ret": gr, "grace_paid": gp + gr,
                    "pen_days": pen if pen is not None else 0, "days_missing": int(pen is None),
                    "limit_amount": int(round(lim)) if lim > 0 else 0, "limit_missing": int(not lim or lim <= 0),
                    "limit_small": int(0 < lim < SMALL_LIMIT), "limit_big": int(lim > BIG_LIMIT),
                    "last_inv": last_inv, "inv_old": int(inv_old), "hist_start": (hist or None) if inv_old else None,
                    "due_d": due.isoformat() if due else None, "late_days": late,
                    "oldest_d": oldest, "oldest_days": (mk - date.fromisoformat(oldest)).days if oldest else None, "older": int(left > 0.5),
                    "cod_hint": cod, "ret_cancel": int(ret_cancel.get(cid, 0))})
    return out, info


def _finish(b, e, c, teams):
    """Áp sửa tay `e` lên số gốc `b` → dòng cuối: nợ thực tế, số tiền quá hạn, mức, tiền phạt, trạng thái. `b` là số gốc của _build hoặc một
    dòng đã tính (sửa tay một dòng, xem trước) — dòng có kế toán sửa số ngày quá hạn thì số CRM tính nằm ở late_auto. Kế toán sửa số ngày quá
    hạn (late_set, kể cả 0) → số đó dùng để xét trạng thái / bậc % / mục 6.2 / công thức; dòng ghi late_auto (số CRM tính) + cờ late_manual = 1,
    fine_late_crm (tiền phạt nếu theo số CRM tính), late_stale (phần sửa có căn cứ late_base: 1 = số CRM tính / HĐ cũ nhất còn nợ đã khác lúc
    sửa) — chỉ khi có sửa: dòng không sửa giữ nguyên như trước, cùng dấu số."""
    e = {k: v for k, v in (e or {}).items() if v not in (None, "", 0, False) or k in KEEP0 and v is not None}
    r = {k: b[k] for k in ("customer_id", "code", "name", "is_boss", "sale_auto", "debt_mark", "grace_pay", "grace_ret", "grace_paid",
                           "pen_days", "days_missing", "limit_amount", "limit_missing", "limit_small", "limit_big", "last_inv", "inv_old",
                           "hist_start", "due_d", "late_days", "oldest_d", "oldest_days", "older", "cod_hint", "ret_cancel") if k in b}
    sale = (e.get("sale_set") or "").strip() or b["sale_auto"]
    adj = int(e.get("adjust") or 0)
    actual = b["debt_mark"] - b["grace_paid"] - adj
    over = max(0, actual - (b["limit_amount"] or 0)) if actual > 0 else 0
    late_auto = b["late_auto"] if "late_auto" in b else b["late_days"]
    late = int(e["late_set"]) if "late_set" in e else late_auto
    tier, rate, auto, tier_txt = "", None, 0, ""
    if actual <= 0:
        st = "paid"
    elif actual < (c.get("min_debt") or 0):             # nợ lẻ (tiền lẻ, phí ship sót): không chấm, vào danh sách kiểm
        st = "tiny"
    elif sale == UNASSIGNED:
        st = "unassigned"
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
    r["late_days"] = late                            # số hiệu lực (kế toán sửa hoặc CRM tính)
    if "late_set" in e:
        r["late_auto"], r["late_manual"] = late_auto, 1
        # tiền phạt nếu theo số CRM tính (cửa sổ khách ghi cạnh tiền phạt để so) — giữ các phần sửa khác, chỉ bỏ số ngày sửa tay
        r["fine_late_crm"] = _finish(b, {k: v for k, v in e.items() if k not in LATE_KEYS}, c, teams)["fine"]
        lb = e.get("late_base")
        if isinstance(lb, dict):                     # căn cứ lúc sửa đã đổi (khách trả HĐ cũ, mua HĐ mới, đổi hạn…) → kế toán kiểm lại
            r["late_stale"] = int(lb.get("crm") != late_auto or (lb.get("oldest_d") or None) != (b.get("oldest_d") or None))
    live = st not in ("paid", "tiny", "exempt")      # dòng còn có thể bị phạt: thiếu hạn / khách sếp / gợi ý COD… mới cần xem
    r["review"] = int(st == "unassigned" or bool(e) or live and bool(
        b["is_boss"] or b["days_missing"] or b["limit_missing"] or b.get("limit_small") or b.get("limit_big") or b["cod_hint"] or b["inv_old"]))
    # bị phạt vì chưa đăng ký hạn (0 ngày / hạn mức 0) — kế toán đã sửa số ngày quá hạn thì số ngày không còn do "0 ngày được nợ"
    r["noterm"] = int(st == "fined" and bool(b["limit_missing"] or b["days_missing"] and "late_set" not in e))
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


def _acquire(wait):
    """wait: False = không chờ, True = chờ tới 120 giây, số = chờ bấy nhiêu giây."""
    if wait is False:
        return _lock.acquire(blocking=False)
    return _lock.acquire(timeout=120 if wait is True else float(wait))


@contextmanager
def _locked(what="sửa"):
    """Sửa / chốt / mở lại: chờ lượt tính khác (vòng nền sau đồng bộ) tối đa LOCK_WAIT giây, hết giờ → 409 thay vì treo request."""
    if not _lock.acquire(timeout=LOCK_WAIT):
        raise HTTPException(409, f"CRM đang tính lại đợt chấm công nợ — đợi ít giây rồi {what} lại")
    try:
        yield
    finally:
        _lock.release()


def sync_running():
    """Đang đồng bộ KiotViet (sync.state['running']): đọc giữa chừng có thể lẫn nợ khách mới với hoá đơn / phiếu thu cũ."""
    try:
        from . import sync
        return bool(sync.state.get("running"))
    except Exception:
        return False


def _keep_map(cur):
    try:
        v = json.loads((cur or {}).get("sale_keep") or "{}")
    except ValueError:
        v = {}
    return {int(k): s for k, s in v.items()} if isinstance(v, dict) else {}


def _fine_diff(before, after):
    """Khách đổi tiền phạt giữa hai lần tính (kể cả khách vào / ra khỏi đợt có tiền phạt) → [{customer_id, code, name, before, after}]."""
    out = []
    for cid in sorted(set(before) | set(after)):
        x, y = before.get(cid), after.get(cid)
        fb, fa = (x or {}).get("fine") or 0, (y or {}).get("fine") or 0
        if fb != fa:
            r = y or x
            out.append({"customer_id": cid, "code": r.get("code") or "", "name": r.get("name") or "", "before": fb, "after": fa})
    return out


def compute(rid, user=None, auto=False, sync_at=None, wait=None, only=None, reason=""):
    """Tính (tính lại) đợt `rid`: chưa có thì tạo NHÁP. Đã chốt → Closed; chưa qua mốc → ValueError. auto = vòng nền / tính lại ngầm
    (chỉ ghi nhật ký khi tiền phạt có đổi); wait = chờ lượt khác tính xong (False / True / số giây; mặc định: bấm tay thì chờ, vòng nền thì
    thôi); only = chỉ tính lại dòng của một khách (đổi hạn một khách — đợt chưa có thì bỏ qua); reason = lý do ghi nhật ký.
    Đọc hết trong một giao dịch đọc (db.snapshot) rồi mới mở một giao dịch ghi ngắn; số không đổi thì chỉ ghi lần kiểm tra.
    → {rid, created, changed, rows, sum, diff}."""
    ym, part = parse_rid(rid)
    if work.now().date() <= mark_of(ym, part):
        raise ValueError(f"{label(rid)} chưa qua mốc {_dmy(mark_of(ym, part))}")
    wait = (not auto) if wait is None else wait
    if not _acquire(wait):
        return {"rid": rid, "busy": True}
    try:
        cur = db.one("SELECT * FROM debt_score_rounds WHERE rid=?", (rid,))
        if cur and cur["status"] == "closed":
            raise Closed(_closed_text(cur))
        if only is not None and not cur:
            return {"rid": rid, "created": False, "changed": False, "rows": 0, "sum": {}, "diff": []}
        c = cfg()
        keep = _keep_map(cur)
        with db.snapshot():                           # mọi số của đợt đọc ở cùng một thời điểm
            base, info = _build(rid, c, keep, only)
            teams = _teams()[0]
            edits = _edits(rid)
            old_rows = _rows_of(rid) if cur else []
            sync_at = sync_at or db.get_meta("last_sync") or ""
        new = [_finish(b, edits.get(b["customer_id"]), c, teams) for b in base]
        if only is not None:                          # một khách: các dòng khác giữ nguyên bản đã tính
            rows = sorted([x for x in old_rows if x["customer_id"] != only] + new, key=lambda x: x["customer_id"])
            try:
                info["excluded"] = (json.loads(cur["sum"] or "{}") or {}).get("excluded") or {}
            except ValueError:
                info["excluded"] = {}
        else:
            rows = new
        summ = _summary(rows, info)
        used = {k: c[k] for k in ("grace_days", "min_debt", "tiers", "f62", "f61", "start")}
        used["sales"] = sorted(scope_sales(c))
        h = _hash(rows, used)
        now = work._iso(work.now())
        trial = int(rid < c["start"])
        nk = dict(keep)
        for cid, sl in info["sale_at"].items():      # sale tại mốc: giữ giá trị của lần tính đầu
            nk.setdefault(cid, sl)
        keep_js = json.dumps({str(k): v for k, v in sorted(nk.items())}, ensure_ascii=False)
        diff = _fine_diff({x["customer_id"]: x for x in old_rows}, {x["customer_id"]: x for x in rows}) if cur else []
        with db.cursor() as con:
            con.execute("BEGIN IMMEDIATE")
            old = con.execute("SELECT status, hash FROM debt_score_rounds WHERE rid=?", (rid,)).fetchone()
            if old and old["status"] == "closed":
                raise Closed(_closed_text(dict(con.execute("SELECT * FROM debt_score_rounds WHERE rid=?", (rid,)).fetchone())))
            created, changed = old is None, old is None or old["hash"] != h
            if created:
                con.execute("""INSERT INTO debt_score_rounds(rid,ym,part,mark_d,grace_end,trial,status,cfg,sum,hash,sync_at,computed_at,checked_at,
                               created_at,created_by,sale_keep) VALUES(?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?)""",
                            (rid, ym, part, info["mark"], info["grace_end"], trial, json.dumps(used, ensure_ascii=False),
                             json.dumps(summ, ensure_ascii=False), h, sync_at, now, now, now, (user or {}).get("display_name") or BY, keep_js))
            elif changed:
                con.execute("""UPDATE debt_score_rounds SET mark_d=?, grace_end=?, trial=?, cfg=?, sum=?, hash=?, sync_at=?, computed_at=?, checked_at=?,
                               sale_keep=? WHERE rid=?""", (info["mark"], info["grace_end"], trial, json.dumps(used, ensure_ascii=False),
                                                           json.dumps(summ, ensure_ascii=False), h, sync_at, now, now, keep_js, rid))
            else:
                con.execute("UPDATE debt_score_rounds SET sync_at=?, checked_at=?, trial=?, sale_keep=? WHERE rid=?",
                            (sync_at, now, trial, keep_js, rid))
            if changed:
                con.execute("DELETE FROM debt_score_rows WHERE rid=?", (rid,))
                con.executemany("INSERT INTO debt_score_rows(rid,customer_id,sale,team,status,fine,data) VALUES(?,?,?,?,?,?,?)",
                                [(rid, r["customer_id"], r["sale"], r["team"], r["status"], r["fine"], json.dumps(r, ensure_ascii=False))
                                 for r in rows])
            if created or not auto or (changed and diff):
                _log(con, rid, "create" if created else "recompute", user, reason,
                     data={"rows": summ["rows"], "fine": summ["fine"], "n": summ["n"], "changed": changed, "auto": bool(auto),
                           "n_diff": len(diff), "diff": diff[:60]})
        return {"rid": rid, "created": created, "changed": changed, "rows": len(rows), "sum": summ, "diff": diff}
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


def due_rounds(c=None, today=None):
    """Mọi đợt chính thức (từ cfg.start) đã hết ân hạn tính tới hôm nay, cũ → mới (không giới hạn số đợt)."""
    c = c or cfg()
    today = today or work.now().date()
    out, rid = [], c["start"]
    while True:
        ym, p = parse_rid(rid)
        if today <= mark_of(ym, p) + timedelta(days=c["grace_days"]):
            return out
        out.append(rid)
        rid = next_rid(rid)


def tick(auto=True, sync_at=None):
    """Sau mỗi lượt đồng bộ KiotViet: tạo NHÁP cho đợt chính thức đã hết ân hạn mà chưa có (đợt lỡ thì làm bù — tối đa MAX_CATCHUP đợt
    mỗi lượt, luôn gồm đợt mới nhất; lượt sau làm tiếp), tính lại AUTO_DRAFTS đợt nháp chính thức mới nhất (giữ sửa tay); có đổi hạn / quy
    tắc bị hoãn (_dirty) thì tính lại mọi nháp, cả đợt thử. Mỗi đợt giữ khoá riêng, chờ tối đa 30 giây (không bỏ cả lượt khi kế toán đang
    sửa). Từ ngày báo trước (cfg pre1 / pre2) tới hết ngày mốc: lập danh sách xem trước đợt sắp chấm, chuông cho kế toán một lần mỗi đợt
    (preview_notice). Bản thử không tự chạy. → {created: [rid], changed: [rid], skipped}."""
    if auto and config.TEST_MODE:
        return {"created": [], "changed": [], "skipped": "test"}
    if not _tick_lock.acquire(blocking=False):
        return {"created": [], "changed": [], "skipped": "busy"}
    created, changed = [], []
    try:
        c = cfg()
        have = {r["rid"]: r for r in db.rows("SELECT rid, status, trial FROM debt_score_rounds")}
        missing = [r for r in due_rounds(c) if r not in have]
        new = sorted(set(missing[-1:] + missing[:MAX_CATCHUP - 1]))
        drafts = sorted(r for r, x in have.items() if x["status"] == "draft" and r >= c["start"])
        dirty, _dirty["all"] = _dirty["all"], False
        if dirty:
            drafts = sorted(r for r, x in have.items() if x["status"] == "draft")
        else:
            drafts = drafts[-AUTO_DRAFTS:]
        for rid in new + [r for r in drafts if r not in new]:
            try:
                res = compute(rid, auto=True, sync_at=sync_at, wait=30, reason="Sau đồng bộ KiotViet")
            except Closed:
                continue
            except ValueError:
                continue
            except Exception:
                log.exception("chấm công nợ %s", rid)
                continue
            if res.get("busy"):
                _dirty["all"] = True                  # bận quá lâu: lượt sau tính lại
            elif res.get("created"):
                created.append(rid)
            elif res.get("changed"):
                changed.append(rid)
        try:                                          # ngày 10 / 25: lập danh sách xem trước đợt sắp chấm, chuông cho kế toán (một lần / đợt)
            preview_notice()
        except Exception:
            log.exception("xem trước chấm công nợ")
    finally:
        _tick_lock.release()
    if created or changed:
        log.info("chấm công nợ: tạo nháp %s, tính lại %s", created, changed)
        try:
            from . import backup, live
            backup.save()                             # chỉ máy chủ ổ tạm có DATABASE_URL; VPS / bản thử tự bỏ qua
            off = [r for r in created if r >= c["start"]]
            if off:                                   # một chuông cho kế toán / BGĐ / quản trị — đợt mới nhất (bản thử: push.send không đẩy)
                top = max(off)
                more = f" (làm bù thêm {len(off) - 1} đợt cũ)" if len(off) > 1 else ""
                live.emit("debts", None, BY, _new_text(top) + more, notify=_mgr_users(), data={"link": _link(top)})
            else:
                live.emit("debts")                    # không kèm chữ: không chuông; trang đang mở chỉ hiện nút cập nhật
        except Exception:
            log.exception("debt score notify failed")
    return {"created": created, "changed": changed, "skipped": None}


def _wait_sync(sec=60):
    t = time.monotonic()
    while sync_running() and time.monotonic() - t < sec:
        time.sleep(1)
    return not sync_running()


def recompute_drafts(user=None, reason="", only=None):
    """Sau khi đổi hạn nợ / cài đặt: tính lại mọi đợt nháp (cả đợt thử) để thấy ngay số mới — only = chỉ dòng của một khách. Đang đồng bộ
    KiotViet thì đợi tối đa 60 giây; vẫn đồng bộ / đợt đang bận thì hoãn (_dirty): vòng nền cuối lượt đồng bộ tính lại. Trả các đợt đã đổi."""
    if not _wait_sync():
        _dirty["all"] = True
        return []
    out = []
    for r in db.rows("SELECT rid FROM debt_score_rounds WHERE status='draft' ORDER BY rid"):
        try:
            res = compute(r["rid"], user=user, auto=True, wait=LOCK_WAIT, only=only, reason=reason)
            if res.get("busy"):
                _dirty["all"] = True
            elif res.get("changed"):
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
    """Giờ đồng bộ (sync_at / last_sync) → giờ Việt Nam, dạng ISO đến giây. Chuỗi không múi giờ ĐÃ là giờ VN (sync.py ghi work.now_s());
    không quy đổi theo múi giờ máy chủ (VPS chạy UTC: quy đổi sẽ cộng thêm 7 giờ → coi lượt đồng bộ trước khi hết ân hạn là sau)."""
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(str(s))
    except ValueError:
        return ""
    if d.tzinfo is not None:
        d = d.astimezone(work.VN).replace(tzinfo=None)
    return d.isoformat(timespec="seconds")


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


def sync_ok(rnd):
    """Số của đợt đã tính từ một lượt đồng bộ KiotViet bắt đầu SAU khi hết ân hạn chưa (rnd.sync_at — lượt đồng bộ mà số được tính từ đó;
    không lấy last_sync toàn hệ thống: lượt đồng bộ chạy mà đợt chưa được tính lại thì số vẫn cũ). → (đạt?, giờ VN của lượt đó)."""
    sa = _vn((rnd or {}).get("sync_at"))
    return bool(sa) and sa > f"{rnd['grace_end']}T23:59:59", sa


def _late_pays(rnd, ids):
    """Phiếu thu mang ngày tới hết ân hạn mà CRM thấy SAU khi hết ân hạn (cashflow.seen_at — kế toán hay lập phiếu lùi ngày vài ngày sau)
    của các khách `ids` → {id khách: {n, v, last}}."""
    ge, out = rnd["grace_end"], {}
    ids = list(ids)
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in db.rows(f"""SELECT partner_id cid, COUNT(*) n, SUM(amount) v, MAX(seen_at) last FROM cashflow WHERE status=0
                             AND trans_date < ? AND seen_at > ? AND partner_id IN ({','.join('?' * len(part))}) GROUP BY 1""",
                         (f"{(date.fromisoformat(ge) + timedelta(days=1)).isoformat()}", f"{ge} 23:59:59") + tuple(part)):
            out[r["cid"]] = r
    return out


def _inv_changed(rnd, have, c):
    """Hoá đơn ngày ≤ mốc bị huỷ / sửa SAU mốc (KiotViet sửa HĐ = huỷ HĐ gốc, tạo HDxxx.01 mang ngày sửa): nợ tại mốc tính lùi từ số hiện
    tại mất phần HĐ gốc (đúng nếu HĐ trùng bị huỷ, sai nếu chỉ sửa) và HĐ .01 làm mới Ngày HĐ gần nhất. Chỉ khách trong đợt hoặc của sale
    thuộc diện chấm (khách có thể đã rơi khỏi đợt vì thế) → [{cid, code, total, d, new}]."""
    mk = rnd["mark_d"]
    rows = db.rows(f"""SELECT i.customer_id cid, i.code, i.total, substr(i.purchase_date,1,10) d, {reports.sale_expr()} sale FROM invoices i
                       JOIN customers c ON c.id=i.customer_id WHERE i.status=2 AND COALESCE(i.total,0) > 0 AND i.purchase_date < ?
                       AND replace(COALESCE(i.modified_date,''),'T',' ') > ? ORDER BY i.customer_id, i.purchase_date""",
                   ((date.fromisoformat(mk) + timedelta(days=1)).isoformat(), f"{mk} 23:59:59"))
    keep = scope_sales(c)
    rows = [r for r in rows if r["cid"] in have or (r["sale"] or "").strip() in keep]
    base = sorted({r["code"] for r in rows if r["code"]})
    new = {}
    for i in range(0, len(base), 300):
        part = base[i:i + 300]
        for x in db.rows(f"""SELECT code FROM invoices WHERE status=1 AND instr(code,'.') > 0
                             AND substr(code,1,instr(code,'.')-1) IN ({','.join('?' * len(part))}) ORDER BY code""", tuple(part)):
            new.setdefault(x["code"].split(".")[0], x["code"])
    for r in rows:
        r["new"] = new.get(r["code"] or "", "")
    return rows


def checklist(rnd, rows, today, c=None):
    """Danh sách kiểm trước khi chốt (kế toán / quản lý) — tính trên CẢ ĐỢT (không theo ô lọc sale). Mục đạt (không có khách) chỉ ghi câu
    ngắn (giao diện gom vào "các mục đã đạt")."""
    c = c or cfg()
    items = []
    ge = rnd["grace_end"]
    if today.isoformat() <= ge:
        items.append({"key": "grace", "level": "warn", "n": 0, "ids": [],
                      "label": f"Chưa hết ân hạn (tới hết ngày {_dmy(ge)}): thanh toán trong ân hạn còn thay đổi — chưa chốt được"})
    ok, sa = sync_ok(rnd)
    items.append({"key": "sync", "level": "ok" if ok else "warn", "n": 0, "ids": [],
                  "label": (f"Số của đợt tính từ lượt đồng bộ KiotViet lúc {_dmy(sa)} {sa[11:16]} (sau khi hết ân hạn)" if ok else
                            f"Số của đợt chưa được tính lại sau một lượt đồng bộ KiotViet kể từ khi hết ân hạn ({_dmy(ge)})"
                            + (f" — lần tính gần nhất dùng số đồng bộ lúc {_dmy(sa)} {sa[11:16]}" if sa else "")
                            + ": đợi lượt đồng bộ tới (CRM tự tính lại) hoặc bấm Tính lại — chưa chốt được")})
    have = {r["customer_id"] for r in rows}
    lp = _late_pays(rnd, have) if have else {}
    if lp:
        last = max(x["last"] or "" for x in lp.values())
        fresh = last >= (work.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        items.append({"key": "latepay", "level": "warn" if fresh else "info", "n": len(lp), "ids": sorted(lp),
                      "label": f"Phiếu thu mang ngày tới hết ân hạn được lập / CRM thấy SAU khi hết ân hạn: {sum(x['n'] for x in lp.values())} "
                               f"phiếu · {_vnd(sum(x['v'] or 0 for x in lp.values()))} (gần nhất {_dmy(last)} {last[11:16]})"
                               + (" — phiếu lùi ngày vẫn đang về: đợi kế toán nhập xong rồi chốt" if fresh else
                                  " — đã tính vào số của đợt") + ". Số khách:"})
    else:
        items.append({"key": "latepay", "level": "ok", "n": 0, "ids": [],
                      "label": "Chưa thấy phiếu thu lập lùi ngày (mang ngày tới hết ân hạn, về sau khi hết ân hạn)"})

    def add(key, txt, pred, level="warn", ok_txt=None):
        ids = [r["customer_id"] for r in rows if pred(r)]
        items.append({"key": key, "level": level if ids else "ok", "n": len(ids), "ids": ids, "label": txt if ids else (ok_txt or txt)})
    live_ = lambda r: r["status"] not in ("exempt", "unassigned", "paid", "tiny")          # noqa: E731
    add("days", "Khách chưa có số ngày được nợ (đang tính 0 ngày)", lambda r: r["days_missing"] and live_(r),
        ok_txt="Khách đang nợ đều đã có số ngày được nợ")
    add("limit", "Khách chưa có hạn mức tiền (đang tính hạn mức 0 — cả nợ thực tế bị tính)", lambda r: r["limit_missing"] and live_(r),
        ok_txt="Khách đang nợ đều đã có hạn mức tiền")
    add("small", "Hạn mức dưới 1 triệu — kiểm tra đơn vị (nút nhập cũ từng biến “50TR” thành 50đ; file đăng ký ghi nghìn đồng: 50000 = "
        "50 triệu) — nhập lại file hạn nợ hoặc sửa ở Hạn nợ đã đăng ký", lambda r: r.get("limit_small") and live_(r),
        ok_txt="Không có khách hạn mức dưới 1 triệu")
    add("big", "Hạn mức trên 10 tỷ — kiểm tra đơn vị (file đăng ký ghi nghìn đồng: gõ số đồng vào ô nghìn đồng thì lớn gấp 1.000)",
        lambda r: r.get("limit_big") and r["status"] not in ("paid", "tiny"), ok_txt="Không có khách hạn mức trên 10 tỷ")
    add("unassigned", "Khách (Chưa gán) sale — chưa tính, gán sale chịu phạt ở từng dòng", lambda r: r["status"] == "unassigned",
        ok_txt="Không có khách (Chưa gán) sale")
    ic = _inv_changed(rnd, have, c)
    if ic:
        inr = sorted({x["cid"] for x in ic if x["cid"] in have})
        cids, nm = sorted({x["cid"] for x in ic}), {}   # một khách có thể có nhiều HĐ bị huỷ / sửa: số dấu ? theo số khách, không theo số HĐ
        for i in range(0, len(cids), 500):
            part = cids[i:i + 500]
            nm.update({r["id"]: f"{r['code']} · {r['name']}" for r in db.rows(
                f"SELECT id, code, name FROM customers WHERE id IN ({','.join('?' * len(part))})", tuple(part))})
        items.append({"key": "invedit", "level": "warn", "n": len({x["cid"] for x in ic}), "ids": inr,
                      "names": [f"{nm.get(x['cid'], x['cid'])}: {x['code']} {_vnd(x['total'] or 0)} ngày {_dmy(x['d'])}"
                                + (f" → {x['new']}" if x["new"] else " (huỷ)") for x in ic][:30],
                      "label": "Hoá đơn ngày tới mốc bị huỷ / sửa SAU mốc (KiotViet sửa HĐ = huỷ HĐ gốc, tạo HĐ .01 mang ngày sửa): nợ tại mốc "
                               "thiếu phần HĐ gốc (đúng nếu HĐ trùng bị huỷ) và HĐ .01 làm mới Ngày HĐ gần nhất — kiểm tra, điều chỉnh tay"})
    else:
        items.append({"key": "invedit", "level": "ok", "n": 0, "ids": [], "label": "Không có hoá đơn tới mốc bị huỷ / sửa sau mốc"})
    add("boss", "Khách sếp — kiểm tra hạn mức đã đăng ký", lambda r: r["is_boss"] and r["status"] not in ("paid", "tiny"), "info",
        ok_txt="Không có khách sếp đang nợ")
    add("cod", "Gợi ý COD / ship: ghi chú hoá đơn còn nợ có chữ cod / ship — miễn nếu ship thu tiền",
        lambda r: r["cod_hint"] and r["status"] not in ("exempt", "paid", "tiny"), ok_txt="Không có gợi ý COD / ship")
    add("tiny", f"Nợ lẻ dưới {_vnd(c.get('min_debt') or 0)} — không tính (tiền lẻ, phí ship còn sót: nên xử lý / xoá trên KiotViet)",
        lambda r: r["status"] == "tiny", "info", ok_txt="Không có khoản nợ lẻ")
    add("old", "Nợ không có hoá đơn trong dữ liệu CRM (nợ từ trước khi CRM có lịch sử) — số ngày quá hạn là số tối thiểu",
        lambda r: r["inv_old"], ok_txt="Khách đang nợ đều có hoá đơn trong dữ liệu CRM")
    add("retc", "Có phiếu trả hàng đã huỷ sau mốc — không tính vào nợ (KiotViet không trừ phiếu đã huỷ), chỉ để biết",
        lambda r: r["ret_cancel"], "info", ok_txt="Không có phiếu trả hàng đã huỷ sau mốc")
    add("manual", "Dòng kế toán đã sửa tay (điều chỉnh, miễn, 6.1, sửa tiền phạt, số ngày quá hạn, đổi sale, ghi chú)", lambda r: r["manual"], "info",
        ok_txt="Chưa có dòng sửa tay")
    if any(r.get("late_manual") for r in rows):     # số sửa tay lập lúc căn cứ khác (vd sửa ở Xem trước, sau đó khách trả HĐ cũ)
        add("late_stale", LATE_STALE_TXT, lambda r: r.get("late_stale") and r["status"] not in ("paid", "tiny", "exempt"),
            ok_txt="Số ngày quá hạn kế toán sửa tay: căn cứ lúc sửa chưa đổi")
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
    lf = sale_log_from()
    if not lf or rnd["mark_d"] < lf:
        items.append({"key": "salelog", "level": "info", "n": 0, "ids": [],
                      "label": (f"Lịch sử đổi sale trên CRM chỉ có từ {_dmy(lf)}" if lf else "CRM chưa có lịch sử đổi sale")
                               + ": khách đổi sale trước đó tính theo sale hiện tại (tổng theo team đúng, từng sale có thể lệch) — đổi sale "
                                 "chịu phạt ở từng dòng nếu cần"})
    return items


def noterm_text(r):
    """Dòng bị phạt vì thiếu hạn đăng ký: nói đúng phần thiếu (số ngày / hạn mức / cả hai) — một chữ cho giao diện và Excel. Kế toán đã sửa
    số ngày quá hạn (late_manual) thì số ngày không còn do "0 ngày được nợ" — chỉ còn phần hạn mức."""
    days = r.get("days_missing") and not r.get("late_manual")
    if days and r.get("limit_missing"):
        return "do chưa đăng ký hạn (tính 0 ngày / hạn mức 0)"
    return "do chưa đăng ký số ngày được nợ (tính 0 ngày)" if days else "do chưa có hạn mức (tính hạn mức 0)"


def late_txt(n):
    """Số ngày quá hạn thành chữ ("6 ngày" · "chưa quá hạn" · "–") — dùng cho "CRM tính …" khi kế toán sửa số ngày."""
    return "–" if n is None else f"{n} ngày" if n > 0 else "chưa quá hạn"


def warns(r):
    """Cảnh báo của một dòng [[mã, chữ]] — một nguồn cho ô Cảnh báo trên giao diện, cửa sổ chi tiết và Excel."""
    w = []
    if r.get("inv_old"):
        w.append(["inv_old", "không có HĐ trong dữ liệu CRM"])
    elif r.get("older"):
        w.append(["older", "một phần nợ có từ trước dữ liệu CRM"])
    if r.get("oldest_d") and r["oldest_d"] != r.get("last_inv") and (r.get("oldest_days") or 0) > (r.get("pen_days") or 0):
        w.append(["oldest", f"HĐ cũ nhất còn nợ: {r['oldest_days']} ngày (từ {_dmy(r['oldest_d'])})"])
    if r.get("cod_hint") and r.get("status") != "exempt":
        w.append(["cod", "gợi ý COD: " + r["cod_hint"]])
    if r.get("limit_small"):
        w.append(["small", "hạn mức dưới 1 triệu — kiểm tra đơn vị"])
    if r.get("limit_big"):
        w.append(["big", "hạn mức trên 10 tỷ — kiểm tra đơn vị"])
    if r.get("ret_cancel"):
        w.append(["retc", "có phiếu trả hàng đã huỷ sau mốc (không tính vào nợ)"])
    return w


def after_grace(mk, ge, ids):
    """Tiền khách trả SAU khi hết ân hạn tới nay (phiếu thu sổ quỹ status 0 — trừ phiếu chi trả lại khách — và phiếu trả hàng không huỷ,
    từ ngày ge + 1) của các khách `ids` → {id khách: {pay, ret, total, last, new_inv, new_inv_n, net}} (chỉ khách có tổng > 0). Đợt thật KHÔNG
    tự trừ khoản này (quy tắc ân hạn); kế toán muốn giảm phạt thì nhập vào Điều chỉnh tay (bắt buộc ghi chú) — cửa sổ sửa tay gợi ý số này.
    Tiền trả sau ân hạn có thể là cho hoá đơn MỚI mua sau mốc (không thuộc nợ tại mốc): new_inv = tổng HĐ hoàn thành có ngày sau mốc tới nay,
    net = max(0, total − new_inv) — số gợi ý trừ (giao diện còn giới hạn ở nợ thực tế)."""
    a, ids, out = (date.fromisoformat(ge) + timedelta(days=1)).isoformat(), sorted(set(ids)), {}
    a_inv = (date.fromisoformat(mk) + timedelta(days=1)).isoformat()
    inv = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = ",".join("?" * len(part))
        for r in db.rows(f"""SELECT partner_id cid, SUM(amount) v, MAX(substr(trans_date,1,10)) last FROM cashflow WHERE status=0
                             AND trans_date >= ? AND partner_id IN ({q}) GROUP BY 1""", (a,) + tuple(part)):
            out.setdefault(r["cid"], {"pay": 0, "ret": 0, "last": ""}).update(pay=int(round(r["v"] or 0)), last=r["last"] or "")
        for r in db.rows(f"""SELECT customer_id cid, SUM(total) v, MAX(substr(return_date,1,10)) last FROM returns WHERE {RET_OK}
                             AND return_date >= ? AND customer_id IN ({q}) GROUP BY 1""", (a,) + tuple(part)):
            x = out.setdefault(r["cid"], {"pay": 0, "ret": 0, "last": ""})
            x["ret"], x["last"] = int(round(r["v"] or 0)), max(x["last"], r["last"] or "")
        for r in db.rows(f"""SELECT i.customer_id cid, SUM(i.total) v, COUNT(*) n FROM invoices i WHERE {reports.INV_OK} AND i.total > 0
                             AND i.purchase_date >= ? AND i.customer_id IN ({q}) GROUP BY 1""", (a_inv,) + tuple(part)):
            inv[r["cid"]] = (int(round(r["v"] or 0)), r["n"])
    for cid in list(out):
        x = out[cid]
        x["total"] = x["pay"] + x["ret"]
        if x["total"] <= 0:
            del out[cid]
            continue
        x["new_inv"], x["new_inv_n"] = inv.get(cid, (0, 0))
        x["net"] = max(0, x["total"] - x["new_inv"])
    return out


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
    for r in vis:
        r["warns"] = warns(r)
    if is_mgr(user) and rnd and rnd["status"] == "draft" and vis:   # tiền khách trả SAU ân hạn (CRM không tự trừ): gợi ý cho ô Điều chỉnh
        aft = after_grace(rnd["mark_d"], rnd["grace_end"], [r["customer_id"] for r in vis])
        for r in vis:
            if r["customer_id"] in aft:
                r["after_pay"] = aft[r["customer_id"]]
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
         "fine_noterm": sum(r["fine"] for r in vis if r.get("noterm")), "n_noterm": sum(1 for r in vis if r.get("noterm")),
         "n_unassigned": sum(1 for r in vis if r["status"] == "unassigned"),
         "debt": sum(r["debt_mark"] for r in vis), "actual": sum(max(0, r["actual"]) for r in vis),
         "over": sum(r["over_amount"] for r in vis), "prev_fine": sum(g["fine"] for g in prev.values()) if prnd else None,
         "prev_n": sum(g["n"] for g in prev.values()) if prnd else None}
    T["month_fine"] = T["fine"] + sum(m["fine"] for m in month.values())
    mgr, status = is_mgr(user), rnd["status"] if rnd else None
    why = ""
    if status == "draft":
        why = ("Đợt tính thử không chốt" if trial else f"Chưa hết ân hạn (tới hết ngày {_dmy(ge)})" if today <= ge else
               "" if sync_ok(rnd)[0] else "Số chưa được tính lại sau một lượt đồng bộ KiotViet kể từ khi hết ân hạn — đợi lượt đồng bộ tới "
                                          "(CRM tự tính lại) hoặc bấm Tính lại")
    out = {"rid": rid, "label": label(rid), "ym": ym, "part": part, "mark": mk.isoformat(), "grace_end": ge.isoformat(),
           "grace_days": rc["grace_days"], "auto_from": (ge + timedelta(days=1)).isoformat(), "upcoming": upcoming_rid(today), "trial": trial, "start": c["start"],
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
           "rounds": rounds, "cfg": {k: rc[k] for k in ("grace_days", "min_debt", "tiers", "f62", "f61")}, "reasons": [list(x) for x in EXEMPT],
           "statuses": STATUS, "checklist": None, "scope_sales": None, "sale_log_from": sale_log_from() or None,
           "limits": {"small": SMALL_LIMIT, "big": BIG_LIMIT}}
    if mgr and rnd:
        out["checklist"] = checklist(dict(rnd), mine, today, rc)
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


def _late_val(v):
    """Số ngày quá hạn kế toán gửi lên → số nguyên 0…LATE_MAX; None = để trống (theo CRM). Âm / chữ / số lẻ / quá LATE_MAX → ValueError."""
    if v is None or isinstance(v, str) and not v.strip():
        return None
    if isinstance(v, bool):
        raise ValueError(v)
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, str):
        s = v.strip()
        if not (s.isascii() and s.isdigit()):
            raise ValueError(v)
        v = int(s)
    if not isinstance(v, int) or not 0 <= v <= LATE_MAX:
        raise ValueError(v)
    return v


def _late_basis(b, phase):
    """Căn cứ lúc kế toán sửa số ngày quá hạn (lưu kèm phần sửa — late_base) từ dòng `b` đang thấy: số CRM tính, HĐ cũ nhất còn nợ, HĐ gần
    nhất, nợ còn tính (chưa trừ điều chỉnh tay), pha (before | grace = Xem trước · draft = Đợt chấm), ngày sửa. Sau đó số CRM tính hoặc HĐ cũ
    nhất còn nợ khác lúc sửa (khách trả HĐ cũ, mua HĐ mới, đổi số ngày được nợ…) → dòng late_stale = 1 (_finish), vào mục kiểm."""
    return {"crm": _late_crm(b), "oldest_d": b.get("oldest_d"), "last_inv": b.get("last_inv"),
            "debt": int((b.get("debt_mark") or 0) - (b.get("grace_paid") or 0)), "phase": phase, "d": work.now().date().isoformat()}


def _late_edit(new, b, cur=None):
    """Phần "số ngày quá hạn tới mốc" của một lần sửa tay (late_set + lý do late_note) → ghi vào `new`. Trống = bỏ sửa (theo CRM, bỏ cả căn
    cứ); 0 = coi như chưa quá hạn (vẫn là một phần sửa — bộ lọc "0 = bỏ sửa" không xoá, KEEP0). `cur` = căn cứ hiện tại (_late_basis): ghi vào
    late_base khi số / lý do đổi, khi phần sửa chưa có căn cứ, hoặc khi kế toán xác nhận lại (late_ok — căn cứ đã đổi, vẫn giữ số này); gửi lại
    đúng số và lý do cũ (lưu phần sửa khác ở cùng cửa sổ) thì giữ căn cứ cũ — dấu "căn cứ đã đổi" không tự mất."""
    if "late_set" not in b:
        return
    try:
        v = _late_val(b.get("late_set"))
    except ValueError:
        raise HTTPException(400, f"Số ngày quá hạn: số nguyên từ 0 đến {LATE_MAX} (để trống = theo CRM)")
    note = _txt(b, "late_note")
    if v is not None and not note:
        raise HTTPException(400, "Sửa số ngày quá hạn cần ghi lý do")
    if v is None:
        new["late_set"], new["late_note"], new["late_base"] = None, "", None
        return
    same = new.get("late_set") == v and new.get("late_note") == note and isinstance(new.get("late_base"), dict)
    new["late_set"], new["late_note"] = v, note
    if cur is not None and (not same or b.get("late_ok")):
        new["late_base"] = cur


def _late_drop(rid, cid, user, why):
    """Bỏ số ngày quá hạn sửa tay của khách KHÔNG còn trong đợt / bản xem trước (hết nợ, không thuộc diện chấm): không có dòng để tính lại —
    chỉ xoá phần sửa đó (phần sửa khác giữ nguyên) + nhật ký. Gọi khi đang giữ khoá (_locked). → dòng tối thiểu | None (khách không có số
    ngày sửa tay ở đợt này)."""
    old = {k: v for k, v in (_edits(rid).get(cid) or {}).items() if k not in ("by_name", "at")}
    if "late_set" not in old:
        return None
    new = _clean_edit({k: v for k, v in old.items() if k not in LATE_KEYS})
    now = work._iso(work.now())
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        if new:
            con.execute("UPDATE debt_score_edits SET data=?, by_user=?, by_name=?, at=? WHERE rid=? AND customer_id=?",
                        (json.dumps(new, ensure_ascii=False), user.get("username"), user.get("display_name"), now, rid, cid))
        else:
            con.execute("DELETE FROM debt_score_edits WHERE rid=? AND customer_id=?", (rid, cid))
        _log(con, rid, "edit", user, why, {"before": old, "after": new}, cid=cid)
    _pv_clear({"area": "debts"})
    return {"customer_id": cid, "gone": 1, "late_manual": 0}


def _late_only(b):
    """Lời sửa chỉ gửi phần số ngày quá hạn (late_set / late_note) — không có phần sửa nào khác."""
    return "late_set" in b and not any(k in b for k in EDIT_KEYS if k not in ("late_set", "late_note"))


def _late_clear(b):
    """Lời sửa gửi số ngày quá hạn để trống (= bỏ sửa, theo CRM)."""
    try:
        return _late_val(b.get("late_set")) is None
    except ValueError:
        return False


def _clean_edit(e):
    """Bỏ phần sửa rỗng (None / "" / 0) — trừ KEEP0 (sửa tiền phạt, số ngày quá hạn: 0 vẫn là số sửa)."""
    return {k: v for k, v in e.items() if v not in (None, "", 0) or k in KEEP0 and v is not None}


def _late_crm(r):
    """Số ngày quá hạn CRM tính của một dòng đã áp sửa tay (để ghi nhật ký / so)."""
    return r.get("late_auto") if r.get("late_manual") else r.get("late_days")


def save_edit(rid, cid, b, user):
    """Sửa tay một dòng. Mỗi phần có lý do bắt buộc; trường gửi lên rỗng = bỏ phần sửa đó. Đợt có bản nháp: sửa dòng của nháp (tính lại
    tiền phạt, tổng, dấu số, nhật ký). Đợt CHƯA có bản nháp (cửa sổ khách của Xem trước — trước mốc / đang ân hạn): chỉ sửa được số ngày quá
    hạn (_save_pv_edit) — ghi debt_score_edits theo rid, nháp tạo sau tự áp."""
    if not db.one("SELECT 1 x FROM debt_score_rounds WHERE rid=?", (rid,)):
        r = _save_pv_edit(rid, cid, b, user)
        if r is not None:
            return r
    with _locked("lưu"):                              # (đợt vừa được tính trong lúc chờ: sửa thẳng trên nháp)
        rnd = _round(rid)
        if rnd["status"] == "closed":
            raise HTTPException(409, _closed_text(rnd))
        row = db.one("SELECT data FROM debt_score_rows WHERE rid=? AND customer_id=?", (rid, cid))
        if not row:
            # khách đã rời đợt (hết nợ tại mốc…) mà còn số ngày quá hạn sửa tay (vd sửa ở Xem trước): vẫn bỏ sửa được
            if _late_only(b) and _late_clear(b):
                x = _late_drop(rid, cid, user, "Bỏ sửa số ngày quá hạn — khách không còn trong đợt")
                if x:
                    return x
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
        _late_edit(new, b, _late_basis(base, "draft"))
        new = _clean_edit(new)
        if new == old:                                # gửi lại đúng phần sửa đang có: không ghi, không thêm dòng nhật ký rỗng
            return base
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
            data = {"before": old, "after": new, "fine_before": base.get("fine"), "fine_after": r["fine"], "fine_auto": r["fine_auto"]}
            if old.get("late_set") != new.get("late_set"):
                data["late_auto"] = _late_crm(r)
            _log(con, rid, "edit", user, data=data, cid=cid)
    _pv_clear({"area": "debts"})                      # xem trước của đợt đang ân hạn áp sửa tay của nháp
    return r


def _save_pv_edit(rid, cid, b, user):
    """Kế toán sửa số ngày quá hạn ở cửa sổ khách của Xem trước khi đợt CHƯA có bản nháp: ghi debt_score_edits theo rid (không cần dòng của
    đợt) — xem trước áp ngay (cả trước mốc), Tính đợt / CRM tự tính nháp sau mốc thì tự áp. Chỉ đợt đang mở ở Xem trước (đợt sắp chấm /
    đợt còn ân hạn) và khách có trong bản xem trước; phần sửa khác (điều chỉnh, miễn…) vẫn cần bản nháp. Bản xem trước tính ngoài khoá ghi
    (chỉ đọc), khoá chỉ giữ lúc ghi. Khách đã rời bản xem trước (trả hết nợ…) mà còn số sửa tay: chỉ bỏ sửa được (_late_drop — không để số cũ
    tự áp khi khách nợ lại). Gửi lại đúng phần sửa đang có: không ghi, không thêm nhật ký. → dòng xem trước sau khi sửa | None nếu đợt vừa có
    nháp trong lúc chờ (save_edit sửa trên nháp)."""
    if not _late_only(b):
        raise HTTPException(404, f"{label(rid)} chưa tính")
    c = cfg()
    today = work.now().date()
    phase = pv_phase(rid, today, c)
    if phase == "passed":
        raise HTTPException(409, f"{label(rid)} đã hết ân hạn mà chưa có bản nháp — bấm Tính đợt ngay ở mục Đợt chấm rồi sửa ở đó")
    up = upcoming_rid(today)
    if rid != up and rid not in grace_rids(today, c):
        raise HTTPException(409, f"{label(rid)} chưa mở xem trước — chỉ sửa được đợt sắp chấm ({label(up)}) hoặc đợt còn ân hạn")
    _late_edit({}, b)                                 # kiểm số / lý do trước khi tính
    d = preview_data(rid, c)
    pv = next((x for x in d["rows"] if x["customer_id"] == cid), None)
    if pv is None:
        if _late_clear(b):
            with _locked("lưu"):
                if db.one("SELECT 1 x FROM debt_score_rounds WHERE rid=?", (rid,)):
                    return None
                x = _late_drop(rid, cid, user, "Bỏ sửa số ngày quá hạn ở Xem trước — khách không còn trong bản xem trước")
            if x:
                return x
        raise HTTPException(404, f"Khách không có trong bản xem trước của {label(rid)} (không còn nợ / không thuộc diện chấm)")
    teams = _teams()[0]
    ym, part = parse_rid(rid)
    mk = mark_of(ym, part)
    with _locked("lưu"):
        if db.one("SELECT 1 x FROM debt_score_rounds WHERE rid=?", (rid,)):
            return None
        old = {k: v for k, v in (_edits(rid).get(cid) or {}).items() if k not in ("by_name", "at")}
        new = dict(old)
        _late_edit(new, b, _late_basis(pv, d["phase"]))
        new = _clean_edit(new)
        if new == old:                                # gửi lại đúng phần sửa đang có (vd bỏ sửa khi chưa sửa): không ghi, không thêm nhật ký
            return dict(pv)
        now = work._iso(work.now())
        r = _pv_row(pv, dict(new, by_name=user.get("display_name") or "", at=now) if new else None, c, teams, today, d["phase"], mk)
        with db.cursor() as con:
            con.execute("BEGIN IMMEDIATE")
            if new:
                con.execute("""INSERT INTO debt_score_edits(rid,customer_id,data,by_user,by_name,at) VALUES(?,?,?,?,?,?)
                               ON CONFLICT(rid, customer_id) DO UPDATE SET data=excluded.data, by_user=excluded.by_user,
                               by_name=excluded.by_name, at=excluded.at""",
                            (rid, cid, json.dumps(new, ensure_ascii=False), user.get("username"), user.get("display_name"), now))
            else:
                con.execute("DELETE FROM debt_score_edits WHERE rid=? AND customer_id=?", (rid, cid))
            _log(con, rid, "edit", user, "Sửa ở Xem trước (đợt chưa có bản nháp)",
                 {"before": old, "after": new, "fine_before": pv.get("fine"), "fine_after": r["fine"], "fine_auto": r["fine_auto"],
                  "late_auto": _late_crm(r), "preview": d["phase"]}, cid=cid)
    _pv_clear({"area": "debts"})
    return r


def close(rid, user, seen_hash=None, confirm_pay=False):
    """Chốt đợt: hết ân hạn, số đã tính từ một lượt đồng bộ sau ngày hết ân hạn, không đang đồng bộ, đúng dấu số người chốt đang xem, và kế
    toán xác nhận đã nhập đủ phiếu thu tới hết ân hạn (phiếu thu hay được lập lùi ngày)."""
    if sync_running():
        raise HTTPException(409, "Đang đồng bộ KiotViet — đợi đồng bộ xong (CRM tự tính lại đợt nháp) rồi chốt")
    with _locked("chốt"):
        rnd = _round(rid)
        if rnd["status"] == "closed":
            raise HTTPException(409, _closed_text(rnd))
        if rnd["trial"]:
            raise HTTPException(409, "Đợt tính thử (trước đợt chính thức đầu tiên) không chốt")
        if work.now().date().isoformat() <= rnd["grace_end"]:
            raise HTTPException(409, f"Chưa hết ân hạn (tới hết ngày {_dmy(rnd['grace_end'])}) — chưa chốt được")
        if not sync_ok(rnd)[0]:
            raise HTTPException(409, "Số của đợt chưa được tính lại sau một lượt đồng bộ KiotViet kể từ khi hết ân hạn — đợi lượt đồng bộ tới "
                                     "(CRM tự tính lại) hoặc bấm Tính lại rồi hãy chốt")
        if not confirm_pay:
            raise HTTPException(400, "Xác nhận đã nhập đủ phiếu thu (kể cả phiếu lập lùi ngày) tới hết ân hạn trước khi chốt")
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
    with _locked("mở lại"):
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
        res = compute(rid, user, reason="Mở lại: " + reason) if not sync_running() else {}   # tính lại theo số mới, giữ phần sửa tay
    except (Closed, ValueError):
        res = {}
    if not res:
        _dirty["all"] = True                          # đang đồng bộ: vòng nền cuối lượt đồng bộ tính lại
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


REG_KINDS = {"no_days": "Chưa có số ngày được nợ", "no_limit": "Chưa có hạn mức", "small": "Hạn mức dưới 1 triệu (kiểm tra đơn vị)",
             "big": "Hạn mức trên 10 tỷ (kiểm tra đơn vị)", "unreg": "Đang nợ ở đợt gần nhất, chưa đăng ký"}


def terms_view(user, sale=None, q="", kind=""):
    """Bảng "Hạn nợ đã đăng ký" (mục con của tab Chấm công nợ): khách có số ngày được nợ chấm phạt (pen_days) hoặc hạn mức tiền. Mã KH, tên
    khách và sale phụ trách lấy từ CRM (sale hiệu lực hiện tại — không dùng tên / người phụ trách ghi trong file đăng ký); cập nhật lúc / bởi
    = lần đổi số ngày / hạn mức gần nhất trong nhật ký (chưa có nhật ký thì lần ghi gần nhất của dòng). Theo phạm vi người xem: sale chỉ
    thấy khách của mình, trưởng nhóm cả team, kế toán / BGĐ / quản trị tất cả. q = tìm theo mã / tên (không phân biệt dấu), kind = no_days |
    no_limit | small | big | unreg. Số đếm (total, stats) tính trên cả phạm vi, trước khi tìm / lọc. kind = unreg: khách đang nợ ở đợt gần
    nhất đã tính mà chưa đăng ký số ngày / hạn mức nào (không nằm trong bảng — đúng nhóm cần nhập; dòng có nút Thêm); total không gồm nhóm này.
    Khác danh sách kiểm của đợt: danh sách kiểm chỉ đếm khách còn có thể bị phạt ở đợt đó, bảng này đếm theo hạn đang đăng ký."""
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
             "no_days": int(r["pen_days"] is None), "no_limit": int(lim <= 0), "small": int(0 < lim < SMALL_LIMIT), "big": int(lim > BIG_LIMIT),
             "unreg": 0, "at": lg.get("at") or r["updated"] or "", "by": lg.get("by_name") or r["updated_by"] or ""}
        for k in stats:
            stats[k] += x[k]
        allr.append(x)
    reg = {x["customer_id"] for x in allr}
    lr = db.one("SELECT rid FROM debt_score_rounds ORDER BY rid DESC LIMIT 1")
    unreg = []
    if lr:                                            # khách đang nợ ở đợt gần nhất mà chưa đăng ký gì (theo sale hiện tại trên CRM)
        cand = [r for r in _rows_of(lr["rid"]) if r["customer_id"] not in reg and r.get("days_missing") and r.get("limit_missing")
                and r["status"] not in ("paid", "tiny")]
        cur = {}
        ids = sorted({r["customer_id"] for r in cand})
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            cur.update((r["id"], r) for r in db.rows(f"""SELECT c.id, {reports.sale_expr()} sale, COALESCE(c.is_boss,0) is_boss FROM customers c
                                                        WHERE c.id IN ({','.join('?' * len(part))})""", tuple(part)))
        seen = set()
        for r in cand:
            cid = r["customer_id"]
            if cid in seen:
                continue
            seen.add(cid)
            s = ((cur.get(cid) or {}).get("sale") or "").strip() or UNASSIGNED
            if (names is not None and s not in names) or (pick is not None and s not in pick):
                continue
            unreg.append({"customer_id": cid, "code": r.get("code") or "", "name": r.get("name") or "", "sale": s,
                          "team": team.get(s) or NO_TEAM, "is_boss": int(bool((cur.get(cid) or {}).get("is_boss"))), "pen_days": None,
                          "limit_amount": None, "no_days": 1, "no_limit": 1, "small": 0, "big": 0, "unreg": 1, "at": "", "by": "",
                          "debt": r.get("actual"), "fine": r.get("fine") or 0, "round": label(lr["rid"])})
    stats["unreg"] = len(unreg)
    srt = lambda x: (t_ord.get(x["team"], 999), x["team"], s_ord.get(x["sale"], 9999), x["sale"], x["code"])   # noqa: E731
    allr.sort(key=srt)
    unreg.sort(key=srt)
    sales = list(dict.fromkeys(x["sale"] for x in allr + unreg))
    src = unreg if kind == "unreg" else allr
    rows = [x for x in src if (not kind or x[kind]) and (not fq or fq in _fold(x["code"]) or fq in _fold(x["name"]))]
    return {"rows": rows, "total": len(allr), "stats": stats, "kinds": REG_KINDS, "sales": sales, "can_edit": is_mgr(user),
            "small_limit": SMALL_LIMIT, "big_limit": BIG_LIMIT, "unreg_round": label(lr["rid"]) if lr else None}


# ---------------------------------------------------------------------------
# Xem trước đợt sắp chấm (mục con #debts?tab=cham&v=xem, GET /api/debts/score/preview): "nếu chốt tại mốc với nợ như bây giờ"
# ---------------------------------------------------------------------------
PV_TTL = 60                                       # giây giữ bản tính xem trước trong bộ nhớ (nhiều sale cùng mở sau khi nhận chuông)
_PV = {}                                          # rid → (lúc tính, khoá, dữ liệu) — không lưu vào DB: mỗi lần xem là số mới nhất
_PV_GEN = [0]                                     # thế hệ bộ nhớ: tăng mỗi lần xoá — bản tính bắt đầu TRƯỚC lần xoá thì không ghi vào bộ nhớ
PV_PRIVATE = "debtspv"                            # khu vực live riêng cho chuông xem trước: chỉ người được báo nhận sự kiện (live.AREA_WHO)


def _pv_clear(ev):
    if (ev or {}).get("area") in ("kiot", "settings", "customers", "debts"):
        _PV_GEN[0] += 1
        _PV.clear()                               # đồng bộ xong, đổi hạn / quy tắc / Xếp team / sale của khách / sửa tay: lần xem sau tính lại


live.on_emit(_pv_clear)


def upcoming_rid(today=None):
    """Đợt sắp chấm của hôm nay (giờ Việt Nam): đợt đầu tiên có mốc chưa qua — tới hết ngày 15 là Lần 1, sau đó là Lần 2 (mốc cuối tháng)."""
    today = today or work.now().date()
    return f"{today:%Y-%m}-{1 if today.day <= 15 else 2}"


def pv_phase(rid, today=None, c=None):
    """Giai đoạn của đợt với xem trước: "before" = chưa tới mốc (nếu chốt tại mốc với nợ như bây giờ), "grace" = đã qua mốc, còn trong ân hạn
    (nợ tại mốc trừ tiền đã về trong ân hạn tới nay — sale vẫn đòi nợ tới hạn chót thu), "passed" = hết ân hạn (số ở mục Đợt chấm)."""
    c = c or cfg()
    today = today or work.now().date()
    ym, p = parse_rid(rid)
    mk = mark_of(ym, p)
    return "before" if today <= mk else "grace" if today <= mk + timedelta(days=c["grace_days"]) else "passed"


def grace_rids(today=None, c=None):
    """Các đợt đã qua mốc nhưng còn trong ân hạn hôm nay, mới → cũ (ân hạn mặc định 7 ngày: nhiều nhất một đợt)."""
    c = c or cfg()
    today = today or work.now().date()
    out, rid = [], prev_rid(upcoming_rid(today))
    for _ in range(6):                            # ân hạn tối đa 60 ngày ≈ 4 đợt
        if pv_phase(rid, today, c) != "grace":
            break
        out.append(rid)
        rid = prev_rid(rid)
    return out


def notice_from(rid, c=None):
    """Ngày CRM tự lập danh sách xem trước của đợt (cfg pre1 / pre2; tháng ngắn hơn: tối đa ngày mốc)."""
    c = c or cfg()
    ym, p = parse_rid(rid)
    mk = mark_of(ym, p)
    return date(mk.year, mk.month, min(c["pre1"] if p == 1 else c["pre2"], mk.day))


def _plink(rid):
    return f"#debts?tab=cham&v=xem&rid={rid}"


def need_of(r, c):
    """Cần thu tối thiểu để khỏi bị phạt (dòng dự kiến bị phạt) → (số tiền, cách): đưa nợ về ≤ hạn mức ("limit" — hết số tiền quá hạn) hoặc về
    dưới ngưỡng nợ lẻ min_debt ("tiny") — lấy số nhỏ hơn; hạn mức 0 và min_debt 0 → trả hết ("all"). Làm tròn LÊN tới nghìn đồng (vẫn đủ để
    khỏi phạt, sale khỏi thấy số lẻ 1 đồng), không quá nợ. Dòng không bị phạt → (0, "")."""
    if r.get("status") != "fined" or (r.get("fine") or 0) <= 0:
        return 0, ""
    actual, lim, md = int(r["actual"]), int(r.get("limit_amount") or 0), int(c.get("min_debt") or 0)
    n, kind = actual - lim, "limit" if lim > 0 else "all"
    if md > 0 and actual - md + 1 < n:
        n, kind = actual - md + 1, "tiny"
    n = max(0, n)
    return min(actual, -(-n // 1000) * 1000), kind


def need_min(r, c):
    return need_of(r, c)[0]


def late_now(r, today):
    """Số ngày quá hạn tính tới HÔM NAY (đợt thật / xem trước đều tính tới mốc) — ≤ 0 là hôm nay chưa quá hạn."""
    if r.get("due_d"):
        return (today - date.fromisoformat(r["due_d"])).days
    if r.get("inv_old") and r.get("hist_start"):
        return (today - date.fromisoformat(r["hist_start"])).days - (r.get("pen_days") or 0)
    return None


def _pv_row(b, e, c, teams, today, phase, mk):
    """Một dòng xem trước: _finish (áp sửa tay `e`) + late_now (chỉ "before": số ngày quá hạn HÔM NAY — kế toán đã sửa số ngày quá hạn tới
    mốc thì = số sửa tay − số ngày còn tới mốc), need / need_kind (cần thu tối thiểu), noreg, cảnh báo (HĐ cũ nhất: "tính tới mốc")."""
    r = _finish(b, e, c, teams)
    if phase != "before":
        r["late_now"] = None
    elif r.get("late_manual"):
        r["late_now"] = r["late_days"] - (mk - today).days
    else:
        r["late_now"] = late_now(r, today)
    r["need"], r["need_kind"] = need_of(r, c)
    r["noreg"] = int(bool(r["days_missing"] or r["limit_missing"]))
    r["warns"] = [[k, f"{t} — tính tới mốc {_dmy(mk)[:5]}" if k == "oldest" else t] for k, t in warns(r)]
    return r


def _pv_compute(rid, c, phase=None):
    """Tính xem trước (chỉ đọc, một giao dịch đọc), dùng đúng _build / _finish của đợt thật (HĐ có tiền gần nhất, hạn trả, số ngày quá hạn
    TỚI NGÀY MỐC, bậc %, mục 6.2, nợ lẻ, phạm vi sale, (Chưa gán), khách sếp) và áp sửa tay của đợt (debt_score_edits theo rid):
    - chưa tới mốc ("before"): nợ = nợ hiện tại (customers.debt sau lượt đồng bộ gần nhất), thanh toán trong ân hạn 0; sửa tay trước mốc chỉ
      có số ngày quá hạn kế toán sửa ở Xem trước (phần sửa khác cần bản nháp — chỉ có sau mốc);
    - đã qua mốc, còn ân hạn ("grace"): nợ tại mốc (debt_at) trừ tiền đã về trong ân hạn TỚI NAY, sửa tay của đợt (cả phần sửa ở nháp), sale
      tại mốc giữ như nháp — đúng số đợt thật sẽ ra nếu không còn tiền về thêm; need = phần còn thiếu tới hạn chót thu.
    Thêm late_now (chỉ "before"), need / need_kind (cần thu tối thiểu), noreg (_pv_row)."""
    today = work.now().date()
    phase = phase or pv_phase(rid, today, c)
    ym, part = parse_rid(rid)
    mk = mark_of(ym, part)
    with db.snapshot():
        if phase == "grace":
            rnd = db.one("SELECT sale_keep FROM debt_score_rounds WHERE rid=?", (rid,))
            base, info = _build(rid, c, _keep_map(dict(rnd) if rnd else None))
        else:
            bal = {r["id"]: r["debt"] or 0 for r in db.rows("SELECT id, COALESCE(debt,0) debt FROM customers")}
            base, info = _build(rid, c, bal=bal, grace=False)
        edits = _edits(rid)
        teams = _teams()[0]
        sync_at = db.get_meta("last_sync") or ""
    rows = [_pv_row(b, edits.get(b["customer_id"]), c, teams, today, phase, mk) for b in base]
    return {"rows": rows, "excluded": info["excluded"], "sync_at": _vn(sync_at), "computed_at": work._iso(work.now()), "phase": phase}


def preview_data(rid, c=None, fresh=False):
    """Bản tính xem trước của đợt `rid` (dùng chung cho mọi người xem — lọc phạm vi ở preview_view). Giữ PV_TTL giây trong bộ nhớ; đồng bộ /
    đổi hạn / quy tắc / Xếp team / sửa tay xoá bộ nhớ (_pv_clear); fresh = tính lại ngay (nút "Tính lại xem trước", gửi cho sale, chuông
    ngày 10 / 25). Lần xoá xảy ra trong lúc đang tính (thế hệ đổi) thì bản vừa tính không ghi vào bộ nhớ — lần xem sau tính lại."""
    c = c or cfg()
    phase = pv_phase(rid, None, c)
    key = (work.now().date().isoformat(), phase, json.dumps(c, sort_keys=True, ensure_ascii=False), db.get_meta("last_sync") or "")
    hit = _PV.get(rid)
    if not fresh and hit and hit[1] == key and time.monotonic() - hit[0] < PV_TTL:
        return hit[2]
    gen = _PV_GEN[0]
    d = _pv_compute(rid, c, phase)
    if gen == _PV_GEN[0]:
        _PV[rid] = (time.monotonic(), key, d)
    return d


def _pv_sends(rid):
    """Các lần kế toán gửi danh sách xem trước cho sale (debt_score_log action preview_send), mới → cũ."""
    out = []
    for r in db.rows("SELECT by_name, at, note, data FROM debt_score_log WHERE rid=? AND action='preview_send' ORDER BY id DESC", (rid,)):
        try:
            x = json.loads(r["data"] or "{}") or {}
        except ValueError:
            x = {}
        out.append({"at": r["at"], "by_name": r["by_name"], "n_sales": x.get("n_sales") or 0, "n": x.get("n") or 0, "fine": x.get("fine") or 0,
                    "need": x.get("need") or 0, "no_account": x.get("no_account") or []})
    return out


def _pv_notice(rid):
    r = db.one("SELECT at, note FROM debt_score_log WHERE rid=? AND action='preview_notice' ORDER BY id DESC LIMIT 1", (rid,))
    return dict(r) if r else None


def sale_accounts():
    """{tên sale: [{username, name}]} — tài khoản CRM đang mở có tên sale (nhận chuông "Gửi cho sale"). Ghép theo ĐÚNG tên sale của tài khoản
    (không qua sale_map) — cùng cách lọc phạm vi xem (main_auth.team_names): ai nhận chuông thì mở trang là thấy đúng khách đó."""
    out = {}
    for r in db.rows("""SELECT username, display_name, TRIM(sale_name) s FROM crm_users WHERE COALESCE(active,1)=1 AND COALESCE(TRIM(sale_name),'')<>''
                        ORDER BY username"""):
        out.setdefault(r["s"], []).append({"username": r["username"], "name": r["display_name"] or r["username"]})
    return out


def _old_accounts(acc):
    """Tài khoản còn đứng tên sale CŨ đã gộp sang tên khác (Cài đặt gộp tên sale — lượt đồng bộ sau mới đổi tên tài khoản) → {tên mới: [tên cũ]}:
    không gửi chuông (mở trang không thấy khách của tên mới), chỉ ghi ở danh sách kiểm."""
    out = {}
    for old, new in reports.merged_sales().items():
        if acc.get(old):
            out.setdefault(new, []).append(old)
    return out


PV_CHECKS = (("noreg", "Khách đang nợ chưa đăng ký hạn (số ngày được nợ / hạn mức) — đang tính 0 ngày / hạn mức 0: bổ sung ở Hạn nợ đã đăng ký trước mốc"),
             ("unassigned", "Khách (Chưa gán) sale — chưa tính, gán sale trên KiotViet / CRM trước mốc"),
             ("limit_odd", "Hạn mức dưới 1 triệu / trên 10 tỷ — kiểm tra đơn vị"),
             ("boss", "Khách sếp dự kiến bị phạt — kiểm tra hạn mức đã đăng ký"))


def _pv_checks(rows, sales_g, acc, gone=None):
    """Danh sách kiểm của kế toán trước khi gửi cho sale (trên cả bản xem trước, không theo ô lọc). Mục "chưa đăng ký hạn" đếm mọi khách còn
    nợ (trừ đã trả / nợ lẻ) — n_fined: trong đó bao nhiêu khách dự kiến bị phạt (= số ở ô Dự kiến phạt). Có số ngày quá hạn sửa tay: mục
    late_stale (căn cứ lúc sửa đã đổi — cảnh báo); gone = khách có số sửa tay của đợt nhưng không còn trong bản xem trước (mục late_gone, nút
    Bỏ sửa — khách nợ lại trước mốc thì số cũ tự áp)."""
    live_ = lambda r: r["status"] not in ("paid", "tiny")                                    # noqa: E731
    pred = {"noreg": lambda r: r["noreg"] and live_(r), "unassigned": lambda r: r["status"] == "unassigned",
            "limit_odd": lambda r: (r.get("limit_small") or r.get("limit_big")) and live_(r), "boss": lambda r: r["is_boss"] and r["fine"] > 0}
    out = []
    for k, lab in PV_CHECKS:
        ids = [r["customer_id"] for r in rows if pred[k](r)]
        x = {"key": k, "label": lab, "n": len(ids), "ids": ids, "level": ("warn" if k != "boss" else "info") if ids else "ok"}
        if k == "noreg":
            x["n_fined"] = sum(1 for r in rows if pred[k](r) and r["fine"] > 0)
            if x["n_fined"]:
                x["sub"] = f"trong đó {x['n_fined']} khách dự kiến bị phạt"
        out.append(x)
    if any(r.get("late_manual") for r in rows):
        ids = [r["customer_id"] for r in rows if r.get("late_stale") and r["status"] not in ("paid", "tiny", "exempt")]
        out.append({"key": "late_stale", "level": "warn" if ids else "ok", "n": len(ids), "ids": ids,
                    "label": LATE_STALE_TXT if ids else "Số ngày quá hạn kế toán sửa tay: căn cứ lúc sửa chưa đổi"})
    if gone:
        out.append({"key": "late_gone", "level": "info", "n": len(gone), "ids": [], "gone": gone,
                    "label": "Khách có số ngày quá hạn sửa tay nhưng không còn trong bản xem trước (đã trả hết / không thuộc diện chấm) — phần "
                             "sửa còn giữ: khách nợ lại trước mốc thì số cũ tự áp. Không cần nữa thì bấm Bỏ sửa:"})
    old = _old_accounts(acc)
    noacc = sorted(s for s, g in sales_g.items() if g["n"] and s != UNASSIGNED and not acc.get(s))
    out.append({"key": "noacc", "level": "warn" if noacc else "ok", "n": len(noacc), "ids": [],
                "names": [s + (f" (tài khoản còn đứng tên cũ đã gộp: {', '.join(old[s])} — đợi lượt đồng bộ đổi tên)" if old.get(s) else "")
                          for s in noacc],
                "label": "Sale có khách dự kiến bị phạt nhưng chưa có tài khoản CRM (không nhận được chuông — báo trực tiếp):" if noacc else
                         "Sale có khách dự kiến bị phạt đều có tài khoản CRM"})
    return out


def _pv_choices(today, c, mgr):
    """Các đợt mở được ở trang xem trước hôm nay: đợt còn trong ân hạn (cũ → mới) + đợt sắp chấm. sent = kế toán đã gửi cho sale."""
    out = []
    for x in reversed(grace_rids(today, c)):
        out.append({"rid": x, "label": label(x), "phase": "grace", "sent": bool(_pv_sends(x)), "trial": x < c["start"]})
    up = upcoming_rid(today)
    out.append({"rid": up, "label": label(up), "phase": "before", "sent": bool(_pv_sends(up)), "trial": up < c["start"]})
    for x in out:
        ym, p = parse_rid(x["rid"])
        mk = mark_of(ym, p)
        x["mark"], x["grace_end"] = mk.isoformat(), (mk + timedelta(days=c["grace_days"])).isoformat()
    return out if mgr else [x for x in out if x["phase"] == "before" or x["sent"]]


# ghi chú / lý do nội bộ của kế toán trong phần sửa tay — Xem trước của sale / trưởng nhóm không nhận (giao diện, Excel, trợ lý ảo đều không có)
PV_HIDE = ("adjust_note", "exempt_note", "s61_note", "fine_note", "sale_note", "note", "late_note", "late_base", "by_name", "at")


def _pv_hide(r):
    """Dòng xem trước (bản sao) gửi cho sale / trưởng nhóm: bỏ ghi chú / lý do / người sửa của kế toán — như cửa sổ khách chỉ hiện cho kế toán;
    giữ số đã sửa (điều chỉnh, số ngày quá hạn…) để thấy dấu ✎ và số CRM tính. Không đổi bản trong bộ nhớ xem trước (edit là dict mới)."""
    e = {k: v for k, v in (r.get("edit") or {}).items() if k not in PV_HIDE}
    r["edit"], r["note"] = e or None, ""
    return r


def _pv_gone(rid, rows):
    """Khách có số ngày quá hạn sửa tay của đợt `rid` nhưng không còn trong bản xem trước (trả hết nợ, không thuộc diện chấm…) →
    [{customer_id, code, name, late_set, by_name, at}] (tối đa 50) cho mục kiểm late_gone của kế toán."""
    have = {r["customer_id"] for r in rows}
    ed = {cid: e for cid, e in _edits(rid).items() if "late_set" in e and cid not in have}
    if not ed:
        return []
    ids = sorted(ed)[:50]
    nm = {r["id"]: r for r in db.rows(f"SELECT id, code, name FROM customers WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))}
    return [{"customer_id": cid, "code": (nm.get(cid) or {}).get("code") or "", "name": (nm.get(cid) or {}).get("name") or str(cid),
             "late_set": ed[cid].get("late_set"), "by_name": ed[cid].get("by_name") or "", "at": ed[cid].get("at") or ""} for cid in ids]


def preview_view(user, rid=None, sale=None, fresh=False):
    """Trang xem trước theo phạm vi người xem. Đợt chưa tới mốc: "nếu chốt tại mốc với nợ như bây giờ"; đợt đã qua mốc mà còn ân hạn: nợ tại
    mốc trừ tiền đã về trong ân hạn tới nay (sale vẫn đòi nợ tới hạn chót thu); hết ân hạn → passed (số ở mục Đợt chấm). rid trống: đợt còn
    trong ân hạn (sale / trưởng nhóm: đợt kế toán đã gửi), không có thì đợt sắp chấm. Kế toán / quản lý dữ liệu: luôn xem được. Sale / trưởng
    nhóm: chỉ sau khi kế toán đã bấm Gửi cho sale (trước đó locked), thấy số TÍNH LẠI MỚI NHẤT của khách trong phạm vi (sale: của mình,
    trưởng nhóm: team), không kèm ghi chú / lý do sửa tay của kế toán (_pv_hide — lý do sửa hiện ở Đợt chấm như các sửa tay khác). Chỉ đọc."""
    c = cfg()
    today = work.now().date()
    up = upcoming_rid(today)
    mgr = is_mgr(user)
    choices = _pv_choices(today, c, mgr)
    if not rid:
        rid = next((x["rid"] for x in choices if x["phase"] == "grace"), up)
    ym, part = parse_rid(rid)
    mk = mark_of(ym, part)
    ge = mk + timedelta(days=c["grace_days"])
    phase = pv_phase(rid, today, c)
    sends = _pv_sends(rid)
    sent = sends[0] if sends else None
    out = {"rid": rid, "label": label(rid), "mark": mk.isoformat(), "grace_end": ge.isoformat(), "grace_days": c["grace_days"],
           "today": today.isoformat(), "upcoming": up, "upcoming_label": label(up), "phase": phase, "reached": today > mk,
           "grace": phase == "grace", "passed": phase == "passed", "trial": rid < c["start"], "choices": choices,
           "start_label": label(c["start"]), "notice_from": notice_from(rid, c).isoformat(), "pre": {"1": c["pre1"], "2": c["pre2"]},
           "can_edit": mgr, "can_send": mgr and phase != "passed" and rid >= c["start"], "can_export": can(user, "export"),
           "sent": ({k: sent[k] for k in ("at", "by_name")} if sent and not mgr else sent), "sends": sends if mgr else [],
           "notice": _pv_notice(rid) if mgr else None, "locked": False, "rows": [], "sales": [], "teams": [], "checks": None,
           "total": {"fine": 0, "n": 0, "rows": 0, "need": 0, "debt": 0, "actual": 0, "grace_paid": 0, "n_noreg": 0, "fine_noreg": 0,
                     "n_unassigned": 0},
           "statuses": STATUS, "min_debt": c["min_debt"], "computed_at": None, "sync_at": None, "reasons": [list(x) for x in EXEMPT],
           "limits": {"small": SMALL_LIMIT, "big": BIG_LIMIT},
           # quy tắc đang dùng: cửa sổ khách tính trước bậc % / tiền phạt khi kế toán gõ số ngày quá hạn (Lưu thì máy chủ tính lại)
           "cfg": {k: c[k] for k in ("grace_days", "min_debt", "tiers", "f62", "f61")}}
    if phase == "passed":
        return out
    if not mgr and not sent:
        out["locked"] = True
        return out
    d = preview_data(rid, c, fresh)
    names, pick = _visible(user, sale)
    team, t_ord, s_ord = _teams()
    mine = [r for r in d["rows"] if names is None or r["sale"] in names]
    vis = [dict(r) if mgr else _pv_hide(dict(r)) for r in mine if pick is None or r["sale"] in pick]
    vis.sort(key=lambda r: (t_ord.get(r["team"], 999), r["team"], s_ord.get(r["sale"], 9999), r["sale"], -r["fine"], -r["debt_mark"]))
    acc = sale_accounts() if mgr else {}
    G = {}
    for r in vis:
        g = G.setdefault(r["sale"], {"sale": r["sale"], "team": r["team"], "n": 0, "fine": 0, "need": 0, "rows": 0, "noreg": 0})
        g["rows"] += 1
        g["fine"] += r["fine"]
        g["need"] += r["need"]
        g["n"] += 1 if r["fine"] > 0 else 0
        g["noreg"] += 1 if r["noreg"] and r["fine"] > 0 else 0
    S = sorted(G.values(), key=lambda g: (t_ord.get(g["team"], 999), g["team"], s_ord.get(g["sale"], 9999), g["sale"]))
    if mgr:
        for g in S:
            g["users"] = acc.get(g["sale"], [])
    T = {}
    for g in S:
        t = T.setdefault(g["team"], {"team": g["team"], "n": 0, "fine": 0, "need": 0, "rows": 0})
        for k in ("n", "fine", "need", "rows"):
            t[k] += g[k]
    out.update(rows=vis, sales=S, teams=list(T.values()), computed_at=d["computed_at"], sync_at=d["sync_at"],
               total={"fine": sum(r["fine"] for r in vis), "n": sum(1 for r in vis if r["fine"] > 0), "rows": len(vis),
                      "need": sum(r["need"] for r in vis), "debt": sum(r["debt_mark"] for r in vis),
                      "actual": sum(max(0, r["actual"]) for r in vis), "grace_paid": sum(r["grace_paid"] for r in vis),
                      "n_noreg": sum(1 for r in vis if r["noreg"] and r["fine"] > 0), "fine_noreg": sum(r["fine"] for r in vis if r.get("noterm")),
                      "n_unassigned": sum(1 for r in vis if r["status"] == "unassigned")})
    if mgr:
        allg = {}
        for r in mine:
            allg.setdefault(r["sale"], {"n": 0})["n"] += 1 if r["fine"] > 0 else 0
        out["checks"] = _pv_checks(mine, allg, acc, _pv_gone(rid, d["rows"]))
        if d["excluded"]:
            out["checks"].append({"key": "scope", "level": "info", "n": sum(d["excluded"].values()), "ids": [],
                                  "names": [f"{s}: {n} khách" for s, n in sorted(d["excluded"].items(), key=lambda x: -x[1])][:30],
                                  "label": "Khách của sale không thuộc diện chấm (không tính — đổi ở ⚙ Quy tắc nếu cần)"})
    return out


def _pv_text(rid, phase, n, fine, mk, ge):
    """Chữ chuông "Gửi cho sale" của một sale (trước mốc / đang ân hạn)."""
    if phase == "grace":
        return (f"Chấm công nợ {label(rid)} (đã qua mốc {_dmy(mk)[:5]}): {n} khách của bạn còn dự kiến bị phạt {_vnd(fine)} — thu trước "
                f"hết ngày {_dmy(ge)[:5]} để được trừ")
    return f"Chấm công nợ {label(rid)} (mốc {_dmy(mk)[:5]}): {n} khách của bạn dự kiến bị phạt {_vnd(fine)} — thu trước hết ngày {_dmy(ge)[:5]} để được trừ"


def preview_send(rid, user):
    """Kế toán bấm "Gửi cho sale": tính lại ngay, chuông cho từng sale có khách dự kiến bị phạt (sale không có khách bị phạt không nhận),
    ghi nhật ký (debt_score_log action preview_send: số khách / tiền mỗi sale) — gửi lại được nhiều lần (cả trong ân hạn, tới hạn chót thu),
    mỗi lần một dòng nhật ký. Sau lần gửi đầu, sale / trưởng nhóm mở được trang xem trước của đợt (số luôn tính lại mới nhất). Chuông đi qua
    khu vực live riêng (PV_PRIVATE): chỉ người nhận thấy chữ (số tiền phạt từng sale), sale khác không nhận sự kiện."""
    c = cfg()
    today = work.now().date()
    ym, part = parse_rid(rid)
    mk = mark_of(ym, part)
    ge = mk + timedelta(days=c["grace_days"])
    phase = pv_phase(rid, today, c)
    if phase == "passed":
        raise HTTPException(409, f"{label(rid)} đã hết ân hạn (hết ngày {_dmy(ge)}) — xem và tính đợt ở mục Đợt chấm")
    if rid < c["start"]:
        raise HTTPException(409, f"Đợt tính thử (trước đợt chính thức đầu tiên — {label(c['start'])}) không gửi cho sale")
    d = preview_data(rid, c, fresh=True)
    acc = sale_accounts()
    by = {}
    for r in d["rows"]:
        if r["fine"] <= 0 or r["sale"] == UNASSIGNED:
            continue
        g = by.setdefault(r["sale"], {"sale": r["sale"], "team": r["team"], "n": 0, "fine": 0, "need": 0})
        g["n"] += 1
        g["fine"] += r["fine"]
        g["need"] += r["need"]
    sales = []
    for s in sorted(by):
        g = dict(by[s], users=[u["username"] for u in acc.get(s, [])])
        g["text"] = _pv_text(rid, phase, g["n"], g["fine"], mk, ge)
        sales.append(g)
    noacc = [g["sale"] for g in sales if not g["users"]]
    tot = {"n_sales": len(sales), "n": sum(g["n"] for g in sales), "fine": sum(g["fine"] for g in sales), "need": sum(g["need"] for g in sales)}
    note = f"Gửi cho {tot['n_sales']} sale · {tot['n']} khách dự kiến bị phạt {_vnd(tot['fine'])}" + (" (đang ân hạn)" if phase == "grace" else "")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        _log(con, rid, "preview_send", user, note, dict(tot, mark=mk.isoformat(), grace_end=ge.isoformat(), no_account=noacc, phase=phase,
                                                         by_sale={g["sale"]: {k: g[k] for k in ("n", "fine", "need", "users")} for g in sales}))
    for g in sales:
        if g["users"]:
            live.emit(PV_PRIVATE, user.get("username"), user.get("display_name"), g["text"], notify=g["users"], data={"link": _plink(rid)})
    return {"ok": True, "rid": rid, **tot, "no_account": noacc, "phase": phase,
            "sent": [{k: g[k] for k in ("sale", "n", "fine", "need", "users")} for g in sales], "at": work._iso(work.now())}


def preview_notice(today=None):
    """Từ ngày báo trước (cfg pre1 / pre2) tới hết ngày mốc của đợt sắp chấm CHÍNH THỨC (rid ≥ cfg.start): lập danh sách xem trước và báo
    chuông cho người có quyền quản lý dữ liệu, MỘT lần mỗi đợt (dấu debt_score_log action preview_notice). Không tự báo sale — kế toán xem
    rồi bấm Gửi cho sale. Chuông qua khu vực live riêng (PV_PRIVATE — tổng tiền phạt dự kiến không tới sale). Bản thử không chạy.
    → rid đã báo | None."""
    if config.TEST_MODE:
        return None
    c = cfg()
    today = today or work.now().date()
    rid = upcoming_rid(today)
    ym, part = parse_rid(rid)
    mk = mark_of(ym, part)
    if rid < c["start"] or not notice_from(rid, c) <= today <= mk:
        return None
    if db.one("SELECT 1 x FROM debt_score_log WHERE rid=? AND action='preview_notice'", (rid,)):
        return None
    d = preview_data(rid, c, fresh=True)
    fined = [r for r in d["rows"] if r["fine"] > 0]
    fine = sum(r["fine"] for r in fined)
    text = (f"Đã có danh sách xem trước chấm công nợ {label(rid)} (mốc {_dmy(mk)[:5]}): {len(fined)} khách dự kiến bị phạt {_vnd(fine)} — "
            "kiểm rồi bấm Gửi cho sale")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM debt_score_log WHERE rid=? AND action='preview_notice'", (rid,)).fetchone():
            return None
        _log(con, rid, "preview_notice", None, text, {"n": len(fined), "fine": fine, "need": sum(r["need"] for r in fined), "rows": len(d["rows"])})
    live.emit(PV_PRIVATE, None, BY, text, notify=_mgr_users(), data={"link": _plink(rid)})
    return rid


def _pv_note(r):
    """Ghi chú / nhãn của một dòng xem trước — một nguồn cho giao diện (chữ tương ứng) và Excel. Dòng của đợt đang ân hạn không có late_now
    (số ngày quá hạn đã tính tới mốc)."""
    out = []
    ln, lt = r.get("late_now"), r.get("late_days")
    if ln is not None and ln > 0:
        out.append(f"đang quá hạn hôm nay {ln} ngày")
    elif ln is not None and lt is not None and lt > 0:
        out.append(f"đến mốc sẽ quá hạn {lt} ngày")
    elif ln is None and lt is not None and lt > 0:
        out.append(f"quá hạn tới mốc {lt} ngày")
    if r.get("late_manual"):
        out.append(f"kế toán sửa số ngày quá hạn (CRM tính {late_txt(r.get('late_auto'))})")
    if ln is None and r.get("grace_paid"):
        out.append(f"đã trả trong ân hạn {_vnd(r['grace_paid'])}")
    if r.get("adjust"):
        out.append(f"kế toán điều chỉnh {_vnd(r['adjust'])}")
    if r.get("noreg"):
        out.append("chưa đăng ký hạn — nhờ kế toán bổ sung")
    if r.get("need") and r.get("limit_missing"):
        out.append("cần thu lớn vì chưa có hạn mức (tính hạn mức 0)")
    if r.get("is_boss"):
        out.append("Khách sếp")
    out += [t for _, t in (r.get("warns") or [])]
    return out


def preview_xlsx(d, user):
    from . import excel
    M, D = "#,##0", "DD/MM/YYYY"
    st, gr = d["statuses"], d.get("phase") == "grace"
    rows = []
    for r in d["rows"]:
        lt = r.get("late_days")
        note = _pv_note(r)
        if r.get("late_manual") and d.get("can_edit") and (r.get("edit") or {}).get("late_note"):
            note.append("lý do sửa số ngày: " + r["edit"]["late_note"])     # lý do chỉ ở bản kế toán xuất (như cửa sổ khách)
        if r.get("late_stale") and d.get("can_edit"):
            note.append("căn cứ lúc sửa số ngày đã đổi — kiểm lại")
        rows.append({"code": r["code"], "name": r["name"], "sale": r["sale"], "team": r["team"], "debt": r["debt_mark"],
                     "paid": r.get("grace_paid") or None, "adjust": r.get("adjust") or None, "actual": r.get("actual"),
                     "limit": r["limit_amount"] if not r.get("limit_missing") else None, "pen_days": r["pen_days"] if not r.get("days_missing") else None,
                     "last_inv": _d(r["last_inv"]) if r.get("last_inv") else ("trước " + _dmy(r.get("hist_start")) if r.get("inv_old") else None),
                     "due": _d(r.get("due_d")), "late_now": r["late_now"] if (r.get("late_now") or 0) > 0 else None,
                     "late": lt if lt is not None and lt > 0 else None,
                     "late_auto": max(0, r["late_auto"]) if r.get("late_manual") and r.get("late_auto") is not None else None,  # chỉ dòng kế toán sửa
                     "over": r["over_amount"], "tier": r.get("tier_label") or "",
                     "fine": r["fine"], "need": r["need"] or None,
                     "status": st.get(r["status"], r["status"]) + (f" — {noterm_text(r)}" if r.get("noterm") else ""),
                     "note": " · ".join(note)})
    # đợt đang ân hạn: nợ tại mốc, đã trả trong ân hạn (tới nay), điều chỉnh, nợ còn tính — không có cột "quá hạn hôm nay" (số ngày đã tính tới mốc)
    debt = ([("debt", "Nợ tại mốc", M), ("paid", "Đã trả trong ân hạn (tới nay)", M), ("adjust", "Kế toán điều chỉnh", M), ("actual", "Nợ còn tính", M)]
            if gr else [("debt", "Nợ hiện tại", M)])
    late = ([("late", "Quá hạn tới mốc (ngày)")] if gr else [("late_now", "Quá hạn hôm nay (ngày)"), ("late", "Quá hạn tới mốc (ngày)")]) \
        + [("late_auto", "Quá hạn tới mốc CRM tính (khi kế toán sửa)")]
    cols = ([("code", "Mã KH"), ("name", "Tên KH"), ("sale", "Sale"), ("team", "Team"), ("fine", "Dự kiến phạt", M), ("need", "Cần thu tối thiểu", M)]
            + debt + [("limit", "Hạn mức", M), ("pen_days", "Số ngày được nợ"), ("last_inv", "Ngày HĐ gần nhất", D), ("due", "Hạn trả", D)]
            + late + [("over", "Vượt hạn mức", M), ("tier", "Mức"), ("status", "Trạng thái dự kiến", None, {"wrap": True, "width": 30}),
                      ("note", "Ghi chú / nhãn", None, {"wrap": True, "width": 44})])
    if gr:
        cap = (f"XEM TRƯỚC chấm công nợ {d['label']} — đã qua mốc {_dmy(d['mark'])}: nợ tại mốc trừ tiền khách đã trả trong ân hạn tới nay; "
               f"thu trước hết ngày {_dmy(d['grace_end'])} để được trừ — CHƯA phải số phạt")
    else:
        cap = (f"XEM TRƯỚC chấm công nợ {d['label']} — nếu chốt tại mốc {_dmy(d['mark'])} 23:59 với nợ như hiện tại; thu trước hết ngày "
               f"{_dmy(d['grace_end'])} để được trừ — CHƯA phải số phạt")
    srows = [{"team": g["team"], "sale": g["sale"], "n": g["n"], "fine": g["fine"], "need": g["need"]} for g in d["sales"]]
    T, sent = d["total"], d.get("sent")
    info = [{"k": "Đợt", "v": d["label"] + (" (XEM TRƯỚC — đang ân hạn)" if gr else " (XEM TRƯỚC)")}, {"k": "Mốc", "v": _dmy(d["mark"]) + " 23:59"},
            {"k": "Thu trước hết ngày", "v": _dmy(d["grace_end"]) + f" (mốc + {d['grace_days']} ngày ân hạn) để được trừ"},
            {"k": "Số KiotViet lúc", "v": (d.get("sync_at") or "").replace("T", " ")},
            {"k": "Tính lúc", "v": (d.get("computed_at") or "").replace("T", " ")},
            {"k": "Dự kiến phạt", "v": T["fine"]}, {"k": "Số khách dự kiến bị phạt", "v": T["n"]}, {"k": "Tổng cần thu tối thiểu", "v": T["need"]},
            {"k": "Đã gửi cho sale", "v": f"{(sent.get('at') or '').replace('T', ' ')} · {sent.get('by_name') or ''}" if sent else "chưa gửi"},
            {"k": "Người xuất", "v": f"{user.get('display_name')} · {work._iso(work.now()).replace('T', ' ')}"}]
    sheets = [("Chi tiet", cols, rows, {"caption": cap}),
              ("Theo sale", [("team", "Team"), ("sale", "Sale"), ("n", "Số KH dự kiến bị phạt"), ("fine", "Dự kiến phạt", M),
                             ("need", "Cần thu tối thiểu", M)], srows, {"caption": cap}),
              ("Thong tin", [("k", "Mục"), ("v", "Giá trị", None, {"width": 60})], info)]
    return excel.to_xlsx(sheets), f"xem-truoc-cham-cong-no-{d['rid']}.xlsx"


# ---------------------------------------------------------------------------
# Xuất Excel
# ---------------------------------------------------------------------------
def _d(v):
    """'YYYY-MM-DD' → date (ô Excel kiểu ngày, định dạng dd/mm/yyyy)."""
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def export_xlsx(d, user):
    from . import excel
    M, D = "#,##0", "DD/MM/YYYY"
    st = d["statuses"]
    rows = []
    for r in d["rows"]:
        why = r.get("exempt_label") or ""
        if r.get("exempt_label") and (r.get("edit") or {}).get("exempt_note"):
            why += ": " + r["edit"]["exempt_note"]
        e = r.get("edit") or {}
        notes = [x for x in (r.get("note"), e.get("adjust_note") and "Điều chỉnh: " + e["adjust_note"],
                             e.get("s61_note") and "6.1: " + e["s61_note"], e.get("fine_note") and "Sửa tiền phạt: " + e["fine_note"],
                             r.get("late_manual") and f"Sửa số ngày quá hạn ({late_txt(r.get('late_days'))}, CRM tính "
                                                      f"{late_txt(r.get('late_auto'))}): " + (e.get("late_note") or "")
                                                      + (" — căn cứ lúc sửa đã đổi, kiểm lại" if r.get("late_stale") and d.get("can_edit") else ""),
                             e.get("sale_note") and f"Đổi sale ({r['sale_auto']} → {r['sale']}): " + e["sale_note"]) if x]
        wn = [t for _, t in (r.get("warns") or warns(r))]
        late = r.get("late_days")
        rows.append({"code": r["code"], "name": r["name"], "sale": r["sale"], "team": r["team"], "boss": "Khách sếp" if r.get("is_boss") else "",
                     "last_inv": _d(r["last_inv"]) if r.get("last_inv") else ("trước " + _dmy(r.get("hist_start")) if r.get("inv_old") else None),
                     "debt_mark": r["debt_mark"], "grace_paid": r["grace_paid"], "adjust": r["adjust"] or None, "actual": r["actual"],
                     "pen_days": r["pen_days"] if not r.get("days_missing") else None, "limit": r["limit_amount"] if not r.get("limit_missing") else None,
                     "due": _d(r.get("due_d")), "late": late if late is not None and late > 0 else None,   # chưa quá hạn: để trống (không ghi số âm)
                     "late_auto": max(0, r["late_auto"]) if r.get("late_manual") and r.get("late_auto") is not None else None,  # chỉ dòng kế toán sửa
                     "over": r["over_amount"], "tier": r.get("tier_label") or "", "fine": r["fine"], "fine_auto": r["fine_auto"],
                     "status": st.get(r["status"], r["status"]) + (f" — {why}" if why else "")
                               + (f" — {noterm_text(r)}" if r.get("noterm") else "") + (" · sửa tay" if r.get("manual") else ""),
                     "note": " · ".join(notes), "warn": " · ".join(wn)})
    cols = [("code", "Mã KH"), ("name", "Tên KH"), ("sale", "Sale"), ("team", "Team"), ("boss", "Khách sếp"), ("last_inv", "Ngày HĐ gần nhất", D),
            ("debt_mark", "Nợ tại mốc", M), ("grace_paid", "Thanh toán trong ân hạn", M), ("adjust", "Điều chỉnh", M),
            ("actual", "Nợ thực tế", M), ("pen_days", "Số ngày được nợ"), ("limit", "Hạn mức tiền", M), ("due", "Hạn trả", D),
            ("late", "Số ngày quá hạn"), ("late_auto", "Số ngày quá hạn CRM tính (khi kế toán sửa)"), ("over", "Số tiền quá hạn", M),
            ("tier", "Mức"), ("fine", "Tiền phạt", M),
            ("fine_auto", "Tiền phạt CRM tính", M), ("status", "Trạng thái / lý do", None, {"wrap": True, "width": 34}),
            ("note", "Ghi chú", None, {"wrap": True, "width": 40}), ("warn", "Cảnh báo", None, {"wrap": True, "width": 34})]
    srows = [{"team": g["team"], "sale": g["sale"], "n": g["n"], "fine": g["fine"], "prev": g["prev_fine"], "month": g["month_fine"]} for g in d["sales"]]
    tag = "ĐÃ CHỐT" if d["status"] == "closed" else "THỬ" if d["trial"] else "NHÁP"
    cap = (f"Chấm công nợ {d['label']} — {tag}" + ("" if d["status"] == "closed" else
           " — TÍNH THỬ, không phạt thật, chỉ để so" if d["trial"] else " — số phạt CHƯA chính thức, kế toán còn sửa / chốt"))
    T = d["total"]
    info = [{"k": "Đợt", "v": d["label"] + f" ({tag})"}, {"k": "Mốc", "v": _dmy(d["mark"]) + " 23:59"},
            {"k": "Ân hạn", "v": f"{d['grace_days']} ngày — tới hết {_dmy(d['grace_end'])}"},
            {"k": "Tính lúc", "v": (d.get("computed_at") or "").replace("T", " ")},
            {"k": "Chốt", "v": f"{(d.get('closed_at') or '').replace('T', ' ')} · {d.get('closed_by_name') or ''}" if d["status"] == "closed" else "chưa chốt"},
            {"k": "Tổng tiền phạt", "v": T["fine"]}, {"k": "Số khách bị phạt", "v": T["n"]},
            {"k": "Trong đó do chưa đăng ký hạn", "v": f"{_vnd(T.get('fine_noterm') or 0)} · {T.get('n_noterm') or 0} khách"},
            {"k": "Người xuất", "v": f"{user.get('display_name')} · {work._iso(work.now()).replace('T', ' ')}"}]
    sheets = [("Chi tiet", cols, rows, {"caption": cap}),
              ("Theo sale", [("team", "Team"), ("sale", "Sale"), ("n", "Số KH bị phạt"), ("fine", "Tiền phạt", M),
                             ("prev", "Đợt trước", M), ("month", "Tổng tháng (Lần 1 + Lần 2)", M)], srows, {"caption": cap}),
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
    if sync_running():
        raise HTTPException(409, "Đang đồng bộ KiotViet — đợi đồng bộ xong rồi tính (đọc giữa chừng có thể lẫn số cũ / mới)")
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
    return await run_in_threadpool(close, _rid(b.get("rid")), user, b.get("hash"), bool(b.get("confirm_pay")))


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
    out = {"cfg": c, "default": DEFAULT, "auto_sales": c["sales"] is None, "can_edit": is_mgr(user),
           "sales": [{"sale": s, "team": team.get(s) or NO_TEAM, "on": s in keep, "default": s in default_sales()} for s in names],
           "log": []}
    if is_mgr(user):                                  # lịch sử đổi quy tắc (ai, lúc nào, cũ → mới)
        for r in db.rows("SELECT by_name, at, note, data FROM debt_score_log WHERE rid='cfg' ORDER BY id DESC LIMIT 30"):
            try:
                x = json.loads(r["data"] or "{}")
            except ValueError:
                x = {}
            out["log"].append({"by": r["by_name"], "at": r["at"], "changes": x.get("changes") or []})
    return out


_CFG_LAB = {"grace_days": "Ân hạn (ngày)", "min_debt": "Nợ tối thiểu để chấm", "tiers": "Bậc %", "f62": "Mục 6.2", "f61": "Mục 6.1",
            "sales": "Sale thuộc diện chấm", "start": "Tính chính thức từ đợt", "pre1": "Lần 1: lập danh sách xem trước từ ngày",
            "pre2": "Lần 2: lập danh sách xem trước từ ngày"}
CFG_KEYS = tuple(_CFG_LAB)
CALC_KEYS = ("grace_days", "min_debt", "tiers", "f62", "f61", "sales", "start")   # đổi mấy khoá này thì tính lại các đợt nháp


def _cfg_txt(k, v):
    if v is None:
        return "theo Xếp team" if k == "sales" else "–"
    if k == "min_debt":
        return _vnd(v)
    if k == "start":
        return label(v)
    if k in ("pre1", "pre2"):
        return f"ngày {v}"
    if k == "tiers":
        return " · ".join(f"tới {t['to']} ngày {t['pct']}%" for t in v)
    if k in ("f62", "f61"):
        return " · ".join((f"{'dưới' if 'lt' in t else 'tới'} {_vnd(t.get('lt', t.get('le')))}: " if ('lt' in t or 'le' in t) else "trên đó: ")
                          + _vnd(t["fine"]) for t in v)
    if k == "sales":
        return ", ".join(v) or "(không ai)"
    return str(v)


def cfg_changes(old, new):
    """[{key, label, old, new}] — chữ dễ đọc cho nhật ký đổi quy tắc."""
    return [{"key": k, "label": lab, "old": _cfg_txt(k, old.get(k)), "new": _cfg_txt(k, new.get(k))}
            for k, lab in _CFG_LAB.items() if json.dumps(old.get(k), sort_keys=True) != json.dumps(new.get(k), sort_keys=True)]


@router.post("/cfg")
async def score_cfg_post(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await _body(request)
    cur = cfg()
    merged = dict(cur, **{k: b[k] for k in CFG_KEYS if k in b})
    try:
        c = clean_cfg(merged, strict=True)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if c["start"] != cur["start"] and db.one("SELECT 1 x FROM debt_score_rounds WHERE status='closed' AND rid < ?", (c["start"],)):
        raise HTTPException(409, "Đã có đợt chốt trước đợt bắt đầu mới — mở lại đợt đó trước khi lùi đợt bắt đầu")
    ch = cfg_changes(cur, c)
    with db.cursor() as con:                          # lưu quy tắc + nhật ký (ai đổi, lúc nào, cũ → mới) cùng một lần ghi
        con.execute("INSERT INTO meta(key,value) VALUES('debt_score_cfg',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (json.dumps(c, ensure_ascii=False),))
        if ch:
            _log(con, "cfg", "cfg", user, "; ".join(f"{x['label']}: {x['old']} → {x['new']}" for x in ch)[:500],
                 {"old": cur, "new": c, "changes": ch})
    calc = [x for x in ch if x["key"] in CALC_KEYS]   # chỉ đổi ngày lập danh sách xem trước: không cần tính lại đợt nháp
    changed = await run_in_threadpool(recompute_drafts, user, "Đổi quy tắc chấm: " + ", ".join(x["label"] for x in calc)) if calc else []
    return {"ok": True, "cfg": c, "recomputed": changed, "changes": ch}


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
    same = old.get("pen_days") == days and (old.get("limit_amount") or None) == (lim or None)
    # chỉ tính lại dòng của khách này ở các đợt nháp (nhanh — không tính lại cả đợt)
    changed = [] if same else await run_in_threadpool(recompute_drafts, user, f"Đổi hạn nợ {cust['code'] or cid}", cid)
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
    changed = await run_in_threadpool(recompute_drafts, user, f"Nhập hạn nợ ({n} khách)") if n else []
    return {"ok": True, "saved": n, "recomputed": changed, **_preview_out(res, parsed, unit)}


@router.get("/terms/log")
def score_terms_log(user=Depends(current_user)):
    _need_mgr(user)
    return {"rows": db.rows("""SELECT l.id, l.customer_id, c.code, c.name, l.field, l.old, l.new, l.src, l.by_name, l.at FROM debt_terms_log l
                               LEFT JOIN customers c ON c.id=l.customer_id ORDER BY l.id DESC LIMIT 300""")}


@router.get("/preview")
def score_preview(rid: str = None, sale: str = None, user=Depends(current_user)):
    """Xem trước đợt sắp chấm (nếu chốt tại mốc với nợ như bây giờ): kế toán / quản lý dữ liệu luôn xem được; sale / trưởng nhóm chỉ sau
    khi kế toán đã Gửi cho sale, theo phạm vi (sale: khách của mình, trưởng nhóm: team). Chỉ đọc (không ghi DB)."""
    if rid:
        _rid(rid)
    return preview_view(user, rid, sale)


def _pv_rid(b):
    return _rid(b.get("rid")) if b.get("rid") else upcoming_rid()


@router.post("/preview/compute")
async def score_preview_compute(request: Request, user=Depends(current_user)):
    """Nút "Tính lại xem trước" (kế toán): bỏ bộ nhớ, tính lại ngay với số KiotViet mới nhất. Không ghi DB."""
    _need_mgr(user)
    rid = _pv_rid(await _body(request))
    if sync_running():
        raise HTTPException(409, "Đang đồng bộ KiotViet — đợi đồng bộ xong rồi tính lại (đọc giữa chừng có thể lẫn số cũ / mới)")
    d = await run_in_threadpool(preview_view, user, rid, None, True)
    if d["passed"]:
        raise HTTPException(409, f"{d['label']} đã hết ân hạn — tính đợt ở mục Đợt chấm")
    return {"ok": True, "rid": rid, "total": d["total"], "computed_at": d["computed_at"]}


@router.post("/preview/send")
async def score_preview_send(request: Request, user=Depends(current_user)):
    """Nút "Gửi cho sale" (kế toán): chuông cho từng sale có khách dự kiến bị phạt, ghi nhật ký; gửi lại được nhiều lần."""
    _need_mgr(user)
    rid = _pv_rid(await _body(request))
    if sync_running():
        raise HTTPException(409, "Đang đồng bộ KiotViet — đợi đồng bộ xong rồi gửi (số gửi cho sale phải là số sau đồng bộ)")
    return await run_in_threadpool(preview_send, rid, user)


@router.get("/preview/export")
def score_preview_export(rid: str = None, sale: str = None, user=Depends(current_user)):
    if not can(user, "export"):
        raise HTTPException(403, "Tài khoản chưa được cấp quyền xuất Excel")
    if rid:
        _rid(rid)
    d = preview_view(user, rid, sale)
    if d["passed"]:
        raise HTTPException(409, f"{d['label']} đã hết ân hạn — xuất Excel ở mục Đợt chấm")
    if d["locked"]:
        raise HTTPException(403, "Kế toán chưa gửi danh sách xem trước của đợt này")
    buf, name = preview_xlsx(d, user)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename={name}"})
