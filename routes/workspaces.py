"""API de workspaces. As operações de gestão valem sempre para o workspace ATUAL
(validado no servidor); para gerenciar outro, o usuário primeiro troca de workspace."""
from flask import Blueprint, current_app, g, jsonify, render_template, request

from database.connection import get_session
from database.repositories import AuditRepository, RateRepository
from extensions import limiter
from security.decorators import login_required
from security.workspaces import can_edit_workspace, resolve, switch, workspace_required
from services import currency as fx
from services import workspace_service as svc

bp = Blueprint("workspaces", __name__)


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@bp.errorhandler(svc.Forbidden)
def _forbidden(exc):
    return jsonify(error=str(exc)), 403


@bp.errorhandler(svc.Invalid)
@bp.errorhandler(ValueError)
def _invalid(exc):
    return jsonify(error=str(exc)), 400


@bp.errorhandler(LookupError)
def _missing(exc):
    return jsonify(error=str(exc)), 404


@bp.get("/workspaces")
@workspace_required
def page():
    return render_template("workspaces.html", active="workspaces")


@bp.get("/api/workspaces")
@login_required
def list_all():
    current = resolve(g.user)
    return jsonify(workspaces=svc.summary(g.user, current.id), current_id=current.id,
                   invitations=svc.my_invitations(g.user))


@bp.post("/api/workspaces")
@login_required
@limiter.limit("20 per hour")
def create():
    b = _body()
    ws = svc.create_shared(g.user, str(b.get("name", "")), str(b.get("description") or ""))
    switch(g.user, ws.id)
    return jsonify(id=ws.id, name=ws.name), 201


@bp.post("/api/workspaces/<int:workspace_id>/switch")
@login_required
def do_switch(workspace_id):
    a = switch(g.user, workspace_id)            # valida a participação no banco
    if a is None:
        return jsonify(error="Workspace não encontrado."), 404
    return jsonify(id=a.id, name=a.workspace.name, role=a.role)


@bp.get("/api/workspaces/current")
@workspace_required
def current():
    return jsonify(svc.detail(g.access))


@bp.patch("/api/workspaces/current")
@workspace_required
def update():
    b = _body()
    svc.update(g.access, g.user, b.get("name"), b.get("description"))
    return jsonify(svc.detail(g.access))


@bp.delete("/api/workspaces/current")
@workspace_required
def delete():
    svc.delete(g.access, g.user, str(_body().get("confirm_name", "")), current_app.extensions["adhub_storage"])
    personal = resolve(g.user)                  # sessão volta para o pessoal
    return jsonify(deleted=True, current_id=personal.id)


@bp.post("/api/workspaces/current/invitations")
@workspace_required
@limiter.limit("60 per hour")
def invite():
    b = _body()
    inv = svc.invite(g.access, g.user, str(b.get("email", "")), str(b.get("role", "member")))
    return jsonify(id=inv.id, email=inv.email, role=inv.role, email_sent=inv.email_sent), 201


@bp.delete("/api/workspaces/current/invitations/<int:invitation_id>")
@workspace_required
def revoke(invitation_id):
    svc.revoke(g.access, g.user, invitation_id)
    return jsonify(revoked=invitation_id)


@bp.patch("/api/workspaces/current/members/<int:user_id>")
@workspace_required
def set_role(user_id):
    svc.set_role(g.access, g.user, user_id, str(_body().get("role", "")))
    return jsonify(svc.detail(g.access))


@bp.delete("/api/workspaces/current/members/<int:user_id>")
@workspace_required
def remove_member(user_id):
    svc.remove_member(g.access, g.user, user_id)
    return jsonify(svc.detail(g.access))


# ------------------------------------------------------------------ moeda e cotações
@bp.errorhandler(fx.Invalid)
def _fx_invalid(exc):
    return jsonify(error=str(exc)), 400


def _edit_or_403():
    if not can_edit_workspace(g.access):
        return jsonify(error="Só proprietário ou administrador podem alterar a moeda e as cotações."), 403
    return None


@bp.get("/api/workspaces/current/currency")
@workspace_required
def currency_summary():
    return jsonify(fx.summary(g.access.id))


@bp.patch("/api/workspaces/current/currency")
@workspace_required
def set_currency():
    if (denied := _edit_or_403()):
        return denied
    fx.set_base(g.access.id, str(_body().get("base_currency", "")))
    get_session().commit()
    AuditRepository.log("base_currency_changed", g.access.id, g.user.id, detail=fx.base_currency(g.access.id))
    return jsonify(fx.summary(g.access.id))


@bp.post("/api/workspaces/current/rates")
@workspace_required
def add_rate():
    if (denied := _edit_or_403()):
        return denied
    b = _body()
    fx.add_rate(g.access.id, g.user.id, b.get("currency"), b.get("rate"), b.get("valid_from"), b.get("note"))
    get_session().commit()
    AuditRepository.log("exchange_rate_saved", g.access.id, g.user.id, detail=f"{b.get('currency')} {b.get('rate')}")
    return jsonify(fx.summary(g.access.id)), 201


@bp.delete("/api/workspaces/current/rates/<int:rate_id>")
@workspace_required
def delete_rate(rate_id):
    if (denied := _edit_or_403()):
        return denied
    if not RateRepository.delete(g.access.id, rate_id):
        return jsonify(error="Cotação não encontrada."), 404
    get_session().commit()
    return jsonify(fx.summary(g.access.id))


@bp.post("/api/workspaces/current/transfer")
@workspace_required
def transfer():
    try:
        target = int(_body().get("user_id"))
    except (TypeError, ValueError):
        return jsonify(error="Informe o membro."), 400
    svc.transfer_ownership(g.access, g.user, target)
    return jsonify(svc.detail(g.access))


@bp.post("/api/workspaces/current/leave")
@workspace_required
def leave():
    svc.leave(g.access, g.user)
    personal = resolve(g.user)
    return jsonify(left=True, current_id=personal.id)


@bp.get("/api/invitations")
@login_required
def my_invitations():
    return jsonify(invitations=svc.my_invitations(g.user))


@bp.post("/api/invitations/<int:invitation_id>/<action>")
@login_required
def respond(invitation_id, action):
    if action not in ("accept", "decline"):
        return jsonify(error="Ação inválida."), 404
    ws_id = svc.respond(g.user, invitation_id, action == "accept")
    if ws_id and _body().get("switch"):
        switch(g.user, ws_id)
    return jsonify(workspace_id=ws_id, accepted=action == "accept")
