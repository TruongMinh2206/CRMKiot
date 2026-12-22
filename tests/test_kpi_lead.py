"""KPI sale: trưởng nhóm đặt / chép chỉ tiêu cho chính mình và thành viên trong team, không cho team khác. Tên giả."""
from app import db
from conftest import add_user, login


def test_truong_nhom_dat_kpi_cho_thanh_vien(client):
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Trưởng','Team Một'),('Sale Một','Team Một'),('Sale Hai','Team Hai')")
    add_user("lead.1", role="lead", dept="SALE", sale_name="Sale Trưởng")
    add_user("sale.1", role="sale", dept="SALE", sale_name="Sale Một")
    rows = [{"sale": s, "ym": "2026-12", "revenue_target": 1000} for s in ("Sale Trưởng", "Sale Một", "Sale Hai")]
    assert login(client, "sale.1").post("/api/kpi", json={"rows": rows}).status_code == 403
    assert client.get("/api/kpi?ym=2026-12").json()["edit_sales"] == []
    login(client, "lead.1")
    assert client.get("/api/kpi?ym=2026-12").json()["edit_sales"] == ["Sale Một", "Sale Trưởng"]
    assert client.post("/api/kpi", json={"rows": rows}).status_code == 200
    got = {r["sale"] for r in db.rows("SELECT sale FROM kpi_targets WHERE ym='2026-12'")}
    assert got == {"Sale Một", "Sale Trưởng"}                            # mình + team mình; bỏ qua team khác
    with db.cursor() as con:
        con.execute("INSERT INTO kpi_targets(sale,ym,revenue_target) VALUES('Sale Hai','2026-11',5),('Sale Một','2026-11',7)")
    client.post("/api/kpi/copy", json={"from": "2026-11", "to": "2027-01"})
    assert {r["sale"] for r in db.rows("SELECT sale FROM kpi_targets WHERE ym='2027-01'")} == {"Sale Một"}   # tháng 11 chỉ có Sale Một trong team
    assert login(client, "admin", "admin-test").get("/api/kpi?ym=2026-12").json()["edit_sales"] is None
