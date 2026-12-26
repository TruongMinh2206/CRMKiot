"""Hàng tặng — sửa tay / thêm tay / ẩn dòng (bảng gift_manual, POST /api/gifts/manual): kế toán / BGĐ / quản trị sửa dòng ở cả bảng Theo mã
hàng lẫn Theo hoá đơn, thêm dòng CRM không thấy, ẩn dòng nhận nhầm là quà; trang và Excel ra cùng số đã sửa (CRM thay hẳn file theo dõi).
Dữ liệu giả của test_gifts_api (hoá đơn 10/12 + 09/12, luật từ file giả), tên sale giả."""
import io
import json

import openpyxl

from app import backup, db
from conftest import add_user, login
from test_gifts_api import COLS, D, NOTE_QUA1, REMARK_QUA1, L, _nut_doc_lai, _role, by, inv, ready, sheet
from test_gifts_ui import NGAY, NODE, SRC, chay, khoi

FIXTURES = (ready, sheet, _nut_doc_lai)          # fixture dùng chung của test_gifts_api (nạp vào module này để pytest thấy)
D9 = "2026-12-09"
CRM_NOTE = "\n".join("- " + s for s in NOTE_QUA1)
DCOLS = ["Ngày", "Giờ", "Hoá đơn", "Chi nhánh", "KD lên đơn", "Khách", "Hàng mua của quà", "Mã quà", "Tên quà", "SL tặng", "SL trả",
         "Tối đa được tặng", "KM", "Kết quả CRM", "Ghi chú CRM", "Lời giải", "Ghi chú"]


def post(c, **body):
    return c.post("/api/gifts/manual", json=body)


def day(c, frm=D, to=None, **p):
    r = c.get("/api/gifts/day", params={"from": frm, "to": to or frm, **p})
    assert r.status_code == 200, r.text
    return r.json()


def xl(c, frm=D, to=None):
    wb = openpyxl.load_workbook(io.BytesIO(c.get("/api/gifts/export/xlsx", params={"from": frm, "to": to or frm}).content))
    R = {}
    for x in wb["Theo dõi hàng tặng"].iter_rows(min_row=2, values_only=True):
        R.setdefault(x[1], []).append(dict(zip(COLS, x)))
    det = [dict(zip(DCOLS, x)) for x in wb["Chi tiết hoá đơn"].iter_rows(min_row=2, values_only=True)]
    return R, det


def rows():
    return db.rows("SELECT * FROM gift_manual ORDER BY id")


# ---------------------------------------------------------------------------
# Theo mã hàng: sửa SL / KD lên đơn / ghi chú / KM của mã quà cả ngày
# ---------------------------------------------------------------------------
def test_sua_dong_ma_hang_ra_trang_va_excel(admin, ready):
    note = "KD Sale C lên đơn HD001+HD002 mua 6 Gội A1 tặng 7 Ủ A (CT mua 1 tặng 1)"
    r = post(admin, action="save", kind="code", day=D, key="QUA1", reason="KiotViet ghi nhầm SL",
             data={"qty": 7, "sellers": "Sale C, Sale B", "note": note + "  \r\n", "km": "HÀNG TẶNG ĐỘC QUYỀN", "verdict": "over"})
    assert r.status_code == 200, r.text
    d = day(admin)
    a = by(d["codes"])["QUA1"]
    assert (a["qty"], a["net"], a["cost"], a["sellers"], a["note"]) == (7, 7, 7 * 15000, ["Sale C", "Sale B"], note)
    assert (a["km"], a["km_vn"], a["km_all"], a["km_text"]) == ("dq", "HÀNG TẶNG ĐỘC QUYỀN", ["dq"], "HÀNG TẶNG ĐỘC QUYỀN")
    assert (a["verdict"], a["bad"], a["remark"]) == ("over", 2, " · ".join(x for x in REMARK_QUA1 if x))   # kết quả trùng CRM: không lưu
    m = a["manual"]
    assert m["fields"] == ["qty", "sellers", "note", "km"] and (m["by"], m["at"], m["why"], m["stale"]) == (
        "Quản trị", "2026-12-11T09:00", "KiotViet ghi nhầm SL", False)
    assert (m["orig"]["qty"], m["orig"]["sellers"], m["orig"]["note"], m["orig"]["km"], m["orig"]["verdict"]) == (
        8, ["Sale B", "Sale A"], CRM_NOTE, "hang", "over")                                # giá trị CRM tự điền để so
    x = db.one("SELECT * FROM gift_manual")
    assert (x["kind"], x["rkey"], x["day"], x["hidden"], x["created"], x["created_by"], x["updated_by"]) == (
        "code", f"{D}|QUA1", D, 0, "2026-12-11T09:00", "Quản trị", "Quản trị")
    assert json.loads(x["data"]) == {"qty": 7, "sellers": ["Sale C", "Sale B"], "note": note, "km": "dq"}
    assert json.loads(x["orig"])["qty"] == 8
    # Theo hoá đơn không đổi (sửa cả ngày ở bảng Theo mã hàng); số dòng / kết quả vẫn như CRM
    assert by(d["groups"], "key")["i:HD002"]["gifts"][0].get("manual") is None and d["code_counts"]["over"] == 1
    R, det = xl(admin)
    e = R["QUA1"][0]
    assert (e["SL Bán"], e["Tổng giá vốn"], e["KD lên đơn"], e["Ghi chú"], e["KM"]) == (7, 7 * 15000, "Sale C, Sale B", note, "HÀNG TẶNG ĐỘC QUYỀN")
    assert e["Kết quả CRM"] == f"Tặng thừa (2/3 HĐ) — 1 Ủ A · {REMARK_QUA1[2]} · sửa tay: KiotViet ghi nhầm SL"
    assert [x["Mã quà"] for x in det].count("QUA1") == 3                                  # chi tiết từng hoá đơn giữ như CRM
    # sửa lại: SL về đúng số CRM thì ô SL không lưu nữa; mọi ô trùng CRM → không còn sửa tay
    post(admin, action="save", kind="code", day=D, key="qua1", data={"qty": 8, "sellers": ["Sale C", "Sale B"], "note": note, "km": "dq"})
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"sellers": ["Sale C", "Sale B"], "note": note, "km": "dq"}
    assert post(admin, action="save", kind="code", day=D, key="QUA1",
                data={"qty": 8, "sellers": "Sale B, Sale A", "note": CRM_NOTE, "km": "HÀNG TẶNG THEO CHƯƠNG TRINH"}).json() == {"ok": True, "id": None}
    assert rows() == [] and "manual" not in by(day(admin)["codes"])["QUA1"]


def test_sua_ket_qua_ma_hang_bo_y_cua_crm(admin, ready):
    r = post(admin, action="save", kind="code", day=D, key="QUA1", reason="sếp duyệt", data={"verdict": "Đúng", "km": ""})
    assert r.status_code == 200, r.text
    a = by(day(admin)["codes"])["QUA1"]
    assert (a["verdict"], a["verdict_vn"], a["bad"], a["remark"], a["km_text"], a["km_vn"]) == ("ok", "Đúng", 0, "", "", "")
    assert a["verdicts"] == {"ok": 3}                                   # chú thích "Số hoá đơn: …" của ô Kết quả theo kết quả đã sửa
    assert day(admin)["code_counts"]["over"] == 0
    post(admin, action="save", kind="code", day=D, key="QK1", data={"verdict": "review"})      # Đúng → Cần xem: cả HĐ của dòng chưa đúng
    k = by(day(admin)["codes"])["QK1"]
    assert (k["verdict"], k["bad"], k["verdicts"]) == ("review", 1, {"review": 1})
    R, _ = xl(admin)
    assert (R["QUA1"][0]["Kết quả CRM"], R["QUA1"][0]["KM"] or "") == ("Đúng · sửa tay: sếp duyệt", "")


# ---------------------------------------------------------------------------
# Theo hoá đơn: sửa một hoá đơn → dòng mã hàng của ngày tính lại
# ---------------------------------------------------------------------------
def test_sua_mot_hoa_don_dong_ma_hang_tinh_lai(client, admin, ready):
    x = by(day(admin)["groups"], "key")["i:HD002"]["gifts"][0]
    assert x["mkey"] == "HD002|QUA1" and x["verdict"] == "over"
    r = post(admin, action="save", kind="inv", day=D, key=x["mkey"], reason="sếp duyệt tặng thêm",
             data={"verdict": "Đúng", "km": "HÀNG TẶNG SẾP YÊU CẦU", "sellers": x["sellers"], "note": x["note"]})
    assert r.status_code == 200, r.text
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"km": "sep", "verdict": "ok"}    # chỉ ô khác CRM
    d = day(admin)
    g = by(d["groups"], "key")["i:HD002"]
    x = g["gifts"][0]
    assert (g["verdict"], g["verdict_vn"], x["verdict"], x["verdict_vn"], x["km"], x["km_vn"], x["remark"]) == (
        "ok", "Đúng", "ok", "Đúng", "sep", "HÀNG TẶNG SẾP YÊU CẦU", "")                   # bỏ ý "tặng thừa 1 Ủ A" của CRM
    m = x["manual"]
    assert (m["fields"], m["orig"]["verdict"], m["orig"]["km"], m["why"], m["by"]) == (["km", "verdict"], "over", "hang", "sếp duyệt tặng thêm", "Quản trị")
    assert (g["crm_verdict"], g["crm_verdict_vn"]) == ("over", "Tặng thừa") and "thừa 1" in g["explain"]   # lời giải vẫn là cách CRM tính
    assert "crm_verdict" not in by(d["groups"], "key")["i:HD001"]
    assert d["counts"] == {"over": 0, "wrong": 0, "ended": 0, "none": 1, "review": 1, "ok": 3, "total": 5}
    a = by(d["codes"])["QUA1"]                                                              # ok (HD001) + ok (HD002 sửa tay) + cần xem (HD003)
    assert (a["verdict"], a["bad"], a["km_all"], a["km_text"], a["inv_manual"], a["remark"]) == (
        "review", 1, ["hang", "sep"], "HÀNG TẶNG THEO CHƯƠNG TRINH, HÀNG TẶNG SẾP YÊU CẦU", 1, REMARK_QUA1[2])
    assert "manual" not in a and d["code_counts"] == {"over": 0, "wrong": 0, "ended": 0, "none": 1, "review": 1, "ok": 2, "total": 4}
    R, det = xl(admin)
    assert R["QUA1"][0]["Kết quả CRM"] == f"Cần xem (1/3 HĐ) — {REMARK_QUA1[2]} · sửa tay"
    h = next(e for e in det if e["Hoá đơn"] == "HD002")
    assert (h["KM"], h["Kết quả CRM"], h["Ghi chú CRM"]) == ("HÀNG TẶNG SẾP YÊU CẦU", "Đúng", "sửa tay: sếp duyệt tặng thêm")
    assert h["Lời giải"].startswith("CRM tính: ") and "thừa 1" in h["Lời giải"]                  # không lẫn với kết quả đã sửa
    assert not (next(e for e in det if e["Hoá đơn"] == "HD001")["Lời giải"] or "").startswith("CRM tính")
    # sale chỉ xem hoá đơn của mình vẫn thấy bản sửa (sửa theo từng hoá đơn áp ở mọi phạm vi)
    add_user("gfm.sale.a", role="sale", sale_name="Sale A")
    s = day(login(client, "gfm.sale.a"))
    g = by(s["groups"], "key")["i:HD002"]
    assert (g["verdict"], g["gifts"][0]["km_vn"], g["gifts"][0]["manual"]["by"]) == ("ok", "HÀNG TẶNG SẾP YÊU CẦU", "Quản trị")
    assert (s["can_fix"], s["can_manual"], s["manual_full"], by(s["codes"])["QUA1"]["verdict"]) == (False, False, False, "review")


def test_sua_hoa_don_sua_ca_ghi_chu_va_kd(admin, ready):
    post(admin, action="save", kind="inv", day=D, key="HD004|QK1", data={"sellers": "Sale Zed", "note": "Sale Zed lên đơn HD004 tặng 3 Máy K"})
    d = day(admin)
    g = by(d["groups"], "key")["i:HD004"]
    assert (g["gifts"][0]["sellers"], g["gifts"][0]["note"], g["verdict"]) == (["Sale Zed"], "Sale Zed lên đơn HD004 tặng 3 Máy K", "ok")
    assert g["note"].split("\n")[0] == "Sale Zed lên đơn HD004 tặng 3 Máy K"                 # ghi chú cả nhóm ghép lại
    k = by(d["codes"])["QK1"]
    assert (k["sellers"], k["note"], k["inv_manual"]) == (["Sale Zed"], "Sale Zed lên đơn HD004 tặng 3 Máy K", 1)
    assert [r["code"] for r in day(admin, q="sale zed")["codes"]] == ["QK1"]                 # tìm được theo chữ đã sửa


# ---------------------------------------------------------------------------
# Thêm dòng tay
# ---------------------------------------------------------------------------
def test_them_dong_tay_co_trong_bang_va_excel_xoa_duoc(admin, ready):
    note = "Sale A lên đơn HD010 2 Túi B - đổi / bù hàng"
    r = post(admin, action="add", day=D, reason="quà tặng tay",
             data={"code": " qub1 ", "qty": "2", "sellers": "Sale A", "inv": "hd010", "note": note, "km": "", "verdict": "Đúng"})
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    d = day(admin)
    assert [x["code"] for x in d["codes"]] == ["QZ9", "QUA1", "QUB1", "QK2", "QK1"]       # xếp như dòng CRM (nhóm, thương hiệu, tên)
    b = by(d["codes"])["QUB1"]
    assert (b["name"], b["group"], b["brand"], b["qty"], b["returned"], b["net"], b["cost"], b["sellers"], b["note"]) == (
        "Túi B", "Quà tặng", "Hãng B", 2, 0, 2, 0, ["Sale A"], note)
    assert (b["km"], b["km_text"], b["verdict"], b["invoices"], b["day"], "manual" in b) == ("none", "", "ok", 1, D, False)
    assert (b["added"]["id"], b["added"]["inv"], b["added"]["by"], b["added"]["at"], b["added"]["why"], b["added"]["km_auto"]) == (
        mid, "HD010", "Quản trị", "2026-12-11T09:00", "quà tặng tay", False)
    assert d["code_counts"]["total"] == 5 and d["counts"]["total"] == 5                      # bảng Theo hoá đơn giữ như KiotViet
    R, det = xl(admin)
    e = R["QUB1"][0]
    assert (e["SL Bán"], e["SL Trả"], e["Tổng giá vốn"], e["KD lên đơn"], e["Ghi chú"], e["KM"] or "", e["Kết quả CRM"]) == (
        2, 0, 0, "Sale A", note, "", "Đúng · thêm tay: quà tặng tay")
    h = next(x for x in det if x["Mã quà"] == "QUB1")
    assert (h["Ngày"], h["Hoá đơn"], h["SL tặng"], h["Ghi chú CRM"]) == ("10/12/2026", "HD010", 2, "thêm tay: quà tặng tay")
    assert [x["code"] for x in day(admin, q="doi bu")["codes"]] == ["QUB1"]
    # sửa dòng thêm tay: không chọn KM → CRM tự chọn theo file luật (QUB1 ở tab các hãng)
    r = post(admin, action="update", id=mid, day=D, data={"code": "QUB1", "qty": 3, "sellers": ["Sale A"], "note": note, "verdict": "ok"})
    assert r.json() == {"ok": True, "id": mid}
    b = by(day(admin)["codes"])["QUB1"]
    assert (b["qty"], b["km"], b["km_text"], b["added"]["km_auto"]) == (3, "hang", "HÀNG TẶNG THEO CHƯƠNG TRINH", True)
    # cùng mã với dòng CRM: thêm thành dòng riêng, đứng sau dòng CRM
    post(admin, action="add", day=D, data={"code": "QUA1", "qty": 1, "km": "dq"})
    q = [x for x in day(admin)["codes"] if x["code"] == "QUA1"]
    assert [(x["qty"], bool(x.get("added"))) for x in q] == [(8, False), (1, True)]
    R, _ = xl(admin)
    assert [x["SL Bán"] for x in R["QUA1"]] == [8, 1]
    assert post(admin, action="delete", id=mid).json() == {"ok": True}
    assert "QUB1" not in by(day(admin)["codes"]) and len(rows()) == 1
    assert post(admin, action="delete", id=mid).status_code == 404


def test_tim_ma_hang_cho_dong_them_tay(admin, ready):
    r = admin.get("/api/gifts/products", params={"q": "tui b"}).json()
    assert r == [{"code": "QUB1", "name": "Túi B", "group": "Quà tặng", "brand": "Hãng B"}]       # không dấu, không có giá vốn
    assert [x["code"] for x in admin.get("/api/gifts/products", params={"q": "QUA"}).json()] == ["QUA1", "QZ9"]   # mã trước, rồi tên
    assert admin.get("/api/gifts/products", params={"q": "t"}).json() == []


# ---------------------------------------------------------------------------
# Ẩn dòng nhận nhầm là quà
# ---------------------------------------------------------------------------
def test_an_dong_khong_phai_qua_va_bo_an(admin, ready):
    r = post(admin, action="hide", kind="code", day=D, key="QZ9", reason="bao bì, không phải quà")
    assert r.status_code == 200, r.text
    d = day(admin)
    assert "QZ9" not in by(d["codes"]) and "i:HD005" not in by(d["groups"], "key")       # HĐ chỉ có quà đó: không còn nhóm
    h = d["hidden"]
    assert [(x["kind"], x["code"], x["name"], x["qty"], x["invoices"], x["why"], x["by"]) for x in h] == [
        ("code", "QZ9", "Quà Z", 1, ["HD005"], "bao bì, không phải quà", "Quản trị")]
    assert (d["counts"]["total"], d["code_counts"]["total"]) == (4, 3)
    R, det = xl(admin)
    assert "QZ9" not in R and all(x["Mã quà"] != "QZ9" for x in det)
    assert post(admin, action="hide", kind="code", day=D, key="QZ9").json() == {"ok": True}      # bấm lại: không lỗi
    assert post(admin, action="unhide", id=h[0]["id"]).json() == {"ok": True}
    d = day(admin)
    assert "QZ9" in by(d["codes"]) and d["hidden"] == [] and rows() == []
    # một hoá đơn: chỉ bỏ mã quà đó; các quà còn lại của hoá đơn chấm lại
    assert post(admin, action="hide", kind="inv", day=D, key="HD004|QK2", reason="hàng đổi").status_code == 200
    d = day(admin)
    g = by(d["groups"], "key")["i:HD004"]
    assert [x["code"] for x in g["gifts"]] == ["QK1"] and g["verdict"] == "ok" and "Cọ K" not in g["explain"]
    assert [(ln["code"], ln["gift"], ln.get("hidden", False)) for ln in g["lines"]] == [("SPK1", False, False), ("QK1", True, False),
                                                                                       ("QK2", False, True)]
    assert "QK2" not in by(d["codes"]) and [(x["kind"], x["key"], x["customer"]) for x in d["hidden"]] == [("inv", "HD004|QK2", "Khách 4")]
    assert day(admin, branch="Chi nhánh 2")["hidden"][0]["key"] == "HD004|QK2"              # lọc chi nhánh vẫn ẩn
    # đã sửa tay rồi ẩn: bỏ ẩn thì bản sửa còn nguyên
    post(admin, action="save", kind="inv", day=D, key="HD001|QUA1", data={"note": "ghi chú sửa"})
    post(admin, action="hide", kind="inv", day=D, key="HD001|QUA1")
    hid = by(day(admin)["hidden"], "key")["HD001|QUA1"]
    post(admin, action="unhide", id=hid["id"])
    assert by(day(admin)["groups"], "key")["i:HD001"]["gifts"][0]["note"] == "ghi chú sửa"


def test_an_ma_ca_ngay_khong_con_hoa_don_van_bo_an_duoc(admin, ready):
    post(admin, action="hide", kind="code", day=D, key="QZ9")
    with db.cursor() as con:
        con.execute("UPDATE invoices SET status=2 WHERE code='HD005'")                    # hoá đơn bị huỷ sau khi ẩn
    h = day(admin)["hidden"]
    assert [(x["code"], x["name"], x["qty"], x["invoices"]) for x in h] == [("QZ9", "Quà Z", 0, [])]
    post(admin, action="unhide", id=h[0]["id"])
    assert rows() == []


# ---------------------------------------------------------------------------
# Trả về CRM tự điền
# ---------------------------------------------------------------------------
def test_tra_ve_crm_tu_dien(admin, ready):
    post(admin, action="save", kind="code", day=D, key="QUA1", data={"qty": 7, "note": "ghi chú tay"})
    post(admin, action="save", kind="inv", day=D, key="HD002|QUA1", data={"verdict": "ok"})
    assert len(rows()) == 2
    assert post(admin, action="reset", kind="code", day=D, key="QUA1").json() == {"ok": True}
    assert post(admin, action="reset", kind="inv", day=D, key="HD002|QUA1").json() == {"ok": True}
    d = day(admin)
    a = by(d["codes"])["QUA1"]
    assert (a["qty"], a["note"], a["verdict"], "manual" in a, a["inv_manual"]) == (8, CRM_NOTE, "over", False, 0)
    assert by(d["groups"], "key")["i:HD002"]["verdict"] == "over" and rows() == []
    # dòng đang ẩn: trả về CRM tự điền chỉ bỏ ô đã sửa, vẫn ẩn
    post(admin, action="save", kind="code", day=D, key="QZ9", data={"note": "x"})
    post(admin, action="hide", kind="code", day=D, key="QZ9")
    post(admin, action="reset", kind="code", day=D, key="QZ9")
    x = db.one("SELECT data, hidden FROM gift_manual")
    assert (x["data"], x["hidden"]) == ("{}", 1) and "QZ9" not in by(day(admin)["codes"])


def test_crm_tinh_lai_khac_luc_sua_thi_bao_xem_lai(admin, ready):
    post(admin, action="save", kind="code", day=D, key="QUA1", data={"qty": 7})
    with db.cursor() as con:                                                                # KiotViet sửa HĐ003: thêm 1 quà
        con.execute("UPDATE invoice_details SET quantity=2 WHERE invoice_id=3 AND product_code='QUA1'")
    m = by(day(admin)["codes"])["QUA1"]["manual"]
    assert (m["stale"], m["orig"]["qty"], m["then"]["qty"]) == (True, 9, 8)


# ---------------------------------------------------------------------------
# Ngày đông đơn: ghi chú dòng mã quà mỗi HĐ một dòng (dài hơn 2.000 ký tự), KD = mọi người bán (hơn 10 tên) — ô không đổi không bị chặn
# ---------------------------------------------------------------------------
def test_ngay_dong_don_sua_dong_ma_hang_khong_bi_chan_do_dai(admin, ready):
    with db.cursor() as con:                                       # thêm 30 HĐ cùng tặng QUA1, 12 người bán giả
        for i in range(30):
            inv(con, 100 + i, f"HD{100 + i}", f"{D} 12:{i:02d}:00", [L("SPA1", 1, 100_000), L("QUA1", 1)], cid=100 + i,
                seller=f"Sale N{i % 12 + 1:02d}")
    a = by(day(admin)["codes"])["QUA1"]
    assert a["qty"] == 38 and len(a["note"]) > 2000 and len(a["sellers"]) == 14
    crm = {"qty": 38, "sellers": a["sellers"], "note": a["note"], "km": "HÀNG TẶNG THEO CHƯƠNG TRINH", "verdict": a["verdict"]}
    # gửi đủ các ô như lúc điền sẵn, chỉ đổi SL: ô trùng CRM tự điền bỏ trước khi kiểm độ dài
    r = post(admin, action="save", kind="code", day=D, key="QUA1", data={**crm, "qty": 37})
    assert r.status_code == 200, r.text
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"qty": 37}
    # chỉ gửi ô vừa đổi (KM): data chỉ thêm KM, giữ bản sửa SL đã có
    r = post(admin, action="save", kind="code", day=D, key="QUA1", data={"km": "HÀNG TẶNG ĐỘC QUYỀN"}, base={"km": a["km_text"]})
    assert r.status_code == 200, r.text
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"qty": 37, "km": "dq"}
    # sửa một dòng của ghi chú dài, thêm một tên: giới hạn nới theo chữ CRM tự điền của chính dòng
    note = a["note"].replace("lên đơn HD129 ", "lên đơn HD129 (đơn gộp) ")
    r = post(admin, action="save", kind="code", day=D, key="QUA1", data={"note": note, "sellers": a["sellers"] + ["Kế toán Thử"]})
    assert r.status_code == 200, r.text
    b = by(day(admin)["codes"])["QUA1"]
    assert (b["qty"], b["km"], b["note"], b["sellers"][-1], b["manual"]["fields"]) == (37, "dq", note, "Kế toán Thử", ["qty", "sellers", "note", "km"])
    R, _ = xl(admin)
    assert (R["QUA1"][0]["SL Bán"], R["QUA1"][0]["KM"], R["QUA1"][0]["Ghi chú"]) == (37, "HÀNG TẶNG ĐỘC QUYỀN", note)
    # ô vừa đổi vẫn có giới hạn
    for d, msg in (({"note": "x" * 20001}, "Ghi chú dài quá 20.000 ký tự"), ({"sellers": a["sellers"] + ["x" * 61]}, "dài quá 60 ký tự"),
                   ({"sellers": [f"Sale M{i}" for i in range(51)]}, "KD lên đơn tối đa 50 tên")):
        r = post(admin, action="save", kind="code", day=D, key="QUA1", data=d)
        assert r.status_code == 400 and msg in r.json()["detail"], (d, r.text)


# ---------------------------------------------------------------------------
# Trang mở lâu: Lưu chỉ gửi ô vừa đổi (+ base = giá trị lúc mở cửa sổ) — không đè số CRM vừa tính lại bằng số cũ
# ---------------------------------------------------------------------------
def test_luu_chi_o_vua_doi_khong_de_so_crm_vua_tinh_lai(admin, ready):
    a = by(day(admin)["codes"])["QUA1"]                                    # trang mở lúc QUA1 còn 8 quà
    assert (a["qty"], a["sellers"]) == (8, ["Sale B", "Sale A"])
    with db.cursor() as con:                                               # đồng bộ thêm HD060: 2 quà, người bán Sale C
        inv(con, 60, "HD060", f"{D} 17:30:00", [L("SPA1", 2, 200_000), L("QUA1", 2)], cid=60, seller="Sale C")
    r = post(admin, action="save", kind="code", day=D, key="QUA1", reason="hàng độc quyền", data={"km": "HÀNG TẶNG ĐỘC QUYỀN"},
             base={"km": a["km_text"]})                                     # chỉ đổi KM
    assert r.status_code == 200, r.text
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"km": "dq"}
    b = by(day(admin)["codes"])["QUA1"]
    assert (b["qty"], b["sellers"], b["km"], b["manual"]["fields"], b["manual"]["stale"]) == (10, ["Sale B", "Sale A", "Sale C"], "dq", ["km"], False)
    assert b["note"].endswith("\n- Sale C lên đơn HD060 mua 2 Gội A1 tặng 2 Ủ A (CT mua 1 tặng 1)")
    R, _ = xl(admin)
    assert (R["QUA1"][0]["SL Bán"], R["QUA1"][0]["KD lên đơn"], R["QUA1"][0]["KM"]) == (10, "Sale B, Sale A, Sale C", "HÀNG TẶNG ĐỘC QUYỀN")
    # đổi SL trên số lúc mở (8) mà CRM đã tính lại 10 → 409, không lưu
    r = post(admin, action="save", kind="code", day=D, key="QUA1", data={"qty": 7}, base={"qty": 8})
    assert r.status_code == 409 and r.json()["detail"].startswith("CRM vừa tính lại dòng này") and "SL tặng 8 → 10" in r.json()["detail"]
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"km": "dq"}
    # mở lại dòng (base 10) rồi sửa: giữ bản sửa KM đã có
    assert post(admin, action="save", kind="code", day=D, key="QUA1", data={"qty": 9}, base={"qty": 10}).status_code == 200
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"km": "dq", "qty": 9}
    # CRM lại tính khác (thêm HD061): lưu ô khác thì ô SL vẫn giữ giá trị CRM lúc sửa SL → vẫn báo "xem lại"
    with db.cursor() as con:
        inv(con, 61, "HD061", f"{D} 18:00:00", [L("SPA1", 1, 100_000), L("QUA1", 1)], cid=61, seller="Sale C")
    assert by(day(admin)["codes"])["QUA1"]["manual"]["stale"] is True
    assert post(admin, action="save", kind="code", day=D, key="QUA1", data={"verdict": "ok"}, base={"verdict": "over"}).status_code == 200
    m = by(day(admin)["codes"])["QUA1"]["manual"]
    assert (m["fields"], m["stale"], m["then"]["qty"], m["orig"]["qty"]) == (["qty", "km", "verdict"], True, 10, 11)


def test_luu_chi_o_vua_doi_dong_hoa_don(admin, ready):
    x = by(day(admin)["groups"], "key")["i:HD002"]["gifts"][0]              # trang mở lúc nhóm chỉ có HD002
    with db.cursor() as con:                                               # thêm HĐ chỉ có quà cùng khách → gộp vào nhóm: ghi chú / KD đổi
        inv(con, 9, "HD009", f"{D} 17:00:00", [L("QUA1", 1)], cid=2, seller="Sale B")
    r = post(admin, action="save", kind="inv", day=D, key=x["mkey"], data={"km": "HÀNG TẶNG SẾP YÊU CẦU"}, base={"km": x["km"]})
    assert r.status_code == 200, r.text
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"km": "sep"}
    y = by(day(admin)["groups"], "key")["i:HD002"]["gifts"][0]
    assert (y["km"], y["sellers"], y["note"]) == (
        "sep", ["Sale A", "Sale B"], "Sale A, Sale B lên đơn HD002+HD009 mua 2 Gội A1 tặng 4 Ủ A (CT mua 1 tặng 1)")
    r = post(admin, action="save", kind="inv", day=D, key=x["mkey"], data={"note": "ghi chú tay"}, base={"note": x["note"]})
    assert r.status_code == 409 and "Ghi chú đã đổi" in r.json()["detail"]
    assert json.loads(db.one("SELECT data FROM gift_manual")["data"]) == {"km": "sep"}


# ---------------------------------------------------------------------------
# Khoảng nhiều ngày: mỗi ngày theo bản sửa của ngày đó
# ---------------------------------------------------------------------------
def test_khoang_nhieu_ngay_ap_dung_ngay_cua_dong(admin, ready):
    post(admin, action="save", kind="code", day=D, key="QUA1", reason="sửa SL", data={"qty": 7, "note": "ghi chú ngày 10"})
    post(admin, action="add", day=D9, data={"code": "QUB1", "qty": 1, "sellers": "Sale A", "note": "thêm ngày 9"})
    d = day(admin, D9, D)
    a = by(d["codes"])["QUA1"]
    assert (a["qty"], a["net"], a["invoices"], a["days"], a["sellers"]) == (1 + 7, 8, 4, [D9, D], ["Sale A", "Sale B"])
    assert a["note"] == "- Sale A lên đơn HD006 mua 1 Gội A1 tặng 1 Ủ A (CT mua 1 tặng 1)\n- ghi chú ngày 10"
    assert ([m["day"] for m in a["manual"]["days"]], a["manual"]["fields"], a["manual"]["days"][0]["orig"]["qty"]) == ([D], ["qty", "note"], 8)
    assert (a["verdict"], a["bad"], a["cost"]) == ("over", 2, 8 * 15000)
    assert [(x["code"], x["day"]) for x in d["codes"] if x.get("added")] == [("QUB1", D9)]
    R, _ = xl(admin, D9, D)
    assert R["QUA1"][0]["SL Bán"] == 8 and R["QUB1"][0]["Ghi chú"] == "thêm ngày 9"
    a9 = by(day(admin, D9)["codes"])["QUA1"]
    assert (a9["qty"], "manual" in a9) == (1, False) and "QUB1" in by(day(admin, D9)["codes"])
    assert "QUB1" not in by(day(admin)["codes"]) and by(day(admin)["codes"])["QUA1"]["qty"] == 7
    # khoảng không có ngày đã sửa: giữ cách cộng cũ
    assert by(day(admin, "2026-12-08", D9)["codes"])["QUA1"]["qty"] == 1


def test_dang_loc_sale_khong_ap_so_ca_ngay(admin, ready):
    """Sửa dòng mã hàng là số của cả ngày: đang lọc sale / chi nhánh thì giữ số CRM tự tính của phần đang lọc, ghi cờ manual_full_only;
    dòng thêm tay chỉ hiện khi xem mọi hoá đơn."""
    post(admin, action="save", kind="code", day=D, key="QUA1", data={"qty": 7})
    post(admin, action="add", day=D, data={"code": "QUB1", "qty": 1})
    d = day(admin, sale="Sale A")
    a = by(d["codes"])["QUA1"]
    assert (a["qty"], "manual" in a, a["manual_full_only"], d["manual_full"], "QUB1" in by(d["codes"])) == (4, False, True, False, False)
    assert day(admin, branch="Chi nhánh 1")["manual_full"] is False and day(admin)["manual_full"] is True


# ---------------------------------------------------------------------------
# Quyền và kiểm dữ liệu
# ---------------------------------------------------------------------------
def test_quyen_chi_quan_ly_du_lieu_duoc_sua(client, ready):
    body = {"action": "save", "kind": "code", "day": D, "key": "QUA1", "data": {"qty": 7}}
    add_user("gfm.sale", role="sale", sale_name="Sale A")
    s = login(client, "gfm.sale")
    r = s.post("/api/gifts/manual", json=body)
    assert r.status_code == 403 and "quản lý dữ liệu" in r.json()["detail"]
    for code, scope, perms in (("gfm_xem", "all", []), ("gfm_viec", "own", ["task_all"])):     # có trang Hàng tặng, xem mọi HĐ, không quản lý dữ liệu
        _role(code, ["gifts"], scope, perms)
        add_user(code + ".u", role=code)
        assert login(client, code + ".u").post("/api/gifts/manual", json=body).status_code == 403, code
    add_user("gfm.kho", role="kho")                                                         # không có trang Hàng tặng
    r = login(client, "gfm.kho").post("/api/gifts/manual", json=body)
    assert r.status_code == 403 and r.json()["detail"] == "Tài khoản chưa được cấp quyền xem mục này"
    assert rows() == []
    add_user("gfm.kt", role="accountant", display_name="Kế toán Thử")
    k = login(client, "gfm.kt")
    assert (day(k)["can_fix"], day(k)["can_manual"]) == (True, True)
    assert k.post("/api/gifts/manual", json=body).status_code == 200
    assert by(day(k)["codes"])["QUA1"]["manual"]["by"] == "Kế toán Thử"
    add_user("gfm.bgd", role="bgd")
    assert login(client, "gfm.bgd").post("/api/gifts/manual", json={**body, "data": {"qty": 6}}).status_code == 200
    x = db.one("SELECT data, created_by, updated_by FROM gift_manual")
    assert (json.loads(x["data"]), x["created_by"], x["updated_by"]) == ({"qty": 6}, "Kế toán Thử", "gfm.bgd")


def test_kiem_du_lieu_vao(admin, ready):
    base = {"action": "save", "kind": "code", "day": D, "key": "QUA1"}
    add = {"action": "add", "day": D}
    bad = [{**base, "data": {"km": "HÀNG TẶNG THEO CHƯƠNG TRÌNH"}},        # có dấu: ô chọn của file là "TRINH"
           {**base, "data": {"km": "hàng tặng độc quyền"}}, {**base, "data": {"qty": -1}}, {**base, "data": {"qty": "abc"}},
           {**base, "data": {"qty": True}}, {**base, "data": {"verdict": "Sai"}}, {**base, "data": {"note": "x" * 20001}},   # dòng cả ngày
           {**base, "kind": "inv", "key": "HD002|QUA1", "data": {"note": "x" * 3000}},                                   # dòng một hoá đơn
           {**base, "data": {"sellers": [f"Sale {i}" for i in range(51)]}}, {**base, "data": {"note": "x" * 500_001}},
           {**base, "data": "x"}, {**base, "day": "10/12/2026", "data": {"qty": 1}}, {**base, "day": "2026-12-12", "data": {"qty": 1}},
           {**base, "kind": "x"}, {**base, "action": "x"}, {**base, "key": ""}, {**base, "kind": "inv", "key": "HD002", "data": {"note": "x"}},
           {**base, "kind": "inv", "key": "HD002|QUA1", "data": {"qty": 2}}, {**base, "data": {"sellers": ["x" * 61]}},
           {**add, "data": {"code": "KHONGCO", "qty": 1}}, {**add, "data": {"code": "QUB1", "qty": 0}}, {**add, "data": {"code": "", "qty": 1}},
           {**add, "data": {"code": "QUB1", "qty": 1, "km": "KM lạ"}}, {**add, "day": "2026-12-12", "data": {"code": "QUB1", "qty": 1}},
           {"action": "unhide"}, {"action": "update", "day": D, "id": "x", "data": {"code": "QUB1", "qty": 1}}, {**base, "reason": "x" * 301}]
    for b in bad:
        assert admin.post("/api/gifts/manual", json=b).status_code == 400, b
    assert admin.post("/api/gifts/manual", content="không phải JSON", headers={"content-type": "application/json"}).status_code == 400
    for b in ({**base, "key": "KHONG", "data": {"qty": 1}}, {**base, "day": "2026-12-08", "data": {"qty": 1}},
              {**base, "kind": "inv", "key": "HD999|QUA1", "data": {"note": "x"}}, {"action": "unhide", "id": 99}, {"action": "delete", "id": 99}):
        assert admin.post("/api/gifts/manual", json=b).status_code == 404, b
    assert rows() == []
    for km, key in (("HÀNG TẶNG THEO CHƯƠNG TRINH", "hang"), ("HÀNG MANG SANG VP", "vp"), ("sep", "sep"), ("", "none")):   # đúng chữ ô chọn / khoá
        assert post(admin, **{**base, "data": {"km": km, "qty": 7}}).status_code == 200, km
        assert by(day(admin)["codes"])["QUA1"]["km"] == key


def test_bang_sua_tay_duoc_sao_luu(client):
    assert "gift_manual" in backup.TABLES
    cols = {r["name"] for r in db.rows("PRAGMA table_info(gift_manual)")}
    assert {"day", "kind", "rkey", "data", "hidden", "reason", "orig", "created", "created_by", "updated", "updated_by"} <= cols


# ---------------------------------------------------------------------------
# Giao diện (Node, dữ liệu giả): nút ✎, nhãn sửa tay / thêm tay, mục Dòng đã ẩn
# ---------------------------------------------------------------------------
@NODE
def test_giao_dien_nhan_sua_tay_them_tay_va_dong_da_an(tmp_path):
    r = chay(NGAY + """
Object.assign(d.codes[1],{manual:{id:3,day:'2026-12-24',by:'Kế toán A',at:'2026-12-25T08:05',why:'KiotViet ghi nhầm',fields:['qty','note'],orig:{qty:6,note:'ghi chú CRM'},stale:false}});
const add={code:'QUA9',name:'Quà thêm',qty:2,sellers:['Sale B'],note:'thêm tay',verdict:'ok',km_text:'',added:{id:7,day:'2026-12-24',by:'Kế toán A',at:'2026-12-25T08:10',inv:'HD9',why:'quà tặng tay'}};
R.ql=gfCodeRow(d.codes[1],true,false);R.xem=gfCodeRow(d.codes[1],false,false);R.tron=gfCodeRow(d.codes[0],true,false);R.tron0=gfCodeRow(d.codes[0]);
R.them=gfCodeRow(add,true,true);R.them_xem=gfCodeRow(add,false,false);R.tip=gfmTip(d.codes[1].manual);
R.nhieu=gfmTip({days:[{day:'2026-12-23',by:'A',fields:['qty'],orig:{qty:1}},{day:'2026-12-24',by:'B',fields:['km'],orig:{km:'hang'},stale:true}]});
R.ten=gfmNames([' Sale A, Sale B;Sale A\\n ','Sale C']);R.gt=[gfmVal('km','none'),gfmVal('km','dq'),gfmVal('km','HÀNG TẶNG ĐỘC QUYỀN, HÀNG MANG SANG VP'),gfmVal('verdict','over'),gfmVal('sellers',[])];
const H={hidden:[{id:5,kind:'code',key:'QZ9',day:'2026-12-24',code:'QZ9',name:'Quà Z',qty:1,invoices:['HD5'],by:'Kế toán A',at:'2026-12-25T08:00',why:'bao bì'},
  {id:6,kind:'inv',key:'HD7|QK2',day:'2026-12-24',code:'QK2',name:'Cọ K',qty:2,invoices:['HD7'],customer:'Khách 7',by:'Kế toán A',at:'',why:''}]};
R.an=gfmHidBox(H,true);R.an_xem=gfmHidBox(H,false);R.an_rong=[gfmHidBox({},true),gfmHidBox(null,false)];
const gi=d.groups[1].gifts[0];Object.assign(gi,{mkey:'HD2|QUA2',manual:{id:9,by:'Kế toán A',at:'2026-12-25T09:00',fields:['verdict'],orig:{verdict:'over'}}});
R.hd=gfInvRow(d.groups[1],gi,true,'',true);R.hd_xem=gfInvRow(d.groups[1],gi,true,'',false);R.hd_tron=gfInvRow(d.groups[0],d.groups[0].gifts[0],false,'',false);
R.loc=gfmTag({code:'QUA1',manual_full_only:true,inv_manual:2},'code');R.km=[gfmKmSel('dq',''),gfmKmSel('','CRM tự chọn theo file luật')];""", tmp_path)
    q = r["ql"]                                                     # quản lý: cột ✎ (không mở xem hoá đơn khi bấm), nhãn sửa tay, ô đã sửa có vạch
    assert "gfmEdit('code',this.dataset.k)" in q and 'data-k="QUA2"' in q and "event.stopPropagation()" in q and ">✎</button>" in q
    assert '<td class="r gfmed"><b>5</b></td>' in q and '<td class="gfnote gfmed">' in q and '<td class="small gfkd">Sale C, Sale B</td>' in q
    assert ">sửa tay</button>" in q and "Sửa tay bởi Kế toán A lúc 25/12 08:05 — KiotViet ghi nhầm" in q
    assert "✎" not in r["xem"] and ">sửa tay</button>" in r["xem"]                           # chỉ xem: vẫn thấy nhãn sửa tay
    assert "gfmtag" not in r["tron"] and ">✎</button>" in r["tron"] and r["tron0"] == gfrow_old(r["tron0"])
    assert r["tip"] == ("Sửa tay bởi Kế toán A lúc 25/12 08:05 — KiotViet ghi nhầm\n· SL tặng — CRM tự điền: 6\n· Ghi chú — CRM tự điền: ghi chú CRM")
    assert r["nhieu"].split("\n") == ["23/12: Sửa tay bởi A", "· SL tặng — CRM tự điền: 1", "24/12: Sửa tay bởi B",
                                      "· KM — CRM tự điền: HÀNG TẶNG THEO CHƯƠNG TRINH", "(CRM đã tính lại khác lúc sửa — nên xem lại)"]
    t = r["them"]                                                   # dòng thêm tay: bấm để sửa / xoá, nhãn thêm tay (nhiều ngày: kèm ngày)
    assert 'class="gfr gfmadd" data-a="7"' in t and "gfmAdd(+this.dataset.a)" in t and "gfToCode" not in t and ">thêm tay 24/12<" in t
    assert "Thêm tay bởi Kế toán A lúc 25/12 08:10 · ngày 24/12/2026 · HĐ HD9 — quà tặng tay" in t
    assert "gfmAdd" not in r["them_xem"] and ">thêm tay<" in r["them_xem"] and "gfToCode" not in r["them_xem"]
    assert r["ten"] == ["Sale A", "Sale B", "Sale C"]
    assert r["gt"] == ["(để trống)", "HÀNG TẶNG ĐỘC QUYỀN", "HÀNG TẶNG ĐỘC QUYỀN, HÀNG MANG SANG VP", "Tặng thừa", "(trống)"]
    a = r["an"]
    assert "Dòng đã ẩn (2)" in a and a.count("gfmUnhide(+this.dataset.i)") == 2 and 'data-i="5"' in a and ">cả ngày, mọi hoá đơn<" in a
    assert ">một hoá đơn<" in a and "Khách 7" in a and ">bao bì<" in a and "Bỏ ẩn" not in r["an_xem"] and r["an_rong"] == ["", ""]
    h = r["hd"]
    assert "gfmEdit('inv',this.dataset.k)" in h and 'data-k="HD2|QUA2"' in h and '<td class="gfres gfmed">' in h and ">sửa tay</button>" in h
    assert "✎" not in r["hd_xem"] and ">sửa tay</button>" in r["hd_xem"] and "gfmtag" not in r["hd_tron"] and "gfmc" not in r["hd_tron"]
    assert ">2 HĐ sửa tay<" in r["loc"] and ">có sửa tay<" in r["loc"]
    assert '<option value="dq" selected>HÀNG TẶNG ĐỘC QUYỀN</option>' in r["km"][0] and '<option value="none">(để trống)</option>' in r["km"][0]
    assert r["km"][1].startswith('<option value="*" selected>CRM tự chọn theo file luật</option>') and " selected" not in r["km"][1][60:]


@NODE
def test_giao_dien_chi_gui_o_da_doi_muc_an_va_loi_giai(tmp_path):
    r = chay(NGAY + """
const I={qty:'8',sellers:'Sale A\\nSale B',note:'ghi chú',km:'hang',verdict:'over',why:''};
R.km=gfmDiff(I,{...I,km:'dq'},'code');R.giu=gfmDiff(I,{...I,km:'*'},'code');R.khong=gfmDiff(I,{...I,why:'lý do'},'code');
R.nhieu=gfmDiff(I,{...I,qty:'7',sellers:'Sale C',note:'',km:'none',verdict:'ok'},'code');R.hd=gfmDiff(I,{...I,qty:'7',verdict:'ok'},'inv');
R.base=[gfmBase(d.codes[1],'code'),gfmBase(d.groups[1].gifts[0],'inv'),gfmBase(null,'inv')];
R.same=[gfmSame('qty','8',8),gfmSame('sellers',['Sale A','Sale B'],'Sale A, Sale B'),gfmSame('note','a  \\r\\nb\\n','a\\nb'),gfmSame('km','hang','dq'),gfmSame('qty',8,10)];
R.nt=gfmNt(' a \\r\\n b  \\n\\n');
const H={hidden:[{id:5,kind:'code',key:'QZ9',day:'2026-12-24',code:'QZ9',name:'Quà Z',qty:1,invoices:['HD5'],by:'Kế toán A',at:'',why:''}]};
R.mo=gfmHidBox(H,true,true);R.gap=gfmHidBox(H,true,false);
const g={key:'i:HD2',verdict:'ok',crm_verdict:'over',gifts:[{code:'QUA2',short:'Cọ giả',verdict:'ok',manual:{fields:['verdict','km'],orig:{verdict:'over'},why:'sếp duyệt',by:'Kế toán A',at:'2026-12-25T09:00'}},
  {code:'QUA3',verdict:'none',manual:{fields:['note'],orig:{verdict:'none'}}}]};
R.vl=gfmVLine(g);R.ved=g.gifts.map(gfmVEd);R.vl0=gfmVLine(d.groups[0]);
R.cv=[gfmCrmV(g),gfmCrmV(d.groups[1]),gfmCrmV({verdict:'ok',gifts:[{verdict:'ok',manual:{fields:['verdict'],orig:{verdict:'ok'}}}]})];""", tmp_path)
    # chỉ ô đã đổi so với lúc mở cửa sổ; KM "giữ nguyên" (nhiều nhãn) không gửi; dòng hoá đơn không có SL
    assert r["km"] == {"km": "HÀNG TẶNG ĐỘC QUYỀN"} and r["giu"] == {} and r["khong"] == {}
    assert r["nhieu"] == {"qty": "7", "sellers": ["Sale C"], "note": "", "km": "", "verdict": "ok"} and r["hd"] == {"verdict": "ok"}
    b = r["base"]                                                    # base = giá trị dòng lúc mở (dòng mã hàng: KM theo chữ km_text)
    assert (b[0]["qty"], b[0]["sellers"], b[0]["km"], b[0]["verdict"]) == (5, ["Sale C", "Sale B"], "HÀNG TẶNG THEO CHƯƠNG TRINH, HÀNG TẶNG ĐỘC QUYỀN", "over")
    assert b[0]["note"].startswith("- KD Sale C lên đơn HD2+HD3.01")
    assert (b[1]["qty"], b[1]["sellers"], b[1]["km"], b[1]["verdict"]) == (4, ["Sale C"], "hang", "over")
    assert b[2] == {"sellers": [], "note": "", "km": "none", "verdict": "ok"}
    assert r["same"] == [True, True, True, False, False] and r["nt"] == "a\n b"
    # mục "Dòng đã ẩn": vẽ lại bảng giữ trạng thái mở (nhớ qua ontoggle)
    assert '<details class="wkhow gfmhid" open ontoggle="state.gfmHidOpen=this.open">' in r["mo"]
    assert '<details class="wkhow gfmhid" ontoggle="state.gfmHidOpen=this.open">' in r["gap"]
    # chi tiết hoá đơn đã sửa kết quả: hộp lời giải theo kết quả CRM + dòng ai sửa thành gì
    assert r["vl"] == '<div class="gfbox good">Sửa tay kết quả Cọ giả: Tặng thừa → Đúng — sếp duyệt · Kế toán A lúc 25/12 09:00</div>'
    assert r["ved"] == [True, False] and r["vl0"] == "" and r["cv"] == ["over", "over", "ok"]


def test_noi_day_sua_tay():
    assert ".gftbl td.gfmc,.gftbl th.gfmc{position:sticky;right:0}" in SRC        # cột ✎ ghim mép phải khung bảng (màn 1366 vẫn thấy)
    s = khoi("async function gfmSave(", "async function gfmReset(")
    assert "gfmDiff(I,F,E.kind)" in s and "body:{action:'save',kind:E.kind,day:E.day,key:E.key,data,base," in s and "/^CRM vừa tính lại/" in s
    e = khoi("async function gfmEdit(", "async function gfmSave(")
    assert "state.gfmE.init=gfmRead(kind)" in e and "gfmSame(k,(again.base||{})[k],B[k])" in e
    assert "gfmHidBox(d,mgr,!!state.gfmHidOpen)" in SRC
    o = khoi("function gfOpen(", "function gfCopyNote(")
    assert "GF_V[gfmCrmV(g)]" in o and "${mv?'CRM tính: ':''}${esc(g.explain)}" in o and "${gfmVLine(g)}" in o
    assert "${x.why&&gfmVEd(x)?'CRM tính: ':''}" in o


def gfrow_old(s):
    """Dòng thường (không sửa tay, không quyền sửa): giữ nguyên markup cũ — không có nhãn / cột mới."""
    assert "gfmtag" not in s and "gfmc" not in s and "gfmed" not in s and s.endswith("</td></tr>")
    return s
