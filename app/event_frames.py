"""Khung mẫu của Sự Kiện Lớn: các bước (diễn giải, cách làm), việc của từng phòng, lưu ý và trường thông tin riêng của mỗi loại sự kiện.

  - Một khung là một dòng event_frames, nội dung ở cột data (JSON): {fields: [...], steps: [{sid, name, when, desc, guide, tasks, notes}]}.
    Lưu cả khung kèm rev; rev cũ thì trả 409, không ghi đè bản người khác vừa lưu.
  - Tạo sự kiện = chép khung vào sự kiện (events.steps, events.fields, event_tasks, event_lessons). Sau đó hai bên không dính nhau.
  - sid là mã ổn định của bước, tid là mã của việc: lưu ý mang sang sự kiện sau tìm lại đúng bước, đúng việc theo hai mã này.
  - Trường thông tin: {fid, name, type, required, options}; giá trị của từng sự kiện ở events.info theo fid.
"""
import copy
import json
import re
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException

from . import db, event_people, work
from .main_auth import can, current_user

router = APIRouter(prefix="/api/events/frames")

DEPTS = {"BGD": "Sếp / BGĐ", "SALE": "Sale", "MKT": "Marketing", "KT": "Kế toán", "KHO": "Kho", "TM": "Thu mua", "HCNS": "HCNS"}
# Chỉ tiêu chung: (mã, tên, đơn vị). "budget" là trần chi phí — thấp hơn là tốt.
KPIS = [("data_new", "Data khách mới", "người"), ("buyers", "Khách mua sau sự kiện", "người"),
        ("revenue", "Doanh số từ khách sự kiện", "đ"), ("posts", "Bài đăng hashtag", "bài"),
        ("budget", "Chi phí (trần ngân sách)", "đ")]
KPI_KEYS = {k for k, _, _ in KPIS}
TYPES = {"text": "Chữ ngắn", "long": "Đoạn văn", "number": "Số", "money": "Số tiền", "date": "Ngày", "time": "Giờ", "select": "Danh sách chọn", "user": "Người (tài khoản CRM)"}
MAX_STEPS, MAX_TASKS, MAX_NOTES, MAX_FIELDS, NOTE_LEN = 20, 100, 50, 30, 2000

# ---------------------------------------------------------------------------
# Nội dung có sẵn: 6 bước, 31 việc
# ---------------------------------------------------------------------------
_STEPS = [
    ("b1", "Lên kế hoạch", "D-30 → D-21", "Chốt mục tiêu, ngân sách, phân vai",
     "BGĐ chốt mục tiêu chung trước, các phòng lập kế hoạch theo mục tiêu đó\nMỗi phòng gửi kế hoạch, dự toán và nhân sự của phần mình\nBGĐ duyệt kế hoạch tổng rồi mới sang Chuẩn bị"),
    ("b2", "Chuẩn bị", "D-20 → D-1", "Ấn phẩm, hàng, mời khách, đào tạo",
     "Làm ấn phẩm, mã QR và form ghi data\nNhắn mời từng khách cũ, xác nhận ngày giờ ghé\nĐóng hàng, quà theo danh sách và cài bảng giá sự kiện\nHướng dẫn người trực cách tư vấn và ghi data, sau đó BGĐ duyệt lần cuối"),
    ("b3", "Tại sự kiện", "Ngày D", "Ghi data 100% khách, chụp ảnh",
     "Ghi data mọi khách ghé: tên, SĐT, nhu cầu, khách mới hay cũ\nXin phép rồi chụp ảnh khách, mời đăng bài kèm hashtag\nCuối ngày kiểm hàng, quà còn lại và nhập hoá đơn lên KiotViet"),
    ("b4", "Sau sự kiện 72h", "D+1 → D+3", "Làm sạch data, gửi ảnh, làm quen",
     "Bỏ data trùng, tách khách mới / cũ rồi gán sale phụ trách\nKết bạn Zalo, nhắn làm quen khách mới trong 48 giờ\nGửi ảnh cho từng khách và mời đăng bài"),
    ("b5", "Chăm sóc & lan toả", "D+4 → D+30", "Chốt đơn, gom bài hashtag, tặng quà",
     "Gửi ưu đãi, chốt đơn đầu tiên\nNhắc khách chưa đăng bài sau 3 ngày, cập nhật link bài vào thẻ khách\nGửi quà cảm ơn khách đã đăng bài"),
    ("b6", "Tổng kết", "D+30", "Đo kết quả, khen thưởng, rút kinh nghiệm",
     "Họp đối chiếu kết quả với mục tiêu và chi phí\nGhi nhận khen thưởng\nLưu bài học cho sự kiện sau"),
]
_TASKS = [
    ("t01", 0, "BGD", "Chốt mục tiêu: số data khách mới, doanh số, số bài đăng hashtag, ngân sách", -30),
    ("t02", 0, "MKT", "Kế hoạch truyền thông, concept booth, chốt hashtag chính thức", -25),
    ("t03", 0, "SALE", "Lập danh sách khách cũ sẽ mời tới booth; chia chỉ tiêu data cho từng team", -25),
    ("t04", 0, "KT", "Dự toán chi phí; chính sách thưởng team (data, vé, doanh số)", -25),
    ("t05", 0, "KHO", "Danh sách hàng bán, quà tặng, mẫu thử kèm số lượng", -25),
    ("t06", 0, "HCNS", "Phân công nhân sự, lịch trực booth, đồng phục", -21),
    ("t07", 0, "BGD", "Duyệt kế hoạch tổng", -21),
    ("t08", 1, "MKT", "Thiết kế backdrop / standee, mã QR đăng ký khách, form ghi data", -10),
    ("t09", 1, "MKT", "Bài teaser trên fanpage; gửi khách cũ thông tin sự kiện + hashtag", -7),
    ("t10", 1, "SALE", "Nhắn mời từng khách cũ, xác nhận ngày giờ ghé booth", -5),
    ("t11", 1, "KT", "Bảng giá sự kiện, mã khuyến mãi trên KiotViet", -3),
    ("t12", 1, "KHO", "Xuất hàng / quà, đóng thùng, checklist vận chuyển", -3),
    ("t13", 1, "HCNS", "Đào tạo kịch bản tư vấn và cách ghi data cho người trực", -2),
    ("t14", 1, "BGD", "Duyệt lần cuối trước sự kiện", -1),
    ("t15", 2, "SALE", "Ghi data 100% khách ghé booth qua form / QR: tên, SĐT, nhu cầu, khách mới hay cũ", 0),
    ("t16", 2, "MKT", "Chụp ảnh khách cùng sản phẩm (xin phép), đặt tên ảnh theo tên + SĐT khách", 0),
    ("t17", 2, "SALE", "Mời khách chụp check-in và đăng bài kèm hashtag ngay tại booth", 0),
    ("t18", 2, "KHO", "Kiểm hàng / quà còn lại cuối mỗi ngày", 0),
    ("t19", 2, "KT", "Ghi nhận hoá đơn bán tại booth lên KiotViet trong ngày", 0),
    ("t20", 3, "SALE", "Làm sạch data: bỏ trùng SĐT, tách khách mới / khách cũ, gán sale phụ trách, nhập vào tab Khách sau sự kiện", 1),
    ("t21", 3, "MKT", "Gom ảnh lên Drive theo từng khách, gửi link ảnh cho sale phụ trách", 2),
    ("t22", 3, "SALE", "Kết bạn Zalo và nhắn làm quen 100% khách mới trong 48 giờ", 2),
    ("t23", 3, "SALE", "Gửi ảnh cho từng khách + mời đăng bài kèm hashtag", 3),
    ("t24", 3, "MKT", "Đăng album sự kiện trên fanpage, gắn hashtag", 3),
    ("t25", 3, "KT", "Đối soát doanh thu, hàng xuất – hàng về sau sự kiện", 3),
    ("t26", 4, "SALE", "Chăm khách mới theo bảng: gửi ưu đãi, chốt đơn đầu tiên", 14),
    ("t27", 4, "MKT", "Theo dõi bài đăng hashtag, gom link, chọn bài hay để repost", 14),
    ("t28", 4, "SALE", "Nhắc lại khách chưa đăng bài (sau 3 ngày), cập nhật link bài vào thẻ khách", 10),
    ("t29", 4, "KT", "Gửi quà cảm ơn khách đã đăng bài; chốt thưởng team", 20),
    ("t30", 5, "BGD", "Họp tổng kết: data mới, doanh số, số bài hashtag, chi phí trên mỗi khách", 30),
    ("t31", 5, "HCNS", "Ghi nhận khen thưởng, lưu bài học cho sự kiện sau", 30),
]
# Ngày bắt đầu của việc mẫu; không ghi = làm trong đúng ngày hạn
START = {"t02": -29, "t03": -29, "t04": -29, "t05": -29, "t06": -25, "t08": -20, "t09": -12, "t10": -7, "t11": -6, "t12": -5, "t13": -5,
         "t21": 1, "t22": 1, "t23": 2, "t24": 2, "t25": 1, "t26": 4, "t27": 4, "t28": 6, "t29": 15}
# Việc mẫu phải chờ việc nào xong trước (bàn giao giữa các phòng) và phục vụ chỉ tiêu nào
FLOW = {
    "t02": ("t01", "posts"), "t03": ("t01", "data_new"), "t04": ("t01", "budget"), "t05": ("t01", "revenue"),
    "t06": ("t01", ""), "t07": ("t02 t03 t04 t05 t06", ""),
    "t08": ("t07", "data_new"), "t09": ("t07", "posts"), "t10": ("t03 t09", "revenue"), "t11": ("t04 t07", "revenue"),
    "t12": ("t05 t07", "revenue"), "t13": ("t06 t08", "data_new"), "t14": ("t08 t09 t10 t11 t12 t13", ""),
    "t15": ("t14", "data_new"), "t16": ("t14", "posts"), "t17": ("t14", "posts"), "t18": ("t14", "budget"),
    "t19": ("t14", "revenue"),
    "t20": ("t15", "data_new"), "t21": ("t16 t20", "posts"), "t22": ("t20", "buyers"), "t23": ("t21 t22", "posts"),
    "t24": ("t21", "posts"), "t25": ("t18 t19", "revenue"),
    "t26": ("t22", "buyers"), "t27": ("t23", "posts"), "t28": ("t23", "posts"), "t29": ("t27 t28", "posts"),
    "t30": ("t25 t26 t29", ""), "t31": ("t30", ""),
}
GATES = {"t07", "t14", "t30"}   # BGĐ duyệt: chưa xong thì không chuyển sang bước sau
_LEAD = ("Người phụ trách chính", "user")
# Trường gợi ý của từng loại: (tên, kiểu[, bắt buộc[, lựa chọn]]). Khung đầu tiên là khung mặc định
_KINDS = [
    ("Hội chợ, gian hàng", [_LEAD, ("Vị trí gian hàng", "text"), ("Ngày dựng gian hàng", "date"), ("Số người trực mỗi ca", "number"),
                            ("Sản phẩm trưng bày", "long"), ("Quà check-in", "text")]),
    ("Hội thảo khách hàng", [_LEAD, ("Chủ đề", "text"), ("Số khách mời", "number", True), ("Đối tượng khách", "select", False, ["Khách cũ", "Khách mới", "Cả hai"]),
                             ("Diễn giả", "text"), ("Giờ đón khách", "time"), ("Hạn chốt danh sách khách", "date")]),
    ("Ra mắt sản phẩm", [_LEAD, ("Sản phẩm ra mắt", "text", True), ("Ngày hàng về kho", "date"), ("Chính sách giá ra mắt", "long"),
                         ("Số mẫu thử", "number"), ("Khách mời đặc biệt", "text")]),
    ("Tri ân khách hàng", [_LEAD, ("Nhóm khách được mời", "text", True), ("Số khách mời", "number"), ("Quà mỗi khách", "text"),
                           ("Chi phí quà mỗi khách", "money"), ("Đưa đón khách", "select", False, ["Không", "Có"])]),
]


def default_steps():
    return [dict(zip(("sid", "name", "when", "desc", "guide"), s)) for s in _STEPS]


def seed(con):
    """Lần đầu chạy: tạo khung mẫu có sẵn. Các loại dùng chung 31 việc làm bản nháp, khác nhau ở trường thông tin; chỉ khung đầu (hội chợ) gọi nơi tổ chức là booth."""
    if con.execute("SELECT 1 FROM event_frames").fetchone():
        return
    steps = default_steps()
    for s in steps:
        s["tasks"], s["notes"] = [], []
    for tid, p, dept, text, off in _TASKS:
        deps, kpi = FLOW.get(tid, ("", ""))
        steps[p]["tasks"].append({"tid": tid, "dept": dept, "text": text, "start": START.get(tid, off), "off": off, "deps": deps.split(), "kpi": kpi, "gate": int(tid in GATES)})
    for i, (name, fields) in enumerate(_KINDS):
        if i == 1:
            for t in (t for s in steps for t in s["tasks"]):
                t["text"] = t["text"].replace("booth", "sự kiện")
        F = [{"fid": f"f{n}", "name": f[0], "type": f[1], "required": int(len(f) > 2 and f[2]), "options": list(f[3]) if len(f) > 3 else []} for n, f in enumerate(fields, 1)]
        _insert(con, name, {"fields": F, "steps": steps}, "CRM")


# ---------------------------------------------------------------------------
# Kiểm dữ liệu gửi lên
# ---------------------------------------------------------------------------
def _bad(msg):
    raise HTTPException(400, msg)


def loads(v, default):
    try:
        return json.loads(v) if v else default
    except (TypeError, ValueError):
        return default


def steps_of(raw):
    """Bước của sự kiện; sự kiện tạo trước khi có khung mẫu thì dùng 6 bước có sẵn."""
    return loads(raw, None) or default_steps()


def _text(v, name, most, need=False):
    v = v.strip() if isinstance(v, str) else ""
    if need and not v:
        _bad(f"Nhập {name}")
    if len(v) > most:
        _bad(f"{name[:1].upper() + name[1:]}: tối đa {most} ký tự")
    return v


def _list(v, most, name):
    if not isinstance(v, list) or any(not isinstance(x, dict) for x in v):
        _bad("Dữ liệu không hợp lệ. Tải lại trang rồi thử lại")
    if len(v) > most:
        _bad(f"Tối đa {most} {name}")
    return v


def _ids(rows, key, prefix):
    """Giữ mã đang có, cấp mã cho dòng mới; mã trùng là dữ liệu hỏng."""
    out = []
    for r in rows:
        k = r.get(key) or prefix + uuid.uuid4().hex[:8]
        if not isinstance(k, str) or not re.fullmatch(r"[a-z0-9]{1,20}", k) or k in out:
            _bad("Dữ liệu không hợp lệ. Tải lại trang rồi thử lại")
        out.append(k)
    return out


def clean_steps(v):
    v = _list(v, MAX_STEPS, "bước")
    if not v:
        _bad("Cần ít nhất một bước")
    return [{"sid": sid, "name": _text(s.get("name"), "tên bước", 80, True), "when": _text(s.get("when"), "thời gian", 60),
             "desc": _text(s.get("desc"), "diễn giải", 1000), "guide": _text(s.get("guide"), "cách làm", 5000)} for s, sid in zip(v, _ids(v, "sid", "b"))]


def clean_fields(v):
    v, out = _list(v, MAX_FIELDS, "trường"), []
    for f, fid in zip(v, _ids(v, "fid", "f")):
        name, opts = _text(f.get("name"), "tên trường", 80, True), f.get("options") if isinstance(f.get("options"), list) else []
        if f.get("type") not in TYPES:
            _bad(f"Chọn kiểu nhập cho “{name}”")
        opts = list(dict.fromkeys(o for o in (_text(o, "lựa chọn", 80) for o in opts) if o)) if f["type"] == "select" else []
        if f["type"] == "select" and not 1 < len(opts) <= 30:
            _bad(f"“{name}” cần từ 2 đến 30 lựa chọn")
        out.append({"fid": fid, "name": name, "type": f["type"], "required": int(bool(f.get("required"))), "options": opts})
    return out


def clean_info(fields, v):
    """Giá trị của các trường theo đúng kiểu; bỏ ô trống và mã lạ. Thiếu ô bắt buộc hoặc sai kiểu thì báo tên ô."""
    v, out = v if isinstance(v, dict) else {}, {}
    for f in fields:
        x, t = v.get(f["fid"]), f["type"]
        x = x.strip() if isinstance(x, str) else x
        if x in (None, ""):
            if f["required"]:
                _bad(f"Nhập “{f['name']}”")
            continue
        try:
            if t in ("number", "money"):
                x = float(x)
                if not 0 <= x < 1e15:
                    raise ValueError
                x = int(x) if x == int(x) else x
            elif not isinstance(x, str):
                raise ValueError
            elif t == "date":
                x = date.fromisoformat(x).isoformat()
            elif t == "time":
                x = datetime.strptime(x, "%H:%M").strftime("%H:%M")
            elif t == "select" and x not in f["options"] or t == "user" and x not in event_people.names():
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            _bad(f"“{f['name']}” chưa đúng, nhập lại")
        out[f["fid"]] = _text(x, f"“{f['name']}”", 3000 if t == "long" else 300) if isinstance(x, str) else x
    return out


def keep_info(fields, info):
    """Giá trị đang có sau khi sửa trường: bỏ trường đã xoá và giá trị không còn đúng kiểu; số đổi sang chữ thì giữ dạng chữ."""
    out = {}
    for f in fields:
        v = info.get(f["fid"])
        if f["type"] in ("text", "long") and isinstance(v, (int, float)):
            v = str(v)
        elif f["type"] == "user" and isinstance(v, str) and v not in event_people.names():
            v = event_people.match(v)
        try:
            out |= clean_info([{**f, "required": 0}], {f["fid"]: v})
        except HTTPException:
            pass
    return out


def _clean(v):
    """Cả khung: bước, việc, lưu ý, trường. Việc bị xoá thì rút khỏi danh sách phải chờ, lưu ý của nó thành lưu ý của bước."""
    raw = _list(v.get("steps"), MAX_STEPS, "bước")
    steps, tasks = clean_steps(raw), [_list(s.get("tasks") or [], MAX_TASKS, "việc mỗi bước") for s in raw]
    ids = iter(_ids([t for ts in tasks for t in ts], "tid", "x"))
    for s, r, ts in zip(steps, raw, tasks):
        s["tasks"] = []
        for t in ts:
            if t.get("dept") not in DEPTS:
                _bad("Chọn phòng ban cho việc")
            off = t.get("off") or 0
            if type(off) is not int or abs(off) > 730:
                _bad("Hạn của việc tính bằng số ngày so với ngày D, tối đa 730")
            start = t.get("start")
            if start is not None and (type(start) is not int or not -730 <= start <= off):
                _bad("Ngày bắt đầu phải trước hoặc trùng hạn, tối đa 730 ngày so với ngày D")
            s["tasks"].append({"tid": next(ids), "dept": t["dept"], "text": _text(t.get("text"), "việc cần làm", 500, True), "start": start, "off": off,
                               "deps": t.get("deps") if isinstance(t.get("deps"), list) else [], "kpi": t.get("kpi") if t.get("kpi") in KPI_KEYS else "", "gate": int(bool(t.get("gate")))})
        s["notes"] = [{"body": _text(n.get("body"), "lưu ý", NOTE_LEN, True), "level": int(bool(n.get("level"))), "tid": n.get("tid")}
                      for n in _list(r.get("notes") or [], MAX_NOTES, "lưu ý mỗi bước")]
    live = {t["tid"]: t for s in steps for t in s["tasks"]}
    for t in live.values():
        t["deps"] = [d for d in dict.fromkeys(x for x in t["deps"] if isinstance(x, str)) if d in live and d != t["tid"]]
    for t in live.values():
        stack, seen = list(t["deps"]), set()
        while stack:
            x = stack.pop()
            if x == t["tid"]:
                _bad(f"“{t['text'][:60]}” đang chờ vòng tròn: việc nó chờ cũng (gián tiếp) chờ chính nó")
            if x not in seen:
                seen.add(x)
                stack.extend(live[x]["deps"])
    for s in steps:
        own = {t["tid"] for t in s["tasks"]}
        for n in s["notes"]:
            n["tid"] = n["tid"] if isinstance(n["tid"], str) and n["tid"] in own else None
    return {"fields": clean_fields(v.get("fields") or []), "steps": steps}


# ---------------------------------------------------------------------------
# Khung mẫu
# ---------------------------------------------------------------------------
def _insert(con, name, data, who):
    return con.execute("INSERT INTO event_frames(name,data,rev,updated,updated_by) VALUES(?,?,0,?,?)",
                       (name, json.dumps(data, ensure_ascii=False), work.now().isoformat(timespec="seconds"), who)).lastrowid


def _frame(r):
    if not r:
        raise HTTPException(404, "Khung mẫu này không còn. Tải lại để xem")
    d = loads(r["data"], {})
    return {"id": r["id"], "name": r["name"], "rev": r["rev"], "updated": r["updated"], "updated_by": r["updated_by"], "fields": d.get("fields") or [], "steps": d["steps"]}


def pick(con, fid):
    """Khung để tạo sự kiện; không chọn thì lấy khung đầu tiên."""
    return _frame(con.execute("SELECT * FROM event_frames WHERE id=?", (fid,)).fetchone() if fid else con.execute("SELECT * FROM event_frames ORDER BY id LIMIT 1").fetchone())


def _editor(user):
    if not can(user, "event_edit"):
        raise HTTPException(403, "Chỉ người điều phối sự kiện được sửa khung mẫu")
    return user.get("display_name") or user["username"]


def _name(con, v, fid=0):
    name = _text(v, "tên khung mẫu", 80, True)
    if any(r["name"].casefold() == name.casefold() for r in con.execute("SELECT name FROM event_frames WHERE id<>?", (fid,))):
        _bad("Đã có khung mẫu tên này")
    return name


@router.get("")
def frames(user=Depends(current_user)):
    out = []
    for r in db.rows("SELECT * FROM event_frames ORDER BY id"):
        f = _frame(r)
        out.append({k: f[k] for k in ("id", "name", "fields", "updated", "updated_by")} | {"steps": len(f["steps"]), "tasks": sum(len(s["tasks"]) for s in f["steps"])})
    return out


@router.get("/{fid}")
def frame(fid: int, user=Depends(current_user)):
    return {**_frame(db.one("SELECT * FROM event_frames WHERE id=?", (fid,))), "depts": DEPTS}


@router.post("")
def copy_frame(body: dict, user=Depends(current_user)):
    """Khung mới luôn là bản sao của một khung đang có (from), sửa tiếp từ đó."""
    who = _editor(user)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        src = pick(con, body.get("from") if type(body.get("from")) is int else None)
        return {"ok": True, "id": _insert(con, _name(con, body.get("name")), copy.deepcopy({"fields": src["fields"], "steps": src["steps"]}), who)}


@router.post("/{fid}")
def save_frame(fid: int, body: dict, user=Depends(current_user)):
    who, data = _editor(user), _clean(body)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        old = _frame(con.execute("SELECT * FROM event_frames WHERE id=?", (fid,)).fetchone())
        if body.get("rev") != old["rev"]:
            raise HTTPException(409, "Khung mẫu vừa có người khác sửa. Tải lại rồi sửa tiếp")
        sids, tids = {s["sid"] for s in data["steps"]}, {t["tid"] for s in data["steps"] for t in s["tasks"]}
        for s in old["steps"]:
            if s["sid"] not in sids and any(t["tid"] not in tids for t in s["tasks"]):
                _bad(f"Bước “{s['name']}” còn việc. Chuyển hoặc xoá các việc đó trước")
        con.execute("UPDATE event_frames SET name=?, data=?, rev=rev+1, updated=?, updated_by=? WHERE id=?",
                    (_name(con, body.get("name"), fid), json.dumps(data, ensure_ascii=False), work.now().isoformat(timespec="seconds"), who, fid))
    return {"ok": True, "rev": old["rev"] + 1}


@router.delete("/{fid}")
def drop_frame(fid: int, user=Depends(current_user)):
    """Xoá khung mẫu; sự kiện đã tạo từ khung này không đổi."""
    _editor(user)
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        _frame(con.execute("SELECT * FROM event_frames WHERE id=?", (fid,)).fetchone())
        if con.execute("SELECT COUNT(*) n FROM event_frames").fetchone()["n"] < 2:
            _bad("Cần giữ ít nhất một khung mẫu")
        con.execute("DELETE FROM event_frames WHERE id=?", (fid,))
    return {"ok": True}
