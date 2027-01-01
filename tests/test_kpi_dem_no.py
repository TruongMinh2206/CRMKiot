"""KPI Công nợ đếm như Chấm công nợ (như file KPI của kế toán) từ kpi_score.DEBT_RULE_FROM (01/01/2027) — một hàm debt_count cho chốt
hằng ngày (snapshot) và tính bù (rebuild):
- KH đang nợ = nợ từ mức nợ lẻ của Chấm công nợ (debt_score.cfg()["min_debt"], mặc định 100.000đ) — nợ lẻ không đếm;
- quá hạn chấm phạt = ngày − (HĐ có tiền gần nhất + hạn) > 0 (debt_score.late_of, cùng cách của đợt chấm): HĐ gần nhất làm mới hạn,
  HĐ 0đ thì không; hạn = số ngày được nợ chấm phạt đã đăng ký (pen_days), chưa đăng ký → hạn nợ của khách / hạn chung; không có HĐ
  nào → tính từ ngày đầu lịch sử; kết hợp hạn mức theo quy tắc "and" (chưa đặt hạn mức → không tính) / "or";
- ngày trước mốc giữ cách cũ (snapshot, rebuild); tính bù lùi số ngày được nợ chấm phạt theo debt_terms_log;
- ngày mà mọi dòng là số nhập từ file kế toán (src 'sheet'): sale không có dòng = không có số liệu (không phải 100%); ngày CRM chốt
  (kể cả ngày lẫn số file và số CRM — debt_sheet_some): sale không có dòng = 100%;
- giao diện (Node): nhãn "số kế toán" + chú thích cho sale không có trong file, dòng giải thích cách đếm từ 01/2027 (ngày gộp thành khoảng),
  bảng khách quá hạn có số ngày quá hạn chấm phạt (chọn cột theo dạng dòng).
Tên giả, dữ liệu giả."""
import json
import shutil
import subprocess
from datetime import date, datetime, timedelta

import pytest

from app import db, debt_score, kpi_score, work
from conftest import login
from test_frontend import HTML

D = "2027-01-05"                                  # thứ Ba, sau mốc
NOW = datetime(2027, 1, 5, 10, 0)


def _cust(con, cid, debt, sale="Sale DA", manual=None):
    con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,sale_manual,debt) VALUES(?,?,?,1,?,?,?)",
                (cid, f"KH{cid}", f"Khách {cid}", sale, manual, debt))


def _inv(con, cid, d, total):
    con.execute("INSERT INTO invoices(code,customer_id,purchase_date,status,total) VALUES(?,?,?,1,?)",
                (f"HD{cid}-{d}-{total}", cid, f"{d} 10:00:00", total))


def _term(con, cid, pen=None, days=None, limit=None):
    con.execute("INSERT INTO debt_terms(customer_id,days,limit_amount,pen_days) VALUES(?,?,?,?)", (cid, days, limit, pen))


def _teams():
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Sale DA','Team D',1),('Sale DB','Team D',2),('Sale DC','Team D',3)")


def _seed():
    """Tại 05/01/2027 (ngày đầu lịch sử hoá đơn: 01/10/2026):
    KH1 (DA) nợ 3tr: HĐ 01/11 2tr + HĐ 26/12 1tr, hạn chấm phạt 30, hạn mức 1tr — HĐ gần nhất làm mới hạn: chưa quá hạn (cách cũ: quá hạn)
    KH2 (DA) nợ 2tr: HĐ 01/11 2tr + HĐ 0đ 03/01, hạn 30, hạn mức 500k — HĐ 0đ không làm mới hạn: quá hạn 35 ngày
    KH3 (sale tay DA) nợ 1,5tr: HĐ 20/11, hạn chấm phạt đăng ký 60 ngày, hạn mức 1tr — chưa quá hạn (hạn chung 30 thì đã quá)
    KH4 (DA) nợ 1,2tr: HĐ 20/11, chưa đăng ký hạn chấm phạt, hạn nợ của khách 20 ngày, hạn mức 1tr — quá hạn 26 ngày
    KH5 (DB) nợ 800k: HĐ 01/11, không đăng ký gì (hạn chung 30, chưa đặt hạn mức) — quá hạn 35 ngày, "and" không tính
    KH6 (DB) nợ 50k: HĐ 01/10 — nợ lẻ, không đếm
    KH7 (DB) nợ 2,5tr: HĐ 30/12, hạn 30, hạn mức 1tr — vượt hạn mức nhưng chưa quá hạn
    KH8 (DB) nợ 1tr: không có HĐ nào trong CRM, hạn 30, hạn mức 500k — quá hạn tính từ ngày đầu lịch sử: 96 − 30 = 66 ngày"""
    _teams()
    with db.cursor() as con:
        _cust(con, 1, 3e6)
        _inv(con, 1, "2026-11-01", 2e6)
        _inv(con, 1, "2026-12-26", 1e6)
        _term(con, 1, pen=30, limit=1e6)
        _cust(con, 2, 2e6)
        _inv(con, 2, "2026-11-01", 2e6)
        _inv(con, 2, "2027-01-03", 0)
        _term(con, 2, pen=30, limit=5e5)
        _cust(con, 3, 1.5e6, sale="Sale DX", manual="Sale DA")
        _inv(con, 3, "2026-11-20", 1.5e6)
        _term(con, 3, pen=60, limit=1e6)
        _cust(con, 4, 1.2e6)
        _inv(con, 4, "2026-11-20", 1.2e6)
        _term(con, 4, days=20, limit=1e6)
        _cust(con, 5, 8e5, sale="Sale DB")
        _inv(con, 5, "2026-11-01", 8e5)
        _cust(con, 6, 5e4, sale="Sale DB")
        _inv(con, 6, "2026-10-01", 5e4)
        _cust(con, 7, 2.5e6, sale="Sale DB")
        _inv(con, 7, "2026-12-30", 2.5e6)
        _term(con, 7, pen=30, limit=1e6)
        _cust(con, 8, 1e6, sale="Sale DB")
        _term(con, 8, pen=30, limit=5e5)


def _row(d, sale, owing, overdue, src=""):
    with db.cursor() as con:
        con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at,src) VALUES(?,?,?,?,'[]',?,?)",
                    (d, sale, owing, overdue, d + "T23:00", src))


def _rows(cli, ym):
    return {r["sale"]: r for r in cli.get(f"/api/kpiscore?ym={ym}&_={datetime.now().timestamp()}").json()["rows"]}


def _days(cli, sale, ym):
    return {r["d"]: r for r in cli.get(f"/api/kpiscore/sale?sale={sale}&ym={ym}").json()["rows"]}


def test_moc_muc_no_le_va_ham_dung_chung(client):
    assert kpi_score.DEBT_RULE_FROM == "2027-01-01"
    assert kpi_score.debt_rule("2026-12-31") == "v1" and kpi_score.debt_rule("2027-01-01") == "v2" and kpi_score.debt_rule(date(2027, 3, 2)) == "v2"
    assert kpi_score.min_debt() == 100_000 == debt_score.cfg()["min_debt"]
    t = date(2027, 1, 5)
    assert debt_score.late_of(t, "2026-11-01", 30) == 35 and debt_score.late_of(t, "2026-12-26", 30) == -20
    assert debt_score.late_of(t, None, 30, "2026-10-01") == 66                       # không có HĐ: tính từ ngày đầu lịch sử
    assert debt_score.late_of(t, None, 30, "") is None and debt_score.late_of(t, None, 30, "2027-02-01") is None


def test_dem_nhu_cham_cong_no(client):
    _seed()
    a = kpi_score.debt_count(D, "and")
    assert sorted(a) == ["Sale DA", "Sale DB"]
    assert (a["Sale DA"]["owing"], a["Sale DA"]["overdue"]) == (4, 2)                # KH3 tính theo sale tay
    assert (a["Sale DB"]["owing"], a["Sale DB"]["overdue"]) == (3, 1)                # KH6 nợ lẻ không đếm
    assert a["Sale DA"]["list"] == [                                                  # nợ lớn trước
        {"code": "KH2", "name": "Khách 2", "debt": 2_000_000, "days": 35, "limit": 500_000, "last_inv": "2026-11-01", "term": 30, "term_src": "pen"},
        {"code": "KH4", "name": "Khách 4", "debt": 1_200_000, "days": 26, "limit": 1_000_000, "last_inv": "2026-11-20", "term": 20, "term_src": "term"}]
    assert a["Sale DB"]["list"] == [
        {"code": "KH8", "name": "Khách 8", "debt": 1_000_000, "days": 66, "limit": 500_000, "last_inv": None, "term": 30, "term_src": "pen"}]
    o = kpi_score.debt_count(D, "or")                                                 # "or": quá hạn HOẶC vượt hạn mức
    assert (o["Sale DA"]["owing"], o["Sale DA"]["overdue"]) == (4, 4) and (o["Sale DB"]["owing"], o["Sale DB"]["overdue"]) == (3, 3)
    L = {x["code"]: x for x in o["Sale DB"]["list"] + o["Sale DA"]["list"]}
    assert (L["KH5"]["days"], L["KH5"]["limit"], L["KH5"]["term"], L["KH5"]["term_src"]) == (35, None, 30, "term")   # chưa đặt hạn mức: chỉ xét quá hạn
    assert (L["KH7"]["days"], L["KH7"]["limit"]) == (0, 1_000_000) and (L["KH1"]["days"], L["KH3"]["days"]) == (0, 0)  # chỉ vượt hạn mức


def test_muc_no_le_lay_tu_cham_cong_no(client):
    _seed()
    db.set_meta("debt_score_cfg", json.dumps({"min_debt": 1_000_000}))               # kế toán đổi ở ⚙ Quy tắc của Chấm công nợ
    assert kpi_score.min_debt() == 1_000_000
    a = kpi_score.debt_count(D, "and")
    assert a["Sale DA"]["owing"] == 4 and a["Sale DB"]["owing"] == 2                  # KH5 800k dưới mức; KH8 đúng 1tr vẫn đếm
    db.set_meta("debt_score_cfg", json.dumps({"min_debt": 0}))
    assert kpi_score.debt_count(D, "and")["Sale DB"]["owing"] == 4                    # mức 0: đếm cả nợ lẻ


def test_chot_hang_ngay_tu_moc(client, clock):
    clock.set(NOW)
    _seed()
    assert kpi_score.snapshot(force=True) == 2
    r = {x["sale"]: x for x in db.rows("SELECT * FROM kpi_debt_daily WHERE d=?", (D,))}
    assert (r["Sale DA"]["owing"], r["Sale DA"]["overdue"], r["Sale DB"]["owing"], r["Sale DB"]["overdue"]) == (4, 2, 3, 1)
    assert json.loads(r["Sale DA"]["detail"]) == kpi_score.debt_count(D, "and")["Sale DA"]["list"] and (r["Sale DA"]["src"] or "") == ""
    admin = login(client, "admin", "admin-test")
    det = admin.get("/api/kpiscore/sale?sale=Sale DA&ym=2027-01").json()
    assert (det["overdue_d"], det["debt_from"], det["min_debt"]) == (D, "2027-01-01", 100_000)
    assert [(x["code"], x["days"], x["last_inv"], x["term"]) for x in det["overdue_list"]] == [("KH2", 35, "2026-11-01", 30), ("KH4", 26, "2026-11-20", 20)]
    M = admin.get("/api/kpiscore?ym=2027-01").json()
    assert (M["debt_from"], M["min_debt"], M["debt_sheet"], M["debt_sheet_some"]) == ("2027-01-01", 100_000, [], [])
    R = _rows(admin, "2027-01")
    assert (R["Sale DA"]["debt"], R["Sale DB"]["debt"], R["Sale DC"]["debt"]) == (50.0, round(2 / 3 * 100, 1), 100.0)


def test_truoc_moc_giu_cach_cu(client, clock):
    """Ngày trước mốc: số như cũ — quá ngày theo tuổi HĐ cũ nhất còn nợ (trang Công nợ), nợ lẻ vẫn là khách đang nợ."""
    clock.set(datetime(2026, 12, 30, 10, 0))
    t = work.today()                                              # debt_aging tính tuổi nợ theo ngày VN của CRM (đồng hồ giả)
    ago = lambda n: (t - timedelta(days=n)).isoformat()            # noqa: E731
    _teams()
    with db.cursor() as con:
        _cust(con, 1, 3e6)
        _inv(con, 1, ago(60), 2e6)
        _inv(con, 1, ago(3), 1e6)  # HĐ gần nhất 3 ngày: cách mới chưa quá hạn
        _term(con, 1, pen=30, limit=1e6)
        _cust(con, 6, 5e4)
        _inv(con, 6, ago(90), 5e4)
    assert kpi_score.snapshot(force=True) == 1
    r = db.one("SELECT * FROM kpi_debt_daily WHERE d='2026-12-30'")
    assert (r["owing"], r["overdue"]) == (2, 1)
    assert [set(x) for x in json.loads(r["detail"])] == [{"code", "name", "debt", "days", "limit"}]


def _started(d="2026-12-01"):
    """Tính bù chỉ tính từ tháng CRM bắt đầu chốt công nợ (kpi_score.started): ghi một dòng chốt sớm làm mốc."""
    with db.cursor() as con:
        con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at,src) VALUES(?,'Sale DA',0,0,'[]',?,'')", (d, d + "T18:00"))


def test_tinh_bu_qua_moc(client, clock):
    clock.set(NOW)
    _seed()
    with db.cursor() as con:                                      # KH4 về Sale DA sáng 05/01: ngày trước đó tính cho Sale DB
        con.execute("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,src) VALUES(4,'Sale DB','Sale DA','2027-01-05 09:00:00','kiot')")
    _started()
    p = kpi_score.rebuild("2026-12-28", "2027-01-04")
    assert sorted(p["days"]) == ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02", "2027-01-04"]
    assert (p["debt_rule_from"], p["min_debt"]) == ("2027-01-01", 100_000)
    new, old = p["days"]["2027-01-04"], p["days"]["2026-12-28"]
    assert new == kpi_score.debt_count("2027-01-04", "and")                          # cùng hàm với chốt hằng ngày
    assert (new["Sale DA"]["owing"], new["Sale DA"]["overdue"], [x["code"] for x in new["Sale DA"]["list"]]) == (3, 1, ["KH2"])
    assert (new["Sale DB"]["owing"], new["Sale DB"]["overdue"], [x["code"] for x in new["Sale DB"]["list"]]) == (4, 2, ["KH4", "KH8"])
    assert (new["Sale DB"]["list"][0]["days"], new["Sale DB"]["list"][1]["days"]) == (25, 65)
    # trước mốc: cách cũ — KH1, KH3 quá ngày theo HĐ cũ nhất còn nợ (hạn chung 30), nợ lẻ KH6 vẫn đếm, KH8 (không có HĐ) không quá ngày
    assert (old["Sale DA"]["owing"], old["Sale DA"]["overdue"]) == (3, 3) and (old["Sale DB"]["owing"], old["Sale DB"]["overdue"]) == (4, 1)
    assert [x["code"] for x in old["Sale DB"]["list"]] == ["KH4"] and "term" not in old["Sale DA"]["list"][0]
    w = kpi_score.rebuild("2027-01-04", "2027-01-04", write=True, by="admin")
    assert w["written"] == 2
    x = db.one("SELECT * FROM kpi_debt_daily WHERE d='2027-01-04' AND sale='Sale DB'")
    assert (x["src"], x["owing"], x["overdue"]) == ("rebuild", 4, 2) and json.loads(x["detail"])[1]["last_inv"] is None
    log = db.one("SELECT data FROM kpi_close_log WHERE action='rebuild_debt' AND ym='2027-01'")
    assert json.loads(log["data"])["min_debt"] == 100_000


def test_tinh_bu_lui_han_cham_phat(client, clock):
    """Tính bù ngày từ mốc: số ngày được nợ chấm phạt (pen_days) lùi theo debt_terms_log như hạn nợ / hạn mức. Trưa 06/01 kế toán đăng ký
    60 ngày cho KH1 (trước đó chưa đăng ký) và đổi KH2 từ 30 lên 60 ngày: ngày 05/01 tính theo hạn lúc đó, từ 06/01 theo 60 ngày."""
    clock.set(datetime(2027, 1, 8, 10, 0))
    _teams()
    with db.cursor() as con:
        _cust(con, 1, 2e6)
        _inv(con, 1, "2026-11-01", 2e6)
        _term(con, 1, pen=60, limit=5e5)
        _cust(con, 2, 1.5e6)
        _inv(con, 2, "2026-11-20", 1.5e6)
        _term(con, 2, pen=60, limit=1e6)
        con.execute("""INSERT INTO debt_terms_log(customer_id,field,old,new,src,at)
                       VALUES(1,'pen_days',NULL,60,'tay','2027-01-06T12:00'),(2,'pen_days',30,60,'tay','2027-01-06T12:00')""")
    _started()
    p = kpi_score.rebuild("2027-01-05", "2027-01-06")
    a5, a6 = p["days"]["2027-01-05"]["Sale DA"], p["days"]["2027-01-06"]["Sale DA"]
    # 05/01: KH1 chưa đăng ký → hạn chung 30 ngày (65 − 30); KH2 hạn đã đăng ký lúc đó 30 ngày (46 − 30)
    assert (a5["owing"], a5["overdue"]) == (2, 2)
    assert {x["code"]: (x["days"], x["term"], x["term_src"]) for x in a5["list"]} == {"KH1": (35, 30, "term"), "KH2": (16, 30, "pen")}
    # 06/01 (đăng ký trong ngày → hết ngày đã có): 60 ngày — KH1 66 − 60 = 6 ngày, KH2 47 − 60 < 0 chưa quá hạn
    assert (a6["owing"], a6["overdue"]) == (2, 1)
    assert [(x["code"], x["days"], x["term"], x["term_src"]) for x in a6["list"]] == [("KH1", 6, 60, "pen")]
    assert p["days"]["2027-01-06"] == kpi_score.debt_count("2027-01-06", "and")


def test_ngay_so_ke_toan_thang_moi(client, clock):
    clock.set(datetime(2027, 1, 8, 10, 0))
    _teams()
    _row("2027-01-04", "Sale DA", 10, 2, "sheet")                 # 04/01: chỉ có số file kế toán (file chỉ có Sale DA)
    _row("2027-01-05", "Sale DA", 4, 1)                           # 05/01: CRM chốt — sale không có dòng = 100%
    _row("2027-01-06", "Sale DA", 10, 5, "sheet")                 # 06/01: lẫn số file và số CRM — như ngày CRM chốt
    _row("2027-01-06", "Sale DB", 5, 1)
    admin = login(client, "admin", "admin-test")
    M = admin.get("/api/kpiscore?ym=2027-01").json()
    assert (M["debt_sheet"], M["debt_sheet_some"]) == (["2027-01-04"], ["2027-01-06"])
    R = {r["sale"]: r for r in M["rows"]}
    assert (R["Sale DA"]["debt"], R["Sale DA"]["debt_days"]) == (round((80 + 75 + 50) / 3, 1), 3)
    assert (R["Sale DB"]["debt"], R["Sale DB"]["debt_days"]) == (90.0, 2)                    # 04/01 không có số liệu, không phải 100%
    assert (R["Sale DC"]["debt"], R["Sale DC"]["debt_days"]) == (100.0, 2)
    B = _days(admin, "Sale DB", "2027-01")
    assert (B["2027-01-04"]["debt"], B["2027-01-04"]["debt_src"]) == (None, "sheet") and "debt" in B["2027-01-04"]["nodata"]
    assert (B["2027-01-05"]["debt"], B["2027-01-05"]["debt_src"], B["2027-01-06"]["debt_src"]) == (100.0, None, None)
    A = _days(admin, "Sale DA", "2027-01")
    assert (A["2027-01-04"]["owing"], A["2027-01-04"]["debt_src"], A["2027-01-06"]["debt_src"]) == (10, "sheet", "sheet")
    assert A["2027-01-05"]["debt_src"] is None
    assert admin.get("/api/kpiscore/sale?sale=Sale DA&ym=2027-01").json()["overdue_d"] == "2027-01-05"   # danh sách khách: lần CRM chốt


def test_ngay_so_ke_toan_thang_12(client, clock):
    clock.set(datetime(2026, 12, 11, 9, 0))
    _teams()
    _row("2026-12-07", "Sale DA", 10, 1, "sheet")
    _row("2026-12-08", "Sale DA", 10, 2)
    _row("2026-12-09", "Sale DA", 10, 3, "sheet")                 # 09/12: số file cho Sale DA, Sale DB CRM chốt — như ngày CRM chốt
    _row("2026-12-09", "Sale DB", 5, 1)
    admin = login(client, "admin", "admin-test")
    M = admin.get("/api/kpiscore?ym=2026-12").json()
    assert M["rules"] == "v1" and M["debt_sheet"] == ["2026-12-07"] and "2026-12-07" not in M["debt_no_data"]
    assert M["debt_sheet_some"] == ["2026-12-09"]
    R = {r["sale"]: r for r in M["rows"]}
    assert (R["Sale DA"]["debt"], R["Sale DA"]["debt_days"], R["Sale DB"]["debt"], R["Sale DB"]["debt_days"]) == (80.0, 3, 90.0, 2)
    assert (R["Sale DC"]["debt"], R["Sale DC"]["debt_days"]) == (100.0, 2)                    # 07/12 không có số liệu; 08, 09/12 = 100%
    B = _days(admin, "Sale DB", "2026-12")
    assert B["2026-12-07"]["debt"] is None and B["2026-12-07"]["debt_src"] == "sheet" and B["2026-12-08"]["debt"] == 100.0


# ---------------------------------------------------------------------------
# Giao diện (Node): cửa sổ từng ngày kpsSale, dòng giải thích kpsDebtRule
# ---------------------------------------------------------------------------
NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")


def _line(start):
    a = SRC.index(start)
    return SRC[a:SRC.index("\n", a) + 1]


def _until(start, end):
    a = SRC.index(start)
    return SRC[a:SRC.index(end, a)]


@NODE
def test_giao_dien_dem_no(client, clock, tmp_path):
    clock.set(NOW)
    _seed()
    kpi_score.snapshot(force=True)
    _row("2027-01-04", "Sale DA", 10, 2, "sheet")                 # 04/01: chỉ có số file kế toán
    admin = login(client, "admin", "admin-test")
    A = admin.get("/api/kpiscore/sale?sale=Sale DA&ym=2027-01").json()
    B = admin.get("/api/kpiscore/sale?sale=Sale DB&ym=2027-01").json()
    M = admin.get("/api/kpiscore?ym=2027-01").json()
    M12 = dict(M, ym="2026-12", debt_sheet=["2026-12-07"])
    dec = lambda a, b: [f"2026-12-{x:02d}" for x in range(a, b + 1) if date(2026, 12, x).weekday() != 6]   # noqa: E731
    M12r = dict(M, ym="2026-12", debt_sheet=dec(1, 19), debt_sheet_some=dec(21, 30))   # như tháng 12 thật: 17 ngày toàn số file, 9 ngày lẫn
    code = "".join(_line(x) for x in ("const dmy=", "const esc=", "const fmt=", "const okrNum=", "const kpsPct=", "const kpiMM=",
                                      "const kpiV2=", "const kpiNa=", "const kpiNaT=")) + _until("// tháng trước 01/2027 (rules v1)", "function kpsCfg(")
    js = f"""let html='';const state={{kpiYm:'2027-01',kpsD:{{auto_hours:48}}}};const iso=d=>'2027-01-05';
const A={json.dumps(A, ensure_ascii=False)};const B={json.dumps(B, ensure_ascii=False)};const M={json.dumps(M, ensure_ascii=False)};
const M12={json.dumps(M12, ensure_ascii=False)};const M12r={json.dumps(M12r, ensure_ascii=False)};
const B2=Object.assign({{}},B,{{rows:B.rows.concat([{{d:'2027-01-02',nodata:['debt'],debt_src:null,debt:null,reply:0,teamwork:0,list:0}}])}});
const api=async u=>JSON.parse(JSON.stringify(u.includes('Sale%20DX')?B2:u.includes('Sale%20DB')?B:A));const evModal=h=>{{html=h}};const $=()=>({{style:{{}}}});const closeModal=()=>{{}};
{code}
const row=d=>{{const k=d.slice(8,10)+'/'+d.slice(5,7),m=html.match(new RegExp('<tr><td>[^<]* '+k+'.*?</tr>'));return m?m[0]:''}};
await kpsSale('Sale DA');const a=html,a4=row('2027-01-04'),a5=row('2027-01-05');
await kpsSale('Sale DB');const b=html,b4=row('2027-01-04');await kpsSale('Sale DX');const b2=html;
console.log(JSON.stringify({{a,a4,a5,b,b2,b4,rule:kpsDebtRule(M,'2027-01','and'),ruleOr:kpsDebtRule(M,'2027-01','or'),old:kpsDebtRule(M12,'2026-12','and'),
  zero:kpsDebtRule(dict0(M),'2027-01','and'),rng:kpsDebtRule(M12r,'2026-12','and'),
  days:kpsDayRanges(['2027-01-05','2026-12-31','2027-01-02','2027-01-04','2027-01-06']),one:kpsDayRanges(['2027-01-04'])}}));
function dict0(x){{return Object.assign({{}},x,{{min_debt:0}})}}"""
    out = _node_run(js, tmp_path)
    a, a4, a5, b, b4 = out["a"], out["a4"], out["a5"], out["b"], out["b4"]
    assert "số kế toán" in a4 and "file KPI của kế toán" in a4 and "số kế toán" not in a5 and "tính bù" not in a4
    assert '"Số kế toán": số công nợ nhập từ file KPI của kế toán.' in a and "không có sale này" not in a
    assert b4.count("không có số liệu") == 1 and "sale này không có trong file" in b4 and ">100%<" not in b4
    # sale không có trong file: lý do "không có số liệu" ở ngày chỉ có số kế toán nằm ở chú thích cuối bảng (điện thoại không có title)
    assert '"Không có số liệu" ở ngày chỉ có số kế toán: file KPI của kế toán không có sale này — không tính vào % tháng (không phải 100%).' in b
    assert '"Số kế toán":' not in b and '"Không có số liệu": ngày đó chưa có số' not in b    # chú thích chung chỉ cho ngày thật sự chưa có số
    b2 = out["b2"]                                                # thêm một ngày thật sự chưa có số: cả hai chú thích
    assert '"Không có số liệu": ngày đó chưa có số' in b2 and 'file KPI của kế toán không có sale này' in b2
    assert ("<b>Công nợ</b>: KH đang nợ = khách nợ từ 100.000đ; KH quá hạn = quá hạn chấm phạt như Chấm công nợ (từ hoá đơn gần nhất + hạn đã "
            "đăng ký) <b>và</b> vượt hạn mức (khách chưa đặt hạn mức không tính).") in a
    assert "Công nợ 04/01: <b>số kế toán</b>" not in a                    # cửa sổ sale: nhãn từng ngày + chú thích cuối bảng là đủ
    assert ">Quá hạn chấm phạt</th>" in a and ">HĐ gần nhất</th>" in a and "35 ngày" in a and "01/11/2026" in a and "(chưa đăng ký)" in a   # KH4: hạn nợ 20 ngày
    r = out["rule"]
    assert r.startswith('<span title="Hạn = số ngày được nợ chấm phạt đã đăng ký') and "Khách chưa đặt hạn mức: không tính quá hạn" in r
    assert "nợ từ 100.000đ" in r and "Công nợ 04/01: <b>số kế toán</b>" in r and "<b>hoặc</b> vượt hạn mức" in out["ruleOr"]
    assert "(Chấm công nợ tính hạn mức 0)" in r and "Công nợ 04/01: <b>số kế toán</b> cho sale có trong file" not in r
    assert "<b>hoặc</b> vượt hạn mức (khách chưa đặt hạn mức chỉ xét quá hạn)." in out["ruleOr"] and "mọi khách còn nợ" in out["zero"]
    g = out["rng"]                                                 # ngày liền nhau (bỏ qua Chủ nhật) gộp thành khoảng, không cắt "…"
    assert "Công nợ 01/12 – 19/12: <b>số kế toán</b> (nhập từ file KPI của kế toán) — sale không có trong file thì ngày đó không có số liệu." in g
    assert "Công nợ 21/12 – 30/12: <b>số kế toán</b> cho sale có trong file, sale khác là số CRM." in g and "…" not in g
    assert (out["days"], out["one"]) == ("31/12, 02/01 – 06/01", "04/01")    # 01/01 (thứ Sáu) không có: tách khoảng; Chủ nhật 03/01 bỏ qua
    o = out["old"]                                                 # tháng trước 01/2027: chữ cũ, kèm ngày số kế toán
    assert o.startswith("Khách quá hạn: nợ quá hạn (như trang Công nợ) <b>và</b> vượt giới hạn tiền được nợ đã đăng ký") and "Công nợ 07/12: <b>số kế toán</b>" in o
    assert "KH đang nợ" not in o
    assert "Quá hạn: từ ${dmy(D.debt_from)} là quá hạn chấm phạt như Chấm công nợ" in _until("function kpsCfg(", "function kpsCfgSave(")


@NODE
def test_giao_dien_danh_sach_cu(client, clock, tmp_path):
    """Danh sách khách quá hạn kiểu cũ (không có hạn / HĐ gần nhất): bảng giữ cột cũ — chọn cột theo dạng dòng, không theo ngày chốt
    (dòng kiểu cũ ở ngày sau mốc: code cũ còn chạy sau nửa đêm)."""
    code = "".join(_line(x) for x in ("const dmy=", "const esc=", "const fmt=")) + _until("// khách quá hạn của lần CRM tự chốt gần nhất", "async function kpsSale(")
    js = f"""{code}
const O=[{{code:'KH1',name:'Khách 1',debt:3e6,days:27,limit:1e6}}];
console.log(JSON.stringify({{old:kpsOdList({{overdue_d:'2026-12-30',overdue_list:O}}),
  late:kpsOdList({{overdue_d:'2027-01-02',overdue_rule:'v2',overdue_list:O}}),
  nw:kpsOdList({{overdue_d:'2027-01-05',overdue_list:[{{code:'KH2',name:'Khách 2',debt:2e6,days:35,limit:5e5,last_inv:'2026-11-01',term:30,term_src:'pen'}}]}}),
  none:kpsOdList({{overdue_list:[]}})}}))"""
    out = _node_run(js, tmp_path)
    for k in ("old", "late"):
        o = out[k]
        assert ">Quá hạn</th>" in o and "Quá hạn chấm phạt" not in o and ">27 ngày<" in o and "1.000.000" in o and "không có HĐ" not in o
    assert ">Quá hạn chấm phạt</th>" in out["nw"] and ">35 ngày<" in out["nw"] and "01/11/2026" in out["nw"] and "(chưa đăng ký)" not in out["nw"]
    assert out["none"] == '<div class="small muted">Không có khách quá hạn.</div>'


def _node_run(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)
