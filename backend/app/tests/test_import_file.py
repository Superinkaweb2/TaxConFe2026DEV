"""T2.3: endpoint + worker con FakeImporter + COPY en lotes."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.api import cargas
from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.storage import LocalFileStorage
from app.ingestion.registry import register_importer, unregister_importer
from app.main import app
from app.tests.fake_importer import FakeImporter
from app.workers import tasks
from app.workers.tasks import import_file
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = "00000000-0000-4000-8000-000000000001"


def test_carga_worker_fakeimporter_end_to_end(tmp_path: Path) -> None:
    async def run() -> None:
        await seed()
        storage = LocalFileStorage(tmp_path / "uploads")
        enqueued: list[str] = []

        original_carga_storage = cargas.get_storage
        original_task_storage = tasks.get_storage
        original_enqueue = cargas.enqueue_import_file
        cargas.get_storage = lambda: storage
        tasks.get_storage = lambda: storage
        async def fake_enqueue(carga_id) -> None:
            enqueued.append(str(carga_id))
        cargas.enqueue_import_file = fake_enqueue

        register_importer("RCE_TXT", FakeImporter())
        owner_engine = create_async_engine(settings.database_url_owner)
        carga_id: str | None = None
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                login = await client.post(
                    "/auth/login",
                    json={"email": "cliente@example.test", "password": SEED_PASSWORD_DEFAULT},
                )
                token = login.json()["access_token"]
                upload = await client.post(
                    f"/empresas/{EMPRESA_A}/cargas",
                    headers={"Authorization": f"Bearer {token}"},
                    data={"anio_mes": "202611", "tipo": "RCE_TXT"},
                    files={"archivo": ("sire.txt", b"unused-by-fake", "text/plain")},
                )
                assert upload.status_code == 200, upload.text
                carga_id = upload.json()["id"]
                assert enqueued == [carga_id]

                # corre el worker con FakeImporter
                await import_file({}, carga_id)

                status = await client.get(
                    f"/cargas/{carga_id}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert status.status_code == 200, status.text
                body = status.json()
                assert body["estado"] == "procesada", body
                assert body["filas_ok"] == 1
                assert body["filas_error"] == 0
                assert body["errores"] == []

            async with owner_engine.begin() as conn:
                comprobantes = (
                    await conn.execute(
                        text(
                            """
                            SELECT empresa_id::text, anio_mes, origen, libro, tipo_cp,
                                   serie, numero, clave_cruce, total, carga_id::text
                            FROM comprobante
                            WHERE carga_id = :carga_id
                            """
                        ),
                        {"carga_id": carga_id},
                    )
                ).mappings().all()
                assert len(comprobantes) == 1
                row = comprobantes[0]
                assert row["empresa_id"] == EMPRESA_A
                assert row["anio_mes"] == "202611"
                assert row["origen"] == "RCE"
                assert row["libro"] == "C"
                assert row["tipo_cp"] == "01"
                assert row["serie"] == "F001"
                assert row["numero"] == "1"
                assert row["clave_cruce"] == "RUC|01|F001|1"
                assert Decimal(row["total"]) == Decimal("118.00")
                assert row["carga_id"] == carga_id

                carga_db = (
                    await conn.execute(
                        text(
                            """
                            SELECT estado, filas_ok, filas_error, errores
                            FROM carga WHERE id = :carga_id
                            """
                        ),
                        {"carga_id": carga_id},
                    )
                ).mappings().one()
                assert carga_db["estado"] == "procesada"
                assert carga_db["filas_ok"] == 1
                assert carga_db["filas_error"] == 0
                assert carga_db["errores"] == []

                await conn.execute(text("DELETE FROM comprobante WHERE carga_id = :id"), {"id": carga_id})
                await conn.execute(text("DELETE FROM bitacora WHERE entidad_id = :id"), {"id": carga_id})
                await conn.execute(text("DELETE FROM carga WHERE id = :id"), {"id": carga_id})
        finally:
            cargas.get_storage = original_carga_storage
            tasks.get_storage = original_task_storage
            cargas.enqueue_import_file = original_enqueue
            unregister_importer("RCE_TXT")
            await owner_engine.dispose()

    try:
        asyncio.run(run())
    finally:
        asyncio.run(app_engine.dispose())
