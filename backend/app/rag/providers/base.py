from typing import Protocol


EMBEDDING_DIMENSIONES = 768


class ProveedorNoDisponibleError(RuntimeError):
    """El proveedor configurado no respondió o devolvió una respuesta inutilizable."""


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
        raise ProveedorNoDisponibleError(
            "El proveedor de embeddings devolvió una cantidad distinta de vectores."
        )
    for vector in embeddings:
        if len(vector) != EMBEDDING_DIMENSIONES:
            raise ProveedorNoDisponibleError(
                "El proveedor de embeddings debe devolver vectores de 768 dimensiones."
            )
    return embeddings
