"""Chiến dịch banner: sale ghi danh sách khách đã đăng banner — đã gửi content (kèm ảnh minh chứng) và link bài khách đăng.

Mỗi chiến dịch là một tab (VD "Chiến dịch Hàn Quốc T4"), trong tab chia theo team sale như sheet cũ.
Quyền: sale thấy khách của cả team mình, sửa khách mình phụ trách; trưởng nhóm sửa cả team; quản lý / BGĐ (quyền manage, task_all)
và tài khoản phạm vi Tất cả (VD Marketing) thấy và sửa tất cả (full, team_names); tạo / sửa / đóng chiến dịch: manage, task_all hoặc
event_edit — người điều phối, trưởng nhóm sale (manager).
"""
import csv
import io
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from . import db, work
from .main_auth import can, current_user, is_admin, team_names
from .reports import sale_expr

router = APIRouter(prefix="/api/banner")
FILE_RE = re.compile(r"/api/files/[A-Za-z0-9_-]{20,40}\.(jpg|png|webp|pdf)")
NO_TEAM = "Khác"


def full(u):
    """Quản trị / quản lý dữ liệu / BGĐ: xem và sửa mọi team."""
    return is_admin(u) or can(u, "manage") or can(u, "task_all")


def manager(u):
    """Tạo / sửa / đóng chiến dịch: thêm người điều phối (trưởng nhóm sale có event_edit)."""
    return full(u) or can(u, "event_edit")


def _see(u):
    """Tên sale được xem (None = tất cả): sale xem cả team, trưởng nhóm xem team mình."""
    return None if full(u) else team_names(u, team=True)


def _edit(u):
    """Tên sale được sửa (None = tất cả): sale sửa khách của mình, trưởng nhóm cả team."""
    return None if full(u) else team_names(u)


def _teams():
    return {r["sale"]: r["team"] for r in db.rows("SELECT sale, team FROM teams") if r["team"]}


def _iso():
    return work._iso(work.now())


def _emit(text=None, by=None):
    try:
        from . import live
        live.emit("banner", who=by, text=text)
    except Exception:
        pass


def _camp(cid):
    c = db.one("SELECT * FROM banner_campaigns WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404, "Không thấy chiến dịch")
    return c


def _row_out(r, teams, edit):
    r = dict(r)
    r["proof"] = json.loads(r["proof"] or "[]")
    r["team"] = teams.get(r["sale"] or "", NO_TEAM)
    r["can_edit"] = edit is None or (r["sale"] or "") in edit
    return r


@router.get("")
def overview(campaign: int = None, user=Depends(current_user)):
    camps = db.rows("""SELECT c.*, (SELECT COUNT(*) FROM banner_rows r WHERE r.campaign_id=c.id) n
                       FROM banner_campaigns c ORDER BY CASE c.status WHEN 'open' THEN 0 ELSE 1 END, c.position, c.id DESC""")
    c = next((x for x in camps if x["id"] == campaign), None) or (camps[0] if camps else None)
    see, edit, teams = _see(user), _edit(user), _teams()
    rows = []
    if c:
        q, p = "SELECT * FROM banner_rows WHERE campaign_id=?", [c["id"]]
        if see is not None:
            q += f" AND COALESCE(sale,'') IN ({','.join('?' * len(see))})"
            p += list(see)
        rows = [_row_out(r, teams, edit) for r in db.rows(q + " ORDER BY id", tuple(p))]
    order = {t: i for i, t in enumerate(dict.fromkeys(r["team"] for r in db.rows("SELECT team FROM teams ORDER BY position, team") if r["team"]))}
    rows.sort(key=lambda r: (order.get(r["team"], 999), r["team"], r["sale"] or "", r["id"]))
    return {"campaigns": camps, "campaign": c, "rows": rows,
            "me": {"manage": manager(user), "sale": user.get("sale_name") or "", "edit_sales": edit},
            "teams": list(order)}


@router.post("/campaign")
async def campaign_save(request: Request, user=Depends(current_user)):
    if not manager(user):
        raise HTTPException(403, "Chỉ quản lý / trưởng nhóm / người điều phối tạo và sửa chiến dịch")
    b = await request.json()
    with db.cursor() as con:
        if b.get("id") and b.get("delete"):
            if con.execute("SELECT 1 FROM banner_rows WHERE campaign_id=?", (int(b["id"]),)).fetchone():
                raise HTTPException(409, "Chiến dịch đã có khách — chỉ đóng được, không xoá")
            con.execute("DELETE FROM banner_campaigns WHERE id=?", (int(b["id"]),))
            return {"ok": True}
        name = str(b.get("name") or "").strip()[:150]
        if not name:
            raise HTTPException(400, "Nhập tên chiến dịch")
        vals = dict(name=name, note=str(b.get("note") or "")[:2000], start_d=str(b.get("start") or "")[:10] or None,
                    end_d=str(b.get("end") or "")[:10] or None, status="closed" if b.get("status") == "closed" else "open",
                    updated=_iso())
        if b.get("id"):
            _camp(int(b["id"]))
            con.execute(f"UPDATE banner_campaigns SET {','.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), int(b["id"])))
            cid = int(b["id"])
        else:
            cid = con.execute(f"INSERT INTO banner_campaigns({','.join(vals)},created,created_by) VALUES({','.join('?' * len(vals))},?,?)",
                              (*vals.values(), _iso(), user["username"])).lastrowid
    _emit(by=user["username"])
    return {"ok": True, "id": cid}


@router.post("/rows")
async def rows_add(request: Request, user=Depends(current_user)):
    """Thêm khách: customer_ids (chọn từ ô tìm), codes (dán nhiều mã KH, mỗi dòng một mã) hoặc name (khách ngoài KiotViet)."""
    b = await request.json()
    c = _camp(int(b.get("campaign_id") or 0))
    if c["status"] != "open":
        raise HTTPException(409, "Chiến dịch đã đóng")
    edit = _edit(user)
    ids = [int(x) for x in (b.get("customer_ids") or []) if str(x).isdigit()]
    # dán được cả cột "Khách hàng" của sheet cũ ("KH002346 - Chị … - My LyByn"): chỉ lấy mã KH trong mỗi dòng
    codes = list(dict.fromkeys(x.upper() for x in re.findall(r"(?<![A-Za-z0-9])[A-Za-z]{2,4}\d+(?![A-Za-z0-9])", str(b.get("codes") or ""))))
    found = []
    if ids:
        found += db.rows(f"SELECT c.id, c.code, c.name, {sale_expr()} sale FROM customers c WHERE c.id IN ({','.join('?' * len(ids))})", tuple(ids))
    if codes:
        found += db.rows(f"SELECT c.id, c.code, c.name, {sale_expr()} sale FROM customers c WHERE UPPER(c.code) IN ({','.join('?' * len(codes))})",
                         tuple(codes))
    missing = sorted(set(codes) - {(f["code"] or "").upper() for f in found})
    added, skipped, denied = 0, 0, []
    now = _iso()
    with db.cursor() as con:
        have = {r[0] for r in con.execute("SELECT customer_id FROM banner_rows WHERE campaign_id=? AND customer_id IS NOT NULL", (c["id"],))}
        for f in {x["id"]: x for x in found}.values():
            sale = f["sale"] if f["sale"] != "(Chưa gán)" else (user.get("sale_name") or "")
            if edit is not None and sale not in edit:
                denied.append(f["code"])
                continue
            if f["id"] in have:
                skipped += 1
                continue
            con.execute("""INSERT INTO banner_rows(campaign_id,customer_id,code,name,sale,sent,proof,created,created_by,updated,updated_by)
                           VALUES(?,?,?,?,?,0,'[]',?,?,?,?)""", (c["id"], f["id"], f["code"], f["name"], sale, now, user["username"], now, user["username"]))
            added += 1
        name = str(b.get("name") or "").strip()[:200]
        if name:
            sale = str(b.get("sale") or "").strip() if b.get("sale") else (user.get("sale_name") or "")
            if edit is not None and sale not in edit:
                raise HTTPException(403, "Tài khoản chưa gắn tên sale — nhờ quản trị gắn tên sale để thêm khách")
            con.execute("""INSERT INTO banner_rows(campaign_id,customer_id,code,name,sale,sent,proof,created,created_by,updated,updated_by)
                           VALUES(?,NULL,'',?,?,0,'[]',?,?,?,?)""", (c["id"], name, sale, now, user["username"], now, user["username"]))
            added += 1
    if added:
        _emit(by=user["username"])
    return {"ok": True, "added": added, "skipped": skipped, "missing": missing, "denied": denied}


def _nm(v):
    import unicodedata
    v = unicodedata.normalize("NFD", str(v or "").lower().replace("đ", "d"))
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in v if unicodedata.category(c) != "Mn")).strip()


@router.post("/import")
async def rows_import(request: Request, user=Depends(current_user)):
    """Nhập cả sheet theo dõi cũ một lần (chỉ quản lý): items = [{code, name, sale, sent, post_url, note}].
    Có mã KH thì ghép theo mã. Không có mã: ghép với khách KiotViet của đúng sale đó khi tên khách chứa trọn cụm tên trong sheet
    và chỉ có đúng một khách khớp; không chắc thì giữ là khách ngoài KiotViet (tên + sale như sheet). dry=true: chỉ đếm, không ghi."""
    if not full(user):
        raise HTTPException(403, "Chỉ quản lý nhập cả sheet")
    b = await request.json()
    c = _camp(int(b.get("campaign_id") or 0))
    if c["status"] != "open":
        raise HTTPException(409, "Chiến dịch đã đóng")
    items = list(b.get("items") or [])[:3000]
    cust = db.rows(f"SELECT c.id, c.code, c.name, {sale_expr()} sale FROM customers c")
    by_code = {(r["code"] or "").strip().upper(): r for r in cust if r["code"]}
    by_sale = {}
    for r in cust:
        by_sale.setdefault(r["sale"] or "", []).append((f" {_nm(r['name'])} ", r))
    res = {"added": 0, "updated": 0, "by_code": 0, "by_name": 0, "outside": 0, "dup": 0, "missing": [], "outside_names": []}
    now = _iso()
    with db.cursor() as con:
        have = {}
        for r in con.execute("SELECT id, customer_id, name, sale, sent, post_url FROM banner_rows WHERE campaign_id=?", (c["id"],)).fetchall():
            have[("c", r["customer_id"]) if r["customer_id"] else ("n", _nm(r["name"]), r["sale"] or "")] = dict(r)
        for it in items:
            name, sale = str(it.get("name") or "").strip()[:200], str(it.get("sale") or "").strip()
            code = str(it.get("code") or "").strip().upper()
            f = by_code.get(code) if code else None
            if code and not f:
                res["missing"].append(code)
            how = "by_code" if f else ""
            n = _nm(name)
            if not f and len(n) >= 5 and len(n.split()) >= 2:
                hit = [r for nm, r in by_sale.get(sale, []) if f" {n} " in nm]
                if len(hit) == 1:
                    f, how = hit[0], "by_name"
            if not f and not name:
                continue
            url = str(it.get("post_url") or "").strip()[:500]
            url = url if re.match(r"https?://", url, re.I) else ""
            sent = 1 if it.get("sent") else 0
            key = ("c", f["id"]) if f else ("n", n, sale)
            old = have.get(key)
            if old:                                   # khách lặp lại trong sheet / nhập lại: chỉ bổ sung phần còn thiếu
                res["dup"] += 1
                up = {}
                if sent and not old["sent"]:
                    up.update(sent=1, sent_at=now)
                if url and not old["post_url"]:
                    up.update(post_url=url, posted_at=now)
                if up and not b.get("dry"):
                    con.execute(f"UPDATE banner_rows SET {','.join(k + '=?' for k in up)}, updated=?, updated_by=? WHERE id=?",
                                (*up.values(), now, user["username"], old["id"]))
                if up:
                    old.update(up)
                    res["updated"] += 1
                continue
            row_sale = (f["sale"] if f and f["sale"] != "(Chưa gán)" else "") or sale
            res[how or "outside"] += 1
            if not f:
                res["outside_names"].append(f"{name} ({sale})")
            res["added"] += 1
            rid = None
            if not b.get("dry"):
                rid = con.execute("""INSERT INTO banner_rows(campaign_id,customer_id,code,name,sale,sent,sent_at,proof,post_url,posted_at,note,
                                     created,created_by,updated,updated_by) VALUES(?,?,?,?,?,?,?,'[]',?,?,?,?,?,?,?)""",
                                  (c["id"], f["id"] if f else None, f["code"] if f else "", f["name"] if f else name, row_sale, sent,
                                   now if sent else None, url, now if url else None, str(it.get("note") or "")[:1000],
                                   now, user["username"], now, user["username"])).lastrowid
            have[key] = {"id": rid, "sent": sent, "post_url": url}
    if res["added"] and not b.get("dry"):
        _emit(by=user["username"])
    return res


def _row(rid, user):
    r = db.one("SELECT * FROM banner_rows WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404, "Không thấy dòng")
    see, edit = _see(user), _edit(user)
    if see is not None and (r["sale"] or "") not in see:
        raise HTTPException(404, "Không thấy dòng")
    if edit is not None and (r["sale"] or "") not in edit:
        raise HTTPException(403, "Bạn chỉ sửa được khách mình phụ trách")
    if _camp(r["campaign_id"])["status"] != "open":
        raise HTTPException(409, "Chiến dịch đã đóng")
    return r


@router.post("/row/{rid}")
async def row_save(rid: int, request: Request, user=Depends(current_user)):
    b = await request.json()
    r = _row(rid, user)
    vals = {}
    proof = json.loads(r["proof"] or "[]")
    if b.get("proof_add"):
        u = str(b["proof_add"])
        if not FILE_RE.fullmatch(u):
            raise HTTPException(400, "Ảnh minh chứng không hợp lệ")
        if u not in proof:
            proof.append(u)
        vals["proof"] = json.dumps(proof[-10:])
        if not r["sent"]:
            vals.update(sent=1, sent_at=_iso())            # có ảnh minh chứng = đã gửi content
    if b.get("proof_remove"):
        proof = [x for x in proof if x != b["proof_remove"]]
        vals["proof"] = json.dumps(proof)
    if "sent" in b:
        vals["sent"] = 1 if b["sent"] else 0
        vals["sent_at"] = (r["sent_at"] or _iso()) if b["sent"] else None
    if "post_url" in b:
        u = str(b.get("post_url") or "").strip()[:500]
        if u and not re.match(r"https?://", u, re.I):
            raise HTTPException(400, "Link bài đăng phải bắt đầu bằng http:// hoặc https://")
        vals["post_url"] = u
        vals["posted_at"] = (r["posted_at"] or _iso()) if u else None
    if "note" in b:
        vals["note"] = str(b.get("note") or "")[:1000]
    if "name" in b and not r["customer_id"]:
        vals["name"] = str(b.get("name") or "").strip()[:200] or r["name"]
    if "sale" in b:
        s = str(b.get("sale") or "").strip()
        edit = _edit(user)
        if edit is not None and s not in edit:
            raise HTTPException(403, "Chỉ chuyển cho sale trong phạm vi của bạn")
        vals["sale"] = s
    if not vals:
        return {"ok": True}
    vals.update(updated=_iso(), updated_by=user["username"])
    with db.cursor() as con:
        con.execute(f"UPDATE banner_rows SET {','.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), rid))
    _emit(by=user["username"])
    return {"ok": True, "row": _row_out(db.one("SELECT * FROM banner_rows WHERE id=?", (rid,)), _teams(), _edit(user))}


@router.post("/row/{rid}/delete")
def row_delete(rid: int, user=Depends(current_user)):
    _row(rid, user)
    with db.cursor() as con:
        con.execute("DELETE FROM banner_rows WHERE id=?", (rid,))
    _emit(by=user["username"])
    return {"ok": True}


def _safe(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/export.csv")
def export(campaign: int, user=Depends(current_user)):
    d = overview(campaign, user)
    if not d["campaign"]:
        raise HTTPException(404, "Không thấy chiến dịch")
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf)
    w.writerow(["Team", "STT", "Mã KH", "Khách hàng", "Sale phụ trách", "Đã gửi content", "Số ảnh minh chứng", "Link bài đăng của KH", "Ghi chú"])
    stt = {}
    for r in d["rows"]:
        stt[r["team"]] = stt.get(r["team"], 0) + 1
        w.writerow([_safe(x) for x in (r["team"], stt[r["team"]], r["code"], r["name"], r["sale"], "Có" if r["sent"] else "",
                                       len(r["proof"]), r["post_url"], r["note"])])
    from urllib.parse import quote
    fn = f"Banner-{d['campaign']['name']}.csv".replace("/", "-")
    return StreamingResponse(iter([buf.getvalue().encode("utf-8")]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}"})
