import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text
from app.core.config import settings

async def check_chunks():
    engine = create_async_engine(settings.database_url_owner)
    async with engine.connect() as conn:
        # Total chunks per source
        result = await conn.execute(text('''
            SELECT f.titulo, f.numero, COUNT(c.id) as chunks
            FROM fuente_normativa f
            LEFT JOIN fuente_chunk c ON c.fuente_id = f.id
            GROUP BY f.id, f.titulo, f.numero
            ORDER BY chunks DESC
        '''))
        print('Chunks por fuente:')
        for row in result:
            print(f'  {row.titulo[:60]}: {row.chunks} chunks')
        
        # Check 5 random chunks from Código Tributario
        print('\n5 chunks aleatorios del Código Tributario:')
        result = await conn.execute(text('''
            SELECT c.referencia, LEFT(c.texto, 200) as texto_preview, LENGTH(c.texto) as len
            FROM fuente_chunk c
            JOIN fuente_normativa f ON f.id = c.fuente_id
            WHERE f.sigla = 'CT'
            ORDER BY RANDOM()
            LIMIT 5
        '''))
        for row in result:
            print(f'  Ref: {row.referencia}')
            print(f'  Len: {row.len} chars')
            print(f'  Texto: {row.texto_preview}...')
            print()

        # Check chunks > 3000 or < 80 chars
        print('Chunks > 3000 chars:')
        result = await conn.execute(text('''
            SELECT f.titulo, c.referencia, LENGTH(c.texto) as len
            FROM fuente_chunk c
            JOIN fuente_normativa f ON f.id = c.fuente_id
            WHERE LENGTH(c.texto) > 3000
            ORDER BY len DESC
        '''))
        rows = list(result)
        if rows:
            for row in rows:
                print(f'  {row.titulo[:50]} - {row.referencia}: {row.len} chars')
        else:
            print('  (ninguno)')

        print('\nChunks < 80 chars:')
        result = await conn.execute(text('''
            SELECT f.titulo, c.referencia, LENGTH(c.texto) as len, LEFT(c.texto, 100) as texto
            FROM fuente_chunk c
            JOIN fuente_normativa f ON f.id = c.fuente_id
            WHERE LENGTH(c.texto) < 80
            ORDER BY len ASC
        '''))
        rows = list(result)
        if rows:
            for row in rows:
                print(f'  {row.titulo[:50]} - {row.referencia}: {row.len} chars - "{row.texto}"')
        else:
            print('  (ninguno)')

    await engine.dispose()

asyncio.run(check_chunks())