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
    assert d["me"]["review"] == [] and len(d["items"]) == 15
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


def test_anh_nhieu_va_kpi_zalo(client):
    """Tải nhiều ảnh minh chứng lưu một lần; KPI "Zalo cá nhân" là 50 khách (sửa cả danh sách việc đã lưu ghi 99)."""
    import json
    from app import main_auth
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Một','Team Một')")
    add_user("sale.1", role="sale", dept="SALE", sale_name="Sale Một")
    c = login(client, "sale.1")
    urls = ["/api/files/" + ch * 24 + ".jpg" for ch in "cde"]
    r = c.post("/api/todo/report", json={"d": D, "sale": "Sale Một", "item": "zl_greet", "proof_add": urls})
    assert r.json()["check"]["proof"] == urls
    assert c.post("/api/todo/report", json={"d": D, "sale": "Sale Một", "item": "zl_greet", "proof_add": urls[:1] + ["/x.jpg"]}).status_code == 400
    assert next(i for i in c.get(f"/api/todo?d={D}").json()["items"] if i["k"] == "zl_greet")["kpi"] == 50
    with db.cursor() as con:
        con.execute("DELETE FROM meta WHERE key='todo_zl50_v1'")
        con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('todo_items',?)",
                    (json.dumps([{"k": "zl_greet", "name": "Zalo cá nhân", "kpi": 99}, {"k": "fb_friend", "name": "FB", "kpi": 99}]),))
    main_auth.seed_roles()
    its = json.loads(db.get_meta("todo_items"))
    assert [i["kpi"] for i in its] == [50, 99]                    # chỉ sửa việc Zalo cá nhân


def test_truong_nhom_tu_dat(client, monkeypatch):
    """Trưởng nhóm sale chấm thành viên team; to-do của trưởng nhóm tự ĐẠT (từ LEAD_AUTO_FROM), tính cả vào KPI chấm điểm."""
    from app import kpi_score, todo
    monkeypatch.setattr(todo, "LEAD_AUTO_FROM", "2026-12-01")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Trưởng','Team Một'),('Sale Một','Team Một')")
    add_user("lead.1", role="lead", dept="SALE", sale_name="Sale Trưởng")
    add_user("sale.1", role="sale", dept="SALE", sale_name="Sale Một")
    c = login(client, "lead.1")
    d = c.get(f"/api/todo?d={D}").json()
    assert d["auto"] == ["Sale Trưởng"] and d["me"]["review"] == ["Sale Một"]
    assert {v["status"] for v in d["checks"]["Sale Trưởng"].values()} == {"pass"} and len(d["checks"]["Sale Trưởng"]) == 15
    assert "Sale Một" not in d["checks"]
    assert c.post("/api/todo/review", json={"d": D, "sale": "Sale Một", "item": "zl_greet", "status": "fail"}).status_code == 200
    assert login(client, "admin", "admin-test").post("/api/todo/review", json={"d": D, "sale": "Sale Trưởng", "item": "zl_greet",
                                                                                "status": "fail"}).status_code == 409
    m = client.get(f"/api/todo/month?ym={D[:7]}").json()
    assert m["agg"]["Sale Trưởng"]["zl_greet"]["pass"] == 10              # 1–11/12 trừ Chủ nhật 6/12
    assert m["agg"]["Sale Một"]["zl_greet"] == {"pass": 0, "fail": 1, "sent": 0}
    D2, _ = kpi_score.daily(["Sale Trưởng", "Sale Một"], 2026, 12)
    assert D2["Sale Trưởng"][D]["list"] == 1 and D2["Sale Trưởng"][D]["reply"] == 1 and D2["Sale Một"][D]["list"] == 0
    monkeypatch.setattr(todo, "LEAD_AUTO_FROM", "2026-12-12")            # ngày trước mốc: giữ nguyên như cũ
    assert login(client, "lead.1").get(f"/api/todo?d={D}").json()["auto"] == []
