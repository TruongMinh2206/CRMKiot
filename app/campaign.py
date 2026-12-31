"""Thưởng chiến dịch: tự tính tiến độ thưởng của từng khách theo hoá đơn KiotViet.

Thay cho việc kế toán xuất báo cáo "Khách theo hàng bán" mỗi tuần rồi gõ vào
sheet "BẢNG TÍNH THƯỞNG CHIẾN DỊCH". Cách tính bám theo sheet đó:

* Mỗi khách (hoặc team nhiều khách chạy chung) tham gia một hay nhiều chương trình.
* Mỗi chương trình gắn với một nhóm hàng, tính theo số lượng hoặc theo doanh số,
  và có bảng quy đổi ra thưởng (vé Hàn Quốc hoặc đô).
* Mỗi dòng có thời điểm bắt đầu riêng (khi khách chạy xong chương trình cũ) và
  phần dư mang sang từ chương trình cũ.
* Hàng tặng (dòng 0 đồng) không tính. Hàng trả bị trừ.
* Hoá đơn sửa (mã có đuôi .01, .02…) chỉ tính một lần — bản gốc đã bị huỷ trên
  KiotViet — và lấy ngày của hoá đơn gốc để xét có nằm trong chương trình không.
"""
import json
import logging
import unicodedata
import re
import threading
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import config, db, work
from .main_auth import current_user, is_mgr, is_admin, team_names

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

TICKET_AMOUNT = 269_000_000
USD_EUNDAN = [(6600, 2000, "IP 18 PRM 512GB"), (2200, 500, ""), (660, 100, "")]

# match: danh sách (các chuỗi phải có trong tên hàng, các chuỗi không được có, hệ số)
# Các quy tắc dưới đây lấy từ đối chiếu từng hoá đơn với sheet của kế toán:
#   * hàng MÓP, hộp quà, mút/bông tắm không tính;
#   * Retinal Krlab tính vào Nạ Krlab (×3) và Enzym tính chung bảng với Eundan, nhưng chỉ với khách
#     có đăng ký và có ngày bắt đầu riêng — nên là hai dòng con "RET" và "ENZ".
NOT_COUNTED = ["móp", "hộp quà", "mút tắm", "bông tắm"]
PROGRAMS = {
    "NA": {"name": "Nạ Krlab", "unit": "qty", "unit_label": "set", "mode": "ticket", "per": 6600,
           "match": [(["krlab", "mặt nạ"], ["retinal"], 1), (["krlab", "mn "], ["retinal"], 1),
                     (["kr.lab", "mn "], ["retinal"], 1)],
           "gifts": [(6600, "1 vé du lịch Hàn Quốc"), (10000, "IP 18 PRM 512GB"), (12000, "IP 18 PRM 1T")],
           "hint": "1 vé Hàn Quốc = 6.600 set · 1 hộp Retinal tính bằng 3 set"},
    "RET": {"name": "Retinal Krlab (tính vào Nạ Krlab, ×3)", "row": "NA",
            "match": [(["retinal", "krlab"], [], 3)]},
    "NGHE": {"name": "Nghệ", "unit": "qty", "unit_label": "hộp", "mode": "usd",
             "match": [(["tinh nghệ"], [], 1), (["thạch nghệ"], [], 1)],
             "tiers": [(2200, 2600, "IP 18 PRM 1T"), (1780, 1900, "IP 18 PRM 512GB"), (1100, 1000, "1 vé Hàn Quốc"),
                       (750, 500, ""), (220, 100, "")],
             "hint": "220 hộp = 100$ · 750 = 500$ · 1.100 = 1.000$ · 1.780 = 1.900$ · 2.200 = 2.600$"},
    "EUN": {"name": "Eundan Vitamin C", "unit": "qty", "unit_label": "hộp", "mode": "usd",
            "match": [(["eundan"], [], 1)], "tiers": USD_EUNDAN,
            "hint": "660 hộp = 100$ · 2.200 = 500$ · 6.600 = 2.000$ · Enzym cộng chung nếu khách có chạy Enzym"},
    "ENZ": {"name": "Enzym (tính chung vào Eundan)", "row": "EUN", "match": [(["enzym"], [], 1)]},
    "DER": {"name": "Dermaxilic", "unit": "amount", "unit_label": "đ", "mode": "ticket", "per": TICKET_AMOUNT,
            "match": [(["dermax"], [], 1), (["dermaix"], [], 1)], "hint": "1 vé Hàn Quốc = 269 triệu doanh số"},
    "WB": {"name": "Wonder Bath", "unit": "amount", "unit_label": "đ", "mode": "ticket", "per": TICKET_AMOUNT,
           "match": [(["wonder bath"], [], 1)], "hint": "1 vé Hàn Quốc = 269 triệu doanh số"},
    "LUM": {"name": "Lumos", "unit": "amount", "unit_label": "đ", "mode": "none",
            "match": [(["lumos"], [], 1)], "hint": "Thưởng năm — chưa có bảng quy đổi"},
}
ORDER = ["NA", "NGHE", "EUN", "DER", "WB", "LUM"]
# Hoá đơn được tính: Hoàn thành và Đang xử lý (báo cáo bán hàng KiotViet mà kế toán dùng gồm cả hai); Đã huỷ thì không.
COUNTED_STATUS = (1, 3)
# Ngày bắt đầu tính của khách / thành viên: chỉ chọn ngày → từ 3 giờ sáng ngày đó (đơn lên sau nửa đêm trước 3h vẫn
# thuộc ngày hôm trước); chọn cả giờ → tính đúng từ giờ đó. Lưu dạng 'YYYY-MM-DD HH:MM:SS' (dữ liệu cũ đều là 03:00:00).
START_TIME = "03:00:00"


def norm_start(s):
    """'2026-07-10' -> '2026-07-10 03:00:00'; '2026-07-10T14:30' / '2026-07-10 14:30[:SS]' -> '2026-07-10 14:30:00'.
    Chuỗi không đọc được giờ thì coi như chỉ có ngày (dữ liệu cũ)."""
    s = (s or "").strip().replace("T", " ")
    if len(s) < 10:
        return None
    m = re.match(r"(\d{1,2}):(\d{2})", s[10:].strip())
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return f"{s[:10]} {int(m.group(1)):02d}:{m.group(2)}:00"
    return f"{s[:10]} {START_TIME}"


def parse_start(s):
    """Ô 'Bắt đầu tính từ' gửi lên: trống -> None; ngày hoặc ngày + giờ hợp lệ -> dạng lưu; sai -> lỗi 400 tiếng Việt."""
    s = (s or "").strip().replace("T", " ")
    if not s:
        return None
    bad = HTTPException(400, "Ngày giờ bắt đầu không hợp lệ — chọn ngày (và giờ nếu cần) trong ô “Bắt đầu tính từ”")
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?: (\d{1,2}):(\d{2})(?::\d{2})?)?", s)
    if not m or (m.group(2) is not None and (int(m.group(2)) > 23 or int(m.group(3)) > 59)):
        raise bad
    try:
        datetime.strptime(m.group(1), "%Y-%m-%d")
    except ValueError:
        raise bad
    return norm_start(s)


def start_label(s):
    """Chữ hiển thị / ghi sheet: '10/07/2026' khi tính từ 3h sáng (mặc định), '10/07/2026 14:30' khi chọn giờ riêng."""
    s = norm_start(s)
    if not s:
        return ""
    d = f"{s[8:10]}/{s[5:7]}/{s[:4]}"
    return d if s[11:] == START_TIME else f"{d} {s[11:16]}"


def _key(s):
    return re.sub(r"[^0-9A-Z]", "", unicodedata.normalize("NFD", str(s or "")).upper())


def target_of(P, reward):
    """Mốc quy đổi của một dòng chạy theo số lượng (Nạ Krlab): cột THƯỞNG ghi phần quà khách đăng ký
    (vd "IP 18 PRM 1T") thì tính tiến độ theo mốc của quà đó (12.000 set = 1 máy) thay vì 6.600 set = 1 vé.
    Trả (số cần cho 1 phần, tên phần quà, có phải vé Hàn Quốc không)."""
    k = _key(reward)
    for need, lbl in sorted(P.get("gifts", []), key=lambda x: -x[0]):
        lk = _key(lbl)
        if "HANQUOC" in lk or need == P["per"]:
            continue
        if k and (lk in k or ("1T" in lk and re.search(r"1T(B)?$|1T(B)?[^0-9]", k)) or ("512" in lk and "512" in k)):
            return need, lbl, False
    return P["per"], "vé Hàn Quốc", True


def row_of(program):
    return PROGRAMS[program].get("row", program)


def factor(program, name):
    """Hệ số quy đổi của một mặt hàng trong chương trình; 0 = không thuộc chương trình."""
    n = (name or "").lower()
    if any(x in n for x in NOT_COUNTED):
        return 0
    for inc, exc, k in PROGRAMS[program]["match"]:
        if all(x in n for x in inc) and not any(x in n for x in exc):
            return k
    return 0


def usd_reward(total, tiers):
    """Quy đổi số lượng ra đô: lấy mốc cao nhất trước, phần còn lại quy tiếp."""
    left, usd, parts = max(0, total), 0, []      # hàng trả nhiều hơn mua thì không có thưởng, không âm
    for need, money, _ in tiers:
        k = int(left // need)
        if k:
            usd += k * money
            left -= k * need
            parts.append(f"{k} × {need:,}".replace(",", "."))
    return usd, parts, left


IMPORT_COLS = ["grp", "stt", "customer_code", "member", "program", "start_at", "end_at", "carry_qty", "carry_amount",
               "carry_note", "registered", "reward", "owner", "note", "paid", "sheet_value", "sheet_last"]


def import_entries(entries, replace=False):
    """Nạp danh sách khách/chương trình (lấy từ sheet của kế toán). Dòng đã có thì bỏ qua;
    replace=True thì xoá hết danh sách cũ trước khi nạp.

    Dữ liệu khách không nằm trong mã nguồn: kho mã là công khai, nên danh sách này
    chỉ được đưa vào qua trang Thưởng chiến dịch của người quản trị.
    """
    added = skipped = 0
    with db.cursor() as con:
        if replace:
            con.execute("DELETE FROM campaign_entries")
        have = {(r["grp"], r["customer_code"], r["program"])
                for r in con.execute("SELECT grp, customer_code, program FROM campaign_entries").fetchall()}
        for e in entries:
            key = (e.get("grp"), e.get("customer_code"), e.get("program"))
            if e.get("program") not in PROGRAMS or not e.get("customer_code") or key in have:
                skipped += 1
                continue
            have.add(key)
            e = {**e, "start_at": norm_start(e.get("start_at"))}
            con.execute(f"INSERT INTO campaign_entries({','.join(IMPORT_COLS)}) VALUES({','.join('?' * len(IMPORT_COLS))})",
                        [e.get(k) for k in IMPORT_COLS])
            added += 1
    return {"added": added, "skipped": skipped}


def _lines(codes):
    """Mọi dòng hàng có tiền của các khách tham gia, kèm ngày hiệu lực của hoá đơn."""
    if not codes:
        return {}, {}
    q = ",".join("?" * len(codes))
    cust = {r["code"]: r for r in db.rows(
        f"""SELECT c.id, c.code, c.name, COALESCE(NULLIF(c.sale_manual,''), NULLIF(c.sale_name,''), '(Chưa gán)') sale
            FROM customers c WHERE c.code IN ({q})""", tuple(codes))}
    ids = [c["id"] for c in cust.values()]
    if not ids:
        return cust, {}
    qi = ",".join("?" * len(ids))
    out = {}
    for r in db.rows(f"""SELECT i.customer_id cid, i.code, i.purchase_date d, d.product_code pc, d.product_name pn,
            d.quantity q, d.sub_total amt FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
            WHERE i.status IN ({",".join(map(str, COUNTED_STATUS))}) AND i.customer_id IN ({qi})
              AND d.sub_total > 0""", tuple(ids)):
        # hoá đơn sửa (đuôi .01, .02…): bản gốc đã huỷ nên không còn trong danh sách này,
        # bản sửa được tính một lần theo ngày của chính nó — đúng cách kế toán đang làm
        r["edited"] = bool(re.match(r"^.+\.\d{2}$", r["code"] or ""))
        r["kind"] = "sale"
        out.setdefault(r["cid"], []).append(r)
    for r in db.rows(f"""SELECT x.customer_id cid, x.code, x.return_date d, rd.product_code pc, rd.product_name pn,
            -rd.quantity q, -rd.sub_total amt FROM return_details rd JOIN returns x ON x.id=rd.return_id
            WHERE x.customer_id IN ({qi}) AND rd.sub_total > 0""", tuple(ids)):
        r.update(edited=False, kind="return")
        out.setdefault(r["cid"], []).append(r)
    return cust, out


def dup_entries():
    """Đăng ký trùng: cùng mã KH + cùng chương trình + cùng ngày bắt đầu và kết thúc chỉ được tính MỘT lần — dòng đầu tiên
    (theo STT, tên nhóm, thứ tự thêm). Trả {id dòng trùng: "nhóm (STT n)" đã tính}; dòng trùng không cộng số, giao diện báo để xoá."""
    seen, out = {}, {}
    for e in db.rows("""SELECT id, grp, stt, customer_code, program, start_at, end_at FROM campaign_entries
                        ORDER BY COALESCE(stt, 999999), grp, id"""):
        if e["program"] not in PROGRAMS or not e["customer_code"] or not e["start_at"]:
            continue
        k = (e["customer_code"], e["program"], norm_start(e["start_at"])[:10], (e["end_at"] or "")[:10])   # theo ngày, như lúc lưu
        if k in seen:
            out[e["id"]] = seen[k]
        else:
            seen[k] = f"{e['grp']} (STT {e['stt']})"
    return out


def _entry_lines(e, cust, lines, until=None, dups=None):
    """Dòng hàng được tính cho một đăng ký. dups = dup_entries() tính sẵn (một lần cho cả lượt); đăng ký trùng → không có dòng nào."""
    if e.get("id") in (dup_entries() if dups is None else dups):
        return []
    c = cust.get(e["customer_code"])
    st = norm_start(e["start_at"])
    if not c or not st:
        return []
    got = []
    for r in lines.get(c["id"], []):
        if r["d"] < st or (e["end_at"] and r["d"][:10] > e["end_at"][:10]) or (until and r["d"] > until):
            continue
        k = factor(e["program"], r["pn"])
        if k:
            got.append({**r, "k": k, "customer": c["name"], "member": e["member"] or "", "cc": e["customer_code"]})
    return got


BEFORE_DAYS = 60


def _before(e, cust, lines):
    """Dòng hàng đúng chương trình của khách trong 60 ngày TRƯỚC ngày bắt đầu (chưa được tính): thành viên team có thể
    đã chạy trước ngày bắt đầu của trưởng nhóm — báo để người quản lý chọn tính từ hoá đơn đầu tiên."""
    c = cust.get(e["customer_code"])
    st = norm_start(e["start_at"])
    if not c or not st:
        return None
    lo = (datetime.fromisoformat(st) - timedelta(days=BEFORE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    got = [r for r in lines.get(c["id"], []) if lo <= r["d"] < st and factor(e["program"], r["pn"])]
    if not got:
        return None
    got.sort(key=lambda r: r["d"])
    f = got[0]["d"]                              # ngày bắt đầu mới: 3h sáng của ngày hoá đơn đầu (đơn trước 3h → ngày hôm trước)
    day = (datetime.fromisoformat(f) - timedelta(hours=3)).strftime("%Y-%m-%d")
    return {"n": len(got), "first_d": got[0]["d"], "start": f"{day} {START_TIME}", "first_code": got[0]["code"], "amount": sum(r["amt"] for r in got),
            "qty": sum(r["q"] * factor(e["program"], r["pn"]) for r in got)}


def _until(s):
    """'2026-11-11T08:36' -> '2026-11-11 08:36:59' (tính hết phút đó); chỉ có ngày thì tính hết ngày."""
    s = (s or "").strip().replace("T", " ")
    if not s:
        return None
    try:
        if len(s) <= 10:
            return datetime.fromisoformat(s).strftime("%Y-%m-%d") + " 23:59:59"
        return datetime.fromisoformat(s).strftime("%Y-%m-%d %H:%M") + ":59"
    except ValueError:
        raise HTTPException(400, "Thời điểm tính đến không hợp lệ")


def compute(user=None, until=None):
    names = team_names(user, team=True) if user is not None else None     # sale xem được cả team mình, không xem team khác
    entries = db.rows("SELECT * FROM campaign_entries ORDER BY stt, grp, id")
    cust, lines = _lines(sorted({e["customer_code"] for e in entries if e["customer_code"]}))
    dups = dup_entries()
    groups = {}
    for e in entries:
        if e["program"] not in PROGRAMS:
            continue
        e["start_at"] = norm_start(e["start_at"])
        g = groups.setdefault(e["grp"], {"grp": e["grp"], "stt": e["stt"], "owner": e["owner"] or "",
                                         "customers": {}, "rows": {}})
        c = cust.get(e["customer_code"])
        g["customers"][e["customer_code"]] = c["name"] if c else "(không thấy mã này trên KiotViet)"
        if c:
            g.setdefault("sales", set()).add(c["sale"])
        P = PROGRAMS[row_of(e["program"])]
        row = g["rows"].setdefault(row_of(e["program"]), {
            "program": row_of(e["program"]), "name": P["name"], "unit": P["unit"], "unit_label": P["unit_label"],
            "mode": P["mode"], "hint": P["hint"], "entries": [], "qty": 0, "amount": 0, "carry": 0, "value": 0,
            "started": False, "last": None, "sheet_value": None, "sheet_last": None,
            "reward": "", "registered": "", "note": "", "paid": "", "year_end": "", "transfer": 0, "transfers": []})
        got = _entry_lines(e, cust, lines, until, dups)
        qty = sum(r["q"] * r["k"] for r in got)
        amount = sum(r["amt"] for r in got)
        carry = 0 if e["id"] in dups else (e["carry_amount"] if P["unit"] == "amount" else e["carry_qty"]) or 0
        row["entries"].append({**{k: e[k] for k in ("id", "program", "customer_code", "member", "start_at", "end_at", "carry_qty",
                                                    "carry_amount", "carry_note", "registered", "reward", "note", "paid", "year_end")},
                               "customer": g["customers"][e["customer_code"]], "qty": qty, "amount": amount,
                               "lines": len(got), "dup": dups.get(e["id"], "")})
        row["qty"] += qty
        row["amount"] += amount
        row["carry"] += carry
        row["started"] = row["started"] or bool(e["start_at"])
        for r in got:
            if not row["last"] or r["d"] > row["last"]:
                row["last"] = r["d"]
        if e["sheet_value"] is not None:
            row["sheet_value"] = (row["sheet_value"] or 0) + e["sheet_value"]
            row["sheet_last"] = max(row["sheet_last"] or "", e["sheet_last"] or "")
        for k in ("reward", "registered", "note", "paid", "year_end"):
            if e.get(k) and e[k] not in row[k]:
                row[k] = (row[k] + " · " if row[k] else "") + e[k]

    # chia doanh số giữa các khách / team: bên chuyển trừ, bên nhận cộng (chỉ khi cả hai đang chạy chương trình đó)
    for t in db.rows("SELECT * FROM campaign_transfers ORDER BY id"):
        if t["program"] not in PROGRAMS:
            continue
        v = (t["amount"] if PROGRAMS[t["program"]]["unit"] == "amount" else t["qty"]) or 0
        for grp, sign, other in ((t["from_grp"], -1, t["to_grp"]), (t["to_grp"], 1, t["from_grp"])):
            row = ((groups.get(grp) or {}).get("rows") or {}).get(t["program"])
            if row is not None:
                row["transfer"] += sign * v
                row["transfers"].append({"id": t["id"], "dir": "in" if sign > 0 else "out", "other": other, "value": v,
                                         "note": t["note"] or "", "at": t["at"], "by": t["by"],
                                         "lines": json.loads(t["lines"] or "[]")})

    out = []
    for g in groups.values():
        if names is not None and not any(s in names for s in g.get("sales", ())):
            continue
        rows = []
        for key in ORDER:
            row = g["rows"].get(key)
            if not row:
                continue
            P = PROGRAMS[key]
            # hàng trả nhiều hơn hàng mua (trả hàng của đợt trước) thì coi là 0, không để âm
            row["value"] = max(0, (row["amount"] if P["unit"] == "amount" else row["qty"]) + row["carry"] + row["transfer"])
            v = row["value"]
            if P["mode"] == "ticket":
                v = max(0, v)
                per, prize, is_ticket = target_of(P, row["reward"]) if P["unit"] == "qty" else (P["per"], "vé Hàn Quốc", True)
                n = round(v / per, 3)
                row["per"], row["prize"] = per, prize
                row["tickets"] = n if is_ticket else 0          # ô TỔNG SỐ VÉ chỉ cộng vé Hàn Quốc
                row["prizes"] = n
                row["text"] = (f"{n:.2f} vé" if is_ticket else f"{n:.2f} × {prize}").replace(".", ",")
                done = int(v // per)
                row["next_gap"] = (done + 1) * per - v
                row["next_label"] = f"vé thứ {done + 1}" if is_ticket else f"{prize} thứ {done + 1}"
                row["pct"] = round((v - done * per) / per * 100, 1)
                row["gift"] = next((lbl for need, lbl in reversed(P.get("gifts", [])) if v >= need), "") if is_ticket else ""
            elif P["mode"] == "usd":
                usd, parts, left = usd_reward(v, P["tiers"])
                v = max(0, v)
                row["usd"] = usd
                row["text"] = f"{usd:,}$".replace(",", ".")
                row["parts"] = " + ".join(parts)
                low = P["tiers"][-1][0]
                up = next((t for t in reversed(P["tiers"]) if t[0] > v), None)
                row["next_gap"] = (up[0] - v) if up else (low - left)
                row["next_label"] = (f"mốc {up[0]:,} {P['unit_label']}".replace(",", ".") if up
                                     else f"thêm 1 mốc {low}")
                row["pct"] = round(min(100, v / up[0] * 100), 1) if up else round(left / low * 100, 1)
                row["gift"] = next((t[2] for t in P["tiers"] if v >= t[0] and t[2]), "")
            else:
                row["text"], row["next_gap"], row["next_label"], row["pct"], row["gift"] = "", None, "", None, ""
            rows.append(row)
        g["customers"] = [{"code": k, "name": v} for k, v in g["customers"].items()]
        g.pop("sales", None)
        g["rows"] = rows
        out.append(g)
    out.sort(key=lambda g: (g["stt"] or 9999, g["grp"]))

    tickets = sum(int(r["tickets"]) + (1 if r["tickets"] % 1 > 0.5 else 0)       # làm tròn như ô TỔNG SỐ VÉ của sheet
                  for g in out for r in g["rows"] if r["mode"] == "ticket")
    return {"groups": out, "until": until,
            "programs": [{"key": k, "name": PROGRAMS[k]["name"], "hint": PROGRAMS[k]["hint"],
                          "unit": PROGRAMS[k]["unit"], "gifts": [[n, l] for n, l in PROGRAMS[k].get("gifts", [])]} for k in ORDER],
            "entry_programs": [{"key": k, "name": v["name"]} for k, v in PROGRAMS.items()],
            "totals": {"tickets": tickets,
                       "tickets_exact": round(sum(r["tickets"] for g in out for r in g["rows"] if r["mode"] == "ticket"), 2),
                       "usd": sum(r.get("usd", 0) for g in out for r in g["rows"]),
                       "groups": len(out),
                       "not_started": sum(1 for g in out for r in g["rows"] if not r["started"])},
            "as_of": db.get_meta("last_sync")}


@router.get("/campaign")
def campaign_get(until: str = None, user=Depends(current_user)):
    return compute(user, _until(until))


# ---------------------------------------------------------------------------
# Người phụ trách: chọn theo tài khoản CRM. Tên nhập từ sheet (viết hoa, có "Sale" / "TL" / "KT" ở đầu…)
# được ghép một lần vào đúng tài khoản rồi đổi hết; file Google Sheet thưởng chiến dịch của CRM tự cập nhật theo.
OWNER_PREFIX = (("truong nhom", "lead"), ("leader", "lead"), ("tl", "lead"), ("ke toan", "KT"), ("kt", "KT"),
                ("sale", ""), ("nv", ""))


def _fold(s):
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return " ".join(re.sub(r"[^0-9a-z]+", " ", s).split())


def owner_accounts():
    """Tài khoản CRM đang mở: tên hiển thị là tên ghi ở cột người phụ trách."""
    return [{"name": (r["display_name"] or r["username"]).strip(), "username": r["username"], "sale": r["sale_name"] or "",
             "dept": (r["dept"] or "").upper(), "role": r["role"] or ""}
            for r in db.rows("""SELECT username, display_name, sale_name, dept, role FROM crm_users
                                WHERE COALESCE(active,1)=1 ORDER BY display_name""")]


def owner_suggest(text, accs):
    """Đoán tài khoản CRM của một tên gõ tay; không chắc (nhiều người cùng tên) thì trả về chuỗi rỗng để người dùng chọn."""
    keys = lambda a: {_fold(a["name"]), _fold(a["sale"]), _fold(a["username"])} - {""}     # noqa: E731
    words = _fold(text).split()
    if not words:
        return ""
    hit = [a for a in accs if " ".join(words) in keys(a)]
    if len(hit) == 1:
        return hit[0]["name"]
    hint = ""
    for pre, h in OWNER_PREFIX:
        pw = pre.split()
        if words[:len(pw)] == pw and len(words) > len(pw):
            words, hint = words[len(pw):], h
            break
    hit = [a for a in accs if " ".join(words) in keys(a)]
    if len(hit) == 1:
        return hit[0]["name"]
    pool = hit or [a for a in accs if set(words) <= set(" ".join(keys(a)).split())]
    narrow = [a for a in pool if (hint == "KT" and a["dept"] == "KT") or (hint == "lead" and a["role"] == "lead")]
    if len(narrow) == 1:
        return narrow[0]["name"]
    return pool[0]["name"] if len(pool) == 1 else ""


@router.get("/campaign/owners")
def campaign_owners(user=Depends(current_user)):
    """Tài khoản CRM để chọn người phụ trách + các tên đang ghi (tên chưa khớp tài khoản kèm gợi ý)."""
    if not is_mgr(user):
        raise HTTPException(403)
    accs = owner_accounts()
    names = {a["name"] for a in accs}
    rows = db.rows("""SELECT TRIM(owner) owner, COUNT(DISTINCT grp) n FROM campaign_entries
                      WHERE TRIM(COALESCE(owner,'')) <> '' GROUP BY TRIM(owner) ORDER BY TRIM(owner)""")
    return {"accounts": [{"name": a["name"], "dept": a["dept"]} for a in accs],
            "owners": [{"owner": r["owner"], "n": r["n"], "ok": r["owner"] in names,
                        "suggest": r["owner"] if r["owner"] in names else owner_suggest(r["owner"], accs)} for r in rows]}


@router.post("/campaign/owners")
async def campaign_owners_save(request: Request, user=Depends(current_user)):
    """Đổi tên người phụ trách theo tài khoản CRM: {map: {tên đang ghi: tên tài khoản}} — đổi ở mọi dòng có tên đó."""
    if not is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    names = {a["name"] for a in owner_accounts()}
    m = {str(k or "").strip(): str(v or "").strip() for k, v in (b.get("map") or {}).items()}
    m = {k: v for k, v in m.items() if k and v and k != v}
    bad = [v for v in m.values() if v not in names]
    if bad:
        raise HTTPException(400, f"Không có tài khoản CRM tên “{bad[0]}”")
    n = 0
    with db.cursor() as con:
        for old, new in m.items():
            n += con.execute("UPDATE campaign_entries SET owner=? WHERE TRIM(COALESCE(owner,''))=?", (new, old)).rowcount
    who = user.get("display_name") or user["username"]
    return {"ok": True, "rows": n, "sheet": schedule_export(who) if n else False}


@router.get("/campaign/detail")
def campaign_detail(grp: str, program: str, until: str = None, user=Depends(current_user)):
    """Các dòng hàng được tính cho một khách/team trong một chương trình (như tab riêng của khách trên sheet)."""
    if program not in ORDER:
        raise HTTPException(404)
    until = _until(until)
    entries = [e for e in db.rows("SELECT * FROM campaign_entries WHERE grp=? ORDER BY id", (grp,))
               if e["program"] in PROGRAMS and row_of(e["program"]) == program]
    cust, lines = _lines(sorted({e["customer_code"] for e in entries if e["customer_code"]}))
    names = team_names(user, team=True)
    if names is not None and not any(c["sale"] in names for c in cust.values()):
        raise HTTPException(403)
    rows, before = [], {}
    dups = dup_entries()
    for e in entries:
        b = _before(e, cust, lines)
        if b:
            before[str(e["id"])] = b
        c = cust.get(e["customer_code"])
        if (e["carry_qty"] or e["carry_amount"]) and e["id"] not in dups:
            rows.append({"d": e["start_at"] or "", "code": "", "kind": "carry", "member": e["member"] or "",
                         "cc": e["customer_code"], "customer": c["name"] if c else e["customer_code"],
                         "pn": "Dư từ chương trình trước" + (f" ({e['carry_note']})" if e["carry_note"] else ""),
                         "q": e["carry_qty"] or 0, "k": 1, "amt": e["carry_amount"] or 0, "edited": False})
        for r in _entry_lines(e, cust, lines, until, dups):
            rows.append({k: r[k] for k in ("d", "code", "kind", "member", "cc", "customer", "pn", "q", "k", "amt", "edited")})
    amt_unit = PROGRAMS[program]["unit"] == "amount"
    moved = {}
    for t in db.rows("SELECT * FROM campaign_transfers WHERE program=? AND (from_grp=? OR to_grp=?) ORDER BY id", (program, grp, grp)):
        out = t["from_grp"] == grp
        other = t["to_grp"] if out else t["from_grp"]
        sg = -1 if out else 1
        label = ("Chia sang “" if out else "Nhận từ “") + other + "”" + (f" ({t['note']})" if t["note"] else "")
        L = json.loads(t["lines"] or "[]")
        for x in L:                                  # chia theo hoá đơn: mỗi hoá đơn một dòng
            rows.append({"d": x.get("d") or "", "code": x["code"], "kind": "transfer", "member": "", "cc": "", "tid": t["id"],
                         "customer": x.get("customer") or "", "pn": label, "q": sg * (x.get("q") or 0), "k": 1,
                         "amt": sg * (x.get("amt") or 0), "edited": False})
            if out:
                moved[x["code"]] = other
        if not L:                                    # phiếu chia theo số tiền (không gắn hoá đơn)
            rows.append({"d": t["at"] or "", "code": "", "kind": "transfer", "member": "", "cc": "", "customer": other, "tid": t["id"],
                         "pn": label, "q": 0 if amt_unit else sg * (t["qty"] or 0), "k": 1,
                         "amt": sg * (t["amount"] or 0) if amt_unit else 0, "edited": False})
    for r in rows:
        if r["kind"] != "transfer" and r.get("code") in moved:
            r["moved"] = moved[r["code"]]
    rows.sort(key=lambda r: (r["kind"] != "carry", r["d"]))
    # Các mã hàng khác khách / team đang mua (Nghệ, Nạ Krlab, Eundan, Lumos…) để xem tổng từng mã của từng người:
    # - mã team ĐANG CHẠY chương trình: tính đúng như dòng chương trình đó ở bảng ngoài (ngày bắt đầu riêng + phần dư);
    # - mã chưa chạy: hàng mua từ ngày bắt đầu của khách trong chương trình đang xem. Chỉ để xem, không cộng vào chương trình này.
    allent = [e for e in db.rows("SELECT * FROM campaign_entries WHERE grp=? ORDER BY id", (grp,)) if e["program"] in PROGRAMS]
    run = {row_of(e["program"]) for e in allent} - {program}
    cust2, lines2 = _lines(sorted({e["customer_code"] for e in allent if e["customer_code"]}))
    others = []
    for e in allent:
        R = row_of(e["program"])
        if R not in run:
            continue
        c = cust2.get(e["customer_code"])
        base = {"member": e["member"] or "", "cc": e["customer_code"], "customer": c["name"] if c else e["customer_code"], "prog": R}
        if (e["carry_qty"] or e["carry_amount"]) and e["id"] not in dups:
            others.append({**base, "d": e["start_at"] or "", "code": "", "kind": "carry", "edited": False, "k": 1,
                           "pn": "Dư từ chương trình trước" + (f" ({e['carry_note']})" if e["carry_note"] else ""),
                           "q": e["carry_qty"] or 0, "amt": e["carry_amount"] or 0})
        for r in _entry_lines(e, cust2, lines2, until, dups):
            others.append({**base, **{k: r[k] for k in ("d", "code", "kind", "pn", "q", "k", "amt", "edited")}})
    for code in {e["customer_code"] for e in entries}:
        c = cust.get(code)
        st = min((norm_start(e["start_at"]) for e in entries if e["customer_code"] == code and e["start_at"]), default=None)
        if not c or not st:
            continue
        mem = next((e["member"] or "" for e in entries if e["customer_code"] == code), "")
        for r in lines.get(c["id"], []):
            if r["d"] < st or (until and r["d"] > until):
                continue
            p = next((k for k in PROGRAMS if row_of(k) != program and row_of(k) not in run and factor(k, r["pn"])), None)
            if p:
                others.append({"d": r["d"], "code": r["code"], "kind": r["kind"], "member": mem, "cc": code, "customer": c["name"],
                               "pn": r["pn"], "q": r["q"], "k": factor(p, r["pn"]), "amt": r["amt"], "edited": r["edited"],
                               "prog": row_of(p)})
    others.sort(key=lambda r: (r["kind"] != "carry", r["d"]))
    return {"grp": grp, "program": program, "name": PROGRAMS[program]["name"], "unit": PROGRAMS[program]["unit"],
            "rows": rows, "before": before, "before_days": BEFORE_DAYS, "others": others, "run": sorted(run),
            "prog_names": {k: PROGRAMS[k]["name"] for k in ORDER}, "prog_units": {k: PROGRAMS[k]["unit"] for k in ORDER},
            "prog_labels": {k: PROGRAMS[k]["unit_label"] for k in ORDER}}


def fill_stt(con=None):
    """Nhóm khách chưa có số thứ tự thì cấp số tiếp theo (theo thứ tự thêm vào); ngày bắt đầu chỉ có ngày đưa về 3h sáng."""
    own = con is None
    if own:
        cm = db.cursor()
        con = cm.__enter__()
    try:
        # chỉ có ngày (dữ liệu cũ / nhập từ sheet) → 3h sáng; đã có giờ riêng thì giữ nguyên giờ đó
        for r in con.execute("""SELECT id, start_at FROM campaign_entries WHERE COALESCE(start_at,'') <> ''
                                AND (length(start_at) <> 19 OR instr(start_at,'T') > 0)""").fetchall():
            con.execute("UPDATE campaign_entries SET start_at=? WHERE id=?", (norm_start(r["start_at"]), r["id"]))
        top = con.execute("SELECT COALESCE(MAX(stt),0) FROM campaign_entries").fetchone()[0] or 0
        for r in con.execute("""SELECT grp, MIN(id) i FROM campaign_entries GROUP BY grp
                                HAVING MAX(COALESCE(stt,0))=0 ORDER BY i""").fetchall():
            top += 1
            con.execute("UPDATE campaign_entries SET stt=? WHERE grp=?", (top, r["grp"]))
        for r in con.execute("""SELECT grp, MAX(stt) s FROM campaign_entries GROUP BY grp
                                HAVING SUM(CASE WHEN COALESCE(stt,0)=0 THEN 1 ELSE 0 END)>0""").fetchall():
            con.execute("UPDATE campaign_entries SET stt=? WHERE grp=? AND COALESCE(stt,0)=0", (r["s"], r["grp"]))
    finally:
        if own:
            cm.__exit__(None, None, None)


# Thêm / sửa / xoá khách chương trình → tự đổ lại file Google Sheet thưởng chiến dịch (gộp các thay đổi trong ~15 giây)
_auto = {"timer": None, "by": "", "lock": threading.Lock()}


def schedule_export(by=""):
    from . import campaign_export
    if config.TEST_MODE:                      # bản thử không ghi file Google Sheet thưởng chiến dịch
        return False
    if not campaign_export.sheet_id():
        return False
    with _auto["lock"]:
        _auto["by"] = by
        if _auto["timer"]:
            _auto["timer"].cancel()
        t = threading.Timer(15, _run_export)
        t.daemon = True
        _auto["timer"] = t
        t.start()
    db.set_meta("campaign_auto", json.dumps({"state": "pending", "at": work.now_s().isoformat(timespec="seconds"), "by": by}, ensure_ascii=False))
    return True


def _run_export():
    from . import campaign_export
    by = _auto["by"]
    try:
        r = campaign_export.run(None, True, by=by)
        st = {"state": "ok", "tabs": r.get("tabs") if isinstance(r, dict) else None}
    except Exception as e:  # noqa
        log.exception("tự đổ thưởng chiến dịch thất bại")
        st = {"state": "error", "error": str(e)[:300]}
    st.update(at=work.now_s().isoformat(timespec="seconds"), by=by)
    db.set_meta("campaign_auto", json.dumps(st, ensure_ascii=False))
    try:
        from . import live
        live.emit("campaign", text=("Đã tự cập nhật file Google Sheet thưởng chiến dịch" if st["state"] == "ok"
                                    else "Tự cập nhật file thưởng chiến dịch bị lỗi: " + st.get("error", "")))
    except Exception:
        pass


@router.get("/campaign/auto")
def campaign_auto(user=Depends(current_user)):
    try:
        return json.loads(db.get_meta("campaign_auto") or "{}")
    except Exception:
        return {}


@router.post("/campaign/entry")
async def campaign_entry(request: Request, user=Depends(current_user)):
    if not is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    if b.get("delete") and b.get("id"):
        with db.cursor() as con:
            con.execute("DELETE FROM campaign_entries WHERE id=?", (b["id"],))
        # ghi trạng thái tự đổ sheet SAU khi xoá đã lưu: gọi trong lúc còn giữ giao dịch ghi thì SQLite báo khoá → lỗi, mất lệnh xoá
        return {"ok": True, "sheet": schedule_export(user["display_name"])}
    with db.cursor() as con:
        if b.get("program") not in PROGRAMS:
            raise HTTPException(400, "Chưa chọn chương trình")
        code = (b.get("customer_code") or "").strip()
        if not con.execute("SELECT 1 FROM customers WHERE code=?", (code,)).fetchone():
            raise HTTPException(400, f"Không thấy mã khách {code} trên KiotViet")
        start = parse_start(b.get("start_at"))          # chỉ ngày → từ 3h sáng; ngày + giờ → đúng giờ đó
        end = (b.get("end_at") or "").strip()[:10] or None
        vals = [(b.get("grp") or "").strip() or code, int(b.get("stt") or 0) or None, code, (b.get("member") or "").strip(),
                b["program"], start, end, float(b.get("carry_qty") or 0), float(b.get("carry_amount") or 0),
                b.get("carry_note") or "", b.get("registered") or "", b.get("reward") or "", b.get("owner") or "",
                b.get("note") or "", b.get("paid") or "", b.get("year_end") or ""]
        cols = ["grp", "stt", "customer_code", "member", "program", "start_at", "end_at", "carry_qty", "carry_amount",
                "carry_note", "registered", "reward", "owner", "note", "paid", "year_end"]
        old = con.execute("SELECT customer_code, program, start_at, end_at, grp FROM campaign_entries WHERE id=?",
                          (int(b.get("id") or 0),)).fetchone()
        same_key = old and (old["customer_code"], old["program"], (old["start_at"] or "")[:10], (old["end_at"] or "")[:10]) == \
            (code, b["program"], (start or "")[:10], (end or "")[:10])
        if start and not same_key:              # thêm mới / đổi khách, chương trình, ngày thành một đăng ký đã có → chặn
            same = con.execute("""SELECT grp, stt FROM campaign_entries WHERE customer_code=? AND program=? AND substr(start_at,1,10)=?
                                  AND COALESCE(substr(end_at,1,10),'')=? AND id<>?""",
                               (code, b["program"], start[:10], (end or "")[:10], int(b.get("id") or 0))).fetchone()
            if same:
                raise HTTPException(409, f"Khách {code} đã đăng ký chương trình này từ ngày {start[8:10]}/{start[5:7]} ở “{same['grp']}”"
                                         f" (STT {same['stt']}) — sửa dòng đó, không thêm trùng")
        if b.get("id"):
            con.execute(f"UPDATE campaign_entries SET {','.join(c + '=?' for c in cols)} WHERE id=?", vals + [b["id"]])
            if old and old["grp"] != vals[0] and not con.execute("SELECT 1 FROM campaign_entries WHERE grp=?", (old["grp"],)).fetchone():
                con.execute("UPDATE campaign_transfers SET from_grp=? WHERE from_grp=?", (vals[0], old["grp"]))
                con.execute("UPDATE campaign_transfers SET to_grp=? WHERE to_grp=?", (vals[0], old["grp"]))
        else:
            if not vals[1]:                      # chưa nhập số thứ tự: theo nhóm sẵn có, hoặc số tiếp theo
                g = con.execute("SELECT MAX(stt) FROM campaign_entries WHERE grp=?", (vals[0],)).fetchone()[0]
                vals[1] = g or (con.execute("SELECT COALESCE(MAX(stt),0) FROM campaign_entries").fetchone()[0] or 0) + 1
            con.execute(f"INSERT INTO campaign_entries({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)
        fill_stt(con)
    return {"ok": True, "sheet": schedule_export(user["display_name"])}


def group_lines(grp, program, until=None):
    """Dòng hàng được tính của một khách / team trong một chương trình (bỏ đăng ký trùng)."""
    entries = [e for e in db.rows("SELECT * FROM campaign_entries WHERE grp=? ORDER BY id", (grp,))
               if e["program"] in PROGRAMS and row_of(e["program"]) == program]
    cust, lines = _lines(sorted({e["customer_code"] for e in entries if e["customer_code"]}))
    dups = dup_entries()
    out = []
    for e in entries:
        out += _entry_lines(e, cust, lines, until, dups)
    return out


def transfer_invoices(grp, program):
    """Hoá đơn của khách / team còn chia được trong chương trình: gộp theo mã HĐ (doanh số + số lượng tính), bỏ HĐ đã chia đi."""
    used = set()
    for t in db.rows("SELECT lines FROM campaign_transfers WHERE from_grp=? AND program=?", (grp, program)):
        used |= {x["code"] for x in json.loads(t["lines"] or "[]")}
    inv = {}
    for r in group_lines(grp, program):
        if r["kind"] == "return" or not r.get("code") or r["code"] in used:
            continue
        x = inv.setdefault(r["code"], {"code": r["code"], "d": r["d"], "customer": r.get("member") or r.get("customer") or "",
                                       "amt": 0, "q": 0, "items": 0})
        x["amt"] += r["amt"] or 0
        x["q"] += (r["q"] or 0) * (r["k"] or 1)
        x["items"] += 1
    return sorted((x for x in inv.values() if x["amt"] > 0 or x["q"] > 0), key=lambda x: x["d"])


@router.get("/campaign/transfer/invoices")
def campaign_transfer_invoices(grp: str, program: str, user=Depends(current_user)):
    if not is_mgr(user):
        raise HTTPException(403)
    if program not in ORDER:
        raise HTTPException(404)
    return {"invoices": transfer_invoices(grp, program), "unit": PROGRAMS[program]["unit"]}


@router.post("/campaign/transfer")
async def campaign_transfer(request: Request, user=Depends(current_user)):
    """Chia doanh số / số lượng một chương trình từ khách (team) này sang khách khác: {program, from_grp, to_grp, value, note}
    (value theo đơn vị của chương trình: đồng hoặc set / hộp). {id, delete: true} để bỏ phiếu chia."""
    if not is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    who = user.get("display_name") or user["username"]
    if b.get("delete") and b.get("id"):
        with db.cursor() as con:
            con.execute("DELETE FROM campaign_transfers WHERE id=?", (int(b["id"]),))
        return {"ok": True, "sheet": schedule_export(who)}
    prog = b.get("program")
    if prog not in ORDER:
        raise HTTPException(400, "Chương trình không hợp lệ")
    fg, tg = (b.get("from_grp") or "").strip(), (b.get("to_grp") or "").strip()
    if not fg or not tg or fg == tg:
        raise HTTPException(400, "Chọn khách / team nhận khác với bên chia")
    rows = {g["grp"]: {r["program"]: r for r in g["rows"]} for g in compute(None, None)["groups"]}
    name = PROGRAMS[prog]["name"]
    if prog not in rows.get(fg, {}):
        raise HTTPException(400, f"“{fg}” không chạy chương trình {name}")
    if prog not in rows.get(tg, {}):
        raise HTTPException(400, f"“{tg}” chưa đăng ký chương trình {name} — thêm chương trình cho khách đó trước")
    amt = PROGRAMS[prog]["unit"] == "amount"
    picked = None
    if isinstance(b.get("invoices"), list):         # chia theo hoá đơn: số chia = tổng các hoá đơn chọn (máy chủ tự tính)
        codes = list(dict.fromkeys(str(c) for c in b["invoices"]))
        avail = {x["code"]: x for x in transfer_invoices(fg, prog)}
        if not codes or any(c not in avail for c in codes):
            raise HTTPException(400, "Có hoá đơn không còn chia được (đã chia trước đó hoặc không thuộc chương trình này) — tải lại rồi chọn lại")
        picked = [{k: avail[c][k] for k in ("code", "d", "customer", "amt", "q")} for c in codes]
        b["value"] = sum(x["amt"] if amt else x["q"] for x in picked)
    try:
        v = round(float(b.get("value") or 0), 2)
    except (TypeError, ValueError):
        raise HTTPException(400, "Số chia không hợp lệ")
    if v <= 0:
        raise HTTPException(400, "Nhập số muốn chia")
    have = rows[fg][prog]["value"]
    if v > have + 0.5:
        raise HTTPException(400, f"“{fg}” hiện chỉ có {have:,.0f} ở chương trình {name}".replace(",", "."))
    amt = PROGRAMS[prog]["unit"] == "amount"
    from . import work
    with db.cursor() as con:
        con.execute("INSERT INTO campaign_transfers(program,from_grp,to_grp,qty,amount,note,at,by,lines) VALUES(?,?,?,?,?,?,?,?,?)",
                    (prog, fg, tg, 0 if amt else v, v if amt else 0, str(b.get("note") or "").strip()[:300],
                     work.now().strftime("%Y-%m-%d %H:%M:%S"), who, json.dumps(picked, ensure_ascii=False) if picked else None))
    return {"ok": True, "sheet": schedule_export(who)}


@router.post("/campaign/import")
async def campaign_import(request: Request, user=Depends(current_user)):
    if not is_admin(user):
        raise HTTPException(403)
    b = await request.json()
    entries = b.get("entries") if isinstance(b, dict) else b
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise HTTPException(400, "File không đúng định dạng")
    return import_entries(entries, replace=bool(isinstance(b, dict) and b.get("replace")))


def sheet_tables(user, until=None):
    """Hai bảng để ghi sang Google Sheet: bảng tổng (như tab BẢNG TỔNG của kế toán) và
    bảng chi tiết từng dòng hàng được tính (như các tab riêng của từng khách)."""
    until = _until(until)
    d = compute(user, until)
    head = ["STT", "MÃ KH", "KHÁCH HÀNG", "NGƯỜI PHỤ TRÁCH", "CHƯƠNG TRÌNH CHẠY", "THƯỞNG", "SỐ KHÁCH ĐK",
            "TG BẮT ĐẦU", "DƯ MANG SANG", "SỐ THỰC ĐẠT", "ĐƠN VỊ", "TIẾN ĐỘ", "QUY ĐỔI QUÀ", "CÒN THIẾU",
            "TỚI MỐC", "ĐƠN GẦN NHẤT", "ĐÃ TRẢ THƯỞNG", "NOTE"]
    rows = []
    for g in d["groups"]:
        for i, r in enumerate(g["rows"]):
            start = min((e["start_at"] for e in r["entries"] if e["start_at"]), default="")
            if r["mode"] == "ticket":
                prog = r["tickets"] if r["started"] else ""
            elif r["mode"] == "usd":
                prog = f"{r['usd']}$" if r["started"] else ""
            else:
                prog = ""
            rows.append([g["stt"] if i == 0 else "", ", ".join(c["code"] for c in g["customers"]) if i == 0 else "",
                         g["grp"] if i == 0 else "", g["owner"] if i == 0 else "", r["name"], r["reward"],
                         r["registered"], start_label(start),
                         r["carry"] or "", r["value"] if r["started"] else "",
                         "đồng" if r["unit"] == "amount" else r["unit_label"],
                         prog if r["started"] else "Chưa bắt đầu", r.get("gift", ""),
                         round(r["next_gap"]) if r["started"] and r["next_gap"] is not None else "",
                         r["next_label"] if r["started"] else "", (r["last"] or "")[:16], r["paid"], r["note"]])
    dhead = ["STT", "KHÁCH / TEAM", "CHƯƠNG TRÌNH", "KHÁCH", "MÃ KH", "NGÀY", "MÃ HĐ", "LOẠI", "SẢN PHẨM",
             "SỐ LƯỢNG", "HỆ SỐ", "SỐ LƯỢNG TÍNH", "DOANH SỐ"]
    entries = [e for e in db.rows("SELECT * FROM campaign_entries ORDER BY stt, grp, id") if e["program"] in PROGRAMS]
    shown = {g["grp"] for g in d["groups"]}
    dups = dup_entries()
    cust, lines = _lines(sorted({e["customer_code"] for e in entries if e["customer_code"]}))
    det = []
    for e in entries:
        if e["grp"] not in shown:
            continue
        name = PROGRAMS[row_of(e["program"])]["name"]
        cname = (cust.get(e["customer_code"]) or {}).get("name", "")
        if e["id"] in dups:
            continue
        if e["carry_qty"] or e["carry_amount"]:
            det.append([e["stt"], e["grp"], name, cname, e["customer_code"], (e["start_at"] or "")[:16], "",
                        "Dư kỳ trước", e["carry_note"] or "Dư từ chương trình trước", e["carry_qty"] or 0, 1,
                        e["carry_qty"] or 0, e["carry_amount"] or 0])
        for r in sorted(_entry_lines(e, cust, lines, until, dups), key=lambda r: r["d"]):
            det.append([e["stt"], e["grp"], name, cname, e["customer_code"], r["d"][:16], r["code"],
                        "Trả hàng" if r["kind"] == "return" else ("Hoá đơn sửa" if r["edited"] else "Bán"),
                        r["pn"], r["q"], r["k"], r["q"] * r["k"], r["amt"]])
    for g in d["groups"]:                                     # phiếu chia doanh số giữa các khách / team
        for r in g["rows"]:
            for t in r.get("transfers") or []:
                sg = 1 if t["dir"] == "in" else -1
                what = t["other"] + (f" ({t['note']})" if t["note"] else "")
                if t.get("lines"):
                    for x in t["lines"]:
                        det.append([g["stt"], g["grp"], r["name"], x.get("customer") or "", "", (x.get("d") or "")[:16], x["code"],
                                    "Nhận từ" if sg > 0 else "Chia sang", what, sg * (x.get("q") or 0), 1, sg * (x.get("q") or 0),
                                    sg * (x.get("amt") or 0)])
                    continue
                q, a = (0, sg * t["value"]) if r["unit"] == "amount" else (sg * t["value"], 0)
                det.append([g["stt"], g["grp"], r["name"], t["other"], "", (t["at"] or "")[:16], "",
                            "Nhận từ" if sg > 0 else "Chia sang", what, q, 1, q, a])
    return {"until": until, "totals": d["totals"], "as_of": d["as_of"],
            "summary": [head] + rows, "detail": [dhead] + det}


@router.get("/campaign/export")
def campaign_export_status(user=Depends(current_user)):
    from . import campaign_export, gsheet
    sid = campaign_export.sheet_id()
    return {"sheet_id": sid, "url": f"https://docs.google.com/spreadsheets/d/{sid}/edit" if sid else "",
            "account": gsheet.status().get("client_email", "")}


@router.post("/campaign/export")
async def campaign_export_run(request: Request, user=Depends(current_user)):
    """Xuất thưởng chiến dịch ra file Google Sheet riêng theo bố cục của kế toán.
    action: config (đặt file, chỉ quản trị) | run (dựng lại file)."""
    if not is_mgr(user):
        raise HTTPException(403)
    from . import campaign_export, gsheet
    b = await request.json()
    if b.get("action") == "config":
        if not is_admin(user):
            raise HTTPException(403)
        db.set_meta("campaign_export_id", str(b.get("sheet") or "").strip())
        return campaign_export_status(user)
    try:
        if b.get("action") == "pull":
            return campaign_export.pull_only(user["display_name"])
        return campaign_export.run(b.get("until"), bool(b.get("replace")), by=user["display_name"])
    except gsheet.ConfigError as e:
        raise HTTPException(400, str(e))


@router.post("/campaign/gsheet")
async def campaign_gsheet(request: Request, user=Depends(current_user)):
    """Ghi bảng thưởng chiến dịch sang Google Sheet (cùng file với bảng doanh số)."""
    if not is_mgr(user):
        raise HTTPException(403)
    # trang CRM bản cũ (trình duyệt chưa tải lại) vẫn gọi đường này: chuyển sang xuất ra file riêng
    from . import campaign_export, gsheet
    b = await request.json()
    try:
        r = campaign_export.run(b.get("until"), bool(b.get("replace")))
    except gsheet.ConfigError as e:
        raise HTTPException(400, str(e))
    return {**r, "rows": r["groups"], "lines": r["tabs"]}


@router.get("/campaign/sheet")
def campaign_sheet_status(user=Depends(current_user)):
    from . import campaign_sheet, gsheet
    sid = campaign_sheet.sheet_id()
    return {"sheet_id": sid, "url": f"https://docs.google.com/spreadsheets/d/{sid}/edit" if sid else "",
            "account": gsheet.status().get("client_email", "")}


@router.post("/campaign/sheet")
async def campaign_sheet_run(request: Request, user=Depends(current_user)):
    """Đổ hoá đơn mới vào file thưởng chiến dịch theo bố cục của kế toán.
    action: config (đặt file, chỉ quản trị) | preview (xem trước, không ghi) | write (ghi)."""
    if not is_mgr(user):
        raise HTTPException(403)
    from . import campaign_sheet, gsheet
    b = await request.json()
    action = b.get("action") or "preview"
    if action == "config":
        if not is_admin(user):
            raise HTTPException(403)
        db.set_meta("campaign_gsheet_id", str(b.get("sheet") or "").strip())
        return campaign_sheet_status(user)
    try:
        return campaign_sheet.run(b.get("until"), write=(action == "write"))
    except gsheet.ConfigError as e:
        raise HTTPException(400, str(e))


def export_sheets(user, until=None):
    d = compute(user, _until(until))
    rows, det = [], []
    for g in d["groups"]:
        for r in g["rows"]:
            rows.append({"stt": g["stt"], "grp": g["grp"], "codes": ", ".join(c["code"] for c in g["customers"]),
                         "owner": g["owner"], "program": r["name"], "reward": r["reward"], "registered": r["registered"],
                         "start": start_label(min((e["start_at"] for e in r["entries"] if e["start_at"]), default="")),
                         "carry": r["carry"], "qty": r["qty"], "amount": r["amount"], "value": r["value"],
                         "transfer": r.get("transfer") or None,
                         "transfer_note": "; ".join(("nhận từ " if t["dir"] == "in" else "chia sang ") + t["other"] for t in r.get("transfers") or []),
                         "result": r["text"] if r["started"] else "Chưa bắt đầu", "gift": r.get("gift", ""),
                         "gap": r["next_gap"], "next": r["next_label"], "last": (r["last"] or "")[:10],
                         "paid": r["paid"], "note": r["note"]})
    return rows
