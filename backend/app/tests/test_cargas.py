"""T2.2: endpoint de carga multipart con idempotencia y RLS."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.api import cargas
from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.storage import LocalFileStorage
from app.main import app
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = "00000000-0000-4000-8000-000000000001"
EMPRESA_B = "00000000-0000-4000-8000-000000000002"


def _run(coro):
    return asyncio.run(coro)


async def _cliente_token(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "/auth/login",
        json={"email": "cliente@example.test", "password": SEED_PASSWORD_DEFAULT},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def test_carga_valida_idempotente_acceso_e_invalido(tmp_path: Path) -> None:
    async def run() -> None:
        await seed()
        storage = LocalFileStorage(tmp_path / "uploads")
        enqueued: list[str] = []

        original_storage = cargas.get_storage
        original_enqueue = cargas.enqueue_import_file
        cargas.get_storage = lambda: storage
        async def fake_enqueue(empresa_id, carga_id) -> None:
            enqueued.append(str(carga_id))
        cargas.enqueue_import_file = fake_enqueue

        owner_engine = create_async_engine(settings.database_url_owner)
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                token = await _cliente_token(client)
                headers = {"Authorization": f"Bearer {token}"}
                content = b"RCE;1;2;3\n"

                # subida valida
                response = await client.post(
                    f"/empresas/{EMPRESA_A}/cargas",
                    headers=headers,
                    data={"anio_mes": "202611", "tipo": "RCE_TXT"},
                    files={"archivo": ("sire.txt", content, "text/plain")},
                )
                assert response.status_code == 200, response.text
                first = response.json()
                assert first["estado"] == "pendiente"
                assert first["tipo"] == "RCE_TXT"
                assert first["empresa_id"] == EMPRESA_A
                assert len(first["sha256"]) == 64
                assert len(enqueued) == 1

                # subida repetida: misma empresa+tipo+sha256 -> 200, sin duplicar
                repeated = await client.post(
                    f"/empresas/{EMPRESA_A}/cargas",
                    headers=headers,
                    data={"anio_mes": "202611", "tipo": "RCE_TXT"},
                    files={"archivo": ("sire.txt", content, "text/plain")},
                )
                assert repeated.status_code == 200, repeated.text
                assert repeated.json()["id"] == first["id"]
                assert len(enqueued) == 1

                # lista y obtencion
                listed = await client.get(f"/empresas/{EMPRESA_A}/cargas", headers=headers)
                assert listed.status_code == 200
                assert any(c["id"] == first["id"] for c in listed.json())
                got = await client.get(f"/cargas/{first['id']}", headers=headers)
                assert got.status_code == 200
                assert got.json()["id"] == first["id"]

                # cliente sin acceso a otra empresa: 403 o 404
                denied = await client.post(
                    f"/empresas/{EMPRESA_B}/cargas",
                    headers=headers,
                    data={"anio_mes": "202611", "tipo": "RCE_TXT"},
                    files={"archivo": ("sire.txt", content, "text/plain")},
                )
                assert denied.status_code in (403, 404)

                # archivo invalido: extension no permitida
                invalid = await client.post(
                    f"/empresas/{EMPRESA_A}/cargas",
                    headers=headers,
                    data={"anio_mes": "202611", "tipo": "RCE_TXT"},
                    files={"archivo": ("sire.pdf", b"x", "application/pdf")},
                )
                assert invalid.status_code in (400, 415, 422)

                # sin token: 401
                no_auth = await client.post(
                    f"/empresas/{EMPRESA_A}/cargas",
                    data={"anio_mes": "202611", "tipo": "RCE_TXT"},
                    files={"archivo": ("sire.txt", content, "text/plain")},
                )
                assert no_auth.status_code == 401

            async with owner_engine.begin() as conn:
                count = (
                    await conn.execute(
                        text(
                            "SELECT count(*) FROM carga "
                            "WHERE empresa_id = :empresa_id AND tipo = 'RCE_TXT' AND sha256 = :sha256"
                        ),
                        {"empresa_id": EMPRESA_A, "sha256": first["sha256"]},
                    )
                ).scalar_one()
                assert count == 1
                bitacora_count = (
                    await conn.execute(
                        text(
                            "SELECT count(*) FROM bitacora "
                            "WHERE accion = 'carga' AND entidad_id = :id"
                        ),
                        {"id": first["id"]},
                    )
                ).scalar_one()
                assert bitacora_count == 1

                await conn.execute(text("DELETE FROM bitacora WHERE entidad_id = :id"), {"id": first["id"]})
                await conn.execute(text("DELETE FROM carga WHERE id = :id"), {"id": first["id"]})
        finally:
            cargas.get_storage = original_storage
            cargas.enqueue_import_file = original_enqueue
            await owner_engine.dispose()

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())

