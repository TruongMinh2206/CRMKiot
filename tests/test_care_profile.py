"""Chân dung khách: danh sách câu hỏi con gửi kèm meta; nhập từ sheet — mặc định ô trống giữ dữ liệu cũ, replace=true thay hẳn. Tên giả."""
import json

from app import db


def test_nhap_chan_dung_thay_han(admin):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH000001','Khách Một',1,'Sale A')")
    m = admin.get("/api/care/meta").json()
    assert len(m["pf_q"]["goods"]) == 8 and len(m["pf_q"]["debt"]) == 9 and any(k == "handover" for k, _, _ in m["pf"])
    row = {"code": "KH000001", "data": {"group": "VIP", "note": "ghi chú cũ", "care": "Sale bàn giao lệch cột"}}
    assert admin.post("/api/care/profiles/import", json={"rows": [row]}).json()["saved"] == 1
    admin.post("/api/care/profiles/import", json={"rows": [{"code": "KH000001", "data": {"group": "VVIP", "note": ""}}]})
    d = json.loads(db.one("SELECT data FROM cust_profiles WHERE code='KH000001'")["data"])
    assert d["group"] == "VVIP" and d["note"] == "ghi chú cũ"                     # ô trống không ghi đè
    admin.post("/api/care/profiles/import", json={"replace": True, "rows": [{"code": "KH000001", "data": {
        "group": "VVIP", "goods": "1. Lấy luôn\n2. Độc quyền", "handover": "Sale B"}}]})
    d = json.loads(db.one("SELECT data FROM cust_profiles WHERE code='KH000001'")["data"])
    assert d["note"] == "" and d["care"] == "" and d["goods"].startswith("1. Lấy luôn") and d["handover"] == "Sale B"   # thay hẳn
