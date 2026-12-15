"""Quản trị nhân sự (phòng HCNS): hồ sơ nhân sự + hợp đồng, tuyển dụng, đánh giá định kỳ, tổng quan nhân lực.

Quyền:
- HCNS / Ban giám đốc / Quản trị (timesheet.mgr): xem và sửa toàn bộ.
- Trưởng phòng (quyền quản lý giao việc của phòng): xem hồ sơ cơ bản người trong phòng (không thấy CCCD, tài khoản
  ngân hàng, lương), xem ứng viên của tin tuyển thuộc phòng mình và ghi nhận xét, chấm đánh giá cho người trong phòng.
- Nhân viên: xem hồ sơ, hợp đồng của chính mình; tự đánh giá trong kỳ đánh giá.
"""
import json
import zlib
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, work
from .main_auth import can, current_user
from .timesheet import mgr as _hr

def _only_hr(user=Depends(current_user)):
    """Cả trang Nhân sự (hồ sơ, hợp đồng, tuyển dụng, đánh giá) chỉ dành cho phòng HCNS — cùng nhóm với người quản lý bảng công
    (tài khoản phòng HCNS, nhóm HCNS / Trưởng phòng HCNS, Ban giám đốc, Quản trị). Người khác không xem, không gọi được API."""
    if not _hr(user):
        raise HTTPException(403, "Trang Nhân sự chỉ dành cho phòng HCNS")


router = APIRouter(prefix="/api/hr", dependencies=[Depends(_only_hr)])

STATUS = {"probation": "Thử việc", "working": "Chính thức", "leave": "Tạm nghỉ", "left": "Đã nghỉ việc"}
CONTRACT_KINDS = {"probation": "Thử việc", "fixed12": "Xác định thời hạn 12 tháng", "fixed24": "Xác định thời hạn 24 tháng",
                  "fixed36": "Xác định thời hạn 36 tháng", "open": "Không xác định thời hạn", "season": "Thời vụ / khoán việc",
                  "ctv": "Cộng tác viên"}
STAGES = [["new", "Mới nhận CV"], ["screen", "Sàng lọc"], ["interview", "Phỏng vấn"], ["offer", "Mời nhận việc"],
          ["hired", "Đã nhận việc"], ["rejected", "Loại"]]
SOURCES = ["TopCV", "VietnamWorks", "Facebook", "Zalo", "Người quen giới thiệu", "Website công ty", "Khác"]
# Trường hồ sơ mặc định: (khoá, nhãn, nhóm, kiểu, nhạy cảm)
FIELDS = [
    ("cccd", "Số CCCD", "Cá nhân", "text", 1), ("cccd_date", "Ngày cấp CCCD", "Cá nhân", "date", 1),
    ("cccd_place", "Nơi cấp", "Cá nhân", "text", 1), ("hometown", "Quê quán", "Cá nhân", "text", 0),
    ("address_perm", "Địa chỉ thường trú", "Cá nhân", "text", 1), ("address_now", "Chỗ ở hiện tại", "Cá nhân", "text", 0),
    ("marital", "Tình trạng hôn nhân", "Cá nhân", "text", 0), ("education", "Trình độ", "Cá nhân", "text", 0),
    ("major", "Chuyên ngành", "Cá nhân", "text", 0),
    ("emergency_name", "Người liên hệ khẩn cấp", "Liên hệ", "text", 0), ("emergency_rel", "Quan hệ", "Liên hệ", "text", 0),
    ("emergency_phone", "SĐT khẩn cấp", "Liên hệ", "text", 0),
    ("probation_end", "Hết thử việc", "Công việc", "date", 0), ("work_place", "Nơi làm việc", "Công việc", "text", 0),
    ("leave_reason", "Lý do nghỉ việc", "Công việc", "text", 0),
    ("bank_acc", "Số tài khoản", "Lương & bảo hiểm", "text", 1), ("bank_name", "Ngân hàng", "Lương & bảo hiểm", "text", 1),
    ("tax_code", "Mã số thuế cá nhân", "Lương & bảo hiểm", "text", 1), ("bhxh_no", "Số sổ BHXH", "Lương & bảo hiểm", "text", 1),
    ("dependents", "Số người phụ thuộc", "Lương & bảo hiểm", "number", 1),
]
COLS = ("code", "name", "username", "dept", "title", "status", "join_date", "leave_date", "birthday", "phone", "email", "gender", "manager")
DEFAULT_FORM = [{"name": "Kết quả công việc", "weight": 40, "desc": "Hoàn thành khối lượng, chất lượng, đúng hạn"},
                {"name": "Kỹ năng chuyên môn", "weight": 20, "desc": "Nắm nghiệp vụ, xử lý việc phát sinh"},
                {"name": "Tinh thần trách nhiệm, chủ động", "weight": 20, "desc": "Tự giác, chủ động đề xuất, báo cáo"},
                {"name": "Phối hợp & thái độ", "weight": 10, "desc": "Hợp tác với đồng nghiệp, khách hàng"},
                {"name": "Kỷ luật, nội quy", "weight": 10, "desc": "Giờ giấc, chấp hành quy định công ty"}]


def _today():
    return work.now().date()


def _now():
    return work.now().strftime("%Y-%m-%d %H:%M")


def _j(s, d=None):
    try:
        v = json.loads(s) if s else None
    except Exception:
        v = None
    return d if v is None else v


def _need_hr(user):
    if not _hr(user):
        raise HTTPException(403, "Chỉ phòng HCNS / Ban giám đốc được thao tác")


def _lead_dept(user):
    """Phòng mà tài khoản này làm trưởng (quyền quản lý giao việc), rỗng nếu không phải trưởng phòng."""
    return (user.get("dept") or "").upper() if can(user, "work_manage") and user.get("dept") else ""


def _date(s, label="Ngày"):
    s = (s or "").strip()[:10]
    if not s:
        return None
    try:
        date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, f"{label} chưa đúng (dạng 2026-12-31)")
    return s


def _custom():
    r = db.one("SELECT data FROM dept_docs WHERE dept='HCNS' AND key='hr:fields'")
    return [f for f in _j(r and r["data"], []) if isinstance(f, dict) and f.get("key") and f.get("label")]


def field_defs():
    out = [{"key": k, "label": l, "group": g, "type": t, "secret": bool(s)} for k, l, g, t, s in FIELDS]
    for f in _custom():
        out.append({"key": f["key"], "label": f["label"], "group": f.get("group") or "Thông tin khác",
                    "type": f.get("type") or "text", "secret": bool(f.get("secret")), "custom": True})
    return out


def _months(d1, d2):
    if not d1:
        return None
    a = date.fromisoformat(d1)
    b = date.fromisoformat(d2) if d2 else _today()
    return max(0, (b.year - a.year) * 12 + b.month - a.month - (1 if b.day < a.day else 0))


def _tenure(m):
    if m is None:
        return ""
    y, mm = divmod(m, 12)
    return (f"{y} năm " if y else "") + (f"{mm} tháng" if mm or not y else "")


def _contract_state(c, today=None):
    today = (today or _today()).isoformat()
    if c.get("status") == "ended":
        return "ended"
    if c.get("end") and c["end"] < today:
        return "expired"
    if c.get("end") and c["end"] <= (date.fromisoformat(today) + timedelta(days=30)).isoformat():
        return "soon"
    if c.get("start") and c["start"] > today:
        return "future"
    return "active"


def _current_contracts():
    """Hợp đồng đang áp dụng của từng hồ sơ: hợp đồng chưa chấm dứt có ngày bắt đầu muộn nhất."""
    cur = {}
    ti = _today().isoformat()
    for c in db.rows("SELECT * FROM hr_contracts WHERE COALESCE(status,'active')<>'ended' ORDER BY (start>?), start, id", (ti,)):
        if c["profile_id"] not in cur or c["start"] <= ti:
            cur[c["profile_id"]] = c
    return cur


def _vis_profile(user, p):
    """'full' | 'basic' | None"""
    if _hr(user):
        return "full"
    if p.get("username") and p["username"] == user["username"]:
        return "full"
    ld = _lead_dept(user)
    if ld and (p.get("dept") or "").upper() == ld:
        return "basic"
    if p.get("manager") and p["manager"] == user["username"]:
        return "basic"
    return None


def _shape(p, level, defs=None, cur=None):
    defs = defs or field_defs()
    data = _j(p.get("data"), {})
    secret = {f["key"] for f in defs if f["secret"]}
    out = {k: p.get(k) for k in ("id",) + COLS}
    out["status_label"] = STATUS.get(p.get("status") or "", p.get("status") or "")
    out["data"] = {k: v for k, v in data.items() if level == "full" or k not in secret}
    out["docs"] = _j(p.get("docs"), []) if level == "full" else []
    m = _months(p.get("join_date"), p.get("leave_date") if p.get("status") == "left" else None)
    out["tenure_m"], out["tenure"] = m, _tenure(m)
    out["level"] = level
    if cur is not None:
        c = cur.get(p["id"])
        out["contract"] = None if not c else {"kind": c["kind"], "kind_label": CONTRACT_KINDS.get(c["kind"], c["kind"]),
                                              "end": c["end"], "state": _contract_state(c)}
    out["updated"], out["updated_by"] = p.get("updated"), p.get("updated_by")
    return out


def _my_profile(user):
    return db.one("SELECT * FROM hr_profiles WHERE username=? AND username<>'' ORDER BY (status='left'), id LIMIT 1", (user["username"],))


def _accounts():
    return [{"username": p["username"], "name": p["name"], "dept": p["dept"], "manager": p["manager"]} for p in work.people()]


@router.get("/meta")
def meta(user=Depends(current_user)):
    hr = bool(_hr(user))
    me = _my_profile(user)
    lead = _lead_dept(user)
    n_jobs = 0
    if lead and not hr:
        n_jobs = db.one("SELECT COUNT(*) n FROM hr_jobs WHERE UPPER(dept)=?", (lead,))["n"]
    return {"hr": hr, "lead": lead, "me": me["id"] if me else None, "fields": field_defs(), "status": STATUS,
            "kinds": CONTRACT_KINDS, "stages": STAGES, "sources": SOURCES, "lead_jobs": n_jobs,
            "depts": [{"code": d["code"], "name": d["name"]} for d in work.depts()],
            "accounts": _accounts() if hr else [], "today": _today().isoformat()}


# ------------------------------------------------------------------ hồ sơ
@router.get("/profiles")
def profiles(user=Depends(current_user)):
    defs, cur = field_defs(), _current_contracts()
    out = []
    for p in db.rows("SELECT * FROM hr_profiles ORDER BY (status='left'), dept, name"):
        lv = _vis_profile(user, p)
        if lv:
            out.append(_shape(p, lv, defs, cur))
    return {"rows": out, "hr": bool(_hr(user))}


@router.get("/profile/{pid}")
def profile(pid: int, user=Depends(current_user)):
    p = db.one("SELECT * FROM hr_profiles WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404, "Không có hồ sơ này")
    lv = _vis_profile(user, p)
    if not lv:
        raise HTTPException(403, "Bạn không xem được hồ sơ này")
    out = _shape(p, lv, cur=_current_contracts())
    cs = db.rows("SELECT * FROM hr_contracts WHERE profile_id=? ORDER BY start DESC, id DESC", (pid,))
    for c in cs:
        c["kind_label"] = CONTRACT_KINDS.get(c["kind"], c["kind"])
        c["state"] = _contract_state(c)
        c["files"] = _j(c["files"], [])
        if lv != "full":
            c["salary"] = c["allowance"] = c["ins_salary"] = None
            c["files"] = []
    out["contracts"] = cs
    rv = db.rows("""SELECT i.id, i.status, i.score, i.rank, r.name, r.d1, r.d2 FROM hr_review_items i JOIN hr_reviews r ON r.id=i.review_id
                    WHERE i.profile_id=? ORDER BY r.d2 DESC""", (pid,))
    out["reviews"] = rv if lv == "full" or _hr(user) or _lead_dept(user) else []
    return out


def _clean_profile(b, defs):
    name = (b.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Nhập họ tên")
    st = b.get("status") or "working"
    if st not in STATUS:
        raise HTTPException(400, "Trạng thái chưa đúng")
    row = {"name": name[:120], "status": st}
    for k in ("code", "username", "dept", "title", "phone", "email", "gender", "manager"):
        row[k] = (str(b.get(k) or "")).strip()[:160]
    row["dept"] = row["dept"].upper()
    for k, l in (("join_date", "Ngày vào làm"), ("leave_date", "Ngày nghỉ việc"), ("birthday", "Ngày sinh")):
        row[k] = _date(b.get(k), l)
    if st == "left" and not row["leave_date"]:
        row["leave_date"] = _today().isoformat()
    data = {}
    src = b.get("data") or {}
    for f in defs:
        v = src.get(f["key"])
        if v in (None, ""):
            continue
        if f["type"] == "date":
            v = _date(v, f["label"])
        elif f["type"] == "number":
            try:
                v = float(v)
                v = int(v) if v == int(v) else v
            except (TypeError, ValueError):
                raise HTTPException(400, f"{f['label']} phải là số")
        else:
            v = str(v).strip()[:500]
        data[f["key"]] = v
    row["data"] = json.dumps(data, ensure_ascii=False)
    docs = [d for d in (b.get("docs") or []) if isinstance(d, dict) and str(d.get("url") or "").startswith("/api/files/")]
    row["docs"] = json.dumps([{"url": d["url"], "label": str(d.get("label") or "")[:80]} for d in docs][:40], ensure_ascii=False)
    return row


@router.post("/profile")
async def save_profile(request: Request, user=Depends(current_user)):
    _need_hr(user)
    b = await request.json()
    row = _clean_profile(b, field_defs())
    pid = b.get("id")
    with db.cursor() as con:
        if row["username"]:
            dup = con.execute("SELECT id FROM hr_profiles WHERE username=? AND id<>? AND status<>'left'", (row["username"], pid or 0)).fetchone()
            if dup:
                raise HTTPException(400, "Tài khoản CRM này đã gắn với một hồ sơ khác")
        if row["code"]:
            dup = con.execute("SELECT id FROM hr_profiles WHERE code=? AND id<>?", (row["code"], pid or 0)).fetchone()
            if dup:
                raise HTTPException(400, f"Mã nhân viên {row['code']} đã có")
        elif pid and (con.execute("SELECT code FROM hr_profiles WHERE id=?", (pid,)).fetchone() or [""])[0]:
            row["code"] = con.execute("SELECT code FROM hr_profiles WHERE id=?", (pid,)).fetchone()[0]
        else:
            n = con.execute("SELECT COUNT(*) FROM hr_profiles").fetchone()[0] + 1
            while con.execute("SELECT 1 FROM hr_profiles WHERE code=?", (f"NV{n:03d}",)).fetchone():
                n += 1
            row["code"] = f"NV{n:03d}"
        row["updated"], row["updated_by"] = _now(), user["username"]
        if pid:
            if not con.execute("SELECT 1 FROM hr_profiles WHERE id=?", (pid,)).fetchone():
                raise HTTPException(404, "Không có hồ sơ này")
            con.execute(f"UPDATE hr_profiles SET {','.join(k + '=?' for k in row)} WHERE id=?", list(row.values()) + [pid])
        else:
            row["created"] = row["updated"]
            cur = con.execute(f"INSERT INTO hr_profiles({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values()))
            pid = cur.lastrowid
    return {"ok": True, "id": pid}


@router.post("/profile/{pid}/delete")
def delete_profile(pid: int, user=Depends(current_user)):
    _need_hr(user)
    with db.cursor() as con:
        con.execute("DELETE FROM hr_contracts WHERE profile_id=?", (pid,))
        con.execute("DELETE FROM hr_review_items WHERE profile_id=?", (pid,))
        con.execute("UPDATE hr_candidates SET profile_id=NULL WHERE profile_id=?", (pid,))
        con.execute("DELETE FROM hr_profiles WHERE id=?", (pid,))
    return {"ok": True}


@router.post("/sync_people")
def sync_people(user=Depends(current_user)):
    """Tạo hồ sơ cho người có trong Bảng công / tài khoản CRM mà chưa có hồ sơ (khớp theo tài khoản, rồi theo tên)."""
    _need_hr(user)
    have = db.rows("SELECT username, name FROM hr_profiles")
    users = {r["username"] for r in have if r["username"]}
    names = {(r["name"] or "").strip().lower() for r in have}
    acc = {p["username"]: p for p in work.people()}
    add = []
    for t in db.rows("SELECT name, username, dept FROM ts_people WHERE active=1 ORDER BY position, name"):
        u = t["username"] or ""
        if (u and u in users) or (t["name"] or "").strip().lower() in names:
            continue
        add.append({"name": t["name"], "username": u, "dept": (t["dept"] or acc.get(u, {}).get("dept") or "").upper()})
        users.add(u)
        names.add((t["name"] or "").strip().lower())
    for u, p in acc.items():
        if u in users or (p["name"] or "").strip().lower() in names or u == "admin":
            continue
        add.append({"name": p["name"], "username": u, "dept": (p["dept"] or "").upper()})
        users.add(u)
        names.add((p["name"] or "").strip().lower())
    t = _now()
    with db.cursor() as con:
        n = con.execute("SELECT COUNT(*) FROM hr_profiles").fetchone()[0]
        for a in add:
            n += 1
            while con.execute("SELECT 1 FROM hr_profiles WHERE code=?", (f"NV{n:03d}",)).fetchone():
                n += 1
            con.execute("""INSERT INTO hr_profiles(code,name,username,dept,status,data,docs,created,updated,updated_by)
                           VALUES(?,?,?,?, 'working','{}','[]',?,?,?)""", (f"NV{n:03d}", a["name"], a["username"], a["dept"], t, t, user["username"]))
    return {"ok": True, "added": len(add)}


@router.post("/fields")
async def save_fields(request: Request, user=Depends(current_user)):
    _need_hr(user)
    b = await request.json()
    out, seen = [], {k for k, *_ in FIELDS} | set(COLS)
    for i, f in enumerate(b.get("fields") or []):
        label = str(f.get("label") or "").strip()[:60]
        if not label:
            continue
        key = str(f.get("key") or "").strip() or f"c_{zlib.crc32(label.encode()):x}"
        if key in seen:
            key = f"c_{zlib.crc32((label + str(i)).encode()):x}"
        seen.add(key)
        out.append({"key": key[:40], "label": label, "group": str(f.get("group") or "Thông tin khác").strip()[:40],
                    "type": f.get("type") if f.get("type") in ("text", "date", "number") else "text", "secret": bool(f.get("secret"))})
    with db.cursor() as con:
        con.execute("""INSERT INTO dept_docs(dept,key,data,updated,updated_by) VALUES('HCNS','hr:fields',?,?,?)
                       ON CONFLICT(dept,key) DO UPDATE SET data=excluded.data, updated=excluded.updated, updated_by=excluded.updated_by""",
                    (json.dumps(out, ensure_ascii=False), _now(), user["username"]))
    return {"ok": True, "fields": field_defs()}


# ------------------------------------------------------------------ hợp đồng
@router.get("/contracts")
def contracts(user=Depends(current_user)):
    _need_hr(user)
    P = {p["id"]: p for p in db.rows("SELECT id, code, name, dept, status FROM hr_profiles")}
    out = []
    for c in db.rows("SELECT * FROM hr_contracts ORDER BY COALESCE(end,'9999'), start DESC"):
        p = P.get(c["profile_id"])
        if not p:
            continue
        c.update({"name": p["name"], "code": p["code"], "dept": p["dept"], "p_status": p["status"],
                  "kind_label": CONTRACT_KINDS.get(c["kind"], c["kind"]), "state": _contract_state(c), "files": _j(c["files"], [])})
        out.append(c)
    cur = _current_contracts()
    none = [p for p in P.values() if p["status"] != "left" and p["id"] not in cur]
    return {"rows": out, "no_contract": none}


@router.post("/contract")
async def save_contract(request: Request, user=Depends(current_user)):
    _need_hr(user)
    b = await request.json()
    if b.get("delete") and b.get("id"):
        with db.cursor() as con:
            con.execute("DELETE FROM hr_contracts WHERE id=?", (b["id"],))
        return {"ok": True}
    pid = b.get("profile_id")
    if not pid or not db.one("SELECT 1 FROM hr_profiles WHERE id=?", (pid,)):
        raise HTTPException(400, "Chọn nhân viên")
    kind = b.get("kind") or ""
    if kind not in CONTRACT_KINDS:
        raise HTTPException(400, "Chọn loại hợp đồng")
    start = _date(b.get("start"), "Ngày bắt đầu")
    if not start:
        raise HTTPException(400, "Nhập ngày bắt đầu hợp đồng")
    end = _date(b.get("end"), "Ngày kết thúc")
    if end and end < start:
        raise HTTPException(400, "Ngày kết thúc trước ngày bắt đầu")

    def num(k):
        v = b.get(k)
        if v in (None, ""):
            return None
        try:
            return float(str(v).replace(".", "").replace(",", "")) if isinstance(v, str) else float(v)
        except ValueError:
            raise HTTPException(400, "Số tiền chưa đúng")
    files = [f for f in (b.get("files") or []) if str(f).startswith("/api/files/")][:10]
    row = {"profile_id": pid, "kind": kind, "no": str(b.get("no") or "").strip()[:60], "start": start, "end": end,
           "salary": num("salary"), "allowance": num("allowance"), "ins_salary": num("ins_salary"),
           "status": "ended" if b.get("status") == "ended" else "active", "files": json.dumps(files),
           "note": str(b.get("note") or "").strip()[:500], "updated": _now()}
    with db.cursor() as con:
        if b.get("id"):
            con.execute(f"UPDATE hr_contracts SET {','.join(k + '=?' for k in row)} WHERE id=?", list(row.values()) + [b["id"]])
            cid = b["id"]
        else:
            row["created"], row["created_by"] = row["updated"], user["username"]
            cid = con.execute(f"INSERT INTO hr_contracts({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).lastrowid
        # Hợp đồng thử việc ⇒ hồ sơ đang thử việc, ngày hết thử việc = ngày kết thúc HĐ; hợp đồng chính thức ⇒ hồ sơ chính thức
        p = con.execute("SELECT status, data, join_date FROM hr_profiles WHERE id=?", (pid,)).fetchone()
        ti = _today().isoformat()
        cur = con.execute("""SELECT kind, start, end FROM hr_contracts WHERE profile_id=? AND COALESCE(status,'active')<>'ended' AND start<=?
                             ORDER BY start DESC, id DESC LIMIT 1""", (pid, ti)).fetchone()
        first = con.execute("SELECT MIN(start) FROM hr_contracts WHERE profile_id=?", (pid,)).fetchone()[0]
        if p and p["status"] in ("probation", "working") and cur:
            data = _j(p["data"], {})
            st = "probation" if cur["kind"] == "probation" else "working"
            if cur["kind"] == "probation" and cur["end"]:
                data["probation_end"] = cur["end"]
            con.execute("UPDATE hr_profiles SET status=?, data=?, join_date=COALESCE(join_date,?) WHERE id=?",
                        (st, json.dumps(data, ensure_ascii=False), first, pid))
    return {"ok": True, "id": cid}


# ------------------------------------------------------------------ tổng quan
@router.get("/dashboard")
def dashboard(user=Depends(current_user)):
    _need_hr(user)
    t = _today()
    ti = t.isoformat()
    ym = ti[:7]
    P = db.rows("SELECT * FROM hr_profiles")
    act = [p for p in P if p["status"] != "left"]
    cur = _current_contracts()
    by_dept, gender, tenure = {}, {}, {"Dưới 6 tháng": 0, "6–12 tháng": 0, "1–3 năm": 0, "Trên 3 năm": 0, "Chưa rõ": 0}
    for p in act:
        by_dept[p["dept"] or "Chưa xếp phòng"] = by_dept.get(p["dept"] or "Chưa xếp phòng", 0) + 1
        gender[p["gender"] or "Chưa rõ"] = gender.get(p["gender"] or "Chưa rõ", 0) + 1
        m = _months(p["join_date"], None)
        tenure["Chưa rõ" if m is None else "Dưới 6 tháng" if m < 6 else "6–12 tháng" if m < 12 else "1–3 năm" if m < 36 else "Trên 3 năm"] += 1
    y = ti[:4]
    left_y = [p for p in P if p["status"] == "left" and (p["leave_date"] or "")[:4] == y]
    join_y = [p for p in P if (p["join_date"] or "")[:4] == y]
    avg = (len(act) + len(left_y)) or 1
    soon = []
    for pid, c in cur.items():
        p = next((x for x in act if x["id"] == pid), None)
        if p and c["end"] and c["end"] <= (t + timedelta(days=30)).isoformat():
            soon.append({"id": pid, "name": p["name"], "dept": p["dept"], "kind": CONTRACT_KINDS.get(c["kind"], c["kind"]), "end": c["end"],
                         "late": c["end"] < ti})
    probation = []
    for p in act:
        pe = _j(p["data"], {}).get("probation_end")
        if p["status"] == "probation" and pe and pe <= (t + timedelta(days=14)).isoformat():
            probation.append({"id": p["id"], "name": p["name"], "dept": p["dept"], "end": pe, "late": pe < ti})
    bdays = sorted([{"id": p["id"], "name": p["name"], "dept": p["dept"], "d": p["birthday"][5:]} for p in act
                    if (p["birthday"] or "")[5:7] == ti[5:7]], key=lambda x: x["d"])
    missing = []
    for p in act:
        d = _j(p["data"], {})
        miss = [l for k, l in (("cccd", "CCCD"), ("bank_acc", "tài khoản NH"), ("tax_code", "MST")) if not d.get(k)]
        if not p["join_date"]:
            miss.insert(0, "ngày vào làm")
        if p["id"] not in cur:
            miss.insert(0, "hợp đồng")
        if miss:
            missing.append({"id": p["id"], "name": p["name"], "dept": p["dept"], "miss": miss})
    open_jobs = db.one("SELECT COUNT(*) n, COALESCE(SUM(qty),0) q FROM hr_jobs WHERE status='open'")
    cands = {r["stage"]: r["n"] for r in db.rows("SELECT stage, COUNT(*) n FROM hr_candidates GROUP BY stage")}
    rv = db.one("""SELECT COUNT(*) n, SUM(CASE WHEN i.status='done' THEN 1 ELSE 0 END) d FROM hr_review_items i
                   JOIN hr_reviews r ON r.id=i.review_id WHERE r.status='open'""")
    return {"total": len(act), "probation": sum(1 for p in act if p["status"] == "probation"),
            "on_leave": sum(1 for p in act if p["status"] == "leave"),
            "join_month": sum(1 for p in P if (p["join_date"] or "")[:7] == ym), "left_month": sum(1 for p in P if p["status"] == "left" and (p["leave_date"] or "")[:7] == ym),
            "join_year": len(join_y), "left_year": len(left_y), "turnover": round(len(left_y) / avg * 100, 1),
            "by_dept": sorted(by_dept.items(), key=lambda x: -x[1]), "gender": sorted(gender.items(), key=lambda x: -x[1]),
            "tenure": list(tenure.items()), "soon": sorted(soon, key=lambda x: x["end"]), "probation_end": sorted(probation, key=lambda x: x["end"]),
            "birthdays": bdays, "missing": missing, "jobs": open_jobs, "cands": cands, "reviews": rv, "year": y}


# ------------------------------------------------------------------ tuyển dụng
def _job_vis(user, j):
    return _hr(user) or (_lead_dept(user) and (j.get("dept") or "").upper() == _lead_dept(user))


@router.get("/jobs")
def jobs(user=Depends(current_user)):
    J = db.rows("SELECT * FROM hr_jobs ORDER BY (status<>'open'), COALESCE(deadline,'9999'), id DESC")
    J = [j for j in J if _job_vis(user, j)]
    if not J and not _hr(user):
        raise HTTPException(403, "Bạn chưa có tin tuyển dụng nào để xem")
    cnt = {}
    for r in db.rows("SELECT job_id, stage, COUNT(*) n FROM hr_candidates WHERE pool=0 OR stage<>'rejected' GROUP BY job_id, stage"):
        cnt.setdefault(r["job_id"], {})[r["stage"]] = r["n"]
    for j in J:
        j["count"] = cnt.get(j["id"], {})
        j["hired"] = j["count"].get("hired", 0)
    return {"rows": J, "hr": bool(_hr(user))}


@router.post("/job")
async def save_job(request: Request, user=Depends(current_user)):
    _need_hr(user)
    b = await request.json()
    if b.get("delete") and b.get("id"):
        with db.cursor() as con:
            con.execute("UPDATE hr_candidates SET job_id=NULL, pool=1 WHERE job_id=?", (b["id"],))
            con.execute("DELETE FROM hr_jobs WHERE id=?", (b["id"],))
        return {"ok": True}
    title = str(b.get("title") or "").strip()
    if not title:
        raise HTTPException(400, "Nhập vị trí tuyển")
    try:
        qty = max(1, int(b.get("qty") or 1))
    except ValueError:
        raise HTTPException(400, "Số lượng phải là số")
    row = {"title": title[:120], "dept": str(b.get("dept") or "").upper()[:20], "qty": qty, "deadline": _date(b.get("deadline"), "Hạn tuyển"),
           "salary": str(b.get("salary") or "").strip()[:120], "descr": str(b.get("descr") or "").strip()[:4000],
           "status": "closed" if b.get("status") == "closed" else "open", "owner": str(b.get("owner") or user["username"])[:60], "updated": _now()}
    with db.cursor() as con:
        if b.get("id"):
            con.execute(f"UPDATE hr_jobs SET {','.join(k + '=?' for k in row)} WHERE id=?", list(row.values()) + [b["id"]])
            jid = b["id"]
        else:
            row["created"] = row["updated"]
            jid = con.execute(f"INSERT INTO hr_jobs({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).lastrowid
    return {"ok": True, "id": jid}


def _cand_vis(user, c, jobs=None):
    if _hr(user):
        return True
    if not c.get("job_id"):
        return False
    j = (jobs or {}).get(c["job_id"]) or db.one("SELECT dept FROM hr_jobs WHERE id=?", (c["job_id"],))
    return bool(j and _lead_dept(user) and (j["dept"] or "").upper() == _lead_dept(user))


@router.get("/candidates")
def candidates(job: int = None, pool: int = 0, user=Depends(current_user)):
    J = {j["id"]: j for j in db.rows("SELECT id, title, dept FROM hr_jobs")}
    if pool:
        _need_hr(user)
        C = db.rows("SELECT * FROM hr_candidates WHERE pool=1 ORDER BY updated DESC")
    elif job:
        C = db.rows("SELECT * FROM hr_candidates WHERE job_id=? ORDER BY updated DESC", (job,))
    else:
        C = db.rows("SELECT * FROM hr_candidates ORDER BY updated DESC LIMIT 500")
    out = []
    for c in C:
        if not _cand_vis(user, c, J):
            continue
        c["files"] = _j(c["files"], [])
        c["log"] = _j(c["log"], [])
        c["job"] = (J.get(c["job_id"]) or {}).get("title", "")
        out.append(c)
    if job and not out and not _hr(user) and not _job_vis(user, J.get(job, {})):
        raise HTTPException(403, "Bạn không xem được tin tuyển này")
    return {"rows": out, "hr": bool(_hr(user))}


@router.post("/candidate")
async def save_candidate(request: Request, user=Depends(current_user)):
    b = await request.json()
    cid = b.get("id")
    who = user.get("display_name") or user["username"]
    t = _now()
    if cid:
        c = db.one("SELECT * FROM hr_candidates WHERE id=?", (cid,))
        if not c:
            raise HTTPException(404, "Không có ứng viên này")
        if not _cand_vis(user, c):
            raise HTTPException(403, "Bạn không xem được ứng viên này")
        log = _j(c["log"], [])
        # Ghi nhận xét / chấm điểm phỏng vấn (trưởng phòng chỉ làm được việc này)
        if "comment" in b or not _hr(user):
            if not _hr(user) and "comment" not in b and "rating" not in b:
                raise HTTPException(403, "Chỉ HCNS chuyển vòng / sửa ứng viên; trưởng phòng ghi nhận xét và chấm điểm")
            txt = str(b.get("comment") or "").strip()[:1000]
            rt = b.get("rating")
            if not txt and rt in (None, ""):
                raise HTTPException(400, "Nhập nhận xét")
            upd = {"updated": t}
            if rt not in (None, ""):
                upd["rating"] = max(1, min(5, int(rt)))
                txt = (txt + " " if txt else "") + f"(chấm {upd['rating']}/5)"
            log.append({"at": t, "by": who, "text": txt})
            upd["log"] = json.dumps(log[-80:], ensure_ascii=False)
            with db.cursor() as con:
                con.execute(f"UPDATE hr_candidates SET {','.join(k + '=?' for k in upd)} WHERE id=?", list(upd.values()) + [cid])
            return {"ok": True}
        if b.get("delete"):
            with db.cursor() as con:
                con.execute("DELETE FROM hr_candidates WHERE id=?", (cid,))
            return {"ok": True}
        if b.get("stage") and b["stage"] != c["stage"] and len(b) <= 3:
            st = b["stage"]
            if st not in dict(STAGES):
                raise HTTPException(400, "Vòng chưa đúng")
            log.append({"at": t, "by": who, "text": f"Chuyển sang: {dict(STAGES)[st]}" + (f" — {b.get('reason')}" if b.get("reason") else "")})
            pool = 1 if (st == "rejected" and b.get("pool")) else (0 if st != "rejected" else c["pool"])
            with db.cursor() as con:
                con.execute("UPDATE hr_candidates SET stage=?, pool=?, log=?, updated=? WHERE id=?", (st, pool, json.dumps(log[-80:], ensure_ascii=False), t, cid))
            return {"ok": True}
        if b.get("pool") is not None and len(b) <= 3 and "name" not in b:
            log.append({"at": t, "by": who, "text": "Đưa vào kho ứng viên tiềm năng" if b["pool"] else "Bỏ khỏi kho tiềm năng"})
            with db.cursor() as con:
                con.execute("UPDATE hr_candidates SET pool=?, log=?, updated=? WHERE id=?", (1 if b["pool"] else 0, json.dumps(log[-80:], ensure_ascii=False), t, cid))
            return {"ok": True}
    else:
        _need_hr(user)
        log = [{"at": t, "by": who, "text": "Thêm ứng viên"}]
    name = str(b.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Nhập tên ứng viên")
    st = b.get("stage") or "new"
    if st not in dict(STAGES):
        raise HTTPException(400, "Vòng chưa đúng")
    files = [f for f in (b.get("files") or []) if str(f).startswith("/api/files/")][:10]
    iv = str(b.get("interview_at") or "").strip()[:16].replace("T", " ")
    row = {"job_id": b.get("job_id") or None, "name": name[:120], "phone": str(b.get("phone") or "").strip()[:30],
           "email": str(b.get("email") or "").strip()[:120], "birthday": _date(b.get("birthday"), "Ngày sinh"),
           "source": str(b.get("source") or "").strip()[:60], "stage": st, "pool": 1 if b.get("pool") else 0,
           "rating": max(1, min(5, int(b["rating"]))) if b.get("rating") not in (None, "") else None,
           "files": json.dumps(files), "note": str(b.get("note") or "").strip()[:2000], "interview_at": iv or None,
           "interviewer": str(b.get("interviewer") or "").strip()[:120], "updated": t}
    with db.cursor() as con:
        if cid:
            if row["stage"] != c["stage"]:
                log.append({"at": t, "by": who, "text": f"Chuyển sang: {dict(STAGES)[row['stage']]}"})
            if iv and iv != (c["interview_at"] or ""):
                log.append({"at": t, "by": who, "text": f"Hẹn phỏng vấn {iv}" + (f" với {row['interviewer']}" if row["interviewer"] else "")})
            row["log"] = json.dumps(log[-80:], ensure_ascii=False)
            con.execute(f"UPDATE hr_candidates SET {','.join(k + '=?' for k in row)} WHERE id=?", list(row.values()) + [cid])
        else:
            if iv:
                log.append({"at": t, "by": who, "text": f"Hẹn phỏng vấn {iv}"})
            row.update({"log": json.dumps(log, ensure_ascii=False), "created": t, "created_by": user["username"]})
            cid = con.execute(f"INSERT INTO hr_candidates({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).lastrowid
    return {"ok": True, "id": cid}


@router.post("/candidate/{cid}/hire")
async def hire(cid: int, request: Request, user=Depends(current_user)):
    """Ứng viên nhận việc ⇒ tạo hồ sơ nhân sự (trạng thái thử việc) từ thông tin ứng viên."""
    _need_hr(user)
    b = await request.json()
    c = db.one("SELECT * FROM hr_candidates WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404, "Không có ứng viên này")
    if c["profile_id"] and db.one("SELECT 1 FROM hr_profiles WHERE id=?", (c["profile_id"],)):
        return {"ok": True, "profile_id": c["profile_id"], "existed": True}
    j = db.one("SELECT * FROM hr_jobs WHERE id=?", (c["job_id"],)) if c["job_id"] else None
    join = _date(b.get("join_date"), "Ngày vào làm") or _today().isoformat()
    t = _now()
    with db.cursor() as con:
        n = con.execute("SELECT COUNT(*) FROM hr_profiles").fetchone()[0] + 1
        while con.execute("SELECT 1 FROM hr_profiles WHERE code=?", (f"NV{n:03d}",)).fetchone():
            n += 1
        docs = [{"url": f, "label": "CV"} for f in _j(c["files"], [])]
        pid = con.execute("""INSERT INTO hr_profiles(code,name,dept,title,status,join_date,birthday,phone,email,data,docs,created,updated,updated_by)
                             VALUES(?,?,?,?,'probation',?,?,?,?,'{}',?,?,?,?)""",
                          (f"NV{n:03d}", c["name"], (j or {}).get("dept") or "", (j or {}).get("title") or "", join, c["birthday"], c["phone"], c["email"],
                           json.dumps(docs), t, t, user["username"])).lastrowid
        log = _j(c["log"], []) + [{"at": t, "by": user.get("display_name") or user["username"], "text": f"Nhận việc từ {join}, đã tạo hồ sơ nhân sự"}]
        con.execute("UPDATE hr_candidates SET stage='hired', profile_id=?, log=?, updated=? WHERE id=?", (pid, json.dumps(log, ensure_ascii=False), t, cid))
    return {"ok": True, "profile_id": pid}


# ------------------------------------------------------------------ đánh giá định kỳ
def _rank(s):
    return None if s is None else "A" if s >= 90 else "B" if s >= 75 else "C" if s >= 60 else "D"


def _score(form, scores):
    tot = sum(float(c.get("weight") or 0) for c in form) or 1
    got, n = 0.0, 0
    for i, c in enumerate(form):
        v = (scores or {}).get(str(i))
        if v in (None, ""):
            continue
        got += float(c.get("weight") or 0) * float(v) / 5
        n += 1
    return round(got / tot * 100, 1) if n == len(form) and form else None


def _kpi_avg(username, dept, d1, d2):
    """KPI tháng (trang Giao việc & KPI) bình quân các tháng trong kỳ đánh giá."""
    from . import wkgoal
    if not username or not dept:
        return None
    a, b = date.fromisoformat(d1), date.fromisoformat(d2)
    vals, m = [], date(a.year, a.month, 1)
    sysu = {"username": "admin", "role": "admin", "dept": ""}
    while m <= b and len(vals) < 24:
        try:
            r = wkgoal.month(dept=dept, ym=m.strftime("%Y-%m"), user=sysu)
            p = next((x for x in r["people"] if x["username"] == username), None)
            if p and p.get("month") is not None:
                vals.append(min(float(p["month"]), 120.0))
        except Exception:
            pass
        m = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
    return round(sum(vals) / len(vals), 1) if vals else None


def _final(item, rv, form):
    s = _score(form, _j(item.get("mgr"), {}).get("scores")) if item.get("mgr_at") else None
    if s is None and not rv.get("need_mgr", 1):
        s = _score(form, _j(item.get("self"), {}).get("scores"))
    if s is None:
        return None
    k = float(rv.get("kpi_weight") or 0)
    if k and item.get("kpi") is not None:
        s = round(s * (100 - k) / 100 + min(item["kpi"], 100) * k / 100, 1)
    return s


def _item_rights(user, it, rv):
    me = user["username"]
    hr = bool(_hr(user))
    is_self = bool(it.get("username")) and it["username"] == me
    is_rev = (it.get("reviewer") == me) or (not it.get("reviewer") and hr) or (bool(_lead_dept(user)) and (it.get("dept") or "").upper() == _lead_dept(user) and not is_self)
    open_ = rv["status"] == "open"
    return {"view": hr or is_self or is_rev, "self": open_ and is_self and rv.get("self_eval", 1) and it["status"] in ("self", "mgr"),
            "mgr": open_ and (is_rev or hr) and not is_self and it["status"] in ("self", "mgr", "done"), "hr": hr, "is_self": is_self}


def _rv_out(rv):
    rv = dict(rv)
    rv["form"] = _j(rv["form"], DEFAULT_FORM)
    return rv


@router.get("/reviews")
def reviews(user=Depends(current_user)):
    hr = bool(_hr(user))
    R = [_rv_out(r) for r in db.rows("SELECT * FROM hr_reviews ORDER BY d2 DESC, id DESC")]
    P = {p["id"]: p for p in db.rows("SELECT id, dept FROM hr_profiles")}
    out = []
    for r in R:
        items = db.rows("SELECT * FROM hr_review_items WHERE review_id=?", (r["id"],))
        for it in items:
            it["dept"] = (P.get(it["profile_id"]) or {}).get("dept") or ""
        mine = [it for it in items if _item_rights(user, it, r)["view"]]
        if not hr and not mine:
            continue
        r["n"] = len(items)
        r["n_self"] = sum(1 for it in items if it["self_at"])
        r["n_done"] = sum(1 for it in items if it["status"] == "done")
        r["todo"] = sum(1 for it in mine if (_item_rights(user, it, r)["self"] and not it["self_at"]) or
                        (_item_rights(user, it, r)["mgr"] and not it["mgr_at"] and not _item_rights(user, it, r)["is_self"]))
        out.append(r)
    return {"rows": out, "hr": hr, "default_form": DEFAULT_FORM}


@router.post("/review")
async def save_review(request: Request, user=Depends(current_user)):
    _need_hr(user)
    b = await request.json()
    if b.get("delete") and b.get("id"):
        with db.cursor() as con:
            con.execute("DELETE FROM hr_review_items WHERE review_id=?", (b["id"],))
            con.execute("DELETE FROM hr_reviews WHERE id=?", (b["id"],))
        return {"ok": True}
    if b.get("id") and b.get("status") in ("open", "closed") and "name" not in b:
        with db.cursor() as con:
            con.execute("UPDATE hr_reviews SET status=? WHERE id=?", (b["status"], b["id"]))
        return {"ok": True}
    name = str(b.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Nhập tên kỳ đánh giá")
    d1, d2 = _date(b.get("d1"), "Từ ngày"), _date(b.get("d2"), "Đến ngày")
    if not d1 or not d2 or d2 < d1:
        raise HTTPException(400, "Chọn khoảng thời gian đánh giá")
    form = []
    for c in b.get("form") or []:
        n = str(c.get("name") or "").strip()
        if n:
            try:
                w = max(0.0, float(c.get("weight") or 0))
            except ValueError:
                raise HTTPException(400, "Trọng số phải là số")
            form.append({"name": n[:120], "weight": w, "desc": str(c.get("desc") or "").strip()[:300]})
    if not form or not sum(c["weight"] for c in form):
        raise HTTPException(400, "Thêm ít nhất 1 tiêu chí có trọng số")
    try:
        kw = max(0.0, min(100.0, float(b.get("kpi_weight") or 0)))
    except ValueError:
        raise HTTPException(400, "Tỷ trọng KPI phải là số")
    row = {"name": name[:120], "d1": d1, "d2": d2, "form": json.dumps(form, ensure_ascii=False), "self_eval": 1 if b.get("self_eval", True) else 0,
           "need_mgr": 1 if b.get("need_mgr", True) else 0, "kpi_weight": kw, "deadline": _date(b.get("deadline"), "Hạn hoàn thành")}
    ids = [int(x) for x in (b.get("people") or [])]
    acc = {p["username"]: p for p in work.people()}
    t = _now()
    with db.cursor() as con:
        if b.get("id"):
            rid = b["id"]
            con.execute(f"UPDATE hr_reviews SET {','.join(k + '=?' for k in row)} WHERE id=?", list(row.values()) + [rid])
        else:
            row.update({"status": "open", "created": t, "created_by": user["username"]})
            rid = con.execute(f"INSERT INTO hr_reviews({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).lastrowid
        have = {r[0] for r in con.execute("SELECT profile_id FROM hr_review_items WHERE review_id=?", (rid,))}
        for pid in ids:
            if pid in have:
                continue
            p = con.execute("SELECT * FROM hr_profiles WHERE id=?", (pid,)).fetchone()
            if not p:
                continue
            rev = p["manager"] or next((u for u, a in acc.items() if a["manager"] and (a["dept"] or "").upper() == (p["dept"] or "").upper()
                                        and u != p["username"]), "")
            st = "self" if row["self_eval"] and p["username"] else "mgr"
            con.execute("""INSERT INTO hr_review_items(review_id,profile_id,username,reviewer,status,kpi,updated) VALUES(?,?,?,?,?,?,?)""",
                        (rid, pid, p["username"] or "", rev, st, _kpi_avg(p["username"], (p["dept"] or "").upper(), d1, d2) if kw else None, t))
        if b.get("remove"):
            q = ",".join("?" * len(b["remove"]))
            con.execute(f"DELETE FROM hr_review_items WHERE review_id=? AND profile_id IN ({q})", [rid] + [int(x) for x in b["remove"]])
    return {"ok": True, "id": rid}


@router.get("/review/{rid}")
def review(rid: int, user=Depends(current_user)):
    rv = db.one("SELECT * FROM hr_reviews WHERE id=?", (rid,))
    if not rv:
        raise HTTPException(404, "Không có kỳ đánh giá này")
    rv = _rv_out(rv)
    P = {p["id"]: p for p in db.rows("SELECT id, code, name, dept, title, username FROM hr_profiles")}
    names = work._names()
    items = []
    for it in db.rows("SELECT * FROM hr_review_items WHERE review_id=? ORDER BY id", (rid,)):
        p = P.get(it["profile_id"]) or {}
        it.update({"name": p.get("name", "?"), "code": p.get("code", ""), "dept": p.get("dept") or "", "title": p.get("title") or ""})
        r = _item_rights(user, it, rv)
        if not r["view"]:
            continue
        it["can"] = r
        it["self"], it["mgr"] = _j(it["self"], {}), _j(it["mgr"], {})
        if r["is_self"] and not r["hr"] and it["status"] != "done":
            it["mgr"] = {}           # chưa chốt thì người được đánh giá chưa xem điểm của quản lý
        it["self_score"] = _score(rv["form"], it["self"].get("scores"))
        it["mgr_score"] = _score(rv["form"], it["mgr"].get("scores")) if it["mgr"] else None
        it["reviewer_name"] = names.get(it["reviewer"], it["reviewer"]) if it["reviewer"] else "HCNS"
        items.append(it)
    if not items and not _hr(user):
        raise HTTPException(403, "Bạn không có trong kỳ đánh giá này")
    return {"review": rv, "items": items, "hr": bool(_hr(user)),
            "people": [{"id": p["id"], "name": p["name"], "dept": p["dept"]} for p in db.rows("SELECT id, name, dept FROM hr_profiles WHERE status<>'left' ORDER BY dept, name")] if _hr(user) else []}


@router.post("/review_item/{iid}")
async def review_item(iid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    it = db.one("SELECT * FROM hr_review_items WHERE id=?", (iid,))
    if not it:
        raise HTTPException(404, "Không có phiếu này")
    rv = _rv_out(db.one("SELECT * FROM hr_reviews WHERE id=?", (it["review_id"],)))
    p = db.one("SELECT dept FROM hr_profiles WHERE id=?", (it["profile_id"],)) or {}
    it["dept"] = p.get("dept") or ""
    r = _item_rights(user, it, rv)
    act = b.get("act")
    t = _now()
    form = rv["form"]

    def scores():
        out = {}
        for i in range(len(form)):
            v = (b.get("scores") or {}).get(str(i))
            if v in (None, ""):
                raise HTTPException(400, f"Chấm đủ tiêu chí “{form[i]['name']}”")
            v = float(v)
            if not 1 <= v <= 5:
                raise HTTPException(400, "Điểm từ 1 đến 5")
            out[str(i)] = v
        return out
    upd = {"updated": t}
    if act == "self":
        if not r["self"]:
            raise HTTPException(403, "Phiếu này không còn tự đánh giá được")
        upd.update({"self": json.dumps({"scores": scores(), "comment": str(b.get("comment") or "")[:2000],
                                        "plan": str(b.get("plan") or "")[:2000]}, ensure_ascii=False), "self_at": t,
                    "status": "mgr" if rv.get("need_mgr", 1) else "done"})
    elif act == "mgr":
        if not r["mgr"]:
            raise HTTPException(403, "Bạn không chấm được phiếu này")
        upd.update({"mgr": json.dumps({"scores": scores(), "comment": str(b.get("comment") or "")[:2000], "by": user["username"],
                                       "by_name": user.get("display_name") or user["username"]}, ensure_ascii=False),
                    "mgr_at": t, "status": "done"})
    elif act == "reopen":
        if not r["hr"]:
            raise HTTPException(403, "Chỉ HCNS mở lại được phiếu")
        upd.update({"status": "self" if rv.get("self_eval", 1) and it["username"] else "mgr", "mgr_at": None, "self_at": None if b.get("all") else it["self_at"]})
        if b.get("all"):
            upd["self"] = None
        upd["mgr"] = None
    elif act == "reviewer":
        if not r["hr"]:
            raise HTTPException(403, "Chỉ HCNS đổi người đánh giá")
        upd["reviewer"] = str(b.get("reviewer") or "")[:60]
    elif act == "kpi":
        if not r["hr"]:
            raise HTTPException(403, "Chỉ HCNS cập nhật KPI")
        pp = db.one("SELECT username, dept FROM hr_profiles WHERE id=?", (it["profile_id"],)) or {}
        upd["kpi"] = _kpi_avg(pp.get("username"), (pp.get("dept") or "").upper(), rv["d1"], rv["d2"])
    elif act == "note":
        if not r["hr"]:
            raise HTTPException(403, "Chỉ HCNS ghi kết luận")
        upd["final_note"] = str(b.get("note") or "")[:2000]
    else:
        raise HTTPException(400, "Thao tác chưa đúng")
    with db.cursor() as con:
        con.execute(f"UPDATE hr_review_items SET {','.join(k + '=?' for k in upd)} WHERE id=?", list(upd.values()) + [iid])
        cur = dict(con.execute("SELECT * FROM hr_review_items WHERE id=?", (iid,)).fetchone())
        s = _final(cur, rv, form)
        con.execute("UPDATE hr_review_items SET score=?, rank=? WHERE id=?", (s, _rank(s), iid))
    return {"ok": True, "score": s, "rank": _rank(s)}
