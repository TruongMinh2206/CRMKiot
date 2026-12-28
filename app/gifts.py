"""Hàng tặng — tab "Hàng tặng" của trang Hàng hoá (khoá trang `gifts`): theo dõi quà có tặng đúng theo sản phẩm không.

Làm thay phần kế toán đang gõ tay ở từng tab ngày của file "THEO DÕI HÀNG TẶNG" (cột KD lên đơn, Ghi chú, KM):
  * dòng 0 đồng trên hoá đơn KiotViet trong ngày = hàng tặng (gifts_core.load_groups gom hoá đơn có quà thành nhóm);
  * tra 2 tab "HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG" / "HÀNG TẶNG ĐỘC QUYỀN" của file "HÀNG HÓA & CHÍNH SÁCH BÁN HÀNG"
    (gift_rules, luật theo ngày + mã tương đương) xem quà thuộc chương trình của sản phẩm nào, tặng đúng / thừa / cần xem (gifts_core.check);
  * mỗi mã quà một dòng như tab ngày (HĐ có 2 mã quà → 2 dòng, cả ở Theo hoá đơn): KD lên đơn, ghi chú
    "KD NVA lên đơn HD1 mua 4 Gội X 1000ml MẪU MỚI tặng 4 Ủ Tóc Y 120ml (CT mua 1 tặng 1)" (chỉ hàng mua mà quà thuộc về, tên gọn như
    kế toán, tên gọi người bán ở Cài đặt), KM đúng chữ của file; xuất Excel đúng cột. Kết quả CRM (tặng thừa, cần xem…) để cột riêng.
Chỉ để theo dõi: không tính thưởng / phạt, không lưu kết quả — mỗi lần xem tính lại từ hoá đơn + luật (CRM chỉ đọc KiotViet / sheet).
Sai / thiếu thì kế toán sửa ngay trên CRM (bảng gift_manual, app/gift_manual.py): ✎ sửa dòng ở cả hai bảng, "＋ Thêm dòng", ẩn dòng nhận
nhầm là quà ("Không phải quà"); _day áp lên kết quả mỗi lần xem nên trang và Excel ra cùng số đã sửa (CRM thay hẳn file theo dõi).
Quyền: trang `gifts` (main_auth.API_PAGES chặn sẵn). Quản lý dữ liệu / xem việc mọi người thấy mọi hoá đơn; người khác thấy nhóm hoá đơn có
người bán trong phạm vi của mình (scope). Sửa luật, cài đặt, sửa / thêm / ẩn dòng: quản lý dữ liệu (is_mgr — kế toán, BGĐ, quản trị).
Xuất Excel: quyền export. "Đọc lại sheet": ai có trang.
"""
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import db, excel, gift_manual, gift_rules, gifts_core as gc, gsheet, todo, work
from .main_auth import can, current_user, is_mgr, pick_sales, scope

router = APIRouter(prefix="/api/gifts")

MAX_DAYS = 93                      # khoảng ngày tối đa một lần xem / xuất
SYNC_GAP = 60                      # giây: nút "Đọc lại sheet" tối đa một lần / phút (mỗi tiến trình)
EXPIRED_DAYS = 90                  # tab Luật tặng: hiện cả luật đã hết trong 90 ngày gần đây
INV_STATUS = {1: "Hoàn thành", 2: "Đã huỷ", 3: "Đang xử lý", 5: "Không giao được"}
_sync_at = [None, ""]              # lần bấm "Đọc lại sheet" gần nhất: (time.monotonic, giờ VN "HH:MM")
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
    """Luật của ngày chấm (gift_rules.load) + bản sao cho mã tương đương (gift_rules.with_aliases) + bảng id → dòng luật."""
    if "_pairs" not in cache:
        cache["_pairs"] = gift_rules.aliases()["pairs"]
    if day not in cache:
        R = gift_rules.with_aliases(gift_rules.load(day), cache["_pairs"])
        idx = {r["id"]: r for r in R["expired"]}
        idx.update({r["id"]: r for r in R["active"]})
        cache[day] = (R, idx)
    return cache[day]


_SALES = re.compile(r"^\s*sales\s+", re.I)        # "Sales Bình" → "Bình" (tên KiotViet có tiền tố "Sales ")


def _sn(name):
    """Tên người bán gọn: bỏ chữ "Sales " đầu tên KiotViet."""
    return _SALES.sub("", name or "").strip() or (name or "")


def _nicker(C):
    """Hàm tên người bán KiotViet → (đầu dòng ghi chú, tên ở cột KD lên đơn) như kế toán ghi:
    sale ("Sales …") → ("KD <tên gọi>", "<tên gọi>"); người khác (KT …, Phòng …) → ("<tên>", "<tên>"). Tên gọi đặt ở Cài đặt (nick),
    chưa đặt thì bỏ chữ "Sales "."""
    nicks = {gc._fold(k): v for k, v in (C.get("nick") or {}).items()}

    def nick(name):
        raw = (name or "").strip()
        n = nicks.get(gc._fold(raw)) or _sn(raw) or "(Không rõ)"
        return (f"KD {n}" if _SALES.match(raw) else n), n
    return nick


def _nq(x):
    """Số lượng trong ghi chú như kế toán gõ: 1000 (không có dấu chấm nghìn), 2,5."""
    x = float(x or 0)
    if abs(x - round(x)) < gc.EPS:
        return str(int(round(x)))
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


_num_txt = _nq


def _prog(ties):
    """Chữ chương trình như kế toán ghi trong ngoặc: "CT mua 1 tặng 1"; nhiều hàng mua khác số mua → "CT mua 20,5 tặng 1" (số mua
    khác nhau theo thứ tự hàng); khác cả số tặng → "CT mua 3 tặng 1, mua 2 tặng 2"; luật cần xem tay → dòng đầu chữ chương trình."""
    rat = [(t["n"], t["m"], t.get("unit") or "") for t in ties if t.get("n") and t.get("m")]
    if not rat:
        txt = next((t["text"] for t in ties if t.get("text")), "")
        return "CT m" + txt[1:] if gc._fold(txt).startswith("mua") else txt
    ms, us = list(dict.fromkeys(m for _, m, _ in rat)), list(dict.fromkeys(u for _, _, u in rat))
    if len(ms) == 1 and len(us) == 1:
        ns = ",".join(dict.fromkeys(_num_txt(n) for n, _, _ in rat))
        return f"CT mua {ns}{' ' + us[0] if us[0] else ''} tặng {_num_txt(ms[0])}"
    return "CT " + ", ".join(dict.fromkeys(f"mua {_num_txt(n)}{' ' + u if u else ''} tặng {_num_txt(m)}" for n, m, u in rat))


def _useful(ties, buys, need):
    """Chỉ giữ trong ghi chú các hàng mua làm ra số quà đã tặng (need) — kế toán chỉ ghi hàng làm ra quà: các mã cùng tỉ lệ N:M là một
    phần (cộng chung số mua); lấy phần cho nhiều suất trước tới khi đủ số quà, trong một phần lấy mã mua nhiều trước tới khi đủ suất của
    phần đó. Không đủ (tặng thừa / cần xem) thì giữ mọi phần góp được suất. Hàng của luật cần xem tay (không có N:M) luôn giữ."""
    rated = [t for t in ties if t.get("n") and t.get("m")]
    if not rated or need <= gc.EPS:
        return ties
    qty = lambda t: gc._num((buys.get(t["buy"]) or {}).get("qty"))      # noqa: E731
    pools = {}
    for t in rated:
        pools.setdefault((t["n"], t["m"]), []).append(t)
    allow = {k: gc._fl(sum(qty(t) for t in L) / k[0]) * k[1] for k, L in pools.items()}
    ok = [k for k in pools if allow[k] > 0]                              # thứ tự xuất hiện trên hoá đơn
    if not ok:
        return ties
    keep = set()
    if sum(allow[k] for k in ok) < need - gc.EPS:                        # không đủ: ghi mọi hàng góp được suất
        keep = {id(t) for k in ok for t in pools[k]}
    else:
        rem = need
        for k in sorted(ok, key=lambda k: -allow[k]):                     # sorted giữ thứ tự hoá đơn khi bằng nhau
            if rem <= gc.EPS:
                break
            take, got, tot = min(allow[k], rem), 0, 0.0
            for t in sorted(pools[k], key=lambda t: -qty(t)):
                if got >= take - gc.EPS:
                    break
                keep.add(id(t))
                tot += qty(t)
                got = gc._fl(tot / k[0]) * k[1]
            rem -= got
    return [t for t in ties if not (t.get("n") and t.get("m")) or id(t) in keep]


# lý do của dòng không theo chương trình (VP, sếp tặng, HĐ chỉ có quà): chữ trung tính theo từ khoá trong ghi chú KiotViet — không bao giờ
# chép nguyên ghi chú (thường có tên, số điện thoại, địa chỉ người nhận). (mẫu trên chữ đã bỏ dấu, chữ ghi vào ghi chú)
_WHY = ((r"trai nghiem", "tặng khách trải nghiệm"), (r"sinh nhat|\bcmsn\b", "tặng khách sinh nhật"),
        (r"su kien|hoi thao|workshop|\bevent\b", "hàng tặng sự kiện"), (r"doi tac", "hàng tặng đối tác"), (r"diem ban", "hỗ trợ điểm bán"),
        (r"\btet\b", "quà Tết"), (r"giang sinh|\bnoel\b", "quà Giáng sinh"), (r"tri an", "tri ân khách"), (r"khai truong", "quà khai trương"),
        (r"\bky (?:hd|hop dong)\b", "tặng khách ký hợp đồng"), (r"chup anh|truyen thong|quay (?:phim|video|clip)|livestream|\bkoc\b|\bkol\b",
                                                               "chụp ảnh / truyền thông"),
        (r"tra thuong", "trả thưởng"), (r"\bvp\b|van phong", "mang sang VP"), (r"hang mau|\bsample\b", "hàng mẫu"),
        (r"gui bu|bu hang|bao hanh|\bdoi\b(?! tac).{0,40}\bsang\b", "đổi / bù hàng"))
_WHY_RX = [(re.compile(p), t) for p, t in _WHY]
_DATE = re.compile(r"\D{0,12}?\b(\d{1,2}/\d{1,2})\b")
# dòng ghi chú là địa chỉ / số điện thoại người nhận: không tìm từ khoá trong dòng đó (tên chung cư, phường… có thể trùng từ khoá)
_ADDR = re.compile(r"chung cu|phuong|\bsanh\b|toa nha|so nha|\bngach\b|\bhem\b|\bkiet\b|\b[pq]\.\s*\d|\bquan \d|\d[\d .]{8,}\d")


def _reason(invs, km="", gift_only=False):
    """Lý do cho dòng không theo chương trình, chữ trung tính (tối đa 2 ý theo thứ tự trong ghi chú KiotViet, kèm ngày "12/12" ngay sau
    nếu có): "tặng khách trải nghiệm", "hàng tặng sự kiện - mang sang VP"… Không có từ khoá: khách VP → "mang sang VP", khách sếp → "sếp
    tặng khách", HĐ chỉ có quà mà ghi chú có chữ "tặng" → "tặng khách"; còn lại không ghi lý do. Bỏ qua dòng địa chỉ / số điện thoại."""
    f = " · ".join(x for i in invs for x in (gc._fold(ln) for ln in str(i.get("desc") or "").splitlines()) if x and not _ADDR.search(x))
    hits = {}
    for rx, txt in _WHY_RX:
        m = rx.search(f)
        if m and txt not in hits:
            d = _DATE.match(f, m.end())
            hits[txt] = (m.start(), txt + (f" {d.group(1)}" if d else ""))
    out = [t for _, t in sorted(hits.values())][:2]
    if not out and km == "vp":
        out = ["mang sang VP"]
    elif not out and km == "sep":
        out = ["sếp tặng khách"]
    elif not out and gift_only and gc._TANG.search(f):
        out = ["tặng khách"]
    return " - ".join(out)


_ALIAS_TXT = "khớp luật qua mã cũ "
_NAME_TXT = "theo tên hàng KiotViet — file luật chưa có chương trình này"


def _alias_txt(olds):
    return f"{_ALIAS_TXT}{', '.join(olds)} (file luật chưa đổi mã)" if olds else ""


def _remark(x, gname):
    """Ghi chú của CRM (cột Kết quả, ngoài phần chép sang file theo dõi), không lặp chữ kết quả ("Cần xem", "Tặng thừa" đã ở nhãn kết quả):
    tặng thừa bao nhiêu, cần xem vì sao, khớp qua mã cũ. Các ý cách nhau " · "."""
    out, w = [], x.get("why") or ""
    if x["verdict"] == "over":
        out.append(f"tặng thừa {_nq(x['over'])} {gname}")
    elif x["verdict"] == "review":
        if x.get("missing"):
            out.append("file luật chưa có " + ", ".join(f"{gc.note_name(m['name'])} ({m['code']})" for m in x["missing"]))
        elif w.startswith("luật cần xem tay"):
            out.append(gc._line1(w, 140))
        elif " — còn luật cần xem tay" in w:
            out.append(gc._line1(w.split(" — còn ", 1)[1], 140))
        elif "file luật chưa có" in w:
            out.append(w.split(" — ")[0])
        elif "xác nhận cách tặng" in w:
            out.append("chưa xác nhận cách tặng của nhóm quà (chọn 1 hay tặng kèm)")
        elif "quá nhiều cách chia" in w:
            out.append("quá nhiều cách chia số mua — cần xem tay")
    elif x["verdict"] in ("wrong", "ended", "none") and x.get("why"):
        out.append(gc._line1(x["why"], 90))
    if any(t.get("via") == "name" for t in x.get("ties") or ()) and not w.startswith("luật cần xem tay"):
        out.append(_NAME_TXT)
    olds = list(dict.fromkeys(a["old"] for a in x.get("alias") or ()))
    if olds:
        out.append(_alias_txt(olds))
    return " · ".join(out)


def _gift_rows(g, res, idx, nick):
    """Hàng tặng của một nhóm, mỗi mã quà một dòng như file theo dõi: thuộc quà của hàng mua nào (for), người lên đơn, ghi chú
    "<KD X> lên đơn <HĐ> mua <SL> <hàng>[+ <SL> <hàng>] tặng <SL> <quà> (CT mua N tặng M)" (chỉ hàng mua mà quà thuộc về, tên gọn như
    kế toán), KM, kết quả + ghi chú riêng của CRM (remark: không lẫn vào phần chép)."""
    rmap = {x["code"]: x for x in res["gifts"]}
    by_code = {i["code"]: i for i in g["invoices"]}
    order = {p: k for k, p in enumerate(g["buys"])}
    out = []
    for code, v in g["gifts"].items():
        x = rmap.get(code)
        if x is None:                               # mã 0 đồng không phải quà (Cài đặt) → không theo dõi
            continue
        ties = sorted((t for t in x.get("ties") or () if t["buy"] in g["buys"]), key=lambda t: order.get(t["buy"], 99))
        ties = _useful(ties, g["buys"], gc._num(x["qty"]))
        fc = list(dict.fromkeys(t["buy"] for t in ties))
        gi = [by_code[c] for c in v.get("invoices") or () if c in by_code]
        invs = set(v.get("invoices") or ()) | {c for p in fc for c in g["buys"][p].get("invoices") or ()}
        line_inv = [i["code"] for i in g["invoices"] if i["code"] in invs]
        heads = list(dict.fromkeys(nick(i["seller"]) for i in gi or g["invoices"][:1]))
        if heads and all(h[0].startswith("KD ") for h in heads):
            head = "KD " + ", ".join(h[1] for h in heads)
        else:
            head = ", ".join(h[0] for h in heads) or "(Không rõ)"
        gname = gc.note_name(v.get("name") or code)
        s = f"{head} lên đơn {'+'.join(line_inv)}"
        if fc:
            s += " mua " + "+ ".join(f"{_nq(g['buys'][p]['sold'])} {gc.note_name(g['buys'][p].get('name') or p)}" for p in fc)
            s += f" tặng {_nq(v.get('sold', x['qty']))} {gname}"
            pg = _prog(ties)
            if pg:
                s += f" ({pg})"
        else:                                       # không theo chương trình (VP, sếp tặng, HĐ chỉ có quà, chưa có luật)
            s += f" {_nq(v.get('sold', x['qty']))} {gname}"
            rs = _reason(gi or g["invoices"][:1], x["km"], not g["buys"])   # chữ trung tính, không chép ghi chú KiotViet
            if rs:
                s += f" - {rs}"
        out.append({"code": code, "name": v.get("name") or code, "short": gname, "qty": x["qty"], "sold": v.get("sold", x["qty"]),
                    "returned": v.get("returned") or 0, "unit_cost": v.get("cost"), "km": x["km"], "km_vn": x["km_vn"],
                    "verdict": x["verdict"], "verdict_vn": x["verdict_vn"], "max": x["max"], "over": x["over"],
                    "for": [gc.note_name(g["buys"][p].get("name")) or p for p in fc], "for_codes": fc,
                    "for_qty": [g["buys"][p]["sold"] for p in fc], "why": x["why"], "remark": _remark(x, gname),
                    "alias": x.get("alias") or [], "missing": x.get("missing") or [],
                    "sellers": [h[1] for h in heads], "invoices": list(v.get("invoices") or ()), "line_invoices": line_inv,
                    "note": s, "mkey": gift_manual.ikey(g, code)})
    return out


def _group_out(g, res, idx, nick):
    gifts = _gift_rows(g, res, idx, nick)
    return {"key": g["key"], "day": g["day"], "time": g["time"], "rule_day": g["rule_day"], "edited": g["edited"],
            "invoices": [{"code": i["code"], "day": i["day"], "time": i["time"], "status": i["status"],
                          "status_vn": INV_STATUS.get(i["status"], str(i["status"])), "seller": nick(i["seller"])[1], "branch": i["branch"],
                          "gift": i["gift"], "desc": gc._line1(i.get("desc"), 160)} for i in g["invoices"]],
            "customer": dict(g["customer"]), "branch": g["branch"], "seller": nick((g["sellers"] or [""])[0])[1],
            "sellers": list(dict.fromkeys(nick(s)[1] for s in g["sellers"])),
            "buys": [{"code": p, "name": b.get("name") or p, "qty": b["qty"], "sold": b["sold"], "returned": b["returned"],
                      "program": p in res["programs"] or any(p in x["for_codes"] for x in gifts)} for p, b in g["buys"].items()],
            "gifts": gifts, "verdict": res["verdict"], "verdict_vn": res["verdict_vn"], "explain": res["explain"],
            "spare": res["spare"], "block_todo": res["block_todo"], "block_titles": res["block_titles"],
            "note": "\n".join(x["note"] for x in gifts), "lines": g["lines"], "returns": g["returns"]}


def _codes(groups, results, outs):
    """Mỗi mã quà một dòng (như tab ngày của file theo dõi): số liệu gifts_core.summary + KD lên đơn (tên gọi theo thứ tự dòng ghi chú),
    ghi chú (một HĐ một dòng; nhiều dòng thì mỗi dòng "- "), KM (các nhãn khác nhau theo thứ tự dòng, cách nhau ", "), thuộc quà của."""
    ext = {}
    new = lambda: {"sellers": [], "lines": [], "for": [], "for_codes": [], "km": [], "remarks": [], "olds": []}   # noqa: E731
    for go in outs:                                 # nhóm đã xếp theo giờ → ghi chú theo thứ tự hoá đơn
        for x in go["gifts"]:
            e = ext.setdefault(x["code"], new())
            e["sellers"] += [s for s in x["sellers"] if s not in e["sellers"]]
            e["lines"].append(x["note"])
            if x["km_vn"] and x["km_vn"] not in e["km"]:
                e["km"].append(x["km_vn"])
            for p in (x["remark"] or "").split(" · "):  # ý trùng chỉ ghi một lần; mã cũ của mọi hoá đơn gộp thành một ý
                if p and not p.startswith(_ALIAS_TXT) and p not in e["remarks"]:
                    e["remarks"].append(p)
            e["olds"] += [a["old"] for a in x.get("alias") or () if a["old"] not in e["olds"]]
            for n, c in zip(x["for"], x["for_codes"]):
                if c not in e["for_codes"]:
                    e["for"].append(n)
                    e["for_codes"].append(c)
    rows = []
    for b in gc.summary(groups, results, {}, [])["gifts"]:
        e = ext.get(b["code"]) or new()
        ls = e["lines"]
        rows.append({**b, "short": gc.note_name(b["name"]), "sellers": e["sellers"], "for": e["for"], "for_codes": e["for_codes"],
                     "km_text": ", ".join(e["km"]) or b["km_vn"],
                     "remark": " · ".join(e["remarks"][:3] + ([_alias_txt(e["olds"])] if e["olds"] else [])),
                     "note": ls[0] if len(ls) == 1 else "\n".join("- " + s for s in ls)})
    return rows


# ---------------------------------------------------------------------------
# Sửa tay / thêm tay / ẩn dòng (bảng gift_manual — app/gift_manual.py), áp lên kết quả tính từ hoá đơn theo thứ tự:
#   1. ẩn dòng "Không phải quà" TRƯỚC khi chấm (các quà còn lại của hoá đơn chấm lại phần số mua dùng chung);
#   2. sửa tay dòng Theo hoá đơn (KD lên đơn, ghi chú, KM, kết quả) — ghi cả vào kết quả chấm để bảng Theo mã hàng gom lại đúng;
#   3. gom bảng Theo mã hàng, rồi sửa tay dòng mã quà của ngày (SL, KD, ghi chú, KM, kết quả) + dòng thêm tay — chỉ khi xem mọi hoá đơn,
#      mọi chi nhánh (số của cả ngày; đang lọc sale / chi nhánh thì giữ số CRM tự tính của phần đang lọc, ghi cờ manual_full_only).
# Khoảng nhiều ngày: dòng mã quà có ngày đã sửa = cộng từng ngày (mỗi ngày theo bản sửa của ngày đó).
# ---------------------------------------------------------------------------
def _uniq(xs):
    return list(dict.fromkeys(x for x in xs if x not in (None, "")))


def _hid(r, kind, key, day, name):
    return {"id": r["id"], "kind": kind, "key": key, "day": day, "code": key if kind == "code" else key.split("|", 1)[-1], "name": name,
            "qty": 0, "invoices": [], "customer": "", "by": r["updated_by"] or r["created_by"] or "", "at": r["updated"] or r["created"] or "",
            "why": r["reason"] or ""}


def _hide(raw, M, full):
    """Bỏ các mã quà đã ẩn khỏi nhóm hoá đơn (dòng hoá đơn của quà đó ghi hidden, không tính là quà); nhóm không còn quà thì bỏ.
    → (nhóm còn lại, danh sách dòng đã ẩn để xem lại / bỏ ẩn)."""
    hc = {k: r for k, r in M["code"].items() if r["hidden"]}
    hi = {k: r for k, r in M["inv"].items() if r["hidden"]}
    if not hc and not hi:
        return raw, []
    info, keep = {}, []
    for g in raw:
        gone = []
        for c, v in g["gifts"].items():
            k = gift_manual.ikey(g, c)
            r, kind, key = hi.get(k), "inv", k
            if r is None:
                r, kind, key = hc.get((g["day"], gc._code(c))), "code", gc._code(c)
            if r is None:
                continue
            gone.append(c)
            e = info.get(r["id"])
            if e is None:
                e = info[r["id"]] = _hid(r, kind, key, g["day"], v.get("name") or c)
            e["qty"] = gc._n(gc._num(e["qty"]) + gc._num(v.get("sold", v.get("qty"))))
            e["invoices"] += [i for i in v.get("invoices") or () if i not in e["invoices"]]
            if kind == "inv":
                e["customer"] = g["customer"].get("name") or ""
        for c in gone:
            del g["gifts"][c]
            for ln in g["lines"]:
                if ln["gift"] and ln["code"] == c:
                    ln.update(gift=False, hidden=True)
        if g["gifts"]:
            keep.append(g)
    if full:                                        # mã đã ẩn cả ngày mà không còn hoá đơn nào có: vẫn liệt kê để bỏ ẩn
        for (day, code), r in hc.items():
            if r["id"] not in info:
                info[r["id"]] = _hid(r, "code", code, day, (r["orig"] or {}).get("name") or code)
    return keep, sorted(info.values(), key=lambda e: (e["day"], e["code"], e["key"]))


def _inv_edits(results, outs, M):
    """Sửa tay dòng Theo hoá đơn: ô đã sửa thay giá trị CRM; KM / kết quả ghi cả vào kết quả chấm (gifts_core.summary đọc từ đó cho bảng
    Theo mã hàng); kết quả đổi tay thì bỏ ý "tặng thừa… / cần xem vì…" của CRM (giữ ý khớp mã cũ, theo tên hàng); tính lại kết quả và
    ghi chú của nhóm. crm_verdict = kết quả CRM của nhóm trước khi sửa (lời giải explain / why vẫn là cách CRM tính — giao diện ghi "CRM tính:")."""
    E = {k: r for k, r in M["inv"].items() if r["data"] and not r["hidden"]}
    if not E:
        return
    for res, go in zip(results, outs):
        hit, crm, crm_vn = False, res["verdict"], res["verdict_vn"]
        for x in go["gifts"]:
            r = E.get(x["mkey"])
            if r is None:
                continue
            e = next((y for y in res["gifts"] if y["code"] == x["code"]), None)
            orig, d = gift_manual.snap("inv", x), r["data"]
            if "sellers" in d:
                x["sellers"] = list(d["sellers"])
            if "note" in d:
                x["note"] = d["note"]
            if "km" in d:
                x["km"], x["km_vn"] = d["km"], gc.KM_VN[d["km"]]
                if e is not None:
                    e.update(km=x["km"], km_vn=x["km_vn"])
            if "verdict" in d and d["verdict"] != x["verdict"]:
                x["verdict"], x["verdict_vn"] = d["verdict"], gc.VERDICT_VN[d["verdict"]]
                x["remark"] = _remark({**(e or x), "verdict": "ok"}, x["short"])
                if e is not None:
                    e.update(verdict=x["verdict"], verdict_vn=x["verdict_vn"])
            x["manual"] = gift_manual.info(r, orig, "inv")
            hit = True
        if hit:
            res["verdict"] = min((y["verdict"] for y in res["gifts"]), key=gc._RANK.get, default="ok")
            res["verdict_vn"] = gc.VERDICT_VN[res["verdict"]]
            go.update(verdict=res["verdict"], verdict_vn=res["verdict_vn"], note="\n".join(x["note"] for x in go["gifts"]),
                      crm_verdict=crm, crm_verdict_vn=crm_vn)


def _code_info(codes, raw, outs):
    """Mỗi dòng mã quà: khoá sửa tay (mkey = mã quà), các ngày có quà (khoảng nhiều ngày: chọn ngày để sửa), số dòng Theo hoá đơn đã sửa tay."""
    days, man = defaultdict(set), Counter()
    for g, go in zip(raw, outs):
        for c in g["gifts"]:
            days[gc._code(c)].add(g["day"])
        for x in go["gifts"]:
            if x.get("manual"):
                man[gc._code(x["code"])] += 1
    for r in codes:
        r.update(mkey=r["code"], days=sorted(days.get(r["code"], ())), inv_manual=man.get(r["code"], 0))


def _code_apply(r, rec):
    """Sửa tay dòng mã quà của một ngày: SL (tính lại SL sau trả, giá vốn), KD lên đơn, ghi chú, KM, kết quả (đổi tay: bỏ ý của CRM,
    giữ ý khớp mã cũ / theo tên hàng)."""
    orig, d = gift_manual.snap("code", r), rec["data"]
    if "qty" in d:
        r["qty"] = d["qty"]
        r["net"] = gc._n(max(0.0, gc._num(d["qty"]) - gc._num(r.get("returned"))))
        r["cost"] = None if r.get("unit_cost") is None else round(gc._num(r["net"]) * r["unit_cost"])
    if "sellers" in d:
        r["sellers"] = list(d["sellers"])
    if "note" in d:
        r["note"] = d["note"]
    if "km" in d:
        r.update(km=d["km"], km_vn=gc.KM_VN[d["km"]], km_all=[d["km"]], km_text=gc.KM_VN[d["km"]])
    if "verdict" in d and d["verdict"] != r["verdict"]:
        v, n = d["verdict"], int(r.get("invoices") or 0)
        bad = 0 if v == "ok" else int(r.get("bad") or n)
        r.update(verdict=v, verdict_vn=gc.VERDICT_VN[v], bad=bad,      # số HĐ theo kết quả (chú thích ô Kết quả) khớp kết quả đã sửa
                 verdicts={k: c for k, c in ((v, n if v == "ok" else bad), ("ok", 0 if v == "ok" else n - bad)) if c > 0},
                 remark=" · ".join(p for p in (r.get("remark") or "").split(" · ") if p.startswith((_ALIAS_TXT, _NAME_TXT))))
    r["manual"] = gift_manual.info(rec, orig, "code")


def _lines(note):
    ls = [x for x in str(note or "").split("\n") if x.strip()]
    return [x[2:] for x in ls] if ls and all(x.startswith("- ") for x in ls) else ls


def _merge(rows, base):
    """Dòng mã quà của khoảng nhiều ngày khi có ngày đã sửa tay: cộng các dòng từng ngày (mỗi dòng đã áp sửa tay của ngày đó), chữ ghép theo
    thứ tự ngày (KD lên đơn, KM, ghi chú mỗi hoá đơn một dòng "- "), kết quả nặng nhất."""
    a = dict(base)
    costs = [r["cost"] for r in rows if r.get("cost") is not None]
    vs, kmc = Counter(), Counter(r.get("km") or "none" for r in rows)
    for r in rows:
        vs.update(r.get("verdicts") or {})
    km = sorted(kmc, key=lambda k: (-kmc[k], gc.KM_ORDER.index(k) if k in gc.KM_ORDER else len(gc.KM_ORDER)))[0]
    lines = [ln for r in rows for ln in _lines(r.get("note"))]
    rem, olds, fc, fn = [], [], [], []
    for r in rows:
        for p in (r.get("remark") or "").split(" · "):
            if p.startswith(_ALIAS_TXT):
                olds += [o for o in p[len(_ALIAS_TXT):].split(" (file luật")[0].split(", ") if o and o not in olds]
            elif p and p not in rem:
                rem.append(p)
        for n, c in zip(r.get("for") or (), r.get("for_codes") or ()):
            if c not in fc:
                fc.append(c)
                fn.append(n)
    ms = [r["manual"] for r in rows if r.get("manual")]
    last = max(ms, key=lambda m: m["at"] or "")
    num = lambda k: gc._n(sum(gc._num(r.get(k)) for r in rows))        # noqa: E731
    a.update(qty=num("qty"), returned=num("returned"), net=num("net"), invoices=sum(int(r.get("invoices") or 0) for r in rows),
             bad=sum(int(r.get("bad") or 0) for r in rows), cost=round(sum(costs)) if costs else None, verdicts=dict(vs),
             verdict=min((r["verdict"] for r in rows), key=gc._RANK.get), km=km, km_vn=gc.KM_VN.get(km, ""),
             km_all=_uniq(k for r in rows for k in r.get("km_all") or ()),
             km_text=", ".join(_uniq(s for r in rows for s in str(r.get("km_text") or "").split(", "))),
             sellers=_uniq(s for r in rows for s in r.get("sellers") or ()), for_codes=fc,
             note=lines[0] if len(lines) == 1 else "\n".join("- " + s for s in lines),
             remark=" · ".join(rem[:3] + ([_alias_txt(olds)] if olds else [])),
             manual={"id": None, "day": None, "by": last["by"], "at": last["at"], "why": last["why"], "orig": {}, "then": {},
                     "fields": _uniq(k for m in ms for k in m["fields"]), "days": ms, "stale": any(m["stale"] for m in ms)})
    a["for"], a["verdict_vn"] = fn, gc.VERDICT_VN[a["verdict"]]
    return a


def _code_edits(codes, raw, results, outs, M, f, t):
    """Áp sửa tay dòng mã quà (theo ngày). Một ngày: sửa thẳng dòng; nhiều ngày: tính riêng từng ngày cho mã có ngày đã sửa rồi cộng lại."""
    E = {k: r for k, r in M["code"].items() if r["data"] and not r["hidden"]}
    if not E:
        return codes
    if f == t:
        for r in codes:
            rec = E.get((f, r["code"]))
            if rec:
                _code_apply(r, rec)
        return codes
    want, days, per = {c for _, c in E}, defaultdict(list), defaultdict(list)
    for i, g in enumerate(raw):
        if any(gc._code(c) in want for c in g["gifts"]):
            days[g["day"]].append(i)
    for day in sorted(days):
        I = days[day]
        for r in _codes([raw[i] for i in I], [results[i] for i in I], [outs[i] for i in I]):
            if r["code"] in want:
                rec = E.get((day, r["code"]))
                if rec:
                    _code_apply(r, rec)
                per[r["code"]].append(r)
    return [_merge(per[r["code"]], r) if any(x.get("manual") for x in per.get(r["code"], ())) else r for r in codes]


def _auto_km(day, code, name, brand, cache):
    """KM của dòng thêm tay không chọn KM: như CRM tự điền cho quà không khớp luật (gifts_core._tab_km — tab luật có mã ở cột quà, rồi cột
    hàng mua, rồi hàng độc quyền theo thương hiệu / tên hàng)."""
    k = ("_tabs", day)
    if k not in cache:
        R, _ = _rules(day, cache)
        tg, tb = defaultdict(Counter), defaultdict(Counter)
        for r in R["active"] + R["expired"]:
            if not r.get("alias_of"):
                if gc._code(r.get("gift_code")):
                    tg[gc._code(r["gift_code"])][r.get("src") or "hang"] += 1
                if gc._code(r.get("buy_code")):
                    tb[gc._code(r["buy_code"])][r.get("src") or "hang"] += 1
        cache[k] = (tg, tb)
    return gc._tab_km(code, {"name": name, "brand": brand}, *cache[k])


def _added(M, cache):
    """Dòng thêm tay — mỗi bản ghi một dòng theo ngày của nó, đủ các ô như dòng CRM (bảng, tìm, Excel đọc được). Tên / nhóm / thương hiệu /
    giá vốn lấy theo hàng KiotViet hiện tại."""
    if not M["add"]:
        return []
    P, out = gift_manual.products({r["data"].get("code") for r in M["add"]}), []
    for rec in M["add"]:
        d = rec["data"]
        code = d.get("code") or ""
        p = P.get(code) or {}
        name, brand, uc, q = p.get("name") or d.get("name") or code, p.get("tm") or "", p.get("cost"), gc._n(d.get("qty"))
        km = d.get("km") or _auto_km(rec["day"], code, name, brand, cache)
        v, inv = d.get("verdict") or "ok", d.get("inv") or ""
        n = 1 if inv else 0
        out.append({"code": code, "name": name, "group": p.get("cat") or "", "brand": brand, "qty": q, "returned": 0, "net": q,
                    "invoices": n, "cost": None if uc is None else round(gc._num(q) * uc), "unit_cost": uc, "km": km,
                    "km_vn": gc.KM_VN.get(km, ""), "km_all": [km], "km_text": gc.KM_VN.get(km, ""), "bad": 0 if v == "ok" else n,
                    "verdicts": {v: n} if n else {}, "verdict": v, "verdict_vn": gc.VERDICT_VN[v], "short": gc.note_name(name),
                    "sellers": list(d.get("sellers") or ()), "for": [], "for_codes": [], "remark": "", "note": d.get("note") or "",
                    "day": rec["day"], "days": [rec["day"]], "mkey": "", "inv_manual": 0,
                    "added": {"id": rec["id"], "day": rec["day"], "inv": inv, "km_auto": not d.get("km"), "why": rec["reason"] or "",
                              "by": rec["updated_by"] or rec["created_by"] or "", "at": rec["updated"] or rec["created"] or "",
                              "created_by": rec["created_by"] or "", "created": rec["created"] or ""}})
    return out


def _day(user, frm, to, sale=None, branch=None, q=None):
    """Nhóm hoá đơn có quà trong khoảng ngày (theo phạm vi người xem, chi nhánh) đã chấm theo luật ngày đơn gốc + bảng theo mã quà,
    đã áp sửa tay / thêm tay / ẩn dòng (gift_manual). q lọc riêng từng bảng (nhóm: mã HĐ / khách / người bán / mã – tên hàng; mã quà: mã /
    tên / ghi chú / người bán) — lọc sau khi áp sửa tay, nên tìm được cả ghi chú đã sửa và dòng thêm tay."""
    f, t = _range(frm, to)
    C = gift_rules.cfg()
    sc = _sc(user, sale)
    raw = [g for g in gc.load_groups(f, t, C["statuses"], C["ignore"]) if _vis(g, sc)]
    branch = (branch or "").strip()
    branches = sorted({i["branch"] for g in raw for i in g["invoices"] if i["branch"]} | ({branch} if branch else set()))
    if branch:
        raw = [g for g in raw if any(i["branch"] == branch for i in g["invoices"])]
    full = sc is None and not branch                # xem mọi hoá đơn, mọi chi nhánh: số cả ngày → áp được sửa tay dòng mã quà, dòng thêm tay
    M = gift_manual.load(f, t, {gift_manual.ikey(g, c) for g in raw for c in g["gifts"]})
    raw, hidden = _hide(raw, M, full)
    cache, results, outs, nick = {}, [], [], _nicker(C)
    for g in raw:
        R, idx = _rules(g["rule_day"], cache)
        r = gc.check(g, R, C)
        results.append(r)
        outs.append(_group_out(g, r, idx, nick))
    _inv_edits(results, outs, M)
    codes = _codes(raw, results, outs)
    _code_info(codes, raw, outs)
    if full:
        codes = _code_edits(codes, raw, results, outs, M, f, t)
        add = _added(M, cache)
        if add:
            codes = sorted(codes + add, key=lambda e: (e["group"], e["brand"], e["name"], e["code"], 1 if e.get("added") else 0,
                                                       e.get("day") or ""))
    else:
        E = {k for k, r in M["code"].items() if r["data"] and not r["hidden"]}
        for r in codes:
            if any((d, r["code"]) in E for d in r["days"]):
                r["manual_full_only"] = True
    toks = _toks(q)
    if toks:                                        # tìm mã / tên hàng, mã HĐ, khách, người bán: mỗi bảng lọc dòng của mình
        outs = [x for x in outs if _match([x["key"], x["customer"].get("code"), x["customer"].get("name"), x["branch"], *x["sellers"],
                                           *(i["code"] for i in x["invoices"]), *(v for b in x["buys"] for v in (b["code"], b["name"])),
                                           *(v for s in x["gifts"] for v in (s["code"], s["name"]))], toks)]
        codes = [x for x in codes if _match([x["code"], x["name"], x["group"], x["brand"], x["note"], *x["sellers"], *x["for"]], toks)]
        hidden = [h for h in hidden if _match([h["code"], h["name"], h["customer"], *h["invoices"]], toks)]
    return {"from": f, "to": t, "codes": codes, "groups": outs, "counts": _count(outs), "code_counts": _count(codes),
            "branches": branches, "hidden": hidden, "manual_full": full}


@router.get("/day")
def gifts_day(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, branch: str = None,
              q: str = None, user=Depends(current_user)):
    d = _day(user, from_d, to_d, sale, branch, q)
    st = gift_rules.status()
    d.update(rules=st, configured=bool(st.get("configured")), can_export=can(user, "export"), can_fix=is_mgr(user), can_manual=is_mgr(user))
    if not d["configured"]:                         # chưa nối file luật: cho biết email CRM để chia sẻ file (CRM chưa tra được chương trình)
        d["sa_email"] = gsheet.status().get("client_email", "")
    if d["can_fix"]:                                # quản lý: mục Cài đặt còn trống (mã khách sếp, tên gọi người bán)
        C = gift_rules.cfg()
        d["setup_todo"] = [k for k, v in (("sep", C["sep"]), ("nick", C["nick"])) if not v]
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
    A = gift_rules.aliases()
    return {"status": gift_rules.status(), "rows": rows, "blocks": gift_rules.blocks([r for r in L["active"] if r["valid_to"] is None]),
            "aliases": A["pairs"], "aliases_rejected": A["rejected"], "aliases_suggest": A.get("suggest") or [],
            "changes": gift_rules.changes(), "can_fix": is_mgr(user)}


@router.post("/rules/sync")
def gifts_rules_sync(user=Depends(current_user)):
    """Nút "Đọc lại sheet": đọc ngay 2 tab luật (áp cả khi sheet đổi nhiều). Tối đa một lần / phút: bấm lại sớm → 429 "Vừa đọc lúc HH:MM,
    thử lại sau N giây". Trả về trạng thái + các thay đổi hôm nay (changes) để quản lý chọn "chương trình mới" hay "sửa nhầm"."""
    if not gift_rules.sheet_id():
        raise HTTPException(400, "Chưa dán link file luật quà tặng — bấm ⚙ ở tab Hàng tặng để dán link file HÀNG HÓA & CHÍNH SÁCH BÁN HÀNG.")
    with _sync_gate:
        now = time.monotonic()
        if _sync_at[0] is not None and now - _sync_at[0] < SYNC_GAP:
            wait = max(1, int(SYNC_GAP - (now - _sync_at[0]) + 0.999))
            raise HTTPException(429, f"Vừa đọc lúc {_sync_at[1]}, thử lại sau {wait} giây")
        prev, _sync_at[:] = list(_sync_at), [now, work.now().strftime("%H:%M")]
    try:
        gift_rules.sync_rules(by=_who(user), manual=True)
    except gsheet.ConfigError as e:
        with _sync_gate:                            # không đọc được (chưa chia sẻ, sai link…): sửa xong bấm lại ngay, không phải chờ 1 phút
            if _sync_at[0] == now:
                _sync_at[:] = prev
        raise HTTPException(400, str(e))
    today = work.now().date().isoformat()
    return {**gift_rules.status(), "ok": True, "changes": [c for c in gift_rules.changes() if c["day"] == today]}


@router.post("/rules/backdate")
async def gifts_rules_backdate(request: Request, user=Depends(current_user)):
    """{keys: [khoá thay đổi] | "all"}: "Sửa nhầm trong file — áp dụng cho cả các ngày trước" (gift_rules.backdate). Quản lý dữ liệu."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý dữ liệu (kế toán / quản trị) được đổi ngày áp dụng của luật hàng tặng")
    b = await _body(request)
    keys = b.get("keys")
    if keys != "all" and not isinstance(keys, list):
        raise HTTPException(400, "Chọn thay đổi cần áp cho các ngày trước")
    return {"ok": True, "n": gift_rules.backdate(keys, by=_who(user))}


@router.post("/rules/alias")
async def gifts_rules_alias(request: Request, user=Depends(current_user)):
    """{old, new, action: add | reject | restore}: thêm cặp mã tương đương bằng tay / bỏ cặp sai / dùng lại cặp đã bỏ. Quản lý dữ liệu."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý dữ liệu (kế toán / quản trị) được sửa cặp mã tương đương")
    b = await _body(request)
    gift_rules.set_alias(b.get("old"), b.get("new"), str(b.get("action") or ""), by=_who(user))
    return {"ok": True, **gift_rules.aliases()}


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
# Sửa tay / thêm tay / ẩn dòng của bảng kết quả (gift_manual) — kế toán bỏ hẳn file theo dõi
# ---------------------------------------------------------------------------
def _mday(v):
    """Ngày của dòng sửa / thêm tay: dạng YYYY-MM-DD, không sau hôm nay (giờ VN)."""
    d = _date(v, "Ngày")
    if d > work.now().date():
        raise HTTPException(400, "Ngày chưa tới — chỉ sửa / thêm được hàng tặng tới hôm nay")
    return d.isoformat()


def _mkey(kind, v):
    """Khoá dòng gửi lên: code = mã quà (như cột Mã hàng); inv = "<mã HĐ gốc>|<mã quà>" (mkey của dòng Theo hoá đơn)."""
    s = str(v).strip() if isinstance(v, (str, int)) and not isinstance(v, bool) else ""
    if kind == "code":
        key = gc._code(s)
    else:
        a, _, c = s.partition("|")
        key = f"{a.strip()}|{gc._code(c)}" if a.strip() and gc._code(c) else ""
    if not key or len(key) > 200:
        raise HTTPException(400, "Thiếu dòng cần sửa — tải lại trang rồi bấm ✎ ở dòng đó")
    return key


def _mid(v):
    try:
        n = int(v) if not isinstance(v, bool) else 0
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        raise HTTPException(400, "Thiếu mã dòng (id) — tải lại trang")
    return n


def _find(user, kind, day, key):
    """Dòng đang có trên bảng của ngày (xem mọi hoá đơn) để sửa / ẩn → (ngày, dòng) | None. Dòng Theo hoá đơn: tìm ở ngày gửi lên, không
    thấy thì ở ngày của hoá đơn trong khoá (nhóm gộp hoá đơn của nhiều ngày)."""
    days = [day]
    if kind == "inv":
        b = key.split("|", 1)[0]
        r = db.one(f"""SELECT MIN(substr(purchase_date,1,10)) d FROM invoices WHERE code >= ? AND code < ?
                       AND status IN ({gc._sts(gift_rules.cfg()['statuses'])})""", (b, b + "/"))
        if r and r["d"] and r["d"] != day and r["d"] <= work.now().date().isoformat():
            days.append(r["d"])
    for dd in days:
        d = _day(user, dd, dd)
        if kind == "code":
            for r in d["codes"]:
                if not r.get("added") and r["code"] == key:
                    return dd, r
        else:
            for go in d["groups"]:
                for x in go["gifts"]:
                    if x.get("mkey") == key:
                        return go["day"], x
    return None


def _manual_do(user, b):
    act, who = str(b.get("action") or "").strip(), _who(user)
    why = gift_manual.text(b.get("reason"), gift_manual.MAX_WHY, "Lý do")
    if act in ("save", "reset", "hide"):
        kind = str(b.get("kind") or "").strip()
        if kind not in gift_manual.FIELDS:
            raise HTTPException(400, "Loại dòng không hợp lệ (code: bảng Theo mã hàng · inv: bảng Theo hoá đơn)")
        day, key = _mday(b.get("day")), _mkey(kind, b.get("key"))
        rk = gift_manual.rkey(kind, day, key)
        if act == "reset":
            gift_manual.reset(kind, rk, who)
            return {"ok": True}
        sent = gift_manual.clean(kind, b.get("data")) if act == "save" else {}     # kiểm kiểu / chữ ô chọn trước khi tính lại cả ngày
        hit = _find(user, kind, day, key)
        if hit is None:
            if act == "hide" and gift_manual.is_hidden(kind, rk):
                return {"ok": True}
            raise HTTPException(404, f"Không thấy dòng hàng tặng này ngày {_dmy(day)} — tải lại trang rồi sửa lại")
        fday, row = hit
        orig = gift_manual.snap(kind, row)
        fday = day if kind == "code" else fday
        if act == "hide":
            return {"ok": True, "id": gift_manual.hide(kind, rk, fday, orig, why, who)}
        mv = gift_manual.moved(kind, sent, b.get("base"), row)       # ô vừa đổi mà CRM đã tính lại khác lúc mở cửa sổ: không đè bằng số cũ
        if mv:
            raise HTTPException(409, f"CRM vừa tính lại dòng này khi đang sửa ({gift_manual.moved_text(mv)}) — chưa lưu, sửa lại trên số mới.")
        data, then = gift_manual.merge(kind, rk, sent, orig)        # chỉ đổi ô gửi lên; giới hạn độ dài chỉ kiểm ô vừa đổi khác CRM
        return {"ok": True, "id": gift_manual.save(kind, rk, fday, data, then, why, who)}
    if act in ("add", "update"):
        day, data = _mday(b.get("day")), gift_manual.clean_add(b.get("data"))
        if act == "add":
            return {"ok": True, "id": gift_manual.add(day, data, why, who)}
        mid = _mid(b.get("id"))
        gift_manual.update_add(mid, day, data, why, who)
        return {"ok": True, "id": mid}
    if act in ("unhide", "delete"):
        mid = _mid(b.get("id"))
        if act == "unhide":
            gift_manual.unhide(mid, who)
        else:
            gift_manual.delete_add(mid)
        return {"ok": True}
    raise HTTPException(400, "Thao tác không hợp lệ (save / reset / hide / unhide / add / update / delete)")


@router.post("/manual")
async def gifts_manual(request: Request, user=Depends(current_user)):
    """Sửa tay / thêm tay / ẩn dòng của bảng kết quả (gift_manual) — kế toán / BGĐ / quản trị (quản lý dữ liệu). Body {action, …}:
      save   {kind: code | inv, day, key, data: {ô vừa đổi: qty (chỉ code), sellers, note, km, verdict}, base: {các ô đó lúc mở cửa sổ},
              reason} — chỉ đổi ô gửi lên (ô không gửi giữ bản sửa cũ), chỉ lưu ô khác CRM tự điền; CRM đã tính lại khác base → 409;
      reset  {kind, day, key} — "Trả về CRM tự điền"; hide {kind, day, key, reason} — "Không phải quà"; unhide {id};
      add    {day, data: {code, qty, sellers, inv, note, km, verdict}, reason}; update {id, day, data, reason}; delete {id}.
    key: code = mã quà (cột Mã hàng), inv = mkey của dòng Theo hoá đơn. KM đúng chữ ô chọn KM của file theo dõi (gifts_core.KM_VN)."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ quản lý dữ liệu (kế toán / BGĐ / quản trị) được sửa / thêm dòng hàng tặng")
    b = await _body(request)
    return await run_in_threadpool(_manual_do, user, b)


@router.get("/products")
def gifts_products(q: str = "", user=Depends(current_user)):
    """Ô tìm mã hàng của "＋ Thêm dòng": theo mã / tên (không phân biệt dấu), tối đa 30 dòng, không có giá vốn."""
    return gift_manual.find_products(q)


# ---------------------------------------------------------------------------
# Cài đặt: link file luật + gift_cfg
# ---------------------------------------------------------------------------
def _sellers(C):
    """Người bán có hoá đơn 60 ngày gần đây (nhiều hoá đơn trước) + tên gọi đang dùng trong ghi chú + bí danh sale đã có trong CRM
    (bảng sale_aliases, để gợi ý) — cho ô Tên gọi ở Cài đặt."""
    since = (work.now().date() - timedelta(days=60)).isoformat()
    nick = _nicker(C)
    al = defaultdict(list)
    for r in db.rows("SELECT alias, sale_name FROM sale_aliases ORDER BY alias"):
        if (r["alias"] or "").strip() and (r["sale_name"] or "").strip():
            al[gc._fold(r["sale_name"])].append(r["alias"].strip())
    out = []
    for r in db.rows("""SELECT TRIM(sold_by_name) s, COUNT(*) n FROM invoices WHERE purchase_date>=? AND COALESCE(TRIM(sold_by_name),'')<>''
                        GROUP BY 1 ORDER BY 2 DESC LIMIT 60""", (since,)):
        h, n = nick(r["s"])
        out.append({"name": r["s"], "nick": n, "kd": h.startswith("KD "),
                    "aliases": [a for a in al.get(gc._fold(r["s"]), ()) if gc._fold(a) != gc._fold(n)]})
    return out


def _cfg_out(user):
    sid, C = gift_rules.sheet_id(), gift_rules.cfg()
    return {"sheet_id": sid, "sheet_url": f"https://docs.google.com/spreadsheets/d/{sid}/edit" if sid else "",
            "sa_email": gsheet.status().get("client_email", ""), "cfg": C, "sellers": _sellers(C), "can_edit": is_mgr(user)}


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
    """Cột "Kết quả CRM": kết quả nặng nhất của mã quà, kèm số hoá đơn chưa đúng khi mã có nhiều hoá đơn và ghi chú của CRM
    (tặng thừa / cần xem vì sao / khớp qua mã cũ) — để ngoài cột Ghi chú cho kế toán chép nguyên cột. Không lặp chữ kết quả:
    "Tặng thừa — 1 Chun", không phải "Tặng thừa — tặng thừa 1 Chun"."""
    v, rem = r["verdict_vn"], r.get("remark") or ""
    if rem and gc._fold(rem).startswith(gc._fold(v)):
        rem = rem[len(v):].lstrip(" —-:")
    s = v + (f" ({r['bad']}/{r['invoices']} HĐ)" if r["bad"] and r["invoices"] > 1 else "")
    return s + (f" — {rem}" if rem else "") + _mark(r)


def _mark(r):
    """Đuôi cột Kết quả CRM của dòng kế toán sửa / thêm trên CRM: " · sửa tay[: lý do]" · " · thêm tay[: lý do]"."""
    a, m = r.get("added"), r.get("manual")
    if a:
        return " · thêm tay" + (f": {a['why']}" if a.get("why") else "")
    if m or r.get("inv_manual"):
        return " · sửa tay" + (f": {m['why']}" if m and m.get("why") else "")
    return ""


def _why(x):
    """Cột "Lời giải": cách CRM tính; kết quả đã sửa tay → "CRM tính: …" (không lẫn với kết quả kế toán đã sửa ở cột Kết quả CRM)."""
    w = x.get("why") or ""
    return f"CRM tính: {w}" if w and "verdict" in ((x.get("manual") or {}).get("fields") or ()) else w


def _ret_in(frm, to, codes, statuses):
    """Cột "SL Trả" như báo cáo hàng hoá KiotViet: số quà (dòng trả giá 0) khách trả trong khoảng ngày *theo ngày trả*, mọi hoá đơn
    (kể cả quà tặng từ trước khoảng ngày) — khác số "đã trừ trả" trên trang (trả của chính các hoá đơn đang xem)."""
    want = sorted({gc._code(c) for c in codes if gc._code(c)})
    out = defaultdict(float)
    for part in gc._chunks(want):
        for r in db.rows(f"""SELECT UPPER(TRIM(rd.product_code)) c, SUM(rd.quantity) q FROM returns x
                JOIN return_details rd ON rd.return_id=x.id LEFT JOIN invoices i ON i.id=x.invoice_id
                WHERE x.return_date >= ? AND x.return_date < ? AND COALESCE(x.status,0)<>2 AND COALESCE(rd.sub_total,0)=0
                  AND COALESCE(rd.price,0)=0 AND (i.id IS NULL OR i.status IN ({gc._sts(statuses)}))
                  AND UPPER(TRIM(rd.product_code)) IN ({','.join('?' * len(part))}) GROUP BY 1""",
                         (frm, gc._next_day(to)) + tuple(part)):
            out[r["c"]] += gc._num(r["q"])
    return {c: gc._n(q) for c, q in out.items()}


@router.get("/export/xlsx")
def gifts_export(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, branch: str = None,
                 q: str = None, user=Depends(current_user)):
    if not can(user, "export"):
        raise HTTPException(403, "Chưa được cấp quyền xuất Excel")
    d = _day(user, from_d, to_d, sale, branch, q)
    M = excel.MONEY
    every = _sc(user, sale) is None and not (branch or "").strip() and not _toks(q)      # xem mọi hoá đơn: SL Trả theo ngày trả như KiotViet
    ret = _ret_in(d["from"], d["to"], [r["code"] for r in d["codes"]], gift_rules.cfg()["statuses"]) if every else {}
    # dòng thêm tay: SL Trả 0 (không lấy số trả theo ngày trả của mã đó — đã nằm ở dòng CRM cùng mã)
    rows = [{"group": r["group"], "code": r["code"], "name": r["name"], "brand": r["brand"], "qty": r["qty"], "rev": 0,
             "ret": ret.get(r["code"], 0) if every and not r.get("added") else r["returned"], "ret_val": 0, "net_rev": 0, "cost": r["cost"],
             "profit": None if r["cost"] is None else 0 - r["cost"],
             "rate": "---", "sellers": ", ".join(r["sellers"]), "note": r["note"], "km": r.get("km_text") or r["km_vn"], "crm": _crm(r)}
            for r in d["codes"]]
    cols = [("group", "Nhóm hàng"), ("code", "Mã hàng"), ("name", "Tên hàng"), ("brand", "Thương hiệu"), ("qty", "SL Bán"),
            ("rev", "Doanh thu", M), ("ret", "SL Trả"), ("ret_val", "Giá trị trả", M), ("net_rev", "Doanh thu thuần", M),
            ("cost", "Tổng giá vốn", M), ("profit", "Lợi nhuận", M), ("rate", "Tỷ suất"), ("sellers", "KD lên đơn"),
            ("note", "Ghi chú", None, {"wrap": True, "width": 90}), ("km", "KM"), ("crm", "Kết quả CRM")]
    det = []
    for go in d["groups"]:                          # mỗi mã quà của một hoá đơn một dòng (HĐ có 2 mã quà → 2 dòng)
        c = go["customer"]
        cust = " · ".join(x for x in (c.get("code"), c.get("name")) if x)
        for x in go["gifts"]:
            buys = "; ".join(f"{gc._q(q)} {n}" for q, n in zip(x["for_qty"], x["for"]))
            det.append({"day": _dmy(go["day"]), "time": go["time"], "inv": "+".join(x["line_invoices"]),
                        "branch": go["branch"], "seller": ", ".join(x["sellers"]) or go["seller"], "cust": cust, "buys": buys,
                        "code": x["code"], "name": x["name"], "qty": x["sold"], "ret": x["returned"], "max": x["max"],
                        "km": x["km_vn"], "verdict": x["verdict_vn"], "remark": (x["remark"] + _mark(x)).lstrip(" ·"), "why": _why(x),
                        "note": x["note"]})
    for r in d["codes"]:                            # dòng thêm tay (có / không có số hoá đơn)
        a = r.get("added")
        if a:
            det.append({"day": _dmy(a["day"]), "time": "", "inv": a["inv"], "branch": "", "seller": ", ".join(r["sellers"]), "cust": "",
                        "buys": "", "code": r["code"], "name": r["name"], "qty": r["qty"], "ret": 0, "max": None, "km": r["km_vn"],
                        "verdict": r["verdict_vn"], "remark": _mark(r).lstrip(" ·"), "why": "", "note": r["note"]})
    dcols = [("day", "Ngày"), ("time", "Giờ"), ("inv", "Hoá đơn"), ("branch", "Chi nhánh"), ("seller", "KD lên đơn"), ("cust", "Khách"),
             ("buys", "Hàng mua của quà", None, {"wrap": True, "width": 45}), ("code", "Mã quà"), ("name", "Tên quà"), ("qty", "SL tặng"),
             ("ret", "SL trả"), ("max", "Tối đa được tặng"), ("km", "KM"), ("verdict", "Kết quả CRM"),
             ("remark", "Ghi chú CRM", None, {"wrap": True, "width": 50}), ("why", "Lời giải", None, {"wrap": True, "width": 60}),
             ("note", "Ghi chú", None, {"wrap": True, "width": 70})]
    buf = excel.to_xlsx([("Theo dõi hàng tặng", cols, rows), ("Chi tiết hoá đơn", dcols, det)])
    f, t = d["from"], d["to"]
    span = f"{t[8:10]}{t[5:7]}{t[:4]}" if f == t else f"{f[8:10]}{f[5:7]}-{t[8:10]}{t[5:7]}{t[:4]}"
    fn = f"Theo-doi-hang-tang-{span}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}"})
