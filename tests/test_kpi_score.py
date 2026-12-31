"""KPI chấm điểm: công nợ = 1 − quá hạn / đang nợ (chốt theo ngày, có hạn mức), các phần còn lại từ to-do list. Tên giả."""
from datetime import date, timedelta

from app import db, kpi_score
from conftest import TODAY, add_user, login


def _setup():
    old = (date.today() - timedelta(days=60)).isoformat()
    new = (date.today() - timedelta(days=5)).isoformat()
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Một','Team Một'),('Sale Hai','Team Hai')")
        for cid, sale, debt, d in ((1, "Sale Một", 5_000_000, old), (2, "Sale Một", 2_000_000, new), (3, "Sale Một", 900_000, old),
                                   (4, "Sale Hai", 1_000_000, new)):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,debt) VALUES(?,?,?,1,?,?)", (cid, f"KH{cid}", f"Khách {cid}", sale, debt))
            con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(?,?,?,?,?,1)", (cid, f"HD{cid}", d + "T10:00:00", cid, debt))
        con.execute("INSERT INTO debt_terms(customer_id,days,limit_amount) VALUES(3,30,1000000)")    # quá ngày nhưng chưa vượt hạn mức
        con.execute("INSERT INTO debt_terms(customer_id,days,limit_amount) VALUES(1,NULL,3000000)")  # quá ngày và vượt hạn mức (hạn chung 30 ngày)


def test_kpi_cong_no_va_todo(client):
    _setup()
    assert kpi_score.snapshot(force=True) == 2
    r = {x["sale"]: x for x in db.rows("SELECT * FROM kpi_debt_daily")}
    assert (r["Sale Một"]["owing"], r["Sale Một"]["overdue"]) == (3, 1)                # chỉ KH1 vừa quá 30 ngày vừa vượt hạn mức
    assert (r["Sale Hai"]["owing"], r["Sale Hai"]["overdue"]) == (1, 0)
    admin = login(client, "admin", "admin-test")
    assert admin.post("/api/kpiscore/settings", json={"weights": {"debt": 50, "reply": 20, "teamwork": 20, "list": 20}, "rule": "or"}).status_code == 400
    admin.post("/api/kpiscore/settings", json={"weights": {"debt": 30, "reply": 20, "teamwork": 20, "list": 30}, "rule": "or"})
    kpi_score.snapshot(force=True)
    assert db.one("SELECT overdue FROM kpi_debt_daily WHERE sale='Sale Một'")["overdue"] == 2   # quy tắc "hoặc": quá ngày là tính
    d = TODAY.date().isoformat()
    with db.cursor() as con:
        for item in ("reply_cust", "team_work", "zl_greet"):
            con.execute("INSERT INTO todo_checks(d,sale,item,status,proof) VALUES(?,?,?,'pass','[]')", (d, "Sale Một", item))
    rep = {x["sale"]: x for x in admin.get(f"/api/kpiscore?ym={d[:7]}").json()["rows"]}
    days = len(kpi_score.workdays(TODAY.year, TODAY.month, upto=TODAY.date(), since=kpi_score.started()))
    assert days == 1                                                     # chỉ tính từ ngày bắt đầu dùng (ngày chốt đầu tiên)
    one = rep["Sale Một"]
    assert one["team"] == "Team Một"                                      # tên team không bị phần "Làm việc nhóm" ghi đè
    assert one["debt"] == round((1 - 2 / 3) / days * 100, 1)
    assert one["reply"] == round(100 / days, 1) and one["teamwork"] == round(100 / days, 1) and one["list"] == round(100 / 13 / days, 1)
    assert one["total"] == round((30 * one["debt"] + 20 * one["reply"] + 20 * one["teamwork"] + 30 * one["list"]) / 100, 1)
    det = admin.get("/api/kpiscore/sale?sale=Sale Một&ym=" + d[:7]).json()
    assert det["rows"][-1]["d"] == d and {x["code"] for x in det["overdue_list"]} == {"KH1", "KH3"}
    add_user("sale.2", role="sale", dept="SALE", sale_name="Sale Hai")
    assert {x["sale"] for x in login(client, "sale.2").get(f"/api/kpiscore?ym={d[:7]}").json()["rows"]} == {"Sale Hai"}
    assert client.get("/api/kpiscore/sale?sale=Sale Một").status_code == 404


def test_nhap_han_muc_tu_sheet(client):
    _setup()
    admin = login(client, "admin", "admin-test")
    r = admin.post("/api/debts/terms/import", json={"text": "KH1\t15\t3.000.000\nKH9\t30\t1000\nTiêu đề | x\nKH2\t\t50000000"}).json()
    assert r["updated"] == 2 and r["missing"] == ["KH9"]
    t = db.one("SELECT days, limit_amount FROM debt_terms WHERE customer_id=1")
    assert t["days"] == 15 and t["limit_amount"] == 3_000_000
    t = db.one("SELECT days, limit_amount FROM debt_terms WHERE customer_id=2")
    assert t["days"] is None and t["limit_amount"] == 50_000_000                  # cột ngày trống: không lấy nhầm số tiền làm số ngày


def test_nhap_lich_su_kpi_va_todo(client):
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Một','Team Một')")
    admin = login(client, "admin", "admin-test")
    d = TODAY.date().isoformat()
    r = admin.post("/api/kpiscore/import", json={"rows": [{"d": d, "sale": "Sale Một", "owing": 20, "overdue": 2, "reply": 1, "teamwork": 0.5, "list": 0.9}]}).json()
    assert r == {"ok": True, "debt_days": 1, "part_days": 3}
    assert db.one("SELECT src FROM kpi_debt_daily WHERE d=? AND sale='Sale Một'", (d,))["src"] == "sheet"     # "chốt lần cuối" bỏ dòng sheet
    row = {x["sale"]: x for x in admin.get(f"/api/kpiscore?ym={d[:7]}").json()["rows"]}["Sale Một"]
    assert (row["debt"], row["reply"], row["teamwork"], row["list"]) == (90.0, 100.0, 50.0, 90.0)   # 1 ngày (ngày bắt đầu = ngày nhập)
    t = admin.post("/api/todo/import", json={"rows": [{"d": d, "sale": "Sale Một", "item": "zl_greet", "status": "pass"},
                                                      {"d": d, "sale": "Sale Một", "item": "xx", "status": "pass"}]}).json()
    assert t["imported"] == 1
    admin.post("/api/todo/review", json={"d": d, "sale": "Sale Một", "item": "zl_greet", "status": "fail"})
    assert admin.post("/api/todo/import", json={"rows": [{"d": d, "sale": "Sale Một", "item": "zl_greet", "status": "pass"}]}).json()["kept"] == 1
    add_user("sale.x", role="sale", dept="SALE", sale_name="Sale Một")
    assert login(client, "sale.x").post("/api/kpiscore/import", json={"rows": []}).status_code == 403
    assert client.post("/api/todo/import", json={"rows": []}).status_code == 403


def test_bo_ngay_khong_co_so_lieu(client):
    """Ngày trống hoàn toàn (không chốt công nợ, không to-do, không số từ sheet) không kéo % tháng xuống."""
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Một','Team Một')")
    admin = login(client, "admin", "admin-test")
    d0 = TODAY.date().replace(day=1).isoformat()                       # 01/12: có số; 02/12 → 11/12: trống
    admin.post("/api/kpiscore/import", json={"rows": [{"d": d0, "sale": "Sale Một", "owing": 10, "overdue": 1, "reply": 1, "teamwork": 1, "list": 1}]})
    r = admin.get(f"/api/kpiscore?ym={d0[:7]}").json()
    assert r["base"] == 1 and len(r["no_data"]) == r["elapsed"] - 1
    assert {x["sale"]: x for x in r["rows"]}["Sale Một"]["debt"] == 90.0


def test_khong_cham_kpi_va_gop_nguoi_ban(client):
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Một','Team Một'),('Sale Thử','Team Một')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách 1',1,'Sale Một')")
        con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status,sold_by_name) VALUES(1,'HD1','2026-12-05T10:00:00',1,1000,1,'Sale Nghỉ')")
    admin = login(client, "admin", "admin-test")
    admin.post("/api/kpiscore/settings", json={"weights": {"debt": 30, "reply": 20, "teamwork": 20, "list": 30}, "rule": "and", "exclude": ["Sale Thử"]})
    r = admin.get("/api/kpiscore?ym=2026-12").json()
    assert "Sale Thử" not in [x["sale"] for x in r["rows"]] and "Sale Một" in [x["sale"] for x in r["rows"]] and r["excluded"] == ["Sale Thử"]
    from app import reports
    db.set_meta("sale_map", '{"Sale Nghỉ": "Sale Một"}')
    assert db.one(f"SELECT {reports.inv_seller()} s FROM invoices i")["s"] == "Sale Một"       # hoá đơn của người nghỉ tính cho người nhận
