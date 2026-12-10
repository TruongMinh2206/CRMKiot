"""Kết nối Base Workflow (base.vn) — bước 1: thử kết nối, xem cấu trúc dữ liệu của quy trình xử lý đơn hàng.

Chỉ ĐỌC từ Base (workflows/get, workflow/get, các đường dẫn đọc nhiệm vụ), không ghi gì sang.
Mã truy cập đặt ở biến môi trường BASE_WF_TOKEN (lấy ở account.base.vn/tokens, chỉ Owner thấy);
không lưu vào cơ sở dữ liệu, không trả ra giao diện.
"""
import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException

from . import config
from .main_auth import current_user, is_admin

log = logging.getLogger("base")
router = APIRouter(prefix="/api/base")
# Tài liệu công khai của Base chỉ nêu workflows/get và workflow/get; đường dẫn đọc nhiệm vụ phải dò.
JOB_PATHS = ("workflow/jobs", "jobs/get", "workflow/get.jobs", "job/list", "jobs")


def _url(path):
    return f"https://workflow.{config.BASE_DOMAIN}/extapi/v1/{path}"


def call(path, **data):
    if not config.BASE_WF_TOKEN:
        raise HTTPException(400, "Chưa đặt BASE_WF_TOKEN trong biến môi trường")
    # Token phát hành từ 2026 là bản v2 (dạng "1234~…"): Base yêu cầu gửi bằng khoá access_token_v2 thay cho access_token
    key = "access_token_v2" if "~" in config.BASE_WF_TOKEN else "access_token"
    r = httpx.post(_url(path), data={key: config.BASE_WF_TOKEN.strip(), **{k: v for k, v in data.items() if v is not None}}, timeout=40)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"_text": r.text[:300]}


def _shape(v, depth=0):
    """Rút gọn dữ liệu để xem cấu trúc: giữ tên trường, cắt ngắn giá trị, mỗi danh sách lấy 2 phần tử đầu."""
    if isinstance(v, dict):
        return {k: ("***" if "token" in str(k).lower() else _shape(x, depth + 1)) for k, x in list(v.items())[:80]} if depth < 6 else "{…}"
    if isinstance(v, list):
        return {"_len": len(v), "_first": [_shape(x, depth + 1) for x in v[:2]]} if depth < 6 else "[…]"
    if isinstance(v, str):
        return v[:80]
    return v


def _admin(user):
    if not is_admin(user):
        raise HTTPException(403, "Chỉ Quản trị")


@router.get("/status")
def status(user=Depends(current_user)):
    _admin(user)
    return {"token": bool(config.BASE_WF_TOKEN), "domain": config.BASE_DOMAIN, "workflow_id": config.BASE_WF_ID or None}


@router.get("/probe")
def probe(workflow_id: str = None, page_id: int = 1, user=Depends(current_user)):
    """Không có workflow_id: liệt kê các quy trình. Có workflow_id: cấu trúc quy trình + dò đường dẫn đọc nhiệm vụ."""
    _admin(user)
    wid = workflow_id or config.BASE_WF_ID
    if not wid:
        code, j = call("workflows/get", page_id=page_id)
        return {"http": code, "workflows": _shape(j)}
    out = {}
    code, j = call("workflow/get", id=wid)
    out["workflow"] = {"http": code, "data": _shape(j)}
    out["jobs"] = {}
    for p in JOB_PATHS:
        try:
            code, j = call(p, id=wid, workflow_id=wid, page_id=page_id)
            out["jobs"][p] = {"http": code, "data": _shape(j)}
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            out["jobs"][p] = {"error": str(e)[:200]}
    return out


@router.get("/probe-auth")
def probe_auth(user=Depends(current_user)):
    """Dò cách Base nhận token v2: thử các cách gửi, chỉ trả về thông báo của Base (không trả token)."""
    _admin(user)
    t = (config.BASE_WF_TOKEN or "").strip()
    u = _url("workflows/get")
    tries = {
        "form access_token_v2": dict(data={"access_token_v2": t}),
        "form access_token": dict(data={"access_token": t}),
        "form both": dict(data={"access_token": t, "access_token_v2": t}),
        "query access_token_v2": dict(params={"access_token_v2": t}),
        "json access_token_v2": dict(json={"access_token_v2": t}),
        "bearer": dict(headers={"Authorization": f"Bearer {t}"}),
        "bearer + form empty": dict(headers={"Authorization": f"Bearer {t}"}, data={"page_id": 1}),
        "header access_token_v2": dict(headers={"access_token_v2": t}),
        "header x-api-key": dict(headers={"x-api-key": t}),
    }
    out = {"fingerprint": {"len": len(t), "tail": t[-4:], "has_tilde": "~" in t, "raw_len": len(config.BASE_WF_TOKEN or "")}}
    for name, kw in tries.items():
        try:
            r = httpx.post(u, timeout=30, **kw)
            try:
                j = r.json()
                out[name] = {"http": r.status_code, "code": j.get("code"), "message": j.get("message"), "keys": list(j.keys())[:12]}
            except Exception:
                out[name] = {"http": r.status_code, "text": r.text[:120]}
        except Exception as e:  # noqa: BLE001
            out[name] = {"error": str(e)[:120]}
    return out


import json as _json
import re as _re

_WRITE = _re.compile(r"next|back|edit|creat|add|delet|remov|updat|move|done|fail|cancel|assign|comment|post|set|save|import")
_PATH = _re.compile(r"^[a-z]+(/[a-z._]+){0,3}$")


@router.get("/workflows")
def workflows(user=Depends(current_user)):
    """Danh sách quy trình trên Base: id + tên (để chọn quy trình xử lý đơn hàng)."""
    _admin(user)
    out, page = [], 1
    while page <= 20:
        code, j = call("workflows/get", page_id=page)
        items = (j or {}).get("workflows") or []
        if isinstance(items, dict):
            items = list(items.values())
        out += [{"id": w.get("id"), "name": w.get("name"), "stats": w.get("stats"), "since": w.get("since")} for w in items if isinstance(w, dict)]
        if not items or len(out) >= int((j or {}).get("total_items") or 0):
            break
        page += 1
    return out


@router.get("/call")
def raw_call(path: str, q: str = "{}", n: int = 2, depth: int = 6, user=Depends(current_user)):
    """Gọi thử một đường dẫn ĐỌC của Base (chặn mọi đường dẫn ghi), trả cấu trúc rút gọn."""
    _admin(user)
    if not _PATH.match(path) or _WRITE.search(path):
        raise HTTPException(400, "Chỉ cho phép đường dẫn đọc")
    code, j = call(path, **_json.loads(q))

    def sh(v, d=0):
        if isinstance(v, dict):
            return {k: ("***" if "token" in str(k).lower() else sh(x, d + 1)) for k, x in list(v.items())[:120]} if d < depth else "{…}"
        if isinstance(v, list):
            return {"_len": len(v), "_first": [sh(x, d + 1) for x in v[:n]]} if d < depth else "[…]"
        return v[:200] if isinstance(v, str) else v
    return {"http": code, "data": sh(j)}


# ---------------------------------------------------------------------------
# Đồng bộ nhiệm vụ của quy trình xử lý đơn hàng về CRM (chỉ đọc) + số liệu cho trang Hành trình đơn
# ---------------------------------------------------------------------------
import threading as _threading
import time as _time
from datetime import datetime as _dt, timedelta as _td

from . import db

_lock = _threading.Lock()
_CODE = _re.compile(r"\b(HD\d{4,}(?:\.\d+)?)\b", _re.I)
TZ = 7 * 3600  # giờ Việt Nam


def enabled():
    return bool(config.BASE_WF_TOKEN and config.BASE_WF_ID)


def _i(v):
    try:
        return int(float(v)) if v not in (None, "", "0", 0) else None
    except (TypeError, ValueError):
        return None


def _as_list(v):
    return list(v.values()) if isinstance(v, dict) else (v or [])


def _ok(code, j, what):
    if code != 200 or not isinstance(j, dict) or j.get("code") != 1:
        raise RuntimeError(f"Base {what}: {(j or {}).get('message') if isinstance(j, dict) else code}")
    return j


def sync_stages(con):
    code, j = call("workflow/get", id=config.BASE_WF_ID)
    w = _ok(code, j, "workflow/get").get("workflow") or {}
    rows = [(int(s["id"]), int(config.BASE_WF_ID), s.get("name"), s.get("metatype"), i)
            for i, s in enumerate(_as_list(w.get("stages"))) if isinstance(s, dict) and s.get("id")]
    if rows:
        con.execute("DELETE FROM base_stages WHERE workflow_id=?", (int(config.BASE_WF_ID),))
        con.executemany("INSERT OR REPLACE INTO base_stages(id,workflow_id,name,metatype,position) VALUES(?,?,?,?,?)", rows)
    con.commit()   # set_meta mở kết nối riêng: phải nhả khoá ghi trước
    db.set_meta("base_wf_name", w.get("name") or "")


def _job_row(x):
    m = _CODE.search(x.get("name") or "")
    amount = None
    for f in _as_list(x.get("form")):
        if isinstance(f, dict) and f.get("id") == "so_tien":
            try:
                amount = float(f.get("value") or 0)
            except (TypeError, ValueError):
                amount = None
    of = x.get("on_failed") or {}
    reason = ""
    if isinstance(of, dict):
        reason = str(of.get("reason") or of.get("value") or of.get("name") or of.get("note") or "")[:300]
    moves = [{"s": _i(mv.get("stage_id")), "u": mv.get("username"), "a": _i(mv.get("stage_start")), "b": _i(mv.get("stage_end")),
              "d": _i(mv.get("stage_deadline"))} for mv in _as_list(x.get("moves")) if isinstance(mv, dict)]
    return (int(x["id"]), _i(x.get("workflow_id")), x.get("name"), m.group(1).upper() if m else None, x.get("state"), _i(x.get("stage_id")),
            x.get("username"), x.get("creator_username"), _i(x.get("since")), _i(x.get("last_update")), _i(x.get("finish_at")),
            _i(x.get("stage_start")), _i(x.get("stage_deadline")), amount, reason, _json.dumps(moves, separators=(",", ":")))


def _norm(t):
    import unicodedata
    t = unicodedata.normalize("NFD", (t or "").lower().replace("đ", "d"))
    return _re.sub(r"[^a-z0-9 ]+", " ", "".join(c for c in t if unicodedata.category(c) != "Mn"))


def match_unlinked(con):
    """Nhiệm vụ cũ đặt tên theo khách (không có mã HD): ghép với hoá đơn KiotViet cùng ngày (±1) và đúng số tiền.
    Nhiều hoá đơn trùng tiền thì chọn hoá đơn có tên khách chứa tên nhiệm vụ; vẫn không rõ thì bỏ qua."""
    used = {r[0] for r in con.execute("SELECT invoice_code FROM base_jobs WHERE invoice_code IS NOT NULL")}
    n = 0
    for j in con.execute("SELECT id, name, since, amount FROM base_jobs WHERE invoice_code IS NULL AND amount > 0 AND since IS NOT NULL").fetchall():
        day = _dt.utcfromtimestamp(j["since"] + TZ)
        cands = [c for c in con.execute("""SELECT code, customer_name FROM invoices WHERE status <> 2 AND purchase_date >= ? AND purchase_date < ?
            AND (ABS(total - ?) < 1 OR ABS(COALESCE(net_total,total) - ?) < 1)""",
                                        ((day - _td(days=1)).strftime("%Y-%m-%d"), (day + _td(days=2)).strftime("%Y-%m-%d"), j["amount"], j["amount"])).fetchall()
                 if c["code"] not in used]
        if len(cands) > 1:
            key = [w for w in _norm(j["name"]).split() if len(w) > 1 and w not in ("chi", "anh", "em", "co", "vip", "kh")]
            cands = [c for c in cands if key and all(w in _norm(c["customer_name"]).split() for w in key)]
        if len(cands) == 1:
            con.execute("UPDATE base_jobs SET invoice_code=?, matched='amount' WHERE id=?", (cands[0]["code"], j["id"]))
            used.add(cands[0]["code"])
            n += 1
    return n


def sync_jobs(full=False):
    """Lần đầu (bảng trống) tải toàn bộ; các lần sau chỉ lấy nhiệm vụ cập nhật từ hôm qua."""
    if not enabled() or not _lock.acquire(blocking=False):
        return 0
    try:
        con = db.connect()
        try:
            sync_stages(con)
            con.commit()
            have = con.execute("SELECT COUNT(*) FROM base_jobs WHERE workflow_id=?", (int(config.BASE_WF_ID),)).fetchone()[0]
            full = full or not have
            # Base trả về rỗng nếu gửi cả limit lẫn updated_from -> lần cập nhật chỉ dùng updated_from (20 nhiệm vụ / trang)
            extra = {"limit": 100} if full else {"updated_from": (_dt.utcnow() + _td(seconds=TZ) - _td(days=2)).strftime("%d/%m/%Y")}
            per_page = 100 if full else 20
            n, page = 0, 1
            while page <= 600:
                code, j = None, None
                for attempt in range(4):
                    try:
                        code, j = call("workflow/jobs", id=config.BASE_WF_ID, page_id=page, **extra)
                        if code == 200 and isinstance(j, dict) and j.get("code") == 1:
                            break
                    except httpx.HTTPError as e:
                        log.warning("Base jobs trang %s: %s", page, e)
                    _time.sleep(2 * (attempt + 1))
                jobs = [x for x in _as_list(_ok(code, j, "workflow/jobs").get("jobs")) if isinstance(x, dict) and x.get("id")]
                if not jobs:
                    break
                con.executemany("""INSERT INTO base_jobs(id,workflow_id,name,invoice_code,state,stage_id,assignee,creator,since,
                    last_update,finish_at,stage_start,stage_deadline,amount,fail_reason,moves) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET workflow_id=excluded.workflow_id, name=excluded.name,
                    invoice_code=COALESCE(excluded.invoice_code, base_jobs.invoice_code), state=excluded.state, stage_id=excluded.stage_id,
                    assignee=excluded.assignee, creator=excluded.creator, since=excluded.since, last_update=excluded.last_update,
                    finish_at=excluded.finish_at, stage_start=excluded.stage_start, stage_deadline=excluded.stage_deadline,
                    amount=excluded.amount, fail_reason=excluded.fail_reason, moves=excluded.moves""",
                                [_job_row(x) for x in jobs])
                con.commit()
                n += len(jobs)
                if n >= int(j.get("total_items") or 0) or len(jobs) < per_page:
                    break
                page += 1
            match_unlinked(con)
            con.commit()
            db.set_meta("base_synced_at", _dt.utcnow().isoformat(timespec="seconds") + "Z")
            db.set_meta("base_synced_n", str(n))
            return n
        finally:
            con.close()
    finally:
        _lock.release()


@router.post("/sync")
def sync_now(full: bool = False, user=Depends(current_user)):
    _admin(user)
    _threading.Thread(target=lambda: sync_jobs(full=full), daemon=True).start()
    return {"ok": True}


@router.get("/sync-status")
def sync_status(user=Depends(current_user)):
    _admin(user)
    return {"jobs": db.one("SELECT COUNT(*) n, SUM(invoice_code IS NULL) no_code, MIN(since) first, MAX(last_update) last FROM base_jobs"),
            "synced_at": db.get_meta("base_synced_at"), "last_n": db.get_meta("base_synced_n"), "running": _lock.locked()}


def _ts(v):
    return (_dt.utcfromtimestamp(v + TZ)).strftime("%Y-%m-%d %H:%M") if v else None


def _epoch(d, end=False):
    """'YYYY-MM-DD…' (giờ VN) -> epoch."""
    x = _dt.strptime(str(d)[:10], "%Y-%m-%d") + (_td(days=1) if end else _td())
    return int((x - _dt(1970, 1, 1)).total_seconds()) - TZ


def journey(f, t, sale_sql="", sale_params=()):
    """Số liệu Base cho trang Hành trình đơn. sale_sql: điều kiện theo sale trên bảng customers c (đã ghép qua hoá đơn)."""
    if not enabled():
        return None
    stages = db.rows("SELECT id, name, metatype, position FROM base_stages WHERE workflow_id=? ORDER BY position", (int(config.BASE_WF_ID),))
    if not stages:
        return {"ready": False, "stages": []}
    now = int(_time.time())
    a, b = _epoch(f), _epoch(t, end=True)
    join = "LEFT JOIN invoices i ON i.code = j.invoice_code"
    if sale_sql:
        join = "JOIN invoices i ON i.code = j.invoice_code JOIN customers c ON c.id = i.customer_id"
    wf = "j.workflow_id = ?"
    wp = (int(config.BASE_WF_ID),)
    # 1. Đang nằm ở từng bước (mọi thời điểm)
    cur = {r["stage_id"]: r for r in db.rows(f"""SELECT j.stage_id, COUNT(*) n, COALESCE(SUM(j.amount),0) amount,
        SUM(CASE WHEN j.stage_deadline IS NOT NULL AND j.stage_deadline < ? THEN 1 ELSE 0 END) late,
        MIN(j.stage_start) oldest FROM base_jobs j {join} WHERE {wf} AND j.state='active' {sale_sql} GROUP BY 1""", (now,) + wp + sale_params)}
    # 2. Thời gian từng bước: từ các lần chuyển bước đã xong của nhiệm vụ tạo trong kỳ
    dur = {}
    people = {}
    per = db.rows(f"SELECT j.state, j.since, j.finish_at, j.fail_reason, j.moves FROM base_jobs j {join} WHERE {wf} AND j.since >= ? AND j.since < ? {sale_sql}", wp + (a, b) + sale_params)
    done = failed = 0
    total_secs = []
    reasons = {}
    for r in per:
        if r["state"] == "done":
            done += 1
            if r["finish_at"] and r["since"]:
                total_secs.append(r["finish_at"] - r["since"])
        elif r["state"] == "failed":
            failed += 1
            k = r["fail_reason"] or "(không ghi lý do)"
            reasons[k] = reasons.get(k, 0) + 1
        for mv in _json.loads(r["moves"] or "[]"):
            if mv.get("a") and mv.get("b") and mv["b"] >= mv["a"]:
                d = dur.setdefault(mv["s"], [0, 0, 0])
                d[0] += 1
                d[1] += mv["b"] - mv["a"]
                d[2] += 1 if mv.get("d") and mv["b"] > mv["d"] else 0
                p = people.setdefault((mv["s"], mv.get("u") or "?"), [0, 0, 0])
                p[0] += 1
                p[1] += mv["b"] - mv["a"]
                p[2] += 1 if mv.get("d") and mv["b"] > mv["d"] else 0
    out_stages = []
    for s in stages:
        c, d = cur.get(s["id"]) or {}, dur.get(s["id"]) or [0, 0, 0]
        out_stages.append({"id": s["id"], "name": s["name"], "type": s["metatype"], "n": c.get("n", 0), "amount": c.get("amount", 0),
                           "late": c.get("late", 0), "oldest_h": round((now - c["oldest"]) / 3600, 1) if c.get("oldest") else None,
                           "passed": d[0], "avg_h": round(d[1] / d[0] / 3600, 1) if d[0] else None,
                           "late_rate": round(d[2] / d[0] * 100, 1) if d[0] else None})
    sname = {s["id"]: s["name"] for s in stages}
    by_person = sorted(({"stage": sname.get(k[0], str(k[0])), "user": k[1], "n": v[0], "avg_h": round(v[1] / v[0] / 3600, 1),
                         "late_rate": round(v[2] / v[0] * 100, 1)} for k, v in people.items() if v[0] >= 3),
                       key=lambda x: (x["stage"], -x["n"]))
    # 3. Đơn kẹt: đang xử lý, quá hạn bước hiện tại lâu nhất
    stuck = db.rows(f"""SELECT j.id, j.name, j.invoice_code code, j.stage_id, j.assignee, j.amount, j.since, j.stage_start, j.stage_deadline,
        i.customer_name, i.sold_by_name FROM base_jobs j {join} WHERE {wf} AND j.state='active' {sale_sql}
        ORDER BY (j.stage_deadline IS NULL), j.stage_deadline LIMIT 300""", wp + sale_params)
    for r in stuck:
        r["stage"] = sname.get(r["stage_id"], "")
        r["age_days"] = round((now - r["since"]) / 86400, 1) if r["since"] else None
        r["stage_h"] = round((now - r["stage_start"]) / 3600, 1) if r["stage_start"] else None
        r["late_h"] = round((now - r["stage_deadline"]) / 3600, 1) if r["stage_deadline"] and r["stage_deadline"] < now else 0
        r["since"] = _ts(r["since"])
    # 4. Hoá đơn hoàn thành trong kỳ trên KiotViet mà không có nhiệm vụ trên Base
    sj = "JOIN customers c ON c.id = i.customer_id" if sale_sql else ""
    first = db.one("SELECT MIN(since) m FROM base_jobs WHERE workflow_id=? AND invoice_code IS NOT NULL AND matched IS NULL", wp)["m"]
    first_d = _ts(first)[:10] if first else None
    missing, missing_n = [], 0
    if first_d:
        cond = f"""FROM invoices i {sj} WHERE i.status=1 AND i.purchase_date BETWEEN ? AND ? AND substr(i.purchase_date,1,10) >= ?
            AND NOT EXISTS (SELECT 1 FROM base_jobs j WHERE j.invoice_code = i.code) {sale_sql}"""
        p = (f, t, first_d) + sale_params
        missing_n = db.one("SELECT COUNT(*) n " + cond, p)["n"]
        missing = db.rows("SELECT i.code, i.purchase_date, i.customer_name, i.sold_by_name, i.branch_name, COALESCE(i.net_total,i.total) total " + cond + " ORDER BY i.purchase_date DESC LIMIT 300", p)
    return {"ready": True, "workflow": db.get_meta("base_wf_name") or "", "synced_at": db.get_meta("base_synced_at"),
            "missing_from": first_d, "unlinked": db.one("SELECT COUNT(*) n FROM base_jobs WHERE workflow_id=? AND invoice_code IS NULL", wp)["n"],
            "stages": out_stages, "by_person": by_person, "stuck": stuck, "missing": missing, "missing_n": missing_n,
            "period": {"total": len(per), "done": done, "failed": failed, "active": len(per) - done - failed,
                       "avg_total_h": round(sum(total_secs) / len(total_secs) / 3600, 1) if total_secs else None,
                       "reasons": sorted(reasons.items(), key=lambda x: -x[1])},
            "active_total": sum(s["n"] for s in out_stages), "late_total": sum(s["late"] for s in out_stages)}


def job_detail(code=None, job_id=None, sale_sql="", sale_params=()):
    join = "LEFT JOIN invoices i ON i.code = j.invoice_code"
    if sale_sql:
        join = "JOIN invoices i ON i.code = j.invoice_code JOIN customers c ON c.id = i.customer_id"
    where, p = ("j.id = ?", (job_id,)) if job_id else ("j.invoice_code = ?", ((code or "").upper(),))
    rows = db.rows(f"""SELECT j.*, i.customer_name, i.customer_id, i.sold_by_name, i.branch_name, i.purchase_date, i.status_value inv_status,
        COALESCE(i.net_total,i.total) inv_total, i.total_payment FROM base_jobs j {join} WHERE {where} {sale_sql} ORDER BY j.since""", p + sale_params)
    sname = {s["id"]: s["name"] for s in db.rows("SELECT id, name FROM base_stages")}
    now = int(_time.time())
    out = []
    for r in rows:
        steps = []
        for mv in _json.loads(r.pop("moves") or "[]"):
            end = mv.get("b")
            steps.append({"stage": sname.get(mv.get("s"), str(mv.get("s"))), "user": mv.get("u"), "start": _ts(mv.get("a")), "end": _ts(end),
                          "hours": round(((end or now) - mv["a"]) / 3600, 1) if mv.get("a") else None, "current": not end and r["state"] == "active",
                          "late": bool(mv.get("d") and (end or now) > mv["d"]), "deadline": _ts(mv.get("d"))})
        r["steps"] = steps
        r["stage"] = sname.get(r["stage_id"], "")
        r["total_h"] = round(((r["finish_at"] or now) - r["since"]) / 3600, 1) if r["since"] else None
        for k in ("since", "last_update", "finish_at", "stage_start", "stage_deadline"):
            r[k] = _ts(r[k])
        r["url"] = f"https://workflow.{config.BASE_DOMAIN}/job-{r['id']}"
        out.append(r)
    return out
