"""Carga de archivos originales con idempotencia, RLS, bitacora y ARQ."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import (
    _set_local_empresa_ids,
    get_current_user,
    get_db,
    require_role,
)
from app.core.db import async_session
from app.core.rbac import CurrentUser
from app.core.storage import get_storage
from app.workers.queue import enqueue_import_file

router = APIRouter(tags=["cargas"])

CargaTipo = Literal["RCE_TXT", "RVIE_TXT", "CONTANET_XLSX"]
MAX_FILE_SIZE = 50 * 1024 * 1024

ALLOWED_EXTENSIONS: dict[str, set[str]] = {
    "RCE_TXT": {".txt"},
    "RVIE_TXT": {".txt"},
    "CONTANET_XLSX": {".xlsx"},
}

ROLES_CARGA = ("cliente", "especialista", "revisor", "admin")
FINAL_STATES = {"procesada", "error"}


class CargaResponse(BaseModel):
    id: UUID
    empresa_id: UUID
    anio_mes: str
    tipo: str
    storage_key: str
    sha256: str
    estado: str
    filas_ok: int | None
    filas_error: int | None
    errores: list[Any] | dict[str, Any] | None
    subido_por: UUID | None
    creado_en: datetime | None


def _carga_from_row(row: Any) -> CargaResponse:
    mapping = row._mapping if hasattr(row, "_mapping") else row
    return CargaResponse(
        id=UUID(str(mapping["id"])),
        empresa_id=UUID(str(mapping["empresa_id"])),
        anio_mes=str(mapping["anio_mes"]).strip(),
        tipo=str(mapping["tipo"]),
        storage_key=str(mapping["storage_key"]),
        sha256=str(mapping["sha256"]),
        estado=str(mapping["estado"]),
        filas_ok=mapping["filas_ok"],
        filas_error=mapping["filas_error"],
        errores=mapping["errores"],
        subido_por=(
            UUID(str(mapping["subido_por"]))
            if mapping["subido_por"] is not None
            else None
        ),
        creado_en=mapping["creado_en"],
    )


CARGA_SELECT = """
    id::text, empresa_id::text, anio_mes, tipo, storage_key, sha256,
    estado, filas_ok, filas_error, errores, subido_por::text, creado_en
"""


def _ensure_empresa_access(user: CurrentUser, empresa_id: UUID) -> None:
    if empresa_id not in user.empresa_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene acceso a esta empresa",
        )


def _validate_anio_mes(anio_mes: str) -> str:
    if not re.fullmatch(r"\d{6}", anio_mes):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="anio_mes debe ser YYYYMM",
        )
    month = int(anio_mes[4:6])
    if not 1 <= month <= 12:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="anio_mes debe contener un mes valido",
        )
    return anio_mes


async def _fetch_carga(session: AsyncSession, carga_id: UUID) -> CargaResponse | None:
    result = await session.execute(
        text(f"SELECT {CARGA_SELECT} FROM carga WHERE id = :id"),
        {"id": carga_id},
    )
    row = result.one_or_none()
    return _carga_from_row(row) if row is not None else None


@router.post(
    "/empresas/{empresa_id}/cargas",
    response_model=CargaResponse,
    status_code=status.HTTP_200_OK,
)
async def crear_carga(
    empresa_id: UUID,
    request: Request,
    archivo: UploadFile = File(...),
    anio_mes: str = Form(...),
    tipo: CargaTipo = Form(...),
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_role(*ROLES_CARGA)),
) -> CargaResponse:
    """POST multipart; idempotente por empresa+tipo+sha256; encola import_file."""
    _ensure_empresa_access(user, empresa_id)
    anio_mes = _validate_anio_mes(anio_mes)

    filename = archivo.filename or ""
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS[tipo]:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Extension no permitida para este tipo",
        )

    if archivo.size is not None and archivo.size > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Archivo mayor de 50 MB",
        )

    data = await archivo.read(MAX_FILE_SIZE + 1)
    await archivo.close()
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Archivo mayor de 50 MB",
        )

    sha256 = hashlib.sha256(data).hexdigest()
    key = f"{empresa_id}/{anio_mes}/{sha256}"
    storage_key = get_storage().save(key, data)

    empresa = await session.execute(
        text("SELECT id FROM empresa WHERE id = :empresa_id"),
        {"empresa_id": empresa_id},
    )
    if empresa.one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Empresa no encontrada")

    carga_id = uuid4()
    result = await session.execute(
        text(
            """
            INSERT INTO carga (
                id, empresa_id, anio_mes, tipo, storage_key, sha256,
                estado, subido_por
            )
            VALUES (
                :id, :empresa_id, :anio_mes, :tipo, :storage_key, :sha256,
                'pendiente', :subido_por
            )
            ON CONFLICT (empresa_id, tipo, sha256) DO NOTHING
            RETURNING id
            """
        ),
        {
            "id": carga_id,
            "empresa_id": empresa_id,
            "anio_mes": anio_mes,
            "tipo": tipo,
            "storage_key": storage_key,
            "sha256": sha256,
            "subido_por": user.id,
        },
    )
    created_row = result.one_or_none()

    if created_row is None:
        existing = await session.execute(
            text(
                f"""
                SELECT {CARGA_SELECT}
                FROM carga
                WHERE empresa_id = :empresa_id
                  AND tipo = :tipo
                  AND sha256 = :sha256
                """
            ),
            {"empresa_id": empresa_id, "tipo": tipo, "sha256": sha256},
        )
        row = existing.one_or_none()
        if row is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Carga duplicada")
        return _carga_from_row(row)

    carga_id = UUID(str(created_row[0]))
    creada = await _fetch_carga(session, carga_id)
    if creada is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Carga no encontrada")

    ip = request.client.host if request.client else None
    await session.execute(
        text(
            """
            INSERT INTO bitacora (
                empresa_id, usuario_id, accion, entidad, entidad_id,
                antes, despues, ip
            )
            VALUES (
                :empresa_id, :usuario_id, 'carga', 'carga', :entidad_id,
                CAST(NULL AS jsonb), CAST(:despues AS jsonb), CAST(:ip AS inet)
            )
            """
        ),
        {
            "empresa_id": empresa_id,
            "usuario_id": user.id,
            "entidad_id": str(carga_id),
            "despues": json.dumps(creada.model_dump(mode="json")),
            "ip": ip,
        },
    )

    await session.commit()
    await enqueue_import_file(empresa_id, carga_id)
    return creada


@router.get("/empresas/{empresa_id}/cargas", response_model=list[CargaResponse])
async def listar_cargas_empresa(
    empresa_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> list[CargaResponse]:
    _ensure_empresa_access(user, empresa_id)
    result = await session.execute(
        text(
            f"""
            SELECT {CARGA_SELECT}
            FROM carga
            WHERE empresa_id = :empresa_id
            ORDER BY creado_en DESC
            """
        ),
        {"empresa_id": empresa_id},
    )
    return [_carga_from_row(row) for row in result.all()]


@router.get("/cargas/{carga_id}", response_model=CargaResponse)
async def obtener_carga(
    carga_id: UUID,
    session: AsyncSession = Depends(get_db),
    _user: CurrentUser = Depends(get_current_user),
) -> CargaResponse:
    carga = await _fetch_carga(session, carga_id)
    if carga is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Carga no encontrada")
    return carga


def _event_payload(carga: CargaResponse) -> dict[str, Any]:
    final = carga.estado in FINAL_STATES
    progreso = 1 if final else (carga.filas_ok or 0) + (carga.filas_error or 0)
    return {
        "carga_id": str(carga.id),
        "empresa_id": str(carga.empresa_id),
        "anio_mes": carga.anio_mes,
        "tipo": carga.tipo,
        "estado": carga.estado,
        "progreso": progreso,
        "filas_ok": carga.filas_ok,
        "filas_error": carga.filas_error,
        "errores": carga.errores,
        "final": final,
    }


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, separators=(',', ':'))}\n\n"


@router.get("/cargas/{carga_id}/eventos")
async def eventos_carga(
    carga_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> StreamingResponse:
    """SSE: estado + progreso; acepta `access_token` query por EventSource."""
    async def stream() -> Any:
        while True:
            async with async_session() as session:
                async with session.begin():
                    await _set_local_empresa_ids(session, user.empresa_ids)
                    carga = await _fetch_carga(session, carga_id)

            if carga is None:
                yield _sse("error", {"carga_id": str(carga_id), "mensaje": "Carga no encontrada"})
                return

            payload = _event_payload(carga)
            yield _sse("progreso", payload)
            if payload["final"]:
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
