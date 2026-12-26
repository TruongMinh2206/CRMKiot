"""Hàng tặng (tab trong trang Hàng hoá, chỉ để theo dõi): logic giao diện chạy bằng Node với dữ liệu giả — lọc / đếm theo kết quả,
tìm theo mã / tên / HĐ / khách, lọc hoá đơn theo mã quà, khoảng ngày, dòng bảng Theo mã hàng / Theo hoá đơn, luật tặng (lọc, gom khối,
sửa nhóm quà), mã 0 đồng không phải quà; quyền trang (chỉ có Hàng tặng vẫn vào được Hàng hoá) và nối dây. Lấy đúng các hàm trong index.html."""
import json
import re
import shutil
import subprocess

import pytest
from test_frontend import HTML

SRC = HTML.read_text(encoding="utf-8")
LINES = SRC.split("\n")
NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")


def dong(dau):
    return next(x for x in LINES if x.startswith(dau))


def khoi(dau, den):
    a = next(i for i, x in enumerate(LINES) if x.startswith(dau))
    return "\n".join(LINES[a:next(i for i in range(a + 1, len(LINES)) if LINES[i].startswith(den))])


def chay(js, tmp_path):
    goc = "\n".join([
        "const iso=d=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;",
        dong("const fmt="), dong("const dmy="), dong("const esc="), dong("const hv="), dong("const evNoAcc="),
        khoi("const GF_V=", "// ----- Hàng tặng: vẽ trang")])
    f = tmp_path / "t.mjs"
    f.write_text(goc + "\nconst R={};\n" + js + "\nconsole.log(JSON.stringify(R));", encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


# /gifts/day giả: 3 mã quà, 3 nhóm hoá đơn (nhóm 2 gộp HĐ chỉ có quà + đơn sửa; nhóm 3 khách lẻ, không có hàng mua)
NGAY = """const d=gfPrep({from:'2026-12-24',to:'2026-12-24',
 codes:[{group:'Quà tặng',code:'QUA1',name:'Máy là tóc giả',brand:'Hãng A',qty:3,returned:0,invoices:1,sellers:['Sale B'],
   note:'KD Sale B lên đơn HD1 mua 34 Serum giả tặng 3 Máy là tóc giả (chương trình mua 8 tặng 1)',km:'dq',km_vn:'HÀNG TẶNG ĐỘC QUYỀN',km_all:['dq'],for:['Serum giả'],verdict:'ok',bad:0},
  {group:'Quà tặng',code:'QUA2',name:'Cọ giả',brand:'Hãng B',qty:5,returned:1,invoices:2,sellers:['Sale C','Sale B'],
   note:'- KD Sale C lên đơn HD2+HD3.01 mua 10 Kem giả tặng 4 Cọ giả (chương trình mua 2 tặng 1)\\n- KD Sale B lên đơn HD4 tặng 1 Cọ giả (chưa có chương trình)',
   km:'hang',km_vn:'HÀNG TẶNG THEO CHƯƠNG TRINH',km_all:['hang','dq'],km_text:'HÀNG TẶNG THEO CHƯƠNG TRINH, HÀNG TẶNG ĐỘC QUYỀN',remark:'tặng thừa 1 Cọ giả',
   for:['Kem giả'],verdict:'over',bad:1},
  {code:'QUA3',name:'Túi giả',qty:1,sellers:'Sale C',km:'none',verdict:'none'}],
 groups:[{key:'i:HD1',day:'2026-12-24',time:'09:15',invoices:[{code:'HD1',status:1,seller:'Sale B'}],customer:{code:'KH1',name:'Đại lý Miền Trung'},seller:'Sale B',
   buys:[{code:'SPA1',name:'Serum giả',qty:34,program:true}],gifts:[{code:'QUA1',name:'Máy là tóc giả',qty:3,max:4,km:'dq',verdict:'ok',for:['Serum giả']}],verdict:'ok',
   note:'KD Sale B lên đơn HD1 mua 34 Serum giả tặng 3 Máy là tóc giả (chương trình mua 8 tặng 1)'},
  {key:'i:HD2',day:'2026-12-24',time:'10:05',invoices:[{code:'HD2',status:3,seller:'Sale C'},{code:'HD3.01',status:1,seller:'Sale B'}],customer:{code:'KH2',name:'Khách 2'},seller:'Sale C',
   buys:[{code:'SPB2',name:'Kem giả',qty:10,program:true},{code:'SPZ9',name:'Không CT',qty:2,program:false}],
   gifts:[{code:'qua2 ',name:'Cọ giả',qty:4,max:5,km:'hang',km_vn:'HÀNG TẶNG THEO CHƯƠNG TRINH',verdict:'over',sellers:['Sale C'],line_invoices:['HD2','HD3.01'],
     note:'Sale C lên đơn HD2+HD3.01 mua 10 Kem giả tặng 4 Cọ giả (CT mua 2 tặng 1)',remark:'tặng thừa 1 Cọ giả · khớp luật qua mã cũ X1'},
    {code:'QUA3',name:'Túi giả',qty:1,km:'none',verdict:'none',sellers:['Sale B'],line_invoices:['HD3.01'],note:'Sale B lên đơn HD3.01 1 Túi giả'}],verdict:'over',explain:'10 Kem giả ÷ 2 = tối đa 5'},
  {key:'i:HD4',day:'2026-12-24',time:'11:00',invoices:[{code:'HD4'}],customer:null,seller:'Sale B',gifts:[{code:'QUA2',name:'Cọ giả',qty:1,verdict:'none'}],verdict:'none'}]});
const tim=(L,q)=>L.filter(x=>gfHas(x._h,evNoAcc(q))).map(x=>x.code||x.key);"""


@NODE
def test_loc_dem_tim_theo_ma_va_hoa_don(tmp_path):
    r = chay(NGAY + """
R.dem_ma=gfCounts(d.codes);R.dem_hd=gfCounts(d.groups);R.chip=GF_F.map(x=>x[1]);
R.loc=['all','over','ok','none','review',''].map(f=>d.codes.filter(x=>gfPass(x,f)).map(x=>x.code));
R.ma_khach=tim(d.codes,'đại lý');R.ma_hd=tim(d.codes,'hd3.01');R.ma_ten=tim(d.codes,'MAY LA TOC');R.ma_kh=tim(d.codes,'kh2');R.ma_ghi_chu=tim(d.codes,'mua 8 tang');
R.hd_khach=tim(d.groups,'khach 2');R.hd_ma=tim(d.groups,'SPZ9');R.hd_hai_tu=tim(d.groups,'serum mien');R.hd_kd=tim(d.groups,'sale b');
R.loc_ma=d.groups.filter(g=>gfHasCode(g,'QUA2')).map(g=>g.key);R.loc_rong=d.groups.filter(g=>gfHasCode(g,'')).length;
R.kd=d.groups.map(gfSellers);R.hd=d.groups.map(gfInvCodes);R.hd_khoa=gfInvCodes({key:'i:HD9',invoices:[]});R.sua=['HD3.01','HD3.01.01','HD3','HD3.1'].map(gfEdited);
R.mang=[d.codes[2].sellers,d.groups[2].customer,d.groups[2].buys,d.codes[2].for,d.codes[2].km_all,d.groups[0].gifts[0].for];
R.dang_cu=gfPrep({codes:{gifts:[{code:'X'}]}}).codes.length;R.rong=gfPrep(null);""", tmp_path)
    z = {"ok": 0, "over": 0, "wrong": 0, "none": 0, "ended": 0, "review": 0}
    assert r["dem_ma"] == {**z, "all": 3, "ok": 1, "over": 1, "none": 1} and r["dem_hd"] == {**z, "all": 3, "ok": 1, "over": 1, "none": 1}
    assert r["chip"] == ["Tất cả", "Đúng", "Tặng thừa", "Sai quà", "Chưa có CT", "Hết CT", "Cần xem"]
    assert r["loc"] == [["QUA1", "QUA2", "QUA3"], ["QUA2"], ["QUA1"], ["QUA3"], [], ["QUA1", "QUA2", "QUA3"]]
    # Theo mã hàng: tìm cả khách / HĐ của các hoá đơn có tặng mã đó (mã tặng trong lowercase + dấu cách vẫn khớp)
    assert r["ma_khach"] == ["QUA1"] and r["ma_hd"] == ["QUA2", "QUA3"] and r["ma_ten"] == ["QUA1"] and r["ma_kh"] == ["QUA2", "QUA3"]
    assert r["ma_ghi_chu"] == ["QUA1"]
    assert r["hd_khach"] == ["i:HD2"] and r["hd_ma"] == ["i:HD2"] and r["hd_hai_tu"] == ["i:HD1"] and r["hd_kd"] == ["i:HD1", "i:HD2", "i:HD4"]   # cả người bán của HĐ gộp
    assert r["loc_ma"] == ["i:HD2", "i:HD4"] and r["loc_rong"] == 3
    assert r["kd"] == [["Sale B"], ["Sale C", "Sale B"], ["Sale B"]]          # người bán của nhóm trước, rồi người bán các HĐ gộp
    assert r["hd"] == ["HD1", "HD2 + HD3.01", "HD4"] and r["hd_khoa"] == "HD9" and r["sua"] == [True, True, False, False]
    assert r["mang"] == [["Sale C"], {}, [], [], [], ["Serum giả"]]           # trường thiếu / sai kiểu không làm vỡ trang
    assert r["dang_cu"] == 1 and r["rong"] == {"groups": [], "codes": []}


@NODE
def test_ngay_thang_va_nut_nhanh(tmp_path):
    r = chay("""R.cong=[gfAdd('2026-12-31',1),gfAdd('2026-03-01',-1),gfAdd('2024-03-01',-1),gfAdd('2026-12-25T10:00:00',-7)];
R.so_ngay=[gfDays('2026-12-24','2026-12-24'),gfDays('2026-12-18','2026-12-24'),gfDays('2026-02-27','2026-03-02')];
R.nhanh=gfQuick('2027-01-01');const T='2026-12-25';
R.ky=[gfShiftR('2026-12-24','2026-12-24',-1,T),gfShiftR('2026-12-24','2026-12-24',1,T),gfShiftR(T,T,1,T),gfShiftR('2026-12-12','2026-12-18',1,T),
  gfShiftR('2026-12-16','2026-12-22',1,T),gfShiftR('2026-12-19',T,-1,T)];
R.luc=[gfAt('2026-12-24T08:05:00'),gfAt(''),gfAt('2026-12-24 21:30:00')];""", tmp_path)
    assert r["cong"] == ["2027-01-01", "2026-02-28", "2024-02-29", "2026-12-18"]
    assert r["so_ngay"] == [1, 7, 4]
    assert r["nhanh"] == {"y": ["2026-12-31", "2026-12-31"], "t": ["2027-01-01", "2027-01-01"], "w": ["2026-12-26", "2027-01-01"]}
    # ◀ ▶ lùi / tới đúng số ngày đang xem; tới thì dừng ở hôm nay
    assert r["ky"] == [["2026-12-23", "2026-12-23"], ["2026-12-25", "2026-12-25"], ["2026-12-25", "2026-12-25"], ["2026-12-19", "2026-12-25"],
                       ["2026-12-19", "2026-12-25"], ["2026-12-12", "2026-12-18"]]
    assert r["luc"] == ["24/12 08:05", "", "24/12 21:30"]


@NODE
def test_dong_bang_theo_ma_va_theo_hoa_don(tmp_path):
    r = chay(NGAY + """
R.ma=gfCodeRow(d.codes[1]);R.ma1=gfCodeRow(d.codes[0]);R.esc=gfCodeRow(gfPrep({codes:[{code:'Q"1',name:'<b>x</b>',note:'a<script>',verdict:'ok'}]}).codes[0]);
R.hd=gfInvRow(d.groups[1],d.groups[1].gifts[0],true,'QUA2');R.hd_b=gfInvRow(d.groups[1],d.groups[1].gifts[1],true,'QUA2');
R.hd0=gfInvRow(d.groups[0],d.groups[0].gifts[0],false,'');R.hd1=gfInvRow(d.groups[2],d.groups[2].gifts[0],false,'');
R.items=gfInvItems(d,'',evNoAcc('')).map(x=>[x.g.key,x.x.code,x.verdict]);R.items_ma=gfInvItems(d,'QUA2',evNoAcc('')).map(x=>x.g.key);
R.the=[gfVTag('ok'),gfVTag('over'),gfVTag('wrong'),gfVTag('none','Chưa có chương trình'),gfVTag('ended'),gfVTag('review'),gfVTag('x','Lạ'),gfVTag('')];
R.km=[gfKm('hang'),gfKm('dq'),gfKm('none'),gfKm('HÀNG TẶNG ĐỘC QUYỀN'),gfKm('')];R.kms=gfKms(d.codes[1]);R.kms1=gfKms({km:'',km_all:[]});
R.nm=[gfNM({n:3,m:2}),gfNM({n:null,m:1}),gfNM({n:1,m:1,unit:'cặp'})];R.ghi=[gfNoteOf(d.groups[0]),gfNoteOf(d.groups[2])];""", tmp_path)
    m = r["ma"]   # như một dòng tab ngày của kế toán: KD lên đơn · Ghi chú nhiều dòng · KM · Kết quả + "thuộc quà của"
    assert 'data-c="QUA2"' in m and ">Cọ giả<" in m and ">Hãng B<" in m and "<b>5</b>" in m and ">1</td>" in m
    assert '<td class="small gfkd">Sale C, Sale B</td>' in m
    assert '<td class="gfnote">- KD Sale C lên đơn HD2+HD3.01 mua 10 Kem giả tặng 4 Cọ giả (chương trình mua 2 tặng 1)\n- KD Sale B lên đơn HD4' in m
    assert '<span class="tag bad" title="Tặng thừa">Tặng thừa</span>' in m and "thuộc quà của: Kem giả" in m and "1/2 HĐ chưa đúng" in m
    assert '<span class="gfl small gfbad">1 Cọ giả</span>' in m   # không lặp chữ “Tặng thừa” của nhãn                  # kết quả CRM để riêng, ngoài cột Ghi chú
    assert m.index(">HÀNG TẶNG THEO CHƯƠNG TRINH<") < m.index(">HÀNG TẶNG ĐỘC QUYỀN<")     # KM đúng chữ của file, theo thứ tự dòng ghi chú
    m1 = r["ma1"]
    assert 'class="tag good"' in m1 and "HĐ chưa đúng" not in m1 and '<td class="r"><span class="muted">–</span></td>' in m1
    assert "<b>x</b>" not in r["esc"] and "&lt;b&gt;x&lt;/b&gt;" in r["esc"] and 'data-c="Q&quot;1"' in r["esc"] and "<script>" not in r["esc"]
    # Theo hoá đơn: mỗi mã quà của một nhóm hoá đơn một dòng, với ghi chú / KM / kết quả của riêng mã đó
    assert r["items"] == [["i:HD1", "QUA1", "ok"], ["i:HD2", "qua2 ", "over"], ["i:HD2", "QUA3", "none"], ["i:HD4", "QUA2", "none"]]
    assert r["items_ma"] == ["i:HD2", "i:HD4"]
    h = r["hd"]
    assert 'data-k="i:HD2"' in h and 'data-c="qua2 "' in h and "24/12<br>10:05" in h and "<b>HD3.01</b> <span" in h and "đơn sửa" in h
    assert ">Đang xử lý<" in h and '<td class="small">Sale C</td>' in h and "Khách 2" in h and "KH2" in h
    assert 'class="gfl gfhit"><b class="gfbad"' in h and ">4/5</b> Cọ giả" in h                 # mã đang lọc tô sáng
    assert '<td class="gfnote">Sale C lên đơn HD2+HD3.01 mua 10 Kem giả tặng 4 Cọ giả (CT mua 2 tặng 1)</td>' in h
    assert '<span class="tag gfkm info">HÀNG TẶNG THEO CHƯƠNG TRINH</span>' in h and ">Tặng thừa<" in h and ">1 Cọ giả · khớp luật qua mã cũ X1<" in h
    b = r["hd_b"]                                                                                 # cùng HĐ, mã quà thứ hai: dòng riêng
    assert "<b>HD2</b>" not in b and "<b>HD3.01</b>" in b and "Sale B lên đơn HD3.01 1 Túi giả" in b and "gfkm0" in b and "CHƯA CÓ" not in b
    assert "gfhit" not in b and '<b class="gfwarn"' in b
    assert "<br>" not in r["hd0"] and ">3/4</b>" in r["hd0"] and "gfhit" not in r["hd0"] and "Đại lý Miền Trung" in r["hd0"]
    assert "Khách lẻ" in r["hd1"] and '<b class="gfwarn" title="đã tặng">1</b>' in r["hd1"]
    t = r["the"]
    assert [re.search(r'class="tag ?(\w*)"', x).group(1) for x in t[:7]] == ["good", "bad", "bad", "warn", "warn", "info", ""]
    assert [re.search(r">([^<]+)</span>", x).group(1) for x in t[:7]] == ["Đúng", "Tặng thừa", "Sai quà", "Chưa có CT", "Hết CT", "Cần xem", "Lạ"]
    assert 'title="Chưa có chương trình"' in t[3] and t[7] == ""
    k = r["km"]                                                                   # KM hiện đúng chữ cột KM của file theo dõi
    assert k[0] == '<span class="tag gfkm info">HÀNG TẶNG THEO CHƯƠNG TRINH</span>' and ">HÀNG TẶNG ĐỘC QUYỀN<" in k[1]
    assert 'gfkm0' in k[2] and ">–<" in k[2] and "tag" not in k[2] and ">HÀNG TẶNG ĐỘC QUYỀN<" in k[3] and k[4] == ""
    assert r["kms"].count("gfkm") == 2 and r["kms1"] == ""
    assert r["nm"][0] == "3:2" and "?" in r["nm"][1] and r["nm"][2] == '1:1 <span class="small muted">cặp</span>'
    assert r["ghi"] == ["KD Sale B lên đơn HD1 mua 34 Serum giả tặng 3 Máy là tóc giả (chương trình mua 8 tặng 1)",
                        "KD Sale B lên đơn HD4 tặng 1 Cọ giả"]                  # máy chủ chưa soạn ghi chú: ghép tạm


@NODE
def test_chi_tiet_nhom_hd_dong_hoa_don_tra_hang_va_tong_so_qua(tmp_path):
    """Chi tiết một nhóm hoá đơn: mọi dòng trên các hoá đơn (nhóm gộp ghi rõ HĐ) + dòng trả hàng (trừ vào số quà / số mua); dòng tóm tắt
    Theo hoá đơn đếm quà như Theo mã hàng (chưa trừ trả, kèm số khách trả), đang lọc mã quà thì chỉ đếm mã đó."""
    ve = khoi("// ----- Hàng tặng: vẽ trang", "// ----- Tải ảnh / hoá đơn lên CRM")
    r = chay(ve + """
const EL={};const $=s=>EL[s]||(EL[s]={innerHTML:'',style:{}});let M='';const evModal=h=>{M=h};const ic=()=>'';const sortable=()=>{};
const state={};""" + NGAY + """
d.groups[1].lines=[{inv:'HD2',code:'SPB2',name:'Kem giả',qty:10,price:50000,sub_total:500000,gift:false},{inv:'HD3.01',code:'QUA2',name:'Cọ giả',qty:5,price:0,sub_total:0,gift:true},
  {inv:'HD3.01',code:'TUI',name:'Túi giấy',qty:1,price:0,sub_total:0,gift:false,ignored:true}];
d.groups[1].returns=[{code:'TH1',inv:'HD2',day:'2026-12-24',pc:'QUA2',name:'Cọ giả',qty:1,to:'gift'}];
Object.assign(d.groups[1].gifts[0],{sold:5,returned:1});
state.gfD=d;state.gf={view:'inv',from:'2026-12-24',to:'2026-12-24',f:'all',q:'',code:'',lim:300};
gfOpen('i:HD2');R.hai=M;gfOpen('i:HD1');R.mot=M;const sum=()=>$('#gf_body').innerHTML.match(/gfsum">(.*?)<\\/p>/)[1];
gfDraw();R.tong=sum();state.gf.code='QUA2';gfDraw();R.loc=sum();""", tmp_path)
    h = r["hai"]
    assert "Các dòng trên hoá đơn (3)" in h and '<th class="">HĐ</th>' in h and ">HD3.01</td>" in h and ">500.000</td>" in h
    assert 'tag info">quà<' in h and ">không tính</span>" in h and "Trả hàng (1 dòng)" in h and ">TH1</td>" in h and ">số quà</td>" in h
    assert "Các dòng trên hoá đơn" not in r["mot"] and "Trả hàng" not in r["mot"]          # nhóm không có dòng / không trả: không hiện
    assert r["tong"] == ("4 dòng (mỗi mã quà của một hoá đơn một dòng) · 3 nhóm hoá đơn · tặng 10 quà · khách trả 1 · "
                         "bấm một dòng để xem cả hoá đơn và chép ghi chú")
    assert r["loc"].startswith("2 dòng (mỗi mã quà của một hoá đơn một dòng) · 2 nhóm hoá đơn · tặng 6 quà · khách trả 1 ·")
    assert "Sale C lên đơn HD2+HD3.01 mua 10 Kem giả" in h and "gfCopyOne(1)" in h                 # ghi chú từng mã quà, chép riêng


LUAT = """const rows=[
 {id:1,rkey:'hang|SPA1|QUA1',src:'hang',block:'hang:SPA1',buy_code:'SPA1',buy_name:'Serum giả',gift_code:'QUA1',gift_name:'Máy là tóc',n:8,m:1,state:'on',text:'Mua 8 tặng 1',sheet_row:5,warn:[],stock:12},
 {id:2,rkey:'dq|SPB2|QUA2',src:'dq',block:'dq:hang b',buy_code:'SPB2',buy_name:'Kem giả',gift_code:'QUA2',gift_name:'Hộp quà',n:2,m:1,state:'on',text:'Mua 2 tặng 1',sheet_row:3,warn:['nhieu_qua'],stock:0},
 {id:3,rkey:'dq|SPB2|QUA3',src:'dq',block:'dq:hang b',buy_code:'SPB2',buy_name:'Kem giả',gift_code:'QUA3',gift_name:'Cốc',n:1,m:1,state:'off',text:'Mua 1 tặng 1',sheet_row:4,warn:[],fixed:true,grp:'B',set:'QUA3'},
 {id:4,rkey:'hang|SPC3|QUA4',src:'hang',block:'hang:SPC3',buy_code:'SPC3',buy_name:'Dầu gội giả',gift_code:'QUA4',gift_name:'Túi',n:null,m:null,state:'manual',text:'Mua 3 hoặc 4 tặng 1',sheet_row:2,warn:['khong_doc_duoc']},
 {id:5,rkey:'hang|SPA1|QUA5',src:'hang',block:'hang:SPA1',buy_code:'SPA1',buy_name:'Serum giả',gift_code:'QUA5',gift_name:'Cọ',n:5,m:1,state:'on',text:'Mua 5 tặng 1',sheet_row:9,warn:[],valid_to:'2026-12-25'},
 {id:6,rkey:'hang|SPD4|ten:bot',src:'hang',block:'hang:SPD4',buy_code:'SPD4',buy_name:'Sữa tắm giả',gift_code:'',gift_name:'Bột giả',n:1,m:1,state:'not_started',text:'',sheet_row:7,warn:['thieu_ma_qua']},
 {id:7,rkey:'hang|SPE5|QUA6',src:'hang',block:'hang:SPE5',buy_code:'SPE5',buy_name:'Nước hoa giả',gift_code:'QUA6',gift_name:'Túi thơm',n:2,m:1,state:'on',text:'Mua 2 tặng 1 (có hạn 50 quà)',sheet_row:11,warn:['quota']}];
const blocks=[{block:'dq:hang b',title:'Hãng B',multi:true,needs_confirm:true,ok:false,gifts:[{key:'QUA2',code:'QUA2'},{key:'QUA3',code:'QUA3'}]},
 {block:'hang:SPA1',title:'Serum giả',multi:true,needs_confirm:false,confirmed:true,ok:true,gifts:[{key:'QUA1',code:'QUA1'},{key:'QUA5',code:'QUA5'}]}];
const nhom=(f,q='')=>gfRGroups(rows,blocks,f,evNoAcc(q)).map(x=>[x.bk,x.rows.map(y=>y.r.id),x.rows.map(y=>y.i)]);"""


@NODE
def test_luat_loc_gom_khoi_va_dong_bang(tmp_path):
    r = chay(LUAT + """
R.dem=gfRCounts(rows,blocks);R.tat=nhom('all');R.xem=nhom('review');R.dang=nhom('on');R.het=nhom('off');R.xn=nhom('confirm');R.tim=nhom('all','coc');R.tim_ct=nhom('all','hoặc');
R.may_chu=[gfRReview({state:'on',warn:[],review:true}),gfRReview({state:'manual',warn:[],review:false}),gfROff({state:'on',active:false}),gfRClosed({state:'on'})];
R.tt=[rows[0],rows[4],rows[2],rows[3],{state:'la'}].map(gfRState);
const G=gfRGroups(rows,blocks,'all','');R.khoi_ql=G.map(x=>gfRBlock(x,11,true));R.khoi=G.map(x=>gfRBlock(x,10,false));
R.dong=[gfRRow(rows[5],5,true,false),gfRRow(rows[6],6,true,false),gfRRow(rows[3],3,false,false),gfRRow(rows[2],2,true,true),gfRRow(rows[0],0,true,true),gfRRow(rows[1],1,true,true)];
R.dong_dong=gfRRow(rows[4],4,true,true);R.dong_cu=gfRRow(Object.assign({},rows[0],{fix:{n:4,m:1,text:'Mua 4 tặng 1'}}),0,true,true);""", tmp_path)
    gfr_closed, gfr_stale = r["dong_dong"], r["dong_cu"]
    assert r["dem"] == {"all": 7, "review": 1, "on": 4, "off": 3, "confirm": 2}   # “có hạn 50 quà”, “nhiều quà” chỉ để biết, không tính cần xem
    # tab các hãng trước (theo dòng sheet), rồi tab độc quyền; cùng khối gom lại dù cách dòng; i = vị trí trong rows để bấm Sửa dòng
    assert r["tat"] == [["hang:SPC3", [4], [3]], ["hang:SPA1", [1, 5], [0, 4]], ["hang:SPD4", [6], [5]], ["hang:SPE5", [7], [6]], ["dq:hang b", [2, 3], [1, 2]]]
    assert r["xem"] == [["hang:SPC3", [4], [3]]] and r["xn"] == [["dq:hang b", [2, 3], [1, 2]]]
    assert r["may_chu"] == [True, False, True, False]                    # máy chủ gửi cờ review / active thì dùng cờ đó
    assert r["dang"] == [["hang:SPC3", [4], [3]], ["hang:SPA1", [1], [0]], ["hang:SPE5", [7], [6]], ["dq:hang b", [2], [1]]]   # xoá khỏi file / tắt / chưa chạy: hết
    assert r["het"] == [["hang:SPD4", [6], [5]], ["hang:SPA1", [5], [4]], ["dq:hang b", [3], [2]]]
    assert r["tim"] == [["dq:hang b", [3], [2]]] and r["tim_ct"] == [["hang:SPC3", [4], [3]]]
    assert r["tt"] == [["good", "Đang chạy", ""], ["", "Tới 25/12", "Đã xoá khỏi file luật — chỉ áp cho hoá đơn tới hết ngày 25/12/2026"],
                       ["", "Đã tắt", ""], ["warn", "Cần xem tay", ""], ["", "la", ""]]
    q = r["khoi_ql"]
    assert "Tab các hãng" in q[1] and "đã xác nhận cách tặng" in q[1] and 'data-b="hang:SPA1"' in q[1] and 'colspan="11"' in q[1]
    assert "Tab độc quyền" in q[4] and "chưa xác nhận cách tặng" in q[4] and "Sửa nhóm quà" in q[4] and q[4].count("Sửa dòng") == 2
    assert "Sửa nhóm quà" not in q[0] and "xác nhận" not in q[0]                     # khối một quà: không cần xác nhận
    assert all('onclick="gfBlock(' not in x and 'onclick="gfFix(' not in x for x in r["khoi"])  # không phải quản lý: chỉ xem
    d = r["dong"]
    assert 'tag warn">thiếu mã<' in d[0] and "Thiếu mã quà" in d[0] and ">Chưa chạy<" in d[0] and 'data-i="5"' in d[0]
    assert '<span class="gfl muted" title="Chương trình giới hạn tổng số quà' in d[1] and "Có giới hạn số quà" in d[1]
    assert 'title="Chưa đọc được tỉ lệ">?<' in d[2] and "Chưa đọc được tỉ lệ" in d[2] and "Sửa dòng" not in d[2]
    assert "sửa tay" in d[3] and "nhóm B" in d[3] and ">Đã tắt<" in d[3]
    assert '<td class="r">12</td>' in d[4] and "nhóm" not in d[4] and 'tag bad">hết<' in d[5] and '<span class="gfl muted" title="Một hàng mua có nhiều quà' in d[5]
    assert "Sửa dòng" not in gfr_closed and ">Tới 25/12<" in gfr_closed and 'data-i="0"' in gfr_stale   # dòng đã xoá khỏi file: không sửa
    assert "sửa tay cũ" in gfr_stale and "sửa tay cũ" not in d[3]


@NODE
def test_sua_nhom_qua_va_ma_bo_qua(tmp_path):
    r = chay("""const Q=[{key:'QUA1',code:'QUA1'},{key:'QUA2',code:'QUA2'},{key:'QUA3',code:'QUA3'},{key:'QUA4',code:'QUA4'},{code:''},{key:'dq|SPB2|ten:bot gia',code:''}];
R.nhom=gfBlockData(Q,{QUA1:'a',QUA2:'B',QUA3:'C',QUA4:'Z9','dq|SPB2|ten:bot gia':'d'},{QUA1:'',QUA2:'Bộ 1',QUA3:'bo 1 ',QUA4:'  '});
R.bo_qua=gfIgnore('tui01\\n hop 02 , TUI01;\\n\\n sp 0003');R.rong=[gfIgnore(''),gfIgnore(null)];""", tmp_path)
    # cùng bộ (không phân biệt hoa / dấu) theo nhóm + tên bộ của quà đầu tiên; nhóm lạ → A; quà thiếu mã dùng khoá dòng luật
    assert r["nhom"] == {"grp": {"QUA1": "A", "QUA2": "B", "QUA3": "B", "QUA4": "A", "dq|SPB2|ten:bot gia": "D"},
                         "set": {"QUA2": "Bộ 1", "QUA3": "Bộ 1"}, "ok": 1}
    assert r["bo_qua"] == ["TUI01", "HOP02", "SP0003"] and r["rong"] == [[], []]


@NODE
def test_quyen_trang_hang_hoa_va_tab(tmp_path):
    """Chỉ có quyền Hàng tặng: vào được trang Hàng hoá (chỉ tab Hàng tặng); menu không có mục Hàng tặng riêng."""
    js = "\n".join([dong("const isAdmin="), dong("const canHR="), dong("const hasPg="), dong("const canPage="), dong("const PAGES="),
                    dong("const NAV_GROUPS="), khoi("function navItems(", "function render(){"), dong("function prodTabs(")]) + """
const navLink=k=>k+';',state={user:{role:'sale',pages:[]},prodTab:'gift'},R={};
const xem=pg=>{state.user.pages=pg;return {hh:canPage('products'),qt:canPage('gifts'),tab:[...prodTabs().matchAll(/onclick="state.prodTab='([^']*)'/g)].map(x=>x[1]),
  menu:navItems(PAGES.filter(p=>canPage(p[0]))).replace(/<div class="navsec">[^<]*<\\/div>/g,'').split(';').filter(Boolean)}};
R.chi_qua=xem(['gifts']);R.ca_hai=xem(['products','gifts','customers']);R.chi_hang=xem(['products']);R.khong=xem(['customers']);
state.user.role='admin';state.user.pages=[];R.admin=prodTabs().includes("state.prodTab='gift'");
console.log(JSON.stringify(R));"""
    f = tmp_path / "q.mjs"
    f.write_text(js, encoding="utf-8")
    p = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr[-1500:]
    r = json.loads(p.stdout)
    assert r["chi_qua"]["hh"] and r["chi_qua"]["qt"] and r["chi_qua"]["tab"] == ["gift"]
    assert "products" in r["chi_qua"]["menu"] and "gifts" not in r["chi_qua"]["menu"]
    assert r["ca_hai"]["tab"] == ["", "mix", "excl", "expiry", "stale", "gift"] and "gifts" not in r["ca_hai"]["menu"]   # mix = Tỉ trọng hàng hoá
    assert r["chi_hang"]["tab"] == ["", "mix", "excl", "expiry", "stale"] and not r["chi_hang"]["qt"]
    assert not r["khong"]["hh"] and not r["khong"]["qt"] and r["admin"]


def test_noi_day_trang():
    assert "['gifts','Hàng tặng','gift']" in SRC and "['products','Hàng hoá','box']" in SRC
    assert "const gfGo=()=>{state.prodTab='gift';location.replace('#products')}" in SRC
    assert "pos:posGo,gifts:gfGo," in SRC                                   # link #gifts → tab Hàng tặng
    assert re.search(r"async function products\(\)\{\s*if\(!hasPg\('products'\)\)state\.prodTab='gift'.*?\n\s*if\(state\.prodTab==='gift'\)return gfPage\(\);", SRC)
    assert "gifts:['products']" in dong("  birthdays:['birthdays']")           # luật đổi: chỉ hiện nút cập nhật
    assert "gifts:'#" in dong("const PAGE_COLOR=")
    # chỉ để theo dõi: không có việc "sửa đơn quà tặng", thông báo, chấm / phạt
    assert "gift:" not in dong("const TK_TYPE=") and "gfTask" not in SRC
    assert "gifts" not in dong("const UX_LINK=") and "gifts" not in dong("const UX_ICO=")


def test_tab_hang_tang_khong_tu_tai_lai():
    code = khoi("// ----- Hàng tặng: tab trong trang Hàng hoá", "// ----- Tải ảnh / hoá đơn lên CRM")
    assert not re.search(r"location\.reload|setInterval|setTimeout", code)
    for ham in ("gfPage", "gfDay", "gfDraw", "gfToCode", "gfOpen", "gfCopyNote", "gfRules", "gfRuleDraw", "gfFix", "gfFixSave", "gfBlock",
                "gfBlockSave", "gfCfg", "gfCfgSave", "gfSync"):
        assert re.search(rf"^(async )?function {ham}\(", code, re.M), ham
    assert "view:'codes'" in dong("function gfState(")                     # mặc định Theo mã hàng (= tab ngày của kế toán)
    assert "[['codes','Theo mã hàng'],['inv','Theo hoá đơn'],['rules','Luật tặng']]" in code and "Chép ghi chú" in code
    assert ("Hàng 0 đồng trên hoá đơn KiotViet = hàng tặng; CRM tra luật trong file chính sách bán hàng để ghi người lên đơn, ghi chú và nhóm KM "
            "như file theo dõi — chỉ để theo dõi, không tính thưởng / phạt") in code
    # mọi lời gọi API đều nằm dưới /gifts (máy chủ chặn theo trang 'gifts'; sửa luật / cài đặt cần quyền Quản lý dữ liệu)
    assert set(re.findall(r"api\('(/[a-z]+)", code)) == {"/gifts"}
    for p in ("/gifts/day?", "/gifts/rules')", "/gifts/rules/sync'", "/gifts/rules/fix'", "/gifts/config'", "/api/gifts/export/xlsx?"):
        assert p in code, p
    for p in ("/gifts/check", "/gifts/mistakes", "Tra quà", "Báo KD sửa", "Tính lỗi", "Lỗi theo sale", "fix_days", "fine"):
        assert p not in code, p
