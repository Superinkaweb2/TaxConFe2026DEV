import asyncio
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import settings


async def _visible_periodos(
    engine: AsyncEngine,
    empresa_a: UUID,
    empresa_b: UUID,
    set_local_empresa_ids: str | None,
) -> list[str]:
    async with engine.connect() as conn:
        transaction = await conn.begin()
        try:
            if set_local_empresa_ids is not None:
                await conn.execute(
                    text(f"SET LOCAL app.empresa_ids = '{set_local_empresa_ids}'")
                )

            if set_local_empresa_ids is None:
                result = await conn.execute(
                    text("SELECT empresa_id::text FROM periodo")
                )
            else:
                result = await conn.execute(
                    text(
                        "SELECT empresa_id::text FROM periodo "
                        "WHERE empresa_id IN (:a, :b)"
                    ),
                    {"a": empresa_a, "b": empresa_b},
                )
            return list(result.scalars())
        finally:
            await transaction.rollback()


def test_chullpi_app_rls_aisla_empresas() -> None:
    async def run() -> None:
        owner_engine = create_async_engine(settings.database_url_owner)
        app_engine = create_async_engine(settings.database_url_app)

        empresa_a = uuid4()
        empresa_b = uuid4()
        ruc_a = empresa_a.hex[:11]
        ruc_b = empresa_b.hex[:11]

        try:
            async with owner_engine.begin() as conn:
                await conn.execute(
                    text(
                        """
                        INSERT INTO empresa (id, ruc, razon_social)
                        VALUES (:a, :ruc_a, 'Empresa A'), (:b, :ruc_b, 'Empresa B')
                        """
                    ),
                    {
                        "a": empresa_a,
                        "b": empresa_b,
                        "ruc_a": ruc_a,
                        "ruc_b": ruc_b,
                    },
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO periodo (empresa_id, anio_mes)
                        VALUES (:a, '202611'), (:b, '202611')
                        """
                    ),
                    {"a": empresa_a, "b": empresa_b},
                )

            async with app_engine.connect() as conn:
                current_user = (await conn.execute(text("SELECT current_user"))).scalar_one()
                assert current_user == "chullpi_app"
                assert not (
                    await conn.execute(
                        text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")
                    )
                ).scalar_one()
                assert (
                    await conn.execute(
                        text("SELECT has_table_privilege(current_user, 'bitacora', 'INSERT')")
                    )
                ).scalar_one()
                assert not (
                    await conn.execute(
                        text("SELECT has_table_privilege(current_user, 'bitacora', 'UPDATE')")
                    )
                ).scalar_one()
                assert not (
                    await conn.execute(
                        text("SELECT has_table_privilege(current_user, 'bitacora', 'DELETE')")
                    )
                ).scalar_one()

            sin_variable = await _visible_periodos(
                app_engine, empresa_a, empresa_b, None
            )
            con_empresa_a = await _visible_periodos(
                app_engine, empresa_a, empresa_b, str(empresa_a)
            )

            assert sin_variable == []
            assert con_empresa_a == [str(empresa_a)]
            assert str(empresa_b) not in con_empresa_a
        finally:
            await app_engine.dispose()
            async with owner_engine.begin() as conn:
                await conn.execute(
                    text(
                        "DELETE FROM periodo WHERE empresa_id IN (:a, :b)"
                    ),
                    {"a": empresa_a, "b": empresa_b},
                )
                await conn.execute(
                    text("DELETE FROM empresa WHERE id IN (:a, :b)"),
                    {"a": empresa_a, "b": empresa_b},
                )
            await owner_engine.dispose()

    asyncio.run(run())
