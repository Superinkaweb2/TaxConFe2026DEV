"""Cola de revisión del revisor: solo archivos de especialistas."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import _set_local_rol, get_current_user, get_db
from app.api.conversaciones import ensure_chat_access
from app.api.usuarios_comun import registrar_auditoria
from app.archivos.servicio import ServicioArchivos
from app.core.rbac import (
    ROL_ADMIN,
    ROL_ESPECIALISTA,
    ROL_REVISOR,
    ROL_SUPERADMIN,
    CurrentUser,
)
from app.api.archivos import get_servicio_archivos

router = APIRouter(tags=["revision-archivos"])

ROLES_REVISION = (ROL_REVISOR, ROL_ADMIN, ROL_SUPERADMIN)


class ArchivoRevisionOut(BaseModel):
    id: UUID
    empresa_id: UUID
    owner_id: UUID
    owner_nombre: str
    creado_en: datetime
    extension: str
    size_bytes: int
    sha256: str
    nombre_original: str | None
    estado: str
    revision_estado: str
    motivo: str | None = None
    revisor_comentario: str | None = None


class DecisionRevision(BaseModel):
    comentario: str | None = Field(default=None, max_length=1000)


class RechazoRevision(BaseModel):
    motivo: str = Field(min_length=3, max_length=1000)

    @field_validator("motivo")
    @classmethod
    def limpio(cls, valor: str) -> str:
        valor = valor.strip()
        if not valor:
            raise ValueError("El motivo es obligatorio.")
        return valor


class PrepararIngesta(BaseModel):
    nivel: int = Field(ge=1, le=5)
    tipo: str = Field(min_length=2, max_length=50)
    titulo: str = Field(min_length=3, max_length=300)


async def _exigir_revisor(
    session: AsyncSession, user: CurrentUser, empresa_id: UUID
) -> None:
    ensure_chat_access(user, empresa_id)
    roles = user.roles_for(empresa_id)
    if not roles.intersection(ROLES_REVISION):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo el revisor puede acceder a la cola de archivos.",
        )
    await _set_local_rol(session, ROL_REVISOR)


async def _archivo_para_revision(
    session: AsyncSession, upload_id: UUID, empresa_id: UUID
) -> Any:
    fila = (
        (
            await session.execute(
                text(
                    """
                    SELECT a.id, a.empresa_id, a.owner_id, a.conversacion_id,
                        a.storage_key, a.sha256, a.nombre_original, a.extension,
                        a.size_bytes, a.estado, a.revision_estado, a.motivo,
                        a.revisor_comentario, a.creado_en
                    FROM archivo_subido a
                    WHERE a.id = :id AND a.empresa_id = :empresa_id
                      AND a.rol_origen = 'especialista'
                    """
                ),
                {"id": upload_id, "empresa_id": empresa_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Archivo de especialista no encontrado.",
        )
    return fila


@router.get(
    "/empresas/{empresa_id}/revision/archivos",
    response_model=list[ArchivoRevisionOut],
)
async def listar_cola_revision(
    empresa_id: UUID,
    pendientes: bool = Query(
        default=True, description="Solo pendientes por defecto"
    ),
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> list[ArchivoRevisionOut]:
    await _exigir_revisor(session, user, empresa_id)
    filas = (
        (
            await session.execute(
                text(
                    """
                    SELECT a.id, a.empresa_id, a.owner_id, u.nombre AS owner_nombre,
                        a.creado_en, a.extension, a.size_bytes, a.sha256,
                        a.nombre_original, a.estado, a.revision_estado, a.motivo,
                        a.revisor_comentario
                    FROM archivo_subido a
                    JOIN usuario u ON u.id = a.owner_id
                    WHERE a.empresa_id = :empresa_id
                      AND a.rol_origen = 'especialista'
                      AND a.estado = 'listo'
                      AND (:pendientes = false OR a.revision_estado = 'pendiente')
                    ORDER BY a.creado_en, a.id
                    """
                ),
                {"empresa_id": empresa_id, "pendientes": pendientes},
            )
        )
        .mappings()
        .all()
    )
    return [ArchivoRevisionOut(**dict(fila)) for fila in filas]


@router.get("/revision/archivos/{upload_id}/descargar")
async def descargar_para_revision(
    upload_id: UUID,
    empresa_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    servicio: ServicioArchivos = Depends(get_servicio_archivos),
) -> StreamingResponse:
    """Transmite el archivo desde el Volume; sin URL pública ni ejecución."""
    await _exigir_revisor(session, user, empresa_id)
    fila = await _archivo_para_revision(session, upload_id, empresa_id)

    async def generador():
        async for bloque in servicio.almacen.leer(fila["storage_key"]):
            yield bloque

    return StreamingResponse(
        generador(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'inline; filename="documento{fila["extension"]}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/revision/archivos/{upload_id}/aprobar")
async def aprobar_archivo(
    upload_id: UUID,
    empresa_id: UUID,
    payload: DecisionRevision,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    await _exigir_revisor(session, user, empresa_id)
    fila = await _archivo_para_revision(session, upload_id, empresa_id)
    if fila["owner_id"] == user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El especialista no puede aprobar su propio archivo.",
        )
    if fila["revision_estado"] != "pendiente":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El archivo ya fue decidido.",
        )
    await session.execute(
        text(
            """
            UPDATE archivo_subido
            SET revision_estado = 'aprobado', aprobado_por = :aprobado_por,
                aprobado_en = now(), revisor_comentario = :comentario,
                actualizado_en = now()
            WHERE id = :id
            """
        ),
        {
            "id": upload_id,
            "aprobado_por": user.id,
            "comentario": payload.comentario,
        },
    )
    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="archivo_aprobar",
        entidad="archivo_subido",
        entidad_id=str(upload_id),
        antes={"revision_estado": "pendiente"},
        despues={
            "upload_id": str(upload_id),
            "sha256": str(fila["sha256"]).strip(),
            "revision_estado": "aprobado",
            "verificado": False,
        },
    )
    return {
        "id": str(upload_id),
        "revision_estado": "aprobado",
        "verificado": False,
    }


@router.post("/revision/archivos/{upload_id}/rechazar")
async def rechazar_archivo(
    upload_id: UUID,
    empresa_id: UUID,
    payload: RechazoRevision,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    servicio: ServicioArchivos = Depends(get_servicio_archivos),
) -> dict:
    await _exigir_revisor(session, user, empresa_id)
    fila = await _archivo_para_revision(session, upload_id, empresa_id)
    if fila["owner_id"] == user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El especialista no puede decidir sobre su propio archivo.",
        )
    await servicio.borrar_contenido(
        session, upload_id=upload_id, clave=fila["storage_key"]
    )
    await session.execute(
        text(
            """
            UPDATE archivo_subido
            SET revision_estado = 'rechazado', rechazo_motivo = :motivo,
                estado = 'bloqueado', actualizado_en = now()
            WHERE id = :id
            """
        ),
        {"id": upload_id, "motivo": payload.motivo},
    )
    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="archivo_rechazar",
        entidad="archivo_subido",
        entidad_id=str(upload_id),
        antes={"revision_estado": str(fila["revision_estado"])},
        despues={
            "upload_id": str(upload_id),
            "sha256": str(fila["sha256"]).strip(),
            "revision_estado": "rechazado",
            "contenido_borrado": True,
        },
    )
    return {"id": str(upload_id), "revision_estado": "rechazado"}


@router.post("/revision/archivos/{upload_id}/comentar")
async def comentar_archivo(
    upload_id: UUID,
    empresa_id: UUID,
    payload: DecisionRevision,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    await _exigir_revisor(session, user, empresa_id)
    fila = await _archivo_para_revision(session, upload_id, empresa_id)
    await session.execute(
        text(
            """
            UPDATE archivo_subido
            SET revisor_comentario = :comentario, actualizado_en = now()
            WHERE id = :id
            """
        ),
        {"id": upload_id, "comentario": payload.comentario},
    )
    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="archivo_comentar",
        entidad="archivo_subido",
        entidad_id=str(upload_id),
        antes=None,
        despues={
            "upload_id": str(upload_id),
            "sha256": str(fila["sha256"]).strip(),
        },
    )
    return {"id": str(upload_id), "comentario": payload.comentario}


@router.post("/revision/archivos/{upload_id}/preparar-ingesta")
async def preparar_ingesta(
    upload_id: UUID,
    empresa_id: UUID,
    payload: PrepararIngesta,
    session: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    """Prepara el paso al corpus oficial; NUNCA escribe en él ni verifica."""
    await _exigir_revisor(session, user, empresa_id)
    fila = await _archivo_para_revision(session, upload_id, empresa_id)
    if fila["revision_estado"] != "aprobado":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Primero hay que aprobar el archivo.",
        )
    await session.execute(
        text(
            """
            UPDATE archivo_subido
            SET revision_estado = 'pendiente_verificacion', actualizado_en = now()
            WHERE id = :id
            """
        ),
        {"id": upload_id},
    )
    await registrar_auditoria(
        session,
        actor_id=user.id,
        empresa_id=empresa_id,
        accion="archivo_preparar_ingesta",
        entidad="archivo_subido",
        entidad_id=str(upload_id),
        antes={"revision_estado": "aprobado"},
        despues={
            "upload_id": str(upload_id),
            "sha256": str(fila["sha256"]).strip(),
            "nivel": payload.nivel,
            "tipo": payload.tipo,
            "titulo": payload.titulo,
            "verificado": False,
        },
    )
    return {
        "id": str(upload_id),
        "revision_estado": "pendiente_verificacion",
        "verificado": False,
    }
