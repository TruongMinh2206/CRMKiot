"""Hàng độc quyền · top khách theo từng dòng hàng (KRLAB, NGHỆ 365, DERMAXILIC…): tỷ trọng từng khách trong dòng, khách khác, tỷ trọng dòng trong tổng. Tên giả."""
from conftest import login
from app import db


def test_top_khach_theo_ma(client):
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
    d = login(client, "admin", "admin-test").get("/api/report/products/exclusive/top?from=2026-12-01&to=2026-12-31").json()
    assert [(p["code"], p["name"]) for p in d["products"]] == [("Krlab", "KRLAB"), ("Nghệ", "NGHỆ 365"), ("Dermaxilic", "DERMAXILIC")]   # gom theo dòng hàng
    assert d["products"][1]["rev"] == 4000                                # nghệ không gắn nhãn vẫn tính, hàng tặng không tính
    p = d["products"][0]
    assert p["rev"] == 8300 and p["items"] == 2 and p["customers"] == 12 and len(p["top"]) == 10
    assert p["top"][0]["code"] == "KH12" and p["top"][0]["share"] == round(1200 / 8300 * 100, 1)
    assert [c["code"] for c in p["top"]].count("KH2") == 1 and next(c for c in p["top"] if c["code"] == "KH2")["rev"] == 700  # gộp 2 mã của 1 khách
    assert round(sum(c["share"] for c in p["top"]) + p["others"]["share"]) == 100
    assert d["total"] == 14500 and d["products"][2]["share"] == round(2200 / 14500 * 100, 1)
