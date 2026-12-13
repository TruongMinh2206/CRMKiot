"""Sao lưu sang Postgres: chỉ gửi bảng có thay đổi, gom nhiều lần ghi thành một lần gửi (tiết kiệm băng thông Render)."""
import threading
import time

from app import backup, db


class FakePG:
    def __init__(self, sent):
        self.sent = sent

    def cursor(self):
        return self

    def execute(self, sql, args=None):
        if sql.lstrip().startswith("INSERT INTO crm_backup"):
            self.sent.append(args[0])

    def commit(self):
        pass

    def close(self):
        pass


def _setup(monkeypatch):
    sent = []
    monkeypatch.setattr(backup, "DATABASE_URL", "postgres://test")
    monkeypatch.setattr(backup, "_pg", lambda: FakePG(sent))
    backup._sent.clear()
    return sent


def test_chi_gui_bang_co_thay_doi(client, monkeypatch):
    sent = _setup(monkeypatch)
    assert backup.save_now() == len(sent) and len(sent) >= len(backup.TABLES)      # lần đầu sau khi khởi động: gửi hết
    sent.clear()
    assert backup.save_now() == 0 and sent == []                                     # không đổi gì: không gửi
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-01','Tết')")
    db.set_meta("ts_grace", "5")
    assert backup.save_now() == 2 and sorted(sent) == ["settings", "ts_holidays"]


def test_gom_nhieu_lan_ghi_thanh_mot_lan_gui(client, monkeypatch):
    _setup(monkeypatch)
    runs = []
    done = threading.Event()
    monkeypatch.setattr(backup, "save_now", lambda: runs.append(1) or done.set())
    for _ in range(5):
        backup.save(delay=0.2)
        time.sleep(0.02)
    assert done.wait(2) and (time.sleep(0.3) or True)
    assert len(runs) == 1


def test_ban_chup_toan_bo_toi_da_mot_lan_mot_ngay():
    assert backup.SNAPSHOT_EVERY_HOURS >= 24
