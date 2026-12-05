"""Evaluación opcional del golden con el pipeline y proveedores REALES."""

import argparse
import asyncio
import json
import time
from datetime import date, datetime
from pathlib import Path

import httpx
import yaml

from app.core.config import REPO_ROOT, settings
from app.core.db import rag_engine
from app.rag.providers import crear_embedding_provider, crear_llm_provider
from app.rag.service import ProveedoresRAG, responder

MOTIVOS_ABSTENCION_VALIDA = {"SIN_FRAGMENTOS", "EVIDENCIA_BAJA"}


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


def _obtenido(resultado: dict) -> str:
    if resultado["abstencion"]:
        return f"ABSTENCIÓN ({resultado['motivo_abstencion']})"
    citados = ", ".join(cita["numero"] for cita in resultado["citas"]) or "SIN CITAS"
    if resultado["conflicto"]:
        citados += " [conflicto]"
    return citados


def _verificar_referencia_esperada(resultado: dict, referencia_esperada: str) -> bool:
    """Verifica si la respuesta cita la referencia esperada.
    Criterio: alguna cita tiene numero == referencia_esperada,
    O el texto de alguna cita contiene el encabezado esperado (ej. 'Artículo 86').
    """
    if not referencia_esperada:
        return False
    for cita in resultado.get("citas", []):
        if cita.get("numero") == referencia_esperada:
            return True
        # Buscar en el texto citado el encabezado del artículo
        texto = cita.get("cita_textual", "")
        if not texto:
            continue
        # Normalizar: buscar "Artículo N" o "Art. N" donde N sea el número de la referencia
        import re
        m = re.match(r".*?(\d+[A-Za-z]?)$", referencia_esperada)
        if m:
            num = m.group(1)
            patron = rf"Art[ií]culo\s+{re.escape(num)}"
            if re.search(patron, texto, re.I):
                return True
    return False


async def main(golden: Path, log_dir: Path) -> int:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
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
    fuente_total = 0
    fuente_redactado = 0
    fuente_extractivo = 0
    abst_total = 0
    abst_correctas = 0
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"evaluacion_rag_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    with log_path.open("w", encoding="utf-8") as log:
        try:
            for indice, caso in enumerate(casos, 1):
                esperado = (
                    "ABSTENCIÓN"
                    if caso.get("debe_abstenerse")
                    else caso["fuente_esperada"]
                )
                inicio = time.perf_counter()
                error = None
                try:
                    resultado = await responder(
                        caso["pregunta"],
                        date.fromisoformat(caso["fecha_referencia"]),
                        proveedores,
                        rag_engine,
                    )
                    citados = [cita["numero"] for cita in resultado["citas"]]
                    modo = resultado["modo"]
                    if caso.get("debe_abstenerse"):
                        abst_total += 1
                        acierto = (
                            modo == "abstencion"
                            and resultado["motivo_abstencion"]
                            in MOTIVOS_ABSTENCION_VALIDA
                        )
                        if acierto:
                            abst_correctas += 1
                    else:
                        fuente_total += 1
                        # Si hay referencia_esperada, usarla; sino, fuente_esperada
                        ref_esperada = caso.get("referencia_esperada")
                        if ref_esperada:
                            acierto = _verificar_referencia_esperada(resultado, ref_esperada)
                        else:
                            acierto = (
                                modo in {"redactado", "extractivo"}
                                and caso["fuente_esperada"] in citados
                            )
                        if acierto and modo == "redactado":
                            fuente_redactado += 1
                        elif acierto and modo == "extractivo":
                            fuente_extractivo += 1
                    obtenido = _obtenido(resultado)
                except Exception as exc:
                    modo = "error"
                    acierto = False
                    obtenido = f"ERROR: {type(exc).__name__}: {exc}"
                    error = obtenido
                duracion = round(time.perf_counter() - inicio, 3)
                aciertos += int(acierto)
                filas.append(
                    [
                        str(indice),
                        "OK" if acierto else "FALLO",
                        modo,
                        caso["pregunta"],
                        esperado,
                        obtenido,
                    ]
                )
                log.write(
                    json.dumps(
                        {
                            "pregunta": indice,
                            "texto": caso["pregunta"],
                            "esperado": esperado,
                            "modo": modo,
                            "acierto": acierto,
                            "obtenido": obtenido,
                            "segundos": duracion,
                            "error": error,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                log.flush()
        finally:
            await rag_engine.dispose()

    print(
        _tabla(
            filas,
            ["#", "Resultado", "Modo", "Pregunta", "Esperado", "Obtenido"],
        )
    )
    print(f"\nAciertos: {aciertos}/{len(casos)}")
    print(
        "Preguntas con fuente esperada: "
        f"{fuente_total} · aciertos: {fuente_redactado + fuente_extractivo}"
        f" (redactado: {fuente_redactado}, extractivo: {fuente_extractivo})"
    )
    print(
        "Preguntas de abstención: "
        f"{abst_total} · aciertos con SIN_FRAGMENTOS/EVIDENCIA_BAJA: {abst_correctas}"
    )
    print(f"Log: {log_path}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--golden",
        type=Path,
        default=REPO_ROOT / "backend" / "app" / "tests" / "rag_golden.yaml",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=REPO_ROOT / "logs",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.golden, args.log_dir)))
