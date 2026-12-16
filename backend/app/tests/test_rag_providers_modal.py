"""Pruebas del proveedor Modal: think, JSON y calentamiento sin red."""

import asyncio
import sys
import types

import httpx
import pytest

from app.api.rag import calentar_asistente
from app.rag.providers.base import (
    ProveedorContextoExcedidoError,
    SEMILLA_GENERACION,
    quitar_bloques_think,
)
from app.rag.providers.modal import ModalLLMProvider, _clasificar_error, _extraer_json
from app.rag.providers.ollama import OllamaLLMProvider


def test_ollama_clasifica_400_de_contexto_excedido() -> None:
    class Cliente:
        async def post(self, *_args, **_kwargs) -> httpx.Response:
            return httpx.Response(
                400,
                request=httpx.Request("POST", "http://localhost/api/chat"),
                json={
                    "error": (
                        "request (4445 tokens) exceeds the available context "
                        "size (4096 tokens)"
                    )
                },
            )

    proveedor = OllamaLLMProvider("http://localhost:11434", "modelo")
    with pytest.raises(ProveedorContextoExcedidoError):
        asyncio.run(proveedor._pedir(Cliente(), {}, "prueba"))


def test_modal_clasifica_error_remoto_de_contexto() -> None:
    error = _clasificar_error(
        RuntimeError("HTTP 400: exceeds the available context size")
    )

    assert isinstance(error, ProveedorContextoExcedidoError)


def test_quitar_bloques_think_y_extraer_json() -> None:
    texto = '<think>razonamiento {con ruido}</think>{"respuesta": "ok"}'
    assert quitar_bloques_think(texto) == '{"respuesta": "ok"}'
    assert _extraer_json(texto) == {"respuesta": "ok"}


def test_extraer_json_con_cerca_y_think() -> None:
    texto = '```json\n<thinking>duda</thinking>\n{"a": 1}\n```'
    assert _extraer_json(texto) == {"a": 1}


def test_ollama_descarta_think_antes_de_parsear() -> None:
    class Respuesta:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"message": {"content": '<think>x</think>{"a": 2}'}}

    class Cliente:
        async def post(self, *_args, **_kwargs) -> Respuesta:
            return Respuesta()

    proveedor = OllamaLLMProvider("http://localhost:11434", "modelo")
    resultado = asyncio.run(proveedor._pedir(Cliente(), {}, "prueba"))
    assert resultado == {"a": 2}


def test_calentar_hace_spawn_sin_esperar(monkeypatch) -> None:
    from app.rag.providers import modal as modal_provider

    modal_provider._ESTADO_CALENTAMIENTO["momento"] = 0.0
    llamadas: list[str] = []

    class Warmup:
        def spawn(self) -> None:
            llamadas.append("spawn")

    class Cliente:
        warmup = Warmup()

    fake_modal = types.SimpleNamespace(
        Cls=types.SimpleNamespace(from_name=lambda *_args: lambda: Cliente())
    )
    monkeypatch.setitem(sys.modules, "modal", fake_modal)

    proveedor = ModalLLMProvider("tax-con-fe", "Llm", "modelo")
    asyncio.run(proveedor._calentar())
    assert llamadas == ["spawn"]


def test_calentar_no_relanza_si_ya_esta_caliente(monkeypatch) -> None:
    """Un segundo /asistente/calentar no vuelve a lanzar el calentamiento."""
    from app.rag.providers import modal as modal_provider

    modal_provider._ESTADO_CALENTAMIENTO["momento"] = 0.0
    llamadas: list[str] = []

    class Warmup:
        def spawn(self) -> None:
            llamadas.append("spawn")

    class Cliente:
        warmup = Warmup()

    fake_modal = types.SimpleNamespace(
        Cls=types.SimpleNamespace(from_name=lambda *_args: lambda: Cliente())
    )
    monkeypatch.setitem(sys.modules, "modal", fake_modal)

    proveedor = ModalLLMProvider("tax-con-fe", "Llm", "modelo")
    asyncio.run(proveedor._calentar())
    asyncio.run(proveedor._calentar())
    assert llamadas == ["spawn"]


def test_chat_envia_semilla_fija(monkeypatch) -> None:
    """La redacción usa temperatura 0 y semilla fija (misma pregunta, misma salida)."""
    received: dict = {}

    class Chat:
        def remote(self, **kwargs):
            received.update(kwargs)
            return {"content": '{"respuesta": "ok"}'}

    class Cliente:
        def __init__(self) -> None:
            self.chat = Chat()

    cliente = Cliente()
    fake_modal = types.SimpleNamespace(
        Cls=types.SimpleNamespace(from_name=lambda *_args: lambda: cliente)
    )
    monkeypatch.setitem(sys.modules, "modal", fake_modal)

    proveedor = ModalLLMProvider("tax-con-fe", "Llm", "modelo")
    asyncio.run(proveedor.generate("sistema", "pregunta", {}))

    assert received["seed"] == SEMILLA_GENERACION


def test_calentar_no_falla_si_modal_no_responde(monkeypatch) -> None:
    def falla(*_args):
        raise RuntimeError("sin modal")

    fake_modal = types.SimpleNamespace(Cls=types.SimpleNamespace(from_name=falla))
    monkeypatch.setitem(sys.modules, "modal", fake_modal)

    proveedor = ModalLLMProvider("tax-con-fe", "Llm", "modelo")
    asyncio.run(proveedor._calentar())


def test_chat_error_inmediato_reintenta_una_vez_tras_dos_segundos(monkeypatch) -> None:
    class Chat:
        llamadas = 0

        def remote(self, **_kwargs):
            self.llamadas += 1
            if self.llamadas == 1:
                raise RuntimeError("contenedor reiniciándose")
            return {"content": '{"respuesta": "ok"}'}

    class Cliente:
        def __init__(self) -> None:
            self.chat = Chat()

    cliente = Cliente()
    fake_modal = types.SimpleNamespace(
        Cls=types.SimpleNamespace(from_name=lambda *_args: lambda: cliente)
    )
    monkeypatch.setitem(sys.modules, "modal", fake_modal)
    esperas: list[float] = []

    async def dormir(segundos: float) -> None:
        esperas.append(segundos)

    monkeypatch.setattr("app.rag.providers.modal.asyncio.sleep", dormir)
    proveedor = ModalLLMProvider("tax-con-fe", "Llm", "modelo")

    resultado = asyncio.run(proveedor.generate("sistema", "pregunta", {}))

    assert resultado == {"respuesta": "ok"}
    assert cliente.chat.llamadas == 2
    assert esperas == [2.0]


def test_endpoint_calentar_llama_al_proveedor() -> None:
    class Llm:
        llamadas = 0

        async def _calentar(self) -> None:
            self.llamadas += 1

    llm = Llm()
    proveedores = types.SimpleNamespace(llm=llm)
    resultado = asyncio.run(
        calentar_asistente(_user=object(), proveedores=proveedores)
    )
    assert resultado == {"ok": True, "estado": "calentando"}
    assert llm.llamadas == 1
