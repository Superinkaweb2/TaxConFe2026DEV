"""Carga de archivos privados al asistente (fase C).

El archivo entra por multipart y se escribe en un temporal en disco: nunca se
carga entero en memoria ni se expone una URL pública. Solo cliente y
especialista pueden subir, y siempre en su propia conversación.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import _set_local_empresa_ids, _set_local_usuario_id, get_current_user, get_db, require_role
from app.api.conversaciones import ensure_chat_access, titulo_inicial
from app.api.usuarios_comun import registrar_auditoria
from app.archivos.almacenamiento import obtener_almacenamiento
from app.archivos.scan import obtener_escaneador
from app.archivos.seguridad import (
    ErrorArchivo,
    sanitizar_nombre,
    validar_archivo,
    validar_flujo_abierto,
)
from app.archivos.servicio import ServicioArchivos
from app.core.config import settings
from app.core.db import rag_engine
from app.core.rbac import ROL_ADMIN, ROL_CLIENTE, ROL_ESPECIALISTA, ROL_SUPERADMIN, CurrentUser
from app.rag.providers import crear_embedding_provider

router = APIRouter(tags=["archivos"])
logger = logging.getLogger(__name__)

ESTADOS_TERMINALES = {"listo", "bloqueado", "error"}
CHUNK = 1024 * 1024


class ArchivoOut(BaseModel):
    id: UUID
    empresa_id: UUID
    conversacion_id: UUID
    estado: str
    revision_estado: str
    extension: str
    size_bytes: int
    sha256: str
    nombre_original: str | None
    motivo: str | None = None
    caduca_en: datetime


def get_servicio_archivos() -> ServicioArchivos:
    return ServicioArchivos(
        almacen=obtener_almacenamiento(),
        escaneador=obtener_escaneador(),
        embeddings=crear_embedding_provider(),
    )


def _codigo_http(error: ErrorArchivo) -> int:
    if error.codigo == "DEMASIADO_GRANDE":
        return status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    if error.codigo in {"FORMATO_BLOQUEADO", "FORMATO_NO_PERMITIDO", "TIPO_NO_COINCIDE"}:
        return status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    return status.HTTP_400_BAD_REQUEST


async def _asegurar_conversacion(
    empresa_id: UUID,
    user: CurrentUser,
    conversacion_id: UUID | None,
) -> UUID:
    """Usa el rol RAG (que ya puede crear conversaciones) como en el chat."""
    from app.core.db import rag_session

    async with rag_session() as rag:
        async with rag.begin():
            await _set_local_empresa_ids(rag, user.empresa_ids)
            await _set_local_usuario_id(rag, user.id)
            if conversacion_id is None:
                nueva = uuid4()
                await rag.execute(
                    text(
                        """
                        INSERT INTO conversacion (id, empresa_id, owner_id, titulo)
                        VALUES (:id, :empresa_id, :owner_id, :titulo)
                        """
                    ),
                    {
                        "id": nueva,
                        "empresa_id": empresa_id,
                        "owner_id": user.id,
                        "titulo": titulo_inicial("Archivo adjunto"),
                    },
                )
                return nueva
            existe = await rag.scalar(
                text(
                    """
                    SELECT 1 FROM conversacion
                    WHERE id = :id AND empresa_id = :empresa_id AND owner_id = :owner_id
                      AND eliminada_en IS NULL
                    """
                ),
                {"id": conversacion_id, "empresa_id": empresa_id, "owner_id": user.id},
            )
            if existe is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversación no encontrada.",
                )
            return conversacion_id


def _fila_out(fila: Any, idempotente: bool = False) -> ArchivoOut:
    return ArchivoOut(
        id=fila["id"],
        empresa_id=fila["empresa_id"],
        conversacion_id=fila["conversacion_id"],
        estado=fila["estado"],
        revision_estado=fila["revision_estado"],
        extension=fila["extension"],
        size_bytes=int(fila["size_bytes"]),
        sha256=str(fila["sha256"]).strip(),
        nombre_original=fila["nombre_original"],
        motivo=fila["motivo"],
        caduca_en=fila["caduca_en"],
        idempotente=idempotente,
    )


async def _leer_fila(session: AsyncSession, upload_id: UUID, owner_id: UUID) -> Any:
    fila = (
        (
            await session.execute(
                text(
                    """
                    SELECT id, empresa_id, conversacion_id, estado, revision_estado,
                        extension, size_bytes, sha256, nombre_original, motivo,
                        caduca_en, storage_key
                    FROM archivo_subido
                    WHERE id = :id AND owner_id = :owner_id
                    """
                ),
                {"id": upload_id, "owner_id": owner_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Archivo no encontrado."
        )
    return fila


async def _procesar(
    session: AsyncSession,
    user: CurrentUser,
    empresa_id: UUID,
    fila: Any,
    servicio: ServicioArchivos,
) -> ArchivoOut:
    upload_id = fila["id"]
    clave = fila["storage_key"]
    await session.execute(
        text("UPDATE archivo_subido SET estado = 'escaneando' WHERE id = :id"),
        {"id": upload_id},
    )
    resultado = await servicio.escanear(clave)
    await session.execute(
        text(
            """
            UPDATE archivo_subido
            SET scan_resultado = :resultado, scan_firmas = :firmas, scan_en = now()
            WHERE id = :id
            """
        ),
        {
            "id": upload_id,
            "resultado": resultado.resultado,
            "firmas": resultado.firmas,
        },
    )
    if resultado.resultado != "limpio":
        estado = "bloqueado" if resultado.resultado == "infectado" else "error"
        motivo = "antivirus" if estado == "bloqueado" else "fallo_escaneo"
        detalle = (resultado.detalle or "").strip()[:300] or None
        logger.warning(
            "Escaneo de archivo no limpio upload_id=%s resultado=%s detalle=%s",
            upload_id,
            resultado.resultado,
            detalle,
        )
        await session.execute(
            text(
                """
                UPDATE archivo_subido
                SET estado = :estado, motivo = :motivo, revision_estado = 'no',
                    actualizado_en = now()
                WHERE id = :id
                """
            ),
            {"id": upload_id, "estado": estado, "motivo": motivo},
        )
        await registrar_auditoria(
            session,
            actor_id=user.id,
            empresa_id=empresa_id,
            accion="archivo_bloquear",
            entidad="archivo_subido",
            entidad_id=str(upload_id),
            antes=None,
            despues={
                "upload_id": str(upload_id),
                "sha256": str(fila["sha256"]).strip(),
                "estado": estado,
                "scan_resultado": resultado.resultado,
                "detalle": detalle,
            },
        )
        return await _leer_fila(session, upload_id, user.id)

    await session.execute(
        text("UPDATE archivo_subido SET estado = 'limpio' WHERE id = :id"),
        {"id": upload_id},
    )
    try:
        cantidad = await servicio.extraer_e_indexar(
            session,
            upload_id=upload_id,
            empresa_id=empresa_id,
            owner_id=user.id,
            conversacion_id=fila["conversacion_id"],
            clave=clave,
            extension=fila["extension"],
        )
        await session.execute(
            text(
                """
                UPDATE archivo_subido
                SET estado = 'listo', actualizado_en = now()
                WHERE id = :id
                """
            ),
            {"id": upload_id},
        )
        await registrar_auditoria(
            session,
            actor_id=user.id,
            empresa_id=empresa_id,
            accion="archivo_extraer",
            entidad="archivo_subido",
            entidad_id=str(upload_id),
            antes=None,
            despues={
                "upload_id": str(upload_id),
                "sha256": str(fila["sha256"]).strip(),
                "estado": "listo",
                "fragmentos": cantidad,
            },
        )
    except Exception:
        await session.execute(
            text(
                """
                UPDATE archivo_subido
                SET estado = 'error', motivo = 'extraccion', actualizado_en = now()
                WHERE id = :id
                """
            ),
            {"id": upload_id},
        )
    return await _leer_fila(session, upload_id, user.id)


@router.post("/empresas/{empresa_id}/archivos", response_model=ArchivoOut)
async def subir_archivo(
    empresa_id: UUID,
    archivo: UploadFile = File(...),
    conversacion_id: UUID | None = Form(None),
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    servicio: ServicioArchivos = Depends(get_servicio_archivos),
) -> ArchivoOut:
    from app.core.rbac import ROL_CLIENTE, ROL_ESPECIALISTA

    ensure_chat_access(user, empresa_id)
    roles = user.roles_for(empresa_id)
    if ROL_CLIENTE not in roles and ROL_ESPECIALISTA not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo el cliente y el especialista pueden adjuntar archivos.",
        )
    rol_origen = ROL_ESPECIALISTA if ROL_ESPECIALISTA in roles else ROL_CLIENTE

    cantidad = int(
        await session.scalar(
            text(
                """
                SELECT count(*) FROM archivo_subido
                WHERE owner_id = :owner_id
                  AND creado_en > now() - interval '1 hour'
                """
            ),
            {"owner_id": user.id},
        )
        or 0
    )
    if cantidad >= settings.archivos_limite_por_usuario_hora:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Límite de archivos por hora alcanzado.",
        )

    # El UploadFile de Starlette ya spool a disco: se consume en bloques y se
    # valida desde el mismo flujo. No se crea otro temporal ni se carga entero.
    digest = hashlib.sha256()
    size = 0
    while bloque := await archivo.read(CHUNK):
        size += len(bloque)
        if size > settings.archivos_max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=(
                    "El archivo supera el límite de "
                    f"{settings.archivos_max_bytes // (1024 * 1024)} MB."
                ),
            )
        digest.update(bloque)
    sha256 = digest.hexdigest()
    try:
        # Se valida desde el propio flujo del upload (seekable), sin
        # reabrir el temporal ni cargar el archivo entero en memoria.
        extension, mime, _size_validado = validar_flujo_abierto(
            archivo.file,
            archivo.filename or "archivo",
            size,
            settings.archivos_max_bytes,
            settings.archivos_zip_max_descomprimido,
            settings.archivos_zip_max_entradas,
        )
    except ErrorArchivo as exc:
        raise HTTPException(status_code=_codigo_http(exc), detail=exc.mensaje) from exc

    conversacion = await _asegurar_conversacion(empresa_id, user, conversacion_id)
    previo = (
        (
            await session.execute(
                text(
                    """
                    SELECT id, empresa_id, conversacion_id, estado, revision_estado,
                        extension, size_bytes, sha256, nombre_original, motivo,
                        caduca_en, storage_key
                    FROM archivo_subido
                    WHERE empresa_id = :empresa_id AND owner_id = :owner_id
                      AND conversacion_id = :conversacion_id AND sha256 = :sha256
                    """
                ),
                {
                    "empresa_id": empresa_id,
                    "owner_id": user.id,
                    "conversacion_id": conversacion,
                    "sha256": sha256,
                },
            )
        )
        .mappings()
        .one_or_none()
    )
    if previo is not None:
        return _fila_out(previo, idempotente=True)

    upload_id = uuid4()
    clave = f"{upload_id}.{extension.lstrip('.')}"
    await servicio.almacen.guardar(clave, archivo.file)

    fila = (
        (
            await session.execute(
                text(
                    """
                    INSERT INTO archivo_subido (
                        id, empresa_id, owner_id, conversacion_id, storage_key,
                        sha256, nombre_original, mime_type, extension, size_bytes,
                        rol_origen, estado, revision_estado, caduca_en
                    ) VALUES (
                        :id, :empresa_id, :owner_id, :conversacion_id, :clave,
                        :sha256, :nombre, :mime, :extension, :size,
                        :rol, 'subido', :revision,
                        now() + make_interval(days => :dias)
                    ) RETURNING id, empresa_id, conversacion_id, estado,
                        revision_estado, extension, size_bytes, sha256,
                        nombre_original, motivo, caduca_en, storage_key
                    """
                ),
                {
                    "id": upload_id,
                    "empresa_id": empresa_id,
                    "owner_id": user.id,
                    "conversacion_id": conversacion,
                    "clave": clave,
                    "sha256": sha256,
                    "nombre": sanitizar_nombre(archivo.filename or "archivo"),
                    "mime": mime,
                    "extension": extension,
                    "size": size,
                    "rol": rol_origen,
                    "revision": "pendiente" if rol_origen == "especialista" else "no",
                    "dias": settings.archivos_retencion_dias,
                },
            )
        )
        .mappings()
        .one()
    )
    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="archivo_subir",
        entidad="archivo_subido",
        entidad_id=str(upload_id),
        antes=None,
        despues={
            "upload_id": str(upload_id),
            "conversacion_id": str(conversacion),
            "sha256": sha256,
            "estado": "subido",
            "size_bytes": size,
            "rol_origen": rol_origen,
        },
    )
    return await _procesar(session, user, empresa_id, fila, servicio)


@router.get("/archivos/{upload_id}", response_model=ArchivoOut)
async def estado_archivo(
    upload_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> ArchivoOut:
    fila = await _leer_fila(session, upload_id, user.id)
    return _fila_out(fila)


@router.get(
    "/empresas/{empresa_id}/archivos", response_model=list[ArchivoOut]
)
async def listar_archivos_conversacion(
    empresa_id: UUID,
    conversacion_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> list[ArchivoOut]:
    from app.api.conversaciones import ensure_chat_access

    ensure_chat_access(user, empresa_id)
    filas = (
        (
            await session.execute(
                text(
                    """
                    SELECT id, empresa_id, conversacion_id, estado, revision_estado,
                        extension, size_bytes, sha256, nombre_original, motivo,
                        caduca_en, storage_key
                    FROM archivo_subido
                    WHERE empresa_id = :empresa_id AND owner_id = :owner_id
                      AND conversacion_id = :conversacion_id
                    ORDER BY creado_en, id
                    """
                ),
                {
                    "empresa_id": empresa_id,
                    "owner_id": user.id,
                    "conversacion_id": conversacion_id,
                },
            )
        )
        .mappings()
        .all()
    )
    return [_fila_out(fila) for fila in filas]


@router.get("/archivos/{upload_id}/contenido")
async def descargar_propio(
    upload_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    servicio: ServicioArchivos = Depends(get_servicio_archivos),
):
    """El dueño recupera su archivo; sin URL pública y solo en su sesión."""
    from fastapi.responses import StreamingResponse

    fila = await _leer_fila(session, upload_id, user.id)
    if fila["estado"] in {"bloqueado", "error"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El archivo no está disponible.",
        )

    async def generador():
        async for bloque in servicio.almacen.leer(fila["storage_key"]):
            yield bloque

    return StreamingResponse(
        generador(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'inline; filename="documento{fila["extension"]}"'
        },
    )


@router.post("/archivos/mantenimiento/caducar")
async def caducar_archivos(
    session: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(require_role(ROL_ADMIN, ROL_SUPERADMIN)),
    servicio: ServicioArchivos = Depends(get_servicio_archivos),
) -> dict:
    """Caduca mediante la función SQL; la API nunca usa el rol dueño."""
    filas = (
        (
            await session.execute(
                text(
                    """
                    SELECT upload_id, storage_key
                    FROM public.caducar_archivos_privados()
                    """
                )
            )
        )
        .mappings()
        .all()
    )
    for fila in filas:
        await servicio.almacen.borrar(fila["storage_key"])
    return {"procesados": len(filas)}
