"""Setup Builder storefront, client saved setups, public share views, and featured preset management."""
from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.auth.permissions import business_required, client_required
from app.extensions import db
from app.models import AuditLog, Category, Product, SavedSetup, SavedSetupItem
from app.models.base import utc_now
from app.services.image_storage import product_image_src
from app.services.setup_service import (
    MAX_QTY_PER_ITEM,
    MAX_SAVED_SETUPS_PER_USER,
    MAX_SETUP_ITEMS,
    SHARE_CODE_RE,
    SetupValidationError,
    active_categories,
    build_query_items,
    featured_setups_summary,
    format_vnd,
    generate_share_code,
    hydrate_setup,
    merge_setup_into_cart,
    normalize_session_setup,
    parse_budget,
    parse_product_id,
    parse_quantity,
    parse_query_items,
    product_top_specs,
    replace_setup_items,
    save_client_setup,
    validate_active_item_map,
)
from app.shop.routes import _cart, _cart_summary

blueprint = Blueprint("setup", __name__)


def _client_ip() -> str | None:
    return (request.remote_addr or "")[:45] or None


def _can_view_setup(setup: SavedSetup) -> bool:
    if setup.is_public:
        return True
    if not current_user.is_authenticated:
        return False
    if setup.user_id == current_user.id:
        return True
    if current_user.role == "admin":
        return True
    if setup.is_featured and current_user.role == "staff" and current_user.has_permission("content"):
        return True
    return False


def _flash_cart_merge_result(result: dict) -> bool:
    added = result["added"]
    capped = result["capped"]
    skipped = result["skipped"]
    if not added:
        reasons = "; ".join(f"{name} ({reason})" for name, reason in skipped[:4])
        flash(f"Chưa thể thêm sản phẩm nào vào giỏ hàng. {reasons}.", "warning")
        return False
    parts = [f"Đã thêm {len(added)} mã sản phẩm vào giỏ hàng."]
    if capped:
        cap_text = ", ".join(f"{name}: thêm {got}/{want}" for name, got, want in capped[:3])
        parts.append(f"Điều chỉnh theo tồn khả dụng/giới hạn giỏ: {cap_text}.")
    if skipped:
        skip_text = ", ".join(f"{name} ({reason})" for name, reason in skipped[:3])
        if len(skipped) > 3:
            skip_text += f" và {len(skipped) - 3} món khác"
        parts.append(f"Bỏ qua {len(skipped)} món không sẵn sàng: {skip_text}.")
    category = "warning" if (capped or skipped) else "success"
    flash(" ".join(parts), category)
    return True


def _public_url(path: str) -> str:
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    return f"{base}{path}" if base else path


def _serialize_builder_state(draft: dict) -> dict:
    budget = parse_budget(draft["budget"]) if draft.get("budget") else None
    hydrated = hydrate_setup(draft["items"], budget, include_empty_categories=True)
    share_query = build_query_items(draft["items"])
    share_url = ""
    if share_query:
        params = {"items": share_query}
        if budget is not None:
            params["budget"] = str(int(budget))
        share_url = _public_url(url_for("setup.builder", **params))
    return {
        "sku_count": hydrated["sku_count"],
        "unit_count": hydrated["unit_count"],
        "max_items": MAX_SETUP_ITEMS,
        "grand_total_display": hydrated["grand_total_display"],
        "ready_count": hydrated["ready_count"],
        "issue_count": hydrated["issue_count"],
        "budget": str(int(budget)) if budget is not None else "",
        "budget_display": hydrated["budget_display"],
        "budget_percent": hydrated["budget_percent"],
        "budget_ratio": hydrated["budget_ratio"],
        "over_budget": hydrated["over_budget"],
        "budget_diff_abs_display": hydrated["budget_diff_abs_display"],
        "share_url": share_url,
        "items": [
            {
                "product_id": line["product_id"],
                "category_id": line["product"].category_id,
                "name": line["product"].name,
                "sku": line["product"].sku,
                "brand": line["product"].brand or "",
                "quantity": line["quantity"],
                "unit_price_display": format_vnd(line["unit_price"]),
                "line_total_display": format_vnd(line["line_total"]),
                "available_quantity": line["available_quantity"],
                "state": line["state"],
                "state_label": line["state_label"],
                "image": line["image"],
                "url": url_for("shop.product_detail", product_id=line["product_id"]) if line["product"].is_active else "",
            }
            for line in hydrated["lines"]
        ],
    }


@blueprint.get("/setup")
def builder():
    draft = normalize_session_setup(session.get("setup"))
    if request.args.get("items"):
        imported = parse_query_items(request.args.get("items"))
        if imported:
            draft["items"] = imported
            draft["editing_id"] = None
            raw_budget = request.args.get("budget", "").strip()
            if raw_budget:
                try:
                    draft["budget"] = str(int(parse_budget(raw_budget)))
                except SetupValidationError:
                    draft["budget"] = None
            session["setup"] = draft
            flash("Đã nạp danh sách cấu hình từ liên kết chia sẻ vào trình dựng.", "info")

    editing_setup = None
    if draft["editing_id"] and current_user.is_authenticated and current_user.role == "client":
        editing_setup = db.session.scalar(
            select(SavedSetup).where(
                SavedSetup.id == draft["editing_id"],
                SavedSetup.user_id == current_user.id,
                SavedSetup.is_featured.is_(False),
            )
        )
        if not editing_setup:
            draft["editing_id"] = None
            session["setup"] = draft

    budget = parse_budget(draft["budget"]) if draft.get("budget") else None
    hydrated = hydrate_setup(draft["items"], budget, include_empty_categories=True)
    presets = featured_setups_summary(limit=6)
    brands = db.session.scalars(
        select(Product.brand)
        .where(Product.is_active.is_(True), Product.brand.is_not(None), Product.brand != "")
        .distinct()
        .order_by(Product.brand.asc())
    ).all()

    share_query = build_query_items(draft["items"])
    guest_share_url = ""
    if share_query:
        params = {"items": share_query}
        if budget is not None:
            params["budget"] = str(int(budget))
        guest_share_url = _public_url(url_for("setup.builder", **params))

    return render_template(
        "setup/builder.html",
        draft=draft,
        editing_setup=editing_setup,
        hydrated=hydrated,
        presets=presets,
        brands=brands,
        guest_share_url=guest_share_url,
        max_items=MAX_SETUP_ITEMS,
        max_qty=MAX_QTY_PER_ITEM,
    )


@blueprint.get("/setup/catalog")
def catalog_picker():
    category_raw = request.args.get("category_id", "").strip()
    q = request.args.get("q", "").strip()
    brand = request.args.get("brand", "").strip()
    sort = request.args.get("sort", "name").strip()
    in_stock = request.args.get("in_stock") == "1"

    if len(q) > 120 or len(brand) > 100 or sort not in {"name", "price_asc", "price_desc", "newest"}:
        abort(400)

    query = select(Product).where(Product.is_active.is_(True)).options(selectinload(Product.category))
    if category_raw:
        if not category_raw.isascii() or not category_raw.isdigit() or len(category_raw) > 20 or int(category_raw) < 1:
            abort(400)
        query = query.where(Product.category_id == int(category_raw))
    if q:
        query = query.where(
            or_(
                Product.name.contains(q, autoescape=True),
                Product.sku.contains(q, autoescape=True),
                Product.brand.contains(q, autoescape=True),
                Product.model.contains(q, autoescape=True),
            )
        )
    if brand:
        query = query.where(Product.brand == brand)
    if in_stock:
        query = query.where(Product.available_quantity > 0)

    order_by = {
        "name": Product.name.asc(),
        "price_asc": Product.selling_price.asc(),
        "price_desc": Product.selling_price.desc(),
        "newest": Product.id.desc(),
    }[sort]

    products = db.session.scalars(query.order_by(order_by, Product.id.asc()).limit(40)).all()
    draft = normalize_session_setup(session.get("setup"))
    selected = draft["items"]

    return jsonify(
        {
            "products": [
                {
                    "id": p.id,
                    "sku": p.sku,
                    "name": p.name,
                    "brand": p.brand or "",
                    "model": p.model or "",
                    "category_id": p.category_id,
                    "category_name": p.category.name if p.category else "",
                    "selling_price": float(p.selling_price),
                    "price_display": format_vnd(p.selling_price),
                    "available_quantity": p.available_quantity,
                    "warranty_months": p.warranty_months if p.warranty_enabled else None,
                    "image": product_image_src(p),
                    "url": url_for("shop.product_detail", product_id=p.id),
                    "selected_qty": selected.get(str(p.id), 0),
                    "specs": [{"label": lbl, "value": val} for lbl, val in product_top_specs(p, limit=3)],
                }
                for p in products
            ]
        }
    )


@blueprint.post("/setup/items")
def update_items():
    action = request.form.get("action", "add").strip()
    draft = normalize_session_setup(session.get("setup"))
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    try:
        if action == "budget":
            preset = request.form.get("budget_preset")
            if preset == "clear":
                draft["budget"] = None
            elif preset is not None:
                parsed = parse_budget(preset)
                draft["budget"] = str(int(parsed)) if parsed is not None else None
            else:
                parsed = parse_budget(request.form.get("budget"))
                draft["budget"] = str(int(parsed)) if parsed is not None else None
        elif action == "add":
            pid = parse_product_id(request.form.get("product_id"))
            qty = parse_quantity(request.form.get("quantity", "1"))
            product = db.session.scalar(select(Product).where(Product.id == pid, Product.is_active.is_(True)))
            if not product:
                raise SetupValidationError("Sản phẩm không tồn tại hoặc đã ngừng kinh doanh.", 404)
            key = str(product.id)
            if key not in draft["items"] and len(draft["items"]) >= MAX_SETUP_ITEMS:
                raise SetupValidationError(f"Mỗi bộ cấu hình chọn tối đa {MAX_SETUP_ITEMS} mã sản phẩm.")
            new_qty = min(MAX_QTY_PER_ITEM, draft["items"].get(key, 0) + qty)
            draft["items"][key] = new_qty
        elif action == "set":
            pid = parse_product_id(request.form.get("product_id"))
            qty = parse_quantity(request.form.get("quantity"), allow_zero=True)
            key = str(pid)
            if qty == 0:
                draft["items"].pop(key, None)
            else:
                product = db.session.scalar(select(Product).where(Product.id == pid, Product.is_active.is_(True)))
                if not product:
                    raise SetupValidationError("Sản phẩm không tồn tại hoặc đã ngừng kinh doanh.", 404)
                if key not in draft["items"] and len(draft["items"]) >= MAX_SETUP_ITEMS:
                    raise SetupValidationError(f"Mỗi bộ cấu hình chọn tối đa {MAX_SETUP_ITEMS} mã sản phẩm.")
                draft["items"][key] = qty
        elif action == "remove":
            pid = parse_product_id(request.form.get("product_id"))
            draft["items"].pop(str(pid), None)
        else:
            raise SetupValidationError("Thao tác không hợp lệ.", 400)
    except SetupValidationError as err:
        if is_ajax:
            return jsonify({"error": err.message, "state": _serialize_builder_state(draft)}), err.status
        flash(err.message, "warning")
        return redirect(url_for("setup.builder"), code=303)

    session["setup"] = draft
    if is_ajax:
        return jsonify({"ok": True, "state": _serialize_builder_state(draft)})
    return redirect(url_for("setup.builder"), code=303)


@blueprint.post("/setup/clear")
def clear_draft():
    session["setup"] = {"items": {}, "budget": None, "title": "", "description": "", "editing_id": None}
    flash("Đã làm mới bản nháp cấu hình.", "info")
    return redirect(url_for("setup.builder"), code=303)


@blueprint.post("/setup/add-to-cart")
def add_draft_to_cart():
    draft = normalize_session_setup(session.get("setup"))
    if not draft["items"]:
        flash("Bạn chưa chọn sản phẩm nào trong cấu hình.", "warning")
        return redirect(url_for("setup.builder"), code=303)
    result = merge_setup_into_cart(_cart(), draft["items"])
    session["cart"] = result["cart"]
    ok = _flash_cart_merge_result(result)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": ok, "cart": _cart_summary(result["cart"]), "added": len(result["added"]), "skipped": len(result["skipped"])})
    return redirect(url_for("shop.cart") if ok else url_for("setup.builder"), code=303)


@blueprint.post("/setup/save")
@client_required
def save_draft():
    draft = normalize_session_setup(session.get("setup"))
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    raw_budget = request.form.get("budget")
    if raw_budget is None:
        raw_budget = draft.get("budget")
    save_as_new = request.form.get("save_as_new") == "1"
    editing_id = None if save_as_new else draft.get("editing_id")

    try:
        budget = parse_budget(raw_budget)
        setup = save_client_setup(
            current_user.id,
            title,
            description,
            budget,
            draft["items"],
            editing_id=editing_id,
            ip_address=_client_ip(),
        )
        db.session.commit()
    except SetupValidationError as err:
        db.session.rollback()
        flash(err.message, "warning")
        return redirect(url_for("setup.builder"), code=303)

    draft["title"] = setup.title
    draft["description"] = setup.description or ""
    draft["budget"] = str(int(setup.budget_amount)) if setup.budget_amount is not None else None
    draft["editing_id"] = setup.id
    session["setup"] = draft
    flash(f"Đã lưu cấu hình “{setup.title}” vào tài khoản của bạn.", "success")
    return redirect(url_for("setup.account_setups"), code=303)


@blueprint.get("/setup/s/<string:share_code>")
def view_shared(share_code):
    if not SHARE_CODE_RE.fullmatch(share_code):
        abort(404)
    setup = db.session.scalar(
        select(SavedSetup)
        .where(SavedSetup.share_code == share_code)
        .options(selectinload(SavedSetup.items).selectinload(SavedSetupItem.product).selectinload(Product.category))
    )
    if not setup or not _can_view_setup(setup):
        abort(404)
    item_map = {str(item.product_id): item.quantity for item in setup.items}
    hydrated = hydrate_setup(item_map, setup.budget_amount, include_empty_categories=False)
    is_owner = bool(current_user.is_authenticated and setup.user_id == current_user.id)
    share_url = _public_url(url_for("setup.view_shared", share_code=setup.share_code))
    return render_template(
        "setup/share.html",
        setup=setup,
        hydrated=hydrated,
        is_owner=is_owner,
        share_url=share_url,
    )


@blueprint.post("/setup/s/<string:share_code>/load")
def load_shared(share_code):
    if not SHARE_CODE_RE.fullmatch(share_code):
        abort(404)
    setup = db.session.scalar(
        select(SavedSetup)
        .where(SavedSetup.share_code == share_code)
        .options(selectinload(SavedSetup.items).selectinload(SavedSetupItem.product))
    )
    if not setup or not _can_view_setup(setup):
        abort(404)
    active_items = {str(item.product_id): item.quantity for item in setup.items if item.product and item.product.is_active}
    session["setup"] = {
        "items": active_items,
        "budget": str(int(setup.budget_amount)) if setup.budget_amount is not None else None,
        "title": f"{setup.title} (tùy biến)" if not (current_user.is_authenticated and setup.user_id == current_user.id and not setup.is_featured) else setup.title,
        "description": setup.description or "",
        "editing_id": setup.id if (current_user.is_authenticated and current_user.role == "client" and setup.user_id == current_user.id and not setup.is_featured) else None,
    }
    dropped = len(setup.items) - len(active_items)
    if dropped:
        flash(f"Đã mở “{setup.title}” vào trình dựng (bỏ qua {dropped} sản phẩm ngừng kinh doanh).", "info")
    else:
        flash(f"Đã mở “{setup.title}” vào trình dựng để bạn tùy biến.", "success")
    return redirect(url_for("setup.builder"), code=303)


@blueprint.post("/setup/s/<string:share_code>/add-to-cart")
def add_shared_to_cart(share_code):
    if not SHARE_CODE_RE.fullmatch(share_code):
        abort(404)
    setup = db.session.scalar(
        select(SavedSetup)
        .where(SavedSetup.share_code == share_code)
        .options(selectinload(SavedSetup.items))
    )
    if not setup or not _can_view_setup(setup):
        abort(404)
    item_map = {str(item.product_id): item.quantity for item in setup.items}
    result = merge_setup_into_cart(_cart(), item_map)
    session["cart"] = result["cart"]
    ok = _flash_cart_merge_result(result)
    return redirect(url_for("shop.cart") if ok else url_for("setup.view_shared", share_code=share_code), code=303)


# --- Client Account Saved Setups ---


def _owned_client_setup(setup_id: int) -> SavedSetup:
    setup = db.session.scalar(
        select(SavedSetup)
        .where(SavedSetup.id == setup_id, SavedSetup.user_id == current_user.id, SavedSetup.is_featured.is_(False))
        .options(selectinload(SavedSetup.items).selectinload(SavedSetupItem.product).selectinload(Product.category))
    )
    if not setup:
        abort(404)
    return setup


@blueprint.get("/account/setups")
@client_required
def account_setups():
    setups = db.session.scalars(
        select(SavedSetup)
        .where(SavedSetup.user_id == current_user.id, SavedSetup.is_featured.is_(False))
        .options(selectinload(SavedSetup.items).selectinload(SavedSetupItem.product).selectinload(Product.category))
        .order_by(SavedSetup.updated_at.desc(), SavedSetup.id.desc())
    ).all()
    rows = []
    for setup in setups:
        item_map = {str(item.product_id): item.quantity for item in setup.items}
        hydrated = hydrate_setup(item_map, setup.budget_amount, include_empty_categories=False)
        share_url = _public_url(url_for("setup.view_shared", share_code=setup.share_code)) if setup.is_public and setup.share_code else ""
        rows.append({"setup": setup, "summary": hydrated, "share_url": share_url})
    return render_template("setup/account_list.html", rows=rows, max_saved=MAX_SAVED_SETUPS_PER_USER)


@blueprint.post("/account/setups/<int:setup_id>/load")
@client_required
def account_load_setup(setup_id):
    setup = _owned_client_setup(setup_id)
    active_items = {str(item.product_id): item.quantity for item in setup.items if item.product and item.product.is_active}
    session["setup"] = {
        "items": active_items,
        "budget": str(int(setup.budget_amount)) if setup.budget_amount is not None else None,
        "title": setup.title,
        "description": setup.description or "",
        "editing_id": setup.id,
    }
    flash(f"Đang chỉnh sửa cấu hình “{setup.title}”.", "info")
    return redirect(url_for("setup.builder"), code=303)


@blueprint.post("/account/setups/<int:setup_id>/add-to-cart")
@client_required
def account_add_setup_to_cart(setup_id):
    setup = _owned_client_setup(setup_id)
    item_map = {str(item.product_id): item.quantity for item in setup.items}
    result = merge_setup_into_cart(_cart(), item_map)
    session["cart"] = result["cart"]
    ok = _flash_cart_merge_result(result)
    return redirect(url_for("shop.cart") if ok else url_for("setup.account_setups"), code=303)


@blueprint.post("/account/setups/<int:setup_id>/share")
@client_required
def account_toggle_share(setup_id):
    setup = _owned_client_setup(setup_id)
    rotate = request.form.get("rotate") == "1"
    if rotate:
        setup.is_public = True
        setup.share_code = generate_share_code()
        message = f"Đã tạo lại liên kết chia sẻ mới cho “{setup.title}” (liên kết cũ đã hết hiệu lực)."
    else:
        setup.is_public = not setup.is_public
        if setup.is_public and not setup.share_code:
            setup.share_code = generate_share_code()
        message = (
            f"Đã bật chia sẻ công khai cho “{setup.title}”."
            if setup.is_public
            else f"Đã chuyển “{setup.title}” về chế độ riêng tư."
        )
    setup.updated_at = utc_now()
    db.session.add(
        AuditLog(
            user_id=current_user.id,
            action="setup_share_rotate" if rotate else ("setup_share_on" if setup.is_public else "setup_share_off"),
            entity_type="saved_setups",
            entity_id=setup.id,
            description=setup.title,
            ip_address=_client_ip(),
        )
    )
    db.session.commit()
    flash(message, "success")
    return redirect(url_for("setup.account_setups"), code=303)


@blueprint.post("/account/setups/<int:setup_id>/duplicate")
@client_required
def account_duplicate_setup(setup_id):
    source = _owned_client_setup(setup_id)
    count = db.session.scalar(
        select(db.func.count()).select_from(SavedSetup).where(
            SavedSetup.user_id == current_user.id, SavedSetup.is_featured.is_(False)
        )
    ) or 0
    if count >= MAX_SAVED_SETUPS_PER_USER:
        flash(f"Mỗi tài khoản lưu tối đa {MAX_SAVED_SETUPS_PER_USER} cấu hình.", "warning")
        return redirect(url_for("setup.account_setups"), code=303)
    copy_title = (source.title[:138] + " (Bản sao)") if len(source.title) > 138 else f"{source.title} (Bản sao)"
    clone = SavedSetup(
        user_id=current_user.id,
        title=copy_title,
        description=source.description,
        budget_amount=source.budget_amount,
        is_public=False,
        is_featured=False,
    )
    db.session.add(clone)
    db.session.flush()
    for item in source.items:
        clone.items.append(SavedSetupItem(product_id=item.product_id, quantity=item.quantity))
    db.session.add(
        AuditLog(
            user_id=current_user.id,
            action="setup_duplicate",
            entity_type="saved_setups",
            entity_id=clone.id,
            description=f"Nhân bản từ #{source.id}",
            ip_address=_client_ip(),
        )
    )
    db.session.commit()
    flash(f"Đã nhân bản thành “{clone.title}”.", "success")
    return redirect(url_for("setup.account_setups"), code=303)


@blueprint.post("/account/setups/<int:setup_id>/delete")
@client_required
def account_delete_setup(setup_id):
    setup = _owned_client_setup(setup_id)
    title = setup.title
    sid = setup.id
    db.session.delete(setup)
    db.session.add(
        AuditLog(
            user_id=current_user.id,
            action="setup_delete",
            entity_type="saved_setups",
            entity_id=sid,
            description=title,
            ip_address=_client_ip(),
        )
    )
    db.session.commit()
    draft = normalize_session_setup(session.get("setup"))
    if draft.get("editing_id") == sid:
        draft["editing_id"] = None
        session["setup"] = draft
    flash(f"Đã xóa cấu hình “{title}”.", "info")
    return redirect(url_for("setup.account_setups"), code=303)


# --- Business Workspace Featured Preset Setups (Admin + Staff with 'content') ---


def _featured_setup_or_404(setup_id: int) -> SavedSetup:
    setup = db.session.scalar(
        select(SavedSetup)
        .where(SavedSetup.id == setup_id, SavedSetup.is_featured.is_(True))
        .options(selectinload(SavedSetup.items).selectinload(SavedSetupItem.product).selectinload(Product.category))
    )
    if not setup:
        abort(404)
    return setup


def _parse_business_items() -> dict[str, int]:
    pids = request.form.getlist("product_id")
    qtys = request.form.getlist("quantity")
    items: dict[str, int] = {}
    for raw_pid, raw_qty in zip(pids, qtys):
        if not raw_pid.strip():
            continue
        pid = parse_product_id(raw_pid)
        qty = parse_quantity(raw_qty or "1")
        key = str(pid)
        if key in items:
            items[key] = min(MAX_QTY_PER_ITEM, items[key] + qty)
        else:
            if len(items) >= MAX_SETUP_ITEMS:
                raise SetupValidationError(f"Mỗi bộ cấu hình mẫu chứa tối đa {MAX_SETUP_ITEMS} mã sản phẩm.")
            items[key] = qty
    return validate_active_item_map(items)


@blueprint.get("/business/setups")
@business_required
def business_list():
    setups = db.session.scalars(
        select(SavedSetup)
        .where(SavedSetup.is_featured.is_(True))
        .options(
            selectinload(SavedSetup.user),
            selectinload(SavedSetup.items).selectinload(SavedSetupItem.product).selectinload(Product.category),
        )
        .order_by(SavedSetup.is_public.desc(), SavedSetup.updated_at.desc(), SavedSetup.id.desc())
    ).all()
    rows = []
    for setup in setups:
        item_map = {str(item.product_id): item.quantity for item in setup.items}
        hydrated = hydrate_setup(item_map, setup.budget_amount, include_empty_categories=False)
        rows.append({"setup": setup, "summary": hydrated})
    return render_template("setup/business_list.html", rows=rows, active_page="setups")


@blueprint.route("/business/setups/new", methods=["GET", "POST"])
@blueprint.route("/business/setups/<int:setup_id>/edit", methods=["GET", "POST"])
@business_required
def business_edit(setup_id=None):
    setup = _featured_setup_or_404(setup_id) if setup_id is not None else None
    products = db.session.scalars(
        select(Product)
        .where(Product.is_active.is_(True))
        .options(selectinload(Product.category))
        .order_by(Product.category_id.asc(), Product.name.asc())
    ).all()
    error = None
    form_values = {
        "title": setup.title if setup else "",
        "description": setup.description or "" if setup else "",
        "budget": str(int(setup.budget_amount)) if (setup and setup.budget_amount is not None) else "",
        "is_public": setup.is_public if setup else True,
        "lines": [(item.product_id, item.quantity) for item in setup.items] if setup else [],
    }

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        raw_budget = request.form.get("budget", "").strip()
        is_public = request.form.get("is_public") == "1"
        raw_pids = request.form.getlist("product_id")
        raw_qtys = request.form.getlist("quantity")
        form_values = {
            "title": title,
            "description": description,
            "budget": raw_budget,
            "is_public": is_public,
            "lines": [
                (int(p) if p.isdigit() else 0, int(q) if q.isdigit() else 1)
                for p, q in zip(raw_pids, raw_qtys)
                if p.strip()
            ],
        }
        try:
            if not 1 <= len(title) <= 150:
                raise SetupValidationError("Tên bộ cấu hình mẫu cần từ 1 đến 150 ký tự.")
            budget = parse_budget(raw_budget)
            item_map = _parse_business_items()
            if setup is None:
                setup = SavedSetup(
                    user_id=current_user.id,
                    title=title,
                    description=description[:500] or None,
                    budget_amount=budget,
                    is_public=is_public,
                    is_featured=True,
                    share_code=generate_share_code(),
                )
                db.session.add(setup)
                db.session.flush()
                action = "setup_featured_create"
            else:
                setup.title = title
                setup.description = description[:500] or None
                setup.budget_amount = budget
                setup.is_public = is_public
                if not setup.share_code:
                    setup.share_code = generate_share_code()
                setup.updated_at = utc_now()
                action = "setup_featured_update"
            replace_setup_items(setup, item_map)
            db.session.add(
                AuditLog(
                    user_id=current_user.id,
                    action=action,
                    entity_type="saved_setups",
                    entity_id=setup.id,
                    description=f"{setup.title} ({len(item_map)} mã, công khai={setup.is_public})",
                    ip_address=_client_ip(),
                )
            )
            db.session.commit()
            flash(f"Đã lưu bộ cấu hình mẫu “{setup.title}”.", "success")
            return redirect(url_for("setup.business_list"), code=303)
        except SetupValidationError as err:
            db.session.rollback()
            error = err.message

    return (
        render_template(
            "setup/business_form.html",
            setup=setup,
            products=products,
            form_values=form_values,
            error=error,
            active_page="setups",
            max_items=MAX_SETUP_ITEMS,
        ),
        422 if error else 200,
    )


@blueprint.post("/business/setups/<int:setup_id>/toggle")
@business_required
def business_toggle(setup_id):
    setup = _featured_setup_or_404(setup_id)
    setup.is_public = not setup.is_public
    if not setup.share_code:
        setup.share_code = generate_share_code()
    setup.updated_at = utc_now()
    db.session.add(
        AuditLog(
            user_id=current_user.id,
            action="setup_featured_toggle",
            entity_type="saved_setups",
            entity_id=setup.id,
            description=f"{setup.title} -> {'hiển thị' if setup.is_public else 'ẩn'}",
            ip_address=_client_ip(),
        )
    )
    db.session.commit()
    flash(
        f"Đã {'hiển thị trên cửa hàng' if setup.is_public else 'chuyển về nháp'} bộ mẫu “{setup.title}”.",
        "success",
    )
    return redirect(url_for("setup.business_list"), code=303)


@blueprint.post("/business/setups/<int:setup_id>/delete")
@business_required
def business_delete(setup_id):
    setup = _featured_setup_or_404(setup_id)
    title = setup.title
    sid = setup.id
    db.session.delete(setup)
    db.session.add(
        AuditLog(
            user_id=current_user.id,
            action="setup_featured_delete",
            entity_type="saved_setups",
            entity_id=sid,
            description=title,
            ip_address=_client_ip(),
        )
    )
    db.session.commit()
    flash(f"Đã xóa bộ cấu hình mẫu “{title}”.", "info")
    return redirect(url_for("setup.business_list"), code=303)
