"""Báo cáo đợt góp bài học và Kho bài học. Dữ liệu giả, AI là mô phỏng (tests/mock_lb_ai.py), không gọi mạng."""
import json

import pytest

from app import db, lessons_report, workflow
from conftest import add_user, login
from test_lessons_ai import ADMIN, L, env, run, save  # noqa: F401 — env là fixture dùng chung
from test_lessons_review import act, admins, frozen, ticket, tips

THIEU, THIEU2, THIEU3 = "Hàng mẫu thiếu vì chưa kiểm đếm", "Hàng mẫu bị thiếu do chưa kiểm đếm", "Hàng mẫu lại thiếu vì chưa kiểm đếm"
HONG = "Hàng mẫu mang đi bị hỏng vỏ hộp"


def post(c, who, body, rid=None):
    r = login(c, who).post(L, json={"body": body, **({"round_id": rid} if rid else {})})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def rep(c, who="sep", dept="", rid=None):
    r = login(c, who).get(f"{L}/rounds/{rid or c.rid}/report", params={"dept": dept})
    assert r.status_code == 200, r.text
    return r.json()


def lib(c, who):
    r = login(c, who).get(f"{L}/library")
    assert r.status_code == 200, r.text
    return r.json()["items"]


def viewers(c, users):
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.viewers',json(?)) WHERE code=?", (json.dumps({"depts": [], "users": users}), c.code))


@pytest.fixture()
def dot(env):  # noqa: F811
    """Đợt có SALE và KHO: sale1 nêu 'thiếu' 2 lần, kho1 nêu 1 lần, sale2 nêu lỗi khác ở cùng bước; kho2 chưa gửi; 1 bài chưa phân tích."""
    for u, dept in (("sale2", "SALE"), ("kho1", "KHO"), ("kho2", "KHO")):
        add_user(u, role="sale" if dept == "SALE" else "kho", dept=dept, display_name=u.upper())
    workflow._pcache.clear()
    r = login(env, "sep").post(f"{L}/rounds", json={"title": "Đợt thử", "deadline": "2099-01-01", "users": ["sale1", "sale2", "kho1", "kho2"]})
    env.rid = r.json()["id"]
    env.p = [post(env, "sale1", THIEU, env.rid), post(env, "sale1", THIEU3, env.rid), post(env, "kho1", THIEU2, env.rid), post(env, "sale2", HONG, env.rid)]
    env.free = post(env, "sale2", THIEU)                         # tự do, ngoài đợt
    for p in env.p + [env.free]:
        assert len(run(env, p)["ideas"]) == 1
    env.todo = post(env, "sale2", "Tài liệu in quá muộn", env.rid)
    admins(env.code, ["tpsale"])
    return env


def iid(pid):
    return db.one("SELECT id FROM ls_ideas WHERE post_id=?", (pid,))["id"]


# ---------------------------------------------------------------------------
def test_dem_nguoi_khac_nhau_va_khong_gop_theo_buoc(dot):
    before = frozen()
    d = rep(dot)
    t, o = d["themes"]
    assert (t["people"], t["times"], [x["step_name"] for x in t["targets"]]) == (2, 3, ["Kiểm đếm hàng mẫu"])
    assert (o["people"], o["times"], o["title"]) == (1, 1, HONG) and o["targets"][0]["step_id"] == t["targets"][0]["step_id"]     # cùng bước, để riêng
    assert (d["round"]["sent"], d["round"]["total"]) == (3, 4)                       # người duy nhất, không phải số bài
    assert d["posts"] == {"n": 5, "todo": 1, "error": 0, "empty": 0} and d["ideas"] == 4 and d["mock"] == 4
    assert dot.free not in {x["post_id"] for x in d["items"]} and "Cùng bước nhưng khác vấn đề" in d["rule"]
    assert frozen() == before and all(x["st"] == "pending" for x in d["items"])      # chỉ đọc, không tự duyệt / gộp


def test_trang_thai_va_so_quy_trinh(dot):
    a, b, c, h = map(iid, dot.p)
    assert act(dot, a, "approve", note="Đếm hai lượt").status_code == act(dot, h, "approve", note="Bọc chống sốc").status_code == 200
    assert act(dot, b, "reject", reason="Trùng ý").status_code == 200
    assert login(dot, *ADMIN).post(f"{L}/ideas/{c}", json={"action": "build", "rev": 0, "reason": "BA xem lại"}).status_code == 200
    d = rep(dot)
    assert {s["key"]: s["n"] for s in d["states"] if s["n"]} == {"approved": 2, "rejected": 1, "build": 1}
    assert d["applied_tpls"] == 1 and d["themes"][0]["people"] == 2                    # 2 lưu ý, 1 quy trình; xét xong vẫn đếm đủ người
    assert next(x for x in d["items"] if x["id"] == c)["ba"] == "BA xem lại"
    assert act(dot, a, "stop", rev=1, reason="Hết đúng").status_code == 200
    assert {s["key"]: s["n"] for s in rep(dot)["states"] if s["n"]} == {"approved": 1, "stopped": 1, "rejected": 1, "build": 1}


def test_loc_cheo_phong(dot):
    s, k = rep(dot, dept="SALE"), rep(dot, dept="KHO")
    assert [(t["people"], t["times"]) for t in s["themes"]] == [(1, 2), (1, 1)] and (s["round"]["sent"], s["round"]["total"]) == (2, 2)
    assert [(t["people"], t["times"]) for t in k["themes"]] == [(1, 1)] and (k["round"]["sent"], k["round"]["total"]) == (1, 2)
    d = rep(dot, "tpkho")                                                              # trưởng phòng chỉ có phòng mình
    assert {x["dept"] for x in d["items"]} == {"KHO"} and d["round"]["total"] == 2 and d["depts"] == ["KHO"]
    x = rep(dot, "tpkho", dept="SALE")
    assert x["items"] == x["themes"] == [] and x["posts"]["n"] == x["round"]["total"] == 0
    for who in ("sale1", "kho1"):
        assert login(dot, who).get(f"{L}/rounds/{dot.rid}/report").status_code == 403
    assert login(dot, "sep").get(f"{L}/rounds/999/report").status_code == 404
    r = login(dot, "sep").post(f"{L}/rounds", json={"title": "Riêng SALE", "deadline": "2099-01-01", "depts": ["SALE"]}).json()["id"]
    assert login(dot, "tpkho").get(f"{L}/rounds/{r}/report").status_code == 404
    e = rep(dot, rid=r)
    assert e["ideas"] == e["posts"]["n"] == 0 and e["themes"] == []


@pytest.mark.parametrize("a,b,same", [
    (THIEU, THIEU2, True), (THIEU, THIEU.upper(), True), (THIEU, HONG, False),
    ("Hàng mẫu thiếu", "Hàng mẫu thừa", False), ("Tài liệu in quá muộn", "Tài liệu in quá sớm", False),
    ("Khách được gọi lại", "Khách không được gọi lại", False), ("Giao hàng chậm 2 ngày", "Giao hàng chậm 5 ngày", False),
    ("In muộn", "In muộn", False), ("", "", False)])                                    # quá ngắn thì không đủ căn cứ
def test_gom_bao_thu(a, b, same):
    assert (len(lessons_report._themes([(("q", "s1"), a, 1), (("q", "s1"), b, 2)])) == 1) is same
    assert len(lessons_report._themes([(("q", "s1"), a, 1), (("q", "s2"), b, 2)])) == 2  # khác bước thì không gom
    assert len(lessons_report._themes([(("q", "s1"), a, 1), (None, b, 2)])) == 2


def test_quy_trinh_khong_duoc_xem_thi_chi_biet_trang_thai(dot):
    tp = workflow.template(dot.code)
    r = login(dot, *ADMIN).post(f"{L}/ideas/{iid(dot.p[2])}", json={"action": "approve", "rev": 0, "tpl": dot.code, "ver": tp["ver"],
                                                                     "step_id": tp["steps"][1]["id"], "note": "Lưu ý kín"})
    assert r.status_code == 200, r.text
    viewers(dot, ["sale1"])
    d = rep(dot, "tpkho")
    raw = json.dumps(d, ensure_ascii=False)
    assert d["hidden"] == 1 and d["applied_tpls"] == 0 and d["items"][0]["st"] == "approved"
    assert "Lưu ý kín" not in raw and "Chuẩn bị sự kiện" not in raw and dot.code not in raw


# ---------------------------------------------------------------------------
# Kho bài học
# ---------------------------------------------------------------------------
def test_kho_khong_lo_nguon_va_ngung_thi_mat(dot):
    a = iid(dot.p[0])
    assert lib(dot, "kho2") == []
    act(dot, a, "approve", note="Đếm hai lượt")
    assert act(dot, iid(dot.p[3]), "draft", note="Bản nháp kín").status_code == 200
    x, = lib(dot, "kho2")
    assert set(x) == {"id", "note", "tpl", "tpl_name", "step_id", "step_no", "step_name", "at", "useful", "me", "own"}
    assert (x["note"], x["step_no"], x["step_name"]) == ("Đếm hai lượt", 2, "Kiểm đếm hàng mẫu")
    assert "post_id" not in lib(dot, "sale1")[0] and "post_id" not in lib(dot, "tpkho")[0]     # người viết và quản lý phòng khác cũng không thấy nguồn
    assert lib(dot, "tpsale")[0]["post_id"] == lib(dot, "sep")[0]["post_id"] == dot.p[0]
    t = ticket(dot, "Kiểm đếm hàng mẫu")
    assert tips(dot, t) == ["Đếm hai lượt"]
    assert act(dot, a, "stop", rev=1, reason="Hết đúng").status_code == 200
    assert lib(dot, "kho2") == lib(dot, "sep") == [] and tips(dot, t) == []
    assert [r["action"] for r in db.rows("SELECT action FROM ls_audit WHERE idea_id=? ORDER BY id", (a,))] == ["approve", "stop"]


def test_kho_theo_dung_buoc_va_quyen_xem(dot):
    act(dot, iid(dot.p[0]), "approve", note="Đếm hai lượt")
    viewers(dot, ["sale2"])
    assert lib(dot, "kho2") == [] and len(lib(dot, "sale2")) == 1
    ticket(dot, "In tài liệu", who="kho2")
    assert lib(dot, "kho2") == []                                                      # đang ở bước khác
    ticket(dot, "Kiểm đếm hàng mẫu", who="kho2")
    assert [x["note"] for x in lib(dot, "kho2")] == ["Đếm hai lượt"]                    # mở phiếu thấy thì kho cũng thấy
    s = workflow.template(dot.code)["steps"]
    save(dot, dot.code, s[::-1])
    assert lib(dot, "sale2")[0]["step_no"] == 1                                         # đổi thứ tự: vẫn đúng bước
    save(dot, dot.code, [{**x, "guide": "Việc khác hẳn"} for x in s])
    assert lib(dot, "sale2") == []                                                      # đổi nghĩa: chờ xác minh lại
    assert {k["key"]: k["n"] for k in rep(dot)["states"]}["stale"] == 1


# ---------------------------------------------------------------------------
# Chờ xét ở chế độ chỉ xem
# ---------------------------------------------------------------------------
def test_bgd_chi_xem(dot):
    q = login(dot, "sep").get(f"{L}/ideas?view=1").json()
    assert q["readonly"] and q["targets"] == [] and q["total"] == 5                    # gồm cả bài tự do
    assert all(not x["can_edit"] and not x["can_close"] and "Chuẩn bị sự kiện" in x["why_ro"] for x in q["items"])
    assert {x["round_title"] for x in q["items"]} == {"Đợt thử", None}
    assert dot.get(f"{L}/ideas").json()["readonly"]                                     # thấy hàng chờ để xử lý ban đầu, quyền duyệt không nới ra
    a = iid(dot.p[0])
    assert act(dot, a, "approve", who="sep").status_code == act(dot, a, "reject", who="sep", reason="x").status_code == 403
    assert login(dot, "sale1").get(f"{L}/ideas?view=1").status_code == 403
    k = login(dot, "tpkho").get(f"{L}/ideas?view=1").json()
    assert k["readonly"] and {x["post_id"] for x in k["items"]} == {dot.p[2]}
    assert login(dot, "tpsale").get(f"{L}/ideas").json()["readonly"] is False
    admins(dot.code, ["sep"])                                                           # được chỉ định thì hết chỉ xem
    assert login(dot, "sep").get(f"{L}/ideas?view=1").json()["readonly"] is False
    assert "why_ro" not in login(dot, "sep").get(f"{L}/ideas").json()["items"][0]


def test_cho_xay_dung_co_ghi_chu_nguon_dot(dot):
    c = iid(dot.p[2])
    login(dot, *ADMIN).post(f"{L}/ideas/{c}", json={"action": "build", "rev": 0, "reason": "Cần BA vẽ quy trình"})
    n = db.one("SELECT COUNT(*) n FROM wf_templates")["n"]
    x, = login(dot, *ADMIN).get(f"{L}/ideas?state=build").json()["items"]
    assert (x["reason_out"], x["round_title"], x["post_id"]) == ("Cần BA vẽ quy trình", "Đợt thử", dot.p[2])
    assert db.one("SELECT COUNT(*) n FROM wf_templates")["n"] == n
