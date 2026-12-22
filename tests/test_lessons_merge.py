"""Sprint 4.1: gộp ý trùng, báo lưu ý ở bước vừa tới, trạng thái từng ý cho người gửi. Dữ liệu giả, AI là mô phỏng, không gọi mạng."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app import ai, backup, db, lessons_review, main_auth, workflow
from conftest import login
from test_lessons_ai import ADMIN, L, env, run, save  # noqa: F401 — env là fixture dùng chung
from test_lessons_report import dot, iid, lib, rep, viewers  # noqa: F401 — dot là fixture dùng chung
from test_lessons_review import act, admins, frozen, ticket, tips

NOTE = "Đếm hai lượt trước khi đóng thùng"


@pytest.fixture()
def gop(dot):  # noqa: F811
    """Ý A (sale1) đã công bố bởi tpsale; ý C (kho1) trùng, còn chờ xét."""
    dot.a, dot.b, dot.c, dot.h = map(iid, dot.p)
    assert act(dot, dot.a, "approve", note=NOTE).status_code == 200
    return dot


def merge(c, i, into, who="admin", **kw):
    login(c, *ADMIN) if who == "admin" else login(c, who)
    rev = lambda k: (db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (k,)) or {"rev": 0})["rev"]  # noqa: E731
    return c.post(f"{L}/ideas/{i}", json={"action": "merge", "rev": rev(i), "into": into, "into_rev": rev(into), "ver": workflow.template(c.code)["ver"], **kw})


def options(c, i, who="admin"):
    login(c, *ADMIN) if who == "admin" else login(c, who)
    return c.get(f"{L}/ideas/{i}/merge")


def stop(c, i):
    return act(c, i, "stop", rev=db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (i,))["rev"], reason="Lý do riêng")


def mine(c, pid, who):
    return login(c, who).get(f"{L}/mine/{pid}")


def state(i):
    return db.one("SELECT state FROM ls_ideas WHERE id=?", (i,))["state"]


# --- Gộp -------------------------------------------------------------------
def test_gop_xem_truoc_xac_nhan_va_bao_cao(gop):
    t, before, goc = ticket(gop, "Kiểm đếm hàng mẫu"), frozen(), db.rows("SELECT id,quote,issue,note,tpl,step_id FROM ls_ideas")
    frozen0 = frozen()
    o = options(gop, gop.c)
    assert [(x["id"], x["note"]) for x in o.json()["items"]] == [(gop.a, NOTE)] and "SALE1" not in o.text and "quote" not in o.text
    p = merge(gop, gop.c, gop.a, dry=True).json()["preview"]
    assert p["note"] == NOTE and p["target"]["step_name"] == "Kiểm đếm hàng mẫu" and state(gop.c) == "pending" and not db.rows("SELECT * FROM ls_merges")
    assert merge(gop, gop.c, gop.a).json()["state"] == "merged"
    assert db.one("SELECT COUNT(*) n FROM ls_notes")["n"] == 1 and tips(gop, t) == [NOTE] and len(lib(gop, "sep")) == 1       # không nhân đôi lưu ý
    assert frozen() == frozen0 == before and db.rows("SELECT id,quote,issue,note,tpl,step_id FROM ls_ideas") == goc
    m, g = db.one("SELECT * FROM ls_merges"), db.rows("SELECT * FROM ls_audit WHERE idea_id=?", (gop.c,))
    assert (m["into_id"], m["by"]) == (gop.a, "admin") and m["at"] and [(x["action"], x["by"]) for x in g] == [("merge", "admin")]
    assert json.loads(g[0]["after"])["into"] == gop.a and json.loads(g[0]["before"])["state"] == "pending"
    d = rep(gop)
    assert (d["themes"][0]["people"], d["applied_tpls"]) == (2, 1)
    assert {s["key"]: s["n"] for s in d["states"] if s["n"]} == {"approved": 1, "merged": 1, "pending": 2}
    q = login(gop, *ADMIN).get(f"{L}/ideas?state=merged")
    assert [x["id"] for x in q.json()["items"]] == [gop.c] and '"into"' not in q.text


def test_gop_dem_chung_du_cau_chu_khac_nhau(gop):
    """Người duyệt gộp ý mà cách gom theo chữ để riêng: báo cáo đếm chung người đóng góp."""
    assert len(rep(gop)["themes"]) == 2 and merge(gop, gop.h, gop.a, who="tpsale").status_code == 200
    d = rep(gop)
    assert [t["people"] for t in d["themes"]] == [3] and d["themes"][0]["times"] == 4


def test_gop_kiem_quyen_ca_nguon_va_dich(gop):
    assert merge(gop, gop.c, gop.a, who="tpsale").status_code == options(gop, gop.c, "tpsale").status_code == 403         # không quản lý bài của Kho
    for who in ("sep", "tpkho", "kho1"):
        assert merge(gop, gop.c, gop.a, who=who).status_code == options(gop, gop.c, who).status_code == 403, who
    admins(gop.code, ["tpsale", "tpkho"])                       # tpkho xét được ý C nhưng không quản lý bài nguồn của lưu ý A
    r = merge(gop, gop.c, gop.a, who="tpkho")
    x = merge(gop, gop.c, 99999, who="tpkho", into_rev=1)
    assert r.status_code == x.status_code == 403 and r.json() == x.json()                                                 # không dò được ý có thật hay không
    o = options(gop, gop.c, "tpkho")
    assert o.status_code == 200 and o.json()["items"] == [] and NOTE not in o.text
    d = login(gop, "tpkho").get(f"{L}/posts/{gop.p[2]}").json()["ideas"][0]
    assert d["can_close"] and not d["can_merge"] and state(gop.c) == "pending"
    assert login(gop, *ADMIN).get(f"{L}/posts/{gop.p[2]}").json()["ideas"][0]["can_merge"]


def test_gop_sai_dich(gop):
    assert merge(gop, gop.c, gop.b, into_rev=0).status_code == 403                 # ý chưa công bố
    assert merge(gop, gop.a, gop.a).status_code == 409                             # đã duyệt, không gộp vào chính nó
    for bad in (None, "1", True):
        assert merge(gop, gop.c, bad).status_code == 400
    khac = run(gop, gop.todo)["ideas"][0]["id"]                                     # cùng quy trình, khác bước
    assert options(gop, khac).json()["items"] == [] and merge(gop, khac, gop.a).status_code == 400
    assert merge(gop, gop.c, gop.a, ver=999).status_code == merge(gop, gop.c, gop.a, into_rev=9).status_code == merge(gop, gop.c, gop.a, rev=5).status_code == 409
    s = workflow.template(gop.code)["steps"]
    save(gop, gop.code, [{**x, "guide": "Việc khác hẳn"} for x in s])               # nội dung bước đổi: lưu ý hết hiệu lực
    assert options(gop, gop.c).json()["items"] == [] and merge(gop, gop.c, gop.a).status_code == 409 and state(gop.c) == "pending"


def test_khong_gop_vong_khong_gop_tiep(gop):
    assert merge(gop, gop.c, gop.a).status_code == 200
    assert merge(gop, gop.b, gop.c, into_rev=1).status_code == 403                  # đích phải có lưu ý riêng
    assert merge(gop, gop.a, gop.c, into_rev=1).status_code == 409
    assert merge(gop, gop.b, gop.a, who="tpsale").status_code == 200
    assert db.one("SELECT COUNT(*) n FROM ls_merges WHERE into_id IN (SELECT idea_id FROM ls_merges)")["n"] == 0


def test_bam_doi_va_xung_dot(gop):
    user = main_auth.resolve("tpsale")
    body = {"action": "merge", "rev": 0, "into": gop.a, "into_rev": 1, "ver": workflow.template(gop.code)["ver"]}

    def go(k):
        try:
            lessons_review.decide(gop.b, dict(body) if k % 2 else {"action": "reject", "rev": 0, "reason": "Trùng"}, user)
            return 200
        except HTTPException as e:
            return e.status_code
    with ThreadPoolExecutor(8) as ex:
        out = list(ex.map(go, range(8)))
    assert sorted(out) == [200] + [409] * 7
    assert db.one("SELECT COUNT(*) n FROM ls_audit WHERE idea_id=?", (gop.b,))["n"] == 1
    assert db.one("SELECT COUNT(*) n FROM ls_merges")["n"] == (state(gop.b) == "merged")


def test_ngung_luu_y_dich_va_xet_lai(gop):
    assert merge(gop, gop.c, gop.a).status_code == 200 and stop(gop, gop.a).status_code == 200
    x = mine(gop, gop.p[2], "kho1").json()["ideas"][0]
    assert (x["status"], x["label"]) == ("stopped", "Ngừng áp dụng") and "note" not in x
    d = rep(gop)
    c = next(i for i in d["items"] if i["id"] == gop.c)
    assert d["applied_tpls"] == 0 and c["merged_off"] and not c["note"] and d["themes"][0]["people"] == 2
    assert merge(gop, gop.b, gop.a, who="tpsale").status_code == 409
    r = login(gop, *ADMIN).post(f"{L}/ideas/{gop.c}", json={"action": "reopen", "rev": 1})
    assert r.json()["state"] == "pending" and not db.rows("SELECT * FROM ls_merges") and len(db.rows("SELECT * FROM ls_audit WHERE idea_id=?", (gop.c,))) == 2


def test_gop_loi_giua_chung_va_sao_luu(gop, monkeypatch):
    assert "ls_merges" in backup.TABLES and "ls_merges" in ai.DENY_TABLES

    def boom(*a):
        raise RuntimeError("lỗi giả lập")
    monkeypatch.setattr(lessons_review, "_log", boom)
    with pytest.raises(RuntimeError):
        merge(gop, gop.c, gop.a)
    assert state(gop.c) == "pending" and not db.rows("SELECT * FROM ls_merges") and not db.rows("SELECT * FROM ls_reviews WHERE idea_id=?", (gop.c,))


# --- Bước tiếp theo ----------------------------------------------------------
def move(c, tid, to="next", who="sale1", **kw):
    r = login(c, who).post(f"/api/wf/tickets/{tid}/move", json={"to": to, "rev": db.one("SELECT rev FROM wf_tickets WHERE id=?", (tid,))["rev"], **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_bao_luu_y_buoc_vua_toi(gop):
    t = ticket(gop, "In tài liệu")
    r = move(gop, t)
    assert (r["next_tips"], r["step"], r["status"]) == (1, 1, "open") and tips(gop, t) == [NOTE] and NOTE not in json.dumps(r)
    assert "next_tips" not in move(gop, t, 0, note="Làm lại")                        # trả lại: không báo
    move(gop, t)
    assert "next_tips" not in move(gop, t) and db.one("SELECT status FROM wf_tickets WHERE id=?", (t,))["status"] == "done"
    stop(gop, gop.a)
    assert "next_tips" not in move(gop, ticket(gop, "In tài liệu"))                  # không còn lưu ý


def test_khong_bao_khi_khong_xem_duoc_phieu(gop, monkeypatch):
    monkeypatch.setattr(workflow, "visible", lambda *a, **k: False)
    assert "next_tips" not in move(gop, ticket(gop, "In tài liệu"))


# --- Bài của tôi ---------------------------------------------------------------
def test_nguoi_gui_xem_trang_thai_tung_y(gop):
    assert merge(gop, gop.c, gop.a).status_code == 200
    assert act(gop, gop.b, "reject", reason="Nhận xét nội bộ").status_code == 200
    a, b, c = (mine(gop, p, w) for p, w in zip(gop.p, ("sale1", "sale1", "kho1")))
    assert [x.json()["ideas"][0]["label"] for x in (a, b, c)] == ["Đã áp dụng", "Chưa áp dụng", "Đã gộp"]
    assert a.json()["ideas"][0]["note"] == c.json()["ideas"][0]["note"] == NOTE and "note" not in b.json()["ideas"][0]
    assert set(c.json()) == {"status", "label", "ideas"}
    assert set(c.json()["ideas"][0]) == {"no", "quote", "status", "label", "note", "tpl_name", "step_no", "step_name"}
    for x in (a, b, c):
        assert not [w for w in ("Nhận xét nội bộ", "tpsale", "TPSALE", "admin", "into", "idea_id", "post_id") if w in x.text]
    assert "SALE1" not in c.text and db.one("SELECT quote FROM ls_ideas WHERE id=?", (gop.a,))["quote"] not in c.text
    assert mine(gop, gop.p[3], "sale2").json()["ideas"][0]["status"] == "pending"
    assert login(gop, *ADMIN).post(f"{L}/ideas/{gop.h}", json={"action": "build", "rev": 0, "reason": "Ghi chú BA"}).status_code == 200
    h = mine(gop, gop.p[3], "sale2")
    assert h.json()["ideas"][0]["label"] == "Chờ xây dựng" and "Ghi chú BA" not in h.text
    assert mine(gop, gop.todo, "sale2").json() == {"status": "sent", "label": "Đã gửi", "ideas": []}
    assert login(gop, "sale1").get(L).json()["track"] is True


def test_khong_xem_cheo_bai_nguoi_khac(gop):
    la = mine(gop, 99999, "kho1")
    for who in ("kho1", "sale2", "tpkho", "tpsale", "sep"):                          # kể cả người quản lý: đường này chỉ cho bài của mình
        r = mine(gop, gop.p[0], who)
        assert r.status_code == 404 and r.json() == la.json(), who


def test_luu_y_chi_hien_khi_duoc_xem_quy_trinh(gop):
    assert merge(gop, gop.c, gop.a).status_code == 200
    viewers(gop, ["sale1"])                                                          # kho1 hết được xem quy trình
    x = mine(gop, gop.p[2], "kho1")
    assert x.json()["ideas"][0]["status"] == "merged" and set(x.json()["ideas"][0]) == {"no", "quote", "status", "label"} and NOTE not in x.text
    save(gop, gop.code, [{**s, "guide": "Việc khác hẳn"} for s in workflow.template(gop.code)["steps"]])
    assert mine(gop, gop.p[0], "sale1").json()["ideas"][0]["status"] == "paused"
