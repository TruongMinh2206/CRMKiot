"""Chấm công nợ (app/debt_score.py, tab "Chấm công nợ" của trang Công nợ). Dữ liệu giả, ngày cố định.
- Bậc %: 1–5 ngày 5%, 6–15 ngày 8%, 16–30 ngày 15% (biên 5/6/15/16/30/31), làm tròn nửa lên từng dòng; từ 31 ngày mục 6.2 cố định theo
  nợ thực tế (cả dưới 1 triệu); mục 6.1 kế toán áp tay theo số tiền quá hạn.
- Ân hạn 7 ngày: tiền ngày mốc + 7 được trừ, mốc + 8 không; phiếu trả hàng đã huỷ không trừ; hoá đơn 0đ không làm mới hạn.
- Khách thiếu hạn → 0 ngày / hạn mức 0 + danh sách kiểm; khách sếp gắn nhãn; (Chưa gán) chưa tính; sale tại mốc theo lịch sử đổi sale.
- Miễn / sửa tay có lý do, giữ số gốc; tính lại nháp giữ phần sửa tay; chốt / mở lại (409 khi đã chốt, mở lại cần lý do).
- Phạm vi xem (sale chỉ thấy phần mình, trưởng nhóm thấy team), Excel theo phạm vi; vòng nền (bản thử không chạy, đợt lỡ làm bù, chuông).
- Nhập hạn nợ (file công ty: N3 / NT / 50TR / 1T2 / số nghìn đồng), xem trước rồi mới lưu, không đổi hạn nợ của trang Công nợ; sửa lỗi nhập cũ.
- Nợ tại mốc khớp "Còn nợ cuối tháng" của trang Công nợ; khoá cài đặt / bảng mới có sao lưu."""
import base64
import json
import time
from datetime import date, datetime
from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook

from app import ai_view, backup, config, db, debt_score as ds, live, reports
from conftest import add_user, login

R1 = "2027-01-1"            # Lần 1 tháng 01/2027: mốc 15/01/2027, ân hạn tới hết 22/01/2027


@pytest.fixture()
def day(clock):
    """Hôm nay theo giờ Việt Nam (work.now) — mặc định 23/01/2027 9h, sáng hôm sau ngày hết ân hạn Lần 1 tháng 01/2027."""
    def set_day(d, h=9):
        clock.set(datetime(d.year, d.month, d.day, h, 0))
    set_day(date(2027, 1, 23))
    return set_day


def _cust(con, cid, sale="Sale A", debt=0, boss=0):
    con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,debt,is_boss) VALUES(?,?,?,1,?,?,?)",
                (cid, f"KH{cid}", f"Khách {cid}", sale, debt, boss))


def _inv(con, iid, cid, d, total, status=1, note=""):
    con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status,description) VALUES(?,?,?,?,?,?,?)",
                (iid, f"HD{iid}", d, cid, total, status, note))


def _pay(con, pid, cid, d, amount):
    con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(?,?,?,?,?,0)", (pid, f"TT{pid}", d, amount, cid))


def _term(con, cid, days=None, limit=None):
    con.execute("INSERT INTO debt_terms(customer_id,pen_days,limit_amount) VALUES(?,?,?)", (cid, days, limit))


def _seed():
    """Team 1: Sale A, Sale B; team Kế toán: KT X (không thuộc diện chấm). Nợ hiện tại = nợ tại mốc 15/01 − tiền về sau mốc.
    Tên đăng nhập riêng (sc.…): bộ đếm đăng nhập sai (main._fails) dùng chung cả phiên kiểm thử — bài khác cố tình khoá sale.a / sale.b."""
    add_user("kt.chamno", role="accountant", dept="KT", display_name="Kế toán Chấm")
    add_user("sc.sale.a", role="sale", dept="SALE", sale_name="Sale A", display_name="Sale A")
    add_user("sc.sale.b", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("sc.lead.a", role="lead", dept="SALE", sale_name="Sale A2", display_name="Lead A2")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Sale A','Team 1',1),('Sale B','Team 1',2),('Sale A2','Team 1',0),('KT X','Kế toán',3)")
        # 1: nợ tại mốc 20tr, hạn 7 ngày, hạn mức 10tr; HĐ gần nhất 01/01 → hạn trả 08/01 → quá 7 ngày (8%).
        #    Ân hạn: 5tr ngày 22/01 23:00 (mốc + 7) được trừ, 3tr ngày 23/01 08:00 (mốc + 8) không → nợ thực tế 15tr, quá hạn 5tr
        _cust(con, 1, debt=12_000_000)
        _inv(con, 1, 1, "2026-12-20 10:00:00", 8_000_000)
        _inv(con, 2, 1, "2027-01-01 10:00:00", 12_000_000)
        _pay(con, 1, 1, "2027-01-22 23:00:00", 5_000_000)
        _pay(con, 2, 1, "2027-01-23 08:00:00", 3_000_000)
        _term(con, 1, 7, 10_000_000)
        # 2: HĐ 0đ ngày 10/01 không làm mới hạn: HĐ có tiền gần nhất 01/12 + 15 ngày = 16/12 → quá 30 ngày (15%); hạn mức 2tr
        _cust(con, 2, debt=10_000_000)
        _inv(con, 3, 2, "2026-12-01 09:00:00", 10_000_000, note="Giao cod qua ship")
        _inv(con, 4, 2, "2027-01-10 09:00:00", 0)
        _term(con, 2, 15, 2_000_000)
        # 3: chưa đăng ký hạn → 0 ngày, hạn mức 0: HĐ 10/01 → quá 5 ngày (5%) trên cả 3tr
        _cust(con, 3, debt=3_000_000)
        _inv(con, 5, 3, "2027-01-10 15:00:00", 3_000_000)
        # 4: khách sếp, hạn 30 ngày, hạn mức 50tr, nợ 60tr, HĐ 01/11 → quá 45 ngày → mục 6.2 theo nợ thực tế (> 10tr: 1.000.000)
        _cust(con, 4, debt=60_000_000, boss=1)
        _inv(con, 6, 4, "2026-11-01 10:00:00", 60_000_000)
        _term(con, 4, 30, 50_000_000)
        # 5: chưa gán sale → chưa tính (danh sách kiểm)
        _cust(con, 5, sale=None, debt=5_000_000)
        _inv(con, 7, 5, "2027-01-01 10:00:00", 5_000_000)
        # 6: sale thuộc team Kế toán → không thuộc diện chấm
        _cust(con, 6, sale="KT X", debt=5_000_000)
        _inv(con, 8, 6, "2026-10-01 10:00:00", 5_000_000)
        # 7 (Sale B): vượt hạn mức nhưng chưa quá hạn · 8 (Sale B): quá hạn nhưng còn trong hạn mức
        _cust(con, 7, sale="Sale B", debt=2_000_000)
        _inv(con, 9, 7, "2027-01-05 10:00:00", 2_000_000)
        _term(con, 7, 30, 1_000_000)
        _cust(con, 8, sale="Sale B", debt=1_000_000)
        _inv(con, 10, 8, "2027-01-01 10:00:00", 1_000_000)
        _term(con, 8, 3, 5_000_000)
        # 9: trả hàng 4tr trong ân hạn → hết nợ · 10: phiếu trả hàng đã huỷ trong ân hạn → không trừ
        _cust(con, 9, debt=0)
        _inv(con, 11, 9, "2027-01-02 10:00:00", 4_000_000)
        con.execute("INSERT INTO returns(id,code,return_date,customer_id,total,status,status_value) VALUES(1,'TH1','2027-01-18 10:00:00',9,4000000,1,'Đã trả')")
        _term(con, 9, 7, 0)
        _cust(con, 10, debt=6_000_000)
        _inv(con, 12, 10, "2027-01-02 10:00:00", 6_000_000)
        con.execute("INSERT INTO returns(id,code,return_date,customer_id,total,status,status_value) VALUES(2,'TH2','2027-01-18 10:00:00',10,1000000,2,'Đã hủy')")
        _term(con, 10, 30, 100_000_000)
        # 11: hôm nay của Sale B, nhưng đổi sale sau mốc (20/01) → tại mốc là của Sale A
        _cust(con, 11, sale="Sale B", debt=1_500_000)
        _inv(con, 13, 11, "2026-12-01 10:00:00", 1_500_000)
        _term(con, 11, 15, 1_000_000)
        con.execute("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,by,src) VALUES(11,'Sale A','Sale B','2027-01-20 10:00:00','KT','crm')")
        # 12: hết nợ trước mốc (không vào đợt)
        _cust(con, 12, debt=0)


def _get(c, rid=R1, **kw):
    q = "&".join(f"{k}={v}" for k, v in kw.items())
    return c.get(f"/api/debts/score?rid={rid}&{q}&_={time.time_ns()}").json()           # _= bỏ qua bộ nhớ đệm báo cáo _RC


def _rows(d):
    return {r["customer_id"]: r for r in d["rows"]}


# ---------------------------------------------------------------------------
# Quy tắc tính
# ---------------------------------------------------------------------------
def test_bac_phan_tram_va_bien_ngay():
    c = ds.clean_cfg({})                                   # quy tắc mặc định (không cần DB)
    over = 30_000_000
    for late, tier, fine in ((1, "p5", 50_000), (5, "p5", 250_000), (6, "p8", 480_000), (15, "p8", 1_200_000), (16, "p15", 2_400_000),
                             (30, "p15", 4_500_000)):
        t, pct, f, _ = ds.fine_rule(late, over, 40_000_000, c)
        assert (t, f) == (tier, fine), late
    t, pct, f, txt = ds.fine_rule(31, over, 40_000_000, c)
    assert (t, pct, f) == ("f62", None, 1_000_000) and "6.2" in txt
    # làm tròn nửa lên tới đồng (không phải làm tròn kiểu ngân hàng): 300 × 5% ÷ 30 × 1 = 0,5 → 1; 1.500 → 2,5 → 3
    assert ds._fine_pct(300, 5, 1) == 1 and ds._fine_pct(1500, 5, 1) == 3 and ds._fine_pct(1_000_001, 5, 1) == 1667


def test_muc_62_va_61_co_dinh():
    c = ds.clean_cfg({})
    for actual, fine in ((800_000, 200_000), (5_000_000, 200_000), (5_000_001, 500_000), (10_000_000, 500_000), (10_000_001, 1_000_000)):
        assert ds.fine_rule(45, 1, actual, c)[2] == fine, actual        # từ 31 ngày: theo nợ thực tế, kể cả dưới 1 triệu
    for over, fine in ((1, 100_000), (199_999_999, 100_000), (200_000_000, 200_000), (500_000_000, 200_000), (500_000_001, 500_000)):
        assert ds._fixed(c["f61"], over) == fine, over


def test_chu_bi_phat_do_thieu_han_noi_dung_phan_thieu():
    """Bị phạt vì thiếu hạn: chữ nói đúng phần thiếu (khách có hạn mức mà chưa có số ngày không bị ghi "hạn mức 0")."""
    assert ds.noterm_text({"days_missing": 1, "limit_missing": 1}) == "do chưa đăng ký hạn (tính 0 ngày / hạn mức 0)"
    assert ds.noterm_text({"days_missing": 1, "limit_missing": 0}) == "do chưa đăng ký số ngày được nợ (tính 0 ngày)"
    assert ds.noterm_text({"days_missing": 0, "limit_missing": 1}) == "do chưa có hạn mức (tính hạn mức 0)"


def test_doc_so_ngay_va_han_muc():
    assert [ds.parse_days(x) for x in (3, 7.0, "15", "N3", "n7", "N15", "NT", "nt", "30 ngày", None, "")] == [3, 7, 15, 3, 7, 15, 30, 30, 30, None, None]
    for bad in ("abc", 400, "N400", 1.5):
        with pytest.raises(ValueError):
            ds.parse_days(bad)
    M = ds.parse_money
    assert M(50000, 1000) == 50_000_000 and M(1000000, 1000) == 1_000_000_000 and M("50000", 1000) == 50_000_000
    assert M("50TR") == 50_000_000 and M("50 tr", 1000) == 50_000_000 and M("1T") == 1e9 and M("1T2") == 1.2e9 and M("1T5") == 1.5e9
    assert M("900TR") == 9e8 and M("1TR5") == 1.5e6 and M("500K") == 5e5 and M("1,5 tỷ") == 1.5e9 and M("2 triệu") == 2e6
    assert M("3.000.000") == 3e6 and M("3.000.000 đ") == 3e6 and M(3e6) == 3e6 and M("") is None and M(None) is None
    for bad in ("abc", -5, "1.5T2"):
        with pytest.raises(ValueError):
            M(bad)


def test_no_tai_moc_khop_so_cuoi_thang_trang_cong_no(client, monkeypatch):
    """Lần 2 (mốc cuối tháng) = "Còn nợ cuối tháng" của trang Công nợ (debt_aging) và khối tỉ lệ công nợ (_debt_by_month)."""
    class D(date):
        @classmethod
        def today(cls):
            return date(2027, 1, 23)
    monkeypatch.setattr(reports, "date", D)
    _seed()
    at = reports.debt_at("2026-12-31")
    closing = {r["id"]: r["closing"] for r in reports.debt_aging(ym="2026-12")["rows"]}
    _, st = reports._debt_by_month("", (), ["2026-12"])
    assert {k: v for k, v in at.items() if v > 0.5} == {k: v for k, v in closing.items() if v > 0.5}
    assert {cid: s["debt"] for (cid, m), s in st.items()} == {k: v for k, v in at.items() if v > 0.5}
    assert at[1] == 8_000_000 and at[9] == 0                          # khách 1: HĐ 01/01 trừ ra, tiền về tháng 1 cộng lại
    assert at[10] == 0          # phiếu trả hàng ĐÃ HUỶ sau mốc không cộng lại (KiotViet không trừ phiếu huỷ khỏi nợ) — cả 3 nơi cùng cách


# ---------------------------------------------------------------------------
# Một đợt qua API
# ---------------------------------------------------------------------------
def test_tinh_dot_va_trang_thai(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    r = kt.post("/api/debts/score/compute", json={"rid": R1})
    assert r.status_code == 200 and r.json()["created"] is True, r.text
    d = _get(kt)
    assert d["status"] == "draft" and d["trial"] is False and d["mark"] == "2027-01-15" and d["grace_end"] == "2027-01-22"
    R = _rows(d)
    assert set(R) == {1, 2, 3, 4, 5, 7, 8, 9, 10, 11}                 # 6: sale không thuộc diện chấm; 12: hết nợ
    a = R[1]
    assert (a["debt_mark"], a["grace_paid"], a["actual"], a["limit_amount"], a["over_amount"]) == (20_000_000, 5_000_000, 15_000_000, 10_000_000, 5_000_000)
    assert (a["last_inv"], a["due_d"], a["late_days"], a["tier"], a["fine"], a["status"]) == ("2027-01-01", "2027-01-08", 7, "p8", 93_333, "fined")
    assert a["oldest_d"] == "2026-12-20" and a["oldest_days"] == 26          # HĐ cũ nhất còn nợ (tiền trả tính cho HĐ cũ trước)
    b = R[2]
    assert (b["last_inv"], b["late_days"], b["tier"], b["fine"]) == ("2026-12-01", 30, "p15", 1_200_000)   # HĐ 0đ 10/01 không làm mới hạn
    assert b["cod_hint"].startswith("HĐ HD3")
    c3 = R[3]
    assert (c3["pen_days"], c3["days_missing"], c3["limit_amount"], c3["limit_missing"], c3["late_days"], c3["fine"]) == (0, 1, 0, 1, 5, 25_000)
    assert (R[4]["is_boss"], R[4]["tier"], R[4]["fine"]) == (1, "f62", 1_000_000)
    assert (R[5]["status"], R[5]["fine"], R[5]["sale"]) == ("unassigned", 0, "(Chưa gán)")
    assert (R[7]["status"], R[7]["fine"]) == ("over", 0) and (R[8]["status"], R[8]["fine"]) == ("late", 0)
    assert (R[9]["grace_ret"], R[9]["actual"], R[9]["status"]) == (4_000_000, 0, "paid")
    assert (R[10]["grace_ret"], R[10]["ret_cancel"], R[10]["debt_mark"]) == (0, 1, 6_000_000)   # phiếu trả đã huỷ: không trừ, không cộng lại
    assert R[11]["sale"] == "Sale A" and R[11]["fine"] > 0                   # đổi sale sau mốc: tính cho sale tại mốc
    assert d["total"]["fine"] == sum(r["fine"] for r in d["rows"]) == 93_333 + 1_200_000 + 25_000 + 1_000_000 + R[11]["fine"]
    chk = {x["key"]: x for x in d["checklist"]}
    assert set(chk["days"]["ids"]) == {3} and set(chk["limit"]["ids"]) >= {3} and chk["unassigned"]["ids"] == [5]
    assert chk["boss"]["ids"] == [4] and chk["cod"]["ids"] == [2] and chk["retc"]["ids"] == [10] and chk["sync"]["level"] == "warn"
    assert chk["retc"]["level"] == "info" and chk["tiny"]["level"] == "ok" and chk["tiny"]["label"] == "Không có khoản nợ lẻ"   # mục đạt: câu ngắn
    assert any(x["key"] == "scope" and "KT X: 1 khách" in x["names"] for x in d["checklist"])
    sales = {g["sale"]: g for g in d["sales"]}
    assert sales["Sale A"]["n"] == 5 and sales["Sale B"]["fine"] == 0 and sales["Sale A"]["team"] == "Team 1"


def test_sua_tay_co_ly_do_giu_so_goc_va_tinh_lai_giu_phan_sua(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    E = lambda **b: kt.post("/api/debts/score/edit", json={"rid": R1, **b})       # noqa: E731
    assert E(customer_id=1, exempt="other").status_code == 400                   # Khác: bắt buộc ghi lý do
    assert E(customer_id=1, exempt="xyz").status_code == 400
    r = E(customer_id=1, exempt="cod", exempt_note="ship thu tiền 15/01")
    assert r.status_code == 200 and (r.json()["row"]["status"], r.json()["row"]["fine"], r.json()["row"]["fine_auto"]) == ("exempt", 0, 93_333)
    assert E(customer_id=3, adjust="1.000.000").status_code == 400              # điều chỉnh cần ghi chú
    a = E(customer_id=3, adjust="1TR", adjust_note="CK 16/01 chưa lên KiotViet").json()["row"]
    assert (a["actual"], a["over_amount"], a["fine"]) == (2_000_000, 2_000_000, 16_667)
    assert E(customer_id=4, s61=1).status_code == 400                            # 6.1 cần lý do
    s = E(customer_id=4, s61=1, s61_note="khách sếp duyệt riêng").json()["row"]
    assert (s["tier"], s["fine"], s["fine_auto"]) == ("f61", 100_000, 1_000_000)  # quá hạn 10tr (< 200tr) → 100.000, vẫn giữ số 6.2 CRM tính
    assert E(customer_id=8, s61=1, s61_note="x y z").status_code == 400          # không vượt hạn mức: không áp 6.1 được
    assert E(customer_id=2, fine_set=0, fine_note="a b c").status_code == 400    # về 0 thì dùng Miễn
    f = E(customer_id=2, fine_set="500.000", fine_note="sếp duyệt mức thấp hơn").json()["row"]
    assert (f["fine"], f["fine_auto"], f["tier"]) == (500_000, 1_200_000, "set")
    assert E(customer_id=5, sale_set="Sale B").status_code == 400                # đổi sale chịu phạt cần lý do
    assert E(customer_id=5, sale_set="Người Lạ", sale_note="abc").status_code == 400
    g = E(customer_id=5, sale_set="Sale B", sale_note="khách của Sale B, KiotViet chưa gán").json()["row"]
    assert (g["sale"], g["status"], g["late_days"], g["fine"]) == ("Sale B", "fined", 14, 186_667)
    E(customer_id=7, note="hẹn trả cuối tháng")
    # đồng bộ có phiếu thu mới trong ân hạn (khách 11 trả hết) → tính lại: số đổi, phần sửa tay giữ nguyên
    with db.cursor() as con:
        _pay(con, 9, 11, "2027-01-17 10:00:00", 1_500_000)
        con.execute("UPDATE customers SET debt=0 WHERE id=11")
    r = kt.post("/api/debts/score/compute", json={"rid": R1}).json()
    assert r["changed"] is True and r["created"] is False
    R = _rows(_get(kt))
    assert R[11]["status"] == "paid" and R[1]["status"] == "exempt" and R[1]["exempt_label"] == "Thu COD / ship thu tiền"
    assert R[3]["adjust"] == 1_000_000 and R[4]["fine"] == 100_000 and R[2]["fine"] == 500_000 and R[5]["sale"] == "Sale B"
    assert R[7]["note"] == "hẹn trả cuối tháng" and R[7]["manual"] == 1
    assert kt.post("/api/debts/score/compute", json={"rid": R1}).json()["changed"] is False   # không có gì mới: không ghi lại
    log = kt.get(f"/api/debts/score/log?rid={R1}").json()["rows"]
    assert {x["action"] for x in log} >= {"create", "edit", "recompute"}
    # bỏ sửa tay: gửi trường rỗng
    assert E(customer_id=1, exempt="").json()["row"]["status"] == "fined"


def test_chot_va_mo_lai(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    day(date(2027, 1, 20))                                                      # còn trong ân hạn: tính tạm được, chưa chốt được
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _get(kt)
    assert d["can_close"] is False and "ân hạn" in d["close_why"]
    assert kt.post("/api/debts/score/close", json={"rid": R1, "confirm_pay": 1}).status_code == 409
    day(date(2027, 1, 23))
    db.set_meta("last_sync", "2027-01-23T08:00:00")                             # một lượt đồng bộ sau ngày hết ân hạn
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _get(kt)
    assert d["can_close"] is True
    assert kt.post("/api/debts/score/close", json={"rid": R1, "hash": "khac", "confirm_pay": 1}).status_code == 409   # số vừa tính lại
    assert kt.post("/api/debts/score/close", json={"rid": R1, "hash": d["hash"]}).status_code == 400   # chưa xác nhận đã nhập đủ phiếu thu
    r = kt.post("/api/debts/score/close", json={"rid": R1, "hash": d["hash"], "confirm_pay": True})
    assert r.status_code == 200, r.text
    assert kt.post("/api/debts/score/close", json={"rid": R1, "confirm_pay": 1}).status_code == 409
    assert kt.post("/api/debts/score/compute", json={"rid": R1}).status_code == 409
    assert kt.post("/api/debts/score/edit", json={"rid": R1, "customer_id": 1, "note": "x"}).status_code == 409
    with db.cursor() as con:                                                    # đã chốt: số KiotViet đổi cũng không đổi bản chụp
        con.execute("UPDATE customers SET debt=debt+5000000 WHERE id=1")
        _inv(con, 99, 1, "2027-01-14 10:00:00", 5_000_000)
    from app import debt_score
    debt_score.tick(auto=True)
    d2 = _get(kt)
    assert d2["status"] == "closed" and _rows(d2)[1]["debt_mark"] == 20_000_000 and _rows(d2)[1]["pen_days"] == 7
    assert kt.post("/api/debts/score/reopen", json={"rid": R1}).status_code == 400            # mở lại cần lý do
    assert kt.post("/api/debts/score/reopen", json={"rid": R1, "reason": "KiotViet sửa HĐ ngày 14/01"}).status_code == 200
    d3 = _get(kt)
    assert d3["status"] == "draft" and _rows(d3)[1]["debt_mark"] == 25_000_000
    log = kt.get(f"/api/debts/score/log?rid={R1}").json()["rows"]
    ro = next(x for x in log if x["action"] == "reopen")
    assert ro["note"] == "KiotViet sửa HĐ ngày 14/01" and ro["snapshot"]["rows"] == 10       # bản đã chốt giữ trong nhật ký


def test_pham_vi_xem_va_quyen(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    sa = login(client, "sc.sale.a")
    d = _get(sa)
    assert {r["sale"] for r in d["rows"]} == {"Sale A"} and set(_rows(d)) == {1, 2, 3, 4, 9, 10, 11}
    assert d["checklist"] is None and d["can_edit"] is False and d["status"] == "draft"
    assert {g["sale"] for g in d["sales"]} == {"Sale A"} and d["total"]["fine"] == sum(r["fine"] for r in d["rows"])
    for path, body in (("compute", {"rid": R1}), ("edit", {"rid": R1, "customer_id": 1, "note": "x"}), ("close", {"rid": R1}),
                       ("reopen", {"rid": R1, "reason": "abc"}), ("cfg", {"grace_days": 5}), ("term", {"customer_id": 1, "pen_days": 7}),
                       ("terms/preview", {"text": "KH1\t3\t50TR"})):
        assert sa.post(f"/api/debts/score/{path}", json=body).status_code == 403, path
    assert sa.get(f"/api/debts/score/log?rid={R1}").status_code == 403
    assert {r["sale"] for r in _get(sa, sale="Sale B")["rows"]} == {"Sale A"}   # sale không xem được của người khác qua ô lọc
    x = sa.get(f"/api/debts/score/export?rid={R1}")
    assert x.status_code == 200
    ws = load_workbook(BytesIO(x.content))["Chi tiet"]
    assert "NHÁP" in ws.cell(1, 1).value and ws.cell(2, 1).value == "Mã KH"                # dòng đầu ghi rõ NHÁP — số chưa chính thức
    assert {ws.cell(i, 1).value for i in range(3, ws.max_row + 1)} == {"KH1", "KH2", "KH3", "KH4", "KH9", "KH10", "KH11"}
    ld = login(client, "sc.lead.a")                                               # trưởng nhóm: cả team (Sale A, Sale B)
    assert {r["sale"] for r in _get(ld)["rows"]} == {"Sale A", "Sale B"}
    sb = login(client, "sc.sale.b")
    assert set(_rows(_get(sb))) == {7, 8}
    add_user("sc.hcns.x", role="hcns", dept="HCNS")                               # không có trang Công nợ
    assert login(client, "sc.hcns.x").get(f"/api/debts/score?rid={R1}").status_code == 403


def test_so_dot_truoc_tong_thang_va_dot_thu(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    assert kt.post("/api/debts/score/compute", json={"rid": "2026-12-2"}).status_code == 200     # trước đợt bắt đầu: tính thử
    d = _get(kt, rid="2026-12-2")
    assert d["trial"] is True and d["can_close"] is False and "thử" in d["close_why"]
    assert kt.post("/api/debts/score/close", json={"rid": "2026-12-2"}).status_code == 409
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _get(kt)
    assert d["prev"]["rid"] == "2026-12-2" and d["prev"]["trial"] is True and d["total"]["prev_fine"] is not None
    day(date(2027, 2, 8))                                                       # Lần 2 tháng 01: mốc 31/01, hết ân hạn 07/02
    assert kt.post("/api/debts/score/compute", json={"rid": "2027-01-2"}).status_code == 200
    d2 = _get(kt, rid="2027-01-2")
    a4 = _rows(d2)[4]
    assert (a4["tier"], a4["fine"]) == ("f62", 1_000_000)                      # 6.2 lặp lại mỗi đợt khi còn quá hạn và vượt hạn mức
    s = {g["sale"]: g for g in d2["sales"]}["Sale A"]
    assert s["prev_fine"] == {g["sale"]: g for g in d["sales"]}["Sale A"]["fine"]
    assert s["month_fine"] == s["fine"] + s["prev_fine"]                       # tổng tháng = Lần 1 + Lần 2
    assert kt.post("/api/debts/score/compute", json={"rid": "2027-03-1"}).status_code == 400    # chưa qua mốc
    assert kt.post("/api/debts/score/compute", json={"rid": "2027-13-1"}).status_code == 400


def test_vong_nen_tu_tao_nhap_dot_lo_va_chuong(client, day, monkeypatch):
    _seed()
    day(date(2027, 1, 22))                                                      # ngày cuối ân hạn: chưa tạo
    assert ds.tick()["created"] == []
    monkeypatch.setattr(config, "TEST_MODE", True)
    day(date(2027, 1, 23))
    assert ds.tick()["skipped"] == "test" and not db.one("SELECT 1 x FROM debt_score_rounds")   # bản thử không tự chạy
    kt = login(client, "kt.chamno")
    assert kt.post("/api/debts/score/compute", json={"rid": R1}).status_code == 200   # nút "Tính đợt ngay" vẫn chạy ở bản thử
    with db.cursor() as con:
        con.execute("DELETE FROM debt_score_rounds")
        con.execute("DELETE FROM debt_score_rows")
    monkeypatch.setattr(config, "TEST_MODE", False)
    n0 = live._seq[0]                     # hàng đợi tin tối đa 300: chạy chung nhiều tệp kiểm tra thì đã đầy — so theo số thứ tự, không theo độ dài
    r = ds.tick()
    assert r["created"] == [R1]
    ev = [e for e in list(live._events) if e["seq"] > n0 and e["area"] == "debts"]
    assert ev and "NHÁP" in ev[-1]["text"] and "kt.chamno" in ev[-1]["notify"] and ev[-1]["data"]["link"] == "#debts?tab=cham&rid=2027-01-1"
    assert db.one("SELECT 1 x FROM notifications WHERE username='kt.chamno' AND area='debts'")
    assert not db.one("SELECT 1 x FROM notifications WHERE username='sc.sale.a'")
    n1 = live._seq[0]
    assert ds.tick() == {"created": [], "changed": [], "skipped": None} and live._seq[0] == n1   # không đổi: không báo
    with db.cursor() as con:                                                    # có số mới sau đồng bộ: nháp tự tính lại
        _pay(con, 10, 3, "2027-01-16 10:00:00", 3_000_000)
        con.execute("UPDATE customers SET debt=0 WHERE id=3")
    assert ds.tick()["changed"] == [R1]
    day(date(2027, 2, 20))                                                      # máy chủ tắt cả tháng: đợt lỡ thì làm bù
    with db.cursor() as con:
        con.execute("DELETE FROM debt_score_rounds")
    assert ds.tick()["created"] == ["2027-01-1", "2027-01-2"]
    rounds = {r["rid"]: r for r in db.rows("SELECT rid, status, trial FROM debt_score_rounds")}
    assert set(rounds) == {"2027-01-1", "2027-01-2"} and all(r["trial"] == 0 for r in rounds.values())


def test_dong_bo_goi_cham_cong_no(client, day, monkeypatch):
    """Sau mỗi lượt đồng bộ KiotViet thành công: sync.sync_all gọi debt_score.tick (như nhắc công nợ)."""
    from app import sync
    calls = []
    monkeypatch.setattr(ds, "tick", lambda **kw: calls.append(kw) or {})

    class K:
        def branches(self):
            return []

        def users(self):
            return []

        def customers(self, frm=None):
            return []

        def products(self, frm=None):
            return []
    monkeypatch.setattr(sync, "KiotClient", K)
    for f in ("_sync_invoices", "_sync_orders", "_sync_returns", "_sync_cashflow", "_sync_cashbook"):
        monkeypatch.setattr(sync, f, lambda *a, **k: 0)
    monkeypatch.setattr(backup, "restore_customer_manual", lambda: None)
    for k, v in (("last_sync", "2027-01-23T08:00:00"), ("verified_v1", "1"), ("returns_filled", "1")):
        db.set_meta(k, v)
    assert sync.sync_all()["ok"]
    assert calls and calls[-1]["auto"] is True and calls[-1]["sync_at"]


# ---------------------------------------------------------------------------
# Nhập hạn nợ chấm phạt
# ---------------------------------------------------------------------------
def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "BẢNG TỔNG"
    ws.append(["Mã kh", "Tên khách hàng", "Người phụ trách", "NGÀY NỢ SẾP DUYỆT", "GIỚI HẠN TIỀN ĐƯỢC NỢ"])
    for r in rows:
        ws.append(list(r))
    buf = BytesIO()
    wb.save(buf)
    return base64.b64encode(buf.getvalue()).decode()


def test_nhap_han_no_file_cong_ty_xem_truoc_roi_luu(client, day):
    _seed()
    with db.cursor() as con:
        con.execute("UPDATE debt_terms SET days=60 WHERE customer_id=1")      # hạn nợ trang Công nợ: không được đổi
    kt = login(client, "kt.chamno")
    data = _xlsx([("KH1", "Khách giả 1", "NVKD A", 3, 50000), ("KH2", "Khách giả 2", "NVKD A", "NT", "1T2"),
                  ("KH3", "Khách giả 3", "NVKD A", "N7", "50TR"), ("KH4", "Khách giả 4", "NVKD A", "N15", "900TR"),
                  ("KH999", "Không có", "NVKD A", 7, 10000), ("KH5", "Khách giả 5", "NVKD A", "abc", 1000),
                  ("KH7", "Khách giả 7", "NVKD B", 30, 1000), ("KH8", "Khách giả 8", "NVKD B", None, None), (None, None, None, None, None),
                  ("KH12", "Khách giả 12", "NVKD A", None, 20000)])
    p = kt.post("/api/debts/score/terms/preview", json={"data": data})
    assert p.status_code == 200, p.text
    p = p.json()
    assert (p["n_new"], p["n_changed"], p["n_same"], p["n_missing"], p["n_errors"], p["n_empty"]) == (2, 3, 1, 1, 1, 1)
    assert p["missing"] == ["KH999"] and p["errors"][0]["code"] == "KH5" and [x["code"] for x in p["new"]] == ["KH3", "KH12"]
    assert p["no_days"] == ["KH12"] and p["no_limit"] == []          # ô ngày trống, khách chưa có số ngày: báo trước sẽ tính 0 ngày
    ch = {x["code"]: x for x in p["changed"] + p["new"]}
    assert (ch["KH1"]["new_days"], ch["KH1"]["new_limit"]) == (3, 50_000_000) and (ch["KH2"]["new_days"], ch["KH2"]["new_limit"]) == (30, 1.2e9)
    assert (ch["KH3"]["new_days"], ch["KH3"]["new_limit"]) == (7, 50_000_000) and ch["KH4"]["new_limit"] == 9e8
    assert db.one("SELECT pen_days FROM debt_terms WHERE customer_id=1")["pen_days"] == 7      # xem trước chưa ghi gì
    s = kt.post("/api/debts/score/terms/save", json={"data": data}).json()
    assert s["saved"] == 5
    t = {r["customer_id"]: r for r in db.rows("SELECT * FROM debt_terms")}
    assert (t[1]["pen_days"], t[1]["limit_amount"], t[1]["days"]) == (3, 50_000_000, 60)       # days (trang Công nợ) giữ nguyên
    assert (t[3]["pen_days"], t[3]["limit_amount"]) == (7, 50_000_000)
    lg = db.rows("SELECT field, old, new, src FROM debt_terms_log WHERE customer_id=1 ORDER BY id")
    assert ("pen_days", 7.0, 3.0, "file") in [(x["field"], x["old"], x["new"], x["src"]) for x in lg]
    again = kt.post("/api/debts/score/terms/preview", json={"data": data}).json()
    assert again["n_changed"] == 0 and again["n_same"] == 6
    assert db.one("SELECT pen_days, limit_amount FROM debt_terms WHERE customer_id=12") == {"pen_days": None, "limit_amount": 20_000_000}
    # dán từ Excel (có dòng tiêu đề), hạn mức tính bằng đồng
    txt = "Mã kh\tTên khách hàng\tNgười phụ trách\tNGÀY NỢ SẾP DUYỆT\tGIỚI HẠN TIỀN ĐƯỢC NỢ\nKH8\tKhách giả 8\tNVKD B\tN3\t2000000"
    p2 = kt.post("/api/debts/score/terms/preview", json={"text": txt, "unit": 1}).json()
    assert p2["n_changed"] == 1 and p2["changed"][0]["new_limit"] == 2_000_000 and p2["changed"][0]["new_days"] == 3
    assert kt.post("/api/debts/score/terms/preview", json={"text": "KH8\tN3\t2000", "unit": 1000}).json()["changed"][0]["new_limit"] == 2_000_000
    assert kt.post("/api/debts/score/terms/preview", json={}).status_code == 400
    assert kt.post("/api/debts/score/terms/preview", json={"data": "khong-phai-base64!"}).status_code == 400


def test_nhap_han_no_tinh_lai_nhap(client, day):
    """Lưu hạn nợ xong các đợt nháp tự tính lại: khách 3 có hạn 30 ngày, hạn mức 5tr → không còn bị phạt."""
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    assert _rows(_get(kt))[3]["fine"] == 25_000
    r = kt.post("/api/debts/score/terms/save", json={"text": "KH3\tN30\t5TR", "unit": 1}).json()
    assert r["saved"] == 1 and r["recomputed"] == [R1]
    x = _rows(_get(kt))[3]
    assert (x["pen_days"], x["limit_amount"], x["days_missing"], x["status"], x["fine"]) == (30, 5_000_000, 0, "ok", 0)
    one = kt.post("/api/debts/score/term", json={"customer_id": 3, "pen_days": "N7"}).json()
    assert one["pen_days"] == 7 and one["limit"] == 5_000_000                      # chỉ đổi số ngày, hạn mức giữ
    assert kt.post("/api/debts/score/term", json={"customer_id": 3, "pen_days": "abc"}).status_code == 400


def test_sua_loi_nhap_cu_50tr_thanh_50d(client):
    """Nút "Nhập hạn nợ từ sheet" cũ (trang Công nợ, cột days): '50TR' từng thành 50đ; giờ đọc đúng đơn vị và mã N3 / NT, không đụng pen_days."""
    with db.cursor() as con:
        _cust(con, 1)
        _cust(con, 2)
        _term(con, 2, 15, None)
    kt = login(client, "admin", "admin-test")
    r = kt.post("/api/debts/terms/import", json={"text": "KH1\t30\t50TR\nKH2\tNT\t1T2\nKH9\t7\t1000"}).json()
    assert r["updated"] == 2 and r["missing"] == ["KH9"]
    t = {x["customer_id"]: x for x in db.rows("SELECT * FROM debt_terms")}
    assert (t[1]["days"], t[1]["limit_amount"]) == (30, 50_000_000)
    assert (t[2]["days"], t[2]["limit_amount"], t[2]["pen_days"]) == (30, 1_200_000_000, 15)
    assert kt.post("/api/debts/term", json={"customer_id": 1, "days": 45, "limit": "3.000.000"}).status_code == 200
    assert db.one("SELECT limit_amount FROM debt_terms WHERE customer_id=1")["limit_amount"] == 3_000_000     # ô hạn mức một khách như cũ
    kt.post("/api/debts/term", json={"customer_id": 2, "days": None, "limit": ""})       # "Dùng hạn chung": không xoá số ngày chấm phạt
    t2 = db.one("SELECT * FROM debt_terms WHERE customer_id=2")
    assert t2 and t2["pen_days"] == 15 and t2["days"] is None
    assert db.one("SELECT COUNT(*) n FROM debt_terms_log WHERE src='sheet'")["n"] >= 2


# ---------------------------------------------------------------------------
# Cài đặt, sao lưu, trợ lý
# ---------------------------------------------------------------------------
def test_cai_dat_va_sao_luu(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    g = kt.get("/api/debts/score/cfg").json()
    assert g["cfg"]["grace_days"] == 7 and g["auto_sales"] is True
    on = {s["sale"] for s in g["sales"] if s["on"]}
    assert {"Sale A", "Sale B", "Sale A2"} <= on and "KT X" not in on                           # team Kế toán không chấm
    assert kt.post("/api/debts/score/cfg", json={"grace_days": 99}).status_code == 400
    assert kt.post("/api/debts/score/cfg", json={"tiers": [{"to": 10, "pct": 5}, {"to": 5, "pct": 8}]}).status_code == 400
    assert kt.post("/api/debts/score/cfg", json={"tiers": [{"x": 1}]}).status_code == 400
    r = kt.post("/api/debts/score/cfg", json={"grace_days": 8, "sales": ["Sale A", "KT X"]})
    assert r.status_code == 200
    c = json.loads(db.get_meta("debt_score_cfg"))
    assert c["grace_days"] == 8 and c["sales"] == ["KT X", "Sale A"]
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _get(kt)
    assert d["grace_end"] == "2027-01-23" and 6 in _rows(d) and 7 not in _rows(d)              # ân hạn 8 ngày; phạm vi theo danh sách chọn
    assert _rows(d)[1]["grace_paid"] == 8_000_000                                               # 23/01 08:00 nằm trong ân hạn 8 ngày
    assert "debt_score_cfg" in backup.SETTING_KEYS
    assert {"debt_score_rounds", "debt_score_rows", "debt_score_edits", "debt_score_log", "debt_terms_log"} <= set(backup.TABLES)
    v = ai_view.VIEWS["cham_cong_no"]
    assert v[0] == "/api/debts/score" and v[2] == ["rid", "sale"] and "cham_cong_no" not in ai_view.INTERNAL
    assert "Chấm công nợ" in ai_view.SO_TAY and "6.2" in ai_view.SO_TAY


# ---------------------------------------------------------------------------
# Hạn nợ đã đăng ký (mục con của tab Chấm công nợ): khớp theo mã KH, tên / sale lấy từ CRM, xem theo phạm vi, kế toán sửa từng dòng
# ---------------------------------------------------------------------------
def _reg(c, **kw):
    q = "&".join(f"{k}={v}" for k, v in kw.items())
    r = c.get(f"/api/debts/score/terms?{q}&_={time.time_ns()}")
    assert r.status_code == 200, r.text
    return r.json()


def _ids(d):
    return {r["customer_id"] for r in d["rows"]}


def test_han_no_da_dang_ky_pham_vi_tim_loc(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    d = _reg(kt)
    assert _ids(d) == {1, 2, 4, 7, 8, 9, 10, 11} and d["total"] == 8 and d["can_edit"] is True   # 3, 5, 6, 12: chưa đăng ký
    R = {r["customer_id"]: r for r in d["rows"]}
    assert (R[1]["code"], R[1]["name"], R[1]["sale"], R[1]["team"], R[1]["pen_days"], R[1]["limit_amount"]) == \
        ("KH1", "Khách 1", "Sale A", "Team 1", 7, 10_000_000)
    assert R[11]["sale"] == "Sale B"                              # sale phụ trách HIỆN TẠI trên CRM (không phải sale tại mốc của đợt)
    assert (R[9]["no_limit"], R[9]["limit_amount"], R[4]["is_boss"]) == (1, None, 1)
    assert d["stats"] == {"no_days": 0, "no_limit": 1, "small": 0, "big": 0, "unreg": 0}
    assert _ids(_reg(kt, sale="Sale B")) == {7, 8, 11}
    assert _ids(_reg(kt, q="kh1")) == {1, 10, 11} and _ids(_reg(kt, q="khach 4")) == {4}            # tìm theo mã / tên, không dấu
    assert _ids(_reg(kt, kind="no_limit")) == {9} and _reg(kt, kind="no_limit")["total"] == 8      # số đếm theo cả phạm vi
    sa = login(client, "sc.sale.a")
    d = _reg(sa)
    assert _ids(d) == {1, 2, 4, 9, 10} and d["can_edit"] is False and d["sales"] == ["Sale A"]
    assert _ids(_reg(sa, sale="Sale B")) == {1, 2, 4, 9, 10}                                      # không xem được khách sale khác
    assert sa.post("/api/debts/score/term", json={"customer_id": 1, "pen_days": 30}).status_code == 403
    assert _ids(_reg(login(client, "sc.sale.b"))) == {7, 8, 11}
    assert _ids(_reg(login(client, "sc.lead.a"))) == {1, 2, 4, 7, 8, 9, 10, 11}                   # trưởng nhóm: cả team
    add_user("sc.hcns.y", role="hcns", dept="HCNS")
    assert login(client, "sc.hcns.y").get("/api/debts/score/terms").status_code == 403


def test_han_no_da_dang_ky_ke_toan_sua_them_bo(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    assert kt.post("/api/debts/score/term", json={"code": "KH999", "pen_days": 7}).status_code == 404
    assert kt.post("/api/debts/score/term", json={}).status_code == 400
    r = kt.post("/api/debts/score/term", json={"code": " kh3 ", "pen_days": "N7", "limit": "5TR"}).json()   # thêm khách theo mã
    assert (r["customer_id"], r["name"], r["sale"], r["pen_days"], r["limit"], r["recomputed"]) == (3, "Khách 3", "Sale A", 7, 5_000_000, [R1])
    x = {r["customer_id"]: r for r in _reg(kt)["rows"]}[3]
    assert (x["pen_days"], x["limit_amount"], x["by"]) == (7, 5_000_000, "Kế toán Chấm") and x["at"].startswith("2027-01-23")
    assert 3 in _ids(_reg(login(client, "sc.sale.a")))
    kt = login(client, "kt.chamno")
    # hạn mức nhỏ bất thường (lỗi nhập cũ "50TR" → 50đ): bảng và danh sách kiểm của đợt nhắc kiểm tra đơn vị
    kt.post("/api/debts/score/term", json={"customer_id": 8, "limit": "50"})
    d = _reg(kt, kind="small")
    assert _ids(d) == {8} and d["stats"]["small"] == 1
    row8 = _rows(_get(kt))[8]
    assert (row8["limit_small"], row8["status"], row8["review"]) == (1, "fined", 1)
    assert next(x for x in _get(kt)["checklist"] if x["key"] == "small")["ids"] == [8]
    # bỏ đăng ký: số ngày + hạn mức về trống → khỏi bảng; khách còn hạn nợ tab Công nợ (days) thì giữ dòng đó
    assert kt.post("/api/debts/score/term", json={"customer_id": 3, "pen_days": "", "limit": ""}).status_code == 200
    assert not db.one("SELECT 1 x FROM debt_terms WHERE customer_id=3") and 3 not in _ids(_reg(kt))
    with db.cursor() as con:
        con.execute("UPDATE debt_terms SET days=60 WHERE customer_id=2")
    kt.post("/api/debts/score/term", json={"customer_id": 2, "pen_days": "", "limit": ""})
    assert db.one("SELECT days, pen_days, limit_amount FROM debt_terms WHERE customer_id=2") == {"days": 60, "pen_days": None, "limit_amount": None}
    assert 2 not in _ids(_reg(kt))
    lg = db.rows("SELECT field, old, new, src FROM debt_terms_log WHERE customer_id=3 ORDER BY id")
    assert [(x["field"], x["new"]) for x in lg] == [("pen_days", 7), ("limit_amount", 5_000_000), ("pen_days", None), ("limit_amount", None)]


def test_xem_truoc_nhap_han_lay_ten_va_sale_tu_crm(client, day):
    """File khớp theo mã KH: tên khách / sale lấy từ CRM; tên, "Người phụ trách" trong file chỉ trả về khi lệch (để đối chiếu)."""
    _seed()
    with db.cursor() as con:
        con.execute("INSERT INTO sale_aliases(alias,sale_name) VALUES('Chị A','Sale A')")
    kt = login(client, "kt.chamno")
    data = _xlsx([("KH1", "Khách giả 1", "NVKD A", 3, 50000), ("KH2", "Khách 2", "Chị A", "NT", 2000), ("KH7", "khach 7", "NVKD A", 30, 1000),
                  ("KH3", "Khách 3", "", "N7", 500), ("KH999", "Khách không có", "NVKD A", 7, 10000), ("KH11", "Khách 11", "NVKD A", 15, 1000)])
    p = kt.post("/api/debts/score/terms/preview", json={"data": data}).json()
    it = {x["code"]: x for x in p["new"] + p["changed"]}
    assert (it["KH1"]["name"], it["KH1"]["sale"], it["KH1"]["file_name"], it["KH1"]["file_owner"]) == ("Khách 1", "Sale A", "Khách giả 1", "")
    assert (it["KH2"]["file_name"], it["KH2"]["file_owner"]) == ("", "")              # tên gọi ở Cài đặt (sale_aliases) trỏ đúng sale
    assert (it["KH3"]["name"], it["KH3"]["sale"], it["KH3"]["file_owner"]) == ("Khách 3", "Sale A", "")
    assert "owner" not in it["KH1"]                                                   # không dùng người phụ trách trong file
    assert {x["code"]: (x["sale"], x["file_owner"]) for x in p["owner_diff"]} == {"KH7": ("Sale B", "NVKD A"), "KH11": ("Sale B", "NVKD A")}
    assert p["n_owner_diff"] == 2 and p["n_name_diff"] == 1 and p["missing_names"] == {"KH999": "Khách không có"}
    assert p["small"] == ["KH3"]                                                      # 500 nghìn đồng: nhắc kiểm tra đơn vị
    kt.post("/api/debts/score/terms/save", json={"data": data})
    assert db.one("SELECT name, sale_name FROM customers WHERE id=1") == {"name": "Khách 1", "sale_name": "Sale A"}   # CRM không đổi theo file


def test_tong_thang_khong_cong_dot_thu(client, day):
    """Đợt bắt đầu là Lần 2: Lần 1 của tháng đó là số thử — tổng tháng của đợt chính thức không cộng số thử (và ngược lại)."""
    _seed()
    kt = login(client, "kt.chamno")
    assert kt.post("/api/debts/score/cfg", json={"start": "2027-01-2"}).status_code == 200
    day(date(2027, 2, 8))
    for rid in ("2027-01-1", "2027-01-2"):
        assert kt.post("/api/debts/score/compute", json={"rid": rid}).status_code == 200
    d2, d1 = _get(kt, rid="2027-01-2"), _get(kt, rid="2027-01-1")
    assert d1["trial"] is True and d2["trial"] is False and d1["total"]["fine"] > 0
    assert d2["total"]["month_fine"] == d2["total"]["fine"] and d1["total"]["month_fine"] == d1["total"]["fine"]
    m = {x["rid"]: x for x in d2["month"]}
    assert (m["2027-01-1"]["trial"], m["2027-01-1"]["counted"], m["2027-01-2"]["counted"]) == (True, False, True)
    assert all(g["month_fine"] == g["fine"] for g in d2["sales"])


def test_sua_tay_khong_lam_tinh_lai_ngam_bao_doi_gia_va_chuong_mo_dung_dot(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    n0 = live._seq[0]                     # so theo số thứ tự tin (hàng đợi tối đa 300 có thể đã đầy)
    kt.post("/api/debts/score/compute", json={"rid": R1})
    ev = [e for e in list(live._events) if e["seq"] > n0 and e["area"] == "debts" and e.get("text")]
    assert ev and ev[-1]["data"] == {"link": "#debts?tab=cham&rid=2027-01-1"} and "admin" in ev[-1]["notify"]   # chuông bấm mở đúng đợt
    kt.post("/api/debts/score/edit", json={"rid": R1, "customer_id": 7, "note": "hẹn trả cuối tháng"})
    kt.post("/api/debts/score/edit", json={"rid": R1, "customer_id": 1, "exempt": "promise", "exempt_note": "hẹn 25/01"})
    n1 = live._seq[0]
    assert ds.tick() == {"created": [], "changed": [], "skipped": None} and live._seq[0] == n1   # cùng dấu số: không ghi, không báo


# ---------------------------------------------------------------------------
# Soát lại 30/12/2026: nợ lẻ, phiếu thu lùi ngày, HĐ sửa sau mốc, sale tại mốc, vòng nền, chốt sau đồng bộ, Excel, quy tắc, hạn dùng chung
# ---------------------------------------------------------------------------
def _E(kt, **b):
    return kt.post("/api/debts/score/edit", json={"rid": R1, **b})


def test_no_le_duoi_nguong_khong_tinh(client, day):
    """Nợ thực tế dưới cfg.min_debt (mặc định 100.000đ — tiền lẻ, phí ship sót) → "Nợ lẻ — không tính", phạt 0, vào danh sách kiểm;
    đúng 100.000 thì tính (mục 6.2 vẫn 200.000 cho nợ dưới 1 triệu); min_debt = 0 → chấm mọi khoản nợ."""
    _seed()
    with db.cursor() as con:
        for cid, debt in ((20, 99_999), (21, 100_000), (22, 1_000)):
            _cust(con, cid, debt=debt)
            _inv(con, 100 + cid, cid, "2026-10-01 10:00:00", debt)              # quá hạn > 30 ngày, chưa đăng ký hạn
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _get(kt)
    R = _rows(d)
    assert (R[20]["status"], R[20]["fine"], R[22]["status"], R[22]["fine"]) == ("tiny", 0, "tiny", 0)
    assert (R[21]["status"], R[21]["tier"], R[21]["fine"]) == ("fined", "f62", 200_000)          # biên: đúng ngưỡng thì tính
    assert R[20]["review"] == 0 and d["statuses"]["tiny"] == "Nợ lẻ — không tính" and d["cfg"]["min_debt"] == 100_000
    chk = {x["key"]: x for x in d["checklist"]}
    assert set(chk["tiny"]["ids"]) == {20, 22} and chk["tiny"]["level"] == "info"
    assert 20 not in chk["days"]["ids"] and 21 in chk["days"]["ids"]                          # nợ lẻ không vào "thiếu hạn"
    f = _E(kt, customer_id=20, fine_set="50.000", fine_note="khách nợ dai, sếp duyệt").json()["row"]
    assert (f["status"], f["fine"], f["fine_auto"]) == ("fined", 50_000, 0)                   # kế toán vẫn phạt tay được
    assert kt.post("/api/debts/score/cfg", json={"min_debt": ""}).status_code == 400
    assert kt.post("/api/debts/score/cfg", json={"min_debt": "0"}).status_code == 200
    R = _rows(_get(kt))
    assert (R[22]["status"], R[22]["fine"]) == ("fined", 200_000) and R[20]["fine"] == 50_000


def test_phieu_thu_seen_at_giu_khi_tai_lai(client, clock):
    """cashflow.seen_at = lúc CRM thấy phiếu lần đầu (giờ VN): tải lại giữ nguyên; lần tải đầu và phiếu có từ trước để trống."""
    from app import sync

    class K:
        def __init__(self, items):
            self.items = items

        def cashflow(self, start, end, **kw):
            return self.items
    it = lambda i, d: {"id": i, "code": f"TT{i}", "transDate": d, "amount": 1000, "partnerType": "C", "partnerId": 1, "status": 0}  # noqa: E731
    sync._sync_cashflow(K([it(1, "2027-01-10T10:00:00")]))                           # lần tải đầu: không biết phiếu về lúc nào
    db.set_meta("cashflow_filled", "1")
    clock.set(datetime(2027, 1, 20, 9, 0))
    sync._sync_cashflow(K([it(1, "2027-01-10T10:00:00"), it(2, "2027-01-14T00:00:00")]))
    clock.set(datetime(2027, 1, 25, 9, 0))
    sync._sync_cashflow(K([it(1, "2027-01-10T10:00:00"), it(2, "2027-01-14T00:00:00"), it(3, "2027-01-15T00:00:00")]))
    S = {r["id"]: r["seen_at"] for r in db.rows("SELECT id, seen_at FROM cashflow")}
    assert S == {1: None, 2: "2027-01-20 09:00:00", 3: "2027-01-25 09:00:00"}


def test_phieu_thu_lui_ngay_danh_sach_kiem_va_nhat_ky_doi_tien_phat(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    db.set_meta("last_sync", "2027-01-23T12:00:00")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    assert {x["key"]: x for x in _get(kt)["checklist"]}["latepay"]["level"] == "ok"
    # kế toán lập phiếu thu LÙI NGÀY (14/01, trước mốc) vào 25/01, sau khi hết ân hạn
    day(date(2027, 1, 25), 11)
    with db.cursor() as con:
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status,seen_at) VALUES(90,'TT90','2027-01-14 00:00:00',1000000,3,0,'2027-01-25 10:00:00')")
        con.execute("UPDATE customers SET debt=2000000 WHERE id=3")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _get(kt)
    lp = {x["key"]: x for x in d["checklist"]}["latepay"]
    assert (lp["level"], lp["ids"], lp["n"]) == ("warn", [3], 1) and "lùi ngày vẫn đang về" in lp["label"]   # mới về < 24 giờ: chờ
    assert _rows(d)[3]["fine"] == 16_667                                                        # 2tr × 5% ÷ 30 × 5
    day(date(2027, 1, 27))
    assert {x["key"]: x for x in _get(kt)["checklist"]}["latepay"]["level"] == "info"
    rc = [x for x in kt.get(f"/api/debts/score/log?rid={R1}").json()["rows"] if x["action"] == "recompute"]
    assert rc and rc[0]["data"]["n_diff"] == 1 and rc[0]["data"]["diff"][0] == {"customer_id": 3, "code": "KH3", "name": "Khách 3",
                                                                                   "before": 25_000, "after": 16_667}


def test_hd_huy_sua_sau_moc_vao_danh_sach_kiem(client, day):
    """KiotViet sửa HĐ = huỷ HĐ gốc + tạo HDxxx.01 mang ngày sửa: HĐ ngày ≤ mốc bị huỷ sau mốc → danh sách kiểm (kèm mã HĐ thay), cả khách đã
    rơi khỏi đợt vì nợ tại mốc thiếu phần HĐ gốc."""
    _seed()
    with db.cursor() as con:
        con.execute("""INSERT INTO invoices(id,code,purchase_date,customer_id,total,status,modified_date) VALUES
                       (200,'HD200','2027-01-05 10:00:00',1,4000000,2,'2027-01-20 09:00:00'),
                       (201,'HD200.01','2027-01-20 09:00:00',1,4000000,1,'2027-01-20 09:00:00'),
                       (202,'HD202','2027-01-06 10:00:00',1,700000,2,'2027-01-21 09:00:00'),
                       (300,'HD300','2027-01-10 10:00:00',12,1000000,2,'2027-01-18 09:00:00'),
                       (301,'HD301','2027-01-02 10:00:00',2,500000,2,'2027-01-14 09:00:00')""")   # 301: huỷ trước mốc — không nhắc
        con.execute("UPDATE customers SET debt=16000000 WHERE id=1")
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    x = {c["key"]: c for c in _get(kt)["checklist"]}["invedit"]
    assert (x["level"], x["ids"], x["n"]) == ("warn", [1], 2)
    assert any("HD200" in n and "→ HD200.01" in n for n in x["names"]) and any(n.startswith("KH12") and "(huỷ)" in n for n in x["names"])
    assert any(n.startswith("KH1 ") and "HD202" in n for n in x["names"])          # một khách 2 HĐ bị huỷ / sửa (dữ liệu thật từng lỗi số dấu ?)


def test_sale_tai_moc_giu_lan_tinh_dau(client, day):
    """Đổi sale không có trong cust_sale_log (đổi hàng loạt, sale nghỉ → (Chưa gán)) sau lần tính đầu: tính lại giữ sale tại mốc đã ghi; có
    lịch sử đổi sale sau mốc thì theo lịch sử. Mốc trước ngày đầu có lịch sử đổi sale → danh sách kiểm ghi rõ."""
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    assert _rows(_get(kt))[2]["sale"] == "Sale A"
    with db.cursor() as con:
        con.execute("UPDATE customers SET sale_name='Sale B' WHERE id=2")       # đổi không ghi lịch sử
        con.execute("UPDATE customers SET sale_name=NULL WHERE id=4")           # sale nghỉ: khách về (Chưa gán), không ghi lịch sử
    kt.post("/api/debts/score/compute", json={"rid": R1})
    R = _rows(_get(kt))
    assert (R[2]["sale"], R[4]["sale"], R[4]["status"]) == ("Sale A", "Sale A", "fined")
    with db.cursor() as con:                                                  # có lịch sử đổi sau mốc: lịch sử là đúng nhất
        con.execute("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,by,src) VALUES(2,'Sale B','Sale A','2027-01-24 10:00:00','KT','crm')")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _get(kt)
    assert _rows(d)[2]["sale"] == "Sale B"
    sl = {x["key"]: x for x in d["checklist"]}["salelog"]
    assert "20/01/2027" in sl["label"] and d["sale_log_from"] == "2027-01-20"


def test_excel_ngay_kieu_ngay_va_khong_ghi_so_ngay_am(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    ws = load_workbook(BytesIO(kt.get(f"/api/debts/score/export?rid={R1}").content))["Chi tiet"]
    hdr = [c.value for c in ws[2]]
    row = {ws.cell(i, 1).value: i for i in range(3, ws.max_row + 1)}
    late, inv, warn = hdr.index("Số ngày quá hạn") + 1, hdr.index("Ngày HĐ gần nhất") + 1, hdr.index("Cảnh báo") + 1
    assert ws.cell(row["KH7"], late).value is None and ws.cell(row["KH1"], late).value == 7   # chưa đến hạn: ô trống, không số âm
    v = ws.cell(row["KH1"], inv).value
    assert isinstance(v, datetime) and v.date() == date(2027, 1, 1) and ws.cell(row["KH1"], inv).number_format == "DD/MM/YYYY"
    assert "HĐ cũ nhất còn nợ: 26 ngày" in (ws.cell(row["KH1"], warn).value or "")
    assert "HĐ cũ nhất" not in (ws.cell(row["KH7"], warn).value or "")                           # cùng điều kiện với giao diện


def test_vong_nen_qua_24_thang_van_tao_dot_moi_nhat(client, day):
    """Không giới hạn tổng số đợt (trước đây 48): hơn 24 tháng sau đợt bắt đầu vẫn tự tạo nháp đợt mới nhất; làm bù tối đa MAX_CATCHUP đợt mỗi
    lượt, một chuông cho đợt mới nhất."""
    _seed()
    day(date(2029, 1, 23))
    assert len(ds.due_rounds()) == 49 and ds.due_rounds()[-1] == "2029-01-1"
    n0 = live._seq[0]                     # so theo số thứ tự tin (hàng đợi tối đa 300 có thể đã đầy)
    r = ds.tick()
    assert "2029-01-1" in r["created"] and len(r["created"]) == ds.MAX_CATCHUP
    ev = [e for e in list(live._events) if e["seq"] > n0 and e["area"] == "debts" and e.get("text")]
    assert len(ev) == 1 and ev[0]["data"]["link"].endswith("rid=2029-01-1") and "làm bù" in ev[0]["text"]
    r2 = ds.tick()
    assert len(r2["created"]) == ds.MAX_CATCHUP and max(r2["created"]) < "2029-01-1"


def test_chot_can_luot_dong_bo_sau_an_han_va_khong_khi_dang_dong_bo(client, day, monkeypatch):
    from app import sync
    _seed()
    kt = login(client, "kt.chamno")
    db.set_meta("last_sync", "2027-01-21T12:00:00")                           # lượt đồng bộ TRƯỚC khi hết ân hạn
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _get(kt)
    assert d["can_close"] is False and "đồng bộ" in d["close_why"]
    assert {x["key"]: x for x in d["checklist"]}["sync"]["level"] == "warn"
    assert kt.post("/api/debts/score/close", json={"rid": R1, "hash": d["hash"], "confirm_pay": 1}).status_code == 409
    db.set_meta("last_sync", "2027-01-23T12:00:00")                           # có lượt đồng bộ mới nhưng đợt chưa được tính lại: vẫn chưa chốt
    d = _get(kt)
    assert d["can_close"] is False and {x["key"]: x for x in d["checklist"]}["sync"]["level"] == "warn"
    monkeypatch.setitem(sync.state, "running", True)                          # đang đồng bộ: không tính / chốt (đọc giữa chừng lẫn số)
    assert kt.post("/api/debts/score/compute", json={"rid": R1}).status_code == 409
    assert kt.post("/api/debts/score/close", json={"rid": R1, "hash": d["hash"], "confirm_pay": 1}).status_code == 409
    monkeypatch.setitem(sync.state, "running", False)
    ds.tick(sync_at="2027-01-23T12:00:00")                                    # vòng nền cuối lượt đồng bộ tính lại
    d = _get(kt)
    assert d["can_close"] is True and {x["key"]: x for x in d["checklist"]}["sync"]["level"] == "ok"
    assert kt.post("/api/debts/score/close", json={"rid": R1, "hash": d["hash"], "confirm_pay": 1}).status_code == 200


def test_dang_tinh_thi_sua_chot_tra_409_khong_treo(client, day, monkeypatch):
    import threading
    _seed()
    kt = login(client, "kt.chamno")
    db.set_meta("last_sync", "2027-01-23T12:00:00")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    monkeypatch.setattr(ds, "LOCK_WAIT", 0.2)
    got, rel = threading.Event(), threading.Event()

    def hold():
        with ds._lock:
            got.set()
            rel.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    got.wait(2)
    try:
        assert _E(kt, customer_id=1, note="x").status_code == 409
        assert kt.post("/api/debts/score/close", json={"rid": R1, "confirm_pay": 1}).status_code == 409
    finally:
        rel.set()
        t.join()
    assert _E(kt, customer_id=1, note="x").status_code == 200


def test_quy_tac_doc_don_vi_va_nhat_ky(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    assert kt.post("/api/debts/score/cfg", json={"grace_days": ""}).status_code == 400        # ô trống: báo lỗi, không lưu 0
    r = kt.post("/api/debts/score/cfg", json={"grace_days": "7", "f62": [{"le": "5TR", "fine": "200K"}, {"le": "10.000.000", "fine": "500.000"},
                                                                         {"fine": "1TR2"}]})
    assert r.status_code == 200, r.text
    c = json.loads(db.get_meta("debt_score_cfg"))
    assert c["f62"] == [{"le": 5_000_000, "fine": 200_000}, {"le": 10_000_000, "fine": 500_000}, {"fine": 1_200_000}] and c["grace_days"] == 7
    assert [x["key"] for x in r.json()["changes"]] == ["f62"] and r.json()["recomputed"] == [R1]
    g = kt.get("/api/debts/score/cfg").json()
    assert g["log"][0]["by"] == "Kế toán Chấm" and g["log"][0]["changes"][0]["label"] == "Mục 6.2"
    assert "1.200.000đ" in g["log"][0]["changes"][0]["new"]
    assert kt.post("/api/debts/score/cfg", json={"grace_days": 7}).json()["changes"] == []          # không đổi: không ghi nhật ký
    assert len(kt.get("/api/debts/score/cfg").json()["log"]) == 1
    rc = [x for x in kt.get(f"/api/debts/score/log?rid={R1}").json()["rows"] if x["action"] == "recompute"]
    assert rc and rc[0]["note"].startswith("Đổi quy tắc chấm") and rc[0]["by_name"] == "Kế toán Chấm"
    assert {x["customer_id"]: x["after"] for x in rc[0]["data"]["diff"]} == {4: 1_200_000}       # khách 4 (6.2, nợ > 10tr)


def test_han_muc_dung_chung_tab_cong_no_tinh_lai_nhap_va_chan_file_dang_ky(client, day, monkeypatch):
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    assert _rows(_get(kt))[3]["fine"] == 25_000
    assert kt.post("/api/debts/term", json={"customer_id": 3, "days": None, "limit": "5TR"}).status_code == 200   # tab Công nợ
    x = _rows(_get(kt))[3]
    assert (x["limit_amount"], x["fine"], x["status"]) == (5_000_000, 0, "late")
    assert any(r["action"] == "recompute" and "tab Công nợ" in r["note"] for r in kt.get(f"/api/debts/score/log?rid={R1}").json()["rows"])
    assert kt.post("/api/debts/terms/import", json={"text": "KH3\t30\t1000"}).status_code == 200
    assert _rows(_get(kt))[3]["fine"] == 24_992                                 # hạn mức 1.000đ: (3tr − 1.000) × 5% ÷ 30 × 5
    head = "Mã kh\tTên khách hàng\tNgười phụ trách\tNGÀY NỢ SẾP DUYỆT\tGIỚI HẠN TIỀN ĐƯỢC NỢ\n"
    for txt in (head + "KH3\tKhách 3\tNVKD A\tN7\t50000", "KH3\tKhách 3\tNVKD A\tN7\t50000"):           # file đăng ký dán nhầm nút cũ
        bad = kt.post("/api/debts/terms/import", json={"text": txt})
        assert bad.status_code == 400 and "Chấm công nợ" in bad.json()["detail"]
    assert db.one("SELECT limit_amount FROM debt_terms WHERE customer_id=3")["limit_amount"] == 1000
    # đang đồng bộ: đổi hạn không tính lại giữa chừng — hoãn, vòng nền sau đồng bộ tính lại mọi nháp
    from app import sync
    monkeypatch.setattr(ds, "_wait_sync", lambda sec=60: not ds.sync_running())
    monkeypatch.setitem(sync.state, "running", True)
    r = kt.post("/api/debts/score/term", json={"customer_id": 3, "limit": "10TR"}).json()
    assert r["recomputed"] == [] and ds._dirty["all"] is True and _rows(_get(kt))[3]["limit_amount"] == 1000
    monkeypatch.setitem(sync.state, "running", False)
    assert ds.tick()["changed"] == [R1] and ds._dirty["all"] is False
    assert _rows(_get(kt))[3]["limit_amount"] == 10_000_000


def test_han_no_da_dang_ky_tren_10_ty_va_chua_dang_ky(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d = _reg(kt, kind="unreg")
    assert _ids(d) == {3, 5} and d["stats"]["unreg"] == 2 and d["total"] == 8 and all(r["unreg"] == 1 for r in d["rows"])
    assert _ids(_reg(login(client, "sc.sale.a"), kind="unreg")) == {3}                          # theo phạm vi người xem
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/term", json={"customer_id": 8, "limit": "60000000000"})             # 60 tỷ: nghi sai đơn vị
    d = _reg(kt, kind="big")
    assert _ids(d) == {8} and d["stats"]["big"] == 1
    assert next(x for x in _get(kt)["checklist"] if x["key"] == "big")["ids"] == [8]
    assert _rows(_get(kt))[8]["limit_big"] == 1


def test_doc_nhat_quan_mot_giao_dich(client):
    """db.snapshot: mọi câu đọc trong khối thấy cùng một thời điểm — lần ghi xen giữa không lọt vào (chấm công nợ không trộn số)."""
    with db.cursor() as con:
        _cust(con, 50, debt=1000)
    with db.snapshot():
        a = db.one("SELECT debt FROM customers WHERE id=50")["debt"]
        with db.cursor() as con:
            con.execute("UPDATE customers SET debt=2000 WHERE id=50")
        b = db.one("SELECT debt FROM customers WHERE id=50")["debt"]
    assert a == b == 1000 and db.one("SELECT debt FROM customers WHERE id=50")["debt"] == 2000


# ---------------------------------------------------------------------------
# Kế toán sửa số ngày quá hạn tới mốc (late_set + lý do late_note) — người dùng chốt 31/12/2026: chỉ đợt đó, cả Xem trước lẫn đợt chính thức
# ---------------------------------------------------------------------------
def test_sua_so_ngay_qua_han_doi_bac_62_cong_thuc_va_giu_so_crm(client, day):
    """Đợt nháp: số ngày sửa tay thay số CRM tính khi xét trạng thái / bậc % / mục 6.2 / công thức; 0 = coi như chưa quá hạn (không bị bộ lọc
    "0 = bỏ sửa" nuốt); trống = về số CRM (dòng như chưa sửa, cùng dấu số); dòng giữ số CRM tính (late_auto, cờ late_manual), hạn trả là ngày
    thật; số sai / thiếu lý do → 400; Miễn / Sửa tiền phạt vẫn đè lên; tổng, dấu số, nhật ký đúng; tính lại giữ phần sửa."""
    _seed()
    kt = login(client, "kt.chamno")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    d0 = _get(kt)
    h0, a0 = d0["hash"], _rows(d0)[1]
    assert (a0["late_days"], a0["fine"]) == (7, 93_333) and "late_auto" not in a0 and "late_manual" not in a0     # dòng không sửa: như cũ
    why = "HĐ 01/01 giao thiếu, tính lại theo ngày giao bù"
    for bad in ("abc", "-1", -1, 3651, "3651", 1.5, "1,5", "1e3", True):
        assert _E(kt, customer_id=1, late_set=bad, late_note=why).status_code == 400, bad
    r = _E(kt, customer_id=1, late_set="20")
    assert r.status_code == 400 and "lý do" in r.json()["detail"]
    # 20 ngày → bậc 15%: 5tr × 15% ÷ 30 × 20 = 500.000; hạn trả vẫn ngày thật, số CRM tính giữ để so
    a = _E(kt, customer_id=1, late_set="20", late_note=why).json()["row"]
    assert (a["late_days"], a["late_auto"], a["late_manual"], a["tier"], a["fine"], a["fine_auto"], a["status"], a["manual"]) == \
        (20, 7, 1, "p15", 500_000, 500_000, "fined", 1)
    assert a["due_d"] == "2027-01-08" and (a["edit"]["late_set"], a["edit"]["late_note"]) == (20, why)
    d1 = _get(kt)
    assert d1["hash"] != h0 and d1["total"]["fine"] == d0["total"]["fine"] - 93_333 + 500_000
    sale = lambda d: {g["sale"]: g["fine"] for g in d["sales"]}["Sale A"]                  # noqa: E731
    assert sale(d1) == sale(d0) - 93_333 + 500_000
    log = [x for x in kt.get(f"/api/debts/score/log?rid={R1}").json()["rows"] if x["action"] == "edit"]
    aft = log[0]["data"]["after"]
    assert log[0]["customer_id"] == 1 and log[0]["data"]["before"] == {} and set(aft) == {"late_set", "late_note", "late_base"}
    assert (aft["late_set"], aft["late_note"]) == (20, why)
    # căn cứ lúc sửa (late_base): số CRM tính, HĐ gần nhất, nợ còn tính, pha, ngày sửa — để báo khi căn cứ đổi
    assert {k: aft["late_base"][k] for k in ("crm", "last_inv", "debt", "phase", "d")} == \
        {"crm": 7, "last_inv": "2027-01-01", "debt": 15_000_000, "phase": "draft", "d": "2027-01-23"}
    assert (a["late_stale"], a["fine_late_crm"]) == (0, 93_333)               # căn cứ chưa đổi; tiền phạt nếu theo số CRM tính
    assert (log[0]["data"]["late_auto"], log[0]["data"]["fine_before"], log[0]["data"]["fine_after"]) == (7, 93_333, 500_000)
    # 31 ngày → mục 6.2 theo nợ thực tế 15tr (1.000.000); 3 ngày → 5%
    assert [(x["tier"], x["fine"]) for x in (_E(kt, customer_id=1, late_set=n, late_note=why).json()["row"] for n in (31, "3"))] == \
        [("f62", 1_000_000), ("p5", 25_000)]
    # 0 = coi như chưa quá hạn: vượt hạn mức nhưng không phạt
    z = _E(kt, customer_id=1, late_set=0, late_note="khách trả theo lịch cố định, sếp duyệt").json()["row"]
    assert (z["late_days"], z["late_auto"], z["status"], z["fine"], z["fine_auto"], z["edit"]["late_set"]) == (0, 7, "over", 0, 0, 0)
    assert _rows(_get(kt))[1]["late_days"] == 0
    # khách CRM tính chưa quá hạn (hạn trả sau mốc) mà kế toán sửa 10 ngày → phạt 8% trên phần vượt hạn mức
    s7 = _E(kt, customer_id=7, late_set=10, late_note="HĐ ghi sai số ngày nợ").json()["row"]
    assert (s7["late_auto"], s7["late_days"], s7["status"], s7["tier"], s7["fine"]) == (-20, 10, "fined", "p8", 26_667)
    # khách chưa đăng ký hạn: số ngày đã do kế toán sửa → chữ "do chưa đăng ký" chỉ còn phần hạn mức
    n3 = _E(kt, customer_id=3, late_set=5, late_note="đã thống nhất với kế toán").json()["row"]
    assert n3["noterm"] == 1 and ds.noterm_text(n3) == "do chưa có hạn mức (tính hạn mức 0)"
    # Miễn / Sửa tiền phạt vẫn đè lên — tiền CRM tính theo số ngày sửa tay
    e1 = _E(kt, customer_id=1, late_set=20, late_note=why, exempt="promise", exempt_note="hẹn 25/01").json()["row"]
    assert (e1["status"], e1["fine"], e1["fine_auto"], e1["late_days"]) == ("exempt", 0, 500_000, 20)
    f1 = _E(kt, customer_id=1, exempt="", fine_set="300.000", fine_note="sếp duyệt mức thấp hơn").json()["row"]
    assert (f1["status"], f1["fine"], f1["fine_auto"], f1["tier"], f1["late_days"]) == ("fined", 300_000, 500_000, "set", 20)
    assert _E(kt, customer_id=1, fine_set="").json()["row"]["fine"] == 500_000
    # tính lại (đồng bộ): phần sửa giữ nguyên
    assert kt.post("/api/debts/score/compute", json={"rid": R1}).status_code == 200
    R = _rows(_get(kt))
    assert (R[1]["late_days"], R[1]["late_auto"], R[1]["fine"], R[7]["fine"], R[3]["late_manual"]) == (20, 7, 500_000, 26_667, 1)
    # Excel: số sửa tay, số CRM tính (chỉ dòng có sửa), lý do ở cột Ghi chú
    ws = load_workbook(BytesIO(kt.get(f"/api/debts/score/export?rid={R1}").content))["Chi tiet"]
    hdr = [c.value for c in ws[2]]
    row = {ws.cell(i, 1).value: i for i in range(3, ws.max_row + 1)}
    L, LA, N = hdr.index("Số ngày quá hạn") + 1, hdr.index("Số ngày quá hạn CRM tính (khi kế toán sửa)") + 1, hdr.index("Ghi chú") + 1
    assert (ws.cell(row["KH1"], L).value, ws.cell(row["KH1"], LA).value, ws.cell(row["KH2"], LA).value, ws.cell(row["KH7"], LA).value) == \
        (20, 7, None, 0)                                                          # CRM tính chưa quá hạn: 0 (không ghi số âm)
    assert f"Sửa số ngày quá hạn (20 ngày, CRM tính 7 ngày): {why}" in ws.cell(row["KH1"], N).value
    # sale chỉ xem kết quả (như các phần sửa tay khác), không sửa được
    sa = login(client, "sc.sale.a")
    s1 = _rows(_get(sa))[1]
    assert (s1["late_days"], s1["late_auto"], s1["late_manual"], s1["fine"]) == (20, 7, 1, 500_000)
    assert sa.post("/api/debts/score/edit", json={"rid": R1, "customer_id": 1, "late_set": 3, "late_note": why}).status_code == 403
    # trống = theo CRM: bỏ hết phần sửa → dòng như chưa sửa, cùng dấu số với lúc đầu
    kt = login(client, "kt.chamno")
    back = _E(kt, customer_id=1, late_set="", late_note=why).json()["row"]
    assert (back["late_days"], back["fine"], back["tier"], back["manual"]) == (7, 93_333, "p8", 0) and "late_auto" not in back
    for cid in (3, 7):
        _E(kt, customer_id=cid, late_set="")
    assert _get(kt)["hash"] == h0 and not db.one("SELECT 1 x FROM debt_score_edits")


def test_sua_so_ngay_qua_han_dot_da_chot_409(client, day):
    _seed()
    kt = login(client, "kt.chamno")
    db.set_meta("last_sync", "2027-01-23T08:00:00")
    kt.post("/api/debts/score/compute", json={"rid": R1})
    assert _E(kt, customer_id=1, late_set=12, late_note="đối chiếu với khách").status_code == 200
    d = _get(kt)
    assert kt.post("/api/debts/score/close", json={"rid": R1, "hash": d["hash"], "confirm_pay": True}).status_code == 200
    r = _E(kt, customer_id=1, late_set=5, late_note="đối chiếu với khách")
    assert r.status_code == 409 and "Mở lại" in r.json()["detail"]
    assert _rows(_get(kt))[1]["late_days"] == 12                                  # bản đã chốt giữ số đã sửa
