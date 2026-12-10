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
