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
