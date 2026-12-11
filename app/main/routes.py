from flask import Blueprint, current_app, jsonify, render_template
from sqlalchemy.exc import SQLAlchemyError

from app.services.health_service import check_database

blueprint = Blueprint("main", __name__)


@blueprint.get("/")
def index():
    return render_template("main/index.html")


@blueprint.get("/health")
def health():
    # Liveness only. Database readiness is checked separately via CLI.
    return jsonify(status="ok")


@blueprint.get("/ready")
def ready():
    try:
        check_database()
    except SQLAlchemyError:
        current_app.logger.warning("Database readiness check failed")
        return jsonify(status="unavailable"), 503
    return jsonify(status="ready")
