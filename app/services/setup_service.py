"""Business logic for TechFlow Setup Builder (session drafts, saved setups, presets, partial cart merge)."""
from decimal import Decimal, InvalidOperation
import re
import secrets

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models import AuditLog, Category, Product, SavedSetup, SavedSetupItem
from app.models.base import utc_now
from app.services.image_storage import product_image_src

MAX_SETUP_ITEMS = 20
MAX_QTY_PER_ITEM = 20
MAX_SAVED_SETUPS_PER_USER = 30
MAX_PRODUCT_ID = 18446744073709551615
MAX_BUDGET = Decimal("999999999999.00")
SHARE_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")


class SetupValidationError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.message = message
        self.status = status


def format_vnd(value) -> str:
    try:
        amount = int(round(float(value)))
    except (TypeError, ValueError):
        return "0 ₫"
    return f"{amount:,}".replace(",", ".") + " ₫"


def parse_budget(raw) -> Decimal | None:
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    normalized = cleaned.replace(".", "").replace(",", "").replace(" ", "")
    if not normalized.isascii() or not normalized.isdigit() or len(normalized) > 12:
        raise SetupValidationError("Ngân sách dự kiến phải là số nguyên không âm (tối đa 12 chữ số).")
    try:
        amount = Decimal(normalized).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise SetupValidationError("Ngân sách dự kiến không hợp lệ.") from exc
    if amount < 0 or amount > MAX_BUDGET:
        raise SetupValidationError("Ngân sách dự kiến không hợp lệ.")
    return amount


def parse_quantity(raw, *, allow_zero: bool = False) -> int:
    text = str(raw if raw is not None else "").strip()
    if not text.isascii() or not text.isdigit() or len(text) > 2:
        raise SetupValidationError(f"Số lượng phải từ {0 if allow_zero else 1} đến {MAX_QTY_PER_ITEM}.")
    qty = int(text)
    minimum = 0 if allow_zero else 1
    if not minimum <= qty <= MAX_QTY_PER_ITEM:
        raise SetupValidationError(f"Số lượng phải từ {minimum} đến {MAX_QTY_PER_ITEM}.")
    return qty


def parse_product_id(raw) -> int:
    text = str(raw if raw is not None else "").strip()
    if not text.isascii() or not text.isdigit() or len(text) > 20:
        raise SetupValidationError("Mã sản phẩm không hợp lệ.")
    pid = int(text)
    if not 1 <= pid <= MAX_PRODUCT_ID:
        raise SetupValidationError("Mã sản phẩm không hợp lệ.")
    return pid


def normalize_item_map(raw) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, int] = {}
    for key, value in raw.items():
        if len(cleaned) >= MAX_SETUP_ITEMS:
            break
        k = str(key).strip()
        v = str(value).strip()
        if k.isascii() and k.isdigit() and len(k) <= 20 and v.isascii() and v.isdigit() and len(v) <= 2:
            pid, qty = int(k), int(v)
            if 1 <= pid <= MAX_PRODUCT_ID and 1 <= qty <= MAX_QTY_PER_ITEM:
                cleaned[str(pid)] = qty
    return cleaned


def normalize_session_setup(raw) -> dict:
    if not isinstance(raw, dict):
        return {"items": {}, "budget": None, "title": "", "description": "", "editing_id": None}
    items = normalize_item_map(raw.get("items", {}))
    budget_val = None
    raw_budget = raw.get("budget")
    if raw_budget is not None and str(raw_budget).strip():
        try:
            budget_val = str(int(parse_budget(raw_budget)))
        except SetupValidationError:
            budget_val = None
    title = str(raw.get("title") or "").strip()[:150]
    description = str(raw.get("description") or "").strip()[:500]
    editing_id = raw.get("editing_id")
    if not (type(editing_id) is int and 1 <= editing_id <= MAX_PRODUCT_ID):
        editing_id = None
    return {
        "items": items,
        "budget": budget_val,
        "title": title,
        "description": description,
        "editing_id": editing_id,
    }


def parse_query_items(raw: str | None) -> dict[str, int]:
    if not raw or not isinstance(raw, str) or len(raw) > 500:
        return {}
    items: dict[str, int] = {}
    for part in raw.split(","):
        token = part.strip()
        if not token or len(items) >= MAX_SETUP_ITEMS:
            continue
        if ":" in token:
            pid_part, qty_part = token.split(":", 1)
        else:
            pid_part, qty_part = token, "1"
        pid_part, qty_part = pid_part.strip(), qty_part.strip()
        if pid_part.isascii() and pid_part.isdigit() and len(pid_part) <= 20 and qty_part.isascii() and qty_part.isdigit() and len(qty_part) <= 2:
            pid, qty = int(pid_part), int(qty_part)
            if 1 <= pid <= MAX_PRODUCT_ID and 1 <= qty <= MAX_QTY_PER_ITEM:
                items[str(pid)] = qty
    return items


def build_query_items(item_map: dict[str, int]) -> str:
    return ",".join(f"{pid}:{qty}" for pid, qty in item_map.items())


def active_categories() -> list[Category]:
    return db.session.scalars(
        select(Category)
        .where(Category.is_active.is_(True), Category.products.any(Product.is_active.is_(True)))
        .order_by(Category.name.asc())
    ).all()


def product_top_specs(product: Product, limit: int = 3) -> list[tuple[str, str]]:
    specs = product.specifications if isinstance(product.specifications, dict) else {}
    fields = (product.category.specification_fields if product.category and isinstance(product.category.specification_fields, dict) else {})
    pairs: list[tuple[str, str]] = []
    for key, label in fields.items():
        val = specs.get(key)
        if val:
            pairs.append((str(label), str(val)))
            if len(pairs) >= limit:
                return pairs
    for key, val in specs.items():
        if key not in fields and val:
            pairs.append((str(key), str(val)))
            if len(pairs) >= limit:
                break
    return pairs


def hydrate_setup(item_map: dict[str, int], budget: Decimal | None = None, *, include_empty_categories: bool = True) -> dict:
    categories = active_categories() if include_empty_categories else []
    cat_stats: dict[int, tuple[int, Decimal | None]] = {}
    if categories:
        cat_ids = [c.id for c in categories]
        for cid, cnt, min_p in db.session.execute(
            select(Product.category_id, db.func.count(Product.id), db.func.min(Product.selling_price))
            .where(Product.is_active.is_(True), Product.category_id.in_(cat_ids))
            .group_by(Product.category_id)
        ):
            cat_stats[cid] = (int(cnt), min_p)
    ordered_ids = [int(pid) for pid in item_map.keys()]
    fetched = (
        db.session.scalars(
            select(Product)
            .where(Product.id.in_(ordered_ids))
            .options(selectinload(Product.category))
        ).all()
        if ordered_ids
        else []
    )
    by_id = {product.id: product for product in fetched}

    lines: list[dict] = []
    grouped: dict[int, list[dict]] = {cat.id: [] for cat in categories}
    other_lines: list[dict] = []

    grand_total = Decimal("0.00")
    available_total = Decimal("0.00")
    unit_count = 0
    ready_count = 0
    issues: list[dict] = []

    for pid in ordered_ids:
        product = by_id.get(pid)
        if not product:
            continue
        qty = item_map[str(pid)]
        avail = product.available_quantity
        line_total = product.selling_price * qty
        grand_total += line_total
        unit_count += qty

        if not product.is_active:
            state = "inactive"
            state_label = "Ngừng kinh doanh"
            issues.append({"product": product, "reason": state_label})
        elif avail <= 0:
            state = "out_of_stock"
            state_label = "Tạm hết hàng"
            issues.append({"product": product, "reason": state_label})
        elif avail < qty:
            state = "limited"
            state_label = f"Chỉ còn {avail} sẵn sàng"
            available_total += product.selling_price * avail
            ready_count += 1
            issues.append({"product": product, "reason": f"Yêu cầu {qty}, chỉ còn {avail}"})
        else:
            state = "ok"
            state_label = f"Sẵn hàng ({avail})"
            available_total += line_total
            ready_count += 1

        row = {
            "product": product,
            "product_id": product.id,
            "quantity": qty,
            "unit_price": product.selling_price,
            "line_total": line_total,
            "available_quantity": avail,
            "state": state,
            "state_label": state_label,
            "image": product_image_src(product),
            "top_specs": product_top_specs(product, limit=3),
        }
        lines.append(row)
        if product.category_id in grouped:
            grouped[product.category_id].append(row)
        else:
            other_lines.append(row)

    slots: list[dict] = []
    for cat in categories:
        cat_rows = grouped[cat.id]
        prod_count, min_price = cat_stats.get(cat.id, (0, None))
        slots.append({
            "category": cat,
            "rows": cat_rows,
            "product_count": prod_count,
            "min_price": min_price,
            "subtotal": sum((r["line_total"] for r in cat_rows), start=Decimal("0.00")),
        })
    if other_lines:
        slots.append({
            "category": None,
            "rows": other_lines,
            "product_count": 0,
            "min_price": None,
            "subtotal": sum((r["line_total"] for r in other_lines), start=Decimal("0.00")),
        })

    budget_percent = 0
    budget_ratio = 0
    over_budget = False
    budget_diff = None
    if budget is not None and budget > 0:
        budget_ratio = int(round((grand_total / budget) * 100))
        budget_percent = min(100, max(0, budget_ratio))
        budget_diff = budget - grand_total
        over_budget = grand_total > budget
    elif budget is not None and budget == 0:
        over_budget = grand_total > 0
        budget_percent = 100 if grand_total > 0 else 0
        budget_ratio = 100 if grand_total > 0 else 0
        budget_diff = -grand_total

    return {
        "slots": slots,
        "lines": lines,
        "sku_count": len(lines),
        "unit_count": unit_count,
        "grand_total": grand_total,
        "grand_total_display": format_vnd(grand_total),
        "available_total": available_total,
        "ready_count": ready_count,
        "issue_count": len(issues),
        "issues": issues,
        "budget": budget,
        "budget_display": format_vnd(budget) if budget is not None else None,
        "budget_percent": budget_percent,
        "budget_ratio": budget_ratio,
        "over_budget": over_budget,
        "budget_diff": budget_diff,
        "budget_diff_abs_display": format_vnd(abs(budget_diff)) if budget_diff is not None else None,
    }


def merge_setup_into_cart(cart: dict[str, int], item_map: dict[str, int]) -> dict:
    """Partial add-to-cart: adds all available items within cart bounds (<=20 SKUs, <=20/SKU)."""
    new_cart = dict(cart)
    ordered_ids = [int(pid) for pid in item_map.keys()]
    products = (
        {
            p.id: p
            for p in db.session.scalars(select(Product).where(Product.id.in_(ordered_ids))).all()
        }
        if ordered_ids
        else {}
    )
    added: list[tuple[str, int]] = []
    capped: list[tuple[str, int, int]] = []
    skipped: list[tuple[str, str]] = []

    for pid in ordered_ids:
        key = str(pid)
        req_qty = item_map[key]
        product = products.get(pid)
        if not product:
            skipped.append((f"Mã #{pid}", "không còn tồn tại"))
            continue
        if not product.is_active:
            skipped.append((product.name, "đã ngừng kinh doanh"))
            continue
        avail = product.available_quantity
        if avail <= 0:
            skipped.append((product.name, "tạm hết hàng"))
            continue
        if len(new_cart) >= MAX_SETUP_ITEMS and key not in new_cart:
            skipped.append((product.name, f"giỏ hàng đã đạt tối đa {MAX_SETUP_ITEMS} mã sản phẩm"))
            continue
        existing = new_cart.get(key, 0)
        cap = min(MAX_QTY_PER_ITEM, avail)
        space = cap - existing
        if space <= 0:
            skipped.append((product.name, f"đã đạt tối đa trong giỏ ({cap})"))
            continue
        add_qty = min(req_qty, space)
        new_cart[key] = existing + add_qty
        added.append((product.name, add_qty))
        if add_qty < req_qty:
            capped.append((product.name, add_qty, req_qty))

    return {"cart": new_cart, "added": added, "capped": capped, "skipped": skipped}


def generate_share_code() -> str:
    for _ in range(12):
        candidate = secrets.token_urlsafe(9)
        if db.session.scalar(select(SavedSetup.id).where(SavedSetup.share_code == candidate)) is None:
            return candidate
    raise SetupValidationError("Chưa thể tạo mã chia sẻ. Vui lòng thử lại.", 503)


def validate_active_item_map(item_map: dict[str, int]) -> dict[str, int]:
    cleaned = normalize_item_map(item_map)
    if not cleaned:
        raise SetupValidationError("Cấu hình cần có ít nhất 1 sản phẩm.")
    pids = [int(pid) for pid in cleaned.keys()]
    existing_ids = set(db.session.scalars(select(Product.id).where(Product.id.in_(pids), Product.is_active.is_(True))).all())
    valid = {pid: qty for pid, qty in cleaned.items() if int(pid) in existing_ids}
    if not valid:
        raise SetupValidationError("Không có sản phẩm đang kinh doanh nào trong cấu hình.")
    return valid


def replace_setup_items(setup: SavedSetup, item_map: dict[str, int]) -> None:
    setup.items.clear()
    db.session.flush()
    for pid_str, qty in item_map.items():
        setup.items.append(SavedSetupItem(product_id=int(pid_str), quantity=qty))


def save_client_setup(
    user_id: int,
    title: str,
    description: str | None,
    budget: Decimal | None,
    item_map: dict[str, int],
    *,
    editing_id: int | None = None,
    ip_address: str | None = None,
) -> SavedSetup:
    clean_title = (title or "").strip()
    if not 1 <= len(clean_title) <= 150:
        raise SetupValidationError("Tên cấu hình cần từ 1 đến 150 ký tự.")
    clean_desc = (description or "").strip()[:500] or None
    valid_items = validate_active_item_map(item_map)

    setup = None
    if editing_id is not None:
        setup = db.session.scalar(
            select(SavedSetup)
            .where(SavedSetup.id == editing_id, SavedSetup.user_id == user_id, SavedSetup.is_featured.is_(False))
            .options(selectinload(SavedSetup.items))
        )
    if setup is None:
        count = db.session.scalar(
            select(db.func.count()).select_from(SavedSetup).where(
                SavedSetup.user_id == user_id, SavedSetup.is_featured.is_(False)
            )
        ) or 0
        if count >= MAX_SAVED_SETUPS_PER_USER:
            raise SetupValidationError(f"Mỗi tài khoản lưu tối đa {MAX_SAVED_SETUPS_PER_USER} cấu hình. Hãy xóa bớt trước khi lưu mới.")
        setup = SavedSetup(
            user_id=user_id,
            title=clean_title,
            description=clean_desc,
            budget_amount=budget,
            is_public=False,
            is_featured=False,
        )
        db.session.add(setup)
        db.session.flush()
        action = "setup_create"
    else:
        setup.title = clean_title
        setup.description = clean_desc
        setup.budget_amount = budget
        setup.updated_at = utc_now()
        action = "setup_update"

    replace_setup_items(setup, valid_items)
    db.session.add(
        AuditLog(
            user_id=user_id,
            action=action,
            entity_type="saved_setups",
            entity_id=setup.id,
            description=f"{setup.title} ({len(valid_items)} mã)",
            ip_address=ip_address,
        )
    )
    return setup


def featured_setups_summary(limit: int = 6) -> list[dict]:
    setups = db.session.scalars(
        select(SavedSetup)
        .where(SavedSetup.is_featured.is_(True), SavedSetup.is_public.is_(True))
        .options(selectinload(SavedSetup.items).selectinload(SavedSetupItem.product).selectinload(Product.category))
        .order_by(SavedSetup.updated_at.desc(), SavedSetup.id.desc())
        .limit(limit)
    ).all()
    summaries = []
    for setup in setups:
        item_map = {str(item.product_id): item.quantity for item in setup.items}
        hydrated = hydrate_setup(item_map, setup.budget_amount, include_empty_categories=False)
        summaries.append({
            "setup": setup,
            "summary": hydrated,
            "preview_images": [line["image"] for line in hydrated["lines"][:4]],
            "item_names": [line["product"].name for line in hydrated["lines"][:4]],
        })
    return summaries
