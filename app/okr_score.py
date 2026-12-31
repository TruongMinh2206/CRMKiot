"""Quy tắc tính điểm OKR (một nguồn duy nhất phía máy chủ) — theo mục 6 đặc tả.

- Tiến độ thô KR số = 100 × (X − B) / (T − B), dùng cho cả tăng và giảm; T = B bị chặn khi lưu.
  Lưu số thực vượt đích; điểm đóng góp chặn 0–100.
- KR mốc: tổng trọng số các mốc đã xác minh. KR nhị phân: 0 / 100 khi đã xác nhận.
- Điểm Objective = Σ điểm KR × trọng số / 100. Thiếu số → điểm tạm tính trên phần trọng số đã có số, kèm độ phủ.
- Kế hoạch tuyến tính theo thời gian đã qua (0–100). Sức khỏe: hoàn thành ≥ 100; chậm ≤ 10 điểm % đúng hướng,
  ≤ 20 cần chú ý, > 20 hoặc quá hạn chưa đạt là rủi ro; trước kỳ chưa bắt đầu; thiếu số không tô xanh.
"""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

HEALTH = {"done": "Hoàn thành", "on_track": "Đúng hướng", "attention": "Cần chú ý", "risk": "Có rủi ro",
          "missing": "Thiếu dữ liệu", "not_started": "Chưa bắt đầu"}


def D(x):
    return None if x is None else Decimal(str(x))


def raw_progress(b, t, x):
    """Tiến độ thô (%) — None khi thiếu số hoặc T = B."""
    if x is None or t is None or b is None:
        return None
    b, t, x = D(b), D(t), D(x)
    if t == b:
        return None
    return (x - b) / (t - b) * 100


def clamp(v, lo=0, hi=100):
    return None if v is None else max(Decimal(lo), min(Decimal(hi), v))


def kr_score(kr, milestones=None):
    """(tiến độ thô, điểm 0–100) của một KR theo loại."""
    kind = kr.get("kind") or "number"
    if kind == "milestone":
        ms = milestones or []
        if not ms:
            return None, None
        tw = sum(D(m["weight"] or 0) for m in ms)
        if not tw:
            return None, None
        done = sum(D(m["weight"] or 0) for m in ms if m.get("verified_by"))
        v = done / tw * 100
        return v, clamp(v)
    if kind == "binary":
        v = Decimal(100) if kr.get("binary_done") else Decimal(0)
        return v, v
    r = raw_progress(kr.get("start_val"), kr.get("target"), kr.get("current"))
    return r, clamp(r)


def weighted(items):
    """items: [(điểm hoặc None, trọng số)] → (điểm trên trọng số có số, độ phủ %, đủ 100% trọng số không)."""
    tot = sum(D(w or 0) for _, w in items)
    have = [(s, D(w or 0)) for s, w in items if s is not None]
    hw = sum(w for _, w in have)
    if not hw:
        return None, Decimal(0), False
    score = sum(s * w for s, w in have) / hw
    cov = hw / tot * 100 if tot else Decimal(0)
    return score, cov, cov >= Decimal("99.99")


def plan_pct(start_d, end_d, today=None):
    if today is None:                                 # okr.py luôn truyền ngày VN; mặc định cũng theo ngày VN (máy chủ chạy UTC)
        from . import work
        today = work.today()
    s, e = date.fromisoformat(start_d), date.fromisoformat(end_d)
    if today < s:
        return None
    span = (e - s).days or 1
    return clamp(Decimal((today - s).days) / span * 100)


def health(score, plan, complete=True, ended=False, kind="number", due_passed=False):
    """Trả (mã, lý do)."""
    if plan is None:
        return "not_started", "Chu kỳ chưa bắt đầu"
    if score is None:
        return "missing", "Chưa có số liệu để tính"
    if score >= 100 and complete:
        return "done", "Đã đạt 100%"
    if not complete:
        return "missing", "Thiếu số ở một số KR — điểm chỉ là tạm tính"
    if kind == "binary":
        return ("risk", "Quá hạn mà chưa xác nhận hoàn thành") if due_passed else ("on_track", "Chưa đến hạn đánh giá")
    if ended or due_passed:
        return "risk", "Đã hết hạn mà chưa đạt"
    gap = plan - score
    if gap <= 10:
        return "on_track", f"Chậm {fmt(gap)} điểm % so với kế hoạch {fmt(plan)}% (≤ 10)"
    if gap <= 20:
        return "attention", f"Chậm {fmt(gap)} điểm % so với kế hoạch {fmt(plan)}% (10–20)"
    return "risk", f"Chậm {fmt(gap)} điểm % so với kế hoạch {fmt(plan)}% (> 20)"


def fmt(v, nd=1):
    if v is None:
        return None
    q = Decimal(1).scaleb(-nd)
    v = D(v).quantize(q, rounding=ROUND_HALF_UP)
    return float(v)
