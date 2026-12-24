"""Bài Học, đợt hoàn thiện MVP: số kết quả thống nhất giữa Tổng hợp, Báo cáo đợt và Của tôi; xử lý liền một mạch; các lỗi tìm thấy khi rà lại. Dữ liệu giả."""
from app import db
from conftest import login
from test_lessons_ai import L, env  # noqa: F401 — env là fixture dùng chung
from test_lessons_ba import ba, de_nghi, di, lam_ba, so, xong  # noqa: F401 — ba là fixture dùng chung
from test_lessons_form import gui
from test_lessons_review import admins
from test_lessons_triage import bai, dich, lam, rows  # noqa: F401 — bai là fixture dùng chung
from test_lessons_ui import chay, node

LY = {"note": "Chốt file in trước ba ngày"}


def kq(c, who="tpsale", **q):
    r = login(c, who).get(f"{L}/summary", params=q)
    assert r.status_code == 200, r.text
    return r.json()["res"]


def test_luu_y_va_cai_tien_dem_rieng_dong_de_nghi_khong_la_ap_dung(ba):  # noqa: F811
    a, b, c, d = ba.ids
    admins(ba.code, ["tpkho", "tpsale"])
    assert kq(ba) == {"wait": 3, "ask": 0, "ba": 1, "notes": 0, "stale": 0, "ba_applied": 0, "ba_closed": 0}
    di(ba, a, "accept", "start")
    assert xong(ba, a, False).status_code == 200
    assert (kq(ba)["ba_closed"], kq(ba)["ba_applied"], so(ba)[3]) == (1, 0, 0)                 # mới đóng: chưa tính là áp dụng ở cả hai nơi
    assert lam_ba(ba, a, "apply", **dich(ba)).status_code == 200
    assert (kq(ba)["ba_closed"], kq(ba)["ba_applied"], so(ba)[3]) == (0, 1, 1)
    for i in (b, c):
        assert lam(ba, i, "ack").status_code == 200
    assert lam(ba, b, "approve", **LY, **dich(ba)).status_code == 200
    assert lam(ba, c, "dup", into=b).status_code == 200
    k = kq(ba)
    assert (k["notes"], k["ba_applied"], k["wait"]) == (1, 1, 1) and so(ba)[3] == 2            # ý trùng không đếm thêm; 1 lưu ý + 1 cải tiến = 2 ý áp dụng
    assert lam(ba, b, "stop", reason="Không còn đúng").status_code == 200
    assert kq(ba)["notes"] == 0 and so(ba)[3] == 1                                             # đã ngừng thì hết tính, dù trạng thái ý vẫn là đã duyệt
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET active=0 WHERE code=?", (ba.code,))
    assert (kq(ba)["ba_applied"], so(ba)[3]) == (0, 0)


def test_bao_cao_dot_cung_so_voi_tong_hop(env):  # noqa: F811
    admins(env.code, ["tpkho"])
    rid = login(env, "sep").post(f"{L}/rounds", json={"title": "Đợt", "deadline": "2099-01-01", "users": ["sale1"]}).json()["id"]
    pid = gui(login(env, "sale1"), {"bad": ["In muộn", "Thiếu thùng"]}, rid).json()["id"]
    a, b = (r["id"] for r in rows(pid))
    for i, that in ((a, True), (b, False)):
        de_nghi(env, i)
        di(env, i, "accept", "start")
        assert xong(env, i, that, **(dich(env) if that else {})).status_code == 200
    r = login(env, "sep").get(f"{L}/rounds/{rid}/report").json()
    assert r["res"] == kq(env, "sep", show=rid) and (r["res"]["ba_applied"], r["res"]["ba_closed"]) == (1, 1)
    assert {x["id"]: x["real"] for x in r["items"]} == {a: True, b: False}


def test_ket_qua_theo_pham_vi_nguoi_xem(ba):  # noqa: F811
    assert kq(ba, "tpkho")["ba"] == 0                                                         # BA không quản lý bài phòng khác: không có số của bài đó
    assert login(ba, "sale1").get(f"{L}/summary").status_code == 403


def test_y_da_ghi_nhan_van_gop_duoc(bai):  # noqa: F811
    admins(bai.code, ["tpsale"])
    a, b = bai.ids[:2]
    for i in (a, b):
        assert lam(bai, i, "ack").status_code == 200
    assert lam(bai, a, "approve", **LY, **dich(bai)).status_code == 200
    assert lam(bai, b, "draft", note="Chốt sớm", **dich(bai)).status_code == 200
    n, = login(bai, "tpsale").get(f"{L}/ideas/{b}/merge").json()["items"]                     # nút Gộp hiện thì danh sách phải có lưu ý để chọn
    assert lam(bai, b, "merge", into=n["id"], into_rev=n["rev"], ver=n["ver"]).status_code == 200


def test_de_nghi_cu_khong_mo_rong_quyen_mo_lai(ba):  # noqa: F811
    """Ý do LB AI tách, đã bị quản trị quy trình bác khi còn chờ BA: dòng đề nghị cũ còn đó không cho người chỉ quản lý bài mở lại."""
    i = ba.ids[0]
    with db.cursor() as con:
        con.execute("UPDATE ls_ideas SET src=NULL, state='rejected' WHERE id=?", (i,))
    assert lam(ba, i, "reopen").status_code == 403


def test_ma_dot_sai_kieu_khong_loi_may_chu(env):  # noqa: F811
    c = login(env, "sale1")
    for rid in ({"a": 1}, [1]):
        assert gui(c, {"bad": ["x"]}, rid).status_code == 404
        assert c.put(f"{L}/draft", json={"round_id": rid, "ideas": {"bad": ["x"]}, "rev": ""}).status_code == 404


@node
def test_o_ket_qua_ghi_ro_don_vi(tmp_path):
    chay(r"""
const K={wait:5,ask:1,ba:2,notes:3,stale:0,ba_applied:1,ba_closed:4};let h=lsResT(K);dung('đơn vị riêng',h.includes('5 ý')&&h.includes('2 đề nghị')&&h.includes('3 lưu ý · 1 cải tiến')&&h.includes('4 đề nghị đã đóng, chưa áp dụng')&&h.includes('1 ý chờ người gửi bổ sung'));
dung('không có cải tiến thì không nhắc',!lsResT({...K,ba_applied:0}).includes('cải tiến'));
L().show='';L().tab='sum';L().s={rounds:[],round:null,depts:[],tpls:[],events:[],states:[],members:[],posts:[],total:0,ideas_n:0,res:K};dung('tổng hợp có kết quả',lsSumHTML().includes('3 lưu ý · 1 cải tiến'));L().sst='pending';dung('đang lọc trạng thái thì ẩn',!lsSumHTML().includes('lưu ý ·'));""", tmp_path)


@node
def test_ba_vao_la_thay_viec_va_xu_ly_lien_mach(tmp_path):
    chay(r"""
globalThis.wfReload=async()=>{await lsLoad();lsRevHTML()};const st=u=>new URLSearchParams(u.split('?')[1]).get('state');let cho=[],bd=[Y(9)],gn=[];
const P=()=>({'/wf/lessons/ideas?':u=>({items:{pending:cho,build:bd,noted:gn}[st(u)],total:1,targets:T,tpls:[],counts:[['pending',cho],['noted',gn],['stale',[]],['build',bd]].map(([key,A])=>({key,name:key,n:A.length}))}),'/wf/lessons/ideas/':{ok:true},'/wf/lessons':D()});tra=P();
L().tab='rev';await lsLoad();dung('không có ý chờ xét: mở đề nghị chờ BA',L().rst==='build'&&L().r.items[0].id===9);
L().rst='pending';await lsLoad();dung('tự chọn thì giữ',L().rst==='pending'&&!L().r.items.length);
const own={src:'form',status:'own',link:null,acts:['ack','ask','improve','dup','reject']};L().rst=undefined;L().r=null;cho=[Y(1,own),Y(2,own),Y(3,own)];await lsLoad();dung('có ý chờ xét thì ở chờ xét',!L().rst);L().sel=2;const h=lsRevHTML();dung('có nút xử lý tiếp',h.includes('lsGoOn(2)'));
gn=[Y(2,{...own,state:'noted',acts:['approve','propose']})];cho=[cho[0],cho[2]];await lsGoOn(2);dung('ở lại đúng ý vừa ghi nhận',L().rst==='noted'&&L().sel===2&&lsRevHTML().includes('Thêm lưu ý vào bước…'));
gn=[];lsDone(2);await wfReload();dung('xong thì về chờ xét, ý kế tiếp',!L().rst&&L().sel===3);""", tmp_path)


@node
def test_xac_nhan_ap_dung_giu_buoc_da_chon(tmp_path):
    chay(r"""
L().tab='rev';const p={kind:'edit',tpl:'sk',ver:1,title:'t',result:'Xong',result_to:{tpl:'sk',tpl_name:'Sự kiện',step_no:2,step_name:'Hai'}};L().r=R([Y(1,{state:'done',prop:p})],{viewable:T});
lsBa(1,'apply');dung('giữ quy trình và bước',state.wf.lsBf.tpl==='sk'&&state.wf.lsBf.step==='s2');p.result_to=null;lsBa(1,'finish');dung('chưa có thì để trống',state.wf.lsBf.step===''&&state.wf.lsBf.tpl==='sk');""", tmp_path)
