"""Hàng tặng · gom hoá đơn có quà và chấm theo luật (app/gifts_core.py): bảng ví dụ ở thiết kế §4, trả hàng, đơn sửa, gộp HĐ chỉ có quà,
khách lẻ, mã bỏ qua, Sai quà / Hết chương trình / Chưa có chương trình / Cần xem, tra quà, tổng hợp theo mã. Mã và tên đều là giả."""
import itertools
import random
import time

from app import db, gifts_core as gc

D = "2026-12-20"
_ID = itertools.count(1)


def R(buy, gift, n, m=1, block=None, src="hang", grp="A", set_=None, ok=True, state="on", **kw):
    """Một dòng luật đúng dạng gift_rules.load() trả về (đã áp sửa tay)."""
    return {"id": kw.pop("id", next(_ID)), "rkey": f"{src}|{buy}|{gift}", "src": src, "block": block or f"hang:{buy}",
            "brand": kw.pop("brand", ""), "buy_code": buy, "buy_name": kw.pop("buy_name", f"Hàng {buy}"), "gift_code": gift,
            "gift_name": kw.pop("gift_name", f"Quà {gift}"), "n": n, "m": m, "unit": "", "state": state,
            "text": kw.pop("text", f"Mua {n} tặng {m}"), "note": kw.pop("note", ""), "sheet_row": kw.pop("sheet_row", 5), "warn": [],
            "valid_from": None, "valid_to": kw.pop("valid_to", None), "grp": grp, "set": set_ or gift, "ok": ok, "fixed": False}


def G(buys=None, gifts=None, returned=None):
    """Nhóm HĐ tối giản cho check(): buys / gifts = {mã: số lượng (đã trừ trả)}."""
    returned = returned or {}
    return {"key": "i:HD1", "day": D, "rule_day": D,
            "buys": {c: {"qty": q, "name": f"Hàng {c}", "returned": returned.get(c, 0)} for c, q in (buys or {}).items()},
            "gifts": {c: {"qty": q, "name": f"Quà {c}", "returned": 0, "cost": 0} for c, q in (gifts or {}).items()}}


def rules(*rs, expired=()):
    return {"active": list(rs), "expired": list(expired)}


def V(res):
    return {x["code"]: (x["verdict"], x["max"], x["over"]) for x in res["gifts"]}


# ---------------------------------------------------------------------------
# bảng ví dụ (thiết kế §4)
# ---------------------------------------------------------------------------
def test_mot_ma_mua_51_tang_17():
    rs = rules(R("SPA", "QUA1", 3))
    r = gc.check(G({"SPA": 51}, {"QUA1": 17}), rs)
    assert r["verdict"] == "ok" and V(r) == {"QUA1": ("ok", 17, 0)}
    assert r["explain"] == "17 Quà QUA1: tối đa 17 (51 Hàng SPA ÷ 3)"
    q = r["gifts"][0]
    assert (q["km"], q["km_vn"], q["verdict_vn"], q["rules"]) == ("hang", "HÀNG TẶNG THEO CHƯƠNG TRÌNH", "Đúng", [rs["active"][0]["id"]])
    r = gc.check(G({"SPA": 51}, {"QUA1": 18}), rs)
    assert r["verdict"] == "over" and r["verdict_vn"] == "Tặng thừa" and V(r) == {"QUA1": ("over", 17, 1)}
    assert r["explain"].endswith("→ thừa 1")


def test_nhieu_ma_cung_qua_lay_san_tung_ma_roi_cong():
    """10 KCN (6:1) + 15 serum (3:1) + 20 mặt nạ (6:1) → 9 = 1 + 5 + 3 (cộng dồn số lẻ sẽ ra 10): mỗi mã một khối (tab hãng) hay cùng khối độc quyền."""
    buys = {"SPA": 10, "SPB": 15, "SPC": 20}
    for dq in (False, True):
        rs = rules(*(R(c, "QUA2", n, src="dq" if dq else "hang", block="dq:hang x" if dq else None)
                     for c, n in (("SPA", 6), ("SPB", 3), ("SPC", 6))))
        r = gc.check(G(buys, {"QUA2": 9}), rs)
        assert V(r) == {"QUA2": ("ok", 9, 0)}
        assert r["gifts"][0]["km"] == ("dq" if dq else "hang")
        r = gc.check(G(buys, {"QUA2": 10}), rs)
        assert V(r) == {"QUA2": ("over", 9, 1)}
        assert "tối đa 9 = 1 (10 Hàng SPA ÷ 6) + 5 (15 Hàng SPB ÷ 3) + 3 (20 Hàng SPC ÷ 6) → thừa 1" in r["explain"]


def _krlab(ok=True):
    kw = {"block": "dq:krlab", "src": "dq", "brand": "Krlab", "buy_name": "Serum X", "ok": ok}
    return rules(R("SER", "MAY", 8, gift_name="Máy", **kw), R("SER", "CO", 5, gift_name="Cọ", **kw))


def test_qua_chon_chung_so_mua_34_serum():
    r = gc.check(G({"SER": 34}, {"MAY": 3, "CO": 2}), _krlab())
    assert r["verdict"] == "ok" and r["explain"] == "34 Serum X: 3 Máy × 8 + 2 Cọ × 5 = 34/34"
    assert V(r) == {"MAY": ("ok", 3, 0), "CO": ("ok", 2, 0)} and r["spare"] == [] and r["block_todo"] == []
    # 3 + 3: cần 39 > 34 — khối đã xác nhận → Tặng thừa, kèm cách sửa
    r = gc.check(G({"SER": 34}, {"MAY": 3, "CO": 3}), _krlab())
    assert r["verdict"] == "over" and V(r) == {"MAY": ("over", 2, 1), "CO": ("over", 2, 1)}
    assert r["explain"] == "34 Serum X: 3 Máy × 8 + 3 Cọ × 5 = 39 > 34 (các quà chọn chung số mua) → bớt 1 Máy hoặc bớt 1 Cọ"
    # khối chưa xác nhận chọn 1 hay tặng kèm → Cần xem + nhắc xác nhận
    r = gc.check(G({"SER": 34}, {"MAY": 3, "CO": 3}), _krlab(ok=False))
    assert r["verdict"] == "review" and r["block_todo"] == ["dq:krlab"] and r["block_titles"] == {"dq:krlab": "Krlab"}
    assert {x["over"] for x in r["gifts"]} == {0} and "cần xác nhận cách tặng của Krlab" in r["explain"]
    # còn dư số mua → gợi ý "Thiếu quà?" (thông tin, không phải lỗi)
    r = gc.check(G({"SER": 34}, {"MAY": 2, "CO": 2}), _krlab())
    assert r["verdict"] == "ok" and r["spare"] == ["Còn được tặng thêm 1 Cọ hoặc 1 Máy (dư 8 Serum X)"]
    assert V(r) == {"MAY": ("ok", 3, 0), "CO": ("ok", 3, 0)}       # tối đa khi giữ nguyên quà kia


def test_1000_set_20_co_200_hop():
    rs = rules(R("SET", "CO", 20, block="dq:k", src="dq"), R("SET", "HOP", 3, block="dq:k", src="dq"))
    r = gc.check(G({"SET": 1000}, {"CO": 20, "HOP": 200}), rs)
    assert r["verdict"] == "ok" and r["explain"] == "1.000 Hàng SET: 20 Quà CO × 20 + 200 Quà HOP × 3 = 1.000/1.000"
    r = gc.check(G({"SET": 1000}, {"CO": 21, "HOP": 200}), rs)
    assert r["verdict"] == "over" and r["explain"].endswith("→ bớt 1 Quà CO hoặc bớt 7 Quà HOP")


def test_nghe_hop_va_coc_can_xac_nhan_nhom():
    """24 Tinh Nghệ → 12 hộp (2:1) + 24 cốc (1:1): mặc định chọn 1 → Cần xem; kế toán xếp cốc nhóm B (tặng thêm) → Đúng."""
    kw = {"block": "dq:nghe", "src": "dq", "brand": "Nghệ", "buy_name": "Tinh Nghệ", "ok": False}
    hop, coc = R("TN", "HOP", 2, **kw), R("TN", "COC", 1, **kw)
    g = G({"TN": 24}, {"HOP": 12, "COC": 24})
    r = gc.check(g, rules(hop, coc))
    assert r["verdict"] == "review" and r["block_todo"] == ["dq:nghe"]
    assert r["explain"] == "24 Tinh Nghệ: 12 Quà HOP × 2 + 24 Quà COC × 1 = 48 > 24 nếu các quà chọn chung số mua — cần xác nhận cách tặng của Nghệ"
    r = gc.check(g, rules({**hop, "ok": True}, {**coc, "grp": "B", "ok": True}))
    assert r["verdict"] == "ok" and r["block_todo"] == [] and V(r) == {"HOP": ("ok", 12, 0), "COC": ("ok", 24, 0)}


def test_bo_qua_cung_set_tinh_mot_lan():
    """1 Rosemine → 1 ủ tóc + 1 hộp: cùng bộ thì đúng; tách thành 2 lựa chọn chung 1 sp thì thừa (đã xác nhận) / cần xem (chưa)."""
    ut, hop = R("RM", "UT", 1, set_="bo1"), R("RM", "HOP", 1, set_="bo1")
    g = G({"RM": 1}, {"UT": 1, "HOP": 1})
    assert gc.check(g, rules(ut, hop))["verdict"] == "ok"
    assert gc.check(G({"RM": 1}, {"UT": 1, "HOP": 2}), rules(ut, hop))["verdict"] == "over"
    sep = rules({**ut, "set": "UT"}, {**hop, "set": "HOP"})
    assert gc.check(g, sep)["verdict"] == "over"
    r = gc.check(g, rules({**ut, "set": "UT", "ok": False}, {**hop, "set": "HOP", "ok": False}))
    assert r["verdict"] == "review" and r["block_todo"] == ["hang:RM"]
    # bộ 2 quà cùng chia số mua với quà khác: tính 1 suất cho cả bộ
    kw = {"block": "dq:r", "src": "dq"}
    rs = rules(R("RM", "UT", 2, set_="bo", **kw), R("RM", "HOP", 2, set_="bo", **kw), R("RM", "TEST", 1, **kw))
    r = gc.check(G({"RM": 5}, {"UT": 2, "HOP": 1, "TEST": 1}), rs)
    assert r["verdict"] == "ok" and r["explain"] == "5 Hàng RM: 2 suất (Quà UT + Quà HOP) × 2 + 1 Quà TEST × 1 = 5/5"
    r = gc.check(G({"RM": 5}, {"UT": 2, "HOP": 1, "TEST": 2}), rs)
    assert r["verdict"] == "over" and V(r)["HOP"][0] == "ok"            # HOP 1 vẫn vừa khi bộ còn 1 suất; lỗi ở UT / TEST
    assert V(r)["UT"] == ("over", 1, 1) and V(r)["TEST"] == ("over", 1, 1)


def test_40_serum_8_may_thua_3():
    r = gc.check(G({"SER": 40}, {"MAY": 8}), _krlab())
    assert r["verdict"] == "over" and V(r) == {"MAY": ("over", 5, 3)}


def test_20_mn_20_20_tang_16_bong_thua_6():
    kw = {"block": "dq:dermaxilic", "src": "dq", "gift_name": "Bông tắm"}
    rs = rules(R("MN", "BONG", 10, **kw), R("SPX", "BONG", 5, **kw), R("SPY", "BONG", 5, **kw))
    r = gc.check(G({"MN": 20, "SPX": 20, "SPY": 20}, {"BONG": 16}), rs)
    assert r["verdict"] == "over" and V(r) == {"BONG": ("over", 10, 6)}
    assert gc.check(G({"MN": 20, "SPX": 20, "SPY": 20}, {"BONG": 10}), rs)["verdict"] == "ok"


def test_nhieu_ma_mua_cung_khoi_chia_so_mua():
    """KrLab mua cả set lẫn serum: tìm cách chia số mua của từng mã cho các quà (300 set → 40 hộp + 9 máy, 20 serum → 4 cọ)."""
    kw = {"block": "dq:krlab", "src": "dq", "brand": "Krlab"}
    rs = rules(*(R(b, g, n, gift_name=nm, buy_name=bn, **kw) for b, bn, g, nm, n in (
        ("SET", "Set", "CO", "Cọ", 20), ("SER", "Serum", "CO", "Cọ", 5), ("SET", "Set", "MAY", "Máy", 20),
        ("SER", "Serum", "MAY", "Máy", 8), ("SET", "Set", "HOP", "Hộp", 3), ("SER", "Serum", "HOP", "Hộp", 2))))
    r = gc.check(G({"SET": 300, "SER": 20}, {"HOP": 40, "MAY": 9, "CO": 4}), rs)
    assert r["verdict"] == "ok", r["explain"]
    assert r["explain"].count("/") == 2 and "300 Set:" in r["explain"] and "20 Serum:" in r["explain"]
    r = gc.check(G({"SET": 300, "SER": 20}, {"HOP": 40, "MAY": 9, "CO": 10}), rs)      # cọ vẫn dưới tối đa từng chương trình (19)
    assert r["verdict"] == "over" and "không chia đủ số mua (các quà chọn chung số mua) → bớt" in r["explain"]
    assert V(r)["CO"] == ("over", 4, 6)                    # giữ 40 hộp + 9 máy thì chỉ còn 20 serum → 4 cọ
    r = gc.check(G({"SET": 300, "SER": 20}, {"HOP": 40, "MAY": 9, "CO": 10}),
                 rules(*({**x, "ok": False} for x in rs["active"])))
    assert r["verdict"] == "review" and r["block_todo"] == ["dq:krlab"]


# ---------------------------------------------------------------------------
# phân loại khi không có luật đang chạy cho hàng đã mua
# ---------------------------------------------------------------------------
def test_sai_qua_qua_cua_hang_khac_hoac_dong_da_tat():
    rs = rules(R("SPA", "QUA1", 3), R("SPB", "QUA2", 2, buy_name="Kem B"))
    r = gc.check(G({"SPA": 9}, {"QUA1": 3, "QUA2": 1}), rs)
    assert r["verdict"] == "wrong" and V(r)["QUA2"] == ("wrong", 0, 0)
    assert "QUA2" in r["explain"] and "quà của chương trình khác — đi với: Kem B" in r["explain"]
    assert r["gifts"][1]["km"] == "none" and r["gifts"][1]["rules"] == [rs["active"][1]["id"]]
    # dòng kế toán đã tắt cho hàng này (VD cốc cũ với Tinh Nghệ) → Sai quà
    off = R("TN", "COCCU", 1, block="dq:nghe", src="dq", state="off", buy_name="Tinh Nghệ", note="Tặng cốc mới k tặng cốc cũ")
    r = gc.check(G({"TN": 4}, {"COCCU": 4}), rules(off, R("TN2", "COCCU", 1, block="dq:nghe", src="dq")))
    assert r["verdict"] == "wrong" and r["gifts"][0]["why"] == "không tặng với Tinh Nghệ (dòng đã tắt): Tặng cốc mới k tặng cốc cũ"


def test_het_chuong_trinh_va_chua_co_chuong_trinh():
    gone = R("SPA", "QUA1", 3, valid_to="2026-12-15")
    r = gc.check(G({"SPA": 9}, {"QUA1": 3}), rules(expired=[gone]))
    assert r["verdict"] == "ended" and r["gifts"][0]["why"] == "chương trình cho Hàng SPA kết thúc 15/12 theo sheet"
    assert r["verdict_vn"] == "Hết chương trình"
    r = gc.check(G({"SPA": 9}, {"QUA1": 3}), rules(R("SPA", "QUA1", 3, state="ended")))
    assert r["verdict"] == "ended"
    r = gc.check(G({"SPA": 9}, {"QUA1": 3}), rules(R("SPB", "QUA9", 3)))
    assert r["verdict"] == "none" and r["gifts"][0]["why"] == "không có chương trình cho hàng đã mua"
    assert r["gifts"][0]["km_vn"] == "CHƯA CÓ CHƯƠNG TRÌNH"
    r = gc.check(G({"SPA": 9}, {"QUA1": 3}), rules(R("SPA", "QUA1", 3, state="not_started")))
    assert r["verdict"] == "none" and "chưa chạy" in r["gifts"][0]["why"]
    r = gc.check(G({}, {"QUA1": 3}), rules())
    assert r["verdict"] == "none" and r["gifts"][0]["why"] == "HĐ chỉ có quà, không có hàng mua — ngoài chương trình"
    # xếp hạng nhóm: Tặng thừa > Sai quà > Hết CT > Chưa có CT > Cần xem > Đúng
    r = gc.check(G({"SPA": 3, "SPB": 2}, {"QUA1": 2, "QUA7": 1}), rules(R("SPA", "QUA1", 3), R("SPC", "QUA7", 1)))
    assert r["verdict"] == "over" and [x["verdict"] for x in r["gifts"]] == ["over", "wrong"]


def test_luat_can_xem_tay():
    man = R("SPA", "QUA1", None, None, state="manual", text="Mua 3 hoặc 4 tặng 1 (tuỳ lô)\ncheck với BP thu mua", sheet_row=76)
    r = gc.check(G({"SPA": 12}, {"QUA1": 4}), rules(man))
    assert r["verdict"] == "review" and r["gifts"][0]["why"] == "luật cần xem tay: Mua 3 hoặc 4 tặng 1 (tuỳ lô) (dòng 76)"
    # có luật đọc được nhưng vượt, còn luật xem tay cho cùng quà → Cần xem thay vì Tặng thừa
    on = R("SPA", "QUA1", 4, src="dq", block="dq:x")
    assert gc.check(G({"SPA": 12}, {"QUA1": 4}), rules(on, man))["verdict"] == "review"
    assert gc.check(G({"SPA": 12}, {"QUA1": 3}), rules(on, man))["verdict"] == "ok"
    # dòng thiếu mã quà nhưng tên khớp → Cần xem (không đoán mã)
    nocode = R("SPA", "", 2, gift_name="Bột giả Da", sheet_row=26)
    g = G({"SPA": 4}, {"BOT": 2})
    g["gifts"]["BOT"]["name"] = "Bột Giả Da (Hàng tặng không bán)"
    r = gc.check(g, rules(nocode))
    assert r["verdict"] == "review" and r["gifts"][0]["why"].startswith("dòng 26 chưa có mã quà (Bột giả Da)")


def test_qua_o_nhieu_khoi_chi_kiem_theo_tung_chuong_trinh():
    rs = rules(R("SPA", "X", 2), R("SPB", "X", 2, block="dq:b", src="dq"), R("SPB", "Y", 2, block="dq:b", src="dq"))
    r = gc.check(G({"SPA": 10, "SPB": 10}, {"X": 8, "Y": 3}), rs)
    assert r["verdict"] == "ok" and V(r)["X"] == ("ok", 10, 0)
    assert r["gifts"][0]["why"].endswith("(kiểm theo từng chương trình)")


def test_tra_het_qua_va_ma_bo_qua():
    r = gc.check(G({"SPA": 9}, {"QUA1": 0}), rules(R("SPA", "QUA1", 3)))
    assert r["verdict"] == "ok" and r["gifts"][0]["why"] == "đã trả lại hết"
    r = gc.check(G({"SPA": 9}, {"QUA1": 3, "PHI": 1}), rules(R("SPA", "QUA1", 3)), {"ignore": ["phi"]})
    assert [x["code"] for x in r["gifts"]] == ["QUA1"] and r["verdict"] == "ok"
    assert gc.check(G({"SPA": 9}, {}), rules())["explain"] == "Không có hàng tặng"


def test_ma_viet_thuong_va_ma_13_so_van_khop_luat():
    r = gc.check(G({"sp0a ": 6, "8930000000017": 3}, {"qua1": 2, "8930000000024": 1}),
                 rules(R("SP0A", "QUA1", 3), R("8930000000017", "8930000000024", 3)))
    assert r["verdict"] == "ok" and [x["code"] for x in r["gifts"]] == ["QUA1", "8930000000024"]
    assert r["programs"] == {"SP0A": [r["gifts"][0]["rules"][0]], "8930000000017": [r["gifts"][1]["rules"][0]]}


def test_qua_nhieu_cach_chia_thi_can_xem(monkeypatch):
    monkeypatch.setattr(gc, "BUDGET", 1)
    kw = {"block": "dq:krlab", "src": "dq"}
    rs = rules(R("SET", "CO", 20, **kw), R("SER", "CO", 5, **kw), R("SET", "HOP", 3, **kw), R("SER", "HOP", 2, **kw))
    r = gc.check(G({"SET": 100, "SER": 40}, {"CO": 6, "HOP": 20}), rs)
    assert r["verdict"] == "review" and "quá nhiều cách chia" in r["explain"]


# ---------------------------------------------------------------------------
# bộ chia số mua: so với vét cạn
# ---------------------------------------------------------------------------
def _comps(U, k):
    if k == 1:
        yield (U,)
        return
    for b in range(U + 1):
        for rest in _comps(U - b, k - 1):
            yield (b,) + rest


def _brute(caps, opts, t=None):
    """Vét cạn: chia được không (t None) / số suất tối đa của t khi các lựa chọn khác đủ (−1 nếu không đủ)."""
    others = [(k, o) for k, o in enumerate(opts) if k != t]
    best = -1
    for combo in itertools.product(*(list(_comps(U, len(el))) for _, (U, el) in others)):
        used = [0.0] * len(caps)
        for (_, (U, el)), bs in zip(others, combo):
            for (c, n), b in zip(el, bs):
                used[c] += b * n
        if all(u <= cap + 1e-9 for u, cap in zip(used, caps)):
            if t is None:
                return True
            best = max(best, sum(int((caps[c] - used[c]) // n) for c, n in opts[t][1]))
    return False if t is None else best


def _valid(caps, opts, alloc):
    used = [0.0] * len(caps)
    for (U, el), a in zip(opts, alloc):
        assert sum(a.values()) == U
        for c, n in el:
            used[c] += a.get(c, 0) * n
    return all(u <= cap + 1e-9 for u, cap in zip(used, caps))


def test_bo_chia_khop_vet_can():
    rnd = random.Random(7)
    for _ in range(400):
        k = rnd.randint(2, 3)
        caps = [rnd.randint(0, 14) for _ in range(k)]
        opts = []
        for _ in range(rnd.randint(1, 3)):
            el = rnd.sample(range(k), rnd.randint(1, k))
            opts.append((rnd.randint(1, 4), [(c, rnd.randint(1, 4)) for c in el]))
        want = _brute(caps, opts)
        for f in (gc._dfs, gc._dp):
            ok, alloc = f(caps, opts, 10 ** 6)
            assert ok is want, (f.__name__, caps, opts)
            if ok:
                assert _valid(caps, opts, alloc), (f.__name__, caps, opts, alloc)
        for t in range(len(opts)):
            assert gc._dp(caps, opts, 10 ** 6, t=t) == _brute(caps, opts, t), (caps, opts, t)
    # mỗi cg 9 sp chỉ chứa 1 suất 7 hoặc 1 suất 5 → 3 + 4 suất không vừa 6 cg, nhưng qua được các điều kiện cần → phải dò
    hard = ([9] * 6, [(3, [(c, 7) for c in range(6)]), (4, [(c, 5) for c in range(6)])])
    assert gc._dfs(*hard, 5) == (None, None)                                       # hết số bước
    assert gc._dfs(*hard, 10 ** 5) == (False, None) and gc._dp(*hard, 10 ** 5) == (False, None)
    assert gc._solve(*hard) == (False, None)


def test_nhom_lon_van_cham_nhanh():
    """6 mã Dermaxilic × 4 quà chung số mua, không chia được: vẫn trả kết quả nhanh (chạy mỗi lần mở trang)."""
    kw = {"block": "dq:dermaxilic", "src": "dq"}
    rs = []
    for i, b in enumerate(("D1", "D2", "D3", "D4", "D5", "D6")):
        for g, n in (("MUT", 2 + i % 3), ("HOP", 3 + i % 2), ("BONG", 5 + 5 * (i == 0)), ("HAC", 6)):
            rs.append(R(b, g, n, **kw))
    g = G({b: 37 + 11 * i for i, b in enumerate(("D1", "D2", "D3", "D4", "D5", "D6"))}, {"MUT": 40, "HOP": 30, "BONG": 25, "HAC": 9})
    for ok in (True, False):
        t0 = time.perf_counter()
        r = gc.check(g, rules(*({**x, "ok": ok} for x in rs)))
        assert time.perf_counter() - t0 < 3, r["explain"]
        assert r["verdict"] in ("over", "review", "ok")
    g["gifts"]["MUT"]["qty"] = 10
    assert gc.check(g, rules(*rs))["verdict"] == "ok"


# ---------------------------------------------------------------------------
# tra quà, tổng hợp theo mã
# ---------------------------------------------------------------------------
def test_tra_qua_khoi_hai_lua_chon():
    kw = {"block": "dq:krlab", "src": "dq", "brand": "Krlab", "buy_name": "Serum X", "ok": False}
    rs = [R("SER", "MAY", 8, gift_name="Máy", **kw), R("SER", "CO", 5, gift_name="Cọ", **kw),
          R("SER", "TUI", 10, gift_name="Túi", grp="B", **kw), R("SPZ", "QUA1", 2)]
    s = gc.suggest(rs, " ser", 34)
    assert (s["code"], s["name"], s["qty"], s["none"]) == ("SER", "Serum X", 34, False)
    a, b = s["blocks"]
    assert (a["block"], a["grp"], a["km"], a["km_vn"], a["title"], a["ok"]) == ("dq:krlab", "A", "dq", "HÀNG TẶNG ĐỘC QUYỀN", "Krlab", False)
    assert [(o["gifts"][0]["name"], o["n"], o["max"]) for o in a["options"]] == [("Cọ", 5, 6), ("Máy", 8, 4)]
    assert a["mix"] == "trộn được: mỗi Cọ tính 5 sp, mỗi Máy tính 8 sp"
    assert (b["grp"], b["mix"], b["options"][0]["max"], b["options"][0]["gifts"][0]["max"]) == ("B", "", 3, 3)
    assert gc.suggest(rs, "KHONGCO", 5)["none"] is True
    man = gc.suggest([R("SPM", "QUA1", None, None, state="manual", text="Mua 3 hoặc 4 tặng 1")], "SPM", 9)
    assert man["none"] is False and man["blocks"] == [] and man["manual"][0]["text"] == "Mua 3 hoặc 4 tặng 1"
    bo = gc.suggest([R("RM", "UT", 1, set_="bo", gift_name="Ủ tóc"), R("RM", "HOP", 1, set_="bo", gift_name="Hộp")], "RM", 2)
    assert [len(o["gifts"]) for o in bo["blocks"][0]["options"]] == [2] and bo["blocks"][0]["options"][0]["max"] == 2


# ---------------------------------------------------------------------------
# đọc DB: gom nhóm hoá đơn
# ---------------------------------------------------------------------------
def _inv(con, iid, code, when, lines, cid=1, status=1, seller="Sale B", branch="Chi nhánh 1"):
    con.execute("""INSERT INTO invoices(id,code,purchase_date,status,customer_id,customer_code,customer_name,sold_by_name,branch_name,total)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (iid, code, when, status, cid, f"KH{cid}" if cid else None, f"Khách {cid}" if cid else None, seller, branch,
                 sum(x[2] for x in lines)))
    for n, (pc, q, amt, *pid) in enumerate(lines):
        con.execute("""INSERT INTO invoice_details(invoice_id,line,product_id,product_code,product_name,quantity,price,sub_total)
                       VALUES(?,?,?,?,?,?,?,?)""", (iid, n, pid[0] if pid else None, pc, f"Hàng {pc}", q, amt / q if q else 0, amt))


def _ret(con, rid, code, iid, when, lines, status=1):
    con.execute("INSERT INTO returns(id,code,return_date,invoice_id,customer_id,status,total) VALUES(?,?,?,?,1,?,0)",
                (rid, code, when, iid, status))
    for n, (pc, q, price) in enumerate(lines):
        con.execute("INSERT INTO return_details(return_id,line,product_code,product_name,quantity,price,sub_total) VALUES(?,?,?,?,?,?,?)",
                    (rid, n, pc, f"Hàng {pc}", q, price, price * q))


def test_tra_hang_tru_so_mua_va_so_qua(client):
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name,cost,category_name,trade_mark) VALUES(7,'QUA1','Túi quà',15000,'Quà tặng','Hãng Q')")
        _inv(con, 1, "HD001", "2026-12-20 09:15:00", [("SPA", 10, 1_000_000), ("QUA1", 2, 0, 7)])
    rs = rules(R("SPA", "QUA1", 5))
    g, = gc.load_groups(D, D)
    assert g["gifts"]["QUA1"] == {"qty": 2, "sold": 2, "returned": 0, "name": "Hàng QUA1", "cost": 15000, "group": "Quà tặng",
                                  "brand": "Hãng Q", "invoices": ["HD001"]}
    assert gc.check(g, rs)["verdict"] == "ok"
    sig = g["sig"]
    with db.cursor() as con:                                   # khách trả 5 hàng mua, giữ quà → Tặng thừa 1, HĐ đã đổi
        _ret(con, 1, "TH001", 1, "2026-12-21 10:00:00", [("SPA", 5, 100_000)])
        _ret(con, 2, "TH002", 1, "2026-12-21 11:00:00", [("SPA", 5, 100_000)], status=2)      # phiếu trả đã huỷ: không tính
    g, = gc.load_groups(D, D)
    assert (g["buys"]["SPA"]["qty"], g["buys"]["SPA"]["returned"]) == (5, 5) and g["sig"] != sig
    r = gc.check(g, rs)
    assert V(r) == {"QUA1": ("over", 1, 1)} and "5 Hàng SPA ÷ 5, đã trừ 5 trả lại" in r["explain"]
    with db.cursor() as con:                                   # trả lại 1 quà → còn 1: đúng
        _ret(con, 3, "TH003", 1, "2026-12-22 10:00:00", [("QUA1", 1, 0)])
    g, = gc.load_groups(D, D)
    assert (g["gifts"]["QUA1"]["qty"], g["gifts"]["QUA1"]["returned"]) == (1, 1) and gc.check(g, rs)["verdict"] == "ok"
    assert [x["to"] for x in g["returns"]] == ["buy", "gift"]


def test_tra_hang_ma_vua_ban_vua_tang(client):
    with db.cursor() as con:
        _inv(con, 1, "HD002", "2026-12-20 10:00:00", [("SPA", 6, 600_000), ("SPA", 1, 0)])
        _ret(con, 1, "TH010", 1, "2026-12-20 18:00:00", [("SPA", 1, 0), ("SPA", 2, 100_000)])   # dòng giá 0 trừ quà, còn lại trừ hàng mua
    g, = gc.load_groups(D, D)
    assert (g["buys"]["SPA"]["qty"], g["gifts"]["SPA"]["qty"]) == (4, 0)
    assert [x["gift"] for x in g["lines"]] == [False, True]


def test_hd_chi_co_qua_gop_voi_hd_cung_khach_cung_ngay(client):
    with db.cursor() as con:
        _inv(con, 1, "HD011", "2026-12-20 09:00:00", [("SPA", 30, 3_000_000)], seller="Sale A")
        _inv(con, 2, "HD012", "2026-12-20 10:30:00", [("QUA1", 10, 0)], seller="Sale B", branch="Chi nhánh 2")
        _inv(con, 3, "HD013", "2026-12-20 11:00:00", [("SPB", 1, 50_000)], seller="Sale A")      # cùng khách, không quà: vẫn vào nhóm
        _inv(con, 4, "HD014", "2026-12-20 11:00:00", [("SPA", 3, 300_000)], cid=2)               # khách khác
        _inv(con, 5, "HD015", "2026-12-21 09:00:00", [("SPA", 3, 300_000)])                      # hôm sau
        _inv(con, 6, "HD016", "2026-12-20 12:00:00", [("SPA", 3, 300_000)], status=2)            # đã huỷ
    g, = gc.load_groups(D, D)
    assert (g["key"], g["day"], g["time"], g["branch"], g["edited"]) == ("i:HD012", D, "10:30", "Chi nhánh 2", False)
    assert [i["code"] for i in g["invoices"]] == ["HD011", "HD012", "HD013"] and [i["gift"] for i in g["invoices"]] == [False, True, False]
    assert g["sellers"] == ["Sale B", "Sale A"] and g["customer"] == {"id": 1, "code": "KH1", "name": "Khách 1"}
    assert set(g["buys"]) == {"SPA", "SPB"} and g["buys"]["SPA"]["invoices"] == ["HD011"]
    assert gc.check(g, rules(R("SPA", "QUA1", 3)))["verdict"] == "ok"
    # HĐ có cả hàng lẫn quà thì đứng riêng (không gộp hai HĐ có tiền)
    with db.cursor() as con:
        _inv(con, 7, "HD017", "2026-12-20 15:00:00", [("SPA", 3, 300_000), ("QUA1", 1, 0)], cid=2)
        _inv(con, 8, "HD018", "2026-12-20 16:00:00", [("SPA", 3, 300_000)], cid=2)
    assert [(x["key"], len(x["invoices"])) for x in gc.load_groups(D, D)] == [("i:HD012", 3), ("i:HD017", 1)]


def test_don_sua_chi_tinh_ban_moi_va_cham_theo_ngay_don_goc(client):
    with db.cursor() as con:
        _inv(con, 1, "HD020", "2026-12-18 14:00:00", [("SPA", 9, 900_000), ("QUA1", 3, 0)], status=2)     # đơn gốc bị sửa → huỷ
        _inv(con, 2, "HD020.01", "2026-12-20 08:05:00", [("SPA", 9, 900_000), ("QUA1", 3, 0)])
        _inv(con, 3, "HD0201", "2026-12-17 08:00:00", [("SPA", 1, 100_000)], status=2)                    # mã khác (không phải chuỗi sửa)
    assert gc.load_groups("2026-12-18", "2026-12-18") == []
    g, = gc.load_groups(D, D)
    assert (g["key"], g["day"], g["rule_day"], g["edited"]) == ("i:HD020", D, "2026-12-18", True)
    assert [i["code"] for i in g["invoices"]] == ["HD020.01"]
    # bất thường: bản gốc và bản sửa cùng còn hiệu lực → khoá không trùng, không đổi theo khoảng ngày xem
    with db.cursor() as con:
        _inv(con, 4, "HD030", "2026-12-19 10:00:00", [("SPA", 3, 300_000), ("QUA1", 1, 0)], cid=3)
        _inv(con, 5, "HD030.01", "2026-12-20 10:00:00", [("SPA", 3, 300_000), ("QUA1", 1, 0)], cid=4)
    assert {x["key"] for x in gc.load_groups("2026-12-19", D)} == {"i:HD020", "i:HD030", "i:HD030.01"}
    assert {x["key"] for x in gc.load_groups(D, D)} == {"i:HD020", "i:HD030.01"}


def test_khach_le_khong_gop_va_ma_bo_qua(client):
    with db.cursor() as con:
        _inv(con, 1, "HD040", "2026-12-20 09:00:00", [("SPA", 30, 3_000_000)], cid=None)
        _inv(con, 2, "HD041", "2026-12-20 09:30:00", [("QUA1", 10, 0)], cid=None)
        _inv(con, 3, "HD042", "2026-12-20 10:00:00", [("SPB", 3, 300_000), ("PHI", 1, 0)])      # dòng 0 đồng không phải quà
    gs = gc.load_groups(D, D, ignore=["phi"])
    assert [x["key"] for x in gs] == ["i:HD041"] and gs[0]["customer"]["name"] == "Khách lẻ" and gs[0]["buys"] == {}
    r = gc.check(gs[0], rules(R("SPA", "QUA1", 3)))
    assert r["verdict"] == "none" and r["gifts"][0]["why"] == "HĐ chỉ có quà, không có hàng mua — ngoài chương trình"   # BA: tặng khách / sự kiện
    gs = gc.load_groups(D, D)
    assert [x["key"] for x in gs] == ["i:HD041", "i:HD042"] and "PHI" in gs[1]["gifts"]
    assert gc.check(gs[1], rules(), {"ignore": ["PHI"]})["gifts"] == []
    assert [x["ignored"] for x in gc.load_groups(D, D, ignore=["PHI"])[0]["lines"]] == [False]


def test_trang_thai_hd_va_dau_van_tay(client):
    with db.cursor() as con:
        _inv(con, 1, "HD050", "2026-12-20 09:00:00", [("SPA", 3, 300_000), ("QUA1", 1, 0)], status=3)
        _inv(con, 2, "HD051", "2026-12-20 09:00:00", [("SPA", 3, 300_000), ("QUA1", 1, 0)], status=5, cid=2)   # không giao được
    g, = gc.load_groups(D, D)
    assert g["key"] == "i:HD050" and gc.load_groups(D, D, statuses=[1]) == []
    with db.cursor() as con:                                  # Đang xử lý → Hoàn thành: không coi là HĐ đổi
        con.execute("UPDATE invoices SET status=1 WHERE id=1")
    assert gc.load_groups(D, D)[0]["sig"] == g["sig"]
    with db.cursor() as con:
        con.execute("UPDATE invoice_details SET quantity=2 WHERE invoice_id=1 AND product_code='QUA1'")
    assert gc.load_groups(D, D)[0]["sig"] != g["sig"]
    assert len(gc.load_groups(D, D, statuses=(1, 5))) == 2


def test_so_ban_va_tong_hop_theo_ma(client):
    with db.cursor() as con:
        con.execute("INSERT INTO products(id,code,name,cost,category_name,trade_mark) VALUES(7,'QUA1','Túi quà',15000,'Quà tặng','Hãng Q')")
        _inv(con, 1, "HD060", "2026-12-20 09:00:00", [("SPA", 9, 900_000), ("QUA1", 3, 0)])
        _inv(con, 2, "HD061", "2026-12-20 10:00:00", [("SPA", 3, 300_000), ("QUA1", 2, 0)], cid=2, status=3)
        _inv(con, 3, "HD062", "2026-12-20 11:00:00", [("SPA", 5, 500_000)], cid=3)                 # mua không có quà
        _inv(con, 4, "HD063", "2026-12-20 12:00:00", [("SPA", 7, 700_000)], cid=4, status=2)       # huỷ
        _ret(con, 1, "TH060", 1, "2026-12-21 09:00:00", [("QUA1", 1, 0)])
    act = [R("SPA", "QUA1", 3, gift_name="Túi quà"), R("SPB", "QUA2", 2)]
    tot = gc.buy_totals(D, D, ["spa", "SPB"])
    assert tot == {"SPA": {"qty": 17, "invoices": 3, "name": "Hàng SPA"}}
    assert gc.buy_totals(D, D, []) == {} and gc.buy_totals(D, D, None)["SPA"]["qty"] == 17
    gs = gc.load_groups(D, D)
    res = [gc.check(g, rules(*act)) for g in gs]
    assert [r["verdict"] for r in res] == ["ok", "over"]
    s = gc.summary(gs, res, tot, act)
    q, = s["gifts"]
    assert (q["code"], q["qty"], q["returned"], q["net"], q["invoices"], q["cost"], q["unit_cost"]) == ("QUA1", 5, 1, 4, 2, 60000, 15000)
    assert (q["group"], q["brand"], q["km"], q["km_vn"], q["bad"]) == ("Quà tặng", "Hãng Q", "hang", "HÀNG TẶNG THEO CHƯƠNG TRÌNH", 1)
    assert (q["km_all"], q["verdict"], q["verdict_vn"], q["verdicts"]) == (["hang"], "over", "Tặng thừa", {"ok": 1, "over": 1})
    b, = s["buys"]
    assert (b["code"], b["qty"], b["invoices"], b["with_gift"], b["programs"]) == ("SPA", 17, 3, 2, ["Mua 3 tặng 1 Túi quà"])


def test_tong_hop_nhan_km_nhieu_tab_va_ket_qua_nang_nhat():
    """Một mã quà khớp tab hãng ở HĐ này, tab độc quyền ở HĐ khác: KM = nhãn gặp nhiều nhất (hoà: theo chương trình trước), km_all đủ cả."""
    rs = rules(R("SPA", "QUA1", 1), R("SPB", "QUA1", 1, src="dq", block="dq:b"))
    gs = [G({"SPB": 2}, {"QUA1": 2}), G({"SPA": 1}, {"QUA1": 1}), G({"SPC": 1}, {"QUA1": 1})]
    res = [gc.check(g, rs) for g in gs]
    assert [r["gifts"][0]["km"] for r in res] == ["dq", "hang", "none"]
    q, = gc.summary(gs, res, {}, [])["gifts"]
    assert (q["km"], q["km_vn"], q["km_all"]) == ("hang", "HÀNG TẶNG THEO CHƯƠNG TRÌNH", ["hang", "dq", "none"])
    assert (q["verdict"], q["verdict_vn"], q["bad"], q["qty"]) == ("wrong", "Sai quà", 1, 4)
    gs.append(G({"SPB": 1}, {"QUA1": 1}))
    q, = gc.summary(gs, [gc.check(g, rs) for g in gs], {}, [])["gifts"]
    assert (q["km"], q["km_all"]) == ("dq", ["dq", "hang", "none"])


# ---------------------------------------------------------------------------
# khách đặc biệt + HĐ chỉ có quà (BA 25/12): hàng mang sang VP / sếp tặng khách ghi nhãn riêng, không tính lỗi
# ---------------------------------------------------------------------------
def test_khach_hang_mang_sang_vp_va_sep_tang():
    rs = rules(R("SPA", "QUA1", 3))
    for cust, km, lab in (({"code": "KH9001", "name": "HÀNG MANG SANG VP"}, "vp", "HÀNG MANG SANG VP"),
                          ({"code": "KH9002", "name": "Sếp Kiểm Thử"}, "sep", "HÀNG TẶNG SẾP YÊU CẦU"),
                          ({"code": "KH9003", "name": "Khách 3"}, "vp", "HÀNG MANG SANG VP")):
        g = dict(G({}, {"QUA1": 5, "QUA9": 2}), customer=cust)
        r = gc.check(g, rs, {"vp": ["kh9003"]})               # mã khách nhập ở Cài đặt (không phân biệt hoa thường)
        assert r["verdict"] == "ok" and {x["code"]: (x["km"], x["km_vn"], x["verdict"]) for x in r["gifts"]} == {
            "QUA1": (km, lab, "ok"), "QUA9": (km, lab, "ok")}
        assert "không theo chương trình" in r["gifts"][0]["why"]
    assert gc.special({"name": "Khách sếp lớn"}) is None and gc.special({"name": "Sếp"}) is None   # chỉ tên bắt đầu bằng "Sếp "


def test_hd_chi_co_qua_cua_khach_thuong_la_chua_co_chuong_trinh():
    r = gc.check(dict(G({}, {"QUA1": 2}), customer={"code": "KH1", "name": "Khách 1"}), rules(R("SPA", "QUA1", 3)))
    x = r["gifts"][0]
    assert (r["verdict"], x["verdict"], x["km"]) == ("none", "none", "none") and "HĐ chỉ có quà" in x["why"]
