"""Hàng tặng — API /api/gifts (app/gifts.py): theo ngày (mỗi mã quà một dòng như tab ngày của kế toán: KD lên đơn, ghi chú, KM;
từng nhóm hoá đơn), quyền trang / quyền sửa, phạm vi sale, lọc chi nhánh / tìm, Excel đúng cột, đọc lại sheet (giới hạn 1 lần / phút),
sửa luật, cài đặt. Mã, tên khách, tên sale đều là giả; Google Sheet được thay bằng dữ liệu giả (không ra mạng)."""
import io
import json
import time
import types

import openpyxl
import pytest

from app import ai_view, db, gift_rules, gifts, gsheet
from conftest import add_user, login

D = "2026-12-10"                       # hôm qua (bài kiểm tra cố định hôm nay = 11/12/2026)
FAKE_ID = "1FakeGiftRulesSheet_ForApiTests_0123456"
HANG = "HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG"
DQ = "HÀNG TẶNG ĐỘC QUYỀN"
HANG_TAB = [[], [], ["STT", "Mã hàng", "Tên sản phẩm", "Chương trình", "Mã hàng tặng", "Tên hàng tặng"],
            ["1", "SPA1", "Gội A1", "Mua 1 tặng 1", "QUA1", "Ủ A"],
            ["2", "SPB1", "Kem B1", "Mua 3 tặng 1", "QUB1", "Túi B"]]
DQ_TAB = [["NHÓM HÀNG HÓA", "MÃ HÀNG", "TÊN SẢN PHẨM", "MÃ HÀNG", "TÊN HÀNG TẶNG", "Hàng tồn hiện Kiot", "Hàng sắp về", "Dự kiến ngày về",
           "CHƯƠNG TRÌNH QUÀ TẶNG", "TÌNH TRẠNG", "NOTE"],
          ["HÃNG K", "SPK1", "Serum K", "QK1", "Máy K", "", "", "", "Mua 8 tặng 1", "ĐANG DIỄN RA", ""],
          ["", "", "", "QK2", "Cọ K", "", "", "", "Mua 5 tặng 1", "", ""]]
# mã: (tên KiotViet, nhóm hàng, thương hiệu, giá vốn, tồn)
PRODUCTS = {"SPA1": ("Gội A1", "Chăm sóc tóc", "Hãng A", 50000, 100), "SPB1": ("Kem B1", "Chăm sóc da", "Hãng B", 40000, 100),
            "SPK1": ("Serum K", "Chăm sóc da", "Hãng K", 90000, 100), "SPX9": ("Hàng lạ X", "Khác", "", 10000, 100),
            "QUA1": ("Ủ A (Hàng tặng không bán)", "Quà tặng", "Hãng A", 15000, 40), "QUB1": ("Túi B", "Quà tặng", "Hãng B", 0, 0),
            "QK1": ("Máy K", "Quà tặng", "Hãng K", 50000, 5), "QK2": ("Cọ K", "Quà tặng", "Hãng K", 8000, 12),
            "QZ9": ("Quà Z", "Quà tặng", "", None, 3)}
COLS = ["Nhóm hàng", "Mã hàng", "Tên hàng", "Thương hiệu", "SL Bán", "Doanh thu", "SL Trả", "Giá trị trả", "Doanh thu thuần",
        "Tổng giá vốn", "Lợi nhuận", "Tỷ suất", "KD lên đơn", "Ghi chú", "KM", "Kết quả CRM"]


def L(code, q, amt=0):
    return code, PRODUCTS[code][0], q, amt


def inv(con, iid, code, when, lines, cid=1, seller="Sale B", branch="Chi nhánh 1", status=1):
    con.execute("""INSERT INTO invoices(id,code,purchase_date,status,customer_id,customer_code,customer_name,sold_by_name,branch_name,total)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (iid, code, when, status, cid, f"KH{cid}" if cid else None, f"Khách {cid}" if cid else None, seller, branch,
                 sum(x[3] for x in lines)))
    for n, (pc, pn, q, amt) in enumerate(lines):
        con.execute("""INSERT INTO invoice_details(invoice_id,line,product_code,product_name,quantity,price,sub_total)
                       VALUES(?,?,?,?,?,?,?)""", (iid, n, pc, pn, q, amt / q if q else 0, amt))


@pytest.fixture(autouse=True)
def _nut_doc_lai(monkeypatch):
    monkeypatch.setattr(gifts, "_sync_at", [None, ""])      # giới hạn 1 lần / phút tính riêng từng bài


@pytest.fixture()
def sheet(client, monkeypatch):
    """File luật giả: s.tabs = {tên tab: lưới ô}, s.reads = số lần đọc."""
    s = types.SimpleNamespace(tabs={HANG: HANG_TAB, DQ: DQ_TAB}, reads=0)

    def ranges(sid, rngs):
        s.reads += 1
        return {r: s.tabs.get(r.rsplit("!", 1)[0][1:-1].replace("''", "'"), []) for r in rngs}
    monkeypatch.setattr(gsheet, "tab_titles", lambda sid: list(s.tabs))
    monkeypatch.setattr(gsheet, "read_ranges", ranges)
    return s


@pytest.fixture()
def ready(sheet):
    """Hàng hoá + hoá đơn ngày 10/12 + luật đã đọc từ file giả."""
    with db.cursor() as con:
        for i, (c, (name, cat, tm, cost, oh)) in enumerate(PRODUCTS.items(), 1):
            con.execute("""INSERT INTO products(id,code,name,category_name,trade_mark,cost,on_hand,is_active)
                           VALUES(?,?,?,?,?,?,?,1)""", (i, c, name, cat, tm, cost, oh))
        inv(con, 1, "HD001", f"{D} 09:15:00", [L("SPA1", 4, 400_000), L("QUA1", 4)], cid=1, seller="Sale B")
        inv(con, 2, "HD002", f"{D} 10:00:00", [L("SPA1", 2, 200_000), L("QUA1", 3)], cid=2, seller="Sale A")
        inv(con, 3, "HD003", f"{D} 11:00:00", [L("SPB1", 3, 300_000), L("QUA1", 1)], cid=3, seller="Sale A")
        inv(con, 4, "HD004", f"{D} 14:00:00", [L("SPK1", 34, 3_400_000), L("QK1", 3), L("QK2", 2)], cid=4, seller="Sale B",
            branch="Chi nhánh 2")
        inv(con, 5, "HD005", f"{D} 15:00:00", [L("SPX9", 1, 50_000), L("QZ9", 1)], cid=None, seller="Sale B")
        inv(con, 6, "HD006", "2026-12-09 09:00:00", [L("SPA1", 1, 100_000), L("QUA1", 1)], cid=5, seller="Sale A")      # hôm kia
        inv(con, 7, "HD007", f"{D} 16:00:00", [L("SPA1", 1, 100_000), L("QUA1", 9)], cid=6, seller="Sale A", status=2)  # đã huỷ
    gift_rules.set_sheet(FAKE_ID)
    gift_rules.sync_rules("Kế toán A")
    return sheet


def by(rows, k="code"):
    return {r[k]: r for r in rows}


# người bán giả không có tiền tố "Sales " (không phải sale) → đầu dòng không có "KD"; xem test_ghi_chu_nhu_ke_toan cho sale
NOTE_QUA1 = ["Sale B lên đơn HD001 mua 4 Gội A1 tặng 4 Ủ A (CT mua 1 tặng 1)",
             "Sale A lên đơn HD002 mua 2 Gội A1 tặng 3 Ủ A (CT mua 1 tặng 1)",
             "Sale A lên đơn HD003 1 Ủ A"]
REMARK_QUA1 = ["", "tặng thừa 1 Ủ A", "file luật chưa có hàng nào của HĐ này cho quà này"]   # không lặp chữ kết quả (đã ở nhãn)


# ---------------------------------------------------------------------------
# Theo ngày
# ---------------------------------------------------------------------------
def test_theo_ngay_moi_ma_qua_mot_dong_nhu_tab_ngay(admin, ready):
    d = admin.get("/api/gifts/day").json()                   # mặc định: hôm qua
    assert (d["from"], d["to"]) == (D, D)
    assert (d["configured"], d["can_export"], d["can_fix"], d["rules"]["rows"], d["rules"]["review"]) == (True, True, True, 4, 0)
    assert d["branches"] == ["Chi nhánh 1", "Chi nhánh 2"] and "sa_email" not in d
    assert d["setup_todo"] == ["sep", "nick"]                                      # quản lý: Cài đặt còn trống mã khách sếp, tên gọi
    assert d["counts"] == {"over": 1, "wrong": 0, "ended": 0, "none": 1, "review": 1, "ok": 2, "total": 5}
    assert d["code_counts"] == {"over": 1, "wrong": 0, "ended": 0, "none": 1, "review": 0, "ok": 2, "total": 4}
    # như file KiotViet: xếp theo nhóm hàng, thương hiệu, tên
    assert [r["code"] for r in d["codes"]] == ["QZ9", "QUA1", "QK2", "QK1"]
    C = by(d["codes"])
    a = C["QUA1"]
    assert (a["group"], a["name"], a["brand"], a["qty"], a["returned"], a["invoices"], a["cost"]) == (
        "Quà tặng", "Ủ A (Hàng tặng không bán)", "Hãng A", 8, 0, 3, 8 * 15000)
    assert a["sellers"] == ["Sale B", "Sale A"]                                          # cột KD lên đơn
    assert a["note"] == "\n".join("- " + s for s in NOTE_QUA1)                           # cột Ghi chú: mỗi hoá đơn một dòng, chỉ hàng của quà
    assert (a["km"], a["km_vn"], a["km_all"], a["km_text"]) == ("hang", "HÀNG TẶNG THEO CHƯƠNG TRINH", ["hang"], "HÀNG TẶNG THEO CHƯƠNG TRINH")
    assert (a["for"], a["for_codes"], a["verdict"], a["verdict_vn"], a["bad"]) == (["Gội A1"], ["SPA1"], "over", "Tặng thừa", 2)
    assert a["remark"] == " · ".join(x for x in REMARK_QUA1 if x)                       # kết quả CRM để riêng, không lẫn vào ghi chú
    k1 = C["QK1"]
    assert k1["note"] == "Sale B lên đơn HD004 mua 34 Serum K tặng 3 Máy K (CT mua 8 tặng 1)"   # một dòng: không có "- "
    assert (k1["km_vn"], k1["for"], k1["verdict"], k1["cost"], k1["sellers"]) == ("HÀNG TẶNG ĐỘC QUYỀN", ["Serum K"], "ok", 150000, ["Sale B"])
    z = C["QZ9"]
    assert z["note"] == "Sale B lên đơn HD005 1 Quà Z"                                  # không có chương trình: không kê mọi hàng mua
    assert (z["km_vn"], z["for"], z["verdict_vn"], z["cost"]) == ("", [], "Chưa có chương trình", None)   # KM trống: ô chọn không có mục này


def test_theo_hoa_don_hang_mua_hang_tang_va_ghi_chu(admin, ready):
    d = admin.get(f"/api/gifts/day?from={D}&to={D}").json()
    G = by(d["groups"], "key")
    assert list(G) == ["i:HD001", "i:HD002", "i:HD003", "i:HD004", "i:HD005"]          # theo giờ, HĐ đã huỷ không tính
    g = G["i:HD004"]
    assert (g["day"], g["time"], g["branch"], g["seller"], g["customer"]["code"], g["customer"]["name"]) == (
        D, "14:00", "Chi nhánh 2", "Sale B", "KH4", "Khách 4")
    assert g["invoices"] == [{"code": "HD004", "day": D, "time": "14:00", "status": 1, "status_vn": "Hoàn thành", "seller": "Sale B",
                              "branch": "Chi nhánh 2", "gift": True, "desc": ""}]
    assert g["buys"] == [{"code": "SPK1", "name": "Serum K", "qty": 34, "sold": 34, "returned": 0, "program": True}]
    q = by(g["gifts"])
    # tab độc quyền: máy và cọ là hai chương trình riêng, cùng tính trên 34 serum (như kế toán) → tối đa 4 máy, 6 cọ
    assert [(x["code"], x["qty"], x["max"], x["over"], x["km"], x["verdict"]) for x in g["gifts"]] == [
        ("QK1", 3, 4, 0, "dq", "ok"), ("QK2", 2, 6, 0, "dq", "ok")]
    assert q["QK1"]["for"] == ["Serum K"] and q["QK2"]["km_vn"] == "HÀNG TẶNG ĐỘC QUYỀN" and q["QK1"]["why"]
    assert (g["verdict"], g["verdict_vn"]) == ("ok", "Đúng") and "3 Máy K: tối đa 4 (34 Serum K ÷ 8)" in g["explain"]
    # mỗi mã quà một dòng (HĐ có 2 mã quà → 2 dòng), mỗi dòng ghi chú / KM / kết quả riêng
    assert [(x["note"], x["line_invoices"], x["remark"]) for x in g["gifts"]] == [
        ("Sale B lên đơn HD004 mua 34 Serum K tặng 3 Máy K (CT mua 8 tặng 1)", ["HD004"], ""),
        ("Sale B lên đơn HD004 mua 34 Serum K tặng 2 Cọ K (CT mua 5 tặng 1)", ["HD004"], "")]
    assert g["note"] == "\n".join(x["note"] for x in g["gifts"])
    assert [x["code"] for x in g["lines"]] == ["SPK1", "QK1", "QK2"] and [x["gift"] for x in g["lines"]] == [False, True, True]
    g2 = G["i:HD002"]
    assert (g2["verdict_vn"], g2["gifts"][0]["over"], g2["gifts"][0]["max"]) == ("Tặng thừa", 1, 2) and g2["note"] == NOTE_QUA1[1]
    assert g2["gifts"][0]["remark"] == REMARK_QUA1[1]
    g3 = G["i:HD003"]                                             # quà của Gội A1 trên HĐ chỉ mua Kem B1: Cần xem, không kết luận Sai quà
    assert (g3["verdict"], g3["gifts"][0]["for"], g3["buys"][0]["program"]) == ("review", [], True)
    assert "quà đang đi với: Gội A1" in g3["gifts"][0]["why"] and g3["note"] == NOTE_QUA1[2]
    g5 = G["i:HD005"]
    assert (g5["customer"]["name"], g5["buys"][0]["program"], g5["verdict"]) == ("Khách lẻ", False, "none")


def test_khoang_ngay_loc_chi_nhanh_va_tim(admin, ready):
    d = admin.get("/api/gifts/day?from=2026-12-10&to=2026-12-09").json()                  # đảo ngược → đổi chỗ
    assert (d["from"], d["to"], d["counts"]["total"]) == ("2026-12-09", D, 6)
    a = by(d["codes"])["QUA1"]
    assert (a["qty"], a["invoices"]) == (9, 4) and a["note"].startswith("- Sale A lên đơn HD006 mua 1 Gội A1 tặng 1 Ủ A (CT mua 1 tặng 1)")
    assert admin.get("/api/gifts/day?from=2026-12-09").json()["to"] == "2026-12-09"        # một đầu: đúng ngày đó
    for bad in ("from=10/12/2026", "to=hom-qua", "from=2026-01-01&to=2026-12-10"):
        assert admin.get("/api/gifts/day?" + bad).status_code == 400
    day = lambda **p: admin.get("/api/gifts/day", params=p).json()          # noqa: E731
    d = day(branch="Chi nhánh 2")
    assert [g["key"] for g in d["groups"]] == ["i:HD004"] and [r["code"] for r in d["codes"]] == ["QK2", "QK1"]
    assert d["branches"] == ["Chi nhánh 1", "Chi nhánh 2"]                                  # ô chọn vẫn đủ chi nhánh
    d = day(q="hd003")
    assert [g["key"] for g in d["groups"]] == ["i:HD003"] and [r["code"] for r in d["codes"]] == ["QUA1"]
    d = day(q="may k")                                                                    # không dấu, nhiều chữ
    assert [g["key"] for g in d["groups"]] == ["i:HD004"] and [r["code"] for r in d["codes"]] == ["QK1"]
    assert [g["key"] for g in day(q="Khách 3")["groups"]] == ["i:HD003"]
    assert [g["key"] for g in day(sale="Sale A")["groups"]] == ["i:HD002", "i:HD003"]     # quản lý lọc theo sale
    assert len(day(sale="Sale A|Sale B")["groups"]) == 5


def test_nhom_gop_dem_moi_hoa_don_co_qua(admin, ready):
    """HĐ chỉ có quà gộp với HĐ cùng khách cùng ngày: mọi HĐ có mã quà của nhóm chưa đúng đều tính vào số HĐ chưa đúng (so với số HĐ)."""
    with db.cursor() as con:
        inv(con, 9, "HD009", f"{D} 17:00:00", [L("QUA1", 1)], cid=2, seller="Sale B")      # thêm quà cho Khách 2 → gộp với HD002
    d = admin.get("/api/gifts/day").json()
    a = by(d["codes"])["QUA1"]
    assert (a["invoices"], a["bad"], a["verdicts"]) == (4, 3, {"ok": 1, "over": 2, "review": 1})
    g = by(d["groups"], "key")["i:HD002"]
    assert [i["code"] for i in g["invoices"]] == ["HD002", "HD009"] and (g["gifts"][0]["qty"], g["gifts"][0]["over"]) == (4, 2)
    assert g["note"] == "Sale A, Sale B lên đơn HD002+HD009 mua 2 Gội A1 tặng 4 Ủ A (CT mua 1 tặng 1)"
    assert g["gifts"][0]["remark"] == "tặng thừa 2 Ủ A"
    ws = openpyxl.load_workbook(io.BytesIO(admin.get(f"/api/gifts/export/xlsx?from={D}&to={D}").content))["Theo dõi hàng tặng"]
    R = {x[1]: dict(zip(COLS, x)) for x in ws.iter_rows(min_row=2, values_only=True)}
    assert R["QUA1"]["Kết quả CRM"] == f"Tặng thừa (3/4 HĐ) — 2 Ủ A · {REMARK_QUA1[2]}"


def test_tra_hang_ghi_vao_ghi_chu_va_so_tra(admin, ready):
    with db.cursor() as con:
        con.execute("INSERT INTO returns(id,code,return_date,invoice_id,customer_id,status,total) VALUES(1,'TH001','2026-12-10 18:00:00',1,1,1,0)")
        con.execute("""INSERT INTO return_details(return_id,line,product_code,product_name,quantity,price,sub_total)
                       VALUES(1,0,'QUA1','Ủ A (Hàng tặng không bán)',1,0,0)""")
    d = admin.get("/api/gifts/day").json()
    a = by(d["codes"])["QUA1"]
    assert (a["qty"], a["returned"], a["net"], a["cost"]) == (8, 1, 7, 7 * 15000)
    assert a["note"].split("\n")[0] == "- Sale B lên đơn HD001 mua 4 Gội A1 tặng 4 Ủ A (CT mua 1 tặng 1)"   # số trên HĐ như kế toán
    g = by(d["groups"], "key")["i:HD001"]
    assert (g["gifts"][0]["qty"], g["gifts"][0]["sold"], g["gifts"][0]["returned"]) == (3, 4, 1)
    assert g["returns"][0]["code"] == "TH001"


# ---------------------------------------------------------------------------
# Quyền và phạm vi
# ---------------------------------------------------------------------------
def _role(code, pages, scope="own", perms=()):
    with db.cursor() as con:
        con.execute("INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES(?,?,?,?,?,0,99)",
                    (code, code, json.dumps(pages), scope, json.dumps(list(perms))))


def test_nhom_khong_co_trang_hang_tang_bi_chan(client, ready):
    add_user("gf.kho1", role="kho")                                    # Kho / Thu mua: không có trang Hàng tặng mặc định
    s = login(client, "gf.kho1")
    for path in ("/api/gifts/day", "/api/gifts/rules", "/api/gifts/config", "/api/gifts/export/xlsx"):
        r = s.get(path)
        assert r.status_code == 403, path
    assert s.post("/api/gifts/rules/sync").status_code == 403
    client.cookies.clear()
    assert client.get("/api/gifts/day").status_code == 401


def test_sale_chi_thay_hoa_don_minh_ban(client, ready):
    add_user("gf.sale.a", role="sale", sale_name="Sale A")
    s = login(client, "gf.sale.a")
    d = s.get("/api/gifts/day").json()
    assert [g["key"] for g in d["groups"]] == ["i:HD002", "i:HD003"]
    assert [r["code"] for r in d["codes"]] == ["QUA1"]
    a = d["codes"][0]
    assert (a["qty"], a["invoices"], a["sellers"], a["bad"]) == (4, 2, ["Sale A"], 2)
    assert (d["can_fix"], d["can_export"], d["branches"], "setup_todo" in d) == (False, True, ["Chi nhánh 1"], False)
    assert [g["key"] for g in s.get("/api/gifts/day", params={"sale": "Sale B"}).json()["groups"]] == ["i:HD002", "i:HD003"]   # không xem của người khác
    # quyền xem việc mọi người (todo.full) / phạm vi Tất cả: thấy mọi hoá đơn
    _role("xem_viec", ["gifts"], "own", ["task_all"])
    add_user("gf.bgd.x", role="xem_viec")
    assert len(login(client, "gf.bgd.x").get("/api/gifts/day").json()["groups"]) == 5
    _role("thu_mua", ["gifts"], "all", [])
    add_user("gf.tm1", role="thu_mua")
    t = login(client, "gf.tm1").get("/api/gifts/day").json()
    assert (len(t["groups"]), t["can_fix"], t["can_export"]) == (5, False, False)


def test_truong_nhom_thay_ca_team_hd_gop_thay_neu_co_minh_ban(client, ready):
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale A','Team 1'),('Sale C','Team 1'),('Sale B','Team 2')")
        # HĐ chỉ có quà của Khách 2 do Sale B lên → gộp với HĐ002 (Sale A bán) cùng khách cùng ngày
        inv(con, 8, "HD008", f"{D} 12:00:00", [L("QK1", 1)], cid=2, seller="Sale B")
    add_user("gf.lead.c", role="lead", sale_name="Sale C")
    d = login(client, "gf.lead.c").get("/api/gifts/day").json()
    assert [g["key"] for g in d["groups"]] == ["i:HD002", "i:HD003"]                  # cả team (Sale A, Sale C)
    g = d["groups"][0]
    assert ([i["code"] for i in g["invoices"]], g["sellers"]) == (["HD002", "HD008"], ["Sale A", "Sale B"])
    qk1 = by(g["gifts"])["QK1"]
    assert (qk1["verdict"], qk1["sellers"]) == ("review", ["Sale B"])                  # máy là quà của Serum K, HĐ không mua Serum K
    assert (qk1["note"], qk1["km_vn"]) == ("Sale B lên đơn HD008 1 Máy K", "HÀNG TẶNG ĐỘC QUYỀN")   # chỉ HĐ có quà, không kê hàng khác
    add_user("gf.sale.b", role="sale", sale_name="Sale B")
    keys = [g["key"] for g in login(client, "gf.sale.b").get("/api/gifts/day").json()["groups"]]
    assert keys == ["i:HD001", "i:HD002", "i:HD004", "i:HD005"]                         # nhóm gộp có HĐ mình lên đơn


def test_sale_khong_sua_luat_khong_doi_cai_dat(client, ready):
    add_user("gf.sale.b", role="sale", sale_name="Sale B")
    s = login(client, "gf.sale.b")
    assert s.get("/api/gifts/rules").json()["can_fix"] is False
    r = s.post("/api/gifts/rules/fix", json={"fkey": "row:hang|SPA1|QUA1", "data": {"off": 1}})
    assert r.status_code == 403 and gift_rules.fixes() == {}
    r = s.post("/api/gifts/config", json={"sheet": "", "cfg": {"ignore": "QZ9"}})
    assert r.status_code == 403 and gift_rules.sheet_id() == FAKE_ID and gift_rules.cfg()["ignore"] == []
    assert s.get("/api/gifts/config").json()["can_edit"] is False


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------
def test_xuat_excel_dung_cot_tab_ngay(admin, client, ready):
    with db.cursor() as con:
        con.execute("INSERT INTO returns(id,code,return_date,invoice_id,customer_id,status,total) VALUES(1,'TH001','2026-12-10 18:00:00',1,1,1,0)")
        con.execute("""INSERT INTO return_details(return_id,line,product_code,product_name,quantity,price,sub_total)
                       VALUES(1,0,'QUA1','Ủ A (Hàng tặng không bán)',1,0,0)""")
    r = admin.get(f"/api/gifts/export/xlsx?from={D}&to={D}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "Theo-doi-hang-tang-10122026.xlsx" in r.headers["content-disposition"]
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Theo dõi hàng tặng", "Chi tiết hoá đơn"]
    ws = wb["Theo dõi hàng tặng"]
    rows = [[c.value for c in row] for row in ws.iter_rows()]
    assert rows[0] == COLS
    R = {x[1]: dict(zip(COLS, x)) for x in rows[1:]}
    a = R["QUA1"]
    assert (a["Nhóm hàng"], a["Tên hàng"], a["Thương hiệu"], a["SL Bán"], a["Doanh thu"], a["SL Trả"], a["Giá trị trả"],
            a["Doanh thu thuần"], a["Tổng giá vốn"], a["Lợi nhuận"], a["Tỷ suất"]) == (
        "Quà tặng", "Ủ A (Hàng tặng không bán)", "Hãng A", 8, 0, 1, 0, 0, 7 * 15000, -7 * 15000, "---")
    assert (a["KD lên đơn"], a["KM"], a["Kết quả CRM"]) == ("Sale B, Sale A", "HÀNG TẶNG THEO CHƯƠNG TRINH",
                                                            f"Tặng thừa (2/3 HĐ) — 1 Ủ A · {REMARK_QUA1[2]}")
    assert a["Ghi chú"].split("\n")[1:] == ["- " + s for s in NOTE_QUA1[1:]]          # cột Ghi chú chép nguyên sang file theo dõi
    assert ws.cell(2, 14).alignment.wrap_text                                       # cột Ghi chú xuống dòng trong ô
    assert (R["QZ9"]["Tổng giá vốn"], R["QZ9"]["Lợi nhuận"], R["QZ9"]["KM"] or "") == (None, None, "")
    assert R["QK1"]["Kết quả CRM"] == "Đúng" and set(R) == {"QUA1", "QK1", "QK2", "QZ9"}
    det = [[c.value for c in row] for row in wb["Chi tiết hoá đơn"].iter_rows()]
    assert det[0] == ["Ngày", "Giờ", "Hoá đơn", "Chi nhánh", "KD lên đơn", "Khách", "Hàng mua của quà", "Mã quà", "Tên quà", "SL tặng",
                      "SL trả", "Tối đa được tặng", "KM", "Kết quả CRM", "Ghi chú CRM", "Lời giải", "Ghi chú"]
    assert len(det) == 1 + 6                                                        # mỗi mã quà của một HĐ một dòng (HD004 có 2 mã → 2 dòng)
    assert det[1][:3] == ["10/12/2026", "09:15", "HD001"] and det[1][7] == "QUA1" and det[1][6] == "4 Gội A1"
    assert [x[7] for x in det[1:] if x[2] == "HD004"] == ["QK1", "QK2"] and det[2][14] == "tặng thừa 1 Ủ A"
    # khoảng nhiều ngày: tên file có cả hai ngày; sale chỉ xuất phần mình được xem; không có quyền xuất Excel thì bị chặn
    assert "Theo-doi-hang-tang-0912-10122026.xlsx" in admin.get("/api/gifts/export/xlsx?from=2026-12-09&to=2026-12-10").headers["content-disposition"]
    add_user("gf.sale.a", role="sale", sale_name="Sale A")
    wb = openpyxl.load_workbook(io.BytesIO(login(client, "gf.sale.a").get("/api/gifts/export/xlsx").content))
    assert [x[1] for x in wb["Theo dõi hàng tặng"].iter_rows(min_row=2, values_only=True)] == ["QUA1"]
    _role("chi_xem", ["gifts"], "all", [])
    add_user("gf.xem1", role="chi_xem")
    r = login(client, "gf.xem1").get("/api/gifts/export/xlsx")
    assert r.status_code == 403 and "Excel" in r.json()["detail"]


# ---------------------------------------------------------------------------
# Luật tặng: xem, đọc lại sheet, sửa dòng
# ---------------------------------------------------------------------------
def test_luat_tang_ton_qua_va_loc(admin, ready):
    d = admin.get("/api/gifts/rules").json()
    assert (d["can_fix"], d["status"]["rows"], d["status"]["by"]) == (True, 4, "Kế toán A")
    R = by(d["rows"], "rkey")
    assert set(R) == {"hang|SPA1|QUA1", "hang|SPB1|QUB1", "dq|SPK1|QK1", "dq|SPK1|QK2"}
    a = R["hang|SPA1|QUA1"]
    assert (a["n"], a["m"], a["state"], a["src"], a["stock"], a["active"], a["review"], a["fix"]) == (1, 1, "on", "hang", 40, True, False, None)
    assert (R["dq|SPK1|QK2"]["stock"], R["dq|SPK1|QK2"]["block"], R["hang|SPB1|QUB1"]["stock"]) == (12, "dq:hang k", 0)
    assert "nhieu_qua" in R["dq|SPK1|QK1"]["warn"] and not R["dq|SPK1|QK1"]["review"]
    blk = by(d["blocks"], "block")["dq:hang k"]
    assert (blk["title"], [z["code"] for z in blk["gifts"]], blk["needs_confirm"], blk["auto"]) == ("HÃNG K", ["QK1", "QK2"], False, True)
    assert (d["aliases"], d["aliases_rejected"], d["aliases_suggest"], d["changes"]) == ([], [], [], [])
    assert [r["rkey"] for r in admin.get("/api/gifts/rules?q=co k").json()["rows"]] == ["dq|SPK1|QK2"]
    assert {r["rkey"] for r in admin.get("/api/gifts/rules?only=on").json()["rows"]} == set(R)
    assert admin.get("/api/gifts/rules?only=off").json()["rows"] == [] and admin.get("/api/gifts/rules?only=review").json()["rows"] == []


def test_sua_dong_luat_ap_ngay_vao_ket_qua(admin, ready):
    r = admin.post("/api/gifts/rules/fix", json={"fkey": "row:hang|SPA1|QUA1", "data": {"off": 1}, "note": "tạm dừng tặng"})
    assert r.json() == {"ok": True}
    assert db.one("SELECT note, updated_by FROM gift_fixes") == {"note": "tạm dừng tặng", "updated_by": "Quản trị"}
    d = admin.get("/api/gifts/day").json()
    g = by(d["groups"], "key")["i:HD001"]
    assert g["verdict"] == "wrong" and "dòng đã tắt" in g["gifts"][0]["why"]
    assert g["note"] == "Sale B lên đơn HD001 4 Ủ A" and g["gifts"][0]["remark"].startswith("không tặng với Gội A1 (dòng đã tắt)")
    assert g["gifts"][0]["for"] == [] and by(d["codes"])["QUA1"]["for"] == []          # dòng đã tắt: quà không thuộc Gội A1 nữa
    rows = admin.get("/api/gifts/rules?only=fixed").json()["rows"]
    assert [(x["rkey"], x["state"], x["fixed"], x["fix"]) for x in rows] == [("hang|SPA1|QUA1", "off", True, {"off": 1, "text": "Mua 1 tặng 1"})]
    assert admin.get("/api/gifts/rules?only=off").json()["rows"][0]["rkey"] == "hang|SPA1|QUA1"
    # sửa tỉ lệ: mua 1 tặng 2 → HD002 (2 mua, 3 quà) thành đúng
    admin.post("/api/gifts/rules/fix", json={"fkey": "row:hang|SPA1|QUA1", "data": {"n": 1, "m": 2}})
    g = by(admin.get("/api/gifts/day").json()["groups"], "key")["i:HD002"]
    assert g["verdict"] == "ok" and g["note"] == "Sale A lên đơn HD002 mua 2 Gội A1 tặng 3 Ủ A (CT mua 1 tặng 2)"
    assert admin.post("/api/gifts/rules/fix", json={"fkey": "row:hang|SPA1|QUA1", "data": None}).json() == {"ok": True}
    assert gift_rules.fixes() == {}
    assert admin.post("/api/gifts/rules/fix", json={"fkey": "row:hang|KHONG|CO", "data": {"n": 2}}).status_code == 404
    assert admin.post("/api/gifts/rules/fix", json={"fkey": "row:hang|SPA1|QUA1", "data": {"n": 0}}).status_code == 400
    assert admin.post("/api/gifts/rules/fix", content="không phải JSON", headers={"content-type": "application/json"}).status_code == 400


def test_doc_lai_sheet_toi_da_mot_lan_moi_phut(client, sheet, monkeypatch):
    add_user("gf.sale.b", role="sale", sale_name="Sale B")
    s = login(client, "gf.sale.b")
    r = s.post("/api/gifts/rules/sync")
    assert r.status_code == 400 and "Chưa dán link" in r.json()["detail"] and sheet.reads == 0
    gift_rules.set_sheet(FAKE_ID)
    r = s.post("/api/gifts/rules/sync")                              # ai có trang cũng bấm được "Đọc lại sheet"
    assert r.status_code == 200, r.text
    st = r.json()
    assert (st["ok"], st["added"], st["rows"], st["by"], st["error"], st["configured"]) == (True, 4, 4, "gf.sale.b", "", True)
    assert sheet.reads == 1
    assert st["changes"] == []                                       # lần đầu đọc: không có thay đổi để chọn
    r = s.post("/api/gifts/rules/sync")                              # bấm lại ngay: báo giờ vừa đọc và còn bao lâu (không như "không làm gì")
    assert r.status_code == 429 and sheet.reads == 1
    assert r.json()["detail"].startswith("Vừa đọc lúc 09:00, thử lại sau ") and r.json()["detail"].endswith(" giây")
    assert 1 <= int(r.json()["detail"].split("sau ")[1].split()[0]) <= gifts.SYNC_GAP
    gifts._sync_at[0] = time.monotonic() - gifts.SYNC_GAP - 1
    sheet.tabs[HANG] = HANG_TAB[:4]                                  # Thu mua xoá dòng SPB1 trên sheet
    r = s.post("/api/gifts/rules/sync")
    assert (r.status_code, r.json()["closed"], r.json()["unchanged"]) == (200, 1, 3)

    def denied(sid):
        raise gsheet.ConfigError("Chưa chia sẻ file Google Sheet cho crm@test (quyền Xem là đủ).")
    monkeypatch.setattr(gsheet, "tab_titles", denied)
    gifts._sync_at[0] = None
    r = s.post("/api/gifts/rules/sync")
    assert r.status_code == 400 and "quyền Xem" in r.json()["detail"] and "quyền Xem" in gift_rules.status()["error"]
    # lần đọc lỗi không tính vào giới hạn 1 lần / phút: chia sẻ file xong bấm lại được ngay
    monkeypatch.setattr(gsheet, "tab_titles", lambda sid: list(sheet.tabs))
    r = s.post("/api/gifts/rules/sync")
    assert r.status_code == 200 and r.json()["error"] == "" and sheet.reads == 3
    assert s.post("/api/gifts/rules/sync").status_code == 429


# ---------------------------------------------------------------------------
# Cài đặt
# ---------------------------------------------------------------------------
def test_cai_dat_link_file_luat_va_ma_bo_qua(admin, ready):
    c = admin.get("/api/gifts/config").json()
    assert (c["sheet_id"], c["sa_email"], c["can_edit"], c["cfg"]) == (FAKE_ID, "", True, gift_rules.DEF_CFG)
    assert c["sheet_url"] == f"https://docs.google.com/spreadsheets/d/{FAKE_ID}/edit"
    db.set_meta("gsheet_sa", json.dumps({"client_email": "crm-bot@test-project.iam.gserviceaccount.com", "private_key": "x"}))
    assert admin.get("/api/gifts/config").json()["sa_email"] == "crm-bot@test-project.iam.gserviceaccount.com"
    # mã 0 đồng không phải quà (bao bì, phí…) → không theo dõi
    r = admin.post("/api/gifts/config", json={"sheet": f"https://docs.google.com/spreadsheets/d/{FAKE_ID}/edit#gid=0",
                                              "cfg": {"ignore": "qz9\n", "statuses": [1, 3]}}).json()
    assert (r["ok"], r["sheet_changed"], r["sheet_id"], r["cfg"]["ignore"]) == (True, False, FAKE_ID, ["QZ9"])
    d = admin.get("/api/gifts/day").json()
    assert "QZ9" not in by(d["codes"]) and "i:HD005" not in by(d["groups"], "key")
    # sai link / sai cài đặt: không lưu gì
    assert admin.post("/api/gifts/config", json={"sheet": "không phải link", "cfg": {"auto_min": 30}}).status_code == 400
    assert gift_rules.cfg()["auto_min"] == 60
    other = "1OtherFakeRulesSheet_ForApiTests_98765"
    assert admin.post("/api/gifts/config", json={"sheet": other, "cfg": {"auto_min": 5}}).status_code == 400
    assert gift_rules.sheet_id() == FAKE_ID
    r = admin.post("/api/gifts/config", json={"sheet": other}).json()
    assert (r["sheet_changed"], r["sheet_id"]) == (True, other) and gift_rules.last_sync() == {}     # file khác: đọc lại từ đầu
    r = admin.post("/api/gifts/config", json={"sheet": ""}).json()
    assert (r["sheet_id"], r["sheet_url"]) == ("", "")
    d = admin.get("/api/gifts/day").json()
    assert (d["configured"], d["rules"]["configured"]) == (False, False)


def test_noi_day_google_sheet_va_tro_ly(admin, ready):
    s = admin.get("/api/gsheet").json()
    e = next(x for x in s["sheets"] if x["name"] == "Luật hàng tặng")
    assert (e["id"], e["access"], e["where"], e["error"]) == (FAKE_ID, "Người xem", "Hàng hoá → Hàng tặng", "")
    assert ai_view.VIEWS["hang_tang"][0] == "/api/gifts/day" and ai_view.VIEWS["hang_tang"][2] == ["from", "to", "sale"]
    assert ai_view.VIEWS["luat_hang_tang"][0] == "/api/gifts/rules" and "q" in ai_view.VIEWS["luat_hang_tang"][2]
    assert "Hàng tặng" in ai_view.SO_TAY and "dòng 0 đồng" in ai_view.SO_TAY.lower()


# ---------------------------------------------------------------------------
# Ghi chú như file theo dõi của kế toán (26/12): tên gọi sale, tên gọn, bộ quà "A + B", khách VP / sếp, mã tương đương, chưa nối file
# ---------------------------------------------------------------------------
GX = "Gội Xả Rosa Tím 1000ml MẪU MỚI VAT (18C/TH)(Tặng 1 Gói Ủ Tóc 120ml+ Hộp Quà Trong) (D)"
NOTE_SEP = ("Chị Giả Định B12 - sảnh B chung cư Mẫu Thử, Phường Giả, Quận Thử, HCM.\nShip nhanh 0901234567 nhận hàng\n"
            "Sếp gửi tặng chị Giả Định trải nghiệm sản phẩm.")
KT_TAB = [[], [], ["STT", "Mã hàng", "Tên sản phẩm", "Chương trình", "Mã hàng tặng", "Tên hàng tặng"],
          ["1", "SPR1", "Gội Xả Rosa Tím 1000ml", "Mua 1 Tặng 1 Ủ Tóc 120ml+ Hộp Quà Trong\nMua 1 Tặng 1 sữa tắm", "QUT", "Ủ Tóc Rosa 120ml"],
          ["", "", "", "", "QST", "Sữa Tắm Rosa 250ml"], ["", "", "", "", "QHQ", "Hộp Quà Trong Rosa"],
          ["2", "SPT1", "Sữa Tắm Teso Hoa Sen", "Mua 2 tặng 1", "QTG", "Túi Giấy Teso"], ["3", "SPT2", "Sữa Tắm Teso Thanh Long", "Mua 2 tặng 1", "QTG", ""]]


@pytest.fixture()
def ke_toan(sheet):
    """Hoá đơn ngày 10/12 kiểu file theo dõi: sale "Sales …", kế toán, khách mang sang VP, khách sếp (mã ở Cài đặt)."""
    sheet.tabs = {HANG: KT_TAB, DQ: DQ_TAB}
    P = {"SPR1": GX, "QUT": "Ủ Tóc Rosa Ủ Ngừa Gãy Rụng 120ml (100G/TH) ( Tặng GX 1000ml )", "QST": "Sữa Tắm Rosa 250ml (Hàng Tặng)",
         "QHQ": "Hộp Quà Trong Rosa ( 1 Hộp Quà + 1 Thiếp)( Hàng Tặng Gội Xả 1000ml)", "SPT1": "Sữa Tắm Teso Hoa Sen Nâu XVAT(6C/TH)",
         "SPT2": "Sữa Tắm Teso THanh Long Đỏ 500ML VAT (6C/TH)", "QTG": "Hộp Giấy Teso (Gồm 1 túi + 2 Dây Quai)", "SPK1": "Serum K",
         "QK1": "Máy K", "QK2": "Cọ K"}
    with db.cursor() as con:
        for i, (c, n) in enumerate(P.items(), 1):
            con.execute("INSERT INTO products(id,code,name,category_name,is_active) VALUES(?,?,?,'Hàng',1)", (i, c, n))
        L2 = lambda c, q, amt=0: (c, P[c], q, amt)                                             # noqa: E731
        inv(con, 1, "HD101", f"{D} 09:00:00", [L2("SPR1", 4, 1_000_000), L2("QUT", 4), L2("QHQ", 4)], cid=1, seller="Sales Nhân Viên A")
        inv(con, 2, "HD102", f"{D} 09:30:00", [L2("SPT1", 25, 2_500_000), L2("SPT2", 15, 1_500_000), L2("QTG", 20)], cid=2,
            seller="Sales Trần Văn Thử")
        inv(con, 3, "HD103", f"{D} 10:00:00", [L2("QK1", 2)], cid=3, seller="KT Thử")
        inv(con, 4, "HD104", f"{D} 11:00:00", [L2("QK2", 1)], cid=4, seller="KT Thử")
        inv(con, 5, "HD105", f"{D} 12:00:00", [L2("QK2", 3)], cid=4, seller="KT Thử")
        con.execute("UPDATE invoices SET customer_name='HÀNG MANG SANG VP' WHERE id=3")
        con.execute("UPDATE invoices SET description='Ship sang VP chụp ảnh\nghi chú dòng 2' WHERE id=3")
        # ghi chú KiotViet kiểu đơn sếp tặng: dòng đầu là người nhận + địa chỉ, dòng 2 số điện thoại (giả) — không được chép vào ghi chú
        con.execute("UPDATE invoices SET description=? WHERE id=4", (NOTE_SEP,))
        con.execute("UPDATE invoices SET description='giao trước 10h' WHERE id=5")
    gift_rules.set_sheet(FAKE_ID)
    gift_rules.sync_rules("Kế toán A")
    # dòng để nguyên tên mặc định ("KT Thử = KT Thử", "Sales Khác = Khác") không lưu
    gift_rules.save_cfg({"sep": ["KH4"], "nick": "Sales Nhân Viên A = NVA\nSales Trần Văn Thử = TVT\n dòng hỏng\nKT Thử = KT Thử\nSales Khác = Khác"})
    return sheet


def test_ghi_chu_nhu_ke_toan(admin, ke_toan):
    d = admin.get(f"/api/gifts/day?from={D}&to={D}").json()
    C = by(d["codes"])
    # HĐ có 2 mã quà → 2 dòng; "Ủ Tóc + Hộp Quà" là một bộ: 4 + 4 cho 4 chai là Đúng; tên gọn như kế toán, "KD <tên gọi>", "(CT mua N tặng M)"
    assert (C["QUT"]["note"], C["QUT"]["km_text"], C["QUT"]["verdict"], C["QUT"]["sellers"]) == (
        "KD NVA lên đơn HD101 mua 4 Gội Xả Rosa Tím 1000ml MẪU MỚI tặng 4 Ủ Tóc Rosa Ủ Ngừa Gãy Rụng 120ml (CT mua 1 tặng 1)",
        "HÀNG TẶNG THEO CHƯƠNG TRINH", "ok", ["NVA"])
    assert (C["QHQ"]["note"], C["QHQ"]["verdict"]) == ("KD NVA lên đơn HD101 mua 4 Gội Xả Rosa Tím 1000ml MẪU MỚI tặng 4 Hộp Quà Trong Rosa "
                                                       "(CT mua 1 tặng 1)", "ok")
    g = by(d["groups"], "key")["i:HD101"]
    assert [(x["code"], x["km"], x["verdict"]) for x in g["gifts"]] == [("QUT", "hang", "ok"), ("QHQ", "hang", "ok")]
    # hai mã cùng "mua 2 tặng 1" cộng chung số mua: (25 + 15) ÷ 2 = 20; nhiều hàng mua nối bằng "+ "
    assert (C["QTG"]["note"], C["QTG"]["verdict"]) == (
        "KD TVT lên đơn HD102 mua 25 Sữa Tắm Teso Hoa Sen Nâu+ 15 Sữa Tắm Teso THanh Long Đỏ 500ML tặng 20 Hộp Giấy Teso (CT mua 2 tặng 1)", "ok")
    # khách mang sang VP: KM riêng, người không phải sale ghi tên không có "KD", lý do = chữ trung tính theo từ khoá ghi chú KiotViet
    assert (C["QK1"]["note"], C["QK1"]["km_text"], C["QK1"]["sellers"]) == (
        "KT Thử lên đơn HD103 2 Máy K - mang sang VP - chụp ảnh / truyền thông", "HÀNG MANG SANG VP", ["KT Thử"])
    # khách sếp: ghi chú HĐ có "tặng" → HÀNG TẶNG SẾP YÊU CẦU; không có → tra luật như khách thường (quà ở tab độc quyền).
    # Lý do không chép tên / địa chỉ / số điện thoại người nhận; ghi chú KiotViet không có từ khoá ("giao trước 10h") thì không ghi lý do
    q2 = C["QK2"]
    assert q2["note"] == "- KT Thử lên đơn HD104 1 Cọ K - tặng khách trải nghiệm\n- KT Thử lên đơn HD105 3 Cọ K"
    every = "\n".join(r["note"] for r in d["codes"]) + "\n".join(x["note"] for g in d["groups"] for x in g["gifts"])
    for bad in ("Giả", "0901", "chung cư", "sảnh", "Phường", "Quận", "giao trước"):
        assert bad not in every, bad
    assert (q2["km_text"], q2["sellers"]) == ("HÀNG TẶNG SẾP YÊU CẦU, HÀNG TẶNG ĐỘC QUYỀN", ["KT Thử"])
    assert d["setup_todo"] == []                                                    # đã nhập mã khách sếp + tên gọi
    with db.cursor() as con:                                                        # bí danh sale có sẵn trong CRM: gợi ý ở Cài đặt
        con.execute("INSERT INTO sale_aliases(alias,sale_name) VALUES('Nhân Viên A','Sales Trần Văn Thử'),('TVT','Sales Trần Văn Thử')")
    c = admin.get("/api/gifts/config").json()
    assert c["cfg"]["nick"] == {"Sales Nhân Viên A": "NVA", "Sales Trần Văn Thử": "TVT"}
    assert {s["name"]: s["aliases"] for s in c["sellers"]} == {"Sales Nhân Viên A": [], "Sales Trần Văn Thử": ["Nhân Viên A"], "KT Thử": []}
    assert {s["name"]: (s["nick"], s["kd"]) for s in c["sellers"]} == {"Sales Nhân Viên A": ("NVA", True), "Sales Trần Văn Thử": ("TVT", True),
                                                                        "KT Thử": ("KT Thử", False)}


def test_ma_tuong_duong_va_doi_ngay_ap_dung_qua_api(client, admin, ready, clock):
    """Luật tặng: cặp mã tương đương (thêm / bỏ), thay đổi luật gần đây → "sửa nhầm" áp cho cả ngày trước. Chỉ quản lý dữ liệu sửa được."""
    with db.cursor() as con:                                         # HĐ mua mã mới của Gội A1 (luật chỉ ghi SPA1)
        con.execute("INSERT INTO products(id,code,name,category_name,trade_mark,cost,on_hand,is_active) VALUES(50,'SPA9','Gội A1 Mẫu Mới','Chăm sóc tóc','',1,1,1)")
        inv(con, 20, "HD020", f"{D} 08:00:00", [("SPA9", "Gội A1 Mẫu Mới", 2, 200_000), L("QUA1", 2)], cid=9, seller="Sale B")
    g = lambda: by(admin.get(f"/api/gifts/day?from={D}&to={D}&_={time.time()}").json()["groups"], "key")["i:HD020"]["gifts"][0]   # noqa: E731
    # tự dò: "Gội A1 Mẫu Mới" cùng tên với "Gội A1" trong file luật → dùng luật của SPA1, ghi chú ghi mã đang bán, kết quả ghi khớp qua mã cũ
    assert [(p["old"], p["new"], p["how"]) for p in admin.get("/api/gifts/rules").json()["aliases"]] == [("SPA1", "SPA9", "cung_ten")]
    x = g()
    assert (x["verdict"], x["note"]) == ("ok", "Sale B lên đơn HD020 mua 2 Gội A1 Mẫu Mới tặng 2 Ủ A (CT mua 1 tặng 1)")
    assert "khớp luật qua mã cũ SPA1" in x["remark"] and x["note"].count("SPA1") == 0
    r = admin.post("/api/gifts/rules/alias", json={"old": "SPA1", "new": "SPA9", "action": "reject"}).json()   # quản lý: không phải cùng hàng
    assert (r["ok"], r["pairs"], [(p["old"], p["new"]) for p in r["rejected"]]) == (True, [], [("SPA1", "SPA9")])
    assert g()["verdict"] == "review"
    admin.post("/api/gifts/rules/alias", json={"old": "SPA1", "new": "SPA9", "action": "restore"})
    assert g()["verdict"] == "ok"
    # hôm sau Thu mua đổi tỉ lệ Gội A1 (mua 1 tặng 1 → mua 2 tặng 1): mặc định áp từ hôm nay; quản lý chọn "sửa nhầm" → áp cả ngày 10/12
    clock.set(clock.value.replace(day=12))
    ready.tabs[HANG] = [HANG_TAB[0], HANG_TAB[1], HANG_TAB[2], ["1", "SPA1", "Gội A1", "Mua 2 tặng 1", "QUA1", "Ủ A"], HANG_TAB[4]]
    r = admin.post("/api/gifts/rules/sync").json()
    assert [(c["kind"], c["new"]["n"], c["old"]["n"]) for c in r["changes"]] == [("change", 2, 1)]
    assert g()["verdict"] == "ok"                                   # 10/12 vẫn theo luật cũ (mua 1 tặng 1)
    assert admin.post("/api/gifts/rules/backdate", json={"keys": "x"}).status_code == 400
    assert admin.post("/api/gifts/rules/backdate", json={"keys": [r["changes"][0]["key"]]}).json() == {"ok": True, "n": 1}
    x = g()
    assert (x["verdict"], x["max"], x["note"]) == ("over", 1, "Sale B lên đơn HD020 mua 2 Gội A1 Mẫu Mới tặng 2 Ủ A (CT mua 2 tặng 1)")
    assert admin.get("/api/gifts/rules").json()["changes"] == []
    add_user("gf.sale.b", role="sale", sale_name="Sale B")             # sale: không sửa cặp mã, không đổi ngày áp dụng
    s = login(client, "gf.sale.b")
    assert s.post("/api/gifts/rules/alias", json={"old": "SPA1", "new": "SPA9", "action": "reject"}).status_code == 403
    assert s.post("/api/gifts/rules/backdate", json={"keys": "all"}).status_code == 403


def test_chua_noi_file_luat_bao_ro_va_email_chia_se(admin, client):
    db.set_meta("gsheet_sa", json.dumps({"client_email": "crm-bot@test-project.iam.gserviceaccount.com", "private_key": "x"}))
    d = admin.get("/api/gifts/day").json()
    assert (d["configured"], d["sa_email"]) == (False, "crm-bot@test-project.iam.gserviceaccount.com")


def test_them_cap_ma_tay_ap_moi_ngay_va_kiem_du_lieu(admin, ready):
    """Mã đang bán khác hẳn tên mã trong file luật (CRM không tự ghép, VD "Curcumin" ↔ "Turmeric"): quản lý thêm cặp tay ở Luật tặng —
    nhập ngược hai ô cũng được (mã có trong file luật là mã cũ), áp cho hoá đơn mọi ngày (kể cả trước lúc thêm), kết quả ghi khớp qua mã cũ;
    mã không có trong file luật / không có trên KiotViet / trùng nhau → 400, không lưu gì."""
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name,category_name,trade_mark,cost,on_hand,is_active) "
                    "VALUES(60,'SPK7','Tinh Chất Kora Turmeric 30ml (40H/TH)','Chăm sóc da','',1,1,1)")
        inv(con, 30, "HD030", "2026-12-09 08:00:00", [("SPK7", "Tinh Chất Kora Turmeric 30ml (40H/TH)", 16, 1_600_000), L("QK1", 2)], cid=8,
            seller="Sale B")
    day = lambda: {x["code"]: x for x in by(admin.get(f"/api/gifts/day?from=2026-12-09&to=2026-12-09&_={time.time()}").json()["groups"],   # noqa: E731
                                                "key")["i:HD030"]["gifts"]}
    assert day()["QK1"]["verdict"] == "review"                                      # quà của Serum K, HĐ mua mã khác
    assert [p["new"] for p in admin.get("/api/gifts/rules").json()["aliases"]] == []   # tên khác hẳn: không tự ghép
    for bad in ({"old": "SPX9", "new": "SPK7"}, {"old": "SPK1", "new": "KHONGCO"}, {"old": "SPK1", "new": "spk1"}):
        assert admin.post("/api/gifts/rules/alias", json={**bad, "action": "add"}).status_code == 400, bad
    assert gift_rules.alias_cfg() == {"add": [], "reject": []}
    r = admin.post("/api/gifts/rules/alias", json={"old": "spk7", "new": " SPK1 ", "action": "add"}).json()   # nhập ngược hai ô
    assert [(p["old"], p["new"], p["how"], p["rules"]) for p in r["pairs"]] == [("SPK1", "SPK7", "tay", 2)]
    x = day()["QK1"]
    assert (x["verdict"], x["max"], x["for_codes"]) == ("ok", 2, ["SPK7"]) and "khớp luật qua mã cũ SPK1" in x["remark"]
    assert x["note"] == "Sale B lên đơn HD030 mua 16 Tinh Chất Kora Turmeric 30ml tặng 2 Máy K (CT mua 8 tặng 1)"
    c = by(admin.get(f"/api/gifts/day?from=2026-12-09&to=2026-12-10&_={time.time()}").json()["codes"])["QK1"]
    assert c["remark"].count("khớp luật qua mã cũ") == 1                           # nhiều hoá đơn: ý "mã cũ" chỉ ghi một lần
    admin.post("/api/gifts/rules/alias", json={"old": "SPK1", "new": "SPK7", "action": "reject"})
    assert day()["QK1"]["verdict"] == "review"


def test_so_luong_ghi_chu_khong_dau_cham_va_chi_hang_lam_ra_qua():
    """Ghi chú: số lượng như kế toán gõ (1000, không "1.000"); chỉ ghi các hàng mua làm ra số quà đã tặng — phần cho nhiều suất trước
    (10 kem mua 3 tặng 1 đủ cho 1 hộp quà thì không ghi 2 serum mua 2 tặng 1); không đủ thì ghi mọi hàng góp được suất."""
    assert [gifts._nq(x) for x in (1000, 5500.0, 2.5, 0, None)] == ["1000", "5500", "2,5", "0", "0"]
    ties = [{"buy": "SR", "n": 2, "m": 1}, {"buy": "KEM", "n": 3, "m": 1}, {"buy": "MAN", "n": None, "m": None, "text": "xem tay"}]
    buys = {"SR": {"qty": 2}, "KEM": {"qty": 10}, "MAN": {"qty": 1}}
    assert [t["buy"] for t in gifts._useful(ties, buys, 1)] == ["KEM", "MAN"]
    assert [t["buy"] for t in gifts._useful(ties, buys, 4)] == ["SR", "KEM", "MAN"]      # cần cả hai phần (3 + 1)
    assert [t["buy"] for t in gifts._useful(ties, buys, 9)] == ["SR", "KEM", "MAN"]      # tặng thừa: ghi mọi hàng góp được suất
    pool = [{"buy": "A", "n": 2, "m": 1}, {"buy": "B", "n": 2, "m": 1}, {"buy": "C", "n": 2, "m": 1}]
    q = {"A": {"qty": 25}, "B": {"qty": 10}, "C": {"qty": 5}}
    assert [t["buy"] for t in gifts._useful(pool, q, 20)] == ["A", "B", "C"]           # cùng tỉ lệ cộng chung: 40 ÷ 2 = 20
    assert [t["buy"] for t in gifts._useful(pool, q, 12)] == ["A"]                     # 25 ÷ 2 = 12 là đủ
    q2 = {"A": {"qty": 2}, "B": {"qty": 10}, "C": {"qty": 0}}                           # 12 ÷ 2 = 6 suất nhưng 10 ÷ 2 = 5 đã đủ 5 quà
    assert [t["buy"] for t in gifts._useful(pool, q2, 5)] == ["B"]
    assert [t["buy"] for t in gifts._useful(pool, q, 0)] == ["A", "B", "C"]            # đã trả hết quà: giữ nguyên


def test_ly_do_trung_tinh_khong_chep_ghi_chu_kiotviet():
    R_ = lambda d, km="", only=False: gifts._reason([{"desc": d}], km, only)          # noqa: E731
    assert R_("Chị Giả B2 - sảnh A chung cư Thử, P. 7, Q. 3\n0901 234 567\nSếp gửi tặng chị Giả trải nghiệm sản phẩm.", "sep") == \
        "tặng khách trải nghiệm"
    assert R_("hàng tặng đối tác. ship qua văn phòng") == "hàng tặng đối tác - mang sang VP"
    assert R_("Gửi tặng khách sinh nhật 23/12\n12 Đường Thử, Phường Giả, Quận 1", only=True) == "tặng khách sinh nhật 23/12"
    assert R_("hỗ trợ điểm bán 12/12") == "hỗ trợ điểm bán 12/12" and R_("đóng quà Tết") == "quà Tết"
    assert R_("GỬI XE KHÁCH VỀ QUÊ", only=True) == "" and R_("giao trước 10h", "vp") == "mang sang VP"
    assert R_("", "sep") == "sếp tặng khách" and R_("tặng thêm", only=True) == "tặng khách" and R_("tặng thêm") == ""
