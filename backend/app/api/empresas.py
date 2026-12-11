"""Mis empresas bajo RLS."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user, get_db
from app.api.usuarios_comun import registrar_auditoria
from app.core.rbac import ROL_ADMIN, CurrentUser, Membership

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


class CrearEmpresa(BaseModel):
    ruc: str = Field(min_length=11, max_length=11)
    razon_social: str = Field(min_length=1, max_length=300)
    regimen: str | None = Field(default=None, max_length=100)

    @field_validator("ruc")
    @classmethod
    def _ruc(cls, valor: str) -> str:
        ruc = valor.strip()
        if len(ruc) != 11 or not ruc.isdigit():
            raise ValueError("El RUC debe tener exactamente 11 dígitos.")
        return ruc

    @field_validator("razon_social")
    @classmethod
    def _razon_social(cls, valor: str) -> str:
        razon_social = valor.strip()
        if not razon_social:
            raise ValueError("La razón social es obligatoria.")
        return razon_social

    @field_validator("regimen")
    @classmethod
    def _regimen(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        regimen = valor.strip()
        return regimen or None


async def _ampliar_contexto_empresas(
    session: AsyncSession, empresa_ids: list[UUID], nueva_empresa_id: UUID
) -> None:
    """Incluye la empresa recién creada en el contexto RLS de la transacción."""
    ids = [str(empresa_id) for empresa_id in empresa_ids]
    nuevo = str(nueva_empresa_id)
    if nuevo not in ids:
        ids.append(nuevo)
    await session.execute(
        text(f"SET LOCAL app.empresa_ids = '{','.join(ids)}'")
    )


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


@router.post("", response_model=Empresa, status_code=status.HTTP_201_CREATED)
async def crear_empresa(
    payload: CrearEmpresa,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> Empresa:
    """Registra una empresa; solo usuarios con rol admin pueden crearla."""
    if not user.has_role(ROL_ADMIN):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requiere rol admin para registrar empresas.",
        )

    empresa_id = uuid4()
    await _ampliar_contexto_empresas(session, user.empresa_ids, empresa_id)

    try:
        resultado = await session.execute(
            text(
                f"""
                INSERT INTO empresa (id, ruc, razon_social, regimen, config)
                VALUES (
                    :id, :ruc, :razon_social, :regimen, CAST('{{}}' AS jsonb)
                )
                RETURNING {EMPRESA_SELECT}
                """
            ),
            {
                "id": empresa_id,
                "ruc": payload.ruc,
                "razon_social": payload.razon_social,
                "regimen": payload.regimen,
            },
        )
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe una empresa con ese RUC.",
        ) from exc

    fila = resultado.mappings().one()

    # El creador queda como administrador de la nueva empresa.
    await session.execute(
        text(
            """
            INSERT INTO membresia (usuario_id, empresa_id, rol)
            VALUES (:usuario_id, :empresa_id, 'admin')
            ON CONFLICT (usuario_id, empresa_id)
            DO UPDATE SET rol = EXCLUDED.rol
            """
        ),
        {"usuario_id": user.id, "empresa_id": empresa_id},
    )

    # Refleja el nuevo acceso en el usuario de la petición para la respuesta.
    user.memberships.append(Membership(empresa_id=empresa_id, rol=ROL_ADMIN))
    if empresa_id not in user.empresa_ids:
        user.empresa_ids.append(empresa_id)
    empresa = _empresa_from_row(fila, user)

    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="empresa_crear",
        entidad="empresa",
        entidad_id=str(empresa_id),
        antes=None,
        despues=empresa.model_dump(mode="json"),
    )
    return empresa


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
