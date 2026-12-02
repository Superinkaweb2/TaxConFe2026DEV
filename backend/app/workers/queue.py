"""Encolado ARQ de trabajos pesados; nada de procesamiento dentro del request."""

from __future__ import annotations

from uuid import UUID

from arq import create_pool
from arq.connections import RedisSettings

from app.core.config import settings


async def enqueue_import_file(carga_id: UUID | str) -> None:
    """Encola `import_file(carga_id)` en Redis ARQ."""
    queue = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        await queue.enqueue_job("import_file", str(carga_id))
    finally:
        await queue.close()
