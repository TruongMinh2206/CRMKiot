"""Sprint 5.5: trang Báo cáo của Quy trình. Chạy đúng các hàm wfDx… / wfRep… lấy từ index.html bằng Node, dữ liệu giả, không gọi mạng."""
import re
import shutil

import pytest
from test_wf_kanban import SRC, khoi, node_chay

node = pytest.mark.skipif(not shutil.which("node"), reason="cần Node")
DAU = r"""
let ve=0,el={};globalThis.document={activeElement:null,body:{},querySelectorAll:()=>[]};const $=k=>el[k]||null,dmy=d=>d.slice(0,10).split('-').reverse().join('/'),lsHan=dmy,wfDraw=()=>{ve++},wfHours=h=>h+' giờ',wfLate=m=>m<60?m+' phút':(m/60|0)+' giờ';
const bao=[],toast=t=>bao.push(t),wfResetF=d=>{state.wf.due=d},wfGo=(...a)=>a,workflow=async()=>{};
let hang=[];const goi=[];function api(u){goi.push(u);return new Promise((ok,loi)=>hang.push({u,ok,loi}))}
const tick=()=>new Promise(r=>setTimeout(r,0));
const Q=(code,open,over,o={})=>({code,name:'QT '+code,open,over,mine:0,all:true,steps:[],...(open?{jam:{step:0,name:'Bước đầu',open,over}}:{}),...o});
const state={page:'workflow',user:{username:'sep'},wf:{view:'dash',mode:'board',repDays:30,tpl:'a',dxAt:Date.now(),meta:{nav:{ops:true,rounds:false},templates:[]}}};
const B=(o={})=>({tpl:{code:'a',name:'A'},days:30,totals:{open:0,over:0,created:0,done:0,failed:0,avg_done:null,...o.totals},steps:o.steps||[],people:o.people||[],fails:o.fails||[]});
const chu=h=>h.replace(/<[^>]*>/g,' ').replace(/\s+/g,' ');const het=[];const dung=(n,v)=>het.push([n,!!v]);
"""


def chay(js, tmp_path):
    ham = [khoi("const esc=", "// "), khoi("// ---- Báo cáo quy trình (5.5)", "// ---- Thêm / ẩn / xoá quy trình"), khoi("// Một lần gọi /wf/report", "// Kéo thả: chỉ gợi ý")]
    kq = node_chay(DAU + "\n".join(ham) + "\n" + js + "\nconsole.log(JSON.stringify(het))", tmp_path)
    assert kq and [n for n, v in kq if not v] == []


@node
def test_tong_quan_dem_dung_va_chi_quy_trinh_duoc_theo_doi(tmp_path):
    chay(r"""
const M=state.wf.meta;M.templates=[Q('a',3,1),Q('b',9,4),Q('c',1,1),Q('d',2,0),Q('e',0,0),Q('kin',50,50,{all:false,name:'QT kín'})];const h=wfDashHTML(),t=chu(h);
dung('4 quy trình có phiếu',t.includes('Quy trình có phiếu mở 4 trong 5'));dung('15 phiếu, không tính ngoài quyền',t.includes('Phiếu đang xử lý 15'));dung('6 trễ',t.includes('Phiếu quá hạn 6 40%'));dung('3 quy trình trễ',t.includes('Quy trình có phiếu trễ 3 trong 4'));
dung('không lộ quy trình ngoài phạm vi',!h.includes('QT kín'));dung('trễ nhiều trước, cùng số trễ thì tỷ lệ cao trước',['QT b','QT c','QT a','QT d'].map(x=>h.indexOf('<b>'+x)).every((x,i,a)=>x>0&&(!i||x>a[i-1])));
dung('không còn phiếu vẫn có đường vào',t.includes('1 quy trình không có phiếu mở')&&h.includes('wfRepGo(&quot;e&quot;)'));dung('không gọi API từng quy trình',goi.length===0);
dung('thanh có chữ',h.includes('9 phiếu đang mở: 4 trễ, 5 chưa trễ'));dung('phần trăm không làm tròn sai',wfDxP(1,300)==='dưới 1%'&&wfDxP(299,300)==='99%'&&wfDxP(0,5)==='0%'&&wfDxP(5,5)==='100%'&&wfDxP(0,0)==='');
M.templates=[Q('a',0,0)];dung('rỗng',chu(wfDashHTML()).includes('Không có phiếu nào đang mở'));
M.nav={ops:false,rounds:true};M.templates=[Q('a',5,2,{all:false})];const x=wfDashHTML();dung('chỉ có quyền đợt: không có số vận hành',!x.includes('Tổng quan vận hành')&&!x.includes('QT a')&&x.includes('Bài Học'));""", tmp_path)


@node
def test_dot_duc_rut_dung_dot_va_loi_tung_phan(tmp_path):
    chay(r"""
const W=state.wf,M=W.meta;M.nav={ops:true,rounds:true};const L=[{id:3,title:'Cũ còn mở',deadline:'2026-01-01',sent:1,total:2},{id:7,title:'Mới <b>',deadline:'2026-02-01',sent:2,total:3,closed:'x'}];
const bc=(o={})=>({round:{id:7},posts:{n:2,todo:0},states:[['pending',3],['approved',2],['merged',4]].map(([key,n])=>({key,n})),...o});
let p=wfDxRd(W);dung('đang tải',wfDxRounds().includes('Đang tải'));hang[0].ok({rounds:L});await tick();dung('chỉ hỏi đợt mới nhất',goi.length===2&&goi[1].includes('/rounds/7/report'));dung('chưa có số thì không ghi 0',!/Ý chờ duyệt 0/.test(chu(wfDxRounds())));
hang[1].ok(bc());await p;let t=chu(wfDxRounds());dung('số của đúng đợt',t.includes('Đã gửi bài 2/3')&&t.includes('Ý chờ duyệt 3')&&t.includes('Lưu ý đang áp dụng 2 không tính 4 ý đã gộp'));dung('chặn HTML',wfDxRounds().includes('Mới &lt;b&gt;'));dung('đợt trước vẫn vào được',t.includes('1 đợt trước')&&wfDxRounds().includes('lsRepGo(3)'));
W.rd.r=bc({posts:{n:2,todo:2}});dung('chưa phân tích thì không ghi 0',chu(wfDxRounds()).includes('Ý chờ duyệt Chưa đủ dữ liệu 2 bài chưa phân tích xong'));
hang=[];p=wfDxRd(W);hang[0].ok({rounds:L});await tick();hang[1].loi(new Error('Lỗi'));await p;t=chu(wfDxRounds());dung('lỗi một phần: giữ số gửi bài, bỏ số ý',t.includes('2/3')&&t.includes('Chưa tải được số ý')&&!t.includes('Ý chờ duyệt'));
hang=[];p=wfDxRd(W);hang[0].loi(new Error('Lỗi'));await p;dung('lỗi danh sách: giữ số cũ, có báo',chu(wfDxRounds()).includes('đang hiện số của lần trước'));dung('phần vận hành không bị ảnh hưởng',wfDashHTML().includes('Tổng quan vận hành'));
hang=[];const p1=wfDxRd(W),p2=wfDxRd(W);hang[1].ok({rounds:[{...L[1],sent:3}]});await tick();hang[2].ok(bc());await p2;hang[0].ok({rounds:[{...L[1],sent:0}]});await p1;dung('phản hồi cũ không đè',W.rd.L[0].sent===3);
hang=[];p=wfDxRd(W);state.wf={...W,rd:null};hang[0].ok({rounds:L});await p;dung('đổi người dùng: không ghi sang phiên mới',state.wf.rd===null&&goi.at(-1).includes('summary'));""", tmp_path)


@node
def test_doi_ky_nhanh_va_loi_giu_so_cu(tmp_path):
    chay(r"""
const W=state.wf;W.view='board';W.mode='report';const R=(d,n)=>({...B({totals:{open:1,created:n}}),days:d});
W.repDays=7;const a=wfRepDays(7),b=wfRepDays(90);hang[1].ok(R(90,99));await b;hang[0].ok(R(7,7));await a;dung('giữ kỳ bấm sau',W.rep.days===90&&W.repDays===90);
hang=[];const c=wfRepDays(7);hang[0].loi(new Error('Lỗi'));await c;dung('lỗi: giữ số cũ, nút quay về kỳ đang hiện',W.rep.days===90&&W.repDays===90);let t=chu(wfReportHTML());dung('có báo và thử lại',t.includes('Chưa tải được số 7 ngày. Đang hiện số 90 ngày')&&wfReportHTML().includes('wfRepDays(7)'));
W.tpl='b';dung('không hiện số của quy trình khác',!chu(wfReportHTML()).includes('Đang xử lý'));hang=[];const e=wfRepLoad();hang[0].loi(new Error('Không có quyền'));await e;dung('quy trình mới lỗi thì không lấy số cũ',W.rep===null&&chu(wfReportHTML()).includes('Không có quyền'));
hang=[];const f=wfRepLoad().catch(x=>x.message);hang[0].loi(new Error('stale'));dung('đã rời trang thì bỏ',await f==='stale');dung('mã được mã hoá trong địa chỉ',goi.every(u=>u.startsWith('/wf/report?tpl=')));""", tmp_path)


@node
def test_chi_tiet_sap_xep_va_khong_lay_0_thay_thieu(tmp_path):
    chay(r"""
const W=state.wf,s=(name,o)=>({name,hours:4,open:0,over:0,done_n:0,avg:null,max_wait:null,...o});
W.rep=B({totals:{open:9,over:3,created:4,done:1,failed:4,avg_done:0},steps:[s('Một',{done_n:5,avg:0}),s('Hai',{open:3,over:1,max_wait:{min:60,code:'P-1',id:1}}),s('Ba',{open:2,over:1,max_wait:{min:600,code:'P-2',id:2}}),s('Bốn',{open:3,over:0})],
  people:[{user:'',name:'(Chưa ai nhận)',open:2,over:2},{user:"a'b",name:'<i>A</i>',open:7,over:1}],fails:[{reason:'Đổi ý',n:3}]});
let h=wfReportHTML(),t=chu(h);const v=x=>h.indexOf(x);dung('trễ bằng nhau thì chờ lâu trước, bước trống sau cùng',v('3. Ba')<v('2. Hai')&&v('2. Hai')<v('4. Bốn')&&v('4. Bốn')<v('1. Một'));
dung('thiếu thời gian hoàn thành',t.includes('Trung bình để xong Chưa đủ dữ liệu'));dung('0 phút thật ở bước',t.includes('dưới 1 phút 5 phiếu đã qua'));dung('bước chưa ai qua',t.includes('Chưa có phiếu qua'));dung('không có mốc chờ',t.includes('Chưa đủ dữ liệu'));
dung('chưa ai nhận',t.includes('Chưa ai nhận 2'));dung('tỷ lệ theo phiếu đã đóng',t.includes('Hoàn thành 1 20% số đã đóng')&&t.includes('Thất bại / huỷ 4 80%'));dung('không ghi lý do',t.includes('Không ghi lý do 1'));dung('phiếu ở bước đã bỏ',t.includes('1 phiếu đang ở bước không còn'));dung('chặn HTML',!h.includes('<i>A</i>')&&h.includes('&lt;i&gt;'));
W.rep=B();h=wfReportHTML();t=chu(h);dung('rỗng: không bịa tỷ lệ',!t.includes('%')&&t.includes('Không có phiếu nào đóng trong kỳ')&&t.includes('Trung bình để xong Chưa có')&&t.includes('Không có phiếu đang mở'));
W.rep=B({people:Array.from({length:12},(_,i)=>({user:'u'+i,name:'N'+i,open:1,over:0})),totals:{open:12}});dung('10 người đầu',!wfReportHTML().includes('N11')&&wfReportHTML().includes('Xem thêm 2 người'));W.rpAll=true;dung('xem hết',wfReportHTML().includes('N11'));""", tmp_path)


def test_css_chi_trong_bao_cao_va_khong_goi_hang_loat():
    css = khoi("/* Báo cáo quy trình (5.5)", ".wfthumbs")
    for d in css.splitlines()[1:]:
        d = re.sub(r"^@media[^{]*\{(.*)\}$", r"\1", d)
        for chon in re.findall(r"([^{}]+)\{[^{}]*\}", d):
            assert all(x.strip().startswith("#wfDx") for x in chon.split(",")), chon
    assert SRC.count("/wf/report?") == 1                                          # một chỗ gọi duy nhất, chỉ khi mở báo cáo một quy trình
