"""Mis empresas bajo RLS."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user, get_db
from app.core.rbac import ROL_ADMIN, CurrentUser

router = APIRouter(prefix="/empresas", tags=["empresas"])


class Empresa(BaseModel):
    id: UUID
    ruc: str
    razon_social: str
    regimen: str | None
    config: dict[str, object]
    activo: bool
    creado_en: datetime | None
    roles: list[str]


EMPRESA_SELECT = """
    id::text, ruc::text, razon_social, regimen,
    config, activo, creado_en
"""


def _empresa_from_row(row, user: CurrentUser) -> Empresa:
    empresa_id = UUID(str(row["id"]))
    roles = user.roles_for(empresa_id)
    if user.es_admin_ff or user.es_superadmin:
        roles.add(ROL_ADMIN)
    return Empresa(
        id=empresa_id,
        ruc=str(row["ruc"]).strip(),
        razon_social=str(row["razon_social"]),
        regimen=row["regimen"],
        config=dict(row["config"] or {}),
        activo=bool(row["activo"]),
        creado_en=row["creado_en"],
        roles=sorted(roles),
    )


@router.get("", response_model=list[Empresa])
async def listar_empresas(
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> list[Empresa]:
    """Devuelve solo empresas permitidas por RLS `app.empresa_ids`."""
    result = await session.execute(
        text(
            f"""
            SELECT {EMPRESA_SELECT}
            FROM empresa
            ORDER BY razon_social
            """
        )
    )
    return [_empresa_from_row(row, user) for row in result.mappings().all()]


@router.get("/{empresa_id}", response_model=Empresa)
async def obtener_empresa(
    empresa_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> Empresa:
    """Empresa visible por RLS; 404 si no existe o no está permitida."""
    result = await session.execute(
        text(f"SELECT {EMPRESA_SELECT} FROM empresa WHERE id = :empresa_id"),
        {"empresa_id": empresa_id},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Empresa no encontrada",
        )
    return _empresa_from_row(row, user)
