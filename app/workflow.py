"""Quy trình (Workflow) — pipeline kéo thả cho các quy trình đang chạy trên Base Workflow, bắt đầu từ QT Xử lý đơn hàng.

Mỗi mẫu quy trình (wf_templates) là một chuỗi bước; mỗi bước có người xử lý, kiểu bước (thực hiện / phê duyệt) và số giờ
xử lý tính theo giờ làm việc. Sửa các bước thì mẫu lên phiên bản mới — phiếu đang chạy giữ phiên bản cũ (wf_templates.vers),
riêng cách làm từng bước (guide) thì phiếu cũ cũng hiện bản mới nhất (with_guide).
Mỗi phiếu (wf_tickets) đứng ở một bước; kéo thẻ sang cột kế tiếp = chuyển bước, kéo về cột trước = trả lại (bắt buộc lý do).
Mọi lần chuyển ghi vào wf_log. Máy chủ kiểm quyền và điều kiện từng bước; phiếu có số phiên bản (rev) để hai người
không ghi đè nhau.

Phiếu Xử lý đơn hàng tự tạo từ đơn đặt hàng / hoá đơn KiotViet đã đồng bộ về CRM (chỉ đọc KiotViet, không ghi ngược).
"""
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from . import config, db, files, work
from .wf_short import ROLE, TURN, short
from .main_auth import LEVEL_KEEP, LEVEL_PERMS, LEVELS, WF_ACCESS, can, current_user, is_admin as is_root, level_of, resolve, roles_list, set_levels

router = APIRouter(prefix="/api/wf")

MODES = {"do": "Làm xong chuyển luôn", "review": "Làm xong gửi người duyệt", "approve": "Duyệt"}
WHO = {"people": "Chỉ định người cụ thể", "sale": "Sale của đơn", "pick": "Người được chọn ở bước trước",
       "creator": "Người tạo phiếu", "dept": "Cả phòng ban", "lead": "Trưởng phòng", "mgr": "BGĐ / quản lý quy trình"}
# "people" / "pick" giữ danh sách {depts, users} trong who (như "Người thực thi giai đoạn" của Base);
# "user" (một tài khoản) là kiểu cũ: vẫn đọc được, lưu lại thành "people"
APPROVERS = {"mgr": "BGĐ / quản lý quy trình", "lead": "Trưởng phòng", "user": "Một tài khoản cụ thể"}   # người duyệt bước "gửi duyệt"
BOSS = "BGD"            # Ban giám đốc: người duyệt của bước "BGĐ / quản lý quy trình". Cách cũ: tự xem mọi phiếu; đã bật phân quyền thì cần quyền wf_view_all
SOURCES = {"all": "Mọi hoá đơn (như Base)", "order": "Đơn đặt hàng", "invoice": "Hoá đơn bán trực tiếp (không qua đơn đặt)",
           "both": "Đơn đặt hàng + hoá đơn bán trực tiếp"}
DEFAULT_CFG = {"auto": False, "source": "all", "from": "", "auto_step1": True,
               "sale_view": True}     # sale_view: Sale của đơn xem được (không thao tác) phiếu đơn mình bán
FIELD_TYPES = {"text": "Một dòng", "textarea": "Nhiều dòng", "choice": "Chọn từ danh sách", "money": "Số tiền", "date": "Ngày"}
# Ô "choice" có opts [{id, name}]; một ô được đánh dấu split thì chia bước: bước có only = [id lựa chọn] chỉ chạy cho loại phiếu đó.

# QT Xử lý đơn hàng (Base workflow 14143, đối chiếu cài đặt trên Base 28/12/2026): tên bước, hạn, hướng dẫn như Base.
# files: nhóm ảnh / chứng từ của bước (min > 0 = bắt buộc có đủ số file trước khi chuyển bước, tính riêng từng bước).
# alt: nút kết quả khác của bước (VD "Giao chưa thành công") — bắt buộc lý do, trả phiếu về bước `to`.
# guide: hướng dẫn người làm bước (mục "Hướng dẫn" của giai đoạn trên Base; tên người đổi thành vai trò). Trên Base chưa viết hoặc chỉ
# lặp lại tên bước thì để trống, quản trị tự viết trong tab Hướng dẫn.
XLD_STEPS = [
    {"name": "Sale nhập thông tin và xuất hoá đơn", "base": "Bước 1", "mode": "do", "who": {"type": "sale"}, "hours": 4,
     "need_invoice": True, "check": "Đã xuất hoá đơn bán hàng và VAT",
     "files": {"label": "Hoá đơn VAT", "min": 0},
     "guide": "Sale nhập thông tin đơn hàng và xuất hoá đơn bán hàng và hoá đơn VAT.\nYêu cầu: đính kèm hoá đơn VAT vào đây."},
    {"name": "Quản lý kho tiếp nhận, in đơn, phân công đóng gói", "base": "Bước 2", "mode": "do", "who": {"type": "lead", "value": "KHO"},
     "hours": 4, "pick": True,
     "guide": "Quản lý kho tiếp nhận đơn hàng, in đơn.\nSau đó phân công cho nhân viên kho chịu trách nhiệm đóng gói đơn hàng."},
    {"name": "Nhân viên kho đóng hàng, up ảnh đóng hàng", "base": "Bước 3", "mode": "do", "who": {"type": "pick", "depts": ["KHO"]},
     "hours": 4, "check": "Đã đóng gói đủ hàng, đúng mã", "files": {"label": "Ảnh đóng gói", "min": 1},
     "guide": "Nhân viên kho đóng đơn hàng, PHẢI up ảnh đóng hàng."},
    {"name": "Quản lý kho tiếp nhận và điều phối đơn hàng", "base": "Bước 4", "mode": "do", "who": {"type": "lead", "value": "KHO"},
     "hours": 4, "pick": True, "guide": "Quản lý kho kiểm tra đơn hàng và điều phối vận chuyển."},
    {"name": "Ship up ảnh thùng hàng, đẩy qua Sale", "base": "Bước 5", "mode": "do", "who": {"type": "pick", "depts": ["KHO"]}, "hours": 4,
     "files": {"label": "Ảnh thùng hàng / gửi hàng", "min": 1}},
    {"name": "Sale xác nhận khách đã nhận hàng", "base": "Bước 6", "mode": "do", "who": {"type": "sale"}, "hours": 8,
     "check": "Khách đã nhận đủ hàng", "alt": {"label": "Giao chưa thành công", "to": 3}},
    {"name": "Kế toán kiểm tra hoá đơn", "base": "Bước 7", "mode": "do", "who": {"type": "dept", "value": "KT"}, "hours": 1},
]

# Ô nhập khi tạo phiếu (mục "Trường dữ liệu khi nhập mới" trên Base). key "items": bỏ trống thì CRM tự điền
# danh sách hàng theo hoá đơn KiotViet của phiếu.
_F = lambda key, label, typ="textarea", req=True: {"key": key, "label": label, "type": typ, "req": req}  # noqa: E731
_HOAN_FIELDS = [_F("items", "Tên sản phẩm + số lượng"), _F("reason", "Lý do hoàn hàng")]
_opts = lambda **o: [{"id": k, "name": v} for k, v in o.items()]  # noqa: E731
HOAN_KIND = {**_F("goods", "Loại hàng hoàn", "choice", False), "opts": _opts(hang="Hàng bán", vp="Vật phẩm tặng thưởng")}
# Cấu hình mặc định riêng từng quy trình (gộp dưới cấu hình quản lý đã lưu). public: mọi người xem được mọi phiếu.
_SALE_KT = {"depts": ["SALE", "KT"], "users": []}       # Sale + Kế toán (bán hàng) tạo phiếu Huỷ đơn / Hoàn hàng
_DOITRU_FIELDS = [_F("content", "Nội dung"), _F("debt_ncc", "Tổng công nợ NCC", "money"),
                  _F("debt_kh", "Tổng công nợ khách hàng", "money"), _F("amount", "Tổng số tiền đối trừ", "money")]
_DOITRU_CREATORS = {"depts": ["KT", "SALE", "TM"], "users": []}   # thu mua, kế toán, sale (như Base)
TPL_CFG = {
    "xld": {"creators": {"depts": [BOSS], "users": []}},  # phiếu tự tạo từ KiotViet; tạo tay chỉ BGĐ / quản trị
    "huydon": {"fields": [_F("items", "Số lượng + tên sản phẩm"), _F("reason", "Lý do huỷ đơn"),
                          _F("new_code", "Mã đơn làm lại (.01 / .02)", "text", False)], "creators": _SALE_KT},
    "hoankho": {"fields": [*_HOAN_FIELDS, HOAN_KIND], "creators": _SALE_KT},
    "hoanncc": {"fields": _HOAN_FIELDS},
    "xoasuakt": {"fields": [_F("content", "Nội dung (mã phiếu, lý do xoá / sửa)"), _F("code", "Mã khách hàng", "text")]},
    "muontra": {"fields": [_F("items", "Đồ dùng mượn"), _F("content", "Nội dung / mục đích", req=False),
                           _F("from", "Thời gian mượn", "text"), _F("to", "Thời gian trả", "text")]},
    # Ô nhập và nhóm được tạo phiếu như Base (đối chiếu 21/12, 28/12/2026)
    # Hình thức trả trên Base chọn được nhiều (VD vừa đối trừ vừa bank) nên để ô chữ
    "tt_tien": {"fields": [_F("customer", "Tên khách", "text"), _F("form", "Hình thức trả thưởng", "text"), _F("amount", "Giá trị thưởng", "money"),
                           _F("debt", "Công nợ thực tế của khách để đối trừ", "money"), _F("net", "Số tiền phải trả sau khi đối trừ công nợ", "money")]},
    "tt_congno": {"fields": [_F("customer", "Tên khách", "text"), _F("form", "Hình thức trả thưởng", "text"), _F("amount", "Giá trị thưởng", "money"),
                             _F("debt", "Tổng công nợ thực tại của khách", "money"), _F("cut", "Số tiền cần đối trừ vào công nợ", "money"),
                             _F("left", "Công nợ còn lại sau khi đã đối trừ thưởng", "money")]},
    "tt_chiendich": {"fields": [_F("content", "Nội dung"), _F("pay", "Số tiền thanh toán", "money")]},
    "doitru_kh": {"fields": _DOITRU_FIELDS, "creators": _DOITRU_CREATORS},
    "doitru": {"fields": _DOITRU_FIELDS, "creators": _DOITRU_CREATORS},          # đối trừ nhà cung cấp, đã ngừng dùng (app/wf_merge.py): phiếu cũ còn dùng ô nhập
    "giavon": {"fields": [_F("content", "Nội dung (giá trước – giá cần sửa, lý do)", req=False),
                          _F("price", "Giá điều chỉnh", "text", False), _F("code", "Mã phiếu sửa", "text", False)],
               "creators": {"depts": ["KT", "TM"], "users": []}},
    "gianhap": {"fields": [_F("content", "Nội dung", "text"), _F("price", "Giá điều chỉnh"), _F("code", "Mã phiếu nhập điều chỉnh")],
                "creators": {"depts": ["TM"], "users": []}},
    "chuyenkho": {"fields": [_F("content", "Nội dung (kho xuất, kho nhận, hàng hoá, số lượng, lý do)")],
                  "creators": {"depts": ["KHO"], "users": []}},
    "noprut": {"fields": [_F("content", "Nội dung (nộp hay rút, tài khoản, người nộp / rút)"), _F("amount", "Tổng số tiền", "text")],
               "creators": {"depts": ["KHO", "KT", "TM"], "users": []}},
    "minigame": {"creators": {"depts": ["KT"], "users": []}},
}
# Không còn dùng trên Base: tạo sẵn ở trạng thái ẩn, quản lý quy trình hiện lại được. Bản đang chạy thì wf_merge đánh dấu cfg.off
OFF_BY_DEFAULT = {"xuatncc", "minigame", "chuyenkho", "giavon", "gianhap", "noprut", "muontra"}

def _s(name, base, who, hours, mode="do", **extra):
    """Bước mẫu. who: 'creator' | 'sale' | mã phòng (BGD, KT, KHO, TM, HCNS, MKT) | 'pick:<phòng>' | 'lead:<phòng>' (trưởng phòng).
    hours = 0: không đặt hạn."""
    if who in ("creator", "sale"):
        w = {"type": who}
    elif who.startswith("pick:"):
        w = {"type": "pick", "depts": [who[5:]]}
    elif who.startswith("lead:"):
        w = {"type": "lead", "value": who[5:]}
    else:
        w = {"type": "dept", "value": who}
    return {"name": name, **({"base": base} if base else {}), "mode": mode, "who": w, "hours": hours, **extra}


def _thuong(form):
    """Hướng dẫn bước 1 của các quy trình trả thưởng: giống nhau, chỉ khác các hình thức thưởng."""
    return ("Sale đẩy thông tin lên, bao gồm tên khách và giá trị trả thưởng.\n"
            "Phần mô tả nhập: tên sản phẩm, số lượng, giá tiền, doanh số, thời gian tính thưởng.\n"
            f"Loại trả thưởng: thưởng năm / chiến dịch.\nHình thức thưởng: {form}.")


# Các quy trình còn lại trên Base (rà soát 14/12, 21/12; đối chiếu lại từng bước 28/12/2026). Tên người trên Base đổi thành vai trò; người cụ thể do quản lý
# quy trình chọn lại trong Cài đặt ("Một tài khoản cụ thể"). Tên bước gốc ("Bước n") giữ ở trường base để đối chiếu.
# Trả thưởng: công ty cần từng quy trình riêng nên giữ đúng 4 quy trình như Base, không gộp.
DEFAULT_TEMPLATES = [   # (mã, tên, nhóm, tiền tố mã phiếu, các bước)
    ("xld", "Xử lý đơn hàng", "Đơn hàng", "XLD", XLD_STEPS),
    ("huydon", "Huỷ đơn", "Đơn hàng", "HUY", [   # Base: QT Hủy đơn (đối chiếu 15/12/2026)
        _s("Sale nhập thông tin đơn huỷ", "Bước 1", "creator", 0,
           guide="Sale tạo yêu cầu huỷ đơn, gửi cả lên phiếu và nhóm huỷ đơn trên Zalo.\n"
                 "Nhập đầy đủ thông tin đơn hàng huỷ, số lượng và lý do huỷ đơn.\n"
                 "Huỷ đơn cũ của tháng trước: note rõ ngày, giờ để sếp sửa ngày.\n"
                 "Mã đơn huỷ – Mã đơn làm lại (.01 hoặc .02).\n"
                 "Lý do huỷ đơn: nêu cụ thể (sai thông tin, cập nhật giá, khách đổi sản phẩm, lỗi hệ thống…).\n"
                 "Sau đó chuyển sang BGĐ xét duyệt và xử lý đơn huỷ."),
        _s("BGĐ xét duyệt và xử lý huỷ đơn", "Bước 2", "BGD", 5, "approve",
           guide="BGĐ tiếp nhận yêu cầu huỷ đơn, xét duyệt và xử lý các đơn hàng huỷ.\n"
                 "Sau đó chuyển tiếp sang bước 3 để sale xác nhận và làm lại đơn hàng."),
        _s("Sale xác nhận và làm lại đơn", "Bước 3", "creator", 5, check="Đã kiểm tra đơn đã huỷ và làm lại đơn", hold_end=True,
           guide="Xác nhận sếp đã huỷ đơn và tiến hành sửa lại đơn.\n"
                 "Sau đó hoàn thành đơn huỷ.\n"
                 "Ghi chú vào phiếu mã đơn hoàn thành: mã đơn mới được tạo để đối chiếu.\n"
                 "Ghi chú ngày, giờ hoàn thành: ngày đơn mới được xác nhận / hoàn tất."),
        _s("Kế toán kiểm tra", "Bước 4", "KT", 5,
           guide="Kế toán kiểm tra đối chiếu việc đã hoàn thành huỷ đơn và đã lập đơn thay thế chính xác."),
        _s("BGĐ xét duyệt", "Bước 5", "BGD", 8, "approve",
           guide="BGĐ xét duyệt và kiểm tra lại toàn bộ quy trình huỷ đơn rồi hoàn thành.")]),
    ("hoankho", "Hoàn hàng, vật phẩm về kho", "Đơn hàng", "HHK", [   # Base: QT Hoàn hàng về KHO
        _s("Người đề xuất nhập thông tin hàng hoàn", "Bước 1", "creator", 0, files={"label": "Ảnh hàng hoàn", "min": 0},
           guide="Người đề xuất cập nhật thông tin đơn hàng khách hoàn trả lại.\nGhi rõ tên sản phẩm, số lượng và lý do hoàn hàng.\n"
                 "Sau đó chuyển sang BGĐ xét duyệt lý do hoàn hàng."),
        _s("BGĐ xét duyệt hàng hoàn", "Bước 2", "BGD", 12, "approve",
           guide="BGĐ xem xét lý do và xét duyệt hoàn hàng.\n"
                 "Sau đó chuyển cho bộ phận quản lý kho tiếp nhận và xử lý đơn hàng hoàn của khách hàng."),
        _s("Quản lý kho tiếp nhận hàng hoàn", "Bước 3", "lead:KHO", 12, check="Đã nhận đủ hàng hoàn",
           files={"label": "Ảnh hàng hoàn về kho", "min": 1},
           guide="Quản lý kho tiếp nhận thông tin xét duyệt từ sếp, sau đó tiếp nhận hàng hoàn của khách.\n"
                 "Kiểm đếm số lượng hàng về kho, tình hình bị lỗi và chụp ảnh gửi check lại với sale.\n"
                 "Sau đó chuyển cho kế toán xác nhận và nhập hàng trên KiotViet."),
        _s("Người đề xuất xác nhận và kiểm tra lại trên KiotViet", "Bước 4", "creator", 12, check="Đã kiểm tra trên KiotViet",
           files={"label": "Ảnh chụp KiotViet", "min": 0}, auto_kv="returns",
           guide="Người đề xuất xác nhận hàng hoàn, kiểm tra lại trên KiotViet và check khớp đối chiếu lại với khách hàng.\n"
                 "Không có tài khoản KiotViet: liên hệ kế toán bán hàng để xác nhận trên KiotViet, up ảnh chụp.\n"
                 "Sau đó chuyển sang hoàn thành."),
        _s("BGĐ xác nhận kiểm tra thông tin", "Bước 5", "BGD", 0, "approve",
           guide="BGĐ kiểm tra và kéo hoàn thành / thất bại.")]),
    ("hoanncc", "Hoàn hàng về nhà cung cấp", "Đơn hàng", "HNCC", [   # Base: QT Hoàn hàng về NCC
        _s("Sale nhập thông tin hàng hoàn", "Bước 1", "creator", 8, files={"label": "Ảnh hàng hoàn kèm mã vận đơn", "min": 0},
           guide="Sale cập nhật thông tin đơn hàng khách hoàn trả lại.\nGhi rõ tên sản phẩm, số lượng và lý do hoàn hàng.\n"
                 "Sau đó chuyển sang BGĐ xét duyệt lý do hoàn hàng."),
        _s("Phòng thu mua tiếp nhận", "Bước 2", "TM", 8),
        _s("NCC xác nhận đã nhận hàng, trừ khớp công nợ", "Bước 3", "BGD", 8, check="NCC đã xác nhận và trừ công nợ",
           guide="NCC nhận hàng, kế toán bán hàng trả hàng trên phần mềm KiotViet cho khách."),
        _s("Thu mua nhập phiếu trả hàng NCC", "Bước 4", "TM", 8,
           guide="Kế toán tiếp nhận thông tin đơn hàng hoàn từ quản lý kho.\n"
                 "Nhập lại hàng về kho trên KiotViet theo giá trị hàng hoá khi bán cho khách.\nKế toán nhập hàng trả hàng NCC, chốt công nợ."),
        _s("BGĐ kiểm tra, xác nhận thông tin", "Bước 6", "BGD", 8, "approve",
           guide="BGĐ kiểm tra và xác nhận hoàn thành / thất bại.")]),
    ("tt_quatang", "Trả thưởng bằng quà tặng, vật phẩm", "Khách hàng và thưởng", "TTQT", [   # gồm cả điện thoại, vàng
        _s("Sale đẩy thông tin", "Bước 1", "creator", 8, guide=_thuong("bank tiền sau khi đã đối trừ công nợ / vàng")),
        _s("Kế toán chi duyệt", "Bước 2", "KT", 8, "approve"),
        _s("BGĐ duyệt", "Bước 3", "BGD", 8, "approve"),
        _s("Trợ lý BGĐ chi tiền (chụp ảnh bill)", "Bước 4", "BGD", 8, files={"label": "Ảnh bill", "min": 1}),
        _s("Kế toán quỹ vào sổ quỹ", "Bước 5", "KT", 0),
        _s("Nghiệm thu trả thưởng bằng quà tặng", "Bước 6", "creator", 0, check="Khách đã nhận quà",
           guide="Gửi hình ảnh đã trả thưởng cho khách xong, khách báo đã nhận được quà tặng."),
        _s("Kế toán chi kiểm tra lần 2", "Bước 6 (lần 2)", "KT", 8),
        _s("BGĐ chốt kiểm tra quy trình", "Bước 7", "BGD", 8, "approve")]),
    ("tt_tien", "Trả thưởng Bank STK / Tiền mặt", "Khách hàng và thưởng", "TTTM", [
        _s("Sale đẩy thông tin", "Bước 1", "creator", 8, guide=_thuong("đối trừ công nợ / bank tiền / vàng")),
        _s("Kế toán chi duyệt", "Bước 2", "KT", 8, "approve"),
        _s("BGĐ duyệt", "Bước 3", "BGD", 8, "approve"),
        _s("Trợ lý BGĐ chuyển khoản / trao tiền mặt", "Bước 4", "BGD", 8, files={"label": "Bill chuyển khoản / ảnh trao tiền mặt", "min": 1}),
        _s("Kế toán quỹ vào tiền", "Bước 5", "KT", 8),
        _s("Kế toán chi kiểm tra lần 2", "Bước 6", "KT", 8),
        _s("BGĐ chốt kiểm tra quy trình", "Bước 7", "BGD", 8, "approve")]),
    ("tt_congno", "Trả thưởng đối trừ vào công nợ", "Khách hàng và thưởng", "TTCN", [
        _s("Sale đẩy thông tin", "Bước 1", "creator", 8, guide=_thuong("đối trừ công nợ / vàng")),
        _s("Kế toán chi duyệt", "Bước 2", "KT", 24, "approve"),
        _s("BGĐ duyệt", "Bước 3", "BGD", 8, "approve"),
        _s("Kế toán quỹ thực hiện đối trừ (gửi kèm ảnh)", "Bước 4", "KT", 8, check="Đã đối trừ công nợ trên KiotViet",
           files={"label": "Ảnh đối trừ công nợ", "min": 1}, guide="Sale thao tác lên đơn (kèm ảnh lên đơn cho vàng)."),
        _s("Kế toán chi kiểm tra lần 2", "Bước 5", "KT", 8),
        _s("BGĐ chốt kiểm tra quy trình", "Bước 6", "BGD", 8, "approve")]),
    ("tt_chiendich", "Trả thưởng theo chiến dịch đặc thù", "Khách hàng và thưởng", "TTCD", [
        _s("Sale nhập thông tin khách trả thưởng", "Bước 1", "creator", 0, guide="Sale nhập thông tin của khách hàng được trả thưởng theo chiến dịch."),
        _s("Kế toán bán hàng kiểm tra lại thông tin", "Bước 2", "KT", 0, short="Kiểm tra lần 1",
           guide="Kế toán bán hàng kiểm tra lại thông tin rồi chuyển sang bước tiếp theo để duyệt."),
        _s("BGĐ nhận thông tin và duyệt", "Bước 3", "BGD", 0, "approve", guide="BGĐ nhận thông tin từ kế toán bán hàng và duyệt."),
        _s("Kế toán quỹ kiểm tra và đối trừ công nợ", "Bước 4", "KT", 0, guide="Kế toán quỹ nhận thông tin từ BGĐ và tiến hành đối trừ công nợ."),
        _s("Kế toán bán hàng kiểm tra lại thông tin", "Bước 5", "KT", 0, short="Kiểm tra lần 2",
           guide="Nhận thông tin từ kế toán quỹ, kế toán bán hàng kiểm tra lại thông tin.")]),
    ("quatang", "Quà tặng khách hàng", "Khách hàng và thưởng", "QTKH", [
        _s("Sale nhập thông tin khách (tên phiếu: GỬI TẶNG + tên khách)", "Bước 1", "creator", 4),
        _s("BGĐ duyệt", "Bước 2", "BGD", 4, "approve"),
        _s("BGĐ duyệt hoàn thành", "Bước 3", "BGD", 4, "approve")]),
    ("chiendich", "Chiến dịch bán hàng", "Khách hàng và thưởng", "CDBH", [
        _s("Thu mua nhập thông tin chương trình khuyến mãi", "Bước 1", "creator", 4),
        _s("HCNS ra văn bản thông báo nội bộ", "Bước 2", "HCNS", 4, guide="HCNS ra văn bản thông báo nội bộ, sau đó đẩy qua cho kế toán."),
        _s("Media tiếp nhận thông báo, làm banner chương trình", "Giai đoạn 3", "MKT", 0),
        _s("Kế toán bán hàng lập link theo dõi", "Bước 3", "KT", 4),
        _s("Trợ lý BGĐ lập link theo dõi, chuyển về người tạo", "Bước 4", "BGD", 4),
        _s("BGĐ phê duyệt", "Bước 6", "BGD", 4, "approve")]),
    ("minigame", "Minigame", "Khách hàng và thưởng", "MG", [   # Base: QT MINIGAME - ON (không đặt hạn như Base)
        _s("Kế toán lên ý tưởng minigame", "Bước 1", "creator", 0),
        _s("BGĐ duyệt minigame", "Bước 2", "BGD", 0, "approve"),
        _s("Kế toán tiếp nhận, gửi HCNS", "Bước 3", "creator", 0),
        _s("HCNS ra văn bản thông báo", "Bước 4", "HCNS", 0),
        _s("Trưởng nhóm Sale phổ biến cho Sale", "Bước 5", "lead:SALE", 0),
        _s("Kế toán theo dõi, thống kê kết quả", "Bước 6", "KT", 0),
        _s("HCNS thông báo và trao thưởng", "Bước 7", "HCNS", 0)]),
    ("kiemkho", "Kiểm kho", "Kho và mua hàng", "KK", [
        _s("Quản lý kho xuất file, phân chia người kiểm kho", "Bước 1", "lead:KHO", 30, pick=True),
        _s("Người phụ trách kiểm kho", "Bước 2", "pick:KHO", 8,
           guide="Người phụ trách kho hàng tiếp nhận và thực hiện kiểm kê, sau đó báo lại số liệu với quản lý kho."),
        _s("Quản lý kho kiểm tra lại, tìm hàng mất, báo số liệu cho kế toán", "Bước 3", "lead:KHO", 8,
           guide="Quản lý kho check kho, đối chiếu số lượng thực tế và KiotViet, sau đó tìm hàng thất thoát, hàng hoá chênh lệch, nguyên nhân lệch.\n"
                 "Sau đó báo cáo lại số liệu cho kế toán."),
        _s("BGĐ duyệt phương án xử lý của kế toán", "Bước 4", "BGD", 8, "approve",
           guide="Sếp tiếp nhận báo cáo và xét duyệt phương án xử lý của kế toán.\nSau đó giao nhiệm vụ cho kế toán thực hiện."),
        _s("Kế toán xuất huỷ, HCNS trừ lương", "Bước 5", "KT", 8,
           guide="Kế toán thực hiện xuất huỷ hàng lệch, HCNS thông báo và trừ tiền bộ phận chịu trách nhiệm.")]),
    ("chuyenkho", "Chuyển hàng hoá giữa các kho", "Kho và mua hàng", "CHK", [   # Base: QT Chuyển Hàng Hoá Giữa Các Kho - ON
        _s("Kho tạo phiếu chuyển kho", "Bước 1", "creator", 8, files={"label": "Ảnh chứng từ", "min": 0},
           guide="Ghi kho xuất, kho nhận, hàng hoá, số lượng, lý do chuyển."),
        _s("Thu mua kiểm tra lần 1", "Bước 2", "TM", 8, guide="Kiểm tra mã hàng, số lượng, lý do; so với tồn kho nếu cần."),
        _s("Thu mua kiểm tra lần 2", "Bước 3", "TM", 8, guide="Kiểm tra lại số lượng, tồn kho, đơn hàng liên quan."),
        _s("Trưởng kho nhận phiếu và xác nhận", "Bước 4", "lead:KHO", 8, check="Đã giao – nhận hàng thực tế",
           guide="Sắp xếp kho, giao – nhận hàng rồi xác nhận.")]),
    ("giavon", "Điều chỉnh giá vốn trên KiotViet", "Kho và mua hàng", "DCGV", [   # Base: Quy Trình Điều Chỉnh Giá Vốn Trên Kiot- ON
        _s("Thu mua tạo yêu cầu điều chỉnh", "Bước 1", "creator", 8, files={"label": "Bảng tính giá vốn / chứng từ", "min": 0},
           guide="Đính kèm bảng tính giá vốn; ghi giá trước và giá cần sửa, lý do (NCC đổi giá, nhập sai giá, phân bổ "
                 "chi phí vận chuyển…); kèm báo giá, hoá đơn, tin nhắn nếu có."),
        _s("Kế toán công nợ NCC kiểm tra, sửa trên KiotViet", "Bước 2", "KT", 8, files={"label": "Ảnh thay đổi trên KiotViet", "min": 0},
           guide="Kiểm tra bảng tính và chứng từ; tạo phiếu nhập (nếu có), sửa giá vốn trên KiotViet, chụp ảnh tải lên."),
        _s("Kế toán quỹ kiểm tra lại", "Bước 3", "KT", 8,
           guide="Đối chiếu giá vốn đã sửa (chú ý dấu chấm, phẩy) và chi phí với đề xuất thanh toán.")]),
    ("gianhap", "Điều chỉnh giá nhập hàng", "Kho và mua hàng", "DCGN", [   # Base: Quy Trình Điều Chỉnh Giá Nhập Hàng - ON
        _s("Thu mua nhập thông tin cần sửa", "Bước 1", "creator", 8, files={"label": "Hoá đơn / báo giá / tin nhắn NCC", "min": 0},
           guide="Ghi giá nhập cần sửa (đơn giá mới theo NCC), lý do; đính kèm chứng từ."),
        _s("BGĐ sửa phiếu / duyệt phiếu", "Bước 2", "BGD", 8, "approve",
           guide="Kiểm tra chứng từ, sửa giá nhập trên phiếu, xem ảnh hưởng tồn kho – công nợ."),
        _s("Thu mua xác nhận lại", "Bước 3", "creator", 8,
           guide="Kiểm tra giá, tỷ giá đã đúng và khớp hoá đơn, báo giá rồi hoàn thành.")]),
    ("xuatncc", "Xuất hàng đi từ nhà cung cấp", "Kho và mua hàng", "XNCC", [
        _s("Yêu cầu đặt hàng", "Bước 1", "creator", 0),
        _s("Kế toán / thu mua đặt hàng", "Bước 2", "TM", 24),
        _s("Kế toán nhập hàng vào kho công ty", "Bước 3", "KT", 24),
        _s("Sale kiểm khớp với khách và lên đơn", "Bước 4", "creator", 24)]),
    ("doitru_kh", "Đối trừ công nợ khách hàng", "Kế toán và nội bộ", "DTKH", [   # Base: QT Đối trừ công nợ khách hàng
        _s("Sale nhập thông tin đối trừ", "Bước 1", "creator", 4, guide="Nhập đầy đủ thông tin nhà cung cấp cần đối trừ lên phiếu."),
        _s("BGĐ duyệt", "Bước 2", "BGD", 4, "approve", guide="Kiểm tra thông tin và duyệt."),
        _s("Kế toán đối trừ công nợ", "Bước 3", "KT", 4, check="Đã tạo / đối trừ công nợ trên KiotViet",
           guide="Tạo công nợ tương ứng.\nThực hiện đối trừ nếu phát sinh."),
        _s("Sale kiểm tra lại", "Bước 4", "creator", 0, guide="Kiểm tra lại thông tin sau khi kế toán đã đối trừ.")]),
    ("xoasuakt", "Xoá / sửa phiếu thanh toán", "Kế toán và nội bộ", "XSKT", [   # Base: Xoá/Sửa Phiếu Thanh Toán - ON
        _s("Kế toán nhập thông tin cần sửa", "Bước 1", "creator", 2),
        _s("BGĐ duyệt sửa / xoá phiếu", "Bước 2", "BGD", 2, "approve")]),
    ("noprut", "Nộp tiền và rút tiền từ các tài khoản", "Kế toán và nội bộ", "NRT", [   # Base: QT Nộp Tiền và Rút Tiền Từ Các Tài Khoản
        _s("Nhập thông tin nộp / rút tiền", "Bước 1", "creator", 8),
        _s("BGĐ duyệt lần 1", "Bước 2", "BGD", 8, "approve"),
        _s("BGĐ duyệt lần 2", "Bước 3", "BGD", 8, "approve"),
        _s("Người tạo nộp / rút tiền, gửi biên lai", "Bước 4", "creator", 8, files={"label": "Biên lai / hoá đơn nộp tiền", "min": 1}),
        _s("BGĐ xác nhận hoàn thành", "Bước 5", "BGD", 8, "approve")]),
    ("muontra", "Mượn trả đồ công ty", "Kế toán và nội bộ", "MTD", [   # Base: Mượn Trả Đồ Công Ty (thứ tự bước giữ như Base)
        _s("Nhân sự mượn đồ", "Bước 1", "creator", 0,
           guide="Ghi đồ dùng cần mượn, thời gian mượn và ngày trả dự kiến."),
        _s("Sếp duyệt", "Bước 2", "BGD", 0, "approve"),
        _s("Bộ phận Hành chính nhân sự bàn giao đồ mượn", "Bước 3", "HCNS", 0, check="Đã bàn giao đồ cho người mượn"),
        _s("Nhân viên Hành chính nhân sự nhận lại đồ trả", "Bước 4", "HCNS", 0, check="Đã nhận lại đủ đồ, đúng tình trạng"),
        _s("Nhân sự trả lại đồ mượn", "Bước 5", "creator", 0, guide="Người mượn xác nhận đã trả đồ.")]),]
# ID bước của mẫu dựng sẵn: s1, s2… theo thứ tự ban đầu. Sau này đổi thứ tự / chèn bước trong code thì ghi rõ "id" cho từng bước
# để góp ý đã gửi vẫn gắn đúng bước.
for _t in DEFAULT_TEMPLATES:
    for _i, _st in enumerate(_t[4]):
        _st.setdefault("id", f"s{_i + 1}")


def _now():
    return work.now()          # giờ Việt Nam; bộ kiểm tra cố định được qua work.now


_iso, _dt = work._iso, work._dt


# ---------------------------------------------------------------------------
# Giờ làm việc: T2–T6 8:00–12:00, 13:30–17:30; T7 8:00–12:00; CN và ngày lễ (bảng ts_holidays) nghỉ
# ---------------------------------------------------------------------------
def _holidays():
    return {r["d"] for r in db.rows("SELECT d FROM ts_holidays")}


def _segs(d, hol):
    if d.isoformat() in hol or d.weekday() == 6:
        return []
    at = lambda h, m: datetime(d.year, d.month, d.day, h, m)  # noqa: E731
    if d.weekday() == 5:
        return [(at(8, 0), at(12, 0))]
    return [(at(8, 0), at(12, 0)), (at(13, 30), at(17, 30))]


def add_work(start, hours, hol=None):
    """Thời điểm sau `hours` giờ làm việc kể từ start."""
    hol = _holidays() if hol is None else hol
    left = max(0.0, float(hours or 0)) * 60
    cur = start
    for _ in range(400):
        for s, e in _segs(cur.date(), hol):
            if cur >= e:
                continue
            st = max(cur, s)
            avail = (e - st).total_seconds() / 60
            if left <= avail:
                return st + timedelta(minutes=left)
            left -= avail
        cur = datetime(cur.year, cur.month, cur.day) + timedelta(days=1)
    return cur


def work_minutes(a, b, hol=None):
    """Số phút làm việc từ a đến b (b <= a thì 0)."""
    if not a or not b or b <= a:
        return 0
    hol = _holidays() if hol is None else hol
    total, cur = 0.0, a
    while cur.date() <= b.date():
        for s, e in _segs(cur.date(), hol):
            lo, hi = max(s, a), min(e, b)
            if hi > lo:
                total += (hi - lo).total_seconds() / 60
        cur = datetime(cur.year, cur.month, cur.day) + timedelta(days=1)
    return int(total)


# ---------------------------------------------------------------------------
# Mẫu quy trình
# ---------------------------------------------------------------------------
STEP_ID = re.compile(r"s[1-9]\d{0,5}")


def fill_step_ids(steps, prev, known):
    """Gắn ID ổn định cho từng bước (duy nhất trong một quy trình, không dùng lại ID của bước đã xoá).
    steps: các bước mới; prev: các bước phiên bản liền trước; known: mọi ID quy trình này từng dùng.
    Bước đã có ID hợp lệ thì giữ. Bước chưa có ID: khớp với phiên bản trước theo tên; không khớp thì theo cùng vị trí khi
    số bước, người làm và cách làm không đổi (chỉ đổi tên); còn lại là bước mới."""
    out, used = [], set()
    for s in steps:
        s = dict(s)
        if s.get("id") not in known or s["id"] in used:
            s.pop("id", None)
        else:
            used.add(s["id"])
        out.append(s)

    def take(s, p):
        if "id" not in s and p.get("id") and p["id"] not in used:
            s["id"] = p["id"]
            used.add(p["id"])

    for s in out:
        for p in prev:
            if p["name"] == s["name"]:
                take(s, p)
    if len(prev) == len(out):
        for s, p in zip(out, prev):
            if p.get("who") == s.get("who") and p.get("mode") == s.get("mode"):
                take(s, p)
    n = max([int(x[1:]) for x in known | used] + [0])
    for s in out:
        if "id" not in s:
            n += 1
            s["id"] = f"s{n}"
    return out


def _all_ids(tp):
    return {s["id"] for v in [tp["steps"], *tp["vers"].values()] for s in v if STEP_ID.fullmatch(str(s.get("id") or ""))}


def _migrate_step_ids(con):
    """Quy trình lưu từ trước khi có ID bước: gắn ID cho mọi phiên bản, từ cũ đến mới. Chỉ thêm "id" vào các bước; phiếu, số
    phiên bản, thứ tự và nội dung bước giữ nguyên. Chạy lại không đổi gì."""
    for r in con.execute("SELECT code, ver, steps, vers FROM wf_templates").fetchall():
        tp = {"steps": json.loads(r["steps"] or "[]"), "vers": json.loads(r["vers"] or "{}")}
        if all(s.get("id") for v in [tp["steps"], *tp["vers"].values()] for s in v):
            continue
        known, prev = _all_ids(tp), []
        for k in sorted(tp["vers"], key=int):
            prev = tp["vers"][k] = fill_step_ids(tp["vers"][k], prev, known)
            known |= {s["id"] for s in prev}
        steps = fill_step_ids(tp["steps"], tp["vers"].get(str(r["ver"]), prev), known)
        con.execute("UPDATE wf_templates SET steps=?, vers=? WHERE code=?",
                    (json.dumps(steps, ensure_ascii=False), json.dumps(tp["vers"], ensure_ascii=False), r["code"]))


def _free_name(con, code, name, prefix):
    """Tên và mã phiếu cho quy trình mặc định sắp tạo: quy trình khác đang dùng thì thêm số phía sau."""
    rows = [r for r in con.execute("SELECT code, name, prefix FROM wf_templates WHERE active>=0").fetchall()]
    if any(r["code"] == code for r in rows):
        return name, prefix
    names, pres = {(r["name"] or "").lower() for r in rows}, {r["prefix"] for r in rows}
    free = lambda v, used, sep: next(x for x in (v, *(f"{v}{sep}{n}" for n in range(2, 99))) if (x.lower() if sep else x) not in used)  # noqa: E731
    return free(name, names, " "), free(prefix, pres, "")


def seed():
    with db.cursor() as con:
        _migrate_step_ids(con)
        for i, (code, name, grp, prefix, steps) in enumerate(DEFAULT_TEMPLATES):
            name, prefix = _free_name(con, code, name, prefix)
            js = json.dumps(steps, ensure_ascii=False)
            con.execute("""INSERT OR IGNORE INTO wf_templates(code,name,grp,prefix,ver,steps,vers,cfg,active,position,updated)
                           VALUES(?,?,?,?,1,?,?,?,?,?,?)""",
                        (code, name, grp, prefix, js, json.dumps({"1": steps}, ensure_ascii=False), json.dumps(DEFAULT_CFG),
                         0 if code in OFF_BY_DEFAULT else 1, i, _iso(_now())))
            # Mẫu mặc định chưa ai sửa các bước (vẫn phiên bản 1) đi theo bản mặc định mới nhất trong code (VD thêm ảnh bắt buộc).
            # Chỉ khi số bước không đổi, để phiếu đang chạy không lệch bước. Người quản lý / theo dõi bước và tên ngắn đã đặt thì giữ lại.
            r = con.execute("SELECT ver, steps FROM wf_templates WHERE code=?", (code,)).fetchone()
            cur = json.loads(r["steps"] or "[]") if r and r["ver"] == 1 else []
            if len(cur) == len(steps) and _core(cur) != _core(steps):
                was = {s.get("id"): s for s in cur}
                new = [_keep_pics({**s, **{k: v for k, v in was.get(s["id"], {}).items() if k in SIDE_KEYS}}, was.get(s["id"])) for s in steps]
                con.execute("UPDATE wf_templates SET steps=?, vers=? WHERE code=?",
                            (json.dumps(new, ensure_ascii=False), json.dumps({"1": new}, ensure_ascii=False), code))
        from . import wf_merge          # nạp ở đây vì wf_merge dùng lại workflow
        wf_merge.run(con)
    with db.cursor() as con:          # sau khi đã lưu bản sửa các bước: template() đọc bằng kết nối riêng
        _sync_holds(con)


def _tpl_row(t):
    t = dict(t)
    t["steps"] = json.loads(t["steps"] or "[]")
    t["vers"] = json.loads(t["vers"] or "{}")
    cfg = dict(DEFAULT_CFG)
    cfg.update(TPL_CFG.get(t["code"]) or {})
    cfg.update(json.loads(t["cfg"] or "{}"))
    t["cfg"] = cfg
    t["fields"] = cfg.get("fields") or []          # ô nhập khi tạo phiếu: mọi người tạo phiếu đều cần (cfg chỉ quản lý xem)
    t["public"] = bool(cfg.get("public"))
    t["watch"] = cfg.get("watch") or {}            # phòng / tài khoản được xem toàn bộ phiếu (ngoài BGĐ và quản lý quy trình)
    return t


def templates():
    return [_tpl_row(t) for t in db.rows("SELECT * FROM wf_templates WHERE active=1 ORDER BY position, name")]


def template(code):
    t = db.one("SELECT * FROM wf_templates WHERE code=?", (code,))
    return _tpl_row(t) if t else None


ROLE_KEYS = ("admins", "watchers")               # quản trị / người theo dõi bước: áp ngay cho mọi phiếu, không tạo phiên bản mới
SIDE_KEYS = ROLE_KEYS + ("short", "pics")        # phần đi kèm bước, đổi thì không tạo phiên bản mới (short: tên ngắn trên Sơ đồ; pics: ảnh của cách làm)
PIC_ID, MAX_PICS = re.compile(r"[A-Za-z0-9_-]{20,40}\.(jpg|png|webp)"), 8


def _core(steps):
    """Các bước, không tính phần đi kèm: có khác thì mới là phiên bản mới."""
    return [{k: v for k, v in s.items() if k not in SIDE_KEYS} for s in steps]


def _lines(guide):
    """Các dòng của cách làm, bỏ dòng trống (cùng cách đếm với evLines trên giao diện)."""
    return [x.strip() for x in (guide or "").split("\n") if x.strip()]


def _clean_pics(v, n, old):
    """Ảnh của cách làm: [{l: dòng thứ mấy, f: mã tệp}], n là số dòng. Ngày cập nhật do máy chủ ghi, ảnh đã có thì giữ ngày cũ."""
    if not isinstance(v, list) or len(v) > MAX_PICS:
        raise HTTPException(400, f"Mỗi bước tối đa {MAX_PICS} ảnh")
    at, today, out = {p["f"]: p["at"] for p in old or []}, _now().date().isoformat(), []
    for p in v:
        i, f = (p.get("l"), str(p.get("f") or "")) if isinstance(p, dict) else (None, "")
        if type(i) is not int or not 0 <= i < n:
            raise HTTPException(400, "Có ảnh chưa gắn với dòng nào của cách làm")
        if not PIC_ID.fullmatch(f) or not files.has(f):
            raise HTTPException(400, "Có ảnh chưa tải lên được, hãy thêm lại ảnh đó")
        out.append({"l": i, "f": f, "at": at.get(f, today)})
    return sorted(out, key=lambda p: p["l"])


def _keep_pics(s, old):
    """Chữ của bước s được sửa ở nơi không kèm ảnh: ảnh cũ đi theo dòng còn nguyên chữ, dòng không còn thì giữ vị trí."""
    was, now = ([re.sub(r"^(\d+[.)]|[-•+*])\s+", "", x) for x in _lines((v or {}).get("guide"))] for v in (old, s))     # số thứ tự gõ tay không tính
    pics = []
    for p in (old or {}).get("pics") or []:
        same = [i for i, x in enumerate(now) if p["l"] < len(was) and x == was[p["l"]]]
        if now:
            pics.append({**p, "l": min(same, key=lambda i: abs(i - p["l"])) if same else min(p["l"], len(now) - 1)})
    s.pop("pics", None)
    if pics:
        s["pics"] = sorted(pics, key=lambda p: p["l"])
    return s


def with_guide(steps, tp):
    """Các bước của phiếu với cách làm mới nhất (ghép theo ID bước; bước nay đã bỏ thì giữ cách làm cũ). Chỉ để hiển thị:
    lưu ý từ Bài Học vẫn xét theo nội dung bước của phiên bản phiếu."""
    cur = {s.get("id"): s for s in tp["steps"]}
    return [{**s, "guide": cur.get(s.get("id"), s).get("guide") or ""} for s in steps]


def split_field(tp):
    """Ô chọn dùng để chia bước (VD Hình thức trả); None = phiếu nào cũng đi đủ các bước."""
    return next((f for f in tp.get("fields") or [] if f.get("split")), None)


def path_of(steps, kind):
    """Các bước dành cho một loại phiếu (kind = id lựa chọn của ô chia bước). Nút "kết quả khác" trỏ về bước đã bỏ thì về bước
    gần nhất trước nó."""
    keep = [i for i, s in enumerate(steps) if not kind or not s.get("only") or kind in s["only"]]
    if len(keep) == len(steps):
        return steps
    out = []
    for i in keep:
        s = steps[i]
        if s.get("alt"):
            s = {k: v for k, v in s.items() if k != "alt"}
            if out:
                s["alt"] = {**steps[i]["alt"], "to": max(0, sum(k <= steps[i]["alt"]["to"] for k in keep) - 1)}
        out.append(s)
    return out


def _kind(t):
    return (t["_data"] if "_data" in t else json.loads(t.get("data") or "{}")).get("kind")


def steps_of(t, tp=None):
    """Các bước phiếu này đi qua: theo phiên bản và loại của phiếu. Vị trí bước của phiếu (step) tính trên danh sách này."""
    tp = tp or template(t["tpl"])
    return path_of(_ver_steps(t, tp), _kind(t))


def _cols(own, steps):
    """Bước thứ i của phiếu nằm ở cột nào của quy trình hiện tại, ghép theo ID bước (-1: bước nay đã bỏ)."""
    at = {s.get("id"): i for i, s in enumerate(steps)}
    return [at.get(s.get("id"), -1) for s in own]


def _ver_steps(t, tp):
    """Các bước theo phiên bản của phiếu; quản trị / người theo dõi từng bước lấy theo cài đặt hiện tại (như Base)."""
    v = tp["vers"].get(str(t["tver"]))
    if not v or t["tver"] == tp["ver"]:
        return tp["steps"]
    cur = {s.get("id"): s for s in tp["steps"]}         # ghép theo ID bước: đổi thứ tự không gán nhầm người sang bước khác
    return [{**{k: x for k, x in s.items() if k not in ROLE_KEYS},
             **{k: x for k, x in cur.get(s.get("id"), s).items() if k in ROLE_KEYS}} for s in v]      # bước nay đã bỏ: giữ người của bản cũ


# ---------------------------------------------------------------------------
# Người xử lý
# ---------------------------------------------------------------------------
_pcache = {}


def people():
    """Tài khoản đang mở: tên, phòng, tên sale, quyền quản lý quy trình. Nhớ 15 giây."""
    hit = _pcache.get("p")
    if hit and time.time() - hit[0] < 15:
        return hit[1]
    out = []
    for u in db.rows("SELECT username FROM crm_users WHERE COALESCE(active,1)=1 ORDER BY display_name"):
        r = resolve(u["username"])
        if r:
            out.append({"username": r["username"], "name": r["display_name"], "dept": (r.get("dept") or "").upper(),
                        "sale_name": r.get("sale_name") or "", "manage": can(r, "wf_manage"), "lead": can(r, "work_manage"),
                        "page": "workflow" in r["pages"], "ba": can(r, "wf_ba"), "ba_all": can(r, "wf_ba_all"), "lim": view_level(r) == "team"})
    if any(p["lim"] for p in out):
        teams = {x["sale"]: (x["team"] or "").strip() for x in db.rows("SELECT sale, team FROM teams")}
        for p in out:
            if p["lim"]:
                p["area"] = _mates(p["sale_name"], out, teams)
    _pcache["p"] = (time.time(), out)
    return out


def _names():
    m = {p["username"]: p["name"] for p in people()}
    m.setdefault(config.ADMIN_USER, "Quản trị")
    m.setdefault("kiotviet", "KiotViet")
    return m


def _cur(t, steps):
    """Bước đang làm của phiếu (None khi phiếu đã đóng)."""
    return steps[t["step"]] if t["status"] == "open" and t["step"] < len(steps) else None


def _load(t):
    t["_data"] = json.loads(t.get("data") or "{}")
    return t


def no_page(user):
    """Ô Quy trình đang có hiệu lực mà nhóm của người này chưa tích: chỉ dùng được Bài Học của mình, không thấy và không làm gì với quy trình."""
    return bool(user.get("wf_strict")) and "workflow" not in (user.get("pages") or [])


def is_manager(user):
    return can(user, "wf_manage") and not no_page(user)


# ---- Phạm vi xem (quyền wf_view_*): chỉ để xem, không cho thao tác gì trên phiếu ----
def view_level(user):
    """Mức rộng nhất được cấp: all | dept | team | '' (chỉ phiếu của mình)."""
    return next((k for k in ("all", "dept", "team") if can(user, "wf_view_" + k)), "")


def _mates(sale, ppl, teams):
    """(tài khoản, tên sale) cùng team với sale này. Chưa có tên sale hoặc chưa xếp team: rỗng, không tự mở rộng ra phòng."""
    team = teams.get(sale) if sale else ""
    sales = {s for s, t in teams.items() if t == team} if team else set()
    return {p["username"] for p in ppl if p["sale_name"] in sales}, sales


def team_users(user):
    """Tài khoản cùng team với người này (kể cả chính họ); chưa xếp team thì rỗng."""
    teams = {x["sale"]: (x["team"] or "").strip() for x in db.rows("SELECT sale, team FROM teams")}
    return _mates(user.get("sale_name") or "", people(), teams)[0]


def area(user):
    """Phạm vi phòng / team được xem phiếu: (tài khoản, tên sale, phòng); None = không có. Mức toàn công ty tính ở sees_all."""
    if "_wf_area" not in user:
        lv, d, a = view_level(user), (user.get("dept") or "").upper(), None
        if lv == "dept" and d:
            L = [p for p in people() if p["dept"] == d]
            a = {p["username"] for p in L}, {p["sale_name"] for p in L} - {""}, d
        elif lv == "team":
            teams = {x["sale"]: (x["team"] or "").strip() for x in db.rows("SELECT sale, team FROM teams")}
            us, sales = _mates(user.get("sale_name") or "", people(), teams)
            a = (us, sales, "") if us else None
        user["_wf_area"] = a
    return user["_wf_area"]


def _covers(a, t):
    """Phiếu do người trong nhóm giữ, tạo, hoặc bán."""
    return bool(a) and (t.get("assignee") in a[0] or t.get("created_by") in a[0] or bool(t.get("sale")) and t["sale"] in a[1])


def _in_area(user, t, st):
    a = area(user)
    return _covers(a, t) or bool(a and a[2] and st) and _step_dept(st) == a[2]


def _team_ok(user, t):
    """Quyền trưởng phòng của người được đặt phạm vi Team chỉ tới phiếu của team; các mức khác không giới hạn thêm."""
    return view_level(user) != "team" or _covers(area(user), t)


# ---- Thiết kế (BA): sửa các bước, tạo quy trình mới, xử lý đề nghị. Không kèm điều phối phiếu. ----
def can_design(user, tp):
    if no_page(user):
        return False
    return is_admin(user, tp) or can(user, "wf_ba_all") or can(user, "wf_ba") and bool(tp) and _in(user, (tp.get("cfg") or {}).get("designers"))


def can_add(user):
    return is_manager(user) or (can(user, "wf_ba") or can(user, "wf_ba_all")) and not no_page(user)


def _any(grp):
    return bool(grp) and bool(grp.get("depts") or grp.get("users"))


def _in(user, grp):
    """Tài khoản thuộc nhóm {depts: phòng, users: tài khoản} (dùng cho quản trị, người xem / tạo phiếu, người theo dõi)."""
    if not grp:
        return False
    dept = (user.get("dept") or "").upper()
    return user["username"] in (grp.get("users") or []) or bool(dept) and dept in (grp.get("depts") or [])


def is_admin(user, tp=None):
    """Quản trị quy trình: quyền Quản lý quy trình (mọi quy trình) hoặc người quản trị riêng của quy trình này."""
    return is_manager(user) or bool(tp) and _in(user, (tp.get("cfg") or {}).get("admins")) and not no_page(user)


def _admin_of(user, t, tp=None):
    return is_admin(user, tp or template(t["tpl"]))


def can_view(user, tp):
    """Thấy quy trình trong danh sách: chưa giới hạn nhóm được xem, hoặc thuộc nhóm đó / người theo dõi toàn bộ."""
    v = (tp.get("cfg") or {}).get("viewers")
    return not no_page(user) and (not _any(v) or _in(user, v) or sees_all(user, tp) or can_design(user, tp))


def can_create(user, tp):
    """Tạo phiếu mới: chưa giới hạn nhóm được tạo, hoặc thuộc nhóm đó; BGĐ và quản trị quy trình luôn tạo được."""
    if (tp.get("cfg") or {}).get("merged") or (tp.get("cfg") or {}).get("off"):          # đã gộp / ngừng dùng: chỉ làm nốt phiếu cũ
        return False
    c = (tp.get("cfg") or {}).get("creators")
    return not _any(c) or _in(user, c) or is_admin(user, tp) or (user.get("dept") or "").upper() == BOSS


MERGED_IN = "SELECT code FROM wf_templates WHERE json_extract(cfg,'$.merged')=?"      # các quy trình cũ đã gộp vào một quy trình


def merged_into(tp):
    """Quy trình mới mà quy trình này đã gộp vào: {code, name}; None = chưa gộp."""
    to = (tp.get("cfg") or {}).get("merged")
    r = db.one("SELECT code, name FROM wf_templates WHERE code=?", (to,)) if to else None
    return dict(r) if r else None


ENDING = "(json_extract(cfg,'$.merged') IS NOT NULL OR json_extract(cfg,'$.off'))"       # đã gộp hoặc ngừng dùng: chỉ làm nốt phiếu đang có


def _merged_hidden():
    """Quy trình đã gộp / ngừng dùng đang ẩn: phiếu cũ của chúng vẫn phải tìm lại được."""
    return {r["code"]: _tpl_row(r) for r in db.rows(f"SELECT * FROM wf_templates WHERE active=0 AND {ENDING}")}


def _sync_merged(con):
    """Quy trình đã gộp / ngừng dùng chỉ hiện khi còn phiếu đang chạy: xong hết thì tự ẩn, phiếu cũ được mở lại thì hiện lại."""
    con.execute(f"""UPDATE wf_templates SET active=n.a FROM (SELECT w.code c, EXISTS(SELECT 1 FROM wf_tickets t WHERE t.tpl=w.code AND t.status='open') a
                   FROM wf_templates w WHERE w.active>=0 AND {ENDING}) n WHERE code=n.c AND active!=n.a""")


def _boss_list(ppl):
    return [p["username"] for p in ppl if p["manage"] or p["dept"] == BOSS]


DEPT_WHO = ("dept", "pick", "lead")        # kiểu người làm chọn theo phòng


def _who_grp(w):
    """Danh sách người chỉ định {depts, users} của bước kiểu "people" / "pick" (gộp cả kiểu cũ: user = 1 tài khoản,
    pick theo value = một phòng)."""
    typ, val = w.get("type"), str(w.get("value") or "").strip()
    lst = lambda v: list(v) if isinstance(v, list) else []  # noqa: E731  (chuỗi "KHO" không bị tách thành từng chữ)
    depts, users = lst(w.get("depts")), lst(w.get("users"))
    if val and typ == "user" and val not in users:
        users.append(val)
    if val and typ == "pick" and val.upper() not in depts:
        depts.append(val.upper())
    return {"depts": depts, "users": users}


def _step_dept(st):
    w = st.get("who") or {}
    if w.get("type") in ("pick", "people"):      # chỉ định đúng một phòng: trưởng phòng đó quản trị bước (như kiểu theo phòng)
        g = _who_grp(w)
        return g["depts"][0] if len(g["depts"]) == 1 and not g["users"] else ""
    return (w.get("value") or "").upper() if w.get("type") in DEPT_WHO else ""


CREATOR_WORD = (("Sale ", "SALE"), ("Kế toán ", "KT"), ("Thu mua ", "TM"), ("Kho ", "KHO"), ("Quản lý kho ", "KHO"), ("HCNS ", "HCNS"), ("Media ", "MKT"))
DEPT_ORDER = ("SALE", "MKT", "KHO", "TM", "KT", "HCNS")


def step_depts(tp, s, ppl):
    """Các phòng làm bước s. Bước của người tạo phiếu: phòng ghi ở đầu tên bước, không ghi thì các phòng được tạo phiếu."""
    dept, w = {p["username"]: p["dept"] for p in ppl}, s.get("who") or {}
    members = lambda g: [*g["depts"], *(dept.get(u) for u in g["users"])]  # noqa: E731
    if w.get("type") == "creator":
        word = next((d for k, d in CREATOR_WORD if s["name"].startswith(k)), None)
        c = members(_who_grp((tp.get("cfg") or {}).get("creators") or {}))
        out = [word] if word else sorted(filter(None, c), key=lambda d: DEPT_ORDER.index(d) if d in DEPT_ORDER else 99)
    elif w.get("type") == "sale":
        out = ["SALE"]
    elif w.get("type") == "mgr":
        out = [BOSS]
    else:
        out = [w.get("value")] if w.get("type") in ("dept", "lead") else members(_who_grp(w))
    return list(dict.fromkeys(d.upper() for d in out if d))


def depts_of(tp, ppl):
    """Các phòng cùng làm quy trình, theo thứ tự xuất hiện trong các bước. Ban giám đốc duyệt gần như mọi quy trình nên chỉ nêu khi
    không có phòng nào khác."""
    out = list(dict.fromkeys(d for s in tp["steps"] for d in step_depts(tp, s, ppl)))
    return [d for d in out if d != BOSS] or out


def _grp_people(g, ppl):
    us = set(g.get("users") or [])
    ds = set(g.get("depts") or [])
    return [p["username"] for p in ppl if p["username"] in us or p["dept"] and p["dept"] in ds]


def pool(t, st, ppl=None):
    """Những tài khoản được làm bước st của phiếu t (khi phiếu chưa giao cho riêng ai)."""
    ppl = people() if ppl is None else ppl
    w = st.get("who") or {}
    typ, val = w.get("type"), (w.get("value") or "")
    if typ == "sale":
        return [p["username"] for p in ppl if p["sale_name"] and p["sale_name"] == (t.get("sale") or "")]
    if typ == "creator":
        return [t["created_by"]] if t.get("created_by") else []
    if typ in ("people", "user", "pick"):
        return _grp_people(_who_grp(w), ppl)
    if typ == "dept":
        return [p["username"] for p in ppl if p["dept"] == val.upper()]
    if typ == "lead":                        # trưởng phòng (quyền Quản lý giao việc); phòng chưa có trưởng phòng: cả phòng
        dept = [p for p in ppl if p["dept"] == val.upper()]
        leads = [p for p in dept if p["lead"]]
        return [p["username"] for p in (leads or dept) if not leads or not p.get("lim") or _covers(p.get("area"), t)]
    if typ == "mgr":
        return _boss_list(ppl)
    return []


def approvers(st, ppl=None, t=None):
    """Người duyệt bước "thực hiện rồi gửi duyệt" (mặc định: BGĐ / quản lý quy trình). Người có phạm vi Team chỉ duyệt phiếu của team."""
    ppl = people() if ppl is None else ppl
    a = st.get("approver") or {}
    typ, val = a.get("type") or "mgr", (a.get("value") or "")
    if typ == "user":
        return [val] if val else []
    if typ == "lead":
        return [p["username"] for p in ppl if p["lead"] and p["dept"] == val.upper() and (not p.get("lim") or t and _covers(p.get("area"), t))]
    return _boss_list(ppl)


def waiting(t, st):
    """Bước "gửi duyệt" mà người làm đã gửi: đang chờ người duyệt."""
    return bool(st) and st.get("mode") == "review" and t["status"] == "open" and \
        bool(((t.get("_data") or {}).get("sent") or {}).get(str(t["step"])))


def _lead_of(user, st, t):
    """Quản trị bước: trưởng phòng của phòng làm bước, hoặc người được cài làm quản trị giai đoạn."""
    d = _step_dept(st)
    return bool(d) and can(user, "work_manage") and (user.get("dept") or "").upper() == d and _team_ok(user, t) or _in(user, st.get("admins"))


def _picker_of(user, t, st):
    """Người làm bước trước đã chọn người cho bước này (VD quản lý kho với bước đóng hàng, bước ship): theo dõi, chuyển hộ,
    giao lại được phiếu mình đã giao."""
    return bool(st) and (st.get("who") or {}).get("type") == "pick" and t["step"] > 0 and \
        ((t.get("_data") or {}).get("who") or {}).get(str(t["step"] - 1)) == user["username"]


def can_act(user, t, st, ppl=None, tp=None):
    if t["status"] != "open":
        return False
    me = user["username"]
    if waiting(t, st):                           # đã gửi duyệt: chỉ người duyệt (và quản trị quy trình) thao tác
        return me in approvers(st, ppl, t) or _admin_of(user, t, tp)
    if _lead_of(user, st, t) or _picker_of(user, t, st) or t.get("assignee") == me:
        return True
    return not t.get("assignee") and me in pool(t, st, ppl) or _admin_of(user, t, tp)


def _can_upload(user, t, st, ppl=None):
    """Tải ảnh / chứng từ: người đang xử lý bước, hoặc người tạo phiếu (bổ sung khi phiếu đang chạy)."""
    return t["status"] == "open" and (can_act(user, t, st, ppl) or t.get("created_by") == user["username"])


def _sale_of(user, t):
    """Người xem là Sale của đơn (tên người bán trên KiotViet gắn với tài khoản)."""
    return bool(user.get("sale_name")) and user.get("sale_name") == t.get("sale")


def is_todo(user, t, st, ppl=None):
    """Việc của tôi: phiếu đang ở bước giao cho tôi, hoặc chưa ai nhận mà tôi thuộc người làm / trưởng phòng của bước đó.
    (Quản lý quy trình chuyển hộ được mọi phiếu nhưng không tính mọi phiếu là việc của mình.)"""
    if not st or t["status"] != "open" or _held(t):        # tạm dừng (đơn đang xin huỷ): chưa là việc của ai
        return False
    me = user["username"]
    if waiting(t, st):
        return me in approvers(st, ppl, t)
    if t.get("assignee"):
        return t["assignee"] == me
    return me in pool(t, st, ppl) or _lead_of(user, st, t)


def sees_all(user, tp, public=True):
    """Theo dõi toàn bộ phiếu của quy trình: người có quyền xem toàn công ty, quản lý quy trình, phòng / tài khoản cài thêm, hoặc quy trình mở cho mọi người
    (public=False: không tính quy trình mở cho mọi người — VD ai được xem Báo cáo / Tổng quan)."""
    if is_admin(user, tp) or public and tp.get("public"):
        return True
    boss = (user.get("dept") or "").upper() == BOSS and not user.get("wf_strict")       # cách cũ: phòng BGĐ tự xem tất cả
    return can(user, "wf_view_all") or boss or _in(user, tp.get("watch"))


def can_report(user, tp):
    """Xem báo cáo của quy trình; số liệu vẫn chỉ tính phiếu người này được xem."""
    return sees_all(user, tp, public=False) or bool(area(user))


def visible(user, t, st, ppl=None, tp=None):
    """Nhân viên chỉ thấy phiếu đang đến lượt mình (làm / nhận / duyệt) và phiếu mình tạo; người theo dõi toàn bộ thấy mọi phiếu.
    Sale của đơn xem được phiếu đơn mình bán (để trả lời khách "hàng đi chưa"), trừ khi quản lý tắt ở quy trình đó."""
    tp = tp or template(t["tpl"])
    if sees_all(user, tp) or _in_area(user, t, st):
        return True
    if t.get("created_by") == user["username"]:
        return True
    if user.get("sale_name") and t.get("sale") == user["sale_name"] and (tp.get("cfg") or {}).get("sale_view", True):
        return True
    return bool(st) and (_in(user, st.get("watchers")) or can_act(user, t, st, ppl, tp) or is_todo(user, t, st, ppl))


def can_see(user, t, tp=None, ppl=None):
    tp = tp or template(t["tpl"])
    return visible(user, t, _cur(t, steps_of(t, tp)), ppl, tp)


def _first_assignee(t, st, ppl=None):
    """Người nhận việc khi phiếu vào bước: người đã làm bước này trước đó (khi bị trả lại), người được chọn ở bước trước,
    hoặc người duy nhất trong danh sách. Không xác định được → để trống, ai trong danh sách bấm "Nhận việc"."""
    data = t.get("_data") or {}
    i = str(t["step"])
    if (data.get("who") or {}).get(i):
        return data["who"][i]
    w = st.get("who") or {}
    if w.get("type") == "pick" and (data.get("pick") or {}).get(i):
        return data["pick"][i]
    pl = pool(t, st, ppl)
    if w.get("type") in ("sale", "creator", "user", "people", "lead") and len(pl) == 1:
        return pl[0]
    return None


# ---------------------------------------------------------------------------
# Phiếu
# ---------------------------------------------------------------------------
def _ticket(tid):
    t = db.one("SELECT * FROM wf_tickets WHERE id=?", (tid,))
    if not t:
        raise HTTPException(404, "Không tìm thấy phiếu")
    return _load(t)


def _open_ticket(tid, body=None):
    """Phiếu đang chạy để thao tác: kiểm tra chống ghi đè, trả (phiếu, các bước, bước đang làm).
    body=None: thao tác không đổi phiếu (tải ảnh) nên không cần số phiên bản."""
    t = _ticket(tid)
    if body is not None:
        _check_rev(t, body)
    if t["status"] != "open":
        raise HTTPException(400, "Phiếu đã đóng")
    steps = steps_of(t)
    return t, steps, steps[t["step"]]


def _need(body, msg, key="note"):
    v = str(body.get(key) or "").strip()
    if not v:
        raise HTTPException(400, msg)
    return v


def _log(con, tid, who, action, frm=None, to=None, note=None):
    con.execute("INSERT INTO wf_log(ticket_id,at,who,action,from_step,to_step,note) VALUES(?,?,?,?,?,?,?)",
                (tid, _iso(_now()), who, action, frm, to, note))


def _restart_clock(t, st, hol=None, now=None):
    """Tính giờ bước st từ lúc này: giờ vào bước, hạn (0 giờ = không đặt hạn)."""
    now = now or _now()
    t["step_at"] = _iso(now)
    t["due"] = _iso(add_work(now, st["hours"], hol)) if (st.get("hours") or 0) > 0 else None


def _enter(t, step_i, steps, ppl=None, hol=None):
    """Đặt phiếu vào bước step_i: người nhận, giờ vào bước, hạn."""
    t["step"] = step_i
    st = steps[step_i]
    (t.setdefault("_data", {}).get("sent") or {}).pop(str(step_i), None)     # vào lại bước: phải gửi duyệt lại
    t["assignee"] = _first_assignee(t, st, ppl)
    _restart_clock(t, st, hol)


CLASH = "Phiếu vừa được người khác cập nhật — tải lại để xem trạng thái mới nhất"     # giao diện nhận ra xung đột theo câu này


@contextmanager
def _tx():
    """Giao dịch ghi phiếu. Giữ khoá ghi ngay từ đầu: những gì đọc trong khối này không bị ai đổi cho tới khi ghi xong.
    Lỗi ở bất kỳ đâu thì bỏ cả giao dịch (phiếu, lịch sử, phiếu liên quan). Không gọi mạng ở trong."""
    with db.cursor() as con:
        try:
            con.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as e:
            raise HTTPException(503, "Hệ thống đang bận ghi dữ liệu, thao tác chưa được lưu — thử lại sau ít giây") from e
        yield con


def _update(con, t, **cols):
    """Mọi lệnh sửa phiếu đều qua đây: chỉ ghi khi phiếu còn đúng phiên bản đã đọc (t["rev"]), mỗi lần ghi tăng phiên bản đúng một.
    Người khác đã ghi trước thì báo xung đột, không tự làm lại."""
    rev = int(t.get("rev") or 0)
    cur = con.execute(f"UPDATE wf_tickets SET {', '.join(k + '=?' for k in cols)}, rev=? WHERE id=? AND COALESCE(rev,0)=?",
                      (*cols.values(), rev + 1, t["id"], rev))
    if cur.rowcount != 1:
        raise HTTPException(409, CLASH)
    t["rev"] = rev + 1


def _save(con, t):
    _update(con, t, **{k: t.get(k) for k in ("step", "status", "assignee", "step_at", "due", "closed", "invoice_code", "fail_reason",
                                             "title", "alert")}, data=json.dumps(t.get("_data") or {}, ensure_ascii=False))


def _insert(con, tp, fields, who, hol=None, data=None):
    """Tạo phiếu ở bước đầu. fields: title, customer_*, sale, amount, doc_type, doc_id, doc_code, invoice_code.
    data: dữ liệu thêm của phiếu (VD ô nhập khi tạo phiếu: {"fields": {...}})."""
    t = {"tpl": tp["code"], "tver": tp["ver"], "status": "open", "created_by": who, "_data": dict(data or {}), **fields}
    steps = steps_of(t, tp)
    _enter(t, 0, steps, hol=hol)
    cur = con.execute("""INSERT INTO wf_tickets(tpl,tver,title,step,status,assignee,created_by,created,step_at,due,rev,doc_type,doc_id,
                         doc_code,invoice_code,customer_id,customer_name,sale,amount,data)
                         VALUES(?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,?,?)""",
                      (t["tpl"], t["tver"], t.get("title") or "", 0, "open", t.get("assignee"), who, _iso(_now()), t["step_at"], t["due"],
                       t.get("doc_type"), t.get("doc_id"), t.get("doc_code"), t.get("invoice_code"), t.get("customer_id"),
                       t.get("customer_name"), t.get("sale"), t.get("amount"), json.dumps(t["_data"], ensure_ascii=False)))
    tid = cur.lastrowid
    n = con.execute("SELECT COUNT(*) FROM wf_tickets WHERE tpl=?", (tp["code"],)).fetchone()[0]     # đánh số riêng từng quy trình
    code = f"{tp['prefix']}-{n:05d}"
    con.execute("UPDATE wf_tickets SET code=? WHERE id=?", (code, tid))
    _log(con, tid, who, "create", None, 0, fields.get("note"))
    return tid, code


EXTRA_FILE = "Người tạo phiếu bổ sung"         # file người tạo phiếu tải khi không phải bước của mình: không tính ảnh bắt buộc


def _file_counts(tid=None):
    """{(phiếu, bước): số file còn hiệu lực}. Không chỉ định phiếu: chỉ đếm phiếu đang chạy (phiếu đóng không còn thiếu file)."""
    q = "SELECT ticket_id, step, COUNT(*) n FROM wf_files WHERE removed IS NULL AND COALESCE(label,'')!=?" + \
        (" AND ticket_id=?" if tid else " AND ticket_id IN (SELECT id FROM wf_tickets WHERE status='open')") + " GROUP BY ticket_id, step"
    return {(r["ticket_id"], r["step"]): r["n"] for r in db.rows(q, (EXTRA_FILE, tid) if tid else (EXTRA_FILE,))}


def _can_skip_files(user, t, tp=None):
    """Chuyển bước khi còn thiếu ảnh / chứng từ bắt buộc: chỉ quản trị quy trình và Ban giám đốc (phải xác nhận, ghi lịch sử)."""
    return _admin_of(user, t, tp) or (user.get("dept") or "").upper() == BOSS


def _files_need(t, st, fc):
    """Còn thiếu bao nhiêu file bắt buộc ở bước đang làm."""
    f = (st or {}).get("files") or {}
    if not f.get("min") or t["status"] != "open":
        return 0
    return max(0, int(f["min"]) - (fc or {}).get((t["id"], t["step"]), 0))


def _money(v):
    return "—" if v in (None, "") else f"{v:,.0f}".replace(",", ".") + " đ"


def _card(t, st, user, names, ppl, now, hol, fc=None, tp=None):
    due = _dt(t.get("due"))
    over = bool(due and t["status"] == "open" and now > due)
    return {"id": t["id"], "code": t["code"], "title": t["title"], "customer_name": t.get("customer_name"), "sale": t.get("sale"),
            "amount": t.get("amount"), "doc_type": t.get("doc_type"), "doc_code": t.get("doc_code"), "invoice_code": t.get("invoice_code"),
            "step": t["step"], "status": t["status"], "rev": t["rev"], "assignee": t.get("assignee"),
            "assignee_name": names.get(t.get("assignee") or "", t.get("assignee")), "due": t.get("due"), "over": over,
            "left": None if over or not due or t["status"] != "open" else work_minutes(now, due, hol),
            "late": work_minutes(due, now, hol) if over else None,       # trễ bao lâu (phút làm việc)
            "closed": t.get("closed"), "fail_reason": t.get("fail_reason"), "created": t.get("created"),
            "pick": (t["_data"].get("pick") or {}),
            "act": bool(st) and can_act(user, t, st, ppl, tp),
            "close": _can_close(user, t, st, ppl, tp),
            "todo": is_todo(user, t, st, ppl), "alert": t.get("alert") if t["status"] == "open" else None,
            "waiting": waiting(t, st), "hold": t["_data"].get("hold"),
            "base": (t["_data"].get("base") or {}).get("id"),    # phiếu lấy từ Base (chạy song song): mã nhiệm vụ Base
            "files_need": _files_need(t, st, fc), "skip_files": _can_skip_files(user, t, tp)}


def nav(user, tps=None):
    """Mục con của Quy trình ở menu trái: ai thấy Báo cáo, trang mở khi bấm chữ Quy trình, số ý kinh nghiệm chờ chính người này xét.
    Chỉ để hiển thị — quyền xem dữ liệu vẫn do từng API kiểm."""
    from . import lessons, lessons_review          # hai mô-đun này dùng lại workflow nên nạp ở đây
    tps = templates() if tps is None else tps
    rounds = lessons._scope(user) != set()          # xem được báo cáo đợt góp kinh nghiệm (theo phạm vi xem bài)
    ops = any(can_report(user, tp) for tp in tps)
    if user.get("role") == "admin":
        home = "list"
    elif ((user.get("dept") or "").upper() == BOSS or can(user, "wf_view_all")) and (ops or rounds):
        home = "dash"
    elif can(user, "work_manage"):      # trưởng phòng, kể cả khi kiêm quản trị một quy trình
        home = "todo"
    else:
        home = "list" if any(can_design(user, tp) for tp in tps) or can_add(user) else "todo"
    return {"home": home, "report": ops or rounds, "ops": ops, "rounds": rounds, **lessons_review.badge(user)}


@router.get("")
def overview(user=Depends(current_user)):
    from . import lessons
    ppl = people()
    mgr = is_manager(user)
    tps = templates()
    menu = nav(user, tps)
    cnt, now, me = {}, _now(), user["username"]
    created = approve = 0
    load, jam = {}, {}
    by_code = {x["code"]: x for x in tps}
    for t in db.rows("SELECT * FROM wf_tickets WHERE status='open'"):        # số phiếu đang chạy / quá hạn / việc của tôi, từng quy trình
        tp = by_code.get(t["tpl"])
        own = steps_of(_load(t), tp) if tp else []
        st = _cur(t, own) if tp else None
        created += t.get("created_by") == me
        if t.get("assignee"):
            load[t["assignee"]] = load.get(t["assignee"], 0) + 1             # số phiếu mỗi người đang giữ (khi chọn / giao người làm)
        if st and visible(user, t, st, ppl, tp):
            c = cnt.setdefault(t["tpl"], [0, 0, 0])
            todo, over = is_todo(user, t, st, ppl), bool(t.get("due") and _dt(t["due"]) < now)
            c[0] += 1
            c[1] += todo
            c[2] += over
            approve += todo and (st.get("mode") == "approve" or waiting(t, st))
            j = jam.setdefault(t["tpl"], {}).setdefault(st.get("id"), [0, 0])   # bước đang ùn nhất (trang Tổng quan)
            j[0] += over
            j[1] += 1
    for tp in tps:
        tp["open"], tp["mine"], tp["over"] = cnt.get(tp["code"], [0, 0, 0])
        tp["admin"], tp["design"], tp["can_create"] = is_admin(user, tp), can_design(user, tp), can_create(user, tp)
        tp["auto"], tp["all"] = bool((tp.get("cfg") or {}).get("auto")), can_report(user, tp)  # Tổng quan: người được xem báo cáo của quy trình
        js = jam.get(tp["code"])
        if js:
            sid, (o, n) = max(js.items(), key=lambda kv: (kv[1][0], kv[1][1]))
            i = next((i for i, s in enumerate(tp["steps"]) if s.get("id") == sid), -1)
            tp["jam"] = {"step": i, "name": tp["steps"][i]["name"] if i >= 0 else "", "open": n, "over": o}
        tp["depts"], tp["merged"], tp["short"] = depts_of(tp, ppl), merged_into(tp), {s.get("id"): short(s) for s in tp["steps"]}
        tp["off"] = bool((tp.get("cfg") or {}).get("off"))
        tp["_show"] = can_view(user, tp) or tp["open"] > 0          # ngoài nhóm được xem: vẫn thấy khi có phiếu đến lượt / mình tạo
        tp.pop("vers", None)
        if not tp["design"]:
            tp.pop("cfg", None)
    tps = [tp for tp in tps if tp.pop("_show")]
    hidden = [{"code": t["code"], "name": t["name"], "grp": t["grp"], "prefix": t["prefix"],
               "tickets": db.one("SELECT COUNT(*) n FROM wf_tickets WHERE tpl=?", (t["code"],))["n"],
               "merged": merged_into({"cfg": json.loads(t["cfg"] or "{}")})}
              for t in db.rows("SELECT code,name,grp,prefix,cfg FROM wf_templates WHERE active=0 ORDER BY position, name")] if mgr else []
    return {"templates": tps, "hidden": hidden, "manage": mgr, "add": can_add(user), "me": user["username"], "created": created, "approve": approve,
            "lessons": lessons.pending(me) + lessons.asks(me),                             # đợt góp kinh nghiệm mình chưa gửi bài (số trên thẻ Kinh nghiệm)
            "ideas": menu["ideas"], "nav": menu,                          # số ý kinh nghiệm chờ mình xét; None = không có quyền duyệt
            "modes": MODES, "who": WHO,
            "approvers": APPROVERS, "sources": SOURCES,
            "field_types": FIELD_TYPES,
            "people": [{**{k: p[k] for k in ("username", "name", "dept", "sale_name", "lead")}, "load": load.get(p["username"], 0)}
                       for p in ppl]}


# ---- Bảng quyền Quy trình / Bài Học (Cài đặt → Phân quyền): xem trước ai bị đổi quyền, cho có hiệu lực, quay lại bảng cũ ----
WF_OLD = "wf_access_old"     # khoá meta: trang + quyền của mô-đun này ở từng nhóm, chụp ngay trước khi bảng có hiệu lực


def _level(key, u):
    """(mã mức, chữ hiện) thực tế của một tài khoản, đã tính cả lúc bảng chưa có hiệu lực (ai cũng vào được Quy trình)."""
    v = "none" if key == "wf" and no_page(u) else level_of(key, u["pages"], u["perms"])
    return v, "Quyền đặt riêng" if v == LEVEL_KEEP else next(n for c, n, _ in LEVELS[key][2] if c == v)


def _access_view(plan=None):
    """Bảng quyền có hiệu lực với các mức trong plan ({mã nhóm: {wf, ls}}; None = giữ mức hiện tại) thì ai bị ảnh hưởng: tài khoản đổi mức,
    nhóm không vào được, người đang có phiếu chờ, người mất quyền xem toàn bộ, người thiếu phòng / team."""
    ppl, tps, plan = people(), {t["code"]: t for t in templates()}, plan or {}
    now = [u for u in (resolve(p["username"]) for p in ppl) if u]
    roles = roles_list()
    new = {r["code"]: set_levels(r["pages"], r["perms"], plan.get(r["code"]) or {}) for r in roles if r["code"] != "admin"}
    us = [{**u, "wf_strict": True, **({"pages": new[u["role"]][0], "perms": new[u["role"]][1]} if u["role"] in new else {})} for u in now]
    ticked = {r["code"] for r in roles if r["code"] == "admin" or "workflow" in new[r["code"]][0]}
    out = [u for u in us if u["role"] not in ticked]
    busy = {}
    if out:
        for t in db.rows("SELECT * FROM wf_tickets WHERE status='open'"):
            st = _cur(_load(t), steps_of(t, tps[t["tpl"]])) if t["tpl"] in tps else None
            for u in out:
                if is_todo(u, t, st, ppl):
                    busy[u["username"]] = busy.get(u["username"], 0) + 1
    groups = []
    for r in roles:
        L = [u for u in out if u["role"] == r["code"]]
        if r["code"] not in ticked:
            groups.append({"code": r["code"], "name": r["name"], "users": len(L),
                           "busy": [{"name": u["display_name"], "n": busy[u["username"]]} for u in L if u["username"] in busy]})
    rank = {"none": 0, "work": 1, "give": 1, "dept": 2, "design": 2, "manage": 3, "all": 3}
    changes = {}
    for a, b in zip(now, us):
        for key in LEVELS if not is_root(a) else ():
            (x, xn), (y, yn) = _level(key, a), _level(key, b)
            if x != y:
                d = rank[y] - rank[x] if x in rank and y in rank else 0
                changes.setdefault((a["role_name"], LEVELS[key][0], xn, yn, (d > 0) - (d < 0)), []).append(a["display_name"])
    boss = [u["display_name"] for u in us if u["role"] in ticked and (u["dept"] or "").upper() == BOSS and not can(u, "wf_view_all") and not is_manager(u)]
    lack = [{"name": u["display_name"], "need": "team"} for u in us if not team_users(u) and (view_level(u) == "team" or can(u, "lesson_view_team") and not is_root(u))] + \
           [{"name": u["display_name"], "need": "phòng"} for u in us if not u["dept"] and not is_root(u) and
            (view_level(u) == "dept" or any(can(u, k) for k in ("lesson_view_dept", "lesson_round_dept", "lesson_manage")))]
    return {"on": db.get_meta(WF_ACCESS) == "on", "groups": groups, "blocked": len(out), "boss": boss, "lack": lack,
            "changes": [{"group": k[0], "part": k[1], "from": k[2], "to": k[3], "dir": k[4], "users": v} for k, v in changes.items()]}


def access_keep(con):
    """Cho bảng quyền có hiệu lực, trong giao dịch của bên gọi; chụp lại quyền đang có để quay lại được. Đang có hiệu lực rồi thì thôi."""
    if (con.execute("SELECT value FROM meta WHERE key=?", (WF_ACCESS,)).fetchone() or {"value": ""})["value"] == "on":
        return
    mod = set().union(*LEVEL_PERMS.values())
    old = {r["code"]: {"page": "workflow" in json.loads(r["pages"] or "[]"), "perms": [p for p in json.loads(r["perms"] or "[]") if p in mod]}
           for r in con.execute("SELECT code, pages, perms FROM roles WHERE code<>'admin'").fetchall()}
    con.executemany("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", [(WF_OLD, json.dumps(old)), (WF_ACCESS, "on")])


def _access_back(con):
    """Quay lại bảng cũ: chỉ trả lại trang và quyền của Quy trình / Bài Học, phần khác của nhóm giữ nguyên; nhóm tạo sau đó không đổi."""
    r = con.execute("SELECT value FROM meta WHERE key=?", (WF_OLD,)).fetchone()
    mod = set().union(*LEVEL_PERMS.values())
    for code, o in json.loads(r["value"] if r and r["value"] else "{}").items():
        x = con.execute("SELECT pages, perms FROM roles WHERE code=?", (code,)).fetchone()
        if x:
            pages, perms = json.loads(x["pages"] or "[]"), json.loads(x["perms"] or "[]")
            if ("workflow" in pages) != o["page"]:
                pages = [p for p in pages if p != "workflow"] + (["workflow"] if o["page"] else [])
            if {p for p in perms if p in mod} != set(o["perms"]):
                perms = [p for p in perms if p not in mod] + o["perms"]
            con.execute("UPDATE roles SET pages=?, perms=? WHERE code=?", (json.dumps(pages), json.dumps(perms), code))
    con.executemany("INSERT INTO meta(key,value) VALUES(?,'') ON CONFLICT(key) DO UPDATE SET value=''", [(WF_OLD,), (WF_ACCESS,)])


@router.get("/access")
def access(user=Depends(current_user)):
    if not is_root(user):
        raise HTTPException(403, "Chỉ quản trị xem được phần này")
    return _access_view()


@router.post("/access/preview")
def access_preview(body: dict, user=Depends(current_user)):
    """Xem trước, không lưu gì. levels: {mã nhóm: {wf, ls}} đang chọn trên bảng."""
    if not is_root(user):
        raise HTTPException(403, "Chỉ quản trị xem được phần này")
    lv = body.get("levels")
    if not isinstance(lv, dict) or not all(isinstance(v, dict) for v in lv.values()):
        raise HTTPException(400, "Thiếu các mức đang chọn")
    return _access_view(lv)


@router.post("/access")
def access_set(body: dict, user=Depends(current_user)):
    """Bật (on=true) giữ nguyên mức của các nhóm, hoặc quay lại bảng cũ (on=false): trả đúng quyền Quy trình / Bài Học như trước khi bật."""
    if not is_root(user):
        raise HTTPException(403, "Chỉ quản trị đổi được phần này")
    on = body.get("on")
    if not isinstance(on, bool):
        raise HTTPException(400, "Chọn bật hoặc tắt")
    v = _access_view()
    if on and v["blocked"] and body.get("confirm") is not True:
        raise HTTPException(409, f"Còn {v['blocked']} tài khoản thuộc nhóm đang để Không vào, bật lên thì họ không vào được Quy trình. Chọn mức khác cho nhóm đó hoặc xác nhận")
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        (access_keep if on else _access_back)(con)
    _pcache.clear()
    return {"ok": True, "on": on}


@router.get("/board")
def board(tpl: str = "xld", mine: int = 0, q: str = "", days: int = 7, user=Depends(current_user)):
    tp = template(tpl)
    if not tp:
        raise HTTPException(404, "Không có quy trình này")
    now, hol, ppl, names = _now(), _holidays(), people(), _names()
    since = _iso(now - timedelta(days=max(1, min(days, 90))))
    rows = db.rows("""SELECT * FROM wf_tickets WHERE tpl=? AND (status='open' OR closed>=?) ORDER BY
                      status!='open', due IS NULL, due, closed DESC, id DESC""", (tpl, since))
    out, ql, fc, seen = [], (q or "").strip().lower(), _file_counts(), can_view(user, tp)
    for t in rows:
        own = steps_of(_load(t), tp)
        st = _cur(t, own)
        if not visible(user, t, st, ppl, tp):
            continue
        seen = True
        if ql and ql not in " ".join(str(t.get(k) or "") for k in ("code", "title", "customer_name", "doc_code", "invoice_code", "sale")).lower():
            continue
        c = _card(t, st, user, names, ppl, now, hol, fc, tp)
        c["brief"], c["kind"] = _brief(t, tp), _kind(t)
        cols = _cols(own, tp["steps"])
        if cols != list(range(len(tp["steps"]))):     # path: các cột phiếu đi qua, step là vị trí trong path; không có path thì đi đủ mọi cột
            c["path"] = cols
        if mine and not c["todo"]:
            continue
        out.append(c)
    if not seen:       # như Danh sách quy trình: ngoài nhóm được xem thì chỉ vào được khi có phiếu của mình
        raise HTTPException(403, "Bạn không được xem quy trình này")
    op = [c for c in out if c["status"] == "open"]
    return {"tpl": {k: tp[k] for k in ("code", "name", "grp", "prefix", "ver")}, "tickets": out,
            "steps": [{**s, "short": short(s), "lane": step_depts(tp, s, ppl), "role": ROLE.get(s["name"], "") if (s.get("who") or {}).get("type") == "pick" else "",
                       "turn": TURN.get((s.get("alt") or {}).get("label"))} for s in tp["steps"]],
            "now": _iso(now), "manage": is_admin(user, tp), "design": can_design(user, tp), "can_create": can_create(user, tp),
            "split": split_field(tp), "was": bool(db.one(f"SELECT 1 FROM wf_tickets WHERE tpl IN ({MERGED_IN}) LIMIT 1", (tp["code"],))),      # có phiếu cũ của quy trình đã gộp
            "all": can_report(user, tp), "sees": sees_all(user, tp),       # sees: số phiếu ở đây là của cả quy trình, không chỉ phiếu của mình
            "counts": {"open": len(op), "over": sum(c["over"] for c in op), "unassigned": sum(1 for c in op if not c["assignee"] and not c["hold"]),
                       "mine": sum(1 for c in op if c["todo"]), "alert": sum(1 for c in op if c["alert"]),
                       "done": sum(1 for c in out if c["status"] == "done"), "failed": sum(1 for c in out if c["status"] == "failed")}}


@router.get("/was")
def was(tpl: str, user=Depends(current_user)):
    """Phiếu của các quy trình cũ đã gộp vào quy trình này, chỉ những phiếu người xem được xem; mới nhất trước."""
    ppl, old, out = people(), {}, []
    for t in db.rows(f"SELECT * FROM wf_tickets WHERE tpl IN ({MERGED_IN}) ORDER BY id DESC", (tpl,)):
        if t["tpl"] not in old:
            old[t["tpl"]] = template(t["tpl"])
        tp = old[t["tpl"]]
        if visible(user, t, _cur(t, steps_of(_load(t), tp)), ppl, tp):
            out.append({**{k: t[k] for k in ("id", "code", "title", "customer_name", "status", "created", "closed")}, "tpl_name": tp["name"]})
    return {"tickets": out[:500], "n": len(out)}


def _brief(t, tp):
    """Nội dung ô nhập khi tạo phiếu, hiện ngắn trên thẻ như Base ("2 x Mặt nạ · Hàng lỗi")."""
    f = (t.get("_data") or {}).get("fields") or {}
    parts = (" ".join(str(f.get(x["key"]) or "").split()) for x in tp.get("fields") or [] if x.get("key") != "new_code")
    return " · ".join(p for p in parts if p)[:160]


@router.get("/report")
def report(tpl: str = "xld", days: int = 30, user=Depends(current_user)):
    """Báo cáo một quy trình (như mục Báo cáo của Base): từng bước (đang ở bước, quá hạn, thời gian xử lý trung bình, phiếu chờ
    lâu nhất), người đang giữ phiếu, kết quả và lý do thất bại trong N ngày. Giờ làm việc; chỉ tính phiếu người xem được xem.
    avg_done: trung bình thời gian hoàn thành của avg_done_n phiếu có lịch sử đầy đủ; avg_done_missing phiếu xong bị loại vì thiếu lịch sử."""
    tp = template(tpl)
    if not tp:
        raise HTTPException(404, "Không có quy trình này")
    if user.get("wf_strict") and not can_report(user, tp):      # cách cũ: ai cũng gọi được, số liệu chỉ gồm phiếu của mình
        raise HTTPException(403, "Bạn chưa được phân quyền xem báo cáo của quy trình này")
    days = max(1, min(int(days or 30), 365))
    now, hol, ppl, names = _now(), _holidays(), people(), _names()
    since = _iso(now - timedelta(days=days))
    steps = tp["steps"]
    rows = []
    for t in db.rows("SELECT * FROM wf_tickets WHERE tpl=? AND (status='open' OR closed>=? OR created>=?)", (tpl, since, since)):
        if visible(user, t, _cur(_load(t), steps_of(t, tp)), ppl, tp):
            rows.append(t)
    logs, ids = {}, [t["id"] for t in rows]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for x in db.rows(f"SELECT * FROM wf_log WHERE ticket_id IN ({','.join('?' * len(part))}) ORDER BY id", part):
            logs.setdefault(x["ticket_id"], []).append(x)
    S = [{"name": s["name"], "hours": s.get("hours"), "open": 0, "over": 0, "sum": 0, "done_n": 0, "max_wait": None} for s in steps]
    P, fails, done_min, lack = {}, {}, [], 0
    tot = {"open": 0, "over": 0, "created": 0, "done": 0, "failed": 0}
    for t in rows:
        cols = _cols(steps_of(t, tp), steps)                                         # ghép theo ID bước: phiếu bản cũ, phiếu chỉ đi một phần các bước
        sp = _spent(logs.get(t["id"], []), len(cols), t, now, hol)
        for i, m in enumerate(sp):
            if m is not None and cols[i] >= 0 and not (t["status"] == "open" and i == t["step"]):    # bước đã làm xong: thời gian xử lý
                S[cols[i]]["sum"] += m
                S[cols[i]]["done_n"] += 1
        tot["created"] += (t.get("created") or "") >= since
        if t["status"] == "open":
            over = bool(t.get("due") and _dt(t["due"]) < now)
            tot["open"] += 1
            tot["over"] += over
            if 0 <= t["step"] < len(cols) and cols[t["step"]] >= 0:
                s, w = S[cols[t["step"]]], sp[t["step"]]
                s["open"] += 1
                s["over"] += over
                if w is not None and (not s["max_wait"] or w > s["max_wait"]["min"]):
                    s["max_wait"] = {"min": w, "code": t["code"], "id": t["id"]}
            who = t.get("assignee") or ""
            p = P.setdefault(who, {"user": who, "name": names.get(who, who) if who else "(Chưa ai nhận)", "open": 0, "over": 0})
            p["open"] += 1
            p["over"] += over
        elif (t.get("closed") or "") >= since:
            tot["done" if t["status"] == "done" else "failed"] += 1
            if t["status"] == "done":
                m = _done_minutes(logs.get(t["id"], []), t, tp, hol)
                if m is None:
                    lack += 1
                else:
                    done_min.append(m)
            elif t.get("fail_reason"):
                k = " ".join(t["fail_reason"].split())[:80]
                fails[k] = fails.get(k, 0) + 1
    for s in S:
        s["avg"] = round(s["sum"] / s["done_n"]) if s["done_n"] else None
        del s["sum"]
    return {"tpl": {"code": tp["code"], "name": tp["name"]}, "days": days,
            "totals": {**tot, "avg_done": round(sum(done_min) / len(done_min)) if done_min else None,
                       "avg_done_n": len(done_min), "avg_done_missing": lack},
            "steps": S, "people": sorted(P.values(), key=lambda p: (-p["over"], -p["open"])),
            "fails": sorted(({"reason": k, "n": v} for k, v in fails.items()), key=lambda x: -x["n"])[:8]}


@router.post("/bulk")
def bulk(body: dict, request: Request, user=Depends(current_user)):
    """Chuyển bước / duyệt hoặc giao việc nhiều phiếu một lần (như Tác vụ hàng loạt của Base). Mỗi phiếu kiểm như làm từng phiếu
    (phiên bản, quyền, ảnh bắt buộc, xác nhận, chọn người bước sau…), ghi riêng từng phiếu; phiếu nào chưa được thì trả lý do, các phiếu khác vẫn chạy."""
    act = body.get("action")
    ids = list(dict.fromkeys(int(i) for i in (body.get("ids") or [])[:200] if str(i).isdigit()))
    revs = body.get("revs") if isinstance(body.get("revs"), dict) else {}      # {mã số phiếu: phiên bản đang thấy trên bảng}
    if act not in ("next", "assign") or not ids:
        raise HTTPException(400, "Chọn phiếu và thao tác")
    if act == "assign" and not body.get("assignee"):
        raise HTTPException(400, "Chọn người nhận")
    ok, errors, notify = 0, [], set()
    for tid in ids:
        request.state.live, rev = None, revs.get(str(tid))
        try:
            if act == "next":
                move(tid, {"to": "next", "rev": rev, "note": (body.get("note") or "").strip(), "checked": bool(body.get("checked"))}, request, user)
            else:
                assign(tid, {"assignee": body["assignee"], "rev": rev}, request, user)
            ok += 1
            lv = getattr(request.state, "live", None) or {}
            notify.update(lv.get("notify") or [])
            if lv.get("target"):
                notify.add(lv["target"])
        except HTTPException as e:
            r = db.one("SELECT code FROM wf_tickets WHERE id=?", (tid,))
            errors.append({"id": tid, "code": r["code"] if r else f"#{tid}", "error": e.detail})
    notify.discard(user["username"])
    request.state.live = {"text": f"{user.get('display_name') or user['username']} {'chuyển' if act == 'next' else 'giao'} {ok} phiếu",
                          "notify": sorted(notify)} if ok else None
    return {"ok": ok, "errors": errors}


@router.get("/my")
def my(kind: str = "todo", days: int = 30, user=Depends(current_user)):
    """Danh sách gộp mọi quy trình: todo = việc của tôi (đang chờ tôi xử lý), created = phiếu tôi tạo (đang chạy + đóng gần đây)."""
    tps = {t["code"]: t for t in templates()}
    if kind == "created":                        # phiếu đã xong của quy trình đã gộp (đang ẩn) vẫn là phiếu mình tạo
        tps.update(_merged_hidden())
    now, hol, ppl, names, me = _now(), _holidays(), people(), _names(), user["username"]
    if kind == "created":
        since = _iso(now - timedelta(days=max(1, min(days, 180))))
        rows = db.rows("SELECT * FROM wf_tickets WHERE created_by=? AND (status='open' OR closed>=?) ORDER BY id DESC LIMIT 500", (me, since))
    else:
        rows = db.rows("SELECT * FROM wf_tickets WHERE status='open'")
    out, fc = [], _file_counts()
    for t in rows:
        tp = tps.get(t["tpl"])
        if not tp:
            continue
        steps = steps_of(_load(t), tp)
        st = _cur(t, steps)
        if kind != "created" and not is_todo(user, t, st, ppl):
            continue
        c = _card(t, st, user, names, ppl, now, hol, fc, tp)
        c.update(tpl=tp["code"], tpl_name=tp["name"], step_name=st["name"] if st else "", steps_n=len(steps),
                 approve=bool(st) and (st.get("mode") == "approve" or waiting(t, st)))
        out.append(c)
    out.sort(key=lambda c: (c["status"] != "open", not c["over"], c["due"] is None, c["due"] or "", -c["id"]))
    return {"kind": kind, "tickets": out}


@router.get("/count")
def count(user=Depends(current_user)):
    """Số trên menu trái: phiếu đang chờ chính mình xử lý (như "Việc của tôi"), ý kinh nghiệm chờ mình xét; và mục con nào được hiện."""
    L = templates()
    tps, ppl, n = {t["code"]: t for t in L}, people(), 0
    for t in db.rows("SELECT * FROM wf_tickets WHERE status='open'"):
        tp = tps.get(t["tpl"])
        if tp and is_todo(user, t, _cur(t, steps_of(_load(t), tp)), ppl):
            n += 1
    return {"todo": n, **nav(user, L)}


@router.get("/tickets/{tid}")
def ticket(tid: int, user=Depends(current_user)):
    t = _ticket(tid)
    tp = template(t["tpl"])
    steps = steps_of(t, tp)
    st = _cur(t, steps)
    ppl = people()
    if not visible(user, t, st, ppl, tp):
        raise HTTPException(403, "Bạn không có quyền xem phiếu này")
    names, now, hol, me = _names(), _now(), _holidays(), user["username"]
    fc = _file_counts(tid)
    c = _card(t, st, user, names, ppl, now, hol, fc, tp)
    log = db.rows("SELECT * FROM wf_log WHERE ticket_id=? ORDER BY id", (tid,))
    for x in log:
        x["who_name"] = names.get(x["who"] or "", x["who"])
    lines, inv, order = [], None, None
    cols = """code, purchase_date, created_date, total, total_payment, status, status_value, sold_by_name, branch_name, description,
              customer_id, customer_code, customer_name, delivery_receiver, delivery_phone, delivery_address,
              delivery_partner, delivery_weight, delivery_code, delivery_status_value"""
    if t.get("invoice_code"):
        inv = db.one(f"SELECT id, discount, order_code, using_cod, {cols} FROM invoices WHERE code=?", (t["invoice_code"],))
        if inv:
            lines = db.rows("""SELECT product_code, product_name, quantity, price, discount, sub_total FROM invoice_details
                               WHERE invoice_id=? ORDER BY line""", (inv["id"],))
            for ln in lines:                     # đơn giá xuất = đơn giá − giảm giá mỗi sản phẩm (KiotViet)
                ln["unit_out"] = (ln["price"] or 0) - (ln["discount"] or 0)
    if t.get("doc_type") == "order" and (t.get("doc_id") or t.get("doc_code")):
        order = c["order"] = db.one(f"SELECT {cols} FROM orders WHERE id=?", (t["doc_id"],)) if t.get("doc_id") else \
            db.one(f"SELECT {cols} FROM orders WHERE UPPER(code)=?", (t["doc_code"].upper(),))
    elif inv and inv.get("order_code"):         # phiếu theo hoá đơn (như Base): hoá đơn xuất từ đơn đặt nào
        order = c["order"] = db.one(f"SELECT {cols} FROM orders WHERE code=?", (inv["order_code"],))
    c["doc"] = _doc_view(inv, order, lines)
    rets = c["kv_returns"] = _returns_of(t, inv) if t["tpl"] == "hoankho" else []
    c["related"] = _related(t, user, ppl)
    files = db.rows("SELECT * FROM wf_files WHERE ticket_id=? AND removed IS NULL ORDER BY id", (tid,))
    from . import lessons_review          # nạp ở đây vì lessons_review dùng lại workflow
    c["tips"] = lessons_review.for_step(t["tpl"], st) if st else []        # lưu ý đã duyệt cho bước đang làm
    c["tip_src"] = lessons_review.tip_src(user, t["tpl"], st) if c["tips"] else []     # số bài nguồn, chỉ cho người quản lý được bài đó
    mgr = is_admin(user, tp)
    sb = (t["_data"].get("sent") or {}).get(str(t["step"])) if c["waiting"] else None
    c.update(fields_def=tp.get("fields") or [], fields=t["_data"].get("fields") or {}, kind=_kind(t))
    c.update(steps=with_guide(steps, tp), tver=t["tver"], log=log, lines=lines, tpl_name=tp["name"], who_done={k: names.get(v, v) for k, v in (t["_data"].get("who") or {}).items()},
             pool=[{"username": u, "name": names.get(u, u)} for u in (pool(t, st, ppl) if st else [])],
             approvers=[names.get(u, u) for u in approvers(st, ppl, t)] if st and st.get("mode") == "review" else [],
             sent_by=names.get(sb, sb) if sb else None,
             manage=mgr, lead=bool(st) and _lead_of(user, st, t), created_by=t.get("created_by"), tpl=t["tpl"],
             files=[{"id": f["id"], "step": f["step"], "label": f["label"], "name": f["name"], "mime": f["mime"],
                     "url": f"/api/files/{f['file_id']}", "by_name": names.get(f["by"], f["by"]), "at": f["at"],
                     "can_del": mgr or (t["status"] == "open" and f["step"] == t["step"] and f["by"] == me)} for f in files],
             can_upload=_can_upload(user, t, st, ppl),
             sale_of=_sale_of(user, t), forwards=_forwards(user, t, inv),
             can_print=t["tpl"] == HOLD_DST and not _held(t) and (mgr or (user.get("dept") or "").upper() == "KHO"),
             missing=_missing(t, tp), spent=_spent(log, len(steps), t, now, hol),
             checks=_checks(t, inv, order, rets), photos=_photos(t, steps, fc),
             can_clear=bool(t.get("alert")) and (mgr or c["act"]))
    return c


def _doc_view(inv, order, lines):
    """Khối thông tin chứng từ như hoá đơn KiotViet: khách, SĐT, kho, người bán, thời điểm, địa chỉ, ghi chú, tổng tiền.
    Ưu tiên hoá đơn; chưa có hoá đơn thì lấy đơn đặt hàng. SĐT / địa chỉ lấy theo thông tin giao hàng, thiếu thì lấy của khách."""
    d = inv or order
    if not d:
        return None
    cust = db.one("SELECT contact_number, address, ward_name, location_name FROM customers WHERE id=?", (d.get("customer_id"),)) \
        if d.get("customer_id") else None
    cust = cust or {}
    caddr = ", ".join(x for x in (cust.get("address"), cust.get("ward_name"), cust.get("location_name")) if x)
    notes = []
    for x in (order, inv):                       # ghi chú trên KiotViet (khung giờ nhận, yêu cầu giao…), không lặp lại
        s = ((x or {}).get("description") or "").strip()
        if s and s not in notes:
            notes.append(s)
    goods = sum(ln["sub_total"] or 0 for ln in lines) if lines else None
    partner = d.get("delivery_partner")
    ship = None
    if partner or d.get("delivery_code") or (inv or {}).get("using_cod"):
        # COD = khách cần trả − khách đã trả (như script Base); chỉ có khi đơn giao qua đối tác / có thu hộ
        ship = {"partner": partner, "code": d.get("delivery_code"), "weight": d.get("delivery_weight"),
                "status": d.get("delivery_status_value"),
                "cod": max(0, (d.get("total") or 0) - (d.get("total_payment") or 0)),
                "viettel": bool(re.search(r"viettel", partner or "", re.I))}
    redo = re.match(r"^(.+)\.\d+$", inv["code"] or "") if inv else None      # hoá đơn làm lại: HD023452.01
    return {"kind": "invoice" if inv else "order", "code": d["code"], "status": d.get("status_value"),
            "ship": ship, "redo_of": redo.group(1) if redo else None,
            "customer": d.get("customer_name"), "customer_code": d.get("customer_code"),
            "phone": d.get("delivery_phone") or cust.get("contact_number"), "receiver": d.get("delivery_receiver"),
            "branch": d.get("branch_name"), "seller": d.get("sold_by_name"), "at": d.get("created_date") or d.get("purchase_date"),
            "address": d.get("delivery_address") or caddr or None, "notes": notes,
            "qty": sum(ln["quantity"] or 0 for ln in lines) if lines else None, "goods": goods,
            "discount": (inv or {}).get("discount") or 0, "total": d.get("total"), "paid": d.get("total_payment")}


_MOVES = ("next", "approve", "back", "reopen", "invoice", "alt")


def _spent(log, n, t, now, hol):
    """Phút làm việc phiếu đã nằm ở từng bước (cộng dồn các lần vào bước; bước đang làm tính đến bây giờ).
    Theo dõi quá hạn từng bước độc lập với tổng thời gian của phiếu."""
    out, cur, since = [None] * n, None, None

    def add(until):
        if cur is not None and since and 0 <= cur < n:
            out[cur] = (out[cur] or 0) + work_minutes(since, until, hol)

    for x in log:
        at, a, to = _when(x["at"]), x["action"], x["to_step"]
        if not at:                               # một dòng ghi sai giờ không được làm hỏng cả báo cáo
            continue
        if a == "create":
            cur, since = to or 0, at
            continue
        if a == "hold":                          # tạm dừng (đơn đang xin huỷ): không tính giờ đến khi chạy tiếp
            add(at)
            since = None
            continue
        if a == "resume":
            since = since or (at if cur is not None else None)
            continue
        closing = to is None and a in ("done", "approve", "fail")
        moving = to is not None and to != cur and a in _MOVES
        if closing or moving:
            add(at)
        if closing:
            cur, since = None, None
        elif moving:
            cur, since = to, at
    if t["status"] == "open":
        add(now)
    return out


def _done_minutes(log, t, tp, hol):
    """Tổng phút làm việc của một phiếu đã hoàn thành, theo đúng phiên bản quy trình của phiếu. None = lịch sử thiếu hoặc không khớp
    nên không dùng để tính trung bình; 0 là số thật (làm xong ngay hoặc ngoài giờ làm việc).
    Khớp nghĩa là: có dòng tạo phiếu, mỗi lần chuyển đi tiếp đúng từ bước đang đứng, thời gian không lùi, kết thúc ở bước cuối
    đúng lúc phiếu đóng. Cách cộng giờ (tạm dừng, trả bước, mở lại) dùng chung _spent."""
    steps = tp["vers"].get(str(t["tver"])) or (tp["steps"] if t["tver"] == tp["ver"] else None)
    if not steps:
        return None                              # không còn bản quy trình lúc phiếu chạy
    steps = path_of(steps, _kind(t))
    n, cur, made, done, held, last = len(steps), None, False, False, False, None
    for x in log:
        a, frm, to = x["action"], x["from_step"], x["to_step"]
        path = a == "create" or a in _MOVES or to is None and a in ("done", "fail")
        if not path and a not in ("hold", "resume"):
            continue
        at = _when(x["at"])
        if not at or last and at < last:
            return None
        last = at
        if not path:
            held = a == "hold"
            continue
        if a == "create":
            ok, made, cur = not made, True, to or 0
        elif a == "reopen":
            ok, cur, done = made and cur is None, to, False
        elif cur is None or frm != cur or held and a in ("next", "approve", "done") and x["who"] != "kiotviet":
            return None
        elif to is None:                         # đóng phiếu: hoàn thành thì phải đang ở bước cuối
            ok, done, cur = a in ("done", "approve", "fail") and (a == "fail" or cur == n - 1), a != "fail", None
        else:
            ok, cur = True, to
        if not ok or cur is not None and not 0 <= cur < n:
            return None
    end = _when(t.get("closed"))
    if not done or cur is not None or not end or abs((end - last).total_seconds()) > 300:
        return None
    return sum(m or 0 for m in _spent(log, n, t, None, hol))


def _when(s):
    """Thời điểm trong lịch sử; ghi sai định dạng thì None."""
    try:
        return _dt(s)
    except (TypeError, ValueError):
        return None


def _checks(t, inv, order, rets=()):
    """Đối chiếu KiotViet cho điều không hiện chỗ khác trên phiếu: Huỷ đơn (đã huỷ, đơn làm lại), Hoàn kho (phiếu trả hàng).
    Xử lý đơn không cần: hoá đơn bị huỷ / đổi tiền sau khi đóng hàng đã có cảnh báo "Cần kiểm tra", giao hàng và thanh toán
    nằm trong khối hoá đơn (trạng thái giao hàng KiotViet chỉ để tham khảo, không cập nhật khi đặt ship ngoài KiotViet).
    ok = None: chưa tới bước."""
    if t["tpl"] == "huydon":
        return _cancel_checks(t, inv, order)
    if t["tpl"] == "hoankho":
        return [{"label": "Phiếu trả hàng KiotViet", "ok": True if rets else (None if t["status"] == "open" and t["step"] < 3 else False),
                 "note": " · ".join(f"{r['code']}: {r['qty']:g} SP, {_money(r['total'])}" for r in rets)
                 or "Chưa thấy phiếu trả hàng của hoá đơn / khách này trên KiotViet"}]
    return []


def _photos(t, steps, fc):
    """Ảnh bắt buộc của các bước đã tới (hoặc đã có ảnh): số đã tải / số cần (fc = _file_counts của phiếu)."""
    n = lambda i: fc.get((t["id"], i), 0)
    return [{"step": i, "label": (s.get("files") or {}).get("label") or "Ảnh / chứng từ", "min": int(s["files"]["min"]), "n": n(i)}
            for i, s in enumerate(steps) if (s.get("files") or {}).get("min") and (i <= t["step"] or n(i))]


def _base(code):
    """Mã gốc của chứng từ (bỏ đuôi hoá đơn làm lại .01 / .02)."""
    return (code or "").strip().upper().split(".")[0]


def _keys(t):
    return {_base(t.get("doc_code")), _base(t.get("invoice_code"))} - {""}


HOLD_SRC, HOLD_DST = "huydon", "xld"      # phiếu Huỷ đơn đang chạy tạm dừng phiếu Xử lý đơn cùng đơn


def _sync_holds(con, tpl=None):
    """Phiếu Xử lý đơn của đơn đang có phiếu Huỷ đơn chạy (chưa qua bước Sale làm lại đơn): tạm dừng — không là việc của ai,
    không có hạn. Hết phiếu Huỷ đơn (bị từ chối, hoặc Sale đã làm lại đơn): chạy tiếp, hạn bước tính lại từ lúc này.
    tpl: quy trình của phiếu vừa đổi — chỉ Huỷ đơn / Xử lý đơn mới cần tính lại."""
    _sync_merged(con)
    if tpl and tpl not in (HOLD_SRC, HOLD_DST):
        return
    src, req = template(HOLD_SRC), {}
    for r in con.execute("SELECT * FROM wf_tickets WHERE tpl=? AND status='open'", (HOLD_SRC,)).fetchall():
        r = _load(dict(r))
        steps = steps_of(r, src) if src else []
        end = next((i for i, x in enumerate(steps) if x.get("hold_end")), len(steps))
        if r["step"] <= end:
            for k in _keys(r):
                req.setdefault(k, r["code"])
    dst, hol, now = None, None, _now()
    for r in con.execute("""SELECT id, doc_code, invoice_code, due, json_extract(data,'$.hold') hold FROM wf_tickets
                            WHERE tpl=? AND status='open'""", (HOLD_DST,)).fetchall():
        r = dict(r)
        cur, new = r["hold"], next((req[k] for k in sorted(_keys(r)) if k in req), None)
        if cur == new and not (new and r["due"]):     # không đổi (phiếu đang dừng mà có hạn: vừa bị chuyển bước → bỏ hạn)
            continue
        t = _load(dict(con.execute("SELECT * FROM wf_tickets WHERE id=?", (r["id"],)).fetchone()))
        if new:
            t["_data"]["hold"], t["due"] = new, None
        else:
            t["_data"].pop("hold", None)
            dst = dst or template(HOLD_DST)
            hol = hol if hol is not None else _holidays()
            _restart_clock(t, steps_of(t, dst)[t["step"]], hol, now)
        _save(con, t)
        if cur != new:
            _log(con, t["id"], "kiotviet", "hold" if new else "resume", t["step"], t["step"],
                 f"Tạm dừng: {new} đang xin huỷ đơn này" if new else
                 f"Tiếp tục: {cur} đã xử lý xong phần huỷ / làm lại đơn — hạn bước tính lại từ lúc này")


def _held(t):
    return bool((t.get("_data") or {}).get("hold"))


def _same_doc(t, where, args, tail=""):
    """Phiếu cùng chứng từ KiotViet với phiếu t (cùng mã gốc, kể cả hoá đơn làm lại .01) thoả điều kiện where."""
    keys = _keys(t)
    if not keys:
        return []
    cond = " OR ".join("UPPER(doc_code) LIKE ? OR UPPER(invoice_code) LIKE ?" for _ in keys)
    rows = db.rows(f"SELECT * FROM wf_tickets WHERE {where} AND ({cond}){tail}", (*args, *[k + "%" for k in keys for _ in (0, 1)]))
    return [r for r in rows if _keys(r) & keys]


def _related(t, user, ppl):
    """Phiếu ở quy trình khác cùng chứng từ KiotViet (VD Xử lý đơn ↔ Huỷ đơn ↔ Hoàn hàng), chỉ những phiếu người xem được xem."""
    out, tps = [], {**{x["code"]: x for x in templates()}, **_merged_hidden()}
    for r in _same_doc(t, "id!=?", (t["id"],), " ORDER BY id DESC LIMIT 20"):
        tp = tps.get(r["tpl"])
        if not tp:
            continue
        st = _cur(_load(r), steps_of(r, tp))
        if visible(user, r, st, ppl, tp):
            out.append({"id": r["id"], "code": r["code"], "tpl": r["tpl"], "tpl_name": tp["name"], "status": r["status"],
                        "step_name": st["name"] if st else ""})
    return out


def _open_for(tpl, t):
    """Đã có phiếu đang chạy ở quy trình tpl cho cùng chứng từ với phiếu t chưa."""
    return bool(_same_doc(t, "tpl=? AND status='open'", (tpl,)))


def _shipped(t, inv):
    """Đơn đã tới tay khách: phiếu đã tới (hoặc qua) bước Sale xác nhận khách nhận hàng, đã xong, hoặc KiotViet báo giao thành công."""
    conf = [i for i, s in enumerate(steps_of(t)) if i > 0 and (s.get("who") or {}).get("type") == "sale"]
    return t["status"] == "done" or bool(conf) and t["status"] == "open" and t["step"] >= conf[0] or \
        "thành công" in ((inv or {}).get("delivery_status_value") or "").lower()


def _can_close(user, t, st, ppl=None, tp=None):
    """Đóng phiếu (thất bại / huỷ). Xử lý đơn: chỉ quản trị quy trình và trưởng phòng / quản trị của bước đang làm —
    Sale muốn dừng đơn thì "Xin huỷ đơn này". Quy trình khác: ai đang làm bước được đóng."""
    if t["tpl"] == HOLD_DST:
        return t["status"] == "open" and (_admin_of(user, t, tp) or bool(st) and _lead_of(user, st, t))
    return bool(st) and can_act(user, t, st, ppl, tp)


def _forwards(user, t, inv=None):
    """Phiếu Xử lý đơn: được tạo tiếp phiếu nào cho đơn này — máy chủ quyết định theo vai và dữ liệu KiotViet, giao diện chỉ hiện nút.
    Sale của đơn / quản trị quy trình. Huỷ đơn: đơn chưa giao, hoá đơn chưa huỷ trên KiotViet. Hoàn hàng: đơn đã giao.
    Đã có phiếu đang chạy cho đơn thì thôi. inv: hoá đơn KiotViet của phiếu (dòng bảng invoices)."""
    if t["tpl"] != HOLD_DST or t["status"] == "failed" or not (_sale_of(user, t) or _admin_of(user, t)):
        return []
    sent = _shipped(t, inv)
    want = [(HOLD_SRC, t["status"] == "open" and not sent and not (inv and _cancelled(inv, "invoice"))), ("hoankho", sent)]
    out = []
    for code, ok in want:
        tp = template(code) if ok else None
        if tp and tp["active"] == 1 and can_create(user, tp) and not _open_for(code, t):
            out.append(code)
    return out


def _forward_gate(user, tp, xld, what):
    """Huỷ đơn / Hoàn hàng tạo từ (hoặc cho) một phiếu Xử lý đơn: theo cùng quy tắc với nút trong phiếu (_forwards)."""
    if tp["code"] not in (HOLD_SRC, "hoankho"):
        return
    inv = db.one("SELECT * FROM invoices WHERE code=?", (xld["invoice_code"],)) if xld.get("invoice_code") else None
    if tp["code"] not in _forwards(user, xld, inv):
        raise HTTPException(400, f"Không tạo được phiếu {tp['name']} cho {what} lúc này — chỉ Sale của đơn / quản trị; "
                                 "xin huỷ khi đơn chưa giao, hoàn hàng khi đã giao; không trùng phiếu đang chạy")


def _redo_invoice(code, con=None):
    """Hoá đơn làm lại còn hiệu lực của một hoá đơn (HD001 → HD001.01, HD001.02…), mới nhất trước."""
    q = """SELECT code, total, status, status_value FROM invoices WHERE code LIKE ? AND UPPER(code)!=UPPER(?)
           AND COALESCE(status,0)!=2 ORDER BY purchase_date DESC, code DESC"""
    return _first_live(q, (_base(code) + ".%", code), con)


def _first_live(q, args, con=None):
    """Hoá đơn đầu tiên (theo q) chưa huỷ; đọc bằng con nếu đang trong giao dịch."""
    rows = [dict(r) for r in con.execute(q, args).fetchall()] if con else db.rows(q, args)
    return next((r for r in rows if not _cancelled(r, "invoice")), None)


def _cancel_checks(t, inv, order):
    """Huỷ đơn: chứng từ đã huỷ trên KiotViet chưa (bước BGĐ xử lý trở đi), có hoá đơn làm lại chưa."""
    doc, kind = (inv, "invoice") if inv else (order, "order")
    if not doc:
        return [{"label": "Chứng từ KiotViet", "ok": False,
                 "note": "Chưa gắn hoá đơn / đơn đặt — nhập mã khi tạo phiếu" if not t.get("doc_code") else
                 f"Chưa thấy {t['doc_code']} trong dữ liệu đã đồng bộ"}]
    gone = _cancelled(doc, kind)
    out = [{"label": "Đã huỷ trên KiotViet", "ok": True if gone else (None if t["status"] == "open" and t["step"] <= 1 else False),   # đỏ khi đã qua bước BGĐ
            "note": f"{doc['code']} · {doc.get('status_value') or ''}".strip(" ·")}]
    if kind == "invoice":
        rep = _redo_invoice(doc["code"])
        out.append({"label": "Đơn làm lại", "ok": True if rep else None,
                    "note": f"{rep['code']} · {_money(rep['total'])}" if rep else "Chưa có hoá đơn làm lại (.01 / .02)"})
    return out


def _returns_of(t, inv):
    """Phiếu trả hàng KiotViet của phiếu Hoàn hàng về kho: theo hoá đơn của phiếu; không có hoá đơn thì theo khách,
    từ ngày tạo phiếu. Bỏ phiếu trả đã huỷ."""
    if inv:
        rows = db.rows("SELECT * FROM returns WHERE invoice_id=? ORDER BY return_date DESC", (inv["id"],))
    elif t.get("customer_id"):
        rows = db.rows("SELECT * FROM returns WHERE customer_id=? AND return_date>=? ORDER BY return_date DESC",
                       (t["customer_id"], (t.get("created") or "")[:10]))
    else:
        return []
    out = []
    for r in rows:
        if _cancelled(r, "invoice"):
            continue
        lines = db.rows("SELECT product_code, product_name, quantity FROM return_details WHERE return_id=? ORDER BY line", (r["id"],))
        out.append({"code": r["code"], "date": r["return_date"], "total": r["total"], "status": r["status_value"],
                    "qty": sum(ln["quantity"] or 0 for ln in lines), "lines": lines})
    return out


def _items_text(invoice_code):
    """Danh sách hàng của hoá đơn KiotViet dạng "SL x Tên hàng" mỗi dòng (tự điền ô "Tên sản phẩm + số lượng")."""
    if not invoice_code:
        return ""
    rows = db.rows("""SELECT d.quantity q, d.product_name n FROM invoice_details d JOIN invoices i ON i.id=d.invoice_id
                      WHERE i.code=? ORDER BY d.line""", (invoice_code,))
    return "\n".join(f"{(r['q'] or 0):g} x {r['n'] or ''}".strip() for r in rows)


def _field_vals(tp, given, old=None, invoice_code=None):
    """Giá trị ô nhập của phiếu theo cài đặt quy trình: cắt độ dài, tự điền danh sách hàng, bắt buộc phải có."""
    given = given if isinstance(given, dict) else {}
    out = dict(old or {})
    for f in tp.get("fields") or []:
        k = f["key"]
        if k in given or k not in out:
            v = str(given.get(k) or "").strip()[:2000 if f.get("type") == "textarea" else 200]
            if not v and k == "items":
                v = _items_text(invoice_code)
            out[k] = v if v == (old or {}).get(k) else _typed(f, v)       # giá trị cũ giữ nguyên, kể cả khi kiểu ô đã đổi
        if f.get("req") and not out.get(k):
            raise HTTPException(400, f"{'Chọn' if f.get('type') == 'choice' else 'Nhập'} {f['label']}")
    return {k: v for k, v in out.items() if v}


def _typed(f, v):
    """Kiểm và viết lại giá trị theo kiểu ô: lựa chọn có trong danh sách, số tiền 1.500.000, ngày 28/12/2026."""
    typ, lb = f.get("type"), f["label"]
    if not v:
        return v
    if typ == "choice":
        hit = next((o["name"] for o in f.get("opts") or [] if v in (o["name"], o["id"])), None)
        if not hit:
            raise HTTPException(400, f"{lb}: chọn một mục có trong danh sách")
        return hit
    if typ == "money":
        x = re.sub(r"\s|đ|vnđ|vnd", "", v.lower())
        if not re.fullmatch(r"\d{1,15}|\d{1,3}([.,]\d{3}){1,4}", x):
            raise HTTPException(400, f"{lb}: chỉ nhập chữ số, ví dụ 1.500.000")
        return f"{int(re.sub(r'[.,]', '', x)):,}".replace(",", ".")
    if typ == "date":
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(v, fmt).strftime("%d/%m/%Y")
            except ValueError:
                pass
        raise HTTPException(400, f"{lb}: nhập ngày dạng ngày/tháng/năm, ví dụ 28/12/2026")
    return v


def _kind_of(tp, vals):
    """Loại phiếu (id lựa chọn của ô chia bước) theo các ô đã nhập; None = quy trình không chia bước."""
    f = split_field(tp)
    return next((o["id"] for o in f["opts"] if o["name"] == (vals or {}).get(f["key"])), None) if f else None


def _check_rev(t, body):
    """Phiên bản người dùng đang nhìn thấy phải là phiên bản hiện tại. Bắt buộc gửi kèm: thiếu thì không biết họ đang xem bản nào.
    Lúc ghi còn so lại lần nữa trong cơ sở dữ liệu (_update)."""
    v = body.get("rev")
    if isinstance(v, bool) or not re.fullmatch(r"\d{1,9}", str(v)):
        raise HTTPException(400, "Thiếu số phiên bản của phiếu — tải lại trang rồi làm lại")
    if int(v) != int(t.get("rev") or 0):
        raise HTTPException(409, CLASH)


def _invoice_exists(code):
    return db.one("SELECT code FROM invoices WHERE UPPER(code)=UPPER(?)", (code,))


def lesson_live(request, text, notify, area="ls"):
    """Báo ở chuông và đẩy ra thiết bị về Bài Học, kể cả người không vào được Quy trình. area: ls = mở Bài học của tôi, lsp = Bài gửi, lsr = Đề nghị quy trình."""
    if request is None:                                                # gọi thẳng hàm, không qua API
        return
    request.state.live = {"area": area, "text": text, "target": None, "notify": [n for n in notify if n]}


def _set_live(request, text, target=None, notify=None):
    off = {p["username"] for p in people() if not p["page"]}           # không vào được Quy trình thì không báo
    target, notify = None if target in off else target, [n for n in (notify or []) if n not in off]
    request.state.live = {"text": text, "target": target, "notify": [n for n in (notify or []) if n]}


def _turn(t, ppl=None, tp=None):
    """Những người cần biết phiếu đã đến lượt mình: người nhận việc, hoặc mọi người làm được bước khi chưa ai nhận."""
    if t["status"] != "open":
        return []
    st = steps_of(t, tp)[t["step"]]
    if waiting(t, st):
        return approvers(st, ppl, t)
    return [t["assignee"]] if t.get("assignee") else pool(t, st, ppl)


def _watchers(t, ppl=None, tp=None):
    """Người theo dõi bước đang làm của phiếu (cài trong từng bước): được báo khi phiếu vào bước."""
    if t["status"] != "open":
        return []
    w = steps_of(t, tp)[t["step"]].get("watchers")
    return [p["username"] for p in (people() if ppl is None else ppl) if _in(p, w)] if _any(w) else []


def _step_msg(t, name, turn, watch, me):
    """Báo phiếu sang bước mới: người làm "đến lượt bạn", người chỉ theo dõi bước thì "sang bước"."""
    to = [u for u in dict.fromkeys(turn + watch) if u and u != me]
    return (f"{t['code']}: sang bước {name}" if any(u not in turn for u in to)
            else f"{t['code']}: đến lượt bạn ở bước {name}"), to


@router.post("/tickets")
def create(body: dict, request: Request, user=Depends(current_user)):
    tp = template(body.get("tpl") or "xld")
    if not tp or tp["active"] != 1:
        raise HTTPException(404, "Không có quy trình này (hoặc quy trình đã ẩn)")
    if tp["cfg"].get("merged"):
        raise HTTPException(400, f"Quy trình này đã gộp vào {merged_into(tp)['name']}. Tạo phiếu mới ở đó")
    if tp["cfg"].get("off"):
        raise HTTPException(400, "Quy trình này đã ngừng dùng, chỉ làm nốt phiếu đang có")
    if not can_create(user, tp):
        raise HTTPException(403, f"Bạn không thuộc nhóm được tạo phiếu ở quy trình {tp['name']}")
    title = (body.get("title") or "").strip()
    code = (body.get("doc_code") or "").strip().upper()
    fields = {"title": title, "note": (body.get("note") or "").strip() or None, "sale": user.get("sale_name")}
    src = None
    if body.get("from_id"):                      # chuyển tiếp: tạo phiếu ở quy trình khác từ một phiếu đang có (cùng đơn / cùng nội dung)
        src = _ticket(int(body["from_id"]))
        if not can_see(user, src):
            raise HTTPException(403, "Bạn không có quyền xem phiếu gốc")
        if src["tpl"] == tp["code"]:
            raise HTTPException(400, "Chọn quy trình khác với quy trình của phiếu gốc")
        if src["tpl"] == HOLD_DST:
            _forward_gate(user, tp, src, "đơn này")
        code = code or (src.get("doc_code") or "").upper()
        if not code:
            fields.update({k: src.get(k) for k in ("customer_id", "customer_name", "sale", "amount")})
            fields["title"] = title or src["title"]
        fields["note"] = f"Chuyển tiếp từ {src['code']}" + (f": {fields['note']}" if fields["note"] else "")

    def no_dup():
        one = tp["code"] == HOLD_DST                  # Xử lý đơn: một đơn một phiếu; quy trình khác: chỉ không trùng phiếu đang chạy
        dup = code and db.one("SELECT code FROM wf_tickets WHERE tpl=? AND (UPPER(doc_code)=? OR UPPER(invoice_code)=?)"
                              + ("" if one else " AND status='open'"), (tp["code"], code, code))
        if dup:
            raise HTTPException(400, f"Chứng từ {code} đã có phiếu {dup['code']}" + ("" if one else " đang chạy"))

    if code:
        no_dup()
        if not src:                              # tạo tay theo mã đơn: cùng quy tắc với nút trong phiếu Xử lý đơn
            x = db.one("""SELECT * FROM wf_tickets WHERE tpl=? AND status!='failed' AND (UPPER(doc_code)=? OR UPPER(invoice_code)=?)
                          ORDER BY id DESC""", (HOLD_DST, code, code))
            if x:
                _forward_gate(user, tp, _load(x), code)
        o = db.one("SELECT * FROM orders WHERE UPPER(code)=?", (code,))
        inv = None if o else db.one("SELECT * FROM invoices WHERE UPPER(code)=?", (code,))
        doc = o or inv
        if doc:
            fields.update(_doc_fields(doc, "order" if o else "invoice"))
            if tp["code"] != HOLD_DST:           # nhiều phiếu (đã đóng) cùng chứng từ: không vướng UNIQUE(tpl, doc_type, doc_id)
                fields["doc_id"] = None
        else:
            raise HTTPException(400, f"Chưa thấy {code} trong dữ liệu KiotViet đã đồng bộ — kiểm tra lại mã hoặc bấm Đồng bộ rồi thử lại")
        if title:
            fields["title"] = title
    if not fields["title"]:
        raise HTTPException(400, "Nhập tên khách / nội dung phiếu hoặc mã đơn KiotViet")
    vals = _field_vals(tp, body.get("fields"), invoice_code=fields.get("invoice_code"))
    me, kind = user["username"], _kind_of(tp, vals)
    steps = path_of(tp["steps"], kind)
    with _tx() as con:
        no_dup()                                     # kiểm lại khi đã giữ khoá ghi: hai người cùng tạo cho một chứng từ
        tid, tcode = _insert(con, tp, fields, me, data={**({"fields": vals} if vals else {}), **({"kind": kind} if kind else {})})
        if src:
            _log(con, src["id"], me, "forward", src["step"], src["step"], f"{tcode} · {tp['name']}")
        t = _load(dict(con.execute("SELECT * FROM wf_tickets WHERE id=?", (tid,)).fetchone()))
        # bước 1 là người tạo nhập thông tin: tạo đủ ô bắt buộc = xong bước 1 (như Base). Huỷ đơn: Sale xem lại hoá đơn rồi tự gửi duyệt
        if tp["code"] != HOLD_SRC and _create_is_step1(tp, steps):
            t["_data"].setdefault("who", {})["0"] = me
            _enter(t, 1, steps)
            _save(con, t)
            _log(con, tid, me, "next", 0, 1, "Tạo phiếu đủ thông tin — tự chuyển bước")
        _sync_holds(con, tp["code"])
    t = _ticket(tid)
    first = steps[t["step"]]["name"] + ("" if t["step"] else " (phiếu mới)")
    msg, to = _step_msg(t, first, _turn(t, tp=tp), _watchers(t, tp=tp), me)
    _set_live(request, msg, None, to)
    return {"id": tid, "code": tcode}


def _missing(t, tp=None):
    """Ô nhập bắt buộc của phiếu còn trống (phiếu tạo trước khi quy trình có ô đó, hoặc bị xoá khi sửa thông tin chung)."""
    tp = tp or template(t["tpl"])
    f, free = ((t.get("_data") or {}).get(k) or {} for k in ("fields", "free"))      # free: ô thêm sau khi phiếu đã chạy (wf_merge), không đòi
    return [x["label"] for x in tp.get("fields") or [] if x.get("req") and x["key"] not in free and not str(f.get(x["key"]) or "").strip()
            and not (x["key"] == "items" and t.get("invoice_code"))]     # hàng: đã có hoá đơn thì xem trong hoá đơn


def _create_is_step1(tp, steps):
    """Bước 1 chỉ là người tạo nhập thông tin (đã có ô nhập khi tạo phiếu, không cần hoá đơn / ảnh bắt buộc / chọn người)."""
    s0 = steps[0] if steps else {}
    return len(steps) > 1 and bool(tp.get("fields")) and (s0.get("who") or {}).get("type") == "creator" and \
        s0.get("mode", "do") == "do" and not s0.get("need_invoice") and not s0.get("pick") and \
        not int((s0.get("files") or {}).get("min") or 0)


def _live_invoice(order_code, not_code="", con=None):
    """Hoá đơn mới nhất còn hiệu lực của một đơn đặt hàng (bỏ qua hoá đơn not_code)."""
    q = """SELECT code, total, status, status_value FROM invoices WHERE order_code=? AND code!=? AND COALESCE(status,0)!=2
           ORDER BY purchase_date DESC"""
    return _first_live(q, (order_code, not_code), con)


def _doc_fields(doc, kind):
    inv = _live_invoice(doc["code"]) if kind == "order" else doc
    return {"title": doc.get("customer_name") or doc.get("code"), "customer_id": doc.get("customer_id"),
            "customer_name": doc.get("customer_name"), "sale": doc.get("sold_by_name") or None, "amount": doc.get("total"),
            "doc_type": kind, "doc_id": doc.get("id"), "doc_code": doc.get("code"), "invoice_code": inv["code"] if inv else None}


def _files_still(tid, step, need):
    """Đếm lại ảnh bắt buộc khi đã giữ khoá ghi: ảnh có thể vừa bị gỡ sau lần đếm đầu."""
    if need and _file_counts(tid).get((tid, step), 0) < need:
        raise HTTPException(409, "Phiếu vừa được người khác cập nhật (gỡ ảnh bắt buộc) — tải lại để xem trạng thái mới nhất")


@router.post("/tickets/{tid}/move")
def move(tid: int, body: dict, request: Request, user=Depends(current_user)):
    """to = "next" (chuyển / duyệt), số bước nhỏ hơn bước hiện tại (trả lại, cần lý do) hoặc "fail" (thất bại / huỷ, cần lý do)."""
    t, steps, st = _open_ticket(tid, body)
    ppl = people()
    if not can_act(user, t, st, ppl):
        raise HTTPException(403, "Phiếu đang ở bước của người khác — bạn chưa được chuyển bước này")
    me, note = user["username"], (body.get("note") or "").strip()
    to, frm, data = body.get("to", "next"), t["step"], t["_data"]
    notify, sent, need = [], waiting(t, st), 0
    if to == "fail":
        if not _can_close(user, t, st):
            raise HTTPException(403, "Chỉ quản lý được đóng phiếu này — muốn dừng đơn, bấm \"Xin huỷ đơn này\"")
        if not note:
            raise HTTPException(400, "Nhập lý do thất bại / huỷ")
        t.update(status="failed", fail_reason=note, closed=_iso(_now()), due=None)
        action, msg = "fail", f"{t['code']}: thất bại / huỷ — {note}"
        notify = [t.get("created_by")]
    elif to == "alt":                            # kết quả khác của bước (VD giao chưa thành công): về bước đã cài, cần lý do
        alt = st.get("alt") or {}
        tgt = alt.get("to")
        if not alt or not isinstance(tgt, int) or not 0 <= tgt < frm:
            raise HTTPException(400, "Bước này không có lựa chọn đó")
        if not note:
            raise HTTPException(400, f"Nhập lý do ({alt['label']})")
        data.setdefault("who", {})[str(frm)] = me
        _enter(t, tgt, steps, ppl)
        note = f"{alt['label']}: {note}"
        action, msg = "alt", f"{t['code']}: {note} — về bước {steps[tgt]['name']}"
    elif to == "next" or (isinstance(to, int) and to == frm + 1):
        if _held(t):
            raise HTTPException(400, "Phiếu đang tạm dừng vì đơn đang xin huỷ — chờ duyệt xong phiếu huỷ rồi làm tiếp")
        miss = _missing(t)
        if miss:
            raise HTTPException(400, "Bổ sung ô bắt buộc trước khi chuyển bước: " + ", ".join(miss))
        fcfg = {} if sent else (st.get("files") or {})          # đã gửi duyệt: điều kiện đã kiểm khi người làm gửi
        skipped = ""
        if fcfg.get("min"):                      # ảnh / chứng từ bắt buộc: đếm riêng bước này (ảnh ở bước khác không tính)
            n = _file_counts(tid).get((tid, frm), 0)
            if n < int(fcfg["min"]):
                lb = fcfg.get("label") or "Ảnh / chứng từ"
                if not (body.get("skip_files") and _can_skip_files(user, t)):     # nhân viên: không có ngoại lệ
                    raise HTTPException(400, f"Cần tải lên ít nhất {fcfg['min']} file \"{lb}\" "
                                             f"ở bước này trước khi chuyển (hiện có {n})")
                skipped = f"Chuyển bước khi chưa đủ \"{lb}\" ({n}/{fcfg['min']} file)"
            else:
                need = int(fcfg["min"])
        if skipped:                              # ghi vào lịch sử phiếu để tra lại ai đã cho qua
            note = f"{skipped} — {note}" if note else skipped
        if st.get("need_invoice") and not t.get("invoice_code"):
            inv = (body.get("invoice_code") or "").strip().upper()
            if not inv:
                raise HTTPException(400, "Chưa có hoá đơn KiotViet cho đơn này — xuất hoá đơn trên KiotViet rồi bấm Đồng bộ, "
                                         "hoặc nhập mã hoá đơn")
            if not _invoice_exists(inv):
                raise HTTPException(400, f"Chưa thấy hoá đơn {inv} trong dữ liệu KiotViet đã đồng bộ")
            t["invoice_code"] = inv
        if st.get("check") and not body.get("checked") and not sent:
            raise HTTPException(400, f"Cần xác nhận: {st['check']}")
        nxt = steps[frm + 1] if frm + 1 < len(steps) else None
        if not sent and nxt and st.get("pick") and (nxt.get("who") or {}).get("type") == "pick":
            who = (body.get("assignee") or "").strip()
            if not who:
                raise HTTPException(400, f"Chọn người làm bước sau ({nxt['name']})")
            if who not in pool(t, nxt, ppl) and not _admin_of(user, t):
                raise HTTPException(400, "Người được chọn không thuộc danh sách người làm bước sau")
            data.setdefault("pick", {})[str(frm + 1)] = who
            data.get("who", {}).pop(str(frm + 1), None)
        if st.get("mode") == "review" and not sent:            # người làm xong: gửi người duyệt, phiếu vẫn ở bước này
            data.setdefault("who", {})[str(frm)] = me
            data.setdefault("sent", {})[str(frm)] = me
            with _tx() as con:
                _files_still(tid, frm, need)
                _save(con, t)
                _log(con, tid, me, "submit", frm, frm, note or None)
            _set_live(request, f"{t['code']}: chờ bạn duyệt bước {st['name']}", None, [u for u in approvers(st, ppl, t) if u != me])
            return {"ok": True, "status": t["status"], "step": t["step"], "assignee": t.get("assignee"), "waiting": True}
        if not sent:
            data.setdefault("who", {})[str(frm)] = me
        if frm + 1 >= len(steps):
            t.update(status="done", closed=_iso(_now()), due=None)
            action, msg = ("approve" if st.get("mode") == "approve" or sent else "done"), f"{t['code']}: hoàn thành"
            notify = [t.get("created_by")]
        else:
            _enter(t, frm + 1, steps, ppl)
            action = "approve" if st.get("mode") == "approve" or sent else "next"
            msg = None                            # báo người làm / người theo dõi bước mới (dưới)
        if sent:
            notify.append((data.get("sent") or {}).get(str(frm)))      # báo người làm: bước đã được duyệt
    elif sent and to == frm:                     # người duyệt trả lại cho người làm bước này, cần lý do
        if not note:
            raise HTTPException(400, "Nhập lý do chưa duyệt")
        doer = data["sent"].pop(str(frm))
        t["assignee"] = doer
        action, msg = "reject", f"{t['code']}: chưa duyệt bước {st['name']} — {note}"
    elif isinstance(to, int) and 0 <= to < frm:
        if not note:
            raise HTTPException(400, "Nhập lý do trả lại")
        _enter(t, to, steps, ppl)
        action, msg = "back", f"{t['code']}: bị trả lại bước {steps[to]['name']} — {note}"
    else:
        raise HTTPException(400, "Chỉ chuyển được sang bước kế tiếp hoặc trả lại bước trước")
    with _tx() as con:
        _files_still(tid, frm, need)
        _save(con, t)
        _log(con, tid, me, action, frm, t["step"] if t["status"] == "open" else None, note or None)
        _sync_holds(con, t["tpl"])
    turn = list(dict.fromkeys(n for n in notify + _turn(t, ppl) if n and n != me))
    if msg is None:
        msg, turn = _step_msg(t, steps[t["step"]]["name"], turn, _watchers(t, ppl), me)
    _set_live(request, msg, None, turn)
    out = {"ok": True, "status": t["status"], "step": t["step"], "assignee": t.get("assignee")}
    if t["status"] == "open" and t["step"] > frm:            # bước vừa tới có lưu ý và người bấm vẫn xem được phiếu: báo số lưu ý
        from . import lessons_review          # nạp ở đây vì lessons_review dùng lại workflow
        now_st = steps[t["step"]]
        n = len(lessons_review.for_step(t["tpl"], now_st)) if visible(user, t, now_st, ppl) else 0
        if n:
            out["next_tips"] = n
    return out


@router.post("/tickets/{tid}/assign")
def assign(tid: int, body: dict, request: Request, user=Depends(current_user)):
    """Nhận việc (assignee = chính mình, khi mình thuộc danh sách làm bước) hoặc giao cho người khác (quản lý / trưởng phòng)."""
    t, _, st = _open_ticket(tid, body)
    ppl = people()
    me, who = user["username"], _need(body, "Chọn người nhận", "assignee")
    pl = pool(t, st, ppl)
    self_claim = who == me and not t.get("assignee") and me in pl
    adm = _admin_of(user, t)
    if not self_claim and not (adm or _lead_of(user, st, t) or _picker_of(user, t, st)):
        raise HTTPException(403, "Chỉ quản trị quy trình hoặc quản trị / trưởng phòng của bước này được giao việc")
    if not self_claim and who not in pl and not adm:
        raise HTTPException(400, "Người được giao không thuộc danh sách làm bước này")
    if not any(p["username"] == who for p in ppl):
        raise HTTPException(400, "Tài khoản không còn hoạt động")
    old = t.get("assignee")
    t["assignee"] = who
    with _tx() as con:
        _save(con, t)
        _log(con, tid, me, "claim" if who == me else "assign", t["step"], t["step"], _names().get(who, who))
    _set_live(request, f"{t['code']}: giao cho bạn", who if who != me else None, [old] if old and old != who else None)
    return {"ok": True}


def _change_kind(t, tp, kind):
    """Đổi loại phiếu: chỉ khi mọi bước phiếu từng tới giống nhau ở hai loại, để ảnh, người làm và lịch sử không lệch bước."""
    a = [s.get("id") for s in steps_of(t, tp)]
    t["_data"]["kind"] = kind
    b = [s.get("id") for s in steps_of(t, tp)]
    top = db.one("SELECT MAX(MAX(COALESCE(from_step,0), COALESCE(to_step,0))) m FROM wf_log WHERE ticket_id=?", (t["id"],))["m"] or 0
    n = max(top, t["step"]) + 1
    if a != b and t["tver"] != tp["ver"] and not any(kind in (s.get("only") or []) for s in _ver_steps(t, tp)):
        raise HTTPException(400, f"Phiếu tạo trước khi có lựa chọn này ở {split_field(tp)['label']} nên không đổi sang được. Huỷ phiếu này rồi tạo phiếu mới")
    if a != b and (t["status"] != "open" or a[:n] != b[:n]):
        raise HTTPException(400, f"Phiếu đã đi qua bước riêng của loại cũ nên không đổi {split_field(tp)['label']} được. Huỷ phiếu này rồi tạo phiếu mới")


@router.post("/tickets/{tid}/edit")
def edit(tid: int, body: dict, user=Depends(current_user)):
    """Sửa thông tin chung: nội dung phiếu (và tên khách / tổng tiền với phiếu tạo tay). Người tạo phiếu hoặc quản lý quy trình.
    Phiếu lấy từ KiotViet giữ khách / tiền theo KiotViet (CRM chỉ đọc KiotViet)."""
    t = _ticket(tid)
    _check_rev(t, body)
    if not (t.get("created_by") == user["username"] or _admin_of(user, t)):
        raise HTTPException(403, "Chỉ người tạo phiếu hoặc quản lý quy trình được sửa thông tin chung")
    title = str(body.get("title") or "").strip()[:200]
    if not title:
        raise HTTPException(400, "Nhập nội dung phiếu")
    old = {k: t.get(k) for k in ("title", "customer_name", "amount")}
    t["title"] = title
    cols = {"title": title}
    tp = template(t["tpl"])
    fdiff = []
    if isinstance(body.get("fields"), dict):
        was = t["_data"].get("fields") or {}
        now_ = _field_vals(tp, body["fields"], was, t.get("invoice_code"))
        lab = {f["key"]: f["label"] for f in tp.get("fields") or []}
        fdiff = [f"{lab.get(k, k)}: {(was.get(k) or '—')[:80]} → {(now_.get(k) or '—')[:80]}"
                 for k in sorted(set(was) | set(now_)) if was.get(k) != now_.get(k)]
        if fdiff:
            sp, kind = split_field(tp), _kind_of(tp, now_)
            if sp and was.get(sp["key"]) != now_.get(sp["key"]) and kind != _kind(t):
                _change_kind(t, tp, kind)
            t["_data"]["fields"] = now_
            cols["data"] = json.dumps(t["_data"], ensure_ascii=False)
    if not t.get("doc_type"):
        cn = str(body.get("customer_name") or "").strip()[:120] or None
        try:
            amt = float(body["amount"]) if body.get("amount") not in (None, "") else None
        except (TypeError, ValueError):
            raise HTTPException(400, "Tổng tiền phải là số")
        if amt is not None and amt < 0:
            raise HTTPException(400, "Tổng tiền không âm")
        cols.update(customer_name=cn, amount=amt)
        t.update(customer_name=cn, amount=amt)
    new = {k: t.get(k) for k in old}
    if new == old and not fdiff:
        return {"ok": True}
    label = {"title": "Nội dung", "customer_name": "Khách", "amount": "Tổng tiền"}
    show = lambda k, v: _money(v) if k == "amount" or v in (None, "") else str(v)  # noqa: E731  (_money: "—" khi trống)
    diff = "; ".join([f"{label[k]}: {show(k, old[k])} → {show(k, new[k])}" for k in old if old[k] != new[k]] + fdiff)
    with _tx() as con:
        _update(con, t, **cols)
        _log(con, tid, user["username"], "edit", t["step"], t["step"], diff[:500])
    return {"ok": True}


@router.post("/tickets/{tid}/due")
def set_due(tid: int, body: dict, user=Depends(current_user)):
    """Sửa hạn bước đang làm (gia hạn / rút ngắn / bỏ hạn). Quản lý quy trình hoặc trưởng phòng của bước. Bắt buộc lý do."""
    t, _, st = _open_ticket(tid, body)
    if not (_lead_of(user, st, t) or _admin_of(user, t)):
        raise HTTPException(403, "Chỉ quản trị quy trình hoặc quản trị / trưởng phòng của bước này được sửa hạn")
    note = _need(body, "Nhập lý do sửa hạn")
    raw = str(body.get("due") or "").strip()
    due = None
    if raw:
        try:
            due = datetime.fromisoformat(raw[:16])
        except ValueError:
            raise HTTPException(400, "Hạn không hợp lệ")
        if due <= _now():
            raise HTTPException(400, "Hạn mới phải sau thời điểm hiện tại")
    old = t.get("due")
    t["due"] = _iso(due) if due else None
    with _tx() as con:
        _save(con, t)
        _log(con, tid, user["username"], "due", t["step"], t["step"],
             f"{_fmt_dt(old)} → {_fmt_dt(t['due'])}: {note[:300]}")
    return {"ok": True}


def _fmt_dt(s):
    return f"{s[11:16]} {s[8:10]}/{s[5:7]}" if s else "không hạn"


MAX_FILES = 60                                   # mỗi phiếu


@router.post("/tickets/{tid}/files")
def add_file(tid: int, body: dict, user=Depends(current_user)):
    """Tải ảnh / chứng từ lên bước đang làm của phiếu. Người đang xử lý bước (hoặc quản lý quy trình)."""
    t, _, st = _open_ticket(tid)
    if not _can_upload(user, t, st):
        raise HTTPException(403, "Chỉ người đang xử lý bước này hoặc người tạo phiếu được tải chứng từ lên")

    def room():
        if db.one("SELECT COUNT(*) n FROM wf_files WHERE ticket_id=? AND removed IS NULL", (tid,))["n"] >= MAX_FILES:
            raise HTTPException(400, f"Mỗi phiếu tối đa {MAX_FILES} file")

    room()
    from . import files as fl
    f = fl.save_b64(body, user["username"])
    label = ((st.get("files") or {}).get("label") or "Tài liệu") if can_act(user, t, st) else EXTRA_FILE
    with _tx() as con:
        now = _ticket(tid)                       # lưu file mất một lúc: phiếu có thể vừa sang bước khác hoặc đóng
        if (now["status"], now["step"]) != ("open", t["step"]):
            raise HTTPException(409, "Phiếu vừa được người khác cập nhật (đã rời bước này), file chưa gắn vào phiếu — tải lại để xem trạng thái mới nhất")
        room()
        cur = con.execute("""INSERT INTO wf_files(ticket_id,step,label,file_id,name,mime,bytes,by,at) VALUES(?,?,?,?,?,?,?,?,?)""",
                          (tid, t["step"], label, f["id"], f["name"], f["mime"], f["bytes"], user["username"], _iso(_now())))
        _log(con, tid, user["username"], "file", t["step"], t["step"], f"{label}: {f['name'] or 'file'}")
    return {"ok": True, "id": cur.lastrowid, "url": f["url"]}


@router.post("/tickets/{tid}/files/{fid}/remove")
def remove_file(tid: int, fid: int, user=Depends(current_user)):
    """Gỡ file tải nhầm: người tải lên, khi phiếu còn ở đúng bước đó. Đã qua bước thì giữ lại để đối chiếu (trừ quản lý)."""
    me = user["username"]
    with _tx() as con:
        f = db.one("SELECT * FROM wf_files WHERE id=? AND ticket_id=? AND removed IS NULL", (fid, tid))
        if not f:
            raise HTTPException(404, "Không tìm thấy file")
        t = _ticket(tid)
        if not _admin_of(user, t):
            if f["by"] != me:
                raise HTTPException(403, "Chỉ người tải lên được gỡ file")
            if t["status"] != "open" or f["step"] != t["step"]:
                raise HTTPException(400, "Phiếu đã qua bước này — chứng từ được giữ lại để đối chiếu")
        con.execute("UPDATE wf_files SET removed=?, removed_by=? WHERE id=?", (_iso(_now()), me, fid))
        _log(con, tid, me, "file_del", t["step"], t["step"], f"{f['label']}: {f['name'] or 'file'}")
    return {"ok": True}


@router.post("/tickets/{tid}/alert")
def clear_alert(tid: int, body: dict, user=Depends(current_user)):
    """Xác nhận đã kiểm tra cảnh báo từ KiotViet (đơn huỷ, hoá đơn xuất lại, đơn sửa sau khi đóng hàng). Bắt buộc ghi đã xử lý thế nào.
    Cảnh báo đã xác nhận không bật lại ở lần đồng bộ sau."""
    t = _ticket(tid)
    _check_rev(t, body)
    if not t.get("alert"):
        return {"ok": True}
    st = _cur(t, steps_of(t))
    if not ((st and can_act(user, t, st)) or _admin_of(user, t)):      # can_act gồm cả quản trị / trưởng phòng của bước
        raise HTTPException(403, "Chỉ người đang xử lý, quản trị bước hoặc quản trị quy trình được xác nhận")
    note = _need(body, "Ghi rõ đã kiểm tra / xử lý thế nào")
    t["_data"].setdefault("alerts_ok", []).append(t["alert"])
    t["_data"]["alerts_ok"] = t["_data"]["alerts_ok"][-20:]
    old, t["alert"] = t["alert"], None
    with _tx() as con:
        _save(con, t)
        _log(con, tid, user["username"], "alert_ok", t["step"], t["step"], f"{note[:300]} (cảnh báo: {old[:200]})")
    return {"ok": True}


@router.post("/tickets/{tid}/comment")
def comment(tid: int, body: dict, request: Request, user=Depends(current_user)):
    t = _ticket(tid)
    tp = template(t["tpl"])
    ppl = people()
    if not can_see(user, t, tp, ppl):
        raise HTTPException(403, "Bạn không có quyền xem phiếu này")
    note = _need(body, "Nhập nội dung")
    with db.cursor() as con:
        _log(con, tid, user["username"], "comment", t["step"], t["step"], note[:2000])
    sale = pool(t, {"who": {"type": "sale"}}, ppl)
    to = [u for u in dict.fromkeys(_turn(t, ppl, tp) + [t.get("created_by")] + sale) if u and u != user["username"]]
    _set_live(request, f"{t['code']} · {user.get('display_name') or user['username']} ghi chú: {' '.join(note.split())[:80]}", None, to)
    return {"ok": True}


@router.post("/tickets/{tid}/reopen")
def reopen(tid: int, body: dict, user=Depends(current_user)):
    t = _ticket(tid)
    if not _admin_of(user, t):
        raise HTTPException(403, "Chỉ quản trị quy trình được mở lại phiếu")
    _check_rev(t, body)
    if t["status"] == "open":
        raise HTTPException(400, "Phiếu đang chạy")
    steps = steps_of(t)
    step = min(t["step"], len(steps) - 1)
    t.update(status="open", closed=None, fail_reason=None)
    _enter(t, step, steps)
    with _tx() as con:
        _save(con, t)
        _log(con, tid, user["username"], "reopen", None, step, (body.get("note") or "").strip() or None)
        _sync_holds(con, t["tpl"])
    return {"ok": True}


# ---------------------------------------------------------------------------
# Cài đặt mẫu
# ---------------------------------------------------------------------------
def _int(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _clean_fields(fields):
    """Ô nhập khi tạo phiếu: nhãn, kiểu (một dòng / nhiều dòng), bắt buộc. Giữ key cũ để không mất dữ liệu phiếu đã có."""
    if not isinstance(fields, list) or len(fields) > 10:
        raise HTTPException(400, "Tối đa 10 ô nhập khi tạo phiếu")
    out, keys = [], set()
    for i, f in enumerate(fields):
        f = f if isinstance(f, dict) else {}
        label = str(f.get("label") or "").strip()[:60]
        if not label:
            continue
        k = str(f.get("key") or "").strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,19}", k) or k in keys:
            k = next(f"f{n}" for n in range(1, 99) if f"f{n}" not in keys)
        keys.add(k)
        x = {"key": k, "label": label, "type": f.get("type") if f.get("type") in FIELD_TYPES else "text", "req": bool(f.get("req"))}
        if x["type"] == "choice":
            x["opts"] = _clean_opts(f)
            if f.get("split"):
                if any(o.get("split") for o in out):
                    raise HTTPException(400, "Chỉ chia bước theo một ô")
                x.update(split=True, req=True)           # không chọn thì không biết phiếu đi đường nào
        out.append(x)
    return out


def _clean_opts(f):
    """Các lựa chọn của ô "Chọn từ danh sách". Giữ id cũ để bước chia theo loại và phiếu đang chạy không lệch khi đổi tên."""
    out, ids, names = [], set(), set()
    for o in (f.get("opts") if isinstance(f.get("opts"), list) else [])[:12]:
        o = o if isinstance(o, dict) else {}
        name, i = " ".join(str(o.get("name") or "").split())[:60], str(o.get("id") or "")
        if not name:
            continue
        if name.lower() in names:
            raise HTTPException(400, f"Ô {f.get('label')}: lựa chọn \"{name}\" bị lặp")
        if not re.fullmatch(r"[a-z][a-z0-9]{0,19}", i) or i in ids:
            i = next(f"o{n}" for n in range(1, 99) if f"o{n}" not in ids and all(str((y or {}).get("id")) != f"o{n}" for y in f["opts"] if isinstance(y, dict)))
        ids.add(i)
        names.add(name.lower())
        out.append({"id": i, "name": name})
    if len(out) < 2:
        raise HTTPException(400, f"Ô {f.get('label')}: nhập ít nhất 2 lựa chọn")
    return out


def _check_paths(steps, opts):
    """Mỗi loại phiếu phải đi được trọn vẹn: có ít nhất một bước, bước "người được chọn" có bước chọn người ngay trước nó."""
    for o in opts:
        p = path_of(steps, o["id"])
        if not p:
            raise HTTPException(400, f"Loại \"{o['name']}\" chưa có bước nào")
        for a, s in zip([{}, *p], p):
            if s["who"]["type"] == "pick" and not a.get("pick"):
                raise HTTPException(400, f"Loại \"{o['name']}\": trước bước \"{s['name']}\" cần một bước có \"Chọn người làm bước sau\"")


def _clean_steps(steps, fields=None):
    """fields: các ô nhập đã kiểm, để biết quy trình chia bước theo loại nào (không có thì bước nào cũng chạy cho mọi phiếu)."""
    opts = (split_field({"fields": fields}) or {}).get("opts") or []
    if not isinstance(steps, list) or not 1 <= len(steps) <= 20:
        raise HTTPException(400, "Quy trình cần từ 1 đến 20 bước")
    out = []
    for i, s in enumerate(steps):
        name = str(s.get("name") or "").strip()[:80]
        if not name:
            raise HTTPException(400, f"Bước {i + 1} chưa có tên")
        w = s.get("who") if isinstance(s.get("who"), dict) else {}
        if w.get("type") == "user":                 # kiểu cũ "một tài khoản" → chỉ định người cụ thể
            w = {"type": "people", "users": [w.get("value")] if w.get("value") else []}
        typ = w.get("type") if w.get("type") in WHO else "dept"
        val = str(w.get("value") or "").strip()
        grp = _clean_grp(_who_grp(w)) if typ in ("people", "pick") else None
        if typ in ("people", "pick"):
            val = ""
            if not _any(grp):
                raise HTTPException(400, f"Bước {i + 1}: chưa có ai làm (người đã chọn đã khoá tài khoản hoặc chưa chọn) — chọn người khác")
        elif typ in DEPT_WHO and not val:
            raise HTTPException(400, f"Bước {i + 1}: chọn phòng ban")
        if typ == "pick" and not opts and (i == 0 or not out[i - 1].get("pick")):      # có chia loại thì _check_paths xét theo từng loại
            raise HTTPException(400, f"Bước {i + 1}: bước trước phải bật \"Chọn người làm bước sau\"")
        try:
            hours = float(s.get("hours") or 0)
        except (TypeError, ValueError):
            hours = 0
        if hours and not 0.25 <= hours <= 200:
            raise HTTPException(400, f"Bước {i + 1}: số giờ xử lý từ 0,25 đến 200 (0 = không đặt hạn)")
        x = {**({"id": s["id"]} if STEP_ID.fullmatch(str(s.get("id") or "")) else {}),      # ID bước: fill_step_ids kiểm và bổ sung
             "name": name, "mode": s.get("mode") if s.get("mode") in MODES else "do",
             "who": {"type": typ, **({"value": val.upper()} if val and typ in DEPT_WHO else {}),
                     **({k: v for k, v in grp.items() if v} if grp else {})},
             "hours": hours}
        if x["mode"] == "review":
            a = s.get("approver") if isinstance(s.get("approver"), dict) else {}
            at = a.get("type") if a.get("type") in APPROVERS else "mgr"
            av = str(a.get("value") or "").strip()
            if at != "mgr" and not av:
                raise HTTPException(400, f"Bước {i + 1}: chọn {'tài khoản' if at == 'user' else 'phòng'} duyệt")
            x["approver"] = {"type": at, **({"value": av.upper() if at == "lead" else av} if at != "mgr" else {})}
        for k, n in (("base", 160), ("check", 160), ("guide", 1000), ("short", 28)):
            v = str(s.get(k) or "").strip()[:n]
            if v:
                x[k] = v
        for k in ("need_invoice", "pick", "hold_end"):
            if s.get(k):
                x[k] = True
        if opts and s.get("only"):                   # bước riêng của vài loại phiếu; đủ mọi loại thì không cần ghi
            x["only"] = [o["id"] for o in opts if o["id"] in s["only"]]
            if not x["only"]:
                raise HTTPException(400, f"Bước {i + 1}: chưa chọn loại phiếu nào chạy qua bước này")
            if len(x["only"]) == len(opts):
                x.pop("only")
        if s.get("auto_kv") == "returns":            # tự qua bước khi KiotViet có phiếu trả hàng
            x["auto_kv"] = "returns"
        for k in ROLE_KEYS:                          # quản trị giai đoạn / người theo dõi trong giai đoạn (như Base)
            g = _clean_grp(s.get(k))
            if _any(g):
                x[k] = g
        f = s.get("files") if isinstance(s.get("files"), dict) else {}
        fl, fm = str(f.get("label") or "").strip()[:60], _int(f.get("min"))
        if fl or fm:
            if not 0 <= fm <= 20:
                raise HTTPException(400, f"Bước {i + 1}: số file bắt buộc từ 0 đến 20")
            x["files"] = {"label": fl or "Ảnh / chứng từ", "min": fm}
        a = s.get("alt") if isinstance(s.get("alt"), dict) else {}
        al = str(a.get("label") or "").strip()[:60]
        if al:
            to = _int(a.get("to"), -1)
            if not 0 <= to < i:
                raise HTTPException(400, f"Bước {i + 1}: nút \"{al}\" phải trả phiếu về một bước trước đó")
            x["alt"] = {"label": al, "to": to}
        out.append(x)
    if out[-1].get("pick"):
        out[-1].pop("pick")
    _check_paths(out, opts)
    return out


def _clean_grp(w):
    """Nhóm {depts, users}: phòng (chữ in hoa) và tài khoản đang mở."""
    w = w if isinstance(w, dict) else {}
    users = {p["username"] for p in people()}
    lst = lambda v: v if isinstance(v, list) else []  # noqa: E731
    return {"depts": sorted({str(d).strip().upper()[:20] for d in lst(w.get("depts"))[:30] if str(d).strip()}),
            "users": sorted({str(u) for u in lst(w.get("users"))[:100] if str(u) in users})}


def _keep_roles(new, old):
    """BA không đổi được người quản lý / người xem của bước (đó là quyền trên phiếu đang chạy): bước cũ giữ như cũ, bước mới để trống."""
    was = {s.get("id"): s for s in old}
    for s in new:
        for k in ROLE_KEYS:
            s.pop(k, None)
            if (was.get(s["id"]) or {}).get(k):
                s[k] = was[s["id"]][k]


@router.post("/templates/{code}")
def save_template(code: str, body: dict, user=Depends(current_user)):
    tp = template(code)
    if not tp or tp["active"] < 0:
        raise HTTPException(404, "Không có quy trình này")
    if not can_design(user, tp):
        raise HTTPException(403, "Chỉ quản trị hoặc người thiết kế quy trình này được sửa cài đặt")
    full = is_admin(user, tp)
    name, grp, prefix = _clean_meta(body, tp)
    cfg = dict(tp["cfg"])
    c = body.get("cfg") or {}
    if not full:                 # BA chỉ sửa bước và ô nhập: ai được xem / quản trị / tự lấy đơn giữ nguyên như đang có
        c = {k: v for k, v in c.items() if k == "fields"}
    for k in ("auto", "auto_step1", "public", "sale_view"):
        if k in c:
            cfg[k] = bool(c[k])
    if c.get("source") in SOURCES:
        cfg["source"] = c["source"]
    for k in ("watch", "viewers", "creators") + (("admins", "designers") if is_manager(user) else ()):   # quản trị riêng và BA chỉ quản lý chung cài
        if k in c:
            cfg[k] = _clean_grp(c.get(k))
    was = split_field(tp)
    if "fields" in c:
        cfg["fields"] = _clean_fields(c["fields"])
        if code == HOLD_DST and split_field(cfg):
            raise HTTPException(400, "Phiếu Xử lý đơn hàng tự tạo từ KiotViet nên không chia bước theo ô chọn")
    cfg.pop("check", None)                       # lời nhắc kiểm tra sau khi gộp quy trình: đã mở Cài đặt và lưu
    if "from" in c:
        f = str(c.get("from") or "").strip()
        if f and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f):
            raise HTTPException(400, "Ngày bắt đầu dạng YYYY-MM-DD")
        cfg["from"] = f
    if cfg["auto"] and not cfg["from"]:
        cfg["from"] = _now().date().isoformat()          # bật tự tạo phiếu: chỉ lấy đơn từ hôm nay, không kéo cả đơn cũ
    ver, vers = tp["ver"], tp["vers"]
    steps = tp["steps"]
    if body.get("steps") is None and was != split_field(cfg):      # chỉ đổi ô chia bước: các bước phải khớp với lựa chọn mới
        body = {**body, "steps": steps}
    if body.get("steps") is not None:
        if body.get("ver") not in (None, ver):       # ver: phiên bản lúc mở Cài đặt
            raise HTTPException(409, "Quy trình vừa được người khác sửa. Đóng Cài đặt rồi mở lại để xem bản mới")
        new = fill_step_ids(_clean_steps(body["steps"], cfg.get("fields")), steps, _all_ids(tp))
        if not full:
            _keep_roles(new, steps)
        old = {s.get("id"): s for s in steps}
        new = [_keep_pics(s, old.get(s["id"])) for s in new]
        if _core(new) != _core(steps):
            ver += 1
            vers[str(ver)] = steps = new
        elif new != steps:                       # chỉ đổi quản trị / người theo dõi bước, tên ngắn: không tạo phiên bản mới
            vers[str(ver)] = steps = new
    with db.cursor() as con:
        con.execute("UPDATE wf_templates SET name=?, grp=?, prefix=?, ver=?, steps=?, vers=?, cfg=?, updated=?, updated_by=? WHERE code=?",
                    (name, grp, prefix, ver, json.dumps(steps, ensure_ascii=False), json.dumps(vers, ensure_ascii=False), json.dumps(cfg),
                     _iso(_now()), user["username"], code))
    return {"ok": True, "ver": ver, "cfg": cfg}


@router.post("/templates/{code}/guide")
def save_guide(code: str, body: dict, user=Depends(current_user)):
    """Sửa cách làm, ảnh và tên ngắn của một bước ngay trên Sơ đồ. old, short0, pics0: cách làm, tên ngắn, các ảnh người sửa đang nhìn;
    khác bản đang lưu thì không ghi đè. Không gửi pics thì ảnh giữ nguyên.
    notes: số lưu ý từ Bài Học đang hiện ở bước này phải xác minh lại vì cách làm đã đổi."""
    from . import lessons_review          # nạp ở đây vì lessons_review dùng lại workflow
    raw, tp = db.one("SELECT steps FROM wf_templates WHERE code=?", (code,)), template(code)
    if not tp or tp["active"] < 0:
        raise HTTPException(404, "Không có quy trình này")
    if not can_design(user, tp):
        raise HTTPException(403, "Chỉ quản trị hoặc người thiết kế quy trình này được sửa cách làm")
    i = next((i for i, s in enumerate(tp["steps"]) if s.get("id") == body.get("step")), None)
    if i is None:
        raise HTTPException(404, "Bước này không còn trong quy trình")
    s = tp["steps"][i]
    if str(body.get("old") or "").strip() != (s.get("guide") or "") or body.get("short0") not in (None, short(s)) \
            or body.get("pics0") not in (None, [p["f"] for p in s.get("pics") or []]):
        raise HTTPException(409, "Người khác vừa sửa bước này. Chép lại chữ của bạn rồi mở lại để xem bản mới")
    x = {k: v for k, v in s.items() if k not in ("guide", "short", "pics")}
    for k, n in (("guide", 1000), ("short", 28)):
        v = str(body.get(k) or "").strip()
        if v and not (k == "short" and v in (short(x), s["name"])):        # trùng tên có sẵn: không cần lưu
            x[k] = v[:n]
    if body.get("pics") is None:
        _keep_pics(x, s)
    elif pics := _clean_pics(body["pics"], len(_lines(x.get("guide"))), s.get("pics")):
        x["pics"] = pics
    steps = [*tp["steps"][:i], x, *tp["steps"][i + 1:]]
    new = _core([x]) != _core([s])
    ver = tp["ver"] + new
    notes = len(lessons_review.for_step(code, s)) if new else 0
    with db.cursor() as con:
        n = con.execute("UPDATE wf_templates SET ver=?, steps=?, vers=?, updated=?, updated_by=? WHERE code=? AND ver=? AND steps=?",
                        (ver, json.dumps(steps, ensure_ascii=False), json.dumps({**tp["vers"], str(ver): steps}, ensure_ascii=False),
                         _iso(_now()), user["username"], code, tp["ver"], raw["steps"])).rowcount
    if not n:
        raise HTTPException(409, "Quy trình vừa được người khác sửa. Bấm Lưu lại lần nữa")
    return {"ok": True, "ver": ver, "notes": notes}


def _clean_meta(body, tp=None):
    """Tên, nhóm, mã phiếu của quy trình. Mã phiếu (VD XLD) không trùng quy trình khác; đã có phiếu thì không đổi được
    (để mã phiếu cũ và mới cùng một kiểu)."""
    name = str(body.get("name") if body.get("name") is not None else (tp or {}).get("name") or "").strip()[:80]
    grp = str(body.get("grp") if body.get("grp") is not None else (tp or {}).get("grp") or "").strip()[:40]
    prefix = str(body.get("prefix") if body.get("prefix") is not None else (tp or {}).get("prefix") or "").strip().upper()
    if not name:
        raise HTTPException(400, "Nhập tên quy trình")
    if not grp:
        raise HTTPException(400, "Chọn hoặc nhập nhóm quy trình")
    if not re.fullmatch(r"[A-Z][A-Z0-9]{1,7}", prefix):
        raise HTTPException(400, "Mã phiếu 2–8 ký tự, chữ in hoa không dấu hoặc số, bắt đầu bằng chữ (VD: XSKT)")
    me = (tp or {}).get("code")
    if db.one("SELECT 1 FROM wf_templates WHERE prefix=? AND code!=? AND active>=0", (prefix, me or "")):
        raise HTTPException(400, f"Mã phiếu {prefix} đã dùng cho quy trình khác")
    if db.one("SELECT 1 FROM wf_templates WHERE lower(name)=lower(?) AND code!=? AND active>=0", (name, me or "")):
        raise HTTPException(400, "Đã có quy trình cùng tên")
    if tp and prefix != tp["prefix"] and db.one("SELECT 1 FROM wf_tickets WHERE tpl=?", (me,)):
        raise HTTPException(400, f"Quy trình đã có phiếu nên không đổi được mã phiếu {tp['prefix']}")
    return name, grp, prefix


@router.post("/templates")
def add_template(body: dict, user=Depends(current_user)):
    """Thêm quy trình mới: bắt đầu bằng một bước trống, hoặc sao chép các bước của một quy trình có sẵn."""
    if not can_add(user):
        raise HTTPException(403, "Chỉ quản lý quy trình hoặc BA được thêm quy trình")
    name, grp, prefix = _clean_meta(body)
    src = template(body["copy"]) if body.get("copy") else None
    if src and not can_view(user, src):
        raise HTTPException(403, "Bạn không được xem quy trình muốn sao chép")
    steps = _clean_steps(body["steps"]) if body.get("steps") else src["steps"] if src else \
        [{"name": "Người đề xuất nhập thông tin", "mode": "do", "who": {"type": "creator"}, "hours": 0}]
    if not is_manager(user):
        _keep_roles(steps := fill_step_ids(steps, [], set()), [])
    steps = fill_step_ids(steps, [], set())           # quy trình mới (kể cả sao chép): đánh ID lại từ đầu
    cfg = {**DEFAULT_CFG, **({"fields": src["fields"]} if src and not body.get("steps") and split_field(src) else {}),     # chia bước theo ô nào thì chép cả các ô
           **({} if is_manager(user) else {"designers": {"depts": [], "users": [user["username"]]}})}
    code = base = re.sub(r"[^a-z0-9]", "", prefix.lower()) or "qt"
    n = 1
    while db.one("""SELECT 1 FROM wf_templates WHERE code=:c UNION SELECT 1 FROM ls_notes WHERE tpl=:c UNION SELECT 1 FROM ls_ideas WHERE tpl=:c
                    UNION SELECT 1 FROM ls_reviews WHERE tpl=:c""", {"c": code}):      # mã đã xoá mà còn lưu ý / đề xuất cũ: không dùng lại
        n += 1
        code = f"{base}{n}"
    pos = (db.one("SELECT MAX(position) m FROM wf_templates") or {}).get("m") or 0
    with db.cursor() as con:
        con.execute("""INSERT INTO wf_templates(code,name,grp,prefix,ver,steps,vers,cfg,active,position,updated,updated_by)
                       VALUES(?,?,?,?,1,?,?,?,1,?,?,?)""",
                    (code, name, grp, prefix, json.dumps(steps, ensure_ascii=False), json.dumps({"1": steps}, ensure_ascii=False),
                     json.dumps(cfg, ensure_ascii=False), pos + 1, _iso(_now()), user["username"]))
    return {"ok": True, "code": code}


@router.post("/templates/{code}/state")
def template_state(code: str, body: dict, user=Depends(current_user)):
    """Ẩn (hide) / hiện lại (show) / xoá (delete) quy trình.
    Ẩn: còn phiếu đang chạy thì không ẩn được (tránh bỏ quên việc); phiếu cũ vẫn giữ để tra cứu.
    Xoá: chỉ khi quy trình chưa từng có phiếu. Quy trình mặc định chỉ đánh dấu đã xoá (để lần khởi động sau không tạo lại)."""
    if not is_manager(user):
        raise HTTPException(403, "Chỉ quản lý quy trình được ẩn / xoá quy trình")
    tp = template(code)
    if not tp or tp["active"] < 0:
        raise HTTPException(404, "Không có quy trình này")
    act = body.get("action")
    n_open = db.one("SELECT COUNT(*) n FROM wf_tickets WHERE tpl=? AND status='open'", (code,))["n"]
    n_all = db.one("SELECT COUNT(*) n FROM wf_tickets WHERE tpl=?", (code,))["n"]
    if act not in ("hide", "show", "delete"):
        raise HTTPException(400, "Thao tác không hợp lệ")
    if act == "show" and tp["cfg"].get("merged"):
        raise HTTPException(400, f"Quy trình này đã gộp vào {merged_into(tp)['name']}")
    if act == "hide" and n_open:
        raise HTTPException(400, f"Còn {n_open} phiếu đang chạy — đóng hết (hoàn thành hoặc huỷ) rồi mới ẩn quy trình")
    if act == "delete" and n_all:
        raise HTTPException(400, f"Quy trình đã có {n_all} phiếu nên không xoá được — hãy ẩn quy trình để giữ lịch sử phiếu")
    with db.cursor() as con:
        if act == "delete" and not any(code == d[0] for d in DEFAULT_TEMPLATES):
            con.execute("DELETE FROM wf_templates WHERE code=?", (code,))
        else:
            con.execute("UPDATE wf_templates SET active=?, updated=?, updated_by=? WHERE code=?",
                        ({"hide": 0, "show": 1, "delete": -1}[act], _iso(_now()), user["username"], code))
            if act == "show":
                con.execute("UPDATE wf_templates SET cfg=json_remove(cfg,'$.off') WHERE code=?", (code,))
    return {"ok": True}


# ---------------------------------------------------------------------------
# KiotViet → phiếu (chạy sau mỗi lần đồng bộ; chỉ đọc bảng đã đồng bộ, không gọi mạng)
# ---------------------------------------------------------------------------
def _cancelled(row, kind):
    sv = (row.get("status_value") or "").lower()
    if "hủy" in sv or "huỷ" in sv:
        return True
    return (row.get("status") == 4) if kind == "order" else (row.get("status") == 2)


def _alert(con, t, msg):
    """Gắn cảnh báo cho phiếu (giữ nguyên bước, người phụ trách tự kiểm tra rồi quyết định). Không bật lại cảnh báo đã xác nhận."""
    if t.get("alert") == msg or msg in (t["_data"].get("alerts_ok") or []):
        return False
    t["alert"] = msg
    _update(con, t, alert=msg)
    _log(con, t["id"], "kiotviet", "alert", t["step"], t["step"], msg)
    return True


def _started(con, t):
    """Phiếu đã có người làm thật (chuyển bước, nhận việc, có chứng từ) — đơn huỷ lúc này cần người kiểm tra, không tự đóng.
    Bước 1 tự xong theo KiotViet chưa tính là đã làm."""
    return t["step"] > 1 or bool(con.execute("SELECT 1 FROM wf_files WHERE ticket_id=? AND removed IS NULL", (t["id"],)).fetchone()) or \
        bool(con.execute("""SELECT 1 FROM wf_log WHERE ticket_id=? AND who!='kiotviet'
                            AND action IN ('next','approve','back','alt','submit','claim')""", (t["id"],)).fetchone())


def _fail_by_kiot(con, t, reason, res):
    t.update(status="failed", fail_reason=reason, closed=_iso(_now()), due=None)
    _save(con, t)
    _log(con, t["id"], "kiotviet", "fail", t["step"], None, reason)
    res["cancelled"] += 1


def _ingest_one(con, t, tp, cfg, ppl, hol, res):
    """Đối chiếu một phiếu đang chạy với chứng từ KiotViet đã đồng bộ."""
    steps = steps_of(t, tp)
    sname = steps[t["step"]]["name"] if t["step"] < len(steps) else ""
    packed = t["step"] >= 2                      # đã qua bước phân công / in đơn: hàng có thể đã đóng
    kind = t["doc_type"]
    doc = con.execute(f"SELECT * FROM {'orders' if kind == 'order' else 'invoices'} WHERE id=?", (t["doc_id"],)).fetchone()
    doc = dict(doc) if doc else None
    if kind == "order" and doc and _cancelled(doc, "order"):
        if not _started(con, t):                 # chưa ai làm gì: đóng luôn
            _fail_by_kiot(con, t, "Đơn đã huỷ trên KiotViet", res)
        elif _alert(con, t, f"Đơn {t['doc_code']} đã huỷ trên KiotViet khi phiếu đang ở bước {sname} — dừng xử lý, "
                            "kiểm tra hàng rồi đóng phiếu"):
            res["alert"] += 1
        return
    if kind == "order" and doc and doc.get("total") is not None and t.get("amount") is not None and abs(doc["total"] - t["amount"]) >= 1:
        old = t["amount"]
        t["amount"] = doc["total"]
        _update(con, t, amount=doc["total"])
        _log(con, t["id"], "kiotviet", "edit", t["step"], t["step"], f"Tổng tiền trên KiotViet: {_money(old)} → {_money(doc['total'])}")
        if packed and _alert(con, t, f"Đơn sửa trên KiotViet sau khi đã in / đóng hàng: {_money(old)} → {_money(doc['total'])} — "
                                     "kiểm tra lại hàng đã đóng"):
            res["alert"] += 1
    if t.get("invoice_code"):
        inv = con.execute("SELECT * FROM invoices WHERE code=?", (t["invoice_code"],)).fetchone()
        if not inv or not _cancelled(dict(inv), "invoice"):
            _pass_step1(con, t, steps, cfg, ppl, hol, res)
            return
        old = t["invoice_code"]                  # hoá đơn đang gắn bị huỷ: tìm hoá đơn xuất lại (cùng đơn đặt, hoặc mã HDxxx.01)
        if kind == "order":
            rep = _live_invoice(t["doc_code"], old, con)
        else:
            rep = _redo_invoice(old, con)
        if rep:
            t["invoice_code"] = rep["code"]
            _update(con, t, invoice_code=rep["code"])
            _log(con, t["id"], "kiotviet", "invoice", t["step"], t["step"], f"Hoá đơn {old} đã huỷ, thay bằng {rep['code']}")
            res["invoice"] += 1
            if packed:
                diff = f"; tiền {_money(inv['total'])} → {_money(rep['total'])}" if abs((inv["total"] or 0) - (rep["total"] or 0)) >= 1 else ""
                if _alert(con, t, f"Hoá đơn xuất lại sau khi đã in / đóng hàng: {old} → {rep['code']}{diff} — đối chiếu hàng, "
                                  "không đóng gói lần hai"):
                    res["alert"] += 1
        elif kind == "invoice" and not _started(con, t):
            _fail_by_kiot(con, t, "Hoá đơn đã huỷ trên KiotViet", res)
        elif _alert(con, t, f"Hoá đơn {old} đã huỷ trên KiotViet khi phiếu đang ở bước {sname} — chờ hoá đơn mới hoặc đóng phiếu"):
            res["alert"] += 1
        return
    if kind != "order":
        return
    inv = _live_invoice(t["doc_code"], con=con)
    if inv:
        t["invoice_code"] = inv["code"]
        _save(con, t)
        _log(con, t["id"], "kiotviet", "invoice", t["step"], t["step"], f"Đã có hoá đơn {inv['code']}")
        res["invoice"] += 1
        _pass_step1(con, t, steps, cfg, ppl, hol, res)


def _pass_step1(con, t, steps, cfg, ppl, hol, res):
    """Bước 1 (Sale lên đơn, xuất hoá đơn) đã làm trên KiotViet: có hoá đơn thì tự xong bước 1, người làm ghi là người bán
    (tài khoản CRM gắn với tên người bán; chưa gắn thì ghi tên trên KiotViet). Tắt được trong Cài đặt quy trình."""
    if not (cfg.get("auto_step1") and t["status"] == "open" and t["step"] == 0 and t.get("invoice_code")
            and len(steps) > 1 and not steps[0].get("pick")):
        return
    seller = pool(t, {"who": {"type": "sale"}}, ppl)
    t["_data"].setdefault("who", {})["0"] = seller[0] if seller else (t.get("sale") or "kiotviet")
    _enter(t, 1, steps, ppl, hol)
    _save(con, t)
    _log(con, t["id"], "kiotviet", "next", 0, 1,
         f"Đã lên đơn / xuất hoá đơn {t['invoice_code']} trên KiotViet — tự chuyển sang {steps[1]['name']}")
    res["auto"] += 1
    res.setdefault("_turn", set()).update(_turn(t, ppl))


def auto_on():
    """Đã bật tự tạo phiếu Xử lý đơn hàng từ KiotViet chưa (để biết có cần đồng bộ nhanh)."""
    tp = template("xld")
    return bool(tp and tp["active"] == 1 and tp["cfg"].get("auto"))


def _kiot_links(con, res):
    """Huỷ đơn / Hoàn hàng về kho: ghi vào lịch sử phiếu khi KiotViet đã huỷ hoá đơn, có hoá đơn làm lại (tự điền ô
    "Mã đơn làm lại" nếu còn trống), có phiếu trả hàng. Chỉ đọc KiotViet; mỗi việc ghi một lần."""
    hk, ppl, hol = template("hoankho"), people(), _holidays()
    for r in con.execute("""SELECT * FROM wf_tickets WHERE tpl IN ('huydon','hoankho') AND status='open'
                            AND (COALESCE(invoice_code,'')!='' OR customer_id IS NOT NULL)""").fetchall():
        t = _load(dict(r))
        kv, notes, moved = t["_data"].setdefault("kv", {}), [], None
        inv = con.execute("SELECT * FROM invoices WHERE code=?", (t["invoice_code"],)).fetchone() if t.get("invoice_code") else None
        inv = dict(inv) if inv else None
        if t["tpl"] == "huydon" and inv:
            if _cancelled(inv, "invoice") and not kv.get("cancel"):
                kv["cancel"] = inv["code"]
                notes.append(f"Hoá đơn {inv['code']} đã huỷ trên KiotViet")
            rep = _redo_invoice(inv["code"], con)
            if rep and kv.get("redo") != rep["code"]:
                kv["redo"] = rep["code"]
                notes.append(f"Có hoá đơn làm lại {rep['code']} ({_money(rep['total'])})")
                f = t["_data"].setdefault("fields", {})
                if not f.get("new_code"):
                    f["new_code"] = rep["code"]
        if t["tpl"] == "hoankho" and hk:
            rets = _returns_of(t, inv)
            for x in rets:
                if x["code"] not in (kv.get("returns") or []):
                    kv.setdefault("returns", []).append(x["code"])
                    notes.append(f"Có phiếu trả hàng {x['code']} trên KiotViet: {x['qty']:g} SP, {_money(x['total'])}")
            steps = steps_of(t, hk)
            st = _cur(t, steps)
            if rets and st and st.get("auto_kv") == "returns":    # bước xác nhận trên KiotViet: đã có phiếu trả hàng thì tự qua
                frm = t["step"]
                t["_data"].setdefault("who", {})[str(frm)] = "kiotviet"
                if frm + 1 >= len(steps):
                    t.update(status="done", closed=_iso(_now()), due=None)
                else:
                    _enter(t, frm + 1, steps, ppl, hol)
                moved = (frm, "Tự xác nhận: KiotViet đã có phiếu trả hàng " + ", ".join(x["code"] for x in rets))
        if notes or moved:
            _save(con, t)
            at = moved[0] if moved else t["step"]       # ghi nhận trước, ở bước phiếu đang đứng lúc đó
            for n in notes:
                _log(con, t["id"], "kiotviet", "invoice", at, at, n)
            res["linked"] += len(notes)
            if moved:
                op = t["status"] == "open"
                _log(con, t["id"], "kiotviet", "next" if op else "done", moved[0], t["step"] if op else None, moved[1])
                res["auto"] += 1
                res.setdefault("_turn", set()).update(_turn(t, ppl))


def ingest(force=False):
    """Tạo phiếu Xử lý đơn cho đơn mới (khi đã bật), gắn hoá đơn vào phiếu của đơn đặt; đơn / hoá đơn bị huỷ: phiếu chưa làm gì
    thì đóng, đã làm thì cảnh báo. Luôn ghi nhận KiotViet cho phiếu Huỷ đơn / Hoàn kho. Chạy lại không sinh trùng."""
    res = {"created": 0, "invoice": 0, "cancelled": 0, "auto": 0, "alert": 0, "linked": 0}
    with _tx() as con:
        _kiot_links(con, res)
    tp = template("xld")
    run = bool(tp and tp["active"] == 1 and (tp["cfg"].get("auto") or force))
    if run:
        with _tx() as con:
            _ingest_xld(con, tp, res)
    with _tx() as con:
        _sync_holds(con)
    turn = res.pop("_turn", set())
    if any(res.values()):
        try:
            from . import backup, live
            backup.save()
            turn -= {p["username"] for p in people() if not p["page"]}
            live.emit("wf", text="Có phiếu mới từ KiotViet đến lượt bạn xử lý" if turn else None, notify=sorted(turn))
        except Exception:
            pass
    return res if run else {**res, "skipped": True}


def _ingest_xld(con, tp, res):
    """Trong giao dịch ghi của ingest: tìm chứng từ chưa có phiếu rồi tạo, nên hai lượt đồng bộ trùng giờ không sinh phiếu đôi."""
    cfg = tp["cfg"]
    frm = cfg.get("from") or _now().date().isoformat()
    src = cfg.get("source") or "order"
    new = []
    if src in ("order", "both"):
        for o in db.rows("""SELECT * FROM orders o WHERE o.purchase_date>=? AND NOT EXISTS
                            (SELECT 1 FROM wf_tickets t WHERE t.tpl='xld' AND t.doc_type='order' AND t.doc_id=o.id) ORDER BY purchase_date""", (frm,)):
            if not _cancelled(o, "order"):
                new.append(_doc_fields(o, "order"))
    if src == "all":
        have, by_order = set(), set()            # mã gốc (bỏ đuôi .01) của hoá đơn / đơn đã có phiếu
        for r in db.rows("SELECT doc_type, doc_code, invoice_code FROM wf_tickets WHERE tpl='xld'"):
            have |= _keys(r)
            if r["doc_type"] == "order" and r["doc_code"]:
                by_order.add(r["doc_code"].upper())
        for v in db.rows("""SELECT * FROM invoices v WHERE v.purchase_date>=? AND NOT EXISTS
                            (SELECT 1 FROM wf_tickets t WHERE t.tpl='xld' AND t.invoice_code=v.code) ORDER BY purchase_date""", (frm,)):
            base = _base(v["code"])
            if not base or base in have or (v.get("order_code") or "").upper() in by_order or _cancelled(v, "invoice"):
                continue
            have.add(base)
            new.append(_doc_fields(v, "invoice"))
    if src in ("invoice", "both"):
        for v in db.rows("""SELECT * FROM invoices v WHERE v.purchase_date>=? AND COALESCE(v.order_code,'')='' AND NOT EXISTS
                            (SELECT 1 FROM wf_tickets t WHERE t.tpl='xld' AND ((t.doc_type='invoice' AND t.doc_id=v.id) OR t.invoice_code=v.code))
                            ORDER BY purchase_date""", (frm,)):
            if not _cancelled(v, "invoice"):
                new.append(_doc_fields(v, "invoice"))
    ppl, hol = people(), _holidays()
    ids = [_insert(con, tp, f, "kiotviet", hol)[0] for f in new]
    res["created"] += len(ids)
    for t in [dict(r) for r in con.execute("""SELECT * FROM wf_tickets WHERE tpl='xld' AND status='open'
                                              AND doc_type IN ('order','invoice')""").fetchall()]:
        _ingest_one(con, _load(t), tp, cfg, ppl, hol, res)
    for tid in ids:                          # phiếu mới còn ở bước 1 (chưa có hoá đơn): báo Sale
        t = _load(dict(con.execute("SELECT * FROM wf_tickets WHERE id=?", (tid,)).fetchone()))
        if t["status"] == "open" and t["step"] == 0:
            res.setdefault("_turn", set()).update(_turn(t, ppl, tp))


@router.post("/ingest")
def ingest_now(user=Depends(current_user)):
    if not is_admin(user, template("xld")):
        raise HTTPException(403, "Chỉ quản lý quy trình được lấy đơn")
    return ingest(force=True)
