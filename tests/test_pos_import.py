"""Nhập dữ liệu cũ của trang Hỗ trợ khách từ 3 bố cục Google Sheet (dữ liệu giả, cùng cấu trúc file thật)."""
import base64
from io import BytesIO

from app import db, pos_import

STORE = [
    ["STT", "Ngày", "Người phụ trách", "Khách hàng", "Mã", "Tên sản phẩm", "Nhóm hàng hóa", "Số lượng quà", "Giá", "Thành tiền", "Tổng", "Chi phí phát sinh", "Số tiền"],
    ["1", "29/08/2026", "Sale 1", "KH000001 Khách A", "SP000001", "Mặt nạ Dermaxilic", "Dermaxilic", "16", "108.000", "1.728.000", "1.728.000", "Tiền xăng xe", "300.000"],
    ["2", "13/09/2026", "Sale 1", "KH000002 - Khách B", "SP000001", "Mặt nạ Dermaxilic", "Dermaxilic + wb", "10", "108.000", "1.080.000", "", "Tiền xăng xe", "300.000"],
    ["", "", "", "", "SP000002", "Túi Dermaxilic", "", "50", "4.800", "240.000", "", "Chân standee", "275.000"],
    ["3", "5/10/2026", "Sale 1", "KH000003 - Khách C", "", "sp mang đi sự kiện đang để giá bán", "", "", "", "", "", "Tiền xe", "3.320.000"],
    ["", "", "", "", "", "", "", "", "", "", "", "Tiền ăn trưa", "210.000"],
    ["4", "12/12/2026", "Sale 3", "KH000004 - Khách D"],          # chưa có quà / chi phí
    ["5"],
]
GIFT = [
    ["cập nhật đến hết 03/12"],
    ["STT", "Ngày", "Người phụ trách", "Khách hàng", "Mã/ Tên sản phẩm", "Nhóm hàng hóa", "Số lượng quà", "Giá", "Thành tiền"],
    ["1", "23/06/2026", "Sale 2", "Hồng Nhung\nTặng khách trải nghiệm", "Toner Wonder Bath", "Wonder Bath", "1", "385.000", "385.000"],
    ["", "", "", "", "Túi Dermaxilic (D)", "", "1", "0", "0"],
    ["2", "27/07/2026", "Sale 1", "Gửi tặng Khách F live", "Kem Dermaxilic", "Dermaxilic", "1", "295.000", "295.000"],
    ["3", "10/11/2026", "KT", "KH000005 - Khách G", "Gội Dermaxilic (Hàng Mẫu)", "Dermaxilic", "1", "", "0"],
]
OFFICE = [
    ["cập nhật hết ngày 02/12"], [""],
    ["STT", "Khách hàng và người đi kèm"],
    ["", "Ngày", "Người phụ trách", "Khách hàng", "Người đi kèm ", "Mã/ Tên sản phẩm ", "Số lượng quà", "Giá", "Thành tiền", "Nội dung ", "Thành tiền",
     "Người Phụ trách", "Nội dung chi tiêu", "Thành tiền"],
    ["Tháng 4", "TLLinh 4 lần"],
    ["1", "03/04/2026", "Sale 1", "1. Khách H\n2. Khách I (không đến)", "", "Thạch nghệ", "6", "700.000", "4.200.000", "Hoa tươi", "2.700.000", "Sếp", "Tiền ăn", "13.098.942"],
    ["", "", "", "", "", "", "", "", "", "Trái Cây", "577.000"],
    ["2", "27/08/2026", "Sale 1", "Team Khách K", "Khách L, Khách M", "MN Dermaxilic", "25", "108.000", "2.700.000", "5 bó hoa", "1.017.000"],
    ["", "", "", "", "", "Hộp Dermaxilic", "5", "19.000", "", "Chi phí nhân công", "500.000"],
    ["3", "28/08/2026", "Sale 1", "", "Lần gặp 2", "Kem Dermaxilic", "1", "250.000", "250.000"],
    ["Tháng 12"],
    ["1", "02/12/2026", "Sale 3", "Khách N", "Lần gặp 1", "retinal krlab", "1", "210.000", "", "hoa + ship", "169.000"],
]


def test_doc_ba_bo_cuc():
    s, w = pos_import.parse("store", STORE)
    assert [r["day"] for r in s] == ["2026-08-29", "2026-09-13", "2026-10-05"]
    assert s[0]["customers"] == [{"code": "KH000001", "name": "Khách A"}]
    assert s[1]["gifts"][1] == {"code": "SP000002", "name": "Túi Dermaxilic", "qty": 50, "price": 4800}
    assert [c["amount"] for c in s[1]["costs"]] == [300000, 275000] and s[1]["brands"] == "Dermaxilic, Wonder Bath"
    assert s[2]["gifts"] == [] and sum(c["amount"] for c in s[2]["costs"]) == 3530000
    assert any("Dòng 7" in x for x in w)                       # khách D chưa có quà / chi phí

    g, _ = pos_import.parse("gift", GIFT)
    assert g[0]["customers"] == [{"code": "", "name": "Hồng Nhung"}] and g[0]["title"] == "Tặng khách trải nghiệm"
    assert g[1]["customers"] == [{"code": "", "name": "Gửi tặng Khách F live"}]
    assert g[2]["gifts"] == [{"code": "", "name": "Gội Dermaxilic (Hàng Mẫu)", "qty": 1, "price": 0}]

    o, _ = pos_import.parse("office", OFFICE)
    assert [r["day"] for r in o] == ["2026-04-03", "2026-08-27", "2026-08-28", "2026-12-02"]
    assert o[2]["customers"] == o[1]["customers"]                # "Lần gặp 2" = cùng khách với lần trước
    del o[2]
    assert [c["name"] for c in o[0]["customers"]] == ["Khách H"]
    assert sum(c["amount"] for c in o[0]["costs"]) == 2700000 + 13098942 + 577000
    assert [c["name"] for c in o[1]["customers"]] == ["Team Khách K", "Khách L", "Khách M"]
    assert o[1]["gifts"][1] == {"code": "", "name": "Hộp Dermaxilic", "qty": 5, "price": 19000}
    assert o[2]["title"] == "Lần gặp 1" and o[2]["brands"] == "Krlab" and o[2]["dqm"] == 1


def _xlsx(tab, rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = tab
    for r in rows:
        ws.append(r)
    buf = BytesIO()
    wb.save(buf)
    return {"name": "x.xlsx", "data": base64.b64encode(buf.getvalue()).decode()}


def test_nhap_lai_khong_trung_va_tu_noi_ten(admin):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active) VALUES(1,'KH000001','Khách A trên KiotViet',1)")
        con.execute("INSERT INTO customers(id,code,name,is_active) VALUES(2,'KH000050','N7 Vip Hồng Nhung Hà Nội - TLL',1)")
        con.execute("INSERT INTO customers(id,code,name,is_active) VALUES(3,'KH000060','Vip Khách H Đông Anh',1)")
        con.execute("INSERT INTO customers(id,code,name,is_active) VALUES(4,'KH000061','Live Khách H Hà Đông',1)")
    body = {"store": _xlsx("THEO DÕI DS SAU SỰ KIỆN", STORE), "gift": _xlsx("CHI PHÍ", GIFT)}
    r = admin.post("/api/pos/import", json=body).json()
    assert (r["store"]["added"], r["store"]["updated"], r["store"]["unlinked"]) == (3, 0, 2)    # KH000002, KH000003 không có trên KiotViet
    assert r["gift"]["auto"] == ["Hồng Nhung → KH000050 N7 Vip Hồng Nhung Hà Nội - TLL"]              # khớp đúng một khách
    r = admin.post("/api/pos/import", json=body).json()
    assert (r["store"]["added"], r["store"]["updated"]) == (0, 3)
    rows = admin.get("/api/pos").json()["rows"]
    assert len(rows) == 6
    first = next(x for x in rows if x["day"] == "2026-08-29")
    assert first["customers"][0]["name"] == "Khách A trên KiotViet" and first["total"] == 1728000 + 300000
    # khách H khớp 2 khách KiotViet → không tự nối
    o = admin.post("/api/pos/import", json={"office": _xlsx("CHI PHÍ", OFFICE)}).json()["office"]
    assert not any(x.startswith("Khách H ") for x in o["auto"])
    assert admin.post("/api/pos/import", json={"store": _xlsx("Sai tab", STORE)}).status_code == 400
