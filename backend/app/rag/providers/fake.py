import hashlib
import math
import re
import unicodedata
from collections.abc import Iterable

from app.rag.providers.base import EMBEDDING_DIMENSIONES, validar_embeddings


def _normalizar(texto: str) -> str:
    sin_tildes = "".join(
        caracter
        for caracter in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(caracter) != "Mn"
    )
    return sin_tildes


class FakeEmbeddingProvider:
    """Vectores deterministas por palabras; no requiere ningún servicio externo."""

    def __init__(self, model: str = "fake-embeddings-768") -> None:
        self.model = model
        self.llamadas: list[list[str]] = []

    async def embed(self, textos: list[str]) -> list[list[float]]:
        self.llamadas.append(list(textos))
        vectores = [self._vector(texto) for texto in textos]
        return validar_embeddings(vectores, len(textos))

    @staticmethod
    def _vector(texto: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIMENSIONES
        palabras = re.findall(r"[a-z0-9]+", _normalizar(texto))
        for palabra in palabras:
            digest = hashlib.sha256(palabra.encode("utf-8")).digest()
            indice = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONES
            signo = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[indice] += signo
        norma = math.sqrt(sum(valor * valor for valor in vector))
        if norma:
            vector = [valor / norma for valor in vector]
        return vector


class FakeLLMProvider:
    """LLM programado para pruebas; registra todas las llamadas recibidas."""

    def __init__(
        self,
        responses: Iterable[dict | Exception] = (),
        model: str = "fake-llm",
    ) -> None:
        self._responses = list(responses)
        self.model = model
        self.llamadas: list[dict] = []

    @property
    def call_count(self) -> int:
        return len(self.llamadas)

    async def generate(self, system: str, user: str, schema: dict) -> dict:
        self.llamadas.append({"system": system, "user": user, "schema": schema})
        if not self._responses:
            raise AssertionError("El LLM falso no tiene una respuesta programada.")
        respuesta = self._responses.pop(0)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta
