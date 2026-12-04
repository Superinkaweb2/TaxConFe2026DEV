"""Mis empresas bajo RLS."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends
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


@router.get("", response_model=list[Empresa])
async def listar_empresas(
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> list[Empresa]:
    """Devuelve solo empresas permitidas por RLS `app.empresa_ids`."""
    result = await session.execute(
        text(
            """
            SELECT
                id::text, ruc::text, razon_social, regimen,
                config, activo, creado_en
            FROM empresa
            ORDER BY razon_social
            """
        )
    )
    empresas: list[Empresa] = []
    for row in result.mappings().all():
        empresa_id = UUID(str(row["id"]))
        roles = user.roles_for(empresa_id)
        if user.es_admin_ff:
            roles.add(ROL_ADMIN)
        empresas.append(
            Empresa(
                id=empresa_id,
                ruc=str(row["ruc"]).strip(),
                razon_social=str(row["razon_social"]),
                regimen=row["regimen"],
                config=dict(row["config"] or {}),
                activo=bool(row["activo"]),
                creado_en=row["creado_en"],
                roles=sorted(roles),
            )
        )
    return empresas
