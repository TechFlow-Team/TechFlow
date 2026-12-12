from flask import abort, flash, redirect, request, url_for
from flask_login import current_user

from app.auth.permissions import admin_required
from app.purchases.forms import ActionForm
from app.purchases.views import build_transaction_blueprint
from app.services.inventory_service import InventoryError
from app.services.payment_service import mark_order_refunded

blueprint = build_transaction_blueprint('sales')


@blueprint.post('/business/sales/<int:record_id>/refund')
@admin_required
def mark_refunded(record_id):
    form = ActionForm()
    if not form.validate_on_submit():
        abort(400)
    try:
        mark_order_refunded(current_user.id, record_id, request.form.get('note', ''))
        flash('Đã cập nhật trạng thái hoàn tiền cho đơn hàng.', 'success')
    except InventoryError as error:
        if error.status == 404:
            abort(404)
        flash(error.message, 'warning')
    return redirect(url_for('sales.detail', record_id=record_id), code=303)
