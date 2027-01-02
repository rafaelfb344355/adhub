"""Autorização por workspace.

- O workspace atual fica na sessão do servidor (cookie assinado). A cada
  requisição, a participação do usuário é conferida no banco; se ele não for
  mais membro, volta para o workspace pessoal.
- O frontend envia o cabeçalho X-Workspace-Id com o workspace que a tela está
  mostrando. Ele NUNCA escolhe o tenant: só é comparado com o da sessão. Se
  divergir (outra aba trocou de workspace), a API responde 409 e a tela recarrega,
  em vez de mostrar dados de um workspace com o nome de outro.
- Permissões são funções puras sobre o papel, usadas pelas rotas e serviços.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import wraps

from flask import g, jsonify, request, session

from database.models import Workspace, WorkspaceMember
from database.repositories import WorkspaceRepository
from security.decorators import login_required

SESSION_KEY = "workspace_id"
HEADER = "X-Workspace-Id"
ROLE_LABELS = {"owner": "Proprietário", "admin": "Administrador", "member": "Membro"}


@dataclass(frozen=True)
class Access:
    workspace: Workspace
    member: WorkspaceMember
    read_only: bool = False                        # visitante: usa uma conta com dono, mas só consulta

    @property
    def role(self) -> str:
        return self.member.role

    @property
    def role_label(self) -> str:
        return "Visitante" if self.read_only else ROLE_LABELS[self.role]

    @property
    def id(self) -> int:
        return self.workspace.id


# ------------------------------------------------------------------ permissões
def can_import(a: Access) -> bool:
    return not a.read_only                         # todo membro pode importar


def can_delete_dataset(a: Access, uploaded_by: int | None) -> bool:
    return not a.read_only and (a.role in ("owner", "admin") or uploaded_by == a.member.user_id)


def can_edit_workspace(a: Access) -> bool:
    return not a.read_only and a.role in ("owner", "admin")


def can_manage_members(a: Access) -> bool:
    return not a.read_only and a.workspace.kind == "shared" and a.role in ("owner", "admin")


def can_delete_workspace(a: Access) -> bool:
    return not a.read_only and a.workspace.kind == "shared" and a.role == "owner"


def can_set_role(a: Access, target_role: str, new_role: str) -> bool:
    """Proprietário promove/rebaixa entre membro e administrador; administrador só promove membros.
    Ninguém vira nem deixa de ser proprietário por aqui."""
    if not can_manage_members(a) or "owner" in (target_role, new_role):
        return False
    return a.role == "owner" or target_role == "member"


def can_remove(a: Access, target_role: str) -> bool:
    if not can_manage_members(a) or target_role == "owner":
        return False
    return a.role == "owner" or target_role == "member"


def permissions(a: Access) -> dict:
    return {"import": can_import(a), "edit": can_edit_workspace(a), "manage_members": can_manage_members(a),
            "delete": can_delete_workspace(a), "leave": not a.read_only and a.workspace.kind == "shared" and a.role != "owner",
            "transfer": not a.read_only and a.workspace.kind == "shared" and a.role == "owner"}


# ------------------------------------------------------------------ resolução
def ensure_personal(user) -> Workspace:
    ws = WorkspaceRepository.personal_of(user.id)
    if ws is None:
        ws = WorkspaceRepository.create(user, "Meu workspace", "personal", "Ambiente individual e privado.")
    return ws


def resolve(user) -> Access:
    """Workspace atual validado. Nunca confia em dado vindo do cliente."""
    guest = bool(g.get("guest"))
    wanted = session.get(SESSION_KEY)
    if wanted:
        member = WorkspaceRepository.membership(int(wanted), user.id)
        if member is not None:
            return Access(member.workspace, member, guest)
    ws = ensure_personal(user)
    session[SESSION_KEY] = ws.id
    return Access(ws, WorkspaceRepository.membership(ws.id, user.id), guest)


def switch(user, workspace_id: int) -> Access | None:
    member = WorkspaceRepository.membership(workspace_id, user.id)
    if member is None:
        return None
    session[SESSION_KEY] = workspace_id
    return Access(member.workspace, member)


# ------------------------------------------------------------------ decorators
def workspace_required(view):
    """Login + workspace atual validado em g.access. Confere o cabeçalho X-Workspace-Id."""
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        g.access = resolve(g.user)
        g.workspace_id_cached = g.access.id
        sent = request.headers.get(HEADER)
        if sent is not None and sent != str(g.access.id):
            return jsonify(error="O workspace ativo mudou em outra aba. A página será recarregada.",
                           code="workspace_changed", workspace_id=g.access.id), 409
        return view(*args, **kwargs)
    wrapped.workspace_scoped = True       # usado pelo teste que inventaria as rotas
    return wrapped


def workspace_role(*roles):
    def decorator(view):
        @wraps(view)
        @workspace_required
        def wrapped(*args, **kwargs):
            if g.access.role not in roles:
                return jsonify(error="Seu papel neste workspace não permite esta ação."), 403
            return view(*args, **kwargs)
        return wrapped
    return decorator
