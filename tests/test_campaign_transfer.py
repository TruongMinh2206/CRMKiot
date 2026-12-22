"""Thưởng chiến dịch · chia doanh số: team A chia một phần doanh số Dermaxilic cho khách B — bên chia trừ, bên nhận cộng,
hiện ở cả hai bên (bảng ngoài, chi tiết, bảng xuất). Tên khách giả."""
from app import campaign, db
from conftest import add_user, login


def _seed():
    with db.cursor() as con:
        for cid, code, name, amt in ((1, "KH1", "Khách Một", 538_000_000), (2, "KH2", "Khách Hai", 26_900_000)):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(?,?,?,1,'Sale A')", (cid, code, name))
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,?,'2026-09-01 10:00:00',1,0)",
                        (cid, f"HD{cid}", cid))
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(?,1,'Kem Dermaxilic 50ml',10,?)",
                        (cid, amt))
        con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at) VALUES('Team A',1,'KH1','DER','2026-08-01 03:00:00')")
        con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at) VALUES('Khách B',2,'KH2','DER','2026-08-01 03:00:00')")
        con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at) VALUES('Khách C',3,'KH2','NA','2026-08-01 03:00:00')")


def _der(d, grp):
    return next(r for g in d["groups"] if g["grp"] == grp for r in g["rows"] if r["program"] == "DER")


def test_chia_doanh_so(admin, client):
    _seed()
    assert round(_der(admin.get("/api/campaign").json(), "Team A")["tickets"], 2) == 2.0          # 538 tr = 2 vé
    per = campaign.PROGRAMS["DER"]["per"]
    v = round(0.8 * per)
    add_user("sale.chia", role="sale", sale_name="Sale A")
    assert login(client, "sale.chia").post("/api/campaign/transfer", json={"program": "DER", "from_grp": "Team A", "to_grp": "Khách B",
                                                                           "value": v}).status_code == 403
    a = login(client, "admin", "admin-test")             # cùng một client: đăng nhập lại quản trị
    assert a.post("/api/campaign/transfer", json={"program": "DER", "from_grp": "Team A", "to_grp": "Khách C", "value": v}).status_code == 400
    assert a.post("/api/campaign/transfer", json={"program": "DER", "from_grp": "Team A", "to_grp": "Khách B",
                                                  "value": 600_000_000}).status_code == 400            # quá số đang có
    assert a.post("/api/campaign/transfer", json={"program": "DER", "from_grp": "Team A", "to_grp": "Khách B", "value": v,
                                                  "note": "sếp duyệt"}).status_code == 200
    d = a.get("/api/campaign").json()
    A, B = _der(d, "Team A"), _der(d, "Khách B")
    assert round(A["tickets"], 2) == 1.2 and round(B["tickets"], 2) == 0.9                         # 2 − 0,8 và 0,1 + 0,8
    assert A["transfers"][0]["dir"] == "out" and B["transfers"][0]["other"] == "Team A"
    det = a.get("/api/campaign/detail?grp=Khách B&program=DER").json()
    tr = [x for x in det["rows"] if x["kind"] == "transfer"]
    assert len(tr) == 1 and tr[0]["amt"] == v and "Team A" in tr[0]["pn"]
    rows = campaign.sheet_tables(None)["detail"]
    assert sum(1 for x in rows if x[7] in ("Chia sang", "Nhận từ")) == 2
    # đổi tên team bằng form (dòng cuối của tên cũ) → phiếu chia đi theo tên mới
    e = dict(db.one("SELECT * FROM campaign_entries WHERE grp='Team A'"))
    assert a.post("/api/campaign/entry", json=dict(e, grp="Team A mới")).status_code == 200
    assert round(_der(a.get("/api/campaign").json(), "Team A mới")["tickets"], 2) == 1.2
    tid = db.one("SELECT id FROM campaign_transfers")["id"]
    assert a.post("/api/campaign/transfer", json={"id": tid, "delete": True}).status_code == 200
    assert round(_der(a.get("/api/campaign").json(), "Khách B")["tickets"], 2) == 0.1
