"""Regras de gestão de workspaces, membros e convites.

Toda função recebe o Access (workspace atual já validado para o usuário) e
confere a permissão antes de agir. As rotas apenas traduzem as exceções.
"""
from __future__ import annotations

from datetime import datetime, timezone

from database.connection import get_session
from database.models import User
from database.repositories import AuditRepository, InvitationRepository, UserRepository, WorkspaceRepository
from security.workspaces import (ROLE_LABELS, Access, can_delete_workspace, can_edit_workspace, can_manage_members,
                                 can_remove, can_set_role, ensure_personal, permissions)
from services import email_service
from services.auth_service import validate_email
from services.times import iso_utc

MAX_SHARED_PER_USER = 20


class Forbidden(Exception):
    pass


class Invalid(ValueError):
    pass


def _name(value: str) -> str:
    name = (value or "").strip()
    if not 2 <= len(name) <= 80:
        raise Invalid("O nome do workspace deve ter entre 2 e 80 caracteres.")
    return name


def summary(user: User, current_id: int) -> list[dict]:
    return [{"id": w.id, "name": w.name, "kind": w.kind, "role": r, "role_label": ROLE_LABELS[r],
             "current": w.id == current_id, "members": WorkspaceRepository.member_count(w.id)}
            for w, r in WorkspaceRepository.for_user(user.id)]


def detail(a: Access) -> dict:
    out = {"id": a.id, "name": a.workspace.name, "description": a.workspace.description, "kind": a.workspace.kind,
           "role": a.role, "role_label": a.role_label, "permissions": permissions(a),
           "members": [{"user_id": u.id, "name": u.name, "email": u.email, "role": m.role, "role_label": ROLE_LABELS[m.role],
                        "joined_at": iso_utc(m.joined_at)}
                       for m, u in WorkspaceRepository.members(a.id)]}
    if can_manage_members(a):
        out["invitations"] = [{"id": i.id, "email": i.email, "role": i.role, "role_label": ROLE_LABELS[i.role],
                               "created_at": iso_utc(i.created_at)} for i in InvitationRepository.for_workspace(a.id)]
    return out


def create_shared(user: User, name: str, description: str | None):
    shared = [w for w, _ in WorkspaceRepository.for_user(user.id) if w.kind == "shared" and w.owner_id == user.id]
    if len(shared) >= MAX_SHARED_PER_USER:
        raise Invalid(f"Limite de {MAX_SHARED_PER_USER} workspaces compartilhados por usuário.")
    ws = WorkspaceRepository.create(user, _name(name), "shared", description)
    get_session().commit()
    AuditRepository.log("workspace_created", ws.id, user.id, detail=ws.name)
    return ws


def update(a: Access, user: User, name: str | None, description: str | None) -> None:
    if not can_edit_workspace(a):
        raise Forbidden("Só proprietário ou administrador podem editar o workspace.")
    if name is not None:
        a.workspace.name = _name(name)
    if description is not None:
        a.workspace.description = description.strip()[:280] or None
    a.workspace.updated_at = datetime.now(timezone.utc)
    get_session().commit()
    AuditRepository.log("workspace_updated", a.id, user.id)


def delete(a: Access, user: User, confirm_name: str, storage) -> None:
    if not can_delete_workspace(a):
        raise Forbidden("Só o proprietário pode excluir um workspace compartilhado. O workspace pessoal não pode ser excluído.")
    if (confirm_name or "").strip() != a.workspace.name:
        raise Invalid("Digite o nome do workspace exatamente como aparece para confirmar.")
    ws_id, name = a.id, a.workspace.name
    paths = WorkspaceRepository.delete(ws_id)
    get_session().commit()
    for p in paths:
        try:
            storage.delete(p)
        except Exception:
            pass
    AuditRepository.log("workspace_deleted", None, user.id, detail=f"#{ws_id} {name}")


def invite(a: Access, user: User, email: str, role: str):
    if not can_manage_members(a):
        raise Forbidden("Só proprietário ou administrador de um workspace compartilhado podem convidar.")
    if role not in ("admin", "member"):
        raise Invalid("Papel inválido. Use administrador ou membro.")
    email = validate_email(email)
    if email == user.email:
        raise Invalid("Você já faz parte deste workspace.")
    target = UserRepository.by_email(email)
    if target and WorkspaceRepository.membership(a.id, target.id):
        raise Invalid("Esta pessoa já é membro do workspace.")
    if InvitationRepository.pending(a.id, email):
        raise Invalid("Já existe um convite pendente para este e-mail.")
    inv = InvitationRepository.create(a.id, email, role, user.id)
    get_session().commit()
    AuditRepository.log("invite_sent", a.id, user.id, detail=f"{email} {role}")
    inv.email_sent = _send_invite_email(inv, user, a.workspace.name, target is not None) and email_service.delivers()
    return inv


def _send_invite_email(inv, inviter: User, workspace_name: str, has_account: bool) -> bool:
    from flask import current_app, url_for
    if has_account or not current_app.config["ALLOW_SIGNUP"]:
        path = url_for("workspaces.page")      # sem cadastro aberto, o administrador cria a conta
    else:
        path = url_for("auth.signup", email=inv.email)
    return email_service.send_invitation(inv.email, inviter.name, workspace_name, ROLE_LABELS[inv.role],
                                         email_service.base_url() + path, has_account)


def revoke(a: Access, user: User, invitation_id: int) -> None:
    if not can_manage_members(a):
        raise Forbidden("Sem permissão para gerenciar convites.")
    inv = InvitationRepository.get(invitation_id)
    if inv is None or inv.workspace_id != a.id or inv.status != "pending":
        raise LookupError("Convite não encontrado.")
    inv.status, inv.responded_at = "revoked", datetime.now(timezone.utc)
    get_session().commit()
    AuditRepository.log("invite_revoked", a.id, user.id, detail=inv.email)


def my_invitations(user: User) -> list[dict]:
    if user.email_verified_at is None:       # convite é ligado ao e-mail: só com e-mail confirmado
        return []
    out = []
    for i in InvitationRepository.for_email(user.email):
        inviter = UserRepository.by_id(i.invited_by)
        out.append({"id": i.id, "workspace": i.workspace.name, "role": i.role, "role_label": ROLE_LABELS[i.role],
                    "invited_by": inviter.name if inviter else None, "created_at": iso_utc(i.created_at)})
    return out


def respond(user: User, invitation_id: int, accept: bool) -> int | None:
    """Aceita ou recusa. Só o dono do e-mail convidado, com o e-mail confirmado, pode responder."""
    if user.email_verified_at is None:
        raise Forbidden("Confirme seu e-mail para responder a convites. O link foi enviado quando você criou a conta.")
    inv = InvitationRepository.get(invitation_id)
    if inv is None or inv.status != "pending" or inv.email != user.email:
        raise LookupError("Convite não encontrado.")
    inv.status, inv.responded_at = ("accepted" if accept else "declined"), datetime.now(timezone.utc)
    if accept and not WorkspaceRepository.membership(inv.workspace_id, user.id):
        WorkspaceRepository.add_member(inv.workspace_id, user.id, inv.role, inv.invited_by)
    get_session().commit()
    AuditRepository.log("invite_accepted" if accept else "invite_declined", inv.workspace_id, user.id)
    return inv.workspace_id if accept else None


def set_role(a: Access, user: User, target_user_id: int, new_role: str) -> None:
    target = WorkspaceRepository.membership(a.id, target_user_id)
    if target is None:
        raise LookupError("Membro não encontrado.")
    if target_user_id == user.id:
        raise Forbidden("Você não pode alterar o próprio papel.")
    if new_role not in ("admin", "member") or not can_set_role(a, target.role, new_role):
        raise Forbidden("Seu papel não permite essa alteração.")
    target.role = new_role
    get_session().commit()
    AuditRepository.log("member_role_changed", a.id, user.id, detail=f"user {target_user_id} -> {new_role}")


def remove_member(a: Access, user: User, target_user_id: int) -> None:
    target = WorkspaceRepository.membership(a.id, target_user_id)
    if target is None:
        raise LookupError("Membro não encontrado.")
    if target_user_id == user.id:
        raise Forbidden("Para sair do workspace, use a opção Sair.")
    if not can_remove(a, target.role):
        raise Forbidden("Seu papel não permite remover este membro.")
    WorkspaceRepository.remove_member(a.id, target_user_id)
    get_session().commit()
    AuditRepository.log("member_removed", a.id, user.id, detail=f"user {target_user_id}")


def leave(a: Access, user: User) -> None:
    if a.workspace.kind != "shared":
        raise Forbidden("Não é possível sair do workspace pessoal.")
    if a.role == "owner":
        raise Forbidden("O proprietário não pode sair. Exclua o workspace ou peça a outro proprietário.")
    WorkspaceRepository.remove_member(a.id, user.id)
    get_session().commit()
    AuditRepository.log("member_left", a.id, user.id)
    ensure_personal(user)


def transfer_ownership(a: Access, user: User, target_user_id: int) -> None:
    """O proprietário passa a propriedade a outro membro e vira administrador."""
    if a.workspace.kind != "shared" or a.role != "owner":
        raise Forbidden("Só o proprietário de um workspace compartilhado pode transferir a propriedade.")
    if target_user_id == user.id:
        raise Invalid("Você já é o proprietário.")
    target = WorkspaceRepository.membership(a.id, target_user_id)
    if target is None:
        raise LookupError("Membro não encontrado.")
    me = WorkspaceRepository.membership(a.id, user.id)
    target.role, me.role = "owner", "admin"
    a.workspace.owner_id = target_user_id
    a.workspace.updated_at = datetime.now(timezone.utc)
    get_session().commit()
    AuditRepository.log("ownership_transferred", a.id, user.id, detail=f"para user {target_user_id}")


def delete_account(user: User, storage) -> None:
    """Exclui a conta (LGPD). Bloqueia se o usuário é dono de workspace compartilhado com outros membros.

    - workspace pessoal e compartilhados só dele: apagados com todos os dados e arquivos;
    - workspaces de outros: o usuário sai; as bases que ele importou ficam (são do workspace),
      sem o nome de quem importou; as conversas dele com o agente saem junto;
    - convites para o e-mail dele e o registro de e-mails enviados a ele são apagados;
    - a trilha de auditoria fica, sem o vínculo com ele e sem o e-mail.
    """
    from sqlalchemy import delete as sa_delete, func, or_, update as sa_update
    from database.models import AuditLog, Dataset, EmailLog, WorkspaceInvitation, WorkspaceMember

    memberships = WorkspaceRepository.for_user(user.id)
    blocking = [w.name for w, role in memberships
                if w.kind == "shared" and role == "owner" and WorkspaceRepository.member_count(w.id) > 1]
    if blocking:
        raise Invalid("Antes de excluir a conta, transfira a propriedade ou exclua: " + ", ".join(blocking) + ".")
    s = get_session()
    paths: list[str] = []
    for w, role in memberships:
        if w.kind == "personal" or role == "owner":
            paths += WorkspaceRepository.delete(w.id)
        else:
            s.execute(sa_update(Dataset).where(Dataset.workspace_id == w.id, Dataset.uploaded_by == user.id)
                      .values(uploaded_by=None))
            WorkspaceRepository.remove_member(w.id, user.id)
    s.execute(sa_update(WorkspaceMember).where(WorkspaceMember.invited_by == user.id).values(invited_by=None))
    s.execute(sa_update(WorkspaceInvitation).where(WorkspaceInvitation.invited_by == user.id).values(invited_by=None))
    s.execute(sa_delete(WorkspaceInvitation).where(WorkspaceInvitation.email == user.email))
    s.execute(sa_delete(EmailLog).where(or_(EmailLog.user_id == user.id, EmailLog.to_address == user.email)))
    s.execute(sa_update(AuditLog).where(AuditLog.user_id == user.id).values(user_id=None))
    # Textos em que o e-mail entra: login com falha, convite cancelado ("email") e convite enviado ("email papel").
    s.execute(sa_update(AuditLog).where(func.lower(AuditLog.detail).in_(
        [user.email[:100], user.email, f"{user.email} admin", f"{user.email} member"])).values(detail="conta excluída"))
    uid = user.id
    s.delete(user)
    s.commit()
    for p in paths:
        try:
            storage.delete(p)
        except Exception:
            pass
    AuditRepository.log("account_deleted", None, None, detail=f"user {uid}")
