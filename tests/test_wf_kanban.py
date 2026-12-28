"""Sprint 5.2: logic bảng Kanban trên trình duyệt (lọc, đếm, sắp xếp, gợi ý kéo thả, lưu cách xem). Lấy đúng các hàm trong index.html, chạy bằng Node với phiếu giả."""
import json
import re
import shutil
import subprocess

import pytest
from test_frontend import HTML

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")
LINES = SRC.split("\n")


def khoi(dau, den):
    a = next(i for i, x in enumerate(LINES) if x.startswith(dau))
    return "\n".join(LINES[a:next(i for i in range(a + 1, len(LINES)) if LINES[i].startswith(den))])


def node_chay(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


def chay(js, tmp_path):
    ham = [khoi("const esc=", "// "), khoi("const evNoAcc=", "function "), khoi("const WF_DEPT=", "const WF_ACT"), khoi("const wfDueK=", "function wfWhoList"),
           khoi("function wfStored(", "const wfPins="), khoi("const wfPeople=", "const wfGrpPeople="), khoi("const wfSteps=", "async function wfPost"),
           khoi("const wfAppr=", "function wfNext(t)"), khoi("function wfVerb(", "// "), khoi("const wfKNo=", "function wfDnD"), khoi("function wfKCan(", "function wfHint(")]
    moi = """const kho={};globalThis.localStorage={getItem:k=>kho[k]??null,setItem:(k,v)=>kho[k]=v};globalThis.$=()=>null;const wfKRe=()=>{};
const S=[{name:'A',who:{type:'dept',value:'KHO'}},{name:'B',mode:'approve',who:{type:'dept',value:'KT'}},{name:'C',files:{label:'Ảnh',min:1},who:{type:'sale'}},{name:'D',who:{type:'dept',value:'KHO'}}];
const P=(id,o)=>({id,code:'P-'+id,title:'Phiếu '+id,status:'open',step:0,act:true,...o});
const T=[P(1,{title:'Đại lý Miền Trung',due:'2026-12-23T10:00',left:30,todo:true,assignee:'a'}),P(2,{over:true,due:'2026-12-20T10:00',step:1}),P(3,{step:2,files_need:1,assignee:'b'}),P(4,{hold:'HD-1'}),P(5,{status:'done',step:3,title:'Đại lý cũ'})];
const state={user:{username:'a'},wf:{tpl:'t1',q:'',due:'all',sel:new Set(),d:{steps:S,tickets:T},meta:{people:[{username:'a',name:'An',dept:'SALE'},{username:'b',name:'Bình',dept:'KHO'}]}}};
const W=state.wf,ids=()=>T.filter(t=>wfPass(t)).map(t=>t.id);const R={};
"""
    return node_chay(moi + "\n".join(ham) + "\nwfKLoad();\n" + js + "\nconsole.log(JSON.stringify(R));", tmp_path)


def test_loc_va_dem(tmp_path):
    r = chay("""R.tat=ids();W.q='dai ly';R.tim=ids();W.q='p-2';R.ma=ids();W.q='';
for(const [k,v] of [['due','over'],['due','soon'],['fme',true],['fu',true],['fw','b'],['fd','KHO'],['fd','KT']]){wfResetF();W[k]=v;R[k+'_'+v]=ids()}
wfResetF();W.due='over';W.fme=true;R.dem_bo_qua_han=T.filter(t=>wfPass(t,'due')).map(t=>t.id);""", tmp_path)
    assert r["tat"] == [1, 2, 3, 4, 5] and r["tim"] == [1, 5] and r["ma"] == [2]
    assert r["due_over"] == [2] and r["due_soon"] == [1] and r["fme_true"] == [1]
    assert r["fu_true"] == [2]                       # phiếu tạm dừng không tính là chưa ai nhận
    assert r["fw_b"] == [3]
    assert r["fd_KHO"] == [3, 4] and r["fd_KT"] == [2]      # người phụ trách trước, chưa ai nhận thì phòng được giao bước
    assert r["dem_bo_qua_han"] == [1]


def test_sap_xep_khong_han_dung_cuoi(tmp_path):
    r = chay("""for(const s of ['due','dueR','new']){W.kp.sort=s;R[s]=T.slice(0,4).sort(wfKCmp).map(t=>t.id)}""", tmp_path)
    assert r == {"due": [2, 1, 3, 4], "dueR": [1, 2, 3, 4], "new": [4, 3, 2, 1]}


def test_goi_y_keo_tha(tmp_path):
    r = chay("""const c=(i,k)=>wfKCan(T[i],k);R.ke=c(0,'1');R.nhay=c(0,'2');R.xong=c(0,'done');R.dong=c(0,'failed');R.tra=c(2,'0');R.thieu=c(2,'3');R.qt=wfKCan({...T[2],skip_files:true},'3');
R.dongduoc=wfKCan({...T[0],close:true},'failed');R.cuoi=wfKCan(P(9,{step:3}),'done');R.hold=wfKNo(T[3]);R.nguoikhac=wfKNo({...T[0],act:false});R.duoc=wfKNo(T[0]);""", tmp_path)
    assert r["ke"][0] and not r["nhay"][0] and not r["xong"][0] and not r["dong"][0] and r["tra"][0] and r["dongduoc"][0] and r["cuoi"][0]
    assert "chưa chuyển được" in r["thieu"][1] and "hỏi lại" in r["qt"][1]
    assert "tạm dừng" in r["hold"] and "người khác" in r["nguoikhac"] and r["duoc"] == ""


def test_luu_cach_xem_theo_nguoi_va_quy_trinh(tmp_path):
    r = chay("""W.q='khách bí mật';W.due='over';W.fw='b';W.kp.dense=true;W.kp.fold={2:1};wfKSave();R.kho=JSON.stringify(kho);R.khoa=Object.keys(kho);
const xem=()=>[W.due,W.fw,W.kp.dense,Object.keys(W.kp.fold),W.q];
W.tpl='t2';wfKLoad();R.quytrinhkhac=xem();W.tpl='t1';wfKLoad();R.quaylai=xem();state.user.username='b';wfKLoad();R.nguoikhac=xem();
state.user.username='a';wfResetF('soon');wfKLoad();R.loitat=xem();                                   // vào bằng lối tắt đã kèm bộ lọc: giữ lọc của lối tắt
kho['crm-wf-kb:t3:a']='{"sort":"xyz","fold":5,"f":{"due":"abc","fw":"nghiviec","fd":"??","fme":"co"}}';W.tpl='t3';wfKLoad();R.hong=[...xem(),W.kp.sort,W.fme,W.fd]""", tmp_path)
    assert r["khoa"] == ["crm-wf-kb:t1:a"] and "bí mật" not in r["kho"] and "Phiếu" not in r["kho"] and "Bình" not in r["kho"]
    sach = ["all", None, False, [], ""]
    assert r["quytrinhkhac"] == sach and r["nguoikhac"] == sach
    assert r["quaylai"] == ["over", "b", True, ["2"], ""]
    assert r["loitat"] == ["soon", None, True, ["2"], ""]
    assert r["hong"] == sach + ["due", False, None]


def test_css_chi_trong_khung_bang():
    css = khoi("/* Kanban Quy trình 5.2", ".wfcard.sel,.wfrow.sel")
    css = re.sub(r"/\*.*?\*/|@media[^{]*\{", "", css, flags=re.S)
    for sel in re.findall(r"([^{}]+)\{[^{}]*\}", css):
        assert all("#wfK" in x for x in sel.split(",")), sel


def test_the_giu_nhan_base_va_ma_hoa_don(tmp_path):
    """Phiếu lấy từ Base có nhãn Base; mã hoá đơn đứng đầu tên phiếu và không ghi lặp."""
    r = node_chay("""const state={wf:{kp:{dense:false},sel:new Set(),meta:{me:'a'}}},wfLow=x=>x,wfAtCol=t=>t.step,fmt=x=>x,ic=()=>'',wfDue=()=>'',wfHoldTag=()=>'',wfSelBox=()=>'',wfMoreBtn=()=>'',wfClaimTag=()=>'';
""" + khoi("const esc=", "// ") + "\n" + khoi("const evNoAcc=", "function ") + "\n" + khoi("function wfCard(", "async function wfKCopy") + """
const P=o=>({id:1,code:'QT-1',title:'Shop giả',status:'open',step:0,...o}),R={};
R.base=wfCard(P({base:'99',invoice_code:'HD01',doc_code:'HD01'}),[{}]);R.thuong=wfCard(P({title:'HD01 - Shop giả',invoice_code:'HD01'}),[{}]);console.log(JSON.stringify(R));""", tmp_path)
    assert 'class="wfbase"' in r["base"] and "<b>HD01</b> Shop giả" in r["base"] and r["base"].count("HD01") == 1
    assert "wfbase" not in r["thuong"] and "<b>HD01</b>" not in r["thuong"]
