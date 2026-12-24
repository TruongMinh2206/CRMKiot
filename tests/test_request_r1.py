"""Đề xuất R1: tài khoản nguồn chi, quy tắc VAT / ngưỡng, số tiền VND, lịch sử trước – sau, bản chụp lúc gửi, chứng từ theo quyền,
nháp – xuất bản – sao chép mẫu. Mọi số tài khoản ở đây là số giả."""
import base64
import json

import pytest

from app import ai, db, request, request_pay, workflow
from conftest import add_user, login

JPG = base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 64).decode()
NUM = {"cty1": "0000111122223", "cty2": "0000444455556", "a": "0000777788889", "b": "0000123498765"}


@pytest.fixture()
def box(client):
    """tt_noi_bo bật quy tắc nguồn chi trên DB tạm: 2 tài khoản công ty, A và B."""
    for u, r, d in (("ql", "admin", ""), ("sale1", "sale", "SALE"), ("mkt1", "mkt", "MKT"), ("gd1", "bgd", "BGD"), ("gd2", "bgd", "BGD"),
                    ("kt1", "accountant", "KT"), ("kt2", "accountant", "KT"), ("kt3", "accountant", "KT"), ("hc1", "hcns", "HCNS")):
        add_user(u, role=r, dept=d)
    db.set_meta("rq_roles", json.dumps(dict(tp_hcns=["hc1"], ktt=["kt1"], gd_kd=["gd1"], gd_dh=["gd2"], nguoi_chi=["kt2"], kt_quy=["kt3"])))
    workflow._pcache.clear()
    login(client, "ql")
    client.ids = {k: _acct(client, k, "personal" if k in "ab" else "company") for k in NUM}
    return client


def _acct(c, k, kind, **kw):
    r = c.post("/api/rq/accounts", json={"bank": f"Ngân hàng thử {k}", "number": NUM[k], "holder": f"Chủ TK {k}", "kind": kind, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _grp(c, code="tt_noi_bo"):
    login(c, "ql")
    return next(g for g in c.get("/api/rq").json()["groups"] if g["code"] == code)


def _cfg(c, **pay):
    """Cấu hình bật quy tắc như nút "Bật quy tắc" ở giao diện: ô tk_chi thành ô nguồn chi, thêm ô VAT trước số tiền."""
    g, i = _grp(c), c.ids
    fields = []
    for f in [f for f in g["fields"] if f["type"] != "vat"]:
        if f["key"] == "so_tien":
            fields.append({"key": "vat", "label": "Hoá đơn VAT", "type": "vat", "req": True})
        fields.append({"key": "tk_chi", "label": "Tài khoản nguồn chi", "type": "account", "req": True} if f["key"] == "tk_chi" else f)
    p = {"on": True, "amount": "so_tien", "company": [i["cty1"], i["cty2"]], "a": i["a"], "b": i["b"], **pay}
    return {"name": g["name"], "cat": g["cat"], "descr": g["descr"], "fields": fields, "flow": g["flow"], "cfg": {**g["cfg"], "pay": p}}


def _on(c, **pay):
    r = c.post("/api/rq/groups/tt_noi_bo", json=_cfg(c, **pay))
    assert r.status_code == 200, r.text


def _data(vat, amount, src, **kw):
    d = {"bo_phan": "Kinh doanh", "so_tien": amount, "noi_dung": "Mua thử", "nguoi_nhan": "Cửa hàng thử", "stk": "Ngân hàng thử 9998887776",
         "loai_chi": "Khác", "vat": vat, "tk_chi": src, **kw}
    return {k: v for k, v in d.items() if v is not None}


def _send(c, vat, amount, src, submit=True, **kw):
    login(c, "sale1")
    return c.post("/api/rq", json={"grp": "tt_noi_bo", "title": "Thanh toán thử", "submit": submit, "picks": {"3": ["kt2"]},
                                   "data": _data(vat, amount, src, **kw)})


def _decide(c, u, rid, d):
    login(c, u)
    return c.post(f"/api/rq/{rid}/decide", json={"decision": d, "note": "Lý do thử", "rev": request._get(rid)["rev"]})


def _n(sql, *a):
    return db.one(sql, a)["n"]


# ---------------------------------------------------------------- R1.1 tài khoản
def test_tai_khoan_giu_so_0_va_quyen(box):
    d = box.get("/api/rq/accounts").json()["items"]
    assert len(d) == 4 and all("number" not in a and a["mask"] == "•••• " + NUM[k][-4:] for a, k in zip(d, NUM))
    i = box.ids["cty1"]
    full = box.get(f"/api/rq/accounts/{i}").json()
    assert full["number"] == NUM["cty1"] and full["number"].startswith("0000")
    for bad in ({"number": 111122223}, {"number": "12"}, {"number": "abc!23456"}, {"bank": ""}, {"holder": " "}, {"kind": "khac"},
                {"bank": "NH 0000111122223"}):
        r = box.post("/api/rq/accounts", json={"bank": "NH", "number": "0000555566667", "holder": "X", "kind": "company", **bad})
        assert r.status_code == 400, bad
    r = box.post("/api/rq/accounts", json={"bank": "ngân hàng thử CTY1", "number": "0000 1111 22223", "holder": "X", "kind": "company"})
    assert r.status_code == 400 and NUM["cty1"] not in r.text                       # trùng (bỏ dấu cách), lỗi không lộ số
    body = {"bank": "NH mới", "number": NUM["cty1"], "holder": "Chủ mới", "kind": "company", "rev": 1}
    for u in ("sale1", "kt1", "gd1"):                                                # kế toán, BGĐ mặc định không có quyền Quản lý đề xuất
        login(box, u)
        assert [box.get("/api/rq/accounts").status_code, box.get(f"/api/rq/accounts/{i}").status_code,
                box.post("/api/rq/accounts", json=body).status_code, box.post(f"/api/rq/accounts/{i}", json=body).status_code,
                box.post(f"/api/rq/accounts/{i}/state", json={"action": "close", "rev": 1}).status_code] == [403] * 5
    login(box, "ql")
    assert box.post(f"/api/rq/accounts/{i}", json=body).status_code == 200
    assert box.post(f"/api/rq/accounts/{i}", json=body).status_code == 409           # rev cũ
    log = box.get(f"/api/rq/accounts/{i}").json()["log"]
    assert [x["action"] for x in log] == ["create", "edit"] and NUM["cty1"] not in json.dumps(log)
    box.cookies.clear()
    assert box.get("/api/rq/accounts").status_code == 401


def test_so_tai_khoan_khong_lo_ra_ngoai(box, caplog):
    """Người không quản lý, trợ lý ảo (SQL), thông báo, nhật ký: không nơi nào có số nguồn chi đầy đủ."""
    _on(box)
    rid = _send(box, "Có", "5000000", box.ids["cty1"]).json()["id"]
    seen = [box.get("/api/rq?box=all").text, box.get(f"/api/rq/{rid}").text]
    for u in ("hc1", "ql"):
        login(box, u)
        seen += [box.get("/api/rq?box=all").text, box.get(f"/api/rq/{rid}").text, box.get("/api/rq/accounts").text if u == "ql" else ""]
    seen.append(caplog.text)
    with db.cursor() as con:                                                          # mọi bảng trừ meta (trợ lý ảo bị chặn đọc meta)
        for t in [r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'") if r["name"] != "meta"]:
            seen.append(json.dumps([dict(r) for r in con.execute(f'SELECT * FROM "{t}"')], ensure_ascii=False, default=str))
    assert not [n for n in NUM.values() if any(n in s for s in seen)]
    assert "error" in ai.t_sql("SELECT value FROM meta WHERE key='rq_accounts'")
    assert "•••• 2223" in seen[1]


# ---------------------------------------------------------------- R1.2 quy tắc nguồn chi
@pytest.mark.parametrize("vat,amount,ok", [
    ("Có", 1999999, ("cty1", "cty2")), ("Có", 2000000, ("cty1", "cty2")), ("Có", 2000001, ("cty1", "cty2")),
    ("Không", 1999999, ("a",)), ("Không", 2000000, ("a",)), ("Không", 2000001, ("b",))])
def test_ma_tran_vat_nguong(box, vat, amount, ok):
    _on(box)
    for k, i in box.ids.items():
        n = _n("SELECT COUNT(*) n FROM rq_requests")
        r = _send(box, vat, str(amount), i)
        assert r.status_code == (200 if k in ok else 400), (vat, amount, k, r.text)
        if k in ok:
            x = request._get(r.json()["id"])
            assert x["amount"] == amount and x["_data"]["tk_chi"] == i and x["_data"]["vat"] == vat and x["status"] == "pending"
        else:
            assert "không đúng quy tắc" in r.json()["detail"] and _n("SELECT COUNT(*) n FROM rq_requests") == n     # không để lại dòng nào
    for bad in ("Tiền mặt", "999", "0", "-1", None):                                  # tiền mặt / mã lạ không lách được quy tắc
        assert _send(box, vat, str(amount), bad).status_code == 400
    assert _send(box, None, str(amount), box.ids[ok[0]]).status_code == 400
    assert _send(box, "co", str(amount), box.ids[ok[0]]).status_code == 400


def test_nguong_cau_hinh_duoc(box):
    _on(box, limit=5000000)
    assert _send(box, "Không", "5000000", box.ids["a"]).status_code == 200
    assert _send(box, "Không", "5000001", box.ids["a"]).status_code == 400
    assert _send(box, "Không", "5000001", box.ids["b"]).status_code == 200


def test_khong_tu_bat_va_mau_cu_van_dung_tien_mat(box):
    assert not [g["code"] for g in request.groups(all_=True) if g["cfg"].get("pay")]
    old = _data(None, "3000000", "Tiền mặt")
    login(box, "sale1")
    send = lambda grp: box.post("/api/rq", json={"grp": grp, "title": "x", "submit": True, "picks": {"3": ["kt2"]}, "data": old})  # noqa: E731
    assert send("tt_noi_bo").status_code == 200                                        # chưa bật: như trước
    _on(box)
    assert [g["code"] for g in request.groups(all_=True) if g["cfg"].get("pay")] == ["tt_noi_bo"]
    login(box, "sale1")
    assert send("tt_noi_bo").status_code == 400 and send("tt_khach").status_code == 200


def test_cau_hinh_sai_bi_chan(box):
    i, g = box.ids, _cfg(box)
    for pay in ({"a": i["a"], "b": i["a"]}, {"company": [i["a"]]}, {"a": i["cty1"]}, {"company": [99]}, {"amount": "noi_dung"}, {"limit": "2tr"},
                {"limit": 0}, {"limit": -5}):
        assert box.post("/api/rq/groups/tt_noi_bo", json=_cfg(box, **pay)).status_code == 400, pay
    tk = next(f for f in _grp(box)["fields"] if f["key"] == "tk_chi")
    assert box.post("/api/rq/groups/tt_noi_bo", json={**g, "fields": [f for f in g["fields"] if f["type"] != "vat"]}).status_code == 400
    assert box.post("/api/rq/groups/tt_noi_bo", json={**g, "fields": [{**f, "key": "src2"} if f["type"] == "account" else f for f in g["fields"]] + [tk]}).status_code == 400
    assert box.post("/api/rq/groups/tt_noi_bo", json={**g, "cfg": {**g["cfg"], "pay": None}}).status_code == 400    # tắt mà còn ô đặc biệt
    login(box, "kt1")
    assert box.post("/api/rq/groups/tt_noi_bo", json=g).status_code == 403


def test_thieu_cau_hinh_luu_nhap_duoc_khong_gui_duoc(box):
    _on(box, b=None)
    assert _send(box, "Không", "9000000", box.ids["a"], submit=True).status_code == 400
    r = _send(box, "Không", "9000000", None, submit=False)
    assert r.status_code == 200
    r = box.post(f"/api/rq/{r.json()['id']}/submit", json={})
    assert r.status_code == 400 and "Chưa cấu hình" in r.json()["detail"]
    assert _send(box, "Không", "2000000", box.ids["a"]).status_code == 200            # nhánh đủ cấu hình vẫn gửi được
    _on(box, company=[], a=None, b=None)
    login(box, "sale1")
    g = next(g for g in box.get("/api/rq").json()["groups"] if g["code"] == "tt_noi_bo")
    assert "nguồn chi" in g["gap"]


def test_doi_vat_so_tien_bo_nguon_sai(box):
    _on(box)
    i = box.ids
    rid = _send(box, "Không", "1999999", i["a"], submit=False).json()["id"]
    edit = lambda **d: box.post(f"/api/rq/{rid}/edit", json={"data": _data(**d)})      # noqa: E731
    for vat, amount, src, left in (("Không", "2000001", i["a"], None), ("Không", "2000001", i["b"], i["b"]), ("Có", "2000001", i["b"], None),
                                   ("Có", "2000001", i["cty2"], i["cty2"]), ("Không", "2000000", i["cty2"], None)):
        assert edit(vat=vat, amount=amount, src=src).status_code == 200
        assert request._get(rid)["_data"].get("tk_chi") == left


def test_tai_khoan_ngung_dung(box):
    _on(box)
    i = box.ids
    pend = _send(box, "Có", "5000000", i["cty1"]).json()["id"]
    ret = _send(box, "Có", "5000000", i["cty1"]).json()["id"]
    draft = _send(box, "Có", "5000000", i["cty1"], submit=False).json()["id"]
    assert _decide(box, "hc1", ret, "return").status_code == 200
    login(box, "ql")
    r = box.post(f"/api/rq/accounts/{i['cty1']}/state", json={"action": "close", "rev": 1})
    assert r.status_code == 200 and len(r.json()["used"]) == 1                         # báo mẫu đang dùng tài khoản
    r = _send(box, "Có", "5000000", i["cty1"])
    assert r.status_code == 400 and "ngừng dùng" in r.json()["detail"]
    for rid in (draft, ret):
        r = box.post(f"/api/rq/{rid}/submit", json={})
        assert r.status_code == 400 and "ngừng dùng" in r.json()["detail"]
    d = box.get(f"/api/rq/{pend}").json()                                              # phiếu cũ: còn tên tài khoản, vẫn duyệt được
    assert d["source"] == {"id": i["cty1"], "text": f"Ngân hàng thử cty1 •••• {NUM['cty1'][-4:]}", "off": True}
    assert _decide(box, "hc1", pend, "approve").status_code == 200
    login(box, "sale1")
    assert box.post(f"/api/rq/{ret}/edit", json={"data": _data("Có", "5000000", i["cty2"]), "submit": True}).status_code == 200


# ---------------------------------------------------------------- R1.3 số tiền, lịch sử, bản chụp, chứng từ
def test_so_tien_vnd():
    p = request_pay.parse_vnd
    assert [p(x) for x in ("2000000", "2.000.000", "2,000,000", "2.000.000 đ", 2000000, 2000000.0, " 1.999 ")] == [2000000] * 6 + [1999]
    for x in ("1999999.999", "1999999.5", 1999999.999, "2tr", "0", 0, "-5", -5, "1.5", "2.00.000", "2.000,000", "02000000", "1e6", "٢٠٠٠", True,
              float("nan"), "9" * 20, "", None, [2000000]):
        assert p(x) is None, x


def test_so_tien_mo_ho_bi_chan_qua_api(box):
    """Áp cho ô số tiền của mọi nhóm thanh toán, kể cả chưa bật quy tắc; ô số / tiền khác giữ cách đọc cũ."""
    for x in ("1999999.999", 1999999.999, "0", "-5000000", "1999999.5", "2tr"):
        assert _send(box, None, x, "Tiền mặt").status_code == 400, x
        assert _send(box, None, x, "Tiền mặt", submit=False).status_code == 400, x
    login(box, "sale1")
    r = box.post("/api/rq", json={"grp": "duyet_gia", "title": "x", "submit": True, "data": {"san_pham": "SP", "gia_cu": "0", "gia_moi": "1500.5", "ly_do": "x"}})
    assert r.status_code == 200 and request._get(r.json()["id"])["_data"]["gia_moi"] == 1500.5


def test_o_tien_dat_truoc_khong_lam_sai_nguong(box):
    """Thêm ô Tổng công nợ đứng trước: ngưỡng và số tiền của phiếu vẫn theo ô Số tiền đề nghị."""
    g = _cfg(box)
    g["fields"].insert(0, {"key": "cong_no", "label": "Tổng công nợ", "type": "money", "req": True})
    assert box.post("/api/rq/groups/tt_noi_bo", json=g).status_code == 200
    r = _send(box, "Không", "2000000", box.ids["a"], cong_no="90000000")
    assert r.status_code == 200 and request._get(r.json()["id"])["amount"] == 2000000


def test_tra_lai_sua_gui_lai_co_lich_su(box):
    _on(box)
    i = box.ids
    rid = _send(box, "Không", "1999999", i["a"]).json()["id"]
    login(box, "sale1")
    assert box.post(f"/api/rq/{rid}/edit", json={"data": _data("Có", "1", i["cty1"])}).status_code == 400        # đang chờ duyệt: không sửa
    assert _decide(box, "hc1", rid, "return").status_code == 200
    login(box, "sale1")
    new = _data("Không", "50000000", i["a"], stk="Ngân hàng thử 1112223334")
    assert box.post(f"/api/rq/{rid}/edit", json={"data": new, "submit": True}).status_code == 400                # giữ A cho 50 triệu
    x = request._get(rid)
    assert x["status"] == "returned" and x["amount"] == 1999999                                                   # lỗi thì không ghi dở
    assert box.post(f"/api/rq/{rid}/edit", json={"data": {**new, "tk_chi": i["b"]}, "submit": True}).status_code == 200
    ch = {c["k"]: c for h in box.get(f"/api/rq/{rid}").json()["changes"] for c in h["items"]}
    assert (ch["so_tien"]["o"], ch["so_tien"]["n"]) == ("1.999.999 đ", "50.000.000 đ")
    assert ch["tk_chi"]["o"].endswith(NUM["a"][-4:]) and ch["tk_chi"]["n"].endswith(NUM["b"][-4:])
    assert "9998887776" in ch["stk"]["o"]                                              # người tạo xem đủ giá trị mình nhập
    login(box, "hc1")
    d = box.get(f"/api/rq/{rid}").json()
    ch = {c["k"]: c for h in d["changes"] for c in h["items"]}
    assert "9998887776" not in json.dumps(ch) and ch["stk"]["o"].endswith("7776")      # người duyệt: số cũ đã che
    assert len(d["rounds"]) == 1 and d["rounds"][0]["amount"] == 1999999 and d["rounds"][0]["source"].endswith(NUM["a"][-4:])
    assert [s["name"] for s in d["rounds"][0]["flow"]][0] == "Người kiểm soát"
    login(box, "mkt1")
    assert box.get(f"/api/rq/{rid}").status_code == 403


def test_phieu_cu_hien_theo_mau_luc_gui(box):
    """Cả phiếu gửi trước khi có bản chụp (dữ liệu cũ) lẫn phiếu mới: đổi mẫu không mất ô, không đổi luồng."""
    login(box, "sale1")
    old = box.post("/api/rq", json={"grp": "tt_noi_bo", "title": "Cũ", "submit": True, "picks": {"3": ["kt2"]}, "data": _data(None, "3000000", "Tiền mặt")}).json()["id"]
    with db.cursor() as con:                                                          # giả lập DB trước R1
        con.execute("DELETE FROM rq_rounds")
        con.execute("DELETE FROM rq_versions")
    _on(box)
    new = _send(box, "Có", "3000000", box.ids["cty1"]).json()["id"]
    g = _grp(box)
    r = box.post("/api/rq/groups/tt_noi_bo", json={**g, "fields": [{"label": "Nội dung", "type": "textarea"}], "cfg": {**g["cfg"], "pay": None},
                                                    "flow": [{"name": "Khác", "who": {"type": "mgr"}, "rule": "any", "hours": 0}]})
    assert r.status_code == 200, r.text
    login(box, "sale1")
    a, b = box.get(f"/api/rq/{old}").json(), box.get(f"/api/rq/{new}").json()
    assert {f["key"]: f["type"] for f in a["fields"]}["tk_chi"] == "select" and a["data"]["tk_chi"] == "Tiền mặt" and a["ver"] == 1
    assert {f["key"]: f["type"] for f in b["fields"]}["tk_chi"] == "account" and b["ver"] == 2 and b["source"]["text"].endswith("2223")
    assert len(a["flow"]) == len(b["flow"]) == 6
    assert _decide(box, "hc1", old, "approve").status_code == 200


def test_chung_tu_theo_quyen_va_trang_thai_go(box):
    rid = _send(box, None, "3000000", "Tiền mặt").json()["id"]
    f = box.post(f"/api/rq/{rid}/files", json={"mime": "image/jpeg", "data": JPG, "name": "a.jpg"}).json()
    d = box.get(f"/api/rq/{rid}").json()["files"][0]
    fid = db.one("SELECT file_id FROM rq_files WHERE id=?", (f["id"],))["file_id"]
    assert d["url"] == f["url"] == f"/api/rq/{rid}/files/{f['id']}/raw" and fid not in json.dumps(d)      # không lộ mã file dùng chung
    r = box.get(f["url"])
    assert r.status_code == 200 and r.content == base64.b64decode(JPG) and "no-store" in r.headers["cache-control"]
    other = _send(box, None, "3000000", "Tiền mặt").json()["id"]
    assert box.get(f"/api/rq/{other}/files/{f['id']}/raw").status_code == 404          # ghép mã phiếu khác
    for u, code in (("hc1", 200), ("gd1", 200), ("mkt1", 403)):
        login(box, u)
        assert box.get(f["url"]).status_code == code, u
    login(box, "sale1")
    assert box.post(f"/api/rq/{rid}/files/{f['id']}/remove", json={}).status_code == 200
    for u in ("sale1", "ql"):
        login(box, u)
        assert box.get(f["url"]).status_code == 404


# ---------------------------------------------------------------- R1.4 nháp, xuất bản, sao chép, xem trước
def test_nhap_xuat_ban_va_quay_lai(box):
    g = _cfg(box)
    assert box.post("/api/rq/groups/tt_noi_bo/publish", json={}).status_code == 400
    assert box.post("/api/rq/groups/tt_noi_bo/draft", json=g).json()["rev"] == 1
    assert not request.group("tt_noi_bo")["cfg"].get("pay") and _grp(box)["draft"]["cfg"]["pay"]["on"]      # nháp chưa ảnh hưởng mẫu đang dùng
    assert box.post("/api/rq/groups/tt_noi_bo/draft", json=g).status_code == 409                              # người khác vừa lưu nháp
    assert box.post("/api/rq/groups/tt_noi_bo/publish", json={"rev": 1, "note": "Bật quy tắc"}).json()["no"] == 2
    assert request.group("tt_noi_bo")["cfg"]["pay"]["on"] and "draft" not in _grp(box)
    v = box.get("/api/rq/groups/tt_noi_bo/versions").json()["items"]
    assert [(x["no"], x["current"], x["pay"]) for x in v] == [(2, True, True), (1, False, False)] and v[0]["note"] == "Bật quy tắc"
    assert box.post(f"/api/rq/groups/tt_noi_bo/versions/{v[1]['id']}/draft", json={}).status_code == 200      # quay lại bản 1
    assert box.post("/api/rq/groups/tt_noi_bo/publish", json={"rev": 1}).json()["no"] == 3
    assert not request.group("tt_noi_bo")["cfg"].get("pay")
    assert next(f for f in request.group("tt_noi_bo")["fields"] if f["key"] == "tk_chi")["type"] == "select"


def test_nhap_cu_khong_de_ban_moi(box):
    assert box.post("/api/rq/groups/tt_noi_bo/draft", json=_cfg(box)).status_code == 200
    g = _grp(box)
    assert box.post("/api/rq/groups/tt_noi_bo", json={**g, "descr": "Người khác vừa sửa"}).status_code == 200
    assert _grp(box)["draft"]["stale"] is True
    assert box.post("/api/rq/groups/tt_noi_bo/publish", json={"rev": 1}).status_code == 409
    assert request.group("tt_noi_bo")["descr"] == "Người khác vừa sửa"
    assert box.post("/api/rq/groups/tt_noi_bo/draft", json={"discard": True, "rev": 1}).json()["rev"] == 0


def test_sao_chep_mau_va_quyen(box):
    code = box.post("/api/rq/groups/mua_hang/copy", json={}).json()["code"]
    a, b = request.group("mua_hang"), request.group(code)
    assert b["active"] == 0 and b["name"].endswith("(bản sao)") and (a["fields"], a["flow"], a["cfg"]) == (b["fields"], b["flow"], b["cfg"])
    r = box.post("/api/rq/groups", json={"name": "Mẫu mới", "closed": True, "fields": [{"label": "A"}], "flow": b["flow"]})
    assert request.group(r.json()["code"])["active"] == 0
    login(box, "sale1")
    for p in ("groups/mua_hang/copy", "groups/mua_hang/draft", "groups/mua_hang/publish", "preview", "groups/mua_hang/versions/1/draft"):
        assert box.post("/api/rq/" + p, json={}).status_code == 403, p
    assert box.get("/api/rq/groups/mua_hang/versions").status_code == 403
    assert all("draft" not in g and "ver" not in g for g in box.get("/api/rq").json()["groups"])


def test_xem_truoc(box):
    d = box.post("/api/rq/preview", json={**_cfg(box), "as": "sale1"}).json()
    assert d["as"] == "sale1" and d["can_create"] and [s["name"] for s in d["chain"]][0] == "Người kiểm soát"
    last = {k: NUM[k][-4:] for k in NUM}
    got = [(r["vat"], r["amount"], [s[-4:] for s in r["src"]]) for r in d["pay"]["rows"]]
    assert got == [("Có", n, [last["cty1"], last["cty2"]]) for n in (1999999, 2000000, 2000001)] + \
        [("Không", 1999999, [last["a"]]), ("Không", 2000000, [last["a"]]), ("Không", 2000001, [last["b"]])]
    assert not request.group("tt_noi_bo")["cfg"].get("pay")                             # xem trước không ghi gì
