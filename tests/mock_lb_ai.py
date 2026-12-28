"""BỘ MÔ PHỎNG LB AI — KHÔNG PHẢI AI THẬT. Chỉ so chữ trùng giữa bài và tên / hướng dẫn bước để thử luồng và giao diện, không gọi mạng.
Kết quả của nó không nói lên chất lượng phân tích của Claude; giao diện luôn gắn nhãn "Kết quả mô phỏng".

Chạy CRM thử trên máy với bộ mô phỏng:  python tests/mock_lb_ai.py 8077
"""
import os
import re
import sys
import time
from pathlib import Path

_CUE = {"muộn", "thiếu", "chưa", "nên", "cần", "quên", "sai", "chậm", "trễ", "không", "hỏng", "nhầm"}
# Lời nhắc soạn sẵn: việc cần làm, không nhắc lại lỗi. Lấy dòng đầu tiên có đủ các chữ khoá; vẫn phải được người duyệt xem lại.
_NOTES = [({"mẫu", "hỏng"}, "Bọc chống sốc và xem lại vỏ hộp từng mã hàng mẫu trước khi đóng thùng"),
          ({"mẫu"}, "Đối chiếu số lượng từng mã hàng mẫu với danh sách trước khi đóng thùng"),
          ({"in"}, "Chốt file in và hẹn ngày nhận bản in với nhà in trước khi chốt lịch sự kiện"),
          ({"gọi", "khách"}, "Lập danh sách khách và phân công người gọi lại ngay khi sự kiện kết thúc")]
_NO_NOTE = "Chưa có lời nhắc mẫu cho ý này, người duyệt viết việc cần làm cụ thể"
_words = lambda s: re.findall(r"\w+", s.lower())  # noqa: E731


_SKIP = {"khách", "sự", "kiện", "không", "một", "các", "của", "cho", "và", "là", "có", "nên", "cần", "bị", "quá", "được", "thì", "lần", "sau", "ở", "từ", "trước", "lại", "hai", "phải", "ngày", "xong", "chờ"}


def _events(data):
    """Góp ý của Sự Kiện Lớn (app/event_ideas.py): gộp theo số chữ trùng, đặt vào việc hoặc bước có nhiều chữ trùng nhất."""
    key = lambda s: {w for w in _words(s) if len(w) > 1} - _SKIP  # noqa: E731
    spots = [(p["ma"], s["ma"], p["ten"], key(p["ten"])) for s in data["buoc"] for p in (*s["viec"], {"ma": s["ma"], "ten": s["ten"] + " " + s["mo_ta"]})]
    groups = []
    for g in data["gop_y"]:
        k = key(g["chu"])
        own = next((x for x in groups if len(x["k"] & k) >= 2), None)
        if own:
            own["g"].append(g)
        else:
            groups.append({"g": [g], "k": k})
    out = []
    for x in groups:
        g, k = x["g"], x["k"]
        rank = sorted(((len(k & w), p == g[0]["buoc"] or s == g[0]["buoc"], p, n) for p, s, n, w in spots), key=lambda r: r[:2], reverse=True)
        hit = rank[0][0] >= 2
        same = next((n["ma"] for n in data["luu_y"] if len(key(n["chu"]) & k) >= max(2, len(k) * .6)), "")
        out.append({"refs": [i["ma"] for i in g], "text": min((i["chu"] for i in g), key=len), "place": rank[0][2] if hit else g[0]["buoc"],
                    "alt": rank[1][2] if hit and rank[1][0] >= 2 else "", "same": same, "task": "", "dept": "", "level": "must" if len(g) > 1 or _CUE & set(_words(g[0]["chu"])) else "note",
                    "reason": f"Mô phỏng: có chữ trùng với “{rank[0][3][:60]}”" if hit else "Mô phỏng: để ở bước người góp ý đã chọn" if g[0]["buoc"] else "Mô phỏng: chưa thấy bước nào hợp"})
    return {"groups": out}


def simulate(system, data):
    if "gop_y" in data:
        return _events(data)
    steps = [(t, s, _words(s["ten"] + " " + s["huong_dan"])) for t in data["danh_muc"] for s in t["buoc"]]
    out = []
    for part in re.split(r"[,.;\n]+", data["bai"]):
        q, w = part.strip(), _words(part)
        if len(w) < 3 or not _CUE & set(w):
            continue
        x = {"quote": q, "issue": q[0].upper() + q[1:], "match": "new", "tpl": "", "ver": 0, "step_id": "", "new_process": "",
             "reason": "Mô phỏng: không bước nào trong danh mục có cụm từ trùng với ý này", "note": next((n for k, n in _NOTES if k <= set(w)), _NO_NOTE)}
        best, pairs = None, 0
        for t, s, sw in steps:
            n = len(set(zip(w, w[1:])) & set(zip(sw, sw[1:])))
            if n and len(set(w) & set(sw)) >= 3 and n > pairs:
                best, pairs = (t, s), n
        if best:
            x.update(match="step", tpl=best[0]["tpl"], ver=best[0]["ver"], step_id=best[1]["step_id"],
                     reason=f"Mô phỏng: có cụm từ trùng với bước “{best[1]['ten']}”")
        else:
            x["new_process"] = "Chăm sóc khách" if "khách" in w else "Quy trình mới"
        out.append(x)
    return {"ideas": out}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    if os.getenv("DATABASE_URL"):
        sys.exit("Có DATABASE_URL: bộ mô phỏng chỉ dùng trên máy chạy thử")
    import uvicorn
    from app import backup, lessons_ai
    from app.main import app
    if backup.DATABASE_URL:
        sys.exit("Có DATABASE_URL trong .env: bộ mô phỏng chỉ dùng trên máy chạy thử")

    def slow(system, data):
        time.sleep(2)                                # đủ lâu để thấy trạng thái đang chạy
        return simulate(system, data)
    lessons_ai.SIMULATOR = slow
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8077)
