"""Bài Học Sprint 4.1: BA xử lý đề nghị theo từng bước, kết quả và thống kê cho người đóng góp. Dữ liệu giả."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app import db, lessons_review, main_auth, workflow
from conftest import login
from test_lessons_ai import L, env, save, send  # noqa: F401 — env là fixture dùng chung
from test_lessons_review import admins, ticket
from test_lessons_triage import Y, bai, chup, dich, hang, lam  # noqa: F401 — bai là fixture dùng chung
from test_lessons_ui import chay, node


def de_nghi(c, iid, kind="edit", who="tpsale", **kw):
    """Ghi nhận rồi gửi đề nghị cho BA."""
    assert lam(c, iid, "ack", who=who).status_code == 200
    to = {**dich(c), "step_id": None} if kind == "edit" else {}
    r = lam(c, iid, "propose", who=who, kind=kind, title="Thêm bước chốt file", reason="Cần chốt file in sớm", **{**to, **kw})
    assert r.status_code == 200, r.text


def rev(iid):
    return db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (iid,))["rev"]


def lam_ba(c, iid, action, who="tpkho", **kw):
    return login(c, who).post(f"{L}/ideas/{iid}/proposal", json={"action": action, "rev": rev(iid), **kw})


def di(c, iid, *acts, who="tpkho"):
    for a in acts:
        r = lam_ba(c, iid, a, who=who)
        assert r.status_code == 200, (a, r.text)


def xong(c, iid, applied, who="tpkho", **kw):
    return lam_ba(c, iid, "finish", who=who, result="Đã thêm bước chốt file", applied=applied, **kw)


def cua_toi(c, i=0, who="sale1"):
    r = login(c, who).get(f"{L}/mine/{c.pid}")
    return r.json()["ideas"][i], r.text


def so(c, who="sale1"):
    s = login(c, who).get(L).json()["stats"]
    return s["posts"], s["ideas"], s["noted"], s["applied"]


@pytest.fixture()
def ba(bai):  # noqa: F811
    """tpkho là BA (quản trị quy trình) nhưng không quản lý bài của phòng SALE; ý đầu đã có đề nghị sửa quy trình."""
    admins(bai.code, ["tpkho"])
    de_nghi(bai, bai.ids[0])
    return bai


def test_di_du_cac_buoc_ba_khong_thay_bai_nguon(ba):
    i, truoc = ba.ids[0], chup()
    q = hang(ba, "tpkho", state="build")
    x, = q["items"]
    assert (x["ba_only"], x["post_id"], x["quote"], x["prop"]["status"], x["prop"]["acts"]) == (True, None, "", "wait", ["accept", "decline"])
    assert Y["good"][0] not in json.dumps(q, ensure_ascii=False) and "SALE1" not in json.dumps(q)          # không lộ câu gốc, người gửi
    assert login(ba, "tpkho").get(f"{L}/posts/{ba.pid}").status_code in (403, 404)
    for sai in ("start", "hold", "resume", "finish", "apply", "take"):                                    # sai thứ tự
        assert lam_ba(ba, i, sai, reason="x", result="x", applied=False).status_code == 409, sai
    assert lam_ba(ba, i, "la").status_code == 400
    di(ba, i, "accept")
    assert lam_ba(ba, i, "finish", result="x", applied=False).status_code == 409                          # phải bắt đầu làm trước
    di(ba, i, "start")
    for body in ({"applied": False}, {"result": " ", "applied": False}, {"result": "x"}, {"result": "x", "applied": "có"}):
        assert lam_ba(ba, i, "finish", **body).status_code == 400, body
    r = xong(ba, i, False)
    assert (r.json()["state"], r.json()["status"]) == ("done", "done")
    p = db.one("SELECT * FROM ls_proposals WHERE idea_id=?", (i,))
    assert p["owner"] == "tpkho" and all(p[k] for k in ("got_at", "start_at", "end_at")) and (p["applied"], p["applied_at"]) == (None, None)
    assert chup() == truoc                                                                               # không đụng quy trình, phiếu, bài gốc
    log = db.rows("SELECT action, by, at FROM ls_audit WHERE idea_id=? ORDER BY id", (i,))
    assert [(x["action"], x["by"]) for x in log[2:]] == [("ba_accept", "tpkho"), ("ba_start", "tpkho"), ("ba_finish", "tpkho")] and all(x["at"] for x in log)
    x, = hang(ba, "tpkho", state="done")["items"]                                                         # xong rồi BA vẫn tra lại được
    assert [h["action"] for h in x["history"]] == ["propose", "ba_accept", "ba_start", "ba_finish"] and x["prop"]["acts"] == ["apply"]


def test_dong_de_nghi_khac_da_ap_dung(ba):
    i = ba.ids[0]
    di(ba, i, "accept", "start")
    assert xong(ba, i, False).status_code == 200
    y, _ = cua_toi(ba)
    assert (y["status"], y["ba"]["applied"], y["ba"]["result"]) == ("done", False, "Đã thêm bước chốt file") and so(ba) == (1, 4, 1, 0)
    to = dich(ba)
    assert lam_ba(ba, i, "apply").status_code == 400                                                      # áp dụng thật phải chỉ ra quy trình
    assert lam_ba(ba, i, "apply", **{**to, "confirm": False}).status_code == 400                           # quy trình chưa có bản mới: phải xác nhận
    assert lam_ba(ba, i, "apply", **{**to, "ver": to["ver"] + 1}).status_code == 409
    assert lam_ba(ba, i, "apply", **{**to, "step_id": "khong-co"}).status_code == 400
    tp = workflow.template(ba.code)
    save(ba, ba.code, [{**s, "guide": "Mới"} if s["name"] == "In tài liệu" else s for s in tp["steps"]])
    to = {k: v for k, v in dich(ba).items() if k != "confirm"}
    assert lam_ba(ba, i, "apply", **to).status_code == 200                                                # đã có bản mới: không cần xác nhận thêm
    y, _ = cua_toi(ba)
    assert (y["status"], y["ba"]["applied"], y["ba"]["step_name"]) == ("ba_applied", True, "In tài liệu") and so(ba) == (1, 4, 1, 1)
    assert lam_ba(ba, i, "apply", **to).status_code == 409                                                # xác nhận một lần
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET active=0 WHERE code=?", (ba.code,))
    assert so(ba)[3] == 0 and cua_toi(ba)[0]["status"] == "done"                                          # quy trình đã đóng thì không còn tính là đang áp dụng


def test_hoan_lam_tiep_tu_choi(ba):
    i = ba.ids[0]
    di(ba, i, "accept", "start")
    assert lam_ba(ba, i, "hold", reason=" ").status_code == 400
    assert lam_ba(ba, i, "hold", reason="Chờ phòng Kho góp ý", note="GHI CHÚ NỘI BỘ").status_code == 200
    y, tho = cua_toi(ba)
    assert (y["status"], y["ba"]["reply"]) == ("hold", "Chờ phòng Kho góp ý")
    assert "GHI CHÚ NỘI BỘ" not in tho and "tpkho" not in tho.casefold() and "Cần chốt file in sớm" not in tho
    assert lam_ba(ba, i, "finish", result="x", applied=False).status_code == 409
    assert login(ba, "tpkho").get(L).json()["can"]["review"] == 0                                         # đang hoãn thì không nhắc
    di(ba, i, "resume")
    assert db.one("SELECT status, reply FROM ls_proposals WHERE idea_id=?", (i,)) == {"status": "doing", "reply": None}
    assert lam_ba(ba, i, "decline").status_code == 400
    assert lam_ba(ba, i, "decline", reason="Đã có bước tương tự").json()["state"] == "declined"
    y, _ = cua_toi(ba)
    assert (y["status"], y["ba"]["reply"]) == ("declined", "Đã có bước tương tự") and so(ba) == (1, 4, 1, 0)
    memo = [h["after"]["memo"] for h in hang(ba, "tpkho", state="declined")["items"][0]["history"]]
    assert "GHI CHÚ NỘI BỘ" in memo
    assert lam(ba, i, "reopen").json()["state"] == "pending" and db.rows("SELECT * FROM ls_proposals") == []  # người quản lý bài xét lại được


def test_hoan_tu_buoc_da_tiep_nhan_thi_quay_lai_dung_buoc(ba):
    i = ba.ids[0]
    di(ba, i, "accept")
    assert lam_ba(ba, i, "hold", reason="Bận").status_code == 200
    di(ba, i, "resume")
    assert db.one("SELECT status FROM ls_proposals")["status"] == "got"


def test_quyen_va_nguoi_phu_trach(ba):
    i = ba.ids[0]
    for who in ("sale1", "tpsale"):                                                                       # người gửi, và người đề nghị không phải BA
        for a in ("accept", "decline", "finish"):
            assert lam_ba(ba, i, a, who=who, reason="x", result="x", applied=False).status_code == 403, (who, a)
    assert login(ba, "tpkho").post(f"{L}/ideas/{ba.ids[1]}/proposal", json={"action": "accept", "rev": 0}).status_code == 403   # ý không có đề nghị
    assert login(ba, "tpkho").post(f"{L}/ideas/99999/proposal", json={"action": "accept", "rev": 0}).status_code == 403
    admins(ba.code, ["tpkho", "sep"])
    di(ba, i, "accept")
    assert lam_ba(ba, i, "start", who="sep").status_code == 409                                           # người khác đang phụ trách
    di(ba, i, "take", who="sep")
    assert lam_ba(ba, i, "start").status_code == 409 and lam_ba(ba, i, "start", who="sep").status_code == 200
    for a in ("reopen", "reject"):                                                                       # BA đã nhận: người quản lý bài không rút được
        assert lam(ba, i, a, reason="x").status_code == 409, a
    admins(ba.code, ["sep"])                                                                              # mất quyền quản trị là hết quyền BA
    assert lam_ba(ba, i, "take").status_code == 403 and hang(ba, "tpsale", state="build")["items"][0]["prop"]["acts"] == []
    ba.cookies.clear()
    assert ba.post(f"{L}/ideas/{i}/proposal", json={"action": "start", "rev": 1}).status_code == 401


def test_chua_tiep_nhan_thi_nguoi_quan_ly_bai_con_rut_duoc(ba):
    assert lam(ba, ba.ids[0], "reopen").json()["state"] == "pending" and hang(ba, "tpkho", state="build")["total"] == 0


def test_hai_ba_cung_bam_chi_mot_nguoi_duoc(ba):
    i = ba.ids[0]
    admins(ba.code, ["tpkho", "sep"])
    us = [main_auth.resolve(u) for u in ("tpkho", "sep")] * 3
    r = rev(i)

    def go(u):
        try:
            return lessons_review.ba_step(i, {"action": "accept", "rev": r}, u)["status"]
        except HTTPException as e:
            return e.status_code
    with ThreadPoolExecutor(6) as ex:
        kq = list(ex.map(go, us))
    assert sorted(map(str, kq)) == ["409"] * 5 + ["got"] and len(db.rows("SELECT * FROM ls_audit WHERE action='ba_accept'")) == 1


def test_tao_quy_trinh_moi_chi_nguoi_quan_ly_quy_trinh(ba, monkeypatch):
    i = ba.ids[1]
    de_nghi(ba, i, kind="new")
    assert i not in [x["id"] for x in hang(ba, "tpkho", state="build")["items"]] and lam_ba(ba, i, "accept").status_code == 403
    n = len(db.rows("SELECT * FROM wf_templates"))
    goc = workflow.is_manager
    monkeypatch.setattr(workflow, "is_manager", lambda u: u["username"] == "tpkho" or goc(u))               # nay có quyền Quản lý quy trình
    di(ba, i, "accept", "start")
    assert xong(ba, i, True).status_code == 400
    assert xong(ba, i, True, **dich(ba)).status_code == 200
    assert len(db.rows("SELECT * FROM wf_templates")) == n and cua_toi(ba, 1)[0]["status"] == "ba_applied"


def test_nguoi_gui_khong_thay_ten_quy_trinh_ngoai_quyen(ba):
    i = ba.ids[0]
    di(ba, i, "accept", "start")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.viewers',json(?)) WHERE code=?", (json.dumps({"depts": ["KHO"], "users": []}), ba.code))
    assert not workflow.can_view(main_auth.resolve("sale1"), workflow.template(ba.code))
    assert xong(ba, i, True, **dich(ba)).status_code == 200
    y, tho = cua_toi(ba)
    assert y["ba"]["applied"] and "Chuẩn bị sự kiện" not in tho and ba.code not in tho and "In tài liệu" not in tho


def test_de_nghi_cu_cua_s4_dung_tiep_duoc(ba):
    i = ba.ids[0]
    assert db.one("SELECT status, owner FROM ls_proposals WHERE idea_id=?", (i,)) == {"status": None, "owner": None}      # dòng S4: chưa có gì ở cột mới
    y, _ = cua_toi(ba)
    assert y["status"] == "build" and "ba" not in y
    b = ba.ids[1]                                                                                        # "chuyển chờ xây dựng" cũ, chưa có dòng đề nghị
    assert lam(ba, b, "ack").status_code == 200
    with db.cursor() as con:
        con.execute("UPDATE ls_ideas SET state='build' WHERE id=?", (b,))
        con.execute("UPDATE ls_reviews SET reason='Cần quy trình in ấn' WHERE idea_id=?", (b,))
    lessons_review.fill()
    lessons_review.fill()
    p = db.one("SELECT * FROM ls_proposals WHERE idea_id=?", (b,))
    assert (p["kind"], p["body"], p["status"]) == ("new", "Cần quy trình in ấn", None) and Y["bad"][0] not in p["title"]
    assert len(db.rows("SELECT * FROM ls_proposals")) == 2


def test_loc_theo_buoc_ba(ba):
    de_nghi(ba, ba.ids[1])
    di(ba, ba.ids[0], "accept")
    q = hang(ba, "tpkho", state="build")
    assert {k["key"]: k["n"] for k in q["ba"]} == {"wait": 1, "got": 1, "doing": 0, "hold": 0} and q["total"] == 2
    assert [x["id"] for x in hang(ba, "tpkho", state="build", ba="got")["items"]] == [ba.ids[0]]
    assert login(ba, "tpkho").get(f"{L}/ideas", params={"state": "build", "ba": "la"}).status_code == 400


def test_thong_ke_khong_dem_trung(bai):  # noqa: F811
    admins(bai.code, ["tpsale"])
    assert so(bai) == (1, 4, 0, 0)
    a, b, c, d = bai.ids
    ticket(bai, "In tài liệu")
    to = dich(bai)
    lam(bai, b, "ack")
    assert lam(bai, b, "approve", note="Chốt bản in trước 3 ngày", **to).status_code == 200
    assert so(bai) == (1, 4, 1, 1)
    assert lam(bai, d, "draft", note="x", **to).status_code == 200
    into = {"into": b, "into_rev": rev(b), "ver": to["ver"]}
    assert lam(bai, d, "merge", **into).status_code == 200                                               # ý gộp vào ý của chính mình: vẫn là một
    assert so(bai) == (1, 4, 1, 1)
    assert lam(bai, c, "dup", into=a).status_code == 200 and so(bai) == (1, 4, 1, 1)                       # ý trùng không tính thêm
    assert lam(bai, a, "reject", reason="NỘI BỘ", reply="Cảm ơn, phòng đang làm cách khác").status_code == 200
    y, tho = cua_toi(bai)
    assert [t["body"] for t in y["thread"]] == ["Cảm ơn, phòng đang làm cách khác"] and "NỘI BỘ" not in tho
    assert lam(bai, b, "stop", reason="Hết dùng").status_code == 200 and so(bai) == (1, 4, 1, 0)           # đã ngừng thì không còn là đang áp dụng
    send(bai, "Bài thứ hai")
    assert so(bai)[0] == 2 and so(bai, "tpkho") == (0, 0, 0, 0)


@node
def test_giao_dien_ba_va_nguoi_gui(tmp_path):
    chay(r"""
const P=o=>({kind:'edit',label:'Đề nghị sửa quy trình',title:'Thêm bước',body:'Làm rõ',by:'TP',at:'2026-12-24T09:00',tpl:'sk',tpl_name:'Sự kiện',ver:1,ver_now:1,status:'wait',status_name:'Chờ tiếp nhận',owner:null,acts:['accept','decline'],times:[],reply:null,result:null,result_to:null,applied:false,...o});
const B=(o,st='build')=>Y(1,{state:st,src:null,ba_only:true,post_id:null,quote:'',issue:'Thêm bước',can_edit:false,can_close:false,acts:[],thread:[],prop:P(o)});
L().tab='rev';L().rst='build';L().d=D({review:1});const ve1=x=>{L().r=R([x],{ba:[{key:'wait',name:'Chờ tiếp nhận',n:1}],viewable:T});state.wf.lsF={};L().sel=null;return lsRevHTML()};
let h=ve1(B({}));dung('nút tiếp nhận và từ chối',h.includes('Tiếp nhận</button>')&&h.includes('Từ chối…')&&!h.includes('Hoàn thành…'));dung('có lọc theo bước',h.includes('Mọi bước xử lý'));dung('không có nút mở bài',!h.includes('Xem cả bài'));
h=ve1(B({status:'hold',status_name:'Tạm hoãn',owner:'BA Một',reply:'Chờ <b>',acts:['resume']}));dung('thấy lý do hoãn, không chèn HTML',h.includes('Lý do tạm hoãn')&&h.includes('Chờ &lt;b&gt;')&&h.includes('Làm tiếp'));
h=ve1(B({status:'done',status_name:'Đã hoàn thành',result:'Xong',acts:['apply']},'done'));dung('đóng khác áp dụng',h.includes('Chưa áp dụng, chỉ đóng đề nghị')&&h.includes('Xác nhận đã áp dụng…'));
h=ve1(B({status:'done',result:'Xong',applied:true,acts:[],result_to:{hidden:true}},'done'));dung('đã áp dụng',h.includes('Đã áp dụng vào quy trình')&&h.includes('Quy trình bạn không được xem'));
state.wf.lsBf={act:'finish',real:true,tpl:'sk',p:P({})};dung('chưa có bản mới thì hỏi',!!lsBaSame(state.wf.lsBf));state.wf.lsBf.real=false;dung('chỉ đóng thì không hỏi',!lsBaSame(state.wf.lsBf));
const m=lsBaMy({status:'declined',ba:{times:[{name:'Tiếp nhận',at:'2026-12-24T09:00'}],reply:'Đã có <i>',result:null,applied:false}});dung('người gửi thấy lý do',m.includes('Đã có &lt;i&gt;')&&m.includes('Tiếp nhận 24/12/2026'));
const d=D();d.posts=[{id:9,kind:'lesson',at:'2026-12-22T10:00',body:'một'}];d.stats={posts:12,ideas:30,noted:7,applied:3};L().d=d;L().my={};h=lsMineHTML();dung('ba số',h.includes('<strong>12</strong>')&&h.includes('<strong>7</strong>')&&h.includes('<strong>3</strong>'));""", tmp_path)


def test_ba_ap_dung_thi_bao_nguoi_gop_dong_khong_ap_dung_thi_khong(ba):
    tin = lambda: [r["text"] for r in db.rows("SELECT text FROM notifications WHERE username='sale1' ORDER BY id")]  # noqa: E731
    de_nghi(ba, ba.ids[1])
    for i in ba.ids[:2]:
        di(ba, i, "accept", "start")
    truoc = tin()
    assert xong(ba, ba.ids[0], False).status_code == 200 and tin() == truoc
    assert xong(ba, ba.ids[1], True, **dich(ba)).status_code == 200
    moi = tin()[len(truoc):]
    assert len(moi) == 1 and "Thêm bước chốt file" not in moi[0] and "TPKHO" not in moi[0]
