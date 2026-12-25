"""Đặt KPI cho sale → sale nhận thông báo (chuông, đẩy ra máy / điện thoại): chỉ tiêu doanh số / KH mới / KH có mua, chép tháng trước,
chỉ tiêu riêng ở KPI tổng hợp, chỉ tiêu chung cả team. Lưu lại đúng số cũ thì không báo; trưởng nhóm không tự đặt cho mình (chỉ tiêu
trưởng nhóm do kế toán / BGĐ / quản trị đặt, trưởng nhóm nhận thông báo). Tên giả."""
from app import db, kpi_total

from conftest import add_user, login


def _seed():
    add_user("lead.na", role="lead", dept="SALE", sale_name="Leader A", display_name="Leader A")
    add_user("sale.nb", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("sale.nx", role="sale", dept="SALE", sale_name="Sale X", display_name="Sale X")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader A','Nam',1),('Sale B','Nam',1),('Sale X','Bắc',2)")


def _notes(user):
    return [r["text"] for r in db.rows("SELECT text FROM notifications WHERE username=? AND area='kpi' ORDER BY id", (user,))]


ROW = {"sale": "Sale B", "ym": "2027-01", "revenue_target": 150e6, "new_customers_target": 3, "buying_customers_target": 20}


def test_dat_chi_tieu_bao_sale(client):
    _seed()
    lead = login(client, "lead.na")
    r = lead.post("/api/kpi", json={"rows": [ROW, dict(ROW, sale="Leader A", revenue_target=300e6)]})
    assert r.status_code == 200
    assert r.json()["skipped"] == [{"sale": "Leader A", "ym": "2027-01", "why": "chỉ tiêu trưởng nhóm do kế toán / BGĐ đặt"}]
    assert _notes("sale.nb") == ["Leader A đặt chỉ tiêu tháng 01/2027 cho bạn: doanh số 150.000.000đ · KH mới 3 · KH có mua 20"]
    assert _notes("lead.na") == [] and not db.rows("SELECT 1 FROM kpi_targets WHERE sale='Leader A'")   # dòng của chính mình: bỏ qua
    lead.post("/api/kpi", json={"rows": [ROW, dict(ROW, sale="Sale X")]})     # lưu lại số cũ; Sale X ngoài team: bỏ qua
    assert len(_notes("sale.nb")) == 1 and _notes("sale.nx") == []
    lead.post("/api/kpi", json={"rows": [dict(ROW, revenue_target=180e6)]})
    assert _notes("sale.nb")[-1].endswith("doanh số 180.000.000đ · KH mới 3 · KH có mua 20")
    lead.post("/api/kpi", json={"rows": [{"sale": "Sale B", "ym": "2027-02", "revenue_target": 0}]})   # tháng chưa có, để 0 hết: không báo
    assert len(_notes("sale.nb")) == 2
    admin = login(client, "admin", "admin-test")                              # chỉ tiêu trưởng nhóm do quản lý đặt → trưởng nhóm được báo
    assert admin.post("/api/kpi", json={"rows": [dict(ROW, sale="Leader A", revenue_target=300e6)]}).json()["skipped"] == []
    assert _notes("lead.na") == ["Quản trị đặt chỉ tiêu tháng 01/2027 cho bạn: doanh số 300.000.000đ · KH mới 3 · KH có mua 20"]


def test_chep_thang_truoc(admin):
    _seed()
    with db.cursor() as con:
        con.execute("INSERT INTO kpi_targets(sale,ym,revenue_target,new_customers_target,buying_customers_target) VALUES('Sale B','2026-12',100e6,2,15),('Sale X','2026-12',90e6,1,10)")
        con.execute("INSERT INTO kpi_targets(sale,ym,revenue_target) VALUES('Sale X','2027-01',95e6)")       # tháng 1 đã có: không chép đè
    r = admin.post("/api/kpi/copy", json={"from": "2026-12", "to": "2027-01"}).json()
    assert r["n"] == 1 and "cách đếm cũ" in r["warn"]                       # chép qua mốc đổi cách đếm KH mới / KH có mua (01/2027)
    assert _notes("sale.nb") == ["Quản trị đặt chỉ tiêu tháng 01/2027 cho bạn (chép từ tháng trước): doanh số 100.000.000đ · KH mới 2 · KH có mua 15"]
    assert _notes("sale.nx") == []


def test_chi_tieu_rieng_va_chung(admin):
    _seed()
    items = {k: {"weight": w, "target": 0} for k, w in (("rev", 40), ("reply", 20), ("pos_store", 20), ("banner", 20))}
    full = {k: items.get(k, {"weight": 0, "target": 0}) for k in kpi_total.KEYS}
    assert admin.post("/api/kpitotal/plan", json={"ym": "2027-01", "items": full}).status_code == 200
    assert _notes("sale.nb") == []                                           # chỉ đổi trọng số: không báo
    full["pos_store"]["target"], full["banner"]["target"] = 4, 5
    admin.post("/api/kpitotal/plan", json={"ym": "2027-01", "items": full})
    want = "Quản trị đặt chỉ tiêu tháng 01/2027 cho bạn (chỉ tiêu chung cả team): Đi điểm bán 4 lần · Khách đăng banner 5 khách"
    assert _notes("sale.nb") == [want] and _notes("sale.nx") == [want] and _notes("lead.na") == [want]
    admin.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [{"sale": "Sale B", "item": "pos_store", "target": 2}]})
    assert _notes("sale.nb")[-1] == "Quản trị đặt chỉ tiêu tháng 01/2027 cho bạn (chỉ tiêu riêng): Đi điểm bán 2 lần"
    admin.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [{"sale": "Sale B", "item": "pos_store", "target": 2}]})
    assert len(_notes("sale.nb")) == 2                                       # không đổi: không báo
    admin.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [{"sale": "Sale B", "item": "pos_store", "target": ""}]})
    assert _notes("sale.nb")[-1].endswith("(chỉ tiêu riêng): Đi điểm bán: theo chỉ tiêu chung (4)")
