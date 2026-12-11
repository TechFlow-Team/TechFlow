"""Category attributes and product photos managed by inventory staff."""
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.auth.permissions import business_required
from app.extensions import db
from app.models import Category, Product
from app.services.image_storage import ImageStorageError, delete_product_image, save_product_image
from app.services.inventory_service import audit

blueprint = Blueprint('product_details', __name__)
ATTRIBUTE_KEY = re.compile(r'[a-z][a-z0-9_]{0,29}')


@blueprint.route('/business/categories/<int:identifier>/attributes', methods=['GET', 'POST'])
@business_required
def attributes(identifier):
    if not current_user.has_permission('inventory'):
        abort(403)
    category = db.get_or_404(Category, identifier)
    raw = '\n'.join(f'{key}={label}' for key, label in (category.specification_fields or {}).items())
    error = None
    if request.method == 'POST':
        category = db.session.get(Category, identifier, populate_existing=True, with_for_update=True)
        raw = request.form.get('attributes', '')
        fields = {}
        for line in raw.splitlines():
            if not line.strip():
                continue
            key, separator, label = line.strip().partition('=')
            key, label = key.strip(), label.strip()
            if not separator or not ATTRIBUTE_KEY.fullmatch(key) or not 1 <= len(label) <= 60 or key in fields:
                error = 'Mỗi dòng cần một mã duy nhất và tên, ví dụ ram=RAM. Mã dùng chữ thường, số hoặc dấu gạch dưới.'
                break
            fields[key] = label
        if len(fields) > 12 or len(raw) > 1200:
            error = 'Mỗi danh mục có tối đa 12 thông số.'
        if not error:
            category.specification_fields = fields
            audit(db.session, current_user.id, 'category_attributes', 'categories', category.id)
            db.session.commit()
            flash('Đã cập nhật thông số danh mục.', 'success')
            return redirect(url_for('categories.detail', record_id=category.id), code=303)
    return render_template('features/product_details.html', category=category, raw=raw, error=error), 422 if error else 200


@blueprint.route('/business/products/<int:identifier>/details', methods=['GET', 'POST'])
@business_required
def details(identifier):
    if not current_user.has_permission('inventory'):
        abort(403)
    product = db.get_or_404(Product, identifier)
    fields = product.category.specification_fields or {}
    values = product.specifications or {}
    error = None
    if request.method == 'POST':
        product = db.session.scalar(select(Product).where(Product.id == identifier)
                                    .execution_options(populate_existing=True).with_for_update())
        fields = product.category.specification_fields or {}
        values = {key: request.form.get(f'spec_{key}', '').strip() for key in fields}
        gallery = list(product.gallery or [])
        removed = [url for index, url in enumerate(gallery) if str(index) in request.form.getlist('remove')]
        # Reject edits based on an earlier gallery so indices cannot remove the wrong image.
        if request.form.get('gallery_revision') != '|'.join(gallery):
            error = 'Bộ ảnh vừa thay đổi. Hãy tải lại trang và chỉnh sửa lại.'
        files = [item for item in request.files.getlist('photos') if item.filename]
        if len(gallery) - len(removed) + len(files) > 5:
            error = 'Mỗi sản phẩm có tối đa 5 ảnh bổ sung.'
        if any(len(value) > 100 for value in values.values()):
            error = 'Mỗi thông số dài tối đa 100 ký tự.'
        uploaded = []
        if not error:
            try:
                for upload in files:
                    uploaded.append(save_product_image(upload))
                product.specifications = {key: value for key, value in values.items() if value}
                product.gallery = [url for url in gallery if url not in removed] + uploaded
                audit(db.session, current_user.id, 'product_details', 'products', product.id)
                db.session.commit()
            except (ImageStorageError, SQLAlchemyError) as exc:
                db.session.rollback()
                for url in uploaded:
                    delete_product_image(url)
                error = str(exc) if isinstance(exc, ImageStorageError) else 'Chưa thể lưu bộ ảnh. Tải lại trang và thử lại.'
            else:
                for url in removed:
                    delete_product_image(url)
                flash('Đã lưu thông số và bộ ảnh.', 'success')
                return redirect(url_for('products.detail', record_id=product.id), code=303)
    return render_template('features/product_details.html', product=product, fields=fields, values=values,
                           error=error), 422 if error else 200
