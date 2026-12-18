"""API del chat con proveedores falsos: RBAC, RLS, auditoría y modo extractivo."""

import asyncio
from datetime import date
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.rag import get_rag_providers
from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.db import rag_engine
from app.main import app
from app.rag.providers.base import ProveedorNoDisponibleError
from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
from app.rag.retrieve import Recuperacion, recuperar
from app.rag.service import ProveedoresRAG
from app.tests.rag_fixtures import asegurar_corpus_prueba
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = UUID("00000000-0000-4000-8000-000000000001")
EMPRESA_B = UUID("00000000-0000-4000-8000-000000000002")
PREGUNTA = "¿Cómo se acredita la exhibición imaginaria con una ficha verde de prueba?"
PREGUNTA_SIN_EVIDENCIA = "xilófono cuántico doméstico sin relación con el corpus"
MODELOS = (
    "fake-chat-ok",
    "fake-chat-abst",
    "fake-chat-down",
    "fake-chat-enlace",
)


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(
        "/auth/login",
        json={"email": email, "password": SEED_PASSWORD_DEFAULT},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _limpiar(owner) -> None:
    async with owner.begin() as conn:
        params = {"modelos": list(MODELOS)}
        consulta_ids = (
            await conn.execute(
                text(
                    "SELECT id::text FROM consulta_ia WHERE modelo = ANY(:modelos)"
                ),
                params,
            )
        ).scalars().all()
        conv_ids = (
            await conn.execute(
                text(
                    """
                    SELECT DISTINCT conversacion_id::text
                    FROM consulta_ia
                    WHERE modelo = ANY(:modelos)
                      AND conversacion_id IS NOT NULL
                    """
                ),
                params,
            )
        ).scalars().all()
        if consulta_ids:
            await conn.execute(
                text(
                    """
                    DELETE FROM bitacora
                    WHERE entidad = 'consulta_ia'
                      AND entidad_id = ANY(:ids)
                    """
                ),
                {"ids": list(consulta_ids)},
            )
        await conn.execute(
            text("DELETE FROM consulta_ia WHERE modelo = ANY(:modelos)"),
            params,
        )
        if conv_ids:
            await conn.execute(
                text(
                    """
                    DELETE FROM bitacora
                    WHERE entidad = 'conversacion'
                      AND entidad_id = ANY(:ids)
                    """
                ),
                {"ids": list(conv_ids)},
            )
            await conn.execute(
                text("DELETE FROM conversacion WHERE id = ANY(:ids)"),
                {"ids": list(conv_ids)},
            )


def test_chat_api_rbac_auditoria_abstencion_y_modelo_caido() -> None:
    async def run() -> None:
        await seed()
        await asegurar_corpus_prueba()
        owner = create_async_engine(settings.database_url_owner)
        await _limpiar(owner)
        try:
            recuperacion = await recuperar(
                rag_engine, PREGUNTA, date(2026, 6, 1), FakeEmbeddingProvider()
            )
            fragmento = next(
                item
                for item in recuperacion.fragmentos
                if item.referencia == "IVE Art. 4"
            )
            salida = {
                "respuesta": f"La ficha acredita la exhibición [{fragmento.fragmento_id}].",
                "citas": [
                    {
                        "fragmento_id": fragmento.fragmento_id,
                        "cita_textual": fragmento.texto,
                    }
                ],
                "conflicto": False,
                "sin_evidencia": False,
            }
            llm_ok = FakeLLMProvider([salida, salida], model="fake-chat-ok")
            proveedores_ok = ProveedoresRAG(llm_ok, FakeEmbeddingProvider())
            app.dependency_overrides[get_rag_providers] = lambda: proveedores_ok

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                revisor = await _login(client, "revisor@example.test")
                cliente = await _login(client, "cliente@example.test")
                url = f"/empresas/{EMPRESA_A}/chat"
                payload = {"pregunta": PREGUNTA, "fecha_referencia": "2026-06-01"}

                sin_token = await client.post(url, json=payload)
                assert sin_token.status_code == 401
                otra_empresa = await client.post(
                    f"/empresas/{EMPRESA_B}/chat",
                    json=payload,
                    headers=_headers(revisor),
                )
                assert otra_empresa.status_code in {403, 404}
                demasiado_larga = await client.post(
                    url,
                    json={"pregunta": "x" * 1001},
                    headers=_headers(revisor),
                )
                assert demasiado_larga.status_code == 422
                assert llm_ok.call_count == 0

                valida = await client.post(url, json=payload, headers=_headers(revisor))
                assert valida.status_code == 200, valida.text
                assert valida.json()["abstencion"] is False
                assert valida.json()["modo"] == "redactado"
                assert valida.json()["citas"][0]["numero"] == "PRUEBA-NORMA-001"
                assert valida.json()["conversacion_id"]
                assert llm_ok.call_count == 1

                cliente_ok = await client.post(
                    url, json=payload, headers=_headers(cliente)
                )
                assert cliente_ok.status_code == 200, cliente_ok.text
                assert cliente_ok.json()["conversacion_id"]
                assert llm_ok.call_count == 2
                consulta_id = valida.json()["consulta_ia_id"]

                async with owner.connect() as conn:
                    consulta = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT id::text, respuesta, chunk_ids, abstuvo,
                                        conflicto, modelo, modo, motivo_modo,
                                        empresa_id::text, usuario_id::text
                                    FROM consulta_ia WHERE id = :id
                                    """
                                ),
                                {"id": consulta_id},
                            )
                        )
                        .mappings()
                        .one()
                    )
                    assert consulta["abstuvo"] is False
                    assert consulta["modo"] == "redactado"
                    assert consulta["motivo_modo"] is None
                    assert consulta["empresa_id"] == str(EMPRESA_A)
                    assert len(consulta["chunk_ids"]) > 0
                    assert consulta["respuesta"]["citas"][0]["cita_textual"]
                    bitacora = (
                        await conn.execute(
                            text(
                                """
                                SELECT count(*) FROM bitacora
                                WHERE accion = 'ia_consulta' AND entidad = 'consulta_ia'
                                  AND entidad_id = :id
                                """
                            ),
                            {"id": consulta["id"]},
                        )
                    ).scalar_one()
                    assert bitacora == 1

                llm_abst = FakeLLMProvider(model="fake-chat-abst")
                app.dependency_overrides[get_rag_providers] = lambda: ProveedoresRAG(
                    llm_abst, FakeEmbeddingProvider()
                )
                abstencion = await client.post(
                    url,
                    json={"pregunta": PREGUNTA_SIN_EVIDENCIA},
                    headers=_headers(revisor),
                )
                assert abstencion.status_code == 200, abstencion.text
                assert abstencion.json()["motivo_abstencion"] == "EVIDENCIA_BAJA"
                assert llm_abst.call_count == 0

                llm_down = FakeLLMProvider(
                    [ProveedorNoDisponibleError("Ollama caído")],
                    model="fake-chat-down",
                )
                app.dependency_overrides[get_rag_providers] = lambda: ProveedoresRAG(
                    llm_down, FakeEmbeddingProvider()
                )
                caido = await client.post(url, json=payload, headers=_headers(revisor))
                assert caido.status_code == 200, caido.text
                assert caido.json()["modo"] == "extractivo"
                assert caido.json()["abstencion"] is False
                assert caido.json()["motivo_modo"] == "MODELO_NO_DISPONIBLE"
                assert caido.json()["citas"]

                async with owner.connect() as conn:
                    auditadas = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT modelo, abstuvo, modo, motivo_modo,
                                        respuesta->>'motivo_abstencion' AS motivo
                                    FROM consulta_ia
                                    WHERE modelo IN ('fake-chat-abst', 'fake-chat-down')
                                    ORDER BY modelo
                                    """
                                )
                            )
                        )
                        .mappings()
                        .all()
                    )
                    assert len(auditadas) == 2
                    por_modelo = {fila["modelo"]: fila for fila in auditadas}
                    assert por_modelo["fake-chat-abst"]["abstuvo"] is True
                    assert por_modelo["fake-chat-abst"]["modo"] == "abstencion"
                    assert por_modelo["fake-chat-abst"]["motivo"] == "EVIDENCIA_BAJA"
                    assert por_modelo["fake-chat-abst"]["motivo_modo"] == "EVIDENCIA_BAJA"
                    assert por_modelo["fake-chat-down"]["abstuvo"] is False
                    assert por_modelo["fake-chat-down"]["modo"] == "extractivo"
                    assert (
                        por_modelo["fake-chat-down"]["motivo_modo"]
                        == "MODELO_NO_DISPONIBLE"
                    )
                    bitacoras = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT despues->>'modo' AS modo,
                                        despues->>'motivo_modo' AS motivo_modo
                                    FROM bitacora
                                    WHERE accion = 'ia_consulta' AND entidad_id IN (
                                        SELECT id::text FROM consulta_ia
                                        WHERE modelo IN ('fake-chat-abst', 'fake-chat-down')
                                    )
                                    """
                                )
                            )
                        )
                        .mappings()
                        .all()
                    )
                    assert len(bitacoras) == 2
                    assert {fila["modo"] for fila in bitacoras} == {
                        "abstencion",
                        "extractivo",
                    }
                    assert {fila["motivo_modo"] for fila in bitacoras} == {
                        "EVIDENCIA_BAJA",
                        "MODELO_NO_DISPONIBLE",
                    }

                fuentes = await client.get("/corpus/fuentes", headers=_headers(revisor))
                assert fuentes.status_code == 200, fuentes.text
                items = fuentes.json()
                numeros = {item["numero"] for item in items}
                assert {
                    "PRUEBA-NORMA-001",
                    "PRUEBA-INFORME-002",
                    "PRUEBA-PRECEDENTE-003",
                    "PRUEBA-ANTECEDENTE-004",
                    "PRUEBA-NORMA-DEROGADA-005",
                    "PRUEBA-BOLETIN-006",
                }.issubset(numeros)
                assert all(item["cantidad_fragmentos"] >= 1 for item in items)
                assert all(item["es_prueba"] for item in items)
                assert items[0]["nivel_etiqueta"] == "Norma vigente"
                assert any(item["nivel"] == 5 for item in items)
                cliente_fuentes = await client.get(
                    "/corpus/fuentes", headers=_headers(cliente)
                )
                assert cliente_fuentes.status_code == 403
                assert (await client.get("/corpus/fuentes")).status_code == 401

                # El calentamiento no depende del rol: el cliente también
                # calienta la GPU al abrir el asistente. El catálogo de fuentes
                # sigue siendo el único endpoint restringido a roles internos.
                calentar_cliente = await client.post(
                    "/asistente/calentar", headers=_headers(cliente)
                )
                assert calentar_cliente.status_code == 200, calentar_cliente.text
                assert calentar_cliente.json() == {
                    "ok": True,
                    "estado": "calentando",
                }
                calentar_revisor = await client.post(
                    "/asistente/calentar", headers=_headers(revisor)
                )
                assert calentar_revisor.status_code == 200, calentar_revisor.text
                assert (await client.post("/asistente/calentar")).status_code == 401
        finally:
            app.dependency_overrides.clear()
            await _limpiar(owner)
            await owner.dispose()
            await rag_engine.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_chat_api_audita_modo_enlace_con_normalizacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        await seed()
        monkeypatch.setattr(settings, "web_retrieval_enabled", True)

        async def sin_corpus(*_args, **_kwargs):
            return Recuperacion([])

        async def no_red(*_args, **_kwargs):
            raise AssertionError("El enlace sembrado no debe consultar la red")

        monkeypatch.setattr("app.rag.service.recuperar", sin_corpus)
        monkeypatch.setattr("app.rag.web.obtener_secciones", no_red)
        monkeypatch.setattr("app.rag.web._resultados_gobpe", no_red)
        monkeypatch.setattr("app.rag.web._resultados_bing", no_red)

        llm = FakeLLMProvider(model="fake-chat-enlace")
        app.dependency_overrides[get_rag_providers] = lambda: ProveedoresRAG(
            llm, FakeEmbeddingProvider()
        )
        owner = create_async_engine(settings.database_url_owner)
        await _limpiar(owner)
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                revisor = await _login(client, "revisor@example.test")
                respuesta = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={
                        "pregunta": "dame el lonk de contacto de SUNAT",
                        "fecha_referencia": "2026-12-14",
                    },
                    headers=_headers(revisor),
                )
                assert respuesta.status_code == 200, respuesta.text
                data = respuesta.json()
                assert data["modo"] == "enlace"
                assert data["abstencion"] is False
                assert llm.call_count == 0
                assert (
                    data["normalizacion"]["texto_entendido"]
                    == "dame el link de contacto de SUNAT"
                )
                assert data["normalizacion"]["cambio"] is True

                async with owner.connect() as conn:
                    fila = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT modo, respuesta->'normalizacion' AS normalizacion
                                    FROM consulta_ia
                                    WHERE modelo = 'fake-chat-enlace'
                                    """
                                )
                            )
                        )
                        .mappings()
                        .one()
                    )
                    assert fila["modo"] == "enlace"
                    assert fila["normalizacion"]["cambio"] is True
                    bitacora = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT despues->'normalizacion' AS normalizacion
                                    FROM bitacora
                                    WHERE accion = 'ia_consulta' AND entidad_id IN (
                                        SELECT id::text FROM consulta_ia
                                        WHERE modelo = 'fake-chat-enlace'
                                    )
                                    """
                                )
                            )
                        )
                        .mappings()
                        .one()
                    )
                    assert bitacora["normalizacion"]["confianza"] == "alta"
        finally:
            app.dependency_overrides.clear()
            await _limpiar(owner)
            await owner.dispose()
            await rag_engine.dispose()
            await app_engine.dispose()

    asyncio.run(run())
