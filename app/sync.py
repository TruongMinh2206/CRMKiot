"""Đồng bộ dữ liệu KiotViet -> SQLite (tăng dần theo lastModifiedFrom)."""
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from . import config, db, work            # giờ VN qua work.now_s() / work.today(): máy chủ VPS chạy giờ UTC
from .kiot import KiotClient

log = logging.getLogger("sync")
_lock = threading.Lock()
state = {"running": False, "reapplying": False, "progress": "", "last_error": None}

SYNC_CHOICES = (5, 10, 15, 30, 60)      # chu kỳ tự đồng bộ quản trị chọn được ở Cài đặt (phút)
HEAVY_EVERY_MIN = 30                    # phần nặng (toàn bộ hàng hoá + tồn kho, sổ quỹ 40 ngày, Base) tối đa 1 lần / 30 phút
_heavy_at = [0.0]                       # lúc bắt đầu lượt đủ phần nặng gần nhất đã xong (time.monotonic); 0 = chưa có từ lúc khởi động
_last_fp = [None]                       # dấu số liệu lúc báo "kiot" lần trước: giao diện chỉ hiện "Có số liệu mới" khi số thật sự đổi
WORK_EVERY_SEC = 300                    # việc định kỳ + việc giao từ Google Sheet: hỏi mỗi 5 phút (tự giới hạn), không theo chu kỳ KiotViet
# Mốc "sửa từ lúc" gửi KiotViet (lastModifiedFrom, KiotViet hiểu là giờ VN) = lúc BẮT ĐẦU lượt trước (last_sync, giờ VN) lùi một khoảng,
# phòng KiotViet ghi modifiedDate trễ / lệch đồng hồ. Bản cũ lưu last_sync bằng giờ máy chủ (UTC) nên thực tế mỗi lượt đã lùi ~7 giờ;
# lần đầu sau khi lên bản giờ VN, giá trị cũ cứ đọc như giờ VN → lùi thêm 7 giờ đúng một lần (tải thừa, không sót).
# KHÔNG cộng 7 giờ vào giá trị cũ: DB ghi trên máy chạy giờ VN (máy thử) sẽ bị đẩy mốc sang tương lai và sót chứng từ.
LOOKBACK_MIN = 60                       # sync_all (lượt đủ / lượt nhanh)
FAST_LOOKBACK_MIN = 30                  # sync_recent (đồng bộ nhanh của Quy trình, vài phút / lần)


def interval():
    """Chu kỳ tự đồng bộ KiotViet (phút): quản trị chọn ở Cài đặt (meta sync_minutes), chưa chọn thì theo SYNC_INTERVAL_MIN."""
    try:
        v = int(db.get_meta("sync_minutes") or 0)
    except Exception:                   # gọi trong vòng hẹn giờ: lỗi đọc DB không được làm dừng việc tự đồng bộ
        v = 0
    return max(5, v or config.SYNC_INTERVAL_MIN)


def _fingerprint():
    """Dấu nhanh của số liệu KiotViet trên CRM: đổi khi có hoá đơn / đơn / trả hàng / khách / công nợ / phiếu thu mới hay vừa sửa.
    (Số dòng tải về mỗi lượt không dùng được: lượt nào cũng tải lại LOOKBACK_MIN phút chồng lên lượt trước.)"""
    r = db.one("""SELECT (SELECT COUNT(*) || '/' || IFNULL(MAX(modified_date), '') FROM invoices) || '|' ||
                        (SELECT COUNT(*) || '/' || IFNULL(MAX(modified_date), '') FROM orders) || '|' ||
                        (SELECT COUNT(*) || '/' || IFNULL(MAX(created_date), '') FROM returns) || '|' ||
                        (SELECT COUNT(*) || '/' || TOTAL(debt) FROM customers) || '|' ||
                        (SELECT COUNT(*) || '/' || TOTAL(amount) FROM cashflow) fp""")
    return r["fp"] if r else ""


U = config.MONEY_UNIT


def _m(v):
    return (v or 0) * U if v is not None else None


def _d(s):
    """Normalize KiotViet datetime string -> 'YYYY-MM-DD HH:MM:SS' (None-safe)."""
    if not s:
        return None
    s = str(s).replace("T", " ")
    return s[:19]


def _fmt_kiot(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


# ---------------------------------------------------------------------------
# Resolve "sale phụ trách" của khách hàng
# ---------------------------------------------------------------------------
SALE_TOKENS = {"lybyn", "ly byn", "lb", "lybin", "byn"}
ONLINE_PREFIX = ("onl ", "online ", "ol ")
DEFAULT_ALIASES = {"nb": "Nhàn Béo", "nhàn béo": "Nhàn Béo", "ttl": "TLL", "vanh": "Vân Anh"}


def _norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _clean_seg(seg):
    """'My Lybyn' -> ('my', True) ; 'TLL Linh (Signal)' -> ('tll linh', False)"""
    seg = re.split(r"[(\[:]", seg)[0].strip()
    if not seg or len(seg) > 30:
        return None, False
    words = seg.split()
    has = any(_norm(w) in SALE_TOKENS for w in words)
    alias = _norm(" ".join(w for w in words if _norm(w) not in SALE_TOKENS)).strip(" .")
    if not alias or len(alias) < 2 or re.search(r"\d{3,}", alias):
        return None, has
    return alias, has


def split_name(name):
    """-> (alias, has_token). Lấy đoạn sau dấu '-' cuối cùng có ý nghĩa."""
    if not name or not re.search(r"[-–]", name):
        return None, False
    segs = [x for x in re.split(r"[-–]", name)[1:] if x.strip()]
    for seg in reversed(segs):
        alias, has = _clean_seg(seg)
        if alias:
            return alias, has
    return None, False


def sale_from_name(name, known=None):
    """Tên sale từ đuôi tên khách. Quét các đoạn sau dấu '-' từ phải sang trái."""
    if not name or not re.search(r"[-–]", name):
        return None
    known = known or set()
    segs = [x for x in re.split(r"[-–]", name)[1:] if x.strip()]
    for seg in reversed(segs):
        alias, has = _clean_seg(seg)
        if not alias:
            continue
        if has or alias in known:
            return alias
        for pfx in ONLINE_PREFIX:
            if alias.startswith(pfx):
                return alias
        # 'TLL Linh' -> nhận ra 'tll' nếu đó là bí danh đã biết
        for w in alias.split():
            if w in known:
                return w
    return None


def load_aliases():
    try:
        rows = db.rows("SELECT alias, sale_name FROM sale_aliases")
    except Exception:
        rows = []
    out = dict(DEFAULT_ALIASES)
    out.update({_norm(r["alias"]): r["sale_name"] for r in rows})
    return out


def build_context():
    """Tập alias 'quen': xuất hiện kèm token Lybyn >= 3 lần, tên nhân viên, bí danh khai báo."""
    users = db.rows("SELECT given_name FROM users")
    user_names = {u["given_name"] for u in users if u["given_name"]}
    aliases = load_aliases()
    cnt = {}
    for r in db.rows("SELECT name FROM customers"):
        alias, has = split_name(r["name"])
        if alias and has:
            cnt[alias] = cnt.get(alias, 0) + 1
    known = {a for a, n in cnt.items() if n >= 3} | set(aliases.keys())
    for u in user_names:
        known.add(_norm(u))
        known.add(_norm(u).split(" ")[-1])
    return {"user_names": user_names, "aliases": aliases, "known": known}


def canon_alias(alias, ctx):
    if not alias:
        return None
    key = _norm(alias)
    if key in ctx["aliases"]:
        return ctx["aliases"][key]
    for pfx in ONLINE_PREFIX:
        if key.startswith(pfx):
            return key[len(pfx):].title() + " (Online)"
    for u in ctx["user_names"]:
        if _norm(u) == key:
            return u
    if len(key) <= 3 and key.isascii() and not re.search(r"[aeiouy]", key):
        return key.upper()
    t = key.title()
    return re.sub(r"^(Nvkd|Nv|Kt|Gd|Ql|Tll|Nb|Ttl)(?=\s|$)", lambda m: m.group(1).upper(), t)


def sale_source():
    """Nguồn gán sale: đổi được ngay trong Cài đặt (lưu trong DB), mặc định lấy từ .env."""
    return (db.get_meta("sale_source") or config.SALE_SOURCE or "auto").lower()


def resolve_sale(c, ctx):
    """Trả về tên sale phụ trách từ dữ liệu khách hàng KiotViet."""
    src = sale_source()

    def by_name():
        return canon_alias(sale_from_name(c.get("name"), ctx["known"]), ctx)

    def by_group():
        g = c.get("groups")
        if not g:
            return None
        for p in [p.strip() for p in re.split(r"[|,]", str(g)) if p.strip()]:
            if p in ctx["user_names"]:
                return p
            if _norm(p) in ctx["aliases"]:
                return ctx["aliases"][_norm(p)]
        return None

    def by_created():
        v = c.get("createdBy")
        return str(v).strip() if v else None

    if src == "name":
        return by_name()
    if src == "group":
        return by_group()
    if src == "created_by":
        return by_created()
    if src in ("invoice", "manual"):
        return None
    return by_name() or by_group()


# ---------------------------------------------------------------------------
def sync_all(full=False, light=False):
    """light: lượt tự động ngắn (chu kỳ < 30 phút) — chỉ lấy khách / hoá đơn / đơn / trả hàng thay đổi; toàn bộ hàng hoá + tồn kho,
    sổ quỹ 40 ngày, Base và gán lại sale gán tay từ bản sao vẫn tối đa 30 phút / lần như trước (đỡ tải KiotViet, không thêm băng thông)."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "message": "Đang đồng bộ, vui lòng chờ"}
    state.update(running=True, progress="Bắt đầu", last_error=None)
    started = work.now_s()                  # giờ VN (last_sync, stock_at, nhật ký đồng bộ, đợt chấm công nợ) — không dùng giờ máy (UTC)
    counts = {"customers": 0, "products": 0, "invoices": 0, "orders": 0}
    t_start = time.monotonic()
    # tính từ lúc BẮT ĐẦU lượt nặng trước, chừa 1 phút: chu kỳ 5 / 10 / 15 phút thì đúng lượt phút thứ 30 là lượt nặng
    heavy = full or not light or not _heavy_at[0] or t_start - _heavy_at[0] >= HEAVY_EVERY_MIN * 60 - 60
    try:
        db.init()
        k = KiotClient()
        last = None if full else db.get_meta("last_sync")
        if full:
            with db.cursor() as con:
                con.execute("DELETE FROM meta WHERE key LIKE 'win_done:%'")
        # lùi LOOKBACK_MIN phút để tránh sót dữ liệu do lệch giờ (giá trị cũ ghi giờ UTC: xem LOOKBACK_MIN)
        last_from = None
        if last:
            last_from = _fmt_kiot(datetime.fromisoformat(last) - timedelta(minutes=LOOKBACK_MIN))

        state["progress"] = "Chi nhánh & nhân viên"
        branches, users = list(k.branches()), list(k.users())      # tải xong rồi mới ghi, không giữ khoá ghi lúc gọi KiotViet
        with db.cursor() as con:
            for b in branches:
                con.execute("INSERT OR REPLACE INTO branches(id,name) VALUES(?,?)", (b["id"], b.get("branchName")))
            for u in users:
                con.execute("INSERT OR REPLACE INTO users(id,user_name,given_name,mobile,email,is_active) VALUES(?,?,?,?,?,?)",
                            (u["id"], u.get("userName"), u.get("givenName"), u.get("mobilePhone"), u.get("email"),
                             0 if u.get("isActive") is False else 1))

        state["progress"] = "Khách hàng"
        # KiotViet không phải lúc nào cũng đổi ngày sửa của khách khi công nợ thay đổi,
        # nên mỗi ngày tải lại toàn bộ khách một lần để số nợ ở trang Công nợ đúng
        day = work.today().isoformat()          # ngày VN: lần tải đủ chạy ở lượt đầu tiên sau 0h giờ VN
        cust_from = last_from if db.get_meta("cust_full_day") == day else None
        cust_items = []                         # tải xong rồi mới ghi, để không giữ khoá ghi của DB suốt lúc tải
        for c in k.customers(cust_from):
            cust_items.append(c)
            if len(cust_items) % 500 == 0:
                state["progress"] = f"Khách hàng: {len(cust_items)}"
        for part in _chunks(cust_items):                # ghi từng mẻ nhỏ: người đang lưu việc / chấm công không phải chờ cả lượt
          with db.cursor() as con:
            for c in part:
                counts["customers"] += 1
                con.execute("""INSERT INTO customers(id,code,name,gender,birth_date,contact_number,email,address,location_name,
                    ward_name,organization,comments,groups,branch_id,created_by,created_date,modified_date,debt,total_invoiced,
                    total_revenue,total_point,reward_point,is_active,sale_name,raw)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET code=excluded.code,name=excluded.name,gender=excluded.gender,
                    birth_date=excluded.birth_date,contact_number=excluded.contact_number,email=excluded.email,
                    address=excluded.address,location_name=excluded.location_name,ward_name=excluded.ward_name,
                    organization=excluded.organization,comments=excluded.comments,groups=excluded.groups,
                    branch_id=excluded.branch_id,created_by=excluded.created_by,created_date=excluded.created_date,
                    modified_date=excluded.modified_date,debt=excluded.debt,total_invoiced=excluded.total_invoiced,
                    total_revenue=excluded.total_revenue,total_point=excluded.total_point,reward_point=excluded.reward_point,
                    is_active=excluded.is_active,raw=excluded.raw""",
                            (c["id"], c.get("code"), c.get("name"), 1 if c.get("gender") else 0, _d(c.get("birthDate")),
                             c.get("contactNumber"), c.get("email"), c.get("address"), c.get("locationName"), c.get("wardName"),
                             c.get("organization"), c.get("comments"), c.get("groups"), c.get("branchId"), c.get("createdBy"),
                             _d(c.get("createdDate")), _d(c.get("modifiedDate")), _m(c.get("debt")), _m(c.get("totalInvoiced")),
                             _m(c.get("totalRevenue")), c.get("totalPoint"), c.get("rewardPoint"),
                             0 if c.get("isActive") is False else 1, None, json.dumps(c, ensure_ascii=False)))

        db.set_meta("cust_full_day", day)

        state["progress"] = "Hàng hoá"
        # luôn tải toàn bộ hàng hoá: bán hàng làm tồn kho đổi nhưng KiotViet không đổi
        # ngày sửa của mã hàng, tải theo ngày sửa thì tồn kho trong CRM bị cũ
        prod_from = None
        batches, stock, snap = [], [], []
        items = list(k.products(prod_from)) if heavy else []    # tải xong rồi mới ghi, để không giữ khoá ghi của DB suốt lúc tải
        for part in _chunks(items):
          with db.cursor() as con:
            for p in part:
                counts["products"] += 1
                inv = p.get("inventories") or []
                on_hand = sum((i.get("onHand") or 0) for i in inv)
                cost = _m(next((i.get("cost") for i in inv if i.get("cost")), None))
                imgs = [x for x in (p.get("images") or []) if isinstance(x, str) and x.startswith("https://")][:6]   # ảnh cho trang Đăng bài
                con.execute("""INSERT OR REPLACE INTO products(id,code,name,full_name,category_id,category_name,base_price,cost,
                    on_hand,is_active,unit,created_date,modified_date,raw,trade_mark,images,kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (p["id"], p.get("code"), p.get("name"), p.get("fullName"), p.get("categoryId"), p.get("categoryName"),
                             _m(p.get("basePrice")), cost, on_hand, 0 if p.get("isActive") is False else 1, p.get("unit"),
                             _d(p.get("createdDate")), _d(p.get("modifiedDate")), None, p.get("tradeMarkName"),
                             json.dumps(imgs) if imgs else None, p.get("type")))
                stock += [(p["id"], i.get("branchId"), i.get("branchName"), i.get("onHand") or 0, i.get("reserved") or 0, _m(i.get("cost")))
                          for i in inv if i.get("branchId") is not None]
                batches += [(b["id"], p["id"], b.get("batchName"), (_d(b.get("expireDate")) or "")[:10], b.get("onHand") or 0,
                             b.get("branchId")) for b in (p.get("productBatchExpires") or []) if b.get("id")]
                if on_hand:
                    snap.append((p["id"], p.get("code"), on_hand))
        with db.cursor() as con:
            if counts["products"]:                       # chỉ thay lô khi đã tải xong toàn bộ hàng hoá
                con.execute("DELETE FROM product_batches")
                con.executemany("INSERT INTO product_batches(batch_id,product_id,batch_name,expire_date,on_hand,branch_id) VALUES(?,?,?,?,?,?)", batches)
                con.execute("DELETE FROM product_stock")
                con.executemany("INSERT OR REPLACE INTO product_stock(product_id,branch_id,branch_name,on_hand,reserved,cost) VALUES(?,?,?,?,?,?)", stock)
                # tồn cuối ngày cho Đối chiếu VAT (vat.py): lượt sau trong ngày ghi đè, lượt cuối ngày = tồn cuối ngày (ngày theo giờ VN)
                day_vn = work.today().isoformat()
                con.execute("DELETE FROM kv_stock_daily WHERE d=?", (day_vn,))
                con.executemany("INSERT OR REPLACE INTO kv_stock_daily(d,product_id,code,on_hand) VALUES(?,?,?,?)", [(day_vn, *x) for x in snap])
        if counts["products"]:                           # tồn kho / lô tính tới lúc này (lượt nhanh không tải hàng hoá) — ghi sau khi nhả khoá ghi
            db.set_meta("stock_at", started.isoformat(timespec="seconds"))

        db.set_meta("trade_mark_filled", "1")
        if heavy:                                        # Đối chiếu VAT: phiếu nhập / trả hàng nhập để tính ngược tồn ngày đã qua (chỉ đọc)
            try:
                from . import vat
                vat.sync_moves(k)
            except Exception as e:                       # lỗi phần này không làm hỏng lượt đồng bộ
                log.warning("Phiếu nhập KiotViet (Đối chiếu VAT): %s", e)

        # Lần đầu có tính năng trả hàng: tải bù toàn bộ lịch sử
        if db.get_meta("returns_filled") != "1":
            for wf, wt in _month_windows(config.SYNC_HISTORY_DAYS):
                state["progress"] = f"Trả hàng tháng {wf[:7]}"
                _sync_returns(k, from_date=wf, to_date=wt)
            db.set_meta("returns_filled", "1")

        state["progress"] = "Hoá đơn"
        if last_from:
            counts["invoices"] += _sync_invoices(k, last_modified_from=last_from)
            state["progress"] = "Đơn hàng"
            counts["orders"] += _sync_orders(k, last_modified_from=last_from)
            state["progress"] = "Trả hàng"
            _sync_returns(k, last_modified_from=last_from)
        else:
            # Lần đầu: tải theo từng tháng, lưu sau mỗi tháng để có thể chạy tiếp nếu đứt kết nối
            for wf, wt in _month_windows(config.SYNC_HISTORY_DAYS):
                key = f"win_done:{wf[:7]}"
                if db.get_meta(key) == "1":
                    continue
                state["progress"] = f"Hoá đơn tháng {wf[:7]}"
                counts["invoices"] += _sync_invoices(k, from_date=wf, to_date=wt)
                state["progress"] = f"Đơn hàng tháng {wf[:7]}"
                counts["orders"] += _sync_orders(k, from_date=wf, to_date=wt)
                state["progress"] = f"Trả hàng tháng {wf[:7]}"
                _sync_returns(k, from_date=wf, to_date=wt)
                if wt < _fmt_kiot(work.now_s() - timedelta(days=1)):
                    db.set_meta(key, "1")

        state["progress"] = "Phiếu thu công nợ"
        try:                           # lượt nhanh: phiếu thu 2 ngày gần nhất, để khớp công nợ khách vừa tải
            _sync_cashflow(k, days=40 if heavy else 2)
        except Exception:
            log.exception("cashflow sync failed (bỏ qua)")
        if heavy:
            state["progress"] = "Sổ quỹ"
            try:
                _sync_cashbook(k)
            except Exception:
                log.exception("cashbook sync failed (bỏ qua)")

        try:
            from . import base as base_wf
            if heavy and base_wf.enabled():
                state["progress"] = "Hành trình đơn từ Base"
                base_wf.sync_jobs()
                from . import wf_base
                wf_base.mirror()                  # chạy song song: nhiệm vụ Base → phiếu Quy trình Xử lý đơn hàng
        except Exception:
            log.exception("base workflow sync failed (bỏ qua)")

        if full or db.get_meta("verified_v1") != "1":
            state["progress"] = "Kiểm tra & vá dữ liệu"
            try:
                verify_and_repair()
                db.set_meta("verified_v1", "1")
            except Exception:
                log.exception("verify failed")

        state["progress"] = "Gán sale cho khách"
        state["_in_sync"] = True
        try:
            reapply_sales()
        finally:
            state["_in_sync"] = False
            state["reapply_pending"] = False
        from . import backup
        if heavy:                      # đọc bản sao trên Postgres: không làm ở lượt ngắn (tính băng thông)
            backup.restore_customer_manual()
        try:
            from . import workflow
            workflow.ingest()          # đơn mới → phiếu Xử lý đơn hàng (chỉ khi quản lý đã bật tự tạo phiếu)
        except Exception:
            log.exception("workflow ingest failed")
        try:
            from . import debt_remind
            debt_remind.run(auto=True)  # khách nợ quá hạn → việc "Nhắc công nợ" của người phụ trách (sau khi gán sale; bản thử bỏ qua)
        except Exception:
            log.exception("debt remind failed")
        try:
            from . import debt_score    # chấm công nợ: đợt hết ân hạn → bản NHÁP (đợt lỡ làm bù), nháp tính lại theo số mới (bản thử bỏ qua)
            debt_score.tick(auto=True, sync_at=started.isoformat(timespec="seconds"))
        except Exception:
            log.exception("debt score failed")

        db.set_meta("last_sync", started.isoformat(timespec="seconds"))
        msg = "OK" if heavy else "OK · lượt nhanh (hàng hoá – tồn kho, sổ quỹ, Base 30 phút / lần)"
        ok = 1
        if heavy:
            _heavy_at[0] = t_start
        try:
            from . import backup
            backup.snapshot_db(force=bool(full))
        except Exception:
            log.exception("snapshot after sync failed")
    except Exception as e:  # noqa
        log.exception("sync failed")
        msg = f"{type(e).__name__}: {e}"
        ok = 0
        state["last_error"] = msg
    finally:
        with db.cursor() as con:
            con.execute("INSERT INTO sync_log(started,finished,ok,message,customers,products,invoices,orders) VALUES(?,?,?,?,?,?,?,?)",
                        (started.isoformat(timespec="seconds"), work.now_s().isoformat(timespec="seconds"), ok, msg,
                         counts["customers"], counts["products"], counts["invoices"], counts["orders"]))
            con.execute("DELETE FROM sync_log WHERE id <= (SELECT MAX(id) FROM sync_log) - 3000")   # đồng bộ 5 phút / lần: giữ ~10 ngày gần nhất
        state.update(running=False, progress="")
        _lock.release()
    try:
        fp = _fingerprint()
    except Exception:
        fp = None
    fresh = fp is None or fp != _last_fp[0]
    _last_fp[0] = fp
    try:
        from . import live
        live.emit("kiot", data=dict(counts, fresh=fresh))
    except Exception:
        pass
    return {"ok": bool(ok), "message": msg, **counts}


_fast_k = [None]


def sync_recent():
    """Đồng bộ nhanh cho Quy trình: chỉ hoá đơn + đơn đặt vừa tạo / sửa trên KiotViet (chỉ đọc), rồi tạo / cập nhật phiếu.
    Bỏ qua khi đang đồng bộ đầy đủ hoặc chưa đồng bộ lần đầu. Không đổi last_sync (lần đồng bộ đầy đủ vẫn lấy đủ khách, hàng…)."""
    if not _lock.acquire(blocking=False):
        return None
    try:
        last = max(db.get_meta("wf_fast_from") or "", db.get_meta("last_sync") or "")
        if not last:
            return None
        started = work.now_s()
        k = _fast_k[0] = _fast_k[0] or KiotClient()          # giữ một client để dùng lại token
        frm = _fmt_kiot(datetime.fromisoformat(last) - timedelta(minutes=FAST_LOOKBACK_MIN))
        n = _sync_invoices(k, last_modified_from=frm) + _sync_orders(k, last_modified_from=frm)   # tải từng lô rồi mới ghi
        from . import workflow
        workflow.ingest()
        db.set_meta("wf_fast_from", started.isoformat(timespec="seconds"))
        return n
    finally:
        _lock.release()


def _chunks(items, n=300):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def _month_windows(days):
    """Cửa sổ từng tháng (giờ VN như KiotViet) từ `days` ngày trước tới tháng hiện tại."""
    now = work.now_s()
    start = (now - timedelta(days=days)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    out = []
    cur = start
    while cur <= now:
        nxt = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
        out.append((_fmt_kiot(cur), _fmt_kiot(nxt - timedelta(seconds=1))))
        cur = nxt
    return out


def _dl_info(dl):
    """Người nhận, SĐT, địa chỉ, đối tác giao hàng, khối lượng (gam) trên hoá đơn / đơn đặt (invoiceDelivery / orderDelivery)."""
    addr = ", ".join(x.strip() for x in (dl.get("address"), dl.get("wardName"), dl.get("locationName")) if x and str(x).strip())
    pd = dl.get("partnerDelivery") or {}
    partner = pd.get("name") or pd.get("code") or dl.get("partnerDeliveryName") or ("Đối tác giao hàng" if dl.get("partnerDeliveryId") else "")
    return ((dl.get("receiver") or "")[:200] or None, (dl.get("contactNumber") or "")[:100] or None, addr[:1000] or None,
            partner[:200] or None, dl.get("weight") or None)


def _sync_invoices(k, **kw):
    n = 0
    con = db.connect()
    def put(v):
        dl = v.get("invoiceDelivery") or {}
        con.execute("""INSERT OR REPLACE INTO invoices(id,code,purchase_date,branch_id,branch_name,sold_by_id,sold_by_name,
            customer_id,customer_code,customer_name,order_code,total,total_payment,discount,status,status_value,using_cod,
            created_date,modified_date,delivery_status,delivery_status_value,delivery_code,raw,description,
            delivery_receiver,delivery_phone,delivery_address,delivery_partner,delivery_weight)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (v["id"], v.get("code"), _d(v.get("purchaseDate")), v.get("branchId"), v.get("branchName"),
                     v.get("soldById"), v.get("soldByName"), v.get("customerId"), v.get("customerCode"), v.get("customerName"),
                     v.get("orderCode"), _m(v.get("total")), _m(v.get("totalPayment")), _m(v.get("discount")), v.get("status"),
                     v.get("statusValue"), 1 if v.get("usingCod") else 0, _d(v.get("createdDate")), _d(v.get("modifiedDate")),
                     dl.get("status"), dl.get("statusValue"), dl.get("deliveryCode"), None, (v.get("description") or "")[:1000] or None,
                     *_dl_info(dl)))
        con.execute("DELETE FROM invoice_details WHERE invoice_id=?", (v["id"],))
        net = sum(_m(d.get("subTotal")) or 0 for d in (v.get("invoiceDetails") or []))
        con.execute("UPDATE invoices SET net_total=? WHERE id=?", (net if v.get("invoiceDetails") else _m(v.get("total")), v["id"]))
        for i, d in enumerate(v.get("invoiceDetails") or []):
            con.execute("""INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,category_name,
                quantity,price,discount,sub_total,trade_mark) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (v["id"], i, d.get("productId"), d.get("productCode"), d.get("productName"), d.get("categoryName"),
                         d.get("quantity"), _m(d.get("price")), _m(d.get("discount")), _m(d.get("subTotal")),
                         d.get("tradeMarkName")))

    def flush(buf):
        # ghi cả lô trong một giao dịch ngắn; lúc tải từ KiotViet không giữ khoá ghi nên người dùng lưu không phải chờ
        for x in buf:
            put(x)
        con.commit()
        buf.clear()

    try:
        buf = []
        for v in k.invoices(**kw):
            n += 1
            buf.append(v)
            if len(buf) >= 200:
                flush(buf)
                state["progress"] = state["progress"].split(" (")[0] + f" ({n})"
        flush(buf)
    finally:
        con.close()
    return n


def _sync_cashflow(k, days=40):
    """Phiếu thu / chi của khách hàng trên sổ quỹ. Lần đầu tải 120 ngày, sau đó mỗi lần tải lại `days` ngày gần nhất (lượt đủ 40 ngày:
    phiếu có thể bị sửa / huỷ sau khi lập; lượt nhanh 2 ngày) và thay toàn bộ phiếu trong khoảng đó. seen_at = lúc CRM thấy phiếu lần
    đầu (giờ VN), giữ nguyên khi tải lại; lần tải đầu để trống — Chấm công nợ dùng để nhận ra phiếu thu lập lùi ngày (sau khi hết ân hạn)."""
    first = db.get_meta("cashflow_filled") != "1"
    today = work.today()                    # ngày VN: 0h–7h giờ VN ngày máy (UTC) vẫn là hôm qua
    start = (today - timedelta(days=120 if first else days)).isoformat()
    end = (today + timedelta(days=1)).isoformat()
    got = [v for v in k.cashflow(start, end) if v.get("partnerType") == "C" and v.get("partnerId")]   # tải xong rồi mới mở giao dịch ghi
    now = None if first else work.now().strftime("%Y-%m-%d %H:%M:%S")
    with db.cursor() as con:
        seen = {}
        ids = [v["id"] for v in got]
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            seen.update((r["id"], r["seen_at"]) for r in con.execute(
                f"SELECT id, seen_at FROM cashflow WHERE id IN ({','.join('?' * len(part))})", tuple(part)))
        rows = [(v["id"], v.get("code"), _d(v.get("transDate")), _m(v.get("amount")), v.get("partnerId"), v.get("method"),
                 v.get("cashGroup"), v.get("status"), v.get("statusValue"), seen[v["id"]] if v["id"] in seen else now) for v in got]
        con.execute("DELETE FROM cashflow WHERE trans_date >= ?", (start,))
        con.executemany("""INSERT OR REPLACE INTO cashflow(id,code,trans_date,amount,partner_id,method,cash_group,status,status_value,seen_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?)""", rows)
    db.set_meta("cashflow_filled", "1")
    return len(rows)


def _sync_cashbook(k):
    """Sổ quỹ đầy đủ: mọi phiếu thu / chi (khách, nhà cung cấp, nhân viên, đối tác giao hàng, khác) để số trên CRM khớp
    màn Sổ quỹ của KiotViet. Tải riêng, không đụng bảng cashflow (công nợ khách). Lần đầu 120 ngày, sau đó 40 ngày gần nhất."""
    first = db.get_meta("cashbook_filled") != "1"
    today = work.today()
    start = (today - timedelta(days=120 if first else 40)).isoformat()
    end = (today + timedelta(days=1)).isoformat()
    try:
        items = list(k.cashflow(start, end, partner_type=None, extra={"includeAccount": "true", "includeBranch": "true", "includeUser": "true"}))
    except Exception:
        log.warning("cashbook: tải kèm chi nhánh / người lập không được, tải lại dạng gọn")
        items = list(k.cashflow(start, end, partner_type=None))
    def name(x):
        return x.get("name") or x.get("givenName") or x.get("userName") if isinstance(x, dict) else x
    rows = []
    for v in items:
        grp = v.get("cashGroup") or v.get("cashFlowGroupName") or name(v.get("cashFlowGroup"))
        rows.append((v["id"], v.get("code"), _d(v.get("transDate")), _m(v.get("amount")), v.get("partnerType"), v.get("partnerId"),
                     v.get("partnerName"), v.get("method"), grp, v.get("description"), v.get("branchId"),
                     name(v.get("user")) or v.get("userName") or v.get("createdByName"),
                     None if v.get("usedForFinancialReporting") is None else int(bool(v.get("usedForFinancialReporting"))),
                     v.get("status"), v.get("statusValue"), json.dumps(v, ensure_ascii=False)))
    if not rows and not first:
        return 0                                  # KiotViet trả rỗng bất thường: giữ số cũ, không xoá
    with db.cursor() as con:
        con.execute("DELETE FROM cashbook WHERE trans_date >= ?", (start,))
        con.executemany("""INSERT OR REPLACE INTO cashbook(id,code,trans_date,amount,partner_type,partner_id,partner_name,method,cash_group,
                           description,branch_id,user_name,for_report,status,status_value,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    db.set_meta("cashbook_filled", "1")
    db.set_meta("cashbook_at", work.now_s().isoformat(timespec="seconds"))   # giờ VN
    return len(rows)


def _sync_returns(k, **kw):
    n = 0
    con = db.connect()
    def put(v):
        con.execute("""INSERT OR REPLACE INTO returns(id,code,return_date,invoice_id,branch_id,customer_id,customer_code,
            customer_name,sold_by_name,total,return_fee,status,status_value,description,created_date)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (v["id"], v.get("code"), _d(v.get("returnDate")), v.get("invoiceId"), v.get("branchId"),
                     v.get("customerId"), v.get("customerCode"), v.get("customerName"), v.get("soldByName"),
                     _m(v.get("returnTotal")), _m(v.get("returnFee")), v.get("status"), v.get("statusValue"),
                     v.get("description"), _d(v.get("createdDate"))))
        con.execute("DELETE FROM return_details WHERE return_id=?", (v["id"],))
        for i, d in enumerate(v.get("returnDetails") or []):
            con.execute("""INSERT INTO return_details(return_id,line,product_id,product_code,product_name,
                quantity,price,sub_total,trade_mark) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (v["id"], i, d.get("productId"), d.get("productCode"), d.get("productName"),
                         d.get("quantity"), _m(d.get("price")),
                         _m((d.get("price") or 0) * (d.get("quantity") or 0)), d.get("tradeMarkName")))

    def flush(buf):
        # ghi cả lô trong một giao dịch ngắn; lúc tải từ KiotViet không giữ khoá ghi nên người dùng lưu không phải chờ
        for x in buf:
            put(x)
        con.commit()
        buf.clear()

    try:
        buf = []
        for v in k.returns(**kw):
            n += 1
            buf.append(v)
            if len(buf) >= 200:
                flush(buf)
                state["progress"] = state["progress"].split(" (")[0] + f" ({n})"
        flush(buf)
    finally:
        con.close()
    return n


def _sync_orders(k, **kw):
    n = 0
    con = db.connect()
    def put(o):
        dl = o.get("orderDelivery") or {}
        sc = o.get("saleChannel")
        con.execute("""INSERT OR REPLACE INTO orders(id,code,purchase_date,branch_id,branch_name,sold_by_id,sold_by_name,
            customer_id,customer_code,customer_name,total,total_payment,status,status_value,sale_channel,created_date,
            modified_date,delivery_status,delivery_status_value,raw,description,delivery_receiver,delivery_phone,delivery_address,
            delivery_partner,delivery_weight,delivery_code)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (o["id"], o.get("code"), _d(o.get("purchaseDate")), o.get("branchId"), o.get("branchName"),
                     o.get("soldById"), o.get("soldByName"), o.get("customerId"), o.get("customerCode"), o.get("customerName"),
                     _m(o.get("total")), _m(o.get("totalPayment")), o.get("status"), o.get("statusValue"),
                     sc.get("name") if isinstance(sc, dict) else o.get("saleChannelName"),
                     _d(o.get("createdDate")), _d(o.get("modifiedDate")), dl.get("status"), dl.get("statusValue"), None,
                     (o.get("description") or "")[:1000] or None, *_dl_info(dl), dl.get("deliveryCode")))

    def flush(buf):
        # ghi cả lô trong một giao dịch ngắn; lúc tải từ KiotViet không giữ khoá ghi nên người dùng lưu không phải chờ
        for x in buf:
            put(x)
        con.commit()
        buf.clear()

    try:
        buf = []
        for o in k.orders(**kw):
            n += 1
            buf.append(o)
            if len(buf) >= 200:
                flush(buf)
                state["progress"] = state["progress"].split(" (")[0] + f" ({n})"
        flush(buf)
    finally:
        con.close()
    return n


def fill_sale_from_invoices():
    """Khách chưa có sale (từ KiotViet) -> lấy nhân viên bán nhiều hoá đơn nhất cho khách đó."""
    with db.cursor() as con:
        con.execute("""
            UPDATE customers SET sale_name = (
                SELECT sold_by_name FROM invoices i WHERE i.customer_id = customers.id AND sold_by_name IS NOT NULL
                  AND i.status = 1
                GROUP BY sold_by_name ORDER BY COUNT(*) DESC, MAX(purchase_date) DESC LIMIT 1)
            WHERE (sale_name IS NULL OR sale_name = '')""")


def unknown_suffixes(limit=40):
    """Đuôi tên xuất hiện trên tên khách nhưng CRM chưa nhận ra là sale nào."""
    ctx = build_context()
    agg = {}
    for r in db.rows("""SELECT c.id, c.name, COALESCE((SELECT SUM(i.total) FROM invoices i
                        WHERE i.customer_id=c.id AND i.status=1 AND i.purchase_date >= date('now','-365 days')),0) rev
                        FROM customers c WHERE c.is_active=1 AND (c.sale_name IS NULL OR c.sale_name='')
                          AND (c.sale_manual IS NULL OR c.sale_manual='')"""):
        alias, _ = split_name(r["name"])
        if not alias:
            continue
        a = agg.setdefault(alias, {"alias": alias, "customers": 0, "revenue": 0.0, "sample": r["name"]})
        a["customers"] += 1
        a["revenue"] += r["rev"] or 0
    out = sorted(agg.values(), key=lambda x: (-x["revenue"], -x["customers"]))
    return out[:limit]


def reapply_async():
    """Chạy nền việc tính lại sale (mất vài chục giây với ~10.000 khách)."""
    if state.get("running"):
        state["reapply_pending"] = True
        return "pending"
    if state.get("reapplying"):
        return "running"

    def run():
        state["reapplying"] = True
        state["progress"] = "Đang tính lại sale phụ trách"
        try:
            reapply_sales()
        except Exception:
            log.exception("reapply failed")
        finally:
            state["reapplying"] = False
            state["progress"] = ""

    threading.Thread(target=run, daemon=True).start()
    return "started"


def verify_and_repair(full_history=True):
    """Đối chiếu số hoá đơn / trả hàng với KiotViet theo từng tháng, tháng nào thiếu thì tải lại.

    (Đơn đặt hàng không kiểm được vì API KiotViet bỏ qua bộ lọc ngày ở endpoint này.)
    """
    k = KiotClient()
    report = []
    days = config.SYNC_HISTORY_DAYS if full_history else 90
    for wf, wt in _month_windows(days):
        ym = wf[:7]
        state["progress"] = f"Kiểm tra tháng {ym}"
        checks = [
            ("invoices", "invoices", {"fromPurchaseDate": wf, "toPurchaseDate": wt},
             "SELECT COUNT(*) n FROM invoices WHERE purchase_date BETWEEN ? AND ?", _sync_invoices),
            ("returns", "returns", {"fromReturnDate": wf, "toReturnDate": wt},
             "SELECT COUNT(*) n FROM returns WHERE return_date BETWEEN ? AND ?", _sync_returns),
        ]
        for name, path, params, sql, fn in checks:
            try:
                remote = k.count(path, params)
            except Exception:
                log.exception("count %s %s", path, ym)
                continue
            local = db.one(sql, (wf[:10], wt[:10] + " 23:59:59"))["n"]
            if remote is not None and local < remote:
                state["progress"] = f"Vá {name} tháng {ym} ({local}/{remote})"
                if name == "returns":
                    fn(k, from_date=wf, to_date=wt)
                else:
                    fn(k, from_date=wf, to_date=wt)
                after = db.one(sql, (wf[:10], wt[:10] + " 23:59:59"))["n"]
                report.append({"ym": ym, "loai": name, "truoc": local, "kiot": remote, "sau": after})
    db.set_meta("last_verify", work.now_s().isoformat(timespec="seconds"))
    return report


def reapply_sales():
    """Tính lại sale_name cho toàn bộ khách từ dữ liệu đã lưu (sau khi đồng bộ / đổi bí danh)."""
    if state.get("running") and not state.get("_in_sync"):
        state["reapply_pending"] = True   # đang đồng bộ -> để cuối kỳ đồng bộ tự làm
        return
    ctx = build_context()
    rows = db.rows("SELECT id, raw, sale_name, sale_manual FROM customers")
    todo, moves = [], []                        # tính trước, chỉ ghi những khách đổi sale — không giữ khoá ghi lúc tính
    for r in rows:
        try:
            c = json.loads(r["raw"] or "{}")
        except Exception:
            c = {}
        new = resolve_sale(c, ctx)
        if (new or None) != (r["sale_name"] or None):
            todo.append((new, r["id"]))
            if not (r["sale_manual"] or "").strip():          # khách gán tay trên CRM: sale hiệu lực không đổi
                moves.append((r["id"], r["sale_name"], new))
    for part in _chunks(todo, 500):
        with db.cursor() as con:
            con.executemany("UPDATE customers SET sale_name=? WHERE id=?", part)
    try:
        log_sale_moves(moves, "kiot")
    except Exception:
        log.exception("ghi lịch sử đổi sale")
    if sale_source() not in ("name", "group", "manual"):
        fill_sale_from_invoices()
    drop_inactive_sales()


SALE_LOG_MAX = 300        # quá số này trong một lần là đổi hàng loạt (đổi bí danh / cách gán sale), không phải chia khách


def log_sale_moves(moves, src, by=""):
    """Ghi khách đổi sale phụ trách [(id khách, sale cũ, sale mới)] vào cust_sale_log (trang Chia khách lấy ngày nhận khách).
    Bỏ qua khách mới (chưa có sale), khách về "(Chưa gán)" và tên chỉ đổi do gộp tên sale trong Cài đặt."""
    try:
        ren = {k.strip(): (v or "").strip() for k, v in json.loads(db.get_meta("sale_map") or "{}").items()}
    except ValueError:
        ren = {}
    def canon(n):                               # tên đã gộp sang tên khác thì tính theo tên mới; tên đã bỏ thành rỗng
        n = (n or "").strip()
        return ren[n] if n in ren else n
    out = []
    for cid, old, new in moves:
        o, n = canon(old), canon(new)
        if o and n and o != n and "(Chưa gán)" not in (o, n):
            out.append((cid, o, n))
    if not out or len(out) > SALE_LOG_MAX:
        return 0
    from . import work
    at = work.now().strftime("%Y-%m-%d %H:%M:%S")
    with db.cursor() as con:
        con.executemany("INSERT INTO cust_sale_log(customer_id,old_sale,new_sale,at,by,src) VALUES(?,?,?,?,?,?)",
                        [(cid, o, n, at, by, src) for cid, o, n in out])
    return len(out)


INACTIVE_DAYS = 45


def active_sales(days=INACTIVE_DAYS):
    """Tên sale còn hoạt động trong `days` ngày gần đây: có khách của mình mua hàng, tự đứng bán hoá đơn,
    hoặc có khách mới tạo. Tên gắn với tài khoản đăng nhập CRM và tên đang xếp team luôn được giữ."""
    since = (work.today() - timedelta(days=days)).isoformat()
    sale = "COALESCE(NULLIF(c.sale_manual,''), NULLIF(c.sale_name,''))"
    names = {r["s"] for r in db.rows(f"""SELECT DISTINCT {sale} s FROM customers c WHERE {sale} IS NOT NULL AND (
        c.created_date >= ? OR EXISTS (SELECT 1 FROM invoices i WHERE i.customer_id=c.id AND i.status=1 AND i.purchase_date >= ?))""",
                                     (since, since))}
    names |= {r["s"] for r in db.rows("SELECT DISTINCT sold_by_name s FROM invoices WHERE status=1 AND purchase_date >= ? AND sold_by_name IS NOT NULL", (since,))}
    names |= {r["s"] for r in db.rows("SELECT sale_name s FROM crm_users WHERE sale_name IS NOT NULL AND sale_name<>'' AND COALESCE(active,1)=1")}
    names |= {r["s"] for r in db.rows("SELECT sale s FROM teams WHERE sale IS NOT NULL")}
    return names


def drop_inactive_sales():
    """Sale không phát sinh hoạt động trong 45 ngày thì bỏ khỏi CRM: khách của họ chuyển về "(Chưa gán)"
    (dữ liệu khách và hoá đơn giữ nguyên). Khi tên đó có hoạt động trở lại, lần đồng bộ sau tự hiện lại."""
    # tên sale quản trị muốn gộp hẳn sang tên khác hoặc bỏ (tên mới rỗng = chuyển khách về "(Chưa gán)")
    try:
        ren = json.loads(db.get_meta("sale_map") or "{}")
    except ValueError:
        ren = {}
    with db.cursor() as con:
        for old_name, new_name in ren.items():
            for col in ("sale_name", "sale_manual"):
                # so tên đã bỏ khoảng trắng thừa: KiotViet có tên dạng "NVKD HƯỜNG " (dư dấu cách cuối)
                con.execute(f"UPDATE customers SET {col}=? WHERE TRIM({col})=?", ((new_name or "").strip() or None, old_name.strip()))
    # tên được gộp sang tên khác: đổi luôn ở tài khoản, team, chỉ tiêu KPI, việc, khách tiềm năng, chăm sóc khách
    with db.cursor() as con:
        for old_name, new_name in ren.items():
            old, new = old_name.strip(), (new_name or "").strip()
            if not old or not new or old == new:
                continue
            for tbl, col in (("crm_users", "sale_name"), ("tasks", "assigned_to"), ("leads", "sale"), ("cust_profiles", "sale"),
                             ("care_members", "sale"), ("care_fb", "sale"), ("lead_data", "sale")):
                try:
                    con.execute(f"UPDATE {tbl} SET {col}=? WHERE TRIM({col})=?", (new, old))
                except Exception:
                    log.exception("đổi tên sale ở %s", tbl)
            for tbl in ("teams", "kpi_targets"):          # có khoá chính theo tên: trùng thì giữ dòng của tên mới
                try:
                    con.execute(f"UPDATE OR IGNORE {tbl} SET sale=? WHERE TRIM(sale)=?", (new, old))
                    con.execute(f"DELETE FROM {tbl} WHERE TRIM(sale)=?", (old,))
                except Exception:
                    log.exception("đổi tên sale ở %s", tbl)
    gone = {k.strip() for k, v in ren.items() if not (v or "").strip()}
    keep = {k for k in active_sales() if (k or "").strip() not in gone}
    if not keep:
        return 0
    with db.cursor() as con:
        cur = con.execute(f"""UPDATE customers SET sale_name=NULL WHERE sale_name IS NOT NULL AND sale_name<>''
                              AND sale_name NOT IN ({','.join('?' * len(keep))})""", tuple(keep))
        n = cur.rowcount
        con.execute(f"""UPDATE customers SET sale_manual=NULL WHERE sale_manual IS NOT NULL AND sale_manual<>''
                        AND sale_manual NOT IN ({','.join('?' * len(keep))})""", tuple(keep))
    if n:
        log.info("bỏ sale không hoạt động: %d khách chuyển về (Chưa gán)", n)
    return n


# ---------------------------------------------------------------------------
def start_scheduler():
    def do_work():
        try:                                        # việc từ Google Sheet giao việc: tự lấy về dù không ai mở trang
            from . import work
            work.gen_recurring()                    # việc định kỳ: đến ngày là tự giao, không cần ai mở trang
            work.autosync()                         # tự giới hạn 30 phút / phòng
        except Exception:
            log.exception("work sheet sync failed")
        try:                                        # luật hàng tặng: tự đọc lại file chính sách bán hàng (auto_min phút, 7h–21h, luồng nền)
            from . import gift_rules
            gift_rules.autosync()
        except Exception:
            log.exception("gift rules autosync failed")

    def loop():
        time.sleep(5)
        try:                                        # nhắc công nợ theo số đang có ngay lúc khởi động (không chờ KiotViet trả lời)
            from . import debt_remind
            debt_remind.run(auto=True)
        except Exception:
            log.exception("debt remind failed")
        last_work = None
        while True:
            t0 = time.monotonic()
            try:
                if config.KIOT_CLIENT_ID and config.KIOT_CLIENT_SECRET:
                    sync_all(light=interval() < HEAVY_EVERY_MIN)
            except Exception:
                log.exception("scheduled sync failed")
            end = time.monotonic()
            # chờ tới lượt sau: đọc lại chu kỳ mỗi 20 giây (đổi ở Cài đặt là có hiệu lực ngay), lượt sau cách lượt trước xong ít nhất 1 phút;
            # việc định kỳ / việc giao từ sheet chạy riêng mỗi 5 phút, không phụ thuộc chu kỳ KiotViet
            while True:
                if last_work is None or time.monotonic() - last_work >= WORK_EVERY_SEC:
                    last_work = time.monotonic()
                    do_work()
                if time.monotonic() - t0 >= interval() * 60 and time.monotonic() - end >= 60:
                    break
                time.sleep(20)

    def fast():
        time.sleep(90)
        while True:
            wait = 10
            try:                                    # nhắc check-in OKR trong app (thứ Sáu 16h / hạn thứ Bảy 10h, mỗi KR một lần mỗi mốc)
                from . import okr
                okr.remind()
            except Exception:
                log.exception("okr remind failed")
            from . import kpi_score
            kpi_score.tick()                        # chốt số khách đang nợ / quá hạn cho KPI công nợ (mỗi giờ một lần)
            try:
                from . import workflow
                if config.KIOT_CLIENT_ID and config.KIOT_CLIENT_SECRET and workflow.auto_on():
                    sync_recent()
                    wait = max(1, config.WF_SYNC_MIN) if 7 <= workflow._now().hour < 22 else 10   # ngoài giờ: 10 phút / lần
            except Exception:
                log.exception("workflow fast sync failed")
            time.sleep(wait * 60)

    t = threading.Thread(target=loop, daemon=True, name="kiot-sync")
    t.start()
    threading.Thread(target=fast, daemon=True, name="wf-fast-sync").start()
    return t
