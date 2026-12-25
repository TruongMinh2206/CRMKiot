"""Chốt KPI tháng (kpi_close): kế toán / BGĐ / quản trị chốt từ ngày 03 tháng sau → KPI tổng hợp / KPI chấm điểm / Doanh số & chỉ tiêu
đọc bản chụp (đổi khách, đổi kế hoạch tháng khác, khoá tài khoản, đổi team, đổi danh sách việc đều không làm đổi số), các chỗ ghi
của tháng đó trả 409; mở lại phải ghi lý do, nhật ký giữ bản chụp cũ. Kèm: trần / phần team theo tháng, hạn trưởng nhóm đặt chỉ
tiêu, Hỗ trợ khách từ 01/2027 chỉ tính lần đã duyệt chi phí. Tên giả, dữ liệu giả."""
from datetime import datetime

from app import db, kpi_close, kpi_total
from conftest import add_user, login

W = {"rev": 30, "debt": 20, "list": 20, "pos_store": 15, "pos_gift": 15}
TG = {"pos_store": 2, "pos_gift": 1}


def _plan(cli, ym, w=W, tg=TG, **kw):
    items = {k: {"weight": w.get(k, 0), "target": tg.get(k, 0)} for k in kpi_total.KEYS}
    return cli.post("/api/kpitotal/plan", json={"ym": ym, "items": items, **kw})


def _rq(con, rid, status):
    con.execute("INSERT INTO rq_requests(id,code,grp,title,status,created_by) VALUES(?,?,'ho_tro_khach','Chi phí hỗ trợ khách',?,'sale.kb')",
                (rid, f"DX{rid}", status))


def _pos(con, kind, day, owner, rq=None):
    con.execute("INSERT INTO pos_support(kind,day,owner,customers,gifts,costs,rq_id) VALUES(?,?,?,'[]','[]','[]',?)", (kind, day, owner, rq))


def _seed():
    add_user("kt.a", role="accountant", dept="KT", display_name="Kế toán A")
    add_user("lead.ka", role="lead", dept="SALE", sale_name="Leader A")
    add_user("sale.kb", role="sale", dept="SALE", sale_name="Sale B")
    add_user("sale.kc", role="sale", dept="SALE", sale_name="Sale C")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader A','Nam',1),('Sale B','Nam',1),('Sale C','Nam',1)")
        con.execute("""INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(1,'KH1','Khách 1',1,'Sale B','2026-06-01'),
                       (2,'KH2','Khách 2',1,'Leader A','2026-06-01')""")
        con.execute("""INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,net_total) VALUES
                       (1,'HD1',1,'2027-01-10 10:00:00',1,8e6,8e6),(2,'HD2',2,'2027-01-12 10:00:00',1,25e6,25e6)""")
        con.execute("INSERT INTO kpi_targets(sale,ym,revenue_target) VALUES('Sale B','2027-01',10e6),('Leader A','2027-01',20e6)")
        for d in ("2027-01-28", "2027-01-29", "2027-01-30"):
            for s in ("Leader A", "Sale B", "Sale C"):
                con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES(?,?,10,1,'[]',?)", (d, s, d + "T08:00"))
        from app import todo
        K = {i["k"]: i.get("kpi") for i in todo.DEFAULT_ITEMS}
        for d, st, at in (("2027-01-28", "pass", "2027-01-28T17:00"), ("2027-01-29", "pass", "2027-01-29T17:00"),
                          ("2027-01-30", "sent", "2027-02-01T17:00")):          # 30/01 báo muộn (hạn sửa tới hết 01/02), chưa ai chấm
            for k, v in K.items():
                con.execute("INSERT INTO todo_checks(d,sale,item,status,value,proof,updated) VALUES(?,?,?,?,?,'[]',?)",
                            (d, "Sale B", k, st, 6 if (d, k) == ("2027-01-30", "add_zl") else v, at))
        _rq(con, 1, "approved"), _rq(con, 2, "rejected"), _rq(con, 3, "pending"), _rq(con, 4, "returned"), _rq(con, 5, "rejected")
        _pos(con, "store", "2027-01-05", "Sale B")                            # không chi phí: tính
        _pos(con, "store", "2027-01-12", "Sale B", 1)                         # chi phí đã duyệt: tính
        _pos(con, "store", "2027-01-28", "Sale B", 2)                         # bị từ chối: không tính
        _pos(con, "gift", "2027-01-25", "Sale B", 3)                          # chờ duyệt
        _pos(con, "store", "2027-01-20", "Leader A", 4)                       # bị trả lại: chờ duyệt
        _pos(con, "store", "2027-01-07", "Người lạ")                          # không khớp tên sale
        _pos(con, "store", "2026-12-10", "Sale B", 5)                         # tháng 12 (cách cũ): bị từ chối vẫn tính


def _rows(d):
    return {r["sale"]: r for r in d["rows"]}


def test_chot_thang_giu_so_va_khoa_sua(client, clock):
    clock.set(datetime(2027, 1, 2, 9, 0))
    _seed()
    admin = login(client, "admin", "admin-test")
    assert _plan(admin, "2027-01").status_code == 200
    # Hỗ trợ khách 01/2027: không chi phí / đã duyệt mới tính; chờ duyệt / trả lại tách riêng; từ chối không tính
    clock.set(datetime(2027, 2, 2, 9, 0))
    d = admin.get("/api/kpitotal?ym=2027-01").json()
    R = _rows(d)
    assert (R["Sale B"]["items"]["pos_store"]["actual"], R["Sale B"]["items"]["pos_store"]["pending"]) == (2, 0)
    assert (R["Sale B"]["items"]["pos_gift"]["actual"], R["Sale B"]["items"]["pos_gift"]["pending"]) == (0, 1)
    assert (R["Leader A"]["items"]["pos_store"]["actual"], R["Leader A"]["items"]["pos_store"]["pending"]) == (0, 1)
    assert d["pending"] == 2 and d["unmatched"] == [{"owner": "Người lạ", "n": 1}]
    dec = _rows(admin.get("/api/kpitotal?ym=2026-12").json())
    assert dec["Sale B"]["items"]["pos_store"]["actual"] == 1 and "pending" not in dec["Sale B"]["items"]["pos_store"]   # 12/2026 như cũ
    # ngày 02: chưa chốt được
    kt = login(client, "kt.a")
    assert d["close"]["state"] == "open" and not d["close"]["can_close"]
    t = kt.get("/api/kpitotal?ym=2027-01").json()
    assert t["close"]["can"] and t["remind"]["ym"] == "2027-01" and not t["remind"]["can_close"] and "03/02" in t["remind"]["text"]
    r = kt.post("/api/kpitotal/close", json={"ym": "2027-01"})
    assert r.status_code == 400 and "03/02/2027" in r.json()["detail"]
    chk = kt.get("/api/kpitotal/close/check?ym=2027-01").json()
    assert not chk["can_close"] and {i["k"]: i["level"] for i in chk["items"]}["early"] == "bad"
    # ngày 03: danh sách kiểm tra
    clock.set(datetime(2027, 2, 3, 9, 0))
    chk = kt.get("/api/kpitotal/close/check?ym=2027-01").json()
    I = {i["k"]: i for i in chk["items"]}
    assert chk["can_close"] and "early" not in I
    assert I["todo_wait"]["level"] == "warn" and I["todo_wait"]["n"] == 15          # 30/01 còn trong 48 giờ: khi chốt tính theo quy tắc
    assert I["pos_pending"]["n"] == 2 and "Sale B · Tặng quà trải nghiệm 25/01" in I["pos_pending"]["detail"]
    assert I["unmatched"]["level"] == "warn" and I["unmatched"]["detail"] == ["Người lạ: 1 lần"]
    assert I["no_target"]["level"] == "warn" and I["no_target"]["detail"] == ["Sale C: Doanh số (chưa đặt chỉ tiêu)"]
    assert I["no_team"]["level"] == "ok" and I["debt_last"]["level"] == "ok" and I["sync"]["level"] == "warn"
    # quyền: sale / trưởng nhóm không chốt được; tháng đang chạy không chốt được
    assert login(client, "sale.kb").post("/api/kpitotal/close", json={"ym": "2027-01"}).status_code == 403
    assert login(client, "lead.ka").post("/api/kpitotal/close", json={"ym": "2027-01"}).status_code == 403
    assert client.get("/api/kpitotal/close/check?ym=2027-01").status_code == 403
    kt = login(client, "kt.a")
    assert kt.post("/api/kpitotal/close", json={"ym": "2027-02"}).status_code == 400
    with db.cursor() as con:                                                      # sếp duyệt lần tặng quà còn chờ trước khi chốt
        con.execute("UPDATE rq_requests SET status='approved' WHERE id=3")
    r = kt.post("/api/kpitotal/close", json={"ym": "2027-01", "note": "Chốt để tính thưởng tháng 1"})
    assert r.status_code == 200 and r.json()["closed"]["closed_by_name"] == "Kế toán A"
    assert kt.post("/api/kpitotal/close", json={"ym": "2027-01"}).status_code == 409
    assert kpi_close.pending_close() is None and kt.get("/api/kpitotal?ym=2027-02").json()["remind"] is None
    A = kt.get("/api/kpitotal?ym=2027-01").json()
    S = kt.get("/api/kpiscore?ym=2027-01").json()
    V = kt.get("/api/kpi?ym=2027-01").json()
    assert A["closed"]["note"] == "Chốt để tính thưởng tháng 1" and S["closed"] and V["closed"]
    assert A["edit"]["plan"] is False and A["edit"]["targets"] == [] and "đã chốt" in A["edit"]["lock"] and A["close"]["state"] == "closed"
    b = _rows(A)["Sale B"]
    assert b["items"]["pos_gift"]["actual"] == 1 and b["items"]["pos_store"]["actual"] == 2      # duyệt trước khi chốt: được tính
    assert b["items"]["list"]["actual"] == round((1 + 1 + 12 / 13) / 3 * 100, 1)                # lúc chốt: 30/01 tự tính (1 việc dưới KPI)
    assert _rows(S)["Sale B"]["list"] == b["items"]["list"]["actual"]
    # sau khi chốt: đổi khách, kế hoạch tháng sau, khoá tài khoản, đổi team, đổi danh sách việc → số tháng 1 giữ nguyên
    admin = login(client, "admin", "admin-test")
    with db.cursor() as con:
        con.execute("UPDATE customers SET sale_name='Sale C' WHERE id=1")
        con.execute("UPDATE crm_users SET active=0 WHERE username='sale.kc'")
        con.execute("UPDATE teams SET team='Bắc' WHERE sale='Sale B'")
    assert _plan(admin, "2027-02", cap=150, lead=0).status_code == 200
    assert admin.post("/api/todo/items", json={"items": [{"name": "Việc một", "kpi": 1}, {"name": "Việc hai"}]}).status_code == 200
    A2, S2, V2 = (admin.get(f"/api/{p}?ym=2027-01").json() for p in ("kpitotal", "kpiscore", "kpi"))
    assert A2["rows"] == A["rows"] and A2["teams"] == A["teams"] and A2["cfg"] == A["cfg"] and A2["items"] == A["items"]
    assert S2["rows"] == S["rows"] and S2["teams"] == S["teams"]
    assert _rows(V2)["Sale B"]["revenue"] == _rows(V)["Sale B"]["revenue"] == 8e6
    det = admin.get("/api/kpiscore/sale?sale=Sale B&ym=2027-01").json()
    assert det["closed"] and det["report"]["list"] == b["items"]["list"]["actual"] and "bản chốt" in det["note"]
    # mọi chỗ ghi của tháng đã chốt: 409 (kể cả quản trị); nhập lịch sử / sửa tên người phụ trách bỏ qua tháng đã chốt
    r = _plan(admin, "2027-01")
    assert r.status_code == 409 and "đã chốt" in r.json()["detail"] and "Kế toán A" in r.json()["detail"]
    assert admin.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [{"sale": "Sale B", "item": "pos_store", "target": 1}]}).status_code == 409
    assert admin.post("/api/kpi", json={"rows": [{"sale": "Sale B", "ym": "2027-01", "revenue_target": 1}]}).status_code == 409
    r = admin.post("/api/kpiscore/import", json={"rows": [{"d": "2027-01-15", "sale": "Sale B", "owing": 5, "overdue": 5},
                                                        {"d": "2027-02-01", "sale": "Sale B", "owing": 5, "overdue": 0}]}).json()
    assert r["locked"] == 1 and r["debt_days"] == 1
    with db.cursor() as con:
        _pos(con, "store", "2027-02-01", "Người lạ")
    r = admin.post("/api/kpitotal/owner_fix", json={"owner": "người lạ", "sale": "Sale B"}).json()
    assert (r["n"], r["locked"]) == (1, 1)
    assert db.one("SELECT owner FROM pos_support WHERE day='2027-01-07'")["owner"] == "Người lạ"
    # mở lại: phải ghi lý do; số tính lại theo dữ liệu hiện tại; nhật ký giữ bản chụp cũ
    kt = login(client, "kt.a")
    assert kt.post("/api/kpitotal/reopen", json={"ym": "2027-01", "note": "  "}).status_code == 400
    assert kt.post("/api/kpitotal/reopen", json={"ym": "2026-11", "note": "x"}).status_code == 404
    assert login(client, "sale.kb").post("/api/kpitotal/reopen", json={"ym": "2027-01", "note": "x"}).status_code == 403
    kt = login(client, "kt.a")
    assert kt.post("/api/kpitotal/reopen", json={"ym": "2027-01", "note": "KiotViet huỷ một hoá đơn"}).status_code == 200
    L = kt.get("/api/kpitotal?ym=2027-01").json()
    assert L["closed"] is None and L["close"]["state"] == "open" and "Sale C" not in _rows(L)    # tài khoản đã khoá: không còn trong số tính lại
    assert _rows(kt.get("/api/kpi?ym=2027-01").json())["Sale B"]["revenue"] == 0                   # khách đã chuyển sang Sale C
    log = kt.get("/api/kpitotal/close/log?ym=2027-01").json()
    assert [(x["action"], x["by_name"], x["note"]) for x in log] == [("close", "Kế toán A", "Chốt để tính thưởng tháng 1"),
                                                                       ("reopen", "Kế toán A", "KiotViet huỷ một hoá đơn")]
    old = db.one("SELECT data FROM kpi_close_log WHERE action='reopen'")["data"]
    assert old and '"total"' in old and kpi_close.pending_close()["ym"] == "2027-01"


def test_nhac_chot_thang_truoc(client, clock):
    _seed()
    kt = login(client, "kt.a")
    clock.set(datetime(2026, 12, 25, 8, 0))
    assert kpi_close.pending_close()["ym"] == "2026-11" and kt.get("/api/kpitotal").json()["remind"] is None   # trước tháng đầu tiên chốt: không nhắc
    clock.set(datetime(2027, 1, 1, 8, 0))
    assert kt.get("/api/kpitotal").json()["remind"]["ym"] == "2026-12"
    clock.set(datetime(2027, 2, 1, 8, 0))
    p = kpi_close.pending_close()
    assert p == {"ym": "2027-01", "can_close": False, "from": "2027-02-03", "overdue": False}
    assert kt.get("/api/kpitotal").json()["remind"]["text"] == "KPI tháng 01/2027 chưa chốt — chốt được từ ngày 03/02."
    clock.set(datetime(2027, 2, 3, 8, 0))
    assert kpi_close.pending_close()["can_close"] and not kpi_close.pending_close()["overdue"]
    clock.set(datetime(2027, 2, 6, 8, 0))
    t = kt.get("/api/kpitotal?ym=2027-02").json()
    assert t["remind"]["overdue"] and "quá hạn chốt" in t["remind"]["text"]
    assert login(client, "sale.kb").get("/api/kpitotal").json()["remind"] is None       # sale không thấy nhắc
    st = kpi_total.close_state("2027-01")
    assert st["state"] == "open" and st["can_close"] and st["from"] == "2027-02-03"
    assert kpi_total.close_state("2027-02")["state"] == "running"


def test_tran_va_phan_team_theo_thang(admin, clock):
    """Lưu kế hoạch tháng 01/2027 (trần 150%, phần team 0%) không làm đổi tháng 11/2026 (trước đây trần / phần team là một khoá chung)."""
    add_user("lead.ka", role="lead", dept="SALE", sale_name="Leader A")
    add_user("sale.kb", role="sale", dept="SALE", sale_name="Sale B")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader A','Nam',1),('Sale B','Nam',1)")
        con.execute("INSERT INTO pos_support(kind,day,owner,customers,gifts,costs) VALUES('store','2026-11-05','Sale B','[]','[]','[]')")
        for i, s in enumerate(("Sale B", "Sale B", "Leader A")):
            con.execute("INSERT INTO pos_support(kind,day,owner,customers,gifts,costs) VALUES('store',?,?,'[]','[]','[]')", (f"2026-11-1{i}", s))
    w = {"pos_store": 100}
    assert _plan(admin, "2026-11", w=w, tg={"pos_store": 2}).status_code == 200
    before = _rows(admin.get("/api/kpitotal?ym=2026-11").json())
    assert (before["Sale B"]["items"]["pos_store"]["score"], before["Leader A"]["score"]) == (100.0, 75.0)     # 3/2 → tối đa 100; 50/50
    r = _plan(admin, "2027-01", w=w, tg={"pos_store": 2}, cap=150, lead=0, lead_day=10)
    assert r.status_code == 200 and r.json()["cfg"] == {"cap": 150.0, "lead": 0.0, "lead_day": 10}
    after = _rows(admin.get("/api/kpitotal?ym=2026-11").json())
    assert after == before and admin.get("/api/kpitotal?ym=2026-11").json()["cfg"]["cap"] == 100
    assert admin.get("/api/kpitotal?ym=2026-12").json()["cfg"]["cap"] == 100                   # tháng 12 vẫn theo kế hoạch tháng 11
    assert admin.get("/api/kpitotal?ym=2027-03").json()["cfg"] == {"cap": 150.0, "lead": 0.0, "lead_day": 10}   # tháng sau chưa đặt: theo 01/2027
    # chép kế hoạch khi đặt chỉ tiêu riêng tháng 02 (chưa có kế hoạch riêng) giữ trần của tháng gốc
    assert admin.post("/api/kpitotal/targets", json={"ym": "2027-02", "rows": [{"sale": "Sale B", "item": "pos_store", "target": 1}]}).status_code == 200
    _plan(admin, "2027-01", w=w, tg={"pos_store": 2}, cap=120)
    assert admin.get("/api/kpitotal?ym=2027-02").json()["cfg"]["cap"] == 150
    assert _plan(admin, "2027-01", w=w, lead_day=29).status_code == 400


def test_han_truong_nhom_dat_chi_tieu(client, clock):
    """Trưởng nhóm đặt chỉ tiêu cho thành viên team: tháng này tới hết ngày lead_day (mặc định 05), tháng sau lúc nào cũng được, tháng đã
    qua thì không; không đặt cho chính mình; kế toán / BGĐ đặt được mọi tháng chưa chốt."""
    _seed()
    lead = login(client, "lead.ka")
    row = {"sale": "Sale B", "item": "pos_store", "target": 3}
    clock.set(datetime(2027, 1, 5, 20, 0))
    assert lead.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [row]}).status_code == 200
    assert lead.get("/api/kpitotal?ym=2027-01").json()["edit"]["targets"] == ["Sale B", "Sale C"]
    clock.set(datetime(2027, 1, 6, 8, 0))
    r = lead.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [row]})
    assert r.status_code == 409 and "Sau ngày 05" in r.json()["detail"]
    e = lead.get("/api/kpitotal?ym=2027-01").json()["edit"]
    assert e["targets"] == [] and "Sau ngày 05" in e["lock"]
    assert lead.post("/api/kpitotal/targets", json={"ym": "2027-02", "rows": [row]}).status_code == 200
    assert lead.post("/api/kpitotal/targets", json={"ym": "2026-12", "rows": [row]}).status_code == 409
    assert lead.post("/api/kpitotal/targets", json={"ym": "2027-02", "rows": [dict(row, sale="Leader A")]}).status_code == 403
    kt = login(client, "kt.a")
    assert kt.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [dict(row, sale="Leader A")]}).status_code == 200
    assert "lock" not in kt.get("/api/kpitotal?ym=2027-01").json()["edit"]
    assert db.one("SELECT set_by FROM kpi_plan WHERE ym='2027-01' AND sale='Leader A'")["set_by"] == "kt.a"
    items = {k: {"weight": 100 if k == "pos_store" else 0, "target": 2 if k == "pos_store" else 0} for k in kpi_total.KEYS}
    assert login(client, "admin", "admin-test").post("/api/kpitotal/plan", json={"ym": "2027-01", "items": items, "lead_day": 0}).status_code == 200
    assert login(client, "lead.ka").post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [row]}).status_code == 200   # 0 = không giới hạn
