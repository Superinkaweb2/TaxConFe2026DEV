"""Proveedor LLM/embeddings via Modal (GPU remota, solo invocable dentro de Modal).

No expone endpoint público: usa llamadas `.remote()` autenticadas por Modal.
Se selecciona con LLM_PROVIDER=modal y/o EMBED_PROVIDER=modal.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from app.rag.providers.base import (
    ProveedorContextoExcedidoError,
    ProveedorNoDisponibleError,
    ProveedorRespuestaInvalidaError,
    ProveedorTimeoutError,
    SEMILLA_GENERACION,
    quitar_bloques_think,
    validar_embeddings,
)

# Estado de calentamiento del proceso de la API: evita relanzar el
# calentamiento cuando el contenedor GPU ya está caliente.
_ESTADO_CALENTAMIENTO: dict[str, float] = {"momento": 0.0, "activo": 0.0}
_VIGENCIA_CALENTAMIENTO_SEGUNDOS = 300.0


def _extraer_json(texto: str) -> dict[str, Any]:
    limpio = quitar_bloques_think(texto).strip()
    if limpio.startswith("```"):
        # Quita cercas ```json ... ``` si el modelo las incluyó.
        lineas = limpio.splitlines()
        if lineas and lineas[0].startswith("```"):
            lineas = lineas[1:]
        if lineas and lineas[-1].strip() == "```":
            lineas = lineas[:-1]
        limpio = "\n".join(lineas).strip()
    inicio = limpio.find("{")
    fin = limpio.rfind("}")
    if inicio >= 0 and fin > inicio:
        limpio = limpio[inicio : fin + 1]
    try:
        valor = json.loads(limpio)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ProveedorRespuestaInvalidaError(
            "El proveedor Modal no devolvió una generación JSON válida."
        ) from exc
    if not isinstance(valor, dict):
        raise ProveedorRespuestaInvalidaError("El proveedor Modal no devolvió un objeto JSON.")
    return valor


def _clasificar_error(
    exc: Exception,
) -> (
    ProveedorNoDisponibleError
    | ProveedorTimeoutError
    | ProveedorContextoExcedidoError
):
    nombre = type(exc).__name__.lower()
    mensaje = str(exc).lower()
    if "exceeds the available context size" in mensaje:
        return ProveedorContextoExcedidoError(
            "Ollama en Modal informó que el prompt excede el contexto disponible."
        )
    if "timeout" in nombre or "timeout" in mensaje or "timed out" in mensaje:
        return ProveedorTimeoutError("El proveedor Modal agotó el tiempo de espera.")
    return ProveedorNoDisponibleError(
        f"No se pudo obtener respuesta del proveedor Modal ({type(exc).__name__})."
    )


class ModalLLMProvider:
    """Generación JSON delegada a la clase Modal `Llm` (GPU)."""

    def __init__(
        self,
        app_name: str,
        class_name: str,
        model: str,
        *,
        think: bool = False,
        num_ctx: int = 4096,
        timeout_seconds: float = 120.0,
    ) -> None:
        self.app_name = app_name
        self.class_name = class_name
        self.model = model
        self.think = think
        self.num_ctx = num_ctx
        self.timeout_seconds = timeout_seconds
        self._llm = None

    def _cliente(self):
        if self._llm is None:
            try:
                import modal
            except Exception as exc:  # pragma: no cover - depende de entorno
                raise ProveedorNoDisponibleError(
                    "El SDK de Modal no está instalado en este entorno."
                ) from exc
            try:
                self._llm = modal.Cls.from_name(self.app_name, self.class_name)()
            except Exception as exc:
                raise ProveedorNoDisponibleError(
                    "No se pudo localizar la clase LLM en Modal."
                ) from exc
        return self._llm

    async def _calentar(self) -> None:
        """Lanza el calentamiento en Modal sin esperar la respuesta.

        Es idempotente: si ya se lanzó hace poco (el contenedor GPU está
        caliente), no vuelve a lanzar nada.
        """
        import time

        ahora = time.monotonic()
        if ahora - _ESTADO_CALENTAMIENTO["momento"] < _VIGENCIA_CALENTAMIENTO_SEGUNDOS:
            return
        try:
            cliente = self._cliente()
            await asyncio.to_thread(cliente.warmup.spawn)
            _ESTADO_CALENTAMIENTO["momento"] = time.monotonic()
            _ESTADO_CALENTAMIENTO["activo"] = ahora
        except Exception:
            # El calentamiento es best-effort: la consulta normal lo reintenta.
            return

    async def generate(self, system: str, user: str, schema: dict) -> dict:
        mensajes = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        for intento in range(2):
            try:
                cliente = self._cliente()
                resultado = await asyncio.to_thread(
                    cliente.chat.remote,
                    messages=mensajes,
                    schema=schema,
                    think=self.think,
                    num_ctx=self.num_ctx,
                    timeout_seconds=self.timeout_seconds,
                    seed=SEMILLA_GENERACION,
                )
                break
            except (
                ProveedorTimeoutError,
                ProveedorRespuestaInvalidaError,
                ProveedorContextoExcedidoError,
            ):
                raise
            except ProveedorNoDisponibleError:
                if intento == 1:
                    raise
            except Exception as exc:
                error = _clasificar_error(exc)
                if isinstance(
                    error,
                    (ProveedorTimeoutError, ProveedorContextoExcedidoError),
                ) or intento == 1:
                    raise error from exc
            # Un RemoteError inmediato puede coincidir con el reciclaje de un
            # contenedor. Solo un reintento; después el servicio usa extractivo.
            self._llm = None
            await asyncio.sleep(2.0)

        if not isinstance(resultado, dict):
            raise ProveedorRespuestaInvalidaError(
                "El proveedor Modal devolvió una respuesta inválida."
            )
        content = resultado.get("content", "")
        if not isinstance(content, str):
            raise ProveedorRespuestaInvalidaError(
                "El proveedor Modal devolvió contenido no textual."
            )
        return _extraer_json(content)


class ModalEmbeddingProvider:
    """Embeddings delegados a la clase Modal `Llm` (GPU)."""

    def __init__(
        self,
        app_name: str,
        class_name: str,
        model: str,
        *,
        timeout_seconds: float = 120.0,
    ) -> None:
        self.app_name = app_name
        self.class_name = class_name
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._llm = None

    def _cliente(self):
        if self._llm is None:
            try:
                import modal
            except Exception as exc:  # pragma: no cover - depende de entorno
                raise ProveedorNoDisponibleError(
                    "El SDK de Modal no está instalado en este entorno."
                ) from exc
            try:
                self._llm = modal.Cls.from_name(self.app_name, self.class_name)()
            except Exception as exc:
                raise ProveedorNoDisponibleError(
                    "No se pudo localizar la clase LLM en Modal."
                ) from exc
        return self._llm

    async def embed(self, textos: list[str]) -> list[list[float]]:
        if not textos:
            return []
        vectores: list[list[float]] = []
        for inicio in range(0, len(textos), 16):
            lote = textos[inicio : inicio + 16]
            try:
                cliente = self._cliente()
                resultado = await asyncio.to_thread(
                    cliente.embed.remote,
                    textos=lote,
                    timeout_seconds=self.timeout_seconds,
                )
            except (ProveedorNoDisponibleError, ProveedorTimeoutError, ProveedorRespuestaInvalidaError):
                raise
            except Exception as exc:
                raise _clasificar_error(exc) from exc
            if not isinstance(resultado, dict) or "embeddings" not in resultado:
                raise ProveedorRespuestaInvalidaError(
                    "El proveedor Modal no devolvió embeddings válidos."
                )
            lote_vectores = resultado["embeddings"]
            if not isinstance(lote_vectores, list):
                raise ProveedorRespuestaInvalidaError(
                    "El proveedor Modal no devolvió embeddings válidos."
                )
            vectores.extend(lote_vectores)
        return validar_embeddings(vectores, len(textos))
