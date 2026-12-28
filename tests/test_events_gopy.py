"""Sự Kiện Lớn: góp ý ở từng bước, danh sách Chờ chốt, LB AI đề xuất chỗ đặt (bộ mô phỏng), lọc lưu ý ở Tổng kết. Kiểm qua API. Dữ liệu giả."""
import json

import pytest

from app import ai as assistant, backup, db, events, lessons_ai

from conftest import add_user, login
from test_events_khung import EV, UI, luu_buoc, luu_y, tao, xem
from test_events_tabs import NODE, _node
from test_lessons_ai import env  # noqa: F401 — fixture dùng chung
from test_lessons_chiase import goi, sale2, sk as baihoc  # noqa: F401
from test_lessons_triage import lam


@pytest.fixture()
def sk(client):
    """dp: điều phối (không mở được Bài Học hay không tuỳ nhóm); an, binh: chỉ xem; khach: không mở được trang Sự kiện."""
    add_user("dp", "lead", "SALE", display_name="Điều Phối")
    add_user("an", "mkt", "MKT", display_name="Nguyễn An")
    add_user("binh", "mkt", "MKT", display_name="Trần Bình")
    with db.cursor() as con:
        con.execute("INSERT INTO roles(code,name,pages,scope,perms) VALUES('trong','Không trang','[]','own','[]')")
    add_user("khach", "trong", "KT")
    client.eid = tao(client)
    return client


def gop(c, text, step="b3", who="an", eid=None):
    r = login(c, who).post(f"/api/events/{eid or c.eid}/ideas", json={"text": text, "step": step})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def ds(c, who="dp", eid=None):
    r = login(c, who).get(f"/api/events/{eid or c.eid}/ideas")
    assert r.status_code == 200, r.text
    return r.json()


def lenh(c, viec, who="dp", eid=None, **b):
    return login(c, who).post(f"/api/events/{eid or c.eid}/ideas/{viec}", json=b)


def chot(c, *items, **kw):
    return lenh(c, "settle", items=[{"level": 0, **x} for x in items], **kw)


def luu(c, eid=None):
    return [(s["body"], s["step"], s["task_id"], s["level"]) for s in xem(login(c, "dp"), eid)["solutions"]]


def cho(c, **kw):
    """Danh sách Chờ chốt: (mã góp ý, chữ, chỗ đặt)."""
    return [(w["refs"], w["text"], w["at"]) for w in ds(c, **kw)["wait"]]


# ---------------------------------------------------------------- góp ý ở bước

def test_gop_y_moi_nguoi_xem_su_kien_thay_ngay(sk):
    i = gop(sk, "  Khách đến dồn cùng lúc  ")
    x, = ds(sk, "binh")["ideas"]
    assert (x["id"], x["step"], x["body"], x["by"], x["state"], x["mine"]) == (i, "b3", "Khách đến dồn cùng lúc", "Nguyễn An", "open", False)
    assert ds(sk, "an")["ideas"][0]["mine"] is True and "wait" not in ds(sk, "an")             # chờ chốt chỉ người điều phối có
    u = f"/api/events/{sk.eid}/ideas"
    for b in ({"text": " ", "step": "b3"}, {"text": "x", "step": "khongco"}, {"text": "x"}, {"text": "a" * 2001, "step": "b3"}):
        assert login(sk, "an").post(u, json=b).status_code == 400, b
    assert login(sk, "an").post("/api/events/999/ideas", json={"text": "x", "step": "b3"}).status_code == 404
    assert login(sk, "khach").get(u).status_code == 403 and sk.post(u, json={"text": "x", "step": "b3"}).status_code == 403


def test_xoa_gop_y_cua_minh_khi_chua_chot(sk):
    a, b = gop(sk, "Một"), gop(sk, "Hai")
    u = f"/api/events/{sk.eid}/ideas"
    assert login(sk, "binh").post(u, json={"id": a, "delete": True}).status_code == login(sk, "dp").post(u, json={"id": a, "delete": True}).status_code == 403
    assert login(sk, "an").post(u, json={"id": a, "delete": True}).status_code == 200 and [x["body"] for x in ds(sk, "an")["ideas"]] == ["Hai"]
    assert chot(sk, {"refs": [f"g{b}"], "text": "Hai", "step": "b3"}).status_code == 200
    assert login(sk, "an").post(u, json={"id": b, "delete": True}).status_code == 409


# ---------------------------------------------------------------- chốt, bỏ, đưa lại

def test_chot_nhieu_muc_mot_lan(sk):
    a, b, c = gop(sk, "Một bàn đón không kịp"), gop(sk, "Đón khách bị dồn"), gop(sk, "Thiếu ổ điện", "b2")
    assert cho(sk) == [([f"g{a}"], "Một bàn đón không kịp", "s:b3"), ([f"g{b}"], "Đón khách bị dồn", "s:b3"), ([f"g{c}"], "Thiếu ổ điện", "s:b2")]
    t = next(t for t in xem(sk)["tasks"] if t["phase"] == 1)["id"]
    r = chot(sk, {"refs": [f"g{a}", f"g{b}"], "text": "Bố trí 2 bàn đón", "step": "b3", "level": 1}, {"refs": [f"g{c}"], "text": "Mang ổ điện dự phòng", "task_id": t})
    assert r.json() == {"ok": True, "n": 2} and luu(sk) == [("Bố trí 2 bàn đón", "b3", None, 1), ("Mang ổ điện dự phòng", "b2", t, 0)]
    d = ds(sk)
    n = {s["body"]: s["id"] for s in xem(sk)["solutions"]}
    assert d["wait"] == [] and [(x["body"], x["note"]) for x in d["ideas"]] == [                 # xem lại được góp ý gốc của từng lưu ý
        ("Một bàn đón không kịp", n["Bố trí 2 bàn đón"]), ("Đón khách bị dồn", n["Bố trí 2 bàn đón"]), ("Thiếu ổ điện", n["Mang ổ điện dự phòng"])]
    assert {x["state"] for x in ds(sk, "an")["ideas"]} == {"used"}


def test_chot_trung_hoac_sai_thi_khong_ghi_gi(sk):
    a, b = gop(sk, "Một"), gop(sk, "Hai")
    ok = {"refs": [f"g{a}"], "text": "Một", "step": "b3"}
    for sai, ma in (({"refs": [f"g{b}"], "text": " ", "step": "b3"}, 400), ({"refs": [f"g{b}"], "text": "Hai", "step": "khongco"}, 400), ({"refs": [], "text": "x"}, 400),
                    ({"refs": ["g999"], "text": "x"}, 409), ({"refs": [f"g{a}"], "text": "x"}, 409), ({"refs": ["b1"], "text": "x"}, 409), ({"refs": [f"g{b}"], "same": 999}, 400)):
        assert chot(sk, ok, sai).status_code == ma, sai
        assert luu(sk) == [] and len(cho(sk)) == 2
    assert chot(sk, ok, who="an").status_code == 403 and lenh(sk, "drop", "an", refs=[f"g{a}"]).status_code == 403
    assert chot(sk, ok).status_code == 200 and chot(sk, ok).status_code == 409 and len(luu(sk)) == 1     # hai người cùng chốt
    khac = tao(sk)
    assert chot(sk, {"refs": [f"g{b}"], "text": "Hai"}, eid=khac).status_code == 409                    # góp ý của sự kiện khác


def test_gop_vao_luu_y_da_co(sk):
    n = luu_y(login(sk, "dp"), "Bố trí 2 bàn đón", step="b3", level=1)
    a = gop(sk, "Đón khách bị dồn")
    assert chot(sk, {"refs": [f"g{a}"], "same": n}).status_code == 200
    assert luu(sk) == [("Bố trí 2 bàn đón", "b3", None, 1)] and ds(sk)["ideas"][0]["note"] == n and ds(sk)["wait"] == []


def test_bo_va_dua_lai(sk):
    a, b = gop(sk, "Một"), gop(sk, "Hai")
    assert lenh(sk, "drop", refs=[f"g{a}"]).json()["ok"] and [w[1] for w in cho(sk)] == ["Hai"]
    d = ds(sk)
    assert [(x["ref"], x["text"]) for x in d["dropped"]] == [(f"g{a}", "Một")]
    assert [x["body"] for x in ds(sk, "binh")["ideas"]] == ["Hai"] and [x["state"] for x in ds(sk, "an")["ideas"]] == ["skip", "open"]   # người góp vẫn thấy ý mình
    assert lenh(sk, "drop", refs=[f"g{a}"]).status_code == 409 and lenh(sk, "drop", refs=[f"g{b}"], back=True).status_code == 409
    assert lenh(sk, "drop", refs=[f"g{a}"], back=True).json()["ok"] and [w[1] for w in cho(sk)] == ["Một", "Hai"]


def test_bo_luu_y_thi_gop_y_goc_quay_lai(sk):
    a = gop(sk, "Một")
    chot(sk, {"refs": [f"g{a}"], "text": "Một gọn", "step": "b3"})
    n = xem(sk)["solutions"][0]["id"]
    assert login(sk, "dp").post(f"/api/events/{sk.eid}/lesson", json={"id": n, "delete": True}).status_code == 200
    assert cho(sk) == [([f"g{a}"], "Một", "s:b3")]


def test_chot_kem_them_viec(sk):
    a = gop(sk, "Không ai trông xe")
    assert chot(sk, {"refs": [f"g{a}"], "text": "Cử người trông xe", "level": 1, "task": {"text": "Trông xe cho khách", "dept": "KHO", "step": "b3"}}).status_code == 200
    t = next(t for t in xem(sk)["tasks"] if t["text"] == "Trông xe cho khách")
    assert (t["phase"], t["dept"], t["status"]) == (2, "KHO", "todo") and luu(sk) == [("Cử người trông xe", "b3", t["id"], 1)]
    b = gop(sk, "x")
    assert chot(sk, {"refs": [f"g{b}"], "text": "y", "task": {"text": "z", "dept": "SAI", "step": "b3"}}).status_code == 400 and len(luu(sk)) == 1


def test_buoc_bi_xoa_thi_gop_y_van_con_de_chot(sk):
    S = xem(sk)["event"]["steps"]
    luu_buoc(login(sk, "dp"), [*S, {"name": "Chạy thử"}])
    sid = xem(sk)["event"]["steps"][-1]["sid"]
    a = gop(sk, "Loa rè", sid)
    assert luu_buoc(login(sk, "dp"), S).status_code == 200 and cho(sk) == [([f"g{a}"], "Loa rè", "")]


def test_xoa_su_kien_va_sao_luu(sk):
    gop(sk, "Một")
    assert {"event_ideas", "event_sugs"} <= set(backup.TABLES) and {"event_ideas", "event_sugs"} <= assistant.DENY_TABLES      # góp ý đã bỏ: trợ lý không đọc thẳng bảng
    assert login(sk, "admin", "admin-test").post("/api/events", json={"id": sk.eid, "delete": True}).status_code == 200 and not db.rows("SELECT * FROM event_ideas")


# ---------------------------------------------------------------- đề xuất đã duyệt ở Bài Học

def bh(c, who="qly", eid=None):
    return ds(c, who, eid or c.eid)


@pytest.fixture()
def dx(baihoc):  # noqa: F811
    """Một đề xuất đã duyệt ở Bài Học, bài gắn sự kiện, chưa đưa vào sự kiện. suask, qly sửa được sự kiện."""
    baihoc.fix = baihoc.ids[3]
    assert lam(baihoc, baihoc.fix, "ack", "qly", share=True, text="Nhắn mời trước 2 tuần").json()["ok"]
    return baihoc


def test_de_xuat_da_duyet_vao_cho_chot(dx):
    r = f"b{dx.fix}"
    w, = bh(dx)["wait"]
    assert (w["refs"], w["text"], w["at"]) == ([r], "Nhắn mời trước 2 tuần", "") and "sale1" not in json.dumps(bh(dx)).lower()
    assert "wait" not in bh(dx, "xetbai") and lenh(dx, "settle", "xetbai", items=[{"refs": [r], "text": "x"}]).status_code == 403   # xét được bài nhưng không điều phối sự kiện
    assert lenh(dx, "settle", "suask", items=[{"refs": [r], "text": "Nhắn mời trước 14 ngày", "step": "b2", "level": 1}]).status_code == 200
    assert bh(dx)["wait"] == [] and goi(dx, dx.fix, "event", "qly", text="Lần nữa").status_code == 409     # Bài Học biết ý này đã vào sự kiện
    assert [x["body"] for x in bh(dx)["ideas"]] == ["Nhắn mời trước 2 tuần"] and bh(dx, "xetbai")["ideas"] == []
    events.upgrade()                                                                                       # khởi động lại không sinh thêm lưu ý
    assert [s["body"] for s in xem(login(dx, "qly"), dx.eid)["solutions"]] == ["Nhắn mời trước 14 ngày"]


def test_y_an_hoac_diem_tot_khong_vao_cho_chot(dx):
    assert goi(dx, dx.fix, "share", "qly", on=False).json()["ok"] and bh(dx)["wait"] == []
    lam(dx, dx.ids[0], "ack", "qly", share=True, text="Điểm tốt")
    assert bh(dx)["wait"] == []


def test_hoan_tac_duyet_khong_lam_mat_luu_y_con_gop_y_khac(dx):
    a = gop(dx, "Mời muộn quá", "b2", "qly")
    items = [{"refs": [f"b{dx.fix}", f"g{a}"], "text": "Mời sớm", "step": "b2"}]
    assert lenh(dx, "settle", "qly", items=items).status_code == 200
    lam(dx, dx.fix, "reopen", "qly")
    d = xem(login(dx, "qly"), dx.eid)["solutions"]
    assert [s["body"] for s in d] == ["Mời sớm"] and [x["body"] for x in bh(dx)["ideas"]] == ["Mời muộn quá"]
    lam(dx, dx.fix, "ack", "qly", share=True, text="Nhắn mời sớm")
    assert [w["refs"] for w in bh(dx)["wait"]] == [[f"b{dx.fix}"]]
    assert lenh(dx, "settle", "qly", items=[{"refs": [f"b{dx.fix}"], "same": d[0]["id"]}]).status_code == 200
    events.upgrade()
    assert len(xem(login(dx, "qly"), dx.eid)["solutions"]) == 1                                            # ý gộp vào lưu ý khác không thành lưu ý thứ hai
    login(dx, "qly").post(f"/api/events/{dx.eid}/lesson", json={"id": d[0]["id"], "delete": True})
    assert sorted(w["refs"][0][0] for w in bh(dx)["wait"]) == ["b", "g"]


def test_bo_de_xuat_roi_duyet_lai_van_dua_vao_duoc(dx):
    r = f"b{dx.fix}"
    assert lenh(dx, "drop", "qly", refs=[r]).json()["ok"] and bh(dx)["wait"] == [] and [x["ref"] for x in bh(dx)["dropped"]] == [r]
    assert goi(dx, dx.fix, "event", "qly", text="Mời sớm").json()["ok"] and bh(dx)["dropped"] == [] and bh(dx)["wait"] == []


# ---------------------------------------------------------------- LB AI (bộ mô phỏng)

def ai(monkeypatch, nhom):
    """Bộ mô phỏng trả đúng các nhóm cho trước; ghi lại dữ liệu đã nhận."""
    nhan = []

    def sim(system, data):
        nhan.append(data)
        out = nhom(data) if callable(nhom) else nhom
        return {"groups": [{"refs": [], "text": "", "place": "", "alt": "", "same": "", "task": "", "dept": "", "level": "note", "reason": "", **g} for g in out]}
    monkeypatch.setattr(lessons_ai, "SIMULATOR", sim)
    return nhan


def test_ai_gop_trung_va_xep_buoc(sk, monkeypatch):
    a, b, c = gop(sk, "Khách đến dồn, một bàn đón không kịp"), gop(sk, "Đón khách chậm", "b2"), gop(sk, "Vui")
    t = next(t for t in xem(sk)["tasks"] if t["phase"] == 2)["id"]
    nhan = ai(monkeypatch, [{"refs": [f"g{a}", f"g{b}"], "text": "Bố trí thêm bàn đón khách", "place": f"t:{t}", "alt": "s:b2", "level": "must", "reason": "Nói về khâu đón khách"}])
    assert lenh(sk, "sort", "an").status_code == 403
    assert lenh(sk, "sort").json() == {"ok": True, "n": 1, "left": 0}
    d = ds(sk)
    x, y = d["wait"]
    assert (x["refs"], x["text"], x["at"], x["alt"], x["level"], x["why"], x["sorted"], x["sure"]) == (
        [f"g{a}", f"g{b}"], "Bố trí thêm bàn đón khách", f"t:{t}", "s:b2", 1, "Nói về khâu đón khách", True, True)
    assert (y["refs"], y["text"], y["at"], y["sure"]) == ([f"g{c}"], "Vui", "s:b3", False)       # AI bỏ sót thì vẫn chờ chốt, ghi chưa chắc
    assert [f["text"] for f in x["from"]] == ["Khách đến dồn, một bàn đón không kịp", "Đón khách chậm"]
    assert luu(sk) == []                                                                        # chỉ đề xuất, chưa ghi lưu ý nào
    assert {v["ma"] for s in nhan[0]["buoc"] for v in s["viec"]} == {f"t:{t['id']}" for t in xem(sk)["tasks"]} and len(nhan[0]["buoc"]) == 6


def test_ai_moi_gop_y_chi_gui_mot_lan_tru_khi_xep_lai(sk, monkeypatch):
    a = gop(sk, "Một")
    nhan = ai(monkeypatch, lambda d: [{"refs": [g["ma"]], "text": g["chu"] + " gọn", "place": g["buoc"]} for g in d["gop_y"]])
    lenh(sk, "sort")
    b = gop(sk, "Hai")
    lenh(sk, "sort")
    assert [[g["ma"] for g in d["gop_y"]] for d in nhan] == [[f"g{a}"], [f"g{b}"]] and [w[1] for w in cho(sk)] == ["Một gọn", "Hai gọn"]
    assert lenh(sk, "sort").status_code == 409 and len(nhan) == 2
    assert lenh(sk, "sort", all=True).status_code == 200 and len(nhan[2]["gop_y"]) == 2 and len(cho(sk)) == 2
    chot(sk, {"refs": [f"g{a}"], "text": "Một", "step": "b3"})
    assert [w[1] for w in cho(sk)] == ["Hai gọn"]


def test_nhieu_hon_mot_luot(sk, monkeypatch):
    monkeypatch.setattr("app.event_ideas.MAX", 2)
    a = [gop(sk, x) for x in ("Một", "Hai", "Ba")]
    nhan = ai(monkeypatch, lambda d: [{"refs": [g["ma"]], "text": g["chu"], "place": g["buoc"]} for g in d["gop_y"]])
    assert lenh(sk, "sort", all=True).json() == {"ok": True, "n": 2, "left": 1} and lenh(sk, "sort", all=True).json()["left"] == 0     # xếp lại: mục chưa xếp đi trước
    assert nhan[1]["gop_y"][0]["ma"] == f"g{a[2]}"
    r = chot(sk, *({"refs": [f"g{i}"], "text": "x"} for i in a))
    assert r.status_code == 400 and "tối đa 2" in r.json()["detail"]


def test_ai_tra_ma_sai_thi_khong_dung(sk, monkeypatch):
    a, b, c, d = (gop(sk, x) for x in ("Một", "Hai", "Ba", "Bốn"))
    ai(monkeypatch, [{"refs": [f"g{a}", "g999", "x"], "text": "A", "place": "s:khongco", "alt": "t:1x", "same": "l:999"},
                     {"refs": [f"g{a}", f"g{b}"], "text": "B", "place": "s:b3", "level": "must"},
                     {"refs": ["g999"], "text": "C", "place": "s:b3"}, {"refs": [f"g{c}"], "text": " ", "place": "s:b3"},
                     {"refs": [f"g{d}"], "text": "Đặt 15 bàn", "place": "chung", "dept": "SAI", "task": "Đặt bàn"}])
    assert lenh(sk, "sort").json() == {"ok": True, "n": 3, "left": 0}
    x, y, z, w = sorted(ds(sk)["wait"], key=lambda w: w["refs"])
    assert (x["refs"], x["at"], x["alt"], x["same"], x["sure"]) == ([f"g{a}"], "s:b3", "", None, False)   # chỗ đặt không có thật: chưa chắc, tạm để ở bước được góp ý
    assert (y["refs"], y["sure"]) == ([f"g{b}"], True) and z["sure"] is False                 # một góp ý chỉ thuộc một nhóm
    assert w["at"] == "" and w["task"] is None and w["sure"] is False and "con số" in w["warn"]  # con số không ai nêu


def test_ma_la_hoac_nhom_doi_sau_khi_xep_thi_chua_chac(sk, monkeypatch):
    n = luu_y(login(sk, "dp"), "Bố trí 2 bàn đón", step="b3")
    a, b, c, d, e = (gop(sk, x) for x in ("Một", "Hai", "Ba", "Bốn", "Năm"))
    nhan = ai(monkeypatch, [{"refs": [f"g{a}", "g999"], "text": "A", "place": "s:b3"}, {"refs": [f"g{b}"], "text": "B", "place": "s:b3", "same": "l:999"},
                            {"refs": [f"g{c}", f"g{d}"], "text": "C và D", "place": "s:b3"}, {"refs": [f"g{e}"], "text": "E", "place": "", "same": f"l:{n}"}])
    lenh(sk, "sort")
    assert [w["sure"] for w in ds(sk)["wait"]] == [False, False, True, True]
    login(sk, "an").post(f"/api/events/{sk.eid}/ideas", json={"id": d, "delete": True})
    login(sk, "dp").post(f"/api/events/{sk.eid}/lesson", json={"id": n, "delete": True})
    x, y = ds(sk)["wait"][2:]
    assert x["sure"] is False and "xử lý riêng" in x["warn"] and y["sure"] is False              # nhóm bớt góp ý, lưu ý định gộp vào không còn
    assert lenh(sk, "sort").status_code == 409 and len(nhan) == 1


def test_ai_de_xuat_gop_vao_luu_y_va_them_viec(sk, monkeypatch):
    n = luu_y(login(sk, "dp"), "Bố trí 2 bàn đón", step="b3")
    a, b = gop(sk, "Đón khách bị dồn"), gop(sk, "Không ai trông xe")
    nhan = ai(monkeypatch, [{"refs": [f"g{a}"], "text": "Thêm bàn đón", "place": "s:b3", "same": f"l:{n}"},
                            {"refs": [f"g{b}"], "text": "Cử người trông xe", "place": "s:b3", "task": "Trông xe cho khách", "dept": "KHO"}])
    lenh(sk, "sort")
    x, y = ds(sk)["wait"]
    assert x["same"] == n and x["sure"] and y["task"] == {"text": "Trông xe cho khách", "dept": "KHO", "step": "b3"} and [v["chu"] for v in nhan[0]["luu_y"]] == ["Bố trí 2 bàn đón"]
    login(sk, "dp").post(f"/api/events/{sk.eid}/lesson", json={"id": n, "delete": True})
    assert ds(sk)["wait"][0]["same"] is None                                                    # lưu ý bị bỏ sau khi AI xếp


def test_ai_khong_nhan_ten_va_so_dien_thoai(sk, monkeypatch):
    gop(sk, "Nguyễn An quên gọi 0901234567 ở hội KHÁCH")
    nhan = ai(monkeypatch, lambda d: [{"refs": [d["gop_y"][0]["ma"]], "text": "Gọi lại cho [NGƯỜI_1]", "place": "s:b3"}])
    lenh(sk, "sort")
    s = json.dumps(nhan, ensure_ascii=False)
    assert "Nguyễn An" not in s and "0901234567" not in s and "hội khách" not in s.lower() and "sự kiện này" in s and "[NGƯỜI_1]" in s
    assert ds(sk)["wait"][0]["text"] == "Gọi lại cho [người liên quan]"


def test_ai_tat_hoac_loi_thi_van_chot_tay(sk, monkeypatch):
    a = gop(sk, "Một")
    monkeypatch.setattr(lessons_ai, "SIMULATOR", None)
    assert ds(sk)["ai"] == "off" and lenh(sk, "sort").status_code == 409
    monkeypatch.setattr(lessons_ai, "SIMULATOR", lambda s, d: {"groups": "hỏng"})
    assert lenh(sk, "sort").status_code == 502 and cho(sk) == [([f"g{a}"], "Một", "s:b3")]
    monkeypatch.setattr(lessons_ai, "SIMULATOR", lambda s, d: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        lenh(sk, "sort")
    ai(monkeypatch, [])
    assert lenh(sk, "sort").json() == {"ok": True, "n": 0, "left": 0}                            # lượt lỗi không khoá lượt sau
    assert chot(sk, {"refs": [f"g{a}"], "text": "Một", "step": "b3"}).status_code == 200


# ---------------------------------------------------------------- lọc lưu ý ở Tổng kết

def mang(c):
    return {x["body"]: (x["id"], x["event"]) for x in login(c, "dp").get("/api/events/carry").json()}


def loc(c, eid, giu, who="dp"):
    n = {s["body"]: s["id"] for s in xem(login(c, "dp"), eid)["solutions"]}
    return login(c, who).post(f"/api/events/{eid}/keep", json={"keep": {str(n[k]): v for k, v in giu.items()}})


def test_loc_o_tong_ket(sk):
    c = login(sk, "dp")
    for x in ("Giữ", "Bỏ"):
        luu_y(c, x, step="b3")
    assert set(mang(sk)) == {"Giữ", "Bỏ"}                                                       # chưa lọc thì gợi ý hết như trước
    assert loc(sk, sk.eid, {"Bỏ": False}, "an").status_code == 403
    assert login(sk, "dp").post(f"/api/events/{sk.eid}/keep", json={"keep": {"999": True}}).status_code == 409
    assert loc(sk, sk.eid, {"Giữ": True, "Bỏ": False}).status_code == 200
    assert set(mang(sk)) == {"Giữ"} and [(s["body"], s["keep"]) for s in xem(sk)["solutions"]] == [("Giữ", True), ("Bỏ", False)]   # vẫn còn ở sự kiện này
    luu_y(login(sk, "dp"), "Thêm sau", step="b3")
    assert loc(sk, sk.eid, {}).status_code == 200                                               # chỉ gửi ô vừa đổi: không đè lựa chọn của người khác
    assert [s["keep"] for s in xem(sk)["solutions"]] == [True, False, True]
    loc(sk, sk.eid, {"Bỏ": True})
    assert set(mang(sk)) == {"Giữ", "Bỏ", "Thêm sau"}


def test_loc_o_su_kien_sau(sk):
    for x in ("Một", "Hai"):
        luu_y(login(sk, "dp"), x, step="b3")
    sau = tao(sk, name="Hội sau", date="2027-06-01", carry=[i for i, _ in mang(sk).values()])
    n = {s["body"]: s["id"] for s in xem(sk, sau)["solutions"]}
    login(sk, "dp").post(f"/api/events/{sau}/lesson", json={"id": n["Một"], "text": "Một, đã sửa", "step": "b2", "level": 1})
    assert set(mang(sk)) == {"Một", "Hai"}                                                      # chưa lọc thì câu gốc vẫn là câu được mang
    loc(sk, sau, {"Một, đã sửa": True, "Hai": False})
    m = mang(sk)
    assert set(m) == {"Một, đã sửa"} and m["Một, đã sửa"][1] == "Hội khách"
    ba = tao(sk, name="Hội ba", date="2027-09-01", carry=[m["Một, đã sửa"][0]])
    assert luu(sk, ba) == [("Một, đã sửa", "b2", None, 1)] and set(mang(sk)) == {"Một, đã sửa"}
    loc(sk, ba, {"Một, đã sửa": False})
    assert mang(sk) == {}                                                                       # lần lọc của sự kiện gần nhất được dùng


def test_luu_y_da_giu_van_con_khi_su_kien_goc_bi_xoa(sk):
    luu_y(login(sk, "dp"), "Một", step="b3")
    sau = tao(sk, name="Hội sau", date="2027-06-01", carry=[i for i, _ in mang(sk).values()])
    loc(sk, sau, {"Một": True})
    login(sk, "admin", "admin-test").post("/api/events", json={"id": sk.eid, "delete": True})
    ba = tao(sk, name="Hội ba", date="2027-09-01", carry=[i for i, _ in mang(sk).values()])
    assert luu(sk, ba) == [("Một", "b3", None, 0)]


# ---------------------------------------------------------------- giao diện (Node)

GY = UI + EV + """
evErr=(id,m)=>{toasts.push(id+':'+m);return false};evReload=async()=>{};
const I=(id,o)=>({id,step:'b2',body:'Ý '+id,by:'Người <b>A</b>',at:'2026-12-20 09:30:00',state:'open',note:null,mine:false,...o});
const W=(refs,o)=>({refs,text:'Gọn '+refs[0],at:'s:b2',alt:'',same:null,task:null,level:0,why:'',warn:'',sure:false,sorted:false,from:refs.map(r=>({ref:r,text:'Gốc '+r,who:'An'})),...o});
"""


@NODE
def test_ui_gop_y_o_buoc(tmp_path):
    r = _node(GY + """
state.evI={ideas:[I(1),I(2,{mine:true}),I(3,{state:'used',note:7}),I(4),I(5,{step:'b1'})]};let h=evIdeaHTML('b2');
R.dem=h.includes('Góp ý (4)');R.moi=h.indexOf('Ý 4')<h.indexOf('Ý 3')&&!h.includes('Ý 1<')&&h.includes('Xem thêm 1');R.xoa=h.split('evIdeaDel(').length-1;R.tt=h.includes('Đã thành lưu ý')&&h.includes('Chờ chốt');R.html=h.includes('<b>A');
R.mat=evIdeaHTML('b9')==='';state.evI.ideas.push(I(6,{step:'daxoa'}),I(7,{step:null}));R.mat=evIdeaHTML('b9').includes('Ý 6')&&!evIdeaHTML('b9').includes('Ý 7');state.evI.ideas.length=5;R.nut=h.includes('evPend()');state.evI.dropped=[{ref:'g9',text:'x'}];R.bo=evIdeaHTML('b2').includes('Đã bỏ (1)');state.evDf={'undefinedb2':'Đang <u>gõ'};state.evId=undefined;R.nhap=evIdeaHTML('b2').includes('Đang &lt;u&gt;gõ</textarea>');state.evI.wait=[W(['g1'])];R.nut2=evIdeaHTML('b2').includes('Chờ chốt (1)');h=evSrcHTML(7);R.goc=h.includes('Góp ý gốc (1)')&&h.includes('Ý 3')&&!h.includes('<b>A')&&evSrcHTML(8)==='';console.log(JSON.stringify(R));""", tmp_path)
    assert r == {"dem": True, "moi": True, "xoa": 1, "tt": True, "html": False, "mat": True, "nut": False, "bo": True, "nhap": True, "nut2": True, "goc": True}


@NODE
def test_ui_cho_chot(tmp_path):
    r = _node(GY + """
state.ev.tasks=[{id:9,phase:1,text:'Đón <i>khách</i>'}];state.ev.solutions=[{id:7,body:'Đã có',level:0}];
state.evI={ai:'live',ideas:[],dropped:[{ref:'g8',text:'Bỏ <u>'}],wait:[W(['g1','g2'],{sorted:true,sure:true,at:'t:9',level:1,why:'Vì <s>',alt:'s:b9'}),W(['g3'],{sorted:true,sure:true,same:7}),W(['g4'],{sorted:true,sure:true,task:{text:'Trông xe',dept:'KHO',step:'b2'}}),W(['b5'],{sorted:true,text:'Chưa rõ'}),W(['g6'])]};
const mb={style:{},setAttribute(){},querySelector:()=>null};let ve=0;evReload=async()=>{ve++};D['#modalBody']=mb;D['#modal']={classList:{add(){}}};evPend();let h=mb.innerHTML;
R.on=[...h.matchAll(/id="pc(\\d)" (checked)?/g)].map(m=>!!m[2]);R.at=[...h.matchAll(/<option value="([^"]*)" selected>/g)].map(m=>m[1]);R.chac=h.split('>Chưa chắc<').length-1;R.html=/<[isu]>/.test(h);R.ai=h.includes('Nhờ LB AI xếp')&&h.includes('Đã bỏ (1)');R.alt=h.includes('Đổi sang: Bước Hậu kiểm');
state.evI.ai='off';evPdDraw();R.tat=mb.innerHTML.includes('LB AI');
const set=(i,on,at,text,l)=>{D['#pc'+i]={checked:on};D['#pa'+i]={value:at};D['#pt'+i]={value:text};D['#pl'+i]={value:String(l)}};
set(0,true,'t:9','A',1);set(1,true,'l:7','B',0);set(2,true,'new','C',0);set(3,true,'','D',0);set(4,false,'s:b2','E',0);D['#evPg']={};D['#evPx']={};evPdN();R.nut=D['#evPg'].textContent;sent=[];FR={ok:true};
const M=D['#modal'].classList;M.contains=()=>true;D['#evPb']={isConnected:true};await evPdGo();R.gui=sent[0];set(0,true,'t:9',' ',1);sent=[];await evPdGo();R.trong=[sent.length,toasts.at(-1)];D['#modal'].classList.contains=()=>false;ve=0;const cu=mb.innerHTML='dang lam viec khac';FR={ok:true,n:1,left:0};await evPdSort(false);R.dong=ve===0&&mb.innerHTML===cu;D['#modal'].classList.contains=()=>true;sent={push(){throw new Error('409')}};try{await evPdDo('drop',{})}catch(e){R.loi=ve===1&&mb.innerHTML.includes('Chờ chốt')}console.log(JSON.stringify(R));""", tmp_path)
    assert r["on"] == [True, True, True, False, False] and r["at"] == ["t:9", "1", "l:7", "new", "s:b2", "s:b2"] and r["chac"] == 1 and not r["html"] and r["ai"] and r["alt"] and not r["tat"]
    assert r["nut"] == "Chốt 4 mục" and r["gui"] == ["/events/3/ideas/settle", {"items": [
        {"refs": ["g1", "g2"], "text": "A", "level": 1, "task_id": 9}, {"refs": ["g3"], "same": 7},
        {"refs": ["g4"], "text": "C", "level": 0, "task": {"text": "Trông xe", "dept": "KHO", "step": "b2"}}, {"refs": ["b5"], "text": "D", "level": 0}]}]
    assert r["trong"] == [0, "pt0:Nhập lưu ý"] and r["dong"] and r["loi"]                                     # AI trả lời khi hộp đã đóng: không vẽ đè


@NODE
def test_ui_loc_tong_ket(tmp_path):
    r = _node(GY + """
state.ev.solutions=[{id:1,body:'A <b>',keep:null},{id:2,body:'B',keep:false},{id:3,body:'Khung',base:true,keep:null}];let h=evKeepHTML();
R.o=[h.split('type="checkbox"').length-1,h.split('checked onchange').length-1];R.khung=h.includes('Khung')||h.includes('A <b>');R.luu=h.includes('>Lưu<');state.evKp={2:true};FR={ok:true};sent=[];await evKeepGo();R.gui=sent[0];
state.ev.solutions=[{id:1,body:'A',keep:true}];R.xong=evKeepHTML().includes('Đã lưu');state.ev.can_edit=false;R.xem=evKeepHTML();console.log(JSON.stringify(R));""", tmp_path)
    assert r == {"o": [2, 1], "khung": False, "luu": True, "gui": ["/events/3/keep", {"keep": {"2": True}}], "xong": True, "xem": ""}
