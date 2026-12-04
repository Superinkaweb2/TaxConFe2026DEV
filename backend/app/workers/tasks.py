"""Tarea ARQ import_file: parsea, normaliza e inserta comprobantes con COPY."""

from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import asyncpg
from pydantic import ValidationError

from app.core.config import settings
from app.core.storage import get_storage
from app.ingestion.models import NormalizedComprobante
from app.ingestion.registry import get_importer
from app.workers.queue import enqueue_run_cruces

logger = logging.getLogger(__name__)


async def run_cruces(ctx: dict[str, Any], empresa_id: UUID | str, anio_mes: str) -> None:
    """ARQ `run_cruces(empresa_id,anio_mes)`; pesado fuera de la API."""
    from app.engine.runner import run_cruces as run_cruces_engine

    try:
        await run_cruces_engine(empresa_id, anio_mes)
    except Exception:
        # Un job no debe tumbar el worker; el detalle queda en logs.
        logger.exception("error en run_cruces %s %s", empresa_id, anio_mes)

COPY_BATCH_SIZE = 1000

COMPROBANTE_COLUMNS = [
    "empresa_id",
    "anio_mes",
    "origen",
    "libro",
    "tipo_cp",
    "serie",
    "numero",
    "fecha_emision",
    "ruc_contraparte",
    "moneda",
    "tipo_cambio",
    "base_gravada",
    "base_no_gravada",
    "igv",
    "isc",
    "total",
    "detraccion",
    "carga_id",
    "linea_origen",
    "clave_cruce",
    "extra",
]


def _app_dsn() -> str:
    """Rol chullpi_app; nunca el dueño/superusuario ni BYPASSRLS."""
    url = settings.database_url_app
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://") :]
    if url.startswith("postgresql+asyncpg+ssl://"):
        return "postgresql+ssl://" + url[len("postgresql+asyncpg+ssl://") :]
    return url


def _origen_for_tipo(tipo: str) -> str:
    if tipo == "RCE_TXT":
        return "RCE"
    if tipo == "RVIE_TXT":
        return "RVIE"
    return "ERP"


def _json_extra(extra: dict[str, Any] | None) -> str:
    return json.dumps(extra or {}, ensure_ascii=False, default=str, separators=(",", ":"))


def _record(
    row: NormalizedComprobante,
    *,
    empresa_id: UUID,
    anio_mes: str,
    carga_id: UUID,
    origen_default: str,
) -> tuple[Any, ...]:
    return (
        empresa_id,
        row.anio_mes or anio_mes,
        row.origen or origen_default,
        row.libro,
        row.tipo_cp,
        row.serie,
        row.numero,
        row.fecha_emision,
        row.ruc_contraparte,
        row.moneda,
        row.tipo_cambio,
        row.base_gravada,
        row.base_no_gravada,
        row.igv,
        row.isc,
        row.total,
        row.detraccion,
        carga_id,
        row.linea_origen,
        row.clave_cruce,
        _json_extra(row.extra),
    )


async def _set_local_empresa_ids(conn: asyncpg.Connection, empresa_id: UUID) -> None:
    # `true` = local a la transaccion. Debe ir antes de CUALQUIER lectura.
    await conn.execute("SELECT set_config('app.empresa_ids', $1, true)", str(empresa_id))


async def _update_carga(
    conn: asyncpg.Connection,
    *,
    carga_id: UUID,
    estado: str,
    filas_ok: int,
    filas_error: int,
    errores: list[dict[str, Any]],
) -> None:
    await conn.execute(
        """
        UPDATE carga
        SET estado = $1,
            filas_ok = $2,
            filas_error = $3,
            errores = CAST($4 AS jsonb)
        WHERE id = $5
        """,
        estado,
        filas_ok,
        filas_error,
        json.dumps(errores, ensure_ascii=False, default=str, separators=(",", ":")),
        carga_id,
    )


async def _mark_error(
    conn: asyncpg.Connection,
    carga_id: UUID,
    empresa_id: UUID,
    error: BaseException | str,
) -> None:
    message = str(error)
    try:
        async with conn.transaction():
            # La transaccion anterior hizo rollback; app.empresa_ids es local.
            await _set_local_empresa_ids(conn, empresa_id)
            await _update_carga(
                conn,
                carga_id=carga_id,
                estado="error",
                filas_ok=0,
                filas_error=1,
                errores=[{"mensaje": message}],
            )
    except Exception:  # nunca dejar que un error tumbe el worker
        logger.exception("No se pudo marcar carga %s como error", carga_id)


async def _hay_rce_y_erp_procesadas(
    conn: asyncpg.Connection, empresa_id: UUID, anio_mes: str
) -> bool:
    """¿Hay carga RCE y carga ERP ya procesadas del período?

    Se consulta SIEMPRE en una transaccion nueva, despues del commit propio:
    si dos importaciones (RCE y ERP) terminan casi a la vez, la ultima en
    confirmar ve las dos cargas y es la que encola `run_cruces`.
    """
    async with conn.transaction():
        # `app.empresa_ids` es local a la transaccion: hay que fijarlo de nuevo.
        await _set_local_empresa_ids(conn, empresa_id)
        procesadas = await conn.fetchrow(
            """
            SELECT
                bool_or(tipo = 'RCE_TXT') AS rce,
                bool_or(tipo = 'CONTANET_XLSX') AS erp
            FROM carga
            WHERE empresa_id = $1
              AND anio_mes = $2
              AND estado = 'procesada'
            """,
            empresa_id,
            anio_mes,
        )
    return bool(procesadas and procesadas["rce"] and procesadas["erp"])


async def import_file(
    ctx: dict[str, Any],
    empresa_id: UUID | str,
    carga_id: UUID | str,
) -> None:
    """ARQ `import_file(empresa_id,carga_id)`; app role + RLS; no tumba worker."""
    carga_uuid = UUID(str(carga_id))
    empresa_uuid = UUID(str(empresa_id))
    conn: asyncpg.Connection | None = None

    try:
        conn = await asyncpg.connect(_app_dsn())
        async with conn.transaction():
            # CUALQUIER lectura debe venir despues de fijar app.empresa_ids.
            await _set_local_empresa_ids(conn, empresa_uuid)

            carga = await conn.fetchrow(
                """
                SELECT id, empresa_id, anio_mes, tipo, storage_key, estado
                FROM carga
                WHERE id = $1 AND empresa_id = $2
                """,
                carga_uuid,
                empresa_uuid,
            )
            if carga is None:
                raise ValueError(f"carga no encontrada: {carga_uuid}")

            empresa_id = empresa_uuid
            anio_mes = str(carga["anio_mes"]).strip()
            tipo = str(carga["tipo"])
            storage_key = str(carga["storage_key"])
            estado_actual = str(carga["estado"])
            origen_default = _origen_for_tipo(tipo)

            # Idempotencia: una carga procesada no se vuelve a insertar.
            if estado_actual == "procesada":
                logger.info("carga %s ya procesada; no-op", carga_uuid)
                return

            # No reentrada concurrente mientras otro worker está procesando.
            if estado_actual == "procesando":
                logger.info("carga %s ya procesando; no-op", carga_uuid)
                return

            # `pendiente`/`error`: eliminar restos antes de reinsertar, en la misma transacción.
            await conn.execute(
                "DELETE FROM comprobante WHERE carga_id = $1",
                carga_uuid,
            )

            await _update_carga(
                conn,
                carga_id=carga_uuid,
                estado="procesando",
                filas_ok=0,
                filas_error=0,
                errores=[],
            )

            importer = get_importer(tipo)
            storage = get_storage()
            with storage.open(storage_key) as file:
                parsed = importer.parse(file)

            raw_rows = list(parsed)
            parse_errors = [
                error.model_dump(mode="json") if hasattr(error, "model_dump") else dict(error)
                for error in getattr(parsed, "errores", [])
            ]

            valid_rows: list[NormalizedComprobante] = []
            errors: list[dict[str, Any]] = list(parse_errors)
            for index, raw in enumerate(raw_rows, start=1):
                try:
                    row = NormalizedComprobante.model_validate(raw)
                    # Valores de carga siempre vienen de la BD; la fila no puede cambiarlos.
                    row = row.model_copy(
                        update={
                            "empresa_id": empresa_id,
                            "anio_mes": row.anio_mes or anio_mes,
                            "carga_id": carga_uuid,
                            "origen": row.origen or origen_default,
                        }
                    )
                    valid_rows.append(row)
                except ValidationError as exc:
                    errors.append(
                        {"linea": index, "mensaje": exc.errors(include_url=False)}
                    )

            records = [
                _record(
                    row,
                    empresa_id=empresa_id,
                    anio_mes=anio_mes,
                    carga_id=carga_uuid,
                    origen_default=origen_default,
                )
                for row in valid_rows
            ]

            # PostgreSQL no permite COPY FROM directo sobre tablas con RLS.
            # COPY a temporal sin RLS + INSERT SELECT bajo `app.empresa_ids`;
            # el rol sigue siendo chullpi_app, no el dueño. Lotes COPY_BATCH_SIZE.
            stage_cols = ", ".join(COMPROBANTE_COLUMNS)
            await conn.execute(
                f"""
                CREATE TEMP TABLE IF NOT EXISTS _comprobante_stage (
                    empresa_id uuid NOT NULL,
                    anio_mes char(6) NOT NULL,
                    origen text NOT NULL,
                    libro char(1) NOT NULL,
                    tipo_cp char(2) NOT NULL,
                    serie text,
                    numero text,
                    fecha_emision date,
                    ruc_contraparte text,
                    moneda char(3),
                    tipo_cambio numeric(10,3),
                    base_gravada numeric(18,2),
                    base_no_gravada numeric(18,2),
                    igv numeric(18,2),
                    isc numeric(18,2),
                    total numeric(18,2),
                    detraccion numeric(18,2),
                    carga_id uuid NOT NULL,
                    linea_origen int,
                    clave_cruce text NOT NULL,
                    extra jsonb
                ) ON COMMIT DROP
                """
            )

            filas_ok = 0
            for start in range(0, len(records), COPY_BATCH_SIZE):
                batch = records[start : start + COPY_BATCH_SIZE]
                await conn.execute("TRUNCATE pg_temp._comprobante_stage")
                await conn.copy_records_to_table(
                    "_comprobante_stage",
                    records=batch,
                    columns=COMPROBANTE_COLUMNS,
                    schema_name="pg_temp",
                )
                await conn.execute(
                    f"""
                    INSERT INTO public.comprobante ({stage_cols})
                    SELECT {stage_cols} FROM pg_temp._comprobante_stage
                    """
                )
                filas_ok += len(batch)

            filas_error = len(raw_rows) - len(valid_rows) + len(parse_errors)

            await _update_carga(
                conn,
                carga_id=carga_uuid,
                estado="procesada",
                filas_ok=filas_ok,
                filas_error=filas_error,
                errores=errors,
            )

        # La revision "¿hay RCE y ERP procesadas?" va DESPUÉS del commit propio
        # y en una transaccion nueva: si RCE y ERP se importan en paralelo, la
        # ultima en confirmar ve las dos cargas.
        if await _hay_rce_y_erp_procesadas(conn, empresa_uuid, anio_mes):
            try:
                await enqueue_run_cruces(empresa_uuid, anio_mes)
            except Exception:  # Redis caído no debe marcar la carga como error
                logger.exception(
                    "no se pudo encolar run_cruces %s %s",
                    empresa_uuid,
                    anio_mes,
                )

        logger.info("carga %s procesada", carga_uuid)
    except Exception as exc:  # noqa: BLE001 - un archivo no debe tumbar ARQ
        logger.exception("error importando carga %s", carga_uuid)
        if conn is not None:
            await _mark_error(conn, carga_uuid, empresa_uuid, exc)
    finally:
        if conn is not None:
            await conn.close()
