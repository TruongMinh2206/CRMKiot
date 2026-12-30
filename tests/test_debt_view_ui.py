"""Tab Công nợ gọn — phần giao diện (Đợt 1). Chạy đúng các hàm cnv… trong index.html bằng Node, trên số máy chủ thật của bộ khách giả
(tests/test_debt_view._seed, hôm nay cố định 23/12/2026, tên giả):
- số khách và tổng của từng chip khớp số trên ô: Tổng nợ, Nợ quá hạn, 4 phần theo số ngày quá hạn, dòng tiền tháng (cộng khớp, Nợ đầu tháng =
  cuối tháng trước, Còn nợ = Tổng nợ), trả trước, đã ngừng mua; dòng Tổng của bảng và thanh "Đang xem" = đúng số vừa bấm; tháng cũ lấy số cuối tháng;
- sắp xếp cột ngày theo ISO, ô trống luôn xuống cuối, đổi lọc vẫn giữ thứ tự;
- state.cnv (chip, nhóm mở, cách sắp) giữ qua loadPage; Gom / Đủ cột nhớ riêng từng tài khoản; #debts?xem=qua-han mở thẳng chip Quá hạn rồi bỏ khỏi địa chỉ (không gán location.hash);
- phạm vi own: mặc định Không gom + chip Còn nợ, sắp theo quá hạn; bảng chỉ có khách của mình."""
import json
import shutil
import subprocess

import pytest

from conftest import add_user, login
from test_debt_view import CUR, PREV, _seed, hom_nay  # noqa: F401  (hom_nay: cố định hôm nay 23/12/2026)
from test_frontend import HTML

NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")


def _line(start):
    a = SRC.index(start)
    return SRC[a:SRC.index("\n", a) + 1]


def _block(start, end):
    a = SRC.index(start)
    b = SRC.index(end, a)
    return SRC[a:SRC.index("\n", b) + 1]


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def _data(c):
    """Số máy chủ cho hai tháng — đúng các lời gọi của debts() (tháng này không có ym: máy chủ tự lấy tháng hiện tại)."""
    g = lambda u: c.get("/api" + u).json()  # noqa: E731
    D = {"d": {CUR: g("/debts?sale="), PREV: g(f"/debts?sale=&ym={PREV}")},
         "r": {CUR: g("/debts/ratio?full=1&sale=&ym="), PREV: g(f"/debts/ratio?full=1&sale=&ym={PREV}")},
         "o": {PREV: g(f"/debts/ratio/customers?all=1&sale=&ym={PREV}")}, "rm": g("/debts/remind?lite=1")}
    assert D["d"][CUR]["ym"] == CUR and D["r"][CUR]["ym"] == CUR and D["d"][CUR]["is_current"]
    return D


# Giả lập trình duyệt tối thiểu: phần tử theo id, địa chỉ, history, localStorage; api() trả số máy chủ đã lấy ở trên (đếm số lần gọi)
FAKE = """const R={};let reps=[],sets=0,calls=[],rmN=0;const L={h:'#debts'};
const _D=Date;globalThis.Date=class extends _D{constructor(...a){if(!a.length)super(2026,11,23,9,0,0);else super(...a)}static now(){return new _D(2026,11,23,9).getTime()}};
globalThis.location={get hash(){return L.h},set hash(v){sets++;L.h=v}};
globalThis.history={replaceState:(s,t,u)=>{reps.push(u);L.h=u}};
const LS={};globalThis.localStorage={getItem:k=>LS[k]??null,setItem:(k,v)=>{LS[k]=String(v)}};
const E={};const el=()=>({innerHTML:'',value:'',dataset:{},className:'',classList:{toggle(){}},setAttribute(){},scrollIntoView(){},focus(){},contains:()=>false});
const $=s=>E[s]||(E[s]=el());
globalThis.document={addEventListener(){},querySelectorAll:()=>[],activeElement:null};
globalThis.window=globalThis;globalThis.requestAnimationFrame=f=>f();globalThis.scrollTo=()=>{};
const state={user:{username:'kt.thu',role:'admin',scope:'all',perms:[]},page:'debts',sale:'',debtYm:''};
const can=()=>true,isMgr=()=>state.user.scope==='all',ic=()=>'',toast=()=>{},topbar=()=>'',bindTopbar=()=>{},debtScParse=()=>({tab:'no'}),debtScUrl=()=>{},
  debtScTabBar=()=>'',debtScLoad=async()=>{},debtRm=()=>{rmN++},debtSheet=()=>{},debtTermsImport=()=>{};let opened=[];const debtDetail=id=>{opened.push(id)};
const api=async(u,o)=>{calls.push(u);const [p,q]=u.split('?'),P=new URLSearchParams(q||''),ym=P.get('ym')||'2026-12';
  const X=p==='/debts'?DATA.d[ym]:p==='/debts/ratio'?DATA.r[ym]:p==='/debts/ratio/customers'?DATA.o[ym]:p==='/debts/remind'?DATA.rm:null;
  if(!X)throw new Error('không có số giả cho '+u);return JSON.parse(JSON.stringify(X))};
async function loadPage(){return debts()}
"""


def _code():
    helpers = "".join(_line(x) for x in ("const fmt=", "const dmy=", "const esc=", "const today=new Date();const iso=", "const evNoAcc=",
                                         "const OVK_LV=", "const DB_K=", "function ddDv("))
    return helpers + _block("async function debts(){", "// ---- hết Công nợ gọn")


# số trên ô (thẻ Sức khoẻ) và tổng của danh sách khi bấm từng chip: n = số khách, s = tổng cột giá trị, rows = số dòng khách trong bảng
SUMS = """const sum=(X,k)=>X.reduce((a,v)=>a+(cnvVal(v,k)||0),0);
function chips(){const out={},l0=state.cnv.lens;for(const L of CNV_L){const D=state.cnvD;if(L.now&&!D.cur)continue;cnvGo(L.k,2);const X=cnvList(),T=E['#cnvTbl'].innerHTML;
  const tot=(T.match(/<tr class="cnv-tot">.*?<\\/tr>/)||[''])[0];
  out[L.k]={n:X.length,s:sum(X,L.k),N:D.N[L.k].n,NS:D.N[L.k].s,tot:tot.includes('Tổng đang hiện · '+fmt(X.length)+' khách'),
    lens:E['#cnvLens'].innerHTML.includes(fmt(X.length)+' khách'),rows:(T.match(/class="cnv-cust/g)||[]).length,sk:X.filter(v=>(D.s2g.get(v.sale)||{}).kind==='skip').length,
    totv:!CNV_F[L.k][1]||tot.includes('title="'+fmt(sum(X,L.k))+' đ"')||Math.abs(sum(X,L.k))<0.5}}
  state.cnv.lens=l0;cnvTbl();return out}
"""


def _over(x):
    return x["o30"] + x["o90"] + x["o90p"]


@NODE
def test_so_tren_o_khop_danh_sach_khi_bam(admin, tmp_path):
    _seed()
    D = _data(admin)
    r = _node(FAKE + f"const DATA={json.dumps(D)};\n" + _code() + SUMS + """
await debts();const D=state.cnvD,N=D.N;R.calls=calls.slice();R.cur=D.cur;R.N={};for(const k in N)R.N[k]=N[k];
R.chips=chips();
R.flow=N.open.s+N.buy.s-N.ret.s-N.paid.s+N.xs.s;R.close=D.V.reduce((a,v)=>a+(v.po?0:Math.max(v.closing,0)),0);
const H=E['#main'].innerHTML;R.tiles={owe:H.includes(cnvK(D.r.total.debt)),over:H.includes(cnvK(cnvOv(D.r.total)))};
R.lensbar=(cnvGo('over'),E['#cnvLens'].innerHTML);R.st=state.cnv.lens;cnvGo('over');R.toggled=state.cnv.lens;
state.debtYm='2026-11';calls=[];await debts();const P=state.cnvD;R.pcalls=calls.slice();R.pcur=P.cur;R.PN={};for(const k in P.N)R.PN[k]=P.N[k];
R.pchips=chips();R.pflow=P.N.open.s+P.N.buy.s-P.N.ret.s-P.N.paid.s+P.N.xs.s;R.pclose=P.V.reduce((a,v)=>a+(v.po?0:Math.max(v.closing,0)),0);
R.pnow=CNV_L.filter(L=>L.now).map(L=>E['#cnvChips'].innerHTML.includes(`data-cnv-k="${L.k}"`));
console.log(JSON.stringify(R));""", tmp_path)
    d, rt = D["d"][CUR], D["r"][CUR]
    # một lần mở trang = 4 lời gọi song song (tháng này không gọi số từng khách cuối tháng)
    assert sorted(x.split("?")[0] for x in r["calls"]) == ["/debts", "/debts/ratio", "/debts/remind"]
    assert any("full=1" in x for x in r["calls"]) and any("lite=1" in x for x in r["calls"]) and r["cur"] is True
    N = r["N"]
    assert (N["owe"]["n"], N["owe"]["s"]) == (d["owing"], d["total"]) and d["total"] == rt["total"]["debt"]
    assert abs(N["over"]["s"] - d["overdue"]) < 0.5 and abs(N["over"]["s"] - _over(rt["total"])) < 0.5
    assert N["over"]["n"] == d["overdue_customers"] == rt["total"]["over_n"]
    for k in ("ok", "o30", "o90", "o90p"):
        assert abs(N[k]["s"] - rt["total"][k]) < 0.5, k
    assert abs(N["ok"]["s"] + N["over"]["s"] - N["owe"]["s"]) < 0.5
    M = d["month"]
    assert abs(N["paid"]["s"] - M["paid"]) < 0.5 and abs(N["buy"]["s"] - M["bought"]) < 0.5 and abs(N["ret"]["s"] - M["returned"]) < 0.5
    assert abs(N["open"]["s"] - rt["prev_total"]["debt"]) < 0.5                       # Nợ đầu tháng = nợ cuối tháng trước
    assert abs(r["flow"] - r["close"]) < 0.5 and abs(r["close"] - rt["total"]["debt"]) < 0.5   # dòng tiền cộng khớp, Còn nợ = Tổng nợ
    assert N["xs"]["s"] > 0                                                           # bộ giả có khách trả dư
    assert (N["pre"]["n"], N["pre"]["s"]) == (d["prepaid"]["n"], d["prepaid"]["v"])
    assert N["risk"]["n"] == d["risk_customers"] and N["soon"]["n"] == sum(1 for x in d["rows"] if x["due_soon"] > 0.5)
    assert N["rest"]["n"] == 1 and N["older"]["n"] == 1 and N["b3"]["n"] == sum(1 for x in d["rows"] if x["b3"] > 0.5)
    # bấm chip nào cũng ra đúng số khách / tổng của chip đó; dòng Tổng và thanh "Đang xem" ghi đúng số đó; mọi khách khớp đều có dòng
    for k, c in r["chips"].items():
        assert c["n"] == c["N"] and abs(c["s"] - c["NS"]) < 0.5, k
        assert c["tot"] and c["lens"] and c["rows"] + c["sk"] == c["n"] and c["totv"], (k, c)   # team Kế toán thu gọn sẵn: có trong Tổng
    assert r["tiles"] == {"owe": True, "over": True}
    assert "khớp ô Nợ quá hạn" in r["lensbar"] and r["st"] == "over" and r["toggled"] == ""   # bấm lại ô đang chọn = bỏ lọc
    # tháng cũ: thêm số cuối tháng từng khách; Tổng nợ / quá hạn / 4 phần = số cuối tháng của /debts/ratio; dòng tiền vẫn cộng khớp
    dp, rp = D["d"][PREV], D["r"][PREV]
    assert any(x.startswith("/debts/ratio/customers?all=1") and "ym=2026-11" in x for x in r["pcalls"]) and r["pcur"] is False
    P = r["PN"]
    assert abs(P["owe"]["s"] - rp["total"]["debt"]) < 0.5 and abs(P["over"]["s"] - _over(rp["total"])) < 0.5
    for k in ("ok", "o30", "o90", "o90p"):
        assert abs(P[k]["s"] - rp["total"][k]) < 0.5, k
    assert abs(P["paid"]["s"] - dp["month"]["paid"]) < 0.5 and abs(P["buy"]["s"] - dp["month"]["bought"]) < 0.5
    assert abs(r["pflow"] - r["pclose"]) < 0.5 and abs(r["pclose"] - rp["total"]["debt"]) < 0.5
    if rp["prev_total"]:
        assert abs(P["open"]["s"] - rp["prev_total"]["debt"]) < 0.5
    for k, c in r["pchips"].items():
        assert c["n"] == c["N"] and abs(c["s"] - c["NS"]) < 0.5 and c["tot"] and c["rows"] + c["sk"] == c["n"], (k, c)
    assert not any(r["pnow"])                                                        # chip "hôm nay" ẩn ở tháng cũ
    assert P["soon"]["n"] == 0 and P["risk"]["n"] == 0 and P["pre"]["n"] == 0


@NODE
def test_sap_xep_ngay_va_giu_thu_tu_khi_doi_loc(admin, tmp_path):
    _seed()
    D = _data(admin)
    r = _node(FAKE + f"const DATA={json.dumps(D)};\n" + _code() + """
await debts();const ids=()=>cnvList().map(v=>v.id),f=k=>cnvList().map(v=>cnvSv(v,k));
cnvGo('all',2);cnvSortBy('last');R.asc=f('last');R.sk=state.cnv.sort;cnvSortBy('last');R.desc=f('last');R.sk2=state.cnv.sort;
cnvSortBy('last');cnvGo('owe',2);R.owe=f('last');R.owe_ids=ids();R.sk3=state.cnv.sort;
cnvGo('all',2);R.all_ids=ids();
cnvOpt('cols','du');cnvSortBy('odate');cnvGo('over',2);R.odate=f('odate');cnvOpt('cols','gon');
state.cnv.sort=null;cnvGo('soon',2);R.soon=cnvList().map(v=>v.next_due);
cnvGo('over',2);R.def=cnvList().map(v=>v.over);
cnvSortBy('name');R.name=cnvList().map(v=>v.na);
console.log(JSON.stringify(R));""", tmp_path)
    def ok_asc(L, rev=False):
        v = [x for x in L if x is not None]
        assert L == v + [None] * (len(L) - len(v)), L                                # ô trống luôn xuống cuối
        assert v == sorted(v, reverse=rev), L
    ok_asc(r["asc"]); ok_asc(r["desc"], rev=True)
    assert r["sk"] == {"k": "last", "d": 1} and r["sk2"] == {"k": "last", "d": -1}  # cột ngày: bấm lần đầu tăng dần, lần sau đảo
    assert any(x is None for x in r["asc"]) and len({x for x in r["asc"] if x}) >= 2
    ok_asc(r["owe"]); assert r["sk3"] == {"k": "last", "d": 1}                     # đổi chip vẫn giữ cách sắp
    assert [i for i in r["all_ids"] if i in set(r["owe_ids"])] == r["owe_ids"]        # cùng thứ tự tương đối giữa hai lọc
    ok_asc(r["odate"])
    ok_asc(r["soon"])                                                                 # Sắp đến hạn: ngày đến hạn gần nhất trước
    assert r["def"] == sorted(r["def"], reverse=True)                                 # mặc định: quá hạn giảm dần
    assert r["name"] == sorted(r["name"])


@NODE
def test_state_cnv_giu_qua_loadpage_va_lien_ket_xem(admin, tmp_path):
    _seed()
    D = _data(admin)
    r = _node(FAKE + f"const DATA={json.dumps(D)};\n" + _code() + """
L.h='#debts?xem=qua-han';await debts();R.xem=[state.cnv.lens,L.h,reps.slice(),sets];
cnvClear();cnvTgl('g:t:Team 1');cnvGo('owe',2);cnvSortBy('last');cnvOpt('cols','du');const S0=state.cnv;
state.debtYm='2026-11';await loadPage();state.debtYm='';await loadPage();
R.keep=[state.cnv===S0,state.cnv.lens,state.cnv.open['g:t:Team 1'],state.cnv.sort,state.cnv.cols,sets];
R.ls=JSON.parse(LS['crm-cnv:kt.thu']);
cnvGo('owe',2);cnvGo('pre',2);R.pre=state.cnv.lens;state.debtYm='2026-11';await loadPage();R.pre_old=state.cnv.lens;   // chip "hôm nay" bỏ ở tháng cũ
state.debtYm='';await loadPage();cnvSaleGo('Sale A');R.sale=[state.cnv.lens,state.cnv.sale,cnvList().every(v=>v.sale==='Sale A'),cnvList().length];
cnvClear();R.clear=[state.cnv.lens,state.cnv.sale,cnvFiltering()];
R.tbl=E['#cnvTbl'].innerHTML;
cnvCust(1);R.from=window._debtFrom;R.opened=opened.slice();
cnvOpt('group','team');state.cnv=null;state.user={username:'sc.own',role:'sale',scope:'own',perms:[]};await debts();R.own=[state.cnv.group,state.cnv.lens,state.cnv.sort];
console.log(JSON.stringify(R));""", tmp_path)
    assert r["xem"][0] == "over" and r["xem"][1] == "#debts" and r["xem"][3] == 0     # mở thẳng chip Quá hạn, bỏ ?xem= bằng replaceState
    assert r["keep"] == [True, "owe", True, {"k": "last", "d": 1}, "du", 0]
    assert r["ls"] == {"cols": "du"}                                    # chỉ nhớ lựa chọn đã bấm, riêng từng tài khoản (localStorage 'crm-cnv:<tài khoản>')
    assert r["pre"] == "pre" and r["pre_old"] == ""
    assert r["sale"][:3] == ["over", "Sale A", True] and r["sale"][3] >= 1
    assert r["clear"] == ["", "", False]
    T = r["tbl"]                                                                      # không lọc: chỉ dòng team / sale, đúng thứ tự máy chủ
    # thứ tự team theo team_order (vị trí team: Team 2 = 0, Team 1 = 1) → Chưa xếp team → team Kế toán (không chấm) → Chưa có sale phụ trách
    assert [t["key"] for t in D["r"][CUR]["teams"]][:2] == ["t:Team 2", "t:Team 1"]
    assert T.index("Team 2") < T.index("Team 1") < T.index("Chưa xếp team") < T.index("Kế toán") < T.index("Chưa có sale phụ trách")
    assert T.count('class="cnv-team') == len(D["r"][CUR]["teams"]) and "không xếp nhãn" in T
    assert 'class="cnv-cust' not in T and "0000000000" not in T                       # không hiện SĐT
    assert r["opened"] == [1] and "Team 1" in r["from"] and "Sale A" in r["from"]
    assert r["own"] == ["flat", "owe", {"k": "over", "d": -1}]


@NODE
def test_pham_vi_own_chi_khach_cua_minh(client, tmp_path):
    _seed()
    add_user("sc.ui", role="sale", dept="SALE", sale_name="Sale A")
    D = _data(login(client, "sc.ui"))
    r = _node(FAKE + f"const DATA={json.dumps(D)};\n" + _code() + """
state.user={role:'sale',scope:'own',perms:[]};await debts();const D=state.cnvD;
R.sales=[...new Set(D.V.map(v=>v.sale))];R.owe=[D.N.owe.n,D.N.owe.s];R.list=cnvList().length;R.tbl=E['#cnvTbl'].innerHTML;R.main=E['#main'].innerHTML;
console.log(JSON.stringify(R));""", tmp_path)
    rt = D["r"][CUR]
    assert r["sales"] == ["Sale A"] and r["owe"][1] == rt["total"]["debt"] and r["list"] == r["owe"][0]
    assert "Tổng đang hiện" in r["tbl"] and 'class="cnv-team' not in r["tbl"]        # Không gom: danh sách khách, không có dòng team
    assert "Khách cần đòi trước" in r["main"] and "Nợ xấu đi:" not in r["main"]
    assert "⚙ Cài đặt công nợ" not in r["main"] and "Nhắc công nợ tự động" not in r["main"]   # chỉ kế toán / quản lý thấy khối cài đặt


def test_lien_ket_tong_quan_va_so_tay():
    """Tổng quan → "Xem tất cả ở trang Công nợ" mở thẳng chip Quá hạn; khối dùng chung với Tổng quan còn nguyên; trợ lý chỉ đường theo bố cục mới."""
    from app import ai_view
    top = SRC[SRC.index("function ovkDebtTop(){"):SRC.index("function ovkDebtTop(){") + 3000]
    assert 'href="#debts?xem=qua-han"' in top and "'qua-han':'over'" in SRC
    for name in ("function debtDash(", "function debtDashRows(", "function debtDashSale(", "function debtDashCust(", "const DB_K=", "const DD="):
        assert SRC.count(name) == 1, name
    body = _block("async function debts(){", "// ---- hết Công nợ gọn")
    assert "debtDash(" not in body and "sortable(" not in body and "chart(" not in body and "fmtK(" not in body
    assert "Sức khoẻ công nợ" in ai_view.SO_TAY and "⚙ Cài đặt công nợ" in ai_view.SO_TAY


@NODE
def test_du_cot_dong_sale_khop_tong_no(admin, tmp_path):
    """Đủ cột: dòng sale / team cộng Nợ đầu tháng / Còn nợ cuối tháng theo phần dương (khách trả dư không trừ vào) — Còn nợ cuối tháng = Tổng nợ
    của chính dòng đó, Σ Nợ đầu tháng các team = ô Nợ đầu tháng (= cuối tháng trước); dòng Tổng cũng vậy; khách trả dư ghi "dư …"."""
    _seed()
    D = _data(admin)
    r = _node(FAKE + f"const DATA={json.dumps(D)};\n" + _code() + """
const td=h=>h.match(/<td[^>]*>.*?<\\/td>/g),one=()=>{const D=state.cnvD,C=cnvCols(null,false),ci=k=>C.findIndex(c=>c.k===k),S=[],G=[];
  for(const x of D.r.rows){const T=td(cnvRowS(x,C,false,null)),a=D.A.get(x.sale)||{};
    S.push({sale:x.sale,debt:x.debt,prev:x.prev_debt,A:a,close:T[ci('close')].includes('>'+fmt(x.debt)+'<')||x.debt<0.5,flow:(a.opening||0)+(a.bought||0)-(a.returned||0)-(a.paid||0)+(a.xs||0)-(a.closing||0)})}
  for(const g of D.G){const o=g.sales.reduce((s,x)=>s+((D.A.get(x.sale)||{}).opening||0),0),T=td(cnvRowG(g,C,false,null,false));G.push({k:g.key,open:o,okr:o<0.5||T[ci('open')].includes('>'+fmt(o)+'<')})}
  return {S,G,prev:D.r.prev_total?D.r.prev_total.debt:null,total:D.r.total.debt}};
await debts();cnvOpt('cols','du');R.cur=one();
cnvGo('xs',2);const T=E['#cnvTbl'].innerHTML;R.xs=[T.match(/<tr class="cnv-tot">.*?<\\/tr>/)[0],T.includes('>dư '),cnvList().map(v=>[v.opening,v.closing])];
state.debtYm='2026-11';await debts();R.old=one();console.log(JSON.stringify(R));""", tmp_path)
    for m in ("cur", "old"):
        X = r[m]
        for x in X["S"]:
            if x["A"]:
                assert abs(x["A"]["closing"] - x["debt"]) < 0.5, (m, x)                 # Còn nợ cuối tháng = Tổng nợ của dòng sale
                assert abs(x["A"]["opening"] - x["prev"]) < 0.5, (m, x)                 # Nợ đầu tháng = cuối tháng trước của sale
                assert abs(x["flow"]) < 0.5, (m, x)                                     # Nợ đầu + Mua − Trả − Thu + trả dư = Còn nợ
            assert x["close"], (m, x)
        if X["prev"] is not None:
            assert abs(sum(g["open"] for g in X["G"]) - X["prev"]) < 0.5, m            # Σ dòng team = ô Nợ đầu tháng
        assert all(g["okr"] for g in X["G"]), m
    b = {x["sale"]: x for x in r["cur"]["S"]}["Sale B"]                                 # khách 12 trả dư: cộng thô sẽ ra 0
    assert b["A"]["closing"] == 1e6 and b["debt"] == 1e6
    tot, du, rows = r["xs"]
    assert du and any(c < 0 for _, c in rows)                                           # khách trả dư: ô ghi "dư …"
    assert ">-" not in tot and "−" not in tot                                           # dòng Tổng không cộng số âm vào Nợ đầu / Còn nợ


@NODE
def test_bam_so_ra_dung_danh_sach(admin, tmp_path):
    """Những chỗ bấm dễ ra số lệch / bảng trống: Sắp đến hạn sắp theo ngày đến hạn; cột đang sắp bị ẩn thì về cách sắp mặc định; tên team / sale
    trong Kết luận; bảng về đầu khi đổi lọc; ô Nợ / doanh số; nhóm Kế toán thu gọn sẵn; Kết luận ① luôn đầu; chân bảng; 6 tháng ở tháng cũ."""
    _seed()
    D = _data(admin)
    r = _node(FAKE + f"const DATA={json.dumps(D)};\n" + _code() + """
const T=()=>E['#cnvTbl'].innerHTML,sorted=()=>(T().match(/<th[^>]*cnv-sorted[^>]*>.*?<\\/th>/)||[''])[0];
await debts();const D=state.cnvD;R.pc=[cnvPc(0.31),cnvPc(0.2434)];
// Sắp đến hạn: ngày đến hạn gần nhất trước (khách 1 đang quá hạn, đến hạn sau khách 5)
const a=D.V.find(v=>v.id===1),b=D.V.find(v=>v.id===5);a.next_due='2026-12-29';b.next_due='2026-12-24';
cnvGo('soon',2);R.soon=cnvList().map(v=>v.id);R.soonh=sorted();cnvSortBy('st');R.soon2=[state.cnv.sort,cnvList().map(v=>v.id)];
// ô Nợ / doanh số rồi bấm chip khác: không còn sắp ngầm theo cột Nợ / DS đã ẩn
cnvClear();cnvRatioGo();R.ratio=[state.cnv.sort,E['#cnvLens'].innerHTML];cnvGo('over',2);R.after=[state.cnv.sort,sorted(),cnvList().map(v=>v.over)];
// tên team trong Kết luận (gom theo team): chỉ khách quá hạn của team, dòng Tổng = quá hạn của team
cnvTeamGo('t:Team 1');const tx=D.G.find(g=>g.key==='t:Team 1').x;R.team=[state.cnv.team,cnvList().every(v=>D.s2g.get(v.sale).key==='t:Team 1'),cnvList().reduce((s,v)=>s+v.over,0),cnvOv(tx),E['#cnvLens'].innerHTML,(T().match(/(\\d+) sale không có khách/)||[])[1]||null];
// tên sale đã hết quá hạn (Nợ tốt lên): không ra bảng trống
cnvSaleGo('Sale D');R.saleD=[state.cnv.lens,state.cnv.note,cnvList().map(v=>v.id),T().includes('cnv-sale sel'),T().includes('sale không có khách')];
cnvSaleGo('Sale B');R.saleB=[state.cnv.lens,cnvList().map(v=>v.id)];cnvSaleGo('Sale A');R.saleA=[state.cnv.lens,state.cnv.note];
// đổi lọc / ô tìm / cách gom: bảng về đầu; mở / đóng một dòng: giữ chỗ
const W=E['#cnvTW'];W.scrollTop=1500;cnvGo('owe',2);R.st=[W.scrollTop];W.scrollTop=900;cnvTgl('g:t:Team 1');R.st.push(W.scrollTop);
cnvSearch('Khách');await new Promise(f=>setTimeout(f,250));R.st.push(W.scrollTop);
// Kế toán / Khác thu gọn sẵn cả khi lọc (vẫn tính trong dòng Tổng); nút "Xem khách" của team đó thì mở
cnvClear();cnvGo('owe',2);R.kt=[/data-k="g:s:Kế toán"[^>]*aria-expanded="false"/.test(T()),T().includes('data-id="10"')];cnvTeamF('s:Kế toán');R.kt.push(T().includes('data-id="10"'));
cnvGo('clear',2);R.clear=E['#cnvLens'].innerHTML;
cnvClear();cnvOpt('group','flat');R.flat=E['#cnvLens'].innerHTML;cnvRatioGo();R.flatr=[state.cnv.group,JSON.parse(LS['crm-cnv:kt.thu']).group];cnvClear();
R.concl=cnvConcl().match(/<li[^>]*>.*?<\\/li>/g);
cnvCust(1,'Kết luận nhanh');R.from=window._debtFrom;
D.rm={on:true,started:true,from:'2026-12-01',can_edit:false,last:{at:'2026-12-23T08:00:00'}};R.foot=[cnvFoot(null,0)];
D.rm={on:true,started:true,from:'2026-12-01',can_edit:true,last:{at:'2026-12-23T08:00:00',created:3,closed:1}};R.foot.push(cnvFoot(null,0));
// tháng cũ: 6 tháng vẫn tính tới tháng này, viền tháng đang xem
state.debtYm='2026-11';await debts();R.six=cnvSix();R.lastH=cnvCols(null,false).find(c=>c.k==='last').h;
console.log(JSON.stringify(R));""", tmp_path)
    assert r["pc"] == ["31,0%", "24,3%"]
    assert r["soon"] == [5, 1] and "Tình trạng hạn" in r["soonh"] and "▲" in r["soonh"]
    assert r["soon2"] == [{"k": "nd", "d": -1}, [1, 5]]                                 # bấm cột Tình trạng hạn: đảo chiều
    assert r["ratio"][0] == {"k": "ratio", "d": -1} and "Nợ / doanh số theo sale" in r["ratio"][1] and "Bỏ lọc" in r["ratio"][1]
    sk, th, ov = r["after"]
    assert sk is None and "▼" in th and ov == sorted(ov, reverse=True)
    tm, inteam, s, tx, lens, hid = r["team"]
    assert tm == "t:Team 1" and inteam and abs(s - tx) < 0.5 and "Team 1" in lens
    assert hid == "1"                                                                   # chỉ đếm sale trong team đó (Sale B hết quá hạn)
    lens, note, ids, sel, hid = r["saleD"]
    assert lens == "" and ids == [9] and sel and not hid and "Sale D không còn nợ quá hạn" in note and "6 tr" in note
    assert r["saleB"][0] == "owe" and set(r["saleB"][1]) == {3}
    assert r["saleA"] == ["over", ""]
    assert r["st"] == [0, 900, 0]
    assert r["kt"] == [True, False, True]
    assert "nợ đầu tháng" in r["clear"] and "tổng nợ 0" not in r["clear"]
    assert "Đang hiện mọi khách" in r["flat"] and "dòng sale" not in r["flat"]
    assert r["flatr"] == ["team", "flat"]                                               # Nợ / DS tạm gom theo team, không lưu
    C = r["concl"]
    assert "Nợ quá hạn" in C[0] and len(C) <= 5 and any("chưa có sale phụ trách" in x for x in C)
    assert r["from"].startswith("Kết luận nhanh")
    assert "tạo" not in r["foot"][0] and "lần chạy 08:00" in r["foot"][0]               # sale / trưởng nhóm: không có số toàn công ty
    assert "tạo 3, đóng 1 việc" in r["foot"][1]
    six = r["six"]
    assert "<span>T12</span>" in six and "<b>T11</b>" in six and "cnvYm('')" in six
    assert r["lastH"].endswith("(tới hôm nay)")


@NODE
def test_khoi_nhac_no_chi_tai_khi_hien(admin, tmp_path):
    """Khối ⚙ Cài đặt để mở sẵn (nhớ ở localStorage) mà còn khuất: mở trang không gọi debtRm (GET /debts/remind tính công nợ cả công ty);
    hiện ra màn hình mới tải, một lần. Trình duyệt không có IntersectionObserver thì tải ngay như cũ."""
    _seed()
    D = _data(admin)
    r = _node(FAKE + f"const DATA={json.dumps(D)};\n" + _code() + """
const IO=[];globalThis.IntersectionObserver=class{constructor(f){this.f=f;IO.push(this)}observe(e){this.e=e}disconnect(){this.off=1}};
LS['crm-cnv:kt.thu']=JSON.stringify({set:1});await debts();R.a=[rmN,IO.length>0];
E['#dRemind'].isConnected=true;IO[IO.length-1].f([{isIntersecting:true}]);R.b=rmN;cnvSetTgl(true);R.c=rmN;
delete globalThis.IntersectionObserver;delete E['#dRemind'];await debts();R.d=rmN;
console.log(JSON.stringify(R));""", tmp_path)
    assert r["a"] == [0, True] and r["b"] == 1 and r["c"] == 1 and r["d"] == 2


@NODE
def test_cnvk_lam_tron_nhu_may_chu(tmp_path):
    """cnvK (trang) và reports._vnd (câu lý do nhãn của máy chủ) ghi cùng một số tiền giống nhau, kể cả số đúng giữa hai mức (12,25 tr)."""
    from app import reports
    V = [0, 1, 499, 500, 999.4, 999.5, 1500, 2500, 12.25e6, 12.35e6, 100.5e6, 99.95e6, 99.94e6, 999.5e3, 999.49e3, 999.5e6, 1.005e9, 2.125e9,
         12345678900, 3456789012, -3e6, -12.25e6, 850e3, 7.105e6, 30e3, 87.85e6]
    js = _node(_block("const cnvK=", "return (n<0") + f"console.log(JSON.stringify({json.dumps(V)}.map(cnvK)));", tmp_path)
    assert js == [reports._vnd(v) for v in V]
    assert reports._vnd(12.25e6) == "12,3 tr" and reports._vnd(100.5e6) == "101 tr" and reports._vnd(2.125e9) == "2,13 tỷ"
