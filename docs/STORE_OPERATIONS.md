# Mở rộng vận hành cửa hàng TechFlow

| Chức năng | Cách sử dụng |
| --- | --- |
| Tồn khả dụng | Khi xác nhận đơn, TechFlow giữ số lượng trong cùng transaction. Từ chối hoặc hủy giải phóng số lượng đang giữ. Hoàn tất chuyển phần giữ thành xuất kho đúng một lần. |
| Vận đơn | Nhân viên có quyền Đơn hàng vào chi tiết đơn đã xác nhận hoặc đang giao để nhập đơn vị vận chuyển, mã vận đơn và ngày dự kiến. Khách xem thông tin trong đơn của mình. |
| Trả hàng | Khách gửi yêu cầu trả toàn bộ đơn đã hoàn tất. Nhân viên xử lý tại Đơn hàng → Trả hàng. Sau khi nhận đủ hàng, chọn nhập lại kho nếu hàng đủ điều kiện bán. Ghi nhận trả hàng tách riêng khỏi hủy đơn và hoàn tiền. |
| Kiểm kê | Nhân viên kho nhập SKU, số thực đếm và lý do. Admin duyệt hoặc từ chối. Phiếu duyệt bị chặn nếu tồn đã thay đổi hoặc kết quả đếm thấp hơn lượng đang giữ. |
| Catalog | Thiết lập mã và nhãn thông số từ trang danh mục. Điền giá trị và tải tối đa 5 ảnh bổ sung từ chi tiết sản phẩm. Chọn danh mục trên cửa hàng để thấy bộ lọc thông số. |
| Báo cáo | Báo cáo tồn có lọc tên/SKU, trạng thái và CSV riêng. Báo cáo doanh thu hiển thị đơn online chờ trên 24 giờ, hàng khả dụng dưới ngưỡng và lãi gộp của các dòng có giá vốn. |
| Tài khoản và hỗ trợ | Khôi phục bằng liên kết email dùng một lần trong 30 phút. Đổi hoặc đặt lại mật khẩu thu hồi phiên cũ. Mốc đã đọc của hộp thư dùng chung giữa các thiết bị. |

Giá vốn của dòng bán được chụp từ giá nhập trên catalog khi hoàn tất. Lãi gộp
bỏ qua đơn đã nhận trả và hiển thị mức bao phủ giá vốn để nhận biết dữ liệu
lịch sử thiếu giá nhập. Doanh thu hiện tại tiếp tục biểu thị giá trị đơn đã
hoàn tất. Đây là chỉ số vận hành, chưa phản ánh số tiền đã thu hoặc đã hoàn.

## Nâng cấp

Tạo bản sao lưu, xác nhận có thể khôi phục sang MySQL riêng rồi chạy
`flask --app wsgi db upgrade` đến revision `f006_store_operations`. Migration
bổ sung dữ liệu mới với mặc định tương thích. Đơn đã xác nhận trước migration
được giữ hàng khi chuyển sang đang giao. Rà soát các đơn đã ở trạng thái đang
giao trước migration vì lượng tồn của chúng chưa được giữ. Đơn cũ không được
backfill giá vốn từ giá hiện tại.

Kiểm chứng trên staging theo thứ tự: `/health`, `/ready`, đăng nhập bằng tài
khoản thử, catalog, xác nhận đơn, vận đơn, kiểm kê và báo cáo. Workflow phát
hành yêu cầu Flask và MySQL đạt trước khi lên EC2, sau đó kiểm tra `/ready`
và catalog qua Nginx. Kiểm tra HTTPS từ địa chỉ công khai trước khi mở truy cập.

Để diễn tập phục hồi, xuất một bản dump chỉ từ database thử nghiệm hoặc
snapshot được duyệt. Khôi phục sang database mới và đối chiếu revision Alembic,
đơn, dòng bán, tồn thực, tồn đang giữ và các mốc lịch sử. Sau khi đã dùng các
chức năng mới, ưu tiên rollback image với schema tương thích hoặc phục hồi
snapshot theo runbook. Downgrade sẽ bỏ các cột và bảng mới.

## Gửi email

Đặt `PUBLIC_BASE_URL` thành địa chỉ HTTPS gốc của TechFlow. Cấu hình
`SMTP_HOST`, `SMTP_PORT` (mặc định 587 với STARTTLS), `SMTP_FROM` và thông tin
đăng nhập SMTP nếu nhà cung cấp yêu cầu. Đặt `COMPOSE_PROFILES=notifications`
trong tệp môi trường production để chạy worker nhận thông báo theo lô. Có
thể chạy thủ công `flask --app wsgi send-notifications --limit 30`.

Email cập nhật đơn và hỗ trợ chỉ dẫn khách đăng nhập để xem chi tiết.
Worker thử lại khi gửi lỗi, tối đa 8 lần. Kiểm tra địa chỉ gửi trên staging
trước khi bật dịch vụ email thật.
