"""Limpia los datos de demo de la empresa 01 en el período 202611.

Borra, con el rol DUEÑO y solo para esa empresa/período:
- alertas
- cruce_run
- comprobantes
- cargas

No toca otras empresas, no toca `padron_sunat` y no borra la bitácora
(append-only). Exige el flag `--si` para confirmar.

Uso:
    python scripts/demo_reset.py --si
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

# Permite `python backend/scripts/demo_reset.py` y `python scripts/...`.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine  # noqa: E402

from app.core.config import settings  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

EMPRESA_DEMO = UUID("00000000-0000-4000-8000-000000000001")
ANIO_MES = "202611"

# Orden seguro: alertas -> cruce_run; comprobantes -> cargas.
TABLAS_BORRADO = ("alerta", "cruce_run", "comprobante", "carga")


def _nombre_base() -> str:
    return make_url(settings.database_url_owner).database or ""


def _abortar_si_es_base_de_pruebas(nombre: str) -> None:
    if nombre == "chullpi_test" or nombre.endswith("_test"):
        raise SystemExit(
            "ABORTADO: demo_reset.py es solo para la base de desarrollo; "
            f"la base activa es {nombre!r}."
        )


async def _conteos(
    conn: AsyncConnection, *, empresa_id: UUID, anio_mes: str, otras: bool
) -> dict[str, int]:
    operador = "<>" if otras else "="
    resultado: dict[str, int] = {}
    for tabla in TABLAS_BORRADO:
        resultado[tabla] = int(
            (
                await conn.execute(
                    text(
                        f"SELECT count(*) FROM {tabla} "
                        f"WHERE empresa_id {operador} :empresa_id "
                        "AND anio_mes = :anio_mes"
                    ),
                    {"empresa_id": empresa_id, "anio_mes": anio_mes},
                )
            ).scalar_one()
        )
    return resultado


async def _contar_padron(conn: AsyncConnection) -> int:
    return int(
        (await conn.execute(text("SELECT count(*) FROM padron_sunat"))).scalar_one()
    )


async def _borrar(conn: AsyncConnection) -> dict[str, object]:
    params = {"empresa_id": EMPRESA_DEMO, "anio_mes": ANIO_MES}

    async with conn.begin_nested():
        antes = await _conteos(
            conn, empresa_id=EMPRESA_DEMO, anio_mes=ANIO_MES, otras=False
        )
        otras_antes = await _conteos(
            conn, empresa_id=EMPRESA_DEMO, anio_mes=ANIO_MES, otras=True
        )
        padron_antes = await _contar_padron(conn)

        borrados: dict[str, int] = {}
        for tabla in TABLAS_BORRADO:
            resultado = await conn.execute(
                text(
                    f"DELETE FROM {tabla} "
                    "WHERE empresa_id = :empresa_id AND anio_mes = :anio_mes"
                ),
                params,
            )
            borrados[tabla] = int(resultado.rowcount or 0)

        despues = await _conteos(
            conn, empresa_id=EMPRESA_DEMO, anio_mes=ANIO_MES, otras=False
        )
        otras_despues = await _conteos(
            conn, empresa_id=EMPRESA_DEMO, anio_mes=ANIO_MES, otras=True
        )
        padron_despues = await _contar_padron(conn)

        if any(despues.values()):
            raise RuntimeError(f"Quedaron filas del período tras el borrado: {despues}")
        if otras_antes != otras_despues:
            raise RuntimeError(
                "Se modificaron datos de otras empresas: "
                f"antes={otras_antes}, después={otras_despues}"
            )
        if padron_antes != padron_despues:
            raise RuntimeError(
                "demo_reset.py no debe tocar el padrón: "
                f"antes={padron_antes}, después={padron_despues}"
            )

    return {
        "antes": antes,
        "borrados": borrados,
        "despues": despues,
        "otras_antes": otras_antes,
        "otras_despues": otras_despues,
        "padron_antes": padron_antes,
        "padron_despues": padron_despues,
    }


async def _reset() -> None:
    nombre_base = _nombre_base()
    _abortar_si_es_base_de_pruebas(nombre_base)

    engine = create_async_engine(settings.database_url_owner)
    try:
        async with engine.begin() as conn:
            resumen = await _borrar(conn)
    finally:
        await engine.dispose()

    print(f"Base de datos: {nombre_base}")
    print(f"Empresa: {EMPRESA_DEMO} · período: {ANIO_MES}")
    print(
        "Antes: "
        + ", ".join(f"{tabla}={valor}" for tabla, valor in resumen["antes"].items())
    )
    print(
        "Borrados: "
        + ", ".join(f"{tabla}={valor}" for tabla, valor in resumen["borrados"].items())
    )
    print(
        "Después: "
        + ", ".join(f"{tabla}={valor}" for tabla, valor in resumen["despues"].items())
    )
    print(
        "Otras empresas en el período (sin cambios): "
        + ", ".join(
            f"{tabla}={valor}" for tabla, valor in resumen["otras_despues"].items()
        )
    )
    print(
        "Padrón (sin cambios): "
        f"{resumen['padron_antes']} -> {resumen['padron_despues']} filas"
    )
    print("Bitácora: se conserva (append-only).")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--si",
        action="store_true",
        help="Confirma el borrado de los datos de demo de la empresa 01.",
    )
    args = parser.parse_args()
    if not args.si:
        parser.error(
            "demo_reset.py borra datos: vuelve a ejecutarlo agregando --si "
            "para confirmar."
        )

    asyncio.run(_reset())


if __name__ == "__main__":
    main()
