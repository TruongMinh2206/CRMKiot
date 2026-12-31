"""Quy trình (pipeline kéo thả): quyền chuyển bước theo từng bước, điều kiện bắt buộc, chống ghi đè, trả lại / huỷ,
tạo phiếu từ đơn KiotViet đã đồng bộ (không trùng, gắn hoá đơn, đóng phiếu khi đơn huỷ), hạn theo giờ làm việc."""
import base64
from datetime import datetime, timedelta

from app import db, workflow
from conftest import add_user, login


def _people():
    workflow._pcache.clear()
    add_user("sale1", role="sale", dept="SALE", sale_name="Sale A", display_name="Sale A")
    add_user("qlk", role="kho", dept="KHO", display_name="Quản lý kho")
    add_user("kho1", role="kho", dept="KHO", display_name="Kho 1")
    add_user("kho2", role="kho", dept="KHO", display_name="Kho 2")
    add_user("kt", role="accountant", dept="KT", display_name="Kế toán")
    add_user("mkt", role="mkt", dept="MKT", display_name="Marketing")


def _order(oid=1, code="DH001", status=1, sv="Phiếu tạm", date="2026-12-11T08:30:00"):
    with db.cursor() as con:
        con.execute("""INSERT OR REPLACE INTO orders(id,code,purchase_date,sold_by_name,customer_id,customer_name,total,status,status_value)
                       VALUES(?,?,?,?,?,?,?,?,?)""", (oid, code, date, "Sale A", 7, "Shop Hoa", 1_500_000, status, sv))


def _invoice(iid=10, code="HD001", order_code="DH001"):
    with db.cursor() as con:
        con.execute("""INSERT OR REPLACE INTO invoices(id,code,purchase_date,sold_by_name,customer_id,customer_name,order_code,total,status,status_value)
                       VALUES(?,?,?,?,?,?,?,?,1,'Hoàn thành')""", (iid, code, "2026-12-11T09:00:00", "Sale A", 7, "Shop Hoa", order_code, 1_500_000))


def _enable(admin, **cfg):
    """Bật tự tạo phiếu XLD. Mặc định các bài cũ lấy theo đơn đặt hàng; bài "như Base" truyền source="all"."""
    r = admin.post("/api/wf/templates/xld", json={"cfg": {"auto": True, "from": "2026-12-01", "source": "order", **cfg}})
    assert r.status_code == 200, r.text


def _open_xld(admin):
    """Bài cũ: Sale tạo tay phiếu Xử lý đơn (mặc định giờ chỉ BGĐ / quản trị) — mở cho mọi người."""
    with db.cursor() as con:                  # ghi thẳng: client dùng chung phiên đăng nhập với admin
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.creators',json('{}')) WHERE code='xld'")


def _t(tid):
    return db.one("SELECT * FROM wf_tickets WHERE id=?", (tid,))


def _send(client, tid):
    """Người đang đăng nhập chuyển phiếu sang bước kế tiếp (VD Sale gửi duyệt phiếu Huỷ đơn)."""
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "rev": _t(tid)["rev"]}).status_code == 200


JPG = base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 64).decode()


def _photo(client, tid, user, pw=None):
    """Tải một ảnh (giả) lên bước đang làm của phiếu."""
    login(client, user, *([pw] if pw else []))
    return client.post(f"/api/wf/tickets/{tid}/files", json={"mime": "image/jpeg", "data": JPG, "name": "anh.jpg"})


def test_gio_lam_viec():
    hol = {"2026-12-14"}
    fri = datetime(2026, 12, 11, 16, 30)                                   # T6 16:30
    assert workflow.add_work(fri, 2, set()) == datetime(2026, 12, 12, 9, 0)      # còn 1 giờ T6, sang T7 8:00 + 1 giờ
    assert workflow.add_work(fri, 5, set()) == datetime(2026, 12, 12, 12, 0)     # 1 giờ T6 + 4 giờ sáng T7
    assert workflow.add_work(fri, 6, set()) == datetime(2026, 12, 14, 9, 0)      # T7 chỉ buổi sáng, CN nghỉ
    assert workflow.add_work(fri, 6, hol) == datetime(2026, 12, 15, 9, 0)        # T2 là ngày lễ
    assert workflow.add_work(datetime(2026, 12, 10, 11, 0), 2, set()) == datetime(2026, 12, 10, 14, 30)   # nghỉ trưa không tính
    assert workflow.work_minutes(datetime(2026, 12, 10, 11, 0), datetime(2026, 12, 10, 14, 30), set()) == 120


def test_tu_tao_phieu_tu_don_va_khong_trung(admin):
    _people()
    _order()
    assert workflow.ingest()["skipped"]                                    # chưa bật tự tạo phiếu: không làm gì
    _enable(admin)
    assert workflow.ingest()["created"] == 1
    assert workflow.ingest()["created"] == 0                               # chạy lại không sinh trùng
    t = db.one("SELECT * FROM wf_tickets")
    assert (t["code"], t["step"], t["assignee"], t["sale"], t["invoice_code"]) == ("XLD-00001", 0, "sale1", "Sale A", None)
    _invoice()
    assert workflow.ingest()["invoice"] == 1
    assert _t(t["id"])["invoice_code"] == "HD001"
    _order(status=4, sv="Đã hủy")
    assert workflow.ingest()["cancelled"] == 1
    t = _t(t["id"])
    assert (t["status"], t["fail_reason"]) == ("failed", "Đơn đã huỷ trên KiotViet")


def test_don_cu_va_don_huy_khong_tao_phieu(admin):
    _people()
    _order(1, "DH001", date="2026-11-20T08:00:00")                         # trước ngày bắt đầu
    _order(2, "DH002", status=4, sv="Đã hủy")
    _enable(admin)
    assert workflow.ingest()["created"] == 0


def test_tu_chuyen_buoc_1_khi_co_hoa_don(admin):
    _people()
    _order()
    _enable(admin, auto_step1=True)
    workflow.ingest()
    _invoice()
    assert workflow.ingest()["auto"] == 1
    t = db.one("SELECT * FROM wf_tickets")
    assert t["step"] == 1 and t["assignee"] is None                        # bước Phân công kho: cả phòng kho, chờ nhận


def test_di_het_quy_trinh_va_kiem_quyen(client, admin):
    _people()
    _order()
    _enable(admin)
    workflow.ingest()
    tid = db.one("SELECT id FROM wf_tickets")["id"]

    def mv(user, **b):
        login(client, user)
        b.setdefault("rev", _t(tid)["rev"])
        return client.post(f"/api/wf/tickets/{tid}/move", json=b)

    assert mv("kho1", to="next").status_code == 403                       # chưa đến lượt kho
    assert mv("mkt", to="next").status_code == 403
    r = mv("sale1", to="next", checked=True)
    assert r.status_code == 400 and "hoá đơn" in r.json()["detail"]        # bước 1 cần hoá đơn
    assert mv("sale1", to="next", checked=True, invoice_code="HD999").status_code == 400     # hoá đơn không có trong KiotViet
    _invoice()
    assert "xác nhận" in mv("sale1", to="next", invoice_code="HD001").json()["detail"]
    assert mv("sale1", to="next", checked=True, invoice_code="HD001", rev=99).status_code == 409   # dữ liệu cũ: không ghi đè
    assert mv("sale1", to="next", checked=True, invoice_code="HD001").status_code == 200
    t = _t(tid)
    assert (t["step"], t["assignee"], t["invoice_code"]) == (1, None, "HD001")
    # bước 2: cả phòng kho; chọn người đóng gói là bắt buộc và phải thuộc phòng kho
    assert mv("qlk", to="next").status_code == 400
    assert mv("qlk", to="next", assignee="mkt").status_code == 400
    assert mv("qlk", to="next", assignee="kho1").status_code == 200
    assert _t(tid)["assignee"] == "kho1"
    assert mv("kho2", to="next", checked=True).status_code == 403          # phiếu đã giao riêng cho kho1
    assert mv("kho1", to=0).status_code == 400                             # trả lại phải có lý do
    assert mv("kho1", to=1, note="Thiếu hàng").status_code == 200
    assert _t(tid)["assignee"] == "qlk"                                    # về đúng người đã làm bước đó
    assert mv("qlk", to="next", assignee="kho2").status_code == 200
    r = mv("kho2", to="next", checked=True)
    assert r.status_code == 400 and "Ảnh đóng gói" in r.json()["detail"]   # đóng gói phải có ảnh
    assert _photo(client, tid, "kho2").status_code == 200
    assert mv("kho2", to="next", checked=True).status_code == 200
    assert mv("qlk", to="next", assignee="kho1").status_code == 200        # điều phối (duyệt) + chọn người giao
    assert mv("kho1", to=6).status_code == 400                             # không nhảy cóc
    r = mv("kho1", to="next")
    assert r.status_code == 400 and "gửi hàng" in r.json()["detail"]       # ảnh đóng gói ở bước 3 không tính cho bước giao
    assert _photo(client, tid, "kho1").status_code == 200
    assert mv("kho1", to="next").status_code == 200
    assert mv("sale1", to="next", checked=True).status_code == 200
    assert mv("sale1", to="next").status_code == 403                       # bước kế toán
    assert mv("kt", to="next").status_code == 200
    t = _t(tid)
    assert (t["status"], t["due"]) == ("done", None)
    acts = [r["action"] for r in db.rows("SELECT action FROM wf_log WHERE ticket_id=? ORDER BY id", (tid,))]
    assert acts == ["create", "next", "next", "back", "next", "file", "next", "next", "file", "next", "next", "done"]   # như Base: bước 4, 7 là bước làm thường


def test_xem_phieu_theo_quyen_va_huy(client, admin):
    _people()
    _order()
    _enable(admin)
    workflow.ingest()
    tid = db.one("SELECT id FROM wf_tickets")["id"]
    login(client, "mkt")
    assert client.get("/api/wf/board").json()["tickets"] == []
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 403
    login(client, "sale1")
    b = client.get("/api/wf/board").json()
    assert [c["code"] for c in b["tickets"]] == ["XLD-00001"] and b["tickets"][0]["act"]
    r = client.post(f"/api/wf/tickets/{tid}/move", json={"to": "fail", "rev": _t(tid)["rev"], "note": "Khách huỷ"})
    assert r.status_code == 403                                            # Xử lý đơn: Sale không đóng phiếu (dùng Xin huỷ)
    login(client, "admin", "admin-test")
    r = client.post(f"/api/wf/tickets/{tid}/move", json={"to": "fail", "rev": _t(tid)["rev"]})
    assert r.status_code == 400                                            # huỷ phải có lý do
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "fail", "rev": _t(tid)["rev"], "note": "Khách huỷ"}).status_code == 200
    login(client, "sale1")
    assert client.post(f"/api/wf/tickets/{tid}/reopen", json={"rev": _t(tid)["rev"]}).status_code == 403   # chỉ quản lý quy trình mở lại
    login(client, "admin", "admin-test")
    assert client.post(f"/api/wf/tickets/{tid}/reopen", json={"rev": _t(tid)["rev"]}).status_code == 200
    assert _t(tid)["status"] == "open"


def test_nhan_viec_va_giao_viec(client, admin):
    _people()
    _order()
    _enable(admin, auto_step1=True)
    workflow.ingest()
    _invoice()
    workflow.ingest()
    tid = db.one("SELECT id FROM wf_tickets")["id"]
    login(client, "kho1")
    assert client.post(f"/api/wf/tickets/{tid}/assign", json={"rev": _t(tid)["rev"], "assignee": "kho2"}).status_code == 403
    assert client.post(f"/api/wf/tickets/{tid}/assign", json={"rev": _t(tid)["rev"], "assignee": "kho1"}).status_code == 200
    assert _t(tid)["assignee"] == "kho1"
    login(client, "kho2")
    assert client.post(f"/api/wf/tickets/{tid}/assign", json={"rev": _t(tid)["rev"], "assignee": "kho2"}).status_code == 403   # đã có người nhận


def test_tao_phieu_tay_va_sua_mau_len_phien_ban(client, admin):
    _people()
    _order()
    login(client, "sale1")
    _open_xld(admin)
    r = client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "dh001"})
    assert r.status_code == 200
    assert client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH001"}).status_code == 400     # một đơn một phiếu
    assert client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH404"}).status_code == 400
    assert client.post("/api/wf/templates/xld", json={"cfg": {"auto": True}}).status_code == 403          # sale không sửa mẫu
    login(client, "admin", "admin-test")
    steps = client.get("/api/wf").json()["templates"][0]["steps"]
    steps = steps[:2] + [{"name": "Giao", "mode": "do", "who": {"type": "dept", "value": "KHO"}, "hours": 3}]
    r = client.post("/api/wf/templates/xld", json={"steps": steps})
    assert r.status_code == 200 and r.json()["ver"] == 2
    old = _t(r.json() and db.one("SELECT id FROM wf_tickets")["id"])
    assert old["tver"] == 1                                                # phiếu đang chạy giữ phiên bản cũ
    bad = steps[:1] + [{"name": "X", "mode": "do", "who": {"type": "pick", "value": "KHO"}, "hours": 1}]
    assert client.post("/api/wf/templates/xld", json={"steps": bad}).status_code == 400   # "người được chọn" cần bước trước chọn


def test_du_13_quy_trinh_nhu_base_va_mau_hop_le(admin):
    ov = admin.get("/api/wf").json()
    tps = ov["templates"]
    assert [t["code"] for t in tps] == ["xld", "huydon", "hoankho", "hoanncc", "tt_quatang", "tt_tien", "tt_congno", "tt_chiendich", "quatang",
                                        "chiendich", "kiemkho", "doitru_kh", "xoasuakt"]      # đúng 13 quy trình trên Base
    assert {h["code"] for h in ov["hidden"]} == {"xuatncc", "minigame", "chuyenkho", "giavon", "gianhap", "noprut", "muontra"}
    assert list(dict.fromkeys(t["grp"] for t in tps)) == ["Đơn hàng", "Khách hàng và thưởng", "Kho và mua hàng", "Kế toán và nội bộ"]
    het = [workflow.template(d[0]) for d in workflow.DEFAULT_TEMPLATES]
    for t in het:
        assert workflow._clean_steps(t["steps"], t["fields"]) == t["steps"], t["code"]      # mẫu dựng sẵn qua được kiểm tra khi lưu
    assert len({t["prefix"] for t in het}) == 20


def test_quy_trinh_bo_sung_theo_base(client, admin):
    """Quy trình thêm từ Base: số bước, ai được tạo phiếu, ô nhập bắt buộc."""
    _people()
    with db.cursor() as con:                                                                 # đang ẩn vì không có trên Base: hiện lại để kiểm mẫu
        con.execute("UPDATE wf_templates SET active=1 WHERE active=0")
        con.execute("UPDATE wf_templates SET active=0 WHERE code='xuatncc'")
    tps = {t["code"]: t for t in admin.get("/api/wf").json()["templates"]}
    assert {c: len(tps[c]["steps"]) for c in ("doitru_kh", "giavon", "gianhap", "chuyenkho", "noprut", "minigame")} == \
        {"doitru_kh": 4, "giavon": 3, "gianhap": 3, "chuyenkho": 4, "noprut": 5, "minigame": 7}
    assert [s["mode"] for s in tps["noprut"]["steps"]] == ["do", "approve", "approve", "do", "approve"]
    assert tps["noprut"]["steps"][3]["files"]["min"] == 1                                     # bắt buộc biên lai
    assert tps["chuyenkho"]["steps"][3]["who"] == {"type": "lead", "value": "KHO"}           # trưởng kho xác nhận
    login(client, "kt")
    assert client.post("/api/wf/tickets", json={"tpl": "gianhap", "title": "Sửa giá NK01"}).status_code == 403   # chỉ thu mua
    r = client.post("/api/wf/tickets", json={"tpl": "doitru_kh", "title": "Khách B", "fields": {"content": "x"}})
    assert r.status_code == 400                                                               # thiếu ô bắt buộc
    r = client.post("/api/wf/tickets", json={"tpl": "doitru_kh", "title": "Khách B",
                                             "fields": {"content": "x", "debt_ncc": "1.000", "debt_kh": "2.000", "amount": "1.000"}})
    assert r.status_code == 200 and _t(r.json()["id"])["code"] == "DTKH-00001"
    assert client.post("/api/wf/tickets", json={"tpl": "xuatncc", "title": "x"}).status_code == 404   # tạm đóng: không tạo phiếu


def test_quy_trinh_tao_tay_nguoi_tao_va_buoc_khong_han(client, admin):
    _people()
    _order()
    login(client, "sale1")
    tid = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "DH001", "note": "Khách đổi mẫu", "fields": {"reason": "Khách đổi mẫu", "items": "1 x Kem"}}).json()["id"]
    _open_xld(admin)
    assert client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH001"}).status_code == 200   # cùng đơn, khác quy trình
    t = _t(tid)
    assert t["code"] == "HUY-00001"
    assert t["step"] == 0 and t["assignee"] == "sale1" and t["due"] is None   # Huỷ đơn: Sale xem lại rồi tự gửi duyệt; bước 1 không hạn
    login(client, "sale1")
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "rev": t["rev"]}).status_code == 200
    t = _t(tid)
    assert t["step"] == 1 and t["assignee"] is None and t["due"] == "2026-12-11T15:30"   # BGĐ 5 giờ
    assert [r["action"] for r in db.rows("SELECT action FROM wf_log WHERE ticket_id=? ORDER BY id", (tid,))] == ["create", "next"]
    login(client, "admin", "admin-test")
    for _ in range(3):
        assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "rev": _t(tid)["rev"], "checked": True}).status_code == 200
    assert _t(tid)["step"] == 4
    login(client, "sale1")
    assert client.get("/api/wf/board?tpl=huydon").json()["tickets"][0]["act"] is False         # bước BGĐ: sale chỉ xem


def test_viec_cua_toi_gop_moi_quy_trinh(client, admin):
    _people()
    _order()
    login(client, "sale1")
    hid = client.post("/api/wf/tickets", json={"tpl": "huydon", "title": "Huỷ đơn A", "fields": {"reason": "Khách đổi mẫu", "items": "1 x Kem"}}).json()["id"]
    client.post("/api/wf/tickets", json={"tpl": "quatang", "title": "Tặng quà B"})
    assert sorted(t["tpl"] for t in client.get("/api/wf/my").json()["tickets"]) == ["huydon", "quatang"]   # Huỷ đơn chờ Sale gửi duyệt
    _send(client, hid)
    my = client.get("/api/wf/my").json()["tickets"]
    assert [t["tpl"] for t in my] == ["quatang"] and all(t["step_name"] for t in my)      # đã gửi: sang BGĐ
    tps = {t["code"]: t for t in client.get("/api/wf").json()["templates"]}
    assert (tps["huydon"]["mine"], tps["quatang"]["mine"], tps["xld"]["mine"]) == (0, 1, 0)
    assert len(client.get("/api/wf/my?kind=created").json()["tickets"]) == 2
    login(client, "kt")
    assert client.get("/api/wf/my").json()["tickets"] == []
    login(client, "admin", "admin-test")
    assert [t["tpl"] for t in client.get("/api/wf/my").json()["tickets"]] == ["huydon"]   # quản trị thuộc BGĐ: bước BGĐ duyệt;
    # phiếu quà tặng đang ở bước của sale — quản trị chuyển hộ được nhưng không tính là việc của mình


def test_them_an_xoa_quy_trinh(client, admin):
    _people()
    login(client, "sale1")
    assert client.post("/api/wf/templates", json={"name": "X", "grp": "Kế toán", "prefix": "XX"}).status_code == 403
    login(client, "admin", "admin-test")
    bad = [{"name": "", "grp": "Kế toán", "prefix": "XSKT"}, {"name": "A", "grp": "", "prefix": "XSKT"},
           {"name": "A", "grp": "Kế toán", "prefix": "x-1"}, {"name": "A", "grp": "Kế toán", "prefix": "XLD"},
           {"name": "Huỷ đơn", "grp": "Kế toán", "prefix": "ABC"}]
    for b in bad:
        assert client.post("/api/wf/templates", json=b).status_code == 400, b
    r = client.post("/api/wf/templates", json={"name": "Đặt phòng họp", "grp": "Kế toán", "prefix": "dph"}).json()
    code = r["code"]
    ov = client.get("/api/wf").json()
    tp = next(t for t in ov["templates"] if t["code"] == code)
    assert (tp["prefix"], tp["grp"], len(tp["steps"]), tp["steps"][0]["who"]["type"]) == ("DPH", "Kế toán", 1, "creator")
    assert ov["templates"][-1]["code"] == code                      # thêm vào cuối danh sách
    cp = client.post("/api/wf/templates", json={"name": "Huỷ đơn 2", "grp": "Đơn hàng", "prefix": "HUY2", "copy": "huydon"}).json()["code"]
    assert len(next(t for t in client.get("/api/wf").json()["templates"] if t["code"] == cp)["steps"]) == 5
    # đổi tên / nhóm; tạo phiếu rồi thì không đổi được mã phiếu, không ẩn khi còn phiếu chạy, không xoá
    assert client.post(f"/api/wf/templates/{code}", json={"name": "Sửa phiếu KT", "grp": "Kế toán 2"}).json()["ok"]
    tid = client.post("/api/wf/tickets", json={"tpl": code, "title": "Sửa PT001"}).json()["id"]
    assert client.get(f"/api/wf/tickets/{tid}").json()["code"] == "DPH-00001"
    assert client.post(f"/api/wf/templates/{code}", json={"prefix": "SPKT"}).status_code == 400
    assert client.post(f"/api/wf/templates/{code}/state", json={"action": "hide"}).status_code == 400
    assert client.post(f"/api/wf/templates/{code}/state", json={"action": "delete"}).status_code == 400
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "fail", "note": "Thử", "rev": _t(tid)["rev"]}).status_code == 200
    assert client.post(f"/api/wf/templates/{code}/state", json={"action": "hide"}).json()["ok"]
    ov = client.get("/api/wf").json()
    assert code not in [t["code"] for t in ov["templates"]] and next(h for h in ov["hidden"] if h["code"] == code)["tickets"] == 1
    assert client.post("/api/wf/tickets", json={"tpl": code, "title": "x"}).status_code == 404     # ẩn rồi không tạo phiếu mới
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 200                                  # phiếu cũ vẫn xem được
    client.post(f"/api/wf/templates/{code}/state", json={"action": "show"})
    assert code in [t["code"] for t in client.get("/api/wf").json()["templates"]]
    # xoá: quy trình mới chưa có phiếu → xoá hẳn; quy trình mặc định → đánh dấu, khởi động lại không tạo lại
    assert client.post(f"/api/wf/templates/{cp}/state", json={"action": "delete"}).json()["ok"]
    assert workflow.template(cp) is None
    old = workflow.template("giavon")["prefix"]
    assert client.post("/api/wf/templates/giavon/state", json={"action": "delete"}).json()["ok"]
    workflow.seed()
    codes = [t["code"] for t in client.get("/api/wf").json()["templates"]]
    assert "giavon" not in codes and cp not in codes and len(codes) == 14
    assert client.post("/api/wf/templates", json={"name": "Giá vốn mới", "grp": "Kho và mua hàng", "prefix": old}).json()["ok"]   # mã phiếu đã giải phóng


def test_menu_phieu_sua_thong_tin_sua_han_chuyen_tiep(client, admin):
    _people()
    _order()
    login(client, "sale1")
    _open_xld(admin)
    tid = client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH001"}).json()["id"]
    man = client.post("/api/wf/tickets", json={"tpl": "quatang", "title": "Thưởng Shop Hoa"}).json()["id"]
    # sửa thông tin chung: người tạo được sửa; phiếu KiotViet chỉ sửa nội dung, phiếu tay sửa được khách / tiền
    assert client.post(f"/api/wf/tickets/{tid}/edit", json={"rev": _t(tid)["rev"], "title": "Shop Hoa - giao gấp", "customer_name": "X", "amount": 1}).json()["ok"]
    t = _t(tid)
    assert (t["title"], t["customer_name"], t["amount"]) == ("Shop Hoa - giao gấp", "Shop Hoa", 1_500_000)
    assert client.post(f"/api/wf/tickets/{man}/edit", json={"rev": _t(man)["rev"], "title": "Thưởng T12", "customer_name": "Shop Hoa", "amount": "250000"}).json()["ok"]
    assert (_t(man)["title"], _t(man)["amount"]) == ("Thưởng T12", 250_000)
    assert client.post(f"/api/wf/tickets/{man}/edit", json={"rev": _t(man)["rev"], "title": "x", "amount": "abc"}).status_code == 400
    assert client.post(f"/api/wf/tickets/{man}/edit", json={"title": "x", "rev": 0}).status_code == 409
    log = db.one("SELECT note FROM wf_log WHERE ticket_id=? AND action='edit' ORDER BY id DESC", (man,))["note"]
    assert "Tổng tiền: — → 250.000 đ" in log and "Nội dung: Thưởng Shop Hoa → Thưởng T12" in log
    # sửa hạn: sale (không phải trưởng phòng / quản lý) không được; quản lý được, bắt buộc lý do, hạn phải ở tương lai
    assert client.post(f"/api/wf/tickets/{tid}/due", json={"rev": _t(tid)["rev"], "due": "2030-01-02T10:00", "note": "x"}).status_code == 403
    login(client, "kho1")
    assert client.post(f"/api/wf/tickets/{man}/edit", json={"rev": _t(man)["rev"], "title": "y"}).status_code == 403
    login(client, "admin", "admin-test")
    assert client.post(f"/api/wf/tickets/{tid}/due", json={"rev": _t(tid)["rev"], "due": "2030-01-02T10:00"}).status_code == 400
    assert client.post(f"/api/wf/tickets/{tid}/due", json={"rev": _t(tid)["rev"], "due": "2020-01-02T10:00", "note": "x"}).status_code == 400
    assert client.post(f"/api/wf/tickets/{tid}/due", json={"rev": _t(tid)["rev"], "due": "2030-01-02T10:00", "note": "Khách hẹn"}).json()["ok"]
    assert _t(tid)["due"].startswith("2030-01-02T10:00")
    assert client.post(f"/api/wf/tickets/{tid}/due", json={"rev": _t(tid)["rev"], "due": "", "note": "Bỏ hạn"}).json()["ok"]
    assert _t(tid)["due"] is None and not client.get(f"/api/wf/tickets/{tid}").json()["over"]
    # chuyển tiếp: phiếu mới ở quy trình khác cho cùng đơn, ghi lịch sử cả hai phiếu; không chuyển tiếp vào chính quy trình đó
    assert client.post("/api/wf/tickets", json={"tpl": "xld", "from_id": tid}).status_code == 400
    r = client.post("/api/wf/tickets", json={"tpl": "huydon", "from_id": tid, "note": "Khách đổi ý", "fields": {"reason": "Khách đổi mẫu", "items": "1 x Kem"}}).json()
    n = _t(r["id"])
    assert (n["code"], n["doc_code"], n["customer_name"]) == ("HUY-00001", "DH001", "Shop Hoa")
    assert db.one("SELECT note FROM wf_log WHERE ticket_id=? AND action='create'", (r["id"],))["note"] == f"Chuyển tiếp từ {_t(tid)['code']}: Khách đổi ý"
    assert db.one("SELECT note FROM wf_log WHERE ticket_id=? AND action='forward'", (tid,))["note"].startswith("HUY-00001")
    r2 = client.post("/api/wf/tickets", json={"tpl": "hoanncc", "from_id": man, "fields": {"items": "1 x Kem", "reason": "Lỗi"}}).json()       # phiếu tạo tay: chép nội dung, khách, tiền
    assert (_t(r2["id"])["title"], _t(r2["id"])["amount"]) == ("Thưởng T12", 250_000)
    d = client.get(f"/api/wf/tickets/{tid}").json()
    assert (d["created_by"], d["tpl"]) == ("sale1", "xld")


def test_anh_chung_tu_theo_buoc_quyen_va_doi_chieu(client, admin):
    _people()
    _order()
    _enable(admin, auto_step1=True)
    workflow.ingest()
    _invoice()
    workflow.ingest()                                                      # có hoá đơn: tự sang bước Phân công kho
    tid = db.one("SELECT id FROM wf_tickets")["id"]
    with db.cursor() as con:
        con.execute("UPDATE orders SET description='Giao sau 14h, gọi trước' WHERE id=1")
    login(client, "qlk")
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "assignee": "kho1", "rev": _t(tid)["rev"]}).status_code == 200
    assert _photo(client, tid, "kho2").status_code == 403                  # phiếu đã giao cho kho1
    assert _photo(client, tid, "mkt").status_code == 403
    login(client, "kho1")
    bad = client.post(f"/api/wf/tickets/{tid}/files", json={"mime": "text/plain", "data": JPG, "name": "x.txt"})
    assert bad.status_code == 400
    card = next(c for c in client.get("/api/wf/board").json()["tickets"] if c["id"] == tid)
    assert card["files_need"] == 1
    assert _photo(client, tid, "kho1").status_code == 200
    d = client.get(f"/api/wf/tickets/{tid}").json()
    assert d["files_need"] == 0 and d["can_upload"] and d["doc"]["notes"] == ["Giao sau 14h, gọi trước"]
    f = d["files"][0]
    assert (f["label"], f["step"], f["can_del"]) == ("Ảnh đóng gói", 2, True)
    assert d["checks"] == []                                               # Xử lý đơn không còn mục đối chiếu
    assert [(p["label"], p["n"], p["min"]) for p in d["photos"]] == [("Ảnh đóng gói", 1, 1)]   # bước sau chưa tới: chưa hiện
    assert len(d["spent"]) == 7 and d["spent"][0] is not None and d["spent"][3] is None
    assert client.post(f"/api/wf/tickets/{tid}/files/{f['id']}/remove").json()["ok"]      # gỡ ảnh tải nhầm
    assert client.get(f"/api/wf/tickets/{tid}").json()["files_need"] == 1
    assert _photo(client, tid, "kho1").status_code == 200
    fid = client.get(f"/api/wf/tickets/{tid}").json()["files"][0]["id"]
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "checked": True, "rev": _t(tid)["rev"]}).status_code == 200
    r = client.post(f"/api/wf/tickets/{tid}/files/{fid}/remove")
    assert r.status_code == 400                                            # đã qua bước: giữ lại để đối chiếu
    login(client, "qlk")
    assert client.post(f"/api/wf/tickets/{tid}/files/{fid}/remove").status_code == 403   # không phải người tải lên


def test_thieu_anh_chi_quan_tri_va_bgd_duoc_chuyen_buoc(client, admin):
    _people()
    add_user("gd", role="sale", dept="BGD", display_name="Giám đốc")
    _order()
    _enable(admin, auto_step1=True)
    workflow.ingest()
    _invoice()
    workflow.ingest()
    tid = db.one("SELECT id FROM wf_tickets")["id"]
    login(client, "qlk")
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "assignee": "kho1", "rev": _t(tid)["rev"]}).status_code == 200
    login(client, "kho1")                                                  # nhân viên: không có ngoại lệ, kể cả gửi skip_files
    d = client.get(f"/api/wf/tickets/{tid}").json()
    assert d["files_need"] == 1 and not d["skip_files"]
    r = client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "checked": True, "skip_files": True, "rev": _t(tid)["rev"]})
    assert r.status_code == 400 and "Ảnh đóng gói" in r.json()["detail"]
    login(client, "admin", "admin-test")                                   # quản trị: phải xác nhận bỏ qua
    assert client.get(f"/api/wf/tickets/{tid}").json()["skip_files"]
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "checked": True, "rev": _t(tid)["rev"]}).status_code == 400
    assert client.post(f"/api/wf/tickets/{tid}/assign", json={"assignee": "gd", "rev": _t(tid)["rev"]}).status_code == 200
    login(client, "gd")                                                    # Ban giám đốc: được chuyển, lịch sử ghi lại
    assert client.get(f"/api/wf/tickets/{tid}").json()["skip_files"]
    r = client.post(f"/api/wf/tickets/{tid}/move", json={"to": "next", "checked": True, "skip_files": True, "rev": _t(tid)["rev"]})
    assert r.status_code == 200 and r.json()["step"] == 3
    log = db.one("SELECT note FROM wf_log WHERE ticket_id=? AND action='next' ORDER BY id DESC", (tid,))
    assert "chưa đủ \"Ảnh đóng gói\" (0/1 file)" in log["note"]


def test_giao_chua_thanh_cong_va_cai_dat_buoc(client, admin):
    _people()
    _order()
    login(client, "sale1")
    _open_xld(admin)
    tid = client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH001"}).json()["id"]
    with db.cursor() as con:
        con.execute("""UPDATE wf_tickets SET step=5, assignee='sale1', data='{"who":{"3":"qlk","4":"kho1"}}' WHERE id=?""", (tid,))
    mv = lambda **b: client.post(f"/api/wf/tickets/{tid}/move", json={"rev": _t(tid)["rev"], **b})   # noqa: E731
    assert mv(to="alt").status_code == 400                                 # bắt buộc lý do
    assert mv(to="alt", note="Khách đi vắng").status_code == 200
    t = _t(tid)
    assert (t["step"], t["assignee"]) == (3, "qlk")                        # về bước điều phối, đúng người đã điều phối
    assert db.one("SELECT note FROM wf_log WHERE ticket_id=? AND action='alt'", (tid,))["note"] == "Giao chưa thành công: Khách đi vắng"
    login(client, "qlk")
    assert mv(to="alt", note="x").status_code == 400                       # bước điều phối không có nút này
    # cài đặt bước: số file bắt buộc 0–20, nút kết quả khác chỉ trả về bước trước
    login(client, "admin", "admin-test")
    steps = workflow.template("huydon")["steps"]
    bad = [dict(s) for s in steps]
    bad[1]["alt"] = {"label": "Không duyệt", "to": 3}
    assert client.post("/api/wf/templates/huydon", json={"steps": bad}).status_code == 400
    bad = [dict(s) for s in steps]
    bad[1]["files"] = {"label": "Ảnh", "min": 30}
    assert client.post("/api/wf/templates/huydon", json={"steps": bad}).status_code == 400
    ok = [dict(s) for s in steps]
    ok[1]["files"] = {"label": "Ảnh đơn huỷ", "min": "2"}
    ok[3]["alt"] = {"label": "Sai số liệu", "to": "1"}
    assert client.post("/api/wf/templates/huydon", json={"steps": ok}).json()["ver"] == 2
    s = workflow.template("huydon")["steps"]
    assert s[1]["files"] == {"label": "Ảnh đơn huỷ", "min": 2} and s[3]["alt"] == {"label": "Sai số liệu", "to": 1}


def test_kiotviet_xuat_lai_hoa_don_sua_don_huy_don_thi_canh_bao(client, admin):
    _people()
    _order()
    _enable(admin)
    workflow.ingest()
    _invoice()
    workflow.ingest()
    tid = db.one("SELECT id FROM wf_tickets")["id"]
    with db.cursor() as con:                                               # phiếu đã sang bước đóng gói, giao cho kho1
        con.execute("UPDATE wf_tickets SET step=2, assignee='kho1' WHERE id=?", (tid,))
        con.execute("UPDATE invoices SET status=2, status_value='Đã hủy' WHERE code='HD001'")
        con.execute("""INSERT INTO invoices(id,code,purchase_date,sold_by_name,customer_id,customer_name,order_code,total,status,status_value)
                       VALUES(11,'HD001.01','2026-12-11T10:00:00','Sale A',7,'Shop Hoa','DH001',1400000,1,'Hoàn thành')""")
    r = workflow.ingest()
    t = _t(tid)
    assert (r["invoice"], r["alert"], t["invoice_code"], t["status"]) == (1, 1, "HD001.01", "open")
    assert "HD001 → HD001.01" in t["alert"] and "1.500.000 đ → 1.400.000 đ" in t["alert"]
    assert workflow.ingest()["alert"] == 0                                 # không lặp cảnh báo
    assert workflow.ingest()["created"] == 0                               # hoá đơn xuất lại không sinh phiếu mới
    login(client, "sale1")
    assert client.post(f"/api/wf/tickets/{tid}/alert", json={"rev": _t(tid)["rev"], "note": "ok"}).status_code == 403   # bước kho, không phải việc của sale
    login(client, "kho1")
    assert client.post(f"/api/wf/tickets/{tid}/alert", json={"rev": _t(tid)["rev"]}).status_code == 400              # phải ghi đã xử lý thế nào
    assert client.post(f"/api/wf/tickets/{tid}/alert", json={"rev": _t(tid)["rev"], "note": "Đã đối chiếu, bỏ 1 hộp"}).json()["ok"]
    assert _t(tid)["alert"] is None and workflow.ingest()["alert"] == 0   # đã xác nhận: không bật lại
    with db.cursor() as con:
        con.execute("UPDATE orders SET total=1600000 WHERE id=1")
    assert workflow.ingest()["alert"] == 1
    t = _t(tid)
    assert t["amount"] == 1_600_000 and "Đơn sửa trên KiotViet" in t["alert"]
    _order(status=4, sv="Đã hủy")
    with db.cursor() as con:
        con.execute("UPDATE orders SET total=1600000 WHERE id=1")
    assert workflow.ingest()["alert"] == 1
    t = _t(tid)
    assert t["status"] == "open" and "đã huỷ trên KiotViet" in t["alert"]   # đã đóng gói: không tự đóng phiếu, chờ người kiểm tra
    card = client.get("/api/wf/board").json()
    assert card["counts"]["alert"] == 1


def test_mau_mac_dinh_chua_sua_theo_ban_moi(admin):
    import json
    with db.cursor() as con:
        old = [{k: v for k, v in s.items() if k not in ("files", "alt")} for s in workflow.XLD_STEPS]
        con.execute("UPDATE wf_templates SET steps=?, vers=? WHERE code='xld'", (json.dumps(old), json.dumps({"1": old})))
    workflow.seed()
    assert workflow.template("xld")["steps"][2]["files"]["min"] == 1


def test_khoi_hoa_don_day_du(client, admin):
    _people()
    _order()
    _invoice()
    with db.cursor() as con:
        con.execute("""UPDATE invoices SET branch_name='Kho A', discount=0, total_payment=0, created_date='2026-12-11T09:05:00',
                       delivery_phone='0900000000', delivery_address='12 Đường Mẫu, Phường Mẫu', description='Dán tem đủ' WHERE code='HD001'""")
        con.execute("""INSERT INTO invoice_details(invoice_id,line,product_code,product_name,quantity,price,discount,sub_total)
                       VALUES(10,0,'SP1','Hàng tặng',5,25000,25000,0),(10,1,'SP2','Mặt nạ',100,108000,10000,9800000)""")
    login(client, "sale1")
    _open_xld(admin)
    tid = client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH001"}).json()["id"]
    d = client.get(f"/api/wf/tickets/{tid}").json()
    doc = d["doc"]
    assert (doc["kind"], doc["code"], doc["branch"], doc["seller"], doc["phone"]) == ("invoice", "HD001", "Kho A", "Sale A", "0900000000")
    assert doc["address"] == "12 Đường Mẫu, Phường Mẫu" and doc["notes"] == ["Dán tem đủ"]
    assert (doc["qty"], doc["goods"], doc["total"], doc["paid"]) == (105, 9_800_000, 1_500_000, 0)
    assert [ln["unit_out"] for ln in d["lines"]] == [0, 98_000]           # đơn giá xuất = đơn giá − giảm giá; giữ cả dòng hàng tặng


def test_mau_giong_base(admin):
    """Bước, hạn, kiểu bước, người làm theo cài đặt trên Base (đối chiếu 28/12/2026). Bước chưa có hướng dẫn: test_wf_loai."""
    hrs = lambda code: [s["hours"] for s in workflow.template(code)["steps"]]  # noqa: E731
    xld = workflow.template("xld")["steps"]
    assert hrs("xld") == [4, 4, 4, 4, 4, 8, 1] and {s["mode"] for s in xld} == {"do"}
    assert hrs("huydon") == [0, 5, 5, 5, 8] and hrs("hoankho") == [0, 12, 12, 12, 0] and hrs("hoanncc") == [8] * 5
    assert workflow.template("hoanncc")["steps"][2]["who"] == {"type": "dept", "value": "BGD"}
    assert workflow.template("hoankho")["steps"][2]["files"]["min"] == 1               # kho chụp ảnh hàng hoàn
    assert workflow.template("xld")["cfg"]["source"] == "all"                          # như Base: phiếu theo hoá đơn
    assert [f["key"] for f in workflow.template("huydon")["fields"]] == ["items", "reason", "new_code"]
    assert not workflow.template("hoankho")["public"] and not workflow.template("huydon")["public"]   # chỉ BGĐ / quản lý xem toàn bộ


def test_tao_phieu_theo_moi_hoa_don_nhu_base(admin):
    _people()
    _order()
    _invoice()                                             # HD001 xuất từ DH001
    _invoice(11, "HD002", order_code=None)                 # bán trực tiếp
    with db.cursor() as con:
        con.execute("""INSERT INTO invoices(id,code,purchase_date,sold_by_name,customer_id,customer_name,total,status,status_value)
                       VALUES(12,'HD003','2026-12-11T10:00:00','Sale A',7,'Shop Hoa',5,2,'Đã hủy')""")
    _enable(admin, source="all")
    assert workflow.ingest()["created"] == 2               # mỗi hoá đơn một phiếu; hoá đơn đã huỷ không tạo; đơn đặt không tạo riêng
    t = db.one("SELECT * FROM wf_tickets WHERE invoice_code='HD001'")
    assert (t["doc_type"], t["doc_code"], t["sale"]) == ("invoice", "HD001", "Sale A")
    with db.cursor() as con:                               # huỷ HD001, xuất lại HD001.01: phiếu cũ đổi sang hoá đơn mới, không sinh phiếu
        con.execute("UPDATE invoices SET status=2, status_value='Đã hủy' WHERE code='HD001'")
    _invoice(13, "HD001.01")
    r = workflow.ingest()
    assert r["created"] == 0 and r["invoice"] == 1 and _t(t["id"])["invoice_code"] == "HD001.01"
    assert workflow.ingest()["created"] == 0


def test_o_nhap_bat_buoc_tu_dien_hang_va_sua(client, admin):
    _people()
    _order()
    _invoice()
    with db.cursor() as con:
        con.executemany("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,price,sub_total) VALUES(10,?,?,?,1,1)",
                        [(0, "Kem A", 2), (1, "Serum B", 1)])
    login(client, "sale1")
    r = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001", "fields": {"reason": " "}})
    assert r.status_code == 400 and "Lý do huỷ đơn" in r.json()["detail"]
    r = client.post("/api/wf/tickets", json={"tpl": "hoankho", "title": "Khách trả", "fields": {"reason": "Lỗi vỏ"}})
    assert r.status_code == 400 and "Tên sản phẩm" in r.json()["detail"]         # không có mã đơn: phải tự nhập hàng
    tid = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001",
                                               "fields": {"reason": "Khách đổi mẫu", "new_code": "HD001.01"}}).json()["id"]
    d = client.get(f"/api/wf/tickets/{tid}").json()
    assert d["fields"] == {"items": "2 x Kem A\n1 x Serum B", "reason": "Khách đổi mẫu", "new_code": "HD001.01"}
    assert [f["key"] for f in d["fields_def"]] == ["items", "reason", "new_code"] and d["order"]["code"] == "DH001"
    rev = _t(tid)["rev"]
    assert client.post(f"/api/wf/tickets/{tid}/edit", json={"rev": rev, "title": d["title"], "fields": {"reason": ""}}).status_code == 400
    assert client.post(f"/api/wf/tickets/{tid}/edit", json={"rev": rev, "title": d["title"],
                                                            "fields": {"reason": "Sai giá"}}).status_code == 200
    t = _t(tid)
    assert '"reason": "Sai giá"' in t["data"] and '"items": "2 x Kem A' in t["data"]       # ô không gửi lên giữ nguyên
    assert "Lý do huỷ đơn: Khách đổi mẫu → Sai giá" in db.one("SELECT note FROM wf_log WHERE action='edit'")["note"]
    # quản lý sửa ô nhập trong Cài đặt: giữ key cũ, ô mới tự đặt key, bỏ ô trống
    f = workflow.template("huydon")["fields"] + [{"label": "Kho nhận lại", "type": "text"}, {"label": " "}]
    login(client, "admin", "admin-test")
    assert client.post("/api/wf/templates/huydon", json={"cfg": {"fields": f}}).status_code == 200
    assert [x["key"] for x in workflow.template("huydon")["fields"]] == ["items", "reason", "new_code", "f1"]
    assert workflow.template("huydon")["ver"] == 1                                       # đổi ô nhập không tạo phiên bản bước mới


def test_phan_quyen_xem_theo_luot_buoc_gui_duyet_va_thong_bao(client, admin):
    """Nhân viên chỉ thấy phiếu đến lượt mình + phiếu mình tạo; BGĐ / quản lý / người được cài thêm thấy toàn bộ;
    bước "thực hiện rồi gửi duyệt": người làm gửi, chỉ người duyệt đã chọn duyệt / trả lại; người đến lượt được báo."""
    from app import live
    as_admin = lambda: (login(client, "admin", "admin-test"), client)[1]  # noqa: E731   (admin và client dùng chung cookie)
    _people()
    add_user("gd", role="sale", dept="BGD", display_name="Giám đốc")
    workflow._pcache.clear()
    steps = workflow.template("hoankho")["steps"]
    steps[0] = {**steps[0], "mode": "review", "approver": {"type": "user", "value": "kt"}}
    assert admin.post("/api/wf/templates/hoankho", json={"steps": steps}).status_code == 200
    assert workflow.template("hoankho")["steps"][0]["approver"] == {"type": "user", "value": "kt"}
    login(client, "sale1")
    tid = client.post("/api/wf/tickets", json={"tpl": "hoankho", "title": "Khách trả",
                                               "fields": {"items": "1 x Kem", "reason": "Lỗi"}}).json()["id"]
    login(client, "mkt")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 403                     # không liên quan
    login(client, "gd")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 200                     # BGĐ luôn xem toàn bộ
    assert as_admin().post("/api/wf/templates/hoankho", json={"cfg": {"watch": {"depts": ["mkt"], "users": ["kho2", "khong-co"]}}}).status_code == 200
    assert workflow.template("hoankho")["watch"] == {"depts": ["MKT"], "users": ["kho2"]}
    for u in ("mkt", "kho2"):
        login(client, u)
        assert client.get(f"/api/wf/tickets/{tid}").status_code == 200                 # phòng / tài khoản được cài thêm
    login(client, "kho1")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 403
    mv = lambda u, **b: (login(client, u), client.post(f"/api/wf/tickets/{tid}/move", json={"rev": _t(tid)["rev"], **b}))[1]  # noqa: E731
    r = mv("sale1", to="next")                                                          # người làm: gửi duyệt, phiếu chưa sang bước sau
    assert r.status_code == 200 and r.json()["waiting"] and _t(tid)["step"] == 0
    assert "kt" in live._events[-1]["notify"]                                           # người duyệt được báo
    assert mv("sale1", to="next").status_code == 403                                    # đã gửi: chờ người duyệt
    assert mv("gd", to="next").status_code == 403                                       # người duyệt là kế toán, không phải BGĐ
    login(client, "sale1")
    assert client.get(f"/api/wf/tickets/{tid}").json()["waiting"]                       # người tạo vẫn theo dõi phiếu mình tạo
    assert mv("kt", to=0).status_code == 400                                            # chưa duyệt phải có lý do
    assert mv("kt", to=0, note="Thiếu số lượng").status_code == 200
    t = _t(tid)
    assert (t["step"], t["assignee"]) == (0, "sale1") and "sale1" in live._events[-1]["notify"]
    assert mv("sale1", to="next").status_code == 200
    assert mv("kt", to="next").status_code == 200 and _t(tid)["step"] == 1             # duyệt: sang bước BGĐ xét duyệt
    assert "gd" in live._events[-1]["notify"]                                           # BGĐ được báo đến lượt
    assert [a["action"] for a in db.rows("SELECT action FROM wf_log WHERE ticket_id=? ORDER BY id", (tid,))] == \
        ["create", "submit", "reject", "submit", "approve"]
    login(client, "kt")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 403                     # qua lượt kế toán: không còn thấy
    login(client, "gd")
    assert [c["id"] for c in client.get("/api/wf/board?tpl=hoankho&mine=1").json()["tickets"]] == [tid]
    bad = [{**steps[0], "approver": {"type": "user"}}] + steps[1:]
    assert as_admin().post("/api/wf/templates/hoankho", json={"steps": bad}).status_code == 400   # gửi duyệt cho tài khoản: phải chọn tài khoản

def test_phieu_tre_han_ghi_thoi_gian_tre(client, admin):
    """Thẻ quá hạn trả số phút trễ (giờ làm việc) để hiện "Trễ 3 giờ"; phiếu chưa trễ không có."""
    _people()
    login(client, "sale1")
    tid = client.post("/api/wf/tickets", json={"tpl": "quatang", "title": "Quà khách"}).json()["id"]
    c = client.get("/api/wf/board?tpl=quatang").json()["tickets"][0]
    assert c["late"] is None
    due = workflow._iso(workflow._now() - timedelta(days=3))           # hạn đã qua (giờ hiện tại của bài kiểm tra cố định)
    with db.cursor() as con:
        con.execute("UPDATE wf_tickets SET due=? WHERE id=?", (due, tid))
    c = client.get("/api/wf/board?tpl=quatang").json()["tickets"][0]
    assert c["over"]
    assert c["late"] == workflow.work_minutes(workflow._dt(due), workflow._now(), workflow._holidays()) > 0

def test_giao_hang_cod_va_don_lam_lai(client, admin):
    """Phiếu hiện đối tác giao, COD (= cần trả − đã trả), khối lượng, mã vận đơn; hoá đơn .01 ghi là đơn làm lại."""
    from app import sync
    assert sync._dl_info({"partnerDelivery": {"name": "Viettel Post"}, "weight": 1200, "address": "1 Đường Mẫu"})[3:] == ("Viettel Post", 1200)
    assert sync._dl_info({"address": "1 Đường Mẫu"})[3:] == (None, None)        # bán tại quầy: không có đối tác
    _people()
    _order()
    _invoice(code="HD001.01")
    with db.cursor() as con:
        con.execute("""UPDATE invoices SET total_payment=500000, delivery_partner='Viettel Post', delivery_weight=1200,
                       delivery_code='VTP123' WHERE code='HD001.01'""")
    login(client, "sale1")
    _open_xld(admin)
    tid = client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH001"}).json()["id"]
    doc = client.get(f"/api/wf/tickets/{tid}").json()["doc"]
    assert doc["ship"] == {"partner": "Viettel Post", "code": "VTP123", "weight": 1200, "cod": 1_000_000, "viettel": True, "status": None}
    assert doc["redo_of"] == "HD001"


def test_dong_bo_nhanh_chi_khi_bat_va_khong_doi_last_sync(admin, monkeypatch):
    from app import sync
    calls = []
    monkeypatch.setattr(sync, "KiotClient", lambda: object())
    monkeypatch.setattr(sync, "_sync_invoices", lambda k, **kw: calls.append(("inv", kw)) or 0)
    monkeypatch.setattr(sync, "_sync_orders", lambda k, **kw: calls.append(("ord", kw)) or 0)
    monkeypatch.setattr(sync, "_fast_k", [None])
    assert not workflow.auto_on()
    assert sync.sync_recent() is None and not calls                      # chưa đồng bộ lần đầu: bỏ qua
    db.set_meta("last_sync", "2026-12-15T08:00:00")
    _enable(admin)
    assert workflow.auto_on()
    assert sync.sync_recent() == 0
    assert [c[0] for c in calls] == ["inv", "ord"] and calls[0][1]["last_modified_from"].startswith("2026-12-15T07:30")   # lùi FAST_LOOKBACK_MIN (30 phút)
    assert db.get_meta("last_sync") == "2026-12-15T08:00:00" and db.get_meta("wf_fast_from")
    sync._lock.acquire()
    try:
        assert sync.sync_recent() is None                                # đang đồng bộ đầy đủ: không chạy chồng
    finally:
        sync._lock.release()


def test_sale_xem_phieu_don_minh_ban_chi_xem(client, admin):
    """Sale của đơn xem được phiếu Xử lý đơn ở mọi bước (không thao tác); quản lý tắt được theo quy trình."""
    _people()
    _order()
    _enable(admin, auto_step1=True)
    workflow.ingest()
    _invoice()
    workflow.ingest()                                                          # có hoá đơn: tự sang bước 2 (kho)
    tid = _t(1)["id"]
    assert _t(tid)["step"] == 1
    login(client, "sale1")
    card = next(c for c in client.get("/api/wf/board?tpl=xld").json()["tickets"] if c["id"] == tid)
    assert card["act"] is False and card["todo"] is False                      # chỉ xem
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 200
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"rev": _t(tid)["rev"], "action": "next"}).status_code == 403
    login(client, "admin", "admin-test")
    assert admin.post("/api/wf/templates/xld", json={"cfg": {"sale_view": False}}).status_code == 200
    login(client, "sale1")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 403


def test_huy_don_noi_kiotviet_va_lien_ket_phieu_xu_ly_don(client, admin):
    _people()
    _order()
    _invoice()
    _enable(admin, source="all")
    workflow.ingest()
    xld = _t(1)
    login(client, "sale1")
    hid = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001",
                                               "fields": {"items": "1 x Mặt nạ", "reason": "Khách đổi sản phẩm"}}).json()["id"]
    login(client, "admin", "admin-test")
    board = client.get("/api/wf/board?tpl=xld").json()["tickets"]
    assert next(c for c in board if c["id"] == xld["id"])["hold"]         # thẻ XLD báo "Đang xin huỷ"
    d = client.get(f"/api/wf/tickets/{hid}").json()
    assert [r["code"] for r in d["related"]] == [xld["code"]]
    assert [(c["label"], c["ok"]) for c in d["checks"][:2]] == [("Đã huỷ trên KiotViet", None), ("Đơn làm lại", None)]
    with db.cursor() as con:                                                   # BGĐ huỷ trên KiotViet, Sale làm lại đơn .01
        con.execute("UPDATE invoices SET status=2, status_value='Đã hủy' WHERE code='HD001'")
    _invoice(iid=11, code="HD001.01")
    r = workflow.ingest()
    assert r["linked"] == 2 and workflow.ingest()["linked"] == 0              # ghi một lần
    t = workflow._load(_t(hid))
    assert t["_data"]["fields"]["new_code"] == "HD001.01"
    d = client.get(f"/api/wf/tickets/{hid}").json()
    assert [c["ok"] for c in d["checks"][:2]] == [True, True]
    assert any("đã huỷ trên KiotViet" in (x["note"] or "") for x in d["log"])


def test_hoan_kho_doc_phieu_tra_hang_kiotviet(client, admin):
    _people()
    _invoice()
    login(client, "sale1")
    hid = client.post("/api/wf/tickets", json={"tpl": "hoankho", "doc_code": "HD001",
                                               "fields": {"items": "2 x Mặt nạ", "reason": "Hàng lỗi"}}).json()["id"]
    d = client.get(f"/api/wf/tickets/{hid}").json()
    chk = next(c for c in d["checks"] if c["label"] == "Phiếu trả hàng KiotViet")
    assert chk["ok"] is None and d["kv_returns"] == []                          # chưa tới bước kiểm tra KiotViet
    with db.cursor() as con:
        con.execute("""INSERT INTO returns(id,code,return_date,invoice_id,customer_id,customer_name,total,status,status_value)
                       VALUES(50,'TH001','2026-12-12 10:00:00',10,7,'Shop Hoa',216000,1,'Đã trả')""")
        con.execute("""INSERT INTO return_details(return_id,line,product_code,product_name,quantity,price,sub_total)
                       VALUES(50,0,'SP2','Mặt nạ',2,108000,216000)""")
    assert workflow.ingest()["linked"] == 1
    d = client.get(f"/api/wf/tickets/{hid}").json()
    chk = next(c for c in d["checks"] if c["label"] == "Phiếu trả hàng KiotViet")
    assert chk["ok"] is True and chk["note"].startswith("TH001: 2 SP")
    assert d["kv_returns"][0]["lines"][0]["product_name"] == "Mặt nạ"


def test_xu_ly_don_giao_hang_thanh_toan_chi_de_tham_khao(client, admin):
    """Trạng thái giao hàng / thanh toán KiotViet hiện trong khối hoá đơn để tham khảo, không thành mục đối chiếu."""
    _people()
    _order()
    _invoice()
    with db.cursor() as con:
        con.execute("""UPDATE invoices SET total_payment=500000, delivery_partner='Viettel Post',
                       delivery_status_value='Đang giao hàng' WHERE code='HD001'""")
    login(client, "sale1")
    _open_xld(admin)
    tid = client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH001"}).json()["id"]
    d = client.get(f"/api/wf/tickets/{tid}").json()
    assert d["checks"] == [] and d["doc"]["ship"]["status"] == "Đang giao hàng"
    assert (d["doc"]["total"], d["doc"]["paid"]) == (1_500_000, 500_000)       # giao diện hiện "Còn phải thu 1.000.000"


def test_the_hien_noi_dung_o_nhap_va_hoan_kho_tu_qua_buoc_kiotviet(client, admin):
    """Thẻ hiện ngắn nội dung ô nhập như Base; Hoàn kho đang ở bước xác nhận KiotViet thì tự qua khi có phiếu trả hàng."""
    _people()
    _invoice()
    login(client, "sale1")
    hid = client.post("/api/wf/tickets", json={"tpl": "hoankho", "doc_code": "HD001",
                                               "fields": {"items": "2 x  Mặt nạ\n", "reason": "Hàng lỗi"}}).json()["id"]
    card = next(c for c in client.get("/api/wf/board?tpl=hoankho").json()["tickets"] if c["id"] == hid)
    assert card["brief"] == "2 x Mặt nạ · Hàng lỗi"
    with db.cursor() as con:                                         # đưa phiếu tới bước 4 (người đề xuất xác nhận trên KiotViet)
        con.execute("UPDATE wf_tickets SET step=3 WHERE id=?", (hid,))
        con.execute("""INSERT INTO returns(id,code,return_date,invoice_id,customer_id,customer_name,total,status,status_value)
                       VALUES(50,'TH001','2026-12-12 10:00:00',10,7,'Shop Hoa',216000,1,'Đã trả')""")
    r = workflow.ingest()
    assert r["auto"] == 1 and r["linked"] == 1
    d = client.get(f"/api/wf/tickets/{hid}").json()
    assert d["step"] == 4 and d["status"] == "open"                 # sang bước BGĐ xác nhận
    assert any("Tự xác nhận: KiotViet đã có phiếu trả hàng TH001" in (x.get("note") or "") for x in d["log"])
    assert workflow.ingest()["auto"] == 0                           # chạy lại không chuyển thêm


def test_chuyen_hang_loat_va_bao_cao(client, admin):
    """Chuyển nhiều phiếu một lần: phiếu được chuyển thì chuyển, phiếu không được thì trả lý do. Báo cáo đếm theo bước."""
    _people()
    login(client, "sale1")
    ids = [client.post("/api/wf/tickets", json={"tpl": "hoankho", "title": f"Khách {i}",
                                                "fields": {"items": "1 x Kem", "reason": "Lỗi"}}).json()["id"] for i in range(2)]
    r = client.post("/api/wf/bulk", json={"action": "next", "ids": ids, "revs": {str(i): _t(i)["rev"] for i in ids}}).json()   # tạo xong đã ở bước 2 của BGĐ
    assert r["ok"] == 0 and len(r["errors"]) == 2 and "người khác" in r["errors"][0]["error"]
    assert client.post("/api/wf/bulk", json={"action": "fail", "ids": ids}).status_code == 400
    rep = admin.get("/api/wf/report?tpl=hoankho&days=30").json()
    assert rep["totals"]["open"] == 2 and rep["totals"]["created"] == 2
    assert rep["steps"][1]["open"] == 2 and rep["steps"][0]["done_n"] == 2
    assert len(rep["steps"]) == 5 and rep["people"][0]["open"] == 2

def test_vai_tro_quy_trinh_va_tung_buoc_nhu_base(client, admin):
    """Như Base: người quản trị riêng từng quy trình, nhóm được xem / được tạo phiếu, quản trị và người theo dõi từng bước
    (đổi quản trị / người theo dõi bước áp ngay, không tạo phiên bản mới)."""
    from app import live
    as_admin = lambda: (login(client, "admin", "admin-test"), client)[1]  # noqa: E731
    _people()
    cfg = {"admins": {"users": ["kho1"]}, "creators": {"depts": ["sale"]}, "viewers": {"depts": ["SALE", "KHO"]}}
    assert admin.post("/api/wf/templates/hoankho", json={"cfg": cfg}).status_code == 200
    ov = lambda u: (login(client, u), {t["code"]: t for t in client.get("/api/wf").json()["templates"]})[1]  # noqa: E731
    o = ov("kho1")
    assert o["hoankho"]["admin"] and "cfg" in o["hoankho"] and not o["xld"]["admin"] and "cfg" not in o["xld"]
    assert client.post("/api/wf/templates/hoankho", json={"cfg": {"public": False, "admins": {"users": ["kho2"]}}}).status_code == 200
    assert workflow.template("hoankho")["cfg"]["admins"]["users"] == ["kho1"]           # quản trị riêng không tự đổi người quản trị
    assert client.post("/api/wf/templates/xld", json={"cfg": {"public": False}}).status_code == 403
    o = ov("kt")
    assert "hoankho" not in o and "xld" in o                                            # ngoài nhóm được xem: không thấy quy trình
    body = {"tpl": "hoankho", "title": "Khách trả", "fields": {"items": "1 x Kem", "reason": "Lỗi"}}
    assert client.post("/api/wf/tickets", json=body).status_code == 403                 # ngoài nhóm được tạo phiếu
    assert not ov("kho2")["hoankho"]["can_create"]
    assert ov("sale1")["hoankho"]["can_create"]
    tid = client.post("/api/wf/tickets", json=body).json()["id"]
    login(client, "kho1")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 200                     # quản trị riêng xem toàn bộ phiếu
    login(client, "kho2")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 403
    tp = workflow.template("hoankho")
    steps, ver = tp["steps"], tp["ver"]
    steps[2] = {**steps[2], "watchers": {"users": ["kt"]}, "admins": {"users": ["kho2"]}}
    assert as_admin().post("/api/wf/templates/hoankho", json={"steps": steps}).status_code == 200
    assert workflow.template("hoankho")["ver"] == ver                                   # chỉ đổi vai trò bước: không tạo phiên bản mới
    login(client, "kt")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 403                     # chưa tới bước mình theo dõi
    mv = lambda u, **b: (login(client, u), client.post(f"/api/wf/tickets/{tid}/move", json={"rev": _t(tid)["rev"], **b}))[1]  # noqa: E731
    assert _t(tid)["step"] == 1                                                         # tạo đủ thông tin = xong bước 1
    as_admin().post(f"/api/wf/tickets/{tid}/move", json={"rev": _t(tid)["rev"], "to": "next"})
    assert _t(tid)["step"] == 2
    ev = live._events[-1]
    assert "kt" in ev["notify"] and "sang bước" in ev["text"]                          # người theo dõi bước được báo
    login(client, "kt")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 200 and "hoankho" in ov("kt")
    assert mv("kt", to="next").status_code == 403                                       # theo dõi: chỉ xem
    login(client, "kho2")
    assert client.get(f"/api/wf/tickets/{tid}").json()["lead"]                          # quản trị bước: giao việc / sửa hạn
    assert _photo(client, tid, "kho2").status_code == 200                              # bước nhận hàng hoàn bắt buộc ảnh
    assert mv("kho2", to="next", checked=True).status_code == 200 and _t(tid)["step"] == 3   # quản trị bước chuyển hộ
    login(client, "kt")
    assert client.get(f"/api/wf/tickets/{tid}").status_code == 403                     # phiếu qua bước: hết theo dõi
    login(client, "kho1")
    assert client.post(f"/api/wf/tickets/{tid}/move", json={"rev": _t(tid)["rev"], "to": "fail", "note": "Thử"}).status_code == 200
    assert client.post(f"/api/wf/tickets/{tid}/reopen", json={"rev": _t(tid)["rev"]}).status_code == 200   # quản trị riêng mở lại phiếu

def test_chi_dinh_nguoi_thuc_thi_dich_danh(client, admin):
    """Như "Người thực thi giai đoạn" của Base: mỗi bước chỉ định đích danh nhiều tài khoản / phòng; 1 người thì tự giao;
    bước "người được chọn" chỉ chọn trong danh sách; kiểu cũ (1 tài khoản, chọn theo phòng) vẫn chạy và lưu thành kiểu mới."""
    _people()
    add_user("ghost", role="kho", dept="KHO", display_name="Đã nghỉ")
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='ghost'")
    workflow._pcache.clear()
    pool = lambda w: set(workflow.pool({}, {"who": w}))  # noqa: E731
    assert pool({"type": "people", "depts": ["KHO"], "users": ["kt"]}) == {"qlk", "kho1", "kho2", "kt"}   # không gồm người đã khoá
    assert pool({"type": "user", "value": "kt"}) == {"kt"} and pool({"type": "pick", "value": "KHO"}) == {"qlk", "kho1", "kho2"}
    assert pool({"type": "people", "users": ["ghost"]}) == set()
    assert workflow._who_grp({"type": "pick", "depts": "KHO", "value": 5}) == {"depts": ["5"], "users": []}   # dữ liệu lạ: không lỗi 500, không tách chữ
    assert workflow._step_dept({"who": {"type": "people", "depts": ["KHO"]}}) == "KHO"                 # 1 phòng: trưởng phòng quản trị bước
    assert workflow._step_dept({"who": {"type": "people", "depts": ["KHO"], "users": ["kt"]}}) == ""

    login(client, "admin", "admin-test")
    code = client.post("/api/wf/templates", json={"name": "Giao mẫu", "grp": "Kế toán", "prefix": "GM"}).json()["code"]
    steps = [{"name": "Đề xuất", "mode": "do", "who": {"type": "creator"}, "hours": 0, "pick": True},
             {"name": "Đóng gói", "mode": "do", "who": {"type": "pick", "users": ["kho2", "kho1", "kho1"]}, "hours": 2},
             {"name": "Kế toán", "mode": "do", "who": {"type": "user", "value": "kt"}, "hours": 1}]
    for w in ({"type": "people"}, {"type": "people", "users": ["ghost"]}, {"type": "pick", "users": []}):
        bad = steps[:2] + [{**steps[2], "who": w}]
        assert client.post(f"/api/wf/templates/{code}", json={"steps": bad}).status_code == 400, w   # chưa chọn ai đang hoạt động
    assert client.post(f"/api/wf/templates/{code}", json={"steps": steps}).status_code == 200
    saved = workflow.template(code)["steps"]
    assert saved[1]["who"] == {"type": "pick", "users": ["kho1", "kho2"]}
    assert saved[2]["who"] == {"type": "people", "users": ["kt"]}                     # kiểu cũ "1 tài khoản" → chỉ định người
    assert workflow._clean_steps(saved) == saved

    tid = client.post("/api/wf/tickets", json={"tpl": code, "title": "Đơn mẫu"}).json()["id"]
    mv = lambda u, **b: (login(client, u, *(["admin-test"] if u == "admin" else [])),   # noqa: E731
                         client.post(f"/api/wf/tickets/{tid}/move", json={"rev": _t(tid)["rev"], "to": "next", **b}))[1]
    r = mv("admin", assignee="qlk")
    assert r.status_code == 200 and _t(tid)["assignee"] == "qlk"                       # quản trị quy trình chọn ngoài danh sách được
    with db.cursor() as con:                                                            # làm lại bước 1 bằng người tạo không quyền quản trị
        con.execute("UPDATE wf_tickets SET step=0, assignee='sale1', created_by='sale1' WHERE id=?", (tid,))
    assert mv("sale1", assignee="qlk").status_code == 400                               # ngoài danh sách người thực thi
    assert mv("sale1", assignee="kho1").status_code == 200 and _t(tid)["assignee"] == "kho1"
    assert mv("kho2").status_code == 403                                                # có tên trong danh sách nhưng không được giao
    assert mv("kho1").status_code == 200
    t = _t(tid)
    assert t["step"] == 2 and t["assignee"] == "kt"                                     # chỉ định 1 người: tự giao
    login(client, "kt")
    todo = client.get("/api/wf/my?kind=todo").json()["tickets"]
    assert tid in [x["id"] for x in todo]
    assert client.get("/api/wf/count").json()["todo"] == len(todo) >= 1      # số cạnh mục Quy trình ở menu = Việc của tôi
    login(client, "kho2")
    assert client.get("/api/wf/count").json()["todo"] == len(client.get("/api/wf/my?kind=todo").json()["tickets"])


def test_cho_kho_sale_bgd_de_dung(client, admin):
    """Phiếu XLD báo "đang xin huỷ" trong chi tiết; ghi chú báo người làm bước + Sale của đơn; Tổng quan có số chờ duyệt,
    bước đang ùn, số phiếu mỗi người đang giữ; báo cáo trả tài khoản người giữ phiếu."""
    from app import live
    _people()
    _order()
    _invoice()
    _enable(admin, source="all")
    workflow.ingest()
    xld = _t(1)
    login(client, "sale1")
    hid = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001", "fields": {"items": "1 x Mặt nạ", "reason": "Khách đổi ý"}}).json()["id"]
    _send(client, hid)
    d = client.get(f"/api/wf/tickets/{xld['id']}").json()
    assert d["hold"] and any(r["tpl"] == "huydon" for r in d["related"])
    login(client, "kt")
    assert client.post(f"/api/wf/tickets/{xld['id']}/comment", json={"note": "Khách cần gấp"}).status_code == 403
    login(client, "admin", "admin-test")
    assert client.post(f"/api/wf/tickets/{xld['id']}/comment", json={"note": "Khách cần gấp trong chiều nay"}).status_code == 200
    ev = live._events[-1]
    assert "sale1" in ev["notify"] and "admin" not in ev["notify"] and "Khách cần gấp" in ev["text"]
    ov = client.get("/api/wf").json()
    x = next(t for t in ov["templates"] if t["code"] == "xld")
    assert x["auto"] is True and x["all"] is True and x["jam"]["step"] == xld["step"] and x["jam"]["open"] == 1
    assert client.post(f"/api/wf/tickets/{xld['id']}/assign", json={"rev": _t(xld['id'])["rev"], "assignee": "sale1"}).status_code == 200
    ov = client.get("/api/wf").json()
    assert next(p for p in ov["people"] if p["username"] == "sale1")["load"] == 1
    rep = client.get("/api/wf/report?tpl=xld").json()
    assert {"user": "sale1", "name": "Sale A", "open": 1, "over": 0} in rep["people"]
    login(client, "kho1")
    assert not any(t["all"] for t in client.get("/api/wf").json()["templates"] if t["code"] == "xld")


def test_bon_loi_dieu_phoi_kho_va_huy_don(client, admin):
    """Bước Quản lý kho chỉ giao trưởng phòng Kho; người đã chọn người làm theo dõi / chuyển hộ phiếu mình giao;
    đơn đang xin huỷ: phiếu Xử lý đơn tạm dừng (không là việc, không tính trễ), BGĐ không duyệt thì chạy tiếp."""
    _people()
    add_user("tpk", role="head", dept="KHO", display_name="Trưởng kho")
    workflow._pcache.clear()
    _order()
    _invoice()
    _enable(admin, source="all")
    workflow.ingest()
    xid = _t(1)["id"]
    assert _t(xid)["step"] == 1                                              # đã có hoá đơn: bước 1 tự xong theo KiotViet
    mine = lambda u: (login(client, u), [c["id"] for c in client.get("/api/wf/my").json()["tickets"]])[1]  # noqa: E731
    assert mine("tpk") == [xid] and mine("kho1") == []                       # 1. chỉ trưởng phòng Kho nhận bước điều phối
    login(client, "kho1")
    assert client.post(f"/api/wf/tickets/{xid}/move", json={"to": "next", "assignee": "kho2", "rev": _t(xid)["rev"]}).status_code == 403
    login(client, "tpk")
    assert client.post(f"/api/wf/tickets/{xid}/move", json={"to": "next", "assignee": "kho1", "rev": _t(xid)["rev"]}).status_code == 200
    with db.cursor() as con:                                                 # 2. người chọn (qlk) không có quyền trưởng phòng
        con.execute("UPDATE wf_tickets SET data=json_set(data,'$.who.\"1\"','qlk') WHERE id=?", (xid,))
    login(client, "qlk")
    assert client.get(f"/api/wf/tickets/{xid}").status_code == 200
    assert client.post(f"/api/wf/tickets/{xid}/assign", json={"assignee": "kho2", "rev": _t(xid)["rev"]}).status_code == 200
    login(client, "kho1")
    assert client.get(f"/api/wf/tickets/{xid}").status_code == 403           # đã giao lại cho kho2
    # 3. Sale xin huỷ: phiếu Xử lý đơn tạm dừng
    with db.cursor() as con:
        con.execute("UPDATE wf_tickets SET due='2026-12-01T08:00' WHERE id=?", (xid,))
    login(client, "sale1")
    hid = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001",
                                               "fields": {"items": "1 x Mặt nạ", "reason": "Khách đổi ý"}}).json()["id"]
    assert _t(hid)["step"] == 0 and mine("sale1") == [hid]                   # 4. Sale xem lại rồi tự gửi duyệt
    assert mine("kho2") == []                                                # đã xin huỷ: phiếu Xử lý đơn tạm dừng ngay
    login(client, "sale1")
    _send(client, hid)
    assert _t(hid)["step"] == 1
    login(client, "admin", "admin-test")
    card = next(c for c in client.get("/api/wf/board?tpl=xld").json()["tickets"] if c["id"] == xid)
    assert card["hold"] == _t(hid)["code"] and card["over"] is False and card["late"] is None and card["due"] is None
    assert client.get("/api/wf").json()["templates"][0]["over"] == 0
    r = client.post(f"/api/wf/tickets/{hid}/move", json={"to": "fail", "note": "Không duyệt", "rev": _t(hid)["rev"]})
    assert r.status_code == 200                                              # BGĐ không duyệt huỷ: phiếu chạy tiếp, hạn tính lại
    x = workflow._load(_t(xid))
    assert "hold" not in x["_data"] and x["due"] > "2026-12-11"
    assert mine("kho2") == [xid]
    notes = [r["note"] for r in db.rows("SELECT note FROM wf_log WHERE ticket_id=? AND action IN ('hold','resume') ORDER BY id", (xid,))]
    assert notes[0].startswith("Tạm dừng") and notes[1].startswith("Tiếp tục")
    login(client, "admin", "admin-test")
    assert client.post(f"/api/wf/tickets/{hid}/reopen", json={"rev": _t(hid)["rev"]}).status_code == 200
    assert workflow._load(_t(xid))["_data"].get("hold") == _t(hid)["code"]      # mở lại phiếu Huỷ đơn: tạm dừng lại ngay


def test_nut_theo_vai_va_o_bat_buoc(client, admin):
    """Sale của đơn mới có cờ sale_of (nút Xin huỷ / Hoàn hàng); Báo cáo chỉ cho người xem toàn bộ phiếu;
    phiếu còn trống ô bắt buộc thì không chuyển bước được."""
    _people()
    _order()
    _invoice()
    _enable(admin, source="all")
    workflow.ingest()
    xid = _t(1)["id"]
    login(client, "sale1")
    assert client.get(f"/api/wf/tickets/{xid}").json()["sale_of"] is True
    b = client.get("/api/wf/board?tpl=xld").json()
    assert b["all"] is False and b["manage"] is False
    login(client, "admin", "admin-test")
    assert client.get(f"/api/wf/tickets/{xid}").json()["sale_of"] is False
    assert client.get("/api/wf/board?tpl=xld").json()["all"] is True
    login(client, "sale1")
    hid = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001",
                                               "fields": {"items": "1 x Kem", "reason": "Khách đổi ý"}}).json()["id"]
    with db.cursor() as con:                                  # phiếu cũ: chưa có lý do huỷ
        con.execute("UPDATE wf_tickets SET data=json_remove(data,'$.fields.reason') WHERE id=?", (hid,))
    login(client, "admin", "admin-test")
    d = client.get(f"/api/wf/tickets/{hid}").json()
    assert d["missing"] == ["Lý do huỷ đơn"]
    r = client.post(f"/api/wf/tickets/{hid}/move", json={"to": "next", "rev": _t(hid)["rev"]})
    assert r.status_code == 400 and "Lý do huỷ đơn" in r.json()["detail"]


def test_kiotviet_nhap_buoc_1_va_may_chu_quyet_dinh_nut(client, admin):
    """Sale lên đơn / xuất hoá đơn trên KiotViet = xong bước 1 (cả hoá đơn xuất thẳng), người làm ghi là người bán.
    Nút Xin huỷ / Hoàn hàng / In do máy chủ quyết định, tạo phiếu chuyển tiếp sai lúc bị chặn."""
    _people()
    _invoice(order_code=None)                                 # hoá đơn xuất thẳng, không qua đơn đặt
    _enable(admin, source="all")
    r = workflow.ingest()
    assert (r["created"], r["auto"]) == (1, 1)
    x = workflow._load(db.one("SELECT * FROM wf_tickets WHERE tpl='xld'"))
    assert x["step"] == 1 and x["_data"]["who"]["0"] == "sale1"
    login(client, "sale1")
    d = client.get(f"/api/wf/tickets/{x['id']}").json()
    assert d["who_done"]["0"] == "Sale A" and d["forwards"] == ["huydon"] and d["can_print"] is False
    r = client.post("/api/wf/tickets", json={"tpl": "hoankho", "from_id": x["id"], "fields": {"items": "1 x Kem", "reason": "Lỗi"}})
    assert r.status_code == 400                               # chưa giao: chưa hoàn hàng được
    login(client, "kt")
    assert client.get(f"/api/wf/tickets/{x['id']}").status_code == 403 or \
        client.get(f"/api/wf/tickets/{x['id']}").json()["forwards"] == []
    login(client, "qlk")
    assert client.get(f"/api/wf/tickets/{x['id']}").json()["can_print"] is True
    with db.cursor() as con:                                  # KiotViet báo giao thành công: đổi sang Hoàn hàng
        con.execute("UPDATE invoices SET delivery_status_value='Giao thành công' WHERE code='HD001'")
    login(client, "sale1")
    assert client.get(f"/api/wf/tickets/{x['id']}").json()["forwards"] == ["hoankho"]
    r = client.post("/api/wf/tickets", json={"tpl": "huydon", "from_id": x["id"], "fields": {"items": "1 x Kem", "reason": "Đổi ý"}})
    assert r.status_code == 400 and "xin huỷ khi đơn chưa giao" in r.json()["detail"]


def test_tam_dung_dong_phieu_va_tao_phieu_theo_vai(client, admin):
    """Phiếu Xử lý đơn tạm dừng (đơn đang xin huỷ): không chuyển bước, không in. Xử lý đơn chỉ quản lý / trưởng phòng bước
    đóng phiếu (Sale dùng "Xin huỷ"). Qua bước Sale xác nhận (kể cả bước Kế toán) thì chỉ còn Hoàn hàng.
    Mặc định: Huỷ đơn / Hoàn hàng chỉ Sale + Kế toán tạo; Xử lý đơn tạo tay chỉ BGĐ / quản trị."""
    _people()
    add_user("tpk", role="head", dept="KHO", display_name="Trưởng kho")
    workflow._pcache.clear()
    _order()
    _invoice()
    _enable(admin, source="all")
    workflow.ingest()
    xid = _t(1)["id"]
    login(client, "sale1")
    hid = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001",
                                               "fields": {"items": "1 x Kem", "reason": "Khách đổi ý"}}).json()["id"]
    login(client, "tpk")
    d = client.get(f"/api/wf/tickets/{xid}").json()
    assert d["hold"] and d["can_print"] is False and d["close"] is True
    r = client.post(f"/api/wf/tickets/{xid}/move", json={"to": "next", "assignee": "kho1", "rev": _t(xid)["rev"]})
    assert r.status_code == 400 and "tạm dừng" in r.json()["detail"]
    login(client, "admin", "admin-test")
    assert client.post(f"/api/wf/tickets/{hid}/move", json={"to": "fail", "note": "Không duyệt", "rev": _t(hid)["rev"]}).status_code == 200
    steps = workflow.steps_of(_t(xid))
    conf = next(i for i, s in enumerate(steps) if i > 0 and s["who"]["type"] == "sale")
    for step, close in ((0, False), (conf, False), (conf + 1, None)):
        with db.cursor() as con:
            con.execute("UPDATE wf_tickets SET step=?, assignee=NULL WHERE id=?", (step, xid))
        login(client, "sale1")
        d = client.get(f"/api/wf/tickets/{xid}").json()
        assert d["forwards"] == (["huydon"] if step == 0 else ["hoankho"])
        if close is not None:
            assert d["close"] is False
            r = client.post(f"/api/wf/tickets/{xid}/move", json={"to": "fail", "note": "x", "rev": _t(xid)["rev"]})
            assert r.status_code == 403
    login(client, "kho1")
    r = client.post("/api/wf/tickets", json={"tpl": "hoankho", "title": "Hoàn", "fields": {"items": "1 x Kem", "reason": "Lỗi"}})
    assert r.status_code == 403
    login(client, "sale1")
    assert client.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "HD001"}).status_code == 403
    assert client.post("/api/wf/tickets", json={"tpl": "hoankho", "title": "Hoàn",
                                                "fields": {"items": "1 x Kem", "reason": "Lỗi"}}).status_code == 200


def test_tao_lai_phieu_sau_khi_dong_tao_tay_theo_quy_tac_va_anh_bo_sung(client, admin):
    """Huỷ đơn bị từ chối thì xin huỷ lại được; tạo tay phiếu Huỷ đơn theo mã đơn cũng theo quy tắc của nút trong phiếu
    Xử lý đơn; file người tạo phiếu bổ sung không tính vào ảnh bắt buộc của bước; giờ tạm dừng không tính vào bước."""
    _people()
    add_user("sale2", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    workflow._pcache.clear()
    _order()
    _invoice()
    _enable(admin, source="all")
    workflow.ingest()
    xid = _t(1)["id"]
    login(client, "sale2")
    r = client.post("/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001", "fields": {"items": "1 x Kem", "reason": "x"}})
    assert r.status_code == 400                                   # không phải Sale của đơn
    login(client, "sale1")
    body = {"tpl": "huydon", "from_id": xid, "fields": {"items": "1 x Kem", "reason": "Khách đổi ý"}}
    h1 = client.post("/api/wf/tickets", json=body).json()["id"]
    assert client.post("/api/wf/tickets", json=body).status_code == 400          # đang có phiếu chạy
    login(client, "admin", "admin-test")
    assert client.post(f"/api/wf/tickets/{h1}/move", json={"to": "fail", "note": "Không duyệt", "rev": _t(h1)["rev"]}).status_code == 200
    login(client, "sale1")
    assert client.get(f"/api/wf/tickets/{xid}").json()["forwards"] == ["huydon"]
    r = client.post("/api/wf/tickets", json=body)
    assert r.status_code == 200 and _t(r.json()["id"])["doc_id"] is None          # xin huỷ lại được
    log = [{"at": "2026-12-14T08:00:00", "action": "create", "to_step": 0, "note": None},      # giờ tạm dừng không tính vào bước
           {"at": "2026-12-14T09:00:00", "action": "hold", "to_step": 0, "note": "Tạm dừng: HUY-00001 đang xin huỷ"},
           {"at": "2026-12-15T08:00:00", "action": "resume", "to_step": 0, "note": "Tiếp tục: HUY-00001 đã xử lý xong"},
           {"at": "2026-12-15T09:00:00", "action": "next", "to_step": 1, "note": None}]
    sp = workflow._spent(log, 2, {"status": "open"}, workflow._dt("2026-12-15T09:00:00"), workflow._holidays())
    assert sp[0] == 120 and sp[1] == 0
    # file người tạo phiếu bổ sung không tính ảnh bắt buộc
    with db.cursor() as con:
        con.execute("UPDATE wf_tickets SET created_by='sale1', step=2, assignee='kho1', data=json_remove(data,'$.hold') WHERE id=?", (xid,))
    assert _photo(client, xid, "sale1").status_code == 200
    login(client, "kho1")
    d = client.get(f"/api/wf/tickets/{xid}").json()
    assert d["files_need"] == 1 and d["files"][0]["label"] == workflow.EXTRA_FILE
