"""Giá riêng: đọc bảng giá nhóm + giá riêng từng khách từ sheet, gán nhóm khách KiotViet → bảng giá, popup giá từng sản phẩm.
Sheet, mã hàng, mã khách, tên và giá đều là dữ liệu giả."""
from app import db, prices
from conftest import add_user, login

ROWS = [
    ["", "BẢNG GIÁ", "THƯƠNG HIỆU", "NGHỆ", "", "TIPTOE", "", "KRLAB"],
    ["", "", "MÃ SP", "SP100001", "SP100002", "Blurlet Sorbet", "Jelly Stick", "SP100003"],
    ["", "", "TÊN SP", "TINH NGHỆ", "THẠCH NGHỆ", "", "", "RETINAL"],
    ["", "", "VAT", "FALSE", "TRUE", "FALSE", "FALSE", "TRUE"],
    ["", "", "BẢNG GIÁ CHUNG", "1.680", "1.550", "350", "400", "350"],
    ["", "", "GIÁ A1", "800", "720", "195", "205", "230"],
    ["", "", "GIÁ VVIP, VIP", "780", "700", "175", "188", "210"],
    ["", "", "GIÁ KHÁCH LIVE TIỀM NĂNG (XIN SẾP DUYỆT)", "", "", "100", "238", "207"],
    ["", "CHÊNH LỆCH GIỮA GIÁ", "", "1", "2"],
    [],
    ["STT", "MÃ KH", "TÊN KH", "NHÓM KH", "THƯƠNG HIỆU", "ĐỘC QUYỀN MỚI"],
    ["", "", "", "", "MÃ HÀNG", "NGHỆ"],
    ["", "", "", "", "TÊN HÀNG", "SP100001", "SP100002", "", "", "SP100003"],
    ["", "", "", "", "NGƯỜI PHỤ TRÁCH", "Tinh nghệ", "Thạch nghệ", "Son thỏi", "Son Tint Blurlet", "RETINAL"],
    ["1", "KH000001", "Khách Live Một", "KHÁCH LIVE", "KT A", "550.000", "", "", "95.000", "65.000"],
    ["2", "KH000002", "Khách Sỉ Hai", "KHÁCH SỈ", "SALE B", "770.000", "690.000"],
]
URL = "?from=2026-12-01&to=2026-12-31"


def test_doc_sheet_bang_gia():
    b = prices.parse(ROWS)
    assert [t["name"] for t in b["tiers"]] == ["BẢNG GIÁ CHUNG", "GIÁ A1", "GIÁ VVIP, VIP"]       # bỏ hàng "chênh lệch", hàng đề xuất xin duyệt
    chung = b["tiers"][0]["prices"]
    assert chung["SP100001"] == 1680000 and chung["Blurlet Sorbet"] == 350000                      # nghìn đồng → đồng
    p = {x["key"]: x for x in b["products"]}
    assert p["SP100001"]["brand"] == "NGHỆ" and p["SP100002"]["brand"] == "NGHỆ" and p["Jelly Stick"]["brand"] == "TIPTOE"
    assert p["SP100001"]["vat"] is False and p["SP100003"]["vat"] is True
    c = {x["code"]: x for x in b["custom"]}
    assert c["KH000001"]["prices"] == {"SP100001": 550000, "Blurlet Sorbet": 95000, "SP100003": 65000}   # cột son không mã ghép theo tên
    assert c["KH000001"]["group"] == "KHÁCH LIVE" and c["KH000001"]["owner"] == "KT A"
    assert c["KH000002"]["prices"] == {"SP100001": 770000, "SP100002": 690000}


def _seed():
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name) VALUES(1,'SP100001','Tinh Nghệ Demo 365'),(2,'SP100002','Thạch Nghệ Demo'),(3,'SP100003','Retinal Demo Krlab')")
        for cid, code, grp, sale, boss in ((1, "KH000001", "Khách Live", "Sale A", 1), (2, "KH000002", "", "Sale B", 0),
                                           (3, "KH000003", ".VIP.|Nhóm Khách A1", "Sale A", 0), (4, "KH000004", "Nhóm Khách A1", "Sale B", 0),
                                           (5, "KH000005", "Khách Sàn", "Sale A", 0)):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,groups,is_boss,total_invoiced) VALUES(?,?,?,1,?,?,?,1)",
                        (cid, code, f"Khách {cid}", sale, grp, boss))
        con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(1,'HD1','2026-12-05T10:00:00',1,1200000,1)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(1,1,1,'SP100001','x',2,1000000)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(1,2,3,'SP100003','x',3,200000)")


def test_trang_gia_rieng(client):
    _seed()
    add_user("sale.giarieng", role="sale", sale_name="Sale B")
    text = "\n".join("\t".join(r) for r in ROWS)
    assert login(client, "sale.giarieng").post("/api/prices/import", json={"text": text}).status_code == 403
    c = login(client, "admin", "admin-test")
    r = c.post("/api/prices/import", json={"text": text}).json()
    assert (r["tiers"], r["custom"]) == (3, 2)
    d = c.get("/api/prices" + URL).json()
    tier = {x["code"]: x["tier"] for x in d["customers"]}
    assert tier == {"KH000001": "BẢNG GIÁ CHUNG", "KH000002": "BẢNG GIÁ CHUNG", "KH000003": "GIÁ VVIP, VIP",   # nhiều nhóm → bảng rẻ nhất
                    "KH000004": "GIÁ A1", "KH000005": "BẢNG GIÁ CHUNG"}
    k1 = next(x for x in d["custom"] if x["code"] == "KH000001")
    assert k1["rev"] == 1200000 and k1["rev_book"] == 1200000 and k1["boss"] and k1["n_prices"] == 3
    assert d["top"][0]["code"] == "SP100001" and d["top"][0]["boss_rev"] == 1000000
    p = {x["key"]: x for x in c.get("/api/prices/customer/KH000001" + URL).json()["rows"]}
    assert (p["SP100001"]["price"], p["SP100001"]["src"], p["SP100001"]["vip"], p["SP100001"]["base"]) == (550000, "riêng", 780000, 1680000)
    assert p["SP100001"]["avg"] == 500000 and p["SP100001"]["qty"] == 2                    # bán thực tế thấp hơn giá riêng
    assert (p["SP100002"]["price"], p["SP100002"]["src"]) == (1550000, "BẢNG GIÁ CHUNG")   # không có giá riêng → theo bảng nhóm
    assert c.post("/api/prices/map", json={"map": {"Khách Live": "GIÁ A1", "Khách Sàn": "auto"}}).status_code == 200
    p = {x["key"]: x for x in c.get("/api/prices/customer/1" + URL).json()["rows"]}         # mở theo mã số khách cũng được
    assert (p["SP100002"]["price"], p["SP100002"]["src"]) == (720000, "GIÁ A1")
    s = login(client, "sale.giarieng").get("/api/prices" + URL).json()                            # sale chỉ thấy khách của mình
    assert {x["code"] for x in s["customers"]} == {"KH000002", "KH000004"} and [x["code"] for x in s["custom"]] == ["KH000002"]
    assert client.get("/api/prices/customer/KH000001" + URL).status_code == 404


def test_sua_gia_tren_crm(client):
    """Nạp một lần; sau đó sửa trên CRM: thêm khách, sửa / bỏ giá riêng, bảng giá nền riêng, sửa bảng giá nhóm, bỏ khách."""
    _seed()
    add_user("sale.giarieng2", role="sale", sale_name="Sale B")
    text = "\n".join("\t".join(r) for r in ROWS)
    c = login(client, "admin", "admin-test")
    assert c.post("/api/prices/import", json={"text": text}).status_code == 200
    assert c.post("/api/prices/import", json={"text": text}).status_code == 409                 # chỉ nạp một lần
    assert login(client, "sale.giarieng2").post("/api/prices/customer/KH000004/prices", json={"prices": {}}).status_code == 403
    c = login(client, "admin", "admin-test")
    r = c.post("/api/prices/customer/KH000004/prices", json={"prices": {"SP100001": "600.000", "XX": 1}, "owner": "KT A"}).json()
    assert r["n"] == 1                                                                             # thêm khách mới vào danh sách
    d = c.get("/api/prices" + URL).json()
    k4 = next(x for x in d["custom"] if x["code"] == "KH000004")
    assert k4["crm"] and k4["owner"] == "KT A" and d["edited"]
    c.post("/api/prices/customer/KH000001/prices", json={"prices": {"SP100001": "", "SP100002": 1500000}})
    p = {x["key"]: x for x in c.get("/api/prices/customer/KH000001" + URL).json()["rows"]}
    assert p["SP100001"]["own"] is None and p["SP100001"]["price"] == 1680000 and p["SP100002"]["own"] == 1500000
    assert c.post("/api/prices/customer/KH000002/tier", json={"tier": "GIÁ A1"}).status_code == 200
    assert c.post("/api/prices/customer/KH000002/tier", json={"tier": "GIÁ KHÁCH LIVE TIỀM NĂNG (XIN SẾP DUYỆT)"}).status_code == 400
    d = c.get("/api/prices" + URL).json()
    k2 = next(x for x in d["customers"] if x["code"] == "KH000002")
    assert k2["tier"] == "GIÁ A1" and k2["tier_set"]
    assert [t["name"] for t in d["tiers"]] == ["BẢNG GIÁ CHUNG", "GIÁ A1", "GIÁ VVIP, VIP"]
    c.post("/api/prices/tiers", json={"tiers": {"GIÁ A1": {"SP100002": "750.000"}}})
    p = {x["key"]: x for x in c.get("/api/prices/customer/KH000002" + URL).json()["rows"]}
    assert p["SP100002"]["tier_price"] == 750000 and p["SP100001"]["own"] == 770000              # giá riêng vẫn ưu tiên
    c.post("/api/prices/customer/KH000002/tier", json={"tier": ""})
    c.post("/api/prices/customer/KH000004/remove", json={})
    d = c.get("/api/prices" + URL).json()
    assert {x["code"] for x in d["custom"]} == {"KH000001", "KH000002"}
    assert not next(x for x in d["customers"] if x["code"] == "KH000002")["tier_set"]
