"""Sổ quỹ ở trang Tổng quan: quản trị / BGĐ / kế toán quỹ (quyền cashbook_all) xem mọi phiếu,
kế toán khác chỉ phiếu của khách, sale không xem được."""
import json

from app import db
from conftest import add_user, login


def _seed():
    rows = [  # id, ngày, số tiền, loại đối tác, nhóm thu chi, trạng thái (0 = còn hiệu lực)
        (1, "2026-12-14 09:00:00", 1000, "C", "Thu tiền khách trả", 0),
        (2, "2026-12-14 10:00:00", -300, "S", "Chi trả nhà cung cấp", 0),
        (3, "2026-12-15 11:00:00", -200, "U", "Chi lương", 0),
        (4, "2026-12-15 12:00:00", 500, "C", "Thu tiền khách trả", 1),      # phiếu đã huỷ → không tính
        (5, "2026-12-13 08:00:00", 400, "C", "Thu tiền khách trả", 0),      # kỳ trước
    ]
    with db.cursor() as con:
        for i, d, amt, pt, grp, st in rows:
            con.execute("""INSERT INTO cashbook(id,code,trans_date,amount,partner_type,cash_group,method,status)
                           VALUES(?,?,?,?,?,?,'Cash',?)""", (i, f"P{i}", d, amt, pt, grp, st))
        con.execute("INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES('kt_quy','Kế toán quỹ',?,'all',?,0,20)",
                    (json.dumps(["overview"]), json.dumps(["manage", "cashbook_all"])))
    add_user("kt.quy", role="kt_quy", dept="KT")
    add_user("kt.kh", role="accountant", dept="KT")
    add_user("sale1", role="sale", dept="SALE", sale_name="Sale 1")


Q = "/api/cashbook/summary?from=2026-12-14&to=2026-12-15"


def test_so_quy_theo_quyen(admin, client):
    _seed()
    full = admin.get(Q).json()
    assert full["scope"] == "all"
    assert (full["total"]["thu"], full["total"]["chi"], full["total"]["n"]) == (1000, -500, 3)
    assert full["prev"]["thu"] == 400
    assert [x["d"] for x in full["daily"]] == ["2026-12-14", "2026-12-15"]
    assert {g["cash_group"] for g in full["by_group"]} == {"Thu tiền khách trả", "Chi trả nhà cung cấp", "Chi lương"}

    quy = login(client, "kt.quy").get(Q).json()
    assert quy["scope"] == "all" and quy["total"]["chi"] == -500

    kh = login(client, "kt.kh").get(Q).json()
    assert kh["scope"] == "C"
    assert (kh["total"]["thu"], kh["total"]["chi"], kh["total"]["n"]) == (1000, 0, 1)
    assert {g["partner_type"] for g in kh["by_group"]} == {"C"}
    assert login(client, "kt.kh").get("/api/cashbook/day?d=2026-12-14").json()["total"]["chi"] == 0

    assert login(client, "sale1").get(Q).status_code == 403


def test_bgd_mac_dinh_xem_so_quy_day_du(client):
    add_user("sep1", role="bgd", dept="BGD")
    assert login(client, "sep1").get(Q).json()["scope"] == "all"


def test_tro_ly_khong_doc_so_quy_day_du_khi_chi_xem_phieu_khach(client):
    from app import ai
    kt = {"username": "kt.kh", "role": "accountant", "scope": "all", "pages": ["overview"], "perms": ["manage"]}
    out = json.loads(ai._run_one(kt, "", {"name": "sql_query", "input": {"sql": "SELECT SUM(amount) FROM cashbook"}}, []))
    assert "cashflow" in out["error"]
    boss = dict(kt, role="bgd", perms=["manage", "cashbook_all"])
    assert "error" not in json.loads(ai._run_one(boss, "", {"name": "sql_query", "input": {"sql": "SELECT COUNT(*) FROM cashbook"}}, []))


def test_danh_sach_phieu_theo_quyen(admin, client):
    """Bấm vào số ở mục Sổ quỹ: xem từng phiếu, lọc theo thu / chi, loại, ngày; kế toán khách chỉ thấy phiếu của khách."""
    _seed()
    QL = Q.replace("summary", "list")
    L = admin.get(QL + "&kind=chi").json()["rows"]
    assert [x["code"] for x in L] == ["P3", "P2"]
    assert [x["code"] for x in admin.get(QL + "&group=Chi lương&pt=U").json()["rows"]] == ["P3"]
    assert [x["code"] for x in admin.get("/api/cashbook/list?from=2026-12-14&to=2026-12-14").json()["rows"]] == ["P2", "P1"]
    kh = login(client, "kt.kh").get(Q.replace("summary", "list")).json()
    assert [x["code"] for x in kh["rows"]] == ["P1"] and kh["scope"] == "C"
    assert login(client, "sale1").get(Q.replace("summary", "list")).status_code == 403
