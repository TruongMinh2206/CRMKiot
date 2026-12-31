"""Trang Doanh số KH: số khách tổng / có mua trong 1 năm / có mua kỳ này."""
from datetime import timedelta

from app import db
from conftest import TODAY            # hôm nay của đồng hồ giả (work.today)


def test_dem_khach_doanh_so_kh(admin):
    today = TODAY.date()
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
    today = TODAY.date().isoformat()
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
    today = TODAY.date().isoformat()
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


def test_khach_theo_sale_co_team_va_khach_mua_60_ngay(admin):
    """Khách theo sale: mỗi sale kèm team (Xếp team) và số khách có mua 60 ngày gần nhất (ẩn người không còn khách mua)."""
    today = TODAY.date()
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale A','Team 1')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách 1',1,'Sale A')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(2,'KH2','Khách 2',1,'Sale B')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(1,'HD1',1,?,1,100)", (str(today - timedelta(days=10)) + " 10:00:00",))
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(2,'HD2',2,?,1,100)", (str(today - timedelta(days=200)) + " 10:00:00",))
    rows = {r["sale"]: r for r in admin.get(f"/api/report/sales?from={today}&to={today}").json()}
    assert (rows["Sale A"]["team"], rows["Sale A"]["buyers_60d"]) == ("Team 1", 1)
    assert (rows["Sale B"]["team"], rows["Sale B"]["buyers_60d"]) == ("", 0)
    hot = admin.get("/api/report/sales/hot?sale=Sale A").json()
    assert [c["code"] for c in hot] == ["KH1"] and admin.get("/api/report/sales/hot?sale=Sale B").json() == []


def test_doanh_so_theo_nguoi_ban_tren_hoa_don(admin):
    """Cài đặt 'theo người bán trên hoá đơn': đơn của khách sale A do người khác lên thì doanh số tính cho người bán;
    quy tắc riêng (seller_rules) chuyển đơn của một người bán cụ thể khi vẫn tính theo khách."""
    today = TODAY.date()
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách 1',1,'Sale A')")
        for iid, by, amt in ((1, 'Sale A', 100), (2, 'Kế toán 1', 900)):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,1,?,1,?,?)",
                        (iid, f"HD{iid}", str(today) + " 10:00:00", amt, by))
    q = f"/api/report/sales?from={today}&to={today}"
    rev = lambda: {r["sale"]: r["revenue"] for r in admin.get(q).json()}
    assert rev() == {"Sale A": 1000}
    assert admin.post("/api/teams", json={"basis": "invoice"}).status_code == 200
    assert rev() == {"Sale A": 100, "Kế toán 1": 900}
    admin.post("/api/teams", json={"basis": "customer", "seller_rules": [{"seller": "Kế toán 1", "sales": ["Sale A"]}]})
    assert rev() == {"Sale A": 100, "Kế toán 1": 900}
    admin.post("/api/teams", json={"seller_rules": []})
    assert rev() == {"Sale A": 1000}
