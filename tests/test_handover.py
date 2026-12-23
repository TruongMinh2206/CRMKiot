"""Chia khách: khách leader / người khác chia cho sale — so doanh số TB/tháng 90 ngày trước ngày nhận với sau khi nhận;
khách sale tự phát triển; nhận nhưng chưa bán; lịch sử đổi sale. Tên người / khách giả. Hôm nay cố định 23/12/2026."""
from datetime import date

import pytest

from app import db, reports, sync

from conftest import add_user, login


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 23)
    monkeypatch.setattr(reports, "date", D)


INV = (  # (khách, ngày, người bán, tiền)
    (1, "2026-08-10", "Leader A", 3e6), (1, "2026-09-10", "Leader A", 3e6), (1, "2026-10-01", "Leader A", 3e6),
    (1, "2026-10-15", "Sale B", 4e6), (1, "2026-11-15", "Sale B", 4e6), (1, "2026-12-10", "Sale B", 4e6),      # tăng
    (2, "2026-09-01", "Leader A", 6e6), (2, "2026-10-01", "Leader A", 6e6), (2, "2026-10-20", "Sale B", 2e6),  # giảm
    (3, "2026-07-01", "Leader A", 5e6), (3, "2026-08-01", "Sale B", 5e6),                                      # ngừng mua
    (4, "2026-11-01", "Sale B", 7e6), (4, "2026-12-01", "Sale B", 1e6),                                        # tự phát triển
    (5, "2026-12-05", "Leader A", 2e6), (5, "2026-12-15", "Sale B", 1e6),                                      # mới nhận
    (6, "2026-11-01", "Leader A", 5e6),                                                                        # nhận chưa bán
    (7, "2026-11-01", "Leader A", 5e6),                                                                        # không có dấu hiệu chia
    (7, "2026-12-01", "Sale B", 0),                                                                            # đơn 0 đồng: không tính
    (8, "2026-09-01", "KT X", 3e6), (8, "2026-10-01", "Sale B", 3e6),                                          # giữ mức, không phải từ leader
)


def _seed():
    add_user("lead.a", role="lead", dept="SALE", sale_name="Leader A", display_name="Leader A")
    with db.cursor() as con:
        for cid in range(1, 9):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(?,?,?,1,?)",
                        (cid, f"KH{cid}", f"Khách {cid}", "Sale C" if cid == 6 else "Sale B"))
        for n, (cid, d, who, v) in enumerate(INV, 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,?,1,?,?)",
                        (n, f"HD{n}", cid, d + " 10:00:00", v, who))
        con.execute("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,by,src) VALUES(6,'Leader A','Sale C','2026-12-01 09:00:00','','kiot')")


def test_khach_duoc_chia_theo_sale(admin):
    _seed()
    d = admin.get("/api/report/handover?months=6").json()
    b = {r["sale"]: r for r in d["rows"]}["Sale B"]
    assert (b["n"], b["up"], b["keep"], b["down"], b["stop"], b["new"]) == (5, 1, 1, 1, 1, 1)
    assert b["from"] == [{"name": "Leader A", "n": 4, "lead": True}, {"name": "KT X", "n": 1, "lead": False}]
    assert (b["own_total"], b["own_new"], b["own_active"], b["own_rev90"]) == (1, 1, 1, 8e6)
    h = {x["code"]: x for x in d["handed"]}
    k1 = h["KH1"]            # mốc giữa đơn cuối leader 01/10 và đơn đầu sale 15/10 = 08/10; tới nay 76 ngày: so 76 ngày hai bên
    assert (k1["date"], k1["last_old"], k1["first_new"], k1["window"], k1["from"], k1["status"]) == \
        ("2026-10-08", "2026-10-01", "2026-10-15", 76, "Leader A", "up")
    assert (round(k1["before_m"]), round(k1["after_m"])) == (round(9e6 / 76 * 30), round(12e6 / 76 * 30))
    assert (k1["orders_before"], k1["orders_after"], k1["own_share"]) == (3, 3, 1)
    assert h["KH2"]["status"] == "down" and h["KH3"]["status"] == "stop" and h["KH5"]["status"] == "new"
    assert h["KH8"]["status"] == "keep" and "KH7" not in h and "KH4" not in h
    assert [x["code"] for x in d["own_new"]] == ["KH4"]
    p = d["pending"][0]                             # CRM ghi ngày đổi sale 01/12, sale C chưa bán đơn nào
    assert (p["code"], p["sale"], p["from"], p["date"], p["days"]) == ("KH6", "Sale C", "Leader A", "2026-12-01", 22)
    T = d["totals"]
    assert (T["n"], T["pending"], T["own_new"], T["sales"]) == (5, 1, 1, 1)


def test_loc_thoi_gian_va_chi_tu_leader(admin):
    _seed()
    d = admin.get("/api/report/handover?months=3").json()          # nhận từ 24/09: bỏ khách nhận 16/07 và 16/09
    assert sorted(x["code"] for x in d["handed"]) == ["KH1", "KH2", "KH5"]
    d = admin.get("/api/report/handover?months=6&lead=1").json()   # chỉ khách nhận từ leader
    assert sorted(x["code"] for x in d["handed"]) == ["KH1", "KH2", "KH3", "KH5"]


def test_sale_chi_thay_cua_minh(client):
    _seed()
    add_user("sale.c", role="sale", dept="SALE", sale_name="Sale C")
    login(client, "sale.c")
    d = client.get("/api/report/handover?months=6").json()
    assert [r["sale"] for r in d["rows"]] == ["Sale C"] and d["handed"] == [] and len(d["pending"]) == 1


def test_ghi_lich_su_doi_sale(admin):
    _seed()
    assert admin.post("/api/customers/7/sale", json={"sale": "Sale C"}).status_code == 200
    r = db.one("SELECT old_sale, new_sale, src, by FROM cust_sale_log WHERE customer_id=7")
    assert (r["old_sale"], r["new_sale"], r["src"]) == ("Sale B", "Sale C", "crm") and r["by"]
    db.set_meta("sale_map", '{"NVKD Bê": "Sale B"}')
    assert sync.log_sale_moves([(1, "Sale B", "NVKD Bê")], "kiot") == 0        # chỉ đổi do gộp tên: không ghi
    assert sync.log_sale_moves([(1, None, "Sale B")], "kiot") == 0             # khách mới chưa có sale
    assert sync.log_sale_moves([(i, "Sale B", "Sale C") for i in range(400)], "kiot") == 0   # đổi hàng loạt
    assert sync.log_sale_moves([(2, "Sale B", "Sale C")], "kiot") == 1
