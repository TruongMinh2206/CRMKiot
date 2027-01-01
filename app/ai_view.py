"""Công cụ crm_view của Trợ lý ảo LB: đọc đúng số liệu của mọi trang CRM.

Trợ lý gọi chính API mà trang đó dùng, bằng phiên đăng nhập của người đang hỏi (gọi nội bộ qua ASGI, không ra mạng), nên:
- số liệu khớp 100% với màn hình (cùng hàm tính, cùng bộ đệm báo cáo);
- quyền xem giống hệt khi người đó tự mở trang (sale chỉ thấy khách của mình, trang không được cấp thì bị chặn).
Chỉ gọi GET (đọc). Danh sách VIEWS là các trang được phép; trang cài đặt, tài khoản, khoá… không có ở đây.
"""
import asyncio
import json
import unicodedata
import urllib.parse

import httpx

from .main_auth import COOKIE

# khoá: (đường dẫn API, mô tả, tham số được phép)
VIEWS = {
    # --- Bán hàng & khách
    "tong_quan": ("/api/overview", "Số tổng hợp nhanh trong kỳ (API cũ của Tổng quan): doanh thu, số đơn, số khách, khách mới tạo trên KiotViet, "
                  "so kỳ trước; việc chăm sóc khách hôm nay / quá hạn — trang Tổng quan hiện xem ở tong_quan_kinh_doanh", ["from", "to", "sale"]),
    "tong_quan_kinh_doanh": ("/api/dash/business", "Tab Kinh doanh ở Tổng quan: kết luận nhanh, doanh số / khách có mua / mua lần đầu / tiến độ "
                             "chỉ tiêu tháng / nợ quá hạn (+ thu nợ, top khách nợ quá hạn) so kỳ trước cùng số ngày, theo team → sale, đánh giá "
                             "Phát triển / Ổn định / Cần chú ý kèm lý do", ["from", "to", "sale"]),
    "tong_quan_con_nguoi": ("/api/dash/people", "Tab Con người ở Tổng quan (BGĐ / quản trị): KPI từng phòng và từng người tháng ym so tháng "
                            "trước — KPI tổng hợp sale theo team, KPI năng suất / KPI tháng các phòng nội bộ, việc quá hạn, chuyên cần, đánh giá "
                            "kèm lý do", ["ym"]),
    "tong_quan_con_nguoi_ca_nhan": ("/api/dash/person", "Chi tiết KPI một người: kind = sale (who = tên sale) | work (who = tài khoản)",
                                    ["ym", "kind", "who"]),
    "canh_bao_tong_quan": ("/api/alerts", "Cảnh báo đầu ngày (nợ quá hạn, cận date, hết hàng, khách ngừng mua…) — không còn hiện trên trang "
                           "Tổng quan, chỉ trợ lý đọc", []),
    "bang_doanh_so": ("/api/board", "Bảng doanh số theo sale / team như file kế toán: khách sếp / khách sale, nhóm hàng, chỉ tiêu, % KPI, ĐẠT/K ĐẠT, so kỳ trước",
                      ["from", "to", "basis", "weekly"]),
    "kpi_sale": ("/api/kpi", "KPI sale theo tháng (tab Doanh số & chỉ tiêu): chỉ tiêu doanh số / khách mới / khách mua, % đạt, dự báo cuối tháng, "
                 "xếp hạng; target_by / target_at = ai đặt chỉ tiêu, lúc nào. def = v2 (từ 01/2027): doanh số = cột TỔNG Bảng doanh số "
                 "(basis = cách tính), KH mới = khách mua lần đầu (hoá đơn > 0đ), KH có mua = khách có hoá đơn > 0đ, tính cho người được "
                 "tính doanh số; v1 (tới 12/2026) = cách cũ. unassigned = doanh số chưa về sale nào; closed = tháng đã chốt (số chốt, không "
                 "tính lại); edit_lock = lý do không đặt được chỉ tiêu tháng này", ["ym"]),
    "khach_theo_sale": ("/api/report/sales", "Khách theo sale: tổng khách, khách mới, khách mua, khách rời bỏ, doanh thu, so kỳ trước", ["from", "to"]),
    "bien_dong_khach": ("/api/report/trend", "Biến động khách theo tháng (khách mới, mua lần đầu, có mua, quay lại, ngừng mua)", ["months", "sale"]),
    "bien_dong_khach_chi_tiet": ("/api/report/trend/flow", "Biến động khách chi tiết theo tháng / quý (gran=month|quarter, fm/tm = YYYY-MM): "
                                 "KH có mua, khách mới (mua lần đầu + khách cũ nghỉ trên 6 tháng được sale mới bán lại), quay lại đều, tái kích hoạt, "
                                 "ngừng mua, tỷ lệ rời bỏ, giữ chân so kỳ trước, doanh số, "
                                 "DS/khách; theo sale; giữ chân theo tháng mua đầu. Lọc team, boss=boss|sale, prov (tỉnh), cg (nhóm KiotViet)",
                                 ["fm", "tm", "gran", "sale", "team", "boss", "prov", "cg"]),
    "bien_dong_khach_ds": ("/api/report/trend/list", "Danh sách khách của một ô biến động: kind = new | first | active | returning | lost", ["ym", "kind", "sale"]),
    "doanh_so_khach": ("/api/report/customers", "Doanh số từng khách trong kỳ, phân nhóm VIP / giảm mua / ngừng mua / mua lần đầu", ["from", "to", "sale"]),
    "hang_hoa": ("/api/report/products", "Hàng bán nhanh / chậm: số lượng, doanh thu, tồn, số ngày bán còn lại", ["from", "to", "sale"]),
    "hang_can_date": ("/api/report/products/expiry", "Lô hàng cận date / hết hạn, hàng tồn lâu, giá trị tồn", []),
    "hang_doc_quyen": ("/api/report/products/exclusive", "Hàng độc quyền mới / cũ theo tháng, team, sale, nhãn hàng; boss = all | boss | sale", ["from", "to", "sale", "boss"]),
    "ti_trong_hang_hoa": ("/api/report/products/mix", "Tỉ trọng hàng hoá (tab của trang Hàng hoá): groups = 4 nhóm cố định excl_new (ĐQ mới) / "
                          "excl_old (ĐQ cũ) / normal (thông thường) / slow (tồn lâu – cận date), mỗi nhóm rev / qty kỳ này, prev_rev / "
                          "prev_qty kỳ trước cùng số ngày, items = số mã có bán; nhóm độc quyền có brands (thương hiệu theo tên hàng, mỗi "
                          "thương hiệu có products), mọi nhóm có products = từng mã; total / prev_total = tổng; tỉ trọng = rev (hoặc qty) "
                          "÷ tổng của mức cha; boss = all | boss | sale", ["from", "to", "sale", "boss"]),
    "hang_tang": ("/api/gifts/day", "Hàng tặng (tab Hàng tặng của trang Hàng hoá, mặc định hôm qua): dòng 0 đồng trên hoá đơn = quà tặng, CRM tra luật "
                  "file chính sách bán hàng. codes = mỗi mã quà một dòng như file theo dõi của kế toán: SL tặng (qty) / trả, KD lên đơn (sellers), "
                  "ghi chú như kế toán (note: KD <tên gọi> lên đơn HĐ mua … tặng … (CT mua N tặng M), chỉ hàng mua mà quà thuộc về), KM (km_text: "
                  "HÀNG TẶNG THEO CHƯƠNG TRINH / ĐỘC QUYỀN / MANG SANG VP / SẾP YÊU CẦU — đúng chữ ô chọn của file, trống = không thuộc nhóm nào), "
                  "thuộc quà của hàng mua nào (for), kết quả "
                  "(verdict_vn: Đúng / Tặng thừa / Sai quà / Hết chương trình / Chưa có chương trình / Cần xem; bad = số HĐ chưa đúng; remark = ghi chú "
                  "của CRM: tặng thừa bao nhiêu, file luật chưa có mã nào, khớp qua mã cũ); groups = từng nhóm hoá đơn (đơn gộp HDa+HDb), gifts = mỗi "
                  "mã quà một dòng: hàng mua, tối đa được tặng (max), thừa (over), lời giải (why); counts = số HĐ theo kết quả. Số trả về ĐÃ GỒM "
                  "sửa tay của kế toán: dòng có manual = đã sửa tay (by ai sửa, at lúc nào, why lý do, fields các ô đã sửa, orig giá trị CRM tự "
                  "điền), dòng codes có added = dòng thêm tay (quà CRM không thấy trên hoá đơn), inv_manual = số hoá đơn đã sửa ở bảng Theo hoá "
                  "đơn; nhóm có quà sửa tay kết quả có crm_verdict = kết quả CRM trước khi sửa (why / explain vẫn là cách CRM tính, không phải "
                  "kết quả đã sửa); hidden = các dòng kế toán đã ẩn (CRM nhận nhầm là quà, không tính); manual_full = false khi đang lọc sale / chi nhánh "
                  "(khi đó dòng mã hàng là số CRM tự tính của phần đang lọc, chưa áp sửa tay cả ngày)", ["from", "to", "sale"]),
    "luat_hang_tang": ("/api/gifts/rules", "Luật hàng tặng CRM đọc từ file HÀNG HÓA & CHÍNH SÁCH BÁN HÀNG (src hang = tab HÀNG TẶNG CHƯƠNG TRÌNH "
                       "KHUYẾN MÃI CÁC HÃNG, dq = tab HÀNG TẶNG ĐỘC QUYỀN): mỗi dòng mã hàng mua → mã quà, mua n tặng m, state (on đang chạy, manual "
                       "cần xem tay, ended hết, not_started chưa chạy, off kế toán tắt), cảnh báo (warn), tồn quà (stock), dòng sheet; aliases = mã "
                       "tương đương (mã cũ trong file luật ↔ mã đang bán, CRM dùng luật của mã cũ); changes = thay đổi khi đọc lại sheet 30 ngày gần đây; "
                       "q = tìm mã / tên, only = review | on | off | fixed", ["q", "only"]),
    "doi_chieu_vat": ("/api/vat/report", "Đối chiếu VAT (tab của trang Hàng hoá; kế toán / BGĐ): một kỳ file MISA (mặc định kỳ mới nhất; file = id "
                      "kỳ trong trend) so với KiotViet. totals: sold = bán KiotViet trong kỳ (đơn vị KiotViet), s_vat / s_novat (+ _pct) = bán có / "
                      "không VAT, s_extra = MISA xuất dư; has_stock = đã có tồn KiotViet cuối kỳ (stock.src file = file Xuất nhập tồn KiotViet, snap = "
                      "CRM tự lưu, live = tồn hiện tại, est = ƯỚC TÍNH tính ngược bằng hoá đơn / trả hàng / phiếu nhập KiotViet — chưa tính kiểm kho / xuất huỷ, "
                      "stock.est = mốc tính ngược + số phiếu; nói rõ là ước tính khi trả lời), stock / t_vat / t_novat (+ _pct) = tồn KiotViet cuối kỳ có / không VAT, t_extra = MISA dư "
                      "(VAT trên sổ, kho không có), codes_stock / codes_vat = số mã còn tồn / còn VAT; groups = số mã theo nhóm (both còn cả hai, "
                      "kiot_novat Kiot còn – MISA hết VAT, kiot_only không có trên MISA, misa_only MISA còn – Kiot hết, none hết cả hai, unmatched mã "
                      "MISA chưa ghép); labels = theo nhãn tên KiotViet (XVAT = bắt buộc xuất VAT / (VAT) / không ghi) so với thực tế MISA; s_must / t_must (+ _pct) = "
                      "phần bán / tồn là hàng phải có VAT theo nhãn (XVAT + (VAT)), s_must_novat = hàng phải có VAT mà chưa xuất VAT; flags xvat_novat = hàng XVAT bán không VAT; rows = từng mã (k1 tồn Kiot, "
                      "ks bán Kiot, amt doanh thu, cost giá vốn đơn vị, m_q1 / m_qo tồn / xuất MISA đã quy đổi, misa = các mã MISA ghép vào, flags); trend = tỉ lệ có VAT từng kỳ; "
                      "concl = kết luận nhanh", ["file"]),
    "top10_khach_thuong_hieu": ("/api/report/products/exclusive/top", "Trang Khách mục tiêu: top 10 khách theo từng thương hiệu độc quyền (KRLAB, NGHỆ 365, DERMAXILIC…) và tổng; customers = doanh thu từng khách theo thương hiệu (by); boss = all | boss | sale; grp = all | excl_new | excl_old (nhóm ĐQ mới / cũ theo thiết lập)", ["from", "to", "sale", "boss", "grp"]),
    "gia_rieng": ("/api/prices", "Giá riêng: bảng giá theo nhóm khách (Chung, A2, Megalive, A1, A, VVIP/VIP…) và khách giá riêng (custom: khách live / sỉ "
                  "chạy hàng độc quyền, doanh thu kỳ, rev_book = doanh thu hàng trong bảng giá); customers = mọi khách kèm bảng giá áp dụng (tier); "
                  "top = hàng bán chạy ở nhóm khách giá riêng", ["from", "to", "sale"]),
    "gia_rieng_khach": ("/api/prices/customer/{id}", "Giá từng sản phẩm của một khách (id = mã số khách KiotViet, lấy từ tim_khach): giá áp dụng, theo bảng nào, "
                        "giá VIP, giá chung, đã mua trong kỳ và giá bán trung bình thực tế", ["from", "to"]),
    "hanh_trinh_don": ("/api/report/journey", "Hành trình đơn: đặt hàng → hoá đơn → giao hàng, đơn kẹt, ghép Base Workflow", ["from", "to", "sale"]),
    "sinh_nhat": ("/api/report/birthdays", "Khách sắp sinh nhật trong N ngày tới", ["days", "sale"]),
    "qua_sinh_nhat_thang": ("/api/report/birthdays/month", "Quà sinh nhật khách trong tháng (đã chọn tặng, chi phí)", ["ym", "sale"]),
    "chia_khach": ("/api/report/handover", "Chia khách: khách của từng sale ở đâu (tự phát triển / được chia / người khác bán / chưa mua), "
                   "doanh số trong kỳ sale tự bán vs người khác bán; khách được chia trong kỳ: DS TB/tháng trước ngày nhận vs phần sale "
                   "tự bán sau khi nhận, tăng / giữ / giảm / ngừng mua / người khác vẫn bán chính; khách tự phát triển mới; so với kỳ trước "
                   "cùng số ngày (*_p) và đánh giá từng sale: status grow = Phát triển, stable = Ổn định, warn = Cần chú ý, why = lý do",
                   ["from", "to", "sale"]),
    "de_xuat_kpi": ("/api/kpi/suggest", "Đề xuất KPI tháng ym cho từng sale theo số liệu: doanh số 3 tháng (trọng số), TB 6 tháng, mùa vụ năm ngoái, "
                    "khách còn mua 6 tháng × tỉ lệ khách có mua mức chung, DS/khách; kèm KPI đang đặt và lý do (growth, cap = %); "
                    "tháng đích từ 01/2027 tính cả số lịch sử theo định nghĩa mới của KPI sale", ["ym", "growth", "cap"]),
    "cong_no": ("/api/debts", "Công nợ (trang Công nợ): rows = từng khách — debt nợ hiện tại; ok / o30 / o90 / o90p = nợ chia theo số ngày "
                "quá hạn tính tới hôm nay (trong hạn · quá hạn tới 30 ngày · 31–90 · trên 90 ngày, cộng = debt; o30 + o90 + o90p = overdue); "
                "due_soon = phần sắp đến hạn trong 7 ngày, next_due = ngày đến hạn gần nhất; older / older_amt = nợ có từ trước dữ liệu CRM; "
                "limit hạn mức; risk = quá hạn mà ngừng mua trên 60 ngày; opening / bought / returned / paid / closing = biến động trong tháng "
                "ym; b0…b3 = tuổi theo ngày hoá đơn (chỉ còn ở Excel / Google Sheet); prepaid / prepaid_rows = khách đang trả trước",
                ["sale", "ym"]),
    "ty_le_no_doanh_so": ("/api/debts/ratio?full=1", "Bảng Team → sale trang Công nợ + tỉ lệ công nợ / doanh số, 6 tháng gần nhất: nợ cuối tháng "
                          "÷ doanh số tháng (ym), nợ chia trong hạn / quá hạn tới 30 ngày / 31–90 / trên 90 ngày (ok, o30, o90, o90p), "
                          "prev_* = cuối tháng trước, over_n / prev_over_n = số khách quá hạn; status bad = Nợ xấu đi, flat = Giữ mức, "
                          "good = Nợ tốt lên, na = chưa có tháng trước, None = nhóm không chấm (team Kế toán / Khác, khách chưa gán sale), "
                          "why = lý do; kind team | skip | none (chưa xếp team) | rest (chưa gán sale); total_status / total_why = cả phạm vi",
                          ["sale", "ym"]),
    "ty_le_no_doanh_so_khach": ("/api/debts/ratio/customers?all=1", "Từng khách trong phạm vi người hỏi, số cuối tháng ym: doanh số, nợ cuối "
                                "tháng chia ok / o30 / o90 / o90p, late = số ngày quá hạn, tỉ lệ nợ / doanh số (sale = chỉ một sale)",
                                ["sale", "ym"]),
    "cong_no_khach": ("/api/debts/customer/{id}", "Công nợ chi tiết một khách (id = mã số khách KiotViet, lấy từ tim_khach)", ["ym"]),
    "cham_cong_no": ("/api/debts/score", "Chấm công nợ (tab Chấm công nợ của trang Công nợ): một đợt phạt sale theo nợ quá hạn — rid = YYYY-MM-1 "
                     "(Lần 1, mốc ngày 15) | YYYY-MM-2 (Lần 2, mốc cuối tháng), trống = đợt mặc định; status draft = NHÁP (còn đổi) | closed = "
                     "ĐÃ CHỐT, trial = tính thử (trước đợt chính thức đầu tiên, không vào tổng chính thức); rows = từng khách: debt_mark nợ tại "
                     "mốc, grace_paid thanh toán trong ân hạn, adjust điều chỉnh tay, actual nợ thực tế, pen_days số ngày được nợ, limit_amount "
                     "hạn mức, last_inv ngày HĐ gần nhất, due_d hạn trả, late_days số ngày quá hạn (late_manual = 1: kế toán sửa số ngày "
                     "quá hạn của đợt — late_auto = số CRM tính, lý do edit.late_note, fine_late_crm = tiền phạt nếu theo số CRM tính, late_stale = 1: "
                     "căn cứ lúc sửa đã đổi — số CRM tính / HĐ cũ nhất còn nợ khác lúc sửa, kế toán cần kiểm lại), over_amount số tiền quá hạn, tier_label "
                     "mức, fine tiền phạt (fine_auto = CRM tính trước khi sửa tay), status fined | over | late | ok | paid | tiny (nợ lẻ dưới "
                     "cfg.min_debt — không tính) | exempt | unassigned (chữ ở statuses), exempt_label lý do miễn, noterm = bị phạt vì chưa đăng "
                     "ký hạn (0 ngày / hạn mức 0), warns = cảnh báo; total.fine_noterm / n_noterm; sales / teams = tổng tiền phạt, số khách bị phạt, prev_fine đợt trước, month_fine "
                     "tổng tháng (Lần 1 + Lần 2); checklist = danh sách kiểm trước khi chốt (chỉ kế toán / quản lý). Sale chỉ thấy dòng của "
                     "mình", ["rid", "sale"]),
    "xem_truoc_cham_cong_no": ("/api/debts/score/preview", "Xem trước đợt chấm công nợ (mục con của tab Chấm công nợ). phase = before: đợt có "
                               "mốc CHƯA tới, tính \"nếu chốt tại mốc với nợ như bây giờ\" (debt_mark = nợ HIỆN TẠI, late_now số ngày quá hạn hôm "
                               "nay); phase = grace: đã qua mốc nhưng còn ân hạn — debt_mark = nợ tại mốc, grace_paid = tiền khách đã trả trong ân hạn "
                               "tới nay, adjust = kế toán điều chỉnh, actual = nợ còn tính. rid trống = đợt còn ân hạn (nếu có) hoặc đợt sắp chấm; "
                               "choices = các đợt mở được. rows: late_days số ngày quá hạn TỚI MỐC (late_manual = 1: kế toán sửa số ngày, "
                               "late_auto = số CRM tính, late_stale = 1: căn cứ lúc sửa đã đổi; sale / trưởng nhóm không nhận lý do / người sửa), "
                               "over_amount vượt hạn mức, fine tiền phạt DỰ KIẾN "
                               "(chưa phải số phạt), need cần thu tối thiểu để khỏi bị phạt (làm tròn lên nghìn đồng; need_kind limit = về ≤ hạn mức, "
                               "tiny = về dưới mức nợ lẻ), noreg = chưa đăng ký hạn; mark mốc, grace_end hạn chót thu (tiền về tới hết ngày đó được "
                               "trừ); total (n_noreg = khách dự kiến bị phạt chưa đăng ký hạn) / sales / teams; sent = lúc / người kế toán gửi cho sale. "
                               "Sale / trưởng nhóm chỉ xem được sau khi kế toán gửi (locked = chưa gửi), theo phạm vi; passed = đã hết ân hạn "
                               "(xem cham_cong_no)", ["rid", "sale"]),
    "han_no_dang_ky": ("/api/debts/score/terms", "Hạn nợ đã đăng ký (mục con của tab Chấm công nợ): khách đã đăng ký số ngày được nợ "
                       "chấm phạt (pen_days; no_days = chưa có → tính 0 ngày) và hạn mức tiền (limit_amount đồng; no_limit = chưa có → hạn "
                       "mức 0; small = dưới 1 triệu, big = trên 10 tỷ — nghi sai đơn vị) — mã, tên khách và sale lấy từ CRM; at / by = cập nhật lúc / "
                       "bởi. q = tìm mã / tên, kind = no_days | no_limit | small | big | unreg (khách đang nợ ở đợt gần nhất mà chưa đăng ký "
                       "gì — cần nhập hạn). Sale chỉ thấy khách của mình", ["sale", "q", "kind"]),
    "nhac_cong_no": ("/api/debts/remind", "Nhắc công nợ tự động: bật / tắt, ngày bắt đầu, người nhận mặc định; kế toán / quản lý thấy thêm số khách nợ "
                     "quá hạn, việc nhắc đang mở, khách chưa có người nhận (unmatched = tên sale không có tài khoản CRM)", []),
    "tim_khach": ("/api/customers/search", "Tìm khách KiotViet theo tên / mã / SĐT (q) → id, mã, sale", ["q", "sale"]),
    "ho_so_khach": ("/api/customers/{id}", "Hồ sơ mua hàng một khách: hoá đơn, hàng hay mua, doanh thu theo tháng, ghi chú", []),
    "khach_sep": ("/api/boss", "Danh sách khách sếp", []),
    "teams": ("/api/teams", "Xếp sale vào team", []),
    "danh_sach_sale": ("/api/sales", "Tên các sale đang có trên dữ liệu", []),
    "thuong_chien_dich": ("/api/campaign", "Thưởng chiến dịch nhãn hàng: tiến độ từng khách (số set / tiền đã lấy, mốc thưởng, quà đăng ký, còn thiếu bao nhiêu)",
                          ["until"]),
    "okr": ("/api/okr", "Mục tiêu OKR của chu kỳ hiện tại (hoặc cycle = mã chu kỳ): mục tiêu công ty / phòng ban, KR, tiến độ %, độ tự tin check-in", ["cycle"]),
    "chien_dich_banner": ("/api/banner", "Chiến dịch banner (trang Sự kiện → tab Lặp lại → Chiến dịch banner): khách đã được gửi content đăng banner "
                          "(kèm ảnh minh chứng), link bài khách đã đăng, "
                          "theo team / sale; campaign = mã chiến dịch (mặc định chiến dịch đang mở mới nhất)", ["campaign"]),
    "kpi_tong_hop": ("/api/kpitotal", "KPI tổng hợp tháng ym (YYYY-MM) của từng sale và từng team: một điểm gộp chỉ tiêu doanh số / KH mới / KH có mua, "
                     "KPI chấm điểm (công nợ, trả lời KH, làm việc nhóm, list công việc), Hỗ trợ khách (số lần đi điểm bán / tặng quà trải nghiệm / "
                     "khách lên VP ký HĐ), Chiến dịch banner (khách đã đăng); từng mục thực tế / chỉ tiêu / % đạt / trọng số; trưởng nhóm gồm KPI cá nhân "
                     "và trung bình team. Từ 01/2027: mục na = không chấm (to-do của trưởng nhóm sale, trọng số chia cho mục còn lại), Hỗ trợ khách "
                     "có chi phí chỉ tính lần đã duyệt (pending = chờ duyệt, chưa tính). Mục Công nợ có manual = kế toán sửa % cả tháng "
                     "(actual = số sửa, auto = số CRM tính). closed = tháng đã chốt: số chốt, không tính lại", ["ym"]),
    "kpi_cham_diem": ("/api/kpiscore", "KPI chấm điểm tháng của từng sale (ym = YYYY-MM): % Công nợ (1 − khách quá hạn / khách đang nợ), "
                      "% Trả lời KH, % Làm việc nhóm, % List công việc (từ to-do list) — chi tiết; điểm KPI tổng của sale xem kpi_tong_hop. "
                      "Mỗi phần chia cho số ngày phần đó có số của sale (*_days); ngày không có số liệu không tính (không phải 0%): debt_no_data = "
                      "ngày chưa có số chốt công nợ, debt_rebuild = ngày công nợ CRM tính bù từ lịch sử KiotViet (gần đúng), debt_sheet = "
                      "ngày chỉ có số công nợ nhập từ sheet KPI cũ / file KPI của kế toán (sale không có trong sheet / file = không có số "
                      "liệu), debt_sheet_some = ngày có số kế toán cho sale trong file, sale khác số CRM. Từ debt_from "
                      "(01/01/2027) công nợ đếm như Chấm công nợ: khách đang nợ = nợ từ min_debt (100.000đ), quá hạn = quá hạn chấm phạt "
                      "(HĐ gần nhất + hạn đã đăng ký) và vượt hạn mức (cfg.rule and: khách chưa đặt hạn mức không tính; or = một trong hai). "
                      "Tháng 12/2026 (rules = v1): to-do trước todo_from (21/12) tính như sheet cũ (chưa chấm = không đạt; sale không có việc "
                      "nào đã báo / đã chấm ngày đó thì phần nào sheet cũ không có số được bỏ qua), từ todo_from như từ 01/2027; trưởng nhóm "
                      "sale tự ĐẠT to-do từ lead_auto_from. "
                      "Từ 01/2027 (rules = v2): việc đã báo chưa chấm là chờ soát (wait, chưa tính), quá 48 giờ (auto_hours) chưa ai chấm thì "
                      "tự tính; không tính hôm nay, ngày lễ, ngày nghỉ của sale; trưởng nhóm sale không chấm to-do (na). "
                      "Từ lead_from (01/2027): ba phần to-do của trưởng nhóm sale = % To-do leader cả tháng "
                      "(lead_todo: pass / fail / wait / n / pct; *_days = số việc đã chấm). debt_manual = kế toán sửa % Công nợ đạt cả tháng "
                      "của sale đó (debt = số sửa, debt_auto = số CRM tính, note = lý do); nhật ký sửa xem kpi_cong_no_sua. closed = tháng đã chốt", ["ym"]),
    "kpi_cong_no_sua": ("/api/kpiscore/manual/log", "Nhật ký kế toán sửa / bỏ sửa % Công nợ đạt cả tháng của sale (KPI theo sale): ym = YYYY-MM, "
                        "sale = tên sale (bỏ trống = mọi sale được xem); mỗi dòng old → new (null = dùng số CRM), auto = số CRM tính lúc sửa, "
                        "note = lý do, by, at", ["ym", "sale"]),
    "todo_list_sale": ("/api/todo", "To-do list hằng ngày của sale (d = ngày): từng việc (chào hàng Zalo / Facebook, đăng bài, gọi điện, kết bạn) "
                       "— số sale tự báo, ảnh minh chứng, trạng thái ĐẠT / CHƯA ĐẠT do kế toán / trưởng nhóm chấm (trưởng nhóm sale chấm thành viên team; "
                       "to-do của trưởng nhóm sale tự ĐẠT vì lo đào tạo team — auto = danh sách đó). KPI từ 01/2027 tính khác trang này: "
                       "việc đã báo quá 48 giờ chưa chấm được KPI tự tính, to-do của trưởng nhóm không tính KPI — số KPI xem kpi_cham_diem; "
                       "từ 01/2027 (lead_from) việc của trưởng nhóm sale ở todo_leader", ["d"]),
    "todo_list_thang": ("/api/todo/month", "Tổng hợp to-do list sale theo tháng (ym = YYYY-MM): số ngày ĐẠT / CHƯA ĐẠT từng việc của từng sale", ["ym"]),
    "todo_leader": ("/api/todolead", "To-do leader (trưởng nhóm sale xem của mình; BGĐ / quản lý xem mọi trưởng nhóm; sale không xem) ngày d: "
                    "việc theo 4 bước (1 đặt chỉ tiêu cho sale trong team trước hạn ngày 05, 2 kế hoạch tháng / tuần, 3 chấm to-do team trong "
                    "48 giờ + bấm Đã xem báo cáo ngày + check-in thứ Sáu, 4 review 1-1 / họp team + bài học trong tháng) — status pass | fail | "
                    "wait (chờ duyệt / đang chờ) | todo (còn hạn) | na (không tính), why = lý do kèm số, graded = BGĐ đã chấm", ["d"]),
    "todo_leader_tuan": ("/api/todolead/week", "To-do leader theo tuần (w = ngày bất kỳ trong tuần): từng việc × thứ Hai – thứ Bảy của mỗi "
                         "trưởng nhóm", ["w"]),
    "todo_leader_thang": ("/api/todolead/month", "To-do leader tổng hợp tháng (ym): % ĐẠT = ĐẠT ÷ (ĐẠT + CHƯA ĐẠT) từng trưởng nhóm, theo bước "
                          "(by_step), theo việc (by_item), 3 tháng trước (trend), việc chưa đạt / đang chờ (bad); kpi = số trong KPI đã chốt",
                          ["ym"]),
    "todo_leader_bao_cao_ngay": ("/api/todolead/report", "Báo cáo ngày của team một trưởng nhóm (leader = tên sale trưởng nhóm, mặc định chính "
                                 "người hỏi; d = ngày xem): doanh số ngày làm việc trước so chỉ tiêu ngày, luỹ kế tháng so chỉ tiêu, Zalo đúng hạn, "
                                 "khách chờ quá hạn, to-do chờ chấm của từng người", ["leader", "d"]),
    "okr_review_tuan": ("/api/okr/weekly/team", "Trưởng phòng / BGĐ: ai đã gửi check-in OKR tuần, ai chờ review 1-1, ai chưa làm, % tự tin "
                        "trung bình (week = ngày bất kỳ trong tuần, mặc định tuần cần review)", ["week", "cycle"]),
    "okr_checkin_tuan_cua_toi": ("/api/okr/weekly/me", "Bản check-in OKR tuần của người hỏi: việc đã làm, khó khăn, tiến độ và % tự tin từng KR, "
                                 "nhận xét của trưởng phòng sau 1-1", ["week", "cycle"]),
    "ton_theo_kho": ("/api/kho/stock", "Tồn từng hàng ở từng kho / chi nhánh KiotViet; branch = mã kho (xem danh sách branches), q = tìm mã / tên hàng; "
                     "khi chọn kho có thêm giá trị tồn và hạn lô gần nhất ở kho đó", ["branch", "q", "only"]),
    "dong_hang_ngay": ("/api/kho/pack/day", "Đơn đã quét Đóng xong / Giao vận chuyển trong ngày d (nhân viên kho thấy của mình, leader thấy cả kho)", ["d"]),
    "dong_hang_bao_cao": ("/api/kho/pack/report", "Báo cáo đóng hàng theo kỳ: số đơn đóng / giao của từng nhân viên kho, nhịp đóng (phút / đơn), "
                          "các khoảng lâu không quét đơn nào, hoá đơn giao hàng chưa quét đóng", ["from_d", "to_d", "who"]),
    "ho_tro_khach": ("/api/pos", "Hỗ trợ khách (trang Sự kiện → tab Lặp lại → Hỗ trợ khách; đi điểm bán, tặng quà trải nghiệm, khách lên VP ký HĐ): "
                     "chi phí quà + phát sinh, doanh thu cần bán = chi phí × 100, "
                     "doanh số KiotViet sau hỗ trợ theo nhóm hàng, % đạt, còn thiếu, trạng thái", ["sale"]),
    "ho_tro_khach_chi_tiet": ("/api/pos/{id}", "Một lần hỗ trợ khách (id lấy từ ho_tro_khach): quà, chi phí, từng hoá đơn được tính, luỹ kế", []),
    "thuong_chien_dich_chi_tiet": ("/api/campaign/detail", "Chi tiết hoá đơn tính thưởng của một khách trong một chương trình (grp, program lấy từ thuong_chien_dich)",
                                   ["grp", "program", "until"]),
    # --- Khách tiềm năng
    "khach_tiem_nang": ("/api/care/people", "Chân dung KH: mọi khách trong chương trình chăm (khách cũ / mới / đối tác), trạng thái Sẽ / Đang, chiến dịch đang tham gia", ["sale"]),
    "di_tuong_tac": ("/api/care/engage", "Đi tương tác: khách mới gom từ Facebook theo bước (sẽ tương tác → sếp tương tác → chia sale → làm quen → Zalo → trao đổi → có đơn), "
                     "số lần tương tác, theo sale; camp = id chiến dịch (0 = mọi chiến dịch đang mở)", ["camp", "closed", "sale"]),
    "chien_dich_cham": ("/api/care/camps", "Danh sách chiến dịch tặng quà (kind=gift) hoặc đi tương tác (kind=engage)", ["kind"]),
    "chien_dich_cham_chi_tiet": ("/api/care/camps/{id}", "Một chiến dịch tặng quà / tương tác: khách, bước chăm, chi phí quà, doanh số trước / sau khi tặng (win = 30|60|90 ngày)",
                                 ["sale", "win"]),
    "pheu_lead": ("/api/leads", "Phễu lead cũ: khách tiềm năng theo trạng thái", ["status", "sale", "q"]),
    "pheu_lead_thong_ke": ("/api/leads/stats", "Thống kê phễu lead theo nguồn, sale, tỉ lệ chốt", ["from_d", "to_d", "sale"]),
    "data_khach_moi": ("/api/leaddata", "Data khách mới (tab trong Khách tiềm năng): data khách các bộ phận nhập (nguồn: sếp, hotline, marketing, "
                       "HCNS…) → kế toán chia team → trưởng nhóm giao sale → sale chăm. Mỗi dòng: tên, SĐT, nguồn (source, src_from), mã quan tâm "
                       "(interest), ngày nhận (received), team, sale, team_by = kế toán phân bổ (người chia team), no = STT theo ngày nhận trong kỳ, stage "
                       "(chua-chia | cho-giao | open chưa liên hệ | care đang chăm | won đã lấy hàng | lost chưa lấy hàng), value, auto = tự khớp hoá "
                       "đơn KiotViet, late = quá hạn (chưa chia / chờ giao quá 4 giờ, sale chưa liên hệ quá 24 giờ); counts = số theo stage; facets = "
                       "số data theo từng giá trị của nguồn / page / team / sale / mã quan tâm; report như data_khach_moi_bao_cao. from / to = kỳ theo ngày nhận (trống = mọi "
                       "ngày), state = stage để lọc, q = tìm tên / SĐT / mã, lim = số dòng (mặc định 200); máy chủ tự lọc đúng phạm vi người hỏi",
                       ["from", "to", "source", "team", "sale", "state", "q", "lim"]),
    "data_khach_moi_bao_cao": ("/api/leaddata/report", "Báo cáo Data khách mới theo kỳ ngày nhận (from / to): total (tổng data, đã phân bổ = có sale "
                               "nhận, chưa phân bổ, % phân bổ, đã lấy hàng, chưa lấy hàng, chưa cập nhật, % ra đơn trên tổng / trên đã phân, giá trị "
                               "ghi nhận, số data tự khớp KiotViet), by_source / by_team / by_sale (n, assigned, won, lost, won_pct, value; by_sale "
                               "share = % nhận data; by_src = số data theo từng nguồn trong src_cols)", ["from", "to", "source", "team", "sale"]),
    "viec_can_lam_hom_nay": ("/api/tasks/today", "Việc cần làm hôm nay của chính người hỏi: việc được giao / nhắc (quá hạn, hôm nay, sắp tới), "
                             "to-do list chưa báo, sinh nhật khách (hôm nay → 2 ngày tới), Hỗ trợ khách (pos_today lịch hôm nay, pos_soon sắp hết hạn chưa đạt "
                             "doanh số; pos_track = lần mình phụ trách đã duyệt chi phí đang theo dõi: target cần bán, revenue đã bán, missing còn "
                             "thiếu, pct %, deadline / days_left hạn theo dõi — trống = theo dõi đến khi đạt; pos_track không cộng vào count), "
                             "đề xuất chờ duyệt / bị trả lại, việc mình đã nhắc người khác chưa xong, Data khách mới (newdata: unassigned = data chưa "
                             "chia team, team_wait = data của team chờ giao sale, mine_open = data giao cho mình chưa liên hệ, *_late = quá hạn), "
                             "Ra mắt sản phẩm (launch.rows = việc ra mắt của mình chưa xong: hạn, state late / soon / wait / todo, quiet = trễ nhưng "
                             "CRM không nhắc; launch.count = việc còn ≤ 3 ngày hoặc trễ, không đang chờ, KỂ CẢ việc quiet — cộng vào count; "
                             "launch.quiet = số việc quiet trong launch.count: bản tin 8h không kể)", []),
    "viec_cham_soc_khach": ("/api/tasks", "Việc chăm sóc khách của sale (trang Công việc): status = open | done | all", ["status", "sale", "days"]),
    "goi_y_cham_soc": ("/api/tasks/suggest", "Gợi ý chăm sóc: khách sắp sinh nhật, đến kỳ mua lại, khách giá trị đang ngừng mua", ["sale"]),
    # --- Nội bộ
    "giao_viec": ("/api/work", "Việc giao nội bộ (Giao việc & KPI). view = mine | team | given; state = active | review | all; who = tài khoản; dept = mã phòng",
                  ["view", "who", "dept", "state", "keep"]),
    "tong_quan_cong_viec": ("/api/work/overview", "Dashboard công việc: BGĐ / quản trị / quyền xem KPI mọi phòng (vd trưởng phòng HCNS) xem toàn công ty, trưởng phòng xem phòng mình — KPI năng suất từng người, "
                            "trung bình từng phòng, tổng việc / đã làm / đang làm / quá hạn / chưa nhận / chờ duyệt, phòng không có người duyệt", ["from_d", "to_d"]),
    "kpi_nang_suat": ("/api/work/kpi", "KPI năng suất theo giờ của một phòng trong kỳ (giờ khoán, giờ hoàn thành, hệ số hạn, % đạt)", ["dept", "from_d", "to_d"]),
    "kpi_nang_suat_ca_nhan": ("/api/work/kpi/detail", "Chi tiết KPI năng suất một người (who = tài khoản): items_all = mọi việc trong kỳ, mỗi việc một nhóm (done đã làm / doing đang làm / over quá hạn / new chưa nhận), giờ, hệ số", ["who", "dept", "from_d", "to_d"]),
    "kpi_chi_tieu": ("/api/wkgoal", "KPI chỉ tiêu theo tuần của một phòng trong tháng: mục tiêu, kết quả từng tuần, % hoàn thành, điểm, xếp loại, KPI tháng",
                     ["dept", "ym"]),
    "nhat_ky_kpi": ("/api/wkgoal/logs", "Nhật ký minh chứng / lỗi trừ điểm của KPI chỉ tiêu", ["dept", "ym", "goal_id"]),
    "diem_danh_dang_bai": ("/api/wkgoal/board", "Điểm danh đăng bài theo kênh, theo người trong tháng", ["dept", "ym"]),
    "phan_cong": ("/api/wkgoal/assign", "Bảng phân công mảng việc × vị trí của phòng", ["dept"]),
    "bang_cong_ca_nhan": ("/api/ts", "Bảng công một người trong tháng (person = id nhân sự; bỏ trống = của tôi)", ["month", "person"]),
    "bang_cong_cong_ty": ("/api/ts/grid", "Bảng công cả công ty trong tháng: công, đi muộn, về sớm, nghỉ phép, không lương", ["month"]),
    "lich_lam": ("/api/ts/reg", "Đăng ký lịch làm theo bộ phận: mã từng ngày, tổng công / có lương / không lương", ["month", "d1", "d2"]),
    "don_tu": ("/api/ts/requests", "Đơn từ: nghỉ phép, đi muộn, về sớm, quên chấm công; status = pending | approved | rejected", ["status", "mine"]),
    "bao_cao_nhan_su_ngay": ("/api/ts/hr", "Báo cáo nhân sự trong ngày (đi muộn, nghỉ, quên chấm công)", ["d"]),
    "nhan_su_tong_quan": ("/api/hr/dashboard", "Tổng quan nhân lực: số nhân sự theo phòng / trạng thái, sinh nhật, hợp đồng sắp hết hạn", []),
    "ho_so_nhan_su": ("/api/hr/profiles", "Danh sách hồ sơ nhân sự", []),
    "hop_dong": ("/api/hr/contracts", "Hợp đồng lao động, ngày hết hạn", []),
    "tuyen_dung": ("/api/hr/jobs", "Tin tuyển dụng", []),
    "ung_vien": ("/api/hr/candidates", "Ứng viên theo tin tuyển (job = id) / kho tiềm năng (pool=1)", ["job", "pool"]),
    "danh_gia": ("/api/hr/reviews", "Các đợt đánh giá định kỳ", []),
    "danh_gia_chi_tiet": ("/api/hr/review/{id}", "Kết quả một đợt đánh giá: điểm, xếp loại từng người", []),
    "dao_tao": ("/api/training", "Đào tạo: các khoá học (tên, mô tả, số tài liệu / video, dung lượng) và tài liệu từng khoá (items: tiêu đề, ghi chú, "
                "loại video / file / link, tên tệp, kích thước byte, người đăng, ngày) — hỏi có tài liệu đào tạo gì về …; find để lọc", []),
    "lich_dang_bai": ("/api/dangbai/posts", "Đăng bài: lịch bài fanpage công ty (kind=page, CRM tự đăng) và bài nhóm Facebook của sale "
                      "(kind=group, sale tự đăng, dán link): giờ (at), nơi đăng (target_name), sản phẩm, nội dung, trạng thái (draft chờ duyệt / "
                      "approved đã duyệt / posted đã đăng / failed lỗi / skipped bỏ qua), link bài; from/to = ngày, mine=1 = bài của tôi",
                      ["from", "to", "kind", "mine"]),
    "zalo_sale": ("/api/zalo", "Zalo sale (nick Zalo công ty của sale, không có nội dung tin nhắn): mỗi sale trong khoảng from–to (mặc định hôm "
                  "nay) — nick và trạng thái kết nối (connected / disconnected / qr_pending), to-do Zalo tự đếm: greet = số khách 1-1 khác "
                  "nhau sale tự nhắn (bỏ hội thoại gắn thẻ nội bộ), group = số nhóm cộng đồng khác nhau sale nhắn / đăng, friend = bạn mới, "
                  "call = số khách sale gọi qua Zalo (so kpi); lượt khách nhắn (chat 1-1 + nhóm khách gắn thẻ nhóm khách — cust_rule): ontime "
                  "đúng hạn, slow chậm, wait chưa tới hạn, nodata thiếu dữ liệu (nick mất kết nối), exempt được miễn, skipped = lượt không tính "
                  "(hội thoại gắn thẻ nội bộ skip_labels — VD Nội Bộ Cty — hoặc nhóm đã thôi gắn thẻ nhóm khách; không phải lượt khách); pct = % "
                  "đúng hạn; waiting = khách đang chờ quá 30 phút làm việc mà chưa trả lời (waiting_oldest = tin lâu nhất); offline_min = phút "
                  "mất kết nối trong giờ làm; days = số ngày có số; wdays = số ngày làm việc đã qua, avg = trung bình to-do / ngày làm việc "
                  "(khoảng nhiều ngày); comm_rule = thẻ nhóm cộng đồng; owner_by_name = 1: nhóm khách của ai tự nhận theo tên nhóm («… – <tên viết "
                  "tắt> LyByn» = nhóm của sale đó, chỉ sale đó có lượt khách); pick_nicks = số nick quản lý đã sửa tay ngoại lệ ở Nick Zalo › "
                  "Sửa ngoại lệ (thêm / bỏ nhóm tính trả lời); to-do (Zalo cá nhân, nhóm cộng đồng, kết bạn, gọi) luôn đủ, không theo nhóm của ai; "
                  "nick status removed = đã gỡ khỏi máy Zalo",
                  ["from", "to"]),
    "thong_ke_dang_bai": ("/api/dangbai/stats", "Thống kê đăng bài: mỗi sale được giao / đã đăng / bỏ lỡ (đã duyệt, quá giờ chưa đăng) / "
                          "chờ duyệt; mỗi fanpage lên lịch / đã đăng / lỗi trong khoảng ngày", ["from", "to"]),
    "quy_trinh": ("/api/wf/board", "Quy trình (pipeline phiếu, mặc định tpl = xld Xử lý đơn hàng): các bước (steps), từng phiếu đang ở bước nào (step = vị trí trong steps; phiếu có path thì bước là steps[path[step]]), "
                  "người xử lý, hạn, quá hạn (over), hoàn thành / thất bại trong days ngày gần đây; mine=1 = chỉ việc đến lượt tôi", ["tpl", "mine", "q", "days"]),
    "de_xuat": ("/api/rq", "Đề xuất (Request): nhân sự tạo, người duyệt chấp thuận / trả lại / từ chối theo nhóm đề xuất. box = todo (chờ tôi duyệt) | "
                "mine (tôi gửi) | follow (tôi theo dõi) | all; grp = mã nhóm; q = tìm theo mã / tiêu đề. Mỗi đề xuất: status, bước đang chờ, "
                "người còn phải duyệt (waiting), hạn, số tiền", ["box", "grp", "q"]),
    "de_xuat_chi_tiet": ("/api/rq/{id}", "Một đề xuất (id lấy từ de_xuat): các ô nhập, chuỗi duyệt từng bước và ý kiến từng người, nhật ký, thảo luận", []),
    "su_kien": ("/api/events", "Sự kiện liên phòng ban (trang Sự kiện → tab Sự Kiện Lớn, vd sự kiện Hàn Quốc): bước đang làm, tiến độ, ngân sách", []),
    "su_kien_chi_tiet": ("/api/events/{id}", "Một sự kiện: việc từng phòng, ngân sách, khách sau sự kiện, bài đăng", []),
    "ra_mat_san_pham": ("/api/launch", "Ra mắt sản phẩm (trang riêng): các lần ra mắt người hỏi xem được — ngày ra mắt D, còn bao nhiêu ngày, số sản "
                        "phẩm, việc xong / tổng, số việc trễ (late), sắp tới hạn ≤ 3 ngày (soon), đang chờ việc trước (wait), mốc tới (next); "
                        "mine = việc ra mắt của chính người hỏi. status = run (đang chạy, mặc định) | done (đã ra mắt) | stop (dừng) | all", ["status"]),
    "ra_mat_san_pham_chi_tiet": ("/api/launch/{id}", "Một lần ra mắt (id lấy từ ra_mat_san_pham): sản phẩm, các mốc D-90 … D (ngày thật, việc xong / tổng, "
                                 "mốc hiện tại current), từng việc (vai, người phụ trách, hạn due_dm / off_label D-x, state: done | skip | late | "
                                 "soon | wait — wait_on = việc trước chưa xong của ai, overdue = đã qua hạn | todo; quiet = trễ nhưng CRM không nhắc; "
                                 "owner_off = người phụ trách đã khoá / không mở được trang; missing = tệp bắt buộc còn thiếu theo sản phẩm), tệp đã nộp, "
                                 "nhật ký; launch.lead_role = người điều phối đang theo vai Kinh doanh", []),
    "phong_hop": ("/api/rooms", "Lịch phòng họp", ["from_d", "to_d"]),
    "cong_cu": ("/api/tools", "Danh sách công cụ ngoại vi (link các công cụ công ty dùng)", []),
    "cam_nghi": ("/api/camnghi", "Cảm nghĩ video hằng tuần của nhân viên (week = YYYY-Www)", ["week"]),
}


# Tài khoản không có trang bán hàng / khách (HCNS, Marketing…) chỉ được các trang nội bộ này
INTERNAL = {"giao_viec", "okr", "todo_list_sale", "todo_list_thang", "okr_review_tuan", "okr_checkin_tuan_cua_toi", "tong_quan_cong_viec", "kpi_nang_suat", "kpi_nang_suat_ca_nhan", "kpi_chi_tieu", "nhat_ky_kpi", "diem_danh_dang_bai", "phan_cong",
            "bang_cong_ca_nhan", "bang_cong_cong_ty", "lich_lam", "don_tu", "bao_cao_nhan_su_ngay", "nhan_su_tong_quan", "ho_so_nhan_su", "dao_tao",
            "hop_dong", "tuyen_dung", "ung_vien", "danh_gia", "danh_gia_chi_tiet", "quy_trinh", "de_xuat", "de_xuat_chi_tiet", "su_kien", "su_kien_chi_tiet", "phong_hop", "cong_cu", "cam_nghi", "lich_dang_bai", "thong_ke_dang_bai",
            "data_khach_moi", "data_khach_moi_bao_cao",       # Data khách mới: MKT, HCNS… xem data mình nhập (máy chủ tự lọc phạm vi)
            "ra_mat_san_pham", "ra_mat_san_pham_chi_tiet"}    # Ra mắt sản phẩm: Thu mua, MKT… xem lần mình tham gia (máy chủ tự lọc phạm vi)


def tool_def(internal=False):
    keys = [k for k in VIEWS if not internal or k in INTERNAL]
    lines = [f"- {k}: {VIEWS[k][1]} | tham số: {', '.join(VIEWS[k][2]) if VIEWS[k][2] else 'không'}{' | cần id' if '{id}' in VIEWS[k][0] else ''}"
             for k in keys]
    return {"name": "crm_view",
            "description": ("Đọc số liệu của một trang CRM, đúng như người đang hỏi tự mở trang đó (cùng cách tính, cùng quyền xem). "
                            "Dùng cho mọi câu hỏi về số liệu / báo cáo mà các công cụ chuyên biệt không có. Ngày dạng YYYY-MM-DD, tháng YYYY-MM. "
                            "Kết quả được rút gọn cho vừa: trang có danh sách dài thì gọi một lần không fields để xem tên cột, rồi gọi lại với fields chỉ gồm "
                            "các cột cần thiết để lấy ĐỦ mọi dòng trong một lần; find để lọc theo tên / mã (không dấu cũng được). "
                            "Thấy \"_con_lai\" nghĩa là còn dòng chưa hiện. Tránh gọi lặp lại cùng một trang nhiều lần.\n"
                            "Các trang:\n" + "\n".join(lines)),
            "input_schema": {"type": "object", "properties": {
                "page": {"type": "string", "enum": keys},
                "params": {"type": "object", "description": "tham số của trang, vd {\"from\": \"2026-12-01\", \"to\": \"2026-12-11\"}"},
                "id": {"type": "integer", "description": "chỉ dùng cho trang 'cần id'"},
                "find": {"type": "string", "description": "chỉ giữ các dòng có chứa chữ này (tên khách, tên sale, mã…)"},
                "fields": {"type": "array", "items": {"type": "string"},
                           "description": "chỉ lấy các cột này ở mọi cấp (vd [\"grp\", \"owner\", \"program\", \"pct\"]) — dùng khi danh sách dài để lấy đủ mọi dòng trong một lần"},
                "limit": {"type": "integer", "description": "số dòng tối đa mỗi danh sách (bỏ trống = tự lấy nhiều nhất có thể)"}},
                "required": ["page"]}}


def _fold(s):
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


HIDE = {"raw", "password", "ver", "photo", "files", "docs"}


def _find(obj, text):
    """Giữ các phần tử danh sách có chứa text (so không dấu); các trường khác giữ nguyên."""
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            return [x for x in obj if text in _fold(json.dumps(x, ensure_ascii=False, default=str))]
        return [_find(x, text) for x in obj]
    if isinstance(obj, dict):
        return {k: _find(v, text) for k, v in obj.items()}
    return obj


def _pick(obj, keep):
    """Chỉ giữ các cột trong keep (mọi cấp); cột chứa danh sách / nhóm con được giữ nếu bên trong còn cột cần."""
    if isinstance(obj, list):
        return [_pick(x, keep) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in keep:
                out[k] = v
            elif isinstance(v, (list, dict)):
                pv = _pick(v, keep)
                if pv and (not isinstance(pv, list) or any(pv)):
                    out[k] = pv
        return out
    return obj


BUDGET = 22000          # ký tự tối đa trả về một lần (khoảng 7 nghìn token)


def _slim(obj, limit, depth=0):
    if isinstance(obj, dict):
        return {k: _slim(v, limit, depth + 1) for k, v in obj.items() if k not in HIDE}
    if isinstance(obj, list):
        n = limit if depth <= 1 else max(10, limit // 4)
        out = [_slim(x, limit, depth + 1) for x in obj[:n]]
        if len(obj) > n:
            out.append({"_con_lai": len(obj) - n, "_goi_y": "dùng find để lọc hoặc tăng limit"})
        return out
    if isinstance(obj, str) and len(obj) > 600:
        return obj[:600] + "…"
    return obj


async def _get(path, params, cookie):
    from .main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://crm.local",
                                 cookies={COOKIE: cookie or ""}, timeout=60) as cl:
        return await cl.get(path, params=params)


def run(cookie, page=None, params=None, id=None, find=None, limit=None, fields=None):
    v = VIEWS.get(page or "")
    if not v:
        return {"error": "Không có trang này", "pages": list(VIEWS)}
    path, _, allow = v
    path, _, fixed = path.partition("?")             # tham số cố định ghi trong đường dẫn (vd ?full=1) — luôn gửi, trợ lý không đổi được
    if "{id}" in path:
        if not id:
            return {"error": "Trang này cần id (lấy từ trang danh sách tương ứng)"}
        path = path.replace("{id}", str(int(id)))
    q = dict(urllib.parse.parse_qsl(fixed))
    q.update({k: ("1" if val is True else "0" if val is False else str(val)) for k, val in (params or {}).items()
              if k in allow and val not in (None, "")})
    try:
        r = asyncio.run(_get(path, q, cookie))
    except Exception as e:                      # noqa
        return {"error": f"Không đọc được trang: {str(e)[:200]}"}
    if r.status_code != 200:
        try:
            d = r.json().get("detail")
        except Exception:
            d = r.text[:200]
        return {"error": f"Trang trả lỗi {r.status_code}: {d}"}
    try:
        data = r.json()
    except ValueError:
        return {"error": "Trang không trả dữ liệu dạng bảng"}
    if find:
        data = _find(data, _fold(find).strip())
    if fields:
        data = _pick(data, {str(f) for f in fields})
    if limit:
        return _slim(data, max(5, min(int(limit), 300)))
    lim = 300                                      # tự lấy nhiều dòng nhất vừa ngân sách
    while True:
        out = _slim(data, lim)
        if lim <= 10 or len(json.dumps(out, ensure_ascii=False, default=str)) <= BUDGET:
            return out
        lim = lim * 2 // 3


SO_TAY = """SỔ TAY CRM (dùng khi được hỏi trang nào làm gì, chỉ số tính thế nào; số liệu cụ thể thì luôn tra crm_view hoặc công cụ khác):
- Tổng quan có 2 tab con. Kinh doanh (tong_quan_kinh_doanh; ai có trang Tổng quan, theo phạm vi xem): kết luận nhanh, doanh số, chỉ tiêu tháng
  (Σ thực tế ÷ Σ chỉ tiêu các sale có chỉ tiêu, tháng đang chạy so % thời gian đã qua, dự kiến cuối tháng), khách có mua + mua lần đầu, nợ quá hạn
  so cuối tháng trước (thu nợ, top khách nợ), thu − chi; bảng theo team → sale so kỳ trước cùng số ngày — doanh số team / sale tính trên khách
  đang phụ trách cho cả hai kỳ (chia lại khách không làm tăng giả), dòng "khách lẻ / chưa gán sale / khách đã khoá" để tổng khớp số công ty.
  Con người (tong_quan_con_nguoi, chi tiết một người tong_quan_con_nguoi_ca_nhan; chỉ BGĐ / quản trị): theo tháng so tháng trước — Kinh doanh
  chấm bằng KPI tổng hợp theo team (chỉ số chính: doanh số so chỉ tiêu; tháng đang chạy từ ngày 5 so tiến độ thời gian, ≥ 100% tốt, dưới 90% xấu,
  không so điểm tạm tính với tháng đã chốt; nhóm KPI chấm điểm lệch từ 5 điểm, trưởng nhóm không so phần này tới hết 01/2027 vì to-do tự ĐẠT
  từ 21/12/2026 và từ 01/2027 tính theo To-do leader),
  phòng nội bộ bằng KPI năng suất (lệch từ 5 điểm; + KPI tháng nếu phòng có chỉ tiêu tuần), việc quá hạn (từ 2 việc và nhiều hơn cuối tháng trước
  là xấu), % đúng hạn (lệch từ 10 điểm), chuyên cần nếu xem được bảng công (nghỉ không phép từ 1 ngày, đi muộn từ 3 lần và nhiều hơn cùng kỳ).
  Mỗi tín hiệu +1 / −1 (▲ tốt lên, ▼ xấu đi, • ghi chú không chấm); từ +2 Phát triển, từ −2 Cần chú ý (chỉ số chính ngược chiều thì không),
  còn lại Ổn định; Chưa đủ số khi chưa có việc / khoán dưới 16 giờ / KPI sale phủ dưới 50% trọng số. Không chấm giảm KPI năng suất khi tháng
  nhiều ngày lễ hơn, người đó nghỉ phép nhiều hơn hoặc còn từ 8 giờ việc chờ duyệt; không chấm tăng khi phòng không cần duyệt mà hơn nửa giờ là
  việc tự tạo. Team ở tab Kinh doanh: doanh số khách ±5% và 5 triệu, khách có mua ±5% và 3 khách, khách mới tự phát triển lệch từ 2, nợ quá hạn
  ±5% và 5 triệu (tăng là xấu), tiến độ chỉ tiêu; từng sale chấm như Chia khách.
- Bảng doanh số: như file Excel của kế toán — theo sale / team, tách khách sếp / khách sale,
  nhóm hàng thường / độc quyền mới / độc quyền cũ / tồn lâu – cận date, % KPI và ĐẠT / K ĐẠT; mặc định tính "như kế toán" (khách sale theo người bán
  trên hoá đơn, khách sếp theo sale phụ trách; hàng trả chỉ trừ ở khách sếp).
- KPI sale: chỉ tiêu theo tháng (doanh số, khách mới, khách mua), % đạt, dự báo. Khách "ngừng mua" = quá số ngày cài đặt (mặc định 90) không mua.
  Từ tháng 01/2027: Doanh số = cột TỔNG của Bảng doanh số (cùng cách tính ở Xếp team; chỉ trừ hàng trả khách sếp); KH mới = khách mua lần đầu
  (hoá đơn > 0đ đầu tiên; không tính khách sếp, thẻ tạo mà chưa mua, thẻ tạo trước khi CRM có lịch sử hoá đơn); KH có mua = khách có hoá đơn
  > 0đ trong tháng; cả hai tính cho người được tính doanh số. Tháng 12/2026 trở về trước giữ cách cũ (KH mới = thẻ tạo trong tháng, tính cả đơn 0đ).
  Chỉ tiêu: kế toán / BGĐ / quản trị đặt cho mọi sale (cả trưởng nhóm); trưởng nhóm đặt cho thành viên team (không cho mình), tháng này tới hết
  ngày 05 (đổi ở ⚙ KPI tổng hợp), tháng sau lúc nào cũng được, tháng đã qua không sửa.
- KPI sale → nút "Đề xuất KPI": doanh số 3 tháng trọn gần nhất (trọng số 0,5/0,3/0,2, không thấp hơn TB 6 tháng) × mùa vụ (tháng này năm ngoái so với 3 tháng trước đó, toàn công ty) × tăng trưởng; theo số khách: khách còn mua 6 tháng × tỉ lệ khách có mua mức chung (trung vị) × DS/khách mua; lấy số lớn hơn. Chỉ là gợi ý, trưởng nhóm / quản lý vẫn chốt.
- Khách theo sale → Chia khách, tab "Tổng quan phát triển": mỗi sale so kỳ đang xem với cùng số ngày ngay trước, trên cùng danh sách khách đang
  phụ trách; chấm +1 / −1: doanh số khách (ai bán cũng tính, lệch từ 5% và 1 triệu), khách có mua (lệch từ 5% và 2 khách), khách mới tự phát
  triển, khách được chia giữ / tăng nhiều hơn giảm / ngừng; từ +2 Phát triển, từ −2 Cần chú ý (doanh số khách giảm thì không Phát triển, tăng thì
  không Cần chú ý). % sale tự bán chỉ để xem: sale vừa nhận khách thì luôn tăng vì trước đó leader bán. Gom theo team; tài khoản không phải sale
  để nhóm cuối, không đánh giá.
- KPI sale → tab "KPI tổng hợp": mỗi sale một điểm / tháng = Σ trọng số × % đạt (tối đa 100%, đổi được) ÷ tổng trọng số các mục đã có chỉ tiêu.
  Mục: doanh số, KH mới, KH có mua (chỉ tiêu ở tab Doanh số & chỉ tiêu), công nợ, trả lời KH, làm việc nhóm, list công việc (KPI chấm điểm),
  số lần đi điểm bán / tặng quà trải nghiệm / khách lên VP ký HĐ (Hỗ trợ khách, theo ô Người phụ trách), số khách đã đăng banner (có link bài).
  Trọng số + chỉ tiêu đặt theo tháng (tháng chưa đặt dùng tháng gần nhất trước đó), trưởng nhóm đặt chỉ tiêu riêng cho thành viên team; KPI
  trưởng nhóm = 50% cá nhân + 50% trung bình các thành viên khác trong team; KPI team = trung bình KPI cá nhân.
  KPI chấm điểm: mỗi phần chia cho số ngày phần đó có số của sale — ngày không có số liệu (sheet cũ chưa ghi, CRM chưa chạy) không tính, không
  phải 0%; ngày công nợ do CRM tính bù từ lịch sử KiotViet (hoá đơn, trả hàng, phiếu thu; khách đổi sale sau đó tính cho sale cũ) ghi "tính bù",
  là số gần đúng; ngày công nợ ghi "số kế toán" là số nhập từ sheet KPI cũ / file KPI của kế toán — ngày chỉ có số từ sheet / file thì sale
  không có trong đó là không có số liệu (không phải 100%); ngày lẫn số kế toán và số CRM thì sale không có dòng = không nợ ai (100%).
  Công nợ từ 01/01/2027 đếm như Chấm công nợ (như file của kế toán): KH đang nợ = nợ từ mức nợ lẻ
  của Chấm công nợ (mặc định 100.000đ); KH quá hạn = quá hạn chấm phạt (ngày − (hoá đơn có tiền gần nhất + số ngày được nợ chấm phạt đã
  đăng ký; chưa đăng ký thì hạn nợ của khách / hạn chung) > 0, hoá đơn 0đ không làm mới hạn, không ân hạn) VÀ nợ vượt hạn mức đã đăng ký
  (chưa đặt hạn mức → không tính quá hạn; quy tắc "hoặc" = một trong hai); trước 01/2027: nợ quá hạn như trang Công nợ và vượt hạn mức.
  Từ 01/2027 (tháng 12/2026: từ 21/12): to-do đã báo chưa chấm là chờ soát (chưa tính), quá 48 giờ chưa ai
  chấm thì tự tính (đủ KPI của việc = ĐẠT, thiếu = CHƯA ĐẠT; người chấm vẫn đổi được); không tính hôm nay, ngày nghỉ cả ngày của sale
  (Bảng công), từ 01/2027 không tính cả ngày lễ; ngày đã qua không báo = 0%. Tháng 12/2026 trước 21/12: to-do theo sheet cũ (chưa chấm = không
  đạt; ngày sale không có việc nào đã báo / đã chấm thì phần nào sheet cũ không có số được bỏ qua — VD sheet chỉ ghi List công việc thì
  Trả lời KH / Làm việc nhóm ngày đó không có số liệu). Trưởng nhóm sale: tháng 12/2026 tự ĐẠT to-do từ 22/12, từ
  01/2027 ba phần này = % To-do leader cả tháng (xem dòng To-do leader); Hỗ trợ khách có chi phí
  chỉ tính khi đã duyệt. Kế toán sửa "% Công nợ đạt" cả tháng của từng sale (KPI theo sale → bấm tên sale → mục "Sửa % Công nợ đạt tháng …";
  kế toán / BGĐ / quản trị, số 0–100, tối đa 1 chữ số thập phân, bắt buộc ghi lý do, để trống / "Bỏ sửa" = về số CRM; tháng đã chốt phải mở
  chốt trước): số sửa thay số CRM ở bảng KPI theo sale, trung bình team, KPI tổng hợp, bản chốt; ô có ✎ và "CRM tính X%" — bảng từng ngày
  vẫn là số CRM; nhật ký sửa ở kpi_cong_no_sua. Chốt tháng: kế toán / BGĐ / quản trị chốt từ ngày 3 tháng sau → các tab KPI hiện số chốt, không tính lại (đổi khách,
  chấm muộn, KiotViet sửa đơn sau khi chốt đều không đổi số), đặt chỉ tiêu / trọng số tháng đó bị chặn (to-do, Hỗ trợ khách vẫn sửa được nhưng
  không làm đổi số đã chốt); mở lại phải ghi lý do.
- Công nợ → Nợ/doanh số (ty_le_no_doanh_so): nợ cuối tháng (phần khách còn nợ, không trừ khách trả trước) ÷ doanh số hoá đơn hoàn thành trong tháng, chia theo sale phụ trách khách và team; càng thấp càng tốt, so với tháng trước theo điểm %.
- Trang Công nợ (cong_no; bảng Team → sale ty_le_no_doanh_so): tiền khách trả coi là trả cho hoá đơn cũ trước, nên nợ nằm ở các hoá đơn mới
  nhất; quá hạn = phần nợ ở hoá đơn đã quá hạn nợ của khách (hạn riêng, không có thì hạn chung 30 / 60 / 90 ngày). Trên màn hình chỉ có một
  cách chia: theo SỐ NGÀY QUÁ HẠN — trong hạn · quá hạn tới 30 ngày · 31–90 · TRÊN 90 NGÀY (o90p, nghĩa là quá hạn hơn 90 ngày, không phải
  hoá đơn hơn 90 ngày tuổi; tuổi theo ngày hoá đơn b0…b3 chỉ còn ở Excel / Google Sheet). Nợ có từ trước dữ liệu CRM (dấu *) tính vào trên 90
  ngày. Sắp đến hạn = phần chưa quá hạn đến hạn trong 7 ngày tới (kể cả hôm nay). Nhãn từng sale / team so cuối tháng trước: Nợ xấu đi khi
  nợ quá hạn hoặc phần quá hạn trên 90 ngày tăng; Nợ tốt lên khi nợ quá hạn giảm và phần trên 90 ngày không tăng; còn lại Giữ mức — lệch từ
  5% và từ 5 triệu (cả công ty 10 triệu), như Tổng quan; team Kế toán / Khác và khách chưa gán sale không xếp nhãn. Dòng tiền tháng: nợ đầu
  tháng + mua − trả hàng − đã thu + khách trả dư = còn nợ (chỉ khách có nợ đầu hoặc cuối tháng; tổng nợ, nợ đầu tháng, còn nợ không trừ khách
  trả trước / trả dư — kể cả ở dòng team / sale). Tháng cũ:
  số là cuối tháng đó; mục "hôm nay" (sắp đến hạn, vượt hạn mức…) chỉ có ở tháng này. Bố cục tab Công nợ (chỉ đường cho người hỏi): Kết luận
  nhanh → thẻ "Sức khoẻ công nợ" (Tổng nợ phải thu · Nợ quá hạn · Nợ / doanh số, thanh 4 phần theo số ngày quá hạn, dòng tiền tháng, Cần chú ý,
  6 tháng) → một bảng Team → sale → khách (bấm một số / chip ở trên là bảng lọc đúng các khách tạo nên số đó, dòng Tổng = số vừa bấm; ô tìm
  tên / mã / SĐT; "Đủ cột" hiện đủ các cột cũ; "Không gom" = danh sách khách) → "⚙ Cài đặt công nợ" (chỉ kế toán / quản lý: hạn nợ chung,
  nhập hạn nợ & hạn mức, nhắc công nợ tự động) → "Cách tính & cách chấm". Bấm tên khách = cửa sổ chi tiết (có nút "+ Nhắc nợ").
- Chấm công nợ (tab trong trang Công nợ, crm_view cham_cong_no): phạt sale theo nợ quá hạn của khách, 2 đợt / tháng — Lần 1 mốc ngày 15, Lần 2
  mốc ngày cuối tháng (23:59 giờ Việt Nam, ngày lịch, không dời khi trùng cuối tuần / lễ); chính thức từ đợt kế toán đặt ở ⚙ (start — mặc định Lần 1
  tháng 01/2027; đợt trước đó chỉ tính thử để so). Nợ tại mốc = nợ tính lùi về 23:59 ngày mốc (như "Còn nợ cuối tháng" trang Công nợ); ân hạn
  grace_days ngày (mặc định 7, kế toán đổi ở ⚙): phiếu thu và phiếu trả hàng (không huỷ) trong số ngày đó sau mốc được trừ ("Thanh toán trong ân hạn"), hoá đơn mới sau mốc không cộng, tiền về sau ân hạn không trừ.
  Nợ thực tế = nợ tại mốc − thanh toán trong ân hạn − điều chỉnh tay của kế toán (tiền đã nhận chưa lên KiotViet). Ngày HĐ gần nhất = hoá đơn
  hoàn thành > 0đ mới nhất tới mốc (hoá đơn 0đ không làm mới hạn); hạn trả = ngày đó + số ngày được nợ (đăng ký riêng cho chấm phạt: 3 / 7 / 15 /
  30 ngày — N3 / N7 / N15 / NT, nhập từ file "Đăng ký thời hạn thu công nợ"; khác hạn nợ của trang Công nợ); số ngày quá hạn = mốc − hạn trả. Số
  tiền quá hạn = nợ thực tế − hạn mức tiền được nợ (chưa đăng ký số ngày = 0 ngày, chưa có hạn mức = 0 — vào danh sách kiểm). Chỉ phạt khi
  vừa quá hạn vừa vượt hạn mức: 1–5 ngày 5%, 6–15 ngày 8%, 16–30 ngày 15% × số tiền quá hạn ÷ 30 × số ngày quá hạn (làm tròn tới đồng
  từng dòng); từ 31 ngày (mục 6.2) phạt cố định mỗi đợt theo nợ thực tế: tới 5 triệu (kể cả dưới 1 triệu) 200.000, tới 10 triệu 500.000,
  trên 10 triệu 1.000.000. Mục 6.1 kế toán áp tay theo số tiền quá hạn: dưới 200 triệu 100.000, 200–500 triệu 200.000, trên 500 triệu 500.000.
  Khách của sale thuộc diện chấm (Xếp team, trừ team Kế toán / Khác); khách (Chưa gán) chưa tính; khách sếp tính như khách thường theo hạn
  mức đã đăng ký. Kế toán miễn (Thu COD / ship thu tiền, đơn do sếp lên, hàng chưa giao, ký gửi live, lịch thanh toán cố định, khách hẹn
  trả, Khác…), áp 6.1, sửa tiền phạt, đổi sale chịu phạt — đều có lý do, vẫn giữ số CRM tính. CRM tự tính NHÁP sáng hôm sau ngày hết ân
  hạn, tự tính lại sau mỗi lượt đồng bộ; kế toán chốt (khoá — chỉ khi số đã tính sau một lượt đồng bộ sau ngày hết ân hạn và kế toán xác
  nhận đã nhập đủ phiếu thu, kể cả phiếu lập lùi ngày) hoặc mở lại (ghi lý do). Nợ lẻ: nợ thực tế dưới 100.000đ (mặc định, kế toán đổi
  được) không tính — tiền lẻ, phí ship sót. Khách chưa đăng ký hạn bị tính 0 ngày / hạn mức 0 nên dòng ghi "do chưa đăng ký hạn". Sale tại
  mốc giữ như lần tính đầu nếu không có lịch sử đổi sale sau mốc. Số nháp / thử chưa phải số phạt chính thức. Sale chỉ thấy dòng của mình,
  trưởng nhóm thấy team.
  Mục con "Hạn nợ đã đăng ký" (crm_view han_no_dang_ky): số ngày được nợ + hạn mức từng khách theo file đăng ký — khớp theo mã KH, tên khách
  và sale lấy từ CRM (không theo tên / người phụ trách ghi trong file); kế toán sửa từng khách hoặc nhập lại file. Mỗi đợt CRM tự tính, không
  cần nhập file — chỉ nhập lại khi hạn nợ / hạn mức thay đổi.
  Mục con "Xem trước đợt sắp chấm" (crm_view xem_truoc_cham_cong_no): ngày xuất chính thức vẫn là mốc 15 / cuối tháng, nhưng từ ngày 10 (Lần 1)
  / 25 (Lần 2) — kế toán đổi ở ⚙ — CRM lập danh sách "nếu chốt tại mốc với nợ như bây giờ" (nợ hiện tại, số ngày quá hạn tính tới ngày mốc,
  cùng bậc % / 6.2 / nợ lẻ / phạm vi như đợt thật) và báo chuông kế toán; kế toán xem (bấm Tính lại xem trước lúc nào cũng được) rồi bấm
  "Gửi cho sale" → mỗi sale có khách dự kiến bị phạt nhận chuông. Mỗi khách có "cần thu tối thiểu" (đưa nợ về ≤ hạn mức; hạn mức 0 thì về dưới
  ngưỡng nợ lẻ; làm tròn lên nghìn đồng) và hạn chót thu = hết ngày mốc + số ngày ân hạn (grace_days, mặc định 7 — đọc grace_end trong dữ
  liệu; tiền về tới lúc đó được trừ ở đợt thật). Qua mốc mà còn ân hạn: trang vẫn mở cho đợt đó (nợ tại mốc trừ tiền khách đã trả trong ân
  hạn tới nay, cần thu = phần còn thiếu), kế toán gửi / gửi lại được tới hạn chót. Số luôn tính lại mới nhất — khách trả bớt là số giảm.
  Sale / trưởng nhóm chỉ xem được sau khi kế toán gửi. Tiền phạt dự kiến chưa phải số phạt chính thức.
  Sửa tay sau ân hạn: ân hạn chỉ vài ngày (grace_days), nhưng ở đợt NHÁP kế toán vẫn bấm ✎ Sửa một dòng → Điều chỉnh (tiền khách đã trả thêm
  / chưa lên KiotViet, kể cả trả sau ân hạn — bắt buộc ghi chú) để giảm phạt, CRM tính lại ngay; cửa sổ sửa gợi ý số khách đã trả sau ân hạn
  trừ HĐ mới sau mốc (tiền trả có thể là cho HĐ mới — kiểm trước khi trừ), ô đang có số thì hỏi thay hay cộng thêm. Đợt đã chốt thì Mở lại
  (ghi lý do) rồi mới sửa.
  Sửa số ngày quá hạn tới mốc (kế toán / quản lý dữ liệu): cửa sổ khách của Xem trước (cả khi đợt CHƯA có bản nháp) và của Đợt chấm (nháp) có
  ô "Số ngày quá hạn tới mốc" + lý do bắt buộc — chỉ cho đợt đó (đợt sau CRM lại tự tính), áp cho cả xem trước lẫn đợt chính thức (nháp tạo
  sau tự áp). Để trống = theo CRM, 0 = coi như chưa quá hạn (không phạt), tối đa 3650 ngày. Số sửa tay thay số CRM tính khi xét bậc % / mục
  6.2 / công thức (xem trước: quá hạn hôm nay = số sửa tay − số ngày còn tới mốc); hạn trả vẫn là ngày thật; Miễn / Sửa tiền phạt / 6.1 vẫn
  đè lên. Bảng, thẻ, công thức, Excel ghi dấu ✎ "kế toán sửa" kèm số CRM tính (late_auto); có nhật ký. Khách có cảnh báo "HĐ cũ nhất còn nợ:
  N ngày": nút "Tính từ HĐ cũ nhất" điền sẵn N − số ngày được nợ (theo ô Số ngày được nợ đang gõ) và lý do mẫu (vẫn phải bấm Lưu). Số sửa
  tay giữ tới khi chốt; CRM lưu căn cứ lúc sửa (số CRM tính, HĐ cũ nhất còn nợ, nợ) — căn cứ đã đổi (vd khách trả HĐ cũ trước mốc) thì
  mục Kiểm (Xem trước và Đợt chấm) báo "căn cứ lúc sửa đã đổi — kiểm lại": giữ số thì mở khách bấm Lưu, theo CRM thì xoá số rồi Lưu.
  Khách có số sửa mà không còn trong bản xem trước / đợt: mục Kiểm liệt kê, bấm Bỏ sửa. Nhật ký ở nút Nhật ký (Xem trước, cả khi đợt chưa
  có nháp). Sale / trưởng nhóm chỉ xem kết quả, không sửa được; lý do sửa sale xem ở Đợt chấm khi đợt đã tính (Xem trước không có lý do).
- Hỗ trợ khách (trang Sự kiện → tab Lặp lại → Hỗ trợ khách): lần hỗ trợ mới có chi phí tự gửi đề xuất "Chi phí hỗ trợ khách" (kế toán bán hàng duyệt lần 1,
  sếp duyệt lần 2; bị trả lại thì sửa lần hỗ trợ là gửi lại). Mỗi lần đi điểm bán / tặng quà trải nghiệm / mời khách lên VP ký HĐ ghi quà (SL × đơn giá) + chi phí phát sinh; doanh thu cần bán
  = tổng chi phí × hệ số (mặc định 100 = chi phí chiếm 1%); doanh số sau hỗ trợ = hoá đơn KiotViet của khách từ ngày hỗ trợ, chỉ nhóm hàng đã chọn
  (tên hàng chứa từ khoá, vd Dermaxilic; có thể tính thêm hàng độc quyền mới), trừ hàng trả, bỏ dòng 0 đồng; đủ thì Đạt.
  Hạn theo dõi = ô Hạn đạt; để trống = theo dõi đến khi đạt (không có hạn, không bao giờ Hết hạn). Chi phí duyệt xong (cả kế toán bán hàng
  và sếp) → lần đó vào Công việc › Việc cần làm của sale phụ trách (khối "Hỗ trợ khách đang theo dõi", thanh tiến độ Đã bán / Cần bán, còn
  thiếu, hạn) tới khi Đạt / Hết hạn / Đã dừng thì tự rời; sale phụ trách nhận thông báo mở Việc cần làm. Lần cũ không có đề xuất không vào khối này;
  người phụ trách khớp tài khoản như KPI tổng hợp (không theo bí danh sale).
- Tỉ trọng hàng hoá (tab trong trang Hàng hoá, ti_trong_hang_hoa): biểu đồ tròn tổng hàng hoá → ĐQ mới / ĐQ cũ / thông thường / tồn
  lâu – cận date → thương hiệu (chỉ nhóm độc quyền) → từng mã; hàng thông thường hiện top 10 mã + "Hàng khác". Tỉ trọng = doanh thu (hoặc
  số lượng) của phần đó ÷ tổng của mức cha; "điểm" = tỉ trọng kỳ này − tỉ trọng kỳ trước (cùng số ngày ngay trước). Doanh thu = tiền hàng
  các dòng > 0đ trên hoá đơn hoàn thành trong kỳ, chưa trừ hàng trả; số lượng cũng chỉ tính các dòng đó (quà 0đ không tính). Nhóm theo
  nhãn hiệu KiotViet (ánh xạ ở Cài đặt) như tab Hàng độc quyền nên doanh thu nhóm / thương hiệu khớp tab đó; thương hiệu nhận từ tên hàng,
  một thương hiệu có thể có ở cả ĐQ mới lẫn ĐQ cũ (theo nhãn từng mã); không áp thiết lập ẩn / đổi nhóm của trang Khách mục tiêu.
  Phần "Hàng khác" / "Khác" (ngoài 10 mã lớn nhất kỳ này) không so điểm với kỳ trước: 10 mã chọn theo kỳ này nên phần còn lại
  gần như luôn "giảm" — muốn nói về phần đuôi thì so tỉ trọng top 10 của từng kỳ.
- Đối chiếu VAT (tab trong trang Hàng hoá, doi_chieu_vat; kế toán / BGĐ): MISA chỉ có hàng có hoá đơn VAT, KiotViet là hàng thực tế. Kế toán tải
  file "Tổng hợp tồn kho" MISA từng kỳ; tồn KiotViet cuối kỳ lấy từ file Xuất nhập tồn KiotViet cùng ngày cuối, hoặc bản CRM tự lưu cuối mỗi
  ngày. Mỗi mã (đơn vị KiotViet, quy đổi 1 set = N miếng…): bán có VAT = min(bán KiotViet, xuất kho MISA), không VAT = phần còn lại; tồn có VAT
  = min(tồn KiotViet, tồn MISA), không VAT = phần KiotViet vượt MISA, MISA dư = VAT trên sổ mà kho không có. 100% = tổng bán / tồn KiotViet.
  Nhãn tên KiotViet "(VAT)" = có VAT, "XVAT" = bắt buộc xuất hoá đơn VAT (cả hai là hàng VAT); trang cảnh báo hàng XVAT bán không VAT
  hoặc còn hàng mà MISA hết VAT. Mã MISA ghép theo mã KiotViet (bỏ đuôi "_cũ",
  "_ vat cũ", ".1"), kế toán ghép tay / bỏ qua mã còn lại.
- Hàng tặng (tab trong trang Hàng hoá): chỉ để theo dõi quà có tặng đúng sản phẩm không, không tính thưởng / phạt. Dòng 0 đồng trên hoá đơn
  (thành tiền 0, kể cả chiết khấu 100%; hoá đơn Hoàn thành + Đang xử lý) = hàng tặng; quà khớp luật 2 tab của file chính sách bán hàng: tab
  HÀNG TẶNG CHƯƠNG TRÌNH KHUYẾN MÃI CÁC HÃNG → KM "HÀNG TẶNG THEO CHƯƠNG TRINH" (đúng chữ ô chọn của file, "TRINH" không dấu), tab
  HÀNG TẶNG ĐỘC QUYỀN → "HÀNG TẶNG ĐỘC QUYỀN"; khách HÀNG MANG SANG VP → "HÀNG MANG SANG VP"; khách sếp (mã khách ở Cài đặt Hàng tặng)
  mà ghi chú hoá đơn có chữ "tặng" → "HÀNG TẶNG SẾP YÊU CẦU"; không thấy ở đâu → để trống (Chưa có chương trình). Được tặng tối đa = Σ sàn(SL mua ÷ N) × M, các mã cùng tỉ lệ N:M cộng chung số mua; tab độc quyền mỗi quà một chương
  trình riêng (tặng chồng); tab các hãng "A + B" là tặng kèm cả hai, xuống dòng / "/" / "hoặc" là chọn 1. File luật còn ghi mã cũ thì CRM dùng
  luật đó cho mã đang bán (mã tương đương). Quà của hàng khác → Cần xem (thường do file luật chưa có mã), dòng kế toán đã tắt → Sai quà. Hoá
  đơn có 2 mã quà ra 2 dòng; ghi chú chỉ ghi hàng mua mà quà thuộc về; đơn gộp theo ghi chú KiotViet ("GỘP CÙNG HDx") ghi "HDa+HDb"; đơn sửa .01
  chấm theo luật ngày đơn gốc; hàng trả trừ vào số mua / số quà. KD lên đơn = tên gọi người bán (Cài đặt Hàng tặng). Quà ngoài chương trình ghi lý do trung tính
  (tặng khách trải nghiệm, hàng tặng sự kiện…), không chép tên / số điện thoại / địa chỉ trong ghi chú KiotViet. CRM tự đọc lại sheet mỗi
  giờ (7h–21h); thay đổi trên sheet mặc định áp từ ngày đọc, quản lý chọn "sửa nhầm" để áp cho cả ngày trước.
  Sai / thiếu thì kế toán, BGĐ, quản trị sửa ngay trên CRM (kế toán không cần file theo dõi nữa): ✎ sửa dòng mã hàng của một ngày (SL tặng,
  KD lên đơn, ghi chú, KM, kết quả) hoặc dòng của một hoá đơn (dòng mã hàng tự tính lại), "＋ Thêm dòng" cho quà CRM không thấy trên hoá
  đơn, "Không phải quà" để ẩn dòng CRM nhận nhầm (xem lại / bỏ ẩn ở mục Dòng đã ẩn). Số trên trang, Excel và số trợ lý đọc đều đã gồm các
  bản sửa này (nhãn "sửa tay" / "thêm tay"); đang lọc sale / chi nhánh thì dòng mã hàng hiện số CRM tự tính của phần đang lọc.
- Thưởng chiến dịch: CRM tự tính tiến độ thưởng từng khách theo hoá đơn KiotViet cho các chương trình của nhãn hàng; chương trình Nạ Krlab tính theo
  quà khách đăng ký (cột THƯỞNG): 6.600 set = 1 vé Hàn Quốc, 10.000 set = iPhone 18 Pro Max 512GB, 12.000 set = iPhone 18 Pro Max 1TB.
- Khách tiềm năng có 3 bảng: Chân dung KH, Tặng quà (mỗi đợt quà là một chiến dịch, bước: làm banner → gửi quà → nhắn chúc → hẹn gặp → đã gặp;
  so doanh số trước / sau khi nhận quà), Đi tương tác (khách mới gom link Facebook sau sự kiện: sẽ tương tác → sếp đã tương tác → đã chia sale →
  sale đang làm quen → đã có Zalo → đang trao đổi bán hàng → có đơn). Loại khách: khách cũ (đã có đơn KiotViet), khách mới, đối tác / khác.
  Trạng thái chăm: Sẽ = khách mới chưa có đơn; Đang = khách cũ, đối tác, khách mới đã có đơn. Nhân viên công ty không tính ở phần này.
- Data khách mới (tab thứ 4 của Khách tiềm năng; data_khach_moi, data_khach_moi_bao_cao; thay sheet "theo dõi khách mới các bộ phận phân bổ
  cho sale"): mỗi bộ phận nhận khách (sếp, hotline, marketing, HCNS, trợ lý…) tự nhập hoặc dán từ Excel → kế toán (quyền chia data) chia cho
  team → trưởng nhóm giao cho sale trong team → sale chăm, ghi trạng thái (chưa liên hệ / đang chăm / đã lấy hàng / chưa lấy hàng), lý do chưa
  lấy hàng, giải pháp, link nhóm Zalo. Ai cũng xem được data mình nhập; trưởng nhóm data của team; sale data giao cho mình; kế toán / BGĐ tất
  cả. Đã lấy hàng = CRM tự thấy hoá đơn KiotViet hoàn thành > 0đ của khách đó (khớp mã KH, không có thì 9 số cuối SĐT) TỪ NGÀY NHẬN trở đi
  ("tự khớp KiotViet"; đè trạng thái sale chọn); giá trị = tổng tiền hàng các hoá đơn đó tới nay, trừ hàng trả của chính các hoá đơn đó;
  một khách có nhiều dòng data thì mỗi hoá đơn chỉ tính cho dòng nhận gần nhất trước hoá đơn. Không khớp được KiotViet thì theo trạng thái +
  giá trị sale nhập tay. Báo cáo như tab BÁO CÁO của sheet: đã phân bổ = đã có sale nhận; % ra đơn / tổng = đã lấy hàng ÷ tổng data; % ra
  đơn / đã phân = đã lấy hàng ÷ đã phân bổ; chưa cập nhật = tổng − đã lấy − chưa lấy; % nhận data của sale = data sale nhận ÷ tổng đã phân bổ.
  Việc cần làm: kế toán thấy data chưa chia (quá 4 giờ đỏ), trưởng nhóm data của team chưa giao sale, sale data chưa liên hệ (quá 24 giờ đỏ).
- Công việc: 4 tab — Việc cần làm (việc chăm sóc khách của sale, việc được giao / nhắc, to-do chưa báo, sinh nhật khách, lịch Hỗ trợ khách hôm nay /
  sắp hết hạn chưa đạt, Hỗ trợ khách đang theo dõi (đã duyệt chi phí, có thanh tiến độ — không tính vào số việc), đề xuất chờ duyệt /
  bị trả lại; gợi ý: sinh nhật, đến kỳ mua lại, khách giá trị ngừng mua, công nợ quá hạn), To-do list sale,
  To-do leader (chỉ trưởng nhóm sale và BGĐ / quản lý thấy), Cảm nghĩ video.
  Hỗ trợ khách và Chiến dịch banner không còn là tab của Công việc: nằm ở trang Sự kiện → tab Lặp lại.
  Nhắc công nợ: CRM tự tạo việc "Nhắc công nợ" trong Việc cần làm của sale phụ trách khi khách có nợ quá hạn (sau mỗi lần đồng bộ KiotViet);
  khách chưa gán sale / sale không có tài khoản CRM có trang Công việc → người nhận mặc định chọn ở khối "⚙ Cài đặt công nợ" trang Công nợ (chưa chọn thì chưa tạo).
  Mỗi khách 1 việc nhắc đang mở; làm xong thì tháng sau mới nhắc lại; khách hết nợ quá hạn thì CRM tự đóng việc; sale nghỉ / khách chuyển
  sale thì việc tự chuyển sang người nhận mới. Bắt đầu từ ngày đặt ở trang Công nợ (mặc định 25/12/2026); kế toán / quản lý bật tắt ở khối
  "Nhắc công nợ tự động" trong "⚙ Cài đặt công nợ" cuối trang Công nợ (crm_view nhac_cong_no); người khác thấy trạng thái ở chân bảng.
- To-do leader (todo_leader, todo_leader_tuan, todo_leader_thang, báo cáo ngày của team todo_leader_bao_cao_ngay): việc riêng của trưởng nhóm sale theo 4 bước, ngày làm việc thứ Hai – thứ Bảy
  trừ ngày lễ và ngày trưởng nhóm nghỉ (Bảng công); hạn rơi vào ngày nghỉ thì lùi sang ngày làm việc kế tiếp trong kỳ (hết kỳ thì về ngày làm
  việc trước đó; hạn đặt chỉ tiêu về ngày làm việc trước ngày 05 vì sau ngày 05 trưởng nhóm không đặt được nữa). 1. Thiết lập mục tiêu: mọi sale trong
  team (không gồm trưởng nhóm) có chỉ tiêu tháng ở KPI sale trước hết ngày 05 → CRM tự chấm, chốt kết quả lúc hết hạn. 2. Lên kế hoạch: kế hoạch
  tháng (mục tiêu team, trọng tâm, phân việc từng sale; hạn ngày 05) và kế hoạch tuần (thứ Hai) → BGĐ duyệt (kế toán / quản lý chỉ xem). 3. Bám sát & điều chỉnh:
  mỗi ngày to-do sale của team đã báo được chấm trong 48 giờ (tính lần chấm đầu; ngày lễ / ngày trưởng nhóm nghỉ cộng thêm; tự chấm, ngày đã xong
  thì giữ nguyên kết quả) và bấm "Đã xem" báo cáo ngày của team ngay trong ngày (tự chấm); thứ Sáu
  check-in tuần (CRM điền sẵn doanh số tuần so chỉ tiêu, % to-do ĐẠT, % trả lời Zalo đúng hạn; trưởng nhóm ghi nhận xét + điều chỉnh) → BGĐ duyệt.
  4. Review & rút kinh nghiệm: mỗi tuần review 1-1 đủ thành viên hoặc có buổi họp team (hạn thứ Bảy) → BGĐ duyệt; mỗi tháng ít nhất 1 bài ở Bài
  Học → tự chấm. Mẫu đã nộp mà quá 48 giờ (tính từ hạn hoặc lúc nộp nếu nộp trễ) chưa ai duyệt: đúng hạn = ĐẠT, trễ = CHƯA ĐẠT; BGĐ chấm đè được
  mọi việc (việc còn hạn chưa làm thì chưa chấm), CHƯA ĐẠT phải ghi lý do. % To-do leader tháng = ĐẠT ÷ (ĐẠT + CHƯA ĐẠT). Từ KPI tháng 01/2027 ba phần to-do của trưởng nhóm sale trong
  KPI chấm điểm = % này (12/2026: to-do trưởng nhóm tự ĐẠT, không chấm). Nhắc bằng chuông + thông báo đẩy (không Zalo): ngày 03 – 05 chỉ tiêu và
  kế hoạch tháng, thứ Hai kế hoạch tuần, thứ Sáu check-in, 3 ngày cuối tháng bài học. Trưởng nhóm mới lên giữa tháng: BGĐ đặt ngày bắt đầu tính riêng ở ⚙ Danh sách việc.
- Giao việc & KPI: việc nội bộ các phòng (mới giao → đang làm → chờ duyệt → đã duyệt; cần sửa, tạm dừng, dừng). KPI năng suất theo giờ: giờ khoán
  8h thứ 2–6, 4h thứ 7; hệ số hạn đúng hạn 1, trễ ≤ 1 ngày 0,8, trễ hơn 0,6; mỗi lần phải sửa trừ 10%; quản lý được cộng 20% giờ việc đã giao
  (mỗi phòng chỉnh được). KPI chỉ tiêu theo tuần: tuần thứ 2–thứ 7, tuần vắt tháng thuộc tháng chứa thứ 5; % hoàn thành tối đa 130%;
  ≥ 85% Đạt, ≥ 70% Cần cải thiện; người có Tổng CV cao nhất được +10 điểm; KPI trưởng phòng = bình quân nhân viên;
  KPI tháng = 50% chỉ tiêu + 50% năng suất.
- Bảng công: chấm công thực tế, đơn từ (phép, nửa ngày, không lương, công tác, đi muộn, về sớm, quên chấm công → HCNS duyệt), báo cáo ngày.
  Đăng ký lịch làm: F làm cả ngày; S làm sáng / C làm chiều (nghỉ nửa còn lại không lương); N nghỉ không lương; P phép; PS / PC nửa ngày phép;
  KK kiểm kho, CTT công tác tỉnh (tính cột riêng); ON online, T teambuilding, CT công tác (tính công); L lễ, Ô ốm, CĐ chế độ, TS thai sản (có lương);
  NT nghỉ tuần, NB nghỉ bù; OF nghỉ việc. HCNS khoá đăng ký theo tuần / tháng.
- Đào tạo (dao_tao): tài liệu học theo khoá (video / tệp tải lên máy chủ, hoặc link YouTube / Google Drive); mọi tài khoản xem và tải về;
  tạo khoá, đăng / sửa / xoá tài liệu cần quyền Đào tạo (mặc định BGĐ, quản trị); tệp tối đa 2 GB; video nên là MP4 để xem được trên mọi máy.
- Đăng bài (lich_dang_bai, thong_ke_dang_bai): 16h AI soạn bài ngày mai theo khung giờ của từng fanpage công ty và từng sale; bài fanpage
  phải được duyệt rồi CRM tự đăng đúng giờ qua API Meta; bài nhóm Facebook sale tự đăng tay (Meta không cho API đăng vào nhóm / trang cá nhân),
  tới giờ CRM nhắc, sale dán link bài để được tính. Bỏ lỡ = đã duyệt, quá giờ mà chưa dán link. Trưởng nhóm duyệt bài sale cùng team.
- Zalo sale (zalo_sale; nhóm menu Mạng xã hội cùng Đăng bài): sale dùng nick Zalo công ty cấp, máy Zalo chạy ẩn trên VPS, CRM chỉ lưu
  giờ nhắn / ai gửi / tên khách, không lưu nội dung (quản lý / BGĐ xem mọi nick, trưởng nhóm nick của team, sale nick của mình; kế toán không
  có trang này; nội dung chỉ hiện khi mở hội thoại). Thẻ phân loại Zalo của nick (sale tự gắn trên Zalo) chia hội thoại: thẻ NỘI BỘ (⚙ chọn,
  VD Nội Bộ Cty, KHÁCH TEAM — không tính trả lời, không tính chào hàng), thẻ NHÓM KHÁCH (mặc định thẻ có chữ "KHÁCH", VD NHÓM KHÁCH HÀNG ĐANG
  ĐẢM NHẬN — nhóm cần theo dõi trả lời), thẻ NHÓM CỘNG ĐỒNG (mặc định thẻ có chữ "CỘNG ĐỒNG", VD NHÓM CỘNG ĐỒNG CHÀO HÀNG). Lượt khách = tin
  đầu tiên của khách sau tin của sale, chỉ ở chat 1-1 (trừ hội thoại nội bộ) và nhóm khách (khách = thành viên không phải nick công ty;
  nick công ty khác — VD quản lý — trả lời trong nhóm khách thì lượt đó tính là đã trả lời, bài tự đăng không tính);
  nhóm cộng đồng / nhóm khác không ghi nhận (hoạt động liên tục, CRM không lưu tin thành viên); không tính sticker / cuộc gọi / nhắc hẹn,
  hội thoại giữa các nick công ty; trả lời = tin đầu tiên sale tự gửi sau đó (tin tự động không tính). Đúng hạn = trả lời trong 30 phút LÀM
  VIỆC: ca của sale ở Bảng công (hoặc giờ cố định ở ⚙), trừ nghỉ trưa (mặc định 12:00–13:30), bỏ ngày lễ / ngày nghỉ, nghỉ nửa ngày chỉ
  tính nửa còn lại; khách nhắn ngoài giờ thì tính từ đầu ca kế tiếp; quá hạn mà chưa trả lời cũng là chậm; nick mất kết nối lúc khách chờ =
  thiếu dữ liệu (không tính chậm, không vào KPI — CRM báo sale + trưởng nhóm khi nick mất kết nối quá lâu trong giờ làm); tin sale đã thu
  hồi không tính là trả lời; quản lý / trưởng nhóm miễn được một lượt (ghi lý do); hội thoại gắn thẻ nội bộ / nhóm thôi gắn thẻ nhóm khách
  thì lượt khách không bao giờ là chậm, không vào KPI (áp cho tháng này và tháng trước nếu chưa chốt KPI; tháng đã chốt giữ nguyên). Tab
  Tin nhắn lọc theo loại hội thoại (khách chat riêng — mặc định, nhóm — nhóm khách lên trước, tất cả) và thẻ Zalo của nick (chỉ xem / ẩn
  thẻ, VD ẩn NHÓM CỘNG ĐỒNG CHÀO HÀNG), bộ lọc nhớ theo người xem. Từ 01/2027 (⚙ tháng bắt đầu) KPI "Trả lời KH" của sale có nick = tổng
  lượt đúng hạn / tổng lượt cả tháng (bỏ lượt miễn, chưa tới hạn, thiếu dữ liệu, không tính); tháng đã chốt giữ số chốt; tháng 12/2026 trở
  về trước không đổi. To-do ⚡ tự điền BẮT ĐẦU TỪ 01/01/2027 (⚙ Zalo sale "ngày bắt đầu tự điền to-do", zl_cfg.todo_from — trước ngày
  đó, kể cả cả tháng 12/2026, sale báo tay như cũ và trưởng nhóm chấm; ô ⚡ trống những ngày đó là bình thường, không phải lỗi ghép nick).
  Chỉ các cột này: Zalo cá nhân = số khách 1-1 khác nhau sale tự nhắn trong ngày (bỏ hội thoại nội
  bộ), Nhóm cộng đồng Zalo = số NHÓM cộng đồng khác nhau sale nhắn / đăng ít nhất 1 tin trong ngày (nhóm gắn thẻ nhóm cộng đồng; nick chưa
  có thẻ đó thì mọi nhóm trừ nhóm khách / nội bộ) — sale không sửa hai số đó; Kết bạn Zalo = số người ĐÃ ĐỒNG Ý kết bạn với nick là số
  TỐI THIỂU (sale gửi lời mời nhiều hơn thì ghi số lời mời đã gửi, lớn hơn — ô đó thành báo tay, trưởng nhóm chấm); nick mất kết nối quá
  lâu trong giờ làm mà chưa đủ KPI thì không tự điền (sale báo tay). Hết ngày làm việc CRM TỰ CHẤM các ô ⚡ còn số tự đếm (Zalo và Đăng bài
  Fanpage): số ≥ KPI của việc = ĐẠT, thiếu = CHƯA ĐẠT, người chấm ghi "CRM tự chấm (Zalo)" / "CRM tự chấm (Đăng bài)"; trưởng nhóm / kế
  toán vẫn sửa được kết quả. Ô chưa đếm được (việc không có ⚡, ngày nick mất kết nối, ô sale tự nhập đè số) thì sale báo tay + trưởng nhóm
  chấm như cũ. Ô CRM tự chấm không tính vào việc "Chấm to-do của team trong 48 giờ" của To-do leader. Gọi điện khách hàng = số khách
  sale gọi qua Zalo và Đăng bài Fanpage = số bài fanpage đã đăng qua trang Đăng bài do chính sale tạo là số TỐI THIỂU (sale ghi số lớn
  hơn nếu gọi điện thoại / đăng ngoài CRM, không ghi nhỏ hơn được). Nhóm tư liệu ảnh SP đẹp = số bài sale đăng vào nhóm Zalo có chữ
  "TƯ LIỆU" trong tên nhóm (tin cách nhau ≤ 5 phút là một bài; số tối thiểu; nick không ở nhóm tư liệu nào thì sale báo tay). Các việc
  khác (Facebook, Sản phẩm 24 bài, Nhóm sỉ riêng, Nhóm content, Chi tiết cuộc gọi, Làm việc nhóm) sale báo tay. HAI PHẦN TÁCH BẠCH: KPI /
  to-do là ĐỦ mọi hoạt động của nick (chào hàng, nhóm cộng đồng, kết bạn, gọi điện, tư liệu) — không bao giờ lọc theo nhóm của ai; còn TRẢ
  LỜI KHÁCH (Trả lời chậm, % đúng hạn, KPI Trả lời KH) chỉ tính khách của CHÍNH sale đó: chat 1-1 (trừ thẻ nội bộ) + nhóm khách của sale
  đó. Nhóm của ai tự nhận theo TÊN nhóm: tên kết thúc bằng "– <tên viết tắt> LyByn" là nhóm của sale đó — chỉ nick của sale đó có lượt khách,
  sale khác ở trong nhóm không trả lời là bình thường (nick công ty khác trả lời vẫn là đã trả lời); nhóm không có đuôi đó thì theo thẻ nhóm
  khách của nick; nhóm cộng đồng không tính trả lời. Quản lý chỉ sửa ngoại lệ ở Zalo sale › Nick Zalo › Sửa ngoại lệ (thêm / bỏ nhóm tính
  trả lời cho nick, ghép tên viết tắt chưa nhận ra với sale; ⚙ tắt được việc nhận theo tên). Đăng bài có thể thêm nơi
  đăng "Nhóm Zalo": bài đã duyệt, tới giờ CRM gửi vào các nhóm đã chọn qua nick đó (giới hạn lượt / nick / ngày, không đăng trang cá nhân).
- Nhân sự: hồ sơ, hợp đồng (báo trước 30 ngày khi sắp hết hạn), tuyển dụng (tin, ứng viên theo vòng), đánh giá định kỳ (tự chấm → quản lý chấm, xếp loại A/B/C/D).
- Sự kiện có 2 tab: Lặp lại (hoạt động làm đi làm lại: Hỗ trợ khách, Chiến dịch banner — mỗi tab con chỉ hiện khi có quyền trang đó) và Sự Kiện Lớn
  (vd sự kiện Hàn Quốc: quy trình liên phòng ban theo từng bước, có cách làm và điều cần chú ý; Timeline xem ai làm việc gì từ ngày nào tới
  hạn nào; lưu ý Quan trọng của việc phải tích Đã làm mới bấm Xong được; ai xem được sự kiện cũng góp ý ở từng bước được, người điều phối chốt góp ý
  thành lưu ý ở Chờ chốt; bước cuối chọn lưu ý nào mang sang sự kiện sau; ngân sách, khách sau sự kiện, bài đăng). Chiến dịch banner: mỗi
  chiến dịch một tab, chia theo team; sale ghi khách đã được gửi content (kèm ảnh minh chứng) và link bài khách đăng; số khách đã đăng (có link bài)
  trong tháng tính vào KPI tổng hợp theo sale của khách. Phòng họp. Công cụ ngoại vi: link các công cụ công ty dùng.
- Ra mắt sản phẩm (trang riêng, menu Ra mắt sản phẩm): mỗi lần ra mắt có NGÀY RA MẮT D, một hay nhiều sản phẩm, việc theo VAI — Thu mua (đầu
  mối: nộp hồ sơ công bố, bảng thiết kế, bảng thành phần trước D-60) → Kinh doanh (người điều phối: nhận thông tin, đặt hình ảnh, chuyển Quà tặng,
  đặt Sếp chương trình bán hàng, thông báo các phòng, giới thiệu sản phẩm cho sale D-15) → Quà tặng (chốt quà D-45, quà về đủ D-30) / Sếp (xong
  chương trình bán hàng D-45) → Marketing (banner + tư liệu D-30, chiến dịch D-30 tới D-1). Hạn ghi "D-x" = x ngày trước ngày ra mắt; đổi ngày D
  thì mọi hạn dời theo. D-90 và D-75 chỉ là MỐC NHẮC Thu mua chuẩn bị hồ sơ. Trạng thái việc: Xong / Bỏ qua / Trễ hạn / Sắp tới hạn (còn ≤ 3
  ngày) / Đang chờ (việc trước chưa xong — không bị nhắc, việc chặn nó bị báo "đang làm chậm N việc sau") / Chưa làm. CRM nhắc người làm trước
  hạn 3 ngày và đúng ngày hạn; trễ thì mỗi sáng nhắc lại, báo thêm người điều phối và Sếp của lần đó. Việc có hạn đã qua ngay lúc tạo / đổi
  ngày D thì "CRM không nhắc": vẫn là việc trễ — hiện đỏ, vẫn đếm vào Việc cần làm / Việc của tôi / số trên menu như việc trễ khác, chỉ không có
  tin nhắc trễ hằng ngày và bản tin 8h không kể; việc đã trễ từ trước khi đổi ngày D vẫn nhắc trễ. Người phụ trách đã
  khoá tài khoản: CRM nhắc người điều phối giao người khác. Người điều phối = tài khoản vai Kinh doanh nếu không đặt riêng. Vai Sếp / BGĐ chỉ
  người có quyền tạo / sửa đổi được. Xong / bỏ qua / bỏ việc thì người làm việc sau nhận chuông bàn giao; mở lại việc thì họ được báo phải chờ
  lại. Tệp cần nộp còn thiếu: ô đỏ "Còn thiếu" chỉ khi việc cần tệp còn ≤ 3 ngày hoặc đã trễ, còn xa thì "Cần nộp · hạn dd/mm", việc đã bỏ qua
  không đánh dấu (cửa sổ việc và tab Sản phẩm & tệp cùng một cách). Thôi làm một lần ra mắt: người điều phối bấm Dừng (CRM thôi nhắc); xoá
  hẳn (tạo nhầm) chỉ quản trị. Mỗi người chỉ xem lần ra mắt mình tham gia (BGĐ / quản trị / người có quyền tạo xem hết)."""
