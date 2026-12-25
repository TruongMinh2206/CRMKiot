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
    monkeypatch.setattr(gifts, "_sync_at", [None])          # giới hạn 1 lần / phút tính riêng từng bài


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


NOTE_QUA1 = ["KD Sale B lên đơn HD001 mua 4 Gội A1 tặng 4 Ủ A (chương trình mua 1 tặng 1)",
             "KD Sale A lên đơn HD002 mua 2 Gội A1 tặng 3 Ủ A (chương trình mua 1 tặng 1) → Tặng thừa 1",
             "KD Sale A lên đơn HD003 mua 3 Kem B1 tặng 1 Ủ A (chưa có chương trình) → Sai quà"]


# ---------------------------------------------------------------------------
# Theo ngày
# ---------------------------------------------------------------------------
def test_theo_ngay_moi_ma_qua_mot_dong_nhu_tab_ngay(admin, ready):
    d = admin.get("/api/gifts/day").json()                   # mặc định: hôm qua
    assert (d["from"], d["to"]) == (D, D)
    assert (d["configured"], d["can_export"], d["can_fix"], d["rules"]["rows"], d["rules"]["review"]) == (True, True, True, 4, 0)
    assert d["branches"] == ["Chi nhánh 1", "Chi nhánh 2"]
    assert d["counts"] == {"over": 1, "wrong": 1, "ended": 0, "none": 1, "review": 0, "ok": 2, "total": 5}
    assert d["code_counts"] == {"over": 1, "wrong": 0, "ended": 0, "none": 1, "review": 0, "ok": 2, "total": 4}
    # như file KiotViet: xếp theo nhóm hàng, thương hiệu, tên
    assert [r["code"] for r in d["codes"]] == ["QZ9", "QUA1", "QK2", "QK1"]
    C = by(d["codes"])
    a = C["QUA1"]
    assert (a["group"], a["name"], a["brand"], a["qty"], a["returned"], a["invoices"], a["cost"]) == (
        "Quà tặng", "Ủ A (Hàng tặng không bán)", "Hãng A", 8, 0, 3, 8 * 15000)
    assert a["sellers"] == ["Sale B", "Sale A"]                                          # cột KD lên đơn
    assert a["note"] == "\n".join("- " + s for s in NOTE_QUA1)                           # cột Ghi chú: mỗi hoá đơn một dòng
    assert (a["km"], a["km_vn"], a["km_all"]) == ("hang", "HÀNG TẶNG THEO CHƯƠNG TRÌNH", ["hang", "none"])   # cột KM
    assert (a["for"], a["for_codes"], a["verdict"], a["verdict_vn"], a["bad"]) == (["Gội A1"], ["SPA1"], "over", "Tặng thừa", 2)
    k1 = C["QK1"]
    assert k1["note"] == "KD Sale B lên đơn HD004 mua 34 Serum K tặng 3 Máy K (chương trình mua 8 tặng 1)"   # một dòng: không có "- "
    assert (k1["km_vn"], k1["for"], k1["verdict"], k1["cost"], k1["sellers"]) == ("HÀNG TẶNG ĐỘC QUYỀN", ["Serum K"], "ok", 150000, ["Sale B"])
    z = C["QZ9"]
    assert z["note"] == "KD Sale B lên đơn HD005 mua 1 Hàng lạ X tặng 1 Quà Z (chưa có chương trình)"
    assert (z["km_vn"], z["for"], z["verdict_vn"], z["cost"]) == ("CHƯA CÓ CHƯƠNG TRÌNH", [], "Chưa có chương trình", None)


def test_theo_hoa_don_hang_mua_hang_tang_va_ghi_chu(admin, ready):
    d = admin.get(f"/api/gifts/day?from={D}&to={D}").json()
    G = by(d["groups"], "key")
    assert list(G) == ["i:HD001", "i:HD002", "i:HD003", "i:HD004", "i:HD005"]          # theo giờ, HĐ đã huỷ không tính
    g = G["i:HD004"]
    assert (g["day"], g["time"], g["branch"], g["seller"], g["customer"]["code"], g["customer"]["name"]) == (
        D, "14:00", "Chi nhánh 2", "Sale B", "KH4", "Khách 4")
    assert g["invoices"] == [{"code": "HD004", "day": D, "time": "14:00", "status": 1, "status_vn": "Hoàn thành", "seller": "Sale B",
                              "branch": "Chi nhánh 2", "gift": True}]
    assert g["buys"] == [{"code": "SPK1", "name": "Serum K", "qty": 34, "sold": 34, "returned": 0, "program": True}]
    q = by(g["gifts"])
    assert [(x["code"], x["qty"], x["max"], x["over"], x["km"], x["verdict"]) for x in g["gifts"]] == [
        ("QK1", 3, 3, 0, "dq", "ok"), ("QK2", 2, 2, 0, "dq", "ok")]
    assert q["QK1"]["for"] == ["Serum K"] and q["QK2"]["km_vn"] == "HÀNG TẶNG ĐỘC QUYỀN" and q["QK1"]["why"]
    assert (g["verdict"], g["verdict_vn"]) == ("ok", "Đúng") and "3 Máy K × 8 + 2 Cọ K × 5 = 34/34" in g["explain"]
    assert g["note"] == ("KD Sale B lên đơn HD004 mua 34 Serum K tặng 3 Máy K (chương trình mua 8 tặng 1)\n"
                         "KD Sale B lên đơn HD004 mua 34 Serum K tặng 2 Cọ K (chương trình mua 5 tặng 1)")
    assert [x["code"] for x in g["lines"]] == ["SPK1", "QK1", "QK2"] and [x["gift"] for x in g["lines"]] == [False, True, True]
    g2 = G["i:HD002"]
    assert (g2["verdict_vn"], g2["gifts"][0]["over"], g2["gifts"][0]["max"]) == ("Tặng thừa", 1, 2) and g2["note"] == NOTE_QUA1[1]
    g3 = G["i:HD003"]
    assert (g3["verdict"], g3["gifts"][0]["for"], g3["buys"][0]["program"]) == ("wrong", [], True)
    assert "đi với: Gội A1" in g3["gifts"][0]["why"]
    g5 = G["i:HD005"]
    assert (g5["customer"]["name"], g5["buys"][0]["program"], g5["verdict"]) == ("Khách lẻ", False, "none")


def test_khoang_ngay_loc_chi_nhanh_va_tim(admin, ready):
    d = admin.get("/api/gifts/day?from=2026-12-10&to=2026-12-09").json()                  # đảo ngược → đổi chỗ
    assert (d["from"], d["to"], d["counts"]["total"]) == ("2026-12-09", D, 6)
    a = by(d["codes"])["QUA1"]
    assert (a["qty"], a["invoices"]) == (9, 4) and a["note"].startswith("- KD Sale A lên đơn HD006 mua 1 Gội A1 tặng 1 Ủ A")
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
    assert (a["invoices"], a["bad"], a["verdicts"]) == (4, 3, {"ok": 1, "over": 2, "wrong": 1})
    g = by(d["groups"], "key")["i:HD002"]
    assert [i["code"] for i in g["invoices"]] == ["HD002", "HD009"] and (g["gifts"][0]["qty"], g["gifts"][0]["over"]) == (4, 2)
    assert g["note"] == "KD Sale A, Sale B lên đơn HD002+HD009 mua 2 Gội A1 tặng 4 Ủ A (chương trình mua 1 tặng 1) → Tặng thừa 2"
    ws = openpyxl.load_workbook(io.BytesIO(admin.get(f"/api/gifts/export/xlsx?from={D}&to={D}").content))["Theo dõi hàng tặng"]
    R = {x[1]: dict(zip(COLS, x)) for x in ws.iter_rows(min_row=2, values_only=True)}
    assert R["QUA1"]["Kết quả CRM"] == "Tặng thừa (3/4 HĐ)"


def test_tra_hang_ghi_vao_ghi_chu_va_so_tra(admin, ready):
    with db.cursor() as con:
        con.execute("INSERT INTO returns(id,code,return_date,invoice_id,customer_id,status,total) VALUES(1,'TH001','2026-12-10 18:00:00',1,1,1,0)")
        con.execute("""INSERT INTO return_details(return_id,line,product_code,product_name,quantity,price,sub_total)
                       VALUES(1,0,'QUA1','Ủ A (Hàng tặng không bán)',1,0,0)""")
    d = admin.get("/api/gifts/day").json()
    a = by(d["codes"])["QUA1"]
    assert (a["qty"], a["returned"], a["net"], a["cost"]) == (8, 1, 7, 7 * 15000)
    assert a["note"].split("\n")[0] == "- KD Sale B lên đơn HD001 mua 4 Gội A1 tặng 4 Ủ A (đã trả 1) (chương trình mua 1 tặng 1)"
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
    assert (d["can_fix"], d["can_export"], d["branches"]) == (False, True, ["Chi nhánh 1"])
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
    assert (qk1["verdict"], qk1["sellers"]) == ("wrong", ["Sale B"])                   # máy là quà của Serum K, HĐ không mua Serum K
    assert qk1["note"] == "KD Sale B lên đơn HD002+HD008 mua 2 Gội A1 tặng 1 Máy K (chưa có chương trình) → Sai quà"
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
    assert (a["KD lên đơn"], a["KM"], a["Kết quả CRM"]) == ("Sale B, Sale A", "HÀNG TẶNG THEO CHƯƠNG TRÌNH", "Tặng thừa (2/3 HĐ)")
    assert a["Ghi chú"].split("\n")[1:] == ["- " + s for s in NOTE_QUA1[1:]]
    assert ws.cell(2, 14).alignment.wrap_text                                       # cột Ghi chú xuống dòng trong ô
    assert (R["QZ9"]["Tổng giá vốn"], R["QZ9"]["Lợi nhuận"], R["QZ9"]["KM"]) == (None, None, "CHƯA CÓ CHƯƠNG TRÌNH")
    assert R["QK1"]["Kết quả CRM"] == "Đúng" and set(R) == {"QUA1", "QK1", "QK2", "QZ9"}
    det = [[c.value for c in row] for row in wb["Chi tiết hoá đơn"].iter_rows()]
    assert det[0][:4] == ["Ngày", "Giờ", "Hoá đơn", "Chi nhánh"] and len(det) == 1 + 6          # nhóm × quà
    assert det[1][:3] == ["10/12/2026", "09:15", "HD001"] and det[1][7] == "QUA1"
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
    assert (blk["title"], [z["code"] for z in blk["gifts"]], blk["needs_confirm"]) == ("HÃNG K", ["QK1", "QK2"], True)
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
    assert g["note"] == "KD Sale B lên đơn HD001 mua 4 Gội A1 tặng 4 Ủ A (chưa có chương trình) → Sai quà"
    assert g["gifts"][0]["for"] == [] and by(d["codes"])["QUA1"]["for"] == []          # dòng đã tắt: quà không thuộc Gội A1 nữa
    rows = admin.get("/api/gifts/rules?only=fixed").json()["rows"]
    assert [(x["rkey"], x["state"], x["fixed"], x["fix"]) for x in rows] == [("hang|SPA1|QUA1", "off", True, {"off": 1, "text": "Mua 1 tặng 1"})]
    assert admin.get("/api/gifts/rules?only=off").json()["rows"][0]["rkey"] == "hang|SPA1|QUA1"
    # sửa tỉ lệ: mua 1 tặng 2 → HD002 (2 mua, 3 quà) thành đúng
    admin.post("/api/gifts/rules/fix", json={"fkey": "row:hang|SPA1|QUA1", "data": {"n": 1, "m": 2}})
    g = by(admin.get("/api/gifts/day").json()["groups"], "key")["i:HD002"]
    assert g["verdict"] == "ok" and g["note"] == "KD Sale A lên đơn HD002 mua 2 Gội A1 tặng 3 Ủ A (chương trình mua 1 tặng 2)"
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
    r = s.post("/api/gifts/rules/sync")
    assert (r.status_code, r.json()["detail"]) == (429, "Vừa đọc xong, thử lại sau ít phút") and sheet.reads == 1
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
