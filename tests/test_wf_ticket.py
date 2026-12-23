"""Sprint 5.3: ngăn chi tiết phiếu. Việc chính theo trạng thái, điều kiện còn thiếu, chặn dữ liệu cũ / bấm đôi, CSS cô lập. Lấy đúng hàm trong index.html, chạy bằng Node với phiếu giả."""
import re
import shutil

import pytest
from test_wf_kanban import SRC, khoi, node_chay

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")


def chay(js, tmp_path):
    ham = [khoi("const wfSteps=", "// Vừa chuyển bước"), khoi("const wfAppr=", "function wfNext(t)"), khoi("function wfVerb(", "function wfNextSave"),
           khoi("const wfTkAt=", "function wfTkMount"), khoi("function wfTkNeed(", "function wfTkBtn(")]
    moi = """globalThis.confirm=m=>{R.hoi=(R.hoi||0)+1;return dongY};let dongY=true;const R={},el={};let mo=false,modal=false;
globalThis.$=s=>s==='#wfT'?(mo?el:null):s==='#modal.open'?(modal?el:null):null;globalThis.document={activeElement:null,querySelectorAll:()=>[]};
const wfTkMount=()=>{mo=true},ve=[],wfTkDraw=()=>ve.push(state.wf.tk.t?state.wf.tk.t.id:state.wf.tk.err||'tai'),wfTipOff=()=>{},wfTipOn=()=>{},closeModal=()=>{modal=false},wfReload=async()=>{},toast=()=>{};
const wfTkClose=()=>{mo=false;state.wf.tk=null};
let tra={};const goi=[],api=(p,o)=>{goi.push(p);const f=tra[p];return f?f():Promise.resolve({})},cho=ms=>new Promise(r=>setTimeout(r,ms));
const S=[{name:'Nhập',mode:'do'},{name:'Duyệt nợ',mode:'approve'},{name:'Phân công',mode:'do',pick:true},{name:'Đóng hàng',mode:'do',check:'Đủ hàng',files:{label:'Ảnh',min:2},who:{type:'pick'}},{name:'Kiểm',mode:'review'}];
const P=o=>({id:1,code:'P-1',status:'open',step:0,act:true,steps:S,pool:[],missing:[],photos:[],files_need:0,can_upload:true,log:[],created_by:'x',rev:1,...o});
const state={user:{username:'a'},wf:{meta:{me:'a'},tkDr:{},tkKeep:{},retry:{}}},W=state.wf,k=(o,raw)=>{const m=wfTkMain(P(o),'a',raw);return m.k+(m.l?':'+m.l:'')};
"""
    return node_chay(moi + "\n".join(ham) + "\n(async()=>{" + js + "\nconsole.log(JSON.stringify(R))})()", tmp_path)


def test_mot_viec_chinh_theo_trang_thai(tmp_path):
    r = chay("""const p=[{username:'a'}];R.lam=k({assignee:'a'});R.nhan=k({pool:p});R.sauNhan=k({pool:p},1);R.duyetChuaNhan=k({step:1,pool:p});R.phancong=k({step:2,assignee:'a'});
R.thieuAnh=k({step:3,assignee:'a',files_need:1});R.duAnh=k({step:3,assignee:'a'});R.guiDuyet=k({step:4,assignee:'a'});R.choDuyet=k({step:4,waiting:true});
R.thieuO=k({assignee:'a',missing:['SĐT']});R.thieuOTao=k({assignee:'a',missing:['SĐT'],created_by:'a'});R.tamDung=k({hold:'HD1',pool:p});R.nguoiKhac=k({act:false,assignee:'b'});
R.dong=k({status:'done',act:false});R.dongQt=k({status:'failed',act:false,manage:true})""", tmp_path)
    assert r["lam"] == "next:Xong bước này" and r["nhan"] == "claim:Nhận việc" and r["sauNhan"] == "next:Xong bước này"
    assert r["duyetChuaNhan"] == "next:Duyệt"                        # bước duyệt không bắt nhận việc trước
    assert r["phancong"].startswith("next") and r["thieuAnh"].startswith("up") and r["duAnh"] == "next:Đủ hàng"
    assert r["guiDuyet"] == "next:Gửi duyệt" and r["choDuyet"] == "next:Duyệt"
    assert r["thieuO"].startswith("stop") and r["thieuOTao"].startswith("fix")
    assert r["tamDung"] == "" and r["nguoiKhac"] == "" and r["dong"] == "" and r["dongQt"] == "reopen:Mở lại phiếu"


def test_dieu_kien_con_thieu_theo_may_chu(tmp_path):
    r = chay("""const n=o=>wfTkNeed(P(o)).map(c=>[c.ok,c.x]);R.a=n({step:3,files_need:1,missing:['SĐT'],photos:[{step:3,n:1,min:2}]});R.b=n({step:3,photos:[{step:3,n:2,min:2}]});
R.gui=n({step:4,waiting:true});R.dong=n({status:'done',step:4})""", tmp_path)
    assert r["a"] == [[0, "Chưa nhập: SĐT"], [0, "Ảnh: 1/2 file"], [None, "Xác nhận khi chuyển bước: Đủ hàng"]]
    assert r["b"][0] == [1, "Ảnh: 2/2 file"] and r["gui"] == [] and r["dong"] == []


def test_chuyen_nhanh_va_lam_moi_khong_hien_nham(tmp_path):
    r = chay("""const t=(id,ms)=>()=>cho(ms).then(()=>P({id}));tra={'/wf/tickets/1':t(1,40),'/wf/tickets/2':t(2,5)};
const a=wfOpen(1),b=wfOpen(2);await Promise.all([a,b]);R.xem=W.tk.t.id;R.cur=W.cur.id;R.ve=[...ve];
await wfOpen(1,true);R.lamMoiPhieuKhac=W.tk.id;                                         // làm mới phiếu không còn hiện: bỏ qua
modal=true;tra['/wf/tickets/2']=()=>Promise.resolve(P({id:2,rev:9}));await wfOpen(2,true);R.rev=[W.cur.rev,W.tk.t.rev];modal=false;   // form con đang mở giữ phiên bản lúc mở form
tra['/wf/tickets/2']=()=>Promise.reject(new Error('Bạn không có quyền xem phiếu này'));await wfOpen(2,true);R.mat=[W.tk.t,W.tk.err];
W.tkDr[2]={cmt:'viết dở'};dongY=false;await wfOpen(1);R.giu=W.tk.id;dongY=true;await wfOpen(1);R.sang=[W.tk.id,2 in W.tkDr,R.hoi]""", tmp_path)
    assert r["xem"] == 2 and r["cur"] == 2 and 1 not in r["ve"] and r["lamMoiPhieuKhac"] == 2
    assert r["rev"] == [1, 9]
    assert r["mat"] == [None, "Bạn không có quyền xem phiếu này"]
    assert r["giu"] == 2 and r["sang"] == [1, False, 2]


def test_bam_doi_va_xung_dot(tmp_path):
    r = chay("""tra={'/wf/tickets/1/move':()=>cho(20).then(()=>({})),'/wf/tickets/1':()=>Promise.resolve(P({rev:7}))};W.tkN=0;await wfOpen(1);goi.length=0;
R.kq=await Promise.all([wfPost(1,'move',{}),wfPost(1,'move',{})]);R.goi=goi.filter(x=>/move/.test(x)).length;R.dong=!mo;
await wfOpen(1);tra['/wf/tickets/1/due']=()=>Promise.reject(new Error('Phiếu vừa được người khác cập nhật — tải lại'));modal=true;document.querySelectorAll=()=>[{type:'textarea',value:'lý do dài',defaultValue:''}];
R.xd=await wfPost(1,'due',{},true);await cho(5);R.giu=W.tkKeep[1];R.bao=W.tk.msg;R.modal=modal;
tra['/wf/tickets/1/due']=()=>Promise.reject(new Error('Hạn không hợp lệ'));modal=true;R.loi=await wfPost(1,'due',{},true);R.conForm=modal""", tmp_path)
    assert r["kq"] == [True, False] and r["goi"] == 1 and r["dong"]
    assert r["xd"] is False and r["giu"] == "lý do dài" and r["bao"] == "clash" and not r["modal"]
    assert r["loi"] is False and r["conForm"]                        # lỗi khác: form và chữ đã nhập còn nguyên


def test_css_chi_trong_ngan_phieu():
    css = khoi("/* Ngăn chi tiết phiếu 5.3", ".wfbulk{display:flex")
    css = re.sub(r"/\*.*?\*/|@keyframes \w+\{.*?\}\}|@media[^{]*\{", "", css, flags=re.S)
    for sel in re.findall(r"([^{}]+)\{[^{}]*\}", css):
        assert all("#wfT" in x for x in sel.split(",")), sel


def test_khong_doi_cua_so_chung():
    """Ngăn phiếu có gốc riêng; cửa sổ chung giữ nguyên hàm mở / đóng và không còn chứa chi tiết phiếu."""
    assert "function closeModal(){$('#modal').classList.remove('open');$('#modalBody').style.width='';" in SRC
    assert "#modalBody .wffg" not in SRC and "$('#root').appendChild(el)" in SRC
