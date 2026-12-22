"""Tách phòng "Kho / Thu mua" thành Kho và Thu mua (TM): tài khoản thumua.* cùng việc / KPI của họ sang TM, người kho ở lại."""
from app import db, work
from conftest import add_user


def test_tach_kho_thu_mua(client):
    add_user("thumua.a", role="kho", dept="KHO", display_name="Thu mua A")
    add_user("kho.b", role="kho", dept="KHO", display_name="Kho B")
    with db.cursor() as con:
        con.execute("UPDATE work_depts SET name='Kho / Thu mua', cfg='{\"manager_pct\": 20, \"no_approve\": true}' WHERE code='KHO'")
        con.execute("DELETE FROM work_depts WHERE code='TM'")
        con.execute("DELETE FROM meta WHERE key='dept_tm_v1'")
        con.execute("INSERT INTO work_items(code,dept,title,assigner,assignee,status) VALUES('KHO1','KHO','Đặt hàng','admin','thumua.a','new')")
        con.execute("INSERT INTO work_items(code,dept,title,assigner,assignee,status) VALUES('KHO2','KHO','Đóng thùng','admin','kho.b','new')")
        con.execute("INSERT INTO kpi_goals(dept,ym,username,name,target) VALUES('KHO','2026-12','thumua.a','Số đơn đặt',10)")
    work.seed()
    users = {r["username"]: r["dept"] for r in db.rows("SELECT username, dept FROM crm_users WHERE username IN ('thumua.a','kho.b')")}
    assert users == {"thumua.a": "TM", "kho.b": "KHO"}
    assert {r["code"]: r["dept"] for r in db.rows("SELECT code, dept FROM work_items")} == {"KHO1": "TM", "KHO2": "KHO"}
    assert db.one("SELECT dept FROM kpi_goals WHERE username='thumua.a'")["dept"] == "TM"
    d = {x["code"]: x for x in work.depts()}
    assert d["KHO"]["name"] == "Kho" and d["TM"]["name"] == "Thu mua" and d["TM"]["cfg"]["no_approve"] is True
    work.seed()                                    # chạy lại không đổi gì
    assert db.one("SELECT dept FROM crm_users WHERE username='kho.b'")["dept"] == "KHO"


def test_leader_kho_duyet_viec_kho(admin):
    """Nhóm quyền Leader Kho có sẵn: tạo tài khoản phòng Kho với nhóm này là người duyệt việc của Kho (được cộng giờ quản lý)."""
    r = admin.post("/api/users", json={"username": "kho.lead", "role": "leader_kho", "password": "secret123", "create": True})
    assert r.status_code == 200, r.text
    work._people_cache[1] = None
    p = next(x for x in work.people() if x["username"] == "kho.lead")
    assert p["dept"] == "KHO" and p["manager"] is True
