"""Evaluación opcional del golden con el pipeline y proveedores REALES."""

import argparse
import asyncio
from datetime import date
from pathlib import Path

import httpx
import yaml

from app.core.config import settings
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


async def main(golden: Path) -> int:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            respuesta = await client.get(f"{settings.ollama_url.rstrip('/')}/api/tags")
            respuesta.raise_for_status()
    except httpx.HTTPError:
        print(
            "Ollama no está disponible en OLLAMA_URL; "
            "no se ejecutó la evaluación opcional."
        )
        return 0

    casos = yaml.safe_load(golden.read_text(encoding="utf-8"))
    proveedores = ProveedoresRAG(crear_llm_provider(), crear_embedding_provider())
    filas: list[list[str]] = []
    aciertos = 0
    try:
        for indice, caso in enumerate(casos, 1):
            esperado = (
                "ABSTENCIÓN"
                if caso.get("debe_abstenerse")
                else caso["fuente_esperada"]
            )
            try:
                resultado = await responder(
                    caso["pregunta"],
                    date.fromisoformat(caso["fecha_referencia"]),
                    proveedores,
                    rag_engine,
                )
                citados = [cita["numero"] for cita in resultado["citas"]]
                if caso.get("debe_abstenerse"):
                    acierto = resultado["abstencion"]
                else:
                    acierto = (
                        not resultado["abstencion"]
                        and caso["fuente_esperada"] in citados
                    )
                if resultado["abstencion"]:
                    obtenido = f"ABSTENCIÓN ({resultado['motivo_abstencion']})"
                else:
                    obtenido = ", ".join(citados) or "SIN CITAS"
                    if resultado["conflicto"]:
                        obtenido += " [conflicto]"
            except Exception as exc:
                acierto = False
                obtenido = f"ERROR: {type(exc).__name__}: {exc}"
            aciertos += int(acierto)
            filas.append(
                [
                    str(indice),
                    "OK" if acierto else "FALLO",
                    caso["pregunta"],
                    esperado,
                    obtenido,
                ]
            )
    finally:
        await rag_engine.dispose()

    print(_tabla(filas, ["#", "Resultado", "Pregunta", "Esperado", "Obtenido"]))
    print(f"\nAciertos: {aciertos}/{len(casos)}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--golden",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "app" / "tests" / "rag_golden.yaml",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.golden)))
