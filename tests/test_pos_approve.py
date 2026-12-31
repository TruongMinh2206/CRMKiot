"""Hỗ trợ khách có chi phí → tự tạo đề xuất "Chi phí hỗ trợ khách": Kế toán bán hàng duyệt lần 1, sếp duyệt lần 2; mỗi bước có
thông báo; bị trả lại thì sale sửa lần hỗ trợ là gửi lại; đang chờ / đã duyệt thì không sửa được số tiền; đề xuất đổi trạng thái thì
tab Hỗ trợ khách (Sự kiện › Lặp lại) cũng được báo cập nhật. Tên giả."""
import json
from datetime import datetime

from app import dash, db, live, request as rq, workflow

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
    s = login(client, "sale.ap")
    x = s.post("/api/pos", json=_body(id=r["id"], title="Ghi chú thêm", costs=[{"name": "Xăng xe", "amount": 120000}])).json()["rq"]
    assert (x["status"], x["created"]) == ("rejected", False)                                    # sửa chỗ khác: không gửi lại
    x = s.post("/api/pos", json=_body(id=r["id"])).json()["rq"]                                  # bị từ chối: đổi chi phí là tạo đề xuất mới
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


def test_them_chi_phi_sau_va_khong_sua_o_trang_de_xuat(client, clock):
    """Lưu lúc chưa có chi phí rồi mới thêm → vẫn gửi duyệt; đề xuất tự tạo không sửa / gửi lại / tạo tay ở trang Đề xuất."""
    clock.set(datetime(2026, 12, 26, 9, 0))          # lần hỗ trợ tạo sau ngày bắt đầu duyệt chi phí (pos.APPROVAL_SINCE): không phải lần cũ
    _seed()
    s = login(client, "sale.ap")
    r = s.post("/api/pos", json=_body(costs=[])).json()
    x = s.post("/api/pos", json=_body(id=r["id"])).json()["rq"]
    assert x and x["created"] and x["status"] == "pending"
    k = login(client, "kt.ap")
    k.post(f"/api/rq/{x['id']}/decide", json={"decision": "return", "note": "Sai số tiền"})
    s = login(client, "sale.ap")
    d = s.get(f"/api/rq/{x['id']}").json()
    assert d["can"]["edit"] is False and d["auto"] == "Sự kiện › Lặp lại › Hỗ trợ khách"
    assert s.post(f"/api/rq/{x['id']}/edit", json={"data": {"so_tien": 1}, "submit": True}).status_code == 400
    assert s.post("/api/rq", json={"grp": "ho_tro_khach", "title": "Tạo tay", "data": {}}).status_code == 403
    assert [b["pos_id"] for b in s.get("/api/tasks/today").json()["rq_back"]] == [r["id"]]      # Việc cần làm mở thẳng lần hỗ trợ


def test_xoa_lan_ho_tro_rut_de_xuat(client):
    _seed()
    s = login(client, "sale.ap")
    r = s.post("/api/pos", json=_body()).json()
    assert s.post(f"/api/pos/{r['id']}/delete").status_code == 200
    assert db.one("SELECT status FROM rq_requests WHERE id=?", (r["rq"]["id"],))["status"] == "cancelled"
    assert login(client, "kt.ap").get("/api/tasks/today").json()["rq_wait"] == 0                # kế toán khỏi phải duyệt việc đã xoá
    s = login(client, "sale.ap")
    r = s.post("/api/pos", json=_body()).json()
    login(client, "kt.ap").post(f"/api/rq/{r['rq']['id']}/decide", json={"decision": "approve"})
    login(client, "sep.ap").post(f"/api/rq/{r['rq']['id']}/decide", json={"decision": "approve"})
    assert login(client, "sale.ap").post(f"/api/pos/{r['id']}/delete").status_code == 400         # đã duyệt chi phí: sale không xoá
    assert login(client, "kt.ap").post(f"/api/pos/{r['id']}/delete").status_code == 200           # quản lý xoá được, đề xuất giữ nguyên
    assert db.one("SELECT status FROM rq_requests WHERE id=?", (r["rq"]["id"],))["status"] == "approved"


def test_quan_ly_sua_thi_de_xuat_van_dung_ten_sale(client):
    _seed()
    s = login(client, "sale.ap")
    r = s.post("/api/pos", json=_body()).json()
    rid = r["rq"]["id"]
    k = login(client, "kt.ap")
    k.post(f"/api/rq/{rid}/decide", json={"decision": "return", "note": "Thiếu hoá đơn"})
    x = k.post("/api/pos", json=_body(id=r["id"], costs=[{"name": "Xăng xe", "amount": 90000}])).json()["rq"]     # kế toán sửa giúp
    req = db.one("SELECT created_by, status, round, amount FROM rq_requests WHERE id=?", (rid,))
    assert (x["id"], req["created_by"], req["status"], req["round"], req["amount"]) == (rid, "sale.ap", "pending", 2, 90000)


def _live(f):
    """Sự kiện cập nhật tức thì sinh ra khi chạy f(): (khu vực, người thao tác, có chữ — ghi chuông / đẩy thông báo — hay không)."""
    a = live._seq[0]
    f()
    return sorted((e["area"], e["who"], bool(e["text"])) for e in list(live._events) if e["seq"] > a)


def test_bao_cap_nhat_o_tab_ho_tro_khach(client):
    """Lưu có chi phí, duyệt / trả lại / rút đề xuất chi phí: máy chủ báo người duyệt / người tạo ở khu vực 'rq' và phát thêm đúng một sự kiện
    'pos' không chữ (không ghi chuông thêm), người thao tác là người bấm → ai đang xem Sự kiện › Lặp lại › Hỗ trợ khách thấy nút "Có cập nhật
    mới", Tổng quan tính lại KPI (dash._CLEAR_AREAS). Lưu không chi phí, bình luận đề xuất: như cũ."""
    _seed()
    s, r = login(client, "sale.ap"), {}
    assert _live(lambda: r.update(s.post("/api/pos", json=_body()).json())) == [("pos", "sale.ap", False), ("rq", "sale.ap", True)]
    rid = r["rq"]["id"]
    assert _live(lambda: s.post("/api/pos", json=_body(costs=[]))) == [("pos", "sale.ap", False)]
    assert _live(lambda: s.post(f"/api/rq/{rid}/comment", json={"note": "Đã gửi hoá đơn"})) == [("rq", "sale.ap", True)]
    k = login(client, "kt.ap")
    dash._MEMO["kpi"] = (0, {})
    assert _live(lambda: k.post(f"/api/rq/{rid}/decide", json={"decision": "approve"})) == [("pos", "kt.ap", False), ("rq", "kt.ap", True)]
    assert not dash._MEMO                                                                        # KPI tổng hợp chỉ đếm lần đã duyệt: tính lại
    p = login(client, "sep.ap")
    assert _live(lambda: p.post(f"/api/rq/{rid}/decide", json={"decision": "return", "note": "Thiếu hoá đơn"})) == [
        ("pos", "sep.ap", False), ("rq", "sep.ap", True)]
    k = login(client, "kt.ap")                                                                   # kế toán sửa giúp → gửi lại: người thao tác là kế toán
    assert _live(lambda: k.post("/api/pos", json=_body(id=r["id"], costs=[{"name": "Xăng xe", "amount": 90000}]))) == [
        ("pos", "kt.ap", False), ("rq", "kt.ap", True)]
    s = login(client, "sale.ap")
    assert _live(lambda: s.post(f"/api/rq/{rid}/cancel", json={})) == [("pos", "sale.ap", False), ("rq", "sale.ap", False)]
    assert db.one("SELECT status FROM rq_requests WHERE id=?", (rid,))["status"] == "cancelled"


def test_chi_bao_ho_tro_khach_khi_trang_thai_doi(client):
    """Bước kế toán cần cả hai người duyệt: người đầu duyệt thì nhãn ở Hỗ trợ khách chưa đổi → chỉ báo 'rq', người sau duyệt mới báo 'pos'.
    Đề xuất thường (không do trang khác tự tạo) không báo 'pos'."""
    _seed()
    add_user("kt2.ap", role="accountant", dept="KT", display_name="Kế toán B")
    db.set_meta("rq_roles", json.dumps({"kt_bh": ["kt.ap", "kt2.ap"], "gd_kd": ["sep.ap"]}))
    workflow._pcache.clear()
    with db.cursor() as con:
        flow = json.loads(con.execute("SELECT flow FROM rq_groups WHERE code='ho_tro_khach'").fetchone()["flow"])
        flow[0]["rule"] = "all"
        con.execute("UPDATE rq_groups SET flow=? WHERE code='ho_tro_khach'", (json.dumps(flow, ensure_ascii=False),))
    rid = login(client, "sale.ap").post("/api/pos", json=_body()).json()["rq"]["id"]
    k = login(client, "kt.ap")
    assert _live(lambda: k.post(f"/api/rq/{rid}/decide", json={"decision": "approve"})) == [("rq", "kt.ap", True)]
    k = login(client, "kt2.ap")
    assert _live(lambda: k.post(f"/api/rq/{rid}/decide", json={"decision": "approve"})) == [("pos", "kt2.ap", False), ("rq", "kt2.ap", True)]
    assert db.one("SELECT stage FROM rq_requests WHERE id=?", (rid,))["stage"] == 1
    s = login(client, "sale.ap")
    x = s.post("/api/rq", json={"grp": "duyet_gia", "title": "Giá đặc biệt cho Shop A", "submit": True,
                                "data": {"san_pham": "SP01", "gia_cu": "120000", "gia_moi": "100000", "ly_do": "Khách lấy số lượng lớn"}})
    assert x.status_code == 200, x.text
    p = login(client, "sep.ap")
    assert _live(lambda: p.post(f"/api/rq/{x.json()['id']}/decide", json={"decision": "approve"})) == [("rq", "sep.ap", True)]
    assert rq.AUTO_LIVE.keys() <= rq.AUTO_GROUPS.keys()
