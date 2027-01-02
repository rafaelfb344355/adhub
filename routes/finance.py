"""Rentabilidade do workspace atual (mesmos filtros do dashboard)."""
from flask import Blueprint, g, jsonify, render_template, request

from security.workspaces import workspace_required
from services import finance_service
from services.filters import FilterError, FilterSpec

bp = Blueprint("finance", __name__)


@bp.errorhandler(FilterError)
@bp.errorhandler(ValueError)
def _bad(exc):
    return jsonify(error=str(exc)), 400


@bp.get("/financeiro")
@workspace_required
def page():
    return render_template("finance.html", active="finance")


@bp.get("/previsoes")
@workspace_required
def forecast_page():
    return render_template("forecast.html", active="forecast")


@bp.get("/api/finance/summary")
@workspace_required
def summary():
    return jsonify(finance_service.summary(g.access.id, FilterSpec.from_args(request.args), whole_period=True))


@bp.get("/api/finance/breakdown")
@workspace_required
def breakdown():
    return jsonify(finance_service.breakdown(g.access.id, FilterSpec.from_args(request.args),
                                             request.args.get("group_by", "platform")))
