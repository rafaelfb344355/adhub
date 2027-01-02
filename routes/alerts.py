"""Alertas do workspace atual: lista, reavaliação, resolução, histórico e configuração."""
from flask import Blueprint, g, jsonify, render_template, request

from database.repositories import AuditRepository, CampaignRepository
from extensions import limiter
from routes.common import page_args, page_meta
from security.workspaces import can_edit_workspace, workspace_required
from services import alert_service
from services.alert_service import Invalid

bp = Blueprint("alerts", __name__)


@bp.errorhandler(Invalid)
def _invalid(exc):
    return jsonify(error=str(exc)), 400


@bp.errorhandler(LookupError)
def _missing(exc):
    return jsonify(error=str(exc)), 404


@bp.get("/alertas")
@workspace_required
def page():
    return render_template("alerts.html", active="alerts")


@bp.get("/api/alerts")
@workspace_required
def listing():
    run = alert_service.refresh(g.access.id)          # só reavalia se os dados mudaram ou passou o intervalo
    page, per_page = page_args(30)
    out = alert_service.listing(g.access.id, request.args.get("status", "open"), request.args.get("kind"), page, per_page)
    return jsonify(**out, pagination=page_meta(page, per_page, out["total"]), last_run=run,
                   has_data=CampaignRepository.count(g.access.id) > 0)


@bp.post("/api/alerts/refresh")
@workspace_required
@limiter.limit("12 per hour")
def refresh():
    return jsonify(alert_service.refresh(g.access.id, force=True))


@bp.post("/api/alerts/<int:alert_id>/resolve")
@workspace_required
def resolve(alert_id):
    return jsonify(alert_service.resolve(g.access.id, alert_id, g.user.id))


@bp.post("/api/alerts/<int:alert_id>/reopen")
@workspace_required
def reopen(alert_id):
    return jsonify(alert_service.resolve(g.access.id, alert_id, g.user.id, reopen=True))


@bp.get("/api/alerts/settings")
@workspace_required
def get_settings():
    return jsonify(config=alert_service.config(g.access.id), can_edit=can_edit_workspace(g.access))


@bp.put("/api/alerts/settings")
@workspace_required
def put_settings():
    if not can_edit_workspace(g.access):
        return jsonify(error="Só proprietário ou administrador podem alterar as regras de alerta."), 403
    cfg = alert_service.save_config(g.access.id, g.user.id, request.get_json(silent=True) or {})
    AuditRepository.log("alert_rules_saved", g.access.id, g.user.id)
    return jsonify(config=cfg, can_edit=True)
