"""KPI tổng hợp của sale: một điểm mỗi tháng gộp mọi đầu việc đang nằm rải rác ở các trang.

* Mục (ITEMS): chỉ tiêu Doanh số / KH mới / KH có mua (tab "Doanh số & chỉ tiêu", bảng kpi_targets) · KPI chấm điểm (Công nợ,
  Trả lời KH, Làm việc nhóm, List công việc — kpi_score.py) · Hỗ trợ khách (số lần đi điểm bán / tặng quà trải nghiệm / mời khách
  lên VP ký HĐ trong tháng, theo người phụ trách — pos.py) · Chiến dịch banner (số khách đã đăng banner, có link bài, trong tháng —
  banner.py). Thêm đầu việc mới: thêm một dòng vào ITEMS và một nhánh đếm trong _actuals — trang và cài đặt tự có.
* % đạt mỗi mục = thực tế / chỉ tiêu (mục KPI chấm điểm đã là %), tính vào điểm tối đa bằng mức trần (mặc định 100%).
* Điểm cá nhân = Σ trọng số × % đạt / Σ trọng số của các mục có chỉ tiêu (mục chưa đặt chỉ tiêu / chưa có số không tính, ghi độ phủ).
* Trưởng nhóm sale: (100 − x)% điểm cá nhân + x% trung bình điểm cá nhân các thành viên khác trong team (mặc định x = 50).
* Team: trung bình điểm cá nhân các thành viên.
* Kế hoạch theo tháng (bảng kpi_plan): trọng số + chỉ tiêu chung từng mục (sale = ''), chỉ tiêu riêng từng sale ghi đè; tháng chưa
  đặt dùng kế hoạch của tháng gần nhất trước đó (chưa tháng nào đặt thì dùng trọng số mặc định, mục đếm chưa có chỉ tiêu).
"""
import json
import re
import unicodedata
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db, extras, kpi_score, todo
from .main_auth import allowed, current_user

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
NO_TEAM = "(Chưa xếp team)"


def cfg():
    """Mức trần % đạt mỗi mục (100 – 200) và phần trung bình team trong KPI trưởng nhóm (0 – 100%)."""
    try:
        v = json.loads(db.get_meta("kpi_total_cfg") or "{}")
    except ValueError:
        v = {}
    out = {}
    for k, d in DEF_CFG.items():
        try:
            out[k] = float(v.get(k, d))
        except (TypeError, ValueError, AttributeError):
            out[k] = d
    out["cap"] = min(200.0, max(100.0, out["cap"]))
    out["lead"] = min(100.0, max(0.0, out["lead"]))
    return out


def _ym(ym):
    ym = (ym or date.today().strftime("%Y-%m"))[:7]
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", ym):
        raise HTTPException(400, "Tháng không hợp lệ (YYYY-MM)")
    return ym


def plan(ym):
    """Kế hoạch dùng cho tháng ym: tháng gần nhất ≤ ym đã đặt (base), trọng số + chỉ tiêu chung từng mục, chỉ tiêu riêng từng sale."""
    r = db.one("SELECT MAX(ym) ym FROM kpi_plan WHERE ym<=?", (ym,))
    base = r["ym"] if r and r["ym"] else None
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


def _actuals(ym, first, last):
    """Số đếm theo tháng: {(sale, mục): số} cho Hỗ trợ khách (theo người phụ trách) và banner (theo sale của khách);
    kèm người phụ trách Hỗ trợ khách không khớp tên sale nào (không tính KPI được)."""
    known, out, miss = _known_sales(), {}, {}
    for r in db.rows("SELECT owner, kind, COUNT(*) n FROM pos_support WHERE day BETWEEN ? AND ? GROUP BY owner, kind", (first, last)):
        k = "pos_" + (r["kind"] or "")
        if k not in KIND:
            continue
        s = known.get(_fold(r["owner"]))
        if s is None:
            o = (r["owner"] or "").strip() or "(chưa ghi)"
            miss[o] = miss.get(o, 0) + r["n"]
            continue
        out[(s, k)] = out.get((s, k), 0) + r["n"]
    for r in db.rows("""SELECT TRIM(sale) s, COUNT(*) n FROM banner_rows WHERE COALESCE(post_url,'')<>''
                        AND substr(COALESCE(posted_at, updated, created),1,7)=? GROUP BY 1""", (ym,)):
        s = known.get(_fold(r["s"]), r["s"])
        out[(s, "banner")] = out.get((s, "banner"), 0) + r["n"]
    return out, [{"owner": k, "n": v} for k, v in sorted(miss.items(), key=lambda x: -x[1])]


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


def report(ym):
    first = date.fromisoformat(ym + "-01")
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    c, P = cfg(), plan(ym)
    cap = c["cap"] / 100
    people = scored()
    leads = todo.auto_sales()
    kr = extras.kpi_report(ym)
    kt = {r["sale"]: r for r in kr["rows"]}
    ks = {r["sale"]: r for r in kpi_score.month_report(people, ym)["rows"]} if people else {}
    cnt, miss = _actuals(ym, first.isoformat(), last.isoformat())
    groups = list(dict.fromkeys(i[2] for i in ITEMS))
    rows = []
    for p in people:
        s, it = p["sale"], {}
        for k, _, grp, _, kind, _, _ in ITEMS:
            w = P["items"][k]["weight"]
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
        wall = sum(P["items"][k]["weight"] for k in KEYS)
        wsum = sum(it[k]["weight"] for k in KEYS if it[k]["score"] is not None and it[k]["weight"] > 0)
        own = sum(it[k]["weight"] * it[k]["score"] for k in KEYS if it[k]["score"] is not None and it[k]["weight"] > 0)
        gs = {}
        for g in groups:
            v = _wavg([(it[k]["weight"], it[k]["score"]) for k, _, gg, *_ in ITEMS if gg == g])
            gs[g] = None if v is None else round(v, 1)
        rows.append({"sale": s, "team": p["team"], "lead": s in leads, "items": it, "groups": gs,
                     "own": round(own / wsum, 1) if wsum else None, "coverage": round(wsum / wall * 100) if wall else 0})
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
            "current": ym == date.today().strftime("%Y-%m"), "time_pct": kr["time_pct"], "days_passed": kr["days_passed"],
            "days_total": kr["days_total"], "unmatched": miss}


@router.get("")
def overview(ym: str = None, user=Depends(current_user)):
    r = report(_ym(ym))
    r["rows"] = [x for x in r["rows"] if allowed(user, x["sale"])]
    vis = {x["team"] for x in r["rows"]}
    r["teams"] = [t for t in r["teams"] if t["team"] in vis]
    full, ed = todo.full(user), extras.kpi_editable(user)
    r["edit"] = {"plan": full, "targets": None if ed is None else sorted(ed)}       # None = đặt được cho mọi sale
    if not full:
        r["unmatched"] = []
    return r


def _materialize(con, ym):
    """Tháng ym chưa có kế hoạch riêng: chép kế hoạch đang dùng (tháng gần nhất trước đó / mặc định) sang để sửa riêng tháng này."""
    if con.execute("SELECT 1 FROM kpi_plan WHERE ym=? LIMIT 1", (ym,)).fetchone():
        return
    P = plan(ym)
    for k, v in P["items"].items():
        con.execute("INSERT INTO kpi_plan(ym,item,sale,weight,target) VALUES(?,?,'',?,?)", (ym, k, v["weight"], v["target"]))
    for (s, k), t in P["sales"].items():
        con.execute("INSERT INTO kpi_plan(ym,item,sale,weight,target) VALUES(?,?,?,0,?)", (ym, k, s, t))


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
    """Quản lý / BGĐ đặt trọng số + chỉ tiêu chung từng mục cho tháng ym (tổng trọng số 100%), mức trần và phần team của leader."""
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ đặt trọng số KPI tổng hợp")
    b = await request.json()
    ym = _ym(b.get("ym"))
    src = b.get("items") or {}
    name = {i[0]: i[1] for i in ITEMS}
    vals = {k: {"weight": _num((src.get(k) or {}).get("weight"), f"Trọng số {name[k]}"),
                "target": _num((src.get(k) or {}).get("target"), f"Chỉ tiêu {name[k]}") if KIND[k] == "count" else 0.0} for k in KEYS}
    tot = sum(v["weight"] for v in vals.values())
    if abs(tot - 100) > 0.01:
        raise HTTPException(400, f"Tổng trọng số phải bằng 100% (hiện {tot:g}%)")
    before = plan(ym)["items"]
    c = cfg()
    for k, lo, hi, label in (("cap", 100, 200, "Mức trần"), ("lead", 0, 100, "Phần team của trưởng nhóm")):
        if b.get(k) not in (None, ""):
            v = _num(b[k], label)
            if not lo <= v <= hi:
                raise HTTPException(400, f"{label} phải từ {lo} đến {hi}%")
            c[k] = v
    with db.cursor() as con:
        _materialize(con, ym)
        for k, v in vals.items():
            con.execute("""INSERT INTO kpi_plan(ym,item,sale,weight,target) VALUES(?,?,'',?,?)
                           ON CONFLICT(ym,item,sale) DO UPDATE SET weight=excluded.weight, target=excluded.target""",
                        (ym, k, v["weight"], v["target"]))
    db.set_meta("kpi_total_cfg", json.dumps(c))
    if any(KIND[k] == "count" and vals[k]["target"] != before[k]["target"] for k in KEYS):     # đổi chỉ tiêu chung → báo mọi sale được chấm
        txt = " · ".join(_count_text(k, vals[k]["target"]) for k in KEYS if KIND[k] == "count" and vals[k]["target"] > 0) or "bỏ chỉ tiêu chung"
        extras.kpi_notify(user, [(p["sale"], ym, txt) for p in scored()], " (chỉ tiêu chung cả team)")
    return {"ok": True, "cfg": cfg()}


@router.post("/owner_fix")
async def owner_fix(request: Request, user=Depends(current_user)):
    """Quản lý gán tên người phụ trách Hỗ trợ khách chưa khớp (VD viết tắt) cho đúng sale: sửa luôn trong các lần hỗ trợ đó."""
    if not todo.full(user):
        raise HTTPException(403, "Chỉ quản lý / BGĐ sửa tên người phụ trách")
    b = await request.json()
    owner, sale = str(b.get("owner") or "").strip(), str(b.get("sale") or "").strip()
    if not owner or sale not in _known_sales().values():
        raise HTTPException(400, "Chọn đúng tên sale")
    key = _fold(owner)
    ids = [r["id"] for r in db.rows("SELECT id, owner FROM pos_support") if _fold(r["owner"]) == key]
    with db.cursor() as con:
        con.executemany("UPDATE pos_support SET owner=? WHERE id=?", [(sale, i) for i in ids])
    return {"ok": True, "n": len(ids)}


def owner_ok(owner):
    """Tên người phụ trách khớp một sale (để tính KPI Hỗ trợ khách) → trả đúng tên sale, không khớp → None."""
    return _known_sales().get(_fold(owner))


@router.post("/targets")
async def targets_save(request: Request, user=Depends(current_user)):
    """Chỉ tiêu riêng từng sale cho các mục đếm (Hỗ trợ khách, banner) tháng ym: quản lý mọi sale, trưởng nhóm mình và team mình.
    Để trống = dùng chỉ tiêu chung."""
    ed = extras.kpi_editable(user)
    if ed is not None and not ed:
        raise HTTPException(403, "Chỉ quản lý hoặc trưởng nhóm sale (cho mình và thành viên trong team) đặt chỉ tiêu")
    b = await request.json()
    ym = _ym(b.get("ym"))
    rows = b.get("rows") or []
    name = {i[0]: i[1] for i in ITEMS}
    todo_rows, prev = [], plan(ym)
    for r in rows[:2000]:
        s, k = str(r.get("sale") or "").strip(), str(r.get("item") or "")
        if KIND.get(k) != "count" or not s:
            raise HTTPException(400, "Chỉ đặt chỉ tiêu riêng cho mục đếm (Hỗ trợ khách, banner)")
        if ed is not None and s not in ed:
            raise HTTPException(403, f"Không đặt được chỉ tiêu cho {s}")
        v = r.get("target")
        todo_rows.append((s, k, None if v in (None, "") else _num(v, f"Chỉ tiêu {name[k]} của {s}")))
    with db.cursor() as con:
        _materialize(con, ym)
        for s, k, v in todo_rows:
            if v is None:
                con.execute("DELETE FROM kpi_plan WHERE ym=? AND item=? AND sale=?", (ym, k, s))
            else:
                con.execute("""INSERT INTO kpi_plan(ym,item,sale,weight,target) VALUES(?,?,?,0,?)
                               ON CONFLICT(ym,item,sale) DO UPDATE SET target=excluded.target""", (ym, k, s, v))
    by = {}
    for s, k, v in todo_rows:                       # báo sale có chỉ tiêu riêng vừa đổi
        if v != prev["sales"].get((s, k)):
            by.setdefault(s, []).append(_count_text(k, v) if v is not None
                                        else f"{next(x[1] for x in ITEMS if x[0] == k)}: theo chỉ tiêu chung ({prev['items'][k]['target']:g})")
    extras.kpi_notify(user, [(s, ym, " · ".join(L)) for s, L in by.items()], " (chỉ tiêu riêng)")
    return {"ok": True, "n": len(todo_rows)}
