"""Giao diện một file: kiểm tra cú pháp JavaScript và tên hàm toàn cục bị khai báo trùng (từng lỗi "Identifier ... already declared")."""
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

HTML = Path(__file__).resolve().parent.parent / "app" / "static" / "index.html"


def _scripts():
    html = HTML.read_text(encoding="utf-8")
    return [m.group(1) for m in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)]


@pytest.mark.skipif(not shutil.which("node"), reason="Máy chưa cài Node.js")
def test_cu_phap_javascript(tmp_path):
    for i, js in enumerate(_scripts()):
        f = tmp_path / f"s{i}.js"
        f.write_text(js, encoding="utf-8")
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stderr


def test_khong_trung_ten_ham_toan_cuc():
    names = []
    for js in _scripts():
        names += re.findall(r"^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", js, re.M)
        names += re.findall(r"^(?:const|let|class)\s+([A-Za-z_$][\w$]*)", js, re.M)
    dup = sorted(n for n, k in Counter(names).items() if k > 1)
    assert not dup, f"Tên khai báo trùng: {dup}"
