"""Metas e orçamento do workspace atual."""
from flask import Blueprint, g, jsonify, render_template, request

from database.connection import get_session
from database.repositories import AuditRepository, GoalRepository
from security.workspaces import can_edit_workspace, workspace_required
from services import alert_service, goals_service, platform_service

bp = Blueprint("goals", __name__)


@bp.errorhandler(goals_service.Invalid)
def _invalid(exc):
    return jsonify(error=str(exc)), 400


@bp.get("/metas")
@workspace_required
def page():
    return render_template("goals.html", active="goals")


@bp.get("/api/goals")
@workspace_required
def status():
    out = goals_service.status(g.access.id)
    out["can_edit"] = can_edit_workspace(g.access)
    out["platforms"] = platform_service.known_names(g.access.id)
    out["labels"] = goals_service.LABELS
    return jsonify(out)


@bp.post("/api/goals")
@workspace_required
def save():
    if not can_edit_workspace(g.access):
        return jsonify(error="Só proprietário ou administrador podem definir metas."), 403
    b = request.get_json(silent=True) or {}
    goals_service.save(g.access.id, g.user.id, b.get("platform"), str(b.get("metric", "")), b.get("value"))
    alert_service.mark_stale(g.access.id)
    get_session().commit()
    AuditRepository.log("goal_saved", g.access.id, g.user.id, detail=f"{b.get('platform') or 'todas'} {b.get('metric')} {b.get('value')}")
    return jsonify(goals_service.status(g.access.id)), 201


@bp.delete("/api/goals/<int:goal_id>")
@workspace_required
def delete(goal_id):
    if not can_edit_workspace(g.access):
        return jsonify(error="Só proprietário ou administrador podem excluir metas."), 403
    if not GoalRepository.delete(g.access.id, goal_id):
        return jsonify(error="Meta não encontrada."), 404
    alert_service.mark_stale(g.access.id)
    get_session().commit()
    return jsonify(goals_service.status(g.access.id))
