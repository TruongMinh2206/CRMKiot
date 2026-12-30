"""Tab Công nợ gọn — phần máy chủ (Đợt 1). Tên giả, hôm nay cố định 23/12/2026, hạn nợ chung 30 ngày.

- /api/debts: nợ chia theo số ngày quá hạn (ok / o30 / o90 / o90p cộng = nợ; quá hạn khớp /debts/ratio tháng này), sắp đến hạn 7 ngày
  (ranh giới late 0 / 1 / −7 / −8), hạn riêng, nợ trước dữ liệu CRM, khách trả trước (prepaid_rows, theo phạm vi, không SĐT), một khách (cid).
- /api/debts/ratio?full=1: giữ sale đã hết nợ, số khách quá hạn, số tháng trước, nhãn xấu đi / tốt lên / giữ mức / chưa so, team_order;
  không full thì y như cũ. /api/debts/ratio/customers?all=1 theo phạm vi. /api/debts/remind?lite=1 không chạy plan().
- Dòng tiền tháng cộng khớp: Σ⁺nợ đầu + mua − trả hàng − đã thu + khách trả dư = Σ⁺còn nợ; Σ⁺nợ đầu = nợ cuối tháng trước.
"""
from datetime import date

import pytest

from app import dash, db, debt_remind, reports

from conftest import add_user, login

CUR, PREV = "2026-12", "2026-11"
LIST = ("ok", "o30", "o90", "o90p")


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 23)
    monkeypatch.setattr(reports, "date", D)


def _seed():
    """Khách (id · sale · nợ hiện tại) và hoá đơn — xem chú thích từng dòng; cuối tháng 11 tính tới 30/11, tháng này tới 23/12."""
    custs = ((1, "Sale A", 7e6), (2, "Sale A", 8e6), (11, "Sale A", 6e6), (6, "Sale A", -3e6),
             (3, "Sale B", 1e6), (12, "Sale B", -1e6),
             (4, "Sale C", 9e6), (5, "Sale C", 2e6), (7, "Sale C", -1e6),
             (9, "Sale D", 0), (8, None, 1.5e6), (10, "Sale K", 1e6), (13, "Sale E", 3e6))
    with db.cursor() as con:
        for cid, sale, debt in custs:
            con.execute("INSERT INTO customers(id,code,name,contact_number,is_active,sale_name,debt) VALUES(?,?,?,?,1,?,?)",
                        (cid, f"KH{cid:03d}", f"Khách {cid}", "0000000000", sale, debt))
        con.execute("DELETE FROM teams")                                   # bỏ team mặc định lúc tạo DB: chỉ còn team giả của bài
        con.execute("""INSERT INTO teams(sale,team,position) VALUES('Sale A','Team 1',1),('Sale B','Team 1',1),('Sale C','Team 2',0),
                       ('Sale D','Team 2',0),('Sale K','Kế toán',2)""")
        con.execute("INSERT INTO debt_terms(customer_id,days) VALUES(2,60)")                 # hạn riêng 60 ngày
        for iid, cid, d, total in (
                (11, 1, "2026-12-10", 3e6),      # late −17: trong hạn
                (12, 1, "2026-11-23", 2e6),      # late 0: đến hạn hôm nay — trong hạn, sắp đến hạn
                (13, 1, "2026-11-22", 2e6),      # late 1: quá hạn
                (21, 2, "2026-09-01", 3e6),      # hạn 60: late 53 (31–90); 5 tr còn lại có từ trước dữ liệu CRM
                (111, 11, "2026-11-01", 6e6),    # late 22 (cuối tháng 11 còn trong hạn)
                (31, 3, "2026-12-01", 1e6),      # late −8: không tính sắp đến hạn
                (32, 3, "2026-10-01", 10e6),     # cuối tháng 11 quá hạn 30 ngày, tháng 12 trả 10 tr
                (121, 12, "2026-11-20", 2e6),    # khách trả dư: tháng 12 trả 3 tr
                (41, 4, "2026-08-01", 9e6),      # trên 90 ngày
                (51, 5, "2026-11-30", 2e6),      # late −7: sắp đến hạn
                (91, 9, "2026-10-15", 6e6),      # Sale D: cuối tháng 11 quá hạn, tháng 12 trả hết
                (81, 8, "2026-10-01", 1.5e6),    # chưa gán sale
                (101, 10, "2026-12-20", 1e6),    # team Kế toán (không chấm)
                (131, 13, "2026-12-15", 3e6)):   # Sale E chưa xếp team
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,?,?,1,?)",
                        (iid, f"HD{iid}", cid, f"{d} 10:00:00", total))
        con.execute("INSERT INTO returns(id,code,customer_id,return_date,status,total) VALUES(1,'TH1',4,'2026-12-08 10:00:00',1,1000000)")
        for fid, cid, d, amt in ((1, 3, "2026-12-05", 10e6), (2, 12, "2026-12-10", 3e6), (3, 9, "2026-12-05", 6e6),
                                 (4, 6, "2026-12-02", 3e6), (5, 999, "2026-08-06", 0)):   # phiếu tháng 8: có đủ tháng để so
            con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(?,?,?,?,?,0)",
                        (fid, f"TT{fid}", f"{d} 10:00:00", amt, cid))


def _over(x):
    return x["o30"] + x["o90"] + x["o90p"]


def test_no_chia_theo_so_ngay_qua_han(admin):
    _seed()
    d = admin.get(f"/api/debts?ym={CUR}").json()
    R = {r["id"]: r for r in d["rows"]}
    for r in d["rows"]:
        if r["debt"] > 0.5:
            assert abs(sum(r[k] for k in LIST) - r["debt"]) < 0.5, r["id"]
            assert abs(_over(r) - r["overdue"]) < 0.5, r["id"]
        else:
            assert sum(r[k] for k in LIST) == 0 and r["due_soon"] == 0 and r["next_due"] is None
    c1 = R[1]
    assert (c1["ok"], c1["o30"], c1["o90"], c1["o90p"]) == (5e6, 2e6, 0, 0)          # late 0 còn trong hạn, late 1 đã quá hạn
    assert (c1["due_soon"], c1["next_due"]) == (2e6, "2026-12-23")                    # late 0 = đến hạn hôm nay
    assert (R[3]["due_soon"], R[3]["next_due"]) == (0, "2026-12-31")                  # late −8: chưa tính
    assert (R[5]["due_soon"], R[5]["next_due"]) == (2e6, "2026-12-30")                # late −7: tính
    c2 = R[2]                                                                         # hạn riêng 60 ngày + nợ trước dữ liệu CRM
    assert c2["term"] == 60 and c2["term_custom"] and c2["older"] and c2["older_amt"] == 5e6
    assert (c2["ok"], c2["o30"], c2["o90"], c2["o90p"], c2["next_due"], c2["due_soon"]) == (0, 0, 3e6, 5e6, None, 0)
    assert (R[4]["o90p"], R[4]["older_amt"], R[8]["o90"]) == (9e6, 0, 1.5e6)
    assert d["overdue"] == sum(_over(r) for r in d["rows"]) == 26.5e6
    ratio = admin.get(f"/api/debts/ratio?ym={CUR}").json()
    assert _over(ratio["total"]) == d["overdue"] and ratio["total"]["debt"] == d["total"]       # cùng một cách chia
    assert set(d["buckets"]) == {"b0", "b1", "b2", "b3"} and all(k in c1 for k in ("b0", "b1", "b2", "b3"))   # tuổi theo ngày HĐ vẫn còn (Excel / Sheet)


def test_khach_tra_truoc_theo_pham_vi(client):
    _seed()
    a = login(client, "admin", "admin-test").get(f"/api/debts?ym={CUR}").json()
    assert [(r["id"], r["debt"], r["last_pay"]) for r in a["prepaid_rows"]] == [(6, -3e6, "2026-12-02"), (7, -1e6, None),
                                                                                  (12, -1e6, "2026-12-10")]
    assert -sum(r["debt"] for r in a["prepaid_rows"]) == a["prepaid"]["v"] and len(a["prepaid_rows"]) == a["prepaid"]["n"]
    assert all(set(r) == {"id", "code", "name", "sale", "debt", "last_pay"} for r in a["prepaid_rows"])     # không có SĐT
    add_user("sale.av", role="sale", dept="SALE", sale_name="Sale A")
    s = login(client, "sale.av").get(f"/api/debts?ym={CUR}").json()
    assert [r["id"] for r in s["prepaid_rows"]] == [6] and s["prepaid"]["n"] == 1
    assert "contact_number" not in s["prepaid_rows"][0]


def test_mot_khach_bang_dong_ca_cong_ty(admin):
    _seed()
    for ym in (CUR, PREV):
        full = reports.debt_aging(None, ym)
        for r in full["rows"]:
            one = reports.debt_aging(None, ym, cid=r["id"])
            assert one["rows"] == [r], (ym, r["id"])
        assert reports.debt_aging(None, ym, cid=6)["prepaid_rows"] == [x for x in full["prepaid_rows"] if x["id"] == 6]
        assert reports.debt_aging(None, ym, cid=999)["rows"] == []
    old = {r["id"]: r for r in reports.debt_aging(None, CUR)["rows"]}
    for cid in (1, 2, 4, 9):
        dd = admin.get(f"/api/debts/customer/{cid}?ym={CUR}").json()
        o = old[cid]
        assert (dd["overdue"], dd["overdue_days"], dd["due_date"], dd["term"], dd["term_custom"], dd["limit"]) == \
            (o["overdue"], o["overdue_days"], o["due_date"], o["term"], o["term_custom"], o["limit"])
        assert dd["open_invoices"] == o["open_invoices"] and all(dd[k] == o[k] for k in LIST)
    assert admin.get(f"/api/debts/customer/2?ym={CUR}").json()["o90p"] == 5e6


def test_ty_le_full_nhan_va_team(admin):
    _seed()
    d = admin.get(f"/api/debts/ratio?ym={CUR}&full=1").json()
    R = {r["sale"]: r for r in d["rows"]}
    assert "Sale D" in R and R["Sale D"]["debt"] == 0 and R["Sale D"]["prev_debt"] == 6e6          # tháng trước còn nợ, nay hết nợ
    assert abs(sum(t["prev_debt"] for t in d["teams"]) - d["prev_total"]["debt"]) < 0.5
    a = R["Sale A"]
    assert (a["over_n"], a["prev_over_n"], a["prev_ok"], a["prev_o30"], a["prev_o90"], a["prev_o90p"]) == (3, 1, 10e6, 3e6, 0, 5e6)
    assert a["kind"] == "team" and a["status"] == "bad" and a["why"][0].startswith("▼ Nợ quá hạn tăng 100%")
    assert (R["Sale B"]["status"], R["Sale B"]["over_n"], R["Sale B"]["prev_over_n"]) == ("good", 0, 1)
    assert R["Sale C"]["status"] == "flat" and R["Sale D"]["status"] == "good"
    assert (R["Sale E"]["kind"], R["Sale E"]["status"], R["Sale E"]["why"]) == ("none", "flat", ["Không có nợ quá hạn"])
    assert (R["Sale K"]["kind"], R["Sale K"]["status"]) == ("skip", None)                          # team Kế toán: không chấm
    assert (R["(Chưa gán)"]["kind"], R["(Chưa gán)"]["status"]) == ("rest", None)
    T = {t["key"]: t for t in d["teams"]}
    assert [t["key"] for t in d["teams"]] == ["t:Team 2", "t:Team 1", "none", "s:Kế toán", "rest"]
    assert d["team_order"] == ["Team 2", "Team 1", "Kế toán"]
    assert (T["t:Team 1"]["status"], T["t:Team 1"]["over_n"], T["t:Team 1"]["prev_over_n"]) == ("flat", 3, 2)   # 16 tr so 18 tr
    assert (T["t:Team 2"]["status"], T["t:Team 2"]["kind"], T["s:Kế toán"]["status"]) == ("good", "team", None)
    assert T["rest"]["team"] == "" and T["none"]["team"] == ""
    assert (d["total"]["over_n"], d["prev_total"]["over_n"]) == (5, 5)
    assert d["total_status"] == "flat"                                       # cả công ty giảm 9 tr: dưới ngưỡng 10 tr
    assert reports.debt_ratio(None, CUR, full=True, least_total=5e6)["total_status"] == "good"


def test_ty_le_khong_full_y_nhu_cu(admin):
    _seed()
    d = admin.get(f"/api/debts?ym={CUR}").json()
    old = admin.get(f"/api/debts/ratio?ym={CUR}").json()
    assert set(old) == {"ym", "prev", "is_current", "months", "term", "rows", "teams", "series", "total", "prev_total"}
    assert all(set(r) == {"sale", "team", "revenue", "debt", "ok", "o30", "o90", "o90p", "owing", "ratio", "prev_debt",
                          "prev_revenue", "prev_ratio"} for r in old["rows"])
    assert all(set(t) == {"team", "revenue", "prev_revenue", "prev_debt", "debt", "ok", "o30", "o90", "o90p", "owing", "ratio",
                          "prev_ratio"} for t in old["teams"])
    assert all(set(s) == {"ym", "revenue", "debt", "ok", "o30", "o90", "o90p", "owing", "ratio"} for s in old["series"])
    assert "Sale D" not in {r["sale"] for r in old["rows"]}
    full = {r["sale"]: r for r in admin.get(f"/api/debts/ratio?ym={CUR}&full=1").json()["rows"]}
    for r in old["rows"]:
        assert all(full[r["sale"]][k] == v for k, v in r.items())                # số cũ giữ nguyên trong full
    assert d["total"] == old["total"]["debt"]


def test_chua_co_thang_truoc_la_na(admin):
    _seed()
    with db.cursor() as con:
        con.execute("DELETE FROM cashflow WHERE id=5")                       # phiếu thu sớm nhất là tháng 12: chỉ xem được tháng này
    d = reports.debt_ratio(None, CUR, full=True)
    assert d["prev"] is None and d["prev_total"] is None and d["total_status"] == "na"
    assert {r["status"] for r in d["rows"] if r["kind"] in ("team", "none")} == {"na"}
    assert {t["status"] for t in d["teams"] if t["kind"] in ("team", "none")} == {"na"}


def test_debt_trend_nguong():
    T = reports.DEBT_TREND
    assert (T["rel"], T["least_sale"], T["least_co"]) == (dash.TH["rel"], dash.TH["over_team"], dash.TH["over_co"])
    L = T["least_sale"]
    z = dict.fromkeys(LIST, 0)
    assert reports.debt_trend(z, None, L)[0] == "na"
    assert reports.debt_trend(dict(z, o30=110e6), dict(z, o30=100e6), L)[0] == "bad"              # +10%, +10 tr
    assert reports.debt_trend(dict(z, o30=104e6), dict(z, o30=100e6), L)[0] == "flat"             # +4%: dưới 5%
    assert reports.debt_trend(dict(z, o30=14e6), dict(z, o30=10e6), L)[0] == "flat"               # +40% nhưng chỉ 4 tr
    assert reports.debt_trend(dict(z, o30=6e6), z, L)[0] == "bad"                                 # tháng trước chưa có
    assert reports.debt_trend(dict(z, o30=50e6), dict(z, o30=60e6), L)[0] == "good"
    st, why = reports.debt_trend(dict(z, o30=30e6, o90p=30e6), dict(z, o30=60e6, o90p=20e6), L)  # tổng giảm, trên 90 ngày tăng
    assert st == "bad" and why[0].startswith("▼ Nợ quá hạn trên 90 ngày tăng 50%") and why[1].startswith("• Nợ quá hạn giảm")
    assert reports.debt_trend(dict(z, ok=9e6), dict(z, ok=1e6), L) == ("flat", ["Không có nợ quá hạn"])
    # cuối tháng trước dưới ngưỡng (30 k): không ghi % (sẽ ra "tăng 23583%"), ghi số tiền tăng thêm
    st, why = reports.debt_trend(dict(z, o30=7.105e6), dict(z, o30=30e3), L)
    assert st == "bad" and why == ["▼ Nợ quá hạn tăng thêm 7,1 tr (7,1 tr, cuối tháng trước 30 k)"]
    st, why = reports.debt_trend(dict(z, o90p=6.5e6), dict(z, o90p=1e3), L)
    assert st == "bad" and "%" not in " ".join(why) and why[0].startswith("▼ Nợ quá hạn tăng thêm")


def test_tien_gon_lam_tron_nua_len():
    """_vnd (câu lý do nhãn) làm tròn số đúng giữa hai mức LÊN như cnvK của trang (Python format làm tròn về số chẵn: 12,25 → 12,2)."""
    V = reports._vnd
    assert [V(12.25e6), V(100.5e6), V(2.125e9), V(2500), V(1500), V(0.5)] == ["12,3 tr", "101 tr", "2,13 tỷ", "3 k", "2 k", "1 đ"]
    assert [V(12345678900), V(4.63e9), V(424e6), V(87.8e6), V(850e3), V(-3e6), V(0), V(-0.2)] == \
        ["12,35 tỷ", "4,63 tỷ", "424 tr", "87,8 tr", "850 k", "−3 tr", "0 đ", "0 đ"]


def test_tung_khach_all_theo_pham_vi(client):
    _seed()
    admin = login(client, "admin", "admin-test")
    rows = admin.get(f"/api/debts/ratio/customers?all=1&ym={CUR}").json()["rows"]
    deb = {r["id"]: r for r in admin.get(f"/api/debts?ym={CUR}").json()["rows"]}
    assert {r["id"] for r in rows} == {1, 2, 11, 3, 4, 5, 8, 10, 13}                 # khách còn nợ hoặc có doanh số cuối tháng 12
    assert all(abs(_over(r) - deb[r["id"]]["overdue"]) < 0.5 for r in rows)          # tháng này = /debts
    prev = {r["id"]: r for r in admin.get(f"/api/debts/ratio/customers?all=1&ym={PREV}").json()["rows"]}
    assert (prev[3]["o30"], prev[9]["o30"], prev[4]["o90p"]) == (10e6, 6e6, 10e6)    # số cuối tháng 11
    assert admin.get(f"/api/debts/ratio/customers?ym={CUR}").status_code == 400      # thiếu cả sale lẫn all
    add_user("sale.bv", role="sale", dept="SALE", sale_name="Sale B")
    s = login(client, "sale.bv")
    assert {r["id"] for r in s.get(f"/api/debts/ratio/customers?all=1&ym={PREV}").json()["rows"]} == {3, 12}
    sr = s.get(f"/api/debts/ratio?ym={CUR}&full=1").json()
    assert {r["sale"] for r in sr["rows"]} == {"Sale B"}
    assert sr["team_order"] == ["Team 1"]                                            # không lộ tên team khác
    add_user("lead.av", role="lead", dept="SALE", sale_name="Sale A")
    ld = login(client, "lead.av")
    assert {r["sale"] for r in ld.get(f"/api/debts/ratio/customers?all=1&ym={CUR}").json()["rows"]} == {"Sale A", "Sale B"}
    lr = ld.get(f"/api/debts/ratio?ym={CUR}&full=1").json()
    assert {r["sale"] for r in lr["rows"]} == {"Sale A", "Sale B"} and [t["key"] for t in lr["teams"]] == ["t:Team 1"]
    assert lr["team_order"] == ["Team 1"]
    assert lr["total_status"] == "flat"                                              # team: 16 tr so 18 tr, ngưỡng 5 tr


def test_nhac_no_lite_khong_tinh_ke_hoach(client, monkeypatch):
    _seed()

    def boom(*a, **k):
        raise AssertionError("lite=1 không được chạy plan()")
    monkeypatch.setattr(debt_remind, "plan", boom)
    last = {"created": 3, "closed": 1, "moved": 0, "skipped": None, "at": "2026-12-23T08:00:00", "auto": True, "no_owner": 2}
    monkeypatch.setattr(debt_remind, "_last", last)
    admin = login(client, "admin", "admin-test")
    r = admin.get("/api/debts/remind?lite=1").json()
    assert set(r) == {"on", "from", "started", "can_edit", "last"} and r["can_edit"] is True and r["last"] == last
    add_user("sale.cv", role="sale", dept="SALE", sale_name="Sale C")
    r = login(client, "sale.cv").get("/api/debts/remind?lite=1").json()
    assert set(r) == {"on", "from", "started", "can_edit", "last"} and r["can_edit"] is False
    assert r["last"] == {"at": "2026-12-23T08:00:00"}                                # số toàn công ty chỉ cho quản lý dữ liệu
    with pytest.raises(AssertionError):                                              # không lite (quản lý) thì vẫn tính đủ
        login(client, "admin", "admin-test").get("/api/debts/remind?_=2")


def test_dong_tien_thang_cong_khop(admin):
    _seed()
    for ym in (CUR, PREV):
        d = admin.get(f"/api/debts?ym={ym}").json()
        rows = d["rows"]
        A = sum(max(r["opening"], 0) for r in rows)
        X = sum(max(-r["closing"], 0) - max(-r["opening"], 0) for r in rows)
        M = d["month"]
        assert abs(A + M["bought"] - M["returned"] - M["paid"] + X - sum(max(r["closing"], 0) for r in rows)) < 0.5
        ratio = admin.get(f"/api/debts/ratio?ym={ym}&full=1").json()
        assert abs(A - ratio["prev_total"]["debt"]) < 0.5, ym                        # nợ đầu tháng = cuối tháng trước
        assert abs(sum(max(r["closing"], 0) for r in rows) - ratio["total"]["debt"]) < 0.5, ym
    d = admin.get(f"/api/debts?ym={CUR}").json()
    assert (d["month"]["bought"], d["month"]["returned"], d["month"]["paid"]) == (8e6, 1e6, 19e6)
    assert sum(max(-r["closing"], 0) - max(-r["opening"], 0) for r in d["rows"]) == 1e6     # khách 12 trả dư 1 tr


def test_tro_ly_doc_bang_team_sale(admin):
    """crm_view: ty_le_no_doanh_so luôn gọi full=1, ty_le_no_doanh_so_khach luôn all=1 (tham số cố định trong đường dẫn, trợ lý không đổi được)."""
    from app import ai_view
    from app.main_auth import COOKIE
    _seed()
    ck = admin.cookies.get(COOKIE)
    r = ai_view.run(ck, page="ty_le_no_doanh_so", params={"ym": CUR, "full": "0"})
    assert r["total_status"] == "flat" and r["team_order"] == ["Team 2", "Team 1", "Kế toán"]
    k = ai_view.run(ck, page="ty_le_no_doanh_so_khach", params={"ym": CUR})
    assert "error" not in k and {x["id"] for x in k["rows"]} >= {1, 2, 4}
    c = ai_view.run(ck, page="cong_no", params={"ym": CUR}, find="Khách 6")
    assert [x["id"] for x in c["prepaid_rows"]] == [6]
    assert "Nợ xấu đi" in ai_view.SO_TAY and "TRÊN 90 NGÀY" in ai_view.SO_TAY and "Sắp đến hạn" in ai_view.SO_TAY
