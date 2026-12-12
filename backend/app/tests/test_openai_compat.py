"""Proveedor LLM compatible con OpenAI: JSON, reintento y errores controlados."""

from __future__ import annotations

import httpx
import pytest

from app.rag.providers.base import (
    ProveedorNoDisponibleError,
    ProveedorRespuestaInvalidaError,
    ProveedorTimeoutError,
)
from app.rag.providers.openai_compat import (
    OpenAICompatibleLLMProvider,
    extraer_json,
)


class _Respuesta:
    def __init__(
        self,
        status_code: int = 200,
        *,
        contenido: dict | None = None,
        texto: str = "",
    ) -> None:
        self.status_code = status_code
        self._contenido = contenido
        self.text = texto
        self.request = httpx.Request("POST", "https://example.test/v1/chat/completions")

    def json(self) -> dict:
        assert self._contenido is not None
        return self._contenido

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "error", request=self.request, response=self
            )


def _proveedor(**kwargs) -> OpenAICompatibleLLMProvider:
    valores = {
        "base_url": "https://llm.example/v1",
        "api_key": "token",
        "model": "chullpi-llm",
    }
    valores.update(kwargs)
    return OpenAICompatibleLLMProvider(**valores)


def _respuesta_chat(contenido: str) -> dict:
    return {"choices": [{"message": {"content": contenido}}]}


def test_extrae_json_con_cercas_y_texto_alrededor() -> None:
    assert extraer_json('{"a": 1}') == {"a": 1}
    assert extraer_json('```json\n{"a": 2}\n```') == {"a": 2}
    assert extraer_json('Aquí está:\n{"a": 3}\nFin') == {"a": 3}


def test_rechaza_json_invalido_o_no_objeto() -> None:
    with pytest.raises(ProveedorRespuestaInvalidaError):
        extraer_json("sin json")
    with pytest.raises(ProveedorRespuestaInvalidaError):
        extraer_json("[1, 2, 3]")


def test_exige_configuracion_minima() -> None:
    with pytest.raises(ValueError):
        _proveedor(base_url="")
    with pytest.raises(ValueError):
        _proveedor(api_key="")
    with pytest.raises(ValueError):
        _proveedor(model="")


@pytest.mark.asyncio
async def test_genera_json_y_arma_url_chat() -> None:
    proveedor = _proveedor()
    assert proveedor.chat_url == "https://llm.example/v1/chat/completions"

    payloads: list[dict] = []

    async def pedir(payload: dict) -> _Respuesta:
        payloads.append(payload)
        return _Respuesta(contenido=_respuesta_chat('{"respuesta": "ok"}'))

    proveedor._pedir = pedir  # type: ignore[method-assign]
    resultado = await proveedor.generate("sistema", "usuario", {})

    assert resultado == {"respuesta": "ok"}
    assert payloads[0]["model"] == "chullpi-llm"
    assert payloads[0]["response_format"] == {"type": "json_object"}
    assert payloads[0]["temperature"] == 0


@pytest.mark.asyncio
async def test_reintenta_sin_response_format_si_el_backend_lo_rechaza() -> None:
    proveedor = _proveedor()
    payloads: list[dict] = []

    async def pedir(payload: dict) -> _Respuesta:
        payloads.append(payload)
        if len(payloads) == 1:
            return _Respuesta(
                400,
                texto='{"error": "response_format no soportado"}',
            )
        return _Respuesta(contenido=_respuesta_chat('{"ok": true}'))

    proveedor._pedir = pedir  # type: ignore[method-assign]
    assert await proveedor.generate("s", "u", {}) == {"ok": True}
    assert len(payloads) == 2
    assert "response_format" not in payloads[1]


@pytest.mark.asyncio
async def test_timeout_se_traduce_a_error_controlado() -> None:
    proveedor = _proveedor(timeout_seconds=5)

    async def pedir(_payload: dict) -> _Respuesta:
        raise httpx.TimeoutException("agotado")

    proveedor._pedir = pedir  # type: ignore[method-assign]
    with pytest.raises(ProveedorTimeoutError):
        await proveedor.generate("s", "u", {})


@pytest.mark.asyncio
async def test_http_error_se_traduce_a_no_disponible() -> None:
    proveedor = _proveedor()

    async def pedir(_payload: dict) -> _Respuesta:
        return _Respuesta(503, texto="sin servicio")

    proveedor._pedir = pedir  # type: ignore[method-assign]
    with pytest.raises(ProveedorNoDisponibleError):
        await proveedor.generate("s", "u", {})


@pytest.mark.asyncio
async def test_contenido_vacio_es_respuesta_invalida() -> None:
    proveedor = _proveedor()

    async def pedir(_payload: dict) -> _Respuesta:
        return _Respuesta(contenido=_respuesta_chat("   "))

    proveedor._pedir = pedir  # type: ignore[method-assign]
    with pytest.raises(ProveedorRespuestaInvalidaError):
        await proveedor.generate("s", "u", {})
