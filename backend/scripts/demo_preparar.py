"""Prepara la demo sobre la base de DESARROLLO.

- Ejecuta el seed idempotente.
- Genera `muestras/cruce/compras_rce.txt`, `compras_contanet.xlsx` y
  `esperado.json` con el generador determinista existente.
- Genera `muestras/padron_demo.txt` en formato `padron_test_v0`: todos los RUC
  válidos del período como ACTIVO y el RUC de la discrepancia como no habido.
- NO carga el padrón: solo imprime el comando opcional para hacerlo.

Nunca debe ejecutarse contra `chullpi_test` ni contra una base cuyo nombre
termine en `_test`.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Permite `python backend/scripts/demo_preparar.py` y `python scripts/...`.
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.engine.ruc import ruc_valido  # noqa: E402
from app.ingestion.contanet import ContanetImporter  # noqa: E402
from app.ingestion.sire_rce import SIRE_RCEImporter  # noqa: E402
from scripts.gen_muestras_cruce import gen_muestras_cruce  # noqa: E402
from scripts.seed import seed  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SALIDA_CRUCE = REPO_ROOT / "muestras" / "cruce"
ARCHIVO_PADRON = REPO_ROOT / "muestras" / "padron_demo.txt"


def _nombre_base() -> str:
    return make_url(settings.database_url_owner).database or ""


def _abortar_si_es_base_de_pruebas(nombre: str) -> None:
    if nombre == "chullpi_test" or nombre.endswith("_test"):
        raise SystemExit(
            "ABORTADO: demo_preparar.py es solo para la base de desarrollo; "
            f"la base activa es {nombre!r}."
        )


def _rucs_validos_de_muestras() -> list[str]:
    """RUC de contraparte válidos presentes en el RCE y en Contanet."""
    rucs: set[str] = set()

    with (SALIDA_CRUCE / "compras_rce.txt").open("rb") as archivo:
        for fila in SIRE_RCEImporter().parse(archivo):
            if fila.ruc_contraparte:
                rucs.add(fila.ruc_contraparte.strip())

    with (SALIDA_CRUCE / "compras_contanet.xlsx").open("rb") as archivo:
        for fila in ContanetImporter().parse(archivo):
            if fila.ruc_contraparte:
                rucs.add(fila.ruc_contraparte.strip())

    return sorted(ruc for ruc in rucs if ruc_valido(ruc))


def _ruc_no_habido(esperado: dict) -> str:
    for discrepancia in esperado["discrepancias"]:
        if discrepancia["tipo"] == "ruc_no_habido":
            return discrepancia["clave"].split("|")[0]
    raise RuntimeError("El generador no produjo la discrepancia ruc_no_habido.")


def _escribir_padron(rucs: list[str], no_habido: str) -> int:
    """Escribe el TXT de padrón; devuelve el número de filas."""
    lineas: list[str] = []
    for ruc in rucs:
        marcado = ruc == no_habido
        condicion = "NO HABIDO" if marcado else "HABIDO"
        lineas.append(
            f"{ruc}|PROVEEDOR DEMO {ruc}|ACTIVO|{condicion}|"
            f"{1 if marcado else 0}|0"
        )
    ARCHIVO_PADRON.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return len(lineas)


async def _contar_padron() -> int:
    engine = create_async_engine(settings.database_url_owner)
    try:
        async with engine.connect() as conn:
            return int(
                (await conn.execute(text("SELECT count(*) FROM padron_sunat"))).scalar_one()
            )
    finally:
        await engine.dispose()


async def _preparar() -> None:
    nombre_base = _nombre_base()
    _abortar_si_es_base_de_pruebas(nombre_base)
    print(f"Base de datos de desarrollo: {nombre_base}")

    padron_antes = await _contar_padron()
    await seed()
    print("Seed ejecutado de forma idempotente.")

    esperado = gen_muestras_cruce(SALIDA_CRUCE)
    rucs = _rucs_validos_de_muestras()
    no_habido = _ruc_no_habido(esperado)
    if no_habido not in rucs:
        raise RuntimeError(
            f"El RUC no habido {no_habido} no aparece entre los RUC válidos."
        )

    filas_padron = _escribir_padron(rucs, no_habido)
    padron_despues = await _contar_padron()
    if padron_despues != padron_antes:
        raise RuntimeError(
            "demo_preparar.py no debe cargar el padrón: "
            f"antes={padron_antes}, después={padron_despues}"
        )

    print("\nArchivos de cruce generados:")
    print(f"  - {SALIDA_CRUCE / 'compras_rce.txt'}")
    print(f"  - {SALIDA_CRUCE / 'compras_contanet.xlsx'}")
    print(f"  - {SALIDA_CRUCE / 'esperado.json'}")
    print("\nPadrón demo generado (NO cargado):")
    print(f"  - {ARCHIVO_PADRON}")
    print(f"  - {filas_padron} RUC únicos ACTIVO; no habido: {no_habido}")
    print(f"  - filas en padron_sunat antes/después: {padron_antes}/{padron_despues}")
    print("\nPaso opcional para cargar el padrón (desde backend):")
    print(r"  python scripts\cargar_padron.py ..\muestras\padron_demo.txt")
    print(
        "\nSi no ejecutas ese paso, el cruce omitirá RUC_NO_HABIDO "
        "(escenario sin padrón)."
    )


def main() -> None:
    asyncio.run(_preparar())


if __name__ == "__main__":
    main()
