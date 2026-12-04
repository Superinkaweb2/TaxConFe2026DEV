"""T3.4b: encolado de cruces confiable.

Redis y Postgres reales (sin mocks del encolado):
- el `_job_id` de un cruce se libera al terminar el job (`keep_result = 0`),
- dos encolados seguidos sin worker: el segundo es `ya_encolado`,
- un job que falla no bloquea el reintento,
- dos `import_file` concurrentes (RCE + ERP) dejan `run_cruces` encolado
  una sola vez y el worker crea exactamente un `cruce_run` nuevo.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.constants import (
    abort_jobs_ss,
    default_queue_name,
    in_progress_key_prefix,
    job_key_prefix,
    result_key_prefix,
    retry_key_prefix,
)
from arq.worker import Worker, create_worker
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.storage import LocalFileStorage
from app.ingestion.registry import register_importer, unregister_importer
from app.main import app
from app.tests.fake_importer import FakeImporter
from app.workers import tasks
from app.workers.queue import cruces_job_id, enqueue_run_cruces
from app.workers.settings import WorkerSettings
from app.workers.tasks import import_file
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = UUID("00000000-0000-4000-8000-000000000001")
ANIO_MES = "202612"


def _redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)


async def _pool() -> ArqRedis:
    return await create_pool(_redis_settings())


async def _limpiar_cola(pool: ArqRedis, job_ids: tuple[str, ...] = ()) -> None:
    """Deja la cola ARQ vacía: sin jobs pendientes, resultados ni reintentos."""
    pendientes = [j.decode() for j in await pool.zrange(default_queue_name, 0, -1)]
    keys: list[str] = []
    for job_id in (*pendientes, *job_ids):
        keys.extend(
            [
                job_key_prefix + job_id,
                result_key_prefix + job_id,
                retry_key_prefix + job_id,
                in_progress_key_prefix + job_id,
            ]
        )
    if keys:
        await pool.delete(*keys)
    await pool.delete(default_queue_name, abort_jobs_ss)


async def _limpiar_periodo(owner) -> None:
    """Borra lo creado por las pruebas en la empresa y el período."""
    params = {"empresa_id": EMPRESA_A, "anio_mes": ANIO_MES}
    async with owner.begin() as conn:
        await conn.execute(
            text(
                """
                DELETE FROM bitacora
                WHERE entidad = 'cruce_run'
                  AND entidad_id IN (
                      SELECT id::text FROM cruce_run
                      WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes
                  )
                """
            ),
            params,
        )
        await conn.execute(
            text(
                "DELETE FROM alerta WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes"
            ),
            params,
        )
        await conn.execute(
            text(
                "DELETE FROM cruce_run WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes"
            ),
            params,
        )
        await conn.execute(
            text(
                """
                DELETE FROM comprobante
                WHERE carga_id IN (
                    SELECT id FROM carga
                    WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes
                )
                """
            ),
            params,
        )
        await conn.execute(
            text(
                "DELETE FROM carga WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes"
            ),
            params,
        )


async def _contar_cruce_runs(owner) -> int:
    async with owner.connect() as conn:
        return int(
            (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM cruce_run "
                        "WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes"
                    ),
                    {"empresa_id": EMPRESA_A, "anio_mes": ANIO_MES},
                )
            ).scalar_one()
        )


async def _worker_burst(settings_cls: Any = WorkerSettings) -> Worker:
    """Worker ARQ real en modo burst: corre lo que haya en la cola y sale."""
    worker = create_worker(settings_cls, burst=True)
    try:
        await worker.async_run()
    finally:
        await worker.close()
    return worker


async def _crear_carga(owner, storage: LocalFileStorage, tipo: str) -> UUID:
    """Carga 'pendiente' del período, con su archivo en el storage local."""
    carga_id = uuid4()
    key = f"{EMPRESA_A}/{ANIO_MES}/{carga_id}/{tipo}.bin"
    storage.save(key, b"datos")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO carga (
                    id, empresa_id, anio_mes, tipo, storage_key, sha256, estado
                )
                VALUES (
                    :id, :empresa_id, :anio_mes, :tipo, :key, :sha256, 'pendiente'
                )
                """
            ),
            {
                "id": carga_id,
                "empresa_id": EMPRESA_A,
                "anio_mes": ANIO_MES,
                "tipo": tipo,
                "key": key,
                "sha256": (carga_id.hex * 2)[:64],
            },
        )
    return carga_id


class _LentoImporter(FakeImporter):
    """Parsea con una pausa para que las dos importaciones se solapen."""

    def parse(self, file):  # type: ignore[override]
        time.sleep(0.3)
        return super().parse(file)


def test_job_id_se_libera_tras_cruce_terminado() -> None:
    """Problema 1: tras el job, el mismo `_job_id` vuelve a aceptarse."""

    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        pool = await _pool()
        job_id = cruces_job_id(EMPRESA_A, ANIO_MES)
        try:
            await _limpiar_cola(pool, (job_id,))
            await _limpiar_periodo(owner)

            primero = await enqueue_run_cruces(EMPRESA_A, ANIO_MES)
            assert primero == job_id

            worker = await _worker_burst()
            assert worker.jobs_complete >= 1, worker
            assert worker.jobs_failed == 0, worker

            # `keep_result = 0`: no queda resultado guardado, el id se libera.
            assert await pool.exists(result_key_prefix + job_id) == 0
            assert await pool.exists(job_key_prefix + job_id) == 0

            # El mismo `_job_id` se vuelve a aceptar (archivo corregido / reintento).
            segundo = await enqueue_run_cruces(EMPRESA_A, ANIO_MES)
            assert segundo == job_id
        finally:
            await _limpiar_cola(pool, (job_id,))
            await _limpiar_periodo(owner)
            await pool.close()
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_dos_encolados_seguidos_sin_worker_devuelve_ya_encolado() -> None:
    """El segundo encolado sin worker sigue encolado: no se duplica el job."""

    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        pool = await _pool()
        job_id = cruces_job_id(EMPRESA_A, ANIO_MES)
        try:
            await _limpiar_cola(pool, (job_id,))
            await _limpiar_periodo(owner)

            primero = await enqueue_run_cruces(EMPRESA_A, ANIO_MES)
            segundo = await enqueue_run_cruces(EMPRESA_A, ANIO_MES)
            assert primero == job_id
            assert segundo is None  # ya encolado

            pendientes = await pool.zrange(default_queue_name, 0, -1)
            assert [j.decode() for j in pendientes] == [job_id]

            # La API (Redis real) responde `ya_encolado` en el segundo intento.
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                login = await client.post(
                    "/auth/login",
                    json={
                        "email": "especialista@example.test",
                        "password": SEED_PASSWORD_DEFAULT,
                    },
                )
                assert login.status_code == 200, login.text
                token = login.json()["access_token"]
                url = f"/empresas/{EMPRESA_A}/periodos/{ANIO_MES}/cruces"
                respuesta = await client.post(
                    url, headers={"Authorization": f"Bearer {token}"}
                )
                assert respuesta.status_code == 200, respuesta.text
                body = respuesta.json()
                assert body["estado"] == "ya_encolado"
                assert body["job_id"] == job_id
        finally:
            await _limpiar_cola(pool, (job_id,))
            await _limpiar_periodo(owner)
            await pool.close()
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())


async def _job_que_falla(ctx: dict[str, Any]) -> None:
    raise RuntimeError("job fallido de prueba T3.4b")


class _SettingsConJobQueFalla:
    """Ajustes del worker real + una función que siempre falla."""

    functions = [*WorkerSettings.functions, _job_que_falla]
    redis_settings = WorkerSettings.redis_settings
    max_jobs = WorkerSettings.max_jobs
    job_timeout = WorkerSettings.job_timeout
    keep_result = WorkerSettings.keep_result


def test_job_fallido_no_bloquea_el_reintento() -> None:
    """Un job que falla libera su `_job_id`: se puede reencolar."""

    async def run() -> None:
        await seed()
        pool = await _pool()
        job_id = "fallo:t3.4b"
        try:
            await _limpiar_cola(pool, (job_id,))

            job = await pool.enqueue_job("_job_que_falla", _job_id=job_id)
            assert job is not None

            worker = await _worker_burst(_SettingsConJobQueFalla)
            assert worker.jobs_failed == 1, worker

            # Sin `keep_result` no queda resultado que bloquee el id.
            assert await pool.exists(result_key_prefix + job_id) == 0
            assert await pool.exists(job_key_prefix + job_id) == 0

            # El reintento con el mismo `_job_id` se acepta.
            reintento = await pool.enqueue_job("_job_que_falla", _job_id=job_id)
            assert reintento is not None
            assert reintento.job_id == job_id
        finally:
            await _limpiar_cola(pool, (job_id,))
            await pool.close()
            await app_engine.dispose()

    asyncio.run(run())


def test_import_file_concurrentes_encola_cruces_una_vez(tmp_path: Path) -> None:
    """Problema 2: RCE y ERP en paralelo dejan un solo `run_cruces` encolado."""

    async def run() -> None:
        await seed()
        storage = LocalFileStorage(tmp_path / "uploads")
        original_storage = tasks.get_storage
        tasks.get_storage = lambda: storage
        register_importer("RCE_TXT", _LentoImporter())
        register_importer("CONTANET_XLSX", _LentoImporter())

        owner = create_async_engine(settings.database_url_owner)
        pool = await _pool()
        job_id = cruces_job_id(EMPRESA_A, ANIO_MES)
        try:
            await _limpiar_cola(pool, (job_id,))
            await _limpiar_periodo(owner)

            carga_rce = await _crear_carga(owner, storage, "RCE_TXT")
            carga_erp = await _crear_carga(owner, storage, "CONTANET_XLSX")

            await asyncio.gather(
                import_file({}, EMPRESA_A, carga_rce),
                import_file({}, EMPRESA_A, carga_erp),
            )

            job_id = cruces_job_id(EMPRESA_A, ANIO_MES)
            pendientes = [j.decode() for j in await pool.zrange(default_queue_name, 0, -1)]
            assert pendientes == [job_id], pendientes

            antes = await _contar_cruce_runs(owner)
            worker = await _worker_burst()
            assert worker.jobs_complete == 1, worker
            assert worker.jobs_failed == 0, worker

            despues = await _contar_cruce_runs(owner)
            assert despues - antes == 1, (antes, despues)
        finally:
            await _limpiar_cola(pool, (job_id,))
            await _limpiar_periodo(owner)
            tasks.get_storage = original_storage
            unregister_importer("RCE_TXT")
            unregister_importer("CONTANET_XLSX")
            await pool.close()
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())
