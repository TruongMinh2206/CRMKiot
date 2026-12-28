"""Tên ngắn của bước, viết theo việc phải làm, hiện ở đầu cột bảng phiếu và trong ô sơ đồ của tab Hướng dẫn.

Người thiết kế đặt tên ngắn riêng thì lưu ở trường `short` của bước. Chưa đặt thì tra bảng dưới theo tên đầy đủ, nên bước đang
chạy trên bản thật cũng có tên ngắn mà không phải sửa dữ liệu; tên đầy đủ đã đổi thì dùng chính tên đó."""

SHORT = {
    # Xử lý đơn hàng
    "Sale nhập thông tin và xuất hoá đơn": "Lên đơn, xuất hoá đơn",
    "Quản lý kho tiếp nhận, in đơn, phân công đóng gói": "Phân công đóng gói",
    "Nhân viên kho đóng hàng, up ảnh đóng hàng": "Đóng hàng, chụp ảnh",
    "Quản lý kho tiếp nhận và điều phối đơn hàng": "Chọn người giao hàng",
    "Ship up ảnh thùng hàng, đẩy qua Sale": "Gửi hàng, chụp ảnh",
    "Sale xác nhận khách đã nhận hàng": "Hỏi khách nhận hàng chưa",
    "Kế toán kiểm tra hoá đơn": "Kiểm tra hoá đơn",
    # Huỷ đơn
    "Sale nhập thông tin đơn huỷ": "Ghi đơn cần huỷ",
    "BGĐ xét duyệt và xử lý huỷ đơn": "Duyệt, huỷ đơn",
    "Sale xác nhận và làm lại đơn": "Làm lại đơn",
    "Kế toán kiểm tra": "Kiểm tra lại",
    "BGĐ xét duyệt": "Duyệt",
    # Hoàn hàng
    "Người đề xuất nhập thông tin hàng hoàn": "Ghi hàng cần hoàn",
    "BGĐ xét duyệt hàng hoàn": "Duyệt hoàn hàng",
    "Quản lý kho tiếp nhận hàng hoàn": "Nhận hàng, kiểm số lượng",
    "Quản lý kho tiếp nhận vật phẩm hoàn": "Kho nhận vật phẩm",
    "Người đề xuất xác nhận và kiểm tra lại trên KiotViet": "Kiểm tra trên KiotViet",
    "BGĐ xác nhận kiểm tra thông tin": "Kiểm tra, hoàn thành",
    "Sale nhập thông tin hàng hoàn": "Ghi hàng cần hoàn",
    "Phòng thu mua tiếp nhận": "Nhận hàng, gửi trả NCC",
    "NCC xác nhận đã nhận hàng, trừ khớp công nợ": "Chốt NCC nhận, trừ nợ",
    "Thu mua nhập phiếu trả hàng NCC": "Nhập phiếu trả hàng",
    "BGĐ kiểm tra, xác nhận thông tin": "Kiểm tra, hoàn thành",
    # Chiến dịch, quà tặng, minigame
    "Thu mua nhập thông tin chương trình khuyến mãi": "Nhập chương trình",
    "HCNS ra văn bản thông báo nội bộ": "Ra thông báo nội bộ",
    "Media tiếp nhận thông báo, làm banner chương trình": "Làm banner",
    "Kế toán bán hàng lập link theo dõi": "Lập link theo dõi",
    "Trợ lý BGĐ lập link theo dõi, chuyển về người tạo": "Lập link, gửi người tạo",
    "BGĐ phê duyệt": "Duyệt",
    "Sale nhập thông tin khách (tên phiếu: GỬI TẶNG + tên khách)": "Ghi thông tin khách",
    "BGĐ duyệt": "Duyệt",
    "BGĐ duyệt hoàn thành": "Duyệt hoàn thành",
    "Kế toán lên ý tưởng minigame": "Lên ý tưởng",
    "BGĐ duyệt minigame": "Duyệt minigame",
    "Kế toán tiếp nhận, gửi HCNS": "Gửi HCNS",
    "HCNS ra văn bản thông báo": "Ra thông báo",
    "Trưởng nhóm Sale phổ biến cho Sale": "Phổ biến cho Sale",
    "Kế toán theo dõi, thống kê kết quả": "Thống kê kết quả",
    "HCNS thông báo và trao thưởng": "Báo kết quả, trao thưởng",
    # Trả thưởng
    "BGĐ nhận thông tin và duyệt": "Nhận thông tin, duyệt",
    "Kế toán quỹ kiểm tra và đối trừ công nợ": "Kiểm tra, trừ công nợ",
    "Kế toán bán hàng kiểm tra lại thông tin": "Kiểm tra lại",
    "Sale nhập thông tin khách trả thưởng": "Nhập khách trả thưởng",
    "Kế toán bán hàng kiểm tra": "Kế toán kiểm tra",
    "Kế toán quỹ chi trả": "Chi tiền cho khách",
    "Kế toán bán hàng đối soát": "Đối soát",
    "Sale đẩy thông tin": "Nhập thông tin",
    "Kế toán chi duyệt": "Kế toán duyệt",
    "Trợ lý BGĐ chi tiền (chụp ảnh bill)": "Chi tiền, chụp bill",
    "Kế toán quỹ vào sổ quỹ": "Ghi sổ quỹ",
    "Nghiệm thu trả thưởng bằng quà tặng": "Nghiệm thu",
    "Nghiệm thu trả thưởng": "Nghiệm thu",
    "Kế toán chi kiểm tra lần 2": "Kiểm tra lần 2",
    "BGĐ chốt kiểm tra quy trình": "Chốt kiểm tra",
    "Trợ lý BGĐ chuyển khoản / trao tiền mặt": "Chuyển tiền",
    "Kế toán quỹ vào tiền": "Vào sổ quỹ",
    "Kế toán quỹ thực hiện đối trừ (gửi kèm ảnh)": "Đối trừ công nợ",
    # Kho, thu mua, đối trừ công nợ
    "Quản lý kho xuất file, phân chia người kiểm kho": "Chia người kiểm kho",
    "Người phụ trách kiểm kho": "Kiểm kho",
    "Quản lý kho kiểm tra lại, tìm hàng mất, báo số liệu cho kế toán": "Kiểm lại, báo số liệu",
    "BGĐ duyệt phương án xử lý của kế toán": "Duyệt cách xử lý",
    "Kế toán xuất huỷ, HCNS trừ lương": "Xuất huỷ, trừ lương",
    "Yêu cầu đặt hàng": "Ghi hàng cần đặt",
    "Kế toán / thu mua đặt hàng": "Đặt hàng với NCC",
    "Kế toán nhập hàng vào kho công ty": "Nhập hàng vào kho",
    "Sale kiểm khớp với khách và lên đơn": "Khớp khách, lên đơn",
    "Thu mua tạo yêu cầu điều chỉnh": "Ghi giá vốn cần sửa",
    "Kế toán công nợ NCC kiểm tra, sửa trên KiotViet": "Sửa giá trên KiotViet",
    "Kế toán quỹ kiểm tra lại": "Đối chiếu giá đã sửa",
    "Thu mua nhập thông tin cần sửa": "Ghi giá nhập cần sửa",
    "BGĐ sửa phiếu / duyệt phiếu": "Sửa, duyệt phiếu",
    "Thu mua xác nhận lại": "Kiểm tra giá, hoàn thành",
    "Kho tạo phiếu chuyển kho": "Tạo phiếu chuyển kho",
    "Thu mua kiểm tra lần 1": "Kiểm tra mã, số lượng",
    "Thu mua kiểm tra lần 2": "Kiểm tra lại tồn kho",
    "Trưởng kho nhận phiếu và xác nhận": "Giao nhận hàng, xác nhận",
    # Kế toán, hành chính
    "Kế toán nhập thông tin cần sửa": "Ghi phiếu cần sửa",
    "BGĐ duyệt sửa / xoá phiếu": "Duyệt sửa, xoá",
    "Nhân sự mượn đồ": "Đăng ký mượn đồ",
    "Sếp duyệt": "Duyệt",
    "Bộ phận Hành chính nhân sự bàn giao đồ mượn": "Bàn giao đồ",
    "Nhân viên Hành chính nhân sự nhận lại đồ trả": "Nhận lại đồ",
    "Nhân sự trả lại đồ mượn": "Xác nhận đã trả đồ",
    "Nhập thông tin nhà cung cấp cần đối trừ": "Nhập NCC cần đối trừ",
    "Kế toán đối trừ công nợ": "Đối trừ công nợ",
    "Thu mua kiểm tra lại": "Kiểm tra sau đối trừ",
    "Sale nhập thông tin đối trừ": "Nhập khách cần đối trừ",
    "Sale kiểm tra lại": "Kiểm tra sau đối trừ",
    "Nhập thông tin nộp / rút tiền": "Ghi khoản nộp, rút",
    "BGĐ duyệt lần 1": "Duyệt lần 1",
    "BGĐ duyệt lần 2": "Duyệt lần 2",
    "Người tạo nộp / rút tiền, gửi biên lai": "Nộp rút tiền, gửi biên lai",
    "BGĐ xác nhận hoàn thành": "Kiểm tra, hoàn thành",
    "Người đề xuất nhập thông tin": "Nhập thông tin",
}

# Người làm do bước trước chọn: gọi theo việc cho dễ hiểu
ROLE = {
    "Nhân viên kho đóng hàng, up ảnh đóng hàng": "Người đóng gói",
    "Ship up ảnh thùng hàng, đẩy qua Sale": "Người giao",
    "Người phụ trách kiểm kho": "Người kiểm kho",
}
# Hai nhãn ở chỗ rẽ nhánh của sơ đồ: [quay lại, đi tiếp], tra theo nút kết quả khác của bước
TURN = {"Giao chưa thành công": ["Chưa nhận", "Đã nhận"]}


def short(step):
    return step.get("short") or SHORT.get(step["name"]) or step["name"]