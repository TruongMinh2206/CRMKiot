"""Thưởng chiến dịch: cùng khách + cùng chương trình + cùng ngày bắt đầu chỉ được tính một lần (dòng trùng báo để xoá,
không cộng thêm); không cho thêm đăng ký trùng. Tên khách giả."""
from app import db


def _seed():
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách Một',1,'Sale A')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(1,'HD1',1,'2026-09-01 10:00:00',1,0)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(1,1,'Kem Dermaxilic 50ml',10,5000000)")
        for grp, stt in (("Nhóm Một", 1), ("Nhóm Một", 1), ("Tên Khác Của Khách", 1)):      # 3 dòng cùng một đăng ký
            con.execute("INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at) VALUES(?,?,'KH1','DER','2026-08-01 03:00:00')",
                        (grp, stt))


def test_dang_ky_trung_chi_tinh_mot_lan(admin):
    _seed()
    d = admin.get("/api/campaign").json()
    der = [(g["grp"], r) for g in d["groups"] for r in g["rows"] if r["program"] == "DER"]
    vals = {grp: r["amount"] for grp, r in der}
    assert vals == {"Nhóm Một": 5000000, "Tên Khác Của Khách": 0}               # không còn tính 3 lần
    dups = [e["dup"] for _, r in der for e in r["entries"] if e["dup"]]
    assert dups == ["Nhóm Một (STT 1)", "Nhóm Một (STT 1)"]
    det = admin.get("/api/campaign/detail?grp=Nhóm Một&program=DER").json()
    assert sum(x["amt"] for x in det["rows"]) == 5000000


def test_khong_cho_them_trung(admin):
    _seed()
    body = {"grp": "Nhóm Ba", "customer_code": "KH1", "program": "DER", "start_at": "2026-08-01"}
    r = admin.post("/api/campaign/entry", json=body)
    assert r.status_code == 409 and "Nhóm Một" in r.json()["detail"]
    assert admin.post("/api/campaign/entry", json=dict(body, start_at="2026-08-15")).status_code == 200   # khác ngày bắt đầu: được
    e = dict(db.one("SELECT * FROM campaign_entries WHERE grp='Nhóm Một' ORDER BY id LIMIT 1"))
    assert admin.post("/api/campaign/entry", json=dict(e, note="sửa ghi chú")).status_code == 200      # sửa dòng gốc vẫn được
