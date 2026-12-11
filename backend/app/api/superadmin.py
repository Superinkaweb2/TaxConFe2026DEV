"""Gestión global de usuarios para superadmins internos."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user, get_db
from app.api.usuarios_comun import (
    ActualizarUsuarioAdmin,
    CrearUsuarioAdmin,
    UsuarioAdmin,
    cargar_membresias,
    registrar_auditoria,
    usuario_admin_desde_fila,
    validar_empresas,
)
from app.core.rbac import CurrentUser

router = APIRouter(prefix="/superadmin", tags=["superadmin"])

USUARIO_SELECT = """
    id::text, email::text, nombre, activo, es_admin_ff, es_superadmin
"""


def require_superadmin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.es_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requiere superadmin",
        )
    return user


async def _fila_usuario(
    session: AsyncSession, usuario_id: UUID, *, bloquear: bool = False
) -> Any:
    resultado = await session.execute(
        text(
            f"""
            SELECT {USUARIO_SELECT}
            FROM usuario
            WHERE id = :usuario_id
            {'FOR UPDATE' if bloquear else ''}
            """
        ),
        {"usuario_id": usuario_id},
    )
    return resultado.mappings().one_or_none()


@router.get("/usuarios", response_model=list[UsuarioAdmin])
async def listar_usuarios(
    session: AsyncSession = Depends(get_db),
    _admin: CurrentUser = Depends(require_superadmin),
) -> list[UsuarioAdmin]:
    resultado = await session.execute(
        text(f"SELECT {USUARIO_SELECT} FROM usuario ORDER BY email")
    )
    membresias = await cargar_membresias(session)
    return [
        usuario_admin_desde_fila(fila, membresias)
        for fila in resultado.mappings().all()
    ]


@router.post(
    "/usuarios",
    response_model=UsuarioAdmin,
    status_code=status.HTTP_201_CREATED,
)
async def crear_usuario(
    payload: CrearUsuarioAdmin,
    session: AsyncSession = Depends(get_db),
    admin: CurrentUser = Depends(require_superadmin),
) -> UsuarioAdmin:
    """Crea una cuenta local sin contraseña; el acceso será vía Auth0."""
    existente = await session.scalar(
        text("SELECT 1 FROM usuario WHERE email = :email"),
        {"email": payload.email},
    )
    if existente is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe un usuario con ese email.",
        )

    await validar_empresas(
        session, [membresia.empresa_id for membresia in payload.membresias]
    )

    resultado = await session.execute(
        text(
            f"""
            INSERT INTO usuario (
                email, nombre, password_hash, activo,
                es_admin_ff, es_superadmin
            ) VALUES (
                :email, :nombre, NULL, :activo,
                :es_admin_ff, :es_superadmin
            )
            RETURNING {USUARIO_SELECT}
            """
        ),
        {
            "email": payload.email,
            "nombre": payload.nombre,
            "activo": payload.activo,
            "es_admin_ff": payload.es_admin_ff,
            "es_superadmin": payload.es_superadmin,
        },
    )
    fila = resultado.mappings().one()
    usuario_id = UUID(str(fila["id"]))

    for membresia in payload.membresias:
        await session.execute(
            text(
                """
                INSERT INTO membresia (usuario_id, empresa_id, rol)
                VALUES (:usuario_id, :empresa_id, CAST(:rol AS rol_enum))
                """
            ),
            {
                "usuario_id": usuario_id,
                "empresa_id": membresia.empresa_id,
                "rol": membresia.rol,
            },
        )

    membresias = await cargar_membresias(session)
    usuario = usuario_admin_desde_fila(fila, membresias)
    await registrar_auditoria(
        session,
        actor_id=admin.id,
        empresa_id=(
            payload.membresias[0].empresa_id if payload.membresias else None
        ),
        accion="superadmin_usuario_crear",
        entidad="usuario",
        entidad_id=str(usuario_id),
        antes=None,
        despues=usuario.model_dump(mode="json"),
    )
    return usuario


@router.patch("/usuarios/{usuario_id}", response_model=UsuarioAdmin)
async def actualizar_usuario(
    usuario_id: UUID,
    payload: ActualizarUsuarioAdmin,
    session: AsyncSession = Depends(get_db),
    admin: CurrentUser = Depends(require_superadmin),
) -> UsuarioAdmin:
    fila_antes = await _fila_usuario(session, usuario_id, bloquear=True)
    if fila_antes is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No encontrado")

    membresias_antes = await cargar_membresias(session)
    antes = usuario_admin_desde_fila(fila_antes, membresias_antes)
    antes_dict = antes.model_dump(mode="json")

    nuevo_email = payload.email if payload.email is not None else antes.email
    nuevo_nombre = payload.nombre if payload.nombre is not None else antes.nombre
    nuevo_activo = payload.activo if payload.activo is not None else antes.activo
    nuevo_admin_ff = (
        payload.es_admin_ff
        if payload.es_admin_ff is not None
        else antes.es_admin_ff
    )
    nuevo_superadmin = (
        payload.es_superadmin
        if payload.es_superadmin is not None
        else antes.es_superadmin
    )

    if nuevo_email != antes.email:
        existente = await session.scalar(
            text("SELECT 1 FROM usuario WHERE email = :email AND id <> :usuario_id"),
            {"email": nuevo_email, "usuario_id": usuario_id},
        )
        if existente is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ya existe un usuario con ese email.",
            )

    if payload.membresias is not None:
        await validar_empresas(
            session, [membresia.empresa_id for membresia in payload.membresias]
        )

    # No dejar el sistema sin ningún superadmin activo.
    if antes.es_superadmin and antes.activo:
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
            SET email = :email,
                nombre = :nombre,
                activo = :activo,
                es_admin_ff = :es_admin_ff,
                es_superadmin = :es_superadmin
            WHERE id = :usuario_id
            """
        ),
        {
            "usuario_id": usuario_id,
            "email": nuevo_email,
            "nombre": nuevo_nombre,
            "activo": nuevo_activo,
            "es_admin_ff": nuevo_admin_ff,
            "es_superadmin": nuevo_superadmin,
        },
    )

    if payload.membresias is not None:
        await session.execute(
            text("DELETE FROM membresia WHERE usuario_id = :usuario_id"),
            {"usuario_id": usuario_id},
        )
        for membresia in payload.membresias:
            await session.execute(
                text(
                    """
                    INSERT INTO membresia (usuario_id, empresa_id, rol)
                    VALUES (:usuario_id, :empresa_id, CAST(:rol AS rol_enum))
                    """
                ),
                {
                    "usuario_id": usuario_id,
                    "empresa_id": membresia.empresa_id,
                    "rol": membresia.rol,
                },
            )

    fila_despues = await _fila_usuario(session, usuario_id)
    if fila_despues is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No encontrado")
    membresias_despues = await cargar_membresias(session)
    despues = usuario_admin_desde_fila(fila_despues, membresias_despues)

    await registrar_auditoria(
        session,
        actor_id=admin.id,
        empresa_id=(
            despues.membresias[0].empresa_id if despues.membresias else None
        ),
        accion="superadmin_usuario",
        entidad="usuario",
        entidad_id=str(usuario_id),
        antes=antes_dict,
        despues=despues.model_dump(mode="json"),
    )
    return despues
