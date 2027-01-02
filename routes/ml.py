from flask import Blueprint, g, jsonify, request

from security.workspaces import workspace_required
from services import ml_service, recommendation_service
from services.filters import FilterError, FilterSpec
from services.segments import DimensionError
from services.times import iso_utc

bp = Blueprint("ml", __name__, url_prefix="/api/ml")


@bp.errorhandler(FilterError)
@bp.errorhandler(DimensionError)
def _bad(exc):
    return jsonify(error=str(exc)), 400


def _spec():
    return FilterSpec.from_args(request.args)


@bp.get("/forecast")
@workspace_required
def forecast():
    return jsonify(ml_service.forecast(g.access.id, _spec()))


@bp.get("/forecast/daily")
@workspace_required
def forecast_daily():
    try:
        horizon = int(request.args.get("horizon", 30))
    except ValueError:
        return jsonify(error="Horizonte inválido. Use 7, 15, 30, 60 ou 90 dias."), 400
    return jsonify(ml_service.forecast_daily(g.access.id, _spec(), horizon))


@bp.get("/forecast/runs")
@workspace_required
def forecast_runs():
    """Histórico de treinos: modelo escolhido e erro no backtest, para acompanhar a confiabilidade."""
    from database.repositories import ForecastRunRepository
    from routes.common import page_args, page_meta
    page, per_page = page_args(30)
    runs = ForecastRunRepository.list(g.access.id, per_page, (page - 1) * per_page)
    return jsonify(runs=[{"target": r.target, "horizon": r.horizon, "model": r.model, "mae": r.mae, "rmse": r.rmse,
                          "mape": r.mape, "total_error_pct": r.total_error_pct, "baseline_mae": r.baseline_mae,
                          "folds": r.folds, "history_days": r.history_days, "created_at": iso_utc(r.created_at)}
                         for r in runs], pagination=page_meta(page, per_page, ForecastRunRepository.count(g.access.id)))


@bp.get("/anomalies")
@workspace_required
def anomalies():
    return jsonify(ml_service.anomalies(g.access.id, _spec(), request.args.get("by", "auto")))


@bp.get("/classification")
@workspace_required
def classification():
    return jsonify(ml_service.classify(g.access.id, _spec()))


@bp.get("/clusters")
@workspace_required
def clusters():
    return jsonify(ml_service.clusters(g.access.id, _spec(), request.args.get("entity", "campaign")))


@bp.get("/insights")
@workspace_required
def insights():
    from ai.insight_writer import narrative
    spec = _spec()
    result = recommendation_service.insights(g.access.id, spec)
    if result.get("top"):
        result["narrative"] = narrative(g.access.id, spec, result["top"])
    return jsonify(result)
