import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings


def test_rol_rag_solo_lectura_e_insert_de_auditoria() -> None:
    async def run() -> None:
        owner = create_async_engine(settings.database_url_owner)
        rag = create_async_engine(settings.database_url_rag)
        sha256 = uuid4().hex * 2
        empresa_id = uuid4()
        fuente_id = None
        consulta_marca = f"Consulta ficticia de permisos {uuid4()}"
        bitacora_marca = uuid4().hex
        try:
            async with owner.begin() as conn:
                fuente_id = (
                    await conn.execute(
                        text(
                            """
                            INSERT INTO fuente_normativa (
                                nivel, tipo, titulo, numero, emisor,
                                fecha_publicacion, vigente_desde, url_oficial,
                                es_prueba, sha256
                            ) VALUES (
                                1, 'norma', '[PRUEBA] Fuente ficticia; no es norma real',
                                'PRUEBA-ROL', 'Emisor ficticio', '2026-01-01',
                                '2026-01-01', 'https://example.test/prueba', true, :sha256
                            ) RETURNING id
                            """
                        ),
                        {"sha256": sha256},
                    )
                ).scalar_one()

            async with rag.begin() as conn:
                assert (
                    await conn.execute(text("SELECT current_user"))
                ).scalar_one() == "chullpi_rag"
                await conn.execute(
                    text(f"SET LOCAL app.empresa_ids = '{empresa_id}'")
                )
                assert (
                    await conn.execute(
                        text("SELECT titulo FROM fuente_normativa WHERE id = :id"),
                        {"id": fuente_id},
                    )
                ).scalar_one().startswith("[PRUEBA]")
                assert (
                    await conn.execute(text("SELECT count(*) FROM fuente_chunk"))
                ).scalar_one() >= 0
                await conn.execute(
                    text(
                        """
                        INSERT INTO consulta_ia (empresa_id, pregunta, abstuvo)
                        VALUES (:empresa_id, :pregunta, true)
                        """
                    ),
                    {"empresa_id": empresa_id, "pregunta": consulta_marca},
                )

            async with rag.begin() as conn:
                await conn.execute(
                    text(f"SET LOCAL app.empresa_ids = '{empresa_id}'")
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO bitacora (empresa_id, accion, entidad, entidad_id)
                        VALUES (:empresa_id, 'ia_consulta', 'prueba_rol', :marca)
                        """
                    ),
                    {"empresa_id": empresa_id, "marca": bitacora_marca},
                )

            for sentencia in (
                "UPDATE alerta SET estado = estado WHERE false",
                "DELETE FROM alerta WHERE false",
                "UPDATE comprobante SET extra = extra WHERE false",
                "DELETE FROM comprobante WHERE false",
                "UPDATE fuente_chunk SET texto = texto WHERE false",
                "DELETE FROM fuente_chunk WHERE false",
                "UPDATE consulta_ia SET pregunta = pregunta WHERE false",
                "DELETE FROM consulta_ia WHERE false",
            ):
                with pytest.raises(DBAPIError) as error:
                    async with rag.begin() as conn:
                        await conn.execute(text(sentencia))
                assert "permission denied" in str(error.value).lower()

            async with rag.connect() as conn:
                privilegios = (
                    await conn.execute(
                        text(
                            """
                            SELECT rolcreatedb, rolcreaterole, rolbypassrls,
                                has_table_privilege(current_user, 'fuente_normativa', 'UPDATE'),
                                has_table_privilege(current_user, 'regla', 'INSERT'),
                                has_table_privilege(current_user, 'bitacora', 'INSERT'),
                                has_table_privilege(current_user, 'bitacora', 'UPDATE'),
                                has_table_privilege(current_user, 'consulta_ia', 'SELECT'),
                                has_table_privilege(current_user, 'consulta_ia', 'UPDATE'),
                                has_table_privilege(current_user, 'consulta_ia', 'DELETE'),
                                has_table_privilege(current_user, 'conversacion', 'SELECT'),
                                has_table_privilege(current_user, 'conversacion', 'INSERT'),
                                has_table_privilege(current_user, 'conversacion', 'DELETE')
                            FROM pg_roles WHERE rolname = current_user
                            """
                        )
                    )
                ).one()
                assert tuple(privilegios) == (
                    False,
                    False,
                    False,
                    False,
                    False,
                    True,
                    False,
                    True,
                    False,
                    False,
                    True,
                    True,
                    False,
                )
        finally:
            async with owner.begin() as conn:
                await conn.execute(
                    text("DELETE FROM consulta_ia WHERE pregunta = :pregunta"),
                    {"pregunta": consulta_marca},
                )
                await conn.execute(
                    text("DELETE FROM bitacora WHERE entidad_id = :marca"),
                    {"marca": bitacora_marca},
                )
                if fuente_id is not None:
                    await conn.execute(
                        text("DELETE FROM fuente_normativa WHERE id = :id"),
                        {"id": fuente_id},
                    )
            await rag.dispose()
            await owner.dispose()

    asyncio.run(run())
