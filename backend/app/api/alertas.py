"""Aprobacion minima de alertas con RBAC y bitacora."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_db, require_approval_role
from app.core.rbac import CurrentUser

router = APIRouter(prefix="/alertas", tags=["alertas"])


@router.post("/{alerta_id}/aprobar")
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
