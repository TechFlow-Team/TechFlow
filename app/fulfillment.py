"""Shipment details, return requests, and stock counts."""
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.auth.permissions import admin_required, business_required, client_required
from app.extensions import db
from app.models import (OrderEvent, Product, ReturnRequest, SalesOrder, SalesOrderItem, StockCount, StockMovement,
                        WarrantyCoverage, WarrantyDevice, WarrantyTicket)
from app.models.base import utc_now
from app.services.inventory_service import InventoryError, MAX_QUANTITY, MAX_STOCK, actor_for, audit, change_stock
from app.services.inventory_service import lock_products
from app.services.notifications import queue_notice
from app.services.transaction_service import document_items, permitted

blueprint = Blueprint('fulfillment', __name__)


@blueprint.errorhandler(InventoryError)
def invalid(error):
    return render_template('features/message.html', message=error.message), error.status


@blueprint.errorhandler(SQLAlchemyError)
def unavailable(error):
    return render_template('features/message.html', message='Chưa thể xác nhận kết quả. Kiểm tra trạng thái rồi thử lại.'), 503


def field(name, label, maximum):
    value = request.form.get(name, '').strip()
    if not value or len(value) > maximum:
        raise InventoryError(f'{label} cần từ 1 đến {maximum} ký tự.', 422)
    return value


def notify(session, order, title):
    if order.creator.role == 'client':
        queue_notice(session, order.created_by, title, 'Đăng nhập TechFlow để xem cập nhật.',
                     path=f'/account/orders/{order.id}')


@blueprint.post('/business/sales/<int:order_id>/delivery')
@business_required
def delivery(order_id):
    carrier = field('carrier', 'Đơn vị vận chuyển', 80)
    tracking = field('tracking_number', 'Mã vận đơn', 100)
    raw_date = request.form.get('estimated_delivery', '')
    try:
        estimate = date.fromisoformat(raw_date) if raw_date else None
    except ValueError:
        raise InventoryError('Ngày dự kiến giao không hợp lệ.', 422) from None
    with Session(db.engine) as session, session.begin():
        actor = actor_for(session, current_user.id, 'orders')
        order = session.get(SalesOrder, order_id, with_for_update=True)
        if not order:
            abort(404)
        if not permitted(actor, 'sales', order):
            abort(403)
        if order.status != 'draft' or order.fulfillment_status not in {'confirmed', 'shipping'}:
            raise InventoryError('Chỉ cập nhật vận đơn khi đơn đã xác nhận hoặc đang giao.')
        updated = (carrier, tracking, estimate)
        if (order.carrier, order.tracking_number, order.estimated_delivery) != updated:
            order.carrier, order.tracking_number, order.estimated_delivery = updated
            session.add(OrderEvent(order_id=order.id, actor_id=actor.id, status=order.fulfillment_status,
                                   note='Đã cập nhật thông tin vận đơn.'))
            audit(session, actor.id, 'shipment_update', 'sales_orders', order.id)
            notify(session, order, 'Cập nhật thông tin giao hàng')
    flash('Đã lưu thông tin vận đơn.', 'success')
    return redirect(url_for('sales.detail', record_id=order_id), code=303)


@blueprint.post('/account/orders/<int:order_id>/return')
@client_required
def request_return(order_id):
    reason = field('reason', 'Lý do trả hàng', 500)
    with Session(db.engine) as session, session.begin():
        order = session.get(SalesOrder, order_id, with_for_update=True)
        if not order or order.created_by != current_user.id:
            abort(404)
        if order.status != 'completed':
            raise InventoryError('Chỉ yêu cầu trả hàng cho đơn đã hoàn tất.')
        exists = session.scalar(select(ReturnRequest.id).where(ReturnRequest.order_id == order.id,
            ReturnRequest.status.in_(('pending', 'received'))).limit(1).with_for_update())
        if exists:
            raise InventoryError('Đơn đã có yêu cầu trả hàng đang xử lý hoặc đã nhận hàng trả.')
        entry = ReturnRequest(order_id=order.id, user_id=current_user.id, reason=reason)
        session.add(entry)
        session.flush()
        audit(session, current_user.id, 'return_request', 'return_requests', entry.id)
    flash('Đã gửi yêu cầu trả hàng để nhân viên xem xét.', 'success')
    return redirect(url_for('shop.order_detail', order_id=order_id), code=303)


@blueprint.get('/business/returns')
@business_required
def returns():
    if not current_user.has_permission('orders'):
        abort(403)
    query = select(ReturnRequest).join(SalesOrder).options(selectinload(ReturnRequest.order))
    if current_user.role == 'staff':
        query = query.where(SalesOrder.creator.has(role='client') | (SalesOrder.created_by == current_user.id))
    results = db.paginate(query.order_by((ReturnRequest.status == 'pending').desc(), ReturnRequest.id.desc()),
                          per_page=20, max_per_page=20, error_out=False)
    return render_template('features/returns.html', results=results, active_page='returns')


@blueprint.post('/business/returns/<int:entry_id>')
@business_required
def resolve_return(entry_id):
    action = request.form.get('action')
    if action not in {'received', 'rejected'}:
        abort(422)
    resolution = field('resolution', 'Ghi chú xử lý', 500)
    restock = action == 'received' and request.form.get('restock') == '1'
    with Session(db.engine) as session, session.begin():
        actor = actor_for(session, current_user.id, 'orders')
        order_id = session.scalar(select(ReturnRequest.order_id).where(ReturnRequest.id == entry_id))
        if not order_id:
            abort(404)
        order = session.get(SalesOrder, order_id, with_for_update=True)
        if not permitted(actor, 'sales', order):
            abort(403)
        entry = session.get(ReturnRequest, entry_id, with_for_update=True)
        if entry.status != 'pending' or order.status != 'completed':
            raise InventoryError('Yêu cầu đã được xử lý hoặc đơn không còn hợp lệ.')
        if action == 'received':
            items = document_items(session, SalesOrderItem, 'order_id', order.id)
            active_warranty = session.scalar(select(WarrantyTicket.id).join(WarrantyDevice).join(WarrantyCoverage)
                .where(WarrantyCoverage.sale_item_id.in_([item.id for item in items]),
                       WarrantyTicket.status != 'returned').limit(1).with_for_update())
            if active_warranty:
                raise InventoryError('Hãy kết thúc phiếu bảo hành đang mở trước khi nhận trả hàng.')
            if restock:
                products = lock_products(session, [item.product_id for item in items])
                for item in items:
                    change_stock(session, products[item.product_id], item.quantity, 'sale_return',
                                 'sales_order', order.id, actor.id, 'Nhập lại hàng đã nhận trả')
        entry.status, entry.resolution, entry.restocked = action, resolution, restock
        entry.handled_by, entry.resolved_at = actor.id, utc_now()
        audit(session, actor.id, 'return_' + action, 'return_requests', entry.id)
        notify(session, order, 'Cập nhật yêu cầu trả hàng')
    flash('Đã xử lý yêu cầu trả hàng.', 'success')
    return redirect(url_for('fulfillment.returns'), code=303)


def latest_movement(session, product_id):
    return session.scalar(select(StockMovement.id).where(StockMovement.product_id == product_id)
                          .order_by(StockMovement.id.desc()).limit(1).with_for_update())


@blueprint.route('/business/stock-counts', methods=['GET', 'POST'])
@business_required
def stock_counts():
    if not current_user.has_permission('inventory'):
        abort(403)
    q = request.args.get('q', '').strip()
    if len(q) > 100:
        abort(400)
    if request.method == 'POST':
        sku = field('sku', 'Mã SKU', 50)
        reason = field('reason', 'Lý do kiểm kê', 255)
        counted = request.form.get('counted', '')
        if not counted.isascii() or not counted.isdecimal() or len(counted) > 10 or int(counted) > MAX_STOCK:
            abort(422)
        with Session(db.engine) as session, session.begin():
            actor = actor_for(session, current_user.id, 'inventory')
            product = session.scalar(select(Product).where(Product.sku == sku).with_for_update())
            if not product:
                raise InventoryError('Không tìm thấy mã SKU.', 422)
            row = StockCount(product_id=product.id, created_by=actor.id, recorded=product.stock_quantity,
                             counted=int(counted), reason=reason, movement_id=latest_movement(session, product.id))
            session.add(row)
            session.flush()
            audit(session, actor.id, 'stock_count_create', 'stock_counts', row.id)
        flash('Đã gửi phiếu kiểm kê chờ duyệt.', 'success')
        return redirect(url_for('fulfillment.stock_counts'), code=303)
    query = select(StockCount).join(Product).options(selectinload(StockCount.product))
    if q:
        query = query.where(Product.sku.contains(q, autoescape=True) | Product.name.contains(q, autoescape=True))
    results = db.paginate(query.order_by((StockCount.status == 'pending').desc(), StockCount.id.desc()),
                          per_page=20, max_per_page=20, error_out=False)
    return render_template('features/stock_counts.html', results=results, q=q, active_page='stock_counts')


@blueprint.post('/business/stock-counts/<int:entry_id>')
@admin_required
def review_count(entry_id):
    action = request.form.get('action')
    if action not in {'approved', 'rejected'}:
        abort(422)
    with Session(db.engine) as session, session.begin():
        actor = actor_for(session, current_user.id)
        if actor.role != 'admin':
            abort(403)
        row = session.get(StockCount, entry_id, with_for_update=True)
        if not row:
            abort(404)
        if row.status != 'pending':
            raise InventoryError('Phiếu kiểm kê đã được xử lý.')
        if action == 'approved':
            product = lock_products(session, [row.product_id])[row.product_id]
            if product.stock_quantity != row.recorded or latest_movement(session, product.id) != row.movement_id:
                raise InventoryError('Tồn kho đã thay đổi từ lúc lập phiếu. Vui lòng kiểm kê lại.')
            delta = row.counted - row.recorded
            if abs(delta) > MAX_QUANTITY:
                raise InventoryError('Chênh lệch vượt giới hạn một giao dịch.', 422)
            if delta:
                change_stock(session, product, delta, 'adjustment', 'adjustment', row.id, actor.id, row.reason)
        row.status, row.reviewed_by, row.reviewed_at = action, actor.id, utc_now()
        audit(session, actor.id, 'stock_count_' + action, 'stock_counts', row.id)
    flash('Đã xử lý phiếu kiểm kê.', 'success')
    return redirect(url_for('fulfillment.stock_counts'), code=303)
