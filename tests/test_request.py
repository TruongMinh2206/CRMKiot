"""Đề xuất (Request): chuỗi duyệt nhiều bước, luật "tất cả / một người", từ chối, trả lại rồi gửi lại (vòng mới),
bỏ qua bước trưởng phòng khi không có, ô bắt buộc, chứng từ bắt buộc, quyền xem, rút lại, cài đặt nhóm."""
import base64
import json

from app import db, request, workflow
from conftest import add_user, login

JPG = base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 64).decode()


def _people():
    workflow._pcache.clear()
    add_user("sale1", role="sale", dept="SALE", display_name="Sale A")
    add_user("tp_sale", role="head", dept="SALE", display_name="Trưởng phòng Sale")
    add_user("gd1", role="bgd", dept="BGD", display_name="Giám đốc 1")
    add_user("gd2", role="bgd", dept="BGD", display_name="Giám đốc 2")
    add_user("kt1", role="accountant", dept="KT", display_name="Kế toán 1")
    add_user("mkt1", role="mkt", dept="MKT", display_name="Marketing 1")


def _price(client, submit=True, **data):
    body = {"grp": "duyet_gia", "title": "Giá đặc biệt cho Shop A", "submit": submit,
            "data": {"san_pham": "SP01", "gia_cu": "120.000", "gia_moi": "100000", "ly_do": "Khách lấy số lượng lớn", **data}}
    return client.post("/api/rq", json=body)


def _plan(client, **kw):
    body = {"grp": "du_tru", "title": "Dự trù mua kệ trưng bày", "submit": True,
            "data": {"bo_phan": "Marketing", "muc_dich": "Kệ trưng bày", "gia_tri": "2.000.000"}, **kw}
    return client.post("/api/rq", json=body)


def _pick_group():
    """Nhóm "Đề xuất trực tiếp" cài lại thành "người tạo tự chọn người duyệt" (mặc định: Ban giám đốc duyệt)."""
    with db.cursor() as con:
        con.execute("UPDATE rq_groups SET flow=? WHERE code='truc_tiep'",
                    ('[{"name": "Người duyệt", "who": {"type": "pick", "dept": "", "users": []}, "rule": "any", "hours": 0}]',))


def _roles(**m):
    """Bảng Chức danh duyệt (quản trị điền một lần)."""
    db.set_meta("rq_roles", json.dumps(m))


def _leave(client):
    body = {"grp": "nghi_phep", "title": "Nghỉ phép 2 ngày", "submit": True,
            "data": {"loai": "Nghỉ phép năm", "tu_ngay": "2026-12-20", "den_ngay": "2026-12-21", "ly_do": "Việc gia đình"}}
    return client.post("/api/rq", json=body)


def _r(rid):
    return db.one("SELECT * FROM rq_requests WHERE id=?", (rid,))


def _decide(client, user, rid, d="approve", note=None):
    login(client, user)
    return client.post(f"/api/rq/{rid}/decide", json={"decision": d, "note": note, "rev": _r(rid)["rev"]})


def test_nhom_mac_dinh(admin):
    d = admin.get("/api/rq").json()
    codes = {g["code"] for g in d["groups"]}
    assert {"truc_tiep", "duyet_gia", "tt_noi_bo", "chi_tap_the", "quy_dinh"} <= codes
    assert len(codes) == 30 and d["manage"] is True and "ho_tro_khach" in codes


def test_duyet_lan_luot_hai_buoc(client):
    _people()
    add_user("hc1", role="hcns", dept="HCNS", display_name="Trưởng phòng HCNS")
    _roles(tp_hcns=["hc1"])
    workflow._pcache.clear()
    login(client, "sale1")
    r = _leave(client)                                                # nghỉ phép: trưởng phòng → trưởng phòng HCNS
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    row = _r(rid)
    assert row["status"] == "pending" and row["code"] == f"DX-{rid:05d}"
    assert _decide(client, "hc1", rid).status_code == 403             # chưa đến lượt HCNS
    d = client.get("/api/rq?box=all").json()                          # người duyệt bước sau vẫn thấy đề xuất
    assert [it["turn"] for it in d["items"] if it["id"] == rid] == [False]
    assert client.get("/api/rq/count").json() == {"todo": 0}          # số cạnh mục Đề xuất ở menu
    login(client, "tp_sale")
    assert client.get("/api/rq/count").json() == {"todo": 1}
    assert _decide(client, "tp_sale", rid).status_code == 200
    assert _r(rid)["stage"] == 1
    login(client, "hc1")
    d = client.get("/api/rq").json()                                  # mặc định: Chờ tôi duyệt
    assert d["counts"]["todo"] == 1 and [it["id"] for it in d["items"]] == [rid]
    assert _decide(client, "hc1", rid).status_code == 200
    row = _r(rid)
    assert row["status"] == "approved" and row["closed"]


def test_bo_qua_truong_phong_khi_khong_co(client):
    _people()
    _roles(tp_hcns=["kt1"])
    login(client, "mkt1")                       # phòng Marketing chưa có trưởng phòng
    rid = _leave(client).json()["id"]
    d = client.get(f"/api/rq/{rid}").json()
    assert [s["name"] for s in d["flow"]] == ["Trưởng phòng HCNS"] and d["waiting"] == ["kt1"]
    assert _decide(client, "kt1", rid).status_code == 200
    assert _r(rid)["status"] == "approved"


def test_tat_ca_phai_duyet_va_chung_tu(client):
    _people()
    _roles(gd_kd=["gd1"], gd_dh=["gd2"], tp_hcns=["kt1"])
    login(client, "sale1")
    body = {"grp": "quy_dinh", "title": "Quy định đổi trả", "data": {"ten": "Đổi trả hàng", "tom_tat": "Đổi trong 7 ngày"}}
    r = client.post("/api/rq", json={**body, "submit": True})
    assert r.status_code == 400 and "đính kèm" in r.json()["detail"]
    rid = client.post("/api/rq", json=body).json()["id"]              # lưu nháp, tải file rồi gửi
    assert _r(rid)["status"] == "draft"
    assert client.post(f"/api/rq/{rid}/files", json={"mime": "image/jpeg", "data": JPG, "name": "qd.jpg"}).status_code == 200
    assert client.post(f"/api/rq/{rid}/submit", json={"rev": _r(rid)["rev"]}).status_code == 200
    assert [s["name"] for s in client.get(f"/api/rq/{rid}").json()["flow"]] == ["Trưởng phòng HCNS", "Giám đốc kinh doanh",
                                                                              "Giám đốc điều hành"]
    rid = _price(client).json()["id"]           # duyệt giá: hai giám đốc duyệt đồng thời, cả hai phải chấp thuận
    assert _r(rid)["amount"] == 120000
    assert _decide(client, "gd1", rid).status_code == 200
    assert _r(rid)["status"] == "pending"                              # còn chờ giám đốc 2
    assert _decide(client, "gd1", rid).status_code == 403              # đã duyệt rồi
    assert _decide(client, "gd2", rid).status_code == 200
    assert _r(rid)["status"] == "approved"


def test_tu_choi_va_tra_lai_gui_lai(client):
    _people()
    login(client, "sale1")
    rid = _price(client).json()["id"]
    assert _decide(client, "gd1", rid, "return").status_code == 400              # thiếu lý do
    assert _decide(client, "gd1", rid, "approve").status_code == 200
    assert _decide(client, "gd2", rid, "return", "Bổ sung số lượng").status_code == 200
    assert _r(rid)["status"] == "returned"
    login(client, "sale1")
    r = client.post(f"/api/rq/{rid}/edit", json={"rev": _r(rid)["rev"], "data": {"san_pham": "SP01", "gia_cu": "120000",
                    "gia_moi": "105000", "ly_do": "200 hộp"}, "submit": True})
    assert r.status_code == 200, r.text
    row = _r(rid)
    assert row["status"] == "pending" and row["round"] == 2 and row["stage"] == 0 and row["amount"] == 120000
    d = client.get(f"/api/rq/{rid}").json()
    assert sorted(d["waiting"]) == ["gd1", "gd2"]                       # vòng mới: duyệt lại từ đầu
    assert _decide(client, "gd1", rid).status_code == 200
    assert _decide(client, "gd2", rid, "reject", "Giá thấp quá").status_code == 200
    row = _r(rid)
    assert row["status"] == "rejected" and row["closed"]
    assert _decide(client, "gd1", rid).status_code == 403


def test_o_bat_buoc_va_nhap(client):
    _people()
    login(client, "sale1")
    r = _price(client, gia_moi="")
    assert r.status_code == 400 and "Giá đề xuất" in r.json()["detail"]
    r = _price(client, submit=False, gia_moi="")
    assert r.status_code == 200 and _r(r.json()["id"])["status"] == "draft"
    assert _price(client, gia_moi="abc").status_code == 400


def test_quyen_xem_va_rut_lai(client):
    _people()
    login(client, "sale1")
    rid = _price(client).json()["id"]
    login(client, "kt1")
    assert client.get(f"/api/rq/{rid}").status_code == 403
    assert client.get("/api/rq?box=all").json()["items"] == []
    login(client, "sale1")
    assert client.post(f"/api/rq/{rid}/followers", json={"users": ["kt1"]}).status_code == 200
    login(client, "kt1")
    assert client.get(f"/api/rq/{rid}").status_code == 200              # người theo dõi xem được
    assert client.post(f"/api/rq/{rid}/cancel", json={}).status_code == 403
    assert _decide(client, "gd1", rid).status_code == 200
    login(client, "sale1")
    r = client.post(f"/api/rq/{rid}/cancel", json={"rev": _r(rid)["rev"]})
    assert r.status_code == 400                                          # đã có người chấp thuận
    rid2 = _price(client).json()["id"]
    assert client.post(f"/api/rq/{rid2}/cancel", json={"rev": _r(rid2)["rev"]}).status_code == 200
    assert _r(rid2)["status"] == "cancelled"
    assert client.post(f"/api/rq/{rid2}/cancel", json={}).status_code == 400


def test_nguoi_tao_tu_chon_nguoi_duyet(client):
    _people()
    _pick_group()
    login(client, "sale1")
    body = {"grp": "truc_tiep", "title": "Xin nghỉ bù", "data": {"noi_dung": "Nghỉ bù thứ 7"}, "submit": True}
    assert client.post("/api/rq", json=body).status_code == 400          # chưa chọn người duyệt
    assert client.post("/api/rq", json={**body, "picks": {"0": ["sale1"]}}).status_code == 400    # không tự duyệt
    r = client.post("/api/rq", json={**body, "picks": {"0": ["kt1", "khong_co"]}})
    assert r.status_code == 200
    assert client.get(f"/api/rq/{r.json()['id']}").json()["waiting"] == ["kt1"]


def test_chong_ghi_de(client):
    _people()
    login(client, "sale1")
    rid = _price(client).json()["id"]
    login(client, "gd1")
    r = client.post(f"/api/rq/{rid}/decide", json={"decision": "approve", "rev": _r(rid)["rev"] - 1})
    assert r.status_code == 409


def test_cai_dat_nhom(client):
    _people()
    login(client, "sale1")
    assert client.post("/api/rq/groups", json={"name": "Thử"}).status_code == 403
    add_user("ql", role="admin", display_name="Quản lý đề xuất")
    login(client, "ql")
    g = {"name": "Đề xuất tạm ứng", "cat": "Kế toán", "descr": "Tạm ứng công tác",
         "fields": [{"label": "Số tiền tạm ứng", "type": "money", "req": True}, {"label": "Hình thức", "type": "select", "opts": ["Tiền mặt", "Chuyển khoản"]}],
         "flow": [{"name": "Kế toán duyệt", "who": {"type": "user", "users": ["kt1"]}, "rule": "any", "hours": 4}],
         "cfg": {"creators": {"depts": ["SALE"]}}}
    assert client.post("/api/rq/groups", json={**g, "flow": []}).status_code == 400
    r = client.post("/api/rq/groups", json=g)
    assert r.status_code == 200, r.text
    code = r.json()["code"]
    login(client, "mkt1")
    assert client.post("/api/rq", json={"grp": code, "title": "x"}).status_code == 403      # chỉ phòng Sale tạo được
    login(client, "sale1")
    r = client.post("/api/rq", json={"grp": code, "title": "Tạm ứng đi Hà Nội", "submit": True,
                                      "data": {"so_tien_tam_ung": "3.000.000", "hinh_thuc": "Séc"}})
    assert r.status_code == 400                                          # ngoài danh sách lựa chọn
    r = client.post("/api/rq", json={"grp": code, "title": "Tạm ứng đi Hà Nội", "submit": True,
                                      "data": {"so_tien_tam_ung": "3.000.000", "hinh_thuc": "Tiền mặt"}})
    assert r.status_code == 200 and _r(r.json()["id"])["due"]
    login(client, "ql")
    assert client.post(f"/api/rq/groups/{code}/state", json={"action": "delete"}).status_code == 400
    assert client.post(f"/api/rq/groups/{code}/state", json={"action": "close"}).status_code == 200
    login(client, "sale1")
    assert client.post("/api/rq", json={"grp": code, "title": "x"}).status_code == 403


def test_khong_tu_duyet(client):
    _people()
    login(client, "kt1")                        # kế toán duy nhất tự đề xuất: bước kế toán do BGĐ duyệt thay, không tự duyệt
    body = {"grp": "tt_san", "title": "Nạp quảng cáo sàn", "submit": True,
            "data": {"tai_khoan": "Sàn A", "so_tien": "300000", "noi_dung": "Nạp tháng 12"}}
    rid = client.post("/api/rq", json=body).json()["id"]
    d = client.get(f"/api/rq/{rid}").json()
    assert [s["name"] for s in d["flow"]] == ["Ban giám đốc duyệt"]     # các bước kế toán + giám đốc cùng người duyệt thay → gộp làm một
    assert sorted(d["waiting"]) == ["gd1", "gd2"] and d["can"]["decide"] is False
    login(client, "gd1")                        # giám đốc tự đề xuất: giám đốc khác duyệt
    rid = _plan(client).json()["id"]
    assert client.get(f"/api/rq/{rid}").json()["waiting"] == ["gd2"]


def test_buoc_cua_chinh_nguoi_tao_nhu_base(client):
    """Như Base: người tạo giữ chức danh ở một bước (VD kế toán bán hàng tự đề xuất tặng mẫu) thì bước đó coi như đã duyệt."""
    _people()
    _roles(kt_bh=["kt1"], gd_kd=["gd1"], kt_quy=["kt1"], gd_dh=["gd2"])
    login(client, "kt1")
    body = {"grp": "tang_mau", "title": "Tặng mẫu Shop A", "submit": True,
            "data": {"khach": "Shop A", "hang": "2 hộp mẫu", "muc_dich": "Trưng bày"}}
    d = client.get(f"/api/rq/{client.post('/api/rq', json=body).json()['id']}").json()
    assert [s["name"] for s in d["flow"]] == ["Giám đốc kinh doanh", "Giám đốc điều hành"] and d["waiting"] == ["gd1"]


def test_truong_nhom_sale_la_truong_phong(client):
    _people()
    add_user("tn_sale", role="lead", dept="SALE", sale_name="Sale TN", display_name="Trưởng nhóm Sale")
    _roles(tp_hcns=["kt1"])
    workflow._pcache.clear()
    login(client, "sale1")
    rid = _leave(client).json()["id"]
    d = client.get(f"/api/rq/{rid}").json()
    assert d["flow"][0]["name"] == "Trưởng phòng duyệt" and "tn_sale" in d["waiting"]


def test_bgd_xem_moi_de_xuat(client):
    _people()
    _pick_group()
    login(client, "sale1")
    body = {"grp": "truc_tiep", "title": "Xin đổi ca", "data": {"noi_dung": "Đổi ca thứ 3"}, "submit": True, "picks": {"0": ["kt1"]}}
    rid = client.post("/api/rq", json=body).json()["id"]
    login(client, "gd1")                        # không phải người duyệt vẫn xem được, như Quy trình
    assert client.get(f"/api/rq/{rid}").status_code == 200
    assert [it["id"] for it in client.get("/api/rq?box=all").json()["items"]] == [rid]
    login(client, "mkt1")
    assert client.get(f"/api/rq/{rid}").status_code == 403


def test_nhom_sale_va_nhom_chua_co_nguoi_duyet(client):
    _people()
    login(client, "mkt1")
    g = {x["code"]: x for x in client.get("/api/rq").json()["groups"]}
    assert g["duyet_gia"]["can_create"] is False                         # nhóm Bộ phận NVKD: chỉ phòng Kinh doanh
    assert _price(client).status_code == 403
    assert g["chi_tap_the"]["gap"] == "" and g["du_tru"]["gap"] == ""
    body = {"grp": "chi_tap_the", "title": "Chi liên hoan", "submit": True, "data": {"nguoi": "Phòng MKT", "so_tien": "500000", "noi_dung": "Liên hoan"}}
    d = client.get(f"/api/rq/{client.post('/api/rq', json=body).json()['id']}").json()
    assert d["flow"][0]["name"] == "Trưởng phòng HCNS (duyệt thay)" and sorted(d["waiting"]) == ["gd1", "gd2"]   # chưa có ai: sếp duyệt


def test_truong_phong_bo_qua_buoc_kiem_tra_cua_phong_minh(client):
    _people()
    add_user("tp_hcns", role="hcns_lead", dept="HCNS", display_name="Trưởng phòng HCNS")
    add_user("nv_hcns", role="hcns", dept="HCNS", display_name="Nhân viên HCNS")
    add_user("ktt1", role="accountant", dept="KT", display_name="Kế toán trưởng")
    _roles(thu_quy=["nv_hcns"], kt_quy=["kt1"], ktt=["ktt1"])
    workflow._pcache.clear()
    body = {"grp": "chi_tap_the", "title": "Chi sinh nhật tháng 12", "submit": True,
            "data": {"nguoi": "Cả công ty", "so_tien": "1.000.000", "noi_dung": "Bánh kem"}}
    login(client, "tp_hcns")                    # trưởng phòng HCNS: bỏ bước kiểm tra của chính mình, chuyển Thủ quỹ
    d = client.get(f"/api/rq/{client.post('/api/rq', json=body).json()['id']}").json()
    assert [s["name"] for s in d["flow"]] == ["Thủ quỹ", "Kế toán quỹ", "Kế toán trưởng", "Giám đốc điều hành"]
    login(client, "sale1")                      # người phòng khác: vẫn qua trưởng phòng HCNS
    d = client.get(f"/api/rq/{client.post('/api/rq', json=body).json()['id']}").json()
    assert d["flow"][0]["name"] == "Trưởng phòng HCNS" and d["waiting"] == ["tp_hcns"]


def test_mac_dinh_co_giam_doc_duyet(admin):
    """Nhóm nào cũng có Ban giám đốc / giám đốc duyệt, trừ nghỉ phép (Base: một người duyệt)."""
    boss = {"gd_kd", "gd_dh", "kiem_soat"}
    for x in admin.get("/api/rq").json()["groups"]:
        if x["code"] != "nghi_phep":
            assert any(st["who"]["type"] == "mgr" or boss & set(st["who"].get("roles") or []) for st in x["flow"]), x["code"]


def test_nguoi_chi_nguoi_tao_chon(client):
    """Như Base: "Người chi" là khối linh hoạt, người tạo chọn trong danh sách chức danh Người chi."""
    _people()
    add_user("kt2", role="accountant", dept="KT", display_name="Kế toán 2")
    add_user("hc1", role="hcns", dept="HCNS", display_name="Trưởng phòng HCNS")
    _roles(tp_hcns=["hc1"], ktt=["kt1"], nguoi_chi=["kt1", "kt2"], kt_quy=["kt1"])
    workflow._pcache.clear()
    body = {"grp": "tt_noi_bo", "title": "Mua quạt", "submit": True,
            "data": {"bo_phan": "Kinh doanh", "so_tien": "900000", "noi_dung": "Quạt", "nguoi_nhan": "Cửa hàng", "stk": "Chuyển khoản",
                     "loai_chi": "Khác", "tk_chi": "Tiền mặt"}}
    login(client, "sale1")
    r = client.post("/api/rq", json=body)
    assert r.status_code == 400 and "Người chi" in r.json()["detail"]
    assert client.post("/api/rq", json={**body, "picks": {"3": ["mkt1"]}}).status_code == 400     # ngoài danh sách
    d = client.get(f"/api/rq/{client.post('/api/rq', json={**body, 'picks': {'3': ['kt2']}}).json()['id']}").json()
    assert [s["name"] for s in d["flow"]] == ["Người kiểm soát", "Kế toán trưởng", "Giám đốc kinh doanh", "Người chi",
                                             "Kế toán quỹ", "Giám đốc điều hành"]
    assert [u["u"] for u in d["flow"][3]["users"]] == ["kt2"]
    r = client.post("/api/rq", json={"grp": "tt_noi_bo", "title": "x", "submit": True, "data": {"so_tien": "1"}})
    assert r.status_code == 400                                                          # thiếu ô bắt buộc (Tài khoản chi…)

    login(client, "kt1")                                                                    # kt1 tự đề xuất: không tự chọn mình
    assert client.post("/api/rq", json={**body, "picks": {"3": ["kt1"]}}).status_code == 400
    _roles(tp_hcns=["hc1"], ktt=["kt2"], nguoi_chi=["kt1"], kt_quy=["kt1"])
    d = client.get(f"/api/rq/{client.post('/api/rq', json=body).json()['id']}").json()     # danh sách chỉ có mình: bước của mình
    assert [s["name"] for s in d["flow"]] == ["Người kiểm soát", "Kế toán trưởng", "Giám đốc kinh doanh"]   # GĐKD và BGĐ cùng người: gộp


def test_nguoi_duyet_theo_o_chon(client):
    """Kiểu "Theo ô chọn" vẫn dùng được: Người chi theo Tài khoản chi; lựa chọn chưa gán thì cả phòng Kế toán."""
    _people()
    add_user("kt2", role="accountant", dept="KT", display_name="Kế toán 2")
    add_user("ql", role="admin", display_name="Quản lý đề xuất")
    workflow._pcache.clear()
    login(client, "ql")
    g = next(x for x in client.get("/api/rq").json()["groups"] if x["code"] == "tt_san")
    g["fields"] = g["fields"] + [{"key": "tk_chi", "label": "Tài khoản chi", "type": "select", "req": True,
                                  "opts": ["Tài khoản công ty", "Tiền mặt"]}]
    step = {"name": "Người chi", "who": {"type": "field", "dept": "KT", "field": "tk_chi",
                                         "map": {"Tài khoản công ty": ["kt2"], "Khong co": ["kt1"]}}, "rule": "any", "hours": 0}
    r = client.post("/api/rq/groups/tt_san", json={**g, "flow": [step]})
    assert r.status_code == 200, r.text
    saved = next(x for x in client.get("/api/rq").json()["groups"] if x["code"] == "tt_san")
    assert saved["flow"][0]["who"]["map"] == {"Tài khoản công ty": ["kt2"]}          # lựa chọn không có trong ô bị bỏ
    bad = {**step, "who": {**step["who"], "field": "khong_co"}}
    assert client.post("/api/rq/groups/tt_san", json={**g, "flow": [bad]}).status_code == 400

    def pay(tk):
        body = {"grp": "tt_san", "title": "Nạp sàn", "submit": True,
                "data": {"tai_khoan": "Sàn A", "so_tien": "900000", "noi_dung": "Nạp", "tk_chi": tk}}
        d = client.get(f"/api/rq/{client.post('/api/rq', json=body).json()['id']}").json()
        return [u["u"] for u in d["flow"][0]["users"]]

    login(client, "sale1")
    assert pay("Tài khoản công ty") == ["kt2"]
    assert sorted(pay("Tiền mặt")) == ["kt1", "kt2"]                                     # chưa gán: cả phòng Kế toán


def test_chuc_danh_duyet(client):
    """Bảng Chức danh duyệt: chỉ quản trị sửa; tài khoản không có bị bỏ; người theo dõi theo chức danh; nhóm Base đang tắt thì tạm đóng."""
    _people()
    add_user("tlgd", role="hcns", dept="HCNS", display_name="Trợ lý GĐ")
    workflow._pcache.clear()
    login(client, "sale1")
    assert client.post("/api/rq/roles", json={"map": {"gd_kd": ["gd1"]}}).status_code == 403
    assert "role_map" not in client.get("/api/rq").json()
    add_user("ql", role="admin", display_name="Quản lý đề xuất")
    login(client, "ql")
    r = client.post("/api/rq/roles", json={"map": {"gd_kd": ["gd1", "khong_co"], "gd_dh": ["gd2"], "tl_gd": ["tlgd"], "la": ["kt1"]}})
    assert r.status_code == 200
    d = client.get("/api/rq").json()
    assert d["role_map"] == {"gd_kd": ["gd1"], "gd_dh": ["gd2"], "tl_gd": ["tlgd"]} and "gd_kd" in d["roles"]
    off = {x["code"]: x["active"] for x in d["groups"]}
    assert off["cong_no_khach"] == 0 and off["xoa_sua_phieu"] == 0 and off["duyet_gia"] == 1
    login(client, "sale1")
    rid = _price(client).json()["id"]
    d = client.get(f"/api/rq/{rid}").json()
    assert d["flow"][0]["rule"] == "all" and sorted(d["waiting"]) == ["gd1", "gd2"]
    body = {"grp": "chi_khac_ns", "title": "Chi khác", "submit": False, "data": {"so_tien": "100000"}}
    rid = client.post("/api/rq", json=body).json()["id"]
    assert client.get(f"/api/rq/{rid}").json()["followers"] == ["tlgd"]               # Trợ lý GĐ theo dõi sẵn
    login(client, "ql")
    g = next(x for x in client.get("/api/rq").json()["groups"] if x["code"] == "du_tru")
    bad = [{"name": "Duyệt", "who": {"type": "role", "roles": []}, "rule": "all", "hours": 0}]
    assert client.post("/api/rq/groups/du_tru", json={**g, "flow": bad}).status_code == 400


def test_han_thanh_toan_nhu_base():
    """Base chỉ đặt hạn 1 giờ ở bước kiểm soát; nhóm cá nhân sếp thêm ở bước Người chi, các bước còn lại không đặt hạn riêng."""
    g = {x[0]: x[4] for x in request.DEFAULT_GROUPS}
    assert [s["hours"] for s in g["tt_noi_bo"]] == [1, 0, 0, 0, 0, 0]
    assert [(s["name"], s["hours"]) for s in g["tt_sep"] if s["hours"]] == [("Người kiểm soát", 1), ("Người chi", 1)]
    assert len(g["tt_sep"]) == 6


def test_loi_ra_soat(client):
    """Các lỗi tìm được khi rà soát: ghi chen, rev hỏng, danh sách chọn rỗng, nhóm tạm đóng, số thập phân,
    người theo dõi cố định, nháp chưa gửi."""
    _people()
    add_user("ql", role="admin", display_name="Quản lý đề xuất")
    workflow._pcache.clear()
    assert [request._num(x) for x in ("0.5", "1,5", "1.000", "2.000.000", "1.500,5", "120.000 đ")] == [0.5, 1.5, 1000, 2000000, 1500.5, 120000]
    login(client, "sale1")
    rid = _price(client).json()["id"]
    assert client.post(f"/api/rq/{rid}/decide", json={"decision": "approve", "rev": "x"}).status_code == 409
    r = request._get(rid)                                           # hai người bấm cùng lúc: người ghi sau bị chặn (409), không kẹt bước
    with db.cursor() as con:
        con.execute("UPDATE rq_requests SET rev=rev+1 WHERE id=?", (rid,))
    try:
        with db.cursor() as con:
            request._save(con, r)
        raise AssertionError("phải báo 409")
    except request.HTTPException as e:
        assert e.status_code == 409
    # Bước "người tạo tự chọn" mà danh sách rỗng: sếp duyệt thay, không bỏ mất bước
    with db.cursor() as con:
        con.execute("UPDATE rq_groups SET flow=?, cfg=? WHERE code='truc_tiep'",
                    ('[{"name": "Người chi", "who": {"type": "pick", "dept": "HCNS", "users": []}, "rule": "any", "hours": 0}]',
                     json.dumps({**request.DEFAULT_CFG, "followers": {"depts": [], "users": ["mkt1"], "roles": []}})))
    body = {"grp": "truc_tiep", "title": "Chi thử", "data": {"noi_dung": "x"}}
    login(client, "sale1")
    d = client.get(f"/api/rq/{client.post('/api/rq', json={**body, 'submit': True}).json()['id']}").json()
    assert [s["name"] for s in d["flow"]] == ["Người chi (duyệt thay)"] and {u["u"] for u in d["flow"][0]["users"]} == {"gd1", "gd2"}
    # Người theo dõi cố định của nhóm không bỏ được
    assert client.post(f"/api/rq/{d['id']}/followers", json={"users": []}).status_code == 200
    assert request._get(d["id"])["_followers"] == ["mkt1"]
    # Nháp chưa gửi: Ban giám đốc chưa xem được
    draft = client.post("/api/rq", json=body).json()["id"]
    login(client, "gd1")
    assert client.get(f"/api/rq/{draft}").status_code == 403
    # Nhóm tạm đóng: sửa rồi gửi cũng bị chặn
    login(client, "ql")
    assert client.post("/api/rq/groups/truc_tiep/state", json={"action": "close"}).status_code == 200
    login(client, "sale1")
    r = client.post(f"/api/rq/{draft}/edit", json={"title": "Chi thử", "submit": True})
    assert r.status_code == 400 and "tạm đóng" in r.json()["detail"]

def test_dung_thu_theo_vai(client):
    """Các điểm tìm được khi dùng thử theo vai: ngày ngược, nghỉ nửa ngày / số ngày, nhóm nội bộ HCNS–Kế toán,
    nhóm cá nhân sếp, chuỗi duyệt dự kiến có tên người."""
    _people()
    add_user("hc1", role="hcns", dept="HCNS", display_name="HCNS 1")
    add_user("tl1", role="hcns", dept="HCNS", display_name="Trợ lý GĐ")
    add_user("kho1", role="sale", dept="KHO", display_name="Kho 1")
    workflow._pcache.clear()
    _roles(tl_gd=["tl1"], gd_kd=["gd1"])
    login(client, "kho1")
    body = {"grp": "nghi_phep", "title": "Nghỉ", "submit": True}
    leave = lambda **d: client.post("/api/rq", json={**body, "data": {"loai": "Nghỉ ốm", "ly_do": "x", **d}})
    r = leave(tu_ngay="2026-12-26", den_ngay="2026-12-24")
    assert r.status_code == 400 and "Đến ngày" in r.json()["detail"]
    r = leave(tu_ngay="2026-12-24", den_ngay="2026-12-25", buoi="Buổi sáng")
    assert r.status_code == 400 and "nửa ngày" in r.json()["detail"]
    rid = leave(tu_ngay="2026-12-24", den_ngay="2026-12-24", buoi="Buổi chiều").json()["id"]
    assert request._get(rid)["_data"]["so_ngay"] == 0.5
    rid = leave(tu_ngay="2026-12-26", den_ngay="2026-12-28", so_ngay="9").json()["id"]   # 26 → 28/12/2026: bỏ Chủ nhật 27
    assert request._get(rid)["_data"]["so_ngay"] == 2
    g = {x["code"]: x for x in client.get("/api/rq?box=all").json()["groups"]}
    assert not g["luong_ns"]["can_create"] and not g["bhxh"]["can_create"] and not g["tt_sep"]["can_create"]
    assert g["nghi_phep"]["can_create"] and g["tt_noi_bo"]["can_create"]
    for u, luong, sep in (("hc1", True, False), ("kt1", True, False), ("gd1", False, True), ("tl1", True, True), ("sale1", False, False)):
        login(client, u)
        g = {x["code"]: x for x in client.get("/api/rq?box=all").json()["groups"]}
        assert (g["luong_ns"]["can_create"], g["tt_sep"]["can_create"]) == (luong, sep), u
    login(client, "sale1")
    ch = {x["code"]: x for x in client.get("/api/rq?box=all").json()["groups"]}["tt_noi_bo"]["chain"]
    assert {"name": "Giám đốc kinh doanh", "users": ["gd1"], "pick": False} in ch
    assert any(s["pick"] and s["users"] == [] for s in ch)                 # bước "Người chi": người tạo chọn


def test_chuong_thong_bao_dan_ve_trang_de_xuat(client):
    """Người duyệt nhận thông báo ở chuông, bấm vào mở trang Đề xuất; người gửi không tự nhận thông báo của mình."""
    _people()
    login(client, "sale1")
    assert _price(client).status_code == 200
    r = db.rows("SELECT username, link FROM notifications WHERE area='rq'")
    assert r and all(x["link"] == "#request" and x["username"] != "sale1" for x in r)


def test_thanh_nhom_dung_kieu_rieng():
    """Thanh nhóm đề xuất dùng kiểu riêng rqt-…: Quy trình đổi giao diện không làm vỡ trang Đề xuất."""
    import re
    from pathlib import Path
    h = Path(request.__file__).with_name("static").joinpath("index.html").read_text(encoding="utf-8")
    css, js = h[:h.index("</style>")], h[h.index("// Đề xuất (Request): nhân sự"):h.index("function wfInit(")]
    dung = set(re.findall(r"rqt-[a-z]+", js))
    assert {"rqt-nav", "rqt-chip", "rqt-pop", "rqt-si", "rqt-pin"} <= dung
    assert not [k for k in dung if f".{k}" not in css] and not re.search(r"\bwf(chip|nav|pop|pin|si|sl|sq)\b", js)
