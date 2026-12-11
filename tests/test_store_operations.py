import io
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.models import EmailNotice, Product, ReturnRequest, SalesOrder, StockCount, SupportRead, User
from app.services.inventory_service import InventoryError
from app.services.transaction_service import transition
from test_auth import auth_client, login
from test_backlog import as_user, order_for, people, post


def test_confirmations_share_real_stock(people, mysql_app):
    ids = [order_for(people), order_for(people)]
    pid = people['catalog']['product_id']
    db.session.get(Product, pid).stock_quantity = 2
    db.session.commit()
    actor_id = people['staff']['id']
    barrier = Barrier(2)

    def confirm(identifier):
        with mysql_app.app_context():
            barrier.wait(timeout=10)
            try:
                transition('sales', actor_id, identifier, 'confirm')
            except InventoryError as error:
                assert error.status == 409
                return None
            return identifier

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(confirm, ids))
    assert outcomes.count(None) == 1
    confirmed = next(value for value in outcomes if value is not None)
    waiting = next(value for value in ids if value != confirmed)
    product = db.session.get(Product, pid)
    assert (product.stock_quantity, product.reserved_quantity, product.available_quantity) == (2, 2, 0)
    db.session.rollback()
    transition('sales', actor_id, confirmed, 'reject')
    transition('sales', actor_id, waiting, 'confirm')
    transition('sales', actor_id, waiting, 'ship')
    transition('sales', actor_id, waiting, 'complete')
    db.session.rollback()
    product = db.session.get(Product, pid)
    assert (product.stock_quantity, product.reserved_quantity) == (0, 0)
    assert db.session.get(SalesOrder, waiting).items[0].unit_cost_snapshot == product.purchase_price


def test_shipment_returns_and_stock_count(auth_client, people):
    order_id = order_for(people)
    admin = people['admin']['id']
    transition('sales', admin, order_id, 'confirm')
    as_user(auth_client, people['staff'])
    delivery = f'/business/sales/{order_id}/delivery'
    assert post(auth_client, delivery, carrier='Đơn vị thử', tracking_number='TEST-123',
                estimated_delivery='2027-02-03').status_code == 303
    assert auth_client.get(f'/business/sales/{order_id}').status_code == 200
    transition('sales', admin, order_id, 'ship')
    transition('sales', admin, order_id, 'complete')
    db.session.rollback()
    as_user(auth_client, people['other'])
    assert post(auth_client, f'/account/orders/{order_id}/return', reason='Thử').status_code == 404
    as_user(auth_client, people['client'])
    assert 'TEST-123' in auth_client.get(f'/account/orders/{order_id}').text
    path = f'/account/orders/{order_id}/return'
    assert post(auth_client, path, reason='Đã chuẩn bị đủ hàng trả').status_code == 303
    assert post(auth_client, path, reason='Gửi lại').status_code == 409
    db.session.rollback()
    row = db.session.scalar(select(ReturnRequest).where(ReturnRequest.order_id == order_id))
    assert row.status == 'pending'
    entry_id = row.id
    as_user(auth_client, people['staff'])
    assert 'Đã chuẩn bị đủ hàng trả' in auth_client.get('/business/returns').text
    path = f'/business/returns/{entry_id}'
    assert post(auth_client, path, action='received', restock='1', resolution='Hàng đạt yêu cầu').status_code == 303
    assert post(auth_client, path, action='received', restock='1', resolution='Lặp').status_code == 409
    pid = people['catalog']['product_id']
    db.session.rollback()
    assert db.session.get(Product, pid).stock_quantity == 100
    sku = people['catalog']['sku']
    assert post(auth_client, '/business/stock-counts', sku=sku, counted='95', reason='Đếm thực tế').status_code == 303
    db.session.rollback()
    row = db.session.scalar(select(StockCount).where(StockCount.product_id == pid))
    path = f'/business/stock-counts/{row.id}'
    assert post(auth_client, path, action='approved').status_code == 403
    as_user(auth_client, people['admin'])
    assert post(auth_client, path, action='approved').status_code == 303
    assert post(auth_client, path, action='approved').status_code == 409
    db.session.rollback()
    assert db.session.get(Product, pid).stock_quantity == 95
    assert sku in auth_client.get(f'/business/reports/stock?format=csv&q={sku}').text


def test_password_reset_is_single_use_and_revokes_existing_sessions(auth_client, people, mysql_app, monkeypatch):
    account = people['client']
    user = db.session.get(User, account['id'])
    email = f'{account["username"]}@example.invalid'
    user.email = email
    db.session.commit()
    as_user(auth_client, account)
    assert auth_client.get('/account/profile').status_code == 200
    mail = []
    mysql_app.config.update(SMTP_HOST='testing.invalid', SMTP_FROM='test@example.invalid',
                            PUBLIC_BASE_URL='https://shop.example.invalid')
    monkeypatch.setattr('app.auth.routes.send_mail', lambda recipient, subject, body: mail.append((recipient, body)))
    guest = mysql_app.test_client()
    assert post(guest, '/forgot-password', source='/forgot-password', email=email).status_code == 200
    assert len(mail) == 1 and mail[0][0] == email
    token = re.search(r'token=([A-Za-z0-9_-]+)', mail[0][1]).group(1)
    reset = '/reset-password'
    new_password = 'Replacement-password-48'
    response = post(guest, reset, source=f'{reset}?token={token}', token=token, password=new_password,
                    confirm_password=new_password)
    assert response.status_code == 303
    assert guest.get(f'{reset}?token={token}').status_code == 422
    assert auth_client.get('/account/profile').status_code == 302
    assert login(guest, account).status_code == 401
    assert login(guest, account, password=new_password).status_code == 302
    assert guest.get('/account/profile').status_code == 200


def test_support_read_is_shared_and_email_delivery_is_queued(auth_client, people, mysql_app, monkeypatch):
    user = db.session.get(User, people['client']['id'])
    user.email = f'{user.username}@example.invalid'
    db.session.commit()
    mysql_app.config.update(SMTP_HOST='testing.invalid', SMTP_FROM='test@example.invalid',
                            PUBLIC_BASE_URL='https://shop.example.invalid')
    as_user(auth_client, people['client'])
    created = post(auth_client, '/support/new', subject='Hỏi về sản phẩm', body='Kiểm tra mốc đọc')
    path = created.location
    identifier = int(path.rsplit('/', 1)[1])
    assert auth_client.get(path).status_code == 200
    assert db.session.get(SupportRead, (people['client']['id'], identifier)) is not None
    with auth_client.session_transaction() as state:
        assert 'support_seen' not in state
    as_user(auth_client, people['staff'])
    assert post(auth_client, f'{path}/manage', action='take').status_code == 303
    assert post(auth_client, path, body='Đã trả lời').status_code == 303
    db.session.rollback()
    notice = db.session.scalar(select(EmailNotice).where(EmailNotice.user_id == people['client']['id']))
    assert notice and path in notice.body and 'Đã trả lời' not in notice.body
    sent = []
    monkeypatch.setattr('app.services.notifications.send_mail', lambda *args: sent.append(args))
    result = mysql_app.test_cli_runner().invoke(args=['send-notifications', '--limit', '100'])
    assert result.exit_code == 0 and any(path in body for _, _, body in sent)


def test_product_details_catalog_filter_and_photos(auth_client, people, mysql_app, tmp_path):
    pid, cid = people['catalog']['product_id'], people['catalog']['category_id']
    mysql_app.config.update(UPLOAD_STORAGE='local', PRODUCT_UPLOAD_DIR=str(tmp_path))
    as_user(auth_client, people['staff'])
    path = f'/business/categories/{cid}/attributes'
    assert post(auth_client, path, attributes='ram=Bộ nhớ RAM\ncpu=Bộ xử lý').status_code == 303
    path = f'/business/products/{pid}/details'
    assert auth_client.get(path).status_code == 200
    png = io.BytesIO()
    Image.new('RGB', (20, 20), 'blue').save(png, format='PNG')
    png.seek(0)
    response = post(auth_client, path, spec_ram='16 GB', spec_cpu='Core i5', gallery_revision='', photos=(png, 'front.png'))
    assert response.status_code == 303
    page = auth_client.get(f'/shop/product/{pid}')
    assert 'Core i5' in page.text and 'data-gallery-photo' in page.text
    assert len(list(tmp_path.glob('*.webp'))) == 1
    assert people['catalog']['sku'] in auth_client.get(f'/shop?category={cid}&spec_ram=16+GB').text
    assert people['catalog']['sku'] not in auth_client.get(f'/shop?category={cid}&spec_ram=32+GB').text
    assert 'id="compare-bar"' not in auth_client.get('/cart').text


def test_ready_checks_db_without_exposing_error(client, monkeypatch):
    monkeypatch.setattr('app.main.routes.check_database', lambda: None)
    assert client.get('/ready').json == {'status': 'ready'}

    def fail():
        raise OperationalError('SELECT', {}, Exception('private host'))

    monkeypatch.setattr('app.main.routes.check_database', fail)
    response = client.get('/ready')
    assert response.status_code == 503 and 'private host' not in response.text
    assert client.get('/health').status_code == 200
