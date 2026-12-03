"""T3.3b: golden completo con padrón de prueba y caso de padrón vacío."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.storage import LocalFileStorage
from app.engine.registry import all_reglas
from app.engine.ruc import ruc_valido
from app.engine.runner import run_cruces
from app.ingestion.contanet import ContanetImporter
from app.ingestion.registry import register_importer, unregister_importer
from app.ingestion.sire_rce import SIRE_RCEImporter
from app.workers import tasks
from app.workers.tasks import import_file
from scripts.cargar_padron import cargar_padron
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


def _esperadas(esperado: dict) -> set[tuple[str, str]]:
    """Las 9 discrepancias, sin filtrar reglas omitidas."""
    registradas = {regla.codigo for regla in all_reglas()}
    resultado: set[tuple[str, str]] = set()
    for discrepancia in esperado["discrepancias"]:
        codigo = CODIGO_POR_TIPO[discrepancia["tipo"]]
        assert codigo in registradas, f"regla no registrada: {codigo}"
        resultado.add((codigo, _clave_alerta(discrepancia)))
    return resultado


def _rucs_de_muestras(output: Path) -> list[str]:
    """RUC válidos presentes en los archivos generados."""
    rucs: set[str] = set()
    with (output / "compras_rce.txt").open("rb") as file:
        for row in SIRE_RCEImporter().parse(file):
            if row.ruc_contraparte:
                rucs.add(row.ruc_contraparte.strip())
    with (output / "compras_contanet.xlsx").open("rb") as file:
        for row in ContanetImporter().parse(file):
            if row.ruc_contraparte:
                rucs.add(row.ruc_contraparte.strip())
    return sorted(ruc for ruc in rucs if ruc_valido(ruc))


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


async def _limpiar_padron(owner, rucs: list[str]) -> None:
    if not rucs:
        return
    async with owner.begin() as conn:
        await conn.execute(
            text("DELETE FROM padron_sunat WHERE ruc = ANY(:rucs)"),
            {"rucs": rucs},
        )


def _padron_line(ruc: str, *, no_habido: bool) -> str:
    return f"{ruc}|PROVEEDOR PRUEBA {ruc}|ACTIVO|HABIDO|{int(no_habido)}|0"


def test_golden_cruces_contra_esperado_json(tmp_path: Path) -> None:
    async def run() -> None:
        await seed()
        output = tmp_path / "cruce"
        esperado = gen_muestras_cruce(output)

        storage = LocalFileStorage(tmp_path / "uploads")
        original_storage = tasks.get_storage
        # T3.3b no depende de T3.4: si existe el encolado, se neutraliza.
        original_enqueue_cruces = getattr(tasks, "enqueue_run_cruces", None)
        tasks.get_storage = lambda: storage

        async def fake_enqueue_cruces(empresa_id, anio_mes) -> None:
            # El golden no depende de Redis; el encolado se prueba en T3.4.
            _ = (empresa_id, anio_mes)

        if original_enqueue_cruces is not None:
            tasks.enqueue_run_cruces = fake_enqueue_cruces
        register_importer("RCE_TXT", SIRE_RCEImporter())
        register_importer("CONTANET_XLSX", ContanetImporter())

        owner = create_async_engine(settings.database_url_owner)
        carga_ids = [uuid4(), uuid4()]
        rucs_padron: list[str] = []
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

            # Padrón mínimo: todos los RUC usados en el período, solo el de la
            # discrepancia `ruc_no_habido` marcado como no habido.
            rucs_padron = _rucs_de_muestras(output)
            assert rucs_padron
            no_habido = next(
                discrepancia["clave"].split("|")[0]
                for discrepancia in esperado["discrepancias"]
                if discrepancia["tipo"] == "ruc_no_habido"
            )
            assert no_habido in rucs_padron

            await _limpiar_padron(owner, rucs_padron)
            archivo_padron = tmp_path / "padron_golden.txt"
            archivo_padron.write_text(
                "\n".join(
                    _padron_line(ruc, no_habido=ruc == no_habido)
                    for ruc in rucs_padron
                )
                + "\n",
                encoding="utf-8",
            )
            carga_padron = await cargar_padron(
                archivo_padron, actualizado_en=date(2026, 11, 30)
            )
            assert carga_padron["filas_cargadas"] == len(rucs_padron)
            assert carga_padron["errores"] == []

            resultado = await run_cruces(EMPRESA, ANIO_MES)
            assert resultado["resumen"]["padron_cargado"] is True
            assert resultado["resumen"]["reglas_omitidas"] == []

            esperadas = _esperadas(esperado)
            assert esperado["total_discrepancias"] == 9
            assert len(esperadas) == 9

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
        finally:
            await _limpiar(owner)
            await _limpiar_padron(owner, rucs_padron)
            unregister_importer("RCE_TXT")
            unregister_importer("CONTANET_XLSX")
            tasks.get_storage = original_storage
            if original_enqueue_cruces is not None:
                tasks.enqueue_run_cruces = original_enqueue_cruces
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_golden_padron_vacio_omite_ruc_no_habido() -> None:
    """Sin padrón, RUC_NO_HABIDO se declara en `reglas_omitidas`."""

    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        factory = async_sessionmaker(owner, expire_on_commit=False)
        try:
            await _limpiar(owner)

            # El borrado y el cruce se revierten: no se toca un padrón real.
            session = factory()
            await session.begin()
            try:
                await session.execute(text("DELETE FROM padron_sunat"))
                resultado = await run_cruces(EMPRESA, ANIO_MES, session=session)
                omitidas = {
                    item["codigo"]
                    for item in resultado["resumen"]["reglas_omitidas"]
                }
                assert resultado["resumen"]["padron_cargado"] is False
                assert "RUC_NO_HABIDO" in omitidas
            finally:
                await session.rollback()
                await session.close()
        finally:
            await _limpiar(owner)
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())
