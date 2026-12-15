"""Evaluación de respuestas del asistente (T7.B, semántica provisional v0).

No usa Redis. Registra propuestas y revisiones en Neon con auditoría append-only.
"""

from __future__ import annotations

import json

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user, get_db
from app.api.usuarios_comun import registrar_auditoria
from app.core.config import settings
from app.core.rbac import ROL_ADMIN, ROL_ESPECIALISTA, ROL_REVISOR, ROL_SUPERADMIN, CurrentUser

router = APIRouter(tags=["evaluaciones"])

AccionEvaluacion = Literal["guardar", "cargar", "borrar", "corregir"]
DecisionRevision = Literal["aprobar", "rechazar"]
EstadoEvaluacion = Literal["pendiente_revision", "aprobada", "rechazada", "desaprobada"]

ROLES_REVISION = (ROL_REVISOR, ROL_ADMIN, ROL_SUPERADMIN)


class EvaluacionCrear(BaseModel):
    accion: AccionEvaluacion
    texto_corregido: str | None = Field(default=None, max_length=10000)
    comentario_autor: str | None = Field(default=None, max_length=2000)


class RevisionCrear(BaseModel):
    decision: DecisionRevision
    comentario: str | None = Field(default=None, max_length=2000)


class EvaluacionOut(BaseModel):
    id: UUID
    empresa_id: UUID
    consulta_ia_id: UUID
    autor_id: UUID
    autor_nombre: str | None = None
    autor_email: str | None = None
    accion: str
    estado: str
    respuesta_snapshot: dict[str, Any]
    texto_corregido: str | None
    comentario_autor: str | None
    version_semantica: str
    creado_en: datetime
    pregunta: str | None = None
    ultima_decision: str | None = None
    ultimo_comentario_supervisor: str | None = None
    ultimo_supervisor_id: UUID | None = None
    ultimo_supervisor_nombre: str | None = None
    ultima_revision_en: datetime | None = None


def _asegurar_habilitada() -> None:
    if not settings.evaluacion_habilitada:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La evaluación de respuestas no está habilitada.",
        )


def _roles_empresa(user: CurrentUser, empresa_id: UUID) -> set[str]:
    roles = user.roles_for(empresa_id)
    if empresa_id not in user.empresa_ids and not (user.es_admin_ff or user.es_superadmin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene acceso a esta empresa",
        )
    return roles


def _exigir_especialista(user: CurrentUser, empresa_id: UUID) -> None:
    roles = _roles_empresa(user, empresa_id)
    if ROL_ESPECIALISTA not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo el especialista puede evaluar respuestas.",
        )


def _exigir_revisor(user: CurrentUser, empresa_id: UUID) -> None:
    roles = _roles_empresa(user, empresa_id)
    if not roles.intersection(ROLES_REVISION):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene rol para revisar evaluaciones en esta empresa.",
        )


def _estado_inicial(accion: str) -> str:
    # Semántica provisional v0 (DISENO §9.1 / TAREAS T7.B).
    if accion == "borrar":
        return "desaprobada"  # borrado lógico, nunca físico
    return "pendiente_revision"  # guardar/cargar/corregir envían a revisión


def _normalizar_texto(valor: str | None) -> str | None:
    if valor is None:
        return None
    limpio = valor.strip()
    return limpio or None


def _fila_a_out(row: dict[str, Any]) -> EvaluacionOut:
    snapshot = row.get("respuesta_snapshot")
    if not isinstance(snapshot, dict):
        snapshot = {"valor": snapshot}
    return EvaluacionOut(
        id=row["id"],
        empresa_id=row["empresa_id"],
        consulta_ia_id=row["consulta_ia_id"],
        autor_id=row["autor_id"],
        autor_nombre=row.get("autor_nombre"),
        autor_email=row.get("autor_email"),
        accion=row["accion"],
        estado=row["estado"],
        respuesta_snapshot=snapshot,
        texto_corregido=row.get("texto_corregido"),
        comentario_autor=row.get("comentario_autor"),
        version_semantica=row["version_semantica"],
        creado_en=row["creado_en"],
        pregunta=row.get("pregunta"),
        ultima_decision=row.get("ultima_decision"),
        ultimo_comentario_supervisor=row.get("ultimo_comentario_supervisor"),
        ultimo_supervisor_id=row.get("ultimo_supervisor_id"),
        ultimo_supervisor_nombre=row.get("ultimo_supervisor_nombre"),
        ultima_revision_en=row.get("ultima_revision_en"),
    )


_SELECT_LISTA = """
    SELECT
        e.id,
        e.empresa_id,
        e.consulta_ia_id,
        e.autor_id,
        u.nombre AS autor_nombre,
        u.email AS autor_email,
        e.accion,
        e.estado,
        e.respuesta_snapshot,
        e.texto_corregido,
        e.comentario_autor,
        e.version_semantica,
        e.creado_en,
        c.pregunta,
        r.decision AS ultima_decision,
        r.comentario AS ultimo_comentario_supervisor,
        r.supervisor_id AS ultimo_supervisor_id,
        us.nombre AS ultimo_supervisor_nombre,
        r.creado_en AS ultima_revision_en
    FROM evaluacion_respuesta e
    LEFT JOIN usuario u ON u.id = e.autor_id
    LEFT JOIN consulta_ia c ON c.id = e.consulta_ia_id
    LEFT JOIN LATERAL (
        SELECT er.decision, er.comentario, er.supervisor_id, er.creado_en
        FROM evaluacion_revision er
        WHERE er.evaluacion_id = e.id
        ORDER BY er.creado_en DESC, er.id DESC
        LIMIT 1
    ) r ON TRUE
    LEFT JOIN usuario us ON us.id = r.supervisor_id
"""


@router.post(
    "/empresas/{empresa_id}/consultas/{consulta_id}/evaluaciones",
    response_model=EvaluacionOut,
    status_code=status.HTTP_201_CREATED,
)
async def crear_evaluacion(
    empresa_id: UUID,
    consulta_id: UUID,
    payload: EvaluacionCrear,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> EvaluacionOut:
    _asegurar_habilitada()
    _exigir_especialista(user, empresa_id)

    texto_corregido = _normalizar_texto(payload.texto_corregido)
    comentario_autor = _normalizar_texto(payload.comentario_autor)
    if payload.accion == "corregir" and not texto_corregido:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La corrección requiere el texto corregido.",
        )
    if payload.accion != "corregir":
        texto_corregido = None

    consulta = (
        await session.execute(
            text(
                """
                SELECT id, empresa_id, pregunta, respuesta
                FROM consulta_ia
                WHERE id = :consulta_id AND empresa_id = :empresa_id
                """
            ),
            {"consulta_id": consulta_id, "empresa_id": empresa_id},
        )
    ).mappings().one_or_none()
    if consulta is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Consulta no encontrada para esta empresa.",
        )

    snapshot = consulta["respuesta"]
    if not isinstance(snapshot, dict):
        snapshot = {"respuesta": snapshot}
    # Asegura trazabilidad mínima del snapshot.
    snapshot = {
        **snapshot,
        "consulta_ia_id": str(consulta["id"]),
        "pregunta": consulta.get("pregunta"),
    }

    estado = _estado_inicial(payload.accion)
    fila = (
        await session.execute(
            text(
                """
                INSERT INTO evaluacion_respuesta (
                    empresa_id, consulta_ia_id, autor_id, accion, estado,
                    respuesta_snapshot, texto_corregido, comentario_autor, version_semantica
                ) VALUES (
                    :empresa_id, :consulta_ia_id, :autor_id, :accion, :estado,
                    CAST(:respuesta_snapshot AS jsonb), :texto_corregido, :comentario_autor,
                    :version_semantica
                )
                RETURNING id, empresa_id, consulta_ia_id, autor_id, accion, estado,
                    respuesta_snapshot, texto_corregido, comentario_autor,
                    version_semantica, creado_en
                """
            ),
            {
                "empresa_id": empresa_id,
                "consulta_ia_id": consulta_id,
                "autor_id": user.id,
                "accion": payload.accion,
                "estado": estado,
                "respuesta_snapshot": json.dumps(snapshot, ensure_ascii=False, default=str),
                "texto_corregido": texto_corregido,
                "comentario_autor": comentario_autor,
                "version_semantica": settings.evaluacion_semantica_version,
            },
        )
    ).mappings().one()

    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="evaluacion_crear",
        entidad="evaluacion_respuesta",
        entidad_id=str(fila["id"]),
        antes=None,
        despues={
            "accion": payload.accion,
            "estado": estado,
            "consulta_ia_id": str(consulta_id),
            "version_semantica": settings.evaluacion_semantica_version,
            "tiene_texto_corregido": bool(texto_corregido),
        },
    )
    # Re-lee con joins para respuesta completa.
    creada = (
        await session.execute(
            text(_SELECT_LISTA + " WHERE e.id = :id AND e.empresa_id = :empresa_id"),
            {"id": fila["id"], "empresa_id": empresa_id},
        )
    ).mappings().one()
    return _fila_a_out(dict(creada))


@router.get("/empresas/{empresa_id}/evaluaciones", response_model=list[EvaluacionOut])
async def listar_evaluaciones(
    empresa_id: UUID,
    estado: EstadoEvaluacion | None = None,
    autor_id: UUID | None = None,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> list[EvaluacionOut]:
    _asegurar_habilitada()
    roles = _roles_empresa(user, empresa_id)
    es_supervisor = bool(roles.intersection(ROLES_REVISION))
    es_especialista = ROL_ESPECIALISTA in roles
    if not (es_supervisor or es_especialista):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene rol para ver evaluaciones en esta empresa.",
        )

    filtros = ["e.empresa_id = :empresa_id"]
    params: dict[str, Any] = {"empresa_id": empresa_id}
    if estado:
        filtros.append("e.estado = :estado")
        params["estado"] = estado
    # Especialista solo ve sus propias evaluaciones; supervisor ve todas.
    if es_especialista and not es_supervisor:
        filtros.append("e.autor_id = :autor_filtro")
        params["autor_filtro"] = user.id
    elif autor_id:
        filtros.append("e.autor_id = :autor_filtro")
        params["autor_filtro"] = autor_id

    where = " WHERE " + " AND ".join(filtros)
    filas = (
        await session.execute(
            text(_SELECT_LISTA + where + " ORDER BY e.creado_en DESC, e.id DESC LIMIT 200"),
            params,
        )
    ).mappings().all()
    return [_fila_a_out(dict(fila)) for fila in filas]


@router.post(
    "/empresas/{empresa_id}/evaluaciones/{evaluacion_id}/revision",
    response_model=EvaluacionOut,
)
async def revisar_evaluacion(
    empresa_id: UUID,
    evaluacion_id: UUID,
    payload: RevisionCrear,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> EvaluacionOut:
    _asegurar_habilitada()
    _exigir_revisor(user, empresa_id)

    evaluacion = (
        await session.execute(
            text(
                """
                SELECT id, empresa_id, autor_id, accion, estado, version_semantica
                FROM evaluacion_respuesta
                WHERE id = :id AND empresa_id = :empresa_id
                FOR UPDATE
                """
            ),
            {"id": evaluacion_id, "empresa_id": empresa_id},
        )
    ).mappings().one_or_none()
    if evaluacion is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evaluación no encontrada.",
        )

    if evaluacion["autor_id"] == user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No puedes revisar tu propia evaluación.",
        )
    if evaluacion["estado"] != "pendiente_revision":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se pueden revisar evaluaciones pendientes.",
        )

    nuevo_estado = "aprobada" if payload.decision == "aprobar" else "rechazada"
    comentario = _normalizar_texto(payload.comentario)

    await session.execute(
        text(
            """
            INSERT INTO evaluacion_revision (
                empresa_id, evaluacion_id, supervisor_id, decision, comentario
            ) VALUES (
                :empresa_id, :evaluacion_id, :supervisor_id, :decision, :comentario
            )
            """
        ),
        {
            "empresa_id": empresa_id,
            "evaluacion_id": evaluacion_id,
            "supervisor_id": user.id,
            "decision": payload.decision,
            "comentario": comentario,
        },
    )

    await session.execute(
        text(
            """
            UPDATE evaluacion_respuesta
            SET estado = :estado
            WHERE id = :id AND empresa_id = :empresa_id
            """
        ),
        {"estado": nuevo_estado, "id": evaluacion_id, "empresa_id": empresa_id},
    )

    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="evaluacion_revisar",
        entidad="evaluacion_respuesta",
        entidad_id=str(evaluacion_id),
        antes={"estado": evaluacion["estado"], "accion": evaluacion["accion"]},
        despues={
            "estado": nuevo_estado,
            "decision": payload.decision,
            "comentario": comentario,
            "version_semantica": evaluacion["version_semantica"],
        },
    )
    actualizada = (
        await session.execute(
            text(_SELECT_LISTA + " WHERE e.id = :id AND e.empresa_id = :empresa_id"),
            {"id": evaluacion_id, "empresa_id": empresa_id},
        )
    ).mappings().one()
    return _fila_a_out(dict(actualizada))
