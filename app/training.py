"""Đào tạo: tài liệu học chia theo khoá học — video / tệp tải lên máy chủ, hoặc link ngoài (YouTube, Google Drive…).

- Ai có trang Đào tạo (mặc định mọi nhóm quyền, bước nâng cấp training_page_v1) cũng xem và tải về được; tạo khoá học, đăng / sửa / xoá /
  đổi thứ tự tài liệu cần quyền training_manage (mặc định Ban giám đốc, quản trị) — kiểm ở máy chủ cho mọi lệnh ghi, kể cả từng khúc tải lên.
- Tệp nằm ở <thư mục DB>/training (VPS: /app/data/training), tên trên đĩa là chuỗi ngẫu nhiên; DB giữ tên gốc, loại (theo đuôi tệp, không
  tin loại trình duyệt gửi) và kích thước. Không lên Postgres, không đi qua files.py (chỉ dành cho ảnh / PDF ≤ 4 MB gửi dạng base64).
- Tải lên từng khúc ≤ 8 MB: PUT /upload (bắt đầu) → PUT /upload/{uid}?offset=… (thân request thô, ghi thẳng vào <uid>.part bằng
  request.stream(): không đệm ra /tmp — VPS chỉ có 128 MB — và không cần python-multipart) → POST /upload/{uid}/finish (đủ kích thước thì
  đổi tên thành tệp chính + tạo tài liệu). Phiên tải ghi ở <uid>.json nên máy chủ khởi động lại vẫn gửi tiếp được. Bắt đầu / từng khúc / huỷ
  dùng PUT / DELETE: middleware chỉ sao lưu và báo "có cập nhật" (live) sau POST, nên một tệp 2 GB không sinh 256 sự kiện.
- Xem / tải: FileResponse của Starlette (Range 206 để tua video, iPhone / Safari mới phát được); chỉ loại an toàn mới mở ngay (inline).
"""
import json
import os
import re
import secrets
import shutil
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote, urlparse

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.requests import ClientDisconnect

from . import config, db, work
from .main_auth import can, current_user

router = APIRouter(prefix="/api/training")
MAX_BYTES = 2 * 1024 ** 3          # mỗi tệp tối đa 2 GB
CHUNK = 8 * 1024 ** 2              # mỗi lần gửi tối đa 8 MB
RESERVE = 2 * 1024 ** 3            # ổ đĩa luôn chừa 2 GB trống cho CRM (DB, bản sao lưu)
STALE = 24 * 3600                  # lượt tải bỏ dở (không nhận thêm khúc nào) quá 24 giờ thì dọn
IDLE = 30                          # đang nhận một khúc mà 30 giây không thêm byte nào (mạng điện thoại rớt im lặng): bỏ khúc, nhả lượt tải
# Loại tệp nhận được: đuôi → loại (mime) dùng khi phát / tải về. Đuôi khác (exe, html, svg, js…) bị chặn.
EXT = {"mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/quicktime", "webm": "video/webm", "mkv": "video/x-matroska",
       "mp3": "audio/mpeg", "m4a": "audio/mp4", "wav": "audio/wav",
       "pdf": "application/pdf", "doc": "application/msword", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
       "xls": "application/vnd.ms-excel", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
       "ppt": "application/vnd.ms-powerpoint", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
       "txt": "text/plain", "csv": "text/csv",
       "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
       "zip": "application/zip", "rar": "application/vnd.rar", "7z": "application/x-7z-compressed"}
INLINE = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp"}      # cùng video/*, audio/*: mở xem ngay; loại khác luôn tải về
KINDS_TXT = "video (mp4, mov, webm, mkv), âm thanh (mp3, m4a, wav), tài liệu (pdf, Word, Excel, PowerPoint, txt, csv), ảnh (png, jpg, gif, webp), tệp nén (zip, rar, 7z)"
_ID = re.compile(r"[A-Za-z0-9_-]{20,40}")
_busy = set()                      # lượt tải đang ghi một khúc (uvicorn một tiến trình → giữ trong bộ nhớ là đủ)


def _dir():
    """Thư mục tệp: tính lại mỗi lần gọi (bài kiểm tra đổi config.DB_PATH sang thư mục tạm)."""
    d = Path(config.DB_PATH).parent / "training"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _now():
    return work._iso(work.now())        # giờ Việt Nam (container chạy giờ UTC)


def _free():
    return shutil.disk_usage(_dir()).free


def _need(user):
    if not can(user, "training_manage"):
        raise HTTPException(403, "Chưa được cấp quyền đăng / sửa tài liệu đào tạo (nhờ quản trị cấp ở Cài đặt → Phân quyền)")


def _inline(mime):
    return (mime or "").startswith(("video/", "audio/")) or mime in INLINE


def _num(x, d=1):
    return f"{x:.{d}f}".replace(".", ",")


def _gb(n):
    return _num(n / 1024 ** 3)


def _mb(n):
    return _num(n / 1024 ** 2) + " MB"


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _line(v, n):
    """Chữ một dòng: gộp khoảng trắng / xuống dòng, tối đa n ký tự."""
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _para(v, n):
    """Ghi chú nhiều dòng: bỏ ký tự điều khiển (giữ xuống dòng), tối đa n ký tự."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(v or "").replace("\r\n", "\n")).strip()[:n]


def _fname(v):
    """Tên tệp gốc: chỉ lấy phần tên (bỏ đường dẫn), bỏ ký tự điều khiển / xuống dòng / nháy kép, tối đa 150 ký tự (giữ đuôi)."""
    s = re.sub(r"[\x00-\x1f\x7f\"]", "", re.split(r"[\\/]", str(v or ""))[-1]).strip()
    if len(s) > 150:
        stem, dot, ext = s.rpartition(".")
        s = stem[:149 - len(ext)] + "." + ext if dot and 0 < len(ext) <= 10 else s[:150]
    return s


def _ext(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _stem(name):
    return _line(name.rsplit(".", 1)[0] if "." in name else name, 200) or _line(name, 200)


def _url(v):
    u = str(v or "").strip()
    if len(u) > 2000 or not re.fullmatch(r"https?://[^\s<>\"']+", u, re.I):
        raise HTTPException(400, "Link phải bắt đầu bằng https:// (hoặc http://)")
    return u


def _disp(kind, name):
    """inline / attachment kèm tên gốc: filename= (bỏ dấu, cho trình duyệt cũ) và filename*= (UTF-8, giữ tên tiếng Việt)."""
    name = name or "tai-lieu"
    a = unicodedata.normalize("NFKD", name.replace("đ", "d").replace("Đ", "D")).encode("ascii", "ignore").decode()
    a = re.sub(r"[^A-Za-z0-9._() -]", "_", a).strip() or "tai-lieu"
    return f"{kind}; filename=\"{a}\"; filename*=UTF-8''{quote(name, safe='')}"


async def _body(request):
    try:
        b = await request.json()
    except ValueError:
        return {}
    if b is None:
        return {}
    if not isinstance(b, dict):
        raise HTTPException(400, "Dữ liệu gửi lên không hợp lệ")
    return b


def _paths(uid):
    d = _dir()
    return d / (uid + ".part"), d / (uid + ".json")


def _size(p):
    try:
        return p.stat().st_size
    except OSError:
        return None


def _sess(uid, user):
    """Phiên tải của chính người này: (thông tin, <uid>.part, <uid>.json)."""
    gone = HTTPException(404, "Lượt tải đã hết hạn hoặc đã huỷ — chọn lại tệp để tải lên")
    if not _ID.fullmatch(uid or ""):
        raise gone
    part, meta = _paths(uid)
    try:
        s = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise gone
    if not isinstance(s, dict) or s.get("user") != user["username"]:
        raise gone
    return s, part, meta


def _drop(uid):
    for p in _paths(uid):
        try:
            p.unlink()
        except OSError:
            pass


def _rm(fid):
    if fid and _ID.fullmatch(fid):
        try:
            (_dir() / fid).unlink()
        except OSError:
            pass


def _cut(part, n):
    try:
        os.truncate(part, n)
    except OSError:
        pass


def cleanup():
    """Dọn lượt tải bỏ dở: quá 24 giờ không nhận thêm khúc nào (tính theo giờ sửa của <uid>.part)."""
    d, t = _dir(), time.time()
    for p in list(d.glob("*.json")) + list(d.glob("*.part")):
        uid = p.name.rsplit(".", 1)[0]
        if uid in _busy:
            continue
        part = d / (uid + ".part")
        try:
            m = (part if part.exists() else p).stat().st_mtime
        except OSError:
            continue
        if t - m > STALE:
            _drop(uid)


def _pending():
    """Số byte các lượt tải đang dở còn sẽ ghi (hai lượt song song không cùng lọt qua bước kiểm dung lượng)."""
    n = 0
    for p in _dir().glob("*.json"):
        try:
            n += max(0, int(json.loads(p.read_text(encoding="utf-8"))["size"]) - (_size(p.with_suffix(".part")) or 0))
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return n


def _move(con, table, where, args, iid, step):
    """Đổi chỗ với dòng liền trước (step < 0) / liền sau (step > 0) rồi đánh số lại 0, 1, 2…"""
    ids = [r[0] for r in con.execute(f"SELECT id FROM {table} WHERE {where} ORDER BY position, id", args)]
    i = ids.index(iid)
    j = i + (1 if step > 0 else -1)
    if 0 <= j < len(ids):
        ids[i], ids[j] = ids[j], ids[i]
    for p, x in enumerate(ids):
        con.execute(f"UPDATE {table} SET position=? WHERE id=?", (p, x))


def _next_pos(con, cid):
    return con.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM training_items WHERE course_id=?", (cid,)).fetchone()[0]


@router.get("")
def overview(user=Depends(current_user)):
    """Các khoá học (kèm số tài liệu, số video, dung lượng) và tài liệu từng khoá theo thứ tự."""
    cs = db.rows("SELECT id, name, note, position, created, updated FROM training_courses ORDER BY position, id")
    by = {c["id"]: c for c in cs}
    for c in cs:
        c.update(n_items=0, n_video=0, bytes=0, items=[])
    for i in db.rows("""SELECT id, course_id, kind, title, note, position, name, mime, bytes, url, created, created_name, updated
                        FROM training_items ORDER BY position, id"""):
        c = by.get(i["course_id"])
        if not c:
            continue
        i["inline"] = i["kind"] != "link" and _inline(i["mime"])
        c["items"].append(i)
        c["n_items"] += 1
        c["n_video"] += 1 if i["kind"] == "video" else 0
        c["bytes"] += i["bytes"] or 0
    out = {"courses": cs, "can_manage": can(user, "training_manage"),
           "limits": {"max_bytes": MAX_BYTES, "chunk": CHUNK, "exts": sorted(EXT)}}
    if out["can_manage"]:
        out["disk"] = {"used": sum(c["bytes"] for c in cs), "free": _free()}
    return out


@router.post("/courses")
async def courses_save(request: Request, user=Depends(current_user)):
    """Tạo / sửa ({id?, name, note}), đổi thứ tự ({id, move: -1 | 1}), xoá ({id, delete, confirm}) khoá học.
    Khoá còn tài liệu mà chưa xác nhận → 409 kèm số tài liệu; xoá thật thì xoá cả tệp trên đĩa."""
    _need(user)
    b = await _body(request)
    cid, now, me = _int(b.get("id")), _now(), user["username"]
    if cid and not db.one("SELECT 1 FROM training_courses WHERE id=?", (cid,)):
        raise HTTPException(404, "Không tìm thấy khoá học")
    if cid and b.get("delete"):
        with db.cursor() as con:
            fids = [r[0] for r in con.execute("SELECT file_id FROM training_items WHERE course_id=?", (cid,))]
            if fids and not b.get("confirm"):
                return JSONResponse({"detail": f"Khoá học còn {len(fids)} tài liệu — xác nhận để xoá cả tài liệu và tệp trên máy chủ",
                                     "items": len(fids)}, 409)
            con.execute("DELETE FROM training_items WHERE course_id=?", (cid,))
            con.execute("DELETE FROM training_courses WHERE id=?", (cid,))
        for f in fids:
            _rm(f)
        return {"ok": True, "removed": len(fids)}
    if cid and b.get("move"):
        with db.cursor() as con:
            _move(con, "training_courses", "1=1", (), cid, _int(b["move"]))
        return {"ok": True}
    name = _line(b.get("name"), 120)
    if not name:
        raise HTTPException(400, "Nhập tên khoá học")
    note = _para(b.get("note"), 500)
    with db.cursor() as con:
        if cid:
            con.execute("UPDATE training_courses SET name=?, note=?, updated=?, updated_by=? WHERE id=?", (name, note, now, me, cid))
        else:
            pos = con.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM training_courses").fetchone()[0]
            cid = con.execute("INSERT INTO training_courses(name,note,position,created,created_by,updated,updated_by) VALUES(?,?,?,?,?,?,?)",
                              (name, note, pos, now, me, now, me)).lastrowid
    return {"ok": True, "id": cid}


@router.post("/items")
async def items_save(request: Request, user=Depends(current_user)):
    """Thêm link ({course_id, url, title?, note?}); sửa ({id, title?, note?, url? (link), course_id? = chuyển khoá});
    đổi thứ tự ({id, move: -1 | 1}); xoá ({id, delete} — xoá cả tệp trên đĩa)."""
    _need(user)
    b = await _body(request)
    iid, now, me = _int(b.get("id")), _now(), user["username"]
    it = db.one("SELECT * FROM training_items WHERE id=?", (iid,)) if iid else None
    if iid and not it:
        raise HTTPException(404, "Không tìm thấy tài liệu")
    if it and b.get("delete"):
        with db.cursor() as con:
            con.execute("DELETE FROM training_items WHERE id=?", (iid,))
        _rm(it["file_id"])
        return {"ok": True}
    if it and b.get("move"):
        with db.cursor() as con:
            _move(con, "training_items", "course_id=?", (it["course_id"],), iid, _int(b["move"]))
        return {"ok": True}
    cid = _int(b.get("course_id")) or (it["course_id"] if it else 0)
    if not db.one("SELECT 1 FROM training_courses WHERE id=?", (cid,)):
        raise HTTPException(400, "Không tìm thấy khoá học — tải lại trang rồi thử lại")
    kind = it["kind"] if it else "link"
    url = _url(b.get("url")) if kind == "link" and (not it or "url" in b) else (it["url"] if it else None)
    title = _line(b.get("title"), 200) if "title" in b or not it else it["title"]
    title = title or (_stem(it["name"] or "") if it and kind != "link" else urlparse(url or "").netloc[:200]) or "Tài liệu"
    note = _para(b.get("note"), 1000) if "note" in b or not it else it["note"]
    with db.cursor() as con:
        if it:
            pos = it["position"] if cid == it["course_id"] else _next_pos(con, cid)      # chuyển sang khoá khác: xếp cuối khoá mới
            con.execute("UPDATE training_items SET course_id=?, title=?, note=?, url=?, position=?, updated=?, updated_by=? WHERE id=?",
                        (cid, title, note, url, pos, now, me, iid))
        else:
            iid = con.execute("""INSERT INTO training_items(course_id,kind,title,note,position,url,created,created_by,created_name,updated,updated_by)
                                 VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                              (cid, "link", title, note, _next_pos(con, cid), url, now, me, user.get("display_name") or me, now, me)).lastrowid
    return {"ok": True, "id": iid}


@router.put("/upload")
async def upload_start(request: Request, user=Depends(current_user)):
    """Bắt đầu tải một tệp lên ({course_id, name, size, title?, note?}) → {uid, chunk, received}. Kiểm loại tệp, 2 GB, chỗ trống trên ổ."""
    _need(user)
    b = await _body(request)
    cid = _int(b.get("course_id"))
    if not db.one("SELECT 1 FROM training_courses WHERE id=?", (cid,)):
        raise HTTPException(400, "Không tìm thấy khoá học — tải lại trang rồi thử lại")
    name = _fname(b.get("name"))
    ext = _ext(name)
    if ext not in EXT:
        raise HTTPException(400, f"Không nhận tệp {'.' + ext if ext else 'không có đuôi'} — chỉ nhận {KINDS_TXT}")
    size = _int(b.get("size"))
    if size <= 0:
        raise HTTPException(400, "Tệp trống, không có gì để tải lên")
    if size > MAX_BYTES:
        raise HTTPException(400, f"Tệp {_gb(size)} GB lớn hơn mức tối đa 2 GB — nén nhỏ lại hoặc cắt thành nhiều phần")
    cleanup()
    free = _free() - _pending()
    if free < size + RESERVE:
        raise HTTPException(400, f"Máy chủ chỉ còn trống {_gb(max(free, 0))} GB, chưa nhận được tệp {_gb(size)} GB (luôn chừa 2 GB cho CRM)"
                                 " — nhờ quản trị dọn bớt tài liệu cũ")
    uid = secrets.token_urlsafe(24)
    part, meta = _paths(uid)
    meta.write_text(json.dumps({"course_id": cid, "name": name, "mime": EXT[ext], "size": size, "title": _line(b.get("title"), 200),
                                "note": _para(b.get("note"), 1000), "user": user["username"], "at": _now()}, ensure_ascii=False), encoding="utf-8")
    part.write_bytes(b"")
    return {"uid": uid, "chunk": CHUNK, "received": 0}


@router.put("/upload/{uid}")
async def upload_chunk(uid: str, request: Request, offset: int = Query(..., ge=0), user=Depends(current_user)):
    """Nhận một khúc (thân request thô, ≤ CHUNK byte) ghi tiếp vào <uid>.part. offset phải đúng số byte máy chủ đã có, lệch thì 409 kèm
    received để trình duyệt gửi tiếp đúng chỗ. Chỉ khai request / offset / người dùng: khai thêm body, UploadFile… thì FastAPI đọc hết thân
    vào bộ nhớ trước. Khúc hỏng giữa chừng (mất mạng, huỷ, quá cỡ) bị cắt bỏ để gửi lại từ đúng offset cũ."""
    _need(user)
    s, part, meta = _sess(uid, user)
    if uid in _busy:
        return JSONResponse({"detail": "Khúc trước của tệp này còn đang ghi — chờ giây lát", "busy": True}, 409)
    have = _size(part)
    if have is None:
        raise HTTPException(404, "Lượt tải đã hết hạn hoặc đã huỷ — chọn lại tệp để tải lên")
    if offset != have:
        return JSONResponse({"detail": f"Máy chủ đã nhận {have} byte — gửi tiếp từ đó", "received": have}, 409)
    room = min(CHUNK, int(s["size"]) - have)
    if room <= 0:
        raise HTTPException(400, "Đã nhận đủ tệp")
    cl = request.headers.get("content-length") or ""
    if cl.isdigit() and int(cl) > room:
        raise HTTPException(400, "Khúc gửi lên lớn hơn phần còn lại của tệp")
    if _free() < room + RESERVE // 2:
        raise HTTPException(400, "Ổ đĩa máy chủ sắp đầy — đã dừng tải lên, nhờ quản trị dọn bớt tài liệu cũ")
    _busy.add(uid)
    n = 0
    try:
        async with await anyio.open_file(part, "r+b") as f:        # r+b: lượt đã bị huỷ (xoá tệp) thì không tạo lại
            await f.seek(have)
            body = request.stream().__aiter__()
            while True:
                with anyio.fail_after(IDLE):
                    try:
                        c = await body.__anext__()
                    except StopAsyncIteration:
                        break
                if not c:
                    continue
                n += len(c)
                if n > room:
                    raise HTTPException(400, "Khúc gửi lên lớn hơn phần còn lại của tệp")
                await f.write(c)
    except (HTTPException, ClientDisconnect, OSError) as e:       # TimeoutError (quá IDLE) cũng là OSError
        _cut(part, have)
        if isinstance(e, ClientDisconnect):
            return Response(status_code=400)                      # người dùng huỷ / mất mạng: không còn ai nhận câu trả lời
        if isinstance(e, TimeoutError):
            raise HTTPException(408, "Mạng chậm hoặc mất kết nối — gửi lại khúc này")
        if isinstance(e, FileNotFoundError):
            raise HTTPException(404, "Lượt tải đã bị huỷ")
        if isinstance(e, OSError):
            raise HTTPException(500, "Không ghi được tệp lên ổ đĩa máy chủ — thử lại sau")
        raise
    finally:
        _busy.discard(uid)
    return {"received": have + n}


@router.post("/upload/{uid}/finish")
async def upload_finish(uid: str, request: Request, user=Depends(current_user)):
    """Đã nhận đủ tệp → đổi tên <uid>.part thành tệp chính và thêm tài liệu vào cuối khoá học ({title?, note?} ghi đè lúc bắt đầu).
    Gọi lại cho lượt đã xong (mạng rớt đúng lúc trả lời, trình duyệt tự gửi lại) → trả đúng tài liệu đã tạo, không báo lỗi, không tạo bản trùng."""
    _need(user)
    b = await _body(request)
    if _ID.fullmatch(uid or ""):
        r = db.one("SELECT id FROM training_items WHERE file_id=? AND created_by=?", (uid, user["username"]))
        if r:
            return {"ok": True, "id": r["id"]}
    s, part, meta = _sess(uid, user)
    if uid in _busy:
        return JSONResponse({"detail": "Khúc cuối còn đang ghi — chờ giây lát", "busy": True}, 409)
    have, size = _size(part), int(s["size"])
    if have != size:
        raise HTTPException(400, f"Chưa nhận đủ tệp ({_mb(have or 0)} / {_mb(size)}) — gửi tiếp rồi hoàn tất")
    title = _line(b.get("title"), 200) or s.get("title") or _stem(s["name"])
    note = _para(b.get("note"), 1000) if "note" in b else s.get("note") or ""
    dst = part.parent / uid
    os.replace(part, dst)
    now, me = _now(), user["username"]
    try:
        with db.cursor() as con:
            cur = con.execute("""INSERT INTO training_items(course_id,kind,title,note,position,file_id,name,mime,bytes,created,created_by,created_name,
                                                            updated,updated_by)
                                 SELECT ?,?,?,?,(SELECT COALESCE(MAX(position), -1) + 1 FROM training_items WHERE course_id=?),?,?,?,?,?,?,?,?,?
                                 WHERE EXISTS (SELECT 1 FROM training_courses WHERE id=?)""",
                              (s["course_id"], "video" if s["mime"].startswith("video/") else "file", title, note, s["course_id"], uid,
                               s["name"], s["mime"], size, now, me, user.get("display_name") or me, now, me, s["course_id"]))
            iid = cur.lastrowid if cur.rowcount else None
    except Exception:
        try:
            os.replace(dst, part)               # lỗi ghi DB: trả tệp về như cũ để bấm hoàn tất lại, không phải tải lại từ đầu
        except OSError:
            pass
        raise
    _drop(uid)
    if not iid:
        _rm(uid)
        raise HTTPException(400, "Khoá học đã bị xoá trong lúc tải lên — tệp không được lưu")
    return {"ok": True, "id": iid}


@router.delete("/upload/{uid}")
def upload_cancel(uid: str, user=Depends(current_user)):
    """Huỷ lượt tải: xoá phần đã nhận (lượt không còn / của người khác thì coi như đã huỷ)."""
    _need(user)
    try:
        _sess(uid, user)
    except HTTPException:
        return {"ok": True}
    _drop(uid)
    return {"ok": True}


class _Gone(Exception):
    pass


class _Media(FileResponse):
    """FileResponse của Starlette (Range 206 / 416, If-Range, HEAD; đọc từng khúc 64 KB, không nạp cả tệp) + ngừng đọc tệp ngay khi người
    xem ngắt kết nối. Tua / đóng video thì trình duyệt huỷ yêu cầu cũ, mà uvicorn sau khi mất kết nối vẫn nhận send() không báo lỗi:
    thiếu bước này máy chủ đọc nốt cả phần còn lại của đoạn (có thể cả GB) qua 3 lớp middleware. Chỉ chặn phần thân: header luôn đi qua
    (uvicorn tự bỏ khi đã ngắt) — người xem huỷ trước khi có header mà chặn cả header thì 3 lớp middleware báo "No response returned"."""

    async def __call__(self, scope, receive, send):
        gone, err = anyio.Event(), None

        async def watch():
            while (await receive())["type"] != "http.disconnect":
                pass
            gone.set()

        async def out(msg):
            if gone.is_set() and msg["type"] == "http.response.body":
                raise _Gone
            await send(msg)

        async with anyio.create_task_group() as tg:
            tg.start_soon(watch)
            try:
                await super().__call__(scope, receive, out)
            except _Gone:
                pass
            except Exception as e:             # đưa lỗi ra nguyên dạng, không bọc trong ExceptionGroup của task group
                err = e
            tg.cancel_scope.cancel()
        if err:
            raise err


@router.api_route("/file/{iid}", methods=["GET", "HEAD"])
def file_get(iid: int, dl: int = 0, user=Depends(current_user)):
    """Xem / tải một tài liệu (?dl=1 = tải về với tên gốc). Chỉ video, âm thanh, PDF, ảnh png / jpg / gif / webp mở xem ngay; loại khác luôn tải về."""
    it = db.one("SELECT file_id, name, mime FROM training_items WHERE id=?", (iid,))
    if not it or not _ID.fullmatch(it["file_id"] or ""):
        raise HTTPException(404, "Không tìm thấy tài liệu")
    p = _dir() / it["file_id"]
    if not p.is_file():
        raise HTTPException(404, "Tệp không còn trên máy chủ")
    mime = it["mime"] or "application/octet-stream"
    return _Media(p, media_type=mime, headers={"Content-Disposition": _disp("inline" if _inline(mime) and not dl else "attachment", it["name"]),
                                               "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})
