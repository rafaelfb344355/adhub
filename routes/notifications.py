"""Notificações por e-mail do usuário no workspace atual: preferências, teste e envios recentes."""
from flask import Blueprint, g, jsonify, request
from sqlalchemy import select

from database.connection import get_session
from database.models import EmailLog
from extensions import limiter
from routes.common import page_args, page_meta
from security.workspaces import workspace_required
from services import email_service, notification_service
from services.notification_service import Invalid
from services.times import iso_utc

bp = Blueprint("notifications", __name__, url_prefix="/api/notifications")


@bp.errorhandler(Invalid)
def _invalid(exc):
    return jsonify(error=str(exc)), 400


@bp.get("/settings")
@workspace_required
def get_settings():
    return jsonify(settings=notification_service.settings(g.access.id, g.user.id), provider=email_service.provider_status(),
                   email=g.user.email, email_verified=g.user.email_verified_at is not None)


@bp.put("/settings")
@workspace_required
def put_settings():
    items = (request.get_json(silent=True) or {}).get("settings")
    return jsonify(settings=notification_service.save_settings(g.access.id, g.user.id, items))


@bp.post("/test")
@workspace_required
@limiter.limit("5 per hour")
def test_send():
    """Envia um e-mail de teste ao próprio usuário e diz exatamente o que o provedor respondeu."""
    result = notification_service.send_test(g.user, g.access.id)
    code = 200 if result["status"] in ("accepted", "logged") else 502
    return jsonify(result), code


@bp.get("/logs")
@workspace_required
def logs():
    """Envios recentes para o próprio usuário (cada pessoa vê só os seus)."""
    page, per_page = page_args(20)
    s = get_session()
    q = select(EmailLog).where(EmailLog.user_id == g.user.id)
    total = len(s.scalars(q).all())
    rows = s.scalars(q.order_by(EmailLog.created_at.desc(), EmailLog.id.desc()).limit(per_page).offset((page - 1) * per_page))
    return jsonify(logs=[{"kind": r.kind, "subject": r.subject, "provider": r.provider, "status": r.status,
                          "provider_status": r.provider_status, "message_id": r.provider_message_id, "error": r.error,
                          "created_at": iso_utc(r.created_at)} for r in rows], pagination=page_meta(page, per_page, total))
