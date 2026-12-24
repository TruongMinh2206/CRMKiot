"""Việc cần làm hôm nay: gom việc được giao / nhắc, to-do chưa báo, sinh nhật khách, Hỗ trợ khách (lịch hôm nay + sắp hết hạn
chưa đạt), đề xuất bị trả lại; kế toán nhắc việc cho sale → sale thấy ngay và có thông báo. Tên giả. Hôm nay cố định 11/12/2026."""
import json
from datetime import date

import pytest

from app import db, extras, pos, reports

from conftest import add_user, login


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 11)
    for mod in (reports, extras, pos):
        monkeypatch.setattr(mod, "date", D)


def _seed():
    add_user("sale.ib", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("kt.ia", role="accountant", dept="KT", display_name="Kế toán A")
    cost = json.dumps([{"name": "Xăng xe", "amount": 100000}])
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale B','Nam')")
        for cid, bd in ((1, "1990-12-11"), (2, "1985-12-13"), (3, "1992-12-20")):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,birth_date,contact_number) VALUES(?,?,?,1,'Sale B',?,'0900000000')",
                        (cid, f"KH{cid}", f"Khách {cid}", bd))
        con.execute("INSERT INTO todo_checks(d,sale,item,status) VALUES('2026-12-11','Sale B','zl_greet','sent'),('2026-12-11','Sale B','fb_friend','pass')")
        for day, end, owner in (("2026-12-11", "", "sale b"), ("2026-11-20", "2026-12-15", "Sale B"), ("2026-11-20", "2027-01-30", "Sale B"),
                                ("2026-12-11", "", "Người khác")):
            con.execute("INSERT INTO pos_support(kind,day,end_day,owner,customers,gifts,costs,factor) VALUES('store',?,?,?,'[{\"code\":\"KH1\",\"name\":\"Khách 1\"}]','[]',?,100)",
                        (day, end, owner, cost))
        for title, due in (("Gọi lại khách cũ", "2026-12-09"), ("Hỏi giá khách", "2026-12-11"), ("Gửi mẫu", "2026-12-20")):
            con.execute("INSERT INTO tasks(title,type,due_date,assigned_to,status,created,created_by) VALUES(?, 'call', ?, 'Sale B', 'open', '', 'Sale B')",
                        (title, due))
        con.execute("INSERT INTO rq_requests(code,grp,title,status,created_by,created,updated) VALUES('DX-00009','truc_tiep','Xin hỗ trợ khách','returned','sale.ib','','')")


def test_viec_can_lam_gom_cac_nguon(client):
    _seed()
    d = login(client, "sale.ib").get("/api/tasks/today").json()
    assert [t["title"] for t in d["tasks"]] == ["Gọi lại khách cũ", "Hỏi giá khách", "Gửi mẫu"] and d["tasks"][0]["overdue"]
    assert d["todo"]["left"] == d["todo"]["total"] - 2                      # đã báo 2 việc
    assert [(b["name"], b["days"]) for b in d["birthdays"]] == [("Khách 1", 0), ("Khách 2", 2)]   # sinh nhật 20/12 chưa hiện
    assert len(d["pos_today"]) == 1 and d["pos_today"][0]["kind_vn"] == "Đi điểm bán"            # tên người phụ trách khác hoa thường vẫn khớp
    assert [(p["end_day"], p["days_left"], p["missing"]) for p in d["pos_soon"]] == [("2026-12-15", 4, 10_000_000)]
    assert [r["code"] for r in d["rq_back"]] == ["DX-00009"] and d["rq_wait"] == 0
    # quá hạn + hôm nay (2) · to-do còn việc (1) · sinh nhật hôm nay (1) · hỗ trợ hôm nay (1) · sắp hết hạn (1) · đề xuất trả lại (1)
    assert d["count"] == 7 and not d["can_assign"]
    key = d["birthdays"][0]["key"]
    assert client.post("/api/tasks/auto_done", json={"key": key, "title": "Chúc sinh nhật Khách 1"}).status_code == 200
    assert [b["name"] for b in client.get("/api/tasks/today").json()["birthdays"]] == ["Khách 2"]
    assert client.post("/api/tasks/auto_done", json={"key": "x:1"}).status_code == 400
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,birth_date) VALUES(50,'KH50','Khách người khác',1,'Sale Z','1990-12-11')")
    assert client.post("/api/tasks/auto_done", json={"key": "bd:50:2026-12-11"}).status_code == 403   # khách của sale khác


def test_ke_toan_nhac_viec_cho_sale(client):
    _seed()
    login(client, "kt.ia")
    assert "Sale B" in [p["value"] for p in client.get("/api/tasks/people").json()["people"]]
    r = client.post("/api/tasks", json={"title": "Đối chiếu công nợ khách 1", "type": "debt", "due_date": "2026-12-11", "assigned_to": "Sale B"})
    assert r.status_code == 200
    r = client.post("/api/tasks", json={"title": "Gửi lại báo giá", "type": "other", "due_date": "2026-12-12", "assigned_to": "Sale B"})
    assert r.status_code == 200                                              # nhắc việc bất kỳ, không chỉ công nợ
    k = client.get("/api/tasks/today").json()
    assert k["can_assign"] and [t["title"] for t in k["sent"]] == ["Đối chiếu công nợ khách 1", "Gửi lại báo giá"]
    n = db.rows("SELECT text, link FROM notifications WHERE username='sale.ib' ORDER BY id")
    assert len(n) == 2 and "Kế toán A giao việc cho bạn: Đối chiếu công nợ khách 1" in n[0]["text"] and n[0]["link"] == "#tasks"
    own = client.post("/api/tasks", json={"title": "Việc của kế toán", "type": "other", "due_date": "2026-12-11"}).json()["id"]
    assert client.post("/api/tasks", json={"id": own, "title": "Việc của kế toán", "type": "other", "due_date": "2026-12-11",
                                           "assigned_to": "Sale B"}).status_code == 200            # giao lại việc của mình cho sale
    d = login(client, "sale.ib").get("/api/tasks/today").json()
    assert {"Đối chiếu công nợ khách 1", "Việc của kế toán"} <= {t["title"] for t in d["tasks"]}


def test_sale_khong_giao_viec_cho_nguoi_khac(client):
    _seed()
    add_user("sale.ic", role="sale", dept="SALE", sale_name="Sale C")
    login(client, "sale.ib")
    r = client.post("/api/tasks", json={"title": "Việc của C", "type": "call", "due_date": "2026-12-11", "assigned_to": "Sale C"})
    assert r.status_code == 403
