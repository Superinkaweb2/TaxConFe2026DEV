"""Diagnóstico del golden contra Ollama real: errores exactos y tiempos.

Escribe un JSONL en `logs/` (ignorado por git) con cada llamada HTTP y muestra
dos tablas: resultado por pregunta y detalle por llamada.
"""

import argparse
import asyncio
import json
import subprocess
import time
from datetime import date, datetime
from pathlib import Path

import httpx
import yaml

from app.core.config import REPO_ROOT, settings
from app.core.db import rag_engine
from app.rag.providers import crear_embedding_provider, crear_llm_provider
from app.rag.service import ProveedoresRAG, responder


def _tabla(filas: list[list[str]], encabezados: list[str]) -> str:
    anchos = [
        max(len(encabezados[indice]), *(len(fila[indice]) for fila in filas))
        for indice in range(len(encabezados))
    ]

    def linea(valores: list[str]) -> str:
        return "| " + " | ".join(
            valor.ljust(anchos[indice]) for indice, valor in enumerate(valores)
        ) + " |"

    separador = "|" + "|".join("-" * (ancho + 2) for ancho in anchos) + "|"
    return "\n".join([linea(encabezados), separador, *(linea(fila) for fila in filas)])


def _ollama_ps() -> str:
    try:
        resultado = subprocess.run(
            ["ollama", "ps"], capture_output=True, text=True, timeout=15
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"No se pudo ejecutar ollama ps: {exc}"
    return (resultado.stdout or resultado.stderr).strip()


async def main(golden: Path, log_dir: Path) -> int:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            respuesta = await client.get(f"{settings.ollama_url.rstrip('/')}/api/tags")
            respuesta.raise_for_status()
    except httpx.HTTPError:
        print("Ollama no está disponible; no se ejecutó el diagnóstico.")
        return 0

    casos = yaml.safe_load(golden.read_text(encoding="utf-8"))
    llm = crear_llm_provider()
    embeddings = crear_embedding_provider()
    proveedores = ProveedoresRAG(llm, embeddings)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"diagnostico_rag_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    filas: list[list[str]] = []
    detalle: list[list[str]] = []
    with log_path.open("w", encoding="utf-8") as log:
        log.write(
            json.dumps(
                {
                    "tipo": "entorno",
                    "ollama_url": settings.ollama_url,
                    "llm_model": settings.llm_model,
                    "embed_model": settings.embed_model,
                    "timeout_seconds": settings.ollama_timeout_seconds,
                    "keep_alive": settings.ollama_keep_alive,
                    "ollama_ps_inicio": _ollama_ps(),
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        try:
            for indice, caso in enumerate(casos, 1):
                for proveedor in (llm, embeddings):
                    registro = getattr(proveedor, "registro", None)
                    if registro is not None:
                        registro.llamadas.clear()
                inicio = time.perf_counter()
                error = None
                try:
                    resultado = await responder(
                        caso["pregunta"],
                        date.fromisoformat(caso["fecha_referencia"]),
                        proveedores,
                        rag_engine,
                    )
                    modo = resultado["modo"]
                    motivo = resultado["motivo_modo"]
                    citados = ", ".join(
                        cita["numero"] for cita in resultado["citas"]
                    )
                except Exception as exc:
                    modo = "error"
                    motivo = type(exc).__name__
                    citados = ""
                    error = f"{type(exc).__name__}: {exc}"
                total = round(time.perf_counter() - inicio, 3)
                llamadas = []
                for nombre, proveedor in (("llm", llm), ("embeddings", embeddings)):
                    registro = getattr(proveedor, "registro", None)
                    if registro is None:
                        continue
                    for llamada in registro.llamadas:
                        item = {"proveedor": nombre, **llamada}
                        llamadas.append(item)
                        detalle.append(
                            [
                                str(indice),
                                nombre,
                                str(llamada["fase"]),
                                str(llamada["tipo"]),
                                str(llamada["status"] or "-"),
                                f"{llamada['segundos']:.2f}s",
                                (llamada.get("detalle") or "-")[:90],
                            ]
                        )
                tipos = ", ".join(
                    f"{item['proveedor']}/{item['fase']}:{item['tipo']}"
                    for item in llamadas
                )
                log.write(
                    json.dumps(
                        {
                            "tipo": "pregunta",
                            "pregunta": indice,
                            "texto": caso["pregunta"],
                            "modo": modo,
                            "motivo": motivo,
                            "citados": citados,
                            "segundos_totales": total,
                            "error": error,
                            "llamadas": llamadas,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                log.flush()
                filas.append(
                    [
                        str(indice),
                        modo,
                        motivo or "-",
                        tipos or "-",
                        f"{total:.2f}s",
                    ]
                )
            log.write(
                json.dumps(
                    {"tipo": "entorno_final", "ollama_ps_fin": _ollama_ps()},
                    ensure_ascii=False,
                )
                + "\n"
            )
        finally:
            await rag_engine.dispose()

    print(_tabla(filas, ["#", "Modo", "Motivo", "Llamadas", "Tiempo total"]))
    print("\nDetalle de llamadas:\n")
    print(
        _tabla(
            detalle,
            ["#", "Proveedor", "Fase", "Tipo", "HTTP", "Segundos", "Detalle"],
        )
    )
    print(f"\nLog: {log_path}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--golden",
        type=Path,
        default=REPO_ROOT / "backend" / "app" / "tests" / "rag_golden.yaml",
    )
    parser.add_argument("--log-dir", type=Path, default=REPO_ROOT / "logs")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.golden, args.log_dir)))
