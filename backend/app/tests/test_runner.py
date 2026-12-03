"""T3.1: runner con reglas de juguete, idempotencia y carga corregida."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import REGISTRY, register
from app.engine.runner import run_cruces
from scripts.seed import seed

EMPRESA = UUID("00000000-0000-4000-8000-000000000001")


class ToyEcho:
    codigo = "TOY_ECHO"
    version = 1
    descripcion = "Regla de juguete que devuelve total"
    severidad_default: Severidad = "ambar"

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        return [
            AlertaDraft(
                regla_codigo=self.codigo,
                regla_version=self.version,
                clave="echo",
                severidad=self.severidad_default,
                detalle={
                    "total": str(contexto.comprobantes[0].total),
                    "comprobante_id": contexto.comprobantes[0].id,
                    "cargas": [str(c.id) for c in contexto.cargas_usadas],
                },
            )
        ] if contexto.comprobantes else []


class ToyAlways:
    codigo = "TOY_ALWAYS"
    version = 1
    descripcion = "Regla de juguete siempre"
    severidad_default: Severidad = "verde"

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        return [AlertaDraft(regla_codigo=self.codigo, regla_version=self.version, clave="always", severidad="verde", detalle={})]


def test_runner_toy_idempotencia_carga_corregida_y_base_legal_null() -> None:
    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        saved_registry = dict(REGISTRY)
        try:
            REGISTRY.clear()
            register(ToyAlways())
            register(ToyEcho())

            carga1 = uuid4()
            carga2 = uuid4()
            comp1 = None
            comp2 = None

            async with owner.begin() as conn:
                await conn.execute(
                    text(
                        """
                        INSERT INTO carga (id,empresa_id,anio_mes,tipo,storage_key,sha256,estado,creado_en)
                        VALUES (:id,:emp,'202611','RCE_TXT','t1',:sha,'procesada','2026-12-01 10:00+00')
                        """
                    ),
                    {"id": carga1, "emp": EMPRESA, "sha": "1" * 64},
                )
                comp1 = (
                    await conn.execute(
                        text(
                            """
                            INSERT INTO comprobante (empresa_id,anio_mes,origen,libro,tipo_cp,carga_id,clave_cruce,total)
                            VALUES (:emp,'202611','RCE','C','01',:carga,'k','100.00')
                            RETURNING id
                            """
                        ),
                        {"emp": EMPRESA, "carga": carga1},
                    )
                ).scalar_one()

            first = await run_cruces(EMPRESA, "202611")
            assert first["cargas_usadas"][0]["id"] == str(carga1)
            assert first["resumen"]["padron_cargado"] is False

            # idempotencia
            await run_cruces(EMPRESA, "202611")
            async with owner.begin() as conn:
                assert (await conn.execute(text("SELECT count(*) FROM alerta WHERE empresa_id=:e AND anio_mes='202611' AND regla_codigo='TOY_ECHO'"), {"e": EMPRESA})).scalar_one() == 1
                assert (await conn.execute(text("SELECT base_legal FROM regla WHERE codigo='TOY_ECHO'"))).scalar_one() is None

                # carga corregida, mas reciente, mismo tipo
                await conn.execute(
                    text(
                        """
                        INSERT INTO carga (id,empresa_id,anio_mes,tipo,storage_key,sha256,estado,creado_en)
                        VALUES (:id,:emp,'202611','RCE_TXT','t2',:sha,'procesada','2026-12-02 10:00+00')
                        """
                    ),
                    {"id": carga2, "emp": EMPRESA, "sha": "2" * 64},
                )
                comp2 = (
                    await conn.execute(
                        text(
                            """
                            INSERT INTO comprobante (empresa_id,anio_mes,origen,libro,tipo_cp,carga_id,clave_cruce,total)
                            VALUES (:emp,'202611','RCE','C','01',:carga,'k','200.00')
                            RETURNING id
                            """
                        ),
                        {"emp": EMPRESA, "carga": carga2},
                    )
                ).scalar_one()

            corrected = await run_cruces(EMPRESA, "202611")
            assert corrected["cargas_usadas"][0]["id"] == str(carga2)
            assert len(corrected["cargas_usadas"]) == 1

            async with owner.begin() as conn:
                count = (await conn.execute(text("SELECT count(*) FROM alerta WHERE empresa_id=:e AND anio_mes='202611' AND regla_codigo='TOY_ECHO'"), {"e": EMPRESA})).scalar_one()
                total = (await conn.execute(text("SELECT detalle->>'total' FROM alerta WHERE empresa_id=:e AND anio_mes='202611' AND regla_codigo='TOY_ECHO'"), {"e": EMPRESA})).scalar_one()
                used = (await conn.execute(text("SELECT cargas_usadas::text FROM cruce_run WHERE id=:id"), {"id": corrected["id"]})).scalar_one()
                assert count == 1
                assert total == "200.00"
                assert str(carga2) in used
                assert str(carga1) not in used
                # bitacora cruce_run
                assert (await conn.execute(text("SELECT count(*) FROM bitacora WHERE accion='cruce_run' AND entidad_id=:id"), {"id": corrected["id"]})).scalar_one() == 1

                await conn.execute(text("DELETE FROM comprobante WHERE carga_id IN (:a,:b)"), {"a": carga1, "b": carga2})
                await conn.execute(text("DELETE FROM bitacora WHERE accion='cruce_run'"))
                await conn.execute(text("DELETE FROM alerta WHERE empresa_id=:e"), {"e": EMPRESA})
                await conn.execute(text("DELETE FROM cruce_run WHERE empresa_id=:e"), {"e": EMPRESA})
                await conn.execute(text("DELETE FROM carga WHERE id IN (:a,:b)"), {"a": carga1, "b": carga2})
                await conn.execute(text("DELETE FROM regla WHERE codigo IN ('TOY_ALWAYS','TOY_ECHO')"))
        finally:
            REGISTRY.clear(); REGISTRY.update(saved_registry)
            await owner.dispose()

    asyncio.run(run())
