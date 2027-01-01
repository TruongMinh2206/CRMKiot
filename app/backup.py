"""Sao lưu dữ liệu nhập tay sang Postgres (DATABASE_URL) và nạp lại khi khởi động.

SQLite vẫn là nơi làm việc chính; Postgres chỉ giữ bản sao bền của các bảng nhập tay,
để Render gói Free (ổ đĩa tạm) không làm mất KPI / việc / lead / ghi chú / tài khoản.
"""
import hashlib
import json
import logging
import os
import threading
from . import db

log = logging.getLogger("backup")
DATABASE_URL = os.getenv("DATABASE_URL", "")
TABLES = ["crm_users", "roles", "tools", "sale_aliases", "cust_sale_log", "notes", "kpi_targets", "tasks", "leads", "teams", "campaign_entries", "campaign_transfers", "user_profiles",
          "events", "event_tasks", "event_customers", "event_budget", "event_activity", "event_posts", "event_lessons", "event_frames", "event_ideas", "event_sugs",
          "work_depts", "work_items", "work_log", "work_recurring", "rooms", "room_bookings",
          "training_courses", "training_items", "fbp_pages", "fbp_people", "fbp_products", "fbp_posts",
          "debt_terms", "birthday_gifts", "cn_posts", "cn_people", "ai_log",
          "ts_shifts", "ts_people", "ts_days", "ts_holidays", "ts_requests", "ts_reg",
          "cust_profiles", "care_campaigns", "care_members", "care_fb", "care_fb_touch", "care_touch", "ai_brief", "kpi_goals", "kpi_vals", "dept_docs", "kpi_logs", "kpi_board",
          "hr_profiles", "hr_contracts", "hr_jobs", "hr_candidates", "hr_reviews", "hr_review_items", "pos_support",
          "gift_rules", "gift_fixes", "gift_manual",
          "wf_templates", "wf_tickets", "wf_log", "wf_files", "pack_scans", "okr_cycles", "okr_objectives", "okr_krs", "okr_checkins", "okr_alignments", "okr_milestones", "okr_approvals", "okr_revisions",
          "okr_comments", "okr_evidence", "okr_support", "okr_reminders", "okr_snapshots", "okr_audit", "okr_delegations", "okr_weekly", "banner_campaigns", "banner_rows", "todo_checks", "kpi_debt_daily", "kpi_day_manual", "kpi_plan", "kpi_close", "kpi_close_log", "push_subs",
          "ls_rounds", "ls_members", "ls_posts", "ls_drafts", "ls_ai", "ls_ideas", "ls_reviews", "ls_notes", "ls_audit", "ls_merges", "ls_replies", "ls_proposals",
          "ls_shares", "ls_to_event", "ls_useful", "ls_told", "ls_trash",
          "rq_groups", "rq_requests", "rq_log", "rq_files", "rq_versions", "rq_drafts", "rq_rounds", "rq_changes",
          "zl_accounts", "zl_turns", "zl_daily", "zl_posts",          # Zalo sale: ghép nick (tay), lượt khách (miễn tay, KPI Trả lời KH), số ngày, lượt đăng nhóm
          "zl_group_pick", "zl_owner_alias",                          # Zalo sale: sửa tay nhóm tính trả lời từng nick, tên viết tắt của sale ghép tay
          "vat_files", "vat_rows", "vat_map", "kv_stock_daily",       # Đối chiếu VAT: file MISA / KiotViet tải lên, ghép mã tay, tồn KiotViet từng ngày (không lấy lại được)
          "zl_todo_groups", "zl_group_days",                        # tab "Nhóm to-do" cũ (đã bỏ 28/12/2026): giữ dữ liệu ghép tay cũ, CRM không dùng nữa
          "lead_data",                                                # Data khách mới: data khách các bộ phận nhập, chia team / sale, chăm sóc
          "tdl_forms", "tdl_grades", "tdl_confirms", "tdl_reviews", "tdl_auto", "tdl_remind",   # To-do leader: mẫu, BGĐ chấm, Đã xem, review 1-1, kết quả chốt, dấu đã nhắc
          # Chấm công nợ: đợt (nháp / đã chốt), bản chụp từng khách (đợt đã chốt không tính lại được), sửa tay, nhật ký; nhật ký đổi hạn nợ
          "debt_score_rounds", "debt_score_rows", "debt_score_edits", "debt_score_log", "debt_terms_log",
          "launches", "launch_products", "launch_tasks", "launch_files", "launch_log",   # Ra mắt sản phẩm: lần ra mắt, sản phẩm, việc, tệp, nhật ký
          "kpi_month_manual", "kpi_month_manual_log"]                # KPI chấm điểm: kế toán sửa % Công nợ đạt cả tháng từng sale + nhật ký

SETTING_KEYS = ["sale_source", "churn_days", "cat_map", "kpi_alloc", "report_basis",
                "sale_merge", "gsheet_sa", "gsheet_id", "gsheet_tpl", "debt_term_days", "debt_remind", "campaign_gsheet_id", "campaign_export_id", "debt_sheet_id", "sale_map", "todo_items", "kpi_score_cfg", "kpi_total_cfg", "push_vapid", "push_brief_day", "sync_minutes", "gift_sheet_id", "gift_cfg", "gift_alias", "excl_brand_cfg", "price_book", "price_group_map", "price_cust_tier",
                "work_name_map", "work_recur_from_HCNS", "cn_token", "cn_hook_key", "cn_hook_on", "cn_bot_name", "cn_chat_id",
                "ai_key", "ai_model", "ai_users", "ai_block", "seller_rules", "ai_limit", "ai_rules", "ts_grace", "post_bosses",
                "training_page_v1", "dangbai_page_v1", "fbp_cfg", "fbp_app", "fbp_user_token", "fbp_planned_day",
                "ts_reg_lock", "ts_reg_lock_w", "ts_reg_auto", "ts_reg_tail", "campaign_auto",
                "brief_on", "brief_users", "brief_hour", "brief_zalo", "brief_zalo_sent", "ai_web", "ls_ai_on", "wf_access", "wf_access_old", "wf_gop_v1", "rq_roles", "rq_accounts",
                "zl_base_url", "zl_read_key", "zl_send_key", "zl_cfg", "zalo_page_v1", "todo_auto2_v1", "todo_auto3_v1", "todo_auto4_v1",
                "newdata_page_v1", "newdata_sheet_by_v1", "vat_cfg", "vat_page_v1", "kpi_all_v1", "kpi_goal_all_v1", "todo_lead_cfg",
                "debt_score_cfg",                                             # Chấm công nợ: ân hạn, bậc %, mục 6.1 / 6.2, sale thuộc diện chấm, đợt bắt đầu
                "launch_frame", "launch_roles", "launch_v1"]                  # Ra mắt sản phẩm: khung mẫu, cài đặt vai, dấu cấp trang một lần
# Mọi dữ liệu gửi sang Postgres (ngoài Render) đều tính vào băng thông của Render (gói miễn phí 5 GB / tháng — vượt là bị
# tạm dừng dịch vụ). Vì vậy: bản chụp toàn bộ DB tối đa 1 lần / ngày; sao lưu bảng nhập tay chỉ gửi bảng có thay đổi,
# và gom các lần lưu sát nhau thành một lần gửi.
SNAPSHOT_EVERY_HOURS = max(24, int(os.getenv("SNAPSHOT_EVERY_HOURS", "24") or 24))
SAVE_DELAY = 8                 # giây chờ sau lần ghi cuối rồi mới gửi
LIMITS = {"ai_log": " WHERE at >= date('now', '-90 day')", "zl_turns": " WHERE d >= date('now', '-120 day')",
          "zl_daily": " WHERE d >= date('now', '-120 day')", "zl_group_days": " WHERE d >= date('now', '-120 day')",
          "kv_stock_daily": " WHERE d >= date('now', '-400 day')"}      # bảng nhật ký lớn dần: chỉ giữ phần gần đây trong bản sao lưu
_sent = {}                     # bảng -> mã băm nội dung đã gửi lên Postgres trong phiên chạy này
_timer = [None]
_tlock = threading.Lock()
_lock = threading.Lock()
_db_lock = threading.Lock()
_snapshot_ts = None   # thời điểm của bản sao toàn bộ DB vừa được nạp lại lúc khởi động (nếu có)


def enabled():
    return bool(DATABASE_URL)


def can_write():
    """Bản thử (config.TEST_MODE) chỉ đọc bản sao lưu, không bao giờ ghi."""
    return enabled() and not config.TEST_MODE


def _pg():
    import psycopg2
    return psycopg2.connect(DATABASE_URL, connect_timeout=15)


def _ensure(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS crm_backup (
        tbl TEXT NOT NULL, rows JSONB NOT NULL, updated TIMESTAMPTZ DEFAULT now(), PRIMARY KEY (tbl))""")


def save(tables=None, delay=SAVE_DELAY):
    """Hẹn sao lưu các bảng nhập tay sang Postgres sau `delay` giây (lần ghi mới trong lúc chờ thì hẹn lại từ đầu)."""
    if not can_write():
        return
    with _tlock:
        if _timer[0]:
            _timer[0].cancel()
        t = threading.Timer(delay, save_now)
        t.daemon = True
        _timer[0] = t
        t.start()


def save_now():
    """Gửi lên Postgres những bảng có nội dung khác lần gửi trước (lần đầu sau khi khởi động thì gửi tất cả)."""
    if not can_write():
        return 0
    with _lock:
        try:
            with db.cursor() as con:
                payload = {t: [dict(r) for r in con.execute(f"SELECT * FROM {t}" + LIMITS.get(t, "")).fetchall()] for t in TABLES}
                payload["customer_manual"] = [dict(r) for r in con.execute(
                    "SELECT id, sale_manual FROM customers WHERE sale_manual IS NOT NULL AND sale_manual<>''").fetchall()]
                payload["customer_boss"] = [dict(r) for r in con.execute(
                    "SELECT id, COALESCE(boss_no_kpi,0) boss_no_kpi FROM customers WHERE COALESCE(is_boss,0)=1").fetchall()]
                q = ",".join("?" * len(SETTING_KEYS))
                payload["settings"] = [dict(r) for r in con.execute(
                    f"SELECT key, value FROM meta WHERE key IN ({q})", SETTING_KEYS).fetchall()]
            todo = {}
            for t, rows in payload.items():
                s = json.dumps(rows, ensure_ascii=False, default=str)
                h = hashlib.md5(s.encode("utf-8")).hexdigest()
                if _sent.get(t) != h:
                    todo[t] = (s, h)
            if not todo:
                return 0
            pg = _pg()
            cur = pg.cursor()
            _ensure(cur)
            for t, (s, _) in todo.items():
                cur.execute("""INSERT INTO crm_backup(tbl, rows, updated) VALUES (%s, %s, now())
                               ON CONFLICT (tbl) DO UPDATE SET rows=EXCLUDED.rows, updated=now()""", (t, s))
            pg.commit()
            pg.close()
            for t, (_, h) in todo.items():
                _sent[t] = h
            log.info("backup saved %d bảng: %s (%.0f KB)", len(todo), list(todo), sum(len(v[0]) for v in todo.values()) / 1024)
            return len(todo)
        except Exception:
            log.exception("backup save failed")
            return -1


def restore():
    """Khi khởi động: nếu SQLite trống (ổ đĩa mới) thì nạp lại từ Postgres."""
    if not enabled():
        return
    try:
        pg = _pg()
        cur = pg.cursor()
        _ensure(cur)
        cur.execute("SELECT tbl, rows, updated FROM crm_backup")
        got = cur.fetchall()
        data = {t: r for t, r, _ in got}
        stamp = {t: u for t, _, u in got}
        pg.close()
    except Exception:
        log.exception("backup restore failed (bỏ qua)")
        return
    if not data:
        return

    def newer(t):
        """Bản sao lưu của bảng này có mới hơn bản sao toàn bộ DB vừa nạp không.

        Bản sao toàn bộ DB chỉ chụp vài giờ một lần, còn dữ liệu nhập tay được lưu
        sau mỗi thao tác. Nếu giữ nguyên dữ liệu trong bản chụp thì mọi thay đổi
        (xếp team, việc, khách tiềm năng…) sau lần chụp cuối sẽ mất mỗi khi deploy.
        """
        try:
            return _snapshot_ts is not None and t in data and stamp.get(t) is not None and stamp[t] > _snapshot_ts
        except TypeError:
            return False

    with db.cursor() as con:
        for t in TABLES:
            rows = data.get(t) or []
            if isinstance(rows, str):
                rows = json.loads(rows)
            have = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            if newer(t):
                con.execute(f"DELETE FROM {t}")          # thay bằng bản mới hơn
            elif have or not rows:
                continue  # SQLite đã có dữ liệu -> giữ nguyên, không ghi đè
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
            for r in rows:
                keys = [k for k in r if k in cols]
                con.execute(f"INSERT OR IGNORE INTO {t}({','.join(keys)}) VALUES({','.join('?' * len(keys))})", [r[k] for k in keys])
            log.info("restored %s: %d rows", t, len(rows))
        for r in (json.loads(data["settings"]) if isinstance(data.get("settings"), str) else (data.get("settings") or [])):
            if newer("settings"):
                con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (r["key"], r["value"]))
            elif not con.execute("SELECT 1 FROM meta WHERE key=?", (r["key"],)).fetchone():
                con.execute("INSERT INTO meta(key,value) VALUES(?,?)", (r["key"], r["value"]))
        if newer("customer_boss"):
            con.execute("UPDATE customers SET is_boss=0, boss_no_kpi=0")
        if newer("customer_manual"):
            con.execute("UPDATE customers SET sale_manual=NULL")
        for r in (json.loads(data["customer_boss"]) if isinstance(data.get("customer_boss"), str) else (data.get("customer_boss") or [])):
            con.execute("UPDATE customers SET is_boss=1, boss_no_kpi=? WHERE id=?", (r.get("boss_no_kpi", 0), r["id"]))
        cm = data.get("customer_manual") or []
        if isinstance(cm, str):
            cm = json.loads(cm)
        for r in cm:
            con.execute("UPDATE customers SET sale_manual=? WHERE id=? AND (sale_manual IS NULL OR sale_manual='')", (r["sale_manual"], r["id"]))


def restore_customer_manual():
    """Sau khi đồng bộ KiotViet xong (bảng customers vừa được tạo), gán lại sale_manual từ bản sao."""
    if not enabled():
        return
    try:
        pg = _pg()
        cur = pg.cursor()
        _ensure(cur)
        cur.execute("SELECT rows FROM crm_backup WHERE tbl='customer_manual'")
        row = cur.fetchone()
        pg.close()
        if not row:
            return
        cm = row[0] if not isinstance(row[0], str) else json.loads(row[0])
        with db.cursor() as con:
            for r in cm:
                con.execute("UPDATE customers SET sale_manual=? WHERE id=? AND (sale_manual IS NULL OR sale_manual='')", (r["sale_manual"], r["id"]))
    except Exception:
        log.exception("restore customer_manual failed")


# ===========================================================================
# Bản sao toàn bộ cơ sở dữ liệu (để khởi động lại không phải tải lại KiotViet)
# ===========================================================================
import gzip
import tempfile
from datetime import datetime, timedelta
from . import config


def _ensure_db(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS crm_db_snapshot (
        id INT PRIMARY KEY, data BYTEA NOT NULL, bytes INT, note TEXT, updated TIMESTAMPTZ DEFAULT now())""")


def snapshot_info():
    if not enabled():
        return None
    return {"at": db.get_meta("db_snapshot_at"), "bytes": db.get_meta("db_snapshot_bytes"),
            "every_hours": SNAPSHOT_EVERY_HOURS}


def snapshot_db(force=False, background=True):
    """Nén toàn bộ file SQLite và cất lên Postgres (giới hạn tần suất)."""
    if not can_write():
        return "off"
    last = db.get_meta("db_snapshot_at")
    if not force and last:
        try:
            if datetime.now() - datetime.fromisoformat(last) < timedelta(hours=SNAPSHOT_EVERY_HOURS):
                return "skip"
        except Exception:
            pass

    def run():
        if not _db_lock.acquire(blocking=False):
            return
        tmp = None
        try:
            import psycopg2
            fd, tmp = tempfile.mkstemp(suffix=".db")
            os.close(fd)
            os.unlink(tmp)
            con = db.connect()
            con.execute("VACUUM INTO ?", (tmp,))
            con.close()
            with open(tmp, "rb") as f:
                blob = gzip.compress(f.read(), 6)
            counts = {}
            with db.cursor() as c:
                for t in ("customers", "invoices", "invoice_details", "products"):
                    counts[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            pg = _pg()
            cur = pg.cursor()
            _ensure_db(cur)
            cur.execute("""INSERT INTO crm_db_snapshot(id, data, bytes, note, updated) VALUES (1, %s, %s, %s, now())
                           ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data, bytes=EXCLUDED.bytes,
                           note=EXCLUDED.note, updated=now()""",
                        (psycopg2.Binary(blob), len(blob), json.dumps(counts)))
            pg.commit()
            pg.close()
            db.set_meta("db_snapshot_at", datetime.now().isoformat(timespec="seconds"))
            db.set_meta("db_snapshot_bytes", str(len(blob)))
            log.info("db snapshot saved: %.1f MB %s", len(blob) / 1e6, counts)
        except Exception:
            log.exception("db snapshot failed")
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
            _db_lock.release()

    if background:
        threading.Thread(target=run, daemon=True).start()
        return "started"
    run()
    return "done"


def restore_db():
    """Khi khởi động: nếu chưa có dữ liệu KiotViet thì lấy bản sao gần nhất về."""
    if not enabled():
        return False
    path = config.DB_PATH
    try:
        if os.path.exists(path) and os.path.getsize(path) > 100_000:
            con = db.connect()
            try:
                n = con.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
                if n > 0:
                    return False      # đã có dữ liệu, không cần khôi phục
            except Exception:
                pass
            finally:
                con.close()
    except Exception:
        pass
    try:
        pg = _pg()
        cur = pg.cursor()
        _ensure_db(cur)
        cur.execute("SELECT data, bytes, note, updated FROM crm_db_snapshot WHERE id=1")
        row = cur.fetchone()
        pg.close()
        if not row:
            return False
        blob = bytes(row[0])
        raw = gzip.decompress(blob)
        for suf in ("-wal", "-shm"):
            if os.path.exists(path + suf):
                os.unlink(path + suf)
        with open(path, "wb") as f:
            f.write(raw)
        log.info("db restored from snapshot %s (%s, %.1f MB)", row[3], row[2], len(raw) / 1e6)
        global _snapshot_ts
        _snapshot_ts = row[3]
        try:
            db.set_meta("db_snapshot_at", row[3].replace(tzinfo=None).isoformat(timespec="seconds"))
            db.set_meta("db_snapshot_bytes", str(row[1]))
            db.set_meta("db_restored_at", datetime.now().isoformat(timespec="seconds"))
        except Exception:
            pass
        return True
    except Exception:
        log.exception("db restore failed")
        return False
