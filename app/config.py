import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env(key, default=None, cast=str):
    v = os.getenv(key)
    if v is None or v == "":
        return default
    try:
        return cast(v)
    except Exception:
        return default


KIOT_RETAILER = env("KIOT_RETAILER", "")
KIOT_CLIENT_ID = env("KIOT_CLIENT_ID", "")
KIOT_CLIENT_SECRET = env("KIOT_CLIENT_SECRET", "")
ADMIN_USER = env("ADMIN_USER", "admin")
ADMIN_PASSWORD = env("ADMIN_PASSWORD", "admin")
SECRET_KEY = env("SECRET_KEY", "change-me")
SYNC_INTERVAL_MIN = env("SYNC_INTERVAL_MIN", 30, int)
WF_SYNC_MIN = env("WF_SYNC_MIN", 2, int)       # Quy trình: lấy hoá đơn / đơn đặt mới mỗi n phút (chỉ khi đã bật tự tạo phiếu)
SYNC_HISTORY_DAYS = env("SYNC_HISTORY_DAYS", 730, int)
CHURN_DAYS = env("CHURN_DAYS", 90, int)
SALE_SOURCE = env("SALE_SOURCE", "auto")
DB_PATH = str(BASE_DIR / env("DB_PATH", "data/crm.db"))


def detect_test_mode(environ=None):
    """Bản thử: nạp dữ liệu thật từ bản sao lưu lúc khởi động nhưng KHÔNG ghi sao lưu Postgres, không gửi Zalo,
    không ghi Google Sheet, không tự đồng bộ KiotViet / gửi bản tin sáng.
    Bật khi CRM_ENV=test, hoặc khi chạy trên Render mà không đặt CRM_ENV=prod (bản thật đang ở Railway — Render tự mở lại cũng
    không thành bản thật thứ hai). Không đoán theo tên nhánh: bản thật nhận nhầm là bản thử thì ngừng ghi sao lưu, mất dữ liệu."""
    e = os.environ if environ is None else environ
    mode = (e.get("CRM_ENV") or "").strip().lower()
    if mode in ("test", "staging"):
        return True
    if mode == "prod":
        return False
    return bool(e.get("RENDER"))


TEST_MODE = detect_test_mode()
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
MONEY_UNIT = env("MONEY_UNIT", 1, float)  # 1000 nếu KiotViet nhập giá theo đơn vị nghìn đồng
# Base Workflow (base.vn): mã truy cập lấy ở account.base.vn/tokens (Owner); BASE_WF_ID = id quy trình xử lý đơn hàng
BASE_WF_TOKEN = "".join(env("BASE_WF_TOKEN", "").split())
if len(BASE_WF_TOKEN) % 2 == 0 and BASE_WF_TOKEN[:len(BASE_WF_TOKEN) // 2] == BASE_WF_TOKEN[len(BASE_WF_TOKEN) // 2:]:
    BASE_WF_TOKEN = BASE_WF_TOKEN[:len(BASE_WF_TOKEN) // 2]  # dán nhầm 2 lần liền nhau
BASE_WF_ID = env("BASE_WF_ID", "14143")   # QT Xử Lý Đơn Hàng - ON
BASE_DOMAIN = env("BASE_DOMAIN", "base.vn")
