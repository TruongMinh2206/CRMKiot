"""KPI sale: trưởng nhóm đặt / chép chỉ tiêu cho thành viên trong team — không cho chính mình, trưởng nhóm khác hay team khác (chỉ
tiêu trưởng nhóm do kế toán / BGĐ / quản trị đặt); không sửa tháng đã qua; tháng này chỉ tới hết ngày lead_day (mặc định 05, ⚙ KPI
tổng hợp, 0 = không giới hạn), tháng sau lúc nào cũng được. Tên giả. Hôm nay 11/12/2026."""
import json
from datetime import datetime

from app import db

from conftest import add_user, login


def _seed():
    with db.cursor() as con:
        con.execute("""INSERT INTO teams(sale,team) VALUES('Sale Trưởng','Team Một'),('Sale Một','Team Một'),('Phó Nhóm','Team Một'),
                       ('Sale Hai','Team Hai')""")
    add_user("lead.1", role="lead", dept="SALE", sale_name="Sale Trưởng")
    add_user("lead.2", role="lead", dept="SALE", sale_name="Phó Nhóm")
    add_user("sale.1", role="sale", dept="SALE", sale_name="Sale Một")
    add_user("sale.2", role="sale", dept="SALE", sale_name="Sale Hai")


def _rows(ym, *names, v=1000):
    return [{"sale": s, "ym": ym, "revenue_target": v} for s in names]


def _got(ym):
    return {r["sale"]: r["revenue_target"] for r in db.rows("SELECT sale, revenue_target FROM kpi_targets WHERE ym=?", (ym,))}


LEAD = "chỉ tiêu trưởng nhóm do kế toán / BGĐ đặt"


def test_truong_nhom_dat_kpi_cho_thanh_vien(client):
    _seed()
    rows = _rows("2027-01", "Sale Trưởng", "Sale Một", "Sale Hai", "Phó Nhóm")
    assert login(client, "sale.1").post("/api/kpi", json={"rows": rows}).status_code == 403
    d = client.get("/api/kpi?ym=2027-01").json()
    assert d["edit_sales"] == [] and d["edit_lock"] is None                  # sale: chỉ xem, không có gì để khoá
    login(client, "lead.1")
    assert client.get("/api/kpi?ym=2027-01").json()["edit_sales"] == ["Sale Một"]
    assert client.get("/api/kpi/suggest?ym=2027-01").json()["edit_sales"] == ["Sale Một"]
    r = client.post("/api/kpi", json={"rows": rows})
    assert r.status_code == 200 and _got("2027-01") == {"Sale Một": 1000}    # chỉ thành viên trong team
    assert {(x["sale"], x["why"]) for x in r.json()["skipped"]} == {("Sale Trưởng", LEAD), ("Phó Nhóm", LEAD),
                                                                   ("Sale Hai", "ngoài team của bạn")}
    assert client.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [{"sale": "Sale Trưởng", "item": "pos_store",
                                                                                 "target": 2}]}).status_code == 403
    with db.cursor() as con:
        con.execute("""INSERT INTO kpi_targets(sale,ym,revenue_target) VALUES('Sale Hai','2026-11',5),('Sale Một','2026-11',7),
                       ('Sale Trưởng','2026-11',9),('Phó Nhóm','2026-11',8)""")
    r = client.post("/api/kpi/copy", json={"from": "2026-11", "to": "2027-02"}).json()
    assert r["n"] == 1 and _got("2027-02") == {"Sale Một": 7}                # chép cũng chỉ thành viên, không chép dòng trưởng nhóm
    # trưởng nhóm cùng team không đặt cho nhau
    login(client, "lead.2")
    assert client.get("/api/kpi?ym=2027-01").json()["edit_sales"] == ["Sale Một"]
    r = client.post("/api/kpi", json={"rows": _rows("2027-01", "Sale Trưởng", v=1)}).json()
    assert r["skipped"] == [{"sale": "Sale Trưởng", "ym": "2027-01", "why": LEAD}] and "Sale Trưởng" not in _got("2027-01")
    # chỉ tiêu trưởng nhóm do quản lý đặt — kể cả tháng đã qua (chưa chốt)
    admin = login(client, "admin", "admin-test")
    d = admin.get("/api/kpi?ym=2026-11").json()
    assert d["edit_sales"] is None and d["edit_lock"] is None
    assert admin.post("/api/kpi", json={"rows": _rows("2026-11", "Sale Trưởng", v=20)}).json()["skipped"] == []
    assert _got("2026-11")["Sale Trưởng"] == 20


def test_truong_nhom_khong_sua_thang_da_qua_va_qua_han(client, clock):
    _seed()
    login(client, "lead.1")
    for ym in ("2026-11", "2026-12"):                                        # hôm nay 11/12: tháng 11 đã qua, tháng 12 quá ngày 05
        r = client.post("/api/kpi", json={"rows": _rows(ym, "Sale Một")})
        assert r.status_code == 409, ym
        assert client.post("/api/kpi/copy", json={"from": "2026-10", "to": ym}).status_code == 409
    assert "đã qua" in client.post("/api/kpi", json={"rows": _rows("2026-11", "Sale Một")}).json()["detail"]
    d = client.get("/api/kpi?ym=2026-12").json()
    assert d["edit_sales"] == [] and "Sau ngày 05" in d["edit_lock"]
    assert client.get("/api/kpi/suggest?ym=2026-12").json()["edit_sales"] == []
    r = client.post("/api/kpi", json={"rows": _rows("2026-12", "Sale Một") + _rows("2027-01", "Sale Một")})
    assert r.status_code == 409 and _got("2027-01") == {}                    # một tháng khoá: không lưu dòng nào
    db.set_meta("kpi_total_cfg", json.dumps({"lead_day": 15}))               # ⚙ cho trưởng nhóm đặt tới hết ngày 15
    assert client.post("/api/kpi", json={"rows": _rows("2026-12", "Sale Một")}).status_code == 200
    db.set_meta("kpi_total_cfg", json.dumps({"lead_day": 0}))                # 0 = không giới hạn
    clock.set(datetime(2026, 12, 28, 9, 0))
    assert client.post("/api/kpi", json={"rows": _rows("2026-12", "Sale Một", v=2000)}).status_code == 200
    db.set_meta("kpi_total_cfg", "{}")                                       # mặc định: tới hết ngày 05
    clock.set(datetime(2027, 1, 5, 23, 0))
    assert client.post("/api/kpi", json={"rows": _rows("2027-01", "Sale Một")}).status_code == 200
    assert client.get("/api/kpi?ym=2027-01").json()["edit_lock"] is None
    clock.set(datetime(2027, 1, 6, 8, 0))
    assert client.post("/api/kpi", json={"rows": _rows("2027-01", "Sale Một", v=5)}).status_code == 409
    assert client.post("/api/kpi", json={"rows": _rows("2027-02", "Sale Một", v=5)}).status_code == 200      # tháng sau: được
    assert _got("2027-01") == {"Sale Một": 1000} and _got("2026-12") == {"Sale Một": 2000}
    admin = login(client, "admin", "admin-test")                             # kế toán / BGĐ / quản trị: được sau hạn
    assert admin.post("/api/kpi", json={"rows": _rows("2027-01", "Sale Một", v=5)}).status_code == 200
    assert _got("2027-01") == {"Sale Một": 5}
