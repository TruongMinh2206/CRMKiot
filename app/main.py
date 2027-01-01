import hmac
import json
import logging
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Request, HTTPException, Depends, Query
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, sync, reports, excel, backup, gsheet

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
app = FastAPI(title="KiotViet CRM", docs_url=None, redoc_url=None)
STATIC = Path(__file__).parent / "static"
from .main_auth import (COOKIE, current_user, scope, allowed, is_mgr, is_admin, can, team_names, col_in, task_cond,  # noqa
                        PAGES, PERMS, LEVELS, LEVEL_KEEP, LEVEL_PERMS, level_of, set_levels, SCOPES, ROLE_DEPT, wf_strict, hash_pw, check_pw, resolve, session_cookie, seed_roles,
                        roles_list, slug, pages_for, cash_scope, sees_customers)
from . import extras, campaign, event_frames, event_ideas, events, tools, work, rooms, camnghi, ai, live, timesheet, care, wkgoal, wkpub, hrm, ai_brief, pos, kho, okr, okr_weekly, banner, todo, kpi_score, kpi_total, prices, notify, push
from . import gift_rules, gifts  # noqa: E402
from . import vat  # noqa: E402
from . import todo_lead  # noqa: E402
from . import dangbai  # noqa: E402
from . import zalo  # noqa: E402
from . import lead_data  # noqa: E402
from . import launch  # noqa: E402


# ---------------------------------------------------------------------------
# Nhớ tạm kết quả báo cáo 2 phút theo từng tài khoản: các báo cáo tính lại trên toàn bộ hoá đơn nên mất 1–5 giây mỗi lần,
# trong khi dữ liệu chỉ đổi khi đồng bộ KiotViet (theo chu kỳ ở Cài đặt) hoặc khi có người lưu / sửa. Mọi thao tác ghi đều xoá bộ nhớ tạm.
# ---------------------------------------------------------------------------
import time as _time  # noqa: E402
from fastapi.responses import Response  # noqa: E402
_RC, RC_TTL = {}, 120
RC_PATHS = ("/api/report/", "/api/overview", "/api/alerts", "/api/debts", "/api/board", "/api/kpi/suggest", "/api/dash")


@app.middleware("http")
async def report_cache(request: Request, call_next):
    if request.method != "GET":
        if request.method != "HEAD" and not request.url.path.startswith("/api/training/"):   # Đào tạo không nằm trong báo cáo nào: mỗi khúc tải lên không xoá bộ nhớ tạm
            _RC.clear()
        return await call_next(request)
    p = request.url.path
    if not p.startswith(RC_PATHS):
        return await call_next(request)
    key = (request.cookies.get(COOKIE) or "", p, request.url.query)
    hit = _RC.get(key)
    if hit and _time.time() - hit[0] < RC_TTL:
        return Response(hit[1], media_type="application/json", headers={"X-Cache": "hit"})
    resp = await call_next(request)
    if resp.status_code == 200 and (resp.headers.get("content-type") or "").startswith("application/json"):
        body = b"".join([c async for c in resp.body_iterator])
        if len(_RC) > 300:
            _RC.clear()
        _RC[key] = (_time.time(), body)
        return Response(body, media_type="application/json")
    return resp
app.include_router(extras.router)
from . import debt_remind  # noqa: E402
app.include_router(debt_remind.router)
from . import debt_score  # noqa: E402
app.include_router(debt_score.router)            # Chấm công nợ: /api/debts/score… (tab trong trang Công nợ)
app.include_router(campaign.router)
app.include_router(pos.router)
app.include_router(gifts.router)
app.include_router(vat.router)
app.include_router(event_frames.router)      # /api/events/frames phải đứng trước /api/events/{eid}
app.include_router(event_ideas.router)
app.include_router(events.router)
from . import files  # noqa: E402
app.include_router(files.router)
from . import training  # noqa: E402
app.include_router(training.router)
app.include_router(tools.router)
app.include_router(work.router)
app.include_router(rooms.router)
app.include_router(camnghi.router)
app.include_router(ai.router)
app.include_router(live.router)
app.include_router(timesheet.router)
app.include_router(care.router)
app.include_router(wkgoal.router)
app.include_router(wkpub.router)
app.include_router(hrm.router)
from . import base as base_wf  # noqa: E402
app.include_router(base_wf.router)
from . import workflow  # noqa: E402
app.include_router(workflow.router)
app.include_router(kho.router)
app.include_router(okr.router)
app.include_router(okr_weekly.router)
app.include_router(banner.router)
app.include_router(todo.router)
app.include_router(todo_lead.router)          # To-do leader: việc của trưởng nhóm sale theo 4 bước (tab trong Công việc)
app.include_router(kpi_score.router)
app.include_router(kpi_total.router)
app.include_router(push.router)
app.include_router(prices.router)
from . import lessons, lessons_ai, lessons_report, lessons_review, lessons_share, lessons_trash  # noqa: E402
app.include_router(lessons.router)
app.include_router(lessons_ai.router)
app.include_router(lessons_review.router)
app.include_router(lessons_report.router)
app.include_router(lessons_share.router)
app.include_router(lessons_trash.router)
app.include_router(notify.router)
from . import request as rq  # noqa: E402
app.include_router(rq.router)
from . import dash  # noqa: E402
app.include_router(dash.router)
app.include_router(dangbai.router)
app.include_router(zalo.router)
app.include_router(zalo.post_router)
app.include_router(lead_data.router)
app.include_router(launch.router)


def sale_scope(user, sale):
    """Sale xem của mình, trưởng nhóm xem cả team, admin/kế toán xem tất cả (có thể lọc)."""
    return scope(user, sale)


_fails = {}   # tên đăng nhập -> [số lần sai, thời điểm mở khoá]


def _login_cookie(resp, user):
    resp.set_cookie(COOKIE, session_cookie(user), httponly=True, samesite="lax", max_age=30 * 86400)
    return resp


@app.post("/api/login")
async def login(request: Request):
    body = await request.json()
    u, p = (body.get("username") or "").strip(), body.get("password") or ""
    key = u.lower()
    n, until = _fails.get(key, (0, None))
    if until and datetime.now() < until:
        raise HTTPException(429, f"Sai mật khẩu nhiều lần. Thử lại sau {max(1, int((until - datetime.now()).total_seconds() // 60) + 1)} phút")
    user = None
    if u == config.ADMIN_USER and hmac.compare_digest(p.encode(), config.ADMIN_PASSWORD.encode()):
        user = resolve(u, env=True)
    else:
        r = db.one("SELECT * FROM crm_users WHERE username=?", (u,))
        ok, rehash = check_pw(p, r["password"]) if r else (False, False)
        if ok and r.get("active") == 0:
            raise HTTPException(403, "Tài khoản đã bị khoá. Liên hệ quản trị")
        if ok:
            with db.cursor() as con:
                con.execute("UPDATE crm_users SET last_login=?" + (", password=?" if rehash else "") + " WHERE username=?",
                            (work.now_s().isoformat(timespec="seconds"),) + ((hash_pw(p),) if rehash else ()) + (u,))   # giờ VN
            user = resolve(u)
    if not user:
        n += 1
        _fails[key] = (n, datetime.now() + timedelta(minutes=5) if n >= 5 else None)
        raise HTTPException(401, "Sai tài khoản hoặc mật khẩu")
    _fails.pop(key, None)
    return _login_cookie(JSONResponse({**user, "avatar": notify.profile(user["username"]).get("avatar") or ""}), user)


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


@app.get("/api/me")
def me(user=Depends(current_user)):
    return {**user, "ai": ai.allowed(user), "avatar": notify.profile(user["username"]).get("avatar") or ""}


@app.post("/api/me/password")
async def me_password(request: Request, user=Depends(current_user)):
    """Tự đổi mật khẩu. Các phiên đăng nhập khác của tài khoản này bị đăng xuất."""
    if user.get("env"):
        raise HTTPException(400, "Tài khoản quản trị gốc đổi mật khẩu ở biến ADMIN_PASSWORD trên Render / file .env")
    b = await request.json()
    old, new = b.get("old") or "", b.get("new") or ""
    r = db.one("SELECT password, ver FROM crm_users WHERE username=?", (user["username"],))
    if not r or not check_pw(old, r["password"])[0]:
        raise HTTPException(400, "Mật khẩu hiện tại không đúng")
    if len(new) < 6:
        raise HTTPException(400, "Mật khẩu mới tối thiểu 6 ký tự")
    with db.cursor() as con:
        con.execute("UPDATE crm_users SET password=?, ver=COALESCE(ver,0)+1 WHERE username=?", (hash_pw(new), user["username"]))
    return _login_cookie(JSONResponse({"ok": True}), resolve(user["username"]))


# ---------------------------------------------------------------------------
# Sync & meta
# ---------------------------------------------------------------------------
@app.get("/api/status")
def status(lite: int = 0, user=Depends(current_user)):
    if lite:                 # thanh đồng bộ ở mọi trang hỏi mỗi 3 giây lúc đang đồng bộ: chỉ trả trạng thái, không đếm bảng
        return {"sync": sync.state, "last_sync": db.get_meta("last_sync")}
    last = db.rows("SELECT * FROM sync_log ORDER BY id DESC LIMIT 5")
    counts = {t: db.one(f"SELECT COUNT(*) n FROM {t}")["n"] for t in ("customers", "products", "invoices", "orders")}
    return {"sync": sync.state, "last_sync": db.get_meta("last_sync"), "log": last, "counts": counts,
            "snapshot": backup.snapshot_info(), "last_verify": db.get_meta("last_verify"),
            "retailer": config.KIOT_RETAILER, "configured": bool(config.KIOT_CLIENT_ID and config.KIOT_CLIENT_SECRET),
            "sale_source": sync.sale_source(), "backup": backup.enabled(), "churn_days": config.CHURN_DAYS, "interval": sync.interval(),
            "interval_choices": list(sync.SYNC_CHOICES), "heavy_every": sync.HEAVY_EVERY_MIN}


@app.post("/api/verify")
def verify_now(user=Depends(current_user)):
    """Đối chiếu số bản ghi với KiotViet và tải lại tháng nào thiếu."""
    if not can(user, "sync"):
        raise HTTPException(403)
    if sync.state["running"] or not sync._lock.acquire(blocking=False):   # không chạy chồng lên lượt đồng bộ (5 phút / lần thì hay trùng)
        return {"ok": False, "message": "Đang đồng bộ"}

    def run():
        sync.state["running"] = True
        try:
            r = sync.verify_and_repair()
            db.set_meta("last_verify_report", json.dumps(r, ensure_ascii=False))
            sync.state["_in_sync"] = True       # đang giữ khoá đồng bộ: tính lại sale ngay, không để chờ
            sync.reapply_sales()
        except Exception:
            logging.exception("verify")
        finally:
            sync.state.update(running=False, progress="", _in_sync=False)
            sync._lock.release()

    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception:
        sync._lock.release()
        raise
    return {"ok": True, "message": "Đang kiểm tra & vá dữ liệu"}


@app.post("/api/snapshot")
def snapshot_now(user=Depends(current_user)):
    if not is_admin(user):
        raise HTTPException(403)
    return {"ok": True, "result": backup.snapshot_db(force=True)}


@app.post("/api/sync")
def run_sync(full: bool = False, user=Depends(current_user)):
    if not can(user, "sync"):
        raise HTTPException(403)
    if sync.state["running"]:
        return {"ok": False, "message": "Đang đồng bộ"}
    threading.Thread(target=sync.sync_all, kwargs={"full": full}, daemon=True).start()
    return {"ok": True, "message": "Đã bắt đầu đồng bộ"}


@app.get("/api/sales")
def sales(user=Depends(current_user)):
    allnames = reports.sales_list()
    mine = team_names(user)                   # trưởng nhóm / sale chỉ lọc trong phạm vi của mình
    if mine is not None:
        return [x for x in allnames if x in mine] or mine
    return allnames


@app.post("/api/settings/sync_interval")
async def sync_interval_save(request: Request, user=Depends(current_user)):
    """Quản trị chọn chu kỳ tự đồng bộ KiotViet (5 / 10 / 15 / 30 / 60 phút), có hiệu lực ngay, không cần deploy lại."""
    if not is_admin(user):
        raise HTTPException(403)
    b = await request.json()
    try:
        m = int(b.get("minutes"))
    except (AttributeError, TypeError, ValueError):
        m = 0
    if m not in sync.SYNC_CHOICES:
        raise HTTPException(400, "Chọn chu kỳ 5, 10, 15, 30 hoặc 60 phút")
    db.set_meta("sync_minutes", str(m))
    return {"ok": True, "interval": sync.interval()}


@app.post("/api/settings")
async def settings_save(request: Request, user=Depends(current_user)):
    """Đổi cách gán sale / số ngày ngừng mua, áp dụng ngay không cần deploy lại."""
    if not is_admin(user):
        raise HTTPException(403)
    b = await request.json()
    src = (b.get("sale_source") or "").lower()
    if src in ("auto", "name", "group", "created_by", "manual"):
        db.set_meta("sale_source", src)
    if b.get("churn_days"):
        db.set_meta("churn_days", str(int(b["churn_days"])))
        config.CHURN_DAYS = int(b["churn_days"])
    r = sync.reapply_async()
    return {"ok": True, "sale_source": sync.sale_source(), "pending": r != "started"}


# ---------------------------------------------------------------------------
# Xuất sang Google Sheet
# ---------------------------------------------------------------------------
@app.get("/api/gsheet")
def gsheet_status(user=Depends(current_user)):
    """Tài khoản Google dùng chung + danh sách các file Google Sheet mà từng chức năng đang kết nối."""
    s = gsheet.status()
    s["sa_ok"] = bool(db.get_meta("gsheet_sa"))
    sid = work._sheet_id
    s["sheets"] = [{"name": "Xuất bảng doanh số", "id": sid(db.get_meta("gsheet_id") or ""), "access": "Người chỉnh sửa", "where": "Khung “Xuất bảng doanh số” ngay dưới"},
                   {"name": "Thưởng chiến dịch – đọc dữ liệu", "id": sid(db.get_meta("campaign_gsheet_id") or ""), "access": "Người xem", "where": "Trang Thưởng chiến dịch"},
                   {"name": "Thưởng chiến dịch – xuất kết quả", "id": sid(db.get_meta("campaign_export_id") or ""), "access": "Người chỉnh sửa", "where": "Trang Thưởng chiến dịch"}]
    gs = gift_rules.last_sync()
    s["sheets"].append({"name": "Luật hàng tặng", "id": gift_rules.sheet_id(), "access": "Người xem", "where": "Hàng hoá → Hàng tặng",
                        "error": gs.get("error"), "at": gs.get("at")})
    for d in work.depts(False):
        ls = work.last_sync(d["code"]) or {}
        s["sheets"].append({"name": f"Giao việc – {d['name']}", "id": d["cfg"].get("sheet_id") or "", "access": "Người xem",
                            "where": "Giao việc & KPI → KPI → Cài đặt phòng", "error": ls.get("error"), "at": ls.get("at")})
    return s


@app.post("/api/gsheet")
async def gsheet_config(request: Request, user=Depends(current_user)):
    if not is_admin(user):
        raise HTTPException(403)
    b = await request.json()
    if b.get("sa"):
        try:
            json.loads(b["sa"])
        except ValueError:
            raise HTTPException(400, "Nội dung service account không phải JSON hợp lệ")
        db.set_meta("gsheet_sa", b["sa"])
    for k in ("gsheet_id", "gsheet_tpl"):
        if b.get(k) is not None:
            db.set_meta(k, str(b[k]).strip())
    if b.get("sale_merge") is not None:
        # {"Sales Trang": "Sales Linh Bé"} — gộp doanh số người bán phụ vào sale chính
        try:
            m = json.loads(b["sale_merge"]) if isinstance(b["sale_merge"], str) else b["sale_merge"]
            assert isinstance(m, dict) and all(isinstance(v, str) for v in m.values())
        except Exception:
            raise HTTPException(400, "Thiết lập gộp người bán không hợp lệ")
        db.set_meta("sale_merge", json.dumps(m, ensure_ascii=False))
    return gsheet.status()


@app.post("/api/gsheet/export")
async def gsheet_export(request: Request, user=Depends(current_user)):
    if not is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    f, t = (b.get("from") or "").strip(), (b.get("to") or "").strip()
    if not (f and t):
        ym = (b.get("ym") or "").strip()          # tương thích cách gọi cũ
        if len(ym) != 7:
            raise HTTPException(400, "Thiếu khoảng ngày cần xuất")
        import calendar
        y, mth = int(ym[:4]), int(ym[5:7])
        f, t = f"{ym}-01", f"{ym}-{calendar.monthrange(y, mth)[1]:02d}"
    if t < f:
        raise HTTPException(400, "Ngày kết thúc nhỏ hơn ngày bắt đầu")
    try:
        return gsheet.export(f, t, db.get_meta("report_basis") or "accounting",
                             b.get("title"), bool(b.get("replace")))
    except gsheet.ConfigError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def _dates(from_d, to_d):
    today = work.today()                         # ngày VN (máy chủ chạy UTC: 0h–7h giờ VN, ngày của máy còn là hôm qua)
    if not to_d:
        to_d = today.isoformat()
    if not from_d:
        from_d = today.replace(day=1).isoformat()
    return from_d, to_d


@app.get("/api/overview")
def overview(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, user=Depends(current_user)):
    f, t = _dates(from_d, to_d)
    s = sale_scope(user, sale)
    today = work.today().isoformat()
    tcond, tp = task_cond(user, "assigned_to")
    return {"summary": reports.revenue_summary(f, t, s), "birthdays": reports.birthdays(7, s)[:10],
            "journey": reports.order_journey(f, t, s)["funnel"],
            "tasks_today": db.one(f"SELECT COUNT(*) n FROM tasks WHERE status='open' AND due_date=? {tcond}", (today,) + tp)["n"],
            "tasks_overdue": db.one(f"SELECT COUNT(*) n FROM tasks WHERE status='open' AND due_date<? {tcond}", (today,) + tp)["n"]}


@app.get("/api/report/handover")
def r_handover(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, lead: int = 0,
               user=Depends(current_user)):
    """Chia khách: khách của từng sale ở đâu (tự phát triển / được chia / người khác bán / chưa mua) và khách được chia trong kỳ
    — sale bán có bằng người cũ không."""
    f, t = _dates(from_d, to_d)
    return reports.handover(sale_scope(user, sale), f, t, bool(lead))


@app.get("/api/report/sales")
def r_sales(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), user=Depends(current_user)):
    f, t = _dates(from_d, to_d)
    rows = [r for r in reports.customers_by_sale(f, t) if allowed(user, r["sale"])]
    # Chia theo team (bảng Xếp team) và số khách có mua 60 ngày gần nhất (để ẩn người không còn khách mua)
    team = {r["sale"]: (r["team"] or "").strip() for r in db.rows("SELECT sale, team FROM teams")}
    since = (work.today() - timedelta(days=60)).isoformat()
    act = {r["sale"]: r["n"] for r in db.rows(f"""SELECT {reports.sale_expr()} sale, COUNT(DISTINCT i.customer_id) n FROM invoices i
                                                 JOIN customers c ON c.id=i.customer_id WHERE {reports.INV_OK} AND i.purchase_date >= ? GROUP BY 1""", (since,))}
    basis = db.get_meta("report_basis") or "customer"
    for r in rows:
        r["team"] = team.get(r["sale"], "")
        r["buyers_60d"] = act.get(r["sale"], 0)
        r["basis"] = basis
    return rows


@app.get("/api/report/sales/hot")
def r_sales_hot(sale: str, user=Depends(current_user)):
    """Data nóng của một sale: khách có mua trong 60 ngày gần nhất (lần mua gần nhất, số HĐ, doanh số 60 ngày)."""
    if not allowed(user, sale):
        raise HTTPException(403, "Không xem được khách của sale này")
    since = (work.today() - timedelta(days=60)).isoformat()
    return db.rows(f"""SELECT c.id, c.code, c.name, c.contact_number, MAX(i.purchase_date) last, COUNT(*) n,
                       SUM(COALESCE(i.net_total, i.total)) rev FROM invoices i JOIN customers c ON c.id=i.customer_id
                       WHERE {reports.INV_OK} AND i.purchase_date >= ? AND {reports.sale_expr()} = ?
                       GROUP BY c.id ORDER BY rev DESC""", (since, sale))


@app.get("/api/report/trend")
def r_trend(months: int = 12, sale: str = None, user=Depends(current_user)):
    return reports.customer_trend(months, sale_scope(user, sale))


def tf_scope(user, sale, team):
    """Phạm vi sale cho Biến động KH: như sale_scope, thu hẹp thêm theo team nếu chọn."""
    s = sale_scope(user, sale)
    if not (team or "").strip():
        return s
    members = [r["sale"] for r in db.rows("SELECT sale FROM teams WHERE TRIM(team)=?", (team.strip(),))]
    if s is None:
        return members or ["__none__"]
    have = [s] if isinstance(s, str) else list(s)
    return [x for x in have if x in members] or ["__none__"]


@app.get("/api/report/trend/flow")
def r_trend_flow(fm: str = None, tm: str = None, gran: str = "month", sale: str = None, team: str = None, boss: str = "",
                 prov: str = "", cg: str = "", user=Depends(current_user)):
    """Biến động khách chi tiết: dòng khách theo tháng / quý, giữ chân, rời bỏ, tái kích hoạt, theo sale, giữ chân theo tháng mua đầu."""
    return reports.trend_flow(tf_scope(user, sale, team), fm, tm, gran, boss, prov, cg)


@app.get("/api/report/trend/flow/list")
def r_trend_flow_list(kind: str, start: str, end: str, sale: str = None, team: str = None, boss: str = "", prov: str = "",
                      cg: str = "", by: str = None, user=Depends(current_user)):
    if kind not in reports.TF_KINDS or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start or "") or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", end or ""):
        raise HTTPException(400, "Tham số không hợp lệ")
    return reports.trend_flow_list(kind, start, end, tf_scope(user, sale, team), boss, prov, cg, by)


@app.get("/api/report/trend/list")
def r_trend_list(ym: str, kind: str, sale: str = None, user=Depends(current_user)):
    if kind not in reports.TREND_KINDS or not re.fullmatch(r"\d{4}-\d{2}", ym or ""):
        raise HTTPException(400, "Tham số không hợp lệ")
    return reports.trend_list(ym, kind, sale_scope(user, sale))


@app.get("/api/report/customers")
def r_customers(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, user=Depends(current_user)):
    f, t = _dates(from_d, to_d)
    return reports.customer_revenue(f, t, sale_scope(user, sale))


@app.get("/api/report/customers/total")
def r_customers_total(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, user=Depends(current_user)):
    f, t = _dates(from_d, to_d)
    return reports.customer_counts(f, t, sale_scope(user, sale))


@app.get("/api/report/products")
def r_products(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, user=Depends(current_user)):
    f, t = _dates(from_d, to_d)
    return reports.product_velocity(f, t, sale_scope(user, sale))


@app.get("/api/report/journey")
def r_journey(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, user=Depends(current_user)):
    f, t = _dates(from_d, to_d)
    return reports.order_journey(f, t, sale_scope(user, sale))


@app.get("/api/report/journey/job")
def r_journey_job(code: str = None, id: int = None, user=Depends(current_user)):
    """Dòng thời gian của một đơn trên Base (theo mã hoá đơn KiotViet hoặc id nhiệm vụ)."""
    from . import base as base_wf
    if not code and not id:
        raise HTTPException(400, "Thiếu mã hoá đơn")
    sf, sp = reports._sale_filter(sale_scope(user, None))
    return base_wf.job_detail(code, id, sf, sp)


@app.get("/api/sales/map")
def sales_map_get(user=Depends(current_user)):
    if not is_admin(user):
        raise HTTPException(403)
    return json.loads(db.get_meta("sale_map") or "{}")


@app.post("/api/sales/map")
async def sales_map_set(request: Request, user=Depends(current_user)):
    """Gộp hẳn một tên sale sang tên khác, hoặc bỏ tên đó (tên mới rỗng: khách về "(Chưa gán)"). Áp cho cả khách gán tay."""
    if not is_admin(user):
        raise HTTPException(403)
    b = await request.json()
    m = json.loads(db.get_meta("sale_map") or "{}")
    for k, v in (b.get("set") or {}).items():
        m[str(k).strip()] = str(v or "").strip()
    for k in b.get("remove") or []:
        m.pop(k, None)
    db.set_meta("sale_map", json.dumps(m, ensure_ascii=False))
    r = sync.reapply_async()
    return {"ok": True, "map": m, "pending": r != "started"}


@app.get("/api/report/birthdays/month")
def r_birthday_month(ym: str = None, sale: str = None, user=Depends(current_user)):
    return reports.birthday_month(ym, sale_scope(user, sale))


@app.post("/api/report/birthdays/gift")
async def r_birthday_gift(request: Request, user=Depends(current_user)):
    """Ghi theo dõi quà sinh nhật của một khách trong một năm: có tặng không, quà gì, dự trù, tổng chi, VAT, ảnh, hoá đơn."""
    b = await request.json()
    try:
        cid, year = int(b.get("customer_id")), int(b.get("year"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Thiếu khách hoặc năm")
    c = db.one(f"SELECT {reports.sale_expr()} sale FROM customers c WHERE id=?", (cid,))
    if not c or not allowed(user, c["sale"]):
        raise HTTPException(404, "Không tìm thấy khách")

    def money(k):
        try:
            return max(0.0, float(b.get(k) or 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "Số tiền không hợp lệ")

    def link(k):
        """Ảnh / hoá đơn: mỗi dòng một file đã tải lên CRM (/api/files/…) hoặc một đường link; tối đa 8."""
        items = [x.strip() for x in str(b.get(k) or "").splitlines() if x.strip()][:8]
        for v in items:
            if not (re.fullmatch(r"/api/files/[A-Za-z0-9_.-]{20,50}", v) or v.lower().startswith(("http://", "https://"))):
                raise HTTPException(400, "Ảnh / hoá đơn không hợp lệ")
        return "\n".join(items)[:1500]

    vals = (1 if b.get("gift") else 0, (b.get("gift_name") or "").strip()[:200], money("budget"), money("spent"),
            1 if b.get("vat") else 0, link("photo"), link("invoice_link"), (b.get("note") or "").strip()[:1000],
            work.now_s().isoformat(timespec="seconds"), user["display_name"])
    with db.cursor() as con:
        con.execute("""INSERT INTO birthday_gifts(customer_id,year,gift,gift_name,budget,spent,vat,photo,invoice_link,note,updated,updated_by)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(customer_id,year) DO UPDATE SET gift=excluded.gift, gift_name=excluded.gift_name,
            budget=excluded.budget, spent=excluded.spent, vat=excluded.vat, photo=excluded.photo, invoice_link=excluded.invoice_link,
            note=excluded.note, updated=excluded.updated, updated_by=excluded.updated_by""", (cid, year) + vals)
    return {"ok": True}


@app.get("/api/report/products/expiry")
def r_expiry(user=Depends(current_user)):
    return reports.stock_watch()


@app.get("/api/report/products/exclusive/top")
def r_exclusive_top(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, boss: str = "all",
                    grp: str = "all", user=Depends(current_user)):
    """Top 10 khách theo từng thương hiệu độc quyền + tỷ trọng doanh thu từng khách, tỷ trọng từng thương hiệu trong tổng."""
    f, t = _dates(from_d, to_d)
    return reports.exclusive_top(f, t, sale_scope(user, sale), boss, grp=grp)


@app.post("/api/report/products/exclusive/top/brands")
async def r_exclusive_brands(request: Request, user=Depends(current_user)):
    """Thiết lập thương hiệu ở trang Khách mục tiêu (top 10 khách): nhóm ĐQ mới / cũ, ẩn / hiện — người có quyền quản lý dữ liệu."""
    if not is_mgr(user):
        raise HTTPException(403, "Chỉ người có quyền quản lý dữ liệu được thiết lập thương hiệu")
    b = await request.json()
    cfg = reports.save_excl_brands(b.get("brands"))
    live.emit("settings")                            # xoá bộ nhớ đệm báo cáo, trang đang mở tải lại
    return {"ok": True, "cfg": cfg}


@app.get("/api/report/products/exclusive")
def r_exclusive(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, boss: str = "all",
                user=Depends(current_user)):
    f, t = _dates(from_d, to_d)
    return reports.exclusive(f, t, sale_scope(user, sale), boss)


@app.get("/api/report/products/mix")
def r_product_mix(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None, boss: str = "all",
                  user=Depends(current_user)):
    """Tỉ trọng hàng hoá: tổng → ĐQ mới / ĐQ cũ / thông thường / tồn lâu → thương hiệu → mã hàng, so kỳ trước cùng số ngày."""
    f, t = _dates(from_d, to_d)
    try:
        if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", f) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", t)):
            raise ValueError
        df, dt = date.fromisoformat(f), date.fromisoformat(t)
    except ValueError:
        raise HTTPException(400, "Ngày không hợp lệ")
    if dt < df:
        raise HTTPException(400, "Ngày kết thúc nhỏ hơn ngày bắt đầu")
    try:
        df - (dt - df) - timedelta(days=1)          # kỳ trước (cùng số ngày ngay trước, reports._period) phải còn trong lịch
    except OverflowError:
        raise HTTPException(400, "Ngày không hợp lệ")
    return reports.product_mix(f, t, sale_scope(user, sale), boss)


@app.get("/api/report/birthdays")
def r_birthdays(days: int = 30, sale: str = None, user=Depends(current_user)):
    return reports.birthdays(days, sale_scope(user, sale))


@app.get("/api/customers/search")
def c_search(q: str = "", sale: str = None, user=Depends(current_user)):
    """Ô tìm khách — chặn theo trang ở pages_for: có trang về khách thì đủ cột; chỉ có trang chọn khách (Chiến dịch banner, Giá riêng,
    Công việc — vd Marketing) thì dòng rút gọn mã số / mã / tên / sale, không tìm theo SĐT; luôn trong phạm vi sale của người hỏi."""
    return reports.search_customers(q, sale_scope(user, sale), full=sees_customers(user))


@app.get("/api/customers/{cid:int}")                 # :int = chỉ chữ số (1001.0, +1001, 1_001 → 404)
def c_detail(cid: int, user=Depends(current_user)):
    d = reports.customer_detail(cid)
    if not d:
        raise HTTPException(404)
    if not allowed(user, d["customer"]["sale"]):
        raise HTTPException(403)
    return d


@app.post("/api/customers/{cid:int}/sale")
async def c_assign(cid: int, request: Request, user=Depends(current_user)):
    if not is_mgr(user):
        raise HTTPException(403)
    body = await request.json()
    new = (body.get("sale") or "").strip()
    old = db.one("SELECT COALESCE(NULLIF(sale_manual,''), NULLIF(sale_name,'')) s, sale_name FROM customers WHERE id=?", (cid,))
    with db.cursor() as con:
        con.execute("UPDATE customers SET sale_manual=? WHERE id=?", (new, cid))
    if old:
        try:
            sync.log_sale_moves([(cid, old["s"], new or old["sale_name"])], "crm", user.get("display_name") or user["username"])
        except Exception:
            logging.exception("ghi lịch sử đổi sale")
    return {"ok": True}


@app.post("/api/customers/{cid:int}/notes")
async def c_note(cid: int, request: Request, user=Depends(current_user)):
    c = db.one(f"SELECT {reports.sale_expr()} sale FROM customers c WHERE c.id=?", (cid,))
    if not c:
        raise HTTPException(404)
    if not allowed(user, c["sale"]):                # như mở hồ sơ (c_detail): chỉ ghi chú cho khách trong phạm vi sale của mình
        raise HTTPException(403)
    body = await request.json()
    with db.cursor() as con:
        con.execute("INSERT INTO notes(customer_id,created,author,content) VALUES(?,?,?,?)",
                    (cid, work._iso(work.now()), user["display_name"], body.get("content", "")))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Tài khoản & nhóm quyền (chỉ Quản trị)
# ---------------------------------------------------------------------------
def _admin_only(user):
    if not is_admin(user):
        raise HTTPException(403, "Chỉ quản trị được quản lý tài khoản và phân quyền")


def _cash_scope_or_403(user):
    sc = cash_scope(user)
    if not sc:
        raise HTTPException(403, "Chỉ ban giám đốc / kế toán / quản trị xem được sổ quỹ")
    return sc


def _cash_where(sc, alias=""):
    """Phiếu còn hiệu lực trong khoảng ngày; kế toán không có quyền sổ quỹ đầy đủ chỉ thấy phiếu của khách."""
    a = alias + "." if alias else ""
    w = f"{a}trans_date BETWEEN ? AND ? AND COALESCE({a}status,0)=0"
    return w + (f" AND {a}partner_type='C'" if sc == "C" else "")


_CASH_SUM = """COUNT(*) n, COALESCE(SUM(CASE WHEN {a}amount>0 THEN {a}amount END),0) thu,
               COALESCE(SUM(CASE WHEN {a}amount<0 THEN {a}amount END),0) chi"""


@app.get("/api/cashbook/day")
def cashbook_day(d: str, user=Depends(current_user)):
    """Tổng sổ quỹ một ngày (mọi loại phiếu) để đối chiếu với màn Sổ quỹ của KiotViet."""
    sc = _cash_scope_or_403(user)
    d = d[:10]
    w = _cash_where(sc)
    a = (d, d + " 23:59:59")
    tot = db.one(f"SELECT {_CASH_SUM.format(a='')} FROM cashbook WHERE {w}", a)
    return {"d": d, "scope": sc, "total": tot, "synced_at": db.get_meta("cashbook_at"),
            "by_type": db.rows(f"""SELECT COALESCE(partner_type,'') partner_type, COALESCE(cash_group,'') cash_group, {_CASH_SUM.format(a='')}
                                   FROM cashbook WHERE {w} GROUP BY 1,2 ORDER BY ABS(SUM(amount)) DESC""", a),
            "by_branch": db.rows(f"""SELECT b.branch_id, COALESCE(br.name,'') branch, {_CASH_SUM.format(a='b.')}
                                     FROM cashbook b LEFT JOIN branches br ON br.id=b.branch_id
                                     WHERE {_cash_where(sc, 'b')} GROUP BY 1,2""", a),
            "cancelled": db.one("SELECT COUNT(*) n FROM cashbook WHERE trans_date BETWEEN ? AND ? AND COALESCE(status,0)<>0"
                                + (" AND partner_type='C'" if sc == "C" else ""), a)["n"]}


@app.get("/api/cashbook/list")
def cashbook_list(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), group: str = None,
                  pt: str = None, kind: str = None, branch: str = None, user=Depends(current_user)):
    """Danh sách phiếu thu / chi (bấm vào số ở mục Sổ quỹ trang Tổng quan). Cùng quyền với /api/cashbook/summary."""
    sc = _cash_scope_or_403(user)
    f, t = _dates(from_d, to_d)
    w, a = _cash_where(sc, "b"), [f, t + " 23:59:59"]
    if group is not None:
        w += " AND COALESCE(NULLIF(b.cash_group,''),'(Không ghi loại)')=?"
        a.append(group)
    if pt is not None:
        w += " AND COALESCE(b.partner_type,'')=?"
        a.append(pt)
    if branch is not None:
        w += " AND COALESCE(br.name,'(Không rõ chi nhánh)')=?"
        a.append(branch)
    if kind in ("thu", "chi"):
        w += " AND b.amount" + (">0" if kind == "thu" else "<0")
    rows = db.rows(f"""SELECT b.code, b.trans_date, b.amount, COALESCE(b.partner_type,'') partner_type, b.partner_name,
                       COALESCE(NULLIF(b.cash_group,''),'(Không ghi loại)') cash_group, b.method, COALESCE(br.name,'') branch,
                       b.user_name, b.description FROM cashbook b LEFT JOIN branches br ON br.id=b.branch_id
                       WHERE {w} ORDER BY b.trans_date DESC, b.id DESC LIMIT 2001""", tuple(a))
    return {"rows": rows[:2000], "more": len(rows) > 2000, "scope": sc}


@app.get("/api/cashbook/summary")
def cashbook_summary(from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), user=Depends(current_user)):
    """Sổ quỹ thu / chi theo kỳ cho trang Tổng quan: tổng, so kỳ trước, theo ngày, theo loại thu chi, theo chi nhánh.
    Quản trị / BGĐ / kế toán quỹ (quyền cashbook_all): mọi phiếu; kế toán khác: chỉ phiếu của khách."""
    sc = _cash_scope_or_403(user)
    f, t = _dates(from_d, to_d)
    days = (date.fromisoformat(t) - date.fromisoformat(f)).days + 1
    pf = (date.fromisoformat(f) - timedelta(days=days)).isoformat()
    pt = (date.fromisoformat(f) - timedelta(days=1)).isoformat()
    w = _cash_where(sc)
    a = (f, t + " 23:59:59")
    q = lambda sql, args=a: db.rows(sql, args)
    return {"from": f, "to": t, "scope": sc, "synced_at": db.get_meta("cashbook_at"),
            "total": db.one(f"SELECT {_CASH_SUM.format(a='')} FROM cashbook WHERE {w}", a),
            "prev": db.one(f"SELECT {_CASH_SUM.format(a='')} FROM cashbook WHERE {w}", (pf, pt + " 23:59:59")),
            "daily": q(f"SELECT substr(trans_date,1,10) d, {_CASH_SUM.format(a='')} FROM cashbook WHERE {w} GROUP BY 1 ORDER BY 1"),
            "by_group": q(f"""SELECT COALESCE(partner_type,'') partner_type, COALESCE(NULLIF(cash_group,''),'(Không ghi loại)') cash_group,
                              {_CASH_SUM.format(a='')} FROM cashbook WHERE {w} GROUP BY 1,2 ORDER BY ABS(SUM(amount)) DESC"""),
            "by_method": q(f"""SELECT COALESCE(NULLIF(method,''),'(khác)') method, {_CASH_SUM.format(a='')}
                               FROM cashbook WHERE {w} GROUP BY 1 ORDER BY ABS(SUM(amount)) DESC"""),
            "by_branch": q(f"""SELECT COALESCE(br.name,'(Không rõ chi nhánh)') branch, {_CASH_SUM.format(a='b.')}
                               FROM cashbook b LEFT JOIN branches br ON br.id=b.branch_id
                               WHERE {_cash_where(sc, 'b')} GROUP BY 1 ORDER BY SUM(ABS(b.amount)) DESC""")}


@app.get("/api/users")
def users_list(user=Depends(current_user)):
    _admin_only(user)
    return {"users": db.rows("""SELECT username, display_name, role, dept, sale_name, COALESCE(active,1) active, created, last_login
                                FROM crm_users ORDER BY role, username"""),
            "roles": [{**r, "lv": {k: level_of(k, r["pages"], r["perms"]) for k in LEVELS}} for r in roles_list()], "pages": [p for p in PAGES if p != "settings"], "perms": PERMS, "scopes": SCOPES, "wf_access": wf_strict(),
            "lvs": [{"key": k, "name": n, "hint": h, "opts": [{"code": c, "name": x} for c, x, _ in o]} for k, (n, h, o) in LEVELS.items()],
            "lv_keep": LEVEL_KEEP, "lv_perms": sorted(set().union(*LEVEL_PERMS.values())),
            "depts": events.DEPTS, "role_dept": ROLE_DEPT, "admin_user": config.ADMIN_USER, "me": user["username"]}


@app.post("/api/users")
async def users_save(request: Request, user=Depends(current_user)):
    _admin_only(user)
    b = await request.json()
    name = (b.get("username") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{2,40}", name):
        raise HTTPException(400, "Tên đăng nhập 2–40 ký tự: chữ không dấu, số, dấu chấm, gạch dưới hoặc gạch ngang")
    if name.lower() == config.ADMIN_USER.lower():
        raise HTTPException(400, "Trùng tên tài khoản quản trị gốc")
    with db.cursor() as con:
        old = con.execute("SELECT * FROM crm_users WHERE username=?", (name,)).fetchone()
        if b.get("delete"):
            if name == user["username"]:
                raise HTTPException(400, "Không tự xoá tài khoản đang đăng nhập")
            con.execute("DELETE FROM crm_users WHERE username=?", (name,))
            return {"ok": True}
        if b.get("create") and old:
            raise HTTPException(400, "Tên đăng nhập đã có, chọn tên khác")
        role = b.get("role") or (old["role"] if old else "sale")
        r = con.execute("SELECT * FROM roles WHERE code=?", (role,)).fetchone()
        if not r:
            raise HTTPException(400, "Nhóm quyền không tồn tại")
        keep = lambda k, default=None: b[k] if k in b else (old[k] if old else default)   # sửa một phần: ô không gửi thì giữ nguyên
        sale = (keep("sale_name") or "").strip() or None
        if role != "admin" and r["scope"] in ("own", "team") and not sale:
            raise HTTPException(400, f"Nhóm “{r['name']}” xem dữ liệu theo sale — chọn tên sale cho tài khoản")
        active = 0 if keep("active", 1) in (False, 0, "0") else 1
        if not active and name == user["username"]:
            raise HTTPException(400, "Không tự khoá tài khoản đang đăng nhập")
        pw = b.get("password") or ""
        if pw and len(pw) < 6:
            raise HTTPException(400, "Mật khẩu tối thiểu 6 ký tự")
        if not old and not pw:
            raise HTTPException(400, "Nhập mật khẩu cho tài khoản mới")
        dept = keep("dept") if keep("dept") in events.DEPTS else ROLE_DEPT.get(role, "")
        need = [LEVELS[k][0] for k in LEVELS if level_of(k, json.loads(r["pages"] or "[]"), json.loads(r["perms"] or "[]")) == "dept"]
        if role != "admin" and need and not dept and active:
            raise HTTPException(400, f"Nhóm “{r['name']}” xem {' và '.join(need)} theo phòng: chọn phòng ban cho tài khoản")
        vals = ((keep("display_name") or "").strip() or name, role, dept, sale, active)
        if old:
            con.execute("UPDATE crm_users SET display_name=?, role=?, dept=?, sale_name=?, active=?"
                        + (", password=?, ver=COALESCE(ver,0)+1" if pw else "") + " WHERE username=?",
                        vals + ((hash_pw(pw),) if pw else ()) + (name,))
        else:
            con.execute("INSERT INTO crm_users(display_name,role,dept,sale_name,active,username,password,ver,created) VALUES(?,?,?,?,?,?,?,0,?)",
                        vals + (name, hash_pw(pw), work.now_s().isoformat(timespec="seconds")))
    return {"ok": True}


@app.get("/api/roles")
def roles_get(user=Depends(current_user)):
    _admin_only(user)
    return roles_list()


@app.post("/api/roles")
async def roles_save(request: Request, user=Depends(current_user)):
    """Lưu một hoặc nhiều nhóm quyền ({roles: [...]}), tạo nhóm mới, hoặc xoá nhóm tự tạo ({delete: mã}).
    Mức Quy trình / Bài Học gửi ở lv = {wf, ls}; wf_on = true: cho bảng quyền Quy trình có hiệu lực luôn trong lần lưu này."""
    _admin_only(user)
    b = await request.json()
    with db.cursor() as con:
        if b.get("delete"):
            r = con.execute("SELECT builtin FROM roles WHERE code=?", (b["delete"],)).fetchone()
            if not r:
                raise HTTPException(404, "Không tìm thấy nhóm quyền")
            if r["builtin"]:
                raise HTTPException(400, "Nhóm có sẵn không xoá được, chỉ chỉnh quyền")
            n = con.execute("SELECT COUNT(*) FROM crm_users WHERE role=?", (b["delete"],)).fetchone()[0]
            if n:
                raise HTTPException(400, f"Còn {n} tài khoản thuộc nhóm này — chuyển họ sang nhóm khác trước")
            con.execute("DELETE FROM roles WHERE code=?", (b["delete"],))
            return {"ok": True}
        if b.get("wf_on") is True:
            workflow.access_keep(con)
        for x in b.get("roles") or [b]:
            name = (x.get("name") or "").strip()
            if not name:
                raise HTTPException(400, "Nhập tên nhóm quyền")
            code = x.get("code")
            if code == "admin":
                continue                       # Quản trị luôn có toàn quyền
            was = con.execute("SELECT pages, perms FROM roles WHERE code=?", (code,)).fetchone() if code else None
            pages, perms = [p for p in x.get("pages") or [] if p in PAGES and p != "settings"], [p for p in x.get("perms") or [] if p in PERMS]
            if isinstance(x.get("lv"), dict):
                pages, perms = set_levels(pages, perms, x["lv"], (json.loads(was["pages"] or "[]"), json.loads(was["perms"] or "[]")) if was else None)
            vals = (name, json.dumps(pages), x.get("scope") if x.get("scope") in SCOPES else "own", json.dumps(perms))
            if was:
                con.execute("UPDATE roles SET name=?, pages=?, scope=?, perms=? WHERE code=?", vals + (code,))
            else:
                base = code = slug(name)
                i = 2
                while con.execute("SELECT 1 FROM roles WHERE code=?", (code,)).fetchone():
                    code, i = f"{base}_{i}", i + 1
                con.execute("INSERT INTO roles(name,pages,scope,perms,code,builtin,position) VALUES(?,?,?,?,?,0,99)", vals + (code,))
    workflow._pcache.clear()               # quyền mới có hiệu lực ngay ở Quy trình
    return {"ok": True, "roles": roles_list()}


@app.get("/api/aliases")
def aliases_list(user=Depends(current_user)):
    rows = db.rows("SELECT alias, sale_name FROM sale_aliases ORDER BY alias")
    raw = db.rows("SELECT sale_name AS s, COUNT(*) n FROM customers WHERE sale_name IS NOT NULL AND sale_name<>'' GROUP BY 1 ORDER BY 2 DESC")
    return {"aliases": rows, "detected": raw, "unknown": sync.unknown_suffixes()}


@app.post("/api/aliases")
async def aliases_save(request: Request, user=Depends(current_user)):
    if not is_mgr(user):
        raise HTTPException(403)
    b = await request.json()
    alias = (b.get("alias") or "").strip()
    if not alias:
        raise HTTPException(400, "Thiếu bí danh")
    with db.cursor() as con:
        if b.get("delete"):
            con.execute("DELETE FROM sale_aliases WHERE alias=?", (alias,))
        else:
            con.execute("INSERT OR REPLACE INTO sale_aliases(alias,sale_name) VALUES(?,?)", (alias, (b.get("sale_name") or "").strip()))
    # áp dụng cho dữ liệu hiện có (chạy nền; nếu đang đồng bộ thì hoãn tới cuối kỳ)
    r = sync.reapply_async()
    return {"ok": True, "pending": r != "started"}


# ---------------------------------------------------------------------------
# Excel export
# ---------------------------------------------------------------------------
M, P = excel.MONEY, excel.PCT


def _cust_rows_xl(f, t, s):
    """Dòng xuất Excel Doanh số KH: tách doanh số theo nhóm hàng ra từng cột."""
    rows = reports.customer_revenue(f, t, s, 5000)
    for r in rows:
        for i, (k, _) in enumerate(reports.CAT_KEYS):
            r[f"cat_{k}"] = (r.get("cats") or [0] * 4)[i] or None
            r[f"catp_{k}"] = (r.get("cats_prev") or [0] * 4)[i] or None
    return rows


@app.get("/api/export/{report}")
def export(report: str, from_d: str = Query(None, alias="from"), to_d: str = Query(None, alias="to"), sale: str = None,
           months: int = 12, days: int = 30, ym: str = None, kind: str = None, grp: str = None, program: str = None,
           until: str = None, fm: str = None, tm: str = None, gran: str = "month", team: str = None, boss: str = "",
           prov: str = "", cg: str = "", start: str = None, end: str = None, by: str = None, user=Depends(current_user)):
    # Thưởng chiến dịch: ai xem được trang thì xuất được (quyền trang kiểm ở EXPORT_PAGES), không cần quyền "Xuất Excel"
    if not can(user, "export") and report not in ("campaign", "campaign_detail"):
        raise HTTPException(403, "Tài khoản chưa được cấp quyền xuất Excel")
    f, t = _dates(from_d, to_d)
    s = sale_scope(user, sale)
    sheets = []
    if report == "sales":
        rows = [r for r in reports.customers_by_sale(f, t) if allowed(user, r["sale"])]
        sheets.append(("Khach theo sale", [("sale", "Sale"), ("total_customers", "Tổng KH"), ("new_customers", "KH mới"),
                        ("new_customers_prev", "KH mới kỳ trước"), ("buying_customers", "KH có mua"), ("buying_customers_prev", "KH có mua kỳ trước"),
                        ("customer_growth", "Tăng/giảm KH %", P), ("first_time_buyers", "Mua lần đầu"), ("gained_vs_prev", "KH quay lại/mới"),
                        ("lost_vs_prev", "KH mất so kỳ trước"), ("churned", "KH ngừng mua"), ("returned", "Hàng trả", M), ("revenue", "Doanh số", M),
                        ("revenue_prev", "Doanh số kỳ trước", M), ("revenue_growth", "Tăng/giảm DS %", P), ("invoices", "Số HĐ"), ("avg_invoice", "TB/HĐ", M)], rows))
    elif report == "trend" and fm:            # trang Biến động KH (bản chi tiết, theo bộ lọc đang chọn)
        d = reports.trend_flow(tf_scope(user, sale, team), fm, tm, gran, boss, prov, cg)
        cols = [("label", "Kỳ"), ("created", "KH tạo mới"), ("new", "Khách mới"), ("first", "Mua lần đầu"), ("newh", "Khách cũ giao lại"),
                ("active", "KH có mua"), ("regular", "Quay lại đều"),
                ("reactivated", "Tái kích hoạt"), ("lost", "KH ngừng mua"), ("alive", "KH còn mua đầu kỳ"), ("churn_rate", "Tỷ lệ rời bỏ", P),
                ("retention", "Giữ chân so kỳ trước", P), ("revenue", "Doanh số", M), ("rev_new", "DS khách mới", M),
                ("rev_reactivated", "DS khách tái kích hoạt", M), ("orders", "Số đơn"), ("arpu", "DS / khách", M)]
        pct = lambda rows: [{**r, **{k: (round(r[k] * 100, 1) if r.get(k) is not None else None) for k in ("churn_rate", "retention")}}
                            for r in rows]                       # noqa: E731  — cột % (PCT) nhận số phần trăm, không phải tỉ lệ
        sheets.append(("Bien dong theo ky", cols, pct(d["periods"])))
        sheets.append(("Theo sale", [("sale", "Sale"), ("team", "Team")] + [c for c in cols[1:] if c[0] not in ("rev_new", "rev_reactivated")],
                       pct(d["by_sale"])))
    elif report == "trend_flow_list":
        if kind not in reports.TF_KINDS or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start or "") or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", end or ""):
            raise HTTPException(400, "Tham số không hợp lệ")
        sheets.append((reports.TF_KINDS[kind][:28], [("code", "Mã KH"), ("name", "Tên KH"), ("contact_number", "SĐT"), ("sale", "Sale"),
                        ("prov", "Tỉnh / thành"), ("created_date", "Ngày tạo"), ("revenue", "Doanh số trong kỳ", M), ("invoices", "Số HĐ trong kỳ"),
                        ("first_purchase", "Mua lần đầu"), ("last_purchase", "Mua gần nhất"), ("days_since_last", "Số ngày chưa mua"),
                        ("lifetime_revenue", "DS tích luỹ", M), ("lifetime_invoices", "HĐ tích luỹ"), ("debt", "Công nợ", M)],
                       reports.trend_flow_list(kind, start, end, tf_scope(user, sale, team), boss, prov, cg, by)))
    elif report == "trend":
        sheets.append(("Bien dong KH", [("ym", "Tháng"), ("new_customers", "KH mới"), ("first_buyers", "Mua lần đầu"), ("active_customers", "KH có mua"),
                        ("returning_customers", "KH quay lại"), ("lost_customers", "KH ngừng mua"), ("net_change", "Tăng/giảm ròng"),
                        ("cumulative_customers", "Tổng KH đầu kỳ"), ("returned", "Hàng trả", M), ("revenue", "Doanh số", M)], reports.customer_trend(months, s)))
    elif report == "trend_list":
        if kind not in reports.TREND_KINDS or not re.fullmatch(r"\d{4}-\d{2}", ym or ""):
            raise HTTPException(400, "Tham số không hợp lệ")
        sheets.append((f"{kind} {ym}", [("code", "Mã KH"), ("name", "Tên KH"), ("contact_number", "SĐT"), ("sale", "Sale"),
                        ("created_date", "Ngày tạo"), ("revenue", f"Doanh số tháng {ym[5:]}/{ym[:4]}", M), ("invoices", "Số HĐ trong tháng"),
                        ("first_purchase", "Mua lần đầu"), ("last_purchase", "Mua gần nhất"), ("days_since_last", "Số ngày chưa mua"),
                        ("lifetime_revenue", "DS tích luỹ", M), ("lifetime_invoices", "HĐ tích luỹ"), ("debt", "Công nợ", M)],
                       reports.trend_list(ym, kind, s)))
    elif report == "customers":
        sheets.append(("Doanh so KH", [("code", "Mã KH"), ("name", "Tên KH"), ("contact_number", "SĐT"), ("sale", "Sale"), ("segment", "Phân nhóm"),
                        ("returned", "Hàng trả", M), ("revenue", "Doanh số", M), ("invoices", "Số HĐ"), ("revenue_prev", "DS kỳ trước", M), ("growth", "Tăng/giảm %", P),
                        ("lifetime_revenue", "DS tích luỹ", M), ("lifetime_invoices", "HĐ tích luỹ"), ("last_purchase", "Mua gần nhất"),
                        ("days_since_last", "Số ngày chưa mua"), ("debt", "Công nợ", M), ("groups", "Nhóm KH")]
                       + [(f"cat_{k}", f"DS {lb.lower()}", M) for k, lb in reports.CAT_KEYS]
                       + [(f"catp_{k}", f"Kỳ trước: {lb.lower()}", M) for k, lb in reports.CAT_KEYS], _cust_rows_xl(f, t, s)))
    elif report == "products":
        sheets.append(("Hang nhanh cham", [("code", "Mã hàng"), ("name", "Tên hàng"), ("category_name", "Nhóm hàng"), ("speed", "Tốc độ"),
                        ("qty", "SL bán"), ("qty_returned", "SL trả"), ("qty_prev", "SL kỳ trước"), ("growth", "Tăng/giảm %", P), ("returned", "Hàng trả", M), ("revenue", "Doanh số", M), ("qty_per_day", "SL/ngày"),
                        ("on_hand", "Tồn kho"), ("days_of_stock", "Ngày tồn còn"), ("reorder_qty", "Đề xuất nhập (đủ 30 ngày)"), ("stock_value", "Giá trị tồn", M), ("last_sold", "Bán gần nhất"),
                        ("days_since_sold", "Ngày chưa bán")], reports.product_velocity(f, t, s)))
    elif report == "journey":
        j = reports.order_journey(f, t, s)
        sheets.append(("Theo nhan vien ban", [("sale", "Nhân viên"), ("n", "HĐ"), ("done", "Hoàn thành"), ("cancelled", "Hủy"), ("customers", "KH"), ("total", "Doanh số", M), ("unpaid", "Chưa ghi nhận thu", M)], j["inv_by_sale"]))
        sheets.append(("Theo kho", [("branch", "Kho"), ("n", "HĐ"), ("total", "Doanh số", M)], j["by_branch"]))
        sheets.append(("Trang thai don", [("label", "Trạng thái"), ("n", "Số đơn"), ("total", "Giá trị", M)], j["orders"]))
        sheets.append(("Trang thai hoa don", [("label", "Trạng thái"), ("n", "Số HĐ"), ("total", "Giá trị", M)], j["invoices"]))
        sheets.append(("Giao hang", [("label", "Trạng thái giao"), ("n", "Số HĐ"), ("total", "Giá trị", M)], j["delivery"]))
        sheets.append(("Theo sale", [("sale", "Sale"), ("n", "Đơn"), ("done", "Hoàn thành"), ("cancelled", "Hủy"), ("pending", "Đang xử lý"), ("total", "Giá trị HT", M)], j["by_sale"]))
        sheets.append(("Don dang ket", [("code", "Mã đơn"), ("purchase_date", "Ngày"), ("customer_name", "Khách"), ("sold_by_name", "Sale"), ("status", "Trạng thái"),
                        ("delivery_status_value", "Giao hàng"), ("age_days", "Số ngày"), ("total", "Giá trị", M)], j["stuck"]))
    elif report == "campaign":
        sheets.append(("Thuong chien dich", [("stt", "STT"), ("grp", "Khách / Team"), ("codes", "Mã KH"), ("owner", "Phụ trách"),
                        ("program", "Chương trình"), ("reward", "Thưởng"), ("registered", "Số khách ĐK"), ("start", "Bắt đầu"),
                        ("carry", "Dư mang sang", M), ("qty", "Số lượng tính", M), ("amount", "Doanh số", M),
                        ("transfer", "Chia (−) / nhận (+)", M), ("transfer_note", "Chia / nhận với"),
                        ("value", "Số thực đạt", M), ("result", "Kết quả"), ("gift", "Quy đổi quà"),
                        ("gap", "Còn thiếu", M), ("next", "Tới mốc"), ("last", "Đơn gần nhất"),
                        ("paid", "Đã trả thưởng"), ("note", "Ghi chú")], campaign.export_sheets(user, until)))
        T = campaign.sheet_tables(user, until)["detail"]                 # mọi dòng hàng được tính (kể cả dư, chia / nhận)
        sheets.append(("Chi tiet dong hang", [(str(i), h, M if h in ("SỐ LƯỢNG", "SỐ LƯỢNG TÍNH", "DOANH SỐ") else None)
                                              for i, h in enumerate(T[0])],
                       [{str(i): v for i, v in enumerate(r)} for r in T[1:]]))
    elif report == "campaign_detail":
        d = campaign.campaign_detail(grp or "", program or "", until, user)
        kind = {"carry": "Dư kỳ trước", "transfer": "Chia doanh số", "return": "Trả hàng"}
        cols = [("d", "Ngày"), ("code", "Mã HĐ"), ("kind", "Loại"), ("customer", "Khách"), ("cc", "Mã KH"), ("pn", "Sản phẩm / nội dung"),
                ("q", "Số lượng", M), ("k", "Hệ số"), ("qk", "Số lượng tính", M), ("amt", "Doanh số", M), ("moved", "Ghi chú")]
        conv = lambda L: [{"d": (x.get("d") or "")[:16], "code": x.get("code") or "", "kind": kind.get(x["kind"]) or ("Hoá đơn sửa" if x.get("edited") else "Bán"),
                           "customer": x.get("member") or x.get("customer") or "", "cc": x.get("cc") or "", "pn": x.get("pn") or "",
                           "q": x.get("q"), "k": x.get("k"), "qk": (x.get("q") or 0) * (x.get("k") or 1), "amt": x.get("amt"),
                           "moved": ("Đã chia sang " + x["moved"]) if x.get("moved") else (d["prog_names"].get(x.get("prog"), "") if x.get("prog") else "")}
                          for x in L]
        safe = re.sub(r"[\\/*?:\[\]]", " ", f"{d['name']} - {grp}")[:31]
        sheets.append((safe, cols, conv(d["rows"])))
        if d["others"]:
            sheets.append(("Ma hang khac (chi xem)", cols, conv(d["others"])))
    elif report == "debts":
        d = reports.debt_aging(s, ym)
        mm = f"{d['ym'][5:]}/{d['ym'][:4]}"
        sheets.append(("Cong no", [("code", "Mã KH"), ("name", "Tên KH"), ("contact_number", "SĐT"), ("sale", "Sale"),
                        ("opening", f"Nợ đầu tháng {mm}", M), ("bought", "Mua trong tháng", M), ("returned", "Trả hàng", M),
                        ("paid", "Đã thanh toán", M), ("closing", "Còn nợ cuối tháng" if not d["is_current"] else "Còn nợ hiện tại", M),
                        ("oldest_date", "Ngày nợ (HĐ cũ nhất còn nợ)"), ("term", "Hạn nợ (ngày)"), ("due_date", "Ngày đến hạn"),
                        ("overdue", "Quá hạn (tiền)", M), ("overdue_days", "Quá hạn (ngày)"),
                        ("b0", "0-30 ngày", M), ("b1", "31-60 ngày", M), ("b2", "61-90 ngày", M), ("b3", "Trên 90 ngày", M),
                        ("last_pay", "Thanh toán gần nhất"), ("last_purchase", "Mua gần nhất"),
                        ("days_since_last", "Số ngày chưa mua")], d["rows"]))
        sheets.append(("Theo sale", [("sale", "Sale"), ("customers", "Số KH còn nợ"), ("opening", "Nợ đầu tháng", M),
                        ("bought", "Mua trong tháng", M), ("returned", "Trả hàng", M), ("paid", "Đã thanh toán", M),
                        ("debt", "Còn nợ hiện tại", M), ("overdue", "Quá hạn", M), ("b0", "0-30 ngày", M),
                        ("b1", "31-60 ngày", M), ("b2", "61-90 ngày", M), ("b3", "Trên 90 ngày", M)], d["by_sale"]))
    elif report == "board":
        if not is_mgr(user):
            raise HTTPException(403)
        basis = db.get_meta("report_basis") or "customer"
        b = reports.sales_board(f, t, basis)
        cols = ([("team", "Team"), ("sale", "Sale"), ("target", "Mục tiêu", M), ("rev_sale", "DS khách sale", M)]
                + [x for k, lbl in reports.CAT_KEYS for x in ((k, lbl, M), (k + "_pct", "% " + lbl, P))]
                + [("new_customer_rev", "Bán cho KH mới", M), ("new_customer_pct", "% KH mới", P),
                   ("rev_boss", "DS khách sếp", M), ("gross", "Doanh số bán", M), ("returns", "Hàng trả", M),
                   ("cancelled", "HĐ huỷ", M), ("cancelled_n", "Số HĐ huỷ"),
                   ("total", "TỔNG", M), ("pct", "% KPI", P), ("status", "Tình trạng"),
                   ("prev", "Kỳ trước", M), ("invoices", "Số HĐ"), ("customers", "Số KH")])
        sheets.append(("Bang doanh so", cols, b["rows"]))
        tcols = ([("team", "Team"), ("target", "Mục tiêu", M), ("rev_sale", "DS khách sale", M)]
                 + [(k, lbl, M) for k, lbl in reports.CAT_KEYS]
                 + [("new_customer_rev", "Bán cho KH mới", M), ("rev_boss", "DS khách sếp", M),
                    ("gross", "Doanh số bán", M), ("returns", "Hàng trả", M),
                    ("cancelled", "HĐ huỷ", M), ("cancelled_n", "Số HĐ huỷ"),
                    ("total", "TỔNG", M), ("pct", "% KPI", P), ("status", "Tình trạng")])
        sheets.append(("Tong team", tcols, b["teams"]))
        sheets.append(("HD da huy", [("code", "Mã HĐ"), ("d", "Ngày"), ("customer", "Khách hàng"),
                                     ("sale", "Người bán"), ("total", "Giá trị", M)],
                       reports.cancelled_invoices(f, t)))
    elif report == "birthday_gifts":
        d = reports.birthday_month(ym, s)
        rows = [dict(r, gift_txt="Có" if r["gift"] else "", vat_txt="Có" if r["vat"] else "") for r in d["rows"] if kind != "gift" or r["gift"]]
        sheets.append((f"Qua sinh nhat {d['ym']}", [("birthday_ddmm", "Sinh nhật"), ("code", "Mã KH"), ("name", "Tên KH"), ("contact_number", "SĐT"),
                        ("sale", "Sale"), ("revenue_12m", "DS 12 tháng", M), ("lifetime_revenue", "DS tích luỹ", M), ("gift_txt", "Tặng quà"),
                        ("gift_name", "Quà tặng"), ("budget", "Dự trù", M), ("spent", "Tổng chi", M), ("vat_txt", "Có VAT"),
                        ("photo", "Link ảnh"), ("invoice_link", "Link hoá đơn"), ("note", "Ghi chú"), ("updated_by", "Người cập nhật")], rows))
    elif report == "exclusive":
        d = reports.exclusive(f, t, s, kind or "all")
        Q = [("new_qty", "SL độc quyền mới"), ("new_rev", "DT độc quyền mới", M), ("old_qty", "SL độc quyền cũ"),
             ("old_rev", "DT độc quyền cũ", M), ("qty", "Tổng SL"), ("rev", "Tổng doanh thu", M),
             ("ret_qty", "SL hàng trả (chỉ xem)"), ("ret_rev", "Tiền hàng trả (chỉ xem)", M), ("can_n", "Số đơn huỷ (chỉ xem)"), ("can_rev", "Tiền đơn huỷ (chỉ xem)", M)]
        X = [("ret_qty", "SL hàng trả (chỉ xem)"), ("ret_rev", "Tiền hàng trả (chỉ xem)", M), ("can_n", "Số đơn huỷ (chỉ xem)"), ("can_rev", "Tiền đơn huỷ (chỉ xem)", M)]
        sheets.append(("Tong hop", [("label", "Nhóm hàng"), ("products", "Số mã có bán"), ("customers", "Số khách mua"), ("qty", "Số lượng"),
                        ("rev", "Doanh thu", M)] + X, d["groups"] + [dict(d["total"], label="TỔNG")]))
        sheets.append(("Theo thang", [("ym", "Tháng")] + Q, d["months"]))
        rows = []
        for T in d["teams"]:
            rows.append(dict(T, team="TEAM " + T["team"], sale="TỔNG TEAM"))
            rows += T["sales"]
        rows.append(dict(d["total"], team="TỔNG CỘNG", sale=""))
        sheets.append(("Theo team - sale", [("team", "Team"), ("sale", "Sale")] + Q + [("boss_rev", "Trong đó khách sếp", M)], rows))
        rows = []
        for T in d["teams"]:
            for S in T["sales"]:
                for ym in sorted(S["by_month"]):
                    rows.append(dict(S["by_month"][ym], team=S["team"], sale=S["sale"], ym=ym))
        sheets.append(("Sale theo thang", [("ym", "Tháng"), ("team", "Team"), ("sale", "Sale")] + Q, rows))
        sheets.append(("Theo thuong hieu", [("group_label", "Nhóm hàng"), ("brand", "Thương hiệu"), ("products", "Số mã"), ("qty", "Số lượng"),
                        ("rev", "Doanh thu", M)] + X, d["brands"]))
        sheets.append(("Theo ma hang", [("code", "Mã hàng"), ("name", "Tên hàng"), ("group_label", "Nhóm hàng"), ("brand", "Thương hiệu"),
                        ("qty", "Số lượng"), ("price", "Giá bán TB", M), ("rev", "Doanh thu", M), ("invoices", "Số dòng HĐ")] + X, d["products"]))
        sheets.append(("Don huy", [("code", "Mã HĐ huỷ"), ("date", "Ngày"), ("customer", "Khách"), ("sale", "Sale"), ("qty", "SL hàng ĐQ"),
                        ("rev", "Tiền hàng ĐQ", M), ("replaced_by", "Đơn sửa thay thế")], d["cancelled"]))
    elif report == "expiry":
        d = reports.stock_watch()
        band = {k: v["label"] for k, v in d["bands"].items()}
        sheets.append(("Can date", [("code", "Mã hàng"), ("name", "Tên hàng"), ("category_name", "Nhóm hàng"), ("trade_mark", "Thương hiệu / nhãn"),
                        ("batch", "Lô"), ("expire_date", "Hạn sử dụng"), ("days_left", "Còn (ngày)"), ("band_txt", "Tình trạng"),
                        ("on_hand", "Tồn lô"), ("value", "Giá trị tồn", M), ("qty_per_day", "Bán/ngày (30 ngày)"),
                        ("sell_days", "Bán hết sau (ngày)"), ("unsold", "Dự kiến còn lại khi hết hạn"), ("last_sold", "Bán gần nhất")],
                       [dict(b, band_txt=band[b["band"]]) for b in d["batches"]]))
        sheets.append(("Ton lau", [("code", "Mã hàng"), ("name", "Tên hàng"), ("category_name", "Nhóm hàng"), ("trade_mark", "Thương hiệu / nhãn"),
                        ("on_hand", "Tồn"), ("value", "Giá trị tồn", M), ("last_sold", "Bán gần nhất"), ("days_since_sold", "Số ngày chưa bán"),
                        ("created_date", "Ngày tạo mã"), ("expire_date", "Hạn gần nhất")], d["stale"]))
        sheets.append(("Chua co lo han", [("code", "Mã hàng"), ("name", "Tên hàng"), ("trade_mark", "Thương hiệu / nhãn"), ("on_hand", "Tồn"),
                        ("value", "Giá trị tồn", M)], d["no_batch"]))
    elif report == "birthdays":
        sheets.append(("Sinh nhat", [("next_birthday", "Ngày SN"), ("days_until", "Còn (ngày)"), ("code", "Mã KH"), ("name", "Tên"), ("contact_number", "SĐT"),
                        ("age", "Tuổi"), ("sale", "Sale"), ("last_purchase", "Mua gần nhất"), ("lifetime_revenue", "DS tích luỹ", M)], reports.birthdays(days, s)))
    else:
        raise HTTPException(404)
    buf = excel.to_xlsx(sheets)
    name = f"{report}_{f}_{t}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename={name}"})


# ---------------------------------------------------------------------------
@app.get("/health")
def health():
    """Điểm ping để giữ web không ngủ (UptimeRobot / cron-job.org gọi mỗi 5 phút)."""
    return {"ok": True, "syncing": sync.state["running"], "last_sync": db.get_meta("last_sync"), "test": config.TEST_MODE}


TEST_RIBBON = ('<div id="testRibbon" style="position:fixed;top:0;left:50%;transform:translateX(-50%);z-index:90;background:#f59e0b;'
               'color:#111;font:600 12px/1.7 system-ui,sans-serif;padding:1px 14px;border-radius:0 0 10px 10px;pointer-events:none;'
               'box-shadow:0 2px 8px rgba(0,0,0,.2);white-space:nowrap;max-width:96vw;overflow:hidden;text-overflow:ellipsis">'
               'BẢN THỬ · dữ liệu chép từ bản thật lúc khởi động · sửa gì cũng không vào bản thật, không gửi Zalo / Google Sheet</div>')


@app.get("/")
def index():
    # luôn tải trang mới nhất sau mỗi lần cập nhật CRM, tránh trình duyệt giữ bản cũ
    headers = {"Cache-Control": "no-cache, must-revalidate"}
    if config.TEST_MODE:             # bản thử: dải "BẢN THỬ" trên cùng mọi trang, tên tab có [THỬ]
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        html = html.replace("<title>", "<title>[THỬ] ", 1).replace("<body>", "<body>" + TEST_RIBBON, 1)
        return HTMLResponse(html, headers=headers)
    return FileResponse(STATIC / "index.html", headers=headers)


@app.get("/sw.js")
def service_worker():
    """Service worker ở gốc trang (để nhận thông báo đẩy cho cả CRM)."""
    return FileResponse(STATIC / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/manifest.webmanifest")
def manifest():
    """Thêm CRM vào màn hình chính như một ứng dụng (iPhone cần cái này mới nhận được thông báo đẩy)."""
    return JSONResponse({"name": "LB Global CRM", "short_name": "LB CRM", "lang": "vi", "start_url": "/", "scope": "/",
                         "display": "standalone", "background_color": "#0e0e10", "theme_color": "#0e0e10",
                         "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                                   {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                                   {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]},
                        media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.on_event("startup")
def startup():
    backup.restore_db()      # lấy lại toàn bộ DB nếu ổ đĩa vừa bị xoá
    db.init()
    backup.restore()
    seed_roles()
    ai.init()
    live.bind_loop()
    try:
        campaign.fill_stt()
    except Exception:
        logging.exception('fill_stt')
    live.on_emit(lambda ev: _RC.clear() if ev['area'] in ('kiot', 'settings', 'customers', 'debts', 'kpi') else None)
    tools.seed()
    try:
        notify.cleanup()                 # thông báo cũ hơn 30 ngày
    except Exception:
        logging.exception("notify.cleanup")
    work.seed()
    rooms.seed()
    timesheet.seed()
    workflow.seed()
    rq.seed()
    events.upgrade()
    lessons_review.fill()
    with db.cursor() as con:
        lessons_trash.purge(con)         # bài góp đã xoá quá 30 ngày
    try:
        n = care.upgrade()            # khách mới từ sự kiện → chiến dịch đi tương tác (chạy lại không sinh trùng)
        if n:
            logging.info("care.upgrade: chuyển %d khách từ sự kiện sang chiến dịch đi tương tác", n)
    except Exception:
        logging.exception("care.upgrade")
    cd = db.get_meta("churn_days")
    if cd:
        config.CHURN_DAYS = int(cd)
    if config.TEST_MODE:             # bản thử: không tự đồng bộ KiotViet, không gửi bản tin sáng (vẫn bấm Đồng bộ tay được)
        logging.warning("CRM đang chạy BẢN THỬ: không ghi sao lưu, không gửi Zalo / Google Sheet, không tự đồng bộ")
        return
    sync.start_scheduler()
    ai_brief.start()                 # bản tin sáng của trợ lý: tới giờ thì tạo và gửi Zalo
    push.start()                     # 8h sáng: mỗi người có việc cần làm nhận thông báo tóm tắt (chuông + đẩy ra điện thoại)
    dangbai.start()                  # Đăng bài: 16h soạn bài ngày mai, tới giờ đăng fanpage / nhắc sale đăng nhóm
    zalo.start()                     # Zalo sale: 5 phút kéo số máy Zalo (tin nhắn, kết nối, bạn mới), 06:30 chốt ngày hôm qua


@app.middleware("http")
async def page_guard(request: Request, call_next):
    """Chặn API của những trang mà nhóm quyền của người dùng không được xem."""
    need = pages_for(request.scope["path"])     # đúng đường bộ định tuyến khớp (url.path dựng lại từ Host nên lệch được khi gọi thẳng cổng 8000)
    if need:
        try:
            user = current_user(request)
        except HTTPException:
            user = None                       # để chính API trả lời 401
        if user and not need & set(user["pages"]):
            return JSONResponse({"detail": "Tài khoản chưa được cấp quyền xem mục này"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def backup_after_write(request: Request, call_next):
    """Mọi thao tác ghi (POST) vào dữ liệu nhập tay -> sao lưu nền sang Postgres."""
    resp = await call_next(request)
    if request.method == "POST" and resp.status_code < 400 and request.url.path.startswith("/api/") \
            and not request.url.path.startswith(("/api/login", "/api/logout", "/api/sync")):
        backup.save()
    if request.method == "POST" and resp.status_code < 400 and request.url.path.startswith("/api/"):
        area = live.area_of(request.url.path)
        if area:
            try:
                u = getattr(request.state, "user", None) or {}
                info = getattr(request.state, "live", None) or {}
                live.emit(info.get("area") or area, u.get("username"), u.get("display_name"), info.get("text"), info.get("target"),
                          notify=info.get("notify"), data=info.get("data"))     # data.link: thông báo bấm mở đúng chỗ (vd một đợt chấm công nợ)
            except Exception:
                pass
    return resp
