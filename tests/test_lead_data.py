"""Data khách mới (tab trong trang Khách tiềm năng, app/lead_data.py): các bộ phận nhập / dán data khách → kế toán chia cho team → trưởng
nhóm giao cho sale → sale chăm; CRM tự khớp KiotViet và đo đơn từ ngày nhận; báo cáo như tab BÁO CÁO của sheet cũ; khối ở Việc cần làm;
bước nâng cấp quyền một lần; nối dây giao diện (chạy đúng các dòng của index.html bằng Node). Tên giả. Hôm nay cố định 11/12/2026 09:00."""
import json
import re
import shutil
import subprocess

import pytest

from app import backup, db, lead_data, live, main_auth, notify, push
from app.main_auth import pages_for

from conftest import add_user, login
from test_frontend import HTML

D = "/api/leaddata"
SRC = HTML.read_text(encoding="utf-8")
LINES = SRC.split("\n")
NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
HEAD = ["STT", "MÃ KH (NẾU CÓ)", "TÊN KHÁCH HÀNG", "SĐT", "LINK FACEBOOK", "NGUỒN NHẬN", "TỪ PAGE/SĐT NÀO", "TEAM", "NGƯỜI NHẬN KHÁCH",
        "KẾ TOÁN PHÂN BỔ", "KHÁCH ĐANG QUAN TÂM MÃ NÀO", "NGÀY NHẬN KHÁCH", "TRẠNG THÁI",
        "TỈ LỆ CHUYỂN ĐỔI (SAU KHI LẤY HÀNG THÌ GIÁ TRỊ LẤY LÀ BAO NHIÊU)", "NẾU CHƯA LẤY HÀNG THÌ TẠI SAO KHÁCH CHƯA LẤY HÀNG ?",
        '"GIẢI PHÁP \nSale đề xuất giải pháp để tạo ra được đơn hàng?"', "LINK NHÓM"]


def _seed():
    with db.cursor() as con:
        con.execute("""INSERT INTO teams(sale,team) VALUES('Sale An','An'),('Sale Bình','An'),('Sale Cúc','An'),('Sale Dũng','Dũng'),
                       ('Sale Em','Dũng'),('Kế toán A','Kế toán')""")
        con.execute("""INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES('chi_data','Chỉ data','["newdata"]','all','[]',0,99),
                       ('khong_data','Không có data','["events"]','all','[]',0,99)""")
    add_user("kt.a", role="accountant", dept="KT", display_name="Kế toán A")
    add_user("bgd.a", role="bgd", dept="BGD", display_name="Sếp A")
    add_user("mkt.a", role="mkt", dept="MKT", display_name="MKT A")
    add_user("only.a", role="chi_data", dept="HCNS", display_name="Nhập A")
    add_user("none.a", role="khong_data", dept="KHO", display_name="Không A")
    add_user("lead.an", role="lead", dept="SALE", sale_name="Sale An")
    add_user("sale.binh", role="sale", dept="SALE", sale_name="Sale Bình")
    add_user("lead.dung", role="lead", dept="SALE", sale_name="Sale Dũng")
    add_user("sale.em", role="sale", dept="SALE", sale_name="Sale Em")


def _cust(cid, code, name, phone, sale=None, active=1):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,contact_number,is_active,sale_name) VALUES(?,?,?,?,?,?)", (cid, code, name, phone, active, sale))


def _inv(iid, cid, day, v, status=1):
    with db.cursor() as con:
        con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,net_total,status) VALUES(?,?,?,?,?,?,?)",
                    (iid, f"HD{iid:04d}", day + " 10:00:00", cid, v, v, status))


def _add(c, **b):
    r = c.post(D, json={"force": True, **b})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _list(c, **q):
    r = c.get(D, params=q)
    assert r.status_code == 200, r.text
    return r.json()


def _ids(c, **q):
    return {r["id"] for r in _list(c, **q)["rows"]}


def _one(c, lid):
    r = c.get(f"{D}/{lid}")
    assert r.status_code == 200, r.text
    return r.json()


def _notif(user):
    return db.rows("SELECT text, link, area FROM notifications WHERE username=? ORDER BY id", (user,))


# ---------------------------------------------------------------------------
# Quyền: nhập, xem, chia team, giao sale, cập nhật chăm sóc
# ---------------------------------------------------------------------------
def test_quyen_nhap_xem_chia_giao(client):
    _seed()
    c = login(client, "only.a")                                              # chỉ có trang Data khách mới (vd HCNS)
    mine = _add(c, name="Khách Một", phone="0912 000 111", source="HCNS", received="2026-12-10")
    assert c.post(D, json={"name": "Khách có team", "team": "An"}).status_code == 403          # chỉ kế toán chia team
    assert c.post(f"{D}/assign", json={"ids": [mine], "team": "An"}).status_code == 403
    other = _add(login(client, "mkt.a"), name="Khách MKT", phone="0912 000 222", source="Marketing")
    # MKT có phạm vi "Tất cả" nhưng không có trang Khách tiềm năng: chỉ thấy data mình nhập
    assert _ids(client) == {other}
    assert _ids(login(client, "only.a")) == {mine}
    row = _list(client)["rows"][0]
    assert row["stage"] == "chua-chia" and row["can"] == "ed"
    assert _list(client)["meta"]["can"] == {"assign": False, "lead": None, "bulk": False, "full": False}
    assert login(client, "none.a").get(D).status_code == 403                 # không có trang Data khách mới
    # sale không chia team, không giao sale
    login(client, "sale.binh")
    assert client.post(f"{D}/assign", json={"ids": [mine], "team": "An"}).status_code == 403
    assert client.post(f"{D}/assign", json={"ids": [mine], "sale": "Sale Bình"}).status_code in (403, 404)
    # kế toán thấy hết, chia team → báo mọi trưởng nhóm của team
    login(client, "kt.a")
    assert _ids(client) == {mine, other}
    r = client.post(f"{D}/assign", json={"ids": [mine, other], "team": "An"})
    assert r.status_code == 200 and r.json()["n"] == 2
    n = _notif("lead.an")
    assert len(n) == 1 and "Kế toán A chia 2 data khách mới cho team An" in n[0]["text"] and n[0]["link"] == "#newdata"
    assert _notif("lead.dung") == [] and _notif("sale.binh") == []
    assert client.post(f"{D}/assign", json={"ids": [mine], "team": "Không có"}).status_code == 400
    # trưởng nhóm team khác không thấy; trưởng nhóm của team giao cho sale trong team mình
    assert _ids(login(client, "lead.dung")) == set()
    assert client.post(f"{D}/assign", json={"ids": [mine], "sale": "Sale Em"}).status_code == 404
    login(client, "lead.an")
    assert _ids(client) == {mine, other} and _list(client)["meta"]["can"]["lead"] == "An"
    assert client.post(f"{D}/assign", json={"ids": [mine], "team": "Dũng"}).status_code == 403      # trưởng nhóm không chia team
    assert client.post(f"{D}/assign", json={"ids": [mine], "sale": "Sale Em"}).status_code == 403   # sale team khác
    r = client.post(f"{D}/assign", json={"ids": [mine], "sale": "Sale Bình"})
    assert r.status_code == 200 and r.json()["n"] == 1
    assert "giao 1 data khách mới cho bạn: Khách Một" in _notif("sale.binh")[0]["text"]
    d = _one(client, mine)
    assert (d["team"], d["sale"], d["sale_by"], d["stage"]) == ("An", "Sale Bình", "lead.an", "open")     # tên hiển thị người giao
    assert [x["t"] for x in d["log"]][-2:] == ["Chia cho team An", "Giao cho sale Sale Bình"]
    # sale được giao cập nhật chăm sóc; sale khác không thấy; người nhập không sửa được nữa (đã chia) nhưng vẫn xem tiến độ
    login(client, "sale.binh")
    assert _ids(client) == {mine}
    assert client.post(f"{D}/care", json={"id": mine, "status": "care", "reason": "Khách hẹn tuần sau", "solution": "Gửi mẫu thử"}).status_code == 200
    assert client.post(f"{D}/care", json={"id": mine, "status": "xyz"}).status_code == 400
    assert client.post(f"{D}/care", json={"id": other, "status": "care"}).status_code == 404       # data chưa giao cho mình
    assert login(client, "sale.em").post(f"{D}/care", json={"id": mine, "status": "won"}).status_code == 404
    login(client, "only.a")
    assert client.post(D, json={"id": mine, "name": "Đổi tên"}).status_code == 403
    assert client.post(f"{D}/delete", json={"ids": [mine]}).status_code == 403
    row = _list(client)["rows"][0]
    assert (row["stage"], row["sale"]) == ("care", "Sale Bình") and "c" not in row["can"]
    third = _add(client, name="Khách Ba", phone="0912 000 333")
    assert client.post(D, json={"id": third, "name": "Khách Ba (sửa)", "phone": "0912 000 333"}).status_code == 200
    assert client.post(f"{D}/delete", json={"ids": [third]}).json()["n"] == 1                       # chưa chia: người nhập xoá được
    # BGĐ: xem tất cả, có quyền chia data (mặc định)
    d = _list(login(client, "bgd.a"))
    assert {r["id"] for r in d["rows"]} == {mine, other} and d["meta"]["can"]["assign"] is True
    # kế toán đổi team: sale cũ không thuộc team mới → bỏ sale; giao sale team khác → team theo Xếp team của sale
    login(client, "kt.a")
    assert client.post(f"{D}/assign", json={"ids": [mine], "team": "Dũng"}).json()["n"] == 1
    d = _one(client, mine)
    assert (d["team"], d["sale"], d["stage"]) == ("Dũng", "", "cho-giao")
    assert client.post(f"{D}/assign", json={"ids": [mine], "sale": "Sale Bình"}).json()["n"] == 1
    d = _one(client, mine)
    assert (d["team"], d["sale"], d["status"]) == ("An", "Sale Bình", "open")                        # đổi sale → về Chưa liên hệ
    assert client.post(f"{D}/assign", json={"ids": [other], "team": ""}).json()["n"] == 1            # bỏ chia
    assert _one(client, other)["stage"] == "chua-chia"
    assert client.post(f"{D}/delete", json={"ids": [other]}).json()["n"] == 1


def test_them_data_bao_trung_va_khop_kiotviet(client):
    _seed()
    _cust(1, "KH0001", "Spa Hoa", "0901.234.567", sale="Sale Em")
    c = login(client, "mkt.a")
    first = _add(c, name="Spa Hoa", phone="+84 901 234 567", received="2026-12-01")
    assert _one(c, first)["customer_id"] == 1                                # khớp 9 số cuối SĐT
    r = c.post(D, json={"name": "Spa Hoa lần 2", "phone": "0901234567"}).json()
    assert r["ok"] is False and r["dup"] and "Trùng data đã có: Spa Hoa · nhận 01/12/2026" in r["message"]
    r = c.post(D, json={"name": "Spa Hoa lần 2", "phone": "0901234567", "force": True}).json()
    assert r["ok"] and "Đã là khách KiotViet: KH0001 · Spa Hoa (sale Sale Em)" in r["info"]
    assert c.post(D, json={"name": "", "phone": ""}).status_code == 400
    assert c.post(D, json={"name": "Ngày sai", "received": "35/13/2026"}).status_code == 400
    assert _one(c, _add(c, name="Mặc định hôm nay"))["received"] == "2026-12-11"
    m = _list(c)["meta"]
    assert m["my_source"] == "Marketing" and "Hotline" in m["sources"] and m["cols"][2] == "TÊN KHÁCH HÀNG"      # nguồn mặc định theo phòng


# ---------------------------------------------------------------------------
# Dán từ Excel / Google Sheet
# ---------------------------------------------------------------------------
def _paste(*rows, head=True):
    out = ["\t".join(HEAD)] if head else []
    return "\n".join(out + ["\t".join(r) for r in rows])


def test_dan_excel_co_tieu_de_chuyen_du_lieu_cu(client):
    _seed()
    _cust(2, "KH0002", "Tiệm Lan", "0988 000 111", sale="Sale Em")
    with db.cursor() as con:                                                  # data đã có (trong 90 ngày): để báo trùng
        con.execute("""INSERT INTO lead_data(name,phone,received,team,sale,status,created,created_by,created_name)
                       VALUES('Khách Cũ','0912000999','2026-12-01','An','','open','2026-12-01T08:00','kt.a','Kế toán A')""")
    text = "LB GLOBAL | BÁO CÁO THEO DÕI KHÁCH MỚI\n" + _paste(
        ["1", "", "Khách Một", "0912 000 999", "", "MARKETING", "PAGE CÁC HÃNG", "SALE AN", "SALE BÌNH", "KT A", "DERMAXILIC, NGHỆ",
         "18/09/2026", "ĐÃ LẤY HÀNG", "39.480.000", "", "", "https://zalo.me/g/abc"],
        ["2", "KH0001", "Khách Hai", "", "", "HOTLINE", "SĐT CÔNG TY", "SALE DŨNG", "SALE BÌNH ", "KT A", "KRLAB", "23/09", "CHƯA LẤY HÀNG", "0",
         '"Phí ship cao\nkhách ở xa"', "", ""],
        ["3", "", "Khách Ba", "0988 000 111", "", "SẾP", "SẾP", "SALE XYZ", "", "", "", "", "", "", "", "Gọi lại", ""],
        ["4", "", "Khách Bốn", "0977 111 222", "", "HCNS", "", "", "", "", "", "02/10/2026", "Đang tư vấn", "", "", "", ""],
        ["5", "", "Khách Bốn (dòng lặp)", "0977111222", "", "HCNS", "", "", "", "", "", "02/10/2026", "", "", "", "", ""],
        ["6", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""])
    login(client, "kt.a")
    r = client.post(f"{D}/preview", json={"text": text})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["head"] and p["ignored"] == [] and len(p["rows"]) == 5           # dòng tên báo cáo phía trên + dòng chỉ có STT: bỏ
    R = {x["i"]: x for x in p["rows"]}
    k = lambda x: {w["k"] for w in x["warn"]}                                  # noqa: E731
    assert (R[0]["team"], R[0]["sale"], R[0]["status"], R[0]["value"], R[0]["received"]) == ("An", "Sale Bình", "won", 39480000, "2026-09-18")
    assert "dup" in k(R[0]) and not R[0]["pick"]                               # trùng SĐT với data đã có → bỏ tích sẵn
    assert (R[1]["team"], R[1]["sale"], R[1]["received"], R[1]["status"], R[1]["value"]) == ("An", "Sale Bình", "2026-09-23", "lost", None)
    assert any("Sale Bình đang ở team An" in w["t"] for w in R[1]["warn"]) and "code" in k(R[1])     # mã KH chưa có trên KiotViet
    assert R[1]["reason"] == "Phí ship cao\nkhách ở xa" and R[1]["pick"]
    assert R[2]["team"] == "" and "team" in k(R[2]) and "kiot" in k(R[2])
    assert any("KH0002 · Tiệm Lan · sale Sale Em" in w["t"] for w in R[2]["warn"])
    assert R[2]["received"] == "2026-09-23" and "date" in k(R[2])              # không ghi ngày: lấy ngày dòng trên
    assert R[2]["status"] == "care"                                            # trạng thái trống mà có giải pháp → đang chăm
    assert R[3]["status"] == "care" and R[3]["pick"]
    assert "dup_paste" in k(R[4]) and not R[4]["pick"]
    skip = [x["i"] for x in p["rows"] if not x["pick"]]
    r = client.post(f"{D}/import", json={"text": text, "skip": skip})
    assert r.status_code == 200 and r.json()["created"] == 3, r.text
    assert client.post(f"{D}/import", json={"text": text, "skip": skip}).status_code == 409      # bấm Lưu hai lần
    got = {x["name"]: x for x in db.rows("SELECT * FROM lead_data WHERE created_by='kt.a'")}
    a = got["Khách Hai"]
    assert (a["team"], a["sale"], a["team_by"], a["sale_by"], a["status"], a["code"], a["source"]) == \
        ("An", "Sale Bình", "KT A", "KT A", "lost", "KH0001", "HOTLINE")
    assert a["sale_at"] == "2026-09-23T00:00" and a["reason"] == "Phí ship cao\nkhách ở xa"
    b = got["Khách Ba"]
    assert (b["team"], b["sale"], b["customer_id"], b["solution"]) == ("", "", 2, "Gọi lại") and "TEAM trong sheet: SALE XYZ" in b["note"]
    assert _notif("lead.an") == [] and _notif("sale.binh") == []               # dữ liệu cũ đã chia sẵn: không báo
    d = _list(client)
    assert (d["counts"]["all"], d["counts"]["chua-chia"], d["counts"]["cho-giao"], d["counts"]["lost"]) == (4, 2, 1, 1)


def test_dan_khong_tieu_de_nguoi_khong_co_quyen_chia(client):
    _seed()
    row = ["1", "", "Khách Năm", "0933 444 555", "fb.com/khachnam", "MARKETING", "PAGE LB", "SALE AN", "SALE BÌNH", "KT A", "KRLAB",
           "10/12/2026", "ĐÃ LẤY HÀNG", "5.000.000", "Lý do", "Giải pháp", "zalo.me/g/x"]
    login(client, "mkt.a")
    p = client.post(f"{D}/preview", json={"text": _paste(row, head=False)}).json()
    assert not p["head"] and p["assign"] is False
    assert p["ignored"] == ["TEAM", "NGƯỜI NHẬN KHÁCH", "KẾ TOÁN PHÂN BỔ", "TRẠNG THÁI", "TỈ LỆ CHUYỂN ĐỔI (GIÁ TRỊ LẤY HÀNG)",
                            "LÝ DO CHƯA LẤY HÀNG", "GIẢI PHÁP"]
    x = p["rows"][0]
    assert (x["name"], x["phone"], x["source"], x["team"], x["sale"], x["status"], x["value"], x["received"]) == \
        ("Khách Năm", "0933 444 555", "MARKETING", "", "", "open", None, "2026-12-10")
    assert client.post(f"{D}/import", json={"text": _paste(row, head=False), "skip": []}).json()["created"] == 1
    r = db.one("SELECT * FROM lead_data WHERE name='Khách Năm'")
    assert (r["team"], r["sale"], r["status"], r["value_manual"], r["reason"], r["zalo"], r["created_by"]) == \
        ("", "", "open", None, "", "zalo.me/g/x", "mkt.a")
    # dán từ cột Mã KH (không có cột STT), dòng thiếu tên + SĐT → lỗi, không lưu được
    p = client.post(f"{D}/preview", json={"text": "KH0009\tKhách Sáu\t0944 555 666\t\tHOTLINE\n\t\t\t\tHOTLINE"}).json()
    assert [(x["name"], x["phone"], x["code"], x["source"]) for x in p["rows"]] == [("Khách Sáu", "0944 555 666", "KH0009", "HOTLINE"), ("", "", "", "HOTLINE")]
    assert p["rows"][1]["err"] and not p["rows"][1]["pick"]
    assert client.post(f"{D}/preview", json={"text": " \n "}).status_code == 400
    # chỉ 2 cột có tiêu đề, khác thứ tự sheet: vẫn ghép theo tên cột
    p = client.post(f"{D}/preview", json={"text": "SĐT\tTên khách\n0955 666 777\tKhách Bảy"}).json()
    assert p["head"] and [(x["name"], x["phone"]) for x in p["rows"]] == [("Khách Bảy", "0955 666 777")]


# ---------------------------------------------------------------------------
# Tự đo chuyển đổi
# ---------------------------------------------------------------------------
def test_tu_do_chuyen_doi_tu_ngay_nhan(client):
    _seed()
    _cust(10, "KH0010", "Spa Mười", "0905 111 222")
    for iid, day, v, st in ((1, "2026-12-01", 1_000_000, 1), (2, "2026-12-06", 2_000_000, 1), (3, "2026-12-07", 5_000_000, 2),
                            (4, "2026-12-08", 0, 1), (5, "2026-12-09", 3_000_000, 1)):
        _inv(iid, 10, day, v, st)
    with db.cursor() as con:
        con.execute("INSERT INTO returns(id,code,return_date,invoice_id,customer_id,total,status) VALUES(1,'TH1','2026-12-10',5,10,500000,1)")
    login(client, "kt.a")
    a = _add(client, name="Spa Mười", phone="0905111222", received="2026-12-05")
    r = next(x for x in _list(client)["rows"] if x["id"] == a)
    # trước ngày nhận, đơn huỷ, đơn 0đ: không tính · tính 2 đơn sau ngày nhận, trừ hàng trả của chính đơn đó
    assert (r["stage"], r["auto"], r["value"], r["first_d"], r["inv_n"], r["kv"]) == ("won", True, 4_500_000, "2026-12-06", 2, ["KH0010", "Spa Mười"])
    d = _one(client, a)
    assert [x["code"] for x in d["inv"]] == ["HD0002", "HD0005"] and d["returned"] == 500000 and d["kv"]["code"] == "KH0010"
    # cùng khách nhận lần nữa ngày 08/12: đơn 09/12 tính cho dòng mới, không cộng trùng
    b = _add(client, name="Spa Mười (lần 2)", code="KH0010", received="2026-12-08")
    v = {x["id"]: x["value"] for x in _list(client)["rows"]}
    assert (v[a], v[b]) == (2_000_000, 2_500_000)
    assert _list(client)["report"]["total"]["value"] == 4_500_000
    # chưa có trên KiotViet → sale tự đánh dấu + nhập giá trị; khách tạo trên KiotViet sau đó, có đơn từ ngày nhận → tự khớp
    c = _add(client, name="Khách Mới", phone="0966 777 888", received="2026-12-09", team="An", sale="Sale Bình")
    assert client.post(f"{D}/care", json={"id": c, "status": "won", "value": "1.200.000"}).status_code == 200
    r = next(x for x in _list(client)["rows"] if x["id"] == c)
    assert (r["stage"], r["auto"], r["value"]) == ("won", False, 1_200_000)
    _cust(11, "KH0011", "Khách Mới", "0966777888")
    _inv(6, 11, "2026-12-10", 800_000)
    r = next(x for x in _list(client)["rows"] if x["id"] == c)
    assert (r["auto"], r["value"]) == (True, 800_000) and db.one("SELECT customer_id FROM lead_data WHERE id=?", (c,))["customer_id"] == 11
    # kế toán bỏ khớp (CRM khớp nhầm) → về trạng thái + giá trị sale nhập; sale không bỏ khớp được
    assert login(client, "sale.binh").post(f"{D}/unmatch", json={"id": c}).status_code == 403
    assert login(client, "kt.a").post(f"{D}/unmatch", json={"id": c}).status_code == 200
    r = next(x for x in _list(client)["rows"] if x["id"] == c)
    assert (r["auto"], r["value"], r["stage"]) == (False, 1_200_000, "won") and _one(client, c)["kv_off"]
    # sale ghi Chưa lấy hàng nhưng khách đã có đơn → Đã lấy hàng (đè trạng thái)
    client.post(f"{D}/care", json={"id": a, "status": "lost", "reason": "Khách chê giá"})
    assert next(x for x in _list(client)["rows"] if x["id"] == a)["stage"] == "won"


# ---------------------------------------------------------------------------
# Báo cáo
# ---------------------------------------------------------------------------
def test_bao_cao_theo_nguon_team_sale(client):
    _seed()
    rows = [("Marketing", "An", "Sale Bình", "won", 3_000_000, "2026-12-02"), ("MARKETING", "An", "Sale Bình", "lost", None, "2026-12-03"),
            ("Marketing", "An", "", "open", None, "2026-12-04"), ("Hotline", "Dũng", "Sale Em", "care", None, "2026-12-05"),
            ("Hotline", "", "", "open", None, "2026-12-06"), ("", "Dũng", "Sale Em", "won", 1_000_000, "2026-11-20")]
    with db.cursor() as con:
        for i, (src, team, sale, st, v, day) in enumerate(rows):
            con.execute("""INSERT INTO lead_data(name,source,team,sale,status,value_manual,received,created,created_by,created_name)
                           VALUES(?,?,?,?,?,?,?,?,'kt.a','Kế toán A')""", (f"Khách {i}", src, team, sale, st, v, day, day + "T08:00"))
    login(client, "kt.a")
    R = client.get(f"{D}/report").json()
    assert R["total"] == {"total": 6, "assigned": 4, "unassigned": 2, "assigned_pct": 66.7, "won": 2, "lost": 1, "pending": 3, "care": 1,
                          "no_team": 1, "no_sale": 1, "won_pct": 33.3, "won_pct_assigned": 50.0, "value": 4_000_000, "auto": 0, "auto_value": 0}
    S = {x["k"]: x for x in R["by_source"]}
    assert list(S) == ["Marketing", "Hotline", "(Chưa ghi nguồn)"]               # gộp hoa / thường, nhiều nhất lên đầu
    assert (S["Marketing"]["n"], S["Marketing"]["assigned"], S["Marketing"]["won"], S["Marketing"]["lost"], S["Marketing"]["won_pct"],
            S["Marketing"]["value"]) == (3, 2, 1, 1, 33.3, 3_000_000)
    assert R["src_cols"] == ["Marketing", "Hotline", "Khác / thiếu nguồn"]
    T = {x["k"]: x for x in R["by_team"]}
    assert (T["An"]["n"], T["An"]["assigned_pct"], T["An"]["by_src"]) == (3, 66.7, [3, 0, 0])
    assert T["(Chưa chia team)"]["n"] == 1 and list(T)[-1] == "(Chưa chia team)"
    A = {x["k"]: x for x in R["by_sale"]}
    assert (A["Sale Bình"]["n"], A["Sale Bình"]["share"], A["Sale Bình"]["won_pct"]) == (2, 50.0, 50.0)       # % nhận data = 2 / 4 đã phân
    assert A["Sale Em"]["by_src"] == [0, 1, 1] and A["(Chưa giao sale)"]["assigned"] == 0
    # kỳ theo ngày nhận, lọc nguồn
    R = client.get(f"{D}/report", params={"from": "2026-12-01", "to": "2026-12-31", "source": "marketing"}).json()
    assert R["total"]["total"] == 3 and R["total"]["value"] == 3_000_000
    assert client.get(f"{D}/report", params={"from": "1/12"}).status_code == 400
    d = _list(client, state="cho-giao")
    assert d["n"] == 1 and d["counts"]["all"] == 6 and d["counts"]["won"] == 2 and d["rows"][0]["name"] == "Khách 2"
    assert _list(client, q="khach 4")["n"] == 1 and _list(client, team="__none__")["n"] == 1
    # trưởng nhóm: báo cáo đúng phạm vi team mình
    R = login(client, "lead.dung").get(f"{D}/report").json()
    assert R["total"]["total"] == 2 and [x["k"] for x in R["by_team"]] == ["Dũng"]


# ---------------------------------------------------------------------------
# Việc cần làm
# ---------------------------------------------------------------------------
def test_viec_can_lam_tung_vai_tro(client):
    _seed()
    with db.cursor() as con:
        for name, team, sale, st, created, team_at, sale_at in (
                ("Chưa chia lâu", "", "", "open", "2026-12-11T04:00", "", ""), ("Chưa chia mới", "", "", "open", "2026-12-11T08:30", "", ""),
                ("Chờ giao", "An", "", "open", "2026-12-10T08:00", "2026-12-10T09:00", ""),
                ("Sale chưa gọi lâu", "An", "Sale Bình", "open", "2026-12-09T08:00", "2026-12-09T09:00", "2026-12-10T08:00"),
                ("Sale chưa gọi", "An", "Sale Bình", "open", "2026-12-11T08:00", "2026-12-11T08:00", "2026-12-11T08:00"),
                ("Sale đang chăm", "An", "Sale Bình", "care", "2026-12-11T08:00", "2026-12-11T08:00", "2026-12-11T08:00")):
            con.execute("""INSERT INTO lead_data(name,phone,team,sale,status,created,team_at,sale_at,received,created_by,created_name)
                           VALUES(?,?,?,?,?,?,?,?,substr(?,1,10),'kt.a','Kế toán A')""", (name, "", team, sale, st, created, team_at, sale_at, created))
    box = login(client, "kt.a").get("/api/tasks/today").json()
    assert box["newdata"] == {"unassigned": 2, "unassigned_late": 1}
    box = login(client, "lead.an").get("/api/tasks/today").json()
    assert box["newdata"] == {"team": "An", "team_wait": 1, "team_late": 1}
    box = login(client, "sale.binh").get("/api/tasks/today").json()
    nd = box["newdata"]
    assert (nd["mine_open"], nd["mine_late"]) == (2, 1) and [x["name"] for x in nd["mine_rows"]] == ["Sale chưa gọi lâu", "Sale chưa gọi"]
    assert box["count"] >= 2
    assert "2 data khách mới chưa liên hệ" in push.brief_text(box)
    assert lead_data.inbox_count({"unassigned": 5, "team_wait": 2, "mine_open": 3}) == 5
    assert login(client, "sale.em").get("/api/tasks/today").json()["newdata"] == {}
    # khách đã có đơn KiotViet từ ngày nhận: không nhắc sale liên hệ nữa
    _cust(20, "KH0020", "Có đơn", "0911 222 333")
    _inv(20, 20, "2026-12-11", 500_000)
    with db.cursor() as con:
        con.execute("UPDATE lead_data SET phone='0911222333', received='2026-12-10' WHERE name='Sale chưa gọi'")
    assert login(client, "sale.binh").get("/api/tasks/today").json()["newdata"]["mine_open"] == 1


# ---------------------------------------------------------------------------
# Nâng cấp quyền một lần, sao lưu, khu vực cập nhật tức thì
# ---------------------------------------------------------------------------
def test_nang_cap_mot_lan_va_noi_day_may_chu(client):
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert all("newdata" in r["pages"] for r in R.values())                  # DB mới: mọi nhóm có trang (kể cả HCNS / MKT sau work_roles_v2)
    assert {c for c, r in R.items() if "data_assign" in r["perms"]} == {"admin", "bgd", "accountant"}
    with db.cursor() as con:                                                 # DB trước bản này
        con.execute("DELETE FROM meta WHERE key='newdata_page_v1'")
        for r in con.execute("SELECT code, pages, perms FROM roles").fetchall():
            con.execute("UPDATE roles SET pages=?, perms=? WHERE code=?", (json.dumps([p for p in json.loads(r["pages"]) if p != "newdata"]),
                                                                           json.dumps([p for p in json.loads(r["perms"]) if p != "data_assign"]), r["code"]))
        con.execute("""INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES('tu_tao_nd','Nhóm tự tạo','["events"]','all','["export"]',0,99)""")
    main_auth.seed_roles()
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert all("newdata" in r["pages"] for r in R.values()) and R["tu_tao_nd"]["perms"] == ["export"]
    assert "data_assign" in R["bgd"]["perms"] and "data_assign" in R["accountant"]["perms"] and "data_assign" not in R["lead"]["perms"]
    with db.cursor() as con:                                                 # quản trị bỏ trang của sale, bỏ quyền của BGĐ
        con.execute("UPDATE roles SET pages=? WHERE code='sale'", (json.dumps([p for p in R["sale"]["pages"] if p != "newdata"]),))
        con.execute("UPDATE roles SET perms=? WHERE code='bgd'", (json.dumps([p for p in R["bgd"]["perms"] if p != "data_assign"]),))
    main_auth.seed_roles()                                                   # khởi động lại: không tự thêm lại
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert "newdata" not in R["sale"]["pages"] and "data_assign" not in R["bgd"]["perms"]
    assert "newdata_page_v1" in backup.SETTING_KEYS and "lead_data" in backup.TABLES
    assert "newdata" in main_auth.PAGES and "data_assign" in main_auth.PERMS
    assert pages_for("/api/leaddata") == {"newdata"} and pages_for("/api/leaddata/assign") == {"newdata"} and pages_for("/api/leads") == {"leads"}
    assert live.area_of("/api/leaddata/assign") == "newdata" and live.area_of("/api/leaddata/preview") is None
    assert live.AREA_PAGES["newdata"] == {"newdata"} and notify.AREA_LINK["newdata"] == "#newdata"


def test_khop_ten_team_sale_va_doc_o(client):
    _seed()
    P = lead_data._people()
    team, sale = lead_data._matcher(P)
    assert sale("SALE BÌNH ") == ("Sale Bình", "") and sale("sales binh") == ("Sale Bình", "") and sale("NVKD Em")[0] == "Sale Em"
    assert sale("Sale Xyz")[0] is None and sale("Kế toán A")[0] is None
    assert team("SALE AN") == ("An", "") and team("team dũng") == ("Dũng", "") and team("SALE EM") == ("Dũng", "")   # tên thành viên → team
    assert team("Kế toán")[0] is None                                        # team không phải team sale
    today = lead_data.work.now().date()
    assert [lead_data._day(x, today) for x in ("18/09/2026", "2/11/2026", "23/09", "2026-12-05", "", "45/45")] == \
        ["2026-09-18", "2026-11-02", "2026-09-23", "2026-12-05", "", None]
    assert lead_data._day("05/02", today) == "2026-02-05" and lead_data._day("20/12", today) == "2026-12-20"
    assert [lead_data._money(x) for x in ("39.480.000", "0", "", "3,5tr", "500k", "abc", "1.695.000 đ")] == \
        [(39480000, True), (None, True), (None, True), (3500000, True), (500000, True), (None, False), (1695000, True)]
    assert [lead_data._status(x) for x in ("ĐÃ LẤY HÀNG", "CHƯA LẤY HÀNG", "", "Đang chăm", "???")] == ["won", "lost", "open", "care", None]
    assert lead_data._phones("0901.234.567 / +84 988 000 111") == ["901234567", "988000111"]
    assert lead_data._phones("0901234567 0988000111") == ["901234567", "988000111"] and lead_data._phones("912345678") == ["912345678"]
    assert lead_data._phones("024 3856 1234") == ["438561234"] and lead_data._phones("12345") == []


# ---------------------------------------------------------------------------
# Giao diện (chạy đúng các dòng của index.html bằng Node)
# ---------------------------------------------------------------------------
def dong(dau):
    return next(x for x in LINES if x.startswith(dau))


def khoi(dau, den):
    a = next(i for i, x in enumerate(LINES) if x.startswith(dau))
    return "\n".join(LINES[a:next(i for i in range(a + 1, len(LINES)) if LINES[i].startswith(den))])


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


@NODE
def test_giao_dien_quyen_va_tab(tmp_path):
    """Chỉ có trang Data khách mới: vào được Khách tiềm năng (chỉ tab Data khách mới, không có thanh tab); menu không có mục riêng."""
    js = "\n".join([dong("const isAdmin="), dong("const canHR="), dong("const hasPg="), dong("const canPage="), dong("const PAGES="),
                    dong("const NAV_GROUPS="), khoi("function navItems(", "function render(){"), dong("const LD_TABS="), dong("function ldTabs(")]) + """
const navLink=k=>k+';',state={user:{role:'sale',pages:[]},ldTab:'data-moi'},R={};
const xem=pg=>{state.user.pages=pg;return {kt:canPage('leads'),nd:canPage('newdata'),tab:[...ldTabs().matchAll(/state.ldTab='([^']*)'/g)].map(x=>x[1]),
  menu:navItems(PAGES.filter(p=>canPage(p[0]))).replace(/<div class="navsec">[^<]*<\\/div>/g,'').split(';').filter(Boolean)}};
R.chi_data=xem(['newdata']);R.ca_hai=xem(['leads','newdata']);R.chi_kt=xem(['leads']);R.khong=xem(['events']);
console.log(JSON.stringify(R));"""
    r = _node(js, tmp_path)
    assert r["chi_data"]["kt"] and r["chi_data"]["nd"] and r["chi_data"]["tab"] == []
    assert "leads" in r["chi_data"]["menu"] and "newdata" not in r["chi_data"]["menu"]
    assert r["ca_hai"]["tab"] == ["chan-dung", "tang-qua", "tuong-tac", "data-moi"] and "newdata" not in r["ca_hai"]["menu"]
    assert r["chi_kt"]["tab"] == ["chan-dung", "tang-qua", "tuong-tac"] and not r["chi_kt"]["nd"]
    assert not r["khong"]["kt"] and "leads" not in r["khong"]["menu"]


@NODE
def test_giao_dien_link_va_cap_nhat(tmp_path):
    code = khoi("// ---- Data khách mới: tab trong trang Khách tiềm năng", "// ============================================================================")
    assert not re.search(r"location\.reload|setInterval|setTimeout", code)   # không tự tải lại / vẽ lại
    assert set(re.findall(r"api\('(/[a-z]+)", code)) == {"/leaddata"}         # mọi lời gọi API đều dưới /leaddata (chặn theo trang newdata)
    r = _node("""const R={go:[]};globalThis.location={hash:'#newdata?f=open&id=7',replace:u=>R.go.push(u)};const state={ldTab:'chan-dung'};
const iso=d=>'2026-12-11';""" + dong("const ND_ST=") + "\n" + dong("const ND_LIM=") + "\n" + dong("function ndState(") + "\n" + dong("function ndGo(") + "\n" + dong("function ndLive(") + """
const S=ndState();S.q='abc';S.sel.add(3);ndGo();R.s={st:S.st,q:S.q,sel:S.sel.size,open:S.open,per:S.per};R.tab=state.ldTab;
R.live=[ndLive('newdata'),ndLive('leads')];state.ldTab='chan-dung';R.live2=[ndLive('newdata'),ndLive('leads')];
location.hash='#newdata';ndGo();R.s2=S.st;console.log(JSON.stringify(R));""", tmp_path)
    assert r["go"] == ["#leads", "#leads"] and r["tab"] == "data-moi"
    assert r["s"] == {"st": "open", "q": "", "sel": 0, "open": 7, "per": "all"} and r["s2"] == "open"
    assert r["live"] == [True, False] and r["live2"] == [False, True]
    assert "newdata:ndGo," in dong("  try{await ({overview,") and "pos:posGo,gifts:gfGo,newdata:ndGo," in SRC
    ux = dong("const UX_LINK=")
    assert f"newdata:'{notify.AREA_LINK['newdata']}'" in ux and "newdata:'lead'" in dong("const UX_ICO=")
    assert "newdata:['leads','tasks']" in khoi("const LIVE_PAGES=", "function liveStop(")
    assert "if(state.page==='leads'&&!ndLive(ev.area))return;" in khoi("function liveApply(", "async function rmLive(")
    assert "|leaddata)" in dong("const API_CACHE=") and "newdata:'#" in dong("const PAGE_COLOR=")     # API_LIVE: không nhớ tạm 3 phút
    assert "['newdata','Data khách mới','lead']" in dong("const PAGES=")
    ld = khoi("async function leads(){", "function leadForm(")
    assert ld.index("return ndMain()") < ld.index("return careMain()")       # rẽ trước khi gọi /care/meta (người chỉ có newdata bị 403)
    ib = khoi("function tkInbox(", "async function ktOwnerFix(")
    assert "#newdata?f=chua-chia" in ib and "#newdata?f=cho-giao" in ib and "I.newdata" in ib
