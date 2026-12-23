"""Thưởng chiến dịch: người phụ trách theo tài khoản CRM. Tên gõ tay nhập từ sheet (viết hoa, có "Sale" / "TL" / "KT"
ở đầu) được gợi ý đúng tài khoản và đổi một lần cho mọi dòng. Tên người / khách giả."""
from app import campaign, db

from conftest import add_user, login


def _seed():
    add_user("sale.mai", role="sale", dept="SALE", sale_name="Mai Bé", display_name="Mai Bé")
    add_user("sale.mai2", role="sale", dept="SALE", sale_name="Mai Lý", display_name="Mai Lý")
    add_user("tl.mai", role="lead", dept="SALE", sale_name="Mai Trưởng", display_name="Trần Mai")
    add_user("kt.tam", role="accountant", dept="KT", display_name="Tâm")
    add_user("kho.tam", role="kho", dept="KHO", display_name="Tâm Kho")
    with db.cursor() as con:
        rows = (("Khách Một", "MAI BÉ"), ("Khách Hai", "Sale Mai bé"), ("Khách Ba", "TL MAI"), ("Khách Bốn", "KT TÂM"),
                ("Khách Năm", "MAI"), ("Khách Sáu", "Mai Bé"), ("Khách Sáu", "Mai Bé"))
        for grp, owner in rows:
            con.execute("""INSERT INTO campaign_entries(grp,stt,customer_code,program,start_at,owner)
                           VALUES(?,1,'KH1','DER','2026-08-01 03:00:00',?)""", (grp, owner))


def test_goi_y_tai_khoan_cho_ten_go_tay(admin):
    _seed()
    d = admin.get("/api/campaign/owners").json()
    assert "Mai Bé" in [a["name"] for a in d["accounts"]]
    got = {o["owner"]: (o["ok"], o["suggest"], o["n"]) for o in d["owners"]}
    assert got["Mai Bé"] == (True, "Mai Bé", 1)                     # đã đúng tên tài khoản
    assert got["MAI BÉ"] == (False, "Mai Bé", 1)                    # khác hoa / thường
    assert got["Sale Mai bé"] == (False, "Mai Bé", 1)               # bỏ chữ "Sale" ở đầu
    assert got["TL MAI"][1] == "Trần Mai"                           # TL = trưởng nhóm tên Mai
    assert got["KT TÂM"][1] == "Tâm"                                # KT = phòng kế toán
    assert got["MAI"][1] == ""                                      # nhiều người tên Mai: để người dùng chọn


def test_doi_ten_moi_dong_va_cap_nhat_sheet(admin, monkeypatch):
    _seed()
    calls = []
    monkeypatch.setattr(campaign, "schedule_export", lambda by="": calls.append(by) or True)
    r = admin.post("/api/campaign/owners", json={"map": {"MAI BÉ": "Mai Bé", "Sale Mai bé": "Mai Bé", "TL MAI": "Trần Mai"}})
    assert r.status_code == 200 and r.json()["rows"] == 3 and r.json()["sheet"] is True
    assert len(calls) == 1                                           # file Google Sheet thưởng chiến dịch của CRM tự cập nhật
    own = {r["grp"]: r["owner"] for r in db.rows("SELECT grp, owner FROM campaign_entries")}
    assert own["Khách Một"] == own["Khách Hai"] == "Mai Bé" and own["Khách Ba"] == "Trần Mai"
    assert own["Khách Năm"] == "MAI"                                 # không chọn thì giữ nguyên
    g = {x["grp"]: x["owner"] for x in admin.get("/api/campaign").json()["groups"]}
    assert g["Khách Hai"] == "Mai Bé"
    assert admin.post("/api/campaign/owners", json={"map": {"MAI": "Không Có Ai"}}).status_code == 400


def test_sale_khong_doi_duoc(client):
    _seed()
    login(client, "sale.mai")
    assert client.get("/api/campaign/owners").status_code == 403
    assert client.post("/api/campaign/owners", json={"map": {"MAI": "Mai Bé"}}).status_code == 403


def test_tu_do_sheet_bao_xong_khong_bao_loi(admin, monkeypatch):
    """File xuất trả về số tab (số nguyên): trước đây gọi len() trên số → báo lỗi dù file đã cập nhật xong."""
    import json
    from app import campaign_export
    monkeypatch.setattr(campaign_export, "run", lambda *a, **k: {"url": "x", "tabs": 57})
    campaign._run_export()
    st = json.loads(db.get_meta("campaign_auto"))
    assert st["state"] == "ok" and st["tabs"] == 57
