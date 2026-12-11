# Sửa ba lỗi từ đợt kiểm tra ngày 11/12/2026

## Đặt hàng không tạo đơn trùng khi gửi lại

Trang xác nhận cấp một `ticket` có chữ ký, chứa tài khoản, giỏ hàng và mã đơn.
Ticket có hiệu lực một giờ; tải lại trang với cùng giỏ hàng dùng lại ticket.
POST phải gửi cả ticket và CSRF. Ticket sai chữ ký, hết hạn, khác tài khoản hoặc
khác giỏ hàng trả 422, yêu cầu tải lại trang xác nhận.

Service khóa dòng người dùng trước khi tìm đơn theo mã, trong cùng transaction.
Hai worker nhận cùng yêu cầu trả về cùng đơn. Unique constraint `order_code` đã
có trong database là lớp bảo vệ cuối cùng. Lần gửi lại không tạo thêm dòng sản
phẩm, bản ghi bảo hành, lịch sử hoặc audit. Nếu mã đã gắn với người dùng/giỏ khác,
service báo xung đột. Không cần migration.

Kiểm tra tồn kho/giá vẫn thực hiện trên dữ liệu đã khóa khi tạo đơn mới. Lần gửi
lại một đơn đã lưu không phụ thuộc vào việc sản phẩm còn bán hoặc còn hàng.
Đặt hàng thành công xóa giỏ và ticket trong session; một lần mua mới nhận mã mới.
Thử lại sau lỗi tồn kho vẫn dùng được ticket cũ, không đánh dấu yêu cầu đã hoàn tất.

## Upload ảnh qua Nginx

`nginx/default.conf` và `nginx/prod.conf` dùng `client_max_body_size 8m`, khớp
`MAX_CONTENT_LENGTH` của Flask. Pipeline ảnh tiếp tục giới hạn từng tệp ở 6 MiB,
kiểm tra ảnh thực và chuyển thành WebP. Ứng dụng đăng ký MIME `image/webp` để ảnh
chuyển đổi được trả đúng loại trên Python 3.12 slim, kể cả khi thiếu MIME hệ thống.

Script kiểm chứng gửi multipart qua Nginx ở localhost và tạo một bài nháp thử:

```powershell
python scripts/verify_upload_proxy.py --credentials <private-test-fixtures.json> --base-url http://127.0.0.1:8001
```

Chỉ dùng database và tài khoản thử riêng; cần volume uploads có quyền ghi.
Script từ chối hostname ngoài localhost, không in mật khẩu. Fixture có đối tượng
`admin` với `username` và `password`, cùng định dạng script kiểm tra giao diện.

## Nội dung hỗ trợ không bị cắt ngầm

Nhãn `Danh mục: ...` và nội dung được kiểm tra tổng độ dài trước khi ghi database.
Nếu tổng vượt 2.000 ký tự, server trả 422 với giới hạn nội dung cụ thể theo danh
mục, giữ nguyên chủ đề, danh mục, đơn hàng đã chọn và toàn bộ nội dung trong form.
Không tạo hội thoại hoặc tin nhắn khi kiểm tra thất bại. Nội dung hợp lệ được lưu
nguyên vẹn, kể cả ký tự tiếng Việt và phần cuối tin nhắn. Form nêu rõ giới hạn
bao gồm nhãn danh mục; dữ liệu hiển thị lại vẫn được escape bởi Jinja.

## Chạy lại kiểm thử

```powershell
docker compose -f docker-compose.db-test.yml run --build --rm tests
python -m pytest -q
python scripts/verify_interface_ui.py --credentials <private-test-fixtures.json> --base-url http://127.0.0.1:8012 --output .git/interface-verification
docker compose --env-file .env.production.example -f docker-compose.prod.yml config --quiet
docker compose --env-file .env.production.example -f docker-compose.prod.yml -f docker-compose.bootstrap.yml config --quiet
git diff --check
```

19 kiểm thử hồi quy mới bao gồm gửi lại cookie đã ký, hai request đồng thời,
ticket thiếu/sai/hết hạn, đổi giỏ/tài khoản, thử lại sau lỗi tồn kho, mua lần mới,
hai khách hàng đặt đồng thời không bị gap-lock deadlock, giới hạn hỗ trợ của cả
năm danh mục và upload ảnh lớn. Kiểm tra trình duyệt bổ
sung gửi lại POST checkout và sửa/gửi lại tin nhắn dài sau phản hồi 422.

Kết quả chạy thực tế trên bản sửa cuối ngày 11/12/2026:

| Kiểm tra | Kết quả |
| --- | --- |
| Toàn bộ suite trên MySQL 8.0.44 riêng | 372 passed, 182,39 giây |
| Suite local không bật MySQL | 77 passed, 295 skipped |
| Giao diện bốn vai trò, độ rộng 1440/768/390px | 141/141 lượt trang đạt |
| Tương tác thực, có checkout replay và hỗ trợ dài | 7/7 nhóm đạt |
| Menu và bố cục hẹp | Đạt thêm tại 320/360px |
| PNG 1.923.541 byte qua Nginx | 303; lưu và đọc lại WebP thành công |
| PNG 6.317.941 byte qua Nginx | 422 từ ứng dụng, không tạo bài viết |
| PNG 8.683.771 byte qua Nginx | 413 |
| `nginx -t`, cấu hình mặc định và production với chứng chỉ thử | Đạt |
| Compose production, có và không có bootstrap override | Đạt |
| `git diff --check` | Đạt |

Không có ảnh hỏng, lỗi JavaScript/console hoặc tràn ngang trong ma trận trang.
Mọi thử nghiệm ghi dữ liệu đều dùng database cô lập; không chạy migration hay
triển khai lên máy chủ production trong đợt sửa này.
