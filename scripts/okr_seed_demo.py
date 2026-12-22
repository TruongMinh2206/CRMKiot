"""Dữ liệu OKR mẫu CHỈ cho máy dev — tên giả, đi qua API thật (đúng quyền, đúng vòng đời).

Không chạy trên bản thật: script tự dừng khi có DATABASE_URL, biến môi trường Railway / Render,
khi DB_PATH không được đặt rõ, hoặc khi DB đã có mục tiêu OKR.

    DB_PATH=/tmp/okr-demo.db DATABASE_URL= python scripts/okr_seed_demo.py --dev
    # rồi chạy máy với cùng DB_PATH, đăng nhập bằng tài khoản demo.* (mật khẩu: DEMO_PASSWORD bên dưới)

Luồng mẫu: mục tiêu công ty C1 → mục tiêu phòng Kinh doanh → mục tiêu cá nhân NVKD Hà Nội → KR 9/15 đại lý
→ check-in "3 đại lý chờ lịch hàng" → nhờ Thu mua hỗ trợ → Thu mua phản hồi → lịch sử.
Kèm bản check-in tuần chờ review 1-1 và các trường hợp: thiếu dữ liệu, vượt đích, chưa check-in tuần này, bị trả về, tự tin thấp.
"""
import os
import sys
from datetime import date, timedelta
from pathlib import Path

DEMO_PASSWORD = "demo-okr-2027"          # chỉ dùng cho DB dev tạo bởi script này
USERS = [   # (tài khoản, vai trò, phòng, tên hiển thị) — toàn bộ là tên giả
    ("demo.bgd", "bgd", "BGD", "Giám đốc Demo"),
    ("demo.tp_kd", "head", "SALE", "Trưởng phòng KD Demo"),
    ("demo.nv_kd_hn", "sale", "SALE", "NVKD Hà Nội Demo"),
    ("demo.nv_kd_hcm", "sale", "SALE", "NVKD HCM Demo"),
    ("demo.thumua", "kho", "TM", "Thu mua Demo"),
    ("demo.tp_kho", "leader_kho", "KHO", "Leader Kho Demo"),
    ("demo.hcns", "hcns", "HCNS", "HCNS Demo"),
]


def guard():
    if "--dev" not in sys.argv:
        sys.exit("Thêm --dev để xác nhận đây là máy dev.")
    if os.environ.get("DATABASE_URL"):
        sys.exit("Dừng: có DATABASE_URL (có thể là sao lưu bản thật). Chạy với DATABASE_URL= rỗng.")
    if any(k.startswith(("RAILWAY_", "RENDER")) for k in os.environ):
        sys.exit("Dừng: đang ở môi trường Railway / Render.")
    if not os.environ.get("DB_PATH"):
        sys.exit("Dừng: đặt DB_PATH tới một file DB dev riêng (vd /tmp/okr-demo.db).")


def main():
    guard()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    os.environ.setdefault("ADMIN_USER", "admin")
    os.environ.setdefault("ADMIN_PASSWORD", "admin")
    for k in ("KIOT_CLIENT_ID", "KIOT_CLIENT_SECRET", "BASE_WF_TOKEN"):
        os.environ[k] = ""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from fastapi.testclient import TestClient
    from app import ai_brief, db, sync
    from app.main import app
    from app.main_auth import hash_pw

    sync.start_scheduler = lambda: None             # không đồng bộ KiotViet, không gửi nhắc
    sync.reapply_async = lambda: "started"
    ai_brief.start = lambda: None
    with TestClient(app) as c:
        if db.one("SELECT 1 FROM okr_objectives LIMIT 1"):
            sys.exit("Dừng: DB đã có mục tiêu OKR — dùng một DB dev trống.")
        with db.cursor() as con:
            for u, role, dept, name in USERS:
                con.execute("""INSERT OR IGNORE INTO crm_users(username,password,role,dept,display_name,active,ver,created)
                               VALUES(?,?,?,?,?,1,0,?)""", (u, hash_pw(DEMO_PASSWORD), role, dept, name, date.today().isoformat()))

        def as_(u):
            c.cookies.clear()
            r = c.post("/api/login", json={"username": u, "password": DEMO_PASSWORD})
            assert r.status_code == 200, r.text
            return c

        def ok(r):
            assert r.status_code == 200, r.text
            return r.json()

        t = date.today()
        q0 = date(t.year, (t.month - 1) // 3 * 3 + 1, 1)
        q1 = (date(q0.year + (q0.month + 3 > 12), (q0.month + 2) % 12 + 1, 1)) - timedelta(days=1)
        bgd = as_("demo.bgd")
        cid = ok(bgd.post("/api/okr/cycle", json={"name": f"Quý {(q0.month - 1) // 3 + 1}/{q0.year} (demo)", "start": q0.isoformat(),
                                                  "end": q1.isoformat()}))["id"]

        def obj(cl, **kw):
            return ok(cl.post("/api/okr/obj", json=dict(cycle_id=cid, **kw)))["id"]

        def kr(cl, oid, title, start, target, unit, weight, owner, metric="manual", **kw):
            return ok(cl.post("/api/okr/kr", json=dict(obj_id=oid, title=title, start=start, target=target, unit=unit, weight=weight,
                                                       owner=owner, metric=metric, **kw)))["id"]

        def act(cl, oid, action, note=""):
            return ok(cl.post(f"/api/okr/obj/{oid}/action", json={"action": action, "note": note}))

        def checkin(cl, kid, **kw):
            return ok(cl.post(f"/api/okr/kr/{kid}/checkin", json=kw))

        # 1. Công ty (BGĐ tạo, admin duyệt — không tự duyệt)
        c1 = obj(bgd, level="company", owner="demo.bgd", title="Tăng trưởng bền vững từ đại lý")
        k_rev = kr(bgd, c1, "Doanh thu thuần B2B", 0, 30_000_000_000, "đ", 40, "demo.bgd", metric="revenue")
        k_rep = kr(bgd, c1, "Tỷ lệ đại lý mua lại", 50, 70, "%", 30, "demo.bgd")
        k_debt = kr(bgd, c1, "Tỷ lệ dư nợ quá hạn", 12, 6, "%", 30, "demo.bgd")
        act(bgd, c1, "submit")
        c.cookies.clear()
        r = c.post("/api/login", json={"username": os.environ["ADMIN_USER"], "password": os.environ["ADMIN_PASSWORD"]})
        assert r.status_code == 200, r.text
        act(c, c1, "approve", "Đồng ý mục tiêu quý")

        # 2. Phòng Kinh doanh (trưởng phòng tạo, BGĐ duyệt)
        tp = as_("demo.tp_kd")
        kd = obj(tp, level="dept", dept="SALE", owner="demo.tp_kd", title="Khôi phục đại lý ngừng nhập", parent_id=c1)
        k_kd1 = kr(tp, kd, "Đại lý quay lại sau 90 ngày", 0, 60, "đại lý", 50, "demo.tp_kd")
        kr(tp, kd, "Doanh thu nhóm đại lý quay lại", 0, 3_000_000_000, "đ", 50, "demo.tp_kd", metric="reactivated_revenue")
        act(tp, kd, "submit")
        act(as_("demo.bgd"), kd, "approve")

        # 3. Cá nhân NVKD Hà Nội (tự tạo, trưởng phòng duyệt) → KR 9/15
        hn = as_("demo.nv_kd_hn")
        p1 = obj(hn, level="person", dept="SALE", owner="demo.nv_kd_hn", title="Tái kích hoạt đại lý được giao ở Hà Nội", parent_id=kd)
        k_hn = kr(hn, p1, "Đại lý quay lại", 0, 15, "đại lý", 60, "demo.nv_kd_hn",
                  dict={"definition": "Đại lý có đơn sau ≥ 90 ngày không nhập", "source": "Danh sách đại lý được giao", "period": "Lũy kế quý"})
        k_hn2 = kr(hn, p1, "Gọi lại đại lý ngừng nhập", 0, 40, "cuộc", 40, "demo.nv_kd_hn")
        act(hn, p1, "submit")
        act(as_("demo.tp_kd"), p1, "approve", "Ok, bám sát 3 đại lý lớn")
        hn = as_("demo.nv_kd_hn")
        checkin(hn, k_hn, value=6, confidence=7, result="6 đại lý đã có đơn lại", next_step="Gọi nhóm còn lại", nonce="demo-1")
        checkin(hn, k_hn, value=9, confidence=6, result="Thêm 3 đại lý quay lại", obstacle="3 đại lý chờ lịch hàng",
                next_step="Chốt lịch hàng với Thu mua", support_user="demo.thumua", support_text="Cần lịch hàng về cho 3 đại lý Hà Nội",
                support_due=(t + timedelta(days=3)).isoformat(), nonce="demo-2")
        checkin(hn, k_hn2, value=46, confidence=9, result="Vượt chỉ tiêu cuộc gọi", nonce="demo-3")      # vượt đích
        tm = as_("demo.thumua")
        sid = db.one("SELECT id FROM okr_support WHERE to_user='demo.thumua'")["id"]
        ok(tm.post(f"/api/okr/support/{sid}", json={"response": "Hàng về thứ Tư tuần sau, sẽ báo lại sale", "resolve": False}))

        # 3b. Bản check-in tuần đã gửi, chờ trưởng phòng review 1-1
        hn = as_("demo.nv_kd_hn")
        ok(hn.post("/api/okr/weekly/save", json={"cycle_id": cid, "submit": True, "done_text": "Gọi lại 12 đại lý ngừng nhập\nChốt 3 đơn quay lại",
                                                 "obstacle": "3 đại lý chờ lịch hàng về", "support": "Thu mua báo lịch hàng",
                                                 "next_plan": "Gặp trực tiếp 2 đại lý lớn", "items": [
                                                     {"kr_id": k_hn, "value": 10, "confidence": 55, "note": "Thêm 1 đại lý có đơn thứ Năm"},
                                                     {"kr_id": k_hn2, "value": 48, "confidence": 90}]}))

        # 4. Cá nhân NVKD HCM — đã duyệt nhưng chưa check-in tuần này + tự tin thấp ở KR khác
        hcm = as_("demo.nv_kd_hcm")
        p2 = obj(hcm, level="person", dept="SALE", owner="demo.nv_kd_hcm", title="Mở rộng đại lý mới ở HCM", parent_id=kd)
        k_h1 = kr(hcm, p2, "Đại lý mới có đơn đầu", 0, 10, "đại lý", 50, "demo.nv_kd_hcm")
        kr(hcm, p2, "Đại lý mới nhập lần 2", 0, 5, "đại lý", 50, "demo.nv_kd_hcm")
        act(hcm, p2, "submit")
        act(as_("demo.tp_kd"), p2, "approve")
        checkin(as_("demo.nv_kd_hcm"), k_h1, value=2, confidence=3, obstacle="Đối thủ giảm giá sâu", reason="Thị trường HCM cạnh tranh mạnh",
                nonce="demo-4")

        # 5. Phòng Kho — thiếu dữ liệu (KR nhập tay chưa có số)
        kh = as_("demo.tp_kho")
        ko = obj(kh, level="dept", dept="KHO", owner="demo.tp_kho", title="Giảm lỗi xuất hàng", parent_id=c1)
        k_k1 = kr(kh, ko, "Đơn soạn sai SKU", 2, 0.5, "%", 50, "demo.tp_kho")
        kr(kh, ko, "Đơn bàn giao đúng giờ", 90, 98, "%", 50, "demo.tp_kho")
        act(kh, ko, "submit")
        act(as_("demo.bgd"), ko, "approve")
        with db.cursor() as con:
            con.execute("UPDATE okr_krs SET current=NULL WHERE id=?", (k_k1,))      # chưa có số liệu để tính

        # 6. Thu mua — bị trả về để sửa
        tm = as_("demo.thumua")
        to = obj(tm, level="person", dept="TM", owner="demo.thumua", title="Đảm bảo nguồn hàng chủ lực")
        kr(tm, to, "Lô về đúng hẹn", 75, 95, "%", 100, "demo.thumua")
        act(tm, to, "submit")
        act(as_("demo.bgd"), to, "return", "Thêm KR về số ngày thiếu hàng nhóm A")

        # 7. Công ty: tiến độ KR nhập tay
        bgd = as_("demo.bgd")
        checkin(bgd, k_rep, value=58, confidence=7, result="Mua lại tăng nhờ chương trình tháng", nonce="demo-5")
        checkin(bgd, k_debt, value=9.5, confidence=6, result="Thu hồi được 2 khoản lớn", nonce="demo-6")
        _ = (k_rev, k_kd1)
    print(f"Đã tạo dữ liệu OKR mẫu trong {os.environ['DB_PATH']}. Tài khoản: {', '.join(u[0] for u in USERS)} / mật khẩu DEMO_PASSWORD trong script.")


if __name__ == "__main__":
    main()
