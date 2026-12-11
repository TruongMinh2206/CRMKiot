"""Khách tiềm năng: chiến dịch đi tương tác / tặng quà, khách mới – cũ, sẽ – đang – đã, chuyển dữ liệu "Khách mới từ sự kiện".
Hôm nay = 11/12/2026."""
import json

from app import care, db
from conftest import add_user, login


def _camp(c, kind, name="Chiến dịch", start="2026-12-01"):
    r = c.post("/api/care/camps", json={"kind": kind, "name": name, "start_d": start})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _cust(cid, name, phone, first_buy=None):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,contact_number,is_active,total_invoiced) VALUES(?,?,?,?,1,?)",
                    (cid, f"KH{cid:04d}", name, phone, 1 if first_buy else 0))
        if first_buy:
            con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,net_total,status) VALUES(?,?,?,?,1000,1000,1)",
                        (cid * 10, f"HD{cid}", first_buy + "T10:00:00", cid))
    care._CI["at"] = 0                      # làm mới bộ tra khách


def _row(c, mid, **q):
    r = c.get("/api/care/engage", params=q)
    assert r.status_code == 200, r.text
    return next(m for m in r.json()["rows"] if m["id"] == mid)


# ---------------------------------------------------------------------------
def test_dua_link_facebook_vao_chien_dich(admin):
    cid = _camp(admin, "engage", "Sự kiện HN 12/12")
    r = admin.post(f"/api/care/camps/{cid}/links", json={"links": "Spa Hoa https://m.facebook.com/spahoa/posts/1?ref=x\nkhông phải link\n"})
    j = r.json()
    assert j["added"] == 1 and len(j["bad"]) == 1
    m = _row(admin, j["ids"][0])
    assert m["name"] == "Spa Hoa" and m["link"] == "https://www.facebook.com/spahoa/posts/1"
    assert m["stage"] == "plan" and m["phase"] == "se" and m["kind"] == "new"
    # cùng link ở chiến dịch khác → báo trùng, không thêm
    cid2 = _camp(admin, "engage", "Đi Hải Phòng")
    j2 = admin.post(f"/api/care/camps/{cid2}/links", json={"links": "https://www.facebook.com/spahoa/posts/1"}).json()
    assert j2["added"] == 0 and j2["dups"][0]["camp"] == "Sự kiện HN 12/12"


def test_luong_su_kien_sep_chia_sale_zalo(client):
    add_user("bgd.a", role="bgd", dept="BGD")
    add_user("sale.v", sale_name="Sales V")
    add_user("sale.w", sale_name="Sales W")
    boss = login(client, "bgd.a")
    cid = _camp(boss, "engage")
    mid = boss.post(f"/api/care/camps/{cid}/links", json={"links": "Shop A https://www.facebook.com/a/posts/9"}).json()["ids"][0]
    # sếp vào tương tác → Sếp đã tương tác
    assert boss.post(f"/api/care/members/{mid}/touch", json={"kind": "cmt"}).json()["stage"] == "boss"
    # sale W tự nhận khách chưa có ai chăm → Đã chia sale
    w = login(client, "sale.w")
    assert w.post(f"/api/care/members/{mid}/claim", json={"sale": "Sales W"}).json()["stage"] == "assign"
    # sale V không lấy được khách của W; nhưng vẫn ghi tương tác được
    v = login(client, "sale.v")
    assert v.post(f"/api/care/members/{mid}/claim", json={"sale": "Sales V"}).status_code == 403
    assert v.post(f"/api/care/members/{mid}/touch", json={"kind": "like"}).json()["stage"] == "assign"
    # sale phụ trách tương tác → Sale đang làm quen
    w = login(client, "sale.w")
    assert w.post(f"/api/care/members/{mid}/touch", json={"kind": "msg"}).json()["stage"] == "touch"
    assert w.post(f"/api/care/members/{mid}/step", json={"stage": "zalo", "d": "2026-12-11"}).status_code == 200
    m = _row(w, mid)
    assert m["stage"] == "zalo" and m["n_touch"] == 3 and m["sale"] == "Sales W" and m["phase"] == "se"     # khách mới chưa có đơn = Sẽ
    assert m["days_zalo"] == 0 and m["n_before_zalo"] == 3


def test_sale_chi_thay_khach_cua_minh_va_khach_chua_chia(client):
    add_user("sale.v", sale_name="Sales V")
    a = login(client, "admin", "admin-test")
    cid = _camp(a, "engage")
    ids = a.post(f"/api/care/camps/{cid}/links", json={"links": "https://www.facebook.com/x/posts/1\nhttps://www.facebook.com/x/posts/2\nhttps://www.facebook.com/x/posts/3"}).json()["ids"]
    a.post(f"/api/care/members/{ids[0]}/claim", json={"sale": "Sales V"})
    a.post(f"/api/care/members/{ids[1]}/claim", json={"sale": "Sales Khác"})
    v = login(client, "sale.v")
    got = {m["id"] for m in v.get("/api/care/engage").json()["rows"]}
    assert got == {ids[0], ids[2]}


def test_khach_moi_co_don_tu_chuyen_buoc_co_don(admin):
    _cust(1, "Spa Mới", "0901000001", first_buy="2026-12-05")       # đơn đầu tiên sau khi bắt đầu chiến dịch
    _cust(2, "Đại lý Cũ", "0901000002", first_buy="2026-06-01")     # đã mua từ trước
    cid = _camp(admin, "engage", start="2026-12-01")
    a = admin.post(f"/api/care/camps/{cid}/members", json={"name": "Spa Mới", "phone": "0901000001"}).json()["id"]
    b = admin.post(f"/api/care/camps/{cid}/members", json={"name": "Đại lý Cũ", "phone": "0901000002"}).json()["id"]
    ma, mb = _row(admin, a), _row(admin, b)
    assert (ma["kind"], ma["stage"], ma["phase"]) == ("won", "order", "dang")
    assert (mb["kind"], mb["stage"]) == ("old", "plan")
    s = admin.get("/api/care/engage").json()["stats"]
    assert s["won"] == 1 and s["won_rev"] == 1000


def test_dua_vao_tep_tang_qua_giu_nguyen_buoc(admin):
    e = _camp(admin, "engage")
    g = _camp(admin, "gift", "Quà Tết")
    mid = admin.post(f"/api/care/camps/{e}/members", json={"name": "Spa B", "phone": "0902"}).json()["id"]
    admin.post(f"/api/care/members/{mid}/step", json={"stage": "talk"})
    assert admin.post(f"/api/care/members/{mid}/copy", json={"camp_id": g}).status_code == 200
    m = _row(admin, mid)
    assert m["stage"] == "talk" and m["steps"]["pool"] == "2026-12-11"
    d = admin.get(f"/api/care/camps/{g}").json()
    assert [x["name"] for x in d["members"]] == ["Spa B"] and d["members"][0]["phase"] == "se"


def test_buoc_tang_qua_co_lam_banner(admin):
    g = _camp(admin, "gift", "Quà Tết")
    mid = admin.post(f"/api/care/camps/{g}/members", json={"name": "Khách C"}).json()["id"]
    assert admin.post(f"/api/care/members/{mid}/step", json={"key": "banner", "on": True}).status_code == 200
    m = admin.get(f"/api/care/camps/{g}").json()["members"][0]
    assert m["steps"]["banner"] and m["phase"] == "dang"            # đối tác / khách cũ trong tệp quà luôn là Đang chăm


def test_danh_sach_khach_chung_moi_cu_se_dang_da(admin):
    _cust(3, "Đại lý Ruột", "0903000003", first_buy="2025-01-01")
    e = _camp(admin, "engage")
    g = _camp(admin, "gift", "Quà Tết")
    admin.post(f"/api/care/camps/{e}/members", json={"name": "Spa Thị Trường", "phone": "0904000004", "who": "Spa", "area": "Hà Nội"})
    m = admin.post(f"/api/care/camps/{g}/members", json={"name": "Đại lý Ruột", "phone": "0903000003"}).json()["id"]
    admin.post(f"/api/care/members/{m}/step", json={"key": "sent", "on": True})
    j = admin.get("/api/care/people").json()
    P = {p["name"]: p for p in j["rows"]}
    assert (P["Spa Thị Trường"]["kind"], P["Spa Thị Trường"]["phase"]) == ("new", "se")
    assert P["Spa Thị Trường"]["pf"] == {"who": "Spa", "area": "Hà Nội"}
    assert (P["Đại lý Ruột"]["kind"], P["Đại lý Ruột"]["phase"]) == ("old", "dang")
    assert j["summary"]["kind"]["new"] == 1 and j["summary"]["phase"]["dang"] == 1


def test_chuyen_khach_tu_su_kien_sang_chien_dich(client):
    """Dữ liệu bảng cũ care_fb → chiến dịch đi tương tác theo sự kiện; chạy lại không sinh trùng."""
    with db.cursor() as con:
        con.execute("""INSERT INTO care_fb(id,link,name,event,phone,zalo_at,sale,assigned_at,status,data,note,created,created_by,updated)
                       VALUES(1,'https://www.facebook.com/a/posts/1','Spa A','Sự kiện HN','','2026-12-03','Sales V','2026-12-04','open',?, 'ghi chú',
                              '2026-12-01T09:00','bgd.a','2026-12-04T09:00')""", (json.dumps({"ctype": "Spa", "potential": "Cao"}),))
        con.execute("""INSERT INTO care_fb(id,link,name,event,status,data,created,created_by,updated)
                       VALUES(2,'https://www.facebook.com/b/posts/2','Shop B','','drop','{}','2026-12-02T09:00','bgd.a','2026-12-02T09:00')""")
        con.execute("""INSERT INTO care_fb(id,link,name,event,status,data,created,created_by,updated)
                       VALUES(3,'https://www.facebook.com/c/posts/3','KOL C','Sự kiện HN','open','{}','2026-12-02T09:00','bgd.a','2026-12-02T09:00')""")
        con.execute("INSERT INTO care_fb_touch(fb_id,username,name,kind,d,created) VALUES(1,'bgd.a','Sếp','cmt','2026-12-01','')")
        con.execute("INSERT INTO care_fb_touch(fb_id,username,name,kind,d,created) VALUES(1,'sale.v','V','like','2026-12-02','')")
        con.execute("INSERT INTO care_fb_touch(fb_id,username,name,kind,d,created) VALUES(3,'bgd.a','Sếp','like','2026-12-03','')")
    add_user("bgd.a", role="bgd", dept="BGD")
    assert care.upgrade() == 3
    assert care.upgrade() == 0                                     # chạy lại không sinh trùng
    camps = {c["name"]: c for c in db.rows("SELECT * FROM care_campaigns WHERE kind='engage'")}
    assert set(camps) == {"Sự kiện HN", care.FB_CAMP}
    a = db.one("SELECT * FROM care_members WHERE src='fb:1'")
    assert a["camp_id"] == camps["Sự kiện HN"]["id"] and a["stage"] == "talk" and a["sale"] == "Sales V"
    assert json.loads(a["steps"]) == {"plan": "2026-12-01", "touch": "2026-12-01", "zalo": "2026-12-03", "assign": "2026-12-04"}
    assert json.loads(a["data"]) == {"who": "Spa", "potential": "Cao"}
    assert db.one("SELECT COUNT(*) n FROM care_touch WHERE member_id=?", (a["id"],))["n"] == 2
    assert db.one("SELECT stage FROM care_members WHERE src='fb:2'")["stage"] == "drop"
    c = db.one("SELECT stage, steps FROM care_members WHERE src='fb:3'")              # mới chỉ có sếp tương tác
    assert c["stage"] == "boss" and json.loads(c["steps"])["boss"] == "2026-12-03"


def test_ma_buoc_cu_duoc_doi(client):
    with db.cursor() as con:
        con.execute("INSERT INTO care_campaigns(id,kind,name) VALUES(9,'engage','Cũ')")
        for i, st in enumerate(("reply", "pool", "met", "order"), 1):
            con.execute("INSERT INTO care_members(id,camp_id,name,stage,steps) VALUES(?,9,'K','" + st + "','{}')", (i,))
    care.upgrade()
    assert [r["stage"] for r in db.rows("SELECT stage FROM care_members ORDER BY id")] == ["touch", "touch", "talk", "order"]


# ---------------------------------------------------------------------------
# Nhân viên / đối tác trong danh sách tặng quà; gom link sau khi sếp đã tương tác; chia khách hàng loạt
def test_tang_qua_phan_biet_nhan_vien_doi_tac(admin):
    from conftest import add_person
    add_person("Nguyễn Thị Nhân Viên")
    _cust(5, "Đại lý Ruột", "0905000005", first_buy="2025-01-01")
    g = _camp(admin, "gift", "Quà Tết")
    for b in ({"name": "Đại lý Ruột", "phone": "0905000005"}, {"name": "Nguyễn Thị Nhân Viên"}, {"name": "Bạn Sếp", "sale": "NỘI BỘ"},
              {"name": "Live KOL A", "sale": "Sales V"}, {"name": "Chọn tay", "ctype": "staff"}):
        assert admin.post(f"/api/care/camps/{g}/members", json=b).status_code == 200
    d = admin.get(f"/api/care/camps/{g}").json()
    # nhân viên công ty không thuộc Khách tiềm năng: ẩn khỏi danh sách và số liệu, chỉ báo số đã ẩn
    K = {m["name"]: m["kind"] for m in d["members"]}
    assert K == {"Đại lý Ruột": "old", "Live KOL A": "other"}
    assert d["summary"]["n"] == 2 and d["summary"]["staff_hidden"] == 3 and d["summary"]["other"] == 1
    assert next(c for c in admin.get("/api/care/camps?kind=gift").json() if c["id"] == g)["n"] == 2
    P = {p["name"]: p["kind"] for p in admin.get("/api/care/people").json()["rows"]}
    assert P == {"Đại lý Ruột": "old", "Live KOL A": "other"}
    assert db.one("SELECT COUNT(*) n FROM care_members WHERE camp_id=?", (g,))["n"] == 5        # không xoá dữ liệu


def test_khach_moi_dua_sang_tep_qua_van_la_khach_moi(admin):
    e, g = _camp(admin, "engage"), _camp(admin, "gift", "Banner hẹn gặp")
    mid = admin.post(f"/api/care/camps/{e}/members", json={"name": "Spa Mới Toanh"}).json()["id"]
    admin.post(f"/api/care/members/{mid}/copy", json={"camp_id": g})
    assert admin.get(f"/api/care/camps/{g}").json()["members"][0]["kind"] == "new"


def test_gom_link_sau_khi_sep_da_tuong_tac(admin):
    cid = _camp(admin, "engage")
    ids = admin.post(f"/api/care/camps/{cid}/links", json={"links": "https://www.facebook.com/q/posts/1", "boss": True}).json()["ids"]
    m = _row(admin, ids[0])
    assert m["stage"] == "boss" and m["steps"]["boss"] == "2026-12-11"


def test_chia_deu_khach_cho_sale(client):
    add_user("sale.v", sale_name="Sales V")
    a = login(client, "admin", "admin-test")
    cid = _camp(a, "engage")
    links = "\n".join(f"https://www.facebook.com/p/posts/{i}" for i in range(5))
    ids = a.post(f"/api/care/camps/{cid}/links", json={"links": links, "boss": True}).json()["ids"]
    a.post(f"/api/care/members/{ids[0]}/claim", json={"sale": "Sales Cũ"})         # đã có người chăm → không chia lại
    r = a.post("/api/care/members/claim_bulk", json={"ids": ids, "sales": ["Sales A", "Sales B"]}).json()
    assert r["n"] == 4 and r["by"] == {"Sales A": 2, "Sales B": 2}
    rows = {m["id"]: m for m in a.get("/api/care/engage").json()["rows"]}
    assert rows[ids[0]]["sale"] == "Sales Cũ"
    assert all(rows[i]["stage"] == "assign" for i in ids[1:])
    assert login(client, "sale.v").post("/api/care/members/claim_bulk", json={"ids": ids, "sales": ["Sales V"]}).status_code == 403


def test_trang_thai_cham_theo_loai_khach(admin):
    """Chỉ có Sẽ (khách mới chưa có đơn, kể cả đã dừng theo) và Đang (khách cũ, đối tác, khách mới đã có đơn)."""
    _cust(7, "Khách Ruột", "0907000007", first_buy="2025-01-01")
    e, g = _camp(admin, "engage"), _camp(admin, "gift", "Quà Tết")
    admin.post(f"/api/care/camps/{g}/members", json={"name": "Khách Ruột", "phone": "0907000007"})
    a = admin.post(f"/api/care/camps/{e}/members", json={"name": "Shop Mới"}).json()["id"]
    b = admin.post(f"/api/care/camps/{e}/members", json={"name": "Shop Bỏ"}).json()["id"]
    admin.post(f"/api/care/members/{a}/step", json={"stage": "talk"})
    admin.post(f"/api/care/members/{b}/step", json={"stage": "drop"})
    P = {p["name"]: p["phase"] for p in admin.get("/api/care/people").json()["rows"]}
    assert P == {"Khách Ruột": "dang", "Shop Mới": "se", "Shop Bỏ": "se"}
    assert [p["dropped"] for p in admin.get("/api/care/people").json()["rows"]] == [False, True, False]
    rows = admin.get("/api/care/people").json()["rows"]
    assert rows[0]["name"] == "Shop Mới"                                   # khách mới cần làm quen lên đầu
