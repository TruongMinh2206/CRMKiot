"""Hỗ trợ khách: chi phí × hệ số = doanh thu cần bán; doanh số sau hỗ trợ chỉ tính nhóm hàng đã chọn, trừ hàng trả; quyền xem / sửa."""
from app import db
from conftest import add_user, login


def _seed():
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách Một',1,'Sale A')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(2,'KH2','Khách Hai',1,'Sale B')")
        con.execute("INSERT INTO products(id,code,name,base_price,is_active) VALUES(10,'SP1','MN Trắng Da Dermaxilic',108000,1)")
        inv = [  # id, khách, ngày, dòng hàng [(tên, tiền)]
            (1, 1, "2026-11-30 10:00:00", [("Serum Dermaxilic", 5_000_000)]),                       # trước ngày hỗ trợ → không tính
            (2, 1, "2026-12-02 10:00:00", [("Kem Dermaxilic", 60_000_000), ("Toner Wonder Bath", 9_000_000),
                                           ("Túi Dermaxilic (hàng tặng)", 0)]),                     # chỉ tính dòng Dermaxilic có tiền
            (3, 1, "2026-12-05 10:00:00", [("MN Trắng Da Dermaxilic", 50_000_000)]),
            (4, 2, "2026-12-05 10:00:00", [("Kem Dermaxilic", 70_000_000)]),                        # khách khác
        ]
        for iid, cid, d, lines in inv:
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,?,?,1,0)", (iid, f"HD{iid}", cid, d))
            for n, (pn, amt) in enumerate(lines, 1):
                con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(?,?,?,1,?)", (iid, n, pn, amt))
        con.execute("INSERT INTO returns(id,code,customer_id,return_date,total) VALUES(1,'TH1',1,'2026-12-06 09:00:00',10000000)")
        con.execute("INSERT INTO return_details(return_id,line,product_name,quantity,sub_total) VALUES(1,1,'Kem Dermaxilic',1,10000000)")


BODY = {"kind": "store", "day": "2026-12-01", "owner": "Sale A", "customers": [{"code": "KH1"}],
        "gifts": [{"code": "SP1", "name": "MN Trắng Da Dermaxilic", "qty": 10, "price": 108000}],
        "costs": [{"name": "Tiền xăng xe", "amount": 120000}], "brands": "Dermaxilic"}


def test_doanh_so_sau_ho_tro_va_dat(admin):
    _seed()
    pid = admin.post("/api/pos", json=BODY).json()["id"]
    r = admin.get(f"/api/pos/{pid}").json()
    assert (r["gift_total"], r["cost_total"], r["total"], r["target"]) == (1_080_000, 120_000, 1_200_000, 120_000_000)
    assert r["revenue"] == 60_000_000 + 50_000_000 - 10_000_000          # Dermaxilic từ 01/12, trừ hàng trả
    assert r["status"] == "run" and r["missing"] == 20_000_000
    assert [x["code"] for x in r["lines"]] == ["HD2", "HD3", "TH1"]
    # hạ hệ số → đủ doanh thu cần bán từ hoá đơn HD2 (ngày 02/12)
    assert admin.post("/api/pos", json={**BODY, "id": pid, "factor": 50}).status_code == 200
    r = admin.get(f"/api/pos/{pid}").json()
    assert r["status"] == "done" and r["reached_at"] == "2026-12-02"
    # không chọn nhóm hàng = mọi mặt hàng
    admin.post("/api/pos", json={**BODY, "id": pid, "brands": ""})
    assert admin.get(f"/api/pos/{pid}").json()["revenue"] == 60_000_000 + 9_000_000 + 50_000_000 - 10_000_000


def test_khach_ngoai_kiotviet_va_kiem_tra_du_lieu(admin):
    _seed()
    r = admin.post("/api/pos", json={**BODY, "kind": "gift", "customers": [{"name": "KOC Thu Huyền"}]})
    assert r.status_code == 200
    assert admin.get(f"/api/pos/{r.json()['id']}").json()["revenue"] == 0
    assert admin.post("/api/pos", json={**BODY, "customers": [{"code": "KH999"}]}).status_code == 400
    assert admin.post("/api/pos", json={**BODY, "customers": []}).status_code == 400
    assert admin.post("/api/pos", json={**BODY, "kind": "khac"}).status_code == 400


def test_sale_chi_thay_va_sua_cua_minh(admin, client):
    _seed()
    of_b = admin.post("/api/pos", json={**BODY, "owner": "Sale B", "customers": [{"code": "KH2"}]}).json()["id"]
    of_a = admin.post("/api/pos", json=BODY).json()["id"]
    add_user("sale.a", role="sale", sale_name="Sale A")
    s = login(client, "sale.a")
    ids = {r["id"] for r in s.get("/api/pos").json()["rows"]}
    assert ids == {of_a}
    assert s.get(f"/api/pos/{of_b}").status_code == 403
    assert s.post("/api/pos", json={**BODY, "id": of_a}).status_code == 403          # do quản trị tạo
    assert s.post(f"/api/pos/{of_a}/delete").status_code == 403
    mine = s.post("/api/pos", json=BODY).json()["id"]
    assert s.post(f"/api/pos/{mine}/delete").status_code == 200
