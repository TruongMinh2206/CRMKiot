"""KPI tổng hợp: một điểm gộp chỉ tiêu doanh số, KPI chấm điểm, Hỗ trợ khách (số lần theo người phụ trách), banner (khách đã đăng);
trọng số + chỉ tiêu theo tháng (tháng chưa đặt dùng tháng trước), chỉ tiêu riêng từng sale, trưởng nhóm 50% cá nhân + 50% team.
Tên giả. Hôm nay cố định 24/12/2026, xem tháng 11/2026."""
from datetime import date

import pytest

from app import db, extras, kpi_total, reports

from conftest import add_user, login


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 24)
    for mod in (reports, extras, kpi_total):
        monkeypatch.setattr(mod, "date", D)


W = {"rev": 40, "reply": 20, "pos_store": 20, "banner": 20}


def _seed():
    add_user("lead.ka", role="lead", dept="SALE", sale_name="Leader A")
    add_user("sale.kb", role="sale", dept="SALE", sale_name="Sale B")
    add_user("sale.kc", role="sale", dept="SALE", sale_name="Sale C")
    add_user("sale.kx", role="sale", dept="SALE", sale_name="Sale X")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader A','Nam',1),('Sale B','Nam',1),('Sale C','Nam',1),('Sale X','Bắc',2)")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách 1',1,'Sale B'),(2,'KH2','Khách 2',1,'Leader A')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(1,'HD1',1,'2026-11-10 10:00:00',1,8e6),"
                    "(2,'HD2',2,'2026-11-12 10:00:00',1,25e6)")
        con.execute("INSERT INTO kpi_targets(sale,ym,revenue_target) VALUES('Sale B','2026-11',10e6),('Leader A','2026-11',20e6)")
        for d in ("2026-11-02", "2026-11-03"):                    # Trả lời KH (số nhập tay như từ sheet KPI cũ)
            for s, v in (("Sale B", 1.0), ("Sale C", 0.5), ("Leader A", 1.0)):
                con.execute("INSERT INTO kpi_day_manual(d,sale,part,pct,source,at) VALUES(?,?,'reply',?,'sheet','')", (d, s, v))
        for day, owner in (("2026-11-05", " sale b"), ("2026-11-20", "SALE  B"), ("2026-11-06", "Sale C"), ("2026-11-13", "Sale C"),
                           ("2026-11-27", "Sale C"), ("2026-11-07", "Người lạ"), ("2026-12-01", "Sale B")):
            con.execute("INSERT INTO pos_support(kind,day,owner,customers,gifts,costs) VALUES('store',?,?,'[]','[]','[]')", (day, owner))
        con.execute("INSERT INTO pos_support(kind,day,owner,customers,gifts,costs) VALUES('gift','2026-11-08','Sale B','[]','[]','[]')")
        con.execute("INSERT INTO banner_campaigns(id,name) VALUES(1,'Chiến dịch thử')")
        for i, (sale, url, at) in enumerate((("Sale B", "http://x/1", "2026-11-03T09:00"), ("Sale B", "http://x/2", "2026-11-15T09:00"),
                                             ("Sale B", "http://x/3", "2026-11-28T09:00"), ("Sale B", "http://x/4", "2026-10-30T09:00"),
                                             ("Sale B", "", None)), 1):
            con.execute("INSERT INTO banner_rows(id,campaign_id,code,name,sale,sent,post_url,posted_at) VALUES(?,1,?,?,?,1,?,?)",
                        (i, f"KH{i}", f"Khách {i}", sale, url, at))


def _plan(cli, ym="2026-11", w=W, tg=None, **kw):
    tg = tg or {"pos_store": 4, "banner": 5}
    items = {k: {"weight": w.get(k, 0), "target": tg.get(k, 0)} for k in kpi_total.KEYS}
    return cli.post("/api/kpitotal/plan", json={"ym": ym, "items": items, **kw})


def test_mac_dinh_chua_dat_ke_hoach(admin):
    _seed()
    d = admin.get("/api/kpitotal?ym=2026-11").json()
    assert d["plan_ym"] is None and sum(i["weight"] for i in d["items"]) == 100
    b = {r["sale"]: r for r in d["rows"]}["Sale B"]
    assert b["items"]["pos_store"]["actual"] == 2 and b["items"]["pos_store"]["score"] is None   # mục đếm chưa có chỉ tiêu: không tính
    assert b["items"]["rev"]["pct"] == 80 and b["coverage"] < 100


def test_tinh_diem_leader_va_team(admin, client):
    _seed()
    assert _plan(admin, w={"rev": 40, "reply": 20, "pos_store": 20, "banner": 10}).status_code == 400      # tổng 90%
    assert _plan(admin).status_code == 200
    login(client, "lead.ka")
    r = client.post("/api/kpitotal/targets", json={"ym": "2026-11", "rows": [{"sale": "Sale C", "item": "pos_store", "target": 2}]})
    assert r.status_code == 409 and "đã qua" in r.json()["detail"]               # trưởng nhóm không sửa chỉ tiêu tháng đã qua
    for row, code in (({"sale": "Sale C", "item": "pos_store", "target": 2}, 200),          # tháng sau: thành viên trong team
                      ({"sale": "Leader A", "item": "pos_store", "target": 1}, 403),        # chỉ tiêu của trưởng nhóm do kế toán / BGĐ đặt
                      ({"sale": "Sale X", "item": "pos_store", "target": 2}, 403),          # team khác
                      ({"sale": "Sale C", "item": "rev", "target": 2}, 400)):               # không phải mục đếm
        assert client.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [row]}).status_code == code, row
    admin = login(client, "admin", "admin-test")
    assert admin.post("/api/kpitotal/targets", json={"ym": "2026-11", "rows": [{"sale": "Sale C", "item": "pos_store", "target": 2}]}).status_code == 200
    d = admin.get("/api/kpitotal?ym=2026-11").json()
    R = {r["sale"]: r for r in d["rows"]}
    b, c, a = R["Sale B"], R["Sale C"], R["Leader A"]
    # Sale B: doanh số 80% · trả lời KH 100% · đi điểm bán 2/4 (tên người phụ trách khác hoa thường / dấu cách vẫn khớp) · banner 3/5 (khách đã đăng trong tháng 11)
    assert [b["items"][k]["score"] for k in ("rev", "reply", "pos_store", "banner")] == [80, 100, 50, 60]
    assert (b["own"], b["score"], b["coverage"]) == (74.0, 74.0, 100)
    # Sale C: chưa có chỉ tiêu doanh số → không tính, độ phủ 60%; đi điểm bán 3 / chỉ tiêu riêng 2 = 150% → tính tối đa 100%
    assert (c["items"]["rev"]["score"], c["items"]["pos_store"]["pct"], c["items"]["pos_store"]["score"]) == (None, 150, 100)
    assert c["items"]["pos_store"]["own_target"] and (c["own"], c["coverage"]) == (50.0, 60)
    # Leader A: cá nhân 60 (doanh số 125% → 100), trung bình team (Sale B, Sale C) 62 → 50/50 = 61
    assert a["lead"] and (a["own"], a["team_avg"], a["score"]) == (60.0, 62.0, 61.0)
    t = {x["team"]: x for x in d["teams"]}["Nam"]
    assert (t["n"], t["avg"], t["lead"], t["lead_score"]) == (3, 61.3, "Leader A", 61.0)
    assert d["unmatched"] == [{"owner": "Người lạ", "n": 1}] and b["groups"]["Hỗ trợ khách"] == 50
    assert _plan(admin, lead=0).status_code == 200                        # trưởng nhóm chỉ tính cá nhân
    a = {r["sale"]: r for r in admin.get("/api/kpitotal?ym=2026-11").json()["rows"]}["Leader A"]
    assert a["score"] == 60.0


def test_ke_hoach_thang_truoc_va_rieng_tung_thang(admin):
    _seed()
    _plan(admin)
    admin.post("/api/kpitotal/targets", json={"ym": "2026-11", "rows": [{"sale": "Sale C", "item": "pos_store", "target": 2}]})
    d = admin.get("/api/kpitotal?ym=2026-12").json()                     # tháng 12 chưa đặt: dùng kế hoạch tháng 11
    R = {r["sale"]: r for r in d["rows"]}
    assert d["plan_ym"] == "2026-11" and R["Sale C"]["items"]["pos_store"]["target"] == 2 and R["Sale B"]["items"]["pos_store"]["actual"] == 1
    assert admin.post("/api/kpitotal/targets", json={"ym": "2026-12", "rows": [{"sale": "Sale B", "item": "banner", "target": 2}]}).status_code == 200
    d = admin.get("/api/kpitotal?ym=2026-12").json()
    R = {r["sale"]: r for r in d["rows"]}
    assert d["plan_ym"] == "2026-12" and R["Sale B"]["items"]["banner"]["target"] == 2 and R["Sale C"]["items"]["pos_store"]["target"] == 2
    n = {r["sale"]: r for r in admin.get("/api/kpitotal?ym=2026-11").json()["rows"]}
    assert n["Sale B"]["items"]["banner"]["target"] == 5                  # tháng 11 giữ nguyên
    admin.post("/api/kpitotal/targets", json={"ym": "2026-12", "rows": [{"sale": "Sale C", "item": "pos_store", "target": ""}]})
    R = {r["sale"]: r for r in admin.get("/api/kpitotal?ym=2026-12").json()["rows"]}
    assert R["Sale C"]["items"]["pos_store"]["target"] == 4 and not R["Sale C"]["items"]["pos_store"]["own_target"]   # bỏ trống = chỉ tiêu chung


def test_sale_chi_thay_cua_minh(client):
    _seed()
    login(client, "sale.kb")
    d = client.get("/api/kpitotal?ym=2026-11").json()
    assert [r["sale"] for r in d["rows"]] == ["Sale B"] and d["edit"] == {"plan": False, "targets": []} and d["unmatched"] == []
    assert [t["team"] for t in d["teams"]] == ["Nam"]
    assert _plan(client).status_code == 403
    assert client.post("/api/kpitotal/targets", json={"ym": "2026-11", "rows": [{"sale": "Sale B", "item": "banner", "target": 1}]}).status_code == 403


def test_sua_ten_nguoi_phu_trach_va_bao_khi_luu(admin):
    _seed()
    d = admin.get("/api/kpitotal?ym=2026-11").json()
    assert d["unmatched"] == [{"owner": "Người lạ", "n": 1}]
    assert admin.post("/api/kpitotal/owner_fix", json={"owner": "người  LẠ", "sale": "Ai đó"}).status_code == 400
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='sale.kx'")
    assert admin.post("/api/kpitotal/owner_fix", json={"owner": "người  LẠ", "sale": "Sale X"}).status_code == 400   # tài khoản đã khoá
    assert admin.post("/api/kpitotal/owner_fix", json={"owner": "người  LẠ", "sale": "Sale C"}).json()["n"] == 1
    d = admin.get("/api/kpitotal?ym=2026-11").json()
    assert d["unmatched"] == [] and {r["sale"]: r for r in d["rows"]}["Sale C"]["items"]["pos_store"]["actual"] == 4
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(9,'KH9','Khách 9',1,'Sale B')")
    r = admin.post("/api/pos", json={"kind": "store", "day": "2026-11-20", "owner": "sale b", "customers": [{"code": "KH9"}]}).json()
    assert "owner_warn" not in r and db.one("SELECT owner FROM pos_support WHERE id=?", (r["id"],))["owner"] == "Sale B"   # tự ghi đúng tên
    r = admin.post("/api/pos", json={"kind": "store", "day": "2026-11-20", "owner": "Bé Bi", "customers": [{"code": "KH9"}]}).json()
    assert "chưa tính KPI" in r["owner_warn"]
