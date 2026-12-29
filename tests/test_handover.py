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


def test_khach_co_mua_theo_nhom(admin):
    """Biểu đồ tròn "Khách có mua trong kỳ đến từ đâu": KH có mua tách theo 4 nhóm, cộng lại đúng KH có mua (cả dòng tổng)."""
    _seed()
    d = admin.get(f"/api/report/handover?{KY6}").json()
    b = {r["sale"]: r for r in d["rows"]}["Sale B"]
    assert (b["buy_own"], b["buy_handed"], b["buy_other"], b["buy_never"]) == (1, 6, 1, 1)   # KH12 chỉ có đơn 0đ: nhóm chưa mua
    T = d["totals"]
    for g in d["rows"] + [T]:
        assert g["buy_own"] + g["buy_handed"] + g["buy_other"] + g["buy_never"] == g["buyers"]
        assert g["buy_own"] <= g["own"] and g["buy_handed"] <= g["handed"] and g["buy_other"] <= g["other"]
    assert T["buy_handed"] == sum(r["buy_handed"] for r in d["rows"])
    k = admin.get("/api/report/handover?from=2026-12-11&to=2026-12-23").json()                 # kỳ ngắn: ít khách mua hơn
    kb = {r["sale"]: r for r in k["rows"]}["Sale B"]
    assert (kb["buy_own"], kb["buy_handed"], kb["buy_other"], kb["buy_never"]) == (0, 1, 0, 0) == (0, kb["buyers"], 0, 0)   # chỉ KH5 (15/12)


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


def test_so_voi_ky_truoc_va_danh_gia(admin):
    """Kỳ 24/11 – 23/12 so với 30 ngày ngay trước (25/10 – 23/11), cùng danh sách khách đang phụ trách — khớp cột "Kỳ trước"
    ở Khách theo sale. Sale B: doanh số khách giảm, không còn khách mới tự phát triển (kỳ trước có KH4), khách có mua tăng → −1,
    Ổn định. Sale C: chỉ doanh số khách giảm (5tr → 2tr) → Ổn định. Tài khoản sale (CRM) đánh dấu is_sale; thứ tự team theo Cài đặt."""
    _seed()
    add_user("sale.hb", role="sale", dept="SALE", sale_name="Sale B")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Sale C','Bắc',2),('Sale B','Nam',1)")
    q = "from=2026-11-24&to=2026-12-23"
    d = admin.get(f"/api/report/handover?{q}").json()
    assert d["prev"] == {"from": "2026-10-25", "to": "2026-11-23"}
    assert d["team_order"].index("Nam") < d["team_order"].index("Bắc")
    R = {r["sale"]: r for r in d["rows"]}
    b, c = R["Sale B"], R["Sale C"]
    assert (b["buyers"], b["buyers_p"], b["rev_s"], b["rev_s_p"], b["rev_o"], b["rev_o_p"]) == (6, 4, 6e6, 11e6, 7e6, 10e6)
    assert (b["own_new"], b["own_new_p"], b["share"], b["share_p"]) == (0, 1, round(6 / 13, 4), round(11 / 21, 4))
    assert b["status"] == "stable" and b["score"] == -1 and b["is_sale"] and not c["is_sale"] and len(b["why"]) == 3
    assert b["why"][0].startswith("▼ Doanh số khách đang phụ trách giảm 38%") and any(x.startswith("▲ Khách có mua tăng 50%") for x in b["why"])
    assert (c["status"], c["score"], c["why"]) == ("stable", -1, ["▼ Doanh số khách đang phụ trách giảm 60% so kỳ trước"])
    assert d["totals"]["share_p"] == round(11 / 26, 4)                      # 11tr sale tự bán / (11 + 10 + 5)tr khách của B, C
    for basis in ("customer", "invoice"):                                     # khớp "Kỳ trước" ở Khách theo sale
        db.set_meta("report_basis", basis)
        k = {r["sale"]: r for r in admin.get(f"/api/report/sales?{q}&_={basis}").json()}["Sale B"]
        assert k["buying_customers_prev"] == b["buyers_p"]
        assert k["revenue_prev"] == b["rev_s_p"] + (b["rev_o_p"] if basis == "customer" else b["rev_x_p"])


def test_danh_gia_phat_trien_va_bo_dao_dong_nho():
    g = {"rev_s": 12e6, "rev_s_p": 10e6, "rev_o": 4e6, "rev_o_p": 5e6, "buyers": 10, "buyers_p": 8, "own_new": 2, "own_new_p": 1,
         "up": 2, "keep": 1, "down": 0, "stop": 0, "shared": 0}
    reports.ho_status(g)
    assert (g["status"], g["score"], len(g["why"])) == ("grow", 4, 4) and g["share"] == 0.75
    g = {"rev_s": 9e6, "rev_s_p": 2e6, "rev_o": 1e6, "rev_o_p": 12e6, "buyers": 6, "buyers_p": 9, "own_new": 0, "own_new_p": 0,
         "up": 1, "keep": 0, "down": 6, "stop": 2, "shared": 0}
    reports.ho_status(g)                                  # tự bán 90% (kỳ trước 14%) vì mới nhận khách, nhưng khách mua ít đi
    assert (g["status"], g["score"]) == ("warn", -3)
    g = {"rev_s": 1.5e6, "rev_s_p": 1e6, "rev_o": 0, "rev_o_p": 0, "buyers": 3, "buyers_p": 2, "own_new": 0, "own_new_p": 0,
         "up": 0, "keep": 0, "down": 1, "stop": 0, "shared": 0}
    reports.ho_status(g)                                  # +50% nhưng chỉ lệch 0,5tr / 1 khách: bỏ qua; 1 khách được chia giảm
    assert (g["status"], g["score"]) == ("stable", -1)
    g = {"rev_s": 8e6, "rev_s_p": 10e6, "rev_o": 0, "rev_o_p": 5e6, "buyers": 12, "buyers_p": 8, "own_new": 3, "own_new_p": 1,
         "up": 0, "keep": 0, "down": 0, "stop": 0, "shared": 0}
    reports.ho_status(g)                                  # +2 nhưng doanh số khách giảm 47%: chưa xếp Phát triển
    assert (g["status"], g["score"]) == ("stable", 1)
    g.update({"rev_s": 20e6, "buyers": 5, "own_new": 0, "down": 3})
    reports.ho_status(g)                                  # −3 nhưng doanh số khách tăng: chưa xếp Cần chú ý
    assert (g["status"], g["score"]) == ("stable", -2)
