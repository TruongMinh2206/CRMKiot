"""Hàng độc quyền · top khách theo từng dòng hàng (KRLAB, NGHỆ 365, DERMAXILIC…): tỷ trọng từng khách trong dòng, khách khác, tỷ trọng dòng trong tổng. Tên giả."""
from conftest import login
from app import db


def _seed():
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name,trade_mark) VALUES(1,'SP1','Serum Retinal Krlab','ĐỘC QUYỀN MỚI'),(2,'SP2','Kem Dưỡng Dermaxilic','ĐỘC QUYỀN CŨ'),(3,'SP3','Hàng thường',''),(4,'SP4','Set Mặt Nạ Krlab','ĐỘC QUYỀN MỚI'),(5,'SP5','TPCN Tinh Nghệ Today Curcumin 365',''),(6,'SP6','Túi Cross (Hàng Tặng Thạch Nghệ)','ĐỘC QUYỀN MỚI')")
        for cid in range(1, 13):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(?,?,?,1,'Sale A')", (cid, f"KH{cid}", f"Khách {cid}"))
            con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(?,?,'2026-12-05T10:00:00',?,0,1)", (cid, f"HD{cid}", cid))
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(?,1,1,'SP1','Serum Demo',?,?)",
                        (cid, cid, cid * 100))                     # khách 12 mua nhiều nhất
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(2,4,4,'SP4','Set Mặt Nạ Krlab',1,500)")   # cùng dòng KRLAB
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(1,2,2,'SP2','Kem Dưỡng Dermaxilic',1,2200)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(1,3,3,'SP3','Hàng thường',1,9999)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(3,5,5,'SP5','TPCN Tinh Nghệ Today Curcumin 365',2,4000)")  # không gắn nhãn ĐQ nhưng là nghệ
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(3,6,6,'SP6','Túi Cross (Hàng Tặng Thạch Nghệ)',1,777)")  # hàng tặng: không tính


def test_top_khach_theo_ma(client):
    _seed()
    d = login(client, "admin", "admin-test").get("/api/report/products/exclusive/top?from=2026-12-01&to=2026-12-31").json()
    assert [(p["code"], p["name"]) for p in d["products"]][1:] == [("Krlab", "KRLAB"), ("Nghệ", "NGHỆ 365"), ("Dermaxilic", "DERMAXILIC")]   # gom theo dòng hàng
    al = d["products"][0]
    assert al["code"] == "__all__" and al["rev"] == 14500 and al["share"] == 100
    assert al["top"][0]["code"] == "KH3" and al["top"][0]["rev"] == 300 + 4000               # khách 3: Krlab + Nghệ
    k1 = next(c for c in d["customers"] if c["code"] == "KH1")
    assert k1["by"] == {"Krlab": 100, "Dermaxilic": 2200} and k1["rev"] == 2300                # khách × thương hiệu
    assert d["brands"] == ["Krlab", "Nghệ", "Dermaxilic"] and d["customers_n"] == 12
    d["products"] = d["products"][1:]
    assert d["products"][1]["rev"] == 4000                                # nghệ không gắn nhãn vẫn tính, hàng tặng không tính
    p = d["products"][0]
    assert p["rev"] == 8300 and p["items"] == 2 and p["customers"] == 12 and len(p["top"]) == 10
    assert p["top"][0]["code"] == "KH12" and p["top"][0]["share"] == round(1200 / 8300 * 100, 1)
    assert [c["code"] for c in p["top"]].count("KH2") == 1 and next(c for c in p["top"] if c["code"] == "KH2")["rev"] == 700  # gộp 2 mã của 1 khách
    assert round(sum(c["share"] for c in p["top"]) + p["others"]["share"]) == 100
    assert d["total"] == 14500 and d["products"][2]["share"] == round(2200 / 14500 * 100, 1)


def test_trang_top10_quyen(client):
    """Trang Top 10 khách tách khỏi Tổng quan: vai trò xem Tổng quan / Hàng nhanh chậm được cấp trang, API mở cho cả hai trang."""
    from app import main_auth
    from conftest import add_user
    assert main_auth.pages_for("/api/report/products/exclusive/top") == {"top10", "products"}
    assert main_auth.pages_for("/api/report/products/exclusive") == {"products"}
    with db.cursor() as con:
        pages = {r["code"]: r["pages"] for r in con.execute("SELECT code, pages FROM roles")}
    assert "top10" in pages["sale"] and "top10" in pages["kho"] and "top10" not in pages["mkt"]
    with db.cursor() as con:                     # vai trò chỉ có trang Top 10: xem được top khách, không xem được hàng nhanh / chậm
        con.execute("UPDATE roles SET pages='[\"top10\"]' WHERE code='hcns'")
    add_user("nv.top", role="hcns")
    c = login(client, "nv.top")
    assert c.get("/api/report/products/exclusive/top?from=2026-12-01&to=2026-12-31").status_code == 200
    assert c.get("/api/report/products?from=2026-12-01&to=2026-12-31").status_code == 403


def test_top10_khong_co_hang(client):
    d = login(client, "admin", "admin-test").get("/api/report/products/exclusive/top?from=2026-12-01&to=2026-12-31").json()
    assert d["products"] == [] and d["customers"] == [] and d["total"] == 0


def test_thiet_lap_thuong_hieu(client):
    """Nhóm ĐQ mới / cũ mặc định theo nhãn KiotViet của đa số mã; quản lý dữ liệu đổi nhóm, ẩn thương hiệu; lọc theo nhóm."""
    from conftest import add_user
    _seed()
    c = login(client, "admin", "admin-test")
    url = "/api/report/products/exclusive/top?from=2026-12-01&to=2026-12-31"
    d = c.get(url).json()
    g = {x["code"]: x for x in d["brand_cfg"]}
    assert g["Krlab"]["group"] == "excl_new" and g["Dermaxilic"]["group"] == "excl_old"
    assert g["Nghệ"]["group"] == "excl_old" and not g["Nghệ"]["fixed"]          # không mã nào gắn nhãn (hàng tặng không tính) → mặc định cũ
    assert len({x["ci"] for x in d["brand_cfg"]}) == len(d["brand_cfg"])          # mỗi thương hiệu một màu riêng
    n = c.get(url + "&grp=excl_new").json()
    assert [p["code"] for p in n["products"]] == ["__all__", "Krlab"] and n["products"][0]["name"] == "TỔNG ĐỘC QUYỀN MỚI"
    assert n["total"] == 8300 and n["grp"] == "excl_new"
    add_user("sale.top", role="sale", sale_name="Sale A")
    assert login(client, "sale.top").post("/api/report/products/exclusive/top/brands", json={"brands": {}}).status_code == 403
    c = login(client, "admin", "admin-test")
    r = c.post("/api/report/products/exclusive/top/brands", json={"brands": {"Nghệ": {"group": "excl_new"}, "Dermaxilic": {"hide": True},
                                                                              "Lạ": {"group": "excl_new"}}})
    assert r.json()["cfg"] == {"Nghệ": {"group": "excl_new"}, "Dermaxilic": {"hide": True}}
    d = c.get(url).json()
    assert [p["code"] for p in d["products"]] == ["__all__", "Krlab", "Nghệ"] and d["total"] == 8300 + 4000   # Dermaxilic bị ẩn
    assert all("Dermaxilic" not in k["by"] for k in d["customers"])
    g = {x["code"]: x for x in d["brand_cfg"]}
    assert g["Dermaxilic"]["hide"] and g["Nghệ"]["group"] == "excl_new" and g["Nghệ"]["fixed"]
    assert [p["code"] for p in c.get(url + "&grp=excl_old").json()["products"]] == []        # nhóm cũ chỉ còn Dermaxilic (đang ẩn)
