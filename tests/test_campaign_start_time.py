"""Thưởng chiến dịch: ô "Bắt đầu tính từ" chọn được cả giờ. Chỉ có ngày (dữ liệu cũ) = từ 3h sáng ngày đó;
có giờ = tính đúng từ giờ đó. Tên khách giả."""
from app import campaign, campaign_export, db


def _seed():
    with db.cursor() as con:
        con.execute("INSERT INTO customers(id,code,name,is_active,sale_name) VALUES(1,'KH1','Khách Thử',1,'Sale A')")
        for iid, d, amt in ((1, "2026-07-10 02:59:00", 1_000_000), (2, "2026-07-10 03:00:00", 2_000_000),
                            (3, "2026-07-10 14:29:00", 4_000_000), (4, "2026-07-10 14:30:00", 8_000_000),
                            (5, "2026-07-11 09:00:00", 16_000_000)):
            con.execute("INSERT INTO invoices(id,code,customer_id,purchase_date,status,total) VALUES(?,?,1,?,1,?)", (iid, f"HD{iid}", d, amt))
            con.execute("INSERT INTO invoice_details(invoice_id,line,product_name,quantity,sub_total) VALUES(?,1,'Kem Dermaxilic 50ml',1,?)",
                        (iid, amt))


def _amount(admin):
    return sum(x["amt"] for x in admin.get("/api/campaign/detail?grp=Khách Thử&program=DER").json()["rows"])


def _save(admin, start, eid=None):
    body = {"grp": "Khách Thử", "customer_code": "KH1", "program": "DER", "start_at": start}
    if eid:
        body["id"] = eid
    return admin.post("/api/campaign/entry", json=body)


def test_chi_co_ngay_tinh_tu_3h_sang(admin):
    _seed()
    assert _save(admin, "2026-07-10").status_code == 200
    assert db.one("SELECT start_at FROM campaign_entries")["start_at"] == "2026-07-10 03:00:00"
    assert _amount(admin) == 2_000_000 + 4_000_000 + 8_000_000 + 16_000_000          # HD1 02:59 chưa tính, HD2 03:00 được tính


def test_chon_gio_tinh_dung_tu_gio_do(admin):
    _seed()
    assert _save(admin, "2026-07-10T14:30").status_code == 200                       # giá trị ô datetime-local gửi lên
    eid = db.one("SELECT id, start_at FROM campaign_entries")
    assert eid["start_at"] == "2026-07-10 14:30:00"
    assert _amount(admin) == 8_000_000 + 16_000_000                                   # 14:29 chưa tính, 14:30 được tính
    campaign.fill_stt()                                                               # chạy lúc khởi động: không kéo giờ về 3h sáng
    assert db.one("SELECT start_at FROM campaign_entries")["start_at"] == "2026-07-10 14:30:00"
    row = next(r for g in admin.get("/api/campaign").json()["groups"] for r in g["rows"] if r["program"] == "DER")
    assert row["amount"] == 24_000_000 and row["entries"][0]["start_at"] == "2026-07-10 14:30:00"
    # các dòng hàng trước giờ bắt đầu được báo "chưa tính" (Tính từ hoá đơn này → 3h sáng ngày của hoá đơn đầu;
    # HD1 lúc 02:59 thuộc ngày hôm trước)
    b = admin.get("/api/campaign/detail?grp=Khách Thử&program=DER").json()["before"][str(eid["id"])]
    assert (b["n"], b["first_code"], b["start"]) == (3, "HD1", "2026-07-09 03:00:00")
    # đổi về chỉ ngày: lại tính từ 3h sáng
    assert _save(admin, "2026-07-10", eid["id"]).status_code == 200
    assert _amount(admin) == 30_000_000


def test_chu_hien_thi_va_sheet(admin):
    _seed()
    _save(admin, "2026-07-10 14:30")
    assert campaign.start_label("2026-07-10 14:30:00") == "10/07/2026 14:30"
    assert campaign.start_label("2026-07-10 03:00:00") == "10/07/2026"
    assert campaign.start_label("2026-07-10") == "10/07/2026"
    assert campaign.start_label(None) == ""
    user = {"role": "admin", "scope": "all"}
    assert campaign.export_sheets(user)[0]["start"] == "10/07/2026 14:30"                 # tải Excel
    head, *rows = campaign.sheet_tables(user)["summary"]                                 # bảng ghi Google Sheet
    assert rows[0][head.index("TG BẮT ĐẦU")] == "10/07/2026 14:30"
    # dòng thêm từ sheet cùng ngày bắt đầu: giữ nguyên giờ của dòng đang có; ngày khác: 3h sáng ngày đó
    assert campaign_export._same_start("2026-07-10", "2026-07-10 14:30:00") == "2026-07-10 14:30:00"
    assert campaign_export._same_start("", "2026-07-10 14:30:00") == "2026-07-10 14:30:00"
    assert campaign_export._same_start("2026-07-12", "2026-07-10 14:30:00") == "2026-07-12"


def test_ngay_gio_sai_bao_loi(admin):
    _seed()
    for bad in ("2026-13-01", "2026-02-30", "2026-07-10T25:00", "2026-07-10T14:75", "10/07/2026", "abc"):
        r = _save(admin, bad)
        assert r.status_code == 400 and "Ngày giờ bắt đầu không hợp lệ" in r.json()["detail"], bad
    assert not db.one("SELECT 1 FROM campaign_entries")
    assert _save(admin, "").status_code == 200                                        # để trống = chưa tính
    assert db.one("SELECT start_at FROM campaign_entries")["start_at"] is None
    assert _amount(admin) == 0
