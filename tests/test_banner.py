"""Chiến dịch banner: sale thấy cả team, sửa khách mình phụ trách; minh chứng là ảnh đã tải lên; chiến dịch đóng thì chỉ xem.
Tên người / khách là tên giả."""
from app import db
from conftest import add_user, login


def _setup():
    with db.cursor() as con:
        for cid, code, sale in ((1, "KH1", "Sale A"), (2, "KH2", "Sale B"), (3, "KH3", "Sale C")):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(?,?,?,1,?)", (cid, code, "Khách " + code, sale))
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale A','Team Một'),('Sale B','Team Một'),('Sale C','Team Hai')")
    add_user("sale.a", role="sale", dept="SALE", sale_name="Sale A")
    add_user("sale.c", role="sale", dept="SALE", sale_name="Sale C")
    add_user("lead.1", role="lead", dept="SALE", sale_name="Sale B")
    add_user("kho.x", role="kho", dept="KHO")


def test_quyen_va_luong_chien_dich_banner(client):
    _setup()
    L = lambda u, p="secret123": login(client, u, p)                    # noqa: E731
    assert L("sale.a").post("/api/banner/campaign", json={"name": "x"}).status_code == 403
    cid = L("admin", "admin-test").post("/api/banner/campaign", json={"name": "Chiến dịch Hàn Quốc T4"}).json()["id"]
    assert L("kho.x").get("/api/banner").status_code == 403                                       # không có trang
    r = L("sale.a").post("/api/banner/rows", json={"campaign_id": cid, "codes": "KH1\nKH2, KH9"}).json()
    assert r["added"] == 1 and r["denied"] == ["KH2"] and r["missing"] == ["KH9"]                 # khách của sale khác: không thêm
    assert L("sale.a").post("/api/banner/rows", json={"campaign_id": cid, "customer_ids": [1]}).json()["skipped"] == 1
    L("lead.1").post("/api/banner/rows", json={"campaign_id": cid, "codes": "KH2 - Chị Khách Hai - Sale B\nVIP không có mã"})
    L("sale.c").post("/api/banner/rows", json={"campaign_id": cid, "customer_ids": [3]})
    d = L("sale.a").get(f"/api/banner?campaign={cid}").json()
    assert {(x["code"], x["team"], x["can_edit"]) for x in d["rows"]} == {("KH1", "Team Một", True), ("KH2", "Team Một", False)}  # cả team, không thấy team khác
    k1 = next(x["id"] for x in d["rows"] if x["code"] == "KH1")
    k2 = next(x["id"] for x in d["rows"] if x["code"] == "KH2")
    assert L("sale.a").post(f"/api/banner/row/{k2}", json={"sent": True}).status_code == 403        # khách của đồng đội: chỉ xem
    assert L("sale.a").post(f"/api/banner/row/{k1}", json={"proof_add": "https://evil.example/x.jpg"}).status_code == 400
    row = L("sale.a").post(f"/api/banner/row/{k1}", json={"proof_add": "/api/files/" + "a" * 24 + ".jpg"}).json()["row"]
    assert row["sent"] == 1 and len(row["proof"]) == 1                                              # có ảnh = đã gửi content
    assert L("sale.a").post(f"/api/banner/row/{k1}", json={"post_url": "facebook.com/abc"}).status_code == 400
    assert L("sale.a").post(f"/api/banner/row/{k1}", json={"post_url": "https://facebook.com/abc", "note": "Khách đăng tối qua"}).json()["row"]["posted_at"]
    assert L("lead.1").post(f"/api/banner/row/{k1}", json={"note": "Trưởng nhóm sửa được"}).status_code == 200   # trưởng nhóm sửa cả team
    assert L("lead.1").post(f"/api/banner/row/{k1}", json={"sale": "Sale C"}).status_code == 403    # không chuyển ra ngoài team
    csv = L("admin", "admin-test").get(f"/api/banner/export.csv?campaign={cid}").content.decode("utf-8-sig")
    assert "Chiến dịch" not in csv.splitlines()[0] and "https://facebook.com/abc" in csv and csv.count("\n") == 4
    assert L("admin", "admin-test").post("/api/banner/campaign", json={"id": cid, "delete": True}).status_code == 409
    L("admin", "admin-test").post("/api/banner/campaign", json={"id": cid, "name": "Chiến dịch Hàn Quốc T4", "status": "closed"})
    assert L("sale.a").post(f"/api/banner/row/{k1}", json={"note": "x"}).status_code == 409         # đã đóng: chỉ xem
    assert L("sale.a").post("/api/banner/rows", json={"campaign_id": cid, "codes": "KH1"}).status_code == 409


def test_nhap_ca_sheet_cu(client):
    """Nhập cả sheet theo dõi cũ: ghép theo mã, theo tên rút gọn trong đúng sale; khách lặp chỉ bổ sung phần thiếu."""
    _setup()
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(4,'KH4','N7 Vip Chị Hoa Mai Hà Nội - Sale A',1,'Sale A')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(5,'KH5','Chị Hoa Mai Hà Nội 2',1,'Sale C')")
    admin = login(client, "admin", "admin-test")
    cid = admin.post("/api/banner/campaign", json={"name": "Banner HQ"}).json()["id"]
    items = [{"code": "KH1", "name": "Khách KH1", "sale": "Sale A", "sent": 1, "post_url": "https://facebook.com/p/1"},
             {"name": "Hoa Mai Hà Nội", "sale": "Sale A", "sent": 1},                 # tên rút gọn, đúng một khách của Sale A
             {"name": "Người Ngoài", "sale": "Sale B", "sent": 0, "post_url": "khong-phai-link"},
             {"name": "Khách", "sale": "Sale A"},                                     # một từ: không ghép theo tên
             {"code": "KH1", "name": "Khách KH1", "sale": "Sale A"},                  # lặp
             {"code": "KH99", "name": "Mã lạ", "sale": "Sale A"}]
    assert login(client, "sale.a").post("/api/banner/import", json={"campaign_id": cid, "items": items}).status_code == 403
    admin = login(client, "admin", "admin-test")
    dry = admin.post("/api/banner/import", json={"campaign_id": cid, "items": items, "dry": True}).json()
    assert dry["added"] == 5 and admin.get(f"/api/banner?campaign={cid}").json()["rows"] == []
    r = admin.post("/api/banner/import", json={"campaign_id": cid, "items": items}).json()
    assert (r["added"], r["by_code"], r["by_name"], r["outside"], r["dup"], r["missing"]) == (5, 1, 1, 3, 1, ["KH99"])
    rows = {x["name"]: x for x in admin.get(f"/api/banner?campaign={cid}").json()["rows"]}
    assert rows["N7 Vip Chị Hoa Mai Hà Nội - Sale A"]["code"] == "KH4" and rows["N7 Vip Chị Hoa Mai Hà Nội - Sale A"]["sent"] == 1
    assert rows["Khách KH1"]["post_url"] and rows["Người Ngoài"]["post_url"] == "" and rows["Người Ngoài"]["sale"] == "Sale B"
    again = admin.post("/api/banner/import", json={"campaign_id": cid, "items": [dict(items[2], sent=1)] + items}).json()
    assert again["added"] == 0 and again["updated"] == 1                              # nhập lại không tạo trùng
