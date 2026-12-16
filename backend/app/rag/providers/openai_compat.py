"""Proveedor LLM compatible con la API OpenAI (`/v1/chat/completions`).

Sirve para Gemini, Groq, Modal Endpoints y cualquier servidor que hable el
mismo protocolo. No usa SDK: solo httpx, igual que el proveedor de Ollama.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.rag.providers.base import (
    ProveedorNoDisponibleError,
    ProveedorRespuestaInvalidaError,
    ProveedorTimeoutError,
    SEMILLA_GENERACION,
)


def _quitar_cercas(texto: str) -> str:
    """Quita ```json ... ``` sin tocar el JSON interior."""
    limpio = texto.strip()
    cercas = re.match(r"^```(?:json)?\s*(.*?)\s*```$", limpio, re.S | re.I)
    return cercas.group(1).strip() if cercas else limpio


def extraer_json(texto: str) -> dict[str, Any]:
    """Extrae el primer objeto JSON de la respuesta del modelo."""
    limpio = _quitar_cercas(texto)
    inicio = limpio.find("{")
    fin = limpio.rfind("}")
    if inicio >= 0 and fin > inicio:
        limpio = limpio[inicio : fin + 1]
    try:
        valor = json.loads(limpio)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ProveedorRespuestaInvalidaError(
            "El proveedor OpenAI-compatible no devolvió un JSON válido."
        ) from exc
    if not isinstance(valor, dict):
        raise ProveedorRespuestaInvalidaError(
            "El proveedor OpenAI-compatible no devolvió un objeto JSON."
        )
    return valor


class OpenAICompatibleLLMProvider:
    """Generación JSON con cualquier endpoint OpenAI-compatible."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 120.0,
        max_tokens: int = 1024,
        json_mode: bool = True,
    ) -> None:
        if not base_url.strip():
            raise ValueError("LLM_BASE_URL debe estar configurado.")
        if not api_key.strip():
            raise ValueError("LLM_API_KEY debe estar configurado.")
        if not model.strip():
            raise ValueError("LLM_MODEL debe estar configurado.")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.timeout_seconds = timeout_seconds
        self.max_tokens = max(1, int(max_tokens))
        self.json_mode = json_mode
        # Se permite configurar la URL completa o solo la base `/v1`.
        self.chat_url = (
            self.base_url
            if self.base_url.endswith("/chat/completions")
            else f"{self.base_url}/chat/completions"
        )

    def _payload(self, system: str, user: str, con_json_mode: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "seed": SEMILLA_GENERACION,
            "max_tokens": self.max_tokens,
        }
        if con_json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    async def _pedir(self, payload: dict[str, Any]) -> httpx.Response:
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            return await client.post(self.chat_url, json=payload, headers=headers)

    async def generate(self, system: str, user: str, schema: dict) -> dict:
        inicio = time.perf_counter()
        try:
            response = await self._pedir(self._payload(system, user, self.json_mode))
            # Algunos proveedores rechazan `response_format`; se reintenta una
            # vez sin ese campo para no acoplar la demo a un solo backend.
            if response.status_code == 400 and self.json_mode:
                detalle = response.text.lower()
                if "response_format" in detalle or "json" in detalle:
                    response = await self._pedir(
                        self._payload(system, user, con_json_mode=False)
                    )
            response.raise_for_status()
            body = response.json()
        except httpx.TimeoutException as exc:
            raise ProveedorTimeoutError(
                f"El proveedor LLM agotó {self.timeout_seconds:g}s."
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            detalle = exc.response.text[:200]
            raise ProveedorNoDisponibleError(
                f"El proveedor LLM respondió HTTP {status}: {detalle}"
            ) from exc
        except httpx.ConnectError as exc:
            raise ProveedorNoDisponibleError(
                "No se pudo conectar con el proveedor LLM."
            ) from exc
        except httpx.HTTPError as exc:
            raise ProveedorNoDisponibleError(
                "El proveedor LLM no respondió correctamente."
            ) from exc
        except (ValueError, TypeError) as exc:
            raise ProveedorRespuestaInvalidaError(
                "El proveedor LLM devolvió una respuesta HTTP no JSON."
            ) from exc

        try:
            opciones = body["choices"]
            contenido = opciones[0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProveedorRespuestaInvalidaError(
                "El proveedor LLM no devolvió choices[0].message.content."
            ) from exc

        if isinstance(contenido, list):
            # Algunos backends devuelven partes; se concatenan las de texto.
            contenido = "".join(
                parte.get("text", "")
                for parte in contenido
                if isinstance(parte, dict)
            )
        if not isinstance(contenido, str) or not contenido.strip():
            raise ProveedorRespuestaInvalidaError(
                "El proveedor LLM devolvió contenido vacío."
            )

        resultado = extraer_json(contenido)
        # `perf_counter` se conserva para futuros diagnósticos; no se registra
        # el contenido de la consulta ni la respuesta.
        _ = time.perf_counter() - inicio
        return resultado
