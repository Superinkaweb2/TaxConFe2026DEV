import asyncio
import json

import httpx

from app.rag.providers.base import (
    ProveedorNoDisponibleError,
    validar_embeddings,
)


class OllamaLLMProvider:
    """Generación JSON con Ollama; una sola generación entra a la vez."""

    def __init__(self, url: str, model: str, timeout_seconds: float = 30.0) -> None:
        if not model:
            raise ValueError("LLM_MODEL debe estar configurado para usar Ollama.")
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._semaforo = asyncio.Semaphore(1)

    async def generate(self, system: str, user: str, schema: dict) -> dict:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "format": schema,
            "options": {"temperature": 0, "num_ctx": 4096},
        }
        async with self._semaforo:
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(f"{self.url}/api/chat", json=payload)
                    response.raise_for_status()
                    body = response.json()
                    content = body["message"]["content"]
                    resultado = json.loads(content) if isinstance(content, str) else content
            except (httpx.HTTPError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ProveedorNoDisponibleError(
                    "Ollama no respondió con una generación JSON válida."
                ) from exc
        if not isinstance(resultado, dict):
            raise ProveedorNoDisponibleError("Ollama no devolvió un objeto JSON.")
        return resultado


class OllamaEmbeddingProvider:
    """Embeddings de Ollama en lotes de 16 textos."""

    def __init__(self, url: str, model: str, timeout_seconds: float = 30.0) -> None:
        if not model:
            raise ValueError("EMBED_MODEL debe estar configurado para usar Ollama.")
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    async def embed(self, textos: list[str]) -> list[list[float]]:
        if not textos:
            return []
        vectores: list[list[float]] = []
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                for inicio in range(0, len(textos), 16):
                    lote = textos[inicio : inicio + 16]
                    response = await client.post(
                        f"{self.url}/api/embed",
                        json={"model": self.model, "input": lote},
                    )
                    response.raise_for_status()
                    vectores.extend(response.json()["embeddings"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise ProveedorNoDisponibleError(
                "Ollama no respondió con embeddings válidos."
            ) from exc
        return validar_embeddings(vectores, len(textos))
