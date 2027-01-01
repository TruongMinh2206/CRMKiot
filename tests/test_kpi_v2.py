"""KPI chấm điểm từ 01/2027 (kpi_close.RULES_FROM): to-do đã báo chưa chấm không tính 0 — trong 48 giờ (⚙) là chờ soát, quá hạn thì
tự tính (đủ KPI = ĐẠT, thiếu = CHƯA ĐẠT, hoặc mọi việc đã báo đều ĐẠT), người chấm vẫn chấm đè; không tính hôm nay, ngày lễ, ngày nghỉ
của sale (Bảng công); trưởng nhóm sale / sale chưa xếp team không chấm to-do (KPI tổng hợp chia lại trọng số); mỗi phần một mẫu số.
Tháng 12/2026 tính như cũ. Tên giả, dữ liệu giả."""
from datetime import datetime

from app import db, kpi_close, kpi_score, kpi_total, todo
from conftest import add_person, add_user, login

LIST = [i["k"] for i in todo.DEFAULT_ITEMS if (i.get("group") or "list") == "list"]          # 13 việc "List công việc"
KPI = {i["k"]: i.get("kpi") for i in todo.DEFAULT_ITEMS}
SCORE_W = {"debt": 30, "reply": 20, "teamwork": 20, "list": 30}


def _team(extra=()):
    add_user("lead.v", role="lead", dept="SALE", sale_name="Leader V")
    add_user("sale.va", role="sale", dept="SALE", sale_name="Sale VA")
    add_user("sale.vb", role="sale", dept="SALE", sale_name="Sale VB")
    for u, s in extra:
        add_user(u, role="sale", dept="SALE", sale_name=s)
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader V','Team V',1),('Sale VA','Team V',1),('Sale VB','Team V',1)")


def _debt(days, sales=("Leader V", "Sale VA", "Sale VB"), owing=10, overdue=1):
    with db.cursor() as con:
        for d in days:
            for s in sales:
                con.execute("INSERT OR REPLACE INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES(?,?,?,?,'[]',?)",
                            (d, s, owing, overdue, d + "T08:00"))


def _bao(sale, d, at, items=None, status="sent", values=None):
    """Sale báo (status sent) hoặc đã được chấm (pass / fail) các việc ngày d, lần báo / sửa cuối lúc at; số đã làm = đúng KPI trừ values."""
    values = values or {}
    with db.cursor() as con:
        for k in items or list(KPI):
            con.execute("""INSERT INTO todo_checks(d,sale,item,status,value,proof,updated) VALUES(?,?,?,?,?,'[]',?)
                           ON CONFLICT(d,sale,item) DO UPDATE SET status=excluded.status, value=excluded.value, updated=excluded.updated""",
                        (d, sale, k, status, values.get(k, KPI[k]), at))


def _row(cli, sale, ym="2027-01"):
    return {r["sale"]: r for r in cli.get(f"/api/kpiscore?ym={ym}").json()["rows"]}[sale]


def test_cho_soat_chua_tinh_roi_tu_tinh_sau_48h(client, clock):
    clock.set(datetime(2027, 1, 7, 10, 0))                                # thứ Năm
    _team()
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-01','Tết Dương lịch')")
    _debt(["2027-01-02", "2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07"])
    _debt(["2027-01-01"], overdue=10)                                    # ngày lễ có số chốt 0% — không được tính
    _bao("Sale VA", "2027-01-02", "2027-01-02T17:00", status="pass")      # 15/15 ĐẠT
    _bao("Sale VA", "2027-01-04", "2027-01-04T17:00", status="pass")
    _bao("Sale VA", "2027-01-04", "2027-01-04T17:00", items=LIST[:3], status="fail")      # List 10/13
    _bao("Sale VA", "2027-01-05", "2027-01-05T17:00", values={"add_zl": 6, "grp_content": 30})   # đã báo đủ, 2 việc dưới KPI, chưa ai chấm
    _bao("Sale VA", "2027-01-06", "2027-01-06T17:30")
    _bao("Sale VA", "2027-01-07", "2027-01-07T09:30", items=LIST[:5])     # hôm nay
    admin = login(client, "admin", "admin-test")
    d = admin.get("/api/kpiscore?ym=2027-01").json()
    assert d["rules"] == "v2" and d["holidays"] == ["2027-01-01"] and d["auto_hours"] == 48 and d["auto_rule"] == "kpi"
    a = {r["sale"]: r for r in d["rows"]}["Sale VA"]
    # chỉ 02/01 và 04/01: 05–06/01 còn trong 48 giờ chờ soát (không tính 0), 07/01 là hôm nay, 01/01 ngày lễ
    assert (a["list"], a["reply"], a["teamwork"], a["list_days"]) == (round((1 + 10 / 13) / 2 * 100, 1), 100.0, 100.0, 2)
    assert a["wait"] == 35 and a["auto"] == 0
    assert (a["debt"], a["debt_days"]) == (90.0, 5)                       # công nợ: không tính ngày lễ, hôm nay vẫn tính
    clock.set(datetime(2027, 1, 7, 17, 0))                                # 05/01 đủ 48 giờ chưa ai chấm → tự tính theo KPI từng việc
    a = _row(admin, "Sale VA")
    assert (a["list"], a["reply"], a["teamwork"], a["list_days"]) == (round((1 + 10 / 13 + 11 / 13) / 3 * 100, 1), 100.0, 100.0, 3)
    assert a["auto"] == 15                                                # 13 việc List + Trả lời KH + Làm việc nhóm (không có số KPI → ĐẠT)
    # người chấm vẫn chấm đè kết quả tự tính (không ghi DB nên chấm lúc nào cũng được)
    assert admin.post("/api/todo/review", json={"d": "2027-01-05", "sale": "Sale VA", "item": "add_fb", "status": "fail"}).status_code == 200
    assert admin.post("/api/todo/review", json={"d": "2027-01-05", "sale": "Sale VA", "item": "add_zl", "status": "pass"}).status_code == 200
    a = _row(admin, "Sale VA")
    assert a["list"] == round((1 + 10 / 13 + 11 / 13) / 3 * 100, 1) and a["auto"] == 13
    det = admin.get("/api/kpiscore/sale?sale=Sale VA&ym=2027-01").json()
    days = {r["d"]: r for r in det["rows"]}
    assert days["2027-01-01"]["off"] == "holiday" and days["2027-01-01"]["debt"] is None
    assert days["2027-01-06"]["wait"] == 15 and days["2027-01-06"]["list"] is None
    assert days["2027-01-07"]["today"] and days["2027-01-07"]["list"] is None and days["2027-01-07"]["debt"] == 90.0
    assert days["2027-01-05"]["list"] == round(11 / 13 * 100, 1) and days["2027-01-05"]["auto"] == 13
    assert det["rules"] == "v2" and det["closed"] is None and det["report"]["list"] == a["list"]
    # bỏ chấm: về "đã báo"; lần báo cuối đã quá 48 giờ nên tính lại theo quy tắc (đủ KPI → ĐẠT), không về 0
    assert admin.post("/api/todo/review", json={"d": "2027-01-05", "sale": "Sale VA", "item": "add_fb", "status": ""}).status_code == 200
    a = _row(admin, "Sale VA")
    assert a["list"] == round((1 + 10 / 13 + 12 / 13) / 3 * 100, 1) and a["auto"] == 14


def test_quy_tac_tu_tinh_trong_cai_dat(client, clock):
    clock.set(datetime(2027, 1, 6, 18, 0))                                # thứ Tư
    _team()
    _debt(["2027-01-04", "2027-01-05", "2027-01-06"])
    _bao("Sale VA", "2027-01-04", "2027-01-04T17:00", status="pass")
    _bao("Sale VA", "2027-01-05", "2027-01-05T17:00", values={"add_zl": 6, "grp_content": 30})
    admin = login(client, "admin", "admin-test")
    a = _row(admin, "Sale VA")
    assert (a["list"], a["list_days"], a["wait"]) == (100.0, 1, 15)      # 05/01 mới 25 giờ: chờ soát
    r = admin.post("/api/kpiscore/settings", json={"weights": SCORE_W, "rule": "and", "auto_hours": 24})
    assert r.status_code == 200 and r.json()["cfg"]["auto_hours"] == 24 and r.json()["cfg"]["auto_rule"] == "kpi"
    a = _row(admin, "Sale VA")
    assert (a["list"], a["list_days"]) == (round((1 + 11 / 13) / 2 * 100, 1), 2)       # quá 24 giờ: đủ KPI = ĐẠT, thiếu = CHƯA ĐẠT
    assert admin.post("/api/kpiscore/settings", json={"weights": SCORE_W, "auto_rule": "all"}).json()["cfg"]["auto_hours"] == 24  # giữ số giờ
    a = _row(admin, "Sale VA")
    assert a["list"] == 100.0                                             # "mọi việc đã báo đều ĐẠT"
    for bad in (200, 6, "abc"):
        assert admin.post("/api/kpiscore/settings", json={"weights": SCORE_W, "auto_hours": bad}).status_code == 400
    c = admin.get("/api/kpiscore?ym=2027-01").json()["cfg"]
    assert (c["auto_hours"], c["auto_rule"]) == (24, "all")
    admin.post("/api/kpiscore/settings", json={"weights": SCORE_W})      # form cũ không gửi hai ô này: giữ nguyên
    assert kpi_score.cfg()["auto_hours"] == 24 and kpi_score.cfg()["auto_rule"] == "all"


def test_hom_nay_ngay_le_ngay_nghi_khong_tinh(client, clock):
    clock.set(datetime(2027, 1, 8, 10, 0))                                # thứ Sáu
    _team()
    pid = add_person("Người VA", username="sale.va", dept="SALE")          # nối Bảng công với tài khoản sale
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-01','Tết Dương lịch')")
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,?,'P')", (pid, "2027-01-05"))      # nghỉ phép cả ngày
        con.execute("INSERT INTO ts_reg(person_id,d,code) VALUES(?,?,'N')", (pid, "2027-01-06"))       # đăng ký nghỉ cả ngày
        con.execute("INSERT INTO ts_reg(person_id,d,code) VALUES(?,?,'S')", (pid, "2027-01-07"))       # nửa ngày: vẫn tính
    _debt(["2027-01-02", "2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08"])
    _debt(["2027-01-01"], overdue=10)
    for d in ("2027-01-02", "2027-01-07", "2027-01-08"):                  # 04/01 không báo gì: tính 0
        _bao("Sale VA", d, d + "T17:00", status="pass")
        _bao("Sale VB", d, d + "T17:00", status="pass")
    admin = login(client, "admin", "admin-test")
    R = {r["sale"]: r for r in admin.get("/api/kpiscore?ym=2027-01").json()["rows"]}
    a, b = R["Sale VA"], R["Sale VB"]
    # VA: tính 02, 04, 07 (05 phép, 06 đăng ký nghỉ, 08 hôm nay, 01 lễ) → (1 + 0 + 1) / 3
    assert (a["list"], a["list_days"], a["off_days"]) == (round(2 / 3 * 100, 1), 3, 2)
    assert (a["debt"], a["debt_days"]) == (90.0, 6)                       # ngày nghỉ của sale vẫn tính công nợ; ngày lễ thì không
    # VB chưa nối Bảng công: 05, 06 vẫn tính (không báo → 0)
    assert (b["list"], b["list_days"], b["off_days"]) == (round(2 / 5 * 100, 1), 5, 0)
    det = {r["d"]: r for r in admin.get("/api/kpiscore/sale?sale=Sale VA&ym=2027-01").json()["rows"]}
    assert det["2027-01-05"]["off"] == "leave" and det["2027-01-05"]["debt"] == 90.0 and det["2027-01-05"]["list"] is None
    assert det["2027-01-06"]["off"] == "leave" and det["2027-01-07"].get("off") is None and det["2027-01-08"]["today"]
    assert kpi_score.off_days(["Sale VA", "Sale VB"], ["2027-01-05", "2027-01-06", "2027-01-07"]) == {("Sale VA", "2027-01-05"), ("Sale VA", "2027-01-06")}


def test_chua_bao_tinh_0_va_thieu_so_chot_cong_no_khong_tinh_0(client, clock):
    clock.set(datetime(2027, 1, 9, 10, 0))                                # thứ Bảy
    _team()
    _debt(["2027-01-04"])                                                 # 05/01: máy chủ không chốt công nợ, nhưng có to-do
    _bao("Sale VA", "2027-01-04", "2027-01-04T17:00", status="pass")
    _bao("Sale VA", "2027-01-05", "2027-01-05T17:00", status="pass")
    admin = login(client, "admin", "admin-test")
    R = {r["sale"]: r for r in admin.get("/api/kpiscore?ym=2027-01").json()["rows"]}
    assert (R["Sale VA"]["debt"], R["Sale VA"]["debt_days"]) == (90.0, 1)                # ngày thiếu số chốt không tính 0%
    assert (R["Sale VA"]["list"], R["Sale VA"]["list_days"]) == (100.0, 2)
    assert (R["Sale VB"]["list"], R["Sale VB"]["reply"], R["Sale VB"]["list_days"]) == (0.0, 0.0, 2)   # chưa báo ngày đã qua: 0


def test_truong_nhom_khong_cham_todo_chia_lai_trong_so(client, clock, monkeypatch):
    # cách tính trước To-do leader (mốc kpi_close.LEAD_TODO_FROM dời ra xa); từ 01/2027 to-do trưởng nhóm = % To-do leader — tests/test_todo_lead.py
    monkeypatch.setattr(kpi_close, "LEAD_TODO_FROM", "2099-01")
    clock.set(datetime(2027, 1, 9, 10, 0))
    _team(extra=[("sale.vz", "Sale VZ")])                                  # Sale VZ có tài khoản nhưng chưa xếp team
    _debt(["2027-01-04", "2027-01-05"], sales=("Leader V", "Sale VA", "Sale VB", "Sale VZ"))
    for d in ("2027-01-04", "2027-01-05"):
        _bao("Leader V", d, d + "T17:00", status="pass")                  # trưởng nhóm có báo cũng không tính
        _bao("Sale VA", d, d + "T17:00", status="pass")
    admin = login(client, "admin", "admin-test")
    R = {r["sale"]: r for r in admin.get("/api/kpiscore?ym=2027-01").json()["rows"]}
    ld = R["Leader V"]
    assert ld["lead"] and ld["na"] == ["reply", "teamwork", "list"] and ld["na_why"] == "lead"
    assert (ld["reply"], ld["teamwork"], ld["list"], ld["list_days"]) == (None, None, None, 0)
    assert (ld["debt"], ld["total"]) == (90.0, 90.0)                      # tổng KPI chấm điểm chỉ còn Công nợ (không vượt 100%)
    W = {"debt": 40, "reply": 10, "teamwork": 10, "list": 20, "pos_store": 20}
    items = {k: {"weight": W.get(k, 0), "target": 2 if k == "pos_store" else 0} for k in kpi_total.KEYS}
    assert admin.post("/api/kpitotal/plan", json={"ym": "2027-01", "items": items}).status_code == 200
    with db.cursor() as con:
        for owner in ("Leader V", "Leader V", "Sale VA"):
            con.execute("INSERT INTO pos_support(kind,day,owner,customers,gifts,costs) VALUES('store','2027-01-05',?,'[]','[]','[]')", (owner,))
    d = admin.get("/api/kpitotal?ym=2027-01").json()
    assert d["rules"] == "v2" and d["closed"] is None
    T = {r["sale"]: r for r in d["rows"]}
    L, A, Z = T["Leader V"], T["Sale VA"], T["Sale VZ"]
    assert all(L["items"][k]["na"] and L["items"][k]["score"] is None for k in ("reply", "teamwork", "list"))
    assert L["na"] == ["list", "reply", "teamwork"] and L["coverage"] == 100        # trọng số to-do chia cho mục còn lại
    assert L["own"] == round((40 * 90 + 20 * 100) / 60, 1)                          # Công nợ 90 · Đi điểm bán 2/2
    assert (A["own"], A["coverage"]) == (round((40 * 90 + 10 * 100 + 10 * 100 + 20 * 100 + 20 * 50) / 100, 1), 100)
    assert L["score"] == round(0.5 * L["own"] + 0.5 * (A["own"] + T["Sale VB"]["own"]) / 2, 1)
    assert Z["team"] == kpi_total.NO_TEAM and Z["na"] == ["list", "reply", "teamwork"] and Z["coverage"] == 100   # chưa xếp team: không chấm to-do
    assert Z["own"] == round((40 * 90) / 60, 1)                                     # Công nợ 90 · Đi điểm bán 0/2


def test_thang_12_giu_cach_cu(client):
    """12/2026 (trước RULES_FROM), ngày trước kpi_score.TODO_CRM_FROM: việc đã báo chưa chấm vẫn tính 0 (như sheet cũ); mỗi phần một
    mẫu số = số ngày phần đó có số của sale — sale không có số to-do ngày nào thì bỏ qua ngày đó (không tính 0)."""
    _team()
    _debt(["2026-12-07", "2026-12-08"])
    _bao("Sale VA", "2026-12-07", "2026-12-07T17:00")                      # đã báo, chưa chấm (quá 48 giờ)
    _bao("Sale VA", "2026-12-08", "2026-12-08T17:00", status="pass")
    admin = login(client, "admin", "admin-test")
    d = admin.get("/api/kpiscore?ym=2026-12").json()
    a = {r["sale"]: r for r in d["rows"]}["Sale VA"]
    assert d["rules"] == "v1" and d["base"] == 2 and a["list_days"] == 2 and "na" not in a
    assert (a["list"], a["reply"], a["debt"]) == (50.0, 50.0, 90.0)
    ld = {r["sale"]: r for r in d["rows"]}["Leader V"]
    assert (ld["list"], ld["list_days"], ld["debt"]) == (None, 0, 90.0) and "na" not in ld   # không có số to-do (trước 22/12): bỏ qua
    t = admin.get("/api/kpitotal?ym=2026-12").json()
    assert t["rules"] == "v1" and "na" not in {r["sale"]: r for r in t["rows"]}["Leader V"]
