"""Checkout retries must be idempotent across cookies and concurrent workers."""
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from itsdangerous import TimestampSigner, URLSafeTimedSerializer
from sqlalchemy import func, select

from app.extensions import db
from app.models import AuditLog, OrderEvent, Product, SalesOrder, SalesOrderItem, WarrantyCoverage
from app.services.client_order_service import place_client_order
from app.services.inventory_service import InventoryError
from app.services.transaction_service import new_code
from test_auth import auth_client, csrf
from test_backlog import as_user, people, post


def confirmation(client, people):
    as_user(client, people['client'])
    pid = people['catalog']['product_id']
    assert post(client, f'/shop/cart/{pid}', quantity='2').status_code == 303
    page = client.get('/checkout')
    assert page.status_code == 200
    return {name: re.search(fr'name="{name}"[^>]*value="([^"]+)"', page.text).group(1)
            for name in ('csrf_token', 'ticket')}


def own_orders(people):
    db.session.rollback()
    return db.session.scalars(select(SalesOrder).where(SalesOrder.created_by == people['client']['id'])).all()


@pytest.mark.parametrize('concurrent', [False, True])
def test_replayed_signed_cookie_creates_one_order(auth_client, people, mysql_app, concurrent):
    data = confirmation(auth_client, people)
    cookie = auth_client.get_cookie('session').value
    # Opening another tab/refreshing confirmation reuses the same intent.
    assert data['ticket'] in auth_client.get('/checkout').text
    db.session.remove()
    barrier = Barrier(2) if concurrent else None

    def send(_):
        client = mysql_app.test_client(use_cookies=False)
        if barrier:
            barrier.wait(timeout=10)
        return client.post('/checkout', data=data, headers={'Cookie': 'session=' + cookie}).status_code

    if concurrent:
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(send, range(2)))
    else:
        statuses = [send(0), send(1)]
    assert statuses == [303, 303]
    orders = own_orders(people)
    assert len(orders) == 1
    order = orders[0]
    assert len(order.items) == 1 and order.items[0].quantity == 2
    assert db.session.scalar(select(func.count()).select_from(WarrantyCoverage).where(
        WarrantyCoverage.sale_item_id == order.items[0].id)) == 1
    assert db.session.scalar(select(func.count()).select_from(OrderEvent).where(OrderEvent.order_id == order.id)) == 1
    assert db.session.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == 'client_order', AuditLog.entity_id == order.id)) == 1
    assert db.session.get(Product, people['catalog']['product_id']).stock_quantity == 100


@pytest.mark.parametrize('invalid', ['missing', 'tampered', 'expired', 'different-cart', 'different-account'])
def test_checkout_rejects_invalid_or_mismatched_intent(auth_client, people, mysql_app, monkeypatch, invalid):
    data = confirmation(auth_client, people)
    if invalid == 'missing':
        data.pop('ticket')
    elif invalid == 'tampered':
        data['ticket'] += 'tampered'
    elif invalid == 'expired':
        signer = URLSafeTimedSerializer(mysql_app.config['SECRET_KEY'], salt='client-checkout')
        payload = signer.loads(data['ticket'])
        with monkeypatch.context() as patch:
            patch.setattr(TimestampSigner, 'get_timestamp', lambda self: int(time.time()) - 3601)
            data['ticket'] = signer.dumps(payload)
    elif invalid == 'different-cart':
        with auth_client.session_transaction() as state:
            state['cart'] = {str(people['catalog']['product_id']): 1}
    else:
        as_user(auth_client, people['other'])
        post(auth_client, f"/shop/cart/{people['catalog']['product_id']}", quantity='2')
        data['csrf_token'] = csrf(auth_client, '/shop')
    response = auth_client.post('/checkout', data=data)
    assert response.status_code == 422
    assert 'Vui lòng tải lại' in response.text
    assert not own_orders(people)
    assert not db.session.scalar(select(SalesOrder.id).where(SalesOrder.created_by == people['other']['id']))


def test_retry_after_success_ignores_later_product_availability(auth_client, people, mysql_app):
    data = confirmation(auth_client, people)
    cookie = auth_client.get_cookie('session').value
    assert auth_client.post('/checkout', data=data).status_code == 303
    product = db.session.get(Product, people['catalog']['product_id'])
    product.is_active, product.stock_quantity = False, 0
    db.session.commit()
    replay = mysql_app.test_client(use_cookies=False)
    assert replay.post('/checkout', data=data, headers={'Cookie': 'session=' + cookie}).status_code == 303
    assert len(own_orders(people)) == 1


def test_new_purchase_gets_new_intent_and_failed_attempt_can_retry(auth_client, people):
    data = confirmation(auth_client, people)
    product = db.session.get(Product, people['catalog']['product_id'])
    product.stock_quantity = 0
    db.session.commit()
    assert auth_client.post('/checkout', data=data).status_code == 422
    assert not own_orders(people)
    product = db.session.get(Product, people['catalog']['product_id'])
    product.stock_quantity = 100
    db.session.commit()
    assert auth_client.post('/checkout', data=data).status_code == 303
    with auth_client.session_transaction() as state:
        assert 'checkout_ticket' not in state and 'cart' not in state
    post(auth_client, f"/shop/cart/{people['catalog']['product_id']}", quantity='2')
    page = auth_client.get('/checkout')
    ticket = re.search(r'name="ticket"[^>]*value="([^"]+)"', page.text).group(1)
    assert ticket != data['ticket']
    assert post(auth_client, '/checkout', ticket=ticket).status_code == 303
    assert len(own_orders(people)) == 2


def test_service_rejects_reusing_order_code_for_different_actor_or_cart(people):
    code = new_code('sales')
    cart = {str(people['catalog']['product_id']): 2}
    identifier = place_client_order(people['client']['id'], cart, code=code)
    assert place_client_order(people['client']['id'], cart, code=code) == identifier
    for actor, changed in [(people['other']['id'], cart), (people['client']['id'], {next(iter(cart)): 1})]:
        with pytest.raises(InventoryError) as error:
            place_client_order(actor, changed, code=code)
        assert error.value.status == 409
    assert len(own_orders(people)) == 1


def test_different_customers_can_checkout_concurrently_without_gap_lock_deadlock(people, mysql_app, monkeypatch):
    from app.services import client_order_service

    # Force both lookups to finish before either worker locks the product.
    # Distinct adjacent keys beyond today's codes share an empty index range.
    barrier = Barrier(2)
    original = client_order_service.lock_products

    def lock_after_lookup(session, ids):
        barrier.wait(timeout=10)
        return original(session, ids)

    monkeypatch.setattr(client_order_service, 'lock_products', lock_after_lookup)
    cart = {str(people['catalog']['product_id']): 1}
    base = secrets.randbits(60) << 4
    actors = [people['client']['id'], people['other']['id']]
    db.session.remove()

    def send(index):
        with mysql_app.app_context():
            return place_client_order(actors[index], cart, code=f'SO-20990101-{base + index:016X}')

    with ThreadPoolExecutor(max_workers=2) as pool:
        identifiers = list(pool.map(send, range(2)))
    assert len(set(identifiers)) == 2
    assert db.session.get(Product, people['catalog']['product_id']).stock_quantity == 100
