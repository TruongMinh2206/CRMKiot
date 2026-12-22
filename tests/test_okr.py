"""OKR theo đặc tả LB-OKR-Master-Prompt: công thức (ví dụ bắt buộc mục 6), quyền phía máy chủ, vòng đời duyệt,
check-in nối tiếp, phiên bản đề xuất, khóa kỳ, chống trùng / ghi đè, xuất CSV đúng quyền. Tên người là tên giả."""
from datetime import date, timedelta

import pytest
from decimal import Decimal

from app import db, okr, work
from app import okr_score as S
from conftest import TODAY, add_user, login

T = TODAY.date()              # "hôm nay" cố định của bộ kiểm tra (work.now)


@pytest.fixture(autouse=True)
def _okr_mo(monkeypatch):
    monkeypatch.setattr(okr, "ADMIN_ONLY", False)        # các bài dưới kiểm tra luồng đầy đủ khi OKR mở cho mọi người


def test_dang_an_chi_quan_tri_xem(client, monkeypatch):
    from datetime import datetime
    monkeypatch.setattr(okr, "ADMIN_ONLY", True)
    add_user("nv.x", role="sale", dept="SALE")
    assert login(client, "nv.x").get("/api/okr").status_code == 403
    assert client.get("/api/okr/weekly/me").status_code == 403
    assert login(client, "admin", "admin-test").get("/api/okr").status_code == 200
    assert okr.remind(datetime(2026, 12, 11, 14, 30)) == 0


def test_cong_thuc_bat_buoc():
    assert round(float(S.raw_progress(0, 30, 22)), 2) == 73.33
    assert round(float(S.raw_progress(12, 6, 8)), 2) == 66.67           # chỉ tiêu giảm
    assert float(S.raw_progress(0, 10, 12)) == 120 and float(S.clamp(S.raw_progress(0, 10, 12))) == 100
    assert float(S.raw_progress(50, 60, 55)) == 50                       # điểm % khác % tăng trưởng
    assert S.raw_progress(5, 5, 7) is None                                # T = B bị chặn
    sc, cov, full = S.weighted([(Decimal(80), 60), (Decimal(50), 40)])
    assert float(sc) == 68 and full
    sc, cov, full = S.weighted([(Decimal(80), 60), (None, 40)])          # thiếu số → điểm tạm tính + độ phủ
    assert float(sc) == 80 and float(cov) == 60 and not full
    assert S.health(Decimal(57), Decimal(67))[0] == "on_track"
    assert S.health(Decimal(47), Decimal(67))[0] == "attention"
    assert S.health(Decimal(46), Decimal(67))[0] == "risk"
    assert S.health(Decimal(100), Decimal(67))[0] == "done"
    assert S.health(None, Decimal(67))[0] == "missing"
    assert S.health(Decimal(90), Decimal(67), complete=False)[0] == "missing"   # thiếu dữ liệu không tô xanh
    assert S.health(Decimal(10), None)[0] == "not_started"
    assert S.kr_score({"kind": "milestone"}, [{"weight": 30, "verified_by": "a"}, {"weight": 70, "verified_by": None}])[1] == 30
    assert S.kr_score({"kind": "binary", "binary_done": 1})[1] == 100


def _people():
    add_user("sep.a", role="bgd", dept="BGD", display_name="Sếp A")
    add_user("sep.b", role="bgd", dept="BGD", display_name="Sếp B")
    add_user("tp.kd", role="head", dept="SALE", display_name="TP Kinh doanh")
    add_user("nv.kd", role="sale", dept="SALE", sale_name="Sale 1", display_name="NV Kinh doanh")
    add_user("nv.kho", role="kho", dept="KHO", display_name="NV Kho")
    add_user("tp.kho", role="head", dept="KHO", display_name="TP Kho")
    add_user("hc.a", role="hcns", dept="HCNS", display_name="HCNS A")
    work._people_cache[1] = None


def test_vong_doi_va_quyen(client):
    _people()
    L = lambda u: login(client, u)                                       # noqa: E731 — client dùng chung: đăng nhập lại khi đổi người
    assert L("nv.kd").post("/api/okr/cycle", json={"name": "x", "start": str(T), "end": str(T)}).status_code == 403
    cid = L("hc.a").post("/api/okr/cycle", json={"name": "Quý thử", "start": str(T - timedelta(days=30)), "end": str(T + timedelta(days=60))}).json()["id"]

    assert L("tp.kd").post("/api/okr/obj", json={"cycle_id": cid, "level": "company", "title": "x"}).status_code == 403
    c1 = L("sep.a").post("/api/okr/obj", json={"cycle_id": cid, "level": "company", "title": "Tăng trưởng bền vững từ đại lý"}).json()["id"]
    L("sep.a").post("/api/okr/kr", json={"obj_id": c1, "title": "Doanh thu", "start": 0, "target": 30, "weight": 60})
    assert L("sep.a").post(f"/api/okr/obj/{c1}/action", json={"action": "submit"}).status_code == 400     # thiếu trọng số KR còn lại
    L("sep.a").post("/api/okr/kr", json={"obj_id": c1, "title": "Tỷ lệ mua lại", "start": 50, "target": 70, "weight": 40})
    assert L("sep.a").post(f"/api/okr/obj/{c1}/action", json={"action": "submit"}).json()["status"] == "pending"
    assert L("sep.a").post(f"/api/okr/obj/{c1}/action", json={"action": "submit"}).status_code == 409     # gửi trùng
    assert L("sep.a").post(f"/api/okr/obj/{c1}/action", json={"action": "approve"}).status_code == 403    # cấm tự duyệt
    assert L("sep.b").post(f"/api/okr/obj/{c1}/action", json={"action": "approve"}).json()["status"] == "active"

    assert L("tp.kd").post("/api/okr/obj", json={"cycle_id": cid, "level": "dept", "dept": "KHO", "title": "x"}).status_code == 403
    d1 = L("tp.kd").post("/api/okr/obj", json={"cycle_id": cid, "level": "dept", "dept": "SALE", "title": "Khôi phục đại lý ngừng nhập",
                                                  "parent_id": c1}).json()["id"]
    L("tp.kd").post("/api/okr/kr", json={"obj_id": d1, "title": "Đại lý quay lại", "start": 0, "target": 60})
    L("tp.kd").post(f"/api/okr/obj/{d1}/action", json={"action": "submit"})
    assert L("tp.kho").post(f"/api/okr/obj/{d1}/action", json={"action": "approve"}).status_code in (403, 404)
    assert L("sep.a").post(f"/api/okr/obj/{d1}/action", json={"action": "return"}).status_code == 400
    assert L("sep.a").post(f"/api/okr/obj/{d1}/action", json={"action": "return", "note": "Thiếu KR doanh thu"}).json()["status"] == "draft"
    L("tp.kd").post(f"/api/okr/obj/{d1}/action", json={"action": "submit"})
    assert L("sep.a").post(f"/api/okr/obj/{d1}/action", json={"action": "approve"}).json()["status"] == "active"

    p1 = L("nv.kd").post("/api/okr/obj", json={"cycle_id": cid, "level": "person", "dept": "SALE", "title": "Tái kích hoạt đại lý Hà Nội",
                                                 "parent_id": d1}).json()["id"]
    kp = L("nv.kd").post("/api/okr/kr", json={"obj_id": p1, "title": "Đại lý quay lại", "start": 0, "target": 15, "unit": "đại lý"}).json()["id"]
    L("nv.kd").post(f"/api/okr/obj/{p1}/action", json={"action": "submit"})
    assert L("nv.kho").get(f"/api/okr/obj/{p1}").status_code == 404                                       # truy cập khác phòng bằng ID
    assert p1 not in [o["id"] for o in L("nv.kho").get(f"/api/okr?cycle={cid}").json()["objectives"]]
    assert L("tp.kho").post(f"/api/okr/obj/{p1}/action", json={"action": "approve"}).status_code in (403, 404)
    assert L("tp.kd").post(f"/api/okr/obj/{p1}/action", json={"action": "approve"}).json()["status"] == "active"

    c = L("nv.kd")
    assert c.post(f"/api/okr/kr/{kp}/checkin", json={"value": 9, "confidence": 7, "result": "Thêm 4 đại lý", "nonce": "n1"}).status_code == 200
    assert c.post(f"/api/okr/kr/{kp}/checkin", json={"value": 9, "confidence": 7, "nonce": "n1"}).json().get("duplicate")
    assert c.post(f"/api/okr/kr/{kp}/checkin", json={"value": 8, "confidence": 6}).status_code == 400          # số giảm cần lý do
    assert c.post(f"/api/okr/kr/{kp}/checkin", json={"value": 9, "confidence": 4, "reason": "3 đại lý chờ lịch hàng", "obstacle": "Chờ lịch hàng",
                                                     "support_user": "tp.kd", "support_due": str(T + timedelta(days=3))}).status_code == 200
    sid = db.one("SELECT id FROM okr_support WHERE kr_id=?", (kp,))["id"]
    assert L("nv.kho").post(f"/api/okr/support/{sid}", json={"response": "x"}).status_code == 403
    assert L("tp.kd").post(f"/api/okr/support/{sid}", json={"response": "Đã nhờ Thu mua xác nhận lịch", "resolve": True}).status_code == 200
    assert L("nv.kho").post(f"/api/okr/kr/{kp}/checkin", json={"value": 10, "confidence": 8}).status_code in (403, 404)

    d = L("tp.kd").get(f"/api/okr?cycle={cid}").json()
    P = next(o for o in d["objectives"] if o["id"] == p1)
    assert P["krs"][0]["current"] == 9 and P["score"] == 60.0 and P["krs"][0]["low_conf"]
    det = L("nv.kd").get(f"/api/okr/obj/{p1}").json()
    assert len(det["checkins"]) == 2 and det["support"][0]["status"] == "resolved"

    v = det["objective"]["krs"][0]["version"]                           # sửa đích sau duyệt → đề xuất, giữ bản cũ
    L("nv.kd").post("/api/okr/kr", json={"id": kp, "title": "Đại lý quay lại", "start": 0, "target": 20, "unit": "đại lý", "version": v,
                                          "reason": "Thêm khu vực"})
    assert db.one("SELECT target FROM okr_krs WHERE id=?", (kp,))["target"] == 15
    rid = db.one("SELECT id FROM okr_revisions WHERE kr_id=? AND status='pending'", (kp,))["id"]
    assert L("nv.kd").post(f"/api/okr/revision/{rid}/decide", json={"approve": True}).status_code == 403
    assert L("tp.kd").post(f"/api/okr/revision/{rid}/decide", json={"approve": True}).status_code == 200
    assert db.one("SELECT target FROM okr_krs WHERE id=?", (kp,))["target"] == 20
    assert L("tp.kd").post("/api/okr/kr", json={"id": kp, "title": "Đổi tên", "start": 0, "target": 20, "version": v}).status_code == 409

    assert L("sep.a").post("/api/okr/obj", json={"id": d1, "cycle_id": cid, "level": "dept", "dept": "SALE", "title": "Khôi phục đại lý ngừng nhập",
                                                  "parent_id": p1}).status_code == 400              # liên kết vòng

    L("nv.kd").post("/api/okr/obj", json={"cycle_id": cid, "level": "person", "dept": "SALE", "title": "=HYPERLINK(\"x\")"})
    csv_kd = L("nv.kd").get(f"/api/okr/export.csv?cycle={cid}").content.decode("utf-8-sig")
    assert "'=HYPERLINK" in csv_kd and "Tái kích hoạt" in csv_kd
    assert "Tái kích hoạt" not in L("nv.kho").get(f"/api/okr/export.csv?cycle={cid}").content.decode("utf-8-sig")

    assert L("tp.kd").post(f"/api/okr/cycle/{cid}/status", json={"action": "lock"}).status_code == 403
    assert L("sep.a").post(f"/api/okr/cycle/{cid}/status", json={"action": "review"}).status_code == 200
    assert L("nv.kd").post(f"/api/okr/obj/{p1}/review", json={"result": "Đạt 9/15", "cause": "Thiếu hàng", "lesson": "Chốt lịch hàng sớm",
                                                              "decision": "carry"}).status_code == 200
    assert L("sep.a").post(f"/api/okr/cycle/{cid}/status", json={"action": "lock"}).status_code == 200
    assert db.one("SELECT COUNT(*) n FROM okr_snapshots WHERE cycle_id=?", (cid,))["n"] == 1
    assert L("nv.kd").post(f"/api/okr/kr/{kp}/checkin", json={"value": 12, "confidence": 8}).status_code == 409
    assert L("sep.a").post("/api/okr/obj", json={"id": c1, "title": "Sửa sau khóa"}).status_code == 409
    assert L("sep.a").post(f"/api/okr/cycle/{cid}/status", json={"action": "reopen", "reason": "x"}).status_code == 403
    adm = login(client, "admin", "admin-test")
    assert adm.post(f"/api/okr/cycle/{cid}/status", json={"action": "reopen"}).status_code == 400
    assert adm.post(f"/api/okr/cycle/{cid}/status", json={"action": "reopen", "reason": "Kế toán chốt lại số"}).status_code == 200
    assert db.one("SELECT COUNT(*) n FROM okr_audit WHERE entity='cycle' AND action='reopen'")["n"] == 1


def test_diem_cong_ty_chi_tinh_muc_tieu_da_duyet_va_an_so_doanh_thu(client):
    _people()
    with db.cursor() as con:
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,sold_by_name) VALUES(1,'HD1',1,?,1,600,'Sale 1')", (str(T) + " 10:00:00",))
    L = lambda u: login(client, u)                                       # noqa: E731
    cid = L("sep.a").post("/api/okr/cycle", json={"name": "Q", "start": str(T - timedelta(days=10)), "end": str(T + timedelta(days=10))}).json()["id"]
    a = L("sep.a").post("/api/okr/obj", json={"cycle_id": cid, "level": "company", "title": "Doanh thu", "visibility": "company"}).json()["id"]
    L("sep.a").post("/api/okr/kr", json={"obj_id": a, "title": "Doanh thu 1.000", "start": 0, "target": 1000, "metric": "revenue", "weight": 100})
    L("sep.a").post(f"/api/okr/obj/{a}/action", json={"action": "submit"})
    L("sep.b").post(f"/api/okr/obj/{a}/action", json={"action": "approve"})
    L("sep.a").post("/api/okr/obj", json={"cycle_id": cid, "level": "company", "title": "Nháp chưa duyệt"})
    d = L("sep.a").get(f"/api/okr?cycle={cid}").json()
    assert d["summary"]["company_score"] == 60.0 and d["summary"]["company_n"] == 1
    h = L("hc.a").get(f"/api/okr?cycle={cid}").json()                  # HCNS không xem doanh số: thấy %, không thấy số
    kr = h["objectives"][0]["krs"][0]
    assert kr["hidden"] and kr["current"] is None and kr["score"] == 60.0
    assert "Nháp chưa duyệt" not in [o["title"] for o in h["objectives"]]


def _active_person_kr(client, L):
    cid = L("sep.a").post("/api/okr/cycle", json={"name": "Q", "start": "2026-10-01", "end": "2026-12-31"}).json()["id"]
    o = L("nv.kd").post("/api/okr/obj", json={"cycle_id": cid, "level": "person", "dept": "SALE", "title": "Tái kích hoạt đại lý"}).json()["id"]
    k = L("nv.kd").post("/api/okr/kr", json={"obj_id": o, "title": "Đại lý quay lại", "start": 0, "target": 15}).json()["id"]
    L("nv.kd").post(f"/api/okr/obj/{o}/action", json={"action": "submit"})
    assert L("tp.kd").post(f"/api/okr/obj/{o}/action", json={"action": "approve"}).json()["status"] == "active"
    return cid, o, k


def test_nhac_checkin_tuan_chieu_thu_sau_va_review_thu_hai(client):
    from datetime import datetime
    _people()
    L = lambda u: login(client, u)                                       # noqa: E731
    cid, o, k = _active_person_kr(client, L)
    assert okr.remind(datetime(2026, 12, 10, 15, 0)) == 0                # thứ Năm: không nhắc
    assert okr.remind(datetime(2026, 12, 11, 13, 0)) == 0                # thứ Sáu trước 14h
    assert okr.remind(datetime(2026, 12, 11, 14, 5)) == 1                # thứ Sáu 14h: nhắc nhân viên làm nháp
    assert okr.remind(datetime(2026, 12, 11, 14, 30)) == 0               # mỗi mốc một lần
    L("nv.kd").post("/api/okr/weekly/save", json={"cycle_id": cid, "week": "2026-12-11", "done_text": "Gọi 12 đại lý", "submit": True,
                                                 "items": [{"kr_id": k, "value": 9, "confidence": 60}]})
    assert okr.remind(datetime(2026, 12, 11, 18, 5)) == 0                # đã gửi → không nhắc hạn
    assert okr.remind(datetime(2026, 12, 14, 9, 5)) == 1                 # thứ Hai 9h: nhắc trưởng phòng review 1-1
    assert okr.remind(datetime(2026, 12, 14, 9, 30)) == 0


def test_checkin_tuan_va_review_1_1(client):
    _people()
    L = lambda u: login(client, u)                                       # noqa: E731
    cid, o, k = _active_person_kr(client, L)
    me = L("nv.kd").get(f"/api/okr/weekly/me?cycle={cid}&week=2026-12-11").json()
    assert me["week"] == "2026-12-07" and me["rec"]["status"] == "none" and [x["id"] for x in me["krs"]] == [k]
    save = lambda **kw: L("nv.kd").post("/api/okr/weekly/save", json=dict(cycle_id=cid, week="2026-12-11", **kw))   # noqa: E731
    r = save(done_text="", items=[{"kr_id": k, "value": 9, "confidence": 60}])
    assert r.json()["status"] == "draft"                                 # nháp: lưu được khi chưa đủ
    assert save(done_text="", submit=True, items=[{"kr_id": k, "value": 9, "confidence": 60}]).status_code == 400   # thiếu việc đã làm
    assert save(done_text="Gọi 12 đại lý", submit=True, items=[{"kr_id": k, "value": 9, "confidence": 30}]).status_code == 400  # tự tin thấp, không lý do
    assert save(done_text="Gọi 12 đại lý", obstacle="3 đại lý chờ lịch hàng", submit=True,
                items=[{"kr_id": k, "value": 9, "confidence": 30}, {"kr_id": 99999, "value": 1}]).json()["status"] == "submitted"
    assert db.one("SELECT current FROM okr_krs WHERE id=?", (k,))["current"] == 0          # chưa chốt 1-1 → chưa thành số chính thức

    # quyền xem / review
    assert L("nv.kho").get(f"/api/okr/weekly/person?cycle={cid}&username=nv.kd&week=2026-12-11").status_code == 404
    assert L("nv.kd").get(f"/api/okr/weekly/team?cycle={cid}").status_code == 403
    t = L("tp.kd").get(f"/api/okr/weekly/team?cycle={cid}&week=2026-12-11").json()
    assert [(x["username"], x["status"]) for x in t["rows"]] == [("nv.kd", "submitted")]
    assert L("tp.kho").get(f"/api/okr/weekly/team?cycle={cid}&week=2026-12-11").json()["rows"] == []      # trưởng phòng khác không thấy
    body = dict(cycle_id=cid, week="2026-12-11", username="nv.kd", items=[{"kr_id": k, "value": 10, "confidence": 50}],
                mgr_items=[{"kr_id": k, "confidence": 40, "note": "Cần chốt lịch hàng sớm"}], mgr_note="Bám sát 3 đại lý lớn",
                actions="Thu mua báo lịch hàng trước thứ Tư")
    assert L("tp.kho").post("/api/okr/weekly/review", json=dict(body, finalize=True)).status_code == 403
    assert L("nv.kd").post("/api/okr/weekly/review", json=dict(body, finalize=True)).status_code == 403    # không tự review
    assert L("tp.kd").post("/api/okr/weekly/review", json=dict(body, finalize=True)).status_code == 200
    ci = db.rows("SELECT * FROM okr_checkins WHERE kr_id=?", (k,))
    assert len(ci) == 1 and ci[0]["value"] == 10 and ci[0]["confidence"] == 5 and ci[0]["by"] == "nv.kd"
    assert db.one("SELECT current FROM okr_krs WHERE id=?", (k,))["current"] == 10
    assert L("tp.kd").post("/api/okr/weekly/review", json=dict(body, finalize=True)).status_code == 409    # chốt trùng
    assert save(done_text="sửa", items=[]).status_code == 409                                              # đã chốt: nhân viên không sửa
    rec = L("nv.kd").get(f"/api/okr/weekly/me?cycle={cid}&week=2026-12-11").json()["rec"]
    assert rec["status"] == "reviewed" and rec["mgr_items"][0]["confidence"] == 40 and rec["actions"]
    assert L("nv.kd").post("/api/okr/weekly/confirm", json={"id": rec["id"], "reply": "Đồng ý"}).status_code == 200
    nxt = L("tp.kd").get(f"/api/okr/weekly/person?cycle={cid}&username=nv.kd&week=2026-12-14").json()
    assert nxt["prev_actions"] == "Thu mua báo lịch hàng trước thứ Tư" and nxt["rec"]["status"] == "none"
    ov = L("nv.kd").get(f"/api/okr?cycle={cid}").json()["weekly"]
    assert ov["week"] == "2026-12-07" and ov["status"] == "confirmed"


def test_mau_nhan_ban_thanh_nhap(client):
    _people()
    L = lambda u: login(client, u)                                       # noqa: E731
    cid = L("sep.a").post("/api/okr/cycle", json={"name": "Q1/2027", "start": "2027-01-01", "end": "2027-03-31"}).json()["id"]
    assert len(L("nv.kd").get("/api/okr/templates").json()) >= 11
    assert L("nv.kd").post("/api/okr/templates/clone", json={"code": "C1", "cycle_id": cid}).status_code == 403
    oid = L("tp.kd").post("/api/okr/templates/clone", json={"code": "KD", "cycle_id": cid}).json()["id"]
    o = db.one("SELECT * FROM okr_objectives WHERE id=?", (oid,))
    assert (o["status"], o["dept"], o["owner"]) == ("draft", "SALE", "tp.kd")
    assert [k["metric"] for k in db.rows("SELECT metric FROM okr_krs WHERE obj_id=? ORDER BY position", (oid,))] == ["reactivated", "reactivated_revenue"]


def test_lich_su_theo_quyen_va_kr_chua_duyet_khong_tinh_suc_khoe(client):
    _people()
    L = lambda u: login(client, u)                                       # noqa: E731
    cid = L("sep.a").post("/api/okr/cycle", json={"name": "Quý thử", "start": str(T - timedelta(days=30)), "end": str(T + timedelta(days=60))}).json()["id"]
    p = L("nv.kd").post("/api/okr/obj", json={"cycle_id": cid, "level": "person", "dept": "SALE", "title": "Mục tiêu riêng"}).json()["id"]
    k = L("nv.kd").post("/api/okr/kr", json={"obj_id": p, "title": "Đại lý quay lại", "start": 0, "target": 15}).json()["id"]
    o = next(x for x in L("nv.kd").get(f"/api/okr?cycle={cid}").json()["objectives"] if x["id"] == p)
    assert o["krs"][0]["health"] == "not_started"                        # nháp: chưa tô rủi ro
    L("nv.kd").post(f"/api/okr/obj/{p}/action", json={"action": "submit"})
    L("tp.kd").post(f"/api/okr/obj/{p}/action", json={"action": "approve"})
    assert L("nv.kd").post(f"/api/okr/kr/{k}/checkin", json={"value": 9, "confidence": 6, "result": "Thêm 3 đại lý"}).status_code == 200
    h = L("nv.kd").get(f"/api/okr/history?cycle={cid}").json()["rows"]
    assert [r["kind"] for r in h][:1] == ["checkin"] and {"submit", "approve"} <= {r["kind"] for r in h}
    assert L("tp.kd").get(f"/api/okr/history?cycle={cid}").json()["rows"]          # trưởng phòng xem được
    assert L("nv.kho").get(f"/api/okr/history?cycle={cid}").json()["rows"] == []   # phòng khác: mục tiêu riêng không lộ
