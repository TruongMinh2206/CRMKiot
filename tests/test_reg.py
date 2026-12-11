"""Đăng ký lịch làm: cách cộng công theo mã, quyền sửa, khoá tuần / tháng, tự tạo lịch, nhập từ sheet.
Hôm nay trong bộ kiểm tra = thứ 6, 11/12/2026 (xem conftest.TODAY)."""
from app import db, timesheet
from conftest import add_person, add_user, login


def _cells(c, pid, cells):
    return c.post("/api/ts/reg", json={"cells": [{"person_id": pid, "d": d, "code": k} for d, k in cells.items()]})


def _row(c, pid, month="2026-12"):
    r = c.get(f"/api/ts/reg?month={month}")
    assert r.status_code == 200, r.text
    return next(p for p in r.json()["people"] if p["id"] == pid)


def _off_auto():
    db.set_meta("ts_reg_auto", "0")


# ---------------------------------------------------------------------------
# Cách cộng (hằng REG – đã đối chiếu với công thức sheet cũ)
# ---------------------------------------------------------------------------
def test_bang_ma_cong(admin):
    _off_auto()
    pid = add_person("Nguyễn Văn A")
    r = _cells(admin, pid, {"2026-12-14": "F", "2026-12-15": "S", "2026-12-16": "P", "2026-12-17": "PS",
                            "2026-12-18": "KK", "2026-12-19": "N", "2026-12-20": "OF"})
    assert r.status_code == 200, r.text
    p = _row(admin, pid)
    assert p["work"] == 2.0          # F 1 + S 0,5 + PS 0,5
    assert p["paid"] == 1.5          # P 1 + PS 0,5
    assert p["unpaid"] == 1.5        # S 0,5 + N 1
    assert p["trip"] == 1.0          # KK
    assert p["sum"] == 6.0           # OF không tính


def test_ma_viet_thuong_va_ma_cu_duoc_nhan(admin):
    _off_auto()
    pid = add_person("B")
    assert _cells(admin, pid, {"2026-12-14": "f", "2026-12-15": "o", "2026-12-16": "cd", "2026-12-17": "off"}).status_code == 200
    assert _row(admin, pid)["cells"] == {"2026-12-14": "F", "2026-12-15": "Ô", "2026-12-16": "CĐ", "2026-12-17": "OF"}


def test_ma_la_bi_tu_choi(admin):
    pid = add_person("C")
    r = _cells(admin, pid, {"2026-12-14": "XYZ"})
    assert r.status_code == 400


def test_o_trong_la_xoa(admin):
    _off_auto()
    pid = add_person("D")
    _cells(admin, pid, {"2026-12-14": "F"})
    _cells(admin, pid, {"2026-12-14": ""})
    assert _row(admin, pid)["cells"] == {}


# ---------------------------------------------------------------------------
# Quyền sửa
# ---------------------------------------------------------------------------
def test_nhan_vien_chi_sua_dong_cua_minh(client):
    _off_auto()
    add_user("kho.a", role="kho", dept="KHO")
    me, other = add_person("Kho A", "kho.a"), add_person("Kho B")
    c = login(client, "kho.a")
    assert _cells(c, me, {"2026-12-14": "F"}).status_code == 200
    assert _cells(c, other, {"2026-12-14": "F"}).status_code == 403


def test_nhan_vien_khong_sua_ngay_da_qua(client):
    add_user("kho.b", role="kho", dept="KHO")
    me = add_person("Kho B", "kho.b")
    c = login(client, "kho.b")
    assert _cells(c, me, {"2026-12-10": "F"}).status_code == 403
    assert _cells(c, me, {"2026-12-11": "F"}).status_code == 200      # hôm nay vẫn sửa được


def test_khoa_tuan_chan_nhan_vien_khong_chan_hcns(client):
    add_user("kho.c", role="kho", dept="KHO")
    add_user("hcns.c", role="hcns", dept="HCNS")
    me = add_person("Kho C", "kho.c")
    h = login(client, "hcns.c")
    r = h.post("/api/ts/reg/lock", json={"week": "2026-12-16", "lock": True})     # ngày bất kỳ trong tuần 14–20/12
    assert r.json()["wlocks"] == ["2026-12-14"]
    assert _cells(h, me, {"2026-12-15": "F"}).status_code == 200
    c = login(client, "kho.c")
    assert _cells(c, me, {"2026-12-20": "NT"}).status_code == 403
    assert _cells(c, me, {"2026-12-21": "F"}).status_code == 200                  # tuần sau vẫn mở


def test_khoa_thang(client):
    add_user("kho.d", role="kho", dept="KHO")
    add_user("hcns.d", role="hcns", dept="HCNS")
    me = add_person("Kho D", "kho.d")
    login(client, "hcns.d").post("/api/ts/reg/lock", json={"month": "2027-01", "lock": True})
    c = login(client, "kho.d")
    assert _cells(c, me, {"2027-01-05": "F"}).status_code == 403
    assert _cells(c, me, {"2026-12-30": "F"}).status_code == 200


def test_nhan_vien_khong_khoa_duoc(client):
    add_user("kho.e", role="kho", dept="KHO")
    assert login(client, "kho.e").post("/api/ts/reg/lock", json={"week": "2026-12-14", "lock": True}).status_code == 403


# ---------------------------------------------------------------------------
# Tự tạo lịch
# ---------------------------------------------------------------------------
def test_tu_tao_lich_mac_dinh(admin):
    pid = add_person("E")
    db.set_meta("ts_reg_auto", "1")
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-01','Tết Dương lịch')")
    c = _row(admin, pid)["cells"]
    assert "2026-12-10" not in c                       # không điền ngày đã qua
    assert c["2026-12-11"] == "F"                      # thứ 6
    assert c["2026-12-12"] == "S"                      # thứ 7
    assert c["2026-12-13"] == "NT"                     # chủ nhật
    assert c["2026-12-31"] == "F"
    jan = _row(admin, pid, "2027-01")["cells"]
    assert jan["2027-01-01"] == "L"                    # ngày lễ
    assert len(jan) == 31


def test_tu_tao_lich_theo_thoi_quen(admin):
    """Người hay làm cả thứ 7 (kho) thì tháng sau thứ 7 cũng là F."""
    pid = add_person("F")
    _off_auto()
    _cells(admin, pid, {d: "F" for d in ("2026-11-14", "2026-11-21", "2026-11-28", "2026-12-05")})
    db.set_meta("ts_reg_auto", "1")
    jan = _row(admin, pid, "2027-01")["cells"]
    assert jan["2027-01-02"] == "F"                    # thứ 7


def test_dien_not_ngay_cuoi_thang(admin):
    """Lỗi cũ: sheet chỉ đến 30/12 nên 31/12 trống (người đã có lịch trong tháng thì không được tự tạo)."""
    pid = add_person("Nhập từ sheet")
    _off_auto()
    _cells(admin, pid, {f"2026-12-{d:02d}": "F" for d in range(1, 31)})
    db.set_meta("ts_reg_auto", "1")
    assert _row(admin, pid)["cells"]["2026-12-31"] == "F"           # thứ 5


def test_dien_not_chi_mot_lan(admin):
    """Ai cố ý xoá ô cuối tháng sau khi CRM đã điền nốt thì không bị điền lại."""
    pid = add_person("H")
    _off_auto()
    _cells(admin, pid, {"2026-12-30": "F"})
    db.set_meta("ts_reg_auto", "1")
    _row(admin, pid)
    _cells(admin, pid, {"2026-12-31": ""})
    assert "2026-12-31" not in _row(admin, pid)["cells"]


def test_khong_tao_lich_cho_nguoi_nghi_viec(admin):
    pid = add_person("Đã nghỉ")
    _off_auto()
    _cells(admin, pid, {"2026-12-20": "OF"})
    db.set_meta("ts_reg_auto", "1")
    assert _row(admin, pid)["cells"] == {"2026-12-20": "OF"}
    assert _row(admin, pid, "2027-01")["cells"] == {}


def test_them_ngay_le_sau_khi_da_tu_tao_lich(admin):
    pid, mine = add_person("I"), add_person("K")
    db.set_meta("ts_reg_auto", "1")
    _row(admin, pid, "2027-01")
    _cells(admin, mine, {"2027-01-01": "CT"})                       # người dùng tự đăng ký → giữ nguyên
    assert admin.post("/api/ts/holiday", json={"d": "2027-01-01", "name": "Tết Dương lịch"}).status_code == 200
    assert _row(admin, pid, "2027-01")["cells"]["2027-01-01"] == "L"
    assert _row(admin, mine, "2027-01")["cells"]["2027-01-01"] == "CT"


def test_tat_tu_tao_lich(admin):
    pid = add_person("G")
    _off_auto()
    assert _row(admin, pid)["cells"] == {}


# ---------------------------------------------------------------------------
# Nhập tab tháng từ Google Sheet
# ---------------------------------------------------------------------------
def test_nhap_sheet(admin):
    _off_auto()
    rows = [["ĐĂNG KÝ LỊCH LÀM THÁNG 12"],
            ["STT", "Mã NV", "Tên", "Bộ phận", "Cấp bậc", "Hình thức làm việc", "30/11", "1/12", "2/12"],
            ["1", "NV01", "Trần Thị Mẫu", "Kho", "NV", "Full-Time", "F", "S", "zz"],
            ["Ghi chú"]]
    r = admin.post("/api/ts/reg/import", json={"rows": rows, "year": 2026})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["people_new"] == 1 and j["cells"] == 2 and j["unknown"] == {"zz": 1}
    p = db.one("SELECT * FROM ts_people WHERE name='Trần Thị Mẫu'")
    assert p["code"] == "NV01" and p["dept"] == "Kho"
    got = {r["d"]: r["code"] for r in db.rows("SELECT d, code FROM ts_reg WHERE person_id=?", (p["id"],))}
    assert got == {"2026-11-30": "F", "2026-12-01": "S"}


def test_reg_code_khop_bang_REG():
    assert timesheet._reg_code(" ps ") == "PS"
    assert timesheet._reg_code("ONLINE") == "ON"
    assert timesheet._reg_code("") is None
