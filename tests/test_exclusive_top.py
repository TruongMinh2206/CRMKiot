"""Hàng độc quyền · top khách theo từng mã: tỷ trọng doanh thu từng khách trong mã, phần khách khác, tỷ trọng mã trong tổng. Tên giả."""
from conftest import login
from app import db


def test_top_khach_theo_ma(client):
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name,trade_mark) VALUES(1,'SP1','Serum Demo','ĐỘC QUYỀN MỚI'),(2,'SP2','Kem Demo','ĐỘC QUYỀN CŨ'),(3,'SP3','Hàng thường','')")
        for cid in range(1, 13):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(?,?,?,1,'Sale A')", (cid, f"KH{cid}", f"Khách {cid}"))
            con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(?,?,'2026-12-05T10:00:00',?,0,1)", (cid, f"HD{cid}", cid))
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(?,1,1,'SP1','Serum Demo',?,?)",
                        (cid, cid, cid * 100))                     # khách 12 mua nhiều nhất
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(1,2,2,'SP2','Kem Demo',1,2200)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,sub_total) VALUES(1,3,3,'SP3','Hàng thường',1,9999)")
    d = login(client, "admin", "admin-test").get("/api/report/products/exclusive/top?from=2026-12-01&to=2026-12-31").json()
    assert [p["code"] for p in d["products"]] == ["SP1", "SP2"]          # hàng thường không tính; xếp theo doanh thu
    p = d["products"][0]
    assert p["rev"] == 7800 and p["customers"] == 12 and len(p["top"]) == 10
    assert p["top"][0]["code"] == "KH12" and p["top"][0]["share"] == round(1200 / 7800 * 100, 1)
    assert p["others"]["n"] == 2 and p["others"]["rev"] == 300           # khách 1 và 2
    assert round(sum(c["share"] for c in p["top"]) + p["others"]["share"]) == 100
    assert d["total"] == 10000 and d["products"][1]["share"] == 22.0
