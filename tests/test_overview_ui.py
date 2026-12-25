"""Tổng quan 2 tab con (Kinh doanh · Con người) — chạy đúng các hàm trong index.html bằng Node, không cần trình duyệt:
- tab đọc từ địa chỉ (#overview?tab=nguoi), đổi tab bằng history.replaceState: không gán location.hash (không sinh 'hashchange',
  không vẽ lại cả khung), mỗi lần đổi một lần loadPage; không có tham số thì giữ tab đang xem; người không phải BGĐ / quản trị luôn về Kinh doanh;
- ▲▼ so kỳ trước (%, điểm, chênh lệch; tăng là xấu thì tô đỏ), lý do đầu tiên theo đánh giá, màu thanh chỉ tiêu theo tiến độ thời gian;
- nút "Có cập nhật mới" chỉ theo khu vực có số trên tab đang xem; người trên biểu đồ phòng Kinh doanh theo thứ tự team, trưởng nhóm đầu team;
- kết luận nhanh: chữ máy chủ được thoát HTML, chỉ nhận liên kết nội bộ (#trang)."""
import json
import shutil
import subprocess

import pytest

from test_frontend import HTML

NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")


def _upto(start, end):
    """Từ dòng có `start` tới hết dòng có `end` (các hàm vỏ tab nằm liền nhau)."""
    a = SRC.index(start)
    b = SRC.index(end, a)
    return SRC[a:SRC.index("\n", b) + 1]


def _line(start):
    a = SRC.index(start)
    return SRC[a:SRC.index("\n", a) + 1]


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


SHELL_FAKE = """const R={};let reps=[],sets=0,loads=0,kd=0,ng=0;const L={h:''};
globalThis.location={get hash(){return L.h},set hash(v){sets++;L.h=v}};            // gán location.hash = có 'hashchange' (vẽ lại cả khung)
globalThis.history={replaceState:(s,t,u)=>{reps.push(u);L.h=u}};
const state={user:{role:'admin',scope:'all',perms:[]},page:'overview',ov:null};
const isAdmin=()=>state.user.role==='admin',can=p=>isAdmin()||(state.user.perms||[]).includes(p),ic=()=>'';
function loadPage(){loads++;return overview()}async function ovkLoad(){kd++}async function ovpLoad(){ng++}
"""


@NODE
def test_tab_doc_tu_dia_chi_va_doi_tab_khong_tai_lai(tmp_path):
    code = _upto("// ---- Tổng quan: 2 tab con", "async function overview(")
    r = _node(SHELL_FAKE + code + """
L.h='#overview?tab=nguoi';await overview();R.mo=[state.ov.tab,ng,kd,reps.length,sets];      // màn hình treo tường ghim tab Con người
ovTab('kd');R.sang_kd=[state.ov.tab,L.h,reps.slice(),sets,loads,kd];
ovTab('nguoi');R.sang_nguoi=[L.h,sets,loads,ng];
const n0=loads;ovTab('nguoi');R.cung_tab=loads-n0;                                         // bấm lại tab đang mở: không tải lại
state.page='kpi';L.h='#kpi';state.page='overview';L.h='#overview';reps=[];await overview();  // sang trang khác rồi về (không có tham số)
R.quay_lai=[state.ov.tab,L.h,reps.slice()];
R.bar=ovTabBar();
state.ov.open={'t:Team 1':true};state.ov.ym='2026-11';L.h='#overview?tab=nguoi';await overview();
R.giu=[state.ov.open['t:Team 1'],state.ov.ym];                                              // tự cập nhật (cùng địa chỉ): giữ dòng mở, tháng
state.user={role:'sale',scope:'own',perms:[]};state.ov=null;L.h='#overview?tab=nguoi';reps=[];await overview();
R.sale=[state.ov.tab,L.h,reps.slice(),ovTabBar(),state.ov.more.debt];
state.user={role:'bgd',scope:'all',perms:['task_all']};state.ov=null;L.h='#overview?tab=nguoi';await overview();R.bgd=[state.ov.tab,state.ov.more.debt];
state.user={role:'lead',scope:'team',perms:['work_manage']};state.ov=null;await overview();R.lead=state.ov.tab;
state.user={role:'admin',scope:'all',perms:[]};state.ov=null;L.h='#overview?tab=xyz';reps=[];await overview();R.la=[state.ov.tab,L.h];
state.ov=null;L.h='';reps=[];await overview();R.trong=[state.ov.tab,reps.length,L.h];        // chưa có địa chỉ: không tự thêm
state.page='kpi';state.ov.tab='nguoi';L.h='#kpi';reps=[];ovUrl();R.trang_khac=[reps.length,L.h];   // không đổi địa chỉ khi không ở Tổng quan
R.sets=sets;console.log(JSON.stringify(R));""", tmp_path)
    assert r["mo"] == ["nguoi", 1, 0, 0, 0]
    assert r["sang_kd"] == ["kd", "#overview", ["#overview"], 0, 1, 1]
    assert r["sang_nguoi"] == ["#overview?tab=nguoi", 0, 2, 2]
    assert r["cung_tab"] == 0
    assert r["quay_lai"] == ["nguoi", "#overview?tab=nguoi", ["#overview?tab=nguoi"]]
    assert r["bar"].count('role="tab"') == 2 and 'role="tablist"' in r["bar"]
    assert 'aria-selected="true" class="on" onclick="ovTab(\'nguoi\')"' in r["bar"]
    assert r["giu"] == [True, "2026-11"]
    assert r["sale"] == ["kd", "#overview", ["#overview"], "", True]       # sale: chỉ Kinh doanh, không có thanh tab, công nợ mở sẵn
    assert r["bgd"] == ["nguoi", False] and r["lead"] == "kd"
    assert r["la"] == ["kd", "#overview"] and r["trong"] == ["kd", 0, ""] and r["trang_khac"] == [0, "#kpi"]
    assert r["sets"] == 0                                                   # không lần nào gán location.hash


@NODE
def test_ham_thuan(tmp_path):
    names = ("const OVK_EV=", "const OVK_LV=", "const ovkPc=", "function ovkDl(", "function ovkWhy1(", "function ovkTag(",
             "function ovkConcl(", "function ovkPcls(", "function ovLive(", "function ovpRows(")
    code = "".join(_line(n) for n in names)
    r = _node("""const R={};const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const state={ov:{tab:'kd'}};
""" + code + """
R.dl=[ovkDl(108.2,100),ovkDl(97,100),ovkDl(80,83,{pt:1}),ovkDl(5,0),ovkDl(0,0),ovkDl(100,100),ovkDl(null,5),ovkDl(120,100,{inv:1}),
  ovkDl(3,1,{abs:'việc',inv:1}),ovkDl(12345,100),ovkDl(-20,-10),ovkDl(4,0,{inv:1})];
R.pc=[ovkPc(35.48),ovkPc(8),ovkPc(null)];
R.why=[ovkWhy1('warn',['• ghi chú','▲ tốt','▼ xấu']),ovkWhy1('grow',['• ghi chú','▲ tốt']),ovkWhy1('stable',['• a']),ovkWhy1('warn',[]),ovkWhy1('na',null)];
R.tag=[ovkTag('warn',['▼ "x" <y>']),ovkTag(null,[]),ovkTag('na')];
R.concl=ovkConcl([{level:'bad',text:'<b>Sale X</b> & co',href:'javascript:alert(1)'},{level:'good',text:'ok',href:'#sales/handover'},{level:'lạ',text:'i',href:null}]);
R.empty=ovkConcl([]);
const T={current:true,days_passed:11,time_pct:35.5},T4={current:true,days_passed:4,time_pct:12.9},TP={current:false};
R.pcls=[ovkPcls(40,T),ovkPcls(33,T),ovkPcls(30,T),ovkPcls(5,T4),ovkPcls(104,TP),ovkPcls(85,TP),ovkPcls(75,TP),ovkPcls(null,T),ovkPcls(50,null)];
const A=['work','ts','wkgoal','tasks','customers','debts','kpi','todo','pos'];R.kd=A.map(ovLive);state.ov.tab='nguoi';R.ng=A.map(ovLive);
const X={kind:'sale',teams:[{team:'Team 2'},{team:'Team 1'}],people:[{key:'A',team:'Team 1',rev_pct:50,score:70},{key:'B',team:'Team 2',rev_pct:null,score:null,score_p:60},
  {key:'C',team:'Team 1',lead:true,rev_pct:70,score:80},{key:'D',team:'Team 2',lead:true,rev_pct:90,score:65},{key:'E',team:'(Chưa xếp team)',rev_pct:10,score:null}]};
R.rows=[ovpRows(X,{current:true}).map(p=>p.key),ovpRows(X,{current:true},1).map(p=>p.key),ovpRows(X,{current:false}).map(p=>p.key)];
R.work=ovpRows({kind:'work',people:[{key:'u1',kpi:80,n_total:3},{key:'u2',kpi:0,n_total:0,n_total_p:0},{key:'u3',kpi:null,n_total:1},{key:'u4',kpi:0,n_total:0,n_total_p:2}]},{}).map(p=>p.key);
console.log(JSON.stringify(R));""", tmp_path)
    up, down, flat = '<span class="delta up">', '<span class="delta down">', '<span class="delta flat">'
    assert r["dl"] == [up + "▲ 8,2%</span>", down + "▼ 3%</span>", down + "▼ 3 điểm</span>", up + "mới có</span>",
                       flat + "không đổi</span>", flat + "không đổi</span>", "", down + "▲ 20%</span>",   # nợ / quá hạn tăng: đỏ
                       down + "▲ 2 việc</span>", up + "▲ 12.245%</span>", down + "▼ 100%</span>", down + "mới có</span>"]
    assert r["pc"] == ["35,5%", "8%", "–"]
    assert r["why"] == ["▼ xấu", "▲ tốt", "• a", "", ""]
    assert r["tag"][0] == '<span class="tag bad" title="▼ &quot;x&quot; &lt;y&gt;">Cần chú ý</span>'
    assert r["tag"][1] == '<span class="muted">–</span>' and r["tag"][2] == '<span class="tag ">Chưa đủ số</span>'
    c = r["concl"]
    assert "&lt;b&gt;Sale X&lt;/b&gt; &amp; co" in c and "<b>Sale X" not in c and "javascript" not in c
    assert c.count("<li") == 3 and '<a href="#sales/handover">xem ›</a>' in c and '<li class="info">' in c   # mức lạ → ghi chú
    assert r["empty"] == ""
    assert r["pcls"] == ["", "mid", "low", "nil", "", "mid", "low", "nil", "nil"]   # tiến độ ≥ 1 / ≥ 0,9 / thấp hơn; trước ngày 5: chưa tô
    assert r["kd"] == [False, False, False, True, True, True, True, True, True]
    assert r["ng"] == [True, True, True, False, False, False, True, True, True]
    assert r["rows"] == [["D", "C", "A", "E"], ["D", "B", "C", "A", "E"], ["D", "B", "C", "A"]]   # team theo thứ tự Cài đặt, trưởng nhóm đầu
    assert r["work"] == ["u1", "u4"]                                         # bỏ người chưa có việc cả 2 tháng
