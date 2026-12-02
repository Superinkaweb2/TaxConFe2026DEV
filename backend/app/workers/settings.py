"""Configuracion ARQ. `arq app.workers.settings.WorkerSettings`."""

from __future__ import annotations

from arq.connections import RedisSettings

from app.core.config import settings
from app.workers.tasks import import_file


class WorkerSettings:
    """Worker import; funciones sincronas o async registradas por nombre."""

    functions = [import_file]
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = 10
    job_timeout = 300
