"""Đề xuất KPI theo số liệu: lịch sử 3 tháng (trọng số) / 6 tháng, mùa vụ năm ngoái, khách còn mua × tỉ lệ khách có mua mức chung,
giới hạn nâng theo số khách, KPI đang đặt thấp hơn đề xuất. Tên giả. Hôm nay cố định 24/12/2026, đặt chỉ tiêu tháng 01/2027 — tháng
đích từ 01/2027 nên số lịch sử cũng tính theo định nghĩa mới (doanh số = TỔNG Bảng doanh số, KH mới = mua lần đầu > 0đ, KH có mua =
có hoá đơn > 0đ)."""
from datetime import date

import pytest

from app import db, extras, reports

from conftest import add_user, login


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 24)
    monkeypatch.setattr(reports, "date", D)
    monkeypatch.setattr(extras, "date", D)


def _seed():
    add_user("sale.kx", role="sale", dept="SALE", sale_name="Sale X")
    add_user("sale.ky", role="sale", dept="SALE", sale_name="Sale Y")
    add_user("lead.kz", role="lead", dept="SALE", sale_name="Lead Z")
    add_user("sale.knew", role="sale", dept="SALE", sale_name="Sale New")
    inv = []
    with db.cursor() as con:
        def cust(cid, sale, created="2025-01-01"):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(?,?,?,1,?,?)",
                        (cid, f"KH{cid}", f"Khách {cid}", sale, created + " 09:00:00"))
        # Sale X: 25 khách còn mua trong 6 tháng nhưng mỗi tháng chỉ 5 khách mua (20%) — nhiều khách mà ít mua
        for cid in range(1, 26):
            cust(cid, "Sale X")
            for m in (("2026-09", "2026-10", "2026-11") if cid <= 5 else ("2026-07",)):
                inv.append((cid, m + "-10", 2e6 if cid <= 5 else 1e6))
        for cid, created in ((26, "2026-10-05"), (27, "2026-10-06"), (28, "2026-10-07"), (29, "2026-11-05"), (30, "2026-11-06")):
            cust(cid, "Sale X", created)                                 # khách mới tạo, chưa mua
        # Sale Y: 20 khách còn mua, mỗi tháng 10 khách mua (50%)
        for cid in range(101, 121):
            cust(cid, "Sale Y")
            for m in (("2026-09", "2026-10", "2026-11") if cid <= 110 else ("2026-07",)):
                inv.append((cid, m + "-12", 3e6 if cid <= 110 else 1e6))
        # Lead Z: 20 khách còn mua, mỗi tháng 8 khách mua (40%)
        for cid in range(201, 221):
            cust(cid, "Lead Z")
            for m in (("2026-09", "2026-10", "2026-11") if cid <= 208 else ("2026-07",)):
                inv.append((cid, m + "-15", 1e6))
        # mùa vụ: tháng 01/2026 toàn công ty 12tr, 3 tháng 09–11/2025 trung bình 10tr → hệ số 1,2
        cust(300, "Sale Y")
        inv += [(300, "2025-09-20", 10e6), (300, "2025-10-20", 10e6), (300, "2025-11-20", 10e6), (300, "2026-01-20", 12e6)]
        for n, (cid, d, v) in enumerate(inv, 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,?,?,1,?)",
                        (n, f"HD{n}", cid, d + " 10:00:00", v))
        con.execute("INSERT INTO kpi_targets(sale,ym,revenue_target,new_customers_target,buying_customers_target) VALUES('Sale X','2027-01',5e6,1,4)")


def test_de_xuat_theo_lich_su_va_so_khach(admin):
    _seed()
    d = admin.get("/api/kpi/suggest?ym=2027-01").json()
    assert d["months"] == ["2026-11", "2026-10", "2026-09"] and d["season"] == 1.2 and d["bench"] == 0.4
    R = {r["sale"]: r for r in d["rows"]}
    x = R["Sale X"]
    assert (x["warm"], x["activation"], x["arpu"], x["hist_rev"]) == (25, 0.2, 2e6, 10e6)
    # KH có mua: 5 × 1,1 = 5,5; theo số khách 25 × 40% = 10 nhưng nâng tối đa 50% → 7,5 → 8
    # KH mới (tháng 01/2027 đếm theo mua lần đầu): 5 thẻ tạo tháng 10–11 chưa mua không tính; các thẻ khác tạo trước khi CRM có
    # lịch sử hoá đơn (hoá đơn sớm nhất 20/09/2025) nên không chứng minh được là mua lần đầu → 0 (cách cũ đếm thẻ tạo: 3)
    assert x["suggest"] == {"revenue_target": 20e6, "new_customers_target": 0, "buying_customers_target": 8}
    assert round(x["rev_hist"]) == round(10e6 * 1.2 * 1.1) and round(x["rev_cust"]) == round(8 * 2e6 * 1.2)
    assert x["gap"]["revenue_target"] == -0.75 and any("thấp hơn đề xuất 75%" in s for s in x["reasons"])
    y = R["Sale Y"]                     # đang mua đều hơn mức chung: chỉ tăng theo tăng trưởng
    assert y["suggest"] == {"revenue_target": 40e6, "new_customers_target": 0, "buying_customers_target": 11}
    assert R["Lead Z"]["suggest"]["buying_customers_target"] == 9
    assert R["Sale New"]["enough"] is False and "suggest" not in R["Sale New"]


def test_doi_tang_truong_va_gioi_han(admin):
    _seed()
    x = {r["sale"]: r for r in admin.get("/api/kpi/suggest?ym=2027-01&cap=0").json()["rows"]}["Sale X"]
    assert x["suggest"]["buying_customers_target"] == 6 and x["suggest"]["revenue_target"] == 15e6   # không nâng theo số khách
    x = {r["sale"]: r for r in admin.get("/api/kpi/suggest?ym=2027-01&growth=0&cap=0").json()["rows"]}["Sale X"]
    assert x["suggest"]["buying_customers_target"] == 5 and x["suggest"]["revenue_target"] == 12e6


def test_sale_chi_thay_cua_minh_va_luu_qua_kpi(client):
    _seed()
    login(client, "sale.ky")
    d = client.get("/api/kpi/suggest?ym=2027-01").json()
    assert [r["sale"] for r in d["rows"]] == ["Sale Y"] and d["edit_sales"] == []
    r = client.post("/api/kpi", json={"rows": [{"sale": "Sale Y", "ym": "2027-01", "revenue_target": 40e6}]})
    assert r.status_code == 403                                          # sale không tự đặt chỉ tiêu (như cũ)


def test_sale_moi_lay_toc_do_thang_nay(admin):
    """Doanh số tính theo người bán trên hoá đơn: sale mới nhận khách tháng 12 nên 3 tháng 9–11 chưa có doanh số đứng tên —
    lấy tốc độ bán tháng 12 (10tr trong 24 ngày → 12,9tr cả tháng) thay vì đề xuất 0."""
    _seed()
    add_user("sale.kq", role="sale", dept="SALE", sale_name="Sale Q")
    with db.cursor() as con:
        for cid in range(401, 406):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(?,?,?,1,'Sale Q','2025-01-01 09:00:00')",
                        (cid, f"KH{cid}", f"Khách {cid}"))
        n = 9000
        for cid in range(401, 406):
            for m in ("2026-09", "2026-10", "2026-11"):
                n += 1
                con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,?,1,1e6,'Sale Y')",
                            (n, f"HD{n}", cid, m + "-05 10:00:00"))
            n += 1
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,'2026-12-10 10:00:00',1,2e6,'Sale Q')",
                        (n, f"HD{n}", cid))
    db.set_meta("report_basis", "invoice")
    r = {x["sale"]: x for x in admin.get("/api/kpi/suggest?ym=2027-01").json()["rows"]}["Sale Q"]
    assert r["enough"] and r["hist_rev"] == round(10e6 / 24 * 31)
    assert r["suggest"]["revenue_target"] == 18e6                       # 12,9tr × mùa vụ 1,2 × tăng trưởng 1,1 = 17,05tr → làm tròn lên
    assert any("tốc độ bán tháng 12/2026" in x for x in r["reasons"])
