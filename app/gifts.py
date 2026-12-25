"""Hàng tặng — tab "Hàng tặng" của trang Hàng hoá (khoá trang `gifts`): theo dõi quà có tặng đúng theo sản phẩm không.

Làm thay phần kế toán đang gõ tay ở từng tab ngày của file "THEO DÕI HÀNG TẶNG" (cột KD lên đơn, Ghi chú, KM):
  * dòng 0 đồng trên hoá đơn KiotViet trong ngày = hàng tặng (gifts_core.load_groups gom hoá đơn có quà thành nhóm);
  * tra 2 tab "HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG" / "HÀNG TẶNG ĐỘC QUYỀN" của file "HÀNG HÓA & CHÍNH SÁCH BÁN HÀNG"
    (gift_rules, luật theo ngày) xem quà thuộc chương trình của sản phẩm nào, tặng đúng / thừa / sai (gifts_core.check);
  * mỗi mã quà một dòng như tab ngày: KD lên đơn, ghi chú "KD … lên đơn … mua … tặng … (chương trình …)", nhóm KM; xuất Excel đúng cột.
Chỉ để theo dõi: không tính thưởng / phạt, không lưu kết quả — mỗi lần xem tính lại từ hoá đơn + luật (CRM chỉ đọc KiotViet / sheet).
Quyền: trang `gifts` (main_auth.API_PAGES chặn sẵn). Quản lý dữ liệu / xem việc mọi người thấy mọi hoá đơn; người khác thấy nhóm hoá đơn có
người bán trong phạm vi của mình (scope). Sửa luật, cài đặt: quản lý dữ liệu (is_mgr). Xuất Excel: quyền export. "Đọc lại sheet": ai có trang.
"""
import re
import threading
import time
from collections import Counter
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from . import db, excel, gift_rules, gifts_core as gc, gsheet, todo, work
from .main_auth import can, current_user, is_mgr, pick_sales, scope

router = APIRouter(prefix="/api/gifts")

MAX_DAYS = 93                      # khoảng ngày tối đa một lần xem / xuất
SYNC_GAP = 60                      # giây: nút "Đọc lại sheet" tối đa một lần / phút (mỗi tiến trình)
EXPIRED_DAYS = 90                  # tab Luật tặng: hiện cả luật đã hết trong 90 ngày gần đây
INV_STATUS = {1: "Hoàn thành", 2: "Đã huỷ", 3: "Đang xử lý", 5: "Không giao được"}
NOTE_VERDICT = ("wrong", "ended", "review")   # ghi chú thêm "→ <kết quả>" (Tặng thừa ghi kèm số thừa; Chưa có CT đã ghi trong ngoặc)
_sync_at = [None]                  # lúc bấm "Đọc lại sheet" gần nhất (time.monotonic)
_sync_gate = threading.Lock()


def _who(user):
    return user.get("display_name") or user["username"]


def _full(user):
    """Thấy mọi hoá đơn có quà: quản lý dữ liệu (kế toán, BGĐ, quản trị) hoặc quyền xem việc mọi người."""
    return is_mgr(user) or todo.full(user)


async def _body(request):
    try:
        b = await request.json()
    except ValueError:
        raise HTTPException(400, "Dữ liệu gửi lên không hợp lệ")
    if not isinstance(b, dict):
        raise HTTPException(400, "Dữ liệu gửi lên không hợp lệ")
    return b


def _date(s, label):
    try:
        return date.fromisoformat(str(s).strip()[:10])
    except ValueError:
        raise HTTPException(400, f"{label} chưa đúng (dạng YYYY-MM-DD)")


def _range(frm, to):
    """Khoảng ngày xem (giờ VN): mặc định hôm qua; chỉ có một đầu thì xem đúng ngày đó; đảo ngược thì đổi chỗ."""
    y = work.now().date() - timedelta(days=1)
    f = _date(frm, "Từ ngày") if frm else None
    t = _date(to, "Đến ngày") if to else None
    f, t = f or t or y, t or f or y
    if f > t:
        f, t = t, f
    if (t - f).days + 1 > MAX_DAYS:
        raise HTTPException(400, f"Chọn tối đa {MAX_DAYS} ngày")
    return f.isoformat(), t.isoformat()


def _sc(user, sale):
    """Bộ lọc người bán: None = mọi nhóm; tên / [tên] = nhóm có ít nhất một người bán trong đó."""
    if _full(user):
        return pick_sales(sale) or None
    return scope(user, sale)


def _vis(g, sc):
    if sc is None:
        return True
    names = {sc} if isinstance(sc, str) else set(sc)
    return any(s in names for s in g["sellers"])


def _toks(q):
    return gc._fold(q).split() if q else []


def _match(parts, toks):
    hay = gc._fold(" ".join(str(p or "") for p in parts))
    return all(t in hay for t in toks)


def _count(rows):
    c = Counter(r["verdict"] for r in rows)
    return {**{v: c.get(v, 0) for v in gc.VERDICTS}, "total": len(rows)}


# ---------------------------------------------------------------------------
# Theo ngày: nhóm hoá đơn (Theo hoá đơn) + mỗi mã quà một dòng như tab ngày của kế toán (Theo mã hàng)
# ---------------------------------------------------------------------------
def _rules(day, cache):
    """Luật của ngày chấm (gift_rules.load) + bảng id → dòng luật (cả luật đã hết) để biết quà khớp dòng nào."""
    if day not in cache:
        R = gift_rules.load(day)
        idx = {r["id"]: r for r in R["expired"]}
        idx.update({r["id"]: r for r in R["active"]})
        cache[day] = (R, idx)
    return cache[day]


def _ratio(r):
    """Tỉ lệ của dòng luật để ghi chú: "mua 3 tặng 1" / "mua 1 cặp tặng 1"; luật chưa đọc được tỉ lệ → dòng đầu chữ chương trình."""
    if r.get("state") in ("on", "ended") and r.get("n") and r.get("m"):
        u = f" {r['unit']}" if r.get("unit") else ""
        return f"mua {gc._q(r['n'])}{u} tặng {gc._q(r['m'])}"
    if r.get("state") == "manual":
        return gc._line1(r.get("text"), 60)
    return ""


def _qn(v):
    """"4 Gội X" (số lượng trên hoá đơn) + "(đã trả 1)" khi khách trả lại một phần."""
    s = f"{gc._q(v.get('sold', v.get('qty')))} {gc._short(v.get('name')) or ''}".strip()
    return s + (f" (đã trả {gc._q(v['returned'])})" if v.get("returned") else "")


_SALES = re.compile(r"^\s*sales\s+", re.I)        # "Sales Bình" → "Bình" (tên KiotViet có tiền tố "Sales ")
SPECIAL_NOTE = {"vp": "hàng mang sang VP", "sep": "sếp tặng khách"}


def _sn(name):
    """Tên người bán gọn như kế toán ghi ở cột KD lên đơn: bỏ chữ "Sales " đầu tên KiotViet."""
    return _SALES.sub("", name or "").strip() or (name or "")


def _note(sellers, invs, buys, gift, x, progs):
    """Một dòng cột "Ghi chú" như kế toán đang ghi:
    KD <người bán> lên đơn <HĐ>[+<HĐ>] mua <SL> <hàng>[, …] tặng <SL> <quà> (chương trình mua N tặng M | chưa có chương trình)[ → kết quả]."""
    s = f"KD {', '.join(sellers) or '(Không rõ)'} lên đơn {'+'.join(invs)}"
    if buys:
        s += " mua " + ", ".join(_qn(b) for b in buys)
    tag = SPECIAL_NOTE.get(x.get("km"))
    s += f" tặng {_qn(gift)} ({tag or ('chương trình ' + ', '.join(progs) if progs else 'chưa có chương trình')})"
    if x["verdict"] == "over":
        s += f" → Tặng thừa {gc._q(x['over'])}"
    elif x["verdict"] in NOTE_VERDICT:
        s += f" → {gc.VERDICT_VN[x['verdict']]}"
    return s


def _gift_rows(g, res, idx):
    """Hàng tặng của một nhóm: kết quả chấm + thuộc quà của hàng mua nào (for), người lên đơn, ghi chú."""
    rmap = {x["code"]: x for x in res["gifts"]}
    seller_of = {i["code"]: i["seller"] for i in g["invoices"]}
    out = []
    for code, v in g["gifts"].items():
        x = rmap.get(code)
        if x is None:                               # mã 0 đồng không phải quà (Cài đặt) → không theo dõi
            continue
        rs = [idx[i] for i in x.get("rules") or () if i in idx]
        fc, progs = [], []
        for r in rs:                                # các dòng luật quà này khớp, chỉ lấy hàng mua có trong nhóm
            p = gc._code(r.get("buy_code"))
            if p not in g["buys"] or r.get("state") == "off":     # dòng đã tắt: quà không thuộc hàng này
                continue
            if p not in fc:
                fc.append(p)
            t = _ratio(r)
            if t and t not in progs:
                progs.append(t)
        listed = fc or list(g["buys"])              # quà không thuộc hàng nào đã mua: ghi mọi hàng mua của nhóm
        invs = set(v.get("invoices") or ()) | {c for p in listed for c in g["buys"][p].get("invoices") or ()}
        sellers = list(dict.fromkeys(_sn(seller_of[c]) for c in v.get("invoices") or () if seller_of.get(c)))
        out.append({"code": code, "name": v.get("name") or code, "qty": x["qty"], "sold": v.get("sold", x["qty"]),
                    "returned": v.get("returned") or 0, "unit_cost": v.get("cost"), "km": x["km"], "km_vn": x["km_vn"],
                    "verdict": x["verdict"], "verdict_vn": x["verdict_vn"], "max": x["max"], "over": x["over"],
                    "for": [gc._short(g["buys"][p].get("name")) or p for p in fc], "for_codes": fc, "why": x["why"],
                    "sellers": sellers, "invoices": list(v.get("invoices") or ()),
                    "note": _note(sellers, [i["code"] for i in g["invoices"] if i["code"] in invs],
                                  [g["buys"][p] for p in listed], v, x, progs)})
    return out


def _group_out(g, res, idx):
    gifts = _gift_rows(g, res, idx)
    return {"key": g["key"], "day": g["day"], "time": g["time"], "rule_day": g["rule_day"], "edited": g["edited"],
            "invoices": [{"code": i["code"], "day": i["day"], "time": i["time"], "status": i["status"],
                          "status_vn": INV_STATUS.get(i["status"], str(i["status"])), "seller": _sn(i["seller"]), "branch": i["branch"],
                          "gift": i["gift"]} for i in g["invoices"]],
            "customer": dict(g["customer"]), "branch": g["branch"], "seller": _sn((g["sellers"] or [""])[0]),
            "sellers": [_sn(s) for s in g["sellers"]],
            "buys": [{"code": p, "name": b.get("name") or p, "qty": b["qty"], "sold": b["sold"], "returned": b["returned"],
                      "program": p in res["programs"]} for p, b in g["buys"].items()],
            "gifts": gifts, "verdict": res["verdict"], "verdict_vn": res["verdict_vn"], "explain": res["explain"],
            "spare": res["spare"], "block_todo": res["block_todo"], "block_titles": res["block_titles"],
            "note": "\n".join(x["note"] for x in gifts), "lines": g["lines"], "returns": g["returns"]}


def _codes(groups, results, outs):
    """Mỗi mã quà một dòng (như tab ngày của file theo dõi): số liệu gifts_core.summary + KD lên đơn, ghi chú, thuộc quà của."""
    ext = {}
    for go in outs:                                 # nhóm đã xếp theo giờ → ghi chú theo thứ tự hoá đơn
        for x in go["gifts"]:
            e = ext.setdefault(x["code"], {"sellers": [], "lines": [], "for": [], "for_codes": []})
            e["sellers"] += [s for s in x["sellers"] if s not in e["sellers"]]
            e["lines"].append(x["note"])
            for n, c in zip(x["for"], x["for_codes"]):
                if c not in e["for_codes"]:
                    e["for"].append(n)
                    e["for_codes"].append(c)
    rows = []
    for b in gc.summary(groups, results, {}, [])["gifts"]:
        e = ext.get(b["code"]) or {"sellers": [], "lines": [], "for": [], "for_codes": []}
        ls = e["lines"]
        rows.append({**b, "sellers": e["sellers"], "for": e["for"], "for_codes": e["for_codes"],
                     "note": ls[0] if len(ls) == 1 else "\n".join("- " + s for s in ls)})
    return rows


def _day(user, frm, to, sale=None, branch=None, q=None):
    """Nhóm hoá đơn có quà trong khoảng ngày (theo phạm vi người xem, chi nhánh) đã chấm theo luật ngày đơn gốc + bảng theo mã quà.
    q lọc riêng từng bảng (nhóm: mã HĐ / khách / người bán / mã – tên hàng; mã quà: mã / tên / ghi chú / người bán)."""
    f, t = _range(frm, to)
    C = gift_rules.cfg()
    sc = _sc(user, sale)
    raw = [g for g in gc.load_groups(f, t, C["statuses"], C["ignore"]) if _vis(g, sc)]
    branch = (branch or "").strip()
    branches = sorted({i["branch"] for g in raw for i in g["invoices"] if i["branch"]} | ({branch} if branch else set()))
    if branch:
        raw = [g for g in raw if any(i["branch"] == branch for i in g["invoices"])]
    cache, results, outs = {}, [], []
    for g in raw:
        R, idx = _rules(g["rule_day"], cache)
        r = gc.check(g, R, C)
        results.append(r)
        outs.append(_group_out(g, r, idx))
    codes = _codes(raw, results, outs)
    toks = _toks(q)
    if toks:                                        # tìm mã / tên hàng, mã HĐ, khách, người bán: mỗi bảng lọc dòng của mình
        outs = [x for x in outs if _match([x["key"], x["customer"].get("code"), x["customer"].get("name"), x["branch"], *x["sellers"],
                                           *(i["code"] for i in x["invoices"]), *(v for b in x["buys"] for v in (b["code"], b["name"])),
                                           *(v for s in x["gifts"] for v in (s["code"], s["name"]))], toks)]
        codes = [x for x in codes if _match([x["code"], x["name"], x["group"], x["brand"], x["note"], *x["sellers"], *x["for"]], toks)]
    return {"from": f, "to": t, "codes": codes, "groups": outs, "counts": _count(outs), "code_counts": _count(codes),
            "branches": branches}


@router.get("/day")
def gifts_day(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, branch: str = None,
              q: str = None, user=Depends(current_user)):
    d = _day(user, from_d, to_d, sale, branch, q)
    st = gift_rules.status()
    d.update(rules=st, configured=bool(st.get("configured")), can_export=can(user, "export"), can_fix=is_mgr(user))
    return d


# ---------------------------------------------------------------------------
# Luật tặng
# ---------------------------------------------------------------------------
def _stock(codes):
    """Tồn hiện tại (products.on_hand, mọi kho) của các mã quà."""
    out = {}
    for part in gc._chunks(sorted({gc._code(c) for c in codes if gc._code(c)})):
        for r in db.rows(f"SELECT UPPER(TRIM(code)) c, on_hand FROM products WHERE UPPER(TRIM(code)) IN ({','.join('?' * len(part))})",
                         tuple(part)):
            out.setdefault(r["c"], r["on_hand"])
    return out


def _only(r, only):
    """Lọc dòng luật: review = cần xem, on = đang chạy, off = hết / chưa chạy / đã tắt, fixed = đã sửa tay."""
    if only == "review":
        return r["review"]
    if only == "on":
        return r["active"] and r["state"] in ("on", "manual")
    if only == "off":
        return not r["active"] or r["state"] not in ("on", "manual")
    if only == "fixed":
        return bool(r["fixed"] or r["fix"])
    return True


@router.get("/rules")
def gifts_rules(q: str = "", only: str = "", user=Depends(current_user)):
    """Luật đang dùng (+ luật đã hết trong EXPIRED_DAYS ngày) kèm tồn quà, sửa tay đang lưu, cần xem; các khối quà (gift_rules.blocks)."""
    today = work.now().date()
    L = gift_rules.load(today.isoformat())
    since = (today - timedelta(days=EXPIRED_DAYS)).isoformat()
    F = gift_rules.fixes()
    rows = [dict(r, active=r["valid_to"] is None) for r in L["active"]]
    rows += [dict(r, active=False) for r in L["expired"] if (r["valid_to"] or "") >= since]
    stock = _stock({r["gift_code"] for r in rows if r["gift_code"]})
    for r in rows:
        r["stock"] = stock.get(gc._code(r["gift_code"])) if r["gift_code"] else None
        r["review"] = r["active"] and gift_rules.needs_review(r)
        r["fix"] = F.get("row:" + r["rkey"])
    toks, only = _toks(q), (only or "").strip()
    rows = [r for r in rows if _only(r, only) and (not toks or _match(
        [r["buy_code"], r["buy_name"], r["gift_code"], r["gift_name"], r["brand"], r["text"], r["note"], r["block"]], toks))]
    return {"status": gift_rules.status(), "rows": rows, "blocks": gift_rules.blocks([r for r in L["active"] if r["valid_to"] is None]),
            "can_fix": is_mgr(user)}


@router.post("/rules/sync")
def gifts_rules_sync(user=Depends(current_user)):
    """Nút "Đọc lại sheet": đọc ngay 2 tab luật (áp cả khi sheet đổi nhiều). Tối đa một lần / phút."""
    if not gift_rules.sheet_id():
        raise HTTPException(400, "Chưa dán link file luật quà tặng — bấm ⚙ ở tab Hàng tặng để dán link file HÀNG HÓA & CHÍNH SÁCH BÁN HÀNG.")
    with _sync_gate:
        now = time.monotonic()
        if _sync_at[0] is not None and now - _sync_at[0] < SYNC_GAP:
            raise HTTPException(429, "Vừa đọc xong, thử lại sau ít phút")
        prev, _sync_at[0] = _sync_at[0], now
    try:
        gift_rules.sync_rules(by=_who(user), manual=True)
    except gsheet.ConfigError as e:
        with _sync_gate:                            # không đọc được (chưa chia sẻ, sai link…): sửa xong bấm lại ngay, không phải chờ 1 phút
            if _sync_at[0] == now:
                _sync_at[0] = prev
        raise HTTPException(400, str(e))
    return {**gift_rules.status(), "ok": True}


@router.post("/rules/fix")
async def gifts_rules_fix(request: Request, user=Depends(current_user)):
    """Sửa tay một dòng luật (fkey "row:<rkey>": {n, m, gift_code, buy_code, off}) hoặc cách tặng một khối ("block:<khối>");
    data null = bỏ sửa tay."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý dữ liệu (kế toán / quản trị) được sửa luật hàng tặng")
    b = await _body(request)
    gift_rules.set_fix(b.get("fkey"), b.get("data"), by=_who(user), note=str(b.get("note") or ""))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Cài đặt: link file luật + gift_cfg
# ---------------------------------------------------------------------------
def _cfg_out(user):
    sid = gift_rules.sheet_id()
    return {"sheet_id": sid, "sheet_url": f"https://docs.google.com/spreadsheets/d/{sid}/edit" if sid else "",
            "sa_email": gsheet.status().get("client_email", ""), "cfg": gift_rules.cfg(), "can_edit": is_mgr(user)}


@router.get("/config")
def gifts_config(user=Depends(current_user)):
    return _cfg_out(user)


@router.post("/config")
async def gifts_config_save(request: Request, user=Depends(current_user)):
    """{sheet: link file luật hoặc "" để bỏ, cfg: {statuses, auto_min, tabs, ignore}} — mục không gửi giữ như cũ. Sai thì không lưu gì."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý dữ liệu (kế toán / quản trị) được đổi cài đặt hàng tặng")
    b = await _body(request)
    old = gift_rules.sheet_id()
    sid = gift_rules.parse_sheet(str(b["sheet"])) if b.get("sheet") is not None else None    # kiểm link trước khi lưu
    if isinstance(b.get("cfg"), dict):
        gift_rules.save_cfg(b["cfg"])
    if sid is not None:
        gift_rules.set_sheet(sid)
    out = _cfg_out(user)
    return {"ok": True, "sheet_changed": out["sheet_id"] != old, **out}


# ---------------------------------------------------------------------------
# Excel: đúng các cột của tab ngày (file THEO DÕI HÀNG TẶNG) + chi tiết từng hoá đơn
# ---------------------------------------------------------------------------
def _dmy(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d and len(d) >= 10 else (d or "")


def _crm(r):
    """Cột "Kết quả CRM": kết quả nặng nhất của mã quà, kèm số hoá đơn chưa đúng khi mã có nhiều hoá đơn."""
    return r["verdict_vn"] + (f" ({r['bad']}/{r['invoices']} HĐ)" if r["bad"] and r["invoices"] > 1 else "")


@router.get("/export/xlsx")
def gifts_export(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, branch: str = None,
                 q: str = None, user=Depends(current_user)):
    if not can(user, "export"):
        raise HTTPException(403, "Chưa được cấp quyền xuất Excel")
    d = _day(user, from_d, to_d, sale, branch, q)
    M = excel.MONEY
    rows = [{"group": r["group"], "code": r["code"], "name": r["name"], "brand": r["brand"], "qty": r["qty"], "rev": 0,
             "ret": r["returned"], "ret_val": 0, "net_rev": 0, "cost": r["cost"], "profit": None if r["cost"] is None else 0 - r["cost"],
             "rate": "---", "sellers": ", ".join(r["sellers"]), "note": r["note"], "km": r["km_vn"], "crm": _crm(r)} for r in d["codes"]]
    cols = [("group", "Nhóm hàng"), ("code", "Mã hàng"), ("name", "Tên hàng"), ("brand", "Thương hiệu"), ("qty", "SL Bán"),
            ("rev", "Doanh thu", M), ("ret", "SL Trả"), ("ret_val", "Giá trị trả", M), ("net_rev", "Doanh thu thuần", M),
            ("cost", "Tổng giá vốn", M), ("profit", "Lợi nhuận", M), ("rate", "Tỷ suất"), ("sellers", "KD lên đơn"),
            ("note", "Ghi chú", None, {"wrap": True, "width": 90}), ("km", "KM"), ("crm", "Kết quả CRM")]
    det = []
    for go in d["groups"]:
        c = go["customer"]
        cust = " · ".join(x for x in (c.get("code"), c.get("name")) if x)
        buys = "; ".join(f"{gc._q(b['qty'])} {b['name']}" for b in go["buys"])
        for x in go["gifts"]:
            det.append({"day": _dmy(go["day"]), "time": go["time"], "inv": " + ".join(i["code"] for i in go["invoices"]),
                        "branch": go["branch"], "seller": ", ".join(x["sellers"]) or go["seller"], "cust": cust, "buys": buys,
                        "code": x["code"], "name": x["name"], "qty": x["sold"], "ret": x["returned"], "max": x["max"],
                        "for": ", ".join(x["for"]), "km": x["km_vn"], "verdict": x["verdict_vn"], "why": x["why"], "note": x["note"]})
    dcols = [("day", "Ngày"), ("time", "Giờ"), ("inv", "Hoá đơn"), ("branch", "Chi nhánh"), ("seller", "KD lên đơn"), ("cust", "Khách"),
             ("buys", "Hàng mua", None, {"wrap": True, "width": 45}), ("code", "Mã quà"), ("name", "Tên quà"), ("qty", "SL tặng"),
             ("ret", "SL trả"), ("max", "Tối đa được tặng"), ("for", "Thuộc quà của"), ("km", "KM"), ("verdict", "Kết quả CRM"),
             ("why", "Lời giải", None, {"wrap": True, "width": 60}), ("note", "Ghi chú", None, {"wrap": True, "width": 70})]
    buf = excel.to_xlsx([("Theo dõi hàng tặng", cols, rows), ("Chi tiết hoá đơn", dcols, det)])
    f, t = d["from"], d["to"]
    span = f"{t[8:10]}{t[5:7]}{t[:4]}" if f == t else f"{f[8:10]}{f[5:7]}-{t[8:10]}{t[5:7]}{t[:4]}"
    fn = f"Theo-doi-hang-tang-{span}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}"})
