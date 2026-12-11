"""Gestión mínima de administradores para superadmins internos."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user, get_db
from app.core.rbac import CurrentUser

router = APIRouter(prefix="/superadmin", tags=["superadmin"])


class UsuarioAdmin(BaseModel):
    id: UUID
    email: str
    nombre: str
    activo: bool
    es_admin_ff: bool
    es_superadmin: bool


class ActualizarUsuarioAdmin(BaseModel):
    activo: bool | None = None
    es_admin_ff: bool | None = None
    es_superadmin: bool | None = None


def require_superadmin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.es_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requiere superadmin",
        )
    return user


def _json(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":"))


def _usuario_publico(fila: Any) -> UsuarioAdmin:
    return UsuarioAdmin(
        id=UUID(str(fila["id"])),
        email=str(fila["email"]),
        nombre=str(fila["nombre"]),
        activo=bool(fila["activo"]),
        es_admin_ff=bool(fila["es_admin_ff"]),
        es_superadmin=bool(fila["es_superadmin"]),
    )


async def _registrar_cambio(
    session: AsyncSession,
    *,
    actor_id: UUID,
    usuario_id: UUID,
    antes: dict[str, Any],
    despues: dict[str, Any],
) -> None:
    empresa_resultado = await session.execute(
        text("SELECT id::text FROM empresa ORDER BY id LIMIT 1")
    )
    empresa_id = empresa_resultado.scalar_one_or_none()
    if empresa_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Se necesita una empresa para registrar auditoría.",
        )

    await session.execute(
        text(
            """
            INSERT INTO bitacora (
                empresa_id, usuario_id, accion, entidad, entidad_id,
                antes, despues, ip
            ) VALUES (
                :empresa_id, :usuario_id, 'superadmin_usuario', 'usuario',
                :entidad_id, CAST(:antes AS jsonb), CAST(:despues AS jsonb), NULL
            )
            """
        ),
        {
            "empresa_id": empresa_id,
            "usuario_id": actor_id,
            "entidad_id": str(usuario_id),
            "antes": _json(antes),
            "despues": _json(despues),
        },
    )


@router.get("/usuarios", response_model=list[UsuarioAdmin])
async def listar_usuarios(
    session: AsyncSession = Depends(get_db),
    _admin: CurrentUser = Depends(require_superadmin),
) -> list[UsuarioAdmin]:
    resultado = await session.execute(
        text(
            """
            SELECT id::text, email::text, nombre, activo, es_admin_ff, es_superadmin
            FROM usuario
            ORDER BY email
            """
        )
    )
    return [_usuario_publico(fila) for fila in resultado.mappings().all()]


@router.patch("/usuarios/{usuario_id}", response_model=UsuarioAdmin)
async def actualizar_usuario(
    usuario_id: UUID,
    payload: ActualizarUsuarioAdmin,
    session: AsyncSession = Depends(get_db),
    admin: CurrentUser = Depends(require_superadmin),
) -> UsuarioAdmin:
    resultado = await session.execute(
        text(
            """
            SELECT id::text, email::text, nombre, activo, es_admin_ff, es_superadmin
            FROM usuario
            WHERE id = :usuario_id
            FOR UPDATE
            """
        ),
        {"usuario_id": usuario_id},
    )
    antes_fila = resultado.mappings().one_or_none()
    if antes_fila is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No encontrado")

    antes = _usuario_publico(antes_fila).model_dump(mode="json")
    nuevo_activo = payload.activo if payload.activo is not None else bool(antes["activo"])
    nuevo_admin_ff = (
        payload.es_admin_ff
        if payload.es_admin_ff is not None
        else bool(antes["es_admin_ff"])
    )
    nuevo_superadmin = (
        payload.es_superadmin
        if payload.es_superadmin is not None
        else bool(antes["es_superadmin"])
    )

    # No dejar el sistema sin ningún superadmin activo.
    if antes["es_superadmin"] and antes["activo"]:
        if not nuevo_superadmin or not nuevo_activo:
            otros = await session.execute(
                text(
                    """
                    SELECT count(*)
                    FROM usuario
                    WHERE id <> :usuario_id
                      AND es_superadmin = true
                      AND activo = true
                    """
                ),
                {"usuario_id": usuario_id},
            )
            if int(otros.scalar_one()) == 0:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="No se puede quitar el último superadmin activo.",
                )

    await session.execute(
        text(
            """
            UPDATE usuario
            SET activo = :activo,
                es_admin_ff = :es_admin_ff,
                es_superadmin = :es_superadmin
            WHERE id = :usuario_id
            """
        ),
        {
            "usuario_id": usuario_id,
            "activo": nuevo_activo,
            "es_admin_ff": nuevo_admin_ff,
            "es_superadmin": nuevo_superadmin,
        },
    )
    actualizado = await session.execute(
        text(
            """
            SELECT id::text, email::text, nombre, activo, es_admin_ff, es_superadmin
            FROM usuario
            WHERE id = :usuario_id
            """
        ),
        {"usuario_id": usuario_id},
    )
    despues_fila = actualizado.mappings().one()
    despues = _usuario_publico(despues_fila).model_dump(mode="json")
    await _registrar_cambio(
        session,
        actor_id=admin.id,
        usuario_id=usuario_id,
        antes=antes,
        despues=despues,
    )
    return _usuario_publico(despues_fila)
