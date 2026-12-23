"""Biến động KH (bản chi tiết): mua lần đầu / quay lại đều / tái kích hoạt / ngừng mua, tỷ lệ rời bỏ, giữ chân, theo tháng / quý,
lọc team · khách sếp · tỉnh · nhóm KiotViet, giữ chân theo tháng mua đầu, danh sách khách. Tên giả. Hôm nay cố định 23/12/2026."""
from datetime import date

import pytest

from app import config, db, reports

from conftest import add_user, login


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 23)
    monkeypatch.setattr(reports, "date", D)
    monkeypatch.setattr(config, "CHURN_DAYS", 90)


CUST = (  # id, sale, tạo ngày, khách sếp, khu vực, nhóm KiotViet
    (1, "Sale A", "2026-01-05", 0, "Hà Nội - Cầu Giấy", "VIP"),
    (2, "Sale A", "2026-02-01", 0, "TP Hồ Chí Minh - Quận 1", "Đại lý"),
    (3, "Sale B", "2025-06-01", 1, "Hà Nội - Ba Đình", ""),
    (4, "Sale B", "2026-11-20", 0, "", ""),
    (5, "Sale B", "2026-12-01", 0, "", ""),
)
INV = [(1, f"2026-{m:02d}-10", 1e6) for m in range(1, 13)] + [          # KH1 mua đều mỗi tháng
    (2, "2026-02-15", 2e6), (2, "2026-08-20", 3e6),                      # KH2: tái kích hoạt tháng 8, ngừng mua tháng 11
    (3, "2025-07-01", 5e6), (3, "2026-03-01", 4e6),                      # KH3 (khách sếp): tái kích hoạt tháng 3, ngừng mua tháng 5
    (5, "2026-12-05", 1e6),                                              # KH5: mua lần đầu tháng 12; KH4 chưa mua
]


def _seed():
    with db.cursor() as con:
        for cid, sale, created, boss, loc, grp in CUST:
            con.execute("""INSERT INTO customers(id,code,name,is_active,sale_name,created_date,is_boss,location_name,groups)
                           VALUES(?,?,?,1,?,?,?,?,?)""", (cid, f"KH{cid}", f"Khách {cid}", sale, created + " 09:00:00", boss, loc, grp))
        for n, (cid, d, v) in enumerate(INV, 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,?,?,1,?)",
                        (n, f"HD{n}", cid, d + " 10:00:00", v))
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale A','Team 1'),('Sale B','Team 2')")


def test_dong_khach_theo_thang(admin):
    _seed()
    d = admin.get("/api/report/trend/flow?fm=2026-09&tm=2026-12").json()
    P = {p["key"]: p for p in d["periods"]}
    assert list(P) == ["2026-09", "2026-10", "2026-11", "2026-12"] and P["2026-12"]["partial"] is True
    s = P["2026-09"]
    assert (s["active"], s["first"], s["regular"], s["reactivated"], s["lost"], s["alive"]) == (1, 0, 1, 0, 0, 2)
    assert s["retention"] == 0.5                                         # tháng 8 có KH1, KH2 mua; tháng 9 còn KH1
    n = P["2026-11"]
    assert (n["lost"], n["alive"], n["churn_rate"], n["created"]) == (1, 2, 0.5, 1)   # KH2 hết hạn 90 ngày trong tháng 11
    c = P["2026-12"]
    assert (c["active"], c["first"], c["regular"], c["created"], c["revenue"], c["rev_first"]) == (2, 1, 1, 1, 2e6, 1e6)
    R = d["range"]
    assert (R["active"], R["first"], R["lost"], R["created"], R["alive"], R["churn_rate"], R["retention"]) == (2, 1, 1, 2, 2, 0.5, 0.5)
    by = {g["sale"]: g for g in d["by_sale"]}
    a, b = by["Sale A"], by["Sale B"]
    assert (a["active"], a["lost"], a["revenue"], a["retention"], a["team"]) == (1, 1, 4e6, 0.5, "Team 1")
    assert (b["active"], b["first"], b["created"], b["revenue"]) == (1, 1, 2, 1e6)


def test_tai_kich_hoat_va_theo_quy(admin):
    _seed()
    m = admin.get("/api/report/trend/flow?fm=2026-03&tm=2026-03").json()["periods"][0]
    assert (m["active"], m["reactivated"], m["regular"], m["rev_reactivated"]) == (2, 1, 1, 4e6)   # KH3 quay lại sau 8 tháng
    q = {p["key"]: p for p in admin.get("/api/report/trend/flow?fm=2026-07&tm=2026-12&gran=quarter").json()["periods"]}
    assert list(q) == ["2026-Q3", "2026-Q4"]
    assert (q["2026-Q3"]["active"], q["2026-Q3"]["reactivated"]) == (2, 1)
    assert (q["2026-Q4"]["active"], q["2026-Q4"]["lost"], q["2026-Q4"]["first"]) == (2, 1, 1)


def test_bo_loc(admin):
    _seed()
    g = lambda q: admin.get(f"/api/report/trend/flow?fm=2026-03&tm=2026-03&{q}").json()      # noqa: E731
    assert g("boss=boss")["customers"] == 1 and g("boss=boss")["periods"][0]["reactivated"] == 1
    assert g("boss=sale")["customers"] == 4
    assert g("prov=TP Hồ Chí Minh")["customers"] == 1
    assert g("cg=VIP")["customers"] == 1
    assert g("team=Team 2")["customers"] == 3
    o = g("")["options"]
    assert o["provinces"][0] == "Hà Nội" and set(o["groups"]) == {"VIP", "Đại lý"} and {"Team 1", "Team 2"} <= set(o["teams"])


def test_giu_chan_theo_thang_mua_dau(admin):
    _seed()
    co = {c["cohort"]: c for c in admin.get("/api/report/trend/flow?fm=2026-01&tm=2026-12").json()["cohorts"]}
    assert co["2026-01"]["size"] == 1 and co["2026-01"]["pct"] == [1.0] * 12          # KH1 tháng nào cũng mua
    assert co["2026-02"]["pct"][:7] == [1.0, 0, 0, 0, 0, 0, 1.0]                      # KH2 quay lại tháng 8
    assert co["2026-12"]["pct"] == [1.0] and co["2026-05"]["size"] == 0


def test_danh_sach_khach_va_xuat_excel(admin):
    _seed()
    L = admin.get("/api/report/trend/flow/list?kind=lost&start=2026-11-01&end=2026-11-30").json()
    assert [r["code"] for r in L] == ["KH2"] and L[0]["days_since_last"] == 125
    L = admin.get("/api/report/trend/flow/list?kind=reactivated&start=2026-03-01&end=2026-03-31").json()
    assert [(r["code"], r["revenue"]) for r in L] == [("KH3", 4e6)]
    assert admin.get("/api/report/trend/flow/list?kind=active&start=2026-12-01&end=2026-12-23&by=Sale A").json()[0]["code"] == "KH1"
    assert admin.get("/api/report/trend/flow/list?kind=xx&start=2026-12-01&end=2026-12-23").status_code == 400
    r = admin.get("/api/export/trend?fm=2026-09&tm=2026-12")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    r = admin.get("/api/export/trend_flow_list?kind=lost&start=2026-11-01&end=2026-11-30")
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_sale_chi_thay_khach_cua_minh(client):
    _seed()
    add_user("sale.tf.b", role="sale", dept="SALE", sale_name="Sale B")
    login(client, "sale.tf.b")
    d = client.get("/api/report/trend/flow?fm=2026-01&tm=2026-12&sale=Sale A").json()
    assert d["customers"] == 3 and {g["sale"] for g in d["by_sale"]} == {"Sale B"}
