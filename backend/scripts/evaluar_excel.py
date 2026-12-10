"""Mide la recuperación de la batería del gerente, sin llamar a ningún LLM."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import REPO_ROOT, settings
from app.rag.providers import crear_embedding_provider
from app.rag.providers.base import EmbeddingProvider
from app.rag.retrieve import recuperar

CASOS_POR_DEFECTO = REPO_ROOT / "backend" / "app" / "tests" / "excel_gerente.yaml"
CORPUS_OFICIAL = REPO_ROOT / "corpus" / "oficial"


@dataclass
class ResultadoCaso:
    n: int
    fuente: str
    posicion: int | None = None
    motivo: str = ""
    recuperados: int = 0
    detalle: list[str] = field(default_factory=list)

    @property
    def acierto(self) -> bool:
        return self.posicion is not None


def _sha_archivo(fuente: str) -> str:
    return hashlib.sha256((CORPUS_OFICIAL / fuente).read_bytes()).hexdigest()


def _detalle_fragmentos(fragmentos: list[Any]) -> list[str]:
    return [
        (
            f"{fragmento.fragmento_id}: nivel={fragmento.nivel}, "
            f"score={fragmento.score:.6f}, fuente={fragmento.titulo}, "
            f"referencia={fragmento.referencia or '-'}"
        )
        for fragmento in fragmentos
    ]


async def evaluar_casos(
    casos: list[dict[str, Any]],
    engine: AsyncEngine,
    embedding_provider: EmbeddingProvider,
    fecha: date,
) -> list[ResultadoCaso]:
    """Ejecuta solo recuperación real y busca la fuente esperada por su UUID."""
    con_fuente = [caso for caso in casos if caso["fuente"] != "sin_fuente"]
    shas = sorted({_sha_archivo(caso["fuente"]) for caso in con_fuente})
    async with engine.connect() as conn:
        filas = (
            (
                await conn.execute(
                    text(
                        "SELECT id, sha256 FROM fuente_normativa "
                        "WHERE es_prueba = false AND sha256 = ANY(:shas)"
                    ),
                    {"shas": shas},
                )
            )
            .mappings()
            .all()
        )
    ids = {fila["sha256"]: fila["id"] for fila in filas}

    resultados: list[ResultadoCaso] = []
    for caso in casos:
        fuente = caso["fuente"]
        resultado = ResultadoCaso(n=int(caso["n"]), fuente=fuente)
        resultados.append(resultado)
        if fuente == "sin_fuente":
            resultado.motivo = "No hay una fuente ingestada para el enlace."
            continue
        esperado = ids.get(_sha_archivo(fuente))
        if esperado is None:
            resultado.motivo = "La fuente marcada ya no está ingestada en la base."
            continue
        try:
            recuperacion = await recuperar(
                engine, caso["pregunta"], fecha, embedding_provider
            )
        except Exception as exc:
            resultado.motivo = f"ERROR {type(exc).__name__}: {exc}"
            continue
        resultado.recuperados = len(recuperacion.fragmentos)
        resultado.detalle = _detalle_fragmentos(recuperacion.fragmentos)
        resultado.posicion = next(
            (
                indice
                for indice, fragmento in enumerate(recuperacion.fragmentos, 1)
                if fragmento.fuente_id == esperado
            ),
            None,
        )
        if not resultado.acierto:
            resultado.motivo = (
                recuperacion.motivo_abstencion
                or "La fuente esperada no está entre los fragmentos recuperados."
            )
    return resultados


def _recortar(texto: str, ancho: int) -> str:
    return texto if len(texto) <= ancho else texto[: ancho - 1] + "…"


def construir_informe(
    casos: list[dict[str, Any]], resultados: list[ResultadoCaso], fecha: date
) -> str:
    por_n = {caso["n"]: caso for caso in casos}
    con_fuente = [item for item in resultados if item.fuente != "sin_fuente"]
    aciertos = sum(item.acierto for item in con_fuente)
    porcentaje = 100 * aciertos / len(con_fuente) if con_fuente else 0.0
    lineas = [
        "Evaluación de recuperación del Excel del gerente (sin LLM)",
        f"Fecha de referencia: {fecha.isoformat()}",
        f"Filas: {len(casos)}; con fuente: {len(con_fuente)}; "
        f"sin fuente: {len(casos) - len(con_fuente)}",
        "",
        f"{'N':>3}  {'RESULTADO':12}  {'POS':>3}  {'FUENTE':65}  MOTIVO",
        "-" * 150,
    ]
    for item in resultados:
        if item.fuente == "sin_fuente":
            estado = "SIN FUENTE"
        else:
            estado = "ACIERTO" if item.acierto else "FALLO"
        lineas.append(
            f"{item.n:>3}  {estado:12}  {str(item.posicion or '-'):>3}  "
            f"{_recortar(item.fuente, 65):65}  {item.motivo}"
        )
    lineas.extend(
        [
            "",
            f"Aciertos: {aciertos}/{len(con_fuente)} = {porcentaje:.2f}%",
            f"Fallos con fuente: {len(con_fuente) - aciertos}",
            "",
            "## Fallos con fuente",
        ]
    )
    fallos = [item for item in con_fuente if not item.acierto]
    if not fallos:
        lineas.append("Ninguno.")
    for item in fallos:
        pregunta = por_n[item.n]["pregunta"]
        lineas.append(f"- n={item.n} | {pregunta}")
        lineas.append(f"  Fuente: {item.fuente}")
        lineas.append(f"  Motivo: {item.motivo}; recuperados={item.recuperados}")
        for detalle in item.detalle:
            lineas.append(f"  {detalle}")
    lineas.extend(["", "## Filas sin fuente"])
    for item in resultados:
        if item.fuente == "sin_fuente":
            lineas.append(f"- n={item.n} | {por_n[item.n]['enlace']}")
    return "\n".join(lineas) + "\n"


async def main(casos_path: Path, salida: Path, fecha: date) -> int:
    casos = yaml.safe_load(casos_path.read_text(encoding="utf-8"))
    if not isinstance(casos, list):
        raise ValueError("El YAML de casos debe contener una lista.")
    engine = create_async_engine(settings.database_url_rag)
    try:
        resultados = await evaluar_casos(
            casos, engine, crear_embedding_provider(), fecha
        )
    finally:
        await engine.dispose()
    informe = construir_informe(casos, resultados, fecha)
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(informe, encoding="utf-8")
    print(informe, end="")
    print(f"Informe guardado en: {salida}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--casos", type=Path, default=CASOS_POR_DEFECTO)
    parser.add_argument(
        "--salida", type=Path, default=REPO_ROOT / "logs" / "evaluar_excel.txt"
    )
    parser.add_argument("--fecha", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    raise SystemExit(
        asyncio.run(
            main(args.casos.resolve(), args.salida.resolve(), args.fecha)
        )
    )
