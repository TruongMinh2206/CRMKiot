"""Máy chủ bản thật (VPS, Docker) chạy giờ UTC: giờ / ngày nghiệp vụ theo giờ Việt Nam qua work.now() / work.now_s() / work.today().

Giả lập máy chủ giờ UTC lúc 18:30 UTC ngày 31/12/2026 = 01:30 sáng 01/01/2027 giờ VN (sang ngày, tháng, năm mới): đồng hồ máy của mọi
module app.* (datetime.now() / date.today() trần, astimezone() của giờ không múi giờ) chỉ giờ UTC, đồng hồ CRM (work) suy ra từ đó —
chỗ nào còn dùng giờ máy sẽ ra ngày 31/12/2026 và bài trượt. Bài dò mã: không còn giờ máy trần ngoài các chỗ có lý do (GIU).
Dữ liệu giả, không gọi KiotViet / Claude."""
import io
import json
import re
import sys
import tokenize
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app import ai, backup, campaign_export, db, debt_score, extras, okr_score, pos, reports, sync, timesheet, vat, work
from conftest import add_user, login

UTC_NOW = datetime(2026, 12, 31, 18, 30, 15, tzinfo=timezone.utc)
VN_NOW = datetime(2027, 1, 1, 1, 30, 15)
_REAL = {"now": work.now, "now_s": work.now_s}          # hàm thật — fixture clock của conftest vá lúc chạy bài


class _Real(type):
    """isinstance / issubclass như lớp thật: ngày giờ tạo ở nơi khác vẫn là ngày giờ của module bị thay."""
    def __instancecheck__(cls, obj):
        return isinstance(obj, cls.__mro__[1])

    def __subclasscheck__(cls, sub):
        return issubclass(sub, cls.__mro__[1])


class MayDT(datetime, metaclass=_Real):
    """datetime trên máy chủ chạy giờ UTC, đồng hồ dừng ở UTC_NOW."""
    @classmethod
    def now(cls, tz=None):
        d = UTC_NOW.astimezone(tz) if tz else UTC_NOW.replace(tzinfo=None)
        return cls(d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond, d.tzinfo)

    @classmethod
    def today(cls):
        return cls.now()

    @classmethod
    def utcnow(cls):
        return cls.now()

    def astimezone(self, tz=None):                       # giờ không múi giờ = giờ của máy = UTC
        d = self if self.tzinfo else datetime.replace(self, tzinfo=timezone.utc)
        return datetime.astimezone(d, tz or timezone.utc)


class MayDate(date, metaclass=_Real):
    @classmethod
    def today(cls):
        return cls(2026, 12, 31)


@pytest.fixture()
def may_utc(client, monkeypatch):
    """Đồng hồ CRM thật (work.now / now_s / today) trên máy chủ giờ UTC lúc UTC_NOW; mọi module app.* thấy đồng hồ máy đó."""
    monkeypatch.setattr(work, "now", _REAL["now"])
    monkeypatch.setattr(work, "now_s", _REAL["now_s"])
    monkeypatch.setattr(timesheet, "now", _REAL["now"])
    for name, mod in list(sys.modules.items()):
        if name == "app" or name.startswith("app."):
            for k, v in list(vars(mod).items()):
                if v is datetime:
                    monkeypatch.setattr(mod, k, MayDT)
                elif v is date:
                    monkeypatch.setattr(mod, k, MayDate)
    assert (work.now_s(), work.now(), work.today()) == (VN_NOW, datetime(2027, 1, 1, 1, 30), date(2027, 1, 1))


def test_dong_ho_crm_suy_tu_mot_diem_gio_utc(monkeypatch):
    monkeypatch.setattr(work, "_utc", lambda: UTC_NOW)
    assert work.now_s() == VN_NOW and work.now() == datetime(2027, 1, 1, 1, 30) and work.today() == date(2027, 1, 1)


# ---------------------------------------------------------------------------
# Dò mã: giờ máy trần
# ---------------------------------------------------------------------------
APP = Path(__file__).resolve().parent.parent / "app"
CHECKS = {
    "now": re.compile(r"\b(?!work\.)\w+\.now\(\s*\)"),                   # datetime.now() không múi giờ
    "today": re.compile(r"\b(?!work\.)\w+\.today\(\s*\)"),               # date.today() / datetime.today()
    "fromtimestamp": re.compile(r"(?<!utc)fromtimestamp\(\s*[^,()]+\)"),  # fromtimestamp(t) không múi giờ
    "time_local": re.compile(r"\btime\.(?:localtime|ctime|strftime|mktime)\("),
    "sql_localtime": re.compile(r"'localtime'"),                         # SQLite: giờ của máy (VPS: UTC)
    "sql_now": re.compile(r"'now'"),                                     # SQLite: giờ UTC
}
GIU = {  # (tệp, loại): số chỗ được giữ — lý do
    ("ai_act.py", "now"): 4,        # đề xuất thao tác của trợ lý: ghi và so cùng một đồng hồ máy (hết hạn sau 30 phút), giờ không hiện ở đâu
    ("backup.py", "now"): 3,        # nhịp chụp DB lên Postgres (chỉ khi có DATABASE_URL — VPS không dùng): ghi và so cùng đồng hồ máy
    ("backup.py", "sql_now"): 5,    # bản sao chỉ giữ 90 / 120 / 400 ngày gần nhất: lệch 7 giờ ở biên không sao
    ("main.py", "now"): 3,          # khoá đăng nhập 5 phút sau 5 lần sai: trong bộ nhớ, so cùng đồng hồ máy
    ("sync.py", "sql_now"): 1,      # doanh số 365 ngày của đuôi tên chưa nhận ra
    ("extras.py", "sql_now"): 3,    # doanh số 365 ngày
    ("reports.py", "sql_now"): 1,   # doanh số nhãn hiệu 365 ngày
    ("notify.py", "sql_now"): 1,    # dọn thông báo cũ hơn 30 ngày
}


def _code_lines(p):
    """Các dòng mã của tệp, đã bỏ chú thích (# …); chuỗi giữ nguyên (câu SQL nằm trong chuỗi)."""
    src = p.read_text(encoding="utf-8")
    lines = src.split("\n")
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            r, c = tok.start
            lines[r - 1] = lines[r - 1][:c]
    return lines


def test_khong_dung_gio_may_tran():
    found, where = {}, {}
    for p in sorted(APP.glob("*.py")):
        for i, line in enumerate(_code_lines(p), 1):
            for kind, rx in CHECKS.items():
                for _ in rx.finditer(line):
                    found[(p.name, kind)] = found.get((p.name, kind), 0) + 1
                    where.setdefault((p.name, kind), []).append(f"app/{p.name}:{i}: {line.strip()[:140]}")
    bad = [w for k, n in found.items() if n > GIU.get(k, 0) for w in where[k]]
    assert not bad, ("Giờ máy trần — máy chủ chạy giờ UTC: dùng work.now() / work.now_s() / work.today() (hoặc tham số giờ VN cho SQLite); "
                     "chỗ cố ý dùng giờ máy thì thêm vào GIU kèm lý do:\n" + "\n".join(bad))


# ---------------------------------------------------------------------------
# Đồng bộ KiotViet: mốc "sửa từ lúc" lần chuyển tiếp, giờ lưu, ngày tải đủ khách / sổ quỹ
# ---------------------------------------------------------------------------
class _K:
    calls = []

    def branches(self):
        return []

    def users(self):
        return []

    def customers(self, frm=None):
        _K.calls.append(("customers", frm))
        return []

    def products(self, frm=None):
        return [{"id": 1, "code": "SP1", "name": "SP 1", "inventories": [{"branchId": 1, "branchName": "CN 1", "onHand": 5}]}]

    def cashflow(self, start, end, **kw):
        _K.calls.append(("cashbook" if "partner_type" in kw else "cashflow", start, end))
        return []


def test_dong_bo_moc_chuyen_tiep_khong_sot_va_ghi_gio_vn(may_utc, monkeypatch):
    calls = _K.calls = []
    monkeypatch.setattr(sync, "KiotClient", _K)
    for f in ("_sync_invoices", "_sync_orders", "_sync_returns"):
        monkeypatch.setattr(sync, f, lambda k, _f=f, **kw: calls.append((_f, kw.get("last_modified_from"))) or 0)
    monkeypatch.setattr(vat, "sync_moves", lambda k: None)
    monkeypatch.setattr(backup, "restore_customer_manual", lambda: None)
    monkeypatch.setattr(debt_score, "tick", lambda auto=True, sync_at=None: calls.append(("tick", sync_at)))
    monkeypatch.setattr(sync, "_heavy_at", [0.0])
    monkeypatch.setattr(sync, "_last_fp", [None])
    # bản cũ ghi last_sync bằng giờ máy (UTC): lượt lúc 01:20 giờ VN ngày 01/01 lưu "2026-12-31T18:20:00", ngày tải đủ khách là ngày UTC
    for k, v in (("last_sync", "2026-12-31T18:20:00"), ("cust_full_day", "2026-12-31"), ("verified_v1", "1"), ("returns_filled", "1"),
                 ("cashflow_filled", "1"), ("cashbook_filled", "1")):
        db.set_meta(k, v)
    assert sync.sync_all(light=True)["ok"]
    frm = {c[1] for c in calls if c[0] in ("_sync_invoices", "_sync_orders", "_sync_returns")}
    assert frm == {"2026-12-31T17:20:00"}                   # giá trị cũ đọc như giờ VN, lùi 60 phút: lùi thêm 7 giờ một lần, không cộng 7 giờ
    assert max(frm) <= "2026-12-31T18:10:00"                 # không muộn hơn mốc bản cũ gửi (giá trị cũ − 10 phút): không sót chứng từ
    assert ("customers", None) in calls and db.get_meta("cust_full_day") == "2027-01-01"     # sang ngày VN mới: tải lại đủ khách
    assert ("cashflow", "2026-11-22", "2027-01-02") in calls and ("cashbook", "2026-11-22", "2027-01-02") in calls
    assert ("tick", "2027-01-01T01:30:15") in calls
    assert db.get_meta("last_sync") == db.get_meta("stock_at") == "2027-01-01T01:30:15"
    log = db.one("SELECT started, finished FROM sync_log ORDER BY id DESC LIMIT 1")
    assert (log["started"], log["finished"]) == ("2027-01-01T01:30:15", "2027-01-01T01:30:15")
    assert [r["d"] for r in db.rows("SELECT DISTINCT d FROM kv_stock_daily")] == ["2027-01-01"]
    calls.clear()
    assert sync.sync_all(light=True)["ok"]                  # lượt nhanh kế tiếp: mốc = lúc bắt đầu lượt trước (giờ VN) − 60 phút
    assert {c[1] for c in calls if c[0] == "_sync_invoices"} == {"2027-01-01T00:30:15"}
    assert ("customers", "2027-01-01T00:30:15") in calls and ("cashflow", "2026-12-30", "2027-01-02") in calls


def test_dong_bo_nhanh_quy_trinh_moc_gio_vn(may_utc, monkeypatch):
    frm = []
    monkeypatch.setattr(sync, "KiotClient", lambda: object())
    monkeypatch.setattr(sync, "_fast_k", [None])
    monkeypatch.setattr(sync, "_sync_invoices", lambda k, **kw: frm.append(kw["last_modified_from"]) or 0)
    monkeypatch.setattr(sync, "_sync_orders", lambda k, **kw: 0)
    db.set_meta("last_sync", "2026-12-31T18:20:00")         # bản cũ: giờ UTC
    assert sync.sync_recent() == 0
    assert frm == ["2026-12-31T17:50:00"] and db.get_meta("wf_fast_from") == "2027-01-01T01:30:15"
    assert sync.sync_recent() == 0 and frm[-1] == "2027-01-01T01:00:15"     # mốc mới (giờ VN) lớn hơn giá trị UTC cũ: max() chọn mốc mới


def test_gio_dong_bo_khong_quy_doi_theo_gio_may(may_utc):
    """Chấm công nợ chỉ cho chốt đợt khi số tính từ lượt đồng bộ SAU khi hết ân hạn: giờ đồng bộ đã là giờ VN, quy đổi theo giờ máy
    (UTC) sẽ cộng thêm 7 giờ → coi lượt 20:00 ngày hết ân hạn là 03:00 hôm sau."""
    assert debt_score._vn("2027-01-23T00:30:00") == "2027-01-23T00:30:00"
    assert debt_score._vn("2027-01-22T17:30:00+00:00") == "2027-01-23T00:30:00"           # chuỗi có múi giờ: đổi về giờ VN
    rnd = {"grace_end": "2027-01-22"}
    assert debt_score.sync_ok(dict(rnd, sync_at="2027-01-22T20:00:00")) == (False, "2027-01-22T20:00:00")
    assert debt_score.sync_ok(dict(rnd, sync_at="2027-01-23T00:30:00")) == (True, "2027-01-23T00:30:00")
    assert campaign_export._vn("2027-01-01T01:30:15") == "01/01/2027 01:30"               # sheet thưởng chiến dịch: không cộng 7 giờ


# ---------------------------------------------------------------------------
# Hôm nay / tháng này theo giờ VN (0h–7h sáng giờ VN, ngày của máy UTC còn là hôm qua)
# ---------------------------------------------------------------------------
def test_viec_hom_nay_va_qua_han_theo_ngay_vn(admin, may_utc):
    with db.cursor() as con:
        for title, due in (("Hạn hôm qua", "2026-12-31"), ("Hạn hôm nay", "2027-01-01"), ("Hạn mai", "2027-01-02")):
            con.execute("INSERT INTO tasks(title,type,due_date,assigned_to,status,created,created_by) VALUES(?,'call',?,'Quản trị','open','','Quản trị')",
                        (title, due))
    rows = {r["title"]: (r["overdue"], r["today"]) for r in admin.get("/api/tasks?status=open").json()}
    assert rows == {"Hạn hôm qua": (True, False), "Hạn hôm nay": (False, True), "Hạn mai": (False, False)}
    ov = admin.get("/api/overview").json()
    assert (ov["tasks_today"], ov["tasks_overdue"]) == (1, 1)
    d = admin.get("/api/tasks/today").json()
    assert d["today"] == "2027-01-01" and {t["title"]: (t["overdue"], t["today"]) for t in d["tasks"]} == rows
    assert {a["key"]: a["n"] for a in admin.get("/api/alerts").json()}.get("tasks") == 1
    tid = admin.post("/api/tasks", json={"title": "Không ghi hạn", "type": "call"}).json()["id"]
    t = db.one("SELECT due_date, created FROM tasks WHERE id=?", (tid,))
    assert (t["due_date"], t["created"]) == ("2027-01-01", "2027-01-01T01:30")
    assert extras._now() == "2027-01-01T01:30"


def test_cong_no_sinh_nhat_va_thang_mac_dinh_theo_ngay_vn(admin, may_utc):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,debt,birth_date) VALUES(1,'KH1','Khách 1',1,1000,'1990-01-01')")
        con.execute("INSERT INTO customers(id,code,name,is_active,debt,birth_date) VALUES(2,'KH2','Khách 2',1,0,'1990-12-31')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(1,'HD1',1,'2026-12-01 10:00:00',1,1000)")
    r = next(x for x in reports.debt_aging()["rows"] if x["id"] == 1)
    assert (r["oldest_days"], r["overdue_days"], r["overdue"]) == (31, 1, 1000)       # hạn chung 30 ngày: tính tới hôm nay giờ VN
    assert reports._month_range() == ("2027-01-01", "2027-02-01", "2027-01") and reports.debt_months()[0] == "2027-01"
    assert [(b["code"], b["days_until"]) for b in reports.birthdays(2)] == [("KH1", 0)]  # sinh nhật hôm nay (01/01); 31/12 đã qua
    assert "filename=debts_2027-01-01_2027-01-01.xlsx" in admin.get("/api/export/debts").headers["content-disposition"]


def test_bien_dong_khach_va_tuoi_don_theo_gio_vn(admin, may_utc):
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,created_date) VALUES(1,'KH1','Khách 1',1,'2026-06-01 09:00:00')")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,total_payment) VALUES(1,'HD1',1,'2027-01-01 00:45:00',1,1000,1000)")
        con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total,total_payment) VALUES(2,'HD2',1,'2026-12-28 01:00:00',1,1000,0)")
        con.execute("INSERT INTO orders(id,code,customer_id,purchase_date,status,total) VALUES(1,'DH1',1,'2026-12-28 01:00:00',1,1000)")
    assert "2027-01" in [r["ym"] for r in reports.customer_trend(2)]                      # tháng hiện tại theo giờ VN
    j = reports.order_journey("2026-12-01", "2027-01-01")
    assert [o["age_days"] for o in j["stuck"]] == [4] and [i["age_days"] for i in j["unpaid_list"]] == [4]   # 4,02 ngày tới 01:30 giờ VN


def test_tro_ly_dem_cau_hoi_va_dang_nhap_theo_gio_vn(client, may_utc):
    add_user("sale.ai", role="sale", dept="SALE", sale_name="Sale AI")
    db.set_meta("ai_users", json.dumps(["sale.ai"]))
    db.set_meta("ai_block", "chặn thử")
    with db.cursor() as con:                                 # câu hỏi 23:50 tối qua (giờ VN): không tính vào hôm nay
        con.execute("""INSERT INTO ai_log(at,username,question,answer,tools,model,in_tok,out_tok,ms,ok,cache_tok)
                       VALUES('2026-12-31T23:50:00','sale.ai','q','a','[]','',0,0,0,1,0)""")
    u = login(client, "sale.ai")
    assert db.one("SELECT last_login FROM crm_users WHERE username='sale.ai'")["last_login"] == "2027-01-01T01:30:15"
    r = u.post("/api/ai/ask", json={"q": "chặn thử"}).json()
    assert r["blocked"] and r["used"] == 1
    assert db.one("SELECT at FROM ai_log WHERE id=?", (r["id"],))["at"] == "2027-01-01T01:30:15"
    assert ai._rng(None, None) == ("2027-01-01", "2027-01-01")


def test_ho_tro_khach_okr_va_ten_tep_theo_ngay_vn(admin, may_utc):
    r = pos.compute([{"day": "2026-12-01", "end_day": "2026-12-31", "customers": "[]", "gifts": "[]", "costs": "[]", "brands": "",
                      "kind": "store"}])[0]
    assert (r["status"], r["days_left"]) == ("expired", -1)                               # hạn theo dõi 31/12 đã qua
    assert okr_score.plan_pct("2027-01-01", "2027-01-31") == 0                             # chu kỳ bắt đầu hôm nay: đã bắt đầu
    assert "01012027" in admin.get("/api/kho/stock/export").headers["content-disposition"]
