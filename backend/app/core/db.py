from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    """Base declarativa de los modelos SQLAlchemy."""


# La API usa siempre el rol de aplicación (sin BYPASSRLS), nunca el dueño.
engine = create_async_engine(
    settings.database_url_app,
    pool_pre_ping=True,
)

async_session = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# El pipeline RAG y su auditoría usan exclusivamente el rol restringido.
rag_engine = create_async_engine(
    settings.database_url_rag,
    pool_pre_ping=True,
)
rag_session = async_sessionmaker(
    rag_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Entrega una sesión por request; el contexto RLS se fija antes de usarla."""
    async with async_session() as session:
        yield session
