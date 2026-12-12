"""Plataformas do workspace: catálogo, cadastro de novas e apelidos."""
from flask import Blueprint, g, jsonify, request

from database.connection import get_session
from database.repositories import AuditRepository, PlatformRepository
from security.workspaces import can_edit_workspace, workspace_required
from services import platform_service
from services.platform_service import Invalid

bp = Blueprint("platforms", __name__, url_prefix="/api/platforms")


@bp.errorhandler(Invalid)
def _invalid(exc):
    return jsonify(error=str(exc)), 400


def _need_edit():
    if not can_edit_workspace(g.access):
        return jsonify(error="Só proprietário ou administrador podem alterar as plataformas do workspace."), 403
    return None


@bp.get("")
@workspace_required
def list_platforms():
    return jsonify(platform_service.catalog(g.access.id))


@bp.post("")
@workspace_required
def create():
    if (denied := _need_edit()):
        return denied
    b = request.get_json(silent=True) or {}
    name = platform_service.add_custom(g.access.id, g.user.id, str(b.get("name", "")), str(b.get("category", "other")))
    get_session().commit()
    AuditRepository.log("platform_created", g.access.id, g.user.id, detail=name)
    return jsonify(platform_service.catalog(g.access.id)), 201


@bp.delete("/<int:platform_id>")
@workspace_required
def delete_custom(platform_id):
    if (denied := _need_edit()):
        return denied
    cp = PlatformRepository.delete_custom(g.access.id, platform_id)
    if cp is None:
        return jsonify(error="Plataforma não encontrada."), 404
    get_session().commit()
    AuditRepository.log("platform_deleted", g.access.id, g.user.id, detail=cp.name)
    return jsonify(platform_service.catalog(g.access.id))


@bp.delete("/aliases/<int:alias_id>")
@workspace_required
def delete_alias(alias_id):
    if (denied := _need_edit()):
        return denied
    if not PlatformRepository.delete_alias(g.access.id, alias_id):
        return jsonify(error="Apelido não encontrado."), 404
    get_session().commit()
    return jsonify(platform_service.catalog(g.access.id))
