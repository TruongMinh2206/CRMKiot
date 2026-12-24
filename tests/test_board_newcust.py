"""Bảng doanh số · Bán cho KH mới: khách mua lần đầu trong tháng nào thì MỌI hoá đơn của khách trong cả tháng đó là doanh số khách
mới — xem cả tháng, vài ngày cuối tháng hay cả quý đều tính theo tháng; khách sếp không tính. Tên giả."""
from app import db, reports, sheet_export


def _seed():
    inv = [
        (1, "2026-12-07", 2e6), (1, "2026-12-15", 3e6), (1, "2026-12-22", 4e6),   # KH1 mua lần đầu 07/12, mua tiếp trong tháng
        (2, "2026-11-28", 1e6), (2, "2026-12-03", 5e6),                           # KH2 mua lần đầu tháng 11: tháng 12 không còn là khách mới
        (3, "2026-10-10", 6e6), (3, "2026-11-05", 7e6),                           # KH3 (Sale B) mua lần đầu tháng 10
        (4, "2026-12-10", 10e6),                                                  # KH4 khách sếp: tính riêng
    ]
    with db.cursor() as con:
        for cid, sale, boss in ((1, "Sale A", 0), (2, "Sale A", 0), (3, "Sale B", 0), (4, "Sale A", 1)):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,is_boss) VALUES(?,?,?,1,?,?)",
                        (cid, f"KH{cid}", f"Khách {cid}", sale, boss))
        for n, (cid, d, v) in enumerate(inv, 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,?,1,?,?)",
                        (n, f"HD{n}", cid, d + " 10:00:00", v, "Sale B" if cid == 3 else "Sale A"))
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale A','Team 1'),('Sale B','Team 1')")


def _new(f, t, basis="customer"):
    return {r["sale"]: r["new_customer_rev"] for r in reports.sales_board(f, t, basis)["rows"]}


def test_ban_cho_khach_moi_tinh_ca_thang(client):
    _seed()
    for basis in ("customer", "invoice"):
        assert _new("2026-12-01", "2026-12-24", basis)["Sale A"] == 9e6            # cả 3 đơn của KH1; không KH2, không khách sếp
        assert _new("2026-12-21", "2026-12-24", basis)["Sale A"] == 4e6            # xem vài ngày cuối tháng: đơn 22/12 vẫn là khách mới
    q = _new("2026-10-01", "2026-12-24")                                           # cả quý: mỗi đơn xét theo tháng của nó
    assert (q["Sale A"], q["Sale B"]) == (10e6, 6e6)                               # KH2 tính đơn 28/11; KH3 chỉ đơn tháng 10


def test_sheet_ke_toan_theo_tuan(client):
    _seed()
    d = sheet_export.collect("2026-12-01", "2026-12-24", "invoice")
    weeks = d["cat_week"].get("Sale A", {}).get("new_customer", {})
    assert sum(weeks.values()) == 9e6 and max(weeks.values()) <= 4e6               # từng tuần có đơn của KH1, cộng lại đủ cả tháng
