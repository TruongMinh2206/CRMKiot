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
    assert len(n) == 1 and "Kế toán A chia 2 data khách mới cho team An" in n[0]["text"] and n[0]["link"] == "#newdata?f=cho-giao&t=An"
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
    n = _notif("sale.binh")[0]                                               # không tên / SĐT khách (sự kiện tới mọi người có trang)
    assert n["text"] == "lead.an giao 1 data khách mới cho bạn — liên hệ khách trong 24 giờ" and n["link"] == "#newdata?f=open&s=Sale%20B%C3%ACnh"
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
    assert db.one("SELECT customer_id FROM lead_data WHERE id=?", (first,))["customer_id"] == 1     # khớp 9 số cuối SĐT
    assert _one(c, first)["kv"] == {"hidden": True}                          # MKT không có trang về khách: không thấy tên / sale của khách
    r = c.post(D, json={"name": "Spa Hoa lần 2", "phone": "0901234567"}).json()
    assert r["ok"] is False and r["dup"] and "Trùng data đã có: Spa Hoa · nhận 01/12/2026" in r["message"]
    r = c.post(D, json={"name": "Spa Hoa lần 2", "phone": "0901234567", "force": True}).json()
    assert r["ok"] and r["info"].startswith("Đã là khách KiotViet (khách ngoài phạm vi") and "Sale Em" not in r["info"]
    r = login(client, "kt.a").post(D, json={"name": "Spa Hoa lần 3", "phone": "0901234567", "force": True}).json()
    assert r["info"] == "Đã là khách KiotViet: KH0001 · Spa Hoa · sale Sale Em"
    c = login(client, "mkt.a")
    assert c.post(D, json={"name": "", "phone": ""}).status_code == 400
    assert c.post(D, json={"name": "Ngày sai", "received": "35/13/2026"}).status_code == 400
    assert _one(c, _add(c, name="Mặc định hôm nay"))["received"] == "2026-12-11"
    m = _list(c)["meta"]
    assert m["my_source"] == "Marketing" and "Hotline" in m["sources"] and m["cols"][2] == "TÊN KHÁCH HÀNG"      # nguồn mặc định theo phòng
    assert m["back_days"] == 31 and _list(login(client, "kt.a"))["meta"]["back_days"] == 0


def test_lui_ngay_nhan_khong_doc_duoc_hoa_don_khach_khac(client):
    """Nhập mã KH / SĐT của khách bất kỳ + lùi ngày nhận không đọc được hoá đơn, doanh số của khách đó: người không có quyền chia data chỉ
    ghi ngày nhận trong 31 ngày (thêm / sửa / dán); khách ngoài phạm vi xem chỉ còn tình trạng + tổng giá trị (không hoá đơn, tên, sale)."""
    _seed()
    _cust(50, "KH0050", "Khách Lớn Của Sale Em", "0987 000 111", sale="Sale Em")
    for iid, day, v in ((501, "2024-03-01", 12_000_000), (502, "2025-07-01", 30_000_000), (503, "2026-11-01", 8_000_000),
                        (504, "2026-11-20", 5_000_000)):
        _inv(iid, 50, day, v)
    m = login(client, "mkt.a")                                               # không có trang về khách
    assert m.get("/api/customers/50").status_code == 403
    r = m.post(D, json={"name": "x", "code": "KH0050", "received": "2000-01-01", "force": True})
    assert r.status_code == 400 and "10/11/2026" in r.json()["detail"]       # 11/12/2026 − 31 ngày
    lid = _add(m, name="x", code="KH0050", received="2026-11-10")           # sớm nhất ghi được: chỉ thấy đơn từ ngày đó
    d = _one(m, lid)
    assert (d["stage"], d["value"], d["inv"], d["returned"], d["kv"], d["customer_id"], d["first_d"], d["inv_n"]) == \
        ("won", 5_000_000, [], 0, {"hidden": True}, None, "", 0)
    L = _list(m)
    assert "Khách Lớn" not in json.dumps(L, ensure_ascii=False) and "Sale Em" not in json.dumps(d, ensure_ascii=False)
    assert {k: L["rows"][0].get(k) for k in ("value", "auto", "first_d", "inv_n", "kv")} == \
        {"value": 5_000_000, "auto": True, "first_d": "", "inv_n": 0, "kv": None}
    # sửa data của mình: lùi ngày không được; giữ ngày cũ thì sửa được
    assert m.post(D, json={"id": lid, "name": "x", "code": "KH0050", "received": "2026-01-01", "force": True}).status_code == 400
    assert m.post(D, json={"id": lid, "name": "x (sửa)", "code": "KH0050", "received": "2026-11-10", "force": True}).status_code == 200
    # dán: dòng nhận quá 31 ngày là lỗi (không lưu); khách KiotViet chỉ báo "đã là khách", không tên / sale
    text = "TÊN KHÁCH HÀNG\tSĐT\tNGÀY NHẬN KHÁCH\nCũ\t0987 000 111\t01/01/2025\nMới\t0987 000 111\t05/12/2026"
    p = m.post(f"{D}/preview", json={"text": text}).json()
    assert p["head"] and "sớm hơn 10/11/2026" in p["rows"][0]["err"] and not p["rows"][0]["pick"] and p["rows"][1]["pick"]
    kiot = [w["t"] for w in p["rows"][1]["warn"] if w["k"] == "kiot"]
    assert kiot[0].startswith("Đã là khách KiotViet (khách ngoài phạm vi") and "Khách Lớn" not in json.dumps(p, ensure_ascii=False)
    assert m.post(f"{D}/import", json={"text": text, "skip": []}).json()["created"] == 1
    # sale (phạm vi "của mình"): không tìm được khách của sale khác; nhập SĐT của khách đó cũng không thấy hoá đơn / tên
    s = login(client, "sale.binh")
    assert s.get("/api/customers/search", params={"q": "KH0050"}).json() == [] and s.get("/api/customers/50").status_code == 403
    assert s.post(D, json={"name": "y", "phone": "0987000111", "received": "2000-01-01", "force": True}).status_code == 400
    d = _one(s, _add(s, name="y", phone="0987000111", received="2026-11-12"))
    assert (d["inv"], d["kv"]) == ([], {"hidden": True})
    # sale phụ trách khách thấy tên + hoá đơn; kế toán (quyền chia data) ghi được ngày nhận cũ (chuyển sheet cũ), thấy đủ
    e = login(client, "sale.em")
    d = _one(e, _add(e, name="z", phone="0987000111", received="2026-11-15"))
    assert d["kv"]["name"] == "Khách Lớn Của Sale Em" and [x["code"] for x in d["inv"]] == ["HD0504"]
    k = login(client, "kt.a")
    d = _one(k, _add(k, name="Chuyển sheet cũ", code="KH0050", received="2024-01-01"))
    assert [x["code"] for x in d["inv"]] == ["HD0501", "HD0502", "HD0503"] and d["kv"]["sale"] == "Sale Em" and d["value"] == 50_000_000


def test_thong_bao_chia_giao_khong_ten_khach_mo_dung_bo_loc(client):
    """Chữ thông báo chia / giao không có tên / SĐT khách (sự kiện tức thì tới mọi người có trang Data khách mới); link mở đúng bộ lọc;
    thêm data chọn cả team lẫn sale chỉ báo sale nhận (không nhắc trưởng nhóm giao sale, trưởng nhóm là sale đó không bị báo 2 lần)."""
    _seed()
    k = login(client, "kt.a")
    lid = _add(k, name="Khách Bí Mật", phone="0912 888 777")
    seq0 = client.get("/api/live/poll").json()["seq"]
    assert k.post(f"{D}/assign", json={"ids": [lid], "team": "An"}).status_code == 200
    m = login(client, "mkt.a")
    assert lid not in _ids(m)
    ev = [e for e in m.get("/api/live/poll", params={"since": seq0}).json()["events"] if e["text"]]
    assert [(e["text"], e["notify"], e["data"]) for e in ev] == \
        [("Kế toán A chia 1 data khách mới cho team An — giao cho sale trong team", ["lead.an"], {"link": "#newdata?f=cho-giao&t=An"})]
    assert "Bí Mật" not in json.dumps(ev, ensure_ascii=False) and "888 777" not in json.dumps(ev, ensure_ascii=False)
    n0 = len(_notif("lead.an"))
    login(client, "kt.a")
    _add(client, name="Khách X", phone="0912 333 444", team="An", sale="Sale Bình")
    assert len(_notif("lead.an")) == n0 and _notif("sale.binh")[-1]["link"] == "#newdata?f=open&s=Sale%20B%C3%ACnh"
    _add(client, name="Khách Y", phone="0912 333 555", team="An", sale="Sale An")
    n = _notif("lead.an")[n0:]
    assert [(x["text"], x["link"]) for x in n] == [("Kế toán A giao 1 data khách mới cho bạn — liên hệ khách trong 24 giờ", "#newdata?f=open&s=Sale%20An")]
    _add(client, name="Khách Z", phone="0912 333 666", team="An")             # chỉ chia team: nhắc trưởng nhóm giao sale
    assert _notif("lead.an")[-1]["text"] == "Kế toán A chia 1 data khách mới cho team An — giao cho sale trong team"
    # dán data mới đã có sale: báo sale, link lọc đúng sale đó
    text = "TÊN KHÁCH HÀNG\tSĐT\tNGƯỜI NHẬN KHÁCH\tNGÀY NHẬN KHÁCH\nKhách Dán\t0912 444 555\tSALE BÌNH\t11/12/2026"
    assert client.post(f"{D}/import", json={"text": text, "skip": []}).json()["created"] == 1
    assert (_notif("sale.binh")[-1]["text"], _notif("sale.binh")[-1]["link"]) == \
        ("Kế toán A giao 1 data khách mới cho bạn — liên hệ khách trong 24 giờ", "#newdata?f=open&s=Sale%20B%C3%ACnh")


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
    assert p["top"] == ["LB GLOBAL | BÁO CÁO THEO DÕI KHÁCH MỚI"]              # Xem trước báo rõ dòng bỏ phía trên tiêu đề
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


def test_dan_sheet_that_sdt_nam_trong_o_ten(client):
    """Dạng sheet thật: 20+ dòng đầu cột SĐT trống, SĐT ghi lẫn trong ô tên (có xuống dòng) — vẫn phải nhận đúng dòng tiêu đề, không lệch cột."""
    _seed()
    rows = [[str(i + 1), "", f'"Khách Thử {i + 1} \n0912 000 {i:03d}"', "", "", "HOTLINE", "SĐT CÔNG TY", "SALE AN", "SALE BÌNH", "KT A", "KRLAB",
             "02/11/2026", "CHƯA LẤY HÀNG", "0", "Khách khảo giá"] for i in range(22)]
    rows.append(["23", "", "Khách Có Số", "0912 999 888", "", "MARKETING", "PAGE CÁC HÃNG", "SALE DŨNG", "SALE EM", "", "DERMAXILIC",
                 "05/11/2026", "ĐÃ LẤY HÀNG", "1.695.000"])
    login(client, "kt.a")
    p = client.post(f"{D}/preview", json={"text": _paste(*rows)}).json()
    assert p["head"] and len(p["rows"]) == 23
    a, z = p["rows"][0], p["rows"][-1]
    assert (a["name"].startswith("Khách Thử 1"), a["source"], a["src_from"], a["team"], a["sale"], a["received"], a["status"]) == \
        (True, "HOTLINE", "SĐT CÔNG TY", "An", "Sale Bình", "2026-11-02", "lost")
    assert (z["name"], z["phone"], z["team"], z["sale"], z["status"], z["value"]) == ("Khách Có Số", "0912 999 888", "Dũng", "Sale Em", "won", 1695000)
    assert not any(w["k"] == "cols" for x in p["rows"] for w in x["warn"])


def test_khop_ten_gop_va_ten_dau(client):
    """Người nhận trong sheet: tên đã gộp ở Cài đặt (sale cũ → sale mới) và tên đầu chỉ khớp một người ("Ngân" → "Sale Ngân Bi") — có báo."""
    _seed()
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team) VALUES('Sale Ngân Bi','Dũng'),('Sale Thu Hà','An'),('Sale Thu Hương','An')")
    db.set_meta("sale_map", json.dumps({"Sales Cũ Lan": "Sale Em"}, ensure_ascii=False))
    rows = [["1", "", "Khách Gộp", "0912 111 001", "", "HOTLINE", "", "SALE DŨNG", "SALE CŨ LAN", "", "", "02/11/2026", "", ""],
            ["2", "", "Khách Tên Đầu", "0912 111 002", "", "HOTLINE", "", "SALE DŨNG", "SALE NGÂN", "", "", "02/11/2026", "", ""],
            ["3", "", "Khách Nhập Nhằng", "0912 111 003", "", "HOTLINE", "", "SALE AN", "SALE THU", "", "", "02/11/2026", "", ""]]
    login(client, "kt.a")
    p = client.post(f"{D}/preview", json={"text": _paste(*rows)}).json()
    a, b, c = p["rows"]
    assert a["sale"] == "Sale Em" and any("tên đã gộp" in w["t"] for w in a["warn"])
    assert b["sale"] == "Sale Ngân Bi" and any("khớp gần đúng" in w["t"] for w in b["warn"])
    assert c["sale"] == "" and any("trùng nhiều sale" in w["t"] for w in c["warn"])        # "Thu" khớp 2 người → không đoán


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
    # tiêu đề có nhiều cột lạ (vd xuất từ form quảng cáo): cột SĐT của các dòng dưới đúng là SĐT → vẫn là dòng tiêu đề
    p = client.post(f"{D}/preview", json={"text": "Họ tên\tSố điện thoại\tEmail\tTỉnh\tNghề\tGhi chú 2\tX\tY\nKhách Tám\t0955 666 888\ta@b.c\tHN\tSpa"}).json()
    assert p["head"] and [(x["name"], x["phone"]) for x in p["rows"]] == [("Khách Tám", "0955 666 888")]


def test_dan_khong_tieu_de_o_du_lieu_giong_ten_cot(client):
    """Không có dòng tiêu đề: dòng dữ liệu có link Facebook, "SĐT CÔNG TY" (cột Từ page), lý do có chữ "ngày", "KẾ TOÁN …" không bị nhận
    nhầm là dòng tiêu đề (mất các dòng phía trên, ghép sai cột); có dòng phía trên tiêu đề thì Xem trước ghi rõ đã bỏ."""
    _seed()
    r1 = ["1", "", "Chị Hoa", "0912 000 111", "https://www.facebook.com/hoa.spa", "HOTLINE", "SĐT CÔNG TY", "SALE AN", "SALE BÌNH", "KT",
          "DERMAXILIC", "01/12/2026", "CHƯA LẤY HÀNG", "", "Khách hẹn ngày khác", "", ""]
    r2 = ["2", "", "Anh Nam", "0912 000 222", "", "MARKETING", "PAGE LB", "SALE AN", "", "KẾ TOÁN LINH", "NGHỆ", "02/12/2026", "", "", "", "", ""]
    r3 = ["3", "", "Khách hàng Lan", "", "", "", "SĐT CÔNG TY", "", "", "KẾ TOÁN LINH", "", "", "", "", "Hẹn ngày khác", "", ""]   # không SĐT / ngày
    login(client, "kt.a")
    for rows in ((r1, r2), (r3, r1, r2), (r2, r3, r1)):
        p = client.post(f"{D}/preview", json={"text": _paste(*rows, head=False)}).json()
        assert not p["head"] and p["top"] == [] and [x["name"] for x in p["rows"]] == [r[2] for r in rows]
    R = {x["name"]: x for x in p["rows"]}
    assert (R["Chị Hoa"]["phone"], R["Chị Hoa"]["fb"], R["Chị Hoa"]["src_from"], R["Chị Hoa"]["received"], R["Chị Hoa"]["status"]) == \
        ("0912 000 111", "https://www.facebook.com/hoa.spa", "SĐT CÔNG TY", "2026-12-01", "lost")
    assert (R["Khách hàng Lan"]["phone"], R["Khách hàng Lan"]["src_from"], R["Anh Nam"]["src_from"]) == ("", "SĐT CÔNG TY", "PAGE LB")
    p = client.post(f"{D}/preview", json={"text": "BÁO CÁO KHÁCH MỚI THÁNG 12\n" + _paste(r1)}).json()
    assert p["head"] and p["top"] == ["BÁO CÁO KHÁCH MỚI THÁNG 12"] and [x["name"] for x in p["rows"]] == ["Chị Hoa"]


def test_dan_trang_thai_va_gia_tri_chuyen_sheet_cu(client):
    """Chuyển sheet cũ: trạng thái phủ định / lấy mẫu / mua chỗ khác không thành Đã lấy hàng, chữ khác hai chữ chuẩn có cảnh báo ghi rõ CRM hiểu
    thành gì; giá trị có phần lẻ (39.480.000,00) không bị nhân 100; báo cáo đúng số ra đơn, giá trị."""
    _seed()
    cases = [("Chưa chốt", "", "lost"), ("KHÔNG CHỐT ĐƯỢC", "", "lost"), ("Khách chưa chốt đơn", "", "lost"), ("Đã lấy mẫu thử", "", "care"),
             ("Khách đã mua bên khác", "", "lost"), ("ĐÃ LẤY HÀNG", "39.480.000,00", "won"), ("Đã chốt đơn", "39,480,000.00", "won"),
             ("ĐÃ LẤY HÀNG", "39.480.000.00", "won")]
    rows = [[str(i), "", f"Khách {i}", f"0912 00{i} 000", "", "HOTLINE", "", "", "", "", "", "10/12/2026", st, v, "", "", ""]
            for i, (st, v, _) in enumerate(cases, 1)]
    login(client, "kt.a")
    text = _paste(*rows)
    p = client.post(f"{D}/preview", json={"text": text}).json()
    assert [x["status"] for x in p["rows"]] == [c[2] for c in cases]
    assert [x["value"] for x in p["rows"]][5:] == [39_480_000, 39_480_000, None]
    st = [[w["t"] for w in x["warn"] if w["k"] == "status"] for x in p["rows"]]
    assert st[0] == ["Trạng thái “Chưa chốt” → CRM hiểu là Chưa lấy hàng"] and st[3] == ["Trạng thái “Đã lấy mẫu thử” → CRM hiểu là Đang chăm"]
    assert st[5] == [] and st[6] == ["Trạng thái “Đã chốt đơn” → CRM hiểu là Đã lấy hàng"]      # chữ chuẩn của sheet: không cảnh báo
    assert any(w["k"] == "value" for w in p["rows"][7]["warn"]) and not any(w["k"] == "value" for w in p["rows"][5]["warn"])
    assert client.post(f"{D}/import", json={"text": text, "skip": []}).json()["created"] == 8
    T = client.get(f"{D}/report").json()["total"]
    assert (T["won"], T["lost"], T["value"]) == (3, 4, 78_960_000)


def test_dan_lai_du_lieu_cu_van_bao_trung(client):
    """Trùng data so theo khoảng cách giữa hai ngày nhận (≤ 90 ngày), không theo hôm nay: dán lại dòng cũ của sheet (nhận đã quá 90 ngày) vẫn
    bị báo trùng, không nhập đôi; cùng SĐT nhưng nhận cách hơn 90 ngày là lượt khách mới."""
    _seed()
    login(client, "kt.a")
    old = ["1", "", "Khách Cũ", "0912 000 111", "", "HOTLINE", "", "SALE AN", "SALE BÌNH", "KT A", "", "01/09/2026", "ĐÃ LẤY HÀNG", "5.000.000",
           "", "", ""]
    assert client.post(f"{D}/import", json={"text": _paste(old), "skip": []}).json()["created"] == 1
    new = ["2", "", "Khách Mới", "0912 000 222", "", "HOTLINE", "", "", "", "", "", "10/12/2026", "", "", "", "", ""]
    text = _paste(old, new)
    p = client.post(f"{D}/preview", json={"text": text}).json()
    R = {x["name"]: x for x in p["rows"]}
    assert not R["Khách Cũ"]["pick"] and R["Khách Mới"]["pick"]
    assert any(w["k"] == "dup" and "Khách Cũ · nhận 01/09/2026 · Sale Bình" in w["t"] for w in R["Khách Cũ"]["warn"])
    r = client.post(f"{D}/import", json={"text": text, "skip": [x["i"] for x in p["rows"] if not x["pick"]]}).json()
    assert r["created"] == 1 and db.one("SELECT COUNT(*) n FROM lead_data WHERE phone='0912 000 111'")["n"] == 1
    T = client.get(f"{D}/report").json()["total"]
    assert (T["total"], T["won"], T["value"]) == (2, 1, 5_000_000)
    again = ["3", "", "Khách Cũ quay lại", "0912 000 111", "", "HOTLINE", "", "", "", "", "", "10/12/2026", "", "", "", "", ""]
    p = client.post(f"{D}/preview", json={"text": _paste(again)}).json()
    assert p["rows"][0]["pick"] and not any(w["k"] in ("dup", "dup_paste") for w in p["rows"][0]["warn"])
    assert client.post(D, json={"name": "Khách Cũ 2", "phone": "0912000111", "received": "2026-09-20"}).json()["dup"] is True
    assert client.post(D, json={"name": "Khách Cũ 3", "phone": "0912000111", "received": "2026-12-10"}).json()["ok"] is True
    # trong chính bảng dán: cùng SĐT, nhận cách hơn 90 ngày không phải dòng lặp
    p = client.post(f"{D}/preview", json={"text": _paste(new, ["4", "", "Khách Mới hồi tháng 8", "0912 000 222", "", "", "", "", "", "", "",
                                                                "01/08/2026", "", "", "", "", ""])}).json()
    assert not any(w["k"] == "dup_paste" for w in p["rows"][1]["warn"])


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


def test_bao_cao_du_cot_nguon_va_tim_sdt(client):
    """Bảng theo team / sale có cột cho mọi nguồn có data (đủ 5 nguồn chuẩn, không gộp nguồn thứ 5 vào "Khác"); ô tìm SĐT so như báo trùng:
    data lưu +84… hoặc mất số 0 đầu vẫn tìm ra bằng số có 0, và ngược lại."""
    _seed()
    with db.cursor() as con:
        for i, src in enumerate(["Sếp"] * 5 + ["Hotline"] * 4 + ["Marketing"] * 3 + ["HCNS"] * 2 + ["Trợ lý", ""]):
            con.execute("""INSERT INTO lead_data(name,source,team,sale,status,received,created,created_by,created_name)
                           VALUES(?,?,'An','Sale Bình','open','2026-12-01','2026-12-01T08:00','kt.a','Kế toán A')""", (f"Khách {i}", src))
    k = login(client, "kt.a")
    R = k.get(f"{D}/report").json()
    assert R["src_cols"] == ["Sếp", "Hotline", "Marketing", "HCNS", "Trợ lý", "Khác / thiếu nguồn"]
    assert {x["k"]: x["by_src"] for x in R["by_team"]}["An"] == [5, 4, 3, 2, 1, 1]
    a = _add(k, name="A", phone="+84 912 345 678")
    b = _add(k, name="B", phone="912345679")                                  # Excel bỏ số 0 đầu
    c = _add(k, name="C", phone="0912345670")
    assert _ids(k, q="0912345678") == {a} and _ids(k, q="0912 345 679") == {b} and _ids(k, q="+84912345670") == {c}
    assert _ids(k, q="0912345") == {a, b, c}                                  # gõ một đoạn có số 0 đầu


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
    assert nd["mine_sale"] == "Sale Bình"                                     # link "Xem cả" lọc đúng sale (trưởng nhóm cũng là sale)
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
    assert live.AREA_PAGES["newdata"] == {"newdata"} and notify.AREA_LINK["newdata"] == "#newdata?f="     # f trống: ndGo bỏ bộ lọc cũ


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
    # nhóm nghìn kèm phần lẻ (định dạng Số của Google Sheets): bỏ phần lẻ, không nhân 100; dấu lẻ trùng dấu nhóm / nhóm lẫn dấu: báo không đọc được
    assert [lead_data._money(x) for x in ("39.480.000,00", "39,480,000.00", "1.234,56", "39.480.000.00", "39.480,000", "1.500.000,5 đ")] == \
        [(39480000, True), (39480000, True), (1235, True), (None, False), (None, False), (1500000, True)]
    assert [lead_data._status(x) for x in ("ĐÃ LẤY HÀNG", "CHƯA LẤY HÀNG", "", "Đang chăm", "???")] == ["won", "lost", "open", "care", None]
    # câu phủ định / lấy mẫu / mua chỗ khác không thành Đã lấy hàng; "chốt" đứng riêng không đủ
    assert [lead_data._status(x) for x in ("Chưa chốt", "KHÔNG CHỐT ĐƯỢC", "Khách chưa chốt đơn", "Đã lấy mẫu thử", "Khách đã mua bên khác",
                                           "Đã mua hàng bên khác", "k lấy", "Đã chốt đơn", "Chốt đơn 5tr", "Đã ra đơn", "Đã mua hàng", "Chốt")] == \
        ["lost", "lost", "lost", "care", "lost", "lost", "lost", "won", "won", "won", "won", None]
    assert lead_data._day("0001-01-01", today) is None and lead_data._day("01/01/1999", today) is None     # năm ngoài 2000–2100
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
    assert "#newdata?f=chua-chia" in ib and "ndLnk('cho-giao',{t:N.team})" in ib and "ndLnk('open',{s:N.mine_sale})" in ib and "I.newdata" in ib
    assert "ndTkRow(x,N.mine_sale)" in ib and "typeof dl==='string'&&dl[0]==='#'?dl:UX_LINK[ev.area]" in khoi("function liveToast(", "document.")


@NODE
def test_giao_dien_link_loc_sale_team(tmp_path):
    """Link thông báo / Việc cần làm #newdata?f=…&s=…&t=…: bỏ bộ lọc cũ, lọc đúng tình trạng + sale / team (trưởng nhóm bấm "Xem cả N data chưa
    liên hệ" chỉ thấy data giao cho chính mình); link không có f giữ bộ lọc; dấu ' trong tên được mã hoá (link nằm trong onclick)."""
    r = _node("""const R={go:[]};globalThis.location={hash:'#newdata?f=open&s=Sale%20B%C3%ACnh&id=7',replace:u=>R.go.push(u)};const state={ldTab:''};
const iso=d=>'2026-12-11';""" + "\n".join([dong("const ND_ST="), dong("const ND_LIM="), dong("const ndLnk="), dong("function ndState("), dong("function ndGo(")]) + """
const S=ndState();S.team='Dũng';S.st='won';S.q='abc';ndGo();R.a={st:S.st,sale:S.sale,team:S.team,open:S.open,q:S.q};
location.hash=ndLnk('cho-giao',{t:"An's"});ndGo();R.b={st:S.st,sale:S.sale,team:S.team};
R.l=[ndLnk('open',{s:"Sale O'Neil",id:5}),ndLnk('chua-chia'),ndLnk('open',{s:''})];
location.hash='#newdata';S.st='care';ndGo();R.c=S.st;console.log(JSON.stringify(R));""", tmp_path)
    assert r["a"] == {"st": "open", "sale": "Sale Bình", "team": "", "open": 7, "q": ""}
    assert r["b"] == {"st": "cho-giao", "sale": "", "team": "An's"}
    assert r["l"] == ["#newdata?f=open&s=Sale%20O%27Neil&id=5", "#newdata?f=chua-chia", "#newdata?f=open"] and r["c"] == "care"


def test_giao_dien_thanh_chon_va_doi_nguoi_dung():
    """Điện thoại: thanh "Đã chọn N" nổi ở đáy màn hình — #ndList không giữ transform của hiệu ứng hiện trang (khung chứa của position:fixed),
    chừa chỗ dưới danh sách khi đang chọn; đổi tài khoản trong cùng tab: bỏ bộ lọc, dòng đã chọn, bản nháp dán Excel của người trước."""
    css = khoi("/* Data khách mới (tab trong trang Khách tiềm năng)", "</style>")
    assert "#main>#ndList{animation-fill-mode:backwards}" in css and "#ndList:has(.ndbulk){padding-bottom:" in css
    assert "#main>*{animation:rise .2s ease-out both}" in SRC                 # luật chung mà #ndList ghi đè
    assert '<i class="ndbr" aria-hidden="true"></i>' in khoi("function ndBulkBar(", "function ndBulk(")     # ngắt 2 hàng trên điện thoại
    assert "state.nd=state.ndD=state.ndR=state.ndImp=null" in dong("async function boot(")
