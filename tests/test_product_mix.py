"""Hàng hoá · Tỉ trọng hàng hoá (/api/report/products/mix): tổng → ĐQ mới / ĐQ cũ / thông thường / tồn lâu → thương hiệu → mã hàng,
so kỳ trước cùng số ngày. Nhóm theo nhãn hiệu từng dòng (ánh xạ Cài đặt), thương hiệu theo tên hàng (chỉ trong nhóm độc quyền),
không áp thiết lập thương hiệu của Khách mục tiêu; tiền = dòng > 0đ trên hoá đơn hoàn thành, số lượng cũng chỉ tính các dòng đó.
Số theo nhóm / thương hiệu khớp tab Hàng độc quyền (reports.exclusive). Giao diện (cây đi sâu, 10 lát + "Khác", giữ / bỏ nhánh khi đổi số,
màu) chạy đúng các hàm mx… trong index.html bằng Node. Tên giả."""
import json
import shutil
import subprocess

import pytest

from app import ai_view, db, main_auth, reports
from conftest import add_user, login
from test_frontend import HTML

URL = "/api/report/products/mix?from=2026-12-01&to=2026-12-10"          # 10 ngày → kỳ trước 21/11 – 30/11


def _seed():
    with db.cursor() as con:
        con.executemany("INSERT INTO products(id,code,name,trade_mark) VALUES(?,?,?,?)", [
            (1, "SP1", "Serum Dermaxilic Demo", "ĐỘC QUYỀN MỚI"), (2, "SP2", "Mặt Nạ Krlab Demo", "ĐỘC QUYỀN MỚI"),
            (3, "SP3", "Kem Krlab Demo", "ĐỘC QUYỀN CŨ"), (4, "SP4", "Vitamin C Eundan Demo", "Độc Quyền"),
            (5, "SP5", "Medianswer Collagen Demo", "ĐỘC QUYỀN CŨ"), (6, "SP6", "Sữa Rửa Mặt Demo", "NHÃN LẠ"),
            (7, "SP7", "Khăn Giấy Demo", ""), (8, "SP8", "Kem Cận Date Demo", "HÀNG CẬN DATE"),
            (9, "SP9", "Tinh Nghệ Demo", "ĐỘC QUYỀN MỚI"), (10, "SP10", "Son Môi Lạ Demo", "ĐỘC QUYỀN CŨ"),
            (11, "SP11", "Bông Tắm (Hàng Tặng Dermaxilic)", "ĐỘC QUYỀN MỚI"), (12, "SP12", "Mặt Nạ Dermaxilic Cũ Demo", "ĐỘC QUYỀN MỚI")])
        con.executemany("INSERT INTO customers(id,code,name,is_active,sale_name,sale_manual,is_boss) VALUES(?,?,?,1,?,?,?)", [
            (1, "KH1", "Khách Một", "Sale A", None, 0), (2, "KH2", "Khách Hai", "Sale B", None, 0),
            (3, "KH3", "Khách Sếp", "Sale A", None, 1), (4, "KH4", "Khách Bốn", "Sale A", "Sale B", 0)])
        con.executemany("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(?,?,?,?,0,?)", [
            (1, "HD1", "2026-12-02 09:00:00", 1, 1), (2, "HD2", "2026-12-03 10:00:00", 2, 1), (3, "HD3", "2026-12-04 11:00:00", 3, 1),
            (4, "HD4", "2026-12-10 23:30:00", 4, 1),             # ngày cuối kỳ, gần nửa đêm
            (5, "HD5", "2026-12-05 08:00:00", 1, 2),             # đã huỷ
            (6, "HD6", "2026-12-05 09:00:00", 2, 3),             # đang xử lý: chưa phải hoá đơn hoàn thành
            (7, "HD7", "2026-12-06 15:00:00", None, 1),          # khách lẻ
            (8, "HD8", "2026-11-25 10:00:00", 1, 1), (9, "HD9", "2026-11-30 22:00:00", 2, 1),   # kỳ trước
            (10, "HD10", "2026-11-20 10:00:00", 1, 1)])          # trước cả kỳ trước
        con.executemany("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total,trade_mark) "
                        "VALUES(?,?,?,?,?,?,?,?)", [
            (1, 1, 1, "SP1", "Serum Dermaxilic Demo", 2, 2000, None), (1, 2, 2, "SP2", "Mặt Nạ Krlab Demo", 3, 300, None),
            (1, 3, 6, "SP6", "Sữa Rửa Mặt Demo", 1, 100, None),
            (1, 4, 11, "SP11", "Bông Tắm (Hàng Tặng Dermaxilic)", 1, 0, None),           # quà 0đ: không tính tiền lẫn số lượng
            (2, 1, 3, "SP3", "Kem Krlab Demo", 4, 4000, None), (2, 2, 4, "SP4", "Vitamin C Eundan Demo", 1, 1000, None),
            (2, 3, 5, "SP5", "Medianswer Collagen Demo", 2, 600, None), (2, 4, 7, "SP7", "Khăn Giấy Demo", 5, 50, None),
            (3, 1, 1, "SP1", "Serum Dermaxilic Demo", 1, 1000, None), (3, 2, 8, "SP8", "Kem Cận Date Demo", 2, 200, None),
            (3, 3, 10, "SP10", "Son Môi Lạ Demo", 1, 100, None), (3, 4, 9, "SP9", "Tinh Nghệ Demo", 1, 500, None),
            (4, 1, 6, "SP6", "Sữa Rửa Mặt Demo", 1, 700, "ĐỘC QUYỀN MỚI"),             # nhãn trên dòng hoá đơn thắng nhãn của mã
            (5, 1, 1, "SP1", "Serum Dermaxilic Demo", 10, 10000, None), (6, 1, 3, "SP3", "Kem Krlab Demo", 1, 999, None),
            (7, 1, 7, "SP7", "Khăn Giấy Demo", 1, 20, None),
            (8, 1, 1, "SP1", "Serum Dermaxilic Demo", 1, 1500, None), (8, 2, 6, "SP6", "Sữa Rửa Mặt Demo", 2, 200, None),
            (9, 1, 5, "SP5", "Medianswer Collagen Demo", 1, 300, None), (9, 2, 12, "SP12", "Mặt Nạ Dermaxilic Cũ Demo", 1, 400, None),
            (10, 1, 1, "SP1", "Serum Dermaxilic Demo", 1, 9999, None)])


def _g(d, key):
    return next(g for g in d["groups"] if g["key"] == key)


def _b(g, code):
    return next(b for b in g["brands"] if b["code"] == code)


def test_nhom_thuong_hieu_va_ma_hang(admin):
    _seed()
    d = admin.get(URL).json()
    assert [g["key"] for g in d["groups"]] == ["excl_new", "excl_old", "normal", "slow"]           # thứ tự cố định
    assert [g["label"] for g in d["groups"]] == ["Độc quyền mới", "Độc quyền cũ", "Hàng thông thường", "Tồn lâu – cận date"]
    assert (d["from"], d["to"], d["prev_from"], d["prev_to"]) == ("2026-12-01", "2026-12-10", "2026-11-21", "2026-11-30")
    N, O, T, S = (_g(d, k) for k in ("excl_new", "excl_old", "normal", "slow"))
    # nhãn lạ / để trống → hàng thông thường; nhãn trên dòng hoá đơn (SP6 ở HD4) đưa dòng đó sang ĐQ mới
    assert (N["rev"], N["qty"], N["items"]) == (4500, 8, 4)
    assert (O["rev"], O["qty"], O["items"]) == (5700, 8, 4)
    assert (T["rev"], T["qty"], T["items"]) == (170, 7, 2) and [p["code"] for p in T["products"]] == ["SP6", "SP7"]
    assert (S["rev"], S["qty"], S["brands"], [p["code"] for p in S["products"]]) == (200, 2, [], ["SP8"])
    assert T["brands"] == [] and all(p["brand"] == "" for p in T["products"] + S["products"])
    # tổng = cộng các nhóm; mã nằm ở hai nhóm (SP6) chỉ đếm một lần
    assert d["total"] == {"rev": 10570, "qty": 25, "items": 10}
    assert d["total"]["rev"] == sum(g["rev"] for g in d["groups"]) and d["total"]["qty"] == sum(g["qty"] for g in d["groups"])
    assert d["prev_total"] == {"rev": 2400, "qty": 5, "items": 4}
    # thương hiệu theo tên hàng, chỉ trong nhóm độc quyền; Krlab có ở cả ĐQ mới (SP2) lẫn ĐQ cũ (SP3) theo nhãn từng mã
    assert [(b["code"], b["rev"], b["qty"]) for b in N["brands"]] == [("Dermaxilic", 3000, 3), ("Khác", 700, 1), ("Nghệ", 500, 1), ("Krlab", 300, 3)]
    assert [(b["code"], b["rev"], b["qty"]) for b in O["brands"]] == [("Krlab", 4000, 4), ("Eundan", 1000, 1), ("Medianswer", 600, 2), ("Khác", 100, 1)]
    assert _b(N, "Khác")["name"] == "Thương hiệu khác" and _b(N, "Krlab")["name"] == "Krlab"
    assert d["brand_order"] == [b for b, _ in reports.EXCL_BRANDS] + ["Khác"]
    assert all(b["ci"] == d["brand_order"].index(b["code"]) for g in (N, O) for b in g["brands"])
    assert _b(N, "Krlab")["ci"] == _b(O, "Krlab")["ci"]                                           # cùng thương hiệu = cùng màu
    # mỗi mức là tổng của mức con: thương hiệu cộng bằng nhóm, mã cộng bằng thương hiệu
    for g in (N, O):
        assert sum(b["rev"] for b in g["brands"]) == g["rev"] and sum(b["prev_rev"] for b in g["brands"]) == g["prev_rev"]
        for b in g["brands"]:
            assert sum(p["rev"] for p in b["products"]) == b["rev"] and sum(p["qty"] for p in b["products"]) == b["qty"]
            assert all(p["brand"] == b["code"] for p in b["products"])
    D = _b(N, "Dermaxilic")
    assert [(p["code"], p["rev"], p["qty"], p["prev_rev"], p["prev_qty"]) for p in D["products"]] == [
        ("SP1", 3000, 3, 1500, 1), ("SP12", 0, 0, 400, 1)]                                       # xếp doanh thu giảm dần; mã chỉ bán kỳ trước vẫn có
    assert (D["items"], D["prev_items"]) == (1, 2)
    p = D["products"][0]
    assert set(p) == {"pid", "code", "name", "brand", "rev", "qty", "prev_rev", "prev_qty"} and (p["pid"], p["name"]) == (1, "Serum Dermaxilic Demo")
    assert [x["code"] for x in N["products"]] == ["SP1", "SP6", "SP9", "SP2", "SP12"]
    assert all(isinstance(x["rev"], int) for g in d["groups"] for x in g["products"])


def test_khong_ap_thiet_lap_thuong_hieu_khach_muc_tieu(admin):
    """Medianswer bị ẩn ở Khách mục tiêu, Krlab bị ép sang ĐQ cũ: ở đây vẫn hiện đủ, nhóm vẫn theo nhãn KiotViet của từng mã."""
    _seed()
    db.set_meta("excl_brand_cfg", json.dumps({"Medianswer": {"hide": True}, "Krlab": {"group": "excl_old"}}))
    d = admin.get(URL + "&_=1").json()
    O, N = _g(d, "excl_old"), _g(d, "excl_new")
    assert _b(O, "Medianswer")["rev"] == 600 and _b(N, "Krlab")["rev"] == 300 and _b(O, "Krlab")["rev"] == 4000
    assert O["rev"] == 5700 and d["total"]["rev"] == 10570
    top = admin.get("/api/report/products/exclusive/top?from=2026-12-01&to=2026-12-10").json()
    assert "Medianswer" not in top["brands"]                                                       # trang Khách mục tiêu vẫn ẩn như thiết lập


def test_bo_don_huy_va_dong_0d(admin):
    _seed()
    d = admin.get(URL).json()
    N = _g(d, "excl_new")
    assert "SP11" not in [p["code"] for p in N["products"]]                       # quà 0đ không có dòng, không cộng số lượng
    assert _b(N, "Dermaxilic")["qty"] == 3                                        # đơn huỷ HD5 (10 sp) không tính
    assert _b(_g(d, "excl_old"), "Krlab")["rev"] == 4000                          # HD6 đang xử lý không tính
    with db.cursor() as con:                                                      # chỉ còn quà 0đ + đơn huỷ trong kỳ: không có gì
        con.execute("DELETE FROM invoice_details WHERE invoice_id IN (2,3,4,7) OR (invoice_id=1 AND sub_total>0)")
    d = admin.get(URL + "&_=2").json()
    assert d["total"] == {"rev": 0, "qty": 0, "items": 0} and all(g["rev"] == 0 and g["qty"] == 0 and g["items"] == 0 for g in d["groups"])
    assert d["prev_total"]["rev"] == 2400 and [g["key"] for g in d["groups"]] == ["excl_new", "excl_old", "normal", "slow"]


def test_ky_truoc(admin):
    _seed()
    d = admin.get(URL).json()
    N, O, T, S = (_g(d, k) for k in ("excl_new", "excl_old", "normal", "slow"))
    assert (N["prev_rev"], N["prev_qty"], O["prev_rev"], O["prev_qty"], T["prev_rev"], T["prev_qty"], S["prev_rev"]) == (1900, 2, 300, 1, 200, 2, 0)
    assert _b(N, "Dermaxilic")["prev_rev"] == 1900 and _b(O, "Medianswer")["prev_qty"] == 1
    assert next(p for p in T["products"] if p["code"] == "SP6")["prev_rev"] == 200
    d = admin.get("/api/report/products/mix?from=2026-11-21&to=2026-11-30").json()      # xem chính kỳ trước: khớp số "kỳ trước" ở trên
    assert d["total"] == {"rev": 2400, "qty": 5, "items": 4} and _g(d, "excl_new")["rev"] == 1900
    assert (d["prev_from"], d["prev_to"]) == ("2026-11-11", "2026-11-20") and d["prev_total"]["rev"] == 9999   # HD10 rơi vào kỳ trước của kỳ đó
    assert admin.get("/api/report/products/mix?from=2026-12-10&to=2026-12-01").status_code == 400
    assert admin.get("/api/report/products/mix?from=2026-13-01&to=2026-12-10").status_code == 400
    assert admin.get("/api/report/products/mix?from=abc&to=2026-12-10").status_code == 400


def test_quyen_sale_va_trang_hang_hoa(client):
    _seed()
    assert main_auth.pages_for("/api/report/products/mix") == {"products"}
    add_user("sale.a", role="sale", sale_name="Sale A")
    c = login(client, "sale.a")
    for q in ("", "&sale=Sale%20B"):                       # sale chỉ thấy khách của mình, gửi tên sale khác cũng vậy
        d = c.get(URL + q).json()
        assert d["total"]["rev"] == 4200 and [g["rev"] for g in d["groups"]] == [3800, 100, 100, 200]
        assert [b["code"] for b in _g(d, "excl_new")["brands"]] == ["Dermaxilic", "Nghệ", "Krlab"]
    add_user("mkt.a", role="mkt", dept="MKT")              # nhóm quyền không có trang Hàng hoá
    assert login(client, "mkt.a").get(URL).status_code == 403
    with db.cursor() as con:                               # chỉ có tab Hàng tặng (gifts) cũng không xem được tỉ trọng
        con.execute("UPDATE roles SET pages='[\"gifts\"]' WHERE code='hcns'")
    add_user("nv.qua", role="hcns")
    assert login(client, "nv.qua").get(URL).status_code == 403
    c = login(client, "admin", "admin-test")
    d = c.get(URL + "&sale=Sale%20B").json()               # quản lý lọc một sale: sale hiệu lực (gán tay thắng KiotViet)
    assert d["total"]["rev"] == 6350 and _b(_g(d, "excl_new"), "Khác")["rev"] == 700


def test_loc_khach_sep(admin):
    _seed()
    b = admin.get(URL + "&boss=boss").json()
    assert b["total"]["rev"] == 1800 and [g["rev"] for g in b["groups"]] == [1500, 100, 0, 200]
    s = admin.get(URL + "&boss=sale").json()
    assert s["total"]["rev"] == 10570 - 1800 and _g(s, "normal")["rev"] == 170                    # khách lẻ tính vào khách sale
    a = admin.get(URL + "&boss=all").json()
    assert a["total"]["rev"] == 10570 and b["total"]["rev"] + s["total"]["rev"] == a["total"]["rev"]


def test_khop_tab_hang_doc_quyen(admin):
    """Cùng dữ liệu (bỏ dòng 0đ vì tab Hàng độc quyền cộng cả số lượng quà): doanh thu + số lượng từng nhóm / thương hiệu khớp reports.exclusive."""
    _seed()
    d0 = reports.product_mix("2026-12-01", "2026-12-10")
    e0 = reports.exclusive("2026-12-01", "2026-12-10")
    assert [_g(d0, k)["rev"] for k in ("excl_new", "excl_old")] == [G["rev"] for G in e0["groups"]]       # tiền luôn khớp
    assert _g(d0, "excl_new")["qty"] == e0["groups"][0]["qty"] - 1                                        # trừ đúng 1 quà 0đ
    with db.cursor() as con:
        con.execute("DELETE FROM invoice_details WHERE sub_total = 0")
    for sale, boss in ((None, "all"), (None, "boss"), (None, "sale"), ("Sale A", "all"), ("Sale B", "all"), (["Sale A", "Sale B"], "sale")):
        d, e = reports.product_mix("2026-12-01", "2026-12-10", sale, boss), reports.exclusive("2026-12-01", "2026-12-10", sale, boss)
        for G in e["groups"]:
            M = _g(d, G["key"])
            assert (M["rev"], M["qty"], M["items"]) == (G["rev"], G["qty"], G["products"]), (sale, boss, G["key"])
        mb = {(g["key"], b["code"]): (b["rev"], b["qty"]) for g in d["groups"] for b in g["brands"] if b["rev"]}
        eb = {(b["group"], b["brand"]): (b["rev"], b["qty"]) for b in e["brands"]}
        assert mb == eb, (sale, boss)


def test_tro_ly_va_so_tay(admin):
    _seed()
    v = ai_view.VIEWS["ti_trong_hang_hoa"]
    assert v[0] == "/api/report/products/mix" and v[2] == ["from", "to", "sale", "boss"] and "ti_trong_hang_hoa" not in ai_view.INTERNAL
    assert "Tỉ trọng hàng hoá" in ai_view.SO_TAY
    from app.main_auth import COOKIE
    r = ai_view.run(admin.cookies.get(COOKIE), page="ti_trong_hang_hoa", params={"from": "2026-12-01", "to": "2026-12-10"})
    assert "error" not in r and r["total"]["rev"] == 10570


# ---------------------------------------------------------------------------
# Giao diện: chạy đúng các hàm mx… của index.html bằng Node (không cần trình duyệt)
NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")


def _line(start):
    a = SRC.index(start)
    return SRC[a:SRC.index("\n", a) + 1]


def _mx_block():
    a = SRC.index("// ----- Tỉ trọng hàng hoá (tab của Hàng hoá)")
    return SRC[a:SRC.index("// ----- Khách mục tiêu (trang riêng", a)]


def _payload():
    def P(pid, rev, qty, prev=0, pq=0, brand=""):
        return {"pid": pid, "code": f"SP{pid}", "name": f"Hàng {pid}", "brand": brand, "rev": rev, "qty": qty, "prev_rev": prev, "prev_qty": pq}

    def roll(L):
        return {"rev": sum(x["rev"] for x in L), "qty": sum(x["qty"] for x in L), "items": sum(1 for x in L if x["rev"]),
                "prev_rev": sum(x["prev_rev"] for x in L), "prev_qty": sum(x["prev_qty"] for x in L)}
    normal = [P(100 + i, 1000 - i * 50, i + 1, 500, 2) for i in range(12)] + [P(200, 0, 0, 300, 3)]   # 12 mã có bán + 1 mã chỉ bán kỳ trước
    der = [P(1, 5000, 10, 0, 0, "Dermaxilic"), P(2, 0, 0, 800, 4, "Dermaxilic")]
    kn, ko, me = [P(3, 2000, 50, 0, 0, "Krlab")], [P(4, 3000, 30, 0, 0, "Krlab")], [P(5, 1000, 5, 0, 0, "Medianswer")]
    brand = lambda code, ci, L: {"code": code, "name": code, "ci": ci, **roll(L), "products": L}           # noqa: E731
    group = lambda key, label, B, L: {"key": key, "label": label, **roll(L), "brands": B, "products": L}   # noqa: E731
    groups = [group("excl_new", "Độc quyền mới", [brand("Dermaxilic", 0, der), brand("Krlab", 1, kn)], der + kn),
              group("excl_old", "Độc quyền cũ", [brand("Krlab", 1, ko), brand("Medianswer", 4, me)], ko + me),
              group("normal", "Hàng thông thường", [], normal), group("slow", "Tồn lâu – cận date", [], [])]
    return {"from": "2026-12-01", "to": "2026-12-10", "prev_from": "2026-11-21", "prev_to": "2026-11-30",
            "total": {"rev": sum(g["rev"] for g in groups), "qty": sum(g["qty"] for g in groups), "items": 16},
            "prev_total": {"rev": sum(g["prev_rev"] for g in groups), "qty": sum(g["prev_qty"] for g in groups), "items": 14},
            "groups": groups, "brand_order": [b for b, _ in reports.EXCL_BRANDS] + ["Khác"]}


FAKE = """let THEME=null,DARK=false;const state={charts:{}};
const LIGHT={'--s1':'#2a78d6','--s3':'#1baf7a','--s4':'#eda100','--s5':'#e87ba4','--muted':'#64748b','--surface':'#ffffff','--text':'#0f172a'};
const DARKT={'--s1':'#3987e5','--s3':'#199e70','--s4':'#c98500','--s5':'#d55181','--muted':'#94a3b8','--surface':'#111a2b','--text':'#e2e8f0'};
const css=v=>((THEME==='dark'||(THEME!=='light'&&DARK))?DARKT:LIGHT)[v]||'';
globalThis.document={documentElement:{getAttribute:()=>THEME}};globalThis.window=globalThis;globalThis.matchMedia=()=>({matches:DARK});
const Chart={defaults:{font:{family:'sans-serif'}}};
"""


def _node(js, tmp_path):
    f = tmp_path / "mx.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


@NODE
def test_giao_dien_cay_di_sau_va_mau(tmp_path):
    helpers = "".join(_line(s) for s in ("const fmt=", "const fmtK=", "const esc=", "function ovkDl(", "const XT_COL="))
    r = _node(FAKE + helpers + _mx_block() + "const D=" + json.dumps(_payload(), ensure_ascii=False) + """;
const R={},T=mxTree(D),ids=L=>L.map(s=>s.id),G=k=>T.root.kids.find(g=>g.key===k),N=G('normal');
R.root=ids(mxSplit(T.root,'rev').slices);R.rootAll=ids(mxSplit(T.root,'rev').all);              // thứ tự cố định, nhóm 0 không thành lát
R.x=[ids(T.x.kids),T.x.rev,T.x.qty,T.x.items];
let sp=mxSplit(N,'rev');R.nRev=[ids(sp.slices).slice(0,3),sp.slices.length,sp.other.label,sp.other.rev,sp.other.prev_rev,ids(sp.other.kids),sp.other.items];
sp=mxSplit(N,'qty');R.nQty=[ids(sp.slices)[0],ids(sp.other.kids)];                                 // top 10 theo số đang xem
const tr=p=>{const t=mxFind(T,p,'rev');return t?ids(t):null};
R.find=[tr([]),tr(['g:normal','o']),tr(['x','g:excl_old','b:Krlab']),tr(['b:Krlab']),tr(['g:normal','o','o']),tr(['g:normal','p:100']),tr(['x','o'])];
R.otherSplit=mxSplit(mxFind(T,['g:normal','o'],'rev').pop(),'rev').other;                       // 3 dòng còn lại: không chia tiếp
const Nn=G('excl_new'),No=G('excl_old'),kN=Nn.kids.find(b=>b.code==='Krlab'),kO=No.kids.find(b=>b.code==='Krlab');
R.krlab=[mxCols(Nn,'rev')(kN),mxCols(No,'rev')(kO)];
R.groups=['excl_new','excl_old','normal','slow'].map(mxGCol);
const der=Nn.kids.find(b=>b.code==='Dermaxilic');R.derOne=mxCols(der,'rev')(der.kids[0]);           // một mã có bán: đúng màu thương hiệu
const ramp=mxRamp('#3b82f6',10);R.rampL=ramp.map(mxOkL);R.rampEnd=mxCon(ramp[9],'#ffffff');R.ramp1=mxRamp('#3b82f6',1);
const cN=mxCols(N,'rev'),s2=mxSplit(N,'rev');R.normalCols=s2.slices.map(cN);
R.to=[mxTo(['g:normal'],N.kids[0]),mxTo(['g:normal'],s2.other),mxTo(['g:excl_new'],kN)];
R.concl=mxConcl(T,'rev').map(c=>[c.level,c.text]);R.conclQty=mxConcl(T,'qty')[0].text;
R.pc=[mxPc(37.14),mxPc(48),mxPc(null)];
N.kids[0].label='<b>Hàng & "lạ"</b>';R.leg=mxLegend(N,'rev',['g:normal']);
THEME='dark';R.dark=[mxDark(),mxGCol('excl_new'),mxGCol('excl_old'),mxCols(Nn,'rev')(kN)];
const rd=mxRamp('#1a73fd',6);R.rampDarkL=rd.map(mxOkL);R.rampDarkEnd=mxCon(rd[5],'#111a2b');
THEME=null;DARK=true;R.osDark=mxDark();THEME='light';R.lightAttr=mxDark();
console.log(JSON.stringify(R));""", tmp_path)
    assert r["root"] == ["g:excl_new", "g:excl_old", "g:normal"] and r["rootAll"] == ["g:excl_new", "g:excl_old", "g:normal", "g:slow"]
    assert r["x"] == [["g:excl_new", "g:excl_old"], 11000, 95, 4]
    # hàng thông thường 12 mã có bán: 10 lát lớn nhất + "Hàng khác"; phần khác gồm cả mã chỉ bán kỳ trước, bấm vào được
    assert r["nRev"] == [["p:100", "p:101", "p:102"], 11, "Hàng khác (2 mã)", 500 + 450, 1300, ["p:110", "p:111", "p:200"], 2]
    assert r["nQty"] == ["p:111", ["p:101", "p:100", "p:200"]]
    assert r["find"][0] == ["root"] and r["find"][1] == ["root", "g:normal", "o"]
    assert r["find"][2] == ["root", "x", "g:excl_old", "b:Krlab"]
    assert r["find"][3:] == [None, None, None, None]                    # nhánh không có / lá / "Khác" không còn → về gốc
    assert r["otherSplit"] is None
    assert r["krlab"] == ["#ea580c", "#ea580c"]                         # cùng thương hiệu cùng màu ở ĐQ mới lẫn ĐQ cũ
    assert r["groups"] == ["#1baf7a", "#2a78d6", "#e87ba4", "#eda100"]  # token --s3 / --s1 / --s5 / --s4
    assert r["derOne"] == "#3b82f6" and r["ramp1"] == ["#3b82f6"]
    L = r["rampL"]
    assert all(b > a for a, b in zip(L, L[1:])) and r["rampEnd"] >= 2  # lát lớn nhất đậm nhất, sáng dần, lát cuối vẫn ≥ 2:1 với nền
    assert r["normalCols"][-1] == "#64748b" and len(set(r["normalCols"][:10])) == 10
    assert r["to"] == [["g:normal"], ["g:normal", "o"], ["g:excl_new", "b:Krlab"]]
    assert r["concl"][0] == ["good", "Hàng độc quyền chiếm 55,8% doanh thu (ĐQ cũ 20,3% · ĐQ mới 35,5%), ▲ 44,6 điểm so kỳ trước."]
    assert r["concl"][1][1] == "Độc quyền mới: Dermaxilic lớn nhất, 71,4% (▼ 28,6 điểm so kỳ trước) · Độc quyền cũ: Krlab lớn nhất, 75%."
    assert r["concl"][2][1] == "Top 10 mã hàng thông thường chiếm 89,1% doanh thu hàng thông thường (12 mã có bán)."
    assert r["conclQty"].startswith("Hàng độc quyền chiếm 54,9% số lượng")
    assert r["pc"] == ["37,1%", "48%", "–"]
    assert "&lt;b&gt;Hàng &amp; &quot;lạ&quot;&lt;/b&gt;" in r["leg"] and "<b>Hàng" not in r["leg"]
    assert r["dark"] == [True, "#058559", "#3987e5", "#b4410f"]         # nền tối: bản màu tối đã kiểm
    Ld = r["rampDarkL"]
    assert all(b < a for a, b in zip(Ld, Ld[1:])) and r["rampDarkEnd"] >= 2   # nền tối: lát lớn sáng nhất, nhỏ dần chìm về nền
    assert r["osDark"] is True and r["lightAttr"] is False
