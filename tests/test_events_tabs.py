"""Trang Sự kiện 2 tab — Lặp lại (Hỗ trợ khách, Chiến dịch banner) · Sự Kiện Lớn (sự kiện liên phòng ban) — chạy đúng các hàm trong index.html
bằng Node, không cần trình duyệt:
- quyền: mục Sự kiện hiện khi có events / pos / banner, Công việc chỉ khi có tasks; menu không có mục Hỗ trợ khách / Chiến dịch banner riêng;
- tab mặc định: tab đã chọn lần trước (localStorage), lần đầu Lặp lại nếu có pos / banner; tab con theo quyền; chỉ một loại thì không có thanh tab;
- địa chỉ #events?tab=pos|banner|su-kien-lon|lap-lai đọc khi mở (mot-lan là địa chỉ cũ, vẫn mở được); đổi tab bằng history.replaceState (không gán location.hash), mỗi lần một loadPage;
- Lặp lại vẽ #posWrap / #bnWrap rồi gọi pos() / bnLoad(); bộ lọc sale chỉ ở Hỗ trợ khách; tải mềm giữ nội dung cũ; lỗi tải hiện trong tab;
- lối vào cũ (#pos, #banner, #tasks của người không có Công việc), nút "Có cập nhật mới" theo tab đang xem, Ctrl+V ảnh banner ở chỗ mới;
- trang Công việc không còn tab Hỗ trợ khách / Chiến dịch banner."""
import json
import re
import shutil
import subprocess

import pytest

from app import notify, request as rq

from test_frontend import HTML

NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")
LINES = SRC.split("\n")


def dong(dau):
    return next(x for x in LINES if x.startswith(dau))


def khoi(dau, den):
    """Các dòng từ dòng bắt đầu bằng `dau` tới trước dòng tiếp theo bắt đầu bằng `den`."""
    a = next(i for i, x in enumerate(LINES) if x.startswith(dau))
    return "\n".join(LINES[a:next(i for i in range(a + 1, len(LINES)) if LINES[i].startswith(den))])


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


@NODE
def test_quyen_menu_su_kien_va_cong_viec(tmp_path):
    """Chỉ có Hỗ trợ khách / Chiến dịch banner: vào được Sự kiện, không còn vào Công việc; menu không có mục riêng cho 2 trang này."""
    js = "\n".join([dong("const isAdmin="), dong("const canHR="), dong("const hasPg="), dong("const canPage="), dong("const PAGES="),
                    dong("const NAV_GROUPS="), khoi("function navItems(", "function render(){")]) + """
const navLink=k=>k+';',state={user:{role:'sale',pages:[]}},R={};
const xem=pg=>{state.user.pages=pg;return {sk:canPage('events'),cv:canPage('tasks'),
  menu:navItems(PAGES.filter(p=>canPage(p[0]))).replace(/<div class="navsec">[^<]*<\\/div>/g,'').split(';').filter(Boolean)}};
R.pos=xem(['pos']);R.banner=xem(['banner']);R.mkt=xem(['events','banner','workflow']);R.su_kien=xem(['events']);
R.sale=xem(['tasks','events','pos','banner','customers']);R.khong=xem(['customers']);
state.user.role='admin';state.user.pages=PAGES.map(p=>p[0]);R.admin=[canPage('events'),canPage('tasks')];   // /me trả đủ trang cho quản trị
console.log(JSON.stringify(R));"""
    r = _node(js, tmp_path)
    for k in ("pos", "banner", "mkt", "su_kien"):
        assert r[k]["sk"] and not r[k]["cv"], k
        assert "events" in r[k]["menu"] and "tasks" not in r[k]["menu"], k
    for k in ("pos", "banner", "mkt", "sale"):
        assert "pos" not in r[k]["menu"] and "banner" not in r[k]["menu"], k
    assert r["sale"]["sk"] and r["sale"]["cv"] and {"tasks", "events"} <= set(r["sale"]["menu"])
    assert not r["khong"]["sk"] and not r["khong"]["cv"] and r["admin"] == [True, True]


SHELL_FAKE = """const R={};let reps=[],sets=0,loads=0,once=0,posN=0,bnN=0,binds=0,LS={},POS=null;const L={h:''};
globalThis.location={get hash(){return L.h},set hash(v){sets++;L.h=v}};            // gán location.hash = có 'hashchange' (vẽ lại cả khung)
globalThis.history={replaceState:(s,t,u)=>{reps.push(u);L.h=u}};
globalThis.localStorage={getItem:k=>k in LS?LS[k]:null,setItem:(k,v)=>{LS[k]=String(v)}};
const MAIN={innerHTML:''},EL={};globalThis.document={getElementById:id=>EL[id]||null};const $=s=>s==='#main'?MAIN:null;
const state={user:{role:'sale',scope:'own',pages:['tasks','events','pos','banner']},page:'events',evk:null,_soft:false};
const ic=n=>'['+n+']',esc=s=>String(s);
function topbar(t,o){return `<topbar ${t} sale=${o.sale}>`}function bindTopbar(){binds++}
async function pos(){posN++;if(POS)throw POS}async function bnLoad(){bnN++}async function evkOnce(){once++;MAIN.innerHTML=evkBar()+'<mot-lan>'}
function loadPage(){loads++;return events()}
const tabs=h=>[...h.matchAll(/onclick="(evkTab|evkSub)\\('([^']+)'\\)"/g)].map(x=>x[1]+':'+x[2]);
const on=h=>[...h.matchAll(/aria-selected="true"[^>]*onclick="(evkTab|evkSub)\\('([^']+)'\\)"/g)].map(x=>x[2]);
const xem=()=>({tab:state.evk.tab,sub:state.evk.sub,h:L.h,tabs:tabs(MAIN.innerHTML),on:on(MAIN.innerHTML),pos:posN,bn:bnN,once,
  wrap:(MAIN.innerHTML.match(/<div id="(posWrap|bnWrap)">/)||[])[1]||'',sale:(MAIN.innerHTML.match(/sale=(\\w+)/)||[])[1]||''});
"""


@NODE
def test_tab_mac_dinh_dia_chi_va_doi_tab(tmp_path):
    code = "\n".join([dong("const isAdmin="), dong("const hasPg="), khoi("// ----- Trang Sự kiện 2 tab", "// Sự Kiện Lớn: sự kiện liên phòng ban")])
    r = _node(SHELL_FAKE + code + """
L.h='#events';await events();R.dau=xem();R.dau.reps=reps.slice();R.dau.help=MAIN.innerHTML.includes('Mỗi lần đi điểm bán');R.dau.binds=binds;
evkSub('banner');await 0;R.banner=xem();R.banner.loads=loads;R.banner.help=MAIN.innerHTML.includes('Ctrl+V để dán ảnh');
evkSub('banner');R.cung_tab=loads;                                                             // bấm lại tab đang mở: không tải lại
evkTab('mot');await 0;R.mot=xem();R.mot.loads=loads;R.mot.ls=JSON.parse(LS['crm-evk']);
state.evk=null;state.page='kpi';L.h='#kpi';state.page='events';L.h='#events';reps=[];await events();R.nho=xem();R.nho.reps=reps.slice();   // lần sau: tab đã chọn
state.evk=null;LS={};L.h='#events?tab=banner';await events();R.link_banner=xem();               // link từ thông báo / posGo, bnGo
L.h='#events?tab=lap-lai';await events();R.lap_lai=xem();                                       // lap-lai: Lặp lại, tab con đã chọn
state.evk.sub='pos';L.h='#events?tab=mot-lan';await events();R.link_mot=xem();
state.evk=null;LS={'crm-evk':'{hỏng'};L.h='#events';await events();R.ls_hong=xem();             // localStorage hỏng: như lần đầu
reps=[];EL.posWrap={innerHTML:'<b>số cũ</b>'};state._soft=true;await events();state._soft=false;   // bấm "Có cập nhật mới": giữ nội dung tới khi có số mới
R.mem=[MAIN.innerHTML.includes('<b>số cũ</b>'),MAIN.innerHTML.includes('Đang tải'),reps.length];delete EL.posWrap;
POS=new Error('Lỗi máy chủ');EL.posWrap={innerHTML:''};await events();R.loi=EL.posWrap.innerHTML;delete EL.posWrap;
POS=new Error('stale');try{await events();R.stale='không'}catch(e){R.stale=e.message}POS=null;
state.page='kpi';L.h='#kpi';reps=[];evkUrl();R.trang_khac=[reps.length,L.h];state.page='events';
R.sets=sets;console.log(JSON.stringify(R));""", tmp_path)
    d = r["dau"]
    assert (d["tab"], d["sub"], d["h"], d["reps"], d["pos"], d["bn"], d["once"]) == ("lap", "pos", "#events?tab=pos", ["#events?tab=pos"], 1, 0, 0)
    assert d["tabs"] == ["evkTab:lap", "evkTab:mot", "evkSub:pos", "evkSub:banner"] and d["on"] == ["lap", "pos"]
    assert d["wrap"] == "posWrap" and d["sale"] == "true" and d["help"] and d["binds"] == 1      # bộ lọc sale (topbar + bindTopbar) ở Hỗ trợ khách
    b = r["banner"]
    assert (b["sub"], b["h"], b["wrap"], b["sale"], b["bn"], b["loads"], b["help"]) == ("banner", "#events?tab=banner", "bnWrap", "false", 1, 1, True)
    assert r["cung_tab"] == 1
    m = r["mot"]
    assert (m["tab"], m["h"], m["once"], m["loads"], m["ls"], m["on"]) == ("mot", "#events?tab=su-kien-lon", 1, 2, {"tab": "mot", "sub": "banner"}, ["mot"])
    assert m["tabs"] == ["evkTab:lap", "evkTab:mot"]                                             # Sự Kiện Lớn: không có tab con của Lặp lại
    assert (r["nho"]["tab"], r["nho"]["h"], r["nho"]["reps"]) == ("mot", "#events?tab=su-kien-lon", ["#events?tab=su-kien-lon"])
    assert (r["link_banner"]["tab"], r["link_banner"]["sub"], r["link_banner"]["h"]) == ("lap", "banner", "#events?tab=banner")
    assert (r["lap_lai"]["tab"], r["lap_lai"]["sub"], r["lap_lai"]["h"]) == ("lap", "banner", "#events?tab=banner")
    assert (r["link_mot"]["tab"], r["link_mot"]["h"]) == ("mot", "#events?tab=su-kien-lon")
    assert (r["ls_hong"]["tab"], r["ls_hong"]["sub"]) == ("lap", "pos")
    assert r["mem"] == [True, False, 0]
    assert "Không tải được: Lỗi máy chủ" in r["loi"] and r["stale"] == "stale"
    assert r["trang_khac"] == [0, "#kpi"] and r["sets"] == 0                                    # không lần nào gán location.hash


@NODE
def test_tab_theo_quyen(tmp_path):
    code = "\n".join([dong("const isAdmin="), dong("const hasPg="), khoi("// ----- Trang Sự kiện 2 tab", "// Sự Kiện Lớn: sự kiện liên phòng ban")])
    r = _node(SHELL_FAKE + code + """
const mo=async(pg,h,ls)=>{state.user.pages=pg;state.evk=null;LS=ls?{'crm-evk':JSON.stringify(ls)}:{};L.h=h;posN=bnN=once=0;await events();return xem()};
R.mkt=await mo(['events','banner','workflow'],'#events');                     // Marketing: Lặp lại chỉ có Chiến dịch banner
R.mkt_pos=await mo(['events','banner','workflow'],'#events?tab=pos',{tab:'lap',sub:'pos'});
R.chi_su_kien=await mo(['events','workflow'],'#events',{tab:'lap',sub:'pos'});  // Kho / HCNS: như trang Sự kiện cũ, không có thanh tab
R.chi_su_kien_link=await mo(['events'],'#events?tab=pos');
R.chi_pos=await mo(['pos'],'#events');R.chi_pos.bar=evkBar();
R.pos_banner=await mo(['pos','banner'],'#events?tab=mot-lan');
console.log(JSON.stringify(R));""", tmp_path)
    k = r["mkt"]
    assert (k["tab"], k["sub"], k["h"], k["bn"], k["pos"], k["tabs"]) == ("lap", "banner", "#events?tab=banner", 1, 0, ["evkTab:lap", "evkTab:mot"])
    assert (r["mkt_pos"]["sub"], r["mkt_pos"]["h"], r["mkt_pos"]["pos"]) == ("banner", "#events?tab=banner", 0)   # không có quyền Hỗ trợ khách: không gọi /pos
    for x in ("chi_su_kien", "chi_su_kien_link"):
        assert (r[x]["tab"], r[x]["h"], r[x]["once"], r[x]["tabs"], r[x]["pos"]) == ("mot", "#events", 1, [], 0), x
    c = r["chi_pos"]
    assert (c["tab"], c["sub"], c["h"], c["tabs"], c["wrap"], c["bar"], c["once"]) == ("lap", "pos", "#events", [], "posWrap", "", 0)
    p = r["pos_banner"]                                                           # không có trang events: không gọi /api/events (403)
    assert (p["tab"], p["h"], p["once"], p["tabs"]) == ("lap", "#events?tab=pos", 0, ["evkSub:pos", "evkSub:banner"])


@NODE
def test_nut_cap_nhat_va_link_cu(tmp_path):
    code = "\n".join([dong("const bnGo="), dong("const posGo="), khoi("// Có cập nhật từ người khác: chỉ hiện nút nhỏ", "async function events(")])
    r = _node("""const R={go:[]};globalThis.location={replace:u=>R.go.push(u)};const state={evk:null};""" + code + """
bnGo();posGo();const A=['events','pos','banner','tasks'];R.chua=A.map(evkLive);
state.evk={tab:'mot',sub:'pos'};R.mot=A.map(evkLive);state.evk.tab='lap';R.pos=A.map(evkLive);state.evk.sub='banner';R.banner=A.map(evkLive);
console.log(JSON.stringify(R));""", tmp_path)
    assert r["go"] == ["#events?tab=banner", "#events?tab=pos"]
    assert r["mot"] == [True, False, False, False] and r["pos"] == [False, True, False, False] and r["banner"] == [False, False, True, False]
    assert r["chua"] == [True, True, True, True]
    lp = khoi("const LIVE_PAGES=", "function liveStop(")
    for a in ("pos", "banner"):
        pg = re.search(rf"\b{a}:\[([^\]]*)\]", lp).group(1)
        assert "'events'" in pg and "'tasks'" not in pg, a
    assert "if(state.page==='events'&&!evkLive(ev.area))return;" in khoi("function liveApply(", "async function rmLive(")
    assert "'events'" not in dong("const LIVE_AUTO=")                          # Sự kiện không tự áp dụng cập nhật, chỉ hiện nút
    # thông báo / chuông / thông báo đẩy: cùng link với giao diện; #pos, #banner đi qua posGo / bnGo
    ux = dong("const UX_LINK=")
    for a, h in (("pos", "#pos"), ("banner", "#banner"), ("events", "#events?tab=su-kien-lon"), ("tasks", "#tasks")):
        assert notify.AREA_LINK[a] == h and f"{a}:'{h}'" in ux, a
    assert "pos:posGo,gifts:gfGo," in SRC and "banner:bnGo}" in SRC
    assert ("if(state.page==='tasks'&&!canPage('tasks')&&(hasPg('pos')||hasPg('banner'))){state.page='events';"
            "history.replaceState(null,'','#events?tab=lap-lai')}") in khoi("function render(){", "// Menu hamburger")
    assert rq.AUTO_GROUPS["ho_tro_khach"] == "Sự kiện › Lặp lại › Hỗ trợ khách"


@NODE
def test_dan_anh_banner_o_cho_moi(tmp_path):
    a = next(i for i, x in enumerate(LINES) if x.startswith("document.addEventListener('paste'") and "state.bnD" in x)
    b = next(i for i in range(a, len(LINES)) if "bnProofFiles(r.id," in LINES[i])
    code = "\n".join(LINES[a:b + 1])
    r = _node("""const R={up:[],err:0};let H;globalThis.document={addEventListener:(t,f)=>{if(t==='paste')H=f},activeElement:null};
globalThis.File=class{constructor(p,n,o){this.name=n;this.type=o.type}};const D={};const $=s=>s==='#modal'?{classList:{contains:()=>false}}:D[s]||null;
function toast(){R.err++}function bnProofFiles(id,F){R.up.push([id,F.length])}
const state={page:'events',bnD:{rows:[{id:7,can_edit:true}]},bn:{pick:7}};
const ev=()=>({clipboardData:{files:[{type:'image/png'}]},preventDefault(){}});""" + code + """
D['#bnWrap']={};H(ev());                                 // Sự kiện → Lặp lại → Chiến dịch banner: dán vào dòng đang chọn
delete D['#bnWrap'];H(ev());                             // tab Hỗ trợ khách / Sự Kiện Lớn (còn state.bnD cũ): không làm gì
state.page='tasks';D['#bnWrap']={};H(ev());             // trang khác
console.log(JSON.stringify(R));""", tmp_path)
    assert r == {"up": [[7, 1]], "err": 0}


def test_cong_viec_bo_2_tab():
    t = khoi("function tkDraw(){", "function tkSugHTML(){")
    assert "const T=[['open','Việc cần làm',(K.inb||{}).count||null],['td','To-do list sale',null],['cn','Cảm nghĩ',null]];" in t
    for s in ("posWrap", "bnWrap", "bnLoad(", "pos()", "S.tab==='pos'", "S.tab==='bn'", "hasPg('pos')", "hasPg('banner')"):
        assert s not in t, s
    assert "sale:false" in t and "tkInbox()" in t                                   # Việc cần làm giữ nguyên (khối Hỗ trợ khách bấm mở posOpen)
    assert "posOpen(${p.id})" in dong("function tkPosRow(") and "posOpen(${r.pos_id})" in khoi("function tkInbox(", "async function ktOwnerFix(")
    tk = khoi("async function tasks(){", "function tkDraw(){")
    assert "hasPg('tasks')" not in tk and "['sug','done','pos','bn'].includes(state.tk.tab)" in tk   # tab cũ đang nhớ: về Việc cần làm
    # pos() lưu / xoá từ Việc cần làm (không có #posWrap): không kéo người dùng sang trang khác
    assert "async function pos(){" in SRC and "if(!$('#posWrap'))return;" in SRC and "return posGo()" not in SRC
    ev = khoi("function evDraw(){", "// ----- bài đăng hashtag")
    assert "`})+evkBar()+" in ev and "+evkBar()+`<div class=\"card empty\">" in khoi("async function evkOnce(){", "function evDraw(){")
