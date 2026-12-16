"""Mide la latencia de 5 consultas simultáneas contra la demo.

Script de una sola medición (no es un bucle de pruebas): sirve para ver si la
GPU de la demo serializa las consultas de varios usuarios.

Uso (desde la raíz del repo):

    # Contra la clase Llm desplegada en Modal (misma GPU de la demo):
    backend/.venv/Scripts/python.exe backend/scripts/medir_concurrencia_demo.py --modal

    # Contra la API HTTP de la demo (necesita un token de la demo):
    backend/.venv/Scripts/python.exe backend/scripts/medir_concurrencia_demo.py ^
        --url https://tax-con-fe--api.modal.run --empresa 1

No lee archivos .env: el token, si se usa el modo HTTP, llega por la variable
de entorno ``DEMO_TOKEN`` o por ``--token``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

PREGUNTAS = [
    "¿Qué es el IGV?",
    "¿Cuál es el plazo para declarar el impuesto a la renta?",
    "¿Cómo se obtiene la clave SOL?",
    "¿Qué documentos necesita una factura electrónica?",
    "¿Dónde se consulta el RUC?",
]


@dataclass
class Resultado:
    indice: int
    inicio: float
    fin: float
    ok: bool
    detalle: str

    @property
    def segundos(self) -> float:
        return self.fin - self.inicio


async def _medir_modal(numero: int, app_name: str, clase: str) -> Resultado:
    import modal

    inicio = time.perf_counter()
    try:
        cliente = modal.Cls.from_name(app_name, clase)()
        contenido = await asyncio.to_thread(
            cliente.chat.remote,
            messages=[
                {
                    "role": "user",
                    "content": PREGUNTAS[numero % len(PREGUNTAS)]
                    + "\nResponde en una frase breve.",
                }
            ],
            think=False,
            num_ctx=8192,
            timeout_seconds=180.0,
            seed=42,
        )
        detalle = str(contenido.get("content", ""))[:60].replace("\n", " ")
        return Resultado(numero, inicio, time.perf_counter(), True, detalle)
    except Exception as exc:  # pragma: no cover - depende del entorno
        return Resultado(
            numero, inicio, time.perf_counter(), False, f"{type(exc).__name__}: {exc}"
        )


async def _medir_http(
    numero: int, url: str, empresa: str, token: str
) -> Resultado:
    import httpx

    inicio = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=300.0) as cliente:
            respuesta = await cliente.post(
                f"{url.rstrip('/')}/empresas/{empresa}/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"pregunta": PREGUNTAS[numero % len(PREGUNTAS)]},
            )
            respuesta.raise_for_status()
            cuerpo = respuesta.json()
        detalle = str(cuerpo.get("modo") or cuerpo.get("respuesta", ""))[:60]
        return Resultado(numero, inicio, time.perf_counter(), True, detalle)
    except Exception as exc:  # pragma: no cover - depende del entorno
        return Resultado(
            numero, inicio, time.perf_counter(), False, f"{type(exc).__name__}: {exc}"
        )


async def _main(args: argparse.Namespace) -> int:
    if args.modal:
        tareas = [
            _medir_modal(indice, args.app, args.clase)
            for indice in range(args.cantidad)
        ]
    else:
        token = args.token or os.environ.get("DEMO_TOKEN", "")
        if not token:
            print(
                "Falta el token de la demo: usa --token o la variable DEMO_TOKEN.",
                file=sys.stderr,
            )
            return 2
        tareas = [
            _medir_http(indice, args.url, args.empresa, token)
            for indice in range(args.cantidad)
        ]

    inicio_total = time.perf_counter()
    resultados = await asyncio.gather(*tareas)
    total = time.perf_counter() - inicio_total

    print(f"consultas simultáneas: {len(resultados)}")
    print(f"tiempo total (pared): {total:.2f} s")
    print("idx  inicio_s  fin_s  duracion_s  estado  detalle")
    for resultado in sorted(resultados, key=lambda item: item.inicio):
        print(
            f"{resultado.indice:>3}  {resultado.inicio:>8.2f}  {resultado.fin:>6.2f}  "
            f"{resultado.segundos:>9.2f}  {'ok' if resultado.ok else 'error':<6}  "
            f"{resultado.detalle}"
        )
    duraciones = sorted(r.segundos for r in resultados)
    if duraciones:
        mediana = duraciones[len(duraciones) // 2]
        print(
            f"min={duraciones[0]:.2f}s  mediana={mediana:.2f}s  max={duraciones[-1]:.2f}s"
        )
    print(json.dumps({"total_s": round(total, 2)}, ensure_ascii=False))
    return 0


def _argumentos() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modal", action="store_true", help="usar la clase Llm de Modal")
    parser.add_argument("--url", default="", help="URL base de la API de la demo")
    parser.add_argument("--empresa", default="1", help="id de empresa para el modo HTTP")
    parser.add_argument("--token", default="", help="token de la demo (modo HTTP)")
    parser.add_argument("--cantidad", type=int, default=5, help="consultas simultáneas")
    parser.add_argument("--app", default="tax-con-fe", help="nombre del app de Modal")
    parser.add_argument("--clase", default="Llm", help="clase de Modal")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main(_argumentos())))
