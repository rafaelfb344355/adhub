from flask import Blueprint, g, jsonify, redirect, render_template, request, url_for

from security.workspaces import permissions, workspace_required
from services import dashboard_service
from services.filters import FilterError, FilterSpec

bp = Blueprint("dashboard", __name__)


@bp.get("/")
def index():
    return redirect(url_for("dashboard.overview"))


@bp.get("/dashboard")
@workspace_required
def overview():
    return render_template("dashboard.html", active="dashboard")


@bp.get("/detalhamento")
@workspace_required
def details():
    return render_template("details.html", active="details")


@bp.get("/comparativo")
@workspace_required
def comparison():
    return render_template("comparison.html", active="comparison")


@bp.get("/importacao")
@workspace_required
def imports():
    return render_template("imports.html", active="imports")


@bp.get("/api/dashboard/overview")
@workspace_required
def api_overview():
    try:
        spec = FilterSpec.from_args(request.args)
    except FilterError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(dashboard_service.overview(g.access.id, spec))


@bp.get("/api/filters/options")
@workspace_required
def api_filter_options():
    return jsonify(dashboard_service.filter_options(g.access.id))


@bp.get("/api/me")
@workspace_required
def me():
    a = g.access
    return jsonify(id=g.user.id, name=g.user.name, email=g.user.email,
                   workspace={"id": a.id, "name": a.workspace.name, "kind": a.workspace.kind, "role": a.role,
                              "permissions": permissions(a)})
