"""SePay VietQR generation, webhook verification, and atomic payment reconciliation."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hmac
import re
import secrets
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.extensions import csrf, db
from app.models import AuditLog, OrderEvent, PaymentTransaction, SalesOrder, SalesOrderItem
from app.models.base import utc_now
from app.services.inventory_service import InventoryError, actor_for, audit, lock_products, money
from app.services.notifications import queue_notice
from app.services.transaction_service import change_reservation, document_items

PAYMENT_CODE_PATTERN = re.compile(r"\b(TF[0-9A-F]{10})\b")
VIETNAM_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def new_payment_code() -> str:
    return "TF" + secrets.token_hex(5).upper()


def extract_payment_code(code_field: str | None, content: str | None) -> str | None:
    if code_field:
        candidate = str(code_field).strip().upper()
        if re.fullmatch(r"TF[0-9A-F]{10}", candidate):
            return candidate
    if content:
        match = PAYMENT_CODE_PATTERN.search(str(content).upper())
        if match:
            return match.group(1)
    return None


def verify_sepay_apikey(auth_header: str | None, expected_key: str) -> bool:
    if not expected_key or not auth_header:
        return False
    parts = auth_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "apikey":
        return False
    return hmac.compare_digest(parts[1].strip(), expected_key)


def parse_sepay_transaction_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.strptime(str(raw).strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return dt.replace(tzinfo=VIETNAM_TZ).astimezone(timezone.utc).replace(tzinfo=None)


def build_sepay_qr_url(order: SalesOrder, config: dict) -> str | None:
    bank = config.get("SEPAY_BANK_CODE", "")
    acc = config.get("SEPAY_ACCOUNT_NUMBER", "")
    base = config.get("SEPAY_QR_BASE_URL", "https://qr.sepay.vn/img")
    if not bank or not acc or not order.payment_code:
        return None
    amount_val = Decimal(order.total_amount)
    amount_str = str(int(amount_val)) if amount_val == amount_val.to_integral_value() else str(amount_val.normalize())
    query = urlencode({
        "acc": acc,
        "bank": bank,
        "amount": amount_str,
        "des": order.payment_code,
    })
    return f"{base}?{query}"


def _clean_str(value, limit: int, default: str = "") -> str:
    text = str(value or default).strip()
    return text[:limit]


def process_sepay_webhook(payload: dict, config: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Payload phải là JSON object.")
    raw_id = payload.get("id")
    try:
        sepay_id = int(raw_id)
        if sepay_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Thiếu hoặc sai mã giao dịch SePay (id).") from None

    transfer_type = str(payload.get("transferType", "")).strip().lower()
    if transfer_type not in {"in", "out"}:
        raise ValueError("Loại giao dịch transferType không hợp lệ.")

    try:
        transfer_amount = money(payload.get("transferAmount", "0"))
    except InventoryError:
        raise ValueError("Số tiền giao dịch transferAmount không hợp lệ.") from None

    gateway = _clean_str(payload.get("gateway"), 60, "Unknown")
    account_number = _clean_str(payload.get("accountNumber"), 40, "")
    sub_account = _clean_str(payload.get("subAccount"), 40) or None
    reference_code = _clean_str(payload.get("referenceCode"), 100) or None
    content = _clean_str(payload.get("content"), 500) or None
    payment_code = extract_payment_code(payload.get("code"), content)
    tx_at = parse_sepay_transaction_date(payload.get("transactionDate"))

    configured_account = config.get("SEPAY_ACCOUNT_NUMBER", "").strip()

    try:
        with Session(db.engine) as session, session.begin():
            existing_tx = session.scalar(
                select(PaymentTransaction.id).where(PaymentTransaction.sepay_id == sepay_id)
            )
            if existing_tx:
                return {"status": "duplicate", "matched": False}

            if transfer_type != "in" or transfer_amount <= 0 or (configured_account and account_number != configured_account):
                session.add(PaymentTransaction(
                    sepay_id=sepay_id, gateway=gateway, account_number=account_number,
                    sub_account=sub_account, reference_code=reference_code, payment_code=payment_code,
                    content=content, transfer_type=transfer_type, transfer_amount=transfer_amount,
                    transaction_at=tx_at, match_status="ignored",
                    note="Giao dịch không phải tiền vào đúng tài khoản nhận.",
                ))
                return {"status": "ignored", "matched": False}

            if not payment_code:
                session.add(PaymentTransaction(
                    sepay_id=sepay_id, gateway=gateway, account_number=account_number,
                    sub_account=sub_account, reference_code=reference_code, payment_code=None,
                    content=content, transfer_type=transfer_type, transfer_amount=transfer_amount,
                    transaction_at=tx_at, match_status="unmatched",
                    note="Không tìm thấy mã thanh toán TechFlow trong nội dung.",
                ))
                return {"status": "unmatched", "matched": False}

            order = session.scalar(
                select(SalesOrder).where(SalesOrder.payment_code == payment_code).with_for_update()
            )
            if not order:
                session.add(PaymentTransaction(
                    sepay_id=sepay_id, gateway=gateway, account_number=account_number,
                    sub_account=sub_account, reference_code=reference_code, payment_code=payment_code,
                    content=content, transfer_type=transfer_type, transfer_amount=transfer_amount,
                    transaction_at=tx_at, match_status="unmatched",
                    note="Không tìm thấy đơn hàng khớp mã thanh toán.",
                ))
                return {"status": "unmatched", "matched": False}

            if order.payment_method != "sepay" or order.status == "cancelled" or order.payment_status in {"paid", "refund_pending", "refunded"}:
                session.add(PaymentTransaction(
                    sepay_id=sepay_id, order_id=order.id, gateway=gateway, account_number=account_number,
                    sub_account=sub_account, reference_code=reference_code, payment_code=payment_code,
                    content=content, transfer_type=transfer_type, transfer_amount=transfer_amount,
                    transaction_at=tx_at, match_status="ignored",
                    note=f"Đơn hàng không ở trạng thái chờ thanh toán ({order.status}/{order.payment_status}).",
                ))
                return {"status": "ignored", "matched": False, "order_id": order.id}

            if transfer_amount < order.total_amount:
                session.add(PaymentTransaction(
                    sepay_id=sepay_id, order_id=order.id, gateway=gateway, account_number=account_number,
                    sub_account=sub_account, reference_code=reference_code, payment_code=payment_code,
                    content=content, transfer_type=transfer_type, transfer_amount=transfer_amount,
                    transaction_at=tx_at, match_status="amount_mismatch",
                    note=f"Chuyển thiếu tiền: nhận {int(transfer_amount)}, cần {int(order.total_amount)}.",
                ))
                session.add(OrderEvent(
                    order_id=order.id, actor_id=order.created_by, status=order.fulfillment_status,
                    note=f"Nhận chuyển khoản {int(transfer_amount):,} ₫ qua SePay nhưng chưa đủ {int(order.total_amount):,} ₫.".replace(",", "."),
                ))
                return {"status": "amount_mismatch", "matched": False, "order_id": order.id}

            overpaid = transfer_amount > order.total_amount
            note = (
                f"Đã nhận đủ tiền (dư {int(transfer_amount - order.total_amount)} VND)."
                if overpaid else "Đã nhận đủ tiền thanh toán."
            )
            session.add(PaymentTransaction(
                sepay_id=sepay_id, order_id=order.id, gateway=gateway, account_number=account_number,
                sub_account=sub_account, reference_code=reference_code, payment_code=payment_code,
                content=content, transfer_type=transfer_type, transfer_amount=transfer_amount,
                transaction_at=tx_at, match_status="matched", note=note,
            ))
            order.payment_status = "paid"
            order.paid_amount = transfer_amount
            order.paid_at = utc_now()
            session.add(OrderEvent(
                order_id=order.id, actor_id=order.created_by, status=order.fulfillment_status,
                note="Đã nhận thanh toán qua SePay.",
            ))

            # Option A: Reserve stock and auto-confirm once payment is received.
            if order.status == "draft" and order.fulfillment_status == "waiting" and not order.stock_reserved:
                items = document_items(session, SalesOrderItem, "order_id", order.id)
                products = lock_products(session, [item.product_id for item in items])
                try:
                    change_reservation(order, items, products, reserve=True)
                except InventoryError:
                    session.add(OrderEvent(
                        order_id=order.id, actor_id=order.created_by, status="waiting",
                        note="Đã nhận thanh toán nhưng tồn kho không đủ để giữ hàng tự động; nhân viên cần kiểm tra hoặc hoàn tiền.",
                    ))
                else:
                    order.fulfillment_status = "confirmed"
                    session.add(OrderEvent(
                        order_id=order.id, actor_id=order.created_by, status="confirmed",
                        note="Tự động xác nhận đơn và giữ hàng sau khi thanh toán SePay.",
                    ))

            session.add(AuditLog(
                user_id=order.created_by, action="sepay_paid", entity_type="sales_orders",
                entity_id=order.id, description=f"SePay #{sepay_id} xác nhận thanh toán {int(transfer_amount)} VND",
            ))
            if order.creator and order.creator.role == "client":
                queue_notice(
                    session, order.created_by,
                    f"Đã thanh toán đơn {order.order_code}",
                    f"Thanh toán SePay cho đơn {order.order_code} đã được xác nhận.",
                    path=f"/account/orders/{order.id}",
                )
            return {"status": "matched", "matched": True, "order_id": order.id}
    except IntegrityError:
        return {"status": "duplicate", "matched": False}


def mark_order_refunded(actor_id: int, order_id: int, note: str = "") -> None:
    clean_note = (note or "").strip()
    if len(clean_note) > 500:
        raise InventoryError("Ghi chú hoàn tiền tối đa 500 ký tự.", 422)
    try:
        with Session(db.engine) as session, session.begin():
            actor = actor_for(session, actor_id, "orders")
            if actor.role != "admin":
                raise InventoryError("Chỉ Quản trị viên mới được xác nhận đã hoàn tiền.", 403)
            order = session.scalar(select(SalesOrder).where(SalesOrder.id == order_id).with_for_update())
            if not order:
                raise InventoryError("Không tìm thấy đơn hàng.", 404)
            if order.payment_status != "refund_pending":
                raise InventoryError("Chỉ đơn đang chờ hoàn tiền mới được đánh dấu đã hoàn tiền.", 409)
            order.payment_status = "refunded"
            session.add(OrderEvent(
                order_id=order.id, actor_id=actor.id, status=order.fulfillment_status,
                note=clean_note or "Đã hoàn tiền cho khách hàng.",
            ))
            audit(session, actor.id, "mark_refunded", "sales_orders", order.id)
    except InventoryError:
        raise
    except SQLAlchemyError:
        raise InventoryError("Chưa thể cập nhật trạng thái hoàn tiền.", 503) from None
