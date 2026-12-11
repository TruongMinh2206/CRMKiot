"""Lịch đăng ký (ts_reg) đọc vào bảng công; đơn đã duyệt ghi ngược vào lịch đăng ký.
Hôm nay = thứ 6, 11/12/2026. Ca mặc định 08:00–17:30, làm T2–T7."""
from app import db
from conftest import add_person, add_user, login


def _reg(pid, cells):
    with db.cursor() as con:
        for d, code in cells.items():
            con.execute("INSERT OR REPLACE INTO ts_reg(person_id,d,code,updated_by,updated) VALUES(?,?,?,'test','')", (pid, d, code))


def _att(pid, d, cin=None, cout=None, kind=""):
    with db.cursor() as con:
        con.execute("INSERT OR REPLACE INTO ts_days(person_id,d,cin,cout,kind,source) VALUES(?,?,?,?,?,'test')", (pid, d, cin, cout, kind))


def _days(c, pid, month="2026-12"):
    r = c.get(f"/api/ts?month={month}&person={pid}")
    assert r.status_code == 200, r.text
    return r.json(), {o["d"]: o for o in r.json()["days"]}


def test_nghi_tuan_khong_bao_chua_cham_cong(admin):
    pid = add_person("A")
    _reg(pid, {"2026-12-05": "NT"})                      # thứ 7 – ngày làm theo ca, nhưng đã đăng ký nghỉ tuần
    _, D = _days(admin, pid)
    assert D["2026-12-05"]["state"] == "off" and D["2026-12-05"]["code"] == "NT"
    assert D["2026-12-04"]["state"] == "none"             # thứ 6 không đăng ký, không chấm công → vẫn báo


def test_dang_ky_F_ngay_chu_nhat_la_ngay_lam(admin):
    pid = add_person("B")
    _reg(pid, {"2026-12-06": "F"})                        # chủ nhật
    _att(pid, "2026-12-06", "08:00", "17:30")
    _, D = _days(admin, pid)
    assert D["2026-12-06"]["state"] == "ok" and D["2026-12-06"]["work"] == 1


def test_nghi_phep_dang_ky(admin):
    pid = add_person("C")
    _reg(pid, {"2026-12-03": "P", "2026-12-04": "Ô", "2026-12-02": "N"})
    j, D = _days(admin, pid)
    assert D["2026-12-03"]["state"] == "leave" and D["2026-12-03"]["leave"] == 1
    assert D["2026-12-04"]["state"] == "leave" and D["2026-12-04"]["leave"] == 0      # ốm: có lương nhưng không trừ phép năm
    assert D["2026-12-02"]["state"] == "unpaid"
    assert j["leave_year"]["used"] == 1


def test_lam_nua_ngay_khong_tinh_ve_som(admin):
    pid = add_person("D")
    _reg(pid, {"2026-12-05": "S", "2026-12-04": "PC"})
    _att(pid, "2026-12-05", "08:00", "12:00")
    _att(pid, "2026-12-04", "08:00", "12:00")
    j, D = _days(admin, pid)
    s = D["2026-12-05"]
    assert (s["state"], s["work"], s["early"]) == ("ok", 0.5, 0)
    pc = D["2026-12-04"]
    assert (pc["state"], pc["work"], pc["leave"], pc["early"]) == ("leave", 0.5, 0.5, 0)
    assert j["leave_year"]["used"] == 0.5


def test_cong_tac_kiem_kho_khong_can_cham_cong(admin):
    pid = add_person("E")
    _reg(pid, {"2026-12-01": "CT", "2026-12-02": "KK", "2026-12-03": "ON"})
    j, D = _days(admin, pid)
    assert [D[d]["state"] for d in ("2026-12-01", "2026-12-02", "2026-12-03")] == ["trip"] * 3
    assert D["2026-12-01"]["work"] == 1 and D["2026-12-02"]["work"] == 0 and D["2026-12-03"]["work"] == 1   # như cột "công" của sheet
    assert j["total"]["trip"] == 3


def test_hcns_sua_tay_thang_lich_dang_ky(admin):
    pid = add_person("F")
    _reg(pid, {"2026-12-03": "P"})
    _att(pid, "2026-12-03", kind="KP")                     # HCNS đánh nghỉ không phép
    _, D = _days(admin, pid)
    assert D["2026-12-03"]["state"] == "absent" and D["2026-12-03"]["reg"] == ""


def test_dang_ky_nghi_nhung_van_di_lam(admin):
    pid = add_person("G")
    _reg(pid, {"2026-12-03": "P"})
    _att(pid, "2026-12-03", "08:00", "17:30")
    _, D = _days(admin, pid)
    assert D["2026-12-03"]["state"] == "ok" and D["2026-12-03"]["work"] == 1


def test_bang_cong_ca_cong_ty_cung_doc_lich(admin):
    pid = add_person("H")
    _reg(pid, {"2026-12-05": "NT"})
    g = admin.get("/api/ts/grid?month=2026-12").json()
    p = next(x for x in g["people"] if x["id"] == pid)
    assert next(o for o in p["days"] if o["d"] == "2026-12-05")["state"] == "off"


def test_duyet_don_ghi_vao_lich_dang_ky(client):
    add_user("kho.a", role="kho", dept="KHO")
    add_user("hcns.a", role="hcns", dept="HCNS")
    pid = add_person("Kho A", "kho.a")
    _reg(pid, {"2026-12-14": "F", "2026-12-15": "F"})
    c = login(client, "kho.a")
    assert c.post("/api/ts/request", json={"kind": "P", "d1": "2026-12-14", "d2": "2026-12-15", "reason": "Việc nhà"}).status_code == 200
    rid = db.one("SELECT id FROM ts_requests")["id"]
    h = login(client, "hcns.a")
    assert h.post(f"/api/ts/request/{rid}", json={"action": "approve"}).status_code == 200
    got = {r["d"]: r["code"] for r in db.rows("SELECT d, code FROM ts_reg WHERE person_id=?", (pid,))}
    assert got == {"2026-12-14": "P", "2026-12-15": "P"}
    j, _ = _days(h, pid)
    assert j["leave_year"]["used"] == 2                    # không cộng hai lần (bảng công + lịch đăng ký)
