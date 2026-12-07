from flask import Blueprint, render_template, request, jsonify
from app.models.v2_models import BatchAlertRecord
from app.services.safety.recallguard_service import check_batch_safety, seed_cdsco_batch_alerts
from app.utils.security import login_required

recallguard_bp = Blueprint("recallguard", __name__, url_prefix="/recallguard")


@recallguard_bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    """RecallGuard — CDSCO NSQ / Spurious Batch Safety Checker."""
    seed_cdsco_batch_alerts()
    result = None
    form_vals = {"drug_name": "", "batch_number": "", "manufacturer": "", "qr_payload": ""}

    if request.method == "POST":
        drug_name = request.form.get("drug_name", "")
        batch_number = request.form.get("batch_number", "")
        manufacturer = request.form.get("manufacturer", "")
        qr_payload = request.form.get("qr_payload", "")

        form_vals = {
            "drug_name": drug_name,
            "batch_number": batch_number,
            "manufacturer": manufacturer,
            "qr_payload": qr_payload,
        }
        result = check_batch_safety(
            drug_name=drug_name,
            batch_number=batch_number,
            manufacturer=manufacturer,
            qr_payload=qr_payload,
        )

    indexed_alerts = BatchAlertRecord.query.order_by(BatchAlertRecord.imported_at.desc()).limit(25).all()
    return render_template(
        "recallguard/index.html",
        result=result,
        form_vals=form_vals,
        indexed_alerts=indexed_alerts,
    )


@recallguard_bp.route("/api/check", methods=["POST"])
@login_required
def api_check():
    """JSON endpoint to screen scanned QR payload or manually entered batch number."""
    data = request.get_json() or {}
    res = check_batch_safety(
        drug_name=data.get("drug_name"),
        batch_number=data.get("batch_number"),
        manufacturer=data.get("manufacturer"),
        qr_payload=data.get("qr_payload"),
    )
    return jsonify(res)
