from datetime import datetime
from decimal import Decimal
import secrets

from sqlalchemy import select

from app.extensions import db
from app.models import Customer, PaymentTransaction, Product, SalesOrder, User
from app.services.client_order_service import cancel_client_order, place_client_order
from app.services.inventory_service import InventoryError
from app.services.payment_service import (
    build_sepay_qr_url,
    extract_payment_code,
    mark_order_refunded,
    parse_sepay_transaction_date,
    verify_sepay_apikey,
)
from app.services.transaction_service import transition


def test_verify_sepay_apikey():
    assert verify_sepay_apikey("Apikey secret-key-123", "secret-key-123") is True
    assert verify_sepay_apikey("apikey secret-key-123", "secret-key-123") is True
    assert verify_sepay_apikey("Bearer secret-key-123", "secret-key-123") is False
    assert verify_sepay_apikey("Apikey wrong", "secret-key-123") is False
    assert verify_sepay_apikey("Apikey secret-key-123", "") is False
    assert verify_sepay_apikey(None, "secret-key-123") is False


def test_extract_payment_code_and_date():
    assert extract_payment_code("TF0123456789", None) == "TF0123456789"
    assert extract_payment_code(None, "Chuyen tien don tfabcdef0123 nha") == "TFABCDEF0123"
    assert extract_payment_code("INVALID", "khong co ma") is None
    assert parse_sepay_transaction_date("2026-12-12 14:00:00") == datetime(2026, 12, 12, 7, 0, 0)
    assert parse_sepay_transaction_date("bad-date") is None


def test_build_sepay_qr_url():
    order = SalesOrder(total_amount=Decimal("1500000.00"), payment_code="TF1234567890")
    url = build_sepay_qr_url(order, {
        "SEPAY_BANK_CODE": "MB",
        "SEPAY_ACCOUNT_NUMBER": "0123456789",
        "SEPAY_QR_BASE_URL": "https://qr.sepay.vn/img",
    })
    assert url == "https://qr.sepay.vn/img?acc=0123456789&bank=MB&amount=1500000&des=TF1234567890"


def test_sepay_webhook_requires_apikey_and_valid_json(app, client, monkeypatch):
    app.config["SEPAY_API_KEY"] = "test-sepay-key"
    res = client.post("/webhooks/sepay", json={"id": 1})
    assert res.status_code == 401

    res = client.post("/webhooks/sepay", headers={"Authorization": "Apikey wrong"}, json={"id": 1})
    assert res.status_code == 401

    res = client.post(
        "/webhooks/sepay",
        headers={"Authorization": "Apikey test-sepay-key"},
        data="not-json",
        content_type="application/json",
    )
    assert res.status_code == 400

    res = client.post(
        "/webhooks/sepay",
        headers={"Authorization": "Apikey test-sepay-key"},
        json={"transferType": "in"},
    )
    assert res.status_code == 400


def _seed_client_and_product(mysql_app, stock=5):
    suffix = secrets.token_hex(6)
    from app.models import Business, Category
    admin = User(username=f"admin-{suffix}", full_name="Admin Test", role="admin")
    admin.set_password(secrets.token_urlsafe(24))
    client_user = User(username=f"client-{suffix}", full_name="Client Test", role="client")
    client_user.set_password(secrets.token_urlsafe(24))
    category = Category(code=f"CAT-{suffix}", name=f"Cat {suffix}")
    business = Business(code=f"SUP-{suffix}", name=f"Sup {suffix}")
    db.session.add_all([admin, client_user, category, business])
    db.session.flush()
    customer = Customer(
        name="Khách SePay", phone=f"09{secrets.randbelow(10**8):08d}",
        email=f"client-{suffix}@example.com", address="TP.HCM",
        user_id=client_user.id, created_by=client_user.id, is_active=True,
    )
    product = Product(
        sku=f"SKU-{suffix}", name="Laptop SePay", category=category, business=business,
        purchase_price=Decimal("1000000.00"), selling_price=Decimal("1500000.00"),
        stock_quantity=stock, reserved_quantity=0, is_active=True,
    )
    db.session.add_all([customer, product])
    db.session.commit()
    return admin.id, client_user.id, product.id


def test_sepay_order_webhook_lifecycle_mysql(mysql_app):
    mysql_app.config["SEPAY_API_KEY"] = "my-sepay-secret"
    mysql_app.config["SEPAY_ACCOUNT_NUMBER"] = "0123456789"
    admin_id, client_id, product_id = _seed_client_and_product(mysql_app, stock=5)
    client = mysql_app.test_client()

    order_id = place_client_order(client_id, {str(product_id): 2}, payment_method="sepay")
    db.session.remove()
    order = db.session.get(SalesOrder, order_id)
    assert order.payment_method == "sepay"
    assert order.payment_status == "pending"
    assert order.stock_reserved is False
    assert order.payment_code.startswith("TF")

    # Staff cannot confirm unpaid SePay order
    try:
        transition("sales", admin_id, order_id, "confirm")
        assert False, "Expected unpaid SePay order to block confirm"
    except InventoryError as exc:
        assert exc.status == 409

    # Underpayment -> amount_mismatch, stays pending
    tx_id_1 = secrets.randbelow(10**9) + 1
    res = client.post(
        "/webhooks/sepay",
        headers={"Authorization": "Apikey my-sepay-secret"},
        json={
            "id": tx_id_1,
            "gateway": "MBBank",
            "transactionDate": "2026-12-12 14:10:00",
            "accountNumber": "0123456789",
            "code": order.payment_code,
            "content": f"Thanh toan {order.payment_code}",
            "transferType": "in",
            "transferAmount": 1000000,
            "referenceCode": "FT001",
        },
    )
    assert res.status_code == 200
    assert res.get_json()["status"] == "amount_mismatch"
    db.session.remove()
    order = db.session.get(SalesOrder, order_id)
    assert order.payment_status == "pending"

    # Full/overpayment -> paid + auto-confirm + reserve stock
    tx_id_2 = tx_id_1 + 1
    res = client.post(
        "/webhooks/sepay",
        headers={"Authorization": "Apikey my-sepay-secret"},
        json={
            "id": tx_id_2,
            "gateway": "MBBank",
            "transactionDate": "2026-12-12 14:12:00",
            "accountNumber": "0123456789",
            "code": None,
            "content": f"CHUYEN TIEN {order.payment_code}",
            "transferType": "in",
            "transferAmount": 3000000,
            "referenceCode": "FT002",
        },
    )
    assert res.status_code == 200
    assert res.get_json()["status"] == "matched"

    db.session.remove()
    order = db.session.get(SalesOrder, order_id)
    product = db.session.get(Product, product_id)
    assert order.payment_status == "paid"
    assert order.paid_amount == Decimal("3000000.00")
    assert order.fulfillment_status == "confirmed"
    assert order.stock_reserved is True
    assert product.reserved_quantity == 2

    # Duplicate webhook -> idempotent
    res_dup = client.post(
        "/webhooks/sepay",
        headers={"Authorization": "Apikey my-sepay-secret"},
        json={
            "id": tx_id_2,
            "gateway": "MBBank",
            "accountNumber": "0123456789",
            "content": order.payment_code,
            "transferType": "in",
            "transferAmount": 3000000,
        },
    )
    assert res_dup.status_code == 200
    assert res_dup.get_json()["status"] == "duplicate"
    tx_count = len(db.session.scalars(select(PaymentTransaction).where(PaymentTransaction.order_id == order_id)).all())
    assert tx_count == 2

    # Client cannot self-cancel a paid order
    try:
        cancel_client_order(client_id, order_id)
        assert False, "Expected paid order cancel to be blocked"
    except InventoryError as exc:
        assert exc.status == 409

    # Rejecting a paid order releases stock and marks refund_pending; Admin marks refunded
    transition("sales", admin_id, order_id, "reject", "Khách yêu cầu hoàn tiền")
    db.session.remove()
    order = db.session.get(SalesOrder, order_id)
    product = db.session.get(Product, product_id)
    assert order.status == "cancelled"
    assert order.payment_status == "refund_pending"
    assert order.stock_reserved is False
    assert product.reserved_quantity == 0

    mark_order_refunded(admin_id, order_id, "Đã chuyển khoản hoàn tiền")
    db.session.remove()
    order = db.session.get(SalesOrder, order_id)
    assert order.payment_status == "refunded"
