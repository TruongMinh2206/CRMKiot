"""Giao việc nội bộ & KPI theo giờ — làm theo bảng "HCNS - TỔNG HỢP LINK + BÁO CÁO" (tab GIAO VIỆC, TỰ TẠO VIỆC,
VIỆC ĐỊNH KỲ, DASHBOARD, CÁCH TÍNH KPI, CÀI ĐẶT). Chạy song song với bảng, không ghi gì sang Google Sheet.

Mỗi việc: độ khó 1–5 × thời lượng chuẩn (giờ) = điểm tiêu chuẩn.
  MỚI GIAO → (nhận) ĐANG LÀM → (hoàn thành) CHỜ DUYỆT → ĐÃ DUYỆT / CẦN SỬA / KHÔNG DUYỆT; TẠM DỪNG, ĐÃ DỪNG.
KPI năng suất = giờ (thời lượng chuẩn) của việc đã báo hoàn thành trong kỳ ÷ giờ khoán (8 giờ T2–T6, 4 giờ T7).
"""
import json
import re
import threading
import unicodedata
from datetime import date, datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from . import db, config
from .main_auth import current_user, can, resolve

router = APIRouter(prefix="/api/work")

VN = timezone(timedelta(hours=7))
STATUS = {"new": "Mới giao", "doing": "Đang làm", "revise": "Cần sửa", "review": "Chờ duyệt", "approved": "Đã duyệt",
          "rejected": "Không duyệt", "paused": "Tạm dừng", "stopped": "Đã dừng",
          "proposed": "Chờ duyệt giao"}        # giao việc đồng cấp: nhân viên giao cho nhân viên khác, quản lý phòng người nhận duyệt mới thành việc
OPEN = ("new", "doing", "revise", "paused")
DONE = ("review", "approved")                 # đã báo hoàn thành → tính giờ KPI năng suất
DEFAULT_CFG = {"day_hours": 8, "sat_hours": 4, "manager_pct": 20, "bonus_pct": 10, "revise_pct": 10,
               "late": [1, 0.8, 0.6], "due_time": "23:59", "keep_days": 30,
               "sheet_id": "", "sheet_tab": "GIAO VIỆC", "recur_tab": "VIỆC ĐỊNH KỲ",
               "no_approve": False}        # phòng không cần người duyệt: báo Hoàn thành là tính Đã duyệt luôn     # Google Sheet giao việc đang dùng song song
DEFAULT_DEPTS = [("HCNS", "Hành chính – Nhân sự", "HCNS"), ("MKT", "Marketing", "MKT"), ("KT", "Kế toán", "KT"),
                 ("KHO", "Kho", "KHO"), ("TM", "Thu mua", "TM"), ("SALE", "Kinh doanh", "KD")]
CYCLES = {"daily": "Hằng ngày", "weekly": "Hằng tuần", "monthly": "Hằng tháng"}


def _utc():
    """Điểm đồng hồ duy nhất của giờ nghiệp vụ (giờ UTC, có múi giờ): now_s / now / today đều suy ra từ đây.
    Máy chủ (VPS, Docker) chạy giờ UTC: giờ / ngày nghiệp vụ không lấy từ giờ máy trần (datetime.now, date.today không múi giờ) —
    tests/test_gio_vn.py dò mã và giả lập máy chủ UTC."""
    return datetime.now(timezone.utc)


def now_s():
    """Giờ Việt Nam đến giây, không múi giờ — dấu giờ lưu DB cần giây (last_sync, nhật ký đồng bộ, đăng nhập…)."""
    return _utc().astimezone(VN).replace(tzinfo=None, microsecond=0)


def now():
    """Giờ Việt Nam đến phút, không múi giờ."""
    return now_s().replace(second=0)


def today():
    """Ngày hôm nay theo giờ Việt Nam (00:00–07:00 giờ VN máy chủ UTC vẫn đang ở ngày hôm trước)."""
    return now().date()


def _iso(d):
    return d.strftime("%Y-%m-%dT%H:%M") if d else None


def _dt(s):
    if not s:
        return None
    s = str(s).replace(" ", "T")[:16]
    return datetime.fromisoformat(s if "T" in s else s + "T00:00")


# ---------------------------------------------------------------------------
# Phòng ban & người
# ---------------------------------------------------------------------------
def seed():
    with db.cursor() as con:
        for code, name, prefix in DEFAULT_DEPTS:
            con.execute("INSERT OR IGNORE INTO work_depts(code,name,prefix,active,cfg) VALUES(?,?,?,1,?)",
                        (code, name, prefix, json.dumps(DEFAULT_CFG)))
        # Một lần: tách phòng "Kho / Thu mua" thành Kho và Thu mua (TM). Tài khoản thumua.* đang ở KHO chuyển sang TM
        # cùng việc, việc định kỳ, KPI chỉ tiêu, bảng công của họ; phòng Thu mua lấy cài đặt giao việc của phòng cũ.
        if not con.execute("SELECT 1 FROM meta WHERE key='dept_tm_v1'").fetchone():
            con.execute("UPDATE work_depts SET name='Kho' WHERE code='KHO' AND name='Kho / Thu mua'")
            k = con.execute("SELECT active, cfg FROM work_depts WHERE code='KHO'").fetchone()
            if k:
                con.execute("UPDATE work_depts SET active=?, cfg=? WHERE code='TM'", (k["active"], k["cfg"]))
            moved = [r[0] for r in con.execute("SELECT username FROM crm_users WHERE dept='KHO' AND username LIKE 'thumua.%'")]
            if moved:
                q = ",".join("?" * len(moved))
                con.execute(f"UPDATE crm_users SET dept='TM' WHERE username IN ({q})", moved)
                for t, col in (("work_items", "assignee"), ("work_recurring", "assignee"), ("kpi_goals", "username"),
                               ("kpi_board", "username"), ("ts_people", "username")):
                    con.execute(f"UPDATE {t} SET dept='TM' WHERE dept='KHO' AND {col} IN ({q})", moved)
                if not con.execute("SELECT 1 FROM crm_users WHERE dept='KHO'").fetchone():   # phòng cũ chỉ có người thu mua
                    con.execute("UPDATE OR IGNORE dept_docs SET dept='TM' WHERE dept='KHO'")
            con.execute("UPDATE roles SET name='Leader Thu mua' WHERE name='Leader Kho / Thu mua'")
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('dept_tm_v1','1')")
    try:
        auto_peer_pending()
    except Exception:                         # không để lỗi ở đây chặn khởi động
        import logging
        logging.getLogger("work").exception("auto_peer_pending")


def depts(active_only=True):
    out = db.rows("SELECT * FROM work_depts" + (" WHERE active=1" if active_only else "") + " ORDER BY code")
    for d in out:
        cfg = dict(DEFAULT_CFG)
        cfg.update(json.loads(d["cfg"] or "{}"))
        d["cfg"] = cfg
    return out


def _cfg(dept):
    return next((d["cfg"] for d in depts(False) if d["code"] == dept), dict(DEFAULT_CFG))


_people_cache = [0.0, None]


def people():
    """Tài khoản đang mở kèm quyền giao việc / quản lý. Nhớ 20 giây: mỗi lần mở trang gọi hàm này vài lần, mỗi lần đọc quyền của mọi tài khoản."""
    import time
    if _people_cache[1] is not None and time.time() - _people_cache[0] < 20:
        return [dict(p) for p in _people_cache[1]]
    out = _people()
    _people_cache[0], _people_cache[1] = time.time(), out
    return [dict(p) for p in out]


def _people():
    out = []
    for u in db.rows("SELECT username FROM crm_users WHERE COALESCE(active,1)=1 ORDER BY display_name"):
        r = resolve(u["username"])
        if r:
            out.append({"username": r["username"], "name": r["display_name"], "dept": r.get("dept") or "",
                        "manager": can(r, "work_manage"), "assign": can(r, "work_assign"), "role": r["role_name"]})
    return out


def _names():
    m = {p["username"]: p["name"] for p in people()}
    m.setdefault(config.ADMIN_USER, "Quản trị")
    return m


def _see_all(user):
    return can(user, "task_all")          # Quản trị / BGĐ: xem việc mọi phòng


def kpi_all(user):
    """Xem KPI mọi phòng (KPI năng suất, KPI chỉ tiêu, tổng quan công việc) — chỉ xem; duyệt / sửa vẫn theo _mgr_of."""
    return _see_all(user) or can(user, "kpi_all")


def kpi_goal_all(user):
    """Đặt chỉ tiêu KPI mọi phòng (tab KPI chỉ tiêu: xem + thêm / sửa / xoá / chép chỉ tiêu, KPI trưởng phòng) — kiểm từng phòng ở
    wkgoal._goal_editor. Không điền kết quả tuần thay, không ghi lỗi trừ điểm, không khoá tháng: những việc đó vẫn theo _mgr_of."""
    return _see_all(user) or can(user, "kpi_goal_all")


def _managers(dept, exclude=None):
    """Tài khoản quản lý giao việc của phòng (nhận thông báo khi nhân viên cập nhật việc)."""
    return [p["username"] for p in people() if p["manager"] and p["dept"] == dept and p["username"] != exclude]


def _auto_peer(dept):
    """Phòng nhận không có người duyệt (không ai có quyền quản lý giao việc trong phòng, hoặc phòng đặt "không cần duyệt"):
    việc giao đồng cấp cho người phòng đó tự duyệt luôn, không phải chờ."""
    return bool(_cfg(dept).get("no_approve")) or not _managers(dept)


def auto_peer_pending():
    """Việc giao đồng cấp đang chờ duyệt mà phòng nhận không có người duyệt → duyệt luôn (chạy khi khởi động / đổi cài đặt phòng)."""
    ids = [r["id"] for r in db.rows("SELECT id, dept FROM work_items WHERE status='proposed'") if _auto_peer(r["dept"])]
    if ids:
        t = _iso(now())
        with db.cursor() as con:
            for i in ids:
                con.execute("UPDATE work_items SET status='new', assigned_at=COALESCE(assigned_at, ?), updated=? WHERE id=? AND status='proposed'",
                            (t, t, i))
                _log(con, i, "", "Tự duyệt giao việc đồng cấp (phòng nhận không có người duyệt)", "proposed", "new")
    return len(ids)


def _mgr_of(user, dept):
    return _see_all(user) or (can(user, "work_manage") and dept and user.get("dept") == dept)


def _vis(user, alias="w"):
    if _see_all(user):
        return "", ()
    me = user["username"]
    if can(user, "work_manage") and user.get("dept"):
        return f" AND ({alias}.dept=? OR {alias}.assignee=? OR {alias}.assigner=?)", (user["dept"], me, me)
    return f" AND ({alias}.assignee=? OR {alias}.assigner=?)", (me, me)


def _rights(user, it):
    me = user["username"]
    mgr = _mgr_of(user, it["dept"])
    approver = mgr or (it["assigner"] == me and it["assignee"] != me and can(user, "work_assign"))
    peer = it.get("source") == "peer"
    return {"manage": bool(mgr),
            "peer": bool(mgr) and it["status"] == "proposed",          # duyệt / từ chối đề nghị giao việc đồng cấp
            "work": (it["assignee"] == me or mgr) and it["status"] != "proposed",    # nhận / báo hoàn thành / tạm dừng
            "approve": approver and (it["assignee"] != me or bool(mgr)),   # quản lý phòng (vd. trưởng phòng HCNS) tự duyệt được việc của mình
            "edit": mgr or (it["assigner"] == me and it["source"] not in ("self", "peer"))
                    or (it["source"] == "self" and it["created_by"] == me and it["status"] in OPEN)
                    or (peer and it["created_by"] == me and it["status"] == "proposed")}     # người đề nghị sửa / rút lại khi quản lý chưa duyệt


# ---------------------------------------------------------------------------
# Tính toán
# ---------------------------------------------------------------------------
def workdays(d1, d2):
    """Số ngày làm việc trong [d1, d2]: T2–T6 = 1, T7 = 0,5, CN = 0."""
    n, d = 0.0, d1
    while d <= d2:
        n += 1 if d.weekday() < 5 else 0.5 if d.weekday() == 5 else 0
        d += timedelta(days=1)
    return n


def _span_days(d1, d2):
    """Số ngày để chia đều workload (T2–T7 mỗi ngày 1, CN không tính), tối thiểu 1."""
    n, d = 0, d1
    while d <= d2:
        n += 1 if d.weekday() < 6 else 0
        d += timedelta(days=1)
    return max(n, 1)


def late_factor(it, cfg):
    due, done = _dt(it["due_at"]), _dt(it["done_at"])
    if not due or not done or done <= due:
        return cfg["late"][0]
    return cfg["late"][1] if (done - due).total_seconds() <= 24 * 3600 else cfg["late"][2]


def eff_difficulty(it):
    """Độ khó dùng để tính năng lực: việc được duyệt "hoàn thành tốt" cộng thêm 1 bậc (tối đa 5)."""
    d = it["difficulty"] or 0
    return min(5, d + 1) if it.get("good") and it.get("status") == "approved" else d


def enrich(it, user=None, names=None, cfg=None, t=None):
    cfg = cfg or _cfg(it["dept"])
    t = t or now()
    due, done = _dt(it["due_at"]), _dt(it["done_at"])
    std = round((it["difficulty"] or 0) * (it["hours"] or 0), 2)
    it["points_std"] = std
    it["diff_eff"] = eff_difficulty(it)
    it["status_vn"] = STATUS.get(it["status"], it["status"])
    if it["status"] in DONE or (it["status"] in ("rejected", "stopped") and done):
        it["due_state"] = "Đúng hạn" if not due or (done and done <= due) else "Trễ hạn"
    elif it["status"] == "paused":
        it["due_state"] = "Tạm dừng"
    elif it["status"] in OPEN and due:
        it["due_state"] = ("Quá hạn" if t > due else "Đến hạn hôm nay" if due.date() == t.date()
                           else "Sắp đến hạn" if due.date() == t.date() + timedelta(days=1) else "Chưa đến hạn")
    else:
        it["due_state"] = ""
    it["late_hours"] = round(((done or t) - due).total_seconds() / 3600, 1) if due and (done or t) > due and it["status"] not in ("stopped",) else 0
    it["points_real"] = None
    if it["status"] == "approved":
        f = late_factor(it, cfg) * max(0, 1 - cfg["revise_pct"] / 100 * (it["revisions"] or 0))
        it["points_real"] = round(it["diff_eff"] * (it["hours"] or 0) * f, 2)
    a = _dt(it.get("start_at")) or _dt(it["assigned_at"])         # có ngày bắt đầu dự kiến thì chia giờ từ ngày đó
    it["workload_day"] = round((it["hours"] or 0) / _span_days(a.date(), due.date()), 2) if a and due and due.date() >= a.date() else it["hours"]
    if names is not None:
        it["assignee_name"] = names.get(it["assignee"], it["assignee"])
        it["assigner_name"] = names.get(it["assigner"], it["assigner"] or "")
    if user is not None:
        it["can"] = _rights(user, it)
    return it


def _log(con, item_id, who, action, old=None, new=None, note=None):
    con.execute("INSERT INTO work_log(item_id,at,who,action,old,new,note) VALUES(?,?,?,?,?,?,?)",
                (item_id, _iso(now()), who, action, old, new, note))


def _take(con, it, who):
    """Việc lấy từ Google Sheet mà được thao tác trên CRM → từ đó CRM giữ việc này, đồng bộ sheet không ghi đè nữa."""
    if it.get("origin") == "sheet":
        _log(con, it["id"], who, "Chuyển sang cập nhật trên CRM", None, None, "Từ giờ việc này theo CRM, không lấy lại từ Google Sheet")
        return "crm"
    return it.get("origin")


def _code(con, dept, t):
    prefix = (next((d["prefix"] for d in depts(False) if d["code"] == dept), dept) or dept)
    head = f"{prefix}-{t.strftime('%y%m')}-C"
    nums = [int(r["code"][len(head):]) for r in con.execute("SELECT code FROM work_items WHERE code LIKE ?", (head + "%",))
            if r["code"][len(head):].isdigit()]
    return f"{head}{max(nums, default=0) + 1:03d}"


def _due(s, cfg):
    s = (s or "").strip()
    if not s:
        raise HTTPException(400, "Chọn hạn hoàn thành")
    try:
        return _iso(_dt(s if "T" in s or " " in s else f"{s}T{cfg['due_time']}"))
    except ValueError:
        raise HTTPException(400, "Hạn hoàn thành chưa đúng (ngày/tháng/năm giờ:phút)")


EDIT_LABEL = {"title": "Tên việc", "note": "Ghi chú", "difficulty": "Độ khó", "hours": "Giờ chuẩn", "due_at": "Hạn",
              "start_at": "Bắt đầu", "assignee": "Người làm", "dept": "Phòng"}      # lịch sử "Sửa việc" ghi tên cột tiếng Việt


def _start(s, due):
    """Ngày bắt đầu dự kiến (không bắt buộc, dạng xem Timeline / Lịch): trống → None; không được sau ngày hạn."""
    s = (s or "").strip()
    if not s:
        return None
    try:
        v = _iso(_dt(s))
    except ValueError:
        raise HTTPException(400, "Ngày bắt đầu chưa đúng (ngày/tháng/năm)")
    if due and v[:10] > due[:10]:
        raise HTTPException(400, "Ngày bắt đầu phải trước hoặc cùng ngày với hạn hoàn thành")
    return v


def _num(v, lo, hi, msg):
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        raise HTTPException(400, msg)
    if not lo <= x <= hi:
        raise HTTPException(400, msg)
    return x


# ---------------------------------------------------------------------------
# Việc định kỳ: tạo việc của hôm nay (và bù tối đa 7 ngày nếu chưa ai mở CRM)
# ---------------------------------------------------------------------------
_recur_lock = threading.Lock()


def gen_recurring(t=None):
    """Hai yêu cầu mở trang cùng lúc không được cùng sinh một việc: chỉ một luồng chạy, luồng kia bỏ qua."""
    if not _recur_lock.acquire(blocking=False):
        return 0
    try:
        return _gen_recurring(t)
    finally:
        _recur_lock.release()


def _gen_recurring(t=None):
    t = t or now()
    today = t.date()
    active = {d["code"] for d in depts()}
    made = 0
    with db.cursor() as con:
        for r in con.execute("SELECT * FROM work_recurring WHERE active=1").fetchall():
            r = dict(r)
            if r["dept"] not in active:
                continue
            start = today - timedelta(days=6)
            if r["last_on"]:
                start = max(start, date.fromisoformat(r["last_on"]) + timedelta(days=1))
            d = start
            while d <= today:
                # ngày hạn của kỳ chứa ngày d: hằng ngày = chính ngày đó; hằng tuần = thứ đã chọn của tuần đó (T2 là đầu tuần);
                # hằng tháng = ngày đã chọn của tháng đó. Việc được giao sớm (tối đa 6 ngày trước hạn) để kịp làm, không phải giao đúng ngày hạn.
                if r["cycle"] == "daily":
                    due_d = d if d.weekday() < 6 else None
                elif r["cycle"] == "weekly":
                    due_d = d + timedelta(days=(r["weekday"] or 0) - d.weekday())
                    due_d = due_d if due_d >= d else None
                else:
                    last = ((d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
                    due_d = d.replace(day=min(r["monthday"] or 1, last))      # 31 = ngày cuối tháng
                    due_d = due_d if 0 <= (due_d - d).days <= 6 else None
                if due_d:
                    key = f"dk:{r['id']}:{due_d.isoformat()}"
                    dup = con.execute("SELECT 1 FROM work_items WHERE auto_key=? OR (recur_id=? AND substr(due_at,1,10)=?)",
                                      (key, r["id"], due_d.isoformat())).fetchone()
                    if not dup:
                        at = t if d == today else datetime(d.year, d.month, d.day, 7, 0)
                        due = f"{due_d.isoformat()}T{r['due_time'] or '23:59'}"
                        cur = con.execute("""INSERT OR IGNORE INTO work_items(code,dept,title,note,assigner,assignee,difficulty,hours,assigned_at,due_at,status,
                                             source,recur_id,auto_key,created_by,updated) VALUES(?,?,?,?,?,?,?,?,?,?,'new','recurring',?,?,?,?)""",
                                          (_code(con, r["dept"], t), r["dept"], r["title"], f"Việc định kỳ DK-{r['id']:02d}", r["assigner"], r["assignee"],
                                           r["difficulty"], r["hours"], _iso(at), due, r["id"], key, "hệ thống", _iso(t)))
                        if cur.rowcount:
                            _log(con, cur.lastrowid, "hệ thống", "Giao việc định kỳ", None, "new")
                            made += 1
                d += timedelta(days=1)
            con.execute("UPDATE work_recurring SET last_on=? WHERE id=?", (today.isoformat(), r["id"]))
    return made


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@router.get("/meta")
def meta(user=Depends(current_user)):
    P = people()
    return {"me": {"username": user["username"], "name": user["display_name"], "dept": user.get("dept") or "",
                   "assign": can(user, "work_assign"), "manage": can(user, "work_manage"), "all": _see_all(user),
                   "kpi_all": kpi_all(user), "kpi_goal_all": kpi_goal_all(user), "admin": user.get("role") == "admin"},
            "depts": [dict(d, sync=last_sync(d["code"]), recur_from=recur_from(d["code"])) for d in depts(False)], "people": P, "status": STATUS, "cycles": CYCLES,
            "sa_email": _sa_email()}


def _sa_email():
    try:
        return json.loads(db.get_meta("gsheet_sa") or "{}").get("client_email", "")
    except ValueError:
        return ""


@router.get("")
def items(view: str = "mine", who: str = None, dept: str = None, state: str = "active", keep: int = None, user=Depends(current_user)):
    """view=mine: việc giao cho tôi · view=team: mọi việc tôi được xem (tôi giao, phòng tôi quản lý).
    state=active: đang mở + chờ duyệt + đã kết thúc trong N ngày gần đây · review: chỉ việc chờ tôi duyệt · all."""
    gen_recurring()
    autosync()
    me, t = user["username"], now()
    if view == "mine":
        # việc đồng cấp chưa được quản lý duyệt (hoặc bị từ chối) thì người nhận chưa thấy
        cond, p = " AND w.assignee=? AND NOT (w.source='peer' AND w.assigned_at IS NULL)", (me,)
    elif view == "given":                      # nhân viên xem các việc mình đã giao đồng cấp
        cond, p = " AND w.assigner=? AND w.assignee<>? AND w.source='peer'", (me, me)
    else:
        cond, p = _vis(user)
        if who:
            cond, p = cond + " AND w.assignee=?", p + (who,)
        if dept:
            cond, p = cond + " AND w.dept=?", p + (dept,)
    if state == "active":
        keep = (t - timedelta(days=min(max(keep, 1), 400) if keep else 30 if view == "mine" else 7)).strftime("%Y-%m-%d")     # việc đã xong: cá nhân 30 ngày, cả phòng 7 ngày (đổi được ở ô lọc)
        cond += f" AND (w.status IN ({','.join('?' * len(OPEN + DONE[:1] + ('proposed',)))}) OR w.updated>=?)"
        p += OPEN + DONE[:1] + ("proposed", keep)
        cond += " AND w.status<>'stopped'"         # việc đã xoá (Đã dừng) không hiện trên bảng; vẫn giữ trong dữ liệu để tra lịch sử
    elif state == "review":
        cond += " AND w.status IN ('review','proposed')"
    rows = db.rows(f"SELECT * FROM work_items w WHERE 1=1 {cond} ORDER BY CASE w.status WHEN 'proposed' THEN 0 WHEN 'review' THEN 0 WHEN 'revise' THEN 1 WHEN 'new' THEN 2 WHEN 'doing' THEN 3 WHEN 'paused' THEN 4 ELSE 5 END, w.due_at", p)
    names, cfgs = _names(), {d["code"]: d["cfg"] for d in depts(False)}
    out = [enrich(r, user, names, cfgs.get(r["dept"]), t) for r in rows]
    if state == "review":
        out = [r for r in out if (r["can"]["peer"] if r["status"] == "proposed" else r["can"]["approve"])]
    res = {"items": out}
    if view == "mine":
        res["summary"] = my_summary(user, t)
    elif who:                                  # quản lý xem việc của một người: kèm các ô tổng (workload, quá hạn…) của người đó
        p = next((x for x in people() if x["username"] == who), None)
        if p and _mgr_of(user, p["dept"]):
            res["summary"] = my_summary({"username": who, "dept": p["dept"]}, t)
            res["summary_name"] = p["name"]
    return res


def my_summary(user, t=None):
    """Các ô đếm đầu sheet cá nhân."""
    t = t or now()
    me, today = user["username"], t.date()
    rows = db.rows("SELECT * FROM work_items WHERE assignee=?", (me,))
    cfg = _cfg(user.get("dept"))
    for r in rows:
        enrich(r, None, None, cfg, t)
    open_ = [r for r in rows if r["status"] in OPEN]
    doing = [r for r in open_ if r["status"] in ("doing", "revise")]
    done_today = [r for r in rows if r["status"] in DONE and _dt(r["done_at"]) and _dt(r["done_at"]).date() == today]   # việc từ sheet có thể thiếu ngày hoàn thành
    wl_today = 0.0
    for r in doing:
        a, d = _dt(r.get("start_at")) or _dt(r["assigned_at"]), _dt(r["due_at"])     # việc hẹn bắt đầu ngày sau chưa tính vào hôm nay
        if a and d and a.date() <= today <= d.date() and today.weekday() < 6:
            wl_today += r["workload_day"] or 0
        elif d and d.date() < today:
            wl_today += r["workload_day"] or 0          # quá hạn: vẫn còn phải làm hôm nay
    khoan = cfg["day_hours"] if today.weekday() < 5 else cfg["sat_hours"] if today.weekday() == 5 else 0
    h_today = sum(r["hours"] or 0 for r in done_today)
    return {"due_today": sum(1 for r in open_ if r["due_state"] == "Đến hạn hôm nay"),
            "due_tomorrow": sum(1 for r in open_ if r["due_state"] == "Sắp đến hạn"),
            "new": sum(1 for r in open_ if r["status"] == "new"), "doing": len(doing),
            "review": sum(1 for r in rows if r["status"] == "review"),
            "overdue": sum(1 for r in open_ if r["due_state"] == "Quá hạn"),
            "workload_today": round(wl_today, 2), "workload_new": round(sum(r["hours"] or 0 for r in open_ if r["status"] == "new"), 2),
            "hours_today": round(h_today, 2), "khoan_today": khoan,
            "level_today": round(sum((r["hours"] or 0) * eff_difficulty(r) for r in done_today) / h_today, 2) if h_today else None}


@router.get("/{item_id}/log")
def item_log(item_id: int, user=Depends(current_user)):
    it = db.one("SELECT * FROM work_items WHERE id=?", (item_id,))
    if not it:
        raise HTTPException(404, "Không có việc này")
    cond, p = _vis(user)
    if not db.one(f"SELECT 1 FROM work_items w WHERE w.id=? {cond}", (item_id,) + p):
        raise HTTPException(403, "Bạn không xem được việc này")
    names = _names()
    return [dict(r, who_name=names.get(r["who"], r["who"])) for r in db.rows("SELECT * FROM work_log WHERE item_id=? ORDER BY id", (item_id,))]


@router.post("")
async def save(request: Request, user=Depends(current_user)):
    """Giao việc / tự tạo việc / sửa / xoá."""
    b = await request.json()
    me, t = user["username"], now()
    P = {p["username"]: p for p in people()}
    active = {d["code"] for d in depts()}
    with db.cursor() as con:
        if b.get("id"):
            it = con.execute("SELECT * FROM work_items WHERE id=?", (b["id"],)).fetchone()
            if not it:
                raise HTTPException(404, "Không có việc này")
            it = dict(it)
            if not _rights(user, it)["edit"]:
                raise HTTPException(403, "Bạn không sửa được việc này")
            if b.get("delete") and str(it.get("auto_key") or "").startswith("gs:"):
                # việc có gốc từ sheet: xoá hẳn thì lần đồng bộ sau sheet lại đưa về → chuyển thành Đã dừng (không tính KPI)
                con.execute("UPDATE work_items SET status='stopped', origin='crm', updated=? WHERE id=?", (_iso(t), it["id"]))
                _log(con, it["id"], me, "Dừng việc (xoá)", it["status"], "stopped", it["title"])
                return {"ok": True}
            if b.get("delete"):
                con.execute("DELETE FROM work_items WHERE id=?", (it["id"],))
                _log(con, it["id"], me, "Xoá việc", it["status"], None, it["title"])
                return {"ok": True}
            cfg = _cfg(it["dept"])
            to = b.get("assignee") or it["assignee"]
            if to != it["assignee"]:
                _check_assign(user, to, P, active)
            new = {"title": (b.get("title") or it["title"]).strip(), "note": b.get("note", it["note"]),
                   "difficulty": int(_num(b.get("difficulty", it["difficulty"]), 1, 5, "Độ khó từ 1 đến 5")),
                   "hours": _num(b.get("hours", it["hours"]), 0.05, 500, "Thời lượng phải lớn hơn 0"),
                   "due_at": _due(b["due_at"], cfg) if b.get("due_at") else it["due_at"], "assignee": to,
                   "dept": P[to]["dept"] if to in P else it["dept"]}
            new["start_at"] = _start(b.get("start_at") if "start_at" in b else it.get("start_at"), new["due_at"])
            val = lambda x: str(x).replace("T", " ") if x not in (None, "") else "—"
            changes = [f"{EDIT_LABEL.get(k, k)}: {val(it[k])} → {val(v)}" for k, v in new.items() if val(it[k]) != val(v)]
            con.execute("UPDATE work_items SET title=?,note=?,difficulty=?,hours=?,due_at=?,start_at=?,assignee=?,dept=?,updated=?,origin=? WHERE id=?",
                        (new["title"], new["note"], new["difficulty"], new["hours"], new["due_at"], new["start_at"], new["assignee"], new["dept"],
                         _iso(t), _take(con, it, me), it["id"]))
            if changes:
                _log(con, it["id"], me, "Sửa việc", None, None, "; ".join(changes))
                if new["assignee"] != me:
                    request.state.live = {"text": f"{user['display_name']} sửa việc {it['code']} — {new['title']}", "target": new["assignee"]}
            return {"ok": True, "id": it["id"]}
        # tạo mới
        title = (b.get("title") or "").strip()
        if not title:
            raise HTTPException(400, "Nhập tên công việc")
        to = b.get("assignee") or me
        self_made = to == me
        peer = bool(b.get("peer")) and not self_made
        if peer:
            # giao việc đồng cấp: nhân viên giao cho nhân viên khác; quản lý phòng của người nhận duyệt thì mới thành việc
            if me not in P:
                raise HTTPException(400, "Tài khoản quản trị gốc không giao việc đồng cấp — dùng tài khoản cá nhân")
            if to not in P or P[to]["dept"] not in active:
                raise HTTPException(400, "Người nhận không có trong danh sách hoặc phòng của họ chưa bật giao việc trên CRM")
            if P[to]["manager"]:
                raise HTTPException(400, "Giao việc đồng cấp chỉ dành cho nhân viên với nhau — không giao cho quản lý")
            dept, giver = P[to]["dept"], me
        elif self_made:
            if me not in P:
                raise HTTPException(400, "Tài khoản quản trị gốc không nhận việc — dùng tài khoản cá nhân")
            dept = P[me]["dept"]
            if dept not in active:
                raise HTTPException(400, "Phòng của bạn chưa bật giao việc trên CRM")
            giver = b.get("assigner") or me
            if giver != me and giver not in P:
                raise HTTPException(400, "Người giao không có trong danh sách tài khoản")
        else:
            _check_assign(user, to, P, active)
            dept, giver = P[to]["dept"], me
        cfg = _cfg(dept)
        diff = int(_num(b.get("difficulty", 1), 1, 5, "Độ khó từ 1 đến 5"))
        hours = _num(b.get("hours", 1), 0.05, 500, "Thời lượng phải lớn hơn 0")
        due = _due(b.get("due_at"), cfg)
        start = _start(b.get("start_at"), due)
        auto = peer and _auto_peer(dept)              # phòng nhận không có người duyệt (vd. Kế toán): tự duyệt giao luôn
        wait = peer and not auto
        status = "proposed" if wait else "doing" if self_made else "new"
        cur = con.execute("""INSERT INTO work_items(code,dept,title,note,assigner,assignee,difficulty,hours,assigned_at,due_at,start_at,status,accepted_at,
                             source,created_by,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (_code(con, dept, t), dept, title, b.get("note") or "", giver, to, diff, hours, None if wait else _iso(t), due, start, status,
                           _iso(t) if self_made else None, "peer" if peer else "self" if self_made else "assign", me, _iso(t)))
        _log(con, cur.lastrowid, me, "Giao việc đồng cấp (tự duyệt — phòng nhận không có người duyệt)" if auto
             else "Giao việc đồng cấp (chờ quản lý duyệt)" if peer else "Tự tạo việc" if self_made else "Giao việc", None, status,
             f"Độ khó {diff}, {hours:g} giờ, hạn {due.replace('T', ' ')}")
        if wait:
            request.state.live = {"text": f"{user['display_name']} đề nghị giao việc cho {P[to]['name']}: {title} — chờ quản lý duyệt",
                                  "notify": _managers(dept, me)}
        elif not self_made:
            request.state.live = {"text": f"{user['display_name']} giao việc cho {P[to]['name']}: {title} (hạn {due[8:10]}/{due[5:7]} {due[11:16]})", "target": to}
        else:
            request.state.live = {"text": f"{user['display_name']} tự tạo việc: {title}", "notify": _managers(dept, me)}
        return {"ok": True, "id": cur.lastrowid, "status": status}


def _check_assign(user, to, P, active):
    if to not in P:
        raise HTTPException(400, "Người nhận không có trong danh sách tài khoản")
    if P[to]["dept"] not in active:
        raise HTTPException(400, "Phòng của người nhận chưa bật giao việc trên CRM")
    if to == user["username"]:
        return
    if not can(user, "work_assign"):
        raise HTTPException(403, "Bạn chỉ tự tạo việc cho mình — nhờ quản lý giao việc cho người khác")
    if not _see_all(user) and P[to]["dept"] != user.get("dept"):
        raise HTTPException(403, "Chỉ giao việc cho người trong phòng của bạn")


ACTIONS = {"accept": ("work", ("new",), "doing", "Nhận việc"),
           "done": ("work", ("doing", "revise", "new"), "review", "Hoàn thành"),
           "pause": ("work", ("new", "doing", "revise"), "paused", "Tạm dừng"),
           "resume": ("work", ("paused",), "doing", "Tiếp tục"),
           "approve": ("approve", ("review",), "approved", "Duyệt"),
           "star": ("approve", ("approved",), "approved", "Đánh giá hoàn thành tốt"),   # gắn / bỏ sao cho việc đã duyệt
           "revise": ("approve", ("review", "approved"), "revise", "Cần sửa"),
           "reject": ("approve", ("review",), "rejected", "Không duyệt"),
           "stop": ("edit", OPEN + ("review",), "stopped", "Dừng việc"),
           "peer_ok": ("peer", ("proposed",), "new", "Duyệt giao việc đồng cấp"),
           "peer_no": ("peer", ("proposed",), "rejected", "Không duyệt giao việc đồng cấp")}


@router.post("/bulk")
async def bulk(request: Request, user=Depends(current_user)):
    """Duyệt nhiều việc một lần: {ids: [...]} — chỉ duyệt việc đang Chờ duyệt mà người này có quyền duyệt, việc khác bỏ qua."""
    b = await request.json()
    ids = [int(x) for x in (b.get("ids") or []) if str(x).isdigit()][:500]
    if not ids:
        raise HTTPException(400, "Chưa chọn việc nào")
    me, t = user["username"], now()
    done, skipped = [], []
    with db.cursor() as con:
        for i in ids:
            it = con.execute("SELECT * FROM work_items WHERE id=?", (i,)).fetchone()
            it = dict(it) if it else None
            if not it or it["status"] != "review" or not _rights(user, it)["approve"]:
                skipped.append(i)
                continue
            con.execute("UPDATE work_items SET status='approved', approved_at=?, good=0, updated=?, origin=? WHERE id=?",
                        (_iso(t), _iso(t), _take(con, it, me), i))
            _log(con, i, me, "Duyệt (duyệt hàng loạt)", "review", "approved")
            done.append(i)
    if done:
        who = [r["assignee"] for r in db.rows(f"SELECT DISTINCT assignee FROM work_items WHERE id IN ({','.join('?' * len(done))})", done)]
        request.state.live = {"text": f"{user['display_name']} duyệt {len(done)} việc", "notify": [w for w in who if w != me]}
    return {"ok": True, "approved": len(done), "skipped": len(skipped), "ids": done}


@router.post("/{item_id}/act")
async def act(item_id: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    a = b.get("action")
    if a not in ACTIONS:
        raise HTTPException(400, "Thao tác không hợp lệ")
    need, frm, to, label = ACTIONS[a]
    me, t = user["username"], now()
    with db.cursor() as con:
        it = con.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone()
        if not it:
            raise HTTPException(404, "Không có việc này")
        it = dict(it)
        if not _rights(user, it)[need]:
            raise HTTPException(403, {"work": "Đây không phải việc của bạn", "approve": "Bạn không duyệt được việc này",
                                      "edit": "Bạn không dừng được việc này",
                                      "peer": "Chỉ quản lý phòng của người nhận duyệt được việc giao đồng cấp"}[need])
        if it["status"] not in frm:
            raise HTTPException(409, f"Việc đang ở trạng thái {STATUS.get(it['status'])}, không {label.lower()} được")
        if a == "done" and _cfg(it["dept"]).get("no_approve"):      # phòng không cần người duyệt
            to, label = "approved", "Hoàn thành (không cần duyệt)"
        sets, vals = ["status=?", "updated=?", "origin=?"], [to, _iso(t), _take(con, it, me)]
        note = (b.get("note") or "").strip() or None
        if a == "accept" or (a == "done" and not it["accepted_at"]):
            sets.append("accepted_at=?"); vals.append(_iso(t))
        if a == "done":
            sets.append("done_at=?"); vals.append(_iso(t))
            if b.get("link") is not None:
                sets.append("link=?"); vals.append((b.get("link") or "").strip())
            if to == "approved":
                sets += ["approved_at=?", "good=?"]; vals += [_iso(t), 0]
        if a == "approve":
            sets += ["approved_at=?", "good=?"]; vals += [_iso(t), 1 if b.get("good") else 0]
            label = "Duyệt – hoàn thành tốt" if b.get("good") else label
        if a == "star":                                   # việc đã duyệt: thêm / bỏ sao, giữ nguyên ngày duyệt
            sets.append("good=?"); vals.append(1 if b.get("good") else 0)
            label = "Gắn sao – hoàn thành tốt" if b.get("good") else "Bỏ sao hoàn thành tốt"
        if a == "peer_ok":
            sets.append("assigned_at=?"); vals.append(_iso(t))
        if a in ("revise", "reject", "peer_no"):
            reason = (b.get("reason") or "").strip()
            if not reason:
                raise HTTPException(400, "Ghi lý do để người làm biết cần sửa gì")
            sets.append("reason=?"); vals.append(reason)
            note = reason
            if a == "revise":
                sets += ["revisions=COALESCE(revisions,0)+1", "done_at=NULL", "approved_at=NULL", "good=0"]
        con.execute(f"UPDATE work_items SET {', '.join(sets)} WHERE id=?", vals + [item_id])
        _log(con, item_id, me, label, it["status"], to, note or (b.get("link") if a == "done" else None))
    # nhân viên tự cập nhật việc của mình → báo quản lý phòng (và người giao); quản lý thao tác → báo người làm
    if a == "peer_ok":
        tgt, notify = it["assignee"], [it["assigner"]]
    elif a == "peer_no":
        tgt, notify = None, [it["assigner"]]
    elif me == it["assignee"]:
        tgt, notify = None, sorted(set(_managers(it["dept"], me) + ([it["assigner"]] if it["assigner"] and it["assigner"] != me else [])))
    else:
        tgt, notify = it["assignee"], []
    request.state.live = {"text": f"{user['display_name']}: {label.lower()} · {it['code']} — {it['title']}", "target": tgt, "notify": notify}
    return {"ok": True, "status": to}


# ---------------------------------------------------------------------------
# KPI / Dashboard
# ---------------------------------------------------------------------------
def _wd(d1, d2):
    """Số ngày T2–T7 trong [d1, d2] (Chủ nhật không tính), có thể bằng 0."""
    n, d = 0, d1
    while d <= d2:
        n += 1 if d.weekday() < 6 else 0
        d += timedelta(days=1)
    return n


def split_hours(r, d1, d2):
    """Chia đều giờ của việc đã báo xong cho các ngày làm (T2–T7) từ ngày nhận đến ngày báo xong; ghi phần rơi vào [d1, d2]."""
    r["hours_in"], r["days_in"], r["days_all"], r["start_at"] = 0, 0, 0, None
    end = _dt(r.get("done_at"))
    if r.get("status") not in DONE or not end:
        return
    st = _dt(r.get("accepted_at")) or _dt(r.get("assigned_at")) or end
    a, b = st.date(), end.date()
    if a > b:
        a = b
    r["start_at"] = a.isoformat()
    total = _wd(a, b)
    lo, hi = max(a, d1), min(b, d2)
    if total == 0:                               # nhận và xong cùng trong ngày Chủ nhật
        total, inside = 1, 1 if d1 <= b <= d2 else 0
    else:
        inside = _wd(lo, hi) if lo <= hi else 0
    r["days_all"], r["days_in"] = total, inside
    r["hours_in"] = round((r["hours"] or 0) * inside / total, 4) if inside else 0


GROUPS = {"done": "Đã làm", "doing": "Đang làm", "over": "Quá hạn", "new": "Chưa nhận"}
GROUP_ORDER = ("over", "doing", "new", "done")


def _group(r, s1, s2, end):
    """Nhóm của việc trong báo cáo kỳ [s1, s2): đã làm (báo xong / có giờ trong kỳ), còn dở lúc cuối kỳ thì quá hạn / chưa nhận / đang làm.
    None = không thuộc kỳ (giao sau kỳ, xong trước kỳ, không duyệt, chờ duyệt giao)."""
    done_at = r.get("done_at") or ""
    if r["status"] in DONE and (r.get("hours_in") or s1 <= done_at < s2):
        return "done"
    if (r.get("assigned_at") or "") >= s2:
        return None
    if r["status"] in DONE and done_at >= s2:      # xong sau kỳ → lúc cuối kỳ vẫn đang làm
        status = "doing"
    elif r["status"] in OPEN:
        status = r["status"]
    else:
        return None
    if status != "paused" and r.get("due_at") and _dt(r["due_at"]) < end:
        return "over"
    return "new" if status == "new" else "doing"


def kpi_rows(dept, d1, d2, t=None, only=None, detail=False):
    t = t or now()
    cfg = _cfg(dept)
    members = [p for p in people() if p["dept"] == dept and (only is None or p["username"] == only)]
    if only is not None and not members:
        return []
    allm = [p for p in people() if p["dept"] == dept]
    days = workdays(d1, d2)
    khoan = round(cfg["day_hours"] * days, 2)
    s1, s2 = d1.isoformat(), (d2 + timedelta(days=1)).isoformat()
    rows = db.rows("SELECT * FROM work_items WHERE dept=? AND status<>'stopped'", (dept,))
    end = min(t, datetime.combine(d2 + timedelta(days=1), datetime.min.time()))     # cuối kỳ (hoặc bây giờ nếu kỳ chưa hết)
    for r in rows:
        enrich(r, None, None, cfg, t)
        split_hours(r, d1, d2)
        r["group"] = _group(r, s1, s2, end)

    def calc(u):
        mine = [r for r in rows if r["assignee"] == u]
        done = [r for r in mine if r["status"] in DONE and r["done_at"] and s1 <= r["done_at"] < s2]
        appr = [r for r in done if r["status"] == "approved"]
        # giờ được chia đều từ ngày nhận đến ngày báo xong: kỳ đang xem chỉ nhận phần rơi vào kỳ
        span = [r for r in mine if r["status"] in DONE and r["hours_in"]]
        span_a = [r for r in span if r["status"] == "approved"]
        h = sum(r["hours_in"] for r in span)
        ha = sum(r["hours_in"] for r in span_a)
        ontime = sum(1 for r in appr if r["due_state"] == "Đúng hạn")
        # báo cáo kỳ: mỗi việc thuộc đúng một nhóm → số đếm luôn khớp bảng chi tiết
        period = [r for r in mine if r["group"]]
        over = [r for r in period if r["group"] == "over"]
        unacc = [r for r in period if r["group"] == "new"]
        res = {"tasks": len(appr), "ontime": ontime, "late": len(appr) - ontime,
                "ontime_pct": round(ontime / len(appr) * 100, 1) if appr else None,
                "n_done": sum(1 for r in period if r["group"] == "done"), "n_doing": sum(1 for r in period if r["group"] == "doing"),
                "n_total": len(period), "n_star": sum(1 for r in appr if r.get("good")),
                "overdue_open": len(over), "not_accepted": len(unacc), "unaccepted_hours": round(sum(r["hours"] for r in unacc), 2),
                "hours_done": round(ha, 2), "hours_review": round(h - ha, 2),          # KPI chỉ tính giờ việc ĐÃ DUYỆT
                "level": round(sum(r["hours_in"] * r["diff_eff"] for r in span_a) / ha, 2) if ha else None,
                "points_std": round(sum(r["points_std"] for r in appr), 2), "points_real": round(sum(r["points_real"] or 0 for r in appr), 2)}
        if detail:
            keys = ("id", "code", "title", "difficulty", "diff_eff", "hours", "status", "status_vn", "due_state", "assigned_at", "due_at",
                    "done_at", "approved_at", "good", "revisions", "late_hours", "assigner", "hours_in", "days_in", "days_all", "start_at", "group")

            def pick(L):
                return [{k: r.get(k) for k in keys} for r in sorted(L, key=lambda r: r.get("done_at") or r.get("due_at") or "")]
            res["items_done"], res["items_over"], res["items_unacc"] = pick(span), pick(over), pick(unacc)
            res["items_all"] = sorted(pick(period), key=lambda r: (GROUP_ORDER.index(r["group"]), r.get("due_at") or r.get("done_at") or ""))
        return res

    staff = [p for p in allm if not p["manager"]]
    staff_names = {p["username"] for p in staff}

    def given(mgr):
        """Giờ nhân viên đã làm xong trong kỳ của các việc do quản lý này giao, chia đều cho số nhân viên (khớp cách bảng Google Sheet đang tính)."""
        if not staff:
            return 0
        return sum(r["hours_in"] for r in rows if r["assigner"] == mgr and r["assignee"] in staff_names
                   and r["status"] == "approved" and r["hours_in"]) / len(staff)

    out = []
    for p in members:
        c = calc(p["username"])
        c["mgr_hours"] = round(given(p["username"]) * cfg["manager_pct"] / 100, 2) if p["manager"] else 0
        if detail and p["manager"]:
            g = [r for r in rows if r["assigner"] == p["username"] and r["assignee"] in staff_names
                 and r["status"] == "approved" and r["hours_in"]]
            c["mgr_given"] = {"staff": len(staff), "hours": round(sum(r["hours_in"] for r in g), 2), "pct": cfg["manager_pct"],
                              "items": [{"code": r["code"], "title": r["title"], "assignee": r["assignee"], "hours": round(r["hours_in"], 2),
                                         "done_at": r["done_at"], "status_vn": r["status_vn"]} for r in sorted(g, key=lambda r: r["done_at"])]}
        total = c["hours_done"] + c["mgr_hours"]
        c["kpi_pct"] = round(total / khoan * 100 + 1e-9, 1) if khoan else None   # làm tròn như Google Sheet (0,05 lên)
        c["rank"] = None if c["kpi_pct"] is None else "A" if c["kpi_pct"] >= 85 else "B" if c["kpi_pct"] >= 65 else "C" if c["kpi_pct"] >= 50 else "D"
        c["level_rank"] = None if c["level"] is None else f"L{min(5, max(1, int(c['level'])))}"
        out.append(dict(p, **c, khoan=khoan, days=days))
    return out


@router.get("/kpi/detail")
def kpi_detail(who: str, dept: str = None, from_d: str = None, to_d: str = None, user=Depends(current_user)):
    """Chi tiết cách tính KPI của một người: từng việc được tính, giờ quản lý, công thức."""
    t = now()
    d1 = date.fromisoformat(from_d) if from_d else t.date().replace(day=1)
    d2 = date.fromisoformat(to_d) if to_d else t.date()
    dept = dept or user.get("dept") or ""
    if not (_mgr_of(user, dept) or kpi_all(user) or who == user["username"]):
        raise HTTPException(403, "Chỉ xem được KPI của mình")
    rows = kpi_rows(dept, d1, d2, t, only=who, detail=True)
    if not rows:
        raise HTTPException(404, "Không thấy nhân sự trong phòng này")
    names = _names()
    r = rows[0]
    for k in ("items_done", "items_over", "items_unacc", "items_all"):
        for it in r[k]:
            it["assigner_name"] = names.get(it["assigner"], it["assigner"] or "")
            it["group_vn"] = GROUPS.get(it.get("group"), "")
    for it in (r.get("mgr_given") or {}).get("items", []):
        it["assignee_name"] = names.get(it["assignee"], it["assignee"])
    return {"dept": dept, "from": d1.isoformat(), "to": d2.isoformat(), "row": r, "cfg": _cfg(dept)}


@router.get("/kpi/export")
def kpi_export(dept: str = None, who: str = None, from_d: str = None, to_d: str = None, user=Depends(current_user)):
    """Excel KPI năng suất: MỘT trang tính — tổng hợp từng người (đã làm / đang làm / quá hạn / chưa nhận / tổng việc, giờ, KPI)
    rồi bảng chi tiết mọi việc trong kỳ; số đếm ở bảng tổng hợp bằng đúng số dòng chi tiết của từng người."""
    from fastapi.responses import StreamingResponse
    from urllib.parse import quote
    from . import excel
    t = now()
    d1 = date.fromisoformat(from_d) if from_d else t.date().replace(day=1)
    d2 = date.fromisoformat(to_d) if to_d else t.date()
    dept = dept or user.get("dept") or ""
    if not (_mgr_of(user, dept) or kpi_all(user)):
        if who and who != user["username"]:
            raise HTTPException(403, "Chỉ xuất được KPI của mình")
        who = user["username"]
    rows = kpi_rows(dept, d1, d2, t, only=who or None, detail=True)
    if not rows:
        raise HTTPException(404, "Không có nhân sự nào")
    names = _names()

    def hm(s):
        return (s or "")[:16].replace("T", " ")
    summ, items = [], []
    for r in rows:
        summ.append({"name": r["name"], "role": "Quản lý" if r.get("manager") else "Nhân viên", "n_done": r["n_done"], "n_doing": r["n_doing"],
                     "over": r["overdue_open"], "unacc": r["not_accepted"], "total": r["n_total"], "tasks": r["tasks"],
                     "ontime_pct": (r["ontime_pct"] or 0) / 100 if r["ontime_pct"] is not None else None, "khoan": r.get("khoan"),
                     "done": r["hours_done"], "mgr": r.get("mgr_hours") or 0, "review": r["hours_review"],
                     "kpi": (r["kpi_pct"] or 0) / 100 if r["kpi_pct"] is not None else None,
                     "rank": r.get("rank") or "", "level": r["level"], "level_rank": r.get("level_rank") or ""})
        for it in r["items_all"]:
            items.append({"name": r["name"], "group": GROUPS.get(it["group"], ""), "code": it["code"], "title": it["title"],
                          "assigner": names.get(it["assigner"], it["assigner"] or ""), "assigned": hm(it.get("assigned_at")),
                          "due": hm(it.get("due_at")), "done_at": hm(it.get("done_at")), "status": it.get("status_vn") or "",
                          "due_state": it.get("due_state") or "", "hours": it["hours"],
                          "hours_in": round(it.get("hours_in") or 0, 2) if it["group"] == "done" else None, "diff": it["difficulty"],
                          "counted": ("Có" if it.get("status") == "approved" else "Chưa (chờ duyệt)") if it["group"] == "done" else ""})
    if len(summ) > 1:
        summ.append({"name": "Cộng", **{k: sum(x[k] or 0 for x in summ) for k in
                                        ("n_done", "n_doing", "over", "unacc", "total", "tasks", "khoan", "done", "mgr", "review")}})
    H, P = "#,##0.00", "0.0%"
    sum_cols = [("name", "Nhân sự"), ("role", "Vai trò"), ("n_done", "Đã làm"), ("n_doing", "Đang làm"), ("over", "Quá hạn"),
                ("unacc", "Chưa nhận"), ("total", "Tổng việc"), ("tasks", "Việc đã duyệt"), ("ontime_pct", "% đúng hạn", P),
                ("khoan", "Giờ khoán", H), ("done", "Giờ đã duyệt", H), ("mgr", "Giờ quản lý", H), ("review", "Giờ chờ duyệt (chưa tính)", H),
                ("kpi", "KPI năng suất", P), ("rank", "Xếp loại"), ("level", "Năng lực", "0.00"), ("level_rank", "Bậc")]
    item_cols = ([("name", "Nhân sự")] if not who else []) + [
                ("group", "Nhóm"), ("code", "Mã"), ("title", "Việc"), ("assigner", "Người giao"), ("assigned", "Giao lúc"), ("due", "Hạn"),
                ("done_at", "Báo xong"), ("status", "Trạng thái"), ("due_state", "Đúng hạn?"), ("hours", "Giờ việc", H),
                ("hours_in", "Giờ tính trong kỳ", H), ("diff", "Độ khó"), ("counted", "Đã tính KPI")]
    dname = next((d["name"] for d in depts() if d["code"] == dept), dept)
    info = [("Phòng", dname), ("Kỳ", f"{d1.strftime('%d/%m/%Y')} → {d2.strftime('%d/%m/%Y')}")]
    if who:
        r = rows[0]
        info += [("Nhân sự", r["name"]),
                 ("Tổng việc", f"{r['n_total']} = {r['n_done']} đã làm + {r['n_doing']} đang làm + {r['overdue_open']} quá hạn + {r['not_accepted']} chưa nhận"),
                 ("KPI năng suất", "–" if r["kpi_pct"] is None else f"{r['kpi_pct']}% · xếp loại {r.get('rank') or '–'}")]
    info.append(("Xuất lúc", t.strftime("%d/%m/%Y %H:%M")))
    buf = excel.to_report("KPI nang suat", f"Báo cáo công việc & KPI năng suất – {rows[0]['name'] if who else dname}", info,
                          [("Tổng hợp", sum_cols, summ), (f"Chi tiết việc trong kỳ ({len(items)} việc)", item_cols, items)])
    fn = f"KPI-nang-suat-{dept}-{rows[0]['name'] + '-' if who else ''}{d1.strftime('%d%m')}-{d2.strftime('%d%m%Y')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}"})


@router.get("/overview")
def overview(from_d: str = None, to_d: str = None, user=Depends(current_user)):
    """Dashboard công việc: BGĐ / quản trị / quyền xem KPI mọi phòng xem toàn công ty; trưởng phòng chỉ xem nhân sự phòng mình.
    Hiệu suất từng người (KPI năng suất, việc xong, đúng hạn, sao), từng phòng (trung bình theo người), tổng việc / đang làm / quá hạn."""
    t = now()
    d1 = date.fromisoformat(from_d) if from_d else t.date().replace(day=1)
    d2 = date.fromisoformat(to_d) if to_d else t.date()
    if d2 < d1:
        raise HTTPException(400, "Từ ngày phải trước đến ngày")
    if kpi_all(user):
        codes = [d["code"] for d in depts()]
    elif can(user, "work_manage") and user.get("dept"):
        codes = [user["dept"].upper()]
    else:
        raise HTTPException(403, "Chỉ Ban giám đốc / quản trị hoặc trưởng phòng xem được")
    autosync()
    P = people()
    out_d, out_p = [], []
    for code in codes:
        d = next((x for x in depts() if x["code"] == code), None)
        if not d:
            continue
        rows = kpi_rows(code, d1, d2, t)
        cfg = _cfg(code)
        rv = db.rows("SELECT done_at FROM work_items WHERE dept=? AND status='review'", (code,))
        ages = [(t - _dt(r["done_at"])).days for r in rv if r["done_at"]]
        kp = [r["kpi_pct"] for r in rows if r["kpi_pct"] is not None]
        s = lambda k: sum(r.get(k) or 0 for r in rows)          # noqa: E731
        appr, ontime = s("tasks"), s("ontime")
        out_d.append({"code": code, "name": d["name"], "people": len(rows),
                      "approver": bool(cfg.get("no_approve")) or any(p["manager"] and p["dept"] == code for p in P),
                      "no_approve": bool(cfg.get("no_approve")),
                      "kpi_avg": round(sum(kp) / len(kp), 1) if kp else None,
                      "n_total": s("n_total"), "n_done": s("n_done"), "n_doing": s("n_doing"), "overdue": s("overdue_open"),
                      "not_accepted": s("not_accepted"), "approved": appr, "ontime_pct": round(ontime / appr * 100, 1) if appr else None,
                      "stars": s("n_star"), "review": len(rv), "review_old": sum(1 for a in ages if a >= 3), "review_max_days": max(ages, default=0)})
        for r in rows:
            out_p.append({"username": r["username"], "name": r["name"], "dept": code, "dept_name": d["name"], "manager": r["manager"],
                          "kpi_pct": r["kpi_pct"], "rank": r.get("rank"), "n_total": r["n_total"], "n_done": r["n_done"],
                          "n_doing": r["n_doing"], "overdue": r["overdue_open"], "not_accepted": r["not_accepted"],
                          "approved": r["tasks"], "ontime_pct": r["ontime_pct"], "stars": r["n_star"],
                          "hours": round((r["hours_done"] or 0) + (r.get("mgr_hours") or 0), 2), "khoan": r.get("khoan")})
    kp = [p["kpi_pct"] for p in out_p if p["kpi_pct"] is not None]
    s = lambda k: sum(x.get(k) or 0 for x in out_d)              # noqa: E731
    appr, ontime = s("approved"), sum(round((x["ontime_pct"] or 0) * x["approved"] / 100) for x in out_d)
    return {"from": d1.isoformat(), "to": d2.isoformat(), "all": kpi_all(user), "at": t.isoformat(timespec="minutes"),
            "total": {"people": len(out_p), "kpi_avg": round(sum(kp) / len(kp), 1) if kp else None, "n_total": s("n_total"),
                      "n_done": s("n_done"), "n_doing": s("n_doing"), "overdue": s("overdue"), "not_accepted": s("not_accepted"),
                      "review": s("review"), "review_old": s("review_old"), "stars": s("stars"),
                      "ontime_pct": round(ontime / appr * 100, 1) if appr else None},
            "depts": out_d, "people": sorted(out_p, key=lambda p: -(p["kpi_pct"] or -1))}


@router.get("/kpi")
def kpi(dept: str = None, from_d: str = None, to_d: str = None, user=Depends(current_user)):
    t = now()
    d1 = date.fromisoformat(from_d) if from_d else t.date().replace(day=1)
    d2 = date.fromisoformat(to_d) if to_d else t.date()
    if d2 < d1:
        raise HTTPException(400, "Từ ngày phải trước đến ngày")
    autosync()
    dept = dept or user.get("dept") or (depts()[0]["code"] if depts() else "")
    full = bool(_mgr_of(user, dept) or kpi_all(user))
    if full:
        rows = kpi_rows(dept, d1, d2, t)
    else:
        rows = kpi_rows(dept, d1, d2, t, only=user["username"]) if user.get("dept") == dept else []
    return {"dept": dept, "from": d1.isoformat(), "to": d2.isoformat(), "days": workdays(d1, d2), "rows": rows,
            "manager_view": full, "cfg": _cfg(dept)}


# ---------------------------------------------------------------------------
# Việc định kỳ & cài đặt phòng
# ---------------------------------------------------------------------------
@router.get("/recurring")
def recurring_list(user=Depends(current_user)):
    names = _names()
    rows = db.rows("SELECT * FROM work_recurring ORDER BY active DESC, dept, title")
    rows = [r for r in rows if _mgr_of(user, r["dept"]) or r["assignee"] == user["username"]]
    for r in rows:
        r["assignee_name"], r["assigner_name"] = names.get(r["assignee"], r["assignee"]), names.get(r["assigner"], r["assigner"])
        r["can_edit"] = _mgr_of(user, r["dept"])
    return rows


def _recur_dates(r, d1, d2):
    """Các ngày hạn của một mẫu việc định kỳ trong [d1, d2] — cùng quy tắc với _gen_recurring."""
    out, d = [], d1
    while d <= d2:
        if r["cycle"] == "daily":
            ok = d.weekday() < 6
        elif r["cycle"] == "weekly":
            ok = d.weekday() == (r["weekday"] or 0)
        else:
            last = ((d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
            ok = d.day == min(r["monthday"] or 1, last)           # 31 = ngày cuối tháng
        if ok:
            out.append(d)
        d += timedelta(days=1)
    return out


@router.get("/recur_plan")
def recur_plan(view: str = "mine", who: str = None, dept: str = None, from_d: str = None, to_d: str = None, daily: int = 0,
               user=Depends(current_user)):
    """Các lần việc định kỳ sắp tới mà CRM chưa sinh (chỉ sinh trước hạn tối đa 6 ngày) — hiện mờ trên Timeline / Lịch, chỉ để xem.
    Mặc định bỏ việc hằng ngày (mỗi người vài việc mỗi ngày, hiện trước thì rối) — daily=1 mới lấy."""
    today = now().date()
    try:
        d1, d2 = max(date.fromisoformat(from_d or ""), today), date.fromisoformat(to_d or "")
    except ValueError:
        raise HTTPException(400, "Khoảng ngày chưa đúng")
    d2 = min(d2, d1 + timedelta(days=62))
    if d2 < d1 or view not in ("mine", "team"):
        return {"items": []}
    me = user["username"]
    rows = [r for r in db.rows("SELECT * FROM work_recurring WHERE active=1") if daily or r["cycle"] != "daily"]
    if view == "mine":
        rows = [r for r in rows if r["assignee"] == me]
    else:                                     # như tab Việc định kỳ: quản lý xem mẫu của phòng mình, người khác chỉ mẫu giao cho mình
        rows = [r for r in rows if (_mgr_of(user, r["dept"]) or r["assignee"] == me) and (not who or r["assignee"] == who)
                and (not dept or r["dept"] == dept)]
    active = {d["code"] for d in depts()}
    rows = [r for r in rows if r["dept"] in active]
    if not rows:
        return {"items": []}
    ids = [r["id"] for r in rows]
    have = {(x["recur_id"], x["d"]) for x in db.rows(
        f"SELECT recur_id, substr(due_at,1,10) d FROM work_items WHERE recur_id IN ({','.join('?' * len(ids))}) AND substr(due_at,1,10) BETWEEN ? AND ?",
        (*ids, d1.isoformat(), d2.isoformat()))}
    names, out = _names(), []
    for r in rows:
        for d in _recur_dates(r, d1, d2):
            if (r["id"], d.isoformat()) not in have:
                out.append({"recur_id": r["id"], "title": r["title"], "assignee": r["assignee"], "assignee_name": names.get(r["assignee"], r["assignee"]),
                            "assigner": r["assigner"], "dept": r["dept"], "due_at": f"{d.isoformat()}T{r['due_time'] or '23:59'}",
                            "hours": r["hours"], "difficulty": r["difficulty"], "cycle": r["cycle"]})
    return {"items": sorted(out, key=lambda x: x["due_at"])}


@router.post("/recurring")
async def recurring_save(request: Request, user=Depends(current_user)):
    b = await request.json()
    P = {p["username"]: p for p in people()}
    with db.cursor() as con:
        if b.get("id"):
            old = con.execute("SELECT * FROM work_recurring WHERE id=?", (b["id"],)).fetchone()
            if not old or not _mgr_of(user, old["dept"]):
                raise HTTPException(403, "Chỉ quản lý phòng sửa được việc định kỳ")
            if b.get("delete"):
                con.execute("DELETE FROM work_recurring WHERE id=?", (b["id"],))
                return {"ok": True}
        to = b.get("assignee")
        if to not in P or P[to]["dept"] not in {d["code"] for d in depts()}:
            raise HTTPException(400, "Chọn người nhận thuộc phòng đã bật giao việc")
        dept = P[to]["dept"]
        if not _mgr_of(user, dept):
            raise HTTPException(403, "Chỉ quản lý phòng tạo được việc định kỳ")
        cyc = b.get("cycle")
        if cyc not in CYCLES:
            raise HTTPException(400, "Chọn chu kỳ")
        wd = int(b.get("weekday") or 0) if cyc == "weekly" else None
        md = int(_num(b.get("monthday") or 0, 1, 31, "Ngày trong tháng từ 1 đến 31")) if cyc == "monthly" else None
        due_time = (b.get("due_time") or "23:59").strip()
        try:
            datetime.strptime(due_time, "%H:%M")
        except ValueError:
            raise HTTPException(400, "Giờ hạn dạng 17:00")
        title = (b.get("title") or "").strip()
        if not title:
            raise HTTPException(400, "Nhập tên công việc")
        vals = (dept, title, b.get("assigner") or user["username"], to, int(_num(b.get("difficulty", 1), 1, 5, "Độ khó từ 1 đến 5")),
                _num(b.get("hours", 1), 0.05, 100, "Thời lượng phải lớn hơn 0"), cyc, wd, md, due_time, 1 if b.get("active", True) else 0)
        if b.get("id"):
            con.execute("""UPDATE work_recurring SET dept=?,title=?,assigner=?,assignee=?,difficulty=?,hours=?,cycle=?,weekday=?,monthday=?,
                           due_time=?,active=? WHERE id=?""", vals + (b["id"],))
            return {"ok": True, "id": b["id"]}
        cur = con.execute("""INSERT INTO work_recurring(dept,title,assigner,assignee,difficulty,hours,cycle,weekday,monthday,due_time,active,last_on,created)
                             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals + ((now().date() - timedelta(days=1)).isoformat(), _iso(now())))
        return {"ok": True, "id": cur.lastrowid}


def recur_from(dept):
    """Ngày CRM bắt đầu tự giao việc định kỳ cho phòng ('' = sheet vẫn đang giao)."""
    return db.get_meta(f"work_recur_from_{dept}") or ""


@router.post("/recurring/switch")
async def recurring_switch(request: Request, user=Depends(current_user)):
    """Bật: CRM tự giao việc định kỳ của phòng (thay cho Google Sheet). Tắt: trả lại cho sheet."""
    b = await request.json()
    dept = (b.get("dept") or "").upper()
    if not _mgr_of(user, dept):
        raise HTTPException(403, "Chỉ quản lý phòng")
    t = now()
    today = t.date()
    if not b.get("on"):
        with db.cursor() as con:
            con.execute("UPDATE work_recurring SET active=0 WHERE dept=?", (dept,))
        db.set_meta(f"work_recur_from_{dept}", "")
        return {"ok": True, "on": False}
    synced = None
    if _sheet_id(_cfg(dept).get("sheet_id")):
        try:
            synced = sync_dept(dept, user["display_name"])       # lấy đủ mẫu và việc mới nhất của sheet trước khi chuyển
        except HTTPException as e:
            synced = {"error": str(e.detail)}
    with db.cursor() as con:
        has_today = con.execute("""SELECT 1 FROM work_items WHERE auto_key LIKE ? AND source='recurring'
                                   AND substr(assigned_at,1,10)=? LIMIT 1""", (f"gs:{dept}:%", today.isoformat())).fetchone()
        start = today + timedelta(days=1) if has_today else today      # hôm nay sheet đã giao rồi thì CRM giao từ mai
        con.execute("UPDATE work_recurring SET active=CASE WHEN COALESCE(sheet_on,1)=1 THEN 1 ELSE 0 END, last_on=? WHERE dept=?",
                    ((start - timedelta(days=1)).isoformat(), dept))
        n = con.execute("SELECT COUNT(*) n FROM work_recurring WHERE dept=? AND active=1", (dept,)).fetchone()["n"]
    db.set_meta(f"work_recur_from_{dept}", start.isoformat())
    made = gen_recurring()
    return {"ok": True, "on": True, "from": start.isoformat(), "active": n, "made": made, "sync": synced}


@router.post("/depts")
async def depts_save(request: Request, user=Depends(current_user)):
    if user.get("role") != "admin":
        raise HTTPException(403, "Chỉ quản trị")
    b = await request.json()
    code = (b.get("code") or "").strip().upper()
    if not code:
        raise HTTPException(400, "Thiếu mã phòng")
    cfg = dict(DEFAULT_CFG)
    old = db.one("SELECT cfg FROM work_depts WHERE code=?", (code,))
    if old:                                   # giá trị không có trên form (keep_days, bonus_pct…) giữ nguyên, không về mặc định
        cfg.update({k: v for k, v in json.loads(old["cfg"] or "{}").items() if k in DEFAULT_CFG})
    cfg.update({k: v for k, v in (b.get("cfg") or {}).items() if k in DEFAULT_CFG})
    cfg["sheet_id"] = _sheet_id(str(cfg.get("sheet_id") or ""))
    cfg["sheet_tab"] = str(cfg.get("sheet_tab") or "GIAO VIỆC").strip()
    cfg["recur_tab"] = str(cfg.get("recur_tab") or "").strip()
    cfg["no_approve"] = bool(cfg.get("no_approve"))
    for k in ("day_hours", "sat_hours", "manager_pct", "bonus_pct", "revise_pct", "keep_days"):
        cfg[k] = _num(cfg[k], 0, 1000, f"Giá trị {k} chưa đúng")
    late = cfg["late"] if isinstance(cfg["late"], list) else [x for x in str(cfg["late"]).replace(",", ".").split(";")]
    cfg["late"] = [_num(x, 0, 2, "Hệ số hạn dạng 1; 0,8; 0,6") for x in late][:3]
    if len(cfg["late"]) != 3:
        raise HTTPException(400, "Hệ số hạn cần 3 số: đúng hạn; trễ ≤ 1 ngày; trễ hơn")
    with db.cursor() as con:
        con.execute("""INSERT INTO work_depts(code,name,prefix,active,cfg) VALUES(?,?,?,?,?)
                       ON CONFLICT(code) DO UPDATE SET name=excluded.name, prefix=excluded.prefix, active=excluded.active, cfg=excluded.cfg""",
                    (code, b.get("name") or code, (b.get("prefix") or code).strip().upper(), 1 if b.get("active", True) else 0, json.dumps(cfg)))
        n = 0
        if cfg["no_approve"]:                 # việc đang Chờ duyệt của phòng → tính Đã duyệt luôn
            n = con.execute("""UPDATE work_items SET status='approved', approved_at=COALESCE(done_at, updated), good=0
                               WHERE dept=? AND status='review'""", (code,)).rowcount
    auto_peer_pending()
    return {"ok": True, "approved": n}


# ---------------------------------------------------------------------------
# Đồng bộ việc từ Google Sheet giao việc (chạy song song): đọc tab GIAO VIỆC + VIỆC ĐỊNH KỲ,
# thêm việc mới / cập nhật việc đã có. Việc lấy từ sheet chỉ xem + tính KPI trên CRM, cập nhật vẫn làm trên sheet.
# Mã việc trong sheet có thể trùng (bộ đếm chạy lại) → nhận diện mỗi việc bằng mã + thời điểm giao.
# ---------------------------------------------------------------------------
SHEET_STATUS = {"MỚI GIAO": "new", "ĐANG LÀM": "doing", "CẦN SỬA": "revise", "CHỜ DUYỆT": "review", "ĐÃ DUYỆT": "approved",
                "KHÔNG DUYỆT": "rejected", "TẠM DỪNG": "paused", "ĐÃ DỪNG": "stopped"}
SHEET_HEAD = {"code": "mã cv", "giver": "người giao", "taker": "người nhận", "title": "tên công việc", "diff": "độ khó",
              "hours": "thời lượng", "assigned": "ngày giao", "due": "hạn hoàn thành", "note": "ghi chú", "status": "trạng thái",
              "accepted": "ngày nhận", "done": "ngày hoàn thành", "link": "link kết quả", "rev": "số lần sửa", "reason": "lý do",
              "std": "điểm tiêu chuẩn", "real": "điểm thực tế", "group": "nhóm"}
RECUR_HEAD = {"code": "mã mẫu", "title": "tên công việc", "giver": "người giao", "taker": "người nhận", "diff": "độ khó",
              "hours": "thời lượng", "cycle": "chu kỳ", "weekday": "thứ", "monthday": "ngày trong tháng", "due": "giờ hạn", "on": "bật"}
_sync_lock = threading.Lock()


def _norm(s):
    """'Ms. Thuỳ Anh' / 'Ms.Thùy Anh' → 'thuyanh' (bỏ dấu, danh xưng, khoảng trắng)."""
    s = (s or "").strip().lower().replace("đ", "d")
    s = "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")
    s = re.sub(r"^(ms|mrs|mr|sep)\b[\s.]*", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def name_map():
    try:
        return json.loads(db.get_meta("work_name_map") or "{}")
    except ValueError:
        return {}


SKIP = "-"      # ghép tên = "-": người đã nghỉ / không theo dõi — việc của họ lấy từ sheet về để ở trạng thái Đã dừng (ẩn, không tính KPI)


def skipped_name(raw, M=None):
    M = name_map() if M is None else M
    return M.get(_norm(raw)) == SKIP


def match_name(raw, P, M=None, dept=None):
    """Tên trong sheet → tên đăng nhập (None = chưa khớp). Trùng tên nhiều người thì lấy người của đúng phòng."""
    n = _norm(raw)
    if not n:
        return None
    M = name_map() if M is None else M
    if n in M:
        return M[n] if M[n] and M[n] != SKIP else None
    exact = [p for p in P if n in (_norm(p["name"]), _norm(p["username"]))]
    if len(exact) == 1:
        return exact[0]["username"]
    tail = [p for p in P if len(n) >= 3 and _norm(p["name"]).endswith(n)]
    if len(tail) > 1 and dept:
        tail = [p for p in tail if (p.get("dept") or "").upper() == dept.upper()]
    return tail[0]["username"] if len(tail) == 1 else None


def _sheet_dt(s):
    s = (s or "").strip()
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?", s)
    if not m:
        return None
    d, mo, y, h, mi = m.groups()
    return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}T{int(h or 0):02d}:{mi or '00'}"


def _sheet_num(s, default=0.0):
    try:
        return float(str(s).strip().replace(".", "").replace(",", ".") if "," in str(s) else str(s).strip())
    except ValueError:
        return default


def _cols(rows, head, must=("mã", "tên công việc")):
    for i, r in enumerate(rows[:15]):
        low = [str(c).strip().lower() for c in r]
        if any(c.startswith(must[0]) for c in low) and any(c.startswith(must[1]) for c in low):
            idx = {}
            for k, label in head.items():
                idx[k] = next((j for j, c in enumerate(low) if c.startswith(label)), None)
            return i, idx
    raise HTTPException(400, "Không thấy dòng tiêu đề (cần có cột “Mã CV”, “Tên công việc”, “Người nhận”…)")


def import_rows(dept, rows, recur_rows=None, t=None):
    """Nhập các dòng của tab GIAO VIỆC (dòng đầu chứa tiêu đề). Trả về thống kê và các tên chưa khớp tài khoản."""
    t = t or now()
    P = people()
    M = name_map()
    h, ix = _cols(rows, SHEET_HEAD, ("mã cv", "người nhận"))
    g = lambda r, k: (str(r[ix[k]]).strip() if ix.get(k) is not None and ix[k] < len(r) else "")
    res = {"created": 0, "updated": 0, "same": 0, "skipped": 0, "unmatched": {}, "recurring": 0, "removed": 0}
    seen, first = set(), None
    rf = recur_from(dept)
    known = {d["code"] for d in depts(False)}
    no_appr = bool(_cfg(dept).get("no_approve"))
    with db.cursor() as con:
        for r in rows[h + 1:]:
            code, title, st = g(r, "code"), g(r, "title"), SHEET_STATUS.get(g(r, "status").upper())
            if no_appr and st == "review":
                st = "approved"
            if not code or not title or not st:
                if code or title:
                    res["skipped"] += 1
                continue
            taker_raw, giver_raw = g(r, "taker"), g(r, "giver")
            taker = match_name(taker_raw, P, M, dept)
            giver = match_name(giver_raw, P, M) or giver_raw
            ign = skipped_name(taker_raw, M)
            if ign:
                res["ignored"] = res.get("ignored", 0) + 1
            if not taker:
                if taker_raw and not ign:
                    res["unmatched"][taker_raw] = res["unmatched"].get(taker_raw, 0) + 1
                taker = taker_raw
            if giver == giver_raw and giver_raw and not match_name(giver_raw, P, M) and not skipped_name(giver_raw, M):
                res["unmatched"].setdefault(giver_raw, 0)
            assigned, due, acc, done = _sheet_dt(g(r, "assigned")), _sheet_dt(g(r, "due")), _sheet_dt(g(r, "accepted")), _sheet_dt(g(r, "done"))
            note = g(r, "note")
            diff = int(min(5, max(1, _sheet_num(g(r, "diff"), 1))))
            hours = max(0.0, _sheet_num(g(r, "hours"), 0))
            std, real = _sheet_num(g(r, "std"), 0), _sheet_num(g(r, "real"), 0)
            grp = (g(r, "group") or dept).upper()
            if grp not in known:              # cột Nhóm của sheet là nhóm trong phòng (Content, Thiết kế…), không phải mã phòng
                grp = dept
            row = {"code": code, "dept": grp if grp else dept, "title": title, "note": note, "assigner": giver, "assignee": taker,
                   "difficulty": diff, "hours": hours, "assigned_at": assigned or acc or due, "due_at": due,
                   "accepted_at": acc, "done_at": done if st in DONE + ("rejected", "stopped") else None,
                   "approved_at": done if st == "approved" else None, "status": st,
                   "good": 1 if st == "approved" and std and real > std * 1.0001 else 0,
                   "revisions": int(_sheet_num(g(r, "rev"), 0)), "reason": g(r, "reason"), "link": g(r, "link"),
                   "source": "self" if "tự tạo" in note.lower() else "recurring" if "định kỳ" in note.lower() else "assign",
                   "origin": "sheet", "created_by": "Google Sheet",
                   "updated": max([x for x in (assigned, acc, done) if x] or [_iso(t)])}
            if ign:                                   # người đã nghỉ: giữ việc nhưng ẩn (Đã dừng)
                row["status"] = "stopped"
            key = f"gs:{dept}:{code}|{assigned or ''}"
            if rf and row["source"] == "recurring" and (assigned or "")[:10] >= rf:
                seen.add(key)                 # CRM đã tự giao việc định kỳ từ ngày này: không lấy việc định kỳ do sheet sinh ra (tránh trùng)
                res["skipped_recur"] = res.get("skipped_recur", 0) + 1
                continue
            if row["source"] == "recurring" and taker:
                # Lưới chống trùng thứ hai (không phụ thuộc cờ "CRM tự giao từ ngày…"): CRM đã tự giao đúng việc định kỳ này
                # (cùng người, cùng tên, cùng ngày hạn hoặc cùng ngày giao) thì không lấy bản do sheet sinh; bản sheet lỡ lấy về mà chưa ai đụng thì gỡ.
                twin = con.execute("""SELECT 1 FROM work_items WHERE recur_id IS NOT NULL AND assignee=? AND title=?
                                      AND (substr(due_at,1,10)=? OR substr(assigned_at,1,10)=?) LIMIT 1""",
                                   (taker, title, (due or "-")[:10], (assigned or "-")[:10])).fetchone()
                if twin:
                    seen.add(key)
                    res["skipped_recur"] = res.get("skipped_recur", 0) + 1
                    o = con.execute("SELECT id, origin FROM work_items WHERE auto_key=?", (key,)).fetchone()
                    if o and o["origin"] == "sheet":
                        con.execute("DELETE FROM work_log WHERE item_id=?", (o["id"],))
                        con.execute("DELETE FROM work_items WHERE id=?", (o["id"],))
                        res["removed_dup"] = res.get("removed_dup", 0) + 1
                    continue
            seen.add(key)
            if row["assigned_at"] and (first is None or row["assigned_at"] < first):
                first = row["assigned_at"]
            old = con.execute("SELECT * FROM work_items WHERE auto_key=?", (key,)).fetchone()
            if old:
                old = dict(old)
                if old.get("origin") != "sheet":          # đã cập nhật trên CRM → CRM giữ, không lấy lại từ sheet
                    ol, nl = str(old.get("link") or ""), str(row["link"] or "")
                    if ol and nl.lower().startswith("http") and not ol.lower().startswith("http"):   # riêng link hỏng (chỉ có tên file) thì sửa lại
                        con.execute("UPDATE work_items SET link=? WHERE id=?", (nl, old["id"]))
                    res["same"] += 1
                    continue
                diff_cols = [k for k, v in row.items() if str(old.get(k) or "") != str(v or "")]
                if diff_cols:
                    con.execute(f"UPDATE work_items SET {', '.join(k + '=?' for k in diff_cols)} WHERE id=?", [row[k] for k in diff_cols] + [old["id"]])
                    res["updated"] += 1
                else:
                    res["same"] += 1
            else:
                cols = list(row) + ["auto_key"]
                con.execute(f"INSERT INTO work_items({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [row[k] for k in row] + [key])
                res["created"] += 1
        # Việc CRM đã lấy trước đây nhưng sheet không còn (bị xoá, đổi mã, giao lại): bỏ để không đếm trùng.
        # Chỉ dọn trong khoảng thời gian sheet còn giữ, và chỉ khi đọc được gần đủ sheet (tránh xoá nhầm khi đọc thiếu).
        olds = con.execute("SELECT id, auto_key, assigned_at FROM work_items WHERE origin='sheet' AND auto_key LIKE ?", (f"gs:{dept}:%",)).fetchall()
        if first and len(seen) >= 20 and len(seen) >= 0.6 * len(olds):
            gone = [o["id"] for o in olds if o["auto_key"] not in seen and (o["assigned_at"] or "9") >= first]
            for i in range(0, len(gone), 400):
                part = gone[i:i + 400]
                q = ",".join("?" * len(part))
                con.execute(f"DELETE FROM work_log WHERE item_id IN ({q})", part)
                con.execute(f"DELETE FROM work_items WHERE id IN ({q})", part)
            res["removed"] = len(gone)
        if recur_rows and not rf:             # đã chuyển việc định kỳ sang CRM thì mẫu do quản lý sửa trên CRM, không lấy lại từ sheet
            res["recurring"] = _import_recurring(con, dept, recur_rows, P, M, res, t)
    return res


def _import_recurring(con, dept, rows, P, M, res, t):
    """Mẫu việc định kỳ của sheet → nhập dưới dạng TẮT (sheet vẫn đang tự giao); bật trên CRM khi thôi dùng sheet."""
    try:
        h, ix = _cols(rows, RECUR_HEAD, ("mã mẫu", "tên công việc"))
    except HTTPException:
        return 0
    g = lambda r, k: (str(r[ix[k]]).strip() if ix.get(k) is not None and ix[k] < len(r) else "")
    days = {"thứ 2": 0, "thứ 3": 1, "thứ 4": 2, "thứ 5": 3, "thứ 6": 4, "thứ 7": 5, "chủ nhật": 6, "cn": 6}
    n = 0
    for r in rows[h + 1:]:
        code, title = g(r, "code"), g(r, "title")
        if not code or not title:
            continue
        taker = match_name(g(r, "taker"), P, M, dept)
        if not taker:
            if g(r, "taker"):
                res["unmatched"].setdefault(g(r, "taker"), 0)
            continue
        on = 0 if g(r, "on").strip().lower() in ("false", "0", "tắt", "không", "no", "x") else 1
        cyc = {"hằng ngày": "daily", "hằng tuần": "weekly", "hằng tháng": "monthly"}.get(g(r, "cycle").lower())
        if not cyc:
            continue
        due = g(r, "due") if re.fullmatch(r"\d{1,2}:\d{2}", g(r, "due")) else "23:59"
        vals = (dept, title, match_name(g(r, "giver"), P, M) or g(r, "giver"), taker, int(min(5, max(1, _sheet_num(g(r, "diff"), 1)))),
                max(0.05, _sheet_num(g(r, "hours"), 0.5)), cyc, days.get(g(r, "weekday").lower()) if cyc == "weekly" else None,
                (31 if "cuối" in g(r, "monthday").lower() else int(min(31, max(1, _sheet_num(g(r, "monthday"), 1))))) if cyc == "monthly" else None,
                due.zfill(5))
        ext = f"gs:{dept}:{code}|{_norm(g(r, 'taker'))}|{title}"      # mã mẫu bên sheet bị dùng lại cho nhiều việc
        old = con.execute("SELECT id FROM work_recurring WHERE ext=?", (ext,)).fetchone()
        if old:
            con.execute("UPDATE work_recurring SET dept=?,title=?,assigner=?,assignee=?,difficulty=?,hours=?,cycle=?,weekday=?,monthday=?,due_time=?,sheet_on=? WHERE id=?",
                        vals + (on, old["id"]))
        else:
            con.execute("""INSERT INTO work_recurring(dept,title,assigner,assignee,difficulty,hours,cycle,weekday,monthday,due_time,active,last_on,created,ext,sheet_on)
                           VALUES(?,?,?,?,?,?,?,?,?,?,0,?,?,?,?)""", vals + (t.date().isoformat(), _iso(t), ext, on))
            n += 1
    return n


def _sheet_id(s):
    m = re.search(r"/d/([A-Za-z0-9_-]{20,})", s or "")
    return m.group(1) if m else (s or "").strip()


def sync_dept(dept, who="tự động"):
    """Đọc Google Sheet của phòng (link trong Cài đặt phòng) rồi nhập. Lưu kết quả lần chạy gần nhất."""
    from . import gsheet
    cfg = _cfg(dept)
    sid = _sheet_id(cfg.get("sheet_id"))
    if not sid:
        raise HTTPException(400, "Chưa khai báo link Google Sheet giao việc cho phòng này (Cài đặt phòng)")
    try:
        rows = gsheet.read_values(sid, f"'{cfg.get('sheet_tab') or 'GIAO VIỆC'}'!A1:AF6000")
        rec = []
        if cfg.get("recur_tab"):
            try:
                rec = gsheet.read_values(sid, f"'{cfg['recur_tab']}'!A1:N1000")
            except gsheet.ConfigError:
                rec = []
    except gsheet.ConfigError as e:
        _save_sync(dept, {"error": str(e)}, who)
        raise HTTPException(400, str(e))
    _fill_links(sid, cfg.get("sheet_tab") or "GIAO VIỆC", rows)
    res = import_rows(dept, rows, rec)
    _save_sync(dept, res, who)
    return res


def _col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _fill_links(sid, tab, rows):
    """Cột "Link kết quả" trên sheet thường là chữ gắn link / chip file — values API chỉ trả tên file. Đọc thêm link thật và thay vào."""
    from . import gsheet
    try:
        h, ix = _cols(rows, SHEET_HEAD, ("mã cv", "người nhận"))
        j = ix.get("link")
        if j is None:
            return 0
        L = _col_letter(j)
        links = gsheet.read_links(sid, f"'{tab}'!{L}1:{L}{len(rows)}")
    except Exception:
        return 0
    n = 0
    for i, url in enumerate(links[:len(rows)]):
        if url and i > h:
            r = rows[i]
            while len(r) <= j:
                r.append("")
            if not str(r[j]).strip().lower().startswith("http"):
                r[j] = url
                n += 1
    return n


def _save_sync(dept, res, who):
    db.set_meta(f"work_sync_{dept}", json.dumps(dict(res, at=_iso(now()), by=who), ensure_ascii=False))


def last_sync(dept):
    try:
        return json.loads(db.get_meta(f"work_sync_{dept}") or "null")
    except ValueError:
        return None


def autosync():
    """Mở trang thì tự đồng bộ các phòng có link sheet, tối đa 30 phút một lần, chạy nền."""
    due = []
    for d in depts():
        if not _sheet_id(d["cfg"].get("sheet_id")):
            continue
        ls = last_sync(d["code"]) or {}
        if not ls.get("at") or _dt(ls["at"]) < now() - timedelta(minutes=30):
            due.append(d["code"])
    if not due or not _sync_lock.acquire(blocking=False):
        return

    def run():
        try:
            for code in due:
                try:
                    sync_dept(code)
                except Exception:
                    pass
        finally:
            _sync_lock.release()
    threading.Thread(target=run, daemon=True, name="work-sheet-sync").start()


@router.post("/sync")
async def sync_now(request: Request, user=Depends(current_user)):
    b = await request.json()
    dept = (b.get("dept") or "").upper()
    if not _mgr_of(user, dept) and user.get("role") != "admin":
        raise HTTPException(403, "Chỉ quản lý phòng hoặc quản trị đồng bộ được")
    if b.get("rows"):                                   # dán dữ liệu thay cho đọc trực tiếp
        res = import_rows(dept, b["rows"], b.get("recur_rows"))
        _save_sync(dept, res, user["display_name"] + " (dán)")
        return res
    return sync_dept(dept, user["display_name"])


@router.get("/names")
def names_get(user=Depends(current_user)):
    if not (can(user, "work_manage") or _see_all(user)):
        raise HTTPException(403, "Chỉ quản lý")
    raw = {}
    for d in depts(False):
        for k, v in ((last_sync(d["code"]) or {}).get("unmatched") or {}).items():
            raw[k] = raw.get(k, 0) + v
    P, M = people(), name_map()
    return {"unmatched": [{"name": k, "tasks": v} for k, v in sorted(raw.items(), key=lambda x: -x[1]) if not match_name(k, P, M) and not skipped_name(k, M)],
            "mapped": [{"name": k, "username": v} for k, v in M.items()], "people": P,
            "sync": {d["code"]: last_sync(d["code"]) for d in depts(False)}}


@router.post("/names")
async def names_save(request: Request, user=Depends(current_user)):
    """{map: {"Ms.Thảo": "thao", "Linh bé Sale": "", "An": "-"}} — "" = không phải người trong CRM (giữ nguyên tên),
    "-" = bỏ qua (người đã nghỉ): việc của họ để Đã dừng, không hiện trên bảng việc, không tính KPI."""
    if not (can(user, "work_manage") or _see_all(user)):
        raise HTTPException(403, "Chỉ quản lý")
    b = await request.json()
    M = name_map()
    users = {p["username"] for p in people()}
    hidden = 0
    for raw, u in (b.get("map") or {}).items():
        if u and u != SKIP and u not in users:
            raise HTTPException(400, f"Không có tài khoản {u}")
        if _norm(raw):
            M[_norm(raw)] = u or ""
            if u == SKIP:                             # ẩn ngay việc đã lấy về của người này (không chờ lần đồng bộ sau)
                with db.cursor() as con:
                    hidden += con.execute("""UPDATE work_items SET status='stopped', updated=? WHERE assignee=? AND origin='sheet'
                                             AND status<>'stopped'""", (_iso(now()), raw)).rowcount
    db.set_meta("work_name_map", json.dumps(M, ensure_ascii=False))
    return {"ok": True, "hidden": hidden}
