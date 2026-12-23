"""Chia khách: khách của từng sale ở đâu (tự phát triển / được chia / người khác bán / chưa mua — cộng lại đúng Tổng KH),
doanh số trong kỳ sale tự bán vs người khác bán; khách được chia trong kỳ: TB/tháng 90 ngày trước ngày nhận vs phần sale tự bán
sau khi nhận; nhận nhưng chưa bán; lịch sử đổi sale. Tên người / khách giả. Hôm nay cố định 23/12/2026."""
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
    (7, "2026-11-01", "Leader A", 5e6), (7, "2026-12-01", "Sale B", 0),                                        # người khác bán (đơn 0đ không tính)
    (8, "2026-09-01", "KT X", 3e6), (8, "2026-10-01", "Sale B", 3e6),                                          # giữ mức, không từ leader
    (10, "2026-09-01", "Leader A", 3e6), (10, "2026-10-01", "Sale B", 1e6),                                    # leader vẫn bán chính
    (10, "2026-11-01", "Leader A", 5e6), (10, "2026-12-01", "Leader A", 5e6),
    (6, "2026-12-02", "Sale B", 2e6),                                                                          # sale B bán cho khách của sale C
    (12, "2026-12-03", "Sale B", 0),                                                                           # chỉ nhận quà 0đ trong kỳ
)
KY6 = "from=2026-06-26&to=2026-12-23"


def _seed():
    add_user("lead.a", role="lead", dept="SALE", sale_name="Leader A", display_name="Leader A")
    with db.cursor() as con:
        for cid in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12):          # KH9: chưa mua lần nào; KH12: chỉ có đơn 0đ
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(?,?,?,1,?)",
                        (cid, f"KH{cid}", f"Khách {cid}", "Sale C" if cid == 6 else "Sale B"))
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(11,'KH11','Khách đã khoá',0,'Sale B')")
        for n, (cid, d, who, v) in enumerate(INV, 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,?,1,?,?)",
                        (n, f"HD{n}", cid, d + " 10:00:00", v, who))
        con.execute("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,by,src) VALUES(6,'Leader A','Sale C','2026-12-01 09:00:00','','kiot')")


def test_khach_cua_sale_o_dau(admin):
    """4 nhóm cộng lại đúng tổng khách đang mở của sale (như Tổng KH ở Khách theo sale); doanh số trong kỳ tách sale tự bán / người khác bán."""
    _seed()
    b = {r["sale"]: r for r in admin.get(f"/api/report/handover?{KY6}").json()["rows"]}["Sale B"]
    assert (b["total"], b["own"], b["handed"], b["other"], b["never"]) == (10, 1, 6, 1, 2)    # KH11 đã khoá: không tính
    assert b["own"] + b["handed"] + b["other"] + b["never"] == b["total"]
    assert (b["buyers"], b["rev_s"], b["rev_o"], b["rev_x"]) == (9, 32e6, 49e6, 2e6)      # KH12 có mua (quà 0đ) như Khách theo sale
    assert b["sellers"] == [{"name": "Leader A", "n": 1, "lead": True}]          # khách người khác bán: ai bán chính


def test_khop_voi_khach_theo_sale(admin):
    """Cùng khoảng ngày: Tổng KH, KH có mua và doanh số (theo sale phụ trách / theo người bán) khớp trang Khách theo sale."""
    _seed()
    ho = {r["sale"]: r for r in admin.get(f"/api/report/handover?{KY6}").json()["rows"]}
    for basis in ("customer", "invoice"):
        db.set_meta("report_basis", basis)
        ks = {r["sale"]: r for r in admin.get(f"/api/report/sales?{KY6}&_={basis}").json()}
        for s in ("Sale B", "Sale C"):
            h, k = ho[s], ks[s]
            assert (h["total"], h["buyers"]) == (k["total_customers"], k["buying_customers"]), (basis, s)
            want = h["rev_s"] + (h["rev_o"] if basis == "customer" else h["rev_x"])
            assert want == k["revenue"], (basis, s, want, k["revenue"])


def test_khach_duoc_chia_trong_ky(admin):
    _seed()
    d = admin.get(f"/api/report/handover?{KY6}").json()
    b = {r["sale"]: r for r in d["rows"]}["Sale B"]
    assert (b["n"], b["up"], b["keep"], b["down"], b["stop"], b["new"], b["shared"]) == (6, 1, 1, 1, 1, 1, 1)
    assert b["from"] == [{"name": "Leader A", "n": 5, "lead": True}, {"name": "KT X", "n": 1, "lead": False}]
    h = {x["code"]: x for x in d["handed"]}
    k1 = h["KH1"]            # mốc giữa đơn cuối leader 01/10 và đơn đầu sale 15/10 = 08/10; tới nay 76 ngày: so 76 ngày hai bên
    assert (k1["date"], k1["last_old"], k1["first_new"], k1["window"], k1["from"], k1["status"]) == \
        ("2026-10-08", "2026-10-01", "2026-10-15", 76, "Leader A", "up")
    assert (round(k1["before_m"]), round(k1["after_m"])) == (round(9e6 / 76 * 30), round(12e6 / 76 * 30))
    assert (k1["orders_before"], k1["orders_after"], k1["own_share"]) == (3, 3, 1)
    k10 = h["KH10"]          # sau khi nhận: khách mua 11tr nhưng sale chỉ bán 1tr → người khác vẫn bán chính
    assert (k10["status"], k10["after"], k10["after_all"], k10["own_share"]) == ("shared", 1e6, 11e6, round(1 / 11, 4))
    assert h["KH2"]["status"] == "down" and h["KH3"]["status"] == "stop" and h["KH5"]["status"] == "new"
    assert h["KH8"]["status"] == "keep" and "KH7" not in h and "KH4" not in h
    assert [x["code"] for x in d["own_new"]] == ["KH4"]
    assert sorted(x["code"] for x in d["others"]) == ["KH6", "KH7"]
    p = d["pending"][0]                             # CRM ghi ngày đổi sale 01/12, sale C chưa bán đơn nào
    assert (p["code"], p["sale"], p["from"], p["date"], p["days"]) == ("KH6", "Sale C", "Leader A", "2026-12-01", 22)
    T = d["totals"]
    assert (T["n"], T["pending"], T["own_new"], T["sales"], T["total"]) == (6, 1, 1, 1, 11)


def test_loc_ngay_va_chi_tu_leader(admin):
    _seed()
    d = admin.get("/api/report/handover?from=2026-09-24&to=2026-12-23").json()     # nhận từ 24/09
    assert sorted(x["code"] for x in d["handed"]) == ["KH1", "KH2", "KH5"]
    assert [x["code"] for x in d["own_new"]] == ["KH4"]
    d = admin.get(f"/api/report/handover?{KY6}&lead=1").json()                    # chỉ khách nhận từ leader
    assert sorted(x["code"] for x in d["handed"]) == ["KH1", "KH10", "KH2", "KH3", "KH5"]


def test_sale_chi_thay_cua_minh(client):
    _seed()
    add_user("sale.c", role="sale", dept="SALE", sale_name="Sale C")
    login(client, "sale.c")
    d = client.get(f"/api/report/handover?{KY6}").json()
    assert [r["sale"] for r in d["rows"]] == ["Sale C"] and d["handed"] == [] and len(d["pending"]) == 1
    assert [x["code"] for x in d["others"]] == ["KH6"]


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
