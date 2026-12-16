"""Modos de consulta_ia: el CHECK debe aceptar todo modo que el código produce."""

from __future__ import annotations

import ast
import asyncio
import logging
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import app.rag as paquete_rag
from app.api.rag import get_rag_providers
from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.db import rag_engine
from app.main import app
from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
from app.rag.retrieve import Recuperacion
from app.rag.service import ProveedoresRAG
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = UUID("00000000-0000-4000-8000-000000000001")
MODOS_ESPERADOS = {
    "redactado",
    "extractivo",
    "abstencion",
    "enlace",
    "cronograma",
    "tipo_cambio",
}


def _modos_producidos_por_el_codigo() -> set[str]:
    """Recoge los modos literales que arma el RAG (dicts "modo": ... y defaults)."""
    modos: set[str] = set()
    raiz = Path(paquete_rag.__file__).resolve().parent
    for ruta in sorted(raiz.glob("*.py")):
        arbol = ast.parse(ruta.read_text(encoding="utf-8"))
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Dict):
                for clave, valor in zip(nodo.keys, nodo.values):
                    if (
                        isinstance(clave, ast.Constant)
                        and clave.value == "modo"
                        and isinstance(valor, ast.Constant)
                        and isinstance(valor.value, str)
                    ):
                        modos.add(valor.value)
            elif isinstance(nodo, ast.BoolOp):
                es_default_de_modo = any(
                    isinstance(valor, ast.Call)
                    and isinstance(valor.func, ast.Attribute)
                    and valor.func.attr == "get"
                    and valor.args
                    and isinstance(valor.args[0], ast.Constant)
                    and valor.args[0].value == "modo"
                    for valor in nodo.values
                )
                if es_default_de_modo:
                    for valor in nodo.values:
                        if isinstance(valor, ast.Constant) and isinstance(
                            valor.value, str
                        ):
                            modos.add(valor.value)
    return modos


def test_todos_los_modos_posibles_se_insertan_en_consulta_ia() -> None:
    modos = _modos_producidos_por_el_codigo()
    assert MODOS_ESPERADOS <= modos, f"Faltan modos conocidos: {MODOS_ESPERADOS - modos}"

    async def run() -> None:
        owner = create_async_engine(settings.database_url_owner)
        try:
            async with owner.connect() as conn:
                transaccion = await conn.begin()
                try:
                    for modo in sorted(modos):
                        await conn.execute(
                            text(
                                "INSERT INTO consulta_ia (modo) VALUES (:modo)"
                            ),
                            {"modo": modo},
                        )
                finally:
                    await transaccion.rollback()
        finally:
            await owner.dispose()

    asyncio.run(run())


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(
        "/auth/login",
        json={"email": email, "password": SEED_PASSWORD_DEFAULT},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _limpiar_modelo(owner, modelo: str) -> None:
    async with owner.begin() as conn:
        conv_ids = (
            await conn.execute(
                text(
                    """
                    SELECT DISTINCT conversacion_id::text
                    FROM consulta_ia
                    WHERE modelo = :modelo AND conversacion_id IS NOT NULL
                    """
                ),
                {"modelo": modelo},
            )
        ).scalars().all()
        consulta_ids = (
            await conn.execute(
                text("SELECT id::text FROM consulta_ia WHERE modelo = :modelo"),
                {"modelo": modelo},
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
            text("DELETE FROM consulta_ia WHERE modelo = :modelo"),
            {"modelo": modelo},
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


def test_chat_audita_modo_tipo_cambio(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await seed()
        modelo = "fake-chat-tipo-cambio"
        owner = create_async_engine(settings.database_url_owner)
        await _limpiar_modelo(owner, modelo)

        async def directa_tipo_cambio(*_args, **_kwargs):
            return Recuperacion(
                [],
                respuesta_directa={
                    "modo": "tipo_cambio",
                    "respuesta": "Tipo de cambio oficial publicado.",
                    "url": "https://www.sunat.gob.pe/tipoCambio",
                    "titulo": "Tipo de cambio SUNAT",
                    "cita_textual": "compra 2.90 venta 3.10",
                    "abstencion": False,
                    "motivo_abstencion": None,
                },
            )

        monkeypatch.setattr(
            "app.rag.service._resolver_directo_si_habilitado",
            directa_tipo_cambio,
        )
        llm = FakeLLMProvider(model=modelo)
        app.dependency_overrides[get_rag_providers] = lambda: ProveedoresRAG(
            llm, FakeEmbeddingProvider()
        )
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                token = await _login(client, "revisor@example.test")
                respuesta = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={
                        "pregunta": "dime el tipo de cambio de hoy segun sunat",
                        "fecha_referencia": "2026-12-16",
                    },
                    headers=_headers(token),
                )
                assert respuesta.status_code == 200, respuesta.text
                data = respuesta.json()
                assert data["modo"] == "tipo_cambio"
                assert data["conversacion_id"]
                assert data["consulta_ia_id"]

            async with owner.connect() as conn:
                modo_guardado = await conn.scalar(
                    text("SELECT modo FROM consulta_ia WHERE modelo = :modelo"),
                    {"modelo": modelo},
                )
            assert modo_guardado == "tipo_cambio"
        finally:
            app.dependency_overrides.clear()
            await _limpiar_modelo(owner, modelo)
            await owner.dispose()
            await rag_engine.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_chat_devuelve_respuesta_si_falla_auditoria(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def run() -> None:
        await seed()

        async def responder_fijo(*_args, **_kwargs):
            return {
                "respuesta": "Respuesta calculada antes de fallar la auditoría.",
                "citas": [],
                "conflicto": False,
                "abstencion": False,
                "motivo_abstencion": None,
                "modo": "redactado",
                "motivo_modo": None,
                "fragmentos_usados": [],
                "normalizacion": {
                    "texto_entendido": "consulta",
                    "mostrar_entendimiento": False,
                    "confianza": "alta",
                    "cambio": False,
                    "requiere_confirmacion": False,
                    "sugerencia": None,
                    "no_reconocidas": [],
                    "candidatas": [],
                },
            }

        async def auditoria_rota(*_args, **_kwargs):
            raise RuntimeError("fallo simulado al insertar consulta_ia")

        monkeypatch.setattr("app.api.rag.responder", responder_fijo)
        monkeypatch.setattr("app.api.rag._auditar_consulta", auditoria_rota)
        llm = FakeLLMProvider(model="fake-chat-auditoria")
        app.dependency_overrides[get_rag_providers] = lambda: ProveedoresRAG(
            llm, FakeEmbeddingProvider()
        )
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                token = await _login(client, "revisor@example.test")
                with caplog.at_level(logging.ERROR, logger="app.api.rag"):
                    respuesta = await client.post(
                        f"/empresas/{EMPRESA_A}/chat",
                        json={"pregunta": "consulta de prueba"},
                        headers=_headers(token),
                    )
            assert respuesta.status_code == 200, respuesta.text
            data = respuesta.json()
            assert data["respuesta"] == (
                "Respuesta calculada antes de fallar la auditoría."
            )
            assert "conversacion_id" not in data
            assert data.get("consulta_ia_id") is None
            assert "No se pudo guardar la consulta" in caplog.text
        finally:
            app.dependency_overrides.clear()
            await rag_engine.dispose()
            await app_engine.dispose()

    asyncio.run(run())
