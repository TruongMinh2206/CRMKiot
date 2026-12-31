"""Kho: tồn theo từng kho (chi nhánh KiotViet) và quét mã hoá đơn khi đóng hàng / giao vận chuyển.

- Tồn theo kho: đọc bảng product_stock (nạp lại mỗi lần đồng bộ hàng hoá), CRM chỉ đọc KiotViet.
- Đóng hàng: nhân viên kho quét (hoặc gõ) mã hoá đơn khi đóng xong và khi giao cho bên vận chuyển. CRM ghi ai, lúc nào,
  từ đó ra số đơn mỗi người, nhịp đóng (phút / đơn), các khoảng lâu không quét đơn nào, và hoá đơn giao hàng chưa quét đóng.
  Đơn mới tạo có thể chưa kịp đồng bộ: vẫn ghi theo mã, đồng bộ xong tự hiện thông tin hoá đơn.
"""
from datetime import datetime, timedelta, timezone
from statistics import median

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, excel
from .main_auth import current_user, is_admin, can

router = APIRouter(prefix="/api/kho")
VN = timezone(timedelta(hours=7))
STEPS = {"packed": "Đóng xong", "shipped": "Giao vận chuyển"}
GAP_LONG = 45          # phút không quét đơn nào (trong cùng ngày) thì đưa vào danh sách cần xem


def _now():
    return datetime.now(VN).replace(tzinfo=None, microsecond=0)


# ---------------------------------------------------------------------------
# Tồn theo kho
# ---------------------------------------------------------------------------
@router.get("/stock")
def stock(branch: int = None, q: str = "", only: int = 1, user=Depends(current_user)):
    """Tồn từng hàng ở từng kho. branch: chỉ một kho; only=1: bỏ hàng không còn tồn ở kho đang xem."""
    branches = db.rows("""SELECT branch_id id, COALESCE(MAX(branch_name), '') name, SUM(CASE WHEN on_hand > 0 THEN 1 ELSE 0 END) n,
                          COALESCE(SUM(CASE WHEN on_hand > 0 THEN on_hand * COALESCE(cost, 0) END), 0) value
                          FROM product_stock GROUP BY branch_id ORDER BY name""")
    for b in branches:
        if not b["name"]:
            r = db.one("SELECT name FROM branches WHERE id=?", (b["id"],))
            b["name"] = r["name"] if r else f"Kho {b['id']}"
    w, a = ["p.is_active=1"], []
    if q.strip():
        w.append("(p.code LIKE ? OR p.name LIKE ?)")
        a += [f"%{q.strip()}%"] * 2
    if branch is not None and only:
        w.append("EXISTS (SELECT 1 FROM product_stock s WHERE s.product_id=p.id AND s.branch_id=? AND s.on_hand <> 0)")
        a.append(branch)
    elif only:
        w.append("EXISTS (SELECT 1 FROM product_stock s WHERE s.product_id=p.id AND s.on_hand <> 0)")
    prods = db.rows(f"""SELECT p.id, p.code, p.name, p.unit, p.category_name, p.trade_mark, p.cost FROM products p
                        WHERE {' AND '.join(w)} ORDER BY p.name LIMIT 3001""", tuple(a))
    more = len(prods) > 3000
    prods = prods[:3000]
    by = {}
    if prods:
        ids = [p["id"] for p in prods]
        for i in range(0, len(ids), 900):
            part = ids[i:i + 900]
            for s in db.rows(f"SELECT product_id, branch_id, on_hand, reserved, cost FROM product_stock WHERE product_id IN ({','.join('?' * len(part))})", tuple(part)):
                by.setdefault(s["product_id"], {})[s["branch_id"]] = s
        exp = {}
        if branch is not None:          # lô gần hết hạn nhất của hàng ở kho đang xem
            for i in range(0, len(ids), 900):
                part = ids[i:i + 900]
                for b in db.rows(f"""SELECT product_id, MIN(expire_date) d FROM product_batches WHERE branch_id=? AND on_hand > 0
                                     AND COALESCE(expire_date,'') <> '' AND product_id IN ({','.join('?' * len(part))}) GROUP BY product_id""",
                                 (branch,) + tuple(part)):
                    exp[b["product_id"]] = b["d"]
    rows = []
    for p in prods:
        st = by.get(p["id"], {})
        cost = p["cost"] or 0
        r = {"code": p["code"], "name": p["name"], "unit": p["unit"] or "", "cat": p["category_name"] or "", "brand": p["trade_mark"] or "",
             "cost": cost, "by": {str(k): v["on_hand"] for k, v in st.items()}, "total": sum(v["on_hand"] or 0 for v in st.values())}
        if branch is not None:
            s = st.get(branch) or {}
            r["qty"] = s.get("on_hand") or 0
            r["reserved"] = s.get("reserved") or 0
            r["value"] = r["qty"] * (s.get("cost") or cost)
            r["expire"] = exp.get(p["id"])
        rows.append(r)
    return {"branches": branches, "rows": rows, "more": more, "synced": db.get_meta("stock_at") or db.get_meta("last_sync")}


@router.get("/stock/export")
def stock_export(branch: int = None, q: str = "", only: int = 1, user=Depends(current_user)):
    from fastapi.responses import StreamingResponse
    from urllib.parse import quote
    if not can(user, "export"):
        raise HTTPException(403, "Chưa được cấp quyền xuất Excel")
    d = stock(branch, q, only, user)
    B = [b for b in d["branches"] if branch is None or b["id"] == branch]
    cols = [("code", "Mã hàng"), ("name", "Tên hàng"), ("unit", "ĐVT"), ("brand", "Nhãn hiệu")]
    if branch is not None:
        cols += [("qty", "Tồn"), ("reserved", "Đặt hàng (giữ)"), ("value", "Giá trị tồn", excel.MONEY), ("expire", "Hạn lô gần nhất")]
    else:
        cols += [(f"b{b['id']}", b["name"]) for b in B] + [("total", "Tổng tồn")]
        for r in d["rows"]:
            for b in B:
                r[f"b{b['id']}"] = r["by"].get(str(b["id"]), 0)
    name = B[0]["name"] if branch is not None and B else "Tat ca kho"
    buf = excel.to_xlsx([("Ton theo kho", cols, d["rows"])])
    fn = f"Ton-theo-kho-{_now().strftime('%d%m%Y')}.xlsx"                # ngày VN
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '-' + fn)}"})


# ---------------------------------------------------------------------------
# Đóng hàng: quét mã hoá đơn
# ---------------------------------------------------------------------------
def _mgr(user):
    """Xem số liệu của mọi người: quản trị, BGĐ (xem việc mọi người), quản lý dữ liệu, leader kho (quản lý giao việc phòng Kho)."""
    return is_admin(user) or can(user, "task_all") or can(user, "manage") or (can(user, "work_manage") and (user.get("dept") or "") == "KHO")


def _names():
    return {r["username"]: r["display_name"] or r["username"] for r in db.rows("SELECT username, display_name FROM crm_users")}


def _inv(codes):
    """Mã quét -> thông tin hoá đơn KiotViet (theo mã hoá đơn hoặc mã đặt hàng)."""
    codes = sorted({c for c in codes if c})
    out = {}
    for i in range(0, len(codes), 400):
        part = codes[i:i + 400]
        q = ",".join("?" * len(part))
        for r in db.rows(f"""SELECT code, order_code, purchase_date, customer_name, COALESCE(net_total, total) total, branch_name,
                             status_value, delivery_status_value FROM invoices WHERE UPPER(code) IN ({q}) OR UPPER(order_code) IN ({q})""",
                         tuple(part) * 2):
            for k in (r["code"], r["order_code"]):
                if k and k.upper() in part:
                    out[k.upper()] = r
    return out


def _decorate(rows):
    inv, nm = _inv(r["code"] for r in rows), _names()
    for r in rows:
        r["inv"] = inv.get(r["code"])
        r["name"] = nm.get(r["username"], r["username"])
        r["step_vn"] = STEPS.get(r["step"], r["step"])
    return rows


@router.post("/pack/scan")
async def pack_scan(request: Request, user=Depends(current_user)):
    b = await request.json()
    code = "".join(str(b.get("code") or "").split()).upper()[:40]
    step = b.get("step") if b.get("step") in STEPS else "packed"
    if len(code) < 3:
        raise HTTPException(400, "Mã hoá đơn không hợp lệ")
    dup = db.one("SELECT * FROM pack_scans WHERE code=? AND step=? AND void=0 ORDER BY id LIMIT 1", (code, step))
    if dup:
        n = _names().get(dup["username"], dup["username"])
        return {"ok": False, "code": code, "msg": f"Đơn {code} đã được {n} quét “{STEPS[step]}” lúc {dup['at'][11:16]} ngày {dup['at'][8:10]}/{dup['at'][5:7]}"}
    warn = ""
    if step == "shipped" and not db.one("SELECT 1 FROM pack_scans WHERE code=? AND step='packed' AND void=0", (code,)):
        warn = "Đơn này chưa ai quét “Đóng xong”"
    at = _now().isoformat(sep=" ")
    with db.cursor() as con:
        con.execute("INSERT INTO pack_scans(code,step,username,at,note) VALUES(?,?,?,?,?)",
                    (code, step, user["username"], at, (b.get("note") or "").strip()[:200]))
    inv = _inv([code]).get(code)
    return {"ok": True, "code": code, "step_vn": STEPS[step], "at": at, "inv": inv, "warn": warn or ("" if inv else "Chưa thấy hoá đơn này trên CRM (có thể chưa đồng bộ — chờ lượt đồng bộ KiotViet tiếp theo) — vẫn đã ghi nhận")}


@router.post("/pack/{sid}/void")
def pack_void(sid: int, user=Depends(current_user)):
    r = db.one("SELECT * FROM pack_scans WHERE id=?", (sid,))
    if not r:
        raise HTTPException(404, "Không tìm thấy lần quét")
    if not (_mgr(user) or (r["username"] == user["username"] and r["at"][:10] == _now().date().isoformat())):
        raise HTTPException(403, "Chỉ huỷ được lần quét của mình trong ngày (leader kho huỷ được mọi lần quét)")
    with db.cursor() as con:
        con.execute("UPDATE pack_scans SET void=1 WHERE id=?", (sid,))
    return {"ok": True}


@router.get("/pack/day")
def pack_day(d: str = None, user=Depends(current_user)):
    """Các lần quét trong ngày: nhân viên thấy của mình, leader thấy cả kho."""
    d = (d or _now().date().isoformat())[:10]
    mgr = _mgr(user)
    rows = db.rows("SELECT * FROM pack_scans WHERE void=0 AND at BETWEEN ? AND ?" + ("" if mgr else " AND username=?") + " ORDER BY at DESC",
                   (d, d + " 23:59:59") + (() if mgr else (user["username"],)))
    mine = [r for r in rows if r["username"] == user["username"]]
    return {"d": d, "mgr": mgr, "rows": _decorate(rows[:500]),
            "mine": {"packed": sum(r["step"] == "packed" for r in mine), "shipped": sum(r["step"] == "shipped" for r in mine)},
            "all": {"packed": sum(r["step"] == "packed" for r in rows), "shipped": sum(r["step"] == "shipped" for r in rows)}}


def _gaps(times):
    """Danh sách giờ quét (đã sắp xếp, cùng một người) -> (nhịp đóng phút / đơn, các khoảng lâu không quét trong cùng ngày)."""
    pace, longs = [], []
    for a, b in zip(times, times[1:]):
        if a[:10] != b[:10]:
            continue
        m = (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60
        if m < GAP_LONG:                          # khoảng lâu (nghỉ, làm việc khác) không tính vào nhịp đóng
            pace.append(m)
        if m >= GAP_LONG:
            longs.append({"from": a, "to": b, "min": round(m)})
    return (round(median(pace), 1) if pace else None), longs


@router.get("/pack/report")
def pack_report(from_d: str = None, to_d: str = None, who: str = None, user=Depends(current_user)):
    today = _now().date()
    f = (from_d or today.isoformat())[:10]
    t = (to_d or today.isoformat())[:10]
    mgr = _mgr(user)
    if not mgr:
        who = user["username"]
    w, a = "void=0 AND at BETWEEN ? AND ?", [f, t + " 23:59:59"]
    if who:
        w += " AND username=?"
        a.append(who)
    scans = db.rows(f"SELECT * FROM pack_scans WHERE {w} ORDER BY at", tuple(a))
    nm = _names()
    people = {}
    for s in scans:
        p = people.setdefault(s["username"], {"username": s["username"], "name": nm.get(s["username"], s["username"]),
                                              "packed": 0, "shipped": 0, "first": s["at"], "last": s["at"], "days": set(), "_t": []})
        p[s["step"]] += 1
        p["last"] = s["at"]
        p["days"].add(s["at"][:10])
        p["_t"].append(s["at"])
    out = []
    for p in people.values():
        p["pace"], p["gaps"] = _gaps(p.pop("_t"))
        p["days"] = len(p["days"])
        p["per_day"] = round(p["packed"] / p["days"], 1) if p["days"] else 0
        out.append(p)
    out.sort(key=lambda x: -x["packed"])
    by_hour = [{"h": h, "packed": 0, "shipped": 0} for h in range(6, 23)]
    for s in scans:
        h = int(s["at"][11:13])
        if 6 <= h <= 22:
            by_hour[h - 6][s["step"]] += 1
    # Hoá đơn có giao hàng trong kỳ chưa ai quét "Đóng xong"
    missing = []
    if mgr and not who:
        done = {r["code"] for r in db.rows("SELECT DISTINCT code FROM pack_scans WHERE step='packed' AND void=0")}
        for r in db.rows("""SELECT code, order_code, purchase_date, customer_name, COALESCE(net_total, total) total, branch_name, delivery_status_value
                            FROM invoices WHERE purchase_date BETWEEN ? AND ? AND status IN (1, 3)
                            AND (COALESCE(delivery_code,'') <> '' OR delivery_status IS NOT NULL) ORDER BY purchase_date""", (f, t + " 23:59:59")):
            if (r["code"] or "").upper() not in done and (r["order_code"] or "").upper() not in done:
                missing.append(r)
    return {"from": f, "to": t, "mgr": mgr, "people": out, "by_hour": by_hour, "missing": missing[:500], "n_missing": len(missing),
            "total": {"packed": sum(p["packed"] for p in out), "shipped": sum(p["shipped"] for p in out)},
            "gap_long": GAP_LONG, "scans": _decorate(scans[-1000:][::-1]) if who else []}
