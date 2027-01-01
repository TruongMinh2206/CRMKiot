"""KPI chấm điểm của sale (thay sheet "KPI SALE"): Công nợ · Trả lời KH · Làm việc nhóm · List công việc, mỗi phần có trọng số.

* % ngày Công nợ = 1 − khách quá hạn / tổng khách đang nợ của sale (không nợ ai = 100%). Số liệu chốt mỗi ngày từ công nợ
  KiotViet (bảng kpi_debt_daily, vòng nền cập nhật tối đa mỗi giờ; ngày đã qua giữ nguyên). Khách quá hạn (quy tắc "and",
  theo kế toán): vừa quá ngày nợ (nợ quá hạn như trang Công nợ — hạn chung 30 ngày) vừa vượt giới hạn tiền được nợ đã đăng ký
  (debt_terms.limit_amount); khách chưa đăng ký giới hạn tiền thì không tính. Quy tắc "or": một trong hai.
* Từ DEBT_RULE_FROM (01/01/2027 — người dùng chọn "Đếm như kế toán" 31/12/2026; ngày trước mốc giữ cách trên) đếm như Chấm công nợ
  (debt_count, dùng chung cho chốt hằng ngày và tính bù): KH đang nợ = nợ từ debt_score.cfg()["min_debt"] (nợ lẻ không đếm); quá hạn chấm
  phạt = ngày − (HĐ có tiền gần nhất + debt_terms.pen_days; chưa đăng ký → debt_terms.days / hạn chung) > 0, kết hợp hạn mức theo rule
  như trên; không ân hạn (tình trạng cuối ngày). Tính bù: số ngày được nợ chấm phạt (pen_days) cũng lùi theo debt_terms_log như hạn nợ /
  hạn mức (hạn kế toán đăng ký sau ngày đó không áp ngược).
* % ngày Trả lời KH / Làm việc nhóm / List công việc = số việc ĐẠT / số việc của nhóm đó trong To-do list sale (todo.py,
  mỗi việc có trường group = reply | team | list).
* % tháng mỗi phần = trung bình các ngày làm việc (thứ Hai – thứ Bảy) có số của phần đó cho sale đó (mỗi phần một mẫu số, trả kèm
  *_days): ngày không có số liệu (trước ngày bắt đầu dùng, máy chủ tắt, sheet cũ không điền) không vào mẫu số — không tính 0%.
  Công nợ: ngày không có dòng kpi_debt_daily nào = không có số; ngày CRM đã chốt / tính bù mà sale không có khách nợ = 100%; ngày mà MỌI
  dòng là số nhập từ sheet KPI cũ / file KPI của kế toán (_SHEET — sheet / file chỉ ghi một phần sale) thì sale không có dòng ngày đó =
  không có số (không phải 100%); ngày lẫn số sheet / file và số CRM (debt_sheet_some) tính như ngày CRM đã chốt.
  Tháng đang chạy tính tới hôm nay (tạm tính).
* Tháng trước RULES_FROM (tới 12/2026): to-do trước TODO_CRM_FROM (21/12/2026, ngày CRM bắt đầu nhận báo to-do) tính như cũ — việc
  ĐẠT trong todo_checks (chưa chấm = không đạt), số nhập từ sheet KPI cũ (kpi_day_manual) ghi đè; sale không có việc nào đã báo / đã
  chấm ngày đó thì phần nào sheet cũ có số lấy số đó, phần còn lại bỏ qua (không tính 0). Từ TODO_CRM_FROM: việc đã báo chưa chấm tính
  như từ 01/2027 (chờ soát auto_hours giờ rồi tự tính, không tính hôm nay, ngày sale nghỉ cả ngày theo Bảng công); trưởng nhóm sale
  vẫn tự ĐẠT to-do từ todo.LEAD_AUTO_FROM.
* Tổng KPI tháng = Σ trọng số × % tháng. Trọng số ở meta kpi_score_cfg.
* Kế toán sửa % tháng (POST /api/kpiscore/manual — quyền như ⚙ Quy tắc, lý do bắt buộc, tháng đã chốt 409): bảng kpi_month_manual
  (ym, sale, part — giao diện chỉ làm part 'debt' = "% Công nợ đạt" cả tháng, chép từ file kế toán tự chấm). month_report() áp số sửa thay
  số CRM ở MỘT chỗ (_apply_manual) nên mọi nơi dùng % tháng đều theo: trang KPI theo sale, cửa sổ từng sale, KPI tổng hợp, bản chốt, trợ
  lý; dòng có sửa trả kèm debt_auto (số CRM tính, None = chưa có số) và debt_manual {pct, note, by, at}. Bảng từng ngày vẫn là số CRM.
  Nhật ký mọi lần sửa / bỏ sửa: kpi_month_manual_log (GET /api/kpiscore/manual/log). Sửa và chốt cùng lúc: lưu số sửa kiểm lại "đã chốt"
  trong giao dịch ghi; chốt tháng so dấu nhật ký (manual_mark) trước khi tính bản chụp với trong giao dịch ghi — khác thì không chốt (409).
* Tính bù công nợ (rebuild — chỉ quản lý, không có nút: xem trước GET /api/kpiscore/rebuild, ghi POST /api/kpiscore/rebuild kèm
  write = true, gỡ POST /api/kpiscore/rebuild/undo): ngày làm việc đã qua chưa có dòng kpi_debt_daily nào (từ tháng bắt đầu dùng KPI chấm
  điểm) thì CRM tính lùi từ lịch sử KiotViet (reports.debt_on: hoá đơn, trả hàng, phiếu thu; khách đổi sale sau đó tính cho sale cũ; hạn
  nợ / hạn mức lùi theo debt_terms_log) rồi ghi dòng src = 'rebuild' — không bao giờ ghi đè ngày đã có số; không tính khi đang đồng bộ
  KiotViet. kpi_debt_daily.src: '' = CRM tự chốt (snapshot), 'rebuild' = tính bù, 'sheet' = nhập từ sheet KPI cũ / file KPI của kế toán
  (dòng nhập trước khi có cột: '' và ghi sau ngày đó từ 2 ngày — một cách nhận diện cho mọi chỗ: _SHEET).

Từ tháng kpi_close.RULES_FROM (01/2027) — tháng trước đó như trên (to-do từ TODO_CRM_FROM theo hai ý đầu dưới đây):
* Việc to-do đã báo mà chưa ai chấm: trong auto_hours giờ (mặc định 48, tính từ lần báo / sửa cuối — cột updated) là "chờ soát",
  không tính vào mẫu số ngày đó; quá hạn thì tự tính theo auto_rule ("kpi": số đã làm ≥ KPI của việc → ĐẠT, thiếu → CHƯA ĐẠT,
  việc không có số KPI → ĐẠT; "all": mọi việc đã báo đều ĐẠT). Không ghi DB: người chấm vẫn chấm đè được. Lúc chốt tháng
  (final) mọi việc đã báo chưa chấm tính luôn theo quy tắc này. Việc chưa báo của ngày đã qua tính 0.
* Không tính to-do: hôm nay, ngày lễ (Bảng công), ngày sale nghỉ cả ngày theo Bảng công, trưởng nhóm sale, sale chưa xếp team.
  Ngày lễ không tính cả Công nợ; ngày nghỉ của sale vẫn tính Công nợ.
* % tháng mỗi phần = trung bình các ngày được tính của phần đó (mỗi phần một mẫu số, trả kèm *_days).
* Từ tháng kpi_close.LEAD_TODO_FROM (01/2027): ba phần to-do của trưởng nhóm sale (đã xếp team) = % To-do leader của tháng
  (app/todo_lead.py: việc ĐẠT / việc đã chấm; lúc chốt tháng việc chờ duyệt tính luôn), dòng có thêm lead_todo; theo ngày vẫn "na".
* Tháng đã chốt (kpi_close): trang đọc bản chụp, không tính lại.
* Từ tháng zl_cfg.kpi_from (≥ 01/2027): sale có nick Zalo công ty đã ghép (zalo.py) thì "Trả lời KH" = % lượt khách nhắn được trả lời
  trong 30 phút làm việc — ngày = đúng hạn / (đúng hạn + chậm) của ngày đó, tháng = tổng lượt đúng hạn / tổng lượt cả tháng (bỏ lượt được
  miễn, chưa tới hạn, thiếu dữ liệu vì nick mất kết nối; không tính hôm nay, ngày lễ, ngày nghỉ, trưởng nhóm). Sale chưa có nick: như trên.
"""
import json
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from . import db, kpi_close, reports, todo, work
from .main_auth import current_user, team_names

router = APIRouter(prefix="/api/kpiscore")
PARTS = [("debt", "Công nợ"), ("reply", "Trả lời KH"), ("teamwork", "Làm việc nhóm"), ("list", "List công việc")]
TODO_PARTS = ("reply", "teamwork", "list")              # ba phần lấy từ to-do list (trưởng nhóm / sale chưa xếp team: không chấm)
DEFAULT_CFG = {"weights": {"debt": 30, "reply": 20, "teamwork": 20, "list": 30}, "rule": "and", "auto_hours": 48, "auto_rule": "kpi"}
AUTO_HOURS = (12, 168)                                  # [MẶC ĐỊNH] đã báo chưa chấm sau bao nhiêu giờ thì tự tính (giới hạn đặt được)
OFF_KINDS = ("P", "KL", "L", "OFF")                     # Bảng công: nghỉ cả ngày → không tính to-do (KP, CT, nửa ngày vẫn tính)
# [MẶC ĐỊNH] ngày đầu tiên CRM nhận báo to-do (todo_checks.status = 'sent' sớm nhất): từ ngày này tháng trước RULES_FROM chấm to-do như
# luật 01/2027 (đã báo quá auto_hours giờ chưa ai chấm thì tự tính, không tính hôm nay / ngày nghỉ) — người dùng chọn 31/12/2026
TODO_CRM_FROM = "2026-12-21"
# [MẶC ĐỊNH] từ ngày này KPI Công nợ đếm như Chấm công nợ / file KPI của kế toán (debt_count) — người dùng chọn 31/12/2026 "Đếm như kế
# toán"; ngày trước mốc giữ cách đếm cũ (_debt_agg) để số các ngày cũ không đổi cách tính
DEBT_RULE_FROM = "2027-01-01"
REBUILD_MAX = 93                                        # tính bù công nợ: tối đa 93 ngày một lần
MANUAL_PARTS = {"debt": "Công nợ"}                      # phần kế toán sửa được % cả tháng (kpi_month_manual.part) — giao diện chỉ làm Công nợ


def cfg():
    try:
        v = json.loads(db.get_meta("kpi_score_cfg") or "{}")
    except ValueError:
        v = {}
    w = {**DEFAULT_CFG["weights"], **(v.get("weights") or {})}
    try:
        ah = int(round(float(v.get("auto_hours", DEFAULT_CFG["auto_hours"]))))
    except (TypeError, ValueError):
        ah = DEFAULT_CFG["auto_hours"]
    return {"weights": {k: float(w.get(k) or 0) for k, _ in PARTS}, "rule": v.get("rule") if v.get("rule") in ("and", "or") else "and",
            "exclude": [str(x) for x in (v.get("exclude") or []) if str(x).strip()],        # sale chưa lên chính thức: không chấm KPI
            "auto_hours": min(AUTO_HOURS[1], max(AUTO_HOURS[0], ah)),                      # to-do đã báo chưa chấm: sau ngần này giờ thì tự tính
            "auto_rule": v.get("auto_rule") if v.get("auto_rule") in ("kpi", "all") else "kpi"}


def _now():
    return work.now()


def started():
    """Ngày bắt đầu dùng KPI chấm điểm (ngày chốt công nợ đầu tiên): các ngày trước đó không tính vào % tháng."""
    r = db.one("SELECT MIN(d) d FROM kpi_debt_daily")
    return date.fromisoformat(r["d"]) if r and r["d"] else None


def todo_from(ym):
    """Ngày đầu tiên của tháng ym chấm to-do theo luật mới (đã báo chưa chấm: chờ soát auto_hours giờ rồi tự tính; không tính hôm nay,
    ngày sale nghỉ cả ngày): tháng từ RULES_FROM → ngày 01; tháng trước đó → TODO_CRM_FROM nếu ngày đó không sau tháng ym (ngày 01 nếu
    TODO_CRM_FROM ở tháng trước); None = cả tháng chấm như cũ."""
    first = f"{str(ym)[:7]}-01"
    if kpi_close.rules(ym) == "v2":
        return first
    nxt = (date.fromisoformat(first).replace(day=28) + timedelta(days=4)).replace(day=1).isoformat()
    return max(first, TODO_CRM_FROM) if TODO_CRM_FROM < nxt else None


def workdays(y, m, upto=None, since=None):
    d, out = max(date(y, m, 1), since) if since else date(y, m, 1), []
    while d.month == m and (upto is None or d <= upto):
        if d.weekday() != 6:                   # Chủ nhật nghỉ (như "0000001" trong sheet)
            out.append(d)
        d += timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# Chốt công nợ theo ngày
# ---------------------------------------------------------------------------
def _debt_agg(pairs, rule):
    """[(khách, hạn mức | None)] → {sale: {owing, overdue, list}}: khách nợ > 0,5đ; quá hạn theo quy tắc rule ("and": quá ngày nợ VÀ vượt
    hạn mức đã đăng ký; "or": một trong hai) — dùng chung cho chốt hằng ngày (snapshot) và tính bù (rebuild)."""
    agg = {}
    for c, lim in pairs:
        if c["debt"] <= 0.5:
            continue
        late = c["overdue_days"] > 0
        over = lim is not None and c["debt"] > lim
        bad = (late and over) if rule == "and" else (late or over)      # "and": quá hạn (30 ngày) VÀ vượt giới hạn tiền đã đăng ký
        g = agg.setdefault(c["sale"], {"owing": 0, "overdue": 0, "list": []})
        g["owing"] += 1
        if bad:
            g["overdue"] += 1
            g["list"].append({"code": c["code"], "name": c["name"], "debt": round(c["debt"]), "days": c["overdue_days"], "limit": lim})
    return agg


def debt_rule(day):
    """Cách đếm công nợ KPI của ngày `day`: "v2" = như Chấm công nợ (từ DEBT_RULE_FROM, debt_count), "v1" = cách cũ (_debt_agg)."""
    return "v2" if str(day)[:10] >= DEBT_RULE_FROM else "v1"


def min_debt():
    """Mức nợ lẻ của Chấm công nợ (⚙ Quy tắc của tab Chấm công nợ, mặc định 100.000đ): KPI từ DEBT_RULE_FROM chỉ đếm khách nợ từ mức này."""
    from . import debt_score
    return int(debt_score.cfg().get("min_debt") or 0)


def debt_count(day, rule=None, md=None, hist=None):
    """Đếm công nợ KPI tại hết ngày `day` theo cách từ DEBT_RULE_FROM — như Chấm công nợ (file KPI của kế toán); MỘT hàm cho chốt hằng ngày
    (snapshot, day = hôm nay → số hiện tại) và tính bù (rebuild). → {sale: {owing, overdue, list}}.
    * Khách: reports.debt_on(day) — nợ lúc 23:59 ngày đó; sale lùi theo cust_sale_log; hạn nợ, số ngày được nợ chấm phạt (pen_days) và
      hạn mức lùi theo debt_terms_log (chốt hôm nay: số đang đăng ký).
    * KH đang nợ: nợ (làm tròn tới đồng) ≥ md (mặc định min_debt(): nợ lẻ của Chấm công nợ không đếm).
    * Quá hạn chấm phạt = ngày − (HĐ hoàn thành có tiền gần nhất tới hết ngày đó + hạn) > 0 (debt_score.late_of, cùng cách của đợt chấm —
      HĐ 0đ không làm mới hạn; không có hoá đơn nào: tính từ reports.history_start()); hạn = debt_terms.pen_days, chưa đăng ký →
      debt_terms.days / hạn chung reports.debt_term(). Không ân hạn: KPI là tình trạng cuối ngày.
    * rule (mặc định cfg()["rule"]): "and" = quá hạn VÀ nợ > hạn mức đã đăng ký (chưa đặt hạn mức → không tính quá hạn); "or" = một trong hai.
    list (khách quá hạn, nợ lớn trước): code, name, debt, days (số ngày quá hạn chấm phạt, ≥ 0), limit, last_inv (None = không có HĐ trong
    dữ liệu CRM), term (hạn đã dùng), term_src ("pen" = hạn chấm phạt đã đăng ký, "term" = hạn nợ của khách / hạn chung)."""
    from . import debt_score
    day = day if isinstance(day, date) else date.fromisoformat(str(day)[:10])
    rule = rule or cfg()["rule"]
    md = min_debt() if md is None else md
    hist = reports.history_start() if hist is None else hist
    agg = {}
    for c in reports.debt_on(day):
        amt = int(round(c["debt"]))
        if amt < md:
            continue                                    # nợ lẻ: không phải khách đang nợ
        term = c["pen_days"] if c["pen_days"] is not None else c["term"]
        late = debt_score.late_of(day, c["last_inv"], term, hist)
        lim = int(round(c["limit"])) if (c["limit"] or 0) > 0 else None
        is_late, over = late is not None and late > 0, lim is not None and amt > lim
        g = agg.setdefault(c["sale"], {"owing": 0, "overdue": 0, "list": []})
        g["owing"] += 1
        if (is_late and over) if rule == "and" else (is_late or over):
            g["overdue"] += 1
            g["list"].append({"code": c["code"], "name": c["name"], "debt": amt, "days": max(0, late or 0), "limit": lim,
                              "last_inv": c["last_inv"], "term": term, "term_src": "pen" if c["pen_days"] is not None else "term"})
    for g in agg.values():
        g["list"].sort(key=lambda x: -x["debt"])
    return agg


def snapshot(day=None, force=False):
    """Ghi số khách đang nợ / quá hạn của từng sale cho ngày hôm nay (cập nhật lại tối đa mỗi giờ trong ngày). Từ DEBT_RULE_FROM đếm như
    Chấm công nợ (debt_count); ngày trước đó như cũ (_debt_agg trên debt_aging)."""
    day = day or _now().date()
    d = day.isoformat()
    last = db.one("SELECT MAX(at) at FROM kpi_debt_daily WHERE d=?", (d,))
    if not force and last and last["at"] and last["at"] > work._iso(_now() - timedelta(hours=1)):
        return 0
    rule = cfg()["rule"]
    if debt_rule(day) == "v2":
        agg = debt_count(day, rule)
    else:
        limits = {r["customer_id"]: r["limit_amount"] for r in db.rows("SELECT customer_id, limit_amount FROM debt_terms WHERE limit_amount > 0")}
        agg = _debt_agg(((c, limits.get(c["id"])) for c in reports.debt_aging()["rows"]), rule)
    now = work._iso(_now())
    with db.cursor() as con:
        con.execute("DELETE FROM kpi_debt_daily WHERE d=?", (d,))
        for s, g in agg.items():
            con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at) VALUES(?,?,?,?,?,?)",
                        (d, s, g["owing"], g["overdue"], json.dumps(g["list"][:200], ensure_ascii=False), now))
    return len(agg)


def tick():
    """Gọi từ vòng nền: chốt công nợ hôm nay (mỗi giờ một lần, bỏ Chủ nhật)."""
    try:
        if _now().weekday() != 6:
            snapshot()
    except Exception:
        import logging
        logging.getLogger("kpi_score").exception("chốt công nợ KPI")


SKIP_WHY = {"has": "đã có số (sheet cũ / CRM tự chốt)", "sunday": "Chủ nhật", "today": "hôm nay (CRM đang tự chốt)",
            "future": "chưa tới ngày", "closed": "tháng đã chốt KPI",
            "before": "trước tháng bắt đầu dùng KPI chấm điểm (tháng của ngày chốt công nợ đầu tiên)",
            "empty": "không khách nào đang nợ — không có dòng để ghi"}
SYNC_BUSY = "Đang đồng bộ KiotViet — đợi đồng bộ xong rồi tính bù (đọc giữa chừng có thể lẫn nợ khách mới với hoá đơn / phiếu thu cũ)"


def _day(s, what):
    try:
        return date.fromisoformat(str(s or "")[:10])
    except ValueError:
        raise HTTPException(400, f"{what} không hợp lệ (YYYY-MM-DD)")


def _range(d_from, d_to):
    f, t = (x if isinstance(x, date) else _day(x, "Ngày") for x in (d_from, d_to))
    if f > t:
        raise HTTPException(400, "Ngày bắt đầu sau ngày kết thúc")
    if (t - f).days >= REBUILD_MAX:
        raise HTTPException(400, f"Tính bù tối đa {REBUILD_MAX} ngày một lần")
    return f, t


def _sync_mark():
    """(đang đồng bộ KiotViet?, lần đồng bộ đầy đủ cuối, lần tải nhanh hoá đơn cuối). Tính bù lấy nợ khách hiện tại rồi lùi theo hoá đơn /
    trả hàng / phiếu thu; lượt đồng bộ ghi khách trước, hoá đơn / phiếu thu sau — đọc xen giữa thì nợ tại ngày đó lệch đúng phần chưa tải."""
    from . import debt_score, sync
    lk = getattr(sync, "_lock", None)                    # lượt đầy đủ (sync_all) và lượt nhanh hoá đơn (sync_recent) cùng giữ khoá này
    busy = debt_score.sync_running() or bool(sync.state.get("reapplying")) or bool(lk is not None and lk.locked())
    return busy, db.get_meta("last_sync"), db.get_meta("wf_fast_from")


def rebuild(d_from, d_to, write=False, by="", by_name=None):
    """Tính bù công nợ KPI cho các ngày làm việc (thứ Hai – thứ Bảy) đã qua trong [d_from, d_to] chưa có dòng kpi_debt_daily nào
    (sheet KPI cũ chưa ghi / CRM chưa chạy): mỗi ngày tính lùi từ lịch sử KiotViet trong DB (reports.debt_on — nợ, tuổi nợ, hạn nợ /
    hạn mức lùi theo debt_terms_log, sale lùi theo cust_sale_log), quá hạn theo quy tắc hiện tại (cfg rule) như snapshot() — ngày từ
    DEBT_RULE_FROM đếm như Chấm công nợ (debt_count, cùng hàm với snapshot; số ngày được nợ chấm phạt cũng lùi theo debt_terms_log),
    ngày trước đó như cũ (_debt_agg).
    Không bao giờ ghi đè ngày đã có số; bỏ Chủ nhật, hôm nay, ngày tương lai, tháng đã chốt KPI, ngày trước tháng bắt đầu dùng KPI chấm
    điểm (tháng của started(); chưa có số chốt nào thì không tính), ngày không khách nào nợ (không có dòng để ghi). Đang đồng bộ KiotViet,
    hoặc đồng bộ chạy xen vào lúc tính → 409, không ghi (chạy lại sau khi đồng bộ xong). write=False: chỉ xem trước.
    write=True: ghi mọi ngày trong một giao dịch (src = 'rebuild', detail = khách quá hạn) + một dòng nhật ký kpi_close_log
    (action rebuild_debt) mỗi tháng có ghi. Trả {from, to, write, days: {ngày: {sale: {owing, overdue, list}}}, skipped: [{d, why, text}],
    rows: số dòng (sẽ ghi / đã ghi), written} — sau khi ghi, days / rows chỉ còn đúng các ngày đã ghi."""
    f, t = _range(d_from, d_to)
    today = _now().date()
    shut = {r["ym"] for r in db.rows("SELECT ym FROM kpi_close")}
    rule = cfg()["rule"]
    todo_days, skipped = [], []
    mark = _sync_mark()
    if mark[0]:
        raise HTTPException(409, SYNC_BUSY)
    with db.snapshot():                                  # đọc nhất quán: hoá đơn / phiếu thu / nhật ký cùng một thời điểm
        have = {r["d"] for r in db.rows("SELECT DISTINCT d FROM kpi_debt_daily WHERE d BETWEEN ? AND ?", (f.isoformat(), t.isoformat()))}
        st = started()
        floor = date(st.year, st.month, 1) if st else None
        d = f
        while d <= t:
            k = d.isoformat()
            why = ("sunday" if d.weekday() == 6 else "future" if d > today else "today" if d == today else
                   "closed" if k[:7] in shut else "before" if floor is None or d < floor else "has" if k in have else None)
            if why:
                skipped.append({"d": k, "why": why, "text": SKIP_WHY[why]})
            else:
                todo_days.append(d)
            d += timedelta(days=1)
        days = {}
        v2 = [d for d in todo_days if debt_rule(d) == "v2"]
        md, hist = (min_debt(), reports.history_start()) if v2 else (None, None)
        for d in todo_days:
            agg = debt_count(d, rule, md, hist) if debt_rule(d) == "v2" else \
                _debt_agg(((c, c["limit"] if (c["limit"] or 0) > 0 else None) for c in reports.debt_on(d)), rule)
            if agg:
                days[d.isoformat()] = agg
            else:
                skipped.append({"d": d.isoformat(), "why": "empty", "text": SKIP_WHY["empty"]})
    if _sync_mark() != mark:                             # đồng bộ chạy xen vào lúc tính: số có thể lẫn cũ / mới
        raise HTTPException(409, "Đồng bộ KiotViet chạy trong lúc tính bù — số có thể lẫn cũ / mới, chưa ghi gì; chạy lại sau khi đồng bộ xong")
    out = {"from": f.isoformat(), "to": t.isoformat(), "write": bool(write), "rule": rule, "days": days,
           "skipped": sorted(skipped, key=lambda x: x["d"]), "rows": sum(len(v) for v in days.values()), "written": 0}
    if v2:                                               # ngày đếm như Chấm công nợ: mức nợ lẻ đã dùng
        out.update(debt_rule_from=DEBT_RULE_FROM, min_debt=md)
    if not write or not days:
        return out
    now, wrote, per_ym = work._iso(_now()), 0, {}
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        for k in list(days):
            if con.execute("SELECT 1 FROM kpi_debt_daily WHERE d=? LIMIT 1", (k,)).fetchone():
                skipped.append({"d": k, "why": "has", "text": SKIP_WHY["has"]})        # vừa có số trong lúc tính: không ghi đè
                del days[k]
                continue
            for s, g in days[k].items():
                con.execute("INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at,src) VALUES(?,?,?,?,?,?,'rebuild')",
                            (k, s, g["owing"], g["overdue"], json.dumps(g["list"][:200], ensure_ascii=False), now))
                wrote += 1
            per_ym.setdefault(k[:7], []).append(k)
        for ym, ds in per_ym.items():
            n_ym = sum(len(days[x]) for x in ds)
            con.execute("INSERT INTO kpi_close_log(ym,action,by_user,by_name,at,note,data) VALUES(?,'rebuild_debt',?,?,?,?,?)",
                        (ym, by or None, by_name or by or None, now,
                         f"Tính bù công nợ KPI {ds[0][8:10]}/{ds[0][5:7]} – {ds[-1][8:10]}/{ds[-1][5:7]}: {len(ds)} ngày, {n_ym} dòng",
                         json.dumps({"from": f.isoformat(), "to": t.isoformat(), "days": ds, "rows": n_ym, "rule": rule,
                                     **({"min_debt": md} if any(debt_rule(x) == "v2" for x in ds) else {})}, ensure_ascii=False)))
    out.update(rows=wrote, written=wrote, skipped=sorted(skipped, key=lambda x: x["d"]))
    return out


def rebuild_undo(d_from, d_to, by="", by_name=None):
    """Gỡ số công nợ CRM tính bù (dòng src = 'rebuild') của các ngày trong [d_from, d_to] — khi lỡ tính bù sai; số CRM tự chốt / số sheet
    giữ nguyên, tháng đã chốt KPI không gỡ. Một giao dịch + một dòng nhật ký kpi_close_log (action rebuild_debt_undo) mỗi tháng có gỡ.
    Trả {from, to, removed: số dòng, days: [ngày đã gỡ], skipped_closed: [ngày thuộc tháng đã chốt]}."""
    f, t = _range(d_from, d_to)
    shut = {r["ym"] for r in db.rows("SELECT ym FROM kpi_close")}
    now, per_ym, closed, removed = work._iso(_now()), {}, [], 0
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        for r in con.execute("""SELECT d, COUNT(*) n FROM kpi_debt_daily WHERE src='rebuild' AND d BETWEEN ? AND ?
                                GROUP BY d ORDER BY d""", (f.isoformat(), t.isoformat())).fetchall():
            if r["d"][:7] in shut:
                closed.append(r["d"])
            else:
                per_ym.setdefault(r["d"][:7], []).append((r["d"], r["n"]))
        for ym, L in per_ym.items():
            ds, n_ym = [d for d, _ in L], sum(n for _, n in L)
            con.execute(f"DELETE FROM kpi_debt_daily WHERE src='rebuild' AND d IN ({','.join('?' * len(ds))})", tuple(ds))
            removed += n_ym
            con.execute("INSERT INTO kpi_close_log(ym,action,by_user,by_name,at,note,data) VALUES(?,'rebuild_debt_undo',?,?,?,?,?)",
                        (ym, by or None, by_name or by or None, now,
                         f"Gỡ tính bù công nợ KPI {ds[0][8:10]}/{ds[0][5:7]} – {ds[-1][8:10]}/{ds[-1][5:7]}: {len(ds)} ngày, {n_ym} dòng",
                         json.dumps({"from": f.isoformat(), "to": t.isoformat(), "days": ds, "rows": n_ym}, ensure_ascii=False)))
    return {"from": f.isoformat(), "to": t.isoformat(), "removed": removed,
            "days": [d for L in per_ym.values() for d, _ in L], "skipped_closed": closed}


# ---------------------------------------------------------------------------
# Tính KPI
# ---------------------------------------------------------------------------
def _groups():
    g = {"reply": [], "teamwork": [], "list": []}          # nhóm "team" của to-do list = phần "Làm việc nhóm" (teamwork)
    for it in todo.items():
        g.get({"team": "teamwork"}.get(it.get("group"), it.get("group") or "list"), g["list"]).append(it["k"])
    return g


def holidays(ds):
    """Ngày lễ (Bảng công › Ngày lễ, bảng ts_holidays) trong danh sách ngày ds (chuỗi ISO)."""
    if not ds:
        return set()
    return {r["d"] for r in db.rows(f"SELECT d FROM ts_holidays WHERE d IN ({','.join('?' * len(ds))})", tuple(ds))}


def off_days(sales, ds):
    """{(sale, ngày)} sale nghỉ cả ngày theo Bảng công: loại ngày P / KL / L / OFF, hoặc mã đăng ký lịch làm nghỉ cả ngày
    (N / P / Ô / CĐ / TS / L / NB / NT / OF) khi ngày đó HCNS chưa đặt loại ngày và không chấm công (như bảng công tự đọc).
    Nối tài khoản CRM (crm_users.sale_name) với người trong Bảng công qua ts_people.username — chưa nối thì không biết ngày nghỉ."""
    if not sales or not ds:
        return set()
    from .timesheet import REG_LEAVE, REG_OFF
    reg_off = set(REG_LEAVE) | set(REG_OFF)
    link = {}
    for r in db.rows(f"""SELECT TRIM(u.sale_name) s, p.id pid FROM crm_users u JOIN ts_people p ON p.username=u.username
                         WHERE COALESCE(u.sale_name,'')<>'' AND TRIM(u.sale_name) IN ({','.join('?' * len(sales))})""", tuple(sales)):
        link.setdefault(r["pid"], set()).add(r["s"])
    if not link:
        return set()
    pq, want = ",".join("?" * len(link)), set(ds)
    rng = (*link, min(ds), max(ds))
    days = {(r["person_id"], r["d"]): r for r in db.rows(
        f"SELECT person_id, d, kind, cin, cout FROM ts_days WHERE person_id IN ({pq}) AND d BETWEEN ? AND ?", rng)}
    out = set()
    for (pid, d), r in days.items():
        if d in want and (r["kind"] or "") in OFF_KINDS:
            out |= {(s, d) for s in link[pid]}
    for r in db.rows(f"SELECT person_id, d, code FROM ts_reg WHERE person_id IN ({pq}) AND d BETWEEN ? AND ?", rng):
        t = days.get((r["person_id"], r["d"])) or {}
        if r["d"] in want and r["code"] in reg_off and not (t.get("kind") or t.get("cin") or t.get("cout")):
            out |= {(s, r["d"]) for s in link[r["person_id"]]}
    return out


def _sent_at(r):
    """Lúc báo / sửa cuối của một việc to-do (cột updated); trống hoặc sai → cuối ngày d (23:59 giờ VN)."""
    for s in (r.get("updated") or "", f"{r.get('d') or ''}T23:59"):
        s = str(s).strip().replace(" ", "T")[:16]
        if not s or s.startswith("T"):
            continue
        try:
            return datetime.fromisoformat(s)
        except ValueError:
            continue
    return None


def effective(r, kpi, now_iso, hours=48, rule="kpi", final=False):
    """Kết quả một việc to-do dùng cho KPI từ RULES_FROM → (kết quả, tự tính?, hạn tự tính). Không ghi DB nên người chấm luôn đổi được.
    pass / fail: người chấm. sent (đã báo, chưa chấm): trước hạn (lần báo / sửa cuối + hours giờ) → "wait" (chưa tính);
    quá hạn, hoặc final (lúc chốt tháng) → tự tính: rule "kpi" = số đã làm ≥ KPI của việc thì ĐẠT (việc không có số KPI → ĐẠT),
    thiếu → CHƯA ĐẠT; rule "all" = mọi việc đã báo đều ĐẠT. Chưa báo → ''."""
    st = (r or {}).get("status") or ""
    if st in ("pass", "fail"):
        return st, False, None
    if st != "sent":
        return "", False, None
    at = _sent_at(r)
    due = work._iso(at + timedelta(hours=hours)) if at else None
    if not final and due and due > now_iso:
        return "wait", False, due
    v = r.get("value")
    ok = rule == "all" or kpi is None or (v is not None and v >= kpi)
    return ("pass" if ok else "fail"), True, due


def _kpi_of():
    """KPI (số) của từng việc to-do; việc không có số KPI → None."""
    out = {}
    for it in todo.items():
        try:
            out[it["k"]] = None if it.get("kpi") in (None, "") else float(it["kpi"])
        except (TypeError, ValueError):
            out[it["k"]] = None
    return out


def _todo_eval(sales, ds, final=False):
    """{(sale, ngày): {"pass": {việc}, "fail": {việc}, "wait": {việc}, "auto": {việc tự tính}}} — kết quả to-do cho KPI (effective)."""
    if not sales or not ds:
        return {}
    c, kpi, now_iso = cfg(), _kpi_of(), work._iso(_now())
    out = {}
    for r in db.rows(f"""SELECT d, sale, item, status, value, updated FROM todo_checks WHERE status IN ('pass','fail','sent')
                         AND d IN ({','.join('?' * len(ds))}) AND sale IN ({','.join('?' * len(sales))})""", (*ds, *sales)):
        st, auto, _ = effective(r, kpi.get(r["item"]), now_iso, c["auto_hours"], c["auto_rule"], final)
        if not st:
            continue
        e = out.setdefault((r["sale"], r["d"]), {"pass": set(), "fail": set(), "wait": set(), "auto": set()})
        e[st].add(r["item"])
        if auto:
            e["auto"].add(r["item"])
    return out


def _todo_na(sale, d, leads, in_team):
    """Không chấm to-do của sale ngày d: trưởng nhóm sale (từ todo.LEAD_AUTO_FROM) hoặc sale chưa xếp team (không có dòng để báo)."""
    return (sale in leads and d >= todo.LEAD_AUTO_FROM) or sale not in in_team


# dòng kpi_debt_daily là số nhập từ sheet KPI cũ / file KPI của kế toán: src = 'sheet', hoặc dòng nhập trước khi có cột src (src trống,
# ghi sau ngày đó từ 2 ngày trở lên — CRM tự chốt (snapshot) chỉ ghi số của chính ngày đang chạy). MỘT cách nhận diện cho mọi chỗ: nguồn
# của ngày (_snap_src), ngày lẫn nguồn (_sheet_some), nhãn "số kế toán" của từng dòng (_debt_days), lần CRM tự chốt (_CRM)
_SHEET = "(COALESCE(src,'')='sheet' OR (COALESCE(src,'')='' AND COALESCE(julianday(substr(at,1,10)) - julianday(d) >= 2, 0)))"
# dòng CRM tự chốt (snapshot): không phải tính bù, không phải số sheet / file kế toán
_CRM = f"(COALESCE(src,'')='' AND NOT {_SHEET})"


def _snap_src(ds):
    """{ngày đã có số chốt công nợ: nguồn} trong các ngày ds — 'rebuild' khi mọi dòng của ngày đó là CRM tính bù, 'sheet' khi mọi dòng là
    số nhập từ sheet KPI cũ / file KPI của kế toán (_SHEET — sheet / file chỉ ghi một phần sale: sale không có dòng ngày đó = không có số
    liệu, _debt_cell), '' còn lại (CRM tự chốt, hoặc lẫn nguồn — sale không có dòng = không nợ ai)."""
    if not ds:
        return {}
    return {r["d"]: "rebuild" if r["rb"] else "sheet" if r["sh"] else "" for r in db.rows(
        f"""SELECT d, MIN(COALESCE(src,'')='rebuild') rb, MIN({_SHEET}) sh FROM kpi_debt_daily
            WHERE d IN ({','.join('?' * len(ds))}) GROUP BY d""", tuple(ds))}


def _sheet_some(ds):
    """Ngày trong ds có cả số nhập từ sheet / file KPI của kế toán (_SHEET) lẫn số CRM (tự chốt / tính bù): sale có trong file là số kế
    toán, sale khác là số CRM — cho dòng giải thích tháng (debt_sheet_some)."""
    if not ds:
        return []
    return [r["d"] for r in db.rows(
        f"""SELECT d FROM kpi_debt_daily WHERE d IN ({','.join('?' * len(ds))}) GROUP BY d
            HAVING MAX({_SHEET}) AND NOT MIN({_SHEET}) ORDER BY d""", tuple(ds))]


def _debt_days(sales, ds):
    """Số chốt công nợ của các ngày ds: ({(sale, ngày): dòng}, _snap_src(ds))."""
    q, qs = ",".join("?" * len(ds)), ",".join("?" * len(sales))
    # src của từng dòng: 'sheet' theo _SHEET (cả dòng sheet nhập trước khi có cột src), 'rebuild', '' = CRM tự chốt
    debt = {(r["sale"], r["d"]): r for r in db.rows(f"""SELECT d, sale, owing, overdue,
                                                              CASE WHEN {_SHEET} THEN 'sheet' ELSE COALESCE(src,'') END src FROM kpi_debt_daily
                                                       WHERE d IN ({q}) AND sale IN ({qs})""", (*ds, *sales))}
    return debt, _snap_src(ds)


def _debt_cell(row, dd, src):
    """Phần Công nợ của một ngày: dòng của sale (dd) / ngày CRM đã chốt hoặc tính bù (kể cả ngày lẫn nguồn) mà sale không có khách nợ
    (100%) / chưa có số (None, nodata) — ngày không có dòng nào, hoặc ngày chỉ có số sheet KPI cũ / file KPI của kế toán (src 'sheet',
    _SHEET) mà sale không có dòng: sheet / file chỉ ghi một phần sale, không phải không nợ ai. debt_src = 'rebuild' (CRM tính bù) /
    'sheet' (số kế toán) theo dòng của sale, sale không có dòng thì theo ngày."""
    if dd:
        row["owing"], row["overdue"] = dd["owing"], dd["overdue"]
        row["debt"] = (1 - dd["overdue"] / dd["owing"]) if dd["owing"] else (0 if dd["overdue"] else 1)
        src = dd["src"]
    elif src in ("", "rebuild"):
        row["owing"], row["overdue"], row["debt"] = 0, 0, 1.0          # ngày CRM đã chốt / tính bù mà sale không có khách nợ
    else:
        row["debt"] = None                                              # chưa có số chốt ngày đó / sheet, file không ghi sale: không tính (không phải 0%)
        row.setdefault("nodata", []).append("debt")
    if src in ("rebuild", "sheet"):
        row["debt_src"] = src


def _daily_v2(sales, y, m, final=False):
    """daily() từ RULES_FROM. Mỗi ngày thêm: off = "holiday" | "leave", today, na (không chấm to-do), wait (số việc chờ soát),
    auto (số việc tự tính), nodata (phần không có số liệu), debt_src. Phần không tính của ngày đó = None (không vào mẫu số)."""
    today = _now().date()
    days = workdays(y, m, upto=today, since=started())
    if not days or not sales:
        return {}, days
    ds = [d.isoformat() for d in days]
    q, qs = ",".join("?" * len(ds)), ",".join("?" * len(sales))
    debt, snap_days = _debt_days(sales, ds)
    hol, off = holidays(ds), off_days(sales, ds)
    have = {d.isoformat() for d in data_days(days, sent=True, rebuilt=False)}     # ngày chỉ có công nợ tính bù: to-do không có số
    ev = _todo_eval(sales, ds, final)
    G = _groups()
    allk = {it["k"] for it in todo.items()}
    leads, in_team = todo.auto_sales(), {s["sale"] for s in todo._sales(None)}
    manual = {(r["sale"], r["d"], r["part"]): r["pct"] for r in db.rows(
        f"SELECT d, sale, part, pct FROM kpi_day_manual WHERE d IN ({q}) AND sale IN ({qs})", (*ds, *sales))}
    from . import zalo
    zr = zalo.reply_days(sales, ds) if zalo.kpi_applies(f"{y:04d}-{m:02d}") else {}
    zg = zalo.reply_gaps(sales, ds) if zr else {}                           # lượt thiếu dữ liệu, phút mất kết nối (hiện cạnh %)
    zs = {s for s, _ in zr}                                                 # sale có nick Zalo đã ghép trong tháng: Trả lời KH theo Zalo
    t0 = today.isoformat()
    out = {}
    for s in sales:
        for d in ds:
            row = {}
            if d in hol:                                                    # ngày lễ: không tính phần nào
                row.update({k: None for k, _ in PARTS}, off="holiday")
                out.setdefault(s, {})[d] = row
                continue
            _debt_cell(row, debt.get((s, d)), snap_days.get(d))
            na = _todo_na(s, d, leads, in_team)
            e = ev.get((s, d)) or {}
            if na:
                row["na"] = True
            else:
                row["wait"] = len(e.get("wait", set()) & allk)
                if d == t0 and not final:
                    row["today"] = True                                     # hôm nay: chưa tính to-do (Công nợ vẫn tính)
                elif (s, d) in off:
                    row["off"] = "leave"                                    # sale nghỉ cả ngày (Bảng công): không tính to-do
            if na or row.get("today") or row.get("off") or d not in have:
                for k in G:
                    row[k] = None
                if not (na or row.get("today") or row.get("off")):
                    row.setdefault("nodata", []).extend(G)                  # ngày không có số liệu nào của to-do
            else:
                wait = e.get("wait", set())
                for k, items in G.items():
                    den = set(items) - wait                                 # việc còn trong hạn chờ soát: chưa vào mẫu số
                    row[k] = (len(e.get("pass", set()) & den) / len(den)) if den else None
                row["auto"] = len(e.get("auto", set()) & allk)
            if not na:
                for k in G:
                    if (s, d, k) in manual:                                 # số cũ nhập từ sheet KPI
                        row[k] = manual[(s, d, k)]
                        _has(row, k)
            if s in zs and not (na or row.get("today") or row.get("off")):
                ok, n = zr.get((s, d), (0, 0))                              # % lượt khách trả lời đúng hạn (zalo.py); ngày không có lượt = None
                nd, offm = zg.get((s, d), (0, 0))
                row.update(reply=(ok / n) if n else None, reply_ok=ok, reply_n=n, reply_src="zalo", reply_nodata=nd, reply_off=offm)
                _has(row, "reply")
            out.setdefault(s, {})[d] = row
    return out, days


def _has(row, k):
    """Phần k của ngày đã có số (số sheet / Zalo): bỏ khỏi nodata."""
    if k in row.get("nodata", ()):
        row["nodata"] = [x for x in row["nodata"] if x != k]
        if not row["nodata"]:
            del row["nodata"]


def _daily_v1(sales, y, m, final=False):
    """daily() trước RULES_FROM (tới 12/2026). Phần không có số của sale ngày đó = None (không vào mẫu số, nodata):
    * Công nợ: ngày không có dòng kpi_debt_daily nào, ngày chỉ có số sheet KPI cũ mà sheet không ghi sale (_debt_cell); ngày CRM đã chốt /
      tính bù mà sale không có khách nợ = 100%; debt_src = 'rebuild' nếu CRM tính bù.
    * To-do trước todo_from(): như cũ — việc ĐẠT trong todo_checks (chưa chấm = không đạt) / số sheet KPI cũ (kpi_day_manual) ghi đè,
      trưởng nhóm sale tự ĐẠT từ todo.LEAD_AUTO_FROM; sale không có việc nào đã báo / đã chấm ngày đó → phần nào sheet cũ có số thì lấy số
      đó, phần còn lại None (không tính 0 — VD sheet chỉ ghi List công việc thì Trả lời KH / Làm việc nhóm ngày đó không có số liệu).
    * To-do từ todo_from() (TODO_CRM_FROM): như từ RULES_FROM — kết quả việc theo effective() (chờ soát auto_hours giờ, quá hạn / final
      thì tự tính; wait, auto), không báo = 0, không tính hôm nay (trừ final) và ngày sale nghỉ cả ngày theo Bảng công (off = "leave",
      Công nợ vẫn tính); trưởng nhóm sale vẫn tự ĐẠT (không theo To-do leader); ngày không có số liệu to-do nào → None."""
    today = _now().date()
    days = workdays(y, m, upto=today, since=started())
    if not days or not sales:
        return {}, days
    ds = [d.isoformat() for d in days]
    tf = todo_from(f"{y:04d}-{m:02d}")
    old, new = [d for d in ds if not tf or d < tf], [d for d in ds if tf and d >= tf]
    q, qs = ",".join("?" * len(ds)), ",".join("?" * len(sales))
    debt, snap_days = _debt_days(sales, ds)
    passed, has = {}, set()
    if old:
        for r in db.rows(f"""SELECT d, sale, item, status FROM todo_checks WHERE status IN ('pass','fail','sent')
                             AND d IN ({','.join('?' * len(old))}) AND sale IN ({qs})""", (*old, *sales)):
            has.add((r["sale"], r["d"]))                                    # sale có số to-do ngày đó (đã báo / đã chấm)
            if r["status"] == "pass":
                passed.setdefault((r["sale"], r["d"]), set()).add(r["item"])
    ev, off, have = {}, set(), set()
    if new:
        ev, off = _todo_eval(sales, new, final), off_days(sales, new)
        have = {d.isoformat() for d in data_days([date.fromisoformat(x) for x in new], sent=True, rebuilt=False)}
    G = _groups()
    leads, allk = todo.auto_sales(), {it["k"] for it in todo.items()}     # trưởng nhóm sale: to-do tự ĐẠT
    manual = {(r["sale"], r["d"], r["part"]): r["pct"] for r in db.rows(
        f"SELECT d, sale, part, pct FROM kpi_day_manual WHERE d IN ({q}) AND sale IN ({qs})", (*ds, *sales))}
    t0 = today.isoformat()
    out = {}
    for s in sales:
        for d in ds:
            row = {}
            _debt_cell(row, debt.get((s, d)), snap_days.get(d))
            lead = s in leads and d >= todo.LEAD_AUTO_FROM
            mine = any((s, d, k) in manual for k in G)
            if not tf or d < tf:
                if lead or (s, d) in has:
                    p = allk if lead else passed.get((s, d), set())
                    for k, items in G.items():
                        row[k] = (len(p & set(items)) / len(items)) if items else None
                else:
                    # sale không có việc nào đã báo / đã chấm ngày đó: phần nào sheet cũ có số (vòng manual dưới) thì lấy số đó,
                    # phần còn lại không có số liệu — bỏ qua, không tính 0
                    row.update({k: None for k in G})
                    row.setdefault("nodata", []).extend(G)
            else:
                e = ev.get((s, d)) or {}
                if not lead:
                    row["wait"] = len(e.get("wait", set()) & allk)
                row["today"] = d == t0 and not final                        # hôm nay: chưa tính to-do (Công nợ vẫn tính)
                if not row["today"] and (s, d) in off:
                    row["off"] = "leave"                                    # sale nghỉ cả ngày (Bảng công): không tính to-do
                if row["today"] or row.get("off"):
                    row.update({k: None for k in G})
                elif d not in have and not mine:
                    row.update({k: None for k in G})                        # ngày không có số liệu to-do nào (máy chủ tắt…)
                    row.setdefault("nodata", []).extend(G)
                elif lead:
                    for k, items in G.items():
                        row[k] = 1.0 if items else None
                else:
                    wait = e.get("wait", set())
                    for k, items in G.items():
                        den = set(items) - wait                             # việc còn trong hạn chờ soát: chưa vào mẫu số
                        row[k] = (len(e.get("pass", set()) & den) / len(den)) if den else None
                    row["auto"] = len(e.get("auto", set()) & allk)
            for k in G:
                if (s, d, k) in manual:                                     # số cũ nhập từ sheet KPI
                    row[k] = manual[(s, d, k)]
                    _has(row, k)
            out.setdefault(s, {})[d] = row
    return out, days


def daily(sales, y, m, final=False):
    """{sale: {ngày: {debt, reply, teamwork, list, owing, overdue, …}}} cho các ngày làm việc đã qua của tháng (xem _daily_v1 / _daily_v2)."""
    if f"{y:04d}-{m:02d}" >= kpi_close.RULES_FROM:
        return _daily_v2(sales, y, m, final)
    return _daily_v1(sales, y, m, final)


def data_days(days, sent=False, rebuilt=True):
    """Ngày làm việc có số liệu (đã chốt công nợ, có to-do đã chấm hoặc số nhập từ sheet) — ngày trống hoàn toàn
    (máy chủ tắt, sheet cũ không điền). sent=True: ngày có việc đã báo chờ soát cũng là ngày có số liệu. rebuilt=False: ngày chỉ có
    công nợ CRM tính bù không tính là ngày có số liệu (dùng cho to-do: tính bù công nợ không làm ngày đó thành ngày to-do 0%)."""
    if not days:
        return []
    ds = [d.isoformat() for d in days]
    q = ",".join("?" * len(ds))
    st = "'pass','fail','sent'" if sent else "'pass','fail'"
    rb = "" if rebuilt else " AND COALESCE(src,'')<>'rebuild'"
    have = {r["d"] for r in db.rows(f"""SELECT DISTINCT d FROM kpi_debt_daily WHERE d IN ({q}){rb}
                                         UNION SELECT DISTINCT d FROM todo_checks WHERE status IN ({st}) AND d IN ({q})
                                         UNION SELECT DISTINCT d FROM kpi_day_manual WHERE d IN ({q})""", (*ds, *ds, *ds))}
    return [d for d in days if d.isoformat() in have]


def _month_report_v2(sales, ym, final=False):
    """month_report() từ RULES_FROM: mỗi phần một mẫu số = số ngày được tính của phần đó (k_days); hàng có thêm lead, na (phần không
    chấm), wait (việc chờ soát), auto (việc đã tự tính), off_days (ngày nghỉ theo Bảng công). Tổng KPI chấm điểm = trung bình có trọng số
    các phần có số (phần không chấm chia lại trọng số)."""
    y, m = int(ym[:4]), int(ym[5:7])
    today = _now().date()
    all_days = workdays(y, m, since=started())
    hol = holidays([d.isoformat() for d in all_days])
    current = (y, m) == (today.year, today.month)
    D, days = daily([s["sale"] for s in sales], y, m, final=final)
    have = [d for d in data_days(days, sent=True) if d.isoformat() not in hol]
    c = cfg()
    leads, in_team = todo.auto_sales(), {s["sale"] for s in todo._sales(None)}
    lt = {}
    if ym >= kpi_close.LEAD_TODO_FROM:                                     # trưởng nhóm sale: to-do = % To-do leader của tháng
        from . import todo_lead
        lt = todo_lead.month_pcts([s["sale"] for s in sales if s["sale"] in leads and s["sale"] in in_team], ym, final=final)
    rows = []
    for s in sales:
        per = D.get(s["sale"], {})
        lead = s["sale"] in leads
        ld = lt.get(s["sale"]) if lead and s["sale"] in in_team else None
        na = list(TODO_PARTS) if (lead and ld is None) or s["sale"] not in in_team else []
        r = {"sale": s["sale"], "team": s["team"], "lead": lead, "na": na, "na_why": ("lead" if lead else "no_team") if na else None}
        for k, _ in PARTS:
            vals = [v[k] for v in per.values() if v.get(k) is not None]
            r[k] = round(sum(vals) / len(vals) * 100, 1) if vals else None
            r[k + "_days"] = len(vals)
        if ld is not None:
            for k in TODO_PARTS:                                           # cùng một % cho cả ba phần to-do; *_days = số việc đã chấm
                r[k], r[k + "_days"] = ld["pct"], ld["n"]
            r["lead_todo"] = {f: ld[f] for f in ("pass", "fail", "wait", "todo", "n", "pct")}
        zd = [v for v in per.values() if v.get("reply_src") == "zalo"] if ld is None else []
        if zd:                                                              # Trả lời KH theo Zalo: tổng lượt đúng hạn / tổng lượt cả tháng
            ok, n = sum(v["reply_ok"] for v in zd), sum(v["reply_n"] for v in zd)
            r.update(reply=round(ok / n * 100, 1) if n else None, reply_days=sum(1 for v in zd if v["reply_n"]), reply_src="zalo",
                     reply_ok=ok, reply_n=n, reply_nodata=sum(v.get("reply_nodata") or 0 for v in zd),
                     reply_off=sum(v.get("reply_off") or 0 for v in zd))
        r["wait"] = sum(v.get("wait") or 0 for v in per.values())
        r["auto"] = sum(v.get("auto") or 0 for v in per.values())
        r["off_days"] = sum(1 for v in per.values() if v.get("off") == "leave")
        ws = [(c["weights"][k], r[k]) for k, _ in PARTS if r[k] is not None and c["weights"][k] > 0]
        r["total"] = round(sum(w * v for w, v in ws) / sum(w for w, _ in ws), 1) if ws else None
        rows.append(r)
    st = started()
    wd = [d.isoformat() for d in days if d.isoformat() not in hol]      # ngày lễ không tính phần nào: không kể vào dòng giải thích
    snap = _snap_src(wd)
    return {"ym": ym, "rows": rows, "workdays": len([d for d in all_days if d.isoformat() not in hol]),
            "elapsed": len([d for d in days if d.isoformat() not in hol]), "current": current, "base": len(have),
            "no_data": [d.isoformat() for d in days if d not in have and d.isoformat() not in hol],
            "debt_sheet": [d for d in wd if snap.get(d) == "sheet"],            # ngày chỉ có số nhập từ file kế toán
            "debt_sheet_some": _sheet_some(wd),                                # lẫn số file (sale có trong file) và số CRM
            "since": st.isoformat() if st and st > date(y, m, 1) else None,
            "rules": "v2", "rules_from": kpi_close.RULES_FROM, "lead_from": kpi_close.LEAD_TODO_FROM, "holidays": sorted(hol), "auto_hours": c["auto_hours"],
            "auto_rule": c["auto_rule"], "today": today.isoformat() if current and not final else None, "final": bool(final)}


def _month_report(sales, ym, final=False):
    """% tháng từng phần của từng sale. Trước RULES_FROM (v1): mỗi phần chia cho số ngày phần đó có số của sale đó (k_days, xem
    _daily_v1); từ todo_from() (TODO_CRM_FROM) hàng có thêm wait / auto / off_days như từ RULES_FROM; tổng = Σ trọng số × % phần."""
    if kpi_close.rules(ym) == "v2":
        return _month_report_v2(sales, ym, final)
    y, m = int(ym[:4]), int(ym[5:7])
    today = _now().date()
    all_days = workdays(y, m, since=started())
    current = (y, m) == (today.year, today.month)
    D, days = daily([s["sale"] for s in sales], y, m, final=final)
    have = data_days(days)
    c, tf = cfg(), todo_from(ym)
    rows = []
    for s in sales:
        per = D.get(s["sale"], {})
        r = {"sale": s["sale"], "team": s["team"]}
        for k, _ in PARTS:
            vals = [v[k] for v in per.values() if v.get(k) is not None]
            r[k] = round(sum(vals) / len(vals) * 100, 1) if vals else None      # mẫu số riêng: ngày phần đó có số của sale
            r[k + "_days"] = len(vals)
        if tf:
            r["wait"] = sum(v.get("wait") or 0 for v in per.values())
            r["auto"] = sum(v.get("auto") or 0 for v in per.values())
            r["off_days"] = sum(1 for v in per.values() if v.get("off") == "leave")
        r["total"] = round(sum(c["weights"][k] * (r[k] or 0) / 100 for k, _ in PARTS), 1) if any(r[k] is not None for k, _ in PARTS) else None
        rows.append(r)
    st = started()
    ds = [d.isoformat() for d in days]
    snap = _snap_src(ds)
    return {"ym": ym, "rows": rows, "workdays": len(all_days), "elapsed": len(days), "current": current, "base": len(have),
            "no_data": [d.isoformat() for d in days if d not in have],
            "debt_no_data": [d for d in ds if d not in snap], "debt_rebuild": [d for d in ds if snap.get(d) == "rebuild"],
            "debt_sheet": [d for d in ds if snap.get(d) == "sheet"],                  # ngày chỉ có số sheet / file kế toán (_SHEET)
            "debt_sheet_some": _sheet_some(ds),                                        # lẫn số file (sale có trong file) và số CRM
            "since": st.isoformat() if st and st > date(y, m, 1) else None, "rules": "v1", "rules_from": kpi_close.RULES_FROM,
            "todo_from": tf, "lead_auto_from": todo.LEAD_AUTO_FROM, "auto_hours": c["auto_hours"], "auto_rule": c["auto_rule"],
            "today": today.isoformat() if current and not final and tf else None, "final": bool(final)}


def month_report(sales, ym, final=False):
    """% tháng từng phần của từng sale (_month_report) rồi áp số kế toán sửa tay % cả tháng (kpi_month_manual, _apply_manual) — mọi chỗ
    dùng % tháng (trang KPI theo sale, cửa sổ từng sale, KPI tổng hợp, bản chốt, trợ lý) đều đi qua hàm này."""
    return _apply_manual(_month_report(sales, ym, final), ym)


# ---------------------------------------------------------------------------
# Kế toán sửa % cả tháng (kpi_month_manual): % Công nợ đạt của từng sale — chép từ file kế toán tự chấm
# ---------------------------------------------------------------------------
def manual_rows(ym):
    """{(sale, phần): {pct, note, by, by_user, at}} — số kế toán sửa tay % cả tháng ym (bảng kpi_month_manual)."""
    return {(r["sale"], r["part"]): {"pct": r["pct"], "note": r["note"] or "", "by": r["by_name"] or r["by_user"] or "",
                                     "by_user": r["by_user"], "at": r["at"]}
            for r in db.rows("SELECT sale, part, pct, note, by_user, by_name, at FROM kpi_month_manual WHERE ym=? AND pct IS NOT NULL",
                             (str(ym)[:7],))}


def manual_mark(ym, con=None):
    """Dấu số sửa tay của tháng ym = id lớn nhất trong nhật ký kpi_month_manual_log (mỗi lần sửa / bỏ sửa ghi một dòng, cùng giao dịch
    với kpi_month_manual; id tự tăng không dùng lại). Chốt tháng (kpi_total.close_month) đọc dấu trước khi tính bản chụp rồi đọc lại trong
    giao dịch ghi: khác nhau = có người sửa trong lúc tính, bản chụp thiếu số đó. con = kết nối đang giữ giao dịch ghi."""
    q, a = "SELECT COALESCE(MAX(id), 0) m FROM kpi_month_manual_log WHERE ym=?", (str(ym)[:7],)
    return (con.execute(q, a).fetchone() if con is not None else db.one(q, a))["m"]


def score_total(r, rules, c=None):
    """Tổng KPI chấm điểm của một dòng month_report từ % các phần — đúng công thức của _month_report: v1 = Σ trọng số × % phần / 100
    (phần chưa có số tính 0); v2 = trung bình có trọng số các phần có số (phần không chấm chia lại trọng số)."""
    w = (c or cfg())["weights"]
    if rules == "v2":
        ws = [(w[k], r[k]) for k, _ in PARTS if r.get(k) is not None and w[k] > 0]
        return round(sum(a * v for a, v in ws) / sum(a for a, _ in ws), 1) if ws else None
    return round(sum(w[k] * (r.get(k) or 0) / 100 for k, _ in PARTS), 1) if any(r.get(k) is not None for k, _ in PARTS) else None


def _apply_manual(rep, ym):
    """Số kế toán sửa (kpi_month_manual) thay số CRM của phần đó trong từng dòng month_report: k = số sửa, k_auto = số CRM tính (None =
    CRM chưa có số), k_manual = {pct, note, by, by_user, at}; tổng KPI chấm điểm (total) tính lại. Phần không chấm (na) giữ nguyên."""
    M = manual_rows(ym) if rep.get("rows") else {}
    if not M:
        return rep
    c = cfg()
    for r in rep["rows"]:
        hit = False
        for k in MANUAL_PARTS:
            m = M.get((r["sale"], k))
            if m and k not in (r.get("na") or ()):
                r[k + "_auto"], r[k], r[k + "_manual"] = r.get(k), m["pct"], dict(m)
                hit = True
        if hit:
            r["total"] = score_total(r, rep.get("rules"), c)
    return rep


def _manual_pct(v):
    """% sửa tay gửi lên: None / "" = bỏ sửa (về số CRM); số 0–100, tối đa 1 chữ số thập phân, nhận dấu phẩy hoặc chấm (dấu % ở cuối bỏ qua)."""
    import re
    from decimal import Decimal
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    s = "" if isinstance(v, bool) else str(v).strip().removesuffix("%").strip().replace(",", ".", 1)
    if len(s) > 12 or not re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", s):          # chữ, "1e2", "nan", "8,5,1"…: không nhận
        raise HTTPException(400, "% Công nợ đạt phải là số — VD 85 hoặc 85,5")
    x = Decimal(s)
    if not 0 <= x <= 100:
        raise HTTPException(400, "% Công nợ đạt phải từ 0 đến 100")
    if x != x.quantize(Decimal("0.1")):
        raise HTTPException(400, "% Công nợ đạt ghi tối đa 1 chữ số thập phân — VD 85,5")
    return float(x.quantize(Decimal("0.1"))) + 0.0


def _ym_arg(ym, what="Tháng"):
    ym = str(ym or "").strip()[:7]
    try:
        date.fromisoformat(ym + "-01")
    except ValueError:
        raise HTTPException(400, f"{what} không hợp lệ (YYYY-MM)")
    return ym


def _kpi_sales():
    """{sale: team} được chấm KPI: sale ở Xếp team (trang KPI theo sale) và người được chấm KPI tổng hợp — bỏ sale không chấm KPI (⚙ Quy tắc)."""
    from . import kpi_total                              # tránh vòng import (kpi_total nạp kpi_score)
    ex = set(cfg()["exclude"])
    out = {s["sale"]: s["team"] for s in todo._sales(None) if s["sale"] not in ex}
    for p in kpi_total.scored():
        out.setdefault(p["sale"], p["team"])
    return out


def _manual_last(ym, sale, part="debt"):
    """Lần sửa / bỏ sửa gần nhất và số lần trong nhật ký của (tháng, sale, phần) — dòng "Sửa lần cuối" ở cửa sổ từng sale."""
    L = db.rows("""SELECT old_pct, new_pct, auto_pct, note, by_user, by_name, at FROM kpi_month_manual_log
                   WHERE ym=? AND sale=? AND part=? ORDER BY id DESC""", (ym, sale, part))
    last = dict(L[0], by=L[0]["by_name"] or L[0]["by_user"] or "") if L else None
    return last, len(L)


@router.post("/manual")
async def manual_save(request: Request, user=Depends(current_user)):
    """Kế toán / BGĐ / quản trị (quyền như ⚙ Quy tắc) sửa % cả tháng một phần của một sale: {ym, sale, part: 'debt', pct, note}.
    pct null / "" = bỏ sửa (về số CRM). Số 0–100, tối đa 1 chữ số thập phân; đặt số thì bắt buộc lý do. Tháng tương lai 400, tháng đã
    chốt KPI 409. Ghi nhật ký kpi_month_manual_log (số cũ → mới, số CRM lúc đó, lý do, ai, lúc nào)."""
    if not todo.full(user):
        raise HTTPException(403, "Chỉ kế toán / BGĐ / quản trị sửa % Công nợ đạt")
    b = await request.json()
    if not isinstance(b, dict):
        raise HTTPException(400, "Thiếu tháng / sale")
    ym = _ym_arg(b.get("ym"))
    mm = kpi_close.mm(ym)
    if ym > _now().strftime("%Y-%m"):
        raise HTTPException(400, f"Tháng {mm} chưa tới — chưa sửa được % Công nợ đạt")
    part = str(b.get("part") or "debt")
    if part not in MANUAL_PARTS:
        raise HTTPException(400, "Chỉ sửa được % Công nợ đạt")
    sale = str(b.get("sale") or "").strip()
    pct, note = _manual_pct(b.get("pct")), str(b.get("note") or "").strip()[:500]
    if pct is not None and not note:
        raise HTTPException(400, "Ghi lý do sửa — VD: theo file kế toán tự chấm tháng " + mm)
    closed_msg = f"KPI tháng {mm} đã chốt — mở chốt KPI (tab KPI tổng hợp › Mở lại tháng) rồi mới sửa được % Công nợ đạt"
    if kpi_close.closed(ym):
        raise HTTPException(409, closed_msg)
    team = _kpi_sales().get(sale)
    had = db.one("SELECT pct FROM kpi_month_manual WHERE ym=? AND sale=? AND part=?", (ym, sale, part))
    if team is None and (pct is not None or not had):
        raise HTTPException(400, "Không thấy sale này trong danh sách chấm KPI tháng " + mm)
    from starlette.concurrency import run_in_threadpool
    auto = None
    if team is not None:                                 # số CRM tự tính lúc sửa (ghi nhật ký, trả về để hiện "CRM tính X%")
        rep = await run_in_threadpool(_month_report, [{"sale": sale, "team": team}], ym)
        auto = (rep["rows"] or [{}])[0].get(part)
    by, name, at = user["username"], user.get("display_name") or user["username"], work._iso(_now())
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM kpi_close WHERE ym=?", (ym,)).fetchone():
            raise HTTPException(409, closed_msg)          # vừa chốt trong lúc tính: không ghi (thoát khối = huỷ giao dịch)
        old = con.execute("SELECT pct, note FROM kpi_month_manual WHERE ym=? AND sale=? AND part=?", (ym, sale, part)).fetchone()
        old_pct = old["pct"] if old else None
        changed = old_pct != pct or (pct is not None and (old["note"] or "") != note)
        if changed:
            if pct is None:
                con.execute("DELETE FROM kpi_month_manual WHERE ym=? AND sale=? AND part=?", (ym, sale, part))
            else:
                con.execute("""INSERT INTO kpi_month_manual(ym,sale,part,pct,note,by_user,by_name,at) VALUES(?,?,?,?,?,?,?,?)
                               ON CONFLICT(ym,sale,part) DO UPDATE SET pct=excluded.pct, note=excluded.note, by_user=excluded.by_user,
                               by_name=excluded.by_name, at=excluded.at""", (ym, sale, part, pct, note, by, name, at))
            con.execute("""INSERT INTO kpi_month_manual_log(ym,sale,part,old_pct,new_pct,auto_pct,note,by_user,by_name,at)
                           VALUES(?,?,?,?,?,?,?,?,?,?)""", (ym, sale, part, old_pct, pct, auto, note, by, name, at))
    if changed:
        request.state.live = {"text": f"{name} {'sửa' if pct is not None else 'bỏ sửa'} % Công nợ đạt KPI tháng {mm}"}
    cur = manual_rows(ym).get((sale, part))
    return {"ok": True, "ym": ym, "sale": sale, "part": part, "pct": pct, "auto": auto, "manual": cur, "changed": changed}


@router.get("/manual/log")
def manual_log(ym: str = None, sale: str = None, user=Depends(current_user)):
    """Nhật ký kế toán sửa / bỏ sửa % cả tháng (tháng ym, một sale hoặc mọi sale người xem được — như trang KPI theo sale)."""
    ym = _ym_arg(ym or _now().strftime("%Y-%m"))
    see = _see(user)
    sale = (sale or "").strip()
    if sale and see is not None and sale not in see:
        raise HTTPException(404, "Không thấy sale")
    q, a = "SELECT * FROM kpi_month_manual_log WHERE ym=?", [ym]
    if sale:
        q, a = q + " AND sale=?", a + [sale]
    vis = None if see is None else set(see)
    rows = [{"id": r["id"], "ym": r["ym"], "sale": r["sale"], "part": r["part"], "old": r["old_pct"], "new": r["new_pct"],
             "auto": r["auto_pct"], "note": r["note"] or "", "by": r["by_name"] or r["by_user"] or "", "by_user": r["by_user"], "at": r["at"]}
            for r in db.rows(q + " ORDER BY id DESC", tuple(a)) if vis is None or r["sale"] in vis]
    return {"ym": ym, "sale": sale or None, "rows": rows}


def todo_waiting(sales, ym):
    """Việc to-do đã báo mà chưa ai chấm của tháng ym: {sale: {"sent": số việc, "wait": số việc còn trong hạn chờ soát, "old": số việc
    tính theo cách cũ (chưa chấm = không đạt)}} — dùng cho danh sách kiểm tra trước khi chốt. Ngày từ todo_from() (cả tháng từ
    RULES_FROM; tháng 12/2026 từ TODO_CRM_FROM): chỉ đếm ngày được tính — bỏ ngày sale nghỉ cả ngày, ngày trưởng nhóm tự ĐẠT; từ
    RULES_FROM bỏ thêm ngày lễ, trưởng nhóm, sale chưa xếp team; việc chưa chấm khi chốt tự tính theo quy tắc. Ngày trước đó (old):
    mọi ngày thứ Hai – thứ Bảy (trừ ngày trưởng nhóm tự ĐẠT)."""
    if not sales:
        return {}
    y, m = int(ym[:4]), int(ym[5:7])
    days = workdays(y, m, upto=_now().date())
    ds = [d.isoformat() for d in days]
    if not ds:
        return {}
    v2, tf = kpi_close.rules(ym) == "v2", todo_from(ym)
    new = [d for d in ds if tf and d >= tf]
    leads, in_team = todo.auto_sales(), {s["sale"] for s in todo._sales(None)}
    hol, off = (holidays(ds) if v2 else set()), (off_days(sales, new) if new else set())
    c, kpi, now_iso = cfg(), _kpi_of(), work._iso(_now())
    out = {}
    for r in db.rows(f"""SELECT d, sale, item, status, value, updated FROM todo_checks WHERE status='sent'
                         AND d IN ({','.join('?' * len(ds))}) AND sale IN ({','.join('?' * len(sales))})""", (*ds, *sales)):
        s, d = r["sale"], r["d"]
        if v2 and (d in hol or _todo_na(s, d, leads, in_team)):
            continue
        if s in leads and d >= todo.LEAD_AUTO_FROM:
            continue                                     # ngày trưởng nhóm tự ĐẠT (tháng trước RULES_FROM)
        auto = bool(tf) and d >= tf
        if auto and (s, d) in off:
            continue
        a = out.setdefault(s, {"sent": 0, "wait": 0, "old": 0})
        a["sent"] += 1
        if not auto:
            a["old"] += 1
        elif effective(r, kpi.get(r["item"]), now_iso, c["auto_hours"], c["auto_rule"])[0] == "wait":
            a["wait"] += 1
    return out


def _see(user):
    return None if todo.full(user) else team_names(user, team=True)


def _view(ym, see, final=False):
    """Số liệu trang KPI chấm điểm tháng ym cho những sale trong phạm vi see (None = tất cả)."""
    all_sales = todo._sales(see)
    ex = set(cfg()["exclude"])
    sales = [s for s in all_sales if s["sale"] not in ex]
    r = month_report(sales, ym, final=final)
    r["excluded"] = [s["sale"] for s in all_sales if s["sale"] in ex]
    r["all_sales"] = [s["sale"] for s in all_sales]
    r.update(cfg=cfg(), parts=[{"k": k, "name": n} for k, n in PARTS],
             teams=list(dict.fromkeys(s["team"] for s in sales)),
             snap_at=last_snap_at())
    r.update(debt_from=DEBT_RULE_FROM, min_debt=min_debt())        # cách đếm công nợ từ DEBT_RULE_FROM (dòng giải thích trên trang)
    return r


def last_snap_at():
    """Lần CRM tự chốt công nợ gần nhất (bỏ dòng tính bù / nhập từ sheet — không thì "chốt lần cuối" là giờ chạy tính bù)."""
    return (db.one(f"SELECT MAX(at) at FROM kpi_debt_daily WHERE {_CRM}") or {}).get("at")


def close_view(ym):
    """KPI chấm điểm cả tháng ym của mọi sale (chưa lọc theo người xem), tính như lúc chốt (việc đã báo chưa chấm tự tính theo
    quy tắc) — phần "score" của bản chốt tháng (kpi_close)."""
    return _view(ym, None, final=True)


def _closed_score(ym):
    """Phần KPI chấm điểm trong bản chốt của tháng ym (None = tháng chưa chốt)."""
    if not kpi_close.closed(ym):
        return None
    return (kpi_close.snapshot(ym) or {}).get("score")


@router.get("")
def overview(ym: str = None, user=Depends(current_user)):
    ym = (ym or _now().strftime("%Y-%m"))[:7]
    see = _see(user)
    snap = _closed_score(ym)
    if snap:                                        # tháng đã chốt: đọc bản chụp, lọc theo người xem
        vis = None if see is None else set(see)
        r = snap
        r["rows"] = [x for x in r.get("rows") or [] if vis is None or x["sale"] in vis]
        r["excluded"] = [n for n in r.get("excluded") or [] if vis is None or n in vis]
        r["all_sales"] = [n for n in r.get("all_sales") or [] if vis is None or n in vis]
        r["teams"] = list(dict.fromkeys(x["team"] for x in r["rows"]))
        r["cfg_closed"], r["cfg"] = r.get("cfg"), cfg()          # cfg: cài đặt hiện tại (để sửa); cfg_closed: cài đặt lúc chốt
        r["current"] = False
        r.setdefault("debt_from", DEBT_RULE_FROM)                # bản chốt trước khi có cách đếm mới: chỉ tháng trước mốc
        r.setdefault("min_debt", min_debt())
    else:
        r = _view(ym, see)
    r["full"] = todo.full(user)
    r["closed"] = kpi_close.closed(ym)
    r["todo_crm_from"] = TODO_CRM_FROM              # ⚙ Quy tắc: số giờ chờ soát / tự tính áp cho to-do từ ngày này
    return r


@router.get("/sale")
def sale_detail(sale: str, ym: str = None, user=Depends(current_user)):
    ym = (ym or _now().strftime("%Y-%m"))[:7]
    sales = [s for s in todo._sales(_see(user)) if s["sale"] == sale]
    if not sales:
        raise HTTPException(404, "Không thấy sale")
    D, days = daily([sale], int(ym[:4]), int(ym[5:7]))
    c = cfg()
    v2, tf = kpi_close.rules(ym) == "v2", todo_from(ym)
    rows = []
    for d in days:
        v = D.get(sale, {}).get(d.isoformat(), {})
        # KPI ngày = trung bình có trọng số các phần có số của ngày đó
        ws = [(c["weights"][k], v[k]) for k, _ in PARTS if v.get(k) is not None and c["weights"][k] > 0]
        kd = sum(w * x for w, x in ws) / sum(w for w, _ in ws) if ws else None
        row = {"d": d.isoformat(), **{k: (None if v.get(k) is None else round(v[k] * 100, 1)) for k, _ in PARTS},
               "owing": v.get("owing"), "overdue": v.get("overdue"), "kpi": None if kd is None else round(kd * 100, 1),
               "nodata": v.get("nodata") or [], "debt_src": v.get("debt_src")}
        if v2 or (tf and d.isoformat() >= tf):         # ngày chấm to-do theo luật mới: chờ soát / tự tính / hôm nay / nghỉ
            row.update(off=v.get("off"), today=bool(v.get("today")), na=bool(v.get("na")), wait=v.get("wait") or 0, auto=v.get("auto") or 0)
        if v.get("reply_src") == "zalo":
            row.update(reply_ok=v["reply_ok"], reply_n=v["reply_n"], reply_nodata=v.get("reply_nodata") or 0, reply_off=v.get("reply_off") or 0)
        rows.append(row)
    # khách quá hạn: lần CRM tự chốt gần nhất (bỏ dòng tính bù và dòng nhập từ sheet / file kế toán — _SHEET, không có danh sách khách)
    last = db.one(f"SELECT d, detail FROM kpi_debt_daily WHERE sale=? AND {_CRM} ORDER BY d DESC LIMIT 1", (sale,))
    closed = kpi_close.closed(ym)
    rep = next((x for x in (_closed_score(ym) or {}).get("rows") or [] if x.get("sale") == sale), None) if closed else None
    out = {"sale": sale, "ym": ym, "rows": rows, "cfg": c, "parts": [{"k": k, "name": n} for k, n in PARTS],
           "overdue_list": json.loads(last["detail"] or "[]") if last else [], "overdue_d": last["d"] if last else None,
           "report": rep or month_report(sales, ym)["rows"][0], "closed": closed, "rules": kpi_close.rules(ym),
           "todo_from": tf, "auto_hours": c["auto_hours"], "lead_auto_from": todo.LEAD_AUTO_FROM}
    out.update(debt_from=DEBT_RULE_FROM, min_debt=min_debt())   # cột bảng khách quá hạn: theo dạng dòng (có "term" = đếm như Chấm công nợ)
    if closed:
        out["note"] = ("Đã chốt KPI tháng — % tháng lấy theo bản chốt" if rep else "Sale này không có trong bản chốt — % tháng là số hiện tại") + \
            "; chi tiết từng ngày là số hiện tại (có thể khác bản chốt nếu dữ liệu đổi sau khi chốt)."
    out["manual"] = _manual_box(user, ym, sale, closed)
    return out


def _manual_box(user, ym, sale, closed):
    """Mục "Sửa % Công nợ đạt" của cửa sổ từng sale: can (được sửa: quyền như ⚙ Quy tắc, tháng chưa chốt, không phải tháng tương lai),
    why (người có quyền nhưng chưa sửa được: vì sao), last (lần sửa / bỏ sửa gần nhất), n (số dòng nhật ký)."""
    full = todo.full(user)
    why = None
    if full and closed:
        why = f"KPI tháng {kpi_close.mm(ym)} đã chốt — mở chốt KPI (tab KPI tổng hợp › Mở lại tháng) rồi mới sửa được % Công nợ đạt."
    elif full and ym > _now().strftime("%Y-%m"):
        why = f"Tháng {kpi_close.mm(ym)} chưa tới — chưa sửa được % Công nợ đạt."
    last, n = _manual_last(ym, sale)
    return {"can": bool(full and not why), "why": why, "last": last, "n": n}


@router.post("/settings")
async def settings(request: Request, user=Depends(current_user)):
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ đổi cách tính KPI")
    b = await request.json()
    w = b.get("weights") or {}
    try:
        weights = {k: max(0.0, float(w.get(k, 0))) for k, _ in PARTS}
    except (TypeError, ValueError):
        raise HTTPException(400, "Trọng số phải là số")
    if abs(sum(weights.values()) - 100) > 0.01:
        raise HTTPException(400, f"Tổng trọng số phải bằng 100% (hiện {sum(weights.values()):g}%)")
    cur = cfg()
    ex = b.get("exclude") if isinstance(b.get("exclude"), list) else cur["exclude"]
    ah = cur["auto_hours"]                          # không gửi thì giữ cài đặt cũ
    if b.get("auto_hours") not in (None, ""):
        try:
            ah = float(str(b["auto_hours"]).replace(",", "."))
        except ValueError:
            raise HTTPException(400, "Số giờ chờ soát phải là số")
        if not AUTO_HOURS[0] <= ah <= AUTO_HOURS[1]:
            raise HTTPException(400, f"Số giờ chờ soát trước khi tự tính phải từ {AUTO_HOURS[0]} đến {AUTO_HOURS[1]}")
        ah = int(round(ah))
    ar = b.get("auto_rule") if b.get("auto_rule") in ("kpi", "all") else cur["auto_rule"]
    db.set_meta("kpi_score_cfg", json.dumps({"weights": weights, "rule": "or" if b.get("rule") == "or" else "and",
                                             "exclude": [str(x).strip() for x in ex if str(x).strip()][:100],
                                             "auto_hours": ah, "auto_rule": ar}, ensure_ascii=False))
    return {"ok": True, "cfg": cfg()}


@router.post("/import")
async def import_history(request: Request, user=Depends(current_user)):
    """Nhập lịch sử từ sheet KPI SALE cũ (chỉ quản lý): rows = [{d, sale, owing, overdue, reply, teamwork, list}] — % dạng 0–1,
    thiếu cột nào thì bỏ qua cột đó. Ngày đã có số chốt tự động thì số công nợ trong sheet ghi đè (sheet là số kế toán đã chốt).
    Dòng thuộc tháng đã chốt KPI thì bỏ qua (trả số dòng locked)."""
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ nhập lịch sử KPI")
    b = await request.json()
    now = work._iso(_now())
    shut = {r["ym"] for r in db.rows("SELECT ym FROM kpi_close")}
    n_debt = n_part = locked = 0
    with db.cursor() as con:
        for r in (b.get("rows") or [])[:20000]:
            try:
                d = date.fromisoformat(str(r.get("d"))[:10]).isoformat()
            except ValueError:
                continue
            sale = str(r.get("sale") or "").strip()
            if not sale:
                continue
            if d[:7] in shut:
                locked += 1
                continue
            if r.get("owing") not in (None, "") and r.get("overdue") not in (None, ""):
                con.execute("""INSERT INTO kpi_debt_daily(d,sale,owing,overdue,detail,at,src) VALUES(?,?,?,?,'[]',?,'sheet')
                               ON CONFLICT(d,sale) DO UPDATE SET owing=excluded.owing, overdue=excluded.overdue, at=excluded.at,
                               src='sheet'""",
                            (d, sale, int(float(r["owing"])), int(float(r["overdue"])), now))
                n_debt += 1
            for k in ("reply", "teamwork", "list"):
                v = r.get(k)
                if v in (None, ""):
                    continue
                v = max(0.0, min(1.0, float(v)))
                con.execute("""INSERT INTO kpi_day_manual(d,sale,part,pct,source,at) VALUES(?,?,?,?,'sheet',?)
                               ON CONFLICT(d,sale,part) DO UPDATE SET pct=excluded.pct, at=excluded.at""", (d, sale, k, v, now))
                n_part += 1
    out = {"ok": True, "debt_days": n_debt, "part_days": n_part}
    if locked:
        out["locked"] = locked                      # dòng thuộc tháng đã chốt: không nhập
    return out


@router.post("/snapshot")
def snapshot_now(user=Depends(current_user)):
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ chốt lại công nợ")
    return {"ok": True, "sales": snapshot(force=True)}


def _need_rebuild(user):
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ tính bù công nợ KPI")


async def _rebuild_body(request):
    try:
        b = await request.json()
    except ValueError:
        b = None
    if not isinstance(b, dict):
        raise HTTPException(400, "Thiếu khoảng ngày")
    return b, _day(b.get("from"), "Ngày bắt đầu"), _day(b.get("to") or b.get("from"), "Ngày kết thúc")


@router.get("/rebuild")
def rebuild_preview(d_from: str = Query("", alias="from"), d_to: str = Query("", alias="to"), user=Depends(current_user)):
    """Xem trước tính bù công nợ KPI (chỉ quản lý — như /import; chỉ đọc, không có nút trên giao diện): ?from=YYYY-MM-DD&to=YYYY-MM-DD."""
    _need_rebuild(user)
    return rebuild(_day(d_from, "Ngày bắt đầu"), _day(d_to or d_from, "Ngày kết thúc"))


@router.post("/rebuild")
async def rebuild_api(request: Request, user=Depends(current_user)):
    """Ghi tính bù công nợ KPI (chỉ quản lý): {from, to, write: true} — không ghi đè ngày đã có số. Thiếu write = true thì không làm gì
    (400): xem trước bằng GET /api/kpiscore/rebuild (POST nào cũng làm trang KPI của người khác hiện "có cập nhật")."""
    _need_rebuild(user)
    b, f, t = await _rebuild_body(request)
    if b.get("write") is not True:
        raise HTTPException(400, "Xem trước: GET /api/kpiscore/rebuild?from=YYYY-MM-DD&to=YYYY-MM-DD · ghi: POST kèm write = true")
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(rebuild, f, t, True, user["username"], user.get("display_name") or user["username"])


@router.post("/rebuild/undo")
async def rebuild_undo_api(request: Request, user=Depends(current_user)):
    """Gỡ số công nợ CRM tính bù trong khoảng ngày (chỉ quản lý): {from, to} — chỉ dòng tính bù, tháng đã chốt KPI không gỡ, có nhật ký."""
    _need_rebuild(user)
    _, f, t = await _rebuild_body(request)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(rebuild_undo, f, t, user["username"], user.get("display_name") or user["username"])
