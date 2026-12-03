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

logger = logging.getLogger(__name__)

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


def _owner_dsn() -> str:
    url = settings.database_url_owner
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
    # app role no necesita bypass; se fija el tenant igual que en la API.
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
    error: BaseException | str,
) -> None:
    message = str(error)
    try:
        async with conn.transaction():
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


async def import_file(ctx: dict[str, Any], carga_id: UUID | str) -> None:
    """ARQ: `import_file(carga_id)`. Un archivo malo no tumba el worker."""
    carga_uuid = UUID(str(carga_id))
    conn: asyncpg.Connection | None = None

    try:
        conn = await asyncpg.connect(_owner_dsn())
        async with conn.transaction():
            carga = await conn.fetchrow(
                """
                SELECT id, empresa_id, anio_mes, tipo, storage_key, estado
                FROM carga
                WHERE id = $1
                """,
                carga_uuid,
            )
            if carga is None:
                raise ValueError(f"carga no encontrada: {carga_uuid}")

            empresa_id = UUID(str(carga["empresa_id"]))
            anio_mes = str(carga["anio_mes"]).strip()
            tipo = str(carga["tipo"])
            storage_key = str(carga["storage_key"])
            estado_actual = str(carga["estado"])
            origen_default = _origen_for_tipo(tipo)

            await _set_local_empresa_ids(conn, empresa_id)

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

            filas_ok = 0
            for start in range(0, len(records), COPY_BATCH_SIZE):
                batch = records[start : start + COPY_BATCH_SIZE]
                await conn.copy_records_to_table(
                    "comprobante",
                    records=batch,
                    columns=COMPROBANTE_COLUMNS,
                    schema_name="public",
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

        logger.info("carga %s procesada", carga_uuid)
    except Exception as exc:  # noqa: BLE001 - un archivo no debe tumbar ARQ
        logger.exception("error importando carga %s", carga_uuid)
        if conn is not None:
            await _mark_error(conn, carga_uuid, exc)
    finally:
        if conn is not None:
            await conn.close()
