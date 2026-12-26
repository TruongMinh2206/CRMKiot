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
    assert (q["km"], q["km_vn"], q["verdict_vn"], q["rules"]) == ("hang", "HÀNG TẶNG THEO CHƯƠNG TRINH", "Đúng", [rs["active"][0]["id"]])
    r = gc.check(G({"SPA": 51}, {"QUA1": 18}), rs)
    assert r["verdict"] == "over" and r["verdict_vn"] == "Tặng thừa" and V(r) == {"QUA1": ("over", 17, 1)}
    assert r["explain"].endswith("→ thừa 1")


def test_nhieu_ma_cung_qua_cung_ti_le_cong_chung_so_mua():
    """10 KCN (6:1) + 15 serum (3:1) + 20 mặt nạ (6:1): các mã cùng tỉ lệ cộng chung số mua như kế toán (25 + 10 + 5 sữa tắm ba mùi,
    mua 2 tặng 1 → 20 hộp) → (10 + 20) ÷ 6 = 5, cộng 15 ÷ 3 = 5 → 10; mỗi mã một khối (tab hãng) hay cùng khối độc quyền."""
    buys = {"SPA": 10, "SPB": 15, "SPC": 20}
    for dq in (False, True):
        rs = rules(*(R(c, "QUA2", n, src="dq" if dq else "hang", block="dq:hang x" if dq else None)
                     for c, n in (("SPA", 6), ("SPB", 3), ("SPC", 6))))
        r = gc.check(G(buys, {"QUA2": 10}), rs)
        assert V(r) == {"QUA2": ("ok", 10, 0)}
        assert r["gifts"][0]["km"] == ("dq" if dq else "hang")
        r = gc.check(G(buys, {"QUA2": 11}), rs)
        assert V(r) == {"QUA2": ("over", 10, 1)}
        assert "tối đa 10 = 5 ((10 Hàng SPA + 20 Hàng SPC) ÷ 6) + 5 (15 Hàng SPB ÷ 3) → thừa 1" in r["explain"]
    # 25 + 10 + 5 sữa tắm, cùng "mua 2 tặng 1" → 20 (sàn từng mã chỉ được 19)
    rs = rules(*(R(c, "HOP", 2) for c in ("ST1", "ST2", "ST3")))
    assert V(gc.check(G({"ST1": 25, "ST2": 10, "ST3": 5}, {"HOP": 20}), rs)) == {"HOP": ("ok", 20, 0)}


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
def test_qua_cua_hang_khac_la_can_xem_dong_da_tat_moi_la_sai_qua():
    """Quà thuộc chương trình của hàng khác: thường do file luật chưa có mã đang bán → Cần xem (chỉ ra mã có thể thiếu), không kết luận
    Sai quà; KM theo tab có mã quà. Kế toán đã tắt dòng cho hàng này → Sai quà."""
    rs = rules(R("SPA", "QUA1", 3), R("SPB", "QUA2", 2, buy_name="Kem B"))
    r = gc.check(G({"SPA": 9}, {"QUA1": 3, "QUA2": 1}), rs)
    assert r["verdict"] == "review" and V(r)["QUA2"] == ("review", 0, 0)
    assert "QUA2" in r["explain"] and "file luật chưa có hàng nào của HĐ này cho quà này — quà đang đi với: Kem B" in r["explain"]
    assert (r["gifts"][1]["km"], r["gifts"][1]["rules"], r["gifts"][1]["ties"]) == ("hang", [rs["active"][1]["id"]], [])
    # hàng đã mua cùng dòng với hàng trong luật (khác dung tích): tạm tính theo dòng đó, ghi rõ mã có thể thiếu
    rs = rules(R("SPB", "QUA2", 2, buy_name="Kem Dưỡng Trắng Da Lunara 50ml"))
    g = G({"SPX": 4}, {"QUA2": 2})
    g["buys"]["SPX"]["name"] = "Kem Dưỡng Trắng Da Lunara 200ml (20H/TH) XVAT"
    x = gc.check(g, rs)["gifts"][0]
    assert (x["verdict"], x["max"], [m["code"] for m in x["missing"]], [(t["buy"], t["n"], t["via"]) for t in x["ties"]]) == (
        "review", 2, ["SPX"], [("SPX", 2, "like")])
    assert x["why"].startswith("file luật chưa có Kem Dưỡng Trắng Da Lunara 200ml (20H/TH) XVAT (SPX) cho quà này — ")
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
    assert r["gifts"][0]["km_vn"] == ""                        # ô chọn KM của file không có mục "chưa có chương trình": để trống
    r = gc.check(G({"SPA": 9}, {"QUA1": 3}), rules(R("SPA", "QUA1", 3, state="not_started")))
    assert r["verdict"] == "none" and "chưa chạy" in r["gifts"][0]["why"]
    r = gc.check(G({}, {"QUA1": 3}), rules())
    assert r["verdict"] == "none" and r["gifts"][0]["why"] == "HĐ chỉ có quà, không có hàng mua — ngoài chương trình"
    # xếp hạng nhóm: Tặng thừa > Sai quà > Hết CT > Chưa có CT > Cần xem > Đúng
    r = gc.check(G({"SPA": 3, "SPB": 2}, {"QUA1": 2, "QUA7": 1}), rules(R("SPA", "QUA1", 3), R("SPC", "QUA7", 1)))
    assert r["verdict"] == "over" and [x["verdict"] for x in r["gifts"]] == ["over", "review"]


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


def test_gop_don_theo_ghi_chu_kiotviet_va_don_tach(client):
    """Đơn gộp như kế toán ghi "HDa+HDb": ghi chú KiotViet nhắc mã HĐ ("Gộp đơn kho B mã HD…", "GỘP CÙNG HD…" — đơn đã sửa thì lấy bản
    .01), HĐ chỉ có hàng mua cách HĐ có quà ≤ 30 phút; HĐ có quà riêng của cùng khách thì đứng riêng (không gộp mọi HĐ trong ngày)."""
    with db.cursor() as con:
        _inv(con, 1, "HD100", "2026-12-20 08:00:00", [("SPA", 10, 1_000_000), ("QUA1", 1, 0)], cid=1)
        _inv(con, 2, "HD101", "2026-12-20 08:04:00", [("SPB", 2, 200_000), ("QUA1", 4, 0)], cid=5)        # khách khác, ghi chú nhắc HD100
        _inv(con, 3, "HD110", "2026-12-19 09:00:00", [("SPA", 9, 900_000)], cid=2, status=2)              # đơn gốc đã sửa
        _inv(con, 4, "HD110.01", "2026-12-20 13:00:00", [("SPA", 9, 900_000)], cid=2)
        _inv(con, 5, "HD111", "2026-12-20 09:30:00", [("QUA1", 3, 0)], cid=2)                             # chỉ có quà: "GỘP CÙNG HD110"
        _inv(con, 6, "HD120", "2026-12-20 10:00:00", [("SPA", 6, 600_000), ("QUA1", 2, 0)], cid=3)
        _inv(con, 7, "HD121", "2026-12-20 10:20:00", [("SPA", 3, 300_000)], cid=3)                        # đơn tách 20 phút sau
        _inv(con, 8, "HD122", "2026-12-20 11:30:00", [("SPC", 1, 100_000)], cid=3)                        # 90 phút sau: đơn khác
        _inv(con, 9, "HD130", "2026-12-20 14:00:00", [("SPA", 4, 400_000), ("QUA1", 1, 0)], cid=4)
        _inv(con, 10, "HD131", "2026-12-20 14:05:00", [("SPA", 30, 3_000_000)], cid=4)
        _inv(con, 11, "HD132", "2026-12-20 14:10:00", [("QUA1", 10, 0)], cid=4)                           # chỉ có quà → HĐ chỉ có hàng
        _inv(con, 12, "HD133", "2026-12-20 14:20:00", [("SPA", 20, 2_000_000), ("QUA1", 2, 0)], cid=4)
        con.execute("UPDATE invoices SET description='Gộp đơn kho B mã HD100' WHERE id=2")
        con.execute("UPDATE invoices SET description='GỘP CÙNG HD110' WHERE id=5")
    gs = {g["key"]: [i["code"] for i in g["invoices"]] for g in gc.load_groups(D, D)}
    assert gs == {"i:HD100": ["HD100", "HD101"], "i:HD111": ["HD111", "HD110.01"], "i:HD120": ["HD120", "HD121"], "i:HD130": ["HD130"],
                  "i:HD132": ["HD131", "HD132"], "i:HD133": ["HD133"]}
    g = next(x for x in gc.load_groups(D, D) if x["key"] == "i:HD111")
    assert (g["buys"]["SPA"]["qty"], g["gifts"]["QUA1"]["qty"]) == (9, 3)
    assert next(x for x in gc.load_groups(D, D) if x["key"] == "i:HD100")["invoices"][1]["desc"] == "Gộp đơn kho B mã HD100"


def test_gop_theo_ghi_chu_khong_gop_hai_don_tron_ven_khac_ngay(client):
    """Ghi chú "GỘP CÙNG HDx" giữa hai HĐ khác ngày mà HĐ nào cũng có hàng mua lẫn quà riêng (VD đơn sửa .01 hôm sau ghi gộp cùng đơn hôm
    trước đã tặng đủ): không gộp — hàng mua của đơn trước không bị tính lại, quà của đơn sau ở đúng ngày của nó. Cùng ngày thì vẫn gộp;
    HĐ chỉ có quà ghi "Quà của HDx" (HDx hôm trước, chỉ có hàng mua) vẫn gộp."""
    with db.cursor() as con:
        _inv(con, 1, "HD200", "2026-12-15 11:00:00", [("SPA", 10, 1_000_000), ("QUA1", 2, 0)], cid=6)
        _inv(con, 2, "HD201", "2026-12-15 11:04:00", [("SPA", 14, 1_400_000), ("QUB", 24, 0)], cid=6)
        _inv(con, 3, "HD202.01", "2026-12-20 10:38:00", [("SPB", 50, 5_000_000), ("BONG", 10, 0)], cid=6)
        _inv(con, 4, "HD204", "2026-12-18 09:00:00", [("SPA", 6, 600_000)], cid=7)
        _inv(con, 5, "HD203", "2026-12-20 09:00:00", [("QUA1", 3, 0)], cid=7)
        con.execute("UPDATE invoices SET description='GỘP CÙNG HD200' WHERE id IN (2, 3)")
        con.execute("UPDATE invoices SET description='Quà của HD204' WHERE id=5")
    gs = {g["key"]: (g["day"], [i["code"] for i in g["invoices"]], sorted(g["buys"])) for g in gc.load_groups(D, D)}
    assert gs == {"i:HD202": (D, ["HD202.01"], ["SPB"]), "i:HD203": (D, ["HD204", "HD203"], ["SPA"])}
    gs = {g["key"]: (g["day"], [i["code"] for i in g["invoices"]]) for g in gc.load_groups("2026-12-15", D)}
    assert gs == {"i:HD200": ("2026-12-15", ["HD200", "HD201"]), "i:HD202": (D, ["HD202.01"]), "i:HD203": (D, ["HD204", "HD203"])}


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
    assert (q["group"], q["brand"], q["km"], q["km_vn"], q["bad"]) == ("Quà tặng", "Hãng Q", "hang", "HÀNG TẶNG THEO CHƯƠNG TRINH", 1)
    assert (q["km_all"], q["verdict"], q["verdict_vn"], q["verdicts"]) == (["hang"], "over", "Tặng thừa", {"ok": 1, "over": 1})
    b, = s["buys"]
    assert (b["code"], b["qty"], b["invoices"], b["with_gift"], b["programs"]) == ("SPA", 17, 3, 2, ["Mua 3 tặng 1 Túi quà"])


def test_tong_hop_nhan_km_nhieu_tab_va_ket_qua_nang_nhat():
    """Một mã quà khớp tab hãng ở HĐ này, tab độc quyền ở HĐ khác: KM = nhãn gặp nhiều nhất (hoà: theo chương trình trước), km_all đủ cả."""
    rs = rules(R("SPA", "QUA1", 1), R("SPB", "QUA1", 1, src="dq", block="dq:b"))
    gs = [G({"SPB": 2}, {"QUA1": 2}), G({"SPA": 1}, {"QUA1": 1}), G({"SPC": 1}, {"QUA1": 1})]
    res = [gc.check(g, rs) for g in gs]
    assert [r["gifts"][0]["km"] for r in res] == ["dq", "hang", "hang"]     # HĐ không mua hàng nào của quà: KM theo tab có mã quà
    q, = gc.summary(gs, res, {}, [])["gifts"]
    assert (q["km"], q["km_vn"], q["km_all"]) == ("hang", "HÀNG TẶNG THEO CHƯƠNG TRINH", ["hang", "dq"])
    assert (q["verdict"], q["verdict_vn"], q["bad"], q["qty"]) == ("review", "Cần xem", 1, 4)
    gs += [G({"SPB": 1}, {"QUA1": 1}), G({"SPB": 1}, {"QUA1": 1})]
    q, = gc.summary(gs, [gc.check(g, rs) for g in gs], {}, [])["gifts"]
    assert (q["km"], q["km_all"]) == ("dq", ["dq", "hang"])


# ---------------------------------------------------------------------------
# khách đặc biệt + HĐ chỉ có quà (BA 25/12): hàng mang sang VP / sếp tặng khách ghi nhãn riêng, không tính lỗi
# ---------------------------------------------------------------------------
def test_khach_hang_mang_sang_vp_va_sep_tang():
    """HÀNG MANG SANG VP: theo tên khách hoặc mã nhập ở Cài đặt. Khách sếp: *chỉ theo mã khách* ở Cài đặt (không đoán theo tên), chỉ
    "HÀNG TẶNG SẾP YÊU CẦU" khi ghi chú hoá đơn có chữ "tặng" (không phân biệt dấu); không có thì chấm như khách thường. Khách tên bắt đầu
    bằng "Sếp" hay có đuôi tên sale (cách sale đặt tên khách) không phải khách sếp. Tên đều là giả."""
    rs = rules(R("SPA", "QUA1", 3))
    cfg = {"vp": ["kh9003"], "sep": ["kh9004", "kh9005"]}     # mã khách nhập ở Cài đặt (không phân biệt hoa thường)
    for cust, desc, km, lab in (({"code": "KH9001", "name": "HÀNG MANG SANG VP"}, "", "vp", "HÀNG MANG SANG VP"),
                                ({"code": "KH9003", "name": "Khách 3"}, "", "vp", "HÀNG MANG SANG VP"),
                                ({"code": "KH9004", "name": "Khách 4"}, "Sếp gửi TẶNG chị khách trải nghiệm", "sep", "HÀNG TẶNG SẾP YÊU CẦU"),
                                ({"code": "kh9005", "name": "Tài khoản giả"}, "gui tang khach", "sep", "HÀNG TẶNG SẾP YÊU CẦU")):
        g = dict(G({}, {"QUA1": 5, "QUA9": 2}), customer=cust, invoices=[{"code": "HD1", "desc": desc}])
        r = gc.check(g, rs, cfg)
        assert r["verdict"] == "ok" and {x["code"]: (x["km"], x["km_vn"], x["verdict"]) for x in r["gifts"]} == {
            "QUA1": (km, lab, "ok"), "QUA9": (km, lab, "ok")}
        assert "không theo chương trình" in r["gifts"][0]["why"]
    # khách sếp mà ghi chú không có chữ "tặng": như khách thường — KM theo tab có mã quà, HĐ chỉ có quà là Chưa có CT
    r = gc.check(dict(G({}, {"QUA1": 5, "QUA9": 2}), customer={"code": "KH9004"}, invoices=[{"code": "HD2", "desc": "giao trước 10h"}]), rs, cfg)
    assert [(x["code"], x["km"], x["verdict"]) for x in r["gifts"]] == [("QUA1", "hang", "none"), ("QUA9", "none", "none")]
    for c in ({"name": "Sếp Giả Định"}, {"code": "KH9999", "name": "Sếp Giả Định"}, {"name": "Khách sếp lớn"}, {"name": "Chị A - NVA Hãng"},
              {"name": "Sếp"}):
        assert gc.special(c, cfg, "sếp tặng") is None                 # không có mã trong danh sách khách sếp → khách thường
    assert gc.special({"code": "KH9004"}, cfg, "Tặng khách") == "sep" and gc.special({"code": "KH9004"}, cfg, "") is None
    assert gc.special({"code": "KH9004", "name": "Sếp Giả Định"}, {}, "Tặng khách") is None and not hasattr(gc, "BOSS_NAMES")


def test_hd_chi_co_qua_cua_khach_thuong_la_chua_co_chuong_trinh():
    r = gc.check(dict(G({}, {"QUA1": 2}), customer={"code": "KH1", "name": "Khách 1"}), rules(R("SPA", "QUA1", 3)))
    x = r["gifts"][0]
    assert (r["verdict"], x["verdict"], x["km"]) == ("none", "none", "hang") and "HĐ chỉ có quà" in x["why"]


# ---------------------------------------------------------------------------
# KM theo tab, tên hàng KiotViet, mã tương đương, tên gọn như kế toán (26/12)
# ---------------------------------------------------------------------------
def test_km_theo_tab_co_ma_qua_khi_khong_khop_luat():
    """Không khớp luật nào: tab có mã quà ở cột quà → cột hàng mua → hàng độc quyền (thương hiệu KiotViet / tên hãng độc quyền) → chưa có."""
    rs = rules(R("SPA", "QDQ", 3, src="dq", block="dq:x"), R("QBUY", "QX", 1, src="dq", block="dq:x"))
    g = G({"SPZ": 9}, {"QDQ": 1, "QBUY": 1, "QTM": 1, "QDX": 1, "QNO": 1})
    g["gifts"]["QTM"]["brand"] = "ĐỘC QUYỀN MỚI"
    g["gifts"]["QDX"]["name"] = "Túi Dermaxilic Hồng (D)"
    assert {x["code"]: x["km"] for x in gc.check(g, rs)["gifts"]} == {"QDQ": "dq", "QBUY": "dq", "QTM": "dq", "QDX": "dq", "QNO": "none"}


def test_ten_hang_kiotviet_ghi_mua_n_tang_m():
    """Chưa có dòng luật: tên hàng mua trên KiotViet "(Mua 10 tặng 1 SRM Cell)" khớp tên quà → chấm theo đó, KM theo chương trình."""
    g = G({"KCN": 20}, {"SRM": 2, "KHAC": 1})
    g["buys"]["KCN"]["name"] = "Kem Chống Nắng Hãng C (96T/TH)(Mua 10 tặng 1 SRM Cell)"
    g["gifts"]["SRM"]["name"] = "Sữa Rửa Mặt Cell Fusion 150ml (Hàng tặng )"
    x, y = gc.check(g, rules())["gifts"]
    assert (x["verdict"], x["km"], x["max"], [(t["buy"], t["n"], t["m"], t["via"]) for t in x["ties"]]) == ("ok", "hang", 2, [("KCN", 10, 1, "name")])
    assert "theo tên hàng trên KiotViet" in x["why"] and (y["verdict"], y["ties"]) == ("none", [])
    g["gifts"]["SRM"]["qty"] = 3                                   # vượt: chỉ là ghi chú của KiotViet → Cần xem, không kết luận thừa
    assert gc.check(g, rules())["gifts"][0]["verdict"] == "review"
    g["gifts"]["SRM"]["qty"] = 2                                   # có luật cần xem tay cho hàng đã mua: luật đứng trước tên hàng
    x = gc.check(g, rules(R("KCN", "SRM", None, None, state="manual", text="Mua 10 hoặc 20 tặng 1")))["gifts"][0]
    assert (x["verdict"], x["max"], [(t["buy"], t["n"], t["via"]) for t in x["ties"]]) == ("review", 2, [("KCN", 10, "name")])
    assert x["why"] == "luật cần xem tay: Mua 10 hoặc 20 tặng 1 (dòng 5) · tối đa 2 theo tên hàng trên KiotViet (Hàng KCN: mua 10 tặng 1)"


def test_tang_thua_chi_khi_luat_ro_rang_it_hon():
    """1 chai 500ml (luật mua 1 tặng 1) + 1 chai 960ml cùng dòng mà file luật chưa ghi, tặng 2: Cần xem (file luật chưa có …), không
    phải Tặng thừa; HĐ không có hàng cùng dòng → Tặng thừa."""
    rs = rules(R("G500", "CHUN", 1, buy_name="Gội Xả Zenva Màu Đỏ 500ml VAT (30C/TH)"))
    g = G({"G500": 1, "G960": 1}, {"CHUN": 2})
    g["buys"]["G960"]["name"] = "Gội Xả Zenva Màu Đỏ 960ml VAT (20C/TH)"
    x = gc.check(g, rs)["gifts"][0]
    assert (x["verdict"], x["over"], [m["code"] for m in x["missing"]]) == ("review", 0, ["G960"]) and "nếu có thì đủ" in x["why"]
    g["buys"]["G960"]["name"] = "Sữa Tắm Khác 500ml"
    assert V(gc.check(g, rs)) == {"CHUN": ("over", 1, 1)}
    # dầu gội hãng khác cùng màu ("Gội Xả … Màu Đỏ" chỉ chung loại hàng + màu) không phải cùng dòng: vẫn Tặng thừa, không gợi ý sai mã
    for other in ("Gội Xả Rovan Màu Đỏ 960ml VAT", "Gội Xả Rovan Đỏ 500ml MẪU MỚI"):
        g["buys"]["G960"]["name"] = other
        x = gc.check(g, rs)["gifts"][0]
        assert (x["verdict"], x["over"], x["missing"]) == ("over", 1, []), other


def test_ma_tuong_duong_ca_hai_chieu_moi_ngay():
    """Luật ghi mã cũ áp cho mã mới và ngược lại; HĐ ngày 25 mua 10 serum mã mới (luật ghi mã cũ, bông tắm mua 5 tặng 1 → 2) + 5 kem chống
    nắng mã mới (luật ghi mã cũ, mua 5 tặng 1 → 1) = tối đa 3, tặng 3 → Đúng, ghi rõ khớp qua mã cũ."""
    from app import gift_rules as gr
    kw = {"block": "dq:hang x", "src": "dq", "gift_name": "Bông Tắm"}
    rs = rules(R("SROLD", "BONG", 5, **kw), R("KCNOLD", "BONG", 5, **kw), R("KEM", "BONG", 5, **kw))
    pairs = [{"old": "SROLD", "new": "SRNEW"}, {"old": "KCNOLD", "new": "KCNNEW"}]
    g = G({"SRNEW": 10, "KCNNEW": 5}, {"BONG": 3})
    assert gc.check(g, rs)["gifts"][0]["verdict"] == "review"                       # chưa có cặp mã: file luật chưa có mã mới
    x = gc.check(g, gr.with_aliases(rs, pairs))["gifts"][0]
    assert (x["verdict"], x["max"], sorted((a["code"], a["old"]) for a in x["alias"])) == ("ok", 3, [("KCNNEW", "KCNOLD"), ("SRNEW", "SROLD")])
    assert "khớp luật qua mã cũ" in x["why"] and {t["via"] for t in x["ties"]} == {"alias"}
    # chiều ngược: luật đã đổi sang mã mới, HĐ cũ còn mã cũ
    rs2 = rules(R("SRNEW", "BONG", 5, **kw))
    assert gc.check(G({"SROLD": 10}, {"BONG": 2}), gr.with_aliases(rs2, pairs))["gifts"][0]["verdict"] == "ok"
    # mã kia đã có dòng riêng trong luật: giữ dòng đó, không nhân đôi
    both = gr.with_aliases(rules(R("SROLD", "BONG", 5, **kw), R("SRNEW", "BONG", 4, **kw)), pairs)
    assert sorted((r["buy_code"], r["n"]) for r in both["active"]) == [("SRNEW", 4), ("SROLD", 5)]
    assert gr.with_aliases(rs, []) is rs


def test_ten_gon_nhu_ke_toan():
    for kiot, ghi in (("Gội Xả Rosemine Tím 1000ml MẪU MỚI VAT (18C/TH)(Tặng 1 Gói Ủ Tóc 120ml+ Hộp Quà Trong) (D)", "Gội Xả Rosemine Tím 1000ml MẪU MỚI"),
                      ("Gội Xả Weilaiya Truffle Màu Vàng 450ml MẪU MỚI(15C/TH)XVAT (D)", "Gội Xả Weilaiya Truffle Màu Vàng 450ml MẪU MỚI"),
                      ("Test Gội Xả Weilaiya Truffle Màu Vàng XVAT", "Test Gội Xả Weilaiya Truffle Màu Vàng"),
                      ("Kem phục hồi Candid B5 (50ml)XVAT( Mua 2 tặng 1)", "Kem phục hồi Candid B5 (50ml)"),
                      ("Test Gội Xả Gói Gừng Nâu Mẫu Mới(15ml) XVAT (D)", "Test Gội Xả Gói Gừng Nâu Mẫu Mới(15ml)"),
                      ("Kem Dưỡng Goodndoc Trị Mụn Rau Má 50ml(120L/TH) XVAT MÓP", "Kem Dưỡng Goodndoc Trị Mụn Rau Má 50ml"),
                      ("Hộp Quà Trong Rosemine ( 1 Hộp Quà + 1 Thiếp)( Hàng Tặng Gội Xả 1000ml)", "Hộp Quà Trong Rosemine"),
                      ("(Hàng tặng) Túi", "(Hàng tặng) Túi"), ("", "")):
        assert gc.note_name(kiot) == ghi
    assert gc.psim("Serum HA B5 Plus Exosome Hãng X (30/Thùng)", "Serum Exosome HAB5 Plus Hãng X Mẫu Mới 100ml (40H/TH) (D)") == 1.0
    assert gc.psim("Gội Xả Hãng B Màu Đỏ 500ml", "Gội Xả Hãng B Màu Đỏ 960ml") == 0.0             # khác dung tích: hàng khác
    assert gc.pfamily("Gội Xả Zenva Màu Đỏ 500ml", "Gội Xả Zenva Màu Đỏ 960ml")
    assert not gc.pfamily("Gội Xả Rovan Tím 500ml MẪU MỚI", "Gội Xả Zenva Màu Tím 500ml")       # khác hãng: chỉ chung "gội xả tím"
    assert not gc.pfamily("Gội Xả Rovan Truffle Màu Xanh 450ml", "Gội Xả Zenva Màu Xanh 500ml")
