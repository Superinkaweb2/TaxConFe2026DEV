"""Modelos y utilidades compartidas para gestionar usuarios y membresías."""

from __future__ import annotations

import json
import re
from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import ROL_ADMIN, CurrentUser

RolMembresia = Literal["admin", "especialista", "revisor", "cliente"]
ROLES_MEMBRESIA: tuple[str, ...] = ("admin", "especialista", "revisor", "cliente")
# Los administradores de empresa solo reparten roles operativos. Crear o
# modificar otro administrador queda reservado al superadmin.
ROLES_GESTIONABLES_POR_ADMIN: tuple[str, ...] = (
    "especialista",
    "revisor",
    "cliente",
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalizar_email(valor: str) -> str:
    email = valor.strip().lower()
    if len(email) > 254 or not _EMAIL_RE.fullmatch(email):
        raise ValueError("Email inválido.")
    return email


def normalizar_nombre(valor: str) -> str:
    nombre = valor.strip()
    if not nombre:
        raise ValueError("El nombre es obligatorio.")
    return nombre


class MembresiaInput(BaseModel):
    empresa_id: UUID
    rol: RolMembresia


class CrearUsuarioAdmin(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    nombre: str = Field(min_length=1, max_length=200)
    activo: bool = True
    es_admin_ff: bool = False
    es_superadmin: bool = False
    membresias: list[MembresiaInput] = Field(default_factory=list)

    @field_validator("email")
    @classmethod
    def _email(cls, valor: str) -> str:
        return normalizar_email(valor)

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, valor: str) -> str:
        return normalizar_nombre(valor)

    @model_validator(mode="after")
    def _sin_empresas_repetidas(self) -> "CrearUsuarioAdmin":
        empresas = [membresia.empresa_id for membresia in self.membresias]
        if len(empresas) != len(set(empresas)):
            raise ValueError("No se puede repetir una empresa en las membresías.")
        return self


class ActualizarUsuarioAdmin(BaseModel):
    email: str | None = Field(default=None, min_length=3, max_length=254)
    nombre: str | None = Field(default=None, min_length=1, max_length=200)
    activo: bool | None = None
    es_admin_ff: bool | None = None
    es_superadmin: bool | None = None
    # None conserva las membresías actuales; [] las elimina todas.
    membresias: list[MembresiaInput] | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, valor: str | None) -> str | None:
        return normalizar_email(valor) if valor is not None else None

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, valor: str | None) -> str | None:
        return normalizar_nombre(valor) if valor is not None else None

    @model_validator(mode="after")
    def _sin_empresas_repetidas(self) -> "ActualizarUsuarioAdmin":
        if self.membresias is None:
            return self
        empresas = [membresia.empresa_id for membresia in self.membresias]
        if len(empresas) != len(set(empresas)):
            raise ValueError("No se puede repetir una empresa en las membresías.")
        return self


class MembresiaUsuario(BaseModel):
    empresa_id: UUID
    razon_social: str
    ruc: str
    rol: str


class UsuarioAdmin(BaseModel):
    id: UUID
    email: str
    nombre: str
    activo: bool
    es_admin_ff: bool
    es_superadmin: bool
    membresias: list[MembresiaUsuario] = Field(default_factory=list)


class UsuarioEmpresa(BaseModel):
    id: UUID
    email: str
    nombre: str
    activo: bool
    es_admin_ff: bool
    es_superadmin: bool
    rol: str


def _json(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":"))


async def cargar_membresias(
    session: AsyncSession,
) -> dict[UUID, list[MembresiaUsuario]]:
    """Carga las membresías visibles por RLS, agrupadas por usuario."""
    resultado = await session.execute(
        text(
            """
            SELECT
                m.usuario_id::text AS usuario_id,
                m.empresa_id::text AS empresa_id,
                e.razon_social,
                e.ruc::text AS ruc,
                m.rol::text AS rol
            FROM membresia m
            JOIN empresa e ON e.id = m.empresa_id
            ORDER BY e.razon_social, e.ruc
            """
        )
    )
    agrupadas: dict[UUID, list[MembresiaUsuario]] = {}
    for fila in resultado.mappings().all():
        usuario_id = UUID(str(fila["usuario_id"]))
        agrupadas.setdefault(usuario_id, []).append(
            MembresiaUsuario(
                empresa_id=UUID(str(fila["empresa_id"])),
                razon_social=str(fila["razon_social"]),
                ruc=str(fila["ruc"]).strip(),
                rol=str(fila["rol"]),
            )
        )
    return agrupadas


def usuario_admin_desde_fila(
    fila: Any, membresias: dict[UUID, list[MembresiaUsuario]]
) -> UsuarioAdmin:
    usuario_id = UUID(str(fila["id"]))
    return UsuarioAdmin(
        id=usuario_id,
        email=str(fila["email"]),
        nombre=str(fila["nombre"]),
        activo=bool(fila["activo"]),
        es_admin_ff=bool(fila["es_admin_ff"]),
        es_superadmin=bool(fila["es_superadmin"]),
        membresias=membresias.get(usuario_id, []),
    )


async def registrar_auditoria(
    session: AsyncSession,
    *,
    actor_id: UUID,
    empresa_id: UUID | None,
    accion: str,
    entidad: str,
    entidad_id: str,
    antes: dict[str, Any] | None,
    despues: dict[str, Any] | None,
) -> None:
    """Inserta un evento append-only; usa la primera empresa si no se indica."""
    if empresa_id is None:
        empresa_id = await session.scalar(
            text("SELECT id FROM empresa ORDER BY id LIMIT 1")
        )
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
                :empresa_id, :usuario_id, :accion, :entidad, :entidad_id,
                CAST(:antes AS jsonb), CAST(:despues AS jsonb), NULL
            )
            """
        ),
        {
            "empresa_id": empresa_id,
            "usuario_id": actor_id,
            "accion": accion,
            "entidad": entidad,
            "entidad_id": entidad_id,
            "antes": _json(antes) if antes is not None else None,
            "despues": _json(despues) if despues is not None else None,
        },
    )


async def validar_empresas(
    session: AsyncSession, empresa_ids: list[UUID]
) -> None:
    """Comprueba que cada empresa sea visible en el contexto RLS actual."""
    for empresa_id in dict.fromkeys(empresa_ids):
        existe = await session.scalar(
            text("SELECT 1 FROM empresa WHERE id = :empresa_id"),
            {"empresa_id": empresa_id},
        )
        if existe is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Empresa no encontrada: {empresa_id}",
            )


def requerir_admin_empresa(user: CurrentUser, empresa_id: UUID) -> None:
    """Exige membresía admin (o admin FF/superadmin) en la empresa indicada."""
    if empresa_id not in user.empresa_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene acceso a esta empresa.",
        )
    if ROL_ADMIN not in user.roles_for(empresa_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requiere rol admin en esta empresa.",
        )
