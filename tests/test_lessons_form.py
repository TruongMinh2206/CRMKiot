"""Bài Học, form đóng góp: ý theo ba nhóm, nháp an toàn theo người và đợt, chống ghi đè và gửi trùng, bài cũ vẫn đọc được. Dữ liệu giả."""
from concurrent.futures import ThreadPoolExecutor

from app import ai, backup, db, lessons, live
from conftest import login
from test_lessons import L, _round, _send, _sum, team  # noqa: F401 — team là fixture dùng chung
from test_lessons_ui import chay, node

Y3 = {"good": ["Chốt khách sớm", "Có người dự phòng"], "bad": ["In tài liệu muộn\nthiếu 20 bộ"], "fix": ["Chốt file trước 3 ngày"]}


def gui(c, ideas, rid=None, **kw):
    return c.post(L, json={"ideas": ideas, "round_id": rid, **kw})


def luu(c, ideas, rid=None, rev=""):
    r = c.put(f"{L}/draft", json={"round_id": rid, "ideas": ideas, "rev": rev})
    assert r.status_code == 200, r.text
    return r.json()


def nhap(c, rid=0):
    return c.get(f"{L}/draft", params={"round_id": rid}).json()["draft"]


def test_luu_tung_y_theo_nhom_va_thu_tu(team):  # noqa: F811
    c, rid = team, _round(team)
    login(c, "sale1")
    r = gui(c, {**Y3, "good": ["", " Chốt khách sớm ", "", "Có người dự phòng"]}, rid).json()
    p = c.get(L).json()["posts"][0]
    assert p["id"] == r["id"] and p["parts"] == Y3                                      # bỏ ô trống, giữ thứ tự và xuống dòng
    assert p["body"] == ("Điểm làm tốt cần duy trì\n1. Chốt khách sớm\n2. Có người dự phòng\n\nĐiểm chưa tốt\n1. In tài liệu muộn\nthiếu 20 bộ"
                         "\n\nĐề xuất giải pháp\n1. Chốt file trước 3 ngày")                # AI và báo cáo đọc dạng chữ như bài cũ
    s = _sum(c, "sep", show=rid).json()
    assert s["posts"][0]["parts"] == Y3 and s["round"]["sent"] == 1
    assert c.get(f"{L}/posts/{r['id']}").json()["post"]["parts"] == Y3


def test_mot_y_la_du_va_kiem_du_lieu(team):  # noqa: F811
    c = login(team, "sale1")
    assert gui(c, {"fix": ["Chỉ một ý"]}).json()["ok"]
    assert c.get(L).json()["posts"][0]["parts"] == {"fix": ["Chỉ một ý"]}
    for bad in ({}, {"good": ["", "  \n"]}, {"la": ["x"]}, {"good": "x"}, {"good": [5]}, [], {"bad": ["x"] * 21}, {"bad": ["a" * (lessons.MAX_LEN + 1)]}):
        assert gui(c, bad).status_code == 400, bad
    assert db.one("SELECT COUNT(*) n FROM ls_posts")["n"] == 1


def test_bai_cu_van_doc_duoc(team):  # noqa: F811
    _send(team, "sale1", "Bài kiểu cũ")
    p = team.get(L).json()["posts"][0]
    assert (p["body"], p["parts"]) == ("Bài kiểu cũ", None)
    with db.cursor() as con:
        con.execute("UPDATE ls_posts SET parts='{hỏng'")
    assert team.get(L).json()["posts"][0]["parts"] is None                               # dữ liệu hỏng: đọc theo chữ thường, không lỗi trang


def test_nhap_rieng_tung_nguoi_tung_dot(team):  # noqa: F811
    c, rid = team, _round(team)
    login(c, "sale1")
    a, b = luu(c, {"good": ["của đợt", ""]}, rid), luu(c, {"bad": ["ngoài đợt"]})
    assert nhap(c, rid)["ideas"] == {"good": ["của đợt", ""], "bad": [], "fix": []} and nhap(c, rid)["rev"] == a["rev"]
    assert nhap(c)["ideas"]["bad"] == ["ngoài đợt"] and nhap(c)["rev"] == b["rev"]
    assert {d["round_id"] for d in c.get(L).json()["drafts"]} == {rid, None}
    assert "của đợt" not in _sum(c, "sep", show=rid).text and "của đợt" not in c.get(L).text      # người quản lý không thấy nháp
    login(c, "sale2")
    assert nhap(c, rid) is None and c.get(L).json()["drafts"] == []
    own = login(c, "sep").post(f"{L}/rounds", json={"title": "Kho", "deadline": "2026-12-20", "depts": ["KHO"]}).json()["id"]
    login(c, "sale1")
    assert c.get(f"{L}/draft", params={"round_id": own}).status_code == 403
    assert c.put(f"{L}/draft", json={"round_id": own, "ideas": Y3, "rev": ""}).status_code == 403
    assert luu(c, {"good": [" "]}, None, b["rev"])["rev"] == "" and nhap(c) is None         # xoá hết chữ là bỏ nháp


def test_nhap_khong_ghi_de_ban_moi_hon(team):  # noqa: F811
    c = login(team, "sale1")
    a = luu(c, {"good": ["bản 1"]})
    b = luu(c, {"good": ["bản 2"]}, rev=a["rev"])
    r = luu(c, {"good": ["thẻ cũ"]}, rev=a["rev"])
    assert r["conflict"] and r["draft"]["ideas"]["good"] == ["bản 2"] and r["draft"]["rev"] == b["rev"]
    assert luu(c, {"good": ["thẻ mới mở"]})["conflict"] and nhap(c)["ideas"]["good"] == ["bản 2"]
    r = gui(c, {"good": ["thẻ cũ"]}, draft={"round_id": None, "rev": a["rev"]}).json()         # gửi từ thẻ cũ cũng không được
    assert r["conflict"] and db.one("SELECT COUNT(*) n FROM ls_posts")["n"] == 0 and nhap(c)["rev"] == b["rev"]
    with ThreadPoolExecutor(8) as ex:
        rs = list(ex.map(lambda i: luu(c, {"good": [f"cùng lúc {i}"]}, rev=b["rev"]), range(8)))
    assert sum(bool(r.get("ok")) for r in rs) == 1


def test_gui_xong_het_nhap_va_khong_gui_trung(team):  # noqa: F811
    c, rid = team, _round(team)
    login(c, "sale1")
    a, khac = luu(c, Y3, rid), luu(c, {"good": ["nháp khác"]})
    d = {"round_id": rid, "rev": a["rev"]}
    with ThreadPoolExecutor(6) as ex:
        rs = list(ex.map(lambda _: gui(c, Y3, rid, draft=d).json(), range(6)))
    assert len({r["id"] for r in rs}) == 1 and sum(not r["dup"] for r in rs) == 1
    assert nhap(c, rid) is None and nhap(c)["rev"] == khac["rev"]
    r = gui(c, {"good": ["sửa ở thẻ còn mở"]}, rid, draft=d).json()                            # thẻ kia đã gửi: không tự thành bài thứ hai
    assert r["conflict"] and r["draft"] is None and db.one("SELECT COUNT(*) n FROM ls_posts")["n"] == 1
    assert luu(c, {"good": ["thẻ cũ"]}, rid, a["rev"])["conflict"]                             # nháp đã gửi không tự sống lại


def test_dot_dong_van_giu_nhap_gui_ngoai_dot(team):  # noqa: F811
    c, rid = team, _round(team)
    a = luu(login(c, "sale1"), Y3, rid)
    login(c, "sep").post(f"{L}/rounds/{rid}", json={"closed": True})
    login(c, "sale1")
    d = {"round_id": rid, "rev": luu(c, {**Y3, "fix": ["thêm"]}, rid, a["rev"])["rev"]}
    assert gui(c, Y3, rid, draft=d).status_code == 400 and nhap(c, rid)["rev"] == d["rev"]
    assert gui(c, Y3, None, draft=d).json()["ok"] and nhap(c, rid) is None
    assert c.get(L).json()["posts"][0]["round_id"] is None


def test_tu_luu_khong_lam_phien_nguoi_khac_va_duoc_sao_luu(team):  # noqa: F811
    c = login(team, "sale1")
    n = live._seq[0]
    luu(c, Y3)
    assert live._seq[0] == n                                                                # không báo "có thay đổi" cho mọi máy đang mở
    assert "ls_drafts" in backup.TABLES and "ls_drafts" in ai.DENY_TABLES
    c.cookies.clear()
    assert c.put(f"{L}/draft", json={"ideas": Y3, "rev": ""}).status_code == 401


# ---------------------------------------------------------------------------
# Giao diện (Node)
# ---------------------------------------------------------------------------
W_JS = r"""
state.user={username:'a',display_name:'An',dept:'SALE'};L().d=D();globalThis.innerWidth=1400;
const V=(o={})=>({good:['','',''],bad:['','',''],fix:['','',''],...o}),moi=(o={})=>state.wf.lsw={u:'a',rid:0,k:'r0',r:null,rev:'',at:'',seq:0,view:'edit',note:'',er:'',d:V(o),lk:lswLk(null),tg:{},opt:{tpls:[],events:[],depts:[],prefill:null,note:''}};
const nghi=ms=>new Promise(r=>setTimeout(r,ms)),kq=(r)=>({rev:r,at:'2026-12-24T10:32:00',ok:true});
"""


@node
def test_form_ba_nhom_va_bai_cu(tmp_path):
    chay(W_JS + r"""
const w=moi({good:['Giữ <b>','','Ba']});let h=lswHTML(w);
dung('ba nhóm, đủ các ô đang có',h.split('<textarea').length===10&&['Điểm làm tốt cần duy trì','Điểm chưa tốt','Đề xuất giải pháp'].every(t=>h.includes(t)));
dung('hai nút',h.includes('Lưu nháp')&&h.includes('Xem lại và gửi'));dung('đếm ý',lswCnt('good')==='2 ý'&&lswCnt('bad')==='');dung('không chèn HTML',!h.includes('Giữ <b>'));
w.view='review';h=lswHTML(w);dung('xem lại chỉ có ý đã viết',h.split('<li>').length===3&&!h.includes('Điểm chưa tốt')&&h.includes('Gửi bài (2 ý)')&&!h.includes('<textarea'));
dung('bài cũ nguyên văn',lsParts({body:'dòng <i>'}).includes('dòng &lt;i&gt;')&&lsSnip({body:'cũ'})==='cũ');dung('tóm tắt theo nhóm',lsSnip({parts:{bad:['a','b'],fix:['c']}})==='<b>Chưa tốt:</b> a; b · <b>Đề xuất:</b> c');""", tmp_path)


@node
def test_tu_luu_loi_va_xung_dot(tmp_path):
    chay(W_JS + r"""
let w=moi({good:['x']});tra={'/wf/lessons/draft':()=>{throw new TypeError('net')}};w.dirty=true;w.seq=1;lswKeep(w);await lswSave(w);
dung('lỗi lưu: báo rõ, giữ chữ',w.er.includes('mất kết nối')&&w.dirty&&lsLocal('r0').ideas.good[0]==='x');clearTimeout(w.tm);w.tm=0;
tra={'/wf/lessons/draft':()=>kq('r1')};await lswSave(w);dung('lưu lại được',!w.dirty&&w.rev==='r1'&&w.er===''&&!lsLocal('r0')&&L().d.drafts[0].rev==='r1');
tra={'/wf/lessons/draft':async()=>{await nghi(30);return kq('r2')}};w.d.good[0]='y';lswTouch(w);const p=lswSave(w);await nghi(5);w.d.good[0]='yz';lswTouch(w);await p;
dung('gõ tiếp lúc đang lưu thì còn lưu nữa',w.dirty&&w.rev==='r2'&&lsLocal('r0').ideas.good[0]==='yz'&&lsLocal('r0').rev==='r2');clearTimeout(w.tm);w.tm=0;
const khac={rev:'r9',at:'2026-12-24T11:00:00',round_id:null,ideas:V({good:['máy khác']})};tra={'/wf/lessons/draft':()=>({ok:false,conflict:true,draft:khac})};await lswSave(w);
dung('xung đột: không ghi đè, giữ cả hai',w.cf&&w.d.good[0]==='yz'&&lswHTML(w).includes('máy khác')&&lsLocal('r0'));const n=goi.length;await lswSave(w);dung('đang xung đột thì ngừng lưu',goi.length===n);
lswPick(1);dung('giữ bản đang mở',w.rev==='r9'&&!w.cf&&w.dirty);clearTimeout(w.tm);w.tm=0;w.cf={draft:khac};lswPick(0);dung('mở bản kia',w.d.good[0]==='máy khác'&&!w.dirty&&!lsLocal('r0'));
w.dirty=true;state.user={username:'b'};const m=goi.length;await lswSave(w);dung('người khác đăng nhập thì không lưu',goi.length===m);clearTimeout(w.tm);""", tmp_path)


@node
def test_phuc_hoi_nhap(tmp_path):
    chay(W_JS + r"""
const sv={rev:'r1',at:'2026-12-24T09:00:00',round_id:null,ideas:{good:['trên máy chủ'],bad:[],fix:[]}};let w=moi();
lswLoad(w,null);dung('mới: một ô mỗi nhóm',w.d.good.length===1&&w.d.fix.length===1&&!w.dirty);lswLoad(w,sv);dung('mở nháp',w.d.good[0]==='trên máy chủ'&&w.rev==='r1'&&w.d.bad.length===1);
lsDrSet('r0',JSON.stringify({rev:'r1',ideas:V({good:['chưa kịp lưu']})}));lswLoad(w,sv);dung('phần chưa kịp lưu được mở lại',w.d.good[0]==='chưa kịp lưu'&&w.dirty&&!w.cf);
lsDrSet('r0',JSON.stringify({rev:'r0',ideas:V({good:['bản cũ hơn']})}));lswLoad(w,sv);dung('máy chủ mới hơn thì hỏi',!!w.cf);
lsDrSet('r0','chữ kiểu cũ');lswLoad(w,null);dung('nháp bản CRM trước không mất',w.d.bad[0]==='chữ kiểu cũ'&&w.dirty&&!w.cf);""", tmp_path)


@node
def test_gui_mot_lan_va_loi_gui_giu_chu(tmp_path):
    chay(W_JS + r"""
let w=moi({fix:['ý']}),n=0;w.dirty=true;lswKeep(w);tra={'/wf/lessons':()=>{throw new Error('Đợt này đã đóng')}};await lswSend();dung('gửi lỗi vẫn giữ chữ',w.bad.includes('Đợt này đã đóng')&&!!lsLocal('r0')&&!w.off);clearTimeout(w.tm);w.tm=0;
tra={'/wf/lessons/todo':{items:[]},'/wf/lessons':async()=>{n++;await nghi(20);return {ok:true,id:1,dup:false,posts:[],can:{}}}};globalThis.wfReload=async()=>{};
await Promise.all([lswSend(),lswSend()]);dung('bấm hai lần gửi một lần',goi.filter(u=>u==='/wf/lessons').length-1<=2&&n<=2&&w.off===1&&!lsLocal('r0'));
w.dirty=true;const m=goi.length;await lswSave(w);dung('gửi xong không lưu nháp lại',goi.length===m);""", tmp_path)


def test_nhan_bai_hoc():
    from test_wf_kanban import SRC
    assert "['lessons','Bài Học','pencil']" in SRC and "?['Bài Học',lsHTML()]" in SRC
    assert SRC.lower().count("kinh nghiệm") == 3 and "Bài học rút kinh nghiệm" in SRC           # chỉ còn ở trang Sự kiện, là phần khác
