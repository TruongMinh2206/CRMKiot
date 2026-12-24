"""Sprint 5.7: nhiều người xử lý cùng một phiên bản phiếu. Mỗi người là một phiên đăng nhập và một kết nối SQLite riêng.

Điểm xuất phát được đồng bộ bằng hàng rào (Barrier) đặt ngay sau khi máy chủ so phiên bản lúc đọc: cả hai thao tác chắc chắn đã
đọc cùng một phiên bản và đều qua bước kiểm, rồi mới cùng ghi. Không dựa vào sleep hay may rủi."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import add_user, login
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db, live, main, workflow
from app.main import app

JPG = "/9j/4AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
LAN = 6                                             # số lần lặp mỗi cặp thao tác


def _t(tid):
    return db.one("SELECT * FROM wf_tickets WHERE id=?", (tid,))


def _logs(tid):
    return db.rows("SELECT * FROM wf_log WHERE ticket_id=? ORDER BY id", (tid,))


class San:
    """Quy trình giả 4 bước (làm → duyệt → làm → làm, bước 3 cần ảnh) và hai quản trị quy trình a, b cùng quyền."""

    def __init__(self, admin, monkeypatch):
        for u in ("a", "b"):
            add_user(u, role="kho", dept="KHO", display_name=f"Người {u.upper()}")
        workflow._pcache.clear()
        live._events.clear()                         # hàng đợi tối đa 300: chạy cả bộ kiểm tra thì đã đầy, đếm "thêm 1 tin" không tăng
        kho = {"type": "dept", "value": "KHO"}
        buoc = [{"name": "Soạn", "who": kho, "hours": 4, "mode": "do"}, {"name": "Duyệt", "who": kho, "hours": 4, "mode": "approve"},
                {"name": "Chụp ảnh", "who": kho, "hours": 4, "mode": "do", "files": {"label": "Ảnh", "min": 1}},
                {"name": "Chốt", "who": kho, "hours": 4, "mode": "do"}]
        self.tpl = admin.post("/api/wf/templates", json={"name": "Tranh chấp (giả)", "grp": "Kho", "prefix": "TCH"}).json()["code"]
        r = admin.post(f"/api/wf/templates/{self.tpl}", json={"steps": buoc, "cfg": {"admins": {"depts": [], "users": ["a", "b"]}}})
        assert r.status_code == 200, r.text
        self.ai = {u: login(TestClient(app), u) for u in ("a", "b")}
        self.rao, self.xen, self.luu = {}, None, []
        goc = workflow._check_rev

        def kiem(t, body):
            goc(t, body)
            if self.xen:                             # chạy xen một thao tác khác vào đúng giữa lúc đọc và lúc ghi
                viec, self.xen = self.xen, None
                viec()
            if t["id"] in self.rao:
                self.rao[t["id"]].wait(timeout=20)
        monkeypatch.setattr(workflow, "_check_rev", kiem)
        monkeypatch.setattr(main.backup, "save", lambda *a, **k: self.luu.append(1))

    def phieu(self, buoc=0, ten="Phiếu giả"):
        tid = self.ai["a"].post("/api/wf/tickets", json={"tpl": self.tpl, "title": ten}).json()["id"]
        for _ in range(buoc):
            if _t(tid)["step"] == 2:
                self.anh(tid)
            r = self.goi("a", tid, "move", {"to": "next", "rev": _t(tid)["rev"]})
            assert r.status_code == 200, r.text
        return tid

    def anh(self, tid, ai="a"):
        r = self.ai[ai].post(f"/api/wf/tickets/{tid}/files", json={"mime": "image/jpeg", "data": JPG, "name": "anh.jpg"})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def goi(self, ai, tid, act, body):
        return self.ai[ai].post(f"/api/wf/tickets/{tid}/{act}", json=body)

    def cung_luc(self, tids, *viec):
        """Chạy các việc cùng lúc; mỗi phiếu trong tids phải đủ người đọc xong mới được ghi."""
        self.rao = {tid: threading.Barrier(len(viec)) for tid in tids}
        try:
            with ThreadPoolExecutor(len(viec)) as ex:
                return [f.result() for f in [ex.submit(v) for v in viec]]
        finally:
            self.rao = {}


@pytest.fixture()
def san(admin, monkeypatch):
    return San(admin, monkeypatch)


NEXT, BACK, FAIL = {"to": "next"}, {"to": 0, "note": "Sai số lượng"}, {"to": "fail", "note": "Khách huỷ"}
KET = {"next": ("open", 2, "approve"), "back": ("open", 0, "back"), "fail": ("failed", 1, "fail")}


@pytest.mark.parametrize("x,y", [("next", "next"), ("next", "back"), ("next", "fail"), ("back", "fail")])
def test_hai_nguoi_cung_xu_ly_mot_phien_ban(san, x, y):
    """Duyệt/duyệt, duyệt/trả lại, chuyển/huỷ, trả lại/huỷ: đúng một thao tác được ghi, trạng thái và lịch sử khớp người thắng."""
    than = {"next": NEXT, "back": BACK, "fail": FAIL}
    for _ in range(LAN):
        tid = san.phieu(1)
        rev, truoc, tin, luu = _t(tid)["rev"], len(_logs(tid)), len(live._events), len(san.luu)
        ra = san.cung_luc([tid], lambda: san.goi("a", tid, "move", {**than[x], "rev": rev}), lambda: san.goi("b", tid, "move", {**than[y], "rev": rev}))
        assert sorted(r.status_code for r in ra) == [200, 409]
        thang = 0 if ra[0].status_code == 200 else 1
        assert "người khác cập nhật" in ra[1 - thang].json()["detail"]
        t, moi = _t(tid), _logs(tid)[truoc:]
        assert t["rev"] == rev + 1
        assert (t["status"], t["step"], [m["action"] for m in moi]) == (*KET[(x, y)[thang]][:2], [KET[(x, y)[thang]][2]])
        assert moi[0]["who"] == ("a", "b")[thang]
        assert len(live._events) == tin + 1 and len(san.luu) == luu + 1      # người thua không báo ai, không gọi sao lưu


def test_hai_nguoi_cung_chuyen_buoc_thuong(san):
    """Chuyển/chuyển ở bước làm: không nhảy hai bước, không có hai dòng lịch sử."""
    for _ in range(LAN):
        tid = san.phieu()
        ra = san.cung_luc([tid], *[lambda u=u: san.goi(u, tid, "move", {**NEXT, "rev": 0}) for u in "ab"])
        assert sorted(r.status_code for r in ra) == [200, 409]
        assert (_t(tid)["step"], _t(tid)["rev"], [m["action"] for m in _logs(tid)]) == (1, 1, ["create", "next"])


@pytest.mark.parametrize("act,body", [("assign", {"assignee": "b"}), ("edit", {"title": "Tên mới"}), ("due", {"due": "2030-01-02T10:00", "note": "Khách hẹn"})])
def test_chuyen_buoc_cung_luc_voi_thao_tac_khac(san, act, body):
    """Giao việc / sửa thông tin / sửa hạn cùng lúc với chuyển bước: không kéo phiếu về bước cũ, không ghi đè dữ liệu."""
    for _ in range(LAN):
        tid = san.phieu()
        ra = san.cung_luc([tid], lambda: san.goi("a", tid, "move", {**NEXT, "rev": 0}), lambda: san.goi("b", tid, act, {**body, "rev": 0}))
        assert sorted(r.status_code for r in ra) == [200, 409]
        t = _t(tid)
        assert t["rev"] == 1 and t["step"] == (1 if ra[0].status_code == 200 else 0) and len(_logs(tid)) == 2


def test_hai_nguoi_cung_mo_lai_phieu(san):
    tid = san.phieu()
    assert san.goi("a", tid, "move", {**FAIL, "rev": 0}).status_code == 200
    ra = san.cung_luc([tid], *[lambda u=u: san.goi(u, tid, "reopen", {"rev": 1}) for u in "ab"])
    assert sorted(r.status_code for r in ra) == [200, 409] and [m["action"] for m in _logs(tid)] == ["create", "fail", "reopen"]


def test_hai_phieu_khac_nhau_khong_anh_huong_nhau(san):
    for _ in range(LAN):
        p, q = san.phieu(1), san.phieu(1)
        rao = threading.Barrier(2)

        def lam(u, tid):
            rao.wait(timeout=20)
            return san.goi(u, tid, "move", {**NEXT, "rev": 1})
        ra = san.cung_luc([], lambda: lam("a", p), lambda: lam("b", q))
        assert [r.status_code for r in ra] == [200, 200] and _t(p)["step"] == _t(q)["step"] == 2


def test_ban_cu_va_thieu_phien_ban(san):
    """Bản cũ: 409. Yêu cầu từ trình duyệt thiếu hoặc sai số phiên bản: 400. Không trường hợp nào ghi gì."""
    tid = san.phieu(1)
    truoc = (_t(tid), _logs(tid))
    than = {"move": NEXT, "assign": {"assignee": "b"}, "edit": {"title": "Tên khác"}, "due": {"due": "", "note": "x"}}
    for act, b in than.items():
        assert san.goi("b", tid, act, {**b, "rev": 0}).status_code == 409, act
        for sai in ({}, {"rev": None}, {"rev": "abc"}, {"rev": [1]}, {"rev": True}, {"rev": 1.5}):
            assert san.goi("b", tid, act, {**b, **sai}).status_code == 400, (act, sai)
    assert san.goi("b", tid, "alert", {"note": "x"}).status_code == san.goi("b", tid, "reopen", {}).status_code == 400
    assert (_t(tid), _logs(tid)) == truoc
    assert san.goi("b", tid, "move", {**NEXT, "rev": "1"}).status_code == 200        # số dạng chữ vẫn nhận như trước


def test_hang_loat_cung_luc_voi_hang_loat(san):
    """Hai người chọn cùng ba phiếu: mỗi phiếu đúng một người ghi được, tổng số thành công bằng số phiếu."""
    for act, them in (("next", {}), ("assign", {"assignee": "b"})):
        tids = [san.phieu(1) for _ in range(3)]
        body = {"action": act, "ids": tids, "revs": {str(i): 1 for i in tids}, **them}
        ra = [r.json() for r in san.cung_luc(tids, *[lambda u=u: san.ai[u].post("/api/wf/bulk", json=body) for u in "ab"])]
        assert ra[0]["ok"] + ra[1]["ok"] == 3 and len(ra[0]["errors"]) + len(ra[1]["errors"]) == 3
        assert all("người khác cập nhật" in e["error"] for r in ra for e in r["errors"])
        for tid in tids:
            assert (_t(tid)["rev"], _t(tid)["step"], len(_logs(tid))) == (2, 2 if act == "next" else 1, 3)


def test_hang_loat_ban_cu_khong_chuyen_nham_buoc(san):
    """Danh sách mở từ trước: phiếu đã bị người khác chuyển thì báo lỗi riêng, phiếu còn đúng phiên bản vẫn chạy."""
    cu, moi, thieu = san.phieu(), san.phieu(), san.phieu()
    assert san.goi("b", cu, "move", {**NEXT, "rev": 0}).status_code == 200
    r = san.ai["a"].post("/api/wf/bulk", json={"action": "next", "ids": [cu, moi, thieu], "revs": {str(cu): 0, str(moi): 0}}).json()
    assert r["ok"] == 1 and [e["id"] for e in r["errors"]] == [cu, thieu]
    assert [_t(i)["step"] for i in (cu, moi, thieu)] == [1, 1, 0]


def test_giao_dien_giu_phien_ban_luc_chon_va_bao_xung_dot():
    """Chọn nhiều phiếu: gửi phiên bản lúc bấm chọn, không lấy số mới sau khi bảng tự làm mới. Xung đột luôn báo "chưa được lưu"."""
    from pathlib import Path
    h = Path(main.__file__).with_name("static").joinpath("index.html").read_text(encoding="utf-8")
    assert "sel:new Map()" in h and "revs:Object.fromEntries(W.sel)" in h and "W.sel.add(" not in h
    assert "msg:k.msg==='clash'?'clash':''" in h and "người khác cập nhật" in workflow.CLASH


def test_thao_tac_thua_bo_ca_phan_da_ghi(san, monkeypatch):
    """Lỗi ở phần việc kèm theo (sau khi phiếu và lịch sử đã ghi trong giao dịch): bỏ hết, không báo ai, không sao lưu."""
    tid = san.phieu(1)
    truoc, tin, luu = (_t(tid), _logs(tid)), len(live._events), len(san.luu)

    def hong(con, tpl=None):
        assert con.execute("SELECT rev FROM wf_tickets WHERE id=?", (tid,)).fetchone()[0] == 2     # đã ghi, chưa chốt
        raise HTTPException(409, workflow.CLASH)
    monkeypatch.setattr(workflow, "_sync_holds", hong)
    assert san.goi("a", tid, "move", {**NEXT, "rev": 1}).status_code == 409
    assert (_t(tid), _logs(tid)) == truoc and len(live._events) == tin and len(san.luu) == luu


def test_ghi_co_dieu_kien_tai_co_so_du_lieu(san):
    """Hai kết nối độc lập cùng cầm phiên bản 1, gọi thẳng _save: lần ghi thứ hai bị cơ sở dữ liệu từ chối."""
    tid = san.phieu(1)
    p, q = workflow._ticket(tid), workflow._ticket(tid)
    p["title"], q["title"] = "Người thứ nhất", "Người thứ hai"
    with db.cursor() as con:
        workflow._save(con, p)
        workflow._save(con, p)                       # cùng một giao dịch ghi tiếp được, mỗi lần tăng đúng một
    assert p["rev"] == _t(tid)["rev"] == 3
    with pytest.raises(HTTPException) as e, db.cursor() as con:
        workflow._log(con, tid, "b", "comment", 1, 1, "phải mất theo")
        workflow._save(con, q)
    assert e.value.status_code == 409 and _t(tid)["title"] == "Người thứ nhất" and all(x["note"] != "phải mất theo" for x in _logs(tid))


def test_go_anh_bat_buoc_dung_luc_chuyen_buoc(san):
    """Ảnh bị gỡ sau khi máy chủ đã đếm đủ nhưng trước khi ghi: không cho phiếu qua bước mà thiếu ảnh."""
    tid = san.phieu(2)
    fid, dem = san.anh(tid), workflow._file_counts
    lan = []

    def dem_roi_go(i=None):
        kq = dem(i)
        if i == tid and not lan:
            lan.append(1)
            assert san.ai["b"].post(f"/api/wf/tickets/{tid}/files/{fid}/remove", json={}).status_code == 200
        return kq
    workflow._file_counts = dem_roi_go
    try:
        r = san.goi("a", tid, "move", {**NEXT, "rev": 2})
    finally:
        workflow._file_counts = dem
    assert r.status_code == 409 and _t(tid)["step"] == 2 and _logs(tid)[-1]["action"] == "file_del"


def test_tai_anh_dung_luc_phieu_vua_chuyen(san, monkeypatch):
    """Ảnh tải xong khi phiếu đã sang bước khác: báo lỗi, không gắn nhầm vào bước cũ."""
    from app import files
    tid, goc = san.phieu(), files.save_b64

    def luu(b, ai):
        assert san.goi("b", tid, "move", {**NEXT, "rev": 0}).status_code == 200
        return goc(b, ai)
    monkeypatch.setattr(files, "save_b64", luu)
    r = san.ai["a"].post(f"/api/wf/tickets/{tid}/files", json={"mime": "image/jpeg", "data": JPG, "name": "anh.jpg"})
    assert r.status_code == 409 and db.rows("SELECT * FROM wf_files WHERE ticket_id=?", (tid,)) == []


def _don(oid, ma):
    with db.cursor() as con:
        con.execute("""INSERT INTO orders(id,code,purchase_date,sold_by_name,customer_id,customer_name,total,status,status_value)
                       VALUES(?,?,'2026-12-11T08:30:00','Sale A',7,'Khách giả',100000,1,'Phiếu tạm')""", (oid, ma))


def test_xin_huy_don_dung_luc_chuyen_phieu_xu_ly_don(san, admin):
    """Phiếu Huỷ đơn tạo xen giữa làm phiếu Xử lý đơn tạm dừng: thao tác chuyển bước đang dở phải thua, phiếu vẫn tạm dừng."""
    _don(1, "DH001")
    with db.cursor() as con:
        con.execute("""INSERT INTO invoices(id,code,purchase_date,sold_by_name,customer_id,customer_name,order_code,total,status,status_value)
                       VALUES(10,'HD001','2026-12-11T09:00:00','Sale A',7,'Khách giả','DH001',100000,1,'Hoàn thành')""")
    xid = admin.post("/api/wf/tickets", json={"tpl": "xld", "doc_code": "DH001"}).json()["id"]
    ma = {}

    def huy():
        ma["r"] = login(TestClient(app), "admin", "admin-test").post(
            "/api/wf/tickets", json={"tpl": "huydon", "doc_code": "HD001", "fields": {"items": "1 x Kem", "reason": "Đổi ý"}})
    san.xen = huy
    r = admin.post(f"/api/wf/tickets/{xid}/move", json={**NEXT, "checked": True, "rev": _t(xid)["rev"]})
    assert ma["r"].status_code == 200 and r.status_code == 409
    t = workflow._ticket(xid)
    assert (t["step"], t["_data"]["hold"]) == (0, ma["r"].json()["code"]) and [x["action"] for x in _logs(xid)] == ["create", "hold"]


def test_dong_bo_kiotviet_chay_trung_va_xen_nguoi_dung(san, admin):
    """Hai lượt đồng bộ cùng lúc không sinh phiếu trùng; người dùng chuyển bước lúc đồng bộ thì không mất thao tác nào."""
    assert admin.post("/api/wf/templates/xld", json={"cfg": {"auto": True, "from": "2026-12-01", "source": "all", "auto_step1": False}}).status_code == 200
    with db.cursor() as con:
        for i in range(8):
            con.execute("""INSERT INTO invoices(id,code,purchase_date,sold_by_name,customer_id,customer_name,total,status,status_value)
                           VALUES(?,?,'2026-12-11T09:00:00','Sale A',7,'Khách giả',100000,1,'Hoàn thành')""", (i + 1, f"HD{i:03d}"))
    rao = threading.Barrier(2)

    def dong_bo():
        rao.wait(timeout=20)
        return workflow.ingest()["created"]
    ra = san.cung_luc([], dong_bo, dong_bo)
    assert sum(ra) == 8 and db.one("SELECT COUNT(*) n, COUNT(DISTINCT invoice_code) m, COUNT(DISTINCT code) c FROM wf_tickets WHERE tpl='xld'") == {"n": 8, "m": 8, "c": 8}


def test_tao_hai_phieu_cung_chung_tu(san, admin, monkeypatch):
    """Hai người cùng tạo phiếu Hoàn hàng cho một hoá đơn: chỉ một phiếu; phiếu tạo ra đã đứng đúng bước 2 trong cùng một lần ghi."""
    with db.cursor() as con:
        con.execute("""INSERT INTO invoices(id,code,purchase_date,sold_by_name,customer_id,customer_name,total,status,status_value)
                       VALUES(10,'HD001','2026-12-11T09:00:00','Sale A',7,'Khách giả',100000,1,'Hoàn thành')""")
    rao, goc = threading.Barrier(2), workflow._field_vals

    def cho(*a, **k):
        rao.wait(timeout=20)                         # cả hai đã qua lần kiểm trùng đầu tiên
        return goc(*a, **k)
    monkeypatch.setattr(workflow, "_field_vals", cho)
    body = {"tpl": "hoankho", "doc_code": "HD001", "fields": {"items": "1 x Kem", "reason": "Lỗi"}}
    ra = san.cung_luc([], *[lambda c=c: c.post("/api/wf/tickets", json=body) for c in [login(TestClient(app), "admin", "admin-test") for _ in "ab"]])
    assert sorted(r.status_code for r in ra) == [200, 400]
    t, = db.rows("SELECT * FROM wf_tickets WHERE tpl='hoankho'")
    assert t["step"] == 1 and json.loads(t["data"])["who"]["0"] == t["created_by"] and len(_logs(t["id"])) == 2


def test_co_so_du_lieu_ban_thi_bao_ro(san, monkeypatch):
    """Khoá ghi bị giữ quá lâu: trả 503 dễ hiểu, không ghi dở."""
    tid, goc = san.phieu(1), db.connect

    def nhanh():
        con = goc()
        con.execute("PRAGMA busy_timeout=50")
        return con
    giu = goc()
    giu.execute("BEGIN IMMEDIATE")
    monkeypatch.setattr(db, "connect", nhanh)
    try:
        r = san.goi("a", tid, "move", {**NEXT, "rev": 1})
    finally:
        giu.rollback()
        giu.close()
    assert r.status_code == 503 and _t(tid)["step"] == 1 and len(_logs(tid)) == 2
