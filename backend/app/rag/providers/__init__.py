from app.core.config import settings
from app.rag.providers.base import (
    EMBEDDING_DIMENSIONES,
    EmbeddingProvider,
    LLMProvider,
    ProveedorNoDisponibleError,
)
from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
from app.rag.providers.ollama import OllamaEmbeddingProvider, OllamaLLMProvider

__all__ = [
    "EMBEDDING_DIMENSIONES",
    "EmbeddingProvider",
    "FakeEmbeddingProvider",
    "FakeLLMProvider",
    "LLMProvider",
    "ProveedorNoDisponibleError",
    "crear_embedding_provider",
    "crear_llm_provider",
]


def crear_llm_provider() -> LLMProvider:
    if settings.llm_provider == "ollama":
        return OllamaLLMProvider(
            settings.ollama_url,
            settings.llm_model,
            settings.ollama_timeout_seconds,
        )
    if settings.llm_provider == "fake":
        return FakeLLMProvider(model=settings.llm_model or "fake-llm")
    raise ValueError(f"LLM_PROVIDER no soportado: {settings.llm_provider}")


def crear_embedding_provider() -> EmbeddingProvider:
    if settings.embed_provider == "ollama":
        return OllamaEmbeddingProvider(
            settings.ollama_url,
            settings.embed_model,
            settings.ollama_timeout_seconds,
        )
    if settings.embed_provider == "fake":
        return FakeEmbeddingProvider(settings.embed_model or "fake-embeddings-768")
    raise ValueError(f"EMBED_PROVIDER no soportado: {settings.embed_provider}")
