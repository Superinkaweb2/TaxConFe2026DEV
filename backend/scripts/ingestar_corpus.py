"""Ingesta local del corpus con el rol dueño; nunca con el rol de solo lectura."""

import argparse
import asyncio
import time
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.core.config import REPO_ROOT, settings
from app.rag.ingest import ReporteIngesta, ingestar_corpus
from app.rag.providers import crear_embedding_provider
from app.rag.providers.base import EmbeddingProvider


async def borrar_corpus_oficial(conn: AsyncConnection) -> tuple[int, int]:
    """Borra solo fuentes oficiales y sus chunks; devuelve ambos recuentos.

    Las fuentes de prueba y la tabla consulta_ia no forman parte del borrado.
    """
    async with conn.begin():
        chunks = await conn.execute(
            text(
                "DELETE FROM fuente_chunk WHERE fuente_id IN "
                "(SELECT id FROM fuente_normativa WHERE es_prueba = FALSE)"
            )
        )
        fuentes = await conn.execute(
            text("DELETE FROM fuente_normativa WHERE es_prueba = FALSE")
        )
    return fuentes.rowcount or 0, chunks.rowcount or 0


def _recortar(texto: str, ancho: int) -> str:
    if len(texto) <= ancho:
        return texto
    return texto[: max(0, ancho - 1)] + "…"


def imprimir_resumen(
    reporte: ReporteIngesta,
    segundos: float,
    salida: Callable[[str], None],
) -> None:
    """Imprime una fila por fuente y los totales de la reingesta."""
    salida("")
    salida("Resumen de ingesta")
    salida(f"{'ESTADO':24} {'CHUNKS':>6}  {'FUENTE':42}  MOTIVO")
    salida("-" * 120)
    if not reporte.detalles:
        salida("Sin documentos para ingestar.")
    for detalle in reporte.detalles:
        estado = _recortar(detalle["estado"], 24)
        archivo = _recortar(Path(detalle["archivo"]).name, 42)
        salida(
            f"{estado:24} {detalle.get('chunks', '0'):>6}  "
            f"{archivo:42}  {detalle['motivo']}"
        )
    salida("")
    salida(f"Fuentes ingestadas: {reporte.fuentes_ingestadas}")
    salida(f"Chunks ingestados: {reporte.chunks_ingestados}")
    salida(
        f"Fuentes omitidas: {reporte.fuentes_omitidas} "
        f"(chunks omitidos: {reporte.chunks_omitidos})"
    )
    salida(
        f"Fuentes fallidas: {reporte.fuentes_fallidas} "
        f"(chunks fallidos: {reporte.chunks_fallidos})"
    )
    salida(f"Tiempo total: {segundos:.2f} s")


async def main(
    ruta: Path,
    reiniciar_oficial: bool = False,
    *,
    input_fn: Callable[[str], str] = input,
    salida: Callable[[str], None] = print,
    proveedor: EmbeddingProvider | None = None,
) -> int:
    ruta = ruta.resolve()
    if reiniciar_oficial:
        try:
            respuesta = input_fn(
                "Se borrarán de la base solo las fuentes y chunks con "
                f"es_prueba=false y luego se ingestará {ruta}. "
                "Escribe SI para continuar: "
            )
        except (EOFError, KeyboardInterrupt):
            respuesta = ""
        if respuesta.strip() != "SI":
            salida("Reingesta cancelada; no se borró ni se ingestó nada.")
            return 0

    inicio = time.perf_counter()
    engine = create_async_engine(settings.database_url_owner)
    try:
        async with engine.connect() as conn:
            if reiniciar_oficial:
                fuentes_borradas, chunks_borrados = await borrar_corpus_oficial(conn)
                salida(
                    f"Corpus oficial eliminado: {fuentes_borradas} fuentes, "
                    f"{chunks_borrados} chunks. Corpus de prueba y consulta_ia "
                    "conservados."
                )

            def progreso(
                numero: int, total: int, detalle: dict[str, str]
            ) -> None:
                salida(
                    f"[{numero}/{total}] {detalle['estado']}: "
                    f"{Path(detalle['archivo']).name}"
                )

            if proveedor is None:
                proveedor = crear_embedding_provider()
            reporte = await ingestar_corpus(
                ruta, conn, proveedor, progreso=progreso
            )
    finally:
        await engine.dispose()

    imprimir_resumen(reporte, time.perf_counter() - inicio, salida)
    return 1 if reporte.fuentes_fallidas else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingesta idempotente del corpus.")
    parser.add_argument(
        "--ruta",
        type=Path,
        default=REPO_ROOT / "corpus",
        help="Carpeta raíz del corpus (por defecto: corpus).",
    )
    parser.add_argument(
        "--reiniciar-oficial",
        action="store_true",
        help=(
            "Pide SI, borra solo las fuentes y chunks oficiales "
            "(es_prueba=false) y después ingesta --ruta."
        ),
    )
    args = parser.parse_args()
    raise SystemExit(
        asyncio.run(
            main(
                args.ruta.resolve(),
                reiniciar_oficial=args.reiniciar_oficial,
            )
        )
    )
