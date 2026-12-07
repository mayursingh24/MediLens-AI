from flask import Blueprint, render_template, request, jsonify
from app.services.drug_registry.abdm_service import search_abdm_registry, seed_abdm_drug_reference
from app.utils.security import login_required

registry_bp = Blueprint("registry", __name__)


@registry_bp.route("/registry", methods=["GET"])
@login_required
def index():
    """ABDM Drug Registry Explorer — Search Indian brand trade names, canonical generics & codes."""
    seed_abdm_drug_reference()
    query = (request.args.get("q") or "").strip()
    results = search_abdm_registry(query, limit=25)
    return render_template("registry/index.html", query=query, results=results)


@registry_bp.route("/registry/api/search", methods=["GET"])
def api_search():
    """Lightweight JSON endpoint for ABDM Drug Registry search (powers dock lookup & forms)."""
    query = (request.args.get("q") or "").strip()
    results = search_abdm_registry(query, limit=8)
    return jsonify({"status": "success", "count": len(results), "results": results})


@registry_bp.route("/evaluation", methods=["GET"])
@login_required
def benchmark_view():
    """Execute & display reproducible synthetic validation benchmark metrics (Section 9)."""
    from evaluation.benchmark_runner import run_synthetic_benchmark
    report = run_synthetic_benchmark()
    return render_template("evaluation/index.html", report=report)
