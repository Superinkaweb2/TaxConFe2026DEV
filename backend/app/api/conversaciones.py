"""Historial de conversaciones del chat: privado por usuario, RLS y borrado lógico."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import (
    _set_local_empresa_ids,
    _set_local_usuario_id,
    get_current_user,
    get_db,
)
from app.api.usuarios_comun import registrar_auditoria
from app.core.db import rag_session
from app.core.rbac import (
    ROL_ADMIN,
    ROL_CLIENTE,
    ROL_ESPECIALISTA,
    ROL_REVISOR,
    CurrentUser,
)

router = APIRouter(tags=["conversaciones"])

ROLES_CHAT = (ROL_ADMIN, ROL_ESPECIALISTA, ROL_REVISOR, ROL_CLIENTE)

LIMITE_CONVERSACIONES_DEFECTO = 20
LIMITE_CONVERSACIONES_MAX = 50
LIMITE_MENSAJES_DEFECTO = 50
LIMITE_MENSAJES_MAX = 100
TITULO_INICIAL_MAX = 60
TITULO_MAX = 120


class ConversacionOut(BaseModel):
    id: UUID
    empresa_id: UUID
    titulo: str
    creada_en: datetime
    actualizada_en: datetime


class ConversacionListaOut(BaseModel):
    items: list[ConversacionOut]
    total: int
    limit: int
    offset: int


class MensajeConversacionOut(BaseModel):
    id: UUID
    pregunta: str | None
    respuesta: dict[str, Any]
    creado_en: datetime


class MensajesConversacionOut(BaseModel):
    conversacion: ConversacionOut
    items: list[MensajeConversacionOut]
    total: int
    limit: int
    offset: int


class RenombrarConversacion(BaseModel):
    titulo: str = Field(min_length=1, max_length=TITULO_MAX)

    @field_validator("titulo")
    @classmethod
    def titulo_con_contenido(cls, valor: str) -> str:
        limpio = valor.strip()
        if not limpio:
            raise ValueError("El título no puede estar vacío.")
        return limpio


class ConversacionEliminadaOut(BaseModel):
    id: UUID
    eliminada_en: datetime


def ensure_chat_access(user: CurrentUser, empresa_id: UUID) -> None:
    """Comprueba el rol del usuario en la empresa concreta (no global)."""
    roles = user.roles_for(empresa_id)
    if user.es_admin_ff or user.es_superadmin:
        roles.add(ROL_ADMIN)
    if empresa_id not in user.empresa_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene acceso a esta empresa",
        )
    if not roles.intersection(ROLES_CHAT):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene rol para usar el asistente en esta empresa",
        )


def titulo_inicial(pregunta: str) -> str:
    """Primeros ~60 caracteres de la primera pregunta, sin LLM."""
    limpio = " ".join(pregunta.split())
    if not limpio:
        return "Nueva conversación"
    if len(limpio) <= TITULO_INICIAL_MAX:
        return limpio
    return limpio[:TITULO_INICIAL_MAX].rstrip() or "Nueva conversación"


def _ids_auditoria(
    conversacion_id: UUID, empresa_id: UUID, owner_id: UUID
) -> dict[str, str]:
    """Solo identificadores: nunca pregunta ni título en bitácora."""
    return {
        "conversacion_id": str(conversacion_id),
        "empresa_id": str(empresa_id),
        "owner_id": str(owner_id),
    }


async def _fijar_contexto_rag(
    session: AsyncSession, user: CurrentUser
) -> None:
    await _set_local_empresa_ids(session, user.empresa_ids)
    await _set_local_usuario_id(session, user.id)


@router.get(
    "/empresas/{empresa_id}/conversaciones",
    response_model=ConversacionListaOut,
)
async def listar_conversaciones(
    empresa_id: UUID,
    limit: int = Query(
        default=LIMITE_CONVERSACIONES_DEFECTO,
        ge=1,
        le=LIMITE_CONVERSACIONES_MAX,
    ),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(get_current_user),
) -> ConversacionListaOut:
    ensure_chat_access(user, empresa_id)
    async with rag_session() as session:
        async with session.begin():
            await _fijar_contexto_rag(session, user)
            params = {
                "empresa_id": empresa_id,
                "owner_id": user.id,
                "limit": limit,
                "offset": offset,
            }
            total = int(
                (
                    await session.execute(
                        text(
                            """
                            SELECT count(*)
                            FROM conversacion
                            WHERE empresa_id = :empresa_id
                              AND owner_id = :owner_id
                              AND eliminada_en IS NULL
                            """
                        ),
                        params,
                    )
                ).scalar_one()
            )
            filas = (
                (
                    await session.execute(
                        text(
                            """
                            SELECT id, empresa_id, titulo, creada_en,
                                actualizada_en
                            FROM conversacion
                            WHERE empresa_id = :empresa_id
                              AND owner_id = :owner_id
                              AND eliminada_en IS NULL
                            ORDER BY actualizada_en DESC, id DESC
                            LIMIT :limit OFFSET :offset
                            """
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
    return ConversacionListaOut(
        items=[ConversacionOut(**dict(fila)) for fila in filas],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/conversaciones/{conversacion_id}/mensajes",
    response_model=MensajesConversacionOut,
)
async def listar_mensajes_conversacion(
    conversacion_id: UUID,
    limit: int = Query(
        default=LIMITE_MENSAJES_DEFECTO,
        ge=1,
        le=LIMITE_MENSAJES_MAX,
    ),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(get_current_user),
) -> MensajesConversacionOut:
    async with rag_session() as session:
        async with session.begin():
            await _fijar_contexto_rag(session, user)
            conversacion = (
                (
                    await session.execute(
                        text(
                            """
                            SELECT id, empresa_id, titulo, creada_en,
                                actualizada_en
                            FROM conversacion
                            WHERE id = :conversacion_id
                              AND owner_id = :owner_id
                              AND eliminada_en IS NULL
                            """
                        ),
                        {
                            "conversacion_id": conversacion_id,
                            "owner_id": user.id,
                        },
                    )
                )
                .mappings()
                .one_or_none()
            )
            if conversacion is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversación no encontrada.",
                )
            empresa_id = UUID(str(conversacion["empresa_id"]))
            ensure_chat_access(user, empresa_id)

            params = {
                "conversacion_id": conversacion_id,
                "empresa_id": empresa_id,
                "owner_id": user.id,
                "limit": limit,
                "offset": offset,
            }
            total = int(
                (
                    await session.execute(
                        text(
                            """
                            SELECT count(*)
                            FROM consulta_ia ci
                            JOIN conversacion c
                              ON c.id = ci.conversacion_id
                            WHERE ci.conversacion_id = :conversacion_id
                              AND ci.empresa_id = c.empresa_id
                              AND c.empresa_id = :empresa_id
                              AND c.owner_id = :owner_id
                              AND c.eliminada_en IS NULL
                            """
                        ),
                        params,
                    )
                ).scalar_one()
            )
            filas = (
                (
                    await session.execute(
                        text(
                            """
                            SELECT ci.id, ci.pregunta, ci.respuesta,
                                ci.creado_en
                            FROM consulta_ia ci
                            JOIN conversacion c
                              ON c.id = ci.conversacion_id
                            WHERE ci.conversacion_id = :conversacion_id
                              AND ci.empresa_id = c.empresa_id
                              AND c.empresa_id = :empresa_id
                              AND c.owner_id = :owner_id
                              AND c.eliminada_en IS NULL
                            ORDER BY ci.creado_en ASC, ci.id ASC
                            LIMIT :limit OFFSET :offset
                            """
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
    return MensajesConversacionOut(
        conversacion=ConversacionOut(**dict(conversacion)),
        items=[
            MensajeConversacionOut(
                id=fila["id"],
                pregunta=fila["pregunta"],
                respuesta=fila["respuesta"],
                creado_en=fila["creado_en"],
            )
            for fila in filas
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/conversaciones/{conversacion_id}",
    response_model=ConversacionOut,
)
async def renombrar_conversacion(
    conversacion_id: UUID,
    payload: RenombrarConversacion,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> ConversacionOut:
    actual = (
        (
            await session.execute(
                text(
                    """
                    SELECT id, empresa_id, owner_id
                    FROM conversacion
                    WHERE id = :conversacion_id
                      AND owner_id = :owner_id
                      AND eliminada_en IS NULL
                    """
                ),
                {"conversacion_id": conversacion_id, "owner_id": user.id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if actual is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversación no encontrada.",
        )
    empresa_id = UUID(str(actual["empresa_id"]))
    ensure_chat_access(user, empresa_id)

    fila = (
        (
            await session.execute(
                text(
                    """
                    UPDATE conversacion
                    SET titulo = :titulo, actualizada_en = now()
                    WHERE id = :conversacion_id
                      AND empresa_id = :empresa_id
                      AND owner_id = :owner_id
                      AND eliminada_en IS NULL
                    RETURNING id, empresa_id, titulo, creada_en, actualizada_en
                    """
                ),
                {
                    "conversacion_id": conversacion_id,
                    "empresa_id": empresa_id,
                    "owner_id": user.id,
                    "titulo": payload.titulo,
                },
            )
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversación no encontrada.",
        )

    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="conversacion_renombrar",
        entidad="conversacion",
        entidad_id=str(conversacion_id),
        antes=_ids_auditoria(conversacion_id, empresa_id, user.id),
        despues=_ids_auditoria(conversacion_id, empresa_id, user.id),
    )
    return ConversacionOut(**dict(fila))


@router.delete(
    "/conversaciones/{conversacion_id}",
    response_model=ConversacionEliminadaOut,
)
async def eliminar_conversacion(
    conversacion_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> ConversacionEliminadaOut:
    actual = (
        (
            await session.execute(
                text(
                    """
                    SELECT id, empresa_id, owner_id
                    FROM conversacion
                    WHERE id = :conversacion_id
                      AND owner_id = :owner_id
                      AND eliminada_en IS NULL
                    """
                ),
                {"conversacion_id": conversacion_id, "owner_id": user.id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if actual is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversación no encontrada.",
        )
    empresa_id = UUID(str(actual["empresa_id"]))
    ensure_chat_access(user, empresa_id)

    fila = (
        (
            await session.execute(
                text(
                    """
                    UPDATE conversacion
                    SET eliminada_en = now(), actualizada_en = now()
                    WHERE id = :conversacion_id
                      AND empresa_id = :empresa_id
                      AND owner_id = :owner_id
                      AND eliminada_en IS NULL
                    RETURNING id, eliminada_en
                    """
                ),
                {
                    "conversacion_id": conversacion_id,
                    "empresa_id": empresa_id,
                    "owner_id": user.id,
                },
            )
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversación no encontrada.",
        )

    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="conversacion_eliminar",
        entidad="conversacion",
        entidad_id=str(conversacion_id),
        antes=_ids_auditoria(conversacion_id, empresa_id, user.id),
        despues=_ids_auditoria(conversacion_id, empresa_id, user.id),
    )
    return ConversacionEliminadaOut(
        id=fila["id"], eliminada_en=fila["eliminada_en"]
    )
