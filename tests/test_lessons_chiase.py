"""Bài Học: ý đã ghi nhận cả công ty đọc được ở Thư viện, đưa vào bài học của sự kiện, Hữu ích, báo người góp, nhắc trước hạn. Dữ liệu giả."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from app import ai, backup, config, db, lessons, live, push, workflow
from conftest import add_user, login
from test_lessons_ai import L, env  # noqa: F401 — env là fixture dùng chung
from test_lessons_form import W_JS, gui
from test_lessons_moi import chuong, dot, gio, hai  # noqa: F401 — fixture dùng chung
from test_lessons_review import admins, tips, ticket
from test_lessons_triage import Y, bai, chup, dich, lam, rows  # noqa: F401 — bai là fixture dùng chung
from test_lessons_ui import chay, node
from test_wf_quyen import bat, nguoi

XET = ("lesson_view_all", "lesson_review")


def kho(c, who):
    r = login(c, who).get(f"{L}/library")
    assert r.status_code == 200, r.text
    return r.json()


def chu(c, who):
    return [x["text"] for x in kho(c, who)["items"] if x.get("text")]


def goi(c, iid, viec, who="tpsale", **kw):
    login(c, who)
    rv = db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (iid,))
    return c.post(f"{L}/ideas/{iid}/{viec}", json={"rev": rv["rev"] if rv else 0, **kw})


def su_kien(ten="Ngày hội", bai_hoc=None):
    with db.cursor() as con:
        return con.execute("INSERT INTO events(name,date,phase,lessons,created,created_by) VALUES(?,'2026-12-20',0,?,'2026-12-01','admin')", (ten, bai_hoc)).lastrowid


def bai_hoc(eid):
    return db.one("SELECT lessons FROM events WHERE id=?", (eid,))["lessons"]


def giai_phap(eid):
    return [r["body"] for r in db.rows("SELECT body FROM event_lessons WHERE event_id=? ORDER BY id", (eid,))]


@pytest.fixture(autouse=True)
def sale2(request):
    """Đồng nghiệp cùng phòng, không có quyền gì với bài của người khác."""
    if "client" in request.fixturenames:
        request.getfixturevalue("client")
        add_user("sale2", dept="SALE", display_name="SALE2")


@pytest.fixture()
def sk(env):  # noqa: F811
    """qly xét được bài và sửa được sự kiện; xetbai chỉ xét bài; suask chỉ sửa sự kiện; khong: nhóm chỉ có Bài Học của mình, không vào trang Sự kiện."""
    nguoi("qly", (*XET, "event_edit"), dept="MKT", pages=("workflow", "events"))
    nguoi("xetbai", XET, dept="MKT", pages=("workflow", "events"))
    nguoi("suask", ("event_edit",), dept="MKT", pages=("workflow", "events"))
    nguoi("khong", dept="KHO", pages=("timesheet",))
    env.eid = su_kien(bai_hoc="Dòng cũ\n")
    r = gui(login(env, "sale1"), Y, link={"event": env.eid})
    assert r.status_code == 200, r.text
    env.pid = r.json()["id"]
    env.ids = [x["id"] for x in rows(env.pid)]
    return env


# ---------------------------------------------------------------------------
# Thư viện chung
# ---------------------------------------------------------------------------
def test_chi_y_da_ghi_nhan_va_chia_se_moi_hien(sk):
    c, (a, b, x, d) = sk, sk.ids
    bat(c)
    assert chu(c, "khong") == []                                                                    # chưa xét thì không ai thấy
    assert lam(c, a, "ack", "qly", share=True, text=Y["good"][0]).json()["ok"]
    assert lam(c, b, "ack", "qly", share=True, text="Nên in tài liệu sớm hơn").json()["ok"]         # sửa câu chữ, bài gốc giữ nguyên
    assert lam(c, x, "ack", "qly").json()["ok"] and lam(c, d, "reject", "qly", reason="Lý do nội bộ").json()["ok"]
    assert set(chu(c, "khong")) == set(chu(c, "sale1")) == {Y["good"][0], "Nên in tài liệu sớm hơn"}
    assert rows(sk.pid)[1]["quote"] == Y["bad"][0]
    s = json.dumps(kho(c, "khong"), ensure_ascii=False)
    for kin in (Y["bad"][0], Y["bad"][1], Y["fix"][0], "Lý do nội bộ", "qly", "sale1", "SALE1", "post_id", "state", "Ngày hội"):
        assert kin not in s, kin                                                                    # không lộ bài gốc, người góp, người xét, sự kiện ngoài quyền
    q = [i for i in kho(c, "qly")["items"] if i["id"] == a][0]
    assert q["post_id"] == sk.pid and q["event"] == {"id": sk.eid, "name": "Ngày hội"} and q["by"] is None


def test_hoan_tac_an_va_khong_ap_dung_thi_bien_mat(bai):  # noqa: F811
    a, b = bai.ids[:2]
    lam(bai, a, "ack", share=True, text="Câu một")
    assert chu(bai, "sale2") == ["Câu một"]
    assert lam(bai, a, "reopen").json()["ok"] and chu(bai, "sale2") == []
    assert lam(bai, a, "ack").json()["ok"] and chu(bai, "sale2") == []                                # ghi nhận lại mà không chọn chia sẻ thì không tự hiện
    assert goi(bai, a, "share", on=True, text="Câu hai").json()["ok"] and chu(bai, "sale2") == ["Câu hai"]
    assert goi(bai, a, "share", on=False).json()["ok"] and chu(bai, "sale2") == []
    lam(bai, b, "ack", share=True, text="Câu ba")
    lam(bai, b, "reject", reason="Đã đổi cách làm")
    assert chu(bai, "sale2") == []


def test_y_ghi_nhan_tu_truoc_khong_tu_hien(bai):  # noqa: F811
    lam(bai, bai.ids[0], "ack")
    assert chu(bai, "tpsale") == []


def test_quyen_chia_se(bai):  # noqa: F811
    a = bai.ids[0]
    assert goi(bai, a, "share", on=True, text="x").status_code == 409                                 # chưa ghi nhận
    lam(bai, a, "ack")
    for who in ("sale1", "sale2", "tpkho"):
        assert goi(bai, a, "share", who, on=True, text="x").status_code in (403, 404), who
    assert goi(bai, a, "share", on=True, text="  ").status_code == 400 and goi(bai, a, "share", on=True, text="a" * 2001).status_code == 400
    r = bai.post(f"{L}/ideas/{a}/share", json={"rev": 0, "on": True, "text": "x"})
    assert r.status_code == 409 and chu(bai, "tpsale") == []                                         # đang nhìn bản cũ


def test_con_thong_tin_rieng_thi_hoi_lai(bai):  # noqa: F811
    a = bai.ids[0]
    truoc = rows(bai.pid)
    r = lam(bai, a, "ack", share=True, text="Gọi 0901234567 để xác nhận").json()
    assert r["ok"] is False and r["found"] and rows(bai.pid) == truoc and not db.rows("SELECT * FROM ls_shares")
    assert lam(bai, a, "ack", share=True, text="Gọi 0901234567 để xác nhận", pii_ok=True).json()["ok"]
    assert goi(bai, a, "share", on=True, text="Gọi 0901234568").json()["found"] and chu(bai, "sale2") == ["Gọi 0901234567 để xác nhận"]


def test_ten_nguoi_gop_chi_hien_khi_tu_chon(env):  # noqa: F811
    for ten in (True, None):
        kw = {} if ten is None else {"named": ten}
        pid = gui(login(env, "sale1"), {"good": [f"Ý {ten}"]}, **kw).json()["id"]
        lam(env, rows(pid)[0]["id"], "ack", share=True, text=f"Ý {ten}")
    ten = db.one("SELECT display_name n FROM crm_users WHERE username='sale1'")["n"]
    assert {x["text"]: x["by"] for x in kho(env, "sale2")["items"]} == {"Ý True": ten, "Ý None": None}


def test_nhap_giu_lua_chon_hien_ten(env):  # noqa: F811
    c = login(env, "sale1")
    c.put(f"{L}/draft", json={"round_id": None, "ideas": {"good": ["x"]}, "rev": "", "named": True})
    assert c.get(f"{L}/draft", params={"round_id": 0}).json()["draft"]["named"] is True


def test_vua_chia_se_vua_la_luu_y_chi_hien_mot_lan(bai):  # noqa: F811
    admins(bai.code, ["tpsale"])
    a = bai.ids[1]
    lam(bai, a, "ack", share=True, text="In sớm hơn")
    assert lam(bai, a, "approve", note="Chốt file in trước 3 ngày", **dich(bai)).json()["ok"]
    x, = kho(bai, "tpsale")["items"]
    assert (x["text"], x["note"], x["step_name"]) == ("In sớm hơn", "Chốt file in trước 3 ngày", "In tài liệu")
    assert tips(bai, ticket(bai, "In tài liệu")) == ["Chốt file in trước 3 ngày"]                    # thẻ vẫn hiện lưu ý, không hiện câu ở Thư viện


# ---------------------------------------------------------------------------
# Ghi nhận cả bài
# ---------------------------------------------------------------------------
def test_ghi_nhan_ca_bai_hoac_khong_gi_ca(bai):  # noqa: F811
    m = lambda ids, **kw: [{"id": i, "rev": 0, "share": True, "text": f"Câu {i}", **kw} for i in ids]  # noqa: E731
    gui_ = lambda items, who="tpsale", **kw: login(bai, who).post(f"{L}/posts/{bai.pid}/ack", json={"items": items, **kw})  # noqa: E731
    assert gui_(m(bai.ids), "sale2").status_code in (403, 404) and gui_(m(bai.ids), "tpkho").status_code in (403, 404)
    assert gui_([]).status_code == 400 and gui_(m([10 ** 6])).status_code == 400
    x = m(bai.ids)
    x[2]["text"] = "Gọi 0901234567"
    r = gui_(x).json()
    assert r["ok"] is False and list(r["found"]) == [str(bai.ids[2])]
    x[3]["rev"] = 7
    assert gui_(x, pii_ok=True).status_code == 409
    assert {i["state"] for i in rows(bai.pid)} == {"pending"} and not db.rows("SELECT * FROM ls_shares") and not db.rows("SELECT * FROM ls_audit") and chuong("sale1") == []
    x[3]["rev"], x[0]["share"] = 0, False
    assert gui_(x, pii_ok=True).json() == {"ok": True, "n": 4}
    assert {i["state"] for i in rows(bai.pid)} == {"noted"} and len(chu(bai, "sale2")) == 3
    assert [t for t, _ in chuong("sale1")] == ["Bài học bạn gửi đã được xem, 4 ý được duyệt"]


# ---------------------------------------------------------------------------
# Đưa vào bài học của sự kiện
# ---------------------------------------------------------------------------
def test_dua_vao_giai_phap_cua_su_kien(sk):
    a, b = sk.ids[0], sk.ids[3]
    assert goi(sk, a, "event", "qly", text="x").status_code == 409                                   # chưa ghi nhận
    for i in (a, b):
        lam(sk, i, "ack", "qly")
    khac = db.rows("SELECT * FROM events")
    r = goi(sk, a, "event", "qly", text="Đóng hàng từ hôm trước")
    assert r.status_code == 200, r.text
    assert goi(sk, b, "event", "qly", text="Chốt file sớm").json()["ok"]
    assert giai_phap(sk.eid) == ["Đóng hàng từ hôm trước", "Chốt file sớm"] and db.rows("SELECT * FROM events") == khac     # không đụng tới ô bài học và phần khác
    assert goi(sk, a, "event", "qly", text="lần hai").status_code == 409 and len(giai_phap(sk.eid)) == 2
    assert "Một ý bạn góp đã được đưa vào bài học của sự kiện" in [t for t, _ in chuong("sale1")] and not any("Ngày hội" in t for t, _ in chuong("sale1"))
    x = login(sk, "sale1").get(f"{L}/mine/{sk.pid}").json()["ideas"][0]
    assert x["event"] is True and "qly" not in json.dumps(x)
    lam(sk, a, "reopen", "qly")
    assert giai_phap(sk.eid) == ["Chốt file sớm"]                                                    # hoàn tác ghi nhận thì rút khỏi sự kiện


def test_dua_vao_su_kien_can_du_hai_quyen(sk):
    a = sk.ids[0]
    lam(sk, a, "ack", "qly")
    assert goi(sk, a, "event", "xetbai", text="x").status_code == 403                                 # xét được bài, không sửa được sự kiện
    for who in ("suask", "sale1", "khong"):
        assert goi(sk, a, "event", who, text="x").status_code in (403, 404), who
    nut = lambda who: login(sk, who).get(f"{L}/posts/{sk.pid}").json()["ideas"][0]["event"]  # noqa: E731
    assert nut("qly") == {"id": sk.eid, "name": "Ngày hội", "text": None, "can": True} and nut("xetbai") is None
    assert giai_phap(sk.eid) == []


def test_bai_khong_gan_su_kien_thi_khong_dua_duoc(sk):
    pid = gui(login(sk, "sale1"), {"good": ["Việc khác"]}).json()["id"]
    i = rows(pid)[0]["id"]
    lam(sk, i, "ack", "qly")
    assert goi(sk, i, "event", "qly", text="x").status_code == 400 and login(sk, "qly").get(f"{L}/posts/{pid}").json()["ideas"][0]["event"] is None


def test_hai_nguoi_cung_dua_chi_vao_mot_lan(sk):
    from app import lessons_share, main_auth
    a = sk.ids[0]
    lam(sk, a, "ack", "qly")
    u, rev = main_auth.resolve("qly"), db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (a,))["rev"]

    def mot(_):
        try:
            return lessons_share.to_event(a, {"rev": rev, "text": "Một lần"}, None, u)["ok"]
        except Exception as e:
            return getattr(e, "status_code", repr(e))
    with ThreadPoolExecutor(4) as ex:
        kq = list(ex.map(mot, range(4)))
    assert sorted(map(str, kq)) == ["409", "409", "409", "True"] and giai_phap(sk.eid) == ["Một lần"]


def test_trang_su_kien_cu_khong_ghi_de_mat_chu_moi(sk):
    luu = lambda **b: login(sk, "qly").post("/api/events", json={"id": sk.eid, **b})  # noqa: E731
    assert luu(lessons="Dòng cũ\nÝ mới", was="Dòng cũ\n").status_code == 200
    assert luu(lessons="Bản cũ sửa", was="Dòng cũ").status_code == 409 and "Ý mới" in bai_hoc(sk.eid)
    assert luu(lessons="Đã sửa", was=bai_hoc(sk.eid)).status_code == 200 and bai_hoc(sk.eid) == "Đã sửa"
    assert luu(lessons="Trang bản trước").status_code == 200                                         # trang mở từ bản CRM cũ vẫn lưu được


# ---------------------------------------------------------------------------
# Hữu ích
# ---------------------------------------------------------------------------
def test_huu_ich_moi_nguoi_mot_luot(bai):  # noqa: F811
    a, b = bai.ids[:2]
    for i in (a, b):
        lam(bai, i, "ack", share=True, text=f"Câu {i}")
    bam = lambda who, i, on=True: login(bai, who).put(f"{L}/library/{i}/useful", json={"on": on})  # noqa: E731
    assert bam("sale2", a).json() == {"ok": True, "useful": 1, "me": True} and bam("sale2", a).json()["useful"] == 1
    assert bam("tpkho", a).json()["useful"] == 2 and [x["id"] for x in kho(bai, "sale2")["items"]] == [a, b]      # nhiều lượt đứng trước
    assert bam("sale2", a, False).json() == {"ok": True, "useful": 1, "me": False}
    assert bam("sale1", a).status_code == 400 and [x for x in kho(bai, "sale1")["items"] if x["id"] == a][0]["own"]
    assert bam("sale2", bai.ids[2]).status_code == 404 and bam("sale2", 10 ** 6).status_code == 404
    lam(bai, a, "reopen")
    assert bam("sale2", a).status_code == 404
    bai.cookies.clear()
    assert bai.put(f"{L}/library/{b}/useful", json={"on": True}).status_code == 401


# ---------------------------------------------------------------------------
# Báo kết quả cho người góp
# ---------------------------------------------------------------------------
def test_bao_mot_tin_khi_xet_xong_ca_bai(bai):  # noqa: F811
    a, b, c, d = bai.ids
    truoc = chup()
    lam(bai, a, "ack")
    lam(bai, b, "ack")
    lam(bai, c, "reject", reason="Kín")
    assert chuong("sale1") == []
    lam(bai, d, "ack")
    assert chuong("sale1") == [("Bài học bạn gửi đã được xem, 3 ý được duyệt", "#workflow/lessons/mine")]
    lam(bai, d, "reopen")
    lam(bai, d, "ack")
    assert len(chuong("sale1")) == 1 and chup() == truoc                                            # hoàn tác rồi ghi nhận lại không báo lần nữa


def test_khong_ap_dung_het_thi_khong_bao(bai):  # noqa: F811
    for i in bai.ids:
        lam(bai, i, "reject", reason="Kín")
    assert chuong("sale1") == []


def test_ap_dung_thi_bao(bai):  # noqa: F811
    admins(bai.code, ["tpsale"])
    lam(bai, bai.ids[1], "ack")
    lam(bai, bai.ids[1], "approve", note="Chốt file in trước 3 ngày", **dich(bai))
    assert [t for t, _ in chuong("sale1")] == ["Một ý bạn góp đã thành lưu ý cho người làm quy trình"]


# ---------------------------------------------------------------------------
# Nhắc trước hạn 1 ngày
# ---------------------------------------------------------------------------
def nhac(s):
    return lessons.remind(datetime.fromisoformat(s))


def test_nhac_nguoi_chua_gui_mot_lan(hai, gio):  # noqa: F811
    c = hai
    gio("2026-12-20T09:00:00")
    rid = dot(c, "2026-12-25T17:30").json()["id"]
    gui(login(c, "co"), Y, rid)
    n = len(chuong("co")), len(chuong("khong"))
    assert nhac("2026-12-23T10:00:00") == 0 and nhac("2026-12-24T07:59:00") == 0                      # chưa tới ngày trước hạn, chưa 8h
    assert nhac("2026-12-24T08:01:00") == 1 and nhac("2026-12-24T08:06:00") == 0 and nhac("2026-12-25T09:00:00") == 0
    assert chuong("khong")[n[1]:] == [("Bạn chưa góp bài học: Tháng 12. Hạn gửi 17:30 ngày 25/12/2026", "#workflow/lessons/mine")] and len(chuong("co")) == n[0]
    gio("2026-12-24T10:00:00")
    login(c, "sep").post(f"{L}/rounds/{rid}", json={"title": "Tháng 12", "deadline": "2026-12-28T17:30"})
    assert nhac("2026-12-24T12:00:00") == 0 and nhac("2026-12-27T09:00:00") == 1                      # đổi hạn thì nhắc theo hạn mới


def test_nhac_khong_don_khong_nham(hai, gio):  # noqa: F811
    gio("2026-12-24T09:00:00")
    rid = dot(hai, "2026-12-25T17:30").json()["id"]
    assert nhac("2026-12-24T10:00:00") == 0                                                       # vừa báo tạo đợt xong
    with db.cursor() as con:
        con.execute("UPDATE ls_rounds SET closed='x' WHERE id=?", (rid,))
    assert nhac("2026-12-25T09:00:00") == 0                                                       # đợt đã đóng
    with db.cursor() as con:
        con.execute("UPDATE ls_rounds SET closed=NULL WHERE id=?", (rid,))
        con.execute("UPDATE crm_users SET active=0 WHERE username='co'")
    workflow._pcache.clear()
    assert nhac("2026-12-25T21:00:00") == 0 and nhac("2026-12-25T18:00:00") == 0                    # buổi tối, đã quá hạn
    assert nhac("2026-12-25T09:00:00") == 1                                                       # tài khoản đã khoá thì bỏ qua


def test_nhac_o_ban_thu_khong_gui_ra_ngoai(hai, gio, monkeypatch):  # noqa: F811
    ra = []
    monkeypatch.setattr(push, "_spawn", lambda *a: ra.append(a))
    gio("2026-12-20T09:00:00")
    dot(hai, "2026-12-25T17:30")
    monkeypatch.setattr(config, "TEST_MODE", True)
    with db.cursor() as con:
        con.execute("INSERT INTO push_subs(username,endpoint,p256dh,auth,ua,created) VALUES('khong','https://x/k','k','a','','2026-12-01')")
    assert nhac("2026-12-24T09:00:00") == 2 and ra == []


# ---------------------------------------------------------------------------
# Danh sách Bài gửi, tổng kết sự kiện, nền
# ---------------------------------------------------------------------------
def test_danh_sach_can_xet_va_da_xet(bai):  # noqa: F811
    p2 = gui(login(bai, "sale2"), {"good": ["Một ý"]}).json()["id"]
    s = lambda x="", **q: login(bai, "tpsale").get(f"{L}/summary", params={"xet": x, **q}).json()  # noqa: E731
    lam(bai, rows(p2)[0]["id"], "ack")
    lam(bai, bai.ids[0], "ack")
    r = s("todo")
    assert [(p["id"], p["left"], p["ideas"]) for p in r["posts"]] == [(bai.pid, 1, 4)] and r["views"] == {"todo": 1, "ok": 1, "no": 0, "": 2} and r["total"] == 1
    assert [p["id"] for p in s("ok")["posts"]] == [p2] == [p["id"] for p in s("done")["posts"]] and s()["total"] == 2   # done: trang mở từ bản trước
    assert login(bai, "tpsale").get(f"{L}/summary", params={"xet": "bậy"}).status_code == 400
    can = login(bai, "tpsale").get(L).json()["can"]
    assert (can["review"], can["posts"], can["ba"]) == (1, 1, None)


def test_tong_ket_su_kien_bao_con_thieu_cho_nguoi_quan_ly(sk):
    a, b = sk.ids[:2]
    lam(sk, a, "ack", "qly", share=True, text="Câu một")
    lam(sk, b, "ack", "qly")
    assert kho(sk, "qly")["left"] == {str(sk.eid): {"wait": 1, "off": 1}} and kho(sk, "sale2")["left"] == {} == kho(sk, "khong")["left"]


def test_bang_moi_co_sao_luu_tro_ly_khong_doc():
    for t in ("ls_shares", "ls_to_event", "ls_useful", "ls_told", "ls_trash"):
        assert t in backup.TABLES and t in ai.DENY_TABLES
    assert "lsp" in live.AREA_PAGES


def test_khong_ap_dung_nhieu_y_mot_luot(bai):
    a, b = bai.ids[:2]
    gui_ = lambda items, who="tpsale", **kw: login(bai, who).post(f"{L}/posts/{bai.pid}/reject", json={"items": items, **kw})  # noqa: E731
    tt = lambda: [r["state"] for r in db.rows("SELECT state FROM ls_ideas WHERE id IN (?,?) ORDER BY id", (a, b))]  # noqa: E731
    hai = [{"id": a, "rev": 0}, {"id": b, "rev": 0}]
    assert gui_(hai).status_code == 400 and gui_([], reason="x").status_code == 400                    # thiếu lý do, chưa chọn ý
    assert gui_(hai, "sale2", reason="x").status_code in (403, 404)
    assert gui_([hai[0], {"id": b, "rev": 7}], reason="x").status_code == 409 and tt() == ["pending"] * 2   # một ý vừa đổi thì không ghi ý nào
    assert gui_(hai, reason="Lý do nội bộ", reply="Cảm ơn bạn").json() == {"ok": True, "n": 2} and tt() == ["rejected"] * 2
    assert [r["body"] for r in db.rows("SELECT body FROM ls_replies WHERE idea_id IN (?,?)", (a, b))] == ["Cảm ơn bạn"] * 2


# ---------------------------------------------------------------------------
# Giao diện (Node)
# ---------------------------------------------------------------------------
F_JS = r"""
const F=(id,o={})=>Y(id,{no:id,src:'form',grp:'good',status:'own',link:null,note:'',reason:'',thread:[],prop:null,dup:null,mock:false,can_edit:false,can_close:false,acts:['ack','ask','improve','dup','reject'],share:null,can_share:false,event:null,...o});
const DP=(I,o={})=>({post:{id:9,name:'An',dept:'SALE',kind:'lesson',at:'2026-12-24T10:00',body:'',parts:{good:[I[0].quote],bad:I.slice(1).map(x=>x.quote)}},ideas:I,targets:T,viewable:T,mode:'off',admin:false,review:true,ai:null,...o});
"""


@node
def test_giao_dien_doc_bai_va_xet_tung_y(tmp_path):
    chay(F_JS + r"""
L().tab='sum';L().post=9;L().q=[8,9,10];const I=[F(1),F(2,{grp:'bad',quote:'Chưa tốt <img>'})];L().d=D();L().p=DP(I);let h=lsDetHTML();
dung('mỗi ý in một lần',h.split('câu gốc 1').length===2&&!h.includes('<img>'));dung('chia nhóm',h.indexOf('Điểm làm tốt cần duy trì')<h.indexOf('Điểm chưa tốt')&&!h.includes('Đề xuất giải pháp'));
dung('còn mấy ý, bài thứ mấy',h.includes('Còn 2 ý chờ duyệt')&&h.includes('Bài 2/3')&&h.includes('Bài sau')&&h.includes('Duyệt cả bài'));dung('không còn chữ thừa',!/Bằng chứng gốc|Nguyên văn|Thao tác khác<|Mỗi ý xử lý riêng/.test(h));
dung('một chạm với ý Làm tốt, ý Chưa tốt thì xem lại chữ',lsQuick(I[0])&&!lsQuick(I[1]));dung('không có nút xen giữa các ý, chỉ một nút cuối bài',h.split('lsch').length===3&&!/lsAck\(|lsWhy\(/.test(h)&&h.split('btn primary').length===2&&h.indexOf('lsAll()')>h.indexOf('id="lsI2"'));dung('bỏ dòng hướng dẫn và nút …',!h.includes('cả công ty sẽ đọc')&&!h.includes('>…<'));
L().p=DP([F(1,{state:'noted',acts:['reopen','propose'],can_share:true,share:{on:true,text:'Câu đã sửa'},event:{name:'Hội',text:null,can:true}}),F(2,{state:'rejected',grp:'bad',acts:['reopen'],reason_out:'x'})]);h=lsDetHTML();
dung('ghi nhận xong chỉ còn một dòng',['Đã duyệt','Có ở Thư viện','Câu đã sửa'].every(t=>h.includes(t))&&!h.includes('Có bản nháp')&&!h.includes('Hoàn tác'));dung('hết việc',h.includes('Đã xử lý')&&!h.includes('Duyệt cả bài'));
lsMkT(1,true);h=lsPkHTML();dung('chọn ý đã ghi nhận thì có bước tiếp',['Đưa vào sự kiện…','Đưa vào quy trình','Sửa câu ở Thư viện…','>Ẩn<','Hoàn tác'].every(t=>h.includes(t))&&!h.includes('Duyệt'));lsMkT(2,true);dung('ý đã xét chọn từng ý một',lsMk().join()==='2'&&lsPkHTML().includes('Đưa về chờ duyệt'));
L().p={...DP([F(1)]),post:{...DP([F(1)]).post,parts:null,body:'cả bài cũ'},ideas:[]};h=lsDetHTML();dung('bài cũ: đọc bài rồi xét',h.includes('cả bài cũ')&&h.includes('Mở để duyệt'));
L().p=DP([F(1)],{review:false});L().p.ideas[0].acts=[];dung('chỉ xem thì không có nút xét, không có ô chọn',!/lsAck|lsUp|lsAll\(|lsMkT/.test(lsDetHTML()));
L().q=[9];dung('bài cuối thì không có Bài sau',!lsDetHTML().includes('Bài sau'));""", tmp_path)


@node
def test_giao_dien_ghi_nhan_goi_dung(tmp_path):
    chay(F_JS + r"""
L().post=9;L().d=D();L().p=DP([F(1),F(2,{grp:'bad'})]);globalThis.wfReload=async()=>{};let gui=[];const api0=api;tra={'/wf/lessons/ideas/1':{ok:false,found:['0901']},'/wf/lessons/posts/9/ack':{ok:false,found:{2:['0901']}}};
await lsAck(1);dung('còn thông tin riêng thì mở ra xem lại',state.wf.lsSh.id===1&&state.wf.lsSh.found[0]==='0901');
await lsAck(2);dung('ý Chưa tốt không gửi ngay',state.wf.lsSh.id===2&&!goi.some(u=>u.endsWith('/ideas/2')));
lsAll();dung('cả bài: đủ ý',state.wf.lsAl.items.length===2&&state.wf.lsAl.items.every(x=>x.share));await lsAllGo();dung('cả bài: báo ý cần xem lại',state.wf.lsAl.found[2][0]==='0901');""", tmp_path)


@node
def test_giao_dien_chon_y(tmp_path):
    chay(F_JS + r"""
L().post=9;L().q=[9];L().d=D();L().p=DP([F(1),F(2,{grp:'bad'}),F(3,{state:'noted',acts:['reopen']})]);globalThis.wfReload=async()=>{};
dung('chưa chọn: các ý còn lại',lsPkHTML().includes('Duyệt 2 ý còn lại'));lsMkT(1,true);let h=lsPkHTML();
dung('một ý: đủ bốn việc',['Duyệt<','Từ chối…','Hỏi lại người gửi…','Trùng ý khác…'].every(t=>h.includes(t))&&!h.includes('cải tiến')&&!h.includes('>…<'));
lsMkT(2,true);h=lsPkHTML();dung('nhiều ý: hai việc',h.includes('Duyệt 2 ý')&&h.includes("lsWhy('reject',[1,2])")&&!h.includes('Hỏi lại')&&!h.includes('Trùng'));dung('ý được chọn sáng lên',lsIdea(L().p.ideas[0]).includes(' lsch on"'));
lsAll([2]);dung('chỉ ghi nhận ý đã chọn',state.wf.lsAl.items.map(x=>x.id).join()==='2');lsMkT(3,true);dung('ý đã xét không chọn chung',lsMk().join()==='3');lsMkT(1,true);dung('quay lại ý chờ xét',lsMk().join()==='1');lsMkT(1,false);dung('bỏ chọn',lsPkHTML().includes('ý còn lại'));
lsMkT(1,true);L().post=10;dung('sang bài khác thì bỏ chọn',lsMk().length===0);L().post=9;lsMkT(1,true);lsDone(1);dung('xét xong thì bỏ chọn',lsMk().length===0);
L().p=DP([F(1)]);dung('bài một ý: hiện nút luôn, không cần chọn',lsPkHTML().includes('Từ chối…')&&!lsDetHTML().includes('type="checkbox"'));""", tmp_path)


@node
def test_giao_dien_bai_gui_va_thu_vien(tmp_path):
    chay(r"""
const p=(id,o)=>({id,name:'Người '+id,dept:'SALE',kind:'lesson',at:'2026-12-24T10:00',body:'chữ '+id,ideas:3,left:2,asks:0,states:{},...o}),S=(P,o={})=>({rounds:[{id:1,title:'Đợt A',sent:1,total:4,deadline:'2099-01-01'}],round:null,depts:[],members:[],posts:P,total:P.length,views:{todo:1,done:1,'':2},...o});
L().tab='sum';L().xet='todo';L().d=D({posts:1,ba:null});L().s=S([p(1),p(2,{ideas:null}),p(3,{left:0,ok:true})]);let h=lsSumHTML();
dung('mỗi bài một dòng',h.split('class="lspr"').length===4&&h.includes('Còn 2 ý')&&h.includes('Chưa duyệt')&&h.includes('>Đã duyệt</span>')&&h.includes('Bài tự gửi'));dung('bỏ ô số to',!h.includes('lsst'));dung('đợt đang mở vẫn thấy',h.includes('Đã gửi <b>1/4</b>'));
dung('bộ lọc gom vào một nút',!h.includes('<select'));L().fl=true;dung('mở lọc',lsSumHTML().includes('Lọc theo đợt'));L().s=S([]);dung('hết bài cần xét',lsSumHTML().includes('Không còn bài nào chờ duyệt'));
h=lsHTML();dung('thẻ theo quyền',h.includes('Bài gửi (1)')&&!h.includes('Đề nghị quy trình')&&h.includes('Thư viện'));L().d=D({posts:0,ba:2});dung('BA có mục riêng',lsHTML().includes('Đề nghị quy trình (2)'));
const x=(id,o)=>({id,text:'Câu '+id,grp:'good',dept:'SALE',at:'2026-12-24',by:null,event:{id:5,name:'Ngày hội'},useful:0,me:false,own:false,...o});L().tab='lib';L().lib={items:[x(1),x(2,{grp:'bad',event:null,text:'<img>'}),x(3,{grp:'fix',own:true})],left:{5:{wait:2,off:1}}};
h=lsLibHTML();dung('đếm, không chèn HTML',h.includes('3 bài học')&&!h.includes('<img>'));dung('ý của mình không tự bấm Hữu ích',!h.includes('lsUse(3)')&&h.includes('lsUse(1)'));
L().lev='5';h=lsLibHTML();dung('tổng kết sự kiện ba nhóm',h.includes('Tổng kết: Ngày hội')&&h.includes('In trang này')&&h.includes('2 ý chưa duyệt, 1 ý đã duyệt')&&h.indexOf('Câu 1')<h.indexOf('Câu 3')&&!h.includes('lsUse(2)'));
L().lev='';L().lq='ngay hoi';dung('tìm theo sự kiện',lsLibList().includes('2/3 bài học'));""", tmp_path)


@node
def test_giao_dien_form_gon_va_hien_ten(tmp_path):
    chay(W_JS + r"""
const w=moi();lswLoad(w,null);dung('mỗi nhóm một ô',['good','bad','fix'].every(k=>w.d[k].length===1)&&lswHTML(w).split('<textarea').length===4&&!w.nm);
w.d.good[0]='x';w.view='review';dung('mặc định không kèm tên',lswHTML(w).includes('không kèm tên bạn'));w.nm=true;dung('chọn hiện tên',lswHTML(w).includes('kèm tên bạn')&&!lswHTML(w).includes('không kèm tên bạn'));
lswLoad(w,{rev:'r',at:'2026-12-24T09:00:00',ideas:{good:['a','b']},named:true});dung('mở lại nháp giữ lựa chọn',w.nm===true&&w.d.good.length===2);""", tmp_path)
