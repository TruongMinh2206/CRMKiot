"""Trang Doanh số KH: số khách tổng / có mua trong 1 năm / có mua kỳ này."""
from datetime import date, timedelta

from app import db


def test_dem_khach_doanh_so_kh(admin):
    today = date.today()
    old = (today - timedelta(days=400)).isoformat()
    recent = (today - timedelta(days=100)).isoformat()
    with db.cursor() as con:
        for i in range(1, 6):          # 5 khách đang mở + 1 khách đã khoá
            con.execute("INSERT INTO customers(id,code,name,is_active) VALUES(?,?,?,1)", (i, f"KH{i}", f"Khách {i}"))
        con.execute("INSERT INTO customers(id,code,name,is_active) VALUES(9,'KH9','Khách khoá',0)")
        for n, (cid, d) in enumerate([(1, today), (2, today), (2, today), (3, recent), (4, old)], 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,?,?,1,1000)",
                        (n, f"HD{n}", cid, str(d)[:10] + " 10:00:00"))
    q = f"from={today.isoformat()}&to={today.isoformat()}"
    assert admin.get(f"/api/report/customers/total?{q}").json() == {"total": 5, "listed": 3, "buyers": 2}
    assert len(admin.get(f"/api/report/customers?{q}").json()) == 3


def test_doanh_so_khach_theo_nhom_hang(admin):
    """Doanh số từng khách chia theo nhóm hàng (theo nhãn hiệu); chiết khấu cả hoá đơn chia theo tỷ lệ cho khớp cột Doanh số."""
    today = date.today().isoformat()
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active) VALUES(1,'KH1','Khách 1',1)")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,net_total) VALUES(1,'HD1',1,?,1,100,90)", (today + " 10:00:00",))
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total,trade_mark) VALUES(1,1,'Kem A',1,60,'ĐỘC QUYỀN MỚI')")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total,trade_mark) VALUES(1,2,'Kem B',1,40,'')")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total,trade_mark) VALUES(1,3,'Quà',1,0,'HÀNG TỒN LÂU')")
    r = admin.get(f"/api/report/customers?from={today}&to={today}").json()[0]
    assert r["revenue"] == 90 and r["cats"] == [36, 54, 0, 0]
    assert "cats_prev" not in r


def test_ty_trong_nhom_hang_o_cac_bao_cao(admin):
    """Khách theo sale, Tổng quan, Biến động KH trả thêm tỷ trọng 4 nhóm hàng để rê chuột xem doanh số từng nhóm."""
    today = date.today().isoformat()
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách 1',1,'Sale A')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(1,'HD1',1,?,1,100)", (today + " 10:00:00",))
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total,trade_mark) VALUES(1,1,'Kem A',1,70,'ĐỘC QUYỀN CŨ')")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total,trade_mark) VALUES(1,2,'Kem B',1,30,'')")
    q = f"from={today}&to={today}"
    sale = next(r for r in admin.get(f"/api/report/sales?{q}").json() if r["sale"] == "Sale A")
    assert sale["cats"] == [30, 0, 70, 0]
    assert admin.get(f"/api/overview?{q}").json()["summary"]["cats"] == [30, 0, 70, 0]
    trend = admin.get("/api/report/trend?months=2").json()
    assert next(r for r in trend if r["ym"] == today[:7])["cats"] == [30, 0, 70, 0]
