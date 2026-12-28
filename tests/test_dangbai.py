"""Trang Đăng bài (app/dangbai.py): soạn lịch, quyền duyệt theo team / page, tự đăng fanpage, nhắc sale, bản thử, giao diện."""
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from app import config, dangbai, db
from conftest import add_user, login

DAY = "2026-12-12"            # ngày mai so với đồng hồ cố định của bài kiểm tra (11/12/2026)


def prod(pid, code, name=None, on_hand=10, trade_mark="", images=None, active=1):
    with db.cursor() as con:
        con.execute("""INSERT INTO products(id,code,name,full_name,category_name,base_price,on_hand,is_active,trade_mark,images)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (pid, code, name or f"Sản phẩm {code}", name or f"Sản phẩm {code}", "Mỹ phẩm", 150000, on_hand, active, trade_mark,
                     json.dumps(images if images is not None else [f"https://cdn.kv/{code}.jpg"])))


def page(page_id, slots="09:00,20:00", approvers="", active=1, **kw):
    with db.cursor() as con:
        con.execute("INSERT INTO fbp_pages(page_id,name,token,active,slots,topic,footer,approvers) VALUES(?,?,?,?,?,?,?,?)",
                    (page_id, kw.get("name", f"Page {page_id}"), "TOK-" + page_id, active, slots, kw.get("topic", ""), kw.get("footer", ""), approvers))


def person(username, slots="09:30,15:30", signature=""):
    with db.cursor() as con:
        con.execute("INSERT INTO fbp_people(username,active,slots,signature) VALUES(?,1,?,?)", (username, slots, signature))


def posts(**w):
    sql = "SELECT * FROM fbp_posts WHERE 1=1" + "".join(f" AND {k}=?" for k in w)
    return db.rows(sql + " ORDER BY at, id", tuple(w.values()))


def pid(target, i=0):
    return posts(target=target)[i]["id"]


@pytest.fixture()
def shop(client):
    """2 team (mỗi team 1 trưởng nhóm, sale), 2 fanpage, 12 mã hàng; bài nháp cho DAY."""
    for i in range(12):
        prod(100 + i, f"SP{i}")
    add_user("lead1", role="lead", sale_name="Trưởng A")
    add_user("lead2", role="lead", sale_name="Trưởng B")
    add_user("an", sale_name="An")
    add_user("binh", sale_name="Bình")
    add_user("cuong", sale_name="Cường")
    with db.cursor() as con:
        for s, t in (("Trưởng A", "Team A"), ("An", "Team A"), ("Bình", "Team A"), ("Trưởng B", "Team B"), ("Cường", "Team B")):
            con.execute("INSERT OR REPLACE INTO teams(sale,team) VALUES(?,?)", (s, t))
    page("p1", approvers="lead1", footer="Hotline 1900")
    page("p2")
    for u in ("an", "binh", "cuong"):
        person(u, signature=f"Zalo {u}")
    dangbai.plan_day(DAY)
    return client


def test_soan_lich_mot_ngay(shop):
    assert len(posts()) == 10                                               # 2 page × 2 + 3 sale × 2
    assert [p["at"] for p in posts(target="p1")] == [f"{DAY}T09:00", f"{DAY}T20:00"]
    assert all(p["status"] == "draft" and p["ai"] == 0 for p in posts())
    assert posts(target="p1")[0]["text"].endswith("Hotline 1900") and posts(target="an")[0]["text"].endswith("Zalo an")
    assert len({p["product"] for p in posts()}) == 10                       # đủ hàng thì không trùng giữa các nơi trong ngày
    assert json.loads(posts(target="p1")[0]["images"])[0].startswith("https://cdn.kv/")
    assert dangbai.plan_day(DAY)["created"] == 0                            # đã có bài thì không soạn thêm
    with db.cursor() as con:
        con.execute("UPDATE fbp_posts SET status='approved' WHERE id=?", (pid("p1"),))
    assert dangbai.plan_day(DAY, force=True)["created"] == 9                # soạn lại: giữ bài đã duyệt


def test_nhan_tu_kiotviet_va_ban_chay(client, clock):
    prod(1, "MOI", trade_mark="ĐỘC QUYỀN MỚI")
    prod(2, "TON", trade_mark="HÀNG TỒN LÂU", on_hand=0)                   # hết tồn nhưng có nhãn → vẫn đăng được
    prod(3, "HET", on_hand=0)                                               # hết tồn, không nhãn → không đăng
    prod(4, "DATE")
    prod(5, "HOT")
    prod(6, "QUA", name="Hàng tặng kèm")                                    # hàng tặng → bỏ
    with db.cursor() as con:
        con.execute("INSERT INTO product_batches(batch_id,product_id,batch_name,expire_date,on_hand,branch_id) VALUES(1,4,'L1','2027-03-01',5,1)")
        con.execute("INSERT INTO invoices(id,code,purchase_date,status) VALUES(1,'HD1','2026-12-05T10:00:00',1)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_id,product_code,quantity,sub_total) VALUES(1,1,5,'HOT',30,1)")
    tags = {p["code"]: p["tags"] for p in dangbai.products()}
    assert tags["MOI"] == ["docquyen", "moi"] and tags["TON"] == ["tonlau"] and tags["DATE"] == ["candate"] and tags["HOT"] == ["hot"]
    assert "QUA" not in tags
    assert {p["code"] for p in dangbai.pool(dangbai.products(), "")} == {"MOI", "TON", "DATE", "HOT"}
    with db.cursor() as con:                                                # nhãn thêm tay + tắt đăng
        con.execute("INSERT INTO fbp_products(code,tags,off) VALUES('HET','hot',0), ('HOT','',1)")
    codes = {p["code"] for p in dangbai.pool(dangbai.products(), "")}
    assert "HET" in codes and "HOT" not in codes


def test_khong_lap_san_pham_7_ngay(client):
    prod(1, "A")
    prod(2, "B")
    page("p1", slots="09:00")
    dangbai.plan_day("2026-12-12")
    first = posts()[0]["product"]
    dangbai.plan_day("2026-12-13")
    assert posts(d="2026-12-13")[0]["product"] != first
    with db.cursor() as con:
        con.execute("UPDATE products SET is_active=0 WHERE code<>?", (first,))
    r = dangbai.plan_day("2026-12-14")
    assert r["created"] == 0 and "không còn sản phẩm" in r["items"][0]["note"]


def test_quyen_duyet_theo_team_va_page(shop):
    c = login(shop, "lead1")
    assert c.post(f"/api/dangbai/posts/{pid('an')}/approve").status_code == 200
    assert c.post(f"/api/dangbai/posts/{pid('cuong')}/approve").status_code == 404     # sale team khác: không thấy bài
    assert c.post(f"/api/dangbai/posts/{pid('p1')}/approve").status_code == 200        # có tên trong người duyệt page
    assert c.post(f"/api/dangbai/posts/{pid('p2')}/approve").status_code == 404
    seen = {p["target"] for p in c.get(f"/api/dangbai/posts?from={DAY}&to={DAY}").json()["posts"]}
    assert seen == {"an", "binh", "p1"}
    r = c.post("/api/dangbai/posts/approve", json={"ids": [pid("binh"), pid("cuong", 1)]}).json()
    assert r["ok"] == 1 and len(r["errors"]) == 1
    res = c.post("/api/dangbai/plan", json={"d": DAY, "force": True}).json()            # chỉ soạn cho nơi mình phụ trách
    assert {x["who"] for x in res["items"]} <= {"Page p1", "an", "binh"}
    assert c.get("/api/dangbai/setup").status_code == 403
    c2 = login(shop, "lead2")
    assert c2.post(f"/api/dangbai/posts/{pid('cuong')}/approve").status_code == 200


def test_sale_chi_thay_va_sua_bai_cua_minh(shop):
    c = login(shop, "an")
    h = c.get("/api/dangbai").json()
    assert not h["staff"] and h["me"]["in"]
    got = c.get(f"/api/dangbai/posts?from={DAY}&to={DAY}").json()["posts"]
    assert got and {p["target"] for p in got} == {"an"}
    assert c.post(f"/api/dangbai/posts/{pid('an')}/approve").status_code == 403
    assert c.post(f"/api/dangbai/posts/{pid('p1')}/approve").status_code == 404
    assert c.post("/api/dangbai/plan", json={"d": DAY}).status_code == 403
    assert c.get("/api/dangbai/products").status_code == 403
    j = pid("an", 1)
    assert c.put(f"/api/dangbai/posts/{j}", json={"text": "Bài tự viết", "at": f"{DAY}T17:00"}).status_code == 200
    p = posts(id=j)[0]
    assert p["text"] == "Bài tự viết" and p["at"] == f"{DAY}T17:00" and p["status"] == "draft"
    r = c.post("/api/dangbai/posts", json={"kind": "page", "target": "p1", "at": f"{DAY}T11:00", "text": "Thêm"})
    assert posts(id=r.json()["id"])[0]["kind"] == "group" and posts(id=r.json()["id"])[0]["target"] == "an"
    assert c.put("/api/dangbai/me", json={"signature": "SĐT 09", "groups": "https://fb.com/groups/1"}).status_code == 200
    assert db.one("SELECT signature FROM fbp_people WHERE username='an'")["signature"] == "SĐT 09"


def test_sale_bao_da_dang_va_thong_ke(shop, admin):
    i = pid("an")
    admin.post(f"/api/dangbai/posts/{i}/approve")
    c = login(shop, "an")
    assert c.post(f"/api/dangbai/posts/{i}/done", json={"link": "chưa có"}).status_code == 400
    assert c.post(f"/api/dangbai/posts/{pid('an', 1)}/done", json={"link": "https://fb.com/x"}).status_code == 400   # chưa duyệt
    assert c.post(f"/api/dangbai/posts/{i}/done", json={"link": "https://www.facebook.com/groups/1/posts/2"}).status_code == 200
    assert posts(id=i)[0]["status"] == "posted"
    st = c.get(f"/api/dangbai/stats?from={DAY}&to={DAY}").json()
    assert st["sales"] == [{"who": "an", "total": 2, "posted": 1, "missed": 0, "draft": 1}] and st["pages"] == []
    full = login(shop, "admin", "admin-test").get(f"/api/dangbai/stats?from={DAY}&to={DAY}").json()
    assert len(full["sales"]) == 3 and len(full["pages"]) == 2


def test_tu_dang_fanpage_dung_gio(shop, admin, monkeypatch):
    sent = []
    monkeypatch.setattr(dangbai, "fb_publish", lambda pg, text, imgs: sent.append((pg["page_id"], imgs)) or ("111_222", "https://fb.com/111_222"))
    i = pid("p1")
    admin.post(f"/api/dangbai/posts/{i}/approve")
    at = datetime.fromisoformat(posts(id=i)[0]["at"])
    assert dangbai.publish_due(at - timedelta(minutes=1)) == 0
    assert dangbai.publish_due(at) == 1
    p = posts(id=i)[0]
    assert p["status"] == "posted" and p["fb_id"] == "111_222" and p["link"] == "https://fb.com/111_222" and sent[0][1]
    assert dangbai.publish_due(at) == 0                                     # không đăng lại


def test_dang_loi_bao_nguoi_duyet_va_qua_gio(shop, admin, monkeypatch, clock):
    def boom(*a):
        raise dangbai.FBError("Token Facebook hết hạn")
    monkeypatch.setattr(dangbai, "fb_publish", boom)
    i, j = pid("p1"), pid("p1", 1)
    for x in (i, j):
        admin.post(f"/api/dangbai/posts/{x}/approve")
    dangbai.publish_due(datetime.fromisoformat(posts(id=i)[0]["at"]))
    assert posts(id=i)[0]["status"] == "failed" and "hết hạn" in posts(id=i)[0]["error"]
    n = db.rows("SELECT username FROM notifications WHERE area='dangbai'")
    assert {r["username"] for r in n} == {"lead1"}
    dangbai.publish_due(datetime.fromisoformat(posts(id=j)[0]["at"]) + timedelta(hours=4))   # máy chủ tắt quá 3 tiếng
    assert posts(id=j)[0]["status"] == "failed" and "Quá giờ" in posts(id=j)[0]["error"]
    clock.set(datetime(2026, 12, 12, 14, 0))
    r = admin.post(f"/api/dangbai/posts/{i}/approve")                      # giờ đã qua → phải sửa giờ hoặc Đăng ngay
    assert r.status_code == 400 and "Giờ đăng đã qua" in r.json()["detail"]


def test_nhac_sale_toi_gio(shop, admin):
    i = pid("an")
    admin.post(f"/api/dangbai/posts/{i}/approve")
    at = datetime.fromisoformat(posts(id=i)[0]["at"])
    assert dangbai.remind_due(at) == 1
    n = db.rows("SELECT username, text, link FROM notifications WHERE area='dangbai'")
    assert n and n[0]["username"] == "an" and "Tới giờ đăng bài nhóm" in n[0]["text"] and n[0]["link"] == "#dangbai"
    assert dangbai.remind_due(at) == 0                                      # chỉ nhắc một lần


def test_tu_soan_16h_cho_ngay_mai(client):
    prod(1, "A")
    page("p1", slots="09:00", approvers="lead1")
    add_user("lead1", role="lead")
    assert dangbai.auto_plan(datetime(2026, 12, 11, 15, 0)) is None
    r = dangbai.auto_plan(datetime(2026, 12, 11, 16, 0))
    assert r["created"] == 1 and posts()[0]["d"] == "2026-12-12"
    assert db.one("SELECT username FROM notifications WHERE area='dangbai'")["username"] == "lead1"
    assert dangbai.auto_plan(datetime(2026, 12, 11, 18, 0)) is None         # một lần mỗi ngày
    db.set_meta("fbp_cfg", json.dumps({"days_off": "7"}))                   # 13/12/2026 là Chủ nhật
    assert dangbai.auto_plan(datetime(2026, 12, 12, 16, 0)) is None


def test_ai_soan_bai_va_loi_dung_bai_mau(client, monkeypatch):
    from app import ai
    calls = []

    def fake(system, text, schema, max_tokens=16000):
        calls.append(text)
        codes = [x["code"] for x in json.loads(text.split("(JSON):\n", 1)[1])]
        return {"posts": [{"code": c, "text": f"Bài AI {c}"} for c in codes]}, "m", 1, 1
    monkeypatch.setattr(ai, "structured", fake)
    db.set_meta("ai_key", "sk-test")
    prod(1, "A")
    prod(2, "B")
    page("p1", slots="09:00,20:00", footer="Hotline")
    dangbai.plan_day(DAY)
    assert all(p["ai"] == 1 and p["text"].startswith("Bài AI") and p["text"].endswith("Hotline") for p in posts())
    assert "gia_ban_le" not in calls[0] and "KHÔNG bịa" not in calls[0]
    monkeypatch.setattr(ai, "structured", lambda *a, **k: (_ for _ in ()).throw(HTTPException(502, "Claude từ chối yêu cầu")))
    page("p2", slots="10:00")
    r = dangbai.plan_day(DAY)
    assert any("AI lỗi" in x["note"] for x in r["items"]) and posts(target="p2")[0]["ai"] == 0


def test_ban_thu_khong_goi_facebook(shop, admin, monkeypatch):
    monkeypatch.setattr(config, "TEST_MODE", True)
    monkeypatch.setattr(dangbai.httpx, "request", lambda *a, **k: pytest.fail("bản thử không được gọi Facebook"))
    with pytest.raises(dangbai.FBError, match="Bản thử"):
        dangbai._fb("GET", "me")
    r = admin.post(f"/api/dangbai/posts/{pid('p2')}/publish")
    assert r.status_code == 200 and "Bản thử" in r.json()["note"] and posts(id=pid("p2"))[0]["status"] == "posted"


def test_facebook_nhieu_anh_va_ket_noi(client, admin, monkeypatch):
    calls = []

    def fake(method, path, data=None, files=None, params=None):
        calls.append((method, path, data, params))
        if path == "oauth/access_token":
            return {"access_token": "LONG"}
        if path == "me/accounts":
            return {"data": [{"id": "999", "name": "Fanpage A", "access_token": "PAGE-TOK", "tasks": ["CREATE_CONTENT"]}]}
        if path.endswith("/photos"):
            return {"id": f"ph{len(calls)}"}
        if path.endswith("/feed"):
            return {"id": "999_1"}
        return {"permalink_url": "https://facebook.com/999/posts/1"}
    monkeypatch.setattr(dangbai, "_fb", fake)
    r = admin.post("/api/dangbai/fb/connect", json={"app_id": "1", "app_secret": "S", "user_token": "SHORT"})
    assert r.status_code == 200 and r.json()["pages"][0]["name"] == "Fanpage A"
    s = admin.get("/api/dangbai/setup").json()
    assert s["pages"][0]["page_id"] == "999" and "PAGE-TOK" not in json.dumps(s) and "LONG" not in json.dumps(s) and '"S"' not in json.dumps(s)
    calls.clear()
    pid_, link = dangbai.fb_publish({"page_id": "999", "token": "PAGE-TOK"}, "Xin chào", ["https://a/1.jpg", "https://a/2.jpg"])
    assert pid_ == "999_1" and link == "https://facebook.com/999/posts/1"
    assert [c[2].get("published") for c in calls[:2]] == ["false", "false"]
    assert json.loads(calls[2][2]["attached_media[1]"]) == {"media_fbid": "ph2"}


def test_cai_dat_va_nguoi_dang(admin):
    add_user("an", sale_name="An")
    assert admin.put("/api/dangbai/setup/people", json={"username": "an", "in": True, "slots": "9h, 14:30", "signature": "Zalo"}).status_code == 200
    assert db.one("SELECT slots FROM fbp_people WHERE username='an'")["slots"] == "09:00,14:30"
    assert admin.put("/api/dangbai/setup/cfg", json={"draft_hour": 30, "days_off": "79x", "group_approve": False}).status_code == 200
    c = dangbai.cfg()
    assert c["draft_hour"] == 23 and c["days_off"] == "7" and c["group_approve"] == 0
    prod(1, "A")
    dangbai.plan_day(DAY)
    assert posts(target="an")[0]["status"] == "approved"                    # tắt duyệt bài nhóm → sale nhận bài ngay


def test_trang_moi_cho_nhom_quyen(client):
    pages = {r["code"]: json.loads(r["pages"]) for r in db.rows("SELECT code, pages FROM roles")}
    assert all("dangbai" in pages[c] for c in ("bgd", "lead", "sale", "mkt"))
    assert "dangbai" not in pages["kho"] and db.get_meta("dangbai_page_v1") == "1"


def test_giao_dien_trang_dang_bai():
    src = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text(encoding="utf-8")
    line = lambda s: next(x for x in src.splitlines() if x.startswith(s))   # noqa: E731
    assert "['dangbai','Đăng bài','megaphone']" in line("const PAGES=") and "['Mạng xã hội','zalo dangbai']" in line("const NAV_GROUPS=")
    assert " dangbai " not in line("const NAV_GROUPS=")                     # Đăng bài chuyển sang nhóm Mạng xã hội (cùng Zalo sale)
    assert "dangbai:'#" in line("const PAGE_COLOR=") and re.search(r"\{[^{}]*\bdangbai\b[^{}]*\}\[state\.page\]", src)
    assert "dangbai:['dangbai']" in src and "dangbai:'#dangbai'" in src
    a = src.index("// Đăng bài (app/dangbai.py)")
    code = src[a:src.index("// Đào tạo (app/training.py)", a)]
    assert not re.search(r"location\.reload|setInterval", code)            # không tự tải lại / vẽ lại trang
    assert 'rel="noopener noreferrer"' in code and "Chép nội dung" in code
