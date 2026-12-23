"""Chạy song song Base ↔ CRM: nhiệm vụ Xử lý đơn hàng trên Base thành phiếu Quy trình, đi theo bước của Base (không lùi)."""
import json
from datetime import timedelta, timezone

from app import db, wf_base, workflow
from conftest import TODAY

VN = timezone(timedelta(hours=7))


def _ts(dt):
    return int(dt.replace(tzinfo=VN).timestamp())


def _seed():
    with db.cursor() as con:
        stages = [(101, "Bước 1 - Sale nhập thông tin", "active"), (102, "Bước 2 - Quản lý kho", "active"),
                  (106, "Bước 6 - Sale xác nhận", "active"), (110, "Done", "done"), (111, "Failed", "failed")]
        for i, (sid, name, mt) in enumerate(stages):
            con.execute("INSERT INTO base_stages(id,workflow_id,name,metatype,position) VALUES(?,1,?,?,?)", (sid, name, mt, i))
        con.execute("INSERT INTO invoices(id,code,customer_id,customer_name,purchase_date,status,total) VALUES(5,'HD005',1,'Khách 5',?,1,900)",
                    (str(TODAY - timedelta(days=2)),))
        jobs = [(1, "Khách 5", "HD005", 102, TODAY - timedelta(days=2)),       # có hoá đơn, đang bước 2
                (2, "Khách lẻ", None, 106, TODAY - timedelta(days=5)),         # chưa ghép hoá đơn, bước 6
                (3, "Đơn xong", None, 110, TODAY - timedelta(days=3)),         # đã xong trên Base
                (4, "Đơn cũ", None, 106, TODAY - timedelta(days=90))]          # quá 30 ngày: không lấy
        for jid, name, inv, st, since in jobs:
            con.execute("""INSERT INTO base_jobs(id,workflow_id,name,invoice_code,state,stage_id,assignee,since,last_update,finish_at,
                           stage_start,stage_deadline,amount) VALUES(?,1,?,?,'active',?,'nvbase',?,?,?,?,?,500)""",
                        (jid, name, inv, st, _ts(since), _ts(since), _ts(since + timedelta(hours=5)) if st == 110 else None,
                         _ts(since), _ts(since + timedelta(hours=4))))


def _tickets():
    return {json.loads(r["data"])["base"]["id"]: r for r in db.rows("SELECT * FROM wf_tickets WHERE tpl='xld'")}


def test_lay_nhiem_vu_base_va_di_theo_buoc(client):
    _seed()
    r = wf_base.mirror()
    assert r["created"] == 3
    T = _tickets()
    assert set(T) == {1, 2, 3}
    assert (T[1]["step"], T[1]["invoice_code"], T[1]["doc_type"], T[1]["status"]) == (1, "HD005", "invoice", "open")
    assert (T[2]["step"], T[2]["doc_type"], T[2]["status"]) == (5, "base", "open")
    assert T[3]["status"] == "done"
    # Base chuyển nhiệm vụ 1 sang bước 6, nhiệm vụ 2 thất bại; chạy lại không sinh trùng
    with db.cursor() as con:
        con.execute("UPDATE base_jobs SET stage_id=106 WHERE id=1")
        con.execute("UPDATE base_jobs SET stage_id=111, fail_reason='khách đổi ý', finish_at=? WHERE id=2", (_ts(TODAY),))
    assert wf_base.mirror() == {"created": 0, "moved": 1, "closed": 1}
    T = _tickets()
    assert T[1]["step"] == 5 and T[2]["status"] == "failed" and T[2]["fail_reason"] == "khách đổi ý"
    # Base lùi bước: phiếu CRM giữ nguyên (không lùi)
    with db.cursor() as con:
        con.execute("UPDATE base_jobs SET stage_id=102 WHERE id=1")
    wf_base.mirror()
    assert _tickets()[1]["step"] == 5
    # bật tự tạo phiếu từ KiotViet: hoá đơn HD005 đã có phiếu, không tạo trùng
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET cfg=json_set(cfg,'$.from',?) WHERE code='xld'", (str(TODAY - timedelta(days=10))[:10],))
    workflow.ingest(force=True)
    assert db.one("SELECT COUNT(*) n FROM wf_tickets WHERE tpl='xld' AND invoice_code='HD005'")["n"] == 1
