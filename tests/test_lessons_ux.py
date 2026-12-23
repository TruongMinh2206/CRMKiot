"""Sprint 4.2: thẻ Cần gửi kinh nghiệm ở Tổng quan và số ý chờ xét trên thẻ Kinh nghiệm. Dữ liệu giả, không gọi mạng."""
from datetime import timedelta

from app import db, workflow
from conftest import login
from test_lessons_ai import ADMIN, L, env  # noqa: F401 — env là fixture dùng chung
from test_lessons_report import dot  # noqa: F401 — dot là fixture dùng chung


def day(k):
    return f"{workflow._now() + timedelta(days=k):%Y-%m-%d}"


def dot_moi(c, title, k, users):
    login(c, *ADMIN)
    r = c.post(f"{L}/rounds", json={"title": title, "deadline": day(max(k, 0)), "users": users})
    assert r.status_code == 200, r.text
    with db.cursor() as con:
        con.execute("UPDATE ls_rounds SET deadline=? WHERE id=?", (day(k), r.json()["id"]))
    return r.json()["id"]


def todo(c, who):
    r = login(c, who).get(f"{L}/todo")
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_can_gui_dung_nguoi_dung_thu_tu_han(dot):  # noqa: F811
    env = dot                                                                   # có thêm kho1; đợt sẵn có đã gửi đủ nên không hiện
    xa, gan, qua = dot_moi(env, "Xa", 9, ["sale1"]), dot_moi(env, "Gần", 2, ["sale1", "kho1"]), dot_moi(env, "Quá hạn", -1, ["sale1"])
    A = todo(env, "sale1")
    assert [x["id"] for x in A] == [qua, gan, xa] and [x["over"] for x in A] == [True, False, False] and A[1]["deadline"] == day(2)
    assert [x["id"] for x in todo(env, "kho1")] == [gan]                       # chỉ đợt được mời
    env.post(L, json={"body": "Bài tự do"})                                     # bài tự do không làm giảm số cần gửi
    assert [x["id"] for x in todo(env, "kho1")] == [gan]
    assert env.post(L, json={"round_id": gan, "body": "Đã viết"}).status_code == 200
    assert todo(env, "kho1") == [] and len(todo(env, "sale1")) == 3
    login(env, "sale1")
    assert env.post(L, json={"round_id": qua, "body": "Gửi muộn"}).status_code == 200    # luật cũ: quá hạn vẫn gửi được khi đợt còn mở
    login(env, *ADMIN).post(f"{L}/rounds/{gan}", json={"closed": True})
    assert [x["id"] for x in todo(env, "sale1")] == [xa]                        # đợt đã đóng không nhắc nữa
    assert "body" not in todo(env, "sale1")[0] and env.get("/api/wf").json()["lessons"] == 1


def test_can_gui_can_dang_nhap_va_quyen_trang(env):  # noqa: F811
    env.cookies.clear()
    assert env.get(f"{L}/todo").status_code == 401


def test_so_y_cho_xet_theo_quyen(dot):  # noqa: F811
    login(dot, *ADMIN)
    n = dot.get(L).json()["can"]["review"]
    assert n and dot.get("/api/wf").json()["ideas"] == n
    assert login(dot, "sale1").get("/api/wf").json()["ideas"] is None           # nhân viên không có quyền duyệt: không thấy số
