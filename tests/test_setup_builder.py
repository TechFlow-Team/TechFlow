"""Integration tests for TechFlow Setup Builder on isolated MySQL 8."""
from decimal import Decimal
import secrets

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import AuditLog, Category, Product, SavedSetup, SavedSetupItem
from test_auth import auth_client, csrf
from test_backlog import as_user, people, post


def _make_products(base_cat_id: int) -> dict[str, Product]:
    suffix = secrets.token_hex(5)
    other_cat = Category(code=f"SET-CAT-{suffix}", name=f"Màn hình Setup {suffix}", is_active=True)
    db.session.add(other_cat)
    db.session.flush()

    same_cat_second = Product(
        sku=f"SET-SAME-{suffix}",
        name=f"RAM DDR5 Setup {suffix}",
        category_id=base_cat_id,
        brand="TechFlow",
        purchase_price=Decimal("1000000.00"),
        selling_price=Decimal("1500000.00"),
        stock_quantity=2,
        reserved_quantity=0,
        is_active=True,
    )
    out_of_stock = Product(
        sku=f"SET-OOS-{suffix}",
        name=f"Màn hình Hết Hàng {suffix}",
        category_id=other_cat.id,
        brand="TechFlow",
        purchase_price=Decimal("2000000.00"),
        selling_price=Decimal("3000000.00"),
        stock_quantity=5,
        reserved_quantity=5,  # available_quantity == 0
        is_active=True,
    )
    in_stock_other = Product(
        sku=f"SET-MON-{suffix}",
        name=f"Màn hình 27 inch {suffix}",
        category_id=other_cat.id,
        brand="Dell",
        purchase_price=Decimal("4000000.00"),
        selling_price=Decimal("5500000.00"),
        stock_quantity=10,
        reserved_quantity=2,  # available_quantity == 8
        warranty_enabled=True,
        warranty_months=24,
        is_active=True,
    )
    db.session.add_all([same_cat_second, out_of_stock, in_stock_other])
    db.session.commit()
    return {
        "same_second": same_cat_second,
        "oos": out_of_stock,
        "other_ok": in_stock_other,
        "other_cat": other_cat,
    }


def _xhr_post(client, path, source="/setup", **data):
    token = csrf(client, source)
    return client.post(
        path,
        data={"csrf_token": token, **data},
        headers={"X-Requested-With": "XMLHttpRequest", "X-CSRFToken": token},
    )


def test_guest_builder_multi_item_budget_query_and_partial_add_to_cart(auth_client, people):
    base_pid = people["catalog"]["product_id"]
    base_product = db.session.get(Product, base_pid)
    extra = _make_products(base_product.category_id)

    page = auth_client.get("/setup")
    assert page.status_code == 200
    assert "Dựng cấu hình" in page.text

    # Catalog JSON picker filters by category and in_stock (respecting available_quantity)
    cat_all = auth_client.get(f"/setup/catalog?category_id={extra['other_cat'].id}").get_json()
    ids_all = {p["id"] for p in cat_all["products"]}
    assert extra["oos"].id in ids_all and extra["other_ok"].id in ids_all

    cat_stock = auth_client.get(f"/setup/catalog?category_id={extra['other_cat'].id}&in_stock=1").get_json()
    ids_stock = {p["id"] for p in cat_stock["products"]}
    assert extra["other_ok"].id in ids_stock and extra["oos"].id not in ids_stock

    # Add 2 products in the SAME category + 1 out-of-stock + 1 in-stock in other category
    r1 = _xhr_post(auth_client, "/setup/items", action="add", product_id=str(base_pid), quantity="1")
    assert r1.status_code == 200 and r1.get_json()["state"]["sku_count"] == 1
    r2 = _xhr_post(auth_client, "/setup/items", action="set", product_id=str(extra["same_second"].id), quantity="4")
    assert r2.status_code == 200 and r2.get_json()["state"]["sku_count"] == 2
    r3 = _xhr_post(auth_client, "/setup/items", action="add", product_id=str(extra["oos"].id), quantity="1")
    assert r3.status_code == 200
    r4 = _xhr_post(auth_client, "/setup/items", action="add", product_id=str(extra["other_ok"].id), quantity="2")
    assert r4.status_code == 200 and r4.get_json()["state"]["sku_count"] == 4

    # Set budget via preset chip even when empty budget input is submitted alongside it
    rc = post(auth_client, "/setup/items", source="/setup", action="budget", budget="", budget_preset="15000000")
    assert rc.status_code == 303
    assert "15.000.000 ₫" in auth_client.get("/setup").text

    # Set budget directly and verify native <progress> without inline style attributes
    rb = _xhr_post(auth_client, "/setup/items", action="budget", budget="10000000")
    assert rb.status_code == 200 and rb.get_json()["state"]["over_budget"] is True
    rendered = auth_client.get("/setup").text
    assert "<progress" in rendered
    assert "style=" not in rendered.split("<body", 1)[1]

    # Partial add to cart: base_pid (+1), same_second capped to 2 (avail=2 < req=4), other_ok (+2), oos skipped
    add_cart = post(auth_client, "/setup/add-to-cart", source="/setup")
    assert add_cart.status_code == 303 and add_cart.location == "/cart"
    with auth_client.session_transaction() as sess:
        cart = sess.get("cart", {})
    assert cart[str(base_pid)] == 1
    assert cart[str(extra["same_second"].id)] == 2
    assert cart[str(extra["other_ok"].id)] == 2
    assert str(extra["oos"].id) not in cart

    # Stateless guest query share link restores items & budget cleanly
    query_items = f"{base_pid}:2,{extra['other_ok'].id}:1"
    loaded = auth_client.get(f"/setup?items={query_items}&budget=25000000")
    assert loaded.status_code == 200
    assert extra["other_ok"].sku in loaded.text
    assert "25.000.000 ₫" in loaded.text


def test_client_save_privacy_share_rotate_duplicate_delete_and_ownership(auth_client, people):
    base_pid = people["catalog"]["product_id"]
    base_product = db.session.get(Product, base_pid)
    extra = _make_products(base_product.category_id)

    as_user(auth_client, people["client"])
    assert _xhr_post(auth_client, "/setup/items", action="add", product_id=str(base_pid), quantity="1").status_code == 200
    assert _xhr_post(auth_client, "/setup/items", action="add", product_id=str(extra["other_ok"].id), quantity="1").status_code == 200

    # Save setup with XSS payload in title/description; defaults to private
    save_resp = post(
        auth_client,
        "/setup/save",
        source="/setup",
        title="Bộ lập trình <script>alert(1)</script>",
        description="Ghi chú <b>riêng</b>",
        budget="20000000",
    )
    assert save_resp.status_code == 303 and save_resp.location == "/account/setups"
    setup = db.session.scalar(select(SavedSetup).where(SavedSetup.user_id == people["client"]["id"]))
    assert setup is not None and setup.is_public is False and setup.share_code is None
    assert len(setup.items) == 2

    account_page = auth_client.get("/account/setups")
    assert account_page.status_code == 200
    assert "&lt;script&gt;" in account_page.text and "<script>alert(1)</script>" not in account_page.text

    # Other client cannot load, share, duplicate, or delete someone else's setup
    as_user(auth_client, people["other"])
    for suffix in ("load", "share", "duplicate", "delete", "add-to-cart"):
        assert post(auth_client, f"/account/setups/{setup.id}/{suffix}", source="/account/setups").status_code == 404

    # Owner turns on public sharing
    as_user(auth_client, people["client"])
    assert post(auth_client, f"/account/setups/{setup.id}/share", source="/account/setups").status_code == 303
    db.session.expire_all()
    setup = db.session.get(SavedSetup, setup.id)
    assert setup.is_public is True and setup.share_code
    old_code = setup.share_code

    # Anonymous viewer can view public share link without seeing owner PII, can load and add-to-cart
    with auth_client.session_transaction() as sess:
        sess.clear()
    shared = auth_client.get(f"/setup/s/{old_code}")
    assert shared.status_code == 200
    assert extra["other_ok"].sku in shared.text
    assert people["client"]["username"] not in shared.text
    assert post(auth_client, f"/setup/s/{old_code}/load", source=f"/setup/s/{old_code}").status_code == 303
    assert post(auth_client, f"/setup/s/{old_code}/add-to-cart", source=f"/setup/s/{old_code}").status_code == 303

    # Owner rotates share code -> old code returns 404, new code returns 200
    as_user(auth_client, people["client"])
    assert post(auth_client, f"/account/setups/{setup.id}/share", source="/account/setups", rotate="1").status_code == 303
    db.session.expire_all()
    new_code = db.session.get(SavedSetup, setup.id).share_code
    assert new_code and new_code != old_code
    with auth_client.session_transaction() as sess:
        sess.clear()
    assert auth_client.get(f"/setup/s/{old_code}").status_code == 404
    assert auth_client.get(f"/setup/s/{new_code}").status_code == 200

    # Owner disables sharing -> guests get 404; owner still gets 200
    as_user(auth_client, people["client"])
    assert post(auth_client, f"/account/setups/{setup.id}/share", source="/account/setups").status_code == 303
    assert auth_client.get(f"/setup/s/{new_code}").status_code == 200
    with auth_client.session_transaction() as sess:
        sess.clear()
    assert auth_client.get(f"/setup/s/{new_code}").status_code == 404

    # Owner duplicates and deletes cleanly
    as_user(auth_client, people["client"])
    assert post(auth_client, f"/account/setups/{setup.id}/duplicate", source="/account/setups").status_code == 303
    clones = db.session.scalars(select(SavedSetup).where(SavedSetup.user_id == people["client"]["id"])).all()
    assert len(clones) == 2
    assert post(auth_client, f"/account/setups/{setup.id}/delete", source="/account/setups").status_code == 303
    db.session.expire_all()
    assert db.session.get(SavedSetup, setup.id) is None
    assert db.session.scalar(select(AuditLog.id).where(AuditLog.action == "setup_delete", AuditLog.entity_id == setup.id))


def test_featured_preset_setups_rbac_and_storefront_visibility(auth_client, people):
    base_pid = people["catalog"]["product_id"]
    base_product = db.session.get(Product, base_pid)
    extra = _make_products(base_product.category_id)

    # Client and unassigned staff (no 'content' grant) are denied 403
    as_user(auth_client, people["client"])
    assert auth_client.get("/business/setups").status_code == 403
    as_user(auth_client, people["unassigned"])
    assert auth_client.get("/business/setups").status_code == 403
    assert post(auth_client, "/business/setups/new", source="/staff/dashboard", title="Denied").status_code == 403

    # Staff with 'content' permission creates a public featured setup
    as_user(auth_client, people["staff"])
    assert auth_client.get("/business/setups").status_code == 200
    token = csrf(auth_client, "/business/setups/new")
    preset_title = f"Combo Góc Làm Việc {secrets.token_hex(4)}"
    create_resp = auth_client.post(
        "/business/setups/new",
        data={
            "csrf_token": token,
            "title": preset_title,
            "description": "Gọn nhẹ, sẵn sàng chạy mọi tác vụ văn phòng.",
            "budget": "15000000",
            "is_public": "1",
            "product_id": [str(base_pid), str(extra["other_ok"].id)],
            "quantity": ["1", "1"],
        },
    )
    assert create_resp.status_code == 303 and create_resp.location == "/business/setups"
    preset = db.session.scalar(select(SavedSetup).where(SavedSetup.is_featured.is_(True), SavedSetup.title == preset_title))
    assert preset is not None and preset.is_public is True and preset.share_code
    assert db.session.scalar(select(AuditLog.id).where(AuditLog.action == "setup_featured_create", AuditLog.entity_id == preset.id))

    # Visible to anonymous visitors on /setup and /setup/s/<share_code>
    with auth_client.session_transaction() as sess:
        sess.clear()
    assert preset_title in auth_client.get("/setup").text
    assert auth_client.get(f"/setup/s/{preset.share_code}").status_code == 200

    # Admin toggles to draft -> hidden from guests, still visible in /business/setups, then deletes
    as_user(auth_client, people["admin"])
    assert post(auth_client, f"/business/setups/{preset.id}/toggle", source="/business/setups").status_code == 303
    with auth_client.session_transaction() as sess:
        sess.clear()
    assert preset_title not in auth_client.get("/setup").text
    assert auth_client.get(f"/setup/s/{preset.share_code}").status_code == 404

    as_user(auth_client, people["admin"])
    assert post(auth_client, f"/business/setups/{preset.id}/delete", source="/business/setups").status_code == 303
    db.session.expire_all()
    assert db.session.get(SavedSetup, preset.id) is None


@pytest.mark.parametrize("path", ["/setup/items", "/setup/clear", "/setup/add-to-cart", "/setup/save", "/business/setups/new"])
def test_setup_writes_require_csrf_and_csp_headers(auth_client, people, path):
    as_user(auth_client, people["admin"] if path.startswith("/business") else people["client"])
    assert auth_client.post(path, data={"title": "no-csrf"}).status_code == 400
    page = auth_client.get("/setup")
    csp = page.headers.get("Content-Security-Policy", "")
    assert "style-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "img-src 'self' data: https:" in csp
