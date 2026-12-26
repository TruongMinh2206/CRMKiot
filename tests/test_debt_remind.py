"""Công nợ · nhắc công nợ. Tên giả.
- Nút "Nhắc nợ": kế toán (quản lý dữ liệu) giao được việc nhắc công nợ cho sale phụ trách khách; việc loại khác vẫn chỉ trong phạm vi
  của mình; sale không giao nhắc nợ cho sale khác.
- Nhắc công nợ tự động (debt_remind.py): CRM tự tạo việc "Nhắc công nợ" trong Việc cần làm của sale phụ trách khi khách nợ quá hạn
  (sale không có tài khoản CRM → người nhận mặc định, chưa chọn thì không tạo); mỗi khách 1 việc đang mở, mỗi tháng tối đa 1 việc;
  khách hết nợ quá hạn thì tự đóng; người nhận đổi / việc nằm ở tên không ai thấy thì chuyển sang người nhận hiện tại; chỉ tài khoản có
  trang Công việc nhận việc; bắt đầu từ 25/12/2026; tắt / bản thử / quyền; gợi ý công nợ biết khách đã có việc."""
import json
import time
from datetime import date, datetime

import pytest

from app import backup, config, db, debt_remind, extras, live, reports, sync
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


# ---------------------------------------------------------------------------
# Nhắc công nợ tự động
# ---------------------------------------------------------------------------
@pytest.fixture()
def day(monkeypatch, clock):
    """Hôm nay (mặc định 05/01/2027, sau ngày bắt đầu tự nhắc) — đổi bằng day(date(...)); giờ CRM theo đó là 9h sáng."""
    box = {}

    class D(date):
        @classmethod
        def today(cls):
            return box["d"]
    for mod in (reports, extras, debt_remind):
        monkeypatch.setattr(mod, "date", D)

    def set_day(d):
        box["d"] = d
        clock.set(datetime(d.year, d.month, d.day, 9, 0))
    set_day(date(2027, 1, 5))
    return set_day


def _seed():
    """Hạn nợ chung 30 ngày. Tới 05/01/2027: khách 1 (Sale A), 2 (chưa gán sale), 4 (sale đã khoá tài khoản, ngừng mua > 60 ngày),
    5 (tên sale trên KiotViet dư dấu cách) nợ quá hạn; khách 3 (Sale A) còn trong hạn."""
    add_user("sale.a", role="sale", dept="SALE", sale_name="Sale A", display_name="Sale A")
    add_user("sale.c", role="sale", dept="SALE", sale_name="Sale C", display_name="Sale C")
    add_user("kt.b", role="accountant", dept="KT", display_name="Kế toán B")
    add_user("sale.nghi", role="sale", dept="SALE", sale_name="Sale Nghỉ")
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='sale.nghi'")
        for cid, sale, debt, d in ((1, "Sale A", 5_000_000, "2026-11-20"), (2, None, 3_000_000, "2026-11-01"),
                                   (3, "Sale A", 2_000_000, "2026-12-28"), (4, "Sale Nghỉ", 1_000_000, "2026-10-01"),
                                   (5, "Sale C ", 1_500_000, "2026-11-15")):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,debt) VALUES(?,?,?,1,?,?)", (cid, f"KH{cid}", f"Khách {cid}", sale, debt))
            con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(?,?,?,?,?,1)",
                        (cid, f"HD{cid}", d + "T10:00:00", cid, debt))


def _summary(c):
    return c.get(f"/api/debts/remind?_={time.time_ns()}").json()          # bỏ qua bộ nhớ đệm báo cáo _RC


def _tasks():
    return {r["customer_id"]: r for r in db.rows("SELECT * FROM tasks ORDER BY id")}


def test_tu_tao_viec_cho_sale_phu_trach(client, day):
    _seed()
    r = debt_remind.run(auto=True)
    assert (r["created"], r["closed"], r["skipped"]) == (2, 0, None)          # khách 2, 4 chưa có người nhận: chưa tạo
    t = _tasks()
    assert set(t) == {1, 5}
    one = t[1]
    assert (one["title"], one["type"], one["status"], one["assigned_to"], one["due_date"], one["auto_key"], one["created_by"],
            one["created"], one["priority"]) == ("Nhắc công nợ: Khách 1", "debt", "open", "Sale A", "2027-01-05", "debt:1:2027-01",
                                                 "CRM tự động", "2027-01-05T09:00", 1)
    assert t[5]["assigned_to"] == "Sale C"                                      # "Sale C " trên KiotViet vẫn khớp tài khoản Sale C
    ev = live._events[-1]
    assert ev["area"] == "tasks" and not ev["text"] and not ev["notify"]       # chỉ báo trang đang mở, không chuông / không đẩy
    assert db.one("SELECT COUNT(*) n FROM notifications")["n"] == 0
    d = login(client, "sale.a").get("/api/tasks/today").json()
    assert [(x["title"], x["today"]) for x in d["tasks"]] == [("Nhắc công nợ: Khách 1", True)]
    assert [x["title"] for x in login(client, "sale.c").get("/api/tasks/today").json()["tasks"]] == ["Nhắc công nợ: Khách 5"]
    k = login(client, "kt.b").get("/api/tasks/today").json()
    assert k["tasks"] == [] and k["sent"] == []                                 # việc CRM tạo không nằm ở "Việc bạn đã nhắc / giao" của ai
    s = _summary(client)
    assert (s["on"], s["started"], s["overdue"], s["open"], s["no_owner"], s["to"], s["can_edit"]) == (True, True, 4, 2, 2, "", True)
    assert s["unmatched"] == [{"sale": "(Chưa gán)", "n": 1}, {"sale": "Sale Nghỉ", "n": 1}]
    assert "Sale Nghỉ" not in {p["value"] for p in s["people"]} and s["last"]["created"] == 2
    assert debt_remind.run(auto=True)["created"] == 0                         # chạy lại: không sinh trùng
    assert len(db.rows("SELECT id FROM tasks")) == 2


def test_nguoi_nhan_mac_dinh(client, day):
    _seed()
    admin = login(client, "admin", "admin-test")
    for bad in ("Ai Đó", "Sale Nghỉ"):                                         # không phải tài khoản / tài khoản đã khoá
        assert admin.post("/api/debts/remind", json={"to": bad}).status_code == 400
    s = admin.post("/api/debts/remind", json={"to": "Kế toán B"}).json()["summary"]
    assert (s["to"], s["to_ok"], s["no_owner"]) == ("Kế toán B", True, 0) and s["to_label"].startswith("Kế toán B")
    assert json.loads(db.get_meta("debt_remind"))["to"] == "Kế toán B" and "debt_remind" in backup.SETTING_KEYS
    r = admin.post("/api/debts/remind", json={"action": "run"}).json()
    assert r["created"] == 4 and r["summary"]["open"] == 4
    t = _tasks()
    assert t[2]["assigned_to"] == t[4]["assigned_to"] == "Kế toán B" and (t[2]["priority"], t[4]["priority"]) == (2, 2)   # ngừng mua > 60 ngày
    assert {x["customer_id"] for x in login(client, "kt.b").get("/api/tasks/today").json()["tasks"]} == {2, 4}
    with db.cursor() as con:                                                     # người nhận mặc định nghỉ (khoá tài khoản)
        con.execute("UPDATE crm_users SET active=0 WHERE username='kt.b'")
        con.execute("INSERT INTO customers(id,code,name,is_active,debt) VALUES(6,'KH6','Khách 6',1,900000)")
        con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(6,'HD6','2026-11-02T10:00:00',6,900000,1)")
    s = _summary(login(client, "admin", "admin-test"))
    assert not s["to_ok"] and s["no_owner"] == 3
    assert debt_remind.run(auto=True)["created"] == 0                          # coi như chưa chọn: khách 6 chưa có việc


def test_tu_dong_va_moi_thang_toi_da_mot_viec(client, day):
    _seed()
    db.set_meta("debt_remind", json.dumps({"to": "Kế toán B"}))
    assert debt_remind.run(auto=True)["created"] == 4
    with db.cursor() as con:                                                     # khách 1 trả hết (đồng bộ về nợ 0)
        con.execute("UPDATE customers SET debt=0 WHERE id=1")
    r = debt_remind.run(auto=True)
    assert (r["created"], r["closed"]) == (0, 1)
    t = _tasks()[1]
    assert (t["status"], t["result"], t["done_at"]) == ("done", "CRM tự đóng: khách đã hết nợ quá hạn", "2027-01-05T09:00")
    with db.cursor() as con:                                                     # lại nợ quá hạn trong tháng: tháng này đã có việc
        con.execute("UPDATE customers SET debt=5000000 WHERE id=1")
    assert debt_remind.run(auto=True)["created"] == 0
    tid = _tasks()[5]["id"]                                                      # sale làm xong việc trong tháng: tháng này không nhắc lại
    assert login(client, "sale.c").post("/api/tasks", json={"id": tid, "status": "done", "result": "Khách hẹn trả"}).status_code == 200
    assert debt_remind.run(auto=True)["created"] == 0
    day(date(2027, 2, 3))
    r = debt_remind.run(auto=True)
    # tháng mới: khách 1, 5 có việc mới, khách 3 vừa quá hạn; khách 2, 4 còn việc tháng trước đang mở → không tạo thêm
    assert (r["created"], r["closed"]) == (3, 0)
    keys = sorted(x["auto_key"] for x in db.rows("SELECT auto_key FROM tasks WHERE status='open'"))
    assert keys == ["debt:1:2027-02", "debt:2:2027-01", "debt:3:2027-02", "debt:4:2027-01", "debt:5:2027-02"]
    assert db.one("SELECT created FROM tasks WHERE auto_key='debt:3:2027-02'")["created"] == "2027-02-03T09:00"


def test_viec_tao_tay_chi_dong_khi_tra_het_no(client, day):
    _seed()
    kt = login(client, "kt.b")
    for cid in (3, 1):                                                           # "+ Nhắc nợ": khách 3 chưa quá hạn, khách 1 quá hạn
        assert kt.post("/api/tasks", json={"customer_id": cid, "title": f"Nhắc công nợ: Khách {cid}", "type": "debt", "due_date": "2027-01-05",
                                           "assigned_to": "Sale A", "auto_key": f"debt:{cid}:2027-01"}).json()["id"]
    assert kt.post("/api/tasks", json={"customer_id": 4, "title": "Gọi khách 4 đòi nợ", "type": "debt", "due_date": "2027-01-06"}).status_code == 200
    db.set_meta("debt_remind", json.dumps({"to": "Kế toán B"}))
    r = debt_remind.run(auto=True)
    assert (r["created"], r["closed"]) == (2, 0)                                # chỉ khách 2, 5: khách 1 và 4 đã có việc đang mở
    assert _tasks()[3]["status"] == "open"                                       # việc kế toán nhắc trước hạn không bị đóng
    with db.cursor() as con:
        con.execute("UPDATE customers SET debt=0 WHERE id IN (1, 4)")
    assert debt_remind.run(auto=True)["closed"] == 1
    st = {r["title"]: (r["status"], r["result"]) for r in db.rows("SELECT title, status, result FROM tasks")}
    assert st["Nhắc công nợ: Khách 1"] == ("done", "CRM tự đóng: khách đã trả hết nợ")
    assert st["Gọi khách 4 đòi nợ"] == ("open", None)                           # việc giao tay không có khoá nhắc nợ: để người làm tự đóng
    assert st["Nhắc công nợ: Khách 3"][0] == "open"


def test_chuyen_viec_sang_nguoi_nhan_hien_tai(client, day):
    _seed()
    add_user("kho.x", role="kho", dept="KHO", sale_name="Sale Kho", display_name="Sale Kho")    # vai trò không có trang Công việc
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,debt) VALUES(7,'KH7','Khách 7',1,'Sale Kho',800000)")
        con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(7,'HD7','2026-11-03T10:00:00',7,800000,1)")
        # việc "+ Nhắc nợ" cũ giao cho tên người bán KiotViet không có tài khoản: không ai thấy
        con.execute("""INSERT INTO tasks(customer_id,title,type,due_date,assigned_to,status,created_by,auto_key)
                       VALUES(2,'Nhắc công nợ: Khách 2','debt','2027-01-02','Kế toán bán hàng','open','Kế toán B','debt:2:2027-01')""")
    s = _summary(login(client, "admin", "admin-test"))
    assert "Sale Kho" not in {p["value"] for p in s["people"]} and {"sale": "Sale Kho", "n": 1} in s["unmatched"]
    r = debt_remind.run(auto=True)
    assert (r["created"], r["moved"]) == (2, 0)                                 # khách 1, 5; khách 2 còn việc mở; 4, 7 chưa có người nhận
    db.set_meta("debt_remind", json.dumps({"to": "Kế toán B"}))
    r = debt_remind.run(auto=True)
    assert (r["created"], r["moved"]) == (2, 1)                                 # khách 4, 7 → Kế toán B; việc khách 2 chuyển sang người thấy được
    t = _tasks()
    assert t[2]["assigned_to"] == t[4]["assigned_to"] == t[7]["assigned_to"] == "Kế toán B"
    assert (t[2]["created_by"], t[2]["auto_key"], t[2]["status"]) == ("Kế toán B", "debt:2:2027-01", "open")   # vẫn việc cũ, chỉ đổi người nhận
    assert {x["customer_id"] for x in login(client, "kt.b").get("/api/tasks/today").json()["tasks"]} == {2, 4, 7}
    with db.cursor() as con:                                                     # Sale A nghỉ: việc CRM tạo cho Sale A chuyển sang người nhận mặc định
        con.execute("UPDATE crm_users SET active=0 WHERE username='sale.a'")
    r = debt_remind.run(auto=True)
    assert (r["created"], r["closed"], r["moved"]) == (0, 0, 1) and _tasks()[1]["assigned_to"] == "Kế toán B"
    kt = login(client, "kt.b")                                                   # kế toán giao lại việc CRM tạo cho Sale C: lượt sau không đổi ngược
    t7 = _tasks()[7]
    assert kt.post("/api/tasks", json={"id": t7["id"], "title": t7["title"], "type": "debt", "due_date": t7["due_date"],
                                       "assigned_to": "Sale C"}).status_code == 200
    assert debt_remind.run(auto=True)["moved"] == 0 and _tasks()[7]["assigned_to"] == "Sale C"
    db.set_meta("debt_remind", json.dumps({"to": "Sale C"}))                    # đổi người nhận mặc định: việc CRM giao (chưa ai giao lại) theo người mới
    r = debt_remind.run(auto=True)
    t = _tasks()
    assert r["moved"] == 2 and t[1]["assigned_to"] == t[4]["assigned_to"] == "Sale C"
    assert (t[2]["assigned_to"], t[7]["assigned_to"]) == ("Kế toán B", "Sale C")   # việc người tạo / việc đã giao lại: để yên
    with db.cursor() as con:                                                     # quản trị gốc (biến môi trường) tự nhận việc: thấy được, để yên
        con.execute("UPDATE tasks SET assigned_to='Quản trị' WHERE customer_id=4")
    assert debt_remind.run(auto=True)["moved"] == 0 and _tasks()[4]["assigned_to"] == "Quản trị"


def test_khach_chuyen_sale_viec_di_theo(client, day):
    _seed()
    debt_remind.run(auto=True)
    assert (_tasks()[1]["assigned_to"], _tasks()[1]["auto_to"]) == ("Sale A", "Sale A")
    with db.cursor() as con:                                                     # khách 1 chuyển sang Sale C: việc CRM giao đi theo sale mới
        con.execute("UPDATE customers SET sale_name='Sale C' WHERE id=1")
    r = debt_remind.run(auto=True)
    assert (r["created"], r["moved"]) == (0, 1) and (_tasks()[1]["assigned_to"], _tasks()[1]["auto_to"]) == ("Sale C", "Sale C")
    t1 = _tasks()[1]                                                             # quản trị giao lại cho Sale A: các lượt sau không đổi ngược
    admin = login(client, "admin", "admin-test")
    assert admin.post("/api/tasks", json={"id": t1["id"], "title": t1["title"], "type": "debt", "due_date": t1["due_date"],
                                          "assigned_to": "Sale A"}).status_code == 200
    assert debt_remind.run(auto=True)["moved"] == 0 and _tasks()[1]["assigned_to"] == "Sale A"


def test_lam_xong_thang_sau_moi_nhac_lai(client, day):
    _seed()
    day(date(2026, 12, 28))
    debt_remind.run(auto=True)                                                   # việc tháng 12 cho khách 1, 5
    day(date(2027, 1, 5))
    with db.cursor() as con:                                                     # sale làm xong việc tháng 12 vào ngày 05/01
        con.execute("UPDATE tasks SET status='done', done_at='2027-01-05T08:30', result='Khách hẹn trả 15/1' WHERE customer_id=1")
    r = debt_remind.run(auto=True)
    assert r["created"] == 0 and len(db.rows("SELECT id FROM tasks WHERE customer_id=1")) == 1   # tháng 1 đã nhắc: không bật lại ngay
    sug = {x["customer_id"]: x for x in login(client, "sale.a").get("/api/tasks/suggest").json() if x["kind"] == "debt"}
    assert sug[1]["exists"]                                                      # gợi ý cũng coi như đã nhắc tháng này
    day(date(2027, 2, 3))
    assert debt_remind.run(auto=True)["created"] >= 1 and db.one("SELECT 1 x FROM tasks WHERE auto_key='debt:1:2027-02' AND status='open'")


def test_nut_nhac_no_khong_tao_viec_thu_hai(client, day):
    _seed()
    debt_remind.run(auto=True)                                                   # tháng 01: CRM tạo việc cho khách 1 (Sale A)
    day(date(2027, 2, 3))
    kt = login(client, "kt.b")
    body = {"customer_id": 1, "title": "Nhắc công nợ: Khách 1", "type": "debt", "due_date": "2027-02-03", "assigned_to": "Sale A",
            "auto_key": "debt:1:2027-02"}
    r = kt.post("/api/tasks", json=body).json()
    assert r["id"] is None and r["exists"]                                      # việc tháng trước còn mở: "+ Nhắc nợ" không tạo việc thứ hai
    assert len(db.rows("SELECT id FROM tasks WHERE customer_id=1")) == 1
    with db.cursor() as con:
        con.execute("UPDATE tasks SET status='done' WHERE customer_id=1")
    assert kt.post("/api/tasks", json=body).json()["id"]                        # việc cũ đã xong: nhắc tháng mới được


def test_ngay_bat_dau_tat_ban_thu_va_quyen(client, day, monkeypatch):
    _seed()
    day(date(2026, 12, 24))                                                      # trước 25/12/2026 (mặc định): chưa nhắc
    assert debt_remind.run(auto=True)["skipped"] == "wait" and not db.rows("SELECT id FROM tasks")
    admin = login(client, "admin", "admin-test")
    s = _summary(admin)
    assert (s["on"], s["from"], s["started"], s["overdue"]) == (True, "2026-12-25", False, 4)
    assert admin.post("/api/debts/remind", json={"action": "run"}).json()["skipped"] == "wait"
    for bad in ("2026-13-01", "", "01/12/2026"):
        assert admin.post("/api/debts/remind", json={"from": bad}).status_code == 400
    assert admin.post("/api/debts/remind", json={"from": "2026-12-01"}).json()["summary"]["started"]
    monkeypatch.setattr(config, "TEST_MODE", True)
    assert debt_remind.run(auto=True)["skipped"] == "test"                    # bản thử: vòng nền không tạo việc
    assert admin.post("/api/debts/remind", json={"action": "run"}).json()["created"] == 2   # nút bấm vẫn chạy (chỉ ghi DB của CRM)
    monkeypatch.setattr(config, "TEST_MODE", False)
    assert not admin.post("/api/debts/remind", json={"on": False}).json()["summary"]["on"]
    with db.cursor() as con:
        con.execute("UPDATE customers SET debt=0 WHERE id=1")
    assert debt_remind.run(auto=True)["skipped"] == "off"
    assert admin.post("/api/debts/remind", json={"action": "run"}).json()["skipped"] == "off"
    assert _tasks()[1]["status"] == "open"                                       # tắt: không tạo, không đóng việc đang mở
    sale = login(client, "sale.a")
    for body in ({"on": True}, {"action": "run"}, {"to": "Sale A"}):
        r = sale.post("/api/debts/remind", json=body)
        assert r.status_code == 403 and "kế toán" in r.json()["detail"]
    assert _summary(sale) == {"on": False, "from": "2026-12-01", "started": True, "can_edit": False}   # không có số / tên sale cả công ty
    assert json.loads(db.get_meta("debt_remind")) == {"on": False, "to": "", "from": "2026-12-01"}


def test_goi_y_cong_no_biet_khach_da_co_viec(client, day):
    _seed()
    debt_remind.run(auto=True)                                                   # khách 1 (Sale A) có việc tháng 01
    day(date(2027, 2, 3))
    sug = {x["customer_id"]: x for x in login(client, "sale.a").get("/api/tasks/suggest").json() if x["kind"] == "debt"}
    assert sug[1]["exists"] and not sug[3]["exists"]                             # việc tháng trước còn mở → đã có; khách 3 mới quá hạn
    with db.cursor() as con:
        con.execute("UPDATE tasks SET status='done' WHERE customer_id=1")
        con.execute("""INSERT INTO tasks(customer_id,title,type,due_date,assigned_to,status,auto_key)
                       VALUES(3,'Nhắc công nợ: Khách 3','debt','2027-02-03','Sale A','cancelled','debt:3:2027-02')""")
    sug = {x["customer_id"]: x for x in client.get("/api/tasks/suggest").json() if x["kind"] == "debt"}
    assert not sug[1]["exists"] and sug[3]["exists"]                             # tháng này đã có việc (huỷ cũng tính)


def test_dong_bo_xong_thi_nhac_cong_no(client, monkeypatch):
    from test_noreload import _Kiot
    calls = []
    monkeypatch.setattr(sync, "KiotClient", _Kiot)
    for f in ("_sync_invoices", "_sync_orders", "_sync_returns"):
        monkeypatch.setattr(sync, f, lambda k, **kw: 0)
    monkeypatch.setattr(sync, "_sync_cashflow", lambda k, days=40: None)
    monkeypatch.setattr(sync, "_sync_cashbook", lambda k: None)
    monkeypatch.setattr(backup, "restore_customer_manual", lambda: None)
    monkeypatch.setattr(debt_remind, "run", lambda auto=False: calls.append(auto) or {})
    for k, v in (("last_sync", "2026-12-24T08:00:00"), ("verified_v1", "1"), ("returns_filled", "1")):
        db.set_meta(k, v)
    assert sync.sync_all()["ok"] and calls == [True]                             # sau khi gán sale xong, trước khi báo "kiot"
    assert live._events[-1]["area"] == "kiot"
