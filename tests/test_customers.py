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
