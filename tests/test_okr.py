"""OKR: chu kỳ → mục tiêu công ty / phòng ban → KR (tự lấy số CRM hoặc nhập tay) → check-in; quyền sửa và ẩn số doanh số."""
from datetime import date

from app import db, work
from conftest import add_user, login

T = date.today().isoformat()


def _cycle(c):
    r = c.post("/api/okr/cycle", json={"name": "Quý thử", "start": T[:8] + "01", "end": T[:4] + "-12-31"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_okr_luong_chinh_va_quyen(admin, client):
    add_user("tp.kho", role="head", dept="KHO", display_name="TP Kho")
    add_user("nv.kho", role="kho", dept="KHO", display_name="NV Kho")
    add_user("hc.a", role="hcns", dept="HCNS", display_name="HCNS A")
    work._people_cache[1] = None
    with db.cursor() as con:
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(1,'HD1',1,?,1,600,'Sale A')", (T + " 10:00:00",))
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(2,'HD2',2,?,1,400,'Sale B')", (T + " 11:00:00",))
        con.execute("INSERT INTO pack_scans(code,step,username,at) VALUES('HD1','packed','nv.kho',?)", (T + " 09:00:00",))

    assert login(client, "tp.kho").post("/api/okr/cycle", json={"name": "x", "start": T, "end": T}).status_code == 403
    adm = lambda: login(client, "admin", "admin-test")          # một client dùng chung: đăng nhập lại khi đổi người
    admin = adm()
    cid = _cycle(admin)
    co = admin.post("/api/okr/objective", json={"cycle_id": cid, "level": "company", "title": "Tăng trưởng bền vững", "kind": "committed"}).json()["id"]
    admin.post("/api/okr/kr", json={"obj_id": co, "title": "Doanh số đạt 2.000", "metric": "revenue", "start": 0, "target": 2000})
    admin.post("/api/okr/kr", json={"obj_id": co, "title": "Doanh số Sale A đạt 600", "metric": "revenue", "params": {"sales": ["Sale A"]}, "target": 600})

    tp = login(client, "tp.kho")
    assert tp.post("/api/okr/objective", json={"cycle_id": cid, "level": "company", "title": "x"}).status_code == 403
    assert tp.post("/api/okr/objective", json={"cycle_id": cid, "level": "dept", "dept": "HCNS", "title": "x"}).status_code == 403
    ko = tp.post("/api/okr/objective", json={"cycle_id": cid, "level": "dept", "dept": "KHO", "title": "Giao hàng nhanh", "parent_id": co}).json()["id"]
    k1 = tp.post("/api/okr/kr", json={"obj_id": ko, "title": "Đơn đóng đạt 4", "metric": "pack_orders", "target": 4, "owner": "nv.kho"}).json()["id"]
    k2 = tp.post("/api/okr/kr", json={"obj_id": ko, "title": "Sai sót còn 0", "metric": "manual", "start": 10, "target": 0, "unit": "lỗi"}).json()["id"]

    nv = login(client, "nv.kho")                       # người phụ trách KR check-in được KR của mình, không sửa được mục tiêu
    assert nv.post(f"/api/okr/kr/{k1}/checkin", json={"confidence": 8, "note": "ổn"}).status_code == 200
    assert nv.post(f"/api/okr/kr/{k2}/checkin", json={"value": 5, "confidence": 6}).status_code == 403
    assert nv.post("/api/okr/kr", json={"id": k1, "title": "x", "target": 1}).status_code == 403
    assert login(client, "tp.kho").post(f"/api/okr/kr/{k2}/checkin", json={"value": 4, "confidence": 4}).status_code == 200

    d = adm().get("/api/okr").json()
    O = {o["id"]: o for o in d["objectives"]}
    krs = {k["title"]: k for k in O[co]["krs"]}
    assert krs["Doanh số đạt 2.000"]["current"] == 1000 and krs["Doanh số đạt 2.000"]["pct"] == 50
    assert krs["Doanh số Sale A đạt 600"]["pct"] == 100
    kk = {k["id"]: k for k in O[ko]["krs"]}
    assert (kk[k1]["current"], kk[k1]["pct"], kk[k1]["confidence"]) == (1, 25, 8)
    assert (kk[k2]["current"], kk[k2]["pct"]) == (4, 60)          # giảm từ 10 xuống 0: còn 4 → 60%
    assert O[ko]["parent_id"] == co and O[ko]["pct"] == 42.5 and d["summary"]["risk"] == 1

    h = login(client, "hc.a").get("/api/okr").json()   # không xem doanh số: thấy %, không thấy số
    kr = next(k for o in h["objectives"] for k in o["krs"] if k["title"] == "Doanh số đạt 2.000")
    assert kr["hidden"] and kr["current"] is None and kr["pct"] == 50
    assert all(not o["can_edit"] for o in h["objectives"])
    assert login(client, "hc.a").get(f"/api/okr/kr/{k2}/history").json()["rows"][0]["value"] == 4

    assert adm().post("/api/okr/objective", json={"id": ko, "delete": True}).status_code == 200
    assert db.one("SELECT COUNT(*) n FROM okr_krs WHERE obj_id=?", (ko,))["n"] == 0
