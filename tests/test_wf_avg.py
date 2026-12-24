"""Sprint 5.7: thời gian trung bình để hoàn thành trên báo cáo Quy trình. Chỉ tính phiếu có lịch sử đủ và khớp, theo đúng phiên bản
quy trình của phiếu; phiếu thiếu lịch sử bị loại khỏi mẫu số chứ không thành 0 phút. Dữ liệu giả, "bây giờ" là thứ sáu 11/12/2026 09:00."""
import json

import pytest
from conftest import add_user, login

from app import db, workflow

N = {"type": "creator"}


@pytest.fixture()
def qt(admin):
    add_user("nv1", role="sale", dept="SALE", sale_name="Sale 1")
    add_user("nv2", role="sale", dept="SALE", sale_name="Sale 2")
    workflow._pcache.clear()
    code = admin.post("/api/wf/templates", json={"name": "Đo giờ (giả)", "grp": "Kho", "prefix": "DOG"}).json()["code"]
    admin.post(f"/api/wf/templates/{code}", json={"steps": buoc(3)})
    return code


def buoc(n):
    return [{"name": f"Bước {i + 1}", "who": N, "hours": 4, "mode": "do"} for i in range(n)]


def them(code, log, closed="2026-12-10T17:30", status="done", ver=None, ai="nv1"):
    """log: (giờ, thao tác, từ bước, đến bước)."""
    with db.cursor() as con:
        tid = con.execute("""INSERT INTO wf_tickets(tpl,tver,code,title,step,status,created,created_by,closed,rev,data)
                             VALUES(?,?,'X','Phiếu giả',0,?,?,?,?,0,'{}')""",
                          (code, ver or workflow.template(code)["ver"], status, log[0][0] if log else closed, ai, closed)).lastrowid
        con.executemany("INSERT INTO wf_log(ticket_id,at,who,action,from_step,to_step) VALUES(?,?,?,?,?,?)", [(tid, at, ai, a, x, y) for at, a, x, y in log])
    return tid


def di(tu, *moc):
    """Lịch sử chuẩn: tạo lúc tu, mỗi mốc sau là một lần chuyển, mốc cuối là hoàn thành."""
    return [(tu, "create", None, 0)] + [(m, "next", i, i + 1) for i, m in enumerate(moc[:-1])] + [(moc[-1], "done", len(moc) - 1, None)]


# Ngày làm việc 8:00–12:00, 13:30–17:30 = 8 giờ
TAM = di("2026-12-10T08:00", "2026-12-10T09:00", "2026-12-10T14:00", "2026-12-10T17:30")          # 8 giờ trong một ngày
MUOI_HAI = di("2026-12-09T13:30", "2026-12-09T15:00", "2026-12-10T08:00", "2026-12-10T17:30")     # 4 + 8 = 12 giờ
KHONG = di("2026-12-10T18:00", "2026-12-10T18:10", "2026-12-10T18:20", "2026-12-10T18:30")        # ngoài giờ làm việc: 0 phút thật


def tong(client, code, days=30):
    r = client.get(f"/api/wf/report?tpl={code}&days={days}")
    assert r.status_code == 200, r.text
    t = r.json()["totals"]
    return t["done"], t["avg_done"], t["avg_done_n"], t["avg_done_missing"]


def test_tam_gio_muoi_hai_gio_va_mot_phieu_thieu(admin, qt):
    them(qt, TAM)
    them(qt, MUOI_HAI)
    them(qt, TAM[:1])                                                       # chỉ còn dòng tạo phiếu
    assert tong(admin, qt) == (3, 600, 2, 1)                                # 10 giờ, tính trên 2/3 phiếu


def test_khong_phut_khac_khong_co_so(admin, qt):
    assert tong(admin, qt) == (0, None, 0, 0)                               # chưa có phiếu
    a = them(qt, [])
    them(qt, TAM[1:])
    assert tong(admin, qt) == (2, None, 0, 2)                               # toàn thiếu lịch sử
    with db.cursor() as con:
        con.execute("DELETE FROM wf_tickets")
        con.execute("DELETE FROM wf_log")
    assert a and them(qt, KHONG, closed="2026-12-10T18:30") and tong(admin, qt) == (1, 0, 1, 0)        # 0 phút là số thật
    them(qt, TAM)
    assert tong(admin, qt) == (2, 240, 2, 0)                                # 0 phút vẫn nằm trong mẫu số


@pytest.mark.parametrize("hong", [
    [TAM[0], TAM[2], TAM[3]],                                               # mất lần chuyển đầu
    [TAM[0], TAM[1], TAM[3]],                                               # mất lần chuyển giữa (vẫn có dòng qua bước cuối)
    TAM[:3],                                                                # mất dòng hoàn thành
    [TAM[0], TAM[1], ("2026-12-10T17:30", "done", 1, None)],                # hoàn thành khi chưa tới bước cuối
    [TAM[0], ("2026-12-10T07:00", "next", 0, 1), *TAM[2:]],                 # thời gian lùi
    [TAM[0], ("hôm qua", "next", 0, 1), *TAM[2:]],                          # giờ ghi sai
    [TAM[0], TAM[0], *TAM[1:]],                                             # hai dòng tạo phiếu
    [*TAM[:3], ("2026-12-10T16:00", "done", 2, None)],                      # kết thúc không khớp giờ đóng phiếu (mất lần mở lại)
    [*TAM[:2], ("2026-12-10T10:00", "hold", 1, 1), *TAM[2:]],               # tạm dừng mà không có dòng chạy tiếp
])
def test_lich_su_thieu_mot_phan_bi_loai(admin, qt, hong):
    them(qt, TAM)
    them(qt, hong)
    assert tong(admin, qt) == (2, 480, 1, 1)


def test_giu_cach_tinh_tam_dung_tra_buoc_mo_lai(admin, qt):
    d = "2026-12-10T"
    them(qt, [(d + "08:00", "create", None, 0), (d + "09:00", "next", 0, 1), (d + "09:30", "comment", 1, 1), (d + "10:00", "back", 1, 0), (d + "11:00", "next", 0, 1),
              (d + "11:00", "hold", 1, 1), (d + "14:30", "resume", 1, 1), (d + "15:30", "next", 1, 2), (d + "15:30", "assign", 2, 2), (d + "16:30", "approve", 2, None)],
         closed=d + "16:30")                                                # 08–11 = 3 giờ, dừng tới 14:30, thêm 2 giờ
    assert tong(admin, qt) == (1, 300, 1, 0)
    them(qt, [*TAM[:3], (d + "15:00", "done", 2, None), (d + "16:30", "reopen", None, 2), (d + "17:30", "done", 2, None)])   # 5,5 giờ rồi mở lại thêm 1 giờ
    assert tong(admin, qt) == (2, 345, 2, 0)


def test_dung_phien_ban_quy_trinh_cua_phieu(admin, qt):
    """Phiếu chạy theo bản 3 bước; quy trình sau đó còn 2 bước rồi thành 4 bước. Mỗi phiếu tính theo số bước của bản nó chạy."""
    cu = workflow.template(qt)["ver"]
    them(qt, TAM)
    hai = admin.post(f"/api/wf/templates/{qt}", json={"steps": buoc(2)}).json()["ver"]
    them(qt, di("2026-12-10T08:00", "2026-12-10T09:00", "2026-12-10T10:00"), closed="2026-12-10T10:00")            # 2 giờ
    assert admin.post(f"/api/wf/templates/{qt}", json={"steps": buoc(4)}).json()["ver"] > hai > cu
    assert tong(admin, qt) == (2, 300, 2, 0)
    them(qt, TAM)                                                           # bản 4 bước mà lịch sử dừng ở bước 3: không khớp
    them(qt, TAM, ver=99)                                                   # không còn bản quy trình đó
    assert tong(admin, qt) == (4, 300, 2, 2)


def test_chi_tinh_phieu_duoc_xem_va_dong_trong_ky(client, admin, qt):
    them(qt, TAM, ai="nv1")
    them(qt, MUOI_HAI, ai="nv2")
    them(qt, TAM[:1], ai="nv2")
    them(qt, di("2026-10-01T08:00", "2026-10-01T09:00", "2026-10-01T10:00", "2026-10-01T11:00"), closed="2026-10-01T11:00", ai="nv1")
    them(qt, [*TAM[:3], ("2026-12-10T17:30", "fail", 2, None)], status="failed", ai="nv1")                         # thất bại: không phải hoàn thành
    with db.cursor() as con:
        cfg = json.loads(con.execute("SELECT cfg FROM wf_templates WHERE code=?", (qt,)).fetchone()[0] or "{}")
        con.execute("UPDATE wf_templates SET cfg=? WHERE code=?", (json.dumps({**cfg, "public": False}), qt))
    assert tong(admin, qt) == (3, 600, 2, 1) and tong(admin, qt, 90) == (4, 460, 3, 1)
    assert tong(login(client, "nv1"), qt) == (1, 480, 1, 0)
    assert tong(login(client, "nv2"), qt) == (2, 720, 1, 1)


def test_phieu_chay_that_qua_api(client, admin, qt):
    """Lịch sử do chính máy chủ ghi khi làm thật luôn được coi là đủ."""
    login(client, "nv1")
    tid = client.post("/api/wf/tickets", json={"tpl": qt, "title": "Làm thật"}).json()["id"]
    for to in ("next", "next", 0, "next", "next", "next"):
        r = client.post(f"/api/wf/tickets/{tid}/move", json={"to": to, "note": "x", "rev": db.one("SELECT rev FROM wf_tickets WHERE id=?", (tid,))["rev"]})
        assert r.status_code == 200, r.text
    assert tong(login(client, "admin", "admin-test"), qt) == (1, 0, 1, 0)
