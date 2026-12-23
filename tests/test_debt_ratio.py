"""Công nợ: tỉ lệ công nợ / doanh số theo sale, team và theo tháng (nợ cuối tháng tính lùi từ nợ hiện tại),
nợ chia trong hạn / quá hạn theo hoá đơn còn nợ tại cuối tháng, xem từng khách của một sale. Tên giả."""
from datetime import date

import pytest

from app import db, reports

from conftest import add_user, login

CUR, PREV, OLD = "2026-12", "2026-11", "2026-08"


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 23)
    monkeypatch.setattr(reports, "date", D)


def _seed():
    with db.cursor() as con:
        for cid, sale, debt in ((1, "Sale A", 8e6), (2, "Sale B", 0), (3, "Sale C", 3e6), (4, "Sale A", -2e6)):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,debt) VALUES(?,?,?,1,?,?)",
                        (cid, f"KH{cid}", f"Khách {cid}", sale, debt))
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale A','Team 1'),('Sale B','Team 1')")
        for iid, cid, ym, total in ((1, 1, PREV, 10e6), (2, 1, CUR, 4e6), (3, 2, CUR, 6e6), (4, 1, CUR, 9e6)):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,?,?,?,?)",
                        (iid, f"HD{iid}", cid, f"{ym}-05 10:00:00", 1 if iid != 4 else 2, total))      # HD4 đã huỷ: không tính
        for fid, cid, ym, amt in ((1, 1, CUR, 6e6), (2, 2, CUR, 6e6), (3, 999, OLD, 0)):
            con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(?,?,?,?,?,0)",
                        (fid, f"TT{fid}", f"{ym}-06 10:00:00", amt, cid))


def test_ty_le_no_tren_doanh_so(admin):
    _seed()
    d = admin.get(f"/api/debts/ratio?ym={CUR}").json()
    rows = {r["sale"]: r for r in d["rows"]}
    a = rows["Sale A"]
    assert (a["revenue"], a["debt"], a["ratio"], a["prev_ratio"]) == (4e6, 8e6, 2.0, 1.0)     # tháng trước nợ 10tr / DS 10tr
    assert rows["Sale B"]["ratio"] == 0 and rows["Sale B"]["prev_ratio"] is None              # mua trả ngay; tháng trước không mua
    assert rows["Sale C"]["ratio"] is None and rows["Sale C"]["debt"] == 3e6                  # có nợ, không có doanh số
    t = {x["team"]: x for x in d["teams"]}
    assert (t["Team 1"]["revenue"], t["Team 1"]["debt"], t["Team 1"]["ratio"], t["Team 1"]["prev_ratio"]) == (10e6, 8e6, 0.8, 1.0)
    T = d["total"]
    assert (T["revenue"], T["debt"], T["ratio"], T["owing"]) == (10e6, 11e6, 1.1, 2)          # khách trả trước không trừ vào nợ
    assert d["prev_total"]["debt"] == 13e6 and d["prev_total"]["ratio"] == 1.3
    assert [s["ym"] for s in d["series"]][-2:] == [PREV, CUR] and d["months"][0] == CUR


def test_no_chia_trong_han_qua_han(admin):
    """Hạn nợ chung 30 ngày. Cuối tháng 12 (tính tới 23/12): 4tr ở HĐ 05/12 còn trong hạn, 4tr ở HĐ 05/11 quá hạn 18 ngày;
    cuối tháng 11: cả 10tr ở HĐ 05/11 còn trong hạn. Nợ không có hoá đơn trong CRM coi là quá hạn trên 90 ngày."""
    _seed()
    d = admin.get(f"/api/debts/ratio?ym={CUR}").json()
    a = {r["sale"]: r for r in d["rows"]}["Sale A"]
    assert (a["ok"], a["o30"], a["o90"], a["o90p"]) == (4e6, 4e6, 0, 0)
    T, P = d["total"], d["prev_total"]
    assert (T["ok"], T["o30"], T["o90"], T["o90p"]) == (4e6, 4e6, 0, 3e6)
    assert (P["ok"], P["o30"], P["o90"], P["o90p"]) == (10e6, 0, 0, 3e6)
    with db.cursor() as con:                                       # khách có hạn nợ riêng 60 ngày: chưa quá hạn
        con.execute("INSERT INTO debt_terms(customer_id,days) VALUES(1,60)")
    a = {r["sale"]: r for r in admin.get(f"/api/debts/ratio?ym={CUR}&_=2").json()["rows"]}["Sale A"]   # _= bỏ qua bộ nhớ đệm báo cáo
    assert (a["ok"], a["o30"]) == (8e6, 0)


def test_tung_khach_cua_mot_sale(admin):
    _seed()
    rows = admin.get(f"/api/debts/ratio/customers?sale=Sale A&ym={CUR}").json()["rows"]
    assert [(r["code"], r["revenue"], r["debt"], r["ok"], r["o30"], r["late"], r["ratio"]) for r in rows] == \
        [("KH1", 4e6, 8e6, 4e6, 4e6, 18, 2.0)]                       # KH4 trả trước, không mua: không hiện
    c = admin.get(f"/api/debts/ratio/customers?sale=Sale C&ym={CUR}").json()["rows"]
    assert c[0]["older"] is True and c[0]["o90p"] == 3e6
    assert admin.get(f"/api/debts/ratio/customers?ym={CUR}").status_code == 400


def test_sale_chi_thay_cua_minh(client):
    _seed()
    add_user("sale.c", role="sale", dept="SALE", sale_name="Sale C")
    login(client, "sale.c")
    d = client.get(f"/api/debts/ratio?ym={CUR}").json()
    assert [r["sale"] for r in d["rows"]] == ["Sale C"] and d["total"]["debt"] == 3e6
    rows = client.get(f"/api/debts/ratio/customers?sale=Sale A&ym={CUR}").json()["rows"]
    assert [r["code"] for r in rows] == ["KH3"]                    # hỏi sale khác vẫn chỉ ra khách của mình
