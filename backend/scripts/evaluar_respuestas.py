"""Ejecuta el pipeline RAG completo sobre una muestra del Excel del gerente.

No juzga las respuestas: deja pregunta, respuesta esperada, respuesta generada,
modo, citas y tiempo para la revisión humana.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import REPO_ROOT, settings
from app.rag.providers import crear_embedding_provider, crear_llm_provider
from app.rag.retrieve import NIVEL_ETIQUETAS
from app.rag.service import ProveedoresRAG, responder

CASOS_POR_DEFECTO = REPO_ROOT / "backend" / "app" / "tests" / "excel_gerente.yaml"
SALIDA_POR_DEFECTO = REPO_ROOT / "logs" / "respuestas_t52.txt"

# Filas con fuente repartidas por los distintos bloques del Excel.
FILAS_POR_DEFECTO = (4, 17, 25, 32, 45, 54, 68, 75, 84, 93)

MODO_ETIQUETA = {
    "redactado": "redactado",
    "extractivo": "extractivo",
    "abstencion": "abstención",
}

MAX_CARACTERES_CITA = 300


def _recortar(texto: str | None, ancho: int) -> str:
    if not texto:
        return "-"
    texto = " ".join(texto.split())
    return texto if len(texto) <= ancho else texto[: ancho - 1] + "…"


def seleccionar_casos(
    casos: list[dict[str, Any]], filas: list[int]
) -> list[dict[str, Any]]:
    por_numero = {int(caso["n"]): caso for caso in casos}
    faltantes = [numero for numero in filas if numero not in por_numero]
    if faltantes:
        raise SystemExit(
            "No existen en el YAML las filas: "
            + ", ".join(str(numero) for numero in faltantes)
        )
    return [por_numero[numero] for numero in filas]


def _lineas_citas(citas: list[dict[str, Any]]) -> list[str]:
    if not citas:
        return ["  (sin citas)"]
    lineas: list[str] = []
    for indice, cita in enumerate(citas, 1):
        nivel = cita.get("nivel_etiqueta") or NIVEL_ETIQUETAS.get(
            int(cita.get("nivel", 0)), cita.get("nivel")
        )
        lineas.append(
            f"  [{indice}] {cita.get('titulo') or 'Sin título'} — "
            f"{cita.get('referencia') or 'sin referencia'} (nivel {nivel})"
        )
        if cita.get("url_oficial"):
            lineas.append(f"      {cita['url_oficial']}")
        lineas.append(
            f"      Cita: «{_recortar(cita.get('cita_textual'), MAX_CARACTERES_CITA)}»"
        )
    return lineas


def _bloque_respuesta(
    caso: dict[str, Any], resultado: dict[str, Any], duracion: float
) -> list[str]:
    citas = resultado.get("citas") or []
    modo = str(resultado.get("modo", "desconocido"))
    etiqueta = MODO_ETIQUETA.get(modo, modo)
    motivo = resultado.get("motivo_modo") or resultado.get("motivo_abstencion")
    if motivo:
        etiqueta = f"{etiqueta} ({motivo})"
    return [
        "=" * 88,
        f"FILA {caso['n']} | fuente: {caso['fuente']}",
        f"Pregunta: {caso['pregunta']}",
        f"Respuesta esperada: {caso['respuesta_esperada']}",
        f"Respuesta generada: {resultado.get('respuesta', '')}",
        f"Modo: {etiqueta}",
        f"Conflicto: {'sí' if resultado.get('conflicto') else 'no'}",
        f"Citas ({len(citas)}):",
        *_lineas_citas(citas),
        (
            "Fragmentos recuperados: "
            f"{len(resultado.get('fragmentos_usados') or [])}"
        ),
        f"Tiempo: {duracion:.2f} s",
        "",
    ]


async def ejecutar(
    casos: list[dict[str, Any]], fecha: date, salida: Path
) -> None:
    engine = create_async_engine(settings.database_url_rag)
    proveedores = ProveedoresRAG(
        crear_llm_provider(), crear_embedding_provider()
    )
    lineas = [
        "Muestra de respuestas del pipeline RAG (T5.2)",
        f"Modelo LLM: {proveedores.llm.model}",
        f"Modelo de embeddings: {proveedores.embeddings.model}",
        f"Fecha de referencia: {fecha.isoformat()}",
        "Filas: " + ", ".join(str(caso["n"]) for caso in casos),
        "Sin juicio automático: la comparación queda para revisión humana.",
        "",
    ]
    resumen: dict[str, int] = {}
    inicio_total = time.perf_counter()
    try:
        for caso in casos:
            inicio = time.perf_counter()
            try:
                resultado = await responder(
                    caso["pregunta"], fecha, proveedores, engine
                )
            except Exception as exc:  # Una fila no debe tumbar la muestra.
                duracion = time.perf_counter() - inicio
                lineas.extend(
                    [
                        "=" * 88,
                        f"FILA {caso['n']} | fuente: {caso['fuente']}",
                        f"Pregunta: {caso['pregunta']}",
                        f"Respuesta esperada: {caso['respuesta_esperada']}",
                        f"Respuesta generada: ERROR {type(exc).__name__}: {exc}",
                        "Modo: error",
                        "Citas (0):",
                        "  (no aplica)",
                        f"Tiempo: {duracion:.2f} s",
                        "",
                    ]
                )
                resumen["error"] = resumen.get("error", 0) + 1
                continue
            duracion = time.perf_counter() - inicio
            modo = str(resultado.get("modo", "desconocido"))
            resumen[modo] = resumen.get(modo, 0) + 1
            lineas.extend(_bloque_respuesta(caso, resultado, duracion))
    finally:
        await engine.dispose()

    duracion_total = time.perf_counter() - inicio_total
    lineas.extend(
        [
            "=" * 88,
            "Resumen de modos: "
            + ", ".join(f"{clave}={valor}" for clave, valor in sorted(resumen.items())),
            f"Tiempo total: {duracion_total:.2f} s",
        ]
    )
    texto = "\n".join(lineas) + "\n"
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(texto, encoding="utf-8")
    print(texto, end="")
    print(f"Informe guardado en: {salida}")


def _parsear_filas(valor: str) -> list[int]:
    filas = [int(parte.strip()) for parte in valor.split(",") if parte.strip()]
    if not filas:
        raise argparse.ArgumentTypeError("Indica al menos una fila.")
    return filas


def main(casos_path: Path, salida: Path, filas: list[int], fecha: date) -> int:
    casos = yaml.safe_load(casos_path.read_text(encoding="utf-8"))
    if not isinstance(casos, list):
        raise ValueError("El YAML de casos debe contener una lista.")
    seleccionados = seleccionar_casos(casos, filas)
    asyncio.run(ejecutar(seleccionados, fecha, salida))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--casos", type=Path, default=CASOS_POR_DEFECTO)
    parser.add_argument("--salida", type=Path, default=SALIDA_POR_DEFECTO)
    parser.add_argument(
        "--filas",
        type=_parsear_filas,
        default=list(FILAS_POR_DEFECTO),
        help="Números de fila separados por comas (p. ej. 4,17,25).",
    )
    parser.add_argument("--fecha", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    raise SystemExit(
        main(
            args.casos.resolve(),
            args.salida.resolve(),
            args.filas,
            args.fecha,
        )
    )
