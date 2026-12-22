"""Chạy song song Base ↔ CRM cho QT Xử lý đơn hàng: nhiệm vụ trên Base (bảng base_jobs, đồng bộ cùng KiotViet) thành phiếu
trên trang Quy trình của CRM, đứng đúng bước như Base.

- Chỉ đọc Base, không ghi gì sang Base.
- Lấy nhiệm vụ tạo trên Base từ ngày `base_from` (cài đặt của mẫu Xử lý đơn hàng; mặc định 30 ngày trước lúc bật).
  Nhiệm vụ cũ hơn vẫn xem được ở Hành trình đơn.
- Mỗi lần đồng bộ: nhiệm vụ mới → tạo phiếu; Base đã sang bước sau → phiếu CRM tiến theo (không bao giờ lùi);
  Base xong / thất bại → phiếu CRM đóng theo. Người dùng thao tác trên CRM vẫn được (chạy song song).
- Người làm trên phiếu: CRM tự giao theo quy tắc của bước (tài khoản Base khác tài khoản CRM).
- Phiếu gắn hoá đơn KiotViet (khi Base ghi mã HD), nên lúc bật tự tạo phiếu từ KiotViet sẽ không sinh trùng.
"""
import json
import logging
import re
from datetime import datetime, timedelta, timezone

from . import db, workflow as wf

log = logging.getLogger("wf_base")
VN = timezone(timedelta(hours=7))
DAYS = 30


def _t(epoch):
    """Giây (Base) -> chuỗi giờ Việt Nam như phiếu CRM."""
    return wf._iso(datetime.fromtimestamp(epoch, VN).replace(tzinfo=None)) if epoch else None


def _stage_map(steps):
    """id giai đoạn Base -> số bước CRM (theo "Bước n" ở đầu tên giai đoạn) | "done" | "failed"."""
    by_base = {(s.get("base") or "").strip().lower(): i for i, s in enumerate(steps)}
    out = {}
    for s in db.rows("SELECT id, name, metatype FROM base_stages"):
        if s["metatype"] in ("done", "failed"):
            out[s["id"]] = s["metatype"]
            continue
        m = re.match(r"\s*(bước\s*\d+)", (s["name"] or "").lower())
        if m and re.sub(r"\s+", " ", m.group(1)) in by_base:
            out[s["id"]] = by_base[re.sub(r"\s+", " ", m.group(1))]
    return out


def base_from(tp):
    """Ngày bắt đầu lấy nhiệm vụ Base. Lần đầu: 30 ngày trước, lưu vào cài đặt mẫu để các lần sau giữ nguyên."""
    f = (tp["cfg"].get("base_from") or "").strip()
    if f:
        return f
    f = (wf._now() - timedelta(days=DAYS)).date().isoformat()
    cfg = json.loads(db.one("SELECT cfg FROM wf_templates WHERE code='xld'")["cfg"] or "{}")
    cfg["base_from"] = f
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=? WHERE code='xld'", (json.dumps(cfg, ensure_ascii=False),))
    return f


def mirror():
    tp = wf.template("xld")
    if not tp or tp["active"] != 1 or not db.one("SELECT 1 FROM base_stages LIMIT 1"):
        return {"skipped": True}
    if (tp["cfg"].get("base_from") or "") == "off":
        return {"skipped": True}
    steps = tp["steps"]
    smap = _stage_map(steps)
    frm = base_from(tp)
    since = int(datetime.fromisoformat(frm).replace(tzinfo=VN).timestamp())
    jobs = db.rows("SELECT * FROM base_jobs WHERE since >= ? ORDER BY since", (since,))
    have = {}
    for r in db.rows("SELECT id, data FROM wf_tickets WHERE tpl='xld' AND data LIKE '%\"base\"%'"):
        b = (json.loads(r["data"] or "{}").get("base") or {}).get("id")
        if b:
            have[int(b)] = r["id"]
    by_inv = {(r["invoice_code"] or "").upper(): r["id"] for r in db.rows("SELECT id, invoice_code FROM wf_tickets WHERE tpl='xld' AND invoice_code IS NOT NULL")}
    ppl, hol = wf.people(), wf._holidays()
    res = {"created": 0, "moved": 0, "closed": 0}
    with db.cursor() as con:
        for j in jobs:
            to = smap.get(j["stage_id"])
            if to is None:
                continue
            code = (j["invoice_code"] or "").upper()
            tid = have.get(j["id"]) or (by_inv.get(code) if code else None)
            if tid is None:
                if to in ("done", "failed") and (j["finish_at"] or 0) < since:
                    continue
                inv = db.one("SELECT * FROM invoices WHERE UPPER(code)=?", (code,)) if code else None
                fields = wf._doc_fields(inv, "invoice") if inv else {
                    "title": j["name"] or f"Base #{j['id']}", "amount": j["amount"], "doc_type": "base", "doc_id": j["id"],
                    "doc_code": None, "invoice_code": code or None}
                tid, _ = wf._insert(con, tp, fields, "base", hol, data={"base": {"id": j["id"], "name": j["name"]}})
                con.execute("UPDATE wf_tickets SET created=? WHERE id=?", (_t(j["since"]) or wf._iso(wf._now()), tid))
                res["created"] += 1
            t = wf._load(dict(con.execute("SELECT * FROM wf_tickets WHERE id=?", (tid,)).fetchone()))
            t["_data"].setdefault("base", {}).update(id=j["id"], name=j["name"], stage=j["stage_id"], user=j["assignee"])
            if t["status"] != "open":
                wf._save(con, t)
                continue
            if to in ("done", "failed"):
                if to == "done":
                    t["step"] = len(steps) - 1
                t.update(status=to, closed=_t(j["finish_at"]) or wf._iso(wf._now()), due=None,
                         fail_reason=(j["fail_reason"] or "Thất bại trên Base") if to == "failed" else t.get("fail_reason"))
                wf._save(con, t)
                wf._log(con, tid, "base", "done" if to == "done" else "fail", t["step"], None, "Theo Base: " + ("hoàn thành" if to == "done" else (j["fail_reason"] or "thất bại")))
                res["closed"] += 1
            elif to > t["step"]:
                frm_step = t["step"]
                wf._enter(t, to, steps, ppl, hol)
                if j["stage_start"]:
                    t["step_at"] = _t(j["stage_start"])
                if j["stage_deadline"]:
                    t["due"] = _t(j["stage_deadline"])
                wf._save(con, t)
                wf._log(con, tid, "base", "next", frm_step, to, f"Theo Base ({j['assignee'] or ''})")
                res["moved"] += 1
            else:
                wf._save(con, t)
    if any(res.values()):
        log.info("Base → Quy trình: %s", res)
    return res
