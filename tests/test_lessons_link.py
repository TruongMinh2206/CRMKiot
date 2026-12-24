"""Bài Học, liên kết: nhiều quy trình và bước, sự kiện, công việc chung; quyền kiểm ở máy chủ, không lộ tên ngoài quyền. Dữ liệu giả."""
import json

import pytest

from app import db, lessons_link, workflow
from conftest import login
from test_lessons import ADMIN, L, _round, _sum, team  # noqa: F401 — team là fixture dùng chung
from test_lessons_form import W_JS, gui, luu, nhap
from test_lessons_ui import chay, node

Y = {"bad": ["Thiếu xe đẩy"]}


@pytest.fixture()
def kin(team):  # noqa: F811
    """Quy trình huydon chỉ phòng Kế toán xem được; nhóm quyền kho không có trang Sự kiện."""
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=json_set(COALESCE(cfg,'{}'),'$.viewers',json('{\"depts\":[\"KT\"],\"users\":[]}')) WHERE code='huydon'")
        r = con.execute("SELECT pages FROM roles WHERE code='kho'").fetchone()
        con.execute("UPDATE roles SET pages=? WHERE code='kho'", (json.dumps([p for p in json.loads(r["pages"]) if p != "events"]),))
    workflow._pcache.clear()
    return team


def buoc(code):
    return [s["id"] for s in workflow.template(code)["steps"]]


def bai(c):
    return c.get(L).json()["posts"][0]


def chon(c, rid=0):
    r = c.get(f"{L}/links", params={"round_id": rid})
    assert r.status_code == 200, r.text
    return r.json()


def test_da_lien_ket_luu_va_hien_o_moi_noi(kin):
    c, (a, b), k = login(kin, "sale1"), buoc("hoankho")[:2], buoc("xld")[0]
    link = {"procs": [{"tpl": "hoankho", "steps": [b, a]}, {"tpl": "xld", "steps": [k]}], "event": 5, "work": {"dept": "KHO", "topic": " Giao ban "}}
    d = luu(c, Y) and nhap(c)
    r = c.put(f"{L}/draft", json={"ideas": Y, "link": link, "rev": d["rev"]}).json()
    assert nhap(c)["link"] == {**link, "work": {"dept": "KHO", "topic": "Giao ban"}}
    before = [db.rows(f"SELECT * FROM {t}") for t in ("wf_templates", "wf_tickets", "events", "event_tasks")]
    pid = gui(c, Y, link=link, draft={"rev": r["rev"]}).json()["id"]
    v = bai(c)["link"]
    ten = {t: workflow.template(t) for t in ("hoankho", "xld")}
    assert [(p["name"], [s["no"] for s in p["steps"]]) for p in v["procs"]] == [(ten["hoankho"]["name"], [1, 2]), (ten["xld"]["name"], [1])]
    assert v["event"] == {"id": 5, "name": "Sự kiện thử"} and v["work"] == {"dept": "KHO", "topic": "Giao ban"}
    assert _sum(c, "sep").json()["posts"][0]["link"] == v and c.get(f"{L}/posts/{pid}").json()["post"]["link"] == v
    assert [db.rows(f"SELECT * FROM {t}") for t in ("wf_templates", "wf_tickets", "events", "event_tasks")] == before     # nguồn chỉ đọc
    assert "Giao ban" not in db.one("SELECT body FROM ls_posts")["body"]                                             # AI vẫn nhận đúng phần chữ


def test_chua_ro_lien_ket_van_gui_duoc(kin):
    c = login(kin, "sale1")
    for i, x in enumerate((None, {}, {"procs": [], "event": None, "work": {"dept": "", "topic": " "}})):
        assert gui(c, {"good": [f"ý {i}"]}, link=x).json()["ok"] and bai(c)["link"] is None
    assert gui(c, {"good": ["chỉ quy trình"]}, link={"procs": [{"tpl": "hoankho", "steps": []}]}).json()["ok"]
    assert bai(c)["link"]["procs"][0]["steps"] == []                                                                  # không tự đoán bước


def test_kiem_quyen_va_buoc_o_may_chu(kin):
    c = login(kin, "kho1")
    n = lambda: db.one("SELECT COUNT(*) n FROM ls_posts")["n"]  # noqa: E731
    codes = {t["code"] for t in chon(c)["tpls"]}
    assert "hoankho" in codes and "huydon" not in codes and chon(c)["events"] == []
    ten = workflow.template("huydon")["name"]
    an, khong = (gui(c, Y, link={"procs": [{"tpl": x, "steps": []}]}) for x in ("huydon", "khong-co"))
    assert an.status_code == khong.status_code == 400 and an.text == khong.text and ten not in an.text                 # không lộ là có tồn tại
    an, khong = (gui(c, Y, link={"event": x}) for x in (5, 999))
    assert an.status_code == 400 and an.text == khong.text and "Sự kiện thử" not in an.text
    r = gui(c, Y, link={"procs": [{"tpl": "hoankho", "steps": ["khong-co"]}]})
    assert r.status_code == 400 and "không thuộc quy trình" in r.text
    assert gui(c, Y, link={"work": {"dept": "LA"}}).status_code == 400
    for bad in ([], "x", {"procs": {"a": 1}}, {"procs": [5]}, {"procs": [{"tpl": 1}]}, {"procs": [{"tpl": "xld", "steps": [1]}]}, {"event": "5"}, {"event": True},
                {"procs": [{"tpl": "xld"}, {"tpl": "xld"}]}, {"work": [1]}, {"work": {"dept": 5}}, {"work": {"topic": "a" * 161}}, {"procs": [{"tpl": f"q{i}"} for i in range(11)]}):
        assert gui(c, Y, link=bad).status_code == 400, bad
    assert n() == 0
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET active=0 WHERE code='hoankho'")
    assert gui(c, Y, link={"procs": [{"tpl": "hoankho", "steps": []}]}).status_code == 400                             # quy trình đã đóng


def test_nguoi_xem_khong_co_quyen_thi_che_ten(kin):
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET role='head' WHERE username='kho1'")                                        # lúc gửi có trang Sự kiện
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.viewers',json('{\"depts\":[],\"users\":[\"kho1\"]}')) WHERE code='huydon'")
    workflow._pcache.clear()
    ten, st = workflow.template("huydon")["name"], workflow.template("huydon")["steps"][0]
    c = login(kin, "kho1")
    pid = gui(c, Y, link={"procs": [{"tpl": "huydon", "steps": [st["id"]]}, {"tpl": "hoankho", "steps": []}], "event": 5}).json()["id"]
    assert bai(c)["link"]["procs"][0]["name"] == ten
    with db.cursor() as con:
        r = con.execute("SELECT pages FROM roles WHERE code='head'").fetchone()
        con.execute("UPDATE roles SET pages=? WHERE code='head'", (json.dumps([p for p in json.loads(r["pages"]) if p != "events"]),))
    login(c, "tpkho")
    s, d = c.get(f"{L}/summary"), c.get(f"{L}/posts/{pid}")
    for v in (s.json()["posts"][0]["link"], d.json()["post"]["link"]):
        assert v["procs"][0] == {"hidden": True} and v["procs"][1]["tpl"] == "hoankho" and v["event"] == {"hidden": True}
    assert "Sự kiện thử" not in s.text + d.text and ten not in s.text
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.viewers',json('{\"depts\":[\"KT\"],\"users\":[]}')) WHERE code='huydon'")
    v = bai(login(c, "kho1"))["link"]                                                                               # chính người gửi mất quyền cũng không thấy tên nữa
    assert v["procs"][0] == {"hidden": True} and ten not in json.dumps(v, ensure_ascii=False)


def test_dien_san_theo_dot_co_su_kien(kin):
    rid, khong = _round(kin, event_id=5), _round(kin)
    c = login(kin, "kho1")                                                                                          # không có trang Sự kiện nhưng được mời vào đợt
    o = chon(c, rid)
    assert o["prefill"] == {"event": 5} and [e["id"] for e in o["events"]] == [5] and o["note"] == ""
    assert chon(c, khong)["prefill"] is None
    assert gui(c, Y, rid, link=o["prefill"]).json()["ok"] and bai(c)["link"]["event"]["name"] == "Sự kiện thử"
    with db.cursor() as con:
        con.execute("DELETE FROM events WHERE id=5")
    o = chon(c, rid)
    assert o["prefill"] is None and "không còn" in o["note"] and o["events"] == []                                    # nguồn mất: không điền bừa
    assert gui(c, {"bad": ["ý khác"]}, rid, link={"event": 5}).status_code == 400
    assert c.get(f"{L}/links", params={"round_id": login(kin, "sep").post(f"{L}/rounds", json={"title": "S", "deadline": "2026-12-20", "depts": ["SALE"]}).json()["id"]}).status_code == 403
    assert login(kin, "sale2").get(f"{L}/links", params={"round_id": rid}).status_code == 200


def test_cung_chu_khac_lien_ket_la_bai_khac(kin):
    c = login(kin, "sale1")
    a, b = {"procs": [{"tpl": "hoankho", "steps": []}]}, {"event": 5}
    r = [gui(c, Y, link=x).json() for x in (a, b, a, None)]
    assert [x["dup"] for x in r] == [False, False, True, False] and r[2]["id"] == r[0]["id"]


def test_doi_ten_buoc_xoa_quy_trinh_bai_cu_giu_ten_luc_gui(kin):
    c = login(kin, "sale1")
    s = workflow.template("hoankho")["steps"][0]
    gui(c, Y, link={"procs": [{"tpl": "hoankho", "steps": [s["id"]]}]})
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET steps='[]' WHERE code='hoankho'")
    assert bai(c)["link"]["procs"][0]["steps"] == [{"no": 1, "name": s["name"]}]
    with db.cursor() as con:
        con.execute("DELETE FROM wf_templates WHERE code='hoankho'")
    assert bai(c)["link"]["procs"] == [{"hidden": True}]                                                             # hết căn cứ kiểm quyền: che
    assert login(kin, *ADMIN).get(f"{L}/summary").json()["posts"][0]["link"]["procs"][0]["tpl"] == "hoankho"


def test_nhap_chi_co_lien_ket_va_ma_ngoai_quyen(kin):
    c = login(kin, "kho1")
    r = c.put(f"{L}/draft", json={"ideas": {}, "link": {"procs": [{"tpl": "huydon", "steps": []}]}, "rev": ""}).json()
    assert r["rev"] and workflow.template("huydon")["name"] not in c.get(f"{L}/draft").text + c.get(L).text           # nháp chỉ giữ mã, không trả tên
    assert c.put(f"{L}/draft", json={"ideas": {}, "link": {}, "rev": r["rev"]}).json()["rev"] == "" and nhap(c) is None
    assert lessons_link.shape({"procs": [{"tpl": "a", "steps": ["1", "1"]}]}) == {"procs": [{"tpl": "a", "steps": ["1"]}]}


# ---------------------------------------------------------------------------
# Giao diện (Node)
# ---------------------------------------------------------------------------
@node
def test_form_chon_lien_ket(tmp_path):
    chay(W_JS + r"""
const O={tpls:[{code:'sk',name:'Chuẩn bị <b>',grp:'MKT',steps:[{id:'s1',name:'In'},{id:'s2',name:'Đếm'}]},{code:'hk',name:'Hoàn kho',grp:'',steps:[]}],events:[{id:5,name:'Ngày hội',date:'2026-12-20'}],depts:['KHO'],prefill:{event:5},note:''};
let w=moi();w.opt=O;lswLoad(w,null);dung('điền sẵn theo đợt, chưa tính là nháp',w.lk.event===5&&w.tg.event&&!w.dirty&&lswLkHTML(w).includes('value="5" selected'));
lswTg('event');dung('bỏ sự kiện',w.lk.event===null&&w.dirty);clearTimeout(w.tm);w.tm=0;lswLoad(w,{rev:'r',at:'2026-12-24T09:00:00',ideas:{good:['x']},link:{}});dung('đã bỏ thì mở lại không tự điền',w.lk.event===null);
lswTg('procs');lswP('add','sk');lswP('add','sk');lswP('add','hk');lswP('step','s2',0);lswP('step','s1',0);lswP('step','s2',0);lswTg('work');lswP('dept','KHO');lswP('topic',' Họp ');
dung('nhiều quy trình, đúng bước',JSON.stringify(lswLkOut(w.lk))===JSON.stringify({procs:[{tpl:'sk',steps:['s1']},{tpl:'hk',steps:[]}],work:{dept:'KHO',topic:'Họp'}}));
let h=lswLkHTML(w);dung('không chèn HTML',!h.includes('Chuẩn bị <b>'));const v=lsLinks({link:lswLkView(w)});dung('xem lại có tên',v.includes('bước 1. In')&&v.includes('Hoàn kho')&&v.includes('Họp'));
w.lk.procs=[{tpl:'mat',steps:[]},{tpl:'sk',steps:['cu']}];w.lk.event=9;w.tg.event=true;h=lswLkHTML(w);dung('mục không còn thì báo, không tự đổi',h.includes('không còn dùng hoặc bạn không được xem')&&h.includes('1 bước đã chọn không còn')&&h.includes('Sự kiện đã chọn không còn')&&w.lk.procs.length===2);
lswP('gone','',1);dung('bỏ bước không còn',w.lk.procs[1].steps.length===0);w.opt=null;dung('không tải được danh sách vẫn viết được',lswHTML(w).includes('Thử lại')&&lswHTML(w).includes('Xem lại và gửi'));clearTimeout(w.tm);
dung('che tên',lsLinks({link:{procs:[{hidden:true},{hidden:true}],event:{hidden:true}}}).includes('2 quy trình bạn không được xem'));dung('chưa gắn',lsLinks({parts:{good:['a']}},1).includes('Chưa gắn')&&lsLinks({body:'cũ'},1)==='');""", tmp_path)
