"""KPI tổng hợp của sale: một điểm mỗi tháng gộp mọi đầu việc đang nằm rải rác ở các trang.

* Mục (ITEMS): chỉ tiêu Doanh số / KH mới / KH có mua (tab "Doanh số & chỉ tiêu", bảng kpi_targets) · KPI chấm điểm (Công nợ,
  Trả lời KH, Làm việc nhóm, List công việc — kpi_score.py) · Hỗ trợ khách (số lần đi điểm bán / tặng quà trải nghiệm / mời khách
  lên VP ký HĐ trong tháng, theo người phụ trách — pos.py) · Chiến dịch banner (số khách đã đăng banner, có link bài, trong tháng —
  banner.py). Thêm đầu việc mới: thêm một dòng vào ITEMS và một nhánh đếm trong _actuals — trang và cài đặt tự có.
* % đạt mỗi mục = thực tế / chỉ tiêu (mục KPI chấm điểm đã là %), tính vào điểm tối đa bằng mức trần (mặc định 100%).
  Mục Công nợ: kế toán sửa % cả tháng của sale (kpi_score.month_report áp kpi_month_manual) thì thực tế = số sửa, mục kèm manual
  {pct, note, by, at} và auto (số CRM tính).
* Điểm cá nhân = Σ trọng số × % đạt / Σ trọng số của các mục có chỉ tiêu (mục chưa đặt chỉ tiêu / chưa có số không tính, ghi độ phủ).
* Trưởng nhóm sale: (100 − x)% điểm cá nhân + x% trung bình điểm cá nhân các thành viên khác trong team (mặc định x = 50).
* Team: trung bình điểm cá nhân các thành viên.
* Kế hoạch theo tháng (bảng kpi_plan): trọng số + chỉ tiêu chung từng mục (sale = ''), chỉ tiêu riêng từng sale ghi đè; tháng chưa
  đặt dùng kế hoạch của tháng gần nhất trước đó (chưa tháng nào đặt thì dùng trọng số mặc định, mục đếm chưa có chỉ tiêu).
  Mức trần và phần team của trưởng nhóm cũng lưu theo tháng (dòng _cap / _lead, sale = '', số ở cột weight); tháng gốc chưa có
  thì dùng cài đặt chung cũ (meta kpi_total_cfg). lead_day (meta, mọi tháng): trưởng nhóm đặt chỉ tiêu tháng này tới hết ngày đó.
* Từ tháng kpi_close.RULES_FROM: ba phần to-do của sale chưa xếp team không chấm (na) — trọng số chia lại cho các mục còn lại, độ phủ
  vẫn 100%; trưởng nhóm sale: ba phần to-do = % To-do leader (từ kpi_close.LEAD_TODO_FROM, app/todo_lead.py); Hỗ trợ khách chỉ
  tính lần không có chi phí / nhập từ sheet cũ / chi phí đã duyệt (đang chờ duyệt: trả riêng "pending", bị từ chối / đã rút: không tính).
* Chốt tháng (kpi_close, /close): lưu bản chụp cả tháng — /api/kpitotal, /api/kpi, /api/kpiscore của tháng đã chốt đọc bản chụp,
  đặt chỉ tiêu / kế hoạch của tháng đó trả 409 (to-do, Hỗ trợ khách vẫn sửa được — bản chụp không đổi); mở lại phải ghi lý do
  (kpi_close_log giữ bản chụp cũ).
"""
import json
import re
import unicodedata
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, extras, kpi_close, kpi_score, todo, work
from .main_auth import allowed, current_user, is_mgr

router = APIRouter(prefix="/api/kpitotal")

# (khoá, tên, nhóm, đơn vị, loại, trọng số mặc định, trang nguồn)
#   target: chỉ tiêu đặt ở tab "Doanh số & chỉ tiêu" · pct: đã là % (KPI chấm điểm) · count: đếm, chỉ tiêu ở kế hoạch tháng
ITEMS = [
    ("rev", "Doanh số", "Chỉ tiêu", "đ", "target", 30, "kpi"),
    ("new", "KH mới", "Chỉ tiêu", "khách", "target", 5, "kpi"),
    ("buy", "KH có mua", "Chỉ tiêu", "khách", "target", 5, "kpi"),
    ("debt", "Công nợ", "KPI chấm điểm", "%", "pct", 15, "kpi"),
    ("reply", "Trả lời KH", "KPI chấm điểm", "%", "pct", 10, "tasks"),
    ("teamwork", "Làm việc nhóm", "KPI chấm điểm", "%", "pct", 5, "tasks"),
    ("list", "List công việc", "KPI chấm điểm", "%", "pct", 10, "tasks"),
    ("pos_store", "Đi điểm bán", "Hỗ trợ khách", "lần", "count", 5, "pos"),
    ("pos_gift", "Tặng quà trải nghiệm", "Hỗ trợ khách", "lần", "count", 5, "pos"),
    ("pos_office", "Khách lên VP ký HĐ", "Hỗ trợ khách", "lần", "count", 5, "pos"),
    ("banner", "Khách đăng banner", "Chiến dịch banner", "khách", "count", 5, "banner"),
]
KEYS = [i[0] for i in ITEMS]
KIND = {i[0]: i[4] for i in ITEMS}
TARGET_FIELD = {"rev": "revenue", "new": "new_customers", "buy": "buying_customers"}
DEF_CFG = {"cap": 100.0, "lead": 50.0}
LEAD_DAY = 5                  # [MẶC ĐỊNH] trưởng nhóm đặt chỉ tiêu tháng này cho team tới hết ngày 05 (0 = không giới hạn)
NO_TEAM = "(Chưa xếp team)"
RQ_WAIT = ("pending", "returned", "draft")     # đề xuất duyệt chi phí Hỗ trợ khách chưa xong (request.OPEN)
REMIND_FROM = "2026-12"       # [MẶC ĐỊNH] tháng đầu tiên nhắc chốt KPI (tháng trước đó vẫn chốt được nếu muốn, chỉ không nhắc)


def _meta_cfg():
    try:
        v = json.loads(db.get_meta("kpi_total_cfg") or "{}")
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def cfg(ym=None):
    """Mức trần % đạt mỗi mục (100 – 200) và phần trung bình team trong KPI trưởng nhóm (0 – 100%) của tháng ym — lưu theo tháng
    (dòng _cap / _lead trong kế hoạch tháng gốc của ym); tháng gốc chưa có (hoặc ym = None) thì dùng cài đặt chung cũ (meta).
    lead_day (mọi tháng): trưởng nhóm sale đặt chỉ tiêu tháng này cho team tới hết ngày này (0 = không giới hạn)."""
    v = _meta_cfg()
    per = {}
    base = plan_base(ym) if ym else None
    if base:
        per = {r["item"][1:]: r["weight"] for r in db.rows(
            "SELECT item, weight FROM kpi_plan WHERE ym=? AND sale='' AND item IN ('_cap','_lead')", (base,))}
    out = {}
    for k, d in DEF_CFG.items():
        try:
            out[k] = float(per[k] if per.get(k) is not None else v.get(k, d))
        except (TypeError, ValueError, AttributeError):
            out[k] = d
    out["cap"] = min(200.0, max(100.0, out["cap"]))
    out["lead"] = min(100.0, max(0.0, out["lead"]))
    try:
        ld = int(float(v.get("lead_day", LEAD_DAY)))
    except (TypeError, ValueError):
        ld = LEAD_DAY
    out["lead_day"] = min(28, max(0, ld))
    return out


def _ym(ym):
    ym = (ym or work.now().strftime("%Y-%m"))[:7]
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", ym):
        raise HTTPException(400, "Tháng không hợp lệ (YYYY-MM)")
    return ym


def plan_base(ym):
    """Tháng gốc của kế hoạch dùng cho ym: tháng gần nhất ≤ ym đã đặt kế hoạch (None = chưa tháng nào)."""
    r = db.one("SELECT MAX(ym) ym FROM kpi_plan WHERE ym<=?", (ym,))
    return r["ym"] if r and r["ym"] else None


def plan(ym):
    """Kế hoạch dùng cho tháng ym: tháng gần nhất ≤ ym đã đặt (base), trọng số + chỉ tiêu chung từng mục, chỉ tiêu riêng từng sale."""
    base = plan_base(ym)
    items = {k: {"weight": 0.0 if base else float(w), "target": 0.0} for k, _, _, _, _, w, _ in ITEMS}   # mục mới thêm: theo dõi, chưa tính điểm
    sales = {}
    for x in db.rows("SELECT item, sale, weight, target FROM kpi_plan WHERE ym=?", (base,)) if base else []:
        if x["item"] not in items:
            continue
        if x["sale"]:
            sales[(x["sale"], x["item"])] = float(x["target"] or 0)
        else:
            items[x["item"]] = {"weight": float(x["weight"] or 0), "target": float(x["target"] or 0)}
    return {"ym": base, "items": items, "sales": sales}


def _fold(s):
    return " ".join(unicodedata.normalize("NFC", str(s or "")).casefold().split())


def _known_sales():
    names = {r["s"] for r in db.rows("SELECT TRIM(sale) s FROM teams WHERE COALESCE(sale,'')<>''")}
    names |= {r["s"] for r in db.rows("SELECT TRIM(sale_name) s FROM crm_users WHERE COALESCE(sale_name,'')<>''")}
    return {_fold(n): n for n in names if n}


def _month(ym):
    first = date.fromisoformat(ym + "-01")
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _actuals(ym, first, last):
    """Số đếm theo tháng: {(sale, mục): số} cho Hỗ trợ khách (theo người phụ trách) và banner (theo sale của khách);
    kèm người phụ trách Hỗ trợ khách không khớp tên sale nào (không tính KPI được) và {(sale, mục): số lần đang chờ duyệt chi phí}.
    Từ RULES_FROM: lần hỗ trợ chỉ tính khi không có đề xuất chi phí (không chi phí / nhập từ sheet cũ) hoặc chi phí đã duyệt;
    đang chờ duyệt / bị trả lại → "chờ duyệt" (chưa tính); bị từ chối / đã rút → không tính."""
    known, out, miss, pend = _known_sales(), {}, {}, {}
    if kpi_close.rules(ym) == "v2":
        sql = f"""SELECT p.owner, p.kind, CASE WHEN p.rq_id IS NULL OR q.status='approved' THEN 'ok'
                         WHEN q.status IN ({','.join('?' * len(RQ_WAIT))}) THEN 'wait' ELSE 'no' END st, COUNT(*) n
                  FROM pos_support p LEFT JOIN rq_requests q ON q.id=p.rq_id WHERE p.day BETWEEN ? AND ? GROUP BY 1, 2, 3"""
        args = (*RQ_WAIT, first, last)
    else:
        sql, args = "SELECT owner, kind, 'ok' st, COUNT(*) n FROM pos_support WHERE day BETWEEN ? AND ? GROUP BY owner, kind", (first, last)
    for r in db.rows(sql, args):
        k = "pos_" + (r["kind"] or "")
        if k not in KIND or r["st"] == "no":
            continue
        s = known.get(_fold(r["owner"]))
        if s is None:
            o = (r["owner"] or "").strip() or "(chưa ghi)"
            miss[o] = miss.get(o, 0) + r["n"]
            continue
        box = out if r["st"] == "ok" else pend
        box[(s, k)] = box.get((s, k), 0) + r["n"]
    for r in db.rows("""SELECT TRIM(sale) s, COUNT(*) n FROM banner_rows WHERE COALESCE(post_url,'')<>''
                        AND substr(COALESCE(posted_at, updated, created),1,7)=? GROUP BY 1""", (ym,)):
        s = known.get(_fold(r["s"]), r["s"])
        out[(s, "banner")] = out.get((s, "banner"), 0) + r["n"]
    return out, [{"owner": k, "n": v} for k, v in sorted(miss.items(), key=lambda x: -x[1])], pend


def _wavg(pairs):
    """Trung bình có trọng số của các (trọng số, điểm) có điểm; không có trọng số dương thì trung bình thường (để còn xem)."""
    have = [(w, v) for w, v in pairs if v is not None]
    ws = sum(w for w, _ in have if w > 0)
    if ws:
        return sum(w * v for w, v in have if w > 0) / ws
    return sum(v for _, v in have) / len(have) if have else None


def scored():
    """Những người được chấm KPI tổng hợp: sale trong bảng Xếp team (trừ Kế toán / Khác) có tài khoản Sale / Trưởng nhóm đang mở,
    cộng tài khoản sale chưa xếp team; bỏ người đánh dấu không chấm KPI (Cài đặt KPI chấm điểm)."""
    ex = set(kpi_score.cfg()["exclude"])
    only = set(extras.kpi_sales())
    in_team = {r["s"] for r in db.rows("SELECT TRIM(sale) s FROM teams WHERE COALESCE(sale,'')<>''")}
    people = [p for p in todo._sales(None) if p["sale"] not in ex and (not only or p["sale"] in only)]
    return people + [{"sale": s, "team": NO_TEAM} for s in sorted(only - in_team - ex)]


def _count_text(k, v):
    i = next(x for x in ITEMS if x[0] == k)
    return f"{i[1]} {v:g} {i[3]}"


def report(ym, live=False, final=False):
    """KPI tổng hợp tháng ym của mọi người được chấm (chưa lọc theo người xem). Tháng đã chốt (và live=False): trả bản chụp lúc chốt
    kèm "closed". final=True (lúc chốt): việc to-do đã báo chưa chấm tính luôn theo quy tắc tự động (kpi_score)."""
    if not live:
        c0 = kpi_close.closed(ym)
        snap = kpi_close.snapshot(ym) if c0 else None
        if snap and isinstance(snap.get("total"), dict):
            d = snap["total"]
            d.update(closed=c0, current=False)
            return d
    first, last = _month(ym)
    c, P = cfg(ym), plan(ym)
    v2 = kpi_close.rules(ym) == "v2"
    cap = c["cap"] / 100
    people = scored()
    leads = todo.auto_sales()
    kr = extras.kpi_report(ym)
    kt = {r["sale"]: r for r in kr["rows"]}
    ks = {r["sale"]: r for r in kpi_score.month_report(people, ym, final=final)["rows"]} if people else {}
    cnt, miss, pend = _actuals(ym, first.isoformat(), last.isoformat())
    groups = list(dict.fromkeys(i[2] for i in ITEMS))
    rows = []
    for p in people:
        s, it = p["sale"], {}
        na = set(ks.get(s, {}).get("na") or [])                   # phần to-do không chấm (trưởng nhóm / chưa xếp team, từ RULES_FROM)
        for k, _, grp, _, kind, _, _ in ITEMS:
            w = P["items"][k]["weight"]
            if kind == "pct" and k in na:
                it[k] = {"actual": None, "target": 100, "weight": w, "pct": None, "score": None, "own_target": False, "na": True}
                continue
            if kind == "target":
                a = kt.get(s, {})
                act, tg = a.get(TARGET_FIELD[k]) or 0, a.get(TARGET_FIELD[k] + "_target") or 0
            elif kind == "pct":
                act, tg = ks.get(s, {}).get(k), 100
            else:
                act, tg = cnt.get((s, k), 0), P["sales"].get((s, k), P["items"][k]["target"])
            pct = (act / tg) if act is not None and tg else None
            sc = min(pct, cap) if pct is not None else None
            it[k] = {"actual": act, "target": tg, "weight": w, "pct": None if pct is None else round(pct * 100, 1),
                     "score": None if sc is None else round(sc * 100, 1), "own_target": (s, k) in P["sales"]}
            if kind == "pct" and ks.get(s, {}).get(k + "_manual"):        # kế toán sửa % cả tháng (kpi_score._apply_manual): kèm số CRM tính
                it[k].update(manual=ks[s][k + "_manual"], auto=ks[s].get(k + "_auto"))
            if v2 and kind == "count" and k.startswith("pos_"):
                it[k]["pending"] = pend.get((s, k), 0)            # lần hỗ trợ đang chờ duyệt chi phí: chưa tính
        wall = sum(P["items"][k]["weight"] for k in KEYS if not it[k].get("na"))      # mục không chấm: chia lại trọng số
        wsum = sum(it[k]["weight"] for k in KEYS if it[k]["score"] is not None and it[k]["weight"] > 0)
        own = sum(it[k]["weight"] * it[k]["score"] for k in KEYS if it[k]["score"] is not None and it[k]["weight"] > 0)
        gs = {}
        for g in groups:
            v = _wavg([(it[k]["weight"], it[k]["score"]) for k, _, gg, *_ in ITEMS if gg == g])
            gs[g] = None if v is None else round(v, 1)
        row = {"sale": s, "team": p["team"], "lead": s in leads, "items": it, "groups": gs,
               "own": round(own / wsum, 1) if wsum else None, "coverage": round(wsum / wall * 100) if wall else 0}
        if v2:
            row["na"] = sorted(na)
        rows.append(row)
    by_team = {}
    for r in rows:
        by_team.setdefault(r["team"], []).append(r)
    x = c["lead"] / 100
    for r in rows:
        r["score"] = r["own"]
        if r["lead"]:
            mates = [m["own"] for m in by_team[r["team"]] if m is not r and m["own"] is not None]
            r["team_avg"] = round(sum(mates) / len(mates), 1) if mates else None
            parts = [(1 - x, r["own"]), (x, r["team_avg"])]
            have = [(w, v) for w, v in parts if v is not None and w > 0]
            r["score"] = round(sum(w * v for w, v in have) / sum(w for w, _ in have), 1) if have else None
    teams = []
    for t, L in by_team.items():
        v = [m["own"] for m in L if m["own"] is not None]
        ld = next((m for m in L if m["lead"]), None)
        gavg = {}
        for g in groups:
            vals = [m["groups"][g] for m in L if m["groups"][g] is not None]
            gavg[g] = round(sum(vals) / len(vals), 1) if vals else None
        teams.append({"team": t, "n": len(L), "avg": round(sum(v) / len(v), 1) if v else None, "groups": gavg,
                      "lead": ld["sale"] if ld else None, "lead_score": ld["score"] if ld else None})
    items = [{"k": k, "name": n, "group": g, "unit": u, "kind": kind, "page": pg, "weight": P["items"][k]["weight"],
              "target": P["items"][k]["target"] if kind == "count" else None} for k, n, g, u, kind, _, pg in ITEMS]
    return {"ym": ym, "plan_ym": P["ym"], "items": items, "groups": groups, "cfg": c, "rows": rows, "teams": teams,
            "current": ym == work.now().strftime("%Y-%m"), "time_pct": kr["time_pct"], "days_passed": kr["days_passed"],
            "days_total": kr["days_total"], "unmatched": miss, "rules": kpi_close.rules(ym), "def": kpi_close.defs(ym),
            "rules_from": kpi_close.RULES_FROM, "def_from": kpi_close.DEF_FROM, "lead_from": kpi_close.LEAD_TODO_FROM, "final": bool(final), "closed": None,
            "pending": sum(pend.values()) if v2 else 0, "unassigned_rev": kr.get("unassigned") or []}


def _close_from(ym):
    """Ngày bắt đầu chốt được tháng ym: ngày CLOSE_FROM_DAY của tháng sau (sale còn báo to-do ngày cuối tháng tới hết ngày trước đó)."""
    return (_month(ym)[1] + timedelta(days=1)).replace(day=kpi_close.CLOSE_FROM_DAY)


def close_state(ym, now=None):
    """Trạng thái chốt tháng ym: state running (tháng chưa hết) | open (đã hết, chưa chốt) | closed; can_close; from; why (lý do chưa chốt được)."""
    now = now or work.now()
    fr, mm = _close_from(ym), kpi_close.mm(ym)
    c = kpi_close.closed(ym)
    if c:
        at = c["closed_at"] or ""
        why = f"KPI tháng {mm} đã chốt ngày {at[8:10]}/{at[5:7]}/{at[:4]} ({c['closed_by_name'] or c['closed_by']})"
        return {"state": "closed", "can_close": False, "from": fr.isoformat(), "why": why}
    if ym >= now.strftime("%Y-%m"):
        return {"state": "running", "can_close": False, "from": fr.isoformat(),
                "why": f"Tháng chưa kết thúc — chốt từ ngày {kpi_close.CLOSE_FROM_DAY:02d} tháng sau"}
    if now.date() < fr:
        return {"state": "open", "can_close": False, "from": fr.isoformat(),
                "why": f"Chốt được từ ngày {fr:%d/%m/%Y} (sale còn báo to-do ngày cuối tháng tới hết ngày {fr - timedelta(days=1):%d/%m})"}
    return {"state": "open", "can_close": True, "from": fr.isoformat(), "why": None}


def _remind(now=None):
    """Nhắc chốt KPI tháng trước (trang KPI tổng hợp, cho quản lý): None = tháng trước đã chốt (hoặc trước REMIND_FROM)."""
    p = kpi_close.pending_close(now)
    if not p or p["ym"] < REMIND_FROM:
        return None
    mm, fr = kpi_close.mm(p["ym"]), p["from"]
    if not p["can_close"]:
        p["text"] = f"KPI tháng {mm} chưa chốt — chốt được từ ngày {fr[8:10]}/{fr[5:7]}."
    elif p["overdue"]:
        p["text"] = (f"KPI tháng {mm} quá hạn chốt (nên chốt từ ngày {kpi_close.CLOSE_FROM_DAY:02d} đến hết ngày "
                     f"{kpi_close.REMIND_TO_DAY:02d}) — soát danh sách kiểm tra rồi chốt để số giữ nguyên khi trả thưởng.")
    else:
        p["text"] = f"KPI tháng {mm} chưa chốt — soát danh sách kiểm tra rồi chốt để số giữ nguyên khi trả thưởng."
    return p


@router.get("")
def overview(ym: str = None, user=Depends(current_user)):
    ym = _ym(ym)
    r = report(ym)
    r["rows"] = [x for x in r["rows"] if allowed(user, x["sale"])]
    vis = {x["team"] for x in r["rows"]}
    r["teams"] = [t for t in r["teams"] if t["team"] in vis]
    full, ed, mgr = todo.full(user), extras.kpi_editable(user), is_mgr(user)
    # lock: lý do không đặt được chỉ tiêu tháng này (đã chốt / tháng đã qua / quá hạn trưởng nhóm đặt) — chỉ ghi khi có, và chỉ cho người
    # có quyền đặt chỉ tiêu (như edit_lock của GET /api/kpi; sale xem tháng đã chốt thấy dải "Đã chốt", không cần lý do khoá)
    lock = kpi_close.target_lock(user, ym) if (ed is None or ed) else None
    if r.get("closed"):
        r["edit"] = {"plan": False, "targets": []}
    else:
        r["edit"] = {"plan": full, "targets": [] if lock else (None if ed is None else sorted(ed))}     # None = đặt được cho mọi sale
    if lock:
        r["edit"]["lock"] = lock
    r["close"] = {"can": mgr, **close_state(ym)}
    r["remind"] = _remind() if (mgr or full) else None
    if not full:
        r["unmatched"] = []
        r["unassigned_rev"] = []
    return r


def _materialize(con, ym, by=None, at=None):
    """Tháng ym chưa có kế hoạch riêng: chép kế hoạch đang dùng (tháng gần nhất trước đó / mặc định) sang để sửa riêng tháng này
    (kèm mức trần / phần team đang dùng, để tháng này không đổi theo tháng gốc về sau)."""
    if con.execute("SELECT 1 FROM kpi_plan WHERE ym=? LIMIT 1", (ym,)).fetchone():
        return
    P, c = plan(ym), cfg(ym)
    for k, v in P["items"].items():
        con.execute("INSERT INTO kpi_plan(ym,item,sale,weight,target,set_by,set_at) VALUES(?,?,'',?,?,?,?)", (ym, k, v["weight"], v["target"], by, at))
    for (s, k), t in P["sales"].items():
        con.execute("INSERT INTO kpi_plan(ym,item,sale,weight,target,set_by,set_at) VALUES(?,?,?,0,?,?,?)", (ym, k, s, t, by, at))
    for k in ("cap", "lead"):
        con.execute("INSERT INTO kpi_plan(ym,item,sale,weight,target,set_by,set_at) VALUES(?,?,'',?,0,?,?)", (ym, "_" + k, c[k], by, at))


def _num(v, name):
    try:
        x = float(str(v).replace(",", ".")) if v not in (None, "") else 0.0
    except ValueError:
        raise HTTPException(400, f"{name} phải là số")
    if x < 0:
        raise HTTPException(400, f"{name} không được âm")
    return x


@router.post("/plan")
async def plan_save(request: Request, user=Depends(current_user)):
    """Quản lý / BGĐ đặt trọng số + chỉ tiêu chung từng mục cho tháng ym (tổng trọng số 100%), mức trần và phần team của leader
    (lưu theo tháng: tháng này và các tháng sau chưa đặt riêng), lead_day (mọi tháng). Tháng đã chốt: 409."""
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ đặt trọng số KPI tổng hợp")
    b = await request.json()
    ym = _ym(b.get("ym"))
    kpi_close.ensure_open(ym, "đổi trọng số / chỉ tiêu chung")
    src = b.get("items") or {}
    name = {i[0]: i[1] for i in ITEMS}
    vals = {k: {"weight": _num((src.get(k) or {}).get("weight"), f"Trọng số {name[k]}"),
                "target": _num((src.get(k) or {}).get("target"), f"Chỉ tiêu {name[k]}") if KIND[k] == "count" else 0.0} for k in KEYS}
    tot = sum(v["weight"] for v in vals.values())
    if abs(tot - 100) > 0.01:
        raise HTTPException(400, f"Tổng trọng số phải bằng 100% (hiện {tot:g}%)")
    before = plan(ym)["items"]
    c = cfg(ym)
    for k, lo, hi, label in (("cap", 100, 200, "Mức trần"), ("lead", 0, 100, "Phần team của trưởng nhóm")):
        if b.get(k) not in (None, ""):
            v = _num(b[k], label)
            if not lo <= v <= hi:
                raise HTTPException(400, f"{label} phải từ {lo} đến {hi}%")
            c[k] = v
    lead_day = None
    if b.get("lead_day") not in (None, ""):
        v = _num(b["lead_day"], "Hạn trưởng nhóm đặt chỉ tiêu")
        if v > 28 or v != int(v):
            raise HTTPException(400, "Hạn trưởng nhóm đặt chỉ tiêu phải là ngày từ 0 đến 28 (0 = không giới hạn)")
        lead_day = int(v)
    by, at = user["username"], work._iso(work.now())
    with db.cursor() as con:
        _materialize(con, ym, by, at)
        for k, v in vals.items():
            con.execute("""INSERT INTO kpi_plan(ym,item,sale,weight,target,set_by,set_at) VALUES(?,?,'',?,?,?,?)
                           ON CONFLICT(ym,item,sale) DO UPDATE SET weight=excluded.weight, target=excluded.target,
                           set_by=excluded.set_by, set_at=excluded.set_at""", (ym, k, v["weight"], v["target"], by, at))
        for k in ("cap", "lead"):                    # mức trần / phần team: theo tháng (tháng này và các tháng sau chưa đặt riêng)
            con.execute("""INSERT INTO kpi_plan(ym,item,sale,weight,target,set_by,set_at) VALUES(?,?,'',?,0,?,?)
                           ON CONFLICT(ym,item,sale) DO UPDATE SET weight=excluded.weight, set_by=excluded.set_by, set_at=excluded.set_at""",
                        (ym, "_" + k, c[k], by, at))
    if lead_day is not None and lead_day != cfg()["lead_day"]:
        m = _meta_cfg()                              # chỉ đổi lead_day; trần / phần team cũ trong meta giữ cho các tháng chưa lưu theo tháng
        m["lead_day"] = lead_day
        db.set_meta("kpi_total_cfg", json.dumps(m))
    if any(KIND[k] == "count" and vals[k]["target"] != before[k]["target"] for k in KEYS):     # đổi chỉ tiêu chung → báo mọi sale được chấm
        txt = " · ".join(_count_text(k, vals[k]["target"]) for k in KEYS if KIND[k] == "count" and vals[k]["target"] > 0) or "bỏ chỉ tiêu chung"
        extras.kpi_notify(user, [(p["sale"], ym, txt) for p in scored()], " (chỉ tiêu chung cả team)")
    return {"ok": True, "cfg": cfg(ym)}


@router.post("/owner_fix")
async def owner_fix(request: Request, user=Depends(current_user)):
    """Quản lý gán tên người phụ trách Hỗ trợ khách chưa khớp (VD viết tắt) cho đúng sale: sửa luôn trong các lần hỗ trợ đó
    (tên đích phải là tài khoản Sale / Trưởng nhóm đang mở). Lần hỗ trợ thuộc tháng đã chốt KPI giữ nguyên (trả số locked)."""
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ sửa tên người phụ trách")
    b = await request.json()
    owner, sale = str(b.get("owner") or "").strip(), str(b.get("sale") or "").strip()
    names = set(extras.kpi_sales()) or set(_known_sales().values())
    if not owner or sale not in names:
        raise HTTPException(400, "Chọn đúng tên sale (tài khoản Sale / Trưởng nhóm sale đang mở)")
    key = _fold(owner)
    shut = {r["ym"] for r in db.rows("SELECT ym FROM kpi_close")}
    hit = [r for r in db.rows("SELECT id, owner, day FROM pos_support") if _fold(r["owner"]) == key]
    ids = [r["id"] for r in hit if str(r["day"] or "")[:7] not in shut]
    with db.cursor() as con:
        con.executemany("UPDATE pos_support SET owner=? WHERE id=?", [(sale, i) for i in ids])
    return {"ok": True, "n": len(ids), "locked": len(hit) - len(ids)}


def owner_ok(owner):
    """Tên người phụ trách khớp một sale (để tính KPI Hỗ trợ khách) → trả đúng tên sale, không khớp → None."""
    return _known_sales().get(_fold(owner))


@router.post("/targets")
async def targets_save(request: Request, user=Depends(current_user)):
    """Chỉ tiêu riêng từng sale cho các mục đếm (Hỗ trợ khách, banner) tháng ym: kế toán / BGĐ mọi sale; trưởng nhóm sale thành viên
    trong team (không gồm chính mình và trưởng nhóm khác — chỉ tiêu trưởng nhóm do kế toán / BGĐ đặt), chỉ tháng này tới hết ngày
    lead_day và các tháng sau. Tháng đã chốt: 409. Để trống = dùng chỉ tiêu chung."""
    ed = extras.kpi_editable(user)
    if ed is not None and not ed:
        raise HTTPException(403, "Chỉ kế toán / BGĐ hoặc trưởng nhóm sale (cho thành viên trong team) đặt chỉ tiêu")
    b = await request.json()
    ym = _ym(b.get("ym"))
    kpi_close.check_target_edit(user, ym)
    rows = b.get("rows") or []
    name = {i[0]: i[1] for i in ITEMS}
    me, leads = (user.get("sale_name") or "").strip(), (todo.auto_sales() if ed is not None else set())
    todo_rows, prev = [], plan(ym)
    for r in rows[:2000]:
        s, k = str(r.get("sale") or "").strip(), str(r.get("item") or "")
        if KIND.get(k) != "count" or not s:
            raise HTTPException(400, "Chỉ đặt chỉ tiêu riêng cho mục đếm (Hỗ trợ khách, banner)")
        if ed is not None and (s == me or s in leads):
            raise HTTPException(403, "Chỉ tiêu của trưởng nhóm do kế toán / BGĐ đặt")
        if ed is not None and s not in ed:
            raise HTTPException(403, f"Không đặt được chỉ tiêu cho {s}")
        v = r.get("target")
        todo_rows.append((s, k, None if v in (None, "") else _num(v, f"Chỉ tiêu {name[k]} của {s}")))
    by, at = user["username"], work._iso(work.now())
    with db.cursor() as con:
        _materialize(con, ym, by, at)
        for s, k, v in todo_rows:
            if v is None:
                con.execute("DELETE FROM kpi_plan WHERE ym=? AND item=? AND sale=?", (ym, k, s))
            else:
                con.execute("""INSERT INTO kpi_plan(ym,item,sale,weight,target,set_by,set_at) VALUES(?,?,?,0,?,?,?)
                               ON CONFLICT(ym,item,sale) DO UPDATE SET target=excluded.target, set_by=excluded.set_by,
                               set_at=excluded.set_at""", (ym, k, s, v, by, at))
    by_sale = {}
    for s, k, v in todo_rows:                       # báo sale có chỉ tiêu riêng vừa đổi
        if v != prev["sales"].get((s, k)):
            by_sale.setdefault(s, []).append(_count_text(k, v) if v is not None
                                             else f"{next(x[1] for x in ITEMS if x[0] == k)}: theo chỉ tiêu chung ({prev['items'][k]['target']:g})")
    extras.kpi_notify(user, [(s, ym, " · ".join(L)) for s, L in by_sale.items()], " (chỉ tiêu riêng)")
    return {"ok": True, "n": len(todo_rows)}


# ---------------------------------------------------------------------------
# Chốt KPI tháng: danh sách kiểm tra, chốt (lưu bản chụp), mở lại (phải ghi lý do), nhật ký
# ---------------------------------------------------------------------------
def _money(v):
    v = float(v or 0)
    return (f"{v / 1e6:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".") + "tr") if abs(v) >= 1e5 else f"{round(v):,}đ".replace(",", ".")


def _zl_cfg():
    """Cách tính Trả lời KH theo Zalo lúc chốt (ngưỡng phút, giờ làm, nghỉ trưa, tháng bắt đầu, thẻ Zalo: nội bộ không tính, nhóm khách theo dõi
    trả lời — None = thẻ có chữ KHÁCH, nhóm cộng đồng — None = thẻ có chữ CỘNG ĐỒNG; owner_by_name = nhận nhóm khách của ai theo tên nhóm;
    group_pick = số nhóm quản lý sửa tay (thêm / bỏ tính trả lời) của từng nick ở Nick Zalo › Chọn nhóm) — ghi vào bản chốt để đối chiếu."""
    from . import zalo
    c = zalo.cfg()
    return {**{k: c[k] for k in ("threshold", "lunch", "hours_src", "hours", "workdays", "skip_types", "kpi_from", "todo_from", "offline_max",
                                 "skip_labels", "cust_labels", "comm_labels", "owner_by_name")},
            "group_pick": {a: len(v) for a, v in sorted(zalo._picks().items())}}


def build_snapshot(ym):
    """Bản chụp KPI cả tháng ym lúc chốt (tính xong trước khi mở giao dịch ghi): total = KPI tổng hợp, rev = Doanh số & chỉ tiêu,
    score = KPI chấm điểm (mọi sale, chưa lọc theo người xem; to-do đã báo chưa chấm tính theo quy tắc tự động), inputs = cài đặt
    đã dùng (đối chiếu khi có khiếu nại thưởng)."""
    total = report(ym, live=True, final=True)
    total["current"] = False
    total.pop("closed", None)
    P = plan(ym)
    inputs = {"leaders": sorted(todo.auto_sales()), "kpi_sales": extras.kpi_sales(),
              "teams": db.rows("SELECT sale, team, position FROM teams ORDER BY position, team, sale"),
              "report_basis": db.get_meta("report_basis"), "seller_rules": db.get_meta("seller_rules"),
              "split_sales": db.get_meta("split_sales"), "sale_map": db.get_meta("sale_map"),
              "todo_items": [{"k": i.get("k"), "name": i.get("name"), "group": i.get("group") or "list", "kpi": i.get("kpi")} for i in todo.items()],
              "kpi_score_cfg": kpi_score.cfg(), "kpi_total_cfg": cfg(ym),
              "plan": {"ym": P["ym"], "items": P["items"], "sales": [{"sale": s, "item": k, "target": t} for (s, k), t in P["sales"].items()]},
              "last_sync": db.get_meta("last_sync"), "rules_from": kpi_close.RULES_FROM, "def_from": kpi_close.DEF_FROM,
              "zl_cfg": _zl_cfg()}
    # rev = tab Doanh số & chỉ tiêu (extras.kpi_view: kpi_report + team từng dòng + thứ tự team, chưa lọc theo người xem) — GET /api/kpi đọc
    return {"v": 1, "ym": ym, "at": work._iso(work.now()), "total": total, "rev": extras.kpi_view(ym), "score": kpi_score.close_view(ym),
            "inputs": inputs}


def close_check(ym):
    """Danh sách kiểm tra trước khi chốt tháng ym: items = [{k, level: ok | warn | bad, text, n, detail}]."""
    now = work.now()
    st = close_state(ym, now)
    v2 = kpi_close.rules(ym) == "v2"
    first, last = _month(ym)
    mm = kpi_close.mm(ym)
    d = report(ym, live=True, final=True)
    out = []

    def add(k, level, text, n=0, detail=None):
        out.append({"k": k, "level": level, "text": text, "n": n, "detail": detail or []})

    if not st["can_close"]:
        add("early", "bad", st["why"])
    # to-do đã báo chưa chấm
    people = [p for p in scored() if p["team"] != NO_TEAM]
    tw = kpi_score.todo_waiting([p["sale"] for p in people], ym)
    n_sent, n_wait = sum(x["sent"] for x in tw.values()), sum(x["wait"] for x in tw.values())
    n_old = sum(x.get("old") or 0 for x in tw.values())
    tf = kpi_score.todo_from(ym)
    tf_d = f"{tf[8:10]}/{tf[5:7]}" if tf else ""
    mixed = not v2 and bool(tf)                                    # tháng 12/2026: trước TODO_CRM_FROM cách cũ, từ đó tự tính
    det = [f"{s}: {x['sent']} việc" + (f" ({x['old']} việc trước {tf_d} tính 0%)" if mixed and x.get("old") else "")
           + (f" ({x['wait']} còn trong hạn chờ soát)" if x["wait"] else "") for s, x in sorted(tw.items())]
    sc = kpi_score.cfg()
    rule = "đủ KPI của việc = ĐẠT, thiếu = CHƯA ĐẠT" if sc["auto_rule"] == "kpi" else "mọi việc đã báo đều ĐẠT"
    if v2 or (mixed and not n_old):
        if not n_sent:
            add("todo_wait", "ok", "To-do chờ soát: 0 việc")
        elif n_wait:
            add("todo_wait", "warn", f"To-do đã báo chưa chấm: {n_sent} việc ({n_wait} việc còn trong {sc['auto_hours']} giờ chờ soát) — "
                                     f"khi chốt tính theo quy tắc tự động ({rule}); muốn khác thì chấm trước khi chốt", n_sent, det)
        else:
            add("todo_wait", "ok", f"To-do chờ soát: 0 việc — {n_sent} việc đã báo chưa chấm đã quá {sc['auto_hours']} giờ, tự tính theo "
                                   f"quy tắc ({rule})", n_sent, det)
    elif mixed:
        n_new = n_sent - n_old
        tail = ""
        if n_new:
            tail = (f"; {n_new} việc từ {tf_d}" + (f" ({n_wait} việc còn trong {sc['auto_hours']} giờ chờ soát)" if n_wait else "")
                    + f" khi chốt tự tính theo quy tắc ({rule})")
        add("todo_wait", "bad", f"To-do đã báo chưa chấm: {n_sent} việc — {n_old} việc trước {tf_d} tính theo cách cũ: việc chưa chấm "
                                f"tính 0%, chấm trước khi chốt{tail}", n_sent, det)
    else:
        add("todo_wait", "bad" if n_sent else "ok",
            f"To-do chờ soát: {n_sent} việc — tháng {mm} tính theo cách cũ: việc chưa chấm tính 0%, chấm trước khi chốt" if n_sent
            else "To-do chờ soát: 0 việc", n_sent, det)
    # To-do leader còn chờ duyệt (KPI trưởng nhóm từ LEAD_TODO_FROM)
    if ym >= kpi_close.LEAD_TODO_FROM:
        from . import todo_lead
        lw = todo_lead.waiting(ym)
        n = sum(lw.values())
        add("lead_wait", "warn" if n else "ok", f"To-do leader chờ duyệt: {n} việc" +
            (" — khi chốt tính luôn: nộp đúng hạn = ĐẠT, nộp trễ = CHƯA ĐẠT; muốn khác thì duyệt trước khi chốt" if n else ""), n,
            [f"{s}: {k} việc" for s, k in sorted(lw.items())])
    # Hỗ trợ khách chờ duyệt chi phí
    if v2:
        kn = {i[0][4:]: i[1] for i in ITEMS if i[0].startswith("pos_")}
        pr = db.rows(f"""SELECT p.owner, p.kind, p.day, q.status FROM pos_support p JOIN rq_requests q ON q.id=p.rq_id
                         WHERE p.day BETWEEN ? AND ? AND q.status IN ({','.join('?' * len(RQ_WAIT))}) ORDER BY p.day, p.id""",
                     (first.isoformat(), last.isoformat(), *RQ_WAIT))
        det = [f"{(x['owner'] or '').strip() or '(chưa ghi)'} · {kn.get(x['kind'], x['kind'])} {str(x['day'])[8:10]}/{str(x['day'])[5:7]}"
               + (" (bị trả lại)" if x["status"] == "returned" else " (nháp)" if x["status"] == "draft" else "") for x in pr]
        add("pos_pending", "warn" if pr else "ok", f"Hỗ trợ khách chờ duyệt chi phí: {len(pr)} lần" +
            (" — nếu chốt bây giờ thì các lần này không tính" if pr else ""), len(pr), det)
    # người phụ trách Hỗ trợ khách chưa khớp tên sale
    um = d.get("unmatched") or []
    add("unmatched", "warn" if um else "ok", f"Người phụ trách Hỗ trợ khách chưa khớp tên sale: {len(um)}" +
        (" — chưa tính KPI, sửa ở bảng KPI tổng hợp" if um else ""), sum(x["n"] for x in um), [f"{x['owner']}: {x['n']} lần" for x in um])
    # mục có trọng số mà chưa có chỉ tiêu / chưa có số
    nm = {i[0]: (i[1], i[4]) for i in ITEMS}
    det = []
    for r in d["rows"]:
        miss = [nm[k][0] + (" (chưa có số)" if nm[k][1] == "pct" else " (chưa đặt chỉ tiêu)")
                for k, it in r["items"].items() if it["weight"] > 0 and it["score"] is None and not it.get("na")]
        if miss:
            det.append(f"{r['sale']}: " + ", ".join(miss))
    add("no_target", "warn" if det else "ok", f"Sale thiếu chỉ tiêu / chưa có số: {len(det)}" +
        (" — mục đó không tính, điểm tính trên phần trọng số còn lại" if det else ""), len(det), det)
    # tài khoản sale chưa xếp team
    nt = [r["sale"] for r in d["rows"] if r["team"] == NO_TEAM]
    add("no_team", "warn" if nt else "ok", f"Tài khoản sale chưa xếp team: {len(nt)}" +
        (" — không có dòng to-do để báo nên to-do không chấm; xếp team ở Cài đặt › Xếp team" if nt else ""), len(nt), nt)
    # doanh số chưa về sale nào (định nghĩa mới: extras.kpi_report trả unassigned)
    ua = [x for x in d.get("unassigned_rev") or [] if (x.get("revenue") or 0)]
    tot = sum(x.get("revenue") or 0 for x in ua)
    add("unassigned", "warn" if ua else "ok", f"Doanh số chưa về sale nào: {_money(tot)}" if ua else "Doanh số chưa về sale nào: 0",
        len(ua), [f"{x.get('sale')}: {_money(x.get('revenue'))}" for x in ua])
    # kế toán sửa tay % Công nợ đạt cả tháng (kpi_score._apply_manual): chỉ ghi khi có — bản chốt dùng số sửa, giữ kèm số CRM tính
    man = [(r["sale"], r["items"]["debt"]) for r in d["rows"] if (r["items"].get("debt") or {}).get("manual")]
    if man:
        pc = lambda v: f"{v:g}".replace(".", ",") + "%"      # noqa: E731
        add("manual_debt", "ok", f"% Công nợ đạt kế toán sửa tay: {len(man)} sale — khi chốt dùng số sửa, số CRM tính vẫn lưu trong bản chốt",
            len(man), [f"{s}: {pc(it['actual'])} ({'CRM chưa có số' if it.get('auto') is None else 'CRM tính ' + pc(it['auto'])})"
                       f" — {it['manual'].get('note') or ''}" for s, it in man])
    # đồng bộ KiotViet lần cuối
    ls = db.get_meta("last_sync") or ""
    lt = f"{ls[8:10]}/{ls[5:7]} {ls[11:16]}" if len(ls) >= 16 else ls
    if not ls:
        add("sync", "warn", "Chưa đồng bộ KiotViet lần nào")
    elif ls[:10] <= last.isoformat():
        add("sync", "warn", f"Đồng bộ KiotViet lần cuối {lt} — trước khi hết tháng {mm}, số hoá đơn cuối tháng có thể còn thiếu")
    else:
        add("sync", "ok", f"Đồng bộ KiotViet lần cuối {lt}")
    # công nợ đã chốt tới ngày làm việc cuối tháng chưa
    hol = kpi_score.holidays([x.isoformat() for x in kpi_score.workdays(first.year, first.month)])
    wd = [x for x in kpi_score.workdays(first.year, first.month, upto=min(last, now.date())) if x.isoformat() not in hol]
    dl = (db.one("SELECT MAX(d) d FROM kpi_debt_daily WHERE d BETWEEN ? AND ?", (first.isoformat(), last.isoformat())) or {}).get("d")
    want = wd[-1].isoformat() if wd else None
    if not dl:
        add("debt_last", "warn", f"Tháng {mm} chưa có số chốt công nợ ngày nào")
    elif want and dl < want:
        add("debt_last", "warn", f"Công nợ chốt tới ngày {dl[8:10]}/{dl[5:7]} — ngày làm việc cuối {want[8:10]}/{want[5:7]} chưa có số chốt")
    else:
        add("debt_last", "ok", f"Công nợ đã chốt tới ngày {dl[8:10]}/{dl[5:7]}")
    return {"ym": ym, "state": st["state"], "can_close": st["can_close"], "why": st["why"], "from": st["from"],
            "rules": d.get("rules"), "def": d.get("def"), "items": out}


def _need_mgr(user, what="chốt"):
    if not is_mgr(user):
        raise HTTPException(403, f"Chỉ kế toán / BGĐ / quản trị {what} KPI tháng")


@router.get("/close/check")
def close_check_get(ym: str = None, user=Depends(current_user)):
    _need_mgr(user)
    return close_check(_ym(ym))


@router.post("/close")
async def close_month(request: Request, user=Depends(current_user)):
    """Chốt KPI tháng ym (kế toán / BGĐ / quản trị, từ ngày 03 tháng sau): lưu bản chụp, từ đó ba tab KPI đọc bản chụp, không tính lại."""
    _need_mgr(user)
    b = await request.json()
    ym = _ym(b.get("ym"))
    st = close_state(ym)
    if st["state"] == "closed":
        kpi_close.ensure_open(ym, "chốt lại")
    if not st["can_close"]:
        raise HTTPException(400, st["why"])
    mark = kpi_score.manual_mark(ym)                 # số sửa tay % Công nợ đạt lúc bắt đầu tính bản chụp
    data = json.dumps(build_snapshot(ym), ensure_ascii=False, default=str)      # tính xong mới mở giao dịch ghi
    note = str(b.get("note") or "").strip()[:500]
    name, at = user.get("display_name") or user["username"], work._iso(work.now())
    mm = kpi_close.mm(ym)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        # có người sửa / bỏ sửa % Công nợ đạt trong lúc tính bản chụp (máy chủ chạy nhiều tiến trình / luồng): bản chụp thiếu số đó → không
        # chốt (thoát khối = huỷ giao dịch). Lưu số sửa sau khi chốt xong thì kpi_score.manual_save tự trả 409 — hai chiều đều chặn.
        if kpi_score.manual_mark(ym, con) != mark:
            raise HTTPException(409, f"Vừa có người sửa % Công nợ đạt tháng {mm} trong lúc đang chốt — tháng chưa chốt. "
                                     f"Bấm Chốt KPI tháng {mm} lại để chốt với số mới")
        n = con.execute("INSERT OR IGNORE INTO kpi_close(ym,data,closed_by,closed_by_name,closed_at,note) VALUES(?,?,?,?,?,?)",
                        (ym, data, user["username"], name, at, note)).rowcount
        if n:
            con.execute("INSERT INTO kpi_close_log(ym,action,by_user,by_name,at,note) VALUES(?,'close',?,?,?,?)", (ym, user["username"], name, at, note))
    if not n:
        kpi_close.ensure_open(ym, "chốt lại")       # người khác vừa chốt cùng lúc → 409
    request.state.live = {"text": f"{name} chốt KPI tháng {mm}"}
    return {"ok": True, "closed": kpi_close.closed(ym)}


@router.post("/reopen")
async def reopen_month(request: Request, user=Depends(current_user)):
    """Mở lại tháng đã chốt (kế toán / BGĐ / quản trị, bắt buộc ghi lý do): bản chụp cũ chuyển vào nhật ký, số tính lại theo dữ liệu hiện tại."""
    _need_mgr(user, "mở lại")
    b = await request.json()
    ym = _ym(b.get("ym"))
    note = str(b.get("note") or "").strip()[:500]
    if not note:
        raise HTTPException(400, "Ghi lý do mở lại tháng")
    row = db.one("SELECT * FROM kpi_close WHERE ym=?", (ym,))
    if not row:
        raise HTTPException(404, f"KPI tháng {kpi_close.mm(ym)} chưa chốt")
    name, at = user.get("display_name") or user["username"], work._iso(work.now())
    with db.cursor() as con:
        n = con.execute("DELETE FROM kpi_close WHERE ym=?", (ym,)).rowcount
        if n:
            con.execute("INSERT INTO kpi_close_log(ym,action,by_user,by_name,at,note,data) VALUES(?,'reopen',?,?,?,?,?)",
                        (ym, user["username"], name, at, note, row["data"]))
    if not n:
        raise HTTPException(404, f"KPI tháng {kpi_close.mm(ym)} chưa chốt")
    request.state.live = {"text": f"{name} mở lại KPI tháng {kpi_close.mm(ym)}"}
    return {"ok": True}


@router.get("/close/log")
def close_log(ym: str = None, user=Depends(current_user)):
    """Nhật ký chốt / mở lại KPI của tháng ym (không gồm bản chụp)."""
    _need_mgr(user, "xem nhật ký chốt")
    return [dict(r) for r in db.rows("SELECT id, ym, action, by_user, by_name, at, note FROM kpi_close_log WHERE ym=? ORDER BY id", (_ym(ym),))]
