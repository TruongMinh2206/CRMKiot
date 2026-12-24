"""Khách nghỉ quá 6 tháng, giao cho sale mới và sale đó bán được → tính là KHÁCH MỚI của sale đó (Biến động KH +1, Bảng doanh số:
cả tháng bán lại là doanh số khách mới). Cùng người bán quay lại, hoặc nghỉ chưa tới 6 tháng → không tính. Tên giả."""
from datetime import date

import pytest

from app import config, db, reports


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 23)
    monkeypatch.setattr(reports, "date", D)
    monkeypatch.setattr(config, "CHURN_DAYS", 90)


INV = (  # khách, ngày, người bán, tiền
    (7, "2026-01-10", "NV Cũ", 1e6), (7, "2026-09-01", "Sale B", 2e6), (7, "2026-09-20", "Sale B", 3e6),   # nghỉ 234 ngày, sale mới bán
    (8, "2026-01-10", "Sale B", 1e6), (8, "2026-09-05", "Sale B", 4e6),                                    # nghỉ lâu nhưng cùng sale
    (9, "2026-05-01", "NV Cũ", 1e6), (9, "2026-09-10", "Sale B", 6e6),                                     # sale mới nhưng mới nghỉ 132 ngày
    (10, "2025-03-01", "NV Cũ", 2e6), (10, "2025-06-15", "Sale B", 1e6), (10, "2026-12-05", "Sale B", 8e6),  # cùng sale quay lại sau 18 tháng
    (11, "2026-02-01", "NV Cũ", 1e6), (11, "2026-12-08", "Sale B", 9e6),                                   # mua đầu năm, tháng 12 sale mới bán lại
)


def _seed():
    with db.cursor() as con:
        for cid in (7, 8, 9, 10, 11):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(?,?,?,1,'Sale B')", (cid, f"KH{cid}", f"Khách {cid}"))
        for n, (cid, d, who, v) in enumerate(INV, 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,?,1,?,?)",
                        (n, f"HD{n}", cid, d + " 10:00:00", v, who))
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale B','Team 1')")


def test_bien_dong_khach_tinh_khach_moi(admin):
    _seed()
    p = admin.get("/api/report/trend/flow?fm=2026-09&tm=2026-09").json()["periods"][0]
    assert (p["new"], p["first"], p["newh"], p["reactivated"], p["returning"]) == (1, 0, 1, 2, 2)
    assert (p["rev_newh"], p["rev_new"], p["active"]) == (5e6, 5e6, 3)
    L = admin.get("/api/report/trend/flow/list?kind=new&start=2026-09-01&end=2026-09-30").json()
    assert [r["code"] for r in L] == ["KH7"]
    g = {x["sale"]: x for x in admin.get("/api/report/trend/flow?fm=2026-09&tm=2026-09").json()["by_sale"]}["Sale B"]
    assert (g["new"], g["newh"]) == (1, 1)


def test_bang_doanh_so_ca_thang_ban_lai(client):
    _seed()
    for basis in ("customer", "invoice"):
        new = {r["sale"]: r["new_customer_rev"] for r in reports.sales_board("2026-09-01", "2026-09-30", basis)["rows"]}
        assert new.get("Sale B") == 5e6                                  # cả 2 đơn tháng 9 của KH7; KH8, KH9 không tính
        assert {r["sale"]: r["new_customer_rev"] for r in reports.sales_board("2026-09-15", "2026-09-30", basis)["rows"]}["Sale B"] == 3e6


def test_ca_nam_dem_dung(admin):
    """Xem cả năm: KH11 mua lần đầu tháng 2 rồi tháng 12 sale mới bán lại — tính 1 khách mới (mua lần đầu), doanh số khách mới gồm
    tháng 2 và tháng 12; KH10 cùng sale quay lại sau 18 tháng → tái kích hoạt, không phải khách mới."""
    _seed()
    R = admin.get("/api/report/trend/flow?fm=2026-01&tm=2026-12").json()["range"]
    assert (R["first"], R["newh"], R["new"]) == (4, 0, 4)                 # KH7, KH8, KH9, KH11 đều mua lần đầu trong năm 2026
    D = {p["key"]: p for p in admin.get("/api/report/trend/flow?fm=2026-12&tm=2026-12").json()["periods"]}["2026-12"]
    assert (D["newh"], D["reactivated"], D["rev_newh"]) == (1, 1, 9e6)   # tháng 12: KH11 giao lại, KH10 tái kích hoạt
