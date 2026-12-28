"""Sự Kiện Lớn: người phụ trách là tài khoản CRM, ngày bắt đầu, chuông báo, tích lưu ý trước khi Xong. Kiểm qua API như trang đang gọi. Tên giả."""
from datetime import datetime

import pytest

from app import db, events

from conftest import add_user, login
from test_events_khung import EV, UI, khung, luu_khung, luu_y, tao, xem
from test_events_tabs import NODE, _node


@pytest.fixture()
def sk(client):
    """dp: điều phối (Trưởng nhóm sale); an, binh: Marketing, chỉ xem; hai người cùng tên hiển thị "Lan"; khach: không mở được trang Sự kiện."""
    add_user("dp", "lead", "SALE", display_name="Điều Phối")
    add_user("an", "mkt", "MKT", display_name="Nguyễn An")
    add_user("binh", "mkt", "MKT", display_name="Trần Bình")
    add_user("lan1", "mkt", "MKT", display_name="Lan")
    add_user("lan2", "hcns", "HCNS", display_name="Lan")
    with db.cursor() as con:
        con.execute("INSERT INTO roles(code,name,pages,scope,perms) VALUES('trong','Không trang','[]','own','[]')")
    add_user("khach", "trong", "KT", display_name="Kế Toán")
    client.eid = tao(client)
    return client


def viec(c, eid=None, tid="t08"):
    return next(t for t in xem(c, eid)["tasks"] if t["tid"] == tid)


def sua(c, t, eid=None, **b):
    return c.post(f"/api/events/{eid or c.eid}/task", json={"id": t["id"], **b})


def chuong(c, who):
    return [(r["text"], r["link"]) for r in login(c, who).get("/api/notif").json()["rows"]]


# ---------------------------------------------------------------- người phụ trách

def test_danh_sach_nguoi_phu_trach(sk):
    P = {p["username"]: p for p in login(sk, "an").get("/api/events/people").json()}
    assert P["an"] == {"username": "an", "name": "Nguyễn An", "dept": "MKT", "on": True}
    assert P["khach"]["on"] is False                                                    # không mở được trang Sự kiện thì không giao được
    assert login(sk, "khach").get("/api/events/people").status_code == 403


def test_giao_viec_cho_tai_khoan(sk):
    t = viec(sk)
    assert sua(sk, t, owner_user="an").status_code == 200
    assert (viec(sk)["owner"], viec(sk)["owner_user"]) == ("Nguyễn An", "an")
    for ai in ("khach", "khongco"):
        assert sua(sk, t, owner_user=ai).status_code == 400 and viec(sk)["owner_user"] == "an"
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET display_name='Nguyễn Văn An' WHERE username='an'")
    assert viec(sk)["owner"] == "Nguyễn Văn An"                                          # đổi tên hiển thị thì việc theo tên mới
    assert sua(sk, t, owner_user="").status_code == 200 and (viec(sk)["owner"], viec(sk)["owner_user"]) == ("", None)


def test_ten_go_tay_chi_gan_khi_khop_mot_nguoi(sk):
    t = viec(sk)
    for ten, tk in (("nguyễn  an", "an"), ("Lan", None), ("An và Bình", None)):
        assert sua(sk, t, owner=ten).status_code == 200                                 # trang mở từ bản cũ chỉ gửi chữ tên
        assert viec(sk)["owner_user"] == tk, ten
    assert viec(sk)["owner"] == "An và Bình"
    sua(sk, t, owner_user="lan1")
    sua(sk, t, owner="Lan", note="x")                                                   # tên trùng nhưng không đổi: giữ đúng người đã chọn
    assert viec(sk)["owner_user"] == "lan1"


def test_viec_cu_duoc_gan_mot_lan_luc_nang_cap(sk):
    with db.cursor() as con:
        for tid, ten in (("t01", "Trần Bình"), ("t02", "Lan"), ("t03", "Kế Toán"), ("t04", "Đội mới")):
            con.execute("UPDATE event_tasks SET owner=?, owner_user=NULL WHERE event_id=? AND tid=?", (ten, sk.eid, tid))
    events.upgrade()
    assert [(viec(sk, tid=k)["owner"], viec(sk, tid=k)["owner_user"]) for k in ("t01", "t02", "t03", "t04")] == [
        ("Trần Bình", "binh"), ("Lan", None), ("Kế Toán", None), ("Đội mới", None)]


def test_truong_nguoi_phu_trach_chinh(sk):
    f = khung(sk)
    fid = f["fields"][0]["fid"]
    assert (f["fields"][0]["name"], f["fields"][0]["type"]) == ("Người phụ trách chính", "user")
    b = {"name": "Hội chợ", "date": "2027-05-01", "frame": f["id"]}
    assert sk.post("/api/events", json={**b, "info": {fid: "khongco"}}).status_code == 400
    assert xem(sk, tao(sk, info={fid: "an"}))["event"]["info"] == {fid: "an"}


# ---------------------------------------------------------------- ngày bắt đầu

def test_ngay_bat_dau_va_han(sk):
    t = viec(sk)
    assert sua(sk, t, start=-15, off=-9).status_code == 200 and (viec(sk)["start"], viec(sk)["off"]) == (-15, -9)
    for sai in ({"start": -5}, {"start": -15, "off": -20}, {"off": 731}, {"start": "x"}):
        assert sua(sk, t, **sai).status_code == 400, sai
    assert (viec(sk)["start"], viec(sk)["off"]) == (-15, -9)
    assert sua(sk, t, off=-20).status_code == 200 and viec(sk)["start"] == -20            # trang cũ chỉ dời hạn: bắt đầu không vượt hạn
    assert sua(sk, t, start=None).status_code == 200 and viec(sk)["start"] is None
    assert sua(login(sk, "an"), t, start=-30).status_code == 403
    r = login(sk, "an").post(f"/api/events/{sk.eid}/task", json={"text": "Đặt hoa", "dept": "MKT", "step": "b2", "start": -4, "off": -2})
    assert next(x for x in xem(sk)["tasks"] if x["id"] == r.json()["id"])["start"] == -4


def test_khung_mau_co_ngay_bat_dau(sk):
    f = khung(sk)
    v = f["steps"][1]["tasks"][0]
    assert v["start"] is not None and v["start"] <= v["off"]
    v["start"] = -18
    assert luu_khung(sk, f).status_code == 200 and viec(sk, tao(sk))["start"] == -18
    f = khung(sk)
    f["steps"][1]["tasks"][0]["start"] = 5
    assert luu_khung(sk, f).status_code == 400


# ---------------------------------------------------------------- chuông

def test_bao_khi_giao_viec_kem_luu_y(sk):
    t = viec(sk)
    luu_y(sk, "In thử một bản trước", task_id=t["id"])
    luu_y(sk, "Để logo đủ lớn", task_id=t["id"], level=1)
    luu_y(sk, "Ý của việc khác", task_id=viec(sk, tid="t09")["id"], level=1)
    sua(sk, t, owner_user="an")
    (chu, link), = chuong(sk, "an")
    assert "Thiết kế backdrop" in chu and "Hội khách" in chu and "19/02" in chu and "Ý của việc khác" not in chu
    assert chu.index("Để logo đủ lớn") < chu.index("In thử một bản trước")                 # quan trọng trước
    assert link == f"#events?tab=su-kien-lon&ev={sk.eid}&task={t['id']}"
    login(sk, "dp")
    sua(sk, t, owner_user="an", note="sửa ghi chú")
    assert len(chuong(sk, "an")) == 1                                                    # không đổi người thì không báo lại
    sua(login(sk, "binh"), t, owner_user="binh")
    assert chuong(sk, "binh") == []                                                      # tự nhận việc


def test_ten_su_kien_khong_lap_chu(sk):
    b = tao(sk, name="Sự kiện Mùa Xuân")
    sua(sk, viec(sk, b), b, owner_user="an")
    assert "ở Sự kiện Mùa Xuân" in chuong(sk, "an")[0][0]


def test_viec_da_xong_thi_khong_bao(sk):
    t = viec(sk)
    sua(sk, t, status="done", owner_user="an")
    assert chuong(sk, "an") == []
    sua(login(sk, "dp"), t, status="todo")                                               # mở lại việc thì người phụ trách phải biết
    assert "Bạn được giao việc" in chuong(sk, "an")[0][0]


def test_giao_viec_da_tre_thi_noi_ro(sk):
    sk.post("/api/events", json={"id": sk.eid, "name": "Hội khách", "date": "2026-01-05"})
    sua(sk, viec(sk), owner_user="an")
    assert "đã trễ hạn 26/12" in chuong(sk, "an")[0][0]


def test_tin_dai_khong_mat_luu_y(sk):
    dai = "Chuẩn bị rất nhiều thứ cho buổi gặp khách " * 4
    login(sk, "dp")
    for i, off in enumerate((-20, -19, -18, -9, -9, -9)):
        v = sk.post(f"/api/events/{sk.eid}/task", json={"text": f"{i} {dai}", "dept": "MKT", "step": "b2", "off": off, "owner_user": "an"}).json()["id"]
        luu_y(sk, f"Lưu ý số {i}", task_id=v, level=1)
    assert nhac(sk, (2, 20)) == 1
    chu = chuong(sk, "an")[0][0]
    assert len(chu) < 500 and all(f"Lưu ý số {i}" in chu for i in range(3))


def test_nhac_ca_viec_xa_ngay_su_kien(sk):
    t = viec(sk, tid="t31")
    sua(sk, t, off=90, owner_user="an")
    assert events.remind(datetime(2027, 5, 29, 9, 0)) == 1 and events.remind(datetime(2027, 5, 31, 9, 0)) == 1
    sua(login(sk, "dp"), t, owner_user="binh")
    assert events.remind(datetime(2027, 9, 1, 9, 0)) == 0                                # quá hạn lâu rồi thì thôi


def test_lam_giong_su_kien_cu_bao_gop_mot_tin(sk):
    for tid in ("t08", "t09"):
        sua(sk, viec(sk, tid=tid), owner_user="an")
    sua(sk, viec(sk, tid="t10"), owner="Đội ngoài", start=-9)
    n = len(chuong(sk, "an"))
    login(sk, "dp")
    b = tao(sk, clone_from=sk.eid, name="Hội khách 2")
    assert (viec(sk, b)["owner_user"], viec(sk, b, "t10")["owner"], viec(sk, b, "t10")["start"]) == ("an", "Đội ngoài", -9)
    A = chuong(sk, "an")
    assert len(A) == n + 1 and "2 việc" in A[0][0] and "Hội khách 2" in A[0][0] and A[0][1].endswith(f"&ev={b}")


def nhac(c, d, h=9):
    return events.remind(datetime(2027, *d, h, 0))


def test_nhac_sap_den_han_va_tre_han_moi_han_mot_lan(sk):
    a, b = viec(sk), viec(sk, tid="t09")                                                  # hạn 19/02 và 22/02
    luu_y(sk, "Để logo đủ lớn", task_id=a["id"], level=1)
    sua(sk, a, owner_user="an")
    sua(sk, b, owner_user="an")
    n = len(chuong(sk, "an"))
    assert nhac(sk, (2, 17)) == 0 and nhac(sk, (2, 18), 7) == 0                            # chưa tới, hoặc ngoài giờ
    assert nhac(sk, (2, 18)) == 1 and nhac(sk, (2, 18), 15) == 0 and nhac(sk, (2, 19)) == 0
    chu, link = chuong(sk, "an")[0]
    assert "Sắp đến hạn" in chu and "Thiết kế backdrop" in chu and "Để logo đủ lớn" in chu and "teaser" not in chu and link.endswith(f"&task={a['id']}")
    assert nhac(sk, (2, 21)) == 1 and nhac(sk, (2, 22)) == 0
    chu, link = chuong(sk, "an")[0]
    assert "Trễ hạn" in chu and "Thiết kế backdrop" in chu and "Sắp đến hạn" in chu and "teaser" in chu and "&task=" not in link
    sua(login(sk, "dp"), a, status="done", ticks={x["id"]: True for x in xem(sk)["solutions"]})
    sk.post("/api/events", json={"id": sk.eid, "name": "Hội khách", "date": "2027-03-11"})
    assert nhac(sk, (3, 4)) == 1 and "Thiết kế" not in chuong(sk, "an")[0][0]              # đổi ngày sự kiện: nhắc theo hạn mới, việc xong thì thôi
    assert len(chuong(sk, "an")) == n + 3


def test_doi_nguoi_thi_nguoi_moi_van_duoc_nhac(sk):
    a = viec(sk)
    sua(sk, a, owner_user="an")
    assert nhac(sk, (2, 18)) == 1
    sua(login(sk, "binh"), a, owner_user="binh")                                         # tự nhận: không báo giao việc, nhưng vẫn được nhắc hạn
    assert nhac(sk, (2, 18)) == 1 and "Sắp đến hạn" in chuong(sk, "binh")[0][0]


def test_khong_nhac_nguoi_het_quyen_va_su_kien_da_tong_ket(sk):
    a = viec(sk)
    sua(sk, a, owner_user="an")
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='an'")
    assert nhac(sk, (2, 20)) == 0
    sua(sk, a, owner_user="binh")
    with db.cursor() as con:
        con.execute("UPDATE events SET phase=5 WHERE id=?", (sk.eid,))
    assert nhac(sk, (2, 21)) == 0


# ---------------------------------------------------------------- tích lưu ý trước khi Xong

def test_quan_trong_phai_tich_moi_xong_duoc(sk):
    t = viec(sk)
    a = luu_y(sk, "Để logo đủ lớn", task_id=t["id"], level=1)
    b = luu_y(sk, "In thử trước", task_id=t["id"], level=1)
    luu_y(sk, "Tham khảo mẫu cũ", task_id=t["id"])
    login(sk, "an")
    r = sua(sk, t, status="done")
    assert r.status_code == 400 and "Để logo đủ lớn" in r.json()["detail"] and viec(sk)["status"] == "todo"
    assert sua(sk, t, status="done", ticks={a: True}).status_code == 400
    assert all(not s["done"] for s in xem(sk)["solutions"])                               # không xong được thì cũng chưa ghi gì
    assert sua(sk, t, ticks={a: True}).status_code == 200
    assert [s["done"] and s["done"]["by"] for s in xem(sk)["solutions"] if s["level"]] == ["Nguyễn An", None]
    login(sk, "binh")
    assert sua(sk, t, status="done", ticks={b: True}).status_code == 200 and viec(sk)["status"] == "done"
    assert [s["done"] and s["done"]["by"] for s in xem(sk)["solutions"] if s["level"]] == ["Nguyễn An", "Trần Bình"]
    sua(sk, t, status="doing", ticks={a: False})
    assert [bool(s["done"]) for s in xem(sk)["solutions"] if s["level"]] == [False, True]       # chỉ đổi đúng ô vừa bấm


def test_luu_y_doi_sang_viec_khac_thi_phai_tich_lai(sk):
    t, u = viec(sk), viec(sk, tid="t09")
    a = luu_y(sk, "Để logo đủ lớn", task_id=t["id"], level=1)
    sua(sk, t, ticks={a: True})
    sk.post(f"/api/events/{sk.eid}/lesson", json={"id": a, "task_id": u["id"]})
    assert sua(sk, u, status="done").status_code == 400 and sua(sk, t, status="done").status_code == 200


def test_luu_y_cua_buoc_khong_chan(sk):
    luu_y(sk, "Họp nhanh đầu tuần", step="b2", level=1)
    luu_y(sk, "Dự phòng trời mưa", level=1)
    assert sua(sk, viec(sk), status="done").status_code == 200


# ---------------------------------------------------------------- giao diện

TL = "process.env.TZ='UTC';" + UI + EV + """
state.user.username='an';state.evPpl=[{username:'an',name:'Nguyễn An',dept:'KHO',on:true},{username:'b',name:'Trần <b>',dept:'SALE',on:true},{username:'cu',name:'Người Cũ',dept:'SALE',on:false}];
const ngay=n=>{const d=new Date();d.setDate(d.getDate()+n);return iso(d)};
const T=(id,phase,start,off,o)=>({id,phase,start,off,status:'todo',dept:'SALE',text:'Việc '+id,owner:'',owner_user:null,deps:[],waiting:[],blocks:[],kpi:'',note:'',...o});
let modal='';globalThis.evDnD=()=>{};D['#evView']={innerHTML:''};D['#evDept2']={};
"""


@NODE
def test_ui_timeline(tmp_path):
    r = _node(TL + """
state.ev.event.date=ngay(3);state.ev.tasks=[T(1,0,-10,-8),T(2,1,-4,-1,{owner:'Nguyễn An',owner_user:'an',status:'doing'}),T(3,1,null,2,{dept:'KHO',owner:'Đội <i>'}),T(4,2,-6,-5,{status:'done'})];
const v=()=>{evTime();return D['#evView'].innerHTML};let h=v();const nhom=h=>[...h.matchAll(/scope="rowgroup">([^ <][^<]*?) </g)].map(m=>m[1]);
R.buoc=nhom(h);R.viec=[1,2,3,4].map(i=>h.includes('>Việc '+i+'<'));R.nay=h.includes('Hôm nay');R.ngay=h.includes('Ngày sự kiện');R.tre=h.split('>Trễ<').length-1;R.html=h.includes('<i>')||h.includes('Chuẩn <b>');
R.rong=(h.match(/evbar evs-doing" style="left:[\\d.]+%;width:([\\d.]+)%/)||[])[1];R.mot=(h.match(/evbar evs-todo" style="left:[\\d.]+%;width:([\\d.]+)%/)||[])[1];
state.ev.event.date=ngay(40);R.som=v().includes('Hôm nay');state.ev.event.date=ngay(3);state.evBy='nguoi';R.nguoi=nhom(v());state.evDept='KHO';R.kho=nhom(v());state.evDept='';state.evMine=true;R.toi=nhom(v());
state.evMine=false;state.ev.event.date='';state.evBy='buoc';h=v();R.khong_ngay=[h.includes('Hôm nay'),h.includes('D-10 → D-8'),h.includes('Trễ')];
state.ev.tasks=[];R.trong=v().includes('Không có việc nào');console.log(JSON.stringify(R));""", tmp_path)
    assert r["buoc"] == ["Bước 1. Lên kế hoạch", "Bước 2. Chuẩn &lt;b&gt;bị&lt;/b&gt;", "Bước 3. Hậu kiểm"] and r["viec"] == [True] * 4
    assert r["nay"] and r["som"] and r["ngay"] and r["tre"] == 1 and not r["html"]
    assert abs(float(r["rong"]) / float(r["mot"]) - 4) < .05                              # từ D-4 tới D-1 dài gấp 4 việc làm trong một ngày
    assert r["nguoi"] == ["Chưa giao người", "Đội &lt;i&gt;", "Nguyễn An"] and r["kho"] == ["Đội &lt;i&gt;"] and r["toi"] == ["Nguyễn An"]
    assert r["khong_ngay"] == [False, True, False] and r["trong"]


@NODE
def test_ui_bat_dau_va_xong_hien_luu_y(tmp_path):
    r = _node(TL + """
state.ev.event.date=ngay(3);state.ev.tasks=[T(1,0,-2,-1),T(2,0,-2,-1)];const N=(id,level,o)=>({id,level,task_id:1,step:'b1',body:'Ý '+id,own:true,done:null,...o});
state.ev.solutions=[N(1,1),N(2,0),N(3,1,{done:{by:'Bình',at:'2027-01-02T09:00:00'}}),N(4,1,{body:'Việc 1'})];
D['#modalBody']={style:{},setAttribute(){},set innerHTML(x){modal=x},get innerHTML(){return modal},querySelector:()=>null};D['#modal']={classList:{add(){}}};document.activeElement=null;globalThis.requestAnimationFrame=()=>{};globalThis.setTimeout=()=>{};
let O=[];document.querySelectorAll=s=>s==='.evTk'?O:[];const thu=async f=>{modal='';sent=[];toasts=[];try{await f()}catch(e){if(!/evLoad|undefined|null/.test(String(e)))throw e}return {gui:(sent.find(x=>x[1])||[])[1]||null,ys:[1,2,3,4].map(i=>modal.includes('Ý '+i)),tich:modal.split('class="evTk"').length-1,bao:toasts.length}};
evReload=async()=>{};R.bat_dau=await thu(()=>evTaskSet(1,'doing'));R.xong=await thu(()=>evTaskSet(1,'done'));
O=[{value:'1',checked:false,dataset:{was:'0'}}];R.chua=await thu(()=>evAskGo(1,'done'));O[0].checked=true;R.du=await thu(()=>evAskGo(1,'done'));O=[];
R.thuong=await thu(()=>evTaskSet(2,'doing'));state.ev.tasks[0].status='doing';R.lui=await thu(()=>evTaskSet(1,'todo'));console.log(JSON.stringify(R));""", tmp_path)
    assert (r["bat_dau"]["gui"], r["bat_dau"]["ys"], r["bat_dau"]["tich"]) == (None, [True, True, True, False], 0)     # câu đã thành chính việc đó thì thôi
    assert (r["xong"]["gui"], r["xong"]["ys"], r["xong"]["tich"]) == (None, [True, False, False, False], 1)            # chỉ còn câu quan trọng chưa tích
    assert r["chua"]["gui"] is None and r["chua"]["bao"] == 1
    assert r["du"]["gui"] == {"id": 1, "status": "done", "ticks": {"1": True}}
    assert r["thuong"]["gui"] == {"id": 2, "status": "doing"} and r["lui"]["gui"] == {"id": 1, "status": "todo"}


@NODE
def test_ui_chon_nguoi_va_ngay(tmp_path):
    r = _node(TL + """
const O=(v,d)=>evPplOpts(v,d);R.moi=O(null,'SALE');R.cu=O('cu','KHO');
R.la=O('moi','SALE');state.ev.tasks=[];const luu=state.evPpl;state.evPpl=[];R.rong=evPplOpts('an','KHO','Nguyễn An');state.evPpl=luu;
state.ev.event.date='2027-03-01';R.o=evDayIn('x','Hạn',-10);R.trong=evDayIn('x','Bắt đầu',null);const doc=v=>{D['#x']={value:v};return evDayGet('x')};R.doc=['2027-02-19','2027-03-29',''].map(doc);
R.span=[evSpan({start:-15,off:-10}),evSpan({start:-10,off:-10}),evSpan({start:null,off:0})];state.ev.event.date='';R.so=[evDayIn('x','Hạn',-10).includes('type="number"'),doc('-7'),doc('')];
const F={fid:'f1',name:'Người phụ trách chính',type:'user',options:[]};R.ten=evFdV(F,'an');R.nhap=evFdIn(F,'b');R.toi=[evMine({owner_user:'an'}),evMine({owner:'Nguyễn An',owner_user:'b'})];console.log(JSON.stringify(R));""", tmp_path)
    assert "Nguyễn An" in r["moi"] and "Người Cũ" not in r["moi"] and r["moi"].index("Trần &lt;b&gt;") < r["moi"].index("Nguyễn An")   # phòng của việc đứng trước
    assert 'value="moi" selected' in r["la"] and '<option value="an" selected>Nguyễn An</option>' in r["rong"]     # chưa tải được danh sách: không tự đổi thành Chưa giao
    assert 'value="cu" selected' in r["cu"]                                               # người đang chọn mà hết quyền vẫn hiện
    assert 'type="date"' in r["o"] and 'value="2027-02-19"' in r["o"] and 'value=""' in r["trong"] and r["doc"] == [-10, 28, None]
    assert r["span"] == ["14/02 → 19/02", "19/02", "01/03"] and r["so"] == [True, -7, None]
    assert r["ten"] == "Nguyễn An" and 'value="b" selected' in r["nhap"] and r["toi"] == [True, False]


@NODE
def test_ui_nhan_hom_nay_khong_bi_cot_ten_viec_che(tmp_path):
    """Chữ nằm bên trái vạch phải còn đủ chỗ trước mép trái (cột tên việc luôn đè lên mép đó)."""
    r = _node(TL + """
const cho=b=>{evTime();const h=D['#evView'].innerHTML,w=+h.match(/min-width:(\\d+)px/)[1];return parseFloat(h.match(new RegExp('--'+b+':([0-9.]+)%'))[1])/100*w};
const O=(ngayD,a,b)=>{state.ev.event.date=ngay(ngayD);state.ev.tasks=[T(1,0,a,a+1),T(2,1,b-1,b)]};
O(42,-30,30);R.sat_mep=cho('now');O(20,-10,5);R.it_viec=cho('now');O(130,-100,30);R.dai=cho('now');
O(-10,2,20);R.sau_ngay=cho('ev');console.log(JSON.stringify(R));""", tmp_path)
    assert min(r["sat_mep"], r["it_viec"], r["dai"]) >= 70 and r["sau_ngay"] >= 105, r


@NODE
def test_ui_tin_mau_khi_chua_co_ten_khach(tmp_path):
    r = _node(TL + """
state.ev.event.name='Hội thảo';const M=n=>EV_TPL.map(t=>evFill(t.t,{name:$fc(n),sale:'An'}));R.trong=M('');R.ten=M('Chị Lan');
R.mau=evFill(EV_TPL[0].t,{name:'{ten}',sale:'{sale}'});console.log(JSON.stringify(R));""", tmp_path)
    assert not [x for x in r["trong"] if "chị chị" in x.lower() or "  " in x or " ," in x or "{" in x]
    assert r["trong"][0].startswith("Dạ em chào chị, em là An") and r["trong"][1].startswith("Chị ơi, em gửi")
    assert all("chị Lan" in x or "Chị Lan" in x for x in r["ten"]) and "chào chị {ten}, em là {sale}" in r["mau"]
