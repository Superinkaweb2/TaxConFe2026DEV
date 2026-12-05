from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import REPO_ROOT, settings
from app.rag.ingest import ingestar_corpus
from app.rag.providers.fake import FakeEmbeddingProvider


async def asegurar_corpus_prueba() -> None:
    """Ingesta el corpus ficticio con el rol dueño; es idempotente entre tests."""
    engine = create_async_engine(settings.database_url_owner)
    try:
        async with engine.connect() as conn:
            reporte = await ingestar_corpus(
                REPO_ROOT / "corpus" / "prueba", conn, FakeEmbeddingProvider()
            )
        assert reporte.fuentes_fallidas == 0, reporte.detalles
        assert (
            reporte.fuentes_ingestadas + reporte.fuentes_omitidas == 6
        ), reporte.detalles
    finally:
        await engine.dispose()


def engine_rag() -> AsyncEngine:
    return create_async_engine(settings.database_url_rag)
