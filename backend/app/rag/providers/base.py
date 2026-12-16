import re
from typing import Protocol


EMBEDDING_DIMENSIONES = 768
# Semilla fija de generación: con temperatura 0, la misma pregunta produce la
# misma redacción (salvo que el motor no soporte semillas).
SEMILLA_GENERACION = 42

_PATRON_THINK = re.compile(
    r"<think(?:ing)?\b[^>]*>.*?</think(?:ing)?\s*>",
    re.IGNORECASE | re.DOTALL,
)


def quitar_bloques_think(texto: str) -> str:
    """Elimina bloques de razonamiento que algunos modelos añaden al contenido."""
    return _PATRON_THINK.sub("", texto)


class ProveedorError(RuntimeError):
    """Error controlado de un proveedor externo."""

    tipo_error = "error_proveedor"


class ProveedorNoDisponibleError(ProveedorError):
    """No se pudo conectar o el servidor respondió con un error."""

    tipo_error = "no_disponible"


class ProveedorTimeoutError(ProveedorError):
    """El proveedor agotó el tiempo configurado para responder."""

    tipo_error = "timeout"


class ProveedorRespuestaInvalidaError(ProveedorError):
    """El proveedor respondió, pero no con el JSON utilizable esperado."""

    tipo_error = "respuesta_invalida"


class ProveedorContextoExcedidoError(ProveedorError):
    """El prompt no cabe en la ventana de contexto configurada."""

    tipo_error = "contexto_excedido"


class LLMProvider(Protocol):
    model: str

    async def generate(self, system: str, user: str, schema: dict) -> dict:
        """Genera un objeto JSON que sigue el esquema recibido."""
        ...


class EmbeddingProvider(Protocol):
    model: str

    async def embed(self, textos: list[str]) -> list[list[float]]:
        """Devuelve un vector de 768 dimensiones por cada texto."""
        ...


def validar_embeddings(
    embeddings: list[list[float]], cantidad_esperada: int
) -> list[list[float]]:
    if len(embeddings) != cantidad_esperada:
        raise ProveedorRespuestaInvalidaError(
            "El proveedor de embeddings devolvió una cantidad distinta de vectores."
        )
    for vector in embeddings:
        if len(vector) != EMBEDDING_DIMENSIONES:
            raise ProveedorRespuestaInvalidaError(
                "El proveedor de embeddings debe devolver vectores de 768 dimensiones."
            )
    return embeddings
