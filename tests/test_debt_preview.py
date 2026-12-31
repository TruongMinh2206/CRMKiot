"""Xem trước đợt sắp chấm công nợ (app/debt_score.py — preview_view / preview_send / preview_notice, mục con #debts?tab=cham&v=xem).
Người dùng chốt 30/12/2026: ngày xuất chính thức vẫn là mốc 15 / cuối tháng, nhưng từ ngày 10 / 25 CRM lập danh sách xem trước, báo chuông
cho KẾ TOÁN; kế toán xem rồi bấm "Gửi cho sale". Dữ liệu giả, ngày cố định (hôm nay 10/01/2027 — đợt sắp chấm Lần 1 tháng 01/2027, mốc
15/01, thu trước hết 22/01).
- Nợ hiện tại + số ngày quá hạn TỚI MỐC (khách hôm nay chưa quá hạn nhưng tới mốc sẽ quá hạn → có phạt dự kiến); HĐ 0đ không làm mới hạn.
- Cần thu tối thiểu (có hạn mức / hạn mức 0 / nợ lẻ), hạn chót thu = mốc + ân hạn; tiền phạt dự kiến = đợt thật khi cùng dữ liệu.
- Khách thiếu hạn có nhãn và vào danh sách kiểm; quyền: sale / trưởng nhóm chỉ thấy sau khi kế toán gửi, theo phạm vi; gửi / tính lại chỉ
  kế toán; gửi tạo chuông đúng sale có khách bị phạt, gửi lại ghi nhật ký; vòng nền ngày 10 / 25 báo kế toán một lần mỗi đợt chính thức,
  không chạy ở bản thử; mốc báo trước lưu + nhật ký; Tính đợt ngay sau mốc (chưa hết ân hạn) chạy được, nháp tự tính lại.
- Qua mốc, còn ân hạn: sale đã nhận danh sách vẫn xem được (nợ tại mốc trừ tiền về trong ân hạn tới nay, áp sửa tay), kế toán gửi lại được;
  hết ân hạn → passed. Chuông xem trước chỉ tới đúng người nhận (khu vực live riêng). Người nhận chuông ghép theo đúng tên sale của tài
  khoản (không qua gộp tên). Bộ nhớ đệm không giữ bản tính cũ khi bị xoá giữa chừng. Gợi ý tiền trả sau ân hạn trừ HĐ mới sau mốc."""
import json
import subprocess
import time
from datetime import date, datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app import ai_view, config, db, debt_score as ds, live
from conftest import add_user, login
from test_frontend import HTML

R1 = "2027-01-1"            # mốc 15/01/2027, ân hạn tới hết 22/01/2027
R2 = "2027-01-2"            # mốc 31/01/2027


@pytest.fixture()
def day(clock):
    def set_day(d, h=9):
        clock.set(datetime(d.year, d.month, d.day, h, 0))
    set_day(date(2027, 1, 10))
    ds._PV.clear()
    yield set_day
    ds._PV.clear()


def _cust(con, cid, sale="Sale A", debt=0, boss=0):
    con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,debt,is_boss,contact_number) VALUES(?,?,?,1,?,?,?,?)",
                (cid, f"KH{cid}", f"Khách {cid}", sale, debt, boss, f"09000000{cid:02d}"))


def _inv(con, iid, cid, d, total):
    con.execute("INSERT INTO invoices(id,code,purchase_date,customer_id,total,status) VALUES(?,?,?,?,?,1)", (iid, f"HD{iid}", d, cid, total))


def _term(con, cid, days=None, limit=None):
    con.execute("INSERT INTO debt_terms(customer_id,pen_days,limit_amount) VALUES(?,?,?)", (cid, days, limit))


def _seed():
    """Team 1: Sale A, Sale B, Sale C, Sale A2 (trưởng nhóm); team Kế toán: KT X (không thuộc diện chấm). Tên đăng nhập riêng (pv.…)."""
    add_user("pv.kt", role="accountant", dept="KT", display_name="Kế toán Xem trước")
    add_user("pv.sale.a", role="sale", dept="SALE", sale_name="Sale A", display_name="Sale A")
    add_user("pv.sale.b", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("pv.sale.c", role="sale", dept="SALE", sale_name="Sale C", display_name="Sale C")
    add_user("pv.lead", role="lead", dept="SALE", sale_name="Sale A2", display_name="Lead A2")
    with db.cursor() as con:
        con.execute("""INSERT INTO teams(sale,team,position) VALUES('Sale A2','Team 1',0),('Sale A','Team 1',1),('Sale B','Team 1',2),
                       ('Sale C','Team 1',3),('KT X','Kế toán',4)""")
        # 1: HĐ gần nhất 01/01 + 7 ngày = hạn trả 08/01 → hôm nay quá 2 ngày, tới mốc 7 ngày (8%); vượt hạn mức 10tr
        _cust(con, 1, debt=20_000_000)
        _inv(con, 1, 1, "2026-12-20 10:00:00", 10_000_000)
        _inv(con, 2, 1, "2027-01-01 10:00:00", 10_000_000)
        _term(con, 1, 7, 10_000_000)
        # 2: hạn trả 12/01 → hôm nay CHƯA quá hạn, tới mốc quá 3 ngày (5%); HĐ 0đ 09/01 không làm mới hạn
        _cust(con, 2, debt=5_000_000)
        _inv(con, 3, 2, "2027-01-05 10:00:00", 5_000_000)
        _inv(con, 4, 2, "2027-01-09 10:00:00", 0)
        _term(con, 2, 7, 1_000_000)
        # 3: chưa đăng ký hạn → 0 ngày, hạn mức 0: HĐ 08/01 → tới mốc quá 7 ngày (8% trên cả 3tr)
        _cust(con, 3, debt=3_000_000)
        _inv(con, 5, 3, "2027-01-08 10:00:00", 3_000_000)
        # 4 (Sale B): có số ngày, chưa có hạn mức (hạn mức 0); HĐ 01/11 → quá 45 ngày → mục 6.2 (nợ 600k ≤ 5tr: 200.000)
        _cust(con, 4, sale="Sale B", debt=600_000)
        _inv(con, 6, 4, "2026-11-01 10:00:00", 600_000)
        _term(con, 4, 30, None)
        # 5 (Sale B): nợ lẻ 50k → không tính
        _cust(con, 5, sale="Sale B", debt=50_000)
        _inv(con, 7, 5, "2026-10-01 10:00:00", 50_000)
        # 6 (Sale C): quá hạn nhưng còn trong hạn mức → không phạt
        _cust(con, 6, sale="Sale C", debt=2_000_000)
        _inv(con, 8, 6, "2026-12-01 10:00:00", 2_000_000)
        _term(con, 6, 7, 5_000_000)
        # 7: chưa gán sale · 8: sale team Kế toán (không thuộc diện chấm) · 9: khách sếp của Sale A, hạn mức 50tr, nợ 40tr → không phạt
        _cust(con, 7, sale=None, debt=1_000_000)
        _inv(con, 9, 7, "2026-12-01 10:00:00", 1_000_000)
        _cust(con, 8, sale="KT X", debt=5_000_000)
        _inv(con, 10, 8, "2026-10-01 10:00:00", 5_000_000)
        _cust(con, 9, debt=40_000_000, boss=1)
        _inv(con, 11, 9, "2026-12-01 10:00:00", 40_000_000)
        _term(con, 9, 30, 50_000_000)
    db.set_meta("last_sync", "2027-01-10T08:30:00")


def _pv(c, **kw):
    q = "&".join(f"{k}={v}" for k, v in kw.items())
    r = c.get(f"/api/debts/score/preview?{q}&_={time.time_ns()}")
    assert r.status_code == 200, r.text
    return r.json()


def _rows(d):
    return {r["customer_id"]: r for r in d["rows"]}


def _notifs(user):
    return db.rows("SELECT text, link, area FROM notifications WHERE username=? ORDER BY id", (user,))


# ---------------------------------------------------------------------------
# Cách tính
# ---------------------------------------------------------------------------
def test_xem_truoc_no_hien_tai_va_qua_han_toi_moc(client, day):
    _seed()
    kt = login(client, "pv.kt")
    n_log = db.one("SELECT COUNT(*) n FROM debt_score_log")["n"]
    d = _pv(kt)
    assert (d["rid"], d["upcoming"], d["mark"], d["grace_end"], d["passed"], d["trial"], d["locked"], d["phase"]) == \
        (R1, R1, "2027-01-15", "2027-01-22", False, False, False, "before")
    assert [x["rid"] for x in d["choices"]] == [R1]                               # không có đợt nào đang ân hạn
    assert d["notice_from"] == "2027-01-10" and d["can_send"] is True and d["sent"] is None and d["sync_at"].startswith("2027-01-10")
    R = _rows(d)
    assert set(R) == {1, 2, 3, 4, 5, 6, 7, 9}                                   # 8: sale không thuộc diện chấm
    a = R[1]
    assert (a["debt_mark"], a["grace_paid"], a["late_now"], a["late_days"], a["tier"], a["fine"], a["need"], a["need_kind"]) == \
        (20_000_000, 0, 2, 7, "p8", 186_667, 10_000_000, "limit")               # cần thu: đưa nợ về hạn mức 10tr
    b = R[2]                                                                    # hôm nay chưa quá hạn, tới mốc quá 3 ngày → có phạt dự kiến
    assert (b["last_inv"], b["due_d"], b["late_now"], b["late_days"], b["status"], b["fine"], b["need"]) == \
        ("2027-01-05", "2027-01-12", -2, 3, "fined", 20_000, 4_000_000)          # HĐ 0đ 09/01 không làm mới hạn
    c3 = R[3]
    # hạn mức 0 → về dưới nợ lẻ 100.000, làm tròn lên nghìn đồng (2.900.001 → 2.901.000: còn 99.000)
    assert (c3["noreg"], c3["days_missing"], c3["limit_missing"], c3["late_days"], c3["fine"], c3["need"], c3["need_kind"]) == \
        (1, 1, 1, 7, 56_000, 2_901_000, "tiny")
    c4 = R[4]
    assert (c4["noreg"], c4["tier"], c4["fine"], c4["need"]) == (1, "f62", 200_000, 501_000)
    assert (R[5]["status"], R[5]["fine"], R[5]["need"]) == ("tiny", 0, 0)
    assert (R[6]["status"], R[6]["fine"], R[6]["need"]) == ("late", 0, 0)
    assert (R[7]["status"], R[7]["sale"]) == ("unassigned", "(Chưa gán)") and (R[9]["is_boss"], R[9]["fine"]) == (1, 0)
    T = d["total"]
    assert (T["fine"], T["n"], T["need"], T["n_noreg"], T["n_unassigned"]) == (186_667 + 20_000 + 56_000 + 200_000, 4, 10_000_000 + 4_000_000 + 2_901_000 + 501_000, 2, 1)
    S = {g["sale"]: g for g in d["sales"]}
    assert (S["Sale A"]["n"], S["Sale A"]["fine"], S["Sale B"]["n"], S["Sale C"]["n"]) == (3, 262_667, 1, 0)
    assert [u["username"] for u in S["Sale A"]["users"]] == ["pv.sale.a"]       # kế toán thấy tài khoản sẽ nhận chuông
    chk = {x["key"]: x for x in d["checks"]}
    assert set(chk["noreg"]["ids"]) == {3, 4, 7} and chk["noreg"]["level"] == "warn" and chk["unassigned"]["ids"] == [7]
    # mục kiểm đếm mọi khách đang nợ chưa đăng ký (3); "trong đó" khớp ô tổng Dự kiến phạt (n_noreg 2)
    assert chk["noreg"]["n"] == 3 and chk["noreg"]["n_fined"] == T["n_noreg"] == 2 and chk["noreg"]["sub"] == "trong đó 2 khách dự kiến bị phạt"
    assert chk["noacc"]["level"] == "ok" and any(x["key"] == "scope" and "KT X: 1 khách" in x["names"] for x in d["checks"])
    assert "chưa đăng ký hạn — nhờ kế toán bổ sung" in ds._pv_note(c3) and "đến mốc sẽ quá hạn 3 ngày" in ds._pv_note(b)
    assert "đang quá hạn hôm nay 2 ngày" in ds._pv_note(a)
    assert not any(k in a for k in ("contact_number", "phone"))                 # không lộ SĐT
    # GET không ghi DB: không tạo đợt, không thêm nhật ký
    assert db.one("SELECT COUNT(*) n FROM debt_score_log")["n"] == n_log and not db.one("SELECT 1 x FROM debt_score_rounds")


def test_can_thu_toi_thieu_theo_nguong_no_le():
    """Cần thu tối thiểu làm tròn LÊN tới nghìn đồng (sale khỏi thấy số lẻ 1 đồng) — vẫn đủ để khỏi phạt, không quá nợ."""
    c = ds.clean_cfg({})
    r = {"status": "fined", "fine": 1, "actual": 3_000_000, "limit_amount": 0}
    assert ds.need_of(r, c) == (2_901_000, "tiny")                               # hạn mức 0: về dưới 100.000 (còn 99.000)
    assert ds.need_of(dict(r, limit_amount=1_000_000), c) == (2_000_000, "limit")   # có hạn mức: đưa nợ về hạn mức
    assert ds.need_of(dict(r, limit_amount=50_000), c) == (2_901_000, "tiny")    # hạn mức dưới ngưỡng nợ lẻ: về dưới 100.000 ít hơn
    assert ds.need_of(r, dict(c, min_debt=0)) == (3_000_000, "all")              # chấm mọi khoản nợ, hạn mức 0: trả hết
    assert ds.need_of(dict(r, actual=1_536_500, limit_amount=1_000_000), c) == (537_000, "limit")   # 536.500 → 537.000: còn 999.500 ≤ hạn mức
    n, _ = ds.need_of(dict(r, actual=150_500), c)
    assert n == 51_000 and 150_500 - n < 100_000                                 # còn 99.500: nợ lẻ
    assert ds.need_of(dict(r, actual=600), dict(c, min_debt=0)) == (600, "all")  # không quá nợ
    assert ds.need_min(dict(r, status="late", fine=0), c) == 0 and ds.need_of(dict(r, status="late", fine=0), c) == (0, "")


def test_tien_phat_du_kien_bang_dot_that_cung_du_lieu(client, day):
    """Không có tiền về / hoá đơn mới tới hết ân hạn: đợt thật (nợ tại mốc = nợ hiện tại, ân hạn 0) ra đúng số xem trước."""
    _seed()
    kt = login(client, "pv.kt")
    pv = {cid: (r["fine"], r["status"], r["late_days"], r["over_amount"], r["tier"]) for cid, r in _rows(_pv(kt)).items()}
    day(date(2027, 1, 23))
    assert kt.post("/api/debts/score/compute", json={"rid": R1}).status_code == 200
    real = kt.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json()
    assert {r["customer_id"]: (r["fine"], r["status"], r["late_days"], r["over_amount"], r["tier"]) for r in real["rows"]} == pv
    # công thức dòng: gọi thẳng hàm tính của đợt thật với cùng số gốc
    c = ds.cfg()
    base, _ = ds._build(R1, c)
    assert {b["customer_id"]: ds._finish(b, None, c, ds._teams()[0])["fine"] for b in base} == {k: v[0] for k, v in pv.items()}
    assert _pv(kt, rid=R1)["passed"] is True and _pv(kt)["rid"] == R2            # sau mốc: đợt sắp chấm là Lần 2


def test_so_moi_nhat_khi_khach_tra_bot(client, day):
    _seed()
    kt = login(client, "pv.kt")
    assert _rows(_pv(kt))[1]["fine"] == 186_667
    with db.cursor() as con:                                                    # lượt đồng bộ: khách 1 trả 10tr → về đúng hạn mức
        con.execute("UPDATE customers SET debt=10000000 WHERE id=1")
    live.emit("kiot")                                                           # đồng bộ xong: bỏ bộ nhớ xem trước
    r = _rows(_pv(kt))[1]
    assert (r["debt_mark"], r["fine"], r["need"], r["status"]) == (10_000_000, 0, 0, "late")


# ---------------------------------------------------------------------------
# Quyền, gửi cho sale
# ---------------------------------------------------------------------------
def test_quyen_xem_truoc_va_gui_cho_sale(client, day):
    _seed()
    sa = login(client, "pv.sale.a")
    d = _pv(sa)
    assert d["locked"] is True and d["rows"] == [] and d["total"]["fine"] == 0 and d["checks"] is None and d["can_send"] is False
    for path in ("preview/compute", "preview/send"):
        assert sa.post(f"/api/debts/score/{path}", json={"rid": R1}).status_code == 403, path
    assert sa.get(f"/api/debts/score/preview/export?rid={R1}").status_code == 403
    assert _pv(login(client, "pv.lead"))["locked"] is True
    add_user("pv.hcns", role="hcns", dept="HCNS")                                # không có trang Công nợ
    assert login(client, "pv.hcns").get("/api/debts/score/preview").status_code == 403
    kt = login(client, "pv.kt")
    assert kt.post("/api/debts/score/preview/compute", json={"rid": R1}).json()["total"]["n"] == 4
    s0 = live._seq[0]
    r = kt.post("/api/debts/score/preview/send", json={"rid": R1})
    assert r.status_code == 200, r.text
    r = r.json()
    assert (r["n_sales"], r["n"], r["fine"], r["no_account"]) == (2, 4, 462_667, [])
    assert {x["sale"]: (x["n"], x["users"]) for x in r["sent"]} == {"Sale A": (3, ["pv.sale.a"]), "Sale B": (1, ["pv.sale.b"])}
    na = _notifs("pv.sale.a")
    assert len(na) == 1 and na[0]["link"] == "#debts?tab=cham&v=xem&rid=2027-01-1" and na[0]["area"] == "debtspv"
    # chữ chuông (số tiền phạt của từng sale) chỉ tới đúng người nhận: sale khác / trưởng nhóm / kế toán không nhận sự kiện qua /api/live
    ev = [e for e in list(live._events) if e["seq"] > s0 and e.get("text")]
    assert {e["area"] for e in ev} == {"debtspv"} and len(ev) == 2
    u = {x: {"username": x, "role": "sale", "pages": ["debts"]} for x in ("pv.sale.a", "pv.sale.b", "pv.sale.c", "pv.lead")}
    ea = next(e for e in ev if e["notify"] == ["pv.sale.a"])
    assert live._visible(ea, u["pv.sale.a"]) and not live._visible(ea, u["pv.sale.b"]) and not live._visible(ea, u["pv.lead"])
    assert not live._visible(ea, {"username": "admin2", "role": "admin", "pages": []})
    sc = login(client, "pv.sale.c")
    pol = sc.get(f"/api/live/poll?since={s0}").json()
    assert not pol.get("reset") and not [e for e in pol["events"] if e.get("text")]
    assert any(e["area"] == "debts" and not e.get("text") for e in list(live._events) if e["seq"] > s0)   # màn hình đang mở vẫn được báo cập nhật (không chữ)
    assert na[0]["text"] == ("Chấm công nợ Lần 1 · tháng 01/2027 (mốc 15/01): 3 khách của bạn dự kiến bị phạt 262.667đ — thu trước hết "
                             "ngày 22/01 để được trừ")
    assert "1 khách của bạn dự kiến bị phạt 200.000đ" in _notifs("pv.sale.b")[0]["text"]
    assert _notifs("pv.sale.c") == [] and _notifs("pv.lead") == [] and _notifs("pv.kt") == []   # sale không có khách bị phạt: không chuông
    # sau khi gửi: sale thấy số mới nhất của khách mình, trưởng nhóm cả team
    sa = login(client, "pv.sale.a")
    d = _pv(sa)
    assert d["locked"] is False and set(_rows(d)) == {1, 2, 3, 9} and d["sent"]["by_name"] == "Kế toán Xem trước"
    assert d["checks"] is None and d["sends"] == [] and "users" not in d["sales"][0] and set(d["sent"]) == {"at", "by_name"}
    assert set(_rows(_pv(sa, sale="Sale B"))) == {1, 2, 3, 9}                    # không xem được khách sale khác qua ô lọc
    assert set(_rows(_pv(login(client, "pv.sale.c")))) == {6}
    ld = _pv(login(client, "pv.lead"))
    assert {r["sale"] for r in ld["rows"]} == {"Sale A", "Sale B", "Sale C"} and 7 not in _rows(ld)
    # gửi lại: thêm một dòng nhật ký, sale nhận chuông lần nữa
    kt = login(client, "pv.kt")
    assert kt.post("/api/debts/score/preview/send", json={"rid": R1}).status_code == 200
    assert len(_notifs("pv.sale.a")) == 2
    d = _pv(kt)
    assert len(d["sends"]) == 2 and d["sends"][0]["n_sales"] == 2 and d["sent"]["fine"] == 462_667
    log = kt.get(f"/api/debts/score/log?rid={R1}").json()["rows"]
    snd = [x for x in log if x["action"] == "preview_send"]
    assert len(snd) == 2 and snd[0]["data"]["by_sale"]["Sale A"]["fine"] == 262_667 and snd[0]["by_name"] == "Kế toán Xem trước"
    x = kt.get(f"/api/debts/score/preview/export?rid={R1}")
    assert x.status_code == 200
    ws = load_workbook(BytesIO(x.content))["Chi tiet"]
    assert "XEM TRƯỚC" in ws.cell(1, 1).value and ws.cell(2, 1).value == "Mã KH"
    assert {ws.cell(i, 1).value for i in range(3, ws.max_row + 1)} == {f"KH{i}" for i in (1, 2, 3, 4, 5, 6, 7, 9)}


def test_gui_sale_khong_co_tai_khoan_va_dot_thu_dot_qua_moc(client, day):
    _seed()
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='pv.sale.b'")
    kt = login(client, "pv.kt")
    d = _pv(kt)
    noacc = {x["key"]: x for x in d["checks"]}["noacc"]
    assert noacc["level"] == "warn" and noacc["names"] == ["Sale B"]
    r = kt.post("/api/debts/score/preview/send", json={"rid": R1}).json()
    assert r["no_account"] == ["Sale B"] and _notifs("pv.sale.b") == []
    assert kt.post("/api/debts/score/cfg", json={"start": "2027-02-1"}).status_code == 200
    s = kt.post("/api/debts/score/preview/send", json={"rid": R1})                # đợt thử: không gửi cho sale
    assert s.status_code == 409 and "thử" in s.json()["detail"] and _pv(kt)["can_send"] is False
    assert kt.post("/api/debts/score/cfg", json={"start": R1}).status_code == 200
    day(date(2027, 1, 16))                                                      # qua mốc, còn ân hạn: vẫn tính lại / gửi được
    assert kt.post("/api/debts/score/preview/compute", json={"rid": R1}).status_code == 200
    s = kt.post("/api/debts/score/preview/send", json={"rid": R1})
    assert s.status_code == 200 and s.json()["phase"] == "grace"
    day(date(2027, 1, 23))                                                      # hết ân hạn: dùng Đợt chấm
    for path in ("preview/send", "preview/compute"):
        r = kt.post(f"/api/debts/score/{path}", json={"rid": R1})
        assert r.status_code == 409 and "hết ân hạn" in r.json()["detail"], path
    p = _pv(kt, rid=R1)
    assert p["passed"] is True and p["phase"] == "passed" and p["rows"] == []
    assert kt.get(f"/api/debts/score/preview/export?rid={R1}").status_code == 409


# ---------------------------------------------------------------------------
# Vòng nền ngày 10 / 25, mốc báo trước
# ---------------------------------------------------------------------------
def test_vong_nen_bao_ke_toan_mot_lan_moi_dot(client, day, monkeypatch):
    _seed()
    day(date(2027, 1, 9))                                                       # trước ngày 10: chưa báo
    assert ds.preview_notice() is None and ds.tick()["skipped"] is None
    assert not db.one("SELECT 1 x FROM notifications WHERE area='debts'")
    monkeypatch.setattr(config, "TEST_MODE", True)                              # bản thử: không tự chạy, không đẩy thông báo
    day(date(2027, 1, 10))
    assert ds.tick()["skipped"] == "test" and ds.preview_notice() is None and not db.one("SELECT 1 x FROM notifications WHERE area='debts'")
    monkeypatch.setattr(config, "TEST_MODE", False)
    s0 = live._seq[0]
    ds.tick()
    ev = [e for e in list(live._events) if e["seq"] > s0 and e.get("text")]
    assert len(ev) == 1 and ev[0]["area"] == "debtspv" and ev[0]["data"]["link"] == "#debts?tab=cham&v=xem&rid=2027-01-1" and "pv.kt" in ev[0]["notify"]
    # tổng tiền phạt dự kiến cả công ty chỉ tới kế toán / quản lý (người được báo), sale có trang Công nợ không nhận sự kiện
    assert live._visible(ev[0], {"username": "pv.kt", "role": "accountant", "pages": ["debts"]})
    assert not live._visible(ev[0], {"username": "pv.sale.a", "role": "sale", "pages": ["debts"]})
    assert ev[0]["text"].startswith("Đã có danh sách xem trước chấm công nợ Lần 1 · tháng 01/2027 (mốc 15/01): 4 khách dự kiến bị phạt 462.667đ")
    assert "Gửi cho sale" in ev[0]["text"]
    nk = _notifs("pv.kt")
    assert len(nk) == 1 and nk[0]["text"].startswith("Đã có danh sách xem trước") and nk[0]["link"].endswith("v=xem&rid=2027-01-1")
    assert _notifs("pv.sale.a") == [] and _notifs("pv.lead") == []             # không tự báo sale
    day(date(2027, 1, 12))
    assert ds.preview_notice() is None and ds.tick()["skipped"] is None and len(_notifs("pv.kt")) == 1   # một lần mỗi đợt
    assert _pv(login(client, "pv.sale.a"))["locked"] is True                    # chuông kế toán không mở trang cho sale
    kt = login(client, "pv.kt")
    assert _pv(kt)["notice"]["at"].startswith("2027-01-10")
    day(date(2027, 1, 25))                                                      # Lần 2: từ ngày 25
    assert ds.preview_notice() == R2 and len(_notifs("pv.kt")) == 2
    # đợt thử (trước đợt chính thức đầu tiên): không báo
    assert kt.post("/api/debts/score/cfg", json={"start": "2027-03-1"}).status_code == 200
    day(date(2027, 2, 10))
    assert ds.preview_notice() is None and len(_notifs("pv.kt")) == 2


def test_cai_dat_moc_bao_truoc_luu_va_nhat_ky(client, day):
    _seed()
    kt = login(client, "pv.kt")
    g = kt.get("/api/debts/score/cfg").json()
    assert (g["cfg"]["pre1"], g["cfg"]["pre2"], g["default"]["pre1"], g["default"]["pre2"]) == (10, 25, 10, 25)
    for bad in ({"pre1": 16}, {"pre1": 0}, {"pre2": 10}, {"pre2": 32}, {"pre1": ""}, {"pre2": "abc"}, {"pre1": 7.5}):
        r = kt.post("/api/debts/score/cfg", json=bad)
        assert r.status_code == 400 and "xem trước" in r.json()["detail"], bad
    r = kt.post("/api/debts/score/cfg", json={"pre1": "12", "pre2": 28})
    assert r.status_code == 200 and r.json()["recomputed"] == []
    assert [x["key"] for x in r.json()["changes"]] == ["pre1", "pre2"]
    g = kt.get("/api/debts/score/cfg").json()
    assert (g["cfg"]["pre1"], g["cfg"]["pre2"]) == (12, 28)
    assert g["log"][0]["by"] == "Kế toán Xem trước" and g["log"][0]["changes"][0] == {
        "key": "pre1", "label": "Lần 1: lập danh sách xem trước từ ngày", "old": "ngày 10", "new": "ngày 12"}
    assert _pv(kt)["notice_from"] == "2027-01-12" and ds.notice_from("2027-02-2") == date(2027, 2, 28)   # tháng 2: tối đa ngày mốc
    assert ds.preview_notice() is None                                          # 10/01 < ngày 12
    assert login(client, "pv.sale.a").post("/api/debts/score/cfg", json={"pre1": 5}).status_code == 403


# ---------------------------------------------------------------------------
# Kế toán bấm lúc nào cũng được: Tính đợt ngay sau mốc (chưa hết ân hạn); sửa tay sau ân hạn
# ---------------------------------------------------------------------------
def test_tinh_dot_ngay_sau_moc_chua_het_an_han_va_nhap_tu_tinh_lai(client, day):
    _seed()
    kt = login(client, "pv.kt")
    day(date(2027, 1, 18))                                                      # đã qua mốc 15/01, ân hạn tới hết 22/01
    r = kt.post("/api/debts/score/compute", json={"rid": R1})
    assert r.status_code == 200 and r.json()["created"] is True, r.text
    d = kt.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json()
    assert d["status"] == "draft" and d["trial"] is False and d["can_close"] is False and "ân hạn" in d["close_why"]
    assert {r["customer_id"]: r["fine"] for r in d["rows"]}[1] == 186_667
    with db.cursor() as con:                                                    # khách 1 trả 5tr ngày 17/01 (trong ân hạn), lượt đồng bộ
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(1,'TT1','2027-01-17 10:00:00',5000000,1,0)")
        con.execute("UPDATE customers SET debt=15000000 WHERE id=1")
    res = ds.tick(sync_at="2027-01-18T09:30:00")
    assert res["changed"] == [R1] and res["created"] == []
    a = {r["customer_id"]: r for r in kt.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json()["rows"]}[1]
    assert (a["debt_mark"], a["grace_paid"], a["actual"], a["fine"]) == (20_000_000, 5_000_000, 15_000_000, 93_333)


def test_tien_tra_sau_an_han_goi_y_dieu_chinh_tay(client, day):
    """Ân hạn 7 ngày, nhưng kế toán vẫn sửa tay được: khách trả sau ân hạn → CRM gợi ý số (after_pay), kế toán nhập Điều chỉnh (ghi chú) →
    tính lại phạt ngay."""
    _seed()
    kt = login(client, "pv.kt")
    day(date(2027, 1, 23))
    kt.post("/api/debts/score/compute", json={"rid": R1})
    with db.cursor() as con:
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(2,'TT2','2027-01-24 10:00:00',4000000,2,0)")
        con.execute("UPDATE customers SET debt=1000000 WHERE id=2")
        # khách 1: HĐ mới 24/01 (sau mốc) 10tr, chuyển khoản 10tr ngay → tiền trả là cho HĐ mới, không gợi ý trừ vào nợ tại mốc
        _inv(con, 20, 1, "2027-01-24 15:00:00", 10_000_000)
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(3,'TT3','2027-01-24 16:00:00',10000000,1,0)")
        # khách 3: HĐ mới 18/01 (trong ân hạn) 1tr, trả 3tr sau ân hạn → gợi ý 2tr
        _inv(con, 21, 3, "2027-01-18 10:00:00", 1_000_000)
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(4,'TT4','2027-01-24 11:00:00',3000000,3,0)")
    day(date(2027, 1, 25))
    d = kt.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json()
    R = {r["customer_id"]: r for r in d["rows"]}
    b = R[2]
    assert b["after_pay"] == {"pay": 4_000_000, "ret": 0, "last": "2027-01-24", "total": 4_000_000, "new_inv": 0, "new_inv_n": 0,
                              "net": 4_000_000} and b["fine"] == 20_000
    assert (R[1]["after_pay"]["total"], R[1]["after_pay"]["new_inv"], R[1]["after_pay"]["net"]) == (10_000_000, 10_000_000, 0)
    assert (R[3]["after_pay"]["new_inv"], R[3]["after_pay"]["new_inv_n"], R[3]["after_pay"]["net"]) == (1_000_000, 1, 2_000_000)
    assert d["auto_from"] == "2027-01-23"
    sa = login(client, "pv.sale.a")
    assert "after_pay" not in {r["customer_id"]: r for r in sa.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json()["rows"]}[2]
    kt = login(client, "pv.kt")
    assert kt.post("/api/debts/score/edit", json={"rid": R1, "customer_id": 2, "adjust": "4.000.000"}).status_code == 400   # cần ghi chú
    e = kt.post("/api/debts/score/edit", json={"rid": R1, "customer_id": 2, "adjust": "4.000.000",
                                               "adjust_note": "khách CK 24/01 (sau ân hạn), sếp đồng ý trừ"}).json()["row"]
    assert (e["actual"], e["over_amount"], e["fine"], e["fine_auto"], e["status"]) == (1_000_000, 0, 0, 0, "late")


# ---------------------------------------------------------------------------
# Qua mốc, còn ân hạn: sale vẫn đòi nợ tới hạn chót thu ghi trong chuông
# ---------------------------------------------------------------------------
def test_trong_an_han_sale_van_xem_duoc_va_so_khop_dot_that(client, day):
    _seed()
    kt = login(client, "pv.kt")
    assert kt.post("/api/debts/score/preview/send", json={"rid": R1}).status_code == 200   # gửi trước mốc (10/01)
    with db.cursor() as con:
        # khách 1 trả 5tr ngày 16/01 (trong ân hạn); khách 2 mua HĐ mới 2tr ngày 16/01 (sau mốc — không cộng vào nợ, không làm mới hạn)
        con.execute("INSERT INTO cashflow(id,code,trans_date,amount,partner_id,status) VALUES(11,'TT11','2027-01-16 10:00:00',5000000,1,0)")
        con.execute("UPDATE customers SET debt=15000000 WHERE id=1")
        _inv(con, 30, 2, "2027-01-16 11:00:00", 2_000_000)
        con.execute("UPDATE customers SET debt=7000000 WHERE id=2")
    db.set_meta("last_sync", "2027-01-17T08:30:00")
    day(date(2027, 1, 17))
    n_log = db.one("SELECT COUNT(*) n FROM debt_score_log")["n"]
    sa = login(client, "pv.sale.a")
    d = _pv(sa)                                                                 # mặc định: đợt còn ân hạn đã gửi
    assert (d["rid"], d["phase"], d["grace"], d["passed"], d["locked"], d["reached"]) == (R1, "grace", True, False, False, True)
    assert [(x["rid"], x["phase"]) for x in d["choices"]] == [(R1, "grace"), (R2, "before")] and d["can_send"] is False
    R = _rows(d)
    a = R[1]
    assert (a["debt_mark"], a["grace_paid"], a["actual"], a["over_amount"], a["late_days"], a["late_now"], a["fine"], a["need"]) == \
        (20_000_000, 5_000_000, 15_000_000, 5_000_000, 7, None, 93_333, 5_000_000)   # cần thu = phần còn thiếu
    b = R[2]                                                                    # nợ tại mốc 5tr (HĐ mới sau mốc không cộng), hạn vẫn từ HĐ 05/01
    assert (b["debt_mark"], b["last_inv"], b["late_days"], b["fine"], b["need"]) == (5_000_000, "2027-01-05", 3, 20_000, 4_000_000)
    assert "quá hạn tới mốc 7 ngày" in ds._pv_note(a) and "đã trả trong ân hạn 5.000.000đ" in ds._pv_note(a)
    assert d["total"]["fine"] == 93_333 + 20_000 + 56_000 and d["total"]["grace_paid"] == 5_000_000
    assert _pv(sa, rid=R2)["locked"] is True                                    # đợt sau chưa gửi
    assert db.one("SELECT COUNT(*) n FROM debt_score_log")["n"] == n_log and not db.one("SELECT 1 x FROM debt_score_rounds")   # GET không ghi
    # số xem trước = số đợt thật nếu không còn tiền về thêm (kế toán bấm Tính đợt ngay cùng ngày)
    kt = login(client, "pv.kt")
    pv = {cid: (r["fine"], r["actual"], r["status"]) for cid, r in _rows(_pv(kt, rid=R1)).items()}
    assert kt.post("/api/debts/score/compute", json={"rid": R1}).status_code == 200
    real = kt.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json()
    assert {r["customer_id"]: (r["fine"], r["actual"], r["status"]) for r in real["rows"]} == pv
    # kế toán sửa tay ở nháp (khách đưa thêm 5tr tiền mặt) → xem trước áp ngay
    e = kt.post("/api/debts/score/edit", json={"rid": R1, "customer_id": 1, "adjust": "5.000.000", "adjust_note": "khách đưa tiền mặt 17/01"})
    assert e.status_code == 200, e.text
    a = _rows(_pv(login(client, "pv.sale.a")))[1]
    assert (a["adjust"], a["actual"], a["fine"], a["need"], a["status"]) == (5_000_000, 10_000_000, 0, 0, "late")
    # gửi lại trong ân hạn: chữ chuông nói đã qua mốc
    kt = login(client, "pv.kt")
    r = kt.post("/api/debts/score/preview/send", json={"rid": R1})
    assert r.status_code == 200 and r.json()["phase"] == "grace"
    assert _notifs("pv.sale.a")[-1]["text"] == ("Chấm công nợ Lần 1 · tháng 01/2027 (đã qua mốc 15/01): 2 khách của bạn còn dự kiến bị phạt "
                                               "76.000đ — thu trước hết ngày 22/01 để được trừ")
    x = kt.get(f"/api/debts/score/preview/export?rid={R1}")
    assert x.status_code == 200
    ws = load_workbook(BytesIO(x.content))["Chi tiet"]
    head = [ws.cell(2, i).value for i in range(1, ws.max_column + 1)]
    assert "XEM TRƯỚC" in ws.cell(1, 1).value and "đã qua mốc" in ws.cell(1, 1).value
    assert {"Nợ tại mốc", "Đã trả trong ân hạn (tới nay)", "Nợ còn tính"} <= set(head) and "Quá hạn hôm nay (ngày)" not in head
    assert head.index("Dự kiến phạt") < head.index("Nợ tại mốc")
    # hết ân hạn: số ở mục Đợt chấm
    day(date(2027, 1, 23))
    sa = login(client, "pv.sale.a")
    assert _pv(sa)["rid"] == R2 and _pv(sa)["locked"] is True
    p = _pv(sa, rid=R1)
    assert p["passed"] is True and p["rows"] == [] and p["locked"] is False


def test_nguoi_nhan_chuong_theo_dung_ten_sale_cua_tai_khoan(client, day):
    """Tài khoản còn đứng tên sale cũ đã gộp (Cài đặt gộp tên sale — lượt đồng bộ sau mới đổi tên tài khoản): mở trang không thấy khách của
    tên mới → không gửi chuông cho tài khoản đó, chỉ ghi ở danh sách kiểm."""
    _seed()
    add_user("pv.old", role="sale", dept="SALE", sale_name="Sale Cu", display_name="Sale tên cũ")
    db.set_meta("sale_map", json.dumps({"Sale Cu": "Sale B"}))
    kt = login(client, "pv.kt")
    r = kt.post("/api/debts/score/preview/send", json={"rid": R1}).json()
    assert {x["sale"]: x["users"] for x in r["sent"]}["Sale B"] == ["pv.sale.b"] and _notifs("pv.old") == []
    assert _pv(login(client, "pv.old"))["rows"] == []                           # đúng như phạm vi xem
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET active=0 WHERE username='pv.sale.b'")
    noacc = {x["key"]: x for x in _pv(login(client, "pv.kt"))["checks"]}["noacc"]
    assert noacc["level"] == "warn" and noacc["names"] == ["Sale B (tài khoản còn đứng tên cũ đã gộp: Sale Cu — đợi lượt đồng bộ đổi tên)"]


def test_bo_nho_khong_giu_ban_tinh_cu_khi_bi_xoa_giua_chung(client, day, monkeypatch):
    """Kế toán lưu hạn đúng lúc một người khác đang mở trang (đang tính): bản vừa tính (số cũ) không được ghi vào bộ nhớ sau lệnh xoá."""
    _seed()
    orig = ds._pv_compute

    def cham(rid, c, phase=None):
        d = orig(rid, c, phase)
        live.emit("debts")                                                      # đổi hạn / sửa tay xong trong lúc đang tính
        return d
    monkeypatch.setattr(ds, "_pv_compute", cham)
    ds.preview_data(R1)
    assert R1 not in ds._PV
    monkeypatch.setattr(ds, "_pv_compute", orig)
    d = ds.preview_data(R1)
    assert ds._PV[R1][2] is d and ds.preview_data(R1) is d                     # lần sau lấy bộ nhớ


SRC = HTML.read_text(encoding="utf-8")
LINES = SRC.split("\n")


def _dong(dau):
    return next(x for x in LINES if x.startswith(dau))


def _khoi(dau, den):
    a = next(i for i, x in enumerate(LINES) if x.startswith(dau))
    return "\n".join(LINES[a:next(i for i in range(a + 1, len(LINES)) if LINES[i].startswith(den))])


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="Máy chưa cài Node.js")
def test_giao_dien_ghi_chu_loc_va_dieu_chinh_bang_node(tmp_path):
    """Chạy hàm giao diện thật bằng Node: ghi chú theo giai đoạn (trước mốc / đang ân hạn), bộ lọc, dòng "Sau điều chỉnh…" (nợ lẻ, chưa quá
    hạn, hết nợ, không còn vượt hạn mức)."""
    js = "\n".join([_dong("const fmt="), _dong("const dmy="), _dong("const esc="), _dong("const evNoAcc="), _dong("const debtScStL="),
                    _khoi("function debtScParseM(", "// dưới ô tiền"), _dong("const debtScXtLeft="), _dong("const debtScXtDebt="),
                    _khoi("function debtScXtFilter(", "const debtScXtLate="), _khoi("function debtScXtNote(", "// nợ còn tính"),
                    _khoi("function debtScAdjTxt(", "// cửa sổ chi tiết một dòng")]) + """
const state={debtSc:{xt:null,xq:'',xst:'',xsale:'',xids:null}},R={};
const st={fined:'Bị phạt',late:'Quá ngày, còn trong hạn mức',paid:'Đã trả trong ân hạn / hết nợ'};
const row=(o)=>Object.assign({customer_id:1,name:'Khách 1',code:'KH1',sale:'Sale A',status:'fined',fine:10,need:1000,late_days:5,late_now:2,grace_paid:0,adjust:0,
  noreg:0,limit_missing:0,days_missing:0,is_boss:0,warns:[],debt_mark:3000000,actual:3000000,limit_amount:1000000},o);
state.debtSc.xt={phase:'before',statuses:st,rows:[row({}),row({customer_id:2,late_now:-1}),row({customer_id:3,status:'late',fine:0,need:0})]};
R.before=state.debtSc.xt.rows.map(debtScXtNote);
state.debtSc.xst='soon';R.soon=debtScXtFilter().map(r=>r.customer_id);state.debtSc.xst='';R.def=debtScXtFilter().map(r=>r.customer_id);
state.debtSc.xt={phase:'grace',statuses:st,rows:[row({late_now:null,grace_paid:2000000,actual:1000000,debt_mark:3000000}),row({customer_id:2,late_now:null})]};
R.grace=state.debtSc.xt.rows.map(debtScXtNote);state.debtSc.xst='paidg';R.paidg=debtScXtFilter().map(r=>r.customer_id);
R.debt=[debtScXtDebt(state.debtSc.xt.rows[0],true),debtScXtDebt(state.debtSc.xt.rows[0],false)];
R.left=[debtScXtLeft({today:'2027-01-17',grace_end:'2027-01-22'}),debtScXtLeft({today:'2027-01-23',grace_end:'2027-01-22'})];
const d={cfg:{min_debt:100000}},r0={debt_mark:3000000,grace_paid:0,limit_amount:0,late_days:5};
R.adj={empty:debtScAdjTxt(r0,d,''),tiny:debtScAdjTxt(r0,d,'2.900.001'),paid:debtScAdjTxt(r0,d,'3TR'),ok:debtScAdjTxt(Object.assign({},r0,{limit_amount:1000000}),d,'2.000.000'),
  notlate:debtScAdjTxt(Object.assign({},r0,{late_days:0}),d,'1.000.000'),fined:debtScAdjTxt(r0,d,'1.000.000'),neg:debtScAdjTxt(r0,d,'-500.000')};
console.log(JSON.stringify(R));"""
    r = _node(js, tmp_path)
    assert "đang quá hạn hôm nay 2 ngày" in r["before"][0] and "đến mốc sẽ quá hạn 5 ngày" in r["before"][1]
    assert r["soon"] == [2] and r["def"] == [1, 2]
    assert "quá hạn tới mốc 5 ngày" in r["grace"][0] and "đã trả trong ân hạn 2.000.000 đ" in r["grace"][0] and "hôm nay" not in r["grace"][0]
    assert "đã trả" not in r["grace"][1] and r["paidg"] == [1]
    assert ">tại mốc 3.000.000<" in r["debt"][0] and ">đã trả 2.000.000<" in r["debt"][0] and "tại mốc" not in r["debt"][1]
    assert r["left"] == [6, 0]
    A = r["adj"]
    assert A["empty"] == "" and "nợ lẻ (dưới 100.000 đ), không phạt" in A["tiny"] and "hết nợ, không phạt" in A["paid"]
    assert "không còn vượt hạn mức, không phạt" in A["ok"] and "chưa quá hạn, không phạt" in A["notlate"]
    assert "không phạt" not in A["fined"] and "nợ thực tế 2.000.000 đ" in A["fined"] and "nợ thực tế 3.500.000 đ" in A["neg"]


# ---------------------------------------------------------------------------
# Giao diện, trợ lý
# ---------------------------------------------------------------------------
def test_giao_dien_va_tro_ly(client):
    src = HTML.read_text(encoding="utf-8")
    head = src[src.index("function debtScHead("):src.index("function debtScRules(")]
    assert "debtScImport" not in head and "debtScCfg" in head and "debtScLog" in head          # đầu đợt chấm: Tính lại · Quy tắc · Nhật ký
    reg = src[src.index("async function debtScRegLoad("):src.index("function debtScRegTable(")]
    assert "debtScImport" in reg and "mỗi đợt CRM tự tính, không cần nhập file" in reg
    assert "Xem trước đợt sắp chấm" in src and "v=xem" in src and "Gửi cho sale" in src and "✎ Sửa" in src
    assert "Khách đã trả thêm / tiền chưa lên KiotViet (kể cả trả sau ân hạn)" in src
    import re
    cfgf = src[src.index("async function debtScCfg("):src.index("// Xem trước nhập hạn nợ: khớp theo Mã KH")]
    assert "pre1:n('#dcPre1'),pre2:n('#dcPre2')" in cfgf                       # ô ngày báo trước không trùng id ô % bậc phạt (dcP0, dcP1…)
    ids = re.findall(r'id="(dc[A-Za-z0-9]+)"', cfgf)
    assert len(ids) == len(set(ids)) and not {"dcP1", "dcP2"} & set(ids)
    v = ai_view.VIEWS["xem_truoc_cham_cong_no"]
    assert v[0] == "/api/debts/score/preview" and v[2] == ["rid", "sale"] and "xem_truoc_cham_cong_no" not in ai_view.INTERNAL
    assert "Xem trước đợt sắp chấm" in ai_view.SO_TAY
    assert "/api/debts/score/preview/compute" in live.SKIP
    # sổ tay không ghi cứng số ngày ân hạn (kế toán đổi ở ⚙)
    assert "+ 7 ngày ân hạn" not in ai_view.SO_TAY and "ân hạn 7 ngày" not in ai_view.SO_TAY and "grace_days" in ai_view.SO_TAY
    # chuông xem trước: khu vực live riêng, chỉ người được báo nhận; link / biểu tượng như notify.AREA_LINK
    from app import notify
    assert live.AREA_WHO["debtspv"]({"role": "admin", "perms": ["manage"]}) is False and notify.AREA_LINK["debtspv"] == "#debts?tab=cham&v=xem"
    assert "debtspv:'#debts?tab=cham&v=xem'" in next(x for x in src.split("\n") if x.startswith("const UX_LINK="))
    assert "debtspv:'card'" in next(x for x in src.split("\n") if x.startswith("const UX_ICO="))
    # đầu xem trước: sau khi gửi thì nút ghi "Gửi lại cho sale"; chữ nháp của Đợt chấm không dùng "xem trước" (trùng tên mục mới)
    xh = src[src.index("function debtScXtHead("):src.index("function debtScXtDraw(")]
    assert "d.sent?'Gửi lại cho sale':'Gửi cho sale'" in xh
    assert "Sale xem được số nháp của mình" in head and "Sale xem trước số của mình" not in src
    # bảng xem trước: Dự kiến phạt + Cần thu tối thiểu ngay sau Khách / Sale (laptop 1366px không phải kéo ngang)
    xd = src[src.index("function debtScXtDraw("):src.index("function debtScXtChk(")]
    assert xd.index("['Dự kiến phạt'") < xd.index("['Cần thu tối thiểu'") < xd.index("['Nợ hiện tại'") < xd.index("['Hạn mức'")
    assert "dsx-tiles" in xd and "dsx-ddl" in xd and "@media (max-width:600px){.dsx-wide{display:none}.dsx-narrow{display:block}" in src
    assert "dsx-narrow" in src[src.index("function debtScXtSales("):src.index("function debtScXtFilter(")]
    assert "dsx-narrow" in src[src.index("async function debtScXtSend("):src.index("// nút “Nhập hạn nợ & hạn mức từ sheet”")]
    # thẻ trên điện thoại: nhãn dài xuống dòng, không tràn mép thẻ
    assert ".dsc-card .tag{white-space:normal;max-width:100%}" in src and ".dsc-card .tag.warn{white-space:nowrap}" not in src
    # gợi ý tiền trả sau ân hạn: không ghi đè lặng lẽ, nói rõ có thể là tiền trả HĐ mới
    rw = src[src.index("function debtScRow("):src.index("async function debtScSave(")]
    assert "adj.value=fmt(ap.total)" not in rw and "Thay bằng" in rw and "Cộng thêm" in rw and "tiền trả có thể là cho HĐ mới" in rw
    assert "debtScAdjTxt(r,d,adj.value)" in rw


# ---------------------------------------------------------------------------
# Kế toán sửa số ngày quá hạn tới mốc ngay ở Xem trước (người dùng chốt 31/12/2026) — cả khi đợt CHƯA có bản nháp
# ---------------------------------------------------------------------------
def test_sua_so_ngay_qua_han_o_xem_truoc_khi_chua_co_nhap(client, day):
    """Trước mốc (chưa có bản nháp): kế toán sửa số ngày quá hạn tới mốc → lưu theo đợt (debt_score_edits), xem trước áp ngay (quá hạn hôm nay
    = số sửa tay − số ngày còn tới mốc), sale thấy sau khi kế toán gửi; qua mốc (còn ân hạn) xem trước vẫn áp, Tính đợt ngay → nháp tự áp;
    sửa tiếp khi đã có nháp thì vào nháp. Khách không có trong xem trước → 404; phần sửa khác vẫn cần nháp; đợt chưa mở xem trước → 409."""
    _seed()
    kt = login(client, "pv.kt")
    why = "HĐ 20/12 còn nợ — tính từ HĐ cũ nhất"
    E = lambda **b: kt.post("/api/debts/score/edit", json={"rid": R1, **b})       # noqa: E731
    assert E(customer_id=1, late_set=20).status_code == 400                         # thiếu lý do
    assert E(customer_id=1, late_set=-3, late_note=why).status_code == 400
    assert E(customer_id=1, late_set="abc", late_note=why).status_code == 400
    assert E(customer_id=1, adjust="1TR", adjust_note="khách CK chưa lên").status_code == 404   # phần sửa khác: đợt chưa tính
    assert E(customer_id=8, late_set=5, late_note=why).status_code == 404           # sale ngoài diện chấm: không có trong xem trước
    assert E(customer_id=99, late_set=5, late_note=why).status_code == 404
    r = kt.post("/api/debts/score/edit", json={"rid": "2027-03-1", "customer_id": 1, "late_set": 5, "late_note": why})
    assert r.status_code == 409 and "chưa mở xem trước" in r.json()["detail"]
    assert login(client, "pv.sale.a").post("/api/debts/score/edit", json={"rid": R1, "customer_id": 1, "late_set": 5,
                                                                           "late_note": why}).status_code == 403
    kt = login(client, "pv.kt")
    d0 = _pv(kt)
    r = E(customer_id=1, late_set="20", late_note=why)
    assert r.status_code == 200, r.text
    a = r.json()["row"]                                                             # 10tr × 15% ÷ 30 × 20; hôm nay 20 − 5 ngày còn tới mốc
    assert (a["late_days"], a["late_auto"], a["late_manual"], a["late_now"], a["tier"], a["fine"]) == (20, 7, 1, 15, "p15", 1_000_000)
    assert not db.one("SELECT 1 x FROM debt_score_rounds")                         # không tạo đợt — chỉ ghi phần sửa theo đợt
    assert json.loads(db.one("SELECT data FROM debt_score_edits WHERE rid=? AND customer_id=1", (R1,))["data"]) == {"late_set": 20, "late_note": why}
    d = _pv(kt)
    R = _rows(d)
    assert (R[1]["late_days"], R[1]["late_auto"], R[1]["late_now"], R[1]["fine"], R[1]["need"], R[1]["due_d"]) == \
        (20, 7, 15, 1_000_000, 10_000_000, "2027-01-08")
    assert d["total"]["fine"] == d0["total"]["fine"] - 186_667 + 1_000_000 and d["cfg"]["tiers"] == ds.cfg()["tiers"]
    assert "kế toán sửa số ngày quá hạn (CRM tính 7 ngày)" in ds._pv_note(R[1])
    # 0 = coi như chưa quá hạn: vượt hạn mức nhưng không phạt, không còn "cần thu"
    z = E(customer_id=2, late_set=0, late_note="đã hẹn trả 20/01, sếp duyệt").json()["row"]
    assert (z["late_days"], z["late_auto"], z["late_now"], z["status"], z["fine"], z["need"]) == (0, 3, -5, "over", 0, 0)
    log = kt.get(f"/api/debts/score/log?rid={R1}").json()["rows"]
    pe = [x for x in log if x["action"] == "edit" and x["customer_id"] == 1]
    assert len(pe) == 1 and pe[0]["note"] == "Sửa ở Xem trước (đợt chưa có bản nháp)"
    assert (pe[0]["data"]["before"], pe[0]["data"]["after"], pe[0]["data"]["late_auto"], pe[0]["data"]["fine_before"], pe[0]["data"]["fine_after"]) == \
        ({}, {"late_set": 20, "late_note": why}, 7, 186_667, 1_000_000)
    # Excel xem trước: số sửa tay + số CRM tính; lý do ở bản kế toán xuất
    ws = load_workbook(BytesIO(kt.get(f"/api/debts/score/preview/export?rid={R1}").content))["Chi tiet"]
    head = [ws.cell(2, i).value for i in range(1, ws.max_column + 1)]
    row = {ws.cell(i, 1).value: i for i in range(3, ws.max_row + 1)}
    L, LA, N = head.index("Quá hạn tới mốc (ngày)") + 1, head.index("Quá hạn tới mốc CRM tính (khi kế toán sửa)") + 1, head.index("Ghi chú / nhãn") + 1
    assert (ws.cell(row["KH1"], L).value, ws.cell(row["KH1"], LA).value, ws.cell(row["KH2"], LA).value, ws.cell(row["KH3"], LA).value) == \
        (20, 7, 3, None)
    assert "kế toán sửa số ngày quá hạn (CRM tính 7 ngày)" in ws.cell(row["KH1"], N).value and why in ws.cell(row["KH1"], N).value
    # gửi cho sale: sale thấy số đã sửa (không thấy lý do ở ghi chú)
    assert kt.post("/api/debts/score/preview/send", json={"rid": R1}).status_code == 200
    S = _rows(_pv(login(client, "pv.sale.a")))
    assert (S[1]["late_days"], S[1]["late_manual"], S[1]["late_auto"], S[1]["fine"], S[2]["fine"]) == (20, 1, 7, 1_000_000, 0)
    # qua mốc, còn ân hạn, chưa có nháp: xem trước (nợ tại mốc) vẫn áp
    day(date(2027, 1, 17))
    kt = login(client, "pv.kt")
    R = _rows(_pv(kt, rid=R1))
    assert (R[1]["late_days"], R[1]["late_auto"], R[1]["late_now"], R[1]["fine"]) == (20, 7, None, 1_000_000)
    # Tính đợt ngay → nháp tự áp phần sửa
    assert kt.post("/api/debts/score/compute", json={"rid": R1}).json()["created"] is True
    D = _rows(kt.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json())
    assert (D[1]["late_days"], D[1]["late_auto"], D[1]["late_manual"], D[1]["fine"], D[1]["manual"]) == (20, 7, 1, 1_000_000, 1)
    assert (D[2]["late_days"], D[2]["status"], D[2]["fine"]) == (0, "over", 0)
    # đã có nháp: sửa từ cửa sổ xem trước đi vào nháp (dòng, tổng) — để trống = về số CRM
    r = E(customer_id=1, late_set="", late_note="")
    assert r.status_code == 200 and (r.json()["row"]["late_days"], r.json()["row"]["fine"]) == (7, 186_667)
    D = _rows(kt.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json())
    assert "late_manual" not in D[1] and D[1]["fine"] == 186_667 and _rows(_pv(kt, rid=R1))[1]["fine"] == 186_667


def test_sua_so_ngay_qua_han_het_an_han_chua_co_nhap_bao_tinh_dot_truoc(client, day):
    _seed()
    day(date(2027, 1, 23))
    kt = login(client, "pv.kt")
    r = kt.post("/api/debts/score/edit", json={"rid": R1, "customer_id": 1, "late_set": 5, "late_note": "đối chiếu với khách"})
    assert r.status_code == 409 and "Tính đợt ngay" in r.json()["detail"] and not db.one("SELECT 1 x FROM debt_score_edits")


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="Máy chưa cài Node.js")
def test_giao_dien_sua_so_ngay_qua_han_bang_node(client, day, tmp_path):
    """Chạy hàm giao diện thật bằng Node với dữ liệu thật của máy chủ: hai cửa sổ khách (Xem trước + Đợt chấm) có ô số ngày quá hạn tới mốc +
    lý do và nút "Tính từ HĐ cũ nhất"; gõ số là thấy bậc % / tiền phạt khớp máy chủ; một nút Lưu chỉ gửi phần đã đổi (/edit cho số ngày,
    /term cho hạn); dấu ✎ ở bảng / thẻ / công thức khi kế toán sửa."""
    _seed()
    kt = login(client, "pv.kt")
    xt = _pv(kt)                                                                    # Xem trước (trước mốc, đợt chưa có nháp)
    day(date(2027, 1, 17))
    kt.post("/api/debts/score/compute", json={"rid": R1})
    dot = kt.get(f"/api/debts/score?rid={R1}&_={time.time_ns()}").json()          # Đợt chấm (nháp)
    c = ds.cfg()
    b1 = _rows(xt)[1]
    ns = (1, 3, 6, 15, 16, 30, 31, 45)
    exp = {str(n): f"{ds._finish(b1, {'late_set': n}, c, {})['fine']:,}".replace(",", ".") + " đ" for n in ns}
    js = "\n".join([_dong("const fmt="), _dong("const dmy="), _dong("const esc="), _dong("const debtScStL="), _dong("const debtScTag="),
                    _dong("const DEBT_SC_LMAX="), _khoi("function debtScParseM(", "// dưới ô tiền"), _dong("const debtScLateA="),
                    _dong("const debtScLateEd="), _dong("const debtScLateM="), _dong("const debtScLate="), _dong("const debtScXtLate="),
                    _khoi("function debtScCalc(", "// ô “số ngày quá hạn"), _khoi("function debtScLateCalc(", "// gõ số Điều chỉnh"),
                    _khoi("function debtScAdjTxt(", "// cửa sổ chi tiết một dòng"), _khoi("function debtScRow(", "// một nút Lưu: chỉ gửi phần đã đổi"),
                    _khoi("async function debtScSave(", "async function debtScCfg("), _khoi("function debtScXtRow(", "function debtScXtCompute(")])
    js += f"\nconst XT={json.dumps(xt, ensure_ascii=False)},DOT={json.dumps(dot, ensure_ascii=False)},NS={json.dumps([str(n) for n in ns])};\n" + r"""
const EL={},CALLS=[],TOASTS=[];let HTML='';
const mk=()=>({value:'',checked:false,style:{},innerHTML:'',textContent:'',_ev:{},addEventListener(t,f){(this._ev[t]=this._ev[t]||[]).push(f)},
  fire(t){(this._ev[t]||[]).forEach(f=>f())},focus(){},scrollIntoView(){},dispatchEvent(){}});
const $=s=>EL[s]||(EL[s]=mk());
const unq=v=>v.replace(/&quot;/g,'"').replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&');
function evModal(h){HTML=h;for(const k in EL)delete EL[k];for(const m of h.matchAll(/<input class="f" id="([^"]+)" value="([^"]*)"/g))$('#'+m[1]).value=unq(m[2])}
const closeModal=()=>{},toast=(m,k)=>TOASTS.push([m,k||'']),debtScMHint=()=>{},debtScRefresh=async()=>{};
async function evRun(b,f){await f()}
async function api(u,o){CALLS.push([u,o&&o.body]);return u.endsWith('/edit')?{ok:true,row:{fine:1}}:{ok:true}}
const state={debtSc:{xt:XT,d:DOT}},R={};
const r1=XT.rows.find(r=>r.customer_id===1);
R.calc=Object.fromEntries(NS.map(n=>[n,debtScLateCalc(r1,XT.cfg,+n)]));R.zero=debtScLateCalc(r1,XT.cfg,0);
R.txt={empty:debtScLateTxt(r1,XT.cfg,'',false),bad:debtScLateTxt(r1,XT.cfg,'-2',false),big:debtScLateTxt(r1,XT.cfg,'3651',false),dirty:debtScLateTxt(r1,XT.cfg,'20',true)};
R.old=debtScLateOld(r1);R.old7=debtScLateOld(XT.rows.find(r=>r.customer_id===2));
// cửa sổ Xem trước: gõ số → thấy tiền phạt; nút Tính từ HĐ cũ nhất; một nút Lưu
const run=async(f)=>{CALLS.length=0;TOASTS.length=0;f();await $('#dxSave').onclick();return {calls:JSON.parse(JSON.stringify(CALLS)),toasts:TOASTS.slice()}};
debtScXtRow(1);R.xtHtml=HTML;$('#dxLD').value='16';$('#dxLD').fire('input');R.xtLive=$('#dxLR').innerHTML;
$('#dxLO').onclick();R.xtOld=[$('#dxLD').value,$('#dxLN').value];
R.xt={};
debtScXtRow(1);R.xt.none=await run(()=>{});
debtScXtRow(1);R.xt.noWhy=await run(()=>{$('#dxLD').value='20'});
debtScXtRow(1);R.xt.bad=await run(()=>{$('#dxLD').value='4000';$('#dxLN').value='abc'});
debtScXtRow(1);R.xt.days=await run(()=>{$('#dxLD').value='20';$('#dxLN').value='HĐ cũ còn nợ'});
debtScXtRow(1);R.xt.term=await run(()=>{$('#dxTD').value='15'});
debtScXtRow(1);R.xt.both=await run(()=>{$('#dxLD').value='0';$('#dxLN').value='sếp duyệt';$('#dxTL').value='30TR'});
const ed=Object.assign({},r1,{late_days:20,late_auto:7,late_manual:1,edit:{late_set:20,late_note:'HĐ cũ còn nợ',by_name:'Kế toán',at:'2027-01-10T09:00:00'}});
state.debtSc.xt=Object.assign({},XT,{rows:[ed]});debtScXtRow(1);R.xtEdHtml=HTML;R.xt.clear=await run(()=>{$('#dxLD').value=''});
state.debtSc.xt=XT;
// ✎ ở bảng / thẻ / công thức
R.led={xt:debtScXtLate(ed),xt0:debtScXtLate(r1),dot:debtScLate(ed),dot0:debtScLate(r1),calc:debtScCalc(Object.assign({},DOT.rows.find(r=>r.customer_id===1),{late_days:20,late_auto:7,late_manual:1}))};
// cửa sổ Đợt chấm: ô số ngày + lý do trong lưới sửa tay, Lưu gửi /edit có late_set / late_note
const runD=async(f)=>{CALLS.length=0;TOASTS.length=0;debtScRow(1,0);f();await $('#deSave').onclick();return {calls:JSON.parse(JSON.stringify(CALLS)),toasts:TOASTS.slice()}};
debtScRow(1,0);R.dotHtml=HTML;$('#deLate').value='31';$('#deLate').fire('input');R.dotLive=$('#deLateR').innerHTML;
$('#deAdj').value='1.000.000';$('#deAdj').fire('input');R.dotDirty=$('#deLateR').innerHTML;
R.dot={days:await runD(()=>{$('#deLate').value='16';$('#deLateN').value='lý do A'}),noWhy:await runD(()=>{$('#deLate').value='16'}),none:await runD(()=>{})};
console.log(JSON.stringify(R));"""
    r = _node(js, tmp_path)
    assert set(r["calc"]) == set(exp) and all(exp[k] in r["calc"][k] for k in exp), (r["calc"], exp)   # khớp tiền máy chủ tính
    assert "15%" in r["calc"]["16"] and "Mục 6.2" in r["calc"]["31"] and "chưa quá hạn — không phạt" == r["zero"]
    T = r["txt"]
    assert "theo CRM: 7 ngày" in T["empty"] and "từ 0 đến 3650" in T["bad"] and "từ 0 đến 3650" in T["big"] and "CRM tính lại tiền phạt khi Lưu" in T["dirty"]
    assert r["old"]["x"] == 19 and "26 ngày tới mốc − 7 ngày được nợ = 19 ngày" in r["old"]["note"] and r["old7"] is None
    # Xem trước: mục mới + một nút Lưu (không còn "Lưu hạn")
    h = r["xtHtml"]
    assert 'id="dxLD"' in h and 'id="dxLN"' in h and "Sửa số ngày quá hạn (chỉ Lần 1 · tháng 01/2027)" in h and 'id="dxSave"' in h
    assert "Tính từ HĐ cũ nhất → 19 ngày" in h and "Lưu hạn" not in h and "trống = theo CRM (7 ngày)" in h
    assert "800.000 đ" in r["xtLive"] and r["xtOld"][0] == "19" and "HĐ cũ nhất" in r["xtOld"][1]
    X = r["xt"]
    assert X["none"]["calls"] == [] and X["none"]["toasts"][0][0] == "Chưa có gì thay đổi"
    assert X["noWhy"]["calls"] == [] and X["noWhy"]["toasts"] == [["Sửa số ngày quá hạn cần ghi lý do", "err"]]
    assert X["bad"]["calls"] == [] and X["bad"]["toasts"][0][1] == "err"
    assert X["days"]["calls"] == [["/debts/score/edit", {"rid": R1, "customer_id": 1, "late_set": "20", "late_note": "HĐ cũ còn nợ"}]]
    assert X["term"]["calls"] == [["/debts/score/term", {"customer_id": 1, "pen_days": "15"}]]
    assert X["both"]["calls"] == [["/debts/score/edit", {"rid": R1, "customer_id": 1, "late_set": "0", "late_note": "sếp duyệt"}],
                                  ["/debts/score/term", {"customer_id": 1, "limit": "30TR"}]]
    assert 'value="20"' in r["xtEdHtml"] and "Sửa lần cuối: Kế toán" in r["xtEdHtml"]
    assert X["clear"]["calls"] == [["/debts/score/edit", {"rid": R1, "customer_id": 1, "late_set": "", "late_note": ""}]]
    assert "theo CRM" in X["clear"]["toasts"][-1][0]
    L = r["led"]
    assert 'class="dsc-led"' in L["xt"] and "Kế toán sửa — CRM tính 7 ngày" in L["xt"] and "dsc-led" not in L["xt0"]
    assert 'class="dsc-led"' in L["dot"] and "dsc-led" not in L["dot0"] and "✎ Số ngày quá hạn kế toán sửa: <b>20 ngày</b> · CRM tính 7 ngày" in L["calc"]
    # Đợt chấm: ô mới trong lưới sửa tay, gõ số thấy tiền phạt, đang sửa phần khác thì để máy chủ tính
    h = r["dotHtml"]
    assert 'id="deLate"' in h and 'id="deLateN"' in h and "Số ngày quá hạn tới mốc (sửa tay)" in h and "Tính từ HĐ cũ nhất → 19 ngày" in h
    assert "Mục 6.2" in r["dotLive"] and "1.000.000 đ" in r["dotLive"] and "CRM tính lại tiền phạt khi Lưu" in r["dotDirty"]
    D = r["dot"]
    assert len(D["days"]["calls"]) == 1 and D["days"]["calls"][0][0] == "/debts/score/edit"
    body = D["days"]["calls"][0][1]
    assert (body["rid"], body["customer_id"], body["late_set"], body["late_note"], body["adjust"], body["exempt"]) == (R1, 1, "16", "lý do A", "", "")
    assert D["noWhy"]["calls"] == [] and D["noWhy"]["toasts"] == [["Sửa số ngày quá hạn cần ghi lý do", "err"]]
    assert D["none"]["calls"] == [] and D["none"]["toasts"][0][0] == "Chưa có gì thay đổi"


def test_so_ngay_qua_han_hang_so_nhan_va_so_tay():
    """Giới hạn số ngày ở giao diện khớp máy chủ; nhãn nhật ký; nút Lưu cũ "Lưu hạn" của cửa sổ Xem trước đã thay bằng một nút Lưu; trợ lý
    biết cách sửa số ngày quá hạn (sổ tay + mô tả trường của hai trang)."""
    import re
    assert re.search(r"const DEBT_SC_LMAX=(\d+);", SRC).group(1) == str(ds.LATE_MAX)
    assert "late_set:'Số ngày quá hạn (sửa tay)'" in SRC and "late_note:'Lý do sửa số ngày quá hạn'" in SRC
    assert "dxTS" not in SRC and "'0 (coi như chưa quá hạn)'" in SRC
    assert set(ds.KEEP0) == {"fine_set", "late_set"} and {"late_set", "late_note"} <= set(ds.EDIT_KEYS)
    so_tay = ai_view.SO_TAY
    assert "Sửa số ngày quá hạn tới mốc" in so_tay and "0 = coi như chưa quá hạn" in so_tay and "Tính từ HĐ cũ nhất" in so_tay
    for k in ("cham_cong_no", "xem_truoc_cham_cong_no"):
        assert "late_manual" in ai_view.VIEWS[k][1] and "late_auto" in ai_view.VIEWS[k][1], k
