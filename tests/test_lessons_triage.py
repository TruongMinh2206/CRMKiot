"""Bài Học, xử lý từng ý không cần LB AI (ghi nhận, hỏi thêm, trùng, đề nghị, không áp dụng), rồi đưa thành lưu ý hoặc đề nghị chờ BA. Dữ liệu giả."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app import ai, backup, db, lessons_review, main_auth, workflow
from conftest import add_user, login
from test_lessons_ai import ADMIN, L, env, idea, run, save, send  # noqa: F401 — env là fixture dùng chung
from test_lessons_form import gui
from test_lessons_review import admins, ticket, tips
from test_lessons_ui import chay, node

Y = {"good": ["Đóng hàng từ hôm trước"], "bad": ["Tài liệu in quá muộn", "Hàng mẫu thiếu 3 thùng"], "fix": ["Chốt file in trước 3 ngày"]}
NGUON = ("wf_templates", "wf_tickets", "wf_log", "events", "ls_posts")


def rows(pid):
    return db.rows("SELECT * FROM ls_ideas WHERE post_id=? ORDER BY no", (pid,))


def lam(c, iid, action, who="tpsale", **kw):
    login(c, who)
    rv = db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (iid,))
    return c.post(f"{L}/ideas/{iid}", json={"action": action, "rev": rv["rev"] if rv else 0, **kw})


def dich(c, name="In tài liệu"):
    tp = workflow.template(c.code)
    return {"tpl": c.code, "ver": tp["ver"], "step_id": next(s["id"] for s in tp["steps"] if s["name"] == name), "confirm": True}


def hang(c, who="tpsale", **q):
    r = login(c, who).get(f"{L}/ideas", params=q)
    assert r.status_code == 200, r.text
    return r.json()


def chup():
    return [db.rows(f"SELECT * FROM {t} ORDER BY 1") for t in NGUON]


@pytest.fixture()
def bai(env):  # noqa: F811
    """Một bài 4 ý của sale1, LB AI chưa chạy; tpsale quản lý phòng SALE, chưa quản trị quy trình nào."""
    r = gui(login(env, "sale1"), Y)
    assert r.status_code == 200, r.text
    env.pid = r.json()["id"]
    env.ids = [x["id"] for x in rows(env.pid)]
    return env


# ---------------------------------------------------------------------------
# S3: từng ý, không cần LB AI
# ---------------------------------------------------------------------------
def test_gui_xong_co_ngay_tung_y(bai):
    assert [(x["no"], x["grp"], x["quote"], x["state"]) for x in rows(bai.pid)] == [
        (1, "good", Y["good"][0], "pending"), (2, "bad", Y["bad"][0], "pending"), (3, "bad", Y["bad"][1], "pending"), (4, "fix", Y["fix"][0], "pending")]
    assert bai.calls == []
    q = hang(bai)
    assert (q["total"], q["posts"]) == (4, 1) and login(bai, "tpsale").get(L).json()["can"]["review"] == 4
    before = rows(bai.pid)
    lessons_review.fill()
    lessons_review.fill()
    assert rows(bai.pid) == before


def test_bai_ba_nhom_gui_truoc_day_duoc_bu_y(bai):
    with db.cursor() as con:
        con.execute("DELETE FROM ls_ideas")
    cu = send(bai, "Bài kiểu cũ")
    lessons_review.fill()
    lessons_review.fill()
    assert [x["quote"] for x in rows(bai.pid)] == ["Đóng hàng từ hôm trước", *Y["bad"], *Y["fix"]] and rows(cu) == []


def test_mot_bai_nhieu_y_xu_ly_khac_nhau(bai):
    a, b, c, d = bai.ids
    truoc, goc = chup(), rows(bai.pid)
    assert lam(bai, a, "ack").json()["state"] == "noted"
    assert lam(bai, b, "ask", reason="Muộn mấy ngày?").json()["state"] == "ask"
    assert lam(bai, c, "reject").status_code == 400                                 # không áp dụng phải có lý do
    assert lam(bai, c, "reject", reason="Đã xử lý xong").json()["state"] == "rejected"
    assert rows(bai.pid)[3] == goc[3]                                             # ý chưa đụng tới giữ nguyên
    assert lam(bai, d, "improve").json()["state"] == "improve"
    assert [{**x, "state": "pending"} for x in rows(bai.pid)] == goc and chup() == truoc
    assert [(x["action"], x["by"]) for x in db.rows("SELECT * FROM ls_audit ORDER BY id")] == [(k, "tpsale") for k in ("ack", "ask", "reject", "improve")]
    n = {k["key"]: k["n"] for k in hang(bai)["counts"]}
    assert (n["pending"], n["noted"], n["ask"], n["rejected"], n["improve"]) == (0, 1, 1, 1, 1)
    me = login(bai, "sale1").get(f"{L}/mine/{bai.pid}")
    assert [x["status"] for x in me.json()["ideas"]] == ["noted", "ask", "rejected", "improve"]
    assert "Đã xử lý xong" not in me.text and "tpsale" not in me.text.casefold()      # không lộ lý do nội bộ và người xét


def test_hoi_them_roi_bo_sung(bai):
    b = bai.ids[1]
    assert lam(bai, b, "ask", reason=" ").status_code == 400
    assert lam(bai, b, "ask", reason="Muộn mấy ngày?").status_code == 200
    c = login(bai, "sale1")
    assert [(x["id"], x["ask"]) for x in c.get(L).json()["asks"]] == [(b, "Muộn mấy ngày?")] and c.get("/api/wf").json()["lessons"] >= 1
    x = c.get(f"{L}/mine/{bai.pid}").json()["ideas"][1]
    u = f"{L}/mine/ideas/{b}"
    assert login(bai, "tpkho").post(u, json={"body": "x", "rev": x["rev"]}).status_code == 404       # không phải bài của mình
    c = login(bai, "sale1")
    assert c.post(u, json={"body": " ", "rev": x["rev"]}).status_code == 400 and c.post(u, json={"body": "x", "rev": 99}).status_code == 409
    assert c.post(u, json={"body": "Muộn 2 ngày", "rev": x["rev"]}).status_code == 200
    assert c.post(u, json={"body": "Muộn 2 ngày", "rev": x["rev"]}).status_code == 409                # bấm hai lần chỉ ghi một
    r = rows(bai.pid)[1]
    assert (r["state"], r["quote"]) == ("pending", Y["bad"][0]) and c.get(L).json()["asks"] == []     # chữ gốc giữ nguyên
    t = next(i for i in hang(bai)["items"] if i["id"] == b)["thread"]
    assert [(m["kind"], m["body"]) for m in t] == [("ask", "Muộn mấy ngày?"), ("reply", "Muộn 2 ngày")]
    assert lam(bai, b, "ack").status_code == 200


def test_trung_co_lien_ket_khong_noi_vong(bai):
    b = bai.ids[1]
    p2 = gui(login(bai, "sale1"), {"bad": ["Tài liệu in quá muộn, thiếu 20 bộ"]}).json()["id"]
    y = rows(p2)[0]["id"]
    add_user("kho1", role="kho", dept="KHO", display_name="KHO1")
    kho = gui(login(bai, "kho1"), {"bad": ["Việc riêng của kho"]}).json()["id"]
    z = rows(kho)[0]["id"]
    ds = login(bai, "tpsale").get(f"{L}/ideas/{y}/dups").json()
    assert ds["items"][0]["id"] == b and ds["items"][0]["near"] and "Việc riêng của kho" not in json.dumps(ds, ensure_ascii=False)
    for into, code in ((None, 400), (y, 400), (z, 403), (99999, 403)):
        assert lam(bai, y, "dup", into=into).status_code == code, into
    assert lam(bai, y, "dup", into=b, dry=True).status_code == 200 and rows(p2)[0]["state"] == "pending"
    assert lam(bai, y, "dup", into=b).json()["state"] == "dup"
    assert lam(bai, b, "dup", into=y).status_code == 409 and lam(bai, b, "dup", into=bai.ids[0]).status_code == 409
    x, = hang(bai, state="dup")["items"]
    assert (x["dup"]["id"], x["dup"]["post_id"]) == (b, bai.pid)
    assert lam(bai, y, "reopen").json()["state"] == "pending" and db.rows("SELECT * FROM ls_merges") == []


def test_quyen_xu_ly_va_khong_lo_nhap(bai):
    a = bai.ids[0]
    assert login(bai, "sale1").put(f"{L}/draft", json={"ideas": {"bad": ["NHÁP RIÊNG"]}, "rev": ""}).status_code == 200
    for who in ("sale1", "tpkho"):
        for ac in ("ack", "ask", "improve", "dup", "reject", "propose", "approve"):
            assert lam(bai, a, ac, who=who, reason="x", into=bai.ids[1], kind="new", title="t", note="n", **dich(bai)).status_code == 403, (who, ac)
    assert login(bai, "sale1").get(f"{L}/ideas").status_code == 403 and hang(bai, "tpkho")["total"] == 0
    assert "NHÁP RIÊNG" not in json.dumps([hang(bai), login(bai, "sep").get(f"{L}/summary").json()], ensure_ascii=False)
    assert lam(bai, a, "ack", who="sep").status_code == 200                      # giám đốc xử lý được mọi phòng
    assert lam(bai, a, "ack", rev=0).status_code == 409                          # người thứ hai xem bản cũ
    bai.cookies.clear()
    assert bai.post(f"{L}/ideas/{a}", json={"action": "ack", "rev": 1}).status_code == 401
    assert rows(bai.pid)[0]["state"] == "noted"


def test_loc_dem_bai_va_y_khong_dem_trung(bai):
    c = login(bai, *ADMIN)
    k2 = c.post("/api/wf/templates", json={"name": "Quy trình hai", "grp": "Marketing", "prefix": "HAI"}).json()["code"]
    with db.cursor() as con:
        con.execute("INSERT INTO events(id,name,date,phase,created,created_by) VALUES(7,'Sự kiện thử','2026-12-20',0,'2026-12-01','admin')")
    lk = {"procs": [{"tpl": bai.code, "steps": []}, {"tpl": k2, "steps": []}], "event": 7}
    r = gui(login(bai, "sale1"), {"good": ["Ý chung"], "bad": ["Ý riêng"]}, link=lk)
    assert r.status_code == 200, r.text
    i1 = rows(r.json()["id"])[0]["id"]
    assert lam(bai, i1, "ack").status_code == 200
    s = lambda **q: login(bai, "sep").get(f"{L}/summary", params=q).json()  # noqa: E731
    assert (s()["total"], s()["ideas_n"]) == (2, 6)                               # một bài gắn 2 quy trình + 1 sự kiện vẫn là 1 bài, 2 ý
    for q in ({"tpl": bai.code}, {"tpl": k2}, {"event": "7"}, {"tpl": k2, "event": "7"}):
        assert (s(**q)["total"], s(**q)["ideas_n"]) == (1, 2), q
    assert (s(state="noted")["total"], s(state="noted")["ideas_n"]) == (1, 1) and s(event="99")["total"] == 0
    assert login(bai, "sep").get(f"{L}/summary", params={"state": "la"}).status_code == 400
    q = hang(bai, tpl=k2)
    assert (q["total"], q["posts"]) == (1, 1) and {t["code"] for t in q["tpls"]} >= {bai.code, k2}
    assert hang(bai, dept="KHO")["total"] == 0 and hang(bai, show="free")["total"] == 5 and hang(bai, show="improve")["total"] == 0


def test_dua_bai_cu_vao_xu_ly(env):  # noqa: F811
    pid = send(env, "Bài kiểu cũ, in tài liệu muộn")
    assert hang(env)["total"] == 0 and [x["id"] for x in hang(env)["raw"]] == [pid]
    assert login(env, "sale1").post(f"{L}/posts/{pid}/take").status_code in (403, 404)
    u = main_auth.resolve("tpsale")
    with ThreadPoolExecutor(6) as ex:
        got = {r["id"] for r in ex.map(lambda _: lessons_review.take(pid, u), range(6))}
    x, = rows(pid)
    assert got == {x["id"]} and (x["src"], x["quote"]) == ("body", "Bài kiểu cũ, in tài liệu muộn") and hang(env)["raw"] == []
    assert lam(env, x["id"], "ack").status_code == 200 and login(env, "tpsale").post(f"{L}/posts/{pid}/analyze").status_code == 409


def test_phan_tich_lai_khong_nhan_doi_y(bai):
    b, c = bai.ids[1:3]
    assert lam(bai, c, "ack").status_code == 200
    giu = rows(bai.pid)[2]
    bai.use({"ideas": [idea(bai, quote=Y["bad"][0]), idea(bai, quote=Y["bad"][1], issue="Thiếu", note="Đếm lại")]})
    d = run(bai, bai.pid)
    assert [x["id"] for x in d["ideas"]] == bai.ids and rows(bai.pid)[2] == giu        # cùng mã, ý đã xét không bị ghi đè
    r = rows(bai.pid)[1]
    assert (r["id"], r["quote"], r["src"], r["note"], r["step_name"]) == (b, Y["bad"][0], "form", "Chốt bản in sớm", "In tài liệu")
    assert run(bai, bai.pid)["ideas"] == d["ideas"] and len(rows(bai.pid)) == 4


# ---------------------------------------------------------------------------
# S4: lưu ý vào bước, đề nghị chờ BA
# ---------------------------------------------------------------------------
def test_duyet_luu_y_roi_mo_the(bai):
    b, to = bai.ids[1], {**dich(bai), "note": "Chốt bản in trước 3 ngày"}
    t1, t2 = ticket(bai, "In tài liệu"), ticket(bai, "Kiểm đếm hàng mẫu")
    truoc = chup()
    assert lam(bai, b, "ack").status_code == 200
    assert lam(bai, b, "approve", **to).status_code == 403                          # trưởng phòng chưa quản trị quy trình
    admins(bai.code, ["tpsale"])
    truoc[0] = db.rows("SELECT * FROM wf_templates ORDER BY 1")
    assert lam(bai, bai.ids[2], "approve", **to).status_code == 409                  # ý chưa xét thì chưa duyệt được
    p = lam(bai, b, "approve", dry=True, **to)
    assert p.json()["preview"]["step_name"] == "In tài liệu" and db.rows("SELECT * FROM ls_notes") == [] == tips(bai, t1)
    assert lam(bai, b, "approve", **to).json()["state"] == "approved"
    assert tips(bai, t1) == ["Chốt bản in trước 3 ngày"] and tips(bai, t2) == [] and chup() == truoc
    tho = login(bai, "sale1").get(f"/api/wf/tickets/{t1}")
    assert tho.json()["tip_src"] == [None] and Y["bad"][0] not in tho.text           # người thực hiện chỉ thấy lưu ý đã duyệt
    assert login(bai, "sep").get(f"/api/wf/tickets/{t1}").json()["tip_src"] == [bai.pid]
    c = bai.ids[2]
    lam(bai, c, "ack")
    assert lam(bai, c, "approve", **{**to, "note": " chốt bản in  trước 3 ngày"}).status_code == 409      # trùng lưu ý đang áp dụng
    log = db.rows("SELECT * FROM ls_audit WHERE idea_id=? ORDER BY id", (b,))
    assert [(x["action"], x["by"]) for x in log] == [("ack", "tpsale"), ("approve", "tpsale")] and all(x["at"] for x in log)


def test_buoc_doi_hoac_bo(bai):
    admins(bai.code, ["tpsale"])
    b, to = bai.ids[1], {**dich(bai), "note": "Chốt sớm"}
    lam(bai, b, "ack")
    tp = workflow.template(bai.code)
    with db.cursor() as con:                                                        # quy trình vừa có phiên bản mới
        con.execute("UPDATE wf_templates SET ver=ver WHERE code=?", (bai.code,))
    assert lam(bai, b, "approve", **{**to, "ver": tp["ver"] + 1}).status_code == 409
    assert lam(bai, b, "approve", **{**to, "step_id": "khong-co"}).status_code == 400
    assert lam(bai, b, "approve", **to).status_code == 200
    save(bai, bai.code, [{**s, "guide": "Hướng dẫn mới"} if s["name"] == "In tài liệu" else s for s in tp["steps"]])
    assert tips(bai, ticket(bai, "In tài liệu")) == []                               # bước đã đổi: không hiện lưu ý cũ
    assert {k["key"]: k["n"] for k in hang(bai)["counts"]}["stale"] == 1


def test_duyet_dong_thoi_mot_nguoi_duoc(bai):
    admins(bai.code, ["tpsale", "sep"])
    b = bai.ids[1]
    lam(bai, b, "ack")
    body = {"action": "approve", "rev": 1, "note": "Chốt sớm", **dich(bai)}
    us = [main_auth.resolve(u) for u in ("tpsale", "sep")] * 3

    def go(u):
        try:
            return lessons_review.decide(b, dict(body), u)["state"]
        except HTTPException as e:
            return e.status_code
    with ThreadPoolExecutor(6) as ex:
        kq = list(ex.map(go, us))
    assert sorted(map(str, kq)) == ["409"] * 5 + ["approved"]
    assert len(db.rows("SELECT * FROM ls_notes")) == 1 == len(db.rows("SELECT * FROM ls_audit WHERE action='approve'"))


def test_de_nghi_cho_ba_khong_sua_quy_trinh(bai):
    b, d = bai.ids[1], bai.ids[3]
    t1 = ticket(bai, "In tài liệu")
    truoc = chup()
    sua = {"kind": "edit", "title": "Thêm hạn chốt file", "reason": "Thêm mốc 3 ngày", **dich(bai)}
    assert lam(bai, b, "propose", **sua).status_code == 409                          # phải xét trước
    lam(bai, b, "ack")
    lam(bai, d, "improve")
    for bad, code in (({"kind": "la"}, 400), ({"tpl": "khong-co"}, 400), ({"step_id": "s999"}, 400), ({"ver": 99}, 409), ({"title": " "}, 400), ({"reason": ""}, 400)):
        assert lam(bai, b, "propose", **{**sua, **bad}).status_code == code, bad
    assert lam(bai, b, "propose", dry=True, **sua).json()["preview"]["step_name"] == "In tài liệu"
    assert db.rows("SELECT * FROM ls_proposals") == [] and rows(bai.pid)[1]["state"] == "noted"
    assert lam(bai, b, "propose", **sua).json()["state"] == "build"
    assert lam(bai, b, "propose", **sua).status_code == 409                          # bấm lại không tạo đề nghị thứ hai
    assert lam(bai, d, "propose", kind="new", title="Chăm khách sau sự kiện", reason="Chưa có quy trình").json()["state"] == "build"
    assert chup() == truoc and db.rows("SELECT * FROM ls_notes") == [] and tips(bai, t1) == []
    q = hang(bai, state="build")
    assert {(x["prop"]["kind"], x["prop"]["title"]) for x in q["items"]} == {("edit", "Thêm hạn chốt file"), ("new", "Chăm khách sau sự kiện")}
    assert all(x["applied"] is None for x in q["items"]) and {k["key"]: k["n"] for k in q["counts"]}["approved"] == 0
    assert [x["status"] for x in login(bai, "sale1").get(f"{L}/mine/{bai.pid}").json()["ideas"]][1] == "build"

    admins(bai.code, ["tpkho"])                                                    # BA của quy trình, không quản lý bài nguồn
    x, = hang(bai, "tpkho", state="build")["items"]
    assert login(bai, "tpkho").get(L).json()["can"]["review"] == 1                   # BA thấy số đề nghị đang chờ mình
    assert x["ba_only"] and x["prop"]["title"] == "Thêm hạn chốt file" and x["post_id"] is None and x["acts"] == []
    assert Y["bad"][0] not in json.dumps(hang(bai, "tpkho", state="build"), ensure_ascii=False)
    assert lam(bai, b, "reopen").json()["state"] == "pending" and db.one("SELECT COUNT(*) n FROM ls_proposals")["n"] == 1


def test_bang_moi_duoc_sao_luu_va_tro_ly_khong_doc():
    for t in ("ls_replies", "ls_proposals"):
        assert t in backup.TABLES and t in ai.DENY_TABLES


# ---------------------------------------------------------------------------
# Giao diện (Node)
# ---------------------------------------------------------------------------
@node
def test_nut_theo_quyen_va_trang_thai(tmp_path):
    chay(r"""
L().tab='rev';L().d=D({review:2});const S={src:'form',grp:'bad',status:'own',link:null,note:'',reason:'',thread:[],prop:null,dup:null};
const A=Y(1,{...S,can_edit:false,can_close:false,acts:['ack','ask','improve','dup','reject']}),B=Y(2,{...S,state:'noted',can_edit:true,acts:['approve','ask','dup','reject','reopen','propose']});
L().r=R([A,B],{viewable:T,posts:1});let h=lsIdea(A);
dung('ý mới: đủ việc ban đầu',['Ghi nhận','Yêu cầu bổ sung…','Đề nghị cải tiến…','Trùng ý khác…','Không áp dụng…'].every(x=>h.includes(x)));dung('chưa cho thêm lưu ý',!h.includes('Thêm lưu ý vào bước…')&&!h.includes('lsPre('));
h=lsIdea(B);dung('ý đã xét: ba hướng đi tiếp',['Thêm lưu ý vào bước…','Đề nghị sửa quy trình…','Đề nghị tạo quy trình mới…'].every(x=>h.includes(x)));
lsFm(B).open=true;dung('mở ô chọn bước',lsIdea(B).includes('data-k="step"'));lsFm(A).mode='ask';dung('ô hỏi thêm',lsIdea(A).includes('Cần người gửi nói rõ điều gì?'));
dung('không có quyền thì không có nút',!/evRun|lsUp/.test(lsIdea(Y(3,{...S,can_edit:false,can_close:false,acts:[]}))));
dung('đếm ý và bài',lsRevHTML().includes('<b>2</b> ý trong <b>1</b> bài'));
const P=lsIdea(Y(4,{...S,state:'build',acts:[],ba_only:true,prop:{kind:'edit',label:'Đề nghị sửa quy trình',title:'<img>',body:'b',by:'x',at:'2026-12-24',tpl_name:'Sự kiện',ver:1,ver_now:2,step_no:1,step_name:'Một',status:'wait',status_name:'Chờ tiếp nhận',acts:[],times:[]}}));
dung('đề nghị cho BA',P.includes('quy trình đã đổi từ lúc đề nghị')&&P.includes('vai BA')&&!P.includes('<img>'));""", tmp_path)


@node
def test_nguon_luu_y_tren_the_theo_quyen(tmp_path):
    chay(r"""
dung('có nguồn mới có nút',wfTips(['a','b'],[5,null]).split('Xem nguồn').length===2);dung('nhân viên không có nút',!wfTips(['a'],[null]).includes('Xem nguồn')&&!wfTips(['a']).includes('Xem nguồn'));
globalThis.wfTkClose=()=>false;const g=L().post;await lsSrc(9);dung('còn ghi chú chưa gửi thì không rời phiếu',L().post===g);
dung('lưu ý thứ tư đúng nguồn',wfTips(['a','b','c','d'],[null,null,null,9]).includes('lsSrc(9)'));""", tmp_path)
