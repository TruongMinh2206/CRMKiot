"""Quy trình: Sơ đồ, mô tả từng bước và phiếu theo bước. API qua HTTP, hàm giao diện chạy bằng Node. Dữ liệu giả."""
import json

from app import db, workflow
from conftest import add_user, login
from test_wf_handoff_ui import node
from test_wf_kanban import SRC, khoi, node_chay

W = "/api/wf"


def bang(c, tpl="hoankho"):
    r = c.get(f"{W}/board", params={"tpl": tpl})
    assert r.status_code == 200, r.text
    return r.json()


def luu(c, tpl="hoankho", **b):
    return c.post(f"{W}/templates/{tpl}/guide", json=b)


def phieu(c, tpl="hoankho"):
    r = c.post(f"{W}/tickets", json={"tpl": tpl, "title": "Đơn mẫu", "fields": {"items": "Kem mẫu x 1", "reason": "Đổi màu"}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_buoc_nao_cung_co_ten_ngan(admin):
    """Quy trình mặc định có tên ngắn sẵn, đủ gọn để nằm trong ô sơ đồ; quy trình tự tạo thì dùng tên đầy đủ."""
    for tp in workflow.DEFAULT_TEMPLATES:
        for s in bang(admin, tp[0])["steps"]:
            assert 0 < len(s["short"]) <= 28, (tp[0], s["name"], s["short"])
    assert [s["short"] for s in bang(admin)["steps"]] == ["Ghi hàng cần hoàn", "Duyệt hoàn hàng", "Nhận hàng, kiểm số lượng", "Kiểm tra trên KiotViet", "Kiểm tra, hoàn thành"]
    r = admin.post(f"{W}/templates", json={"name": "Việc thử", "grp": "Thử", "prefix": "VTH", "steps": [
        {"name": "Một bước chưa ai đặt tên ngắn", "mode": "do", "who": {"type": "creator"}, "hours": 0}]})
    assert bang(admin, r.json()["code"])["steps"][0]["short"] == "Một bước chưa ai đặt tên ngắn"


def test_doi_ten_ngan_khong_tao_phien_ban_va_con_sau_khi_khoi_dong_lai(admin):
    s = bang(admin)["steps"][2]
    assert luu(admin, step=s["id"], short="Kho đếm hàng", guide=s["guide"], old=s["guide"]).status_code == 200
    assert workflow.template("hoankho")["ver"] == 1 and bang(admin)["steps"][2]["short"] == "Kho đếm hàng"
    steps = workflow.template("hoankho")["steps"]
    steps[2]["watchers"] = {"users": ["admin"]}
    with db.cursor() as con:                                    # người theo dõi bước: cũng là phần áp ngay, không tạo phiên bản
        con.execute("UPDATE wf_templates SET steps=? WHERE code='hoankho'", (json.dumps(steps, ensure_ascii=False),))
    workflow.seed()
    x = workflow.template("hoankho")["steps"][2]
    assert x["short"] == "Kho đếm hàng" and x["watchers"] == {"users": ["admin"]}


def test_mau_chua_ai_sua_van_theo_ban_moi_trong_code(admin):
    steps = workflow.template("hoankho")["steps"]
    steps[1]["guide"] = "Hướng dẫn của bản code cũ"
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET steps=? WHERE code='hoankho'", (json.dumps(steps, ensure_ascii=False),))
    workflow.seed()
    assert workflow.template("hoankho")["steps"][1]["guide"].startswith("BGĐ xem xét lý do")


def test_phieu_dang_chay_thay_cach_lam_moi(admin):
    tid = phieu(admin)
    s = bang(admin)["steps"][1]
    r = luu(admin, step=s["id"], short=s["short"], guide="Xem lý do hoàn\nXem ảnh hàng\nDuyệt hoặc trả lại", old=s["guide"])
    assert r.status_code == 200 and workflow.template("hoankho")["ver"] == 2
    t = admin.get(f"{W}/tickets/{tid}").json()
    assert t["tver"] == 1 and t["steps"][1]["guide"].split("\n") == ["Xem lý do hoàn", "Xem ảnh hàng", "Duyệt hoặc trả lại"]
    # các phần khác của phiếu cũ vẫn theo phiên bản lúc tạo
    moi = workflow.template("hoankho")["steps"]
    moi[1] = {**moi[1], "hours": 3, "name": "Tên mới"}
    assert admin.post(f"{W}/templates/hoankho", json={"steps": moi}).json()["ver"] == 3
    t = admin.get(f"{W}/tickets/{tid}").json()["steps"][1]
    assert (t["hours"], t["name"]) == (12, "BGĐ xét duyệt hàng hoàn") and t["guide"].startswith("Xem lý do hoàn")
    # bước đã bỏ khỏi quy trình: phiếu cũ giữ cách làm cũ của nó
    assert admin.post(f"{W}/templates/hoankho", json={"steps": [moi[0], *moi[2:]]}).status_code == 200
    assert admin.get(f"{W}/tickets/{tid}").json()["steps"][1]["guide"].startswith("BGĐ xem xét lý do")


def test_hai_nguoi_cung_sua_khong_ghi_de(admin):
    s = bang(admin)["steps"][0]
    assert luu(admin, step=s["id"], short=s["short"], guide="Bản của người thứ nhất", old=s["guide"]).status_code == 200
    assert luu(admin, step=s["id"], short=s["short"], guide="Bản của người thứ hai", old=s["guide"]).status_code == 409
    assert bang(admin)["steps"][0]["guide"] == "Bản của người thứ nhất"
    assert luu(admin, step="s99", short="x", guide="x", old="").status_code == 404
    assert luu(admin, step=s["id"], short=s["short"], guide="", old="Bản của người thứ nhất").status_code == 200      # xoá trắng được
    assert not bang(admin)["steps"][0].get("guide")


def test_chi_sua_cach_lam_thi_ten_dai_khong_bi_cat(admin):
    ten = "Bước có tên đầy đủ dài hơn hai mươi tám ký tự"
    code = admin.post(f"{W}/templates", json={"name": "Việc thử", "grp": "Thử", "prefix": "VTH", "steps": [
        {"name": ten, "mode": "do", "who": {"type": "creator"}, "hours": 0}]}).json()["code"]
    s = bang(admin, code)["steps"][0]
    assert luu(admin, code, step=s["id"], short=s["short"], short0=s["short"], guide="Cách làm mới", old=s.get("guide") or "").status_code == 200
    s = bang(admin, code)["steps"][0]
    assert s["short"] == ten and s["guide"] == "Cách làm mới"


def test_ban_cu_khong_ghi_de_ten_ngan_va_cai_dat(admin):
    s = bang(admin)["steps"][0]
    cu = workflow.template("hoankho")
    b = {"step": s["id"], "guide": s["guide"], "old": s["guide"], "short0": s["short"]}
    assert luu(admin, short="Tên mới", **b).status_code == 200
    assert luu(admin, **{**b, "guide": "Sửa từ màn cũ"}, short=s["short"]).status_code == 409           # màn cũ không trả tên ngắn về như trước
    assert luu(admin, **{**b, "guide": "Cách làm mới", "short0": "Tên mới"}, short="Tên mới").status_code == 200
    # Cài đặt mở từ trước khi có người sửa cách làm: báo, không ghi đè
    r = admin.post(f"{W}/templates/hoankho", json={"steps": cu["steps"], "ver": cu["ver"]})
    assert r.status_code == 409 and bang(admin)["steps"][0]["guide"] == "Cách làm mới"
    m = workflow.template("hoankho")
    assert admin.post(f"{W}/templates/hoankho", json={"steps": m["steps"], "ver": m["ver"]}).status_code == 200


def test_chi_nguoi_thiet_ke_sua_duoc(client):
    add_user("nv1", role="sale", dept="SALE")
    add_user("sep1", role="sale", dept="BGD")
    workflow._pcache.clear()
    for u in ("nv1", "sep1"):
        s = bang(login(client, u))["steps"][0]
        assert not bang(client)["design"] and luu(client, step=s["id"], short="x", guide="x", old=s["guide"]).status_code == 403
    assert workflow.template("hoankho")["ver"] == 1


def test_so_phieu_theo_buoc_dung_quyen_va_khop_bao_cao(client):
    add_user("nv1", role="sale", dept="SALE")
    add_user("sep1", role="sale", dept="BGD")
    workflow._pcache.clear()
    phieu(login(client, "nv1"))
    phieu(login(client, "admin", "admin-test"))
    d = bang(login(client, "sep1"))
    dem = [sum(t["status"] == "open" and t["step"] == i for t in d["tickets"]) for i in range(5)]
    assert dem == [s["open"] for s in client.get(f"{W}/report?tpl=hoankho").json()["steps"]] == [0, 2, 0, 0, 0]
    assert d["sees"] is True
    d = bang(login(client, "nv1"))
    assert len(d["tickets"]) == 1 and d["sees"] is False


def test_quy_trinh_gioi_han_nguoi_xem_khong_lo_cach_lam(client):
    add_user("nv1", role="sale", dept="SALE")
    workflow._pcache.clear()
    r = login(client, "admin", "admin-test").post(f"{W}/templates/hoankho", json={"cfg": {"viewers": {"depts": ["KT"], "users": []}}})
    assert r.status_code == 200
    assert login(client, "nv1").get(f"{W}/board", params={"tpl": "hoankho"}).status_code == 403
    login(client, "admin", "admin-test").post(f"{W}/templates/hoankho", json={"cfg": {"viewers": {"depts": [], "users": []}}})
    phieu(login(client, "nv1"))
    login(client, "admin", "admin-test").post(f"{W}/templates/hoankho", json={"cfg": {"viewers": {"depts": ["KT"], "users": []}}})
    login(client, "nv1")                                         # có phiếu của mình thì vào được, tìm không ra phiếu nào cũng vậy
    assert client.get(f"{W}/board", params={"tpl": "hoankho", "q": "không có phiếu này"}).json()["tickets"] == []


# ---- Giao diện ----
def chay(js, tmp_path):
    ham = [khoi("const esc=", "// "), khoi("const WF_DEPT=", "const WF_ACT"), khoi("const wfLow=", "const WF_KSORT"), khoi("const wfHours=", "const wfDepts="), khoi("const wfPeople=", "// Thẻ: tên việc"),
           khoi("const wfGrpName=", "function wfGrp("), khoi("const wfKTicketCol=", "const wfKName="), khoi("const evLines=", "// "), khoi("const wfFlWho=", "async function wfFlSave")]
    moi = r"""
const Q={},$=k=>Q[k]||null;globalThis.innerWidth=1200;globalThis.toast=()=>{};let hoi=[];globalThis.confirm=m=>{hoi.push(m);return OK};let OK=true;
const ic=n=>`[${n}]`,wfDue=t=>t.over?'Trễ':'Hạn '+t.due,wfHoldTag=()=>'',wfDocL=()=>'';
const S=[{id:'s1',name:'Nhập thông tin hàng hoàn',short:'Nhập hàng',mode:'do',who:{type:'creator'},hours:0,guide:'1. Ghi sản phẩm\n- Ghi <lý do>'},
 {id:'s2',name:'Duyệt hoàn hàng',short:'Duyệt hoàn hàng',mode:'approve',who:{type:'dept',value:'BGD'},hours:12},
 {id:'s3',name:'Kho nhận',short:'Kho nhận',mode:'do',who:{type:'pick',depts:['KHO']},hours:4,guide:'Nhận hàng, đếm số lượng',check:'Đã nhận đủ hàng',files:{label:'Ảnh hàng hoàn',min:1},alt:{label:'Thiếu hàng',to:0}}];
const P=(id,step,o)=>({id,code:'P-'+id,title:'Đơn <'+id+'>',status:'open',step,due:'2026-12-2'+id,...o});
const state={user:{username:'a'},wf:{tpl:'t1',fs:{},fk:{},pm:'board',meta:{people:[]},d:{design:false,sees:true,steps:S,tpl:{name:'T'},tickets:[P(1,1),P(2,1,{over:true}),P(3,2),P(4,2,{status:'done'}),P(5,1,{due:null})]}}},W=state.wf,R={};
"""
    return node_chay(moi + "\n".join(ham) + "\n" + js + "\nconsole.log(JSON.stringify(R));", tmp_path)


def test_phong_cua_tung_buoc(admin):
    """Hàng theo phòng do máy chủ tính, cùng cách với dòng phòng ban trên thẻ quy trình; kèm vai người làm và hai nhãn rẽ nhánh."""
    x = bang(admin, "xld")["steps"]
    assert [s["lane"] for s in x] == [["SALE"], ["KHO"], ["KHO"], ["KHO"], ["KHO"], ["SALE"], ["KT"]]
    assert [s["role"] for s in x] == ["", "", "Người đóng gói", "", "Người giao", "", ""]
    assert x[5]["turn"] == ["Chưa nhận", "Đã nhận"] and not x[0]["turn"]
    h = bang(admin)["steps"]
    assert h[1]["lane"] == ["BGD"] and h[0]["lane"] == h[3]["lane"]                # người tạo phiếu: cùng một câu trả lời ở mọi bước
    for tp in workflow.DEFAULT_TEMPLATES:
        d = [k for s in bang(admin, tp[0])["steps"] for k in s["lane"]]
        assert set(workflow.depts_of(workflow.template(tp[0]), workflow.people())) <= set(d), tp[0]


XLD = """const L=(...a)=>a.map(([d,o],i)=>({id:'s'+(i+1),name:'B'+(i+1),lane:[d],who:{type:'dept',value:d},...o}));
const X=L(['SALE'],['KHO'],['KHO'],['KHO'],['KHO'],['SALE',{alt:{label:'Giao chưa thành công',to:3},turn:['Chưa nhận','Đã nhận']}],['KT']);
"""


@node
def test_xep_o_theo_phong(tmp_path):
    r = chay(XLD + """const P2=S=>{const f=wfFlPos(S,'');return [f.L.map(l=>l.n),f.at.map(x=>[x.c,x.r])]};R.x=P2(X);
R.cd=P2(L(['TM'],['HCNS'],['MKT'],['KT'],['BGD'],['BGD']));
const c={who:{type:'creator'}};R.nguoitao=P2(L(['x',{...c,lane:['SALE','KT']}],['BGD'],['SALE',c]));R.chung=P2(L(['x',{...c,lane:[]}],['BGD']));
R.kenhau=P2(L(['SALE'],['KHO',{alt:{label:'Thiếu',to:0}}],['KHO']));""", tmp_path)
    assert r["x"] == [["Kinh doanh", "Kho", "Kế toán"], [[1, 0], [1, 1], [2, 1], [3, 1], [4, 1], [4, 0], [5, 2]]]
    assert [x[0] for x in r["cd"][1]] == [1, 1, 2, 2, 3, 4]                       # mỗi cột tối đa hai ô
    assert r["nguoitao"][0] == ["Kinh doanh", "Ban giám đốc"] and r["nguoitao"][1][2][1] == 0   # các bước của người tạo phiếu nằm chung hàng
    assert r["chung"][0] == ["Người tạo phiếu", "Ban giám đốc"]
    assert r["kenhau"][1] == [[1, 0], [2, 1], [3, 1]]                             # quay về bước liền trước thì không xếp chồng cột


@node
def test_so_do_theo_goc_nhin(tmp_path):
    r = chay(XLD + """W.d.steps=X;W.d.tickets=[P(1,1),P(2,1,{over:true}),P(3,5),P(4,5,{status:'done'})];state.user.dept='KHO';R.nv=wfFlowHTML();R.mo=[wfFlAt()];
W.d.all=true;W.d.sees=false;R.phong=wfFlowHTML();W.d.all=false;W.d.sees=true;state.user.dept='KT';R.mo.push(wfFlAt());W.d.all=true;R.mo.push(wfFlAt());state.user.dept='';R.ql=wfFlowHTML();""", tmp_path)
    nv, ql = r["nv"], r["ql"]
    assert r["phong"] == nv                         # chỉ xem được phiếu phòng mình thì không ghi "Không có phiếu" ở bước của phòng khác
    o = [x.split("</button>")[0] for x in nv.split("<button")[1:]]
    assert len(o) == 7 and "Bắt đầu" in nv and "Xong" in nv and "1. B1" in o[0]
    assert [" me" in x.split(">")[0] for x in o] == [False, True, True, True, True, False, False]
    assert "phiếu" not in o[1].split(">", 1)[1] and "Kho" in o[1]                 # nhân viên: thấy ai làm, không thấy số phiếu
    assert "Chưa nhận" in nv and "Đã nhận" in nv and "về bước 4" in nv
    q = [x.split("</button>")[0] for x in ql.split("<button")[1:]]
    assert "2 phiếu" in q[1] and "1 trễ" in q[1] and "1 phiếu" in q[5] and "trễ" not in q[5] and "Không có phiếu" in q[0]
    assert " me" not in "".join(x.split(">")[0] for x in q)
    assert r["mo"] == [1, 6, 0]                                                   # nhân viên mở ở bước của phòng mình, quản lý từ bước 1


@node
def test_bam_buoc_hien_cach_lam(tmp_path):
    r = chay("""const D=()=>wfFlSide();R.dau=D();W.fs.t1='s2';R.hai=D();W.fs.t1='s3';R.ba=D();
W.fs={};W.d.tickets[2].todo=true;R.cuatoi=wfFlAt();W.fs.t1='s_da_xoa';R.mat=wfFlAt();""", tmp_path)
    assert "<li>Ghi sản phẩm</li><li>Ghi &lt;lý do&gt;</li>" in r["dau"]           # mỗi dòng một việc, bỏ số / gạch đầu dòng gõ sẵn
    assert "Người tạo phiếu" in r["dau"] and "chuyển cho Ban giám đốc, bước 2: Duyệt hoàn hàng" in r["dau"]
    assert "Chưa có cách làm" in r["hai"] and "Hạn 12 giờ" in r["hai"] and "Duyệt xong" in r["hai"] and "Xem 3 phiếu" in r["hai"]
    assert "<li>" not in r["ba"] and "Nhận hàng, đếm số lượng" in r["ba"]          # một dòng thì không đánh số
    assert "Đã nhận đủ hàng, có ít nhất 1 ảnh hàng hoàn" in r["ba"]
    assert "phiếu hoàn thành" in r["ba"] and "Thiếu hàng:</b> về bước 1: Nhập hàng" in r["ba"]
    assert "Sửa" not in r["ba"]                                                   # không có quyền thiết kế thì không có nút
    assert r["cuatoi"] == 2 and r["mat"] == 2                                     # mở ở bước có phiếu đến lượt mình


@node
def test_cung_nguoi_lam_thi_noi_lam_tiep(tmp_path):
    r = chay("""W.d.steps=[{id:'a',name:'Một',who:{type:'lead',value:'KHO'}},{id:'b',name:'Hai',who:{type:'lead',value:'KHO'}},{id:'c',name:'Ba',role:'Người giao',who:{type:'pick',depts:['KHO']}}];
W.fs.t1='a';R.a=wfFlSide();W.fs.t1='b';R.b=wfFlSide();""", tmp_path)
    assert "làm tiếp bước 2: Hai" in r["a"] and "chuyển cho Người giao, bước 3: Ba" in r["b"]


@node
def test_dang_sua_thi_khong_mat_chu(tmp_path):
    r = chay("""Q['#wfFd']={};document={querySelectorAll:()=>[]};W.d.design=true;W.fs.t1='s1';R.nut=wfFlSide();wfFlEdit();W.fe.guide='Đang gõ dở';R.form=wfFlSide();
OK=false;wfFlPick(1);R.giu=[wfFlAt(),W.fe.guide,hoi.length];OK=true;wfFlPick(1);R.bo=[wfFlAt(),W.fe];""".replace("document=", "globalThis.document="), tmp_path)
    assert "wfFlEdit()" in r["nut"] and "Đang gõ dở</textarea>" in r["form"]
    assert r["giu"] == [0, "Đang gõ dở", 1] and r["bo"] == [1, None]


@node
def test_phieu_o_buoc_da_bo_khong_dem_vao_buoc_cuoi(tmp_path):
    r = chay("""W.d.tickets=[P(1,2),P(2,6)];R.h=wfFlowHTML();R.n=wfFlTk(2).length;W.d.tickets.pop();R.k=wfFlowHTML();""", tmp_path)
    assert r["n"] == 1 and "1 phiếu đang ở bước không còn trong quy trình" in r["h"] and "không còn trong" not in r["k"]


@node
def test_buoc_gui_duyet_noi_ro_ai_duyet(tmp_path):
    r = chay("""W.meta.approvers={mgr:'BGĐ / quản lý quy trình',lead:'Trưởng phòng'};const s={name:'x',mode:'review',check:'Đủ ảnh'};
R.a=wfFlDone({...s,approver:{type:'lead',value:'KHO'}});R.b=wfFlDone(s);R.c=wfFlDone({name:'x',mode:'approve'});""", tmp_path)
    assert r == {"a": "Đủ ảnh, Trưởng phòng Kho duyệt", "b": "Đủ ảnh, BGĐ / quản lý quy trình duyệt", "c": ""}


def test_doi_nguoi_lam_thi_bo_vai_mac_dinh(admin):
    s = workflow.template("xld")["steps"]
    s[4] = {**s[4], "who": {"type": "dept", "value": "KHO"}}
    assert admin.post(f"{W}/templates/xld", json={"steps": s}).status_code == 200
    assert [x["role"] for x in bang(admin, "xld")["steps"]][2:5] == ["Người đóng gói", "", ""]


@node
def test_hang_cua_minh(tmp_path):
    r = chay(XLD + """const m=S=>wfFlLanes(S).L.map(l=>l.me);W.meta.me='a';const S2=L(['x',{lane:[],who:{type:'creator'}}],['x',{lane:[],who:{type:'people',users:['a']}}],['BGD']);
state.user.dept='BGD';R.nv=m(S2);W.d.manage=true;R.sep=m(S2);""", tmp_path)
    assert r == {"nv": [True, True, True], "sep": [False, True, True]}            # người quản lý: hàng người tạo phiếu không tô


def test_dang_go_do_cach_lam_thi_trang_khong_tu_mat():
    assert "wfFlLeave()" in khoi("function wfGo(", "function wfStored(") and "wfFlDirty()" in khoi("function appCanReload(", "function liveChip(")
    assert SRC.count("wfFlDirty()||wfTkDirty()") == 1                             # đóng / tải lại tab: trình duyệt hỏi lại


@node
def test_dien_thoai_bam_buoc_thi_cuon_toi_cach_lam(tmp_path):
    r = chay("""let n=0;Q['#wfFd']={scrollIntoView:()=>n++};globalThis.document={querySelectorAll:()=>[]};wfFlPick(1);R.may=n;innerWidth=375;wfFlPick(2);R.dt=n;""", tmp_path)
    assert r == {"may": 0, "dt": 1}


@node
def test_tu_phieu_mo_so_do_dung_buoc(tmp_path):
    js = """W.meta.templates=[{code:'t9',steps:[{id:'s1'},{id:'s9'},{id:'s7'}]}];W.tk={t:{tpl:'t9',step:1,steps:[{id:'s1'},{id:'s7'}]}};W.mode='report';let di=[];globalThis.wfResetF=()=>di.push('loc');globalThis.wfGo=(...a)=>di.push(a);
globalThis.wfTkClose=()=>false;wfTkFlow();R.giu=[di.length,W.mode];globalThis.wfTkClose=()=>true;wfTkFlow();R.mo=[di,W.mode,W.fs.t9];"""
    r = chay(js, tmp_path)
    assert r["giu"] == [0, "report"]                                              # còn ghi chú chưa gửi và chọn ở lại: không đi đâu
    assert r["mo"] == [["loc", ["board", "t9"]], "flow", "s7"]      # đứng ở đúng bước của phiếu dù quy trình đã chen thêm bước
    assert "wfTkFlow()" in khoi("function wfTkSteps(", "function wfTkTodo(")


@node
def test_dia_chi_ba_muc(tmp_path):
    r = node_chay("""const wfInit=()=>{};const state={wf:{tpl:'t1',view:'',mode:'flow',pm:'list'}},W=state.wf;let location;const R={};
""" + khoi("const WF_AT=", "function wfHashGo(") + """
for(const h of ['#workflow/board/t1','#workflow/board/t1/phieu','#workflow/board/t1/huong-dan','#workflow/board/t1/report','#workflow/board/t2']){location={hash:h};wfRoute();R[h]=[W.mode,wfHash()]}
console.log(JSON.stringify(R));""", tmp_path)
    assert {k: v[0] for k, v in r.items()} == {"#workflow/board/t1": "list", "#workflow/board/t1/phieu": "list", "#workflow/board/t1/huong-dan": "flow",
                                                  "#workflow/board/t1/report": "report", "#workflow/board/t2": "list"}
    assert all(k.replace("/phieu", "") == v[1] for k, v in r.items())             # địa chỉ cũ /phieu vẫn mở được


@node
def test_danh_sach_khong_lap_quy_trinh_da_ghim(tmp_path):
    r = node_chay("""const state={wf:{fold:{},sq:'',meta:{templates:[{code:'a',name:'A',grp:'G',prefix:'A'},{code:'b',name:'B',grp:'G',prefix:'B'},{code:'c',name:'C',grp:'H',prefix:'C'}]}}};let ghim=['a','c'];const R={};
const evNoAcc=x=>x.toLowerCase(),esc=x=>x,ic=()=>'',wfPins=()=>ghim,wfPinned=()=>ghim.map(c=>state.wf.meta.templates.find(t=>t.code===c)),wfGalCard=t=>`{${t.code}}`;
""" + khoi("const wfByGroup=", "const wfTplOpts=") + "\n" + khoi("function wfGalList(", "function wfGalHTML(") + """
const M=()=>wfGalList().match(/\\{\\w\\}/g).join('');R.ghim=M();R.nhom=wfGalList().includes('H</span>');ghim=[];R.bo=M();ghim=['a','b','c'];R.het=M();console.log(JSON.stringify(R));""", tmp_path)
    assert r == {"ghim": "{a}{c}{b}", "nhom": False, "bo": "{a}{b}{c}", "het": "{a}{b}{c}"}


def test_muc_phieu_gon():
    b = khoi("function wfBoardHTML(", "const wfKTicketCol=") + khoi("function wfKBody(", "// Vẽ lại phần thẻ")
    # Quy trình đã bỏ mục "Lộ trình"; màn "Lộ trình" của trang Ra mắt sản phẩm (khối hàm lch… + CSS riêng) là trang khác
    a = SRC.index("// Ra mắt sản phẩm (app/launch.py")
    c = SRC.index("/* Ra mắt sản phẩm (trang 'launch'")
    khac = SRC.replace(SRC[a:SRC.index("// Rê chuột vào số doanh số", a)], "").replace(SRC[c:SRC.index("</style>", c)], "")
    assert "Lộ trình" not in khac and "Cách dùng" not in b
    assert b.index("'Phiếu',tk") < b.index("'flow','Hướng dẫn'") < b.index("'report','Báo cáo'") and "Lọc, sắp xếp" in b
    assert "W.mode=W.pm" in khoi("function wfOpenTpl(", "function wfGalCard(")     # mở quy trình là thấy phiếu


@node
def test_nut_hoi_o_dau_cot(tmp_path):
    r = node_chay("""const state={wf:{tpl:'t1',kg:{}}},W=state.wf,esc=x=>x,R={};""" + khoi("const wfKQ=", "function wfKBody(") + """
R.dong=wfKQ({id:'s1',guide:'Đếm hàng'},'0','Kho');W.kg['t1/s1']=1;R.mo=wfKQ({id:'s1',guide:'Đếm hàng'},'0','Kho');R.khong=wfKQ({id:'s2'},'1','x');console.log(JSON.stringify(R));""", tmp_path)
    assert 'aria-expanded="false"' in r["dong"][0] and "hidden" in r["dong"][1] and "Đếm hàng" in r["dong"][1]
    assert 'aria-expanded="true"' in r["mo"][0] and "hidden" not in r["mo"][1]
    assert r["khong"] == ["", ""]