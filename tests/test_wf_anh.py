"""Quy trình: ảnh trong cách làm từng bước. API qua HTTP, hàm giao diện chạy bằng Node. Dữ liệu giả."""
import base64
import json

from app import db, workflow
from conftest import add_user, login
from test_wf_handoff_ui import node
from test_wf_kanban import khoi, node_chay
from test_wf_sodo import W, bang, chay, luu

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 40).decode()


def tep(c, mime="image/png", data=PNG):
    r = c.post("/api/files", json={"mime": mime, "data": data, "name": "anh.png"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def sua(c, guide, pics=None, i=0, **b):
    s = bang(c)["steps"][i]
    return luu(c, **{"step": s["id"], "short": s["short"], "guide": guide, "old": s.get("guide") or "", **({"pics": pics} if pics is not None else {}), **b})


def anh(c, i=0):
    return [(p["l"], p["f"]) for p in bang(c)["steps"][i].get("pics") or []]


def test_luu_anh_theo_dong_khong_tao_phien_ban(admin):
    a, b = tep(admin), tep(admin)
    cu = bang(admin)["steps"][0]["guide"]
    assert "pics" not in bang(admin)["steps"][0]
    assert sua(admin, cu, [{"l": 0, "f": a}]).status_code == 200
    assert anh(admin) == [(0, a)] and workflow.template("hoankho")["ver"] == 1
    assert bang(admin)["steps"][0]["pics"][0]["at"] == workflow._now().date().isoformat()
    assert sua(admin, "Mở KiotViet\n\nChọn đơn\nBấm Trả hàng", [{"l": 2, "f": b}, {"l": 0, "f": a}]).status_code == 200
    assert anh(admin) == [(0, a), (2, b)]                       # xếp theo dòng, dòng trống không tính
    assert sua(admin, "Mở KiotViet", []).status_code == 200
    assert "pics" not in bang(admin)["steps"][0]


def test_anh_khong_hop_le(admin):
    a, pdf = tep(admin), tep(admin, "application/pdf", base64.b64encode(b"%PDF-1.4 thu").decode())
    for p in ([{"l": 5, "f": a}], [{"l": -1, "f": a}], [{"l": 0, "f": pdf}], [{"l": 0, "f": "crm.db"}], [{"l": 0, "f": "A" * 24 + ".png"}],
              [{"l": 0, "f": a}] * 9, "x", [{"f": a}], ["x"]):
        assert sua(admin, "Một dòng", p).status_code == 400, p
    assert sua(admin, "", [{"l": 0, "f": a}]).status_code == 400
    assert anh(admin) == []


def test_nguoi_khong_co_quyen_khong_them_duoc_anh(client):
    add_user("nv1", role="sale", dept="SALE")
    workflow._pcache.clear()
    a = tep(login(client, "nv1"))
    assert sua(client, "x", [{"l": 0, "f": a}]).status_code == 403


def test_hai_nguoi_cung_sua_anh(admin):
    a, b = tep(admin), tep(admin)
    g = bang(admin)["steps"][0]["guide"]
    assert sua(admin, g, [{"l": 0, "f": a}], pics0=[]).status_code == 200
    assert sua(admin, g, [{"l": 0, "f": b}], pics0=[]).status_code == 409
    assert sua(admin, g, [{"l": 0, "f": b}], pics0=[a]).status_code == 200 and anh(admin) == [(0, b)]


def test_sua_chu_o_cho_khac_thi_anh_di_theo_dong(admin):
    a, b = tep(admin), tep(admin)
    assert sua(admin, "Một\nHai\nBa", [{"l": 1, "f": a}, {"l": 2, "f": b}]).status_code == 200
    s = workflow.template("hoankho")["steps"]
    s[0] = {k: v for k, v in s[0].items() if k != "pics"} | {"guide": "Mở đầu\nMột\nHai\nBa đã sửa"}
    assert admin.post(f"{W}/templates/hoankho", json={"steps": s}).status_code == 200
    assert anh(admin) == [(2, a), (2, b)]                       # dòng còn nguyên chữ thì theo chữ, dòng đã đổi chữ thì giữ vị trí
    assert sua(admin, "Hai").status_code == 200                 # màn cũ không gửi ảnh: không mất ảnh
    assert anh(admin) == [(0, a), (0, b)]
    s = workflow.template("hoankho")["steps"]                   # đổi chỗ bước khác: ảnh vẫn theo bước của nó
    assert admin.post(f"{W}/templates/hoankho", json={"steps": [s[0], s[2], s[1], *s[3:]]}).status_code == 200
    assert len(anh(admin)) == 2 and anh(admin, 1) == []
    s = workflow.template("hoankho")["steps"]
    s[1]["pics"] = [{"l": 0, "f": "bia-dat"}]                   # Cài đặt không phải chỗ thêm ảnh
    assert admin.post(f"{W}/templates/hoankho", json={"steps": s}).status_code == 200 and anh(admin, 1) == []


def test_danh_so_lai_dong_thi_anh_van_dung_dong(admin):
    a = tep(admin)
    assert sua(admin, "1. Mở đơn\n2. Chọn khách", [{"l": 0, "f": a}]).status_code == 200
    assert sua(admin, "1. Việc mới\n2. Mở đơn\n3. Chọn khách").status_code == 200
    assert anh(admin) == [(1, a)]


def test_cap_nhat_ban_moi_khong_mat_anh(admin):
    a = tep(admin)
    steps = workflow.template("hoankho")["steps"]
    steps[1] |= {"guide": "Bản code cũ\nDòng hai\nDòng ba", "pics": [{"l": 2, "f": a, "at": "2026-12-01"}]}
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET steps=? WHERE code='hoankho'", (json.dumps(steps, ensure_ascii=False),))
    workflow.seed()
    assert bang(admin)["steps"][1]["guide"].startswith("BGĐ xem xét lý do") and anh(admin, 1) == [(1, a)]        # dòng ba không còn: ảnh về dòng cuối


# ---- Giao diện ----
DAU = r"""Q['#wfFd']={};globalThis.document={querySelectorAll:()=>[],activeElement:null};globalThis.dmy=x=>x.split('-').reverse().join('/');W.d.design=true;W.fs.t1='s1';
S[0].guide='1. Mở đơn\nChọn khách\nBấm Lưu';const A=[{l:0,f:'a.jpg',at:'2026-12-20'},{l:2,f:'b.jpg',at:'2026-12-21'}];
"""


@node
def test_buoc_khong_anh_hien_nhu_cu(tmp_path):
    r = chay(DAU + "R.k=wfFlSide();S[0].pics=A;R.c=wfFlSide();", tmp_path)
    assert "<img" not in r["k"] and '<ol class="evguide"><li>Mở đơn</li>' in r["k"]
    assert r["c"].count("<img") == 2 and "/api/files/a.jpg" in r["c"] and "20/12/2026" not in r["c"]      # người xem không thấy ngày của ảnh
    assert ["<img" in x.split("</li>")[0] for x in r["c"].split("<li>")[1:]] == [True, False, True]


@node
def test_phong_to_anh(tmp_path):
    r = chay(DAU + """S[0].pics=A;wfFlPic(0);R.a=Q['#wfFd'].innerHTML;wfFlPic(1);R.b=Q['#wfFd'].innerHTML;wfFlPic(1);R.dong=Q['#wfFd'].innerHTML;
wfFlPic(0);wfFlPick(1);W.fs.t1='s1';R.quay=wfFlSide();""", tmp_path)
    assert "1/2 · Mở đơn" in r["a"] and "Ảnh sau" in r["a"] and "2/2 · Bấm Lưu" in r["b"]
    assert "Thu nhỏ" in r["a"] and "Thu nhỏ" not in r["dong"] and "Thu nhỏ" not in r["quay"]


@node
def test_sua_mac_dinh_la_mot_o_chu(tmp_path):
    r = chay(DAU + """wfFlEdit();R.o=wfFlSide();R.sach=wfFlDirty();wfFeSplit();R.d=wfFlSide();R.sach2=wfFlDirty();W.fe.rows[1].p.push({f:'c.jpg',at:''});R.ban=wfFlDirty();R.gui=wfFePics(W.fe);
W.fe=null;S[0].pics=A;wfFlEdit();R.co=wfFlSide();R.sach3=wfFlDirty();""", tmp_path)
    assert 'id="wfFeG"' in r["o"] and r["o"].count("Thêm ảnh") == 1 and not r["sach"]
    assert 'id="wfFeG"' not in r["d"] and r["d"].count(">Thêm ảnh<") == 3 and not r["sach2"]
    assert r["ban"] and r["gui"] == [{"l": 1, "f": "c.jpg"}]
    assert r["co"].count("<img") == 2 and "20/12/2026" in r["co"] and not r["sach3"]    # đã có ảnh thì mở ra tách dòng sẵn


@node
def test_go_dong(tmp_path):
    r = chay(DAU + r"""S[0].pics=A;wfFlEdit();const o=v=>({value:v});wfFeRow(o('Mở đơn mới'),0);R.g=W.fe.guide;wfFeRow(o('Một\nHai'),1);R.t=W.fe.rows.map(x=>[x.t,x.p.length]);
wfFeRow(o(''),0);R.thieu=wfFeBad(W.fe);wfFeRow(o('x'),0);wfFeRow(o(''),1);R.du=[wfFeBad(W.fe),W.fe.guide,wfFePics(W.fe)];wfFeDel(0,0);R.bo=wfFePics(W.fe);""", tmp_path)
    assert r["g"] == "Mở đơn mới\nChọn khách\nBấm Lưu"
    assert r["t"] == [["Mở đơn mới", 1], ["Một", 0], ["Hai", 0], ["Bấm Lưu", 1]]
    assert "òng 1" in r["thieu"]                                                  # dòng có ảnh mà trống chữ: báo, không lặng lẽ bỏ ảnh
    assert r["du"] == ["", "x\nHai\nBấm Lưu", [{"l": 0, "f": "a.jpg"}, {"l": 2, "f": "b.jpg"}]]
    assert r["bo"] == [{"l": 2, "f": "b.jpg"}]


@node
def test_tai_anh_len_dong(tmp_path):
    r = chay(DAU + """let bao=[],n=0;globalThis.toast=m=>bao.push(m);globalThis.fUpload=async f=>'/api/files/moi'+(++n)+'.jpg';const F=k=>Array.from({length:k},()=>({type:'image/png'}));
wfFlEdit();wfFeSplit();await wfFeAdd(2,F(2));R.p=wfFePics(W.fe);await wfFeAdd(0,[{type:'application/pdf'}]);await wfFeAdd(0,F(7));R.b=[bao.length,wfFePics(W.fe).length];
globalThis.fUpload=async()=>{W.fe=null;return '/api/files/tre.jpg'};await wfFeAdd(0,F(1));R.tre=W.fe;""", tmp_path)
    assert r["p"] == [{"l": 2, "f": "moi1.jpg"}, {"l": 2, "f": "moi2.jpg"}]
    assert r["b"] == [2, 2] and r["tre"] is None                                  # không phải ảnh / quá 8 ảnh: báo và không thêm


@node
def test_xuong_dong_o_dau_dong_thi_anh_theo_chu(tmp_path):
    r = chay(DAU + r"""S[0].pics=A;wfFlEdit();wfFeRow({value:'\nBấm Lưu'},2);R.r=W.fe.rows.map(x=>[x.t,x.p.length]);""", tmp_path)
    assert r["r"] == [["Mở đơn", 1], ["Chọn khách", 0], ["", 0], ["Bấm Lưu", 1]]


@node
def test_roi_trang_khi_dang_tai_anh(tmp_path):
    r = chay(DAU + """Q['#wfFeB']={};wfFlEdit();wfFeSplit();let n=0;globalThis.fUpload=async()=>{if(++n===1){delete Q['#wfFd'];delete Q['#wfFeB']}return '/api/files/x'+n+'.jpg'};
await wfFeAdd(0,[1,2,3].map(()=>({type:'image/png'})));R.p=wfFePics(W.fe).length;R.up=W.fe.rows[0].up;""", tmp_path)
    assert r == {"p": 3, "up": 0}                                                 # quay lại trang vẫn đủ ảnh và lưu được


@node
def test_dang_luu_thi_khong_nhan_them_anh(tmp_path):
    r = chay(DAU + """wfFlEdit();W.fe.saving=true;wfFeSplit(0);R.tach=!!W.fe.rows;W.fe.saving=false;wfFeSplit(0);W.fe.saving=true;let n=0;globalThis.fUpload=async()=>{n++;return '/a/x.jpg'};
await wfFeAdd(0,[{type:'image/png'}]);R.n=n;""", tmp_path)
    assert r == {"tach": False, "n": 0} and "!E||E.saving" in khoi("// Dán ảnh vào cách làm", "// ---- Kiểu xem Danh sách")


@node
def test_nut_hoi_co_xem_anh(tmp_path):
    r = node_chay("""const state={wf:{tpl:'t1',kg:{'t1/s1':1}}},W=state.wf,esc=x=>x,R={};""" + khoi("const wfKQ=", "function wfKBody(") + """
R.k=wfKQ({id:'s1',guide:'Mở đơn'},'0','x')[1];R.c=wfKQ({id:'s1',guide:'Mở đơn',pics:[{l:0,f:'a.jpg'}]},'0','x')[1];console.log(JSON.stringify(R));""", tmp_path)
    assert "Xem ảnh" not in r["k"] and "Xem ảnh" in r["c"] and "<img" not in r["c"]


def test_dan_anh_khi_dang_sua():
    d = khoi("// Dán ảnh vào cách làm", "// ---- Kiểu xem Danh sách")
    assert "getData('text/plain')" in d and "wfFeAdd(" in d                       # dán chữ (kể cả từ Word) thì để trình duyệt dán chữ
    assert "#wfFeB" in khoi("function wfFlRe(", "// Từ phiếu mở")                  # có phiếu mới không vẽ lại phần đang sửa
