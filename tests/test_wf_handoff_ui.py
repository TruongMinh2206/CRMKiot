"""Sprint 5.6: các chỗ chỉnh khi nghiệm thu Quy trình. Chạy đúng hàm lấy từ index.html bằng Node, dữ liệu giả, không gọi mạng."""
import re
import shutil

import pytest
from test_wf_kanban import LINES, SRC, khoi, node_chay

node = pytest.mark.skipif(not shutil.which("node"), reason="cần Node")


def chay(js, tmp_path):
    return node_chay(js, tmp_path)


@node
def test_thoi_gian_hoan_thanh_khong_trinh_bay_so_khong_chac(tmp_path):
    ham = khoi("const wfDxK=", "// Thanh so sánh") + "\n" + khoi("function wfDxAvg(", "const wfDxLg=")
    r = chay(ham + r"""
const bc=(done,avg,n,x)=>wfDxAvg({totals:{done,avg_done:avg,avg_done_n:n,avg_done_missing:x},steps:[{done_n:9},{done_n:0}]},v=>'~'+v+' phút').replace(/<[^>]*>/g,' ').replace(/\s+/g,' ').trim();
console.log(JSON.stringify([bc(3,600,2,1),bc(3,120,3,0),bc(1,0,1,0),bc(2,null,0,2),bc(0,null,0,0)]))""", tmp_path)
    thieu, du, khong, het, chua = r
    assert "~600 phút" in thieu and "tính trên 2/3 phiếu đã xong, bỏ 1 phiếu thiếu lịch sử" in thieu
    assert "~120 phút" in du and "tính trên 3/3 phiếu đã xong" in du and "bỏ" not in du      # không suy từ số phiếu qua bước cuối
    assert " 0 phút" in khong and "1/1" in khong                                              # 0 phút là số thật
    assert "Chưa đủ dữ liệu" in het and "2/2 phiếu đã xong đều thiếu lịch sử" in het and "0 phút" not in het
    assert chua.endswith("Chưa có")


@node
def test_menu_sang_bao_cao_khi_xem_bao_cao_mot_quy_trinh(tmp_path):
    dong = next(x for x in LINES if x.startswith("const wfSubAt="))
    r = chay("let state={};" + dong + r"""
const at=(view,mode,report,page='workflow')=>{state={page,wf:{view,mode,meta:{nav:{report}}}};return wfSubAt()};
console.log(JSON.stringify([at('board','report',true),at('board','report',false),at('board','board',true),at('list','report',true),at('todo','report',true),at('dash','board',true),at('board','report',true,'work')]))""", tmp_path)
    assert r == ["report", "list", "list", "list", "todo", "report", ""]


def test_toast_tranh_ngan_phieu_va_dau_cot_giu_du_thong_tin():
    rong = re.search(r"#wfT\{[^}]*width:(clamp\([^)]*\))", SRC).group(1)
    quy_tac = re.findall(r"([^\n{}]*\.toast)\{([^}]*)\}", SRC)
    rieng = [d for c, d in quy_tac if c.strip().startswith("body:has(#wfT)")]
    assert len(rieng) == 2 and rong in rieng[0]                                      # cùng bề rộng với ngăn; chỉ khi ngăn đang mở
    cot = khoi("function wfKBody(", "// Vẽ lại phần thẻ")
    for can in ("${esc(n)}</b>", "Hạn '+wfHours", "trễ</b>", "wfWho(s)", "esc(s.guide)", "Phê duyệt · "):
        assert can in cot, can
    assert "-webkit-line-clamp:none" in SRC                                          # tên bước không bị cắt
