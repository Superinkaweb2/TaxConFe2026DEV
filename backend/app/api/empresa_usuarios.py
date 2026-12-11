"""Gestión de usuarios de una empresa para administradores de esa empresa."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user, get_db
from app.api.usuarios_comun import (
    ROLES_GESTIONABLES_POR_ADMIN,
    RolMembresia,
    UsuarioEmpresa,
    normalizar_email,
    normalizar_nombre,
    registrar_auditoria,
    requerir_admin_empresa,
)
from app.core.rbac import ROL_ADMIN, CurrentUser

router = APIRouter(tags=["empresa-usuarios"])

USUARIO_EMPRESA_SELECT = """
    u.id::text, u.email::text, u.nombre, u.activo,
    u.es_admin_ff, u.es_superadmin, m.rol::text
"""


class CrearUsuarioEmpresa(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    nombre: str = Field(min_length=1, max_length=200)
    rol: RolMembresia

    @field_validator("email")
    @classmethod
    def _email(cls, valor: str) -> str:
        return normalizar_email(valor)

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, valor: str) -> str:
        return normalizar_nombre(valor)


class ActualizarRolEmpresa(BaseModel):
    rol: RolMembresia


def _usuario_empresa(row: Any) -> UsuarioEmpresa:
    return UsuarioEmpresa(
        id=UUID(str(row["id"])),
        email=str(row["email"]),
        nombre=str(row["nombre"]),
        activo=bool(row["activo"]),
        es_admin_ff=bool(row["es_admin_ff"]),
        es_superadmin=bool(row["es_superadmin"]),
        rol=str(row["rol"]),
    )


def _proteger_administradores(row: Any) -> None:
    """Solo el superadmin puede tocar cuentas o membresías admin."""
    if bool(row["es_admin_ff"]) or bool(row["es_superadmin"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo el superadmin puede gestionar administradores.",
        )
    if str(row["rol"]) == ROL_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo el superadmin puede gestionar administradores.",
        )


def _validar_rol_operativo(rol: str) -> None:
    if rol not in ROLES_GESTIONABLES_POR_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "El rol admin solo lo asigna el superadmin. "
                "Los administradores de empresa gestionan roles operativos."
            ),
        )


async def _membresia_empresa(
    session: AsyncSession,
    empresa_id: UUID,
    usuario_id: UUID,
    *,
    bloquear: bool = False,
) -> Any:
    resultado = await session.execute(
        text(
            f"""
            SELECT {USUARIO_EMPRESA_SELECT}
            FROM membresia m
            JOIN usuario u ON u.id = m.usuario_id
            WHERE m.empresa_id = :empresa_id
              AND m.usuario_id = :usuario_id
            {'FOR UPDATE OF m' if bloquear else ''}
            """
        ),
        {"empresa_id": empresa_id, "usuario_id": usuario_id},
    )
    return resultado.mappings().one_or_none()


@router.get(
    "/empresas/{empresa_id}/usuarios", response_model=list[UsuarioEmpresa]
)
async def listar_usuarios_empresa(
    empresa_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> list[UsuarioEmpresa]:
    requerir_admin_empresa(user, empresa_id)
    resultado = await session.execute(
        text(
            f"""
            SELECT {USUARIO_EMPRESA_SELECT}
            FROM membresia m
            JOIN usuario u ON u.id = m.usuario_id
            WHERE m.empresa_id = :empresa_id
            ORDER BY u.email
            """
        ),
        {"empresa_id": empresa_id},
    )
    return [_usuario_empresa(fila) for fila in resultado.mappings().all()]


@router.post(
    "/empresas/{empresa_id}/usuarios",
    response_model=UsuarioEmpresa,
    status_code=status.HTTP_201_CREATED,
)
async def crear_usuario_empresa(
    empresa_id: UUID,
    payload: CrearUsuarioEmpresa,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> UsuarioEmpresa:
    """Crea o vincula una cuenta sin contraseña, con un rol operativo."""
    requerir_admin_empresa(user, empresa_id)
    _validar_rol_operativo(payload.rol)

    resultado = await session.execute(
        text(
            """
            INSERT INTO usuario (
                email, nombre, password_hash, activo,
                es_admin_ff, es_superadmin
            ) VALUES (
                :email, :nombre, NULL, true, false, false
            )
            ON CONFLICT (email) DO NOTHING
            RETURNING
                id::text, email::text, nombre, activo,
                es_admin_ff, es_superadmin
            """
        ),
        {"email": payload.email, "nombre": payload.nombre},
    )
    fila_usuario = resultado.mappings().one_or_none()
    if fila_usuario is None:
        # No se vinculan cuentas existentes por email: evitaría que un admin
        # de otra empresa "reclame" usuarios ajenos. Eso lo hace el superadmin.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Ya existe una cuenta con ese email. "
                "El superadmin debe asignarla a esta empresa."
            ),
        )

    usuario_id = UUID(str(fila_usuario["id"]))
    await session.execute(
        text(
            """
            INSERT INTO membresia (usuario_id, empresa_id, rol)
            VALUES (:usuario_id, :empresa_id, CAST(:rol AS rol_enum))
            """
        ),
        {
            "usuario_id": usuario_id,
            "empresa_id": empresa_id,
            "rol": payload.rol,
        },
    )

    creado = UsuarioEmpresa(
        id=usuario_id,
        email=str(fila_usuario["email"]),
        nombre=str(fila_usuario["nombre"]),
        activo=bool(fila_usuario["activo"]),
        es_admin_ff=bool(fila_usuario["es_admin_ff"]),
        es_superadmin=bool(fila_usuario["es_superadmin"]),
        rol=payload.rol,
    )
    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="admin_empresa_usuario_crear",
        entidad="usuario",
        entidad_id=str(usuario_id),
        antes=None,
        despues=creado.model_dump(mode="json"),
    )
    return creado


@router.patch(
    "/empresas/{empresa_id}/usuarios/{usuario_id}",
    response_model=UsuarioEmpresa,
)
async def actualizar_rol_usuario_empresa(
    empresa_id: UUID,
    usuario_id: UUID,
    payload: ActualizarRolEmpresa,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> UsuarioEmpresa:
    requerir_admin_empresa(user, empresa_id)
    _validar_rol_operativo(payload.rol)

    fila_antes = await _membresia_empresa(
        session, empresa_id, usuario_id, bloquear=True
    )
    if fila_antes is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El usuario no pertenece a esta empresa.",
        )
    _proteger_administradores(fila_antes)

    await session.execute(
        text(
            """
            UPDATE membresia
            SET rol = CAST(:rol AS rol_enum)
            WHERE empresa_id = :empresa_id AND usuario_id = :usuario_id
            """
        ),
        {
            "empresa_id": empresa_id,
            "usuario_id": usuario_id,
            "rol": payload.rol,
        },
    )

    actualizado = UsuarioEmpresa(
        id=usuario_id,
        email=str(fila_antes["email"]),
        nombre=str(fila_antes["nombre"]),
        activo=bool(fila_antes["activo"]),
        es_admin_ff=bool(fila_antes["es_admin_ff"]),
        es_superadmin=bool(fila_antes["es_superadmin"]),
        rol=payload.rol,
    )
    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="admin_empresa_usuario",
        entidad="usuario",
        entidad_id=str(usuario_id),
        antes=_usuario_empresa(fila_antes).model_dump(mode="json"),
        despues=actualizado.model_dump(mode="json"),
    )
    return actualizado


@router.delete("/empresas/{empresa_id}/usuarios/{usuario_id}")
async def eliminar_usuario_empresa(
    empresa_id: UUID,
    usuario_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, bool]:
    """Quita la membresía de la empresa; no elimina la cuenta global."""
    requerir_admin_empresa(user, empresa_id)

    fila_antes = await _membresia_empresa(
        session, empresa_id, usuario_id, bloquear=True
    )
    if fila_antes is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El usuario no pertenece a esta empresa.",
        )
    _proteger_administradores(fila_antes)

    await session.execute(
        text(
            """
            DELETE FROM membresia
            WHERE empresa_id = :empresa_id AND usuario_id = :usuario_id
            """
        ),
        {"empresa_id": empresa_id, "usuario_id": usuario_id},
    )
    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="admin_empresa_usuario_eliminar",
        entidad="usuario",
        entidad_id=str(usuario_id),
        antes=_usuario_empresa(fila_antes).model_dump(mode="json"),
        despues=None,
    )
    return {"ok": True}
