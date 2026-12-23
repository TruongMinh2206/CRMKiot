"""Trợ lý ảo LB: đọc mọi trang (crm_view), cảnh báo chỉ số, bản tin sáng, vòng tra cứu nhiều bước (Claude giả lập, không gọi API thật)."""
import json
from datetime import datetime
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app import ai, ai_brief, ai_view, camnghi, db
from app.main_auth import COOKIE
from conftest import add_user, login


# ---------------------------------------------------------------------------
# Claude giả: trả lần lượt các phản hồi trong kịch bản, ghi lại các yêu cầu đã gửi
class FakeClaude:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.messages = SimpleNamespace(create=self._create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=str)))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        content, stop = step
        return SimpleNamespace(content=content, stop_reason=stop,
                               usage=SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0))


def _tool(i, name, inp):
    return {"type": "tool_use", "id": f"t{i}", "name": name, "input": inp}


def _text(t):
    return {"type": "text", "text": t}


@pytest.fixture()
def fake(monkeypatch):
    holder = {}

    def use(script):
        holder["c"] = FakeClaude(script)
        monkeypatch.setattr(ai, "_client", lambda key: holder["c"])
        return holder["c"]
    db.set_meta("ai_key", "sk-test")
    db.set_meta("ai_model", "claude-opus-5-5")
    ai._NOFB.clear(), ai._NOWEB.clear(), ai._NOEFF.clear()
    return use


def _cookie(c):
    return c.cookies.get(COOKIE)


# ---------------------------------------------------------------------------
# crm_view
def test_doc_trang_crm_bang_phien_nguoi_hoi(admin):
    r = ai_view.run(_cookie(admin), page="tong_quan", params={"from": "2026-12-01", "to": "2026-12-11"})
    assert "error" not in r and "revenue" in r["summary"]


def test_doc_trang_ton_trong_phan_quyen(client):
    add_user("mkt.a", role="mkt", dept="MKT")
    c = login(client, "mkt.a")
    r = ai_view.run(_cookie(c), page="tong_quan")
    assert "403" in r["error"]


def test_tim_va_rut_gon_danh_sach(admin):
    cid = admin.post("/api/care/camps", json={"kind": "engage", "name": "Sự kiện"}).json()["id"]
    links = "\n".join(f"Khách {i} https://www.facebook.com/k/posts/{i}" for i in range(60))
    admin.post(f"/api/care/camps/{cid}/links", json={"links": links})
    r = ai_view.run(_cookie(admin), page="di_tuong_tac", limit=10)
    assert len(r["rows"]) == 11 and r["rows"][-1]["_con_lai"] == 50
    r = ai_view.run(_cookie(admin), page="di_tuong_tac", find="khach 42")
    assert [m["name"] for m in r["rows"]] == ["Khách 42"]


def test_trang_can_id_va_trang_khong_co(admin):
    assert "cần id" in ai_view.run(_cookie(admin), page="ho_so_khach")["error"]
    assert "Không có trang" in ai_view.run(_cookie(admin), page="cai_dat")["error"]


def test_tai_khoan_noi_bo_khong_doc_trang_ban_hang(client):
    add_user("hcns.a", role="hcns", dept="HCNS")
    c = login(client, "hcns.a")
    from app.main_auth import resolve
    u = resolve("hcns.a")
    out = ai._run_one(u, _cookie(c), {"name": "crm_view", "input": {"page": "bang_doanh_so"}}, [])
    assert "không có quyền" in out
    assert "error" not in json.loads(ai._run_one(u, _cookie(c), {"name": "crm_view", "input": {"page": "lich_lam"}}, []))
    pages = ai_view.tool_def(internal=True)["input_schema"]["properties"]["page"]["enum"]
    assert "bang_doanh_so" not in pages and "giao_viec" in pages


# ---------------------------------------------------------------------------
# Vòng hỏi – đáp nhiều bước
def test_tra_song_song_roi_tra_loi(admin, fake):
    c = fake([([_text("Em tra nhé"), _tool(1, "crm_view", {"page": "tong_quan"}), _tool(2, "canh_bao", {})], "tool_use"),
              ([_text("Doanh thu tháng này 0 đ.\n```chart\n{\"type\":\"bar\",\"labels\":[\"A\"],\"datasets\":[{\"data\":[1]}]}\n```")], "end_turn")])
    from app.main_auth import resolve
    text, used, model, tin, tout, ms, actions, cached = ai.ask(resolve(None, env=True), [], "Doanh thu tháng này?", _cookie(admin))
    assert text.startswith("Doanh thu tháng này") and "```chart" in text
    assert [u["tool"] for u in used] == ["crm_view", "canh_bao"]
    sent = c.calls[1]["messages"]
    results = [b for b in sent[-1]["content"] if b["type"] == "tool_result"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]                        # cả hai kết quả trong cùng một lượt
    assert "revenue" in results[0]["content"]
    assert c.calls[0]["output_config"] == {"effort": "high"}
    assert c.calls[0]["cache_control"] == {"type": "ephemeral"}                       # lưu đệm cả phần hội thoại đã gửi
    assert any(t.get("name") == "web_search" for t in c.calls[0]["tools"])           # thị trường: có tìm kiếm Internet
    assert tin == 200 and tout == 40


def test_nho_hoi_thoai(admin, fake):
    c = fake([([_text("Tháng trước là 5 đ")], "end_turn")])
    hist = [{"role": "user", "text": "Doanh thu tháng này?"}, {"role": "assistant", "text": "Tháng này 10 đ"}] * 8
    from app.main_auth import resolve
    ai.ask(resolve(None, env=True), hist, "còn tháng trước?", _cookie(admin))
    msgs = c.calls[0]["messages"]
    assert len(msgs) == 17 and msgs[-1]["content"] == "còn tháng trước?"


def test_tim_kiem_internet_tam_dung_roi_lam_tiep(admin, fake):
    c = fake([([{"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "thị trường mỹ phẩm VN"}}], "pause_turn"),
              ([_text("Thị trường tăng 10% [Nguồn](https://example.com)")], "end_turn")])
    from app.main_auth import resolve
    text, used, *_ = ai.ask(resolve(None, env=True), [], "Thị trường mỹ phẩm VN năm nay?", _cookie(admin))
    assert "Nguồn" in text and used[0]["tool"] == "web_search"
    assert c.calls[1]["messages"][-1]["role"] == "assistant"                          # gửi lại lượt đang dở


def test_model_khong_nhan_fallbacks_thi_bo_di(admin, fake):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.BadRequestError("fallbacks: not supported for this model", response=httpx2.Response(400, request=req), body=None)
    c = fake([err, ([_text("Xong")], "end_turn")])
    from app.main_auth import resolve
    text, *_ = ai.ask(resolve(None, env=True), [], "Chào", _cookie(admin))
    assert text == "Xong" and "claude-opus-5-5" in ai._NOFB and len(c.calls) == 2


def test_bi_tu_choi(admin, fake):
    fake([([], "refusal")])
    from app.main_auth import resolve
    text, *_ = ai.ask(resolve(None, env=True), [], "…", _cookie(admin))
    assert "không trả lời được" in text


# ---------------------------------------------------------------------------
# Cảnh báo chỉ số
def test_canh_bao_cham_chi_tieu_va_viec_qua_han(admin, monkeypatch):
    board = {"rows": [{"total": 10e6, "target": 100e6}],
             "teams": [{"team": "Team A", "total": 10e6, "target": 100e6, "pct": 10.0, "growth": -40.0, "prev": 30e6}]}
    monkeypatch.setattr(ai_brief.reports, "sales_board", lambda *a, **k: board)
    with db.cursor() as con:
        con.execute("""INSERT INTO work_items(code,dept,title,assignee,status,due_at) VALUES('V1','MKT','Đăng bài','x','doing','2026-12-01T17:00')""")
    from app.main_auth import resolve
    keys = {a["key"]: a for a in ai_brief.metric_alerts(resolve(None, env=True))}
    assert keys["pace_all"]["level"] == "bad" and "10%" in keys["pace_all"]["note"]       # ngày 11/31 phải ~35%
    assert "Team A 10%" in keys["pace_team"]["note"] and "Team A -40%" in keys["team_drop"]["note"]
    assert keys["work_overdue"]["n"] == 1
    r = admin.get("/api/ai/alerts")
    assert r.status_code == 200 and any(a["key"] == "work_overdue" for a in r.json())


# ---------------------------------------------------------------------------
# Bản tin sáng
def test_ban_tin_sang_khong_co_khoa_van_tao_duoc(client, clock):
    add_user("bgd.a", role="bgd", dept="BGD", display_name="Sếp A")
    clock.set(datetime(2026, 12, 11, 7, 0))
    assert ai_brief.tick() == 0                                       # chưa tới 8h
    clock.set(datetime(2026, 12, 11, 8, 5))
    assert ai_brief.tick() == 1 and ai_brief.tick() == 0              # mỗi ngày một lần
    b = db.one("SELECT * FROM ai_brief WHERE username='bgd.a'")
    assert b["d"] == "2026-12-11" and b["text"].startswith("Bản tin sáng Thứ 6 11/12/2026")


def test_ban_tin_viet_bang_claude_va_gui_zalo(client, clock, fake, monkeypatch):
    add_user("bgd.a", role="bgd", dept="BGD")
    fake([([_text("Chào anh, **hôm nay** có 2 việc cần làm")], "end_turn")])
    sent = []
    monkeypatch.setattr(camnghi, "_zalo", lambda tok, m, d=None: sent.append((m, d)) or {"ok": True})
    db.set_meta("cn_token", "tok-test")
    ai_brief.zalo_register("chat-1", "Sếp A")
    clock.set(datetime(2026, 12, 11, 8, 30))
    ai_brief.tick()
    ai_brief.tick()
    assert sent == [("sendMessage", {"chat_id": "chat-1", "text": "Chào anh, hôm nay có 2 việc cần làm"})]     # bỏ định dạng, gửi 1 lần


def test_dang_ky_ban_tin_qua_zalo(client, monkeypatch):
    sent = []
    monkeypatch.setattr(camnghi, "_zalo", lambda tok, m, d=None: sent.append(d) or {"ok": True})
    db.set_meta("cn_token", "tok-test")
    msg = {"from": {"id": "u9", "display_name": "Sếp B"}, "chat": {"id": "u9", "chat_type": "PRIVATE"}, "text": "Bản tin"}
    assert camnghi.take(msg) == "brief"
    assert ai_brief.zalo_chats()[0]["chat_id"] == "u9" and "Đã đăng ký" in sent[0]["text"]
    assert camnghi.take(msg) == "brief" and len(ai_brief.zalo_chats()) == 1


def test_tao_ban_tin_ngay_qua_api(client):
    add_user("bgd.a", role="bgd", dept="BGD")
    add_user("sale.a", sale_name="Sales A")
    db.set_meta("ai_users", json.dumps(["bgd.a", "sale.a"]))
    r = login(client, "bgd.a").post("/api/ai/brief", json={})
    assert r.status_code == 200 and r.json()["item"]["text"]
    assert login(client, "sale.a").post("/api/ai/brief", json={}).status_code == 403   # không phải người nhận bản tin
    assert login(client, "bgd.a").get("/api/ai/brief").json()["recipient"] is True


def _fake_page(monkeypatch, data):
    async def get(path, params, cookie):
        return SimpleNamespace(status_code=200, json=lambda: data, text="")
    monkeypatch.setattr(ai_view, "_get", get)


def test_trang_dai_tu_lay_vua_ngan_sach_va_chon_cot(monkeypatch):
    """Như trang Thưởng chiến dịch thật: 95 nhóm khách, mỗi nhóm vài chương trình, nhiều cột."""
    groups = [{"grp": f"Khách {i}", "owner": "Sales A", "note": "x" * 300,
               "rows": [{"program": p, "qty": i * 10, "need": 6600, "pct": i, "detail": "y" * 200} for p in ("krlab", "nghe", "eundan")]}
              for i in range(95)]
    _fake_page(monkeypatch, {"groups": groups, "totals": {"tickets": 3}})
    r = ai_view.run("c", page="thuong_chien_dich")
    assert len(json.dumps(r, ensure_ascii=False)) <= ai_view.BUDGET and r["groups"][-1]["_con_lai"] > 0     # tự rút cho vừa
    r = ai_view.run("c", page="thuong_chien_dich", fields=["grp", "program", "pct"])
    assert len(r["groups"]) == 95 and "_con_lai" not in r["groups"][-1]                                      # chọn cột → đủ 95 khách
    assert r["groups"][0] == {"grp": "Khách 0", "rows": [{"program": "krlab", "pct": 0}, {"program": "nghe", "pct": 0}, {"program": "eundan", "pct": 0}]}


def test_tro_ly_dung_dung_quyen_cua_nguoi_hoi(client):
    """Trợ lý chỉ có công cụ ứng với trang / phạm vi người hỏi được xem: HCNS không có số bán hàng, kho chỉ hàng hoá,
    sale / trưởng nhóm không có số toàn công ty và SQL tự do; kế toán / BGĐ có đủ."""
    from app import ai
    from app.main_auth import _ALL
    U = lambda role, pages, scope, perms=(): {"role": role, "pages": list(pages), "scope": scope, "perms": list(perms)}  # noqa: E731
    names = lambda u: {d["name"] for d in ai._tool_defs(u, "claude-haiku-4-5")}                                       # noqa: E731
    hcns = names(U("hcns", ["events"], "all", ["export"]))
    assert not hcns & {"sql_query", "sales_board", "revenue_summary", "debts", "customer", "top_customers", "products"}
    assert {"crm_view", "work_tasks"} <= hcns
    kho = names(U("kho", ["events", "products", "journey"], "all", ["export"]))
    assert {"products", "exclusive"} <= kho and not kho & {"sql_query", "sales_board", "revenue_summary", "debts", "add_lead", "create_customer_task"}
    sale = names(U("sale", _ALL, "own", ["export"]))
    assert "crm_view" in sale and not sale & {"sql_query", "sales_board", "revenue_summary", "customers_by_sale", "debts", "top_customers"}
    lead = names(U("lead", _ALL, "team", ["event_edit", "export"]))
    assert not lead & {"sql_query", "sales_board"}
    kt = names(U("accountant", _ALL, "all", ["manage", "export"]))
    assert {"sql_query", "sales_board", "debts", "customer"} <= kt
    # mô hình cố gọi công cụ không được cấp thì bị chặn
    assert "quyền" in ai._run_one(U("sale", _ALL, "own"), "", {"name": "sales_board", "input": {}}, [])


# ---------------------------------------------------------------------------
# Mọi người dùng được trợ lý, nhưng chủ đề ngoài quyền bị chặn ngay ở máy chủ (không gửi Claude)
def test_moi_nguoi_dung_duoc_va_chan_theo_tu_khoa(client, fake):
    c = fake([([_text("Việc của bạn hôm nay: 2 việc.")], "end_turn")])
    add_user("hcns.b", role="hcns", dept="HCNS")
    add_user("kho.c", role="kho", dept="KHO")
    add_user("sale.d", role="sale", dept="SALE", sale_name="Sale D")
    db.set_meta("ai_users", json.dumps(["*"]))
    k = login(client, "kho.c")
    assert k.get("/api/ai").json()["allowed"] is True
    r = k.post("/api/ai/ask", json={"q": "Doanh số tháng này của công ty bao nhiêu?"}).json()
    assert r["blocked"] and "doanh số" in r["answer"] and c.calls == []               # chặn, không gọi Claude
    r = k.post("/api/ai/ask", json={"q": "Bảng lương tháng 11 của phòng kho?"}).json()
    assert r["blocked"] and "lương" in r["answer"]
    r = k.post("/api/ai/ask", json={"q": "Hôm nay tôi có việc gì?"}).json()
    assert not r.get("blocked") and len(c.calls) == 1                                  # việc của mình: hỏi bình thường
    s = login(client, "sale.d")
    assert ai.guard(__import__("app.main_auth", fromlist=["resolve"]).resolve("sale.d"), "doanh số của tôi tháng này") is None
    assert s.post("/api/ai/ask", json={"q": "Sổ quỹ hôm nay thu chi bao nhiêu?"}).json()["blocked"]
    from app.main_auth import resolve
    assert ai.guard(resolve("hcns.b"), "bảng lương tháng này") is None                # HCNS hỏi lương được
    assert ai.guard(resolve("kho.c"), "chất lượng hàng ở kho B") is None              # "chất lượng" không phải "lương"
    db.set_meta("ai_block", "giá nhập")
    assert "giá nhập" in ai.guard(resolve("sale.d"), "Giá nhập kem Dermaxilic là bao nhiêu?")
