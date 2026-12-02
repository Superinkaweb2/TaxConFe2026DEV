import asyncio
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings


def test_comprobante_insert_cae_en_particion() -> None:
    async def run() -> None:
        engine = create_async_engine(settings.database_url_owner)
        try:
            async with engine.connect() as conn:
                transaction = await conn.begin()
                try:
                    partition_count = (
                        await conn.execute(
                            text(
                                "SELECT count(*) FROM pg_inherits "
                                "WHERE inhparent = 'comprobante'::regclass"
                            )
                        )
                    ).scalar_one()
                    assert partition_count == 16

                    empresa_id = uuid4()
                    carga_id = uuid4()
                    partition = (
                        await conn.execute(
                            text(
                                """
                                INSERT INTO comprobante (
                                    empresa_id, anio_mes, origen, libro,
                                    tipo_cp, carga_id, clave_cruce
                                )
                                VALUES (
                                    :empresa_id, '202611', 'ERP', 'C',
                                    '01', :carga_id, 'test-clave'
                                )
                                RETURNING tableoid::regclass::text
                                """
                            ),
                            {"empresa_id": empresa_id, "carga_id": carga_id},
                        )
                    ).scalar_one()

                    assert partition in {f"comprobante_p{i}" for i in range(16)}
                finally:
                    await transaction.rollback()
        finally:
            await engine.dispose()

    asyncio.run(run())
