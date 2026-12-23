"""Công nợ: tỉ lệ công nợ / doanh số theo sale, team và theo tháng (nợ cuối tháng tính lùi từ nợ hiện tại). Tên giả."""
from datetime import date, timedelta

from app import db

from conftest import add_user, login


def _ym(back):
    d = date.today().replace(day=1)
    for _ in range(back):
        d = (d - timedelta(days=1)).replace(day=1)
    return d.strftime("%Y-%m")


CUR, PREV, OLD = _ym(0), _ym(1), _ym(4)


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
    assert d["total"] == {"ym": CUR, "revenue": 10e6, "debt": 11e6, "ratio": 1.1}             # khách trả trước không trừ vào nợ
    assert d["prev_total"]["debt"] == 13e6 and d["prev_total"]["ratio"] == 1.3
    assert [s["ym"] for s in d["series"]][-2:] == [PREV, CUR]


def test_sale_chi_thay_cua_minh(client):
    _seed()
    add_user("sale.c", role="sale", dept="SALE", sale_name="Sale C")
    login(client, "sale.c")
    d = client.get(f"/api/debts/ratio?ym={CUR}").json()
    assert [r["sale"] for r in d["rows"]] == ["Sale C"] and d["total"]["debt"] == 3e6
