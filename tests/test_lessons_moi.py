"""Bài Học: ai cũng góp được bài dù nhóm chưa tích Quy trình; hạn gửi có giờ; thông báo khi tạo đợt, đổi hạn, mở lại. Dữ liệu giả."""
from datetime import datetime

import pytest

from app import config, db, lessons, push, workflow
from conftest import login
from test_lessons_ai import ADMIN, L, env  # noqa: F401 — env là fixture dùng chung
from test_lessons_form import gui
from test_lessons_triage import Y
from test_wf_quyen import W, bat, ma, nguoi


@pytest.fixture()
def gio(monkeypatch):
    """Đặt giờ hệ thống của Quy trình."""
    return lambda s: monkeypatch.setattr(workflow, "_now", lambda: datetime.fromisoformat(s))


def dot(c, deadline="2099-01-01T17:30", who="sep", **kw):
    return login(c, who).post(f"{L}/rounds", json={"title": "Tháng 12", "deadline": deadline, "users": ["khong", "co"], **kw})


def chuong(u):
    return [(r["text"], r["link"]) for r in db.rows("SELECT text, link FROM notifications WHERE username=? ORDER BY id", (u,))]


@pytest.fixture()
def hai(env):  # noqa: F811
    """co: nhóm có tích Quy trình; khong: nhóm không tích, dù có đủ quyền quản lý quy trình. Ô Quy trình đang có hiệu lực."""
    nguoi("co", dept="SALE")
    nguoi("khong", ("wf_manage", "wf_ba_all", "wf_view_all"), dept="SALE", pages=("events",))
    bat(env)
    return env


def test_khong_tich_quy_trinh_van_gop_duoc_bai(hai):
    c = hai
    rid = dot(c)
    assert rid.status_code == 200 and rid.json()["members"] == 2, rid.text
    rid = rid.json()["id"]
    me = login(c, "khong")
    assert [r["id"] for r in me.get(L).json()["rounds"]] == [rid] and [r["id"] for r in me.get(f"{L}/todo").json()["items"]] == [rid]
    r = gui(login(c, "khong"), Y, rid)
    assert r.status_code == 200, r.text
    assert ma(c, "khong", f"/lessons/mine/{r.json()['id']}") == 200 and gui(login(c, "khong"), Y).status_code == 200


def test_khong_tich_thi_khong_lo_quy_trinh(hai):
    c = hai
    assert all(ma(c, "khong", p) == 403 for p in ("", "/count", "/my", "/board", "/lessons/summary", "/lessons/ideas"))
    assert login(c, "khong").post(f"{L}/tickets/1", json={"body": "x"}).status_code == 403
    assert login(c, "khong").post(f"{W}/templates", json={"name": "x"}).status_code == 403
    assert login(c, "khong").get(f"{L}/links").json()["tpls"] == [] and login(c, "co").get(f"{L}/links").json()["tpls"]
    assert login(c, "khong").get(f"{L}/library").json()["items"] == []
    d = login(c, "khong").get(L).json()
    assert not (d["can"]["create"] or d["can"]["summary"] or d["can"]["queue"]) and d["people"] == []


def test_chua_dang_nhap_thi_chan(hai):
    hai.cookies.clear()
    assert hai.get(L).status_code == 401 and hai.post(L, json={"body": "x"}).status_code == 401


def test_han_gui_tinh_toi_phut(hai, gio):
    c = hai
    gio("2026-12-20T09:00:00")
    assert dot(c, "2026-12-20T09:00").status_code == 400 and dot(c, "2026-12-20T08:00").status_code == 400
    assert all(dot(c, x).status_code == 400 for x in ("", "2026-12-20T", "2026-12-20T25:00", "bậy"))
    rid = dot(c, "2026-12-20T17:30").json()["id"]
    over = lambda: login(c, "co").get(L).json()["rounds"][0]["over"]  # noqa: E731
    gio("2026-12-20T17:30:59")
    assert not over() and gui(login(c, "khong"), Y, rid).status_code == 200
    gio("2026-12-20T17:31:00")
    assert over() and gui(login(c, "co"), Y, rid).status_code == 200                    # quá hạn vẫn gửi được, có ghi là trễ
    s = login(c, "sep").get(f"{L}/summary", params={"show": rid}).json()
    assert {m["username"]: m["late"] for m in s["members"]} == {"khong": False, "co": True}


def test_dot_cu_chi_co_ngay_tinh_het_ngay():
    assert not lessons._past("2026-12-20T23:59:30", "2026-12-20") and lessons._past("2026-12-21T00:00:00", "2026-12-20")


def test_tao_dot_bao_dung_nguoi_kem_han(hai):
    dot(hai, users=["khong", "co", "sep"])
    bao = [("Mời bạn góp bài học: Tháng 12. Hạn gửi 17:30 ngày 01/01/2099", "#workflow/lessons/mine")]
    assert chuong("khong") == bao and chuong("co") == bao and chuong("sep") == [] and chuong("sale1") == []


def test_doi_han_mo_lai_chi_bao_nguoi_chua_gui(hai):
    c = hai
    rid = dot(c).json()["id"]
    gui(login(c, "co"), Y, rid)
    sua = lambda **b: login(c, "sep").post(f"{L}/rounds/{rid}", json=b)  # noqa: E731
    n = len(chuong("khong")), len(chuong("co"))
    assert sua(title="Tháng 12", deadline="2099-01-01T17:30", note="x").status_code == 200 and sua(closed=True).status_code == 200
    assert (len(chuong("khong")), len(chuong("co"))) == n                               # không đổi hạn, đóng đợt: không báo
    assert sua(closed=False).status_code == 200 and sua(deadline="2099-01-02T08:00").status_code == 200
    assert [t for t, _ in chuong("khong")[n[0]:]] == ["Đợt góp bài học “Tháng 12” mở lại: hạn gửi 17:30 ngày 01/01/2099",
                                                    "Đợt góp bài học “Tháng 12” đổi hạn: hạn gửi 08:00 ngày 02/01/2099"]
    assert len(chuong("co")) == n[1]


def test_sua_dot_cu_khong_doi_han_thi_khong_bao(hai):
    c = hai
    rid = dot(c).json()["id"]
    with db.cursor() as con:
        con.execute("UPDATE ls_rounds SET deadline='2020-01-01' WHERE id=?", (rid,))
    n = len(chuong("khong"))
    r = login(c, "sep").post(f"{L}/rounds/{rid}", json={"title": "Tên mới", "deadline": "2020-01-01T23:59"})
    assert r.status_code == 200 and len(chuong("khong")) == n and db.one("SELECT deadline FROM ls_rounds WHERE id=?", (rid,))["deadline"] == "2020-01-01"


def test_tao_dot_day_ra_thiet_bi(hai, monkeypatch):
    """Dịch vụ đẩy được giả lập, không gửi ra ngoài."""
    gui_di = []
    monkeypatch.setattr(config, "TEST_MODE", False)
    monkeypatch.setattr(push, "_spawn", lambda fn, subs, payload, unread: gui_di.append((sorted(s["username"] for s in subs), payload)))
    with db.cursor() as con:
        for u in ("khong", "sale1"):
            con.execute("INSERT INTO push_subs(username,endpoint,p256dh,auth,ua,created) VALUES(?,?,'k','a','','2026-12-01')", (u, "https://x/" + u))
    dot(hai)
    assert [(u, p["url"]) for u, p in gui_di] == [(["khong"], "/#workflow/lessons/mine")] and "17:30 ngày 01/01/2099" in gui_di[0][1]["body"]


def test_nguoi_tao_dot_khong_vao_quy_trinh_van_chon_duoc_nguoi(hai):
    nguoi("tp", ("lesson_round_dept",), dept="SALE", pages=("events",))
    d = login(hai, "tp").get(L).json()
    assert d["can"]["create"] and {"co", "khong"} <= {p["username"] for p in d["people"]}
    assert dot(hai, who="tp").status_code == 200 and login(hai, *ADMIN).get(L).json()["people"]
