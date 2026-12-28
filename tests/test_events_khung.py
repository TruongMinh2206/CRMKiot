"""Sự Kiện Lớn: bước của từng sự kiện, lưu ý theo bước và khung mẫu, kiểm qua API như trang đang gọi."""
import pytest

from app import backup, db, events

from conftest import add_user, login
from test_events_tabs import NODE, _node, dong, khoi

BUOC = ["Lên kế hoạch", "Chuẩn bị", "Tại sự kiện", "Sau sự kiện 72h", "Chăm sóc & lan toả", "Tổng kết"]


@pytest.fixture()
def sk(client):
    """dp: điều phối được sự kiện (Trưởng nhóm sale); nv: chỉ xem (Marketing)."""
    add_user("dp", "lead", "SALE")
    add_user("nv", "mkt", "MKT")
    client.eid = tao(client)
    return client


def tao(c, **b):
    r = login(c, "dp").post("/api/events", json={"name": "Hội khách", "date": "2027-03-01", **b})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def xem(c, eid=None):
    return c.get(f"/api/events/{eid or c.eid}").json()


def ten(d):
    return [s["name"] for s in d["event"]["steps"]]


def viec(d):
    """Mỗi việc đang ở bước tên gì."""
    n = ten(d)
    return {t["text"]: n[t["phase"]] for t in d["tasks"]}


def luu_buoc(c, steps, rev=None, eid=None):
    return c.post(f"/api/events/{eid or c.eid}/setup", json={"steps": steps, "rev": xem(c, eid)["event"]["rev"] if rev is None else rev})


# ---------------------------------------------------------------- bước của sự kiện

def test_su_kien_co_san_sau_buoc_kem_cach_lam(sk):
    d = xem(sk)
    assert ten(d) == BUOC and len(d["tasks"]) == 31
    assert all(s["sid"] and s["desc"] and s["guide"] for s in d["event"]["steps"])


def test_doi_thu_tu_them_buoc_thi_viec_di_theo_buoc(sk):
    sk.post("/api/events", json={"id": sk.eid, "phase": 1, "force": True})
    login(sk, "admin", "admin-test").post("/api/events", json={"id": sk.eid, "phase": 1, "force": True})
    d = xem(login(sk, "dp"))
    truoc, S = viec(d), d["event"]["steps"]
    assert ten(d)[d["event"]["phase"]] == "Chuẩn bị"
    r = luu_buoc(sk, [S[1], {"name": "  Chạy thử  ", "desc": "Tập dượt", "guide": "Đi hết một vòng"}, S[0], *S[2:]])
    assert r.status_code == 200, r.text
    d = xem(sk)
    assert ten(d) == ["Chuẩn bị", "Chạy thử", "Lên kế hoạch", *BUOC[2:]] and viec(d) == truoc
    assert ten(d)[d["event"]["phase"]] == "Chuẩn bị"                              # bước đang làm không bị nhảy
    assert len({s["sid"] for s in d["event"]["steps"]}) == 7


def test_xoa_buoc(sk):
    S = xem(sk)["event"]["steps"]
    r = luu_buoc(sk, S[:5])
    assert r.status_code == 400 and "Tổng kết" in r.json()["detail"] and ten(xem(sk)) == BUOC       # còn việc thì không xoá
    for t in xem(sk)["tasks"]:
        if t["phase"] == 5:
            sk.post(f"/api/events/{sk.eid}/task", json={"id": t["id"], "delete": True})
    assert luu_buoc(sk, S[:5]).status_code == 200 and ten(xem(sk)) == BUOC[:5]
    assert luu_buoc(sk, []).status_code == 400


@pytest.mark.parametrize("sai", [[{"name": " "}], [{"name": "x" * 81}], ["x"], "x", None, [{"name": "A", "sid": "a"}, {"name": "B", "sid": "a"}], [{"name": f"B{i}"} for i in range(21)]])
def test_buoc_khong_hop_le(sk, sai):
    assert luu_buoc(sk, sai).status_code == 400 and ten(xem(sk)) == BUOC


def test_quyen_va_hai_nguoi_cung_sua_buoc(sk):
    S = xem(sk)["event"]["steps"]
    assert luu_buoc(sk, [{**S[0], "name": "Khởi động"}, *S[1:]], 0).status_code == 200
    assert luu_buoc(sk, S, 0).status_code == 409 and ten(xem(sk))[0] == "Khởi động"
    login(sk, "nv")
    assert ten(xem(sk))[0] == "Khởi động" and luu_buoc(sk, S).status_code == 403


def test_chuyen_buoc_theo_so_buoc_cua_su_kien(sk):
    S = xem(sk)["event"]["steps"]
    luu_buoc(sk, [*S, {"name": "Hậu kiểm"}])
    login(sk, "admin", "admin-test").post("/api/events", json={"id": sk.eid, "phase": 6, "force": True})
    d = xem(sk)
    assert d["event"]["phase"] == 6 and "Hậu kiểm" in d["activity"][0]["content"]
    assert sk.post(f"/api/events/{sk.eid}/task", json={"text": "Kiểm kho", "dept": "KHO", "phase": 6}).status_code == 200
    assert sk.post(f"/api/events/{sk.eid}/task", json={"text": "Sai", "dept": "KHO", "phase": 7}).status_code == 400


def test_su_kien_tao_tu_ban_truoc_giu_nguyen(sk):
    """Sự kiện có từ trước khi bước là dữ liệu: không có cột bước, vẫn đủ bước và đang ở đúng bước."""
    with db.cursor() as con:
        con.execute("UPDATE events SET steps=NULL, phase=3 WHERE id=?", (sk.eid,))
    events.upgrade()
    d = xem(sk)
    assert ten(d) == BUOC and d["event"]["phase"] == 3 and len(d["tasks"]) == 31


def test_canh_bao_tre_dung_o_buoc_cuoi_cua_su_kien(sk):
    """Sự kiện đã sang bước cuối thì không báo trễ, dù có bao nhiêu bước."""
    S = xem(sk)["event"]["steps"]
    with db.cursor() as con:
        con.execute("UPDATE events SET date=date('now','-10 day') WHERE id=?", (sk.eid,))
    assert events.alerts()
    luu_buoc(sk, [*S, {"name": "Hậu kiểm"}])
    login(sk, "admin", "admin-test")
    for p, co in ((5, True), (6, False)):
        sk.post("/api/events", json={"id": sk.eid, "phase": p, "force": True})
        assert bool(events.alerts()) is co


# ---------------------------------------------------------------- lưu ý theo bước

def luu_y(c, text, eid=None, **b):
    r = c.post(f"/api/events/{eid or c.eid}/lesson", json={**({"text": text} if text else {}), **b})
    assert r.status_code == 200, r.text
    return r.json().get("id")


def cac_luu_y(d):
    """(câu, tên bước hoặc None, có gắn việc không, quan trọng không), theo thứ tự hiện."""
    n = {s["sid"]: s["name"] for s in d["event"]["steps"]}
    return [(x["body"], n.get(x["step"]), bool(x["task_id"]), bool(x["level"])) for x in d["solutions"]]


def test_luu_y_gan_viec_buoc_hoac_chung(sk):
    d = xem(sk)
    don = next(t for t in d["tasks"] if t["tid"] == "t15")
    luu_y(sk, "Chung")
    luu_y(sk, "In dư thẻ tên", step=d["event"]["steps"][1]["sid"])
    i = luu_y(sk, "Hai bàn đón", task_id=don["id"], level=1)
    assert cac_luu_y(xem(sk)) == [("Hai bàn đón", "Tại sự kiện", True, True), ("Chung", None, False, False), ("In dư thẻ tên", "Chuẩn bị", False, False)]
    luu_y(sk, "", id=i, level=0, step=d["event"]["steps"][0]["sid"])                  # đổi mức và chỗ, giữ nguyên câu
    assert ("Hai bàn đón", "Lên kế hoạch", False, False) in cac_luu_y(xem(sk))
    assert sk.post(f"/api/events/{sk.eid}/lesson", json={"text": "Sai", "step": "khongco"}).status_code == 400


def test_luu_y_di_theo_viec_va_theo_buoc(sk):
    d = xem(sk)
    S, t = d["event"]["steps"], d["tasks"][0]
    luu_y(sk, "Theo việc", task_id=t["id"])
    luu_y(sk, "Theo bước", step=S[1]["sid"])
    sk.post(f"/api/events/{sk.eid}/task", json={"id": t["id"], "phase": 3})
    luu_buoc(sk, [S[1], S[0], *S[2:]])
    assert {x[0]: x[1] for x in cac_luu_y(xem(sk))} == {"Theo việc": "Sau sự kiện 72h", "Theo bước": "Chuẩn bị"}


def test_mang_sang_su_kien_sau_dung_viec_khong_thi_dung_buoc(sk):
    d = xem(sk)
    luu_y(sk, "Có việc mẫu", task_id=next(t for t in d["tasks"] if t["tid"] == "t15")["id"], level=1)
    rieng = sk.post(f"/api/events/{sk.eid}/task", json={"text": "Việc chỉ có ở đây", "dept": "KHO", "phase": 3}).json()["id"]
    luu_y(sk, "Việc riêng", task_id=rieng)
    luu_y(sk, "Cả bước", step=d["event"]["steps"][1]["sid"])
    sau = tao(sk, carry=[x["id"] for x in sk.get("/api/events/carry").json()])
    assert cac_luu_y(xem(sk, sau)) == [("Có việc mẫu", "Tại sự kiện", True, True), ("Việc riêng", "Sau sự kiện 72h", False, False), ("Cả bước", "Chuẩn bị", False, False)]


# ---------------------------------------------------------------- khung mẫu

K = "/api/events/frames"


def khung(c, i=0):
    return c.get(f"{K}/{c.get(K).json()[i]['id']}").json()


def luu_khung(c, f, **b):
    return c.post(f"{K}/{f['id']}", json={**{k: f[k] for k in ("name", "rev", "fields", "steps")}, **b})


def test_co_san_bon_loai_su_kien(sk):
    L = sk.get(K).json()
    assert [x["name"] for x in L] == ["Hội chợ, gian hàng", "Hội thảo khách hàng", "Ra mắt sản phẩm", "Tri ân khách hàng"]
    assert all((x["steps"], x["tasks"]) == (6, 31) and x["fields"] for x in L) and "event_frames" in backup.TABLES
    events.upgrade()
    assert len(sk.get(K).json()) == 4


def test_chi_khung_hoi_cho_noi_den_booth(sk):
    chu = {x["name"]: [t["text"] for s in sk.get(f"{K}/{x['id']}").json()["steps"] for t in s["tasks"]] for x in sk.get(K).json()}
    assert {ten for ten, v in chu.items() if "booth" in " ".join(v)} == {"Hội chợ, gian hàng"}
    assert "Phân công nhân sự, lịch trực sự kiện, đồng phục" in chu["Tri ân khách hàng"]


def test_sua_khung_chi_anh_huong_su_kien_tao_sau(sk):
    f = khung(sk)
    b1 = f["steps"][0]
    b1["name"], b1["tasks"][1]["text"] = "Khởi động", "Chốt hashtag"
    b1["tasks"].append({"dept": "KHO", "text": "Thuê xe", "off": -9, "deps": ["t01"], "gate": True})
    b1["notes"] = [{"body": "Chốt địa điểm trước", "level": 1, "tid": "t01"}, {"body": "Dự phòng 10%"}]
    f["steps"][5]["tasks"] = []
    assert luu_khung(sk, f).status_code == 200
    f = khung(sk)
    del f["steps"][5]
    assert luu_khung(sk, f).status_code == 200                                    # hết việc rồi mới xoá được bước
    assert ten(xem(sk)) == BUOC and not xem(sk)["solutions"]                       # sự kiện đang chạy không đổi
    d = xem(sk, tao(sk))
    assert ten(d) == ["Khởi động", *BUOC[1:5]]
    v = {t["text"]: t for t in d["tasks"]}
    assert v["Thuê xe"]["deps"] == [v["Chốt mục tiêu: số data khách mới, doanh số, số bài đăng hashtag, ngân sách"]["id"]]
    assert v["Thuê xe"]["gate"] and v["Chốt hashtag"]["off"] == -25 and len(v) == 30
    assert cac_luu_y(d) == [("Chốt địa điểm trước", "Khởi động", True, True), ("Dự phòng 10%", "Khởi động", False, False)]
    assert not sk.get("/api/events/carry").json()                                 # lưu ý có sẵn trong khung không thành giải pháp phải chọn mang sang


def test_xoa_viec_trong_khung_khong_de_lai_dau_vet(sk):
    f = khung(sk)
    f["steps"][0]["notes"] = [{"body": "Nhắc", "tid": "t01"}]
    f["steps"][0]["tasks"] = [t for t in f["steps"][0]["tasks"] if t["tid"] != "t01"]
    assert luu_khung(sk, f).status_code == 200
    f = khung(sk)
    assert not [t for s in f["steps"] for t in s["tasks"] if "t01" in t["deps"]] and f["steps"][0]["notes"][0]["tid"] is None


def test_khung_bao_loi_ro(sk):
    f = khung(sk)
    f["steps"][0]["tasks"][0]["deps"] = ["t02"]                                    # t02 đang chờ t01
    assert "vòng tròn" in luu_khung(sk, f).json()["detail"]
    for sai in ({"dept": "KHO", "text": " "}, {"dept": "X", "text": "A"}, {"dept": "KHO", "text": "A", "off": 9999}):
        f = khung(sk)
        f["steps"][0]["tasks"].append(sai)
        assert luu_khung(sk, f).status_code == 400, sai
    assert luu_khung(sk, khung(sk), name="hội thảo khách hàng").status_code == 400  # trùng tên khung khác


def test_ban_sao_xoa_khung_va_hai_nguoi_cung_sua(sk):
    f = khung(sk)
    i = sk.post(K, json={"from": f["id"], "name": "Hội chợ nhỏ"}).json()["id"]
    assert sk.get(f"{K}/{i}").json()["steps"] == f["steps"]
    assert luu_khung(sk, f, name="Hội chợ").status_code == 200 and luu_khung(sk, f).status_code == 409
    ids = [x["id"] for x in sk.get(K).json()]
    login(sk, "nv")
    assert khung(sk)["name"] == "Hội chợ"
    assert {luu_khung(sk, khung(sk)).status_code, sk.post(K, json={"name": "A"}).status_code, sk.delete(f"{K}/{i}").status_code} == {403}
    login(sk, "dp")
    assert [sk.delete(f"{K}/{x}").status_code for x in ids] == [200] * 4 + [400]
    assert len(xem(sk)["tasks"]) == 31 and luu_khung(sk, {**f, "id": ids[0]}).status_code == 404


# ---------------------------------------------------------------- trường thông tin riêng

def ma(fields):
    return {f["name"]: f["fid"] for f in fields}


def test_tao_su_kien_theo_loai_va_dien_truong_cua_loai_do(sk):
    f = khung(sk, 1)
    m = ma(f["fields"])
    tt = {m["Số khách mời"]: "120", m["Đối tượng khách"]: "Khách cũ", m["Hạn chốt danh sách khách"]: "2027-02-20", m["Giờ đón khách"]: "08:30", m["Chủ đề"]: " ", "la": "x"}
    d = xem(sk, tao(sk, frame=f["id"], info=tt))["event"]
    assert [x["name"] for x in d["fields"]] == list(m)
    assert d["info"] == {m["Số khách mời"]: 120, m["Đối tượng khách"]: "Khách cũ", m["Hạn chốt danh sách khách"]: "2027-02-20", m["Giờ đón khách"]: "08:30"}


@pytest.mark.parametrize("o,gt", [("Số khách mời", None), ("Số khách mời", "nhiều"), ("Số khách mời", -1), ("Đối tượng khách", "Ai cũng được"), ("Giờ đón khách", "25:00"),
                                  ("Hạn chốt danh sách khách", "20/02"), ("Chủ đề", "x" * 301), ("Chủ đề", ["a"])])
def test_truong_thieu_hoac_sai_thi_bao_dung_o(sk, o, gt):
    f = khung(sk, 1)
    m = ma(f["fields"])
    r = login(sk, "dp").post("/api/events", json={"name": "Hội thảo", "frame": f["id"], "info": {m["Số khách mời"]: 10, m[o]: gt}})
    assert r.status_code == 400 and o in r.json()["detail"] and len(sk.get("/api/events").json()) == 1


def test_them_truong_cho_rieng_mot_su_kien(sk):
    F = xem(sk)["event"]["fields"]
    r = sk.post(f"/api/events/{sk.eid}/setup", json={"rev": 0, "fields": [*F[1:], {"name": "Màu chủ đạo", "type": "select", "options": ["Xanh", "Đỏ", "Xanh"]}]})
    assert r.status_code == 200, r.text
    d = xem(sk)["event"]
    moi = d["fields"][-1]
    assert moi["options"] == ["Xanh", "Đỏ"] and len(khung(sk)["fields"]) == len(F)
    sua = {k: d[k] for k in ("id", "name", "date", "rev")}
    assert sk.post("/api/events", json={**sua, "info": {moi["fid"]: "Đỏ"}}).status_code == 200
    assert xem(sk)["event"]["info"] == {moi["fid"]: "Đỏ"}
    assert sk.post("/api/events", json={**sua, "name": "Tên mới"}).status_code == 200 and xem(sk)["event"]["info"]      # trang mở từ bản trước không gửi info: giữ nguyên
    assert sk.post(f"/api/events/{sk.eid}/setup", json={"rev": 2, "fields": d["fields"][:-1]}).status_code == 200
    assert xem(sk)["event"]["info"] == {} and ten(xem(sk)) == BUOC
    login(sk, "nv")
    assert sk.post(f"/api/events/{sk.eid}/setup", json={"rev": 3, "fields": []}).status_code == 403


@pytest.mark.parametrize("sai", [{"name": " ", "type": "text"}, {"name": "A", "type": "la"}, {"name": "A", "type": "select", "options": ["một"]}])
def test_truong_khong_hop_le(sk, sai):
    assert sk.post(f"/api/events/{sk.eid}/setup", json={"rev": 0, "fields": [sai]}).status_code == 400


def test_dua_tren_su_kien_cu_thi_co_ca_buoc_va_truong(sk):
    S, F = xem(sk)["event"]["steps"], xem(sk)["event"]["fields"]
    sk.post(f"/api/events/{sk.eid}/setup", json={"rev": 0, "steps": [*S, {"name": "Hậu kiểm"}], "fields": F[:2]})
    d = xem(sk, tao(sk, clone_from=sk.eid))
    assert ten(d) == [*BUOC, "Hậu kiểm"] and d["event"]["fields"] == F[:2] and len(d["tasks"]) == 31 and d["event"]["info"] == {}



# ---------------------------------------------------------------- nhiều người cùng làm, dữ liệu sửa giữa chừng

def test_trang_mo_truoc_khi_doi_thu_tu_buoc_van_luu_dung_buoc(sk):
    d = xem(sk)
    S, t = d["event"]["steps"], next(t for t in d["tasks"] if t["tid"] == "t08")          # đang ở Chuẩn bị
    luu_buoc(sk, [S[0], {"name": "Chạy thử"}, *S[1:]])
    assert sk.post(f"/api/events/{sk.eid}/task", json={"id": t["id"], "owner": "An", "step": S[1]["sid"]}).status_code == 200
    d = xem(sk)
    assert viec(d)[t["text"]] == "Chuẩn bị"
    login(sk, "admin", "admin-test").post("/api/events", json={"id": sk.eid, "step": S[1]["sid"], "force": True})
    assert ten(xem(sk))[xem(sk)["event"]["phase"]] == "Chuẩn bị"
    for u, b in ((f"/api/events/{sk.eid}/task", {"id": t["id"]}), ("/api/events", {"id": sk.eid})):
        assert sk.post(u, json={**b, "step": "mat"}).status_code == 409


def test_doi_kieu_truong_khong_de_gia_tri_sai_kieu(sk):
    F = [{"fid": "a", "name": "A", "type": "number"}, {"fid": "b", "name": "B", "type": "number"}, {"fid": "c", "name": "C", "type": "text"}]
    sk.post(f"/api/events/{sk.eid}/setup", json={"rev": 0, "fields": F})
    r = sk.post("/api/events", json={"id": sk.eid, "name": "Hội", "rev": 1, "info": {"a": 120, "b": 2.5, "c": "chín"}})
    assert r.status_code == 200, r.text
    F[0]["type"], F[1]["type"], F[2]["type"] = "date", "text", "number"
    sk.post(f"/api/events/{sk.eid}/setup", json={"rev": 2, "fields": F})
    assert xem(sk)["event"]["info"] == {"b": "2.5"}


def test_hai_nguoi_cung_dien_thong_tin(sk):
    fid = xem(sk)["event"]["fields"][0]["fid"]
    b = {"id": sk.eid, "name": "Hội khách", "rev": 0}
    assert sk.post("/api/events", json={**b, "info": {fid: "dp"}}).status_code == 200
    assert sk.post("/api/events", json={**b, "info": {}}).status_code == 409 and xem(sk)["event"]["info"] == {fid: "dp"}


def test_xoa_viec_thi_luu_y_o_lai_buoc(sk):
    v = sk.post(f"/api/events/{sk.eid}/task", json={"text": "Thuê loa", "dept": "MKT", "phase": 1}).json()["id"]
    luu_y(sk, "Thử loa trước", task_id=v)
    sk.post(f"/api/events/{sk.eid}/task", json={"id": v, "delete": True})
    assert cac_luu_y(xem(sk)) == [("Thử loa trước", "Chuẩn bị", False, False)]


def test_lam_giong_su_kien_cu_giu_luu_y_co_san_cua_khung(sk):
    f = khung(sk)
    f["steps"][0]["notes"] = [{"body": "Chốt địa điểm trước", "level": 1, "tid": "t01"}, {"body": "Dự phòng 10%"}]
    luu_khung(sk, f)
    a = tao(sk)
    b = tao(sk, clone_from=a)
    assert cac_luu_y(xem(sk, b)) == cac_luu_y(xem(sk, a)) == [("Chốt địa điểm trước", "Lên kế hoạch", True, True), ("Dự phòng 10%", "Lên kế hoạch", False, False)]


def test_khung_khong_xoa_buoc_con_viec(sk):
    f = khung(sk)
    cuoi = f["steps"].pop()
    r = luu_khung(sk, f)
    assert r.status_code == 400 and cuoi["name"] in r.json()["detail"]
    f["steps"][4]["tasks"] += cuoi["tasks"]                                                # chuyển việc sang bước khác rồi thì xoá được
    assert luu_khung(sk, f).status_code == 200 and len(khung(sk)["steps"]) == 5


def test_nhan_vien_khong_sua_noi_dung_viec_cua_quy_trinh(sk):
    t = xem(sk)["tasks"][0]
    login(sk, "nv")
    u = f"/api/events/{sk.eid}/task"
    assert sk.post(u, json={"id": t["id"], "status": "doing", "owner": "An", "note": "Đang làm"}).status_code == 200
    for b in ({"text": "Khác"}, {"off": 5}, {"delete": True}, {"step": "b2"}):
        assert sk.post(u, json={"id": t["id"], **b}).status_code == 403, b
    rieng = sk.post(u, json={"text": "Việc tự thêm", "dept": "MKT", "phase": 0}).json()["id"]
    assert sk.post(u, json={"id": rieng, "text": "Đổi tên", "delete": True}).status_code == 200


# ---------------------------------------------------------------- giao diện (Node)

UI = """const D={},R={};const $=s=>s==='#main'?MAIN:(D[s]||null),MAIN={innerHTML:''};globalThis.document={querySelectorAll:()=>[],addEventListener(){}};
const can=()=>state.ev.can_edit;const iso=d=>d.toISOString().slice(0,10);let sent=[],toasts=[];const ic=n=>'['+n+']',esc=s=>String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'),fmt=n=>String(n),dmy=d=>d.split('-').reverse().join('/');
const topbar=()=>'',toast=m=>toasts.push(m),closeModal=()=>{},api=async(u,o)=>{sent.push([u,o&&o.body]);return u==='/events/frames'?[{id:1,name:'Hội chợ',fields:[]}]:FR},confirm=()=>true;
const S=(sid,name,o)=>({sid,name,when:'',desc:'',guide:'',...o});
const state={user:{role:'admin'},evId:3,ev:{can_edit:true,depts:{SALE:'Sale',KHO:'Kho'},solutions:[],activity:[],tasks:[],event:{id:3,phase:1,rev:4,fields:[],info:{},targets:{},steps:[S('b1','Lên kế hoạch'),S('b2','Chuẩn <b>bị</b>',{desc:'Mời khách',guide:'Gọi điện\\n\\nXác nhận giờ'}),S('b9','Hậu kiểm')]}}};let FR;
"""
EV = khoi("const evSteps=", "function evDnD(kind){")


@NODE
def test_ui_flowchart_va_dieu_can_chu_y(tmp_path):
    r = _node(UI + EV + """
const T=(id,phase,status)=>({id,phase,status,dept:'SALE',text:'Việc '+id,deps:[],waiting:[],blocks:[],kpi:'',off:0}),N=(id,step,level,task_id)=>({id,step,level,task_id,body:'Ý '+id,own:true});
state.ev.tasks=[T(1,0,'done'),T(2,1,'todo'),T(3,1,'done')];state.ev.solutions=[N(1,'b2',1,2),N(2,'b2',0),N(3,'b2',0),N(4,'b2',0),N(5,null,0),N(6,'b1',0)];D['#evView']={innerHTML:''};D['#evDept']={};globalThis.evDnD=()=>{};
evTasks();const h=D['#evView'].innerHTML;R.li=h.split('<li><button class="evstep').length-1;R.dang=h.includes('aria-current="step"');R.dem=['1/1 việc xong','1/2 việc xong','0/0 việc xong'].map(x=>h.includes(x));
R.huong=h.includes('<li>Gọi điện</li><li>Xác nhận giờ</li>')&&h.includes('Mời khách');R.html=h.includes('Chuẩn <b>');R.ba=['Ý 1','Ý 2','Ý 3','Ý 4','Ý 5','Ý 6'].map(x=>h.includes(x));R.them=h.includes('Xem thêm 2 ý');R.qt=h.split('>Quan trọng<').length-1;R.viec=h.includes('Việc 2')&&!h.includes('Việc 1<');
state.evNm=true;evTasks();R.het=['Ý 4','Ý 5','Ý 6'].map(x=>D['#evView'].innerHTML.includes(x));
state.ev.can_edit=false;evTasks();R.xem=D['#evView'].innerHTML.includes('Sửa bước')||D['#evView'].innerHTML.includes('Thêm bước');console.log(JSON.stringify(R));""", tmp_path)
    assert r["li"] == 3 and r["dang"] and r["dem"] == [True] * 3 and r["huong"] and not r["html"]
    assert r["ba"] == [True, True, True, False, False, False] and r["them"] and r["qt"] == 2 and r["viec"]   # ba ý đầu, quan trọng trước; ý của việc hiện cả trên thẻ việc
    assert r["het"] == [True, True, False] and not r["xem"]


@NODE
def test_ui_form_dung_truong_cua_loai(tmp_path):
    r = _node(UI + EV + """
const mo=()=>({innerHTML:'',textContent:'',value:''});for(const k of ['#feFl','#feFields','#feSrc','#feGoal','#feTag'])D[k]=mo();
const F=(fid,name,type,o)=>({fid,name,type,required:0,options:[],...o});
state.evFs=[{id:1,fields:[F('f1','Khách mời','number',{required:1}),F('f2','Ngân sách','money')]},{id:2,fields:[F('f9','Khách mời','number'),F('f3','Kiểu','select',{options:['A','<B>']})]}];state.evList=[];
D['#feSrc'].value='f1';evSrcPick();R.a=D['#feFields'].innerHTML;D['#fi_f1']={value:'120'};D['#fi_f2']={value:'150tr'};R.doc=evFdGet(state.evFF);
D['#feSrc'].value='f2';evSrcPick();R.b=D['#feFields'].innerHTML;console.log(JSON.stringify(R));""", tmp_path)
    assert "Khách mời" in r["a"] and "required" in r["a"] and "Kiểu" not in r["a"] and r["doc"] == {"f1": "120", "f2": 150000000}
    assert 'value="120"' in r["b"] and "&lt;B&gt;" in r["b"] and "Ngân sách" not in r["b"]        # đổi loại: ô trùng tên giữ chữ đã gõ
