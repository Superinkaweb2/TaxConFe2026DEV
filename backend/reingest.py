import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text
from app.core.config import settings

async def clear_corpus():
    engine = create_async_engine(settings.database_url_owner)
    async with engine.begin() as conn:
        # Delete chunks first (FK constraint)
        await conn.execute(text("DELETE FROM fuente_chunk"))
        await conn.execute(text("DELETE FROM fuente_normativa"))
        print("Corpus cleared.")
    await engine.dispose()

asyncio.run(clear_corpus())