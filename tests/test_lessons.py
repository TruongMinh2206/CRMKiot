"""Bài Học: tạo đợt → gửi → tổng hợp, quyền xem, chống gửi trùng, góp ý gắn đúng bước, ID bước ổn định.
Toàn bộ tên người / phòng / sự kiện là dữ liệu giả."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from app import backup, db, lessons, main_auth, workflow
from conftest import add_user, login

L = "/api/wf/lessons"


@pytest.fixture()
def team(client):
    """sale1, sale2 + trưởng phòng sale; kho1, kho2 + trưởng phòng kho; bgd xem mọi phòng; la: trưởng phòng chưa gán phòng."""
    workflow._pcache.clear()
    for u, role, dept in (("sale1", "sale", "SALE"), ("sale2", "sale", "SALE"), ("tpsale", "head", "SALE"), ("kho1", "kho", "KHO"),
                          ("kho2", "kho", "KHO"), ("tpkho", "head", "KHO"), ("sep", "bgd", "BGD"), ("la", "head", "")):
        add_user(u, role=role, dept=dept, display_name=u.upper())
    with db.cursor() as con:
        con.execute("INSERT INTO events(id,name,date,lessons) VALUES(5,'Sự kiện thử','2026-12-01','Bài học chung')")
    return client


def _round(c, who="sep", **kw):
    r = login(c, who).post(f"{L}/rounds", json={"title": "Đợt thử", "deadline": "2026-12-20", "depts": ["SALE", "KHO"], **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _send(c, who, body, rid=None, **kw):
    return login(c, who).post(L, json={"body": body, "round_id": rid, **kw})


def _sum(c, who, **q):
    return login(c, who).get(f"{L}/summary", params=q)


def _ticket(c, tpl="hoankho", who="admin"):
    """Phiếu thử đang ở bước 2 của một quy trình."""
    tp = workflow.template(tpl)
    with db.cursor() as con:
        con.execute("""INSERT INTO wf_tickets(tpl,tver,code,title,step,status,created_by,created,rev,data)
                       VALUES(?,?,?,?,1,'open',?,'2026-12-11T09:00:00',1,'{}')""", (tpl, tp["ver"], f"T-{tpl}", "Phiếu thử", who))
        t = con.execute("SELECT last_insert_rowid() i").fetchone()["i"]
    return t


# ---------------------------------------------------------------------------
# Đợt → gửi → tổng hợp
# ---------------------------------------------------------------------------
def test_tron_luong_tao_dot_gui_tong_hop(team):
    c = team
    rid = _round(c, event_id=5, note="Viết ngắn")
    d = login(c, "sale1").get(L).json()
    assert [(r["id"], r["sent"], r["event_name"]) for r in d["rounds"]] == [(rid, 0, "Sự kiện thử")]
    assert c.get("/api/wf").json()["lessons"] == 1
    text = "  Dòng 1\n\n\tDòng 2 <b>đậm</b> & 'nháy'  \n"
    # người gửi / phòng / giờ gửi kèm trong yêu cầu đều bị bỏ qua: lấy từ tài khoản
    assert _send(c, "sale1", text, rid, username="kho1", dept="BGD", at="2020-01-01").json()["dup"] is False
    p = db.one("SELECT * FROM ls_posts")
    assert (p["username"], p["dept"], p["at"][:16], p["body"]) == ("sale1", "SALE", "2026-12-11T09:00", text)      # giữ đúng nguyên văn
    assert c.get("/api/wf").json()["lessons"] == 0
    s = _sum(c, "sep", show=rid).json()
    assert (s["round"]["sent"], s["round"]["total"], s["total"], s["posts"][0]["body"]) == (1, 6, 1, text)
    assert {m["username"]: m["posts"] for m in s["members"]} == {"sale1": 1, "sale2": 0, "tpsale": 0, "kho1": 0, "kho2": 0, "tpkho": 0}
    k = _sum(c, "sep", show=rid, dept="KHO").json()
    assert k["total"] == 0 and {m["dept"] for m in k["members"]} == {"KHO"}
    assert db.one("SELECT lessons FROM events WHERE id=5")["lessons"] == "Bài học chung"          # bài học chung của sự kiện giữ nguyên


def test_tu_nguyen_chi_can_noi_dung(team):
    assert _send(team, "kho1", "Tự góp").status_code == 200
    for bad in ("", "  \n ", None, 5):
        assert _send(team, "kho1", bad).status_code == 400
    assert _send(team, "kho1", "a" * (lessons.MAX_LEN + 1)).status_code == 400                    # quá dài: báo lỗi, không tự cắt
    assert _sum(team, "sep", show="free").json()["total"] == 1
    assert db.one("SELECT COUNT(*) n FROM ls_posts")["n"] == 1


def test_chong_gui_trung(team):
    rid = _round(team)
    a = _send(team, "sale1", "Nội dung A", rid).json()
    b = _send(team, "sale1", " Nội  dung A\n", rid).json()                                          # chỉ khác khoảng trắng
    assert b == {"ok": True, "id": a["id"], "dup": True}
    assert _send(team, "sale1", "Nội dung B", rid).json()["dup"] is False                            # bài khác trong cùng đợt vẫn gửi được
    assert _send(team, "sale1", "Nội dung A").json()["dup"] is False                                 # khác chỗ gửi (tự nguyện)
    assert _send(team, "sale2", "Nội dung A", rid).json()["dup"] is False                            # người khác
    u = {"username": "kho1", "display_name": "KHO1", "dept": "KHO"}
    with ThreadPoolExecutor(8) as ex:                                                                # bấm nhiều lần cùng lúc
        rs = list(ex.map(lambda _: lessons._insert(u, "lesson", "Cùng lúc", "free"), range(8)))
    assert sum(not r["dup"] for r in rs) == 1 and len({r["id"] for r in rs}) == 1


def test_han_dong_va_mo_lai_dot(team, clock):
    c, rid = team, _round(team)
    clock.set(datetime(2026, 12, 21, 8, 0))
    assert login(c, "sale1").get(L).json()["rounds"][0]["over"] is True
    assert _send(c, "sale1", "Gửi muộn", rid).status_code == 200                                    # quá hạn vẫn nhận, đánh dấu gửi sau hạn
    s = _sum(c, "sep", show=rid).json()
    assert s["posts"][0]["late"] and next(m for m in s["members"] if m["username"] == "sale1")["late"]
    assert login(c, "sep").post(f"{L}/rounds/{rid}", json={"closed": True}).status_code == 200
    assert _send(c, "sale2", "Muộn quá", rid).status_code == 400
    assert login(c, "sale2").get("/api/wf").json()["lessons"] == 0
    assert login(c, "sep").post(f"{L}/rounds/{rid}", json={"closed": False, "title": "Tên mới"}).status_code == 200
    assert _send(c, "sale2", "Kịp rồi", rid).status_code == 200


# ---------------------------------------------------------------------------
# Quyền
# ---------------------------------------------------------------------------
def test_nhan_vien_khong_tao_dot_khong_xem_tong_hop(team):
    rid = _round(team, depts=["SALE"])
    _send(team, "sale2", "Bí mật của sale2", rid)
    c = login(team, "sale1")
    assert c.post(f"{L}/rounds", json={"title": "x", "deadline": "2026-12-20", "depts": ["SALE"]}).status_code == 403
    assert c.post(f"{L}/rounds/{rid}", json={"closed": True}).status_code == 403
    for q in ({}, {"show": rid}, {"show": "free"}, {"show": "improve"}, {"dept": "SALE"}):
        assert c.get(f"{L}/summary", params=q).status_code == 403
    assert "Bí mật" not in c.get(L).text
    assert login(team, "kho1").get(L).json()["rounds"] == []
    assert _send(team, "kho1", "Chen vào", rid).status_code == 403                                   # không thuộc đợt
    assert _send(team, "kho1", "Chen vào", 999).status_code == 404
    team.cookies.clear()
    assert team.get(L).status_code == 401 and team.post(L, json={"body": "x"}).status_code == 401


def test_truong_phong_chi_trong_phong_minh(team):
    c, rid = team, _round(team)
    _send(c, "sale1", "Bài sale", rid)
    _send(c, "kho1", "Bài kho", rid)
    _send(c, "kho2", "Bài kho tự nguyện")
    r = _sum(c, "tpkho", show=rid)
    assert "Bài sale" not in r.text and "SALE1" not in r.text                                       # không lộ cả tên người phòng khác
    assert (r.json()["round"]["sent"], r.json()["round"]["total"]) == (1, 3)
    r = _sum(c, "tpkho", dept="SALE").json()
    assert (r["total"], r["depts"]) == (0, ["KHO"])
    assert _sum(c, "tpkho").json()["total"] == 2
    c = login(c, "tpkho")
    new = {"title": "Đợt kho", "deadline": "2026-12-20"}
    assert c.post(f"{L}/rounds", json={**new, "depts": ["SALE"]}).status_code == 403
    assert c.post(f"{L}/rounds", json={**new, "users": ["sale1"]}).status_code == 403
    assert c.post(f"{L}/rounds/{rid}", json={"title": "Đổi"}).status_code == 403                       # đợt người khác tạo
    own = c.post(f"{L}/rounds", json={**new, "depts": ["KHO"]}).json()
    assert own["members"] == 3 and c.post(f"{L}/rounds/{own['id']}", json={"closed": True}).status_code == 200
    assert _sum(c, "tpsale", show=own["id"]).status_code == 404                                     # phòng khác không thấy đợt này
    assert _sum(c, "la").status_code == 403                                                          # trưởng phòng chưa gán phòng: không xem gì


def test_kiem_du_lieu_tao_dot(team):
    c = login(team, "sep")
    ok = {"title": "Đợt", "deadline": "2026-12-20", "depts": ["KHO"], "users": ["kho1", "sale1"]}
    assert c.post(f"{L}/rounds", json=ok).json()["members"] == 4                                     # kho1 có trong cả phòng: tính một lần
    for bad in ({"title": " "}, {"deadline": ""}, {"deadline": "2026-12-01"}, {"depts": [], "users": []}, {"users": ["khong-co"]},
                {"event_id": 77}):
        assert c.post(f"{L}/rounds", json={**ok, **bad}).status_code == 400, bad
    assert c.get(f"{L}/summary", params={"show": "bậy"}).status_code == 400
    assert db.one("SELECT COUNT(*) n FROM ls_rounds")["n"] == 1


def test_quyen_mac_dinh_va_sao_luu(team):
    perms = {r["code"]: json.loads(r["perms"]) for r in db.rows("SELECT code, perms FROM roles")}
    assert "lesson_all" in perms["bgd"] and "lesson_manage" in perms["head"] and "lesson_all" not in perms["head"]
    assert not {"lesson_all", "lesson_manage"} & set(perms["sale"] + perms["kho"] + perms["mkt"] + perms["hcns"])
    assert {"lesson_all", "lesson_manage"} <= set(main_auth.PERMS)
    assert {"ls_rounds", "ls_members", "ls_posts"} <= set(backup.TABLES)


def test_tro_ly_ao_khong_doc_thang_bai_duc_rut():
    from app import ai
    assert {"ls_rounds", "ls_members", "ls_posts"} <= ai.DENY_TABLES


# ---------------------------------------------------------------------------
# Góp ý cải tiến từ phiếu
# ---------------------------------------------------------------------------
def _improve(c, who, tid, body="Nên chụp ảnh trước", **kw):
    return login(c, *who).post(f"{L}/tickets/{tid}", json={"body": body, **kw})


ADMIN = ("admin", "admin-test")


def test_gop_y_gan_phieu_quy_trinh_phien_ban_buoc(team):
    tid, tp = _ticket(team), workflow.template("hoankho")
    before = db.one("SELECT * FROM wf_tickets WHERE id=?", (tid,))
    assert _improve(team, ADMIN, tid, tpl="xld", tver=9, step_name="giả").json()["dup"] is False
    p = db.one("SELECT * FROM ls_posts")
    assert (p["ticket_id"], p["tpl"], p["tver"], p["step_no"], p["step_id"], p["step_name"]) == \
        (tid, "hoankho", 1, 2, tp["steps"][1]["id"], tp["steps"][1]["name"])
    assert _improve(team, ADMIN, tid).json()["dup"] is True
    assert _improve(team, ADMIN, tid, step_id=tp["steps"][0]["id"]).json()["dup"] is False             # cùng chữ, bước khác
    assert _improve(team, ADMIN, tid, step_id="s999").status_code == 400
    assert db.one("SELECT * FROM wf_tickets WHERE id=?", (tid,)) == before                            # góp ý không đụng vào phiếu
    assert workflow.template("hoankho")["steps"] == tp["steps"]                                       # và không tự vào hướng dẫn


def test_gop_y_khong_duoc_xem_phieu_thi_chan(team):
    tid = _ticket(team)
    t = workflow._ticket(tid)
    who = next(u for u in ("sale2", "kho2") if not workflow.can_see(main_auth.resolve(u), t))
    assert _improve(team, (who,), tid).status_code == 403
    assert _improve(team, (who,), 9999).status_code == 404
    assert db.one("SELECT COUNT(*) n FROM ls_posts")["n"] == 0


def test_quan_tri_quy_trinh_chi_xem_gop_y_quy_trinh_do(team):
    a, b = _ticket(team, "hoankho"), _ticket(team, "huydon")
    _improve(team, ADMIN, a, "Ý hoàn kho")
    _improve(team, ADMIN, b, "Ý huỷ đơn")
    _send(team, "sale1", "Bài tự nguyện")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.admins',json('{\"depts\":[],\"users\":[\"kho1\"]}')) WHERE code='hoankho'")
    assert login(team, "kho1").get(L).json()["can"] == {"create": False, "all": False, "summary": True, "queue": True, "dept": "KHO", "review": 0, "posts": 1, "ba": 0}
    s = _sum(team, "kho1").json()
    assert [p["body"] for p in s["posts"]] == ["Ý hoàn kho"] and s["improve_only"] and s["rounds"] == []


# ---------------------------------------------------------------------------
# ID bước ổn định
# ---------------------------------------------------------------------------
def _ids(code):
    return [s["id"] for s in workflow.template(code)["steps"]]


def _save(c, code, steps):
    r = login(c, *ADMIN).post(f"/api/wf/templates/{code}", json={"steps": steps})
    assert r.status_code == 200, r.text
    return workflow.template(code)


def test_id_buoc_giu_qua_doi_thu_tu_doi_ten_xoa_them(team):
    code = login(team, *ADMIN).post("/api/wf/templates", json={"name": "Thử ID", "grp": "Kế toán", "prefix": "TID"}).json()["code"]
    st = lambda n, **k: {"name": n, "mode": "do", "who": {"type": "creator"}, "hours": 1, **k}  # noqa: E731
    first = _ids(code)
    steps = workflow.template(code)["steps"]
    tp = _save(team, code, steps + [st("B"), st("C")])
    a, b, c_ = _ids(code)
    assert [a] == first and len({a, b, c_}) == 3
    tid = _ticket(team, code)                                                                           # phiếu ở bước 2 (B), phiên bản này
    ver = tp["ver"]
    _improve(team, ADMIN, tid)
    A, B, C = tp["steps"]
    tp = _save(team, code, [B, st("Mới"), {**A, "name": "A đổi tên"}])                              # đổi chỗ, đổi tên, thêm, bỏ C
    new = tp["steps"][1]["id"]
    assert _ids(code) == [b, new, a] and new not in (a, b, c_)
    assert tp["ver"] == ver + 1 and [s["id"] for s in tp["vers"][str(ver)]] == [a, b, c_]              # phiên bản cũ nguyên vẹn
    p = _sum(team, "sep", show="improve").json()["posts"][0]
    assert (p["step_no"], p["step_now"], p["step_name"], p["tver"], p["ver_now"]) == (2, 0, "B", ver, ver + 1)   # B nay là bước 1
    assert _improve(team, ADMIN, tid, "Bước đã bỏ", step_id=c_).status_code == 200                    # phiếu cũ vẫn góp ý được bước C
    assert _improve(team, ADMIN, tid, "Bước của bản mới", step_id=new).status_code == 400
    assert _sum(team, "sep", show="improve").json()["posts"][0]["step_now"] is None
    tp = _save(team, code, tp["steps"] + [st("D")])
    assert tp["steps"][-1]["id"] not in (a, b, c_, new)                                                # không dùng lại ID của bước đã xoá
    # trình duyệt mở bản cũ gửi các bước không có ID: khớp theo tên, không sinh ID / phiên bản mới
    n = workflow.template(code)["ver"]
    before = _ids(code)
    assert _save(team, code, [{k: v for k, v in s.items() if k != "id"} for s in tp["steps"]])["ver"] == n and _ids(code) == before
    # ID lạ hoặc trùng do trình duyệt gửi lên không được nhận
    tp = _save(team, code, [{**s, "id": before[0]} for s in tp["steps"]] + [st("E", id="s777")])
    assert len(set(_ids(code))) == len(before) + 1 and "s777" not in _ids(code)


def test_nang_cap_du_lieu_cu_chua_co_id(team):
    tid = _ticket(team, "huydon")
    strip = lambda L_: [{k: v for k, v in s.items() if k != "id"} for s in L_]  # noqa: E731
    old = strip(workflow.template("huydon")["steps"])
    v2 = [old[1], old[0], *old[2:]]                                                                    # bản 2: đảo hai bước đầu
    with db.cursor() as con:
        for r in con.execute("SELECT code, steps, vers FROM wf_templates").fetchall():
            con.execute("UPDATE wf_templates SET steps=?, vers=? WHERE code=?",
                        (json.dumps(strip(json.loads(r["steps"]))), json.dumps({k: strip(v) for k, v in json.loads(r["vers"]).items()}), r["code"]))
        con.execute("UPDATE wf_templates SET ver=2, steps=?, vers=? WHERE code='huydon'", (json.dumps(v2), json.dumps({"1": old, "2": v2})))
    tickets, vers = db.rows("SELECT * FROM wf_tickets"), {r["code"]: r["ver"] for r in db.rows("SELECT code, ver FROM wf_templates")}
    workflow.seed()
    tp = workflow.template("huydon")
    i1, i2 = [s["id"] for s in tp["vers"]["1"]], [s["id"] for s in tp["steps"]]
    assert i2 == [i1[1], i1[0], *i1[2:]] and tp["steps"] == tp["vers"]["2"]
    assert strip(tp["steps"]) == v2 and strip(tp["vers"]["1"]) == old                                  # nội dung bước không đổi
    assert db.rows("SELECT * FROM wf_tickets") == tickets                                             # phiếu cũ không đổi
    assert {r["code"]: r["ver"] for r in db.rows("SELECT code, ver FROM wf_templates")} == vers
    for t in db.rows("SELECT * FROM wf_templates"):
        ids = [s.get("id") for s in json.loads(t["steps"])]
        assert all(ids) and len(set(ids)) == len(ids), t["code"]
    snap = db.rows("SELECT code, steps, vers FROM wf_templates")
    workflow.seed()                                                                                    # chạy lại không đổi gì
    assert db.rows("SELECT code, steps, vers FROM wf_templates") == snap
    assert login(team, *ADMIN).get(f"/api/wf/tickets/{tid}").status_code == 200
    assert _improve(team, ADMIN, tid).status_code == 200
    assert db.one("SELECT step_id FROM ls_posts")["step_id"] == i1[1]


def test_doi_thu_tu_buoc_khong_gan_nham_quan_ly_buoc_cua_phieu_cu(team):
    """Phiếu chạy phiên bản cũ: người quản lý / người xem từng bước đi theo ID bước, không theo vị trí."""
    code = login(team, *ADMIN).post("/api/wf/templates", json={"name": "Thử vai", "grp": "Kế toán", "prefix": "TVAI"}).json()["code"]
    st = lambda n, u: {"name": n, "mode": "do", "who": {"type": "creator"}, "hours": 1, "admins": {"depts": [], "users": [u]}}  # noqa: E731
    tp = _save(team, code, [st("A", "sale1"), st("B", "kho1"), st("C", "kho2")])
    t = workflow._ticket(_ticket(team, code))
    A, B, C = tp["steps"]
    _save(team, code, [B, {**A, "admins": {"depts": [], "users": ["sale2"]}}])                      # đảo A–B, đổi quản lý A, bỏ C
    got = {s["name"]: s["admins"]["users"] for s in workflow.steps_of(t)}
    assert got == {"A": ["sale2"], "B": ["kho1"], "C": ["kho2"]}


def test_tien_do_dem_nguoi_khong_dem_bai(team):
    rid = _round(team, depts=["SALE"], users=["sale1", "kho1"])                                     # sale1 trùng phòng và cá nhân
    _send(team, "sale1", "Tài liệu muộn, thiếu hàng mẫu, chưa ai gọi lại khách", rid)
    _send(team, "sale1", "Bài thứ hai", rid)
    _send(team, "sale2", "Bài tự do")
    s = _sum(team, "sep", show=rid).json()
    assert (s["round"]["sent"], s["round"]["total"], s["total"]) == (1, 4, 2)
    assert [(m["username"], m["posts"]) for m in s["members"] if m["posts"]] == [("sale1", 2)]
    assert login(team, "sale2").get(L).json()["rounds"][0]["sent"] == 0                             # bài tự do không tính cho đợt
