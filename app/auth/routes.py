import hashlib
import re
import secrets
import smtplib
from datetime import timedelta

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.auth.forms import LoginForm
from app.extensions import db
from app.models import AuditLog, User
from app.models.base import utc_now
from app.services.auth_service import authenticate
from app.services.notifications import mail_enabled, send_mail

blueprint = Blueprint("auth", __name__)


@blueprint.get("/auth/rate-limit")
def rate_limit():
    abort(429)


def safe_destination(value: str | None, role: str | None = None) -> str:
    # Keep the strict allowlist. Login sends each role only to its own workspace.
    allowed = {"/dashboard", "/admin", "/admin/dashboard", "/staff/dashboard", "/shop", "/cart",
               "/checkout", "/account/orders", "/account/profile", "/account/password"}
    if role is None:
        return value if value in allowed else url_for("dashboard.index")
    if value == "/account/password":
        return value
    if role == "client" and value in {"/shop", "/cart", "/checkout", "/account/orders", "/account/profile"}:
        return value
    default = url_for("admin.dashboard" if role == "admin" else "dashboard.staff" if role == "staff" else "shop.index")
    return default


@blueprint.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(safe_destination(None, current_user.role))
    form = LoginForm()
    destination = safe_destination(form.next.data if request.method == "POST" else request.args.get("next"))
    form.next.data = destination
    status = 200
    if form.validate_on_submit():
        try:
            user, limited = authenticate(form.identity.data, form.password.data, request.remote_addr)
        except SQLAlchemyError:
            current_app.logger.error("Authentication database unavailable")
            flash("Hiện chưa thể đăng nhập. Vui lòng thử lại sau.", "danger")
            status = 503
        else:
            if limited:
                flash("Bạn đã thử đăng nhập quá nhiều lần. Vui lòng thử lại sau 15 phút.", "warning")
                status = 429
            elif user is None:
                flash("Thông tin đăng nhập không đúng hoặc tài khoản không khả dụng.", "danger")
                status = 401
            else:
                cart = session.get("cart")
                session.clear()  # Discard pre-login state and rotate the CSRF/session payload.
                if user.role == "client" and isinstance(cart, dict) and len(cart) <= 20:
                    safe_cart = {}
                    for key, quantity in cart.items():
                        if str(key).isascii() and str(key).isdigit() and len(str(key)) <= 20 and str(quantity).isascii() and str(quantity).isdigit():
                            if 1 <= int(key) <= 18446744073709551615 and 1 <= int(quantity) <= 20:
                                safe_cart[str(int(key))] = int(quantity)
                    if safe_cart:
                        session["cart"] = safe_cart
                login_user(user, remember=False, fresh=True)
                session["auth_version"] = user.authenticated_version
                session.permanent = True
                flash("Đăng nhập thành công. Chào mừng bạn trở lại TechFlow!", "success")
                return redirect(safe_destination(destination, user.role))
    response = current_app.make_response((render_template("auth/login.html", form=form), status))
    if status == 429:
        response.headers["Retry-After"] = "900"
    return response


@blueprint.post("/logout")
@login_required
def logout():
    try:
        db.session.add(AuditLog(user_id=current_user.id, action="logout", entity_type="user",
                                entity_id=current_user.id, ip_address=request.remote_addr))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.error("Logout audit unavailable")
    logout_user()
    session.clear()
    flash("Bạn đã đăng xuất an toàn.", "success")
    return redirect(url_for("auth.login"))


def password_page(mode, message=None, status=200, token=None):
    return render_template("auth/password.html", mode=mode, message=message, token=token,
                           email_enabled=mail_enabled()), status


def reset_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


@blueprint.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "GET":
        return password_page("forgot")
    email = request.form.get("email", "").strip().lower()
    if mail_enabled() and 0 < len(email) <= 190:
        user = db.session.scalar(select(User).where(User.email == email, User.is_active.is_(True))
                                 .execution_options(populate_existing=True).with_for_update())
        now = utc_now()
        if user and (not user.password_reset_at or user.password_reset_at < now - timedelta(minutes=5)):
            token = secrets.token_urlsafe(32)
            user.password_reset_digest, user.password_reset_at = reset_digest(token), now
            db.session.commit()
            link = current_app.config["PUBLIC_BASE_URL"] + url_for("auth.reset_password", token=token)
            try:
                send_mail(email, "Đặt lại mật khẩu TechFlow", f"Liên kết dùng một lần trong 30 phút:\n{link}")
            except (OSError, ValueError, smtplib.SMTPException):
                current_app.logger.warning("TechFlow password email delivery failed")
    return password_page("forgot", "Nếu địa chỉ phù hợp, TechFlow sẽ gửi hướng dẫn đặt lại mật khẩu.")


def reset_state(user, action):
    user.session_version += 1
    user.password_reset_digest = None
    user.password_reset_at = None
    db.session.add(AuditLog(user_id=user.id, action=action, entity_type="user", entity_id=user.id))
    db.session.commit()


def set_new_password(user):
    password = request.form.get("password", "")
    if password != request.form.get("confirm_password"):
        raise ValueError("Hai mật khẩu mới phải giống nhau.")
    user.set_password(password)


@blueprint.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    token = request.args.get("token", "") if request.method == "GET" else request.form.get("token", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return password_page("invalid", "Liên kết không hợp lệ hoặc đã hết hạn.", 422)
    query = select(User).where(User.password_reset_digest == reset_digest(token), User.is_active.is_(True),
                               User.password_reset_at >= utc_now() - timedelta(minutes=30))
    user = db.session.scalar(query.execution_options(populate_existing=True).with_for_update()
                             if request.method == "POST" else query)
    if not user:
        return password_page("invalid", "Liên kết không hợp lệ hoặc đã hết hạn.", 422)
    if request.method == "POST":
        try:
            set_new_password(user)
        except ValueError as error:
            return password_page("reset", str(error), 422, token)
        reset_state(user, "password_reset")
        logout_user()
        session.clear()
        flash("Đã đặt lại mật khẩu. Vui lòng đăng nhập lại.", "success")
        return redirect(url_for("auth.login"), code=303)
    return password_page("reset", token=token)


@blueprint.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        user = db.session.scalar(select(User).where(User.id == current_user.id, User.is_active.is_(True))
                                 .execution_options(populate_existing=True).with_for_update())
        if not user or session.get("auth_version", 0) != user.session_version:
            abort(403)
        current = request.form.get("current_password", "")
        if len(current) > 128 or not user.check_password(current):
            return password_page("change", "Mật khẩu hiện tại chưa đúng.", 422)
        try:
            set_new_password(user)
        except ValueError as error:
            return password_page("change", str(error), 422)
        reset_state(user, "password_change")
        logout_user()
        session.clear()
        flash("Đã đổi mật khẩu. Vui lòng đăng nhập lại.", "success")
        return redirect(url_for("auth.login"), code=303)
    return password_page("change")
