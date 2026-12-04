"""Ingesta local del corpus con el rol dueño; nunca con el rol de solo lectura."""

import argparse
import asyncio
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import REPO_ROOT, settings
from app.rag.ingest import ingestar_corpus
from app.rag.providers import crear_embedding_provider


async def main(ruta: Path) -> int:
    engine = create_async_engine(settings.database_url_owner)
    try:
        async with engine.connect() as conn:
            reporte = await ingestar_corpus(ruta, conn, crear_embedding_provider())
    finally:
        await engine.dispose()

    for detalle in reporte.detalles:
        print(f"[{detalle['estado']}] {detalle['archivo']}: {detalle['motivo']}")
    print(
        "Fuentes: "
        f"{reporte.fuentes_ingestadas} ingestadas, "
        f"{reporte.fuentes_omitidas} omitidas, "
        f"{reporte.fuentes_fallidas} fallidas."
    )
    print(
        "Chunks: "
        f"{reporte.chunks_ingestados} ingestados, "
        f"{reporte.chunks_omitidos} omitidos, "
        f"{reporte.chunks_fallidos} fallidos."
    )
    return 1 if reporte.fuentes_fallidas else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingesta idempotente del corpus.")
    parser.add_argument(
        "--ruta",
        type=Path,
        default=REPO_ROOT / "corpus",
        help="Carpeta raíz del corpus (por defecto: corpus).",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.ruta.resolve())))
