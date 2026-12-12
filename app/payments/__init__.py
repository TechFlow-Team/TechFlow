"""SePay webhook endpoint (server-to-server, authenticated via Authorization: Apikey)."""
from flask import Blueprint, current_app, jsonify, request
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import csrf
from app.services.payment_service import process_sepay_webhook, verify_sepay_apikey

blueprint = Blueprint("payments", __name__)


@blueprint.post("/webhooks/sepay")
@csrf.exempt
def sepay_webhook():
    expected_key = current_app.config.get("SEPAY_API_KEY", "")
    if not verify_sepay_apikey(request.headers.get("Authorization"), expected_key):
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "message": "Invalid JSON payload"}), 400

    try:
        result = process_sepay_webhook(payload, current_app.config)
    except ValueError as error:
        return jsonify({"success": False, "message": str(error)}), 400
    except SQLAlchemyError:
        current_app.logger.error("SePay webhook database error")
        return jsonify({"success": False, "message": "Database unavailable"}), 503

    return jsonify({"success": True, "status": result["status"]}), 200
