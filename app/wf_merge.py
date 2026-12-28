"""Gộp các quy trình trùng nhau trên dữ liệu đang có (28/12/2026). Chạy đúng một lần, lúc khởi động (dấu ở meta wf_gop_v1).

Trả thưởng giữ 4 quy trình riêng như Base: điện thoại, vàng nhập vào quà tặng, vật phẩm; Thượng Hải, Enzym nhập vào chiến dịch đặc thù.
Hoàn vật phẩm nhập vào hoankho. Quy trình không còn trên Base (OFF) thì ngừng dùng. Quy trình cũ giữ nguyên các bước và phiếu, chỉ không tạo
phiếu mới; làm xong hết phiếu dở thì tự ẩn (workflow._sync_merged).
Tên, nhóm, người tạo phiếu chỉ đổi khi còn đúng mặc định cũ, để không ghi đè phần quản trị đã đặt.
"""
import copy
import json

from . import workflow as wf

DONE = "wf_gop_v1"
# quy trình cũ -> (quy trình mới, {bước mới: bước cũ tương ứng})
_CD = {f"s{i}": f"s{i}" for i in range(1, 6)}
MERGE = {
    "tt_dienthoai": ("tt_quatang", {}), "tt_vang": ("tt_quatang", {}),
    "tt_thuonghai": ("tt_chiendich", _CD), "tt_enzym": ("tt_chiendich", _CD),
    "hoanvp": ("hoankho", {}),
}
OFF = wf.OFF_BY_DEFAULT | {"doitru"}               # doitru: đối trừ công nợ nhà cung cấp, Base chỉ còn đối trừ khách hàng
GROUPS = {"Vận hành đơn": "Đơn hàng", "Sales – Kế toán": "Khách hàng và thưởng", "Trả thưởng": "Khách hàng và thưởng", "Thu mua": "Kho và mua hàng",
          "Kế toán": "Kế toán và nội bộ", "Kế toán & Thu mua": "Kế toán và nội bộ", "Các nhóm khác": "Kế toán và nội bộ"}
# Mặc định cũ ở nhóm khác: minigame nay xếp cùng các chương trình cho khách, đối trừ xếp cùng kế toán
MOVED = {("minigame", "Kế toán"): "Khách hàng và thưởng", ("doitru_kh", "Sales – Kế toán"): "Kế toán và nội bộ"}
# Tên mặc định cũ, nay đã đổi
OLD_NAMES = {"hoankho": "Hoàn hàng về kho", "xoasuakt": "Xoá / sửa phiếu kế toán", "tt_quatang": "Trả thưởng bằng quà tặng",
             "tt_tien": "Trả thưởng chuyển khoản / tiền mặt"}
# Người tạo mặc định cũ còn ghi Kho thay cho Thu mua (từ trước khi tách phòng Thu mua)
OLD_CREATORS = {"giavon": ["KHO", "KT"], "gianhap": ["KHO"], "noprut": ["KHO", "KT"], "doitru": ["KHO", "KT", "SALE"], "doitru_kh": ["KHO", "KT", "SALE"]}
NEW_FIELDS = ("tt_tien", "tt_congno", "xoasuakt")   # quy trình đang chạy vừa thêm ô bắt buộc theo Base


def _dump(v):
    return json.dumps(v, ensure_ascii=False)


def run(con):
    if con.execute("SELECT 1 FROM meta WHERE key=?", (DONE,)).fetchone():
        return
    rows = {r["code"]: wf._tpl_row(dict(r)) for r in con.execute("SELECT * FROM wf_templates").fetchall()}
    raw = {r["code"]: json.loads(r["cfg"] or "{}") for r in con.execute("SELECT code, cfg FROM wf_templates").fetchall()}
    base = {d[0]: (i, *d) for i, d in enumerate(wf.DEFAULT_TEMPLATES)}
    for code, dep in OLD_CREATORS.items():
        c = raw.get(code, {}).get("creators")
        if c and sorted(c.get("depts") or []) == dep and not c.get("users"):
            rows[code]["cfg"]["creators"] = raw[code]["creators"] = wf.TPL_CFG[code]["creators"]
    if "fields" in raw.get("hoankho", {}) and all(f.get("key") != wf.HOAN_KIND["key"] for f in raw["hoankho"]["fields"]) and len(raw["hoankho"]["fields"]) < 10:
        raw["hoankho"]["fields"].append(wf.HOAN_KIND)
    gone = {c for c, (to, _) in MERGE.items() if to not in rows or rows[to]["active"] != 1}      # quy trình đích đang ẩn / đã xoá: để nguyên, không gộp
    old = {c: rows[c] for c, (to, _) in MERGE.items() if to == "tt_chiendich" and c not in gone and c in rows and rows[c]["active"] == 1}
    if old:
        _carry(con, rows["tt_chiendich"], old, raw["tt_chiendich"])
    for code, r in rows.items():
        name, grp, pos, act = r["name"], r["grp"], r["position"], r["active"]
        if code in OFF and act == 1:
            raw[code]["off"] = True
        if code in MERGE and code not in gone:
            to = MERGE[code][0]
            grp, raw[code]["merged"] = base[to][3], to
            name = f"{name[:73]} (cũ)"
        elif code in base:
            pos = base[code][0]
            grp = MOVED.get((code, grp)) or GROUPS.get(grp, grp)
            if name == OLD_NAMES.get(code) and all(x["name"].lower() != base[code][2].lower() for c, x in rows.items() if c != code):
                name = base[code][2]
        else:
            grp = GROUPS.get(grp, grp)
        con.execute("UPDATE wf_templates SET name=?, grp=?, position=?, cfg=?, active=? WHERE code=?", (name, grp, pos, _dump(raw[code]), act, code))
    for code in NEW_FIELDS:                           # phiếu tạo từ trước không có các ô đó: ghi lại để vẫn chuyển bước được
        keys = [f["key"] for f in rows[code]["fields"] if f.get("req")] if code in rows else []
        for t in con.execute("SELECT id, data FROM wf_tickets WHERE tpl=?", (code,)).fetchall():
            d = json.loads(t["data"] or "{}")
            free = [k for k in keys if not (d.get("fields") or {}).get(k)]
            if free:
                con.execute("UPDATE wf_tickets SET data=? WHERE id=?", (_dump({**d, "free": free}), t["id"]))
    wf._sync_merged(con)
    con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,'1')", (DONE,))


def _carry(con, tp, old, cfg):
    """Mang phần đã chỉnh ở các quy trình cũ sang quy trình mới. Người làm bước: chỉ khi mọi quy trình cũ có bước đó đặt giống nhau;
    khác nhau thì để mặc định và ghi lại để quản trị chọn (cfg.check). Quyền quản trị, xem hết: chỉ người có ở mọi quy trình cũ."""
    look, was = [], copy.deepcopy(tp["steps"])
    for s in tp["steps"]:
        src = [next((x for x in o["steps"] if x.get("id") == MERGE[c][1].get(s["id"])), None) for c, o in old.items() if s["id"] in MERGE[c][1]]
        src = [x for x in src if x]
        for k in ("who", "guide", *wf.ROLE_KEYS):
            vals = [x.get(k) or None for x in src]
            if not any(v and v != s.get(k) for v in vals):
                continue
            if all(v == vals[0] for v in vals) and not (k == "who" and vals[0]["type"] == "pick"):
                s[k] = vals[0]
            elif k != "guide":
                look.append(s["name"])
    cfgs = [o["cfg"] for o in old.values()]
    g = lambda c, k: ((c.get(k) or {}).get("depts") or [], (c.get(k) or {}).get("users") or [])  # noqa: E731
    for k in ("admins", "designers", "watch"):
        v = {n: sorted(set.intersection(*(set(g(c, k)[i]) for c in cfgs))) for i, n in enumerate(("depts", "users"))}
        if wf._any(v):
            cfg[k] = v
    for k in ("creators", "viewers"):                # một quy trình cũ mở cho mọi người thì quy trình gộp cũng mở
        if all(wf._any(c.get(k)) for c in cfgs):
            cfg[k] = {n: sorted(set().union(*(g(c, k)[i] for c in cfgs))) for i, n in enumerate(("depts", "users"))}
    if all(c.get("public") for c in cfgs):
        cfg["public"] = True
    if not all(c.get("sale_view", True) for c in cfgs):
        cfg["sale_view"] = False
    if look:
        cfg["check"] = list(dict.fromkeys(look))
    if tp["steps"] != was:                            # phiên bản 2: seed() chỉ đưa quy trình còn ở phiên bản 1 về mặc định
        con.execute("UPDATE wf_templates SET ver=2, steps=?, vers=? WHERE code=?", (_dump(tp["steps"]), _dump({"1": was, "2": tp["steps"]}), tp["code"]))
