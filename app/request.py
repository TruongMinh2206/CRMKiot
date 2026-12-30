"""Đề xuất (Request) — thay Base Request: nhân sự tạo đề xuất theo nhóm, người duyệt chấp thuận / trả lại / từ chối.

Mỗi nhóm đề xuất (rq_groups) có mẫu ô nhập riêng và chuỗi duyệt gồm các bước nối tiếp. Mỗi bước có một hoặc nhiều người
duyệt kèm luật "tất cả phải duyệt" (all) hoặc "một người duyệt là đủ" (any) — cài được cả 3 kiểu của Base:
  duyệt đồng thời = 1 bước nhiều người, all · duyệt lần lượt = nhiều bước mỗi bước 1 người · khối người duyệt = nhiều bước nhiều người.
Người duyệt được chốt lúc gửi (rq_requests.flow). Một người từ chối = cả đề xuất bị từ chối. Trả lại thì người tạo sửa
rồi gửi lại, chuỗi duyệt chạy lại từ đầu (vòng mới: round). Mọi thao tác ghi vào rq_log (ý kiến duyệt, thảo luận).
"""
import json
import logging
import re

from fastapi import APIRouter, Depends, HTTPException, Request

from . import config, db
from . import request_pay as pay
from .main_auth import can, current_user, resolve, slug
from .workflow import _any, _dt, _holidays, _in, _iso, _now, add_work, people

log = logging.getLogger("request")
router = APIRouter(prefix="/api/rq")

FIELD_TYPES = {"text": "Một dòng", "textarea": "Nhiều dòng", "money": "Số tiền", "number": "Số", "date": "Ngày",
               "select": "Chọn một", "user": "Chọn người"}
WHO = {"role": "Theo chức danh", "lead": "Trưởng phòng", "mgr": "Ban giám đốc", "dept": "Một phòng ban", "user": "Tài khoản cụ thể",
       "pick": "Người tạo tự chọn", "field": "Theo ô chọn (VD tài khoản chi)"}
# Chức danh duyệt: quản trị gán người một lần (meta rq_roles), các nhóm mặc định trỏ tới chức danh thay vì tên người
# (repo công khai). Đổi người giữ chức danh chỉ sửa một chỗ. Chưa gán thì dùng người dự phòng bên dưới.
ROLES = {"gd_kd": "Giám đốc kinh doanh", "gd_dh": "Giám đốc điều hành", "ktt": "Kế toán trưởng", "kt_bh": "Kế toán bán hàng",
         "kt_quy": "Kế toán quỹ", "kt_cn": "Kế toán công nợ nhà cung cấp", "tp_hcns": "Trưởng phòng HCNS (người kiểm soát)",
         "thu_quy": "Thủ quỹ", "kiem_soat": "Người kiểm soát chi cá nhân sếp, lương", "nguoi_chi": "Người chi (người tạo chọn một)",
         "tl_kd": "Trợ lý kinh doanh", "tl_gd": "Trợ lý Giám đốc (theo dõi)"}
_ROLE_FALLBACK = {"gd_kd": ("mgr", ""), "gd_dh": ("mgr", ""), "kiem_soat": ("mgr", ""), "ktt": ("lead", "KT"),
                  "kt_bh": ("dept", "KT"), "kt_quy": ("dept", "KT"), "kt_cn": ("dept", "KT"), "nguoi_chi": ("dept", "KT"),
                  "tp_hcns": ("lead", "HCNS"), "thu_quy": ("dept", "HCNS")}
RULES = {"all": "Tất cả phải duyệt", "any": "Một người duyệt là đủ"}
# nhóm đề xuất CRM tự tạo từ trang khác: không tạo tay, không sửa / gửi lại ở trang Đề xuất (số tiền phải khớp bản ghi gốc)
AUTO_GROUPS = {"ho_tro_khach": "Sự kiện › Lặp lại › Hỗ trợ khách"}
# … và khu vực cập nhật tức thì của trang gốc: bảng ở đó hiện trạng thái đề xuất (Chờ duyệt / Đã duyệt chi phí), KPI tổng hợp chỉ đếm lần đã duyệt
AUTO_LIVE = {"ho_tro_khach": "pos"}
STATUS = {"draft": "Nháp", "pending": "Chờ duyệt", "returned": "Trả lại", "approved": "Đã chấp thuận", "rejected": "Từ chối",
          "cancelled": "Đã rút"}
OPEN = ("draft", "pending", "returned")
BOSS = "BGD"
MAX_FILES = 30


# ---------------------------------------------------------------------------
# Nhóm đề xuất mặc định: các nhóm đang dùng trên Base Request (tên, khối, chuỗi duyệt, hạn, người theo dõi).
# Người duyệt trỏ tới chức danh (ROLES) — quản trị điền người giữ chức danh một lần là các nhóm dùng được ngay.
# Không đưa số tài khoản, tên người thật vào đây (repo công khai).
# ---------------------------------------------------------------------------
def _f(key, label, typ="text", req=True, opts=None):
    return {"key": key, "label": label, "type": typ, "req": req, **({"opts": opts} if opts else {})}


_HR_ONLY = {"creators": {"depts": ["HCNS", "KT"], "users": []}}     # lương, BHXH, các khoản thu: chỉ HCNS và Kế toán tạo (quản trị đổi được)
LEAVE_KINDS = ["Nghỉ phép năm", "Nghỉ không lương", "Nghỉ ốm", "Nghỉ chế độ (cưới, tang, thai sản…)", "Khác"]
HALF = ["Cả ngày", "Buổi sáng", "Buổi chiều"]


def _s(name, who, rule="any", hours=0, dept="", field="", roles=None):
    w = {"type": who, "dept": dept, "users": []}
    if roles:
        w["roles"] = list(roles)
    if who == "field":      # người duyệt theo giá trị một ô chọn (VD "Người chi" theo "Tài khoản chi"); chưa gán thì dùng cả phòng dept
        w.update(field=field, map={})
    return {"name": name, "who": w, "rule": rule, "hours": hours}


_PAY = [_f("bo_phan", "Bộ phận"), _f("so_tien", "Số tiền thanh toán", "money"), _f("noi_dung", "Nội dung thanh toán", "textarea"),
        _f("nguoi_nhan", "Người / đơn vị nhận"), _f("stk", "Số tài khoản nhận (ngân hàng, chủ tài khoản)", "textarea"),
        _f("loai_chi", "Loại chi tiêu", "select", True, ["Văn phòng phẩm, công cụ dụng cụ", "Lương", "Cá nhân sếp", "Khác"]),
        _f("tk_chi", "Tài khoản chi", "select", True,
           ["Tài khoản công ty", "Tài khoản cá nhân (từ 2 triệu trở xuống)", "Tài khoản cá nhân (trên 2 triệu)", "Tiền mặt"]),
        _f("han_tt", "Hạn thanh toán", "date", False)]
_PAY_FLOW = [_s("Kế toán kiểm tra", "dept", hours=1, dept="KT"), _s("Ban giám đốc duyệt", "mgr", hours=1),
             _s("Kế toán xác nhận đã chi", "dept", hours=1, dept="KT")]
_BUY = [_f("bo_phan", "Bộ phận"), _f("muc_dich", "Mục đích", "textarea"), _f("gia_tri", "Giá trị dự kiến", "money"),
        _f("ncc", "Nhà cung cấp dự kiến", req=False), _f("stk", "Số tài khoản (nếu chuyển khoản)", "textarea", False)]
_GIFT = [_f("khach", "Khách hàng / nơi nhận"), _f("hang", "Sản phẩm / vật phẩm và số lượng", "textarea"),
         _f("gia_tri", "Giá trị ước tính", "money", False), _f("muc_dich", "Mục đích", "textarea")]
_FUND = [_f("nguoi", "Bộ phận / người liên quan"), _f("so_tien", "Số tiền", "money"), _f("noi_dung", "Nội dung", "textarea")]
_FUND_SAL = _FUND + [_f("thang", "Tháng lương", req=False)]


def _r(name, *roles, rule="any", hours=0):
    return _s(name, "role", rule, hours, roles=roles)


# Chuỗi duyệt chép theo cài đặt nhóm trên Base (đọc 17/12/2026). Base có 3 kiểu: đồng thời = 1 bước nhiều chức danh, tất cả
# phải duyệt; lần lượt = mỗi bước 1 người; khối = nhiều bước, khối nhiều người thì một người duyệt là đủ.
_BOTH_GD = [_r("Ban giám đốc duyệt", "gd_kd", "gd_dh", rule="all")]
_CHI = [_s("Người chi", "pick", roles=["nguoi_chi"]), _r("Kế toán quỹ", "kt_quy"), _r("Giám đốc điều hành", "gd_dh")]
_PAY_TAIL = [_r("Kế toán trưởng", "ktt"), _r("Giám đốc kinh doanh", "gd_kd")] + _CHI
_PAY6 = [_r("Người kiểm soát", "tp_hcns", hours=1)] + _PAY_TAIL
_PAY_SEP = [_r("Người kiểm soát", "kiem_soat", hours=1)] + [dict(x, hours=1) if x["name"] == "Người chi" else x for x in _PAY_TAIL]
_GIFT4 = [_r("Kế toán bán hàng", "kt_bh"), _r("Giám đốc kinh doanh", "gd_kd"), _r("Kế toán quỹ", "kt_quy"),
          _r("Giám đốc điều hành", "gd_dh")]
_SALE_ONLY = {"creators": {"depts": ["SALE"], "users": []}}     # nhóm của Bộ phận NVKD: chỉ phòng Kinh doanh tạo (quản trị đổi được)


def _fol(*roles):
    return {"followers": {"depts": [], "users": [], "roles": list(roles)}}


OFF = {"cong_no_khach", "phat_sinh", "xoa_sua_phieu"}     # trên Base đang tắt: tạo sẵn nhưng tạm đóng

DEFAULT_GROUPS = [   # (mã, tên, khối, ô nhập, chuỗi duyệt, cài đặt thêm)
    ("truc_tiep", "Đề xuất trực tiếp", "Quan trọng", [_f("noi_dung", "Nội dung đề xuất", "textarea")],
     [_s("Ban giám đốc duyệt", "mgr")], {}),
    ("duyet_gia", "Duyệt giá sản phẩm", "Bộ phận NVKD",
     [_f("san_pham", "Mã / tên sản phẩm"), _f("khach", "Khách hàng", req=False), _f("gia_cu", "Giá hiện tại", "money"),
      _f("gia_moi", "Giá đề xuất", "money"), _f("ly_do", "Lý do", "textarea")], _BOTH_GD, _SALE_ONLY),
    ("giam_gia", "Giảm giá tiền cho khách", "Bộ phận NVKD",
     [_f("khach", "Khách hàng"), _f("don", "Mã hoá đơn / đơn hàng", req=False), _f("so_tien", "Số tiền giảm", "money"),
      _f("ly_do", "Lý do", "textarea")], [_r("Duyệt giảm giá", "kt_bh", "kt_quy", "gd_kd", "gd_dh", rule="all")],
     {**_SALE_ONLY, **_fol("kt_quy", "kt_bh")}),
    ("tang_mau", "Tặng sản phẩm mẫu / trưng bày", "Bộ phận NVKD", _GIFT, _GIFT4,
     {"creators": {"depts": ["SALE", "KT"], "users": []}, **_fol("kt_bh")}),
    ("cong_no_khach", "Công nợ khách hàng", "Bộ phận NVKD",
     [_f("khach", "Khách hàng"), _f("so_tien", "Số tiền", "money"), _f("noi_dung", "Nội dung (trả tiền thừa, trừ ship, hỗ trợ…)", "textarea")],
     [_r("Duyệt công nợ", "gd_kd", "gd_dh", "tl_kd", "kt_quy", rule="all")],
     {"creators": {"depts": ["SALE", "KT"], "users": []}, **_fol("kt_quy")}),
    ("tang_vp", "Tặng vật phẩm khuyến mãi", "Bộ phận NVKD", _GIFT, _GIFT4, {**_SALE_ONLY, **_fol("kt_bh")}),
    ("thuong_vang", "Trả thưởng vàng", "Bộ phận NVKD",
     [_f("khach", "Khách hàng"), _f("chuong_trinh", "Chương trình"), _f("gia_tri", "Số lượng / giá trị thưởng", "textarea"),
      _f("ghi_chu", "Ghi chú", "textarea", False)], _GIFT4, {**_SALE_ONLY, **_fol("kt_bh")}),
    ("du_tru", "Đề xuất dự trù kinh phí", "Chung", _BUY, _BOTH_GD, {}),
    ("quy_dinh", "Đề xuất duyệt quy trình, quy định", "Chung",
     [_f("ten", "Tên quy trình / quy định"), _f("tom_tat", "Nội dung tóm tắt", "textarea"), _f("ap_dung", "Áp dụng từ", "date", False)],
     [_r("Trưởng phòng HCNS", "tp_hcns", hours=24), _r("Giám đốc kinh doanh", "gd_kd", hours=24),
      _r("Giám đốc điều hành", "gd_dh", hours=24)], {"files_min": 1, "files_label": "Bản quy trình / quy định"}),
    ("dieu_chinh_gia", "Đề xuất điều chỉnh giá sản phẩm", "Đề xuất điều chỉnh giá, mã hàng hoá",
     [_f("san_pham", "Mã / tên sản phẩm"), _f("gia_cu", "Giá hiện tại", "money"), _f("gia_moi", "Giá đề xuất", "money"),
      _f("ap_dung", "Áp dụng từ", "date", False), _f("ly_do", "Lý do", "textarea")],
     [_r("Ban giám đốc duyệt", "gd_kd", "gd_dh", rule="all", hours=24)], {}),
    ("hang_hoa", "Hàng hoá", "Đề xuất điều chỉnh giá, mã hàng hoá",
     [_f("san_pham", "Mã / tên hàng"), _f("noi_dung", "Nội dung đề xuất (xuất huỷ, tách mã…)", "textarea")], _BOTH_GD,
     _fol("tl_kd", "kt_quy")),
    ("mua_hang", "Cần được duyệt trước khi mua hàng", "Đề xuất mua hàng", _BUY, _BOTH_GD, {}),
    ("qua_km", "Quà tặng khuyến mãi", "Đề xuất tặng quà khuyến mãi", _GIFT,
     [_r("Duyệt quà tặng", "gd_dh", "gd_kd", "kt_bh", "kt_quy", rule="all")], _fol("tl_gd", "kt_quy")),
    ("tt_sep", "Đề xuất thanh toán – cá nhân sếp", "Đề xuất thanh toán", _PAY, _PAY_SEP,
     {**_fol("tl_gd"), "creators": {"depts": ["BGD"], "users": [], "roles": ["tl_gd"]}}),
    ("tt_khach", "Đề xuất thanh toán – liên quan khách hàng", "Đề xuất thanh toán", _PAY,
     [_r("Kế toán bán hàng", "kt_bh", hours=1)] + _PAY_TAIL, _fol("tl_gd")),
    ("tt_ncc", "Đề xuất thanh toán – liên quan nhà cung cấp", "Đề xuất thanh toán", _PAY,
     [_r("Kế toán công nợ nhà cung cấp", "kt_cn")] + _PAY_TAIL, _fol("tl_gd")),
    ("tt_noi_bo", "Đề xuất thanh toán – liên quan nội bộ", "Đề xuất thanh toán", _PAY, _PAY6, _fol("tl_gd")),
    ("chi_sang_kien", "Đề xuất chi quỹ sáng kiến", "Nhân sự", _FUND,
     [_r("Trưởng phòng HCNS", "tp_hcns", hours=1), _r("Thủ quỹ", "thu_quy"), _r("Kế toán quỹ", "kt_quy"),
      _r("Kế toán trưởng", "ktt"), _r("Giám đốc điều hành", "gd_dh")], _fol("tl_gd")),
    ("chi_tap_the", "Đề xuất chi quỹ tập thể", "Nhân sự", _FUND,
     [_r("Trưởng phòng HCNS", "tp_hcns", hours=2), _r("Thủ quỹ", "thu_quy", hours=4), _r("Kế toán quỹ", "kt_quy"),
      _r("Kế toán trưởng", "ktt"), _r("Giám đốc điều hành", "gd_dh")], _fol("tl_gd")),
    ("chi_khac_ns", "Đề xuất chi khác về nhân sự", "Nhân sự", _PAY, _PAY6, _fol("tl_gd")),
    ("luong_ns", "Lương nhân sự", "Nhân sự", _FUND_SAL,
     [_r("Duyệt lương", "gd_kd", "kiem_soat", "kt_quy", "gd_dh", rule="all")], {**_fol("tl_kd", "kt_quy"), **_HR_ONLY}),
    ("bhxh", "BHXH", "Nhân sự", [_f("noi_dung", "Nội dung đề xuất", "textarea")],
     [_r("Duyệt BHXH", "gd_kd", "tl_kd", "gd_dh", "kt_quy", rule="all")], {**_fol("kt_quy"), **_HR_ONLY}),
    ("nghi_phep", "Đề xuất nghỉ phép", "Nhân sự",
     [_f("loai", "Loại nghỉ", "select", True, LEAVE_KINDS), _f("tu_ngay", "Từ ngày", "date"), _f("den_ngay", "Đến ngày", "date"),
      _f("buoi", "Nghỉ cả ngày / nửa ngày", "select", False, HALF), {**_f("so_ngay", "Số ngày nghỉ", "number", False), "auto": True},
      _f("ly_do", "Lý do", "textarea")],
     [_s("Trưởng phòng duyệt", "lead", hours=12), _r("Trưởng phòng HCNS", "tp_hcns", hours=12)], _fol("tl_gd")),
    ("thu_khac", "Đề xuất thu khác về nhân sự", "Nhân sự", _PAY, _PAY6, {**_fol("tl_gd"), **_HR_ONLY}),
    ("thu_sang_kien", "Đề xuất thu quỹ sáng kiến – từ bảng lương", "Nhân sự", _FUND_SAL,
     [_r("Trưởng phòng HCNS", "tp_hcns"), _r("Thủ quỹ", "thu_quy")] + [_CHI[0]] +
     [_r("Kế toán quỹ", "kt_quy"), _r("Kế toán trưởng", "ktt"), _r("Giám đốc điều hành", "gd_dh")], {**_fol("tl_gd"), **_HR_ONLY}),
    ("thu_tap_the", "Đề xuất thu quỹ tập thể – từ bảng lương", "Nhân sự", _FUND_SAL,
     [_r("Trưởng phòng HCNS", "tp_hcns"), _r("Người kiểm soát", "kiem_soat"), _r("Thủ quỹ", "thu_quy"),
      _r("Kế toán quỹ", "kt_quy"), _r("Giám đốc điều hành", "gd_dh")], {**_fol("kt_quy"), **_HR_ONLY}),
    ("phat_sinh", "Đề xuất phát sinh", "Chung", [_f("noi_dung", "Nội dung đề xuất", "textarea")], [_s("Ban giám đốc duyệt", "mgr")], {}),
    ("xoa_sua_phieu", "Xoá – sửa phiếu", "Kế toán quỹ",
     [_f("phieu", "Mã phiếu quỹ"), _f("noi_dung", "Nội dung xoá / sửa", "textarea")], _BOTH_GD, _fol("kt_quy")),
    ("ho_tro_khach", "Chi phí hỗ trợ khách", "Bộ phận NVKD",          # tự tạo khi lưu lần Hỗ trợ khách có chi phí (pos.py)
     [_f("loai", "Loại hỗ trợ"), _f("khach", "Khách hàng", "textarea"), _f("ngay", "Ngày hỗ trợ", "date"), _f("so_tien", "Tổng chi phí", "money"),
      _f("noi_dung", "Quà tặng / chi phí", "textarea", False), _f("ma_ho_tro", "Mã lần hỗ trợ", "text", False)],
     [_r("Kế toán bán hàng duyệt", "kt_bh"), _r("Sếp duyệt", "gd_kd")], _SALE_ONLY),
    ("tt_san", "Thanh toán tài khoản quảng cáo sàn", "Vận hành sàn",
     [_f("tai_khoan", "Sàn / tài khoản quảng cáo"), _f("so_tien", "Số tiền", "money"), _f("noi_dung", "Nội dung", "textarea")],
     _PAY_FLOW, {}),
]
DEFAULT_CFG = {"creators": {"depts": [], "users": []}, "followers": {"depts": [], "users": [], "roles": []}, "files_min": 0,
               "files_label": "Chứng từ"}


def seed():
    """Tạo các nhóm mặc định chưa có (không ghi đè chỉnh sửa của quản trị; nhóm đã xoá giữ active=-1 nên không tạo lại)."""
    now = _iso(_now())
    with db.cursor() as con:
        for i, (code, name, cat, fields, flow, cfg) in enumerate(DEFAULT_GROUPS):
            con.execute("""INSERT OR IGNORE INTO rq_groups(code,name,cat,descr,fields,flow,cfg,active,position,updated,updated_by)
                           VALUES(?,?,?,?,?,?,?,?,?,?,'system')""",
                        (code, name, cat, "", json.dumps(fields, ensure_ascii=False), json.dumps(flow, ensure_ascii=False),
                         json.dumps({**DEFAULT_CFG, **cfg}, ensure_ascii=False), 0 if code in OFF else 1, i, now))


def role_map():
    try:
        m = json.loads(db.get_meta("rq_roles") or "{}")
    except ValueError:
        m = {}
    return {k: [str(u) for u in v] for k, v in m.items() if k in ROLES and isinstance(v, list)} if isinstance(m, dict) else {}


def _role_users(keys, ppl, rmap=None, fallback=True):
    """Người giữ các chức danh; chức danh chưa gán người thì dùng người dự phòng (BGĐ, hoặc trưởng phòng Kế toán / HCNS)."""
    rmap, known, out = role_map() if rmap is None else rmap, _known(ppl), []
    for k in keys or []:
        us = [u for u in rmap.get(k) or [] if u in known]
        if not us and fallback and k in _ROLE_FALLBACK:
            t, d = _ROLE_FALLBACK[k]
            us = _boss(ppl) if t == "mgr" else [p["username"] for p in ppl if p["dept"] == d and (t == "dept" or p.get("lead"))]
        out += us
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------------------
# Phiên bản mẫu và bản chụp lúc gửi: sửa mẫu không làm đổi cách hiển thị đề xuất đã gửi
# ---------------------------------------------------------------------------
SNAP = ("name", "cat", "descr", "fields", "flow", "cfg")


def _con_group(con, code):
    return _group_row(con.execute("SELECT * FROM rq_groups WHERE code=?", (code,)).fetchone())


def _version(con, g, who, note=None):
    """Mã phiên bản ứng với nội dung mẫu hiện tại; nội dung chưa từng ghi thì thêm một phiên bản mới."""
    snap = json.dumps({k: g.get(k) for k in SNAP}, ensure_ascii=False, sort_keys=True)
    last = con.execute("SELECT id, no, snap FROM rq_versions WHERE grp=? ORDER BY no DESC LIMIT 1", (g["code"],)).fetchone()
    if last and last["snap"] == snap:
        return last["id"]
    return con.execute("INSERT INTO rq_versions(grp,no,snap,at,by,note) VALUES(?,?,?,?,?,?)",
                       (g["code"], (last["no"] if last else 0) + 1, snap, _iso(_now()), who, note)).lastrowid


def _freeze(con, g, who):
    """Trước khi đổi mẫu: đề xuất đã gửi mà chưa có bản chụp (gửi trước khi có tính năng này) được gắn với mẫu đang dùng."""
    old = con.execute("""SELECT * FROM rq_requests r WHERE grp=? AND round>0
                         AND NOT EXISTS (SELECT 1 FROM rq_rounds x WHERE x.req_id=r.id)""", (g["code"],)).fetchall()
    if old:
        vid = _version(con, g, who)
        for x in old:
            con.execute("""INSERT INTO rq_rounds(req_id,round,at,version_id,title,amount,data,flow,late) VALUES(?,?,?,?,?,?,?,?,1)""",
                        (x["id"], x["round"], x["submitted"], vid, x["title"], x["amount"], x["data"], x["flow"]))


def _apply_group(con, code, x, user, note=None):
    """Xuất bản nội dung mẫu mới: giữ phiên bản cũ, chụp đề xuất cũ, ghi mẫu, thêm phiên bản."""
    g = _con_group(con, code)
    _freeze(con, g, user["username"])
    _version(con, g, user["username"], "Bản đang dùng trước khi sửa")
    _write_group(con, code, x, user)
    return _version(con, _con_group(con, code), user["username"], note)


def _group_row(g):
    g = dict(g)
    g["fields"] = json.loads(g.get("fields") or "[]")
    g["flow"] = json.loads(g.get("flow") or "[]")
    g["cfg"] = {**DEFAULT_CFG, **json.loads(g.get("cfg") or "{}")}
    return g


def groups(all_=False):
    q = "SELECT * FROM rq_groups WHERE active>=0" if all_ else "SELECT * FROM rq_groups WHERE active=1"
    return [_group_row(g) for g in db.rows(q + " ORDER BY position, name")]


def group(code):
    g = db.one("SELECT * FROM rq_groups WHERE code=? AND active>=0", (code,))
    if not g:
        raise HTTPException(404, "Không tìm thấy nhóm đề xuất")
    return _group_row(g)


# ---------------------------------------------------------------------------
# Quyền
# ---------------------------------------------------------------------------
def is_manager(user):
    return can(user, "rq_manage")


def can_create(user, g):
    c = g["cfg"].get("creators") or {}
    if g["active"] != 1 or g["code"] in AUTO_GROUPS:
        return False
    if not (_any(c) or c.get("roles")) or _in(user, c) or is_manager(user):
        return True
    return bool(c.get("roles")) and user["username"] in _role_users(c["roles"], _people(), fallback=False)


def _load(r):
    r = dict(r)
    r["_flow"] = json.loads(r.get("flow") or "[]")
    r["_data"] = json.loads(r.get("data") or "{}")
    r["_picks"] = json.loads(r.get("picks") or "{}")
    r["_followers"] = json.loads(r.get("followers") or "[]")
    return r


def _involved(r):
    return {u for st in r["_flow"] for u in st.get("users") or []}


def can_see(user, r):
    me = user["username"]
    return (is_manager(user) or r["created_by"] == me or me in r["_followers"]
            or r["status"] != "draft" and ((user.get("dept") or "").upper() == BOSS or me in _involved(r)))


def _approved(rid, rnd):
    """{bước: {người đã chấp thuận}} của vòng duyệt hiện tại."""
    out = {}
    for x in db.rows("SELECT stage, who FROM rq_log WHERE req_id=? AND round=? AND action='approve'", (rid, rnd)):
        out.setdefault(x["stage"], set()).add(x["who"])
    return out


def _approved_many(ids):
    """Như _approved cho nhiều đề xuất một lần: {id: {bước: {người}}}."""
    out = {}
    if ids:
        for x in db.rows(f"""SELECT l.req_id, l.stage, l.who FROM rq_log l JOIN rq_requests r ON r.id=l.req_id AND l.round=r.round
                             WHERE l.action='approve' AND l.req_id IN ({','.join('?' * len(ids))})""", ids):
            out.setdefault(x["req_id"], {}).setdefault(x["stage"], set()).add(x["who"])
    return out


def _group_any(code):
    """Nhóm của một đề xuất, kể cả nhóm đã xoá / không còn (để xem lại đề xuất cũ)."""
    return _group_row(db.one("SELECT * FROM rq_groups WHERE code=?", (code,)) or {"code": code, "name": code})


def _waiting(r, ok):
    """Người còn phải duyệt ở bước hiện tại (rỗng khi đề xuất không chờ duyệt)."""
    if r["status"] != "pending" or r["stage"] >= len(r["_flow"]):
        return []
    done = ok.get(r["stage"], set())
    return [u for u in r["_flow"][r["stage"]].get("users") or [] if u not in done]


def _get(rid):
    r = db.one("SELECT * FROM rq_requests WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404, "Không tìm thấy đề xuất")
    return _load(r)


def _check_rev(r, body):
    try:
        stale = body.get("rev") is not None and int(body["rev"]) != int(r["rev"])
    except (TypeError, ValueError):
        stale = True
    if stale:
        raise HTTPException(409, "Đề xuất vừa được người khác cập nhật — tải lại để xem trạng thái mới nhất")


def _need(body, msg, key="note"):
    v = str(body.get(key) or "").strip()
    if not v:
        raise HTTPException(400, msg)
    return v[:2000]


def _log(con, rid, who, action, rnd=None, stage=None, note=None):
    con.execute("INSERT INTO rq_log(req_id,at,who,action,round,stage,note) VALUES(?,?,?,?,?,?,?)",
                (rid, _iso(_now()), who, action, rnd, stage, note))


def _save(con, r):
    """Ghi đề xuất, chỉ khi chưa ai ghi chen (rev không đổi từ lúc đọc) — hai người duyệt bấm cùng lúc thì người sau được báo tải lại."""
    old = int(r.get("rev") or 0)
    r["rev"] = old + 1
    r["updated"] = _iso(_now())
    cur = con.execute("""UPDATE rq_requests SET title=?, data=?, amount=?, status=?, round=?, stage=?, flow=?, picks=?, followers=?,
                   submitted=?, stage_at=?, due=?, closed=?, updated=?, rev=? WHERE id=? AND rev=?""",
                (r["title"], json.dumps(r["_data"], ensure_ascii=False), r.get("amount"), r["status"], r["round"], r["stage"],
                 json.dumps(r["_flow"], ensure_ascii=False), json.dumps(r["_picks"], ensure_ascii=False),
                 json.dumps(r["_followers"], ensure_ascii=False), r.get("submitted"), r.get("stage_at"), r.get("due"),
                 r.get("closed"), r["updated"], r["rev"], r["id"], old))
    if not cur.rowcount:
        raise HTTPException(409, "Đề xuất vừa được người khác cập nhật — tải lại để xem trạng thái mới nhất")


def _set_live(request, text, notify):
    request.state.live = {"text": text, "target": None, "notify": [n for n in dict.fromkeys(notify) if n], "area": "rq"}


def _ask(request, r, to, grp=None):
    """Báo người duyệt của bước đầu khi đề xuất vừa được gửi / gửi lại. grp: nhóm tự tạo, gửi từ trang gốc (auto_submit)."""
    if to:
        _set_live(request, f"{r['code']}: chờ bạn duyệt · {r['title'][:80]}", to)
        _live_src(request, grp)            # khu vực 'rq' vừa thay khu vực của trang gốc (VD lưu Hỗ trợ khách: 'pos') → báo lại trang đó


def _live_src(request, grp):
    """Đề xuất tự tạo (AUTO_LIVE) vừa gửi / được duyệt / trả lại / từ chối / rút: báo thêm khu vực của trang gốc. Mỗi thao tác ghi, middleware
    (main.backup_after_write) chỉ phát một sự kiện, ở đây là 'rq' để báo người duyệt / người tạo — thiếu bước này thì người đang xem Sự kiện ›
    Lặp lại › Hỗ trợ khách không thấy nút "Có cập nhật mới" (nhãn Chờ duyệt / Đã duyệt chi phí cũ đi) và Tổng quan giữ số KPI nhớ tạm
    (dash._CLEAR_AREAS). Người thao tác là người bấm (không phải người đứng tên đề xuất); không chữ nên không ghi chuông."""
    a = AUTO_LIVE.get(grp)
    if not a or request is None:
        return
    try:
        from . import live
        u = getattr(request.state, "user", None) or {}
        live.emit(a, u.get("username"), u.get("display_name"))
    except Exception:
        pass


def _clean_picks(picks):
    return {str(k): [str(u) for u in v][:20] for k, v in (picks or {}).items() if isinstance(v, list)} if isinstance(picks, dict) else {}


def _people():
    """Tài khoản đang mở. "Trưởng phòng" = có quyền Quản lý giao việc, hoặc thuộc nhóm quyền Trưởng nhóm sale
    (nhóm này mặc định không có quyền đó, nên đề xuất của sale từng bỏ qua bước trưởng phòng)."""
    team = {x["username"] for x in db.rows("SELECT username FROM crm_users WHERE role='lead'")}
    return [{**p, "lead": p.get("lead") or p["username"] in team} for p in people()]


def _known(ppl):
    return {p["username"] for p in ppl} | {config.ADMIN_USER}


def _boss(ppl):
    return [p["username"] for p in ppl if p["dept"] == BOSS] or [config.ADMIN_USER]


def _stand_in(me, ppl):
    """Người duyệt thay khi người tạo là người duyệt duy nhất của một bước: BGĐ khác, không có thì quản trị."""
    return [u for u in _boss(ppl) if u != me] or ([config.ADMIN_USER] if me != config.ADMIN_USER else [])


# ---------------------------------------------------------------------------
# Ô nhập và chuỗi duyệt của một đề xuất
# ---------------------------------------------------------------------------
def _num(v):
    s = re.sub(r"[^\d,.\-]", "", str(v))
    if "," in s:                                            # 1.500.000,5 → dấu chấm ngăn nghìn, dấu phẩy thập phân
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") != 1 or len(s.split(".")[1]) == 3:    # 2.000.000 / 1.000 → ngăn nghìn; 0.5 / 1.25 → thập phân
        s = s.replace(".", "")
    try:
        n = float(s)
    except ValueError:
        return None
    return int(n) if n == int(n) else n


def _main_key(g):
    """Ô số tiền chính của đề xuất: ô quy tắc nguồn chi chỉ định, không thì "so_tien", không nữa thì ô tiền đầu tiên."""
    p, money = pay.rule(g), [f["key"] for f in g["fields"] if f["type"] == "money"]
    return p["amount"] if p else "so_tien" if "so_tien" in money else money[0] if money else None


def _values(g, given, submit, ppl, keep=False):
    """Làm sạch giá trị các ô theo mẫu của nhóm. Bản nháp được thiếu ô bắt buộc; gửi duyệt thì phải đủ.
    Nguồn chi sai quy tắc: lưu nháp thì bỏ khỏi nháp, trừ khi sắp gửi ngay (keep) — để bước gửi báo lỗi rõ."""
    out, amount, known = {}, None, _known(ppl)
    p, main = pay.rule(g), _main_key(g)
    strict = main if p or main == "so_tien" else None      # tiền đề nghị thanh toán / thu chi: đồng nguyên dương, không đoán
    for f in g["fields"]:
        raw = given.get(f["key"]) if isinstance(given, dict) else None
        v = "" if raw is None else str(raw).strip()[:4000]
        if v and f["key"] == strict:
            v = pay.parse_vnd(raw)
            if v is None:
                raise HTTPException(400, f"Ô \"{f['label']}\" phải là số tiền VND nguyên dương, VD 2000000 hoặc 2.000.000")
            amount = v
        elif v and f["type"] in ("money", "number"):
            n = _num(v)
            if n is None:
                raise HTTPException(400, f"Ô \"{f['label']}\" phải là số")
            v = n
            if f["key"] == main:
                amount = n
        elif v and f["type"] == "account":
            if not re.fullmatch(r"[1-9][0-9]{0,8}", v):
                raise HTTPException(400, f"Ô \"{f['label']}\": chọn một tài khoản trong danh sách")
            v = int(v)
        elif v and f["type"] == "vat" and v not in pay.VAT:
            raise HTTPException(400, f"Ô \"{f['label']}\": chọn Có hoặc Không")
        elif v and f["type"] == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise HTTPException(400, f"Ô \"{f['label']}\" phải là ngày")
        elif v and f["type"] == "select" and v not in (f.get("opts") or []):
            raise HTTPException(400, f"Ô \"{f['label']}\": chọn một giá trị trong danh sách")
        elif v and f["type"] == "user" and v not in known:
            raise HTTPException(400, f"Ô \"{f['label']}\": tài khoản không tồn tại")
        if submit and f.get("req") and v in ("", None) and f["type"] != "account":      # nguồn chi: báo kèm quy tắc ở dưới
            raise HTTPException(400, f"Chưa nhập \"{f['label']}\"")
        if v not in ("", None):
            out[f["key"]] = v
    for k in [k for k in out if k.startswith("tu_") and "den_" + k[3:] in out]:
        if out["den_" + k[3:]] < out[k]:
            names = {f["key"]: f["label"] for f in g["fields"]}
            raise HTTPException(400, f"\"{names['den_' + k[3:]]}\" phải sau hoặc bằng \"{names[k]}\"")
    if any(f["key"] == "so_ngay" and f.get("auto") for f in g["fields"]):
        out.pop("so_ngay", None)
        n = _leave_days(out.get("tu_ngay"), out.get("den_ngay"), out.get("buoi"))
        if n:
            out["so_ngay"] = n
    if p:
        with db.cursor() as con:
            pay.apply(p, g["fields"], out, submit, keep, pay.load(con))
    return out, amount


def _leave_days(a, b, half):
    """Số ngày nghỉ: đếm từ ngày đến ngày, bỏ Chủ nhật; nghỉ nửa ngày = 0,5 (chỉ khi nghỉ đúng một ngày)."""
    if not (a and b):
        return None
    from datetime import date, timedelta
    d0, d1 = date.fromisoformat(a), date.fromisoformat(b)
    if half and half != HALF[0]:
        if d0 != d1:
            raise HTTPException(400, "Nghỉ nửa ngày chỉ chọn khi Từ ngày và Đến ngày là cùng một ngày")
        return 0.5
    n = sum((d0 + timedelta(i)).weekday() != 6 for i in range((d1 - d0).days + 1))
    return n or None


def _pick_pool(w, ppl):
    """Người tạo được chọn ai cho bước "người tạo tự chọn": danh sách cài sẵn, hoặc cả một phòng, hoặc mọi người."""
    if w.get("users"):
        return list(w["users"])
    if w.get("roles"):
        return _role_users(w["roles"], ppl)
    if w.get("dept"):
        return [p["username"] for p in ppl if p["dept"] == w["dept"]]
    return [p["username"] for p in ppl]


def _resolve(g, creator, picks, ppl, dry=False, data=None):
    """Chốt người duyệt từng bước lúc gửi. Không ai tự duyệt đề xuất của mình: người tạo bị bỏ khỏi bước có người khác
    duyệt; là người duyệt duy nhất thì BGĐ (hoặc quản trị) duyệt thay. Bước "trưởng phòng" mà phòng không có trưởng
    phòng (hoặc người tạo chính là trưởng phòng) thì bỏ qua. Trưởng phòng tạo đề xuất thì bỏ qua bước kiểm tra của
    chính phòng mình (VD trưởng phòng HCNS: chuyển thẳng Kế toán) — trừ bước cuối (VD Kế toán xác nhận đã chi).
    Bước chưa có người duyệt (chưa gán chức danh, phòng chưa có ai…) thì mặc định sếp duyệt. Hai bước liền nhau cùng người duyệt thì gộp làm một.
    Bước "trưởng phòng" có chọn phòng thì là trưởng phòng của phòng đó (VD HCNS, Kế toán), không thì của phòng người tạo.
    Bước "theo ô chọn": người duyệt theo giá trị ô đã chọn (VD Người chi theo Tài khoản chi); giá trị chưa gán người thì cả phòng dự phòng.
    dry: chỉ kiểm nhóm có gửi được không (bước "người tạo tự chọn" chưa cần chọn)."""
    me, dept, known, out, rmap = creator["username"], (creator.get("dept") or "").upper(), _known(ppl), [], role_map()
    head = any(p["username"] == me and p.get("lead") for p in ppl)
    last = len(g["flow"]) - 1
    for i, st in enumerate(g["flow"]):
        w, typ = st.get("who") or {}, (st.get("who") or {}).get("type")
        if typ == "dept" and head and i < last and dept and (w.get("dept") or "").upper() == dept:
            continue
        if typ == "role":
            users = _role_users(w.get("roles"), ppl, rmap)
        elif typ == "user":
            users = [u for u in w.get("users") or [] if u in known]
        elif typ == "dept":
            users = [p["username"] for p in ppl if p["dept"] == (w.get("dept") or "").upper()]
        elif typ == "lead":
            d = (w.get("dept") or "").upper() or dept
            users = [p["username"] for p in ppl if p.get("lead") and d and p["dept"] == d]
        elif typ == "field":
            mp = w.get("map") or {}
            if dry:
                users = [u for v in mp.values() for u in v if u in known]
            else:
                users = [u for u in mp.get(str((data or {}).get(w.get("field")) or ""), []) if u in known]
            if not users:
                users = [p["username"] for p in ppl if p["dept"] == (w.get("dept") or "").upper()]
        elif typ == "mgr":
            users = _boss(ppl)
        else:      # pick
            pool = set(_pick_pool(w, ppl))
            users = [u for u in (pool if dry else picks.get(str(i)) or []) if u in pool and u != me]
            if not users and not dry and pool - {me}:
                raise HTTPException(400, f"Chọn người duyệt cho bước \"{st['name']}\"")
            if pool == {me}:
                users = [me]    # chỉ có chính người tạo trong danh sách: coi như bước của mình (danh sách rỗng: sếp duyệt thay)
        users = list(dict.fromkeys(users))
        others = [u for u in users if u != me]
        if typ == "lead" and not others or typ in ("role", "pick") and users and not others and i < last:
            continue          # như Base: bước của chính người tạo (VD trưởng phòng HCNS ở bước Người kiểm soát) coi như đã duyệt
        sub = not others        # bước chưa có ai duyệt, hoặc chỉ có chính người tạo: sếp (BGĐ, không có thì quản trị) duyệt thay
        users = others or _stand_in(me, ppl)
        if not users:
            raise HTTPException(400, f"Bước \"{st['name']}\" chưa có người duyệt — báo quản trị cài lại nhóm đề xuất")
        step = {"name": st["name"] + (" (duyệt thay)" if sub else ""), "rule": st.get("rule") if st.get("rule") in RULES else "any",
                "hours": st.get("hours") or 0, "users": users}
        if dry and typ in ("pick", "field") and not sub:
            step["pick"] = typ          # "pick": người tạo chọn ở form; "field": theo ô đã chọn
        if out and set(out[-1]["users"]) == set(users):
            if out[-1]["name"].endswith(" (duyệt thay)") and not sub:
                out[-1] = step                     # gộp: giữ tên bước thật thay cho bước duyệt thay
            continue
        out.append(step)
    if not out:
        raise HTTPException(400, "Nhóm đề xuất chưa có người duyệt — báo quản trị cài lại nhóm đề xuất")
    return out


def _gap(g, user, ppl):
    """(lý do nhóm chưa gửi được với người này, chuỗi duyệt dự kiến) — báo ngay lúc chọn nhóm, khỏi đợi bấm Gửi.
    Chuỗi duyệt cho người tạo thấy trước tên người duyệt từng bước (bước "người tạo chọn" / "theo ô chọn" ghi pick)."""
    try:
        flow = _resolve(g, user, {}, ppl, dry=True)
        p = pay.rule(g)
        if p:
            with db.cursor() as con:
                miss = pay.gaps(p, pay.load(con))
            if len(miss) == 3:
                return "Chưa cấu hình tài khoản nguồn chi", flow
        return "", flow
    except HTTPException as e:
        return e.detail, []


def _enter(r, i, now=None, hol=None):
    now = now or _now()
    st = r["_flow"][i]
    r["stage"], r["stage_at"] = i, _iso(now)
    r["due"] = _iso(add_work(now, float(st["hours"]), _holidays() if hol is None else hol)) if st.get("hours") else None


def _files_count(rid):
    return db.one("SELECT COUNT(*) n FROM rq_files WHERE req_id=? AND removed IS NULL", (rid,))["n"]


def _submit(con, r, g, user, ppl):
    """Gửi (hoặc gửi lại) đề xuất: kiểm đủ ô bắt buộc và chứng từ, chốt người duyệt, bắt đầu vòng duyệt mới từ bước đầu."""
    if g["active"] != 1:
        raise HTTPException(400, "Nhóm đề xuất đang tạm đóng")
    before, now = dict(r["_data"]), _iso(_now())
    r["_data"], r["amount"] = _values(g, r["_data"], True, ppl)
    need = int(g["cfg"].get("files_min") or 0)
    if need and _files_count(r["id"]) < need:
        raise HTTPException(400, f"Cần đính kèm ít nhất {need} file {g['cfg'].get('files_label') or 'chứng từ'}")
    r["_flow"] = _resolve(g, user, r["_picks"], ppl, data=r["_data"])
    was = r["status"]
    r["round"] = int(r.get("round") or 0) + 1
    r["status"], r["closed"] = "pending", None
    r["submitted"] = now
    _enter(r, 0)
    _save(con, r)
    live = _con_group(con, g["code"])          # đã giữ khoá ghi: mẫu không đổi được nữa cho tới khi gửi xong
    if any(live[k] != g[k] for k in SNAP):
        raise HTTPException(409, "Mẫu đề xuất vừa được cập nhật — tải lại rồi gửi")
    accts, p = pay.load(con), pay.rule(g)
    if p and r["_data"].get(p["src"]) not in pay.options(p, r["_data"].get(p["vat"]), r["_data"].get(p["amount"]), accts)[0]:
        raise HTTPException(409, "Tài khoản nguồn chi vừa thay đổi — tải lại rồi chọn lại")
    _changes(con, r, user["username"], g["fields"], before, r["_data"], accts, r["round"] - 1)
    src = pay.source(p, r["_data"], accts) if p else None
    con.execute("INSERT INTO rq_rounds(req_id,round,at,version_id,title,amount,data,flow,source) VALUES(?,?,?,?,?,?,?,?,?)",
                (r["id"], r["round"], now, _version(con, live, user["username"]), r["title"], r["amount"],
                 json.dumps(r["_data"], ensure_ascii=False), json.dumps(r["_flow"], ensure_ascii=False),
                 json.dumps(src, ensure_ascii=False) if src else None))
    _log(con, r["id"], user["username"], "resubmit" if was == "returned" else "submit", r["round"], 0)
    return r["_flow"][0]["users"]


def _changes(con, r, who, fields, old, new, accts, rnd, titles=None):
    """Ghi giá trị trước / sau của các ô vừa đổi (không có API sửa hay xoá các dòng này)."""
    ch = pay.diff(fields, old, new, accts)
    if titles and titles[0] != titles[1]:
        ch.insert(0, {"k": "title", "l": "Tiêu đề", "t": "text", "o": titles[0], "n": titles[1]})
    if ch:
        con.execute("INSERT INTO rq_changes(req_id,round,at,who,changes) VALUES(?,?,?,?,?)",
                    (r["id"], rnd, _iso(_now()), who, json.dumps(ch, ensure_ascii=False)))


def _followers(g, given, ppl):
    known = _known(ppl)
    f = g["cfg"].get("followers") or {}
    base = [p["username"] for p in ppl if _in(p, f)] if _any(f) else []
    base += _role_users(f.get("roles"), ppl, fallback=False)
    return list(dict.fromkeys(base + [u for u in (given or []) if u in known]))[:50]


def _name_of(ppl):
    m = {p["username"]: p["name"] for p in ppl}
    m.setdefault(config.ADMIN_USER, "Quản trị")
    return m


# ---------------------------------------------------------------------------
# Danh sách
# ---------------------------------------------------------------------------
def _item(r, g, me, ok, now):
    flow = r["_flow"]
    st = flow[r["stage"]] if r["status"] == "pending" and r["stage"] < len(flow) else None
    wait = _waiting(r, ok) if st else []
    return {"id": r["id"], "code": r["code"], "grp": r["grp"], "grp_name": g["name"] if g else r["grp"], "title": r["title"],
            "amount": r.get("amount"), "status": r["status"], "created_by": r["created_by"], "created": r["created"],
            "updated": r.get("updated"), "closed": r.get("closed"), "due": r.get("due") if st else None,
            "over": bool(st and r.get("due") and _dt(r["due"]) < now),
            "left": int((_dt(r["due"]) - now).total_seconds() // 60) if st and r.get("due") else None,
            "turn": me in wait, "stage": r["stage"], "stages": len(flow), "stage_name": st["name"] if st else "",
            "waiting": wait, "follow": me in r["_followers"]}


@router.get("")
def overview(box: str = "todo", grp: str = "", q: str = "", user=Depends(current_user)):
    ppl, me, now = _people(), user["username"], _now()
    mgr = is_manager(user)
    gs = groups(all_=True)
    by = {g["code"]: g for g in gs}
    rows = [_load(r) for r in db.rows("SELECT * FROM rq_requests ORDER BY COALESCE(updated, created) DESC LIMIT 3000")]
    rows = [r for r in rows if can_see(user, r)]
    oks = _approved_many([r["id"] for r in rows if r["status"] == "pending"])
    items = [_item(r, by.get(r["grp"]), me, oks.get(r["id"], {}), now) for r in rows]
    todo, cnt = {}, {}
    for it in items:
        todo[it["grp"]] = todo.get(it["grp"], 0) + it["turn"]
        cnt[it["grp"]] = cnt.get(it["grp"], 0) + (it["status"] in OPEN)
    counts = {"todo": sum(todo.values()), "mine": sum(1 for it in items if it["created_by"] == me and it["status"] in OPEN),
              "follow": sum(1 for it in items if it["follow"] and it["status"] in OPEN)}
    sel = {"todo": lambda it: it["turn"], "mine": lambda it: it["created_by"] == me,
           "follow": lambda it: it["follow"]}.get(box, lambda it: True)
    ql = q.strip().lower()
    items = [it for it in items if sel(it) and (not grp or it["grp"] == grp)
             and (not ql or ql in f"{it['code']} {it['title']}".lower())][:500]
    names = _name_of(ppl)
    with db.cursor() as con:
        accts = pay.load(con)
    drafts = {d["grp"]: d for d in db.rows("SELECT * FROM rq_drafts")} if mgr else {}
    vers = {v["grp"]: v for v in db.rows("SELECT grp, MAX(no) no, MAX(id) id FROM rq_versions GROUP BY grp")} if mgr else {}
    out_groups = []
    for g in gs:
        if g["active"] != 1 and not mgr:
            continue
        x = {"code": g["code"], "name": g["name"], "cat": g["cat"] or "Khác", "active": g["active"], "mine": todo.get(g["code"], 0),
             "open": cnt.get(g["code"], 0), "can_create": can_create(user, g)}
        if x["can_create"] and g["active"] == 1:
            x["gap"], chain = _gap(g, user, ppl)
            x["chain"] = [{"name": st["name"], "users": [] if st.get("pick") else st["users"], "pick": st.get("pick") or False} for st in chain]
        if x["can_create"] or mgr:
            flow = [dict(st, who=dict(st["who"], pool=_pick_pool(st["who"], ppl))) if st["who"].get("type") == "pick" and not mgr else st for st in g["flow"]]
            x.update(descr=g["descr"] or "", fields=g["fields"], flow=flow,
                     cfg={k: g["cfg"][k] for k in ("files_min", "files_label")} if not mgr else g["cfg"])
            if pay.rule(g):
                x["pay"] = pay.view(pay.rule(g), accts)
        if mgr:
            dr, vr = drafts.get(g["code"]), vers.get(g["code"])
            x["ver"] = vr["no"] if vr else 0
            if dr:
                x["draft"] = {**json.loads(dr["snap"]), "rev": dr["rev"], "updated": dr["updated"], "by": dr["updated_by"],
                              "stale": bool(vr) and dr["base"] != vr["id"]}
            x["total"] = db.one("SELECT COUNT(*) n FROM rq_requests WHERE grp=?", (g["code"],))["n"]
        out_groups.append(x)
    return {"items": items, "groups": out_groups, "counts": counts, "manage": mgr, "me": me, "names": names,
            "people": [{"username": p["username"], "name": p["name"], "dept": p["dept"]} for p in ppl],
            "field_types": FIELD_TYPES, "pay_types": pay.PAY_TYPES, "who": WHO, "rules": RULES, "status": STATUS, "roles": ROLES,
            **({"role_map": role_map()} if mgr else {})}


@router.post("/roles")
def save_roles(body: dict, user=Depends(current_user)):
    """Bảng Chức danh duyệt: ai giữ chức danh nào (dùng chung cho mọi nhóm đề xuất)."""
    _need_mgr(user)
    known, mp = _known(_people()), body.get("map") if isinstance(body.get("map"), dict) else {}
    out = {k: list(dict.fromkeys(u for u in v if u in known))[:10] for k, v in mp.items() if k in ROLES and isinstance(v, list)}
    db.set_meta("rq_roles", json.dumps({k: v for k, v in out.items() if v}, ensure_ascii=False))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Tài khoản nguồn chi (quyền Quản lý đề xuất). Danh sách chỉ có số đã che; số đầy đủ chỉ trả khi mở form sửa một tài khoản.
# ---------------------------------------------------------------------------
def _acct_used():
    """{id tài khoản: [tên mẫu đang bật quy tắc có dùng tài khoản đó]}"""
    out = {}
    for g in groups(all_=True):
        p = pay.rule(g)
        for i in dict.fromkeys([*(p.get("company") or []), p.get("a"), p.get("b")]) if p else []:
            if i:
                out.setdefault(i, []).append(g["name"])
    return out


@router.get("/accounts")
def accounts(user=Depends(current_user)):
    _need_mgr(user)
    with db.cursor() as con:
        accts = pay.load(con)
    used = _acct_used()
    return {"items": [{**pay.public(a), "used": used.get(a["id"], [])} for a in accts.values()], "kinds": pay.KINDS}


@router.get("/accounts/{aid}")
def account(aid: int, user=Depends(current_user)):
    _need_mgr(user)
    with db.cursor() as con:
        return pay.full(pay.get(pay.load(con), aid))


def _acct_write(fn):
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")          # đọc – sửa – ghi cả danh mục trong một giao dịch: hai người lưu cùng lúc không mất dòng
        return {"ok": True, **pay.public(fn(con))}


@router.post("/accounts")
def add_account(body: dict, user=Depends(current_user)):
    _need_mgr(user)
    return _acct_write(lambda con: pay.save(con, body, user["username"], _iso(_now())))


@router.post("/accounts/{aid}")
def edit_account(aid: int, body: dict, user=Depends(current_user)):
    _need_mgr(user)
    return _acct_write(lambda con: pay.save(con, body, user["username"], _iso(_now()), aid))


@router.post("/accounts/{aid}/state")
def account_state(aid: int, body: dict, user=Depends(current_user)):
    """Ngừng dùng / dùng lại. Không có xoá: đề xuất cũ còn tham chiếu tới tài khoản."""
    _need_mgr(user)
    return {**_acct_write(lambda con: pay.set_active(con, aid, body, user["username"], _iso(_now()))), "used": _acct_used().get(aid, [])}


# ---------------------------------------------------------------------------
# Cài đặt nhóm đề xuất (quyền Quản lý đề xuất)
# ---------------------------------------------------------------------------
def _need_mgr(user):
    if not is_manager(user):
        raise HTTPException(403, "Cần quyền Quản lý đề xuất")


def _grp(w):
    w = w if isinstance(w, dict) else {}
    return {"depts": [str(d).upper()[:20] for d in w.get("depts") or []][:20], "users": [str(u)[:60] for u in w.get("users") or []][:100],
            "roles": [k for k in w.get("roles") or [] if k in ROLES][:12]}


def _clean_fields(fields):
    out, keys = [], set()
    for f in (fields or [])[:40]:
        label = str(f.get("label") or "").strip()[:120]
        if not label:
            raise HTTPException(400, "Ô nhập chưa có tên")
        typ = f.get("type") if f.get("type") in FIELD_TYPES or f.get("type") in pay.PAY_TYPES else "text"
        key = re.sub(r"[^a-z0-9_]", "", str(f.get("key") or "")) or slug(label)
        while key in keys:
            key += "_"
        keys.add(key)
        x = {"key": key, "label": label, "type": typ, "req": bool(f.get("req"))}
        if key == "so_ngay" and f.get("auto"):
            x["auto"] = True          # Số ngày nghỉ: máy tự tính từ Từ ngày / Đến ngày / nửa ngày
        if typ == "select":
            opts = list(dict.fromkeys(str(o).strip()[:80] for o in f.get("opts") or [] if str(o).strip()))[:50]
            if not opts:
                raise HTTPException(400, f"Ô \"{label}\" chưa có lựa chọn")
            x["opts"] = opts
        out.append(x)
    return out


def _clean_flow(flow):
    out = []
    for st in (flow or [])[:10]:
        name = str(st.get("name") or "").strip()[:80]
        if not name:
            raise HTTPException(400, "Bước duyệt chưa có tên")
        w = st.get("who") if isinstance(st.get("who"), dict) else {}
        typ = w.get("type") if w.get("type") in WHO else "mgr"
        who = {"type": typ, "dept": str(w.get("dept") or "").upper()[:20], "users": [str(u)[:60] for u in w.get("users") or []][:30]}
        if typ in ("role", "pick"):
            roles = [k for k in dict.fromkeys(w.get("roles") or []) if k in ROLES][:8]
            if roles:
                who["roles"] = roles
            elif typ == "role":
                raise HTTPException(400, f"Bước \"{name}\": chọn chức danh duyệt")
        if typ == "field":
            mp = w.get("map") if isinstance(w.get("map"), dict) else {}
            who["field"] = str(w.get("field") or "")[:60]
            who["map"] = {str(k)[:80]: [str(u)[:60] for u in v][:10] for k, v in list(mp.items())[:50] if isinstance(v, list) and v}
        if typ == "dept" and not who["dept"]:
            raise HTTPException(400, f"Bước \"{name}\": chọn phòng ban duyệt")
        if typ == "user" and not who["users"]:
            raise HTTPException(400, f"Bước \"{name}\": chọn người duyệt")
        try:
            hours = max(0.0, min(720.0, float(st.get("hours") or 0)))
        except (TypeError, ValueError):
            hours = 0.0
        out.append({"name": name, "who": who, "rule": st.get("rule") if st.get("rule") in RULES else "any",
                    "hours": int(hours) if hours == int(hours) else hours})
    if not out:
        raise HTTPException(400, "Nhóm đề xuất cần ít nhất một bước duyệt")
    return out


def _clean(body):
    name = str(body.get("name") or "").strip()[:120]
    if not name:
        raise HTTPException(400, "Nhập tên nhóm đề xuất")
    c = body.get("cfg") if isinstance(body.get("cfg"), dict) else {}
    try:
        fmin = max(0, min(20, int(c.get("files_min") or 0)))
    except (TypeError, ValueError):
        fmin = 0
    cfg = {"creators": _grp(c.get("creators")), "followers": _grp(c.get("followers")), "files_min": fmin,
           "files_label": str(c.get("files_label") or "Chứng từ").strip()[:60] or "Chứng từ"}
    fields, flow = _clean_fields(body.get("fields")), _clean_flow(body.get("flow"))
    with db.cursor() as con:
        rule = pay.clean_rule(c.get("pay"), fields, pay.load(con))
    if rule:
        cfg["pay"] = rule
    sel = {f["key"]: f for f in fields if f["type"] == "select"}
    for st in flow:
        w = st["who"]
        if w["type"] == "field":
            f = sel.get(w["field"])
            if not f:
                raise HTTPException(400, f"Bước \"{st['name']}\": chọn ô chọn dùng để chia người duyệt (lưu ô mới trước rồi mới chọn được)")
            w["map"] = {k: v for k, v in w["map"].items() if k in f["opts"]}
    return {"name": name, "cat": str(body.get("cat") or "").strip()[:80] or "Khác", "descr": str(body.get("descr") or "").strip()[:3000],
            "fields": fields, "flow": flow, "cfg": cfg}


def _write_group(con, code, x, user, new=False, active=1):
    vals = (x["name"], x["cat"], x["descr"], json.dumps(x["fields"], ensure_ascii=False), json.dumps(x["flow"], ensure_ascii=False),
            json.dumps(x["cfg"], ensure_ascii=False), _iso(_now()), user["username"])
    if new:
        pos = (con.execute("SELECT MAX(position) m FROM rq_groups").fetchone()["m"] or 0) + 1
        con.execute("""INSERT INTO rq_groups(name,cat,descr,fields,flow,cfg,updated,updated_by,code,active,position)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""", vals + (code, active, pos))
    else:
        con.execute("UPDATE rq_groups SET name=?, cat=?, descr=?, fields=?, flow=?, cfg=?, updated=?, updated_by=? WHERE code=?",
                    vals + (code,))


def _new_group(x, user, active=1, note=None):
    code = base = slug(x["name"])
    n = 1
    while db.one("SELECT 1 FROM rq_groups WHERE code=?", (code,)):
        n += 1
        code = f"{base}_{n}"
    with db.cursor() as con:
        _write_group(con, code, x, user, new=True, active=active)
        _version(con, _con_group(con, code), user["username"], note)
    return code


@router.post("/groups")
def add_group(body: dict, user=Depends(current_user)):
    """Thêm mẫu. closed: tạo ở trạng thái tạm đóng (lưu nháp mẫu mới, chưa ai tạo đề xuất được)."""
    _need_mgr(user)
    return {"ok": True, "code": _new_group(_clean(body), user, 0 if body.get("closed") else 1)}


@router.post("/groups/{code}")
def save_group(code: str, body: dict, user=Depends(current_user)):
    """Lưu và xuất bản ngay (không qua nháp)."""
    _need_mgr(user)
    group(code)
    x = _clean(body)
    with db.cursor() as con:
        _apply_group(con, code, x, user)
    return {"ok": True}


@router.post("/groups/{code}/copy")
def copy_group(code: str, user=Depends(current_user)):
    """Sao chép mẫu: bản sao tạm đóng, quản trị sửa rồi tự mở."""
    _need_mgr(user)
    g = group(code)
    x = {**{k: g[k] for k in SNAP}, "descr": g["descr"] or "", "name": (g["name"] or "")[:108] + " (bản sao)"}
    return {"ok": True, "code": _new_group(x, user, 0, f"Sao chép từ {g['name']}")}


def _draft(code):
    return db.one("SELECT * FROM rq_drafts WHERE grp=?", (code,))


def _draft_rev(d, body):
    if (d["rev"] if d else 0) != (body.get("rev") or 0):
        raise HTTPException(409, "Nháp vừa được người khác sửa — tải lại để xem bản mới nhất")


def _put_draft(con, code, x, user, d):
    base = d["base"] if d else _version(con, _con_group(con, code), user["username"], "Bản đang dùng")
    con.execute("""INSERT INTO rq_drafts(grp,snap,base,rev,updated,updated_by) VALUES(?,?,?,1,?,?)
                   ON CONFLICT(grp) DO UPDATE SET snap=excluded.snap, rev=rq_drafts.rev+1, updated=excluded.updated,
                   updated_by=excluded.updated_by""", (code, json.dumps(x, ensure_ascii=False), base, _iso(_now()), user["username"]))


@router.post("/groups/{code}/draft")
def save_draft(code: str, body: dict, user=Depends(current_user)):
    """Lưu nháp cấu hình: mẫu đang dùng không đổi cho tới khi xuất bản. discard: bỏ nháp."""
    _need_mgr(user)
    group(code)
    d = _draft(code)
    _draft_rev(d, body)
    x = None if body.get("discard") else _clean(body)
    with db.cursor() as con:
        if x is None:
            con.execute("DELETE FROM rq_drafts WHERE grp=?", (code,))
        else:
            _put_draft(con, code, x, user, d)
    return {"ok": True, "rev": 0 if x is None else (d["rev"] if d else 0) + 1}


@router.post("/groups/{code}/publish")
def publish(code: str, body: dict, user=Depends(current_user)):
    """Xuất bản nháp thành phiên bản mới. Đề xuất đã gửi vẫn hiển thị và duyệt theo phiên bản cũ."""
    _need_mgr(user)
    group(code)
    d = _draft(code)
    if not d:
        raise HTTPException(400, "Mẫu chưa có nháp để xuất bản")
    _draft_rev(d, body)
    x = _clean(json.loads(d["snap"]))          # kiểm lại: tài khoản trong nháp có thể đã đổi loại từ lúc lưu
    with db.cursor() as con:
        con.execute("BEGIN IMMEDIATE")
        if _version(con, _con_group(con, code), user["username"]) != d["base"]:
            raise HTTPException(409, "Mẫu đã có phiên bản khác xuất bản sau khi tạo nháp này — bỏ nháp rồi sửa lại từ bản đang dùng")
        vid = _apply_group(con, code, x, user, str(body.get("note") or "").strip()[:300] or None)
        con.execute("DELETE FROM rq_drafts WHERE grp=?", (code,))
        no = con.execute("SELECT no FROM rq_versions WHERE id=?", (vid,)).fetchone()["no"]
    return {"ok": True, "no": no}


@router.get("/groups/{code}/versions")
def versions(code: str, user=Depends(current_user)):
    _need_mgr(user)
    group(code)
    rows = db.rows("SELECT id, no, at, by, note, snap FROM rq_versions WHERE grp=? ORDER BY no DESC LIMIT 100", (code,))
    used = {x["version_id"]: x["n"] for x in db.rows("""SELECT version_id, COUNT(DISTINCT req_id) n FROM rq_rounds WHERE version_id IN
            (SELECT id FROM rq_versions WHERE grp=?) GROUP BY version_id""", (code,))}
    out = []
    for i, v in enumerate(rows):
        s = json.loads(v["snap"])
        out.append({"id": v["id"], "no": v["no"], "at": v["at"], "by": v["by"], "note": v["note"], "current": i == 0, "used": used.get(v["id"], 0),
                    "fields": len(s["fields"]), "steps": [st["name"] for st in s["flow"]], "pay": bool((s["cfg"].get("pay") or {}).get("on"))})
    return {"items": out}


@router.post("/groups/{code}/versions/{vid}/draft")
def version_to_draft(code: str, vid: int, body: dict, user=Depends(current_user)):
    """Lấy lại một phiên bản cũ vào nháp để xem rồi xuất bản lại."""
    _need_mgr(user)
    group(code)
    v = db.one("SELECT snap FROM rq_versions WHERE id=? AND grp=?", (vid, code))
    if not v:
        raise HTTPException(404, "Không tìm thấy phiên bản")
    d = _draft(code)
    _draft_rev(d, body)
    x = _clean(json.loads(v["snap"]))
    with db.cursor() as con:
        _put_draft(con, code, x, user, d)
    return {"ok": True}


@router.post("/preview")
def preview(body: dict, user=Depends(current_user)):
    """Xem trước cấu hình đang sửa (chưa lưu) dưới vai một tài khoản: có tạo được không, ai duyệt, quy tắc nguồn chi ra tài khoản nào."""
    _need_mgr(user)
    ppl, name = _people(), str(body.get("as") or "")
    who = resolve(name) if name in {p["username"] for p in ppl} else user
    g = {"code": "", "active": 1, **_clean(body)}
    gap, flow = _gap(g, who, ppl)
    p, out = pay.rule(g), None
    if p:
        with db.cursor() as con:
            accts = pay.load(con)
        out = {**pay.view(p, accts), "rows": []}
        for vat in pay.VAT:
            for n in (p["limit"] - 1, p["limit"], p["limit"] + 1):
                ids, why, miss = pay.options(p, vat, n, accts)
                out["rows"].append({"vat": vat, "amount": n, "why": why, "miss": bool(miss), "src": [pay.text(accts[i]) for i in ids]})
    return {"as": who["username"], "can_create": can_create(who, g), "gap": gap, "fields": g["fields"], "pay": out,
            "chain": [{"name": st["name"], "rule": st["rule"], "hours": st["hours"], "users": [] if st.get("pick") else st["users"],
                       "pick": st.get("pick") or False} for st in flow]}


@router.post("/groups/{code}/state")
def group_state(code: str, body: dict, user=Depends(current_user)):
    """Tạm đóng (không tạo đề xuất mới, đề xuất đang chạy vẫn duyệt tiếp) / mở lại / xoá (chỉ khi chưa có đề xuất nào)."""
    _need_mgr(user)
    group(code)
    a = body.get("action")
    if a == "delete" and db.one("SELECT 1 FROM rq_requests WHERE grp=? LIMIT 1", (code,)):
        raise HTTPException(400, "Nhóm đã có đề xuất — chỉ tạm đóng được, không xoá")
    val = {"close": 0, "open": 1, "delete": -1}.get(a)
    if val is None:
        raise HTTPException(400, "Thao tác không hợp lệ")
    with db.cursor() as con:
        con.execute("UPDATE rq_groups SET active=?, updated=?, updated_by=? WHERE code=?", (val, _iso(_now()), user["username"], code))
    return {"ok": True}


@router.get("/count")
def count(user=Depends(current_user)):
    """Số đề xuất đang chờ chính mình duyệt (hiện cạnh mục Đề xuất ở menu trái)."""
    rows = [_load(r) for r in db.rows("SELECT * FROM rq_requests WHERE status='pending'")]
    oks = _approved_many([r["id"] for r in rows])
    return {"todo": sum(user["username"] in _waiting(r, oks.get(r["id"], {})) for r in rows)}


# ---------------------------------------------------------------------------
# Chi tiết và thao tác
# ---------------------------------------------------------------------------
def _file_url(rid, fid):
    return f"/api/rq/{rid}/files/{fid}/raw"


def _snapshots(r, user, g, mgr):
    """Phần hiển thị lấy từ bản chụp lúc gửi: ô nhập theo đúng phiên bản mẫu, nguồn chi, các vòng trước, lịch sử trước / sau."""
    rid, own = r["id"], r["created_by"] == user["username"]
    rounds = db.rows("""SELECT x.*, v.no, v.snap FROM rq_rounds x LEFT JOIN rq_versions v ON v.id=x.version_id
                        WHERE x.req_id=? ORDER BY x.round""", (rid,))
    last, live = rounds[-1] if rounds else None, g.get("fields") or []
    old = json.loads(last["snap"])["fields"] if last and last["snap"] else []
    if r["status"] in ("draft", "returned"):        # đang sửa: theo mẫu hiện tại, thêm ô của mẫu cũ còn dữ liệu
        have = {f["key"] for f in live}
        fields = live + [f for f in old if f["key"] not in have and f["key"] in r["_data"]]
    else:
        fields = old or live
    with db.cursor() as con:
        accts = pay.load(con)
    src, f = None, next((f for f in fields if f["type"] == "account"), None)
    aid = r["_data"].get(f["key"]) if f else None
    if aid is not None:
        shot = json.loads(last["source"]) if last and last["source"] else None
        a = accts.get(aid)
        src = {"id": aid, "text": shot["text"] if shot and shot["id"] == aid else pay.text(a) if a else "(tài khoản không còn)",
               "off": not a or a["active"] != 1}
    hist = []
    for c in db.rows("SELECT * FROM rq_changes WHERE req_id=? ORDER BY id", (rid,)):
        if not (own or mgr) and not c["round"]:
            continue                                # sửa lúc còn nháp, trước lần gửi đầu: chỉ người tạo và quản lý đề xuất xem
        ch = json.loads(c["changes"])
        if not (own or mgr):
            ch = [{**x, "o": pay.hide_numbers(x["o"]), "n": pay.hide_numbers(x["n"])} if x["t"] in ("text", "textarea") else x for x in ch]
        hist.append({"at": c["at"], "who": c["who"], "round": c["round"], "items": ch})
    return {"fields": fields, "ver": last["no"] if last else None, "source": src, "changes": hist,
            "rounds": [{"round": x["round"], "at": x["at"], "ver": x["no"], "amount": x["amount"], "late": x["late"],
                        "source": (json.loads(x["source"]) or {}).get("text") if x["source"] else None,
                        "flow": [{k: st.get(k) for k in ("name", "rule", "users")} for st in json.loads(x["flow"] or "[]")]}
                       for x in rounds if x["round"] < r["round"]]}


@router.get("/{rid}")
def detail(rid: int, user=Depends(current_user)):
    r = _get(rid)
    if not can_see(user, r):
        raise HTTPException(403, "Bạn không có quyền xem đề xuất này")
    g = _group_any(r["grp"])
    me, mgr, ppl = user["username"], is_manager(user), _people()
    names = _name_of(ppl)
    log = db.rows("SELECT * FROM rq_log WHERE req_id=? ORDER BY id", (rid,))
    cur = {}      # quyết định của từng người ở vòng hiện tại: (bước, người) → dòng nhật ký
    for x in log:
        if x["round"] == r["round"] and x["action"] in ("approve", "reject", "return"):
            cur[(x["stage"], x["who"])] = x
    flow = []
    for i, st in enumerate(r["_flow"]):
        state = ("done" if r["status"] == "approved" or i < r["stage"] else
                 "cur" if r["status"] == "pending" and i == r["stage"] else
                 "stop" if r["status"] in ("rejected", "returned") and i == r["stage"] else "later")
        flow.append({**{k: st[k] for k in ("name", "rule", "hours")}, "state": state,
                     "users": [{"u": u, **{k: (cur.get((i, u)) or {}).get(a) for k, a in (("d", "action"), ("at", "at"), ("note", "note"))}}
                               for u in st.get("users") or []]})
    ok = _approved(rid, r["round"])
    wait = _waiting(r, ok)
    snap = _snapshots(r, user, g, mgr)
    mine, editable = r["created_by"] == me, r["status"] in ("draft", "returned") and r["grp"] not in AUTO_GROUPS
    files = db.rows("SELECT id, name, mime, bytes, by, at FROM rq_files WHERE req_id=? AND removed IS NULL ORDER BY id", (rid,))
    return {"id": r["id"], "code": r["code"], "title": r["title"], "status": r["status"], "round": r["round"], "stage": r["stage"],
            "rev": r["rev"], "grp": r["grp"], "grp_name": g.get("name") or r["grp"], "grp_cat": g.get("cat") or "", "auto": AUTO_GROUPS.get(r["grp"]),
            "descr": g.get("descr") or "", "fields": snap["fields"], "gflow": g.get("flow") or [],
            "form": {"fields": g.get("fields") or [], "flow": g.get("flow") or []} if mine and editable else None,
            "ver": snap["ver"], "source": snap["source"], "rounds": snap["rounds"], "changes": snap["changes"],
            "files_min": int((g.get("cfg") or {}).get("files_min") or 0), "files_label": (g.get("cfg") or {}).get("files_label") or "Chứng từ",
            "data": r["_data"], "picks": r["_picks"], "amount": r.get("amount"), "created_by": r["created_by"], "created": r["created"],
            "submitted": r.get("submitted"), "updated": r.get("updated"), "closed": r.get("closed"), "due": r.get("due") if wait else None,
            "followers": r["_followers"], "followers_fixed": _followers(g, [], ppl), "flow": flow, "waiting": wait, "names": names,
            "files": [{**f, "url": _file_url(rid, f["id"])} for f in files],
            "log": [{k: x[k] for k in ("id", "at", "who", "action", "round", "stage", "note")} for x in log],
            "can": {"decide": me in wait, "edit": mine and editable, "submit": mine and editable,
                    "cancel": r["status"] in OPEN and (mgr or mine and (editable or not ok)),
                    "upload": r["status"] in OPEN and (mine or me in wait or mgr), "followers": r["status"] != "draft" and (mine or mgr),
                    "comment": True}}


@router.post("")
def create(body: dict, request: Request, user=Depends(current_user)):
    g = group(str(body.get("grp") or ""))
    if not can_create(user, g):
        raise HTTPException(403, "Bạn không được tạo đề xuất trong nhóm này" if g["active"] == 1 else "Nhóm đề xuất đang tạm đóng")
    ppl, submit = _people(), bool(body.get("submit"))
    title = _need(body, "Nhập tiêu đề đề xuất", "title")[:200]
    data, amount = _values(g, body.get("data") or {}, False, ppl, keep=submit)
    now = _iso(_now())
    r = {"title": title, "_data": data, "amount": amount, "status": "draft", "round": 0, "stage": 0, "_flow": [],
         "_picks": _clean_picks(body.get("picks")),
         "_followers": _followers(g, body.get("followers"), ppl), "rev": 0}
    with db.cursor() as con:
        cur = con.execute("INSERT INTO rq_requests(grp,title,status,created_by,created,updated,rev) VALUES(?,?,?,?,?,?,0)",
                          (g["code"], title, "draft", user["username"], now, now))
        r.update(id=cur.lastrowid, code=f"DX-{cur.lastrowid:05d}")
        con.execute("UPDATE rq_requests SET code=? WHERE id=?", (r["code"], r["id"]))
        _save(con, r)
        _log(con, r["id"], user["username"], "create", 0, 0)
        to = _submit(con, r, g, user, ppl) if submit else []
    _ask(request, r, to)
    return {"ok": True, "id": r["id"], "code": r["code"], "status": r["status"]}


def auto_submit(user, grp, title, data, request=None, rid=None):
    """Tạo và gửi duyệt một đề xuất từ trang khác (VD lần Hỗ trợ khách có chi phí → nhóm ho_tro_khach). Đã có đề xuất (rid):
    bị trả lại / nháp thì sửa theo dữ liệu mới rồi gửi lại (chỉ người tạo); đang chờ duyệt / đã duyệt thì giữ nguyên; bị từ chối /
    đã rút thì tạo đề xuất mới. Trả {id, code, status, created} hoặc None khi nhóm đang tạm đóng."""
    g, ppl = group(grp), _people()
    if g["active"] != 1:
        return None
    if rid:
        r = db.one("SELECT id FROM rq_requests WHERE id=?", (rid,)) and _get(rid)
        if r and r["status"] in ("pending", "approved"):
            return {"id": r["id"], "code": r["code"], "status": r["status"], "created": False}
        if r and r["status"] in ("draft", "returned") and r["created_by"] == user["username"]:
            r["title"] = title[:200]
            r["_data"], r["amount"] = _values(g, data, False, ppl, keep=True)
            with db.cursor() as con:
                _save(con, r)
                _log(con, rid, user["username"], "edit", r["round"], r["stage"])
                to = _submit(con, r, g, user, ppl)
            if request is not None:
                _ask(request, r, to, g["code"])
            return {"id": r["id"], "code": r["code"], "status": r["status"], "created": False}
        if r and r["status"] in ("draft", "returned"):
            return {"id": r["id"], "code": r["code"], "status": r["status"], "created": False}
    now = _iso(_now())
    vals, amount = _values(g, data, False, ppl, keep=True)
    r = {"title": title[:200], "_data": vals, "amount": amount, "status": "draft", "round": 0, "stage": 0, "_flow": [], "_picks": {},
         "_followers": _followers(g, None, ppl), "rev": 0}
    with db.cursor() as con:
        cur = con.execute("INSERT INTO rq_requests(grp,title,status,created_by,created,updated,rev) VALUES(?,?,?,?,?,?,0)",
                          (g["code"], r["title"], "draft", user["username"], now, now))
        r.update(id=cur.lastrowid, code=f"DX-{cur.lastrowid:05d}")
        con.execute("UPDATE rq_requests SET code=? WHERE id=?", (r["code"], r["id"]))
        _save(con, r)
        _log(con, r["id"], user["username"], "create", 0, 0)
        to = _submit(con, r, g, user, ppl)
    if request is not None:
        _ask(request, r, to, g["code"])
    return {"id": r["id"], "code": r["code"], "status": r["status"], "created": True}


def auto_cancel(con, rid, user, note):
    """Rút đề xuất CRM tự tạo khi bản ghi gốc bị xoá (VD lần Hỗ trợ khách) — trong giao dịch của bên gọi."""
    r = _get(rid)
    if r["status"] not in OPEN:
        return
    r["status"], r["closed"], r["due"] = "cancelled", _iso(_now()), None
    _save(con, r)
    _log(con, rid, user["username"], "cancel", r["round"], r["stage"], note)


def brief(ids):
    """{id: {id, code, status, status_vn, step}} cho các trang hiện trạng thái đề xuất gắn kèm (VD Hỗ trợ khách)."""
    ids = [int(i) for i in ids if i]
    if not ids:
        return {}
    out = {}
    for r in db.rows(f"SELECT id, code, status, stage, flow FROM rq_requests WHERE id IN ({','.join('?' * len(ids))})", tuple(ids)):
        try:
            flow = json.loads(r["flow"] or "[]")
        except ValueError:
            flow = []
        step = flow[r["stage"]]["name"] if r["status"] == "pending" and 0 <= (r["stage"] or 0) < len(flow) else ""
        out[r["id"]] = {"id": r["id"], "code": r["code"], "status": r["status"], "status_vn": STATUS.get(r["status"], r["status"]), "step": step}
    return out


def _own_editable(user, r):
    if r.get("grp") in AUTO_GROUPS:
        raise HTTPException(400, f"Đề xuất này CRM tự tạo — sửa ở {AUTO_GROUPS[r['grp']]} rồi bấm Lưu là gửi lại")
    if r["created_by"] != user["username"]:
        raise HTTPException(403, "Chỉ người tạo được sửa đề xuất")
    if r["status"] not in ("draft", "returned"):
        raise HTTPException(400, "Chỉ sửa được đề xuất nháp hoặc bị trả lại")


@router.post("/{rid}/edit")
def edit(rid: int, body: dict, request: Request, user=Depends(current_user)):
    r = _get(rid)
    _check_rev(r, body)
    _own_editable(user, r)
    g, ppl = group(r["grp"]), _people()
    was, title = dict(r["_data"]), r["title"]
    if "title" in body:
        r["title"] = _need(body, "Nhập tiêu đề đề xuất", "title")[:200]
    if "data" in body:
        r["_data"], r["amount"] = _values(g, body.get("data") or {}, False, ppl, keep=bool(body.get("submit")))
    if "picks" in body:
        r["_picks"] = _clean_picks(body.get("picks"))
    if "followers" in body:
        r["_followers"] = _followers(g, body.get("followers"), ppl)
    with db.cursor() as con:
        _save(con, r)
        _log(con, rid, user["username"], "edit", r["round"], r["stage"])
        old = con.execute("""SELECT v.snap FROM rq_rounds x JOIN rq_versions v ON v.id=x.version_id WHERE x.req_id=?
                             ORDER BY x.round DESC LIMIT 1""", (rid,)).fetchone()
        _changes(con, r, user["username"], (json.loads(old["snap"])["fields"] if old else []) + g["fields"], was, r["_data"],
                 pay.load(con), r["round"], (title, r["title"]))
        to = _submit(con, r, g, user, ppl) if body.get("submit") else []
    _ask(request, r, to)
    return {"ok": True, "status": r["status"]}


@router.post("/{rid}/submit")
def submit(rid: int, body: dict, request: Request, user=Depends(current_user)):
    r = _get(rid)
    _check_rev(r, body)
    _own_editable(user, r)
    g, ppl = group(r["grp"]), _people()
    with db.cursor() as con:
        to = _submit(con, r, g, user, ppl)
    _ask(request, r, to)
    return {"ok": True, "status": r["status"]}


@router.post("/{rid}/decide")
def decide(rid: int, body: dict, request: Request, user=Depends(current_user)):
    """Chấp thuận / trả lại / từ chối ở bước hiện tại. Trả lại và từ chối bắt buộc ghi lý do."""
    r = _get(rid)
    _check_rev(r, body)
    d, me = body.get("decision"), user["username"]
    if d not in ("approve", "return", "reject"):
        raise HTTPException(400, "Thao tác không hợp lệ")
    ok = _approved(rid, r["round"])
    if me not in _waiting(r, ok):
        raise HTTPException(403, "Đề xuất không chờ bạn duyệt")
    note = (_need(body, "Ghi lý do " + ("trả lại" if d == "return" else "từ chối")) if d != "approve"
            else str(body.get("note") or "").strip()[:2000] or None)
    st, i, who = r["_flow"][r["stage"]], r["stage"], user.get("display_name") or me
    if d == "approve":
        done = st["rule"] == "any" or set(st["users"]) <= ok.get(i, set()) | {me}
        if done and i + 1 < len(r["_flow"]):
            _enter(r, i + 1)
            msg, to = f"{r['code']}: chờ bạn duyệt · {r['title'][:80]}", r["_flow"][i + 1]["users"]
        elif done:
            r["status"], r["closed"], r["due"] = "approved", _iso(_now()), None
            msg, to = f"{r['code']}: đã được chấp thuận · {r['title'][:80]}", [r["created_by"]] + r["_followers"]
        else:
            msg, to = f"{r['code']}: {who} đã chấp thuận", [r["created_by"]]
    else:
        r["status"], r["due"] = ("returned", None) if d == "return" else ("rejected", None)
        if d == "reject":
            r["closed"] = _iso(_now())
        msg = f"{r['code']}: bị {'trả lại' if d == 'return' else 'từ chối'} — {note[:80]}"
        to = [r["created_by"]] + (r["_followers"] if d == "reject" else [])
    with db.cursor() as con:
        _log(con, rid, me, d, r["round"], i, note)
        _save(con, r)
    to = [u for u in to if u != me]
    if r["status"] == "approved" and r["grp"] == "ho_tro_khach":    # duyệt xong chi phí hỗ trợ khách → vào Việc cần làm của sale phụ trách
        try:                                         # sale phụ trách nhận chuông mở Việc cần làm (gộp "đã được chấp thuận" nếu là người tạo)
            from . import pos
            told = pos.on_approved(r, user, set(to))
            to = [u for u in to if u not in told]
        except Exception:                            # không làm hỏng việc duyệt; người tạo vẫn nhận chuông "đã được chấp thuận" như cũ
            log.exception("Hỗ trợ khách: chưa báo được sale phụ trách khi duyệt xong đề xuất %s", rid)
    _set_live(request, msg, to)
    if r["status"] != "pending" or r["stage"] != i:      # bước chưa đủ người duyệt thì trạng thái ở trang gốc chưa đổi
        _live_src(request, r["grp"])
    return {"ok": True, "status": r["status"], "stage": r["stage"]}


@router.post("/{rid}/cancel")
def cancel(rid: int, body: dict, request: Request, user=Depends(current_user)):
    """Rút lại đề xuất: người tạo khi chưa ai chấp thuận ở vòng này (hoặc nháp / bị trả lại); quản lý đề xuất lúc nào cũng được."""
    r = _get(rid)
    _check_rev(r, body)
    if r["status"] not in OPEN:
        raise HTTPException(400, "Đề xuất đã kết thúc")
    mine = r["created_by"] == user["username"]
    if not is_manager(user):
        if not mine:
            raise HTTPException(403, "Chỉ người tạo được rút lại đề xuất")
        if r["status"] == "pending" and _approved(rid, r["round"]):
            raise HTTPException(400, "Đã có người chấp thuận — không rút lại được, nhờ người duyệt trả lại")
    r["status"], r["closed"], r["due"] = "cancelled", _iso(_now()), None
    with db.cursor() as con:
        _save(con, r)
        _log(con, rid, user["username"], "cancel", r["round"], r["stage"], str(body.get("note") or "").strip()[:500] or None)
    _live_src(request, r["grp"])
    return {"ok": True}


@router.post("/{rid}/comment")
def comment(rid: int, body: dict, request: Request, user=Depends(current_user)):
    r = _get(rid)
    if not can_see(user, r):
        raise HTTPException(403, "Bạn không có quyền xem đề xuất này")
    note = _need(body, "Nhập nội dung")
    with db.cursor() as con:
        _log(con, rid, user["username"], "comment", r["round"], r["stage"], note)
    me = user["username"]
    to = [u for u in [r["created_by"]] + _waiting(r, _approved(rid, r["round"])) + r["_followers"] if u != me]
    _set_live(request, f"{r['code']} · {user.get('display_name') or me}: {' '.join(note.split())[:80]}", to)
    return {"ok": True}


@router.post("/{rid}/followers")
def set_followers(rid: int, body: dict, user=Depends(current_user)):
    r = _get(rid)
    if not (r["created_by"] == user["username"] or is_manager(user)):
        raise HTTPException(403, "Chỉ người tạo hoặc quản lý đề xuất được đổi người theo dõi")
    ppl = _people()
    r["_followers"] = _followers(_group_any(r["grp"]), body.get("users"), ppl)      # người theo dõi cố định của nhóm luôn được giữ
    with db.cursor() as con:
        _save(con, r)
        _log(con, rid, user["username"], "follow", r["round"], r["stage"], ", ".join(r["_followers"]) or None)
    return {"ok": True}


@router.post("/{rid}/files")
def add_file(rid: int, body: dict, user=Depends(current_user)):
    r = _get(rid)
    me = user["username"]
    if r["status"] not in OPEN or not (r["created_by"] == me or is_manager(user) or me in _waiting(r, _approved(rid, r["round"]))):
        raise HTTPException(403, "Chỉ người tạo hoặc người đang duyệt được đính kèm file khi đề xuất chưa kết thúc")
    if _files_count(rid) >= MAX_FILES:
        raise HTTPException(400, f"Mỗi đề xuất tối đa {MAX_FILES} file")
    from . import files as fl
    f = fl.save_b64(body, me)
    with db.cursor() as con:
        cur = con.execute("INSERT INTO rq_files(req_id,file_id,name,mime,bytes,by,at) VALUES(?,?,?,?,?,?,?)",
                          (rid, f["id"], f["name"], f["mime"], f["bytes"], me, _iso(_now())))
        _log(con, rid, me, "file", r["round"], r["stage"], f["name"] or "file")
    return {"ok": True, "id": cur.lastrowid, "url": _file_url(rid, cur.lastrowid)}


@router.get("/{rid}/files/{fid}/raw")
def raw_file(rid: int, fid: int, user=Depends(current_user)):
    """Tải chứng từ theo quyền xem đề xuất; file đã gỡ thì không ai tải được. Không để trình duyệt giữ bản đệm."""
    if not can_see(user, _get(rid)):
        raise HTTPException(403, "Bạn không có quyền xem đề xuất này")
    f = db.one("SELECT file_id FROM rq_files WHERE id=? AND req_id=? AND removed IS NULL", (fid, rid))
    if not f:
        raise HTTPException(404, "Không tìm thấy file")
    from . import files as fl
    res = fl.download(f["file_id"], user)
    res.headers["Cache-Control"] = "private, no-store"
    return res


@router.post("/{rid}/files/{fid}/remove")
def remove_file(rid: int, fid: int, user=Depends(current_user)):
    f = db.one("SELECT * FROM rq_files WHERE id=? AND req_id=? AND removed IS NULL", (fid, rid))
    if not f:
        raise HTTPException(404, "Không tìm thấy file")
    r, me = _get(rid), user["username"]
    if not is_manager(user) and (f["by"] != me or r["status"] not in OPEN):
        raise HTTPException(403, "Chỉ người tải lên được gỡ file khi đề xuất chưa kết thúc")
    with db.cursor() as con:
        con.execute("UPDATE rq_files SET removed=?, removed_by=? WHERE id=?", (_iso(_now()), me, fid))
        _log(con, rid, me, "file_del", r["round"], r["stage"], f["name"] or "file")
    return {"ok": True}
