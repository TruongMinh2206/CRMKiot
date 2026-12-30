"""Không tự tải lại trang + chu kỳ đồng bộ KiotViet chọn ở Cài đặt.
- Máy chủ: lượt ngắn (5–15 phút) chỉ lấy khách / hoá đơn / đơn / phiếu thu 2 ngày; phần nặng (toàn bộ hàng hoá + tồn kho, sổ quỹ, Base,
  gán lại sale từ bản sao) tối đa 30 phút / lần như trước; chỉ báo "có số liệu mới" khi số thật sự đổi.
- Giao diện (chạy đúng các hàm trong index.html bằng Node): có bản mới / đồng bộ xong thì chỉ hiện nút nhỏ, không bao giờ tự vẽ lại /
  tải lại khi đang làm việc; bản mới nạp ở lần chuyển sang trang khác; chỉ trang xem số (Tổng quan, Bảng doanh số) tự áp dụng khi để yên ≥ 10 phút."""
import json
import shutil
import subprocess
import time
from datetime import date

import pytest

from app import backup, config, db, live, sync

from conftest import add_user, login
from test_frontend import HTML


def test_chon_chu_ky_dong_bo(admin, client):
    assert sync.interval() == max(5, config.SYNC_INTERVAL_MIN)            # chưa chọn: theo biến môi trường
    r = admin.post("/api/settings/sync_interval", json={"minutes": 5})
    assert r.status_code == 200 and r.json()["interval"] == 5 and db.get_meta("sync_minutes") == "5"
    s = admin.get("/api/status").json()
    assert s["interval"] == 5 and s["interval_choices"] == [5, 10, 15, 30, 60]
    assert admin.post("/api/settings/sync_interval", json={"minutes": 7}).status_code == 400
    assert admin.post("/api/settings/sync_interval", json={"minutes": "x"}).status_code == 400
    assert admin.post("/api/settings/sync_interval", json=[5]).status_code == 400
    add_user("sale.si", role="sale", dept="SALE", sale_name="Sale S")
    login(client, "sale.si")
    assert client.post("/api/settings/sync_interval", json={"minutes": 60}).status_code == 403
    assert sorted(client.get("/api/status?lite=1").json()) == ["last_sync", "sync"]   # thanh đồng bộ hỏi mỗi 3 giây: không đếm bảng
    db.set_meta("sync_minutes", "abc")
    assert sync.interval() == max(5, config.SYNC_INTERVAL_MIN)


class _Kiot:
    calls = []

    def branches(self):
        return [{"id": 1, "branchName": "CN 1"}]

    def users(self):
        return []

    def customers(self, frm=None):
        _Kiot.calls.append("customers")
        return []

    def products(self, frm=None):
        _Kiot.calls.append("products")
        return [{"id": 1, "code": "SP1", "name": "SP 1", "inventories": [{"branchId": 1, "branchName": "CN 1", "onHand": 5, "cost": 10}]}]


def test_luot_ngan_chi_lay_phan_thay_doi(client, monkeypatch):
    calls = _Kiot.calls = []
    monkeypatch.setattr(sync, "KiotClient", _Kiot)
    for f in ("_sync_invoices", "_sync_orders"):
        monkeypatch.setattr(sync, f, lambda k, _f=f, **kw: calls.append(_f) or 0)
    monkeypatch.setattr(sync, "_sync_returns", lambda k, **kw: 0)
    monkeypatch.setattr(sync, "_sync_cashflow", lambda k, days=40: calls.append(f"cashflow{days}"))
    monkeypatch.setattr(sync, "_sync_cashbook", lambda k: calls.append("cashbook"))
    monkeypatch.setattr(backup, "restore_customer_manual", lambda: calls.append("restore"))
    monkeypatch.setattr(sync, "_heavy_at", [0.0])
    monkeypatch.setattr(sync, "_last_fp", [None])
    for k, v in (("last_sync", "2026-12-24T08:00:00"), ("verified_v1", "1"), ("returns_filled", "1")):
        db.set_meta(k, v)
    HEAVY = {"products", "cashflow40", "cashbook", "restore"}

    def run(**kw):
        calls.clear()
        r = sync.sync_all(**kw)
        assert r["ok"], r
        return set(calls), r, db.one("SELECT message FROM sync_log ORDER BY id DESC LIMIT 1")["message"]

    got, r, msg = run(light=True)                       # lượt đầu sau khởi động: đủ phần nặng
    assert HEAVY <= got and r["products"] == 1 and msg == "OK"
    assert live._events[-1]["data"]["fresh"] is True and db.get_meta("stock_at")
    stock_at = db.get_meta("stock_at")
    got, r, msg = run(light=True)                       # 5 phút sau: chỉ khách / hoá đơn / đơn / phiếu thu 2 ngày
    assert not HEAVY & got and {"customers", "_sync_invoices", "_sync_orders", "cashflow2"} <= got
    assert r["products"] == 0 and "lượt nhanh" in msg and db.get_meta("stock_at") == stock_at
    assert db.one("SELECT on_hand FROM product_stock WHERE product_id=1")["on_hand"] == 5      # tồn kho giữ nguyên, không bị xoá
    assert live._events[-1]["area"] == "kiot" and live._events[-1]["data"]["fresh"] is False   # không có số nào đổi: không báo
    with db.cursor() as con:
        con.execute("INSERT INTO invoices(id,code,status,modified_date) VALUES(9,'HD9',1,'2026-12-24 08:03:00')")
    run(light=True)
    assert live._events[-1]["data"]["fresh"] is True                                           # có hoá đơn mới: báo
    got, _, msg = run()                                 # bấm "Đồng bộ ngay": luôn đủ
    assert HEAVY <= got and msg == "OK"
    sync._heavy_at[0] = time.monotonic() - 25 * 60      # lượt đủ gần nhất bắt đầu 25 phút trước: vẫn lượt nhanh
    got, _, _ = run(light=True)
    assert not HEAVY & got
    sync._heavy_at[0] = time.monotonic() - 30 * 60      # tròn 30 phút: lượt nặng
    got, _, _ = run(light=True)
    assert HEAVY <= got


def test_lich_su_dong_bo_chi_giu_3000_lan(client, monkeypatch):
    with db.cursor() as con:
        con.execute("""INSERT INTO sync_log(started,finished,ok,message) WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x<3010)
                       SELECT 'x','x',1,'OK' FROM c""")

    def no_net():
        raise RuntimeError("không có mạng")
    monkeypatch.setattr(sync, "KiotClient", no_net)
    assert not sync.sync_all()["ok"]
    assert db.one("SELECT COUNT(*) n FROM sync_log")["n"] == 3000


def test_kiem_tra_va_du_lieu_khong_chay_chong_dong_bo(admin, monkeypatch):
    monkeypatch.setattr(sync, "verify_and_repair", lambda: {"ok": True})
    monkeypatch.setattr(sync, "reapply_sales", lambda: None)
    assert sync._lock.acquire(blocking=False)
    try:
        assert admin.post("/api/verify").json()["ok"] is False             # đang đồng bộ: không chạy chồng
    finally:
        sync._lock.release()
    assert admin.post("/api/verify").json()["ok"] is True
    for _ in range(100):                                                 # chạy nền xong thì nhả khoá
        if sync._lock.acquire(blocking=False):
            sync._lock.release()
            break
        time.sleep(0.02)
    else:
        pytest.fail("kiểm tra & vá xong mà vẫn giữ khoá đồng bộ")
    assert not sync.state["running"]


# ---------------------------------------------------------------- giao diện (Node)
NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")


def _block(start, end):
    a = SRC.index(start)
    return SRC[a:SRC.index(end, a) + len(end)]


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


FAKE = """let T=1e12,reloads=0,refreshes=0,keep=null,MODAL=false;const R={};Date.now=()=>T;const D={};
class El{constructor(){this.dataset={};this.span={textContent:''}}set innerHTML(v){}querySelector(s){return s==='span'?this.span:null}remove(){delete D[this.id]}}
globalThis.document={hidden:false,activeElement:null,getElementById:id=>D[id]||null,querySelector:s=>MODAL&&s.includes('#modal.open')?{}:null,
  createElement:()=>new El(),body:{appendChild:e=>{D[e.id]=e}},addEventListener(){}};
globalThis.addEventListener=()=>{};globalThis.setInterval=()=>0;globalThis.scrollY=420;
globalThis.sessionStorage={setItem:(k,v)=>{keep=JSON.parse(v)}};globalThis.location={hash:'#kpi',reload:()=>{reloads++}};
const ic=()=>'',toast=()=>{};async function liveRefresh(){refreshes++}
const iso=d=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
const state={user:{username:'a'},page:'kpi',from:'2026-11-01',to:'2026-11-30',sale:'Sale B'};const KEEP_DEF='2026-12-01|2026-12-24';
const LIVE={};const LIVE_PAGES={kiot:['overview','kpi','products']};const chip=()=>D.liveChip?D.liveChip.span.textContent:null;
"""


@NODE
def test_giao_dien_khong_tu_tai_lai_khi_dang_lam(tmp_path):
    code = _block("// Máy chủ vừa triển khai bản mới", "setInterval(liveTick,30000);")
    r = _node(FAKE + _block("const wfTkTxt=", "\n") + "".join(_block(x, "\n") + "\n" for x in ("const evLines=", "const wfFlLines=", "const wfFePics=", "const wfFeKey=", "const wfFlDirty=")) + code + """
appVer('v1');appVer('v2');R.reload_ngay=reloads;R.nut=chip();            // bản mới khi đang làm việc: chỉ hiện nút
T+=11*60e3;liveTick();R.reload_kpi_de_yen=reloads;                        // trang không phải trang xem số: để yên bao lâu cũng không tự tải lại
liveChip(false);R.nut_con=chip();                                         // chuyển trang (loadPage) không xoá nút bản mới
kvFresh({fresh:true});R.nut_ver_giu=chip();R.pend=LIVE.pend;              // số liệu mới không đè nút bản mới (ghi nhận để cập nhật sau)
state.page='overview';location.hash='#overview';LIVE.act=T-60e3;liveTick();R.reload_vua_thao_tac=reloads;
MODAL=true;T+=11*60e3;liveTick();R.reload_modal=reloads;MODAL=false;     // để yên 11 phút nhưng đang mở bảng nhập
D.aiP={hidden:false};R.nav_ai=appCanReload(true);delete D.aiP;R.nav_ok=appCanReload(true);
state.wf={upN:1,tkDr:{}};R.nav_upload=appCanReload(true);state.wf={upN:0,tkDr:{5:{cmt:'ghi chú'}}};R.nav_draft=appCanReload(true);
state.wf={upN:0,tkDr:{},fe:{guide:'đang gõ',k0:wfFeKey({guide:''}),short:'a',s0:'a'}};R.nav_guide=appCanReload(true);delete state.wf;
LIVE.typed=T-20*60e3;R.idle_typed=appCanReload();LIVE.typed=0;           // đã gõ trong trang (dù lâu rồi): chờ tới lúc chuyển trang
liveTick();R.reload_ranh=reloads;R.keep=keep;                             // trang xem số, không ai đụng tới ≥ 10 phút: nạp bản mới, giữ bộ lọc + chỗ cuộn
delete D.liveChip;LIVE.newVer=null;LIVE.pend=0;reloads=0;LIVE.act=T;state.page='kpi';
kvFresh({invoices:3,orders:1,customers:2,products:120,fresh:false});R.khong_moi=chip();   // tải lại phần chồng 10 phút, không số nào đổi: không hiện nút
state.page='timesheet';kvFresh({fresh:true});R.trang_khac=chip();          // trang không có số KiotViet
state.page='products';kvFresh({fresh:false,products:120});R.hang_hoa=chip();delete D.liveChip;   // trang Hàng hoá: lượt đủ có tải lại tồn kho
state.page='kpi';kvFresh({fresh:true});R.co_moi=chip();
document.hidden=true;T+=11*60e3;liveTick();R.refresh_kpi=refreshes;        // trang KPI (có bộ lọc, ô nhập): tab ẩn / để yên vẫn chỉ hiện nút
state.page='overview';LIVE.typed=T;liveTick();R.refresh_go_do=refreshes;   // đã gõ / tích trong trang: chờ chuyển trang
LIVE.typed=0;state.pkCam={};liveTick();R.refresh_camera=refreshes;delete state.pkCam;   // đang bật camera quét mã: không vẽ lại
liveTick();R.refresh_tong_quan=refreshes;R.nut_sau=chip();                 // Tổng quan để yên ≥ 10 phút: cập nhật tại chỗ, bỏ nút
delete D.liveChip;LIVE.day='2000-01-01';state.from='2000-01-01';state.to='2000-01-01';liveDay();R.ngay=[state.from,state.to,chip()];
console.log(JSON.stringify(R));""", tmp_path)
    ver, kv = "CRM có bản mới · bấm để tải lại", "Có số liệu KiotViet mới · bấm để xem"
    assert (r["reload_ngay"], r["nut"], r["reload_kpi_de_yen"], r["nut_con"], r["nut_ver_giu"], r["pend"]) == (0, ver, 0, ver, ver, 1)
    assert (r["reload_vua_thao_tac"], r["reload_modal"], r["nav_ai"], r["nav_ok"]) == (0, 0, False, True)
    assert (r["nav_upload"], r["nav_draft"], r["nav_guide"], r["idle_typed"], r["reload_ranh"]) == (False, False, False, False, 1)
    assert {k: r["keep"][k] for k in ("custom", "from", "to", "sale", "y", "h")} == {
        "custom": True, "from": "2026-11-01", "to": "2026-11-30", "sale": "Sale B", "y": 420, "h": "#overview"}
    assert (r["khong_moi"], r["trang_khac"], r["hang_hoa"], r["co_moi"]) == (None, None, kv, kv)
    assert (r["refresh_kpi"], r["refresh_go_do"], r["refresh_camera"], r["refresh_tong_quan"], r["nut_sau"]) == (0, 0, 0, 1, None)
    today = date.today().isoformat()
    assert r["ngay"] == [today[:8] + "01", today, "Đã sang ngày mới · bấm để xem số hôm nay"]   # mở qua đêm (sang tháng): khoảng "tới hôm nay" theo ngày mới


@NODE
def test_nap_ban_moi_giu_bo_loc_va_cho_cuon(tmp_path):
    code = _block("// Vừa tự nạp bản mới (appReload)", "}catch(e){}})();")
    js = """let T=1e12;Date.now=()=>T;const S={};globalThis.sessionStorage={getItem:k=>S[k]??null,removeItem:k=>{delete S[k]}};
globalThis.location={hash:'#kpi'};const R={};
const mk=()=>({user:null,page:'overview',from:'2026-12-01',to:'2026-12-24',sale:''});
S['crm-keep']=JSON.stringify({t:T-60e3,custom:true,from:'2026-11-01',to:'2026-11-30',sale:'Sale B',y:420,h:'#kpi'});
{const state=mk();CODE;R.vua=state;R.con=S['crm-keep']??null}
S['crm-keep']=JSON.stringify({t:T-60e3,custom:false,from:'2026-12-01',to:'2026-12-23',sale:'Sale B',y:0,h:'#kpi'});
{const state=mk();CODE;R.mac_dinh=state}
S['crm-keep']=JSON.stringify({t:T-10*60e3,custom:true,from:'2026-11-01',to:'2026-11-30',sale:'Sale B',y:420,h:'#kpi'});
{const state=mk();CODE;R.cu=state}
console.log(JSON.stringify(R));""".replace("CODE", code)
    r = _node(js, tmp_path)
    assert (r["vua"]["from"], r["vua"]["to"], r["vua"]["sale"], r["vua"]["_keepY"], r["con"]) == ("2026-11-01", "2026-11-30", "Sale B", 420, None)
    assert (r["mac_dinh"]["to"], r["mac_dinh"]["sale"], "_keepY" in r["mac_dinh"]) == ("2026-12-24", "Sale B", False)   # khoảng mặc định: theo ngày mới
    assert (r["cu"]["from"], r["cu"]["sale"]) == ("2026-12-01", "")                  # dấu cũ (> 5 phút): không dùng


@NODE
def test_dong_bo_xong_khong_ve_lai_trang(tmp_path):
    code = _block("async function refreshSync(){", "if(busy)setTimeout(refreshSync,3000)}catch{}}")
    r = _node("""let loads=0,kv=0,refreshes=0,SAFE=true,Q=[];const R={};
async function api(p){return p.startsWith('/status')?Q.shift():['Sale A']}
const $=s=>s==='#syncbar'?{set innerHTML(v){}}:null,esc=s=>s,dmy=s=>s;globalThis.setTimeout=()=>0;
function loadPage(){loads++}function kvFresh(){kv++}async function liveRefresh(){refreshes++}function liveSafe(){return SAFE}
const state={page:'overview'};const run=async L=>{Q=L;await refreshSync();await refreshSync()};
""" + code + """
await run([{sync:{running:true}},{sync:{running:false},last_sync:'2026-12-24T10:00:00'}]);R.dong_bo=[loads,kv,refreshes];   // đồng bộ xong: không vẽ lại (đã có sự kiện 'kiot')
await run([{sync:{running:false,reapplying:true}},{sync:{running:false}}]);R.tinh_lai=[loads,kv,refreshes];   // tính lại sale xong: hiện nút
state.page='settings';await run([{sync:{running:true}},{sync:{running:false}}]);R.cai_dat=[loads,kv,refreshes];   // Cài đặt: cập nhật tại chỗ
SAFE=false;await run([{sync:{running:true}},{sync:{running:false}}]);R.cai_dat_sua_do=[loads,kv,refreshes];   // đang sửa dở: để yên
console.log(JSON.stringify(R));""", tmp_path)
    assert r == {"dong_bo": [0, 0, 0], "tinh_lai": [0, 1, 0], "cai_dat": [0, 1, 1], "cai_dat_sua_do": [0, 1, 1]}


@NODE
def test_ban_moi_nap_khi_chuyen_sang_trang_khac(tmp_path):
    r = _node("""const R={};let reloads=0,renders=0,wfgo=0,CAN=true,H;globalThis.window={addEventListener:(t,f)=>{if(t==='hashchange')H=f}};
globalThis.location={hash:'#workflow'};const state={user:{},page:'workflow',wf:{}};const LIVE={newVer:'v2'};
const $=()=>({});function pkStopCam(){}function render(){renders++}function wfHashGo(){wfgo++}function appCanReload(){return CAN}function appReload(){reloads++}
""" + _block("const hashPage=", "\n") + _block("window.addEventListener('hashchange'", "\n") + """
location.hash='#workflow?t=12';H();R.trong_trang=[reloads,wfgo];           // mở phiếu trong cùng trang Quy trình: không tải lại
location.hash='#customers';CAN=false;H();R.dang_do=[reloads,renders];      // đang nhập dở: chuyển trang bình thường, nạp bản mới lần sau
state.page='workflow';location.hash='#customers';CAN=true;H();R.chuyen=reloads;   // chuyển sang trang khác: nạp bản mới
console.log(JSON.stringify(R));""", tmp_path)
    assert r == {"trong_trang": [0, 1], "dang_do": [0, 1], "chuyen": 1}


@NODE
def test_cong_no_tao_viec_nhac_chi_doi_nut_tai_cho(tmp_path):
    """Tab Công nợ (không thuộc LIVE_AUTO: sự kiện mới chỉ hiện nút nhỏ): bấm "+ Nhắc nợ" chỉ đổi nút thành "đã có việc nhắc" tại chỗ, không
    loadPage; mở từ Tổng quan (chưa có window._debts) thì dùng tên / sale truyền vào."""
    auto = SRC[SRC.index("const LIVE_AUTO="):]
    assert "'debts'" not in auto[:auto.index("\n")]
    code = _block("async function debtTask(id,info){", "cnvTaskDone(id)}") + _block("function cnvTaskDone(", "\n")
    r = _node("""const R={};let loads=0,posts=[];const B=[{outerHTML:'<button>'},{outerHTML:'<button>'}];
globalThis.window={_debts:[{id:5,name:'Khách 5',sale:'Sale A',risk:true}]};
globalThis.document={querySelectorAll:s=>s==='[data-cnv-task="5"]'||s==='[data-cnv-task="9"]'?B:[]};
const state={cnv:{made:{}}};const iso=d=>'2026-12-23',toast=()=>{};function loadPage(){loads++}
async function api(u,o){posts.push(o.body);return {id:posts.length===1?7:null}}
""" + code + """
await debtTask(5);R.mot=[loads,state.cnv.made[5],B.map(b=>b.outerHTML),posts[0].assigned_to,posts[0].priority];
window._debts=[];await debtTask(9,{name:'Khách 9',sale:'Sale B'});R.tq=[loads,state.cnv.made[9],posts[1].title,posts[1].assigned_to];
console.log(JSON.stringify(R));""", tmp_path)
    tag = '<span class="tag info">đã có việc nhắc</span>'
    assert r["mot"] == [0, 1, [tag, tag], "Sale A", 2]
    assert r["tq"] == [0, 1, "Nhắc công nợ: Khách 9", "Sale B"]
