"""To-do leader (app/todo_lead.py): việc riêng của trưởng nhóm sale theo 4 bước — quyền xem / làm / chấm, từng quy tắc tự chấm (đặt chỉ tiêu
trước hạn, chấm to-do team trong 48 giờ, bấm Đã xem báo cáo ngày, bài học trong tháng), mẫu + BGĐ duyệt, ngày lễ / ngày nghỉ, KPI từ 01/2027
(tháng đã chốt giữ nguyên), nhắc việc (bản thử không nhắc), tab trên giao diện. Tên giả.
Lịch 01/2027: 01 thứ Sáu, 04 thứ Hai, 05 thứ Ba, 08 thứ Sáu, 09 thứ Bảy."""
import json
from datetime import datetime
from pathlib import Path

from app import ai_view, backup, config, db, kpi_close, notify, todo_lead

from conftest import add_person, add_user, login

SRC = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text(encoding="utf-8")
LEAD1, LEAD2 = "Trưởng Một", "Trưởng Hai"


def _seed(start="2026-12-01"):
    with db.cursor() as con:
        con.execute(f"""INSERT INTO teams(sale,team,position) VALUES('{LEAD1}','Team Một',1),('Sale A','Team Một',1),('Sale B','Team Một',1),
                        ('{LEAD2}','Team Hai',2),('Sale C','Team Hai',2)""")
    add_user("lead.1", role="lead", dept="SALE", sale_name=LEAD1, display_name=LEAD1)
    add_user("lead.2", role="lead", dept="SALE", sale_name=LEAD2, display_name=LEAD2)
    for u, s in (("sale.a", "Sale A"), ("sale.b", "Sale B"), ("sale.c", "Sale C")):
        add_user(u, role="sale", dept="SALE", sale_name=s, display_name=s)
    add_user("bgd.1", role="bgd", dept="BGD", display_name="Sếp Một")
    db.set_meta("todo_lead_cfg", json.dumps({"from": start}))


def _items(c, leader, d):
    L = next(x for x in c.get(f"/api/todolead?d={d}&_={d}").json()["leaders"] if x["sale"] == leader)
    return {i["k"]: i for i in L["items"]}


def _target(sale, ym, at, v=10e6, by="lead.1"):
    with db.cursor() as con:
        con.execute("""INSERT INTO kpi_targets(sale,ym,revenue_target,set_by,set_at) VALUES(?,?,?,?,?)
                       ON CONFLICT(sale,ym) DO UPDATE SET revenue_target=excluded.revenue_target, set_at=excluded.set_at""", (sale, ym, v, by, at))


def _check(sale, d, item, status, updated, reviewed=None):
    with db.cursor() as con:
        con.execute("""INSERT INTO todo_checks(d,sale,item,status,value,note,proof,updated,reviewed_by,reviewed_at)
                       VALUES(?,?,?,?,5,'','[]',?,?,?)""", (d, sale, item, status, updated, "lead.1" if reviewed else None, reviewed))


# ---------------------------------------------------------------------------
def test_quyen_truong_nhom_cua_minh_bgd_tat_ca_sale_khong(client, clock):
    clock.set(datetime(2027, 1, 4, 9, 0))
    _seed()
    c = login(client, "lead.1")
    d = c.get("/api/todolead?d=2027-01-04").json()
    assert [x["sale"] for x in d["leaders"]] == [LEAD1] and d["me"]["leader"] and not d["me"]["grader"]
    assert d["leaders"][0]["members"] == ["Sale A", "Sale B"]                 # không gồm chính mình
    assert {i["k"] for i in d["items"]} == {"targets", "plan_month", "plan_week", "grade_todo", "daily_report", "checkin", "review", "lesson"}
    assert c.get(f"/api/todolead/form?leader={LEAD2}&item=plan_week&period=2027-01-04").status_code == 403
    assert c.get(f"/api/todolead/report?leader={LEAD2}").status_code == 403
    assert c.post("/api/todolead/grade", json={"leader": LEAD2, "item": "plan_week", "period": "2027-01-04", "status": "pass"}).status_code == 403
    assert c.post("/api/todolead/items", json={"items": []}).status_code == 403
    assert [x["sale"] for x in c.get("/api/todolead/month?ym=2027-01").json()["leaders"]] == [LEAD1]
    for who in ("bgd.1",):
        g = login(client, who)
        assert [x["sale"] for x in g.get("/api/todolead?d=2027-01-04").json()["leaders"]] == [LEAD1, LEAD2]
        assert g.get("/api/todolead/week?w=2027-01-06").json()["days"][0] == "2027-01-04"
        assert g.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-04", "data": {"focus": "x"}}).status_code == 403
    a = login(client, "admin", "admin-test")
    assert len(a.get("/api/todolead?d=2027-01-04").json()["leaders"]) == 2
    s = login(client, "sale.a")
    for url in ("/api/todolead", "/api/todolead/week", "/api/todolead/month", f"/api/todolead/report?leader={LEAD1}",
                f"/api/todolead/form?leader={LEAD1}&item=plan_week&period=2027-01-04"):
        assert s.get(url).status_code == 403, url
    assert s.post("/api/todolead/confirm", json={}).status_code == 403
    assert s.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-04", "data": {"focus": "x"}}).status_code == 403
    add_user("kho.1", role="kho", dept="KHO")
    assert login(client, "kho.1").get("/api/todolead").status_code == 403      # không có trang Công việc / KPI: chặn ngay ở cửa


def test_dat_chi_tieu_truoc_han_khong_tinh_truong_nhom_va_chot_luc_het_han(client, clock):
    _seed()
    _target("Sale A", "2027-01", "2027-01-03T10:00")
    clock.set(datetime(2027, 1, 4, 9, 0))
    c = login(client, "lead.1")
    t = _items(c, LEAD1, "2027-01-04")["targets"]
    assert (t["status"], t["due"]) == ("todo", "2027-01-05") and "Sale B" in t["why"] and "Sale A" not in t["why"]
    assert LEAD1 not in t["why"]                                              # trưởng nhóm không cần chỉ tiêu ở việc này
    _target("Sale B", "2027-01", "2027-01-05T16:00")
    clock.set(datetime(2027, 1, 5, 17, 0))
    assert _items(c, LEAD1, "2027-01-05")["targets"]["status"] == "pass"
    _target("Sale C", "2027-01", "2027-01-07T09:00", by="kt.x")               # team Hai: kế toán đặt sau hạn
    clock.set(datetime(2027, 1, 6, 8, 0))
    assert _items(c, LEAD1, "2027-01-06")["targets"]["status"] == "pass"
    _target("Sale A", "2027-01", "2027-01-08T09:00")                          # sửa chỉ tiêu sau hạn: kết quả đã chốt lúc hết hạn
    clock.set(datetime(2027, 1, 8, 10, 0))
    t = _items(c, LEAD1, "2027-01-08")["targets"]
    assert t["status"] == "pass" and t.get("frozen") and "chốt lúc hết hạn" in t["why"]
    assert db.one("SELECT status FROM tdl_auto WHERE leader=? AND item='targets' AND period='2027-01'", (LEAD1,))["status"] == "pass"
    g = login(client, "bgd.1")
    t2 = _items(g, LEAD2, "2027-01-08")["targets"]
    assert t2["status"] == "fail" and "Sale C" in t2["why"]


def test_cham_todo_team_trong_48_gio(client, clock):
    _seed()
    _check("Sale A", "2027-01-04", "zl_greet", "pass", "2027-01-04T17:00", reviewed="2027-01-05T09:00")
    _check("Sale B", "2027-01-04", "fb_friend", "sent", "2027-01-04T17:00")
    _check(LEAD1, "2027-01-04", "fb_friend", "sent", "2027-01-04T08:00")      # dòng của chính trưởng nhóm: không tính
    _check("Sale A", "2027-01-05", "zl_greet", "pass", "2027-01-05T17:00", reviewed="2027-01-06T08:00")
    clock.set(datetime(2027, 1, 6, 10, 0))
    c = login(client, "lead.1")
    it = _items(c, LEAD1, "2027-01-04")["grade_todo"]
    assert it["status"] == "wait" and "còn 1 việc chờ chấm" in it["why"] and "17:00 06/01" in it["why"]
    assert _items(c, LEAD1, "2027-01-05")["grade_todo"]["status"] == "pass"
    assert _items(c, LEAD1, "2027-01-06")["grade_todo"]["status"] == "todo"          # hôm nay: chờ sale báo
    assert _items(c, LEAD1, "2027-01-02")["grade_todo"]["status"] == "na"     # thứ Bảy team không báo gì: không có gì để chấm
    clock.set(datetime(2027, 1, 6, 18, 0))                                    # quá 48 giờ chưa chấm
    it = _items(c, LEAD1, "2027-01-04")["grade_todo"]
    assert it["status"] == "fail" and "Sale B (1)" in it["why"]
    with db.cursor() as con:                                                  # chấm muộn (07/01) vẫn là trễ
        con.execute("UPDATE todo_checks SET status='pass', reviewed_at='2027-01-07T08:00' WHERE sale='Sale B'")
    clock.set(datetime(2027, 1, 7, 9, 0))
    assert _items(c, LEAD1, "2027-01-04")["grade_todo"]["status"] == "fail"


def test_cham_lai_sau_han_khong_thanh_tre_nghi_phep_cong_ngay_va_chot_ngay_da_xong(client, clock):
    _seed()
    pid = add_person(LEAD1, username="lead.1", dept="SALE")
    _check("Sale A", "2027-01-04", "zl_greet", "sent", "2027-01-04T17:00")
    clock.set(datetime(2027, 1, 5, 9, 0))
    c = login(client, "lead.1")
    assert c.post("/api/todo/review", json={"d": "2027-01-04", "sale": "Sale A", "item": "zl_greet", "status": "pass"}).status_code == 200
    clock.set(datetime(2027, 1, 6, 18, 0))
    a = login(client, "admin", "admin-test")                                  # kế toán / quản lý sửa kết quả sau 48 giờ: vẫn là chấm đúng hạn
    assert a.post("/api/todo/review", json={"d": "2027-01-04", "sale": "Sale A", "item": "zl_greet", "status": "fail"}).status_code == 200
    clock.set(datetime(2027, 1, 7, 10, 0))
    r = db.one("SELECT reviewed_at, first_reviewed_at FROM todo_checks WHERE sale='Sale A' AND d='2027-01-04'")
    assert (r["first_reviewed_at"], r["reviewed_at"]) == ("2027-01-05T09:00", "2027-01-06T18:00")
    assert _items(c, LEAD1, "2027-01-04")["grade_todo"]["status"] == "pass"
    # ngày đã xong (hết hạn chấm, sale hết sửa báo cáo): chốt — Sale A chuyển team sau đó không đổi kết quả của Trưởng Một
    assert db.one("SELECT status FROM tdl_auto WHERE leader=? AND item='grade_todo' AND period='2027-01-04'", (LEAD1,))["status"] == "pass"
    with db.cursor() as con:
        con.execute("UPDATE teams SET team='Team Hai' WHERE sale='Sale A'")
    assert _items(c, LEAD1, "2027-01-04")["grade_todo"]["status"] == "pass"
    with db.cursor() as con:
        con.execute("UPDATE teams SET team='Team Một' WHERE sale='Sale A'")
    # trưởng nhóm nghỉ phép 12 – 13/01: việc Sale B báo 11/01 17:00 có hạn chấm 15/01 17:00 (48 giờ + 2 ngày nghỉ)
    with db.cursor() as con:
        for d in ("2027-01-12", "2027-01-13"):
            con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,?,'P')", (pid, d))
    _check("Sale B", "2027-01-11", "fb_friend", "sent", "2027-01-11T17:00")
    clock.set(datetime(2027, 1, 14, 10, 0))
    it = _items(c, LEAD1, "2027-01-11")["grade_todo"]
    assert it["status"] == "wait" and "17:00 15/01" in it["why"]
    assert _items(c, LEAD1, "2027-01-12")["grade_todo"]["status"] == "na"     # ngày nghỉ của trưởng nhóm: không tính
    clock.set(datetime(2027, 1, 15, 18, 0))
    assert _items(c, LEAD1, "2027-01-11")["grade_todo"]["status"] == "fail"


def test_han_dat_chi_tieu_khong_lui_qua_ngay_05_review_nghi_thu_bay_ve_thu_sau(client, clock):
    _seed()
    pid = add_person(LEAD1, username="lead.1", dept="SALE")
    with db.cursor() as con:
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,'2027-01-05','P')", (pid,))   # nghỉ đúng ngày 05
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,'2027-01-09','P')", (pid,))   # nghỉ thứ Bảy
    _target("Sale A", "2027-01", "2027-01-03T10:00")
    _target("Sale B", "2027-01", "2027-01-05T20:00")                          # đặt trong ngày 05 (KPI sale còn cho đặt): vẫn kịp
    clock.set(datetime(2027, 1, 4, 9, 0))
    g = login(client, "bgd.1")
    I = _items(g, LEAD1, "2027-01-04")
    assert I["targets"]["due"] == "2027-01-04" and I["plan_month"]["due"] == "2027-01-06"   # chỉ tiêu: không lùi sang 06 (KPI sale đã khoá)
    clock.set(datetime(2027, 1, 6, 9, 0))
    assert _items(g, LEAD1, "2027-01-06")["targets"]["status"] == "pass"
    I = _items(g, LEAD1, "2027-01-08")
    assert I["review"]["due"] == "2027-01-08" and I["review"]["status"] != "na"   # nghỉ thứ Bảy: review hạn thứ Sáu, không bỏ cả tuần
    assert _items(g, LEAD2, "2027-01-08")["review"]["due"] == "2027-01-09"
    # chỉ ghi buổi review của tuần này / tuần trước
    clock.set(datetime(2027, 1, 20, 9, 0))
    c = login(client, "lead.1")
    r = c.post("/api/todolead/review", json={"d": "2027-01-06", "kind": "team", "content": "Họp bù"})
    assert r.status_code == 400 and "tuần trước" in r.json()["detail"]
    assert c.post("/api/todolead/review", json={"d": "2027-01-12", "kind": "team", "content": "Họp team"}).status_code == 200


def test_vong_nen_chot_ket_qua_khong_doi_mo_trang(client, clock):
    _seed()
    _target("Sale A", "2027-01", "2027-01-03T10:00")
    _target("Sale B", "2027-01", "2027-01-04T10:00")
    now = datetime(2027, 1, 6, 0, 10)
    clock.set(now)
    assert todo_lead.settle(now) >= 1                                          # chưa ai mở trang: vòng nền tự chốt
    assert db.one("SELECT status FROM tdl_auto WHERE leader=? AND item='targets' AND period='2027-01'", (LEAD1,))["status"] == "pass"
    _target("Sale B", "2027-01", "2027-01-06T08:00", v=0, by="kt.x")         # kế toán xoá chỉ tiêu sau hạn: kết quả đã chốt
    assert _items(login(client, "bgd.1"), LEAD1, "2027-01-06")["targets"]["status"] == "pass"


def test_xem_bao_cao_ngay_dung_ngay(client, clock):
    _seed()
    _target("Sale A", "2027-01", "2027-01-02T10:00", v=26e6)
    with db.cursor() as con:
        for st, n in (("ontime", 3), ("slow", 1)):
            for i in range(n):
                con.execute("INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,out_at,state) VALUES('a1',?,?,'Sale A','2027-01-04',?,?,?)",
                            (f"c{st}{i}", f"i{st}{i}", "2027-01-04T09:00:00", "2027-01-04T09:10:00", st))
        con.execute("""INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,out_at,state) VALUES('a1','cw','iw','Sale B','2027-01-05',
                       '2027-01-05T08:00:00',NULL,'slow')""")
    clock.set(datetime(2027, 1, 5, 9, 0))
    c = login(client, "lead.1")
    r = c.get("/api/todolead/report").json()
    assert r["d"] == "2027-01-04" and r["workdays"] == 26
    A = {x["sale"]: x for x in r["rows"]}
    assert list(A) == [LEAD1, "Sale A", "Sale B"] and A[LEAD1]["lead"]
    assert (A["Sale A"]["target_day"], A["Sale A"]["rev_day"], A["Sale A"]["pct_day"]) == (1_000_000, 0, 0.0)
    assert (A["Sale A"]["z_ok"], A["Sale A"]["z_slow"], A["Sale A"]["z_pct"]) == (3, 1, 75.0)
    assert A["Sale B"]["waiting"] == 1 and r["total"]["waiting"] == 1
    assert _items(c, LEAD1, "2027-01-05")["daily_report"]["status"] == "todo"
    assert c.post("/api/todolead/confirm", json={"d": "2027-01-04"}).status_code == 409   # chỉ bấm cho hôm nay
    assert c.post("/api/todolead/confirm", json={"note": "Nhắc Sale B trả lời khách"}).status_code == 200
    it = _items(c, LEAD1, "2027-01-05")["daily_report"]
    assert it["status"] == "pass" and "09:00" in it["why"] and "Nhắc Sale B" in it["why"]
    snap = json.loads(db.one("SELECT snap FROM tdl_confirms WHERE leader=?", (LEAD1,))["snap"])
    assert snap["d"] == "2027-01-04" and snap["total"]["waiting"] == 1
    clock.set(datetime(2027, 1, 6, 9, 0))
    assert _items(c, LEAD1, "2027-01-04")["daily_report"]["status"] == "fail"
    assert _items(c, LEAD1, "2027-01-05")["daily_report"]["status"] == "pass"


def test_bai_hoc_trong_thang(client, clock):
    _seed()
    with db.cursor() as con:
        con.execute("""INSERT INTO ls_posts(kind,username,name,dept,at,body,scope_key,hash) VALUES('lesson','lead.1',?,'SALE',
                       '2027-01-10T10:00','Chốt đơn nhanh nhờ gọi lại khách cũ','free','h1')""", (LEAD1,))
        con.execute("""INSERT INTO ls_posts(kind,username,name,dept,at,body,scope_key,hash) VALUES('improve','lead.2',?,'SALE',
                       '2027-01-12T10:00','Góp ý bước duyệt đơn','ticket:1:s1','h2')""", (LEAD2,))   # góp ý bước quy trình: không phải bài học
    clock.set(datetime(2027, 1, 30, 9, 0))
    g = login(client, "bgd.1")
    it = _items(g, LEAD1, "2027-01-30")["lesson"]
    assert it["status"] == "pass" and "Chốt đơn nhanh" in it["why"]
    assert _items(g, LEAD2, "2027-01-30")["lesson"]["status"] == "todo"
    clock.set(datetime(2027, 2, 1, 9, 0))
    assert _items(g, LEAD2, "2027-01-29")["lesson"]["status"] == "fail"


def test_mau_ke_hoach_check_in_review_va_bgd_duyet(client, clock):
    _seed()
    clock.set(datetime(2027, 1, 4, 8, 0))
    c = login(client, "lead.1")
    assert c.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-06", "data": {"tasks": "A gọi khách cũ"}}).json()["status"] == "draft"
    it = _items(c, LEAD1, "2027-01-04")["plan_week"]
    assert it["status"] == "todo" and "có bản nháp" in it["why"] and it["period"] == "2027-01-04"
    g0 = login(client, "bgd.1")                                              # còn hạn, chưa nộp: BGĐ chưa chấm được (chấm sớm sẽ khoá mẫu)
    r = g0.post("/api/todolead/grade", json={"leader": LEAD1, "item": "plan_week", "period": "2027-01-04", "status": "pass"})
    assert r.status_code == 409 and "còn hạn" in r.json()["detail"]
    assert not g0.get(f"/api/todolead/form?leader={LEAD1}&item=plan_week&period=2027-01-04").json()["can_grade"]
    c = login(client, "lead.1")
    r = c.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-04", "data": {"tasks": "x"}, "submit": True})
    assert r.status_code == 400 and "Trọng tâm tuần" in r.json()["detail"]
    assert c.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-04", "submit": True,
                                              "data": {"focus": "Đẩy hàng độc quyền mới", "tasks": "A: 20 khách cũ"}}).json()["status"] == "sent"
    assert c.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-02-01", "data": {"focus": "x"}}).status_code == 400   # kỳ quá xa
    it = _items(c, LEAD1, "2027-01-04")["plan_week"]
    assert it["status"] == "wait" and "chờ BGĐ" in it["why"] and not it.get("late")
    g = login(client, "bgd.1")
    f = g.get(f"/api/todolead/form?leader={LEAD1}&item=plan_week&period=2027-01-04").json()
    assert f["can_grade"] and not f["editable"] and f["data"]["focus"] == "Đẩy hàng độc quyền mới"
    body = {"leader": LEAD1, "item": "plan_week", "period": "2027-01-04", "status": "fail"}
    assert g.post("/api/todolead/grade", json=body).status_code == 400                       # CHƯA ĐẠT phải ghi lý do
    assert g.post("/api/todolead/grade", json={**body, "note": "Chưa có số cụ thể cho từng sale"}).status_code == 200
    it = _items(g, LEAD1, "2027-01-04")["plan_week"]
    assert (it["status"], it["graded"], it["crm_status"], it["graded_by"]) == ("fail", True, "wait", "Sếp Một")
    n = db.one("SELECT text, link FROM notifications WHERE username='lead.1' ORDER BY id DESC LIMIT 1")
    assert "CHƯA ĐẠT" in n["text"] and "Chưa có số cụ thể" in n["text"] and n["link"] == "#tasks?tab=tdl"
    c = login(client, "lead.1")
    assert c.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-04", "data": {"focus": "sửa"}}).status_code == 409
    g = login(client, "bgd.1")
    assert g.post("/api/todolead/grade", json={**body, "status": ""}).status_code == 200    # bỏ chấm: về kết quả CRM
    clock.set(datetime(2027, 1, 7, 0, 30))                                                 # hạn 04/01 23:59 + 48 giờ đã qua, chưa ai duyệt
    it = _items(g, LEAD1, "2027-01-04")["plan_week"]
    assert it["status"] == "pass" and it["auto"] and "tự ĐẠT" in it["why"]
    # nộp trễ: kế hoạch tuần 11/01 nộp ngày 12/01 → chờ duyệt, quá 48 giờ tự CHƯA ĐẠT
    clock.set(datetime(2027, 1, 12, 9, 0))
    c = login(client, "lead.1")
    assert c.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-11", "submit": True, "data": {"focus": "Trễ"}}).status_code == 200
    it = _items(c, LEAD1, "2027-01-12")["plan_week"]
    assert it["status"] == "wait" and it["late"] and "trễ hạn" in it["why"]
    clock.set(datetime(2027, 1, 14, 10, 0))
    it = _items(c, LEAD1, "2027-01-14")["plan_week"]
    assert it["status"] == "fail" and "trễ hạn" in it["why"]
    # kế hoạch tháng: cần phân việc ít nhất một sale; check-in: lưu số tuần lúc nộp
    clock.set(datetime(2027, 1, 4, 9, 0))
    r = c.post("/api/todolead/form", json={"item": "plan_month", "period": "2027-01", "submit": True, "data": {"goal": "300tr", "focus": "Độc quyền"}})
    assert r.status_code == 400 and "Phân việc" in r.json()["detail"]
    assert c.post("/api/todolead/form", json={"item": "plan_month", "period": "2027-01", "submit": True,
                                              "data": {"goal": "300tr", "focus": "Độc quyền", "assign": {"Sale A": "50 khách cũ", "Sale X": "bỏ"}}}).status_code == 200
    assert json.loads(db.one("SELECT data FROM tdl_forms WHERE item='plan_month'")["data"])["assign"] == {"Sale A": "50 khách cũ"}
    f = c.get(f"/api/todolead/form?leader={LEAD1}&item=plan_month&period=2027-01").json()
    assert [x["sale"] for x in f["pre"]["targets"]["rows"]] == [LEAD1, "Sale A", "Sale B"] and f["editable"] and not f["can_grade"]
    clock.set(datetime(2027, 1, 8, 15, 0))
    f = c.get(f"/api/todolead/form?leader={LEAD1}&item=checkin&period=2027-01-08").json()
    assert f["period"] == "2027-01-04" and f["pre"]["nums"]["week"] == "2027-01-04" and "todo_pct" in f["pre"]["nums"]
    assert c.post("/api/todolead/form", json={"item": "checkin", "period": "2027-01-04", "submit": True,
                                              "data": {"comment": "Doanh số tuần đạt 80%", "adjust": "Tăng gọi khách cũ"}}).status_code == 200
    assert json.loads(db.one("SELECT data FROM tdl_forms WHERE item='checkin'")["data"])["nums"]["week"] == "2027-01-04"
    # review 1-1: mới 1-1 với Sale A → hết hạn tự tính CHƯA ĐẠT, có kết quả rồi thì không ghi / xoá thêm; tuần sau có họp team → ĐẠT
    assert c.post("/api/todolead/review", json={"d": "2027-01-07", "kind": "1-1", "sales": ["Sale A", "Sale B"], "content": "x"}).status_code == 400
    assert c.post("/api/todolead/review", json={"d": "2027-01-09", "kind": "1-1", "sales": ["Sale A"], "content": "x"}).status_code == 400  # sau hôm nay
    rid = c.post("/api/todolead/review", json={"d": "2027-01-07", "kind": "1-1", "sales": ["Sale A"], "content": "Xem lại khách ngừng mua",
                                              "agreed": "Gọi 10 khách"}).json()["id"]
    it = _items(c, LEAD1, "2027-01-08")["review"]
    assert it["status"] == "todo" and (it["n11"], it["team_n"], it["meet"]) == (1, 2, 0) and "Còn 1-1 với Sale B" in it["why"]   # còn trong tuần, chưa đủ
    clock.set(datetime(2027, 1, 11, 9, 0))                                   # ghi sau hạn (thứ Bảy 09/01): BGĐ xem, CRM tự chấm không tính
    assert _items(c, LEAD1, "2027-01-09")["review"]["status"] == "wait"      # quá hạn: chờ BGĐ duyệt
    assert c.post("/api/todolead/review", json={"d": "2027-01-08", "kind": "team", "content": "Họp team (ghi muộn)"}).status_code == 200
    clock.set(datetime(2027, 1, 12, 9, 0))
    it = _items(c, LEAD1, "2027-01-09")["review"]
    assert it["status"] == "fail" and it["meet"] == 1 and "ghi sau hạn" in it["why"]
    assert c.post("/api/todolead/review", json={"d": "2027-01-08", "kind": "team", "content": "Họp team tuần"}).status_code == 409
    assert c.post("/api/todolead/review/del", json={"id": rid}).status_code == 409
    rid2 = c.post("/api/todolead/review", json={"d": "2027-01-12", "kind": "team", "content": "Họp team đầu tuần"}).json()["id"]
    clock.set(datetime(2027, 1, 19, 9, 0))
    assert _items(c, LEAD1, "2027-01-16")["review"]["status"] == "pass"
    assert login(client, "lead.2").post("/api/todolead/review/del", json={"id": rid2}).status_code == 404


def test_ngay_le_ngay_nghi_va_truoc_ngay_bat_dau(client, clock):
    _seed(start="2027-01-05")
    pid = add_person(LEAD1, username="lead.1", dept="SALE")
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-12','Nghỉ bù')")
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,'2027-01-15','P')", (pid,))     # trưởng nhóm nghỉ phép thứ Sáu
    clock.set(datetime(2027, 1, 16, 9, 0))
    g = login(client, "bgd.1")
    assert _items(g, LEAD1, "2027-01-04")["daily_report"]["status"] == "na"                     # trước ngày bắt đầu tính
    assert "bắt đầu tính" in _items(g, LEAD1, "2027-01-04")["daily_report"]["why"]
    assert _items(g, LEAD1, "2027-01-04")["plan_week"]["status"] == "na"
    I = _items(g, LEAD1, "2027-01-12")
    assert I["daily_report"]["status"] == "na" and I["daily_report"]["why"] == "Ngày lễ"
    I = _items(g, LEAD1, "2027-01-15")
    assert I["daily_report"]["status"] == "na" and "nghỉ" in I["daily_report"]["why"].lower()
    assert I["checkin"]["due"] == "2027-01-16"                                                    # nghỉ đúng hạn thứ Sáu: lùi sang thứ Bảy
    assert _items(g, LEAD2, "2027-01-15")["checkin"]["due"] == "2027-01-15"
    assert g.post("/api/todolead/grade", json={"leader": LEAD1, "item": "daily_report", "period": "2027-01-12", "status": "pass"}).status_code == 409
    m = {x["sale"]: x for x in g.get("/api/todolead/month?ym=2027-01").json()["leaders"]}
    s = m[LEAD1]["sum"]
    assert s["na"] > 0 and s["pct"] == round(s["pass"] / (s["pass"] + s["fail"]) * 100, 1)
    assert m[LEAD1]["by_step"]["3"]["fail"] >= 1 and m[LEAD1]["by_item"]["daily_report"]["na"] >= 2
    # hạn kế hoạch tháng 02/2027 rơi vào ngày nghỉ: lùi sang ngày làm việc kế tiếp
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-02-05','Tết')")
    clock.set(datetime(2027, 2, 1, 9, 0))
    assert _items(g, LEAD1, "2027-02-01")["plan_month"]["due"] == "2027-02-06"


def _jan_work(client, clock):
    """Tháng 01/2027 của Trưởng Một: vài việc ĐẠT / CHƯA ĐẠT để KPI có số."""
    _seed()
    _target("Sale A", "2027-01", "2027-01-02T10:00")
    _target("Sale B", "2027-01", "2027-01-02T10:00")
    clock.set(datetime(2027, 1, 4, 9, 0))
    c = login(client, "lead.1")
    c.post("/api/todolead/confirm", json={})
    c.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-04", "submit": True, "data": {"focus": "Tuần 1"}})
    clock.set(datetime(2027, 1, 9, 10, 0))
    return c


def test_kpi_tu_01_2027_la_phan_tram_todo_leader(client, clock, monkeypatch):
    c = _jan_work(client, clock)
    a = login(client, "admin", "admin-test")
    pct = todo_lead.month_pcts([LEAD1], "2027-01")[LEAD1]
    assert pct["pass"] >= 3 and pct["fail"] >= 1 and pct["pct"] is not None
    m = {x["sale"]: x for x in a.get("/api/todolead/month?ym=2027-01").json()["leaders"]}
    assert m[LEAD1]["sum"]["pct"] == pct["pct"]
    S = {r["sale"]: r for r in a.get("/api/kpiscore?ym=2027-01").json()["rows"]}
    ld = S[LEAD1]
    assert ld["na"] == [] and ld["na_why"] is None and ld["lead_todo"]["pct"] == pct["pct"]
    assert ld["reply"] == ld["teamwork"] == ld["list"] == pct["pct"] and ld["list_days"] == pct["n"]
    assert S["Sale A"].get("lead_todo") is None
    T = {r["sale"]: r for r in a.get("/api/kpitotal?ym=2027-01").json()["rows"]}
    assert not T[LEAD1]["items"]["list"].get("na") and T[LEAD1]["items"]["list"]["actual"] == pct["pct"] and T[LEAD1]["na"] == []
    # tháng trước mốc: giữ nguyên (12/2026 to-do trưởng nhóm tự ĐẠT, không có lead_todo)
    D = {r["sale"]: r for r in a.get("/api/kpiscore?ym=2026-12").json()["rows"]}
    assert "lead_todo" not in D[LEAD1] and "na" not in D[LEAD1]
    # mốc đổi sang sau: tháng 01 về như cũ (trưởng nhóm không chấm to-do)
    monkeypatch.setattr(kpi_close, "LEAD_TODO_FROM", "2027-02")
    S = {r["sale"]: r for r in a.get("/api/kpiscore?ym=2027-01&_=1").json()["rows"]}
    assert S[LEAD1]["na"] == ["reply", "teamwork", "list"] and S[LEAD1]["na_why"] == "lead"
    assert c is not None


def test_thang_da_chot_giu_nguyen(client, clock):
    _jan_work(client, clock)
    clock.set(datetime(2027, 2, 3, 10, 0))
    a = login(client, "admin", "admin-test")
    chk = {i["k"]: i for i in a.get("/api/kpitotal/close/check?ym=2027-01").json()["items"]}
    assert chk["lead_wait"]["level"] == "ok"                                   # 03/02: kế hoạch tuần đã quá 48 giờ, tự tính
    before = {r["sale"]: r for r in a.get("/api/kpiscore?ym=2027-01").json()["rows"]}[LEAD1]["list"]
    assert a.post("/api/kpitotal/close", json={"ym": "2027-01"}).status_code == 200
    snap = json.loads(db.one("SELECT data FROM kpi_close WHERE ym='2027-01'")["data"])
    sr = {r["sale"]: r for r in snap["score"]["rows"]}[LEAD1]
    assert sr["list"] == before and sr["lead_todo"]["pct"] == before
    g = login(client, "bgd.1")                                                 # BGĐ chấm lại sau khi chốt: số chốt không đổi
    for d in ("2027-01-05", "2027-01-06", "2027-01-07"):
        assert g.post("/api/todolead/grade", json={"leader": LEAD1, "item": "daily_report", "period": d, "status": "pass"}).status_code == 200
    assert todo_lead.month_pcts([LEAD1], "2027-01")[LEAD1]["pct"] > before
    after = {r["sale"]: r for r in g.get("/api/kpiscore?ym=2027-01&_=2").json()["rows"]}[LEAD1]
    assert after["list"] == before and after["lead_todo"]["pct"] == before
    m = {x["sale"]: x for x in g.get("/api/todolead/month?ym=2027-01").json()["leaders"]}
    assert m[LEAD1]["kpi"]["pct"] == before and m[LEAD1]["sum"]["pct"] > before


def test_nhac_viec_va_ban_thu_khong_nhac(client, clock, monkeypatch):
    _seed()
    _target("Sale A", "2027-01", "2027-01-02T10:00")
    now = datetime(2027, 1, 4, 9, 30)                                          # thứ Hai, ngày 04: chỉ tiêu, kế hoạch tháng, kế hoạch tuần
    clock.set(now)
    monkeypatch.setattr(config, "TEST_MODE", True)
    assert todo_lead.remind(now) == 0 and not db.rows("SELECT 1 FROM notifications")
    monkeypatch.setattr(config, "TEST_MODE", False)
    sent = todo_lead.remind(now)
    N = db.rows("SELECT username, text, link FROM notifications ORDER BY id")
    assert sent == 6 and {n["username"] for n in N} == {"lead.1", "lead.2"} and all(n["link"] == "#tasks?tab=tdl" for n in N)
    t1 = [n["text"] for n in N if n["username"] == "lead.1"]
    assert any("chỉ tiêu tháng 01/2027" in t and "Sale B" in t for t in t1) and any("kế hoạch tháng" in t for t in t1)
    assert any("kế hoạch tuần" in t for t in t1) and not any("Zalo" in t for t in t1)
    assert todo_lead.remind(now) == 0                                          # mỗi mốc một lần
    assert todo_lead.remind(datetime(2027, 1, 10, 10, 0)) == 0                 # Chủ nhật
    assert todo_lead.remind(datetime(2027, 1, 5, 8, 0)) == 0                   # chưa tới 9h
    clock.set(datetime(2027, 1, 5, 9, 0))
    login(client, "lead.1").post("/api/todolead/form", json={"item": "plan_month", "period": "2027-01", "submit": True,
                                                             "data": {"goal": "a", "focus": "b", "assign": {"Sale A": "c"}}})
    got = _new_notes(datetime(2027, 1, 5, 9, 30))                              # thứ Ba: không nhắc kế hoạch tuần; lead.1 đã nộp kế hoạch tháng
    assert sorted(u for u, _ in got) == ["lead.1", "lead.2", "lead.2"]
    assert not any("kế hoạch tuần" in t for _, t in got) and not any(u == "lead.1" and "kế hoạch tháng" in t for u, t in got)
    assert notify.AREA_LINK["todolead"] == "#tasks?tab=tdl"


def _new_notes(now):
    n0 = db.one("SELECT COALESCE(MAX(id),0) m FROM notifications")["m"]
    todo_lead.remind(now)
    return [(r["username"], r["text"]) for r in db.rows("SELECT username, text FROM notifications WHERE id>? ORDER BY id", (n0,))]


def test_quan_ly_sua_danh_sach_viec(client, clock):
    _seed()
    clock.set(datetime(2027, 1, 6, 9, 0))
    g = login(client, "bgd.1")
    items = [{"k": "plan_week", "name": "Kế hoạch tuần của team", "req": "Trọng tâm", "due": 1, "on": True}, {"k": "review", "on": False},
             {"k": "", "name": "Đi thị trường cùng sale", "freq": "week", "due": 2, "step": 3, "req": "Ghi khách đã gặp"}]
    r = g.post("/api/todolead/items", json={"items": items, "from": "2027-01-01"})
    assert r.status_code == 200
    C = {i["k"]: i for i in r.json()["cfg"]["items"]}
    assert C["plan_week"]["name"] == "Kế hoạch tuần của team" and C["plan_week"]["due"] == 1 and not C["review"]["on"]
    assert C["c1"]["form"] == "note" and C["c1"]["step"] == 3 and C["targets"]["due"] == 5
    I = _items(g, LEAD1, "2027-01-06")
    assert "review" not in I and I["c1"]["due"] == "2027-01-06" and I["plan_week"]["due"] == "2027-01-05"
    c = login(client, "lead.1")
    assert c.post("/api/todolead/form", json={"item": "c1", "period": "2027-01-06", "submit": True, "data": {"content": "Gặp 3 khách"}}).status_code == 200
    assert _items(c, LEAD1, "2027-01-06")["c1"]["status"] == "wait"
    assert json.loads(db.get_meta("todo_lead_cfg"))["from"] == "2027-01-01"


def test_tab_giao_dien_va_luoi_todo_sale(client, clock):
    _seed()
    clock.set(datetime(2027, 1, 4, 9, 0))
    d = login(client, "lead.1").get("/api/todo?d=2027-01-04").json()
    assert d["lead_from"] == "2027-01-01" and d["auto"] == [LEAD1]               # lưới to-do sale: trưởng nhóm vẫn tự ĐẠT, giao diện đổi sang liên kết
    assert login(client, "lead.1").get("/api/todo/month?ym=2027-01").json()["lead_from"] == "2027-01-01"
    # tab "To-do leader" cạnh "To-do list sale" trong Công việc; chỉ trưởng nhóm sale / BGĐ / quản lý thấy
    assert "['td','To-do list sale',null]" in SRC and "'tdl','To-do leader'" in SRC
    assert "const tdlCan=" in SRC and "async function tdlLoad(" in SRC and "id=\"tdlWrap\"" in SRC
    assert "(k==='tasks'&&hasPg('kpi')&&(isAdmin()||state.user.role==='lead'||" in SRC   # BGĐ chưa có trang Công việc vẫn vào được tab này
    assert "todolead:'#tasks?tab=tdl'" in SRC and "todolead:['tasks'" in SRC
    assert "d.lead_from" in SRC                                                 # lưới to-do sale: dòng trưởng nhóm từ 01/2027 → liên kết
    assert "LT=L.filter(s=>!tdoLd(d,s.sale,S.d))" in SRC                        # … và không đếm vào ô tổng của ngày
    assert "return tdlCan()?` <button type=\"button\" class=\"tag info tdlgo\"" in SRC   # sale (không mở được To-do leader): chỉ chữ, không nút
    assert "if(it.rule==='grade'&&hasPg('tasks'))" in SRC                     # BGĐ chưa có trang Công việc: không có nút sang To-do list sale
    assert "if(['open','td','tdl','cn'].includes(hq))" in SRC                   # #tasks?tab=… chỉ nhận tab có thật
    assert "class=\"f tdllf\"" in SRC and "lead_from:Object.fromEntries(" in SRC   # ⚙ ngày bắt đầu tính riêng của trưởng nhóm mới
    assert "<details class=\"tdlrpd\"${innerWidth>640?' open':''}>" in SRC   # điện thoại: bảng từng người thu gọn, nút Đã xem ngay dưới số team
    # trợ lý ảo, sổ tay, sao lưu
    assert ai_view.VIEWS["todo_leader"][0] == "/api/todolead" and ai_view.VIEWS["todo_leader_thang"][2] == ["ym"]
    assert ai_view.VIEWS["todo_leader_bao_cao_ngay"][2] == ["leader", "d"] and "To-do leader" in ai_view.SO_TAY
    assert {"tdl_forms", "tdl_grades", "tdl_confirms", "tdl_reviews", "tdl_auto", "tdl_remind"} <= set(backup.TABLES)
    assert "todo_lead_cfg" in backup.SETTING_KEYS
    from app import live, main_auth
    assert main_auth.pages_for("/api/todolead/month") == {"tasks", "kpi"} and live.area_of("/api/todolead/grade") == "todolead"


def test_check_in_sua_sau_khi_nop_giu_so_luc_nop_va_chu_nhat_khong_tinh(client, clock):
    _seed()
    clock.set(datetime(2027, 1, 8, 15, 0))
    c = login(client, "lead.1")
    body = {"item": "checkin", "period": "2027-01-04", "submit": True, "data": {"comment": "Tuần ổn", "adjust": "Gọi khách cũ"}}
    assert c.post("/api/todolead/form", json=body).status_code == 200
    n0 = json.loads(db.one("SELECT data FROM tdl_forms WHERE item='checkin'")["data"])["nums"]
    _target("Sale A", "2027-01", "2027-01-02T10:00", v=60e6)                   # số tuần đổi sau khi nộp
    clock.set(datetime(2027, 1, 8, 16, 0))
    assert c.post("/api/todolead/form", json={**body, "data": {"comment": "Tuần ổn, sửa lời", "adjust": "Gọi khách cũ"}}).status_code == 200
    d = json.loads(db.one("SELECT data FROM tdl_forms WHERE item='checkin'")["data"])
    assert d["comment"] == "Tuần ổn, sửa lời" and d["nums"] == n0                # BGĐ duyệt theo số lúc nộp lần đầu
    assert c.get(f"/api/todolead/form?leader={LEAD1}&item=checkin&period=2027-01-04").json()["pre"]["nums"] == n0
    # Chủ nhật không có việc hằng ngày (kể cả gọi thẳng theo đường dẫn)
    g = login(client, "bgd.1")
    f = g.get(f"/api/todolead/form?leader={LEAD1}&item=daily_report&period=2027-01-10").json()
    assert f["inst"]["status"] == "na" and f["inst"]["why"] == "Chủ nhật" and not f["can_grade"]
    assert g.post("/api/todolead/grade", json={"leader": LEAD1, "item": "daily_report", "period": "2027-01-10", "status": "fail",
                                               "note": "x"}).status_code == 409


def test_truong_nhom_moi_tinh_tu_ngay_rieng(client, clock):
    _seed()
    clock.set(datetime(2027, 1, 20, 9, 0))
    g = login(client, "bgd.1")
    assert {x["sale"]: x["from"] for x in g.get("/api/todolead/items").json()["leaders"]} == {LEAD1: "", LEAD2: ""}
    assert g.post("/api/todolead/items", json={"items": [], "lead_from": {LEAD2: "15/01/2027"}}).status_code == 400
    r = g.post("/api/todolead/items", json={"items": [], "lead_from": {LEAD2: "2027-01-15", LEAD1: ""}})
    assert r.status_code == 200 and r.json()["cfg"]["lead_from"] == {LEAD2: "2027-01-15"} and r.json()["cfg"]["from"] == "2026-12-01"
    I = _items(g, LEAD2, "2027-01-14")                                          # trước ngày lên trưởng nhóm: không tính, không CHƯA ĐẠT
    assert I["daily_report"]["status"] == "na" and "bắt đầu tính của trưởng nhóm này" in I["daily_report"]["why"]
    assert I["targets"]["status"] == I["plan_month"]["status"] == I["plan_week"]["status"] == "na"     # hạn 05/01, thứ Hai 11/01
    assert I["checkin"]["due"] == "2027-01-15" and I["checkin"]["status"] == "fail"           # check-in thứ Sáu 15/01: đã là trưởng nhóm
    assert _items(g, LEAD2, "2027-01-15")["daily_report"]["status"] == "fail"   # từ ngày đó tính như thường
    assert _items(g, LEAD1, "2027-01-14")["daily_report"]["status"] == "fail"   # trưởng nhóm khác: theo ngày chung
    m = {x["sale"]: x["sum"] for x in g.get("/api/todolead/month?ym=2027-01").json()["leaders"]}
    assert m[LEAD2]["fail"] < m[LEAD1]["fail"]
    assert g.post("/api/todolead/items", json={"items": [], "lead_from": {LEAD2: ""}}).json()["cfg"]["lead_from"] == {}


def test_su_kien_tuc_thi_khong_toi_sale_va_truong_nhom_khac(client, clock):
    """Lời BGĐ chấm / nhắc việc To-do leader đi qua luồng cập nhật tức thì: chỉ người được báo và BGĐ / quản lý nhận, sale không."""
    from app import live
    from app.main_auth import resolve
    _seed()
    clock.set(datetime(2027, 1, 5, 9, 0))
    ev = {"area": "todolead", "text": "Sếp Một chấm To-do leader: CHƯA ĐẠT — lý do", "notify": ["lead.1"], "target": None}
    assert live._visible(ev, resolve("lead.1")) and live._visible(ev, resolve("bgd.1")) and live._visible(ev, {"username": "x", "role": "admin"})
    assert not live._visible(ev, resolve("sale.a")) and not live._visible(ev, resolve("lead.2"))
    assert live._visible({**ev, "area": "todo"}, resolve("sale.a"))             # khu vực khác giữ như cũ
    seq = {u: login(client, u).get("/api/live/poll").json()["seq"] for u in ("sale.a", "lead.1")}
    g = login(client, "bgd.1")
    assert g.post("/api/todolead/grade", json={"leader": LEAD1, "item": "daily_report", "period": "2027-01-04", "status": "fail",
                                               "note": "Không xem báo cáo"}).status_code == 200
    got = {u: [e for e in login(client, u).get(f"/api/live/poll?since={seq[u]}").json()["events"] if e["area"] == "todolead"]
           for u in seq}
    assert got["sale.a"] == [] and any("Không xem báo cáo" in (e["text"] or "") for e in got["lead.1"])


def test_chi_bgd_duyet_ke_toan_chi_xem(client, clock):
    """Người dùng chốt 29/12: "CRM tự chấm + BGĐ duyệt" — kế toán (quyền manage) xem mọi trưởng nhóm nhưng không duyệt / không sửa ⚙."""
    _seed()
    clock.set(datetime(2027, 1, 4, 8, 0))
    c = login(client, "lead.1")
    assert c.post("/api/todolead/form", json={"item": "plan_week", "period": "2027-01-04", "submit": True,
                                              "data": {"focus": "Đẩy hàng mới", "tasks": "A: 20 khách cũ"}}).json()["status"] == "sent"
    add_user("kt.1", role="accountant", dept="KT", display_name="Kế Toán Một")
    k = login(client, "kt.1")
    d = k.get("/api/todolead?d=2027-01-04").json()
    assert [x["sale"] for x in d["leaders"]] == [LEAD1, LEAD2] and d["me"]["all"] and not d["me"]["grader"]
    assert k.get(f"/api/todolead/report?leader={LEAD2}").status_code == 200
    f = k.get(f"/api/todolead/form?leader={LEAD1}&item=plan_week&period=2027-01-04").json()
    assert not f["can_grade"] and f["data"]["focus"] == "Đẩy hàng mới"
    body = {"leader": LEAD1, "item": "plan_week", "period": "2027-01-04", "status": "pass"}
    r = k.post("/api/todolead/grade", json=body)
    assert r.status_code == 403 and "BGĐ" in r.json()["detail"]
    assert k.get("/api/todolead/items").status_code == 403
    assert k.post("/api/todolead/items", json={"items": []}).status_code == 403
    g = login(client, "bgd.1")
    d = g.get("/api/todolead?d=2027-01-04").json()
    assert d["me"]["grader"] and d["me"]["all"]
    assert g.get(f"/api/todolead/form?leader={LEAD1}&item=plan_week&period=2027-01-04").json()["can_grade"]
    assert g.post("/api/todolead/grade", json=body).status_code == 200
    assert g.get("/api/todolead/items").status_code == 200
    a = login(client, "admin", "admin-test")
    assert a.get("/api/todolead?d=2027-01-04").json()["me"]["grader"]
    assert "me.all&&L.length>1" in SRC and "<h3>BGĐ duyệt</h3>" in SRC   # chip trưởng nhóm / báo cáo cho người xem; ô duyệt chỉ BGĐ
