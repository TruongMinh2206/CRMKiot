"""Bảng công & lịch làm việc (phòng HCNS quản lý).

- Mỗi người xem lịch ca, giờ vào / ra, đi muộn / về sớm, làm thêm, ngày nghỉ và tổng công của chính mình; gửi đơn
  (nghỉ phép, nghỉ nửa ngày, nghỉ không lương, công tác, xin đi muộn / về sớm, quên chấm công).
- HCNS (và Ban giám đốc, Quản trị) xem bảng công cả công ty, sửa từng ô, duyệt đơn, nhập file chấm công xuất từ
  KiotViet (Nhân viên → Bảng chấm công → ⋯ → Chi tiết chấm công), quản lý ca làm, danh sách nhân sự và ngày lễ.

Ngày không có dòng trong ts_days được tính theo ca mặc định + ngày làm trong tuần của từng người.
"""
import base64
import calendar
import csv
import io
import json
import re
import unicodedata
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db
from .main_auth import current_user, is_admin
from .work import now

router = APIRouter(prefix="/api/ts")

KINDS = {"P": "Nghỉ phép", "P2": "Nghỉ nửa ngày (phép)", "KL": "Nghỉ không lương", "KP": "Nghỉ không phép",
         "CT": "Công tác", "L": "Nghỉ lễ", "OFF": "Ngày nghỉ (không xếp ca)"}
REQ_KINDS = {"P": "Nghỉ phép", "P2": "Nghỉ nửa ngày", "KL": "Nghỉ không lương", "CT": "Công tác",
             "LATE": "Xin đi muộn", "EARLY": "Xin về sớm", "FIX": "Quên chấm công"}
DOW = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
REQ_REG = {"P": "P", "KL": "N", "CT": "CT"}      # đơn đã duyệt → mã đăng ký lịch làm


def seed():
    with db.cursor() as con:
        if not con.execute("SELECT COUNT(*) FROM ts_shifts").fetchone()[0]:
            con.execute("INSERT INTO ts_shifts(name,start,end,active) VALUES('Ca Hành Chính','08:00','17:30',1)")


def mgr(user):
    return is_admin(user) or user.get("role") in ("bgd", "hcns", "hcns_lead") or (user.get("dept") or "").upper() == "HCNS"


def _need_mgr(user):
    if not mgr(user):
        raise HTTPException(403, "Chỉ phòng HCNS / Ban giám đốc được thao tác")


def _norm(s):
    s = unicodedata.normalize("NFD", str(s or "")).replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _hm(s, label="giờ"):
    s = (s or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{1,2})[:hH.](\d{2})", s)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise HTTPException(400, f"{label} chưa đúng (dạng 08:05)")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _min(s):
    return int(s[:2]) * 60 + int(s[3:5]) if s else None


def _month(month):
    t = now().date()
    try:
        y, m = (int(x) for x in (month or "").split("-")[:2])
        d1 = date(y, m, 1)
    except ValueError:
        d1 = t.replace(day=1)
    return d1, d1.replace(day=calendar.monthrange(d1.year, d1.month)[1])


def _person_of(user):
    return db.one("SELECT * FROM ts_people WHERE username=? AND active=1", (user["username"],))


def _ctx(d1, d2, pids=None):
    shifts = {s["id"]: s for s in db.rows("SELECT * FROM ts_shifts")}
    hol = {h["d"]: h["name"] for h in db.rows("SELECT * FROM ts_holidays WHERE d BETWEEN ? AND ?", (d1.isoformat(), d2.isoformat()))}
    q = "SELECT * FROM ts_days WHERE d BETWEEN ? AND ?"
    p = [d1.isoformat(), d2.isoformat()]
    if pids is not None:
        q += f" AND person_id IN ({','.join('?' * len(pids)) or 'NULL'})"
        p += list(pids)
    days = {(r["person_id"], r["d"]): r for r in db.rows(q, p)}
    rq = "SELECT person_id, d, code FROM ts_reg" + q[len("SELECT * FROM ts_days"):]
    reg = {(r["person_id"], r["d"]): r["code"] for r in db.rows(rq, p)}
    grace = int(db.get_meta("ts_grace", "0") or 0)
    return shifts, hol, days, grace, reg


# Lịch đăng ký (ts_reg) đọc vào bảng công khi ngày đó HCNS chưa đặt loại ngày (sửa tay / đơn đã duyệt luôn được ưu tiên):
REG_OFF = ("NT", "NB", "OF")                 # ngày nghỉ: không xếp ca, không báo "Chưa chấm công"
REG_AWAY = ("ON", "T", "CT", "CTT", "KK")    # làm ở nơi khác, không cần chấm công: công theo bảng REG
REG_HALF = ("S", "C", "PS", "PC")            # làm nửa ngày: không tính đi muộn / về sớm
REG_LEAVE = {"N": "unpaid", "P": "leave", "Ô": "leave", "CĐ": "leave", "TS": "leave", "L": "holiday"}   # nghỉ cả ngày


def calc(person, d, row, shifts, hol, grace, today, reg=None):
    """Một ngày của một người → trạng thái, công, phút đi muộn / về sớm / làm thêm.
    reg = mã đăng ký lịch làm của ngày đó (nếu có)."""
    row = row or {}
    ds = d.isoformat()
    kind = row.get("kind") or ""
    reg = reg if reg in REG and not kind else None
    sid = row.get("shift_id") or person.get("shift_id")
    work_day = str(d.isoweekday()) in (person.get("workdays") or "123456") or reg == "F"     # đăng ký F ngày nghỉ = đi làm
    scheduled = bool(sid) and (bool(row.get("shift_id")) or (work_day and ds not in hol)) and kind != "OFF" and reg not in REG_OFF
    sh = shifts.get(sid) if scheduled else None
    cin, cout = row.get("cin"), row.get("cout")
    ex = row.get("excuse") or ""
    o = {"d": ds, "dow": DOW[d.weekday()], "kind": kind, "cin": cin, "cout": cout, "note": row.get("note") or "",
         "excuse": ex, "shift": ({"id": sh["id"], "name": sh["name"], "start": sh["start"], "end": sh["end"]} if sh else None),
         "holiday": hol.get(ds), "work": 0.0, "leave": 0.0, "late": 0, "early": 0, "ot": 0, "ot_before": 0, "ot_after": 0,
         "state": "", "label": "", "edited": bool(row)}
    if cin and cout and sh:
        s, e, a, b = _min(sh["start"]), _min(sh["end"]), _min(cin), _min(cout)
        late, early = max(0, a - s - grace), max(0, e - b)
        o["late"] = 0 if "late" in ex else late
        o["early"] = 0 if "early" in ex else early
        o["ot_before"], o["ot_after"] = max(0, s - a), max(0, b - e)
        o["ot"] = o["ot_before"] + o["ot_after"]
        o["work"] = 1.0 if (min(b, e) - max(a, s)) >= (e - s) / 2 else 0.5
    elif cin and cout:                                   # làm ngoài ca (ngày nghỉ / chưa xếp ca)
        o["work"] = 1.0
        o["ot"] = max(0, _min(cout) - _min(cin))
    o["reg"] = reg or ""
    if reg:
        name = REG[reg][0]
        if reg in REG_AWAY:
            o.update(state="trip", label=name, code=reg, work=float(REG[reg][1]), late=0, early=0)
            return o
        if reg in REG_LEAVE and not (cin or cout):
            o.update(state=REG_LEAVE[reg], label=name, code=reg, work=0.0, leave=1.0 if reg == "P" else 0.0)
            return o
        if reg in REG_HALF:
            paid = reg in ("PS", "PC")
            o.update(late=0, early=0, leave=0.5 if paid else 0.0, code=reg)
            if cin and cout:
                o.update(work=0.5, state="leave" if paid else "ok", label=name)
                return o
            if paid and not cin and not cout:
                o.update(work=0.0, state="leave", label=name)
                return o
    if kind == "P":
        o.update(leave=1.0, work=0.0, state="leave", label="Nghỉ phép")
    elif kind == "P2":
        o.update(leave=0.5, work=min(o["work"], 0.5) if cin or cout else 0.0, state="leave", label="Nghỉ nửa ngày")
        o["late"] = o["early"] = 0
    elif kind == "KL":
        o.update(state="unpaid", label="Nghỉ không lương", work=0.0)
    elif kind == "KP":
        o.update(state="absent", label="Nghỉ không phép", work=0.0)
    elif kind == "CT":
        o.update(state="trip", label="Công tác", work=1.0, late=0, early=0)
    elif kind == "L" or (o["holiday"] and not (cin or cout)):
        o.update(state="holiday", label=o["holiday"] or "Nghỉ lễ", work=0.0)
    elif cin and cout:
        bad = o["late"] or o["early"]
        o["state"] = "late" if bad else "ok"
        o["label"] = ", ".join(x for x in (f"Đi muộn {o['late']}p" if o["late"] else "", f"Về sớm {o['early']}p" if o["early"] else "") if x) or "Đúng giờ"
        if not sh:
            o.update(state="extra", label="Làm ngày nghỉ")
    elif cin or cout:
        o.update(state="missing", label="Chấm công thiếu" if d < today else "Đang làm")
        if d == today and cin and sh:
            o["late"] = 0 if "late" in ex else max(0, _min(cin) - _min(sh["start"]) - grace)
    elif not sh:
        o.update(state="off", label="Nghỉ")
    elif d > today:
        o.update(state="future", label=sh["name"])
    elif d == today:
        o.update(state="today", label="Chưa chấm công")
    else:
        o.update(state="none", label="Chưa chấm công")
    if (reg in REG_OFF and o["state"] == "off") or (reg in REG_HALF and o["state"] == "future"):
        o.update(label=REG[reg][0], code=reg)
    return o


def _sum(days):
    t = {"work": 0.0, "leave": 0.0, "late_n": 0, "late": 0, "early_n": 0, "early": 0, "ot": 0, "missing": 0, "none": 0,
         "unpaid": 0, "absent": 0, "trip": 0, "holiday": 0, "planned": 0}
    for o in days:
        t["work"] += o["work"]
        t["leave"] += o["leave"]
        t["ot"] += o["ot"]
        if o["late"]:
            t["late_n"] += 1
            t["late"] += o["late"]
        if o["early"]:
            t["early_n"] += 1
            t["early"] += o["early"]
        for k in ("missing", "none", "unpaid", "absent", "trip", "holiday"):
            if o["state"] == k:
                t[k] += 1
        if o["shift"] and o["state"] not in ("holiday",):
            t["planned"] += 1
    return t


def _leave_year(pid, year):
    """Ngày phép năm đã dùng: loại ngày P / P2 trên bảng công + phép đăng ký trên lịch làm (P, PS, PC) ở ngày chưa đặt loại ngày."""
    r = db.one("SELECT SUM(CASE kind WHEN 'P' THEN 1 WHEN 'P2' THEN 0.5 ELSE 0 END) n FROM ts_days WHERE person_id=? AND d LIKE ?",
               (pid, f"{year}-%"))
    g = db.one("""SELECT SUM(CASE r.code WHEN 'P' THEN 1 WHEN 'PS' THEN 0.5 WHEN 'PC' THEN 0.5 ELSE 0 END) n FROM ts_reg r
                  LEFT JOIN ts_days t ON t.person_id=r.person_id AND t.d=r.d
                  WHERE r.person_id=? AND r.d LIKE ? AND COALESCE(t.kind,'')=''""", (pid, f"{year}-%"))
    return ((r or {}).get("n") or 0) + ((g or {}).get("n") or 0)


def person_month(person, d1, d2):
    shifts, hol, rows, grace, reg = _ctx(d1, d2, [person["id"]])
    today = now().date()
    out = []
    d = d1
    while d <= d2:
        k = (person["id"], d.isoformat())
        out.append(calc(person, d, rows.get(k), shifts, hol, grace, today, reg.get(k)))
        d += timedelta(days=1)
    return out


@router.get("")
def view(month: str = None, person: int = None, user=Depends(current_user)):
    d1, d2 = _month(month)
    me = _person_of(user)
    p = me
    if person and (not me or person != me["id"]):
        _need_mgr(user)
        p = db.one("SELECT * FROM ts_people WHERE id=?", (person,))
    res = {"mgr": mgr(user), "month": d1.isoformat()[:7], "me": me, "person": p, "today": now().date().isoformat(),
           "kinds": KINDS, "req_kinds": REQ_KINDS}
    if mgr(user):
        res["people"] = db.rows("SELECT id,name,username,active FROM ts_people ORDER BY active DESC, position, name")
        res["pending"] = db.one("SELECT COUNT(*) n FROM ts_requests WHERE status='pending'")["n"]
    if not p:
        return res
    days = person_month(p, d1, d2)
    res["days"] = days
    res["total"] = _sum(days)
    res["leave_year"] = {"used": _leave_year(p["id"], d1.year), "quota": p.get("leave_quota") or 12}
    res["requests"] = db.rows("""SELECT * FROM ts_requests WHERE person_id=? AND d1<=? AND COALESCE(d2,d1)>=? ORDER BY d1""",
                              (p["id"], d2.isoformat(), d1.isoformat()))
    res["shifts"] = db.rows("SELECT * FROM ts_shifts WHERE active=1 ORDER BY start")
    return res


@router.get("/grid")
def grid(month: str = None, user=Depends(current_user)):
    _need_mgr(user)
    d1, d2 = _month(month)
    people = db.rows("SELECT * FROM ts_people WHERE active=1 ORDER BY position, name")
    shifts, hol, rows, grace, reg = _ctx(d1, d2)
    today = now().date()
    out = []
    for p in people:
        days = []
        d = d1
        while d <= d2:
            k = (p["id"], d.isoformat())
            days.append(calc(p, d, rows.get(k), shifts, hol, grace, today, reg.get(k)))
            d += timedelta(days=1)
        out.append({"id": p["id"], "name": p["name"], "username": p["username"], "days": days, "total": _sum(days)})
    return {"month": d1.isoformat()[:7], "people": out, "holidays": hol,
            "shifts": db.rows("SELECT * FROM ts_shifts ORDER BY active DESC, start"), "kinds": KINDS,
            "pending": db.one("SELECT COUNT(*) n FROM ts_requests WHERE status='pending'")["n"]}


def _upsert(con, pid, d, by, **f):
    cur = con.execute("SELECT * FROM ts_days WHERE person_id=? AND d=?", (pid, d)).fetchone()
    cur = dict(cur) if cur else {"person_id": pid, "d": d}
    cur.update(f)
    cur["updated_by"], cur["updated"] = by, now().isoformat(timespec="seconds")
    if not any(cur.get(k) for k in ("shift_id", "cin", "cout", "kind", "note", "excuse")):
        con.execute("DELETE FROM ts_days WHERE person_id=? AND d=?", (pid, d))
        return
    con.execute("""INSERT INTO ts_days(person_id,d,shift_id,cin,cout,kind,note,excuse,source,updated_by,updated)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(person_id,d) DO UPDATE SET shift_id=excluded.shift_id, cin=excluded.cin,
                   cout=excluded.cout, kind=excluded.kind, note=excluded.note, excuse=excluded.excuse, source=excluded.source,
                   updated_by=excluded.updated_by, updated=excluded.updated""",
                (pid, d, cur.get("shift_id"), cur.get("cin"), cur.get("cout"), cur.get("kind") or "", cur.get("note") or "",
                 cur.get("excuse") or "", cur.get("source") or "hand", by, cur["updated"]))


def _date(s, label="Ngày"):
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        raise HTTPException(400, f"{label} chưa đúng")


@router.post("/day")
async def set_day(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await request.json()
    pid = int(b.get("person_id") or 0)
    p = db.one("SELECT * FROM ts_people WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404, "Không thấy nhân sự")
    d = _date(b.get("d")).isoformat()
    kind = b.get("kind") or ""
    if kind and kind not in KINDS:
        raise HTTPException(400, "Loại ngày không hợp lệ")
    with db.cursor() as con:
        _upsert(con, pid, d, user["username"], shift_id=int(b["shift_id"]) if b.get("shift_id") else None,
                cin=_hm(b.get("cin"), "Giờ vào"), cout=_hm(b.get("cout"), "Giờ ra"), kind=kind,
                note=(b.get("note") or "").strip()[:300], excuse=b.get("excuse") or "", source="hand")
    request.state.live = {"text": f"{user['display_name']} sửa bảng công {p['name']} ngày {d[8:10]}/{d[5:7]}", "target": p["username"]}
    return {"ok": True}


@router.post("/bulk")
async def bulk(request: Request, user=Depends(current_user)):
    """Đặt cùng một loại ngày / ca cho nhiều người trong một khoảng ngày (vd. nghỉ lễ, đổi ca cả tháng)."""
    _need_mgr(user)
    b = await request.json()
    d1, d2 = _date(b.get("d1"), "Từ ngày"), _date(b.get("d2") or b.get("d1"), "Đến ngày")
    if d2 < d1 or (d2 - d1).days > 62:
        raise HTTPException(400, "Khoảng ngày không hợp lệ (tối đa 2 tháng)")
    ids = [int(x) for x in (b.get("people") or [])]
    if not ids:
        raise HTTPException(400, "Chưa chọn nhân sự")
    kind = b.get("kind") or ""
    sid = int(b["shift_id"]) if b.get("shift_id") else None
    only_work = bool(b.get("only_workdays"))
    n = 0
    with db.cursor() as con:
        people = {r["id"]: dict(r) for r in con.execute(f"SELECT * FROM ts_people WHERE id IN ({','.join('?' * len(ids))})", ids)}
        for pid, p in people.items():
            d = d1
            while d <= d2:
                if not only_work or str(d.isoweekday()) in (p.get("workdays") or "123456"):
                    f = {"kind": kind if kind != "-" else ""}
                    if "shift_id" in b:
                        f["shift_id"] = sid
                    _upsert(con, pid, d.isoformat(), user["username"], **f)
                    n += 1
                d += timedelta(days=1)
    request.state.live = {"text": f"{user['display_name']} cập nhật bảng công ({n} ngày)"}
    return {"ok": True, "n": n}


# ---------------------------------------------------------------------------
# Nhân sự, ca làm, ngày lễ
# ---------------------------------------------------------------------------
@router.get("/setup")
def setup(user=Depends(current_user)):
    _need_mgr(user)
    return {"people": db.rows("SELECT * FROM ts_people ORDER BY active DESC, position, name"),
            "shifts": db.rows("SELECT * FROM ts_shifts ORDER BY active DESC, start"),
            "holidays": db.rows("SELECT * FROM ts_holidays WHERE d >= ? ORDER BY d", (f"{now().year - 1}-01-01",)),
            "users": db.rows("""SELECT username, display_name, dept, role FROM crm_users WHERE COALESCE(active,1)=1
                                 AND username NOT IN (SELECT username FROM ts_people WHERE username IS NOT NULL) ORDER BY dept, display_name"""),
            "grace": int(db.get_meta("ts_grace", "0") or 0)}


@router.post("/people")
async def save_person(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await request.json()
    name = (b.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Thiếu tên")
    wd = "".join(sorted(set(c for c in str(b.get("workdays") or "123456") if c in "1234567")))
    un = (b.get("username") or "").strip() or None
    vals = (name, un, int(b["shift_id"]) if b.get("shift_id") else None, wd, 1 if b.get("active", 1) else 0,
            (b.get("kiot_name") or "").strip(), float(b.get("leave_quota") or 12), (b.get("dept") or "").strip())
    with db.cursor() as con:
        if un and con.execute("SELECT 1 FROM ts_people WHERE username=? AND id<>?", (un, int(b.get("id") or 0))).fetchone():
            raise HTTPException(400, "Tài khoản này đã gắn với người khác")
        if b.get("id"):
            con.execute("UPDATE ts_people SET name=?,username=?,shift_id=?,workdays=?,active=?,kiot_name=?,leave_quota=?,dept=? WHERE id=?",
                        vals + (int(b["id"]),))
        else:
            con.execute("INSERT INTO ts_people(name,username,shift_id,workdays,active,kiot_name,leave_quota,dept) VALUES(?,?,?,?,?,?,?,?)", vals)
    return {"ok": True}


@router.post("/people/add_users")
async def add_users(request: Request, user=Depends(current_user)):
    """Thêm nhanh các tài khoản CRM vào bảng công (ca mặc định = ca đầu tiên, làm T2–T7)."""
    _need_mgr(user)
    b = await request.json()
    names = b.get("usernames") or []
    sh = db.one("SELECT id FROM ts_shifts WHERE active=1 ORDER BY id")
    n = 0
    with db.cursor() as con:
        for un in names:
            u = con.execute("SELECT username, display_name, dept FROM crm_users WHERE username=?", (un,)).fetchone()
            if not u or con.execute("SELECT 1 FROM ts_people WHERE username=?", (un,)).fetchone():
                continue
            con.execute("INSERT INTO ts_people(name,username,shift_id,workdays,active,kiot_name,leave_quota,dept) VALUES(?,?,?,?,1,'',12,?)",
                        (u["display_name"] or un, un, sh["id"] if sh else None, "123456", u["dept"] or ""))
            n += 1
    return {"ok": True, "n": n}


@router.post("/shift")
async def save_shift(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await request.json()
    name = (b.get("name") or "").strip()
    s, e = _hm(b.get("start"), "Giờ bắt đầu"), _hm(b.get("end"), "Giờ kết thúc")
    if not name or not s or not e:
        raise HTTPException(400, "Cần tên ca, giờ bắt đầu và kết thúc")
    with db.cursor() as con:
        if b.get("id"):
            con.execute("UPDATE ts_shifts SET name=?,start=?,end=?,active=? WHERE id=?", (name, s, e, 1 if b.get("active", 1) else 0, int(b["id"])))
        else:
            con.execute("INSERT INTO ts_shifts(name,start,end,active) VALUES(?,?,?,1)", (name, s, e))
    return {"ok": True}


@router.post("/holiday")
async def save_holiday(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await request.json()
    d1 = _date(b.get("d"))
    d2 = _date(b.get("d2") or b.get("d"))
    with db.cursor() as con:
        d = d1
        while d <= d2 and (d - d1).days < 40:
            if b.get("remove"):
                con.execute("DELETE FROM ts_holidays WHERE d=?", (d.isoformat(),))
            else:
                con.execute("INSERT OR REPLACE INTO ts_holidays(d,name) VALUES(?,?)", (d.isoformat(), (b.get("name") or "Nghỉ lễ").strip()[:60]))
                # lịch làm CRM tự điền trước khi có ngày lễ này → đổi thành L (ô người dùng tự đăng ký thì giữ nguyên)
                con.execute("UPDATE ts_reg SET code='L' WHERE d=? AND updated_by='Tự động'", (d.isoformat(),))
            d += timedelta(days=1)
    return {"ok": True}


@router.post("/settings")
async def save_settings(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await request.json()
    db.set_meta("ts_grace", str(max(0, min(60, int(b.get("grace") or 0)))))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Đơn từ
# ---------------------------------------------------------------------------
@router.get("/requests")
def requests_list(status: str = "", mine: int = 0, user=Depends(current_user)):
    q = "SELECT r.*, p.name person_name, p.username person_user FROM ts_requests r JOIN ts_people p ON p.id=r.person_id WHERE 1=1"
    a = []
    if mine or not mgr(user):
        me = _person_of(user)
        if not me:
            return []
        q += " AND r.person_id=?"
        a.append(me["id"])
    if status:
        q += " AND r.status=?"
        a.append(status)
    return db.rows(q + " ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END, r.created DESC LIMIT 300", a)


@router.post("/request")
async def new_request(request: Request, user=Depends(current_user)):
    b = await request.json()
    kind = b.get("kind")
    if kind not in REQ_KINDS:
        raise HTTPException(400, "Chọn loại đơn")
    if b.get("person_id") and mgr(user):
        p = db.one("SELECT * FROM ts_people WHERE id=?", (int(b["person_id"]),))
    else:
        p = _person_of(user)
    if not p:
        raise HTTPException(400, "Anh/chị chưa có trong bảng công — nhờ phòng HCNS thêm vào")
    d1 = _date(b.get("d1"), "Từ ngày")
    d2 = _date(b.get("d2") or b.get("d1"), "Đến ngày") if kind in ("P", "KL", "CT") else d1
    if d2 < d1 or (d2 - d1).days > 31:
        raise HTTPException(400, "Khoảng ngày không hợp lệ (tối đa 31 ngày)")
    t1, t2 = _hm(b.get("t1"), "Giờ"), _hm(b.get("t2"), "Giờ")
    if kind == "FIX" and not (t1 or t2):
        raise HTTPException(400, "Nhập giờ vào hoặc giờ ra cần bổ sung")
    reason = (b.get("reason") or "").strip()[:500]
    if not reason:
        raise HTTPException(400, "Ghi lý do")
    with db.cursor() as con:
        con.execute("""INSERT INTO ts_requests(person_id,kind,d1,d2,t1,t2,reason,status,created_by,created) VALUES(?,?,?,?,?,?,?,'pending',?,?)""",
                    (p["id"], kind, d1.isoformat(), d2.isoformat(), t1, t2, reason, user["username"], now().isoformat(timespec="seconds")))
    rng = f"{d1:%d/%m}" + (f"–{d2:%d/%m}" if d2 != d1 else "")
    request.state.live = {"text": f"{p['name']} gửi đơn {REQ_KINDS[kind].lower()} {rng}"}
    return {"ok": True}


def _apply(con, r, by):
    d1, d2 = date.fromisoformat(r["d1"]), date.fromisoformat(r["d2"] or r["d1"])
    p = dict(con.execute("SELECT * FROM ts_people WHERE id=?", (r["person_id"],)).fetchone())
    d = d1
    while d <= d2:
        ds = d.isoformat()
        if r["kind"] in ("P", "KL", "CT", "P2"):
            if r["kind"] == "P2" or str(d.isoweekday()) in (p.get("workdays") or "123456"):
                _upsert(con, p["id"], ds, by, kind=r["kind"], note=f"Đơn #{r['id']}")
                if r["kind"] in REQ_REG:            # lịch đăng ký đổi theo đơn đã duyệt (nửa ngày: không rõ sáng / chiều nên giữ nguyên)
                    con.execute("""INSERT INTO ts_reg(person_id,d,code,updated_by,updated) VALUES(?,?,?,?,?)
                                   ON CONFLICT(person_id,d) DO UPDATE SET code=excluded.code, updated_by=excluded.updated_by, updated=excluded.updated""",
                                (p["id"], ds, REQ_REG[r["kind"]], by, now().isoformat(timespec="minutes")))
        else:
            cur = con.execute("SELECT * FROM ts_days WHERE person_id=? AND d=?", (p["id"], ds)).fetchone()
            cur = dict(cur) if cur else {}
            if r["kind"] == "LATE":
                _upsert(con, p["id"], ds, by, excuse=",".join(sorted(set(filter(None, (cur.get("excuse") or "").split(",") + ["late"])))))
            elif r["kind"] == "EARLY":
                _upsert(con, p["id"], ds, by, excuse=",".join(sorted(set(filter(None, (cur.get("excuse") or "").split(",") + ["early"])))))
            elif r["kind"] == "FIX":
                f = {}
                if r["t1"]:
                    f["cin"] = r["t1"]
                if r["t2"]:
                    f["cout"] = r["t2"]
                _upsert(con, p["id"], ds, by, **f)
        d += timedelta(days=1)


@router.post("/request/{rid}")
async def act_request(rid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    act = b.get("action")
    r = db.one("SELECT r.*, p.name person_name, p.username person_user FROM ts_requests r JOIN ts_people p ON p.id=r.person_id WHERE r.id=?", (rid,))
    if not r:
        raise HTTPException(404, "Không thấy đơn")
    if act == "cancel":
        if r["status"] != "pending" or (r["created_by"] != user["username"] and r["person_user"] != user["username"] and not mgr(user)):
            raise HTTPException(400, "Chỉ huỷ được đơn đang chờ duyệt của mình")
        st = "cancelled"
    elif act in ("approve", "reject"):
        _need_mgr(user)
        if r["status"] != "pending":
            raise HTTPException(400, "Đơn đã được xử lý")
        st = "approved" if act == "approve" else "rejected"
    else:
        raise HTTPException(400, "Thao tác không hợp lệ")
    with db.cursor() as con:
        con.execute("UPDATE ts_requests SET status=?, decided_by=?, decided_name=?, decided_at=?, decide_note=? WHERE id=?",
                    (st, user["username"], user["display_name"], now().isoformat(timespec="seconds"), (b.get("note") or "").strip()[:300], rid))
        if st == "approved":
            _apply(con, r, user["username"])
    lab = {"approved": "duyệt", "rejected": "không duyệt", "cancelled": "huỷ"}[st]
    request.state.live = {"text": f"{user['display_name']} {lab} đơn {REQ_KINDS[r['kind']].lower()} của {r['person_name']}", "target": r["person_user"]}
    return {"ok": True}


# ---------------------------------------------------------------------------
# Nhập file chấm công (Excel / CSV xuất từ KiotViet hoặc máy chấm công)
# ---------------------------------------------------------------------------
_TIME = re.compile(r"(?<!\d)(\d{1,2})[:hH](\d{2})(?!\d)")
_DATE = re.compile(r"(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?")


def _cells(name, data):
    if name.lower().endswith((".csv", ".txt")):
        txt = data.decode("utf-8-sig", errors="replace")
        dl = ";" if txt.count(";") > txt.count(",") else ("\t" if txt.count("\t") > txt.count(",") else ",")
        return [list(r) for r in csv.reader(io.StringIO(txt), delimiter=dl)]
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            out.append(list(row))
        out.append([])
    return out


def _times(v):
    if v is None:
        return []
    if isinstance(v, datetime):
        return [v.strftime("%H:%M")]
    if isinstance(v, time):
        return [v.strftime("%H:%M")]
    if isinstance(v, float) and 0 < v < 1:
        m = round(v * 1440)
        return [f"{m // 60:02d}:{m % 60:02d}"]
    return [f"{int(h):02d}:{mm}" for h, mm in _TIME.findall(str(v)) if int(h) < 24]


def _pdate(v, year):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "")
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _DATE.search(s)
    if m:
        y = int(m.group(3)) if m.group(3) else year
        y = y + 2000 if y < 100 else y
        try:
            return date(y, int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def parse(name, data, year):
    """→ (bản ghi [(tên, mã, ngày, giờ vào, giờ ra)], mô tả cách đọc)."""
    rows = _cells(name, data)
    H = lambda c: _norm(c)
    for hi, hr in enumerate(rows[:30]):
        hs = [H(c) for c in hr]
        ncol = next((i for i, h in enumerate(hs) if h in ("ten nhan vien", "nhan vien", "ho ten", "ho va ten", "ten")), None)
        if ncol is None:
            ncol = next((i for i, h in enumerate(hs) if "ten" in h.split() and "nhan vien" in h), None)
        if ncol is None:
            continue
        code = next((i for i, h in enumerate(hs) if h.startswith("ma nhan vien") or h in ("ma nv", "ma")), None)
        dcol = next((i for i, h in enumerate(hs) if h in ("ngay", "ngay lam viec", "ngay cham cong", "ngay lam") or (h.startswith("ngay") and "sinh" not in h and "tao" not in h)), None)
        cin = next((i for i, h in enumerate(hs) if h in ("gio vao", "vao", "check in", "gio check in", "cham vao", "thoi gian vao")), None)
        cout = next((i for i, h in enumerate(hs) if h in ("gio ra", "ra", "check out", "gio check out", "cham ra", "thoi gian ra")), None)
        both = next((i for i, h in enumerate(hs) if h in ("gio cham cong", "thoi gian", "cham cong", "gio vao ra", "vao ra", "gio lam")), None)
        out = []
        if dcol is not None and (cin is not None or both is not None):          # dạng dọc: mỗi dòng một người – một ngày
            last = None
            for r in rows[hi + 1:]:
                if not r or ncol >= len(r):
                    continue
                nm = r[ncol] or last
                d = _pdate(r[dcol] if dcol < len(r) else None, year)
                if not nm or not d:
                    continue
                last = nm
                if cin is not None:
                    a = _times(r[cin] if cin < len(r) else None)
                    b = _times(r[cout] if cout is not None and cout < len(r) else None)
                    ts = a + b
                    vin, vout = (a[0] if a else None), (b[-1] if b else (a[1] if len(a) > 1 else None))
                else:
                    ts = _times(r[both] if both < len(r) else None)
                    vin, vout = (ts[0] if ts else None), (ts[-1] if len(ts) > 1 else None)
                out.append((str(nm).strip(), str(r[code]).strip() if code is not None and code < len(r) and r[code] else "", d, vin, vout))
            return out, f"dạng mỗi dòng một ngày (dòng tiêu đề {hi + 1})"
        # dạng ngang: mỗi dòng một người, mỗi cột một ngày
        dcols = {}
        for i, c in enumerate(hr):
            if i == ncol:
                continue
            d = _pdate(c, year)
            if d:
                dcols[i] = d
        if len(dcols) >= 3:
            for r in rows[hi + 1:]:
                if not r or ncol >= len(r) or not r[ncol]:
                    continue
                for i, d in dcols.items():
                    ts = _times(r[i] if i < len(r) else None)
                    if ts:
                        out.append((str(r[ncol]).strip(), str(r[code]).strip() if code is not None and code < len(r) and r[code] else "", d,
                                    ts[0], ts[-1] if len(ts) > 1 else None))
            return out, f"dạng mỗi cột một ngày (dòng tiêu đề {hi + 1})"
    raise HTTPException(400, "Không nhận ra cấu trúc file: cần có cột Tên nhân viên và cột Ngày + Giờ vào / Giờ ra "
                             "(hoặc mỗi cột là một ngày). Gửi file mẫu cho quản trị để chỉnh cách đọc.")


@router.post("/import")
async def import_file(request: Request, user=Depends(current_user)):
    _need_mgr(user)
    b = await request.json()
    try:
        data = base64.b64decode(b.get("data") or "", validate=True)
    except Exception:
        raise HTTPException(400, "File hỏng")
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(400, "File quá lớn (tối đa 8 MB)")
    recs, how = parse(b.get("name") or "file.xlsx", data, now().year)
    people = db.rows("SELECT * FROM ts_people WHERE active=1")
    idx = {}
    for p in people:
        for k in (p["name"], p.get("kiot_name")):
            if k:
                idx.setdefault(_norm(k), p)
    agg, miss = {}, {}
    for nm, code, d, a, z in recs:
        p = idx.get(_norm(nm)) or (idx.get(_norm(code)) if code else None)
        if not p:
            miss[nm] = miss.get(nm, 0) + 1
            continue
        cur = agg.setdefault((p["id"], d.isoformat()), [[], p["name"]])
        cur[0].extend(t for t in (a, z) if t)
    agg = {k: (min(v[0]) if v[0] else None, max(v[0]) if len(set(v[0])) > 1 else None, v[1]) for k, v in agg.items()}
    ds = sorted(k[1] for k in agg)
    res = {"how": how, "rows": len(recs), "days": len(agg), "people": len({k[0] for k in agg}),
           "from": ds[0] if ds else None, "to": ds[-1] if ds else None,
           "unmatched": sorted(miss.items(), key=lambda x: -x[1])[:40],
           "sample": [{"name": v[2], "d": k[1], "cin": v[0], "cout": v[1]} for k, v in list(agg.items())[:8]]}
    if b.get("dry", True):
        return res
    with db.cursor() as con:
        for (pid, d), (a, z, _) in agg.items():
            _upsert(con, pid, d, user["username"], cin=a, cout=z, source="file")
    request.state.live = {"text": f"{user['display_name']} nhập file chấm công {res['from'] or ''} → {res['to'] or ''} ({res['days']} ngày công)"}
    res["saved"] = True
    return res


# ---------------------------------------------------------------------------
# Báo cáo nhân sự hằng ngày (gửi nhóm Zalo): dữ liệu chấm công lấy từ trang Bảng chấm công của KiotViet
# qua dấu trang "Gửi chấm công sang CRM" (KiotViet Public API không có chấm công; không lưu mật khẩu KiotViet).
# CRM chỉ lưu bản chụp giờ vào / ra của ngày + phần HCNS điền thêm (loại nghỉ, buổi, lý do…), không đụng ts_days.
# ---------------------------------------------------------------------------
HR_DEPTS = ["HCNS", "KT", "KD", "MKT", "Thu mua", "Kho", "BGĐ", "-"]       # "-" = không đưa vào báo cáo
_CRM2HR = {"HCNS": "HCNS", "KT": "KT", "SALE": "KD", "MKT": "MKT", "KHO": "Kho", "TM": "Thu mua", "BGD": "BGĐ"}


def _hr_doc(key, default=None):
    import json
    r = db.one("SELECT data FROM dept_docs WHERE dept='HCNS' AND key=?", (key,))
    return json.loads(r["data"]) if r and r["data"] else default


def _hr_put(con, key, data, who):
    import json
    con.execute("""INSERT INTO dept_docs(dept,key,data,updated,updated_by) VALUES('HCNS',?,?,?,?)
                   ON CONFLICT(dept,key) DO UPDATE SET data=excluded.data, updated=excluded.updated, updated_by=excluded.updated_by""",
                (key, json.dumps(data, ensure_ascii=False), now().isoformat(timespec="minutes"), who))


def _hr_guess():
    """Phòng ban đoán sẵn theo tên: nhân sự trong Bảng công, rồi tài khoản CRM (khớp cả khi một bên có / không có chữ lót "Thị", "Văn")."""
    out = {}
    def put(name, dept):
        if not name or not dept:
            return
        n = _norm(name)
        out.setdefault(n, dept)
        out.setdefault(" ".join(w for w in n.split() if w not in ("thi", "van")), dept)
    for p in db.rows("SELECT name, kiot_name, dept FROM ts_people WHERE active=1"):
        d = _CRM2HR.get((p["dept"] or "").upper(), p["dept"])
        put(p["name"], d)
        put(p["kiot_name"], d)
    for u in db.rows("SELECT display_name, dept FROM crm_users WHERE COALESCE(active,1)=1"):
        put(u["display_name"], _CRM2HR.get((u["dept"] or "").upper()))
    return out


@router.get("/hr")
def hr_get(d: str = None, user=Depends(current_user)):
    _need_mgr(user)
    d = _date(d or now().date().isoformat()).isoformat()
    doc = _hr_doc("hr:" + d, None)
    prev = None
    if not doc:   # các mục ghi tay (thử việc, ra ngoài, công tác) lấy từ báo cáo gần nhất
        r = db.one("SELECT key FROM dept_docs WHERE dept='HCNS' AND key LIKE 'hr:%' AND key<? ORDER BY key DESC LIMIT 1", ("hr:" + d,))
        prev = _hr_doc(r["key"], {}) if r else {}
    reqs = db.rows("""SELECT r.kind, r.d1, r.d2, r.t1, r.t2, r.reason, p.name, p.kiot_name FROM ts_requests r JOIN ts_people p ON p.id=r.person_id
                      WHERE r.status='approved' AND r.d1<=? AND COALESCE(NULLIF(r.d2,''), r.d1)>=?""", (d, d))
    return {"d": d, "doc": doc, "free": (prev or {}).get("free") if prev is not None else None, "map": _hr_doc("hrmap", {}) or {},
            "guess": _hr_guess(), "depts": HR_DEPTS, "requests": reqs, "now": now().strftime("%H:%M"), "today": now().date().isoformat()}


@router.post("/hr")
async def hr_save(request: Request, user=Depends(current_user)):
    """Lưu bản chụp chấm công của ngày (nếu có) + phần HCNS điền + bảng tên → phòng ban."""
    _need_mgr(user)
    b = await request.json()
    d = _date(b.get("d")).isoformat()
    with db.cursor() as con:
        if isinstance(b.get("map"), dict):
            cur = _hr_doc("hrmap", {}) or {}
            for k, v in b["map"].items():
                k = str(k).strip()[:80]
                if k and v in HR_DEPTS:
                    cur[k] = v
            _hr_put(con, "hrmap", cur, user["username"])
        doc = _hr_doc("hr:" + d, {}) or {}
        if isinstance(b.get("kiot"), dict):
            # Mỗi lần bấm dấu trang là một kho (KHO HÀNG C, KHO HÀNG B…): GỘP vào số đã có trong ngày, không thay.
            # Cùng một người: giờ vào sớm nhất, giờ ra muộn nhất trong các lần gửi; ghi chú lấy theo lần có giờ.
            old = doc.get("kiot") or {}
            byn = {r["n"]: dict(r) for r in old.get("rows") or []}
            new = 0
            for x in (b["kiot"].get("rows") or [])[:300]:
                n = str(x.get("n") or "").strip()[:80]
                if not n:
                    continue
                r = {"n": n, "cin": str(x.get("cin") or "")[:5], "cout": str(x.get("cout") or "")[:5],
                     "st": str(x.get("st") or "")[:40], "note": str(x.get("note") or "")[:120]}
                o = byn.get(n)
                if not o:
                    byn[n] = r
                    new += 1
                    continue
                had = bool(o.get("cin") or o.get("cout"))
                for k, pick in (("cin", min), ("cout", max)):
                    v = [t for t in (o.get(k), r[k]) if t]
                    o[k] = pick(v) if v else ""
                if r["cin"] or r["cout"] or not had:      # lần gửi này có giờ thì lấy trạng thái / ghi chú của lần này
                    o["st"], o["note"] = r["st"] or o.get("st", ""), r["note"]
            at = str(b["kiot"].get("at") or now().strftime("%H:%M"))[:5]
            sends = (old.get("sends") or ([{"at": old.get("at"), "br": "", "n": len(old.get("rows") or [])}] if old.get("rows") else []))
            sends = sends + [{"at": at, "br": str(b["kiot"].get("br") or "")[:60], "n": len(b["kiot"].get("rows") or []), "new": new}]
            doc["kiot"] = {"at": at, "rows": sorted(byn.values(), key=lambda r: _norm(r["n"])), "sends": sends[-12:],
                           "got": now().isoformat(timespec="minutes"), "by": user["username"]}
        if b.get("kiot_reset"):
            doc.pop("kiot", None)
        for k in ("items", "extra", "free", "text"):
            if k in b:
                doc[k] = b[k]
        _hr_put(con, "hr:" + d, doc, user["username"])
    k = doc.get("kiot") or {}
    return {"ok": True, "d": d, "n": len(k.get("rows") or []), "new": ((k.get("sends") or [{}])[-1]).get("new", 0)}


# ---------------------------------------------------------------------------
# Đăng ký lịch làm (thay bảng Google Sheet "ĐĂNG KÝ LỊCH LÀM LB"): mỗi người một mã cho mỗi ngày.
# Cách cộng theo đúng bảng cũ: công / nghỉ có lương / không lương / kiểm kê – công tác tỉnh.
# mã: (tên, công, có lương, không lương, kiểm kê-CT tỉnh, tông màu)
REG = {"F": ("Làm cả ngày", 1, 0, 0, 0, "good"), "N": ("Nghỉ cả ngày KL (không lương)", 0, 0, 1, 0, "bad"),
       "S": ("Làm sáng, nghỉ chiều KL", .5, 0, .5, 0, "late"), "C": ("Làm chiều, nghỉ sáng KL", .5, 0, .5, 0, "late"),
       "P": ("Nghỉ phép cả ngày", 0, 1, 0, 0, "info"), "PS": ("Nghỉ sáng tính phép", .5, .5, 0, 0, "info"),
       "PC": ("Nghỉ chiều tính phép", .5, .5, 0, 0, "info"), "KK": ("Kiểm kho", 0, 0, 0, 1, "warn"),
       "ON": ("Làm online tại nhà", 1, 0, 0, 0, "good"), "Ô": ("Ốm, điều dưỡng", 0, 1, 0, 0, "info"),
       "CĐ": ("Nghỉ chế độ hiếu hỉ", 0, 1, 0, 0, "info"), "TS": ("Thai sản", 0, 1, 0, 0, "info"),
       "L": ("Nghỉ lễ", 0, 1, 0, 0, "hol"), "NB": ("Nghỉ bù", 0, 0, 1, 0, "mute"),
       "T": ("Teambuilding, du lịch", 1, 0, 0, 0, "good"), "CT": ("Công tác, sự kiện, học tập", 1, 0, 0, 0, "good"),
       "NT": ("Nghỉ tuần", 0, 0, 1, 0, "mute"), "CTT": ("Công tác tỉnh", 0, 0, 0, 1, "warn"),
       "OF": ("Nghỉ việc", 0, 0, 0, 0, "mute")}
_REG_ALIAS = {"O": "Ô", "CD": "CĐ", "OFF": "OF", "ONL": "ON", "ONLINE": "ON"}


def _reg_code(s):
    c = unicodedata.normalize("NFC", str(s or "")).strip().upper()
    c = _REG_ALIAS.get(c, c)
    return c if c in REG else None


def _reg_range(month, d1, d2):
    try:
        a, b = date.fromisoformat(d1), date.fromisoformat(d2)
        if a <= b and (b - a).days <= 62:
            return a, b
    except (TypeError, ValueError):
        pass
    return _month(month)


REG_DEFAULT = ["F", "F", "F", "F", "F", "S", "NT"]          # T2 … CN
_REG_HABIT = ("F", "S", "C", "NT", "ON", "N")


def _reg_locks():
    try:
        return json.loads(db.get_meta("ts_reg_lock") or "{}")
    except ValueError:
        return {}


def _reg_wlocks():
    """Các tuần đang khoá: {ngày thứ 2 của tuần: 1}."""
    try:
        return json.loads(db.get_meta("ts_reg_lock_w") or "{}")
    except ValueError:
        return {}


def _monday(ds):
    d = date.fromisoformat(ds)
    return (d - timedelta(days=d.weekday())).isoformat()


def _reg_tails():
    """Các tháng đã điền nốt ngày cuối tháng: {"2026-12": 1}."""
    try:
        return json.loads(db.get_meta("ts_reg_tail") or "{}")
    except ValueError:
        return {}


def _reg_autofill(today):
    """Tự tạo lịch tháng này (từ hôm nay) và tháng sau cho người đang làm mà chưa có ô nào trong tháng đó.
    Mã mỗi thứ lấy theo thói quen 5 tuần gần nhất của chính người đó (vd. Kho làm cả thứ 7), không có thì T2–T6 F, T7 S, CN NT; ngày lễ = L.
    Người đã có lịch trong tháng nhưng trống mấy ngày cuối (sheet cũ chỉ đến 30/12) thì điền nốt — mỗi tháng một lần, để ai cố ý xoá thì không điền lại.
    Người có mã gần nhất là OF (nghỉ việc) thì không tạo lịch."""
    if (db.get_meta("ts_reg_auto", "1") or "1") != "1":
        return 0
    m1 = today.replace(day=1)
    m2 = (m1 + timedelta(days=32)).replace(day=1)
    tails = _reg_tails()
    n = 0
    for ms in (m1, m2):
        me = ms.replace(day=calendar.monthrange(ms.year, ms.month)[1])
        ym = ms.isoformat()[:7]
        start = max(ms, today)
        if start > me:
            continue
        last = {r["person_id"]: r["d"] for r in db.rows("SELECT person_id, MAX(d) d FROM ts_reg WHERE d BETWEEN ? AND ? GROUP BY person_id",
                                                         (ms.isoformat(), me.isoformat()))}
        todo = {}                                       # person_id -> ngày bắt đầu điền
        for p in db.rows("SELECT id FROM ts_people WHERE active=1"):
            if p["id"] not in last:
                todo[p["id"]] = start
            elif not tails.get(ym) and last[p["id"]] < me.isoformat():
                todo[p["id"]] = max(start, date.fromisoformat(last[p["id"]]) + timedelta(days=1))
        hol = {h["d"] for h in db.rows("SELECT d FROM ts_holidays WHERE d BETWEEN ? AND ?", (ms.isoformat(), me.isoformat()))}
        t = now().isoformat(timespec="minutes")
        with db.cursor() as con:
            for pid, d in todo.items():
                prev = con.execute("SELECT code FROM ts_reg WHERE person_id=? AND d<? ORDER BY d DESC LIMIT 1", (pid, d.isoformat())).fetchone()
                if prev and prev["code"] == "OF":
                    continue
                seen = [{} for _ in range(7)]
                for r in con.execute("SELECT d, code FROM ts_reg WHERE person_id=? AND d BETWEEN ? AND ?",
                                     (pid, (start - timedelta(days=35)).isoformat(), (start - timedelta(days=1)).isoformat())).fetchall():
                    if r["code"] in _REG_HABIT:
                        w = date.fromisoformat(r["d"]).weekday()
                        seen[w][r["code"]] = seen[w].get(r["code"], 0) + 1
                pat = [max(seen[w], key=seen[w].get) if seen[w] else REG_DEFAULT[w] for w in range(7)]
                while d <= me:
                    con.execute("INSERT OR IGNORE INTO ts_reg(person_id,d,code,updated_by,updated) VALUES(?,?,?,?,?)",
                                (pid, d.isoformat(), "L" if d.isoformat() in hol else pat[d.weekday()], "Tự động", t))
                    d += timedelta(days=1)
                    n += 1
        if todo:
            db.set_meta(f"ts_reg_auto:{ym}", t)
        if not tails.get(ym):
            tails[ym] = 1
            db.set_meta("ts_reg_tail", json.dumps(tails))
    return n


@router.get("/reg")
def reg_view(month: str = None, d1: str = None, d2: str = None, user=Depends(current_user)):
    a, b = _reg_range(month, d1, d2)
    today = now().date()
    if b >= today.replace(day=1):
        _reg_autofill(today)
    people = db.rows("""SELECT id,name,username,dept,code,level,form,position,active FROM ts_people
                        WHERE active=1 OR id IN (SELECT person_id FROM ts_reg WHERE d BETWEEN ? AND ?) ORDER BY position, name""",
                     (a.isoformat(), b.isoformat()))
    order = {}
    for p in people:
        order.setdefault(p.get("dept") or "", len(order))
    people.sort(key=lambda p: order[p.get("dept") or ""])
    cells = {}
    for r in db.rows("SELECT person_id, d, code FROM ts_reg WHERE d BETWEEN ? AND ?", (a.isoformat(), b.isoformat())):
        cells.setdefault(r["person_id"], {})[r["d"]] = r["code"]
    me = _person_of(user)
    days, d = [], a
    while d <= b:
        days.append({"d": d.isoformat(), "dow": DOW[d.weekday()]})
        d += timedelta(days=1)
    out = []
    for p in people:
        c = cells.get(p["id"], {})
        t = [0.0, 0.0, 0.0, 0.0]
        for code in c.values():
            for i in range(4):
                t[i] += REG[code][i + 1] if code in REG else 0
        out.append({"id": p["id"], "name": p["name"], "dept": p.get("dept") or "", "code": p.get("code") or "", "level": p.get("level") or "",
                    "form": p.get("form") or "", "username": p.get("username") or "", "active": p.get("active"), "cells": c, "work": t[0], "paid": t[1], "unpaid": t[2], "trip": t[3], "sum": sum(t)})
    return {"mgr": mgr(user), "me": me["id"] if me else None, "d1": a.isoformat(), "d2": b.isoformat(), "today": now().date().isoformat(),
            "days": days, "people": out, "codes": {k: {"label": v[0], "tone": v[5]} for k, v in REG.items()},
            "locks": [k for k, v in _reg_locks().items() if v], "wlocks": [k for k, v in _reg_wlocks().items() if v], "auto": (db.get_meta("ts_reg_auto", "1") or "1") == "1",
            "users": (db.rows("""SELECT username, display_name, dept FROM crm_users WHERE COALESCE(active,1)=1
                                 AND username NOT IN (SELECT username FROM ts_people WHERE username IS NOT NULL) ORDER BY display_name""")
                      if mgr(user) else [])}


@router.post("/reg/lock")
async def reg_lock(request: Request, user=Depends(current_user)):
    """{month: "2026-12", lock: true/false} — khoá thì nhân viên không tự sửa lịch tháng đó (HCNS vẫn sửa được). {auto: true/false} bật/tắt tự tạo lịch tháng sau."""
    _need_mgr(user)
    b = await request.json()
    if "auto" in b:
        db.set_meta("ts_reg_auto", "1" if b.get("auto") else "0")
    if b.get("week"):                       # khoá / mở một tuần (T2–CN), truyền ngày bất kỳ trong tuần
        try:
            w = _monday(str(b["week"])[:10])
        except ValueError:
            raise HTTPException(400, "Tuần chưa đúng")
        W = _reg_wlocks()
        if b.get("lock"):
            W[w] = 1
        else:
            W.pop(w, None)
        db.set_meta("ts_reg_lock_w", json.dumps(W))
    if b.get("month"):
        m = str(b["month"])[:7]
        if not re.fullmatch(r"\d{4}-\d{2}", m):
            raise HTTPException(400, "Tháng chưa đúng")
        L = _reg_locks()
        if b.get("lock"):
            L[m] = 1
        else:
            L.pop(m, None)
        db.set_meta("ts_reg_lock", json.dumps(L))
    return {"ok": True, "locks": [k for k, v in _reg_locks().items() if v], "wlocks": [k for k, v in _reg_wlocks().items() if v]}


@router.post("/reg/person")
async def reg_person(request: Request, user=Depends(current_user)):
    """Thêm / sửa / bỏ một người trong bảng đăng ký lịch làm (cũng là danh sách nhân sự của Bảng công).
    {id?, name, dept, code, level, form, username} · {id, remove: true} = ngừng theo dõi (giữ lịch cũ)."""
    _need_mgr(user)
    b = await request.json()
    pid = int(b.get("id") or 0)
    with db.cursor() as con:
        if b.get("remove"):
            con.execute("UPDATE ts_people SET active=0 WHERE id=?", (pid,))
            con.execute("DELETE FROM ts_reg WHERE person_id=? AND d>?", (pid, now().date().isoformat()))
            return {"ok": True}
        name, dept = (b.get("name") or "").strip(), (b.get("dept") or "").strip()
        if not name:
            raise HTTPException(400, "Thiếu họ tên")
        un = (b.get("username") or "").strip() or None
        if un and con.execute("SELECT 1 FROM ts_people WHERE username=? AND id<>?", (un, pid)).fetchone():
            raise HTTPException(400, "Tài khoản này đã gắn với người khác")
        f = (name, dept, (b.get("code") or "").strip(), (b.get("level") or "").strip(), (b.get("form") or "").strip() or "Full-Time", un)
        if pid:
            old = con.execute("SELECT dept FROM ts_people WHERE id=?", (pid,)).fetchone()
            con.execute("UPDATE ts_people SET name=?, dept=?, code=?, level=?, form=?, username=?, active=1 WHERE id=?", f + (pid,))
            if old and (old["dept"] or "") != dept:
                pos = con.execute("SELECT MAX(position) m FROM ts_people WHERE dept=? AND id<>?", (dept, pid)).fetchone()["m"]
                if pos is not None:
                    con.execute("UPDATE ts_people SET position=? WHERE id=?", (pos, pid))
        else:
            if con.execute("SELECT 1 FROM ts_people WHERE active=1 AND name=? AND COALESCE(dept,'')=?", (name, dept)).fetchone():
                raise HTTPException(400, "Người này đã có trong bộ phận")
            pos = con.execute("SELECT MAX(position) m FROM ts_people WHERE dept=?", (dept,)).fetchone()["m"]
            if pos is None:
                pos = (con.execute("SELECT MAX(position) m FROM ts_people").fetchone()["m"] or 0) + 1
            sh = con.execute("SELECT id FROM ts_shifts WHERE active=1 ORDER BY id").fetchone()
            pid = con.execute("""INSERT INTO ts_people(name,dept,code,level,form,username,shift_id,workdays,active,kiot_name,leave_quota,position)
                                 VALUES(?,?,?,?,?,?,?,?,1,'',12,?)""", f + (sh["id"] if sh else None, "123456", pos)).lastrowid
    return {"ok": True, "id": pid}


@router.post("/reg")
async def reg_save(request: Request, user=Depends(current_user)):
    """{cells: [{person_id, d, code}]} — code rỗng = xoá. Nhân viên chỉ đăng ký ô của chính mình, từ hôm nay trở đi; HCNS sửa mọi ô."""
    b = await request.json()
    me, m, today, t = _person_of(user), mgr(user), now().date().isoformat(), now().isoformat(timespec="minutes")
    n, locks, wlocks = 0, _reg_locks(), _reg_wlocks()
    with db.cursor() as con:
        for c in (b.get("cells") or [])[:2000]:
            try:
                pid, d = int(c.get("person_id")), date.fromisoformat(str(c.get("d"))).isoformat()
            except (TypeError, ValueError):
                raise HTTPException(400, "Ô chưa đúng")
            if not m:
                if not me or me["id"] != pid:
                    raise HTTPException(403, "Bạn chỉ đăng ký lịch của chính mình")
                if d < today:
                    raise HTTPException(403, "Ngày đã qua — nhờ HCNS sửa giúp")
                if locks.get(d[:7]):
                    raise HTTPException(403, f"HCNS đã khoá đăng ký tháng {d[5:7]}/{d[:4]} — nhờ HCNS sửa giúp")
                if wlocks.get(_monday(d)):
                    raise HTTPException(403, f"HCNS đã khoá đăng ký tuần có ngày {d[8:10]}/{d[5:7]} — nhờ HCNS sửa giúp")
            raw = str(c.get("code") or "").strip()
            if not raw:
                con.execute("DELETE FROM ts_reg WHERE person_id=? AND d=?", (pid, d))
            else:
                code = _reg_code(raw)
                if not code:
                    raise HTTPException(400, f"Mã '{raw}' không có trong bảng ghi chú")
                con.execute("""INSERT INTO ts_reg(person_id,d,code,updated_by,updated) VALUES(?,?,?,?,?)
                               ON CONFLICT(person_id,d) DO UPDATE SET code=excluded.code, updated_by=excluded.updated_by, updated=excluded.updated""",
                            (pid, d, code, user["username"], t))
            n += 1
    return {"ok": True, "n": n}


@router.post("/reg/import")
async def reg_import(request: Request, user=Depends(current_user)):
    """Nhập một tab tháng của bảng Google Sheet đăng ký lịch làm: {rows: [[...]], year, dry}.
    Dòng tiêu đề có cột "Tên" và các cột ngày dạng d/m. Người chưa có trong Bảng công thì thêm mới (ghép tài khoản CRM theo họ tên)."""
    _need_mgr(user)
    b = await request.json()
    rows, year = b.get("rows") or [], int(b.get("year") or now().year)
    h = next((i for i, r in enumerate(rows[:10]) if any(_norm(x) == "ten" for x in r)), None)
    if h is None:
        raise HTTPException(400, "Không thấy dòng tiêu đề có cột Tên")
    head = [str(x).strip() for x in rows[h]]
    col = {_norm(x): i for i, x in enumerate(head) if x}
    dates = {}
    for i, x in enumerate(head):
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", x)
        if m:
            dd, mm = int(m.group(1)), int(m.group(2))
            dates[i] = date(year, mm, dd)
    if not dates:
        raise HTTPException(400, "Không thấy cột ngày (dạng 1/12)")
    if {d.month for d in dates.values()} == {1, 12}:           # tab vắt qua năm: tháng 12 thuộc năm trước
        dates = {i: (d.replace(year=year - 1) if d.month == 12 else d) for i, d in dates.items()}
    g = lambda r, k: (str(r[col[k]]).strip() if k in col and col[k] < len(r) else "")
    users = db.rows("SELECT username, display_name FROM crm_users WHERE COALESCE(active,1)=1")
    sh = db.one("SELECT id FROM ts_shifts WHERE active=1 ORDER BY id")
    t = now().isoformat(timespec="minutes")
    res = {"people_new": 0, "people_upd": 0, "cells": 0, "unknown": {}, "linked": 0, "names": [], "from": min(dates.values()).isoformat(),
           "to": max(dates.values()).isoformat()}
    dept, pos = "", 0
    with db.cursor() as con:
        P = {_norm(r["name"]): dict(r) for r in con.execute("SELECT * FROM ts_people").fetchall()}
        used = {r["username"] for r in P.values() if r.get("username")}
        for r in rows[h + 1:]:
            name = g(r, "ten")
            if g(r, "bo phan"):
                dept = g(r, "bo phan")
            if not name or _norm(name) in ("tong", "ghi chu") or _norm(g(r, "bo phan")).startswith("ghi chu"):
                if _norm(str(r[0]) if r else "").startswith("ghi chu"):
                    break
                continue
            codes = {i: str(r[i]).strip() for i in dates if i < len(r) and str(r[i]).strip()}
            pos += 1
            p = P.get(_norm(name))
            f = {"dept": dept, "code": g(r, "ma nv"), "level": g(r, "cap bac"), "form": g(r, "hinh thuc lam viec"), "position": pos}
            if not b.get("dry"):
                if p:
                    con.execute("UPDATE ts_people SET dept=?, code=?, level=?, form=?, position=? WHERE id=?",
                                (f["dept"], f["code"], f["level"], f["form"], pos, p["id"]))
                    res["people_upd"] += 1
                else:
                    un = [u["username"] for u in users if _norm(u["display_name"]) == _norm(name) and u["username"] not in used]
                    un = un[0] if len(un) == 1 else None
                    if un:
                        used.add(un)
                        res["linked"] += 1
                    cur = con.execute("""INSERT INTO ts_people(name,username,shift_id,workdays,active,kiot_name,leave_quota,dept,code,level,form,position)
                                         VALUES(?,?,?,?,1,'',12,?,?,?,?,?)""",
                                      (name, un, sh["id"] if sh else None, "123456", f["dept"], f["code"], f["level"], f["form"], pos))
                    p = {"id": cur.lastrowid, "name": name}
                    P[_norm(name)] = p
                    res["people_new"] += 1
            res["names"].append(name)
            for i, raw in codes.items():
                code = _reg_code(raw)
                if not code:
                    res["unknown"][raw] = res["unknown"].get(raw, 0) + 1
                    continue
                res["cells"] += 1
                if not b.get("dry") and p:
                    con.execute("""INSERT INTO ts_reg(person_id,d,code,updated_by,updated) VALUES(?,?,?,?,?)
                                   ON CONFLICT(person_id,d) DO UPDATE SET code=excluded.code, updated_by=excluded.updated_by, updated=excluded.updated""",
                                (p["id"], dates[i].isoformat(), code, "Google Sheet", t))
    return res
