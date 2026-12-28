"""Ô tìm khách /api/customers/search theo trang được phân quyền (main_auth.pages_for, main.c_search, reports.search_customers):
- không có trang về khách lẫn trang chọn khách (HCNS, Trưởng phòng HCNS, Trưởng phòng, nhóm chỉ có Hàng hoá / không có trang nào): 403, không dữ liệu;
- có trang về khách (CUSTOMER_PAGES — cả Kho nhờ Hành trình đơn): đủ cột (SĐT, sale, doanh số, công nợ, nhóm) trong phạm vi sale, xếp theo doanh số;
- chỉ có trang chọn khách (CUSTOMER_FIND_PAGES — Marketing có Chiến dịch banner, nhóm chỉ có Giá riêng / Công việc): dòng rút gọn mã số / mã /
  tên / sale, không tìm theo SĐT, xếp theo tên, vẫn trong phạm vi sale; quản trị gốc như cũ;
- trợ lý ảo: tim_khach bị chặn hoặc nhận 403 gọn như các trang bị chặn khác; thao tác tạo việc không dò khách bằng SĐT khi không có trang về khách;
- giao diện (chạy đúng các dòng của index.html bằng Node): danh sách trang khớp máy chủ, Ctrl+K chỉ tìm khách khi có trang về khách, ô tìm khách ở
  Thêm việc / Chiến dịch banner theo quyền. Tên giả."""
import json
import re
import shutil
import subprocess

import pytest

from app import ai, ai_act, ai_view, db, reports
from app.main_auth import COOKIE, CUSTOMER_FIND_PAGES, CUSTOMER_PAGES, pages_for, resolve, sees_customers

from conftest import add_user, login
from test_frontend import HTML

S = "/api/customers/search"
FULL = {"id", "code", "name", "contact_number", "sale", "total_revenue", "debt", "groups"}
PICK = {"id", "code", "name", "sale"}
DENY = "Tài khoản chưa được cấp quyền xem mục này"          # chữ của page_guard (main.py)
SRC = HTML.read_text(encoding="utf-8")
LINES = SRC.split("\n")
NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")


def _role(code, pages, scope="all", perms=()):
    with db.cursor() as con:
        con.execute("INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES(?,?,?,?,?,0,99)",
                    (code, code, json.dumps(pages), scope, json.dumps(list(perms))))


def _seed():
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale An','An'),('Sale Bình','An'),('Sale Dũng','Dũng')")
        con.executemany("""INSERT INTO customers(id,code,name,contact_number,is_active,sale_name,total_revenue,debt,groups)
                           VALUES(?,?,?,?,?,?,?,?,?)""",
                        [(1, "KH0001", "Spa Hoa Mai", "0912000111", 1, "Sale An", 90_000_000, 4_500_000, "VIP"),
                         (2, "KH0002", "Anh Bảo Spa", "0912000222", 1, "Sale Bình", 5_000_000, 0, ""),
                         (3, "KH0003", "Chị Cúc Spa", "0912000333", 1, "Sale Dũng", 50_000_000, 1_000_000, "A"),
                         (4, "KH0004", "Spa Đã Khoá", "0912000444", 0, "Sale An", 1_000_000, 0, "")])
    _role("chi_hh", ["products"])                                   # trợ lý coi là người dùng bán hàng (ai.biz) nhưng không có trang về khách
    _role("trong", [])
    _role("chi_gia", ["prices"], scope="own")
    _role("chi_viec", ["tasks"], scope="team")
    _role("hh_viec", ["products", "tasks"])
    for u, role, dept, sale in (("hcns.a", "hcns", "HCNS", None), ("tphcns.a", "hcns_lead", "HCNS", None), ("head.a", "head", "KHO", None),
                                ("hh.a", "chi_hh", "KHO", None), ("trong.a", "trong", "KHO", None), ("mkt.a", "mkt", "MKT", None),
                                ("gia.a", "chi_gia", "KT", "Sale Dũng"), ("viec.a", "chi_viec", "SALE", "Sale An"), ("hhv.a", "hh_viec", "KHO", None),
                                ("kho.a", "kho", "KHO", None), ("kt.a", "accountant", "KT", None), ("lead.an", "lead", "SALE", "Sale An"),
                                ("sale.binh", "sale", "SALE", "Sale Bình")):
        add_user(u, role=role, dept=dept, sale_name=sale)


def _find(c, q, **kw):
    r = c.get(S, params={"q": q, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_cong_tim_khach_theo_trang():
    assert pages_for(S) == set(CUSTOMER_PAGES) | {"banner", "prices", "tasks"}
    assert pages_for("/api/customers/1") == pages_for("/api/customers/1/notes") == set(CUSTOMER_PAGES)     # hồ sơ khách: như cũ
    for x in ("1.0", "+1", " 1", "1 ", "1_0", "1.0/notes", "abc", "search/"):      # mọi đường con khác ô tìm: cần trang về khách (trước chỉ \d+)
        assert pages_for("/api/customers/" + x) == set(CUSTOMER_PAGES), x
    assert set(CUSTOMER_FIND_PAGES) == {"banner", "prices", "tasks"} and not set(CUSTOMER_FIND_PAGES) & set(CUSTOMER_PAGES)


def test_khong_co_trang_ve_khach_bi_chan(client):
    _seed()
    for u in ("hcns.a", "tphcns.a", "head.a", "hh.a", "trong.a"):
        c = login(client, u)
        assert not sees_customers(resolve(u)), u
        for q in ("KH0001", "0912000111", "Spa", "", "%"):
            r = c.get(S, params={"q": q})
            assert r.status_code == 403 and r.json() == {"detail": DENY}, (u, q)
        assert c.get("/api/customers/1").status_code == 403                    # cùng nhóm người không mở được hồ sơ khách
    client.cookies.clear()
    assert client.get(S, params={"q": "Spa"}).status_code == 401


def test_co_trang_ve_khach_du_cot_trong_pham_vi(client, admin):
    _seed()
    r = _find(admin, "Spa")                                                     # quản trị gốc: như cũ — mọi khách đang hoạt động, đủ cột
    assert [x["code"] for x in r] == ["KH0001", "KH0003", "KH0002"] and all(set(x) == FULL for x in r)
    assert r[0] == {"id": 1, "code": "KH0001", "name": "Spa Hoa Mai", "contact_number": "0912000111", "sale": "Sale An",
                    "total_revenue": 90_000_000, "debt": 4_500_000, "groups": "VIP"}
    assert [x["code"] for x in _find(admin, "0912000333")] == ["KH0003"] and [x["code"] for x in _find(admin, "Spa", sale="Sale Dũng")] == ["KH0003"]
    for u in ("kt.a", "kho.a"):                                                 # phạm vi tất cả; Kho có trang Hành trình đơn (về khách)
        r = _find(login(client, u), "Spa")
        assert [x["code"] for x in r] == ["KH0001", "KH0003", "KH0002"] and all(set(x) == FULL for x in r), u
    r = _find(login(client, "lead.an"), "Spa")                                 # trưởng nhóm: cả team
    assert [x["code"] for x in r] == ["KH0001", "KH0002"] and all(set(x) == FULL for x in r)
    s = login(client, "sale.binh")                                              # sale: chỉ khách của mình, tìm cả theo SĐT
    assert [(x["code"], x["contact_number"], x["debt"]) for x in _find(s, "Spa")] == [("KH0002", "0912000222", 0)]
    assert _find(s, "0912000111") == [] and [x["code"] for x in _find(s, "0912000222")] == ["KH0002"]
    assert sees_customers(resolve("sale.binh")) and sees_customers(resolve(None, env=True))


def test_chi_co_trang_chon_khach_nhan_dong_rut_gon(client):
    _seed()
    m = login(client, "mkt.a")                                                  # Marketing: Chiến dịch banner, phạm vi tất cả
    assert not sees_customers(resolve("mkt.a")) and "banner" in resolve("mkt.a")["pages"]
    r = _find(m, "Spa")
    assert r == [{"id": 2, "code": "KH0002", "name": "Anh Bảo Spa", "sale": "Sale Bình"},
                 {"id": 3, "code": "KH0003", "name": "Chị Cúc Spa", "sale": "Sale Dũng"},
                 {"id": 1, "code": "KH0001", "name": "Spa Hoa Mai", "sale": "Sale An"}]      # xếp theo tên, không theo doanh số
    assert [x["code"] for x in _find(m, "")] == ["KH0002", "KH0003", "KH0001"]           # không lộ thứ hạng doanh số
    assert [x["code"] for x in _find(m, "kh0001")] == ["KH0001"]
    assert _find(m, "0912000111") == [] and _find(m, "000111") == []                      # không dò khách bằng SĐT
    body = m.get(S, params={"q": "Spa"}).text
    assert not re.search(r"0912|90000000|4500000|VIP|contact_number|total_revenue|debt|groups", body)
    assert m.get("/api/customers/1").status_code == 403                                   # vẫn không mở được hồ sơ khách
    r = _find(login(client, "gia.a"), "Spa")                                               # chỉ Giá riêng, phạm vi của mình
    assert r == [{"id": 3, "code": "KH0003", "name": "Chị Cúc Spa", "sale": "Sale Dũng"}]
    r = _find(login(client, "viec.a"), "Spa")                                              # chỉ Công việc, phạm vi team
    assert [x["code"] for x in r] == ["KH0002", "KH0001"] and all(set(x) == PICK for x in r)
    assert _find(login(client, "viec.a"), "0912000222") == []


def test_tro_ly_tim_khach_theo_dung_quyen(client):
    _seed()
    ask = lambda q: {"name": "crm_view", "input": {"page": "tim_khach", "params": {"q": q}}}      # noqa: E731
    # HCNS: không phải người dùng bán hàng → trợ lý chặn trước; gọi thẳng trang bằng phiên HCNS cũng nhận 403 của máy chủ
    c = login(client, "hcns.a")
    ck = c.cookies.get(COOKIE)
    assert ai_view.run(ck, page="tim_khach", params={"q": "KH0001"}) == {"error": f"Trang trả lỗi 403: {DENY}"}
    assert "không có quyền" in ai._run_one(resolve("hcns.a"), ck, ask("KH0001"), [])
    assert "tim_khach" not in ai_view.tool_def(internal=True)["input_schema"]["properties"]["page"]["enum"]
    # nhóm chỉ có Hàng hoá: trợ lý có trang tim_khach (người dùng bán hàng) nhưng máy chủ trả 403 gọn, như các trang bị chặn khác
    h = login(client, "hh.a")
    hu, hk = resolve("hh.a"), h.cookies.get(COOKIE)
    cv = next(d for d in ai._tool_defs(hu, "claude-haiku-4-5") if d["name"] == "crm_view")
    assert "tim_khach" in cv["input_schema"]["properties"]["page"]["enum"]
    out = ai._run_one(hu, hk, ask("Spa"), [])
    assert json.loads(out) == {"error": f"Trang trả lỗi 403: {DENY}"}
    # Marketing: trợ lý chặn (không phải người dùng bán hàng); trang trả dòng rút gọn
    m = login(client, "mkt.a")
    mk = m.cookies.get(COOKIE)
    assert "không có quyền" in ai._run_one(resolve("mkt.a"), mk, ask("Spa"), [])
    assert ai_view.run(mk, page="tim_khach", params={"q": "KH0001"}) == [{"id": 1, "code": "KH0001", "name": "Spa Hoa Mai", "sale": "Sale An"}]
    # sale: chỉ khách của mình, đủ cột
    s = login(client, "sale.binh")
    out = json.loads(ai._run_one(resolve("sale.binh"), s.cookies.get(COOKIE), ask("Spa"), []))
    assert [x["code"] for x in out] == ["KH0002"] and set(out[0]) == FULL
    # thao tác tạo việc: không có trang về khách thì không dò khách bằng SĐT (như ô tìm khách); có trang về khách thì như cũ
    hv = resolve("hhv.a")
    with pytest.raises(ValueError, match="Không thấy khách"):
        ai_act._customer(hv, "0912000111")
    assert ai_act._customer(hv, "kh0001")["id"] == 1
    lines, _, path, body = ai_act.p_customer_task(hv, "Gọi chúc mừng", "2026-12-12", customer="Spa Hoa Mai")
    assert "Khách: Spa Hoa Mai (KH0001)" in lines and (path, body["customer_id"]) == ("/api/tasks", 1)
    assert ai_act._customer(resolve("kt.a"), "0912000111")["id"] == 1


# ---------------------------------------------------------------------------
# Giao diện
def dong(dau):
    return next(x for x in LINES if x.startswith(dau))


def khoi(dau, den):
    a = next(i for i, x in enumerate(LINES) if x.startswith(dau))
    return "\n".join(LINES[a:next(i for i in range(a + 1, len(LINES)) if LINES[i].startswith(den))])


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


def test_giao_dien_khop_may_chu():
    m = re.search(r"^const CUST_PAGES=\[([^\]]*)\],CUST_PICK=\[([^\]]*)\];", SRC, re.M)
    assert re.findall(r"'(\w+)'", m.group(1)) == list(CUSTOMER_PAGES) and re.findall(r"'(\w+)'", m.group(2)) == list(CUSTOMER_FIND_PAGES)
    # Ctrl+K: khách bấm vào là mở hồ sơ (cần trang về khách, cả Hỗ trợ khách) → tìm khách chỉ khi custFull(); không còn danh sách trang viết tay
    cmd = khoi("function cmdOpen(", "function cmdMark(")
    assert "state.cmdQ.trim().length>=2&&custFull())tm=setTimeout" in cmd and ".some(hasPg)" not in cmd
    assert "(custFull()?', hoặc từ 2 ký tự tên / SĐT / mã khách':'')" in cmd and "${custFull()?'Tìm trang hoặc khách hàng" in cmd
    assert "'Không tìm thấy trang'+(custFull()?' hay khách':'')+' nào'" in cmd
    assert "placeholder=\"Gõ tên / mã${custFull()?' / SĐT':''} khách (từ 2 ký tự)\"" in dong("function prcAdd(")     # Giá riêng: không hứa tìm theo SĐT
    # mọi chỗ gọi ô tìm khách nằm ở trang được phép gọi (pos, leads, campaign: trang về khách; banner, prices, tasks: trang chọn khách) hoặc tự chặn
    where = {}
    for i, x in enumerate(LINES):
        if "api('/customers/search" in x:
            fn = next(re.match(r"(?:async )?function (\w+)\(", LINES[j]).group(1) for j in range(i, -1, -1)
                      if re.match(r"(?:async )?function \w+\(", LINES[j]))
            where[fn] = where.get(fn, 0) + 1
    assert where == {"posEdit": 1, "prcAdd": 1, "bnFind": 1, "campForm": 1, "newTask": 1, "careMForm": 1, "carePfNew": 1, "cmdOpen": 1}


@NODE
def test_giao_dien_o_tim_khach_theo_quyen(tmp_path):
    js = "\n".join([dong("const isAdmin="), dong("const hasPg="), dong("const CUST_PAGES="), dong("const custFull="),
                    khoi("async function newTask(", "// ="), khoi("function bnAdd(", "async function bnFind(")]) + """
const R={},MB={innerHTML:''},EL={'#tSave':{}};let H='';
const state={user:{role:'sale',pages:[]},bnD:{campaign:{name:'CD'},me:{manage:false,sale:''},rows:[]},sales:[]};
globalThis.window={_tkP:{people:[{value:'A',label:'A'}],me:'A'}};
const esc=s=>String(s),iso=()=>'2026-12-11',$=s=>s==='#modalBody'?MB:s==='#modal'?{classList:{add(){}}}:EL[s]||null;
function evModal(h){H=h}
const xem=async pg=>{state.user.pages=pg;await newTask();const t=MB.innerHTML;bnAdd('find');
  return {full:custFull(),pick:custPick(),o:t.includes('id="tCust"'),lb:(t.match(/Khách \\(tìm theo ([^)]*)\\)/)||[])[1]||'',
          ph:(H.match(/id="baQ" placeholder="([^"]*)"/)||[])[1]||''}};
R.sale=await xem(['customers','tasks','banner','prices']);R.mkt=await xem(['events','banner','workflow']);R.hcns=await xem(['events','workflow']);
R.kho=await xem(['events','products','journey']);R.chi_pos=await xem(['pos']);R.chi_viec=await xem(['tasks']);R.chi_gia=await xem(['prices']);
R.co_id=(await newTask(5),MB.innerHTML.includes('id="tCust"'));
state.user.role='admin';R.admin=await xem([]);
console.log(JSON.stringify(R));"""
    r = _node(js, tmp_path)
    full = {"full": True, "pick": True, "o": True, "lb": "tên/SĐT", "ph": "Gõ tên, mã KH hoặc số điện thoại"}
    pick = {"full": False, "pick": True, "o": True, "lb": "tên / mã KH", "ph": "Gõ tên hoặc mã KH"}
    for k in ("sale", "kho", "chi_pos", "admin"):
        assert r[k] == full, k
    for k in ("mkt", "chi_viec", "chi_gia"):
        assert r[k] == pick, k
    assert r["hcns"] == {"full": False, "pick": False, "o": False, "lb": "", "ph": "Gõ tên hoặc mã KH"}     # không có ô tìm khách ở Thêm việc
    assert r["co_id"] is False                                                  # mở từ hồ sơ khách / thẻ khách tiềm năng: không có ô tìm



# ---------------------------------------------------------------------------
# Các lối khác ra cùng dữ liệu khách (vòng soát chéo tìm ra, có từ trước): hồ sơ khách qua dạng số lạ, danh sách khách sếp, gắn khách bất kỳ
# vào việc rồi đọc SĐT ở danh sách việc, gợi ý việc cho người chỉ có quyền xem việc mọi người, ghi chú khách ngoài phạm vi, tiêu đề Host lạ
# ---------------------------------------------------------------------------
def test_ho_so_khach_dang_so_la_khong_lot(client):
    """Trước: pages_for chỉ chặn /api/customers/\\d+ mà FastAPI vẫn đọc 1.0, +1, %201, 1%20, 0_1 ra số 1 → người không có trang về khách
    mở được hồ sơ đầy đủ (SĐT, công nợ, hoá đơn, ghi chú) và ghi chú được. Giờ chặn cả tiền tố, đường chỉ nhận chữ số."""
    _seed()
    for u in ("hcns.a", "mkt.a", "head.a", "trong.a"):
        c = login(client, u)
        for x in ("1", "01", "1.0", "+1", "%2B1", "%201", "1%20", "0_1"):
            r = c.get(f"/api/customers/{x}")
            assert r.status_code in (403, 404) and "0912000111" not in r.text, (u, x, r.status_code)
            assert c.post(f"/api/customers/{x}/notes", json={"content": "lọt"}).status_code in (403, 404), (u, x)
            assert c.post(f"/api/customers/{x}/sale", json={"sale": "Sale Dũng"}).status_code in (403, 404), (u, x)
    assert db.one("SELECT COUNT(*) n FROM notes")["n"] == 0
    assert db.one("SELECT sale_manual FROM customers WHERE id=1")["sale_manual"] in (None, "")
    c = login(client, "kt.a")                       # có trang về khách: số chuẩn mở được; dạng số lạ không còn khớp đường nào (404)
    assert c.get("/api/customers/1").json()["customer"]["contact_number"] == "0912000111"
    for x in ("1.0", "+1", "%201", "1%20", "0_1"):
        assert c.get(f"/api/customers/{x}").status_code == 404, x
    client.cookies.clear()


def test_ghi_chu_khach_trong_pham_vi(client):
    _seed()
    c = login(client, "sale.binh")                  # sale chỉ xem khách của mình: ghi chú như mở hồ sơ
    assert c.get("/api/customers/1").status_code == 403
    assert c.post("/api/customers/1/notes", json={"content": "x"}).status_code == 403          # khách của Sale An
    assert c.post("/api/customers/2/notes", json={"content": "Gọi lại thứ 2"}).status_code == 200
    assert c.post("/api/customers/99/notes", json={"content": "x"}).status_code == 404
    assert [r["customer_id"] for r in db.rows("SELECT customer_id FROM notes")] == [2]
    assert login(client, "lead.an").post("/api/customers/2/notes", json={"content": "Trưởng nhóm"}).status_code == 200   # khách trong team
    client.cookies.clear()


def test_khach_sep_chi_quan_ly_du_lieu(client):
    """GET /api/boss (SĐT + doanh số 12 tháng của mọi khách sếp, không lọc theo sale) trước mở cho mọi tài khoản đã đăng nhập."""
    _seed()
    with db.cursor() as con:
        con.execute("UPDATE customers SET is_boss=1 WHERE id IN (1,3)")
    for u in ("hcns.a", "head.a", "trong.a", "mkt.a", "sale.binh", "lead.an", "viec.a"):
        r = login(client, u).get("/api/boss")
        assert r.status_code == 403 and "0912000111" not in r.text, u
    r = login(client, "kt.a").get("/api/boss")                   # quản lý dữ liệu (kế toán, BGĐ, quản trị): như cũ, trang Cài đặt dùng
    assert r.status_code == 200 and {x["code"] for x in r.json()} == {"KH0001", "KH0003"}
    client.cookies.clear()


def test_viec_chi_gan_khach_trong_pham_vi(client):
    """Trước: POST /api/tasks, /api/tasks/bulk nhận customer_id / lead_id bất kỳ, rồi /api/tasks trả tên + SĐT khách đó."""
    _seed()
    for u in ("mkt.a", "hcns.a", "hh.a", "trong.a"):              # không có trang về khách lẫn trang Công việc
        c = login(client, u)
        assert c.post("/api/tasks", json={"title": "x", "customer_id": 1}).status_code == 403, u
        assert c.post("/api/tasks/bulk", json={"items": [{"customer_id": 3, "title": "x", "auto_key": "k3" + u}]}).status_code == 403, u
        assert c.post("/api/tasks", json={"title": "x", "lead_id": 1}).status_code == 403, u          # không có trang Khách tiềm năng
        assert "0912000" not in c.get("/api/tasks").text
    c = login(client, "sale.binh")
    assert c.post("/api/tasks", json={"title": "x", "customer_id": 1}).status_code == 403             # khách của Sale An
    assert c.post("/api/tasks/bulk", json={"items": [{"customer_id": 2, "title": "a", "auto_key": "a2"},
                                                      {"customer_id": 1, "title": "b", "auto_key": "b1"}]}).status_code == 403
    assert c.post("/api/tasks", json={"title": "x", "customer_id": 99}).status_code == 404
    assert c.post("/api/tasks", json={"title": "x", "customer_id": "abc"}).status_code == 400
    assert c.post("/api/tasks", json={"title": "Gọi khách", "customer_id": 2}).status_code == 200      # khách của mình: như cũ
    assert c.post("/api/tasks/bulk", json={"items": [{"customer_id": 2, "title": "Chúc mừng", "auto_key": "bd:2"}]}).json()["created"] == 1
    c = login(client, "viec.a")                     # chỉ trang Công việc, phạm vi team An (Sale An, Sale Bình)
    assert c.post("/api/tasks", json={"title": "x", "customer_id": 2}).status_code == 200
    assert c.post("/api/tasks", json={"title": "x", "customer_id": 3}).status_code == 403             # khách team Dũng
    c = login(client, "kt.a")                       # kế toán nhắc công nợ khách của mọi sale
    assert c.post("/api/tasks", json={"title": "Nhắc công nợ", "type": "debt", "customer_id": 3, "assigned_to": "Sale Dũng",
                                      "auto_key": "debt:3:2026-12"}).status_code == 200
    bad = db.one("""SELECT COUNT(*) n FROM tasks WHERE (customer_id IN (1,3) AND created_by IN ('mkt.a','hcns.a','hh.a','trong.a','sale.binh','viec.a'))
                    OR lead_id IS NOT NULL""")["n"]
    assert bad == 0
    client.cookies.clear()


def test_goi_y_viec_chi_nguoi_co_trang_ve_khach(client, monkeypatch):
    """Gợi ý việc (sinh nhật, mua lại, ngừng mua: SĐT, sale, doanh số) trước theo quyền xem việc: nhóm tự tạo có "xem việc mọi người" nhưng
    không có trang về khách vẫn nhận gợi ý của mọi khách."""
    _seed()
    monkeypatch.setattr(reports, "birthdays", lambda days, s=None: [{"id": 1, "name": "Spa Hoa Mai", "contact_number": "0912000111", "sale": "Sale An",
                                                                     "birthday_ddmm": "29/12", "days_until": 1, "next_birthday": "2026-12-29",
                                                                     "lifetime_revenue": 90_000_000}])
    _role("truong_vp", ["events", "workflow", "training"], perms=["task_all"])
    add_user("tvp.a", role="truong_vp", dept="HCNS")
    assert login(client, "tvp.a").get("/api/tasks/suggest").json() == []
    assert "0912000111" in login(client, "kt.a").get("/api/tasks/suggest").text        # có trang về khách: như cũ
    client.cookies.clear()


def test_cong_theo_duong_that_khong_theo_host(client):
    """page_guard xét đúng đường bộ định tuyến khớp (scope["path"]); trước xét request.url.path dựng từ Host nên Host "crm.local/x" (gọi thẳng
    cổng 8000, Caddy không cho) làm lệch đường và lọt chặn."""
    _seed()
    c = login(client, "hcns.a")
    for path in (S + "?q=Spa", "/api/customers/1"):
        r = c.get(path, headers={"host": "crm.local/x"})
        assert r.status_code in (403, 404) and "0912000111" not in r.text and "Spa Hoa Mai" not in r.text, (path, r.status_code)
    client.cookies.clear()


# Vòng soát chéo thứ hai: nút "Đã chúc" sinh nhật (auto_done) gắn được khách bất kỳ; SĐT khách trong danh sách việc cho người không có trang
# về khách; gợi ý việc vượt phạm vi khi có quyền "xem việc mọi người"; lead của sale khác mở được / gắn được vào việc theo mã số
def test_da_chuc_sinh_nhat_chi_khach_duoc_chon(client):
    """Trước: POST /api/tasks/auto_done chỉ kiểm allowed() (luôn đúng với phạm vi Tất cả) → Marketing / HCNS gắn mọi khách vào một việc đã xong
    rồi đọc tên, mã, SĐT ở /api/tasks?status=done."""
    _seed()
    for u in ("mkt.a", "hcns.a", "tphcns.a", "head.a", "trong.a"):
        c = login(client, u)
        for cid in (1, 4, 99):
            assert c.post("/api/tasks/auto_done", json={"key": f"bd:{cid}:2026-12-29"}).status_code == 403, (u, cid)
        assert "0912000" not in c.get("/api/tasks", params={"status": "done"}).text
    c = login(client, "sale.binh")
    assert c.post("/api/tasks/auto_done", json={"key": "bd:1:2026-12-29"}).status_code == 403          # khách của Sale An
    assert c.post("/api/tasks/auto_done", json={"key": "bd:2:2026-12-29", "result": "Đã gọi chúc"}).status_code == 200
    assert [(r["customer_id"], r["contact_number"]) for r in c.get("/api/tasks", params={"status": "done"}).json()] == [(2, "0912000222")]
    assert db.one("SELECT COUNT(*) n FROM tasks")["n"] == 1
    client.cookies.clear()


def test_sdt_trong_viec_chi_nguoi_co_trang_ve_khach(client):
    """Người chỉ có trang Công việc (ô chọn khách rút gọn) hay quyền "xem việc mọi người" mà không có trang về khách: việc vẫn hiện tên / mã
    khách, không hiện SĐT khách / lead — trước gắn khách vào việc (hay xem việc người khác) là đọc được SĐT của mọi khách."""
    _seed()
    _role("truong_vp", ["events", "workflow", "training"], perms=["task_all"])
    add_user("tvp.a", role="truong_vp", dept="HCNS")
    with db.cursor() as con:
        con.execute("INSERT INTO leads(id,name,phone,sale,status,created,updated) VALUES(7,'Chị Lan','0988000777','Sale An','new','2026-12-01','2026-12-01')")
    c = login(client, "viec.a")                                   # chỉ trang Công việc, phạm vi team An
    assert c.post("/api/tasks", json={"title": "Gọi Anh Bảo", "customer_id": 2}).status_code == 200
    assert c.post("/api/tasks/bulk", json={"items": [{"customer_id": 1, "title": "Gọi Hoa Mai", "auto_key": "x1"}]}).json()["created"] == 1
    L = c.get("/api/tasks").json()
    assert {(r["customer_code"], r["customer_name"]) for r in L} == {("KH0002", "Anh Bảo Spa"), ("KH0001", "Spa Hoa Mai")}
    assert all(r["contact_number"] is None for r in L) and "0912000" not in c.get("/api/tasks/today").text
    c = login(client, "lead.an")                                  # có trang về khách: như cũ
    assert c.post("/api/tasks", json={"title": "Gọi lead", "lead_id": 7, "assigned_to": "Sale An"}).status_code == 200
    rows = c.get("/api/tasks", params={"sale": "Sale An"}).json()
    assert "0988000777" in {r["lead_phone"] for r in rows}
    assert "0988000777" in c.get("/api/tasks/today").text                       # Việc cần làm (việc giao cho chính mình): như cũ
    c = login(client, "tvp.a")                                    # thấy việc mọi người (task_all) nhưng không có trang về khách
    body = c.get("/api/tasks").text
    assert "Anh Bảo Spa" in body and "0912000" not in body and "0988000777" not in body
    client.cookies.clear()


def test_goi_y_viec_trong_pham_vi_khi_xem_viec_moi_nguoi(client, monkeypatch):
    """Quyền "xem việc mọi người" (task_all) không mở rộng phạm vi khách: sale phạm vi Của mình có task_all chỉ nhận gợi ý khách của mình."""
    _seed()
    monkeypatch.setattr(reports, "birthdays", lambda days, s=None: [
        {"id": i, "name": n, "contact_number": p, "sale": sl, "birthday_ddmm": "29/12", "days_until": 1, "next_birthday": "2026-12-29",
         "lifetime_revenue": 1} for i, n, p, sl in ((1, "Spa Hoa Mai", "0912000111", "Sale An"), (2, "Anh Bảo Spa", "0912000222", "Sale Bình"),
                                                   (3, "Chị Cúc Spa", "0912000333", "Sale Dũng")) if s is None or sl in ([s] if isinstance(s, str) else s)])
    _role("sale_tall", ["customers", "tasks"], scope="own", perms=["task_all"])
    add_user("tall.binh", role="sale_tall", dept="SALE", sale_name="Sale Bình")
    got = login(client, "tall.binh").get("/api/tasks/suggest").json()
    assert {r["customer_id"] for r in got} == {2}
    assert {r["customer_id"] for r in login(client, "kt.a").get("/api/tasks/suggest").json()} == set()     # kế toán: việc của mình (như cũ)
    client.cookies.clear()


def test_lead_cua_sale_khac_khong_mo_duoc(client):
    """GET /api/leads/{id} lọc như danh sách lead (theo sale của lead); việc chỉ gắn lead tồn tại, trong phạm vi."""
    _seed()
    with db.cursor() as con:
        con.executemany("INSERT INTO leads(id,name,phone,sale,status,created,updated) VALUES(?,?,?,?,'new','2026-12-01','2026-12-01')",
                        [(7, "Chị Lan", "0988000777", "Sale Dũng"), (8, "Anh Minh", "0988000888", "Sale Bình")])
    c = login(client, "sale.binh")
    assert "0988000777" not in c.get("/api/leads").text                                        # danh sách: như cũ
    assert c.get("/api/leads/7").status_code == 403 and c.get("/api/leads/8").json()["lead"]["phone"] == "0988000888"
    assert c.post("/api/tasks", json={"title": "x", "lead_id": 7}).status_code == 403
    assert c.post("/api/tasks", json={"title": "x", "lead_id": 99}).status_code == 404
    assert c.post("/api/tasks", json={"title": "x", "lead_id": "abc"}).status_code == 400
    assert c.post("/api/tasks", json={"title": "Gọi Anh Minh", "lead_id": 8}).status_code == 200
    assert login(client, "kt.a").get("/api/leads/7").status_code == 200                         # phạm vi Tất cả: như cũ
    client.cookies.clear()
