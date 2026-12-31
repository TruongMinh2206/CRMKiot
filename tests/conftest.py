"""Cấu hình chung cho bộ kiểm tra: mỗi bài chạy trên một file SQLite mới, không gọi KiotViet / Postgres / Google.

Chạy:  python -m pytest -q
"""
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

# Biến môi trường phải đặt TRƯỚC khi nạp app (config đọc lúc import)
os.environ.update({"ADMIN_USER": "admin", "ADMIN_PASSWORD": "admin-test", "SECRET_KEY": "test-secret",
                   "DATABASE_URL": "", "KIOT_CLIENT_ID": "", "KIOT_CLIENT_SECRET": "", "BASE_WF_TOKEN": ""})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import ai_brief, config, dangbai, db, files, push, sync, timesheet, work, zalo  # noqa: E402
from app.main import app  # noqa: E402
from app.main_auth import hash_pw  # noqa: E402

TODAY = datetime(2026, 12, 11, 9, 0)      # thứ 6


@pytest.fixture()
def clock(monkeypatch):
    """Cố định "bây giờ" cho các phần phụ thuộc ngày hôm nay. Đổi bằng clock.set(datetime(...))."""
    class Clock:
        value = TODAY

        def set(self, v):
            self.value = v

    c = Clock()
    for mod in (work, timesheet):
        monkeypatch.setattr(mod, "now", lambda: c.value)
    monkeypatch.setattr(work, "now_s", lambda: c.value)       # giờ có giây (last_sync, nhật ký đồng bộ…) chạy cùng đồng hồ giả; work.today() theo work.now
    return c


@pytest.fixture()
def client(tmp_path, monkeypatch, clock):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "crm.db"))
    monkeypatch.setattr(files, "DIR", tmp_path / "files")     # ảnh / chứng từ tải lên trong bài kiểm tra: không ghi vào data/files
    monkeypatch.setattr(sync, "start_scheduler", lambda: None)
    monkeypatch.setattr(sync, "reapply_async", lambda: "started")
    monkeypatch.setattr(ai_brief, "start", lambda: None)
    monkeypatch.setattr(push, "start", lambda: None)          # luồng bản tin 8h: không chạy ngầm ghi thông báo vào DB của bài kiểm tra khác
    monkeypatch.setattr(dangbai, "start", lambda: None)       # vòng Đăng bài: không tự soạn / đăng trong bài kiểm tra
    monkeypatch.setattr(zalo, "start", lambda: None)          # vòng Zalo sale: không tự kéo số máy Zalo trong bài kiểm tra
    with TestClient(app) as c:
        yield c


def add_user(username, role="sale", dept="", sale_name=None, display_name=None, password="secret123"):
    with db.cursor() as con:
        con.execute("""INSERT INTO crm_users(username,password,role,dept,sale_name,display_name,active,ver,created)
                       VALUES(?,?,?,?,?,?,1,0,'2026-01-01')""",
                    (username, hash_pw(password), role, dept, sale_name, display_name or username))


def login(app_client, username, password="secret123"):
    """Đăng nhập rồi trả về chính client (cookie phiên được giữ trong client)."""
    app_client.cookies.clear()
    r = app_client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return app_client


@pytest.fixture()
def admin(client):
    return login(client, "admin", "admin-test")


def add_person(name, username=None, dept="Kho", workdays="123456"):
    with db.cursor() as con:
        sh = con.execute("SELECT id FROM ts_shifts ORDER BY id").fetchone()
        return con.execute("""INSERT INTO ts_people(name,username,dept,shift_id,workdays,active,kiot_name,leave_quota,position)
                              VALUES(?,?,?,?,?,1,'',12,0)""", (name, username, dept, sh["id"], workdays)).lastrowid
