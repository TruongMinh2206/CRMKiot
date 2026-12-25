"""Sprint 5.4: giao diện Bài Học. Chạy đúng các hàm ls… lấy từ index.html bằng Node, dữ liệu giả, không gọi mạng."""
import re
import shutil

import pytest
from test_wf_kanban import SRC, khoi, node_chay

node = pytest.mark.skipif(not shutil.which("node"), reason="cần Node")

DAU = r"""
const kho={};globalThis.sessionStorage={getItem:k=>kho[k]??null,setItem:(k,v)=>kho[k]=v};globalThis.addEventListener=()=>{};globalThis.document={activeElement:null,body:{},querySelector:()=>null};
let innerHeight=850,scrollY=0,ve=0;const $=()=>null,ic=()=>'',dmy=d=>d.slice(0,10).split('-').reverse().join('/'),wfTime=d=>d,WF_DEPT={SALE:'Kinh doanh',KHO:'Kho'},wfTb=(l,r)=>`<div class="wftb">${l}${r}</div>`,wfPush=()=>{},wfDraw=()=>{ve++};
const wfFull=()=>true,toast=()=>{},evModal=()=>{},closeModal=()=>{},location={hash:''},history={};
let tra={};const goi=[];async function api(u,o){goi.push(u);const k=Object.keys(tra).find(k=>u.startsWith(k));if(!k)throw new Error('404 '+u);const v=typeof tra[k]==='function'?await tra[k](u):tra[k];return JSON.parse(JSON.stringify(v))}
const state={page:'workflow',user:{username:'a'},wf:{view:'lessons',ls:{tab:'mine',show:null,dept:''}}};
const D=(can={})=>({rounds:[],posts:[],track:true,can:{summary:true,queue:can.summary!==false,review:0,create:true,...can}});
const T=[{code:'sk',name:'Sự kiện',ver:1,steps:[{id:'s1',name:'Một',guide:'HD1'},{id:'s2',name:'Hai',guide:'HD2'}]}];
const Y=(id,o)=>({id,no:1,quote:'câu gốc '+id,issue:'Vấn đề '+id,reason:'vì trùng chữ',note:'Lưu ý '+id,new_name:'',state:'pending',status:'linked',why:[],link:{tpl:'sk',tpl_name:'Sự kiện',step_id:'s2',step_no:2,step_name:'Hai'},
  post_id:id,post_name:'Người '+id,rev:0,can_edit:true,can_close:true,can_merge:false,draft:null,applied:null,history:[],mock:true,...o});
const R=(items,o={})=>({items,total:items.length,targets:T,tpls:[],readonly:false,counts:['pending','stale','build'].map(k=>({key:k,name:k,n:k==='pending'?items.length:0})),...o});
const L=()=>state.wf.ls,het=[];const dung=(n,v)=>het.push([n,!!v]);
"""


def chay(js, tmp_path):
    ham = [khoi("const esc=", "// "), khoi("const evNoAcc=", "function "), khoi("const lsUrl=", "// ---- Cài đặt quy trình (quản lý quy trình)")]
    kq = node_chay(DAU + "\n".join(ham) + "\n" + js + "\nconsole.log(JSON.stringify(het))", tmp_path)
    assert kq and [n for n, v in kq if not v] == []


@node
def test_cua_toi_can_gui_truoc_mot_dong_moi_dot(tmp_path):
    chay(r"""
const d=D();d.rounds=[{id:1,title:'Xa',deadline:'2099-02-01'},{id:2,title:'Gần',deadline:'2099-01-01'},{id:3,title:'Xong',deadline:'2099-01-01',sent:2},{id:4,title:'Đóng',deadline:'2020-01-01',closed:'x'}];
d.posts=[{id:9,round_id:3,round_title:'Xong',kind:'lesson',at:'2026-12-22T10:00',body:'hai'},{id:8,round_id:3,round_title:'Xong',kind:'lesson',at:'2026-12-21T10:00',body:'một <b>'},{id:7,kind:'lesson',at:'2026-12-20T10:00',body:'tự do'}];
L().d=d;L().my={9:{status:'done',ideas:[{no:1,status:'applied',label:'Đã áp dụng'},{no:2,status:'build',label:'Chờ xây dựng'}]},8:{status:'sent',ideas:[]},7:{status:'done',ideas:[{no:1,status:'rejected',label:'Chưa áp dụng'}]}};
lsDrSet('r1','đang viết');const h=lsMineHTML();
dung('gần hạn trước',h.indexOf('Gần')<h.indexOf('Xa'));dung('cần gửi trước đã gửi',h.indexOf('Cần gửi (2)')<h.indexOf('Đã gửi (3 bài)'));dung('đợt đóng không nhắc',!h.includes('Đóng'));
dung('nháp chưa gửi',h.includes('Có nháp, chưa gửi')&&h.includes('Viết tiếp'));dung('một đợt một dòng',h.split('lsMine(3)').length===2&&h.includes('Xem 2 bài'));
dung('kết quả gộp theo trạng thái',h.includes('Đã áp dụng: 1 ý')&&h.includes('1 bài đang chờ'));dung('một bài ghi từng ý',h.includes('Ý 1: Chưa áp dụng'));dung('không chèn HTML',!h.includes('một <b>'));
dung('gửi thêm khi đợt còn mở',h.includes('lsWrite(3)'));""", tmp_path)


@node
def test_nhap_tach_theo_tai_khoan_va_dot(tmp_path):
    chay(r"""
lsDrSet('r1','của a');lsDrSet('r2','đợt hai');dung('theo đợt',lsDrafts().r1==='của a'&&lsDrafts().r2==='đợt hai');
state.user={username:'b'};dung('người khác không thấy',Object.keys(lsDrafts()).length===0);lsDrSet('r1','của b');
state.user={username:'a'};state.wf.lsDr=null;dung('tải lại vẫn đúng người',lsDrafts().r1==='của a');lsDrSet('r1','   ');dung('xoá trắng là bỏ nháp',!('r1' in lsDrafts())&&lsDrafts().r2==='đợt hai');""", tmp_path)


@node
def test_mac_dinh_dot_dang_chay_va_ket_qua_muon_khong_de(tmp_path):
    chay(r"""
const S=u=>{const s=new URLSearchParams(u.split('?')[1]).get('show');return {rounds:[{id:5,title:'Mới',closed:null},{id:4,title:'Cũ',closed:'x'}],round:s?{id:+s}:null,posts:[],members:[],depts:[]}};
tra={'/wf/lessons/summary':S,'/wf/lessons/library':()=>new Promise(r=>setTimeout(()=>r({items:[1]}),80)),'/wf/lessons':D()};
L().tab='sum';await lsLoad();dung('mở bài cần xét của mọi đợt',L().s.round===null&&goi.some(u=>u.includes('xet=todo')));await lsSet('show','5');dung('tự chọn đợt thì giữ',L().show==='5'&&L().s.round.id===5);
const a=lsSet('tab','lib'),b=lsSet('tab','sum');await b;await a;dung('bấm nhanh giữ mục cuối',L().tab==='sum'&&lsSlot(L()).rounds.length===2);
tra={'/wf/lessons/library':()=>{throw new Error('mất mạng')},'/wf/lessons':D()};L().lib=null;await lsSet('tab','lib');dung('lỗi lần đầu: báo tại chỗ',L().er==='mất mạng'&&lsHTML().includes('Thử lại'));
L().lib={items:[]};let n=0;await lsLoad().catch(()=>n++);dung('đã có dữ liệu thì giữ dữ liệu cũ',n===1&&L().er==='');
tra={'/wf/lessons/summary':S,'/wf/lessons':D({summary:false})};L().tab='rev';await lsLoad();dung('không có quyền thì về Của tôi',L().tab==='mine'&&!goi.some(u=>u.includes('/ideas')));""", tmp_path)


@node
def test_cho_xet_chon_y_giu_phan_sua(tmp_path):
    chay(r"""
L().tab='rev';L().d=D({review:3});L().r=R([Y(1),Y(2),Y(3,{status:'new',link:null,new_name:'Chăm sóc khách'})]);let h=lsRevHTML();
dung('mở sẵn ý đầu',L().sel===1&&h.includes('id="lsI1"')&&!h.includes('id="lsI2"')&&h.includes('id="lsR3"'));dung('nhãn mô phỏng',h.includes('Gợi ý của LB AI (mô phỏng)'));
Object.assign(lsFm(L().r.items[0]),{note:'Đã sửa',open:true});dung('dòng báo đang sửa',lsRow(L().r.items[0]).includes('Đang sửa, chưa lưu'));L().sel=2;lsRevHTML();L().sel=1;dung('đổi ý không mất sửa',lsRevHTML().includes('Đã sửa'));
L().sel=0;h=lsRevHTML();dung('đã đóng thì để đóng',!h.includes('lsai')&&L().sel===0);
L().sel=2;lsRevHTML();L().r=R([Y(1),Y(3)]);lsRevHTML();dung('xử lý xong sang ý kế',L().sel===3);L().r=R([Y(1)]);lsRevHTML();dung('ý cuối thì lùi lại',L().sel===1);
const mo=x=>{lsFm(x).open=true;return lsIdea(x)};dung('chưa mở thì không bày ô chọn bước',!lsIdea(Y(7)).includes('data-k="step"'));const p=mo(Y(3,{status:'new',link:null}));dung('chưa có quy trình: việc chính là chờ xây dựng',/primary" onclick="lsUp\(3,'mode','build'\)/.test(p)&&!/primary" onclick="evRun/.test(p));
dung('thứ tự: vấn đề, bước, lưu ý, nguồn',(x=>x.indexOf('Vấn đề 1')<x.indexOf('data-k="step"')&&x.indexOf('data-k="step"')<x.indexOf('data-k="note"')&&x.indexOf('data-k="note"')<x.indexOf('câu gốc 1'))(mo(Y(1))));
L().r=R([]);dung('rỗng',lsRevHTML().includes('Không có đề nghị nào đang chờ'));""", tmp_path)


@node
def test_chi_xem_khong_co_thao_tac_ghi(tmp_path):
    chay(r"""
L().tab='rev';L().d=D({review:null});const A=[Y(1),Y(2,{state:'approved',applied:{note:'n',active:true,target:{tpl_name:'Sự kiện',step_no:2,step_name:'Hai',stale:''}}}),Y(3,{state:'build',reason_out:'x'}),Y(4,{state:'rejected',reason_out:'x'})].map(x=>({...x,can_edit:false,can_close:false,why_ro:'Chỉ xem: bạn chưa là người quản trị'}));
L().r=R(A,{readonly:true,targets:[]});for(const x of A){const h=lsIdea(x);dung('ý '+x.id,!/<textarea|<select|lsPre|lsAct|lsMerge|lsUp/.test(h)&&h.includes('câu gốc'))}""", tmp_path)


@node
def test_kho_va_bao_cao(tmp_path):
    chay(r"""
L().tab='lib';L().d=D({summary:false});const n=(i,o)=>({note:'Đếm hàng '+i,tpl:'sk',tpl_name:'Sự kiện',step_id:'s'+i,step_no:i,step_name:'Bước '+i,at:'2026-12-22',...o});L().lib={items:[n(1),n(2,{post_id:5}),n(3,{note:'<img> '+'dài '.repeat(100)})]};
dung('đếm và đường dẫn bước',lsLibList().includes('3 bài học')&&lsLibList().includes('Bước 2.'));dung('nguồn chỉ khi máy chủ cho',lsLibList().split('Xem bài gốc').length===2);dung('không chèn HTML',!lsLibList().includes('<img>'));
L().lq='dem hang 2';dung('tìm không dấu',lsLibList().includes('1/3 bài học'));L().lq='zzz';dung('tìm rỗng',lsLibList().includes('Xoá tìm và lọc'));L().lib={items:[]};dung('kho rỗng',lsLibList().includes('Chưa có bài học'));
const m=(u,p)=>({username:u,name:'Người '+u,dept:'SALE',posts:p,sent_at:p?'x':null});L().show='1';L().s={rounds:[{id:1,title:'Đ'}],round:{id:1,title:'Đ',deadline:'2099-01-01',sent:1,total:2},depts:['SALE'],members:[m('a',3),m('b',0)],total:3,posts:[]};
const h=lsSumHTML();dung('đếm người, không đếm lượt',h.includes('<b>1/2</b> người đã gửi')&&h.includes('Chưa gửi (1)')&&h.includes('3 bài'));dung('chưa gửi đứng trước',h.indexOf('Người b')<h.indexOf('Người a'));""", tmp_path)


def test_css_chi_trong_duc_rut():
    css = khoi("/* Bài Học 5.4", ".wfnf{")
    css = re.sub(r"/\*.*?\*/", "", css)
    chon = [s.strip() for s in re.findall(r"([^{}]+)\{(?!\s*#)[^{}]*\}", re.sub(r"@media[^{]*\{", "", css))]
    assert len(chon) > 30
    assert [s for c in chon for s in c.lstrip("}").split(",") if not s.strip().startswith("#lsX")] == []


def test_khong_con_ten_cu():
    for ten in ("lsMini(", "lsTgl(", "lsGrp(", "L.rtab"):
        assert ten not in SRC
