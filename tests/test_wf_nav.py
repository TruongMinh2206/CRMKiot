"""Sprint 5.1: mục con của Quy trình ở menu trái — ai thấy Báo cáo, trang mặc định theo vai trò, số ý chờ xét. Dữ liệu giả."""
from app import db, workflow
from conftest import add_user, login
from test_lessons_ai import ADMIN, L, env  # noqa: F401 — env là fixture dùng chung
from test_lessons_report import dot  # noqa: F401 — dot là fixture dùng chung


def nav(c, who, *pw):
    r = login(c, who, *pw).get("/api/wf/count")
    assert r.status_code == 200, r.text
    n, m = r.json(), c.get("/api/wf").json()
    assert m["nav"] == {k: v for k, v in n.items() if k != "todo"}               # menu và trang dùng cùng một cách tính
    assert n["todo"] == sum(t["mine"] for t in m["templates"]) == len(c.get("/api/wf/my?kind=todo").json()["tickets"])
    return n


def test_trang_mac_dinh_theo_vai(dot):  # noqa: F811
    add_user("qtmau", role="sale", dept="MKT")                                    # nhân viên được chỉ định quản trị một quy trình
    workflow._pcache.clear()
    tp = workflow.template(dot.code)
    cfg = tp["cfg"]
    cfg["admins"]["users"].append("qtmau")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=? WHERE code=?", (workflow.json.dumps(cfg), dot.code))
    assert nav(dot, *ADMIN)["home"] == "list" and nav(dot, "qtmau")["home"] == "list"
    assert nav(dot, "sep")["home"] == "dash"
    assert nav(dot, "tpsale")["home"] == "todo"                                   # trưởng phòng kiêm quản trị mẫu: vẫn vào Việc của tôi
    assert nav(dot, "sale1")["home"] == nav(dot, "kho1")["home"] == "todo"


def test_bao_cao_chi_hien_khi_co_quyen(dot):  # noqa: F811
    n = nav(dot, "sale1")
    assert (n["report"], n["ops"], n["rounds"], n["ideas"]) == (False, False, False, None)
    assert dot.get(f"{L}/summary").status_code == 403                             # ẩn mục không thay cho kiểm quyền ở API
    b = nav(dot, "sep")
    assert b["report"] and b["ops"] and b["rounds"] and b["ideas"] == 5           # BGĐ xử lý ban đầu mọi ý; duyệt lưu ý vẫn cần quản trị quy trình
    add_user("tpkho51", role="head", dept="KHO")
    workflow._pcache.clear()
    k = nav(dot, "tpkho51")
    assert (k["report"], k["ops"], k["rounds"]) == (True, False, True)            # chỉ có báo cáo đợt của phòng mình
    assert [r["total"] for r in dot.get(f"{L}/summary").json()["rounds"]] == [2]


def test_so_y_cho_chinh_minh_xet(dot):  # noqa: F811
    n = nav(dot, "tpsale")["ideas"]
    assert n == len(dot.get(f"{L}/ideas").json()["items"]) > 0
    assert nav(dot, *ADMIN)["ideas"] >= n


def test_so_tren_menu_bang_so_o_cac_muc(dot):  # noqa: F811
    from test_lessons_form import gui
    assert gui(login(dot, "sale1"), {"good": ["Một"], "bad": ["Hai", "Ba"]}).status_code == 200      # một bài ba ý chỉ tính là một bài
    for who in (("sep",), ("tpsale",), ADMIN):
        n = nav(dot, *who)
        can = dot.get(L).json()["can"]
        assert n["lswait"] == can["posts"] + (can["ba"] or 0) > 0 and n["lswait"] < n["ideas"], who
    assert nav(dot, "sale1")["lswait"] is None
