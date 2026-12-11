"""Behavior that must stay consistent across the redesigned shopping screens."""
import re
import secrets

from app.extensions import db
from app.models import Category, Product, SalesOrder, SupportConversation
from sqlalchemy import select
from test_auth import auth_client, csrf
from test_backlog import as_user, people, post


def test_cart_checkout_and_saved_order_share_real_total(auth_client, people):
    as_user(auth_client, people['client'])
    product_id = people['catalog']['product_id']
    assert post(auth_client, f'/shop/cart/{product_id}', quantity='2').status_code == 303
    cart = auth_client.get('/cart')
    assert 'data-discount-form' not in cart.text
    total = re.search(r'data-sum-total>([^<]+)', cart.text).group(1)
    rejected = post(auth_client, '/cart/discount', code='TECHFLOW10')
    assert rejected.status_code == 422
    assert rejected.get_json()['total_display'] == total
    checkout = auth_client.get('/checkout')
    assert total in checkout.text
    ticket = re.search(r'name="ticket"[^>]*value="([^"]+)"', checkout.text).group(1)
    assert post(auth_client, '/checkout', ticket=ticket).status_code == 303
    db.session.rollback()
    order = db.session.scalar(select(SalesOrder).where(SalesOrder.created_by == people['client']['id']))
    product = db.session.get(Product, product_id)
    assert order.total_amount == product.selling_price * 2


def test_staff_reply_can_use_rendered_csrf_meta(auth_client, people):
    as_user(auth_client, people['client'])
    assert post(auth_client, '/support/new', subject='Hỗ trợ giao diện', body='Câu hỏi kiểm thử').status_code == 303
    thread = db.session.scalar(select(SupportConversation).where(SupportConversation.user_id == people['client']['id']))
    identifier = thread.id
    as_user(auth_client, people['staff'])
    assert post(auth_client, f'/support/{identifier}/manage', action='take').status_code == 303
    page = auth_client.get(f'/support/{identifier}')
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page.text).group(1)
    response = auth_client.post(f'/support/{identifier}', data={'body': 'Đã nhận câu hỏi', 'csrf_token': token},
                                headers={'X-CSRFToken': token, 'X-Requested-With': 'XMLHttpRequest'})
    assert response.status_code == 303


def test_all_compare_routes_enforce_category_and_inactive_state(auth_client, people):
    first = db.session.get(Product, people['catalog']['product_id'])
    suffix = secrets.token_hex(6)
    category = Category(code='REF-' + suffix, name='Refresh ' + suffix)
    db.session.add(category)
    db.session.flush()
    other = Product(sku='REF-' + suffix, name='Khác danh mục', category_id=category.id,
                    purchase_price=1, selling_price=2, stock_quantity=10)
    db.session.add(other)
    db.session.commit()
    as_user(auth_client, people['client'])
    assert post(auth_client, f'/compare/{first.id}/add').status_code == 200
    assert post(auth_client, f'/compare/{other.id}').status_code == 422
    assert post(auth_client, f'/compare/{other.id}/add').status_code == 422
    first.is_active = False
    db.session.commit()
    page = auth_client.get('/compare')
    assert 'Ngừng bán' in page.text
    assert re.search(r'<button[^>]*disabled[^>]*>Thêm giỏ</button>', page.text)
    assert f'href="/shop/product/{first.id}"' not in page.text
