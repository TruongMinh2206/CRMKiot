"""Cổng cho Apps Script của phòng (file Google Sheet giao việc cũ) lấy danh sách việc từ CRM để soạn thư nháp báo cáo ngày trong Gmail.
Không đăng nhập; xác nhận bằng khoá do chính Apps Script sinh ra và ghi ở tab CÀI ĐẶT của file sheet phòng đó (dòng "Khoá báo cáo CRM").
CRM đọc khoá qua service account đã được chia sẻ file, nên khoá không nằm trong mã nguồn hay cấu hình CRM."""
import hmac
import time
from fastapi import APIRouter, HTTPException, Request
from . import db, work

router = APIRouter(prefix="/api/pub")
SHEET_TT = {"new": "MỚI GIAO", "doing": "ĐANG LÀM", "paused": "TẠM DỪNG", "review": "CHỜ DUYỆT", "revise": "CẦN SỬA", "approved": "ĐÃ DUYỆT"}
_keys = {}          # dept -> (lúc đọc, khoá)


def _read_key(dept):
    from . import gsheet
    sid = work._sheet_id(work._cfg(dept).get("sheet_id"))
    if not sid:
        return ""
    try:
        rows = gsheet.read_values(sid, "'CÀI ĐẶT'!A1:B200")
    except Exception:
        return ""
    for r in rows:
        if len(r) >= 2 and work._norm(r[0]).startswith("khoabaocaocrm"):
            return str(r[1]).strip()
    return ""


def _check(dept, key):
    if len(key or "") < 32:
        return False
    at, real = _keys.get(dept, (0, ""))
    if not real or (not hmac.compare_digest(real, key) and time.time() - at > 60) or time.time() - at > 900:
        real = _read_key(dept)                    # đọc lại tối đa 1 lần / phút khi khoá gửi lên không khớp
        _keys[dept] = (time.time(), real)
    return bool(real) and len(real) >= 32 and hmac.compare_digest(real, key)


@router.get("/work-day")
def work_day(request: Request, dept: str = ""):
    """Việc đang mở + việc đã báo xong hôm nay của một phòng, theo tên cột của Apps Script."""
    dept = (dept or "").strip().upper()
    if dept not in {d["code"] for d in work.depts()} or not _check(dept, request.headers.get("x-key", "")):
        raise HTTPException(403, "Sai khoá")
    t = work.now()
    today = t.date().isoformat()
    rows = db.rows("""SELECT * FROM work_items WHERE dept=? AND (status IN ('new','doing','revise','paused')
                      OR (status IN ('review','approved') AND substr(done_at,1,10)=?)) ORDER BY due_at""", (dept, today))
    names = work._names()
    return {"dept": dept, "today": today, "at": work._iso(t),
            "items": [{"ma": r["code"], "ten": r["title"], "nguoiNhan": names.get(r["assignee"], r["assignee"]),
                       "nguoiGiao": names.get(r["assigner"], r["assigner"] or ""), "tt": SHEET_TT.get(r["status"], ""),
                       "han": r["due_at"] or "", "ngayXong": r["done_at"] or "", "tl": r["hours"] or 0, "link": r["link"] or ""} for r in rows]}
