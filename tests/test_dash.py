"""Tổng quan 2 tab con (app/dash.py): quyền / phạm vi, dạng dữ liệu, thứ tự team và tổng khớp, chia khách không làm tăng giả,
luật kết luận (team / sale / phòng nội bộ, kèm các chốt chặn: ngày lễ, nghỉ phép, việc chờ duyệt, trưởng nhóm tự ĐẠT to-do),
so kỳ trước, định dạng tiền. Tên người / khách giả. Hôm nay cố định 11/12/2026 (thứ 6) như conftest; KPI tổng hợp dùng số giả cố định."""
import copy
import json
import shutil
import subprocess
from datetime import date

import pytest

from app import ai_view, dash, db, kpi_total, live, reports, work

from conftest import add_user, login
from test_frontend import HTML

ITEMS = [{"k": "rev", "name": "Doanh số", "group": "Chỉ tiêu", "unit": "đ", "kind": "target", "page": "kpi", "weight": 30, "target": None},
         {"k": "reply", "name": "Trả lời KH", "group": "KPI chấm điểm", "unit": "%", "kind": "pct", "page": "tasks", "weight": 10,
          "target": None}]


def _row(sale, team, lead, act, tg, reply, score, cov=100):
    pct = round(act / tg * 100, 1) if tg else None
    return {"sale": sale, "team": team, "lead": lead, "coverage": cov, "own": score, "score": score,
            "items": {"rev": {"actual": act, "target": tg, "weight": 30, "pct": pct, "score": None if pct is None else min(pct, 100),
                              "own_target": False},
                      "reply": {"actual": reply, "target": 100, "weight": 10, "pct": reply, "score": reply, "own_target": False}},
            "groups": {"Chỉ tiêu": None if pct is None else min(pct, 100), "KPI chấm điểm": reply}}


FAKE = {   # thứ tự dòng như kpi_total: theo thứ tự team ở Xếp team (Team 2 trước Team 1)
    "2026-12": [_row("Sale C", "Team 2", False, 60e6, 150e6, 60, 70), _row("Sale A", "Team 1", False, 30e6, 60e6, 80, 75),
                _row("Sale B", "Team 1", True, 20e6, 100e6, 100, 50)],
    "2026-11": [_row("Sale C", "Team 2", False, 160e6, 150e6, 75, 88), _row("Sale A", "Team 1", False, 50e6, 60e6, 70, 76),
                _row("Sale B", "Team 1", True, 90e6, 100e6, 100, 92)],
}
CALLS = []


def _fake_report(ym):
    CALLS.append(ym)
    rows = copy.deepcopy(FAKE.get(ym, []))
    teams = []
    for t in dict.fromkeys(r["team"] for r in rows):
        L = [r for r in rows if r["team"] == t]
        ld = next((r for r in L if r["lead"]), None)
        teams.append({"team": t, "n": len(L), "avg": round(sum(r["own"] for r in L) / len(L), 1), "groups": {},
                      "lead": ld["sale"] if ld else None, "lead_score": ld["score"] if ld else None})
    cur = ym == "2026-12"
    return {"ym": ym, "plan_ym": ym, "items": copy.deepcopy(ITEMS), "groups": ["Chỉ tiêu", "KPI chấm điểm"],
            "cfg": {"cap": 100.0, "lead": 50.0}, "rows": rows, "teams": teams, "current": cur, "time_pct": 35 if cur else 100,
            "days_passed": 11 if cur else 30, "days_total": 31 if cur else 30, "unmatched": []}


@pytest.fixture(autouse=True)
def co_dinh(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 11)
    monkeypatch.setattr(reports, "date", D)
    monkeypatch.setattr(kpi_total, "report", _fake_report)
    dash._MEMO.clear()
    CALLS.clear()
    work._people_cache[1] = None
    yield
    dash._MEMO.clear()
    work._people_cache[1] = None


INV = (  # (khách, ngày, người bán, tiền) — kỳ này 01–11/12, kỳ trước 20–30/11 (cùng 11 ngày)
    (1, "2026-10-01", "Sale A", 15e6), (1, "2026-11-25", "Sale A", 20e6), (1, "2026-12-05", "Sale A", 30e6),
    (2, "2026-11-22", "Sale B", 15e6), (2, "2026-12-03", "Sale B", 12e6),
    (3, "2026-09-15", "Sale C", 9e6), (3, "2026-11-21", "Sale C", 50e6), (3, "2026-12-04", "Sale C", 50e6),
    (4, "2026-10-10", "Sale A", 5e6), (4, "2026-11-24", "Sale A", 10e6), (4, "2026-12-06", "Sale C", 10e6),   # khách chuyển A → C
    (5, "2026-11-26", "Sale B", 4e6), (5, "2026-12-02", "Sale B", 5e6),                                      # khách chưa gán sale
    (6, "2026-12-07", "NV KT", 3e6),                                                                           # team Kế toán (không chấm)
    (7, "2026-12-08", "Sale A", 2e6),                                                                          # khách đã khoá
    (8, "2026-12-10", "Sale B", 8e6),                                                                          # mua lần đầu kỳ này
    (9, "2026-12-09", "Sale A", 5e6),                                                                          # Sale A tự phát triển khách mới
    (None, "2026-11-27", "Sale B", 1.5e6), (None, "2026-12-09", "Sale B", 1e6),                               # khách lẻ
)
CUST = ((1, "Sale A", 1, 60e6), (2, "Sale B", 1, 0), (3, "Sale C", 1, 0), (4, "Sale C", 1, 0), (5, None, 1, 0), (6, "NV KT", 1, 0),
        (7, "Sale A", 0, 0), (8, "Sale B", 1, 0), (9, "Sale A", 1, 0))
KY = "from=2026-12-01&to=2026-12-11"


def _seed():
    add_user("sale.a", role="sale", dept="SALE", sale_name="Sale A", display_name="Sale A")
    add_user("lead.b", role="lead", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("sale.c", role="sale", dept="SALE", sale_name="Sale C", display_name="Sale C")
    add_user("ketoan", role="accountant", dept="KT", display_name="Kế toán A")
    add_user("sep", role="bgd", dept="BGD", display_name="Sếp A")
    add_user("mkt.a", role="mkt", dept="MKT", display_name="NV MKT")
    with db.cursor() as con:
        con.executemany("INSERT OR REPLACE INTO teams(sale,team,position) VALUES(?,?,?)",
                        [("Sale A", "Team 1", 2), ("Sale B", "Team 1", 2), ("Sale C", "Team 2", 1), ("NV KT", "Kế toán", 3)])
        for cid, s, act, debt in CUST:
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,debt) VALUES(?,?,?,?,?,?)",
                        (cid, f"KH{cid}", f"Khách {cid}", act, s, debt))
        for n, (cid, d, who, v) in enumerate(INV, 1):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,?,1,?,?)",
                        (n, f"HD{n}", cid, d + " 10:00:00", v, who))
        con.execute("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,by,src) VALUES(4,'Sale A','Sale C','2026-11-28 09:00:00','','crm')")
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(1,'TT1','2026-12-03 10:00:00',5000000,1,0)")
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(2,'TT2','2026-09-15 10:00:00',1000000,3,0)")
        con.execute("INSERT INTO tasks(title,due_date,assigned_to,status) VALUES('Gọi khách','2026-12-11','Sale A','open')")
        con.execute("INSERT INTO tasks(title,due_date,assigned_to,status) VALUES('Nhắc nợ','2026-12-09','Sale A','open')")
        con.execute("INSERT INTO tasks(title,due_date,assigned_to,status) VALUES('Gọi khách 2','2026-12-08','Sale C','open')")
    work._people_cache[1] = None


def _role(code, pages, perms=(), scope="all"):
    with db.cursor() as con:
        con.execute("INSERT OR REPLACE INTO roles(code,name,pages,scope,perms,builtin,position) VALUES(?,?,?,?,?,0,50)",
                    (code, code, json.dumps(list(pages)), scope, json.dumps(list(perms))))


# ---------------------------------------------------------------------------- quyền & phạm vi
def test_quyen(client):
    _seed()
    login(client, "mkt.a")
    assert client.get(f"/api/dash/business?{KY}").status_code == 403          # không có trang Tổng quan (page_guard)
    for u in ("sale.a", "lead.b", "ketoan"):
        login(client, u)
        assert client.get(f"/api/dash/business?{KY}").status_code == 200, u
        r = client.get("/api/dash/people")
        assert r.status_code == 403 and "Ban giám đốc" in r.json()["detail"], u
    assert client.get("/api/dash/person?kind=sale&who=Sale A").status_code == 403
    login(client, "sale.a")
    assert client.get("/api/dash/person?kind=sale&who=Sale A").status_code == 403
    for u, pw in (("sep", "secret123"), ("admin", "admin-test")):
        login(client, u, pw)
        assert client.get("/api/dash/people").status_code == 200, u
        assert client.get("/api/dash/person?kind=sale&who=Sale A").status_code == 200, u


def test_loi_tham_so(admin):
    _seed()
    assert admin.get("/api/dash/business?from=2026-13-01&to=2026-12-11").status_code == 400
    assert admin.get("/api/dash/business?from=2026-12-11&to=2026-12-01").status_code == 400
    assert admin.get("/api/dash/business?from=2025-01-01&to=2026-12-11").status_code == 400       # quá 400 ngày
    assert admin.get("/api/dash/people?ym=2026-1").status_code == 400
    assert admin.get("/api/dash/people?ym=2027-01").status_code == 400                           # tháng chưa tới
    assert admin.get("/api/dash/person?kind=abc&who=Sale A").status_code == 400
    assert admin.get("/api/dash/person?kind=sale&who=Không Có").status_code == 404
    assert admin.get("/api/dash/person?kind=work&who=khong.co").status_code == 404
    assert admin.get("/api/dash/person?kind=work&who=sale.a").status_code == 404                   # phòng SALE: xem theo KPI tổng hợp


def test_pham_vi(client):
    _seed()
    login(client, "sale.a")
    d = client.get(f"/api/dash/business?{KY}").json()
    assert d["scope"] == "own" and d["filtered"] is False
    assert d["company"]["revenue"] == 37e6                       # khách của mình (cả khách đã khoá)
    names = {x["sale"] for g in d["groups"] for x in g["sales"]}
    assert names == {"Sale A"} and d["me"]["sale"] == "Sale A" and d["me"]["rev"] == 35e6
    assert d["target"]["actual"] == 30e6 and d["target"]["target"] == 60e6 and d["target"]["n_sales"] == 1
    assert all(g["status"] is None for g in d["groups"])          # sale: đánh giá ở ô "Kết quả của bạn" (cách Chia khách)
    assert d["tasks"] == {"today": 1, "overdue": 1, "who": "mine"}
    assert any(c["text"].startswith("Đánh giá của bạn") for c in d["conclusions"])
    login(client, "lead.b")
    d = client.get(f"/api/dash/business?{KY}").json()
    assert d["scope"] == "team" and [g["key"] for g in d["groups"]] == ["t:Team 1", "rest"]
    assert {x["sale"] for x in d["groups"][0]["sales"]} == {"Sale A", "Sale B"}
    assert d["groups"][0]["sales"][0]["sale"] == "Sale B"        # trưởng nhóm đứng đầu team
    assert d["company"]["revenue"] == 57e6 and d["tasks"]["who"] == "team"
    d = client.get(f"/api/dash/business?{KY}&sale=Sale A").json()             # trưởng nhóm lọc 1 sale: không ghi "của team"
    assert d["filtered"] is True and d["scope"] == "team" and d["conclusions"][0]["text"].startswith("Doanh số (đang lọc sale) 37 tr")
    login(client, "admin", "admin-test")
    d = client.get(f"/api/dash/business?{KY}&sale=Sale A|Sale C").json()
    assert d["filtered"] is True and d["scope"] == "all" and d["company"]["revenue"] == 97e6
    assert {x["sale"] for g in d["groups"] for x in g["sales"]} == {"Sale A", "Sale C"}
    assert d["target"]["target"] == 210e6
    assert client.get(f"/api/dash/business?{KY}&_=1").json()["filtered"] is False


def test_thu_tu_va_tong_khop(admin):
    _seed()
    d = admin.get(f"/api/dash/business?{KY}").json()
    assert d["period"] == {"from": "2026-12-01", "to": "2026-12-11", "prev_from": "2026-11-20", "prev_to": "2026-11-30", "days": 11}
    assert [g["key"] for g in d["groups"]] == ["t:Team 2", "t:Team 1", "s:Kế toán", "rest"]        # thứ tự team ở Cài đặt, không theo ABC
    assert [g["kind"] for g in d["groups"]] == ["team", "team", "skip", "rest"]
    co = d["company"]
    assert (co["revenue"], co["revenue_p"], co["invoices"], co["invoices_p"]) == (126e6, 100.5e6, 10, 6)
    assert (co["buyers"], co["buyers_p"], co["first"], co["first_p"]) == (9, 5, 4, 2)
    assert sum(g["rev"] for g in d["groups"]) == pytest.approx(co["revenue"])
    assert sum(g["rev_p"] for g in d["groups"]) == pytest.approx(co["revenue_p"])
    rest = d["groups"][-1]
    assert rest["rev"] == pytest.approx(8e6) and rest["rev_p"] == pytest.approx(5.5e6)    # khách lẻ + chưa gán + đã khoá
    assert rest["buyers"] is None and rest["own_new"] is None and rest["sales"] == []
    skip = d["groups"][2]
    assert skip["status"] is None and skip["sales"][0]["status"] is None                  # team Kế toán: không chấm
    s = d["series"]
    assert s["gran"] == "day" and len(s["labels"]) == len(s["cur"]) == len(s["prev"]) == 11
    assert s["labels"][0] == "01/12" and s["prev_labels"][0] == "20/11"
    assert sum(s["cur"]) == pytest.approx(126e6) and sum(s["prev"]) == pytest.approx(100.5e6)
    assert s["cur"][4] == 30e6 and s["prev"][5] == 20e6                                    # 05/12 ↔ 25/11 (cùng thứ tự ngày)
    t = d["target"]
    assert (t["ym"], t["current"], t["days_passed"], t["days_total"]) == ("2026-12", True, 11, 31)
    assert (t["actual"], t["target"], t["n_sales"]) == (110e6, 310e6, 3)
    assert t["forecast"] == pytest.approx(110e6 / 11 * 31, abs=1) and t["prev"]["pct"] == pytest.approx(300 / 310 * 100, abs=0.1)
    db_ = d["debt"]
    assert (db_["ym"], db_["prev_ym"], db_["debt"], db_["over"], db_["prev"]["over"]) == ("2026-12", "2026-11", 60e6, 10e6, 15e6)
    assert (db_["collected"], db_["collected_p"]) == (5e6, 0)
    assert db_["top"][0]["code"] == "KH1" and db_["top"][0]["over"] == 10e6
    t1 = next(g for g in d["groups"] if g["key"] == "t:Team 1")
    assert t1["debt"]["over"] == 10e6 and t1["debt"]["over_p"] == 15e6
    assert t1["tg"] == {"actual": 50e6, "target": 160e6, "pct": 31.2}
    assert t1["ev"] == {"grow": 1, "stable": 1, "warn": 0} and t1["status"] in ("grow", "stable", "warn")
    a = next(x for x in t1["sales"] if x["sale"] == "Sale A")
    assert a["tg"] == {"actual": 30e6, "target": 60e6, "pct": 50.0, "pct_p": 83.3}
    assert a["debt"]["over_p"] == 15e6 and a["status"] == "grow"
    assert d["eval"] is True and 3 <= len(d["conclusions"]) <= 5 and d["rules"] == dash.RULES_BUSINESS
    assert d["conclusions"][0]["text"] == "Doanh số 126 tr, tăng 25,4% so kỳ trước (100 tr) — Team 1 +20 tr"
    assert any("Chỉ tiêu tháng 12/2026" in c["text"] for c in d["conclusions"])
    assert {c["level"] for c in d["conclusions"]} <= {"good", "bad", "warn", "info"}
    assert d["tasks"] == {"today": 1, "overdue": 2, "who": "all"}


def test_chia_khach_khong_tang_gia(admin):
    """Khách 4 chuyển Sale A (Team 1) → Sale C (Team 2), 10 tr mỗi kỳ: cả hai kỳ đều tính cho người đang phụ trách,
    nên Team 2 không có ▲ Doanh số khách (nếu tính theo người bán từng kỳ thì Team 2 tăng 20% giả)."""
    _seed()
    d = admin.get(f"/api/dash/business?{KY}").json()
    t2 = next(g for g in d["groups"] if g["key"] == "t:Team 2")
    assert (t2["rev"], t2["rev_p"]) == (60e6, 60e6)
    assert not any(w.startswith("▲ Doanh số khách") for w in t2["why"])
    c = t2["sales"][0]
    assert c["sale"] == "Sale C" and not any(w.startswith("▲ Doanh số khách") for w in c["why"])
    t1 = next(g for g in d["groups"] if g["key"] == "t:Team 1")
    assert (t1["rev"], t1["rev_p"]) == (55e6, 35e6)              # khách 4 không còn ở kỳ trước của Team 1


def test_khong_quyen_tung_phan(client):
    _seed()
    r = db.one("SELECT pages FROM roles WHERE code='accountant'")
    with db.cursor() as con:
        con.execute("UPDATE roles SET pages=? WHERE code='accountant'", (json.dumps([p for p in json.loads(r["pages"]) if p != "debts"]),))
    login(client, "ketoan")
    d = client.get(f"/api/dash/business?{KY}").json()
    assert d["debt"] is None and all(g["debt"] is None for g in d["groups"])
    assert not any(c["href"] == "#debts" for c in d["conclusions"])
    assert d["target"] is not None and d["eval"] is True
    _role("xem_tq", ["overview"])
    CALLS.clear()
    add_user("xem", role="xem_tq", dept="BGD", display_name="Người xem")
    login(client, "xem")
    d = client.get(f"/api/dash/business?{KY}").json()
    assert d["eval"] is False and d["target"] is None and d["debt"] is None
    assert all(g["status"] is None and g["ev"] is None and g["own_new"] is None for g in d["groups"])
    assert all(x["status"] is None and x["tg"] is None and x["own_new"] is None for g in d["groups"] for x in g["sales"])
    assert not any("sale Cần chú ý" in c["text"] or "sale Phát triển" in c["text"] for c in d["conclusions"])
    assert CALLS == []                                           # không có trang KPI: không tính KPI tổng hợp


# ---------------------------------------------------------------------------- hàm chấm (thuần)
CTX = {"current": True, "days_passed": 11, "time_pct": 35.48, "least_rev": 5e6, "least_over": 5e6}
G0 = {"rev": 100e6, "rev_p": 100e6, "buyers": 100, "buyers_p": 100, "own_new": 0, "own_new_p": 0, "debt": None, "tg": None}


def test_team_eval():
    st, why, sc = dash.team_eval(dict(G0, rev=106e6, buyers=110), CTX)          # +6%, +6 tr; khách có mua +10%
    assert (st, sc) == ("grow", 2) and why[0].startswith("▲ Doanh số khách tăng 6%")
    st, why, sc = dash.team_eval(dict(G0, rev=95.1e6), CTX)                     # −4,9%: chưa đủ 5%
    assert (st, why, sc) == ("stable", [dash.NO_CHANGE], 0)
    st, why, sc = dash.team_eval(dict(G0, rev=70.67e6, rev_p=66.67e6), CTX)      # +6% nhưng chỉ 4 tr
    assert sc == 0 and why == [dash.NO_CHANGE]
    st, why, sc = dash.team_eval(dict(G0, tg={"pct": 0.857 * 35.48, "target": 1e8}), CTX)       # tiến độ 0,857 ngày 11
    assert sc == -1 and why[0].startswith("▼ Doanh số mới đạt")
    st, why, sc = dash.team_eval(dict(G0, tg={"pct": 5, "target": 1e8}), dict(CTX, days_passed=4, time_pct=12.9))   # ngày 4: chưa so
    assert sc == 0
    past = dict(CTX, current=False)
    assert dash.team_eval(dict(G0, tg={"pct": 104, "target": 1e8}), past)[2] == 1
    assert dash.team_eval(dict(G0, tg={"pct": 75, "target": 1e8}), past)[2] == -1
    st, why, sc = dash.team_eval(dict(G0, debt={"over": 20e6, "over_p": 10e6}), CTX)   # nợ quá hạn tăng là xấu
    assert sc == -1 and why[0].startswith("▼ Nợ quá hạn tăng 100%") and "cuối tháng trước 10 tr" in why[0]
    st, why, sc = dash.team_eval(dict(G0, rev=80e6, buyers=80, own_new=0, own_new_p=3), CTX)    # doanh số giảm + khách + tự phát triển
    assert (st, sc) == ("warn", -3)
    st, why, sc = dash.team_eval(dict(G0, rev=80e6, buyers=120, own_new=4, own_new_p=0, debt={"over": 0, "over_p": 20e6}), CTX)
    assert (st, sc) == ("stable", 2)                             # điểm +2 nhưng doanh số (chỉ số chính) giảm → không Phát triển


def test_work_eval():
    ctx = {"hol_cur": 0, "hol_prev": 0, "self_share": None}
    c = {"kpi": 80, "khoan": 76, "n_total": 5, "overdue": 0, "tasks": 2, "ontime": None, "month": None, "hours_review": 0, "att": None}
    p = {"kpi": 70, "khoan": 184, "n_total": 6, "overdue": 3, "tasks": 2, "ontime": None, "month": None, "hours_review": 0, "att": None}
    st, why, sc = dash.work_eval(c, p, ctx)
    assert (st, sc) == ("grow", 2) and why[0].startswith("▲ KPI năng suất 80%") and why[1].startswith("▲ Hết việc quá hạn")
    drop = dict(c, kpi=55, overdue=2)                                            # −15 điểm và 2 việc quá hạn mới
    p0 = dict(p, overdue=0)
    assert dash.work_eval(drop, p0, ctx)[0] == "warn"
    st, why, sc = dash.work_eval(drop, p0, dict(ctx, hol_cur=1))                 # tháng này nhiều ngày lễ hơn: không chấm giảm
    assert st != "warn" and sc == -1 and why[0].startswith("• KPI năng suất 55%") and "ngày lễ" in why[0]
    st, why, sc = dash.work_eval(dict(drop, hours_review=10), p0, ctx)            # còn 10 giờ chờ duyệt
    assert why[0].startswith("•") and "chờ duyệt" in why[0] and st != "warn"
    att_c, att_p = {"late": 0, "absent": 0, "leave": 2}, {"late": 0, "absent": 0, "leave": 0}
    st, why, sc = dash.work_eval(dict(drop, att=att_c), dict(p0, att=att_p), ctx)  # nghỉ phép nhiều hơn 2 ngày
    assert why[0].startswith("•") and "nghỉ phép" in why[0]
    assert dash.work_eval(dict(c, n_total=0), p, ctx)[0] == "na"
    assert dash.work_eval(dict(c, khoan=12), p, ctx)[0] == "na"                    # mấy ngày đầu tháng
    st, why, sc = dash.work_eval(dict(c, kpi=70, overdue=3, att={"late": 0, "absent": 1, "leave": 0}), dict(p, overdue=3),
                                 dict(ctx))
    assert "▼ Nghỉ không phép 1 ngày" in why and sc == -1
    st, why, sc = dash.work_eval(dict(c, kpi=70, overdue=3, att={"late": 4, "absent": 0, "leave": 0}),
                                 dict(p, overdue=3, att={"late": 1, "absent": 0, "leave": 0}), ctx)
    assert "▼ Đi muộn 4 lần (cùng kỳ tháng trước 1)" in why
    st, why, sc = dash.work_eval(c, p, dict(ctx, self_share=0.7))                 # phòng không cần duyệt, hơn nửa là việc tự tạo
    assert why[0].startswith("• KPI năng suất 80%") and "tự tạo" in why[0] and sc == 1
    st, why, sc = dash.work_eval(dict(c, tasks=4, ontime=60), dict(p, tasks=5, ontime=90, overdue=0), ctx)
    assert "▼ % đúng hạn 60% (giảm 30 điểm, tháng trước 90%)" in why
    st, why, sc = dash.work_eval(dict(c, month=90), dict(p, month=80, overdue=0), ctx)
    assert "▲ KPI tháng 90% (tăng 10 điểm, tháng trước 80%)" in why
    st, why, sc = dash.work_eval(c, dict(p, n_total=0), ctx)                       # tháng trước chưa dùng Giao việc
    assert why[0].startswith("• Tháng trước chưa có việc")


def test_sale_eval():
    ctx = {"current": True, "days_passed": 11, "time_pct": 35.48, "rev_key": "rev", "grp": "KPI chấm điểm", "lead_auto": True, "att": None}
    r = _row("Sale X", "Team 1", False, 40.4e6, 100e6, 80, 50)
    p = _row("Sale X", "Team 1", False, 100e6, 100e6, 70, 90)
    st, why, sc = dash.sale_eval(r, p, ctx)                    # tháng đang chạy: 50 vs 90 không so KPI tổng hợp
    assert not any("KPI tổng hợp" in w for w in why if w[0] in "▲▼")
    assert (st, sc) == ("grow", 2) and why[0].startswith("▲ Doanh số đạt 40,4% chỉ tiêu khi đã qua 35,5% tháng")
    st, why, sc = dash.sale_eval(dict(r, lead=True), dict(p, lead=True), ctx)     # trưởng nhóm: to-do tự ĐẠT, không so
    assert sc == 1 and st == "stable" and any(w.startswith("• KPI chấm điểm: trưởng nhóm tự ĐẠT to-do từ 22/12/2026") for w in why)
    st, why, sc = dash.sale_eval(dict(r, lead=True), dict(p, lead=True), dict(ctx, lead_auto=False))
    assert sc == 2
    past = dict(ctx, current=False)
    st, why, sc = dash.sale_eval(_row("Sale X", "Team 1", False, 104e6, 100e6, 80, 95), _row("Sale X", "Team 1", False, 1, 1, 80, 82), past)
    assert (st, sc) == ("grow", 2) and "▲ KPI tổng hợp 95% (tăng 13 điểm, tháng trước 82%)" in why
    assert dash.sale_eval(dict(r, coverage=40), p, ctx)[0] == "na"
    assert dash.sale_eval(dict(r, score=None), p, ctx)[0] == "na"
    st, why, sc = dash.sale_eval(_row("Sale X", "Team 1", False, 10e6, 0, 80, 50), p, ctx)
    assert "• Chưa đặt chỉ tiêu doanh số" in why
    st, why, sc = dash.sale_eval(r, p, dict(ctx, att={"cur": {"late": 0, "absent": 1, "leave": 0}, "prev": {"late": 0, "absent": 0}}))
    assert "▼ Nghỉ không phép 1 ngày" in why and sc == 1


def test_dinh_dang():
    assert [dash._money(v) for v in (2.15e9, 120e6, 12.5e6, 850e3, -60e6, 999.6e6, 2e9, 0)] == \
        ["2,15 tỷ", "120 tr", "12,5 tr", "850 k", "−60 tr", "1 tỷ", "2 tỷ", "0 đ"]
    assert (dash._pc(8.2), dash._pc(8.0), dash._pc(35.48), dash._pc(6.4, 0)) == ("8,2%", "8%", "35,5%", "6%")


# ---------------------------------------------------------------------------- tab Con người
def _seed_hcns():
    add_user("nv1", role="hcns", dept="HCNS", display_name="NV Một")
    add_user("nv2", role="hcns", dept="HCNS", display_name="NV Hai")
    rows = [  # (mã, trạng thái, nhận, xong, hạn, giờ)
        ("HC1", "approved", "2026-11-03T08:00", "2026-11-03T17:00", "2026-11-03T23:59", 40),
        ("HC2", "approved", "2026-11-10T08:00", "2026-11-10T17:00", "2026-11-10T23:59", 40),
        ("HC3", "approved", "2026-11-17T08:00", "2026-11-17T17:00", "2026-11-17T23:59", 40),
        ("HC4", "approved", "2026-11-24T08:00", "2026-11-24T17:00", "2026-11-24T23:59", 40),
        ("HC5", "approved", "2026-12-02T08:00", "2026-12-02T17:00", "2026-12-02T23:59", 25),
        ("HC6", "approved", "2026-12-09T08:00", "2026-12-09T17:00", "2026-12-09T23:59", 25),
        ("HC7", "doing", "2026-12-02T08:00", None, "2026-12-05T17:00", 4),          # quá hạn đang mở
        ("HC8", "doing", "2026-12-02T08:00", None, "2026-12-05T17:00", 4),
        ("HC9", "new", None, None, "2026-12-20T17:00", 2),                          # chưa nhận
    ]
    with db.cursor() as con:
        for code, stt, acc, done, due, h in rows:
            con.execute("""INSERT INTO work_items(code,dept,title,assigner,assignee,difficulty,hours,assigned_at,due_at,accepted_at,done_at,
                           approved_at,status,source) VALUES(?,?,?,?,?,1,?,?,?,?,?,?,?,'assign')""",
                        (code, "HCNS", f"Việc {code}", "admin", "nv1", h, (acc or "2026-12-10T08:00"), due, acc, done,
                         done if stt == "approved" else None, stt))
    work._people_cache[1] = None


def test_con_nguoi_nang_suat(admin):
    _seed()
    _seed_hcns()
    d = admin.get("/api/dash/people?ym=2026-12").json()
    assert (d["ym"], d["prev_ym"], d["current"], d["days_passed"], d["days_total"]) == ("2026-12", "2026-11", True, 11, 31)
    assert d["period"] == {"from": "2026-12-01", "to": "2026-12-11", "prev_from": "2026-11-01", "prev_to": "2026-11-30",
                           "att_prev_to": "2026-11-11"}
    assert d["can"] == {"sales": True, "attendance": True} and d["rules"] == dash.RULES_PEOPLE
    assert [x["code"] for x in d["depts"]] == ["SALE", "KT", "MKT", "HCNS"]     # thứ tự phòng cố định; phòng không có người thì không hiện
    h = d["depts"][3]
    p = {x["key"]: x for x in h["people"]}
    cur = {r["username"]: r for r in work.kpi_rows("HCNS", date(2026, 12, 1), date(2026, 12, 11))}
    prev = {r["username"]: r for r in work.kpi_rows("HCNS", date(2026, 11, 1), date(2026, 11, 30))}
    assert p["nv1"]["kpi"] == cur["nv1"]["kpi_pct"] == 65.8 and p["nv1"]["kpi_p"] == prev["nv1"]["kpi_pct"] == 87.0
    assert (p["nv1"]["overdue"], p["nv1"]["overdue_p"], p["nv1"]["n_total"]) == (2, 0, 5)
    assert p["nv1"]["status"] == "warn" and p["nv1"]["why"][0].startswith("▼ KPI năng suất 65,8% (giảm 21,2 điểm, tháng trước 87%)")
    assert p["nv2"]["status"] == "na" and h["avg"] == 65.8 and h["avg_p"] == 87.0     # người chưa có việc không vào trung bình
    assert h["counts"] == {"grow": 0, "stable": 0, "warn": 1, "na": 1} and h["approver"] is False and h["goals"] is False
    assert d["summary"]["warn"] >= 1 and d["summary"]["overdue"] == 2 and d["summary"]["prod_avg"] == 65.8
    assert d["conclusions"][0]["level"] == "bad" and "NV Một" in d["conclusions"][0]["text"]
    s = d["depts"][0]
    assert [t["team"] for t in s["teams"]] == ["Team 2", "Team 1"] and [x["key"] for x in s["people"]] == ["Sale C", "Sale B", "Sale A"]
    a = next(x for x in s["people"] if x["key"] == "Sale A")
    assert (a["status"], a["rev_pct"], a["rev_pct_p"], a["grp"], a["grp_p"]) == ("grow", 50.0, 83.3, 80, 70)
    b = next(x for x in s["people"] if x["key"] == "Sale B")
    assert any(w.startswith("• KPI chấm điểm: trưởng nhóm tự ĐẠT") for w in b["why"])
    assert s["avg"] == pytest.approx((70 + 75 + 50) / 3, abs=0.05) and s["avg_p"] == pytest.approx((88 + 76 + 92) / 3, abs=0.05)
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2026-12-08','Lễ giả định')")
    d = admin.get("/api/dash/people?ym=2026-12&_=1").json()
    nv1 = next(x for x in d["depts"][3]["people"] if x["key"] == "nv1")
    assert nv1["status"] == "stable" and nv1["why"][0].startswith("• KPI năng suất") and "ngày lễ" in nv1["why"][0]
    assert d["holidays"] == {"cur": 1, "prev": 0}
    assert any("ngày lễ" in c["text"] for c in d["conclusions"])


def test_thang_da_qua(admin):
    _seed()
    _seed_hcns()
    d = admin.get("/api/dash/people?ym=2026-11").json()
    assert (d["current"], d["days_passed"], d["prev_ym"]) == (False, 30, "2026-10")
    assert d["period"]["att_prev_to"] == "2026-10-31"
    kd = next(c for c in d["conclusions"] if c["text"].startswith("Kinh doanh:"))
    assert "tháng trước chưa có số" in kd["text"] and "gần bằng" not in kd["text"]   # tháng 10 chưa có KPI tổng hợp
    assert CALLS.count("2026-11") == 1 and "2026-10" in CALLS
    admin.get("/api/dash/business?from=2026-11-01&to=2026-11-30")      # cùng tháng: dùng lại KPI tổng hợp đã tính (_MEMO)
    assert CALLS.count("2026-11") == 1
    live.emit("kpi")                                                    # đổi chỉ tiêu / kế hoạch KPI → tính lại
    assert dash._MEMO == {}
    admin.get("/api/dash/people?ym=2026-11&_=2")
    assert dash._MEMO
    live.emit("debts")                                                  # đổi hạn nợ → KPI Công nợ đổi → tính lại
    assert dash._MEMO == {}


def test_chi_tiet_nguoi(admin):
    _seed()
    _seed_hcns()
    d = admin.get("/api/dash/person?ym=2026-12&kind=work&who=nv1").json()
    assert (d["kind"], d["dept"], d["name"], d["status"]) == ("work", "HCNS", "NV Một", "warn")
    assert [x["ym"] for x in d["series"]] == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
    assert d["series"][-1]["kpi"] == 65.8 and d["series"][-2]["kpi"] == 87.0
    assert (d["series"][0]["kpi"], d["series"][0]["rank"], d["series"][0]["n_total"]) == (None, None, 0)   # tháng chưa có việc: không vẽ 0%
    assert all(x["month"] is None for x in d["series"])                         # phòng chưa đặt chỉ tiêu tuần
    assert [x["code"] for x in d["over"]] == ["HC7", "HC8"] and [x["code"] for x in d["unacc"]] == ["HC9"]
    assert d["cur"]["kpi"] == 65.8 and d["prev"]["kpi"] == 87.0 and d["cur"]["overdue"] == 2 and d["cur"]["not_accepted"] == 1
    assert d["links"]["work"] == {"dept": "HCNS", "from": "2026-12-01", "to": "2026-12-11"}
    lst = admin.get("/api/dash/people?ym=2026-12").json()
    row = next(x for x in lst["depts"][3]["people"] if x["key"] == "nv1")
    assert (row["status"], row["why"]) == (d["status"], d["why"])                 # cửa sổ chi tiết cùng câu trả lời với danh sách
    s = admin.get("/api/dash/person?ym=2026-12&kind=sale&who=Sale A").json()
    rev = next(i for i in s["items"] if i["k"] == "rev")
    assert (rev["pct"], rev["pct_p"], rev["unit"]) == (50.0, 83.3, "đ") and s["status"] == "grow"
    assert {g["name"]: (g["v"], g["v_p"]) for g in s["groups"]}["KPI chấm điểm"] == (80, 70)


def test_sep_khong_trang_kpi(client):
    _seed()
    _role("sep2", ["overview"], ["task_all"])
    add_user("sep.b", role="sep2", dept="BGD", display_name="Sếp B")
    login(client, "sep.b")
    d = client.get("/api/dash/people").json()
    assert d["can"] == {"sales": False, "attendance": False}
    assert all(x["code"] != "SALE" for x in d["depts"]) and d["summary"]["late"] is None
    assert CALLS == []
    assert client.get("/api/dash/person?kind=sale&who=Sale A").status_code == 403


def test_bo_nho_dem(admin):
    _seed()
    r1 = admin.get(f"/api/dash/business?{KY}")
    r2 = admin.get(f"/api/dash/business?{KY}")
    assert r1.status_code == r2.status_code == 200 and r2.headers.get("X-Cache") == "hit"


def test_ai_view():
    for k in ("tong_quan_kinh_doanh", "tong_quan_con_nguoi", "tong_quan_con_nguoi_ca_nhan"):
        assert k in ai_view.VIEWS and ai_view.VIEWS[k][0].startswith("/api/dash/") and k not in ai_view.INTERNAL
    assert ai_view.VIEWS["tong_quan_con_nguoi_ca_nhan"][2] == ["ym", "kind", "who"]
    assert "Phát triển" in ai_view.SO_TAY and "tong_quan_con_nguoi" in ai_view.SO_TAY


def test_kpi_thang_va_cho_duyet(admin):
    """Phòng có chỉ tiêu tuần: KPI tháng (wkgoal.month, gọi bằng chính người xem) hai tháng; việc chờ duyệt quá 3 ngày vào kết luận."""
    _seed()
    _seed_hcns()
    with db.cursor() as con:
        for ym, v in (("2026-12", 10), ("2026-11", 5), ("2026-10", 8)):
            gid = con.execute("""INSERT INTO kpi_goals(dept,ym,username,pos,name,target,unit,weight,kind,mode)
                                 VALUES('HCNS',?,'nv1',0,'Hồ sơ xử lý',10,'hồ sơ',100,'kpi','manual')""", (ym,)).lastrowid
            con.execute("INSERT INTO kpi_vals(goal_id,week,value) VALUES(?,1,?)", (gid, v))
        con.execute("""INSERT INTO work_items(code,dept,title,assigner,assignee,difficulty,hours,assigned_at,due_at,accepted_at,done_at,status,source)
                       VALUES('HC10','HCNS','Việc chờ duyệt','admin','nv2',1,2,'2026-12-03T08:00','2026-12-06T17:00','2026-12-03T08:00',
                       '2026-12-05T10:00','review','assign')""")
    d = admin.get("/api/dash/people?ym=2026-12").json()
    h = next(b for b in d["depts"] if b["code"] == "HCNS")
    nv1 = next(x for x in h["people"] if x["key"] == "nv1")
    assert h["goals"] is True and (nv1["month"], nv1["month_p"], nv1["goal_rank"]) == (82.9, 68.5, "Đạt")   # 50% chỉ tiêu + 50% năng suất
    assert "▲ KPI tháng 82,9% (tăng 14,4 điểm, tháng trước 68,5%)" in nv1["why"] and nv1["status"] == "stable"
    assert h["month_avg"] == 82.9 and (h["review"], h["review_old"]) == (1, 1)
    assert any(c["text"] == "1 việc chờ duyệt quá 3 ngày (Hành chính – Nhân sự 1)" and c["href"] == "#work" for c in d["conclusions"])
    w = admin.get("/api/dash/person?ym=2026-12&kind=work&who=nv1").json()
    assert (w["goals"]["month"], w["goals"]["month_p"], w["goals"]["items"][0]["pct"]) == (82.9, 68.5, 100.0)
    assert (w["status"], w["why"]) == (nv1["status"], nv1["why"])
    s = {x["ym"]: x for x in w["series"]}                                        # đường KPI tháng trên biểu đồ 6 tháng
    assert (s["2026-12"]["month"], s["2026-11"]["month"]) == (82.9, 68.5)
    assert (s["2026-10"]["kpi"], s["2026-10"]["month"]) == (None, 40.0)         # tháng 10: chưa có việc, chỉ tiêu tuần 8/10 → 80% × 50%
    assert s["2026-09"]["month"] is None


@pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
def test_tab_hash_node(tmp_path):
    """Giao diện (chạy đúng đoạn mã trong index.html bằng Node): đọc ?tab=nguoi, đổi tab bằng history.replaceState (không gán
    location.hash nên không sinh hashchange / vẽ lại cả khung), người không phải BGĐ / quản trị quay về tab Kinh doanh."""
    src = HTML.read_text(encoding="utf-8")
    mark = "// ---- Tổng quan: 2 tab con"
    if mark not in src or "function ovTabBar(" not in src:
        pytest.skip("Giao diện chưa có 2 tab con")
    a = src.index(mark)
    code = src[a:src.index("function ovTabBar(", a)]
    js = """let H='#overview?tab=nguoi',sets=0,reps=[],loads=0,ADMIN=true,PERMS=[];const R={};
globalThis.location={get hash(){return H},set hash(v){sets++;H=v}};
globalThis.history={replaceState:(a,b,u)=>{reps.push(u);H=u}};
const state={page:'overview',user:{scope:'all'}};
const isAdmin=()=>ADMIN,can=p=>ADMIN||PERMS.includes(p),loadPage=()=>{loads++};
""" + code + """
R.boss=ovParse().tab;
ovTab('kd');R.kd_hash=H;R.reps=reps.slice();R.loads=loads;
ovTab('nguoi');R.ng_hash=H;R.loads2=loads;ovTab('nguoi');R.same=loads;
state.ov=null;ADMIN=false;H='#overview?tab=nguoi';R.sale=ovParse().tab;
state.ov=null;PERMS=['task_all'];H='#overview?tab=nguoi';R.task_all=ovParse().tab;
R.sets=sets;console.log(JSON.stringify(R));"""
    f = tmp_path / "ov.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    got = json.loads(r.stdout)
    assert (got["boss"], got["kd_hash"], got["reps"], got["loads"]) == ("nguoi", "#overview", ["#overview"], 1)
    assert (got["ng_hash"], got["loads2"], got["same"]) == ("#overview?tab=nguoi", 2, 2)
    assert (got["sale"], got["task_all"], got["sets"]) == ("kd", "nguoi", 0)
