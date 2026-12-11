"""API de alertas y cruces: RLS, acceso por empresa, RBAC y bitacora."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user, get_db, require_approval_role
from app.core.rbac import (
    ROL_ADMIN,
    ROL_ESPECIALISTA,
    ROL_REVISOR,
    CurrentUser,
)
from app.workers.queue import cruces_job_id, enqueue_run_cruces

router = APIRouter(tags=["alertas"])

ROLES_ALERTAS = (ROL_ADMIN, ROL_ESPECIALISTA, ROL_REVISOR)
ROLES_RESOLUCION = (ROL_REVISOR, ROL_ADMIN)

Severidad = Literal["roja", "ambar", "verde"]
EstadoAlerta = Literal["abierta", "en_revision", "resuelta", "descartada", "obsoleta"]
EstadoDestino = Literal["abierta", "en_revision", "resuelta", "descartada"]

SEVERIDADES = ("roja", "ambar", "verde")
ESTADOS = ("abierta", "en_revision", "resuelta", "descartada", "obsoleta")


class CruceEncolado(BaseModel):
    empresa_id: UUID
    anio_mes: str
    job_id: str
    estado: Literal["encolado", "ya_encolado"]


class CruceUltimo(BaseModel):
    id: UUID
    empresa_id: UUID
    anio_mes: str
    estado: str
    version_motor: str
    cargas_usadas: list[dict[str, Any]]
    resumen: dict[str, Any]
    creado_en: datetime | None


class AlertaResponse(BaseModel):
    id: int
    empresa_id: UUID
    anio_mes: str
    regla_codigo: str
    regla_version: int
    severidad: str
    estado: str
    clave: str
    comprobante_id: int | None
    detalle: dict[str, Any]
    run_id: UUID | None
    creada_en: datetime | None


class AlertaListResponse(BaseModel):
    items: list[AlertaResponse]
    total: int
    limit: int
    offset: int


class AlertaResumenResponse(BaseModel):
    empresa_id: UUID
    anio_mes: str | None
    total: int
    por_severidad: dict[str, int]
    por_estado: dict[str, int]
    por_regla: dict[str, int]


class CambioEstadoRequest(BaseModel):
    estado: EstadoDestino
    motivo: str | None = None


def _validar_anio_mes(anio_mes: str | None) -> str | None:
    if anio_mes is None:
        return None
    if not re.fullmatch(r"\d{6}", anio_mes):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="anio_mes debe ser YYYYMM",
        )
    if not 1 <= int(anio_mes[4:6]) <= 12:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="anio_mes debe contener un mes valido",
        )
    return anio_mes


def _ensure_empresa_access(user: CurrentUser, empresa_id: UUID) -> None:
    if empresa_id not in user.empresa_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene acceso a esta empresa",
        )


def _roles_en_empresa(user: CurrentUser, empresa_id: UUID) -> set[str]:
    roles = user.roles_for(empresa_id)
    if user.es_admin_ff or user.es_superadmin:
        roles.add(ROL_ADMIN)
    return roles


def _ensure_role_empresa(
    user: CurrentUser, empresa_id: UUID, roles_permitidos: tuple[str, ...]
) -> set[str]:
    roles = _roles_en_empresa(user, empresa_id)
    if not roles.intersection(roles_permitidos):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene rol para esta accion en la empresa",
        )
    return roles


def _alerta_from_row(row: Any) -> AlertaResponse:
    mapping = row._mapping if hasattr(row, "_mapping") else row
    return AlertaResponse(
        id=int(mapping["id"]),
        empresa_id=UUID(str(mapping["empresa_id"])),
        anio_mes=str(mapping["anio_mes"]).strip(),
        regla_codigo=str(mapping["regla_codigo"]),
        regla_version=int(mapping["regla_version"]),
        severidad=str(mapping["severidad"]),
        estado=str(mapping["estado"]),
        clave=str(mapping["clave"]),
        comprobante_id=(
            int(mapping["comprobante_id"])
            if mapping["comprobante_id"] is not None
            else None
        ),
        detalle=dict(mapping["detalle"] or {}),
        run_id=(
            UUID(str(mapping["run_id"])) if mapping["run_id"] is not None else None
        ),
        creada_en=mapping["creada_en"],
    )


ALERTA_SELECT = """
    id, empresa_id::text, anio_mes, regla_codigo, regla_version,
    severidad::text, estado, clave, comprobante_id, detalle,
    run_id::text, creada_en
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def _transicion(
    actual: str, nuevo: str
) -> tuple[bool, tuple[str, ...], bool]:
    """Devuelve (permitida, roles, motivo_obligatorio)."""
    if actual == "abierta" and nuevo == "en_revision":
        return True, ROLES_ALERTAS, False
    if actual == "en_revision" and nuevo == "abierta":
        return True, ROLES_ALERTAS, False
    if actual in {"abierta", "en_revision"} and nuevo in {"resuelta", "descartada"}:
        return True, ROLES_RESOLUCION, True
    if actual in {"resuelta", "descartada"} and nuevo == "abierta":
        return True, ROLES_RESOLUCION, True
    return False, (), False


@router.post(
    "/empresas/{empresa_id}/periodos/{anio_mes}/cruces",
    response_model=CruceEncolado,
)
async def encolar_cruces(
    empresa_id: UUID,
    anio_mes: str,
    user: CurrentUser = Depends(get_current_user),
) -> CruceEncolado:
    """Encola `run_cruces` con job id estable; no duplica jobs pendientes."""
    _ensure_empresa_access(user, empresa_id)
    anio_mes = _validar_anio_mes(anio_mes) or anio_mes
    _ensure_role_empresa(user, empresa_id, ROLES_ALERTAS)

    job_id = cruces_job_id(empresa_id, anio_mes)
    encolado = await enqueue_run_cruces(empresa_id, anio_mes)
    return CruceEncolado(
        empresa_id=empresa_id,
        anio_mes=anio_mes,
        job_id=job_id,
        estado="encolado" if encolado is not None else "ya_encolado",
    )


@router.get(
    "/empresas/{empresa_id}/periodos/{anio_mes}/cruces/ultimo",
    response_model=CruceUltimo,
)
async def ultimo_cruce(
    empresa_id: UUID,
    anio_mes: str,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> CruceUltimo:
    """Ultimo cruce del período, con `padron_cargado` y `reglas_omitidas`."""
    _ensure_empresa_access(user, empresa_id)
    anio_mes = _validar_anio_mes(anio_mes) or anio_mes
    _ensure_role_empresa(user, empresa_id, ROLES_ALERTAS)

    result = await session.execute(
        text(
            """
            SELECT
                id::text, empresa_id::text, anio_mes, estado, version_motor,
                cargas_usadas, resumen, creado_en
            FROM cruce_run
            WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes
            ORDER BY creado_en DESC NULLS LAST, id DESC
            LIMIT 1
            """
        ),
        {"empresa_id": empresa_id, "anio_mes": anio_mes},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No hay cruces para el periodo",
        )

    resumen = dict(row["resumen"] or {})
    resumen.setdefault("padron_cargado", False)
    resumen.setdefault("reglas_omitidas", [])
    return CruceUltimo(
        id=UUID(str(row["id"])),
        empresa_id=UUID(str(row["empresa_id"])),
        anio_mes=str(row["anio_mes"]).strip(),
        estado=str(row["estado"]),
        version_motor=str(row["version_motor"]),
        cargas_usadas=list(row["cargas_usadas"] or []),
        resumen=resumen,
        creado_en=row["creado_en"],
    )


@router.get(
    "/empresas/{empresa_id}/alertas",
    response_model=AlertaListResponse,
)
async def listar_alertas(
    empresa_id: UUID,
    anio_mes: str | None = Query(default=None),
    severidad: Severidad | None = Query(default=None),
    estado: EstadoAlerta | None = Query(default=None),
    codigo: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> AlertaListResponse:
    """Lista alertas internas con filtros; RLS y empresa verificada."""
    _ensure_empresa_access(user, empresa_id)
    anio_mes = _validar_anio_mes(anio_mes)
    _ensure_role_empresa(user, empresa_id, ROLES_ALERTAS)

    conditions = ["empresa_id = :empresa_id"]
    params: dict[str, Any] = {
        "empresa_id": empresa_id,
        "limit": limit,
        "offset": offset,
    }
    if anio_mes is not None:
        conditions.append("anio_mes = :anio_mes")
        params["anio_mes"] = anio_mes
    if severidad is not None:
        conditions.append("severidad = :severidad")
        params["severidad"] = severidad
    if estado is not None:
        conditions.append("estado = :estado")
        params["estado"] = estado
    if codigo:
        conditions.append("regla_codigo = :codigo")
        params["codigo"] = codigo.strip()

    where = " AND ".join(conditions)
    total = (
        await session.execute(
            text(f"SELECT count(*) FROM alerta WHERE {where}"), params
        )
    ).scalar_one()
    result = await session.execute(
        text(
            f"""
            SELECT {ALERTA_SELECT}
            FROM alerta
            WHERE {where}
            ORDER BY creada_en DESC NULLS LAST, id DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        params,
    )
    return AlertaListResponse(
        items=[_alerta_from_row(row) for row in result.all()],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/empresas/{empresa_id}/alertas/resumen",
    response_model=AlertaResumenResponse,
)
async def resumen_alertas(
    empresa_id: UUID,
    anio_mes: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> AlertaResumenResponse:
    """Conteo por severidad y estado para el tablero interno."""
    _ensure_empresa_access(user, empresa_id)
    anio_mes = _validar_anio_mes(anio_mes)
    _ensure_role_empresa(user, empresa_id, ROLES_ALERTAS)

    conditions = ["empresa_id = :empresa_id"]
    params: dict[str, Any] = {"empresa_id": empresa_id}
    if anio_mes is not None:
        conditions.append("anio_mes = :anio_mes")
        params["anio_mes"] = anio_mes

    result = await session.execute(
        text(
            f"""
            SELECT severidad::text, estado, regla_codigo, count(*) AS total
            FROM alerta
            WHERE {" AND ".join(conditions)}
            GROUP BY severidad, estado, regla_codigo
            """
        ),
        params,
    )
    por_severidad = {severidad: 0 for severidad in SEVERIDADES}
    por_estado = {estado: 0 for estado in ESTADOS}
    por_regla: dict[str, int] = {}
    total = 0
    for row in result.mappings().all():
        cantidad = int(row["total"])
        total += cantidad
        por_severidad[str(row["severidad"])] = (
            por_severidad.get(str(row["severidad"]), 0) + cantidad
        )
        por_estado[str(row["estado"])] = (
            por_estado.get(str(row["estado"]), 0) + cantidad
        )
        codigo = str(row["regla_codigo"])
        por_regla[codigo] = por_regla.get(codigo, 0) + cantidad

    return AlertaResumenResponse(
        empresa_id=empresa_id,
        anio_mes=anio_mes,
        total=total,
        por_severidad=por_severidad,
        por_estado=por_estado,
        por_regla=por_regla,
    )


@router.post("/alertas/{alerta_id}/estado")
async def cambiar_estado_alerta(
    alerta_id: int,
    payload: CambioEstadoRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Transiciones auditadas; `obsoleta` no se cambia a mano."""
    result = await session.execute(
        text(f"SELECT {ALERTA_SELECT} FROM alerta WHERE id = :alerta_id"),
        {"alerta_id": alerta_id},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alerta no encontrada",
        )

    empresa_id = UUID(str(row["empresa_id"]))
    roles = _ensure_role_empresa(user, empresa_id, ROLES_ALERTAS)
    actual = str(row["estado"])
    nuevo = payload.estado
    motivo = (payload.motivo or "").strip() or None

    if actual == "obsoleta":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Una alerta obsoleta no se cambia manualmente",
        )
    if actual == nuevo:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La alerta ya esta en ese estado",
        )

    permitida, roles_requeridos, motivo_obligatorio = _transicion(actual, nuevo)
    if not permitida:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Transicion no permitida: {actual} -> {nuevo}",
        )
    if not roles.intersection(roles_requeridos):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene rol para esta transicion",
        )
    if motivo_obligatorio and motivo is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="motivo es obligatorio para esta transicion",
        )

    antes = dict(row)
    despues = {**antes, "estado": nuevo, "motivo": motivo}
    await session.execute(
        text("UPDATE alerta SET estado = :estado WHERE id = :alerta_id"),
        {"estado": nuevo, "alerta_id": alerta_id},
    )
    ip = request.client.host if request.client else None
    await session.execute(
        text(
            """
            INSERT INTO bitacora (
                empresa_id, usuario_id, accion, entidad, entidad_id,
                antes, despues, ip
            )
            VALUES (
                :empresa_id, :usuario_id, 'alerta_estado', 'alerta', :entidad_id,
                CAST(:antes AS jsonb), CAST(:despues AS jsonb), CAST(:ip AS inet)
            )
            """
        ),
        {
            "empresa_id": empresa_id,
            "usuario_id": user.id,
            "entidad_id": str(alerta_id),
            "antes": _json(antes),
            "despues": _json(despues),
            "ip": ip,
        },
    )
    return {
        "ok": True,
        "alerta_id": alerta_id,
        "estado": nuevo,
        "motivo": motivo,
    }


@router.post("/alertas/{alerta_id}/aprobar")
async def aprobar_alerta(
    alerta_id: int,
    request: Request,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_approval_role),
) -> dict[str, Any]:
    """Revisor/admin aprueba alerta visible; registra accion en bitacora."""
    result = await session.execute(
        text(
            """
            SELECT id::text, empresa_id::text, estado
            FROM alerta
            WHERE id = :alerta_id
            """
        ),
        {"alerta_id": alerta_id},
    )
    alerta = result.mappings().one_or_none()
    if alerta is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alerta no encontrada")

    empresa_id = UUID(str(alerta["empresa_id"]))
    _ensure_role_empresa(user, empresa_id, ROLES_RESOLUCION)
    if str(alerta["estado"]) == "obsoleta":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Una alerta obsoleta no se cambia manualmente",
        )

    antes = dict(alerta)
    await session.execute(
        text("UPDATE alerta SET estado = 'resuelta' WHERE id = :alerta_id"),
        {"alerta_id": alerta_id},
    )
    despues = {**antes, "estado": "resuelta"}

    ip = request.client.host if request.client else None
    await session.execute(
        text(
            """
            INSERT INTO bitacora (
                empresa_id, usuario_id, accion, entidad, entidad_id,
                antes, despues, ip
            )
            VALUES (
                :empresa_id, :usuario_id, 'aprueba', 'alerta', :entidad_id,
                CAST(:antes AS jsonb), CAST(:despues AS jsonb), CAST(:ip AS inet)
            )
            """
        ),
        {
            "empresa_id": antes["empresa_id"],
            "usuario_id": user.id,
            "entidad_id": str(alerta_id),
            "antes": json.dumps(antes, default=str),
            "despues": json.dumps(despues, default=str),
            "ip": ip,
        },
    )

    return {"ok": True, "alerta_id": alerta_id, "estado": "resuelta"}
