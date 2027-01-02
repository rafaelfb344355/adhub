from flask import Blueprint, g, jsonify, request, session

from ai import fallback, llm_service
from database.connection import get_session
from database.repositories import ChatRepository
from extensions import limiter
from security.workspaces import workspace_required
from services.filters import FilterError, FilterSpec
from services.times import iso_utc

bp = Blueprint("ai_agent", __name__, url_prefix="/api/agent")
MAX_QUESTION = 1000


def _msg(m) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "provider": m.provider, "filters": m.filters_json,
            "verification": m.verification_json, "notice": m.notice,
            "created_at": iso_utc(m.created_at)}


def _find_session(session_id: int):
    """Conversa do usuário. Visitantes dividem a mesma conta, então cada um só abre as que começou neste navegador."""
    if g.guest and session_id not in session.get("guest_chats", []):
        return None
    return ChatRepository.get_session(g.access.id, g.user.id, session_id)


@bp.get("/status")
@workspace_required
def status():
    return jsonify({**llm_service.status(), "suggestions": fallback.SUGGESTIONS})


@bp.get("/sessions")
@workspace_required
def sessions():
    from routes.common import page_args, page_meta
    page, per_page = page_args(30)
    if g.guest:
        own = [s for s in map(_find_session, reversed(session.get("guest_chats", []))) if s is not None]
        return jsonify(sessions=[{"id": s.id, "title": s.title, "updated_at": iso_utc(s.updated_at)} for s in own],
                       pagination=page_meta(1, per_page, len(own)))
    items = ChatRepository.list_sessions(g.access.id, g.user.id, limit=per_page, offset=(page - 1) * per_page)
    return jsonify(sessions=[{"id": s.id, "title": s.title, "updated_at": iso_utc(s.updated_at)} for s in items],
                   pagination=page_meta(page, per_page, ChatRepository.count_sessions(g.access.id, g.user.id)))


@bp.get("/sessions/<int:session_id>")
@workspace_required
def session_detail(session_id):
    s = _find_session(session_id)
    if s is None:
        return jsonify(error="Conversa não encontrada."), 404
    return jsonify(id=s.id, title=s.title, messages=[_msg(m) for m in s.messages])


@bp.delete("/sessions/<int:session_id>")
@workspace_required
def delete_session(session_id):
    if _find_session(session_id) is None or not ChatRepository.delete_session(g.access.id, g.user.id, session_id):
        return jsonify(error="Conversa não encontrada."), 404
    return jsonify(deleted=session_id)


@bp.post("/chat")
@workspace_required
@limiter.limit("20 per minute")
def chat():
    body = request.get_json(silent=True) or {}
    question = str(body.get("message", "")).strip()
    if not question:
        return jsonify(error="Escreva uma pergunta."), 400
    if len(question) > MAX_QUESTION:
        return jsonify(error=f"A pergunta pode ter até {MAX_QUESTION} caracteres."), 400
    filters = body.get("filters") or {}
    if not isinstance(filters, dict):
        return jsonify(error="Filtros inválidos."), 400
    try:
        spec = FilterSpec.from_args({k: str(v) for k, v in filters.items() if v})
    except FilterError as exc:
        return jsonify(error=str(exc)), 400

    org, uid = g.access.id, g.user.id
    session_id = body.get("session_id")
    if session_id:
        s = _find_session(int(session_id)) if str(session_id).isdigit() else None
        if s is None:
            return jsonify(error="Conversa não encontrada."), 404
    else:
        s = ChatRepository.create_session(org, uid, question)
        if g.guest:
            session["guest_chats"] = [*session.get("guest_chats", []), s.id][-20:]   # cabe no cookie
    history = [{"role": m.role, "content": m.content} for m in s.messages]

    result = llm_service.answer(org, spec, question, history)
    ChatRepository.add_message(s, "user", question, filters_json=result["filters"])
    reply = ChatRepository.add_message(s, "assistant", result["content"], provider=result["provider"],
                                       filters_json=result["filters"], context_hash=result["context_hash"],
                                       verification_json=result["verification"], notice=result.get("notice"))
    get_session().commit()
    return jsonify(session_id=s.id, title=s.title, filters_label=result["filters_label"], message=_msg(reply))
