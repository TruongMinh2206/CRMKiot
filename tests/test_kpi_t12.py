"""KPI chấm điểm tháng 12/2026 (trước kpi_close.RULES_FROM — "v1"):
- mỗi phần một mẫu số = số ngày phần đó có số của sale (*_days): ngày không có dòng kpi_debt_daily nào không tính Công nợ (không phải 0%),
  ngày đã chốt mà sale không nợ ai = 100%; sale không có số to-do ngày nào (trước kpi_score.TODO_CRM_FROM) thì bỏ qua ngày đó;
- từ TODO_CRM_FROM (21/12) to-do tính như 01/2027: đã báo quá 48 giờ chưa chấm thì tự tính, trong hạn là chờ soát, chốt tháng tự tính
  hết, không báo = 0, không tính hôm nay / ngày nghỉ cả ngày của sale; trưởng nhóm sale vẫn tự ĐẠT (todo.LEAD_AUTO_FROM);
- tính bù công nợ (kpi_score.rebuild, reports.debt_on): tại hôm nay ra đúng như debt_aging(); lùi sale theo cust_sale_log, hạn nợ / hạn mức
  theo debt_terms_log; không ghi đè ngày đã có số, bỏ Chủ nhật / hôm nay / tương lai / tháng đã chốt; src = 'rebuild'; snap_at bỏ dòng
  tính bù; API chỉ quản lý; ngày tính bù không làm to-do thành 0%;
- giao diện kpsSale / kpsV1Note (Node): "không có số liệu", "tính bù", "chờ soát", "chưa tính", "Nghỉ".
Tên giả, dữ liệu giả."""
import json
import shutil
import subprocess
from datetime import date, datetime, timedelta

import pytest

from app import db, kpi_close, kpi_score, reports, todo
from conftest import add_person, add_user, login
from test_frontend import HTML

LIST = [i["k"] for i in todo.DEFAULT_ITEMS if (i.get("group") or "list") == "list"]          # 13 việc "List công việc"
KPI = {i["k"]: i.get("kpi") for i in todo.DEFAULT_ITEMS}                                    # 15 việc
NOW = datetime(2026, 12, 24, 10, 0)                                                         # thứ Năm
OFF = ["2026-12-10", "2026-12-11", "2026-12-12", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19"]


def _team():
    add_user("lead.x", role="lead", dept="SALE", sale_name="Leader X")
    add_user("sale.xa", role="sale", dept="SALE", sale_name="Sale XA")
    add_user("sale.xb", role="sale", dept="SALE", sale_name="Sale XB")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader X','Team X',1),('Sale XA','Team X',1),('Sale XB','Team X',1)")


def _debt(days, sales=("Leader X", "Sale XA", "Sale XB"), owing=10, overdue=1, src=None):
    with db.cursor() as con:
        for d in days:
            for s in sales:
                con.execute("INSERT OR REPLACE INTO kpi_debt_daily(d,sale,owing,overdue,detail,at,src) VALUES(?,?,?,?,'[]',?,?)",
                            (d, s, owing, overdue, d + "T23:00", src))


def _bao(sale, d, at, items=None, status="sent", values=None):
    """Sale báo (sent) hoặc đã được chấm (pass / fail) các việc ngày d, lần báo / sửa cuối lúc at; số đã làm = đúng KPI trừ values."""
    values = values or {}
    with db.cursor() as con:
        for k in items or list(KPI):
            con.execute("""INSERT INTO todo_checks(d,sale,item,status,value,proof,updated) VALUES(?,?,?,?,?,'[]',?)
                           ON CONFLICT(d,sale,item) DO UPDATE SET status=excluded.status, value=excluded.value, updated=excluded.updated""",
                        (d, sale, k, status, values.get(k, KPI[k]), at))


def _seed(clock):
    """Tháng 12 giả: 07/12 có số sheet cũ, 08/12 CRM chốt, 09/12 chỉ có to-do, 10–19/12 trống hoàn toàn, từ 21/12 CRM tự chốt và nhận báo to-do."""
    clock.set(NOW)
    _team()
    pid = add_person("Người XA", username="sale.xa", dept="SALE")
    with db.cursor() as con:
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,'2026-12-23','P')", (pid,))     # XA nghỉ phép cả ngày 23/12
    _debt(["2026-12-07"], src="sheet")
    _debt(["2026-12-08"], sales=("Leader X", "Sale XB"))                  # 08/12 CRM tự chốt: XA không nợ ai → 100% (ngày toàn số kế toán: test_kpi_dem_no)
    _debt(["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"])
    for s in ("Sale XA", "Leader X"):
        _bao(s, "2026-12-07", "2026-12-07T17:00", status="pass")
    _bao("Sale XB", "2026-12-07", "2026-12-07T17:00", status="pass")
    _bao("Sale XB", "2026-12-07", "2026-12-07T17:00", items=LIST[:3], status="fail")    # List 10/13
    _bao("Sale XA", "2026-12-08", "2026-12-08T17:00", status="pass")                     # XB không có số to-do 08/12
    _bao("Sale XA", "2026-12-09", "2026-12-09T17:00", status="pass")                     # 09/12: không có số công nợ
    _bao("Sale XA", "2026-12-21", "2026-12-21T17:00", values={"add_zl": 6})               # quá 48 giờ chưa chấm: tự tính, Kết bạn Zalo thiếu
    _bao("Sale XA", "2026-12-22", "2026-12-22T17:00")                                     # 41 giờ: chờ soát
    _bao("Sale XA", "2026-12-24", "2026-12-24T09:30", items=LIST[:5])                     # hôm nay
    _bao("Sale XB", "2026-12-22", "2026-12-22T17:00", status="pass")
    _bao("Sale XB", "2026-12-23", "2026-12-23T17:00", items=LIST[:5], status="pass")      # 5/13, việc khác không báo = 0


def _rows(cli, ym="2026-12"):
    return {r["sale"]: r for r in cli.get(f"/api/kpiscore?ym={ym}&_={datetime.now().timestamp()}").json()["rows"]}


def _days(cli, sale, ym="2026-12"):
    return {r["d"]: r for r in cli.get(f"/api/kpiscore/sale?sale={sale}&ym={ym}").json()["rows"]}


def test_todo_from():
    assert kpi_score.todo_from("2026-12") == "2026-12-21" == kpi_score.TODO_CRM_FROM
    assert kpi_score.todo_from("2026-11") is None and kpi_score.todo_from("2027-01") == "2027-01-01"


def test_todo_from_thang_v1_sau_moc(monkeypatch):
    monkeypatch.setattr(kpi_close, "RULES_FROM", "2027-03")
    assert kpi_score.todo_from("2027-02") == "2027-02-01" and kpi_score.todo_from("2026-12") == "2026-12-21"


def test_mau_so_rieng_tung_phan(client, clock):
    _seed(clock)
    admin = login(client, "admin", "admin-test")
    d = admin.get("/api/kpiscore?ym=2026-12").json()
    R = {r["sale"]: r for r in d["rows"]}
    a, b, ld = R["Sale XA"], R["Sale XB"], R["Leader X"]
    assert d["rules"] == "v1" and d["todo_from"] == "2026-12-21" and d["lead_auto_from"] == todo.LEAD_AUTO_FROM
    assert d["debt_no_data"] == ["2026-12-09", *OFF] and d["debt_rebuild"] == [] and set(OFF) <= set(d["no_data"])
    # Công nợ: 07/12 90% · 08/12 không nợ ai 100% · 21–24/12 90% — 09/12 và 10–19/12 không có số: không tính
    assert (a["debt"], a["debt_days"]) == (round(5.5 / 6 * 100, 1), 6) and (b["debt"], b["debt_days"]) == (90.0, 6)
    # to-do: XA 07, 08, 09 ĐẠT hết, 21/12 tự tính 12/13 List; 22/12 chờ soát, 23/12 nghỉ phép, 24/12 hôm nay — không tính
    assert (a["list"], a["list_days"], a["reply"], a["reply_days"]) == (round((3 + 12 / 13) / 4 * 100, 1), 4, 100.0, 4)
    assert (a["wait"], a["auto"], a["off_days"]) == (20, 15, 1)
    # XB: 07/12 10/13 · 08/12 không có số (bỏ qua) · 21/12 không báo = 0 · 22/12 ĐẠT hết · 23/12 5/13; hôm nay không tính
    assert (b["list"], b["list_days"], b["reply"]) == (round((10 / 13 + 0 + 1 + 5 / 13) / 4 * 100, 1), 4, 50.0)
    assert (b["wait"], b["auto"], b["off_days"]) == (0, 0, 0)
    # trưởng nhóm: 07/12 ĐẠT · 08/12 không có số · 21/12 (trước ngày tự ĐẠT 22/12) không báo = 0 · 22, 23/12 tự ĐẠT · 24/12 hôm nay
    assert (ld["list"], ld["list_days"], ld["debt"]) == (75.0, 4, 90.0)
    assert a["total"] == round((30 * a["debt"] + 20 * a["reply"] + 20 * a["teamwork"] + 30 * a["list"]) / 100, 1)


def test_tung_ngay_truoc_va_tu_21_12(client, clock):
    _seed(clock)
    admin = login(client, "admin", "admin-test")
    A = _days(admin, "Sale XA")
    assert A["2026-12-08"]["debt"] == 100.0 and A["2026-12-08"]["nodata"] == [] and A["2026-12-08"].get("debt_src") is None
    assert A["2026-12-09"]["debt"] is None and A["2026-12-09"]["nodata"] == ["debt"] and A["2026-12-09"]["list"] == 100.0
    assert A["2026-12-11"]["nodata"] == ["debt", "reply", "teamwork", "list"] and A["2026-12-11"]["list"] is None
    assert "wait" not in A["2026-12-09"] and "today" not in A["2026-12-09"]           # trước 21/12: cách cũ, không có chờ soát
    x = A["2026-12-21"]
    assert (x["list"], x["reply"], x["teamwork"], x["auto"], x["wait"], x["today"], x["off"]) == (
        round(12 / 13 * 100, 1), 100.0, 100.0, 15, 0, False, None)
    x = A["2026-12-22"]
    assert (x["list"], x["wait"], x["auto"], x["nodata"]) == (None, 15, 0, [])
    x = A["2026-12-23"]
    assert (x["off"], x["list"], x["debt"]) == ("leave", None, 90.0)
    x = A["2026-12-24"]
    assert (x["today"], x["list"], x["debt"], x["wait"]) == (True, None, 90.0, 5)
    B = _days(admin, "Sale XB")
    assert B["2026-12-08"]["nodata"] == ["reply", "teamwork", "list"] and B["2026-12-08"]["debt"] == 90.0
    assert B["2026-12-21"]["list"] == 0.0 and B["2026-12-21"]["nodata"] == []                  # từ 21/12: không báo = 0
    L = _days(admin, "Leader X")
    assert L["2026-12-21"]["list"] == 0.0 and L["2026-12-22"]["list"] == 100.0 and L["2026-12-22"]["wait"] == 0


def test_chot_thang_tu_tinh_het(client, clock):
    _seed(clock)
    sales = todo._sales(None)
    live = {r["sale"]: r for r in kpi_score.month_report(sales, "2026-12")["rows"]}
    fin = {r["sale"]: r for r in kpi_score.month_report(sales, "2026-12", final=True)["rows"]}
    # chốt: 22/12 (chờ soát) tự tính ĐẠT hết; 24/12 tính luôn — 5 việc đã báo ĐẠT, 8 việc List không báo = 0
    assert fin["Sale XA"]["list"] == round((4 + 12 / 13 + 5 / 13) / 6 * 100, 1) and fin["Sale XA"]["list_days"] == 6
    assert fin["Sale XA"]["wait"] == 0 and fin["Sale XA"]["auto"] == 35 and live["Sale XA"]["list_days"] == 4
    tw = kpi_score.todo_waiting([s["sale"] for s in sales], "2026-12")
    assert tw == {"Sale XA": {"sent": 35, "wait": 20, "old": 0}}


def test_thang_1_2027_khong_doi(client, clock):
    """Từ 01/2027 vẫn tính như cũ — kể cả khi có ngày công nợ tính bù: ngày đó to-do không có số (không thành 0%)."""
    clock.set(datetime(2027, 1, 7, 10, 0))
    _team()
    _debt(["2027-01-05", "2027-01-06"])
    _debt(["2027-01-04"], src="rebuild")
    _bao("Sale XA", "2027-01-05", "2027-01-05T17:00", status="pass")
    _bao("Sale XA", "2027-01-06", "2027-01-06T17:30", status="pass")
    admin = login(client, "admin", "admin-test")
    a = _rows(admin, "2027-01")["Sale XA"]
    assert (a["list"], a["list_days"], a["debt"], a["debt_days"]) == (100.0, 2, 90.0, 3)
    D = _days(admin, "Sale XA", "2027-01")
    assert D["2027-01-04"]["debt_src"] == "rebuild" and D["2027-01-04"]["list"] is None and D["2027-01-04"]["nodata"] == ["reply", "teamwork", "list"]


# ---------------------------------------------------------------------------
# Tính bù công nợ
# ---------------------------------------------------------------------------
def _cust(con, cid, debt, sale="Sale XA", manual=None):
    con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,sale_manual,debt) VALUES(?,?,?,1,?,?,?)",
                (cid, f"KH{cid}", f"Khách {cid}", sale, manual, debt))


def _inv(con, cid, d, total, status=1):
    con.execute("INSERT INTO invoices(code,customer_id,purchase_date,status,total) VALUES(?,?,?,?,?)",
                (f"HD{cid}-{d}-{total}", cid, f"{d} 10:00:00", status, total))


def test_tinh_bu_tai_hom_nay_bang_debt_aging(client):
    T = date.today()                                             # debt_aging tính tuổi nợ theo ngày của máy
    ago = lambda n: (T - timedelta(days=n)).isoformat()          # noqa: E731
    with db.cursor() as con:
        _cust(con, 1, 3e6)
        _inv(con, 1, ago(50), 2e6)
        _inv(con, 1, ago(10), 2e6)                               # còn nợ: 2tr HĐ 10 ngày + 1tr HĐ 50 ngày (quá hạn 20 ngày)
        _inv(con, 1, ago(5), 9e6, status=2)                      # hoá đơn huỷ: không tính
        _cust(con, 2, 5e6, manual="Sale XB")                     # nợ có từ trước dữ liệu CRM (4tr): quá hạn
        _inv(con, 2, ago(5), 1e6)
        _cust(con, 3, 0)
        _inv(con, 3, ago(70), 1e6)
        _cust(con, 4, 2e6)
        _inv(con, 4, ago(45), 2e6)
        con.execute("INSERT INTO debt_terms(customer_id,days,limit_amount) VALUES(4,60,1e6),(1,NULL,5e5)")
        con.execute("INSERT INTO returns(code,return_date,customer_id,total) VALUES('TH1',?,1,1e6)", (ago(3) + " 09:00:00",))
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(1,'TT1',?,5e5,1,0)", (T.isoformat() + " 08:00:00",))
    keys = ("debt", "term", "limit", "overdue", "overdue_days", "sale", "older")
    a = {c["id"]: tuple(c[k] for k in keys) for c in reports.debt_aging()["rows"] if c["debt"] > 0.5}
    b = {c["id"]: tuple(c[k] for k in keys) for c in reports.debt_on(T)}
    assert a == b and set(a) == {1, 2, 4}
    assert b[1][3:5] == (1e6, 20) and b[2][3:] == (4e6, 0, "Sale XB", True) and b[4][1:5] == (60, 1e6, 0, 0)
    limits = {r["customer_id"]: r["limit_amount"] for r in db.rows("SELECT customer_id, limit_amount FROM debt_terms WHERE limit_amount > 0")}
    for rule in ("and", "or"):                                   # gom theo sale như chốt hằng ngày (snapshot) = như tính bù
        assert kpi_score._debt_agg(((c, limits.get(c["id"])) for c in reports.debt_aging()["rows"]), rule) == \
            kpi_score._debt_agg(((c, c["limit"] if (c["limit"] or 0) > 0 else None) for c in reports.debt_on(T)), rule)


def _lich_su():
    """Khách 1: nay của Sale XB — 10/12 XD→XA (trước ngày tính), 18/12 XA→XC, 20/12 XC→XB; hạn nợ nay 15 ngày (20/12 đổi từ 30),
    hạn mức nay 1tr (20/12 hạ từ 4tr); nợ 15/12 = 3tr ở HĐ 10/11 (35 ngày). Khách 2: Sale XA, hạn nợ nay 60 ngày (20/12 đặt, trước đó hạn
    chung 30), hạn mức 1tr; nợ 2tr ở HĐ 01/11 (44 ngày)."""
    with db.cursor() as con:
        _cust(con, 1, 2.5e6, sale="Sale XB")
        _inv(con, 1, "2026-11-10", 3e6)
        _inv(con, 1, "2026-12-20", 1e6)                                       # sau 15/12: trừ ra
        con.execute("INSERT INTO returns(code,return_date,customer_id,total) VALUES('TH1','2026-12-19 10:00:00',1,5e5)")
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(1,'TT1','2026-12-18 09:00:00',1e6,1,0)")
        for at, o, n in (("2026-12-10 09:00:00", "Sale XD", "Sale XA"), ("2026-12-18 09:00:00", "Sale XA", "Sale XC"),
                         ("2026-12-20 09:00:00", "Sale XC", "Sale XB")):
            con.execute("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,src) VALUES(1,?,?,?,'kiot')", (o, n, at))
        _cust(con, 2, 2e6)
        _inv(con, 2, "2026-11-01", 2e6)
        con.execute("INSERT INTO debt_terms(customer_id,days,limit_amount) VALUES(1,15,1e6),(2,60,1e6)")
        for cid, f, o, n in ((1, "days", 30, 15), (1, "limit_amount", 4e6, 1e6), (2, "days", None, 60)):
            con.execute("INSERT INTO debt_terms_log(customer_id,field,old,new,src,at) VALUES(?,?,?,?,'tay','2026-12-20T09:00')", (cid, f, o, n))


def test_tinh_bu_lui_sale_han_no_han_muc(client, clock):
    clock.set(NOW)
    _lich_su()
    c15 = {c["id"]: c for c in reports.debt_on("2026-12-15")}
    assert (c15[1]["sale"], c15[1]["debt"], c15[1]["term"], c15[1]["limit"], c15[1]["overdue_days"]) == ("Sale XA", 3e6, 30, 4e6, 5)
    assert (c15[2]["sale"], c15[2]["term"], c15[2]["limit"], c15[2]["overdue_days"]) == ("Sale XA", 30, 1e6, 14)
    c19 = {c["id"]: c for c in reports.debt_on("2026-12-19")}
    assert (c19[1]["sale"], c19[1]["debt"]) == ("Sale XC", 1.5e6)
    now = {c["id"]: c for c in reports.debt_on(NOW.date())}
    assert (now[1]["sale"], now[1]["term"], now[1]["limit"], now[2]["term"]) == ("Sale XB", 15, 1e6, 60)
    p = kpi_score.rebuild("2026-12-15", "2026-12-15")
    # khách 1: quá hạn 5 ngày nhưng chưa vượt hạn mức 4tr (quy tắc "and") · khách 2: quá 14 ngày và vượt 1tr
    assert p["days"] == {"2026-12-15": {"Sale XA": {"owing": 2, "overdue": 1, "list": [
        {"code": "KH2", "name": "Khách 2", "debt": 2000000, "days": 14, "limit": 1e6}]}}}
    assert p["write"] is False and p["written"] == 0 and not db.one("SELECT 1 x FROM kpi_debt_daily")


def test_tinh_bu_khong_ghi_de_bo_ngay(client, clock):
    clock.set(NOW)
    _lich_su()
    _debt(["2026-12-21"], sales=("Sale XB",), owing=7, overdue=2)
    old = dict(db.one("SELECT * FROM kpi_debt_daily WHERE d='2026-12-21'"))
    p = kpi_score.rebuild("2026-12-19", "2026-12-26")
    assert sorted(p["days"]) == ["2026-12-19", "2026-12-22", "2026-12-23"]
    assert [(x["d"], x["why"]) for x in p["skipped"]] == [("2026-12-20", "sunday"), ("2026-12-21", "has"), ("2026-12-24", "today"),
                                                          ("2026-12-25", "future"), ("2026-12-26", "future")]
    assert db.one("SELECT COUNT(*) n FROM kpi_debt_daily")["n"] == 1                  # xem trước: không ghi
    w = kpi_score.rebuild("2026-12-19", "2026-12-26", write=True, by="admin", by_name="Quản trị")
    assert w["written"] == w["rows"] == sum(len(v) for v in p["days"].values()) > 0
    assert dict(db.one("SELECT * FROM kpi_debt_daily WHERE d='2026-12-21'")) == old    # ngày đã có số: giữ nguyên
    rb = db.rows("SELECT d, sale, src, at FROM kpi_debt_daily WHERE d<>'2026-12-21' ORDER BY d, sale")
    assert {r["d"] for r in rb} == {"2026-12-19", "2026-12-22", "2026-12-23"} and {(r["src"], r["at"]) for r in rb} == {("rebuild", "2026-12-24T10:00")}
    log = db.rows("SELECT ym, action, by_user, by_name, note, data FROM kpi_close_log")
    assert [(x["ym"], x["action"], x["by_user"], x["by_name"]) for x in log] == [("2026-12", "rebuild_debt", "admin", "Quản trị")]
    assert "3 ngày" in log[0]["note"] and json.loads(log[0]["data"])["days"] == ["2026-12-19", "2026-12-22", "2026-12-23"]
    again = kpi_score.rebuild("2026-12-19", "2026-12-23", write=True)                   # chạy lại: mọi ngày đã có số
    assert again["written"] == 0 and again["days"] == {} and len(db.rows("SELECT id FROM kpi_close_log")) == 1
    with db.cursor() as con:                                                            # tháng đã chốt KPI: không tính bù
        con.execute("INSERT INTO kpi_close(ym,data,closed_by,closed_at) VALUES('2026-11','{}','admin','2026-12-03T09:00')")
    assert [x["why"] for x in kpi_score.rebuild("2026-11-28", "2026-11-28")["skipped"]] == ["closed"]


def test_snap_at_va_khach_qua_han_bo_dong_tinh_bu(client, clock):
    clock.set(NOW)
    _team()
    _lich_su()
    _debt(["2026-12-21"], sales=("Sale XA",), owing=3, overdue=0)
    with db.cursor() as con:
        con.execute("UPDATE kpi_debt_daily SET at='2026-12-21T23:00', detail=? WHERE d='2026-12-21'",
                    (json.dumps([{"code": "KH9", "name": "Khách 9", "debt": 1, "days": 1, "limit": None}]),))
    kpi_score.rebuild("2026-12-22", "2026-12-23", write=True, by="admin")
    admin = login(client, "admin", "admin-test")
    d = admin.get("/api/kpiscore?ym=2026-12").json()
    assert d["snap_at"] == "2026-12-21T23:00" and d["debt_rebuild"] == ["2026-12-22", "2026-12-23"]
    s = admin.get("/api/kpiscore/sale?sale=Sale XA&ym=2026-12").json()
    assert s["overdue_d"] == "2026-12-21" and s["overdue_list"][0]["code"] == "KH9"      # danh sách quá hạn: lần CRM tự chốt gần nhất
    D = {r["d"]: r for r in s["rows"]}
    assert D["2026-12-22"]["debt_src"] == "rebuild" and D["2026-12-21"]["debt_src"] is None


def test_api_tinh_bu_chi_quan_ly(client, clock):
    clock.set(NOW)
    _team()
    _lich_su()
    for u in ("sale.xa", "lead.x"):
        assert login(client, u).post("/api/kpiscore/rebuild", json={"from": "2026-12-15", "to": "2026-12-16"}).status_code == 403
    admin = login(client, "admin", "admin-test")
    r = admin.post("/api/kpiscore/rebuild", json={"from": "2026-12-15", "to": "2026-12-16"})
    assert r.status_code == 200 and r.json()["write"] is False and set(r.json()["days"]) == {"2026-12-15", "2026-12-16"}
    assert not db.one("SELECT 1 x FROM kpi_debt_daily")                                  # mặc định chỉ xem trước
    assert admin.post("/api/kpiscore/rebuild", json={"from": "2026-12-15", "to": "2026-12-16", "write": "true"}).json()["written"] == 0
    r = admin.post("/api/kpiscore/rebuild", json={"from": "2026-12-15", "to": "2026-12-16", "write": True}).json()
    assert r["written"] == 2 and db.one("SELECT COUNT(*) n FROM kpi_debt_daily WHERE src='rebuild'")["n"] == 2
    assert db.one("SELECT by_user FROM kpi_close_log WHERE action='rebuild_debt'")["by_user"] == "admin"
    for body in ({"from": "15/12/2026"}, {"from": "2026-12-16", "to": "2026-12-15"}, {"from": "2026-09-01", "to": "2026-12-15"}):
        assert admin.post("/api/kpiscore/rebuild", json=body).status_code == 400


def test_tinh_bu_khong_lam_todo_thanh_0(client, clock):
    _seed(clock)
    with db.cursor() as con:                                     # khách nợ để ngày tính bù có dòng của sale
        _cust(con, 1, 2e6, sale="Sale XA")
        _inv(con, 1, "2026-11-01", 2e6)
        _cust(con, 2, 1e6, sale="Sale XB")
        _inv(con, 2, "2026-12-01", 1e6)
    admin = login(client, "admin", "admin-test")
    before = _rows(admin)
    w = kpi_score.rebuild("2026-12-09", "2026-12-19", write=True, by="admin")
    assert sorted(w["days"]) == ["2026-12-09", *OFF] and [x["d"] for x in w["skipped"]] == ["2026-12-13"]   # 09/12 chỉ có to-do: tính bù
    after = _rows(admin)
    for s in ("Sale XA", "Sale XB", "Leader X"):
        for k in ("reply", "teamwork", "list"):
            assert (after[s][k], after[s][k + "_days"]) == (before[s][k], before[s][k + "_days"]), (s, k)
        assert after[s]["debt_days"] == before[s]["debt_days"] + 1 + len(OFF)
    assert after["Leader X"]["debt"] > before["Leader X"]["debt"]                        # không nợ ai các ngày tính bù: 100%
    d = admin.get("/api/kpiscore?ym=2026-12").json()
    assert d["debt_rebuild"] == ["2026-12-09", *OFF] and d["debt_no_data"] == []
    x = _days(admin, "Sale XA")["2026-12-11"]
    assert (x["debt_src"], x["owing"], x["list"], x["nodata"]) == ("rebuild", 1, None, ["reply", "teamwork", "list"])


# ---------------------------------------------------------------------------
# Giao diện (Node): cửa sổ từng ngày kpsSale + dòng giải thích kpsV1Note của tháng 12/2026
# ---------------------------------------------------------------------------
NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")


def _line(start):
    a = SRC.index(start)
    return SRC[a:SRC.index("\n", a) + 1]


def _until(start, end):
    a = SRC.index(start)
    return SRC[a:SRC.index(end, a)]


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


@NODE
def test_giao_dien_thang_12(client, clock, tmp_path):
    _seed(clock)
    _debt(["2026-12-11"], sales=("Sale XA",), owing=4, overdue=0, src="rebuild")         # 11/12: công nợ CRM tính bù
    admin = login(client, "admin", "admin-test")
    S = admin.get("/api/kpiscore/sale?sale=Sale XA&ym=2026-12").json()
    M = admin.get("/api/kpiscore?ym=2026-12").json()
    code = "".join(_line(x) for x in ("const dmy=", "const esc=", "const fmt=", "const okrNum=", "const kpsPct=", "const kpiMM=",
                                      "const kpiV2=", "const kpiNa=", "const kpiNaT=")) + _until("// tháng trước 01/2027 (rules v1)", "function kpsCfg(")
    js = f"""let html='';const state={{kpiYm:'2026-12',kpsD:{{auto_hours:48}}}};const iso=d=>'2026-12-24';
const api=async()=>JSON.parse(JSON.stringify(DATA));const evModal=h=>{{html=h}};const $=()=>({{style:{{}}}});const closeModal=()=>{{}};
const DATA={json.dumps(S, ensure_ascii=False)};const MR={json.dumps(M, ensure_ascii=False)};
{code}
await kpsSale('Sale XA');
const row=d=>{{const k=d.slice(8,10)+'/'+d.slice(5,7),m=html.match(new RegExp('<tr><td>[^<]* '+k+'.*?</tr>'));return m?m[0]:''}};
console.log(JSON.stringify({{html,rows:Object.fromEntries(['2026-12-08','2026-12-09','2026-12-10','2026-12-11','2026-12-21','2026-12-22','2026-12-23','2026-12-24'].map(d=>[d,row(d)])),
  note:kpsV1Note(MR,48,false)}}))"""
    out = _node(js, tmp_path)
    R, h = out["rows"], out["html"]
    nd = "ngày này chưa có số — sheet cũ chưa ghi / CRM chưa chạy — không tính vào % tháng"
    assert R["2026-12-10"].count("không có số liệu") == 1 and f'title="{nd}"' in R["2026-12-10"] and 'colspan="7"' in R["2026-12-10"]
    assert R["2026-12-09"].count("không có số liệu") == 1 and 'colspan="3"' in R["2026-12-09"] and "100%" in R["2026-12-09"]
    assert "tính bù" in R["2026-12-11"] and "khách đổi sale sau đó tính cho sale cũ" in R["2026-12-11"] and R["2026-12-11"].count("không có số liệu") == 1
    assert ">0%<" not in R["2026-12-10"] + R["2026-12-11"] + R["2026-12-09"] and "100%" in R["2026-12-08"] + R["2026-12-11"]
    assert "92,3%" in R["2026-12-21"] and "15 tự tính" in R["2026-12-21"]
    assert "⏳ 15" in R["2026-12-22"] and R["2026-12-23"].count(">Nghỉ<") == 3 and R["2026-12-24"].count(">chưa tính<") == 3
    assert "hôm nay" in R["2026-12-24"] and ">Chờ soát</th>" in h
    assert "Từ 21/12 tính như từ 01/2027" in h and "Không có số liệu" in h and "Tính bù" in h and "trưởng nhóm sale tự ĐẠT to-do từ 22/12" in h
    n = out["note"]
    assert "mỗi phần = trung bình các ngày phần đó có số" in n and "Công nợ không có số: 09/12, 10/12, 12/12" in n
    assert "Công nợ 11/12 do CRM <b>tính bù</b>" in n and "To-do trước 21/12" in n and "<b>từ 21/12</b> tính như từ 01/2027" in n
    assert "Trưởng nhóm sale tự ĐẠT to-do từ 22/12." in n
