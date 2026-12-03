"""Runner de cruces. Nivel 1 no corrige datos; no usa BD en reglas."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import async_session
from app.engine import rules as _rules  # noqa: F401 - registra las reglas al importar
from app.engine.base import AlertaDraft, CargaUsada, Comprobante, Contexto, PadronRow
from app.engine.loader import sync_reglas
from app.engine.registry import all_reglas

VERSION_MOTOR = "t3.3"

CARGA_TYPES = ("RCE_TXT", "RVIE_TXT", "CONTANET_XLSX")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def _set_context(session: AsyncSession, empresa_id: UUID) -> Any:
    return session.execute(text("SELECT set_config('app.empresa_ids', :ids, true)"), {"ids": str(empresa_id)})


async def _cargas_usadas(session: AsyncSession, empresa_id: UUID, anio_mes: str) -> list[CargaUsada]:
    result = await session.execute(
        text(
            """
            SELECT DISTINCT ON (tipo)
                id::text, tipo, sha256::text, storage_key, creado_en
            FROM carga
            WHERE empresa_id = :empresa_id
              AND anio_mes = :anio_mes
              AND estado = 'procesada'
              AND tipo = ANY(:tipos)
            ORDER BY tipo, creado_en DESC, id DESC
            """
        ),
        {"empresa_id": empresa_id, "anio_mes": anio_mes, "tipos": list(CARGA_TYPES)},
    )
    return [
        CargaUsada(
            id=row["id"],
            tipo=row["tipo"],
            sha256=row["sha256"],
            storage_key=row["storage_key"],
            creado_en=row["creado_en"],
        )
        for row in result.mappings().all()
    ]


async def _comprobantes(
    session: AsyncSession, empresa_id: UUID, anio_mes: str, carga_ids: list[str]
) -> list[Comprobante]:
    if not carga_ids:
        return []
    result = await session.execute(
        text(
            """
            SELECT
                id, empresa_id::text, anio_mes, origen, libro, tipo_cp, serie, numero,
                fecha_emision, ruc_contraparte, moneda, tipo_cambio, base_gravada,
                base_no_gravada, igv, isc, total, detraccion, carga_id::text,
                linea_origen, clave_cruce, COALESCE(extra, '{}'::jsonb) AS extra
            FROM comprobante
            WHERE empresa_id = :empresa_id
              AND anio_mes = :anio_mes
              AND carga_id = ANY(:carga_ids)
            ORDER BY id
            """
        ),
        {"empresa_id": empresa_id, "anio_mes": anio_mes, "carga_ids": carga_ids},
    )
    return [Comprobante.model_validate(row._mapping) for row in result.all()]


async def _padron_cargado(session: AsyncSession) -> bool:
    result = await session.execute(text("SELECT EXISTS (SELECT 1 FROM padron_sunat)"))
    return bool(result.scalar_one())


async def _padron_rows(session: AsyncSession, comprobantes: list[Comprobante]) -> dict[str, PadronRow]:
    """Carga solo los RUC usados por los comprobantes; el padrón es global."""
    rucs = sorted(
        {
            (comprobante.ruc_contraparte or "").strip()
            for comprobante in comprobantes
            if (comprobante.ruc_contraparte or "").strip()
        }
    )
    if not rucs:
        return {}
    result = await session.execute(
        text(
            """
            SELECT ruc, razon_social, estado, condicion, no_habido, ssco
            FROM padron_sunat
            WHERE ruc = ANY(:rucs)
            """
        ),
        {"rucs": rucs},
    )
    return {
        str(row["ruc"]).strip(): PadronRow.model_validate(row)
        for row in result.mappings().all()
    }


async def _upsert_alerta(session: AsyncSession, empresa_id: UUID, anio_mes: str, run_id: UUID, draft: AlertaDraft) -> None:
    await session.execute(
        text(
            """
            INSERT INTO alerta (
                empresa_id, anio_mes, regla_codigo, regla_version, severidad,
                estado, detalle, clave, run_id
            )
            VALUES (
                :empresa_id, :anio_mes, :regla_codigo, :regla_version, :severidad,
                'abierta', CAST(:detalle AS jsonb), :clave, :run_id
            )
            ON CONFLICT (empresa_id, anio_mes, regla_codigo, clave)
            DO UPDATE SET
                regla_version = EXCLUDED.regla_version,
                severidad = EXCLUDED.severidad,
                detalle = EXCLUDED.detalle,
                run_id = EXCLUDED.run_id,
                estado = 'abierta'
            WHERE alerta.estado IN ('abierta', 'obsoleta')
            """
        ),
        {
            "empresa_id": empresa_id,
            "anio_mes": anio_mes,
            "regla_codigo": draft.regla_codigo,
            "regla_version": draft.regla_version,
            "severidad": draft.severidad,
            "detalle": _json(draft.detalle),
            "clave": draft.clave,
            "run_id": run_id,
        },
    )


async def _obsolete(session: AsyncSession, empresa_id: UUID, anio_mes: str, generated_keys: set[tuple[str, str]], run_id: UUID) -> int:
    result = await session.execute(
        text(
            """
            SELECT id, regla_codigo, clave
            FROM alerta
            WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes AND estado = 'abierta'
            """
        ),
        {"empresa_id": empresa_id, "anio_mes": anio_mes},
    )
    count = 0
    for row in result.all():
        key = (row[1], row[2])
        if key not in generated_keys:
            await session.execute(
                text(
                    """
                    UPDATE alerta SET estado = 'obsoleta', run_id = :run_id
                    WHERE id = :id AND estado = 'abierta'
                    """
                ),
                {"id": row[0], "run_id": run_id},
            )
            count += 1
    return count


async def run_cruces(
    empresa_id: UUID | str,
    anio_mes: str,
    *,
    session: AsyncSession | None = None,
) -> dict[str, Any]:
    """Ejecuta reglas sobre cargas procesadas mas recientes; upsert idempotente."""
    empresa_uuid = UUID(str(empresa_id))
    run_id = uuid4()

    async def execute(session: AsyncSession) -> dict[str, Any]:
        await _set_context(session, empresa_uuid)
        await sync_reglas(session, all_reglas())
        reglas = all_reglas()

        cargas_usadas = await _cargas_usadas(session, empresa_uuid, anio_mes)
        carga_ids = [str(carga.id) for carga in cargas_usadas]
        comprobantes = await _comprobantes(session, empresa_uuid, anio_mes, carga_ids)
        padron_cargado = await _padron_cargado(session)
        padron = await _padron_rows(session, comprobantes) if padron_cargado else {}
        cargas_json = [carga.model_dump(mode="json") for carga in cargas_usadas]

        await session.execute(
            text(
                """
                INSERT INTO cruce_run (
                    id, empresa_id, anio_mes, estado, version_motor, cargas_usadas, resumen
                )
                VALUES (
                    :id, :empresa_id, :anio_mes, 'procesando', :version_motor,
                    CAST(:cargas_usadas AS jsonb), '{}'::jsonb
                )
                """
            ),
            {
                "id": run_id,
                "empresa_id": empresa_uuid,
                "anio_mes": anio_mes,
                "version_motor": VERSION_MOTOR,
                "cargas_usadas": _json(cargas_json),
            },
        )

        contexto = Contexto(
            empresa_id=empresa_uuid,
            anio_mes=anio_mes,
            comprobantes=comprobantes,
            cargas_usadas=cargas_usadas,
            padron_cargado=padron_cargado,
            padron=padron,
            tolerancia="0.01",
        )

        drafts: list[AlertaDraft] = []
        reglas_omitidas: list[dict[str, Any]] = []
        for regla in reglas:
            if getattr(regla, "requiere_padron", False) and not padron_cargado:
                reglas_omitidas.append(
                    {
                        "codigo": regla.codigo,
                        "version": regla.version,
                        "motivo": "padron_sunat vacia",
                    }
                )
                continue
            drafts.extend(regla.evaluar(contexto))

        generated_keys = {(draft.regla_codigo, draft.clave) for draft in drafts}
        for draft in drafts:
            await _upsert_alerta(session, empresa_uuid, anio_mes, run_id, draft)

        obsoletas = await _obsolete(session, empresa_uuid, anio_mes, generated_keys, run_id)
        resumen = {
            "empresa_id": str(empresa_uuid),
            "anio_mes": anio_mes,
            "comprobantes": len(comprobantes),
            "cargas_usadas": len(cargas_usadas),
            "reglas": len(reglas),
            "reglas_ejecutadas": len(reglas) - len(reglas_omitidas),
            "reglas_omitidas": reglas_omitidas,
            "alertas": len(drafts),
            "alertas_nuevas_o_actualizadas": len(generated_keys),
            "alertas_obsoletas": obsoletas,
            "padron_cargado": padron_cargado,
            "base_legal": None,
        }

        await session.execute(
            text(
                """
                UPDATE cruce_run
                SET estado = 'procesada', cargas_usadas = CAST(:cargas_usadas AS jsonb), resumen = CAST(:resumen AS jsonb)
                WHERE id = :id
                """
            ),
            {"id": run_id, "cargas_usadas": _json(cargas_json), "resumen": _json(resumen)},
        )

        await session.execute(
            text(
                """
                INSERT INTO bitacora (empresa_id, accion, entidad, entidad_id, antes, despues)
                VALUES (:empresa_id, 'cruce_run', 'cruce_run', :entidad_id, NULL, CAST(:despues AS jsonb))
                """
            ),
            {"empresa_id": empresa_uuid, "entidad_id": str(run_id), "despues": _json({"id": str(run_id), **resumen})},
        )

        return {
            "id": str(run_id),
            "empresa_id": str(empresa_uuid),
            "anio_mes": anio_mes,
            "estado": "procesada",
            "version_motor": VERSION_MOTOR,
            "cargas_usadas": cargas_json,
            "resumen": resumen,
        }

    if session is not None:
        return await execute(session)

    async with async_session() as session:
        async with session.begin():
            return await execute(session)
