"""Encolado ARQ de trabajos pesados; nada de procesamiento dentro del request."""

from __future__ import annotations

from uuid import UUID

from arq import create_pool
from arq.connections import RedisSettings

from app.core.config import settings


async def enqueue_import_file(
    empresa_id: UUID | str, carga_id: UUID | str
) -> None:
    """Encola `import_file(empresa_id,carga_id)` en Redis ARQ."""
    queue = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        await queue.enqueue_job("import_file", str(empresa_id), str(carga_id))
    finally:
        await queue.close()


def cruces_job_id(empresa_id: UUID | str, anio_mes: str) -> str:
    """Job id estable: un solo cruce pendiente por empresa y período."""
    return f"cruces:{empresa_id}:{anio_mes}"


async def enqueue_run_cruces(
    empresa_id: UUID | str, anio_mes: str
) -> str | None:
    """Encola `run_cruces` sin duplicar; devuelve job_id o None si ya existe."""
    job_id = cruces_job_id(empresa_id, anio_mes)
    queue = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        job = await queue.enqueue_job(
            "run_cruces",
            str(empresa_id),
            str(anio_mes),
            _job_id=job_id,
        )
        return job.job_id if job is not None else None
    finally:
        await queue.close()
