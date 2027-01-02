"""Autenticação local e cadastro. `authenticate` é o ponto onde um provedor
Microsoft Entra ID (OIDC/MSAL) poderá ser plugado depois."""
import re

from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from database.connection import get_session
from database.models import User
from database.repositories import UserRepository, WorkspaceRepository

_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")
MIN_PASSWORD_LEN = 10
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


def hash_password(password: str) -> str:
    return generate_password_hash(password)  # scrypt + salt


def authenticate(email: str, password: str) -> User | None:
    user = UserRepository.by_email(email or "")
    stored = user.password_hash if user and user.password_hash else _DUMMY_HASH
    ok = check_password_hash(stored, password or "")
    if user and ok and user.is_active and user.password_hash:
        return user
    return None


def validate_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 254:
        raise ValueError("E-mail inválido.")
    return email


def create_user(email: str, name: str, password: str, company: str | None = None, verified: bool = False) -> User:
    """Cria o usuário e o workspace pessoal dele, numa única transação.
    verified=True só para contas criadas pelo administrador (CLI)."""
    email = validate_email(email)
    if not (name or "").strip():
        raise ValueError("Informe o nome.")
    if len(password or "") < MIN_PASSWORD_LEN:
        raise ValueError(f"A senha deve ter ao menos {MIN_PASSWORD_LEN} caracteres.")
    if UserRepository.by_email(email):
        raise ValueError("Já existe um usuário com este e-mail.")
    try:
        user = UserRepository.create(email, name, hash_password(password), company)
        if verified:
            from datetime import datetime, timezone
            user.email_verified_at = datetime.now(timezone.utc)
        WorkspaceRepository.create(user, "Meu workspace", "personal", "Ambiente individual e privado.")
        get_session().commit()
    except IntegrityError:                       # dois envios juntos: os dois passam pela checagem acima
        get_session().rollback()
        raise ValueError("Já existe um usuário com este e-mail.") from None
    except Exception:
        get_session().rollback()
        raise
    return user
