"""Bản thử (config.TEST_MODE): nạp dữ liệu thật lúc khởi động nhưng không ghi sao lưu Postgres, không gửi Zalo,
không ghi Google Sheet, trang có dải "BẢN THỬ"."""
import base64

import pytest

from app import backup, camnghi, campaign, config, files, gsheet


def test_nhan_ra_ban_thu():
    d = config.detect_test_mode
    assert d({}) is False                                                # máy dev / bài kiểm tra
    assert d({"RAILWAY_GIT_BRANCH": "main", "RAILWAY_ENVIRONMENT": "production"}) is False   # bản thật trên Railway
    assert d({"RAILWAY_GIT_BRANCH": "test"}) is False                    # không đoán theo nhánh: muốn thử thì đặt CRM_ENV=test
    assert d({"RENDER": "true", "RENDER_GIT_BRANCH": "main"}) is True    # Render tự mở lại vẫn chỉ là bản thử
    assert d({"RENDER": "true", "CRM_ENV": "prod"}) is False             # muốn Render làm bản thật: đặt CRM_ENV=prod
    assert d({"CRM_ENV": "test"}) is True and d({"CRM_ENV": "staging"}) is True


@pytest.fixture()
def ban_thu(monkeypatch):
    monkeypatch.setattr(config, "TEST_MODE", True)
    monkeypatch.setattr(backup, "DATABASE_URL", "postgresql://khong-duoc-goi")

    def boom(*a, **k):
        raise AssertionError("bản thử không được ghi Postgres")
    monkeypatch.setattr(backup, "_pg", boom)
    monkeypatch.setattr(files, "_pg", boom)


def test_khong_ghi_sao_luu(client, ban_thu):
    assert backup.enabled() is True and backup.can_write() is False
    assert backup.save_now() == 0
    assert backup.snapshot_db(force=True, background=False) == "off"
    backup.save()                                                        # không hẹn giờ ghi, không lỗi


def test_anh_chi_luu_tren_o_dia(client, ban_thu):
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 32).decode()
    r = files.save_b64({"mime": "image/png", "data": png, "name": "anh.png"}, "admin")
    assert files._path(r["id"]).exists()


def test_khong_goi_zalo_va_khong_ghi_google(client, ban_thu, monkeypatch):
    def no_call(*a, **k):
        raise AssertionError("bản thử không được gọi bot Zalo")
    monkeypatch.setattr(camnghi.httpx, "post", no_call)
    assert camnghi._zalo("tok", "sendMessage", {"chat_id": 1, "text": "x"})["ok"] is False
    assert camnghi._zalo("tok", "setWebhook", {"url": "https://ban-thu"})["ok"] is False   # không cướp webhook của bot thật
    with gsheet._client("tok") as c:
        with pytest.raises(gsheet.ConfigError):
            c.post("https://sheets.googleapis.com/v4/spreadsheets/x:batchUpdate", json={})
    assert campaign.schedule_export("Quản trị") is False


def test_trang_co_dai_ban_thu(client, monkeypatch):
    monkeypatch.setattr(config, "TEST_MODE", True)
    html = client.get("/").text
    assert 'id="testRibbon"' in html and "<title>[THỬ] " in html
    assert client.get("/health").json()["test"] is True
    monkeypatch.setattr(config, "TEST_MODE", False)
    assert 'id="testRibbon"' not in client.get("/").text and client.get("/health").json()["test"] is False
