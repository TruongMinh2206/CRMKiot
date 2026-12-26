"""Nội dung bài học theo ba nhóm ý (dùng trong app/lessons.py): kiểm dữ liệu gửi lên và ghép thành bài đọc được.

Bài gửi lưu hai dạng cùng lúc: `parts` (JSON, từng ý theo nhóm và thứ tự) để hiển thị đúng ô, và `body` (chữ thường, có tiêu đề nhóm và
số thứ tự) để LB AI, xét duyệt, báo cáo dùng y như bài cũ. Bài cũ không có `parts` thì hiển thị theo `body`.
"""
import json

from fastapi import HTTPException

GROUPS = (("good", "Điểm làm tốt cần duy trì"), ("bad", "Điểm chưa tốt"), ("fix", "Đề xuất giải pháp"))
MAX_IDEAS = 20           # mỗi nhóm


def ideas(v, limit):
    """{nhóm: [ý…]} đúng dạng, giữ nguyên chữ và thứ tự người viết; ô trống giữ lại (nháp mở lại thấy đúng số ô)."""
    if not isinstance(v, dict) or set(v) - {g for g, _ in GROUPS}:
        raise HTTPException(400, "Nội dung gửi lên không đúng dạng — tải lại trang rồi thử lại")
    out = {}
    for g, name in GROUPS:
        a = v.get(g) or []
        if not isinstance(a, list) or not all(isinstance(x, str) for x in a):
            raise HTTPException(400, "Nội dung gửi lên không đúng dạng — tải lại trang rồi thử lại")
        if len(a) > MAX_IDEAS:
            raise HTTPException(400, f"“{name}” tối đa {MAX_IDEAS} ý — gộp bớt hoặc chia thành nhiều bài")
        out[g] = a
    if sum(len(x) for a in out.values() for x in a) > limit:
        raise HTTPException(400, f"Nội dung dài quá {limit} ký tự — chia thành nhiều bài")
    return out


def filled(d):
    """Bỏ các ô trống; nhóm không có ý nào thì không còn trong kết quả."""
    return {g: a for g, _ in GROUPS if (a := [x.strip() for x in d.get(g) or [] if x.strip()])}


def compose(d):
    """Ghép các ý thành bài đọc được (đầu vào của LB AI, báo cáo)."""
    return "\n\n".join("\n".join([name, *(f"{i}. {x}" for i, x in enumerate(d[g], 1))]) for g, name in GROUPS if d.get(g))


# Ý chỉ để đọc, không phải xét: người gửi viết ở Làm tốt / Chưa tốt và chưa ai xử lý. i = ls_ideas
READ = """i.state='pending' AND i.src='form' AND i.grp IN ('good','bad')"""


def title(text):
    """Dòng tiêu đề của một ý do người gửi viết; chữ đầy đủ vẫn nằm ở trích dẫn."""
    t = " ".join(text.split())
    return t if len(t) <= 160 else t[:160].rsplit(" ", 1)[0] + "…"


def add_ideas(con, pid, parts):
    """Mỗi ý người gửi viết thành một dòng chờ xử lý (ls_ideas), theo đúng nhóm và thứ tự. Gọi một lần cho mỗi bài."""
    rows = [(g, x) for g, _ in GROUPS for x in parts.get(g) or []]
    con.executemany("""INSERT INTO ls_ideas(post_id,no,quote,issue,kind,new_name,reason,note,flags,state,src,grp)
                       VALUES(?,?,?,?,'own','','','','','pending','form',?)""", [(pid, i, x, title(x), g) for i, (g, x) in enumerate(rows, 1)])


def load(s):
    """Đọc JSON đã lưu; hỏng hoặc trống thì trả None để hiển thị theo chữ thường."""
    try:
        v = json.loads(s) if s else None
    except ValueError:
        return None
    return v if isinstance(v, dict) and v else None
