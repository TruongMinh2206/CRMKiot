"""To-do list sale: sale báo việc của mình (3 ngày gần nhất), trưởng nhóm chấm team mình, quản lý chấm tất cả. Tên giả."""
from app import db
from conftest import TODAY, add_user, login

D = TODAY.date().isoformat()


def test_bao_cao_va_cham_todo(client):
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Trưởng','Team Một'),('Sale Một','Team Một'),('Sale Hai','Team Hai'),('KT Một','Kế toán')")
    add_user("lead.1", role="lead", dept="SALE", sale_name="Sale Trưởng")
    add_user("sale.1", role="sale", dept="SALE", sale_name="Sale Một")
    add_user("sale.2", role="sale", dept="SALE", sale_name="Sale Hai")
    d = login(client, "sale.1").get(f"/api/todo?d={D}").json()
    assert {s["sale"] for s in d["sales"]} == {"Sale Trưởng", "Sale Một"}          # cả team, không có team khác / kế toán
    assert d["me"]["review"] == [] and len(d["items"]) == 13
    r = client.post("/api/todo/report", json={"d": D, "sale": "Sale Một", "item": "zl_greet", "value": 120, "note": "Chào 2 lượt"})
    assert r.json()["check"]["status"] == "sent"
    assert client.post("/api/todo/report", json={"d": D, "sale": "Sale Một", "item": "zl_greet", "proof_add": "https://x.example/a.jpg"}).status_code == 400
    assert client.post("/api/todo/report", json={"d": D, "sale": "Sale Một", "item": "fb_friend", "proof_add": "/api/files/" + "b" * 24 + ".png"}).status_code == 200
    assert client.post("/api/todo/report", json={"d": D, "sale": "Sale Hai", "item": "zl_greet", "value": 5}).status_code == 403
    assert client.post("/api/todo/report", json={"d": "2026-12-01", "sale": "Sale Một", "item": "zl_greet", "value": 5}).status_code == 409  # quá 3 ngày
    assert client.post("/api/todo/review", json={"d": D, "sale": "Sale Một", "item": "zl_greet", "status": "pass"}).status_code == 403    # sale không tự chấm
    login(client, "lead.1")
    assert client.post("/api/todo/review", json={"d": D, "sale": "Sale Hai", "item": "zl_greet", "status": "pass"}).status_code == 403    # team khác
    assert client.post("/api/todo/review", json={"d": D, "sale": "Sale Trưởng", "item": "zl_greet", "status": "pass"}).status_code == 403  # chính mình
    assert client.post("/api/todo/review", json={"d": D, "sale": "Sale Một", "items": ["zl_greet", "fb_friend"], "status": "pass"}).json()["n"] == 2
    assert client.post("/api/todo/review", json={"d": D, "sale": "Sale Một", "item": "call_cust", "status": "fail", "review_note": "Chưa gọi"}).status_code == 200
    rows = {r["item"]: r for r in db.rows("SELECT * FROM todo_checks WHERE sale='Sale Một'")}
    assert rows["zl_greet"]["status"] == "pass" and rows["zl_greet"]["value"] == 120 and rows["call_cust"]["review_note"] == "Chưa gọi"
    client.post("/api/todo/review", json={"d": D, "sale": "Sale Một", "item": "zl_greet", "status": ""})
    assert db.one("SELECT status FROM todo_checks WHERE sale='Sale Một' AND item='zl_greet'")["status"] == "sent"     # bỏ chấm: về chờ soát
    m = login(client, "admin", "admin-test").get(f"/api/todo/month?ym={D[:7]}").json()
    assert m["agg"]["Sale Một"]["fb_friend"]["pass"] == 1 and m["agg"]["Sale Một"]["call_cust"]["fail"] == 1
    assert client.post("/api/todo/items", json={"items": [{"cat": "Chào hàng", "name": "Zalo", "kpi": "50", "auto": "zalo"}]}).json()["items"][0]["kpi"] == 50
    assert login(client, "sale.2").post("/api/todo/items", json={"items": [{"name": "x"}]}).status_code == 403
