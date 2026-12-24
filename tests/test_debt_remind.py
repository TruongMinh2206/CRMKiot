"""Công nợ · nút "Nhắc nợ": kế toán (quản lý dữ liệu) giao được việc nhắc công nợ cho sale phụ trách khách; việc loại khác
vẫn chỉ trong phạm vi của mình; sale không giao nhắc nợ cho sale khác. Tên giả."""
from app import db
from conftest import add_user, login


def test_ke_toan_nhac_no_cho_sale(client):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH000001','Khách Một',1,'Sale A')")
    add_user("ketoan.demo", role="accountant", dept="KT")
    add_user("sale.nhacno", role="sale", sale_name="Sale B")
    task = {"customer_id": 1, "title": "Nhắc công nợ: Khách Một", "type": "debt", "due_date": "2026-12-23", "assigned_to": "Sale A",
            "auto_key": "debt:1:2026-12"}
    c = login(client, "ketoan.demo")
    r = c.post("/api/tasks", json=task)
    assert r.status_code == 200 and r.json()["id"]
    t = db.one("SELECT assigned_to, type, created_by FROM tasks WHERE auto_key='debt:1:2026-12'")
    assert t["assigned_to"] == "Sale A" and t["type"] == "debt"
    assert c.post("/api/tasks", json=task).json()["id"] in (0, None)                     # tháng này đã có: không tạo trùng
    assert c.post("/api/tasks", json=dict(task, type="call", auto_key=None)).status_code == 200   # kế toán nhắc việc khác cho sale cũng được
    assert login(client, "sale.nhacno").post("/api/tasks", json=dict(task, auto_key="debt:1:x")).status_code == 403
