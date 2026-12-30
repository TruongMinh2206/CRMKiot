"""Việc cần làm › Hỗ trợ khách đang theo dõi: lần hỗ trợ có đề xuất chi phí đã duyệt xong (kế toán bán hàng + sếp) vào Việc cần làm của
sale phụ trách (khớp tên như KPI tổng hợp + bí danh sale, quản lý gán tay), có thanh tiến độ Đã bán / Cần bán; chờ duyệt / bị trả lại /
từ chối / lần cũ không đề xuất thì không; đạt / hết hạn / dừng là tự rời. Số việc cần làm chỉ cộng lịch hôm nay + sắp hết hạn theo dõi
chưa đạt. Duyệt xong → sự kiện live 'postrack' chỉ gửi sale phụ trách, chuông thêm cho sale phụ trách khác người tạo.
Tên giả, hôm nay cố định 11/12/2026."""
import json
from datetime import date

import pytest

from app import config, db, extras, live, pos, push, reports, request as rq, workflow

from conftest import add_user, login

HOM_NAY = date(2026, 12, 11)


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return HOM_NAY
    for mod in (reports, extras, pos):
        monkeypatch.setattr(mod, "date", D)


def _seed():
    add_user("sale.be", role="sale", dept="SALE", sale_name="Sale Bé", display_name="Sale Bé")
    add_user("sale.kh", role="sale", dept="SALE", sale_name="Sale Khác", display_name="Sale Khác")
    add_user("tn.be", role="lead", dept="SALE", sale_name="Trưởng Nhóm", display_name="Trưởng Nhóm")
    add_user("kt.be", role="accountant", dept="KT", display_name="Kế toán A")
    add_user("sep.be", role="bgd", dept="BGD", display_name="Sếp A")
    db.set_meta("rq_roles", json.dumps({"kt_bh": ["kt.be"], "gd_kd": ["sep.be"]}))
    workflow._pcache.clear()                         # danh sách người có bộ nhớ đệm: bài trước có thể đã nạp
    rq.seed()
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Bé','Bắc'),('Trưởng Nhóm','Bắc'),('Sale Khác','Nam')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách Một',1,'Sale Bé')")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(2,'KH2','Khách Hai',1,'Sale Khác')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(1,'HD1',1,'2026-12-05 10:00:00',1,0)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(1,1,'Kem Dermaxilic',1,6000000)")


def _body(**kw):
    b = {"kind": "store", "day": "2026-12-01", "owner": "Sale Bé", "customers": [{"code": "KH1"}], "gifts": [],
         "costs": [{"name": "Xăng xe", "amount": 150000}], "factor": 100}
    b.update(kw)
    return b


def _approve(client, rid):
    assert login(client, "kt.be").post(f"/api/rq/{rid}/decide", json={"decision": "approve"}).json()["status"] == "pending"
    assert login(client, "sep.be").post(f"/api/rq/{rid}/decide", json={"decision": "approve"}).json()["status"] == "approved"


def _inbox(client, who):
    return login(client, who).get("/api/tasks/today").json()


def _pos(owner="Sale Bé", st="approved", day="2026-12-01", end="", amount=150000, stopped=0, cust="KH1"):
    """Một lần hỗ trợ ghi thẳng vào DB, kèm đề xuất ở trạng thái st (None = lần cũ không có đề xuất)."""
    with db.cursor() as con:
        rid = None
        if st:
            rid = con.execute("INSERT INTO rq_requests(grp,title,status,created_by,created,updated) VALUES('ho_tro_khach','Chi phí',?,'sale.be','','')",
                              (st,)).lastrowid
        return con.execute("""INSERT INTO pos_support(kind,day,end_day,owner,customers,gifts,costs,factor,stopped,rq_id,created_by,created)
                              VALUES('gift',?,?,?,?,'[]',?,100,?,?,'sale.be','2026-12-01T09:00:00')""",
                           (day, end, owner, json.dumps([{"code": cust, "name": ""}]), json.dumps([{"name": "Quà", "amount": amount}]),
                            stopped, rid)).lastrowid


def test_duyet_xong_vao_viec_can_lam_cua_sale_phu_trach(client):
    _seed()
    s = login(client, "sale.be")
    r = s.post("/api/pos", json=_body()).json()
    rid = r["rq"]["id"]
    assert _inbox(client, "sale.be")["pos_track"] == []                                   # đang chờ kế toán duyệt
    assert login(client, "kt.be").post(f"/api/rq/{rid}/decide", json={"decision": "approve"}).json()["status"] == "pending"
    before = _inbox(client, "sale.be")
    assert before["pos_track"] == []                                                      # kế toán duyệt rồi, chờ sếp: chưa vào
    assert login(client, "sep.be").post(f"/api/rq/{rid}/decide", json={"decision": "approve"}).json()["status"] == "approved"
    d = _inbox(client, "sale.be")
    want = pos.compute([db.one("SELECT * FROM pos_support WHERE id=?", (r["id"],))])[0]
    [p] = d["pos_track"]
    assert (p["id"], p["kind"], p["day"], p["status"], p["status_vn"]) == (r["id"], "store", "2026-12-01", "run", "Đang theo dõi")
    assert (p["target"], p["revenue"], p["missing"], p["pct"]) == (want["target"], want["revenue"], want["missing"], want["pct"]) \
        == (15_000_000, 6_000_000, 9_000_000, 40.0)
    assert (p["deadline"], p["days_left"], p["soon"], p["today"]) == ("", None, False, False)  # để trống hạn = theo dõi đến khi đạt
    assert p["customers"] == [{"name": "Khách Một", "id": 1}]                             # khách của mình: bấm mở hồ sơ được
    assert d["count"] == before["count"]                                                  # đang theo dõi không cộng vào số việc
    for who in ("sale.kh", "tn.be", "kt.be", "sep.be"):                                   # sale khác, trưởng nhóm, kế toán, sếp: không đổi gì
        assert _inbox(client, who)["pos_track"] == [], who


def test_khop_nguoi_phu_trach_nhu_kpi(client):
    """Khác hoa thường / dấu cách, bí danh sale ở Cài đặt, tên hiển thị của chính tài khoản, quản lý gán tay ở KPI tổng hợp."""
    _seed()
    add_user("sale.dn", role="sale", dept="SALE", sale_name="Sale Đan", display_name="Chị Đan")
    with db.cursor() as con:
        con.execute("INSERT INTO sale_aliases(alias,sale_name) VALUES('Bé L','Sale Bé'),('KH-X','Sale Khác')")
    a = _pos(owner="  sale   bé ")
    b = _pos(owner="bé l")
    c = _pos(owner="KH-X", cust="KH2")
    e = _pos(owner="chị đan")
    lam = _pos(owner="Người Lạ")
    ids = lambda who: sorted(p["id"] for p in _inbox(client, who)["pos_track"])          # noqa: E731
    assert ids("sale.be") == sorted([a, b])
    assert ids("sale.kh") == [c] and ids("sale.dn") == [e]
    assert [x["id"] for x in _inbox(client, "sale.kh")["pos_track"][0]["customers"]] == [2]
    assert _inbox(client, "sale.be")["pos_track"][0]["customers"][0]["id"] == 1
    assert pos.owner_users("bé l") == ["sale.be"] and pos.owner_users("Người Lạ") == []
    # quản lý gán tên chưa khớp cho đúng sale (KPI tổng hợp) → vào Việc cần làm của sale đó
    assert login(client, "sep.be").post("/api/kpitotal/owner_fix", json={"owner": "Người Lạ", "sale": "Sale Bé"}).status_code == 200
    assert ids("sale.be") == sorted([a, b, lam])


def test_chi_lan_da_duyet_dang_theo_doi(client, monkeypatch):
    _seed()
    ok = _pos()
    for st in ("pending", "returned", "rejected", "cancelled", "draft"):
        _pos(st=st)
    _pos(amount=50000)                                     # cần bán 5tr, đã bán 6tr → Đạt
    _pos(end="2026-12-10")                                 # quá hạn đạt → Hết hạn
    _pos(stopped=1)                                        # đã dừng theo dõi
    old = _pos(st=None)                                    # lần cũ không có đề xuất
    assert [p["id"] for p in _inbox(client, "sale.be")["pos_track"]] == [ok]
    monkeypatch.setattr(pos, "POS_TRACK_OLD", True)        # đổi một hằng số là thêm cả lần cũ
    assert sorted(p["id"] for p in _inbox(client, "sale.be")["pos_track"]) == sorted([ok, old])
    monkeypatch.setattr(pos, "POS_TRACK_OLD", False)
    with db.cursor() as con:                               # khách mua thêm đủ doanh số → tự rời danh sách, không cần đóng tay
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(2,'HD2',1,'2026-12-10 10:00:00',1,0)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(2,1,'Serum',1,9000000)")
    assert _inbox(client, "sale.be")["pos_track"] == []
    assert db.one("SELECT COUNT(*) n FROM tasks")["n"] == 0                               # không ghi việc vào bảng tasks


def test_dem_viec_va_sap_het_han(client, monkeypatch):
    """Số việc: chỉ cộng lịch hôm nay + còn ≤ 7 ngày là hết hạn theo dõi mà chưa đạt (cả khi đang theo dõi); hạn theo dõi = pos.deadline."""
    _seed()
    base = _inbox(client, "sale.be")["count"]
    near = _pos(end="2026-12-15")                          # còn 4 ngày
    far = _pos(end="2027-01-30")
    none = _pos(day="2026-11-20")                          # không đặt hạn
    _pos(st="pending", end="2026-12-14")                   # chờ duyệt, sắp hết hạn: vẫn nhắc như cũ (không vào khối theo dõi)
    today = _pos(st=None, day="2026-12-11", amount=0)      # lịch hỗ trợ hôm nay
    d = _inbox(client, "sale.be")
    assert [p["id"] for p in d["pos_today"]] == [today]
    assert sorted((p["deadline"], p["days_left"]) for p in d["pos_soon"]) == [("2026-12-14", 3), ("2026-12-15", 4)]
    assert [(p["id"], p["days_left"], p["soon"]) for p in d["pos_track"]] == [(near, 4, True), (far, 50, False), (none, None, False)]
    assert d["count"] == base + 1 + 2                      # hôm nay + 2 lần sắp hết hạn; far / none không cộng
    # hạn mặc định khi để trống (pos.DEFAULT_DAYS): sắp hết hạn tính theo hạn đó, quá hạn thì Hết hạn và rời khối theo dõi
    monkeypatch.setattr(pos, "DEFAULT_DAYS", 25)          # 20/11 + 25 = 15/12
    d = _inbox(client, "sale.be")
    assert sorted((p["deadline"], p["days_left"]) for p in d["pos_soon"]) == [("2026-12-14", 3), ("2026-12-15", 4), ("2026-12-15", 4)]
    assert next(p for p in d["pos_track"] if p["id"] == none)["soon"] is True
    monkeypatch.setattr(pos, "DEFAULT_DAYS", 5)           # 20/11 + 5 = 25/11 < hôm nay → Hết hạn
    assert none not in [p["id"] for p in _inbox(client, "sale.be")["pos_track"]]
    assert login(client, "sale.be").get(f"/api/pos/{none}").json()["status"] == "expired"


def _events(f):
    a = live._seq[0]
    f()
    return [e for e in list(live._events) if e["seq"] > a]


def _notes(user):
    return db.rows("SELECT text, link, area FROM notifications WHERE username=? ORDER BY id", (user,))


def test_duyet_xong_bao_sale_phu_trach(client, monkeypatch):
    """Người tạo khác sale phụ trách (trưởng nhóm ghi giúp): sale phụ trách nhận chuông + thông báo đẩy mở Việc cần làm; người tạo vẫn
    nhận "đã được chấp thuận" như cũ. Người tạo chính là sale phụ trách: không thêm chuông (đã có), chỉ báo trang Công việc hiện nút."""
    _seed()
    sent = []
    monkeypatch.setattr(push, "_spawn", lambda fn, subs, msg, unread: sent.append((sorted(s["username"] for s in subs), msg["url"])))
    monkeypatch.setattr(config, "TEST_MODE", False)
    with db.cursor() as con:
        con.execute("INSERT INTO push_subs(username,endpoint,p256dh,auth) VALUES('sale.be','https://push.example/1','k','a')")
    rid = login(client, "tn.be").post("/api/pos", json=_body()).json()["rq"]["id"]
    login(client, "kt.be").post(f"/api/rq/{rid}/decide", json={"decision": "approve"})
    p = login(client, "sep.be")
    ev = _events(lambda: p.post(f"/api/rq/{rid}/decide", json={"decision": "approve"}))
    assert sorted((e["area"], e["who"], bool(e["text"]), tuple(e["notify"])) for e in ev) == [
        ("pos", "sep.be", False, ()), ("postrack", "sep.be", True, ("sale.be",)), ("rq", "sep.be", True, ("tn.be",))]
    n = [x for x in _notes("sale.be") if x["area"] == "postrack"]
    assert len(n) == 1 and n[0]["link"] == "#tasks" and "Hỗ trợ khách đã duyệt chi phí: Đi điểm bán · Khách Một" in n[0]["text"] \
        and "cần bán 15.000.000đ" in n[0]["text"]
    assert ("sale.be" in sent[-1][0] and sent[-1][1] == "/#tasks")                       # thông báo đẩy mở Việc cần làm
    assert any("đã được chấp thuận" in x["text"] for x in _notes("tn.be")) and not [x for x in _notes("tn.be") if x["area"] == "postrack"]
    e = next(x for x in ev if x["area"] == "postrack")
    me = {"username": "sale.be", "role": "sale", "pages": ["tasks"]}
    assert live._visible(e, me) and not live._visible(e, {"username": "sale.kh", "role": "sale", "pages": ["tasks"]}) \
        and not live._visible(e, {"username": "x", "role": "admin", "pages": []})          # chỉ sale phụ trách nhận
    # bản thử: không đẩy ra điện thoại
    monkeypatch.setattr(config, "TEST_MODE", True)
    k = len(sent)
    rid2 = login(client, "tn.be").post("/api/pos", json=_body(day="2026-12-02")).json()["rq"]["id"]
    _approve(client, rid2)
    assert len(sent) == k and len([x for x in _notes("sale.be") if x["area"] == "postrack"]) == 2   # chuông trong CRM vẫn ghi
    # người tạo là sale phụ trách: một chuông "đã được chấp thuận", thêm sự kiện không chữ để trang Công việc hiện nút
    rid3 = login(client, "sale.be").post("/api/pos", json=_body(day="2026-12-03")).json()["rq"]["id"]
    login(client, "kt.be").post(f"/api/rq/{rid3}/decide", json={"decision": "approve"})
    p = login(client, "sep.be")
    m = len(_notes("sale.be"))
    ev = _events(lambda: p.post(f"/api/rq/{rid3}/decide", json={"decision": "approve"}))
    assert sorted((e["area"], bool(e["text"]), tuple(e["notify"])) for e in ev) == [
        ("pos", False, ()), ("postrack", False, ("sale.be",)), ("rq", True, ("sale.be",))]
    assert len(_notes("sale.be")) == m + 1
    # duyệt xong mà đã đạt doanh số (cần bán thấp): không báo theo dõi
    rid4 = login(client, "sale.be").post("/api/pos", json=_body(day="2026-12-04", costs=[{"name": "Xăng", "amount": 10000}])).json()["rq"]["id"]
    login(client, "kt.be").post(f"/api/rq/{rid4}/decide", json={"decision": "approve"})
    p = login(client, "sep.be")
    assert [e["area"] for e in _events(lambda: p.post(f"/api/rq/{rid4}/decide", json={"decision": "approve"}))] == ["pos", "rq"]


def test_giao_dien_noi_dung(client):
    """Các bảng ánh xạ khu vực live / link / biểu tượng khớp nhau; dòng theo dõi tô phẳng + viền trái, không sọc."""
    from app import notify
    from test_frontend import HTML
    src = HTML.read_text(encoding="utf-8")
    line = lambda dau: next(x for x in src.split("\n") if x.startswith(dau))             # noqa: E731
    assert notify.AREA_LINK["postrack"] == "#tasks" and "postrack:'#tasks'" in line("const UX_LINK=") and "postrack:'gift'" in line("const UX_ICO=")
    assert "postrack:['tasks']" in src[src.index("const LIVE_PAGES="):src.index("function liveStop(")]
    assert live.AREA_PAGES["postrack"] == {"tasks"} and live.AREA_WHO["postrack"]({"role": "admin"}) is False
    css = line(".tk.htd{")
    assert "inset 4px 0 0 var(--kc)" in css and "gradient" not in css


def _node(js, tmp_path):
    import subprocess
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="Máy chưa cài Node.js")
def test_giao_dien_khoi_dang_theo_doi(tmp_path):
    """Chạy đúng tkInbox / htdRow trong index.html: khối mới có thanh tiến độ, còn N ngày (đỏ khi sắp hết hạn), theo dõi đến khi đạt;
    lần đang theo dõi không lặp ở khối Hỗ trợ khách cũ; khách có id mới thành link hồ sơ; không có trang Hỗ trợ khách thì dòng không bấm mở."""
    from test_frontend import HTML
    lines = HTML.read_text(encoding="utf-8").split("\n")
    dong = lambda dau: next(x for x in lines if x.startswith(dau))                       # noqa: E731

    def khoi(dau, den):
        a = next(i for i, x in enumerate(lines) if x.startswith(dau))
        return "\n".join(lines[a:next(i for i in range(a + 1, len(lines)) if lines[i].startswith(den))])
    code = "\n".join([dong("const fmt="), dong("const fmtK="), dong("const dmy="), dong("const esc="), dong("const hv="), dong("const POS_TAG="),
                      dong("const POS_KC="), dong("const posKTag="), khoi("// Hỗ trợ khách đang theo dõi (pos.inbox", "function tkViewers("),
                      khoi("function tkInbox(", "async function ktOwnerFix(")])
    I = {"today": "2026-12-11", "count": 2, "tasks": [], "sent": [], "birthdays": [], "rq_wait": 0, "rq_back": [], "todo": None, "newdata": {},
         "pos_today": [{"id": 9, "kind": "office", "kind_vn": "Khách lên VP ký HĐ", "customers": ["Khách Chín"], "title": ""}],
         "pos_soon": [{"id": 1, "kind": "store", "kind_vn": "Đi điểm bán", "customers": ["Khách Một"], "title": "", "missing": 9e6,
                       "deadline": "2026-12-15", "end_day": "2026-12-15", "days_left": 4}],
         "pos_track": [{"id": 1, "kind": "store", "kind_vn": "Đi điểm bán", "day": "2026-12-01", "title": "Ghé cửa hàng", "target": 15e6,
                        "revenue": 6e6, "missing": 9e6, "pct": 40, "deadline": "2026-12-15", "days_left": 4, "soon": True, "today": False,
                        "status": "run", "status_vn": "Đang theo dõi", "customers": [{"name": "Khách Một", "id": 1}, {"name": "KOC <B>", "id": None}]},
                       {"id": 2, "kind": "gift", "kind_vn": "Tặng quà trải nghiệm", "day": "2026-12-05", "title": "", "target": 5e6, "revenue": 0,
                        "missing": 5e6, "pct": 0, "deadline": "", "days_left": None, "soon": False, "today": False, "status": "run",
                        "status_vn": "Đang theo dõi", "customers": [{"name": "Khách Hai", "id": None}]}]}
    r = _node("const ic=()=>'',tkSugHTML=()=>'',tkOthers=()=>'',tkRow=()=>'';let PG=['pos'];const hasPg=p=>PG.includes(p);"
              "const state={tk:{more:{}}};globalThis.window={};" + code + "\nwindow._tk={inb:" + json.dumps(I, ensure_ascii=False) +
              ",open:[],sug:[]};const R={h:tkInbox()};PG=[];R.nopos=htdRow(window._tk.inb.pos_track[1]);console.log(JSON.stringify(R));", tmp_path)
    h = r["h"]
    old, new = h.split("Hỗ trợ khách đang theo dõi")
    assert "Lịch hỗ trợ hôm nay" in old and "Khách Chín" in old and "Sắp hết hạn mà chưa đạt" not in old    # lần 1 chỉ ở khối mới
    assert '<span class="tkn">2</span> <span class="tkn bad" style="white-space:nowrap">1 sắp hết hạn</span>' in new
    assert new.count('class="tk htd"') == 2 and 'onclick="posOpen(1)"' in new and "--kc:var(--s1)" in new
    assert 'style="width:40%"' in new and "<b>40%</b>" in new and "còn thiếu <b>9.000.000</b>" in new and "cần bán 15.000.000" in new
    assert '<span class="tkdue bad" title="Hạn theo dõi 15/12/2026">còn 4 ngày</span>' in new and "theo dõi đến khi đạt" in new
    assert "openCustomer(1)" in new and "KOC &lt;B&gt;" in new and "openCustomer(null" not in new
    assert 'class="tag info">Đang theo dõi' in new and "ngày hỗ trợ 01/12/2026 · Ghé cửa hàng" in new
    assert "posOpen" not in r["nopos"] and "cursor:default" in r["nopos"]                  # không có trang Hỗ trợ khách: không mở được
