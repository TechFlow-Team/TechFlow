# TechFlow — Làm mới giao diện, 16/11/2026

Nhánh `feat/interface-refresh`, phát triển từ `main` tại `0e7eb5e`.

## Đối chiếu tham khảo

Các trang được truy cập ngày 16/11/2026 để tham khảo cách tổ chức nội dung. Không
sao chép source, hình ảnh, logo hoặc thông tin ưu đãi của các cửa hàng này.

| Nguồn | Điểm tham khảo | Quyết định cho TechFlow |
| --- | --- | --- |
| [Apple — Shop Mac](https://www.apple.com/shop/buy-mac) | Tách nhóm sản phẩm và lối vào so sánh; phân cấp tên/giá/hành động rõ ràng | Thẻ sản phẩm có ảnh thoáng, tên, model, giá và hành động theo cùng thứ tự; ảnh giữ tỉ lệ, không cắt thiết bị |
| [Samsung Việt Nam](https://www.samsung.com/vn/) | Phần giới thiệu sản phẩm kết hợp nội dung ngắn và lối khám phá theo nhóm | Hero riêng cho TechFlow, minh họa góc làm việc, một CTA chính, nhóm danh mục bên dưới |
| [GEARVN](https://gearvn.com/) | Tìm kiếm, danh mục và các lối vào hỗ trợ/bảo hành phù hợp cửa hàng thiết bị | Tìm kiếm nổi bật, bộ lọc cố định ở cột riêng trên desktop, liên kết đơn hàng/bảo hành/hỗ trợ trong tài khoản |

Phong cách: nền trung tính, xanh TechFlow cho hành động, xanh lá dịu cho điểm nhấn,
viền nhẹ thay vì nhiều bóng đổ. Hệ thống dùng font có sẵn trên máy và icon lưu
trong dự án; không phụ thuộc CDN/font ngoài.

## Trước và sau

| Khu vực | Trước | Sau |
| --- | --- | --- |
| Header mobile | Các phần tử xuống nhiều hàng, chiếm phần lớn đầu trang | Hai hàng gọn, tìm kiếm đủ rộng, menu hamburger và dropdown có hỗ trợ bàn phím |
| Cửa hàng | Khối panel lớn và bộ lọc ngang dễ chật | Hero riêng, danh mục cuộn trong vùng riêng, sidebar lọc desktop và bộ lọc thu gọn mobile |
| Thẻ sản phẩm | Hình minh họa thô, ảnh có thể cắt, hành động không thống nhất | Macro dùng chung, minh họa SVG theo nhóm thiết bị, ảnh `contain`, giá và trạng thái rõ, nút cùng kích thước |
| Chi tiết | Nhiều khối rời, nút so sánh/yêu thích tách xa phần mua | Gallery và phần mua cân đối; trạng thái kho/bảo hành cạnh giá, thao tác phụ nằm ngay dưới mua, tabs thống nhất |
| Giỏ/checkout | Mã giảm giá demo hiển thị tiền khác với đơn thực | Loại bỏ mã demo khỏi UI; giỏ, bước xác nhận và đơn lưu dùng giá sản phẩm thực |
| Tài khoản | Grid làm trang đơn hàng tràn ngang | Track `minmax(0,1fr)`, phần nội dung co được; bảng có vùng cuộn riêng; trạng thái đơn và timeline dễ đọc |
| So sánh | Thanh nổi đè chip/nút mobile, thiếu trạng thái ngừng bán | Tray riêng hai hàng ở mobile, có khoảng trống cuối trang; sản phẩm ngừng bán không có nút mua bật hoặc link chi tiết lỗi |
| Hỗ trợ | Gửi chat Staff lỗi CSRF; lỗi gửi nhanh không được báo | Token dùng được ở cả workspace; nút có trạng thái chờ; thông báo lỗi cạnh form, giữ nguyên nội dung khi thất bại |
| Blog/đăng ký | Danh sách/form trải dài | Blog dạng thẻ, bài viết có giới hạn bề rộng; đăng ký hai cột có phần giới thiệu, một cột trên mobile |
| Admin/Staff | Kích thước control và khoảng cách khác nhau giữa các module | Lớp giao diện chung chuẩn hóa ô nhập, bảng, nút, viền và màu trạng thái; giữ bố cục nghiệp vụ vốn có |

## Những chi tiết được xử lý

- `interface.css` đặt token chung và sửa padding ô nhập; chỉ các input có icon
  mới chừa khoảng bên trái. Nội dung tiếng Việt sử dụng font hệ thống.
- Kích thước nút/ô nhập, border radius, focus ring, hover, disabled và khoảng cách
  được chuẩn hóa. Có `prefers-reduced-motion` và xử lý mở/đóng menu bằng Escape.
- Heading mobile tránh dòng cuối chỉ còn một từ; giá dùng chữ đậm và tương phản
  tốt hơn, chữ số dạng tabular ở nơi cần so sánh.
- Hình minh họa mới là SVG tự tạo, đánh dấu “Ảnh minh họa”. Ảnh thật đã có vẫn
  dùng pipeline lưu trữ cũ. Không dựng thông số, đánh giá, giảm giá hoặc số bán giả.
- Macro `_product_card.html` dùng cho catalog, yêu thích và sản phẩm liên quan,
  tránh các biến thể thẻ bị lệch về sau.
- Tất cả nút ghi dữ liệu tiếp tục dùng POST/CSRF; server kiểm tra trạng thái
  hàng và chủ sở hữu. Không cần migration.
- Giỏ khóa control trong lúc đang cập nhật để tránh nhiều request ghi session
  cùng lúc; yêu thích chống bấm lặp; lỗi mạng của so sánh không xóa state đang có.
- Polling hỗ trợ không gửi chồng request; submit có trạng thái chờ và lỗi 429/409
  được giải thích ngay trong form. Thông báo dùng `textContent`.
- Hai route thêm so sánh dùng chung kiểm tra danh mục/giới hạn. Bộ lọc khác nhau
  xét cả mô tả, danh mục, trạng thái và điểm đánh giá, thay vì chỉ một vài trường.

## Kiểm chứng

```powershell
docker compose -f docker-compose.db-test.yml run --build --rm tests
```

Suite MySQL riêng: **353 passed**. Gồm ba bài mới cho tổng tiền giỏ/checkout/đơn
đã lưu, token chat của Staff và kiểm tra so sánh nhất quán. Các assertion cũ được
cập nhật đúng phạm vi: bản đánh giá riêng của tác giả so với nội dung công khai;
định dạng VND không có phần thập phân. Fixture danh mục có tên ngẫu nhiên để có
thể chạy lại suite trên database test đã tồn tại.

Kiểm tra trình duyệt có thể lặp lại với fixture riêng:

Kết quả cuối: **141/141 lượt trang đạt**, không có ảnh hỏng, lỗi console hoặc
tràn ngang; **6/6 nhóm tương tác đạt**, gồm đặt hàng thực trong database xem thử,
Staff gửi chat, Client nhận tin qua polling và lỗi gửi nhanh có thông báo.
Menu và bố cục cũng được kiểm tra thêm tại 320/360px. Suite local không có
MySQL: **75 passed, 278 skipped**.

Ảnh bằng chứng: [desktop](screenshots/interface-refresh-desktop.png),
[mobile](screenshots/interface-refresh-mobile.png),
[catalog](screenshots/interface-refresh-catalog.png).

```powershell
python scripts/verify_interface_ui.py --credentials <private-test-fixtures.json> --base-url http://127.0.0.1:8012 --output .git/interface-verification
```

File fixture giữ cục bộ, không commit, theo schema mô tả trong script. Không dùng
tài khoản/database production. Script kiểm tra 141 lượt trang trên ba viewport
và bốn nhóm người dùng, sau đó thử tương tác thực: tabs, yêu thích, so sánh,
giỏ/checkout, chat/polling, phản hồi lỗi và menu mobile. Có kiểm tra thêm độ rộng
320/360px, ảnh hỏng, lỗi console và tràn ngang. Kết quả JSON và ảnh lưu vào output.

Môi trường xem thử có database riêng `techflow_ui_refresh`; tồn kho demo được
tạo bằng phiếu nhập đã hoàn tất, không sửa số tồn trên database đang sử dụng.
Các ảnh bằng chứng là dữ liệu demo, không phải sản phẩm/giá thị trường đã xác minh.

## Áp dụng

Không có dependency hoặc migration mới. Build lại service web, rồi reload Nginx
theo quy trình local đang dùng. Thay đổi chưa được triển khai lên AWS/production.
Các chức năng gallery nhiều ảnh, thanh toán trực tuyến và mã giảm giá thật vẫn
cần nghiệp vụ/schema riêng; UI không quảng bá các khả năng chưa có đó.
