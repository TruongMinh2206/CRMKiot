"""KPI sale từ 01/2027 (kpi_close.DEF_FROM): Doanh số = cột TỔNG Bảng doanh số theo cách tính đang chọn; KH mới = khách mua lần
đầu (hoá đơn > 0đ đầu tiên trong lịch sử CRM, không tính khách sếp, thẻ tạo trước khi CRM có lịch sử hoá đơn không tính); KH có mua =
khách có hoá đơn > 0đ trong tháng — tính cho người được tính doanh số. Tháng 12/2026 trở về trước giữ cách cũ (customers_by_sale).
Chép chỉ tiêu qua mốc có cảnh báo; tháng đã chốt đọc bản chốt. Tên giả. "Hôm nay" 03/02/2027."""
import json
from datetime import date, datetime

import pytest

from app import db, extras, reports

from conftest import add_user, login

FEB3 = datetime(2027, 2, 3, 10, 0)


def _seed():
    add_user("lead.da", role="lead", dept="SALE", sale_name="Leader A", display_name="Leader A")
    add_user("sale.db", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("sale.dc", role="sale", dept="SALE", sale_name="Sale C", display_name="Sale C")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader A','Nam',1),('Sale B','Nam',1),('Sale C','Nam',1)")

        def cust(cid, sale, created, boss=0, active=1):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date,is_boss) VALUES(?,?,?,?,?,?,?)",
                        (cid, f"KH{cid}", f"Khách {cid}", active, sale, created + " 09:00:00", boss))
        cust(1, "Sale B", "2025-07-01")             # khách quen
        cust(2, "Sale B", "2026-12-20")             # thẻ tạo 20/12, mua lần đầu 12/01
        cust(3, "Sale B", "2026-12-01")             # quà 0đ 18/12, mua có tiền lần đầu 15/01
        cust(4, "Sale B", "2027-01-10")             # chỉ có hoá đơn quà 0đ
        cust(5, "Sale B", "2027-01-18")             # thẻ tạo trong tháng, chưa mua
        cust(7, "Sale B", "2023-05-01")             # thẻ tạo trước khi CRM có lịch sử hoá đơn, mua lại 20/01
        cust(8, "Sale B", "2025-07-01")             # khách của Sale B, Sale C lên đơn
        cust(9, "Sale C", "2025-07-01", active=0)   # thẻ đã khoá
        cust(10, "Sale B", "2025-07-01", boss=1)    # khách sếp, Sale B phụ trách
        cust(11, "Kế toán bán hàng", "2025-07-01")  # khách của tên dùng chung
        cust(12, "Leader A", "2025-07-01")          # khách của Leader A, Sale C lên đơn (quy tắc người bán)
        cust(13, "Sale C", "2026-10-01")            # khách mới của Sale C mua lần đầu 06/01, Kế toán bán hàng lên đơn
        cust(99, "Sale C", "2025-06-01")            # hoá đơn sớm nhất: CRM có lịch sử từ 01/06/2025
        inv = [(99, "2025-06-01", 1e6, "Sale C"), (9, "2025-08-01", 1e6, "Sale C"), (11, "2025-08-02", 1e6, "Sale C"),
               (12, "2025-08-03", 1e6, "Leader A"),                                             # khách quen, đã mua từ 2025
               (1, "2025-08-10", 2e6, "Sale B"), (1, "2026-12-05", 3e6, "Sale B"), (1, "2027-01-04", 10e6, "Sale B"),
               (3, "2026-12-18", 0, "Sale B"), (3, "2027-01-15", 3e6, "Sale B"),
               (2, "2027-01-12", 4e6, "Sale B"), (4, "2027-01-11", 0, "Sale B"), (7, "2027-01-20", 5e6, "Sale B"),
               (8, "2025-09-01", 1e6, "Sale B"), (8, "2027-01-14", 7e6, "Sale C"), (9, "2027-01-08", 1.5e6, "Sale C"),
               (10, "2027-01-05", 20e6, "Kế toán bán hàng"), (11, "2027-01-09", 2e6, "Sale C"), (12, "2027-01-21", 4e6, "Sale C"),
               (13, "2027-01-06", 6e6, "Kế toán bán hàng"),
               (None, "2027-01-07", 2e6, "Sale B"), (None, "2027-01-16", 1.5e6, "Kế toán bán hàng")]   # khách lẻ
        for n, (cid, d, v, by) in enumerate(inv, 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,?,1,?,?)",
                        (n, f"HD{n}", cid, d + " 10:00:00", v, by))
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(90,'HD90',1,'2027-01-22 10:00:00',2,9e6,'Sale B')")  # đã huỷ
        boss_inv = next(n for n, x in enumerate(inv, 1) if x[0] == 10)
        con.execute("INSERT INTO returns(id,code,return_date,invoice_id,customer_id,total) VALUES(1,'TH1','2027-01-26 10:00:00',?,10,4e6)", (boss_inv,))
        con.execute("INSERT INTO returns(id,code,return_date,invoice_id,customer_id,total) VALUES(2,'TH2','2027-01-27 10:00:00',NULL,1,2e6)")
    db.set_meta("seller_rules", json.dumps([{"seller": "Sale C", "sales": ["Leader A"]}]))


def _kpi(ym="2027-01"):
    return {r["sale"]: r for r in extras.kpi_report(ym)["rows"]}


@pytest.mark.parametrize("basis", ["customer", "accounting", "invoice"])
def test_doanh_so_bang_cot_tong_bang_doanh_so(client, clock, basis):
    clock.set(FEB3)
    _seed()
    db.set_meta("report_basis", basis)
    board = {r["sale"]: r["total"] for r in reports.sales_board("2027-01-01", "2027-01-31", basis)["rows"]}
    act = reports.kpi_actuals("2027-01-01", "2027-01-31", basis)
    assert {s: a["revenue"] for s, a in act.items() if a["revenue"] or s in board} == {s: v for s, v in board.items() if v or s in act}
    d = extras.kpi_report("2027-01")
    assert (d["def"], d["def_from"], d["basis"]) == ("v2", "2027-01", basis)
    for r in d["rows"]:
        assert r["revenue"] == board.get(r["sale"], 0), r["sale"]
    assert {u["sale"]: u["revenue"] for u in d["unassigned"]} == {s: v for s, v in board.items() if v and s not in {"Leader A", "Sale B", "Sale C"}}


def test_dinh_nghia_moi_theo_nguoi_ban(client, clock):
    """Như kế toán: khách sale tính cho người bán trên hoá đơn, khách sếp cho sale phụ trách (trừ hàng trả khách sếp)."""
    clock.set(FEB3)
    _seed()
    db.set_meta("report_basis", "accounting")
    k = _kpi()
    b, c, a = k["Sale B"], k["Sale C"], k["Leader A"]
    # Sale B: KH1 10tr + KH3 3tr + KH2 4tr + KH7 5tr + khách lẻ 2tr (hàng trả khách sale không trừ) + khách sếp 20 − 4tr;
    # số hoá đơn như Bảng doanh số: 6 hoá đơn khách sale (cả quà 0đ) + 1 khách sếp, không tính hoá đơn đã huỷ
    assert b["revenue"] == 40e6 and b["invoices"] == 7
    # KH có mua: KH1, KH2, KH3, KH7 và khách sếp KH10 — không tính KH4 (chỉ quà 0đ), KH8 (Sale C lên đơn), khách lẻ
    assert b["buying_customers"] == 5
    # KH mới: KH2 (thẻ tạo tháng 12, mua lần đầu 12/01) và KH3 (quà 0đ tháng 12 không chặn) — không tính KH4, KH5 (chưa mua có
    # tiền), KH7 (thẻ tạo trước khi CRM có lịch sử hoá đơn), KH10 (khách sếp)
    assert b["new_customers"] == 2
    # Sale C: KH8 7tr + thẻ khoá KH9 1,5tr + KH11 2tr + KH12 4tr; KH mới 0 (KH13 do Kế toán bán hàng lên đơn)
    assert (c["revenue"], c["buying_customers"], c["new_customers"]) == (14.5e6, 4, 0)
    assert (a["revenue"], a["buying_customers"]) == (0, 0)
    d = extras.kpi_report("2027-01")
    assert d["unassigned"] == [{"sale": "Kế toán bán hàng", "revenue": 7.5e6}]     # KH13 6tr + khách lẻ 1,5tr
    with db.cursor() as con:                                                       # đổi sale phụ trách sau tháng: số tháng 1 giữ nguyên
        con.execute("UPDATE customers SET sale_manual='Sale C' WHERE id IN (1,2,3,7)")
    assert {k: _kpi()["Sale B"][k] for k in ("revenue", "buying_customers", "new_customers")} == \
           {"revenue": 40e6, "buying_customers": 5, "new_customers": 2}


def test_dinh_nghia_moi_theo_sale_phu_trach(client, clock):
    """Chưa chọn cách tính (mặc định theo sale phụ trách khách, như Bảng doanh số): tên dùng chung và quy tắc người bán vẫn áp."""
    clock.set(FEB3)
    _seed()
    k = _kpi()
    b, c, a = k["Sale B"], k["Sale C"], k["Leader A"]
    # Sale B: KH1 10 + KH3 3 + KH2 4 + KH7 5 + KH8 7 (khách của B dù Sale C lên đơn) + khách sếp 16
    assert (b["revenue"], b["buying_customers"], b["new_customers"]) == (45e6, 6, 2)
    # Sale C: thẻ khoá KH9 1,5 + KH11 2 (khách tên dùng chung → người bán) + KH12 4 (quy tắc người bán Sale C) + KH13 6 (khách
    # của Sale C dù Kế toán bán hàng lên đơn — KH mới của Sale C)
    assert (c["revenue"], c["buying_customers"], c["new_customers"]) == (13.5e6, 4, 1) and a["revenue"] == 0
    d = extras.kpi_report("2027-01")
    assert d["basis"] == "customer" and d["unassigned"] == [{"sale": "(Chưa gán)", "revenue": 3.5e6}]     # khách lẻ


def test_thang_12_giu_cach_cu(client, clock):
    clock.set(FEB3)
    _seed()
    db.set_meta("report_basis", "accounting")
    d = extras.kpi_report("2026-12")
    old = {r["sale"]: r for r in reports.customers_by_sale("2026-12-01", "2026-12-31")}
    assert d["def"] == "v1" and d["basis"] == "customer"           # cách cũ: "như kế toán" tính như theo sale phụ trách
    for r in d["rows"]:
        o = old.get(r["sale"], {})
        for f in ("revenue", "new_customers", "buying_customers", "invoices"):
            assert r[f] == o.get(f, 0), (r["sale"], f)
    b = {r["sale"]: r for r in d["rows"]}["Sale B"]
    # cách cũ: KH mới = thẻ tạo trong tháng (KH2, KH3); KH có mua tính cả hoá đơn 0đ (KH3 chỉ có quà 0đ tháng 12)
    assert (b["revenue"], b["new_customers"], b["buying_customers"]) == (3e6, 2, 2)


def test_kh_moi_va_kh_co_mua_chi_tinh_hoa_don_co_tien(client, clock):
    clock.set(FEB3)
    _seed()
    first = {d: s for d, s in reports.first_buys("customer")}
    assert first.get("2027-01-12") == "Sale B" and first.get("2027-01-15") == "Sale B"    # KH2, KH3
    assert "2027-01-11" not in first and "2027-01-20" not in first                         # KH4 chỉ quà 0đ; KH7 thẻ tạo trước lịch sử
    assert reports.history_start() == "2025-06-01"
    once = reports.first_buys("customer")
    assert reports.kpi_actuals("2027-01-01", "2027-01-31", "customer", once) == reports.kpi_actuals("2027-01-01", "2027-01-31", "customer")
    assert sorted(reports.first_buys("customer", "2027-01-01", "2027-01-31")) == sorted(x for x in once if x[0][:7] == "2027-01")
    with db.cursor() as con:                                                   # KH4 mua có tiền tháng 2 → khách mới tháng 2
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(50,'HD50',4,'2027-02-02 10:00:00',1,1e6,'Sale B')")
    clock.set(datetime(2027, 2, 10, 9, 0))
    assert _kpi("2027-02")["Sale B"]["new_customers"] == 1 and _kpi()["Sale B"]["new_customers"] == 2


def test_moc_lich_su_hoa_don_bo_qua_don_cu_le_te(client):
    """Vài hoá đơn rất cũ lọt về (KiotViet sửa / thu nợ đơn cũ) không kéo lùi mốc "CRM có lịch sử hoá đơn từ ngày …"."""
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(1,'KH1','Khách 1',1,'Sale B','2024-03-01 09:00:00')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(2,'KH2','Khách 2',1,'Sale B','2025-02-01 09:00:00')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(3,'KH3','Khách 3',1,'Sale B','2023-06-01 09:00:00')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(903,'HD903',3,'2025-04-12 10:00:00',1,1e6,'Sale B')")
        n = 0
        for m in range(1, 7):                                                  # 01–06/2025: mỗi tháng 10 hoá đơn của khách lẻ
            for d in range(1, 11):
                n += 1
                con.execute("INSERT INTO invoices(id,code,purchase_date,status,total,sold_by_name) VALUES(?,?,?,1,1e6,'Sale B')",
                            (n, f"HD{n}", f"2025-{m:02d}-{d + 2:02d} 10:00:00"))
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(900,'HD900',1,'2023-05-04 10:00:00',1,1e6,'Sale B')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(901,'HD901',1,'2025-04-10 10:00:00',1,1e6,'Sale B')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(902,'HD902',2,'2025-04-11 10:00:00',1,1e6,'Sale B')")
    assert reports.history_start() == "2025-01-03"
    # KH2 (thẻ 02/2025, mua lần đầu 11/04) là khách mới; KH3 (thẻ 06/2023 — sau hoá đơn cũ lọt về, nhưng trước khi CRM có lịch sử
    # liền mạch) không chứng minh được là mua lần đầu; KH1 có hoá đơn 2023
    assert reports.first_buys("customer", "2025-04-01", "2025-04-30") == [("2025-04-11", "Sale B")]


def test_chep_chi_tieu_qua_moc_co_canh_bao(admin, clock):
    _seed()
    with db.cursor() as con:
        con.execute("""INSERT INTO kpi_targets(sale,ym,revenue_target,new_customers_target,buying_customers_target)
                       VALUES('Sale B','2026-12',100e6,2,15),('Sale C','2026-12',90e6,0,0)""")
    r = admin.post("/api/kpi/copy", json={"from": "2026-12", "to": "2027-01"}).json()
    assert r["n"] == 2 and "tháng 12/2026 đặt theo cách đếm cũ" in r["warn"] and "01/2027" in r["warn"]
    t = db.one("SELECT * FROM kpi_targets WHERE sale='Sale B' AND ym='2027-01'")
    assert (t["new_customers_target"], t["set_by"], t["set_at"]) == (2, "admin", "2026-12-11T09:00")
    r = admin.post("/api/kpi/copy", json={"from": "2027-01", "to": "2027-02"}).json()
    assert r["n"] == 2 and r["warn"] is None                                   # cùng cách đếm: không cảnh báo
    assert admin.post("/api/kpi/copy", json={"from": "2026-12", "to": "2027-13"}).status_code == 400
    with db.cursor() as con:
        con.execute("UPDATE kpi_targets SET new_customers_target=0, buying_customers_target=0 WHERE ym='2026-12'")
        con.execute("DELETE FROM kpi_targets WHERE ym='2027-03'")
    assert admin.post("/api/kpi/copy", json={"from": "2026-12", "to": "2027-03"}).json()["warn"] is None   # chỉ chép doanh số


def test_dat_chi_tieu_ghi_nguoi_dat(admin, clock):
    _seed()
    row = {"sale": "Sale B", "ym": "2027-01", "revenue_target": 200e6, "new_customers_target": 4, "buying_customers_target": 25}
    assert admin.post("/api/kpi", json={"rows": [row, {"sale": "Người lạ", "ym": "2027-01", "revenue_target": 1}]}).json() == \
           {"ok": True, "skipped": [{"sale": "Người lạ", "ym": "2027-01", "why": "không phải tài khoản sale"}]}
    clock.set(FEB3)
    r = {x["sale"]: x for x in admin.get("/api/kpi?ym=2027-01").json()["rows"]}["Sale B"]
    assert (r["revenue_target"], r["target_by"], r["target_at"]) == (200e6, "Quản trị", "2026-12-11T09:00")
    admin.post("/api/kpi", json={"rows": [row]})                               # lưu lại số cũ: không đổi người / lúc đặt
    assert db.one("SELECT set_at FROM kpi_targets WHERE sale='Sale B' AND ym='2027-01'")["set_at"] == "2026-12-11T09:00"
    assert admin.post("/api/kpi", json={"rows": [dict(row, ym="2027-1")]}).status_code == 400
    assert admin.post("/api/kpi", json={"rows": [dict(row, revenue_target="nhiều")]}).status_code == 400
    assert admin.get("/api/kpi?ym=2027-13").status_code == 400


def test_de_xuat_thang_1_dung_dinh_nghia_moi(admin, monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 24)
    monkeypatch.setattr(extras, "date", D)
    _seed()
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(31,'KH31','Khách 31',1,'Sale B','2026-09-01 09:00:00')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(32,'KH32','Khách 32',1,'Sale B','2025-07-01 09:00:00')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(61,'HD61',31,'2026-11-05 10:00:00',1,2e6,'Sale B')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(62,'HD62',32,'2026-10-05 10:00:00',1,0,'Sale B')")
    new = {r["sale"]: r for r in admin.get("/api/kpi/suggest?ym=2027-01").json()["rows"]}["Sale B"]["hist"]
    old = {r["sale"]: r for r in admin.get("/api/kpi/suggest?ym=2026-12").json()["rows"]}["Sale B"]["hist"]
    # tháng 11 · 10 · 09: KH31 thẻ tạo tháng 9, mua lần đầu tháng 11; KH32 chỉ có quà 0đ tháng 10
    assert (new["new"], new["buy"]) == ([1, 0, 0], [1, 0, 0])
    assert (old["new"], old["buy"]) == ([0, 0, 1], [1, 1, 0])


def test_thang_da_chot_doc_ban_chot(client, clock):
    _seed()
    rev = {"ym": "2027-01", "rows": [{"sale": "Sale B", "team": "Nam", "revenue": 123e6, "revenue_target": 100e6},
                                     {"sale": "Sale C", "team": "Nam", "revenue": 50e6, "revenue_target": 0}],
           "teams": ["Nam"], "def": "v2", "unassigned": [{"sale": "Kế toán bán hàng", "revenue": 1e6}]}
    with db.cursor() as con:
        con.execute("INSERT INTO kpi_close(ym,data,closed_by,closed_by_name,closed_at,note) VALUES('2027-01',?,'kt.a','Kế toán A','2027-02-03T10:00','Chốt thưởng')",
                    (json.dumps({"v": 1, "rev": rev}),))
    d = login(client, "admin", "admin-test").get("/api/kpi?ym=2027-01").json()
    assert [r["revenue"] for r in d["rows"]] == [123e6, 50e6] and d["edit_sales"] == [] and "đã chốt" in d["edit_lock"]
    assert d["closed"]["closed_by_name"] == "Kế toán A" and d["unassigned"] == [{"sale": "Kế toán bán hàng", "revenue": 1e6}]
    assert client.post("/api/kpi", json={"rows": [{"sale": "Sale B", "ym": "2027-01", "revenue_target": 1}]}).status_code == 409
    assert client.post("/api/kpi/copy", json={"from": "2026-12", "to": "2027-01"}).status_code == 409
    assert client.get("/api/kpi/suggest?ym=2027-01").json()["edit_sales"] == []
    d = login(client, "sale.db").get("/api/kpi?ym=2027-01").json()
    assert [r["sale"] for r in d["rows"]] == ["Sale B"] and d["unassigned"] == [] and d["edit_lock"] is None
