"""T7.B: semántica v0 de botones y aislamiento del panel de supervisión."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.db import engine as app_engine
from app.main import app
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = "00000000-0000-4000-8000-000000000001"
EMPRESA_B = "00000000-0000-4000-8000-000000000002"
ESPECIALISTA = "especialista@example.test"
REVISOR = "revisor@example.test"
CLIENTE = "cliente@example.test"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(
        "/auth/login",
        json={"email": email, "password": SEED_PASSWORD_DEFAULT},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _preparar() -> dict[str, UUID]:
    """Crea una consulta por empresa y devuelve sus ids para limpieza."""
    owner = create_async_engine(settings.database_url_owner)
    consulta_a, consulta_b = uuid4(), uuid4()
    try:
        async with owner.begin() as conn:
            for consulta_id, empresa_id in (
                (consulta_a, EMPRESA_A),
                (consulta_b, EMPRESA_B),
            ):
                await conn.execute(
                    text(
                        """
                        INSERT INTO consulta_ia (
                            id, empresa_id, usuario_id, pregunta, respuesta
                        ) VALUES (
                            :id, :empresa_id, NULL, '¿Qué dice la norma?',
                            CAST(:respuesta AS jsonb)
                        )
                        """
                    ),
                    {
                        "id": consulta_id,
                        "empresa_id": UUID(empresa_id),
                        "respuesta": '{"respuesta": "texto original", "modo": "redactado"}',
                    },
                )
    finally:
        await owner.dispose()
    return {"a": consulta_a, "b": consulta_b}


async def _limpiar(consultas: dict[str, UUID]) -> None:
    owner = create_async_engine(settings.database_url_owner)
    try:
        async with owner.begin() as conn:
            ids = [str(value) for value in consultas.values()]
            evaluaciones = (
                await conn.execute(
                    text("SELECT id FROM evaluacion_respuesta WHERE consulta_ia_id = ANY(:ids)"),
                    {"ids": ids},
                )
            ).scalars().all()
            evaluation_ids = [str(value) for value in evaluaciones]
            if evaluation_ids:
                await conn.execute(
                    text("DELETE FROM evaluacion_revision WHERE evaluacion_id = ANY(:ids)"),
                    {"ids": evaluation_ids},
                )
            await conn.execute(
                text("DELETE FROM evaluacion_respuesta WHERE consulta_ia_id = ANY(:ids)"),
                {"ids": ids},
            )
            await conn.execute(
                text(
                    "DELETE FROM bitacora WHERE entidad = 'evaluacion_respuesta' "
                    "AND entidad_id = ANY(:ids)"
                ),
                {"ids": evaluation_ids or ["00000000-0000-0000-0000-000000000000"]},
            )
            await conn.execute(
                text("DELETE FROM consulta_ia WHERE id = ANY(:ids)"),
                {"ids": ids},
            )
    finally:
        await owner.dispose()


async def _crear(
    client: httpx.AsyncClient,
    token: str,
    consulta_id: UUID,
    accion: str,
    **extra: Any,
) -> httpx.Response:
    return await client.post(
        f"/empresas/{EMPRESA_A}/consultas/{consulta_id}/evaluaciones",
        headers=_headers(token),
        json={"accion": accion, **extra},
    )


def test_v0_guardar_cargar_a_revision_borrar_logico_corregir_conserva() -> None:
    async def run() -> None:
        await seed()
        consultas = await _preparar()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                token = await _login(client, ESPECIALISTA)

                guardar = await _crear(client, token, consultas["a"], "guardar")
                assert guardar.status_code == 201, guardar.text
                cuerpo = guardar.json()
                assert cuerpo["estado"] == "pendiente_revision"
                assert cuerpo["version_semantica"] == "v0"

                cargar = await _crear(client, token, consultas["a"], "cargar")
                assert cargar.status_code == 201, cargar.text
                assert cargar.json()["estado"] == "pendiente_revision"

                borrar = await _crear(client, token, consultas["a"], "borrar")
                assert borrar.status_code == 201, borrar.text
                assert borrar.json()["estado"] == "desaprobada"

                corregir = await _crear(
                    client,
                    token,
                    consultas["a"],
                    "corregir",
                    texto_corregido="texto corregido",
                )
                assert corregir.status_code == 201, corregir.text
                cuerpo = corregir.json()
                assert cuerpo["estado"] == "pendiente_revision"
                assert cuerpo["texto_corregido"] == "texto corregido"
                assert cuerpo["respuesta_snapshot"]["respuesta"] == "texto original"
        finally:
            await _limpiar(consultas)

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())


def test_corregir_sin_texto_se_rechaza() -> None:
    async def run() -> None:
        await seed()
        consultas = await _preparar()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                token = await _login(client, ESPECIALISTA)
                respuesta = await _crear(client, token, consultas["a"], "corregir")
                assert respuesta.status_code == 400
        finally:
            await _limpiar(consultas)

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())


def test_cliente_no_evalua_y_otra_empresa_no_expone_consulta() -> None:
    async def run() -> None:
        await seed()
        consultas = await _preparar()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                cliente = await _login(client, CLIENTE)
                respuesta = await _crear(client, cliente, consultas["a"], "guardar")
                assert respuesta.status_code == 403

                # Consulta de la empresa B no es evaluable desde la empresa A.
                especialista = await _login(client, ESPECIALISTA)
                respuesta = await _crear(client, especialista, consultas["b"], "guardar")
                assert respuesta.status_code == 404
        finally:
            await _limpiar(consultas)

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())


def test_panel_supervisor_aprueba_y_no_expone_otra_empresa() -> None:
    async def run() -> None:
        await seed()
        consultas = await _preparar()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                especialista = await _login(client, ESPECIALISTA)
                propuesta = await _crear(client, especialista, consultas["a"], "guardar")
                assert propuesta.status_code == 201, propuesta.text
                evaluacion_id = propuesta.json()["id"]

                supervisor = await _login(client, REVISOR)
                headers = _headers(supervisor)
                listado = await client.get(
                    f"/empresas/{EMPRESA_A}/evaluaciones", headers=headers
                )
                assert listado.status_code == 200, listado.text
                assert any(item["id"] == evaluacion_id for item in listado.json())

                revision = await client.post(
                    f"/empresas/{EMPRESA_A}/evaluaciones/{evaluacion_id}/revision",
                    headers=headers,
                    json={"decision": "aprobar", "comentario": "De acuerdo"},
                )
                assert revision.status_code == 200, revision.text
                cuerpo = revision.json()
                assert cuerpo["estado"] == "aprobada"
                assert cuerpo["ultima_decision"] == "aprobar"
                assert cuerpo["ultimo_comentario_supervisor"] == "De acuerdo"
                # La aprobación no publica ni verifica cifras.
                assert "verificado" not in cuerpo["respuesta_snapshot"]

                rechazo = await client.post(
                    f"/empresas/{EMPRESA_A}/evaluaciones/{evaluacion_id}/revision",
                    headers=headers,
                    json={"decision": "rechazar", "comentario": "Revisar"},
                )
                assert rechazo.status_code == 409  # ya revisada

                # El especialista no aprueba su propio trabajo.
                intento = await client.post(
                    f"/empresas/{EMPRESA_A}/evaluaciones/{evaluacion_id}/revision",
                    headers=_headers(especialista),
                    json={"decision": "aprobar"},
                )
                assert intento.status_code == 403

                # El revisor no tiene membresía en la empresa B: no puede listar
                # ese panel (aislamiento por empresa).
                otra = await client.get(
                    f"/empresas/{EMPRESA_B}/evaluaciones", headers=headers
                )
                assert otra.status_code == 403
        finally:
            await _limpiar(consultas)

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())


def test_bitacora_append_only_registra_propuesta_y_revision() -> None:
    async def run() -> None:
        await seed()
        consultas = await _preparar()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                especialista = await _login(client, ESPECIALISTA)
                propuesta = await _crear(client, especialista, consultas["a"], "guardar")
                evaluacion_id = propuesta.json()["id"]
                supervisor = await _login(client, REVISOR)
                respuesta = await client.post(
                    f"/empresas/{EMPRESA_A}/evaluaciones/{evaluacion_id}/revision",
                    headers=_headers(supervisor),
                    json={"decision": "aprobar"},
                )
                assert respuesta.status_code == 200, respuesta.text

            owner = create_async_engine(settings.database_url_owner)
            try:
                async with owner.connect() as conn:
                    total = await conn.scalar(
                        text(
                            "SELECT count(*) FROM bitacora WHERE entidad_id = :id "
                            "AND accion IN ('evaluacion_crear', 'evaluacion_revisar')"
                        ),
                        {"id": str(evaluacion_id)},
                    )
                assert total == 2
            finally:
                await owner.dispose()
        finally:
            await _limpiar(consultas)

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())
