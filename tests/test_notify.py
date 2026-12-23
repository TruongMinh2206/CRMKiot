"""Hồ sơ cá nhân + thông báo: tự sửa hồ sơ / ảnh đại diện; được giao việc, lịch phòng họp (báo HCNS), việc nhắc nợ → ghi
thông báo cho người nhận (không ghi cho người thao tác); đánh dấu đã đọc. Tên giả."""
from app import db
from conftest import add_user, login


def test_ho_so_ca_nhan(client):
    add_user("nv.hoso", role="sale", sale_name="Sale Hồ Sơ")
    c = login(client, "nv.hoso")
    assert c.post("/api/me/profile", json={"phone": "0900000000", "email": "sai-email"}).status_code == 400
    assert c.post("/api/me/profile", json={"avatar": "https://x.example/a.jpg"}).status_code == 400
    av = "/api/files/" + "a" * 24 + ".jpg"
    assert c.post("/api/me/profile", json={"phone": "0900000000", "email": "nv@example.com", "avatar": av, "bio": "Sale demo"}).status_code == 200
    p = c.get("/api/me/profile").json()
    assert (p["phone"], p["email"], p["avatar"], p["display_name"]) == ("0900000000", "nv@example.com", av, "nv.hoso")
    assert c.get("/api/me").json()["avatar"] == av


def test_thong_bao(client):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH000001','Khách Một',1,'Sale Nhận')")
    add_user("hc.tb", role="hcns", dept="HCNS", display_name="HCNS Demo")
    add_user("kt.tb", role="accountant", dept="KT", display_name="Kế toán Demo")
    add_user("sale.tb", role="sale", dept="SALE", sale_name="Sale Nhận")
    # kế toán nhắc nợ → sale nhận thông báo
    c = login(client, "kt.tb")
    assert c.post("/api/tasks", json={"customer_id": 1, "title": "Nhắc công nợ: Khách Một", "type": "debt", "assigned_to": "Sale Nhận",
                                      "auto_key": "debt:1:t"}).status_code == 200
    # đặt phòng họp → HCNS nhận thông báo (người đặt không nhận)
    rid = db.one("SELECT id FROM rooms ORDER BY id LIMIT 1")
    assert rid                                                                   # phòng họp mặc định (rooms.seed)
    if rid:
        r = c.post("/api/rooms/book", json={"room_id": rid["id"], "title": "Họp demo", "date": "2027-06-15", "start": "09:00", "end": "10:00"})
        assert r.status_code == 200, r.text
    s = login(client, "sale.tb").get("/api/notif").json()
    assert s["unread"] == 1 and "Nhắc công nợ" in s["rows"][0]["text"] and s["rows"][0]["link"] == "#tasks"
    h = login(client, "hc.tb").get("/api/notif").json()
    if rid:
        assert h["unread"] == 1 and "Họp demo" in h["rows"][0]["text"]
    assert login(client, "kt.tb").get("/api/notif").json()["unread"] == 0          # người thao tác không nhận
    s = login(client, "sale.tb")
    nid = s.get("/api/notif").json()["rows"][0]["id"]
    s.post("/api/notif/read", json={"ids": [nid]})
    assert s.get("/api/notif").json()["unread"] == 0
