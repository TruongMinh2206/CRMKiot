"""Ra mắt sản phẩm (app/launch.py): tạo từ khung mẫu theo ngày D, đổi ngày D, phụ thuộc + chuông bàn giao, nhắc theo mốc, quyền từng API,
phạm vi xem, tệp, Việc cần làm, khung mẫu / cài đặt vai có rev, nâng cấp quyền một lần. Tên giả; hôm nay 11/12/2026 (đồng hồ giả của conftest)."""
import base64
import io
import json
import zipfile
from datetime import date, datetime, timedelta

import pytest

from app import ai, ai_view, backup, config, db, files, launch, live, main_auth, notify
from app.main_auth import pages_for, resolve

from conftest import add_user, login

D, D0 = "2027-03-11", date(2027, 3, 11)          # hôm nay 11/12/2026 = đúng D-90
TEN = "Son Mùa Xuân"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
VAI = {"TM": "tm", "KD": "kd", "QT": "qt", "BGD": "sep", "MKT": "mk"}


def han(off):
    return (D0 + timedelta(days=off)).isoformat()


@pytest.fixture()
def ra(client):
    """sep: Ban giám đốc (có quyền tạo, vai BGĐ); tm: Thu mua; kd: Kinh doanh (người điều phối); qt: Quà tặng; mk: Marketing;
    ngoai: có trang nhưng không thuộc lần ra mắt nào; khong: nhóm không có trang Ra mắt sản phẩm."""
    add_user("sep", "bgd", "BGD", display_name="Sếp Thử")
    add_user("tm", "kho", "TM", display_name="Thu Mua Thử")
    add_user("kd", "lead", "SALE", display_name="Kinh Doanh Thử")
    add_user("qt", "kho", "KHO", display_name="Quà Tặng Thử")
    add_user("mk", "mkt", "MKT", display_name="Marketing Thử")
    add_user("ngoai", "hcns", "HCNS", display_name="Người Ngoài")
    with db.cursor() as con:
        con.execute("""INSERT INTO roles(code,name,pages,scope,perms) VALUES('trong','Không trang','["events"]','own','[]')""")
    add_user("khong", "trong", "KT", display_name="Không Có Trang")
    c = login(client, "sep")
    f = c.get("/api/launch/frame").json()
    r = c.post("/api/launch/roles", json={"rev": f["roles_rev"], "roles": [{**x, "user": VAI[x["code"]]} for x in f["roles"]]})
    assert r.status_code == 200, r.text
    return c


def tao(c, name=TEN, d=D, sp=("Son Đỏ", "Son Cam"), **kw):
    r = c.post("/api/launch", json={"name": name, "d": d, "products": [{"name": s} for s in sp], **kw})
    assert r.status_code == 200 and r.json()["ok"], r.text
    return r.json()["id"]


def xem(c, lid):
    r = c.get(f"/api/launch/{lid}")
    assert r.status_code == 200, r.text
    return r.json()


def viec(c, lid, code):
    return next(t for t in xem(c, lid)["tasks"] if t["code"] == code)


def lam(c, who, lid, code, force=True):
    t = viec(login(c, who), lid, code)
    return c.post(f"/api/launch/{lid}/task/{t['id']}/done", json={"force": force} if force else {})


def chuong(c, who):
    return [(r["text"], r["link"]) for r in login(c, who).get("/api/notif").json()["rows"]]


def nhac(y, m, d, h=9):
    return launch.remind(datetime(y, m, d, h, 0))


def nop(c, lid, kind, data=PNG, mime="image/png", name="anh.png", **kw):
    return c.post(f"/api/launch/{lid}/file", json={"kind": kind, "mime": mime, "name": name, "data": base64.b64encode(data).decode(), **kw})


def office(top="xl"):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(f"{top}/workbook.xml" if top == "xl" else f"{top}/document.xml", "<x/>")
    return b.getvalue()


# ---------------------------------------------------------------- khung mặc định, tạo lần ra mắt

def test_khung_mac_dinh_dung_bang_da_chot():
    F = {t["code"]: t for t in launch.default_frame()}
    assert list(F) == ["r90", "r75", "t60a", "t60b", "t60c", "t60d", "t45a", "t45b", "t45c", "t30a", "t30b", "t30c", "t15", "d0"]
    assert {k: (t["ms"], t["start"], t["off"], t["role"], t["kind"]) for k, t in F.items()} == {
        "r90": (-90, None, -90, "TM", "remind"), "r75": (-75, None, -75, "TM", "remind"), "t60a": (-60, -90, -60, "TM", "task"),
        "t60b": (-60, -60, -58, "KD", "task"), "t60c": (-60, -60, -58, "KD", "task"), "t60d": (-60, -60, -58, "KD", "task"),
        "t45a": (-45, -58, -45, "QT", "task"), "t45b": (-45, -58, -45, "BGD", "task"), "t45c": (-45, -45, -43, "KD", "task"),
        "t30a": (-30, -43, -30, "MKT", "task"), "t30b": (-30, -45, -30, "QT", "task"), "t30c": (-30, -30, -1, "MKT", "task"),
        "t15": (-15, -30, -15, "KD", "task"), "d0": (0, None, 0, "", "ms")}
    assert {k: t["deps"] for k, t in F.items() if t["deps"]} == {
        "t60b": ["t60a"], "t60c": ["t60a"], "t60d": ["t60a"], "t45a": ["t60c"], "t45b": ["t60d"], "t45c": ["t45a", "t45b"],
        "t30a": ["t45c"], "t30b": ["t45a"], "t30c": ["t30a"], "t15": ["t45c"]}
    assert {k: t["need"] for k, t in F.items() if t["need"]} == {"t60a": ["cb", "tk", "tp"], "t60b": ["anh"], "t45b": ["ct"], "t30a": ["banner", "tt"]}
    assert [r["code"] for r in launch.default_roles()] == ["TM", "KD", "QT", "BGD", "MKT"] and all(r["user"] == "" for r in launch.default_roles())


def test_tao_tu_khung_han_dung_theo_ngay_d(ra):
    p = ra.get(f"/api/launch/preview?d={D}").json()
    assert [(m["label"], m["date"]) for m in p["milestones"]] == [("D-90", "2026-12-11"), ("D-75", "2026-12-26"), ("D-60", "2027-01-10"),
                                                                  ("D-45", "2027-01-25"), ("D-30", "2027-02-09"), ("D-15", "2027-02-24"), ("D", D)]
    assert p["late"] == 0 and p["message"] == ""
    lid = tao(ra)
    x = xem(ra, lid)
    T = {t["code"]: t for t in x["tasks"]}
    assert len(T) == 14 and x["launch"]["lead_user"] == "kd" and x["launch"]["status"] == "run" and x["launch"]["days_left"] == 90
    assert [p["name"] for p in x["products"]] == ["Son Đỏ", "Son Cam"]
    assert {k: (t["due"], t["owner_user"]) for k, t in T.items()} == {
        "r90": (han(-90), "tm"), "r75": (han(-75), "tm"), "t60a": (han(-60), "tm"), "t60b": (han(-58), "kd"), "t60c": (han(-58), "kd"),
        "t60d": (han(-58), "kd"), "t45a": (han(-45), "qt"), "t45b": (han(-45), "sep"), "t45c": (han(-43), "kd"), "t30a": (han(-30), "mk"),
        "t30b": (han(-30), "qt"), "t30c": (han(-1), "mk"), "t15": (han(-15), "kd"), "d0": (D, None)}
    assert T["t60a"]["start_date"] == "2026-12-11" and T["t60b"]["due_dm"] == "12/01" and T["t60b"]["off_label"] == "D-58"
    assert (T["r90"]["state"], T["d0"]["state"], T["t60a"]["state"], T["t60b"]["state"]) == ("remind", "ms", "todo", "wait")
    assert T["t60b"]["wait_on"] == [{"id": T["t60a"]["id"], "text": T["t60a"]["text"], "owner_user": "tm", "owner_name": "Thu Mua Thử"}]
    assert sorted(T["t45c"]["deps"]) == sorted([T["t45a"]["id"], T["t45b"]["id"]]) and T["t60a"]["blocks"] == 3
    assert [m["label"] for m in x["milestones"] if m["current"]] == ["D-90"] and x["current"] == -90
    assert x["summary"] == {"total": 11, "done": 0, "skip": 0, "late": 0, "soon": 0, "wait": 10, "wait_late": 0, "overdue": 0, "quiet": 0, "pct": 0}
    assert [(m["product"], m["kinds"]) for m in T["t60a"]["missing"]] == [("Son Đỏ", ["cb", "tk", "tp"]), ("Son Cam", ["cb", "tk", "tp"])]
    # người được giao nhận một chuông (người tạo — cũng là vai BGĐ — không tự báo mình)
    (a, link), = chuong(ra, "tm")
    assert "Bạn được giao 1 việc" in a and TEN in a and "hạn 10/01" in a and "D-90 (11/12), D-75 (26/12)" in a and link == f"#launch?id={lid}&task={T['t60a']['id']}"
    (a, link), = chuong(ra, "kd")
    assert "Bạn được giao 5 việc" in a and "và 2 việc nữa" in a and link == f"#launch?id={lid}" and len(a) < 500
    assert len(chuong(ra, "qt")) == len(chuong(ra, "mk")) == 1 and chuong(ra, "sep") == []
    L = login(ra, "sep").get("/api/launch").json()
    assert [(r["id"], r["products"], r["total"], r["done"], r["next"]["label"]) for r in L["rows"]] == [(lid, 2, 11, 0, "D-90")]
    assert L["counts"] == {"run": 1, "done": 0, "stop": 0} and L["can_create"] is True


MUON = "1 việc có hạn đã qua — hiện là trễ nhưng CRM không nhắc. Sau khi {}: đánh xong / bỏ qua, hoặc đặt hạn mới để CRM nhắc."


def test_tao_muon_viec_qua_han_hien_tre_nhung_khong_nhac(ra):
    r = ra.post("/api/launch", json={"name": "Ra gấp", "d": "2027-02-08", "products": ["Son A"]})     # D-60 = 10/12/2026: đã qua
    j = r.json()
    assert r.status_code == 200 and j["ok"] is False and j["confirm"] is True and j["late"] == 1 and j["late_tasks"][0].startswith("Nộp hồ sơ")
    assert j["message"] == MUON.format("tạo") and db.one("SELECT COUNT(*) n FROM launches")["n"] == 0
    assert ra.get("/api/launch/preview?d=2027-02-08").json()["message"] == MUON.format("tạo")
    lid = tao(ra, "Ra gấp", "2027-02-08", ("Son A",), force=True)
    t = viec(ra, lid, "t60a")
    assert (t["state"], t["quiet"], t["days_left"], t["overdue"]) == ("late", True, -1, True)     # vẫn hiện trễ (đỏ, đếm là trễ)
    assert db.one("SELECT told FROM launch_tasks WHERE id=?", (t["id"],))["told"] == "old:2026-12-10"
    x = xem(ra, lid)
    assert (x["summary"]["late"], x["summary"]["quiet"]) == (1, 1)
    assert any("1 việc có hạn đã qua lúc tạo — hiện trễ, CRM không nhắc" in g["content"] for g in x["log"])
    assert [r["late"] for r in ra.get("/api/launch").json()["rows"] if r["id"] == lid] == [1]
    assert "(đã trễ hạn 10/12)" in chuong(ra, "tm")[0][0]
    assert nhac(2026, 12, 11) == 0 and nhac(2026, 12, 12) == 0 and nhac(2026, 12, 15) == 0     # không nhắc trễ; việc sau đang chờ
    c = login(ra, "kd")                                                                   # đổi người: vẫn không nhắc trễ
    assert c.post(f"/api/launch/{lid}/task", json={"id": t["id"], "owner_user": "mk"}).status_code == 200
    assert viec(c, lid, "t60a")["quiet"] is True and nhac(2026, 12, 16) == 0
    assert "Bạn được giao 1 việc" in chuong(ra, "mk")[0][0]
    c = login(ra, "kd")                                                                   # đặt hạn mới: nhắc bình thường theo hạn mới
    assert c.post(f"/api/launch/{lid}/task", json={"id": t["id"], "off": -57}).status_code == 200      # 13/12
    assert db.one("SELECT told FROM launch_tasks WHERE id=?", (t["id"],))["told"] is None
    assert nhac(2026, 12, 12) == 1 and "(13/12, còn 1 ngày)" in chuong(ra, "mk")[0][0]
    assert nhac(2026, 12, 14) == 3                                                        # trễ sau khi đặt hạn mới: người làm + điều phối + Sếp
    assert viec(login(ra, "sep"), lid, "t60a")["quiet"] is False


def test_doi_ngay_d_lam_viec_qua_han_thi_hoi_lai_va_khong_nhac(ra):
    lid = tao(ra)
    c = login(ra, "kd")
    rev = xem(c, lid)["launch"]["rev"]
    p = c.get(f"/api/launch/preview?d=2027-02-08&id={lid}").json()
    assert (p["late"], p["message"]) == (1, MUON.format("đổi ngày")) and [m["date"] for m in p["milestones"]][:2] == ["2026-11-10", "2026-11-25"]
    assert login(ra, "ngoai").get(f"/api/launch/preview?d=2027-02-08&id={lid}").status_code == 404
    c = login(ra, "kd")
    r = c.post(f"/api/launch/{lid}", json={"rev": rev, "d": "2027-02-08"})
    assert r.status_code == 200 and r.json() == {"ok": False, "confirm": True, "late": 1, "late_tasks": [launch._short(viec(c, lid, "t60a")["text"], 80)],
                                                 "message": MUON.format("đổi ngày")}
    assert (xem(c, lid)["launch"]["d"], xem(c, lid)["launch"]["rev"]) == (D, rev)                # chưa ghi gì
    assert c.post(f"/api/launch/{lid}", json={"rev": rev, "d": "2027-02-08", "force": True}).json() == {"ok": True, "rev": rev + 1}
    t = viec(c, lid, "t60a")
    assert (t["state"], t["quiet"], t["due"]) == ("late", True, "2026-12-10") and viec(c, lid, "t60b")["quiet"] is False
    assert any("1 việc có hạn đã qua — hiện trễ, CRM không nhắc" in g["content"] for g in xem(c, lid)["log"])
    assert nhac(2026, 12, 11) == 0 and nhac(2026, 12, 13) == 0
    assert c.post(f"/api/launch/{lid}", json={"rev": rev + 1, "roles": {"TM": "qt"}}).status_code == 200   # đổi vai: người mới, vẫn không nhắc trễ
    t = viec(c, lid, "t60a")
    assert (t["owner_user"], t["quiet"]) == ("qt", True) and nhac(2026, 12, 14) == 0
    lam(ra, "qt", lid, "t60a")                                                            # t60b/c/d (hạn 12/12) trễ SAU khi đổi ngày: nhắc như thường
    assert nhac(2026, 12, 14) == 2                                                        # Kinh doanh (làm + điều phối: một tin) + Sếp
    c = login(ra, "kd")                                                                   # đổi ngày lần nữa (sớm hơn): t60b/c/d hạn 09/12 — đã qua
    assert c.post(f"/api/launch/{lid}", json={"rev": rev + 2, "d": "2027-02-05"}).json()["late"] == 3
    assert c.post(f"/api/launch/{lid}", json={"rev": rev + 2, "d": "2027-02-05", "force": True}).json()["ok"] is True
    assert {t["code"] for t in xem(c, lid)["tasks"] if t["quiet"]} == {"t60b", "t60c", "t60d"}
    assert nhac(2026, 12, 15) == 0


def test_tao_sai_du_lieu(ra):
    for sai in ({"name": "", "d": D}, {"name": "X", "d": "11/03/2027"}, {"name": "X", "d": "2040-01-01"}, {"name": "X", "d": D, "products": ["A", "a"]},
                {"name": "X", "d": D, "roles": {"TM": "khong"}}, {"name": "X", "d": D, "lead_user": "khongco"}):
        assert ra.post("/api/launch", json=sai).status_code == 400, sai


def test_doi_ngay_d_han_doi_theo_viec_xong_giu_nguyen(ra):
    lid = tao(ra)
    assert lam(ra, "tm", lid, "t60a").json() == {"ok": True}
    c = login(ra, "sep")
    rev = xem(c, lid)["launch"]["rev"]
    r = c.post(f"/api/launch/{lid}", json={"rev": rev, "d": "2027-03-21"})
    assert r.status_code == 200 and r.json()["rev"] == rev + 1
    T = {t["code"]: t for t in xem(c, lid)["tasks"]}
    assert T["t60a"]["status"] == "done" and T["t60b"]["due"] == "2027-01-22" and T["d0"]["due"] == "2027-03-21" and T["t60b"]["state"] == "todo"
    assert any("Đổi ngày ra mắt 11/03/2027 → 21/03/2027" in g["content"] for g in xem(c, lid)["log"])
    a = chuong(ra, "kd")[0][0]
    assert "đổi ngày ra mắt 11/03/2027 → 21/03/2027" in a and "hạn 22/01" in a
    assert "đổi ngày" not in " ".join(x for x, _ in chuong(ra, "tm"))                 # việc của Thu mua đã xong: không báo
    assert login(ra, "sep").post(f"/api/launch/{lid}", json={"rev": rev, "name": "Tên khác"}).status_code == 409   # rev cũ: không ghi đè
    assert xem(ra, lid)["launch"]["name"] == TEN


def test_doi_tai_khoan_vai_chuyen_viec_chua_xong(ra):
    lid = tao(ra)
    lam(ra, "qt", lid, "t45a")                                                             # việc đã xong của Quà tặng giữ người cũ
    c = login(ra, "sep")
    assert c.post(f"/api/launch/{lid}", json={"rev": xem(c, lid)["launch"]["rev"], "roles": {"QT": "mk"}}).status_code == 200
    T = {t["code"]: t for t in xem(c, lid)["tasks"]}
    assert (T["t45a"]["owner_user"], T["t30b"]["owner_user"]) == ("qt", "mk")
    assert {r["code"]: r["user"] for r in xem(c, lid)["launch"]["roles"]}["QT"] == "mk"
    a = chuong(ra, "mk")[0][0]
    assert "Bạn được giao 1 việc" in a and "Quà tặng về đủ" in a


# ---------------------------------------------------------------- phụ thuộc, bàn giao, thiếu tệp

def test_thieu_tep_hoi_lai_roi_ban_giao(ra):
    lid = tao(ra)
    x = xem(ra, lid)
    sp = {p["name"]: p["id"] for p in x["products"]}
    t60a = viec(ra, lid, "t60a")["id"]
    r = lam(ra, "tm", lid, "t60a", force=False).json()
    assert r["ok"] is False and r["confirm"] and r["message"].startswith("Còn thiếu: Son Đỏ: hồ sơ công bố, bảng thiết kế, bảng thành phần; Son Cam:")
    assert r["message"].endswith("— vẫn đánh xong?") and viec(ra, lid, "t60a")["status"] == "todo"
    for k in ("cb", "tk", "tp"):
        assert nop(ra, lid, k, product_id=sp["Son Đỏ"], task_id=t60a).status_code == 200
    for k in ("cb", "tk"):
        assert nop(ra, lid, k, product_id=sp["Son Cam"], task_id=t60a).status_code == 200
    assert [m["kinds"] for m in viec(ra, lid, "t60a")["missing"]] == [["tp"]]
    assert nop(ra, lid, "tp", task_id=t60a).status_code == 200                              # bảng thành phần chung cả lần: đủ cho mọi sản phẩm
    assert viec(ra, lid, "t60a")["missing"] == []
    n = len(chuong(ra, "kd"))
    assert lam(ra, "tm", lid, "t60a", force=False).json() == {"ok": True}                   # đủ tệp, không chờ ai: xong luôn
    K = chuong(ra, "kd")
    assert len(K) == n + 1
    a, link = K[0]
    assert a.startswith("Đã nhận bàn giao “Nộp hồ sơ công bố") and "(Thu Mua Thử) — tới lượt bạn: “Nhận tên sản phẩm" in a
    assert a.count("hạn 12/01") == 3 and link == f"#launch?id={lid}"
    assert viec(ra, lid, "t60b")["state"] == "todo" and viec(ra, lid, "t60b")["wait_on"] == []
    assert sum(g["kind"] == "handoff" for g in xem(ra, lid)["log"]) == 3
    assert lam(ra, "tm", lid, "t60a").status_code == 409                                  # bấm hai lần


def test_viec_cho_hai_viec_chi_ban_giao_khi_ca_hai_xong(ra):
    lid = tao(ra)
    for who, code in (("tm", "t60a"), ("kd", "t60c"), ("kd", "t60d")):
        assert lam(ra, who, lid, code).status_code == 200
    assert "tới lượt bạn: “Chốt quà tặng" in chuong(ra, "qt")[0][0] and "tới lượt bạn: “Xong chương trình bán hàng" in chuong(ra, "sep")[0][0]
    n = len(chuong(ra, "kd"))
    assert lam(ra, "qt", lid, "t45a").status_code == 200
    assert len(chuong(ra, "kd")) == n and viec(ra, lid, "t45c")["state"] == "wait"         # t45c còn chờ chương trình bán hàng của Sếp
    r = lam(ra, "sep", lid, "t45b", force=False).json()
    assert r["confirm"] and "chương trình bán hàng" in r["message"]
    assert lam(ra, "sep", lid, "t45b").status_code == 200
    a, link = chuong(ra, "kd")[0]
    # Sếp đánh xong khi còn thiếu tệp chương trình bán hàng (force) → người nhận bàn giao được nhắc, khỏi tưởng hồ sơ đã đủ
    assert a.startswith("Đã nhận bàn giao “Xong chương trình bán hàng” (Sếp Thử) — lưu ý: đánh xong khi còn thiếu tệp (")
    assert "— tới lượt bạn: “Thông báo sản phẩm" in a
    assert link == f"#launch?id={lid}&task={viec(ra, lid, 't45c')['id']}"
    assert any("khi việc trước chưa xong" in g["content"] for g in xem(ra, lid)["log"]) is False


def test_danh_xong_khi_viec_truoc_chua_xong_chi_hoi_lai(ra):
    lid = tao(ra)
    r = lam(ra, "kd", lid, "t60c", force=False).json()
    assert r["confirm"] and "Việc trước chưa xong: “Nộp hồ sơ" in r["message"] and "của Thu Mua Thử" in r["message"] and r["waiting"][0]["owner_user"] == "tm"
    assert lam(ra, "kd", lid, "t60c").status_code == 200                                  # không chặn cứng
    assert any("khi việc trước chưa xong" in g["content"] for g in xem(ra, lid)["log"])


# ---------------------------------------------------------------- nhắc theo mốc

def test_moc_nhac_dung_ngay_mot_lan_khong_gui_bu(ra):
    lid = tao(ra)
    l2 = tao(ra, "Son Mùa Hè", "2027-02-20", ("Son H",))                                   # D-90 (22/11), D-75 (07/12) đã qua lúc tạo: không gửi bù
    n = len(chuong(ra, "tm"))
    assert nhac(2026, 12, 11) == 1 and nhac(2026, 12, 11, 15) == 0 and nhac(2026, 12, 12) == 0
    a, link = chuong(ra, "tm")[0]
    assert "Mốc nhắc D-90: Chuẩn bị hồ sơ sản phẩm cho hạn D-60" in a and TEN in a and link == f"#launch?id={lid}&task={viec(ra, lid, 'r90')['id']}"
    login(ra, "kd").post(f"/api/launch/{l2}/status", json={"status": "stop"})             # lần thứ hai thôi chạy (khỏi nhắc hạn D-60 của nó)
    assert nhac(2026, 12, 26) == 1 and "Mốc nhắc D-75: Còn 15 ngày" in chuong(ra, "tm")[0][0] and nhac(2026, 12, 27) == 0
    assert len(chuong(ra, "tm")) == n + 2 and chuong(ra, "kd")[0][0].startswith("Bạn được giao")


def test_nhac_sap_toi_han_hom_nay_tre_moi_ngay(ra):
    lid = tao(ra)
    t60a = viec(ra, lid, "t60a")["id"]
    assert nhac(2027, 1, 6) == 0                                                          # còn 4 ngày
    assert nhac(2027, 1, 7, 7) == 0 and nhac(2027, 1, 7, 20) == 0                          # ngoài 8h–20h
    assert nhac(2027, 1, 7) == 1 and nhac(2027, 1, 7, 15) == 0 and nhac(2027, 1, 8) == 0
    a, link = chuong(ra, "tm")[0]
    assert "Sắp tới hạn: “Nộp hồ sơ" in a and "(10/01, còn 3 ngày)" in a and link.endswith(f"&task={t60a}")
    assert nhac(2027, 1, 9) == 0                                                          # t60b/c/d (hạn 12/01) đang chờ: không nhắc sắp tới hạn
    assert nhac(2027, 1, 10) == 1 and "Hôm nay hạn: “Nộp hồ sơ" in chuong(ra, "tm")[0][0]
    assert nhac(2027, 1, 11) == 3 and nhac(2027, 1, 11, 18) == 0                          # trễ: người làm + người điều phối + Sếp
    a = chuong(ra, "tm")[0][0]
    assert "Trễ hạn: “Nộp hồ sơ" in a and "trễ 1 ngày, đang làm chậm 3 việc sau" in a
    for who in ("kd", "sep"):
        a = chuong(ra, who)[0][0]
        assert "Việc trễ cần theo dõi: “Nộp hồ sơ" in a and "Thu Mua Thử (trễ 1 ngày, đang làm chậm 3 việc sau)" in a, who
    assert nhac(2027, 1, 12) == 3                                                         # trễ: mỗi ngày nhắc lại
    assert [x for x, _ in chuong(ra, "qt")][0].startswith("Bạn được giao") and chuong(ra, "mk")[0][0].startswith("Bạn được giao")
    assert chuong(ra, "ngoai") == []


def test_tre_trung_nguoi_thi_mot_tin(ra):
    lid = tao(ra)
    c = login(ra, "sep")
    assert c.post(f"/api/launch/{lid}", json={"rev": xem(c, lid)["launch"]["rev"], "roles": {"BGD": "kd"}}).status_code == 200   # kd vừa điều phối vừa vai BGĐ
    assert nhac(2027, 1, 11) == 2                                                         # tm + kd (một tin), Sếp không còn vai
    assert sum("Việc trễ cần theo dõi" in a for a, _ in chuong(ra, "kd")) == 1


def test_doi_ngay_d_thi_nhac_theo_han_moi(ra):
    lid = tao(ra)
    assert nhac(2027, 1, 7) == 1
    c = login(ra, "sep")
    c.post(f"/api/launch/{lid}", json={"rev": xem(c, lid)["launch"]["rev"], "d": "2027-03-16"})   # t60a: 10/01 → 15/01
    assert nhac(2027, 1, 8) == 0 and nhac(2027, 1, 12) == 1 and "(15/01, còn 3 ngày)" in chuong(ra, "tm")[0][0]


def test_dung_da_ra_mat_va_ban_thu_khong_nhac(ra, monkeypatch):
    lid = tao(ra)
    c = login(ra, "kd")
    for st in ("stop", "done"):
        assert c.post(f"/api/launch/{lid}/status", json={"status": st}).status_code == 200
        assert nhac(2027, 1, 11) == 0, st
    assert c.post(f"/api/launch/{lid}/status", json={"status": "bay"}).status_code == 400
    c.post(f"/api/launch/{lid}/status", json={"status": "run"})
    monkeypatch.setattr(config, "TEST_MODE", True)
    assert nhac(2027, 1, 11) == 0
    monkeypatch.setattr(config, "TEST_MODE", False)
    assert nhac(2027, 1, 11) == 3
    assert [g["content"] for g in xem(ra, lid)["log"] if g["kind"] == "status"][0] == "Chuyển trạng thái: Đã ra mắt → Đang chạy"


def test_viec_xong_khong_nhac_va_tai_khoan_da_khoa(ra):
    lid = tao(ra)
    lam(ra, "tm", lid, "t60a")
    assert nhac(2027, 1, 11) == 1                                                         # t60a xong: không nhắc; t60b/c/d (12/01) → kd một tin
    a = chuong(ra, "kd")[0][0]
    assert a.count("(12/01, còn 1 ngày)") == 3 and "việc nữa" not in a and "Nộp hồ sơ" not in a
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='kd'")
    assert nhac(2027, 1, 12) == 0                                                         # hôm nay hạn: người làm đã khoá → không ai nhận
    assert nhac(2027, 1, 13) == 1                                                         # trễ: chỉ Sếp nhận (người làm / điều phối đã khoá)
    a = chuong(ra, "sep")[0][0]
    assert a.count("— Kinh Doanh Thử (trễ 1 ngày") == 3 and a.count("đang làm chậm 1 việc sau") == 2 and "Việc trễ cần theo dõi" in a


# ---------------------------------------------------------------- quyền từng API, phạm vi xem

def test_quyen_tung_api(ra):
    lid = tao(ra)
    T = {t["code"]: t["id"] for t in xem(ra, lid)["tasks"]}
    k = login(ra, "khong")                                                                # không có trang: 403 mọi đường
    for path in ("/api/launch", "/api/launch/mine", "/api/launch/frame", "/api/launch/people", f"/api/launch/{lid}", f"/api/launch/preview?d={D}"):
        assert k.get(path).status_code == 403, path
    for path in ("/api/launch", f"/api/launch/{lid}/comment", f"/api/launch/{lid}/task/{T['t60a']}/done", "/api/launch/frame"):
        assert k.post(path, json={"name": "x", "d": D, "text": "x"}).status_code == 403, path
    n = login(ra, "ngoai")                                                                # có trang, không thuộc lần nào: như không có
    L = n.get("/api/launch").json()
    assert L["rows"] == [] and L["counts"] == {"run": 0, "done": 0, "stop": 0} and L["can_create"] is False and n.get("/api/launch/mine").json()["rows"] == []
    assert n.get(f"/api/launch/{lid}").status_code == 404
    assert n.post(f"/api/launch/{lid}/comment", json={"text": "xin xem"}).status_code == 404
    assert n.post(f"/api/launch/{lid}/task/{T['t60a']}/done", json={"force": True}).status_code == 404
    assert n.get("/api/launch/frame").json()["can_edit"] is False
    kd = login(ra, "kd")                                                                  # người điều phối: sửa lần của mình, không tạo / sửa khung
    assert kd.post("/api/launch", json={"name": "X", "d": D}).status_code == 403
    f = kd.get("/api/launch/frame").json()
    assert kd.post("/api/launch/frame", json={"rev": f["rev"], "tasks": f["tasks"]}).status_code == 403
    assert kd.post("/api/launch/roles", json={"rev": f["roles_rev"], "roles": f["roles"]}).status_code == 403
    assert kd.post(f"/api/launch/{lid}", json={"rev": xem(kd, lid)["launch"]["rev"], "name": "Son Mùa Xuân 2027"}).status_code == 200
    assert kd.post(f"/api/launch/{lid}/product", json={"name": "Son Hồng"}).status_code == 200
    assert kd.post(f"/api/launch/{lid}/task/{T['t30c']}/skip", json={"reason": "không chạy chiến dịch"}).status_code == 200
    assert kd.post(f"/api/launch/{lid}/delete").status_code == 403
    q = login(ra, "qt")                                                                   # người phụ trách: chỉ việc của mình
    assert xem(q, lid)["can"]["manage"] is False
    for path, b in ((f"/api/launch/{lid}", {"rev": xem(q, lid)["launch"]["rev"], "name": "X"}), (f"/api/launch/{lid}/product", {"name": "Y"}),
                    (f"/api/launch/{lid}/task", {"text": "Việc riêng", "off": -10, "role": "QT"}), (f"/api/launch/{lid}/task/{T['t45a']}/skip", {}),
                    (f"/api/launch/{lid}/status", {"status": "stop"}), (f"/api/launch/{lid}/task/{T['t60a']}/done", {"force": True}),
                    (f"/api/launch/{lid}/task/{T['t60a']}/note", {"note": "x"}), (f"/api/launch/{lid}/task/{T['t60a']}/delete", {})):
        assert q.post(path, json=b).status_code == 403, path
    assert q.post(f"/api/launch/{lid}/task/{T['t45a']}/done", json={"force": True}).status_code == 200
    assert q.post(f"/api/launch/{lid}/task/{T['t45a']}/reopen").status_code == 200
    assert q.post(f"/api/launch/{lid}/task/{T['t45a']}/note", json={"note": "Đã hỏi 3 nhà cung cấp"}).status_code == 200
    assert viec(q, lid, "t45a")["note"] == "Đã hỏi 3 nhà cung cấp" and viec(q, lid, "t45a")["can"] == {
        "done": True, "reopen": False, "skip": False, "edit": False, "note": True, "upload": True}
    assert q.post(f"/api/launch/{lid}/task/{T['t30c']}/reopen").status_code == 403         # việc bỏ qua: chỉ người điều phối mở lại
    r = q.post(f"/api/launch/{lid}/comment", json={"text": "Quà về chậm 2 ngày", "task_id": T["t45a"]})
    assert r.status_code == 200
    cid = r.json()["id"]
    a, link = chuong(ra, "kd")[0]
    assert "Quà Tặng Thử trao đổi ở việc “Chốt quà tặng" in a and "Quà về chậm 2 ngày" in a and link.endswith(f"&task={T['t45a']}")
    assert login(ra, "kd").post(f"/api/launch/{lid}/comment/{cid}/delete").status_code == 403
    assert login(ra, "qt").post(f"/api/launch/{lid}/comment/{cid}/delete").status_code == 200
    s = login(ra, "sep")                                                                  # BGĐ có quyền: sửa mọi thứ nhưng xoá hẳn chỉ quản trị
    assert s.post(f"/api/launch/{lid}/task/{T['t30c']}/reopen").status_code == 200 and s.post(f"/api/launch/{lid}/delete").status_code == 403
    a = login(ra, "admin", "admin-test")
    assert a.post(f"/api/launch/{lid}/delete").status_code == 200 and a.get(f"/api/launch/{lid}").status_code == 404
    assert db.one("SELECT COUNT(*) n FROM launch_tasks")["n"] == 0


def test_moi_api_ghi_la_post_va_get_khong_ghi(ra):
    assert {m for r in launch.router.routes for m in r.methods} == {"GET", "POST"}
    for path in ("/api/launch", "/api/launch/frame", "/api/launch/mine", "/api/launch/people", f"/api/launch/preview?d={D}"):
        assert ra.get(path).status_code == 200, path
    assert db.get_meta("launch_frame") is None                                            # xem khung mẫu không ghi khung mặc định
    lid = tao(ra)
    n = db.one("SELECT COUNT(*) n FROM launch_log")["n"]
    xem(ra, lid)
    assert db.one("SELECT COUNT(*) n FROM launch_log")["n"] == n


def test_pham_vi_xem_theo_nguoi(ra):
    lid = tao(ra)
    with db.cursor() as con:
        con.execute("UPDATE launch_tasks SET owner_user=NULL WHERE launch_id=? AND owner_user='mk'", (lid,))
        con.execute("UPDATE launches SET roles=? WHERE id=?", (json.dumps({k: v for k, v in VAI.items() if k != "MKT"}), lid))
    assert login(ra, "mk").get(f"/api/launch/{lid}").status_code == 404                  # không còn việc / vai nào: không xem được
    c = login(ra, "kd")
    t = viec(c, lid, "t30a")
    assert c.post(f"/api/launch/{lid}/task", json={"id": t["id"], "owner_user": "ngoai"}).status_code == 200
    assert login(ra, "ngoai").get(f"/api/launch/{lid}").status_code == 200                # được giao một việc: xem được cả lần
    assert [r["id"] for r in login(ra, "ngoai").get("/api/launch").json()["rows"]] == [lid]
    with db.cursor() as con:                                                              # quản trị cấp quyền tạo cho HCNS: xem mọi lần
        con.execute("UPDATE roles SET perms='[\"launch_edit\"]' WHERE code='trong'")
        con.execute("UPDATE roles SET pages='[\"launch\"]' WHERE code='trong'")
    assert login(ra, "khong").get(f"/api/launch/{lid}").status_code == 200
    assert launch.sees_all(resolve("sep")) and not launch.sees_all(resolve("kd"))


# ---------------------------------------------------------------- tệp

def test_tep_ai_nop_duoc_xoa_duoc(ra):
    lid = tao(ra)
    x = xem(ra, lid)
    sp, T = x["products"][0]["id"], {t["code"]: t["id"] for t in x["tasks"]}
    tm = login(ra, "tm")
    r = nop(tm, lid, "cb", product_id=sp, task_id=T["t60a"], name="Hồ sơ công bố.png")
    assert r.status_code == 200, r.text
    fid = r.json()["id"]
    assert nop(tm, lid, "anh", product_id=sp).status_code == 403                          # hình ảnh là việc của Kinh doanh
    assert nop(tm, lid, "anh", product_id=sp, task_id=T["t60a"]).status_code == 200        # đính kèm vào việc của mình thì được
    assert nop(tm, lid, "tk", product_id=sp).status_code == 200                           # việc của mình cần bảng thiết kế
    assert nop(login(ra, "qt"), lid, "cb").status_code == 403
    assert nop(login(ra, "mk"), lid, "banner").status_code == 200
    assert nop(login(ra, "ngoai"), lid, "cb").status_code == 404 and nop(login(ra, "khong"), lid, "cb").status_code == 403
    tm = login(ra, "tm")
    assert nop(tm, lid, "cb", data=b"hello world", task_id=T["t60a"]).status_code == 400   # nội dung không phải PNG
    assert nop(tm, lid, "cb", mime="image/gif", task_id=T["t60a"]).status_code == 400
    big = nop(tm, lid, "cb", data=b"%PDF" + b"0" * launch.MAX_BYTES, mime="application/pdf", name="to.pdf", task_id=T["t60a"])
    assert big.status_code == 400 and "10 MB" in big.json()["detail"]
    chunked = tm.post(f"/api/launch/{lid}/file", content=(b"x" * (1 << 20) for _ in range(15)), headers={"content-type": "application/json"})
    assert chunked.status_code == 400 and "10 MB" in chunked.json()["detail"]                 # không ghi Content-Length: vẫn chặn theo cỡ
    XL = office()
    r = nop(tm, lid, "tp", data=XL, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", name="Bảng thành phần.xlsx", task_id=T["t60a"])
    assert r.status_code == 200
    xl = r.json()["id"]
    assert nop(tm, lid, "tp", data=office("word"), mime="", name="tp.docx", task_id=T["t60a"]).status_code == 200      # theo đuôi tên tệp
    assert nop(tm, lid, "tp", data=office("word"), mime="", name="tp.xlsx", task_id=T["t60a"]).status_code == 400      # zip không phải Excel
    assert nop(tm, lid, "tp", data=PNG, mime="", name="tp.psd", task_id=T["t60a"]).status_code == 400
    r = tm.post(f"/api/launch/{lid}/file", json={"kind": "tk", "url": "https://drive.example.com/file/bang-thiet-ke", "task_id": T["t60a"]})
    assert r.status_code == 200
    for bad in ("http://drive.example.com/a", "javascript:alert(1)", "https://"):
        assert tm.post(f"/api/launch/{lid}/file", json={"kind": "tk", "url": bad, "task_id": T["t60a"]}).status_code == 400, bad
    F = {f["id"]: f for f in xem(tm, lid)["files"]}
    assert F[r.json()["id"]]["link"] is True and F[r.json()["id"]]["url"] == "https://drive.example.com/file/bang-thiet-ke"
    assert F[fid]["url"] == f"/api/launch/{lid}/file/{fid}" and F[fid]["by_name"] == "Thu Mua Thử" and F[fid]["name"] == "Hồ sơ công bố.png"
    g = tm.get(f"/api/launch/{lid}/file/{fid}")
    assert g.status_code == 200 and g.content == PNG and g.headers["content-type"] == "image/png" and g.headers["content-disposition"].startswith("inline")
    assert "filename*=UTF-8''H%E1%BB%93%20s%C6%A1" in g.headers["content-disposition"] and g.headers["x-content-type-options"] == "nosniff"
    assert tm.get(f"/api/launch/{lid}/file/{fid}?dl=1").headers["content-disposition"].startswith("attachment")
    g = tm.get(f"/api/launch/{lid}/file/{xl}")
    assert g.content == XL and g.headers["content-disposition"].startswith("attachment")                             # Excel luôn tải về
    stored = db.one("SELECT file_id FROM launch_files WHERE id=?", (fid,))["file_id"]
    assert stored.startswith("lc.") and (files.DIR / stored).exists() and tm.get(f"/api/files/{stored}").status_code == 404   # không mở được qua /api/files
    assert login(ra, "ngoai").get(f"/api/launch/{lid}/file/{fid}").status_code == 404 and login(ra, "khong").get(f"/api/launch/{lid}/file/{fid}").status_code == 403
    assert login(ra, "qt").post(f"/api/launch/{lid}/file/{fid}/remove").status_code == 403
    assert login(ra, "tm").post(f"/api/launch/{lid}/file/{fid}/remove").status_code == 200
    mkf = next(f["id"] for f in xem(ra, lid)["files"] if f["kind"] == "banner")
    assert login(ra, "kd").post(f"/api/launch/{lid}/file/{mkf}/remove").status_code == 200   # người điều phối xoá được tệp của người khác
    left = {f["id"] for f in xem(ra, lid)["files"]}
    assert fid not in left and mkf not in left and login(ra, "tm").get(f"/api/launch/{lid}/file/{fid}").status_code == 404
    assert any("Xoá tệp hồ sơ công bố" in g["content"] for g in xem(ra, lid)["log"])


def test_ban_thu_tep_chi_luu_o_dia(ra, monkeypatch):
    lid = tao(ra)
    monkeypatch.setattr(config, "TEST_MODE", True)
    monkeypatch.setattr(backup, "DATABASE_URL", "postgresql://khong-duoc-goi")

    def boom(*a, **k):
        raise AssertionError("bản thử không được ghi Postgres")
    monkeypatch.setattr(files, "_pg", boom)
    r = nop(login(ra, "tm"), lid, "cb", task_id=viec(ra, lid, "t60a")["id"])
    assert r.status_code == 200
    stored = db.one("SELECT file_id FROM launch_files WHERE id=?", (r.json()["id"],))["file_id"]
    assert (files.DIR / stored).exists() and login(ra, "tm").get(f"/api/launch/{lid}/file/{r.json()['id']}").content == PNG


# ---------------------------------------------------------------- việc riêng, sửa việc

def test_viec_rieng_doi_nguoi_doi_han(ra):
    lid = tao(ra)
    c = login(ra, "kd")
    t30a = viec(c, lid, "t30a")["id"]
    r = c.post(f"/api/launch/{lid}/task", json={"text": "Chụp ảnh lookbook", "off": -20, "start": -28, "role": "MKT", "deps": [t30a], "need": ["anh", "xyz"]})
    assert r.status_code == 200
    v = next(t for t in xem(c, lid)["tasks"] if t["id"] == r.json()["id"])
    assert (v["code"], v["owner_user"], v["state"], v["need"], v["due"], v["ms"]) == ("x15", "mk", "wait", ["anh"], han(-20), -20)
    assert "Bạn được giao 1 việc" in chuong(ra, "mk")[0][0] and "Chụp ảnh lookbook" in chuong(ra, "mk")[0][0]
    c = login(ra, "kd")
    assert c.post(f"/api/launch/{lid}/task", json={"id": t30a, "deps": [v["id"]]}).status_code == 400       # vòng tròn
    for sai in ({"off": 100}, {"start": -5}, {"owner_user": "khong"}, {"role": "XYZ"}, {"text": ""}):
        assert c.post(f"/api/launch/{lid}/task", json={"id": v["id"], **sai}).status_code == 400, sai
    with db.cursor() as con:
        con.execute("UPDATE launch_tasks SET told='soon:x' WHERE id=?", (v["id"],))
    assert c.post(f"/api/launch/{lid}/task", json={"id": v["id"], "owner_user": "qt", "off": -18}).status_code == 200
    assert db.one("SELECT told FROM launch_tasks WHERE id=?", (v["id"],))["told"] is None                    # đổi người: nhắc lại từ đầu
    a = chuong(ra, "qt")[0][0]
    assert "Bạn được giao 1 việc" in a and "hạn 21/02" in a
    assert any("người phụ trách Marketing Thử → Quà Tặng Thử" in g["content"] and "hạn D-20 (19/02) → D-18 (21/02)" in g["content"] for g in xem(ra, lid)["log"])
    c = login(ra, "kd")
    assert c.post(f"/api/launch/{lid}/task/{v['id']}/delete").status_code == 200 and all(t["id"] != v["id"] for t in xem(c, lid)["tasks"])
    assert c.post(f"/api/launch/{lid}/task", json={"text": "Mốc họp chốt", "kind": "ms", "off": -50}).status_code == 200
    m = next(t for t in xem(c, lid)["tasks"] if t["text"] == "Mốc họp chốt")
    assert (m["state"], m["owner_user"], m["role"]) == ("ms", None, "") and c.post(f"/api/launch/{lid}/task/{m['id']}/done").status_code == 400


def test_san_pham_them_sua_bo(ra):
    lid = tao(ra)
    c = login(ra, "kd")
    pid = c.post(f"/api/launch/{lid}/product", json={"name": "Son Tím", "code": "ST01"}).json()["id"]
    assert c.post(f"/api/launch/{lid}/product", json={"name": "son tím"}).status_code == 400
    assert c.post(f"/api/launch/{lid}/product", json={"id": pid, "name": "Son Tím Mộng", "code": "ST01"}).status_code == 200
    assert [(p["name"], p["code"]) for p in xem(c, lid)["products"]][-1] == ("Son Tím Mộng", "ST01")
    assert len(viec(c, lid, "t60a")["missing"]) == 3
    assert c.post(f"/api/launch/{lid}/product/{pid}/delete").status_code == 200
    assert [p["name"] for p in xem(c, lid)["products"]] == ["Son Đỏ", "Son Cam"] and len(viec(c, lid, "t60a")["missing"]) == 2
    assert c.post(f"/api/launch/{lid}/product/{pid}/delete").status_code == 404


# ---------------------------------------------------------------- Việc cần làm

def test_viec_can_lam_dem_dung(ra, clock):
    lid = tao(ra)
    box = lambda who: login(ra, who).get("/api/tasks/today").json()                       # noqa: E731
    d = box("tm")
    assert [(r["code"], r["state"]) for r in d["launch"]["rows"]] == [("t60a", "todo")] and d["launch"]["count"] == 0
    assert d["launch"]["rows"][0]["link"] == f"#launch?id={lid}&task={viec(ra, lid, 't60a')['id']}"
    clock.set(datetime(2027, 1, 8, 9, 0))
    d = box("tm")
    assert d["launch"]["count"] == 1 and d["count"] >= 1 and d["launch"]["rows"][0]["state"] == "soon"
    k = box("kd")
    assert len(k["launch"]["rows"]) == 5 and {r["state"] for r in k["launch"]["rows"]} == {"wait"} and k["launch"]["count"] == 0
    lam(ra, "tm", lid, "t60a")
    clock.set(datetime(2027, 1, 11, 9, 0))
    k = box("kd")
    assert [r["state"] for r in k["launch"]["rows"]][:3] == ["soon"] * 3 and k["launch"]["count"] == 3 and k["count"] >= 3
    from app import push
    assert "3 việc ra mắt sản phẩm sắp tới hạn / trễ" in push.brief_text(k)
    assert box("khong")["launch"] == {}
    login(ra, "kd").post(f"/api/launch/{lid}/status", json={"status": "stop"})
    k2 = box("kd")
    assert k2["launch"] == {"today": "2027-01-11", "rows": [], "count": 0, "quiet": 0} and k["count"] - k2["count"] == 3   # cộng đúng 3 vào số việc cần làm


# ---------------------------------------------------------------- khung mẫu, cài đặt vai

def test_khung_mau_sua_va_rev(ra):
    lid = tao(ra)
    f = ra.get("/api/launch/frame").json()
    assert (f["rev"], f["custom"], len(f["tasks"]), f["can_edit"]) == (0, False, 14, True)
    tasks = [{**t, "off": -55} if t["code"] == "t60b" else t for t in f["tasks"]]
    assert ra.post("/api/launch/frame", json={"rev": 0, "tasks": tasks}).json() == {"ok": True, "rev": 1}
    assert ra.post("/api/launch/frame", json={"rev": 0, "tasks": tasks}).status_code == 409
    cyc = [{**t, "deps": ["t15"]} if t["code"] == "t60a" else t for t in tasks]
    for sai in (cyc, [{**t, "role": "XYZ"} if t["code"] == "t60a" else t for t in tasks], [{**t, "start": -50} if t["code"] == "t60a" else t for t in tasks],
                [{**t, "off": 100} if t["code"] == "t60a" else t for t in tasks], tasks + [tasks[0]], []):
        r = ra.post("/api/launch/frame", json={"rev": 1, "tasks": sai})
        assert r.status_code == 400, r.text
    assert "vòng tròn" in ra.post("/api/launch/frame", json={"rev": 1, "tasks": cyc}).json()["detail"]
    l2 = tao(ra, "Son Mùa Thu", "2027-04-10")
    assert viec(ra, l2, "t60b")["off"] == -55 and viec(ra, lid, "t60b")["off"] == -58            # sửa khung chỉ ảnh hưởng lần tạo sau
    assert ra.post("/api/launch/frame", json={"rev": 1, "reset": True}).json()["rev"] == 2
    assert ra.get("/api/launch/frame").json()["tasks"] == launch.default_frame()


def test_cai_dat_vai(ra):
    f = ra.get("/api/launch/frame").json()
    assert {r["code"]: (r["user"], r["user_name"]) for r in f["roles"]}["TM"] == ("tm", "Thu Mua Thử") and f["roles_rev"] == 1
    roles = f["roles"]
    assert ra.post("/api/launch/roles", json={"rev": 0, "roles": roles}).status_code == 409
    for sai in ([r for r in roles if r["code"] != "QT"], [{**r, "user": "khong"} if r["code"] == "TM" else r for r in roles],
                roles + [{"code": "TM", "name": "Trùng"}], roles + [{"code": "kho mới", "name": "X"}]):
        assert ra.post("/api/launch/roles", json={"rev": 1, "roles": sai}).status_code == 400
    more = roles + [{"code": "KHO", "name": "Kho", "user": "qt"}]
    assert ra.post("/api/launch/roles", json={"rev": 1, "roles": more}).json()["rev"] == 2
    f = ra.get("/api/launch/frame").json()
    assert ra.post("/api/launch/frame", json={"rev": f["rev"], "tasks": f["tasks"] + [{"code": "k1", "kind": "task", "off": -20, "role": "KHO",
                                                                                         "text": "Nhập kho hàng mẫu"}]}).status_code == 200
    r = ra.post("/api/launch/roles", json={"rev": 2, "roles": roles})
    assert r.status_code == 400 and "KHO" in r.json()["detail"]                            # vai còn việc trong khung mẫu
    lid = tao(ra)
    assert viec(ra, lid, "k1")["owner_user"] == "qt" and viec(ra, lid, "k1")["role_name"] == "Kho"


# ---------------------------------------------------------------- nâng cấp một lần, nối dây máy chủ

def test_nang_cap_mot_lan_va_noi_day_may_chu(client):
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert all("launch" in r["pages"] for r in R.values())                                # DB mới: mọi nhóm có trang (kể cả HCNS / MKT sau work_roles_v2)
    assert {c for c, r in R.items() if "launch_edit" in r["perms"]} == {"admin", "bgd"}
    with db.cursor() as con:                                                              # DB trước bản này
        con.execute("DELETE FROM meta WHERE key='launch_v1'")
        for r in con.execute("SELECT code, pages, perms FROM roles WHERE code<>'admin'").fetchall():
            con.execute("UPDATE roles SET pages=?, perms=? WHERE code=?", (json.dumps([p for p in json.loads(r["pages"]) if p != "launch"]),
                                                                           json.dumps([p for p in json.loads(r["perms"]) if p != "launch_edit"]), r["code"]))
        con.execute("""INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES('tu_tao_lc','Nhóm tự tạo','["events"]','all','["export"]',0,99)""")
    main_auth.seed_roles()
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert all("launch" in r["pages"] for r in R.values()) and R["tu_tao_lc"]["perms"] == ["export"]
    assert "launch_edit" in R["bgd"]["perms"] and "launch_edit" not in R["lead"]["perms"] and "launch_edit" not in R["accountant"]["perms"]
    with db.cursor() as con:                                                              # quản trị bỏ trang của sale, bỏ quyền của BGĐ
        con.execute("UPDATE roles SET pages=? WHERE code='sale'", (json.dumps([p for p in R["sale"]["pages"] if p != "launch"]),))
        con.execute("UPDATE roles SET perms=? WHERE code='bgd'", (json.dumps([p for p in R["bgd"]["perms"] if p != "launch_edit"]),))
    main_auth.seed_roles()                                                                # khởi động lại: không tự thêm lại
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert "launch" not in R["sale"]["pages"] and "launch_edit" not in R["bgd"]["perms"]
    assert {"launch_v1", "launch_frame", "launch_roles"} <= set(backup.SETTING_KEYS)
    T = {"launches", "launch_products", "launch_tasks", "launch_files", "launch_log"}
    assert T <= set(backup.TABLES) and T <= ai.DENY_TABLES
    assert "launch" in main_auth.PAGES and "launch_edit" in main_auth.PERMS
    assert pages_for("/api/launch") == {"launch"} and pages_for("/api/launch/3/task/4/done") == {"launch"} and pages_for("/api/launch/frame") == {"launch"}
    assert live.area_of("/api/launch/3/task/4/done") == "launch" and live.area_of("/api/launch") == "launch"
    assert live.AREA_PAGES["launch"] == {"launch"} and notify.AREA_LINK["launch"] == "#launch"
    v = ai_view.VIEWS["ra_mat_san_pham"]
    assert v[0] == "/api/launch" and v[2] == ["status"] and ai_view.VIEWS["ra_mat_san_pham_chi_tiet"][0] == "/api/launch/{id}"
    assert {"ra_mat_san_pham", "ra_mat_san_pham_chi_tiet"} <= ai_view.INTERNAL and "Ra mắt sản phẩm" in ai_view.SO_TAY and "D-75" in ai_view.SO_TAY


def test_cap_nhat_tuc_thi_chi_toi_nguoi_trong_lan(ra):
    lid = tao(ra)
    login(ra, "kd").post(f"/api/launch/{lid}/product", json={"name": "Son Hồng"})
    ev = live._events[-1]
    assert (ev["area"], ev["text"], ev["data"]) == ("launch", None, {"link": f"#launch?id={lid}", "id": lid})
    assert set(ev["notify"]) == {"tm", "qt", "sep", "mk"}                                  # người trong lần (trừ người thao tác)
    for who, ok in (("tm", True), ("sep", True), ("ngoai", False), ("khong", False)):
        assert live._visible(ev, resolve(who)) is ok, who
    lam(ra, "tm", lid, "t60a")
    bell = next(e for e in reversed(live._events) if e["text"] and e["text"].startswith("Đã nhận bàn giao"))
    assert bell["notify"] == ["kd"] and bell["area"] == "launch" and not live._visible(bell, resolve("ngoai")) and not live._visible(bell, resolve("qt"))
    assert db.one("SELECT link FROM notifications WHERE username='kd' ORDER BY id DESC LIMIT 1")["link"] == f"#launch?id={lid}"


# ---------------------------------------------------------------- vòng sửa sau review: người điều phối, vai BGĐ, đổi ngày, nhắc, bàn giao, tệp

def test_doi_nguoi_vai_kinh_doanh_dieu_phoi_doi_theo(ra):
    add_user("kd2", "lead", "SALE", display_name="Kinh Doanh Hai")
    lid = tao(ra)
    c = login(ra, "sep")
    assert c.post(f"/api/launch/{lid}", json={"rev": xem(c, lid)["launch"]["rev"], "roles": {"KD": "kd2"}}).status_code == 200
    x = xem(c, lid)
    assert db.one("SELECT lead_user FROM launches WHERE id=?", (lid,))["lead_user"] == "kd2" and x["launch"]["lead_name"] == "Kinh Doanh Hai"
    assert any("người điều phối: Kinh Doanh Thử → Kinh Doanh Hai" in g["content"] for g in x["log"])
    assert any(a.startswith(f"Bạn là người điều phối lần ra mắt “{TEN}”") and "Sếp Thử giao" in a for a, _ in chuong(ra, "kd2"))
    assert xem(login(ra, "kd2"), lid)["can"]["manage"] is True
    assert login(ra, "kd").get(f"/api/launch/{lid}").status_code == 404                  # không còn việc / vai nào ở lần này
    assert nhac(2027, 1, 11) == 3                                                         # trễ: người làm + điều phối mới + Sếp


def test_tao_khi_vai_kinh_doanh_trong_roi_gan_sau(ra):
    lid = tao(ra, roles={"KD": ""})
    x = xem(ra, lid)
    assert x["launch"]["lead_user"] is None and x["launch"]["lead_role"] is True and x["launch"]["lead_name"] == ""
    c = login(ra, "sep")
    assert c.post(f"/api/launch/{lid}", json={"rev": x["launch"]["rev"], "roles": {"KD": "kd"}}).status_code == 200
    x = xem(c, lid)
    assert x["launch"]["lead_user"] == "kd" and x["launch"]["lead_role"] is True                  # theo vai Kinh doanh
    assert [r["lead_name"] for r in c.get("/api/launch").json()["rows"] if r["id"] == lid] == ["Kinh Doanh Thử"]
    assert xem(login(ra, "kd"), lid)["can"]["manage"] is True
    assert any(a.startswith("Bạn là người điều phối") for a, _ in chuong(ra, "kd"))


def test_vai_bgd_chi_nguoi_co_quyen_tao_sua_doi_duoc(ra):
    lid = tao(ra)
    k = login(ra, "kd")                                                                   # người điều phối, không có quyền tạo / sửa
    rev = xem(k, lid)["launch"]["rev"]
    r = k.post(f"/api/launch/{lid}", json={"rev": rev, "roles": {"BGD": "kd"}})
    assert r.status_code == 403 and "chỉ người có quyền “Ra mắt sản phẩm: tạo / sửa” đổi được" in r.json()["detail"]
    assert k.post(f"/api/launch/{lid}", json={"rev": rev, "roles": {"BGD": ""}}).status_code == 403
    assert k.post(f"/api/launch/{lid}", json={"rev": rev, "roles": {"BGD": "sep", "MKT": "qt"}}).status_code == 200   # BGĐ giữ nguyên: được
    s = login(ra, "sep")
    assert s.post(f"/api/launch/{lid}", json={"rev": rev + 1, "roles": {"BGD": "kd"}}).status_code == 200
    assert {r["code"]: r["user"] for r in xem(s, lid)["launch"]["roles"]} == {**VAI, "MKT": "qt", "BGD": "kd"}


def test_doi_ngay_d_viec_da_tre_tu_truoc_van_nhac_tre(ra, clock):
    lid = tao(ra)
    clock.set(datetime(2027, 1, 12, 9, 0))                                                # t60a (hạn 10/01) đã trễ 2 ngày
    assert nhac(2027, 1, 12) == 3
    c = login(ra, "sep")
    rev = xem(c, lid)["launch"]["rev"]
    p = c.get(f"/api/launch/preview?d=2027-03-01&id={lid}").json()
    assert p["late"] == 3                                                                 # chỉ t60b/c/d (hạn 12/01 → 02/01): mới thành quá hạn vì đổi ngày
    r = c.post(f"/api/launch/{lid}", json={"rev": rev, "d": "2027-03-01"}).json()
    assert r["confirm"] and r["late"] == 3
    assert c.post(f"/api/launch/{lid}", json={"rev": rev, "d": "2027-03-01", "force": True}).json()["ok"] is True
    T = {t["code"]: t for t in xem(c, lid)["tasks"]}
    assert (T["t60a"]["quiet"], T["t60a"]["due"], T["t60a"]["state"]) == (False, "2026-12-31", "late")
    assert {k for k, t in T.items() if t["quiet"]} == {"t60b", "t60c", "t60d"}
    assert db.one("SELECT told FROM launch_tasks WHERE id=?", (T["t60a"]["id"],))["told"] == "late:2026-12-31:2027-01-12"
    assert any("3 việc có hạn đã qua — hiện trễ, CRM không nhắc; 1 việc đã trễ từ trước vẫn nhắc trễ" in g["content"] for g in xem(c, lid)["log"])
    assert nhac(2027, 1, 12, 15) == 0                                                     # hôm nay đã nhắc trễ: không nhắc lần hai
    assert nhac(2027, 1, 13) == 3 and "trễ 13 ngày" in chuong(ra, "tm")[0][0]           # vẫn nhắc trễ người làm + điều phối + Sếp


def test_doi_ngay_d_viec_khong_nhac_van_khong_nhac(ra):
    lid = tao(ra, "Ra gấp", "2027-02-08", ("Son A",), force=True)                          # t60a hạn 10/12: CRM không nhắc
    c = login(ra, "sep")
    rev = xem(c, lid)["launch"]["rev"]
    r = c.post(f"/api/launch/{lid}", json={"rev": rev, "d": "2027-02-07"}).json()
    assert r["confirm"] and r["late"] == 1
    assert c.post(f"/api/launch/{lid}", json={"rev": rev, "d": "2027-02-07", "force": True}).json()["ok"] is True
    t = viec(c, lid, "t60a")
    assert (t["quiet"], t["due"]) == (True, "2026-12-09") and nhac(2026, 12, 12) == 0


def test_doi_nguoi_viec_tre_da_nhac_hom_nay_khong_nhac_lai(ra, clock):
    lid = tao(ra)
    clock.set(datetime(2027, 1, 11, 9, 0))
    assert nhac(2027, 1, 11) == 3                                                         # t60a trễ 1 ngày
    s = login(ra, "sep")
    assert s.post(f"/api/launch/{lid}", json={"rev": xem(s, lid)["launch"]["rev"], "roles": {"TM": "mk"}}).status_code == 200
    a = chuong(ra, "mk")[0][0]
    assert a.startswith("Bạn được giao 1 việc") and "(đã trễ hạn 10/01)" in a
    assert nhac(2027, 1, 11, 15) == 0                                                     # đổi vai: không nhắc trễ lần hai trong ngày
    t = viec(ra, lid, "t60a")
    assert login(ra, "kd").post(f"/api/launch/{lid}/task", json={"id": t["id"], "owner_user": "qt"}).status_code == 200
    assert nhac(2027, 1, 11, 16) == 0                                                     # đổi người: cũng vậy
    assert nhac(2027, 1, 12) == 3 and "Trễ hạn: “Nộp hồ sơ" in chuong(ra, "qt")[0][0]


def test_tao_sau_20h_moc_nhac_hom_nay_gui_ngay(ra, clock):
    clock.set(datetime(2026, 12, 11, 21, 0))                                              # D-90 = hôm nay, vòng nhắc đã hết giờ (8h–20h)
    lid = tao(ra)
    t = viec(ra, lid, "r90")
    tm = [a for a, _ in chuong(ra, "tm")]
    assert any("mốc nhắc D-90 hôm nay (11/12)" in a for a in tm)
    g = next(a for a in tm if a.startswith("Bạn được giao"))
    assert "CRM sẽ nhắc bạn ở mốc D-75 (26/12)" in g and "D-90 (11/12)" not in g
    assert db.one("SELECT told FROM launch_tasks WHERE id=?", (t["id"],))["told"] == "remind:2026-12-11" and t["reminded"] is True
    assert nhac(2026, 12, 12) == 0


def test_bo_viec_dang_cho_ban_giao_va_mo_lai_bao_viec_sau(ra):
    lid = tao(ra)
    s = login(ra, "sep")
    t60a = viec(s, lid, "t60a")["id"]
    assert s.post(f"/api/launch/{lid}/task/{t60a}/delete").status_code == 200
    a = chuong(ra, "kd")[0][0]
    assert a.startswith("“Nộp hồ sơ") and "đã được bỏ khỏi lần ra mắt (Sếp Thử) — tới lượt bạn: “Nhận tên sản phẩm" in a
    assert viec(ra, lid, "t60b")["state"] == "todo" and any("hết phải chờ" in g["content"] for g in xem(ra, lid)["log"] if g["kind"] == "handoff")
    l2 = tao(login(ra, "sep"), "Son Mùa Hè")                                               # mở lại: việc sau đã hết chờ thì báo phải chờ lại
    assert lam(ra, "tm", l2, "t60a").status_code == 200
    n = len(chuong(ra, "kd"))
    s = login(ra, "sep")
    assert s.post(f"/api/launch/{l2}/task/{viec(s, l2, 't60a')['id']}/reopen").status_code == 200
    K = chuong(ra, "kd")
    assert len(K) == n + 1 and "được mở lại (Sếp Thử) — việc của bạn phải chờ việc đó xong lại: “Nhận tên sản phẩm" in K[0][0]
    assert viec(ra, l2, "t60b")["state"] == "wait"
    for who, code in (("tm", "t60a"), ("kd", "t60c"), ("qt", "t45a")):                    # t45c chờ t45a + t45b; t45b chưa xong
        assert lam(ra, who, l2, code).status_code == 200
    n = len(chuong(ra, "kd"))
    s = login(ra, "sep")
    assert s.post(f"/api/launch/{l2}/task/{viec(s, l2, 't45a')['id']}/reopen").status_code == 200
    assert len(chuong(ra, "kd")) == n                                                     # t45c vốn đang chờ t45b: không báo


def test_ban_giao_noi_da_tre_va_con_thieu_tep(ra, clock):
    lid = tao(ra)
    clock.set(datetime(2027, 1, 13, 9, 0))                                                # t60b/c/d hạn 12/01: đã trễ lúc hết chờ
    assert lam(ra, "tm", lid, "t60a").status_code == 200                                  # đánh xong khi còn thiếu tệp (force)
    a = chuong(ra, "kd")[0][0]
    assert a.startswith("Đã nhận bàn giao “Nộp hồ sơ") and a.count("đã trễ hạn 12/01") == 3
    assert "— lưu ý: đánh xong khi còn thiếu tệp (Son Đỏ: hồ sơ công bố" in a and a.index("lưu ý") < a.index("tới lượt bạn")


def test_tai_khoan_khoa_nhac_nguoi_dieu_phoi(ra):
    lid = tao(ra)
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='tm'")
    t = viec(ra, lid, "t60a")
    assert t["owner_off"] is True and viec(ra, lid, "t60b")["owner_off"] is False
    assert nhac(2026, 12, 26) == 1 and "Mốc nhắc D-75" in chuong(ra, "kd")[0][0]        # mốc nhắc của Thu mua (đã khoá) → người điều phối
    assert nhac(2027, 1, 7) == 1
    a = chuong(ra, "kd")[0][0]
    assert "Việc của tài khoản đã khoá / không mở được trang, sắp tới hạn — giao người khác: “Nộp hồ sơ" in a and "(10/01, Thu Mua Thử)" in a
    n = db.one("SELECT COUNT(*) n FROM notifications WHERE username='tm'")["n"]
    assert login(ra, "kd").post(f"/api/launch/{lid}/comment", json={"text": "Ai nhận việc này?", "task_id": t["id"]}).status_code == 200
    assert db.one("SELECT COUNT(*) n FROM notifications WHERE username='tm'")["n"] == n   # tài khoản đã khoá: không ghi chuông


def test_du_lieu_sai_kieu_tra_400(ra):
    lid = tao(ra)
    s = login(ra, "sep")
    T = viec(s, lid, "t60a")
    assert s.post(f"/api/launch/{lid}/status", json={"status": ["run"]}).status_code == 400
    assert s.post(f"/api/launch/{lid}/task", json={"text": "X", "off": -10, "role": "TM", "kind": ["task"]}).status_code == 400
    assert s.post(f"/api/launch/{lid}/file", json={"kind": ["cb"], "url": "https://drive.example.com/a", "task_id": T["id"]}).status_code == 400
    F = s.get("/api/launch/frame").json()
    bad = [dict(t) for t in F["tasks"]]
    bad[0]["kind"] = {"x": 1}
    assert s.post("/api/launch/frame", json={"rev": F["rev"], "tasks": bad}).status_code == 400


def test_tro_ly_khong_doc_chuong_cua_nguoi_khac(ra):
    tao(ra)
    assert {"notifications", "launches", "launch_tasks", "launch_files", "launch_log"} <= set(ai.DENY_TABLES)
    assert db.one("SELECT COUNT(*) n FROM notifications")["n"] > 0                       # có chuông (giao việc) mà trợ lý không đọc được
    for q in ("SELECT text FROM notifications", "SELECT name FROM launches", "SELECT content FROM launch_log"):
        assert "error" in ai.t_sql(q), q


def test_ten_tep_luu_dung_duoi_that(ra):
    for v, ext, out in (("x.bat", "png", "x.png"), ("Ảnh.PNG", "png", "Ảnh.PNG"), ("a.jpeg", "jpg", "a.jpeg"), ("x.exe.", "pdf", "x.pdf"),
                        ("bao cao", "docx", "bao cao.docx"), ("a\u202egnp.exe", "png", "agnp.png"), ('ten "la".pdf', "pdf", "ten la.pdf")):
        assert launch._fname(v, ext) == out, v
    lid = tao(ra)
    tm = login(ra, "tm")
    r = nop(tm, lid, "cb", name="hoso.bat", task_id=viec(tm, lid, "t60a")["id"])
    assert r.status_code == 200
    f = next(f for f in xem(tm, lid)["files"] if f["id"] == r.json()["id"])
    assert f["name"] == "hoso.png"
    assert "filename*=UTF-8''hoso.png" in tm.get(f"/api/launch/{lid}/file/{f['id']}?dl=1").headers["content-disposition"]


def test_gioi_han_dung_luong_moi_lan_ra_mat(ra, monkeypatch):
    lid = tao(ra)
    assert launch.MAX_LAUNCH_BYTES == 1024 ** 3                                           # 1 GB mỗi lần ra mắt
    monkeypatch.setattr(launch, "MAX_LAUNCH_BYTES", len(PNG) * 2)
    tm = login(ra, "tm")
    t = viec(tm, lid, "t60a")["id"]
    a = nop(tm, lid, "cb", task_id=t)
    assert a.status_code == 200 and nop(tm, lid, "tk", task_id=t).status_code == 200
    assert tm.post(f"/api/launch/{lid}/file/{a.json()['id']}/remove").status_code == 200
    r = nop(tm, lid, "tp", task_id=t)
    assert r.status_code == 400 and "(kể cả tệp đã xoá). Tệp mới: tải lên Drive rồi dán link" in r.json()["detail"]   # tệp đã xoá vẫn tính
    assert tm.post(f"/api/launch/{lid}/file", json={"kind": "tp", "url": "https://drive.example.com/tp", "task_id": t}).status_code == 200


def test_viec_khong_nhac_van_dem_nhu_viec_tre_chi_khong_vao_ban_tin(ra, clock, monkeypatch):
    """Việc có hạn đã qua lúc tạo ("CRM không nhắc", Q7) vẫn là việc trễ phải xử lý: đếm vào Việc của tôi / Việc cần làm / số trên menu / thẻ
    lần ra mắt như việc trễ khác, xếp chung với việc trễ theo hạn; chỉ tin gửi đi bỏ qua — không nhắc trễ, bản tin 8h không kể, chỉ còn việc
    đó thì không gửi bản tin."""
    from app import push
    monkeypatch.setattr(config, "TEST_MODE", False)
    monkeypatch.setattr(push, "_spawn", lambda fn, *a: fn(*a))
    lid = tao(ra, "Ra muộn", "2027-02-06", ("Son A",), force=True)       # t60a (Thu mua) hạn 08/12, t60b/c/d (Kinh doanh) hạn 10/12: đã qua lúc tạo
    c = login(ra, "tm")
    m = c.get("/api/launch/mine").json()
    assert (m["count"], m["quiet"]) == (1, 1) and (m["rows"][0]["code"], m["rows"][0]["state"], m["rows"][0]["quiet"]) == ("t60a", "late", True)
    k = c.get("/api/tasks/today").json()
    assert (k["launch"]["count"], k["launch"]["quiet"]) == (1, 1) and k["count"] >= 1
    card = next(r for r in c.get("/api/launch").json()["rows"] if r["id"] == lid)
    assert card["late"] == card["mine_due"] == m["count"] == 1                     # thẻ "1 trễ hạn" = "1 trễ / sắp tới hạn" ở Việc của tôi
    assert lam(ra, "tm", lid, "t60a").json()["ok"]                                  # Thu mua xong → t60b/c/d của Kinh doanh hết chờ: trễ, không nhắc
    c = login(ra, "kd")
    T = {t["code"]: t["id"] for t in xem(c, lid)["tasks"]}
    r = c.post(f"/api/launch/{lid}/task", json={"text": "Gọi lại nhà cung cấp", "off": -59, "role": "KD"})    # thêm sau, hạn 09/12: trễ, CRM nhắc
    assert r.status_code == 200, r.text
    x = r.json()["id"]
    m = c.get("/api/launch/mine").json()
    assert (m["count"], m["quiet"]) == (4, 3)
    assert [(r["id"], r["state"], r["quiet"]) for r in m["rows"][:4]] == [(x, "late", False), (T["t60b"], "late", True), (T["t60c"], "late", True),
                                                                           (T["t60d"], "late", True)]          # xếp chung theo hạn
    assert all(r["state"] not in ("late", "soon") for r in m["rows"][4:])           # dòng không được đếm không nằm trên dòng được đếm
    k = c.get("/api/tasks/today").json()
    assert (k["launch"]["count"], k["launch"]["quiet"]) == (4, 3) and push.brief_count(k) == k["count"] - 3
    assert push.brief_text(k) == f"Hôm nay bạn có {k['count'] - 3} việc cần làm: 1 việc ra mắt sản phẩm sắp tới hạn / trễ."
    card = next(r for r in c.get("/api/launch").json()["rows"] if r["id"] == lid)
    assert card["late"] == card["mine_due"] == m["count"] == 4 and card["quiet"] == 3
    top = db.one("SELECT COALESCE(MAX(id),0) n FROM notifications")["n"]
    assert nhac(2026, 12, 11) >= 1                                                  # nhắc trễ: chỉ việc thêm sau, không kể việc "không nhắc"
    sent = [r["text"] for r in db.rows("SELECT text FROM notifications WHERE username='kd' AND id>?", (top,))]
    assert len(sent) == 1 and "Gọi lại nhà cung cấp" in sent[0] and "Nhận tên sản phẩm" not in sent[0]
    assert push.morning_brief(datetime(2026, 12, 11, 8, 5)) == 1
    assert [(r["username"], r["text"]) for r in db.rows("SELECT username, text FROM notifications WHERE area='brief'")] == [
        ("kd", "Hôm nay bạn có 1 việc cần làm: 1 việc ra mắt sản phẩm sắp tới hạn / trễ.")]
    c = login(ra, "kd")
    assert c.post(f"/api/launch/{lid}/task/{x}/done", json={"force": True}).json()["ok"]
    clock.set(datetime(2026, 12, 12, 8, 5))
    m = c.get("/api/launch/mine").json()
    assert (m["count"], m["quiet"]) == (3, 3)                                       # vẫn đếm trên màn hình (số trên menu 3)
    assert push.brief_count(c.get("/api/tasks/today").json()) == 0
    assert push.morning_brief(datetime(2026, 12, 12, 8, 5)) == 0                    # chỉ còn việc "CRM không nhắc": không gửi bản tin
    assert db.one("SELECT COUNT(*) n FROM notifications WHERE area='brief'")["n"] == 1


def test_xoa_trao_doi_con_dau_vet(ra):
    lid = tao(ra)
    q = login(ra, "qt")
    cid = q.post(f"/api/launch/{lid}/comment", json={"text": "Gửi nhầm"}).json()["id"]
    assert q.post(f"/api/launch/{lid}/comment/{cid}/delete").status_code == 200
    L = xem(q, lid)["log"]
    assert not any(g["kind"] == "comment" and g["content"] == "Gửi nhầm" for g in L) and all(g["kind"] != "comment_del" for g in L)
    g = next(g for g in L if g["kind"] == "uncomment")
    assert g["content"].startswith("Xoá một lời trao đổi của mình (viết lúc ") and g["username"] == "qt"
    assert db.one("SELECT kind FROM launch_log WHERE id=?", (cid,))["kind"] == "comment_del"
    assert q.post(f"/api/launch/{lid}/comment/{cid}/delete").status_code == 404
