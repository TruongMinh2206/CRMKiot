"""Báo cáo KPI năng suất theo kỳ: mỗi việc thuộc đúng một nhóm (đã làm / đang làm / quá hạn / chưa nhận),
số đếm ở bảng tổng hợp = số dòng chi tiết, Excel xuất ra một trang tính duy nhất."""
from io import BytesIO

from openpyxl import load_workbook

from app import db, work
from conftest import add_user

PERIOD = "dept=HCNS&from_d=2026-12-07&to_d=2026-12-11"      # T2 → T6, "bây giờ" = 11/12 9:00


def _seed():
    work._people_cache[1] = None
    add_user("nv1", role="sale", dept="HCNS", display_name="Nhân viên 1")
    items = [  # code, status, assigned, accepted, due, done
        ("A", "approved", "2026-12-07T08:00", "2026-12-07T08:00", "2026-12-09T17:00", "2026-12-08T10:00"),   # đã làm
        ("B", "review", "2026-12-09T08:00", "2026-12-09T08:00", "2026-12-12T17:00", "2026-12-10T10:00"),     # đã làm (chờ duyệt)
        ("C", "doing", "2026-12-08T08:00", "2026-12-08T09:00", "2026-12-20T17:00", None),                    # đang làm
        ("D", "doing", "2026-12-07T08:00", "2026-12-07T09:00", "2026-12-09T17:00", None),                    # quá hạn
        ("E", "new", "2026-12-10T08:00", None, "2026-12-15T17:00", None),                                    # chưa nhận
        ("F", "approved", "2026-12-01T08:00", "2026-12-01T08:00", "2026-12-01T17:00", "2026-12-01T16:00"),  # xong trước kỳ → không tính
        ("G", "new", "2026-12-12T08:00", None, "2026-12-15T17:00", None),                                    # giao sau kỳ → không tính
        ("H", "stopped", "2026-12-07T08:00", None, "2026-12-08T17:00", None),                                # đã dừng → không tính
        ("I", "approved", "2026-12-03T08:00", "2026-12-14T08:00", "2026-12-08T17:00", "2026-12-15T10:00"),  # nhận + xong sau kỳ → cuối kỳ đang quá hạn
        ("J", "approved", "2026-12-03T08:00", "2026-12-03T08:00", "2026-12-08T17:00", "2026-12-14T10:00"),  # xong sau kỳ nhưng có giờ chia vào kỳ → đã làm
    ]
    with db.cursor() as con:
        for code, st, asg, acc, due, done in items:
            con.execute("""INSERT INTO work_items(code,dept,title,assigner,assignee,difficulty,hours,assigned_at,accepted_at,due_at,done_at,status)
                           VALUES(?,'HCNS',?,'admin','nv1',2,2,?,?,?,?,?)""", (code, "Việc " + code, asg, acc, due, done, st))


def test_moi_viec_mot_nhom_va_so_dem_khop_chi_tiet(admin):
    _seed()
    r = admin.get(f"/api/work/kpi/detail?who=nv1&{PERIOD}").json()["row"]
    got = {it["code"]: it["group"] for it in r["items_all"]}
    assert got == {"A": "done", "B": "done", "C": "doing", "D": "over", "E": "new", "I": "over", "J": "done"}
    assert (r["n_done"], r["n_doing"], r["overdue_open"], r["not_accepted"], r["n_total"]) == (3, 1, 2, 1, 7)
    assert r["n_total"] == len(r["items_all"])
    k = admin.get(f"/api/work/kpi?{PERIOD}").json()["rows"]
    assert [x["n_total"] for x in k if x["username"] == "nv1"] == [7]


def test_xuat_excel_mot_trang_tinh(admin):
    _seed()
    res = admin.get(f"/api/work/kpi/export?who=nv1&{PERIOD}")
    assert res.status_code == 200, res.text
    wb = load_workbook(BytesIO(res.content))
    assert len(wb.sheetnames) == 1
    cells = [c for row in wb.active.iter_rows(values_only=True) for c in row if c is not None]
    assert "Chi tiết việc trong kỳ (7 việc)" in cells
    for code in "ABCDEIJ":
        assert code in cells
    assert "F" not in cells and "G" not in cells and "H" not in cells


def test_dashboard_cong_viec_theo_quyen(admin, client):
    """BGĐ / quản trị: toàn công ty; trưởng phòng: chỉ phòng mình; nhân viên: không xem; phòng không có người duyệt được đánh dấu."""
    from conftest import login
    _seed()                                                   # nv1 thuộc HCNS, 7 việc trong kỳ
    add_user("tp.hc", role="head", dept="HCNS", display_name="TP HCNS")
    add_user("kt1", role="accountant", dept="KT", display_name="Kế toán 1")
    work._people_cache[1] = None
    d = admin.get(f"/api/work/overview?from_d=2026-12-07&to_d=2026-12-11").json()
    codes = {x["code"]: x for x in d["depts"]}
    assert {"HCNS", "KT"} <= set(codes) and d["all"]
    assert codes["HCNS"]["n_total"] == 7 and codes["HCNS"]["approver"] is True
    assert codes["KT"]["approver"] is False                  # Kế toán chưa có trưởng phòng / leader
    tp = login(client, "tp.hc").get("/api/work/overview?from_d=2026-12-07&to_d=2026-12-11").json()
    assert [x["code"] for x in tp["depts"]] == ["HCNS"] and all(p["dept"] == "HCNS" for p in tp["people"])
    assert login(client, "nv1").get("/api/work/overview").status_code == 403


def test_truong_phong_hcns_xem_kpi_moi_phong_chi_xem(admin, client, monkeypatch):
    """Quyền kpi_all (mặc định nhóm Trưởng phòng HCNS): xem KPI năng suất / KPI chỉ tiêu / tổng quan của mọi phòng,
    không duyệt, không sửa, không thấy việc hay bảng Phân công của phòng khác. Trưởng phòng thường vẫn chỉ phòng mình."""
    import json
    from app import ai, main_auth
    from conftest import login
    _seed()                                                   # nv1 thuộc HCNS
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert "kpi_all" in R["hcns_lead"]["perms"] and "task_all" not in R["hcns_lead"]["perms"]
    assert "kpi_all" not in R["head"]["perms"] and "kpi_all" in main_auth.PERMS
    add_user("tp.hcns", role="hcns_lead", dept="HCNS", display_name="TP HCNS")
    add_user("tp.mkt", role="head", dept="MKT", display_name="TP MKT")
    add_user("mkt1", role="mkt", dept="MKT", display_name="MKT 1")
    work._people_cache[1] = None
    with db.cursor() as con:
        con.execute("""INSERT INTO work_items(code,dept,title,assigner,assignee,difficulty,hours,assigned_at,accepted_at,due_at,done_at,status)
                       VALUES('M1','MKT','Việc MKT','tp.mkt','mkt1',2,2,'2026-12-07T08:00','2026-12-07T08:00','2026-12-12T17:00','2026-12-10T10:00','review')""")
        mid = con.execute("SELECT id FROM work_items WHERE code='M1'").fetchone()["id"]
        gid = con.execute("""INSERT INTO kpi_goals(name,target,unit,is_pct,weight,kind,pos,dept,ym,username,created,created_by)
                             VALUES('Bài đăng',5,'bài',0,1,'kpi',0,'MKT','2026-12','mkt1','2026-12-01','tp.mkt')""").lastrowid
    q = "from_d=2026-12-07&to_d=2026-12-11"
    h = login(client, "tp.hcns")
    me = h.get("/api/work/meta").json()["me"]
    assert me["kpi_all"] is True and me["all"] is False
    ov = h.get(f"/api/work/overview?{q}").json()
    assert {"HCNS", "MKT"} <= {x["code"] for x in ov["depts"]} and ov["all"]
    k = h.get(f"/api/work/kpi?dept=MKT&{q}").json()
    assert {r["username"] for r in k["rows"]} == {"mkt1", "tp.mkt"} and k["manager_view"]     # cả phòng MKT, không chỉ mình
    assert h.get(f"/api/work/kpi/detail?who=mkt1&dept=MKT&{q}").status_code == 200
    assert h.get(f"/api/work/kpi/export?dept=MKT&{q}").status_code == 200
    g = h.get("/api/wkgoal?dept=MKT&ym=2026-12").json()
    assert g["can"]["manage"] is False and [p["can_edit"] for p in g["people"]] == [False]
    assert h.get("/api/wkgoal/logs?dept=MKT&ym=2026-12").status_code == 200
    assert h.get("/api/wkgoal/board?dept=MKT&ym=2026-12").status_code == 200
    assert h.get("/api/wkgoal/assign?dept=MKT").status_code == 403         # Phân công không phải KPI
    # chỉ xem: không duyệt việc, không điền kết quả / khoá tháng phòng khác, không thấy việc của phòng khác
    # (đặt chỉ tiêu phòng khác là quyền riêng kpi_goal_all — xem test_truong_phong_hcns_dat_chi_tieu_moi_phong)
    assert h.post(f"/api/work/{mid}/act", json={"action": "approve"}).status_code == 403
    assert h.post("/api/wkgoal/val", json={"goal_id": gid, "week": 1, "value": 3}).status_code == 403
    assert h.post("/api/wkgoal/month", json={"dept": "MKT", "ym": "2026-12", "locked": True}).status_code == 403
    assert all(it["dept"] == "HCNS" for it in h.get("/api/work?view=team&state=all").json()["items"])
    # phòng mình vẫn quản lý như trước
    assert h.get("/api/wkgoal?dept=HCNS&ym=2026-12").json()["can"]["manage"] is True
    # trợ lý: KPI giờ đọc được phòng khác (việc vẫn khoá theo phòng mình)
    seen = []
    monkeypatch.setattr(ai, "run_tool", lambda name, args: seen.append((name, args.get("dept"))) or "{}")
    u = main_auth.resolve("tp.hcns")
    ai._run_one(u, "", {"name": "work_kpi", "input": {"dept": "MKT"}}, [])
    ai._run_one(u, "", {"name": "work_tasks", "input": {"dept": "MKT"}}, [])
    assert seen == [("work_kpi", "MKT"), ("work_tasks", "HCNS")]
    # trưởng phòng thường (không có kpi_all): chỉ phòng mình
    m = login(client, "tp.mkt")
    assert m.get("/api/work/meta").json()["me"]["kpi_all"] is False
    assert [x["code"] for x in m.get(f"/api/work/overview?{q}").json()["depts"]] == ["MKT"]
    assert m.get(f"/api/work/kpi?dept=HCNS&{q}").json()["rows"] == []
    assert m.get(f"/api/work/kpi/detail?who=nv1&dept=HCNS&{q}").status_code == 403
    assert m.get("/api/wkgoal?dept=HCNS&ym=2026-12").status_code == 403
    # nâng cấp một lần: DB trước bản này được cấp; quản trị bỏ quyền ở Phân quyền thì khởi động lại không tự thêm lại
    def perms():
        return json.loads(db.one("SELECT perms FROM roles WHERE code='hcns_lead'")["perms"])
    with db.cursor() as con:
        con.execute("DELETE FROM meta WHERE key='kpi_all_v1'")
        con.execute("UPDATE roles SET perms=? WHERE code='hcns_lead'", (json.dumps([p for p in perms() if p != "kpi_all"]),))
    main_auth.seed_roles()
    assert "kpi_all" in perms()
    with db.cursor() as con:
        con.execute("UPDATE roles SET perms=? WHERE code='hcns_lead'", (json.dumps([p for p in perms() if p != "kpi_all"]),))
    main_auth.seed_roles()
    assert "kpi_all" not in perms()
    from app import backup
    assert "kpi_all_v1" in backup.SETTING_KEYS


# ---------------------------------------------------------------------------
# Quyền kpi_goal_all: đặt chỉ tiêu KPI (tab KPI chỉ tiêu) cho mọi phòng — mặc định nhóm Trưởng phòng HCNS
# ---------------------------------------------------------------------------
G = "/api/wkgoal/goal"


def _goal(**kw):
    return {"dept": "MKT", "ym": "2026-12", "username": "mkt1", "name": "Bài đăng", "target": 5, "weight": 0.5, **kw}


def _seed_goal_all():
    add_user("tp.hcns", role="hcns_lead", dept="HCNS", display_name="TP HCNS")
    add_user("nv.hcns", role="hcns", dept="HCNS", display_name="NV HCNS")
    add_user("tp.mkt", role="head", dept="MKT", display_name="TP MKT")
    add_user("mkt1", role="mkt", dept="MKT", display_name="MKT 1")
    add_user("mkt2", role="mkt", dept="MKT", display_name="MKT 2")
    add_user("kt1", role="accountant", dept="KT", display_name="Kế toán 1")
    add_user("sale.a", role="sale", dept="SALE", sale_name="Sale A", display_name="Sale A")
    work._people_cache[1] = None


def _month(c, dept="MKT", ym="2026-12"):
    r = c.get(f"/api/wkgoal?dept={dept}&ym={ym}")
    assert r.status_code == 200, r.text
    return r.json()


def _cfg(dept, ym):
    import json
    r = db.one("SELECT data FROM dept_docs WHERE dept=? AND key=?", (dept, "kpi:" + ym))
    return json.loads(r["data"]) if r else {}


def test_truong_phong_hcns_dat_chi_tieu_moi_phong(client):
    """Trưởng phòng HCNS (quyền kpi_goal_all) thêm / sửa / xoá / chép chỉ tiêu và sửa KPI trưởng phòng của phòng khác, chỉ cho nhân sự
    phòng đó; không điền kết quả tuần, ghi chú, minh chứng / lỗi trừ điểm thay, không khoá tháng, không nạp cả tháng, không sửa kết quả
    tiêu chí trưởng phòng đã điền."""
    from app import main_auth
    from conftest import login
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert "kpi_goal_all" in main_auth.PERMS and "kpi_goal_all" in R["hcns_lead"]["perms"]
    assert not {"kpi_goal_all", "task_all"} & set(R["head"]["perms"]) and "kpi_goal_all" not in R["accountant"]["perms"]
    _seed_goal_all()
    h = login(client, "tp.hcns")
    me = h.get("/api/work/meta").json()["me"]
    assert me["kpi_goal_all"] is True and me["kpi_all"] is True and me["all"] is False
    g = _month(h)
    assert g["can"] == {"manage": False, "goal": True, "goal_locked": False} and g["mgr"]["show"] is True
    assert {s["username"] for s in g["staff"]} == {"tp.mkt", "mkt1", "mkt2"}          # ô chọn nhân sự: người phòng MKT
    # thêm / sửa chỉ tiêu — chỉ cho nhân sự đang ở phòng đó, phòng đang bật Giao việc
    r = h.post(G, json=_goal())
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    assert h.post(G, json=_goal(username="sale.a")).status_code == 400              # không phải nhân sự MKT
    assert h.post(G, json=_goal(username="tp.hcns")).status_code == 400             # không tự đặt chỉ tiêu cho mình ở phòng khác
    assert h.post(G, json=_goal(dept="KHONGCO")).status_code == 403
    with db.cursor() as con:
        con.execute("UPDATE work_depts SET active=0 WHERE code='KHO'")
    assert h.post(G, json=_goal(dept="KHO")).status_code == 403                    # phòng đã tắt Giao việc
    assert h.post(G, json={"id": gid, "name": "Bài đăng fanpage", "target": 6, "weight": 0.4, "username": "mkt2"}).status_code == 200
    row = db.one("SELECT * FROM kpi_goals WHERE id=?", (gid,))
    assert (row["name"], row["target"], row["weight"], row["username"], row["dept"], row["created_by"]) == \
           ("Bài đăng fanpage", 6, 0.4, "mkt2", "MKT", "tp.hcns")
    assert h.post(G, json={"id": gid, "name": "X", "target": 6, "weight": 0.4, "username": "sale.a"}).status_code == 400
    assert [p["can_edit"] for p in _month(h)["people"]] == [False]                  # ô kết quả tuần vẫn chỉ xem
    # trưởng phòng MKT điền kết quả, ghi lỗi, đặt một tiêu chí KPI trưởng phòng điền tay — như cũ
    m = login(client, "tp.mkt")
    assert m.post("/api/wkgoal/val", json={"goal_id": gid, "week": 1, "value": 4}).status_code == 200
    assert m.post("/api/wkgoal/log", json={"goal_id": gid, "kind": "minus", "text": "Đăng trễ", "d": "2026-12-08", "amount": 1}).status_code == 200
    lid = db.one("SELECT id FROM kpi_logs WHERE goal_id=?", (gid,))["id"]
    assert m.post("/api/wkgoal/month", json={"dept": "MKT", "ym": "2026-12", "mgr": [
        {"name": "Bình quân nhân viên", "weight": 60, "auto": "avg"}, {"name": "Báo cáo đúng hạn", "weight": 40, "result": 90}]}).status_code == 200
    # trưởng phòng HCNS không làm thay: kết quả tuần, ghi chú, minh chứng / lỗi, khoá tháng, nạp cả tháng, điểm danh, phân công
    h = login(client, "tp.hcns")
    assert h.post("/api/wkgoal/val", json={"goal_id": gid, "week": 2, "value": 3}).status_code == 403
    assert h.post("/api/wkgoal/note", json={"goal_id": gid, "note": "x"}).status_code == 403
    assert h.post("/api/wkgoal/log", json={"goal_id": gid, "kind": "minus", "text": "Lỗi", "d": "2026-12-08"}).status_code == 403
    assert h.post("/api/wkgoal/log", json={"goal_id": gid, "kind": "proof", "text": "Bài", "d": "2026-12-08"}).status_code == 403
    assert h.post("/api/wkgoal/log", json={"id": lid, "void": 1}).status_code == 403
    assert h.post("/api/wkgoal/log", json={"id": lid, "delete": True}).status_code == 403
    for locked in (True, False):
        assert h.post("/api/wkgoal/month", json={"dept": "MKT", "ym": "2026-12", "locked": locked}).status_code == 403
    assert h.post("/api/wkgoal/month", json={"dept": "MKT", "ym": "2026-12", "locked": True, "mgr": []}).status_code == 403
    assert h.post("/api/wkgoal/import", json={"dept": "MKT", "ym": "2026-12", "people": []}).status_code == 403
    assert h.post("/api/wkgoal/board/day", json={"dept": "MKT", "d": "2026-12-08", "text": "x"}).status_code == 403
    assert h.post("/api/wkgoal/assign", json={"dept": "MKT", "cols": [], "rows": []}).status_code == 403
    assert [r["value"] for r in db.rows("SELECT value FROM kpi_vals WHERE goal_id=?", (gid,))] == [4]
    assert db.one("SELECT note FROM kpi_goals WHERE id=?", (gid,))["note"] in (None, "")
    assert len(db.rows("SELECT 1 FROM kpi_logs WHERE goal_id=?", (gid,))) == 1 and _cfg("MKT", "2026-12").get("locked") is None
    # KPI trưởng phòng: sửa tên / trọng số, thêm bớt tiêu chí, người tính bình quân — kết quả trưởng phòng đã điền giữ nguyên
    r = h.post("/api/wkgoal/month", json={"dept": "MKT", "ym": "2026-12", "avg_users": ["mkt2"], "mgr": [
        {"name": "Bình quân nhân viên", "weight": 50, "auto": "avg", "i": "0"},
        {"name": "Báo cáo tháng đúng hạn", "weight": 30, "result": 10, "i": "1"},
        {"name": "Tiêu chí mới", "weight": 20, "result": 77}]})
    assert r.status_code == 200, r.text
    assert _cfg("MKT", "2026-12") == {"avg_users": ["mkt2"], "mgr": [
        {"name": "Bình quân nhân viên", "weight": 50, "auto": "avg"},
        {"name": "Báo cáo tháng đúng hạn", "weight": 30, "result": 90},
        {"name": "Tiêu chí mới", "weight": 20, "result": None}]}
    # xoá chỉ tiêu (cùng số đã điền); chép bộ chỉ tiêu sang tháng còn trống (không chép kết quả)
    gid2 = h.post(G, json=_goal(name="Tin tuyển dụng")).json()["id"]
    with db.cursor() as con:
        con.execute("INSERT INTO kpi_vals(goal_id,week,value,updated,updated_by) VALUES(?,1,2,'2026-12-08','mkt1')", (gid2,))
    assert h.post(G, json={"id": gid2, "delete": True}).status_code == 200
    assert not db.one("SELECT 1 x FROM kpi_goals WHERE id=?", (gid2,)) and not db.one("SELECT 1 x FROM kpi_vals WHERE goal_id=?", (gid2,))
    r = h.post("/api/wkgoal/copy", json={"dept": "MKT", "from_ym": "2026-12", "to_ym": "2027-01"})
    assert r.status_code == 200 and r.json()["copied"] == 1
    assert db.rows("SELECT username, name, created_by FROM kpi_goals WHERE dept='MKT' AND ym='2027-01'") == \
           [{"username": "mkt2", "name": "Bài đăng fanpage", "created_by": "tp.hcns"}]
    assert [x.get("result") for x in _cfg("MKT", "2027-01")["mgr"]] == [None, None, None]
    assert h.post("/api/wkgoal/copy", json={"dept": "MKT", "from_ym": "2026-12", "to_ym": "2027-01"}).status_code == 400  # tháng đã có chỉ tiêu
    # phòng mình (HCNS): như trước — quản lý cả kết quả tuần, khoá tháng; tháng khoá vẫn sửa được chỉ tiêu
    assert _month(h, "HCNS")["can"] == {"manage": True, "goal": True, "goal_locked": False}
    hid = h.post(G, json=_goal(dept="HCNS", username="nv.hcns")).json()["id"]
    assert h.post("/api/wkgoal/val", json={"goal_id": hid, "week": 2, "value": 3}).status_code == 200
    assert h.post("/api/wkgoal/month", json={"dept": "HCNS", "ym": "2026-12", "locked": True}).status_code == 200
    assert h.post(G, json={"id": hid, "name": "Bài đăng", "target": 4, "weight": 0.5}).status_code == 200
    assert _month(h, "HCNS")["can"] == {"manage": True, "goal": True, "goal_locked": False}


def test_dat_chi_tieu_moi_phong_thang_da_khoa(client):
    """Tháng của phòng đã khoá: người đặt chỉ tiêu mọi phòng không thêm / sửa / xoá / chép / sửa KPI trưởng phòng được (409, nhờ trưởng
    phòng mở khoá); trưởng phòng phòng đó vẫn sửa như trước; mở khoá xong thì sửa lại được."""
    from conftest import login
    _seed_goal_all()
    m = login(client, "tp.mkt")
    gid = m.post(G, json=_goal()).json()["id"]
    assert m.post("/api/wkgoal/month", json={"dept": "MKT", "ym": "2026-12", "locked": True}).status_code == 200
    assert m.post("/api/wkgoal/month", json={"dept": "MKT", "ym": "2027-02", "locked": True}).status_code == 200    # tháng trống đã khoá
    h = login(client, "tp.hcns")
    g = _month(h)
    assert g["locked"] is True and g["can"] == {"manage": False, "goal": False, "goal_locked": True}
    for url, body in ((G, _goal()), (G, {"id": gid, "name": "Y", "target": 1, "weight": 1}), (G, {"id": gid, "delete": True}),
                      ("/api/wkgoal/month", {"dept": "MKT", "ym": "2026-12", "mgr": [{"name": "Y", "weight": 100}]}),
                      ("/api/wkgoal/month", {"dept": "MKT", "ym": "2026-12", "avg_users": []}),
                      ("/api/wkgoal/copy", {"dept": "MKT", "from_ym": "2026-12", "to_ym": "2027-02"})):
        r = h.post(url, json=body)
        assert r.status_code == 409 and "nhờ trưởng phòng mở khoá" in r.json()["detail"], (url, body, r.text)
    assert db.one("SELECT name FROM kpi_goals WHERE id=?", (gid,))["name"] == "Bài đăng"
    assert not db.one("SELECT 1 x FROM kpi_goals WHERE ym='2027-02'") and _cfg("MKT", "2026-12") == {"locked": True}
    m = login(client, "tp.mkt")
    assert _month(m)["can"] == {"manage": True, "goal": True, "goal_locked": False}
    assert m.post(G, json={"id": gid, "name": "Bài đăng fanpage", "target": 7, "weight": 0.5}).status_code == 200   # trưởng phòng vẫn sửa
    assert m.post("/api/wkgoal/month", json={"dept": "MKT", "ym": "2026-12", "locked": False}).status_code == 200
    h = login(client, "tp.hcns")
    assert _month(h)["can"]["goal"] is True
    assert h.post(G, json={"id": gid, "name": "Bài đăng fanpage", "target": 8, "weight": 0.5}).status_code == 200
    assert db.one("SELECT target FROM kpi_goals WHERE id=?", (gid,))["target"] == 8


def test_dat_chi_tieu_moi_phong_nguoi_khac_va_nang_cap(client):
    """Trưởng phòng thường, kế toán, nhân viên không đặt chỉ tiêu phòng khác. Bước nâng cấp một lần kpi_goal_all_v1 cấp quyền cho nhóm
    Trưởng phòng HCNS, quản trị bỏ ở Phân quyền thì không tự thêm lại; bỏ quyền thì trưởng phòng HCNS lại chỉ xem (kpi_all).
    Chỉ có kpi_goal_all (không kpi_all): vẫn xem / đặt chỉ tiêu ở tab KPI chỉ tiêu, không mở KPI năng suất phòng khác."""
    import json
    from app import backup, main_auth
    from conftest import login
    _seed_goal_all()
    h = login(client, "tp.hcns")
    hid = h.post(G, json=_goal(dept="HCNS", username="nv.hcns")).json()["id"]
    mid = h.post(G, json=_goal()).json()["id"]
    # trưởng phòng MKT (nhóm head): chỉ phòng mình, không xem / sửa chỉ tiêu HCNS
    m = login(client, "tp.mkt")
    assert m.get("/api/work/meta").json()["me"]["kpi_goal_all"] is False
    assert m.get("/api/wkgoal?dept=HCNS&ym=2026-12").status_code == 403
    assert m.post(G, json=_goal(dept="HCNS", username="nv.hcns")).status_code == 403
    assert m.post(G, json={"id": hid, "name": "X", "target": 1, "weight": 1}).status_code == 403
    assert m.post(G, json={"id": hid, "delete": True}).status_code == 403
    assert m.post("/api/wkgoal/copy", json={"dept": "HCNS", "from_ym": "2026-12", "to_ym": "2027-03"}).status_code == 403
    assert m.post("/api/wkgoal/month", json={"dept": "HCNS", "ym": "2026-12", "mgr": []}).status_code == 403
    # kế toán, nhân viên: không đặt chỉ tiêu
    for u in ("kt1", "mkt1"):
        c = login(client, u)
        assert c.get("/api/work/meta").json()["me"]["kpi_goal_all"] is False
        assert c.post(G, json=_goal()).status_code == 403 and c.post(G, json={"id": mid, "delete": True}).status_code == 403
        assert c.post("/api/wkgoal/copy", json={"dept": "MKT", "from_ym": "2026-12", "to_ym": "2027-03"}).status_code == 403
    assert _month(c)["can"] == {"manage": False, "goal": False, "goal_locked": False}         # mkt1 xem phòng mình
    assert db.one("SELECT COUNT(*) n FROM kpi_goals")["n"] == 2
    # nâng cấp một lần: DB trước bản này được cấp; chạy lại không thêm trùng; quản trị bỏ quyền thì khởi động lại không tự thêm lại
    def perms():
        return json.loads(db.one("SELECT perms FROM roles WHERE code='hcns_lead'")["perms"])
    with db.cursor() as con:
        con.execute("DELETE FROM meta WHERE key='kpi_goal_all_v1'")
        con.execute("UPDATE roles SET perms=? WHERE code='hcns_lead'", (json.dumps([p for p in perms() if p != "kpi_goal_all"]),))
    main_auth.seed_roles()
    assert perms().count("kpi_goal_all") == 1
    main_auth.seed_roles()
    assert perms().count("kpi_goal_all") == 1
    with db.cursor() as con:
        con.execute("UPDATE roles SET perms=? WHERE code='hcns_lead'", (json.dumps([p for p in perms() if p != "kpi_goal_all"]),))
    main_auth.seed_roles()
    assert "kpi_goal_all" not in perms() and "kpi_all" in perms()
    assert "kpi_goal_all_v1" in backup.SETTING_KEYS
    h = login(client, "tp.hcns")
    assert h.get("/api/work/meta").json()["me"]["kpi_goal_all"] is False
    assert _month(h)["can"] == {"manage": False, "goal": False, "goal_locked": False}         # vẫn xem được nhờ kpi_all
    assert h.post(G, json=_goal()).status_code == 403
    assert h.post(G, json={"id": mid, "name": "X", "target": 1, "weight": 1}).status_code == 403
    assert _month(h, "HCNS")["can"]["goal"] is True                                           # phòng mình vẫn như cũ
    # chỉ có kpi_goal_all, không kpi_all
    with db.cursor() as con:
        con.execute("UPDATE roles SET perms=? WHERE code='hcns_lead'", (json.dumps([p for p in perms() if p != "kpi_all"] + ["kpi_goal_all"]),))
    me = h.get("/api/work/meta").json()["me"]
    assert me["kpi_goal_all"] is True and me["kpi_all"] is False
    assert _month(h)["can"]["goal"] is True and h.post(G, json=_goal(name="Video")).status_code == 200
    assert h.get("/api/work/kpi?dept=MKT&from_d=2026-12-01&to_d=2026-12-11").json()["rows"] == []
    assert [x["code"] for x in h.get("/api/work/overview").json()["depts"]] == ["HCNS"]          # tổng quan: chỉ phòng mình


def _node_wkg(js, tmp_path):
    """Chạy đúng các hàm tab KPI chỉ tiêu trong index.html (từ wkgN tới phần Nhật ký) bằng Node, API / DOM giả."""
    import json
    import re
    import shutil
    import subprocess
    import pytest
    from test_frontend import HTML
    if not shutil.which("node"):
        pytest.skip("Máy chưa cài Node.js")
    src = HTML.read_text(encoding="utf-8")
    a = src.index("\nconst wkgN=") + 1
    block = src[a:src.index("\n// --- Nhật ký của chỉ tiêu", a)]
    esc = next(x for x in src.split("\n") if x.startswith("const esc="))
    stub = """const R={sent:[]},EL={};const $=s=>EL[s]||(EL[s]={innerHTML:'',style:{}});const ic=n=>'['+n+']';let DATA=null;
const api=async(p,o)=>{if(o&&o.method){R.sent.push({p,b:o.body});return {ok:true}}return JSON.parse(JSON.stringify(DATA))};
const evModal=h=>{R.modal=h};const evRun=async(b,f)=>f();const toast=()=>{};const closeModal=()=>{};
const state={wk:{tab:'goal',gdept:'MKT',gym:'2026-12'},wkMeta:{me:{dept:'HCNS',kpi_all:true,kpi_goal_all:true,all:false},
  depts:[{code:'HCNS',name:'Hành chính – Nhân sự',active:1},{code:'MKT',name:'Marketing',active:1}]}};
const W=[{n:1,from:'2026-11-30',to:'2026-12-05',label:'30/11 – 05/12'},{n:2,from:'2026-12-07',to:'2026-12-12',label:'07/12 – 12/12'}];
const P=ce=>({username:'mkt1',name:'MKT 1',manager:false,goals:[{id:7,name:'Bài đăng',kind:'kpi',target:5,weight:0.5,unit:'bài',is_pct:0,mode:'manual',
  vals:{1:4},logs:{},auto:[],note:''}],total:80,rank:'Cần cải thiện',filled:1,n_kpi:1,weight_sum:0.5,info_total:null,prod:null,base:null,can_edit:ce,top:false,bonus:0,month:null});
const M=(can,locked,people)=>({dept:'MKT',ym:'2026-12',weeks:W,bonus:10,today:'2026-12-11',people,locked,months:['2026-12','2026-11'],
  mgr:{items:[{name:'Bình quân',weight:60,auto:'avg',result:80},{name:'Báo cáo đúng hạn',weight:40,result:90}],total:84,rank:'Cần cải thiện',avg_users:['mkt1'],show:true},
  can,me:'tp.hcns',cap:130,ranks:[],staff:[{username:'mkt1',name:'MKT 1',manager:false}]});
const show=async(k)=>{EL['#wkgMgr']={innerHTML:'',style:{}};await wkGoal();R[k]=EL['#wkBody'].innerHTML;R[k+'_mgr']=EL['#wkgMgr'].innerHTML;
  if(DATA.people.length){wkgMgrForm();R[k+'_form']=R.modal}};
"""
    f = tmp_path / "wkg.mjs"
    f.write_text(stub + esc + "\n" + re.search(r"const iso=d=>`[^`]*`;", src).group(0) + "\n" + block +
                 "\nawait (async()=>{" + js + "})();\nconsole.log(JSON.stringify(R));", encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


def test_giao_dien_kpi_chi_tieu_nguoi_dat_chi_tieu_moi_phong(tmp_path):
    """Tab KPI chỉ tiêu: người đặt chỉ tiêu mọi phòng thấy ＋ Thêm chỉ tiêu, bút sửa chỉ tiêu, Sửa KPI trưởng phòng (kết quả chỉ xem),
    Chép chỉ tiêu khi tháng trống — không thấy Khoá tháng, ô điền kết quả tuần, ghi chú; tháng đã khoá: nhắc nhờ trưởng phòng mở khoá.
    Trưởng phòng của phòng đó thấy đủ như trước. Chỉ có kpi_goal_all (không kpi_all) vẫn có nút chọn phòng."""
    r = _node_wkg("""
DATA=M({manage:false,goal:true,goal_locked:false},false,[P(false)]);await show('a');
globalThis.document={querySelectorAll:s=>s==='.mgU:checked'?[{value:'mkt1'}]:[[0,'Bình quân','50',1,''],[1,'Báo cáo tháng','30',0,null],[null,'Mới','20',0,null]].map(([i,n,w,au,res])=>
  ({dataset:i==null?{}:{i:String(i)},querySelector:c=>c==='.mgN'?{value:n,dataset:au?{auto:'avg'}:{}}:c==='.mgW'?{value:w}:c==='.mgR'&&res!=null?{value:res}:null}))};
await wkgMgrSave();
DATA=M({manage:false,goal:false,goal_locked:true},true,[P(false)]);await show('b');
DATA=M({manage:true,goal:true,goal_locked:false},false,[P(true)]);await show('c');
DATA=M({manage:false,goal:true,goal_locked:false},false,[]);await show('d');
DATA=M({manage:false,goal:false,goal_locked:true},true,[]);await show('e');
state.wkMeta.me={dept:'HCNS',kpi_all:false,kpi_goal_all:true,all:false};R.chips=wkgDepts('wkGoal',1);R.chips_pc=wkgDepts('wkAssign');
""", tmp_path)
    a, b, c = r["a"], r["b"], r["c"]
    # người đặt chỉ tiêu mọi phòng, tháng chưa khoá
    assert "＋ Thêm chỉ tiêu" in a and "wkgForm(7)" in a and "Bạn đặt chỉ tiêu cho phòng này" in a
    assert "wkgLock(" not in a and 'class="wkgi"' not in a and "wkgnote" not in a
    assert "wkgMgrForm()" in r["a_mgr"]
    f = r["a_form"]
    assert 'data-i="1"' in f and "90%" in f and "trưởng phòng điền" in f
    assert 'class="f mgR"' not in f and "class='f mgR'" not in f                    # kết quả tiêu chí trưởng phòng chỉ xem
    sent = r["sent"][0]
    assert sent["p"] == "/wkgoal/month" and "locked" not in sent["b"] and sent["b"]["avg_users"] == ["mkt1"]
    assert [(x["name"], x.get("i"), x.get("auto")) for x in sent["b"]["mgr"]] == [("Bình quân", "0", "avg"), ("Báo cáo tháng", "1", None), ("Mới", None, None)]
    # tháng đã khoá: không còn nút sửa, có lời nhắc
    assert "nhờ trưởng phòng mở khoá" in b and "＋ Thêm chỉ tiêu" not in b and "wkgForm(" not in b and "wkgLock(" not in b
    assert "wkgMgrForm()" not in r["b_mgr"]
    # trưởng phòng của phòng: như trước
    assert "＋ Thêm chỉ tiêu" in c and "wkgLock(1)" in c and "wkgForm(7)" in c and 'class="wkgi"' in c and "wkgnote" in c
    assert "Bạn đặt chỉ tiêu cho phòng này" not in c
    assert 'class="f mgR"' in r["c_form"] and "class='f mgR'" in r["c_form"] and "trưởng phòng điền" not in r["c_form"]
    # tháng trống: chép chỉ tiêu tháng trước; tháng trống đã khoá: nhắc mở khoá
    assert "wkgCopy('2026-11')" in r["d"] and "⧉ Chép chỉ tiêu từ tháng 11/2026" in r["d"]
    assert "wkgCopy(" not in r["e"] and "nhờ trưởng phòng mở khoá rồi mới đặt chỉ tiêu" in r["e"]
    # chỉ có kpi_goal_all: vẫn chọn được phòng ở KPI chỉ tiêu; Phân công vẫn chỉ phòng mình
    assert "state.wk.gdept='MKT'" in r["chips"] and r["chips_pc"] == ""
