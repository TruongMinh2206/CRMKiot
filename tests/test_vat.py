"""Đối chiếu VAT — app/vat.py: đọc file "Tổng hợp tồn kho" MISA / "Xuất nhập tồn" KiotViet, ghép mã (trùng mã, bỏ đuôi, ghép tay), quy đổi
đơn vị (đoán từ tên "(10M/Set)" / đặt tay), tách bán / tồn có VAT – không VAT, nhóm mã, nhãn tên (VAT) / XVAT, nguồn tồn KiotViet cuối kỳ
(file > bản CRM tự lưu > tồn hiện tại > ước tính tính ngược bằng phiếu nhập KiotViet), phần phải có VAT theo nhãn tên, quyền trang / quyền sửa,
Excel, lưu tồn KiotViet mỗi ngày khi đồng bộ. Mã, tên hàng đều là giả."""
import base64
import io
import json

import openpyxl
import pytest

from app import backup, config, db, sync, vat, work
from conftest import add_user, login

D1, D2 = "2026-12-01", "2026-12-05"
# mã: (tên KiotViet, nhóm hàng, tồn hiện tại)
PRODUCTS = {"SP101": ("Kem A 50ml XVAT(108L/Thùng)", "Kem", 30), "SP102": ("Mặt nạ B (10M/Set)(50S/TH) (VAT)", "Mặt nạ", 5),
            "SP103": ("Serum C 30ml", "Serum", 40), "SP900": ("Tem QR C", "Tem Phụ", 1000), "SP104": ("Gội D 500ml (VAT)", "Gội xả", 8),
            "SP105": ("Sữa tắm E", "Sữa tắm", 0), "8801234567890": ("Toner F", "Toner", 3), "SP106": ("Son G XVAT (D)", "Son", 4)}
# dòng MISA: (mã, tên, ĐVT, đầu kỳ, nhập, xuất, cuối kỳ) — mã vạch ghi dạng số như MISA xuất
MISA = [("SP101", "Kem dưỡng A", "Hộp", 26, 0, 6, 20), ("SP102_ vat cũ", "Mặt nạ B", "Miếng", 130, 0, 30, 100),
        ("SP104", "Dầu gội D", "Chai", 4, 0, 4, 0), ("SP105", "Sữa tắm E", "Chai", 12, 0, 0, 12),
        (8801234567890, "Toner F", "Chai", 3, 0, 0, 3), ("VT9", "Hàng lạ", "Cái", 7, 0, 0, 7)]


def misa_xlsx(rows=MISA, d1="01/12/2026", d2="05/12/2026"):
    """File giống báo cáo Tổng hợp tồn kho của MISA: tiêu đề, dòng kỳ, tiêu đề 2 tầng (nhóm + Số lượng / Giá trị), dòng "Số dòng = n"."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Báo cáo"
    ws.append(["TỔNG HỢP TỒN KHO"])
    ws.append([f"Từ ngày {d1} đến ngày {d2}"] if d1 else [""])
    ws.append(["Mã hàng", "Tên hàng", "ĐVT", "Đầu kỳ", None, "Nhập kho", None, "Xuất kho", None, "Cuối kỳ", None])
    ws.append([None, None, None, "Số lượng", "Giá trị", "Số lượng", "Giá trị", "Số lượng", "Giá trị", "Số lượng", "Giá trị"])
    for c, n, u, q0, qi, qo, q1 in rows:
        ws.append([c, n, u, q0, q0 * 1000, qi, qi * 1000, qo, qo * 1000, q1, q1 * 1000])
    ws.append([f"Số dòng = {len(rows)}", None, None, 1, 1, 1, 1, 1, 1, 1, 1])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def kiot_xlsx(stock, d1="01/12/2026", d2="05/12/2026"):
    """File giống "Xuất nhập tồn" KiotViet: tiêu đề một tầng, cột Tồn cuối kỳ."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Báo cáo xuất nhập tồn"])
    ws.append([f"Từ ngày {d1} đến ngày {d2}"])
    ws.append(["Mã hàng", "Tên hàng", "Tồn đầu kỳ", "Giá trị đầu kỳ", "SL Nhập", "Giá trị nhập", "SL xuất", "Giá trị xuất", "Tồn cuối kỳ", "Giá trị cuối kỳ"])
    for c, q in stock.items():
        ws.append([c, PRODUCTS.get(c, ("?",))[0], 0, 0, 0, 0, 0, 0, q, 0])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def b64(data):
    return base64.b64encode(data).decode()


def seed():
    with db.cursor() as con:
        for i, (c, (n, cat, oh)) in enumerate(PRODUCTS.items(), 1):
            con.execute("INSERT INTO products(id,code,name,category_name,on_hand,is_active) VALUES(?,?,?,?,?,1)", (i, c, n, cat, oh))
        sales = [(1, "SP101", 11, "2026-12-02 10:00:00"), (2, "SP102", 5, "2026-12-03 09:00:00"), (3, "SP103", 7, "2026-12-04 15:00:00"),
                 (4, "SP104", 2, "2026-12-05 23:30:00"), (5, "SP101", 50, "2026-12-06 08:00:00")]      # HĐ 5: ngoài kỳ
        for iid, c, q, when in sales:
            con.execute("INSERT INTO invoices(id,code,purchase_date,status,total) VALUES(?,?,?,1,0)", (iid, f"HD{iid}", when))
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_code,product_name,quantity,price,sub_total) VALUES(?,0,?,?,?,0,0)",
                        (iid, c, PRODUCTS[c][0], q))
        con.execute("INSERT INTO invoices(id,code,purchase_date,status,total) VALUES(9,'HD9','2026-12-03 10:00:00',2,0)")      # đã huỷ
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_code,quantity,price,sub_total) VALUES(9,0,'SP103',100,0,0)")
        con.execute("INSERT INTO returns(id,code,return_date,status) VALUES(1,'TH1','2026-12-04 11:00:00',1)")
        con.execute("INSERT INTO return_details(return_id,line,product_code,quantity) VALUES(1,0,'SP101',1)")


def snap(d=D2, stock=None):
    with db.cursor() as con:
        for i, (c, (n, cat, oh)) in enumerate(PRODUCTS.items(), 1):
            q = (stock or {}).get(c, oh)
            if q:
                con.execute("INSERT INTO kv_stock_daily(d,product_id,code,on_hand) VALUES(?,?,?,?)", (d, i, c, q))
    vat._bump()                     # thật: tồn chỉ đổi khi đồng bộ (last_sync / stock_at đổi → bộ nhớ tạm tự bỏ); ở đây ghi thẳng DB


@pytest.fixture()
def ready(admin, monkeypatch):
    monkeypatch.setattr(vat, "_today", lambda: "2026-12-11")
    seed()
    r = admin.post("/api/vat/upload", json={"src": "misa", "name": "TONG_HOP_TON_KHO tuần 1.xlsx", "data": b64(misa_xlsx())})
    assert r.status_code == 200, r.text
    return admin, r.json()["id"]


def rows_by(d):
    return {r["code"] or r["misa"][0]["code"]: r for r in d["rows"]}


def test_doc_so_va_nhan_ten():
    assert vat._num("1.234") == 1234 and vat._num("1,5") == 1.5 and vat._num("(12)") == -12 and vat._num("1.234,5") == 1234.5
    assert vat._num("") == 0 and vat._num("abc") is None and vat._num(7) == 7
    assert vat._label("Kem A XVAT(108L/Thùng)") == "xvat"                          # XVAT = bắt buộc xuất VAT and vat._label("Tinh chất X VAT (50L)") == "xvat"
    assert vat._label("Kem B (VAT)(D)") == "vat" and vat._label("Medipeel (Tem-VAT)") == "vat" and vat._label("Serum thường") == ""
    assert vat._strip("SP508192_ cũ") == "SP508192" and vat._strip("5061014610765- Vat cũ") == "5061014610765" and vat._strip("Sp508687.1") == "SP508687"
    assert vat._guess_factor("Miếng", "Set Mặt Nạ (10M/Set)(50S/TH)") == 10 and vat._guess_factor("Miếng", "Mặt nạ (10M/1 Bịch)") == 10
    assert vat._guess_factor("Gói", "Bông Tẩy Trang (225M/Túi)") is None and vat._guess_factor("Hộp", "Mặt nạ (5M/HỘP)") is None


def test_doc_file_misa_hai_tang_tieu_de():
    p = vat.parse(misa_xlsx())
    assert (p["d1"], p["d2"]) == (D1, D2) and len(p["rows"]) == len(MISA)           # bỏ dòng "Số dòng = …"
    by = {r["code"]: r for r in p["rows"]}
    assert by["8801234567890"]["q1"] == 3                                            # mã vạch ô số → chuỗi, không ".0"
    assert by["SP102_ vat cũ"] == {"code": "SP102_ vat cũ", "name": "Mặt nạ B", "unit": "Miếng", "q0": 130, "v0": 130000, "qi": 0, "vi": 0,
                                   "qo": 30, "vo": 30000, "q1": 100, "v1": 100000}
    k = vat.parse(kiot_xlsx({"SP101": 30, "SP103": 40}))
    assert (k["d1"], k["d2"]) == (D1, D2) and {r["code"]: r["q1"] for r in k["rows"]} == {"SP101": 30, "SP103": 40}
    with pytest.raises(ValueError):
        vat.parse(b"not an excel file")


def test_tach_ban_va_ton_co_vat_khong_vat(ready):
    c, fid = ready
    snap()
    d = c.get(f"/api/vat/report?file={fid}").json()
    assert d["stock"]["src"] == "snap" and d["file"]["d2"] == D2
    R = rows_by(d)
    a = R["SP101"]                     # bán 11 − trả 1 (HĐ huỷ, HĐ ngoài kỳ không tính); MISA xuất 6
    assert (a["ks"], a["s_vat"], a["s_novat"], a["k1"], a["t_vat"], a["t_novat"], a["grp"]) == (10, 6, 4, 30, 20, 10, "both")
    assert a["label"] == "xvat" and "xvat_novat" in a["flags"] and "xvat_none" not in a["flags"]    # XVAT bán 10, MISA xuất 6 → 4 bán không VAT
    b = R["SP102"]                     # mã MISA "SP102_ vat cũ" bỏ đuôi; 100 miếng = 10 set (CRM đoán theo "(10M/Set)")
    assert b["misa"][0]["how"] == "strip" and b["misa"][0]["guess"] and b["misa"][0]["factor"] == 10 and "guess" in b["flags"]
    assert (b["m_q1"], b["m_qo"], b["s_vat"], b["s_novat"], b["t_vat"], b["t_extra"]) == (10, 3, 3, 2, 5, 5)
    assert R["SP103"]["grp"] == "kiot_only" and R["SP103"]["t_novat"] == 40 and R["SP103"]["s_novat"] == 7
    assert R["SP104"]["grp"] == "kiot_novat" and "vat_none" in R["SP104"]["flags"] and R["SP104"]["s_extra"] == 2
    assert R["SP105"]["grp"] == "misa_only" and R["SP105"]["t_extra"] == 12
    assert R["8801234567890"]["grp"] == "both" and R["8801234567890"]["misa"][0]["how"] == "same"
    assert R["SP106"]["grp"] == "kiot_only" and R["SP106"]["flags"] == ["xvat_none"]                  # XVAT còn hàng, MISA không có
    assert R["VT9"]["grp"] == "unmatched" and "SP900" not in R                       # Tem phụ không tính (mặc định)
    t = d["totals"]
    assert (t["sold"], t["s_vat"], t["s_novat"], t["s_extra"]) == (24, 11, 13, 2)
    assert (t["stock"], t["t_vat"], t["t_novat"], t["t_extra"], t["codes_stock"], t["codes_vat"]) == (90, 28, 62, 17, 6, 3)
    assert t["s_vat_pct"] == round(11 / 24 * 100, 1) and t["t_vat_pct"] == round(28 / 90 * 100, 1) and t["unmatched"] == 1
    assert t["flags"]["xvat_novat"] == 1 and t["flags"]["xvat_none"] == 1 and t["flags"]["vat_none"] == 1
    # theo nhãn tên: XVAT (SP101 bán 10, SP106) + (VAT) (SP102 bán 5, SP104 bán 2) = phải có VAT; chưa xuất VAT: SP101 4 + SP102 2
    assert (t["s_must"], t["s_must_novat"], t["s_must_pct"], t["s_must_novat_pct"]) == (17, 6, round(17 / 24 * 100, 1), 25.0)
    assert (t["t_must"], t["t_must_pct"]) == (47, round(47 / 90 * 100, 1))       # tồn: SP101 30 + SP102 5 + SP104 8 + SP106 4
    assert d["excluded"] == {"n": 1, "k1": 1000, "ks": 0}
    g = {k: v["n"] for k, v in d["groups"].items()}
    assert g == {"both": 3, "kiot_novat": 1, "kiot_only": 2, "misa_only": 1, "none": 0, "nostock": 0, "unmatched": 1}
    L = {x["key"]: (x["codes"], x["codes_vat"]) for x in d["labels"]}
    assert L == {"xvat": (2, 1), "vat": (2, 1), "": (2, 1)}
    C = [x["text"] for x in d["concl"]]
    assert any("Tồn KiotViet cuối kỳ 90" in x for x in C) and any("1 mã MISA chưa ghép" in x for x in C)
    assert "Hàng XVAT (bắt buộc xuất VAT): bán không VAT 4 (1 mã, KiotViet bán nhiều hơn MISA xuất); 1 mã còn hàng mà MISA hết VAT." in C
    assert ("Theo nhãn tên KiotViet, hàng phải có VAT (XVAT + (VAT)) chiếm 71% bán; theo MISA đã xuất VAT 46%. "
            "Hàng phải có VAT mà chưa xuất VAT: 6 (25,0% bán).") in C


def test_nguon_ton_kiotviet_cuoi_ky(ready):
    c, fid = ready
    d = c.get(f"/api/vat/report?file={fid}").json()
    assert d["stock"] is None and not d["totals"]["has_stock"] and d["totals"]["sold"] == 24      # chưa có tồn: phần bán vẫn tính
    assert all(r["grp"] in ("nostock", "unmatched") for r in d["rows"]) and any("Chưa có tồn KiotViet" in x["text"] for x in d["concl"])
    snap()
    assert c.get(f"/api/vat/report?file={fid}").json()["stock"]["src"] == "snap"
    r = c.post("/api/vat/upload", json={"src": "kiot", "name": "XNT.xlsx", "data": b64(kiot_xlsx({"SP101": 25, "SP103": 1}))})
    assert r.status_code == 200 and r.json()["n"] == 2
    d = c.get(f"/api/vat/report?file={fid}").json()                  # file KiotViet cùng ngày cuối được ưu tiên
    assert d["stock"]["src"] == "file" and rows_by(d)["SP101"]["k1"] == 25 and rows_by(d)["SP102"]["k1"] == 0
    # kỳ kết thúc hôm nay: tồn hiện tại
    r = c.post("/api/vat/upload", json={"src": "misa", "name": "tuan2.xlsx", "data": b64(misa_xlsx(d1="06/12/2026", d2="11/12/2026"))})
    d = c.get(f"/api/vat/report?file={r.json()['id']}").json()
    assert d["stock"]["src"] == "live" and rows_by(d)["SP103"]["k1"] == 40
    assert [p["d2"] for p in d["trend"]] == [D2, "2026-12-11"]
    assert c.get("/api/vat/report").json()["file"]["d2"] == "2026-12-11"               # mặc định: kỳ mới nhất


def test_tai_lai_cung_ky_thay_file_cu_va_file_khong_ghi_ky(ready):
    c, fid = ready
    r = c.post("/api/vat/upload", json={"src": "misa", "name": "lai.xlsx", "data": b64(misa_xlsx(MISA[:2]))})
    assert r.status_code == 200
    F = [f for f in c.get("/api/vat/files").json()["files"] if f["src"] == "misa"]
    assert len(F) == 1 and F[0]["n"] == 2 and not db.rows("SELECT 1 FROM vat_rows WHERE file_id=?", (fid,))
    no_ky = b64(misa_xlsx(d1=None))
    r = c.post("/api/vat/upload", json={"src": "misa", "name": "x.xlsx", "data": no_ky})
    assert r.status_code == 400 and "chọn ngày" in r.json()["detail"]
    r = c.post("/api/vat/upload", json={"src": "misa", "name": "x.xlsx", "data": no_ky, "d1": "2026-11-01", "d2": "2026-11-30"})
    assert r.status_code == 200 and (r.json()["d1"], r.json()["d2"]) == ("2026-11-01", "2026-11-30")
    assert c.post("/api/vat/upload", json={"src": "abc", "data": no_ky}).status_code == 400
    assert c.post("/api/vat/upload", json={"src": "misa", "data": b64(b"xx")}).status_code == 400
    fid2 = r.json()["id"]
    assert c.delete(f"/api/vat/files/{fid2}").status_code == 200 and not db.one("SELECT 1 x FROM vat_files WHERE id=?", (fid2,))


def test_ghep_tay_quy_doi_bo_qua(ready):
    c, fid = ready
    snap()
    assert c.post("/api/vat/map", json={"misa_code": "VT9", "kiot_code": "SP999"}).status_code == 400     # mã KiotViet không có
    assert c.post("/api/vat/map", json={"misa_code": "VT9", "kiot_code": "sp103"}).status_code == 200
    d = c.get(f"/api/vat/report?file={fid}").json()
    R = rows_by(d)
    assert "VT9" not in R and R["SP103"]["grp"] == "both" and R["SP103"]["m_q1"] == 7 and R["SP103"]["misa"][0]["how"] == "map"
    assert d["totals"]["unmatched"] == 0
    assert c.post("/api/vat/map", json={"misa_code": "SP102_ vat cũ", "factor": "5"}).status_code == 200        # đặt tay: không còn "CRM đoán"
    b = rows_by(c.get(f"/api/vat/report?file={fid}").json())["SP102"]
    assert b["m_q1"] == 20 and b["misa"][0]["set"] and "guess" not in b["flags"]
    assert c.post("/api/vat/map", json={"misa_code": "SP102_ vat cũ", "factor": "0"}).status_code == 400
    assert c.post("/api/vat/map", json={"misa_code": "VT9", "skip": True, "note": "không phải hàng bán"}).status_code == 200
    d = c.get(f"/api/vat/report?file={fid}").json()
    assert [m["code"] for m in d["ignored"]] == ["VT9"] and "VT9" not in rows_by(d) and rows_by(d)["SP103"]["grp"] == "kiot_only"
    assert c.post("/api/vat/map", json={"misa_code": "VT9"}).status_code == 200                                   # trả về CRM tự ghép
    assert rows_by(c.get(f"/api/vat/report?file={fid}").json())["VT9"]["grp"] == "unmatched"
    r = c.post("/api/vat/cfg", json={"add_code": "sp103"})
    assert r.status_code == 200 and r.json()["skip_codes"] == ["SP103"]
    d = c.get(f"/api/vat/report?file={fid}").json()
    assert "SP103" not in rows_by(d) and d["excluded"]["n"] == 2 and json.loads(db.get_meta("vat_cfg"))["skip_codes"] == ["SP103"]
    c.post("/api/vat/cfg", json={"remove_code": "SP103", "skip_cats": []})
    d = c.get(f"/api/vat/report?file={fid}").json()
    assert "SP103" in rows_by(d) and "SP900" in rows_by(d) and d["excluded"]["n"] == 0


def test_nghi_lech_don_vi_va_goi_y(client):
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name,on_hand,is_active,cost) VALUES(1,'SP201','Mặt nạ G Hộp',10,1,50000)")
        con.execute("INSERT INTO invoices(id,code,purchase_date,status) VALUES(1,'HD1','2026-12-02 10:00:00',1)")
        con.execute("INSERT INTO invoice_details(invoice_id,line,product_code,quantity,sub_total) VALUES(1,0,'SP201',20,2000000)")
    fid = vat.save_file("misa", "a.xlsx", {"d1": D1, "d2": D2, "warn": [], "rows": [
        {"code": "SP201", "name": "Mặt nạ G", "unit": "Hộp", "q0": 200, "v0": 0, "qi": 0, "vi": 0, "qo": 100, "vo": 0, "q1": 100, "v1": 0}]},
        {"username": "admin"})
    r = rows_by(vat.compute(fid))["SP201"]
    assert "unit" in r["flags"] and r["unit_hint"] == 5                            # MISA xuất 100 = 5 × 20 bán KiotViet
    assert (r["amt"], r["cost"]) == (2000000, 50000)                              # doanh thu kỳ, giá vốn đơn vị — trang xem theo tiền


def test_quyen_xem_va_sua(client, monkeypatch):
    monkeypatch.setattr(vat, "_today", lambda: "2026-12-11")
    roles = {r["code"]: json.loads(r["pages"]) for r in db.rows("SELECT code, pages FROM roles")}
    assert "vat" in roles["accountant"] and "vat" in roles["bgd"] and "vat" not in roles["sale"] and "vat" not in roles["lead"]
    add_user("ke.toan", role="accountant")
    add_user("sale.a", role="sale", sale_name="Sale A")
    add_user("kho.a", role="kho")
    with db.cursor() as con:
        con.execute("UPDATE roles SET pages=? WHERE code='kho'", (json.dumps(roles["kho"] + ["vat"]),))
    login(client, "sale.a")
    assert client.get("/api/vat/report").status_code == 403 and client.get("/api/vat/files").status_code == 403
    login(client, "kho.a")                                       # có trang, không có quyền Quản lý dữ liệu: chỉ xem
    assert client.get("/api/vat/report").json()["empty"] is True
    assert client.post("/api/vat/upload", json={"src": "misa", "data": b64(misa_xlsx())}).status_code == 403
    assert client.post("/api/vat/map", json={"misa_code": "VT9", "skip": True}).status_code == 403
    assert client.post("/api/vat/cfg", json={"add_code": "SP1"}).status_code == 403
    login(client, "ke.toan")
    r = client.post("/api/vat/upload", json={"src": "misa", "name": "a.xlsx", "data": b64(misa_xlsx())})
    assert r.status_code == 200 and client.get("/api/vat/report").json()["can_edit"] is True
    x = client.get(f"/api/vat/export?file={r.json()['id']}")
    assert x.status_code == 200 and "spreadsheetml" in x.headers["content-type"]
    wb = openpyxl.load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames[:2] == ["Doi chieu VAT", "Tong hop"] and wb["Doi chieu VAT"]["A1"].value == "Mã KiotViet"
    login(client, "kho.a")                                       # xem được kỳ kế toán vừa tải, không sửa được
    assert client.get("/api/vat/report").json()["can_edit"] is False


def test_sao_luu_khai_bao():
    assert {"vat_files", "vat_rows", "vat_map", "kv_stock_daily"} <= set(backup.TABLES)
    assert {"vat_cfg", "vat_page_v1"} <= set(backup.SETTING_KEYS)


def test_dong_bo_luu_ton_cuoi_ngay(client, monkeypatch):
    class Kiot:
        def branches(self):
            return [{"id": 1, "branchName": "Kho 1"}, {"id": 2, "branchName": "Kho 2"}]

        def users(self):
            return []

        def customers(self, frm=None):
            return []

        def products(self, frm=None):
            return [{"id": 1, "code": "SP1", "name": "Hàng 1", "inventories": [{"branchId": 1, "onHand": 5}, {"branchId": 2, "onHand": 7}]},
                    {"id": 2, "code": "SP2", "name": "Hàng 2 hết", "inventories": [{"branchId": 1, "onHand": 0}]}]
    monkeypatch.setattr(sync, "KiotClient", Kiot)
    for f in ("_sync_invoices", "_sync_orders", "_sync_returns"):
        monkeypatch.setattr(sync, f, lambda k, **kw: 0)
    monkeypatch.setattr(sync, "_sync_cashflow", lambda k, days=40: None)
    monkeypatch.setattr(sync, "_sync_cashbook", lambda k: None)
    monkeypatch.setattr(backup, "restore_customer_manual", lambda: None)
    monkeypatch.setattr(sync, "_heavy_at", [0.0])
    monkeypatch.setattr(sync, "_last_fp", [None])
    for k, v in (("verified_v1", "1"), ("returns_filled", "1")):
        db.set_meta(k, v)
    assert sync.sync_all()["ok"]
    today = work.today().isoformat()                              # ngày VN của CRM (bài kiểm tra: đồng hồ giả)
    assert db.rows("SELECT d, product_id, code, on_hand FROM kv_stock_daily") == [{"d": today, "product_id": 1, "code": "SP1", "on_hand": 12}]
    assert sync.sync_all()["ok"]                                  # lượt sau trong ngày ghi đè, không nhân đôi
    assert db.one("SELECT COUNT(*) n FROM kv_stock_daily")["n"] == 1


class FakeMoves:
    """KiotViet giả cho phiếu nhập / trả hàng nhập: ghi lại tham số lọc của từng lần gọi."""
    def __init__(self, po, pr):
        self.po, self.pr, self.calls = po, pr, []

    def iter_pages(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        return list(self.po if path == "purchaseorders" else self.pr)


def po(i, when, status, lines):
    return {"id": i, "code": f"PN{i}", "purchaseDate": when, "status": status, "branchId": 1,
            "purchaseOrderDetails": [{"productId": 0, "productCode": c, "quantity": q} for c, q in lines]}


def test_uoc_tinh_ton_ngay_da_qua(ready, monkeypatch):
    c, fid = ready                                   # kỳ 01–05/12, hôm nay 11/12, chưa có file / bản lưu ngày 05/12
    started = []
    monkeypatch.setattr(config, "KIOT_CLIENT_ID", "x")
    monkeypatch.setattr(vat, "moves_async", lambda: started.append(1) or True)
    d = c.get(f"/api/vat/report?file={fid}").json()
    assert d["stock"] is None and d["stock_wait"] == "wait" and started              # chưa lấy phiếu nhập → lấy ngay ở luồng nền
    assert any("Đang lấy phiếu nhập hàng KiotViet" in x["text"] for x in d["concl"])
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name,on_hand,is_active,kind) VALUES(50,'SV1','Dịch vụ gói',0,1,3)")
        for iid, code, q, when in ((20, "SP103", 3, "2026-12-11 10:00:00"), (21, "SV1", 2, "2026-12-07 10:00:00")):   # sau mốc tồn / dịch vụ
            con.execute("INSERT INTO invoices(id,code,purchase_date,status,total) VALUES(?,?,?,1,0)", (iid, f"HD{iid}", when))
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_code,quantity,price,sub_total) VALUES(?,0,?,?,0,0)", (iid, code, q))
        con.execute("INSERT INTO returns(id,code,return_date,status) VALUES(2,'TH2','2026-12-08 11:00:00',1)")
        con.execute("INSERT INTO return_details(return_id,line,product_code,quantity) VALUES(2,0,'SP103',1)")
    db.set_meta("stock_at", "2026-12-11T09:00:00")
    k = FakeMoves([po(1, "2026-12-07T09:00:00.0000000", 3, [("SP103", 25)]), po(2, "2026-12-08T09:00:00", 4, [("SP103", 999)]),   # PN2 huỷ
                   po(3, "2026-12-03T09:00:00", 3, [("SP101", 100)]), po(4, "2026-12-07T10:00:00", 3, [("sp106", 10)])],          # PN3 trước mốc
                  [{"id": 7, "code": "TH7", "returnDate": "2026-12-09T08:00:00", "status": 1,
                    "purchaseReturnDetails": [{"productCode": "SP104", "quantity": 2}]}])
    r = vat.sync_moves(k)
    assert r["whole"] and r["docs"] == 5
    assert ("purchaseorders", {"includePurchaseOrderDetail": "true", "fromPurchaseDate": "2026-12-06"}) in k.calls     # từ ngày sau cuối kỳ sớm nhất
    assert ("purchasereturns", {"fromReturnDate": "2026-12-06"}) in k.calls
    d = c.get(f"/api/vat/report?file={fid}").json()
    e = d["stock"]["est"]
    assert d["stock"]["src"] == "est" and d["totals"]["has_stock"] and d["stock_wait"] is None
    assert e == {"ref": "live", "ref_at": "2026-12-11T09:00:00", "from": "2026-12-06", "docs_nhap": 2, "docs_tra_nhap": 1, "neg": 1, "neg_q": 6}
    R = rows_by(d)
    # tồn hiện tại + bán sau mốc − khách trả − nhập + trả hàng nhập: SP101 30 + 50 · SP103 40 − 25 − 1 (HĐ 11/12 10:00 sau mốc không tính)
    # SP104 8 + 2 · SP106 4 − 10 < 0 → 0 · dịch vụ SV1 không có tồn
    assert (R["SP101"]["k1"], R["SP102"]["k1"], R["SP103"]["k1"], R["SP104"]["k1"]) == (80, 5, 14, 10)
    assert "SP106" not in R and "SV1" not in R                                         # tồn 0, không bán trong kỳ, không có trên MISA: không có dòng
    assert any("là ước tính" in x["text"] and "2 phiếu nhập" in x["text"] and "chưa tính kiểm kho / xuất huỷ" in x["text"]
               and "1 mã tính ra âm lấy 0" in x["text"] for x in d["concl"])
    assert c.get("/api/vat/report").json()["trend"][0]["stock_src"] == "est"
    # có bản CRM tự lưu sau ngày cuối kỳ: tính ngược từ bản gần nhất (08/12), chỉ cộng / trừ phiếu tới hết ngày 08/12
    snap("2026-12-08", {"SP101": 70, "SP103": 30})
    d = c.get(f"/api/vat/report?file={fid}").json()
    R = rows_by(d)
    assert d["stock"]["est"]["ref"] == "snap" and d["stock"]["est"]["ref_at"] == "2026-12-08" and d["stock"]["est"]["docs_tra_nhap"] == 0
    assert (R["SP101"]["k1"], R["SP103"]["k1"], R["SP104"]["k1"]) == (120, 4, 8)
    # bản tự lưu đúng ngày cuối kỳ / file KiotViet được ưu tiên hơn ước tính
    snap()
    assert c.get(f"/api/vat/report?file={fid}").json()["stock"]["src"] == "snap"
    c.post("/api/vat/upload", json={"src": "kiot", "name": "XNT.xlsx", "data": b64(kiot_xlsx({"SP101": 25}))})
    assert c.get(f"/api/vat/report?file={fid}").json()["stock"]["src"] == "file"


def test_lay_phieu_nhap_luot_sau_va_khi_chua_co_ky(ready, monkeypatch):
    c, fid = ready
    assert vat.sync_moves(FakeMoves([po(1, "2026-12-07T09:00:00", 3, [("SP103", 25)])], []))["whole"]
    k2 = FakeMoves([po(1, "2026-12-07T09:00:00", 4, [("SP103", 25)])], [])            # cùng ngày: chỉ lấy phiếu gần đây + phiếu sửa
    r = vat.sync_moves(k2)
    assert not r["whole"] and ("purchaseorders", {"includePurchaseOrderDetail": "true", "fromPurchaseDate": "2026-12-08"}) in k2.calls
    assert any(p.get("lastModifiedFrom") for _, p in k2.calls)
    assert db.rows("SELECT doc_id, status, code, qty FROM kv_moves") == [{"doc_id": 1, "status": 4, "code": "SP103", "qty": 25}]   # phiếu huỷ thay bản cũ
    monkeypatch.setattr(vat, "_today", lambda: "2026-12-12")
    assert vat.sync_moves(FakeMoves([], []))["whole"]                                   # ngày mới: lấy lại toàn bộ
    assert db.one("SELECT COUNT(*) n FROM kv_moves")["n"] == 0
    with db.cursor() as con:
        con.execute("DELETE FROM vat_files")
    assert vat.sync_moves(FakeMoves([], [])) is None                                     # chưa có file MISA: không gọi KiotViet
