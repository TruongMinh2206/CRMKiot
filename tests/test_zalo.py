"""Zalo sale (app/zalo.py): máy Zalo giả (httpx MockTransport đúng hợp đồng /api/public/lb), khoá đọc / gửi, kéo số + con trỏ, lượt khách
theo phút làm việc (ca, nghỉ trưa, ngoài giờ, ngày lễ / nghỉ, nick mất kết nối, miễn), to-do ⚡ tự điền, KPI Trả lời KH từ 01/2027, quyền xem tin,
quét QR, đăng bài vào nhóm Zalo (bản thử chặn, giới hạn lượt, kết quả từng nhóm), menu Mạng xã hội, tab Tin nhắn lọc theo loại hội thoại /
thẻ phân loại Zalo (bộ nhớ đệm thẻ, máy Zalo bản cũ), ba bộ thẻ ở ⚙: nội bộ "không tính", nhóm khách theo dõi trả lời (khách = thành viên không
phải nick công ty), nhóm cộng đồng (to-do = số nhóm khác nhau); tab Nhóm to-do đã bỏ. Tên giả, dữ liệu giả, không gọi mạng."""
import base64
import json
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app import ai_view, backup, config, dangbai, db, todo, zalo
from conftest import add_person, add_user, login

VN = timezone(timedelta(hours=7))
READ, SEND = "doc-" + "r" * 20, "gui-" + "s" * 20
SRC = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text(encoding="utf-8")


def U(s):
    """Giờ Việt Nam → ISO-8601 UTC có mili giây (như máy Zalo trả)."""
    return datetime.fromisoformat(s).replace(tzinfo=VN).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "250Z"


def T(s):
    return datetime.fromisoformat(s)


class Engine:
    """Máy Zalo giả theo hợp đồng: GET chỉ nhận khoá đọc, POST chỉ nhận khoá gửi; /messages sắp theo (sentAt, id), con trỏ ổn định."""

    def __init__(self):
        self.read, self.send = READ, SEND
        self.accounts, self.status, self.msgs, self.friends, self.groups = [], [], [], [], {}
        self.calls, self.posted, self.fail_groups = [], [], set()
        self.qr_status, self.qr_image = "qr_ready", "data:image/png;base64," + base64.b64encode(b"qr").decode()
        self.qr_extra = {}                       # accountId / scannedName / error / otherName của phiên QR
        self.always_next = False
        self.post_reply = None                   # (mã HTTP, JSON) giả lập máy Zalo từ chối / bận; "timeout" = chờ quá giờ
        self.refs = {}                           # externalRef → kết quả (máy Zalo chống đăng trùng)
        self.labels = {}                         # accountId → [{labelId, name, color, emoji, threads}] (thẻ phân loại Zalo của nick)
        self.label_api = True                    # False = máy Zalo bản cũ: chưa có /labels, /conversations không có labelIds
        self.conv_label_ids = True               # False = /conversations chưa gửi labelIds (CRM so mã hội thoại với threads của thẻ)
        self.honor_thread = True                 # False = máy Zalo cũ bỏ qua threadType của /conversations
        self.unread = {}                         # conversationId → số tin chưa đọc (mặc định 1)
        self.version = "3.3.4-lb.5"              # /health: từ 3.3.4-lb.4 hiểu groupSelfOnly&fullGroupIds, từ lb.5 /labels có groups
        self.label_groups = True                 # False = /labels chưa gửi groups (máy Zalo 3.3.4-lb.4)

    def msg(self, mid, acc, conv, sender, at, via="user", ctype="text", thread="user", name=None, ext=None, content="Nội dung riêng tư",
            cap=None, deleted=False, uid=None):
        """cap = lúc máy Zalo LƯU tin (giờ VN); mặc định max(giờ gửi, bây giờ) — tin thêm sau một lượt lấy số là tin lưu sau lượt đó.
        uid = senderUid (mặc định: nick → uid-<nick>, khách → kh-<hội thoại>); uid="" = máy Zalo bản cũ không gửi senderUid."""
        now = U(zalo._now().isoformat(timespec="minutes"))
        su = (f"uid-{acc}" if sender == "self" else f"kh-{conv}") if uid is None else uid
        self.msgs.append({"id": mid, "accountId": acc, "conversationId": conv, "threadType": thread, "externalThreadId": ext or f"uid-{conv}",
                          "contactId": f"ct-{conv}" if thread == "user" else None, "contactName": (name or f"Khách {conv}") if thread == "user" else None,
                          "contactPhone": "0911222333" if thread == "user" else None, "groupName": (name or f"Nhóm {conv}") if thread == "group" else None,
                          "senderType": sender, "sentVia": via, "contentType": ctype, "sentAt": U(at), "isDeleted": deleted, "isBackfill": False,
                          "capturedAt": U(cap) if cap else max(U(at), now), "content": content, **({"senderUid": su} if su else {})})

    @staticmethod
    def _cur(m):
        return base64.urlsafe_b64encode(json.dumps([m["sentAt"], m["id"]]).encode()).decode()

    def __call__(self, req):
        p, q, key = req.url.path, dict(req.url.params), req.headers.get("x-api-key")
        assert p.startswith("/api/public/lb/")
        p = p[len("/api/public/lb"):]
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.method, p, q, body))
        if key != (self.read if req.method == "GET" else self.send):
            return httpx.Response(401, json={"error": "Sai khoá"})
        if req.method == "GET" and p == "/accounts":
            return httpx.Response(200, json=self.accounts)
        if p == "/status-log":
            return httpx.Response(200, json=self.status)
        if p == "/friends":
            return httpx.Response(200, json=[f for f in self.friends if q["from"] <= f["becameFriendAt"] <= q["to"]])
        if p == "/messages":
            L = sorted((m for m in self.msgs if q.get("from", "") <= m["sentAt"] <= q.get("to", "9")
                        and (not q.get("capturedAfter") or m["capturedAt"] > q["capturedAfter"])
                        and (not q.get("accountId") or m["accountId"] == q["accountId"]) and (not q.get("threadType") or m["threadType"] == q["threadType"])
                        and (q.get("groupSelfOnly") != "1" or m["threadType"] == "user" or m["senderType"] == "self"
                             or m["externalThreadId"] in (q.get("fullGroupIds") or "").split(","))),
                       key=lambda m: (m["sentAt"], m["id"]))
            if q.get("after"):
                a = json.loads(base64.urlsafe_b64decode(q["after"]))
                L = [m for m in L if (m["sentAt"], m["id"]) > tuple(a)]
            lim = int(q.get("limit") or 1000)
            page = L[:lim]
            nxt = self._cur(page[-1]) if page and (len(L) > lim or self.always_next) else None
            keep = q.get("withContent") == "1"
            return httpx.Response(200, json={"items": [{k: v for k, v in m.items() if k != "content" or keep} for m in page], "next": nxt})
        if p == "/conversations":
            seen = {}
            for m in sorted(self.msgs, key=lambda m: m["sentAt"]):
                same = not self.honor_thread or not q.get("threadType") or m["threadType"] == q["threadType"]
                if m["accountId"] == q["accountId"] and q.get("from", "") <= m["sentAt"] < q.get("to", "9") and same:
                    c = {"conversationId": m["conversationId"], "accountId": m["accountId"], "threadType": m["threadType"], "externalThreadId": m["externalThreadId"],
                         "contactName": m["contactName"], "contactPhone": m["contactPhone"], "groupName": m["groupName"], "lastMessageAt": m["sentAt"],
                         "unread": self.unread.get(m["conversationId"], 1)}
                    if self.label_api and self.conv_label_ids:
                        c["labelIds"] = [lb["labelId"] for lb in self.labels.get(m["accountId"], []) if m["externalThreadId"] in lb["threads"]]
                    seen[m["conversationId"]] = c
            L = sorted(seen.values(), key=lambda c: c["lastMessageAt"], reverse=True)
            return httpx.Response(200, json=L[:int(q.get("limit") or 100)])
        if p == "/labels" and self.label_api:
            if q.get("accountId") not in {a["id"] for a in self.accounts}:
                return httpx.Response(404, json={"error": "account_not_found"})
            grp = {m["externalThreadId"] for m in self.msgs if m["accountId"] == q["accountId"] and m["threadType"] == "group"}
            return httpx.Response(200, json=[{**lb, "count": len(lb["threads"]),
                                              **({"groups": [t for t in lb["threads"] if t in grp]} if self.label_groups else {})}
                                             for lb in self.labels.get(q["accountId"], [])])
        m = re.fullmatch(r"/conversations/([^/]+)/messages", p)
        if m:
            return httpx.Response(200, json=[{"id": x["id"], "senderType": x["senderType"], "senderName": x["contactName"] or "", "contentType": x["contentType"],
                                              "content": x["content"], "sentAt": x["sentAt"], "attachments": [{"type": "image", "url": "https://zalo.cdn/a.jpg", "name": "a.jpg"},
                                                                                                             {"type": "file", "url": "javascript:alert(1)", "name": "x"}]}
                                             for x in self.msgs if x["conversationId"] == m.group(1)])
        if p == "/health":
            return httpx.Response(200, json={"ok": True, "version": self.version, "monitorOnly": True, "groupPostEnabled": True,
                                             "accounts": {"total": len(self.accounts), "connected": len(self.accounts)}})
        if p == "/groups":
            ids = set(q["groupIds"].split(",")) if q.get("groupIds") else None
            at = U(zalo._now().isoformat(timespec="minutes")) if q.get("refresh") == "1" else None
            return httpx.Response(200, json=[{**g, "countAt": at} for g in self.groups.get(q["accountId"], []) if ids is None or g["groupId"] in ids])
        if req.method == "POST" and p == "/accounts/qr":
            return httpx.Response(202, json={"accountId": body.get("accountId") or "acc-moi"})
        m = re.fullmatch(r"/accounts/([^/]+)/qr", p)
        if m:
            return httpx.Response(200, json={"accountId": m.group(1), "status": self.qr_status, "qrImage": self.qr_image,
                                             "expiresAt": U("2027-01-05T10:05"), "scannedName": None, "error": None, **self.qr_extra})
        if req.method == "POST" and p == "/groups/post":
            self.posted.append(body)
            ref = body.get("externalRef")
            if ref and ref in self.refs:
                return httpx.Response(409, json={"error": "duplicate", "status": "ok", "results": self.refs[ref]})
            if self.post_reply == "timeout":
                self.refs[ref] = [{"groupId": g, "ok": True, "error": None} for g in body["groupIds"]]     # máy Zalo đã đăng, CRM chờ quá giờ
                raise httpx.ReadTimeout("chờ quá giờ", request=req)
            if self.post_reply:
                return httpx.Response(self.post_reply[0], json=self.post_reply[1])
            res = [{"groupId": g, "ok": g not in self.fail_groups, "error": "Nhóm khoá đăng bài" if g in self.fail_groups else None} for g in body["groupIds"]]
            if ref:
                self.refs[ref] = res
            return httpx.Response(200, json={"results": res})
        return httpx.Response(404, json={"error": "không có"})


def _people():
    add_user("sale.a", role="sale", dept="SALE", sale_name="Sale A")
    add_user("sale.b", role="sale", dept="SALE", sale_name="Sale B")
    add_user("sale.c", role="sale", dept="SALE", sale_name="Sale C")
    add_user("lead.t", role="lead", dept="SALE", sale_name="Leader T")
    add_user("ketoan", role="accountant", dept="KT", sale_name=None, display_name="Kế toán A")
    add_user("mkt.a", role="mkt", dept="MKT")
    with db.cursor() as con:
        con.execute("INSERT INTO teams(sale,team,position) VALUES('Sale A','Team T',1),('Sale B','Team T',1),('Leader T','Team T',1),('Sale C','Team U',2)")


def _acc(aid, name, username="", uid="", status="connected"):
    with db.cursor() as con:
        con.execute("INSERT OR REPLACE INTO zl_accounts(account_id,name,zalo_uid,status,username,active) VALUES(?,?,?,?,?,1)", (aid, name, uid, status, username))


@pytest.fixture()
def eng(client, monkeypatch, clock):
    e = Engine()
    monkeypatch.setattr(zalo, "_http", lambda timeout=30: httpx.Client(transport=httpx.MockTransport(e), timeout=timeout))
    db.set_meta("zl_read_key", READ)
    db.set_meta("zl_send_key", SEND)
    _people()
    for aid, nm, un in (("acc-a", "Zalo A", "sale.a"), ("acc-b", "Zalo B", "sale.b"), ("acc-c", "Zalo C", "sale.c"), ("acc-x", "Zalo X", "")):
        e.accounts.append({"id": aid, "name": nm, "phone": "", "zaloUid": f"uid-{aid}", "status": "connected", "lastConnectedAt": U("2027-01-01T07:00")})
        e.status.append({"accountId": aid, "status": "connected", "startedAt": U("2027-01-01T07:00"), "endedAt": None, "reason": ""})
        _acc(aid, nm, un, f"uid-{aid}")
    return e


# ---------------------------------------------------------------------------
# Giờ làm việc, lượt khách
# ---------------------------------------------------------------------------
def test_gio_lam_viec_ca_nghi_trua_le_nghi(client):
    add_user("sale.a", role="sale", dept="SALE", sale_name="Sale A")
    pid = add_person("Sale A", "sale.a", dept="SALE")
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-06','Ngày nghỉ giả')")
        con.execute("INSERT INTO ts_reg(person_id,d,code) VALUES(?,?,?),(?,?,?)", (pid, "2027-01-07", "S", pid, "2027-01-08", "P"))
    H = zalo.Hours(zalo.cfg(), date(2027, 1, 1), date(2027, 1, 31), ["sale.a", ""])
    sang, chieu = (T("2027-01-05T08:00"), T("2027-01-05T12:00")), (T("2027-01-05T13:30"), T("2027-01-05T17:30"))
    assert H.day("sale.a", date(2027, 1, 5)) == [sang, chieu]                       # ca Bảng công 08:00–17:30, trừ nghỉ trưa 12:00–13:30
    assert H.day("sale.a", date(2027, 1, 6)) == [] and H.day("", date(2027, 1, 6)) == []     # ngày lễ
    assert H.day("sale.a", date(2027, 1, 7)) == [(T("2027-01-07T08:00"), T("2027-01-07T12:00"))]   # S: làm sáng, nghỉ chiều
    assert H.day("sale.a", date(2027, 1, 8)) == [] and H.day("sale.a", date(2027, 1, 10)) == []    # nghỉ phép, Chủ nhật
    assert H.minutes("sale.a", T("2027-01-05T11:50"), T("2027-01-05T13:40")) == 20                 # qua giờ nghỉ trưa
    assert H.due("sale.a", T("2027-01-05T17:20"), 30) == T("2027-01-07T08:20")      # 10 phút cuối ca + 20 phút sáng ngày làm kế tiếp
    assert H.start("sale.a", T("2027-01-05T20:00")) == T("2027-01-07T08:00")        # nhắn ngoài giờ: tính từ đầu ca kế tiếp
    assert H.due("sale.a", T("2027-01-07T11:50"), 30) == T("2027-01-09T08:20")      # chiều 07 nghỉ, 08 nghỉ phép
    assert len(H.day("", date(2027, 1, 9))) == 2                                     # chưa nối Bảng công: giờ cố định T2–T7
    db.set_meta("zl_cfg", json.dumps({"lunch": "", "hours_src": "fixed", "hours": "09:00-18:00", "workdays": "12345"}))
    H2 = zalo.Hours(zalo.cfg(), date(2027, 1, 1), date(2027, 1, 31), ["sale.a"])
    assert H2.day("sale.a", date(2027, 1, 5)) == [(T("2027-01-05T09:00"), T("2027-01-05T18:00"))] and H2.day("sale.a", date(2027, 1, 9)) == []


def test_lich_ket_noi_va_khoang_mat_ket_noi():
    now = T("2027-01-05T18:00")
    rows = [{"status": "connected", "started": "2027-01-05T08:00:00", "ended": "2027-01-05T10:00:00"},
            {"status": "disconnected", "started": "2027-01-05T10:00:00", "ended": "2027-01-05T10:30:00"},
            {"status": "connected", "started": "2027-01-05T11:00:00", "ended": None}]
    off = zalo.offline_spans(rows, now)
    assert off[0][1] == T("2027-01-05T08:00") and off[1:] == [(T("2027-01-05T10:00"), T("2027-01-05T11:00"))]   # trước lần kết nối đầu + mất kết nối + khe trống
    assert zalo.offline_spans([], now, "connected") == [] and zalo.offline_spans([], now, "disconnected")[0][1] == now


def test_luot_khach_tinh_theo_phut_lam_viec(client, clock):
    _people()
    add_person("Sale A", "sale.a", dept="SALE")
    _acc("acc-a", "Zalo A", "sale.a", "uid-a")
    _acc("acc-b", "Zalo B", "sale.b", "uid-b")
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-06','Ngày nghỉ giả')")
        con.execute("INSERT INTO zl_status(account_id,status,started,ended) VALUES('acc-a','connected','2027-01-01T07:00:00',NULL),"
                    "('acc-a','disconnected','2027-01-05T14:00:00','2027-01-05T15:00:00')")
    n = [0]

    def m(conv, sender, at, via="user", ctype="text", thread="user", ext="", deleted=0):
        n[0] += 1
        with db.cursor() as con:
            con.execute("INSERT INTO zl_msgs(id,account_id,conv_id,thread,ext_id,sender,via,ctype,at,deleted) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (f"m{n[0]}", "acc-a", conv, thread, ext or f"ext-{conv}", sender, via, ctype, at + ":00", deleted))
            con.execute("INSERT OR IGNORE INTO zl_convs(conv_id,account_id,thread,ext_id,name) VALUES(?,?,?,?,?)", (conv, "acc-a", thread, ext or f"ext-{conv}", f"Khách {conv}"))
    m("c1", "contact", "2027-01-05T09:00"), m("c1", "contact", "2027-01-05T09:05"), m("c1", "self", "2027-01-05T09:20")      # 20′ đúng hạn
    m("c2", "contact", "2027-01-05T11:50"), m("c2", "self", "2027-01-05T13:40")                                             # qua nghỉ trưa: 20′
    m("c3", "contact", "2027-01-05T10:00"), m("c3", "self", "2027-01-05T10:05", via="automation"), m("c3", "self", "2027-01-05T10:45")   # tin tự động không tính
    m("c4", "contact", "2027-01-05T17:20"), m("c4", "self", "2027-01-07T08:25")                                             # 10′ + (06 lễ) 25′ = 35′ chậm
    m("c5", "contact", "2027-01-05T20:00"), m("c5", "self", "2027-01-07T08:20")                                             # ngoài giờ: tính từ 07 08:00
    m("c6", "contact", "2027-01-05T14:10")                                                                                  # nick mất kết nối lúc khách chờ
    m("c7", "contact", "2027-01-05T09:30", ctype="sticker")                                                                 # sticker: không cần trả lời
    m("c8", "contact", "2027-01-05T09:00", ext="uid-b")                                                                     # nick công ty khác: nội bộ
    m("c9", "contact", "2027-01-07T08:50")                                                                                  # chưa tới hạn
    m("c10", "contact", "2027-01-05T15:30")                                                                                 # quá hạn, chưa trả lời
    m("c11", "contact", "2027-01-05T09:40", deleted=1)                                                                      # khách thu hồi
    for at in ("09:00", "09:10", "10:00"):
        m("g1", "self", f"2027-01-05T{at}", thread="group")                                                                 # một nhóm (nhắn 3 lần)
    with db.cursor() as con:
        con.execute("INSERT INTO zl_friends(account_id,contact_id,name,at) VALUES('acc-a','f1','Bạn 1','2027-01-05T10:00:00'),('acc-a','f2','Bạn 2','2027-01-05T16:00:00')")
    now = T("2027-01-07T09:00")
    clock.set(now)
    zalo.recompute(now, date(2027, 1, 5))
    st = {r["conv_id"]: r for r in db.rows("SELECT * FROM zl_turns")}
    assert {k: (v["state"], v["wmin"], v["d"]) for k, v in st.items()} == {
        "c1": ("ontime", 20, "2027-01-05"), "c2": ("ontime", 20, "2027-01-05"), "c3": ("slow", 45, "2027-01-05"), "c4": ("slow", 35, "2027-01-05"),
        "c5": ("ontime", 20, "2027-01-07"), "c6": ("nodata", 200 + 60, "2027-01-05"), "c9": ("wait", 10, "2027-01-07"), "c10": ("slow", 120 + 60, "2027-01-05")}
    assert st["c10"]["out_at"] is None and st["c10"]["due_at"] == "2027-01-05T16:00:00" and st["c1"]["in_at"] == "2027-01-05T09:00:00"
    d5 = db.one("SELECT * FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-a'")
    assert (d5["sale"], d5["greet"], d5["cgroups"], d5["friends"], d5["ontime"], d5["slow"], d5["nodata"], d5["wait"], d5["offline_min"]) == \
        ("Sale A", 3, 1, 2, 2, 3, 1, 0, 60)                                                     # nick chưa có thẻ: nhóm chưa gắn thẻ là nhóm cộng đồng
    d7 = db.one("SELECT * FROM zl_daily WHERE d='2027-01-07' AND account_id='acc-a'")
    assert (d7["ontime"], d7["wait"], d7["greet"]) == (1, 1, 2)
    # miễn một lượt: quản lý / trưởng nhóm cùng team, có lý do; sale không tự miễn
    tid = st["c3"]["id"]
    assert login(client, "sale.a").post("/api/zalo/exempt", json={"id": tid, "note": "x"}).status_code == 403
    lead = login(client, "lead.t")
    assert lead.post("/api/zalo/exempt", json={"id": tid}).status_code == 400
    assert lead.post("/api/zalo/exempt", json={"id": tid, "note": "Khách chỉ nhắn cảm ơn"}).status_code == 200
    d5 = db.one("SELECT * FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-a'")
    assert (d5["slow"], d5["exempt"]) == (2, 1)
    zalo.recompute(now, date(2027, 1, 5))                                                       # tính lại không mất lượt miễn
    assert db.one("SELECT exempt, exempt_note FROM zl_turns WHERE id=?", (tid,)) == {"exempt": 1, "exempt_note": "Khách chỉ nhắn cảm ơn"}
    assert zalo.reply_days(["Sale A"], ["2027-01-05", "2027-01-06", "2027-01-07"]) == {("Sale A", "2027-01-05"): (2, 4), ("Sale A", "2027-01-06"): (0, 0),
                                                                                    ("Sale A", "2027-01-07"): (1, 1)}


# ---------------------------------------------------------------------------
# Kéo số từ máy Zalo, khoá, con trỏ
# ---------------------------------------------------------------------------
def test_khoa_va_cai_dat(eng, client, admin):
    r = admin.get("/api/zalo/setup").json()
    assert r["has_read"] and r["has_send"] and READ not in json.dumps(r) and SEND not in json.dumps(r)
    assert admin.post("/api/zalo/setup", json={"read_key": "ngắn"}).status_code == 400
    assert admin.post("/api/zalo/setup", json={"base_url": "http://zl-engine:3000/duong-dan"}).status_code == 400
    assert admin.post("/api/zalo/setup", json={"cfg": {"lunch": "trưa"}}).status_code == 400
    assert admin.post("/api/zalo/setup", json={"base_url": "http://zl-engine:3000", "cfg": {"threshold": 20, "kpi_from": "2026-11"}}).status_code == 200
    c = zalo.cfg()
    assert c["threshold"] == 20 and c["kpi_from"] == "2027-01"                                 # không bao giờ áp từ tháng 12/2026 trở về trước
    assert db.get_meta("zl_read_key") == READ                                                   # để trống = giữ khoá cũ
    assert admin.post("/api/zalo/setup", json={"read_key": "k" * 20}).status_code == 400                # máy Zalo cần khoá ≥ 24 ký tự
    kt = login(client, "ketoan")
    assert kt.get("/api/zalo/setup").status_code == 403 and kt.get("/api/zalo").status_code == 403         # kế toán: không có trang Zalo sale
    assert login(client, "admin", "admin-test").get("/api/zalo/setup").json()["health"]["version"] == "3.3.4-lb.5"
    assert login(client, "sale.a").get("/api/zalo/setup").status_code == 403
    assert login(client, "mkt.a").get("/api/zalo").status_code == 403                           # Marketing không có trang Zalo sale
    eng.read = "khoa-khac-" + "z" * 10                                                          # máy Zalo đổi khoá: báo lỗi rõ, ghi trạng thái
    r = login(client, "admin", "admin-test").post("/api/zalo/pull", json={})
    assert r.status_code == 502 and "401" in r.json()["detail"]
    assert json.loads(db.get_meta("zl_last_pull"))["ok"] is False
    assert all(c[0] == "GET" for c in eng.calls)                                                # lấy số chỉ đọc
    for k in ("zl_base_url", "zl_read_key", "zl_send_key", "zl_cfg", "zalo_page_v1"):
        assert k in backup.SETTING_KEYS
    assert {"zl_accounts", "zl_turns", "zl_daily", "zl_posts"} <= set(backup.TABLES)


def test_keo_so_con_tro_va_khong_luu_noi_dung(eng, clock):
    clock.set(datetime(2027, 1, 5, 9, 30))                                                      # máy Zalo lưu các tin này lúc 09:30
    eng.msg("m1", "acc-a", "c1", "contact", "2027-01-05T09:00", content="Số tài khoản riêng của khách")
    eng.msg("m2", "acc-a", "c1", "self", "2027-01-05T09:10")
    eng.msg("g1", "acc-a", "g1", "contact", "2027-01-05T09:15", thread="group")             # tin người khác trong nhóm: máy Zalo không trả
    eng.msg("g2", "acc-a", "g1", "self", "2027-01-05T09:20", thread="group")
    monkey_page = zalo.PAGE
    zalo.PAGE = 2                                                                               # trang nhỏ: phải đi theo con trỏ
    clock.set(datetime(2027, 1, 5, 10, 0))
    try:
        r = zalo.pull()
        assert r["ok"] and r["msgs"] == 3 and not r["more"]
        assert {m["id"] for m in db.rows("SELECT id FROM zl_msgs")} == {"m1", "m2", "g2"}
        cur = json.loads(db.get_meta("zl_cursor"))
        assert cur == {"cap": U("2027-01-05T10:00")[:19] + ".000Z"}                             # mốc LƯU = lúc bắt đầu lượt đọc
        msg_calls = [c for c in eng.calls if c[1] == "/messages"]
        assert len(msg_calls) == 2 and "after" in msg_calls[1][2] and msg_calls[0][2]["withContent"] == "0"
        assert msg_calls[0][2]["groupSelfOnly"] == "1" and "capturedAfter" not in msg_calls[0][2]   # lần đầu: cả khoảng chưa chốt
        eng.calls.clear()
        eng.msg("m3", "acc-a", "c2", "contact", "2027-01-05T09:50")
        clock.set(datetime(2027, 1, 5, 10, 5))
        r = zalo.pull()
        first = [c for c in eng.calls if c[1] == "/messages"][0][2]
        assert first["capturedAfter"] == U("2027-01-05T09:58")[:19] + ".000Z" and "after" not in first   # đọc lùi 2 phút
        assert first["from"] == U("2026-12-29T10:00")[:19] + ".000Z"                             # tin lưu muộn: giờ gửi tới 7 ngày trước
        assert r["msgs"] == 1 and db.one("SELECT COUNT(*) n FROM zl_msgs")["n"] == 4
    finally:
        zalo.PAGE = monkey_page
    cols = {r["name"] for r in db.rows("PRAGMA table_info(zl_msgs)")}
    assert not {"content", "text", "body"} & cols
    dump = json.dumps([db.rows(f"SELECT * FROM {t}") for t in ("zl_msgs", "zl_convs", "zl_turns", "zl_daily")], ensure_ascii=False)
    assert "Số tài khoản riêng" not in dump and "Nội dung riêng tư" not in dump
    assert db.one("SELECT name FROM zl_convs WHERE conv_id='c1'")["name"] == "Khách c1"
    acc = db.one("SELECT * FROM zl_accounts WHERE account_id='acc-a'")
    assert acc["username"] == "sale.a" and acc["zalo_uid"] == "uid-acc-a"                       # lấy số không đổi ghép tay


def test_con_tro_may_zalo_luon_tra_next(eng, clock, monkeypatch):
    """Máy Zalo trả next cả ở trang cuối: không lặp vô hạn. Quá MAX_PAGES trang: lượt sau đọc tiếp từ con trỏ, cùng tham số."""
    eng.always_next = True
    clock.set(datetime(2027, 1, 5, 10, 0))
    eng.msg("m1", "acc-a", "c1", "contact", "2027-01-05T09:00")
    zalo.pull()
    calls = [c for c in eng.calls if c[1] == "/messages"]
    assert len(calls) == 2 and "after" not in json.loads(db.get_meta("zl_cursor"))
    eng.always_next = False
    monkeypatch.setattr(zalo, "MAX_PAGES", 1)
    monkeypatch.setattr(zalo, "PAGE", 1)
    for i in range(3):
        eng.msg(f"n{i}", "acc-a", "c1", "contact", f"2027-01-05T10:0{i + 1}")
    clock.set(datetime(2027, 1, 5, 10, 10))
    assert zalo.pull()["more"] is True
    cur = json.loads(db.get_meta("zl_cursor"))
    left = cur["left"]
    assert len(left) == 1 and left[0]["after"] and left[0]["p"] == {"groupSelfOnly": 1}
    assert cur["seq"] == U("2027-01-05T10:10")[:19] + ".000Z" and cur["cap"] == U("2027-01-05T10:00")[:19] + ".000Z"
    eng.calls.clear()
    clock.set(datetime(2027, 1, 5, 10, 15))
    zalo.pull()
    c = [x for x in eng.calls if x[1] == "/messages"][0][2]
    assert c["after"] == left[0]["after"] and c["capturedAfter"] == cur["ca"] and c["from"] == cur["from"]   # đọc tiếp đúng chuỗi cũ
    assert c["groupSelfOnly"] == "1"
    for _ in range(3):
        clock.set(zalo._now() + timedelta(minutes=5))
        zalo.pull()
    assert {"n0", "n1", "n2"} <= {m["id"] for m in db.rows("SELECT id FROM zl_msgs")}
    # con trỏ dạng cũ (một luồng: after ở gốc, bản đang chạy trên VPS): đọc tiếp đúng con trỏ đó, tham số groupSelfOnly như cũ
    eng.msg("n9", "acc-a", "c1", "contact", "2027-01-05T10:40")
    old = {"cap": U("2027-01-05T10:00"), "seq": U("2027-01-05T10:30"), "from": U("2027-01-05T00:00"), "ca": U("2027-01-05T09:58"),
           "after": Engine._cur(eng.msgs[-2])}
    db.set_meta("zl_cursor", json.dumps(old))
    eng.calls.clear()
    clock.set(datetime(2027, 1, 5, 10, 45))
    zalo.pull()
    c = [x for x in eng.calls if x[1] == "/messages"][0][2]
    assert (c["after"], c["from"], c["capturedAfter"], c["groupSelfOnly"]) == (old["after"], old["from"], old["ca"], "1")
    assert db.one("SELECT 1 x FROM zl_msgs WHERE id='n9'")
    assert "seq" not in json.loads(db.get_meta("zl_cursor"))                                   # đọc xong chuỗi: về mốc lưu


def test_tin_luu_muon_doc_o_luot_sau_va_tinh_lai_ngay_cu(eng, client, clock):
    """Tin máy Zalo lưu muộn (nạp bù sau khi nick kết nối lại) có giờ gửi cũ: lượt lấy số kế tiếp đọc được (không đợi 06:30 hôm sau), cả
    ngày đã chốt cũng được tính lại."""
    clock.set(datetime(2027, 1, 4, 18, 0))
    eng.msg("x1", "acc-a", "cx", "contact", "2027-01-04T15:00")
    zalo.pull()
    assert db.one("SELECT state FROM zl_turns WHERE conv_id='cx'")["state"] == "slow"
    # Thứ 3 05/01: 13:10 máy Zalo mới lưu tin 10:10 / 10:20 (sau lượt 12:00 của CRM)
    clock.set(datetime(2027, 1, 5, 12, 0))
    zalo.pull()
    eng.msg("a1", "acc-a", "ca", "contact", "2027-01-05T10:10", cap="2027-01-05T13:10")
    eng.msg("a2", "acc-a", "ca", "self", "2027-01-05T10:20", cap="2027-01-05T13:10")
    clock.set(datetime(2027, 1, 5, 13, 15))
    zalo.pull()
    t = db.one("SELECT state, wmin FROM zl_turns WHERE conv_id='ca'")
    assert t == {"state": "ontime", "wmin": 10}                                                  # có ngay ở lượt kế tiếp
    # ngày 04 đã chốt (06:30 hôm nay); tin trả lời của ngày đó được nạp bù muộn → ngày 04 được tính lại
    db.set_meta("zl_closed_to", "2027-01-04")
    eng.msg("x2", "acc-a", "cx", "self", "2027-01-04T15:10", cap="2027-01-05T13:20")
    clock.set(datetime(2027, 1, 5, 13, 25))
    r = zalo.pull()
    assert r["from"] == "2027-01-04" and db.one("SELECT state, wmin FROM zl_turns WHERE conv_id='cx'") == {"state": "ontime", "wmin": 10}
    assert db.one("SELECT ontime, slow, sale FROM zl_daily WHERE d='2027-01-04' AND account_id='acc-a'") == {"ontime": 1, "slow": 0, "sale": "Sale A"}


def test_lich_chay_nen_va_chot_ngay(eng, clock, monkeypatch):
    db.set_meta("zl_read_key", "")
    assert zalo.tick(datetime(2027, 1, 5, 10, 0)) is None                                      # chưa có khoá đọc: không chạy
    db.set_meta("zl_read_key", READ)
    db.set_meta("zl_closed_to", "2027-01-04")
    assert zalo.tick(datetime(2027, 1, 5, 23, 0)) is None and not eng.calls                   # ngoài khung giờ lấy số, không có ngày cần chốt
    db.set_meta("zl_closed_to", "2027-01-03")
    eng.msg("m1", "acc-a", "c1", "contact", "2027-01-04T16:00")
    clock.set(datetime(2027, 1, 5, 6, 35))
    r = zalo.tick(datetime(2027, 1, 5, 6, 35))
    assert r["ok"] and db.get_meta("zl_closed_to") == "2027-01-04"
    full = [c[2] for c in eng.calls if c[1] == "/messages" and c[2]["to"] == U("2027-01-05T00:00")[:19] + ".000Z"]
    assert full and full[0]["from"] == U("2027-01-04T00:00")[:19] + ".000Z" and "after" not in full[0]   # chốt: đọc lại đủ ngày 04
    assert db.one("SELECT final FROM zl_daily WHERE d='2027-01-04' AND account_id='acc-a'")["final"] == 1
    assert zalo.close_due(datetime(2027, 1, 5, 7, 0)) == []
    assert zalo.close_due(datetime(2027, 1, 9, 6, 40)) == [date(2027, 1, 6), date(2027, 1, 7), date(2027, 1, 8)]    # tối đa 3 ngày chưa chốt


# ---------------------------------------------------------------------------
# To-do ⚡ tự điền
# ---------------------------------------------------------------------------
def _today_msgs(eng):
    for i, conv in enumerate(("c1", "c2", "c3")):
        eng.msg(f"in{i}", "acc-a", conv, "contact", f"2027-01-05T09:0{i}")
        eng.msg(f"out{i}", "acc-a", conv, "self", f"2027-01-05T09:1{i}")
    eng.msg("auto1", "acc-a", "c4", "self", "2027-01-05T09:30", via="automation")             # tin tự động: không tính chào hàng
    for i, (g, at) in enumerate((("g1", "09:00"), ("g1", "09:05"), ("g2", "11:00"))):
        eng.msg(f"g{i}", "acc-a", g, "self", f"2027-01-05T{at}", thread="group")                  # 2 nhóm cộng đồng khác nhau
    for i in range(2):
        eng.friends.append({"accountId": "acc-a", "contactId": f"f{i}", "contactName": f"Bạn {i}", "becameFriendAt": U(f"2027-01-05T10:0{i}")})


def test_todo_tu_dien_so_zalo(eng, client, clock, monkeypatch):
    clock.set(datetime(2027, 1, 5, 15, 0))
    _today_msgs(eng)
    zalo.pull()
    v = {r["item"]: r for r in db.rows("SELECT * FROM todo_checks WHERE d='2027-01-05' AND sale='Sale A'")}
    assert {k: (v[k]["value"], v[k]["status"], v[k]["auto_src"]) for k in v} == {
        "zl_greet": (3.0, "sent", "zalo"), "zl_group": (2.0, "sent", "zalo"), "add_zl": (2.0, "sent", "zalo")}
    assert not db.rows("SELECT * FROM todo_checks WHERE sale IN ('Sale B','Sale C','Leader T')")   # chưa làm gì: chưa tạo ô
    sa = login(client, "sale.a")
    d = sa.get("/api/todo?d=2027-01-05").json()
    assert d["zalo"]["Sale A"]["vals"] == {"zl_greet": 3, "zl_group": 2, "add_zl": 2, "call_cust": 0, "post_page": 0}   # nhóm sỉ / content / tư liệu: báo tay
    assert d["zdefs"]["greet"].startswith("Số khách") and d["zdefs"]["group"].startswith("Số nhóm cộng đồng") and d["zmeta"]["call"]["mode"] == "min"
    assert "«CỘNG ĐỒNG»" in d["zdefs"]["group"] and "«KHÁCH»" in d["zdefs"]["group"]
    assert d["zmeta"]["fanpage"]["from"] == "Đăng bài" and set(d["zmeta"]) == {"greet", "group", "friend", "call", "fanpage", "photo"}
    r = sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "zl_greet", "value": 50})
    assert r.status_code == 409 and "Zalo" in r.json()["detail"]
    assert sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "zl_greet", "note": "đã chào khách mới"}).status_code == 200
    assert sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "fb_friend", "value": 5}).status_code == 200   # việc báo tay
    from app import extras

    class _D(date):
        @classmethod
        def today(cls):
            return date(2027, 1, 5)
    monkeypatch.setattr(extras, "date", _D)                                                    # Việc cần làm dùng ngày thật của máy
    today = sa.get("/api/tasks/today").json()["todo"]
    assert "Zalo cá nhân" not in today["names"] and today["total"] == len(todo.items()) - 2       # việc ⚡ "khoá" không nhắc "chưa báo"
    # (Kết bạn Zalo là số tối thiểu — sale ghi số lời mời đã gửi: vẫn nhắc như Gọi điện)
    ad = login(client, "admin", "admin-test")
    assert ad.post("/api/todo/review", json={"d": "2027-01-05", "sale": "Sale A", "item": "zl_greet", "status": "fail"}).status_code == 200
    assert ad.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "zl_group", "value": 5}).status_code == 200   # người chấm sửa số
    eng.msg("in9", "acc-a", "c9", "contact", "2027-01-05T14:00")
    eng.msg("out9", "acc-a", "c9", "self", "2027-01-05T14:05")
    eng.msg("g9", "acc-a", "g1", "self", "2027-01-05T14:30", thread="group")
    clock.set(datetime(2027, 1, 5, 15, 5))
    zalo.pull()
    v = {r["item"]: r for r in db.rows("SELECT * FROM todo_checks WHERE d='2027-01-05' AND sale='Sale A'")}
    assert (v["zl_greet"]["value"], v["zl_greet"]["status"], v["zl_greet"]["note"]) == (3.0, "fail", "đã chào khách mới")   # đã chấm: giữ nguyên
    assert (v["zl_group"]["value"], v["zl_group"]["auto_src"]) == (5.0, "")                    # số người nhập: không ghi đè
    assert v["add_zl"]["value"] == 2.0


def test_todo_khong_tu_dien_khi_mat_ket_noi_ngay_cu_va_thang_chot(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    eng.status = [s for s in eng.status if s["accountId"] != "acc-b"] + [
        {"accountId": "acc-b", "status": "connected", "startedAt": U("2027-01-01T07:00"), "endedAt": U("2027-01-05T09:00"), "reason": ""},
        {"accountId": "acc-b", "status": "disconnected", "startedAt": U("2027-01-05T09:00"), "endedAt": None, "reason": "đăng xuất"}]
    eng.msg("b1", "acc-b", "cb", "self", "2027-01-05T08:30")
    _today_msgs(eng)
    zalo.pull()
    assert not db.rows("SELECT * FROM todo_checks WHERE sale='Sale B'")                         # mất kết nối 5 tiếng, chưa đủ KPI: sale báo tay
    sb = login(client, "sale.b")
    assert sb.get("/api/todo?d=2027-01-05").json()["zalo"]["Sale B"]["nodata"] is True
    assert sb.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale B", "item": "zl_greet", "value": 40}).status_code == 200
    db.set_meta("zl_cfg", json.dumps({"todo_from": "2027-01-06"}))                              # chưa tới ngày bắt đầu tự điền
    with db.cursor() as con:
        con.execute("DELETE FROM todo_checks WHERE sale='Sale A'")
    zalo.pull()
    assert not db.rows("SELECT * FROM todo_checks WHERE sale='Sale A'")
    db.set_meta("zl_cfg", "{}")
    with db.cursor() as con:
        con.execute("INSERT INTO kpi_close(ym,data,closed_by,closed_at) VALUES('2027-01','{}','admin','2027-02-03T09:00')")
    zalo.pull()
    assert not db.rows("SELECT * FROM todo_checks WHERE sale='Sale A'")                         # tháng đã chốt KPI: không đụng


def test_danh_sach_viec_giu_chi_so_zalo(eng, admin):
    its = [dict(i) for i in todo.DEFAULT_ITEMS]
    for i in its:
        if i["k"] == "zl_group":
            i["zsrc"] = "greet"
        if i["k"] == "fb_group":
            i.update(auto="zalo", zsrc="nhầm")
    assert admin.post("/api/todo/items", json={"items": its}).status_code == 200
    got = {i["k"]: i for i in todo.items()}
    assert got["zl_greet"]["zsrc"] == "greet" and got["zl_group"]["zsrc"] == "greet" and got["add_zl"]["zsrc"] == "friend"
    assert "auto" not in got["fb_group"] and "zsrc" not in got["fb_group"] and zalo.zsrc(got["fb_group"]) is None   # chỉ số lạ: báo tay, không ⚡


def _checks(sale, d="2027-01-05"):
    return {r["item"]: r for r in db.rows("SELECT * FROM todo_checks WHERE d=? AND sale=?", (d, sale))}


def test_goi_dien_zalo_la_so_toi_thieu(eng, client, clock):
    """Gọi điện khách hàng: số khách khác nhau sale gọi qua Zalo (tin cuộc gọi đi) là số tối thiểu; sale ghi số lớn hơn thì giữ."""
    clock.set(datetime(2027, 1, 5, 11, 0))
    eng.msg("k1", "acc-a", "c1", "self", "2027-01-05T09:00", ctype="call")
    eng.msg("k2", "acc-a", "c1", "self", "2027-01-05T09:30", ctype="call")                   # gọi lại cùng khách: một khách
    eng.msg("k3", "acc-a", "c2", "self", "2027-01-05T10:00", ctype="call")
    eng.msg("k4", "acc-a", "c3", "contact", "2027-01-05T10:10", ctype="call")                # khách gọi đến: không tính
    eng.msg("k5", "acc-a", "c4", "self", "2027-01-05T10:20")                                 # tin nhắn: chào hàng, không phải cuộc gọi
    zalo.pull()
    v = _checks("Sale A")
    assert (v["call_cust"]["value"], v["call_cust"]["status"], v["call_cust"]["auto_src"]) == (2.0, "sent", "zalo")
    assert v["zl_greet"]["value"] == 1.0                                                      # cuộc gọi không tính vào Zalo cá nhân
    assert db.one("SELECT calls FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-a'")["calls"] == 2
    sa = login(client, "sale.a")
    r = sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "call_cust", "value": 1})
    assert r.status_code == 409 and "không nhỏ hơn 2" in r.json()["detail"]
    assert sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "call_cust", "value": 3,
                                             "note": "gọi thêm 1 khách bằng điện thoại"}).status_code == 200
    eng.msg("k6", "acc-a", "c5", "self", "2027-01-05T11:00", ctype="call")
    clock.set(datetime(2027, 1, 5, 11, 5))
    zalo.pull()
    v = _checks("Sale A")
    assert (v["call_cust"]["value"], v["call_cust"]["auto_src"]) == (3.0, "")                # sale ghi 3 ≥ Zalo 3: giữ số của sale
    for i, conv in enumerate(("c6", "c7")):
        eng.msg(f"k{7 + i}", "acc-a", conv, "self", f"2027-01-05T11:1{i}", ctype="call")
    clock.set(datetime(2027, 1, 5, 11, 30))
    zalo.pull()
    v = _checks("Sale A")
    assert (v["call_cust"]["value"], v["call_cust"]["auto_src"], v["call_cust"]["note"]) == (5.0, "zalo", "gọi thêm 1 khách bằng điện thoại")
    assert login(client, "sale.a").get("/api/zalo").json()["rows"][0]["call"] == 5
    assert "call_cust" not in zalo.todo_auto_keys("Sale A", "2027-01-05")                     # việc tối thiểu vẫn nhắc báo (gọi bằng điện thoại)


def test_nhom_tu_lieu_tu_dem_so_bai_theo_ten_nhom(eng, client, clock):
    """Nhóm tư liệu ảnh SP đẹp (⚡, tối thiểu): số bài sale đăng vào nhóm Zalo có chữ TƯ LIỆU trong tên — không cần cài đặt; các tin cách nhau
    ≤ 5 phút là một bài, tin đã thu hồi không tính, bài đăng qua Đăng bài cũng tính. Nick không ở nhóm tư liệu nào: sale báo tay. Nhóm tư liệu
    không tính vào Nhóm cộng đồng Zalo, không bao giờ tính trả lời. Nhóm sỉ riêng / Nhóm content vẫn báo tay; dữ liệu tab Nhóm to-do cũ giữ."""
    clock.set(datetime(2027, 1, 5, 15, 0))
    with db.cursor() as con:
        con.execute("INSERT INTO zl_todo_groups(sale,item,account_id,group_id,name) VALUES('Sale A','grp_si','acc-a','gr-si','Nhóm sỉ riêng A')")
    eng.groups["acc-a"] = [{"groupId": "gr-tl", "name": "Nhóm TƯ LIỆU ảnh SP – Sale A LyByn", "membersCount": 40},
                           {"groupId": "gr-si", "name": "Nhóm sỉ riêng A", "membersCount": 160}]
    eng.groups["acc-c"] = [{"groupId": "gr-tl2", "name": "Kho tư liệu", "membersCount": 5}]          # nick C ở nhóm tư liệu nhưng chưa đăng
    TL = {"thread": "group", "ext": "gr-tl", "name": "Nhóm TƯ LIỆU ảnh SP – Sale A LyByn"}
    for mid, at in (("p1", "09:00"), ("p2", "09:02"), ("p3", "09:06"), ("p4", "10:00")):
        eng.msg(mid, "acc-a", "ctl", "self", f"2027-01-05T{at}", **TL)                            # 09:00–09:06 một bài (cách ≤ 5′), 10:00 bài thứ 2
    eng.msg("p5", "acc-a", "ctl", "self", "2027-01-05T11:00", deleted=True, **TL)                 # đã thu hồi: không tính
    eng.msg("p6", "acc-a", "ctl", "self", "2027-01-05T14:00", via="automation", **TL)            # đăng qua Đăng bài: bài thứ 3
    eng.msg("p7", "acc-a", "ctl", "contact", "2027-01-05T14:05", uid="kh-1", **TL)               # thành viên nhắn: không lưu, không có lượt khách
    eng.msg("s1", "acc-a", "csi", "self", "2027-01-05T09:10", thread="group", ext="gr-si", name="Nhóm sỉ riêng A")   # nhóm khác: nhóm cộng đồng
    zalo.pull()
    assert [c[2] for c in eng.calls if c[1] == "/groups"] == [{"accountId": a} for a in ("acc-a", "acc-b", "acc-c", "acc-x")]   # chỉ đọc tên nhóm
    dd = {r["account_id"]: r for r in db.rows("SELECT * FROM zl_daily WHERE d='2027-01-05'")}
    assert (dd["acc-a"]["photos"], dd["acc-a"]["photo_ok"], dd["acc-a"]["cgroups"]) == (3, 1, 1)    # nhóm tư liệu không là nhóm cộng đồng
    assert (dd["acc-c"]["photos"], dd["acc-c"]["photo_ok"], dd["acc-b"]["photo_ok"]) == (0, 1, 0)
    assert not db.rows("SELECT * FROM zl_turns") and not db.one("SELECT 1 x FROM zl_msgs WHERE id='p7'")
    assert zalo._track()["why"][("acc-a", "gr-tl")][0] == "tulieu"                                # đuôi tên «Sale A LyByn» không làm nhóm tư liệu thành nhóm khách
    v = _checks("Sale A")
    assert (v["grp_photo"]["value"], v["grp_photo"]["status"], v["grp_photo"]["auto_src"]) == (3.0, "sent", "zalo")
    assert not {"grp_si", "grp_content"} & set(v) and "grp_photo" not in _checks("Sale C")         # nick C chưa đăng: chưa tạo ô
    d = login(client, "admin", "admin-test").get("/api/todo?d=2027-01-05").json()
    assert d["zalo"]["Sale A"]["vals"]["grp_photo"] == 3 and d["zalo"]["Sale C"]["vals"]["grp_photo"] == 0
    assert "grp_photo" not in d["zalo"]["Sale B"]["vals"]                                         # nick B không ở nhóm tư liệu nào: báo tay
    assert d["zmeta"]["photo"] == {"mode": "min", "from": "Zalo"} and "TƯ LIỆU" in d["zdefs"]["photo"] and "5 phút" in d["zdefs"]["photo"]
    sa = login(client, "sale.a")
    r = sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "grp_photo", "value": 2})
    assert r.status_code == 409 and "không nhỏ hơn 3" in r.json()["detail"]
    assert sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "grp_photo", "value": 4}).status_code == 200
    for k in ("grp_si", "grp_content"):
        assert sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": k, "value": 50}).status_code == 200   # báo tay
    sb = login(client, "sale.b")
    assert sb.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale B", "item": "grp_photo", "value": 1}).status_code == 200
    ov = {x["sale"]: x for x in login(client, "admin", "admin-test").get("/api/zalo?from=2027-01-05&to=2027-01-05").json()["rows"]}
    assert (ov["Sale A"]["photo"], ov["Sale A"]["photo_ok"], ov["Sale B"]["photo_ok"]) == (3, 1, 0)
    assert db.one("SELECT COUNT(*) n FROM zl_todo_groups")["n"] == 1                               # dữ liệu tab Nhóm to-do cũ giữ nguyên
    eng.calls.clear()
    clock.set(datetime(2027, 1, 5, 15, 5))
    zalo.pull()
    assert not [c for c in eng.calls if c[1] == "/groups"]                                       # danh sách nhóm đọc lại tối đa 15 phút / lần


def test_fanpage_tu_dem_tu_dang_bai(eng, client, clock):
    """Đăng bài: Fanpage = số bài fanpage đã đăng qua trang Đăng bài do chính sale tạo (tối thiểu) — không cần nick Zalo."""
    clock.set(datetime(2027, 1, 5, 16, 0))
    with db.cursor() as con:
        con.execute("INSERT INTO fbp_pages(page_id,name) VALUES('pg1','Fanpage team T')")
        for i, (by, st, posted) in enumerate((("sale.a", "posted", "2027-01-05T09:00:05"), ("sale.a", "posted", "2027-01-05T15:00:02"),
                                              ("sale.a", "approved", ""), ("lead.t", "posted", "2027-01-05T10:00:00"),
                                              ("sale.b", "posted", "2027-01-05T11:00:00"), ("sale.a", "posted", "2027-01-04T20:00:00"))):
            con.execute("""INSERT INTO fbp_posts(kind,target,d,at,text,status,created,created_by,posted) VALUES('page','pg1',?,?,'Bài',?,'x',?,?)""",
                        ((posted or "2027-01-05")[:10], (posted or "2027-01-05T17:00")[:16], st, by, posted))
        con.execute("DELETE FROM zl_accounts WHERE account_id='acc-b'")                         # Sale B không có nick Zalo
    zalo.pull()
    assert (_checks("Sale A")["post_page"]["value"], _checks("Sale A")["post_page"]["auto_src"]) == (2.0, "dangbai")
    assert _checks("Sale B")["post_page"]["value"] == 1.0 and "zl_greet" not in _checks("Sale B")
    assert not _checks("Leader T")                                                            # trưởng nhóm: to-do tự ĐẠT, không điền
    sa = login(client, "sale.a")
    assert sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "post_page", "value": 1}).status_code == 409
    assert sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "post_page", "value": 3}).status_code == 200
    zalo.pull()
    assert (_checks("Sale A")["post_page"]["value"], _checks("Sale A")["post_page"]["auto_src"]) == (3.0, "")
    d = sa.get("/api/todo?d=2027-01-05").json()
    assert d["zalo"]["Sale B"]["vals"] == {"post_page": 1} and d["zalo"]["Sale B"]["zalo"] is False          # không có nick: chỉ có số fanpage


def test_viec_mac_dinh_va_lan_chay_mot_lan_bat_tu_dem(client):
    from app import main_auth
    got = {i["k"]: zalo.zsrc(i) for i in todo.DEFAULT_ITEMS}
    assert {k: v for k, v in got.items() if v} == {"zl_greet": "greet", "zl_group": "group", "add_zl": "friend", "call_cust": "call",
                                                   "post_page": "fanpage", "grp_photo": "photo"}
    assert [i["k"] for i in todo.DEFAULT_ITEMS if not zalo.zsrc(i)] == ["fb_friend", "fb_group", "post_product", "call_detail", "add_fb", "grp_si",
                                                                         "grp_content", "reply_cust", "team_work"]      # báo tay
    saved = [{k: v for k, v in i.items() if k not in ("auto", "zsrc")} for i in todo.DEFAULT_ITEMS]   # danh sách đã lưu trước khi có ⚡ mới
    for i in saved:
        if i["k"] in ("zl_greet", "zl_group", "add_zl"):
            i["auto"] = "zalo"
        if i["k"] == "grp_content":
            i["auto"] = "zalo"
            i["zsrc"] = "photo"                                                              # quản lý đã đặt riêng: giữ nguyên
    db.set_meta("todo_items", json.dumps(saved, ensure_ascii=False))
    with db.cursor() as con:
        con.execute("DELETE FROM meta WHERE key IN ('todo_auto2_v1','todo_auto3_v1','todo_auto4_v1')")
    main_auth.seed_roles()
    got = {i["k"]: (i.get("auto"), i.get("zsrc"), zalo.zsrc(i)) for i in todo.items()}
    assert got["call_cust"] == ("zalo", "call", "call") and got["post_page"] == ("dangbai", "fanpage", "fanpage")
    # todo_auto2_v1 bật ⚡ thành viên / bài cho việc nhóm, todo_auto3_v1 (bỏ tab Nhóm to-do) bỏ lại — kể cả việc quản lý đã đặt riêng;
    # todo_auto4_v1 (28/12/2026) bật lại ⚡ Nhóm tư liệu ảnh = số bài đăng vào nhóm có chữ TƯ LIỆU trong tên (không cần ghép nhóm)
    assert got["grp_si"] == got["grp_content"] == (None, None, None) and got["fb_group"] == (None, None, None)
    assert got["grp_photo"] == ("zalo", "photo", "photo")
    assert got["zl_group"] == ("zalo", None, "group") and db.get_meta("todo_auto2_v1") == db.get_meta("todo_auto3_v1") == db.get_meta("todo_auto4_v1") == "1"
    assert {"todo_auto2_v1", "todo_auto3_v1", "todo_auto4_v1"} <= set(backup.SETTING_KEYS) and {"zl_todo_groups", "zl_group_days"} <= set(backup.TABLES)
    # danh sách đã lưu từ trước có ⚡ nhóm đã ghép (bản 27/12): lần chạy một lần bỏ cờ, việc khác giữ nguyên
    db.set_meta("todo_items", json.dumps([{"k": "grp_si", "name": "Nhóm sỉ", "auto": "zalo", "zsrc": "members"},
                                          {"k": "x1", "name": "Ảnh", "auto": "zalo", "zsrc": "photo", "kpi": 3},
                                          {"k": "zl_greet", "name": "Zalo cá nhân", "auto": "zalo", "kpi": 50}], ensure_ascii=False))
    with db.cursor() as con:
        con.execute("DELETE FROM meta WHERE key='todo_auto3_v1'")
    main_auth.seed_roles()
    assert todo.items() == [{"k": "grp_si", "name": "Nhóm sỉ"}, {"k": "x1", "name": "Ảnh", "kpi": 3},
                            {"k": "zl_greet", "name": "Zalo cá nhân", "auto": "zalo", "kpi": 50}]
    db.set_meta("todo_items", json.dumps(todo.DEFAULT_ITEMS, ensure_ascii=False))
    # lưu danh sách: Đăng bài giữ cờ dangbai
    its = todo.items()
    assert login(client, "admin", "admin-test").post("/api/todo/items", json={"items": its}).status_code == 200
    assert {i["k"]: i.get("auto") for i in todo.items()}["post_page"] == "dangbai"


# ---------------------------------------------------------------------------
# KPI Trả lời KH
# ---------------------------------------------------------------------------
def _turns(rows):
    with db.cursor() as con:
        for i, (sale, d, state, ex) in enumerate(rows):
            con.execute("INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,state,exempt) VALUES('acc-a',?,?,?,?,?,?,?)",
                        (f"c{i}", f"m{i}", sale, d, d + "T09:00:00", state, ex))


def test_kpi_tra_loi_kh_theo_zalo_tu_2027(eng, client, clock):
    clock.set(datetime(2027, 1, 8, 10, 0))
    with db.cursor() as con:
        for d in ("2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08", "2026-12-14"):
            con.execute("INSERT INTO zl_daily(d,account_id,sale,at) VALUES(?,'acc-a','Sale A','x')", (d,))
    _turns([("Sale A", "2027-01-04", "ontime", 0)] * 3 + [("Sale A", "2027-01-04", "slow", 0), ("Sale A", "2027-01-05", "ontime", 0),
            ("Sale A", "2027-01-05", "slow", 1), ("Sale A", "2027-01-07", "nodata", 0), ("Sale A", "2027-01-07", "wait", 0),
            ("Sale A", "2027-01-08", "slow", 0), ("Sale A", "2026-12-14", "slow", 0)])
    with db.cursor() as con:                                                                    # Sale B chưa có nick: Trả lời KH theo to-do như cũ
        con.execute("INSERT INTO todo_checks(d,sale,item,status,proof,updated) VALUES('2027-01-04','Sale B','reply_cust','pass','[]','2027-01-04T17:00')")
        con.execute("INSERT INTO todo_checks(d,sale,item,status,proof,updated) VALUES('2026-12-14','Sale A','reply_cust','pass','[]','2026-12-14T17:00')")
    ad = login(client, "admin", "admin-test")
    rows = {r["sale"]: r for r in ad.get("/api/kpiscore?ym=2027-01").json()["rows"]}
    a = rows["Sale A"]
    assert (a["reply"], a["reply_days"], a["reply_src"], a["reply_ok"], a["reply_n"]) == (80.0, 2, "zalo", 4, 5)   # hôm nay (08/01) chưa tính
    assert rows["Sale B"].get("reply_src") is None and rows["Sale B"]["reply"] == 100.0
    days = {r["d"]: r for r in ad.get("/api/kpiscore/sale?sale=Sale A&ym=2027-01").json()["rows"]}
    assert (days["2027-01-04"]["reply"], days["2027-01-05"]["reply"], days["2027-01-06"]["reply"], days["2027-01-07"]["reply"]) == (75.0, 100.0, None, None)
    dec = {r["sale"]: r for r in ad.get("/api/kpiscore?ym=2026-12").json()["rows"]}["Sale A"]
    assert dec.get("reply_src") is None and dec["reply"] is not None                           # 12/2026: cách cũ, không theo Zalo
    db.set_meta("zl_cfg", json.dumps({"kpi_from": "2027-02"}))
    assert {r["sale"]: r for r in ad.get("/api/kpiscore?ym=2027-01").json()["rows"]}["Sale A"].get("reply_src") is None
    from app import kpi_total
    assert kpi_total._zl_cfg()["kpi_from"] == "2027-02"                                        # cách tính ghi vào bản chốt tháng


def test_kpi_truong_nhom_khong_cham_tra_loi_zalo(eng, client, clock):
    clock.set(datetime(2027, 1, 8, 10, 0))
    with db.cursor() as con:
        con.execute("INSERT INTO zl_daily(d,account_id,sale,at) VALUES('2027-01-04','acc-l','Leader T','x')")
    _turns([("Leader T", "2027-01-04", "slow", 0)])
    r = {x["sale"]: x for x in login(client, "admin", "admin-test").get("/api/kpiscore?ym=2027-01").json()["rows"]}["Leader T"]
    # không lấy Trả lời KH theo Zalo cho trưởng nhóm; từ 01/2027 ba phần to-do của trưởng nhóm = % To-do leader (tests/test_todo_lead.py)
    assert r.get("reply_src") is None and r["lead_todo"] and r["reply"] == r["lead_todo"]["pct"]


# ---------------------------------------------------------------------------
# Trang Zalo sale, xem tin nhắn theo quyền
# ---------------------------------------------------------------------------
def test_trang_theo_sale_va_khach_dang_cho(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    _today_msgs(eng)
    eng.msg("w1", "acc-b", "cw", "contact", "2027-01-05T10:00")                                # Sale B chưa trả lời, quá hạn
    eng.msg("x1", "acc-x", "cx", "contact", "2027-01-05T10:00")
    zalo.pull()
    ad = login(client, "admin", "admin-test")
    d = ad.get("/api/zalo?from=2027-01-05&to=2027-01-05").json()
    rows = {r["sale"]: r for r in d["rows"]}
    a, b = rows["Sale A"], rows["Sale B"]
    assert (a["greet"], a["group"], a["friend"], a["ontime"], a["pct"]) == (3, 2, 2, 3, 100.0)
    assert (b["slow"], b["waiting"], b["pct"]) == (1, 1, 0.0) and rows[""]["nicks"][0]["account_id"] == "acc-x"   # nick chưa ghép: quản lý thấy
    assert d["kpi"] == {"greet": 50, "group": 5, "friend": 10, "call": 5, "photo": 3} and d["engine"]["configured"]
    assert (a["photo"], a["photo_ok"]) == (0, 0)                                                  # nick không ở nhóm tư liệu nào: báo tay
    lead = login(client, "lead.t").get("/api/zalo").json()
    assert {r["sale"] for r in lead["rows"]} == {"Sale A", "Sale B", "Leader T"}                # trưởng nhóm: team của mình
    sale = login(client, "sale.a").get("/api/zalo").json()
    assert [r["sale"] for r in sale["rows"]] == ["Sale A"] and not sale["me"]["mgr"]
    t = login(client, "lead.t").get("/api/zalo/turns?from=2027-01-05&to=2027-01-05").json()["turns"]
    assert [(x["sale"], x["contact"], x["state"], x["can_exempt"]) for x in t] == [("Sale B", "Khách cw", "slow", True)]
    assert login(client, "sale.c").get("/api/zalo/turns?from=2027-01-05&to=2027-01-05").json()["turns"] == []


def test_xem_tin_nhan_theo_pham_vi(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    eng.msg("a1", "acc-a", "ca", "contact", "2027-01-05T09:00", content="Tin của khách A")
    eng.msg("b1", "acc-b", "cb", "contact", "2027-01-05T09:00", content="Tin của khách B")
    eng.msg("c1", "acc-c", "cc", "contact", "2027-01-05T09:00", content="Tin của khách C")
    zalo.pull()
    sa = login(client, "sale.a")
    r = sa.get("/api/zalo/convs?account=acc-a").json()["convs"]
    assert [c["id"] for c in r] == ["ca"]
    eng.calls.clear()
    assert sa.get("/api/zalo/convs?account=acc-b").status_code == 404
    assert sa.get("/api/zalo/convs/cb/messages").status_code == 404 and not eng.calls          # không có quyền: không hỏi máy Zalo
    m = sa.get("/api/zalo/convs/ca/messages").json()
    assert m["messages"][0]["content"] == "Tin của khách A" and m["conv"]["nick"] == "Zalo A"
    assert [f["url"] for f in m["messages"][0]["files"]] == ["https://zalo.cdn/a.jpg", ""]      # chỉ link https
    lead = login(client, "lead.t")
    assert lead.get("/api/zalo/convs/cb/messages").status_code == 200 and lead.get("/api/zalo/convs/cc/messages").status_code == 404
    kt = login(client, "ketoan")                                                                # kế toán: không đọc tin nhắn khách
    assert kt.get("/api/zalo/convs/cc/messages").status_code == 403 and kt.get("/api/zalo/convs?account=acc-x").status_code == 403
    assert login(client, "mkt.a").get("/api/zalo/convs/ca/messages").status_code == 403
    assert login(client, "admin", "admin-test").get("/api/zalo/convs?account=acc-x").status_code == 200   # quản trị: mọi nick
    dump = json.dumps([db.rows(f"SELECT * FROM {t}") for t in ("zl_msgs", "zl_convs", "zl_turns")], ensure_ascii=False)
    assert "Tin của khách" not in dump                                                          # nội dung chỉ đi qua, không lưu


# ---------------------------------------------------------------------------
# Ghép nick, quét QR
# ---------------------------------------------------------------------------
def test_ghep_nick_goi_y_khong_tu_ap(eng, client):
    with db.cursor() as con:
        con.execute("UPDATE zl_accounts SET username='', phone='0912345678' WHERE account_id='acc-c'")
        con.execute("INSERT INTO hr_profiles(name,username,phone) VALUES('Sale C','sale.c','+84 912 345 678')")
    ad = login(client, "admin", "admin-test")
    acc = {a["account_id"]: a for a in ad.get("/api/zalo/setup").json()["accounts"]}
    assert acc["acc-c"]["suggest"] == "sale.c" and acc["acc-c"]["suggest_why"] == "SĐT" and acc["acc-c"]["username"] == ""
    assert db.one("SELECT username FROM zl_accounts WHERE account_id='acc-c'")["username"] == ""      # chỉ gợi ý, chưa ghép
    assert login(client, "sale.a").post("/api/zalo/accounts", json={"account_id": "acc-c", "username": "sale.a"}).status_code == 403
    ad = login(client, "admin", "admin-test")
    assert ad.post("/api/zalo/accounts", json={"account_id": "acc-c", "username": "khong.co"}).status_code == 400
    assert ad.post("/api/zalo/accounts", json={"account_id": "acc-c", "username": "sale.c"}).status_code == 200
    assert db.one("SELECT username, updated_by FROM zl_accounts WHERE account_id='acc-c'") == {"username": "sale.c", "updated_by": "admin"}


def test_quet_qr_qua_may_zalo(eng, client, monkeypatch):
    ad = login(client, "admin", "admin-test")
    assert ad.post("/api/zalo/qr", json={}).status_code == 400
    r = ad.post("/api/zalo/qr", json={"name": "Zalo Team U – 02"}).json()
    assert r["account_id"] == "acc-moi" and eng.calls[-1][:2] == ("POST", "/accounts/qr") and eng.calls[-1][3] == {"name": "Zalo Team U – 02"}
    assert db.one("SELECT status FROM zl_accounts WHERE account_id='acc-moi'")["status"] == "qr_pending"
    q = ad.get("/api/zalo/qr/acc-moi").json()
    assert q["qr"].startswith("data:image/png;base64,") and q["status"] == "qr_ready" and q["expires"] == "2027-01-05T10:05:00"
    assert not q["done"] and "quét mã" in q["text"]
    eng.qr_status, eng.qr_extra = "scanned", {"scannedName": "Zalo của Sale U"}
    q = ad.get("/api/zalo/qr/acc-moi").json()
    assert q["qr"] is None and "«Zalo của Sale U»" in q["text"] and not q["done"]
    assert db.one("SELECT status FROM zl_accounts WHERE account_id='acc-moi'")["status"] == "qr_pending"   # trạng thái QR không ghi đè trạng thái nick
    eng.qr_image, eng.qr_status, eng.qr_extra = "https://ke-xau.example/qr.png", "connected", {}
    q = ad.get("/api/zalo/qr/acc-moi").json()
    assert q["qr"] is None and q["done"] and db.one("SELECT status FROM zl_accounts WHERE account_id='acc-moi'")["status"] == "connected"
    # quét lại nick đang có: gửi force (thay phiên đang chạy như hộp xác nhận đã nói)
    assert ad.post("/api/zalo/qr", json={"account_id": "acc-a"}).json()["account_id"] == "acc-a"
    assert eng.calls[-1][3] == {"accountId": "acc-a", "force": True}
    assert login(client, "sale.a").post("/api/zalo/qr", json={"account_id": "acc-a"}).status_code == 403
    ad = login(client, "admin", "admin-test")
    # quét bằng Zalo khác với Zalo đang gắn: máy Zalo không đổi nick; quản lý xác nhận "đổi" thì gửi allowAccountChange
    eng.qr_status, eng.qr_extra = "error", {"error": "different_account", "scannedName": "Zalo lạ"}
    q = ad.get("/api/zalo/qr/acc-a").json()
    assert q["done"] and q["can_change"] and "không phải tài khoản Zalo đang gắn" in q["text"]
    assert ad.post("/api/zalo/qr", json={"account_id": "acc-a", "allow_change": True}).status_code == 200
    assert eng.calls[-1][3] == {"accountId": "acc-a", "force": True, "allowAccountChange": True}
    eng.qr_extra = {"error": "wrong_account", "scannedName": "Zalo B", "otherName": "Zalo B", "otherAccountId": "acc-b"}
    q = ad.get("/api/zalo/qr/acc-a").json()
    assert q["done"] and not q["can_change"] and "đang là nick «Zalo B»" in q["text"]
    for st in ("expired", "declined", "none"):
        eng.qr_status, eng.qr_extra = st, {}
        assert ad.get("/api/zalo/qr/acc-a").json()["done"] is True                             # hết hạn / từ chối / mất phiên: dừng hỏi
    # nick mới quét bằng Zalo của nick có sẵn: máy Zalo gộp vào nick cũ → bỏ dòng chỗ trống
    ad.post("/api/zalo/qr", json={"name": "Nick thừa"})
    eng.qr_status, eng.qr_extra = "connected", {"accountId": "acc-c"}
    q = ad.get("/api/zalo/qr/acc-moi").json()
    assert q["merged"] and q["account_id"] == "acc-c" and not db.one("SELECT 1 FROM zl_accounts WHERE account_id='acc-moi'")
    # máy Zalo báo lỗi bằng mã → câu tiếng Việt
    orig = zalo._post
    monkeypatch.setattr(zalo, "_post", lambda *a, **k: (_ for _ in ()).throw(zalo.EngineError(zalo.err_vi("reconnecting"))))
    r = login(client, "admin", "admin-test").post("/api/zalo/qr", json={"account_id": "acc-a"})
    assert r.status_code == 502 and "tự kết nối lại" in r.json()["detail"]
    monkeypatch.setattr(zalo, "_post", orig)
    monkeypatch.setattr(config, "TEST_MODE", True)
    n = len(eng.calls)
    r = login(client, "admin", "admin-test").post("/api/zalo/qr", json={"account_id": "acc-a"})
    assert r.status_code == 409 and "Bản thử" in r.json()["detail"] and len(eng.calls) == n    # bản thử: không gửi lệnh


def test_nick_go_khoi_may_zalo(eng, client, clock):
    """Nick không còn trên máy Zalo (đã gỡ / lưu trữ): đánh dấu, không chọn để đăng nhóm, số các ngày trước đó vẫn của sale."""
    clock.set(datetime(2027, 1, 5, 10, 0))
    eng.msg("b1", "acc-b", "cb", "self", "2027-01-05T09:00")
    zalo.pull()
    eng.accounts = [a for a in eng.accounts if a["id"] != "acc-b"]
    clock.set(datetime(2027, 1, 6, 10, 0))
    zalo.pull()
    b = db.one("SELECT * FROM zl_accounts WHERE account_id='acc-b'")
    assert b["gone"] == "2027-01-06T10:00:00" and b["status"] == "removed" and b["username"] == "sale.b"
    assert db.one("SELECT sale, greet FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-b'") == {"sale": "Sale B", "greet": 1}
    assert "acc-b" not in [n["account_id"] for n in login(client, "sale.b").get("/api/dangbai/zalo").json()["nicks"]]
    assert "acc-b" not in [n["account_id"] for n in login(client, "admin", "admin-test").get("/api/dangbai/zalo").json()["nicks"]]
    row = {r["sale"]: r for r in login(client, "admin", "admin-test").get("/api/zalo?from=2027-01-05&to=2027-01-05").json()["rows"]}["Sale B"]
    assert row["nicks"][0]["status"] == "removed" and row["greet"] == 1
    eng.accounts.append({"id": "acc-b", "name": "Zalo B", "phone": "", "zaloUid": "uid-acc-b", "status": "connected", "lastConnectedAt": U("2027-01-06T11:00")})
    clock.set(datetime(2027, 1, 6, 11, 0))
    zalo.pull()
    assert db.one("SELECT gone, status FROM zl_accounts WHERE account_id='acc-b'") == {"gone": "", "status": "connected"}   # có lại trên máy Zalo


def test_danh_sach_hoi_thoai_lay_90_ngay(eng, client, clock):
    clock.set(datetime(2027, 1, 20, 10, 0))
    eng.msg("o1", "acc-a", "c-cu", "contact", "2027-01-08T09:00")                             # 12 ngày trước (máy Zalo mặc định chỉ 7 ngày)
    eng.msg("o2", "acc-a", "c-moi", "contact", "2027-01-19T09:00")
    r = login(client, "sale.a").get("/api/zalo/convs?account=acc-a").json()["convs"]
    assert {c["id"] for c in r} == {"c-cu", "c-moi"}
    q = [c for c in eng.calls if c[1] == "/conversations"][-1][2]
    assert q["from"] == U("2026-10-22T10:00")[:19] + ".000Z" and q["to"] > U("2027-01-20T10:00")


# ---------------------------------------------------------------------------
# Đăng bài → nhóm Zalo
# ---------------------------------------------------------------------------
def _post(target="sale.a", at="2027-01-05T09:00", status="approved", kind="group"):
    with db.cursor() as con:
        return con.execute("""INSERT INTO fbp_posts(kind,target,d,at,product,text,images,status,created,created_by,approved,approved_by)
                              VALUES(?,?,?,?,'SP1','Bài mẫu 🔥',?,?,'x','x',?,?)""",
                           (kind, target, at[:10], at, json.dumps(["https://cdn.kv/SP1.jpg", "/api/files/" + "a" * 24 + ".jpg"]), status,
                            "x" if status == "approved" else "", "lead.t" if status == "approved" else "")).lastrowid


IMG = "a" * 24 + ".jpg"


def _img_file():
    from app import files
    files.DIR.mkdir(parents=True, exist_ok=True)
    (files.DIR / IMG).write_bytes(b"\xff\xd8\xff anh tai len CRM")


def test_dang_bai_vao_nhom_zalo(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 8, 0))
    _img_file()
    eng.groups["acc-a"] = [{"groupId": "gr1", "name": "Chợ sỉ 1", "membersCount": 120}, {"groupId": "gr2", "name": "Chợ sỉ 2", "membersCount": 80}]
    pid = _post(status="draft")
    sa = login(client, "sale.a")
    h = sa.get("/api/dangbai/zalo").json()
    assert [n["account_id"] for n in h["nicks"]] == ["acc-a"] and h["on"] and h["cap"] == 3
    assert [g["id"] for g in sa.get("/api/dangbai/zalo/groups?account=acc-a").json()["groups"]] == ["gr1", "gr2"]
    assert sa.get("/api/dangbai/zalo/groups?account=acc-b").status_code == 404
    assert sa.put(f"/api/dangbai/zalo/post/{pid}", json={"account_id": "acc-b", "groups": [{"id": "gr1"}]}).status_code == 403
    db.set_meta("zl_cfg", json.dumps({"post_max_groups": 1}))
    assert sa.put(f"/api/dangbai/zalo/post/{pid}", json={"account_id": "acc-a", "groups": [{"id": "gr1"}, {"id": "gr2"}]}).status_code == 400   # quá số nhóm / lượt
    db.set_meta("zl_cfg", "{}")
    r = sa.put(f"/api/dangbai/zalo/post/{pid}", json={"account_id": "acc-a", "groups": [{"id": "gr1", "name": "Chợ sỉ 1"}, {"id": "gr2", "name": "Chợ sỉ 2"}]})
    assert r.json()["status"] == "draft"
    clock.set(datetime(2027, 1, 5, 9, 1))
    assert dangbai.zalo_due() == 0 and not eng.posted                                          # chưa duyệt: không gửi
    lead = login(client, "lead.t")
    assert lead.post(f"/api/dangbai/posts/{pid}/approve", json={}).status_code == 200
    assert login(client, "sale.a").put(f"/api/dangbai/zalo/post/{pid}", json={"account_id": "acc-a", "groups": []}).status_code == 403   # đã duyệt: sale không đổi
    eng.fail_groups = {"gr2"}
    dangbai.tick()
    sent = eng.posted[0]
    assert {k: v for k, v in sent.items() if k not in ("externalRef", "images")} == {
        "accountId": "acc-a", "groupIds": ["gr1", "gr2"], "text": "Bài mẫu 🔥", "imageUrls": ["https://cdn.kv/SP1.jpg"]}
    assert base64.b64decode(sent["images"][0]["dataBase64"]) == b"\xff\xd8\xff anh tai len CRM"   # ảnh tải lên CRM: gửi kèm, không bỏ
    assert sent["externalRef"].startswith(f"crm-{pid}-")
    p = db.one("SELECT * FROM fbp_posts WHERE id=?", (pid,))
    assert p["zl_state"] == "part" and [x["ok"] for x in json.loads(p["zl_result"])] == [True, False] and "Chợ sỉ 2" in p["zl_error"]
    lead = login(client, "lead.t")
    out = {x["id"]: x for x in lead.get("/api/dangbai/posts?from=2027-01-05&to=2027-01-05").json()["posts"]}[pid]
    assert out["zl_groups"][0]["name"] == "Chợ sỉ 1" and out["zl_result"][1]["error"] == "Nhóm khoá đăng bài"
    eng.fail_groups = set()
    assert lead.post(f"/api/dangbai/zalo/post/{pid}/send", json={}).status_code == 200          # gửi lại: chỉ nhóm lỗi, mã chống trùng mới
    assert eng.posted[-1]["groupIds"] == ["gr2"] and db.one("SELECT zl_state FROM fbp_posts WHERE id=?", (pid,))["zl_state"] == "done"
    assert eng.posted[-1]["externalRef"] != sent["externalRef"]
    assert db.one("SELECT COUNT(*) n FROM zl_posts WHERE account_id='acc-a' AND d='2027-01-05'")["n"] == 2
    # giới hạn lượt / nick / ngày
    db.set_meta("zl_cfg", json.dumps({"post_cap": 2}))
    p2 = _post(at="2027-01-05T09:30")
    with db.cursor() as con:
        con.execute("UPDATE fbp_posts SET zl_account='acc-a', zl_groups=?, zl_state='wait' WHERE id=?", (json.dumps([{"id": "gr1", "name": "Chợ sỉ 1"}]), p2))
    clock.set(datetime(2027, 1, 5, 9, 31))
    n = len(eng.posted)
    zalo.post_due()
    q = db.one("SELECT zl_state, zl_error FROM fbp_posts WHERE id=?", (p2,))
    assert len(eng.posted) == n and q["zl_state"] == "failed" and "đủ 2 lượt" in q["zl_error"]


def test_dang_nhom_zalo_cho_khoang_cach_qua_gio_va_ban_thu(eng, client, clock, monkeypatch):
    clock.set(datetime(2027, 1, 5, 10, 0))
    _img_file()
    g = json.dumps([{"id": "gr1", "name": "Chợ sỉ 1"}])
    p1, p2, p3 = _post(at="2027-01-05T09:59"), _post(at="2027-01-05T10:00"), _post(at="2027-01-05T06:30")
    with db.cursor() as con:
        con.execute("UPDATE fbp_posts SET zl_account='acc-a', zl_groups=?, zl_state='wait'", (g,))
    zalo.post_due()
    st = {r["id"]: r for r in db.rows("SELECT id, zl_state, zl_error FROM fbp_posts")}
    assert st[p1]["zl_state"] == "done" and st[p2]["zl_state"] == "wait"                       # cùng nick: chờ đủ 60 phút giữa hai lượt
    assert st[p3]["zl_state"] == "failed" and "3 tiếng" in st[p3]["zl_error"]                  # quá giờ hẹn 3 tiếng: không đăng bù
    monkeypatch.setattr(config, "TEST_MODE", True)
    n = len(eng.posted)
    clock.set(datetime(2027, 1, 5, 11, 30))
    assert zalo.post_due() == 0 and len(eng.posted) == n
    r = login(client, "lead.t").post(f"/api/dangbai/zalo/post/{p2}/send", json={})
    assert r.status_code == 409 and "Bản thử" in r.json()["detail"] and len(eng.posted) == n
    assert db.one("SELECT zl_state FROM fbp_posts WHERE id=?", (p2,))["zl_state"] == "blocked"
    with pytest.raises(zalo.EngineError):
        zalo._post("/groups/post", {})


def _zl_post(pid, gids=("gr1",)):
    with db.cursor() as con:
        con.execute("UPDATE fbp_posts SET zl_account='acc-a', zl_groups=?, zl_state='wait' WHERE id=?",
                    (json.dumps([{"id": g, "name": f"Chợ sỉ {g[-1]}"} for g in gids]), pid))


def test_dang_nhom_zalo_chong_trung_tu_choi_va_ban(eng, client, clock):
    """Hết giờ chờ (máy Zalo có thể đã đăng): giữ mã chống trùng, gửi lại máy Zalo trả kết quả cũ — không đăng trùng, không tính 2 lượt.
    Máy Zalo từ chối hẳn (nick mất kết nối, đủ lượt, nhóm lạ): báo tiếng Việt, không tính lượt. Máy Zalo bận: để lượt sau, không tính lượt."""
    clock.set(datetime(2027, 1, 5, 10, 0))
    _img_file()
    db.set_meta("zl_cfg", json.dumps({"post_gap": 0, "post_cap": 5}))
    p1 = _post(at="2027-01-05T09:59")
    _zl_post(p1)
    eng.post_reply = "timeout"
    zalo.post_due()
    r1 = db.one("SELECT zl_state, zl_ref, zl_error FROM fbp_posts WHERE id=?", (p1,))
    assert r1["zl_state"] == "failed" and r1["zl_ref"] and "chưa trả lời kịp" in r1["zl_error"]
    assert db.one("SELECT COUNT(*) n FROM zl_posts WHERE post_id=?", (p1,))["n"] == 1            # có thể đã đăng: tính lượt
    eng.post_reply = None
    assert login(client, "lead.t").post(f"/api/dangbai/zalo/post/{p1}/send", json={}).status_code == 200
    assert eng.posted[-1]["externalRef"] == r1["zl_ref"]                                         # gửi lại cùng mã → máy Zalo trả kết quả cũ
    r1 = db.one("SELECT zl_state, zl_ref FROM fbp_posts WHERE id=?", (p1,))
    assert r1 == {"zl_state": "done", "zl_ref": ""}
    assert db.one("SELECT COUNT(*) n FROM zl_posts WHERE post_id=?", (p1,))["n"] == 1            # không tính lượt lần 2
    # từ chối hẳn: không tính lượt, câu tiếng Việt
    for reply, want in (((422, {"error": "account_not_connected"}), "mất kết nối"), ((429, {"error": "daily_limit"}), "đủ số lượt đăng nhóm"),
                        ((400, {"error": "unknown_groups", "groupIds": ["gr1"]}), "Chợ sỉ 1")):
        p = _post(at="2027-01-05T09:58")
        _zl_post(p)
        eng.post_reply = reply
        st, err = zalo.send_post(p)
        assert st == "failed" and want in err and "Máy Zalo báo lỗi" not in err
        assert db.one("SELECT COUNT(*) n FROM zl_posts WHERE post_id=?", (p,))["n"] == 0
    # bận: lịch để lượt sau (wait), người bấm nhận câu báo; không tính lượt
    p = _post(at="2027-01-05T09:57")
    _zl_post(p)
    eng.post_reply = (409, {"error": "engine_busy"})
    zalo.post_due()
    assert db.one("SELECT zl_state FROM fbp_posts WHERE id=?", (p,))["zl_state"] == "wait"
    r = login(client, "lead.t").post(f"/api/dangbai/zalo/post/{p}/send", json={})
    assert r.status_code == 409 and "Máy Zalo đang đăng bài khác" in r.json()["detail"]
    assert db.one("SELECT COUNT(*) n FROM zl_posts WHERE post_id=?", (p,))["n"] == 0
    # ảnh tải lên CRM không còn: báo lỗi, không gửi bài thiếu ảnh
    from app import files
    (files.DIR / IMG).unlink()
    eng.post_reply = None
    p = _post(at="2027-01-05T09:56")
    _zl_post(p)
    n = len(eng.posted)
    st, err = zalo.send_post(p)
    assert st == "failed" and "Ảnh tải lên của bài không còn" in err and len(eng.posted) == n
    assert zalo.err_vi("too_soon").startswith("Nick vừa đăng xong") and zalo.err_vi("la_lam") == "Máy Zalo báo lỗi: la_lam"


def test_bai_ket_dang_gui_duoc_go_ket(eng, client, clock):
    """Máy chủ khởi động lại giữa lúc gửi: bài không kẹt "đang gửi" mãi (lúc khởi động, hoặc quá SENDING_STALE phút); mã chống trùng giữ lại."""
    clock.set(datetime(2027, 1, 5, 10, 0))
    p1, p2 = _post(at="2027-01-05T09:00"), _post(at="2027-01-05T09:10")
    with db.cursor() as con:
        con.execute("UPDATE fbp_posts SET zl_account='acc-a', zl_groups='[]', zl_state='sending', zl_ref='crm-x', zl_try_at=? WHERE id=?", ("2027-01-05T09:30:00", p1))
        con.execute("UPDATE fbp_posts SET zl_account='acc-a', zl_groups='[]', zl_state='sending', zl_ref='crm-y', zl_try_at=? WHERE id=?", ("2027-01-05T09:55:00", p2))
    zalo.post_due()
    a, b = (db.one("SELECT zl_state, zl_ref, zl_error FROM fbp_posts WHERE id=?", (i,)) for i in (p1, p2))
    assert a["zl_state"] == "failed" and a["zl_ref"] == "crm-x" and "Không rõ đã gửi xong chưa" in a["zl_error"]
    assert b["zl_state"] == "sending"                                                          # mới gửi 5 phút: chưa đụng
    assert zalo.reset_sending() == 1 and db.one("SELECT zl_state FROM fbp_posts WHERE id=?", (p2,))["zl_state"] == "failed"   # lúc khởi động


def test_nick_dang_nhom_theo_pham_vi(eng, client, clock):
    """Trưởng nhóm chỉ dùng nick của team mình; bài nhóm của sale chỉ đăng bằng nick của chính sale đó (quản trị / quản lý: mọi nick)."""
    clock.set(datetime(2027, 1, 5, 8, 0))
    eng.groups["acc-b"] = [{"groupId": "grb", "name": "Nhóm B", "membersCount": 9}]
    lead = login(client, "lead.t")
    assert {n["account_id"] for n in lead.get("/api/dangbai/zalo").json()["nicks"]} == {"acc-a", "acc-b"}   # Team T, không có nick Team U
    assert lead.get("/api/dangbai/zalo/groups?account=acc-c").status_code == 404
    pid = _post(target="sale.a", status="draft")
    r = lead.put(f"/api/dangbai/zalo/post/{pid}", json={"account_id": "acc-b", "groups": [{"id": "grb"}]})
    assert r.status_code == 403 and "chính sale đó" in r.json()["detail"]
    assert lead.put(f"/api/dangbai/zalo/post/{pid}", json={"account_id": "acc-a", "groups": [{"id": "gr1"}]}).status_code == 200
    ad = login(client, "admin", "admin-test")
    assert ad.put(f"/api/dangbai/zalo/post/{pid}", json={"account_id": "acc-c", "groups": [{"id": "grc"}]}).status_code == 200
    assert [n["account_id"] for n in login(client, "mkt.a").get("/api/dangbai/zalo").json()["nicks"]] == []   # không có nick của mình


def test_bao_mat_ket_noi_nick_va_danh_dau_so_bao_tay(eng, client, clock):
    from app import live
    clock.set(datetime(2027, 1, 5, 15, 0))
    eng.status = [s for s in eng.status if s["accountId"] != "acc-b"] + [
        {"accountId": "acc-b", "status": "connected", "startedAt": U("2027-01-01T07:00"), "endedAt": U("2027-01-05T09:00"), "reason": ""},
        {"accountId": "acc-b", "status": "disconnected", "startedAt": U("2027-01-05T09:00"), "endedAt": None, "reason": "đăng xuất"}]
    next(a for a in eng.accounts if a["id"] == "acc-b")["status"] = "disconnected"
    n0 = live._seq[0]                     # hàng đợi tin tối đa 300: chạy chung nhiều tệp kiểm tra thì đã đầy — so theo số thứ tự, không theo độ dài
    r = zalo.pull()
    ev = [e for e in list(live._events) if e["seq"] > n0 and e["area"] == "zalo" and e.get("text")]
    assert r["offline_alerts"] == 1 and len(ev) == 1 and "Zalo B" in ev[0]["text"] and {"sale.b", "lead.t"} <= set(ev[0]["notify"])
    clock.set(datetime(2027, 1, 5, 15, 5))
    assert zalo.pull()["offline_alerts"] == 0                                                   # một lần / nick / ngày
    sb = login(client, "sale.b")
    assert sb.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale B", "item": "zl_greet", "value": 40}).status_code == 200
    assert _checks("Sale B")["zl_greet"]["auto_src"] == "nodata"                               # người chấm thấy: số báo tay lúc nick mất kết nối
    assert sb.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale B", "item": "fb_friend", "value": 3}).status_code == 200
    assert _checks("Sale B")["fb_friend"]["auto_src"] == ""
    with db.cursor() as con:                                                                    # KPI: lượt thiếu dữ liệu + phút mất kết nối cạnh %
        con.execute("UPDATE zl_daily SET nodata=2 WHERE d='2027-01-05' AND account_id='acc-b'")
        con.execute("INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,state) VALUES('acc-b','c1','m1','Sale B','2027-01-04','2027-01-04T09:00:00','ontime')")
        con.execute("INSERT OR IGNORE INTO zl_daily(d,account_id,sale,at) VALUES('2027-01-04','acc-b','Sale B','x')")
    clock.set(datetime(2027, 1, 6, 10, 0))
    row = {x["sale"]: x for x in login(client, "admin", "admin-test").get("/api/kpiscore?ym=2027-01").json()["rows"]}["Sale B"]
    assert row["reply_src"] == "zalo" and row["reply_nodata"] == 2 and row["reply_off"] >= 270


def test_bao_so_todo_moi_toi_da_30_phut(eng, client, clock):
    from app import live
    clock.set(datetime(2027, 1, 5, 9, 0))
    n0 = live._seq[0]                     # so theo số thứ tự tin (hàng đợi tối đa 300 có thể đã đầy)
    for i, at in enumerate(("09:05", "09:20", "09:35")):
        eng.msg(f"o{i}", "acc-a", f"c{i}", "self", f"2027-01-05T{at}")
        clock.set(datetime(2027, 1, 5, 9, 6) + timedelta(minutes=15 * i))
        zalo.pull()
    todo_ev = [e for e in list(live._events) if e["seq"] > n0 and e["area"] == "todo"]
    assert len(todo_ev) == 2                                                                    # 09:06 báo, 09:21 không (chưa đủ 30′), 09:36 báo
    zalo.pull(by="admin")
    assert len([e for e in list(live._events) if e["seq"] > n0 and e["area"] == "todo"]) == 2   # số không đổi: không báo
    eng.msg("o9", "acc-a", "c9", "self", "2027-01-05T09:40")
    clock.set(datetime(2027, 1, 5, 9, 41))
    zalo.pull(by="admin")
    assert len([e for e in list(live._events) if e["seq"] > n0 and e["area"] == "todo"]) == 3   # người bấm Lấy số ngay: báo ngay


def test_theo_sale_trung_binh_ngay_lam_viec(eng, client, clock):
    """Khoảng nhiều ngày: trung bình chia cho ngày làm việc đã qua (không chia cho Chủ nhật, ngày lễ, ngày nghỉ, hôm nay)."""
    clock.set(datetime(2027, 1, 11, 10, 0))                                                    # thứ 2
    zalo.pull()
    assert db.one("SELECT work_min FROM zl_daily WHERE d='2027-01-11' AND account_id='acc-a'")["work_min"] == 480   # 08:00–17:30 trừ trưa
    with db.cursor() as con:
        for d, wm, g in (("2027-01-04", 480, 2), ("2027-01-09", 480, 4), ("2027-01-10", 0, 0), ("2027-01-08", 0, 0)):   # 08: ngày nghỉ
            con.execute("INSERT OR REPLACE INTO zl_daily(d,account_id,sale,greet,work_min,at) VALUES(?,'acc-a','Sale A',?,?,'x')", (d, g, wm))
        con.execute("UPDATE zl_daily SET greet=1 WHERE d='2027-01-11' AND account_id='acc-a'")
    rows = {r["sale"]: r for r in login(client, "admin", "admin-test").get("/api/zalo?from=2027-01-04&to=2027-01-11").json()["rows"]}
    a = rows["Sale A"]
    assert a["greet"] == 7 and a["wdays"] == 2 and a["avg"]["greet"] == 3.0
    assert "/r.wdays" not in SRC and "r.avg" in SRC                                            # giao diện dùng trung bình của máy chủ


def test_nghi_nua_ngay_p2_tin_thu_hoi_va_ngay_bat_dau_to_do(client):
    add_user("sale.a", role="sale", dept="SALE", sale_name="Sale A")
    pid = add_person("Sale A", "sale.a", dept="SALE")
    with db.cursor() as con:
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,?,?)", (pid, "2027-01-05", "P2"))
        con.execute("INSERT INTO ts_reg(person_id,d,code) VALUES(?,?,?)", (pid, "2027-01-05", "PC"))          # P2 + đăng ký nghỉ chiều
        con.execute("INSERT INTO ts_days(person_id,d,kind,cin,cout) VALUES(?,?,?,?,?)", (pid, "2027-01-07", "P2", "13:35", "17:31"))   # P2, chấm công chiều
        con.execute("INSERT INTO ts_days(person_id,d,kind) VALUES(?,?,?)", (pid, "2027-01-08", "P2"))          # P2, không rõ buổi: buổi sáng
    H = zalo.Hours(zalo.cfg(), date(2027, 1, 1), date(2027, 1, 31), ["sale.a"])
    assert H.day("sale.a", date(2027, 1, 5)) == [(T("2027-01-05T08:00"), T("2027-01-05T12:00"))]
    assert H.day("sale.a", date(2027, 1, 7)) == [(T("2027-01-07T13:30"), T("2027-01-07T17:30"))]
    assert H.day("sale.a", date(2027, 1, 8)) == [(T("2027-01-08T08:00"), T("2027-01-08T12:00"))]
    L = [{"id": "k", "sender": "contact", "at": "2027-01-05T09:00:00"}, {"id": "s1", "sender": "self", "at": "2027-01-05T09:05:00", "deleted": 1},
         {"id": "s2", "sender": "self", "at": "2027-01-05T09:40:00"}]
    assert zalo.build_turns(L, set()) == [{"in_id": "k", "in_at": "2027-01-05T09:00:00", "out_at": "2027-01-05T09:40:00"}]   # tin thu hồi không là trả lời
    assert zalo._clean_cfg({"todo_from": "2026-12-26"})["todo_from"] == "2027-01-01"           # không tự điền vào tháng 12/2026


# ---------------------------------------------------------------------------
# Menu, quyền, trợ lý, giao diện
# ---------------------------------------------------------------------------
def test_menu_mang_xa_hoi_va_quyen(client):
    pages = {r["code"]: json.loads(r["pages"]) for r in db.rows("SELECT code, pages FROM roles")}
    assert all("zalo" in pages[c] for c in ("bgd", "lead", "sale"))
    assert not any("zalo" in pages[c] for c in ("accountant", "mkt", "kho", "hcns", "head")) and db.get_meta("zalo_page_v1") == "1"
    line = lambda s: next(x for x in SRC.splitlines() if x.startswith(s))   # noqa: E731
    assert "['zalo','Zalo sale','message']" in line("const PAGES=") and "['Mạng xã hội','zalo dangbai']" in line("const NAV_GROUPS=")
    assert "zalo:'#0068ff'" in line("const PAGE_COLOR=") and "dangbai,zalo,banner:bnGo}" in SRC
    assert "zalo:['zalo']" in line("const LIVE_PAGES=") and "zalo:'#zalo'" in line("const UX_LINK=")
    a = SRC.index("// Zalo sale (app/zalo.py)")
    code = SRC[a:SRC.index("// Đào tạo (app/training.py)", a)]
    assert not re.search(r"location\.reload|setInterval", code)                                 # không tự tải lại / vẽ lại trang
    assert "setTimeout(poll,2500)" in code and "live()" in code                                 # QR: chỉ hỏi lại khi hộp còn mở
    zk = dict(re.findall(r"(\w+):'(\w+)'", re.search(r"const ZS_KEY=\{([^}]*)\}", SRC).group(1)))
    assert zk == zalo.KEY_SRC and {v for v, _ in re.findall(r"\['(\w*)','([^']+)'\]", re.search(r"const ZS_SRC=\[(.*?)\];", SRC, re.S).group(1))} == {""} | set(zalo.ZSRC)
    assert "Nhóm to-do" not in code and "zsGrp" not in code and "todo-groups" not in SRC and "function tdoZ(" in SRC   # tab Nhóm to-do đã bỏ
    assert "function tdoZtxt(" in SRC and "${tdoZtxt(d,I)}" in SRC and "${tdoZ(d,i)[2]?'⚡ ':''}" in SRC
    from app import live, main_auth, notify
    assert main_auth.pages_for("/api/zalo/turns") == {"zalo"} and main_auth.pages_for("/api/dangbai/zalo/groups") == {"dangbai"}
    assert live.AREA_PAGES["zalo"] == {"zalo"} and live.area_of("/api/zalo/exempt") == "zalo" and notify.AREA_LINK["zalo"] == "#zalo"
    assert live.AREA_PAGES["todo"] == {"tasks", "overview"}                                    # "số to-do mới": chỉ người có trang To-do / Tổng quan
    assert "r.done" in code and "allow_change" in code           # QR: dừng hỏi khi xong, đổi Zalo phải xác nhận


def test_tro_ly_doc_so_zalo_khong_co_noi_dung():
    v = ai_view.VIEWS["zalo_sale"]
    assert v[0] == "/api/zalo" and v[2] == ["from", "to"] and "zalo_sale" not in ai_view.INTERNAL
    assert "Zalo sale" in ai_view.SO_TAY and "30 phút LÀM" in ai_view.SO_TAY


def test_khoa_va_dia_chi_lay_tu_bien_moi_truong_khi_chua_dan(client, monkeypatch):
    """Trên VPS khoá máy Zalo đặt sẵn trong biến môi trường (không ai phải dán khoá vào giao diện); khoá dán ở ⚙ vẫn được ưu tiên."""
    monkeypatch.setenv("ZL_BASE_URL", "http://zl-engine:3000/")
    monkeypatch.setenv("ZL_READ_KEY", "doc-" + "x" * 30)
    monkeypatch.setenv("ZL_SEND_KEY", "gui-" + "y" * 30)
    assert zalo.base_url() == "http://zl-engine:3000"
    assert zalo.read_key() == "doc-" + "x" * 30 and zalo.send_key() == "gui-" + "y" * 30
    assert zalo.configured()
    db.set_meta("zl_read_key", "dan-tren-giao-dien-" + "z" * 20)
    assert zalo.read_key().startswith("dan-tren-giao-dien-")
    monkeypatch.delenv("ZL_SEND_KEY")
    assert zalo.send_key() is None


def test_tin_cuoc_goi_thong_bao_lien_ket_hien_cau_doc_duoc():
    """Máy Zalo trả cuộc gọi / thông báo kết bạn / liên kết dạng JSON thô → trang Tin nhắn hiện câu tiếng Việt, không hiện JSON."""
    call = json.dumps({"title": "sendBubbleMessage", "description": "Cuộc gọi", "action": "recommened.calltime",
                       "params": json.dumps({"callId": 1, "duration": 4, "isCaller": 1, "calltype": 0})})
    assert zalo.pretty_msg("call", call) == ("call", "Gọi đi · 4 giây")
    missed = json.dumps({"action": "recommened.calltime", "params": json.dumps({"callId": 2, "duration": 0, "isCaller": 0, "calltype": 0})})
    assert zalo.pretty_msg("call", missed) == ("call", "Cuộc gọi nhỡ")
    longcall = json.dumps({"action": "recommened.calltime", "params": json.dumps({"callId": 3, "duration": 125, "isCaller": 1, "calltype": 1})})
    assert zalo.pretty_msg("call", longcall) == ("call", "Gọi đi · 2 phút 5 giây (video)")
    friend = json.dumps({"title": "Bạn vừa kết bạn với Khách Demo", "action": "msginfo.actionlist",
                         "params": json.dumps({"msg": {"vi": "%1$s đã đồng ý kết bạn", "en": "%1$s is now your friend"},
                                               "highLightsV2": [{"uid": "1", "dpn": "Khách Demo"}]})})
    assert zalo.pretty_msg("reminder", friend) == ("system", "Khách Demo đã đồng ý kết bạn")
    link = json.dumps({"title": "Bảng giá tháng 1", "href": "https://example.com/gia"})
    assert zalo.pretty_msg("link", link) == ("link", "Bảng giá tháng 1 — https://example.com/gia")
    assert zalo.pretty_msg("text", "Chào chị") == ("text", "Chào chị")
    assert zalo.pretty_msg("text", "{không phải json") == ("text", "{không phải json")


def test_anh_va_danh_thiep_giu_loai_khong_hien_duong_dan_tho():
    img = json.dumps({"title": "", "description": "", "href": "https://example.com/a.jpg", "thumb": "https://example.com/t.jpg"})
    assert zalo.pretty_msg("image", img) == ("image", "")
    card = json.dumps({"title": "Khách Demo", "description": "0900000000", "href": "https://example.com/u"})
    assert zalo.pretty_msg("contact_card", card) == ("contact_card", "Khách Demo")


# ---------------------------------------------------------------------------
# Tin nhắn: lọc loại hội thoại + thẻ phân loại Zalo; thẻ "không tính" lượt khách (⚙)
# ---------------------------------------------------------------------------
LB_VIP, LB_NB, LB_CD, LB_KH = "KHÁCH VIP", "Nội Bộ Cty", "NHÓM CỘNG ĐỒNG CHÀO HÀNG", "NHÓM KHÁCH HÀNG ĐANG ĐẢM NHẬN"


def _label_msgs(eng):
    """Nick acc-a: 3 chat riêng (c1 KHÁCH VIP, c2 chưa gắn thẻ, c3 Nội Bộ Cty) + 3 nhóm (g1 cộng đồng chào hàng, g2 khách đang đảm nhận, g3 chưa
    gắn thẻ); acc-b: 1 chat riêng của Sale B."""
    for i, (conv, th) in enumerate((("c1", "user"), ("c2", "user"), ("c3", "user"), ("g1", "group"), ("g2", "group"), ("g3", "group"))):
        eng.msg(f"x{i}", "acc-a", conv, "contact", f"2027-01-05T09:0{i}", thread=th)
    eng.msg("xb", "acc-b", "cb", "contact", "2027-01-05T09:00")
    eng.labels["acc-a"] = [{"labelId": 11, "name": LB_VIP, "color": "#E53935", "emoji": "⭐", "threads": ["uid-c1"]},
                           {"labelId": 12, "name": LB_NB, "color": "#1E88E5", "emoji": "", "threads": ["uid-c3"]},
                           {"labelId": 13, "name": LB_CD, "color": "red;background:url(https://x.example/a)", "emoji": "", "threads": ["uid-g1"]},
                           {"labelId": 14, "name": LB_KH, "color": "#43A047", "emoji": "", "threads": ["uid-g2"]}]
    eng.labels["acc-b"] = [{"labelId": 21, "name": "khách vip", "color": "#E53935", "emoji": "", "threads": ["uid-cb"]}]
    eng.unread = {"c1": 2, "c2": 0, "c3": 0, "g1": 5, "g2": 0, "g3": 1}


def _ids(r):
    return [c["id"] for c in r.json()["convs"]]


def test_tin_nhan_loc_loai_hoi_thoai_va_the_zalo(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    _label_msgs(eng)
    sa = login(client, "sale.a")
    r = sa.get("/api/zalo/convs?account=acc-a&fresh=1")
    d = r.json()
    assert r.status_code == 200 and _ids(r) == ["c3", "c2", "c1"] and d["kind"] == "user"           # mặc định: khách chat riêng, mới nhất trước
    assert d["kinds"] == {"user": {"n": 3, "unread": 1, "more": False}, "group": {"n": 3, "unread": 2, "more": False},
                          "all": {"n": 6, "unread": 3, "more": False}}
    convs = [c for c in eng.calls if c[1] == "/conversations"]
    assert sorted(c[2]["threadType"] for c in convs) == ["group", "user"] and {c[2]["limit"] for c in convs} == {"500"}
    lab = {x["name"]: x for x in d["labels"]}
    assert lab[LB_VIP] == {"id": "11", "name": LB_VIP, "color": "#E53935", "emoji": "⭐", "total": 1, "n": 1, "unread": 1}
    assert lab[LB_CD]["color"] == "" and lab[LB_CD]["n"] == 0                                      # màu lạ không vào CSS; thẻ nhóm: 0 trong chat riêng
    assert {c["id"]: c["labels"] for c in d["convs"]} == {"c1": ["11"], "c2": [], "c3": ["12"]} and d["untagged"] == {"n": 1, "unread": 0}
    assert d["labels_ok"] and d["convs"][0]["unread"] == 0 and "ext" not in d["convs"][0]
    assert db.one("SELECT ext_id, thread FROM zl_convs WHERE conv_id='c1'") == {"ext_id": "uid-c1", "thread": "user"}
    # đổi bộ lọc trong CONV_TTL giây: không hỏi lại máy Zalo
    eng.calls.clear()
    r = sa.get("/api/zalo/convs?account=acc-a&kind=group")
    assert _ids(r) == ["g2", "g3", "g1"]                                                         # tab Nhóm: nhóm khách (theo dõi trả lời) lên trước
    assert {c["id"]: c["role"] for c in r.json()["convs"]} == {"g2": "cust", "g3": "", "g1": "comm"}
    assert {c["id"]: c["role"] for c in sa.get("/api/zalo/convs?account=acc-a").json()["convs"]} == {"c1": "", "c2": "", "c3": ""}   # ⚙ chưa có thẻ nội bộ
    r = sa.get("/api/zalo/convs?account=acc-a&kind=all")
    assert _ids(r) == ["g3", "g2", "g1", "c3", "c2", "c1"] and r.json()["total"] == 6
    assert not [c for c in eng.calls if c[1] in ("/conversations", "/labels")]
    # thẻ: chỉ xem (không phân biệt hoa thường, nhiều thẻ = một trong các thẻ), kèm chưa gắn thẻ, ẩn thẻ
    assert _ids(sa.get("/api/zalo/convs?account=acc-a&lab=khách vip")) == ["c1"]
    assert _ids(sa.get("/api/zalo/convs?account=acc-a&lab=KHÁCH VIP&untagged=1")) == ["c2", "c1"]
    r = sa.get("/api/zalo/convs", params=[("account", "acc-a"), ("kind", "all"), ("lab", LB_VIP), ("lab", LB_KH)])
    assert _ids(r) == ["g2", "c1"] and r.json()["active"]["show"] == [LB_VIP, LB_KH]
    r = sa.get("/api/zalo/convs", params={"account": "acc-a", "kind": "all", "hide": LB_CD.lower()})
    d = r.json()
    assert _ids(r) == ["g3", "g2", "c3", "c2", "c1"] and d["active"]["hide"] == [LB_CD]
    assert d["kinds"]["group"] == {"n": 2, "unread": 1, "more": False} and d["kinds"]["all"]["n"] == 5   # số theo loại: sau khi ẩn thẻ
    assert {x["name"]: x["n"] for x in d["labels"]}[LB_CD] == 1                                    # số của thẻ đang ẩn vẫn hiện
    r = sa.get("/api/zalo/convs", params={"account": "acc-a", "lab": "Thẻ không có", "hide": LB_NB})
    assert _ids(r) == ["c2", "c1"] and r.json()["active"] == {"show": [], "hide": [LB_NB], "untagged": False}   # thẻ nick không có: bỏ qua
    # tìm không dấu theo tên / SĐT; danh sách cắt theo limit, total = số khớp
    assert _ids(sa.get("/api/zalo/convs?account=acc-a&kind=all&q=khach c2")) == ["c2"]
    assert _ids(sa.get("/api/zalo/convs?account=acc-a&kind=all&q=nhom g")) == ["g3", "g2", "g1"]   # Tất cả: mới nhất trước
    assert len(_ids(sa.get("/api/zalo/convs?account=acc-a&q=0911222"))) == 3
    r = sa.get("/api/zalo/convs?account=acc-a&kind=all&limit=2")
    assert _ids(r) == ["g3", "g2"] and r.json()["total"] == 6
    assert sa.get("/api/zalo/convs?account=acc-a&kind=xyz").json()["kind"] == "user"
    # fresh=1: hỏi lại máy Zalo
    eng.msg("x9", "acc-a", "c9", "contact", "2027-01-05T14:00")
    assert "c9" not in _ids(sa.get("/api/zalo/convs?account=acc-a"))
    assert _ids(sa.get("/api/zalo/convs?account=acc-a&fresh=1"))[0] == "c9"
    # phạm vi xem không đổi: sale không xem nick khác (không hỏi máy Zalo), kế toán / MKT không có trang
    eng.calls.clear()
    assert sa.get("/api/zalo/convs?account=acc-b&kind=all").status_code == 404 and sa.get("/api/zalo/labels?account=acc-b").status_code == 404
    assert not eng.calls
    lead = login(client, "lead.t")
    r = lead.get("/api/zalo/convs?account=acc-b&lab=KHÁCH VIP")
    assert _ids(r) == ["cb"] and r.json()["active"]["show"] == ["khách vip"]                    # thẻ nhớ theo tên: dùng chung cho các nick
    assert lead.get("/api/zalo/convs?account=acc-c").status_code == 404
    assert login(client, "ketoan").get("/api/zalo/labels?account=acc-a").status_code == 403
    assert login(client, "mkt.a").get("/api/zalo/convs?account=acc-a").status_code == 403


def test_may_zalo_cu_khong_co_the_van_loc_theo_loai(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    _label_msgs(eng)
    eng.label_api, eng.honor_thread = False, False                                            # bản cũ: không /labels, bỏ qua threadType
    sa = login(client, "sale.a")
    r = sa.get("/api/zalo/convs?account=acc-a&lab=KHÁCH VIP&hide=Nội Bộ Cty")
    d = r.json()
    assert r.status_code == 200 and _ids(r) == ["c3", "c2", "c1"] and not d["labels_ok"] and d["labels"] == []
    assert d["kinds"]["group"]["n"] == 3 and d["active"] == {"show": [], "hide": [], "untagged": False}
    assert _ids(sa.get("/api/zalo/convs?account=acc-a&kind=group")) == ["g3", "g2", "g1"]               # chưa có thẻ: mới nhất trước
    lb = sa.get("/api/zalo/labels?account=acc-a").json()
    assert lb["ok"] is False and lb["labels"] == []
    assert db.one("SELECT labels_ok, labels_at FROM zl_accounts WHERE account_id='acc-a'") == {"labels_ok": 0, "labels_at": "2027-01-05T15:00:00"}
    # máy Zalo có /labels nhưng /conversations chưa gửi labelIds: so mã hội thoại với các hội thoại của thẻ
    eng.label_api, eng.honor_thread, eng.conv_label_ids = True, True, False
    clock.set(datetime(2027, 1, 5, 15, 5))
    r = sa.get("/api/zalo/convs?account=acc-a&fresh=1&lab=khách vip")
    assert r.json()["labels_ok"] and _ids(r) == ["c1"]
    assert {c["id"]: c["labels"] for c in sa.get("/api/zalo/convs?account=acc-a&kind=group").json()["convs"]} == {"g3": [], "g2": ["14"], "g1": ["13"]}


def test_the_zalo_bo_nho_dem_va_lay_the_moi(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    _label_msgs(eng)
    sa = login(client, "sale.a")

    def lcalls():
        return [c[2] for c in eng.calls if c[1] == "/labels"]
    r = sa.get("/api/zalo/labels?account=acc-a").json()
    assert r["ok"] and [x["name"] for x in r["labels"]] == [LB_VIP, LB_NB, LB_CD, LB_KH] and r["labels"][0] == {
        "id": "11", "name": LB_VIP, "color": "#E53935", "emoji": "⭐", "count": 1}
    assert lcalls() == [{"accountId": "acc-a"}] and "threads" not in r["labels"][0]
    sa.get("/api/zalo/labels?account=acc-a")
    sa.get("/api/zalo/convs?account=acc-a")
    assert len(lcalls()) == 1                                                                  # trong 2 phút: dùng thẻ đã lưu
    clock.set(datetime(2027, 1, 5, 15, 2, 30))
    sa.get("/api/zalo/convs?account=acc-a")
    assert len(lcalls()) == 2                                                                  # quá 2 phút: đọc lại
    # Lấy thẻ mới: máy Zalo hỏi lại Zalo (refresh=1); bấm liền tay không hỏi lại
    eng.labels["acc-a"][1]["threads"].append("uid-c2")
    r = sa.get("/api/zalo/labels?account=acc-a&refresh=1").json()
    assert lcalls()[-1] == {"accountId": "acc-a", "refresh": "1"} and not r["throttled"] and r["labels"][1]["count"] == 2
    assert db.one("SELECT labels_ref FROM zl_accounts WHERE account_id='acc-a'")["labels_ref"] == "2027-01-05T15:02:30"
    n = len(lcalls())
    clock.set(datetime(2027, 1, 5, 15, 2, 40))
    assert sa.get("/api/zalo/labels?account=acc-a&refresh=1").json()["throttled"] and len(lcalls()) == n
    clock.set(datetime(2027, 1, 5, 15, 3, 0))
    assert not sa.get("/api/zalo/labels?account=acc-a&refresh=1").json()["throttled"] and len(lcalls()) == n + 1
    # máy Zalo lỗi: xem danh sách vẫn được (thẻ cũ); bấm Lấy thẻ mới thì báo lỗi
    eng.read = "khoa-khac-" + "z" * 20
    clock.set(datetime(2027, 1, 5, 15, 10))
    assert sa.get("/api/zalo/labels?account=acc-a").json()["labels"][0]["name"] == LB_VIP
    r = sa.get("/api/zalo/labels?account=acc-a&refresh=1")
    assert r.status_code == 502 and "401" in r.json()["detail"]


def test_the_khong_tinh_luot_khach_tra_loi_cham_va_kpi(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    ad = login(client, "admin", "admin-test")
    for bad in ({"skip_labels": ["x" * 101]}, {"skip_labels": [f"Thẻ {i}" for i in range(21)]}, {"skip_labels": {"a": 1}}, {"skip_labels": ["Nội\x07Bộ"]}):
        assert ad.post("/api/zalo/setup", json={"cfg": bad}).status_code == 400
    eng.msg("n1", "acc-a", "cn", "contact", "2027-01-05T09:00")                                # nội bộ: không trả lời
    eng.msg("k1", "acc-a", "ck", "contact", "2027-01-05T09:00")
    eng.msg("k2", "acc-a", "ck", "self", "2027-01-05T09:10")                                   # đúng hạn
    eng.msg("s1", "acc-a", "cs", "contact", "2027-01-05T09:00")                                # chậm, chưa trả lời
    eng.labels["acc-a"] = [{"labelId": 12, "name": "NỘI BỘ CTY", "color": "#1E88E5", "emoji": "", "threads": ["uid-cn"]},
                           {"labelId": 15, "name": "KHÁCH TEAM", "color": "", "emoji": "", "threads": []}]
    zalo.pull()
    assert {"accountId": "acc-a"} in [c[2] for c in eng.calls if c[1] == "/labels"]             # vòng lấy số luôn đọc thẻ (nhóm khách / cộng đồng / nội bộ)
    assert db.one("SELECT slow, ontime FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-a'") == {"slow": 2, "ontime": 1}   # ⚙ chưa chọn thẻ nội bộ
    r = ad.post("/api/zalo/setup", json={"cfg": {"skip_labels": " nội  bộ cty , Khách Team;Thẻ Gõ Sai"}})
    assert r.status_code == 200 and r.json()["cfg"]["skip_labels"] == ["nội bộ cty", "Khách Team", "Thẻ Gõ Sai"]
    assert r.json()["unknown_labels"] == ["Thẻ Gõ Sai"]                                          # chưa thấy trên nick nào: báo để kiểm tra tên
    st = {r["conv_id"]: (r["state"], r["skip_label"]) for r in db.rows("SELECT * FROM zl_turns")}
    assert st == {"cn": ("slow", "NỘI BỘ CTY"), "ck": ("ontime", ""), "cs": ("slow", "")}       # áp ngay khi lưu ⚙ (không cần lấy số)
    d5 = db.one("SELECT * FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-a'")
    assert (d5["slow"], d5["ontime"], d5["skipped"], d5["turns"]) == (1, 1, 1, 2)
    assert zalo.reply_days(["Sale A"], ["2027-01-05"]) == {("Sale A", "2027-01-05"): (1, 2)}      # KPI: lượt nội bộ không vào tử / mẫu
    row = {x["sale"]: x for x in ad.get("/api/zalo?from=2027-01-05&to=2027-01-05").json()["rows"]}["Sale A"]
    assert (row["slow"], row["waiting"], row["skipped"], row["pct"]) == (1, 1, 1, 50.0)          # không bao giờ là chậm / đang chờ
    t = {s: [x["conv_id"] for x in ad.get(f"/api/zalo/turns?from=2027-01-05&to=2027-01-05&state={s}").json()["turns"]] for s in ("late", "slow", "skip", "all")}
    assert (t["late"], t["slow"], t["skip"], set(t["all"])) == (["cs"], ["cs"], ["cn"], {"cn", "ck", "cs"})
    ov = ad.get("/api/zalo?from=2027-01-05&to=2027-01-05").json()
    assert ov["skip_labels"] == ["nội bộ cty", "Khách Team", "Thẻ Gõ Sai"] and ov["cust_rule"] == "thẻ có chữ «KHÁCH»"
    # ⚙ tên thẻ đang có trên các nick (chọn bằng ô tích): đọc lại thẻ đã quá 15 phút; auto = thẻ thuộc bộ mặc định (chữ KHÁCH / CỘNG ĐỒNG)
    clock.set(datetime(2027, 1, 5, 15, 21))
    eng.labels["acc-b"] = [{"labelId": 21, "name": "Nội bộ CTY", "color": "#1E88E5", "emoji": "", "threads": []},
                           {"labelId": 22, "name": "NHÓM CỘNG ĐỒNG CHÀO HÀNG", "color": "", "emoji": "", "threads": []}]
    names = ad.get("/api/zalo/setup?labels=1").json()["labels"]
    assert names["ok"] and {x["name"].lower(): (x["nicks"], x["auto"]["cust"], x["auto"]["comm"]) for x in names["names"]} == {
        "nội bộ cty": (2, False, False), "khách team": (1, True, False), "nhóm cộng đồng chào hàng": (1, False, True)}
    assert "labels" not in ad.get("/api/zalo/setup").json() or ad.get("/api/zalo/setup").json()["labels"] is None
    # thẻ gỡ khỏi hội thoại trên Zalo (lấy thẻ mới): lượt tính lại như thường
    eng.labels["acc-a"][0]["threads"] = []
    sa = login(client, "sale.a")
    clock.set(datetime(2027, 1, 5, 15, 22))
    sa.get("/api/zalo/labels?account=acc-a&refresh=1")
    assert db.one("SELECT skip_label FROM zl_turns WHERE conv_id='cn'")["skip_label"] == ""
    assert zalo.reply_days(["Sale A"], ["2027-01-05"]) == {("Sale A", "2027-01-05"): (1, 3)}
    assert db.one("SELECT slow, skipped FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-a'") == {"slow": 2, "skipped": 0}
    # gắn lại; bỏ thẻ khỏi ⚙ → áp ngay khi lưu (không cần lấy số)
    eng.labels["acc-a"][0]["threads"] = ["uid-cn"]
    clock.set(datetime(2027, 1, 5, 15, 23))
    sa.get("/api/zalo/labels?account=acc-a&refresh=1")
    assert db.one("SELECT skip_label FROM zl_turns WHERE conv_id='cn'")["skip_label"] == "NỘI BỘ CTY"
    ad = login(client, "admin", "admin-test")
    r = ad.post("/api/zalo/setup", json={"cfg": {"skip_labels": []}})
    assert r.json()["unknown_labels"] == [] and db.one("SELECT skip_label FROM zl_turns WHERE conv_id='cn'")["skip_label"] == ""
    assert zalo.reply_days(["Sale A"], ["2027-01-05"]) == {("Sale A", "2027-01-05"): (1, 3)}
    # tháng đã chốt KPI: giữ nguyên dù đổi ⚙ (bản chụp KPI ghi cả ba bộ thẻ)
    ad.post("/api/zalo/setup", json={"cfg": {"skip_labels": ["Nội Bộ Cty"]}})
    assert db.one("SELECT skip_label FROM zl_turns WHERE conv_id='cn'")["skip_label"] == "NỘI BỘ CTY"
    from app import kpi_total
    zc = kpi_total._zl_cfg()
    assert (zc["skip_labels"], zc["cust_labels"], zc["comm_labels"]) == (["Nội Bộ Cty"], None, None) and "group_gap" not in zc
    with db.cursor() as con:
        con.execute("INSERT INTO kpi_close(ym,data,closed_by,closed_at) VALUES('2027-01','{}','admin','2027-02-03T09:00')")
    ad.post("/api/zalo/setup", json={"cfg": {"skip_labels": []}})
    zalo.refresh_local(datetime(2027, 1, 5, 15, 30))
    assert db.one("SELECT skip_label FROM zl_turns WHERE conv_id='cn'")["skip_label"] == "NỘI BỘ CTY"
    assert zalo.reply_days(["Sale A"], ["2027-01-05"]) == {("Sale A", "2027-01-05"): (1, 2)}
    assert zalo.kpi_applies("2026-12") is False and zalo.kpi_applies("2027-01") is True       # KPI theo Zalo vẫn từ 01/2027


def test_the_khong_tinh_chi_ap_thang_nay_va_thang_truoc(client, clock):
    """Đánh dấu "không tính" áp cho tháng này + tháng trước (chưa chốt KPI) kể cả ngày đã chốt số Zalo: hội thoại gắn thẻ nội bộ → tên thẻ;
    lượt trong nhóm đã thôi gắn thẻ nhóm khách → "-" (nhóm còn thẻ thì giữ)."""
    _people()
    _acc("acc-a", "Zalo A", "sale.a", "uid-a")
    with db.cursor() as con:
        con.execute("INSERT INTO zl_convs(conv_id,account_id,thread,ext_id,name) VALUES('cn','acc-a','user','uid-cn','Nội bộ'),"
                    "('gq','acc-a','group','uid-gq','Nhóm cũ'),('gk','acc-a','group','uid-gk','Nhóm khách')")
        for d in ("2026-12-28", "2027-01-30", "2027-02-02"):
            con.execute("INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,state) VALUES('acc-a','cn',?,'Sale A',?,?,'slow')", ("m" + d, d, d + "T09:00:00"))
            con.execute("INSERT INTO zl_daily(d,account_id,sale,at) VALUES(?,'acc-a','Sale A','x')", (d,))
        for cv in ("gq", "gk"):
            con.execute("INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,state,thread) VALUES('acc-a',?,?,'Sale A','2027-01-30',"
                        "'2027-01-30T10:00:00','slow','group')", (cv, "t" + cv))
        con.execute("INSERT INTO zl_labels(account_id,label_id,name,threads) VALUES('acc-a','12','Nội Bộ Cty','[\"uid-cn\"]'),"
                    "('acc-a','14','NHÓM KHÁCH HÀNG ĐANG ĐẢM NHẬN','[\"uid-gk\"]')")
    db.set_meta("zl_cfg", json.dumps({"skip_labels": ["Nội Bộ Cty"]}))
    zalo.refresh_local(datetime(2027, 2, 3, 10, 0))
    assert {(r["conv_id"], r["d"]): r["skip_label"] for r in db.rows("SELECT conv_id, d, skip_label FROM zl_turns")} == {
        ("cn", "2026-12-28"): "", ("cn", "2027-01-30"): "Nội Bộ Cty", ("cn", "2027-02-02"): "Nội Bộ Cty",       # trước tháng trước: không đụng
        ("gq", "2027-01-30"): "-", ("gk", "2027-01-30"): ""}
    assert {r["d"]: (r["slow"], r["skipped"]) for r in db.rows("SELECT d, slow, skipped FROM zl_daily WHERE d>='2027-01-01'")} == {
        "2027-01-30": (1, 2), "2027-02-02": (0, 1), "2027-02-03": (0, 0)}
    assert zalo.reply_days(["Sale A"], ["2027-01-30"]) == {("Sale A", "2027-01-30"): (0, 1)}        # chỉ còn lượt của nhóm khách


def test_vai_tro_the_zalo_theo_cai_dat():
    """Ba bộ thẻ ở ⚙: nội bộ (thắng), nhóm khách (mặc định thẻ có chữ KHÁCH), nhóm cộng đồng (mặc định thẻ có chữ CỘNG ĐỒNG) — không phân biệt
    dấu, hoa thường; chọn thẻ cụ thể thì chỉ đúng các thẻ đó."""
    c = zalo._clean_cfg({})
    assert (c["skip_labels"], c["cust_labels"], c["comm_labels"]) == ([], None, None) and "group_gap" not in c and "photo_gap" not in c
    R = zalo.Rules(c)
    assert R.kinds("NHÓM KHÁCH HÀNG ĐANG ĐẢM NHẬN") == R.kinds("KHÁCH VIP") == R.kinds("khach a1") == R.kinds("KHÁCH TEAM") == {"cust"}
    assert R.kinds("NHÓM CỘNG ĐỒNG CHÀO HÀNG") == R.kinds("nhom cong dong") == {"comm"}
    assert R.kinds("K Team Khác") == R.kinds("Nội Bộ Cty") == R.kinds("") == set()
    R = zalo.Rules(zalo._clean_cfg({"skip_labels": ["KHÁCH TEAM", "nội bộ cty"]}))
    assert R.kinds("Khách  Team") == R.kinds("NỘI BỘ CTY") == {"skip"} and R.kinds("KHÁCH VIP") == {"cust"}       # nội bộ thắng
    c = zalo._clean_cfg({"cust_labels": "KHÁCH VIP; Nhóm A", "comm_labels": []})
    assert (c["cust_labels"], c["comm_labels"]) == (["KHÁCH VIP", "Nhóm A"], [])
    R = zalo.Rules(c)
    assert R.kinds("khách vip") == R.kinds("NHÓM A") == {"cust"} and R.kinds("NHÓM KHÁCH HÀNG ĐANG ĐẢM NHẬN") == R.kinds("NHÓM CỘNG ĐỒNG") == set()
    assert zalo._clean_cfg({"cust_labels": "auto", "comm_labels": None}) == zalo._clean_cfg({})
    assert zalo.rule_txt(None, "KHÁCH") == "thẻ có chữ «KHÁCH»" and zalo.rule_txt(["A", "B"], "x") == "thẻ «A», «B»" and zalo.rule_txt([], "x") == "(chưa chọn thẻ nào)"
    T = zalo.track_map([{"account_id": "a", "name": "KHÁCH VIP", "threads": '["g123", "u1"]'}, {"account_id": "a", "name": "Nội Bộ", "threads": ["u1"]},
                        {"account_id": "b", "name": "NHÓM CỘNG ĐỒNG", "threads": ["77"]}], zalo._clean_cfg({"skip_labels": ["Nội Bộ"]}))
    assert {("a", "123"), ("a", "g123")} <= T["cust"] and ("a", "u1") not in T["cust"] and T["excl"] == {("a", "u1"): "Nội Bộ"}
    assert T["has_comm"] == {"b"} and T["comm"] == {("b", "77")}
    assert zalo.is_comm(T, "a", "999") and not zalo.is_comm(T, "a", "123") and not zalo.is_comm(T, "a", "u1")   # nick a chưa có thẻ cộng đồng
    assert zalo.is_comm(T, "b", "77") and not zalo.is_comm(T, "b", "78")                                      # nick b: chỉ nhóm gắn thẻ
    assert T["cust_g"] == {("a", "123")}                                     # g<id> là nhóm; UID khách 1-1 của thẻ KHÁCH không vào fullGroupIds
    T = zalo.track_map([{"account_id": "a", "name": "KHÁCH VIP", "threads": '["u2", "55", "66"]', "groups": '["55"]'}], zalo._clean_cfg({}), {("a", "66")})
    assert T["cust"] == {("a", "u2"), ("a", "55"), ("a", "66")} and T["cust_g"] == {("a", "55"), ("a", "66")}   # groups máy Zalo + nhóm CRM đã biết


def test_luong_doc_tin_nhom_khach():
    """Đọc /messages: groupSelfOnly + fullGroupIds = chỉ id nhóm khách; quá 400 nhóm thì chia theo nick; máy Zalo < 3.3.4-lb.4 như cũ."""
    assert zalo._ver("3.3.4-lb.5") == (3, 3, 4, 5) and zalo._ver("3.3.4") == (3, 3, 4, 0) and zalo._ver(None) == zalo._ver("abc") == (0,)
    assert zalo._ver("3.3.4-lb.4") >= zalo.FULL_GROUPS_VER > zalo._ver("3.3.4-lb.3") and zalo._ver("3.4.0") > zalo.FULL_GROUPS_VER
    assert zalo._streams({}, ["a"], True) == [{"groupSelfOnly": 1}]
    assert zalo._streams({"a": {"g2", "g1"}, "b": {"g1"}}, ["a", "b"], True) == [{"groupSelfOnly": 1, "fullGroupIds": "g1,g2"}]
    assert zalo._streams({"a": {"g1"}}, ["a"], False) == [{}] and zalo._streams({}, ["a"], False) == [{"groupSelfOnly": 1}]
    S = zalo._streams({"a": {f"{i:04d}" for i in range(401)}, "b": {"x1"}}, ["a", "b", "c"], True)
    assert [(x.get("accountId"), x.get("threadType"), len(x["fullGroupIds"].split(",")) if "fullGroupIds" in x else 0) for x in S] == [
        ("a", None, 400), ("a", "group", 1), ("b", None, 1), ("c", None, 0)] and all(x["groupSelfOnly"] == 1 for x in S)


def test_nhom_cong_dong_dem_so_nhom_va_zalo_ca_nhan_bo_noi_bo(eng, client, clock):
    """Nhóm cộng đồng Zalo = số nhóm cộng đồng khác nhau sale nhắn / đăng trong ngày (nhắn nhiều lần một nhóm = 1); nick có thẻ nhóm cộng đồng
    thì chỉ nhóm gắn thẻ đó, chưa có thì mọi nhóm trừ nhóm khách / nội bộ. Zalo cá nhân bỏ hội thoại gắn thẻ nội bộ."""
    clock.set(datetime(2027, 1, 5, 15, 0))
    CD, KH, NB = "NHÓM CỘNG ĐỒNG CHÀO HÀNG", "NHÓM KHÁCH HÀNG ĐANG ĐẢM NHẬN", "Nội Bộ Cty"
    eng.labels["acc-a"] = [{"labelId": 1, "name": CD, "threads": ["uid-gc1", "uid-gc2", "uid-gn"]}, {"labelId": 2, "name": KH, "threads": ["uid-gk"]},
                           {"labelId": 3, "name": NB, "threads": ["uid-gn", "uid-cn"]}]
    eng.labels["acc-b"] = [{"labelId": 4, "name": "khách vip", "threads": ["uid-gbk"]}, {"labelId": 5, "name": NB, "threads": ["uid-gbn"]},
                           {"labelId": 6, "name": "NHÓM SỈ", "threads": ["uid-gb1"]}]
    for i, g in enumerate(("gc1", "gc1", "gc2", "go", "gk", "gn")):
        eng.msg(f"a{i}", "acc-a", g, "self", f"2027-01-05T09:0{i}", thread="group")
    eng.msg("a9", "acc-a", "gc2", "self", "2027-01-05T10:00", via="automation", thread="group")   # bài đăng qua Đăng bài: cùng nhóm, vẫn 1
    for i, g in enumerate(("gb1", "gb2", "gb2", "gbk", "gbn")):
        eng.msg(f"b{i}", "acc-b", g, "self", f"2027-01-05T09:0{i}", thread="group")
    for i, cv in enumerate(("c1", "c2", "cn")):
        eng.msg(f"p{i}", "acc-a", cv, "self", f"2027-01-05T11:0{i}")

    def vals():
        dd = {r["account_id"]: r for r in db.rows("SELECT * FROM zl_daily WHERE d='2027-01-05'")}
        return dd["acc-a"]["cgroups"], dd["acc-b"]["cgroups"], dd["acc-a"]["greet"], _checks("Sale A")["zl_group"]["value"], \
            _checks("Sale B")["zl_group"]["value"], _checks("Sale A")["zl_greet"]["value"]
    zalo.pull()
    assert vals() == (3, 3, 3, 3.0, 3.0, 3.0)          # ⚙ chưa có thẻ nội bộ: gn / gbn là nhóm thường, cn là khách
    ad = login(client, "admin", "admin-test")
    assert ad.post("/api/zalo/setup", json={"cfg": {"skip_labels": [NB]}}).status_code == 200
    assert vals() == (2, 2, 2, 2.0, 2.0, 2.0)          # áp ngay: acc-a gc1 + gc2; acc-b (chưa có thẻ cộng đồng) gb1 + gb2; Zalo cá nhân c1 + c2
    assert login(client, "sale.a").get("/api/zalo").json()["rows"][0]["group"] == 2
    d = login(client, "sale.a").get("/api/todo?d=2027-01-05").json()
    assert "«Nội Bộ Cty»" in d["zdefs"]["group"] and "«Nội Bộ Cty»" in d["zdefs"]["greet"]       # định nghĩa ở tên cột / ô To-do
    ad = login(client, "admin", "admin-test")
    for bad in ({"comm_labels": ["x" * 101]}, {"cust_labels": {"a": 1}}, {"comm_labels": [f"T{i}" for i in range(21)]}):
        assert ad.post("/api/zalo/setup", json={"cfg": bad}).status_code == 400
    r = ad.post("/api/zalo/setup", json={"cfg": {"comm_labels": ["nhóm sỉ", "Thẻ Lạ"]}})
    assert r.status_code == 200 and r.json()["cfg"]["comm_labels"] == ["nhóm sỉ", "Thẻ Lạ"] and r.json()["unknown_labels"] == ["Thẻ Lạ"]
    assert vals()[:2] == (3, 1)                        # chọn thẻ cụ thể: acc-a không còn thẻ cộng đồng → gc1, gc2, go; acc-b chỉ gb1
    assert "«nhóm sỉ»" in login(client, "sale.a").get("/api/todo?d=2027-01-05").json()["zdefs"]["group"]
    ad = login(client, "admin", "admin-test")
    assert ad.post("/api/zalo/setup", json={"cfg": {"comm_labels": None}}).json()["cfg"]["comm_labels"] is None
    assert vals()[:2] == (2, 2)


def test_nhom_khach_theo_doi_tra_loi(eng, client, clock):
    """Nhóm gắn thẻ nhóm khách: tin của thành viên không phải nick công ty là tin khách (senderUid khác mọi zaloUid), sale trả lời trong 30 phút
    làm việc như chat 1-1; tin nick công ty khác không mở lượt mà đóng lượt đang chờ (công ty đã trả lời) — trừ bài tự đăng của nick đó và tin
    đã thu hồi. Nhóm cộng đồng / nhóm khác: không lưu tin thành viên, không có lượt; chỉ id nhóm khách vào fullGroupIds.
    Nhóm vừa gắn thẻ: đọc lại tin của nhóm từ đầu ngày; thôi gắn thẻ: lượt ngày chưa chốt tính lại (lượt đã miễn giữ, đánh dấu không tính)."""
    clock.set(datetime(2027, 1, 5, 8, 0))
    eng.labels["acc-a"] = [{"labelId": 31, "name": "NHÓM KHÁCH HÀNG ĐANG ĐẢM NHẬN", "color": "#43A047", "emoji": "", "threads": ["uid-gk"]},
                           {"labelId": 32, "name": "NHÓM CỘNG ĐỒNG CHÀO HÀNG", "color": "#E53935", "emoji": "", "threads": ["uid-gc"]}]
    G = {"thread": "group"}
    eng.msg("k1", "acc-a", "gk", "contact", "2027-01-05T09:00", uid="kh-1", **G)               # khách hỏi
    eng.msg("k2", "acc-a", "gk", "contact", "2027-01-05T09:05", uid="uid-acc-b", **G)          # nick công ty khác trả lời: công ty đã trả lời (5′)
    eng.msg("k3", "acc-a", "gk", "contact", "2027-01-05T09:08", uid="kh-2", **G)               # khách khác hỏi: lượt mới
    eng.msg("k3b", "acc-a", "gk", "contact", "2027-01-05T09:10", uid="kh-1", **G)              # khách nhắn tiếp: cùng lượt
    eng.msg("k4", "acc-a", "gk", "self", "2027-01-05T09:20", **G)                              # sale trả lời: 12′ đúng hạn
    eng.msg("k5", "acc-a", "gk", "contact", "2027-01-05T10:00", uid="uid-acc-b", **G)          # chỉ nick công ty nhắn: không mở lượt
    eng.msg("k6", "acc-a", "gk", "contact", "2027-01-05T10:30", uid="kh-1", **G)               # chưa trả lời → chậm
    eng.msg("b1", "acc-b", "gkb", "self", "2027-01-05T10:40", via="automation", ext="uid-gk", **G)   # nick B tự đăng bài vào nhóm…
    eng.msg("k7", "acc-a", "gk", "contact", "2027-01-05T10:40", uid="uid-acc-b", **G)          # …nick A thấy bài đó: không phải trả lời
    eng.msg("k8", "acc-a", "gk", "contact", "2027-01-05T10:45", uid="uid-acc-b", deleted=True, **G)  # tin nick B đã thu hồi: không phải trả lời
    eng.msg("c1", "acc-a", "gc", "contact", "2027-01-05T09:00", uid="kh-9", **G)               # nhóm cộng đồng: không lưu
    eng.msg("c2", "acc-a", "gc", "self", "2027-01-05T09:30", **G)
    eng.msg("o1", "acc-a", "go", "contact", "2027-01-05T09:00", uid="kh-8", **G)               # nhóm chưa gắn thẻ: không lưu
    eng.msg("o2", "acc-a", "go", "self", "2027-01-05T11:00", **G)
    eng.msg("u1", "acc-a", "cu", "contact", "2027-01-05T09:00")                                # chat 1-1 vẫn như cũ
    eng.msg("u2", "acc-a", "cu", "self", "2027-01-05T09:10")
    clock.set(datetime(2027, 1, 5, 15, 0))
    zalo.pull()
    mc = [c[2] for c in eng.calls if c[1] == "/messages"]
    assert len(mc) == 2 and (mc[0]["groupSelfOnly"], mc[0]["fullGroupIds"]) == ("1", "uid-gk")  # chỉ nhóm khách đủ tin, nhóm khác chỉ tin của nick
    assert (mc[1]["accountId"], mc[1]["threadType"], mc[1]["fullGroupIds"]) == ("acc-a", "group", "uid-gk")   # lần đầu theo dõi: đọc bù nhóm
    assert {m["id"] for m in db.rows("SELECT id FROM zl_msgs")} == {"k1", "k2", "k3", "k3b", "k4", "k5", "k6", "k7", "k8", "b1", "c2", "o2", "u1", "u2"}
    assert db.one("SELECT sender_uid FROM zl_msgs WHERE id='k2'")["sender_uid"] == "uid-acc-b"
    assert json.loads(db.one("SELECT grp_track FROM zl_accounts WHERE account_id='acc-a'")["grp_track"]) == ["uid-gk"]
    st = [(r["conv_id"], r["state"], r["wmin"], r["thread"], r["in_at"][11:16], (r["out_at"] or "")[11:16])
          for r in db.rows("SELECT * FROM zl_turns ORDER BY conv_id, in_at")]
    assert st == [("cu", "ontime", 10, "user", "09:00", "09:10"), ("gk", "ontime", 5, "group", "09:00", "09:05"),
                  ("gk", "ontime", 12, "group", "09:08", "09:20"), ("gk", "slow", 180, "group", "10:30", "")]   # 10:30 → 15:00 trừ nghỉ trưa
    d5 = db.one("SELECT * FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-a'")
    assert (d5["ontime"], d5["slow"], d5["cgroups"]) == (3, 1, 1)                                # nhóm cộng đồng: chỉ gc (go chưa gắn thẻ, gk là nhóm khách)
    ad = login(client, "admin", "admin-test")
    t = ad.get("/api/zalo/turns?from=2027-01-05&to=2027-01-05&state=late").json()["turns"]
    assert [(x["contact"], x["thread"], x["state"]) for x in t] == [("Nhóm gk", "group", "slow")]
    assert zalo.reply_days(["Sale A"], ["2027-01-05"]) == {("Sale A", "2027-01-05"): (3, 4)}
    # gắn thẻ nhóm khách cho go (sale bấm Lấy thẻ mới): lượt sau đọc lại tin của go từ đầu ngày
    eng.labels["acc-a"][0]["threads"].append("uid-go")
    clock.set(datetime(2027, 1, 5, 15, 2))
    assert login(client, "sale.a").get("/api/zalo/labels?account=acc-a&refresh=1").status_code == 200
    eng.calls.clear()
    clock.set(datetime(2027, 1, 5, 15, 5))
    zalo.pull()
    bf = [c[2] for c in eng.calls if c[1] == "/messages" and c[2].get("accountId") == "acc-a"]
    assert len(bf) == 1 and bf[0]["threadType"] == "group" and bf[0]["from"] == U("2027-01-05T00:00")[:19] + ".000Z" and "capturedAfter" not in bf[0]
    assert (bf[0]["groupSelfOnly"], bf[0]["fullGroupIds"]) == ("1", "uid-go")                    # chỉ nhóm mới gắn thẻ, không kéo cả tin nhóm cộng đồng
    assert [c[2]["fullGroupIds"] for c in eng.calls if c[1] == "/messages" and "accountId" not in c[2]] == ["uid-gk,uid-go"]
    assert db.one("SELECT 1 x FROM zl_msgs WHERE id='o1'") and not db.one("SELECT 1 x FROM zl_msgs WHERE id='c1'")
    assert db.one("SELECT state, wmin FROM zl_turns WHERE conv_id='go'") == {"state": "slow", "wmin": 120}
    eng.calls.clear()
    clock.set(datetime(2027, 1, 5, 15, 10))
    zalo.pull()
    assert len([c for c in eng.calls if c[1] == "/messages"]) == 1                                # đã đọc: không đọc lại nhóm
    # miễn lượt chậm của gk rồi thôi gắn thẻ gk: lượt ngày chưa chốt tính lại — lượt thường bỏ, lượt đã miễn giữ và đánh dấu không tính
    tid = db.one("SELECT id FROM zl_turns WHERE conv_id='gk' AND state='slow'")["id"]
    assert login(client, "lead.t").post("/api/zalo/exempt", json={"id": tid, "note": "Khách hỏi chung trong nhóm"}).status_code == 200
    eng.labels["acc-a"][0]["threads"] = ["uid-go"]
    clock.set(datetime(2027, 1, 5, 15, 12))
    login(client, "sale.a").get("/api/zalo/labels?account=acc-a&refresh=1")
    assert [(r["state"], r["exempt"], r["skip_label"]) for r in db.rows("SELECT * FROM zl_turns WHERE conv_id='gk'")] == [("slow", 1, "-")]
    assert zalo.reply_days(["Sale A"], ["2027-01-05"]) == {("Sale A", "2027-01-05"): (1, 2)}      # cu + go
    r = [x for x in ad.get("/api/zalo/turns?from=2027-01-05&to=2027-01-05&state=skip").json()["turns"]]
    assert [(x["conv_id"], x["skip_label"]) for x in r] == [("gk", "-")]
    # phạm vi xem không đổi: sale khác không thấy lượt nhóm của nick này
    assert login(client, "sale.b").get("/api/zalo/turns?from=2027-01-05&to=2027-01-05&state=all").json()["turns"] == []


def test_khong_co_nhom_khach_chi_doc_tin_cua_nick_trong_nhom(eng, clock):
    """Không nick nào có nhóm khách: vẫn chỉ đọc tin của chính nick trong nhóm (groupSelfOnly), không đọc lại nhóm."""
    clock.set(datetime(2027, 1, 5, 15, 0))
    eng.labels["acc-a"] = [{"labelId": 32, "name": "NHÓM CỘNG ĐỒNG CHÀO HÀNG", "threads": ["uid-gc"]}]
    eng.msg("c1", "acc-a", "gc", "contact", "2027-01-05T09:00", thread="group")
    eng.msg("c2", "acc-a", "gc", "self", "2027-01-05T09:30", thread="group")
    zalo.pull()
    mc = [c[2] for c in eng.calls if c[1] == "/messages"]
    assert len(mc) == 1 and mc[0]["groupSelfOnly"] == "1"
    assert {m["id"] for m in db.rows("SELECT id FROM zl_msgs")} == {"c2"} and not db.rows("SELECT * FROM zl_turns")



def test_the_khach_1_1_khong_keo_tin_nhom_cong_dong(eng, client, clock):
    """Thẻ KHÁCH VIP chỉ gắn khách 1-1 (không có nhóm khách nào): vẫn groupSelfOnly, không fullGroupIds, không đọc bù nhóm — UID khách 1-1
    không bao giờ thành "nhóm khách" (cả lúc chốt ngày)."""
    clock.set(datetime(2027, 1, 5, 15, 0))
    eng.labels["acc-a"] = [{"labelId": 3, "name": "KHÁCH VIP", "threads": ["uid-cu"]},
                           {"labelId": 32, "name": "NHÓM CỘNG ĐỒNG CHÀO HÀNG", "threads": ["uid-gc"]}]
    eng.labels["acc-b"] = [{"labelId": 9, "name": "KHÁCH A", "threads": ["uid-cb"]}]
    G = {"thread": "group"}
    for i in range(5):
        eng.msg(f"c{i}", "acc-a", "gc", "contact", f"2027-01-05T09:0{i}", uid=f"kh-{i}", **G)     # luồng tin nhóm cộng đồng: không kéo về
    eng.msg("c9", "acc-a", "gc", "self", "2027-01-05T09:30", **G)
    eng.msg("u1", "acc-a", "cu", "contact", "2027-01-05T09:00")
    eng.msg("u2", "acc-a", "cu", "self", "2027-01-05T09:40")
    eng.msg("b1", "acc-b", "cb", "contact", "2027-01-05T10:00")
    zalo.pull()
    mc = [c[2] for c in eng.calls if c[1] == "/messages"]
    assert len(mc) == 1 and mc[0]["groupSelfOnly"] == "1" and "fullGroupIds" not in mc[0]
    assert {m["id"] for m in db.rows("SELECT id FROM zl_msgs")} == {"c9", "u1", "u2", "b1"}
    assert all(json.loads(r["grp_track"] or "[]") == [] for r in db.rows("SELECT grp_track FROM zl_accounts"))
    assert [(r["conv_id"], r["state"]) for r in db.rows("SELECT * FROM zl_turns ORDER BY conv_id")] == [("cb", "slow"), ("cu", "slow")]
    eng.calls.clear()                                                                            # chốt ngày: cũng chỉ groupSelfOnly
    zalo.pull(close_days=[date(2027, 1, 5)])
    mc = [c[2] for c in eng.calls if c[1] == "/messages"]
    assert mc and all(c["groupSelfOnly"] == "1" and "fullGroupIds" not in c for c in mc)


def test_doc_bu_nhom_moi_gan_the_doc_tiep_khi_chua_het(eng, client, clock, monkeypatch):
    """Nhóm vừa gắn thẻ nhóm khách: đọc bù chỉ tin nhóm của nick + đủ tin nhóm mới (groupSelfOnly + fullGroupIds); luồng bài của nick lấp đầy
    các trang thì lượt sau đọc tiếp từ con trỏ — nhóm chỉ vào grp_track khi đã đọc hết, tin khách cũ không bao giờ mất."""
    monkeypatch.setattr(zalo, "PAGE", 5)
    monkeypatch.setattr(zalo, "BACKFILL_PAGES", 2)
    clock.set(datetime(2027, 1, 5, 15, 0))
    G = {"thread": "group"}
    eng.labels["acc-a"] = [{"labelId": 32, "name": "NHÓM CỘNG ĐỒNG CHÀO HÀNG", "threads": ["uid-gc"]}]
    for i in range(20):                                                                          # sale đăng nhiều vào nhóm cộng đồng (lưu từ sáng)
        at = (datetime(2027, 1, 5, 8, 0) + timedelta(minutes=i)).isoformat(timespec="minutes")
        eng.msg(f"p{i:02d}", "acc-a", "gc", "self", at, cap=at, **G)
        eng.msg(f"q{i:02d}", "acc-a", "gc", "contact", at, cap=at, uid=f"kh-c{i}", **G)          # thành viên nhóm cộng đồng
    eng.msg("k1", "acc-a", "gk", "contact", "2027-01-05T09:00", cap="2027-01-05T09:00", uid="kh-1", **G)   # khách hỏi trong nhóm chưa gắn thẻ
    zalo.pull()
    assert not db.one("SELECT 1 x FROM zl_msgs WHERE id='k1'")
    eng.labels["acc-a"].append({"labelId": 31, "name": "NHÓM KHÁCH HÀNG ĐANG ĐẢM NHẬN", "threads": ["uid-gk"]})
    clock.set(datetime(2027, 1, 5, 15, 2))
    assert login(client, "sale.a").get("/api/zalo/labels?account=acc-a&refresh=1").status_code == 200
    seen = []
    for k in range(3):
        eng.calls.clear()
        clock.set(datetime(2027, 1, 5, 15, 5 + 5 * k))
        zalo.pull()
        bf = [c[2] for c in eng.calls if c[1] == "/messages" and c[2].get("accountId") == "acc-a"]
        assert bf and all((c["threadType"], c["groupSelfOnly"], c["fullGroupIds"]) == ("group", "1", "uid-gk") for c in bf)
        assert all(c["from"] == U("2027-01-05T00:00")[:19] + ".000Z" for c in bf)
        seen.append((bool(db.one("SELECT 1 x FROM zl_msgs WHERE id='k1'")),
                     json.loads(db.one("SELECT grp_track FROM zl_accounts WHERE account_id='acc-a'")["grp_track"]),
                     "bf" in json.loads(db.get_meta("zl_cursor"))))
    assert seen == [(False, [], True), (False, [], True), (True, ["uid-gk"], False)]            # 21 tin / 10 mỗi lượt: lượt thứ 3 mới tới k1
    assert db.one("SELECT state FROM zl_turns WHERE conv_id='gk'")["state"] == "slow"
    assert not db.one("SELECT 1 x FROM zl_msgs WHERE id LIKE 'q%'")                              # tin thành viên nhóm cộng đồng không bao giờ lưu
    eng.calls.clear()
    clock.set(datetime(2027, 1, 5, 15, 25))
    zalo.pull()
    assert not [c for c in eng.calls if c[1] == "/messages" and c[2].get("accountId")]             # đã đọc hết: không đọc bù nữa


def test_qua_400_nhom_khach_chia_theo_nick_va_may_zalo_cu(eng, client, clock, monkeypatch):
    """Nhiều nhóm khách hơn trần fullGroupIds: đọc theo từng nick. Máy Zalo < 3.3.4-lb.4: có nhóm khách thì đọc cả tin nhóm như trước."""
    monkeypatch.setattr(zalo, "FULL_GROUPS_MAX", 1)
    clock.set(datetime(2027, 1, 5, 15, 0))
    G = {"thread": "group"}
    eng.labels["acc-a"] = [{"labelId": 31, "name": "NHÓM KHÁCH", "threads": ["uid-ga", "uid-gz"]}]
    eng.labels["acc-b"] = [{"labelId": 41, "name": "NHÓM KHÁCH", "threads": ["uid-gb"]}]
    eng.msg("a1", "acc-a", "ga", "contact", "2027-01-05T09:00", uid="kh-1", **G)
    eng.msg("z1", "acc-a", "gz", "contact", "2027-01-05T09:00", uid="kh-3", **G)
    eng.msg("b1", "acc-b", "gb", "contact", "2027-01-05T09:00", uid="kh-2", **G)
    eng.msg("x1", "acc-b", "gx", "contact", "2027-01-05T09:00", uid="kh-9", **G)                # nhóm chưa gắn thẻ: không lưu
    zalo.pull()
    mc = [c[2] for c in eng.calls if c[1] == "/messages"]
    by = {(c.get("accountId"), c.get("threadType"), c.get("fullGroupIds")) for c in mc}
    assert {("acc-a", None, "uid-ga"), ("acc-a", "group", "uid-gz"), ("acc-b", None, "uid-gb"), ("acc-c", None, None), ("acc-x", None, None)} <= by
    assert all(c.get("accountId") and c["groupSelfOnly"] == "1" and len((c.get("fullGroupIds") or "x").split(",")) == 1 for c in mc)
    assert {m["id"] for m in db.rows("SELECT id FROM zl_msgs")} == {"a1", "z1", "b1"}
    # máy Zalo bản cũ: không hiểu fullGroupIds → đọc cả tin nhóm (CRM chỉ giữ tin nhóm khách), không có nhóm khách thì groupSelfOnly
    eng.version = "3.3.4-lb.2"
    eng.msg("a2", "acc-a", "ga", "contact", "2027-01-05T15:01", uid="kh-1", **G)
    eng.msg("x2", "acc-b", "gx", "contact", "2027-01-05T15:01", uid="kh-9", **G)
    eng.calls.clear()
    clock.set(datetime(2027, 1, 5, 15, 5))
    zalo.pull()
    mc = [c[2] for c in eng.calls if c[1] == "/messages"]
    main = [c for c in mc if not c.get("accountId")]
    assert len(main) == 1 and "groupSelfOnly" not in main[0] and not [c for c in mc if "fullGroupIds" in c]
    assert {m["id"] for m in db.rows("SELECT id FROM zl_msgs")} == {"a1", "a2", "z1", "b1"}


def test_ten_the_dai_dau_phay_ky_tu_dieu_khien_luu_duoc(eng, client, clock):
    """Tên thẻ ⚙ cho tick là lưu được: cùng giới hạn LABEL_NAME_MAX với thẻ đọc từ máy Zalo; ký tự điều khiển trong tên thẻ máy Zalo bị bỏ;
    tên có dấu phẩy (phần tử mảng) giữ nguyên; chuỗi gõ tay tách ở , ; xuống dòng."""
    clock.set(datetime(2027, 1, 5, 15, 0))
    long = "KHÁCH " + "x" * 80
    eng.labels["acc-a"] = [{"labelId": 1, "name": long, "threads": []}, {"labelId": 2, "name": "Nội\x01 Bộ, Cty", "threads": []},
                           {"labelId": 3, "name": "y" * 150, "threads": []}]
    zalo.pull()
    names = sorted(r["name"] for r in db.rows("SELECT name FROM zl_labels"))
    assert names == sorted([long, "Nội Bộ, Cty", "y" * zalo.LABEL_NAME_MAX])
    ad = login(client, "admin", "admin-test")
    r = ad.post("/api/zalo/setup", json={"cfg": {"skip_labels": ["Nội Bộ, Cty", "y" * zalo.LABEL_NAME_MAX], "cust_labels": [long]}})
    assert r.status_code == 200, r.text
    c = r.json()["cfg"]
    assert c["skip_labels"] == ["Nội Bộ, Cty", "y" * zalo.LABEL_NAME_MAX] and c["cust_labels"] == [long] and r.json()["unknown_labels"] == []
    assert ad.post("/api/zalo/setup", json={"cfg": {"skip_labels": "A; B\nC, D"}}).json()["cfg"]["skip_labels"] == ["A", "B", "C", "D"]
    for bad in (["y" * (zalo.LABEL_NAME_MAX + 1)], ["Nội\x01Bộ"]):
        assert ad.post("/api/zalo/setup", json={"cfg": {"skip_labels": bad}}).status_code == 400


# ---------------------------------------------------------------------------
# Nick Zalo › Chọn nhóm (zl_group_pick): nhóm đã chọn = nhóm khách theo dõi trả lời + chỉ nhóm đó hiện ở Tin nhắn
# ---------------------------------------------------------------------------
def test_ten_nhom_cua_sale_va_nhom_tu_lieu():
    """Quy ước tên nhóm khách «… – <tên viết tắt> LyByn» (gạch ngang / gạch dài, LyByn / Lybyn / Ly Byn, không phân biệt hoa thường, ký tự lạ ở
    cuối) → tên viết tắt; không theo quy ước → None. Nhóm tư liệu = tên có chữ TƯ LIỆU (không dấu, hoa thường)."""
    assert zalo.owner_short("A Chị Hoa KH000123 – Sale B LyByn") == ("Sale B", "sale b")
    assert zalo.owner_short("Khách 0912-345-678 Tèo LyByn") == ("Tèo", "teo")                    # số điện thoại trước tên: bỏ phần số
    assert zalo.owner_short("A2 C Thu – Tèo Lybyn") == ("Tèo", "teo")
    assert zalo.owner_short("Nhóm  -  Bé  lybyn 🌸") == ("Bé", "be")
    assert zalo.owner_short("Nhóm — SALE A Ly Byn") == ("SALE A", "sale a")
    assert zalo.owner_short("Đại lý – miền Bắc – Sale C LyByn.") == ("Sale C", "sale c")             # gạch cuối cùng
    for n in ("Nhóm Sale A LyByn", "Nhóm – LyByn", "Nhóm khách – Sale A", "", None, "LyByn", "Nhóm – 123 LyByn"):
        assert zalo.owner_short(n) is None, n
    assert zalo.is_tulieu("Nhóm TƯ LIỆU ảnh SP đẹp") and zalo.is_tulieu("tu lieu hang moi") and zalo.is_tulieu("Kho Tư  Liệu")
    assert not zalo.is_tulieu("Liệu tư") and not zalo.is_tulieu("")
    book = {"sale a": "Sale A", "be": ""}
    assert zalo.owner_of("X – Sale A LyByn", book)["state"] == "sale" and zalo.owner_of("X – Bé LyByn", book)["state"] == "none"
    assert zalo.owner_of("X – Tèo LyByn", book) == {"short": "Tèo", "key": "teo", "state": "unknown", "sale": ""}
    assert zalo.owner_of("Nhóm thường", book) is None


def _tm(c=None, picks=None, book="std", names=None):
    """track_map cho 3 nick giả: a = Sale A (gắn thẻ nhóm khách G1, G2, G6; thẻ cộng đồng G3; nội bộ G4), b = Sale B (không gắn thẻ), c = Sale C
    (gắn thẻ nhóm khách G7)."""
    rows = [{"account_id": "a", "name": "NHÓM KHÁCH", "threads": ["G1", "G2", "G6", "u1"], "groups": ["G1", "G2", "G6"]},
            {"account_id": "a", "name": "NHÓM CỘNG ĐỒNG", "threads": ["G3", "G9"], "groups": ["G3", "G9"]},
            {"account_id": "a", "name": "Nội Bộ", "threads": ["G4"], "groups": ["G4"]},
            {"account_id": "c", "name": "NHÓM KHÁCH", "threads": ["G7"], "groups": ["G7"]}]
    nm = {("a", "G1"): "KH01 – Sale B LyByn", ("b", "G1"): "KH01 – Sale B LyByn", ("a", "G2"): "Đại lý không đuôi",
          ("a", "G3"): "Chợ sỉ – Sale A LyByn", ("a", "G4"): "Nội bộ – Sale A LyByn", ("a", "G5"): "TƯ LIỆU ảnh – Sale A LyByn",
          ("a", "G6"): "KH06 – Sale A LyByn", ("b", "G6"): "KH06 – Sale A LyByn", ("c", "G7"): "KH07 – Tèo Lybyn", ("a", "G8"): "KH08 – Sale A LyByn",
          ("a", "G9"): "Chợ mỹ phẩm", ("a", "G10"): "Nhóm lạ"}
    bk = {"sale a": "Sale A", "sale b": "Sale B", "sale c": "Sale C"} if book == "std" else book
    return zalo.track_map(rows, zalo._clean_cfg(c or {"skip_labels": ["Nội Bộ"]}), picks=picks, names=names or nm,
                          nick_sale={"a": "Sale A", "b": "Sale B", "c": "Sale C"}, book=bk)


def test_hai_phan_tach_bach_tra_loi_khach_theo_ten_nhom_kpi_du():
    """Phần B (trả lời khách): nhóm của sale theo tên nhóm chỉ tính cho nick của sale đó (nick khác gắn thẻ nhóm khách cũng không tính); nhóm
    không theo quy ước / tên viết tắt chưa nhận ra: theo thẻ; nhóm của sale này mà gắn thẻ cộng đồng: không tính; thẻ nội bộ thắng; nhóm tư liệu
    không nhận theo tên. Phần A (Nhóm cộng đồng Zalo) không bao giờ đổi theo tên nhóm / sửa tay / công tắc ⚙."""
    T = _tm()
    W = {k: v[0] for k, v in T["why"].items()}
    assert (W[("a", "G1")], W[("b", "G1")]) == ("name_other", "name") and T["why"][("a", "G1")][1] == "Sale B"
    assert (W[("a", "G2")], W[("a", "G3")], W[("a", "G4")], W[("a", "G5")], W[("a", "G6")], W[("b", "G6")]) == (
        "label", "comm", "skip", "tulieu", "name", "name_other")
    assert (W[("c", "G7")], T["own"]["G7"]["state"], W[("a", "G8")], W[("a", "G10")]) == ("label", "unknown", "name", "none")
    assert T["cust_g"] == {("b", "G1"), ("a", "G2"), ("a", "G6"), ("c", "G7"), ("a", "G8")}
    assert ("a", "u1") in T["cust"] and ("a", "G1") not in T["cust"] and T["photo"] == {("a", "G5")}
    # sửa tay: include thắng tên nhóm (nick khác chỉ tính tự động thì thôi), exclude bỏ nhóm của chính sale, hai nick cùng include mỗi nick
    # tính riêng, include không thắng thẻ nội bộ
    T2 = _tm(picks={"a": {"G1": "include", "G6": "exclude", "G4": "include"}})
    W2 = {k: v[0] for k, v in T2["why"].items()}
    assert (W2[("a", "G1")], W2[("b", "G1")], W2[("a", "G6")], W2[("b", "G6")], W2[("a", "G4")]) == (
        "include", "other_pick", "exclude", "name_other", "skip")
    assert T2["why"][("b", "G1")][1] == ["a"] and ("a", "G1") in T2["cust_g"] and ("b", "G1") not in T2["cust_g"]
    T3 = _tm(picks={"a": {"G1": "include"}, "b": {"G1": "include"}})
    assert {("a", "G1"), ("b", "G1")} <= T3["cust_g"]
    assert _tm(picks={"b": {"G1"}})["why"][("b", "G1")][0] == "include"                         # dòng kiểu cũ (tập hợp id) = include
    # ⚙ tắt nhận theo tên: mọi nhóm theo thẻ
    T4 = _tm(c={"skip_labels": ["Nội Bộ"], "owner_by_name": 0})
    assert T4["own"] == {} and T4["cust_g"] == {("a", "G1"), ("a", "G2"), ("a", "G6"), ("c", "G7")}
    assert _tm(book=None)["cust_g"] == T4["cust_g"]
    # tên viết tắt quản lý ghép tay: "teo" → Sale A (G7 thành nhóm của Sale A — nick c thôi tính), "teo" → "" (không phải tên sale: theo thẻ)
    T5 = _tm(book={"sale a": "Sale A", "sale b": "Sale B", "teo": "Sale A"})
    assert T5["why"][("c", "G7")] == ("name_other", "Sale A") and ("c", "G7") not in T5["cust_g"]
    T6 = _tm(book={"sale a": "Sale A", "sale b": "Sale B", "teo": ""})
    assert T6["why"][("c", "G7")][0] == "label" and T6["own"]["G7"]["state"] == "none"
    # phần A: nhóm cộng đồng y nguyên trong mọi trường hợp
    for X in (T2, T3, T4, T5, T6, _tm(book=None)):
        for n in ("a", "b", "c"):
            for g in ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8", "G9", "G10", "u1"):
                assert zalo.is_comm(X, n, g) == zalo.is_comm(T, n, g), (n, g)
    assert zalo.is_comm(T, "a", "G3") and zalo.is_comm(T, "a", "G9") and not zalo.is_comm(T, "a", "G10")   # nick a có thẻ cộng đồng: chỉ nhóm gắn thẻ
    # b, c chưa có thẻ cộng đồng: mọi nhóm trừ nhóm gắn thẻ khách và nhóm có tên theo quy ước nhóm khách «… – tên LyByn» (kể cả khi ⚙ tắt
    # nhận theo tên — chào hàng trong nhóm khách không phải nhóm cộng đồng)
    assert not zalo.is_comm(T, "b", "G1") and not zalo.is_comm(T, "c", "G7") and not zalo.is_comm(T4, "b", "G6")
    T8 = zalo.track_map([], zalo._clean_cfg({"owner_by_name": 0}), names={("b", "C1"): "Chợ sỉ", ("b", "K1"): "KH01 – Ai Đó LyByn"}, book={})
    assert zalo.is_comm(T8, "b", "C1") and not zalo.is_comm(T8, "b", "K1") and T8["named"] == {("b", "K1")}
    T7 = zalo.track_map([], zalo._clean_cfg({}), names={("b", "T1"): "Nhóm TƯ LIỆU"}, book={})
    assert not zalo.is_comm(T7, "b", "T1") and zalo.is_comm(T7, "b", "X")                                  # nhóm tư liệu đếm riêng
    # nhóm tư liệu gắn thẻ nhóm khách: vẫn không tính trả lời tự động (quản lý thêm tay thì tính)
    rk = [{"account_id": "b", "name": "NHÓM KHÁCH", "threads": ["T1"], "groups": ["T1"]}]
    T9 = zalo.track_map(rk, zalo._clean_cfg({}), names={("b", "T1"): "Nhóm TƯ LIỆU"}, book={})
    assert T9["why"][("b", "T1")] == ("tulieu", "") and not T9["cust_g"]
    assert zalo.track_map(rk, zalo._clean_cfg({}), names={("b", "T1"): "Nhóm TƯ LIỆU"}, book={}, picks={"b": {"T1": "include"}})["cust_g"] == {("b", "T1")}
    assert zalo.owners({"a": {"1": "include"}, "b": {"g1": "include"}, "c": {"1": "exclude"}, "d": {"2"}}, "1", "a") == ["b"]
    assert zalo.who({"sale": "Sale B", "name": "Zalo B"}) == "Sale B" and zalo.who({"sale": "", "name": "Zalo B"}) == "Zalo B"
    assert zalo.picked({"123"}, "g123") and zalo.picked({"g123": "include"}, "123") and not zalo.picked({"123"}, "")


GG = {"thread": "group", "ext": "uid-gg", "name": "KH001 – Sale B LyByn"}


def _ids_set(d):
    return {c["id"] for c in d["convs"]}


def _owner_setup(eng):
    """Nhóm khách của Sale B (tên «… – Sale B LyByn»): nick A và nick B đều ở trong nhóm, nick A còn gắn thẻ nhóm khách; nhóm cộng đồng của nick A."""
    for a in ("acc-a", "acc-b"):
        eng.groups[a] = [{"groupId": "uid-gg", "name": GG["name"], "membersCount": 9}]
    eng.groups["acc-a"].append({"groupId": "uid-gc", "name": "Cộng đồng Mỹ phẩm", "membersCount": 900})
    eng.labels["acc-a"] = [{"labelId": 31, "name": LB_KH, "color": "#43A047", "emoji": "", "threads": ["uid-gg"]},
                           {"labelId": 32, "name": LB_CD, "color": "#E53935", "emoji": "", "threads": ["uid-gc"]}]
    eng.msg("a1", "acc-a", "ga", "contact", "2027-01-05T09:00", uid="kh-1", **GG)             # khách hỏi trong nhóm của Sale B (nick A thấy)…
    eng.msg("b1", "acc-b", "gb", "contact", "2027-01-05T09:00", uid="kh-1", **GG)             # …nick B cũng thấy
    eng.msg("a2", "acc-a", "ga", "self", "2027-01-05T09:20", **GG)                             # sale A trả lời giúp: công ty đã trả lời
    eng.msg("b2", "acc-b", "gb", "contact", "2027-01-05T09:20", uid="uid-acc-a", **GG)
    eng.msg("a3", "acc-a", "ga", "contact", "2027-01-05T10:00", uid="kh-2", **GG)             # khách khác hỏi, không ai trả lời
    eng.msg("b3", "acc-b", "gb", "contact", "2027-01-05T10:00", uid="kh-2", **GG)
    eng.msg("c1", "acc-a", "gc", "self", "2027-01-05T09:30", thread="group", ext="uid-gc", name="Cộng đồng Mỹ phẩm")   # sale A chào hàng nhóm cộng đồng
    eng.msg("u1", "acc-a", "cu", "contact", "2027-01-05T09:00")                                # chat 1-1 của sale A
    eng.msg("u2", "acc-a", "cu", "self", "2027-01-05T09:10")
    eng.msg("u3", "acc-a", "cv", "self", "2027-01-05T09:40")                                   # chào khách mới


def _gturns(aid):
    return sorted((r["conv_id"], r["in_at"][11:16], r["state"], (r["out_at"] or "")[11:16])
                  for r in db.rows("SELECT * FROM zl_turns WHERE account_id=? AND thread='group' AND COALESCE(skip_label,'')=''", (aid,)))


def _kpi_a():
    """Phần A của nick A ngày 05/01: (Zalo cá nhân, Nhóm cộng đồng, ô to-do Zalo cá nhân, ô to-do Nhóm cộng đồng)."""
    d = db.one("SELECT greet, cgroups FROM zl_daily WHERE d='2027-01-05' AND account_id='acc-a'")
    v = _checks("Sale A")
    return d["greet"], d["cgroups"], v["zl_greet"]["value"], v["zl_group"]["value"]


def test_tra_loi_khach_nhom_cua_sale_theo_ten_nhom_hai_nick(eng, client, clock):
    """Nhóm tên «… – Sale B LyByn»: cả nick A và nick B ở trong nhóm (A còn gắn thẻ nhóm khách) — chỉ nick B có lượt khách, lượt của B đóng khi
    sale A trả lời (công ty đã trả lời); tin thành viên chỉ lưu cho B; Trả lời chậm / % đúng hạn của A không có nhóm đó; Tin nhắn của A hiện
    "nhóm của Sale B". ⚙ tắt nhận theo tên: về theo thẻ (A tính, B thôi). KPI / to-do của A (Zalo cá nhân, Nhóm cộng đồng) không đổi."""
    clock.set(datetime(2027, 1, 5, 8, 0))
    _owner_setup(eng)
    clock.set(datetime(2027, 1, 5, 15, 0))
    zalo.pull()
    assert [c[2] for c in eng.calls if c[1] == "/groups"] == [{"accountId": a} for a in ("acc-a", "acc-b", "acc-c", "acc-x")]   # tên nhóm, không hỏi lại Zalo
    assert [c[2]["fullGroupIds"] for c in eng.calls if c[1] == "/messages" and "accountId" not in c[2]] == ["uid-gg"]
    assert db.one("SELECT 1 x FROM zl_msgs WHERE id='b3'") and not db.one("SELECT 1 x FROM zl_msgs WHERE id='a3'")   # tin khách chỉ lưu cho nick B
    assert _gturns("acc-b") == [("gb", "09:00", "ontime", "09:20"), ("gb", "10:00", "slow", "")] and _gturns("acc-a") == []
    assert zalo.reply_days(["Sale A", "Sale B"], ["2027-01-05"]) == {("Sale A", "2027-01-05"): (1, 1), ("Sale B", "2027-01-05"): (1, 2)}
    kpi0 = _kpi_a()
    assert kpi0 == (2, 1, 2.0, 1.0)                                                             # cu + cv; nhóm cộng đồng gc
    ad = login(client, "admin", "admin-test")
    late = ad.get("/api/zalo/turns?from=2027-01-05&to=2027-01-05&state=late&_=1").json()["turns"]
    assert [(t["sale"], t["conv_id"], t["in_at"][11:16]) for t in late] == [("Sale B", "gb", "10:00")]   # A không bị tính chậm ở nhóm của B
    ov = {x["sale"]: x for x in ad.get("/api/zalo?from=2027-01-05&to=2027-01-05").json()["rows"]}
    assert (ov["Sale A"]["pct"], ov["Sale A"]["slow"], ov["Sale B"]["pct"], ov["Sale B"]["slow"]) == (100.0, 0, 50.0, 1)
    assert (ov["Sale A"]["greet"], ov["Sale A"]["group"]) == (2, 1)
    for who in ("sale.a", "admin"):
        d = login(client, who, "admin-test" if who == "admin" else "secret123").get("/api/zalo/convs?account=acc-a&kind=group&fresh=1").json()
        assert {c["id"]: (c["role"], c.get("for"), c.get("why")) for c in d["convs"]} == {"ga": ("other", "Sale B", "name_other"),
                                                                                         "gc": ("comm", None, None)}
        assert (d["other"], d["cust_n"], d["owner_by_name"]) == (1, 0, 1)
    d = login(client, "sale.b").get("/api/zalo/convs?account=acc-b&kind=group").json()
    assert {c["id"]: (c["role"], c.get("why")) for c in d["convs"]} == {"gb": ("cust", "name")} and d["cust_n"] == 1
    assert _ids(login(client, "sale.b").get("/api/zalo/convs?account=acc-b&kind=all&cust=1")) == ["gb"]
    assert login(client, "sale.a").get("/api/zalo/convs/ga/messages").status_code == 200        # nhóm của sale khác vẫn mở xem được
    # ⚙ tắt nhận theo tên nhóm: nhóm về theo thẻ — A (gắn thẻ nhóm khách) tính, B (không gắn thẻ) thôi tính; lượt lấy số kế tiếp đọc bù cho A
    ad = login(client, "admin", "admin-test")                                                  # (đăng nhập dùng chung một phiên thử)
    rr = ad.post("/api/zalo/setup", json={"cfg": {"owner_by_name": 0}})
    assert rr.status_code == 200 and rr.json()["cfg"]["owner_by_name"] == 0, rr.text
    assert _gturns("acc-b") == [] and _kpi_a() == kpi0
    clock.set(datetime(2027, 1, 5, 15, 5))
    zalo.pull()
    assert _gturns("acc-a") == [("ga", "09:00", "ontime", "09:20"), ("ga", "10:00", "slow", "")] and _kpi_a() == kpi0
    d = login(client, "sale.a").get("/api/zalo/convs?account=acc-a&kind=group").json()
    assert {c["id"]: (c["role"], c.get("why")) for c in d["convs"]}["ga"] == ("cust", "label") and d["owner_by_name"] == 0
    # bật lại: lại chỉ tính cho B
    assert login(client, "admin", "admin-test").post("/api/zalo/setup", json={"cfg": {"owner_by_name": 1}}).status_code == 200
    clock.set(datetime(2027, 1, 5, 15, 10))
    zalo.pull()
    assert _gturns("acc-a") == [] and _gturns("acc-b") == [("gb", "09:00", "ontime", "09:20"), ("gb", "10:00", "slow", "")]
    assert _kpi_a() == kpi0


def test_ten_nhom_sale_da_gop_van_la_nhom_cua_nick_do(eng, client, clock):
    """Tên sale đã gộp (Cài đặt › gộp tên sale): owner_book trả tên mới — nick của sale đó (tài khoản CRM còn tên cũ) vẫn nhận nhóm của mình,
    không thành "nhóm của sale khác"."""
    clock.set(datetime(2027, 1, 5, 8, 0))
    _owner_setup(eng)
    db.set_meta("sale_map", json.dumps({"Sale B": "Sale B Mới"}))
    clock.set(datetime(2027, 1, 5, 15, 0))
    zalo.pull()
    W = zalo._track()["why"]
    assert W[("acc-b", "uid-gg")] == ("name", "Sale B Mới") and W[("acc-a", "uid-gg")] == ("name_other", "Sale B Mới")
    assert _gturns("acc-b") == [("gb", "09:00", "ontime", "09:20"), ("gb", "10:00", "slow", "")] and _gturns("acc-a") == []


def test_ten_viet_tat_chua_nhan_ra_va_ghep_tay(eng, client, clock):
    """Tên viết tắt chưa nhận ra: nhóm tạm theo thẻ nhóm khách, hiện ở Chọn nhóm (unknown) để quản lý ghép một lần (zl_owner_alias, dùng cho mọi
    nick, có sao lưu); ghép xong nhóm thành nhóm của sale đó ngay; ghép "không phải tên sale" = theo thẻ; bỏ ghép = như cũ. Tên sale gộp
    (sale_map) về tên mới; tên gọi ở sale_aliases cũng nhận ra."""
    clock.set(datetime(2027, 1, 5, 15, 0))
    nm = "KH009 – Bé Lybyn"
    eng.groups["acc-a"] = [{"groupId": "uid-gu", "name": nm, "membersCount": 4}]
    eng.groups["acc-c"] = [{"groupId": "uid-gu", "name": nm, "membersCount": 4}, {"groupId": "uid-gv", "name": "KH010 – Lan Cũ LyByn", "membersCount": 3}]
    eng.labels["acc-c"] = [{"labelId": 51, "name": LB_KH, "color": "", "emoji": "", "threads": ["uid-gu", "uid-gv"]}]
    zalo.pull()
    W = lambda: {k: v for k, v in zalo._track()["why"].items() if k[1] in ("uid-gu", "uid-gv")}   # noqa: E731
    assert {k: v[0] for k, v in W().items()} == {("acc-a", "uid-gu"): "none", ("acc-c", "uid-gu"): "label", ("acc-c", "uid-gv"): "label"}
    ad = login(client, "admin", "admin-test")
    d = ad.get("/api/zalo/group-pick?account=acc-c").json()
    assert d["unknown"] == [{"short": "Bé", "key": "be", "n": 1}, {"short": "Lan Cũ", "key": "lan cu", "n": 1}] and d["owner_by_name"] == 1
    assert {"Leader T", "Sale A", "Sale B", "Sale C"} <= set(d["sales"]) and d["sales"] == sorted(d["sales"], key=zalo._fold) and d["tag"] == "LyByn"
    su = ad.get("/api/zalo/setup").json()                       # tab Nick Zalo hiện ngay tên chưa nhận ra của mọi nick (không phải mở từng nick)
    assert [(u["key"], u["n"], "acc-c" in u["nicks"]) for u in su["unknown"]] == [("be", 1, True), ("lan cu", 1, True)]
    assert set(su["sales"]) == set(d["sales"]) and su["owner_tag"] == "LyByn"
    G = {g["id"]: g for g in d["groups"]}
    assert (G["uid-gu"]["auto"], G["uid-gu"]["ostate"], G["uid-gu"]["short"], G["uid-gu"]["owner"]) == ("label", "unknown", "Bé", "")
    for who in ("sale.a", "lead.t", "ketoan"):
        assert login(client, who).post("/api/zalo/owner-alias", json={"short": "Bé", "sale": "Sale A"}).status_code == 403
    ad = login(client, "admin", "admin-test")
    for bad in ({"short": "", "sale": "Sale A"}, {"short": "x" * 41, "sale": "Sale A"}, {"short": 5, "sale": "Sale A"},
                {"short": "Bé", "sale": "Không có"}, {"short": "Bé", "sale": 5}, {"short": "Bé"}, {"short": "B\x01é", "sale": "Sale A"}):
        assert ad.post("/api/zalo/owner-alias", json=bad).status_code == 400, bad
    assert ad.post("/api/zalo/owner-alias", json={"short": "  BÉ ", "sale": "Sale A"}).json() == {"ok": True, "applied": True}
    assert db.rows("SELECT short, name, sale, by FROM zl_owner_alias") == [{"short": "be", "name": "BÉ", "sale": "Sale A", "by": "admin"}]
    assert {k: v for k, v in W().items()} == {("acc-a", "uid-gu"): ("name", "Sale A"), ("acc-c", "uid-gu"): ("name_other", "Sale A"),
                                              ("acc-c", "uid-gv"): ("label", "")}
    d = ad.get("/api/zalo/group-pick?account=acc-c").json()
    assert [u["key"] for u in d["unknown"]] == ["lan cu"] and d["aliases"][0]["sale"] == "Sale A"
    assert [u["key"] for u in ad.get("/api/zalo/setup").json()["unknown"]] == ["lan cu"]
    G = {g["id"]: g for g in d["groups"]}
    assert (G["uid-gu"]["auto"], G["uid-gu"]["auto_x"], G["uid-gu"]["owner_nick"]) == ("name_other", "Sale A", True)
    ad.post("/api/zalo/owner-alias", json={"short": "Bé", "sale": ""})                          # không phải tên sale: theo thẻ
    assert W()[("acc-c", "uid-gu")][0] == "label" and zalo.owner_book()["be"] == ""
    ad.post("/api/zalo/owner-alias", json={"short": "Bé", "delete": True})
    assert not db.rows("SELECT * FROM zl_owner_alias") and "zl_owner_alias" in backup.TABLES
    # tên gọi ở sale_aliases + tên sale đã gộp (sale_map) → tên mới
    with db.cursor() as con:
        con.execute("INSERT INTO sale_aliases(alias,sale_name) VALUES('Lan cũ','Sale C Cũ')")
    db.set_meta("sale_map", json.dumps({"Sale C Cũ": "Sale C"}))
    assert zalo.owner_book()["lan cu"] == "Sale C" and W()[("acc-c", "uid-gv")] == ("name", "Sale C")


def test_chon_nhom_ngoai_le_luu_quyen_va_kiem_tra(eng, client, clock, monkeypatch):
    """Nick Zalo › Sửa ngoại lệ: quyền như ghép nick; GET trả kết quả tự động từng nhóm (auto, owner, thẻ) + sửa tay; POST thay toàn bộ sửa tay của
    nick (mode include / exclude, thiếu mode = include), kiểm tra dữ liệu, tối đa MAX_PICK; ⚙ Nick Zalo đếm nhóm đang tính theo tên / thẻ / tay."""
    clock.set(datetime(2027, 1, 5, 15, 0))
    _pick_setup(eng)
    add_user("bgd.a", role="bgd", dept="BGD", display_name="BGĐ A")
    zalo.pull()
    for who in ("sale.a", "lead.t", "ketoan", "mkt.a"):
        cl = login(client, who)
        assert cl.get("/api/zalo/group-pick?account=acc-a").status_code == 403
        assert cl.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": [{"id": "uid-go"}]}).status_code == 403
    assert not db.rows("SELECT * FROM zl_group_pick")
    ad = login(client, "admin", "admin-test")
    eng.calls.clear()
    d = ad.get("/api/zalo/group-pick?account=acc-a&refresh=1").json()
    assert [c[2].get("refresh") for c in eng.calls if c[1] == "/groups"] == ["1"]                # ↻ Lấy danh sách nhóm: máy Zalo hỏi lại Zalo
    assert [g["id"] for g in d["groups"]] == ["uid-gc", "uid-go", "uid-gb2", "uid-gk", "uid-gn"]   # theo tên (không dấu), bỏ mã lạ / trùng
    G = {g["id"]: g for g in d["groups"]}
    assert G["uid-gk"] == {"id": "uid-gk", "name": "Nhóm Khách Lan", "members": 12, "gone": False, "labels": ["31"], "auto": "label", "auto_x": "",
                           "mode": "", "short": "", "ostate": "", "owner": "", "owner_nick": False, "tulieu": False, "others": []}
    assert [(g, G[g]["auto"], G[g]["auto_x"]) for g in ("uid-gc", "uid-go", "uid-gb2", "uid-gn")] == [
        ("uid-gc", "none", ""), ("uid-go", "none", ""), ("uid-gb2", "name_other", "Sale B"), ("uid-gn", "skip", LB_NB)]
    assert G["uid-gb2"]["owner_nick"] and G["uid-gb2"]["short"] == "Sale B"
    assert [x["name"] for x in d["labels"]] == [LB_KH, LB_CD, LB_NB] and d["account"] == {"id": "acc-a", "name": "Zalo A", "sale": "Sale A"}
    assert ad.get("/api/zalo/group-pick?account=khong-co").status_code == 404
    for bad in ({"account_id": "acc-a", "groups": "uid-go"}, {"account_id": "acc-a", "groups": [{"id": "a b"}]},
                {"account_id": "acc-a", "groups": [{"id": True}]}, {"account_id": "acc-a", "groups": [{"id": "x" * 65}]},
                {"account_id": "acc-a", "groups": ["uid-go"]}, {"account_id": "acc-a", "groups": [{"id": "uid-go", "name": 5}]},
                {"account_id": "acc-a", "groups": [{"id": "uid-go", "mode": "maybe"}]}, {"account_id": "acc-a", "groups": [{"id": "uid-go", "mode": None}]}):
        assert ad.post("/api/zalo/group-pick", json=bad).status_code == 400, bad
    assert ad.post("/api/zalo/group-pick", json={"account_id": "acc-khong", "groups": []}).status_code == 404
    monkeypatch.setattr(zalo, "MAX_PICK", 2)
    assert ad.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": [{"id": f"g{i}"} for i in range(3)]}).status_code == 400
    monkeypatch.setattr(zalo, "MAX_PICK", 2000)
    assert not db.rows("SELECT * FROM zl_group_pick")
    r = ad.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": [{"id": "uid-go", "name": "Đại lý\x01  Minh"},
                                                                               {"id": "uid-gk", "name": "Nhóm Khách Lan", "mode": "exclude"},
                                                                               {"id": "uid-go", "mode": "exclude"}]})
    assert r.status_code == 200 and r.json() == {"ok": True, "picked": 2, "include": 1, "exclude": 1, "added": 2, "removed": 0, "changed": 0,
                                                 "applied": True, "shared": 0, "moved": 0, "moved_from": []}
    assert {x["group_id"]: (x["name"], x["mode"], x["picked_by"]) for x in db.rows("SELECT * FROM zl_group_pick")} == {
        "uid-go": ("Đại lý Minh", "include", "admin"), "uid-gk": ("Nhóm Khách Lan", "exclude", "admin")}
    bg = login(client, "bgd.a")                                                                 # BGĐ (quyền quản lý dữ liệu) sửa được
    r = bg.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": [{"id": "uid-go", "mode": "include"}, {"id": "uid-gk", "mode": "include"},
                                                                               {"id": "uid-gb2", "name": "KH02 – Sale B LyByn"}]}).json()
    assert (r["added"], r["changed"], r["removed"], r["moved"], r["moved_from"]) == (1, 1, 0, 1, ["Sale B"])   # gb2 là của Sale B: B thôi tính
    assert {x["group_id"]: (x["mode"], x["picked_by"]) for x in db.rows("SELECT * FROM zl_group_pick")} == {
        "uid-go": ("include", "admin"), "uid-gk": ("include", "bgd.a"), "uid-gb2": ("include", "bgd.a")}   # đổi cách tính: ghi người sửa
    G = {g["id"]: g for g in bg.get("/api/zalo/group-pick?account=acc-b").json()["groups"]}
    assert (G["uid-gb2"]["auto"], G["uid-gb2"]["auto_x"]) == ("other_pick", "Sale A")
    assert G["uid-gb2"]["others"] == [{"nick": "Zalo A", "sale": "Sale A", "by": "include"}]
    acc = {a["account_id"]: a for a in bg.get("/api/zalo/setup").json()["accounts"]}
    assert (acc["acc-a"]["picks"], acc["acc-a"]["track"]) == ({"include": 3, "exclude": 0}, {"name": 0, "label": 0, "include": 3})
    assert acc["acc-b"]["track"] == {"name": 0, "label": 0, "include": 0}
    # nhóm có sửa tay mà máy Zalo không còn trả về / máy Zalo lỗi: vẫn hiện (danh sách đã lưu) để lưu lại không mất
    eng.groups["acc-a"] = [g for g in eng.groups["acc-a"] if g["groupId"] != "uid-go"]
    G = {g["id"]: g for g in bg.get("/api/zalo/group-pick?account=acc-a").json()["groups"]}
    assert (G["uid-go"]["gone"], G["uid-go"]["mode"], G["uid-go"]["name"]) == (True, "include", "Đại lý Minh")
    eng.read = "khoa-khac-" + "x" * 20
    d = bg.get("/api/zalo/group-pick?account=acc-a").json()
    assert d["error"] and {g["id"] for g in d["groups"]} == {"uid-gc", "uid-gb2", "uid-gk", "uid-gn", "uid-go"}   # danh sách đã lưu (zl_groups)
    eng.read = READ
    assert "zl_group_pick" in backup.TABLES and "zl_groups" not in backup.TABLES
    from app import kpi_total
    zc = kpi_total._zl_cfg()
    assert zc["group_pick"] == {"acc-a": 3} and zc["owner_by_name"] == 1
    assert login(client, "admin", "admin-test").get("/api/zalo").json()["pick_nicks"] == 1
    r = bg.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": []}).json()
    assert (r["picked"], r["removed"]) == (0, 3) and not db.rows("SELECT * FROM zl_group_pick")


def test_chon_nhom_dong_cu_thanh_include(client):
    """Dòng zl_group_pick của bản trước (chưa có cột mode) = include: không đổi cách tính của nhóm đã chọn."""
    with db.cursor() as con:
        con.execute("DROP TABLE zl_group_pick")
        con.execute("""CREATE TABLE zl_group_pick (account_id TEXT, group_id TEXT, name TEXT DEFAULT '', picked_by TEXT DEFAULT '',
                       picked_at TEXT DEFAULT '', PRIMARY KEY(account_id, group_id))""")
        con.execute("INSERT INTO zl_group_pick(account_id,group_id,name,picked_by) VALUES('acc-a','uid-go','Đại lý Minh','admin')")
    db.init()
    assert db.rows("SELECT group_id, mode FROM zl_group_pick") == [{"group_id": "uid-go", "mode": "include"}]
    assert zalo._picks() == {"acc-a": {"uid-go": "include"}} and zalo.picks_of("acc-a") == {"uid-go": "include"}
    T = zalo.track_map([], zalo._clean_cfg({}), picks=zalo._picks())
    assert T["why"][("acc-a", "uid-go")] == ("include", "") and ("acc-a", "uid-go") in T["cust_g"]


def _pick_setup(eng):
    eng.groups["acc-a"] = [{"groupId": "uid-gk", "name": "Nhóm Khách Lan", "membersCount": 12},
                           {"groupId": "uid-go", "name": "Đại lý Minh", "membersCount": 5},
                           {"groupId": "uid-gc", "name": "Cộng đồng Mỹ phẩm", "membersCount": 900},
                           {"groupId": "uid-gn", "name": "Nội bộ Team T", "membersCount": 4},
                           {"groupId": "uid-gb2", "name": "KH02 – Sale B LyByn", "membersCount": 6},
                           {"groupId": "bad id!", "name": "Mã lạ"}, {"groupId": "uid-gk", "name": "trùng"}]
    eng.groups["acc-b"] = [{"groupId": "uid-gb2", "name": "KH02 – Sale B LyByn", "membersCount": 6}]
    eng.labels["acc-a"] = [{"labelId": 31, "name": LB_KH, "color": "#43A047", "emoji": "", "threads": ["uid-gk"]},
                           {"labelId": 32, "name": LB_CD, "color": "#E53935", "emoji": "", "threads": ["uid-gc"]},
                           {"labelId": 33, "name": LB_NB, "color": "#1E88E5", "emoji": "", "threads": ["uid-gn"]}]
    db.set_meta("zl_cfg", json.dumps({"skip_labels": [LB_NB]}))


def test_chon_nhom_ngoai_le_tinh_lai_doc_bu_va_kpi_khong_doi(eng, client, clock):
    """Sửa tay: Tính (include) nhóm chưa gắn thẻ → vào fullGroupIds, đọc bù tin từ đầu ngày, có lượt khách; Bỏ (exclude) nhóm theo thẻ → thôi
    tính, lượt ngày chưa chốt tính lại, lượt còn lại đánh dấu "-" (tháng đã chốt KPI giữ nguyên); include không thắng thẻ nội bộ; Tin nhắn hiện
    mọi nhóm (vai trò), không chặn mở tin. KPI / to-do (Nhóm cộng đồng Zalo, Zalo cá nhân) không đổi. Bỏ hết sửa tay → như cũ."""
    clock.set(datetime(2027, 1, 5, 8, 0))
    _pick_setup(eng)
    eng.labels["acc-b"] = [{"labelId": 41, "name": "NHÓM KHÁCH", "color": "", "emoji": "", "threads": ["uid-gb"]}]
    G = {"thread": "group"}
    eng.msg("k1", "acc-a", "gk", "contact", "2027-01-05T09:00", uid="kh-1", **G)               # nhóm gắn thẻ nhóm khách
    eng.msg("k2", "acc-a", "gk", "self", "2027-01-05T09:10", **G)
    eng.msg("o1", "acc-a", "go", "contact", "2027-01-05T09:00", uid="kh-8", **G)               # nhóm chưa gắn thẻ
    eng.msg("o2", "acc-a", "go", "self", "2027-01-05T11:00", **G)
    eng.msg("c1", "acc-a", "gc", "contact", "2027-01-05T09:00", uid="kh-9", **G)               # nhóm cộng đồng: sale đăng
    eng.msg("c2", "acc-a", "gc", "self", "2027-01-05T09:30", **G)
    eng.msg("n1", "acc-a", "gn", "contact", "2027-01-05T09:00", uid="kh-7", **G)               # nhóm nội bộ
    eng.msg("n2", "acc-a", "gn", "self", "2027-01-05T09:05", **G)
    eng.msg("u1", "acc-a", "cu", "contact", "2027-01-05T09:00")                                # chat 1-1
    eng.msg("u2", "acc-a", "cu", "self", "2027-01-05T09:10")
    eng.msg("b1", "acc-b", "gb", "contact", "2027-01-05T09:00", uid="kh-2", **G)               # nick B: nhóm khách theo thẻ
    eng.msg("b2", "acc-b", "gb", "self", "2027-01-05T09:20", **G)
    eng.msg("b3", "acc-b", "gx", "self", "2027-01-05T10:00", **G)                              # nick B (chưa có thẻ cộng đồng): nhóm cộng đồng
    clock.set(datetime(2027, 1, 5, 15, 0))
    zalo.pull()

    def cg():
        dd = {r["account_id"]: (r["cgroups"], r["greet"]) for r in db.rows("SELECT * FROM zl_daily WHERE d='2027-01-05'")}
        return dd["acc-a"], dd["acc-b"], _checks("Sale A")["zl_group"]["value"], _checks("Sale B")["zl_group"]["value"]

    def turns():
        return {(r["conv_id"], r["state"], r["skip_label"] or "") for r in db.rows("SELECT * FROM zl_turns WHERE thread='group'")}
    assert [c[2]["fullGroupIds"] for c in eng.calls if c[1] == "/messages" and "accountId" not in c[2]] == ["uid-gb,uid-gb2,uid-gk"]   # gb2: nhóm của Sale B theo tên
    assert turns() == {("gk", "ontime", ""), ("gb", "ontime", "")}
    cg0 = cg()
    assert cg0 == ((1, 1), (1, 0), 1.0, 1.0)
    with db.cursor() as con:                                                                    # lượt cũ của nhóm gk: ngày đã chốt tháng này / tháng đã chốt KPI
        con.execute("INSERT INTO zl_turns(account_id,conv_id,in_id,sale,d,in_at,out_at,state,thread) VALUES('acc-a','gk','old1','Sale A','2027-01-02',"
                    "'2027-01-02T09:00:00','2027-01-02T10:00:00','slow','group'),"
                    "('acc-a','gk','old0','Sale A','2026-12-20','2026-12-20T09:00:00','2026-12-20T10:00:00','slow','group')")
        con.execute("INSERT INTO kpi_close(ym) VALUES('2026-12')")
    ad = login(client, "admin", "admin-test")
    r = ad.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": [{"id": "uid-go", "mode": "include"}, {"id": "uid-gn", "mode": "include"},
                                                                               {"id": "uid-gk", "mode": "exclude"}]}).json()
    assert r["applied"] and (r["include"], r["exclude"]) == (2, 1)
    assert {(r["in_id"], r["skip_label"]) for r in db.rows("SELECT * FROM zl_turns WHERE conv_id='gk'")} == {("old1", "-"), ("old0", "")}
    assert ("gk", "ontime", "") not in turns() and ("gb", "ontime", "") in turns() and cg() == cg0
    # Tin nhắn: mọi nhóm hiện, vai trò theo cách tính; mở tin được
    for who in ("sale.a", "lead.t", "admin"):
        cl = login(client, who, "admin-test" if who == "admin" else "secret123")
        r = cl.get("/api/zalo/convs?account=acc-a&kind=group&fresh=1").json()
        assert {c["id"]: (c["role"], c.get("why")) for c in r["convs"]} == {"go": ("cust", "include"), "gn": ("skip", None), "gk": ("", None),
                                                                           "gc": ("comm", None)}, who
        assert r["cust_n"] == 1 and _ids_set(cl.get("/api/zalo/convs?account=acc-a&kind=group&cust=1").json()) == {"go"}
        assert cl.get("/api/zalo/convs/gk/messages").status_code == 200 and cl.get("/api/zalo/convs/gc/messages").status_code == 200
    # lượt lấy số kế tiếp: fullGroupIds = nhóm đang tính (gn nội bộ: bỏ), đọc bù go từ đầu ngày; tin thành viên nhóm thôi tính không lưu
    eng.msg("k3", "acc-a", "gk", "contact", "2027-01-05T15:01", uid="kh-1", **G)
    eng.msg("k4", "acc-a", "gk", "self", "2027-01-05T15:02", **G)
    eng.calls.clear()
    clock.set(datetime(2027, 1, 5, 15, 5))
    zalo.pull()
    mc = [c[2] for c in eng.calls if c[1] == "/messages"]
    assert [c["fullGroupIds"] for c in mc if "accountId" not in c] == ["uid-gb,uid-gb2,uid-go"]
    bf = {c["accountId"]: c for c in mc if c.get("accountId")}
    assert (bf["acc-a"]["fullGroupIds"], bf["acc-a"]["threadType"], bf["acc-a"]["from"]) == ("uid-go", "group", U("2027-01-05T00:00")[:19] + ".000Z")
    assert set(bf) == {"acc-a"}                                                                 # nhóm của nick B đã đọc bù ở lượt trước
    assert db.one("SELECT 1 x FROM zl_msgs WHERE id='o1'") and db.one("SELECT 1 x FROM zl_msgs WHERE id='k4'")
    assert not db.one("SELECT 1 x FROM zl_msgs WHERE id='k3'")                                  # thành viên nhóm thôi tính: không lưu
    assert json.loads(db.one("SELECT grp_track FROM zl_accounts WHERE account_id='acc-a'")["grp_track"]) == ["uid-go"]
    assert db.one("SELECT state, wmin FROM zl_turns WHERE conv_id='go'") == {"state": "slow", "wmin": 120}
    assert not db.one("SELECT 1 x FROM zl_turns WHERE conv_id='gn'") and cg() == cg0
    assert zalo.reply_days(["Sale A"], ["2027-01-05"]) == {("Sale A", "2027-01-05"): (1, 2)}      # cu + go (gk bỏ tay)
    # bỏ hết sửa tay: gk theo thẻ lại, go thôi
    r = ad.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": []}).json()
    assert (r["removed"], r["applied"]) == (3, True)
    assert ("go", "slow", "") not in turns() and ("gk", "ontime", "") in turns() and cg() == cg0
    assert {(r["in_id"], r["skip_label"]) for r in db.rows("SELECT * FROM zl_turns WHERE conv_id='gk' AND in_id LIKE 'old%'")} == {
        ("old1", ""), ("old0", "")}


def test_chon_nhom_luu_o_luong_rieng(eng, client, clock, monkeypatch):
    """Lưu sửa tay / ghép tên viết tắt: ghi + tính lại chạy ở luồng riêng (không chặn vòng sự kiện của máy chủ trong lúc chờ lượt lấy số / tính
    lại); danh sách quá dài dừng ở nhóm thứ MAX_PICK + 1."""
    import asyncio
    clock.set(datetime(2027, 1, 5, 15, 0))
    _pick_setup(eng)
    zalo.pull()
    seen, real = [], zalo.refresh_local

    def fake(now=None, wait=60):
        try:
            asyncio.get_running_loop()
            seen.append("vòng sự kiện")
        except RuntimeError:
            seen.append("luồng riêng")
        return real(now, wait)
    monkeypatch.setattr(zalo, "refresh_local", fake)
    ad = login(client, "admin", "admin-test")
    r = ad.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": [{"id": "uid-gk", "mode": "exclude"}, {"id": "uid-go"}]})
    assert r.status_code == 200 and r.json()["applied"] and seen == ["luồng riêng"]
    assert ad.post("/api/zalo/owner-alias", json={"short": "Tèo", "sale": "Sale C"}).json()["applied"] and seen == ["luồng riêng"] * 2
    monkeypatch.setattr(zalo, "MAX_PICK", 2)
    r = ad.post("/api/zalo/group-pick", json={"account_id": "acc-a", "groups": [{"id": "x1"}, {"id": "x2"}, {"id": "x3"}, {"id": "mã lạ"}]})
    assert r.status_code == 400 and "tối đa 2" in r.json()["detail"]
    assert {x["group_id"] for x in db.rows("SELECT group_id FROM zl_group_pick")} == {"uid-gk", "uid-go"}


NODE = pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")


def _node(js, tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


@NODE
def test_bo_loc_tin_nhan_nho_theo_nguoi_xem(tmp_path):
    """Bộ lọc tab Tin nhắn nhớ theo người xem: localStorage hỏng / bị chặn / dữ liệu lạ thì về mặc định (khách chat riêng, không lọc thẻ)."""
    a = SRC.index("const ZS_KIND=")
    head = SRC[a:SRC.index("async function zsMsg(", a)]
    b = SRC.index("function zsKind(")
    acts = SRC[b:SRC.index("async function zsLabRefresh(", b)]
    zss = next(x for x in SRC.splitlines() if x.startswith("function zsS(){"))
    js = """let loads=0,MODE='ok';const ST={};const R={};
globalThis.localStorage={getItem:k=>{if(MODE==='throw')throw new Error('chặn');return ST[k]??null},setItem:(k,v)=>{if(MODE==='throw')throw new Error('chặn');ST[k]=v}};
const state={user:{username:'sale.a'}};function zsConvLoad(){loads++}const cp=o=>JSON.parse(JSON.stringify(o));
""" + zss + "\n" + head + acts + """
R.dau=cp(zsMf());zsKind('group');zsLab('NHÓM CỘNG ĐỒNG  CHÀO HÀNG');R.chi_xem=[...zsMf().show];zsLab('nhóm cộng đồng chào hàng');R.an=[...zsMf().hide];R.chi_xem2=[...zsMf().show];
zsNone();R.luu=JSON.parse(ST['crm-zs-mf:sale.a']);delete state.zs;R.mo_lai=cp(zsMf());zsLab('Nhóm cộng đồng chào hàng');R.bo_chon=[zsMf().show,zsMf().hide];
zsLabClear();R.clear=JSON.parse(ST['crm-zs-mf:sale.a']);zsOnlyCust();R.cust=JSON.parse(ST['crm-zs-mf:sale.a']).cust;delete state.zs;R.cust2=zsMf().cust;zsOnlyCust();
state.user.username='lead.t';R.nguoi_khac=zsMf().kind;
for(const [k,v] of [['hong','{bad'],['mang','[1,2]'],['la','{"kind":"evil","show":[123,"x","x"],"hide":"y","none":"1"}']]){ST['crm-zs-mf:u-'+k]=v;state.user.username='u-'+k;delete state.zs;R[k]=cp(zsMf())}
MODE='throw';state.user.username='u-chan';delete state.zs;R.chan=cp(zsMf());zsKind('all');R.chan2=zsMf().kind;R.loads=loads;
console.log(JSON.stringify(R));"""
    r = _node(js, tmp_path)
    k = "nhóm cộng đồng chào hàng"
    assert {x: r["dau"][x] for x in ("kind", "show", "hide", "none")} == {"kind": "user", "show": [], "hide": [], "none": False}
    assert (r["chi_xem"], r["an"], r["chi_xem2"]) == ([k], [k], [])                             # bấm thẻ: chỉ xem → ẩn → (lần 3) bỏ chọn
    assert r["luu"] == {"kind": "group", "show": [], "hide": [k], "none": True, "cust": False}
    assert {x: r["mo_lai"][x] for x in ("kind", "hide", "none")} == {"kind": "group", "hide": [k], "none": True} and r["bo_chon"] == [[], []]
    assert r["clear"] == {"kind": "group", "show": [], "hide": [], "none": False, "cust": False} and r["nguoi_khac"] == "user"
    assert r["cust"] is True and r["cust2"] is True                                            # "Chỉ nhóm khách của sale" nhớ như bộ lọc thẻ
    for x in ("hong", "mang"):
        assert {y: r[x][y] for y in ("kind", "show", "hide", "none")} == {"kind": "user", "show": [], "hide": [], "none": False}
    assert {y: r["la"][y] for y in ("kind", "show", "hide", "none")} == {"kind": "user", "show": ["x"], "hide": [], "none": False}
    assert r["chan"]["kind"] == "user" and r["chan2"] == "all" and r["loads"] == 9              # trình duyệt chặn bộ nhớ: vẫn lọc được


def test_giao_dien_tin_nhan_co_bo_loc_va_the():
    a = SRC.index("// Zalo sale (app/zalo.py)")
    code = SRC[a:SRC.index("// Đào tạo (app/training.py)", a)]
    assert "localStorage" in code and all(m.start() > 0 and "try{" in code[max(0, m.start() - 40):m.start()]
                                          for m in re.finditer(r"localStorage\.(get|set)Item", code))   # mọi lần đọc / ghi bộ nhớ trình duyệt bọc try
    assert "['user','Khách (chat riêng)']" in code and "'/zalo/labels?refresh=1&account='" in code and "skip_labels:" in code
    assert "zsColor(x.color)" in code and "/^#[0-9a-f]{3,8}$/i" in code                         # màu thẻ chỉ nhận mã hex


def test_giao_dien_hai_phan_va_sua_ngoai_le():
    a = SRC.index("// Zalo sale (app/zalo.py)")
    code = SRC[a:SRC.index("// Đào tạo (app/training.py)", a)]
    for s in ("'/zalo/group-pick?account='", "'/zalo/group-pick',{method:'POST'", "'/zalo/owner-alias'", "↻ Lấy danh sách nhóm", "Sửa ngoại lệ",
              "onclick=\"zsGp(${i})\"", "Tự nhận theo tên nhóm — chỉ sửa khi cần", "Tính tất cả đang hiện", "Bỏ tất cả đang hiện",
              "Xoá sửa tay đang hiện", "Tên viết tắt chưa nhận ra", "Không phải tên sale (nhóm theo thẻ)", "G.lim+=100", "Hiện thêm",
              # thẻ lọc giống hệt tab Tin nhắn: chip zslab show / hide, chấm màu + tên + số, bấm xoay vòng chỉ xem → ẩn → bỏ chọn
              "class=\"chip zslab ${s}\" data-n=\"${esc(x.name)}\" onclick=\"zsGpLab(this.dataset.n)\"",
              "if(G.show.includes(k)){G.show=G.show.filter(x=>x!==k);G.hide.push(k)}else if(G.hide.includes(k))G.hide=G.hide.filter(x=>x!==k);else G.show.push(k)",
              # hai phần tách bạch ở Theo sale / Trả lời chậm / Tin nhắn / ⚙
              "KPI / to-do · hoạt động (tính đủ)", "Trả lời khách · chỉ khách của sale", "Không phụ thuộc nhóm của ai", "Chỉ khách của chính sale",
              "Chỉ nhóm khách của sale", "p.set('cust','1')", "c.role==='other'", "'nhóm của':'tính cho'", "id=\"zsC_owner\"",
              "owner_by_name:ck('zsC_owner')?1:0", "vẫn giữ danh sách và các sửa tay chưa lưu", "grp_photo:'photo'",
              # còn sửa tay chưa lưu: Đóng / Esc / bấm nền hỏi trước — bắt ở pha capture, không đổi closeModal chung
              "onclick=\"if(!zsGpKeep())closeModal()\"", "window.addEventListener('keydown',e=>{if(e.key==='Escape'&&zsGpKeep())",
              "window.addEventListener('click',e=>{if(e.target&&e.target.id==='modal'&&zsGpKeep())", "zsUnkHtml(r.unknown.slice(0,15)"):
        assert s in code or s in SRC, s
    assert "S.d.me.mgr?' Sửa ngoại lệ: <a href=\"#\" onclick=\"zsGpGo();return false\">Nick Zalo › Sửa ngoại lệ</a>.'" in code   # chỉ quản lý thấy liên kết
    assert "Chọn theo thẻ KHÁCH" not in code and "nhóm đã chọn</b> cho nick này" not in code                                # bỏ cách tick từng nhóm cũ


@NODE
def test_sua_ngoai_le_loc_the_thao_tac_hang_loat_va_trang(tmp_path):
    """Hộp Sửa ngoại lệ (600 nhóm giả): vẽ 100 dòng / lần (Hiện thêm), thẻ lọc chỉ xem → ẩn → bỏ chọn, "Bỏ / Tính tất cả đang hiện" áp cho mọi nhóm
    khớp bộ lọc (Tính bỏ qua nhóm nội bộ, Bỏ chỉ nhóm đang tính), "Xoá sửa tay" về tự động; đếm thay đổi chưa lưu; câu giải thích từng dòng."""
    a = SRC.index("const zsGpWho=")
    gp = SRC[a:SRC.index("function zsGpGo(", a)]
    line = lambda p: next(x for x in SRC.splitlines() if x.startswith(p))   # noqa: E731
    js = """const els={};const $=s=>els[s]||(els[s]={innerHTML:'',style:{}});globalThis.document={querySelectorAll:()=>[]};
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cbxFold=s=>String(s||'').normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').replace(/đ/g,'d').toLowerCase();const fmt=n=>String(n);
const toasts=[];const toast=m=>toasts.push(m);const state={};const R={};
""" + "\n".join((line("const zsLk="), line("const zsColor="), gp)) + """
const G=state.zsGp={acc:'a',groups:[],labels:[{id:'1',name:'NHÓM KHÁCH',color:'#43A047',emoji:''},{id:'2',name:'NHÓM CỘNG ĐỒNG',color:'',emoji:''}],
  ov:new Map(),sv:new Map(),q:'',show:[],hide:[],none:false,st:'all',lim:100,tok:0,r:{max:2000}};
for(let i=0;i<600;i++)G.groups.push({id:'g'+i,name:'Nhóm <'+i+'>',members:3,gone:false,labels:i%3===0?['1']:i%3===1?['2']:[],
  auto:i%3===0?'label':i%5===0?'name_other':'none',auto_x:i%5===0&&i%3?'Sale B':'',mode:'',short:'',ostate:'',owner:'',owner_nick:true,tulieu:false,others:[]});
G.groups[1].auto='skip';G.groups[1].auto_x='Nội Bộ';
R.on0=G.groups.filter(zsGpOn).length;zsGpDraw();R.rows=(els['#zsGpL'].innerHTML.match(/class="zsgpr/g)||[]).length;
R.more=els['#zsGpL'].innerHTML.includes('Hiện thêm 100 nhóm (còn 500)');R.escaped=els['#zsGpL'].innerHTML.includes('Nhóm &lt;0&gt;');
zsGpMore();R.rows2=(els['#zsGpL'].innerHTML.match(/class="zsgpr/g)||[]).length;
zsGpLab('nhóm  khách');R.vis1=zsGpVis().length;R.lim=G.lim;zsGpBulk('exclude');R.ex=[...G.ov.values()].filter(m=>m==='exclude').length;R.on1=G.groups.filter(zsGpOn).length;
zsGpLab('NHÓM KHÁCH');R.hide=[...G.hide];R.vis2=zsGpVis().length;zsGpBulk('include');R.inc=[...G.ov.values()].filter(m=>m==='include').length;R.skip=G.ov.has('g1');
R.away=G.ov.has('g5');R.tinc=toasts[toasts.length-1];G.st='other';zsGpBulk('include');R.inc2=[...G.ov.values()].filter(m=>m==='include').length;G.st='all';
[...G.ov].forEach(([id,m])=>{if(m==='include'&&G.groups[+id.slice(1)].auto==='name_other')G.ov.delete(id)});
zsGpLab('NHÓM KHÁCH');R.vis3=zsGpVis().length;R.dirty=zsGpDirty();R.chips=els['#zsGpF'].innerHTML.includes('class="chip zslab "');
zsGpBulk('');R.dirty2=zsGpDirty();
G.ov.set('g0','include');R.why=[zsGpWhy(G.groups[0])[1],zsGpWhy(G.groups[1])[1],zsGpWhy(G.groups[5])[1],zsGpWhy(G.groups[3])[1],zsGpWhy(G.groups[2])[1]];
zsGpSt('man');R.man=zsGpVis().map(g=>g.id);zsGpSt('other');R.other=zsGpVis().length;zsGpSt('all');
zsGpNone();R.none=zsGpVis().length;zsGpNone();zsGpFilter('nhom <12>');R.q=zsGpVis().map(g=>g.id);
zsGpCount();R.count=els['#zsGpN'].innerHTML;R.toasts=toasts.length;
console.log(JSON.stringify(R));"""
    r = _node(js, tmp_path)
    assert (r["on0"], r["rows"], r["more"], r["escaped"], r["rows2"]) == (200, 100, True, True, 200)
    assert (r["vis1"], r["lim"], r["ex"], r["on1"]) == (200, 100, 200, 0)                    # chỉ xem thẻ: 200 nhóm, bỏ cả 200 (kể cả phần chưa vẽ)
    # ẩn thẻ: 400 nhóm, tính 319 — bỏ qua nhóm nội bộ và 80 nhóm của sale khác (Lưu thì sale đó mất nhóm: phải bấm từng dòng, hoặc chủ ý lọc
    # "Nhóm của sale khác" rồi mới Tính hàng loạt)
    assert (r["hide"], r["vis2"], r["inc"], r["skip"], r["away"]) == (["nhóm khách"], 400, 319, False, False)
    assert "80 nhóm của sale khác / nhóm tư liệu không tự thêm" in r["tinc"] and r["inc2"] == 399
    assert (r["vis3"], r["dirty"], r["chips"], r["dirty2"]) == (600, 519, True, 0)
    assert r["why"] == ["thêm tay · tính cho sale này", "nội bộ · không tính (thẻ «Nội Bộ»)", "nhóm của Sale B", "theo thẻ nhóm khách", "không tính"]
    assert r["man"] == ["g0"] and r["other"] == 80 and r["none"] == 200 and r["q"] == ["g12"]
    assert r["count"].startswith("Đang tính <b>200</b> / 600 nhóm · 199 theo thẻ · 1 thêm tay") and r["toasts"] == 4


# ---------------------------------------------------------------------------
# CRM tự chấm ô ⚡ lúc hết ngày (người dùng chốt 29/12/2026: "CRM tự chấm luôn; phần nào chưa đếm được thì đếm tay như cũ")
# ---------------------------------------------------------------------------
def _fanpage_posts(n, by="sale.a", d="2027-01-05"):
    with db.cursor() as con:
        con.execute("INSERT OR IGNORE INTO fbp_pages(page_id,name) VALUES('pg1','Fanpage team T')")
        for i in range(n):
            con.execute("""INSERT INTO fbp_posts(kind,target,d,at,text,status,created,created_by,posted) VALUES('page','pg1',?,?,'Bài','posted','x',?,?)""",
                        (d, f"{d}T09:0{i}", by, f"{d}T09:0{i}:00"))


def test_todo_crm_tu_cham_het_ngay(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    _today_msgs(eng)                                                                           # Sale A: 3 khách 1-1, 2 nhóm cộng đồng, 2 bạn mới
    for i, g in enumerate(("g3", "g4", "g5")):
        eng.msg(f"gx{i}", "acc-a", g, "self", f"2027-01-05T13:0{i}", thread="group")         # đủ 5 nhóm cộng đồng
    eng.msg("call1", "acc-a", "c1", "self", "2027-01-05T14:00", ctype="call")                 # 1 khách gọi qua Zalo (KPI 5)
    _fanpage_posts(2)                                                                          # 2 bài fanpage (KPI 2)
    zalo.pull()
    v = _checks("Sale A")
    assert {k: v[k]["status"] for k in v} == {k: "sent" for k in ("zl_greet", "zl_group", "add_zl", "call_cust", "post_page")}   # trong ngày: chưa chấm
    ad = login(client, "admin", "admin-test")
    assert ad.post("/api/todo/review", json={"d": "2027-01-05", "sale": "Sale A", "item": "add_zl", "status": "pass"}).status_code == 200
    clock.set(datetime(2027, 1, 6, 6, 30))
    zalo.pull(close_days=[date(2027, 1, 5)])                                                   # chốt ngày hôm qua
    v = _checks("Sale A")
    got = {k: (v[k]["status"], v[k]["reviewed_by"], v[k]["auto_grade"]) for k in v}
    assert got == {"zl_greet": ("fail", "CRM tự chấm (Zalo)", "zalo"), "zl_group": ("pass", "CRM tự chấm (Zalo)", "zalo"),
                   "call_cust": ("fail", "CRM tự chấm (Zalo)", "zalo"), "post_page": ("pass", "CRM tự chấm (Đăng bài)", "dangbai"),
                   "add_zl": ("pass", "admin", "")}                                            # ô người đã chấm: giữ nguyên
    assert v["zl_greet"]["review_note"] == "Số tự đếm 3 / KPI 50" and v["zl_greet"]["first_reviewed_at"] is None
    sa = login(client, "sale.a")
    r = sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "call_cust", "value": 6})   # gọi thêm bằng điện thoại
    assert r.status_code == 200
    c = r.json()["check"]
    assert (c["status"], c["reviewed_by"], c["auto_grade"], c["auto_src"]) == ("sent", None, "", "")             # số tay: trưởng nhóm chấm như cũ
    assert sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "zl_greet", "note": "khách nghỉ Tết"}).status_code == 200
    lt = login(client, "lead.t")
    assert lt.post("/api/todo/review", json={"d": "2027-01-05", "sale": "Sale A", "item": "zl_group", "status": "fail",
                                             "review_note": "nhắn sai nhóm"}).status_code == 200                # trưởng nhóm sửa kết quả của CRM
    clock.set(datetime(2027, 1, 6, 9, 0))
    zalo.pull()
    v = _checks("Sale A")
    assert (v["call_cust"]["status"], v["call_cust"]["value"]) == ("sent", 6.0)                # không chấm đè số sale nhập
    assert (v["zl_greet"]["status"], v["zl_greet"]["note"]) == ("fail", "khách nghỉ Tết")       # ghi chú thêm: vẫn là kết quả CRM
    assert (v["zl_group"]["status"], v["zl_group"]["reviewed_by"], v["zl_group"]["auto_grade"]) == ("fail", "lead.t", "zalo")   # giữ kết quả người sửa
    assert lt.post("/api/todo/review", json={"d": "2027-01-05", "sale": "Sale A", "item": "zl_group", "status": ""}).status_code == 200
    zalo.pull()
    assert _checks("Sale A")["zl_group"]["status"] == "sent"                                    # người bỏ chấm: CRM không chấm lại
    d = lt.get("/api/todo?d=2027-01-05").json()
    assert d["checks"]["Sale A"]["zl_greet"]["auto_grade"] == "zalo"
    assert "CRM tự chấm" in d["checks"]["Sale A"]["zl_greet"]["reviewed_by"]


def test_todo_crm_khong_tu_cham_ngay_mat_ket_noi_ngay_le_va_viec_bao_tay(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    eng.status = [s for s in eng.status if s["accountId"] != "acc-b"] + [
        {"accountId": "acc-b", "status": "connected", "startedAt": U("2027-01-01T07:00"), "endedAt": U("2027-01-05T09:00"), "reason": ""},
        {"accountId": "acc-b", "status": "disconnected", "startedAt": U("2027-01-05T09:00"), "endedAt": None, "reason": "đăng xuất"}]
    eng.msg("b1", "acc-b", "cb", "self", "2027-01-05T08:30")
    eng.msg("bk", "acc-b", "cb", "self", "2027-01-05T08:40", ctype="call")
    zalo.pull()
    sb = login(client, "sale.b")
    assert sb.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale B", "item": "zl_greet", "value": 40}).status_code == 200
    assert sb.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale B", "item": "fb_friend", "value": 5}).status_code == 200
    clock.set(datetime(2027, 1, 6, 6, 30))
    zalo.pull(close_days=[date(2027, 1, 5)])
    v = _checks("Sale B")
    assert (v["zl_greet"]["status"], v["zl_greet"]["auto_src"], v["zl_greet"]["reviewed_by"]) == ("sent", "nodata", None)   # nick mất kết nối: báo tay
    assert (v["fb_friend"]["status"], v["fb_friend"]["reviewed_by"]) == ("sent", None)                                       # việc không có ⚡
    assert (v["call_cust"]["status"], v["call_cust"]["reviewed_by"]) == ("sent", None)        # gọi Zalo 1 < KPI 5 ngày mất kết nối: để người chấm


def test_todo_crm_khong_tu_cham_ngay_le_va_thang_da_chot(eng, client, clock):
    clock.set(datetime(2027, 1, 5, 15, 0))
    _today_msgs(eng)
    zalo.pull()
    assert _checks("Sale A")["zl_greet"]["status"] == "sent"
    with db.cursor() as con:
        con.execute("INSERT INTO ts_holidays(d,name) VALUES('2027-01-05','Lễ giả định')")    # HCNS đặt ngày lễ sau khi CRM đã điền số
    clock.set(datetime(2027, 1, 6, 6, 30))
    zalo.pull(close_days=[date(2027, 1, 5)])
    assert {r["status"] for r in _checks("Sale A").values()} == {"sent"}                     # ngày lễ: không tự chấm
    with db.cursor() as con:
        con.execute("DELETE FROM ts_holidays")
        con.execute("INSERT INTO kpi_close(ym,data,closed_by,closed_at) VALUES('2027-01','{}','admin','2027-01-06T07:00')")
    zalo.pull(close_days=[date(2027, 1, 5)])
    assert {r["status"] for r in _checks("Sale A").values()} == {"sent"}                     # tháng đã chốt KPI: không đụng


def test_todo_leader_khong_tinh_o_crm_tu_cham(eng, client, clock):
    """To-do leader: ô ⚡ CRM đã tự chấm không tính vào "Chấm to-do của team trong 48 giờ"; ngày chỉ có ô ⚡ thì không bắt trưởng nhóm làm gì."""
    db.set_meta("todo_lead_cfg", json.dumps({"from": "2027-01-01"}))
    clock.set(datetime(2027, 1, 5, 15, 0))
    _today_msgs(eng)
    zalo.pull()
    clock.set(datetime(2027, 1, 6, 6, 30))
    zalo.pull(close_days=[date(2027, 1, 5)])
    assert {r["auto_grade"] for r in _checks("Sale A").values()} == {"zalo"}
    clock.set(datetime(2027, 1, 9, 10, 0))                                                    # quá 48 giờ, không ai chấm tay
    ad = login(client, "admin", "admin-test")
    L = next(x for x in ad.get("/api/todolead?d=2027-01-05&_=1").json()["leaders"] if x["sale"] == "Leader T")
    it = {i["k"]: i for i in L["items"]}["grade_todo"]
    assert it["status"] == "na" and "CRM tự chấm" in it["why"]
    clock.set(datetime(2027, 1, 6, 9, 0))                                                     # ngày khác: một việc báo tay + các ô ⚡
    _today_msgs_day(eng, "2027-01-06")
    zalo.pull()
    sa = login(client, "sale.a")
    assert sa.post("/api/todo/report", json={"d": "2027-01-06", "sale": "Sale A", "item": "fb_friend", "value": 5}).status_code == 200
    lt = login(client, "lead.t")
    assert lt.post("/api/todo/review", json={"d": "2027-01-06", "sale": "Sale A", "item": "fb_friend", "status": "pass"}).status_code == 200
    L = next(x for x in lt.get("/api/todolead?d=2027-01-06&_=2").json()["leaders"] if x["sale"] == "Leader T")
    it = {i["k"]: i for i in L["items"]}["grade_todo"]
    assert it["status"] == "pass" and "Đã chấm đủ 1 việc" in it["why"] and "⚡ CRM tự chấm" in it["why"]   # chỉ việc báo tay tính


def _today_msgs_day(eng, d):
    for i, conv in enumerate(("d1", "d2")):
        eng.msg(f"{d}-out{i}", "acc-a", conv, "self", f"{d}T08:1{i}")


def test_ket_ban_zalo_la_so_toi_thieu_va_cau_truoc_ngay_bat_dau(eng, client, clock):
    """Kết bạn Zalo (29/12/2026): CRM điền số người ĐÃ ĐỒNG Ý kết bạn, là số tối thiểu — sale ghi số lời mời đã gửi (lớn hơn) thì ô thành
    báo tay, trưởng nhóm chấm (CRM không tự chấm); sale không ghi thì hết ngày CRM tự chấm. Trước ngày bắt đầu: câu chữ nói đúng lý do."""
    clock.set(datetime(2027, 1, 5, 15, 0))
    _today_msgs(eng)                                                                          # Sale A: 2 người đồng ý kết bạn
    eng.msg("b1", "acc-b", "cb", "self", "2027-01-05T09:00")
    eng.friends.append({"accountId": "acc-b", "contactId": "fb1", "contactName": "Bạn B", "becameFriendAt": U("2027-01-05T10:00")})
    zalo.pull()
    assert (_checks("Sale A")["add_zl"]["value"], _checks("Sale A")["add_zl"]["auto_src"]) == (2.0, "zalo")
    sa = login(client, "sale.a")
    r = sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "add_zl", "value": 1})
    assert r.status_code == 409 and "lời mời" in r.json()["detail"]                           # không ghi nhỏ hơn số người đã đồng ý
    r = sa.post("/api/todo/report", json={"d": "2027-01-05", "sale": "Sale A", "item": "add_zl", "value": 12})   # đã gửi 12 lời mời
    assert r.status_code == 200 and (r.json()["check"]["value"], r.json()["check"]["auto_src"]) == (12.0, "")
    d = sa.get("/api/todo?d=2027-01-05").json()
    assert d["zmeta"]["friend"]["mode"] == "min" and "đồng ý kết bạn" in d["zdefs"]["friend"]
    assert d["ztodo"]["from"] == "2027-01-01" and "Sale A" in d["ztodo"]["nicks"] and "Sale B" in d["ztodo"]["nicks"]
    clock.set(datetime(2027, 1, 6, 6, 30))
    zalo.pull(close_days=[date(2027, 1, 5)])
    assert (_checks("Sale A")["add_zl"]["status"], _checks("Sale A")["add_zl"]["reviewed_by"]) == ("sent", None)        # số tay: trưởng nhóm chấm
    b = _checks("Sale B")["add_zl"]
    assert (b["value"], b["status"], b["reviewed_by"]) == (1.0, "fail", "CRM tự chấm (Zalo)")                         # không ghi: CRM tự chấm
    d = sa.get("/api/todo?d=2026-12-29").json()                                             # trước ngày bắt đầu tự đếm
    assert d["zalo"] == {} and d["ztodo"]["from"] == "2027-01-01"
    with db.cursor() as con:
        con.execute("UPDATE zl_accounts SET username='' WHERE account_id='acc-c'")             # Sale C chưa ghép nick
    assert "Sale C" not in sa.get("/api/todo?d=2027-01-05").json()["ztodo"]["nicks"]
    src = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "trước ngày đó sale báo tay như cũ" in src and "chưa có nick Zalo công ty ghép trong CRM" in src
    assert "BẮT ĐẦU TỪ 01/01/2027" in ai_view.SO_TAY and "Kết bạn Zalo = số người ĐÃ ĐỒNG Ý" in ai_view.SO_TAY
