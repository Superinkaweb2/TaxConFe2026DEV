"""Ayudas de seguridad locales: bcrypt, JWT y hook MFA TOTP."""

from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import pyotp
from jose import jwt

from app.core.config import settings

PASSWORD_MIN_LENGTH = 8

JWT_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    """Hashea una contraseña con bcrypt; nunca se guarda texto plano."""
    return bcrypt.hashpw(
        password.encode("utf-8"), bcrypt.gensalt()
    ).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Verifica una contraseña contra el hash bcrypt almacenado."""
    try:
        return bcrypt.checkpw(
            password.encode("utf-8"), password_hash.encode("utf-8")
        )
    except ValueError:
        return False


def create_access_token(
    *,
    subject: str,
    email: str,
    es_admin_ff: bool,
    mfa_activo: bool,
) -> str:
    """Emite JWT HS256; las empresas no se confían a claims del token."""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": subject,
        "email": email,
        "es_admin_ff": es_admin_ff,
        "mfa_activo": mfa_activo,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    """Valida JWT y devuelve sus claims; lanza ValueError si es invalido."""
    try:
        return jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[JWT_ALGORITHM],
        )
    except Exception as exc:  # jose levanta JWTError; no filtrar detalles al cliente
        raise ValueError("Token invalido") from exc


def verify_totp(secret: str | None, code: str | None) -> bool:
    """Verifica un codigo TOTP RFC 6238 con pyotp, sin exigir MFA todavia."""
    if not secret or not code:
        return False
    try:
        return pyotp.TOTP(secret).verify(code, valid_window=1)
    except (ValueError, TypeError):
        return False


def mfa_hook(
    *,
    mfa_activo: bool,
    mfa_secret: str | None,
    mfa_code: str | None,
) -> bool:
    """Hook de MFA TOTP; no fuerza MFA en esta etapa.

    Si el usuario no tiene MFA activo devuelve True. Si esta activo y se pasa
    codigo, valida el TOTP, pero `login` no bloquea todavia por su resultado.
    """
    if not mfa_activo:
        return True
    if mfa_code is None:
        return False
    return verify_totp(mfa_secret, mfa_code)
