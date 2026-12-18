"""Autenticacion JWT, conexion por request con RLS y RBAC."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth0 import verificar_auth0_id_token
from app.core.config import settings
from app.core.db import async_session
from app.core.rbac import (
    ROLES_APROBACION,
    ROL_ADMIN,
    ROL_CLIENTE,
    ROL_ESPECIALISTA,
    ROL_REVISOR,
    CurrentUser,
    Membership,
)
from app.core.security import (
    create_access_token,
    decode_access_token,
    mfa_hook,
    verify_password,
)


router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str
    mfa_code: str | None = None


class Auth0LoginRequest(BaseModel):
    id_token: str = Field(min_length=1, max_length=16384)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    mfa_activo: bool
    mfa_verified: bool


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="No autenticado",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _bearer_token(request: Request) -> str:
    authorization = request.headers.get("Authorization")
    if not authorization:
        # EventSource del navegador no puede enviar header Authorization.
        token = request.query_params.get("access_token")
        if token:
            return token
        raise _unauthorized()
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise _unauthorized()
    return parts[1]


async def _empresas_de_usuario(session: AsyncSession, usuario_id: UUID) -> list[UUID]:
    result = await session.execute(
        text(
            """
            SELECT empresa_id::text
            FROM public.fn_empresas_de_usuario(:usuario_id)
                AS empresas(empresa_id)
            """
        ),
        {"usuario_id": usuario_id},
    )
    return [UUID(str(value)) for value in result.scalars().all()]


async def _set_local_empresa_ids(
    session: AsyncSession, empresa_ids: list[UUID]
) -> None:
    """Aplica contexto RLS por request. UUIDs vienen de la BD, no del token."""
    ids = ",".join(str(empresa_id) for empresa_id in empresa_ids)
    if ids:
        # Equivalente a SET LOCAL app.empresa_ids = '<uuid1>,<uuid2>'.
        await session.execute(text(f"SET LOCAL app.empresa_ids = '{ids}'"))
    else:
        await session.execute(text("SET LOCAL app.empresa_ids = ''"))


async def _set_local_usuario_id(
    session: AsyncSession, usuario_id: UUID
) -> None:
    """Fija el propietario para la RLS de conversaciones (app.usuario_id)."""
    await session.execute(text(f"SET LOCAL app.usuario_id = '{usuario_id}'"))


async def _set_local_rol(session: AsyncSession, rol: str) -> None:
    """Fija el rol de la request para la RLS de la cola de revisión.

    Solo se aceptan valores de la enumeración de roles; el resto se neutraliza.
    """
    permitidos = {"admin", "especialista", "revisor", "cliente", "superadmin"}
    valor = rol if rol in permitidos else ""
    await session.execute(text(f"SET LOCAL app.rol = '{valor}'"))


async def _membresias_de_usuario(
    session: AsyncSession, usuario_id: UUID, empresa_ids: list[UUID]
) -> list[Membership]:
    if not empresa_ids:
        return []
    result = await session.execute(
        text(
            """
            SELECT empresa_id::text, rol::text
            FROM membresia
            WHERE usuario_id = :usuario_id
            ORDER BY empresa_id
            """
        ),
        {"usuario_id": usuario_id},
    )
    return [
        Membership(empresa_id=UUID(str(row[0])), rol=str(row[1]))
        for row in result.all()
    ]


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """Sesion por request; siempre SET LOCAL app.empresa_ids tras conocer empresas."""
    token = _bearer_token(request)
    try:
        payload: dict[str, Any] = decode_access_token(token)
        usuario_id = UUID(str(payload.get("sub")))
    except (ValueError, TypeError) as exc:
        raise _unauthorized() from exc

    async with async_session() as session:
        async with session.begin():
            result = await session.execute(
                text(
                    """
                    SELECT
                        id::text, email::text, nombre,
                        es_admin_ff, es_superadmin, mfa_activo, activo
                    FROM usuario
                    WHERE id = :usuario_id
                    """
                ),
                {"usuario_id": usuario_id},
            )
            user_row = result.mappings().one_or_none()
            if user_row is None or not bool(user_row["activo"]):
                raise _unauthorized()

            empresa_ids = await _empresas_de_usuario(session, usuario_id)
            await _set_local_empresa_ids(session, empresa_ids)
            await _set_local_usuario_id(session, usuario_id)
            memberships = await _membresias_de_usuario(
                session, usuario_id, empresa_ids
            )

            current_user = CurrentUser(
                id=UUID(str(user_row["id"])),
                email=str(user_row["email"]),
                nombre=str(user_row["nombre"]),
                es_admin_ff=bool(user_row["es_admin_ff"]),
                mfa_activo=bool(user_row["mfa_activo"]),
                empresa_ids=empresa_ids,
                memberships=memberships,
                es_superadmin=bool(user_row["es_superadmin"]),
            )
            request.state.current_user = current_user
            yield session


def get_current_user(request: Request, _=Depends(get_db)) -> CurrentUser:
    """Dependencia de auth; sin token get_db devuelve 401."""
    user = getattr(request.state, "current_user", None)
    if user is None:
        raise _unauthorized()
    return user


def require_role(*roles: str):
    """FastAPI dependency; tambien puede usarse como decorador de acceso por rol."""

    def dependency(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not user.has_role(*roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tiene rol para esta accion",
            )
        return user

    return dependency


def require_approval_role(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Solo revisor/admin FF puede aprobar; especialista no."""
    if not user.has_role(*ROLES_APROBACION):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene rol para aprobar",
        )
    return user


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest) -> TokenResponse:
    """Valida bcrypt en usuario y emite JWT; llama fn_empresas_de_usuario."""
    if not settings.local_login_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El inicio de sesión local está deshabilitado. Usa Auth0.",
        )

    email = payload.email.strip().lower()
    async with async_session() as session:
        async with session.begin():
            result = await session.execute(
                text(
                    """
                    SELECT
                        id::text, email::text, nombre, password_hash,
                        mfa_secret, mfa_activo, es_admin_ff, activo
                    FROM usuario
                    WHERE email = :email
                    """
                ),
                {"email": email},
            )
            user_row = result.mappings().one_or_none()

            if user_row is None or not bool(user_row["activo"]):
                raise _unauthorized()
            if not user_row["password_hash"] or not verify_password(
                payload.password, str(user_row["password_hash"])
            ):
                raise _unauthorized()

            usuario_id = UUID(str(user_row["id"]))
            # `membresia` tiene RLS; `fn_empresas_de_usuario` resuelve antes de SET LOCAL.
            empresa_ids = await _empresas_de_usuario(session, usuario_id)
            mfa_verified = mfa_hook(
                mfa_activo=bool(user_row["mfa_activo"]),
                mfa_secret=(
                    str(user_row["mfa_secret"])
                    if user_row["mfa_secret"] is not None
                    else None
                ),
                mfa_code=payload.mfa_code,
            )

            access_token = create_access_token(
                subject=str(usuario_id),
                email=str(user_row["email"]),
                es_admin_ff=bool(user_row["es_admin_ff"]),
                mfa_activo=bool(user_row["mfa_activo"]),
            )

    # No se fuerza MFA todavia.
    _ = empresa_ids
    return TokenResponse(
        access_token=access_token,
        expires_in=_expires_in_seconds(),
        mfa_activo=bool(user_row["mfa_activo"]),
        mfa_verified=mfa_verified,
    )


@router.post("/auth0", response_model=TokenResponse)
async def login_auth0(payload: Auth0LoginRequest) -> TokenResponse:
    """Convierte una identidad Auth0 verificada en JWT local, sin escalar permisos."""
    try:
        claims = await verificar_auth0_id_token(payload.id_token)
    except ValueError as exc:
        raise _unauthorized() from exc

    email = str(claims["email"]).strip().lower()
    async with async_session() as session:
        async with session.begin():
            result = await session.execute(
                text(
                    """
                    SELECT
                        id::text, email::text, mfa_secret, mfa_activo,
                        es_admin_ff, activo
                    FROM usuario
                    WHERE email = :email
                    """
                ),
                {"email": email},
            )
            user_row = result.mappings().one_or_none()
            if user_row is None or not bool(user_row["activo"]):
                raise _unauthorized()

            usuario_id = UUID(str(user_row["id"]))
            mfa_activo = bool(user_row["mfa_activo"])
            mfa_verified = mfa_hook(
                mfa_activo=mfa_activo,
                mfa_secret=(
                    str(user_row["mfa_secret"])
                    if user_row["mfa_secret"] is not None
                    else None
                ),
                mfa_code=None,
            )
            access_token = create_access_token(
                subject=str(usuario_id),
                email=str(user_row["email"]),
                es_admin_ff=bool(user_row["es_admin_ff"]),
                mfa_activo=mfa_activo,
            )

    return TokenResponse(
        access_token=access_token,
        expires_in=_expires_in_seconds(),
        mfa_activo=mfa_activo,
        mfa_verified=mfa_verified,
    )


def _expires_in_seconds() -> int:
    from app.core.config import settings

    return settings.jwt_expire_minutes * 60
