"""Tokens assinados para links enviados por e-mail (confirmação e redefinição de senha).

Assinados com a SECRET_KEY e com prazo. O de redefinição carrega uma impressão do
hash de senha atual: depois que a senha muda, o mesmo link deixa de valer (uso único).
"""
import hashlib

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

VERIFY_MAX_AGE = 3 * 24 * 3600
RESET_MAX_AGE = 3600


def _serializer(salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.secret_key, salt=salt)


def _fingerprint(password_hash: str | None) -> str:
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:16]


def make_verify_token(user) -> str:
    return _serializer("adhub-verify-email").dumps({"uid": user.id, "email": user.email})


def read_verify_token(token: str) -> dict | None:
    try:
        return _serializer("adhub-verify-email").loads(token, max_age=VERIFY_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None


def make_reset_token(user) -> str:
    return _serializer("adhub-reset-password").dumps({"uid": user.id, "ph": _fingerprint(user.password_hash)})


def read_reset_token(token: str, load_user) -> object | None:
    """Devolve o usuário se o token é válido, está no prazo e a senha ainda não mudou."""
    try:
        data = _serializer("adhub-reset-password").loads(token, max_age=RESET_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    user = load_user(data.get("uid"))
    if user is None or not user.is_active or _fingerprint(user.password_hash) != data.get("ph"):
        return None
    return user
