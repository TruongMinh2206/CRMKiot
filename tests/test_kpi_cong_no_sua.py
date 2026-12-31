"""Kế toán sửa "% Công nợ đạt" cả tháng của từng sale (kpi_score: POST /api/kpiscore/manual, bảng kpi_month_manual + nhật ký
kpi_month_manual_log) để khớp file kế toán tự chấm:
- quyền như ⚙ Quy tắc (kế toán / BGĐ / quản trị — sale, trưởng nhóm 403); số 0–100, tối đa 1 chữ số thập phân, nhận dấu phẩy / chấm;
  đặt số thì bắt buộc lý do; không sửa tháng tương lai (400) / tháng đã chốt (409); để trống = bỏ sửa (về số CRM);
- số sửa thay số CRM ở bảng KPI theo sale (tổng tính lại, trung bình team), KPI tổng hợp, bản chốt — số CRM vẫn trả kèm (debt_auto);
- nhật ký mỗi lần sửa / bỏ sửa; tháng 12/2026 (v1) lẫn 01/2027 (v2); giao diện kpsLoad / kpsSale / kpsManSave (Node).
Tên giả, dữ liệu giả."""
import json
import re
import shutil
import subprocess
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import ai_view, backup, db, kpi_close, kpi_score, kpi_total, todo
from app.main import app
from conftest import add_user, login
from test_frontend import HTML

KPI = {i["k"]: i.get("kpi") for i in todo.DEFAULT_ITEMS}
DEC = datetime(2026, 12, 24, 10, 0)                     # thứ Năm — tháng 12/2026 (rules v1) đang chạy
NOTE = "Theo file kế toán tự chấm"


def _team():
    add_user("kt.m", role="accountant", dept="KT", display_name="Kế toán M")
    add_user("lead.m", role="lead", dept="SALE", sale_name="Leader M")
    add_user("sale.ma", role="sale", dept="SALE", sale_name="Sale MA")
    add_user("sale.mb", role="sale", dept="SALE", sale_name="Sale MB")
    add_user("sale.na", role="sale", dept="SALE", sale_name="Sale NA")
    with db.cursor() as con:
        con.execute("DELETE FROM teams")                                    # bỏ bảng Xếp team mẫu: chỉ các sale giả dưới đây
        con.execute("""INSERT INTO teams(sale,team,position) VALUES('Leader M','Team M',1),('Sale MA','Team M',1),('Sale MB','Team M',1),
                       ('Sale NA','Team N',2)""")


def _debt(days, sales=("Leader M", "Sale MA", "Sale MB", "Sale NA"), owing=10, overdue=1):
    with db.cursor() as con:
        for d in days:
            for s in sales:
                con.execute("INSERT OR REPLACE INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES(?,?,?,?,'[]',?)",
                            (d, s, owing, overdue, d + "T23:00"))


def _bao(sale, d, status="pass", items=None):
    with db.cursor() as con:
        for k in items or list(KPI):
            con.execute("INSERT OR REPLACE INTO todo_checks(d,sale,item,status,value,proof,updated) VALUES(?,?,?,?,?,'[]',?)",
                        (d, sale, k, status, KPI[k], d + "T17:00"))


def _post(cli, **kw):
    return cli.post("/api/kpiscore/manual", json={"ym": "2026-12", "sale": "Sale MA", "part": "debt", **kw})


def _rows(cli, ym="2026-12"):
    return {r["sale"]: r for r in cli.get(f"/api/kpiscore?ym={ym}").json()["rows"]}


def _kt(cli, ym="2026-12"):
    return {r["sale"]: r for r in cli.get(f"/api/kpitotal?ym={ym}").json()["rows"]}


def _n(table):
    return db.one(f"SELECT COUNT(*) n FROM {table}")["n"]


def test_quyen_va_kiem_tra_so(client, clock):
    clock.set(DEC)
    _team()
    _debt(["2026-12-21", "2026-12-22", "2026-12-23"])                      # 1 / 10 khách quá hạn → 90%
    _bao("Sale MA", "2026-12-21")
    for who in ("sale.ma", "lead.m"):                                       # sale / trưởng nhóm: không sửa được (kể cả của mình)
        r = _post(login(client, who), pct=80, note="x")
        assert r.status_code == 403 and "kế toán" in r.json()["detail"]
    kt = login(client, "kt.m")
    bad = [({"pct": 80}, "lý do"), ({"pct": 80, "note": "   "}, "lý do"), ({"pct": "abc", "note": "x"}, "phải là số"),
           ({"pct": "1e2", "note": "x"}, "phải là số"), ({"pct": True, "note": "x"}, "phải là số"), ({"pct": "8,5,1", "note": "x"}, "phải là số"),
           ({"pct": "101", "note": "x"}, "từ 0 đến 100"), ({"pct": -1, "note": "x"}, "từ 0 đến 100"),
           ({"pct": "85,55", "note": "x"}, "1 chữ số thập phân"), ({"pct": 80, "note": "x", "ym": "2027-01"}, "chưa tới"),
           ({"pct": 80, "note": "x", "ym": "2026-13"}, "không hợp lệ"), ({"pct": 80, "note": "x", "sale": "Người lạ"}, "Không thấy sale"),
           ({"pct": 80, "note": "x", "part": "list"}, "Chỉ sửa được % Công nợ đạt")]
    for body, txt in bad:
        r = _post(kt, **body)
        assert r.status_code == 400 and txt in r.json()["detail"], (body, r.text)
    assert _n("kpi_month_manual") == _n("kpi_month_manual_log") == 0
    before = _rows(kt)
    a0 = before["Sale MA"]
    assert a0["debt"] == 90.0 and "debt_manual" not in a0 and "debt_auto" not in a0
    for r in before.values():                                               # công thức tổng dùng lại (score_total) khớp _month_report v1
        assert r["total"] == kpi_score.score_total(r, "v1")
    # dấu phẩy: lưu 85,5 → bảng KPI theo sale dùng số sửa, tổng tính lại, số CRM trả kèm
    r = _post(kt, pct="85,5", note=NOTE)
    assert r.status_code == 200, r.text
    j = r.json()
    assert (j["pct"], j["auto"], j["changed"]) == (85.5, 90.0, True) and j["manual"]["by"] == "Kế toán M"
    R = _rows(kt)
    a = R["Sale MA"]
    assert (a["debt"], a["debt_auto"], a["debt_days"]) == (85.5, 90.0, 3)
    m = a["debt_manual"]
    assert (m["pct"], m["note"], m["by"], m["at"]) == (85.5, NOTE, "Kế toán M", "2026-12-24T10:00")
    assert a["total"] == kpi_score.score_total(a, "v1") == round(
        (30 * 85.5 + 20 * (a["reply"] or 0) + 20 * (a["teamwork"] or 0) + 30 * (a["list"] or 0)) / 100, 1) != a0["total"]
    assert (a["reply"], a["list"]) == (a0["reply"], a0["list"])            # phần to-do không đổi
    assert R["Sale MB"] == before["Sale MB"]                               # sale khác không đổi
    # cùng số ("85.5%"), cùng lý do: không ghi thêm nhật ký
    r = _post(kt, pct="85.5%", note=NOTE)
    assert r.status_code == 200 and r.json()["changed"] is False and _n("kpi_month_manual_log") == 1
    # đổi lý do: ghi nhật ký; số nguyên JSON cũng nhận
    assert _post(kt, pct=85.5, note=NOTE + " (bản 2)").json()["changed"] and _n("kpi_month_manual_log") == 2
    # sale / trưởng nhóm chỉ xem: thấy số sửa, số CRM, lý do; cửa sổ từng sale không cho sửa
    s = login(client, "sale.ma")
    assert _rows(s)["Sale MA"]["debt_manual"]["pct"] == 85.5 and _rows(s)["Sale MA"]["debt_auto"] == 90.0
    box = s.get("/api/kpiscore/sale?sale=Sale MA&ym=2026-12").json()["manual"]
    assert box["can"] is False and box["why"] is None and box["n"] == 2
    kt = login(client, "kt.m")
    det = kt.get("/api/kpiscore/sale?sale=Sale MA&ym=2026-12").json()
    assert det["report"]["debt"] == 85.5 and det["report"]["debt_auto"] == 90.0
    assert det["manual"]["can"] is True and det["manual"]["last"]["new_pct"] == 85.5 and det["manual"]["last"]["by"] == "Kế toán M"
    assert {r["d"]: r["debt"] for r in det["rows"]}["2026-12-21"] == 90.0     # bảng từng ngày vẫn là số CRM
    fut = kt.get("/api/kpiscore/sale?sale=Sale MA&ym=2027-01").json()["manual"]
    assert fut["can"] is False and "chưa tới" in fut["why"]


def test_kpi_tong_hop_ban_chot_va_bo_sua(client, clock):
    clock.set(DEC)
    _team()
    _debt(["2026-12-21", "2026-12-22", "2026-12-23"])
    kt = login(client, "kt.m")
    T0 = _kt(kt)
    assert T0["Sale MA"]["items"]["debt"]["actual"] == 90.0 and "manual" not in T0["Sale MA"]["items"]["debt"]
    assert _post(kt, pct=75, note=NOTE).status_code == 200
    T = _kt(kt)
    it = T["Sale MA"]["items"]["debt"]
    assert (it["actual"], it["pct"], it["score"], it["auto"]) == (75.0, 75.0, 75.0, 90.0) and it["manual"]["note"] == NOTE
    assert T["Sale MA"]["own"] < T0["Sale MA"]["own"] and T["Sale MB"]["own"] == T0["Sale MB"]["own"]
    ld = T["Leader M"]
    assert ld["lead"] and ld["team_avg"] == round((T["Sale MA"]["own"] + T["Sale MB"]["own"]) / 2, 1) < T0["Leader M"]["team_avg"]
    # danh sách kiểm tra trước khi chốt ghi sale đang có số sửa
    clock.set(datetime(2027, 1, 5, 9, 0))
    I = {i["k"]: i for i in kt.get("/api/kpitotal/close/check?ym=2026-12").json()["items"]}
    assert I["manual_debt"]["level"] == "ok" and I["manual_debt"]["detail"] == [f"Sale MA: 75% (CRM tính 90%) — {NOTE}"]
    r = kt.post("/api/kpitotal/close", json={"ym": "2026-12", "note": "Chốt KPI tháng 12"})
    assert r.status_code == 200, r.text
    # bản chốt giữ số sửa lẫn số CRM; dữ liệu đổi sau khi chốt không làm đổi
    _debt(["2026-12-28"], sales=("Sale MA",), owing=10, overdue=10)
    S = _rows(kt)
    assert (S["Sale MA"]["debt"], S["Sale MA"]["debt_auto"], S["Sale MA"]["debt_manual"]["pct"]) == (75.0, 90.0, 75.0)
    C = _kt(kt)["Sale MA"]["items"]["debt"]
    assert (C["actual"], C["auto"], C["manual"]["note"]) == (75.0, 90.0, NOTE)
    # tháng đã chốt: sửa / bỏ sửa đều 409; cửa sổ từng sale nói vì sao
    for body in ({"pct": 80, "note": "x"}, {"pct": None}):
        r = _post(kt, **body)
        assert r.status_code == 409 and "mở chốt KPI" in r.json()["detail"]
    det = kt.get("/api/kpiscore/sale?sale=Sale MA&ym=2026-12").json()
    assert det["report"]["debt"] == 75.0 and det["manual"]["can"] is False and "đã chốt" in det["manual"]["why"]
    # mở lại: số CRM tính lại (có ngày 28/12), số sửa vẫn áp; bỏ sửa → về số CRM
    assert kt.post("/api/kpitotal/reopen", json={"ym": "2026-12", "note": "Kế toán soát lại công nợ"}).status_code == 200
    a = _rows(kt)["Sale MA"]
    assert (a["debt"], a["debt_auto"]) == (75.0, round((0.9 * 3 + 0) / 4 * 100, 1))
    assert kt.get("/api/kpiscore/sale?sale=Sale MA&ym=2026-12").json()["manual"]["can"] is True
    r = _post(kt, pct="", note="Sửa nhầm")
    assert r.status_code == 200 and r.json()["changed"] and r.json()["manual"] is None
    a = _rows(kt)["Sale MA"]
    assert a["debt"] == 67.5 and "debt_manual" not in a and "debt_auto" not in a and a["total"] == kpi_score.score_total(a, "v1")
    assert "manual" not in _kt(kt)["Sale MA"]["items"]["debt"]
    assert "manual_debt" not in {i["k"] for i in kt.get("/api/kpitotal/close/check?ym=2026-12").json()["items"]}
    assert _post(kt, pct=None).json()["changed"] is False                  # chưa sửa mà bỏ sửa: không ghi nhật ký
    # nhật ký: mới nhất trước — số cũ → mới, số CRM lúc đó, lý do, ai
    L = kt.get("/api/kpiscore/manual/log?ym=2026-12&sale=Sale MA").json()["rows"]
    assert [(x["old"], x["new"], x["auto"], x["note"], x["by"]) for x in L] == [(75.0, None, 67.5, "Sửa nhầm", "Kế toán M"),
                                                                              (None, 75.0, 90.0, NOTE, "Kế toán M")]
    assert login(client, "sale.mb").get("/api/kpiscore/manual/log?ym=2026-12&sale=Sale MA").json()["rows"] == L      # cùng team: xem được
    na = login(client, "sale.na")
    assert na.get("/api/kpiscore/manual/log?ym=2026-12&sale=Sale MA").status_code == 404                           # team khác: không
    assert na.get("/api/kpiscore/manual/log?ym=2026-12").json()["rows"] == []
    assert na.get("/api/kpiscore/manual/log?ym=12-2026").status_code == 400


def test_thang_v2_va_truong_nhom(client, clock):
    clock.set(datetime(2027, 1, 20, 10, 0))                                 # thứ Tư
    _team()
    _debt(["2027-01-05", "2027-01-06", "2027-01-07"], overdue=2)          # 80%
    _bao("Sale MB", "2027-01-05")
    _bao("Sale MB", "2027-01-06", status="fail", items=list(KPI)[:4])
    kt = login(client, "kt.m")
    R0 = _rows(kt, "2027-01")
    for r in R0.values():                                                   # công thức tổng dùng lại khớp _month_report_v2
        assert r["total"] == kpi_score.score_total(r, "v2")
    assert _post(kt, ym="2027-01", sale="Sale MB", pct=95, note=NOTE).status_code == 200
    assert _post(kt, ym="2027-01", sale="Leader M", pct=100, note=NOTE).status_code == 200      # trưởng nhóm: to-do không chấm, Công nợ sửa được
    R = _rows(kt, "2027-01")
    b, ld = R["Sale MB"], R["Leader M"]
    assert (b["debt"], b["debt_auto"]) == (95.0, 80.0) and b["total"] == kpi_score.score_total(b, "v2") != R0["Sale MB"]["total"]
    assert (ld["debt"], ld["debt_auto"]) == (100.0, 80.0) and ld["total"] == kpi_score.score_total(ld, "v2")
    assert ld.get("na") == R0["Leader M"].get("na") and ld.get("lead_todo") == R0["Leader M"].get("lead_todo")
    assert R["Sale MA"] == R0["Sale MA"]
    T = _kt(kt, "2027-01")
    assert (T["Sale MB"]["items"]["debt"]["actual"], T["Sale MB"]["items"]["debt"]["auto"]) == (95.0, 80.0)
    assert "debt_manual" not in _rows(kt, "2026-12")["Sale MB"]             # tháng khác không đổi
    assert _post(kt, ym="2027-02", sale="Sale MB", pct=95, note=NOTE).status_code == 400      # tháng sau tháng đang chạy: chưa sửa được


def test_crm_chua_co_so_cong_no(client, clock):
    """Sale CRM chưa có số Công nợ (chưa chốt ngày nào) vẫn sửa được: CRM tính = None."""
    clock.set(datetime(2027, 1, 20, 10, 0))
    _team()
    kt = login(client, "kt.m")
    assert _rows(kt, "2027-01")["Sale NA"]["debt"] is None
    r = _post(kt, ym="2027-01", sale="Sale NA", pct="60", note=NOTE)
    assert r.status_code == 200 and r.json()["auto"] is None
    n = _rows(kt, "2027-01")["Sale NA"]
    assert (n["debt"], n["debt_auto"], n["debt_manual"]["pct"]) == (60.0, None, 60.0) and n["total"] == kpi_score.score_total(n, "v2")
    assert _kt(kt, "2027-01")["Sale NA"]["items"]["debt"]["actual"] == 60.0
    clock.set(datetime(2027, 2, 3, 9, 0))
    I = {i["k"]: i for i in kt.get("/api/kpitotal/close/check?ym=2027-01").json()["items"]}
    assert I["manual_debt"]["detail"] == [f"Sale NA: 60% (CRM chưa có số) — {NOTE}"]


def test_chot_thang_dung_luc_luu_so_sua(client, clock, monkeypatch):
    """Lưu số sửa đúng lúc đang chốt tháng (máy chủ chạy nhiều tiến trình / luồng: bên này đã tính xong bản chụp, bên kia lưu số sửa
    trước khi bản chụp được ghi): chốt trả 409, không lưu bản chụp thiếu số sửa; chốt lại thì bản chốt có số sửa mới."""
    clock.set(DEC)
    _team()
    _debt(["2026-12-21", "2026-12-22", "2026-12-23"])
    kt = login(client, "kt.m")
    assert _post(kt, pct=75, note=NOTE).status_code == 200
    clock.set(datetime(2027, 1, 5, 9, 0))
    orig, other = kpi_total.build_snapshot, []

    def snap_then_save(ym):
        out = orig(ym)                                   # bản chụp đã tính xong — còn số sửa cũ 75%
        cli = TestClient(app)                            # "tiến trình khác": phiên riêng, chạy trên vòng sự kiện riêng
        login(cli, "kt.m")
        other.append(_post(cli, pct=50, note=NOTE + " (bản 2)"))
        return out

    monkeypatch.setattr(kpi_total, "build_snapshot", snap_then_save)
    r = kt.post("/api/kpitotal/close", json={"ym": "2026-12", "note": "Chốt KPI tháng 12"})
    assert other[0].status_code == 200 and other[0].json()["pct"] == 50.0
    assert r.status_code == 409 and "Vừa có người sửa % Công nợ đạt tháng 12/2026" in r.json()["detail"]
    assert kpi_close.closed("2026-12") is None and not db.rows("SELECT 1 FROM kpi_close_log WHERE ym='2026-12'")
    monkeypatch.setattr(kpi_total, "build_snapshot", orig)
    assert kt.post("/api/kpitotal/close", json={"ym": "2026-12"}).status_code == 200      # chốt lại: bản chốt có số sửa mới
    a = _rows(kt)["Sale MA"]
    assert (a["debt"], a["debt_auto"], a["debt_manual"]["pct"]) == (50.0, 90.0, 50.0)
    assert _kt(kt)["Sale MA"]["items"]["debt"]["actual"] == 50.0
    r = _post(kt, pct=60, note="x")                                                          # sau khi chốt: không sửa được nữa
    assert r.status_code == 409 and _rows(kt)["Sale MA"]["debt"] == 50.0


def test_luu_so_sua_dung_luc_chot_thang(client, clock, monkeypatch):
    """Tháng được chốt giữa lúc đang lưu số sửa (sau lần kiểm "đã chốt" đầu tiên, trước giao dịch ghi — lúc máy chủ đang tính số CRM để
    ghi nhật ký): lần kiểm trong giao dịch trả 409, không ghi số sửa / nhật ký nào."""
    clock.set(datetime(2027, 1, 5, 9, 0))
    _team()
    _debt(["2026-12-21", "2026-12-22", "2026-12-23"])
    kt = login(client, "kt.m")
    orig, hit = kpi_score._month_report, []

    def close_meanwhile(sales, ym, final=False):
        if not hit:                                      # người khác chốt tháng ngay lúc này (ghi thẳng như tiến trình khác)
            hit.append(ym)
            with db.cursor() as con:
                con.execute("INSERT INTO kpi_close(ym,data,closed_by,closed_by_name,closed_at,note) VALUES(?,?,?,?,?,?)",
                            (ym, "{}", "admin", "Quản trị", "2027-01-05T09:00", ""))
        return orig(sales, ym, final)

    assert kpi_close.closed("2026-12") is None
    monkeypatch.setattr(kpi_score, "_month_report", close_meanwhile)
    r = _post(kt, pct=80, note=NOTE)
    assert hit == ["2026-12"]
    assert r.status_code == 409 and "mở chốt KPI" in r.json()["detail"]
    assert _n("kpi_month_manual") == _n("kpi_month_manual_log") == 0
    assert kpi_close.closed("2026-12")["closed_by"] == "admin"                              # bản chốt của người kia giữ nguyên


def test_sao_luu_tro_ly_va_tai_lieu():
    assert {"kpi_month_manual", "kpi_month_manual_log"} <= set(backup.TABLES)
    assert ai_view.VIEWS["kpi_cong_no_sua"][0] == "/api/kpiscore/manual/log" and "kpi_cong_no_sua" not in ai_view.INTERNAL
    assert "Sửa % Công nợ đạt" in ai_view.SO_TAY and "debt_manual" in ai_view.VIEWS["kpi_cham_diem"][1]


# ---------------------------------------------------------------------------
# Giao diện (Node): bảng KPI theo sale (kpsLoad), cửa sổ từng sale (kpsSale + kpsManBox), nút Lưu / Bỏ sửa (kpsManSave)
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
def test_giao_dien(client, clock, tmp_path):
    clock.set(DEC)
    _team()
    _debt(["2026-12-21", "2026-12-22", "2026-12-23"])
    kt = login(client, "kt.m")
    assert _post(kt, pct=75, note='Theo file "kế toán" <tự chấm>').status_code == 200
    J = {"main": kt.get("/api/kpiscore?ym=2026-12").json(), "kt": kt.get("/api/kpiscore/sale?sale=Sale MA&ym=2026-12").json(),
         "mb": kt.get("/api/kpiscore/sale?sale=Sale MB&ym=2026-12").json(), "tot": _kt(kt)["Sale MA"]["items"]["debt"]}
    J["sale"] = login(client, "sale.ma").get("/api/kpiscore/sale?sale=Sale MA&ym=2026-12").json()
    clock.set(datetime(2027, 1, 5, 9, 0))
    kt = login(client, "kt.m")
    assert kt.post("/api/kpitotal/close", json={"ym": "2026-12"}).status_code == 200
    J["closed"] = kt.get("/api/kpiscore/sale?sale=Sale MA&ym=2026-12").json()
    code = "".join(_line(x) for x in ("const dmy=", "const esc=", "const fmt=", "const okrNum=")) + \
        _until("const kpsPct=", "// Doanh số không về sale nào") + _until("async function kpsLoad(", "function kpsCfg(")
    js = f"""const EL={{}};const $=q=>EL[q]||(EL[q]={{style:{{}},dataset:{{}},innerHTML:'',value:''}});
let html='';const state={{kpiYm:'2026-12',page:'kpi',kpiTab:'score'}};const iso=d=>'2026-12-24';
const topbar=()=>'',bindTopbar=()=>{{}},closeModal=()=>{{}},toast=()=>{{}};const evModal=h=>{{html=h}};
const ERR=[],CALLS=[];const evErr=(id,m)=>{{ERR.push([id,m])}};const evRun=async(b,f)=>{{await f()}};
const J={json.dumps(J, ensure_ascii=False)};let SALE=null;
const api=async(p,o)=>{{if(o&&o.method){{CALLS.push([p,o.body]);return {{ok:true}}}}return JSON.parse(JSON.stringify(p.startsWith('/kpiscore/sale')?SALE:J.main))}};
{code}
await kpsLoad();const main=EL['#main'].innerHTML;
const win=async(d,s)=>{{SALE=d;EL['#kpsMan']={{innerHTML:''}};await kpsSale(s);return {{html,box:EL['#kpsMan'].innerHTML}}}};
const w={{kt:await win(J.kt,'Sale MA'),mb:await win(J.mb,'Sale MB'),sale:await win(J.sale,'Sale MA'),closed:await win(J.closed,'Sale MA')}};
const num=['85','85,5','85.5%','85,50','100','0',' 90 % ','100,5','-1','abc','85,55','','1e2'].map(kpsManNum);
SALE=J.kt;const put=(p,n)=>{{EL['#kpsManPct']={{value:p}};EL['#kpsManWhy']={{value:n}}}};const B=(o)=>({{dataset:{{s:'Sale MA',ym:'2026-12',...o}}}});
put('abc','');await kpsManSave(B({{had:'1'}}));put('80,5',' ');await kpsManSave(B({{had:'1'}}));put('',' ');await kpsManSave(B({{had:'0'}}));
const n0=CALLS.length;put('80,5','Theo file kế toán');await kpsManSave(B({{had:'1'}}));put('99','');await kpsManSave(B({{clear:'1'}}));
put('','');await kpsManSave(B({{had:'1'}}));
console.log(JSON.stringify({{main,w,num,ERR,CALLS,n0,mark:kpsManMark(J.tot),nomark:kpsManMark({{}})}}))"""
    out = _node(js, tmp_path)
    main, w = out["main"], out["w"]
    row = re.search(r'<tr class="ovclick" data-s="Sale MA".*?</tr>', main).group(0)
    team = re.search(r'<tr class="kpiteam"><td></td><td><b>TEAM TEAM M</b>.*?</tr>', main).group(0)
    t = "Sửa tay % Công nợ đạt cả tháng — Kế toán M lúc 10:00 ngày 24/12/2026. Lý do: Theo file &quot;kế toán&quot; &lt;tự chấm&gt;. CRM tính 90%"
    assert ">75%</b> <span class=\"kpsmark\"" in row and f'title="{t}"' in row and "CRM tính 90% · 3 ngày" in row and 'aria-label="Đã sửa tay"' in row
    assert "<tự chấm>" not in main and '"kế toán"' not in main                                   # lý do đã thoát HTML
    assert ">85%</b>" in team                                                               # trung bình team (90 + 75 + 90) / 3 dùng số sửa
    assert ">86,3%</b>" in main and "kế toán sửa % cả tháng của 1 sale" in main              # thẻ số: (90 + 75 + 90 + 90) / 4
    k = w["kt"]
    assert "Công nợ: <b" in k["html"] and "CRM tính 90% (3 ngày)" in k["html"] and '<div id="kpsMan"></div>' in k["html"]
    assert "<input" not in k["html"]                                                        # ô sửa vẽ sau evModal (không tự nhận con trỏ)
    kb = k["box"]
    assert "Sửa % Công nợ đạt tháng 12/2026" in kb and 'id="kpsManPct"' in kb and 'value="75"' in kb and 'placeholder="CRM 90"' in kb
    assert 'id="kpsManWhy"' in kb and 'value="Theo file &quot;kế toán&quot; &lt;tự chấm&gt;"' in kb and ">Bỏ sửa</button>" in kb
    assert "Sửa lần cuối: Kế toán M · 10:00 ngày 24/12/2026" in kb and "Nhật ký sửa (1)" in kb and 'data-had="1"' in kb
    assert "Đang dùng <b>75%</b> sửa tay · CRM tính 90%" in kb and 'class="kpsmanbt"' in kb
    mb = w["mb"]["box"]
    assert 'value=""' in mb and 'placeholder="CRM 90"' in mb and "Bỏ sửa" not in mb and "Đang dùng số CRM tính: <b>90%</b>" in mb
    assert "Nhật ký sửa" not in mb and "✎" not in w["mb"]["html"] + mb
    sv = w["sale"]["box"]
    assert "<input" not in sv and "<button class=\"btn primary\"" not in sv and "Nhật ký sửa (1)" in sv
    assert "✎</span> % Công nợ đạt cả tháng: <b>75%</b> sửa tay · CRM tính 90% · lý do: Theo file &quot;kế toán&quot; &lt;tự chấm&gt;" in sv
    assert "Sửa lần cuối: Kế toán M · 10:00 ngày 24/12/2026" in sv
    cl = w["closed"]["box"]
    assert "<input" not in cl and "đã chốt — mở chốt KPI (tab KPI tổng hợp › Mở lại tháng)" in cl and "<b>75%</b> sửa tay" in cl
    assert "do kế toán sửa" not in main + kb + sv + cl                                     # người sửa có thể là BGĐ / quản trị
    assert out["num"] == [85, 85.5, 85.5, 85.5, 100, 0, 90, None, None, None, None, None, None]
    assert [e[0] for e in out["ERR"]] == ["kpsManPct", "kpsManWhy", "kpsManPct"] and out["n0"] == 0
    assert "tối đa 1 chữ số thập phân" in out["ERR"][0][1] and "lý do" in out["ERR"][1][1]
    body = {"ym": "2026-12", "sale": "Sale MA", "part": "debt"}
    assert [c[1] for c in out["CALLS"]] == [{**body, "pct": 80.5, "note": "Theo file kế toán"}, {**body, "pct": None, "note": ""},
                                            {**body, "pct": None, "note": ""}] and {c[0] for c in out["CALLS"]} == {"/kpiscore/manual"}
    assert "✎" in out["mark"] and "CRM tính 90%" in out["mark"] and out["nomark"] == ""


@NODE
def test_giao_dien_nhat_ky_bo_sua_kpi_tong_hop(client, clock, tmp_path):
    """Giao diện (Node): Nhật ký sửa (kpsManLog — mới nhất trước, bấm lần nữa thì đóng); dạng chỉ xem sau khi bỏ sửa (dòng số CRM đang dùng
    + "Lần cuối bỏ sửa"); Bỏ sửa / xoá trống ô % khi ô Lý do còn điền sẵn lý do cũ thì không gửi lại lý do cũ (gõ lý do khác thì gửi);
    KPI tổng hợp: Hiện từng mục (ktRender) và cửa sổ từng sale (ktSale) có ✎ + "CRM tính X%"."""
    clock.set(DEC)
    _team()
    _debt(["2026-12-21", "2026-12-22", "2026-12-23"])
    kt = login(client, "kt.m")
    for body in ({"pct": "85,5", "note": "Lý do A"}, {"pct": None}, {"pct": 75, "note": NOTE},
                 {"sale": "Sale MB", "pct": 80, "note": "Lý do B"}, {"sale": "Sale MB", "pct": None, "note": "Nhập nhầm sale"}):
        assert _post(kt, **body).status_code == 200, body
    J = {"log": kt.get("/api/kpiscore/manual/log?ym=2026-12&sale=Sale MA").json(), "tot": kt.get("/api/kpitotal?ym=2026-12").json(),
         "kt": kt.get("/api/kpiscore/sale?sale=Sale MA&ym=2026-12").json()}
    J["mb"] = login(client, "sale.mb").get("/api/kpiscore/sale?sale=Sale MB&ym=2026-12").json()       # sale chỉ xem, kế toán đã bỏ sửa
    code = "".join(_line(x) for x in ("const dmy=", "const esc=", "const fmt=", "const fmtK=", "const okrNum=")) + \
        _until("const kpsPct=", "// Lưu chỉ tiêu:") + _until("async function kpsLoad(", "function kpsCfg(") + \
        _until("function ktVal(", "function ktPlan(")
    js = f"""const EL={{}};const $=q=>EL[q]||(EL[q]={{style:{{}},dataset:{{}},classList:{{add(){{}},remove(){{}}}},innerHTML:'',value:''}});
let html='';const state={{kpiYm:'2026-12',page:'kpi',kpiTab:'total'}};const iso=d=>'2026-12-24';
const topbar=()=>'',bindTopbar=()=>{{}},closeModal=()=>{{}},toast=()=>{{}};const evModal=h=>{{html=h}};
const ERR=[],CALLS=[],GETS=[];const evErr=(id,m)=>{{ERR.push([id,m])}};const evRun=async(b,f)=>{{await f()}};
const J={json.dumps(J, ensure_ascii=False)};let SALE=null;
const api=async(p,o)=>{{if(o&&o.method){{CALLS.push([p,o.body]);return {{ok:true}}}}GETS.push(p);
  return JSON.parse(JSON.stringify(p.startsWith('/kpiscore/manual/log')?J.log:SALE))}};
{code}
const win=async(d,s)=>{{SALE=d;EL['#kpsMan']={{innerHTML:''}};await kpsSale(s);return EL['#kpsMan'].innerHTML}};
// nhật ký: mở rồi đóng
const kb=await win(J.kt,'Sale MA');EL['#kpsManHist']={{innerHTML:'',dataset:{{}}}};const LB={{dataset:{{s:'Sale MA',ym:'2026-12'}}}};
await kpsManLog(LB);const log1=EL['#kpsManHist'].innerHTML,open1=EL['#kpsManHist'].dataset.open;
await kpsManLog(LB);const log2=EL['#kpsManHist'].innerHTML,open2=EL['#kpsManHist'].dataset.open;
// ô nhập như trình duyệt: value = defaultValue = thuộc tính value của ô vừa vẽ (lý do cũ điền sẵn)
const unesc=s=>s.replace(/&quot;/g,'"').replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&');
const attr=(h,id)=>{{const m=h.match(new RegExp('id="'+id+'"[^>]*?\\\\svalue="([^"]*)"'));return m?unesc(m[1]):null}};
const put=(h,o={{}})=>{{const p=attr(h,'kpsManPct'),n=attr(h,'kpsManWhy');EL['#kpsManPct']={{value:o.p??p,defaultValue:p}};EL['#kpsManWhy']={{value:o.n??n,defaultValue:n}};return [p,n]}};
const B=o=>({{dataset:{{s:'Sale MA',ym:'2026-12',...o}}}});SALE=J.kt;
const pre=put(kb);await kpsManSave(B({{clear:'1'}}));                       // Bỏ sửa, không đụng ô Lý do
put(kb,{{n:'Nhập nhầm sale'}});await kpsManSave(B({{clear:'1'}}));           // Bỏ sửa, gõ lý do bỏ sửa
put(kb,{{p:''}});await kpsManSave(B({{had:'1'}}));                         // xoá trống ô % rồi Lưu, không đụng ô Lý do
put(kb,{{p:'85'}});await kpsManSave(B({{had:'1'}}));                       // chỉ đổi số: giữ lý do điền sẵn
// dạng chỉ xem sau khi bỏ sửa
const mb=await win(J.mb,'Sale MB');
// KPI tổng hợp
state.ktD=J.tot;state.ktDet=true;EL['#ktBody']={{innerHTML:''}};ktRender();const det=EL['#ktBody'].innerHTML;
state.ktDet=false;ktRender();const grp=EL['#ktBody'].innerHTML;
EL['#modalBody']={{style:{{}},innerHTML:''}};ktSale('Sale MA');const ks=EL['#modalBody'].innerHTML;
console.log(JSON.stringify({{log1,open1,log2,open2,pre,CALLS,ERR,GETS,mb,det,grp,ks}}))"""
    out = _node(js, tmp_path)
    L = out["log1"]
    assert out["open1"] == "1" and out["log2"] == "" and out["open2"] == ""
    assert any(g.startswith("/kpiscore/manual/log?ym=2026-12&sale=Sale%20MA&_=") for g in out["GETS"])
    a, b, c = (L.index(x) for x in ("số CRM → <b>75%</b> <span class=\"muted\">(CRM tính 90%)</span> — " + NOTE + "</li>",
                                    "85,5% → bỏ sửa (về số CRM) <span class=\"muted\">(CRM tính 90%)</span></li>",
                                    "số CRM → <b>85,5%</b> <span class=\"muted\">(CRM tính 90%)</span> — Lý do A</li>"))
    assert a < b < c and L.count("<li>") == 3 and "10:00 ngày 24/12/2026 · <b>Kế toán M</b>: " in L          # mới nhất trước
    assert out["pre"] == ["75", NOTE] and out["ERR"] == []
    body = {"ym": "2026-12", "sale": "Sale MA", "part": "debt"}
    assert [c[1] for c in out["CALLS"]] == [{**body, "pct": None, "note": ""}, {**body, "pct": None, "note": "Nhập nhầm sale"},
                                            {**body, "pct": None, "note": ""}, {**body, "pct": 85, "note": NOTE}]
    mb = out["mb"]
    assert "<input" not in mb and "✎" not in mb and "% Công nợ đạt cả tháng: đang dùng số CRM tính <b>90%</b>" in mb
    assert "Lần cuối bỏ sửa: Kế toán M · 10:00 ngày 24/12/2026" in mb and "Nhật ký sửa (2)" in mb and "Bỏ sửa lần cuối" not in mb
    t = f"Sửa tay % Công nợ đạt cả tháng — Kế toán M lúc 10:00 ngày 24/12/2026. Lý do: {NOTE}. CRM tính 90%"
    ra = re.search(r'<tr class="ovclick" data-s="Sale MA".*?</tr>', out["det"]).group(0)
    rb = re.search(r'<tr class="ovclick" data-s="Sale MB".*?</tr>', out["det"]).group(0)
    assert f'title="{t}" aria-label="Đã sửa tay">✎</span>' in ra and ">75%</b>" in ra and "✎" not in rb
    assert 'class="kpsmark"' not in out["grp"] and "CRM tính 90%" in out["det"]             # dạng gộp nhóm: không có ô từng mục
    ks = re.search(r"<tr><td class=\"small\">KPI chấm điểm</td><td><b>Công nợ</b></td>.*?</tr>", out["ks"]).group(0)
    assert f'<td class="r">75% <span class="kpsmark" title="{t}" aria-label="Đã sửa tay">✎</span><div class="small muted">CRM tính 90%</div>' in ks
