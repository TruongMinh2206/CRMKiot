"""Chỉ Đề xuất phải xét, Làm tốt / Chưa tốt để đọc; giải pháp đã chốt gắn vào việc của sự kiện và mang sang sự kiện tạo sau. Dữ liệu giả."""
import json

import pytest

from app import backup, db, events
from conftest import login
from test_lessons_ai import L, env  # noqa: F401 — env là fixture dùng chung
from test_lessons_chiase import F_JS, goi, kho, sale2, sk  # noqa: F401 — fixture dùng chung
from test_lessons_form import gui
from test_lessons_moi import chuong
from test_lessons_triage import Y, bai, lam, rows  # noqa: F401
from test_lessons_ui import chay, node

CHI_DOC = {"good": ["Mời khách sớm"], "bad": ["Thiếu ghế"]}


def ds(c, xet="", who="tpsale"):
    return login(c, who).get(f"{L}/summary", params={"xet": xet}).json()


def bai_(c, pid, who="tpsale"):
    return login(c, who).get(f"{L}/posts/{pid}").json()


def doc(c, pid, who="tpsale"):
    return login(c, who).post(f"{L}/posts/{pid}/read", json={})


# ---------------------------------------------------------------------------
# Chỉ đề xuất phải xét
# ---------------------------------------------------------------------------
def test_chi_dem_de_xuat(bai):  # noqa: F811
    p, = ds(bai, "todo")["posts"]
    assert (p["left"], p["unread"], p["todo"]) == (1, False, True)
    d = bai_(bai, bai.pid)
    assert [(x["grp"], x["read"], x["acts"]) for x in d["ideas"]][:3] == [("good", True, []), ("bad", True, []), ("bad", True, [])]
    assert d["ideas"][3]["read"] is False and {"ack", "ask", "dup", "reject"} <= set(d["ideas"][3]["acts"]) and d["unread"] is False
    assert doc(bai, bai.pid).status_code == 409                                              # còn đề xuất chưa xét
    assert lam(bai, bai.ids[3], "ack").json()["ok"]
    assert ds(bai, "todo")["posts"] == [] and [p["id"] for p in ds(bai, "ok")["posts"]] == [bai.pid]
    assert [t for t, _ in chuong("sale1")] == ["Bài học bạn gửi đã được xem, 1 ý được duyệt"]
    x = login(bai, "sale1").get(f"{L}/mine/{bai.pid}").json()["ideas"]
    assert [i["label"] for i in x] == ["Đã xem", "Đã xem", "Đã xem", "Đã duyệt"]


def test_bai_khong_co_de_xuat_thi_da_doc(env):  # noqa: F811
    pid = gui(login(env, "sale1"), CHI_DOC).json()["id"]
    p, = ds(env, "todo")["posts"]
    assert (p["left"], p["unread"]) == (0, True) and login(env, "tpsale").get(L).json()["can"]["posts"] == 1
    assert {i["status"] for i in login(env, "sale1").get(f"{L}/mine/{pid}").json()["ideas"]} == {"sent"}
    for who in ("sale1", "sale2", "tpkho"):
        assert doc(env, pid, who).status_code in (403, 404), who
    assert doc(env, pid).json() == {"ok": True} and doc(env, pid).json() == {"ok": True}
    assert [t for t, _ in chuong("sale1")] == ["Bài học bạn gửi đã được xem"]                  # bấm hai lần chỉ báo một tin
    assert ds(env, "todo")["posts"] == [] and login(env, "tpsale").get(L).json()["can"]["posts"] == 0 and bai_(env, pid)["unread"] is False
    assert {r["state"] for r in rows(pid)} == {"pending"} and kho(env, "sale2")["items"] == []   # không đổi trạng thái, không lên Thư viện


def test_lam_tot_van_ghi_nhan_duoc_neu_muon(env):  # noqa: F811
    pid = gui(login(env, "sale1"), CHI_DOC).json()["id"]
    a = rows(pid)[0]["id"]
    assert lam(env, a, "ack", share=True, text="Mời khách sớm").json()["ok"]
    assert [x["text"] for x in kho(env, "sale2")["items"]] == ["Mời khách sớm"] and ds(env, "todo")["posts"] == []
    assert [t for t, _ in chuong("sale1")] == ["Bài học bạn gửi đã được xem, 1 ý được duyệt"]


def test_y_chua_tot_da_hoi_tu_truoc_thi_van_chi_de_doc(bai):  # noqa: F811
    b = bai.ids[1]
    assert lam(bai, b, "ask", reason="Ở khâu nào?").json()["ok"]
    rv = db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (b,))["rev"]
    r = login(bai, "sale1").post(f"{L}/mine/ideas/{b}", json={"body": "Ở khâu in", "rev": rv})
    assert r.status_code == 200, r.text
    x = bai_(bai, bai.pid)["ideas"][1]
    assert x["read"] is True and x["acts"] == [] and x["thread"][-1]["body"] == "Ở khâu in" and ds(bai, "todo")["posts"][0]["left"] == 1   # vẫn đọc được câu trả lời


# ---------------------------------------------------------------------------
# Đã duyệt: gộp theo sự kiện; Thư viện: mục Từ chối
# ---------------------------------------------------------------------------
def gop_(c, who="tpsale", **q):
    return login(c, who).get(f"{L}/summary", params={"xet": "ok", **q}).json()["groups"]


def test_da_duyet_gop_theo_su_kien(sk):  # noqa: F811
    c = sk
    assert gop_(c, "qly") == [] and ds(c, "todo", "qly")["groups"] is None
    p2 = gui(login(c, "sale2"), {"fix": ["Mời sớm hơn hai tuần", "Thuê thêm xe"]}).json()["id"]
    p3 = gui(login(c, "sale1"), CHI_DOC).json()["id"]
    a, b = [r["id"] for r in rows(p2)]
    lam(c, c.ids[3], "ack", "qly")
    assert lam(c, a, "dup", "qly", into=c.ids[3]).json()["ok"] and lam(c, b, "reject", "qly", reason="Tốn kém").json()["ok"] and doc(c, p3, "qly").json()["ok"]
    g = gop_(c, "qly")
    assert [(x["name"], x["people"]) for x in g] == [("Ngày hội", 1), ("Khác", 2)]                     # Khác luôn nằm cuối
    hoi = {x["id"]: x for x in g[0]["ideas"]}
    assert [hoi[i]["label"] for i in c.ids[:4]] == [None] * 4 and hoi[c.ids[3]]["post_id"] == c.pid
    assert {(x["text"], x["label"]) for x in g[1]["ideas"] if x["grp"] == "fix"} == {("Mời sớm hơn hai tuần", "Trùng ý khác")}   # ý gốc ở nhóm khác thì không nhập; ý bị từ chối nằm ở mục riêng
    assert "Tốn kém" not in json.dumps(g, ensure_ascii=False)


def test_da_duyet_y_trung_nhap_mot_dong(env):  # noqa: F811
    p1, p2 = (gui(login(env, w), {"fix": [t]}).json()["id"] for w, t in (("sale1", "Mời sớm"), ("sale2", "Mời khách sớm")))
    a, b = rows(p1)[0]["id"], rows(p2)[0]["id"]
    lam(env, a, "ack")
    lam(env, b, "dup", into=a)
    x, = gop_(env)[0]["ideas"]
    assert (x["id"], len(x["by"]), x["label"]) == (a, 2, None)
    assert gop_(env, "tpkho") == [] and login(env, "sale1").get(f"{L}/summary", params={"xet": "ok"}).status_code == 403     # ngoài phạm vi


def test_thu_vien_tu_choi_chi_quan_ly(bai):  # noqa: F811
    f = bai.ids[3]
    assert lam(bai, f, "reject", reason="Lý do nội bộ").json()["ok"]
    x, = kho(bai, "tpsale")["rejected"]
    assert (x["id"], x["post_id"], x["reason"], x["grp"]) == (f, bai.pid, "Lý do nội bộ", "fix") and x["text"] == rows(bai.pid)[3]["quote"]
    for who in ("sale1", "sale2"):                                                                    # nhân viên, kể cả người gửi
        k = kho(bai, who)
        assert k["rejected"] is None and "Lý do nội bộ" not in json.dumps(k, ensure_ascii=False) and x["text"] not in json.dumps(k, ensure_ascii=False), who
    assert not kho(bai, "tpkho")["rejected"]                                                          # trưởng phòng khác
    assert lam(bai, f, "reopen").json()["ok"] and kho(bai, "tpsale")["rejected"] == []


# ---------------------------------------------------------------------------
# Giải pháp của sự kiện
# ---------------------------------------------------------------------------
def viec(eid, text="Nhắn mời từng khách cũ", tid="c", phase=1):
    with db.cursor() as con:
        return con.execute("INSERT INTO event_tasks(event_id,tid,phase,dept,text,off,custom,status) VALUES(?,?,?,'SALE',?,-7,1,'todo')", (eid, tid, phase, text)).lastrowid


def gp(eid):
    return [(r["body"], r["task_id"], r["src"]) for r in db.rows("SELECT * FROM event_lessons WHERE event_id=? ORDER BY id", (eid,))]


def tao(c, who="qly", **b):
    r = login(c, who).post("/api/events", json={"name": "Hội sau", "date": "2027-03-01", **b})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def chot(c, eid, who="qly", **b):
    return login(c, who).post(f"/api/events/{eid}/lesson", json=b)


@pytest.fixture()
def gop(sk):  # noqa: F811
    sk.t = viec(sk.eid)
    sk.fix = sk.ids[3]
    return sk


def test_ghi_nhan_kem_viec_bao_mot_tin(gop):
    item = {"id": gop.fix, "rev": 0, "share": True, "text": "Nhắn mời trước 2 tuần", "event": True, "task": gop.t}
    gui_ = lambda who, **kw: login(gop, who).post(f"{L}/posts/{gop.pid}/ack", json={"items": [{**item, **kw}]})  # noqa: E731
    assert gui_("xetbai").status_code == 403 and gui_("qly", task=viec(999)).status_code == 400     # không sửa được sự kiện; việc của sự kiện khác
    assert rows(gop.pid)[3]["state"] == "pending" and gp(gop.eid) == [] and not db.rows("SELECT * FROM ls_shares")
    assert gui_("qly").json() == {"ok": True, "n": 1}
    assert gp(gop.eid) == [("Nhắn mời trước 2 tuần", gop.t, None)] and [x["text"] for x in kho(gop, "sale2")["items"]] == ["Nhắn mời trước 2 tuần"]
    assert [t for t, _ in chuong("sale1")] == ["Bài học bạn gửi đã được xem, 1 ý được duyệt"]
    x = bai_(gop, gop.pid, "qly")["ideas"][3]
    assert x["event"]["text"] == "Nhắn mời trước 2 tuần" and x["event"]["can"] is False
    d = login(gop, "xetbai").get(f"/api/events/{gop.eid}").json()
    assert [(s["body"], s["task_id"], s["own"]) for s in d["solutions"]] == [("Nhắn mời trước 2 tuần", gop.t, True)]
    assert "sale1" not in json.dumps(d["solutions"])


def test_con_thong_tin_rieng_thi_chua_ghi_gi(gop):
    r = login(gop, "qly").post(f"{L}/posts/{gop.pid}/ack", json={"items": [{"id": gop.fix, "rev": 0, "share": False, "text": "Gọi 0901234567", "event": True}]}).json()
    assert r["ok"] is False and r["found"] and gp(gop.eid) == [] and rows(gop.pid)[3]["state"] == "pending"


def test_hoan_tac_hoac_bo_thi_dua_lai_duoc(gop):
    lam(gop, gop.fix, "ack", "qly")
    assert goi(gop, gop.fix, "event", "qly", text="Lần một", task=gop.t).json()["ok"]
    lam(gop, gop.fix, "reopen", "qly")
    assert gp(gop.eid) == [] and not db.rows("SELECT * FROM ls_to_event")
    lam(gop, gop.fix, "ack", "qly", share=True, text="x")
    x, = kho(gop, "qly")["items"]
    assert x["to_event"]["in"] is False and "to_event" not in kho(gop, "xetbai")["items"][0]         # nút ở Thư viện chỉ có khi sửa được sự kiện
    assert goi(gop, gop.fix, "event", "qly", text="Lần hai").json()["ok"] and kho(gop, "qly")["items"][0]["to_event"]["in"] is True
    i = db.one("SELECT id FROM event_lessons")["id"]
    assert chot(gop, gop.eid, id=i, delete=True).json()["ok"] and gp(gop.eid) == []
    assert goi(gop, gop.fix, "event", "qly", text="Lần ba").json()["ok"]


def test_sua_giai_phap_o_trang_su_kien(gop):
    assert chot(gop, gop.eid, "xetbai", text="x").status_code == 403 and chot(gop, gop.eid, text=" ").status_code == 400
    assert chot(gop, gop.eid, text="x", task_id=10 ** 6).status_code == 400 and chot(gop, gop.eid, text="a" * 2001).status_code == 400
    i = chot(gop, gop.eid, text="Đặt thêm ghế").json()["id"]
    assert chot(gop, gop.eid, id=i, task_id=gop.t).json()["ok"] and gp(gop.eid) == [("Đặt thêm ghế", gop.t, None)]
    assert chot(gop, gop.eid, id=i, text="Đặt thêm 20 ghế", task_id=None).json()["ok"] and gp(gop.eid) == [("Đặt thêm 20 ghế", None, None)]
    assert chot(gop, tao(gop), id=i, text="y").status_code == 404                                   # giải pháp của sự kiện khác
    login(gop, "xetbai")
    assert gop.get("/api/events/carry").status_code == 403 and gop.get(f"{L}/events/{gop.eid}/tasks").status_code == 403
    d = login(gop, "qly").get(f"{L}/events/{gop.eid}/tasks").json()
    assert [t["id"] for t in d["tasks"]] == [gop.t] and [s["name"] for s in d["steps"]][:2] == ["Lên kế hoạch", "Chuẩn bị"]


def test_duyet_chon_ca_buoc_va_muc_quan_trong(gop):
    s = login(gop, "qly").get(f"{L}/events/{gop.eid}/tasks").json()["steps"][2]
    assert lam(gop, gop.fix, "ack", "qly", share=False, text="Đặt hai bàn đón", event=True, step="khongco").status_code == 400 and gp(gop.eid) == []
    assert lam(gop, gop.fix, "ack", "qly", share=False, text="Đặt hai bàn đón", event=True, step=s["sid"], level=1).json()["ok"]
    x, = login(gop, "qly").get(f"/api/events/{gop.eid}").json()["solutions"]
    assert (x["body"], x["step"], x["task_id"], x["level"]) == ("Đặt hai bàn đón", s["sid"], None, 1)


def test_dua_vao_su_kien_sau_khi_duyet_cung_chon_duoc(gop):
    assert lam(gop, gop.fix, "ack", "qly").json()["ok"]
    assert goi(gop, gop.fix, "event", "qly", text="Đặt hai bàn đón", task=gop.t, level=1).json()["ok"]
    x, = login(gop, "qly").get(f"/api/events/{gop.eid}").json()["solutions"]
    assert (x["task_id"], x["level"]) == (gop.t, 1)


def test_mang_sang_su_kien_moi_dung_viec(gop):
    mau = tao(gop, name="Hội mẫu", date="2027-01-01")
    t1 = db.one("SELECT * FROM event_tasks WHERE event_id=? AND tid='t01'", (mau,))
    chot(gop, mau, text="Chốt mục tiêu sớm", task_id=t1["id"])                                     # việc của quy trình mẫu: theo mã
    chot(gop, gop.eid, text="Nhắn mời trước 2 tuần", task_id=gop.t)                                 # việc tự thêm: theo chữ
    chot(gop, gop.eid, text="Dự phòng trời mưa")
    chot(gop, gop.eid, text="chốt  mục tiêu SỚM")                                                   # trùng câu thì chỉ gợi ý một lần
    g = login(gop, "qly").get("/api/events/carry").json()
    assert [(x["body"], x["event"]) for x in g] == [("Chốt mục tiêu sớm", "Hội mẫu"), ("Nhắn mời trước 2 tuần", "Ngày hội"), ("Dự phòng trời mưa", "Ngày hội")]
    a = tao(gop, carry=[g[0]["id"], g[1]["id"], 10 ** 6, "x"])
    m = db.one("SELECT id FROM event_tasks WHERE event_id=? AND tid='t01'", (a,))["id"]
    assert gp(a) == [("Chốt mục tiêu sớm", m, "Hội mẫu"), ("Nhắn mời trước 2 tuần", None, "Ngày hội")]  # quy trình mẫu không có việc đó: để chung
    b = tao(gop, clone_from=gop.eid, carry=[x["id"] for x in g])
    moi = db.one("SELECT id FROM event_tasks WHERE event_id=? AND text='Nhắn mời từng khách cũ'", (b,))["id"]
    assert ("Nhắn mời trước 2 tuần", moi, "Ngày hội") in gp(b) and len(gp(b)) == 3 and gp(tao(gop)) == []  # không chọn thì không mang
    assert len(login(gop, "qly").get("/api/events/carry").json()) == 3                               # bản mang sang không tự nhân lên; vẫn mang được sang đời thứ ba
    s = login(gop, "qly").get(f"/api/events/{b}").json()["solutions"]
    assert all(x["own"] is False for x in s)
    t = login(gop, "qly").post(f"/api/events/{a}/task", json={"text": "Gọi mời", "dept": "SALE"}).json()["id"]
    i = db.one("SELECT id FROM event_lessons WHERE event_id=? AND task_id IS NULL", (a,))["id"]
    assert chot(gop, a, id=i, task_id=t).json()["ok"] and gp(a)[1] == ("Nhắn mời trước 2 tuần", t, "Ngày hội")


def test_xoa_viec_xoa_su_kien(gop):
    chot(gop, gop.eid, text="Một", task_id=gop.t)
    login(gop, "qly").post(f"/api/events/{gop.eid}/task", json={"id": gop.t, "delete": True})
    assert login(gop, "qly").get(f"/api/events/{gop.eid}").json()["solutions"][0]["task_id"] is None   # việc bị xoá thì giải pháp thành chung
    r = login(gop, "admin", "admin-test").post("/api/events", json={"id": gop.eid, "delete": True})
    assert r.status_code == 200 and not db.rows("SELECT * FROM event_lessons") and "event_lessons" in backup.TABLES


def test_y_da_dua_tu_truoc_thanh_giai_phap_mot_lan(gop):
    with db.cursor() as con:
        con.executemany("INSERT INTO ls_to_event(idea_id,event_id,body,at,by) VALUES(?,?,?,'2026-12-24','qly')", [(gop.fix, gop.eid, "Câu cũ"), (gop.ids[0], 10 ** 6, "Sự kiện đã xoá")])
    events.upgrade()
    events.upgrade()
    assert gp(gop.eid) == [("Câu cũ", None, None)] and len(db.rows("SELECT * FROM event_lessons")) == 1
    assert db.one("SELECT lessons FROM events WHERE id=?", (gop.eid,))["lessons"] == "Dòng cũ\n"


# ---------------------------------------------------------------------------
# Giao diện (Node)
# ---------------------------------------------------------------------------
@node
def test_giao_dien_chi_de_xuat_co_viec_phai_lam(tmp_path):
    chay(F_JS + r"""
const G=(id,o)=>F(id,{read:true,look:true,...o});L().tab='sum';L().post=9;L().q=[9];L().d=D();L().p=DP([G(1,{acts:[]}),G(2,{grp:'bad',acts:[]}),F(3,{grp:'fix'})]);let h=lsDetHTML();
dung('đếm và nút chỉ theo đề xuất',h.includes('Còn 1 ý chờ duyệt')&&h.includes('Duyệt 1 đề xuất')&&!h.includes('Đã đọc'));dung('chỉ đề xuất có ô chọn',h.split('type="checkbox"').length===2&&lsIdea(L().p.ideas[2]).includes('checkbox'));
L().mk=null;L().p=DP([G(1,{read:false,state:'noted',acts:['reopen']}),G(2,{grp:'bad',read:false,state:'rejected',acts:['reopen'],reason_out:'x'}),F(3,{grp:'fix',state:'noted',acts:['reopen']})]);h=lsDetHTML();dung('ý tốt / chưa tốt đã xử lý từ trước cũng không có ô chọn',h.split('type="checkbox"').length===2);
L().mk=null;L().p=DP([G(1,{acts:[]}),G(2,{grp:'bad',acts:[]})],{unread:true});h=lsDetHTML();dung('không có đề xuất: một nút Đã đọc',h.includes('Chưa đọc')&&h.includes('evRun(this,lsRead)')&&!h.includes('lsAll('));
L().p=DP([G(1,{acts:[]})],{unread:true});dung('bài một ý tốt: chỉ có Đã đọc',lsPkHTML().includes('Đã đọc')&&!lsDetHTML().includes('checkbox'));
L().p=DP([G(1,{acts:[]})],{unread:true,review:false});dung('chỉ xem thì không có nút',!lsDetHTML().includes('lsRead'));
dung('danh sách bài',lsLeftT({ideas:2,left:0,unread:true})[1]==='Chưa đọc'&&lsLeftT({ideas:3,left:1})[1]==='Còn 1 ý');""", tmp_path)


@node
def test_giao_dien_ghi_nhan_chon_viec(tmp_path):
    chay(F_JS + r"""
globalThis.evShort=s=>s;L().post=9;L().d=D();globalThis.wfReload=async()=>{};L().p=DP([F(1,{grp:'fix',event:{id:5,name:'Hội',text:null,can:false}}),F(2,{grp:'fix'})]);state.wf.lsTk={steps:[{sid:'b1',name:'Lên kế hoạch'},{sid:'b2',name:'Chạy <i>thử</i>'}],tasks:[{id:7,text:'Mời <b>khách</b>',phase:1}]};
let h=lsTkSel('7','x()',1);dung('ô chọn việc',h.includes('Chung cho cả sự kiện')&&h.includes('value="7" selected')&&h.includes('Không đưa vào sự kiện')&&!h.includes('<b>khách')&&h.includes('label="Chạy &lt;i')&&!h.includes('<i>thử'));
dung('chọn được cả bước',lsTkSel('s:b1','x()').includes('value="s:b1" selected')&&JSON.stringify([lsEvAt({task:'s:b2',imp:true}),lsEvAt({task:'7'}),lsEvAt({task:''})])==='[{"task":null,"step":"b2","level":1},{"task":7,"step":null,"level":0},{"task":null,"step":null,"level":0}]');
dung('đưa rồi thì không hỏi lại',!lsEvOf({event:{id:5,name:'Hội',text:'x'}})&&!lsEvOf({event:null})&&lsEvOf(L().p.ideas[0]).id===5);
const x={id:1,text:'Câu',grp:'fix',at:'2026-12-24',event:{id:5,name:'Hội'},useful:0};dung('nút ở Thư viện',lsLibCard({...x,to_event:{in:false,rev:1}}).includes('Đưa vào sự kiện…')&&lsLibCard({...x,to_event:{in:true,rev:1}}).includes('Đã vào bài học sự kiện')&&!lsLibCard(x).includes('sự kiện…'));""", tmp_path)


@node
def test_giao_dien_da_duyet_va_tu_choi(tmp_path):
    chay(r"""
L().tab='sum';L().xet='ok';L().d=D({posts:0,ba:null});const g=(o)=>({id:1,post_id:9,grp:'fix',text:'Mời <b>sớm</b>',by:['An','Bình'],label:null,...o});
L().s={rounds:[],round:null,depts:[],members:[],posts:[{id:9}],total:1,views:{todo:1,ok:1,no:3,'':2},groups:[{key:'e5',name:'Ngày hội',people:2,ideas:[g({id:2,grp:'bad',by:['An'],text:'Thiếu ghế'}),g()]}]};let h=lsSumHTML();
dung('thứ tự bốn mục',['Tất cả (2)','Chờ duyệt (1)','Đã duyệt (1)','Từ chối (3)'].map(t=>h.indexOf(t)).every((v,i,A)=>v>0&&(!i||v>A[i-1])));dung('đề xuất nằm trên cùng',h.indexOf('Đề xuất đã duyệt')>0&&h.indexOf('Đề xuất đã duyệt')<h.indexOf('Thiếu ghế'));dung('gộp theo sự kiện',h.includes('Ngày hội')&&h.includes('2 người góp')&&h.includes('An, Bình · 2 người')&&h.split('lsOpen(9)').length===3&&!h.includes('lspr"'));
dung('chặn HTML, bỏ nhóm trống',!h.includes('<b>sớm')&&!h.includes('Làm tốt')&&!h.includes('>Đã duyệt<'));
L().tab='lib';const x={id:1,text:'Câu 1',grp:'fix',at:'2026-12-24',by:null,event:null,useful:0};L().lib={items:[x],left:{},rejected:null};dung('nhân viên không thấy mục Từ chối',!lsLibHTML().includes('Từ chối'));
L().lrj=true;dung('không có quyền thì vẫn là mục Đã duyệt',lsLibHTML().includes('Câu 1'));L().lib.rejected=[{id:2,text:'Thuê <i>xe</i>',grp:'fix',dept:'SALE',at:'2026-12-24',by:'An',event:null,post_id:9,reason:'Tốn kém'}];h=lsLibHTML();
dung('mục Từ chối tách riêng',h.includes('Đã duyệt (1)')&&h.includes('Từ chối (1)')&&h.includes('Lý do: Tốn kém')&&h.includes('lsOpen(9)')&&!h.includes('Câu 1')&&!h.includes('<i>xe'));lsLibT(false);dung('quay lại',lsLibHTML().includes('Câu 1')&&!lsLibHTML().includes('Tốn kém'));""", tmp_path)
