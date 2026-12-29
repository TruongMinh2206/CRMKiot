"""Chia khách dạng biểu đồ tròn — chạy đúng các hàm trong index.html bằng Node, không cần trình duyệt (tên người / khách giả):
- phạm vi Toàn công ty → team → từng người (thứ tự team như Cài đặt); khoá không còn thì về cả công ty; một nhóm / một người thì vào thẳng;
- số của phạm vi cộng đúng như dòng tổng máy chủ; chú thích biểu đồ: số · %, tổng ở giữa, dòng 0 mờ (hoặc ẩn), không có số thì báo chữ;
- danh sách dưới biểu đồ: chưa chọn lát giữ thứ tự, chọn lát thì xếp theo phần đó; lát lạ không lọc;
- bấm lát chỉ vẽ lại danh sách (không vẽ lại cả trang); bảng số chi tiết nhớ mở / đóng, trình duyệt chặn bộ nhớ vẫn chạy."""
import shutil

import pytest

from test_overview_ui import SRC, _node

NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")


def _code():
    a = SRC.index("// ---- Chia khách: khách của từng sale nằm ở đâu")
    return SRC[a:SRC.index("function hoSale(s){", a)]


FAKE = """const R={};const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt=n=>n==null?'–':Math.round(n).toLocaleString('vi-VN'),fmtK=n=>(n/1e6).toFixed(1)+' tr',dmy=s=>s;
const state={ho:{tab:'where',pick:{}},charts:{}};let renders=0,lists=0,marks=[];
"""
ROWS = """const row=(sale,team,o)=>Object.assign({sale,team,lead:false,is_sale:true,total:0,own:0,handed:0,other:0,never:0,buyers:0,buyers_p:0,rev_s:0,rev_s_p:0,rev_o:0,rev_o_p:0,
  n:0,up:0,keep:0,down:0,stop:0,new:0,shared:0,pending:0,own_new:0,own_new_p:0,buy_own:0,buy_handed:0,buy_other:0,buy_never:0,status:'stable',why:['• x']},o);
const d={team_order:['Beta','Alpha'],rows:[
  row('Sale A1','Alpha',{total:10,own:4,handed:3,other:2,never:1,buyers:6,buy_own:3,buy_handed:2,buy_other:1,rev_s:5e6,rev_o:1e6,status:'grow'}),
  row('Lead A','Alpha',{lead:true,total:5,own:5,buyers:2,buy_own:2,rev_s:2e6,status:'warn'}),
  row('Sale B1','Beta',{total:8,handed:6,other:2,buyers:5,buy_handed:4,buy_other:1,rev_s:1e6,rev_o:4e6}),
  row('Sale N','',{total:3,never:3,buyers:1,buy_never:1}),
  row('Cũ X','',{is_sale:false,total:2,other:2})],
 totals:{}};
"""


@NODE
def test_pham_vi_va_so_cong(tmp_path):
    r = _node(FAKE + _code() + ROWS + """
const G=hoGroups(d);R.order=G.map(g=>g.key);R.names=G.map(g=>g.name);R.alpha=G[1].rows.map(x=>x.sale);
let sc=hoScope(d,{team:'',sale:''});R.all=[sc.lvl,sc.name,sc.S.total,sc.S.buyers,sc.S.buy_own+sc.S.buy_handed+sc.S.buy_other+sc.S.buy_never,sc.S.ev];
sc=hoScope(d,{team:'t:Alpha',sale:''});R.team=[sc.lvl,sc.name,sc.S.total,sc.rows.length,Math.round(sc.S.share*100)];
sc=hoScope(d,{team:'t:Alpha',sale:'Sale A1'});R.sale=[sc.lvl,sc.name,sc.rows.length,sc.S.own];
sc=hoScope(d,{team:'t:Alpha',sale:'Không còn'});R.sale_mat=sc.lvl;
sc=hoScope(d,{team:'t:Mất',sale:'Sale A1'});R.team_mat=[sc.lvl,sc.name];
sc=hoScope(d,{team:'t:Beta',sale:''});R.mot_nguoi=[sc.lvl,sc.name];                          // team một người: vào thẳng người đó
const d1={team_order:[],rows:[d.rows[0]]};sc=hoScope(d1,{});R.chi_minh=[sc.lvl,sc.name,hoChips(sc)];   // sale chỉ xem của mình
const C=hoChips(hoScope(d,{team:'t:Alpha',sale:''}));R.chips=[(C.match(/class="chip[ "]/g)||[]).length,(C.match(/class="chip on"/g)||[]).length,C.includes('leader'),C.includes('Cả nhóm')];
R.pk=[hoPk({tab:'where',pick:{where:'other'}}),hoPk({tab:'where',pick:{where:'grow'}}),hoPk({tab:'handed',pick:{handed:'pending'}}),hoPk({tab:'dev',pick:{}})];
console.log(JSON.stringify(R));""", tmp_path)
    assert r["order"] == ["t:Beta", "t:Alpha", "none", "other"]               # thứ tự team như Cài đặt → chưa xếp team → tài khoản khác
    assert r["names"] == ["Team Beta", "Team Alpha", "Chưa xếp team", "Tài khoản khác (không phải sale)"]
    assert r["alpha"] == ["Lead A", "Sale A1"]                                 # leader đầu team
    assert r["all"] == ["all", "Toàn công ty", 28, 14, 14, {"grow": 1, "stable": 2, "warn": 1}]   # tài khoản khác không đánh giá
    assert r["team"] == ["team", "Team Alpha", 15, 2, 88]
    assert r["sale"] == ["sale", "Sale A1", 1, 4]
    assert r["sale_mat"] == "team" and r["team_mat"] == ["all", "Toàn công ty"]
    assert r["mot_nguoi"] == ["sale", "Sale B1"]
    assert r["chi_minh"] == ["sale", "Sale A1", ""]                            # không có gì để chọn: không hiện nút
    assert r["chips"] == [8, 2, True, True]                                    # 5 nhóm + 3 trong team (Cả nhóm, 2 người)
    assert r["pk"] == ["other", "", "pending", ""]                             # lát của tab khác: không lọc


@NODE
def test_bieu_do_tron_va_danh_sach(tmp_path):
    r = _node(FAKE + _code() + ROWS + """
const S=hoScope(d,{}).S;
let h=hoDonut('hoC1','Khách đang phụ trách nằm ở đâu',HO_G,S,{pick:'other',unit:'khách'});
R.g=[(h.match(/<li>/g)||[]).length,h.includes('<b>28</b><small>khách</small>'),h.includes('class="mxli on" data-hk="other" aria-pressed="true"'),
  [...h.matchAll(/<b>([\\d.]+)<\\/b><span class="muted hopc">([^<]+)</g)].map(m=>m[1]+'|'+m[2])];
h=hoDonut('hoC2','Khách có mua',HO_B,hoScope(d,{team:'t:Alpha'}).S,{});R.b=[(h.match(/<li>/g)||[]).length,(h.match(/ disabled/g)||[]).length,h.includes('đơn 0 đồng')];
h=hoDonut('hoC2','Khách có mua',HO_B,S,{});R.b0=h.includes('đơn 0 đồng');
h=hoDonut('hoC1','Kết quả',HO_STD,S,{empty:'Không có khách được chia'});R.rong=[h.includes('<canvas'),h.includes('Không có khách được chia')];
h=hoDonut('hoC2','DS',HO_RV,S,{fv:fmtK});R.rv=h.includes('<b>13.0 tr</b>');
let sc=hoScope(d,{});
let L=hoRank(sc,HO_G,x=>x.total,fmt,'');R.rank0=[...L.matchAll(/class="hon"><b>([^<]+)/g)].map(m=>m[1]);R.seg=(L.match(/<i style="width:/g)||[]).length;
L=hoRank(sc,HO_G,x=>x.total,fmt,'other');R.rank=[...L.matchAll(/class="hon"><b>([^<]+)<\\/b>[\\s\\S]*?class="hov">([^<]+)<\\/b><span class="muted hopc">([^<]*)/g)].map(m=>m.slice(1).join('|'));
L=hoRank(hoScope(d,{team:'t:Alpha'}),HO_G,x=>x.total,fmt,'handed');R.rank_team=[...L.matchAll(/data-s="([^"]*)"/g)].map(m=>m[1]);
const ev=hoEvList(d.rows.filter(hoIsSale),'warn');R.ev=[ev.includes('hoev one'),ev.includes('Lead A'),ev.includes('Sale A1'),ev.includes('data-t="t:Alpha"')];
console.log(JSON.stringify(R));""", tmp_path)
    assert r["g"][0] == 4 and r["g"][1] and r["g"][2]
    assert r["g"][3] == ["9|32%", "9|32%", "6|21%", "4|14%"]                    # 4 nhóm cộng đúng 28 khách
    assert r["b"] == [3, 0, False]                                             # team Alpha: không ai chỉ có đơn 0đ → ẩn dòng đó
    assert r["b0"] is True and r["rong"] == [False, True] and r["rv"] is True
    assert r["rank0"] == ["Team Beta", "Team Alpha", "Chưa xếp team", "Tài khoản khác (không phải sale)"]   # chưa chọn lát: giữ thứ tự
    assert r["seg"] == 2 + 4 + 1 + 1                                            # thanh tỉ lệ: chỉ phần > 0
    assert r["rank"] == ["Team Beta|2|25%", "Team Alpha|2|13%", "Tài khoản khác (không phải sale)|2|100%"]  # xếp theo lát, bỏ dòng 0
    assert r["rank_team"] == ["Sale A1"]                                       # trong team: từng người, bấm = xem người đó
    assert r["ev"] == [True, True, False, True]


@NODE
def test_bam_lat_chi_ve_lai_danh_sach(tmp_path):
    r = _node(FAKE + "const chart=()=>{},css=()=>'#000000',gridOpt=()=>({scales:{y:{ticks:{}}}});" + _code() + ROWS + """
hoRender=()=>{renders++};hoList=()=>{lists++};hoMark=p=>{marks.push(p)};globalThis.$=()=>null;
state.hoD=d;state.ho={tab:'where',pick:{dev:'grow'},more:60};
hoPick('other');R.a=[state.ho.pick.where,state.ho.pick.dev,state.ho.more,renders,lists,marks.slice()];
hoPick('other');R.b=[state.ho.pick.where,marks.at(-1)];
hoPick('lạ');R.c=[state.ho.pick.where,marks.at(-1)];                                   // khoá lạ: lưu nhưng không lọc
state.ho.tab='handed';hoPick('pending');R.d=[state.ho.pick.handed,marks.at(-1),renders];
hoGo('t:Alpha','Sale A1');R.e=[state.ho.team,state.ho.sale,renders,state.ho.pick.handed];     // đổi phạm vi: giữ lát đang chọn
globalThis.localStorage={getItem(){throw new Error('chặn')},setItem(){throw new Error('chặn')}};
R.f=[hoDetOpen()];hoDetT({open:true});
const st={};globalThis.localStorage={getItem:k=>st[k]??null,setItem:(k,v)=>{st[k]=v}};
R.g=[hoDetOpen()];hoDetT({open:true});R.g.push(hoDetOpen(),st['crm-ho-bang']);hoDetT({open:false});R.g.push(hoDetOpen());
console.log(JSON.stringify(R));""", tmp_path)
    assert r["a"] == ["other", "grow", 0, 0, 1, ["other"]]                     # lọc theo từng tab, không vẽ lại cả trang
    assert r["b"] == ["", ""]                                                  # bấm lại = bỏ lọc
    assert r["c"] == ["lạ", ""]
    assert r["d"] == ["pending", "pending", 0]
    assert r["e"] == ["t:Alpha", "Sale A1", 1, "pending"]
    assert r["f"] == [False]                                                   # trình duyệt chặn bộ nhớ: thu gọn, không lỗi
    assert r["g"] == [False, True, "1", False]
