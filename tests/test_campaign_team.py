"""Thưởng chiến dịch theo team: ngày bắt đầu tính từ 3h sáng; thành viên mua trước ngày bắt đầu được báo (chưa tính), dòng hàng có mã khách để lọc."""
from app import db


def test_bao_dong_hang_truoc_ngay_bat_dau(admin):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Trưởng nhóm',1,'Sale A')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(2,'KH2','Thành viên',1,'Sale A')")
        for iid, cid, d, amt in ((1, 2, "2026-08-20 10:26:00", 25_000_000), (2, 1, "2026-08-24 12:00:00", 10_000_000),
                                 (3, 2, "2026-09-05 15:00:00", 7_000_000), (4, 2, "2026-08-24 02:30:00", 1_000_000),
                                 (5, 1, "2026-08-24 08:00:00", 2_000_000)):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,?,?,1,?)", (iid, f"HD{iid}", cid, d, amt))
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(?,1,'Kem Dermaxilic 50ml',10,?)", (iid, amt))
        for code, mem in (("KH1", ""), ("KH2", "Thành viên")):
            con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,member,program,start_at) VALUES('Team A',1,?,?,'DER','2026-08-24')", (code, mem))
    d = admin.get("/api/campaign/detail?grp=Team A&program=DER").json()
    # bắt đầu 24/08 (dữ liệu cũ chỉ có ngày → tính từ 3h sáng): HD5 08:00 được tính; HD4 02:30 và HD1 ngày 20 thì chưa
    assert sum(x["amt"] for x in d["rows"]) == 19_000_000
    assert {x["cc"] for x in d["rows"]} == {"KH1", "KH2"}
    eid = db.one("SELECT id FROM campaign_entries WHERE customer_code='KH2'")["id"]
    b = d["before"][str(eid)]
    assert (b["n"], b["amount"], b["first_code"], b["start"]) == (2, 26_000_000, "HD1", "2026-08-20 03:00:00")
    assert len(d["before"]) == 1
    # chọn "Tính từ hoá đơn này" → tính đủ
    e = dict(db.one("SELECT * FROM campaign_entries WHERE id=?", (eid,)))
    assert admin.post("/api/campaign/entry", json={**e, "start_at": b["start"].replace(" ", "T")}).status_code == 200
    assert db.one("SELECT start_at FROM campaign_entries WHERE id=?", (eid,))["start_at"] == "2026-08-20 03:00:00"
    d = admin.get("/api/campaign/detail?grp=Team A&program=DER").json()
    assert sum(x["amt"] for x in d["rows"]) == 45_000_000 and d["before"] == {}


def test_ma_hang_khac_khach_dang_mua(admin):
    """Chi tiết chương trình kèm các mã hàng khác khách đang mua (chỉ để xem, không cộng vào chương trình đang mở)."""
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách 1',1,'Sale A')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(1,'HD1',1,'2026-09-01 10:00:00',1,0)")
        for line, pn, q, amt in ((1, 'Kem Dermaxilic 50ml', 10, 5_000_000), (2, 'Tinh Nghệ Nano', 100, 6_000_000), (3, 'Mặt nạ Krlab dưỡng ẩm', 50, 3_000_000)):
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(1,?,?,?,?)", (line, pn, q, amt))
        con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at) VALUES('Khách 1',1,'KH1','DER','2026-08-01')")
    d = admin.get("/api/campaign/detail?grp=Khách 1&program=DER").json()
    assert sum(x["amt"] for x in d["rows"]) == 5_000_000
    assert sorted((x["prog"], x["q"], x["amt"]) for x in d["others"]) == [("NA", 50, 3_000_000), ("NGHE", 100, 6_000_000)]


def test_ca_team_xem_duoc_cua_nhau(admin, client):
    """Thưởng chiến dịch: sale (chỉ xem của mình) thấy được khách của cả team mình, không thấy team khác."""
    from conftest import add_user, login
    with db.cursor() as con:
        con.executemany("INSERT INTO teams(sale,team) VALUES(?,?)", [("Sale A", "Team 1"), ("Sale B", "Team 1"), ("Sale C", "Team 2")])
        for i, s in ((1, "Sale A"), (2, "Sale B"), (3, "Sale C")):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(?,?,?,1,?)", (i, f"KH{i}", f"Khách {i}", s))
            con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at) VALUES(?,?,?,'DER','2026-08-01')", (f"Khách {i}", i, f"KH{i}"))
    add_user("sa", role="sale", sale_name="Sale A")
    c = login(client, "sa")
    assert sorted(g["grp"] for g in c.get("/api/campaign").json()["groups"]) == ["Khách 1", "Khách 2"]
    assert c.get("/api/campaign/detail?grp=Khách 2&program=DER").status_code == 200
    assert c.get("/api/campaign/detail?grp=Khách 3&program=DER").status_code == 403


def test_ma_hang_dang_chay_khop_bang_ngoai(admin):
    """Mã hàng team đang chạy chương trình riêng (vd Nghệ): số trong chi tiết khớp dòng ở bảng ngoài (ngày bắt đầu riêng + dư)."""
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách 1',1,'Sale A')")
        for iid, d, pn, q, amt in ((1, '2026-10-05 10:00:00', 'Tinh Nghệ Nano', 100, 6_000_000), (2, '2026-10-15 10:00:00', 'Tinh Nghệ Nano', 50, 3_000_000),
                                   (3, '2026-10-15 10:00:00', 'Mặt nạ Krlab dưỡng ẩm', 10, 1_000_000)):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,1,?,1,0)", (iid, f"HD{iid}", d))
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(?,1,?,?,?)", (iid, pn, q, amt))
        con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at) VALUES('Khách 1',1,'KH1','NA','2026-10-12')")
        con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at,carry_qty) VALUES('Khách 1',1,'KH1','NGHE','2026-10-02',129)")
    d = admin.get("/api/campaign/detail?grp=Khách 1&program=NA").json()
    nghe = [x for x in d["others"] if x["prog"] == "NGHE"]
    assert d["run"] == ["NGHE"] and sum(x["q"] * x["k"] for x in nghe) == 100 + 50 + 129
    outer = next(r for g in admin.get("/api/campaign").json()["groups"] for r in g["rows"] if r["program"] == "NGHE")
    assert outer["value"] == 279 and outer["entries"][0]["customer_code"] == "KH1"
