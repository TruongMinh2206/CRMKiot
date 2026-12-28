"""Chốt KPI tháng và khoá sửa số liệu của tháng đã chốt; mốc áp quy tắc KPI mới.
Tháng đã chốt: /api/kpitotal, /api/kpi, /api/kpiscore đọc bản chụp trong bảng kpi_close, không tính lại."""
import json
from datetime import timedelta
from fastapi import HTTPException
from . import db, work                      # work.now() qua module (bài kiểm tra vá work.now)
from .main_auth import is_mgr

RULES_FROM = "2027-01"   # [MẶC ĐỊNH] to-do mới, trưởng nhóm không chấm to-do, Hỗ trợ khách chỉ tính lần đã duyệt chi phí
DEF_FROM = "2027-01"     # Doanh số = TỔNG Bảng doanh số, KH mới = mua lần đầu > 0đ, KH có mua = có hoá đơn > 0đ
LEAD_TODO_FROM = "2027-01"   # [MẶC ĐỊNH] ba phần to-do trong KPI chấm điểm của trưởng nhóm sale = % To-do leader (app/todo_lead.py)
CLOSE_FROM_DAY = 3       # [MẶC ĐỊNH] chốt tháng trước từ ngày 3 (sale còn báo to-do ngày cuối tháng tới hết ngày 2 — todo.EDIT_DAYS)
REMIND_TO_DAY = 5        # [MẶC ĐỊNH] nhắc từ ngày 1; sau ngày 5 ghi "quá hạn chốt"


def mm(ym): return f"{ym[5:7]}/{ym[:4]}"


def closed(ym):            # {ym, closed_by, closed_by_name, closed_at, note} | None
    return db.one("SELECT ym, closed_by, closed_by_name, closed_at, note FROM kpi_close WHERE ym=?", (ym,)) if ym else None


def snapshot(ym):          # dict JSON của bản chốt | None
    r = db.one("SELECT data FROM kpi_close WHERE ym=?", (ym,)); return json.loads(r["data"]) if r and r["data"] else None


def _closed_text(ym, c, what):
    at = c["closed_at"] or ""
    return (f"KPI tháng {mm(ym)} đã chốt ngày {at[8:10]}/{at[5:7]}/{at[:4]} ({c['closed_by_name'] or c['closed_by']}) — "
            f"không {what} được nữa. Cần sửa thì nhờ kế toán / BGĐ mở lại tháng ở KPI sale › KPI tổng hợp.")


def ensure_open(ym, what="sửa"):
    c = closed(ym)
    if c:
        raise HTTPException(409, _closed_text(ym, c, what))


def ensure_day_open(day, what="sửa"): ensure_open(str(day)[:7], what)


def prev_ym(now=None): return ((now or work.now()).date().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def pending_close(now=None):
    """Tháng trước chưa chốt → {ym, can_close, from, overdue}; đã chốt → None."""
    now = now or work.now(); ym = prev_ym(now)
    if closed(ym): return None
    return {"ym": ym, "can_close": now.day >= CLOSE_FROM_DAY, "from": now.strftime("%Y-%m-") + f"{CLOSE_FROM_DAY:02d}",
            "overdue": now.day > REMIND_TO_DAY}


def target_lock(user, ym):
    """Lý do không được đặt / chép chỉ tiêu tháng ym (None = được)."""
    c = closed(ym)
    if c: return _closed_text(ym, c, "sửa chỉ tiêu")
    if is_mgr(user): return None
    now = work.now(); cur = now.strftime("%Y-%m")
    if ym < cur: return f"Tháng {mm(ym)} đã qua — chỉ kế toán / BGĐ sửa chỉ tiêu tháng này."
    from . import kpi_total                                     # tránh vòng import
    lim = kpi_total.cfg()["lead_day"]
    if ym == cur and lim and now.day > lim:
        return f"Sau ngày {lim:02d} hằng tháng, chỉ kế toán / BGĐ đổi chỉ tiêu tháng {mm(ym)} — nhờ kế toán sửa giúp."
    return None


def check_target_edit(user, ym):
    why = target_lock(user, ym)
    if why: raise HTTPException(409, why)


def rules(ym):
    """'v2' = tháng áp quy tắc mới (RULES_FROM): to-do tự tính sau 48 giờ, trưởng nhóm không chấm to-do, Hỗ trợ khách chỉ tính lần đã duyệt."""
    return "v2" if str(ym or "")[:7] >= RULES_FROM else "v1"


def defs(ym):
    """'v2' = tháng dùng định nghĩa mới của Doanh số / KH mới / KH có mua (DEF_FROM)."""
    return "v2" if str(ym or "")[:7] >= DEF_FROM else "v1"
