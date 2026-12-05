import asyncio
import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path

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


def _partes_prompt(user: str) -> tuple[str, list[dict]]:
    pregunta = user.split("PREGUNTA:\n", 1)[1].split("\n\nCONFLICTO", 1)[0].strip()
    marcador = "FRAGMENTOS (JSON):\n"
    resto = user.split(marcador, 1)[1]
    fragmentos, _ = json.JSONDecoder().raw_decode(resto)
    return pregunta, fragmentos


def _cita_textual(fragmento: dict) -> str:
    texto = str(fragmento.get("texto", "")).strip()
    return texto[:200]


class FakeLLMProviderGuion(FakeLLMProvider):
    """LLM falso para verificación manual de la UI.

    El guion es un JSON {fragmento_de_pregunta: tipo}. Los tipos disponibles son
    `redactado`, `conflicto`, `extractivo` y `abstencion`. Las respuestas se
    arman con los fragmentos que el servicio ya recuperó, sin inventar citas.
    """

    def __init__(
        self,
        guion: dict[str, str],
        model: str = "fake-llm-guion",
        delay_seconds: float = 0.0,
    ) -> None:
        super().__init__([], model=model)
        self.guion = guion
        self.delay_seconds = delay_seconds

    async def generate(self, system: str, user: str, schema: dict) -> dict:
        self.llamadas.append({"system": system, "user": user, "schema": schema})
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        pregunta, fragmentos = _partes_prompt(user)
        tipo = next(
            (
                valor
                for clave, valor in self.guion.items()
                if clave.lower() in pregunta.lower()
            ),
            None,
        )
        if tipo is None:
            raise AssertionError(
                "El guion del LLM falso no cubre la pregunta: " + pregunta
            )
        if tipo == "extractivo":
            return {
                "respuesta": "Texto que no debe mostrarse.",
                "citas": [
                    {
                        "fragmento_id": "F99",
                        "cita_textual": "Esta cita no existe en ningún fragmento recuperado.",
                    }
                ],
                "conflicto": False,
                "sin_evidencia": False,
            }
        if tipo == "abstencion":
            return {
                "respuesta": (
                    "No encontré evidencia suficiente en las fuentes citables "
                    "para responder esta consulta."
                ),
                "citas": [],
                "conflicto": False,
                "sin_evidencia": True,
            }
        if tipo == "conflicto":
            por_postura: dict[str, dict] = {}
            for fragmento in fragmentos:
                postura = fragmento.get("postura")
                if postura and postura not in por_postura:
                    por_postura[postura] = fragmento
            if len(por_postura) >= 2:
                primero, segundo = list(por_postura.values())[:2]
                return {
                    "respuesta": (
                        f"Nivel {primero['nivel']}: una postura se sustenta en "
                        f"[{primero['fragmento_id']}]. Nivel {segundo['nivel']}: "
                        f"la otra postura se sustenta en [{segundo['fragmento_id']}]. "
                        "No concluyo."
                    ),
                    "citas": [
                        {
                            "fragmento_id": primero["fragmento_id"],
                            "cita_textual": _cita_textual(primero),
                        },
                        {
                            "fragmento_id": segundo["fragmento_id"],
                            "cita_textual": _cita_textual(segundo),
                        },
                    ],
                    "conflicto": True,
                    "sin_evidencia": False,
                }
        fragmento = fragmentos[0]
        return {
            "respuesta": (
                "La respuesta consta en el fragmento citado "
                f"[{fragmento['fragmento_id']}]."
            ),
            "citas": [
                {
                    "fragmento_id": fragmento["fragmento_id"],
                    "cita_textual": _cita_textual(fragmento),
                }
            ],
            "conflicto": False,
            "sin_evidencia": False,
        }


def cargar_guion(ruta: str | Path) -> dict[str, str]:
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    if not isinstance(datos, dict) or not all(
        isinstance(clave, str) and isinstance(valor, str)
        for clave, valor in datos.items()
    ):
        raise ValueError("El guion del LLM falso debe ser un objeto JSON de texto.")
    return datos
