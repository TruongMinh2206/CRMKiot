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


def test_sua_tay_phai_dien_du(admin):
    """Sửa chân dung trên CRM: thiếu mục bắt buộc (kể cả từng câu hỏi con) thì không lưu; mục tuỳ chọn (MST, email, ghi chú…) để trống được."""
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH000001','Khách Một',1,'Sale A')")
    m = admin.get("/api/care/meta").json()
    full = {}
    for k in m["pf_req"]:
        q = m["pf_q"].get(k)
        full[k] = "\n".join(f"{i + 1}. trả lời {i + 1}" for i in range(len(q))) if q else "có"
    part = dict(full, debt="1. Hạn mức 1 tỷ\n3. Hàng tuần", group="")
    r = admin.post("/api/care/profiles", json={"code": "KH000001", "data": part})
    assert r.status_code == 400 and r.json()["detail"].startswith("Còn 8 ô")          # nhóm khách + 7 câu công nợ thiếu
    personal = dict(full, birth="", age="", gender="", email="", tax="", company="", note="")   # thông tin cá nhân: không bắt buộc
    assert admin.post("/api/care/profiles", json={"code": "KH000001", "data": personal}).status_code == 200
    assert not {"birth", "age", "gender", "email", "tax", "company", "note"} & set(m["pf_req"])
