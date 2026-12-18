"""API del asistente: RBAC, conexión RAG restringida y auditoría append-only."""

import ipaddress
import json
import logging
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import (
    _set_local_empresa_ids,
    _set_local_usuario_id,
    get_current_user,
    get_db,
    require_role,
)
from app.api.conversaciones import ensure_chat_access, titulo_inicial
from app.core.db import rag_engine, rag_session
from app.core.rbac import ROL_ADMIN, ROL_ESPECIALISTA, ROL_REVISOR, CurrentUser
from app.rag.privado import ArchivosContexto
from app.rag.providers import crear_embedding_provider, crear_llm_provider
from app.rag.retrieve import NIVEL_ETIQUETAS
from app.rag.service import ProveedoresRAG, responder

router = APIRouter(tags=["rag"])
logger = logging.getLogger(__name__)
# El catálogo de fuentes sigue reservado a roles internos. El calentamiento no:
# cualquier usuario autenticado que abra el asistente (incluido el cliente)
# calienta la GPU, sin tocar scaledown ni costos.
ROLES_CORPUS = (ROL_ADMIN, ROL_ESPECIALISTA, ROL_REVISOR)


class ChatRequest(BaseModel):
    pregunta: str = Field(min_length=1, max_length=1000)
    fecha_referencia: date | None = None
    conversacion_id: UUID | None = None
    archivo_ids: list[UUID] | None = None

    @field_validator("pregunta")
    @classmethod
    def pregunta_con_contenido(cls, valor: str) -> str:
        valor = valor.strip()
        if not valor:
            raise ValueError("La pregunta no puede estar vacía.")
        return valor


class FuenteResponse(BaseModel):
    id: UUID
    titulo: str
    nivel: int
    nivel_etiqueta: str
    numero: str | None
    vigente_desde: date | None
    vigente_hasta: date | None
    es_prueba: bool
    cantidad_fragmentos: int


def get_rag_providers() -> ProveedoresRAG:
    """Punto de sustitución por proveedores falsos en las pruebas de API."""
    return ProveedoresRAG(crear_llm_provider(), crear_embedding_provider())


def _json(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, default=str, separators=(",", ":"))


async def _auditar_consulta(
    request: Request,
    user: CurrentUser,
    empresa_id: UUID,
    pregunta: str,
    resultado: dict,
    modelo: str,
    conversacion_id: UUID | None,
    archivo_ids: tuple[UUID, ...] = (),
) -> tuple[UUID, UUID]:
    """Inserta conversación si falta, consulta y bitácora en una transacción."""
    consulta_id = uuid4()
    chunk_ids = [
        int(fragmento["chunk_id"])
        for fragmento in resultado["fragmentos_usados"]
    ]
    normalizacion = resultado.get("normalizacion") or {}
    host = request.client.host if request.client else None
    try:
        ip = str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        ip = None
    async with rag_session() as session:
        async with session.begin():
            await _set_local_empresa_ids(session, user.empresa_ids)
            await _set_local_usuario_id(session, user.id)
            if conversacion_id is None:
                conversacion_id = uuid4()
                await session.execute(
                    text(
                        """
                        INSERT INTO conversacion (
                            id, empresa_id, owner_id, titulo
                        ) VALUES (
                            :id, :empresa_id, :owner_id, :titulo
                        )
                        """
                    ),
                    {
                        "id": conversacion_id,
                        "empresa_id": empresa_id,
                        "owner_id": user.id,
                        "titulo": titulo_inicial(pregunta),
                    },
                )
            else:
                actualizada = await session.execute(
                    text(
                        """
                        UPDATE conversacion
                        SET actualizada_en = now()
                        WHERE id = :id
                          AND empresa_id = :empresa_id
                          AND owner_id = :owner_id
                          AND eliminada_en IS NULL
                        """
                    ),
                    {
                        "id": conversacion_id,
                        "empresa_id": empresa_id,
                        "owner_id": user.id,
                    },
                )
                if actualizada.rowcount != 1:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Conversación no encontrada.",
                    )
            await session.execute(
                text(
                    """
                    INSERT INTO consulta_ia (
                        id, empresa_id, usuario_id, conversacion_id, pregunta,
                        respuesta, chunk_ids, abstuvo, conflicto, modelo, modo,
                        motivo_modo, archivo_ids
                    ) VALUES (
                        :id, :empresa_id, :usuario_id, :conversacion_id,
                        :pregunta, CAST(:respuesta AS jsonb), :chunk_ids,
                        :abstuvo, :conflicto, :modelo, :modo, :motivo_modo,
                        :archivo_ids
                    )
                    """
                ),
                {
                    "id": consulta_id,
                    "empresa_id": empresa_id,
                    "usuario_id": user.id,
                    "conversacion_id": conversacion_id,
                    "pregunta": pregunta,
                    "respuesta": _json(resultado),
                    "chunk_ids": chunk_ids,
                    "abstuvo": resultado["abstencion"],
                    "conflicto": resultado["conflicto"],
                    "modelo": modelo,
                    "modo": resultado["modo"],
                    "motivo_modo": resultado["motivo_modo"],
                    "archivo_ids": list(archivo_ids),
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO bitacora (
                        empresa_id, usuario_id, accion, entidad, entidad_id,
                        antes, despues, ip
                    ) VALUES (
                        :empresa_id, :usuario_id, 'ia_consulta', 'consulta_ia',
                        :entidad_id, NULL, CAST(:despues AS jsonb), CAST(:ip AS inet)
                    )
                    """
                ),
                {
                    "empresa_id": empresa_id,
                    "usuario_id": user.id,
                    "entidad_id": str(consulta_id),
                    "despues": _json(
                        {
                            "consulta_ia_id": str(consulta_id),
                            "conversacion_id": str(conversacion_id),
                            "abstencion": resultado["abstencion"],
                            "motivo_abstencion": resultado["motivo_abstencion"],
                            "modo": resultado["modo"],
                            "motivo_modo": resultado["motivo_modo"],
                            "conflicto": resultado["conflicto"],
                            "chunk_ids": chunk_ids,
                            "normalizacion": {
                                "cambio": normalizacion.get("cambio", False),
                                "confianza": normalizacion.get(
                                    "confianza", "alta"
                                ),
                                "requiere_confirmacion": normalizacion.get(
                                    "requiere_confirmacion", False
                                ),
                                # Solo términos desconocidos, sin el texto de
                                # la consulta, para revisión supervisada.
                                "candidatas": normalizacion.get(
                                    "candidatas", []
                                ),
                            },
                        }
                    ),
                    "ip": ip,
                },
            )
    return consulta_id, conversacion_id


@router.post("/empresas/{empresa_id}/chat")
async def consultar_chat(
    empresa_id: UUID,
    payload: ChatRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    proveedores: ProveedoresRAG = Depends(get_rag_providers),
) -> dict:
    ensure_chat_access(user, empresa_id)
    if payload.conversacion_id is not None:
        existe = await session.scalar(
            text(
                """
                SELECT 1
                FROM conversacion
                WHERE id = :conversacion_id
                  AND empresa_id = :empresa_id
                  AND owner_id = :owner_id
                  AND eliminada_en IS NULL
                """
            ),
            {
                "conversacion_id": payload.conversacion_id,
                "empresa_id": empresa_id,
                "owner_id": user.id,
            },
        )
        if existe is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversación no encontrada.",
            )
    archivos: ArchivosContexto | None = None
    archivo_ids: tuple[UUID, ...] = ()
    if payload.conversacion_id is not None:
        filas = await session.scalars(
            text(
                """
                SELECT id FROM archivo_subido
                WHERE empresa_id = :empresa_id AND owner_id = :owner_id
                  AND conversacion_id = :conversacion_id AND estado = 'listo'
                ORDER BY creado_en, id
                """
            ),
            {
                "empresa_id": empresa_id,
                "owner_id": user.id,
                "conversacion_id": payload.conversacion_id,
            },
        )
        ids = [UUID(str(valor)) for valor in filas.all()]
        if payload.archivo_ids is not None:
            permitidos = set(payload.archivo_ids)
            ids = [identificador for identificador in ids if identificador in permitidos]
        if ids:
            archivo_ids = tuple(ids)
            archivos = ArchivosContexto(
                empresa_id=empresa_id,
                owner_id=user.id,
                conversacion_id=payload.conversacion_id,
                upload_ids=archivo_ids,
            )
    resultado = await responder(
        payload.pregunta,
        payload.fecha_referencia,
        proveedores,
        rag_engine,
        archivos=archivos,
    )
    try:
        consulta_id, conversacion_id = await _auditar_consulta(
            request,
            user,
            empresa_id,
            payload.pregunta,
            resultado,
            proveedores.llm.model,
            payload.conversacion_id,
            archivo_ids,
        )
    except HTTPException:
        raise
    except Exception:
        # La respuesta ya está calculada: un fallo al auditar no debe perderla
        # ni devolver 500 al usuario. Queda registrado en el log.
        logger.exception(
            "No se pudo guardar la consulta en consulta_ia; "
            "se devuelve la respuesta sin conversacion_id."
        )
        return {**resultado, "consulta_ia_id": None}
    return {
        **resultado,
        "consulta_ia_id": str(consulta_id),
        "conversacion_id": str(conversacion_id),
    }


@router.post("/asistente/calentar")
async def calentar_asistente(
    _user: CurrentUser = Depends(get_current_user),
    proveedores: ProveedoresRAG = Depends(get_rag_providers),
) -> dict:
    calentar = getattr(proveedores.llm, "_calentar", None)
    if calentar is not None:
        await calentar()
    return {"ok": True, "estado": "calentando"}


@router.get("/corpus/fuentes", response_model=list[FuenteResponse])
async def listar_fuentes(
    _user: CurrentUser = Depends(require_role(*ROLES_CORPUS)),
) -> list[dict]:
    async with rag_session() as session:
        filas = (
            (
                await session.execute(
                    text(
                        """
                        SELECT f.id, f.titulo, f.nivel, f.numero,
                            f.vigente_desde, f.vigente_hasta, f.es_prueba,
                            count(c.id) AS cantidad_fragmentos
                        FROM fuente_normativa f
                        LEFT JOIN fuente_chunk c ON c.fuente_id = f.id
                        GROUP BY f.id
                        ORDER BY f.nivel, f.titulo, f.id
                        """
                    )
                )
            )
            .mappings()
            .all()
        )
    return [
        {
            **dict(fila),
            "nivel_etiqueta": NIVEL_ETIQUETAS[int(fila["nivel"])],
        }
        for fila in filas
    ]
