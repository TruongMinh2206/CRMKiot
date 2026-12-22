"""Giao việc đồng cấp: phòng nhận có quản lý thì chờ quản lý duyệt; phòng nhận không có người duyệt (vd. Kế toán) thì tự duyệt luôn."""
from app import db, work
from conftest import add_user, login


def test_giao_dong_cap_phong_khong_co_nguoi_duyet(client):
    add_user("hc.nv", role="hcns", dept="HCNS", display_name="NV HCNS")
    add_user("hc.nv2", role="hcns", dept="HCNS", display_name="NV HCNS 2")
    add_user("tp.hc", role="head", dept="HCNS", display_name="TP HCNS")          # quản lý giao việc phòng HCNS
    add_user("kt.nv", role="accountant", dept="KT", display_name="NV Kế toán")  # phòng KT không có quản lý giao việc
    work._people_cache[1] = None
    c = login(client, "hc.nv")
    body = {"title": "Đối chiếu phiếu chi", "peer": True, "hours": 1, "difficulty": 1, "due_at": "2026-12-15T17:00"}
    r = c.post("/api/work", json=dict(body, assignee="kt.nv")).json()
    assert r["status"] == "new"                                               # tự duyệt, vào thẳng danh sách người nhận
    it = db.one("SELECT * FROM work_items WHERE id=?", (r["id"],))
    assert it["dept"] == "KT" and it["source"] == "peer" and it["assigned_at"]
    assert "tự duyệt" in db.one("SELECT action FROM work_log WHERE item_id=?", (r["id"],))["action"]
    r2 = c.post("/api/work", json=dict(body, assignee="hc.nv2")).json()
    assert r2["status"] == "proposed"                                         # phòng có quản lý: vẫn chờ duyệt
    with db.cursor() as con:                                                  # đề nghị cũ đang kẹt ở phòng KT
        con.execute("""INSERT INTO work_items(code,dept,title,assigner,assignee,difficulty,hours,due_at,status,source,created_by)
                       VALUES('KT-OLD','KT','Việc cũ','hc.nv','kt.nv',1,1,'2026-12-15T17:00','proposed','peer','hc.nv')""")
    assert work.auto_peer_pending() == 1
    assert db.one("SELECT status FROM work_items WHERE code='KT-OLD'")["status"] == "new"
    assert db.one("SELECT status FROM work_items WHERE id=?", (r2["id"],))["status"] == "proposed"
