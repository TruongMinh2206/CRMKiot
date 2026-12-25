"""Đào tạo: khoá học → tài liệu (video / tệp tải lên máy chủ, link ngoài). Mọi nhóm quyền xem và tải về; chỉ quyền training_manage
(mặc định BGĐ, quản trị) tạo khoá, đăng / sửa / xoá. Tải lên từng khúc (PUT thân thô), Range 206 để tua video, tên tải về tiếng Việt,
loại không an toàn luôn tải về, bước nâng cấp trang cho các nhóm quyền đúng một lần. Tên giả, tệp vài byte."""
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import unquote

import pytest

from app import ai, ai_view, backup, config, db, live, main_auth, training
from app.main_auth import COOKIE, resolve
from conftest import add_user, login

T = "/api/training"
OCT = {"Content-Type": "application/octet-stream"}
VIDEO = bytes(range(256)) * 4             # 1 KB "video"


@pytest.fixture(autouse=True)
def o_dia(monkeypatch):
    """Ổ đĩa giả còn trống 50 GB: kết quả không phụ thuộc máy chạy kiểm tra (đổi bằng o_dia.free = …)."""
    class Disk:
        free = 50 * 1024 ** 3
    d = Disk()
    monkeypatch.setattr(training, "_free", lambda: d.free)
    return d


def thu_muc():
    return Path(config.DB_PATH).parent / "training"


def khoa(c, name="Khoá Bán hàng", **kw):
    r = c.post(f"{T}/courses", json={"name": name, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def bat_dau(c, cid, name, size, **kw):
    r = c.put(f"{T}/upload", json={"course_id": cid, "name": name, "size": size, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def khuc(c, uid, off, data):
    return c.put(f"{T}/upload/{uid}", params={"offset": off}, content=data, headers=OCT)


def tai_len(c, cid, name, data, **kw):
    """Tải trọn một tệp qua 3 bước (bắt đầu → các khúc → hoàn tất); trả id tài liệu."""
    s = bat_dau(c, cid, name, len(data), **kw)
    off = 0
    while off < len(data):
        r = khuc(c, s["uid"], off, data[off:off + s["chunk"]])
        assert r.status_code == 200, r.text
        off = r.json()["received"]
    r = c.post(f"{T}/upload/{s['uid']}/finish", json={})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def xem(c):
    r = c.get(T)
    assert r.status_code == 200, r.text
    return r.json()


def tai_lieu(c, iid):
    return next(i for k in xem(c)["courses"] for i in k["items"] if i["id"] == iid)


def tep(iid):
    return thu_muc() / db.one("SELECT file_id FROM training_items WHERE id=?", (iid,))["file_id"]


def ten_tai_ve(r):
    return unquote(re.search(r"filename\*=UTF-8''(\S+)", r.headers["content-disposition"]).group(1))


# ---------------------------------------------------------------------------
# Quyền
def test_moi_nhom_quyen_co_trang_dao_tao_bgd_duoc_dang(client):
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert all("training" in r["pages"] for r in R.values()), {c: r["pages"] for c, r in R.items() if "training" not in r["pages"]}
    assert "training_manage" in R["bgd"]["perms"] and "training_manage" in R["admin"]["perms"]
    assert not any("training_manage" in r["perms"] for c, r in R.items() if c not in ("admin", "bgd"))
    assert main_auth.pages_for(T) == main_auth.pages_for(T + "/file/1") == {"training"}
    assert "training_manage" in main_auth.PERMS and "training_page_v1" in backup.SETTING_KEYS
    assert {"training_courses", "training_items"} <= set(backup.TABLES)


def test_sale_xem_va_tai_ve_nhung_khong_dang_duoc(admin, client):
    cid = khoa(admin)
    iid = tai_len(admin, cid, "Bài 1.mp4", VIDEO)
    lid = admin.post(f"{T}/items", json={"course_id": cid, "url": "https://www.youtube.com/watch?v=abc"}).json()["id"]
    uid = bat_dau(admin, cid, "Bài 2.mp4", 10)["uid"]                       # lượt tải dở của quản trị
    add_user("sale.t", role="sale", dept="SALE", sale_name="Sale T")
    c = login(client, "sale.t")
    d = xem(c)
    assert d["can_manage"] is False and "disk" not in d
    assert [i["id"] for i in d["courses"][0]["items"]] == [iid, lid]
    r = c.get(f"{T}/file/{iid}")
    assert r.status_code == 200 and r.content == VIDEO
    assert c.get(f"{T}/file/{iid}", params={"dl": 1}).status_code == 200
    for r in (c.post(f"{T}/courses", json={"name": "Khoá lạ"}), c.post(f"{T}/courses", json={"id": cid, "delete": True, "confirm": True}),
              c.post(f"{T}/courses", json={"id": cid, "move": 1}), c.post(f"{T}/items", json={"course_id": cid, "url": "https://x.vn"}),
              c.post(f"{T}/items", json={"id": iid, "title": "Đổi"}), c.post(f"{T}/items", json={"id": iid, "delete": True}),
              c.put(f"{T}/upload", json={"course_id": cid, "name": "x.mp4", "size": 10}), khuc(c, uid, 0, b"0123456789"),
              c.post(f"{T}/upload/{uid}/finish", json={}), c.delete(f"{T}/upload/{uid}")):
        assert r.status_code == 403, r.text
    assert tep(iid).read_bytes() == VIDEO and db.one("SELECT COUNT(*) n FROM training_items")["n"] == 2
    assert (thu_muc() / (uid + ".part")).exists()                           # lượt tải dở của người khác không bị đụng tới


def test_bgd_va_nhom_tu_tao_co_quyen(client):
    add_user("bgd.t", role="bgd", dept="BGD")
    c = login(client, "bgd.t")
    assert xem(c)["can_manage"] is True
    cid = khoa(c, "Khoá của BGĐ")
    iid = tai_len(c, cid, "Quy trình.pdf", b"%PDF-1.4 tai lieu")
    assert tai_lieu(c, iid)["created_name"] == "bgd.t"
    with db.cursor() as con:                                                 # nhóm tự tạo: có trang + quyền đăng / không có trang Đào tạo
        con.execute("""INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES
                       ('dao_tao','Phụ trách đào tạo','["training"]','all','["training_manage"]',0,99),('khong','Không có trang','["events"]','all','[]',0,99)""")
    add_user("dt.t", role="dao_tao", dept="HCNS")
    add_user("kh.t", role="khong", dept="MKT")
    assert login(client, "dt.t").post(f"{T}/items", json={"id": iid, "title": "Quy trình mới"}).status_code == 200
    c = login(client, "kh.t")
    assert c.get(T).status_code == 403 and c.get(f"{T}/file/{iid}").status_code == 403
    assert "training" not in c.get("/api/me").json()["pages"]


def test_nang_cap_mot_lan_cho_nhom_cu(client):
    with db.cursor() as con:                                                 # DB trước bản này: chưa nhóm nào có trang / quyền Đào tạo
        con.execute("DELETE FROM meta WHERE key='training_page_v1'")
        for r in con.execute("SELECT code, pages, perms FROM roles").fetchall():
            con.execute("UPDATE roles SET pages=?, perms=? WHERE code=?", (json.dumps([p for p in json.loads(r["pages"]) if p != "training"]),
                                                                           json.dumps([p for p in json.loads(r["perms"]) if p != "training_manage"]), r["code"]))
        con.execute("""INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES('tu_tao','Nhóm tự tạo','["events"]','all','["export"]',0,99)""")
    main_auth.seed_roles()
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert all("training" in r["pages"] for r in R.values())
    assert "training_manage" in R["bgd"]["perms"] and "training_manage" not in R["sale"]["perms"] and R["tu_tao"]["perms"] == ["export"]
    assert R["tu_tao"]["pages"] == ["events", "training"]
    with db.cursor() as con:                                                 # quản trị bỏ trang của sale, bỏ quyền của BGĐ
        con.execute("UPDATE roles SET pages=? WHERE code='sale'", (json.dumps([p for p in R["sale"]["pages"] if p != "training"]),))
        con.execute("UPDATE roles SET perms=? WHERE code='bgd'", (json.dumps([p for p in R["bgd"]["perms"] if p != "training_manage"]),))
    main_auth.seed_roles()                                                   # khởi động lại: không tự thêm lại
    R = {r["code"]: r for r in main_auth.roles_list()}
    assert "training" not in R["sale"]["pages"] and "training_manage" not in R["bgd"]["perms"]


# ---------------------------------------------------------------------------
# Tải lên từng khúc
def test_tai_len_tung_khuc(admin, monkeypatch):
    monkeypatch.setattr(training, "CHUNK", 4)
    cid = khoa(admin)
    data = b"0123456789"
    s = bat_dau(admin, cid, "Video giới thiệu.mp4", len(data), note="Xem trước buổi học")
    uid, part = s["uid"], thu_muc() / (s["uid"] + ".part")
    assert s["chunk"] == 4 and s["received"] == 0 and part.read_bytes() == b""
    seq = live._seq[0]
    assert khuc(admin, uid, 0, data[:4]).json() == {"received": 4}
    r = khuc(admin, uid, 0, data[:4])                                        # gửi lại khúc cũ (mất câu trả lời): không ghi trùng
    assert r.status_code == 409 and r.json()["received"] == 4
    r = khuc(admin, uid, 2, data[2:6])
    assert r.status_code == 409 and r.json()["received"] == 4
    assert khuc(admin, uid, 4, data[4:9]).status_code == 400                # lớn hơn một khúc
    assert part.read_bytes() == data[:4]                                     # khúc hỏng không để lại byte thừa
    r = admin.post(f"{T}/upload/{uid}/finish", json={})
    assert r.status_code == 400 and "Chưa nhận đủ" in r.json()["detail"]
    assert khuc(admin, uid, 4, data[4:8]).json() == {"received": 8}
    assert khuc(admin, uid, 8, data[8:]).json() == {"received": 10}
    assert khuc(admin, uid, 10, b"x").status_code == 400                    # đã đủ
    assert live._seq[0] == seq                                               # PUT không sinh sự kiện "có cập nhật"
    r = admin.post(f"{T}/upload/{uid}/finish", json={})
    assert r.status_code == 200, r.text
    iid = r.json()["id"]
    assert live._events[-1]["area"] == "training" and live._seq[0] == seq + 1
    it = tai_lieu(admin, iid)
    assert (it["kind"], it["title"], it["note"], it["name"], it["mime"], it["bytes"], it["inline"]) == (
        "video", "Video giới thiệu", "Xem trước buổi học", "Video giới thiệu.mp4", "video/mp4", 10, True)
    assert it["created"] == "2026-12-11T09:00" and it["created_name"] == "Quản trị"
    assert tep(iid).read_bytes() == data and tep(iid).name == uid
    assert not list(thu_muc().glob("*.part")) and not list(thu_muc().glob("*.json"))
    assert khuc(admin, uid, 10, b"x").status_code == 404                    # lượt đã xong
    k = xem(admin)["courses"][0]
    assert (k["n_items"], k["n_video"], k["bytes"]) == (1, 1, 10)


def test_mot_luot_chi_nguoi_tao_gui_tiep_duoc(admin, client):
    cid = khoa(admin)
    uid = bat_dau(admin, cid, "a.mp4", 4)["uid"]
    add_user("bgd.t", role="bgd", dept="BGD")
    c = login(client, "bgd.t")
    assert khuc(c, uid, 0, b"abcd").status_code == 404
    assert c.post(f"{T}/upload/{uid}/finish", json={}).status_code == 404
    assert c.delete(f"{T}/upload/{uid}").json() == {"ok": True} and (thu_muc() / (uid + ".part")).exists()
    assert khuc(c, "../../crm.db", 0, b"x").status_code == 404


def test_chan_loai_tep_qua_co_va_het_cho(admin, o_dia):
    cid = khoa(admin)
    for name in ("cai-dat.exe", "trang.html", "trang.htm", "logo.svg", "ma.js", "khong-duoi", "anh.php"):
        r = admin.put(f"{T}/upload", json={"course_id": cid, "name": name, "size": 10})
        assert r.status_code == 400 and "Không nhận tệp" in r.json()["detail"], name
    r = admin.put(f"{T}/upload", json={"course_id": cid, "name": "to.mp4", "size": training.MAX_BYTES + 1})
    assert r.status_code == 400 and "2 GB" in r.json()["detail"]
    assert admin.put(f"{T}/upload", json={"course_id": cid, "name": "rong.mp4", "size": 0}).status_code == 400
    assert admin.put(f"{T}/upload", json={"course_id": 999, "name": "a.mp4", "size": 5}).status_code == 400
    assert admin.put(f"{T}/upload", json={"course_id": cid, "name": "a.mp4", "size": training.MAX_BYTES}).status_code == 200   # đúng 2 GB: nhận
    o_dia.free = 5 * 1024 ** 3                                               # ổ còn 5 GB, đã có lượt 2 GB đang dở
    r = admin.put(f"{T}/upload", json={"course_id": cid, "name": "b.mp4", "size": 1024 ** 3 + 1})
    assert r.status_code == 400 and "còn trống" in r.json()["detail"]        # 5 − 2 (lượt dở) < 1 + 2 (chừa)
    uid = bat_dau(admin, cid, "c.mp4", 1024 ** 3)["uid"]
    o_dia.free = 1024 ** 3                                                   # ổ đầy giữa chừng: dừng nhận khúc
    r = khuc(admin, uid, 0, b"abcd")
    assert r.status_code == 400 and "sắp đầy" in r.json()["detail"]
    assert (thu_muc() / (uid + ".part")).read_bytes() == b""


def test_ten_tep_duoc_lam_sach(admin):
    cid = khoa(admin)
    iid = tai_len(admin, cid, 'C:\\Users\\x\\..\\Tài "liệu"\r\nmới.pdf', b"%PDF-1")
    it = tai_lieu(admin, iid)
    assert it["name"] == "Tài liệumới.pdf" and it["title"] == "Tài liệumới"
    assert tep(iid).parent == thu_muc() and re.fullmatch(r"[A-Za-z0-9_-]{32}", tep(iid).name)
    r = admin.get(f"{T}/file/{iid}", params={"dl": 1})
    assert "\n" not in r.headers["content-disposition"] and ten_tai_ve(r) == "Tài liệumới.pdf"
    iid = tai_len(admin, cid, "x" * 300 + ".docx", b"PK")
    assert tai_lieu(admin, iid)["name"] == "x" * 145 + ".docx"


def test_huy_va_don_luot_bo_do(admin):
    cid = khoa(admin)
    uid = bat_dau(admin, cid, "a.mp4", 8)["uid"]
    assert khuc(admin, uid, 0, b"abcd").status_code == 200
    assert admin.delete(f"{T}/upload/{uid}").json() == {"ok": True}
    assert not (thu_muc() / (uid + ".part")).exists() and not (thu_muc() / (uid + ".json")).exists()
    assert khuc(admin, uid, 4, b"efgh").status_code == 404
    old = bat_dau(admin, cid, "cu.mp4", 8)["uid"]
    khuc(admin, old, 0, b"abcd")
    t = time.time() - training.STALE - 60
    for ext in (".part", ".json"):
        os.utime(thu_muc() / (old + ext), (t, t))
    moi = bat_dau(admin, cid, "moi.mp4", 8)["uid"]                         # bắt đầu lượt mới thì dọn lượt bỏ dở quá 24 giờ
    assert not (thu_muc() / (old + ".part")).exists() and (thu_muc() / (moi + ".part")).exists()
    assert khuc(admin, old, 4, b"efgh").status_code == 404


# ---------------------------------------------------------------------------
# Xem / tải về
def test_range_inline_va_ten_tai_ve(admin):
    cid = khoa(admin)
    iid = tai_len(admin, cid, "Bài giảng Đào tạo số 1.mp4", VIDEO)
    u = f"{T}/file/{iid}"
    r = admin.get(u)
    assert r.status_code == 200 and r.content == VIDEO and r.headers["accept-ranges"] == "bytes"
    assert r.headers["content-type"] == "video/mp4" and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"].startswith("inline;") and ten_tai_ve(r) == "Bài giảng Đào tạo số 1.mp4"
    assert 'filename="Bai giang Dao tao so 1.mp4"' in r.headers["content-disposition"]
    r = admin.get(u, headers={"Range": "bytes=0-"})
    assert r.status_code == 206 and r.headers["content-range"] == "bytes 0-1023/1024" and r.content == VIDEO
    r = admin.get(u, headers={"Range": "bytes=2-5"})
    assert r.status_code == 206 and r.headers["content-range"] == "bytes 2-5/1024" and r.content == VIDEO[2:6]
    assert r.headers["content-length"] == "4"
    r = admin.get(u, headers={"Range": "bytes=1000-"})
    assert r.status_code == 206 and r.content == VIDEO[1000:]
    assert admin.get(u, headers={"Range": "bytes=5000-"}).status_code == 416
    r = admin.head(u)
    assert r.status_code == 200 and r.headers["content-length"] == "1024" and r.content == b""
    r = admin.get(u, params={"dl": 1})
    assert r.headers["content-disposition"].startswith("attachment;") and ten_tai_ve(r) == "Bài giảng Đào tạo số 1.mp4"
    for name, mime, inline in (("Hướng dẫn.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", False),
                               ("ghi chú.txt", "text/plain", False), ("tài liệu.zip", "application/zip", False),
                               ("Quy trình.pdf", "application/pdf", True), ("Ảnh.PNG", "image/png", True), ("Bài nói.mp3", "audio/mpeg", True)):
        i = tai_len(admin, cid, name, b"noi dung")
        r = admin.get(f"{T}/file/{i}")
        assert r.headers["content-disposition"].split(";")[0] == ("inline" if inline else "attachment"), name
        assert r.headers["content-type"].split(";")[0] == mime and tai_lieu(admin, i)["inline"] is inline
        assert tai_lieu(admin, i)["kind"] == "file"
    assert admin.get(f"{T}/file/9999").status_code == 404
    tep(iid).unlink()
    r = admin.get(u)
    assert r.status_code == 404 and "không còn" in r.json()["detail"]


def test_ngung_doc_tep_khi_nguoi_xem_ngat(tmp_path):
    """Tua / đóng video: trình duyệt huỷ yêu cầu → ngừng đọc tệp ngay. uvicorn sau khi mất kết nối vẫn nhận send() không báo lỗi
    (giả lập ở send dưới đây), nên FileResponse thường đọc nốt cả đoạn còn lại."""
    import anyio
    from starlette.responses import FileResponse
    p = tmp_path / "v.mp4"
    p.write_bytes(b"x" * (64 * 1024 * 40))                                  # 40 khúc đọc 64 KB

    def chay(cls):
        sent = []

        async def main():
            dis, q = anyio.Event(), [{"type": "http.request", "body": b"", "more_body": False}]

            async def receive():
                if q:
                    return q.pop(0)
                await dis.wait()
                return {"type": "http.disconnect"}

            async def send(m):
                sent.append(m)
                if len(sent) == 3:
                    dis.set()                                                # người xem ngắt sau khúc thứ 2
                await anyio.sleep(0)
            await cls(p, media_type="video/mp4")({"type": "http", "method": "GET", "headers": [(b"range", b"bytes=0-")]}, receive, send)
        anyio.run(main)
        assert sent[0]["status"] == 206
        return len([m for m in sent if m["type"] == "http.response.body"])
    assert chay(FileResponse) == 40 and chay(training._Media) <= 4


def test_xoa_tai_lieu_va_khoa_xoa_ca_tep(admin):
    a, b = khoa(admin, "Khoá A"), khoa(admin, "Khoá B")
    i1, i2 = tai_len(admin, a, "a1.mp4", b"1111"), tai_len(admin, a, "a2.pdf", b"2222")
    f1, f2 = tep(i1), tep(i2)
    assert admin.post(f"{T}/items", json={"id": i1, "delete": True}).json() == {"ok": True}
    assert not f1.exists() and f2.exists() and admin.get(f"{T}/file/{i1}").status_code == 404
    r = admin.post(f"{T}/courses", json={"id": a, "delete": True})
    assert r.status_code == 409 and r.json()["items"] == 1 and f2.exists()
    assert admin.post(f"{T}/courses", json={"id": a, "delete": True, "confirm": True}).json() == {"ok": True, "removed": 1}
    assert not f2.exists() and [k["id"] for k in xem(admin)["courses"]] == [b]
    assert db.one("SELECT COUNT(*) n FROM training_items")["n"] == 0
    assert admin.post(f"{T}/courses", json={"id": b, "delete": True}).status_code == 200       # khoá trống: không cần xác nhận
    assert admin.post(f"{T}/courses", json={"id": b, "name": "x"}).status_code == 404


def test_hoan_tat_khi_khoa_da_bi_xoa(admin):
    cid = khoa(admin)
    s = bat_dau(admin, cid, "a.mp4", 4)
    assert khuc(admin, s["uid"], 0, b"abcd").status_code == 200
    admin.post(f"{T}/courses", json={"id": cid, "delete": True})
    r = admin.post(f"{T}/upload/{s['uid']}/finish", json={})
    assert r.status_code == 400 and "bị xoá" in r.json()["detail"]
    assert not any(thu_muc().iterdir())                                      # không để lại tệp mồ côi


def test_hoan_tat_goi_lai_tra_dung_tai_lieu(admin):
    """Mạng rớt đúng lúc trả lời bước hoàn tất, trình duyệt tự gửi lại: trả đúng tài liệu đã tạo — không báo hết hạn, không tạo bản trùng."""
    cid = khoa(admin)
    s = bat_dau(admin, cid, "a.mp4", 4)
    assert khuc(admin, s["uid"], 0, b"abcd").status_code == 200
    r1 = admin.post(f"{T}/upload/{s['uid']}/finish", json={})
    r2 = admin.post(f"{T}/upload/{s['uid']}/finish", json={})
    assert r1.status_code == r2.status_code == 200 and r1.json()["id"] == r2.json()["id"]
    assert db.one("SELECT COUNT(*) n FROM training_items")["n"] == 1


def test_nguoi_xem_huy_truoc_khi_co_header(tmp_path):
    """Tua liên tục: trình duyệt huỷ yêu cầu trước khi máy chủ kịp gửi header. Header vẫn phải đi qua (uvicorn tự bỏ khi đã ngắt),
    không ném lỗi — chặn cả header thì các lớp middleware báo "No response returned" và ghi traceback mỗi lần."""
    import anyio
    p = tmp_path / "v.mp4"
    p.write_bytes(b"x" * (64 * 1024 * 4))
    sent = []

    async def main():
        async def receive():
            return {"type": "http.disconnect"}

        async def send(m):
            sent.append(m)
        await training._Media(p, media_type="video/mp4")({"type": "http", "method": "GET", "headers": [(b"range", b"bytes=0-")]}, receive, send)
    anyio.run(main)
    assert sent and sent[0]["type"] == "http.response.start"


def test_tai_len_khong_xoa_bo_nho_dem_bao_cao(admin):
    """Mỗi khúc tải lên là một PUT: không được xoá bộ nhớ đệm báo cáo (_RC) của mọi người — Đào tạo không nằm trong báo cáo nào."""
    from app import main
    key = ("x", "/api/overview", "")
    main._RC[key] = (time.time(), b"{}")
    tai_len(admin, khoa(admin), "a.mp4", b"abcd")
    assert key in main._RC
    main._RC.pop(key, None)


def test_link_chi_nhan_http(admin):
    cid = khoa(admin)
    for u in ("javascript:alert(1)", "JAVASCRIPT:alert(1)", "data:text/html,<b>x</b>", "ftp://may-chu/tep", "//youtube.com/x", "https://a b.vn",
              'https://x.vn/"onmouseover=1', ""):
        r = admin.post(f"{T}/items", json={"course_id": cid, "url": u, "title": "x"})
        assert r.status_code == 400, u
    r = admin.post(f"{T}/items", json={"course_id": cid, "url": "https://www.youtube.com/watch?v=abc", "note": "Video gốc"})
    lid = r.json()["id"]
    it = tai_lieu(admin, lid)
    assert (it["kind"], it["title"], it["url"], it["inline"], it["name"]) == ("link", "www.youtube.com", "https://www.youtube.com/watch?v=abc", False, None)
    assert admin.post(f"{T}/items", json={"id": lid, "url": "javascript:alert(1)"}).status_code == 400
    assert admin.post(f"{T}/items", json={"id": lid, "title": "Video gốc trên YouTube"}).status_code == 200
    it = tai_lieu(admin, lid)
    assert (it["title"], it["url"], it["note"]) == ("Video gốc trên YouTube", "https://www.youtube.com/watch?v=abc", "Video gốc")
    assert admin.get(f"{T}/file/{lid}").status_code == 404
    assert admin.post(f"{T}/items", json={"course_id": 999, "url": "https://x.vn"}).status_code == 400


def test_doi_thu_tu_va_chuyen_khoa(admin):
    a, b, c = khoa(admin, "A"), khoa(admin, "B"), khoa(admin, "C")
    L = [admin.post(f"{T}/items", json={"course_id": a, "url": f"https://x.vn/{n}", "title": n}).json()["id"] for n in "123"]
    ids = lambda k=0: [i["id"] for i in xem(admin)["courses"][k]["items"]]   # noqa: E731
    assert admin.post(f"{T}/items", json={"id": L[2], "move": -1}).status_code == 200
    assert ids() == [L[0], L[2], L[1]]
    admin.post(f"{T}/items", json={"id": L[0], "move": -1})                  # đã đứng đầu: giữ nguyên
    assert ids() == [L[0], L[2], L[1]]
    admin.post(f"{T}/courses", json={"id": c, "move": -1})
    assert [k["id"] for k in xem(admin)["courses"]] == [a, c, b]
    iid = tai_len(admin, b, "b.pdf", b"%PDF")
    assert admin.post(f"{T}/items", json={"id": L[0], "course_id": b}).status_code == 200      # chuyển sang khoá B: xếp cuối
    assert ids(0) == [L[2], L[1]] and ids(2) == [iid, L[0]]
    r = admin.post(f"{T}/items", json={"id": iid, "title": "", "note": "Ghi chú\r\nhai dòng"})
    it = tai_lieu(admin, iid)
    assert r.status_code == 200 and it["title"] == "b" and it["note"] == "Ghi chú\nhai dòng" and it["kind"] == "file"
    assert admin.post(f"{T}/courses", json={"id": a, "name": "  "}).status_code == 400
    assert admin.post(f"{T}/courses", json={"id": a, "name": "A mới", "note": "Mô tả"}).status_code == 200
    assert xem(admin)["courses"][0]["name"] == "A mới"


def test_su_kien_chi_den_nguoi_co_trang(admin):
    khoa(admin)
    ev = live._events[-1]
    assert ev["area"] == "training"
    add_user("sale.t", role="sale", dept="SALE", sale_name="Sale T")
    with db.cursor() as con:
        con.execute("""INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES('khong','Không có trang','["events"]','all','[]',0,99)""")
    add_user("kh.t", role="khong", dept="MKT")
    assert live._visible(ev, resolve("sale.t")) and not live._visible(ev, resolve("kh.t"))


# ---------------------------------------------------------------------------
# Trợ lý ảo
def test_tro_ly_doc_duoc_trang_dao_tao(admin, client):
    cid = khoa(admin, "Kỹ năng bán hàng", note="Cho sale mới")
    admin.post(f"{T}/items", json={"course_id": cid, "url": "https://drive.google.com/x", "title": "Kịch bản gọi điện"})
    khoa(admin, "Sản phẩm mới")
    add_user("hcns.t", role="hcns", dept="HCNS")
    c = login(client, "hcns.t")
    out = json.loads(ai._run_one(resolve("hcns.t"), c.cookies.get(COOKIE), {"name": "crm_view", "input": {"page": "dao_tao"}}, []))
    assert "error" not in out and [k["name"] for k in out["courses"]] == ["Kỹ năng bán hàng", "Sản phẩm mới"]
    out = ai_view.run(c.cookies.get(COOKIE), page="dao_tao", find="kich ban")
    assert [k["name"] for k in out["courses"]] == ["Kỹ năng bán hàng"] and out["courses"][0]["items"][0]["title"] == "Kịch bản gọi điện"
    assert "dao_tao" in ai_view.tool_def(internal=True)["input_schema"]["properties"]["page"]["enum"]


# ---------------------------------------------------------------------------
# Giao diện (đọc index.html)
def test_giao_dien_noi_trang():
    src = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text(encoding="utf-8")
    line = lambda s: next(x for x in src.splitlines() if x.startswith(s))   # noqa: E731
    assert "['training','Đào tạo','book']" in line("const PAGES=") and " training " in line("const NAV_GROUPS=")
    assert "training:'#" in line("const PAGE_COLOR=") and re.search(r"\{[^{}]*\btraining\b[^{}]*\}\[state\.page\]", src)   # trang có trong bảng gọi hàm theo trang
    assert "training:['training']" in src and "state.dtUp>0)return false" in line("function appCanReload(")
    a = src.index("// Đào tạo (app/training.py)")
    code = src[a:src.index("// Giao việc & KPI", a)]
    assert len(code) > 5000 and not re.search(r"location\.reload|setInterval", code)          # không tự tải lại / hẹn giờ vẽ lại trang
    assert "playsinline" in code and 'rel="noopener noreferrer"' in code and "AbortController" in code
