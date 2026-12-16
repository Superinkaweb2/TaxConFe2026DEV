import asyncio
import json
import time
from typing import Any

import httpx

from app.rag.providers.base import (
    ProveedorContextoExcedidoError,
    ProveedorNoDisponibleError,
    ProveedorRespuestaInvalidaError,
    ProveedorTimeoutError,
    SEMILLA_GENERACION,
    quitar_bloques_think,
    validar_embeddings,
)


class _RegistroLlamadas:
    """Registro acotado de llamadas HTTP para diagnóstico y evaluación."""

    MAXIMO = 200

    def __init__(self) -> None:
        self.llamadas: list[dict[str, Any]] = []

    def agregar(
        self,
        *,
        fase: str,
        tipo: str,
        inicio: float,
        status: int | None = None,
        detalle: str | None = None,
    ) -> None:
        self.llamadas.append(
            {
                "fase": fase,
                "tipo": tipo,
                "segundos": round(time.perf_counter() - inicio, 3),
                "status": status,
                "detalle": detalle,
            }
        )
        if len(self.llamadas) > self.MAXIMO:
            del self.llamadas[: len(self.llamadas) - self.MAXIMO]


def _clasificar_http(status: int) -> str:
    return "http_4xx" if 400 <= status < 500 else "http_5xx"


class OllamaLLMProvider:
    """Generación JSON con Ollama; calienta el modelo y clasifica los errores."""

    def __init__(
        self,
        url: str,
        model: str,
        timeout_seconds: float = 120.0,
        keep_alive: str = "2m",
        think: bool = False,
        num_ctx: int = 4096,
    ) -> None:
        if not model:
            raise ValueError("LLM_MODEL debe estar configurado para usar Ollama.")
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.keep_alive = keep_alive
        self.think = think
        self.num_ctx = num_ctx
        self._semaforo = asyncio.Semaphore(1)
        self._calentado = False
        self._lock_calentamiento = asyncio.Lock()
        self.registro = _RegistroLlamadas()

    async def _pedir(
        self,
        client: httpx.AsyncClient,
        payload: dict[str, Any],
        fase: str,
        esperar_json: bool = True,
    ) -> dict[str, Any]:
        inicio = time.perf_counter()
        try:
            response = await client.post(f"{self.url}/api/chat", json=payload)
            response.raise_for_status()
            body = response.json()
            if not esperar_json:
                self.registro.agregar(fase=fase, tipo="ok", inicio=inicio)
                return body
            content = body["message"]["content"]
            if isinstance(content, str):
                resultado = json.loads(quitar_bloques_think(content))
            else:
                resultado = content
        except httpx.TimeoutException as exc:
            self.registro.agregar(
                fase=fase,
                tipo="timeout",
                inicio=inicio,
                detalle=f"{type(exc).__name__}: {exc}",
            )
            raise ProveedorTimeoutError(
                "Ollama agotó el tiempo de espera de la generación."
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            tipo = _clasificar_http(status)
            self.registro.agregar(
                fase=fase,
                tipo=tipo,
                inicio=inicio,
                status=status,
                detalle=f"HTTP {status}: {exc.response.text[:200]}",
            )
            mensaje = exc.response.text.lower()
            if status == 400 and "exceeds the available context size" in mensaje:
                raise ProveedorContextoExcedidoError(
                    "Ollama informó que el prompt excede el contexto disponible."
                ) from exc
            raise ProveedorNoDisponibleError(
                f"Ollama respondió HTTP {status}."
            ) from exc
        except httpx.ConnectError as exc:
            self.registro.agregar(
                fase=fase,
                tipo="conexion_rechazada",
                inicio=inicio,
                detalle=f"{type(exc).__name__}: {exc}",
            )
            raise ProveedorNoDisponibleError(
                "No se pudo conectar con Ollama; revisa que esté encendido."
            ) from exc
        except httpx.HTTPError as exc:
            self.registro.agregar(
                fase=fase,
                tipo="error_http",
                inicio=inicio,
                detalle=f"{type(exc).__name__}: {exc}",
            )
            raise ProveedorNoDisponibleError(
                "Ollama no respondió correctamente."
            ) from exc
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            self.registro.agregar(
                fase=fase,
                tipo="json_invalido",
                inicio=inicio,
                detalle=f"{type(exc).__name__}: {exc}",
            )
            raise ProveedorRespuestaInvalidaError(
                "Ollama no devolvió una generación JSON válida."
            ) from exc

        self.registro.agregar(fase=fase, tipo="ok", inicio=inicio)
        if not isinstance(resultado, dict):
            raise ProveedorRespuestaInvalidaError("Ollama no devolvió un objeto JSON.")
        return resultado

    async def _calentar(self) -> None:
        """Carga el modelo una sola vez, con keep_alive, antes de la primera consulta."""
        if self._calentado:
            return
        async with self._lock_calentamiento:
            if self._calentado:
                return
            payload = {
                "model": self.model,
                "messages": [{"role": "user", "content": "Responde solo: ok"}],
                "stream": False,
                "think": self.think,
                "keep_alive": self.keep_alive,
                "options": {
                    "temperature": 0,
                    "seed": SEMILLA_GENERACION,
                    "num_ctx": self.num_ctx,
                    "num_predict": 1,
                },
            }
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                await self._pedir(
                    client, payload, "calentamiento", esperar_json=False
                )
            self._calentado = True

    async def generate(self, system: str, user: str, schema: dict) -> dict:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "think": self.think,
            "format": schema,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": 0,
                "seed": SEMILLA_GENERACION,
                "num_ctx": self.num_ctx,
            },
        }
        async with self._semaforo:
            await self._calentar()
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                return await self._pedir(client, payload, "generacion")


class OllamaEmbeddingProvider:
    """Embeddings de Ollama en lotes de 16 textos."""

    def __init__(
        self,
        url: str,
        model: str,
        timeout_seconds: float = 120.0,
        keep_alive: str = "2m",
    ) -> None:
        if not model:
            raise ValueError("EMBED_MODEL debe estar configurado para usar Ollama.")
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.keep_alive = keep_alive
        self.registro = _RegistroLlamadas()

    async def embed(self, textos: list[str]) -> list[list[float]]:
        if not textos:
            return []
        vectores: list[list[float]] = []
        for inicio_lote in range(0, len(textos), 16):
            lote = textos[inicio_lote : inicio_lote + 16]
            inicio = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(
                        f"{self.url}/api/embed",
                        json={
                            "model": self.model,
                            "input": lote,
                            "keep_alive": self.keep_alive,
                            "options": {"num_ctx": 2048},
                        },
                    )
                    response.raise_for_status()
                    vectores.extend(response.json()["embeddings"])
            except httpx.TimeoutException as exc:
                self.registro.agregar(
                    fase="embeddings",
                    tipo="timeout",
                    inicio=inicio,
                    detalle=f"{type(exc).__name__}: {exc}",
                )
                raise ProveedorTimeoutError(
                    "Ollama agotó el tiempo de espera de los embeddings."
                ) from exc
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                self.registro.agregar(
                    fase="embeddings",
                    tipo=_clasificar_http(status),
                    inicio=inicio,
                    status=status,
                    detalle=f"HTTP {status}: {exc.response.text[:200]}",
                )
                raise ProveedorNoDisponibleError(
                    f"Ollama respondió HTTP {status} al calcular embeddings."
                ) from exc
            except httpx.ConnectError as exc:
                self.registro.agregar(
                    fase="embeddings",
                    tipo="conexion_rechazada",
                    inicio=inicio,
                    detalle=f"{type(exc).__name__}: {exc}",
                )
                raise ProveedorNoDisponibleError(
                    "No se pudo conectar con Ollama para calcular embeddings."
                ) from exc
            except httpx.HTTPError as exc:
                self.registro.agregar(
                    fase="embeddings",
                    tipo="error_http",
                    inicio=inicio,
                    detalle=f"{type(exc).__name__}: {exc}",
                )
                raise ProveedorNoDisponibleError(
                    "Ollama no respondió correctamente al calcular embeddings."
                ) from exc
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                self.registro.agregar(
                    fase="embeddings",
                    tipo="json_invalido",
                    inicio=inicio,
                    detalle=f"{type(exc).__name__}: {exc}",
                )
                raise ProveedorRespuestaInvalidaError(
                    "Ollama no devolvió embeddings válidos."
                ) from exc
            self.registro.agregar(fase="embeddings", tipo="ok", inicio=inicio)
        return validar_embeddings(vectores, len(textos))
