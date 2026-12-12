"""Relatório do período para imprimir ou salvar em PDF (pelo navegador)."""
from flask import Blueprint, render_template

from security.workspaces import workspace_required

bp = Blueprint("report", __name__)


@bp.get("/relatorio")
@workspace_required
def page():
    return render_template("report.html", active="report")
