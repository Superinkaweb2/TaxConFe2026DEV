"""Carga un padrón de PRUEBA (`padron_test_v0`) a `padron_sunat` con upsert.

NO es el formato oficial de SUNAT. Uso:
    python scripts/cargar_padron.py <archivo> [--actualizado-en AAAA-MM-DD]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

# Permite `python scripts/cargar_padron.py`.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.ingestion.padron import PadronRowData, parse_padron_file  # noqa: E402

UPSERT_PADRON = text(
    """
    INSERT INTO padron_sunat (
        ruc, razon_social, estado, condicion, no_habido, ssco, actualizado_en
    )
    VALUES (
        :ruc, :razon_social, :estado, :condicion, :no_habido, :ssco, :actualizado_en
    )
    ON CONFLICT (ruc)
    DO UPDATE SET
        razon_social = EXCLUDED.razon_social,
        estado = EXCLUDED.estado,
        condicion = EXCLUDED.condicion,
        no_habido = EXCLUDED.no_habido,
        ssco = EXCLUDED.ssco,
        actualizado_en = EXCLUDED.actualizado_en
    """
)


async def _upsert_rows(
    filas: list[PadronRowData], actualizado_en: date
) -> int:
    """Upsert con el rol dueño: el padrón es global, no tiene RLS por empresa."""
    engine = create_async_engine(settings.database_url_owner)
    try:
        async with engine.begin() as conn:
            for fila in filas:
                await conn.execute(
                    UPSERT_PADRON,
                    {
                        "ruc": fila.ruc,
                        "razon_social": fila.razon_social,
                        "estado": fila.estado,
                        "condicion": fila.condicion,
                        "no_habido": fila.no_habido,
                        "ssco": fila.ssco,
                        "actualizado_en": actualizado_en,
                    },
                )
    finally:
        await engine.dispose()
    return len(filas)


async def cargar_padron(
    archivo: str | Path, *, actualizado_en: date | None = None
) -> dict[str, Any]:
    """Parsea y hace upsert; devuelve un resumen con filas y errores."""
    path = Path(archivo)
    resultado = parse_padron_file(path)
    fecha = actualizado_en or date.today()
    cargadas = await _upsert_rows(resultado.filas, fecha)
    return {
        "archivo": str(path),
        "actualizado_en": fecha.isoformat(),
        "filas_cargadas": cargadas,
        "errores": [error.model_dump() for error in resultado.errores],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archivo", help="TXT de padrón de prueba separado por '|'")
    parser.add_argument(
        "--actualizado-en",
        dest="actualizado_en",
        default=None,
        help="Fecha ISO de actualización (por defecto hoy)",
    )
    args = parser.parse_args()
    fecha = date.fromisoformat(args.actualizado_en) if args.actualizado_en else None
    resumen = asyncio.run(cargar_padron(args.archivo, actualizado_en=fecha))
    print(json.dumps(resumen, ensure_ascii=False, indent=2))
    if resumen["errores"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
