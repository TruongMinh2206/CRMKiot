"""Cài đặt và sao lưu: gộp / ẩn tên sale, cài đặt phòng giao việc, danh sách bảng / khoá được sao lưu."""
import json
import re

from app import backup, db, reports


def test_gop_va_an_ten_sale(admin):
    r = admin.post("/api/sales/map", json={"set": {"Sale X": "Sales Gộp", "Sale Cũ": ""}})
    assert r.status_code == 200, r.text
    assert admin.get("/api/sales/map").json() == {"Sale X": "Sales Gộp", "Sale Cũ": ""}
    assert reports.hidden_sales() == ["Sale Cũ"]          # tên mới rỗng = ẩn
    admin.post("/api/sales/map", json={"remove": ["Sale Cũ"]})
    assert reports.hidden_sales() == []


def test_nguoi_ban_bi_an_ve_chua_gan(admin):
    admin.post("/api/sales/map", json={"set": {"Sale Nghỉ": ""}})
    with db.cursor() as con:
        con.execute("INSERT INTO invoices(id,code,sold_by_name) VALUES(1,'HD1','Sale Nghỉ'),(2,'HD2','Sale B'),(3,'HD3','')")
    got = {r["code"]: r["s"] for r in db.rows(f"SELECT i.code, {reports.inv_seller('i')} s FROM invoices i")}
    assert got == {"HD1": "(Chưa gán)", "HD2": "Sale B", "HD3": "(Không rõ)"}


def test_luu_cai_dat_phong_giu_gia_tri_khong_hien_tren_form(admin):
    """Lỗi cũ: form Cài đặt giao việc không gửi keep_days / bonus_pct nên mỗi lần Lưu hai giá trị này về mặc định."""
    base = {"code": "MKT", "name": "Marketing", "prefix": "MKT", "active": True}
    r = admin.post("/api/work/depts", json={**base, "cfg": {"keep_days": 45, "bonus_pct": 15, "day_hours": 8}})
    assert r.status_code == 200, r.text
    # đúng những trường form wkCfgSave() gửi lên
    form = {"sheet_id": "", "sheet_tab": "GIAO VIỆC", "recur_tab": "", "day_hours": "7", "sat_hours": "4", "manager_pct": "20",
            "revise_pct": "10", "late": "1; 0,8; 0,6", "due_time": "23:59", "no_approve": True}
    assert admin.post("/api/work/depts", json={**base, "cfg": form}).status_code == 200
    cfg = json.loads(db.one("SELECT cfg FROM work_depts WHERE code='MKT'")["cfg"])
    assert cfg["keep_days"] == 45 and cfg["bonus_pct"] == 15
    assert cfg["day_hours"] == 7 and cfg["no_approve"] is True


def test_moi_bang_sao_luu_deu_ton_tai(client):
    have = {r["name"] for r in db.rows("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(backup.TABLES) <= have


def test_khoa_cai_dat_dung_trong_code_deu_duoc_sao_luu():
    """Khoá meta do người dùng đặt (set_meta với tên cố định) phải nằm trong backup.SETTING_KEYS, nếu không sẽ mất sau mỗi lần deploy.
    Các khoá chỉ là trạng thái / dấu đã chạy thì ghi vào NOT_SETTINGS bên dưới."""
    from pathlib import Path
    src = "\n".join(p.read_text(encoding="utf-8") for p in (Path(__file__).parent.parent / "app").glob("*.py"))
    used = set(re.findall(r"set_meta\(\s*[\"']([a-z0-9_]+)[\"']", src))
    NOT_SETTINGS = {"last_sync", "last_verify", "last_verify_report", "db_snapshot_at", "db_snapshot_bytes", "db_restored_at",
                    # trạng thái đồng bộ KiotViet / Base: đi cùng dữ liệu KiotViet trong bản chụp 6 giờ, không phải cài đặt
                    "base_synced_at", "base_synced_n", "base_wf_name", "cashflow_filled", "cashbook_filled", "cashbook_at", "returns_filled", "trade_mark_filled",
                    "verified_v1", "cust_full_day", "cn_last_hook", "wf_fast_from", "stock_at",
                    # kết quả lần đọc file luật hàng tặng gần nhất (giờ đọc, lỗi, số dòng): trạng thái, đọc lại là có
                    "gift_rules_sync",
                    # Zalo sale: lượt lấy số gần nhất, ngày đã chốt — trạng thái (con trỏ zl_cursor ghi trong giao dịch, không qua set_meta)
                    "zl_last_pull", "zl_closed_to",
                    # Zalo sale: lần hỏi số thành viên nhóm gần nhất, nick đã báo mất kết nối hôm nay, lần báo "số to-do mới" gần nhất — trạng thái
                    "zl_members_at", "zl_offline_alert", "zl_todo_emit",
                    # Đối chiếu VAT: lần lấy phiếu nhập KiotViet gần nhất (từ ngày, ngày lấy toàn bộ) — trạng thái, lấy lại được
                    "kv_moves"}
    missing = sorted(k for k in used if k not in backup.SETTING_KEYS and k not in NOT_SETTINGS)
    assert not missing, f"Khoá meta chưa sao lưu (thêm vào backup.SETTING_KEYS hoặc NOT_SETTINGS): {missing}"


def test_viec_da_xoa_khong_hien_tren_bang_giao_viec(admin):
    """Xoá việc = chuyển 'Đã dừng'; bảng việc không hiện nữa (kể cả việc lấy từ sheet vừa được đồng bộ lại)."""
    with db.cursor() as con:
        for code, st in (("V1", "doing"), ("V2", "approved"), ("V3", "stopped")):
            con.execute("INSERT INTO work_items(code,dept,title,assignee,assigner,status,updated) VALUES(?,'HCNS',?,'x','admin',?,'2026-12-11T08:00')",
                        (code, "Việc " + code, st))
    codes = {i["code"] for i in admin.get("/api/work?view=team").json()["items"]}
    assert codes == {"V1", "V2"}


def test_gan_sao_viec_da_duyet(admin, client):
    """Việc đã duyệt: người duyệt gắn / bỏ sao "hoàn thành tốt" mà không đổi ngày duyệt; việc chưa duyệt thì không gắn được."""
    from conftest import add_user, login
    with db.cursor() as con:
        con.execute("""INSERT INTO work_items(code,dept,title,assignee,assigner,status,approved_at,done_at,good,updated)
                       VALUES('V9','HCNS','Việc V9','x','admin','approved','2026-12-10T09:00','2026-12-10T08:00',0,'2026-12-10T09:00')""")
        con.execute("INSERT INTO work_items(code,dept,title,assignee,assigner,status,updated) VALUES('V10','HCNS','Việc V10','x','admin','doing','2026-12-10T09:00')")
    i9 = db.one("SELECT id FROM work_items WHERE code='V9'")["id"]
    i10 = db.one("SELECT id FROM work_items WHERE code='V10'")["id"]
    assert admin.post(f"/api/work/{i9}/act", json={"action": "star", "good": True}).status_code == 200
    r = db.one("SELECT good, status, approved_at FROM work_items WHERE id=?", (i9,))
    assert (r["good"], r["status"], r["approved_at"]) == (1, "approved", "2026-12-10T09:00")
    assert admin.post(f"/api/work/{i9}/act", json={"action": "star", "good": False}).status_code == 200
    assert db.one("SELECT good FROM work_items WHERE id=?", (i9,))["good"] == 0
    assert admin.post(f"/api/work/{i10}/act", json={"action": "star", "good": True}).status_code == 409
    add_user("x", role="sale", dept="HCNS")
    assert login(client, "x").post(f"/api/work/{i9}/act", json={"action": "star", "good": True}).status_code == 403


def test_bo_qua_nguoi_da_nghi_khi_dong_bo_sheet(admin):
    """Ghép tên = "-" (người đã nghỉ): việc của họ lấy từ sheet về để Đã dừng (ẩn), lần đồng bộ sau vẫn ẩn, không báo chưa khớp."""
    from app import work
    rows = [["Mã CV", "Người giao", "Người nhận", "Tên công việc", "Trạng thái", "Ngày giao", "Hạn hoàn thành"],
            ["MKT-1", "admin", "Người Nghỉ", "Viết bài", "ĐANG LÀM", "01/12/2026", "05/12/2026"]]
    res = work.import_rows("MKT", rows)
    assert res["created"] == 1 and res["unmatched"].get("Người Nghỉ") == 1
    r = admin.post("/api/work/names", json={"map": {"Người Nghỉ": "-"}}).json()
    assert r["hidden"] == 1
    assert db.one("SELECT status FROM work_items WHERE assignee='Người Nghỉ'")["status"] == "stopped"
    res = work.import_rows("MKT", rows)
    assert "Người Nghỉ" not in res["unmatched"] and res.get("ignored") == 1
    assert db.one("SELECT status FROM work_items WHERE assignee='Người Nghỉ'")["status"] == "stopped"
    assert all(u["name"] != "Người Nghỉ" for u in admin.get("/api/work/names").json()["unmatched"])
