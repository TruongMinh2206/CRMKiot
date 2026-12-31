import hashlib
import hmac
import json
import re
import secrets
from fastapi import Request, HTTPException
from itsdangerous import URLSafeSerializer, BadSignature
from . import config

signer = URLSafeSerializer(config.SECRET_KEY, salt="session")
COOKIE = "crm_session"

# ---------------------------------------------------------------------------
# Nhóm quyền: mỗi nhóm có danh sách trang được xem, phạm vi dữ liệu theo sale và quyền thao tác.
# Quản trị chỉnh trong Cài đặt → Phân quyền. Quyền đọc lại từ DB mỗi lần gọi API, nên đổi quyền /
# khoá tài khoản có hiệu lực ngay, không phải chờ người dùng đăng nhập lại.
# ---------------------------------------------------------------------------
PAGES = ["overview", "top10", "board", "tasks", "kpi", "campaign", "banner", "pos", "events", "launch", "leads", "newdata", "sales", "trend", "customers", "prices",
         "debts", "products", "gifts", "vat", "pack", "journey", "birthdays", "workflow", "training", "dangbai", "zalo", "settings"]          # khớp PAGES ở giao diện; "settings" chỉ Quản trị
PERMS = {"manage": "Quản lý dữ liệu: đặt KPI, gán sale, xếp team, khách sếp, sửa thưởng chiến dịch",
         "event_edit": "Điều phối sự kiện: tạo / sửa, chuyển bước, ngân sách, cổng duyệt",
         "task_all": "Xem việc của mọi người (không tích: chỉ thấy việc của mình, trưởng nhóm thấy cả team)",
         "work_assign": "Giao việc nội bộ cho người khác (trong phòng mình; có quyền xem việc mọi người thì giao cho mọi phòng)",
         "work_manage": "Quản lý giao việc: xem việc, duyệt việc, việc định kỳ và KPI của cả phòng mình",
         "kpi_all": "Xem KPI mọi phòng ban: KPI năng suất, KPI chỉ tiêu, tổng quan công việc toàn công ty (chỉ xem, không duyệt / sửa việc phòng khác)",
         "kpi_goal_all": "Đặt chỉ tiêu KPI mọi phòng ban: xem tab KPI chỉ tiêu và thêm / sửa / xoá / chép chỉ tiêu của mọi phòng (không duyệt việc, không điền kết quả tuần thay, không khoá tháng)",
         "cashbook_all": "Xem sổ quỹ đầy đủ mọi phiếu thu / chi (không tích: người quản lý dữ liệu chỉ thấy phiếu của khách)",
         "wf_manage": "Quản lý quy trình: xem mọi phiếu, chuyển / giao hộ, sửa các bước, lấy đơn KiotViet",
         "rq_manage": "Quản lý đề xuất: xem mọi đề xuất, rút lại hộ, cài nhóm đề xuất (ô nhập, người duyệt)",
         "wf_view_team": "Quy trình: xem phiếu và báo cáo của team mình",
         "wf_view_dept": "Quy trình: xem phiếu và báo cáo của phòng mình",
         "wf_view_all": "Quy trình: xem phiếu và báo cáo toàn công ty",
         "wf_ba": "Quy trình: thiết kế quy trình được giao, tạo quy trình mới, xử lý đề nghị",
         "wf_ba_all": "Quy trình: thiết kế mọi quy trình, tạo quy trình mới, xử lý đề nghị",
         "lesson_view_team": "Bài Học: xem bài gửi của team mình",
         "lesson_view_dept": "Bài Học: xem bài gửi của phòng mình",
         "lesson_view_all": "Bài Học: xem bài gửi toàn công ty",
         "lesson_round_dept": "Bài Học: tạo đợt cho phòng mình",
         "lesson_round_all": "Bài Học: tạo đợt cho mọi phòng",
         "lesson_review": "Bài Học: xét từng ý của những bài được xem",
         "lesson_manage": "Bài Học, trọn gói phòng mình: xem bài, tạo đợt và xét bài",
         "lesson_all": "Bài Học, trọn gói mọi phòng: xem bài, tạo đợt và xét bài",
         "training_manage": "Đào tạo: tạo khoá học, đăng / sửa / xoá tài liệu",
         "data_assign": "Data khách mới: chia data cho team / sale, sửa xoá mọi data",
         "launch_edit": "Ra mắt sản phẩm: tạo lần ra mắt, sửa khung mẫu và cài đặt vai, sửa mọi lần ra mắt (không tích: người điều phối / người tạo sửa lần của mình)",
         "export": "Xuất Excel",
         "sync": "Đồng bộ và kiểm tra dữ liệu KiotViet"}
# Quy trình và Bài Học: bảng Phân quyền chỉ có hai ô chọn, mỗi mức là một gói các quyền ở trên (máy chủ vẫn kiểm theo từng quyền).
# Nhóm đang có bộ quyền không khớp gói nào thì hiện "Giữ như đang đặt" (LEVEL_KEEP), không tự đổi. {khoá: (tên, ghi chú, [(mã mức, chữ hiện, quyền)])}
LEVELS = {
    "wf": ("Quy trình", "ai cũng thấy phiếu mình tạo hoặc được giao",
           [("none", "Không vào", ()), ("work", "Làm việc được giao", ()), ("dept", "Xem phiếu phòng mình", ("wf_view_dept",)),
            ("design", "Thiết kế quy trình", ("wf_ba_all",)), ("manage", "Quản lý toàn bộ", ("wf_manage",))]),
    "ls": ("Bài Học", "quản lý gồm xem bài, duyệt, từ chối và tạo đợt",
           [("give", "Góp bài", ()), ("dept", "Quản lý phòng mình", ("lesson_manage",)), ("all", "Quản lý mọi phòng", ("lesson_all",))])}
LEVEL_KEEP = "keep"
LEVEL_PERMS = {"wf": {p for p in PERMS if p.startswith("wf_")}, "ls": {p for p in PERMS if p.startswith("lesson_")}}
WF_ACCESS = "wf_access"     # khoá meta: "on" = ô Quy trình ở Phân quyền có hiệu lực; khác = cách cũ, tài khoản nào cũng vào được Quy trình
SCOPES = {"all": "Tất cả", "team": "Team của mình", "own": "Chỉ của mình"}
_ALL = [p for p in PAGES if p not in ("settings", "pack", "vat")]     # trang Kho: kho, leader kho, BGĐ; Đối chiếu VAT: kế toán, BGĐ
DEFAULT_ROLES = [   # (mã, tên, trang, phạm vi dữ liệu, quyền thao tác)
    ("admin", "Quản trị", PAGES, "all", list(PERMS)),
    ("bgd", "Ban giám đốc", _ALL + ["pack", "vat"], "all", ["manage", "event_edit", "export", "task_all", "work_assign", "cashbook_all", "lesson_all", "training_manage",
                                                    "data_assign", "launch_edit"]),
    # Kế toán: không có trang Zalo sale (nội dung tin nhắn khách — chỉ sale / trưởng nhóm / quản lý, BGĐ); KPI Trả lời KH vẫn ở trang KPI
    ("accountant", "Kế toán", [p for p in _ALL if p != "zalo"] + ["vat"], "all", ["manage", "event_edit", "export", "sync", "data_assign"]),
    ("lead", "Trưởng nhóm sale", _ALL, "team", ["event_edit", "export"]),
    ("sale", "Sale", _ALL, "own", ["export"]),
    ("mkt", "Marketing", ["events", "banner", "workflow", "training", "dangbai", "newdata", "launch"], "all", ["export"]),
    ("kho", "Kho / Thu mua", ["events", "products", "pack", "journey", "workflow", "training", "newdata", "launch"], "all", ["export"]),
    ("hcns", "Hành chính – Nhân sự", ["events", "workflow", "training", "newdata", "launch"], "all", ["export"]),
    ("head", "Trưởng phòng", ["events", "workflow", "training", "newdata", "launch"], "all", ["work_assign", "work_manage", "export", "lesson_manage"]),
    ("leader_kho", "Leader Kho", ["events", "products", "pack", "journey", "workflow", "training", "newdata", "launch"], "all", ["work_assign", "work_manage", "export"]),   # duyệt việc phòng Kho
]
ROLE_DEPT = {"admin": "BGD", "bgd": "BGD", "accountant": "KT", "lead": "SALE", "sale": "SALE", "mkt": "MKT", "kho": "KHO", "leader_kho": "KHO", "hcns": "HCNS"}
# API → trang dùng nó; người không có trang nào trong danh sách bị chặn (403). API dùng chung (sale, trạng thái) không chặn; API khách xem pages_for.
API_PAGES = (("/api/training", "training"), ("/api/dangbai", "dangbai"), ("/api/zalo", "zalo"), ("/api/overview", "overview"), ("/api/alerts", "overview"), ("/api/dash", "overview"), ("/api/report/sales", "overview sales"), ("/api/report/handover", "sales"),
             ("/api/report/trend", "trend"), ("/api/report/customers", "customers"),
             ("/api/report/products/exclusive/top", "top10 products"), ("/api/report/products", "products"),
             ("/api/report/journey", "journey"), ("/api/report/birthdays", "birthdays"), ("/api/board", "board"),
             ("/api/tasks", "tasks debts leads customers"), ("/api/kpi", "kpi"), ("/api/campaign", "campaign"), ("/api/pos", "pos"),
             ("/api/events", "events"), ("/api/kho/stock", "pack products"), ("/api/kho/pack", "pack"), ("/api/banner", "banner"), ("/api/todolead", "tasks kpi"), ("/api/todo", "tasks"), ("/api/kpiscore", "kpi"), ("/api/kpitotal", "kpi"), ("/api/prices", "prices"), ("/api/gifts", "gifts"), ("/api/vat", "vat"), ("/api/leads", "leads"), ("/api/care", "leads"), ("/api/leaddata", "newdata"), ("/api/debts", "debts"), ("/api/wf", "workflow"),
             ("/api/launch", "launch"))
EXPORT_PAGES = {"sales": "sales", "trend": "trend", "trend_list": "trend", "customers": "customers", "products": "products",
                "journey": "journey", "campaign": "campaign", "debts": "debts", "board": "board", "birthdays": "birthdays",
                "birthday_gifts": "birthdays", "expiry": "products", "exclusive": "products",
                "campaign_detail": "campaign"}
CUSTOMER_PAGES = ("overview", "sales", "customers", "debts", "leads", "birthdays", "board", "campaign", "pos", "trend", "journey", "kpi")
# Trang không về khách nhưng có ô chọn khách (Chiến dịch banner, Giá riêng: thêm khách giá riêng, Công việc: ＋ Thêm việc): được gọi ô tìm khách
# /api/customers/search, chỉ nhận dòng rút gọn để chọn khách (main.c_search, sees_customers). Khớp CUST_PICK ở giao diện
CUSTOMER_FIND_PAGES = ("banner", "prices", "tasks")
PBKDF2_ROUNDS = 120_000


def _hash(p):
    """Kiểu băm cũ — chỉ còn dùng để nhận mật khẩu tạo trước bản này (tự băm lại khi đăng nhập)."""
    return hashlib.sha256((config.SECRET_KEY + p).encode()).hexdigest()


def hash_pw(p):
    salt = secrets.token_hex(16)
    return f"pbkdf2${PBKDF2_ROUNDS}${salt}${hashlib.pbkdf2_hmac('sha256', p.encode(), salt.encode(), PBKDF2_ROUNDS).hex()}"


def check_pw(p, stored):
    """(đúng mật khẩu?, cần băm lại theo kiểu mới?)"""
    if not stored:
        return False, False
    if stored.startswith("pbkdf2$"):
        _, rounds, salt, h = stored.split("$", 3)
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), int(rounds)).hex(), h), False
    ok = hmac.compare_digest(_hash(p), stored)
    return ok, ok


def env_ver():
    """Đổi ADMIN_PASSWORD trong .env thì mọi phiên của tài khoản quản trị gốc hết hiệu lực."""
    return hashlib.sha256((config.SECRET_KEY + "|" + config.ADMIN_PASSWORD).encode()).hexdigest()[:16]


def seed_roles():
    """Tạo các nhóm quyền mặc định nếu chưa có (không ghi đè chỉnh sửa của quản trị)."""
    from . import db
    with db.cursor() as con:
        for i, (code, name, pages, scope_, perms) in enumerate(DEFAULT_ROLES):
            con.execute("INSERT OR IGNORE INTO roles(code,name,pages,scope,perms,builtin,position) VALUES(?,?,?,?,?,1,?)",
                        (code, name, json.dumps(pages), scope_, json.dumps(perms), i))
        con.execute("UPDATE roles SET pages=?, scope='all', perms=? WHERE code='admin'", (json.dumps(PAGES), json.dumps(list(PERMS))))
        # Một lần: 2 sếp (Ban giám đốc) và trưởng phòng HCNS xem / sửa / giao / duyệt việc của nhân viên ở trang Giao việc.
        if not con.execute("SELECT 1 FROM meta WHERE key='work_roles_v1'").fetchone():
            add = ["task_all", "work_assign", "work_manage"]
            r = con.execute("SELECT perms FROM roles WHERE code='bgd'").fetchone()
            if r:
                cur = json.loads(r["perms"] or "[]")
                con.execute("UPDATE roles SET perms=? WHERE code='bgd'", (json.dumps(cur + [x for x in add if x not in cur]),))
            h = con.execute("SELECT * FROM roles WHERE code='hcns'").fetchone()
            if h and not con.execute("SELECT 1 FROM roles WHERE code='hcns_lead'").fetchone():
                cur = json.loads(h["perms"] or "[]")
                con.execute("INSERT INTO roles(code,name,pages,scope,perms,builtin,position) VALUES('hcns_lead','Trưởng phòng HCNS',?,?,?,0,?)",
                            (h["pages"], h["scope"], json.dumps(cur + [x for x in add[1:] if x not in cur]), (h["position"] or 0)))
                con.execute("UPDATE crm_users SET role='hcns_lead', dept=COALESCE(NULLIF(dept,''),'HCNS') WHERE username='hcns.ngoc' AND role='hcns'")
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('work_roles_v1','1')")
        # Một lần: HCNS và Marketing chỉ còn Công việc, Giao việc & KPI, Sự kiện, Công cụ ngoại vi
        # (ba trang Công việc / Giao việc / Công cụ ai cũng có; bỏ Tổng quan, Bảng doanh số, KPI sale, Thưởng chiến dịch, báo cáo bán hàng).
        if not con.execute("SELECT 1 FROM meta WHERE key='work_roles_v2'").fetchone():
            codes = {"hcns", "hcns_lead", "mkt"}
            codes |= {r["role"] for r in con.execute("""SELECT DISTINCT role FROM crm_users WHERE UPPER(COALESCE(dept,'')) IN ('HCNS','MKT')
                                                        AND role NOT IN ('admin','bgd','accountant','lead','sale','kho')""")}
            for c in codes:
                r = con.execute("SELECT pages FROM roles WHERE code=?", (c,)).fetchone()
                keep = ["workflow"] if r and "workflow" in json.loads(r["pages"] or "[]") else []      # ô Quy trình quản trị đã tích thì giữ
                con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(["events"] + keep), c))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('work_roles_v2','1')")
        # Một lần: trang Công việc (việc chăm sóc khách) chỉ cho sale, trưởng nhóm sale và kế toán; các nhóm khác bỏ trang này.
        if not con.execute("SELECT 1 FROM meta WHERE key='tasks_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles WHERE code NOT IN ('admin','sale','lead','accountant')").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "tasks" in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps([x for x in pg if x != "tasks"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('tasks_page_v1','1')")
        # Một lần: trang Hỗ trợ khách mở cho các nhóm đang xem Thưởng chiến dịch (sale, trưởng nhóm, kế toán, BGĐ…)
        if not con.execute("SELECT 1 FROM meta WHERE key='pos_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "campaign" in pg and "pos" not in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["pos"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('pos_page_v1','1')")
        # Một lần: Hàng tặng (tab trong trang Hàng hoá) cho các nhóm đang xem cả Hàng hoá lẫn Khách hàng (kế toán, BGĐ, trưởng nhóm, sale)
        if not con.execute("SELECT 1 FROM meta WHERE key='gifts_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "products" in pg and "customers" in pg and "gifts" not in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["gifts"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('gifts_page_v1','1')")
        # Một lần: Đối chiếu VAT (tab trong trang Hàng hoá: hàng có / không VAT, MISA ↔ KiotViet) cho kế toán và Ban giám đốc
        if not con.execute("SELECT 1 FROM meta WHERE key='vat_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles WHERE code IN ('accountant','bgd')").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "vat" not in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["vat"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('vat_page_v1','1')")
        # Một lần: Ban giám đốc xem sổ quỹ đầy đủ (kế toán quỹ: quản trị tích quyền này cho nhóm của họ; kế toán khác chỉ thấy phiếu của khách)
        if not con.execute("SELECT 1 FROM meta WHERE key='cashbook_perm_v1'").fetchone():
            r = con.execute("SELECT perms FROM roles WHERE code='bgd'").fetchone()
            if r:
                cur = json.loads(r["perms"] or "[]")
                if "cashbook_all" not in cur:
                    con.execute("UPDATE roles SET perms=? WHERE code='bgd'", (json.dumps(cur + ["cashbook_all"]),))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('cashbook_perm_v1','1')")
        # Một lần: trang Kho (tồn theo kho, quét mã hoá đơn đóng hàng) cho kho, leader kho, Ban giám đốc
        if not con.execute("SELECT 1 FROM meta WHERE key='pack_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles WHERE code IN ('kho','leader_kho','bgd')").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "pack" not in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["pack"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('pack_page_v1','1')")
        # Một lần: trang Chiến dịch banner cho mọi vai trò đang xem khách (sale, trưởng nhóm, BGĐ, kế toán…) và Marketing
        if not con.execute("SELECT 1 FROM meta WHERE key='banner_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "banner" not in pg and (r["code"] == "mkt" or {"campaign", "customers"} & set(pg)):
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["banner"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('banner_page_v1','1')")
        # Một lần: trang Top 10 khách (tách khỏi Tổng quan) cho các vai trò đang xem Tổng quan hoặc Hàng nhanh / chậm
        if not con.execute("SELECT 1 FROM meta WHERE key='top10_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "top10" not in pg and {"overview", "products"} & set(pg):
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["top10"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('top10_page_v1','1')")
        # Một lần: trang Giá riêng (bảng giá nhóm khách + giá riêng từng khách) cho các vai trò đang xem Doanh số KH
        if not con.execute("SELECT 1 FROM meta WHERE key='prices_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "prices" not in pg and "customers" in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["prices"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('prices_page_v1','1')")
        # Một lần: trang Đào tạo (xem + tải tài liệu học) cho mọi nhóm quyền, kể cả nhóm tự tạo; Ban giám đốc được đăng / sửa tài liệu.
        # Quản trị bỏ trang / quyền ở Phân quyền thì khởi động lại không tự thêm lại (dấu training_page_v1, có trong backup.SETTING_KEYS)
        if not con.execute("SELECT 1 FROM meta WHERE key='training_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages, perms FROM roles WHERE code<>'admin'").fetchall():
                pg, pm = json.loads(r["pages"] or "[]"), json.loads(r["perms"] or "[]")
                if "training" not in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["training"]), r["code"]))
                if r["code"] == "bgd" and "training_manage" not in pm:
                    con.execute("UPDATE roles SET perms=? WHERE code=?", (json.dumps(pm + ["training_manage"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('training_page_v1','1')")
        # Một lần: trang Đăng bài (AI soạn bài fanpage + bài nhóm của sale) cho Ban giám đốc, Marketing và các nhóm đang xem Công việc
        # (sale, trưởng nhóm, kế toán…). Quản trị bỏ trang ở Phân quyền thì không tự thêm lại (dấu dangbai_page_v1, có trong backup.SETTING_KEYS)
        if not con.execute("SELECT 1 FROM meta WHERE key='dangbai_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles WHERE code<>'admin'").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "dangbai" not in pg and (r["code"] in ("bgd", "mkt", "lead", "sale") or "tasks" in pg):
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["dangbai"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('dangbai_page_v1','1')")
        # Một lần: trang Zalo sale (tin nhắn khách trên nick Zalo công ty, tốc độ trả lời) cho Ban giám đốc, trưởng nhóm sale, sale — đúng phạm
        # vi người dùng chốt: sale xem nick của mình, trưởng nhóm cả team, quản lý / BGĐ mọi nick. Không cho Kế toán / Marketing / Kho / HCNS /
        # Trưởng phòng (nội dung tin nhắn của khách; kế toán vẫn thấy KPI Trả lời KH ở trang KPI). Quản trị thêm / bỏ ở Phân quyền thì không tự
        # đổi lại (dấu zalo_page_v1)
        if not con.execute("SELECT 1 FROM meta WHERE key='zalo_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages FROM roles WHERE code IN ('bgd','lead','sale')").fetchall():
                pg = json.loads(r["pages"] or "[]")
                if "zalo" not in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["zalo"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('zalo_page_v1','1')")
        # Một lần: To-do list sale — KPI "Zalo cá nhân" (chào hàng) là 50 khách, không phải 99
        if not con.execute("SELECT 1 FROM meta WHERE key='todo_zl50_v1'").fetchone():
            r = con.execute("SELECT value FROM meta WHERE key='todo_items'").fetchone()
            try:
                its = json.loads(r["value"]) if r and r["value"] else None
            except ValueError:
                its = None
            if isinstance(its, list) and any(i.get("k") == "zl_greet" and i.get("kpi") == 99 for i in its if isinstance(i, dict)):
                for i in its:
                    if isinstance(i, dict) and i.get("k") == "zl_greet" and i.get("kpi") == 99:
                        i["kpi"] = 50
                con.execute("UPDATE meta SET value=? WHERE key='todo_items'", (json.dumps(its, ensure_ascii=False),))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('todo_zl50_v1','1')")
        # Một lần: To-do list sale — bật ⚡ tự đếm cho Gọi điện khách hàng (cuộc gọi Zalo, tối thiểu), Fanpage (bài đã đăng qua Đăng bài,
        # tối thiểu), Nhóm sỉ riêng / Nhóm content (thành viên mới) và Nhóm tư liệu ảnh (số bài) — hai việc nhóm chỉ tự đếm khi quản lý đã
        # ghép nhóm Zalo (Zalo sale › Nhóm to-do). Việc quản lý đã đặt ⚡ / báo tay riêng thì giữ nguyên. Tự điền từ zl_cfg.todo_from (2027-01-01)
        if not con.execute("SELECT 1 FROM meta WHERE key='todo_auto2_v1'").fetchone():
            r = con.execute("SELECT value FROM meta WHERE key='todo_items'").fetchone()
            try:
                its = json.loads(r["value"]) if r and r["value"] else None
            except ValueError:
                its = None
            new = {"call_cust": ("zalo", "call"), "post_page": ("dangbai", "fanpage"), "grp_si": ("zalo", "members"),
                   "grp_content": ("zalo", "members"), "grp_photo": ("zalo", "photo")}
            if isinstance(its, list):
                hit = False
                for i in its:
                    if isinstance(i, dict) and i.get("k") in new and not i.get("auto"):
                        i["auto"], i["zsrc"] = new[i["k"]]
                        hit = True
                if hit:
                    con.execute("UPDATE meta SET value=? WHERE key='todo_items'", (json.dumps(its, ensure_ascii=False),))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('todo_auto2_v1','1')")
        # Một lần (28/12/2026): bỏ tab "Nhóm to-do" — Nhóm sỉ riêng / Nhóm content / Nhóm tư liệu ảnh về báo tay như trước (bỏ cờ ⚡ của chỉ số
        # members / photo trong danh sách đã lưu). Số đã điền trong todo_checks giữ nguyên, không xoá gì
        if not con.execute("SELECT 1 FROM meta WHERE key='todo_auto3_v1'").fetchone():
            r = con.execute("SELECT value FROM meta WHERE key='todo_items'").fetchone()
            try:
                its = json.loads(r["value"]) if r and r["value"] else None
            except ValueError:
                its = None
            if isinstance(its, list):
                hit = False
                for i in its:
                    if isinstance(i, dict) and i.get("auto") and (i.get("zsrc") in ("members", "photo") or
                                                                  (not i.get("zsrc") and i.get("k") in ("grp_si", "grp_content", "grp_photo"))):
                        i.pop("auto", None)
                        i.pop("zsrc", None)
                        hit = True
                if hit:
                    con.execute("UPDATE meta SET value=? WHERE key='todo_items'", (json.dumps(its, ensure_ascii=False),))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('todo_auto3_v1','1')")
        # Một lần (28/12/2026): "Nhóm tư liệu ảnh SP đẹp" tự đếm lại — số bài sale đăng vào nhóm Zalo có chữ TƯ LIỆU trong tên (không cần ghép
        # nhóm; nick không ở nhóm tư liệu nào thì sale báo tay). Chỉ bật cho việc grp_photo chưa có ⚡; việc quản lý đã đặt riêng giữ nguyên
        if not con.execute("SELECT 1 FROM meta WHERE key='todo_auto4_v1'").fetchone():
            r = con.execute("SELECT value FROM meta WHERE key='todo_items'").fetchone()
            try:
                its = json.loads(r["value"]) if r and r["value"] else None
            except ValueError:
                its = None
            if isinstance(its, list):
                hit = False
                for i in its:
                    if isinstance(i, dict) and i.get("k") == "grp_photo" and not i.get("auto"):
                        i["auto"], i["zsrc"] = "zalo", "photo"
                        hit = True
                if hit:
                    con.execute("UPDATE meta SET value=? WHERE key='todo_items'", (json.dumps(its, ensure_ascii=False),))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('todo_auto4_v1','1')")
        # Một lần: sale Mai vào team Linh Bé (trưởng nhóm Linh Bé xem được khách và doanh số của Mai)
        if not con.execute("SELECT 1 FROM meta WHERE key='team_mai_v1'").fetchone():
            con.execute("INSERT OR REPLACE INTO teams(sale,team) VALUES('Mai','Linh Bé')")
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('team_mai_v1','1')")
        # Một lần: Data khách mới (tab trong Khách tiềm năng — mỗi bộ phận nhập data khách của mình) cho mọi nhóm quyền đang có, kể cả nhóm tự
        # tạo; quyền chia data cho team / sale cho Ban giám đốc và Kế toán. Đặt cuối hàm: work_roles_v2 ở trên đặt lại trang của HCNS / Marketing.
        # Quản trị bỏ trang / quyền ở Phân quyền thì khởi động lại không tự thêm lại (dấu newdata_page_v1, có trong backup.SETTING_KEYS)
        if not con.execute("SELECT 1 FROM meta WHERE key='newdata_page_v1'").fetchone():
            for r in con.execute("SELECT code, pages, perms FROM roles WHERE code<>'admin'").fetchall():
                pg, pm = json.loads(r["pages"] or "[]"), json.loads(r["perms"] or "[]")
                if "newdata" not in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["newdata"]), r["code"]))
                if r["code"] in ("bgd", "accountant") and "data_assign" not in pm:
                    con.execute("UPDATE roles SET perms=? WHERE code=?", (json.dumps(pm + ["data_assign"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('newdata_page_v1','1')")
        # Một lần (28/12/2026): Trưởng phòng HCNS xem KPI mọi phòng ban ở trang Giao việc & KPI (chỉ xem — duyệt / sửa việc vẫn chỉ phòng mình).
        # Đặt sau work_roles_v1 (tạo nhóm hcns_lead). Quản trị bỏ quyền ở Phân quyền thì không tự thêm lại (dấu kpi_all_v1, có trong backup.SETTING_KEYS)
        if not con.execute("SELECT 1 FROM meta WHERE key='kpi_all_v1'").fetchone():
            r = con.execute("SELECT perms FROM roles WHERE code='hcns_lead'").fetchone()
            if r:
                cur = json.loads(r["perms"] or "[]")
                if "kpi_all" not in cur:
                    con.execute("UPDATE roles SET perms=? WHERE code='hcns_lead'", (json.dumps(cur + ["kpi_all"]),))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('kpi_all_v1','1')")
        # Một lần (29/12/2026): Trưởng phòng HCNS đặt chỉ tiêu KPI cho mọi phòng ban ở tab KPI chỉ tiêu (thêm / sửa / xoá / chép chỉ tiêu,
        # KPI trưởng phòng) — không điền kết quả tuần thay, không ghi lỗi trừ điểm, không khoá / mở tháng (vẫn theo work._mgr_of).
        # Đặt sau work_roles_v1 (tạo nhóm hcns_lead). Quản trị bỏ quyền ở Phân quyền thì không tự thêm lại (dấu kpi_goal_all_v1, có trong backup.SETTING_KEYS)
        if not con.execute("SELECT 1 FROM meta WHERE key='kpi_goal_all_v1'").fetchone():
            r = con.execute("SELECT perms FROM roles WHERE code='hcns_lead'").fetchone()
            if r:
                cur = json.loads(r["perms"] or "[]")
                if "kpi_goal_all" not in cur:
                    con.execute("UPDATE roles SET perms=? WHERE code='hcns_lead'", (json.dumps(cur + ["kpi_goal_all"]),))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('kpi_goal_all_v1','1')")
        # Một lần (31/12/2026): trang Ra mắt sản phẩm (lộ trình D-90 … D theo vai, mindmap) cho mọi nhóm quyền đang có, kể cả nhóm tự tạo — ai
        # cũng có thể được gán việc; mỗi người chỉ thấy lần ra mắt mình tham gia (launch.sees_all / _visible_ids). Quyền "launch_edit" (tạo lần
        # ra mắt, khung mẫu, cài đặt vai) cho Ban giám đốc. Đặt cuối hàm: work_roles_v2 / tasks_page_v1 ở trên đặt lại trang của vài nhóm.
        # Quản trị bỏ trang / quyền ở Phân quyền thì không tự thêm lại (dấu launch_v1, có trong backup.SETTING_KEYS)
        if not con.execute("SELECT 1 FROM meta WHERE key='launch_v1'").fetchone():
            for r in con.execute("SELECT code, pages, perms FROM roles WHERE code<>'admin'").fetchall():
                pg, pm = json.loads(r["pages"] or "[]"), json.loads(r["perms"] or "[]")
                if "launch" not in pg:
                    con.execute("UPDATE roles SET pages=? WHERE code=?", (json.dumps(pg + ["launch"]), r["code"]))
                if r["code"] == "bgd" and "launch_edit" not in pm:
                    con.execute("UPDATE roles SET perms=? WHERE code=?", (json.dumps(pm + ["launch_edit"]), r["code"]))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('launch_v1','1')")


def roles_list():
    from . import db
    out = db.rows("""SELECT r.*, (SELECT COUNT(*) FROM crm_users u WHERE u.role=r.code) users
                     FROM roles r ORDER BY r.position, r.name""")
    for r in out:
        r["pages"], r["perms"] = json.loads(r["pages"] or "[]"), json.loads(r["perms"] or "[]")
    return out


def slug(s):
    import unicodedata
    s = unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:30] or "nhom"


def level_of(key, pages, perms):
    """Mức ở bảng Phân quyền tương đương với các quyền đang có; LEVEL_KEEP = không mức nào khớp đúng."""
    on, has = "workflow" in pages, LEVEL_PERMS[key] & set(perms)
    if key == "ls":
        if "lesson_all" in has:
            return "all"
        part = {"lesson_view_dept", "lesson_round_dept", "lesson_review"}
        if has and has <= part | {"lesson_manage"} and ("lesson_manage" in has or has == part):
            return "dept"
        return LEVEL_KEEP if has else "give"
    if not on:
        return LEVEL_KEEP if has else "none"
    if "wf_manage" in has and "wf_view_team" not in has:
        return "manage"
    return "work" if not has else "dept" if has == {"wf_view_dept"} else "design" if has in ({"wf_ba_all"}, {"wf_ba", "wf_ba_all"}) else LEVEL_KEEP


def set_levels(pages, perms, want, old=None):
    """(trang, quyền) của nhóm sau khi chọn mức. want: {"wf": mức, "ls": mức}; mức không đổi hoặc LEVEL_KEEP thì giữ nguyên quyền đang lưu (old = (trang, quyền))."""
    was_pages, was = old or (pages, perms)
    for key, (name, _, opts) in LEVELS.items():
        v = want.get(key)
        packs = {c: p for c, _, p in opts}
        if v is not None and v != LEVEL_KEEP and v not in packs:
            raise HTTPException(400, f"Chọn mức {name} trong danh sách")
        keep = v in (None, LEVEL_KEEP) or v == level_of(key, was_pages, was)
        got = LEVEL_PERMS[key] & set(was) if keep else set(packs[v])
        perms = [p for p in perms if p not in LEVEL_PERMS[key]] + [p for p in PERMS if p in got]
        if key == "wf":
            on = "workflow" in was_pages if keep else v != "none"
            pages = [p for p in pages if p != "workflow"] + (["workflow"] if on else [])
    return pages, perms


def wf_strict():
    """Ô Quy trình ở Phân quyền đã có hiệu lực chưa (quản trị bật trong Cài đặt)."""
    from . import db
    return db.get_meta(WF_ACCESS) == "on"


def resolve(username, env=False):
    """Người dùng kèm quyền hiện hành, hoặc None nếu tài khoản không còn / đã khoá."""
    from . import db
    if env:
        return {"username": config.ADMIN_USER, "display_name": "Quản trị", "role": "admin", "role_name": "Quản trị",
                "sale_name": None, "dept": "BGD", "pages": PAGES, "scope": "all", "perms": list(PERMS), "env": True, "ver": env_ver()}
    u = db.one("SELECT * FROM crm_users WHERE username=?", (username,))
    if not u or u.get("active") == 0:
        return None
    r = db.one("SELECT * FROM roles WHERE code=?", (u["role"],)) or {}
    admin, strict = u["role"] == "admin", wf_strict()
    pages = PAGES if admin else [p for p in json.loads(r.get("pages") or "[]") if p in PAGES and p != "settings"]
    if not strict and "workflow" not in pages:         # cách cũ: tài khoản nào cũng vào được Quy trình
        pages = pages + ["workflow"]
    return {"username": u["username"], "display_name": u["display_name"] or u["username"], "role": u["role"],
            "role_name": r.get("name") or u["role"], "sale_name": u["sale_name"], "dept": u.get("dept") or "",
            "pages": pages, "wf_strict": strict,
            "scope": "all" if admin else (r.get("scope") if r.get("scope") in SCOPES else "own"),
            "perms": list(PERMS) if admin else [p for p in json.loads(r.get("perms") or "[]") if p in PERMS],
            "env": False, "ver": u.get("ver") or 0}


def session_cookie(user):
    return signer.dumps({"username": user["username"], "env": 1 if user.get("env") else 0, "ver": user["ver"]})


def current_user(request: Request):
    cached = getattr(request.state, "user", None)
    if cached:
        return cached
    tok = request.cookies.get(COOKIE)
    if not tok:
        raise HTTPException(401, "Chưa đăng nhập")
    try:
        d = signer.loads(tok)
    except BadSignature:
        raise HTTPException(401, "Phiên không hợp lệ")
    name = d.get("username")
    legacy = "ver" not in d                 # cookie của bản trước: chứa sẵn cả quyền, giờ chỉ dùng tên đăng nhập
    env = name == config.ADMIN_USER and (bool(d.get("env")) if not legacy else d.get("role") == "admin")
    user = resolve(name, env)
    if not user or (not legacy and d["ver"] != user["ver"]):
        raise HTTPException(401, "Phiên đăng nhập đã hết hiệu lực, vui lòng đăng nhập lại")
    request.state.user = user
    return user


def pages_for(path):
    """Các trang được phép gọi API này (None = API dùng chung, không chặn theo trang)."""
    if path.startswith("/api/export/"):
        return {EXPORT_PAGES.get(path[len("/api/export/"):].split("/")[0], "settings")}
    if path in ("/api/tasks", "/api/work", "/api/rooms", "/api/ts", "/api/rq") or path.startswith(("/api/tasks/", "/api/work/", "/api/rooms/", "/api/ts/", "/api/rq/")):
        return None                     # việc cá nhân: ai cũng có; mỗi người chỉ thấy việc của mình (xem task_names, request.can_see)
    if path == "/api/wf/lessons" or path.startswith("/api/wf/lessons/") and not path.startswith("/api/wf/lessons/tickets/"):
        return None                     # Bài Học: ai cũng gửi được và xem được bài của mình, không cần ô Quy trình; quyền xem / xét / tạo đợt kiểm ở lessons*.py
    if path == "/api/customers/search":     # ô tìm khách: trang về khách (đủ cột) hoặc trang có ô chọn khách (dòng rút gọn, main.c_search)
        return set(CUSTOMER_PAGES) | set(CUSTOMER_FIND_PAGES)
    if path.startswith("/api/customers/"):     # hồ sơ khách (có doanh số, công nợ) và mọi đường con: chỉ người có trang về khách / bán hàng
        return set(CUSTOMER_PAGES)              # chặn cả tiền tố — trước chỉ chặn /\d+ nên 1001.0, +1001, 1_001 (FastAPI vẫn đọc ra số) lọt qua
    for prefix, pages in API_PAGES:
        if path == prefix or path.startswith(prefix + "/"):
            return set(pages.split())
    return None


# ---------------------------------------------------------------------------
# Phạm vi dữ liệu theo sale
#   all  : xem tất cả (có thể lọc)
#   team : xem mọi người cùng team với mình (bảng Xếp team trong Cài đặt)
#   own  : chỉ xem của mình
# ---------------------------------------------------------------------------
def is_admin(user):
    return user.get("role") == "admin"


def can(user, perm):
    return is_admin(user) or perm in (user.get("perms") or [])


def is_mgr(user):
    """Quyền quản lý dữ liệu (trước đây: quản trị + kế toán)."""
    return can(user, "manage")


def sees_customers(user):
    """Có trang về khách / bán hàng (CUSTOMER_PAGES): mở được hồ sơ khách, ô tìm khách trả đủ cột (SĐT, doanh số, công nợ, nhóm).
    Người chỉ có trang chọn khách (CUSTOMER_FIND_PAGES, vd Marketing có Chiến dịch banner) nhận dòng rút gọn."""
    return is_admin(user) or bool(set(user.get("pages") or []) & set(CUSTOMER_PAGES))


def cash_scope(user):
    """Sổ quỹ: "all" = mọi phiếu (quản trị, BGĐ, kế toán quỹ), "C" = chỉ phiếu thu / chi của khách (kế toán khác), None = không xem."""
    if is_admin(user) or can(user, "cashbook_all"):
        return "all"
    return "C" if can(user, "manage") else None


def team_names(user, team=False):
    """Tên các sale mà tài khoản này được xem. None = tất cả.
    team=True: người chỉ xem "của mình" được xem cả team (dùng cho Thưởng chiến dịch: cả team xem được của nhau)."""
    from . import db
    s = user.get("scope")
    if s is None:   # người dùng chưa nạp quyền (không xảy ra qua current_user) — giữ cách tính cũ
        s = "all" if user.get("role") in ("admin", "accountant") else "team" if user.get("role") == "lead" else "own"
    if s == "all":
        return None
    me = user.get("sale_name") or "__none__"
    if s != "team" and not (team and s == "own"):
        return [me]
    t = db.one("SELECT team FROM teams WHERE sale=?", (me,))
    if not t or not (t["team"] or "").strip():
        return [me]
    names = [r["sale"] for r in db.rows("SELECT sale FROM teams WHERE team=? ORDER BY sale", (t["team"],))]
    return names if me in names else names + [me]


def pick_sales(sale):
    """Ô lọc sale gửi lên một tên hoặc nhiều tên cách nhau bởi dấu | -> danh sách tên (rỗng = không lọc)."""
    if not sale:
        return []
    if isinstance(sale, (list, tuple)):
        return [x for x in sale if x]
    return [x.strip() for x in str(sale).split("|") if x.strip()]


def scope(user, sale=None):
    """Bộ lọc sale áp cho báo cáo: None (tất cả) | 'tên' | [danh sách tên]. Lọc được nhiều sale cùng lúc."""
    pick = pick_sales(sale)
    names = team_names(user)
    if names is not None:
        if len(names) == 1:
            return names[0]
        pick = [p for p in pick if p in names]
        if not pick:
            return names
    if not pick:
        return None
    return pick[0] if len(pick) == 1 else pick


def task_key(user):
    """Tên ghi ở cột assigned_to khi việc giao cho tài khoản này: tên sale nếu có, không thì tên hiển thị."""
    return user.get("sale_name") or user["display_name"]


def task_names(user):
    """Những người mà tài khoản này được xem việc. None = mọi người.
    Mặc định chỉ việc của chính mình; trưởng nhóm (phạm vi Team) thấy thêm cả team; quyền task_all thấy tất cả."""
    from . import db
    if can(user, "task_all"):
        return None
    out = [task_key(user), user["display_name"]]
    if user.get("scope") == "team":
        out += [n for n in (team_names(user) or []) if n != "__none__"]
    return list(dict.fromkeys(n for n in out if n))


def task_cond(user, col, who=None):
    """Điều kiện SQL lọc việc theo người xem; who = lọc thêm một người (chỉ khi người đó nằm trong phạm vi)."""
    names = task_names(user)
    who = pick_sales(who)
    if names is None:
        return (f" AND {col} IN ({','.join('?' * len(who))})", tuple(who)) if who else ("", ())
    who = [w for w in who if w in names]
    if who:
        names = who
    return f" AND {col} IN ({','.join('?' * len(names))})", tuple(names)


def allowed(user, sale_value):
    names = team_names(user)
    return names is None or sale_value in names


def col_in(col, s):
    """Điều kiện SQL cho một cột theo kết quả của scope()."""
    if not s:
        return "", ()
    if isinstance(s, (list, tuple)):
        return f" AND {col} IN ({','.join('?' * len(s))})", tuple(s)
    return f" AND {col}=?", (s,)
