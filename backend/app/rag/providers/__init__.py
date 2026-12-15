from app.core.config import settings
from app.rag.providers.base import (
    EMBEDDING_DIMENSIONES,
    EmbeddingProvider,
    LLMProvider,
    ProveedorContextoExcedidoError,
    ProveedorError,
    ProveedorNoDisponibleError,
    ProveedorRespuestaInvalidaError,
    ProveedorTimeoutError,
)
from app.rag.providers.fake import (
    FakeEmbeddingProvider,
    FakeLLMProvider,
    FakeLLMProviderGuion,
    cargar_guion,
)
from app.rag.providers.modal import ModalEmbeddingProvider, ModalLLMProvider
from app.rag.providers.ollama import OllamaEmbeddingProvider, OllamaLLMProvider
from app.rag.providers.openai_compat import OpenAICompatibleLLMProvider

__all__ = [
    "EMBEDDING_DIMENSIONES",
    "EmbeddingProvider",
    "FakeEmbeddingProvider",
    "FakeLLMProvider",
    "FakeLLMProviderGuion",
    "LLMProvider",
    "ProveedorContextoExcedidoError",
    "ProveedorError",
    "ProveedorNoDisponibleError",
    "ProveedorRespuestaInvalidaError",
    "ProveedorTimeoutError",
    "crear_embedding_provider",
    "crear_llm_provider",
]


def crear_llm_provider() -> LLMProvider:
    proveedor = settings.llm_provider.strip().lower()
    if proveedor == "ollama":
        return OllamaLLMProvider(
            settings.ollama_url,
            settings.llm_model,
            settings.ollama_timeout_seconds,
            settings.ollama_keep_alive,
            settings.llm_think,
            settings.llm_num_ctx,
        )
    if proveedor == "modal":
        return ModalLLMProvider(
            settings.modal_app_name,
            settings.modal_llm_class,
            settings.llm_model or "qwen3:4b-instruct-2507-q4_K_M",
            think=settings.llm_think,
            num_ctx=settings.llm_num_ctx,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if proveedor in {"openai", "openai_compatible", "gemini", "groq"}:
        base_url = settings.llm_base_url.strip()
        if not base_url and proveedor == "gemini":
            base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
        if not base_url and proveedor == "groq":
            base_url = "https://api.groq.com/openai/v1"
        return OpenAICompatibleLLMProvider(
            base_url,
            settings.llm_api_key,
            settings.llm_model,
            settings.llm_timeout_seconds,
            settings.llm_max_tokens,
            settings.llm_json_mode,
        )
    if proveedor == "fake":
        if settings.fake_llm_guion_file:
            return FakeLLMProviderGuion(
                cargar_guion(settings.fake_llm_guion_file),
                model=settings.llm_model or "fake-llm-guion",
                delay_seconds=settings.fake_llm_delay_seconds,
            )
        return FakeLLMProvider(model=settings.llm_model or "fake-llm")
    raise ValueError(f"LLM_PROVIDER no soportado: {settings.llm_provider}")


def crear_embedding_provider() -> EmbeddingProvider:
    if settings.embed_provider == "ollama":
        return OllamaEmbeddingProvider(
            settings.ollama_url,
            settings.embed_model,
            settings.ollama_timeout_seconds,
            settings.ollama_keep_alive,
        )
    if settings.embed_provider == "modal":
        return ModalEmbeddingProvider(
            settings.modal_app_name,
            settings.modal_llm_class,
            settings.embed_model or "nomic-embed-text",
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if settings.embed_provider == "fake":
        return FakeEmbeddingProvider(settings.embed_model or "fake-embeddings-768")
    raise ValueError(f"EMBED_PROVIDER no soportado: {settings.embed_provider}")
