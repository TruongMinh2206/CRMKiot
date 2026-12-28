"""Quy trình chia bước theo loại phiếu, ô nhập kiểu chọn / số tiền / ngày, nhãn phòng tham gia. API qua HTTP. Dữ liệu giả."""
import copy
import json

import pytest

from app import db, workflow
from conftest import add_user, login
from test_wf_handoff_ui import node
from test_wf_kanban import khoi, node_chay
from test_workflow import _people, _photo, _t

W = "/api/wf"
TT, CD = "thuong_thu", "tt_chiendich"
LOAI = {"tien": "Tiền", "no": "Trừ vào công nợ", "qua": "Quà tặng", "cd": "Chiến dịch"}


def mau_thu():
    """Quy trình thử chia bước theo 4 loại phiếu, dựng thẳng vào dữ liệu tạm."""
    b = workflow._s
    steps = [b("Nhập", "", "creator", 8), b("Kế toán duyệt", "", "KT", 8, "approve", id="s2", only=["tien", "qua"]),
             b("Duyệt đối trừ", "", "KT", 24, "approve", id="s11", only=["no"]), b("Kiểm tra", "", "KT", 0, id="s12", only=["cd"]),
             b("BGĐ duyệt", "", "BGD", 8, "approve", id="s3", only=["tien", "no", "qua"]), b("BGĐ xem", "", "BGD", 0, "approve", id="s13", only=["cd"]),
             b("Chi tiền", "", "BGD", 8, id="s4", files={"label": "Ảnh bill", "min": 1}, only=["tien", "qua"]),
             b("Đối trừ", "", "KT", 8, id="s5", check="Đã trừ", files={"label": "Ảnh đối trừ", "min": 1}, only=["no"]),
             b("Trừ nợ", "", "KT", 0, id="s6", only=["cd"]), b("Vào tiền", "", "KT", 8, id="s7", only=["tien"]),
             b("Vào sổ", "", "KT", 0, id="s15", only=["qua"]), b("Nghiệm thu", "", "creator", 0, id="s8", only=["qua"]),
             b("Kiểm lần 2", "", "KT", 8, id="s9", only=["tien", "no", "qua"]), b("Kiểm lại", "", "KT", 0, id="s14", only=["cd"]),
             b("BGĐ chốt", "", "BGD", 8, "approve", id="s10", only=["tien", "no", "qua"])]
    steps[0]["id"] = "s1"
    F = [{**workflow._F("kind", "Hình thức trả", "choice"), "split": True, "opts": workflow._opts(**LOAI)}, workflow._F("content", "Nội dung"),
         workflow._F("amount", "Số tiền", "money", False)]
    js = json.dumps(steps)
    with db.cursor() as con:
        con.execute("""INSERT OR IGNORE INTO wf_templates(code,name,grp,prefix,ver,steps,vers,cfg,active,position) VALUES(?,'Thưởng thử','Thử','THU',1,?,?,?,1,99)""",
                    (TT, js, json.dumps({"1": steps}), json.dumps({"fields": F})))


def tao(c, kind="qua", tpl=TT, ok=200, **f):
    mau_thu()
    r = c.post(f"{W}/tickets", json={"tpl": tpl, "title": "Khách mẫu", "fields": {"kind": LOAI.get(kind, kind), "content": "Thưởng quý", **f}})
    assert r.status_code == ok, r.text
    return r.json()["id"] if ok == 200 else r.json()["detail"]


def qua(c, tid, to="next", ok=200, **b):
    r = c.post(f"{W}/tickets/{tid}/move", json={"to": to, "rev": _t(tid)["rev"], "checked": True, **b})
    assert r.status_code == ok, r.text
    return r.json()


def xem(c, tid):
    return c.get(f"{W}/tickets/{tid}").json()


def bang(c, tpl=TT):
    r = c.get(f"{W}/board", params={"tpl": tpl})
    assert r.status_code == 200, r.text
    return r.json()


def mau(code):
    return workflow.template(code)


def luu(c, code, steps=None, fields=None, **b):
    t = mau(code)
    return c.post(f"{W}/templates/{code}", json={"ver": t["ver"], "steps": t["steps"] if steps is None else steps,
                                                 "cfg": {"fields": t["fields"] if fields is None else fields}, **b})


def dau(client):
    _people()
    mau_thu()
    add_user("tm", role="kho", dept="TM", display_name="Thu mua")
    return login(client, "sale1")


# ---- Phiếu chỉ đi qua các bước của loại mình chọn ----
@pytest.mark.parametrize("kind,n", [("tien", 7), ("no", 6), ("qua", 8), ("cd", 5)])
def test_moi_loai_di_dung_so_buoc(client, kind, n):
    dau(client)
    tid = tao(client, kind)
    t = xem(client, tid)
    assert len(t["steps"]) == n and t["step"] == 1 and t["fields"]["kind"] == LOAI[kind]     # tạo đủ thông tin là xong bước 1
    login(client, "admin", "admin-test")
    for _ in range(n - 1):
        qua(client, tid, skip_files=True)
    assert _t(tid)["status"] == "done"
    r = client.get(f"{W}/report", params={"tpl": TT}).json()
    assert r["totals"]["done"] == 1 and r["totals"]["avg_done_n"] == 1                       # lịch sử khớp đường đi của loại này


# ---- Trả thưởng: 4 quy trình riêng như Base ----
O_NHAP = {"tt_quatang": {}, "tt_tien": {"customer": "A", "form": "Bank", "amount": "1000000", "debt": "0", "net": "1000000"},
          "tt_congno": {"customer": "A", "form": "Đối trừ", "amount": "1000000", "debt": "5000000", "cut": "1000000", "left": "4000000"},
          "tt_chiendich": {"content": "Thưởng", "pay": "500000"}}


@pytest.mark.parametrize("code,gio", [("tt_quatang", [8, 8, 8, 8, 0, 0, 8, 8]), ("tt_tien", [8] * 7), ("tt_congno", [8, 24, 8, 8, 8, 8]), ("tt_chiendich", [0] * 5)])
def test_tra_thuong_tung_quy_trinh_rieng(client, code, gio):
    dau(client)
    f = O_NHAP[code]
    moi = lambda f: client.post(f"{W}/tickets", json={"tpl": code, "title": "Khách mẫu", "fields": f})  # noqa: E731
    for k in f:                                                       # ô nào trên Base bắt buộc thì ở đây cũng bắt buộc
        assert moi({**f, k: ""}).status_code == 400, k
    r = moi(f)
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    assert [s["hours"] for s in xem(client, tid)["steps"]] == gio
    login(client, "admin", "admin-test")
    while _t(tid)["status"] == "open":
        qua(client, tid, skip_files=True)


def test_chua_chon_hinh_thuc_thi_khong_tao_duoc(client):
    dau(client)
    r = client.post(f"{W}/tickets", json={"tpl": TT, "title": "Khách", "fields": {"content": "x"}})
    assert r.status_code == 400 and "Hình thức trả" in r.json()["detail"]
    assert "Hình thức trả" in tao(client, "Loại lạ", ok=400)


def test_anh_bat_buoc_tinh_dung_buoc_cua_loai(client):
    """Bill là bước thứ 4 của trả tiền; ở trả bằng công nợ bước thứ 4 là đối trừ, đòi ảnh đối trừ."""
    dau(client)
    a, b = tao(client, "tien"), tao(client, "no")
    login(client, "admin", "admin-test")
    for t in (a, b):
        qua(client, t)
        qua(client, t)
        assert _t(t)["step"] == 3
        r = client.post(f"{W}/tickets/{t}/move", json={"to": "next", "rev": _t(t)["rev"], "checked": True})
        assert r.status_code == 400 and ("bill" if t == a else "đối trừ") in r.json()["detail"]
    assert _photo(client, a, "admin", "admin-test").status_code == 200
    qua(client, a)
    assert xem(client, a)["steps"][_t(a)["step"]]["id"] == "s7"


def test_bang_va_bao_cao_xep_phieu_dung_cot(client):
    dau(client)
    a, b = tao(client, "tien"), tao(client, "no")                     # cùng ở vị trí 1 nhưng khác bước
    login(client, "admin", "admin-test")
    d = bang(client)
    col = {t["id"]: (t["path"][t["step"]] if t.get("path") else t["step"]) for t in d["tickets"]}
    assert [d["steps"][col[x]]["id"] for x in (a, b)] == ["s2", "s11"]
    S = client.get(f"{W}/report", params={"tpl": TT}).json()["steps"]
    assert [s["open"] for s in S][:3] == [0, 1, 1] and sum(s["open"] for s in S) == 2
    qua(client, b)
    qua(client, b)
    tp = next(t for t in client.get(W).json()["templates"] if t["code"] == TT)
    assert tp["open"] == 2 and tp["jam"]["name"] in ("Kế toán duyệt", "Đối trừ")


def test_tra_lai_ve_dung_buoc(client):
    dau(client)
    tid = tao(client, "no")
    login(client, "admin", "admin-test")
    qua(client, tid)
    qua(client, tid)
    qua(client, tid, 1, note="Thiếu ảnh")
    assert xem(client, tid)["steps"][_t(tid)["step"]]["id"] == "s11"


def test_doi_hinh_thuc_khi_chua_khac_buoc(client):
    dau(client)
    a, b = tao(client, "qua"), tao(client, "no")
    sua = lambda t, k: client.post(f"{W}/tickets/{t}/edit", json={"rev": _t(t)["rev"], "title": "Khách mẫu", "fields": {"kind": LOAI[k]}})  # noqa: E731
    assert sua(a, "tien").status_code == 200                          # mới tới Kế toán chi duyệt: hai loại vẫn giống nhau
    t = xem(client, a)
    assert len(t["steps"]) == 7 and t["step"] == 1
    r = sua(b, "tien")                                                # đối trừ công nợ có bước duyệt riêng, không đổi ngang được
    assert r.status_code == 400 and "tạo phiếu mới" in r.json()["detail"].lower()
    assert xem(client, b)["fields"]["kind"] == LOAI["no"]


def test_doi_hinh_thuc_khong_lech_anh_da_tai(client):
    """Phiếu bị trả về bước đầu nhưng đã đi qua bước riêng: đổi loại sẽ làm lệch ảnh và lịch sử nên không cho."""
    dau(client)
    tid = tao(client, "tien")
    login(client, "admin", "admin-test")
    for _ in range(3):
        qua(client, tid, skip_files=True)
    qua(client, tid, 1, note="Xem lại")
    r = client.post(f"{W}/tickets/{tid}/edit", json={"rev": _t(tid)["rev"], "title": "Khách mẫu", "fields": {"kind": LOAI["qua"]}})
    assert r.status_code == 400


def test_doi_ten_lua_chon_khong_lam_lech_phieu_dang_chay(admin):
    tid = tao(admin, "qua")
    fs = copy.deepcopy(mau(TT)["fields"])
    fs[0]["opts"][2]["name"] = "Hiện vật"
    assert luu(admin, TT, fields=fs).status_code == 200
    r = admin.post(f"{W}/tickets/{tid}/edit", json={"rev": _t(tid)["rev"], "title": "Khách mẫu", "fields": {"content": "Sửa"}})
    assert r.status_code == 200, r.text
    assert len(xem(admin, tid)["steps"]) == 8 and bang(admin)["tickets"][0]["kind"] == "qua"


# ---- Ô nhập ----
def test_so_tien_va_ngay(client, admin):
    assert "1.500.000" in tao(admin, "tien", amount="1,5 triệu", ok=400)
    assert "1.500.000" in tao(admin, "tien", amount="1.5", ok=400)    # không đoán 1,5 thành 15 đồng
    assert xem(admin, tao(admin, "tien", amount="1500000 đ"))["fields"]["amount"] == "1.500.000"
    code = admin.post(f"{W}/templates", json={"name": "Mượn xe", "grp": "Thử", "prefix": "MX"}).json()["code"]
    assert luu(admin, code, fields=[{"key": "ngay", "label": "Ngày mượn", "type": "date", "req": True}]).status_code == 200
    moi = lambda v: admin.post(f"{W}/tickets", json={"tpl": code, "title": "Xe", "fields": {"ngay": v}})  # noqa: E731
    assert moi("2026-02-30").status_code == 400 and moi("mai").status_code == 400
    a, b = moi("2026-12-28").json()["id"], moi("05/01/2027").json()["id"]
    assert [xem(admin, x)["fields"]["ngay"] for x in (a, b)] == ["28/12/2026", "05/01/2027"]


def test_gia_tri_cu_khong_bi_bat_loi_khi_sua_o_khac(admin):
    """Ô chữ đổi thành ô số tiền: phiếu cũ ghi "2 triệu" vẫn sửa được tên phiếu."""
    code = admin.post(f"{W}/templates", json={"name": "Tạm ứng", "grp": "Thử", "prefix": "TU"}).json()["code"]
    luu(admin, code, fields=[{"key": "tien", "label": "Số tiền", "type": "text", "req": True}])
    tid = admin.post(f"{W}/tickets", json={"tpl": code, "title": "A", "fields": {"tien": "2 triệu"}}).json()["id"]
    luu(admin, code, fields=[{"key": "tien", "label": "Số tiền", "type": "money", "req": True}])
    sua = lambda v: admin.post(f"{W}/tickets/{tid}/edit", json={"rev": _t(tid)["rev"], "title": "B", "fields": {"tien": v}})  # noqa: E731
    assert sua("2 triệu").status_code == 200 and sua("3 triệu").status_code == 400


# ---- Người quản trị tự chia bước ----
O = {"key": "loai", "label": "Loại", "type": "choice", "req": False, "split": True, "opts": [{"id": "a", "name": "Gấp"}, {"id": "b", "name": "Thường"}]}


def buoc(name, **x):
    return {"name": name, "mode": "do", "who": {"type": "dept", "value": "KHO"}, "hours": 1, **x}


def moi_qt(admin, steps, fields=None):
    code = admin.post(f"{W}/templates", json={"name": "Chia thử", "grp": "Thử", "prefix": "CT"}).json()["code"]
    return code, luu(admin, code, steps, fields or [O])


def test_quan_tri_chia_buoc_theo_loai(admin):
    code, r = moi_qt(admin, [buoc("Một"), buoc("Hai", only=["a"]), buoc("Ba", only=["a", "b"]), buoc("Bốn", only=["b", "la"])])
    assert r.status_code == 200, r.text
    tp = mau(code)
    assert [s.get("only") for s in tp["steps"]] == [None, ["a"], None, ["b"]]      # đủ mọi loại thì không cần ghi; loại lạ bị bỏ
    assert tp["fields"][0]["req"] is True                                            # ô chia bước luôn phải chọn
    tid = admin.post(f"{W}/tickets", json={"tpl": code, "title": "x", "fields": {"loai": "Thường"}}).json()["id"]
    assert [s["name"] for s in xem(admin, tid)["steps"]] == ["Một", "Ba", "Bốn"]
    # đổi cài đặt sau đó: phiếu đang chạy giữ đường đi cũ
    st = mau(code)["steps"]
    st[2]["only"] = ["a"]
    assert luu(admin, code, st).status_code == 200
    assert [s["name"] for s in xem(admin, tid)["steps"]] == ["Một", "Ba", "Bốn"]


@pytest.mark.parametrize("steps,chu", [
    ([buoc("Một", only=["a"]), buoc("Hai", only=["a"])], "Thường"),                                              # một loại không còn bước nào
    ([buoc("Một"), buoc("Hai", only=["la"])], "chưa chọn loại"),                                                  # bước không thuộc loại nào
    ([buoc("Một"), buoc("Chọn", pick=True, only=["a"]), buoc("Làm", who={"type": "pick", "depts": ["KHO"]})], "Thường"),   # loại b mất bước chọn người
])
def test_chia_buoc_sai_thi_khong_luu(admin, steps, chu):
    r = moi_qt(admin, steps)[1]
    assert r.status_code == 400 and chu in r.json()["detail"]


def test_o_chon_sai_thi_khong_luu(admin):
    dung = [buoc("Một")]
    for opts in ([], [{"id": "a", "name": "Gấp"}], [{"id": "a", "name": "Gấp"}, {"id": "b", "name": "gấp"}]):
        assert luu(admin, "muontra", dung, [{**O, "opts": opts}]).status_code == 400, opts
    assert luu(admin, "muontra", dung, [O, {**O, "key": "l2", "label": "Loại 2"}]).status_code == 400          # chỉ một ô chia bước
    assert luu(admin, "xld", None, [O]).status_code == 400                                                       # Xử lý đơn tự tạo từ KiotViet


def test_nguoi_duoc_chon_xet_theo_tung_loai(admin):
    chon = {"type": "pick", "depts": ["MKT"]}
    code, r = moi_qt(admin, [buoc("Một"), buoc("Chọn", pick=True), buoc("Riêng", only=["a"]), buoc("Làm", who=chon, only=["b"])])
    assert r.status_code == 200, r.text                                              # loại b: Chọn đứng ngay trước Làm
    assert next(t for t in admin.get(W).json()["templates"] if t["code"] == code)["depts"] == ["KHO", "MKT"]
    assert luu(admin, "muontra", [buoc("Một"), buoc("Làm", who=chon)]).status_code == 400


def test_phieu_ban_cu_khong_doi_sang_loai_moi_them(admin):
    code, _ = moi_qt(admin, [buoc("Một"), buoc("Hai", only=["a"]), buoc("Ba")])
    tid = admin.post(f"{W}/tickets", json={"tpl": code, "title": "x", "fields": {"loai": "Gấp"}}).json()["id"]
    moi = {**O, "opts": [*O["opts"], {"id": "c", "name": "Mới"}]}
    st = [*mau(code)["steps"], buoc("Riêng loại mới", only=["c"])]
    assert luu(admin, code, st, [moi]).status_code == 200
    r = admin.post(f"{W}/tickets/{tid}/edit", json={"title": "x", "rev": _t(tid)["rev"], "fields": {"loai": "Mới"}})
    assert r.status_code == 400 and len(xem(admin, tid)["steps"]) == 3


def test_bo_o_chia_buoc_thi_moi_buoc_chay_cho_moi_phieu(admin):
    code, _ = moi_qt(admin, [buoc("Một"), buoc("Hai", only=["a"])])
    assert admin.post(f"{W}/templates/{code}", json={"cfg": {"fields": []}}).status_code == 200
    assert all("only" not in s for s in mau(code)["steps"])


def test_nut_ket_qua_khac_ve_buoc_gan_nhat_cua_loai(admin):
    code, r = moi_qt(admin, [buoc("Một"), buoc("Hai", only=["a"]), buoc("Ba", alt={"label": "Hỏng", "to": 1})])
    assert r.status_code == 200, r.text
    tid = admin.post(f"{W}/tickets", json={"tpl": code, "title": "x", "fields": {"loai": "Thường"}}).json()["id"]
    qua(admin, tid)
    qua(admin, tid, "alt", note="Vỡ")
    assert _t(tid)["step"] == 0


def test_sao_chep_quy_trinh_giu_cach_chia_buoc(admin):
    mau_thu()
    code = admin.post(f"{W}/templates", json={"name": "Trả thưởng 2", "grp": "Thử", "prefix": "TT2", "copy": TT}).json()["code"]
    assert [s.get("only") for s in mau(code)["steps"]] == [s.get("only") for s in mau(TT)["steps"]]
    assert len(xem(admin, tao(admin, "qua", tpl=code))["steps"]) == 8


# ---- Nhãn phòng tham gia, phòng Thu mua ----
def test_nhan_phong_tinh_tu_cac_buoc(admin):
    with db.cursor() as con:                                                                 # đang ẩn vì không có trên Base: hiện lại để kiểm mẫu
        con.execute("UPDATE wf_templates SET active=1 WHERE active=0")
    d = {t["code"]: t["depts"] for t in admin.get(W).json()["templates"]}
    assert d["tt_tien"] == d["tt_quatang"] == d["tt_chiendich"] == d["huydon"] == ["SALE", "KT"] and d["quatang"] == ["SALE"]
    assert d["doitru_kh"] == ["SALE", "KT"]
    assert d["chiendich"] == ["TM", "HCNS", "MKT", "KT"] and d["minigame"] == ["KT", "HCNS", "SALE"]
    assert d["kiemkho"] == ["KHO", "KT"] and d["chuyenkho"] == ["KHO", "TM"] and d["giavon"] == ["TM", "KT"] and d["gianhap"] == ["TM"]
    assert d["xoasuakt"] == ["KT"] and d["muontra"] == ["HCNS"] and d["hoanncc"] == ["SALE", "TM"]
    st = mau("quatang")["steps"]
    st[1]["who"] = {"type": "people", "users": ["admin"], "depts": ["MKT"]}
    assert luu(admin, "quatang", st).status_code == 200                              # đổi người làm thì nhãn đổi theo
    assert next(t for t in admin.get(W).json()["templates"] if t["code"] == "quatang")["depts"] == ["SALE", "MKT"]


def test_thu_mua_tao_va_nhan_duoc_phieu_cua_minh(client):
    dau(client)
    with db.cursor() as con:                                                                 # đang ẩn vì không có trên Base: hiện lại để kiểm mẫu
        con.execute("UPDATE wf_templates SET active=1 WHERE active=0")
    login(client, "tm")
    for code, f in (("giavon", {}), ("gianhap", {"content": "x", "price": "1", "code": "PN1"}), ("noprut", {"content": "x", "amount": "1"}),
                    ("doitru_kh", {"content": "x", "debt_ncc": "1", "debt_kh": "2", "amount": "1.000"})):
        r = client.post(f"{W}/tickets", json={"tpl": code, "title": code, "fields": f})
        assert r.status_code == 200, (code, r.text)
    login(client, "kho1")
    assert client.post(f"{W}/tickets", json={"tpl": "gianhap", "title": "x", "fields": {"content": "x", "price": "1", "code": "a"}}).status_code == 403
    tid = client.post(f"{W}/tickets", json={"tpl": "chuyenkho", "title": "Chuyển", "fields": {"content": "x"}}).json()["id"]
    login(client, "tm")
    assert tid in [t["id"] for t in client.get(f"{W}/my").json()["tickets"]]


# ---- Gộp quy trình cũ trên dữ liệu đang có ----
def cu(admin, *codes, cfg=None):
    """Dựng lại dữ liệu trước khi gộp: quy trình cũ còn mở, chưa có quy trình mới."""
    ten = {"tt_thuonghai": ("Trả thưởng chiến dịch Thượng Hải", "Sales – Kế toán", "TTTH", 5), "tt_enzym": ("Trả thưởng Enzym", "Sales – Kế toán", "TTEZ", 5), "tt_vang": ("Trả thưởng bằng vật phẩm vàng", "Trả thưởng", "TTV", 5),
           "doitru": ("Đối trừ công nợ", "Kế toán & Thu mua", "DTCN", 3), "hoanvp": ("Hoàn vật phẩm tặng thưởng chiến dịch", "Vận hành đơn", "HVP", 5)}
    with db.cursor() as con:
        con.execute("DELETE FROM wf_templates WHERE code='tt_chiendich'")
        con.execute("DELETE FROM meta WHERE key='wf_gop_v1'")
        for c in codes:
            name, grp, pre, n = ten[c]
            st = [{"id": f"s{i + 1}", "name": f"Bước {i + 1}", "mode": "do", "who": {"type": "dept", "value": "BGD"}, "hours": 8} for i in range(n)]
            con.execute("""INSERT INTO wf_templates(code,name,grp,prefix,ver,steps,vers,cfg,active,position) VALUES(?,?,?,?,1,?,?,?,1,9)""",
                        (c, name, grp, pre, json.dumps(st), json.dumps({"1": st}), json.dumps((cfg or {}).get(c) or {})))


def ds(c):
    ov = c.get(W).json()
    return {t["code"]: t for t in ov["templates"]}, {t["code"]: t for t in ov["hidden"]}


def test_gop_giu_phieu_cu_va_tu_an_khi_xong(client, admin):
    cu(admin, "tt_thuonghai", "tt_enzym", "doitru")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET grp='Sales – Kế toán' WHERE code='quatang'")
        tid = workflow._insert(con, mau("tt_thuonghai"), {"title": "Đang dở"}, "admin")[0]
    workflow.seed()
    mo, an = ds(admin)
    assert CD in mo and mo["quatang"]["grp"] == "Khách hàng và thưởng"
    assert "tt_enzym" in an and "doitru" in an and not an["doitru"]["merged"]                                       # không còn phiếu mở: ẩn luôn
    x = mo["tt_thuonghai"]
    assert x["merged"] == {"code": CD, "name": "Trả thưởng theo chiến dịch đặc thù"} and x["can_create"] is False and x["name"].endswith("(cũ)")
    assert admin.post(f"{W}/tickets", json={"tpl": "tt_thuonghai", "title": "Thêm"}).status_code == 400
    assert admin.post(f"{W}/templates/tt_enzym/state", json={"action": "show"}).status_code == 400
    for _ in range(5):                                                                # làm nốt theo quy trình cũ
        qua(admin, tid)
    assert _t(tid)["status"] == "done"
    mo, an = ds(admin)
    assert "tt_thuonghai" not in mo and an["tt_thuonghai"]["tickets"] == 1
    assert tid in [t["id"] for t in admin.get(f"{W}/my?kind=created").json()["tickets"]] and xem(admin, tid)["code"] == "TTTH-00001"
    assert bang(admin, CD)["was"] and [t["code"] for t in admin.get(f"{W}/was", params={"tpl": CD}).json()["tickets"]] == ["TTTH-00001"]
    login(client, "ngoai") if add_user("ngoai", role="kho", dept="KHO") is None else None
    workflow._pcache.clear()
    assert client.get(f"{W}/was", params={"tpl": CD}).json()["tickets"] == []         # không phải phiếu của mình
    login(client, "admin", "admin-test")
    assert admin.post(f"{W}/tickets/{tid}/reopen", json={"rev": _t(tid)["rev"]}).status_code == 200      # mở lại thì hiện lại để làm nốt
    assert "tt_thuonghai" in ds(admin)[0]


def test_dien_thoai_vang_nhap_vao_qua_tang(admin):
    cu(admin, "tt_vang")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET name='Trả thưởng bằng quà tặng', grp='Trả thưởng' WHERE code='tt_quatang'")
        con.execute("UPDATE wf_templates SET name='Trả thưởng tiền riêng' WHERE code='tt_tien'")
        tid, dang = (workflow._insert(con, mau(c), {"title": "Đang dở"}, "admin")[0] for c in ("tt_vang", "tt_quatang"))
    workflow.seed()
    mo = ds(admin)[0]
    assert mo["tt_vang"]["merged"] == {"code": "tt_quatang", "name": "Trả thưởng bằng quà tặng, vật phẩm"} and mo["tt_vang"]["can_create"] is False
    assert mo["tt_quatang"]["grp"] == "Khách hàng và thưởng" and mo["tt_tien"]["name"] == "Trả thưởng tiền riêng"     # quản trị đã đặt tên thì giữ
    assert _t(tid)["status"] == "open" and len(xem(admin, dang)["steps"]) == 8                # phiếu đang chạy của cả hai giữ nguyên


def test_gop_chi_chay_mot_lan(admin):
    workflow.seed()
    assert admin.post(f"{W}/templates/quatang", json={"grp": "Thu mua"}).status_code == 200
    workflow.seed()
    assert mau("quatang")["grp"] == "Thu mua"                                        # quản trị đặt lại sau khi gộp thì giữ


def test_gop_mang_theo_nguoi_da_chinh(client, admin):
    add_user("ktq", role="accountant", dept="KT", display_name="Kế toán quỹ")
    workflow._pcache.clear()
    cu(admin, "tt_thuonghai", "tt_enzym", cfg={"tt_thuonghai": {"admins": {"depts": [], "users": ["ktq"]}, "creators": {"depts": ["SALE"], "users": []}},
                                               "tt_enzym": {"creators": {"depts": ["KT"], "users": []}}})
    nguoi = {"type": "people", "users": ["ktq"]}
    with db.cursor() as con:
        for code, doi in (("tt_thuonghai", (1, 4)), ("tt_enzym", (4,))):                 # bước 5: hai nơi giống nhau; bước 2: khác nhau
            st = mau(code)["steps"]
            for i in doi:
                st[i]["who"] = nguoi
            con.execute("UPDATE wf_templates SET steps=?, vers=? WHERE code=?", (json.dumps(st), json.dumps({"1": st}), code))
    workflow.seed()
    tp = mau(CD)
    who = {s["id"]: s["who"] for s in tp["steps"]}
    assert who["s5"] == nguoi and who["s2"] == {"type": "dept", "value": "KT"}
    assert not (tp["cfg"].get("admins") or {}).get("users")                          # chỉ quản trị một trong hai: không tự được quản trị cả quy trình gộp
    assert tp["cfg"]["creators"] == {"depts": ["KT", "SALE"], "users": []}
    assert "Kế toán bán hàng kiểm tra lại thông tin" in tp["cfg"]["check"]
    workflow.seed()                                                                  # khởi động lại: không quay về người làm mặc định
    assert {s["id"]: s["who"] for s in mau(CD)["steps"]} == who
    assert luu(admin, CD).status_code == 200 and "check" not in mau(CD)["cfg"]       # quản trị đã xem và lưu


def test_gop_khong_de_len_phan_quan_tri_da_sua(admin):
    cu(admin, "hoanvp")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET name='Hoàn kho Hà Nội', grp='Kho riêng', cfg=? WHERE code='hoankho'",
                    (json.dumps({"fields": [{"key": "so", "label": "Số", "type": "text", "req": False}], "creators": {"depts": ["KHO", "KT"], "users": []}}),))
        con.execute("UPDATE wf_templates SET cfg=? WHERE code='giavon'", (json.dumps({"creators": {"depts": ["KHO", "KT"], "users": []}}),))
        con.execute("UPDATE wf_templates SET cfg=? WHERE code='gianhap'", (json.dumps({"creators": {"depts": ["MKT"], "users": []}}),))
    workflow.seed()
    h = mau("hoankho")
    assert (h["name"], h["grp"]) == ("Hoàn kho Hà Nội", "Kho riêng")
    assert [f["label"] for f in h["fields"]] == ["Số", "Loại hàng hoàn"] and h["cfg"]["creators"]["depts"] == ["KHO", "KT"]
    assert mau("giavon")["cfg"]["creators"]["depts"] == ["KT", "TM"] and mau("gianhap")["cfg"]["creators"]["depts"] == ["MKT"]


def test_doi_ten_xoa_sua_phieu_theo_base(admin):
    for cu_, moi in (("Xoá / sửa phiếu kế toán", "Xoá / sửa phiếu thanh toán"), ("Sửa phiếu chi", "Sửa phiếu chi")):
        cu(admin)
        with db.cursor() as con:
            con.execute("UPDATE wf_templates SET name=? WHERE code='xoasuakt'", (cu_,))
        workflow.seed()
        assert mau("xoasuakt")["name"] == moi                          # quản trị đã đặt tên khác thì giữ


def test_buoc_base_khong_co_huong_dan_thi_de_trong():
    d = {t[0]: {s["id"]: s.get("guide") for s in t[4]} for t in workflow.DEFAULT_TEMPLATES}
    trong = {"xld": ["s5", "s6", "s7"], "hoanncc": ["s2"], "kiemkho": ["s1"], "chiendich": ["s1", "s3", "s4", "s5", "s6"], "quatang": ["s1", "s2", "s3"],
             "tt_quatang": ["s2", "s3", "s4", "s5", "s7", "s8"], "tt_tien": ["s2", "s3", "s4", "s5", "s6", "s7"], "tt_congno": ["s2", "s3", "s5", "s6"], "tt_chiendich": [], "xoasuakt": ["s1", "s2"]}
    for code, ids in trong.items():
        assert sorted(k for k, g in d[code].items() if not g) == sorted(ids), code
    assert all(all(g.values()) for g in (d["huydon"], d["hoankho"], d["doitru_kh"]))


def test_phieu_cu_khong_bi_chan_vi_o_nhap_moi(admin):
    """Phiếu có từ trước khi quy trình thêm ô bắt buộc: vẫn làm tiếp được. Phiếu tạo sau thì phải đủ ô."""
    cu(admin)
    cu_ = {"tt_tien": {}, "tt_congno": {}, "xoasuakt": {"content": "Sửa phiếu chi"}}
    with db.cursor() as con:
        ids = [workflow._insert(con, mau(c), {"title": "Đang dở"}, "admin", data={"fields": f})[0] for c, f in cu_.items()]
    workflow.seed()
    for tid in ids:
        assert xem(admin, tid)["missing"] == []
        qua(admin, tid)
    with db.cursor() as con:
        moi = workflow._insert(con, mau("tt_tien"), {"title": "Mới"}, "admin")[0]
    assert "Tên khách" in qua(admin, moi, ok=400)["detail"]


def test_doi_tru_chi_con_khach_hang(admin):
    """Base chỉ còn đối trừ công nợ khách hàng: quy trình đang chạy giữ nguyên mã và phiếu; đối trừ nhà cung cấp chỉ làm nốt phiếu dở."""
    cu(admin, "doitru")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET grp='Sales – Kế toán' WHERE code='doitru_kh'")
        f = {"content": "x", "debt_ncc": "1", "debt_kh": "2", "amount": "1"}
        kh, ncc = (workflow._insert(con, mau(c), {"title": "Đang dở"}, "admin", data={"fields": f})[0] for c in ("doitru_kh", "doitru"))
    workflow.seed()
    mo = ds(admin)[0]
    assert (mo["doitru_kh"]["name"], mo["doitru_kh"]["grp"], mo["doitru_kh"]["can_create"]) == ("Đối trừ công nợ khách hàng", "Kế toán và nội bộ", True)
    assert mo["doitru"]["off"] and not mo["doitru"]["can_create"] and "doitrucongno" not in mo
    assert [s["name"] for s in xem(admin, kh)["steps"]] == ["Sale nhập thông tin đối trừ", "BGĐ duyệt", "Kế toán đối trừ công nợ", "Sale kiểm tra lại"]
    for _ in range(3):
        qua(admin, ncc)
    assert _t(ncc)["status"] == "done" and "doitru" in ds(admin)[1]


def test_doi_ten_mac_dinh_khong_trung_ten_co_san(admin):
    cu(admin)
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET name='Trả thưởng bằng quà tặng' WHERE code='tt_quatang'")
        con.execute("UPDATE wf_templates SET name='Trả thưởng bằng quà tặng, vật phẩm' WHERE code='muontra'")
    workflow.seed()
    assert mau("tt_quatang")["name"] == "Trả thưởng bằng quà tặng"


KHONG_CO_TREN_BASE = {"minigame", "chuyenkho", "giavon", "gianhap", "noprut", "muontra"}


def test_quy_trinh_khong_co_tren_base_thi_an(admin):
    """Hết phiếu dở: ẩn ngay. Còn phiếu dở: chỉ làm nốt, không tạo mới, xong thì tự ẩn và phiếu cũ vẫn tìm lại được."""
    cu(admin)
    with db.cursor() as con:
        con.executemany("UPDATE wf_templates SET active=1 WHERE code=?", [(c,) for c in KHONG_CO_TREN_BASE])
        tid = workflow._insert(con, mau("muontra"), {"title": "Mượn máy chiếu"}, "admin", data={"fields": {}})[0]
    workflow.seed()
    d = admin.get(W).json()
    t = next(x for x in d["templates"] if x["code"] == "muontra")
    assert KHONG_CO_TREN_BASE & {x["code"] for x in d["templates"]} == {"muontra"} and t["off"] and not t["can_create"]
    assert KHONG_CO_TREN_BASE - {"muontra"} <= {x["code"] for x in d["hidden"]}
    r = admin.post(f"{W}/tickets", json={"tpl": "muontra", "title": "x", "fields": {"items": "x", "from": "x", "to": "x"}})
    assert r.status_code == 400 and "ngừng dùng" in r.json()["detail"]
    r = admin.post(f"{W}/tickets/{tid}/move", json={"to": "fail", "note": "Thôi", "rev": xem(admin, tid)["rev"]})
    assert r.status_code == 200, r.text
    assert mau("muontra")["active"] == 0 and tid in [x["id"] for x in admin.get(f"{W}/my?kind=created").json()["tickets"]]


def test_hien_lai_quy_trinh_da_ngung(admin):
    """Quản lý quy trình cho dùng lại được cả khi đang ẩn lẫn khi còn phiếu dở; khởi động lại không ẩn mất."""
    cu(admin)
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET active=1 WHERE code IN ('giavon','muontra')")
        workflow._insert(con, mau("muontra"), {"title": "Mượn"}, "admin")
    workflow.seed()
    for c in ("giavon", "muontra"):
        assert admin.post(f"{W}/templates/{c}/state", json={"action": "show"}).status_code == 200
    workflow.seed()
    d = {x["code"]: x for x in admin.get(W).json()["templates"]}
    assert all(d[c]["can_create"] and not d[c]["off"] for c in ("giavon", "muontra"))


def test_gop_giu_nhom_quan_tri_da_chuyen(admin):
    cu(admin)
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET grp='Kế toán' WHERE code IN ('kiemkho','minigame')")      # Minigame vốn mặc định ở Kế toán
    workflow.seed()
    assert mau("kiemkho")["grp"] == "Kế toán và nội bộ" and mau("minigame")["grp"] == "Khách hàng và thưởng"


def test_quy_trinh_dich_dang_an_thi_khong_gop(admin):
    cu(admin, "hoanvp")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET active=0 WHERE code='hoankho'")
    workflow.seed()
    x = mau("hoanvp")
    assert x["active"] == 1 and x["name"] == "Hoàn vật phẩm tặng thưởng chiến dịch" and x["grp"] == "Đơn hàng"
    assert admin.post(f"{W}/tickets", json={"tpl": "hoanvp", "title": "Vẫn tạo được"}).status_code == 200


def test_phieu_lien_quan_van_thay_phieu_cua_quy_trinh_da_gop(admin):
    cu(admin, "tt_enzym")
    with db.cursor() as con:
        cu_, moi = (workflow._insert(con, mau(c), {"title": "Cùng đơn"}, "admin")[0] for c in ("tt_enzym", "quatang"))
        con.execute("UPDATE wf_tickets SET doc_code='DH000123'")
        con.execute("UPDATE wf_tickets SET status='done' WHERE id=?", (cu_,))
    workflow.seed()
    assert "tt_enzym" in ds(admin)[1]
    assert [r["id"] for r in xem(admin, moi)["related"]] == [cu_]


def test_gop_khi_ma_phieu_da_co_nguoi_dung(admin):
    cu(admin, "tt_enzym")
    assert admin.post(f"{W}/templates", json={"name": "Trả thưởng theo chiến dịch đặc thù", "grp": "Thử", "prefix": "TTCD"}).status_code == 200
    workflow.seed()
    ma = [t["prefix"] for t in workflow.templates()]
    ten = [t["name"].lower() for t in workflow.templates()]
    assert len(ma) == len(set(ma)) and len(ten) == len(set(ten))


# ---- Giao diện ----
def chay(js, tmp_path):
    ham = [khoi("const esc=", "// "), khoi("const WF_DEPTS=", "const WF_ACT"), khoi("const wfLow=", "const WF_KSORT"), khoi("const wfHours=", "const wfDepts="),
           khoi("const wfPeople=", "// Thẻ: tên việc"), khoi("const wfGrpName=", "function wfGrp("), khoi("const wfKTicketCol=", "const wfKName="),
           khoi("const evLines=", "// "), khoi("const wfFlWho=", "async function wfFlSave"), khoi("function wfFieldsHTML(", "function wfNF("),
           khoi("function wfKCan(", "function wfHint("), khoi("const wfSteps=", "const wfClash="), khoi("const wfAppr=", "function wfNext(t)"), khoi("function wfVerb(", "// "),
           khoi("function wfSetF(", "const wfNewOpt="), khoi("const wfNewOpt=", "function wfSetFAdd(")]
    moi = r"""
const Q={},$=k=>Q[k]||null;globalThis.innerWidth=1200;let bao=[];globalThis.toast=m=>bao.push(m);globalThis.confirm=()=>true;const ic=n=>'',wfDue=t=>'',wfHoldTag=()=>'',wfSetCfg=()=>{},wfSetKeep=()=>{};
const X=(id,name,only,o)=>({id,name,mode:'do',who:{type:'dept',value:'KT'},hours:1,...(only?{only}:{}),...o});
const S=[X('s1','Nhập'),X('s2','Duyệt',['a']),X('s3','Chi',['a']),X('s4','Kiểm',null,{alt:{label:'Hỏng',to:2}}),X('s5','Giao',['b'])];
const sp={key:'kind',label:'Hình thức',type:'choice',req:true,split:true,opts:[{id:'a',name:'Tiền (mặt)'},{id:'b',name:'Vàng'}]};
const P=(id,step,kind,path,o)=>({id,code:'P-'+id,title:'T'+id,status:'open',act:true,step,kind,path,...o});
const T=[P(1,1,'a',[0,1,2,3]),P(2,1,'b',[0,3,4]),P(3,1,'b',[0,-1,4])];
const F=[sp,{key:'tien',label:'Số tiền',type:'money'},{key:'ngay',label:'Ngày',type:'date'}];
const state={user:{username:'a'},wf:{tpl:'t1',fs:{},fk:{},pm:'board',edit:{steps:structuredClone(S),cfg:{fields:structuredClone(F)}},meta:{people:[],templates:[{code:'t1',steps:S,fields:F,short:{s1:'Nhập nhanh'}}]},
  d:{design:false,sees:true,split:sp,steps:S,tpl:{name:'T'},tickets:T}}},W=state.wf,R={};
"""
    return node_chay(moi + "\n".join(ham) + "\n" + js + "\nconsole.log(JSON.stringify(R));", tmp_path)


@node
def test_the_nam_dung_cot_va_keo_dung_buoc(tmp_path):
    r = chay("""R.cot=T.map(t=>wfKTicketCol(t,S));const c=(i,k)=>wfKCan(T[i],k)[0];R.ke=[c(0,'2'),c(1,'4'),c(1,'2'),c(1,'0'),c(1,'done')];
R.ten=T.map(t=>wfSteps(t)[t.step].name);R.duong=wfPath(S,'b').map(s=>[s.id,(s.alt||{}).to]);""", tmp_path)
    assert r["cot"] == ["1", "3", "0"]                              # phiếu 3: bước nay đã bỏ, để ở cột gần nhất đã qua
    assert r["ke"] == [1, 1, 0, 1, 0]                               # vàng không đi qua cột 2; cột 4 là bước kế tiếp
    assert r["ten"] == ["Duyệt", "Kiểm", "Bước đã bỏ"]
    assert r["duong"] == [["s1", None], ["s4", 0], ["s5", None]]


@node
def test_so_do_tung_loai_phieu(tmp_path):
    r = chay("""W.fk.t1='b';R.b=wfFlowHTML();W.fk.t1='*';R.het=wfFlowHTML();W.fk={};R.mac=wfFlKind();delete T[0].kind;R.cu=['a','b'].map(k=>(W.fk.t1=k,wfFlTk(1).length+wfFlTk(3).length));""", tmp_path)
    assert r["b"].count("wfFlPick(") == 3 and "2. Kiểm" in r["b"] and "về bước 1" in r["b"] and "Duyệt</b>" not in r["b"]
    assert r["het"].count("wfFlPick(") == 4 and "Tất cả" not in r["het"]          # luôn xem theo từng loại: mũi tên và "xong thì" mới đúng
    assert r["cu"] == [1, 2]                                                      # phiếu có từ trước khi chia loại: hiện ở mọi loại
    assert r["mac"] == "a" and "1 phiếu đang ở bước không còn" in r["b"]


@node
def test_o_nhap_theo_kieu(tmp_path):
    r = chay("""R.moi=wfFieldsHTML('t1',{});R.cu=wfFieldsHTML('t1',{kind:'Tên cũ',tien:'2 triệu',ngay:'28/12/2026'},'b');R.chu=wfFieldsHTML('t1',{ngay:'cuối tháng'});
const E=v=>{const e={value:v,selectionStart:v.length,setSelectionRange(){}};wfMoney(e);return e.value};R.tien=[E('1500000'),E('1.5000'),E('2 triệu'),E('')];""", tmp_path)
    assert r["moi"].count('role="radio"') == 2 and "3 bước" not in r["moi"] and "Nhập nhanh" not in r["moi"]
    assert 'value="Tên cũ"' in r["cu"] and "3 bước" in r["cu"] and "Nhập nhanh" in r["cu"] and 'value="2026-12-28"' in r["cu"]
    assert 'value="cuối tháng"' in r["chu"]
    assert r["tien"] == ["1.500.000", "15.000", "2 triệu", ""]


@node
def test_cai_dat_bat_tat_loai_o_tung_buoc(tmp_path):
    r = chay("""const E=W.edit;wfSetOnly(1,'b');R.du='only' in E.steps[1];wfSetOnly(0,'a');R.mot=E.steps[0].only;wfSetOnly(0,'b');R.con=E.steps[0].only;R.bao=bao.length;
wfSetF({dataset:{fi:'1',fk:'type'},value:'choice'});R.opts=E.cfg.fields[1].opts.length;wfSetF({dataset:{fi:'1',fk:'split'},type:'checkbox',checked:true});R.split=E.cfg.fields.map(f=>!!f.split);""", tmp_path)
    assert r == {"du": False, "mot": ["b"], "con": ["b"], "bao": 1, "opts": 2, "split": [False, True, False]}
