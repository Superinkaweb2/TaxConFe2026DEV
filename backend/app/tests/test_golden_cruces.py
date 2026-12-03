"""T3.2: golden de cruces con archivos generados, parsers reales y run_cruces."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.storage import LocalFileStorage
from app.engine.registry import all_reglas
from app.engine.runner import run_cruces
from app.ingestion.contanet import ContanetImporter
from app.ingestion.registry import register_importer, unregister_importer
from app.ingestion.sire_rce import SIRE_RCEImporter
from app.workers import tasks
from app.workers.tasks import import_file
from scripts.gen_muestras_cruce import ANIO_MES, gen_muestras_cruce
from scripts.seed import seed

EMPRESA = UUID("00000000-0000-4000-8000-000000000001")

CODIGO_POR_TIPO = {
    "sire_sin_contanet": "CRUCE_SIRE_SIN_ERP",
    "contanet_sin_sire": "CRUCE_ERP_SIN_SIRE",
    "importe_distinto": "CRUCE_IMPORTE_DIFERENTE",
    "duplicada": "COMP_DUPLICADO",
    "ruc_no_habido": "RUC_NO_HABIDO",
    "ruc_invalido": "RUC_INVALIDO",
}


def _clave_alerta(discrepancia: dict) -> str:
    tipo = discrepancia["tipo"]
    if tipo == "duplicada":
        return f"{discrepancia['origen']}|{discrepancia['clave']}"
    if tipo in {"ruc_no_habido", "ruc_invalido"}:
        return discrepancia["clave"].split("|")[0]
    return discrepancia["clave"]


def _esperadas(esperado: dict, omitidas: set[str]) -> set[tuple[str, str]]:
    registradas = {regla.codigo for regla in all_reglas()}
    resultado: set[tuple[str, str]] = set()
    for discrepancia in esperado["discrepancias"]:
        codigo = CODIGO_POR_TIPO[discrepancia["tipo"]]
        if codigo in registradas and codigo not in omitidas:
            resultado.add((codigo, _clave_alerta(discrepancia)))
    return resultado


async def _importar(
    owner,
    storage: LocalFileStorage,
    *,
    tipo: str,
    ruta: Path,
    carga_id: UUID,
) -> None:
    contenido = ruta.read_bytes()
    key = f"{EMPRESA}/{ANIO_MES}/{carga_id}/{ruta.name}"
    storage.save(key, contenido)
    async with owner.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO carga (id, empresa_id, anio_mes, tipo, storage_key, sha256, estado)
                VALUES (:id, :empresa_id, :anio_mes, :tipo, :key, :sha256, 'pendiente')
                """
            ),
            {
                "id": carga_id,
                "empresa_id": EMPRESA,
                "anio_mes": ANIO_MES,
                "tipo": tipo,
                "key": key,
                "sha256": hashlib.sha256(contenido).hexdigest(),
            },
        )
    await import_file({}, EMPRESA, carga_id)


async def _limpiar(owner) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                """
                DELETE FROM bitacora
                WHERE accion='cruce_run'
                  AND entidad_id IN (
                      SELECT id::text FROM cruce_run
                      WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes
                  )
                """
            ),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text("DELETE FROM alerta WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes"),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text("DELETE FROM cruce_run WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes"),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text(
                """
                DELETE FROM comprobante
                WHERE carga_id IN (
                    SELECT id FROM carga
                    WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes
                )
                """
            ),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text("DELETE FROM carga WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes"),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )


def test_golden_cruces_contra_esperado_json(tmp_path: Path) -> None:
    async def run() -> None:
        await seed()
        output = tmp_path / "cruce"
        esperado = gen_muestras_cruce(output)

        storage = LocalFileStorage(tmp_path / "uploads")
        original_storage = tasks.get_storage
        tasks.get_storage = lambda: storage
        register_importer("RCE_TXT", SIRE_RCEImporter())
        register_importer("CONTANET_XLSX", ContanetImporter())

        owner = create_async_engine(settings.database_url_owner)
        carga_ids = [uuid4(), uuid4()]
        try:
            await _limpiar(owner)
            await _importar(
                owner,
                storage,
                tipo="RCE_TXT",
                ruta=output / "compras_rce.txt",
                carga_id=carga_ids[0],
            )
            await _importar(
                owner,
                storage,
                tipo="CONTANET_XLSX",
                ruta=output / "compras_contanet.xlsx",
                carga_id=carga_ids[1],
            )

            async with owner.begin() as conn:
                estados = (
                    await conn.execute(
                        text(
                            """
                            SELECT estado, filas_ok, filas_error
                            FROM carga WHERE id = ANY(:ids)
                            ORDER BY creado_en
                            """
                        ),
                        {"ids": carga_ids},
                    )
                ).mappings().all()
            assert [row["estado"] for row in estados] == ["procesada", "procesada"]
            assert [row["filas_error"] for row in estados] == [0, 0]

            resultado = await run_cruces(EMPRESA, ANIO_MES)
            omitidas = {
                item["codigo"] for item in resultado["resumen"].get("reglas_omitidas", [])
            }
            esperadas = _esperadas(esperado, omitidas)

            async with owner.begin() as conn:
                filas = (
                    await conn.execute(
                        text(
                            """
                            SELECT regla_codigo, clave
                            FROM alerta
                            WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes
                            """
                        ),
                        {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
                    )
                ).all()
            actuales = {(fila[0], fila[1]) for fila in filas}

            assert actuales == esperadas
            assert esperado["total_discrepancias"] == 9
        finally:
            await _limpiar(owner)
            unregister_importer("RCE_TXT")
            unregister_importer("CONTANET_XLSX")
            tasks.get_storage = original_storage
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())
