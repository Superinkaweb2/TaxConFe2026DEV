"""T3.4: API de alertas, cruces, RBAC, RLS y transiciones auditadas."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.storage import LocalFileStorage
from app.ingestion.registry import register_importer, unregister_importer
from app.main import app
from app.tests.fake_importer import FakeImporter
from app.workers import queue as queue_module
from app.workers import tasks
from app.workers.queue import cruces_job_id
from app.workers.tasks import import_file
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = UUID("00000000-0000-4000-8000-000000000001")
EMPRESA_B = UUID("00000000-0000-4000-8000-000000000002")
ANIO_MES = "202612"

CODIGO_A1 = "TEST_ROJA_A1"
CODIGO_A2 = "TEST_AMBAR_A2"
CODIGO_A3 = "TEST_VERDE_A3"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(
        "/auth/login",
        json={"email": email, "password": SEED_PASSWORD_DEFAULT},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _crear_alerta(
    owner,
    empresa_id: UUID,
    *,
    estado: str = "abierta",
    severidad: str = "roja",
    codigo: str = "TEST_ALERTA",
    clave: str | None = None,
) -> int:
    async with owner.begin() as conn:
        result = await conn.execute(
            text(
                """
                INSERT INTO alerta (
                    empresa_id, anio_mes, regla_codigo, regla_version,
                    severidad, estado, detalle, clave
                )
                VALUES (
                    :empresa_id, :anio_mes, :codigo, 1,
                    :severidad, :estado, CAST(:detalle AS jsonb), :clave
                )
                RETURNING id
                """
            ),
            {
                "empresa_id": empresa_id,
                "anio_mes": ANIO_MES,
                "codigo": codigo,
                "severidad": severidad,
                "estado": estado,
                "detalle": json.dumps({"origen": "test"}),
                "clave": clave or f"{codigo}-{uuid4().hex}",
            },
        )
        return int(result.scalar_one())


async def _limpiar(owner, empresa_ids: tuple[UUID, ...] = (EMPRESA_A, EMPRESA_B)) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                """
                DELETE FROM bitacora
                WHERE entidad = 'alerta'
                  AND entidad_id IN (
                      SELECT id::text FROM alerta
                      WHERE empresa_id = ANY(:ids) AND anio_mes = :anio_mes
                  )
                """
            ),
            {"ids": list(empresa_ids), "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text(
                """
                DELETE FROM bitacora
                WHERE entidad = 'cruce_run'
                  AND entidad_id IN (
                      SELECT id::text FROM cruce_run
                      WHERE empresa_id = ANY(:ids) AND anio_mes = :anio_mes
                  )
                """
            ),
            {"ids": list(empresa_ids), "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text(
                "DELETE FROM alerta WHERE empresa_id = ANY(:ids) AND anio_mes = :anio_mes"
            ),
            {"ids": list(empresa_ids), "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text(
                "DELETE FROM cruce_run WHERE empresa_id = ANY(:ids) AND anio_mes = :anio_mes"
            ),
            {"ids": list(empresa_ids), "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text(
                """
                DELETE FROM comprobante
                WHERE carga_id IN (
                    SELECT id FROM carga
                    WHERE empresa_id = ANY(:ids) AND anio_mes = :anio_mes
                )
                """
            ),
            {"ids": list(empresa_ids), "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text(
                "DELETE FROM carga WHERE empresa_id = ANY(:ids) AND anio_mes = :anio_mes"
            ),
            {"ids": list(empresa_ids), "anio_mes": ANIO_MES},
        )


class _FakeJob:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id


class _FakeQueue:
    """Simula ARQ: `_job_id` repetido devuelve None."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...], str | None]] = []
        self.job_ids: set[str] = set()
        self.closed = 0

    async def enqueue_job(self, name: str, *args: str, _job_id: str | None = None):
        self.calls.append((name, args, _job_id))
        if _job_id in self.job_ids:
            return None
        self.job_ids.add(_job_id or "")
        return _FakeJob(_job_id or "")

    async def close(self) -> None:
        self.closed += 1


def test_post_cruces_encola_idempotente_y_rbac() -> None:
    async def run() -> None:
        await seed()
        fake_queue = _FakeQueue()

        async def fake_create_pool(_settings):
            return fake_queue

        original_create_pool = queue_module.create_pool
        queue_module.create_pool = fake_create_pool
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                especialista = await _login(client, "especialista@example.test")
                revisor = await _login(client, "revisor@example.test")
                admin = await _login(client, "admin@example.test")
                cliente = await _login(client, "cliente@example.test")

                url = f"/empresas/{EMPRESA_A}/periodos/{ANIO_MES}/cruces"
                first = await client.post(url, headers=_headers(especialista))
                assert first.status_code == 200, first.text
                body = first.json()
                assert body["estado"] == "encolado"
                assert body["job_id"] == cruces_job_id(EMPRESA_A, ANIO_MES)
                assert body["job_id"] == f"cruces:{EMPRESA_A}:{ANIO_MES}"
                assert fake_queue.calls[0][0] == "run_cruces"
                assert fake_queue.calls[0][1] == (str(EMPRESA_A), ANIO_MES)
                assert fake_queue.calls[0][2] == body["job_id"]

                repeated = await client.post(url, headers=_headers(revisor))
                assert repeated.status_code == 200, repeated.text
                assert repeated.json()["estado"] == "ya_encolado"
                assert repeated.json()["job_id"] == body["job_id"]
                assert len(fake_queue.calls) == 2

                admin_repeat = await client.post(url, headers=_headers(admin))
                assert admin_repeat.status_code == 200, admin_repeat.text
                assert admin_repeat.json()["estado"] == "ya_encolado"
                assert len(fake_queue.calls) == 3

                denied_client = await client.post(url, headers=_headers(cliente))
                assert denied_client.status_code == 403

                denied_empresa = await client.post(
                    f"/empresas/{EMPRESA_B}/periodos/{ANIO_MES}/cruces",
                    headers=_headers(revisor),
                )
                assert denied_empresa.status_code == 403

                invalid_month = await client.post(
                    f"/empresas/{EMPRESA_A}/periodos/202613/cruces",
                    headers=_headers(especialista),
                )
                assert invalid_month.status_code == 422
                assert len(fake_queue.calls) == 3
        finally:
            queue_module.create_pool = original_create_pool
            await app_engine.dispose()

    asyncio.run(run())


def test_ultimo_cruce_incluye_resumen_y_respeta_rls() -> None:
    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        try:
            await _limpiar(owner)
            run_id = uuid4()
            async with owner.begin() as conn:
                await conn.execute(
                    text(
                        """
                        INSERT INTO cruce_run (
                            id, empresa_id, anio_mes, estado, version_motor,
                            cargas_usadas, resumen
                        )
                        VALUES (
                            :id, :empresa_id, :anio_mes, 'procesada', 'test',
                            CAST(:cargas AS jsonb), CAST(:resumen AS jsonb)
                        )
                        """
                    ),
                    {
                        "id": run_id,
                        "empresa_id": EMPRESA_A,
                        "anio_mes": ANIO_MES,
                        "cargas": json.dumps([{"tipo": "RCE_TXT"}]),
                        "resumen": json.dumps(
                            {
                                "padron_cargado": True,
                                "reglas_omitidas": [],
                                "alertas": 3,
                            }
                        ),
                    },
                )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                especialista = await _login(client, "especialista@example.test")
                revisor = await _login(client, "revisor@example.test")
                cliente = await _login(client, "cliente@example.test")

                response = await client.get(
                    f"/empresas/{EMPRESA_A}/periodos/{ANIO_MES}/cruces/ultimo",
                    headers=_headers(especialista),
                )
                assert response.status_code == 200, response.text
                body = response.json()
                assert body["id"] == str(run_id)
                assert body["estado"] == "procesada"
                assert body["resumen"]["padron_cargado"] is True
                assert body["resumen"]["reglas_omitidas"] == []
                assert body["resumen"]["alertas"] == 3

                other = await client.get(
                    f"/empresas/{EMPRESA_B}/periodos/{ANIO_MES}/cruces/ultimo",
                    headers=_headers(revisor),
                )
                assert other.status_code == 403

                denied = await client.get(
                    f"/empresas/{EMPRESA_A}/periodos/{ANIO_MES}/cruces/ultimo",
                    headers=_headers(cliente),
                )
                assert denied.status_code == 403
        finally:
            await _limpiar(owner)
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_alertas_listado_filtros_limite_y_resumen() -> None:
    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        try:
            await _limpiar(owner)
            await _crear_alerta(
                owner, EMPRESA_A, codigo=CODIGO_A1, severidad="roja", estado="abierta"
            )
            await _crear_alerta(
                owner,
                EMPRESA_A,
                codigo=CODIGO_A2,
                severidad="ambar",
                estado="en_revision",
            )
            await _crear_alerta(
                owner, EMPRESA_A, codigo=CODIGO_A1, severidad="roja", estado="resuelta"
            )
            await _crear_alerta(
                owner, EMPRESA_A, codigo=CODIGO_A3, severidad="verde", estado="abierta"
            )
            await _crear_alerta(
                owner, EMPRESA_B, codigo=CODIGO_A1, severidad="roja", estado="abierta"
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                especialista = await _login(client, "especialista@example.test")
                revisor = await _login(client, "revisor@example.test")
                cliente = await _login(client, "cliente@example.test")

                base = f"/empresas/{EMPRESA_A}/alertas"
                todas = await client.get(
                    base,
                    headers=_headers(especialista),
                    params={"anio_mes": ANIO_MES},
                )
                assert todas.status_code == 200, todas.text
                body = todas.json()
                assert body["total"] == 4
                assert len(body["items"]) == 4
                assert {item["empresa_id"] for item in body["items"]} == {
                    str(EMPRESA_A)
                }
                assert all(item["anio_mes"] == ANIO_MES for item in body["items"])

                rojas = await client.get(
                    base,
                    headers=_headers(especialista),
                    params={"anio_mes": ANIO_MES, "severidad": "roja"},
                )
                assert rojas.json()["total"] == 2

                abiertas = await client.get(
                    base,
                    headers=_headers(especialista),
                    params={"anio_mes": ANIO_MES, "estado": "abierta"},
                )
                assert abiertas.json()["total"] == 2

                por_codigo = await client.get(
                    base,
                    headers=_headers(especialista),
                    params={"anio_mes": ANIO_MES, "codigo": CODIGO_A1},
                )
                assert por_codigo.json()["total"] == 2

                combinado = await client.get(
                    base,
                    headers=_headers(especialista),
                    params={
                        "anio_mes": ANIO_MES,
                        "severidad": "roja",
                        "estado": "abierta",
                        "codigo": CODIGO_A1,
                    },
                )
                assert combinado.json()["total"] == 1

                limitado = await client.get(
                    base,
                    headers=_headers(especialista),
                    params={"anio_mes": ANIO_MES, "limit": 2, "offset": 1},
                )
                assert limitado.json()["total"] == 4
                assert len(limitado.json()["items"]) == 2

                too_large = await client.get(
                    base,
                    headers=_headers(especialista),
                    params={"anio_mes": ANIO_MES, "limit": 201},
                )
                assert too_large.status_code == 422

                invalid_severidad = await client.get(
                    base,
                    headers=_headers(especialista),
                    params={"anio_mes": ANIO_MES, "severidad": "morada"},
                )
                assert invalid_severidad.status_code == 422

                denied_client = await client.get(
                    base,
                    headers=_headers(cliente),
                    params={"anio_mes": ANIO_MES},
                )
                assert denied_client.status_code == 403

                denied_empresa = await client.get(
                    f"/empresas/{EMPRESA_B}/alertas",
                    headers=_headers(revisor),
                    params={"anio_mes": ANIO_MES},
                )
                assert denied_empresa.status_code == 403

                resumen = await client.get(
                    f"/empresas/{EMPRESA_A}/alertas/resumen",
                    headers=_headers(especialista),
                    params={"anio_mes": ANIO_MES},
                )
                assert resumen.status_code == 200, resumen.text
                data = resumen.json()
                assert data["total"] == 4
                assert data["por_severidad"] == {"roja": 2, "ambar": 1, "verde": 1}
                assert data["por_estado"] == {
                    "abierta": 2,
                    "en_revision": 1,
                    "resuelta": 1,
                    "descartada": 0,
                    "obsoleta": 0,
                }
                assert data["por_regla"] == {
                    CODIGO_A1: 2,
                    CODIGO_A2: 1,
                    CODIGO_A3: 1,
                }

                resumen_denied = await client.get(
                    f"/empresas/{EMPRESA_A}/alertas/resumen",
                    headers=_headers(cliente),
                    params={"anio_mes": ANIO_MES},
                )
                assert resumen_denied.status_code == 403
        finally:
            await _limpiar(owner)
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_post_estado_transiciones_permitidas_prohibidas_y_bitacora() -> None:
    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        try:
            await _limpiar(owner)
            alerta_id = await _crear_alerta(owner, EMPRESA_A)
            obsoleta_id = await _crear_alerta(
                owner, EMPRESA_A, estado="obsoleta", codigo="TEST_OBSOLETA"
            )
            otra_empresa_id = await _crear_alerta(
                owner, EMPRESA_B, codigo="TEST_OTRA_EMPRESA"
            )
            aprobar_id = await _crear_alerta(
                owner, EMPRESA_A, codigo="TEST_APROBAR"
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                especialista = await _login(client, "especialista@example.test")
                revisor = await _login(client, "revisor@example.test")
                admin = await _login(client, "admin@example.test")
                cliente = await _login(client, "cliente@example.test")

                def url(alerta_id_: int) -> str:
                    return f"/alertas/{alerta_id_}/estado"

                denied_client = await client.post(
                    url(alerta_id),
                    headers=_headers(cliente),
                    json={"estado": "en_revision"},
                )
                assert denied_client.status_code == 403

                a_revision = await client.post(
                    url(alerta_id),
                    headers=_headers(especialista),
                    json={"estado": "en_revision"},
                )
                assert a_revision.status_code == 200, a_revision.text
                assert a_revision.json()["estado"] == "en_revision"

                a_abierta = await client.post(
                    url(alerta_id),
                    headers=_headers(especialista),
                    json={"estado": "abierta"},
                )
                assert a_abierta.status_code == 200

                denied_especialista = await client.post(
                    url(alerta_id),
                    headers=_headers(especialista),
                    json={"estado": "resuelta", "motivo": "no puede"},
                )
                assert denied_especialista.status_code == 403

                sin_motivo = await client.post(
                    url(alerta_id),
                    headers=_headers(revisor),
                    json={"estado": "resuelta"},
                )
                assert sin_motivo.status_code == 422

                resuelta = await client.post(
                    url(alerta_id),
                    headers=_headers(revisor),
                    json={"estado": "resuelta", "motivo": "cuadra con SIRE"},
                )
                assert resuelta.status_code == 200, resuelta.text

                reabrir_sin_motivo = await client.post(
                    url(alerta_id),
                    headers=_headers(revisor),
                    json={"estado": "abierta"},
                )
                assert reabrir_sin_motivo.status_code == 422

                reabierta = await client.post(
                    url(alerta_id),
                    headers=_headers(revisor),
                    json={"estado": "abierta", "motivo": "revision adicional"},
                )
                assert reabierta.status_code == 200

                descartada = await client.post(
                    url(alerta_id),
                    headers=_headers(admin),
                    json={"estado": "descartada", "motivo": "no aplica"},
                )
                assert descartada.status_code == 200

                reabierta_admin = await client.post(
                    url(alerta_id),
                    headers=_headers(admin),
                    json={"estado": "abierta", "motivo": "reabrir descartada"},
                )
                assert reabierta_admin.status_code == 200

                a_revision_revisor = await client.post(
                    url(alerta_id),
                    headers=_headers(revisor),
                    json={"estado": "en_revision"},
                )
                assert a_revision_revisor.status_code == 200

                misma = await client.post(
                    url(alerta_id),
                    headers=_headers(revisor),
                    json={"estado": "en_revision"},
                )
                assert misma.status_code == 409

                obsoleta = await client.post(
                    url(obsoleta_id),
                    headers=_headers(revisor),
                    json={"estado": "en_revision"},
                )
                assert obsoleta.status_code == 409

                a_obsoleta = await client.post(
                    url(alerta_id),
                    headers=_headers(revisor),
                    json={"estado": "obsoleta"},
                )
                assert a_obsoleta.status_code == 422

                rls_otra_empresa = await client.post(
                    url(otra_empresa_id),
                    headers=_headers(revisor),
                    json={"estado": "en_revision"},
                )
                assert rls_otra_empresa.status_code == 404

                aprobar = await client.post(
                    f"/alertas/{aprobar_id}/aprobar", headers=_headers(revisor)
                )
                assert aprobar.status_code == 200, aprobar.text
                assert aprobar.json()["estado"] == "resuelta"

            async with owner.connect() as conn:
                bitacora = (
                    await conn.execute(
                        text(
                            """
                            SELECT antes, despues
                            FROM bitacora
                            WHERE entidad = 'alerta'
                              AND entidad_id = :alerta_id
                              AND accion = 'alerta_estado'
                            ORDER BY ts DESC, id DESC
                            LIMIT 1
                            """
                        ),
                        {"alerta_id": str(alerta_id)},
                    )
                ).mappings().one()
                assert bitacora["antes"]["estado"] == "abierta"
                assert bitacora["despues"]["estado"] == "en_revision"

                con_motivo = (
                    await conn.execute(
                        text(
                            """
                            SELECT antes, despues
                            FROM bitacora
                            WHERE entidad = 'alerta'
                              AND entidad_id = :alerta_id
                              AND accion = 'alerta_estado'
                              AND despues->>'motivo' = 'cuadra con SIRE'
                            """
                        ),
                        {"alerta_id": str(alerta_id)},
                    )
                ).mappings().one()
                assert con_motivo["antes"]["estado"] == "abierta"
                assert con_motivo["despues"]["estado"] == "resuelta"

                aprobada = (
                    await conn.execute(
                        text("SELECT estado FROM alerta WHERE id = :id"),
                        {"id": aprobar_id},
                    )
                ).scalar_one()
                assert aprobada == "resuelta"
        finally:
            await _limpiar(owner)
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_import_file_encola_cruces_cuando_hay_rce_y_erp(tmp_path: Path) -> None:
    async def run() -> None:
        await seed()
        storage = LocalFileStorage(tmp_path / "uploads")
        original_storage = tasks.get_storage
        original_enqueue = tasks.enqueue_run_cruces
        tasks.get_storage = lambda: storage
        llamadas: list[tuple[str, str]] = []

        async def fake_enqueue(empresa_id, anio_mes) -> None:
            llamadas.append((str(empresa_id), anio_mes))

        tasks.enqueue_run_cruces = fake_enqueue
        register_importer("RCE_TXT", FakeImporter())
        register_importer("CONTANET_XLSX", FakeImporter())

        owner = create_async_engine(settings.database_url_owner)
        try:
            await _limpiar(owner)

            async def insertar_carga(tipo: str, carga_id: UUID) -> None:
                key = f"{EMPRESA_A}/{ANIO_MES}/{carga_id}/{tipo}.bin"
                storage.save(key, b"datos")
                async with owner.begin() as conn:
                    await conn.execute(
                        text(
                            """
                            INSERT INTO carga (
                                id, empresa_id, anio_mes, tipo, storage_key,
                                sha256, estado
                            )
                            VALUES (
                                :id, :empresa_id, :anio_mes, :tipo, :key,
                                :sha256, 'pendiente'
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

            carga_rce = uuid4()
            await insertar_carga("RCE_TXT", carga_rce)
            await import_file({}, EMPRESA_A, carga_rce)
            assert llamadas == []

            carga_erp = uuid4()
            await insertar_carga("CONTANET_XLSX", carga_erp)
            await import_file({}, EMPRESA_A, carga_erp)
            assert llamadas == [(str(EMPRESA_A), ANIO_MES)]
            assert cruces_job_id(EMPRESA_A, ANIO_MES) == (
                f"cruces:{EMPRESA_A}:{ANIO_MES}"
            )

            # Reimportar una carga ya procesada no vuelve a encolar.
            await import_file({}, EMPRESA_A, carga_erp)
            assert len(llamadas) == 1

            async with owner.connect() as conn:
                estados = (
                    await conn.execute(
                        text(
                            """
                            SELECT estado, tipo FROM carga
                            WHERE id = ANY(:ids)
                            ORDER BY tipo
                            """
                        ),
                        {"ids": [carga_rce, carga_erp]},
                    )
                ).mappings().all()
            assert [row["estado"] for row in estados] == ["procesada", "procesada"]
        finally:
            await _limpiar(owner)
            tasks.get_storage = original_storage
            tasks.enqueue_run_cruces = original_enqueue
            unregister_importer("RCE_TXT")
            unregister_importer("CONTANET_XLSX")
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())
