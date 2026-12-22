"""Kho: tồn theo từng kho; quét mã hoá đơn khi đóng hàng / giao vận chuyển, báo cáo số đơn và khoảng lâu không quét."""
from app import db, kho
from conftest import add_user, login


def _stock():
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name,unit,cost,is_active,on_hand) VALUES(1,'SP1','Kem A','hộp',100,1,7)")
        con.execute("INSERT INTO products(id,code,name,unit,cost,is_active,on_hand) VALUES(2,'SP2','Kem B','hộp',50,1,0)")
        con.executemany("INSERT INTO product_stock(product_id,branch_id,branch_name,on_hand,reserved,cost) VALUES(?,?,?,?,?,?)",
                        [(1, 10, 'Kho Hà Nội', 5, 1, 100), (1, 20, 'Kho HCM', 2, 0, 100), (2, 10, 'Kho Hà Nội', 0, 0, 50)])
        con.execute("INSERT INTO product_batches(batch_id,product_id,batch_name,expire_date,on_hand,branch_id) VALUES(1,1,'L1','2027-03-01',5,10)")


def test_ton_theo_kho(admin):
    _stock()
    d = admin.get("/api/kho/stock").json()
    assert [(b["name"], b["n"], b["value"]) for b in d["branches"]] == [("Kho HCM", 1, 200), ("Kho Hà Nội", 1, 500)]
    assert [(r["code"], r["by"], r["total"]) for r in d["rows"]] == [("SP1", {"10": 5, "20": 2}, 7)]     # SP2 hết hàng: ẩn
    one = admin.get("/api/kho/stock?branch=10").json()["rows"][0]
    assert (one["qty"], one["reserved"], one["value"], one["expire"]) == (5, 1, 500, "2027-03-01")
    assert len(admin.get("/api/kho/stock?only=0").json()["rows"]) == 2
    assert admin.get("/api/kho/stock/export?branch=10").status_code == 200


def test_quet_dong_hang_va_bao_cao(admin, client):
    add_user("kho.a", role="kho", dept="KHO", display_name="Kho A")
    add_user("kho.lead", role="leader_kho", dept="KHO", display_name="Leader Kho")
    add_user("sale1", role="sale", dept="SALE", sale_name="Sale 1")
    with db.cursor() as con:
        con.execute("INSERT INTO invoices(id,code,purchase_date,customer_name,total,status,delivery_code) VALUES(1,'HD001','2026-12-17 08:00:00','Khách 1',500,1,'GH1')")
        con.execute("INSERT INTO invoices(id,code,purchase_date,customer_name,total,status,delivery_code) VALUES(2,'HD002','2026-12-17 08:10:00','Khách 2',300,1,'GH2')")
    c = login(client, "kho.a")
    r = c.post("/api/kho/pack/scan", json={"code": " hd001 ", "step": "packed"})
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["ok"] and r["code"] == "HD001" and r["inv"]["customer_name"] == "Khách 1"
    dup = c.post("/api/kho/pack/scan", json={"code": "HD001", "step": "packed"}).json()
    assert not dup["ok"] and "Kho A" in dup["msg"]                                   # quét trùng: báo ai đã quét
    assert c.post("/api/kho/pack/scan", json={"code": "HD999", "step": "shipped"}).json()["warn"]   # chưa đóng, chưa đồng bộ
    day = c.get("/api/kho/pack/day").json()
    assert day["mine"] == {"packed": 1, "shipped": 1} and not day["mgr"]
    # giờ quét cố định để kiểm tra nhịp đóng và khoảng lâu không quét
    with db.cursor() as con:
        con.execute("DELETE FROM pack_scans")
        for code, at in (("A1", "2026-12-17 08:00:00"), ("A2", "2026-12-17 08:06:00"), ("A3", "2026-12-17 08:10:00"), ("A4", "2026-12-17 09:30:00")):
            con.execute("INSERT INTO pack_scans(code,step,username,at) VALUES(?,'packed','kho.a',?)", (code, at))
        con.execute("INSERT INTO pack_scans(code,step,username,at) VALUES('HD001','packed','kho.a','2026-12-17 10:00:00')")
    rep = login(client, "kho.lead").get("/api/kho/pack/report?from_d=2026-12-17&to_d=2026-12-17").json()
    p = rep["people"][0]
    assert rep["mgr"] and (p["packed"], p["pace"]) == (5, 6.0)                        # nhịp: trung vị của 6, 4, 30 phút
    assert [g["min"] for g in p["gaps"]] == [80]                                       # 08:10 → 09:30
    assert [m["code"] for m in rep["missing"]] == ["HD002"]                            # HĐ có giao hàng chưa quét đóng
    own = login(client, "kho.a").get("/api/kho/pack/report?from_d=2026-12-17&to_d=2026-12-17").json()
    assert not own["mgr"] and own["missing"] == [] and [x["username"] for x in own["people"]] == ["kho.a"]
    assert login(client, "sale1").get("/api/kho/pack/day").status_code == 403         # không có trang Đóng hàng


def test_nhip_va_khoang_lau():
    pace, gaps = kho._gaps(["2026-12-17 08:00:00", "2026-12-17 08:02:00", "2026-12-17 09:00:00", "2026-12-18 08:00:00"])
    assert pace == 2.0 and [g["min"] for g in gaps] == [58]                            # khác ngày: không tính
