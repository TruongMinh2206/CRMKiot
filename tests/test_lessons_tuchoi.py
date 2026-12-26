"""Bài gửi tách Đã duyệt / Từ chối; xoá bài đã bị từ chối và khôi phục trong 30 ngày. Dữ liệu giả."""
import json

import pytest

from app import db, lessons_trash
from conftest import login
from test_lessons_ai import ADMIN, L, env  # noqa: F401 — env là fixture dùng chung
from test_lessons_chiase import goi, kho, sale2, sk  # noqa: F401 — fixture dùng chung
from test_lessons_form import gui
from test_lessons_triage import Y, bai, lam, rows  # noqa: F401
from test_lessons_ui import chay, node

BANG = ("ls_posts", "ls_ideas", *lessons_trash.BY_POST, *lessons_trash.BY_IDEA)


def tab(c, xet, who="sep", **q):
    r = login(c, who).get(f"{L}/summary", params={"xet": xet, **q})
    assert r.status_code == 200, r.text
    return r.json()


def so(c, who="sep"):
    v = tab(c, "", who)["views"]
    return v["todo"], v["ok"], v["no"], v[""]


def xoa(c, pid, who=ADMIN):
    return login(c, *([who] if isinstance(who, str) else who)).post(f"{L}/posts/{pid}/trash", json={})


def lai(c, pid, who=ADMIN):
    return login(c, *([who] if isinstance(who, str) else who)).post(f"{L}/trash/{pid}/restore", json={})


def het():
    """Mọi dòng của mọi bảng, trừ lịch sử (xoá / khôi phục có ghi thêm)."""
    return {t: db.rows(f"SELECT * FROM {t} ORDER BY 1, 2") for t in BANG if t != "ls_audit"}


@pytest.fixture()
def tu_choi(bai):  # noqa: F811
    """Bài 4 ý của sale1, đề xuất duy nhất đã bị từ chối, có phản hồi cho người gửi."""
    assert lam(bai, bai.ids[3], "reject", reason="Lý do nội bộ", reply="Cảm ơn bạn").json()["ok"]
    return bai


def test_tu_choi_het_thi_ca_bai_sang_tu_choi(tu_choi):
    c = tu_choi
    assert so(c) == (0, 0, 1, 1) and tab(c, "ok")["groups"] == []
    r = tab(c, "no")
    x, = r["refused"]
    assert (x["post_id"], x["good"], x["bad"], [i["text"] for i in x["ideas"]]) == (c.pid, 1, 2, Y["fix"]) and [p["id"] for p in r["posts"]] == [c.pid]
    assert "Lý do nội bộ" not in json.dumps(r["refused"], ensure_ascii=False)


def test_tu_choi_mot_phan_thi_chi_y_do_sang(env):  # noqa: F811
    pid = gui(login(env, "sale1"), {"good": ["Đón khách tốt"], "fix": ["Mời sớm", "Thuê xe"]}).json()["id"]
    g, a, b = [r["id"] for r in rows(pid)]
    lam(env, a, "ack")
    lam(env, b, "reject", reason="x")
    assert so(env) == (0, 1, 1, 1)
    assert [i["text"] for i in tab(env, "ok")["groups"][0]["ideas"]] == ["Đón khách tốt", "Mời sớm"]
    x, = tab(env, "no", "sep")["refused"]
    assert ([i["text"] for i in x["ideas"]], x["del"], x["good"]) == (["Thuê xe"], False, 0)
    assert xoa(env, pid).status_code == 409 and len(rows(pid)) == 3                       # còn ý được duyệt: không xoá cả bài
    assert so(env) == (0, 1, 1, 1)


def test_cho_nguoi_gui_tra_loi_van_la_chua_xong(bai):  # noqa: F811
    assert lam(bai, bai.ids[3], "ask", reason="Khi nào?").json()["ok"]
    assert so(bai) == (1, 0, 0, 1) and tab(bai, "ok")["groups"] == []


def test_y_trung_voi_y_bi_tu_choi_cung_la_tu_choi(env):  # noqa: F811
    p1, p2 = (gui(login(env, w), {"fix": [t]}).json()["id"] for w, t in (("sale1", "Thử"), ("sale2", "Thử nhé")))
    a, b = rows(p1)[0]["id"], rows(p2)[0]["id"]
    lam(env, b, "dup", into=a)
    assert lam(env, a, "reject", reason="x").json()["ok"] and so(env) == (0, 0, 2, 2)
    assert xoa(env, p1).status_code == 409                                                # bài kia còn trỏ tới bài này
    assert xoa(env, p2).json() == {"ok": True} == xoa(env, p1).json() and so(env) == (0, 0, 0, 0)
    assert lai(env, p2).status_code == 409 and lai(env, p1).json()["ok"] and lai(env, p2).json()["ok"] and so(env) == (0, 0, 2, 2)


def test_chi_quan_tri_va_nguoi_quan_ly_moi_phong_duoc_xoa(tu_choi):
    c = tu_choi
    for who in ("sale1", "sale2", "tpsale", "tpkho"):
        assert xoa(c, c.pid, who).status_code == 403 and lai(c, c.pid, who).status_code == 403, who
    r = tab(c, "no", "tpsale")
    assert r["refused"][0]["del"] is False and r["refused"][0]["ideas"][0]["again"] is True and r["trash"] == []
    assert tab(c, "no", "tpkho")["refused"] == [] and login(c, "sale1").get(f"{L}/summary", params={"xet": "no"}).status_code == 403
    d = login(c, *ADMIN).get(f"{L}/summary", params={"xet": "no"}).json()["refused"][0]
    assert d["del"] is True
    assert xoa(c, c.pid).json() == {"ok": True} and tab(c, "no", "tpsale")["trash"] == [] and len(rows(c.pid)) == 0


def test_xoa_roi_khoi_phuc_y_nguyen(tu_choi):
    c, cu = tu_choi, het()
    dem = lambda: (len(login(c, "sale1").get(L).json()["posts"]), len(kho(c, "tpsale")["rejected"]))  # noqa: E731
    assert dem() == (1, 1) and xoa(c, c.pid).json() == {"ok": True}
    assert dem() == (0, 0) and so(c) == (0, 0, 0, 0) and not any(het().values())
    assert login(c, "sale1").get(f"{L}/mine/{c.pid}").status_code == 404 and login(c, *ADMIN).get(f"{L}/posts/{c.pid}").status_code == 404
    t, = login(c, *ADMIN).get(f"{L}/summary", params={"xet": "no"}).json()["trash"]
    assert (t["id"], t["name"]) == (c.pid, "SALE1") and t["text"] == Y["fix"][0]
    assert xoa(c, c.pid).status_code == 404 and lai(c, c.pid).json() == {"ok": True}
    assert het() == cu and dem() == (1, 1) and lai(c, c.pid).status_code == 404 and not db.rows("SELECT * FROM ls_trash")
    assert [a["action"] for a in db.rows("SELECT action FROM ls_audit WHERE idea_id=? ORDER BY id", (c.ids[3],))] == ["reject", "trash", "restore"]


def test_gui_lai_dung_bai_da_xoa(tu_choi):
    c = tu_choi
    xoa(c, c.pid)
    moi = gui(login(c, "sale1"), Y).json()["id"]
    assert moi != c.pid and so(c) == (1, 0, 0, 1) and lai(c, c.pid).status_code == 409 and so(c) == (1, 0, 0, 1)


def test_qua_30_ngay_thi_bo_han(tu_choi):
    c = tu_choi
    xoa(c, c.pid)
    with db.cursor() as con:
        con.execute("UPDATE ls_trash SET at='2020-01-01T00:00:00'")
    assert lessons_trash.listing() == [] and lai(c, c.pid).status_code == 404
    with db.cursor() as con:
        lessons_trash.purge(con)
    assert not db.rows("SELECT * FROM ls_trash")


def test_y_dang_nam_trong_su_kien_thi_khong_xoa(sk):  # noqa: F811
    f = sk.ids[3]
    lam(sk, f, "ack", "qly")
    assert goi(sk, f, "event", "qly", text="Câu").status_code == 200
    assert lam(sk, f, "reject", "qly", reason="x").json()["ok"]
    assert xoa(sk, sk.pid).status_code == 409 and len(rows(sk.pid)) == 4


def test_xet_lai_ca_bai(env):  # noqa: F811
    pid = gui(login(env, "sale1"), {"fix": ["Mời sớm", "Thuê xe"]}).json()["id"]
    for r in rows(pid):
        lam(env, r["id"], "reject", reason="x")
    x, = tab(env, "no", "tpsale")["refused"]
    it = [{"id": i["id"], "rev": i["rev"]} for i in x["ideas"]]
    go = lambda who, items: login(env, who).post(f"{L}/posts/{pid}/reopen", json={"items": items})  # noqa: E731
    assert go("sale1", it).status_code == 403 and go("tpsale", [it[0], {**it[1], "rev": 9}]).status_code == 409
    assert {r["state"] for r in rows(pid)} == {"rejected"}
    assert go("tpsale", it).json() == {"ok": True, "n": 2} and so(env) == (1, 0, 0, 1)


@node
def test_giao_dien_tu_choi(tmp_path):
    chay(r"""
globalThis.wfReload=async()=>{};tra={'/wf/lessons/posts/9/trash':{ok:true},'/wf/lessons/trash/9/restore':{ok:true}};L().tab='sum';L().xet='no';L().d=D({posts:0,ba:null});
const x=(o)=>({post_id:9,name:'An',where:'Ngày hội',del:true,good:2,bad:0,ideas:[{id:1,rev:3,text:'Thử <b>x</b>',again:true}],...o});
L().s={rounds:[],round:null,depts:[],members:[],posts:[{id:9}],total:1,views:{todo:0,ok:0,no:1,'':1},groups:null,refused:[x()],trash:[]};let h=lsSumHTML();
dung('đủ nút, chặn HTML',h.includes('Xét lại')&&h.includes('Xoá bài')&&!h.includes('<b>x')&&h.includes('An · Ngày hội · kèm 2 ý làm tốt')&&!h.includes('Đã xoá'));
L().s.refused=[x({del:false,good:0})];h=lsSumHTML();dung('trưởng phòng không có nút xoá',!h.includes('Xoá bài')&&h.includes('Xét lại')&&!h.includes('kèm'));
L().s.refused=[x()];await lsDel(9);dung('gọi đúng',goi.some(u=>u.endsWith('/posts/9/trash')));L().s.refused=[];L().s.trash=[{id:9,name:'An',text:'Thử',at:'2026-12-26T09:00',by:'Admin'},{id:8,name:'Bình',text:'Cũ',at:'2026-12-25T09:00',by:'Admin'}];h=lsSumHTML();
dung('hoàn tác ngay tại chỗ',h.includes('Đã xoá bài của An')&&h.includes('Hoàn tác')&&h.includes('Đã xoá trong 30 ngày (1)')&&h.includes('lsUndel(8)'));
await lsUndel(9);dung('khôi phục',goi.some(u=>u.endsWith('/trash/9/restore'))&&!L().dl);
dung('nhãn ở Tất cả',lsLeftT({ideas:1,left:0,no:true})[1]==='Từ chối'&&lsLeftT({ideas:1,left:0,ok:true})[1]==='Đã duyệt'&&lsLeftT({ideas:1,left:0})[1]==='Đã đọc');""", tmp_path)
