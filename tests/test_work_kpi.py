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
    # chỉ xem: không duyệt việc, không đặt / điền chỉ tiêu, không thấy việc của phòng khác
    assert h.post(f"/api/work/{mid}/act", json={"action": "approve"}).status_code == 403
    assert h.post("/api/wkgoal/goal", json={"dept": "MKT", "ym": "2026-12", "username": "mkt1", "name": "X", "target": 1, "weight": 1}).status_code == 403
    assert h.post("/api/wkgoal/val", json={"goal_id": gid, "week": 1, "value": 3}).status_code == 403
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
