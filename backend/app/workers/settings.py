"""Configuracion ARQ. `arq app.workers.settings.WorkerSettings`."""

from __future__ import annotations

from typing import Any

from arq.connections import RedisSettings

from app.core.config import settings
from app.ingestion.registry import register_real_importers
from app.workers.tasks import import_file, run_cruces


async def on_startup(ctx: dict[str, Any]) -> None:
    """Registra importers reales antes de procesar jobs; `FakeImporter` no."""
    register_real_importers()


class WorkerSettings:
    """Worker import; funciones sincronas o async registradas por nombre."""

    functions = [import_file, run_cruces]
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = 10
    job_timeout = 300
    on_startup = on_startup
