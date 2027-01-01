"""Ra mắt sản phẩm — phần giao diện (hàm lch… trong index.html), chạy bằng Node trên số máy chủ thật của tests/test_launch (tên giả,
hôm nay 11/12/2026 = D-90 của lần ra mắt 11/03/2027):
- mindmap: gốc → mốc → lá việc đủ nút, đúng trạng thái máy chủ (xong / sắp tới hạn / trễ / đang chờ / chưa làm / mốc nhắc), mốc hiện tại nổi bật,
  mốc nhắc có chuông, đường nối SVG; bố cục tính sẵn không chồng ô; ≤ 760px cây dọc (mốc hiện tại + mốc có việc trễ mở sẵn, mở / gập giữ khi vẽ lại);
- cửa sổ việc: vai, người, hạn D-x, chờ việc nào, tệp cần nộp theo sản phẩm (✓ / còn thiếu, tải lên), nút theo quyền; Đánh dấu xong hỏi lại
  khi thiếu tệp / việc trước chưa xong rồi mới gửi force — gửi lại đúng thân đó vào máy chủ → chuông bàn giao, link chuông mở thẳng việc;
- tạo lần ra mắt (xem trước mốc, cảnh báo việc có hạn đã qua, vai lấy mặc định), khung mẫu (rev, 409 → "tải lại khung"), lộ trình, bảng tệp,
  Việc cần làm, địa chỉ #launch?…, nút "Có cập nhật mới" đúng lần đang xem; không tự tải lại / vẽ lại cả trang."""
import json
import re
import shutil
import subprocess

import pytest

from app import launch, notify

from conftest import login
from test_frontend import HTML
from test_launch import D, TEN, lam, nop, ra, tao, xem  # noqa: F401  (ra: tài khoản giả theo vai, đã gán vai)

NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
SRC = HTML.read_text(encoding="utf-8")
LINES = SRC.split("\n")


def dong(dau):
    return next(x for x in LINES if x.startswith(dau))


def khoi(dau, den):
    """Các dòng từ dòng bắt đầu bằng `dau` tới trước dòng tiếp theo bắt đầu bằng `den`."""
    a = next(i for i, x in enumerate(LINES) if x.startswith(dau))
    return "\n".join(LINES[a:next(i for i in range(a + 1, len(LINES)) if LINES[i].startswith(den))])


LCH = khoi("const LCH_V=", "// Rê chuột vào số doanh số")
CSS = SRC[SRC.index("/* Ra mắt sản phẩm (trang 'launch'"):SRC.index("</style>")]

# Giả lập trình duyệt tối thiểu: phần tử theo id (tạo khi gọi $), địa chỉ + history, đồng hồ 11/12/2026; api() trả số máy chủ đã lấy (DATA),
# ghi lại mọi POST (thân gửi đi) để gửi lại đúng thân đó vào máy chủ thật
FAKE = """const R={toast:[],calls:[],posts:[],push:[],reps:[],backs:0,loads:0,sets:0};const L={h:'#launch'};
const _D=Date;globalThis.Date=class extends _D{constructor(...a){if(!a.length)super(2026,11,11,9,0,0);else super(...a)}static now(){return new _D(2026,11,11,9).getTime()}};
globalThis.location={get hash(){return L.h},set hash(v){R.sets++;L.h=v}};
globalThis.history={state:null,pushState(s,t,u){R.push.push(u);this.state=s;L.h=u},replaceState(s,t,u){R.reps.push(u);this.state=s;L.h=u},back(){R.backs++}};
const E={};const mkEl=id=>{const C=new Set(),A={};return {id,innerHTML:'',value:'',textContent:'',dataset:{},style:{},scrollTop:0,scrollLeft:0,isConnected:true,files:null,
  classList:{add:c=>C.add(c),remove:c=>C.delete(c),contains:c=>C.has(c),toggle:(c,on)=>{on=on===undefined?!C.has(c):!!on;on?C.add(c):C.delete(c);return on}},
  setAttribute:(k,v)=>{A[k]=String(v)},removeAttribute:k=>{delete A[k]},getAttribute:k=>A[k]??null,attrs:A,
  focus(){},scrollIntoView(){},addEventListener(){},after(){},closest:()=>null,querySelector:()=>null,querySelectorAll:()=>[]}};
const $=s=>E[s]||(E[s]=mkEl(s.slice(1)));
const QS={},QSA={};globalThis.document={addEventListener(){},querySelector:s=>QS[s]||null,querySelectorAll:s=>QSA[s]||[],activeElement:null};
globalThis.window=globalThis;globalThis.requestAnimationFrame=f=>f();globalThis.scrollTo=()=>{};globalThis.scrollY=0;globalThis.confirm=()=>true;
const state={user:{username:ME,role:'x',scope:'all',perms:[]},page:'launch'};
const ic=n=>`<i data-ic="${n}"></i>`,toast=m=>{R.toast.push(m)},topbar=(t,o)=>`<header>${t}</header>${(o&&o.extra)||''}`,liveChip=on=>{R.chip=on};
async function loadPage(){R.loads++;return launch()}
const api=async(u,o={})=>{R.calls.push((o.method||'GET')+' '+u);
  if(o.method){R.posts.push({u,body:o.body});const f=POST[u]??POST[u.replace(/\\/\\d+/g,'/#')];if(f instanceof Error)throw f;return typeof f==='function'?f(o.body):(f??{ok:true})}
  if(!(u in DATA))throw new Error('không có số giả cho '+u);return JSON.parse(JSON.stringify(DATA[u]))};
const strip=h=>h.replace(/<[^>]+>/g,' ').replace(/\\s+/g,' ').trim();
"""


def _code():
    helpers = "".join(dong(x) + "\n" for x in ("const dmy=", "const esc=", "const today=new Date();const iso=", "function closeModal(){"))
    return helpers + LCH + "\n"


def _node(me, data, js, tmp_path, post=None):
    """Chạy `js` (có await) sau FAKE + các hàm lch…; in R ra JSON."""
    head = f"const ME={json.dumps(me)};const DATA={json.dumps(data, ensure_ascii=False)};const POST={post or '{}'};\n"
    f = tmp_path / "t.mjs"
    f.write_text(head + FAKE + _code() + "\n" + js + "\nconsole.log(JSON.stringify(R));\n", encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-2500:]
    return json.loads(r.stdout)


def _ra_mat(c):
    """Lần ra mắt mẫu (2 sản phẩm, khung mặc định) + một việc trễ (thêm sau, hạn D-95) + một việc sắp tới hạn (D-88) + t60a đã xong → t60b/c/d hết chờ."""
    lid = tao(c)
    for b in ({"text": "Chốt giá nhập", "off": -95, "role": "TM"}, {"text": "Gửi mẫu chụp ảnh", "off": -88, "ms": -90, "role": "MKT"}):
        r = c.post(f"/api/launch/{lid}/task", json=b)
        assert r.status_code == 200, r.text
    return lid


def _ids(d):
    return {t["code"]: t["id"] for t in d["tasks"]}


def _st(me, lid, d):
    return f"state.lch={{who:{json.dumps(me)},st:'run',id:{lid},v:'map',khung:false,task:0,open:{{}},_h:'#launch?id={lid}',d:DATA['/launch/{lid}'],L:null,F:null,FR:null,ppl:null,pv:null,mineAll:0}};"


# ---------------------------------------------------------------- mindmap (G3)

@NODE
def test_mindmap_du_nut_trang_thai_va_cay_doc(ra, tmp_path):
    lid = _ra_mat(ra)
    assert lam(ra, "tm", lid, "t60a").json()["ok"]
    c = login(ra, "sep")
    d = xem(c, lid)
    leaves = {t["id"]: t["state"] for t in d["tasks"] if t["kind"] != "ms"}
    assert set(leaves.values()) == {"remind", "done", "todo", "wait", "late", "soon"}            # đủ mọi trạng thái trên một lần ra mắt
    r = _node("sep", {f"/launch/{lid}": d}, _st("sep", lid, d) + """
const H=lchMap(),[mm,tree]=H.split('<div class="lchtree">');
R.leaf=[...mm.matchAll(/<button type="button" class="lchn lchlf lchst-(\\w+)" style="[^"]*--rc:([^"]+)" onclick="lchTask\\((\\d+)\\)"/g)].map(m=>[+m[3],m[1],m[2]]);
R.ms=[...mm.matchAll(/<div class="lchn lchms([^"]*)" style="[^"]*"[^>]*>([\\s\\S]*?)<\\/div>/g)].map(m=>[m[1].trim(),strip(m[2]),m[2].includes('data-ic="bell"')]);
R.root=strip((mm.match(/<div class="lchn lchroot"[^>]*>([\\s\\S]*?)<\\/div>/)||[])[1]||'');
R.paths=[...mm.matchAll(/<path class="([^"]*)" d="M/g)].map(m=>m[1]);R.leg=strip(mm.split('<div class="lchmm"')[0]);
const G=lchMapLayout(state.lch.d),K=LCH_MM;R.G={W:G.W,H:G.H,xr:G.xr,xm:G.xm,xl:G.xl,ry:G.ry,M:G.M.map(m=>({ms:m.ms,y:m.y,cy:m.cy,leaves:m.leaves.map(o=>[o.t.id,o.y])}))};R.K=K;
R.tree=[...tree.matchAll(/<li class="lchtm([^"]*)" data-ms="(-?\\d+)"><button type="button" class="lchtmh" aria-expanded="(\\w+)"/g)].map(m=>[+m[2],m[1].includes('open'),m[3]]);
R.treeLeaf=(tree.match(/class="lchn lchlf /g)||[]).length;
const LI=mkEl('li');QS['.lchtm[data-ms="-60"]']=LI;const BT=mkEl('b');LI.querySelector=()=>BT;lchTog(-60);R.tog=[state.lch.open[-60],LI.classList.contains('open'),BT.attrs['aria-expanded']];
R.tree2=[...lchTree(state.lch.d,G).matchAll(/data-ms="(-?\\d+)"><button type="button" class="lchtmh" aria-expanded="(\\w+)"/g)].filter(m=>m[2]==='true').map(m=>+m[1]);
""", tmp_path)
    # lá = mọi việc trừ mốc (kind ms), đúng trạng thái máy chủ, viền trái theo màu vai
    assert {i: s for i, s, _ in r["leaf"]} == leaves and len(r["leaf"]) == len(leaves)
    T = {t["id"]: t for t in d["tasks"]}
    assert all(rc == {"TM": "var(--lch-tm)", "KD": "var(--lch-kd)", "QT": "var(--lch-qt)", "BGD": "var(--lch-bgd)", "MKT": "var(--lch-mkt)"}[T[i]["role"]]
               for i, _, rc in r["leaf"])
    # mốc: ngày thật, x/y xong, mốc hiện tại nổi bật, mốc nhắc có chuông, mốc đã qua; mốc D chỉ có việc "Ngày ra mắt" bấm được
    M = {m["ms"]: m for m in d["milestones"]}
    assert len(r["ms"]) == len(M) == 8 and [m["label"] for m in d["milestones"]][:2] == ["D-95", "D-90"]
    for (cls, txt, bell), m in zip(r["ms"], d["milestones"]):
        assert m["label"] in txt and m["dmy"] in txt and (("cur" in cls) == m["current"]) and (("past" in cls) == m["past"])
        assert bell == bool(m["reminds"]) and ("Mốc hiện tại" in txt) == m["current"]
        assert (f"{m['done']}/{m['total']} việc xong" in txt) if m["total"] else True
    assert d["current"] == -90 and M[-95]["past"] and M[-95]["late"] == 1 and "1 trễ" in r["ms"][0][1]
    assert [cls for cls, _, _ in r["ms"]][-1] == "go" and "Ngày ra mắt" in r["ms"][-1][1]
    assert TEN in r["root"] and "Ra mắt 11/03/2027" in r["root"] and "còn 90 ngày" in r["root"]
    # đường nối: gốc → mỗi mốc + mốc → mỗi lá; mốc hiện tại tô màu, lá xong / trễ tô theo trạng thái
    assert len(r["paths"]) == len(M) + len(leaves) and r["paths"].count("on") == 1
    assert r["paths"].count("ok") == sum(s in ("done", "skip") for s in leaves.values()) == 1 and r["paths"].count("bad") == 1
    # chú thích màu một dòng: vai + trạng thái + mốc nhắc
    for w in ("Thu mua", "Kinh doanh", "Quà tặng", "Marketing", "Xong", "Sắp tới hạn", "Trễ hạn", "Đang chờ", "Chưa làm", "Mốc nhắc"):
        assert w in r["leg"], w
    # bố cục tính sẵn: cột gốc → mốc → lá, lá trong một mốc không chồng nhau, các mốc nối tiếp, mọi ô nằm trong khung
    G, K = r["G"], r["K"]
    assert G["xr"] < G["xm"] < G["xl"] and G["xl"] + K["lw"] < G["W"]
    bottom = 0
    for m in G["M"]:
        ys = [y for _, y in m["leaves"]]
        assert all(b - a >= K["lh"] + K["gap"] - 1 for a, b in zip(ys, ys[1:]))
        top = min([m["y"]] + ys)
        assert top >= bottom and m["y"] + K["mh"] <= G["H"] and all(y + K["lh"] <= G["H"] for y in ys)
        bottom = max([m["y"] + K["mh"]] + [y + K["lh"] for y in ys])
    assert 0 < G["ry"] and G["ry"] + K["rh"] <= G["H"]
    # ≤ 760px: cây dọc — đủ mốc, đủ lá; mở sẵn mốc hiện tại + mốc có việc trễ; bấm mở / gập nhớ trong state, vẽ lại vẫn giữ
    assert [ms for ms, _, _ in r["tree"]] == [m["ms"] for m in d["milestones"]] and r["treeLeaf"] == len(leaves)
    assert {ms for ms, op, ex in r["tree"] if op and ex == "true"} == {-95, -90} and all((ex == "true") == op for _, op, ex in r["tree"])
    assert r["tog"] == [True, True, "true"] and sorted(r["tree2"]) == [-95, -90, -60]
    assert "@media (max-width:760px){.lchmm{display:none}.lchtree{display:block}" in CSS
    # bề rộng lá theo khung (đọc #main một lần mỗi lần vẽ): khung hẹp thu cột gốc / mốc, lá 220 … 400px; không có #main thì dùng LCH_MM
    k = _node("sep", {}, """const m=$('#main');globalThis.getComputedStyle=()=>({paddingLeft:'32px',paddingRight:'32px'});
R.k=[700,1200,2400].map(w=>{m.clientWidth=w;const K=lchK();return [K.rw,K.mw,K.cg,K.lw]});m.clientWidth=0;R.k0=lchK().lw;""", tmp_path)
    assert k["k"] == [[170, 160, 32, 220], [200, 180, 44, 400], [200, 180, 44, 400]] and k["k0"] == 290


# ---------------------------------------------------------------- cửa sổ việc + đánh xong + chuông bàn giao

@NODE
def test_cua_so_viec_tep_va_danh_xong_bao_ban_giao(ra, tmp_path):
    lid = _ra_mat(ra)
    x = xem(ra, lid)
    I, sp = _ids(x), {p["name"]: p["id"] for p in x["products"]}
    c = login(ra, "tm")
    assert nop(c, lid, "tp", product_id=sp["Son Đỏ"], task_id=I["t60a"]).status_code == 200
    d = xem(c, lid)
    t = next(t for t in d["tasks"] if t["code"] == "t60a")
    assert t["can"]["done"] and t["can"]["upload"] and not t["can"]["edit"] and len(t["missing"]) == 2
    js = _st("tm", lid, d) + f"""
await lchTask({I['t60a']});const H=$('#modalBody').innerHTML;R.open=$('#modal').classList.contains('open');R.txt=strip(H);
R.btn=[...H.matchAll(/<button class="btn[^"]*" onclick="[^"]*">(?:<i[^>]*><\\/i>)? ?([^<]+)<\\/button>/g)].map(m=>m[1].trim());
R.up=(H.match(/ Tải lên<input type="file"/g)||[]).length;R.miss=(H.match(/>Còn thiếu</g)||[]).length;R.ok=(H.match(/class="lchok">✓/g)||[]).length;
R.need=(H.match(/<div class="lchneedk">Cần nộp · hạn 10\\/01<\\/div>/g)||[]).length;
R.cmt=H.includes('id="lcCmt"');R.sel=H.includes('id="lcOwner"');
await lchDone({I['t60a']});R.ask=strip($('#lcAsk').innerHTML);R.posts0=R.posts.length;
await lchAskGo(null);R.main=strip($('#main').innerHTML);
"""
    r = _node("tm", {f"/launch/{lid}": d}, js, tmp_path)
    assert r["open"] and t["text"] in r["txt"] and "Thu mua" in r["txt"] and "Thu Mua Thử" in r["txt"]
    assert "D-60 · 10/01/2027" in r["txt"] and "còn 30 ngày" in r["txt"] and "Không chờ việc nào" in r["txt"]
    assert "Việc sau chờ việc này" in r["txt"] and all(next(v for v in d["tasks"] if v["code"] == k)["text"][:40] in r["txt"] for k in ("t60b", "t60c", "t60d"))
    assert "Tệp cần nộp theo từng sản phẩm" in r["txt"] and "Son Đỏ" in r["txt"] and "Son Cam" in r["txt"]
    assert r["ok"] == 1 and r["up"] == 6 and "anh.png" in r["txt"]                                   # 2 sản phẩm × 3 loại, đã nộp 1
    assert r["miss"] == 0 and r["need"] == 5                       # còn 30 ngày: 5 ô thiếu ghi trung tính "Cần nộp · hạn", không đỏ "Còn thiếu"
    assert "Đánh dấu xong" in r["btn"] and "Mở lại" not in r["btn"] and "Sửa việc" not in r["btn"] and "Bỏ qua" not in r["btn"]
    assert r["cmt"] and not r["sel"]                                                                 # người làm không đổi người phụ trách
    # thiếu tệp: hỏi lại ngay trong cửa sổ, chưa gửi gì; đồng ý → gửi force
    assert r["posts0"] == 0 and "Còn thiếu: Son Đỏ: hồ sơ công bố, bảng thiết kế; Son Cam:" in r["ask"] and "Vẫn đánh xong" in r["ask"]
    assert r["posts"] == [{"u": f"/launch/{lid}/task/{I['t60a']}/done", "body": {"force": True}}]
    assert r["toast"][-1] == "Đã đánh xong — CRM báo bàn giao 3 việc tiếp theo" and f"GET /launch/{lid}" in r["calls"]
    assert TEN in r["main"] and "Mindmap" in r["main"]
    # gửi lại đúng thân đó vào máy chủ (người làm): xong → chuông bàn giao cho Kinh doanh, link mở thẳng lần ra mắt
    p = r["posts"][0]
    assert c.post("/api" + p["u"], json=p["body"]).json()["ok"] is True
    rows = login(ra, "kd").get("/api/notif").json()["rows"]
    bg = next(x for x in rows if x["text"].startswith("Đã nhận bàn giao"))
    assert bg["link"] == f"#launch?id={lid}" and "tới lượt bạn" in bg["text"]
    assert notify.AREA_LINK["launch"] == "#launch" and "launch:'#launch'" in dong("const UX_LINK=") and "launch:'flag'" in dong("const UX_ICO=")


@NODE
def test_cua_so_viec_theo_quyen_va_viec_dang_cho(ra, tmp_path):
    lid = _ra_mat(ra)
    I = _ids(xem(ra, lid))
    dq, dm, ds = xem(login(ra, "qt"), lid), xem(login(ra, "mk"), lid), xem(login(ra, "sep"), lid)
    ppl = login(ra, "sep").get("/api/launch/people").json()
    one = """const H=$('#modalBody').innerHTML;return {txt:strip(H),btn:[...H.matchAll(/<button class="btn[^"]*" onclick="[^"]*">(?:<i[^>]*><\\/i>)? ?([^<]+)<\\/button>/g)].map(m=>m[1].trim()),
  sel:H.includes('id="lcOwner"'),up:(H.match(/ Tải lên<input/g)||[]).length,opts:[...H.matchAll(/<option value="([^"]*)"( selected)?>/g)].map(m=>[m[1],!!m[2]])}"""
    # Quà tặng: việc t45a đang chờ t60c của Kinh doanh → hiện việc chờ + người làm; Đánh dấu xong hỏi lại "việc trước chưa xong"
    r = _node("qt", {f"/launch/{lid}": dq}, _st("qt", lid, dq) + f"""const one=()=>{{{one}}};
await lchTask({I['t45a']});R.q=one();await lchDone({I['t45a']});R.ask=strip($('#lcAsk').innerHTML);""", tmp_path)
    t60c = next(t for t in dq["tasks"] if t["code"] == "t60c")
    assert "Chờ việc" in r["q"]["txt"] and t60c["text"][:40] in r["q"]["txt"] and "Kinh Doanh Thử" in r["q"]["txt"] and "Đang chờ" in r["q"]["txt"]
    assert "Đánh dấu xong" in r["q"]["btn"] and r["posts"] == []
    assert "Việc trước chưa xong: “" in r["ask"] and "của Kinh Doanh Thử" in r["ask"]
    # Marketing xem việc của Thu mua: không nút xong / tải lên / đổi người, vẫn trao đổi được
    r = _node("mk", {f"/launch/{lid}": dm}, _st("mk", lid, dm) + f"""const one=()=>{{{one}}};await lchTask({I['t60a']});R.m=one();""", tmp_path)
    assert [b for b in r["m"]["btn"] if b != "Gửi"] == ["Đóng"] and r["m"]["up"] == 0 and not r["m"]["sel"] and "Gửi" in r["m"]["txt"]
    # Sếp (quyền tạo / sửa): đổi người phụ trách — chỉ tài khoản mở được trang; gửi lại thân đó vào máy chủ → được nhận
    r = _node("sep", {f"/launch/{lid}": ds, "/launch/people": ppl}, _st("sep", lid, ds) + f"""const one=()=>{{{one}}};
await lchTask({I['t60b']});R.s=one();await lchOwner({I['t60b']},'qt');""", tmp_path)
    assert r["s"]["sel"] and {"Đánh dấu xong", "Sửa việc", "Bỏ qua", "Đóng"} <= set(r["s"]["btn"])
    on = {p["username"] for p in ppl if p["on"]}
    assert {u for u, _ in r["s"]["opts"] if u} == on and "khong" not in on and ["kd", True] in r["s"]["opts"]
    p = r["posts"][0]
    assert p == {"u": f"/launch/{lid}/task", "body": {"id": I["t60b"], "owner_user": "qt"}}
    assert login(ra, "sep").post("/api" + p["u"], json=p["body"]).status_code == 200
    assert next(t for t in xem(ra, lid)["tasks"] if t["code"] == "t60b")["owner_user"] == "qt"


# ---------------------------------------------------------------- tạo lần ra mắt

@NODE
def test_tao_lan_ra_mat_xem_truoc_va_canh_bao_han_da_qua(ra, tmp_path):
    c = login(ra, "sep")
    F, ppl = c.get("/api/launch/frame").json(), c.get("/api/launch/people").json()
    d1, d2 = "2027-03-11", "2027-01-20"                                  # mặc định hôm nay + 90 · ngày gần: hạn D-60 đã qua
    P1, P2 = c.get(f"/api/launch/preview?d={d1}").json(), c.get(f"/api/launch/preview?d={d2}").json()
    assert P1["late"] == 0 and P2["late"] > 0
    data = {"/launch/frame": F, "/launch/people": ppl, f"/launch/preview?d={d1}": P1, f"/launch/preview?d={d2}": P2}
    js = f"""L.h='#launch';lchState();$('#lcD').value='{d1}';await lchNew();const H=$('#modalBody').innerHTML;R.form=strip(H);R.d0=(H.match(/id="lcD" type="date" value="([^"]+)"/)||[])[1];
R.roles=[...H.matchAll(/<select class="f" data-role="(\\w+)">([\\s\\S]*?)<\\/select>/g)].map(m=>[m[1],(m[2].match(/<option value="([^"]*)" selected>/)||[])[1]||'']);
R.pv1=strip($('#lcPv').innerHTML);$('#lcD').value='{d2}';await lchPv('lcD','lcPv');R.pv2=strip($('#lcPv').innerHTML);
$('#lcName').value='Bộ quà Tết';$('#lcSp').value='Hộp quà A\\n Hộp quà B | HQB \\n\\nHộp quà C';$('#lcLead').value='__role';$('#lcNote').value='';
QSA['#modalBody select[data-role]']=[{{dataset:{{role:'KD'}},value:'qt'}},{{dataset:{{role:'TM'}},value:'tm'}}];
await lchNewGo();R.after=[$('#modal').classList.contains('open'),R.push.slice(-1)[0]];
state.lch.pv=null;POST['/launch']={{ok:false,confirm:true,message:'Có việc có hạn đã qua — vẫn tạo?'}};await lchNewGo();R.ask=strip($('#lcAsk').innerHTML);"""
    r = _node("sep", data, js, tmp_path, post="{'/launch':{ok:true,id:77}}")
    assert "Tạo lần ra mắt" in r["form"] and r["d0"] == d1 and "Theo vai Kinh doanh" in r["form"]
    assert r["roles"] == [[x["code"], x["user"]] for x in F["roles"]] and dict(r["roles"])["TM"] == "tm"   # vai lấy mặc định từ cài đặt vai
    assert all(f"{m['label']} {m['dm']}" in r["pv1"] for m in P1["milestones"]) and "đã qua" not in r["pv1"]
    assert P2["message"] in r["pv2"] and "D-60 21/11 · đã qua" in r["pv2"]
    b = r["posts"][0]["body"]
    assert b == {"name": "Bộ quà Tết", "d": d2, "products": [{"name": "Hộp quà A", "code": ""}, {"name": "Hộp quà B", "code": "HQB"},
                                                           {"name": "Hộp quà C", "code": ""}], "roles": {"KD": "qt"}, "note": "", "force": True}
    assert r["after"] == [False, "#launch?id=77"] and r["toast"][0].startswith("Đã tạo lần ra mắt")
    assert "force" not in r["posts"][1]["body"] and "Có việc có hạn đã qua — vẫn tạo?" in r["ask"] and "Vẫn tạo" in r["ask"]
    # gửi lại đúng thân đó vào máy chủ: tạo được, người điều phối = tài khoản vai Kinh doanh vừa chọn, 3 sản phẩm
    res = c.post("/api/launch", json=b).json()
    assert res["ok"]
    x = xem(c, res["id"])
    assert x["launch"]["lead_user"] == "qt" and [p["name"] for p in x["products"]] == ["Hộp quà A", "Hộp quà B", "Hộp quà C"]
    assert x["summary"]["quiet"] > 0                                                              # việc có hạn đã qua lúc tạo: CRM không nhắc


# ---------------------------------------------------------------- khung mẫu (G6)

@NODE
def test_khung_mau_sua_luu_rev_va_409(ra, tmp_path):
    c = login(ra, "sep")
    F, ppl = c.get("/api/launch/frame").json(), c.get("/api/launch/people").json()
    i = next(k for k, t in enumerate(F["tasks"]) if t["code"] == "t30c")
    js = f"""L.h='#launch?v=khung';await launch();const H=$('#main').innerHTML;R.k=strip(H);R.rows=(H.match(/<td data-h="Mốc">/g)||[]).length;
R.edit=(H.match(/onclick="lchFtForm\\(\\d+\\)"/g)||[]).length;R.go=(H.match(/<tr class="go"[^>]*onclick="lchFtForm\\(\\d+\\)"><td class="ed"><button type="button" class="btn small"/g)||[]).length;
R.back=H.indexOf('onclick="lchBack()"')>H.indexOf('</header>');R.rsel=(H.match(/aria-label="Tài khoản mặc định của vai"/g)||[]).length;R.st=state.lch.khung;
lchFtForm({i});R.form=strip($('#modalBody').innerHTML);
$('#lcFtText').value='Chạy quảng cáo trước ngày ra mắt';$('#lcFtKind').value='task';$('#lcFtOff').value='-5';$('#lcFtMs').value='-30';$('#lcFtStart').value='-30';$('#lcFtRole').value='MKT';
QSA['#lcFtDeps input:checked']=[{{value:'t30a'}}];QSA['#lcFtNeed input:checked']=[{{value:'banner'}}];
await lchFtGo({i});R.saved=[R.toast.slice(-1)[0]||'',$('#modal').classList.contains('open')];"""
    r = _node("sep", {"/launch/frame": F, "/launch/people": ppl}, js, tmp_path, post="{'/launch/frame':{ok:true,rev:9}}")
    assert r["st"] and "Khung mẫu ra mắt sản phẩm" in r["k"] and "Cài đặt vai" in r["k"] and "Đang dùng khung mặc định" in r["k"]
    assert r["rows"] == len(F["tasks"]) == 14 and r["edit"] == 14 and r["rsel"] == 5 and "Thêm việc mẫu" in r["k"] and "Lưu cài đặt vai" in r["k"]
    assert r["go"] == 14 and r["back"]          # bấm cả dòng để sửa (nút Sửa ở cột đầu, không gọi hai lần); nút quay lại nằm trong trang, không ở thanh trên
    assert "Sửa việc mẫu" in r["form"] and "Chờ việc nào xong trước" in r["form"]
    body = r["posts"][0]["body"]
    assert r["posts"][0]["u"] == "/launch/frame" and body["rev"] == F["rev"] and len(body["tasks"]) == 14
    t = body["tasks"][i]
    assert (t["code"], t["text"], t["off"], t["ms"], t["start"], t["role"], t["deps"], t["need"]) == ("t30c", "Chạy quảng cáo trước ngày ra mắt", -5, -30, -30, "MKT", ["t30a"], ["banner"])
    assert body["tasks"][:i] == F["tasks"][:i] and body["tasks"][i + 1:] == F["tasks"][i + 1:]
    # gửi lại vào máy chủ: lưu được; gửi lần nữa với rev cũ → 409 — giao diện báo "có người vừa sửa", bấm tải lại khung
    assert c.post("/api/launch/frame", json=body).status_code == 200
    stale = c.post("/api/launch/frame", json=body)
    assert stale.status_code == 409
    F2 = c.get("/api/launch/frame").json()
    assert F2["custom"] and next(x for x in F2["tasks"] if x["code"] == "t30c")["off"] == -5
    js = f"""L.h='#launch?v=khung';await launch();lchFtForm({i});await lchFtGo({i},1);R.ask=strip($('#lcFrAsk').innerHTML);R.open=$('#modal').classList.contains('open');
const n=R.calls.filter(x=>x==='GET /launch/frame').length;await lchAskGo(null);R.reload=R.calls.filter(x=>x==='GET /launch/frame').length-n;
state.lch.FR[0].name='Thu mua hàng';POST['/launch/roles']=new Error('Cài đặt vai vừa có người khác sửa. Tải lại rồi sửa tiếp');await lchRolesGo();R.ask2=strip($('#lcFrAsk').innerHTML);"""
    post = "{'/launch/frame':new Error(%s)}" % json.dumps(stale.json()["detail"], ensure_ascii=False)
    r = _node("sep", {"/launch/frame": F2, "/launch/people": ppl}, js, tmp_path, post=post)
    assert "Có người vừa sửa khung mẫu — tải lại khung rồi sửa tiếp" in r["ask"] and "Tải lại" in r["ask"] and not r["open"]
    assert r["reload"] == 1 and "Có người vừa sửa khung mẫu / cài đặt vai — tải lại khung rồi sửa tiếp" in r["ask2"]
    rb = next(p for p in r["posts"] if p["u"] == "/launch/roles")["body"]
    assert rb["rev"] == F2["roles_rev"] and rb["roles"][0]["name"] == "Thu mua hàng" and [x["code"] for x in rb["roles"]] == ["TM", "KD", "QT", "BGD", "MKT"]
    # không có quyền tạo / sửa: xem khung, không nút sửa, vai chỉ đọc
    m = login(ra, "mk")
    r = _node("mk", {"/launch/frame": m.get("/api/launch/frame").json(), "/launch/people": m.get("/api/launch/people").json()},
              "L.h='#launch?v=khung';await launch();R.h=$('#main').innerHTML;", tmp_path)
    assert "Việc mẫu" in r["h"] and "lchFtForm(" not in r["h"] and "Lưu cài đặt vai" not in r["h"] and "<select" not in r["h"]


# ---------------------------------------------------------------- lộ trình, sản phẩm & tệp, nhật ký

@NODE
def test_lo_trinh_bang_tep_va_nhat_ky(ra, tmp_path):
    lid = _ra_mat(ra)
    ra.post(f"/api/launch/{lid}/comment", json={"text": "Nhớ gửi mẫu sớm"})
    ds, dm = xem(login(ra, "sep"), lid), xem(login(ra, "mk"), lid)
    js = """R.road=$('#x').innerHTML=lchRoad();const H=R.road;R.cards=[...H.matchAll(/class="lchcd2 lchst-(\\w+)"[^>]*onclick="lchTask\\((\\d+)\\)"/g)].map(m=>+m[2]);
R.rh=[...H.matchAll(/<div class="lchrh"[^>]*>([^<]+)<\\/div>/g)].map(m=>m[1]);R.rm=(H.match(/<div class="lchrm/g)||[]).length;
const F=lchFiles();R.fth=[...F.matchAll(/<th>([^<]+)/g)].map(m=>m[1].trim());R.fup=(F.match(/ Tải lên<input/g)||[]).length;
R.fmiss=(F.match(/class="lchfc miss"/g)||[]).length;R.fneed=(F.match(/class="lchfc need"/g)||[]).length;R.fsm=[...F.matchAll(/<small>([^<]+)<\/small>/g)].map(m=>m[1]);
R.fadd=F.includes('Thêm sản phẩm');R.lg=strip(lchLog());R.lgn=(lchLog().match(/<li class="k-/g)||[]).length;R.fk=strip(F).includes('Cần nộp · hạn');"""
    r = _node("sep", {f"/launch/{lid}": ds}, _st("sep", lid, ds) + js, tmp_path)
    tasks = [t for t in ds["tasks"] if t["kind"] != "ms"]
    assert sorted(r["cards"]) == sorted(t["id"] for t in tasks) and r["rm"] == len(ds["milestones"])
    assert r["rh"] == ["Mốc", "Thu mua", "Kinh doanh", "Quà tặng", "Sếp / BGĐ", "Marketing"]
    need = [k for k in launch.FILE_KINDS if any(k in t["need"] for t in ds["tasks"])]
    assert r["fth"] == ["Sản phẩm"] + [launch.FILE_KINDS[k] for k in need]
    # chưa việc nào cần tệp tới hạn: ô "Cần nộp · hạn …" (không đỏ); đầu cột = hạn + người của việc sớm nhất còn cần loại tệp đó
    T = [t for t in ds["tasks"] if t["kind"] == "task"]
    first = {k: min((t for t in T if t["status"] == "todo" and k in t["need"]), key=lambda t: (t["off"], t["id"])) for k in need}
    assert r["fmiss"] == 0 and r["fneed"] == 2 * len(need) and r["fk"] and r["fup"] == 3 * len(need) and r["fadd"]   # 2 sản phẩm + dòng "Chung cả lần ra mắt"
    assert r["fsm"] == [f"hạn {first[k]['due_dm']} · {first[k]['owner_name'] or 'chưa giao ai'}" for k in need]
    assert "Nhớ gửi mẫu sớm" in r["lg"] and r["lgn"] == len(ds["log"])
    # việc cần tệp trễ / sắp tới hạn → ô đỏ "Còn thiếu"; mọi việc cần loại tệp đã bỏ qua → không đánh dấu thiếu
    t60a = next(t for t in T if t["code"] == "t60a")
    bn = launch.FILE_KINDS["banner"]
    r = _node("sep", {f"/launch/{lid}": ds}, _st("sep", lid, ds) + f"""const A=state.lch.d.tasks.find(t=>t.code==='t60a');A.state='late';A.overdue=true;A.days_left=-2;
const F=lchFiles();R.miss=[...F.matchAll(/<td data-h="([^"]+)" class="lchfc miss"/g)].map(m=>m[1]);R.miss1=strip(F).includes('Còn thiếu');
for(const t of state.lch.d.tasks)if(t.need.includes('banner')){{t.status='skip';t.state='skip'}}
R.ban=[...lchFiles().matchAll(/<td data-h="([^"]+)" class="lchfc( miss| need)?"/g)].filter(m=>m[1]==={json.dumps(bn, ensure_ascii=False)}).map(m=>m[2]||'');""", tmp_path)
    assert sorted(r["miss"]) == sorted([launch.FILE_KINDS[k] for k in t60a["need"]] * 2) and r["miss1"]
    assert r["ban"] == ["", "", ""]                                                                  # 2 sản phẩm + dòng chung: không ô đỏ / "Cần nộp"
    r = _node("mk", {f"/launch/{lid}": dm}, _st("mk", lid, dm) + js, tmp_path)
    mk_need = {k for t in dm["tasks"] if t["owner_user"] == "mk" for k in t["need"]}
    assert mk_need == {"banner", "tt"} and r["fup"] == 3 * len(mk_need) and not r["fadd"]           # chỉ tải lên loại tệp việc của mình cần
    assert "lchLegend(d)+`<div class=\"lchroadw\">" in LCH and "@media (max-width:760px){.lchroad{display:block;min-width:0}" in CSS


# ---------------------------------------------------------------- địa chỉ, chuông, Việc cần làm, cập nhật mới

@NODE
def test_dia_chi_link_chuong_va_viec_can_lam(ra, tmp_path):
    lid = _ra_mat(ra)
    c = login(ra, "tm")
    d, box = xem(c, lid), c.get("/api/tasks/today").json()["launch"]
    lst = c.get("/api/launch").json()
    late = next(t for t in d["tasks"] if t["text"] == "Chốt giá nhập")
    assert box["count"] == 1 and box["rows"][0]["id"] == late["id"] and box["rows"][0]["link"] == f"#launch?id={lid}&task={late['id']}"
    tk = khoi("function tkInbox(){", "async function ktOwnerFix(")
    js = f"""const S0=[];for(const h of ['#launch','#launch?id={lid}','#launch?id={lid}&task=5','#launch?id={lid}&v=lo-trinh','#launch?id={lid}&v=nhat-ky','#launch?v=khung','#launch?v=la']){{L.h=h;
  const S=lchState();S0.push([S.id,S.v,S.khung,S.task,lchHash(S)])}}R.parse=S0;
state.lch=null;L.h='#launch';await launch();R.list=strip($('#main').innerHTML);R.cardHref=($('#main').innerHTML.match(/href="(#launch\\?id=\\d+)" onclick="return lchOpen\\(event,(\\d+)\\)"/)||[]).slice(1);
lchOpen({{preventDefault(){{}}}},{lid});await new Promise(r=>setTimeout(r,0));R.p1=[R.push.slice(-1)[0],history.state];
lchView('road');R.v=[R.reps.slice(-1)[0],state.lch.v,$('#lchBody').innerHTML.includes('lchroad')];lchBack();R.back=R.backs;
R.live=[];for(const [h,ev] of [['#launch',{{area:'launch',data:{{id:9}}}}],['#launch?id={lid}',{{area:'launch',data:{{id:{lid}}}}}],['#launch?id={lid}',{{area:'launch',data:{{link:'#launch?id={lid}&task=3'}}}}],
  ['#launch?id={lid}',{{area:'launch',data:{{id:{lid + 1}}}}}],['#launch?v=khung',{{area:'launch'}}],['#launch?v=khung',{{area:'launch',data:{{id:{lid}}}}}]]){{L.h=h;lchState();R.live.push(lchLive(ev))}}
state.page='tasks';const ROWS=DATA.box;window._tk={{inb:{{today:'2026-12-11',tasks:[],sent:[],birthdays:[],pos_today:[],pos_soon:[],pos_track:[],rq_back:[],count:1,launch:ROWS}},open:[],sug:[]}};
state.tk={{more:{{}}}};const tkSugHTML=()=>'';{tk}
R.inbox=tkInbox();R.go=(R.inbox.match(/onclick="(lchGo\\(\\d+,\\d+\\))"/)||[])[1];eval(R.go);R.hash=L.h;
state.page='launch';state.lch=null;await launch();R.modal=strip($('#modalBody').innerHTML);R.strip=[R.reps.slice(-1)[0],state.lch.task];"""
    r = _node("tm", {"/launch": lst, "/launch?status=run": lst, f"/launch/{lid}": d, "box": box}, js, tmp_path)
    assert r["parse"] == [[0, "map", False, 0, "#launch"], [lid, "map", False, 0, f"#launch?id={lid}"], [lid, "map", False, 5, f"#launch?id={lid}"],
                          [lid, "road", False, 0, f"#launch?id={lid}&v=lo-trinh"], [lid, "log", False, 0, f"#launch?id={lid}&v=nhat-ky"],
                          [0, "map", True, 0, "#launch?v=khung"], [0, "map", False, 0, "#launch"]]
    assert TEN in r["list"] and "Việc của tôi" in r["list"] and "Chốt giá nhập" in r["list"] and "Ra mắt 11/03/2027 · còn 90 ngày" in r["list"]
    assert r["cardHref"] == [f"#launch?id={lid}", str(lid)] and "Tạo lần ra mắt" not in r["list"]          # Thu mua không có quyền tạo
    assert r["p1"] == [f"#launch?id={lid}", {"lch": 1}] and r["v"] == [f"#launch?id={lid}&v=lo-trinh", "road", True] and r["back"] == 1
    assert r["live"] == [True, True, True, False, True, False]
    # Việc cần làm: khối Ra mắt sản phẩm (đếm việc trễ / sắp tới hạn), bấm dòng → #launch?id=…&task=… → mở thẳng việc rồi bỏ &task khỏi địa chỉ
    assert "Ra mắt sản phẩm" in r["inbox"] and "1 trễ / sắp tới hạn" in r["inbox"] and "Hôm nay chưa có việc gì cần làm" not in r["inbox"]
    assert r["go"] == f"lchGo({lid},{late['id']})" and r["hash"] == f"#launch?id={lid}&task={late['id']}"
    assert "Chốt giá nhập" in r["modal"] and "Trễ hạn" in r["modal"] and r["strip"] == [f"#launch?id={lid}", 0]


def test_noi_trang_menu_cap_nhat_moi_khong_tai_lai():
    assert "['events','Sự kiện','calendar'],['launch','Ra mắt sản phẩm','flag']" in dong("const PAGES=")
    assert " events launch workflow " in dong("const NAV_GROUPS=") and "launch:'" in dong("const PAGE_COLOR=")
    assert re.search(r"\{[^{}]*,launch,[^{}]*\}\[state\.page\]", SRC) and "|launch|" in dong("const API_CACHE=").split("API_LIVE=")[1]
    assert re.search(r"\bmindmap:'", SRC) and re.search(r"\bflag:'", SRC)
    lp = khoi("const LIVE_PAGES=", "function liveStop(")
    assert "launch:['launch','tasks']" in lp and "'launch'" not in dong("const LIVE_AUTO=")
    assert "if(state.page==='launch'&&!lchLive(ev))return;" in khoi("function liveApply(", "async function rmLive(")
    assert "state.lchUp>0||state.dtUp>0)return false;" in dong("function appCanReload(") and "state.lch=null;" in dong("async function boot(){")
    # không tự tải lại / vẽ lại cả trang, không hẹn giờ; chỉ lchGo (đi từ trang khác) mới gán location.hash
    assert "location.reload" not in LCH and "setInterval" not in LCH and "setTimeout" not in LCH
    assert [m.start() for m in re.finditer(r"location\.hash=", LCH)] == [LCH.index("location.hash=h")] and "function lchGo(" in LCH
    assert "linear-gradient" not in CSS and "repeating" not in CSS                                    # không tô sọc
    # mọi POST của giao diện đi đúng API máy chủ có thật
    paths = set(re.findall(r"api\(`?'?(/launch[^`',]*)", LCH))
    routes = {r.path for r in launch.router.routes}
    norm = {re.sub(r"/$", "/{x}", re.sub(r"\$\{[^}]+\}", "{x}", p).split("?")[0]) for p in paths}   # '/launch/'+S.id → /launch/{x}
    srv = {re.sub(r"\{[^}]+\}", "{x}", p).removeprefix("/api") for p in routes}
    assert len(norm) >= 20
    assert norm <= srv, norm - srv

# ---------------------------------------------------------------- rà soát giao diện (vòng sửa sau review)

@NODE
def test_giao_dien_sau_ra_soat(ra, tmp_path):
    """Lá: tên người trước ngày, vai ẩn (màu viền), "(đã khoá)"; mốc: số trễ lên trước (gồm việc quá hạn đang chờ); đang chờ quá hạn = nhãn đỏ ⏳;
    cửa sổ: nút ✕, dòng Mốc chỉ khi khác hạn, câu mốc nhắc theo ngày, hỏi lại thì ẩn hàng nút; menu có số việc của tôi; "Chỉ việc của tôi";
    nhãn thẻ ngắn trên điện thoại, nút quay lại trong thẻ đầu; sửa lần ra mắt: "Theo vai Kinh doanh", vai BGĐ khoá với người không có quyền tạo / sửa."""
    lid = _ra_mat(ra)
    I = _ids(xem(ra, lid))
    c = login(ra, "tm")
    d = xem(c, lid)
    T = {t["code"]: t for t in d["tasks"]}
    assert T["t60a"]["ms"] == T["t60a"]["off"] and T["t60c"]["ms"] != T["t60c"]["off"]
    mine = sum(1 for t in d["tasks"] if t["kind"] != "ms" and t["owner_user"] == "tm")
    js = _st("tm", lid, d) + f"""const D=state.lch.d,B=D.tasks.find(t=>t.code==='t60b'),A=D.tasks.find(t=>t.code==='t60a');
B.overdue=true;B.days_left=-1;D.milestones.find(m=>m.ms===-60).wait_late=1;A.owner_off=true;
const H=lchMap(),[mm]=H.split('<div class="lchtree">');
const leaf=id=>(mm.match(new RegExp('<button type="button" class="lchn lchlf ([^"]*)"[^>]*onclick="lchTask\\\\('+id+'\\\\)"[\\\\s\\\\S]*?<\\/button>'))||[]);
R.a=[leaf({I['t60a']})[1],strip(leaf({I['t60a']})[0]||''),(leaf({I['t60a']})[0]||'').includes('<span class="r"> · ')];R.b=[leaf({I['t60b']})[1],(leaf({I['t60b']})[0]||'').match(/<span class="tag ([^"]*)">([^<]*)</),(leaf({I['t60b']})[0]||'').includes('Đang chờ · quá hạn')];
R.bfull=strip(lchTag(B));B.quiet=true;R.bq=[strip(lchTag(B,1)),strip(lchTag(B))];B.quiet=false;
R.ms=[...mm.matchAll(/<div class="lchn lchms[^"]*"[^>]*>([\\s\\S]*?)<\\/div>/g)].map(m=>m[1]).filter(x=>x.includes('D-95')||x.includes('D-60')).map(x=>x.replace(/<i[^>]*><\\/i>/g,''));
R.only0=(mm.match(/class="lchn lchlf /g)||[]).length;R.chip=mm.includes('Chỉ việc của tôi');lchOnly(1);const H2=$('#lchBody').innerHTML.split('<div class="lchtree">')[0];
R.only1=(H2.match(/class="lchn lchlf /g)||[]).length;R.road=(lchRoad().match(/class="lchcd2 /g)||[]).length;lchOnly(0);
const MB=$('#modalBody'),TB=mkEl('tb');MB.querySelector=s=>s==='.lchtbtn'?TB:null;
await lchTask({I['t60a']});R.w1=MB.innerHTML;await lchTask({I['t60c']});R.w2=MB.innerHTML;
await lchDone({I['t60c']});R.hide=TB.classList.contains('lchhide');lchAskNo({{closest:()=>null}});R.show=!TB.classList.contains('lchhide');
R.rem=[5,0,-3].flatMap(n=>[false,true].map(rm=>lchRemTxt({{owner_name:'Người A',role:'TM',days_left:n,due:'2026-12-16',reminded:rm}})));
R.q=lchDoneQ({{missing:[1,2,3,4].map(i=>({{product:'SP'+i,kinds_vn:['Ảnh']}})),wait_on:[]}});
R.sp=lchSpParse('Hộp A\\tHA01\\nHộp B - HB02\\nSữa rửa mặt - dịu nhẹ\\nHộp C | HC');
R.day=lchDayIn('lcX',-30,1);$('#lcX').value='';lchDayDate({{value:'2027-03-01'}},'lcX',D.launch.d);R.dayv=$('#lcX').value;
lchDraw(0);R.main=$('#main').innerHTML;
lchBadge(3);R.nav1=[$('#navLch').hidden,$('#navLch').textContent];state.user.pages=['launch'];DATA['/launch/mine?_='+Date.now()]={{count:0,rows:[]}};await lchCount();R.nav0=$('#navLch').hidden;"""
    r = _node("tm", {f"/launch/{lid}": d}, js, tmp_path)
    # lá: người trước ngày, vai trong span .r (ẩn trên mindmap), đã khoá đỏ; đang chờ mà quá hạn: nhãn đỏ ⏳, viền đỏ
    assert "lchst-" in r["a"][0] and "Thu Mua Thử (đã khoá) · hạn 10/01" in r["a"][1] and r["a"][2]
    assert "lchod" in r["b"][0] and r["b"][1][1] == "bad" and r["b"][1][2] == "⏳ Quá hạn" and r["b"][2]          # lá: nhãn gọn, aria-label đủ
    assert r["bfull"] == "⏳ Đang chờ · quá hạn" and r["bq"] == ["⏳ Quá hạn · không nhắc", "⏳ Đang chờ · quá hạn · CRM không nhắc"]
    assert len(r["ms"]) == 2 and all(re.search(r'<b class="lchbad">1 trễ</b> · \d+/\d+ việc xong', x) for x in r["ms"])
    # Chỉ việc của tôi: chỉ lá / thẻ của mình
    assert r["chip"] and r["only0"] == len([t for t in d["tasks"] if t["kind"] != "ms"]) and r["only1"] == r["road"] == mine < r["only0"]
    # cửa sổ: ✕ ở đầu, dòng Mốc chỉ khi mốc khác hạn; hỏi lại → ẩn hàng nút, Thôi → hiện lại
    assert r["w1"].startswith('<button type="button" class="lchmx" onclick="closeModal()" aria-label="Đóng"') and "<dt>Mốc</dt>" not in r["w1"]
    assert "<dt>Mốc</dt>" in r["w2"] and r["hide"] and r["show"]
    assert r["rem"] == ["Mốc nhắc: ngày 16/12/2026 (còn 5 ngày) CRM nhắc Người A. Mốc nhắc không có nút xong.",
                        "Mốc nhắc: ngày 16/12/2026 (còn 5 ngày) CRM nhắc Người A. Mốc nhắc không có nút xong.",
                        "Hôm nay CRM nhắc Người A.", "CRM đã nhắc Người A hôm nay.",
                        "Đã qua ngày nhắc (16/12/2026) — CRM không nhắc lại.", "CRM đã nhắc Người A ngày 16/12/2026."]
    assert r["q"] == "Còn thiếu: SP1: ảnh; SP2: ảnh; 2 sản phẩm khác (xem bảng tệp) — vẫn đánh xong?"
    assert r["sp"] == [{"name": "Hộp A", "code": "HA01"}, {"name": "Hộp B", "code": "HB02"}, {"name": "Sữa rửa mặt - dịu nhẹ", "code": ""},
                       {"name": "Hộp C", "code": "HC"}]
    assert 'id="lcXD" type="date" value="2027-02-09"' in r["day"] and r["dayv"] == "-10"          # D-30 của 11/03/2027; chọn 01/03 → D-10
    # đầu trang: nút quay lại nằm trong thẻ đầu (không ở thanh trên, nơi nút "Có cập nhật mới" nổi); thẻ màn có nhãn ngắn cho điện thoại
    m = r["main"]
    assert m.index('onclick="lchBack()"') > m.index("</header>") > 0 and m.index('onclick="lchBack()"') > m.index('class="card lchhd"')
    assert '<span class="l">Mindmap</span><span class="s" aria-hidden="true">Sơ đồ</span>' in m and '<span class="s" aria-hidden="true">Tệp</span>' in m
    # menu: số việc của tôi trễ / sắp tới hạn (ẩn khi 0), cập nhật lúc vào CRM và khi có thay đổi ở Ra mắt sản phẩm
    assert r["nav1"] == [False, "3"] and r["nav0"] is True
    assert 'id="navLch"' in dong("const navLink=") and "lchCount();" in dong("  if(state.page==='workflow')wfRoute();loadPage();")
    assert "if(ev.area==='launch')lchCount();" in khoi("function liveApply(", "async function rmLive(")
    # CSS: đang chờ = nền xám + viền nét đứt (không sọc), cột sản phẩm đứng yên khi cuộn ngang, lộ trình cột ≥ 190px, chừa chỗ nút trợ lý
    assert ".lchst-wait{background:color-mix(" in CSS and "border-style:dashed" in CSS and "minmax(190px,1fr)" in CSS
    assert ".lchft th:first-child,.lchft td.name{position:sticky" in CSS and ".lchfrc{margin:12px 0 76px}" in CSS

    # sửa lần ra mắt (người điều phối kd, không có quyền tạo / sửa): người điều phối "Theo vai Kinh doanh", vai BGĐ khoá — không gửi BGĐ
    k = login(ra, "kd")
    dk, ppl = xem(k, lid), k.get("/api/launch/people").json()
    assert dk["can"]["manage"] and not dk["can"]["frame"] and dk["launch"]["lead_user"] == "kd"
    js = _st("kd", lid, dk) + """await lchEdit();const H=$('#modalBody').innerHTML;R.lead=(H.match(/<select class="f" id="leLead">([\\s\\S]*?)<\\/select>/)||[])[1]||'';
R.bgd=/<select class="f" data-role="BGD" disabled/.test(H);R.mkt=/<select class="f" data-role="MKT">/.test(H);const LL=state.lch.d.launch;
$('#leName').value=LL.name;$('#leD').value=LL.d;$('#leLead').value='kd';$('#leNote').value=LL.note||'';
QSA['#modalBody select[data-role]']=[{dataset:{role:'BGD'},value:'',disabled:true},{dataset:{role:'MKT'},value:'qt'}];await lchEditGo();"""
    r = _node("kd", {f"/launch/{lid}": dk, "/launch/people": ppl}, js, tmp_path)
    assert r["lead"].startswith('<option value="">Theo vai Kinh doanh</option>') and '<option value="kd" selected>' in r["lead"] and r["bgd"] and r["mkt"]
    b = r["posts"][0]["body"]
    assert b == {"rev": dk["launch"]["rev"], "roles": {"MKT": "qt"}}
    assert k.post(f"/api/launch/{lid}", json=b).status_code == 200
    x = xem(k, lid)["launch"]
    assert {r["code"]: r["user"] for r in x["roles"]}["MKT"] == "qt" and {r["code"]: r["user"] for r in x["roles"]}["BGD"] == "sep"
    # sếp đặt người điều phối riêng rồi chọn lại "Theo vai Kinh doanh" → gửi lead_user "" → người điều phối theo vai Kinh doanh
    s = login(ra, "sep")
    assert s.post(f"/api/launch/{lid}", json={"rev": x["rev"], "lead_user": "qt"}).status_code == 200
    ds = xem(s, lid)
    assert ds["launch"]["lead_user"] == "qt" and not ds["launch"]["lead_role"]
    js = _st("sep", lid, ds) + """await lchEdit();R.sel=(($('#modalBody').innerHTML.match(/<select class="f" id="leLead">([\\s\\S]*?)<\\/select>/)||[])[1]||'').match(/<option value="([^"]*)" selected>/);
const LL=state.lch.d.launch;$('#leName').value=LL.name;$('#leD').value=LL.d;$('#leLead').value='';$('#leNote').value=LL.note||'';await lchEditGo();"""
    r = _node("sep", {f"/launch/{lid}": ds, "/launch/people": s.get("/api/launch/people").json()}, js, tmp_path)
    assert r["sel"][1] == "qt" and r["posts"][0]["body"] == {"rev": ds["launch"]["rev"], "lead_user": ""}
    assert s.post(f"/api/launch/{lid}", json=r["posts"][0]["body"]).status_code == 200
    y = xem(s, lid)["launch"]
    assert y["lead_role"] and y["lead_user"] == "kd" and y["lead_name"] == "Kinh Doanh Thử"


# ---------------------------------------------------------------- hoàn thiện (việc "không nhắc" đếm như việc trễ, bảng tệp, "Còn thiếu", vai, xoá)

@NODE
def test_hoan_thien_o_thieu_tep_mot_quy_tac_va_bang_tep_khong_tran(ra, tmp_path):
    """Ô thiếu tệp — một quy tắc ở cửa sổ việc và tab Sản phẩm & tệp: đỏ "Còn thiếu" chỉ khi còn ≤ 3 ngày / trễ, còn xa "Cần nộp · hạn dd/mm",
    việc đã xong "Chưa có tệp", đã bỏ qua không đánh dấu. Cửa sổ việc có bảng tệp nới 960px (cột chia đều theo số loại tệp, tên tệp co lại);
    việc không cần tệp giữ 760px; ≤ 760px vẫn xếp dọc. Cài đặt vai: cột cố định, ô chọn tài khoản cùng bề rộng."""
    lid = _ra_mat(ra)
    I, sp = _ids(xem(ra, lid)), {p["name"]: p["id"] for p in xem(ra, lid)["products"]}
    c = login(ra, "tm")
    assert nop(c, lid, "tp", product_id=sp["Son Đỏ"], task_id=I["t60a"]).status_code == 200
    d = xem(c, lid)
    js = _st("tm", lid, d) + f"""const D=state.lch.d,A=D.tasks.find(t=>t.code==='t60a'),MB=$('#modalBody');
const lab=h=>(h.match(/<div class="(?:lchbad small|lchneedk)">([^<]*)<\\/div>/)||[])[1]||'';
const win=()=>[...MB.innerHTML.matchAll(/<td data-h="([^"]+)" class="(\\w*)">([\\s\\S]*?)<\\/td>/g)].map(m=>[m[1],m[2],lab(m[3])]);
const tab=()=>{{const row=lchFiles().split('<tr').find(x=>x.includes('<b>Son Cam</b>'));return [...row.matchAll(/<td data-h="([^"]+)" class="lchfc ?(\\w*)">([\\s\\S]*?)<\\/td>/g)].map(m=>[m[1],m[2],lab(m[3])]).filter(x=>A.need_vn.includes(x[0]))}};
const run=async(k,f)=>{{f();await lchTask(A.id,1);R[k]={{w:win(),t:tab(),wd:MB.style.width}}}};
await run('xa',()=>{{}});await run('gan',()=>{{A.days_left=3;A.state='soon'}});await run('tre',()=>{{A.days_left=-2;A.state='late';A.overdue=true}});
await run('xong',()=>{{A.status='done';A.state='done'}});await run('bo',()=>{{A.status='skip';A.state='skip'}});
R.n=MB.innerHTML.includes('<table class="lchneed" style="--n:3">');
await lchTask({I['t45a']});R.w45=MB.style.width;R.t45=MB.innerHTML.includes('class="lchneed"');
state.lch.F={{can_edit:true,roles:[]}};state.lch.ppl=[];state.lch.FR=['TM','KD','QT','BGD','MKT'].map(code=>({{code,name:code,note:'',user:''}}));R.rl=lchRolesHTML();"""
    r = _node("tm", {f"/launch/{lid}": d}, js, tmp_path)
    K = ["Hồ sơ công bố", "Bảng thiết kế", "Bảng thành phần"]
    son_cam = lambda cls, lab: [[k, cls, lab] for k in K]                       # noqa: E731
    # còn 30 ngày: trung tính "Cần nộp · hạn 10/01" (trước đây cửa sổ tô đỏ "Còn thiếu"); Son Đỏ đã nộp bảng thành phần
    assert r["xa"]["w"] == [[K[0], "need", "Cần nộp · hạn 10/01"], [K[1], "need", "Cần nộp · hạn 10/01"], [K[2], "ok", ""]] + son_cam("need", "Cần nộp · hạn 10/01")
    assert r["gan"]["w"][3:] == son_cam("miss", "Còn thiếu") and r["tre"]["w"][3:] == son_cam("miss", "Còn thiếu")      # ≤ 3 ngày / trễ: đỏ
    assert r["xong"]["w"][3:] == son_cam("need", "Chưa có tệp (việc cần đã xong)") and r["bo"]["w"][3:] == son_cam("", "")   # bỏ qua: không đánh dấu
    for k in ("xa", "gan", "tre", "xong", "bo"):                                 # tab Sản phẩm & tệp (cột xếp theo loại tệp): cùng quy tắc, cùng chữ
        assert sorted(r[k]["t"]) == sorted(r[k]["w"][3:]) and len(r[k]["t"]) == 3, k
        assert r[k]["wd"] == "min(960px,100%)", k                                # cửa sổ có bảng tệp: nới tới 960px
    assert r["n"] and r["w45"] == "min(760px,100%)" and not r["t45"]             # việc không cần tệp: giữ 760px
    # máy tính: cột chia đều, mỗi loại tệp tối thiểu 170px (3 loại vừa cửa sổ 960px), tên tệp co lại "…"; ≤ 760px vẫn xếp dọc
    assert "@media (min-width:761px){.lchneed{table-layout:fixed;min-width:calc(150px + var(--n,3) * 170px)}.lchneed th:first-child{width:150px}" in CSS
    assert ".lchneed .lchfile a:not(.lchx){max-width:none;flex:0 1 auto;min-width:0}" in CSS and "text-overflow:ellipsis" in CSS
    assert ".lchneed,.lchneed tbody,.lchneed tr,.lchneed td{display:block;width:100%;min-width:0}" in CSS
    # Cài đặt vai: bảng cột cố định — ô chọn tài khoản cùng bề rộng (30%), không co giãn theo tên / ghi chú; ≤ 760px xếp dọc như cũ
    assert "@media (min-width:761px){.lchrlt{table-layout:fixed;width:100%;min-width:640px}" in CSS and ".lchrlt th:nth-child(3){width:30%}" in CSS
    assert r["rl"].count('<select class="f" aria-label="Tài khoản mặc định của vai"') == 5 and "<th>Tài khoản mặc định</th>" in r["rl"]


@NODE
def test_hoan_thien_the_viec_cua_toi_xoa_va_ghi_chu(ra, tmp_path):
    """Việc "CRM không nhắc" đếm như việc trễ: thẻ lần ra mắt ghi số trễ / sắp tới hạn của mình = số ở Việc của tôi, việc đó lên đầu.
    Sửa lần ra mắt: người không phải quản trị không có nút Xoá hẳn, có gợi ý bấm Dừng; quản trị có nút; đổi ghi chú thì gửi ghi chú."""
    lid = tao(ra, "Ra muộn", "2027-02-06", ("Son A",), force=True)       # t60a / t60b-d hạn đã qua lúc tạo: CRM không nhắc
    assert lam(ra, "tm", lid, "t60a").json()["ok"]
    k = login(ra, "kd")
    card = next(r for r in k.get("/api/launch?status=run").json()["rows"] if r["id"] == lid)
    mine, dk, ppl = k.get("/api/launch/mine").json(), xem(k, lid), k.get("/api/launch/people").json()
    assert (card["late"], card["mine_due"], mine["count"], mine["quiet"]) == (3, 3, 3, 3)
    js = _st("kd", lid, dk) + f"""R.card=strip(lchCard({json.dumps(card, ensure_ascii=False)}));const M=lchMineHTML({json.dumps(mine, ensure_ascii=False)});
R.badge=(M.match(/<span class="tkn bad"[^>]*>(\\d+)<\\/span>/)||[])[1];R.first=M.split('<div class="tk lchmr"').slice(1,4).map(strip);
await lchEdit();const H=$('#modalBody').innerHTML;R.del=H.includes('>Xoá hẳn</button>');R.hint=strip((H.match(/<p class="small muted lchdelh">([\\s\\S]*?)<\\/p>/)||[])[1]||'');
const LL=state.lch.d.launch;$('#leName').value=LL.name;$('#leD').value=LL.d;$('#leLead').value=LL.lead_role?'':LL.lead_user;$('#leNote').value='Ghi chú mới cho lần này';
await lchEditGo();state.lch.d.launch.status='stop';await lchEdit();R.hstop=strip((($('#modalBody').innerHTML).match(/<p class="small muted lchdelh">([\\s\\S]*?)<\\/p>/)||[])[1]||'');"""
    r = _node("kd", {f"/launch/{lid}": dk, "/launch/people": ppl}, js, tmp_path)
    assert "3 trễ hạn" in r["card"] and f"{card['mine']} việc của bạn · 3 trễ / sắp tới hạn" in r["card"]      # thẻ = Việc của tôi
    assert r["badge"] == "3" and all("CRM không nhắc" in x for x in r["first"]) and len(r["first"]) == 3
    assert not r["del"] and r["hint"] == ("Muốn thôi làm lần ra mắt này: đóng cửa sổ rồi bấm Dừng ở đầu trang — CRM thôi nhắc việc, chạy lại được khi cần."
                                          " Chỉ quản trị xoá hẳn được (vd tạo nhầm).")
    assert r["hstop"] == "Lần ra mắt này đang dừng — CRM không nhắc việc. Chỉ quản trị xoá hẳn được (vd tạo nhầm)."
    # đổi ghi chú: gửi đúng ghi chú (trước đây bị nuốt, báo "Không có gì thay đổi"); gửi lại vào máy chủ → lưu
    b = r["posts"][0]["body"]
    assert b == {"rev": dk["launch"]["rev"], "note": "Ghi chú mới cho lần này"} and "Đã lưu" in r["toast"]
    assert k.post(f"/api/launch/{lid}", json=b).status_code == 200 and xem(k, lid)["launch"]["note"] == "Ghi chú mới cho lần này"
    assert k.post(f"/api/launch/{lid}/delete", json={}).status_code == 403                                    # máy chủ vẫn chặn
    a = login(ra, "admin", "admin-test")
    da = xem(a, lid)
    assert da["can"]["delete"]
    r = _node("admin", {f"/launch/{lid}": da, "/launch/people": a.get("/api/launch/people").json()}, _st("admin", lid, da)
              + "await lchEdit();const H=$('#modalBody').innerHTML;R.del=H.includes('>Xoá hẳn</button>');R.hint=H.includes('lchdelh');", tmp_path)
    assert r["del"] and not r["hint"]
