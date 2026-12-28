"""Giao việc dạng Timeline / Lịch: ngày bắt đầu dự kiến (không bắt buộc), kéo để dời ngày = sửa việc (máy chủ kiểm quyền),
workload chia từ ngày bắt đầu; phần tính toán trên trình duyệt (khoảng ngày, làn, đoạn trễ) chạy bằng Node đúng các hàm trong index.html."""
import json
import re
import shutil
import subprocess
from datetime import datetime

import pytest

from app import db, work
from conftest import add_user, login
from test_frontend import HTML


def _people():
    add_user("tp.hc", role="head", dept="HCNS", display_name="TP HCNS")
    add_user("nv.a", role="hcns", dept="HCNS", display_name="Nguyễn Văn A")
    add_user("nv.b", role="hcns", dept="HCNS", display_name="Trần Thị B")
    work._people_cache[1] = None


def test_ngay_bat_dau_tao_sua_va_kiem_tra(client):
    _people()
    c = login(client, "tp.hc")
    body = {"title": "Lên kế hoạch đào tạo", "assignee": "nv.a", "hours": 4, "difficulty": 2, "due_at": "2026-12-18T17:00"}
    r = c.post("/api/work", json=dict(body, start_at="2026-12-20"))
    assert r.status_code == 400 and "Ngày bắt đầu" in r.json()["detail"]          # bắt đầu sau hạn
    assert c.post("/api/work", json=dict(body, start_at="13/12/2026")).status_code == 400
    iid = c.post("/api/work", json=dict(body, start_at="2026-12-15")).json()["id"]
    it = db.one("SELECT * FROM work_items WHERE id=?", (iid,))
    assert it["start_at"] == "2026-12-15T00:00" and it["due_at"] == "2026-12-18T17:00"
    no_start = c.post("/api/work", json=body).json()["id"]
    assert db.one("SELECT start_at FROM work_items WHERE id=?", (no_start,))["start_at"] is None   # không bắt buộc

    # kéo trên Lịch / Timeline: chỉ gửi hạn (+ ngày bắt đầu) — không gửi thì giữ ngày bắt đầu cũ
    assert c.post("/api/work", json={"id": iid, "due_at": "2026-12-19T17:00"}).status_code == 200
    it = db.one("SELECT * FROM work_items WHERE id=?", (iid,))
    assert (it["start_at"], it["due_at"], it["title"], it["hours"]) == ("2026-12-15T00:00", "2026-12-19T17:00", "Lên kế hoạch đào tạo", 4)
    r = c.post("/api/work", json={"id": iid, "due_at": "2026-12-14T17:00"})          # hạn dời trước ngày bắt đầu đang có
    assert r.status_code == 400
    assert c.post("/api/work", json={"id": iid, "due_at": "2026-12-22T17:00", "start_at": "2026-12-21T00:00"}).status_code == 200
    log = db.one("SELECT note FROM work_log WHERE item_id=? AND action='Sửa việc' ORDER BY id DESC", (iid,))["note"]
    assert "Hạn: 2026-12-19 17:00 → 2026-12-22 17:00" in log and "Bắt đầu: 2026-12-15 00:00 → 2026-12-21 00:00" in log
    assert c.post("/api/work", json={"id": iid, "start_at": ""}).status_code == 200    # xoá ngày bắt đầu trên form
    assert db.one("SELECT start_at FROM work_items WHERE id=?", (iid,))["start_at"] is None

    # nhân viên không sửa được việc quản lý giao → kéo trên lịch bị chặn ở máy chủ
    c = login(client, "nv.a")
    items = c.get("/api/work?view=mine").json()["items"]
    mine = next(x for x in items if x["id"] == iid)
    assert mine["can"]["edit"] is False and "start_at" in mine
    assert c.post("/api/work", json={"id": iid, "due_at": "2026-12-25T17:00"}).status_code == 403


def test_workload_chia_tu_ngay_bat_dau(client, clock):
    _people()
    clock.set(datetime(2026, 12, 14, 9, 0))                                         # thứ 2
    with db.cursor() as con:
        for code, start in (("A", None), ("B", "2026-12-16T00:00")):                # B hẹn bắt đầu thứ 4
            con.execute("""INSERT INTO work_items(code,dept,title,assigner,assignee,difficulty,hours,assigned_at,accepted_at,due_at,start_at,status)
                           VALUES(?,'HCNS',?,'tp.hc','nv.a',2,6,'2026-12-14T08:00','2026-12-14T08:00','2026-12-19T17:00',?,'doing')""",
                        (code, "Việc " + code, start))
    s = work.my_summary({"username": "nv.a", "dept": "HCNS"})
    assert s["workload_today"] == 1.0                                                # A: 6 giờ / 6 ngày T2–T7; B chưa tới ngày bắt đầu
    rows = {r["code"]: work.enrich(r) for r in db.rows("SELECT * FROM work_items")}
    assert rows["A"]["workload_day"] == 1.0 and rows["B"]["workload_day"] == 1.5      # B: 6 giờ / 4 ngày T4–T7
    clock.set(datetime(2026, 12, 16, 9, 0))
    assert work.my_summary({"username": "nv.a", "dept": "HCNS"})["workload_today"] == 2.5


def test_xem_lui_tai_them_viec_da_xong(client, clock):
    """Timeline / Lịch xem tháng trước gửi keep = số ngày từ đầu khoảng → việc xong từ lâu vẫn có trên lịch."""
    _people()
    with db.cursor() as con:
        con.execute("""INSERT INTO work_items(code,dept,title,assigner,assignee,difficulty,hours,assigned_at,due_at,done_at,approved_at,status,updated)
                       VALUES('OLD','HCNS','Việc tháng trước','tp.hc','nv.a',1,1,'2026-11-02T08:00','2026-11-03T17:00','2026-11-03T10:00',
                              '2026-11-03T11:00','approved','2026-11-03T11:00')""")
    c = login(client, "nv.a")
    assert not [x for x in c.get("/api/work?view=mine").json()["items"] if x["code"] == "OLD"]          # mặc định 30 ngày
    assert [x["code"] for x in c.get("/api/work?view=mine&keep=45").json()["items"]] == ["OLD"]


def test_viec_dinh_ky_sap_toi(client, clock):
    """CRM chỉ sinh việc định kỳ trước hạn tối đa 6 ngày → Timeline / Lịch lấy các lần sắp tới từ mẫu (bỏ lần đã sinh, bỏ việc hằng ngày,
    không lấy ngày đã qua), theo quyền như tab Việc định kỳ."""
    _people()
    add_user("kt.nv", role="accountant", dept="KT", display_name="NV Kế toán")
    work._people_cache[1] = None
    clock.set(datetime(2026, 12, 28, 9, 0))                                         # thứ 2
    with db.cursor() as con:
        for title, who, cycle, wd, md, act, dept in (("Họp thứ 6", "nv.a", "weekly", 4, None, 1, "HCNS"), ("Báo cáo tháng", "nv.b", "monthly", None, 31, 1, "HCNS"),
                                                     ("Chấm công", "nv.a", "daily", None, None, 1, "HCNS"), ("Mẫu tắt", "nv.a", "weekly", 1, None, 0, "HCNS"),
                                                     ("Đối chiếu quỹ", "kt.nv", "weekly", 2, None, 1, "KT")):
            con.execute("""INSERT INTO work_recurring(dept,title,assigner,assignee,difficulty,hours,cycle,weekday,monthday,due_time,active)
                           VALUES(?,?,'tp.hc',?,1,1,?,?,?,'17:00',?)""", (dept, title, who, cycle, wd, md, act))
    work.gen_recurring()                                                             # sinh lần thứ 6 01/01 (trong 6 ngày tới)
    c = login(client, "tp.hc")
    q = "&from_d=2026-12-20&to_d=2027-01-31"
    got = [(x["title"], x["due_at"]) for x in c.get("/api/work/recur_plan?view=team" + q).json()["items"]]
    fri = [d for t, d in got if t == "Họp thứ 6"]
    assert fri[:2] == ["2027-01-08T17:00", "2027-01-15T17:00"] and len(fri) == 4      # 01/01 đã sinh thành việc thật → không lặp
    assert ("Báo cáo tháng", "2027-01-31T17:00") in got and ("Báo cáo tháng", "2026-12-31T17:00") not in got   # 31/12 đã sinh
    assert not [t for t, d in got if t in ("Chấm công", "Mẫu tắt", "Đối chiếu quỹ")]  # bỏ hằng ngày, mẫu tắt, phòng khác
    assert all(d >= "2026-12-28" for t, d in got)                                    # không lấy ngày đã qua
    daily = c.get("/api/work/recur_plan?view=team&daily=1" + q).json()["items"]
    assert len([x for x in daily if x["title"] == "Chấm công"]) == 29                 # 29/12 → 31/01 trừ 5 Chủ nhật (28/12 đã sinh)
    assert [x["title"] for x in c.get("/api/work/recur_plan?view=team&who=nv.b" + q).json()["items"]] == ["Báo cáo tháng"]
    assert c.get("/api/work/recur_plan?view=team&from_d=x&to_d=2027-01-01").status_code == 400
    c = login(client, "nv.b")                                                        # nhân viên: chỉ mẫu giao cho mình
    assert {x["title"] for x in c.get("/api/work/recur_plan?view=mine" + q).json()["items"]} == {"Báo cáo tháng"}
    assert {x["title"] for x in c.get("/api/work/recur_plan?view=team" + q).json()["items"]} == {"Báo cáo tháng"}


SRC = HTML.read_text(encoding="utf-8")


def _dong(dau):
    return next(x for x in SRC.split("\n") if x.startswith(dau))


def _khoi(dau, den):
    a = SRC.index("\n" + dau) + 1
    return SRC[a:SRC.index("\n" + den, a)]


def _node(js, tmp_path):
    if not shutil.which("node"):
        pytest.skip("Máy chưa cài Node.js")
    ham = "\n".join([_dong("const dmy="), re.search(r"const iso=d=>`[^`]*`;", SRC).group(0), _dong("const WK_ST="), _dong("const WK_OPEN="), _dong("const WK_DAYS="),
                     _dong("const WK_COLS="), _khoi("// Kiểu xem việc: Bảng", "function wkStrip(")])
    moi = """const kho={};globalThis.localStorage={getItem:k=>kho[k]??null,setItem:(k,v)=>kho[k]=v};globalThis.matchMedia=()=>({matches:false});
const state={wk:{tab:'team'},wkMeta:{me:{assign:true,dept:'HCNS'},depts:[{code:'HCNS',active:1}]}};const R={};
const NOW=new Date(2026,11,28,9,0);const RealDate=Date;globalThis.Date=class extends RealDate{constructor(...a){a.length?super(...a):super(NOW.getTime())}static now(){return NOW.getTime()}};
"""
    f = tmp_path / "t.mjs"
    f.write_text(moi + ham + "\n" + js + "\nconsole.log(JSON.stringify(R));", encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


def test_timeline_khoang_ngay_lan_va_doan_tre(tmp_path):
    r = _node("""
const T='2026-12-28';
R.mo=wkSpan({status:'doing',assigned_at:'2026-12-20T08:00',due_at:'2026-12-24T17:00'},T);                    // quá hạn: kéo tới hôm nay
R.bd=wkSpan({status:'new',assigned_at:'2026-12-20T08:00',start_at:'2026-12-29T00:00',due_at:'2027-01-02T17:00'},T);   // có ngày bắt đầu
R.tre=wkSpan({status:'approved',assigned_at:'2026-12-01T08:00',due_at:'2026-12-03T17:00',done_at:'2026-12-05T10:00'},T);
R.som=wkSpan({status:'review',assigned_at:'2026-12-01T08:00',due_at:'2026-12-03T17:00',done_at:'2026-12-02T10:00'},T);
R.nguoc=wkSpan({status:'new',assigned_at:'2026-12-10T08:00',due_at:'2026-12-05T17:00'},T);                   // giao sau hạn (từ sheet)
R.khonghan=wkSpan({status:'new',assigned_at:'2026-12-10T08:00'},T);
const B=[{a:0,z:2},{a:3,z:4},{a:1,z:1},{a:2,z:5},{a:5,z:6}];R.lan=wkLanes(B);R.lanes=B.map(b=>[b.a,b.z,b.lane]);
R.tl2=wkTlRange();wkPref('span','week');R.tl1=wkTlRange();wkPref('span','month');R.thang=wkTlRange();state.wk.tlDay='2027-02-14';R.thang2=wkTlRange();
""", tmp_path)
    assert r["mo"] == ["2026-12-20", "2026-12-24", "2026-12-28"]
    assert r["bd"] == ["2026-12-29", "2027-01-02", "2027-01-02"]
    assert r["tre"] == ["2026-12-01", "2026-12-03", "2026-12-05"] and r["som"] == ["2026-12-01", "2026-12-03", "2026-12-03"]
    assert r["nguoc"] == ["2026-12-05", "2026-12-05", "2026-12-28"] and r["khonghan"] is None
    assert r["lan"] == 2                      # [0-2] làn 0, [1-1] chồng → làn 1, [2-5] làn 1 (sau [1-1]), [3-4] và [5-6] nối tiếp ở làn 0
    assert sorted(r["lanes"]) == [[0, 2, 0], [1, 1, 1], [2, 5, 1], [3, 4, 0], [5, 6, 0]]
    assert r["tl2"] == ["2026-12-26", "2027-01-08"] and r["tl1"] == ["2026-12-26", "2027-01-01"]     # từ 2 ngày trước hôm nay
    assert r["thang"] == ["2026-12-01", "2026-12-31"] and r["thang2"] == ["2027-02-01", "2027-02-28"]


def test_lich_khoang_thang_tuan_va_tai_them(tmp_path):
    r = _node("""
wkPref('view','cal');R.thang=wkCalRange();R.keep_an=wkKeepQ();wkPref('done',true);R.keep=wkKeepQ();
state.wk.calDay='2027-02-10';R.thang2=wkCalRange();
wkPref('cm','week');state.wk.calDay='2026-12-31';R.tuan=wkCalRange();
state.wk.calDay='2027-01-15';R.keep_tuong_lai=wkKeepQ();
wkPref('view','board');state.wk.calDay='';R.keep_bang=wkKeepQ();
state.wk.tab='mine';wkPref('view','cal');wkPref('cm','month');R.keep_minh=wkKeepQ();state.wk.calDay='2026-10-05';R.keep_xa=wkKeepQ();
R.mau=[wkColor({status:'new'}),wkColor({status:'revise'}),wkColor({status:'approved'}),wkColor({status:'paused'}),wkColor({status:'proposed'}),wkColor({status:'plan'})];
R.bam=[wkOc({id:7}),wkOc({id:'g3_2027-01-04',ghost:1})];
R.keo=[wkMovable({status:'doing',can:{edit:true}}),wkMovable({status:'approved',can:{edit:true}}),wkMovable({status:'new',can:{edit:false}})];
""", tmp_path)
    assert r["thang"] == ["2026-11-30", "2027-01-03"]            # lưới tháng: từ thứ 2 đến chủ nhật, đủ cả tháng 12
    assert r["thang2"] == ["2027-02-01", "2027-02-28"]
    assert r["tuan"] == ["2026-12-28", "2027-01-03"]
    assert r["keep_an"] == ""                                      # việc đã xong mặc định ẩn → không tải thêm
    assert r["keep"] == "&keep=29"                                 # bật "Việc đã xong": cả phòng mặc định chỉ 7 ngày → tải thêm từ 30/11
    assert r["keep_tuong_lai"] == "" and r["keep_bang"] == ""
    assert r["keep_minh"] == "" and r["keep_xa"] == "&keep=92"   # cá nhân: 30 ngày đã đủ cho tháng này
    assert r["mau"] == ["#1f63e0", "#f76b15", "#0f9d58", "var(--muted)", "#8e4ec6", "var(--muted)"]
    assert r["bam"] == ["wkOpen(7)", "wkGhost('g3_2027-01-04')"]    # việc định kỳ sắp tới (chưa sinh) mở hộp riêng, không mở việc
    assert r["keo"] == [True, False, False]                        # việc đã duyệt / không có quyền sửa thì không kéo được
