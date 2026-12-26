"""Phân quyền Quy trình và Bài Học (Sprint 4.2): ô Quy trình có hiệu lực thật, tách xem và thao tác, phạm vi team / phòng / công ty, BA. Dữ liệu giả."""
import json

import pytest

from app import db, live, main_auth, workflow
from conftest import add_user, login
from test_lessons_ai import ADMIN, L, env, save  # noqa: F401 — env là fixture dùng chung
from test_lessons_form import gui
from test_lessons_review import ticket, tips
from test_lessons_triage import Y, dich, hang, lam, rows
from test_lessons_ui import DAU, node
from test_wf_kanban import khoi, node_chay

W = "/api/wf"
KHONG_VAO = ("", "/count", "/my", "/lessons/summary", "/lessons/ideas")          # Bài Học của mình thì ai cũng vào được (test_lessons_moi.py)


def nhom(code, perms=(), pages=("workflow",), scope="all"):
    """Một nhóm quyền giả với đúng các ô này."""
    with db.cursor() as con:
        con.execute("DELETE FROM roles WHERE code=?", (code,))
        con.execute("INSERT INTO roles(name,pages,scope,perms,code,builtin,position) VALUES(?,?,?,?,?,0,99)",
                    ("Nhóm " + code, json.dumps(list(pages)), scope, json.dumps(list(perms)), code))
    workflow._pcache.clear()


def nguoi(u, perms=(), dept="", sale=None, **kw):
    nhom("n_" + u, perms, **kw)
    add_user(u, role="n_" + u, dept=dept, sale_name=sale, display_name=u.upper())
    workflow._pcache.clear()


def bat(c, on=True, **kw):
    return login(c, *ADMIN).post(f"{W}/access", json={"on": on, "confirm": True, **kw})


def ma(c, who, path, **q):
    return login(c, who).get(W + path, params=q).status_code


def thay(c, who):
    """Mã các phiếu người này thấy trên bảng."""
    r = login(c, who).get(f"{W}/board", params={"tpl": c.code})
    assert r.status_code == 200, r.text
    return {t["code"] for t in db.rows("SELECT * FROM wf_tickets") if f'"{t["code"]}"' in r.text}


def ma_phieu(tid):
    return db.one("SELECT code FROM wf_tickets WHERE id=?", (tid,))["code"]


def teams(**kw):
    with db.cursor() as con:
        con.executemany("INSERT OR REPLACE INTO teams(sale,team) VALUES(?,?)", [(s, t) for t, L_ in kw.items() for s in L_])
    workflow._pcache.clear()


def giao_ba(c, *us):
    r = login(c, *ADMIN).post(f"{W}/templates/{c.code}", json={"cfg": {"designers": {"depts": [], "users": list(us)}}})
    assert r.status_code == 200, r.text


@pytest.fixture()
def hai_team(env):  # noqa: F811
    """Hai team cùng phòng SALE, và một người phòng KHO. Mỗi người giữ một phiếu. Ô Quy trình đã có hiệu lực."""
    for u, s in (("a1", "Sale A1"), ("a2", "Sale A2"), ("b1", "Sale B1")):
        nguoi(u, dept="SALE", sale=s)
    nguoi("k1", dept="KHO")
    teams(A=["Sale A1", "Sale A2", "Sale LA"], B=["Sale B1"])
    env.t = {u: ma_phieu(ticket(env, "In tài liệu", who=u)) for u in ("a1", "a2", "b1", "k1")}
    bat(env)
    return env


# ---------------------------------------------------------------------------
# Ô Quy trình và cách chuyển đổi
# ---------------------------------------------------------------------------
def test_cach_cu_ai_cung_vao_duoc_bat_len_thi_theo_o_tich_tat_di_nhu_truoc(env):  # noqa: F811
    nguoi("co")
    nguoi("khong", pages=("events",))
    tid = ticket(env, "In tài liệu", who="khong")
    truoc = db.rows("SELECT * FROM roles ORDER BY code")
    assert all(ma(env, u, p) == 200 for u in ("co", "khong") for p in ("", "/count", "/lessons"))
    assert "workflow" in login(env, "khong").get("/api/me").json()["pages"]

    v = login(env, *ADMIN).get(f"{W}/access").json()
    g = next(g for g in v["groups"] if g["code"] == "n_khong")
    assert not v["on"] and (g["users"], g["busy"]) == (1, [{"name": "KHONG", "n": 1}]) and "n_co" not in {g["code"] for g in v["groups"]}
    assert bat(env, confirm=False).status_code == 409 and db.get_meta(main_auth.WF_ACCESS) != "on"
    assert bat(env).status_code == 200

    assert all(ma(env, "khong", p) == 403 for p in (*KHONG_VAO, f"/tickets/{tid}")) and ma(env, "khong", "/report", tpl=env.code) == 403
    assert ma(env, "khong", "/lessons") == 200
    assert login(env, "khong").post(f"{W}/tickets/{tid}/move", json={"to": "next", "rev": 1}).status_code == 403
    assert "workflow" not in login(env, "khong").get("/api/me").json()["pages"]
    assert all(ma(env, "co", p) == 200 for p in ("", "/count", "/lessons"))

    assert bat(env, False).status_code == 200
    assert ma(env, "khong", f"/tickets/{tid}") == 200 and db.rows("SELECT * FROM roles ORDER BY code") == truoc


def test_chi_quan_tri_doi_duoc_hieu_luc(env):  # noqa: F811
    nguoi("ql", ("wf_manage", "lesson_all", "wf_view_all", "wf_ba_all"))
    assert ma(env, "ql", "/access") == 403 and login(env, "ql").post(f"{W}/access", json={"on": True}).status_code == 403
    assert login(env, *ADMIN).post(f"{W}/access", json={"on": "x"}).status_code == 400


def test_khong_vao_duoc_thi_khong_nhan_bao(env):  # noqa: F811
    nguoi("co")
    nguoi("khong", pages=("events",))
    bat(env)

    class R:
        class state:
            live = None
    workflow._set_live(R, "Có phiếu", "khong", ["co", "khong"])
    assert (R.state.live["target"], R.state.live["notify"]) == (None, ["co"])
    ev = {"area": "wf", "text": "x"}
    assert live._visible(ev, main_auth.resolve("co")) and not live._visible(ev, main_auth.resolve("khong"))


def test_luu_o_quy_trinh_va_quyen_moi_qua_cai_dat(env):  # noqa: F811
    nhom("moi", pages=())
    c = login(env, *ADMIN)
    r = c.post("/api/roles", json={"roles": [{"code": "moi", "name": "Mới", "pages": ["workflow", "bay"], "perms": ["wf_view_dept", "bay"], "scope": "all"}]})
    assert r.status_code == 200, r.text
    x = db.one("SELECT * FROM roles WHERE code='moi'")
    assert (json.loads(x["pages"]), json.loads(x["perms"])) == (["workflow"], ["wf_view_dept"])
    d = c.get("/api/users").json()
    assert next(r["lv"] for r in d["roles"] if r["code"] == "moi") == {"wf": "dept", "ls": "give"}
    assert [[o["name"] for o in g["opts"]] for g in d["lvs"]] == [["Không vào", "Làm việc được giao", "Xem phiếu phòng mình", "Thiết kế quy trình", "Quản lý toàn bộ"],
                                                                 ["Góp bài", "Quản lý phòng mình", "Quản lý mọi phòng"]]
    assert set(d["lv_perms"]) == {p for p in main_auth.PERMS if p.startswith(("wf_", "lesson_"))}


def test_quyen_moi_khong_tu_cap_cho_nhom_nao():
    moi = set().union(*main_auth.LEVEL_PERMS.values()) - {"wf_manage", "lesson_manage", "lesson_all"}
    assert all(not moi & set(r[4]) for r in main_auth.DEFAULT_ROLES if r[0] != "admin")


# ---------------------------------------------------------------------------
# Phạm vi xem phiếu
# ---------------------------------------------------------------------------
def test_nhan_vien_chi_thay_phieu_cua_minh(hai_team):
    c = hai_team
    assert thay(c, "a1") == {c.t["a1"]}
    assert ma(c, "a1", "/report", tpl=c.code) == 403


def test_leader_chi_thay_team_thieu_team_khong_mo_rong(hai_team):
    c = hai_team
    nguoi("la", ("wf_view_team",), dept="SALE", sale="Sale LA")
    nguoi("lx", ("wf_view_team",), dept="SALE", sale="Sale LX")          # chưa xếp team
    nguoi("ly", ("wf_view_team",), dept="SALE")                          # chưa có tên sale
    assert thay(c, "la") == {c.t["a1"], c.t["a2"]}
    assert ma(c, "la", "/report", tpl=c.code) == 200
    for u in ("lx", "ly"):
        assert thay(c, u) == set() and ma(c, u, "/report", tpl=c.code) == 403
    tid = db.one("SELECT id FROM wf_tickets WHERE code=?", (c.t["b1"],))["id"]
    assert ma(c, "la", f"/tickets/{tid}") == 403


def test_leader_team_khong_dieu_phoi_cheo_team(hai_team):
    c = hai_team
    save(c, c.code, [{"name": "Phòng làm", "mode": "do", "who": {"type": "dept", "value": "SALE"}, "hours": 1}])
    nguoi("la", ("wf_view_team", "work_manage", "work_assign"), dept="SALE", sale="Sale LA")
    ta, tb = (ticket(c, "Phòng làm", who=u) for u in ("a1", "b1"))
    giao = lambda t: login(c, "la").post(f"{W}/tickets/{t}/assign", json={"assignee": "a2", "rev": 1}).status_code  # noqa: E731
    assert giao(tb) == 403 and giao(ta) == 200


def test_truong_phong_thay_phong_minh_khong_thay_phong_khac(hai_team):
    c = hai_team
    nguoi("tp", ("wf_view_dept",), dept="SALE")
    nguoi("tp0", ("wf_view_dept",))                                      # chưa gán phòng
    assert thay(c, "tp") == {c.t["a1"], c.t["a2"], c.t["b1"]} and thay(c, "tp0") == set()
    tid = db.one("SELECT id FROM wf_tickets WHERE code=?", (c.t["k1"],))["id"]
    assert ma(c, "tp", f"/tickets/{tid}") == 403


def test_bgd_xem_tat_ca_nhung_khong_thao_tac(hai_team):
    c = hai_team
    nguoi("gd", ("wf_view_all", "lesson_view_all"), dept="KT")
    assert thay(c, "gd") == set(c.t.values()) and ma(c, "gd", "/report", tpl=c.code) == 200
    t = db.one("SELECT * FROM wf_tickets WHERE code=?", (c.t["a1"],))
    for p, b in (("move", {"to": "next"}), ("assign", {"assignee": "a2"}), ("due", {"due": "2026-12-30T10:00"})):
        assert login(c, "gd").post(f"{W}/tickets/{t['id']}/{p}", json={**b, "rev": t["rev"]}).status_code == 403, p
    assert login(c, "gd").post(f"{W}/templates/{c.code}", json={"name": "Khác"}).status_code == 403
    assert login(c, "gd").post(f"{W}/templates", json={"name": "Khác"}).status_code == 403
    assert db.one("SELECT * FROM wf_tickets WHERE id=?", (t["id"],)) == t


def test_phong_bgd_khong_con_tu_xem_tat_ca_khi_da_bat(hai_team):
    c = hai_team
    nguoi("bg", dept="BGD")
    bat(c, False)
    assert thay(c, "bg") == set(c.t.values())                            # cách cũ giữ nguyên
    assert "BG" in login(c, *ADMIN).get(f"{W}/access").json()["boss"]
    bat(c)
    assert thay(c, "bg") == set()
    nhom("n_bg", ("wf_view_all",))
    assert thay(c, "bg") == set(c.t.values())


# ---------------------------------------------------------------------------
# BA
# ---------------------------------------------------------------------------
def test_ba_chi_thiet_ke_quy_trinh_duoc_giao(hai_team):
    c = hai_team
    nguoi("ba", ("wf_ba",), dept="KT")
    url, ten = f"{W}/templates/{c.code}", {"name": "Tên BA đặt"}
    assert login(c, "ba").post(url, json=ten).status_code == 403
    giao_ba(c, "ba")
    assert login(c, "ba").post(url, json=ten).status_code == 200 and workflow.template(c.code)["name"] == "Tên BA đặt"
    assert thay(c, "ba") == set() and ma(c, "ba", "/report", tpl=c.code) == 403                      # thiết kế không kèm xem phiếu
    t = db.one("SELECT * FROM wf_tickets WHERE code=?", (c.t["a1"],))
    assert ma(c, "ba", f"/tickets/{t['id']}") == 403
    assert login(c, "ba").post(f"{W}/tickets/{t['id']}/move", json={"to": "next", "rev": 1}).status_code == 403
    assert login(c, "ba").post(f"{url}/state", json={"active": 0}).status_code == 403


def test_ba_khong_tu_doi_duoc_quyen(hai_team):
    c = hai_team
    nguoi("ba", ("wf_ba",), dept="KT")
    giao_ba(c, "ba")
    tp = workflow.template(c.code)
    me = {"depts": [], "users": ["ba"]}
    steps = [{**s, "admins": me, "watchers": me} for s in tp["steps"]]
    r = login(c, "ba").post(f"{W}/templates/{c.code}", json={"steps": steps, "cfg": {"admins": me, "watch": me, "viewers": me, "public": True, "auto": True}})
    assert r.status_code == 200, r.text
    sau = workflow.template(c.code)
    assert sau["cfg"] == tp["cfg"] and not any(s.get("admins") or s.get("watchers") for s in sau["steps"])


def test_ba_tao_quy_trinh_moi_va_phu_trach_quy_trinh_do(env):  # noqa: F811
    nguoi("ba", ("wf_ba",), dept="KT")
    r = login(env, "ba").post(f"{W}/templates", json={"name": "Quy trình BA", "grp": "Khác", "prefix": "QTBA"})
    assert r.status_code == 200, r.text
    code, me = r.json()["code"], main_auth.resolve("ba")
    assert workflow.can_design(me, workflow.template(code)) and not workflow.is_admin(me, workflow.template(code))
    assert not workflow.can_design(me, workflow.template(env.code))
    nguoi("nv")
    assert login(env, "nv").post(f"{W}/templates", json={"name": "Không được"}).status_code == 403


def test_ba_nhan_de_nghi_khong_doc_bai_goc(env):  # noqa: F811
    c = env
    nguoi("ba", ("wf_ba", "lesson_round_all"), dept="KT")
    nguoi("ba2", ("wf_ba",), dept="KT")                                  # BA nhưng không được giao quy trình này
    giao_ba(c, "ba")
    pid = gui(login(c, "sale1"), Y).json()["id"]
    a, b = [x["id"] for x in rows(pid)][:2]
    for i, kw in ((a, {**dich(c), "step_id": None, "kind": "edit"}), (b, {"kind": "new"})):
        assert lam(c, i, "ack").status_code == 200
        r = lam(c, i, "propose", title="Đề nghị", reason="Cần sửa", **kw)
        assert r.status_code == 200, r.text
    assert ma(c, "ba", f"/lessons/posts/{pid}") == 403
    q = hang(c, "ba", state="build")
    assert {x["id"] for x in q["items"]} == {a, b} and Y["good"][0] not in json.dumps(q, ensure_ascii=False)
    assert {x["id"] for x in hang(c, "ba2", state="build")["items"]} == {b}
    rv = db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (a,))["rev"]
    nhan = lambda u: login(c, u).post(f"{L}/ideas/{a}/proposal", json={"action": "accept", "rev": rv}).status_code  # noqa: E731
    assert nhan("ba2") in (403, 404) and nhan("ba") == 200


def test_ba_tao_dot_thay_tien_do_khong_thay_bai(env):  # noqa: F811
    c = env
    nguoi("ba", ("wf_ba", "lesson_round_all"), dept="KT")
    r = login(c, "ba").post(f"{L}/rounds", json={"title": "Đợt của BA", "deadline": "2026-12-20", "depts": ["SALE"]})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert gui(login(c, "sale1"), Y, rid).status_code == 200
    s = login(c, "ba").get(f"{L}/summary", params={"show": rid})
    assert s.status_code == 200 and not s.json()["read"] and s.json()["posts"] == []
    assert not any(t in s.text for g in Y.values() for t in g) and "SALE1" in s.text
    assert ma(c, "ba", f"/lessons/rounds/{rid}/report") in (403, 404)


# ---------------------------------------------------------------------------
# Bài Học
# ---------------------------------------------------------------------------
def test_xem_bai_theo_team_phong_cong_ty(hai_team):
    c = hai_team
    P = {u: gui(login(c, u), Y).json()["id"] for u in ("a1", "b1", "k1")}
    nguoi("la", ("lesson_view_team",), dept="SALE", sale="Sale LA")
    nguoi("lx", ("lesson_view_team",), dept="SALE")
    nguoi("tp", ("lesson_view_dept",), dept="SALE")
    nguoi("gd", ("lesson_view_all",), dept="BGD")
    doc = lambda u: {k for k, p in P.items() if ma(c, u, f"/lessons/posts/{p}") == 200}  # noqa: E731
    assert (doc("la"), doc("lx"), doc("tp"), doc("gd"), doc("a2")) == ({"a1"}, set(), {"a1", "b1"}, set(P), set())
    assert ma(c, "a1", f"/lessons/mine/{P['a1']}") == 200 and ma(c, "a1", f"/lessons/mine/{P['b1']}") in (403, 404)


def test_xem_khong_kem_xet_va_tao_dot(env):  # noqa: F811
    c = env
    pid = gui(login(c, "sale1"), Y).json()["id"]
    i = rows(pid)[0]["id"]
    nguoi("xem", ("lesson_view_all",), dept="KT")
    nguoi("xet", ("lesson_view_all", "lesson_review"), dept="KT")
    dot = {"title": "Đợt", "deadline": "2026-12-20", "depts": ["SALE"]}
    assert lam(c, i, "ack", who="xem").status_code in (403, 404)
    assert login(c, "xem").post(f"{L}/posts/{pid}/analyze").status_code == 403
    assert login(c, "xem").get(L).json()["can"]["review"] is None
    assert lam(c, i, "ack", who="xet").status_code == 200
    assert all(login(c, u).post(f"{L}/rounds", json=dot).status_code == 403 for u in ("xem", "xet"))


def test_chi_co_quyen_xet_ma_khong_co_pham_vi_xem_thi_khong_xet_duoc(env):  # noqa: F811
    i = rows(gui(login(env, "sale1"), Y).json()["id"])[0]["id"]
    nguoi("xet", ("lesson_review",), dept="SALE")
    assert lam(env, i, "ack", who="xet").status_code in (403, 404)


def test_truong_phong_tao_dot_va_xet_bai_phong_minh(env):  # noqa: F811
    c = env
    nguoi("tp", ("lesson_view_dept", "lesson_round_dept", "lesson_review"), dept="SALE")
    nguoi("k1", dept="KHO")
    s, k = (rows(gui(login(c, u), Y).json()["id"])[0]["id"] for u in ("sale1", "k1"))
    dot = lambda d: login(c, "tp").post(f"{L}/rounds", json={"title": "Đợt", "deadline": "2026-12-20", "depts": [d]}).status_code  # noqa: E731
    assert (dot("SALE"), dot("KHO")) == (200, 403)
    assert lam(c, s, "ack", who="tp").status_code == 200 and lam(c, k, "ack", who="tp").status_code in (403, 404)


def test_ap_dung_luu_y_can_quyen_nguon_va_dich(env):  # noqa: F811
    c = env
    i = rows(gui(login(c, "sale1"), Y).json()["id"])[0]["id"]
    nguoi("nguon", ("lesson_view_all", "lesson_review"), dept="KT")
    nguoi("dich", ("wf_ba_all",), dept="KT")
    nguoi("ca2", ("lesson_view_all", "lesson_review", "wf_ba"), dept="KT")
    duyet = lambda u: lam(c, i, "approve", who=u, note="Đóng hàng từ hôm trước", **dich(c)).status_code  # noqa: E731
    assert duyet("nguon") == 403 and duyet("dich") in (403, 404) and duyet("ca2") == 403
    giao_ba(c, "ca2")
    assert lam(c, i, "ack", who="ca2").status_code == 200 and duyet("ca2") == 200
    assert tips(c, ticket(c, "In tài liệu")) == ["Đóng hàng từ hôm trước"]


# ---------------------------------------------------------------------------
# 12 nhóm giả lập cùng nhóm Quản trị, chưa cấp quyền mới nào
# ---------------------------------------------------------------------------
_TP = ("work_assign", "work_manage", "export")
NHOM = {"Ban giám đốc": ("BGD", ("manage", "event_edit", "task_all", "work_assign", "work_manage", "cashbook_all", "export")),
        "Kế toán": ("KT", ("manage", "event_edit", "export", "sync")), "Trưởng nhóm sale": ("SALE", ("event_edit", "export")), "Sale": ("SALE", ("export",)),
        "Marketing": ("MKT", ("export",)), "Kho / Thu mua": ("KHO", ("export",)), "HCNS": ("HCNS", ("export",)), "Trưởng phòng HCNS": ("HCNS", _TP),
        "Trưởng phòng": ("SALE", _TP), "Leader Kho": ("KHO", _TP), "Kế toán quỹ": ("KT", ("cashbook_all", "export")), "Leader Thu mua": ("KHO", _TP)}


def test_13_nhom(env):  # noqa: F811
    c = env
    for i, (ten, (dept, perms)) in enumerate(NHOM.items()):
        nguoi(f"g{i}", perms, dept=dept, pages=("events",))
    U, pid = [f"g{i}" for i in range(len(NHOM))], gui(login(c, "sale1"), Y).json()["id"]
    khac = ticket(c, "In tài liệu", who="sep")
    minh = {u: ticket(c, "In tài liệu", who=u) for u in U}

    def kiem(vao, boss):
        for u in U:
            assert ma(c, u, "") == (200 if vao else 403), u
            if vao:
                assert ma(c, u, f"/tickets/{minh[u]}") == 200 and ma(c, u, f"/tickets/{khac}") == (200 if u in boss else 403), u
                can = login(c, u).get(L).json()["can"]
                assert not (can["create"] or can["summary"] or can["queue"]) and ma(c, u, f"/lessons/posts/{pid}") == 403, u
                assert login(c, u).post(f"{W}/templates/{c.code}", json={"name": "x"}).status_code == 403, u
    kiem(True, {"g0"})                                                   # cách cũ: ai cũng vào; phòng BGĐ tự xem hết phiếu
    v = login(c, *ADMIN).get(f"{W}/access").json()
    assert {g["code"] for g in v["groups"]} >= {"n_" + u for u in U}
    bat(c)
    kiem(False, set())                                                   # chưa tích nhóm nào thì chỉ nhóm Quản trị vào được
    assert login(c, *ADMIN).get(W).status_code == 200
    for u, (_, perms) in zip(U, NHOM.values()):
        nhom("n_" + u, perms)
    kiem(True, set())                                                    # đã tích: vào được, không ai được thêm quyền gì


def test_doi_ten_nhom_khong_doi_quyen(hai_team):
    nguoi("x", dept="SALE")
    with db.cursor() as con:
        con.execute("UPDATE roles SET name='Ban giám đốc BA Trưởng phòng Quản trị' WHERE code='n_x'")
    assert thay(hai_team, "x") == set() and login(hai_team, "x").post(f"{W}/templates", json={"name": "y"}).status_code == 403


# ---------------------------------------------------------------------------
# Bảng Phân quyền hai ô chọn: Quy trình và Bài Học
# ---------------------------------------------------------------------------
def quyen(code):
    r = db.one("SELECT * FROM roles WHERE code=?", (code,))
    return json.loads(r["pages"]), json.loads(r["perms"])


def luu(c, code, lv, on=False, **kw):
    """Lưu như giao diện: danh sách ô tích không còn quyền Quy trình / Bài Học, mức gửi riêng ở lv."""
    pages, perms = quyen(code)
    mod = set().union(*main_auth.LEVEL_PERMS.values())
    x = {"code": code, "name": code, "scope": "all", "pages": [p for p in pages if p != "workflow"], "perms": [p for p in perms if p not in mod], "lv": lv, **kw}
    return login(c, *ADMIN).post("/api/roles", json={"roles": [x], "wf_on": on})


@pytest.mark.parametrize("pages,perms,wf,ls", [
    ((), (), "none", "give"), (("workflow",), (), "work", "give"), (("workflow",), ("wf_manage", "wf_view_all"), "manage", "give"),
    (("workflow",), ("wf_ba_all",), "design", "give"), (("workflow",), ("wf_ba",), "keep", "give"), (("workflow",), ("wf_view_team",), "keep", "give"),
    ((), ("wf_manage",), "keep", "give"), (("workflow",), ("lesson_review", "lesson_manage", "lesson_all"), "work", "all"),
    (("workflow",), ("lesson_view_dept", "lesson_round_dept", "lesson_review"), "work", "dept"), (("workflow",), ("lesson_view_dept",), "work", "keep"),
    (("workflow",), ("lesson_manage", "lesson_round_all"), "work", "keep")])
def test_muc_suy_tu_quyen_dang_co(pages, perms, wf, ls):
    assert (main_auth.level_of("wf", pages, perms), main_auth.level_of("ls", pages, perms)) == (wf, ls)


def test_moi_muc_chon_roi_doc_lai_dung_muc_do(env):  # noqa: F811
    nhom("m", ("export", "work_manage", "wf_ba", "lesson_view_team"), pages=("events", "workflow"))
    for key, (_, _, opts) in main_auth.LEVELS.items():
        for ma_, _, goi in opts:
            assert luu(env, "m", {key: ma_}).status_code == 200
            pages, perms = quyen("m")
            assert main_auth.level_of(key, pages, perms) == ma_ and set(goi) == set(perms) & main_auth.LEVEL_PERMS[key]
            assert {"export", "work_manage"} <= set(perms) and "events" in pages                      # quyền của phần khác không đổi
    assert luu(env, "m", {"wf": "bay"}).status_code == 400


def test_khong_doi_muc_thi_giu_nguyen_quyen_dang_co(env):  # noqa: F811
    for perms in (("lesson_review", "lesson_manage", "lesson_all"), ("wf_ba", "lesson_view_team")):   # trọn gói tích thừa; bộ quyền đặt riêng
        nhom("m", perms)
        truoc = quyen("m")
        lv = {k: main_auth.level_of(k, *truoc) for k in main_auth.LEVELS}
        assert luu(env, "m", lv).status_code == 200 and (set(quyen("m")[0]), set(quyen("m")[1])) == (set(truoc[0]), set(truoc[1]))
        assert luu(env, "m", {}).status_code == 200 and set(quyen("m")[1]) == set(truoc[1])
    c = login(env, *ADMIN)                                                                             # trang mở từ bản cũ vẫn gửi quyền ở perms
    c.post("/api/roles", json={"roles": [{"code": "m", "name": "m", "pages": ["workflow"], "perms": ["wf_manage"], "scope": "all"}]})
    assert quyen("m") == (["workflow"], ["wf_manage"])


def test_xem_truoc_roi_ap_dung_roi_quay_lai(env):  # noqa: F811
    c = env
    nguoi("tp", ("export", "lesson_review", "lesson_manage", "lesson_all"), dept="SALE", pages=("events", "workflow"))
    nguoi("tp0", ("lesson_all",))                                                                      # chưa xếp phòng
    nguoi("nv", pages=("events",))
    nguoi("bg", dept="BGD")
    pid = {u: gui(login(c, u), Y).json()["id"] for u in ("sale1", "nv")}
    bang = db.rows("SELECT * FROM roles ORDER BY code")
    lv = {"n_tp": {"wf": "manage", "ls": "dept"}, "n_tp0": {"wf": "work", "ls": "dept"}}
    v = login(c, *ADMIN).post(f"{W}/access/preview", json={"levels": lv}).json()
    ds = {(x["group"], x["part"]): (x["from"], x["to"], x["dir"], x["users"]) for x in v["changes"]}
    assert ds[("Nhóm n_tp", "Bài Học")] == ("Quản lý mọi phòng", "Quản lý phòng mình", -1, ["TP"])
    assert ds[("Nhóm n_tp", "Quy trình")] == ("Làm việc được giao", "Quản lý toàn bộ", 1, ["TP"])
    assert ds[("Nhóm n_nv", "Quy trình")] == ("Làm việc được giao", "Không vào", -1, ["NV"])         # trước đó vẫn vào được dù không tích
    nhom("n_nv", ("wf_manage",), pages=("events",))                                                   # có quyền nhưng không tích trang: ghi rõ là không vào
    x = next(x for x in login(c, *ADMIN).get(f"{W}/access").json()["changes"] if x["users"] == ["NV"])
    assert (x["from"], x["to"], x["dir"]) == ("Quản lý toàn bộ", "Không vào", -1)
    nhom("n_nv", pages=("events",))
    bang = db.rows("SELECT * FROM roles ORDER BY code")
    assert "BG" in v["boss"] and {"name": "TP0", "need": "phòng"} in v["lack"]
    assert db.rows("SELECT * FROM roles ORDER BY code") == bang and db.get_meta(main_auth.WF_ACCESS) != "on"   # xem trước không lưu gì
    doc = lambda u, p: ma(c, u, f"/lessons/posts/{pid[p]}")  # noqa: E731
    assert doc("tp", "nv") == 200

    assert luu(c, "n_tp", lv["n_tp"], on=True).status_code == 200 and db.get_meta(main_auth.WF_ACCESS) == "on"
    assert (doc("tp", "sale1"), doc("tp", "nv"), ma(c, "nv", ""), ma(c, "nv", "/lessons")) == (200, 403, 403, 200)
    assert login(c, "tp").post(f"{W}/templates", json={"name": "Quy trình của tp", "grp": "Khác", "prefix": "QTP"}).status_code == 200
    assert luu(c, "n_nv", {"wf": "work"}, on=True).status_code == 200                                  # lưu lần sau không chụp đè bảng cũ
    with db.cursor() as con:
        con.execute("UPDATE roles SET perms=? WHERE code='n_nv'", (json.dumps(["export"]),))

    assert bat(c, False).status_code == 200 and db.get_meta(main_auth.WF_ACCESS) != "on"
    assert set(quyen("n_tp")[1]) == {"export", "lesson_review", "lesson_manage", "lesson_all"} and quyen("n_nv") == (["events"], ["export"])   # quyền phần khác giữ
    assert (doc("tp", "nv"), ma(c, "nv", "")) == (200, 200)


def test_xem_truoc_chi_quan_tri(env):  # noqa: F811
    nguoi("ql", ("wf_manage", "lesson_all"))
    assert login(env, "ql").post(f"{W}/access/preview", json={"levels": {}}).status_code == 403
    assert login(env, *ADMIN).post(f"{W}/access/preview", json={"levels": []}).status_code == 400
    assert login(env, "ql").post("/api/roles", json={"roles": [], "wf_on": True}).status_code == 403 and db.get_meta(main_auth.WF_ACCESS) != "on"


def test_tai_khoan_theo_phong_phai_chon_phong(env):  # noqa: F811
    nhom("tpm", ("lesson_manage",))
    c = login(env, *ADMIN)
    x = {"username": "moi1", "display_name": "Mới", "role": "tpm", "password": "secret123", "create": True}
    r = c.post("/api/users", json=x)
    assert r.status_code == 400 and "phòng ban" in r.json()["detail"]
    assert c.post("/api/users", json={**x, "dept": "SALE"}).status_code == 200


@node
def test_giao_dien_bang_quyen(tmp_path):
    kq = node_chay(DAU + khoi("const esc=", "// ") + "\n" + khoi("function rolesMatrix(", "function roleNew(") + r"""
const PAGES=[['events','Sự kiện','cal'],['workflow','Quy trình','flow']];const opt=(k,L)=>({key:k,name:k==='wf'?'Quy trình':'Bài Học',hint:'h',opts:L.map(c=>({code:c,name:'M-'+c}))});
const r=(code,lv)=>({code,name:'N <b>'+code,pages:['events'],perms:[],scope:'all',users:1,lv});
const d={roles:[r('admin',{wf:'manage',ls:'all'}),r('a',{wf:'work',ls:'give'}),r('b',{wf:'keep',ls:'all'})],lvs:[opt('wf',['none','work','manage']),opt('ls',['give','dept','all'])],lv_keep:'keep',lv_perms:['wf_manage','lesson_all'],perms:{export:'Xuất Excel',wf_manage:'Quyền gộp',lesson_all:'Quyền gộp'},scopes:{all:'Tất cả'}};
let h=rolesMatrix(d);dung('hai ô chọn mỗi nhóm',h.split('rmLv').length===7&&!h.includes('Quyền gộp')&&h.includes('Xuất Excel'));dung('bỏ ô tích trang Quy trình',!h.includes('data-k="workflow"')&&h.includes('data-k="events"'));
dung('chỉ nhóm đặt riêng mới có mục giữ nguyên',h.split('Giữ như đang đặt').length===2);dung('đúng mức đang có',h.includes('value="work" selected')&&h.includes('value="all" selected'));
const v={changes:[{group:'Trưởng <i>phòng',part:'Bài Học',from:'Mọi phòng',to:'Phòng mình',dir:-1,users:['An']}],groups:[{code:'x',name:'X',users:1,busy:[{name:'Bình',n:2}]}],boss:[],lack:[]};h=rolesPv(v);
dung('xem trước',h.includes('Bớt quyền')&&!h.includes('Thêm quyền')&&h.includes('Bình (2 phiếu)')&&!h.includes('<i>phòng'));dung('không ai đổi',rolesPv({changes:[],groups:[],boss:[],lack:[]}).includes('Không tài khoản nào bị đổi quyền'));
console.log(JSON.stringify(het))""", tmp_path)
    assert kq and [n for n, v in kq if not v] == []
