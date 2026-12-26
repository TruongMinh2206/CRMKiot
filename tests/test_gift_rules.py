"""Hàng tặng — đọc luật quà tặng từ Google Sheet (app/gift_rules.py): tiêu đề hai cột "MÃ HÀNG", ô trống = như dòng trên,
tỉ lệ "mua N tặng M", phiên bản luật khi sheet đổi / xoá dòng, chặn tự đọc khi sheet đổi nhiều, sửa tay của kế toán,
nhóm quà, cài đặt, hàm đọc Google Sheet. Dữ liệu giả, không gọi Google (gsheet được thay bằng file giả)."""
import json
import threading
from datetime import datetime

import httpx
import pytest
from fastapi import HTTPException

from app import backup, db, gift_rules as gr, gsheet, live

HANG = "HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG"
DQ = "HÀNG TẶNG ĐỘC QUYỀN"
HANG_HEAD = ["STT", "Mã hàng", "Tên sản phẩm", "Chương trình", "Mã hàng tặng", "Tên hàng tặng"]
DQ_HEAD = ["NHÓM HÀNG HÓA", "MÃ HÀNG", "TÊN SẢN PHẨM", "MÃ HÀNG", "TÊN HÀNG TẶNG", "Hàng tồn hiện Kiot", "Hàng sắp về",
           "Dự kiến ngày về", "CHƯƠNG TRÌNH QUÀ TẶNG", "TÌNH TRẠNG", "NOTE"]
FAKE_ID = "1FakeRulesSheetForTests_0123456789abcd"


def hang(*rows):
    """Tab hãng giả: 2 dòng trống, tiêu đề ở dòng 3, dữ liệu từ dòng 4."""
    return [[], [], HANG_HEAD] + [list(r) for r in rows]


def dq(*rows):
    """Tab độc quyền giả, tiêu đề dòng 1. Mỗi dòng: (hãng, mã mua, tên, mã quà, tên quà, chương trình, tình trạng, note)."""
    return [DQ_HEAD] + [[b, buy, bn, g, gn, "", "", "", t, st, note] for b, buy, bn, g, gn, t, st, note in rows]


def rules(*items):
    """(mã mua, mã quà, chữ chương trình) → tab hãng giả, mỗi luật một dòng."""
    return hang(*[[str(i), b, f"Hàng {b}", t, q, f"Quà {q}"] for i, (b, q, t) in enumerate(items, 1)])


def by_key(rows):
    return {r["rkey"]: r for r in rows}


def active(day=None):
    return by_key(gr.load(day)["active"])


BASE = [("SPA1", "QUA1", "Mua 3 tặng 1"), ("SPA2", "QUA1", "Mua 2 tặng 1"), ("SPB1", "QUB1", "Mua 1 tặng 1"),
        ("SPC1", "QUC1", "Mua 5 tặng 1"), ("SPD1", "QUD1", "Mua 6 tặng 1"), ("SPE1", "QUE1", "Mua 4 tặng 1"),
        ("SPF1", "QUF1", "Mua 2 tặng 1"), ("SPG1", "QUG1", "Mua 10 tặng 1"), ("SPH1", "QUH1", "Mua 1 tặng 1"),
        ("SPI1", "QUI1", "Mua 2 tặng 1")]


def dq_tab():
    return dq(("HÃNG K", "SPK1", "Bộ K1", "QK1", "Cọ K", "Mua 20 tặng 1", "ĐANG DIỄN RA", ""),
              ("", "", "", "QK2", "Hộp K", "Mua 3 tặng 1", "ĐANG DIỄN RA", ""))


@pytest.fixture()
def sheet(client, monkeypatch):
    """File luật giả: sheet.tabs = {tên tab: lưới ô}; sheet.reads = số lần đọc vùng."""
    class Sheet:
        def __init__(self):
            self.tabs, self.reads = {}, 0

        def titles(self, sid):
            assert sid == FAKE_ID
            return list(self.tabs)

        def ranges(self, sid, rngs):
            self.reads += 1
            return {r: self.tabs.get(r.rsplit("!", 1)[0][1:-1].replace("''", "'"), []) for r in rngs}

    s = Sheet()
    monkeypatch.setattr(gsheet, "tab_titles", s.titles)
    monkeypatch.setattr(gsheet, "read_ranges", s.ranges)
    gr.set_sheet(f"https://docs.google.com/spreadsheets/d/{FAKE_ID}/edit#gid=0")
    return s


# ---------------------------------------------------------------------------
# Đọc lưới ô (hàm thuần)
# ---------------------------------------------------------------------------
def test_tieu_de_hai_cot_ma_hang_anh_xa_theo_vi_tri():
    g = dq(("HÃNG X", "SPX1", "Kem X1", "QX1", "Quà X1", "Mua 2 tặng 1", "ĐANG DIỄN RA", ""))
    g[1][5:8] = ["999", "50", "01/01/2027"]                   # tồn / sắp về / ngày về: không dùng
    hi, col = gr._header(g)
    assert hi == 0 and col == {"brand": 0, "buy": 1, "buy_name": 2, "gift": 3, "gift_name": 4, "text": 8, "status": 9, "note": 10}
    (r,) = gr.parse("dq", g)
    assert (r["buy_code"], r["gift_code"], r["n"], r["m"], r["state"], r["sheet_row"]) == ("SPX1", "QX1", 2, 1, "on", 2)
    assert (r["rkey"], r["block"], r["brand"], r["warn"]) == ("dq|SPX1|QX1", "dq:hang x", "HÃNG X", [])
    assert gr._header(hang()) == (2, {"buy": 1, "buy_name": 2, "text": 3, "gift": 4, "gift_name": 5})
    assert gr.parse("hang", [["Bảng giá"], ["Mã", "Tên"]]) == []          # không có dòng tiêu đề
    with pytest.raises(ValueError):
        gr.parse("khac", hang())


def test_o_trong_lay_theo_dong_tren():
    rows = gr.parse("hang", hang(
        ["1", "SPA1", "Gội A1", "Mua 1 tặng 1 chun", "QUA1", "Chun"],
        ["2", "SPA2", "Gội A2", "Mua 1 tặng 1 chun"],                  # trống quà → quà dòng trên
        ["3", "SPB1", "Kem B1", "Mua 1 tặng 1 test +1 túi", "QUB1", "Túi"],
        ["4", "", "", "", "QUB2", "Test"],                              # dòng nối tiếp: quà thứ 2 của SPB1
        ["5"],                                                          # dòng trống (chỉ STT)
        ["6", "SPC1", "Kem C1"],                                        # trống chữ + quà → lấy qua dòng trống: cảnh báo
    ))
    R = by_key(rows)
    assert set(R) == {"hang|SPA1|QUA1", "hang|SPA2|QUA1", "hang|SPB1|QUB1", "hang|SPB1|QUB2", "hang|SPC1|QUB2"}
    assert R["hang|SPA2|QUA1"]["warn"] == [] and R["hang|SPA2|QUA1"]["sheet_row"] == 5
    cont = R["hang|SPB1|QUB2"]
    assert (cont["text"], cont["n"], cont["m"], cont["block"], cont["buy_name"]) == ("Mua 1 tặng 1 test +1 túi", 1, 1, "hang:SPB1", "Kem B1")
    assert "nhieu_qua" in cont["warn"] and "nhieu_qua" in R["hang|SPB1|QUB1"]["warn"]
    c1 = R["hang|SPC1|QUB2"]
    assert (c1["text"], c1["warn"]) == ("Mua 1 tặng 1 test +1 túi", ["ke_thua_qua_dong_trong"])


def test_chua_ra_chuong_trinh_va_thieu_ma_qua_khong_lay_ma_dong_tren():
    prods = {"SPA5": {"name": "Gội A5", "unit": "Chai", "active": True}, "QZ9": {"name": "Bông tắm Z", "active": True}}
    rows = gr.parse("hang", hang(
        ["1", "SPA1", "Gội A1", "Mua 1 tặng 1", "QUA1", "Chun"],
        ["2", "SPA2", "Gội A2", "Mua 1 tặng 1", "", "CHƯA RA CHƯƠNG TRÌNH TẶNG"],
        ["3", "SPA3", "Gội A3", "Mua 1 tặng 1"],                       # dòng trên chưa chạy → không có quà để lấy
        ["4", "SPA4", "Gội A4", "Mua 2 tặng 1", "", "Quà mới thêm"],    # có tên, thiếu mã: không lấy mã QUA1
        ["5", "SPA5", "Gội A5", "Mua 2 tặng 1", "", "Bông Tắm  z"],     # tên trùng đúng một mã KiotViet → điền mã, vẫn cảnh báo
    ), prods)
    R = by_key(rows)
    ns = R["hang|SPA2|ten:chua ra chuong trinh tang"]
    assert (ns["state"], ns["gift_code"], ns["n"]) == ("not_started", "", 1) and "thieu_ma_qua" not in ns["warn"]
    a3 = R["hang|SPA3|ten:"]
    assert a3["gift_code"] == "" and "thieu_ma_qua" in a3["warn"]
    a4 = R["hang|SPA4|ten:qua moi them"]
    assert (a4["gift_code"], a4["gift_name"], a4["state"]) == ("", "Quà mới thêm", "on") and "thieu_ma_qua" in a4["warn"]
    a5 = R["hang|SPA5|ten:bong tam z"]
    assert a5["gift_code"] == "QZ9" and "thieu_ma_qua" in a5["warn"] and "ma_khong_co" not in a5["warn"]
    assert [r["buy_code"] for r in rows if r["gift_code"] == "QUA1"] == ["SPA1"]
    assert gr.parse("hang", hang(["1", "SPA1", "Gội A1", "CHƯA CÓ CHƯƠNG TRÌNH", "QUA1", "Chun"]))[0]["state"] == "not_started"


def test_ten_hang_mua_thieu_ma_khong_lay_ma_dong_tren():
    rows = gr.parse("dq", dq(
        ("HÃNG D", "SPD1", "Kem D1", "QD1", "Mút D", "Mua 6 tặng 1 mút", "ĐANG DIỄN RA", ""),
        ("", "SPD2", "Lăn D2", "", "", "Mua 6 tặng 1 mút", "", ""),
        ("", "", "Bột D3 ", "", "", "Mua 6 tặng 1 mút", "", ""),       # có tên, thiếu mã mua (không thành SPD2)
    ))
    R = by_key(rows)
    b = R["dq|ten:bot d3|QD1"]
    assert (b["buy_code"], b["buy_name"], b["gift_code"], b["state"], b["n"]) == ("", "Bột D3", "QD1", "on", 6)
    assert b["warn"] == ["thieu_ma_mua"] and set(R) == {"dq|SPD1|QD1", "dq|SPD2|QD1", "dq|ten:bot d3|QD1"}
    (b2,) = gr.parse("dq", dq(("HÃNG D", "", "Bột D3", "QD1", "Mút", "Mua 6 tặng 1", "", "")),
                     {"SPD3": {"name": "bột  d3", "active": True}, "QD1": {"name": "Mút", "active": True}})
    assert (b2["buy_code"], b2["rkey"], b2["warn"]) == ("SPD3", "dq|ten:bot d3|QD1", ["thieu_ma_mua"])   # khoá vẫn theo tên


def test_dong_tieu_de_bo_qua_co_ma_mua_trung_ma_qua():
    rows = gr.parse("hang", hang(
        ["1", "SETJ", "Set hộp quà J", "Mua Tặng 1 Hộp Quà +1 Bông Tắm", "SETJ", "Set hộp quà J"],
        ["2", "SPJ1", "Sữa tắm J1", "Mua Tặng 1 Hộp Quà +1 Bông Tắm"],
        ["3", "SPJ2", "Sữa tắm J2", "Mua Tặng 1 Hộp Quà +1 Bông Tắm"],
    ))
    assert [r["rkey"] for r in rows] == ["hang|SPJ1|SETJ", "hang|SPJ2|SETJ"]
    assert all((r["n"], r["m"], r["warn"]) == (1, 1, ["khong_so_mua"]) for r in rows)


def test_mot_o_nhieu_ma_va_ma_ban_khoang_trang_ma_vach_13_so():
    rows = gr.parse("hang", hang(
        ["1", "SPL1\nSPL2 \r\n SPL3", "Bông L1\r\nBông L2\nBông L3", "Mua 10 tặng 1", "QL1", "Gói L"],
        ["2", "\t\r\nSP 100 200​ ", "Kem M", "Mua 2 tặng 1", " \tQM1\r\n", "\tQuà M\t"],
        ["3", 8930000000017, "Kem N", "Mua 2 tặng 1", 8930000000024.0, "Quà N"],     # mã vạch đọc ra số
        ["4", "SPO1, SPO2; SPO3", "Kem O", "Mua 2 tặng 1", "QO1", "Quà O"],
        ["5", "SP900001 SP900002", "Kem P", "Mua 2 tặng 1", "QP1", "Quà P"],
    ))
    R = by_key(rows)
    assert [R[f"hang|SPL{i}|QL1"]["buy_name"] for i in (1, 2, 3)] == ["Bông L1", "Bông L2", "Bông L3"]
    assert {R[f"hang|SPL{i}|QL1"]["block"] for i in (1, 2, 3)} == {"hang:SPL1", "hang:SPL2", "hang:SPL3"}
    assert (R["hang|SP100200|QM1"]["gift_name"], R["hang|SP100200|QM1"]["sheet_row"]) == ("Quà M", 5)
    assert R["hang|8930000000017|8930000000024"]["buy_code"] == "8930000000017"
    assert {"hang|SPO1|QO1", "hang|SPO2|QO1", "hang|SPO3|QO1", "hang|SP900001|QP1", "hang|SP900002|QP1"} <= set(R)
    assert gr._codes(8930000000055) == ["8930000000055"] == gr._codes(8.930000000055e12)
    assert gr._codes("Không có") == [] and gr._codes("SP 12") == ["SP12"] and gr._codes(None) == []


@pytest.mark.parametrize("text, unit, want", [
    ("Mua 3 tặng 2 Sữa Tắm 500ml", None, (3, 2, None, "on", [])),
    ("Mua Tặng 1 Hộp Quà +1 Bông Tắm", None, (1, 1, None, "on", ["khong_so_mua"])),
    ("Mua 1 cặp tặng 1 test", "Cặp", (1, 1, "cặp", "on", [])),
    ("Mua 1 cặp tặng 1 test", "Chai", (1, 1, "cặp", "on", ["don_vi"])),           # cặp mà hàng bán theo chai: chỉ cảnh báo
    ("Mua 1 cặp tặng 1 test", None, (1, 1, "cặp", "on", [])),
    ("Mua 20 kcn tặng 1 KCN \n", None, (20, 1, None, "on", [])),
    ("Mua 1 Chai tặng 1 Gói Khăn Ướt", None, (1, 1, None, "on", [])),
    ("MUA2TẶNG1", None, (2, 1, None, "on", [])),
    ("Mua 1 Tặng 1 Ủ Tóc 120ml+ Hộp Quà\r\nMua 1 Tặng 1 sữa tắm", None, (1, 1, None, "on", [])),   # 2 dòng cùng tỉ lệ
    ("Mua 3 tặng 1\nMua 4 tặng 1\nTÙY LÔ HÀNG", None, (None, None, None, "manual", ["khong_doc_duoc"])),
    ("Mua 3 hoặc 4 tặng 1 túi", None, (None, None, None, "manual", ["khong_doc_duoc"])),
    ("Mua 3 tặng 1 hoặc mua 4 tặng 1", None, (None, None, None, "manual", ["khong_doc_duoc"])),
    ("Mua 10 thùng tặng 2 gói\nMua 20 thùng tặng 5 gói", None, (None, None, "thùng", "manual", ["don_vi", "khong_doc_duoc"])),
    ("Mua 10 thùng tặng 2 gói", None, (None, None, "thùng", "manual", ["don_vi"])),
    ("Mua 10 thùng tặng 2 gói", "Thùng", (10, 2, "thùng", "on", [])),
    ("Mua 2 sữa tắm tặng 1 mini\nSlg tặng có hạn (50), hết hàng là hết", None, (2, 1, None, "on", ["quota"])),
    ("Tặng 1 túi", None, (None, None, None, "manual", ["khong_doc_duoc"])),
    ("", None, (None, None, None, "manual", ["khong_doc_duoc"])),
    ("Mua 0 tặng 1", None, (None, None, None, "manual", ["khong_doc_duoc"])),
])
def test_doc_ti_le(text, unit, want):
    r = gr.ratio(text, unit)
    assert (r["n"], r["m"], r["unit"], r["state"], r["warn"]) == want


def test_tinh_trang_doc_quyen_lay_theo_dong_tren_trong_khoi():
    rows = gr.parse("dq", dq(
        ("HÃNG E", "SPE1", "Kem E1", "QE1", "Quà E1", "Mua 2 tặng 1", "ĐANG DIỄN RA", ""),
        ("", "SPE2", "Kem E2", "", "", "Mua 2 tặng 1", "", ""),                 # trống → ĐANG DIỄN RA
        ("", "SPE3", "Kem E3", "QE3", "Quà E3", "Mua 3 tặng 1", "KẾT THÚC", ""),
        ("", "SPE4", "Kem E4", "", "", "Mua 3 tặng 1", "", ""),                 # trống → KẾT THÚC
        ("HÃNG F", "SPF1", "Kem F1", "QF1", "Quà F1", "Mua 1 tặng 1", "", ""),  # khối mới: không lấy KẾT THÚC của khối trên
        ("", "SPF2", "Kem F2", "QF2", "Quà F2", "Mua 1 tặng 1", "CHƯA DIỄN RA", ""),
    ))
    assert {r["buy_code"]: r["state"] for r in rows} == {"SPE1": "on", "SPE2": "on", "SPE3": "ended", "SPE4": "ended",
                                                         "SPF1": "on", "SPF2": "not_started"}
    assert {r["block"] for r in rows} == {"dq:hang e", "dq:hang f"} and by_key(rows)["dq|SPE4|QE3"]["n"] == 3


def test_ghi_chu_co_dieu_kien_va_so_nhap():
    rows = gr.parse("dq", dq(
        ("HÃNG G", "SPG1", "Kem G1", "QG1", "Cốc mới", "Mua 1 tặng 1", "ĐANG DIỄN RA", ""),
        ("", "", "", "QG2", "Cốc cũ", "Mua 1 tặng 1", "ĐANG DIỄN RA", "Tặng cốc mới k tặng cốc cũ"),
        ("", "SPG2", "Kem G2", "QG3", "Túi", "Mua 6 tặng 1", "", 10),           # số nháp kế hoạch → bỏ
        ("", "SPG3", "Kem G3", "", "", "Mua 6 tặng 1", "", "1,666666667"),
        ("", "SPG4", "Kem G4", "QG4", "Hộp", "Mua 2 tặng 1", "", "Hàng về 20/12"),
    ))
    R = by_key(rows)
    assert "note" in R["dq|SPG1|QG2"]["warn"] and R["dq|SPG1|QG2"]["note"] == "Tặng cốc mới k tặng cốc cũ"
    assert "note" not in R["dq|SPG1|QG1"]["warn"]
    assert (R["dq|SPG2|QG3"]["note"], R["dq|SPG3|QG3"]["note"], R["dq|SPG2|QG3"]["warn"]) == ("", "", [])
    assert R["dq|SPG4|QG4"]["note"] == "Hàng về 20/12" and R["dq|SPG4|QG4"]["warn"] == []


def test_dong_trung():
    rows = gr.parse("hang", hang(
        ["1", "SPT1", "Sữa tắm T1", "Mua 2 tặng 1 túi ", "QT1", "Túi T"],
        ["2", "SPT2", "Sữa tắm T2", "Mua 2 tặng 1", "QT1", "Túi T"],
        ["3", "SPT1", "Sữa tắm T1 (Chai)", "Mua 2 tặng 1"],                    # trùng y hệt dòng 1 (quà như dòng trên) → bỏ
        ["4", "SPT2", "Sữa tắm T2", "Mua 3 tặng 1", "QT1", "Túi T"],            # trùng mã, khác tỉ lệ → xem tay
    ))
    R = by_key(rows)
    assert len(rows) == 2 and (R["hang|SPT1|QT1"]["sheet_row"], R["hang|SPT1|QT1"]["state"]) == (4, "on")
    t2 = R["hang|SPT2|QT1"]
    assert (t2["state"], t2["n"], t2["warn"]) == ("manual", None, ["trung_dong"])


def test_nhieu_qua_tang_k_cho_k_qua_va_ma_kiotviet():
    prods = {"SPW1": {"name": "Gội W1", "unit": "Chai", "active": True}, "QW1": {"name": "Test W1", "active": True},
             "QW2": {"name": "Test W2", "active": False}}
    rows = gr.parse("hang", hang(
        ["1", "SPW1", "Gội W1", "Mua 1 tặng 2 test", "QW1", "Test W1"],
        ["2", "", "", "", "QW2", "Test W2"],
        ["3", "SPW9", "Gội W9", "Mua 2 tặng 1", "QW1", "Test W1"],
    ), prods)
    R = by_key(rows)
    a, b = R["hang|SPW1|QW1"], R["hang|SPW1|QW2"]
    assert (a["m"], b["m"]) == (1, 1) and {"nhieu_qua", "m_chia"} <= set(a["warn"]) & set(b["warn"])
    assert "ngung_kd" in b["warn"] and R["hang|SPW9|QW1"]["warn"] == ["ma_khong_co"]


def test_chu_ky_chi_doi_khi_cach_cham_doi():
    a = gr.parse("hang", hang(["1", "SPA1", "Gội A1", "Mua 2 tặng 1", "QUA1", "Túi"]))[0]
    b = gr.parse("hang", hang([], ["7", "SPA1", "Gội A1 (mới)", "Mua 2  tặng 1 ", "QUA1", "Túi to"]))[0]
    c = gr.parse("hang", hang(["1", "SPA1", "Gội A1", "Mua 3 tặng 1", "QUA1", "Túi"]))[0]
    assert a["sig"] == b["sig"] != c["sig"] and (a["sheet_row"], b["sheet_row"]) == (4, 5)


def test_do_ten_tab():
    titles = ["Format", "HÀNG ĐỘC QUYỀN (LƯU TRỮ)", "HÀNG ĐỘC QUYỀN", "HÀNG TẶNG", "Bản sao của HÀNG TẶNG ĐỘC QUYỀN",
              HANG, DQ + " "]
    assert gr._tabs(titles) == {"hang": HANG, "dq": DQ + " "}
    assert gr._tabs(["HÀNG TẶNG KHUYẾN MÃI T1", "hàng tặng độc quyền mới"]) == {"hang": "HÀNG TẶNG KHUYẾN MÃI T1",
                                                                                "dq": "hàng tặng độc quyền mới"}
    assert gr._tabs(titles, {"hang": "", "dq": "hàng tặng độc quyền"}) == {"hang": HANG, "dq": DQ + " "}
    assert gr._tabs(titles, {"dq": "Không có"})["dq"] is None
    assert gr._tabs(["HÀNG ĐỘC QUYỀN", "HÀNG TẶNG"]) == {"hang": None, "dq": None}
    assert gr._rng("Tab 'A'") == "'Tab ''A'''!A1:Z1000"


# ---------------------------------------------------------------------------
# Đọc file + phiên bản luật
# ---------------------------------------------------------------------------
def test_lan_dau_doc_ap_cho_moi_don_cu_doc_lai_khong_doi_thi_khong_ghi(sheet, monkeypatch):
    sheet.tabs = {"Format": [["x"]], HANG: rules(*BASE), DQ: dq_tab()}
    saves, emits = [], []
    monkeypatch.setattr(backup, "save", lambda *a, **k: saves.append(1))
    monkeypatch.setattr(live, "emit", lambda *a, **k: emits.append(a))
    st = gr.sync_rules("Kế toán A")
    assert (st["added"], st["closed"], st["changed"], st["unchanged"], st["rows"], st["error"]) == (12, 0, 0, 0, 12, "")
    assert (st["by"], st["at"], st["tabs"], st["warn"]) == ("Kế toán A", "2026-12-11T09:00", {"hang": HANG, "dq": DQ}, 2)
    assert {r["valid_from"] for r in db.rows("SELECT valid_from FROM gift_rules")} == {None}
    assert saves and emits[-1][0] == "gifts"
    before = db.rows("SELECT * FROM gift_rules ORDER BY id")
    saves.clear()
    emits.clear()
    st = gr.sync_rules("Kế toán A")
    assert (st["added"], st["closed"], st["changed"], st["unchanged"]) == (0, 0, 0, 12)
    assert db.rows("SELECT * FROM gift_rules ORDER BY id") == before and not saves and not emits
    s = gr.status()
    # khối độc quyền 1 hàng 2 quà (cảnh báo nhieu_qua) chỉ để biết, không tính "cần xem"
    assert (s["configured"], s["rows"], s["review"]) == (True, 12, 0)
    assert all("nhieu_qua" in r["warn"] and not gr.needs_review(r) for r in gr.load()["active"] if r["src"] == "dq")
    assert (gr.last_sync()["unchanged"], gr.last_sync()["rows"]) == (12, 12) and "review" not in gr.last_sync()


def test_doi_ti_le_ra_phien_ban_moi_xoa_dong_thi_het_han(sheet, clock):
    sheet.tabs = {HANG: rules(*BASE), DQ: dq_tab()}
    gr.sync_rules("KT")
    clock.set(datetime(2026, 12, 15, 10, 0))
    items = [("SPA1", "QUA1", "Mua 4 tặng 1")] + BASE[1:9]               # SPA1 đổi 3 → 4; SPI1 bị xoá khỏi sheet
    g = rules(*items)
    g[4][2] = "Tên mới của SPA2"                                          # đổi tên: sửa tại chỗ, không ra phiên bản
    sheet.tabs = {HANG: g, DQ: dq_tab()}
    st = gr.sync_rules("KT")
    assert (st["added"], st["changed"], st["closed"], st["unchanged"]) == (0, 1, 1, 10)
    assert db.rows("SELECT n, valid_from, valid_to FROM gift_rules WHERE rkey='hang|SPA1|QUA1' ORDER BY id") == [
        {"n": 3.0, "valid_from": None, "valid_to": "2026-12-14"}, {"n": 4.0, "valid_from": "2026-12-15", "valid_to": None}]
    assert db.one("SELECT valid_to FROM gift_rules WHERE rkey='hang|SPI1|QUI1'")["valid_to"] == "2026-12-15"
    assert db.rows("SELECT buy_name, valid_from FROM gift_rules WHERE rkey='hang|SPA2|QUA1'") == [
        {"buy_name": "Tên mới của SPA2", "valid_from": None}]
    # chấm theo ngày: đơn cũ dùng luật cũ, đơn mới dùng luật mới; dòng đã xoá còn chạy hết hôm nay, hôm sau sang expired
    assert active("2026-12-01")["hang|SPA1|QUA1"]["n"] == 3 and active("2026-12-15")["hang|SPA1|QUA1"]["n"] == 4
    assert "hang|SPI1|QUI1" in active("2026-12-15") and "hang|SPI1|QUI1" not in active("2026-12-16")
    exp = by_key(gr.load("2026-12-16")["expired"])
    assert set(exp) == {"hang|SPI1|QUI1"} and exp["hang|SPI1|QUI1"]["valid_to"] == "2026-12-15"
    assert gr.load(datetime(2026, 12, 16, 8, 0))["expired"] == gr.load("2026-12-16")["expired"]
    assert len(gr.load()["active"]) == 12 and gr.status()["rows"] == 11    # hôm nay (15/12): SPI1 còn chạy nốt hôm nay
    with pytest.raises(ValueError):
        gr.load("15/12/2026")
    # luật mới thêm sau lần đọc đầu → áp từ hôm nay
    sheet.tabs = {HANG: rules(*(items + [("SPJ1", "QUJ1", "Mua 2 tặng 1")])), DQ: dq_tab()}
    assert gr.sync_rules("KT")["added"] == 1
    assert db.one("SELECT valid_from FROM gift_rules WHERE rkey='hang|SPJ1|QUJ1'")["valid_from"] == "2026-12-15"
    assert "hang|SPJ1|QUJ1" not in active("2026-12-14")


def test_sua_hai_lan_trong_ngay_va_hoan_lai_dong_xoa_nham(sheet, clock):
    sheet.tabs = {HANG: rules(*BASE)}
    gr.sync_rules("KT")
    clock.set(datetime(2026, 12, 12, 9, 0))
    for t in ("Mua 4 tặng 1", "Mua 5 tặng 1"):                             # đổi 2 lần trong ngày: bản mở hôm nay sửa thẳng
        sheet.tabs = {HANG: rules(("SPA1", "QUA1", t), *BASE[1:])}
        gr.sync_rules("KT")
    assert db.rows("SELECT n, valid_from, valid_to FROM gift_rules WHERE rkey='hang|SPA1|QUA1' ORDER BY id") == [
        {"n": 3.0, "valid_from": None, "valid_to": "2026-12-11"}, {"n": 5.0, "valid_from": "2026-12-12", "valid_to": None}]
    sheet.tabs = {HANG: rules(*BASE[:-1])}
    assert gr.sync_rules("KT")["closed"] == 1                             # xoá nhầm SPI1 (hết hạn hôm nay)…
    sheet.tabs = {HANG: rules(*BASE)}
    assert gr.sync_rules("KT")["added"] == 1                              # …rồi hoàn lại cùng ngày: mở lại đúng bản cũ
    assert db.rows("SELECT valid_from, valid_to FROM gift_rules WHERE rkey='hang|SPI1|QUI1'") == [{"valid_from": None, "valid_to": None}]
    assert [r["rkey"] for r in gr.load()["active"]].count("hang|SPI1|QUI1") == 1


def test_thay_doi_la_chuong_trinh_moi_hay_sua_nham(sheet, clock):
    """Đọc lại thấy thay đổi: mặc định chương trình mới áp từ hôm nay; quản lý chọn "sửa nhầm" thì dòng mới lấy ngày bắt đầu của dòng cũ,
    dòng cũ xoá khỏi lịch sử (đổi mã trên cùng dòng sheet, đổi tỉ lệ, dòng mới, dòng bị xoá)."""
    blk = lambda first, kem="Mua 5 tặng 1": dq(("HÃNG X", first, "Serum X", "BONG", "Bông Tắm", "Mua 5 tặng 1", "ĐANG DIỄN RA", ""),  # noqa: E731
                                               ("", "KCN1", "Kem Chống Nắng X", "", "", "Mua 5 tặng 1", "", ""),
                                               ("", "KEM1", "Kem X", "", "", kem, "", ""))
    sheet.tabs = {HANG: rules(*BASE[:3]), DQ: blk("SROLD")}
    gr.sync_rules("KT")                                                    # 11/12: lần đầu, áp cho mọi đơn cũ
    clock.set(datetime(2026, 12, 15, 9, 0))
    sheet.tabs = {HANG: rules(*BASE[:2], ("SPZ1", "QUZ1", "Mua 2 tặng 1")), DQ: blk("SRNEW", "Mua 4 tặng 1")}
    st = gr.sync_rules("KT")
    assert (st["added"], st["changed"], st["closed"]) == (2, 1, 2)
    ch = {c["kind"] + ":" + ((c["new"] or c["old"])["buy_code"]): c for c in gr.changes()}
    assert set(ch) == {"replace:SRNEW", "change:KEM1", "add:SPZ1", "close:SPB1"}
    assert (ch["replace:SRNEW"]["old"]["buy_code"], ch["replace:SRNEW"]["day"], ch["close:SPB1"]["day"]) == ("SROLD", "2026-12-15", "2026-12-15")
    # mặc định: đơn ngày 12 vẫn theo luật cũ
    d12 = active("2026-12-12")
    assert "dq|SROLD|BONG" in d12 and "dq|SRNEW|BONG" not in d12 and d12["dq|KEM1|BONG"]["n"] == 5 and "hang|SPZ1|QUZ1" not in d12
    # sửa nhầm (đổi sang mã đang bán): dòng mới áp cả ngày trước, dòng mã cũ xoá khỏi lịch sử
    assert gr.backdate([ch["replace:SRNEW"]["key"]], by="KT") == 1
    d12 = active("2026-12-12")
    assert "dq|SRNEW|BONG" in d12 and "dq|SROLD|BONG" not in d12 and d12["dq|KEM1|BONG"]["n"] == 5
    assert not db.rows("SELECT 1 FROM gift_rules WHERE rkey='dq|SROLD|BONG'")
    assert {c["kind"] for c in gr.changes()} == {"change", "add", "close"}
    with pytest.raises(HTTPException):
        gr.backdate(["replace:999:998"])
    assert gr.backdate("all") == 3                                        # còn lại cũng là sửa nhầm
    d12 = active("2026-12-12")
    assert d12["dq|KEM1|BONG"]["n"] == 4 and "hang|SPZ1|QUZ1" in d12 and "hang|SPB1|QUB1" not in d12
    assert "hang|SPB1|QUB1" not in by_key(gr.load("2026-12-16")["expired"]) and gr.changes() == []
    assert db.rows("SELECT valid_from FROM gift_rules WHERE rkey IN ('dq|KEM1|BONG','hang|SPZ1|QUZ1','dq|SRNEW|BONG')") == [{"valid_from": None}] * 3


def test_do_ma_tuong_duong_ham_thuan():
    """Mã trong luật đã ngừng bán / lâu không bán ↔ mã đang bán giống tên nhất (không phụ thuộc thứ tự từ, bỏ Mẫu Mới / dung tích / quy
    cách / VAT, KCN = Kem Chống Nắng, HAB5 = HA B5); chỉ nhận cặp chắc chắn; dòng chỉ có tên ↔ mã duy nhất có đủ các từ."""
    from datetime import date
    P = {"OLD1": {"name": "Serum HA B5 Plus Exosome Lunara (30/Thùng)", "active": False, "cat": "SERUM"},
         "NEW1": {"name": "Serum Exosome HAB5 Plus Lunara Mẫu Mới 100ml (40H/TH) (D)", "active": True, "cat": "SERUM"},
         "OLD2": {"name": "KCN Lunara Broad Spectrum (100T/Thùng)(VAT)", "active": False, "cat": "KCN"},
         "NEW2": {"name": "Kem Chống Nắng Nâng Tone Phổ Rộng Lunara Mẫu Mới 50ml (100T/Thùng)(VAT) (D)", "active": True, "cat": "KCN"},
         "KHAC2": {"name": "Kem Chống Nắng Sorel Kids 30ml", "active": True, "cat": "KCN"},       # tên gần giống nhưng hãng khác
         "OLD3": {"name": "Serum Vitamin C Tamar 30ml", "active": True, "cat": "SERUM"},          # lâu không bán, không mã nào đủ giống
         "C3A": {"name": "Serum Vitamin C Tamar Trắng 30ml", "active": True, "cat": "SERUM"},
         "C3B": {"name": "Serum Vitamin C Tamar Hồng 30ml", "active": True, "cat": "SERUM"},
         "SOLD": {"name": "Gội Xả Wena Trắng 500ml", "active": True, "cat": "GX"},                 # còn bán: không phải mã cũ
         "SOLD2": {"name": "Gội Xả Wena Đỏ 500ml", "active": True, "cat": "GX"},
         "MOP": {"name": "Gội Xả Wena Trắng 500ml MÓP", "active": True, "cat": "GX"},            # bản móp của mã trong luật: cùng tên
         "BOT": {"name": "Bột Dưỡng Trắng Da NMN Lunara 8g (150H/TH) (D)", "active": True, "cat": "SERUM"},
         "BOTY": {"name": "Bột Trắng Da Sorel", "active": True, "cat": "SERUM"}}
    last = {c: "2026-12-20" for c in P} | {"OLD1": "2025-12-29", "OLD2": "2026-05-27", "OLD3": "2026-01-01"}
    rb = [{"key": c, "code": c, "name": "", "brand": ""} for c in ("OLD1", "OLD2", "OLD3", "SOLD")]
    rb.append({"key": "ten:bot trang da", "code": "", "name": "Bột trắng Da", "brand": "LUNARA"})
    got = {(x["old"], x["new"], x["how"]) for x in gr.detect_aliases(rb, P, last, date(2026, 12, 26))}
    assert got == {("OLD1", "NEW1", "ma_cu"), ("OLD2", "NEW2", "ma_cu"), ("SOLD", "MOP", "cung_ten"), ("ten:bot trang da", "BOT", "ten")}
    # hai mã mới giống ngang nhau (khác nhau đúng một từ) → không tự ghép
    P["NEW1B"] = dict(P["NEW1"], name="Serum Exosome HAB5 Plus Lunara Cica 100ml")
    P["NEW1C"] = dict(P["NEW1"], name="Serum Exosome HAB5 Plus Lunara Mini 100ml")
    del P["NEW1"]
    assert not [x for x in gr.detect_aliases(rb, P, last | {"NEW1B": "2026-12-20", "NEW1C": "2026-12-20"}, date(2026, 12, 26)) if x["old"] == "OLD1"]


def test_goi_y_cap_ma_khi_ten_khac_chu():
    """Mã trong luật lâu không bán ↔ mã đang bán cùng nhóm hàng, tên gần giống nhưng khác chữ ("Curcumin" ↔ "Turmeric"): chỉ gợi ý (quản
    lý bấm "Dùng cặp này"), không tự áp; bỏ cặp đã áp / đã bỏ, khác nhóm hàng, tên xa; mã còn bán thì không gợi ý. Tên đều là giả."""
    from datetime import date
    P = {"OLDN": {"name": "Viên Nghệ Lunara Curcumin 365 Premium Mẫu Mới (Loại 1 tép)", "active": True, "cat": "TPCN"},
         "NEWN": {"name": "Viên Nghệ Lunara Turmeric 365 Premium Mẫu Mới (32T/Hộp)(VAT)", "active": True, "cat": "TPCN"},
         "SAME": {"name": "Viên Nghệ Lunara Curcumin 365 Premium (40H/T)", "active": True, "cat": "TPCN"},
         "KHAC": {"name": "Kem Lunara 50ml", "active": True, "cat": "TPCN"},
         "XCAT": {"name": "Viên Nghệ Lunara Turmeric 365 Premium", "active": True, "cat": "SERUM"}}
    last = {c: "2026-12-20" for c in P} | {"OLDN": "2026-09-01"}
    rb = [{"key": "OLDN", "code": "OLDN", "name": "", "brand": ""}]
    S = gr.suggest_aliases(rb, P, last, {"NEWN": 4863}, date(2026, 12, 26), skip={("OLDN", "SAME")})
    assert [(x["old"], x["new"], x["sold"]) for x in S] == [("OLDN", "NEWN", 4863)] and 0.6 <= S[0]["score"] < 0.95
    assert gr.suggest_aliases(rb, P, last | {"OLDN": "2026-12-20"}, {}, date(2026, 12, 26)) == []       # còn bán: không phải mã cũ
    assert {(p["old"], p["new"]) for p in gr.detect_aliases(rb, P, last, date(2026, 12, 26))} == {("OLDN", "SAME")}   # tự ghép chỉ cùng tên


def test_ma_tuong_duong_tren_du_lieu_va_quan_ly_sua_cap(sheet):
    """Cặp tự dò từ luật + KiotViet; quản lý bỏ cặp sai / dùng lại / thêm cặp tay (meta gift_alias, sao lưu cùng cài đặt)."""
    with db.cursor() as con:
        for i, (c, n, act) in enumerate((("SROLD", "Serum HA B5 Plus Exosome Hãng X (30/Thùng)", 0),
                                         ("SRNEW", "Serum Exosome HAB5 Plus Hãng X Mẫu Mới 100ml (40H/TH) (D)", 1),
                                         ("KEMA", "Kem Hãng X 50ml", 1), ("KEMB", "Kem Hãng X Body 200g", 1)), 1):
            con.execute("INSERT INTO products(id,code,name,is_active,category_name) VALUES(?,?,?,?,'SERUM')", (i, c, n, act))
        con.execute("INSERT INTO invoices(id,code,purchase_date,status) VALUES(1,'HD1','2026-12-10 09:00:00',1)")
        for k, c in enumerate(("SRNEW", "KEMA", "KEMB")):
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_code,product_name,quantity,price,sub_total) VALUES(1,?,?,?,1,10,10)",
                        (k, c, c))
    sheet.tabs = {DQ: dq(("HÃNG X", "SROLD", "Serum HA B5", "BONG", "Bông Tắm", "Mua 5 tặng 1", "ĐANG DIỄN RA", ""),
                         ("", "KEMA", "Kem X", "", "", "Mua 5 tặng 1", "", ""))}
    gr.sync_rules("KT")
    A = gr.aliases()
    assert [(p["old"], p["new"], p["how"], p["auto"], p["rules"]) for p in A["pairs"]] == [("SROLD", "SRNEW", "ma_cu", True, 1)]
    act = gr.with_aliases(gr.load("2026-12-10"), A["pairs"])["active"]
    assert sorted((r["buy_code"], r.get("alias_of")) for r in act) == [("KEMA", None), ("SRNEW", "SROLD"), ("SROLD", None)]
    gr.set_alias("SROLD", "SRNEW", "reject", by="KT")
    assert gr.aliases()["pairs"] == [] and [(x["old"], x["new"]) for x in gr.aliases()["rejected"]] == [("SROLD", "SRNEW")]
    assert json.loads(db.get_meta("gift_alias")) == {"add": [], "reject": [["SROLD", "SRNEW"]]} and "gift_alias" in backup.SETTING_KEYS
    gr.set_alias("srold", " srnew ", "restore")
    assert [p["new"] for p in gr.aliases()["pairs"]] == ["SRNEW"]
    gr.set_alias("KEMA", "kemb", "add", by="KT")                          # cặp tay
    assert {(p["old"], p["new"], p["how"]) for p in gr.aliases()["pairs"]} == {("SROLD", "SRNEW", "ma_cu"), ("KEMA", "KEMB", "tay")}
    for bad in (("KEMA", "KEMA", "add"), ("", "KEMB", "add"), ("KEMA", "KHONGCO", "add"), ("KEMA", "KEMB", "xoa"),
                ("KEMB", "SRNEW", "add")):                                     # không mã nào ở cột mã hàng mua của file luật
        with pytest.raises(HTTPException):
            gr.set_alias(*bad)


def test_tu_doc_khong_ap_khi_sheet_doi_nhieu(sheet):
    sheet.tabs = {HANG: rules(*BASE), DQ: dq_tab()}
    gr.sync_rules("KT")
    sheet.tabs = {HANG: rules(*BASE[:6]), DQ: dq_tab()}                   # 4/12 dòng biến mất (> 30 %)
    st = gr.sync_rules(manual=False)
    assert "Sheet thay đổi nhiều / thiếu tab — bấm Đọc lại" in st["error"] and "4/12" in st["error"]
    assert (st["by"], st["pending"]["closed"]) == ("tự động", 4)
    assert db.one("SELECT COUNT(*) n FROM gift_rules WHERE valid_to IS NULL")["n"] == 12
    assert gr.status()["error"] == st["error"]
    st = gr.sync_rules("KT")                                               # bấm Đọc lại: áp
    assert (st["closed"], st["error"]) == (4, "") and "pending" not in st
    sheet.tabs = {HANG: rules(*BASE[:5]), DQ: dq_tab()}                    # 1/8 → tự đọc áp bình thường
    assert gr.sync_rules(manual=False)["closed"] == 1


def test_thieu_tab_hoac_tab_trong(sheet):
    sheet.tabs = {HANG: rules(*BASE), DQ: dq_tab()}
    gr.sync_rules("KT")
    sheet.tabs = {HANG: rules(*BASE)}                                      # mất tab độc quyền
    st = gr.sync_rules(manual=False)
    assert "thiếu tab" in st["error"] and DQ in st["error"]
    st = gr.sync_rules("KT")                                               # bấm tay: tab hãng vẫn đọc, luật độc quyền giữ nguyên
    assert "giữ luật cũ" in st["error"] and st["closed"] == 0
    assert db.one("SELECT COUNT(*) n FROM gift_rules WHERE src='dq' AND valid_to IS NULL")["n"] == 2
    sheet.tabs = {HANG: rules(*BASE), DQ: [["Ghi chú"], ["không có tiêu đề"]]}
    assert "không có dòng tiêu đề" in gr.sync_rules("KT")["error"]
    sheet.tabs = {HANG: rules(*BASE), DQ: [DQ_HEAD]}                       # còn tiêu đề, hết dòng
    assert "trống" in gr.sync_rules(manual=False)["error"]
    st = gr.sync_rules("KT")
    assert (st["closed"], st["error"]) == (2, "")
    sheet.tabs = {"Khác": [["x"]]}
    with pytest.raises(gsheet.ConfigError, match="Các tab trong file: Khác"):
        gr.sync_rules("KT")
    assert "Khác" in gr.status()["error"]


def test_tab_dat_trong_cai_dat(sheet):
    sheet.tabs = {"Luật hãng T1": rules(*BASE[:2]), "HÀNG ĐỘC QUYỀN": dq_tab()}
    with pytest.raises(gsheet.ConfigError):
        gr.sync_rules("KT")                                                # không dò ra tab nào
    gr.save_cfg({"tabs": {"hang": "luật hãng t1", "dq": "HÀNG ĐỘC QUYỀN"}})
    st = gr.sync_rules("KT")
    assert (st["added"], st["tabs"]) == (4, {"hang": "Luật hãng T1", "dq": "HÀNG ĐỘC QUYỀN"})


def test_loi_doc_file_ghi_vao_trang_thai(sheet, monkeypatch):
    assert gr.status() == {"configured": True, "rows": 0, "review": 0}

    def no_access(sid):
        raise gsheet.ConfigError("Chưa chia sẻ file Google Sheet cho crm@test (quyền Xem là đủ).")
    monkeypatch.setattr(gsheet, "tab_titles", no_access)
    with pytest.raises(gsheet.ConfigError, match="quyền Xem"):
        gr.sync_rules("KT")
    st = gr.status()
    assert "quyền Xem" in st["error"] and (st["by"], st["rows"]) == ("KT", 0)

    def boom(sid):
        raise RuntimeError("mất mạng")
    monkeypatch.setattr(gsheet, "tab_titles", boom)
    with pytest.raises(gsheet.ConfigError, match="mất mạng"):
        gr.sync_rules("KT")
    gr.set_sheet("")
    with pytest.raises(gsheet.ConfigError, match="Chưa dán link"):
        gr.sync_rules("KT")
    assert gr.status() == {"configured": False, "rows": 0, "review": 0}


def test_tu_doc_theo_chu_ky_va_gio(sheet, clock, monkeypatch):
    sheet.tabs = {HANG: rules(*BASE)}
    monkeypatch.setattr(gr, "_spawn", lambda fn: fn())
    gr.autosync()                                                          # chưa đọc lần nào → đọc
    assert sheet.reads == 1 and gr.status()["by"] == "tự động"
    clock.set(datetime(2026, 12, 11, 9, 30))
    gr.autosync()                                                          # mới 30 phút (< 60) → chưa đọc
    assert sheet.reads == 1
    clock.set(datetime(2026, 12, 11, 10, 1))
    gr.autosync()
    assert sheet.reads == 2
    clock.set(datetime(2026, 12, 11, 23, 0))
    gr.autosync()                                                          # ngoài 7h–21h
    assert sheet.reads == 2
    clock.set(datetime(2026, 12, 12, 6, 59))
    gr.autosync()
    assert sheet.reads == 2

    def boom(sid):
        raise RuntimeError("lỗi lạ")
    monkeypatch.setattr(gsheet, "tab_titles", boom)
    clock.set(datetime(2026, 12, 12, 7, 0))
    gr.autosync()                                                          # lỗi không văng ra, ghi vào trạng thái
    assert "lỗi lạ" in gr.status()["error"]
    monkeypatch.setattr(gsheet, "tab_titles", sheet.titles)
    gr.save_cfg({"auto_min": 15})
    clock.set(datetime(2026, 12, 12, 7, 16))
    gr.autosync()
    assert sheet.reads == 3 and gr.status()["error"] == ""
    gr.set_sheet("")
    clock.set(datetime(2026, 12, 13, 9, 0))
    gr.autosync()                                                          # bỏ link → không đọc
    assert sheet.reads == 3


def test_tu_doc_chay_nen_mot_luong(sheet):
    sheet.tabs = {HANG: rules(*BASE)}
    gr.autosync()
    for t in [t for t in threading.enumerate() if t.name == "gift-rules-sync"]:
        t.join(10)
    assert sheet.reads == 1 and gr.status()["rows"] == 10 and not gr._auto_lock.locked()


# ---------------------------------------------------------------------------
# Sửa tay của kế toán
# ---------------------------------------------------------------------------
def test_sua_dong_chi_ap_khi_chu_tren_sheet_con_nguyen(sheet):
    lumos = ("SPL1", "QL1", "Mua 3 tặng 1\nMua 4 tặng 1\nTÙY LÔ")
    sheet.tabs = {HANG: rules(lumos, *BASE[:3])}
    gr.sync_rules("KT")
    r = active()["hang|SPL1|QL1"]
    assert (r["state"], r["fixed"], gr.status()["review"]) == ("manual", False, 1)
    gr.set_fix("row:hang|SPL1|QL1", {"n": "4", "m": 1}, by="KT", note="lô tháng 12")
    assert gr.fixes()["row:hang|SPL1|QL1"] == {"n": 4, "m": 1, "text": "Mua 3 tặng 1\nMua 4 tặng 1\nTÙY LÔ"}
    assert db.one("SELECT note, updated_by FROM gift_fixes") == {"note": "lô tháng 12", "updated_by": "KT"}
    r = active()["hang|SPL1|QL1"]
    assert (r["n"], r["m"], r["state"], r["fixed"], r["warn"]) == (4, 1, "on", True, [])
    assert gr.status()["review"] == 0
    gr.set_fix("row:hang|SPA1|QUA1", {"off": True})                        # tắt dòng
    assert active()["hang|SPA1|QUA1"]["state"] == "off"
    # Thu mua sửa chữ chương trình → sửa tay cũ không áp, báo xem lại
    sheet.tabs = {HANG: rules(("SPL1", "QL1", "Mua 3 tặng 1\nMua 5 tặng 1"), *BASE[:3])}
    gr.sync_rules("KT")
    r = active()["hang|SPL1|QL1"]
    assert (r["state"], r["n"], r["fixed"]) == ("manual", None, False) and "sua_tay_cu" in r["warn"]
    assert gr.status()["review"] == 1
    gr.set_fix("row:hang|SPL1|QL1", None)
    gr.set_fix("row:hang|SPA1|QUA1", {"off": False, "n": ""})              # không còn gì để sửa → bỏ
    assert gr.fixes() == {}


def test_sua_ma_qua_ma_mua_va_kiem_du_lieu(sheet):
    sheet.tabs = {DQ: dq(("HÃNG D", "SPD1", "Kem D1", "QD1", "Mút D", "Mua 6 tặng 1", "ĐANG DIỄN RA", ""),
                         ("", "", "Bột D3", "", "", "Mua 6 tặng 1", "", ""),
                         ("", "SPD4", "Kem D4", "", "Quà mới thêm", "Mua 2 tặng 1", "", ""))}
    gr.sync_rules("KT")
    gr.set_fix("row:dq|ten:bot d3|QD1", {"buy_code": " spd3 "})
    gr.set_fix("row:dq|SPD4|ten:qua moi them", {"gift_code": "qd9"})
    R = active()
    assert R["dq|ten:bot d3|QD1"]["buy_code"] == "SPD3" and "thieu_ma_mua" not in R["dq|ten:bot d3|QD1"]["warn"]
    q = R["dq|SPD4|ten:qua moi them"]
    assert (q["gift_code"], q["set"]) == ("QD9", "QD9") and "thieu_ma_qua" not in q["warn"]
    with pytest.raises(HTTPException) as e:
        gr.set_fix("row:dq|KHONG|CO", {"n": 2})
    assert e.value.status_code == 404
    for bad in ({"n": 0}, {"m": "abc"}, {"gift_code": "Không có"}):
        with pytest.raises(HTTPException) as e:
            gr.set_fix("row:dq|SPD1|QD1", bad)
        assert e.value.status_code == 400
    for bad_key in ("cot:x", "row:", ""):
        with pytest.raises(HTTPException):
            gr.set_fix(bad_key, {"n": 1})


def test_nhom_qua_bo_qua_va_xac_nhan_cach_tang(sheet):
    sheet.tabs = {DQ: dq(("HÃNG N", "SPN1", "Tinh N1", "QN1", "Túi N", "Mua 2 tặng 1", "ĐANG DIỄN RA", ""),
                         ("", "", "", "QN2", "Cốc N", "Mua 1 tặng 1", "", ""),
                         ("", "", "", "QN3", "Hộp N", "Mua 2 tặng 1", "", ""),
                         ("", "SPN2", "Thạch N2", "QN3", "Hộp N", "Mua 3 tặng 1", "", ""),
                         ("HÃNG S", "SPS1", "Serum S1", "QS1", "Quà S1", "Mua 1 tặng 1", "ĐANG DIỄN RA", ""))}
    gr.sync_rules("KT")
    bn, bs = gr.blocks(gr.load()["active"])
    # tab độc quyền chưa sửa nhóm quà: mỗi quà một chương trình riêng (nhóm A, B, C — tặng chồng), CRM tự hiểu, không cần xác nhận
    assert (bn["block"], bn["title"], bn["multi"], bn["ok"], bn["needs_confirm"], bn["auto"], bn["confirmed"], bn["rows"]) == (
        "dq:hang n", "HÃNG N", True, True, False, True, False, 4)
    assert [(y["code"], y["n"]) for y in bn["buys"]] == [("SPN1", None), ("SPN2", 3)]
    assert [(z["code"], z["grp"], z["set"], z["active"]) for z in bn["gifts"]] == [("QN1", "A", "QN1", True), ("QN2", "B", "QN2", True),
                                                                                    ("QN3", "C", "QN3", True)]
    assert (bs["multi"], bs["ok"], bs["needs_confirm"], bs["gifts"][0]["m"]) == (False, True, False, 1)
    assert all(r["ok"] for r in gr.load()["active"] if r["block"] == "dq:hang n")
    # cốc tặng thêm (nhóm B), túi + hộp là một bộ (nhóm C khai báo theo tên bộ, không phân biệt hoa thường)
    gr.set_fix("block:dq:hang n", {"grp": {"QN2": "b", "BỘ 1": "C"}, "set": {"QN1": "Bộ 1", "qn3": "bộ 1"}, "ok": 1}, by="KT")
    R = active()
    assert (R["dq|SPN1|QN2"]["grp"], R["dq|SPN1|QN2"]["set"]) == ("B", "QN2")
    assert {(R[k]["set"], R[k]["grp"]) for k in ("dq|SPN1|QN1", "dq|SPN1|QN3", "dq|SPN2|QN3")} == {("Bộ 1", "C")}
    assert all(r["ok"] and "nhieu_qua" not in r["warn"] for r in R.values())
    bn = gr.blocks(gr.load()["active"])[0]
    assert (bn["ok"], bn["confirmed"], bn["needs_confirm"]) == (True, True, False)
    with pytest.raises(HTTPException):
        gr.set_fix("block:dq:hang n", {"grp": {"QN1": "1"}})
    with pytest.raises(HTTPException) as e:
        gr.set_fix("block:dq:khong co", {"ok": 1})
    assert e.value.status_code == 404
    gr.set_fix("block:dq:hang n", None)                 # bỏ sửa tay → lại theo cách CRM tự hiểu
    assert [(r["gift_code"], r["grp"], r["ok"]) for r in gr.load()["active"] if r["block"] == "dq:hang n"] == [
        ("QN1", "A", True), ("QN2", "B", True), ("QN3", "C", True), ("QN3", "C", True)]


def test_chu_chuong_trinh_a_cong_b_la_bo_qua_xuong_dong_la_chon_1(sheet):
    """Tab các hãng, một chữ chương trình cho nhiều quà: "A + B" = tặng kèm (một bộ / hai nhóm), xuống dòng, "/" = chọn 1."""
    sheet.tabs = {HANG: hang(
        ("1", "SPR1", "Gội Xả R Tím 1000ml MẪU MỚI", "Mua 1 Tặng 1 Ủ Tóc 120ml+ Hộp Quà Trong\nMua 1 Tặng 1 sữa tắm", "QUT", "Ủ Tóc R 120ml (Tặng GX 1000ml)"),
        ("", "", "", "", "QST", "Sữa Tắm R Body Wash 250ml ( Hàng tặng )"),
        ("", "", "", "", "QHQ", "Hộp Quà Trong R ( 1 Hộp Quà + 1 Thiếp)"),
        ("2", "SPR2", "Gội Xả R Tím 500ml", "Mua Tặng 1 Test 50ml /Gội 300ml + Hộp Quà", "QTE", "Test Gội Xả R Tím 50ml MẪU MỚI"),
        ("", "", "", "", "QG3", "Gội R Tím Túi 300ml ( Hàng Tặng G)"),
        ("", "", "", "", "QHT", "Hộp Trái Tim R ( Hàng Tặng Gội Xả)"),
        ("3", "SPR3", "Gội Xả W 400ml", "Mua 1 tặng 1 tets", "QT1", "Test W Gừng Dạng Tuýp"),
        ("", "", "", "", "QT2", "Test Gội Xả Gói Gừng Mẫu Mới(15ml)"),
        ("4", "SPR4", "Sữa Tắm R 500ml", "Mua 1 tặng 1 khăn / 1 gương", "QK1", "Bông Tắm R"),
        ("", "", "", "", "QK2", "Kem Tay R"),
        ("5", "SPR5", "Sữa Tắm X", "Tặng 1 bông tắm + 1 kem tay", "QK1", "Bông Tắm R"),
        ("", "", "", "", "QK3", "Lược X"))}
    gr.sync_rules("KT")
    R = {(r["buy_code"], r["gift_code"]): r for r in gr.load()["active"]}
    G = lambda b: {g: (R[(b, g)]["grp"], R[(b, g)]["set"], R[(b, g)]["ok"]) for (bb, g) in R if bb == b}   # noqa: E731
    # (Ủ Tóc + Hộp Quà) hoặc Sữa tắm: cùng nhóm, Ủ Tóc và Hộp là một bộ
    assert G("SPR1") == {"QUT": ("A", "Bộ Ủ Tóc R 120ml + Hộp Quà Trong R", True), "QHQ": ("A", "Bộ Ủ Tóc R 120ml + Hộp Quà Trong R", True),
                         "QST": ("A", "QST", True)}
    # (Test hoặc Gội 300ml) + Hộp: Test / Gội chung nhóm A (chọn 1), Hộp nhóm B (tặng thêm)
    assert G("SPR2") == {"QTE": ("A", "QTE", True), "QG3": ("A", "QG3", True), "QHT": ("B", "QHT", True)}
    # một vế cho 2 mã quà (2 mã test): chọn 1 trong 2
    assert G("SPR3") == {"QT1": ("A", "QT1", True), "QT2": ("A", "QT2", True)}
    # chữ không ghép được với tên quà → chọn 1 nhưng cần quản lý xác nhận; "+" mà một quà không khớp tên → cũng cần xác nhận
    assert G("SPR4") == {"QK1": ("A", "QK1", False), "QK2": ("A", "QK2", False)}
    assert {k: v[2] for k, v in G("SPR5").items()} == {"QK1": False, "QK3": False}
    b = {x["block"]: x for x in gr.blocks(gr.load()["active"])}
    assert (b["hang:SPR1"]["auto"], b["hang:SPR1"]["needs_confirm"], b["hang:SPR4"]["needs_confirm"]) == (True, False, True)


# ---------------------------------------------------------------------------
# Cài đặt
# ---------------------------------------------------------------------------
def test_cai_dat_mac_dinh_va_kep_gia_tri(client):
    assert gr.cfg() == gr.DEF_CFG and gr.cfg() is not gr.DEF_CFG
    assert set(gr.DEF_CFG) == {"statuses", "auto_min", "tabs", "ignore", "vp", "sep", "nick"}  # chỉ theo dõi: không có mức phạt / hạn sửa
    db.set_meta("gift_cfg", json.dumps({"fine": -5, "fix_days": 99, "auto_min": 2, "statuses": [9, "3", 2], "ignore": "sp1x\nHỘP",
                                        "tabs": {"dq": " Tab DQ "}}))
    c = gr.cfg()
    assert (c["auto_min"], c["statuses"], c["ignore"], c["tabs"]) == (15, [2, 3], ["SP1X"], {"hang": "", "dq": "Tab DQ"})
    assert "fine" not in c and "fix_days" not in c                                   # khoá của bản cũ bỏ qua
    db.set_meta("gift_cfg", json.dumps({"auto_min": 99999}))
    assert gr.cfg()["auto_min"] == 1440
    db.set_meta("gift_cfg", "không phải JSON")
    assert gr.cfg() == gr.DEF_CFG


def test_luu_cai_dat(client):
    c = gr.save_cfg({"auto_min": "30", "statuses": [1, 3, 5], "ignore": "sp0d1\n SP0D2 ,sp0d1", "tabs": {"hang": "Luật hãng"},
                     "fine": "150.000", "fix_days": "3"})                              # khoá lạ (giao diện cũ gửi lên) bỏ qua
    assert (c["statuses"], c["ignore"], c["tabs"], c["auto_min"]) == ([1, 3, 5], ["SP0D1", "SP0D2"], {"hang": "Luật hãng", "dq": ""}, 30)
    assert "fine" not in json.loads(db.get_meta("gift_cfg"))
    assert gr.save_cfg({"auto_min": "", "ignore": ["sp0d3", 8930000000017]})["ignore"] == ["SP0D3", "8930000000017"]
    assert gr.cfg()["auto_min"] == 30                                    # ô trống: giữ như cũ
    assert gr.save_cfg({"auto_min": "1.440"})["auto_min"] == 1440
    for bad in ({"auto_min": "abc"}, {"auto_min": -1}, {"auto_min": 5}, {"auto_min": 2000}, {"statuses": [4]},
                {"statuses": []}, {"statuses": "1,x"}):
        with pytest.raises(HTTPException) as e:
            gr.save_cfg(bad)
        assert e.value.status_code == 400
    assert gr.cfg()["auto_min"] == 1440 and gr.cfg()["statuses"] == [1, 3, 5]


def test_dan_link_file_luat(client):
    assert gr.set_sheet(f"https://docs.google.com/spreadsheets/d/{FAKE_ID}/edit?gid=0#gid=0") == FAKE_ID
    assert gr.sheet_id() == FAKE_ID == db.get_meta("gift_sheet_id")
    assert gr.set_sheet(f"  {FAKE_ID}  ") == FAKE_ID
    with pytest.raises(HTTPException):
        gr.set_sheet("không phải link")
    assert gr.sheet_id() == FAKE_ID
    assert gr.set_sheet("") == "" and gr.sheet_id() == ""


# ---------------------------------------------------------------------------
# Hàm đọc Google Sheet (gsheet.tab_titles / read_ranges) — giả lập HTTP, không ra mạng
# ---------------------------------------------------------------------------
def test_doc_ten_tab_va_nhieu_vung_gia_tri_tho(monkeypatch):
    seen = []

    def handler(req):
        seen.append(req)
        if req.url.path.endswith(":batchGet"):
            return httpx.Response(200, json={"valueRanges": [{"range": "'A'!A1:Z1000", "values": [["Mã", 8930000000055]]},
                                                             {"range": "'B'!A1:Z9"}]})
        return httpx.Response(200, json={"sheets": [{"properties": {"title": "A"}}, {"properties": {"title": "B"}}]})

    def client_with(fn):
        return lambda tok: httpx.Client(transport=httpx.MockTransport(fn), headers={"Authorization": f"Bearer {tok}"})

    monkeypatch.setattr(gsheet, "config_account", lambda: {"client_email": "crm@test.iam.gserviceaccount.com", "private_key": "x"})
    monkeypatch.setattr(gsheet, "_token", lambda info: "tok")
    monkeypatch.setattr(gsheet, "_client", client_with(handler))
    assert gsheet.tab_titles("SHEET") == ["A", "B"]
    assert seen[0].url.params["fields"] == "sheets.properties.title"
    assert gsheet.read_ranges("SHEET", ["'A'!A1:Z1000", "'B'!A1:Z9"]) == {"'A'!A1:Z1000": [["Mã", 8930000000055]], "'B'!A1:Z9": []}
    q = seen[-1].url.params
    assert seen[-1].method == "GET" and q.get_list("ranges") == ["'A'!A1:Z1000", "'B'!A1:Z9"]
    assert q["valueRenderOption"] == "UNFORMATTED_VALUE" and seen[-1].headers["Authorization"] == "Bearer tok"
    assert gsheet.read_ranges("SHEET", []) == {} and len(seen) == 2
    monkeypatch.setattr(gsheet, "_client", client_with(lambda r: httpx.Response(403, text="denied")))
    with pytest.raises(gsheet.ConfigError, match="crm@test.iam.gserviceaccount.com.*quyền Xem"):
        gsheet.read_ranges("SHEET", ["'A'!A1:B2"])
    monkeypatch.setattr(gsheet, "_client", client_with(lambda r: httpx.Response(404, text="missing")))
    with pytest.raises(gsheet.ConfigError, match="Không tìm thấy"):
        gsheet.tab_titles("SHEET")
    monkeypatch.setattr(gsheet, "_client", client_with(lambda r: httpx.Response(400, text="Unable to parse range")))
    with pytest.raises(gsheet.ConfigError, match="kiểm tra tên tab"):
        gsheet.read_ranges("SHEET", ["'X'!A1:B2"])
