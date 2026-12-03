"""Carga reglas activas desde `regla`; no inventa base_legal."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.base import Regla


async def load_reglas(session: AsyncSession) -> list[dict[str, Any]]:
    result = await session.execute(
        text(
            """
            SELECT codigo, version, nivel, descripcion, base_legal, activa
            FROM regla
            WHERE activa
            ORDER BY codigo, version
            """
        )
    )
    return [dict(row._mapping) for row in result.all()]


async def sync_reglas(session: AsyncSession, reglas: list[Regla]) -> None:
    """Upsert tabla `regla`; `base_legal` siempre NULL si no lo provee FF."""
    for regla in reglas:
        await session.execute(
            text(
                """
                INSERT INTO regla (codigo, version, nivel, descripcion, base_legal, activa)
                VALUES (:codigo, :version, :nivel, :descripcion, NULL, true)
                ON CONFLICT (codigo, version)
                DO UPDATE SET
                    nivel = EXCLUDED.nivel,
                    descripcion = EXCLUDED.descripcion,
                    activa = true
                """
            ),
            {
                "codigo": regla.codigo,
                "version": regla.version,
                "nivel": getattr(regla, "nivel", "cruce"),
                "descripcion": regla.descripcion,
            },
        )
