"""Ví dụ đầy đủ một tháng của thiết kế KPI sale (dành cho BA): team Nam — Leader A (trưởng nhóm), Sale B, Sale C — tháng 01/2027
theo quy tắc mới, doanh số tính "như kế toán" (khách sale theo người bán trên hoá đơn, khách sếp theo sale phụ trách).

Bài 1 kiểm từng con số của ví dụ: to-do đã báo chưa chấm (chờ soát 48 giờ rồi tự tính, người chấm chấm đè), ngày lễ / ngày nghỉ
phép, công nợ, doanh số = cột TỔNG Bảng doanh số, KH mới / KH có mua, Hỗ trợ khách chờ duyệt chi phí, banner, trưởng nhóm không chấm
to-do (trọng số chia lại), KPI trưởng nhóm / KPI team; danh sách kiểm tra trước khi chốt; chốt tháng → dữ liệu đổi sau khi chốt
(khách sếp chuyển sale, KiotViet huỷ đơn, chấm to-do muộn, trần tháng sau, sửa chỉ tiêu) không làm đổi số; mở lại phải ghi lý do
và tính lại theo dữ liệu hiện tại.
Bài 2 tính cùng dữ liệu theo cách cũ (cột "Cách cũ" của ví dụ). Bài 3: tháng đầu tiên chốt (12/2026) theo cách cũ — to-do từ
21/12/2026 (kpi_score.TODO_CRM_FROM) tự tính như 01/2027.
Tên giả, dữ liệu giả."""
import json
from datetime import date, datetime, timedelta

from app import db, kpi_close, kpi_score, kpi_total, reports, todo
from conftest import add_person, add_user, login

K = {i["k"]: i.get("kpi") for i in todo.DEFAULT_ITEMS}              # 15 việc mỗi ngày: 13 "List", Trả lời KH, Làm việc nhóm
LIST = [i["k"] for i in todo.DEFAULT_ITEMS if (i.get("group") or "list") == "list"]
LOW = {"add_zl": 6, "grp_content": 30}                                # 2 việc dưới KPI: Kết bạn Zalo 6/10, Nhóm content 30/50
W = {"rev": 30, "new": 5, "buy": 5, "debt": 15, "reply": 10, "teamwork": 5, "list": 10,
     "pos_store": 5, "pos_gift": 5, "pos_office": 5, "banner": 5}
TG = {"pos_store": 4, "pos_gift": 2, "pos_office": 1, "banner": 3}
JAN = [d.isoformat() for d in (date(2027, 1, 1) + timedelta(days=i) for i in range(31)) if d.weekday() != 6 and d.day != 1]
SPECIAL = {"2027-01-09", "2027-01-14", "2027-01-18", "2027-01-19", "2027-01-23", "2027-01-27", "2027-01-30"}
NORMAL = [d for d in JAN if d not in SPECIAL]                         # 18 ngày B báo đủ, đã chấm 12/13 việc List ĐẠT
INS = """INSERT INTO todo_checks(d,sale,item,status,value,note,proof,reviewed_by,reviewed_at,updated,updated_by)
         VALUES(?,?,?,?,?,'','[]',?,?,?,?)"""


def _as(client, user):
    return login(client, user, "admin-test" if user == "admin" else "secret123")


def _bao(con, sale, d, at, st=lambda k: "sent", items=None, values=None):
    """sale báo các việc ngày d lúc at (số đã làm = đúng KPI của việc, trừ values); st(k): kết quả người chấm ('sent' = chưa chấm)."""
    values = values or {}
    for k in items or K:
        s = st(k)
        rv = ("lead.ka", d + "T20:00") if s != "sent" else (None, None)
        con.execute(INS, (d, sale, k, s, values.get(k, K[k]), *rv, at, sale))


def _seed():
    add_user("kt.a", role="accountant", dept="KT", display_name="Kế toán A")
    add_user("lead.ka", role="lead", dept="SALE", sale_name="Leader A", display_name="Leader A")
    add_user("sale.kb", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("sale.kc", role="sale", dept="SALE", sale_name="Sale C", display_name="Sale C")
    pid = add_person("Người B", username="sale.kb", dept="SALE")         # Bảng công nối với tài khoản Sale B
    db.set_meta("report_basis", "accounting")
    hist = [f"{2025 + (5 + i) // 12}-{(5 + i) % 12 + 1:02d}-10" for i in range(19)]     # 06/2025 … 12/2026: CRM có lịch sử hoá đơn
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader A','Nam',1),('Sale B','Nam',1),('Sale C','Nam',1)")
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-01','Tết Dương lịch')")
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,'2027-01-14','P')", (pid,))     # B nghỉ phép cả ngày 14/01

        def cust(cid, sale, created, boss=0):
            con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date,is_boss) VALUES(?,?,?,1,?,?,?)",
                        (cid, f"KH{cid}", f"Khách {cid}", sale, created + " 09:00:00", boss))

        def inv(cid, d, amount, seller):
            return con.execute("INSERT INTO invoices(code,customer_id,purchase_date,status,total,sold_by_name) VALUES(?,?,?,1,?,?)",
                               (f"HD{cid}-{d}", cid, d + " 10:00:00", amount, seller)).lastrowid

        regular = [(101 + i, "Sale B") for i in range(19)] + [(201 + i, "Sale C") for i in range(12)] + \
                  [(301 + i, "Leader A") for i in range(24)]
        for n, (cid, s) in enumerate(regular):                           # khách quen: đã mua trước tháng 1
            cust(cid, s, "2025-05-01")
            inv(cid, hist[n % 19], 1e6, s)
        cust(401, "Sale B", "2027-01-05")                                # KH-A1: thẻ tạo 05/01, mua lần đầu 08/01
        cust(402, "Sale B", "2026-12-20")                                # KH-A2: thẻ tạo 20/12, mua lần đầu 12/01
        cust(403, "Sale B", "2026-12-10")                                # KH-A3: quà 0đ 18/12, mua có tiền lần đầu 15/01
        cust(404, "Sale B", "2027-01-10")                                # KH-A4: chỉ có hoá đơn quà 0đ
        cust(405, "Sale B", "2027-01-18")                                # KH-A5, KH-A6: thẻ tạo trong tháng, chưa mua
        cust(406, "Sale B", "2027-01-22")
        cust(407, "Sale B", "2023-03-15")                                # KH-A7: thẻ tạo trước khi CRM có lịch sử hoá đơn
        cust(408, "Sale B", "2025-05-01")                                # KH-A8: khách của B, Sale C lên đơn ngày B nghỉ
        cust(409, "Sale B", "2025-05-01", boss=1)                        # KH-S1: khách sếp, B phụ trách
        for cid, created in ((501, "2026-12-15"), (502, "2027-01-07")):  # khách mới của Sale C
            cust(cid, "Sale C", created)
        for cid, created in ((601, "2027-01-02"), (602, "2027-01-04"), (603, "2027-01-11")):   # khách mới của Leader A
            cust(cid, "Leader A", created)
        inv(408, "2026-11-10", 1e6, "Sale B")
        inv(409, "2026-11-12", 5e6, "Sale B")
        inv(403, "2026-12-18", 0, "Sale B")                              # quà 0đ không tính là đã mua
        # ---- tháng 01/2027 ----
        days18 = [2, 4, 5, 6, 7, 8, 9, 11, 12, 13, 15, 16, 18, 19, 20, 21, 22, 25]
        b_inv = {cid: inv(cid, f"2027-01-{d:02d}", 8e6, "Sale B") for cid, d in zip(range(101, 119), days18)}   # 18 × 8tr
        inv(119, "2027-01-05", 2e6, "Sale B")
        canc = inv(119, "2027-01-28", 2e6, "Sale B")                     # 19 khách quen: 148tr
        inv(401, "2027-01-08", 6e6, "Sale B")
        inv(402, "2027-01-12", 4e6, "Sale B")
        inv(403, "2027-01-15", 3e6, "Sale B")
        inv(404, "2027-01-11", 0, "Sale B")
        inv(407, "2027-01-20", 5e6, "Sale B")
        inv(None, "2027-01-07", 2e6, "Sale B")                           # khách lẻ (không có thẻ) B bán
        inv(408, "2027-01-14", 7e6, "Sale C")                            # KH-A8: tính cho Sale C
        s1 = inv(409, "2027-01-05", 20e6, "Kế toán bán hàng")            # khách sếp: tính cho sale phụ trách (B)
        inv(None, "2027-01-16", 1.5e6, "Kế toán bán hàng")               # doanh số chưa về sale nào
        for cid, d in zip(range(201, 213), range(2, 14)):
            inv(cid, f"2027-01-{d:02d}", 7e6, "Sale C")                  # Sale C: 12 khách quen × 7tr
        inv(501, "2027-01-09", 8e6, "Sale C")
        inv(502, "2027-01-21", 6.75e6, "Sale C")
        for cid in range(301, 325):
            inv(cid, f"2027-01-{2 + (cid - 301):02d}", 10e6, "Leader A")    # Leader A: 24 khách quen × 10tr
        for cid, d in ((601, "2027-01-06"), (602, "2027-01-13"), (603, "2027-01-27")):
            inv(cid, d, 10e6, "Leader A")
        con.execute("INSERT INTO returns(code,return_date,invoice_id,customer_id,total) VALUES('TH1','2027-01-26 10:00:00',?,409,4e6)", (s1,))
        con.execute("INSERT INTO returns(code,return_date,invoice_id,customer_id,total) VALUES('TH2','2027-01-27 10:00:00',?,101,2e6)",
                    (b_inv[101],))                                       # hàng trả khách sale: không trừ (như Bảng doanh số)
        # ---- công nợ chốt mỗi ngày (vòng nền chạy cả ngày lễ, bỏ Chủ nhật) ----
        for s, owing in (("Sale B", 12), ("Sale C", 10), ("Leader A", 50)):
            con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES('2027-01-01',?,?,?,'[]','2027-01-01T20:00')",
                        (s, owing, 0 if s == "Sale B" else 1))
            for i, d in enumerate(JAN):                                  # B: 15 ngày 1 khách quá hạn (11/12), 10 ngày không ai
                over = (1 if i < 15 else 0) if s == "Sale B" else 1
                con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES(?,?,?,?,'[]',?)", (d, s, owing, over, d + "T20:00"))
        # ---- Hỗ trợ khách + đề xuất duyệt chi phí ----
        for rid, st in ((1, "approved"), (2, "approved"), (3, "approved"), (4, "rejected"), (5, "approved"), (6, "pending")):
            con.execute("INSERT INTO rq_requests(id,code,grp,title,status,created_by) VALUES(?,?,'ho_tro_khach','Chi phí hỗ trợ khách',?,'sale.kb')",
                        (rid, f"DX{rid}", st))
        for kind, d, owner, rq in (("store", "2027-01-06", "Sale B", 1), ("store", "2027-01-13", "Sale B", 2),
                                   ("store", "2027-01-20", "Sale B", 3),      # 3 lần có chi phí, đã duyệt đủ 2 bước
                                   ("store", "2027-01-21", "Sale B", None),   # Leader A ghi giúp, không chi phí
                                   ("store", "2027-01-28", "Sale B", 4),      # sếp từ chối chi phí: không tính
                                   ("gift", "2027-01-12", "Sale B", 5), ("gift", "2027-01-25", "Sale B", 6),   # 25/01 chờ sếp duyệt
                                   ("store", "2027-01-08", "Sale C", None), ("store", "2027-01-19", "Sale C", None),
                                   ("gift", "2027-01-15", "Sale C", None),
                                   ("store", "2027-01-05", "Leader A", None), ("store", "2027-01-12", "Leader A", None),
                                   ("store", "2027-01-26", "Leader A", None), ("gift", "2027-01-07", "Leader A", None),
                                   ("gift", "2027-01-22", "Leader A", None), ("office", "2027-01-18", "Leader A", None)):
            con.execute("INSERT INTO pos_support(kind,day,owner,customers,gifts,costs,rq_id,created_by) VALUES(?,?,?,'[]','[]','[]',?,?)",
                        (kind, d, owner, rq, "lead.ka" if d == "2027-01-21" else "sale.kb"))
        # ---- Chiến dịch banner: khách có link bài đăng trong tháng ----
        con.execute("INSERT INTO banner_campaigns(id,name) VALUES(1,'Banner tháng 1')")
        for i, (s, at) in enumerate((("Sale B", "2027-01-10T09:00"), ("Sale B", "2027-01-20T09:00"), ("Sale B", "2026-12-20T09:00"),
                                     ("Sale C", "2027-01-11T09:00"), ("Sale C", "2027-01-21T09:00"), ("Leader A", "2027-01-06T09:00"),
                                     ("Leader A", "2027-01-13T09:00"), ("Leader A", "2027-01-27T09:00")), 1):
            con.execute("INSERT INTO banner_rows(campaign_id,code,name,sale,sent,post_url,posted_at) VALUES(1,?,?,?,1,?,?)",
                        (f"BN{i}", f"Khách banner {i}", s, f"https://example.com/bai/{i}", at))
        con.execute("INSERT INTO banner_rows(campaign_id,code,name,sale,sent) VALUES(1,'BN9','Khách banner 9','Sale B',1)")   # chưa có link
        # ---- to-do: B tới 16/01 (đã chấm), cả tháng của C (12/13 List ĐẠT mỗi ngày), trưởng nhóm có báo cũng không tính ----
        photo_fail = lambda k: "fail" if k == "grp_photo" else "pass"      # noqa: E731
        for d in NORMAL:
            if d < "2027-01-18":
                _bao(con, "Sale B", d, d + "T17:00", photo_fail)
        _bao(con, "Sale B", "2027-01-09", "2027-01-09T17:00", lambda k: "pass", items=LIST[:8] + ["reply_cust", "team_work"])   # quên 5 việc
        for d in JAN:
            _bao(con, "Sale C", d, d + "T17:30", photo_fail)
        for d in ("2027-01-04", "2027-01-05"):
            _bao(con, "Leader A", d, d + "T17:00", lambda k: "pass")
    return canc                                                         # hoá đơn 2tr ngày 28/01 KiotViet huỷ sau khi chốt


def _tg(sale, rev, new, buy):
    return {"sale": sale, "ym": "2027-01", "revenue_target": rev, "new_customers_target": new, "buying_customers_target": buy}


def _chi_tieu(client, clock):
    """Bước 1: kế hoạch tháng 01/2027 (kế toán) và chỉ tiêu Doanh số / KH mới / KH có mua (trưởng nhóm cho team, kế toán cho trưởng nhóm)."""
    clock.set(datetime(2026, 12, 28, 9, 0))
    kt = _as(client, "kt.a")
    items = {k: {"weight": W[k], "target": TG.get(k, 0)} for k in kpi_total.KEYS}
    r = kt.post("/api/kpitotal/plan", json={"ym": "2027-01", "items": items, "cap": 100, "lead": 50, "lead_day": 5})
    assert r.status_code == 200 and r.json()["cfg"] == {"cap": 100.0, "lead": 50.0, "lead_day": 5}
    lead = _as(client, "lead.ka")                                       # 28/12: bảng chỉ có Sale B, Sale C (không có dòng của mình)
    v = lead.get("/api/kpi?ym=2027-01").json()
    assert v["edit_sales"] == ["Sale B", "Sale C"] and v["edit_lock"] is None
    assert lead.get("/api/kpitotal?ym=2027-01").json()["edit"]["targets"] == ["Sale B", "Sale C"]
    r = lead.post("/api/kpi", json={"rows": [_tg("Sale B", 200e6, 4, 25), _tg("Sale C", 150e6, 3, 20), _tg("Leader A", 1e6, 1, 1)]})
    assert r.json() == {"ok": True, "skipped": [{"sale": "Leader A", "ym": "2027-01", "why": "chỉ tiêu trưởng nhóm do kế toán / BGĐ đặt"}]}
    clock.set(datetime(2026, 12, 29, 9, 0))                             # 29/12: kế toán đặt cho Leader A
    assert _as(client, "kt.a").post("/api/kpi", json={"rows": [_tg("Leader A", 300e6, 3, 30)]}).json() == {"ok": True, "skipped": []}


def _todo_thang(client, clock, at19=None, at20=None):
    """Bước 2: B báo 18/01 lúc 17:00 (chưa ai chấm); 10:00 19/01 xem tạm tính (at19); B báo các ngày còn lại; 17:00 20/01 đủ 48 giờ
    (at20); 22/01 Leader A chấm lại "Đăng bài sản phẩm" ngày 18/01 là CHƯA ĐẠT."""
    clock.set(datetime(2027, 1, 18, 17, 0))
    b = _as(client, "sale.kb")
    for k in K:
        body = {"d": "2027-01-18", "sale": "Sale B", "item": k, "value": LOW.get(k, K[k])}
        if K[k] is None:
            body["note"] = "Đã làm đủ"
        assert b.post("/api/todo/report", json=body).status_code == 200
    clock.set(datetime(2027, 1, 19, 10, 0))
    if at19:
        at19(_as(client, "kt.a"))
    with db.cursor() as con:                                            # B báo tiếp các ngày sau
        _bao(con, "Sale B", "2027-01-19", "2027-01-19T17:00", values=LOW)
        _bao(con, "Sale B", "2027-01-30", "2027-01-30T17:30", values=LOW)
        _bao(con, "Sale B", "2027-01-27", "2027-01-27T17:00", lambda k: "fail" if k == "reply_cust" else "pass")   # khách phàn nàn
        for d in NORMAL:
            if d > "2027-01-18":
                _bao(con, "Sale B", d, d + "T17:00", lambda k: "fail" if k == "grp_photo" else "pass")
    clock.set(datetime(2027, 1, 20, 17, 0))
    if at20:
        at20(_as(client, "kt.a"))
    clock.set(datetime(2027, 1, 22, 10, 0))
    lead = _as(client, "lead.ka")
    assert lead.post("/api/todo/review", json={"d": "2027-01-18", "sale": "Sale B", "item": "post_product", "status": "fail"}).status_code == 200


def _rows(d):
    return {r["sale"]: r for r in d["rows"]}


def _day(cli, sale, d):
    return {r["d"]: r for r in cli.get(f"/api/kpiscore/sale?sale={sale}&ym=2027-01").json()["rows"]}[d]


# số trong ví dụ: mục → (thực tế, chỉ tiêu, % đạt); mục KPI chấm điểm thực tế là % tháng, chỉ tiêu 100
EXP = {"Sale B": {"rev": (184e6, 200e6, 92.0), "new": (3, 4, 75.0), "buy": (24, 25, 96.0), "debt": (95.0, 100, 95.0),
                  "reply": (91.7, 100, 91.7), "teamwork": (95.8, 100, 95.8), "list": (86.2, 100, 86.2),
                  "pos_store": (4, 4, 100.0), "pos_gift": (2, 2, 100.0), "pos_office": (0, 1, 0.0), "banner": (2, 3, 66.7)},
       "Sale C": {"rev": (105.75e6, 150e6, 70.5), "new": (2, 3, 66.7), "buy": (15, 20, 75.0), "debt": (90.0, 100, 90.0),
                  "reply": (100.0, 100, 100.0), "teamwork": (100.0, 100, 100.0), "list": (92.3, 100, 92.3),
                  "pos_store": (2, 4, 50.0), "pos_gift": (1, 2, 50.0), "pos_office": (0, 1, 0.0), "banner": (2, 3, 66.7)},
       "Leader A": {"rev": (270e6, 300e6, 90.0), "new": (3, 3, 100.0), "buy": (27, 30, 90.0), "debt": (98.0, 100, 98.0),
                    "pos_store": (3, 4, 75.0), "pos_gift": (2, 2, 100.0), "pos_office": (1, 1, 100.0), "banner": (3, 3, 100.0)}}


def test_vi_du_thang_01_2027_team_nam(client, clock, monkeypatch):
    # bài này giữ cách tính trước To-do leader (trưởng nhóm không chấm 3 phần to-do); To-do leader tính KPI: tests/test_todo_lead.py
    monkeypatch.setattr(kpi_close, "LEAD_TODO_FROM", "2099-01")
    clock.set(datetime(2026, 12, 28, 9, 0))
    canc = _seed()
    assert reports.history_start() == "2025-06-10"                     # KH-A7 (thẻ 2023) tạo trước mốc này
    # ---- Bước 1: chỉ tiêu; 06/01 trưởng nhóm hết hạn sửa chỉ tiêu tháng này ----
    _chi_tieu(client, clock)
    assert _as(client, "lead.ka").get("/api/kpi?ym=2027-01").json()["def"] == "v2"
    clock.set(datetime(2027, 1, 6, 8, 0))
    r = _as(client, "lead.ka").post("/api/kpi", json={"rows": [_tg("Sale C", 120e6, 3, 20)]})
    assert r.status_code == 409 and r.json()["detail"] == "Sau ngày 05 hằng tháng, chỉ kế toán / BGĐ đổi chỉ tiêu tháng 01/2027 — nhờ kế toán sửa giúp."

    # ---- Bước 2: to-do của Sale B ----
    def at19(kt):                       # 10:00 thứ Ba 19/01: 18/01 đang chờ soát, 19/01 là hôm nay, 01/01 lễ, 14/01 B nghỉ phép
        b = _rows(kt.get("/api/kpiscore?ym=2027-01").json())["Sale B"]
        assert (b["list"], b["list_days"], b["wait"], b["off_days"]) == (89.7, 12, 15, 1)       # (11 × 12/13 + 8/13) / 12
        assert _day(kt, "Sale B", "2027-01-18")["wait"] == 15 and _day(kt, "Sale B", "2027-01-19")["today"]

    def at20(kt):                       # 17:00 thứ Tư 20/01: 18/01 đủ 48 giờ chưa ai chấm → tự tính (11 việc đủ KPI ĐẠT, 2 việc thiếu)
        d18, d19 = _day(kt, "Sale B", "2027-01-18"), _day(kt, "Sale B", "2027-01-19")
        assert (d18["list"], d18["reply"], d18["teamwork"], d18["auto"], d18["wait"]) == (round(11 / 13 * 100, 1), 100.0, 100.0, 15, 0)
        assert (d19["wait"], d19["list"]) == (15, None)                 # 19/01 mới 24 giờ: chờ soát, chưa tính
    _todo_thang(client, clock, at19, at20)
    kt = _as(client, "kt.a")
    d18 = _day(kt, "Sale B", "2027-01-18")                              # 22/01 Leader A chấm lại 1 việc: điểm tay ghi đè, còn 10/13
    assert (d18["list"], d18["reply"], d18["teamwork"], d18["auto"], d18["wait"]) == (round(10 / 13 * 100, 1), 100.0, 100.0, 14, 0)
    assert (_day(kt, "Sale B", "2027-01-19")["list"], _day(kt, "Sale B", "2027-01-19")["auto"]) == (round(11 / 13 * 100, 1), 15)

    # ---- Bước 7: nhắc chốt (trang KPI tổng hợp), 30/01 tự tính lúc 17:30 ngày 01/02 ----
    clock.set(datetime(2027, 2, 1, 8, 0))
    kt = _as(client, "kt.a")
    t = kt.get("/api/kpitotal?ym=2027-01").json()
    assert t["remind"] == {"ym": "2027-01", "can_close": False, "from": "2027-02-03", "overdue": False,
                           "text": "KPI tháng 01/2027 chưa chốt — chốt được từ ngày 03/02."}
    assert (t["close"]["state"], t["close"]["can_close"]) == ("open", False) and "03/02/2027" in t["close"]["why"]
    assert _rows(kt.get("/api/kpiscore?ym=2027-01").json())["Sale B"]["wait"] == 15
    clock.set(datetime(2027, 2, 1, 17, 30))
    b = _rows(kt.get("/api/kpiscore?ym=2027-01").json())["Sale B"]
    assert (b["wait"], b["list_days"], b["auto"]) == (0, 24, 44)          # tự tính: 14 việc 18/01 + 15 việc 19/01 + 15 việc 30/01

    # ---- 03/02 09:00: danh sách kiểm tra trước khi chốt ----
    clock.set(datetime(2027, 2, 3, 9, 0))
    db.set_meta("last_sync", "2027-02-03T08:50:00")
    kt = _as(client, "kt.a")
    g = _rows(kt.get("/api/kpitotal?ym=2027-01").json())["Sale B"]["items"]["pos_gift"]
    assert (g["actual"], g["pending"], g["pct"]) == (1, 1, 50.0)       # lần 25/01 còn chờ sếp duyệt: chưa tính
    chk = kt.get("/api/kpitotal/close/check?ym=2027-01").json()
    assert (chk["state"], chk["can_close"], chk["rules"], chk["def"]) == ("open", True, "v2", "v2")
    I = {i["k"]: i for i in chk["items"]}
    assert list(I) == ["todo_wait", "pos_pending", "unmatched", "no_target", "no_team", "unassigned", "sync", "debt_last"]
    assert I["todo_wait"]["level"] == "ok" and I["todo_wait"]["text"].startswith("To-do chờ soát: 0 việc") and "44 việc" in I["todo_wait"]["text"]
    assert (I["pos_pending"]["level"], I["pos_pending"]["n"], I["pos_pending"]["detail"]) == ("warn", 1, ["Sale B · Tặng quà trải nghiệm 25/01"])
    assert [I[k]["level"] for k in ("unmatched", "no_target", "no_team", "sync", "debt_last")] == ["ok"] * 5
    assert (I["unassigned"]["level"], I["unassigned"]["text"], I["unassigned"]["detail"]) == \
           ("warn", "Doanh số chưa về sale nào: 1,5tr", ["Kế toán bán hàng: 1,5tr"])
    assert I["sync"]["text"] == "Đồng bộ KiotViet lần cuối 03/02 08:50" and I["debt_last"]["text"] == "Công nợ đã chốt tới ngày 30/01"
    clock.set(datetime(2027, 2, 3, 9, 30))
    with db.cursor() as con:                                            # 09:30 sếp duyệt lần tặng quà còn chờ
        con.execute("UPDATE rq_requests SET status='approved' WHERE id=6")

    # ---- 10:00 chốt ----
    clock.set(datetime(2027, 2, 3, 10, 0))
    kt = _as(client, "kt.a")
    r = kt.post("/api/kpitotal/close", json={"ym": "2027-01", "note": "Chốt để tính thưởng tháng 1"})
    assert r.status_code == 200 and r.json()["closed"]["closed_by_name"] == "Kế toán A"
    assert len(db.one("SELECT data FROM kpi_close WHERE ym='2027-01'")["data"]) < 300_000
    A, S, V = (kt.get(f"/api/{p}?ym=2027-01").json() for p in ("kpitotal", "kpiscore", "kpi"))
    assert A["closed"]["note"] == S["closed"]["note"] == V["closed"]["note"] == "Chốt để tính thưởng tháng 1"
    assert A["close"]["state"] == "closed" and A["edit"]["plan"] is False and A["edit"]["targets"] == [] and A["remind"] is None
    T = _rows(A)
    for sale, exp in EXP.items():
        it = T[sale]["items"]
        assert {k: (it[k]["actual"], it[k]["target"], it[k]["pct"]) for k in exp} == exp, sale
        assert T[sale]["coverage"] == 100
    assert all(T["Leader A"]["items"][k]["na"] and T["Leader A"]["items"][k]["score"] is None for k in ("reply", "teamwork", "list"))
    assert T["Leader A"]["na"] == ["list", "reply", "teamwork"]
    # KPI cá nhân: B 8.631,5 / 100; C 7.430 / 100; Leader A 6.995 / 75 (ba phần to-do không chấm, trọng số chia lại)
    assert (T["Sale B"]["own"], T["Sale C"]["own"], T["Leader A"]["own"]) == (86.3, 74.3, 93.3)
    assert (T["Sale B"]["score"], T["Sale C"]["score"]) == (86.3, 74.3)
    assert (T["Leader A"]["team_avg"], T["Leader A"]["score"]) == (80.3, 86.8)          # 50% × 93,3 + 50% × (86,3 + 74,3) / 2
    nam = next(t for t in A["teams"] if t["team"] == "Nam")
    assert (nam["n"], nam["avg"], nam["lead"], nam["lead_score"]) == (3, 84.6, "Leader A", 86.8)   # (93,3 + 86,3 + 74,3) / 3
    # KPI chấm điểm: mỗi phần một mẫu số (Công nợ 25 ngày, to-do 24 ngày của B — trừ 14/01 nghỉ phép)
    SC = _rows(S)
    b, c, ld = SC["Sale B"], SC["Sale C"], SC["Leader A"]
    assert (b["debt"], b["reply"], b["teamwork"], b["list"]) == (95.0, 91.7, 95.8, 86.2)
    assert (b["debt_days"], b["reply_days"], b["teamwork_days"], b["list_days"], b["off_days"], b["wait"], b["auto"]) == (25, 24, 24, 24, 1, 0, 44)
    assert (c["debt"], c["reply"], c["teamwork"], c["list"], c["list_days"]) == (90.0, 100.0, 100.0, 92.3, 25)
    assert (ld["debt"], ld["reply"], ld["list"], ld["lead"], ld["na"], ld["na_why"]) == (98.0, None, None, True, ["reply", "teamwork", "list"], "lead")
    assert S["holidays"] == ["2027-01-01"] and S["workdays"] == 25 and S["rules"] == "v2"
    # Doanh số & chỉ tiêu: cùng số với KPI tổng hợp; doanh số = cột TỔNG Bảng doanh số
    R = _rows(V)
    assert {s: (R[s]["revenue"], R[s]["revenue_pct"], R[s]["new_customers"], R[s]["buying_customers"]) for s in EXP} == \
           {"Sale B": (184e6, 92.0, 3, 24), "Sale C": (105.75e6, 70.5, 2, 15), "Leader A": (270e6, 90.0, 3, 27)}
    board = {x["sale"]: x["total"] for x in reports.sales_board("2027-01-01", "2027-01-31", "accounting")["rows"]}
    assert {s: board[s] for s in EXP} == {s: R[s]["revenue"] for s in EXP}
    assert (R["Sale B"]["target_by"], R["Sale C"]["target_by"], R["Leader A"]["target_by"]) == ("Leader A", "Leader A", "Kế toán A")
    assert V["unassigned"] == [{"sale": "Kế toán bán hàng", "revenue": 1.5e6}] and (V["def"], V["basis"]) == ("v2", "accounting")
    assert V["edit_sales"] == [] and "đã chốt ngày 03/02/2027 (Kế toán A)" in V["edit_lock"]
    assert [x["sale"] for x in _as(client, "sale.kb").get("/api/kpi?ym=2027-01").json()["rows"]] == ["Sale B"]

    # ---- Bước 8: sau khi chốt ----
    clock.set(datetime(2027, 2, 5, 9, 0))
    b = _as(client, "sale.kb")
    assert b.post("/api/todo/report", json={"d": "2027-01-30", "sale": "Sale B", "item": "add_zl", "value": 10}).status_code == 409
    lead = _as(client, "lead.ka")
    r = lead.post("/api/kpi", json={"rows": [_tg("Sale C", 100e6, 3, 20)]})
    assert r.status_code == 409 and r.json()["detail"].startswith("KPI tháng 01/2027 đã chốt ngày 03/02/2027 (Kế toán A) — không")
    assert lead.post("/api/kpitotal/targets", json={"ym": "2027-01", "rows": [{"sale": "Sale B", "item": "pos_store", "target": 2}]}).status_code == 409
    assert lead.post("/api/todo/review", json={"d": "2027-01-30", "sale": "Sale B", "items": list(K), "status": "pass"}).status_code == 200   # chấm muộn
    clock.set(datetime(2027, 2, 8, 9, 0))
    with db.cursor() as con:                                            # 08/02: khách sếp KH-S1 chuyển sang Sale C
        con.execute("UPDATE customers SET sale_name='Sale C' WHERE id=409")
    clock.set(datetime(2027, 2, 10, 9, 0))
    adm = _as(client, "admin")                                          # 10/02: trần 120% cho tháng 02
    items = {k: {"weight": W[k], "target": TG.get(k, 0)} for k in kpi_total.KEYS}
    assert adm.post("/api/kpitotal/plan", json={"ym": "2027-02", "items": items, "cap": 120}).status_code == 200
    assert adm.post("/api/kpitotal/plan", json={"ym": "2027-01", "items": items, "cap": 120}).status_code == 409
    clock.set(datetime(2027, 2, 12, 9, 0))
    with db.cursor() as con:                                            # 12/02: KiotViet huỷ hoá đơn 2tr ngày 28/01 của Sale B
        con.execute("UPDATE invoices SET status=2 WHERE id=?", (canc,))
    live = _rows(kpi_total.report("2027-01", live=True))                # nếu tính lại: số đã khác
    assert live["Sale B"]["items"]["rev"]["actual"] == 166e6 and live["Sale B"]["items"]["list"]["actual"] == 86.9
    kt = _as(client, "kt.a")
    A2, S2, V2 = (kt.get(f"/api/{p}?ym=2027-01").json() for p in ("kpitotal", "kpiscore", "kpi"))
    assert A2["rows"] == A["rows"] and A2["teams"] == A["teams"] and A2["items"] == A["items"] and A2["cfg"] == A["cfg"]
    assert A2["cfg"]["cap"] == 100 and S2["rows"] == S["rows"] and V2["rows"] == V["rows"] and V2["unassigned"] == V["unassigned"]
    det = kt.get("/api/kpiscore/sale?sale=Sale B&ym=2027-01").json()
    assert det["closed"] and det["report"]["list"] == 86.2 and "bản chốt" in det["note"]

    # ---- mở lại: phải ghi lý do; tính lại theo dữ liệu hiện tại; nhật ký giữ bản chốt cũ ----
    r = kt.post("/api/kpitotal/reopen", json={"ym": "2027-01", "note": " "})
    assert r.status_code == 400 and r.json()["detail"] == "Ghi lý do mở lại tháng"
    assert kt.post("/api/kpitotal/reopen", json={"ym": "2027-01", "note": "KiotViet huỷ hoá đơn 28/01 của Sale B"}).status_code == 200
    L = kt.get("/api/kpitotal?ym=2027-01").json()
    T2 = _rows(L)
    assert L["closed"] is None and L["close"]["state"] == "open" and L["close"]["can_close"]
    assert (T2["Sale B"]["items"]["rev"]["actual"], T2["Sale C"]["items"]["rev"]["actual"]) == (166e6, 121.75e6)   # KH-S1 đã sang Sale C
    assert (T2["Sale B"]["items"]["buy"]["actual"], T2["Sale C"]["items"]["buy"]["actual"]) == (23, 16)
    assert T2["Sale B"]["items"]["list"]["actual"] == 86.9                                             # 30/01 Leader A chấm muộn 13/13
    log = kt.get("/api/kpitotal/close/log?ym=2027-01").json()
    assert [(x["action"], x["by_name"], x["note"]) for x in log] == [("close", "Kế toán A", "Chốt để tính thưởng tháng 1"),
                                                                       ("reopen", "Kế toán A", "KiotViet huỷ hoá đơn 28/01 của Sale B")]
    old = json.loads(db.one("SELECT data FROM kpi_close_log WHERE action='reopen'")["data"])
    assert _rows(old["total"])["Sale B"]["items"]["rev"]["actual"] == 184e6 and _rows(old["rev"])["Sale B"]["revenue"] == 184e6


def test_cung_du_lieu_tinh_theo_cach_cu(client, clock, monkeypatch):
    """Cột "Cách cũ" của ví dụ: cùng dữ liệu, tính như các tháng trước 01/2027 thời sheet KPI cũ (trước kpi_score.TODO_CRM_FROM) — việc
    chờ soát tính 0, ngày lễ / ngày nghỉ có số liệu tính như ngày thường; mỗi phần một mẫu số = số ngày phần đó có số của sale (ngày sale
    không có số to-do nào — 01/01, 14/01 nghỉ phép, 23/01 — bỏ qua, không tính 0); trưởng nhóm tự ĐẠT to-do; doanh số theo sale phụ trách
    khách (không trừ hàng trả), KH mới = thẻ tạo trong tháng, KH có mua tính cả hoá đơn 0đ; Hỗ trợ khách đếm mọi lần (kể cả bị từ chối
    chi phí)."""
    monkeypatch.setattr(kpi_close, "RULES_FROM", "2027-02")
    monkeypatch.setattr(kpi_close, "DEF_FROM", "2027-02")
    monkeypatch.setattr(kpi_score, "TODO_CRM_FROM", "2027-02-01")       # cả tháng 01 tính to-do như sheet cũ
    clock.set(datetime(2026, 12, 28, 9, 0))
    _seed()
    _chi_tieu(client, clock)

    def at19(kt):                       # 10:00 19/01 cách cũ: 18/01 chưa chấm = 0%; 01/01, 14/01, 19/01 chưa có số — chia cho 13 ngày
        r = _rows(kt.get("/api/kpiscore?ym=2027-01").json())["Sale B"]
        assert (r["list"], r["list_days"]) == (82.8, 13)
    _todo_thang(client, clock, at19)
    clock.set(datetime(2027, 2, 3, 10, 0))
    with db.cursor() as con:
        con.execute("UPDATE rq_requests SET status='approved' WHERE id=6")
    kt = _as(client, "kt.a")
    d = kt.get("/api/kpitotal?ym=2027-01").json()
    assert (d["rules"], d["def"]) == ("v1", "v1")
    b = _rows(d)["Sale B"]
    it = b["items"]
    assert {k: (it[k]["actual"], it[k]["pct"], it[k]["score"]) for k in it} == {
        "rev": (193e6, 96.5, 96.5), "new": (4, 100.0, 100.0), "buy": (26, 104.0, 100.0), "debt": (95.2, 95.2, 95.2),
        "reply": (82.6, 82.6, 82.6), "teamwork": (87.0, 87.0, 87.0), "list": (79.3, 79.3, 79.3),   # 19 / 20 / 18,2 trên 23 ngày có số
        "pos_store": (5, 125.0, 100.0), "pos_gift": (2, 100.0, 100.0), "pos_office": (0, 0.0, 0.0), "banner": (2, 66.7, 66.7)}
    assert b["own"] == 87.1                                             # 8.710,5 / 100
    assert abs(_rows(d)["Leader A"]["own"] - 95.0) <= 0.1               # cách cũ: to-do trưởng nhóm tự 100%


def test_chot_thang_12_2026_theo_cach_cu(client, clock):
    """Tháng đầu tiên chốt là 12/2026 (trước RULES_FROM / DEF_FROM), tính cách cũ: nhắc chốt từ 01/01/2027; danh sách kiểm tra báo
    việc to-do chưa chấm trước 21/12 (kpi_score.TODO_CRM_FROM) sẽ tính 0% (✗ — chấm trước khi chốt), việc từ 21/12 chưa chấm khi chốt tự
    tính theo quy tắc (như 01/2027), vẫn chốt được; chốt xong số giữ nguyên dù chấm muộn / đổi khách; sale xem tháng đã chốt không nhận lý
    do khoá chỉ tiêu (chỉ người đặt chỉ tiêu mới cần)."""
    clock.set(datetime(2026, 12, 20, 9, 0))
    add_user("kt.a", role="accountant", dept="KT", display_name="Kế toán A")
    add_user("lead.ka", role="lead", dept="SALE", sale_name="Leader A", display_name="Leader A")
    add_user("sale.kb", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    days = ("2026-12-19", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Leader A','Nam',1),('Sale B','Nam',1)")
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name,created_date) VALUES(1,'KH1','Khách 1',1,'Sale B','2026-12-02 09:00:00')")
        con.execute("INSERT INTO invoices(code,customer_id,purchase_date,status,total,sold_by_name) VALUES('HD1',1,'2026-12-05 10:00:00',1,50e6,'Sale B')")
        con.execute("INSERT INTO kpi_targets(sale,ym,revenue_target,new_customers_target,buying_customers_target) VALUES('Sale B','2026-12',100e6,1,2)")
        for d in days:
            for s in ("Leader A", "Sale B"):
                con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES(?,?,10,1,'[]',?)", (d, s, d + "T20:00"))
            _bao(con, "Sale B", d, d + "T17:00", (lambda k: "sent") if d in ("2026-12-19", "2026-12-31") else (lambda k: "pass"))   # chưa ai chấm
    items = {k: {"weight": 50 if k in ("rev", "list") else 0, "target": 0} for k in kpi_total.KEYS}
    assert _as(client, "kt.a").post("/api/kpitotal/plan", json={"ym": "2026-12", "items": items}).status_code == 200
    clock.set(datetime(2027, 1, 1, 8, 0))
    kt = _as(client, "kt.a")
    t = kt.get("/api/kpitotal?ym=2026-12").json()
    assert t["rules"] == "v1" and t["remind"]["text"] == "KPI tháng 12/2026 chưa chốt — chốt được từ ngày 03/01."
    assert (t["close"]["state"], t["close"]["can_close"]) == ("open", False)
    clock.set(datetime(2027, 1, 3, 9, 0))
    chk = kt.get("/api/kpitotal/close/check?ym=2026-12").json()
    I = {i["k"]: i for i in chk["items"]}
    assert chk["can_close"] and chk["rules"] == "v1" and "pos_pending" not in I                 # cách cũ: Hỗ trợ khách không cần duyệt
    tw = I["todo_wait"]
    assert (tw["level"], tw["n"]) == ("bad", 30) and "15 việc trước 21/12" in tw["text"] and "tính 0%" in tw["text"]
    assert "15 việc từ 21/12 khi chốt tự tính theo quy tắc" in tw["text"] and tw["detail"] == ["Sale B: 30 việc (15 việc trước 21/12 tính 0%)"]
    live = kt.get("/api/kpitotal?ym=2026-12").json()
    b = _rows(live)["Sale B"]
    assert (b["items"]["rev"]["pct"], b["items"]["list"]["actual"], b["own"]) == (50.0, 80.0, 65.0)   # 19/12 chưa chấm: 0; 31/12 tự tính
    assert kt.post("/api/kpitotal/close", json={"ym": "2026-12"}).status_code == 200
    lead = _as(client, "lead.ka")                                       # chấm muộn sau khi chốt (trang To-do vẫn cho chấm)
    assert lead.post("/api/todo/review", json={"d": "2026-12-19", "sale": "Sale B", "items": list(K), "status": "pass"}).status_code == 200
    with db.cursor() as con:
        con.execute("UPDATE customers SET sale_name='Leader A' WHERE id=1")
    assert _rows(kpi_total.report("2026-12", live=True))["Sale B"]["own"] == 50.0                      # tính lại thì đã khác
    kt = _as(client, "kt.a")
    A = kt.get("/api/kpitotal?ym=2026-12").json()
    assert A["closed"] and A["rows"] == live["rows"] and A["close"]["state"] == "closed" and "đã chốt" in A["edit"]["lock"]
    S = kt.get("/api/kpiscore?ym=2026-12").json()
    assert S["closed"] and S["rules"] == "v1" and _rows(S)["Sale B"]["list"] == 80.0
    assert _rows(kt.get("/api/kpi?ym=2026-12").json())["Sale B"]["revenue"] == 50e6
    e = _as(client, "sale.kb").get("/api/kpitotal?ym=2026-12").json()["edit"]
    assert e == {"plan": False, "targets": []}                          # sale: không có lý do khoá chỉ tiêu (dải "Đã chốt" đã đủ)
