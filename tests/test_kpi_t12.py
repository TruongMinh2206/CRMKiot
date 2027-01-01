"""KPI chấm điểm tháng 12/2026 (trước kpi_close.RULES_FROM — "v1"):
- mỗi phần một mẫu số = số ngày phần đó có số của sale (*_days): ngày không có dòng kpi_debt_daily nào không tính Công nợ (không phải 0%),
  ngày CRM đã chốt mà sale không nợ ai = 100%, ngày chỉ có số sheet cũ mà sheet không ghi sale = không có số (cả dòng sheet nhập trước khi
  có cột src); trước kpi_score.TODO_CRM_FROM, ngày sale không có việc nào đã báo / đã chấm: phần nào sheet cũ không có số thì bỏ qua;
- từ TODO_CRM_FROM (21/12) to-do tính như 01/2027: đã báo quá 48 giờ chưa chấm thì tự tính, trong hạn là chờ soát, chốt tháng tự tính
  hết, không báo = 0, không tính hôm nay / ngày nghỉ cả ngày của sale; trưởng nhóm sale vẫn tự ĐẠT (todo.LEAD_AUTO_FROM);
- nhập sheet (/api/kpiscore/import) ghi src = 'sheet', "chốt lần cuối" không lấy giờ nhập;
- tính bù công nợ (kpi_score.rebuild, reports.debt_on): tại hôm nay ra đúng như debt_aging(); lùi sale theo cust_sale_log (tên đã gộp / đã
  bỏ ở Cài đặt), hạn nợ / hạn mức theo debt_terms_log; không ghi đè ngày đã có số (kể cả ngày vừa có số lúc đang tính), bỏ Chủ nhật / hôm
  nay / tương lai / tháng đã chốt / trước tháng bắt đầu dùng / ngày không ai nợ; mỗi tháng một dòng nhật ký; src = 'rebuild'; snap_at bỏ
  dòng tính bù; đang đồng bộ KiotViet → 409; xem trước GET (không báo "có cập nhật"), ghi POST write = true, gỡ /rebuild/undo — chỉ quản
  lý; ngày tính bù không làm to-do thành 0%;
- giao diện kpsSale / kpsV1Note / kpsDebtRule / kpsCfg (Node): "không có số liệu", "tính bù", "số kế toán" (ngày số sheet / file kế toán
  liệt kê một chỗ — kpsDebtRule), "chờ soát", "chưa tính", "Nghỉ", to-do từ 21/12.
Tên giả, dữ liệu giả."""
import json
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta

import pytest
from fastapi import HTTPException

from app import db, kpi_close, kpi_score, live, reports, sync, todo, work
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
    """Tháng 12 giả: 07–08/12 có số sheet cũ (08/12 sheet không ghi XA), 09/12 chỉ có to-do (XB chỉ có số sheet List), 10–19/12 trống
    hoàn toàn, từ 21/12 CRM tự chốt (22/12 XA không nợ ai) và nhận báo to-do. (Ngày lẫn số kế toán và số CRM: test_kpi_dem_no.)"""
    clock.set(NOW)
    _team()
    pid = add_person("Người XA", username="sale.xa", dept="SALE")
    with db.cursor() as con:
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,'2026-12-23','P')", (pid,))     # XA nghỉ phép cả ngày 23/12
        # 09/12: sheet cũ chỉ ghi List công việc của XB, XB không có việc nào đã báo / đã chấm
        con.execute("INSERT INTO kpi_day_manual(d,sale,part,pct,source,at) VALUES('2026-12-09','Sale XB','list',0.5,'sheet','2026-12-21T15:01')")
    _debt(["2026-12-07"], src="sheet")
    _debt(["2026-12-08"], sales=("Leader X", "Sale XB"), src="sheet")     # 08/12: sheet không ghi XA → không có số liệu (không phải 100%)
    _debt(["2026-12-21", "2026-12-23", "2026-12-24"])
    _debt(["2026-12-22"], sales=("Leader X", "Sale XB"))                  # 22/12 CRM tự chốt: XA không nợ ai → 100%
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
    assert d["debt_sheet"] == ["2026-12-07", "2026-12-08"]
    # Công nợ XA: 07/12 90% · 08/12 sheet cũ không ghi XA: không có số (không phải 100%) · 21, 23, 24/12 90% · 22/12 CRM tự chốt mà XA
    # không nợ ai: 100% — 09/12 và 10–19/12 không có số: không tính
    assert (a["debt"], a["debt_days"]) == (92.0, 5) and (b["debt"], b["debt_days"]) == (90.0, 6)
    # to-do: XA 07, 08, 09 ĐẠT hết, 21/12 tự tính 12/13 List; 22/12 chờ soát, 23/12 nghỉ phép, 24/12 hôm nay — không tính
    assert (a["list"], a["list_days"], a["reply"], a["reply_days"]) == (round((3 + 12 / 13) / 4 * 100, 1), 4, 100.0, 4)
    assert (a["wait"], a["auto"], a["off_days"]) == (20, 15, 1)
    # XB: 07/12 10/13 · 08/12 không có số (bỏ qua) · 09/12 chỉ có số sheet List 50% (Trả lời KH / Làm việc nhóm không có số, không tính 0)
    # · 21/12 không báo = 0 · 22/12 ĐẠT hết · 23/12 5/13; hôm nay không tính
    assert (b["list"], b["list_days"], b["reply"], b["reply_days"], b["teamwork_days"]) == (
        round((10 / 13 + 0.5 + 0 + 1 + 5 / 13) / 5 * 100, 1), 5, 50.0, 4, 4)
    assert (b["wait"], b["auto"], b["off_days"]) == (0, 0, 0)
    # trưởng nhóm: 07/12 ĐẠT · 08/12 không có số · 21, 22, 23/12 tự ĐẠT (todo.LEAD_AUTO_FROM 21/12) · 24/12 hôm nay
    assert (ld["list"], ld["list_days"], ld["debt"]) == (100.0, 4, 90.0)
    assert a["total"] == round((30 * a["debt"] + 20 * a["reply"] + 20 * a["teamwork"] + 30 * a["list"]) / 100, 1)


def test_tung_ngay_truoc_va_tu_21_12(client, clock):
    _seed(clock)
    admin = login(client, "admin", "admin-test")
    A = _days(admin, "Sale XA")
    # 07/12 số sheet: nhãn "số kế toán" (debt_src = 'sheet' — nhánh kpi-dem-no-ke-toan ghi nhãn cho mọi dòng sheet / file kế toán, _SHEET)
    assert A["2026-12-07"]["debt"] == 90.0 and A["2026-12-07"]["nodata"] == [] and A["2026-12-07"]["debt_src"] == "sheet"
    x = A["2026-12-08"]                                                                       # sheet cũ không ghi XA: không có số
    assert (x["debt"], x["owing"], x["nodata"], x["list"]) == (None, None, ["debt"], 100.0)
    assert A["2026-12-09"]["debt"] is None and A["2026-12-09"]["nodata"] == ["debt"] and A["2026-12-09"]["list"] == 100.0
    assert A["2026-12-11"]["nodata"] == ["debt", "reply", "teamwork", "list"] and A["2026-12-11"]["list"] is None
    assert "wait" not in A["2026-12-09"] and "today" not in A["2026-12-09"]           # trước 21/12: cách cũ, không có chờ soát
    x = A["2026-12-21"]
    assert (x["list"], x["reply"], x["teamwork"], x["auto"], x["wait"], x["today"], x["off"]) == (
        round(12 / 13 * 100, 1), 100.0, 100.0, 15, 0, False, None)
    x = A["2026-12-22"]                                                                       # CRM tự chốt, XA không nợ ai: 100%
    assert (x["list"], x["wait"], x["auto"], x["nodata"], x["debt"], x["owing"]) == (None, 15, 0, [], 100.0, 0)
    x = A["2026-12-23"]
    assert (x["off"], x["list"], x["debt"]) == ("leave", None, 90.0)
    x = A["2026-12-24"]
    assert (x["today"], x["list"], x["debt"], x["wait"]) == (True, None, 90.0, 5)
    B = _days(admin, "Sale XB")
    assert B["2026-12-08"]["nodata"] == ["reply", "teamwork", "list"] and B["2026-12-08"]["debt"] == 90.0
    x = B["2026-12-09"]                          # chỉ có số sheet List, không có việc nào: hai phần còn lại không có số (không phải 0%)
    assert (x["list"], x["reply"], x["teamwork"], x["nodata"]) == (50.0, None, None, ["debt", "reply", "teamwork"])
    assert B["2026-12-21"]["list"] == 0.0 and B["2026-12-21"]["nodata"] == []                  # từ 21/12: không báo = 0
    L = _days(admin, "Leader X")
    assert L["2026-12-21"]["list"] == 100.0 and L["2026-12-22"]["list"] == 100.0 and L["2026-12-22"]["wait"] == 0


def test_chot_thang_tu_tinh_het(client, clock):
    _seed(clock)
    sales = todo._sales(None)
    cur = {r["sale"]: r for r in kpi_score.month_report(sales, "2026-12")["rows"]}
    fin = {r["sale"]: r for r in kpi_score.month_report(sales, "2026-12", final=True)["rows"]}
    # chốt: 22/12 (chờ soát) tự tính ĐẠT hết; 24/12 tính luôn — 5 việc đã báo ĐẠT, 8 việc List không báo = 0
    assert fin["Sale XA"]["list"] == round((4 + 12 / 13 + 5 / 13) / 6 * 100, 1) and fin["Sale XA"]["list_days"] == 6
    assert fin["Sale XA"]["wait"] == 0 and fin["Sale XA"]["auto"] == 35 and cur["Sale XA"]["list_days"] == 4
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
# Số công nợ nhập từ sheet KPI cũ
# ---------------------------------------------------------------------------
def test_dong_sheet_cu_truoc_khi_co_cot_src(client, clock):
    """Dòng nhập từ sheet trước khi có cột src (src trống, ghi sau ngày đó từ 2 ngày) là số sheet; CRM tự chốt (src trống, ghi trong chính
    ngày đó — kể cả lượt xong sau nửa đêm) thì không; ngày lẫn hai nguồn tính như ngày CRM đã chốt (sale không có dòng = không nợ ai)."""
    clock.set(NOW)
    with db.cursor() as con:
        for d, sale, at, src in (("2026-12-01", "Sale XA", "2026-12-21T15:01", None),            # sheet cũ, nhập ngày 21/12
                                 ("2026-12-02", "Sale XA", "2026-12-02T23:40", None),            # CRM tự chốt
                                 ("2026-12-03", "Sale XA", "2026-12-04T00:00", None),            # CRM tự chốt, lượt xong sau nửa đêm
                                 ("2026-12-04", "Sale XA", "2026-12-21T15:01", None), ("2026-12-04", "Sale XB", "2026-12-04T23:00", None),
                                 ("2026-12-05", "Sale XA", "2026-12-21T15:01", "sheet"), ("2026-12-05", "Sale XB", "2026-12-21T15:02", None)):
            con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at,src) VALUES(?,?,1,0,'[]',?,?)", (d, sale, at, src))
    assert kpi_score._snap_src(["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-07"]) == {
        "2026-12-01": "sheet", "2026-12-02": "", "2026-12-03": "", "2026-12-04": "", "2026-12-05": "sheet"}
    for src, want in (("", (0, 0, 1.0, None)), ("rebuild", (0, 0, 1.0, None)), ("sheet", (None, None, None, ["debt"])), (None, (None, None, None, ["debt"]))):
        row = {}
        kpi_score._debt_cell(row, None, src)                    # sale không có dòng ngày đó
        assert (row.get("owing"), row.get("overdue"), row["debt"], row.get("nodata")) == want, src


def test_nhap_sheet_ghi_src_sheet(client, clock):
    """/api/kpiscore/import ghi src = 'sheet' — cả khi ghi đè dòng CRM đã tự chốt; "chốt lần cuối" không lấy giờ nhập sheet."""
    clock.set(NOW)
    _team()
    _debt(["2026-12-21"])                                                                     # CRM tự chốt 21/12 23:00, cả ba sale
    _debt(["2026-12-22"], sales=("Leader X", "Sale XB"))                                      # 22/12: XA không nợ ai
    admin = login(client, "admin", "admin-test")
    r = admin.post("/api/kpiscore/import", json={"rows": [{"d": "2026-12-21", "sale": "Sale XA", "owing": 5, "overdue": 1},
                                                          {"d": "2026-12-19", "sale": "Sale XB", "owing": 4, "overdue": 0}]}).json()
    assert r["debt_days"] == 2
    got = {(x["d"], x["sale"]): (x["src"], x["at"]) for x in db.rows("SELECT d, sale, src, at FROM kpi_debt_daily")}
    assert got[("2026-12-21", "Sale XA")] == ("sheet", "2026-12-24T10:00") and got[("2026-12-19", "Sale XB")][0] == "sheet"
    assert got[("2026-12-21", "Sale XB")] == (None, "2026-12-21T23:00")                     # dòng CRM tự chốt khác giữ nguyên
    assert kpi_score.last_snap_at() == "2026-12-22T23:00" == admin.get("/api/kpiscore?ym=2026-12").json()["snap_at"]
    D = _days(admin, "Sale XA")
    assert (D["2026-12-21"]["owing"], D["2026-12-21"]["overdue"], D["2026-12-22"]["debt"]) == (5, 1, 100.0)
    assert D["2026-12-19"]["debt"] is None and D["2026-12-19"]["nodata"][0] == "debt"        # chỉ có số sheet, sheet không ghi XA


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
    T = work.today()                                             # debt_aging tính tuổi nợ theo ngày VN của CRM (đồng hồ giả)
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
    _start()


def _start(d="2026-12-01"):
    """Ngày bắt đầu dùng KPI chấm điểm (ngày chốt công nợ đầu tiên — một dòng sheet cũ của sale không có trong team): tính bù chỉ lấp ngày từ
    tháng đó."""
    _debt([d], sales=("Sale XZ",), owing=1, overdue=0, src="sheet")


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
    assert p["write"] is False and p["written"] == 0 and not db.one("SELECT 1 x FROM kpi_debt_daily WHERE src='rebuild'")


def test_tinh_bu_khong_ghi_de_bo_ngay(client, clock):
    clock.set(NOW)
    _lich_su()
    _debt(["2026-12-21"], sales=("Sale XB",), owing=7, overdue=2)
    old = dict(db.one("SELECT * FROM kpi_debt_daily WHERE d='2026-12-21'"))
    p = kpi_score.rebuild("2026-12-19", "2026-12-26")
    assert sorted(p["days"]) == ["2026-12-19", "2026-12-22", "2026-12-23"]
    assert [(x["d"], x["why"]) for x in p["skipped"]] == [("2026-12-20", "sunday"), ("2026-12-21", "has"), ("2026-12-24", "today"),
                                                          ("2026-12-25", "future"), ("2026-12-26", "future")]
    assert not db.one("SELECT 1 x FROM kpi_debt_daily WHERE src='rebuild'")             # xem trước: không ghi
    w = kpi_score.rebuild("2026-12-19", "2026-12-26", write=True, by="admin", by_name="Quản trị")
    assert w["written"] == w["rows"] == sum(len(v) for v in p["days"].values()) > 0
    assert dict(db.one("SELECT * FROM kpi_debt_daily WHERE d='2026-12-21'")) == old    # ngày đã có số: giữ nguyên
    rb = db.rows("SELECT d, sale, src, at FROM kpi_debt_daily WHERE d BETWEEN '2026-12-19' AND '2026-12-26' AND d<>'2026-12-21' ORDER BY d, sale")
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
    """Xem trước: GET (chỉ đọc — trang KPI của người khác không hiện "có cập nhật"); ghi: POST kèm write = true; chỉ quản lý."""
    clock.set(NOW)
    _team()
    _lich_su()
    q, body = "/api/kpiscore/rebuild?from=2026-12-15&to=2026-12-16", {"from": "2026-12-15", "to": "2026-12-16"}
    for u in ("sale.xa", "lead.x"):
        c = login(client, u)
        assert c.get(q).status_code == 403 and c.post("/api/kpiscore/rebuild", json={**body, "write": True}).status_code == 403
        assert c.post("/api/kpiscore/rebuild/undo", json=body).status_code == 403
    admin = login(client, "admin", "admin-test")
    s0 = live._seq[0]
    r = admin.get(q)
    assert r.status_code == 200 and r.json()["write"] is False and set(r.json()["days"]) == {"2026-12-15", "2026-12-16"}
    assert not [e for e in list(live._events) if e["seq"] > s0]                          # xem trước không báo "có cập nhật"
    assert not db.one("SELECT 1 x FROM kpi_debt_daily WHERE src='rebuild'")
    for b in (body, {**body, "write": "true"}):                                          # POST chỉ để ghi: thiếu write = true → 400
        r = admin.post("/api/kpiscore/rebuild", json=b)
        assert r.status_code == 400 and "GET /api/kpiscore/rebuild" in r.json()["detail"]
    assert not db.one("SELECT 1 x FROM kpi_debt_daily WHERE src='rebuild'")
    r = admin.post("/api/kpiscore/rebuild", json={**body, "write": True}).json()
    assert r["written"] == 2 and db.one("SELECT COUNT(*) n FROM kpi_debt_daily WHERE src='rebuild'")["n"] == 2
    assert any(e["area"] == "kpi" for e in list(live._events) if e["seq"] > s0)
    assert db.one("SELECT by_user FROM kpi_close_log WHERE action='rebuild_debt'")["by_user"] == "admin"
    for bad in ("from=15/12/2026", "from=2026-12-16&to=2026-12-15", "from=2026-09-01&to=2026-12-15"):
        assert admin.get("/api/kpiscore/rebuild?" + bad).status_code == 400
    for b in ({"from": "15/12/2026", "write": True}, {"from": "2026-12-16", "to": "2026-12-15", "write": True},
              {"from": "2026-09-01", "to": "2026-12-15", "write": True}, [1]):
        assert admin.post("/api/kpiscore/rebuild", json=b).status_code == 400


def test_go_tinh_bu(client, clock):
    """Gỡ tính bù: chỉ xoá dòng src = 'rebuild' trong khoảng ngày (số CRM tự chốt / sheet giữ nguyên), tháng đã chốt không gỡ, có nhật ký."""
    clock.set(NOW)
    _team()
    _lich_su()
    _debt(["2026-12-21"], sales=("Sale XB",), owing=7, overdue=2)
    w = kpi_score.rebuild("2026-12-15", "2026-12-22", write=True, by="admin")
    per = {d: len(v) for d, v in w["days"].items()}
    assert per == {"2026-12-15": 1, "2026-12-16": 1, "2026-12-17": 1, "2026-12-18": 2, "2026-12-19": 2, "2026-12-22": 2}
    admin = login(client, "admin", "admin-test")
    r = admin.post("/api/kpiscore/rebuild/undo", json={"from": "2026-12-15", "to": "2026-12-18"}).json()
    assert (r["removed"], r["days"], r["skipped_closed"]) == (5, ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"], [])
    left = db.rows("SELECT d, COALESCE(src,'') src FROM kpi_debt_daily WHERE d BETWEEN '2026-12-15' AND '2026-12-22' ORDER BY d, sale")
    assert [(x["d"], x["src"]) for x in left] == [("2026-12-19", "rebuild")] * 2 + [("2026-12-21", "")] + [("2026-12-22", "rebuild")] * 2
    log = db.rows("SELECT ym, action, by_user, note FROM kpi_close_log WHERE action='rebuild_debt_undo'")
    assert [(x["ym"], x["by_user"]) for x in log] == [("2026-12", "admin")] and "4 ngày, 5 dòng" in log[0]["note"]
    with db.cursor() as con:                                                            # tháng đã chốt KPI: không gỡ
        con.execute("INSERT INTO kpi_close(ym,data,closed_by,closed_at) VALUES('2026-12','{}','admin','2027-01-03T09:00')")
    r = kpi_score.rebuild_undo("2026-12-15", "2026-12-31", by="admin")
    assert (r["removed"], r["days"], r["skipped_closed"]) == (0, [], ["2026-12-19", "2026-12-22"])
    assert db.one("SELECT COUNT(*) n FROM kpi_debt_daily WHERE src='rebuild'")["n"] == 4
    assert db.one("SELECT COUNT(*) n FROM kpi_close_log WHERE action='rebuild_debt_undo'")["n"] == 1    # không gỡ gì: không ghi nhật ký


def test_tinh_bu_ngay_vua_co_so_va_ngay_khong_ai_no(client, clock, monkeypatch):
    """Ngày vừa có số đúng lúc đang tính: không ghi đè, không nằm trong kết quả; ngày không khách nào nợ: bỏ qua (không có dòng để ghi),
    không ghi nhật ký — chạy lại cũng không thêm dòng nhật ký."""
    clock.set(NOW)
    _lich_su()
    real = reports.debt_on

    def fake(d):
        k = str(d)[:10]
        if k == "2026-12-16":
            return []
        if k == "2026-12-17":
            with db.cursor() as con:
                con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at,src) VALUES('2026-12-17','Sale XB',3,1,'[]','2026-12-24T10:00','sheet')")
        return real(d)
    monkeypatch.setattr(reports, "debt_on", fake)
    w = kpi_score.rebuild("2026-12-15", "2026-12-17", write=True, by="admin")
    assert sorted(w["days"]) == ["2026-12-15"] and w["rows"] == w["written"] == 1
    assert [(x["d"], x["why"]) for x in w["skipped"]] == [("2026-12-16", "empty"), ("2026-12-17", "has")]
    log = db.rows("SELECT note, data FROM kpi_close_log WHERE action='rebuild_debt'")
    assert len(log) == 1 and json.loads(log[0]["data"])["days"] == ["2026-12-15"] and "1 ngày, 1 dòng" in log[0]["note"]
    assert dict(db.one("SELECT owing, overdue, src FROM kpi_debt_daily WHERE d='2026-12-17'")) == {"owing": 3, "overdue": 1, "src": "sheet"}
    p = kpi_score.rebuild("2026-12-16", "2026-12-16")
    assert (p["days"], [x["why"] for x in p["skipped"]]) == ({}, ["empty"])
    assert kpi_score.rebuild("2026-12-16", "2026-12-16", write=True)["written"] == 0 and len(db.rows("SELECT id FROM kpi_close_log")) == 1


def test_tinh_bu_tu_thang_bat_dau_va_qua_hai_thang(client, clock):
    """Không tính bù trước tháng bắt đầu dùng KPI chấm điểm (chưa có số chốt nào → không tính); khoảng qua hai tháng: mỗi tháng một dòng
    nhật ký."""
    clock.set(NOW)
    with db.cursor() as con:
        _cust(con, 1, 2e6)
        _inv(con, 1, "2026-10-01", 2e6)
    assert {x["why"] for x in kpi_score.rebuild("2026-12-14", "2026-12-15", write=True)["skipped"]} == {"before"}
    _start("2026-12-07")                                                                  # bắt đầu 07/12 → tính bù được từ 01/12
    w = kpi_score.rebuild("2026-11-27", "2026-12-02", write=True, by="admin")
    assert sorted(w["days"]) == ["2026-12-01", "2026-12-02"]
    assert [(x["d"], x["why"]) for x in w["skipped"]] == [("2026-11-27", "before"), ("2026-11-28", "before"), ("2026-11-29", "sunday"),
                                                          ("2026-11-30", "before")]
    assert not db.one("SELECT 1 x FROM kpi_debt_daily WHERE d < '2026-12-01'") and kpi_score.started() == date(2026, 12, 1)
    _start("2026-11-02")                                                                  # bắt đầu từ 11/2026
    w = kpi_score.rebuild("2026-11-27", "2026-12-03", write=True, by="admin")
    assert sorted(w["days"]) == ["2026-11-27", "2026-11-28", "2026-11-30", "2026-12-03"]
    log = {x["ym"]: json.loads(x["data"])["days"] for x in db.rows("SELECT ym, data FROM kpi_close_log WHERE action='rebuild_debt' AND id > 1")}
    assert log == {"2026-11": ["2026-11-27", "2026-11-28", "2026-11-30"], "2026-12": ["2026-12-03"]}


def test_tinh_bu_khi_dang_dong_bo(client, clock, monkeypatch):
    """Đang đồng bộ KiotViet (lượt đầy đủ / lượt nhanh hoá đơn / đang tính lại sale), hoặc một lượt đồng bộ chạy xen vào lúc tính → 409,
    không ghi gì."""
    clock.set(NOW)
    _team()
    _lich_su()
    admin = login(client, "admin", "admin-test")
    q, body = "/api/kpiscore/rebuild?from=2026-12-15&to=2026-12-16", {"from": "2026-12-15", "to": "2026-12-16", "write": True}
    for k in ("running", "reapplying"):
        monkeypatch.setitem(sync.state, k, True)
        assert admin.get(q).status_code == 409 and admin.post("/api/kpiscore/rebuild", json=body).status_code == 409
        monkeypatch.setitem(sync.state, k, False)
    assert sync._lock.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as e:
            kpi_score.rebuild("2026-12-15", "2026-12-16")
        assert e.value.status_code == 409
    finally:
        sync._lock.release()
    real = reports.debt_on

    def mid(d):                                                                           # một lượt đồng bộ xong đúng lúc đang tính
        db.set_meta("last_sync", "2026-12-24T03:05:00")
        return real(d)
    monkeypatch.setattr(reports, "debt_on", mid)
    r = admin.post("/api/kpiscore/rebuild", json=body)
    assert r.status_code == 409 and "chạy lại" in r.json()["detail"]
    assert not db.one("SELECT 1 x FROM kpi_debt_daily WHERE src='rebuild'") and not db.rows("SELECT id FROM kpi_close_log")
    monkeypatch.setattr(reports, "debt_on", real)
    assert admin.post("/api/kpiscore/rebuild", json=body).json()["written"] == 2           # đồng bộ xong: tính bù bình thường


def test_tinh_bu_lui_sale_ten_da_gop_va_da_bo(client, clock):
    """Tên sale cũ trong cust_sale_log đã gộp sang tên khác ở Cài đặt → tính cho tên mới; tên đã bỏ → "(Chưa gán)"."""
    clock.set(NOW)
    db.set_meta("sale_map", json.dumps({"Sale Cũ": "Sale XA", "Sale Bỏ": ""}, ensure_ascii=False))
    with db.cursor() as con:
        for cid, old in ((1, "Sale Cũ"), (2, "Sale Bỏ")):
            _cust(con, cid, 1e6, sale="Sale XB")
            _inv(con, cid, "2026-11-01", 1e6)
            con.execute("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,src) VALUES(?,?,'Sale XB','2026-12-20 09:00:00','kiot')", (cid, old))
    assert {c["id"]: c["sale"] for c in reports.debt_on("2026-12-15")} == {1: "Sale XA", 2: "(Chưa gán)"}
    assert {c["id"]: c["sale"] for c in reports.debt_on("2026-12-21")} == {1: "Sale XB", 2: "Sale XB"}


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
    SB = admin.get("/api/kpiscore/sale?sale=Sale XB&ym=2026-12").json()
    M = admin.get("/api/kpiscore?ym=2026-12").json()
    code = "".join(_line(x) for x in ("const dmy=", "const esc=", "const fmt=", "const okrNum=", "const kpsPct=", "const kpiMM=",
                                      "const kpiV2=", "const kpiNa=", "const kpiNaT=")) + _until("// tháng trước 01/2027 (rules v1)", "async function kpsCfgSave(")
    js = f"""let html='';const state={{kpiYm:'2026-12',kpsD:{{auto_hours:48}}}};const iso=d=>'2026-12-24';
const api=async u=>JSON.parse(JSON.stringify(u.includes('Sale%20XB')?DB:DATA));const evModal=h=>{{html=h}};const $=()=>({{style:{{}}}});const closeModal=()=>{{}};
const DATA={json.dumps(S, ensure_ascii=False)};const DB={json.dumps(SB, ensure_ascii=False)};const MR={json.dumps(M, ensure_ascii=False)};
{code}
const rows=(h,ds)=>Object.fromEntries(ds.map(d=>{{const k=d.slice(8,10)+'/'+d.slice(5,7),m=h.match(new RegExp('<tr><td>[^<]* '+k+'.*?</tr>'));return [d,m?m[0]:'']}}));
await kpsSale('Sale XA');const hA=html;
await kpsSale('Sale XB');const hB=html;
state.kpsD=MR;kpsCfg();
console.log(JSON.stringify({{html:hA,rows:rows(hA,['2026-12-07','2026-12-08','2026-12-09','2026-12-10','2026-12-11','2026-12-21','2026-12-22','2026-12-23','2026-12-24']),
  rowsB:rows(hB,['2026-12-08','2026-12-09']),note:kpsV1Note(MR,48,false),rule:kpsDebtRule(MR,'2026-12','and'),cfg:html}}))"""
    out = _node(js, tmp_path)
    R, h, RB = out["rows"], out["html"], out["rowsB"]
    nd = "ngày này chưa có số — sheet cũ chưa ghi / CRM chưa chạy — không tính vào % tháng"
    # 08/12: sheet cũ không ghi XA → Công nợ "không có số liệu" (không phải "0 · 0 · 100%"); 22/12 CRM tự chốt, XA không nợ ai → 100%
    assert R["2026-12-08"].count("không có số liệu") == 1 and 'colspan="3"' in R["2026-12-08"] and ">0<" not in R["2026-12-08"]
    assert '<td class="r">0</td>' in R["2026-12-22"] and "100%" in R["2026-12-22"] and "không có số liệu" not in R["2026-12-22"]
    assert 'số kế toán</span> 10</td>' in R["2026-12-07"] and "90%" in R["2026-12-07"]           # dòng sheet: nhãn "số kế toán"
    # XB 09/12: sheet cũ chỉ có List 50% → Trả lời KH / Làm việc nhóm "không có số liệu" (không phải 0% đỏ)
    assert RB["2026-12-09"].count("không có số liệu") == 3 and "50%" in RB["2026-12-09"] and ">0%<" not in RB["2026-12-09"]
    assert "To-do từ 21/12/2026 (ngày CRM bắt đầu nhận báo to-do)" in out["cfg"]
    assert R["2026-12-10"].count("không có số liệu") == 1 and f'title="{nd}"' in R["2026-12-10"] and 'colspan="7"' in R["2026-12-10"]
    assert R["2026-12-09"].count("không có số liệu") == 1 and 'colspan="3"' in R["2026-12-09"] and "100%" in R["2026-12-09"]
    assert "tính bù" in R["2026-12-11"] and "khách đổi sale sau đó tính cho sale cũ" in R["2026-12-11"] and R["2026-12-11"].count("không có số liệu") == 1
    assert ">0%<" not in R["2026-12-10"] + R["2026-12-11"] + R["2026-12-09"] and "100%" in R["2026-12-08"] + R["2026-12-11"]
    assert "92,3%" in R["2026-12-21"] and "15 tự tính" in R["2026-12-21"]
    assert "⏳ 15" in R["2026-12-22"] and R["2026-12-23"].count(">Nghỉ<") == 3 and R["2026-12-24"].count(">chưa tính<") == 3
    assert "hôm nay" in R["2026-12-24"] and ">Chờ soát</th>" in h
    assert "Từ 21/12 tính như từ 01/2027" in h and "Không có số liệu" in h and "Tính bù" in h and "trưởng nhóm sale tự ĐẠT to-do từ 21/12" in h
    n = out["note"]
    assert "mỗi phần = trung bình các ngày phần đó có số" in n and "Công nợ không có số: 09/12, 10/12, 12/12" in n
    # ngày số sheet / file kế toán chỉ liệt kê ở MỘT chỗ — dòng cách đếm công nợ (kpsDebtRule), không lặp trong kpsV1Note
    assert "Công nợ 07/12 – 08/12: <b>số kế toán</b> (nhập từ file KPI của kế toán) — sale không có trong file thì ngày đó không có số liệu." in out["rule"]
    assert "07/12" not in n and "số kế toán" not in n and "lấy từ sheet KPI cũ" not in n
    assert "phần nào sheet cũ không có số được bỏ qua (không tính 0)" in n
    assert "Công nợ 11/12 do CRM <b>tính bù</b>" in n and "To-do trước 21/12" in n and "<b>từ 21/12</b> tính như từ 01/2027" in n
    assert "Trưởng nhóm sale tự ĐẠT to-do từ 21/12." in n


@NODE
def test_o_chon_thang_ngay_cuoi_thang(tmp_path):
    """Ô chọn tháng (KPI chấm điểm / KPI theo sale): ngày 29–31 không nhảy tháng (31/12 − 1 tháng = 01/12, không phải 31/11 → 01/12 trùng)."""
    src = HTML.read_text(encoding="utf-8") if hasattr(HTML, "read_text") else HTML
    lines = [ln.strip() for ln in src.splitlines() if "const months=[];for(let i=-1;i<4;i++)" in ln]
    assert len(lines) == 3 and all("x.setDate(1);x.setMonth(x.getMonth()-i)" in ln for ln in lines)
    js = """const iso=d=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
const R=_D=>{const RD=Date;class F extends RD{constructor(...a){a.length?super(...a):super(_D)}};globalThis.Date=F;
  const months=[];for(let i=-1;i<4;i++){const x=new Date();x.setDate(1);x.setMonth(x.getMonth()-i);months.push(iso(x).slice(0,7))}
  globalThis.Date=RD;return months};
console.log(JSON.stringify([R('2026-12-31T10:00:00'),R('2027-03-31T10:00:00'),R('2027-05-30T10:00:00')]))"""
    out = _node(js, tmp_path)
    assert out == [["2027-01", "2026-12", "2026-11", "2026-10", "2026-09"],
                   ["2027-04", "2027-03", "2027-02", "2027-01", "2026-12"],
                   ["2027-06", "2027-05", "2027-04", "2027-03", "2027-02"]]
