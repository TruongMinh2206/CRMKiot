"""Đăng nhập và phân quyền: những chỗ mà sửa nhầm là lộ dữ liệu."""
from conftest import add_user, login


def test_chua_dang_nhap_bi_chan(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/ts/reg").status_code == 401
    assert client.post("/api/ts/reg", json={"cells": []}).status_code == 401


def test_sai_mat_khau(client):
    add_user("sale.a")
    r = client.post("/api/login", json={"username": "sale.a", "password": "sai-mat-khau"})
    assert r.status_code == 401


def test_khoa_sau_5_lan_sai(client):
    add_user("sale.b")
    for _ in range(5):
        client.post("/api/login", json={"username": "sale.b", "password": "sai"})
    r = client.post("/api/login", json={"username": "sale.b", "password": "secret123"})
    assert r.status_code == 429


def test_tai_khoan_bi_khoa(client):
    add_user("sale.c")
    from app import db
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='sale.c'")
    r = client.post("/api/login", json={"username": "sale.c", "password": "secret123"})
    assert r.status_code == 403


def test_doi_mat_khau_lam_het_han_phien_cu(admin):
    add_user("sale.d")
    c = login(admin, "sale.d")
    assert c.get("/api/me").status_code == 200
    from app import db
    with db.cursor() as con:                      # quản trị đặt lại mật khẩu → ver tăng
        con.execute("UPDATE crm_users SET ver=ver+1 WHERE username='sale.d'")
    assert c.get("/api/me").status_code == 401


def test_chan_api_theo_trang(client):
    """Nhóm Marketing không có trang Tổng quan → API tổng quan trả 403."""
    add_user("mkt.a", role="mkt", dept="MKT")
    c = login(client, "mkt.a")
    assert c.get("/api/overview").status_code == 403
    assert c.get("/api/me").status_code == 200


def test_sale_khong_sua_duoc_gop_ten_sale(client):
    add_user("sale.e", sale_name="Sales E")
    c = login(client, "sale.e")
    assert c.post("/api/sales/map", json={"set": {"A": "B"}}).status_code == 403
    assert c.get("/api/sales/map").status_code == 403


def test_bang_cong_ca_cong_ty_chi_hcns(client):
    add_user("sale.f", sale_name="Sales F")
    add_user("hcns.a", role="hcns", dept="HCNS")
    assert login(client, "sale.f").get("/api/ts/grid").status_code == 403
    assert login(client, "hcns.a").get("/api/ts/grid").status_code == 200


def test_chi_quan_tri_tao_tai_khoan(client):
    add_user("bgd.a", role="bgd", dept="BGD")
    c = login(client, "bgd.a")
    r = c.post("/api/users", json={"username": "moi.a", "password": "123456", "role": "sale", "sale_name": "X", "create": True})
    assert r.status_code == 403


def test_trang_nhan_su_chi_hcns(admin, client):
    """Trang Nhân sự (API /api/hr/...) chỉ phòng HCNS / BGĐ / quản trị; sale, trưởng phòng khác bị chặn."""
    from conftest import add_user, login
    add_user("sale.a", role="sale", sale_name="Sale A")
    add_user("tp.mkt", role="head", dept="MKT")
    add_user("hc.b", role="hcns", dept="HCNS")
    assert admin.get("/api/hr/meta").status_code == 200
    for u in ("sale.a", "tp.mkt"):
        c = login(client, u)
        assert c.get("/api/hr/profiles").status_code == 403
        assert c.get("/api/hr/meta").status_code == 403
    assert login(client, "hc.b").get("/api/hr/profiles").status_code == 200
