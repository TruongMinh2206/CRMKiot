"""Hỗ trợ khách có chi phí → tự tạo đề xuất "Chi phí hỗ trợ khách": Kế toán bán hàng duyệt lần 1, sếp duyệt lần 2; mỗi bước có
thông báo; bị trả lại thì sale sửa lần hỗ trợ là gửi lại; đang chờ / đã duyệt thì không sửa được số tiền. Tên giả."""
import json

from app import db, request as rq, workflow

from conftest import add_user, login


def _seed():
    add_user("sale.ap", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("kt.ap", role="accountant", dept="KT", display_name="Kế toán A")
    add_user("sep.ap", role="bgd", dept="BGD", display_name="Sếp A")
    db.set_meta("rq_roles", json.dumps({"kt_bh": ["kt.ap"], "gd_kd": ["sep.ap"]}))
    workflow._pcache.clear()                         # danh sách người có bộ nhớ đệm: bài trước có thể đã nạp
    rq.seed()
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách 1',1,'Sale B')")


def _body(**kw):
    b = {"kind": "store", "day": "2026-12-11", "owner": "Sale B", "customers": [{"code": "KH1"}], "gifts": [],
         "costs": [{"name": "Xăng xe", "amount": 150000}], "factor": 100}
    b.update(kw)
    return b


def _notes(user):
    return [r["text"] for r in db.rows("SELECT text FROM notifications WHERE username=? ORDER BY id", (user,))]


def test_duyet_2_buoc_va_thong_bao(client):
    _seed()
    s = login(client, "sale.ap")
    r = s.post("/api/pos", json=_body()).json()
    x = r["rq"]
    assert x["created"] and x["status"] == "pending" and x["code"].startswith("DX-")
    req = db.one("SELECT grp, amount, title, data FROM rq_requests WHERE id=?", (x["id"],))
    assert req["grp"] == "ho_tro_khach" and req["amount"] == 150000 and "Đi điểm bán" in req["title"]
    assert json.loads(req["data"])["ma_ho_tro"] == f"HT-{r['id']}"
    assert any("chờ bạn duyệt" in t for t in _notes("kt.ap")) and not _notes("sep.ap")            # bước 1: kế toán bán hàng
    row = {p["id"]: p for p in s.get("/api/pos").json()["rows"]}[r["id"]]
    assert row["rq"]["status"] == "pending" and row["rq"]["step"] == "Kế toán bán hàng duyệt"
    # đang chờ duyệt: không sửa được số tiền, sửa chỗ khác vẫn được
    assert s.post("/api/pos", json=_body(id=r["id"], costs=[{"name": "Xăng xe", "amount": 200000}])).status_code == 400
    assert s.post("/api/pos", json=_body(id=r["id"], title="Ghé cửa hàng")).status_code == 200
    k = login(client, "kt.ap")
    assert k.get("/api/tasks/today").json()["rq_wait"] == 1                                       # hiện ở Việc cần làm của kế toán
    assert k.post(f"/api/rq/{x['id']}/decide", json={"decision": "approve"}).json()["status"] == "pending"
    assert any("chờ bạn duyệt" in t for t in _notes("sep.ap"))                                    # bước 2: sếp
    assert login(client, "sep.ap").post(f"/api/rq/{x['id']}/decide", json={"decision": "approve"}).json()["status"] == "approved"
    assert any("đã được chấp thuận" in t for t in _notes("sale.ap"))
    row = {p["id"]: p for p in login(client, "sale.ap").get("/api/pos").json()["rows"]}[r["id"]]
    assert row["rq"]["status"] == "approved" and row["rq"]["status_vn"] == "Đã chấp thuận"
    assert client.post("/api/pos", json=_body(id=r["id"], costs=[{"name": "Xăng xe", "amount": 1}])).status_code == 400   # đã duyệt: khoá tiền


def test_tra_lai_thi_sua_la_gui_lai(client):
    _seed()
    s = login(client, "sale.ap")
    r = s.post("/api/pos", json=_body()).json()
    rid = r["rq"]["id"]
    k = login(client, "kt.ap")
    assert k.post(f"/api/rq/{rid}/decide", json={"decision": "return", "note": "Thiếu hoá đơn xăng"}).json()["status"] == "returned"
    assert any("bị trả lại" in t for t in _notes("sale.ap"))
    s = login(client, "sale.ap")
    assert [x["code"] for x in s.get("/api/tasks/today").json()["rq_back"]] == [r["rq"]["code"]]
    x = s.post("/api/pos", json=_body(id=r["id"], costs=[{"name": "Xăng xe", "amount": 120000}])).json()["rq"]
    req = db.one("SELECT status, round, amount FROM rq_requests WHERE id=?", (rid,))
    assert (x["id"], x["created"], req["status"], req["round"], req["amount"]) == (rid, False, "pending", 2, 120000)
    k = login(client, "kt.ap")
    assert k.post(f"/api/rq/{rid}/decide", json={"decision": "reject", "note": "Không duyệt"}).json()["status"] == "rejected"
    x = login(client, "sale.ap").post("/api/pos", json=_body(id=r["id"])).json()["rq"]          # bị từ chối: sửa lại là tạo đề xuất mới
    assert x["created"] and x["id"] != rid and db.one("SELECT rq_id FROM pos_support WHERE id=?", (r["id"],))["rq_id"] == x["id"]


def test_khong_chi_phi_va_lan_cu_khong_can_duyet(client):
    _seed()
    s = login(client, "sale.ap")
    r = s.post("/api/pos", json=_body(costs=[])).json()
    assert "rq" not in r                                                                         # không có chi phí: không cần duyệt
    with db.cursor() as con:                                                                     # lần hỗ trợ cũ (trước khi có duyệt)
        pid = con.execute("""INSERT INTO pos_support(kind,day,owner,customers,gifts,costs,factor,created_by)
                             VALUES('gift','2026-11-01','Sale B','[{"code":"KH1","name":"Khách 1"}]','[]','[]',100,'sale.ap')""").lastrowid
    assert "rq" not in s.post("/api/pos", json=_body(id=pid, kind="gift", day="2026-11-01")).json()
    assert db.one("SELECT COUNT(*) n FROM rq_requests")["n"] == 0
