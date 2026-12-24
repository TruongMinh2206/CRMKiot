"""Thông báo đẩy (Web Push) và bản tin việc cần làm 8h: khoá tự sinh, đăng ký thiết bị, mỗi thông báo ở chuông được đẩy tới thiết bị
của người nhận, thiết bị đã gỡ (410) thì xoá, bản thử không gửi; 8h sáng (thứ Hai – thứ Bảy) ai có việc nhận một tóm tắt. Không gọi
dịch vụ đẩy thật. Tên giả."""
from datetime import date, datetime

import pytest

from app import config, db, extras, push, reports

from conftest import add_user, login


@pytest.fixture(autouse=True)
def hom_nay(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 11)
    for mod in (reports, extras):
        monkeypatch.setattr(mod, "date", D)
    monkeypatch.setattr(push, "_spawn", lambda fn, *a: fn(*a))           # gửi ngay trong bài kiểm tra, thay cho luồng nền
    monkeypatch.setattr(config, "TEST_MODE", False)


@pytest.fixture()
def sent(monkeypatch):
    import pywebpush
    calls = []

    def fake(sub, data, **kw):
        calls.append((sub["endpoint"], data))
        if "gone" in sub["endpoint"]:
            raise pywebpush.WebPushException("gone", response=type("R", (), {"status_code": 410})())
    monkeypatch.setattr(pywebpush, "webpush", fake)
    return calls


SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": "BPk", "auth": "xyz"}}


def test_khoa_dang_ky_va_gui(client, sent):
    add_user("sale.pa", role="sale", dept="SALE", sale_name="Sale B", display_name="Sale B")
    add_user("kt.pa", role="accountant", dept="KT", display_name="Kế toán A")
    s = login(client, "sale.pa")
    k = s.get("/api/push/key").json()
    assert len(k["key"]) > 80 and k["devices"] == 0 and push.keys()[1] == k["key"]          # sinh một lần, giữ nguyên
    assert s.post("/api/push/subscribe", json={"endpoint": "http://x"}).status_code == 400
    assert s.post("/api/push/subscribe", json=dict(SUB, endpoint="https://10.0.0.5/internal")).status_code == 400   # không phải dịch vụ thông báo
    assert s.post("/api/push/subscribe", json=SUB).status_code == 200
    assert s.post("/api/push/subscribe", json=dict(SUB, endpoint="https://fcm.googleapis.com/fcm/send/gone")).status_code == 200
    assert s.get("/api/push/key").json()["devices"] == 2
    login(client, "kt.pa").post("/api/tasks", json={"title": "Đối chiếu công nợ", "type": "debt", "due_date": "2026-12-11", "assigned_to": "Sale B"})
    assert {e for e, _ in sent} == {"https://fcm.googleapis.com/fcm/send/abc", "https://fcm.googleapis.com/fcm/send/gone"}
    assert "Kế toán A giao việc cho bạn: Đối chiếu công nợ" in sent[0][1] and '"url": "/#tasks"' in sent[0][1] and '"unread": 1' in sent[0][1]
    assert [r["endpoint"] for r in db.rows("SELECT endpoint FROM push_subs")] == ["https://fcm.googleapis.com/fcm/send/abc"]   # 410: thiết bị đã gỡ
    s = login(client, "sale.pa")
    assert s.post("/api/push/test").json()["sent"] == 1
    assert s.post("/api/push/unsubscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/abc"}).status_code == 200
    assert s.post("/api/push/test").status_code == 400


def test_ban_thu_khong_gui(client, sent, monkeypatch):
    add_user("sale.pb", role="sale", dept="SALE", sale_name="Sale C", display_name="Sale C")
    login(client, "sale.pb").post("/api/push/subscribe", json=SUB)
    monkeypatch.setattr(config, "TEST_MODE", True)
    push.send(["sale.pb"], "Thử", "#tasks")
    assert sent == [] and client.post("/api/push/test").status_code == 400


def test_ban_tin_8h(client, sent):
    add_user("sale.pc", role="sale", dept="SALE", sale_name="Sale D", display_name="Sale D")
    add_user("sale.pd", role="sale", dept="SALE", sale_name="Sale E", display_name="Sale E")       # không có việc: không gửi
    with db.cursor() as con:
        con.execute("INSERT INTO tasks(title,type,due_date,assigned_to,status,created,created_by) VALUES('Gọi khách','call','2026-12-09','Sale D','open','','x')")
    assert push.morning_brief(datetime(2026, 12, 11, 7, 30)) == 0                              # chưa tới 8h
    assert push.morning_brief(datetime(2026, 12, 13, 9, 0)) == 0                               # Chủ nhật
    assert push.morning_brief(datetime(2026, 12, 11, 8, 5)) == 1
    n = db.rows("SELECT username, text, link FROM notifications WHERE area='brief'")
    assert [(r["username"], r["link"]) for r in n] == [("sale.pc", "#tasks")] and n[0]["text"].startswith("Hôm nay bạn có 1 việc cần làm: 1 việc quá hạn")
    assert push.morning_brief(datetime(2026, 12, 11, 10, 0)) == 0                              # mỗi ngày một lần
    with db.cursor() as con:                                                                     # cập nhật CRM giữa ngày (chuông mất bản ghi)
        con.execute("DELETE FROM notifications")
    assert push.morning_brief(datetime(2026, 12, 11, 14, 0)) == 0                              # vẫn không gửi lại


def test_vapid_sub_duoc_chap_nhan(client):
    """Dịch vụ đẩy chỉ nhận "sub" là mailto: hoặc https://tên-miền (không đường dẫn) — sai là không thiết bị nào nhận được."""
    import time
    from py_vapid import Vapid02
    v = Vapid02.from_pem(push.keys()[0].encode())
    assert v.sign({"sub": push.SUB, "aud": "https://web.push.apple.com", "exp": int(time.time()) + 3600})["Authorization"]
