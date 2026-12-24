"""Duyệt từng ý kinh nghiệm → lưu ý ở đúng bước. Dữ liệu giả, AI là mô phỏng (tests/mock_lb_ai.py), không gọi mạng."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app import ai, backup, db, lessons_ai, lessons_review, main_auth, workflow
from conftest import add_user, login
from test_lessons_ai import ADMIN, BAI, L, env, idea, run, save, send  # noqa: F401 — env là fixture dùng chung


@pytest.fixture()
def three(env):  # noqa: F811
    """Bài 3 ý đã phân tích; tpsale được chỉ định quản trị quy trình thử (và quản lý bài của phòng SALE)."""
    admins(env.code, ["tpsale"])
    d = run(env, send(env), "tpsale")
    env.ids = [x["id"] for x in d["ideas"]]
    env.pid = d["post"]["id"]
    return env


def admins(code, users):
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.admins',json(?)) WHERE code=?", (json.dumps({"depts": [], "users": users}), code))


def step(c, name):
    return next(s for s in workflow.template(c.code)["steps"] if s["name"] == name)


def card(c, iid, who="tpsale", pid=None):
    return next(x for x in login(c, who).get(f"{L}/posts/{pid or c.pid}").json()["ideas"] if x["id"] == iid)


def act(c, iid, action, who="tpsale", **kw):
    """Gửi như giao diện: mặc định đúng bước AI đề xuất, đúng phiên bản và rev hiện tại."""
    login(c, who)
    r = db.one("SELECT * FROM ls_ideas WHERE id=?", (iid,))
    rv = db.one("SELECT rev FROM ls_reviews WHERE idea_id=?", (iid,))
    body = {"action": action, "rev": rv["rev"] if rv else 0, "tpl": r["tpl"], "ver": workflow.template(c.code)["ver"], "step_id": r["step_id"],
            "note": "Chốt bản in sớm hơn", **kw}
    return c.post(f"{L}/ideas/{iid}", json=body)


def ticket(c, name, ver=None, who="sale1"):
    """Phiếu của nhân viên đang đứng ở bước có tên này (theo phiên bản ver)."""
    tp = workflow.template(c.code)
    ver = ver or tp["ver"]
    i = next(k for k, s in enumerate(tp["vers"][str(ver)]) if s["name"] == name)
    with db.cursor() as con:
        n = con.execute("SELECT COUNT(*) FROM wf_tickets").fetchone()[0]
        return con.execute("""INSERT INTO wf_tickets(tpl,tver,code,title,step,status,created_by,assignee,created,step_at,rev,data)
                              VALUES(?,?,?,'Phiếu thử',?,'open',?,?,'2026-12-11T09:00:00','2026-12-11T09:00:00',1,'{}')""",
                           (c.code, ver, f"CBSK-{n + 1}", i, who, who)).lastrowid


def tips(c, tid, who="sale1"):
    r = login(c, who).get(f"/api/wf/tickets/{tid}")
    assert r.status_code == 200, r.text
    return r.json()["tips"]


def frozen():
    return [db.rows(f"SELECT * FROM {t} ORDER BY 1") for t in ("wf_templates", "wf_tickets", "wf_log", "wf_files", "ls_posts", "events")]


# ---------------------------------------------------------------------------
def test_ba_y_ba_ket_qua_rieng(three):
    """Nghiệm thu: duyệt 1 (có sửa), từ chối 1, chờ xây dựng 1; nhân viên chỉ thấy đúng 1 lưu ý ở đúng bước, không lộ nguồn."""
    a, b, c = three.ids
    t1, t2 = ticket(three, "In tài liệu"), ticket(three, "Kiểm đếm hàng mẫu")
    assert tips(three, t1) == tips(three, t2) == []
    before, ai0 = frozen(), db.rows("SELECT id,quote,issue,note,tpl,step_id,fp FROM ls_ideas")
    p = act(three, a, "approve", dry=True).json()["preview"]
    assert (p["step_name"], p["guide"], p["note"], p["found"]) == ("In tài liệu", "Đặt in tài liệu trước sự kiện", "Chốt bản in sớm hơn", [])
    assert db.rows("SELECT * FROM ls_notes") == db.rows("SELECT * FROM ls_audit") == []                     # xem trước không lưu gì
    assert act(three, a, "approve").json()["state"] == "approved"
    assert act(three, b, "reject").status_code == 400                                                    # phải có lý do
    assert act(three, b, "reject", reason="Đã có trong hướng dẫn").status_code == 200
    assert act(three, c, "build", reason="x").status_code == 403       # chưa có đích: cần Quản lý quy trình
    login(three, *ADMIN)
    r = three.post(f"{L}/ideas/{c}", json={"action": "build", "rev": 0, "reason": "Cần quy trình gọi lại khách"})
    assert r.status_code == 200, r.text
    assert tips(three, t1) == ["Chốt bản in sớm hơn"] and tips(three, t2) == []
    raw = login(three, "sale1").get(f"/api/wf/tickets/{t1}").text
    assert BAI not in raw and "Tài liệu in quá muộn" not in raw and "tpsale" not in raw.casefold() and "idea" not in raw
    assert frozen() == before and db.rows("SELECT id,quote,issue,note,tpl,step_id,fp FROM ls_ideas") == ai0
    assert db.one("SELECT COUNT(*) n FROM wf_templates WHERE active=1")["n"] == 1                           # không tạo quy trình
    log = db.rows("SELECT * FROM ls_audit ORDER BY id")
    assert [(x["action"], x["by"], x["reason"]) for x in log] == [("approve", "tpsale", ""), ("reject", "tpsale", "Đã có trong hướng dẫn"),
                                                                  ("build", "admin", "Cần quy trình gọi lại khách")]
    x = json.loads(log[0]["before"]), json.loads(log[0]["after"])
    assert x[0]["note"] == ai0[0]["note"] and x[1]["note"] == "Chốt bản in sớm hơn" and x[1]["step_id"] == ai0[0]["step_id"] and log[0]["at"]
    q = login(three, "tpsale").get(f"{L}/ideas").json()
    assert q["total"] == 0 and {k["key"]: k["n"] for k in q["counts"]}["approved"] == 1


def test_quyen_xem_khong_phai_quyen_duyet(three):
    a = three.ids[0]
    x = card(three, a, "sep")                                   # BGĐ xem mọi bài nhưng chưa được chỉ định quản trị quy trình
    assert not x["can_edit"] and not x["can_close"] and login(three, "sep").get(f"{L}/ideas").status_code == 200
    assert three.get(L).json()["can"]["review"] == 3 and login(three, "sale1").get(L).json()["can"]["review"] is None    # xử lý ban đầu được, duyệt thì không
    for who in ("sep", "sale1", "tpkho"):
        for ac in ("draft", "approve", "reject", "build"):
            assert act(three, a, ac, who=who, reason="x").status_code == 403, (who, ac)
    admins(three.code, ["tpkho"])                                # quản trị quy trình đích nhưng không quản lý bài nguồn
    assert act(three, a, "approve", who="tpkho").status_code == 403
    assert login(three, "tpkho").get(f"{L}/ideas").json()["total"] == 0
    assert act(three, a, "approve").status_code == 403           # tpsale vừa mất chỉ định
    three.cookies.clear()
    assert three.post(f"{L}/ideas/{a}", json={}).status_code == 401
    assert db.rows("SELECT * FROM ls_notes") == db.rows("SELECT * FROM ls_audit") == []


def test_doi_quy_trinh_phai_co_quyen_ca_hai_noi(three):
    a = three.ids[0]
    c = login(three, *ADMIN)
    other = c.post("/api/wf/templates", json={"name": "Quy trình khác", "grp": "Marketing", "prefix": "KHAC"}).json()["code"]
    tp = workflow.template(other)
    to = {"tpl": other, "ver": tp["ver"], "step_id": tp["steps"][0]["id"], "confirm": True}
    assert act(three, a, "approve", **to).status_code == act(three, a, "draft", **to).status_code == 403
    admins(other, ["tpsale"])
    assert act(three, a, "approve", **{**to, "confirm": False}).status_code == 400                          # đổi bước: phải xác nhận
    admins(three.code, [])                                       # có quyền nơi mới nhưng không còn quyền nơi cũ
    assert act(three, a, "approve", **to).status_code == 403
    admins(three.code, ["tpsale"])
    assert act(three, a, "approve", **to).status_code == 200
    assert tips(three, ticket(three, "In tài liệu")) == []
    assert db.one("SELECT tpl FROM ls_notes")["tpl"] == other


@pytest.mark.parametrize("bad,code", [({"ver": 99}, 409), ({"step_id": "s999"}, 400), ({"tpl": "khong-co"}, 403), ({"tpl": ["x"]}, 400), ({"note": "  "}, 400),
                                      ({"note": "x" * 501}, 400), ({"rev": 7}, 409), ({"rev": None}, 409), ({"action": "xoa"}, 400)])
def test_du_lieu_sai(three, bad, code):
    kw = {"action": "approve", **bad}
    assert act(three, three.ids[0], kw.pop("action"), **kw).status_code == code
    assert db.rows("SELECT * FROM ls_notes") == [] and db.one("SELECT state FROM ls_ideas WHERE id=?", (three.ids[0],))["state"] == "pending"


def test_nhap_luu_tai_lai_va_hai_nguoi_sua(three):
    a = three.ids[0]
    assert act(three, a, "draft", note="Bản nháp 1").status_code == 200
    x = card(three, a)
    assert (x["draft"]["note"], x["draft"]["target"]["step_name"], x["rev"], x["state"]) == ("Bản nháp 1", "In tài liệu", 1, "pending")
    assert x["note"] != "Bản nháp 1" and tips(three, ticket(three, "In tài liệu")) == []                  # đề xuất gốc còn nguyên, nháp chưa hiện
    assert act(three, a, "approve", rev=0).status_code == 409                                              # người kia đang nhìn bản cũ
    s = workflow.template(three.code)["steps"]
    save(three, three.code, [{**x, "guide": "Hướng dẫn mới"} if x["name"] == "In tài liệu" else x for x in s])
    assert "đã đổi" in card(three, a)["draft"]["target"]["stale"]
    assert act(three, a, "approve").status_code == 400 and act(three, a, "approve", confirm=True).status_code == 200


def test_duyet_dong_thoi_chi_mot_nguoi_duoc(three):
    a, user = three.ids[0], main_auth.resolve("tpsale")
    r = db.one("SELECT * FROM ls_ideas WHERE id=?", (a,))
    base = {"rev": 0, "tpl": r["tpl"], "ver": workflow.template(three.code)["ver"], "step_id": r["step_id"], "note": "Chốt sớm"}

    def go(k):
        try:
            lessons_review.decide(a, {**base, "action": "approve"} if k % 2 else {**base, "action": "reject", "reason": "Không cần"}, user)
            return 200
        except HTTPException as e:
            return e.status_code
    with ThreadPoolExecutor(8) as ex:
        out = list(ex.map(go, range(8)))
    assert sorted(out) == [200] + [409] * 7 and db.one("SELECT COUNT(*) n FROM ls_audit")["n"] == 1
    st = db.one("SELECT state FROM ls_ideas WHERE id=?", (a,))["state"]
    assert db.one("SELECT COUNT(*) n FROM ls_notes")["n"] == (st == "approved")


def test_duyet_loi_giua_chung_khong_luu_nua_voi(three, monkeypatch):
    def boom(*a):
        raise RuntimeError("lỗi giả lập")
    monkeypatch.setattr(lessons_review, "_log", boom)
    with pytest.raises(RuntimeError):
        act(three, three.ids[0], "approve")
    assert db.rows("SELECT * FROM ls_notes") == db.rows("SELECT * FROM ls_reviews") == []
    assert db.one("SELECT state FROM ls_ideas WHERE id=?", (three.ids[0],))["state"] == "pending"


def test_quy_trinh_doi_sau_khi_duyet(three):
    """Đổi thứ tự vẫn đúng bước; đổi nội dung thì phiếu mới không hiện cho tới khi xác minh lại, phiếu bản cũ vẫn đúng nội dung cũ."""
    a = three.ids[0]
    assert act(three, a, "approve").status_code == 200
    old = ticket(three, "In tài liệu")
    s = workflow.template(three.code)["steps"]
    save(three, three.code, s[::-1])
    t = ticket(three, "In tài liệu")
    assert tips(three, t) == tips(three, old) == ["Chốt bản in sớm hơn"] and tips(three, ticket(three, "Kiểm đếm hàng mẫu")) == []
    assert act(three, a, "verify", confirm=True).status_code == 409                                       # chưa có gì phải xác minh
    save(three, three.code, [{**x, "guide": "Thuê ngoài in"} if x["name"] == "In tài liệu" else x for x in s[::-1]])
    new = ticket(three, "In tài liệu")
    assert tips(three, new) == [] and tips(three, old) == ["Chốt bản in sớm hơn"]
    q = login(three, "tpsale").get(f"{L}/ideas?state=stale").json()
    assert [x["id"] for x in q["items"]] == [a] and "đã đổi" in q["items"][0]["applied"]["target"]["stale"]
    assert act(three, a, "verify", note="Đặt nhà in trước").status_code == 400                              # chưa xác nhận
    assert act(three, a, "verify", note="Đặt nhà in trước", confirm=True).status_code == 200
    assert tips(three, new) == ["Đặt nhà in trước"] and tips(three, old) == []
    save(three, three.code, [x for x in s if x["name"] != "In tài liệu"])
    assert card(three, a)["applied"]["target"]["stale"] == "Bước này nay đã bỏ khỏi quy trình"


def test_ngung_ap_dung_giu_lich_su(three):
    a = three.ids[0]
    act(three, a, "approve")
    t = ticket(three, "In tài liệu")
    assert act(three, a, "stop").status_code == 400 and act(three, a, "stop", who="sep", reason="x").status_code == 403
    assert act(three, a, "stop", reason="Không còn đúng").status_code == 200 and tips(three, t) == []
    assert act(three, a, "stop", reason="lần nữa").status_code == act(three, a, "approve").status_code == 409
    x = card(three, a)
    assert x["applied"]["active"] is False and x["applied"]["stop_reason"] == "Không còn đúng" and x["applied"]["note"] == "Chốt bản in sớm hơn"
    assert [h["action"] for h in x["history"]] == ["approve", "stop"]


def test_can_xac_minh_phai_kiem_tra_buoc(three):
    """Ý AI không chắc: phải chọn bước và xác nhận. Từ chối rồi vẫn đưa về chờ xét được, có lịch sử."""
    three.use({"ideas": [idea(three, match="unsure", tpl="", ver=0, step_id="")]})
    pid = send(three, BAI + " Lần hai.")
    iid = run(three, pid, "tpsale")["ideas"][0]["id"]
    s = step(three, "Kiểm đếm hàng mẫu")
    to = {"tpl": three.code, "step_id": s["id"]}
    assert act(three, iid, "approve").status_code == 400 and act(three, iid, "approve", **to).status_code == 400
    assert act(three, iid, "draft", **to).status_code == 200 and act(three, iid, "approve", **to).status_code == 400   # lưu nháp không thay xác nhận
    assert act(three, iid, "reject", reason="Chờ thêm").status_code == 200 and act(three, iid, "approve", **to, confirm=True).status_code == 409
    assert act(three, iid, "reopen").status_code == 200 and act(three, iid, "approve", **to, confirm=True).status_code == 200
    assert tips(three, ticket(three, "Kiểm đếm hàng mẫu")) == ["Chốt bản in sớm hơn"]


def test_canh_bao_du_lieu_ca_nhan(three):
    add_user("thao.nt", dept="KHO", display_name="Nguyễn Thị Thảo")
    note = "Nhắc chị Thảo gọi 0912 345 678"
    p = act(three, three.ids[0], "approve", note=note, dry=True).json()["preview"]
    assert "0912 345 678" in p["found"] and any("Thảo" in x for x in p["found"])
    assert act(three, three.ids[0], "approve", note=note).status_code == 400 and db.rows("SELECT * FROM ls_notes") == []
    assert act(three, three.ids[0], "approve", note=note, pii_ok=True).status_code == 200


def test_quy_trinh_bi_gioi_han_khong_lo_qua_the(three):
    """Người xem được bài nhưng không được xem quy trình đích: chỉ biết trạng thái, không thấy lưu ý hay tên quy trình."""
    a = three.ids[0]
    act(three, a, "approve", note="Nội dung kín")
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.admins',json('{\"users\":[]}'),'$.viewers',json('{\"depts\":[\"KHO\"],\"users\":[]}'))")
    login(three, "tpsale")
    r = three.get(f"{L}/posts/{three.pid}")
    assert next(x for x in r.json()["ideas"] if x["id"] == a)["hidden"] and "Nội dung kín" not in r.text and "Chuẩn bị sự kiện" not in r.text
    assert login(three, "tpkho").get(f"{L}/posts/{three.pid}").status_code == 403


def test_loc_hang_cho_va_sao_luu(three):
    login(three, "tpsale")
    q = three.get(f"{L}/ideas").json()
    assert q["total"] == 3 and q["items"][0]["mock"] is True and [t["code"] for t in q["targets"]] == [three.code]
    assert three.get(f"{L}/ideas?tpl={three.code}").json()["total"] == 2 and three.get(f"{L}/ideas?tpl=-").json()["total"] == 1
    assert three.get(f"{L}/ideas?state=x").status_code == 400 and three.get(L).json()["can"]["review"] == 3
    T = {"ls_reviews", "ls_notes", "ls_audit"}
    assert T <= set(backup.TABLES) and T <= ai.DENY_TABLES


def test_ma_quy_trinh_da_xoa_khong_dung_lai(three):
    """Quy trình bị xoá rồi tạo mới cùng mã phiếu: lưu ý cũ không được dính sang quy trình mới."""
    act(three, three.ids[0], "approve")
    c = login(three, *ADMIN)
    steps = workflow.template(three.code)["steps"]
    assert c.post(f"/api/wf/templates/{three.code}/state", json={"action": "delete"}).status_code == 200
    new = c.post("/api/wf/templates", json={"name": "Chuẩn bị sự kiện", "grp": "Marketing", "prefix": "CBSK", "steps": steps}).json()["code"]
    assert new != three.code and lessons_review.for_step(new, workflow.template(new)["steps"][0]) == []
    assert lessons_ai._fp(steps[0])
