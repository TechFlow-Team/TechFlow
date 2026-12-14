# Hướng dẫn kiến trúc TechFlow cho thành viên dự án

TechFlow là ứng dụng web quản lý kinh doanh thiết bị công nghệ. Khách hàng xem sản phẩm, đặt hàng và theo dõi đơn. Nhân viên xử lý đơn, kho, bảo hành và hỗ trợ theo nhóm quyền. Quản trị viên quản lý tài khoản và có quyền vào workspace nghiệp vụ.

**Website demo** [techflowvku.click](https://techflowvku.click/) · **AWS Region của ứng dụng** `ap-southeast-2` (Sydney).

![Sơ đồ AWS TechFlow gồm luồng truy cập, ứng dụng và dữ liệu, cùng quy trình CI/CD](screenshots/techflow-aws-architecture.png)

## 1. Đọc cấu trúc dự án

TechFlow là một ứng dụng Flask tổ chức thành các Blueprint. Gunicorn chạy Flask, Jinja dựng HTML và Bootstrap cùng CSS/JS phục vụ giao diện. SQLAlchemy làm việc với MySQL và Flask-Migrate/Alembic quản lý thay đổi schema.

| Thành phần | Tìm ở đâu | Trách nhiệm |
| --- | --- | --- |
| Khởi tạo ứng dụng | [`wsgi.py`](../wsgi.py), [`app/__init__.py`](../app/__init__.py), [`app/config.py`](../app/config.py) | Tạo ứng dụng, đọc cấu hình môi trường, gắn extension, đăng ký Blueprint và thiết lập header phản hồi. |
| Tài khoản và quyền | [`app/auth/`](../app/auth/), [`app/users/`](../app/users/), [`app/dashboard/`](../app/dashboard/) | Đăng nhập, session, CSRF, workspace Admin/Staff và quyền theo nhóm công việc. |
| Cửa hàng | [`app/shop/`](../app/shop/), [`app/engagement.py`](../app/engagement.py), [`app/support.py`](../app/support.py) | Duyệt hàng, giỏ hàng, đặt đơn, tài khoản Client, tương tác và hỗ trợ. |
| Nghiệp vụ nội bộ | [`app/catalog/`](../app/catalog/), [`app/purchases/`](../app/purchases/), [`app/sales/`](../app/sales/), [`app/inventory/`](../app/inventory/), [`app/customers/`](../app/customers/), [`app/warranties/`](../app/warranties/) | Danh mục, nhập/bán, tồn kho, hồ sơ khách hàng và bảo hành. Ba Blueprint danh mục, nhà cung cấp và sản phẩm dùng logic route chung của catalog. |
| Logic nghiệp vụ và dữ liệu | [`app/services/`](../app/services/), [`app/models/`](../app/models/), [`migrations/versions/`](../migrations/versions/) | Quy tắc nghiệp vụ, truy vấn, transaction, ánh xạ bảng và lịch sử thay đổi schema. |
| Giao diện và kiểm thử | [`app/templates/`](../app/templates/), [`app/static/`](../app/static/), [`tests/`](../tests/) | Template Jinja, layout và assets, cùng kiểm thử auth, quyền, nghiệp vụ và giao diện. |
| Đóng gói và vận hành | [`Dockerfile`](../Dockerfile), [`docker-compose.yml`](../docker-compose.yml), [`docker-compose.prod.yml`](../docker-compose.prod.yml), [`nginx/prod.conf`](../nginx/prod.conf), [`deploy.yml`](../.github/workflows/deploy.yml) | Build image, chạy local và production, cấu hình reverse proxy và triển khai tự động. |

Để lần theo một thao tác, bắt đầu ở `routes.py` của Blueprint. Route nhận yêu cầu, kiểm tra quyền và dữ liệu biểu mẫu, gọi service rồi trả HTML, JSON hoặc redirect. Khi thao tác ghi dữ liệu có nhiều bước, đọc service để tìm ranh giới transaction. Ví dụ, luồng bán đi qua `app/sales/routes.py`, `sales_service.py` và `transaction_service.py`, còn `inventory_service.py` xử lý thay đổi và lịch sử tồn kho. Tài khoản Staff có thể bị giới hạn theo nhóm tác vụ ngay cả khi vào được workspace nghiệp vụ.

## 2. Luồng truy cập và dữ liệu trên AWS

1. **DNS và HTTPS công khai.** Bản ghi Alias trong Route 53 trỏ `techflowvku.click` tới CloudFront. Trình duyệt kết nối trực tiếp với CloudFront sau bước phân giải DNS. Chứng chỉ ACM dùng cho tên miền công khai nằm ở `us-east-1`. CloudFront chuyển yêu cầu HTTP của người dùng lên HTTPS.
2. **CloudFront đến EC2.** Behavior `Default (*)` chuyển request ứng dụng tới custom origin EC2 dùng DNS công khai, qua `HTTPS only` trên cổng `443`, với TLS tối thiểu 1.2. `CachingDisabled` tắt cache cho behavior này. `AllViewer` giữ `Host`, cookie và query string. Nhóm HTTP methods có `POST` để đăng nhập và gửi biểu mẫu. Chứng chỉ Nginx trên EC2 là điểm kết thúc TLS của chặng CloudFront đến origin.
3. **EC2 đến Flask và MySQL.** Trên EC2, Docker Compose chạy Nginx và container `web`. Nginx chuyển request tới Gunicorn/Flask qua `web:8000` trong mạng Docker. Flask gọi RDS MySQL qua TCP `3306`. RDS ở subnet riêng và cấu hình triển khai cấp quyền kết nối MySQL từ security group của EC2.
4. **Ảnh sản phẩm.** Khi `UPLOAD_STORAGE=s3`, Flask xử lý ảnh tải lên thành WebP và ghi vào prefix `products/` trên S3. Khi render ảnh đã lưu theo cấu hình này, Flask tạo presigned URL có thời hạn một giờ và trình duyệt tải ảnh trực tiếp từ S3. Sơ đồ dùng S3 dưới hai vai trò là lưu ảnh sản phẩm và lưu cấu hình triển khai.

**Mốc đối chiếu 13/12/2026.** Cấu hình CloudFront ở trên đã được lưu và kiểm tra qua AWS Console. `/`, `/health` và `/login` đều trả `200` qua CloudFront. Vị trí subnet, quy tắc RDS và luồng CI/CD được mô tả theo repo và tài liệu triển khai. Trạng thái từng lần phát hành xem trong GitHub Actions.

## 3. Luồng triển khai từ GitHub Actions

1. Push vào `main` hoặc chạy workflow thủ công. Job `tests` kiểm tra cấu hình Compose production và chạy bộ kiểm thử Flask trong Docker. Job `deploy` phụ thuộc job kiểm thử và được bật bằng biến repository `AWS_DEPLOY_ENABLED=true`.
2. GitHub Actions build Docker image, gắn tag theo commit SHA rồi push lên **Amazon ECR**. Workflow tải `docker-compose.prod.yml` và `nginx/prod.conf` lên **Amazon S3** dưới `releases/<commit-sha>/`.
3. Workflow gọi **AWS Systems Manager Run Command** để chạy deploy trên EC2. EC2 tải bundle về `/opt/techflow`, pull image từ ECR, chạy `flask --app wsgi db upgrade`, rồi chạy `docker compose up -d --remove-orphans`.
4. Script gọi `https://localhost/health` trên EC2 và workflow đợi trạng thái lệnh SSM. Endpoint này kiểm tra Flask đang phản hồi. Để kiểm tra MySQL, chạy `flask --app wsgi check-db` trong container `web`. Để kiểm tra toàn bộ luồng công khai, gọi `/health` trên domain.

Cấu hình và secrets của ứng dụng production nằm tại `/etc/techflow/app.env` trên EC2. Quyền triển khai của GitHub Actions dùng secrets từ GitHub Environment `production`. EC2 có instance role cho các tác vụ AWS của máy chủ, gồm SSM, đọc bundle S3 và pull image ECR.

## 4. Chạy và kiểm tra

Từ thư mục gốc repo, chuẩn bị `.env` theo [README](../README.md#chạy-local-bằng-docker-powershell) rồi chạy các lệnh sau. Local dùng container MySQL trong Compose và phục vụ qua `http://localhost:8000` theo cấu hình mặc định.

```powershell
docker compose up --build -d
docker compose exec web flask --app wsgi check-db
docker compose exec web flask --app wsgi db upgrade
Invoke-RestMethod http://localhost:8000/health
docker compose -f docker-compose.test.yml run --build --rm tests
```

| Hiện tượng | Kiểm tra trước |
| --- | --- |
| Web công khai có hoạt động? | Mở [trang chủ](https://techflowvku.click/), [`/health`](https://techflowvku.click/health) và [`/login`](https://techflowvku.click/login). Dùng `curl.exe -sS -D - -o NUL https://techflowvku.click/` để xem status và `Location` nếu có redirect. |
| CloudFront báo `502` | Kiểm tra origin `HTTPS only :443`, tên miền trong chứng chỉ EC2, khả năng CloudFront kết nối cổng 443 và trạng thái Nginx. |
| Chỉ một trình duyệt chuyển sang EC2 | Thử cửa sổ riêng tư. Nếu phiên riêng tư giữ đúng domain, kiểm tra redirect `301` còn lưu ở trình duyệt. CloudFront invalidation chỉ làm mới cache tại CloudFront. |
| `/health` xanh nhưng màn hình nghiệp vụ lỗi | Chạy `check-db` trong `web`, kiểm tra kết nối RDS và trạng thái migration. Nếu chỉ ảnh lỗi, kiểm tra URL ký, object và quyền S3. |
| Bản phát hành lỗi | Mở log GitHub Actions rồi xem trạng thái và output của SSM Run Command để biết bước nào dừng. |

Đọc thêm [kiến trúc ứng dụng](ARCHITECTURE.md), [xác thực và phân quyền](AUTHENTICATION.md), [cơ sở dữ liệu](DATABASE.md) và [runbook triển khai AWS](AWS_DEPLOYMENT.md). Runbook AWS ghi lại giai đoạn domain demo còn trỏ trực tiếp tới EC2. Dùng phần CloudFront trong tài liệu này để đối chiếu luồng truy cập hiện tại.
