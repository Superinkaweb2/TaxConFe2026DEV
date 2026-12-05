"""Inventario de solo lectura de los PDF del corpus oficial.

No ingesta documentos, no consulta la base de datos y no completa metadatos:
las fechas, URLs y niveles quedan vacíos para que una persona los verifique.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import re
from pathlib import Path
from typing import Any

from pypdf import PdfReader

RAIZ_REPO = Path(__file__).resolve().parents[2]
RUTA_POR_DEFECTO = Path("corpus/oficial")
NOMBRE_INVENTARIO = "INVENTARIO.md"
UMBRAL_TEXTO_POR_PAGINA = 200
MAX_CARACTERES_MUESTRA = 600
MAX_LINEAS_IDENTIFICATIVAS = 3

PALABRAS_IDENTIFICATIVAS = (
    "Decreto",
    "Resolución",
    "Texto Único Ordenado",
    "Ley N",
    "Informe N",
    "Resolución del Tribunal Fiscal",
)
MESES = (
    "enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|"
    "setiembre|octubre|noviembre|diciembre"
)
RE_FECHA = re.compile(
    rf"\b(?:\d{{1,2}}/\d{{1,2}}/\d{{4}}|"
    rf"\d{{1,2}}\s+de\s+(?:{MESES})\s+de\s+\d{{4}})\b",
    re.IGNORECASE,
)
RE_ESPACIOS = re.compile(r"\s+")


def _normalizar_espacios(texto: str) -> str:
    return RE_ESPACIOS.sub(" ", texto).strip()


def _texto_pagina(pagina: Any) -> str:
    texto = pagina.extract_text()
    return texto or ""


def _lineas_identificativas(paginas: list[Any]) -> list[str]:
    """Hasta tres líneas literales de las primeras páginas que identifiquen el documento."""
    encontradas: list[str] = []
    for pagina in paginas[:3]:
        for linea in _texto_pagina(pagina).splitlines():
            limpia = linea.strip()
            if not limpia:
                continue
            if not any(
                palabra.casefold() in limpia.casefold()
                for palabra in PALABRAS_IDENTIFICATIVAS
            ):
                continue
            if limpia not in encontradas:
                encontradas.append(limpia)
            if len(encontradas) >= MAX_LINEAS_IDENTIFICATIVAS:
                return encontradas
    return encontradas


def _fechas_en_primeras_paginas(paginas: list[Any]) -> list[str]:
    """Fechas literales con formato dd/mm/aaaa o «d de mes de aaaa»."""
    encontradas: list[str] = []
    for pagina in paginas[:3]:
        for coincidencia in RE_FECHA.finditer(_texto_pagina(pagina)):
            valor = coincidencia.group(0)
            if valor not in encontradas:
                encontradas.append(valor)
    return encontradas


def _campos_vacios() -> list[str]:
    return [
        "",
        "url_oficial:",
        "fecha_de_la_version:",
        "nivel_sugerido:",
        "",
    ]


def _seccion_error(
    nombre: str,
    tamano_bytes: int | None,
    sha: str,
    error: Exception,
) -> list[str]:
    tamano = (
        f"{tamano_bytes / (1024 * 1024):.2f} MB"
        if tamano_bytes is not None
        else "desconocido"
    )
    detalle = _normalizar_espacios(f"{type(error).__name__}: {error}")
    return [
        f"## {nombre}",
        "",
        f"- **Archivo:** {nombre}",
        "- **Páginas:** no disponible",
        f"- **Tamaño:** {tamano}",
        f"- **SHA-256 (primeros 12):** {sha or 'no disponible'}",
        f"- **Error:** No se pudo leer el PDF: {detalle}",
        *_campos_vacios(),
    ]


def _seccion_pdf(pdf: Path) -> list[str]:
    nombre = pdf.name
    tamano_bytes: int | None = None
    sha = ""
    try:
        tamano_bytes = pdf.stat().st_size
        datos = pdf.read_bytes()
        sha = hashlib.sha256(datos).hexdigest()[:12]
        lector = PdfReader(io.BytesIO(datos))
        paginas = list(lector.pages)
        if not paginas:
            raise ValueError("El PDF no contiene páginas.")

        textos = [_texto_pagina(pagina) for pagina in paginas]
        total_caracteres = sum(len(texto.strip()) for texto in textos)
        promedio = total_caracteres / len(paginas)
        texto_pagina_1 = (
            _normalizar_espacios(textos[0])[:MAX_CARACTERES_MUESTRA]
            or "(sin texto extraíble)"
        )
        lineas = _lineas_identificativas(paginas)
        fechas = _fechas_en_primeras_paginas(paginas)
        articulos = sum(texto.count("Artículo") for texto in textos)
    except Exception as error:  # Un PDF roto no debe detener el resto del inventario.
        return _seccion_error(nombre, tamano_bytes, sha, error)

    salida = [
        f"## {nombre}",
        "",
        f"- **Archivo:** {nombre}",
        f"- **Páginas:** {len(paginas)}",
        f"- **Tamaño:** {tamano_bytes / (1024 * 1024):.2f} MB",
        f"- **SHA-256 (primeros 12):** {sha}",
        (
            f"- **Texto extraíble:** {promedio:.1f} caracteres por página "
            "en promedio."
        ),
    ]
    if promedio < UMBRAL_TEXTO_POR_PAGINA:
        salida[-1] += " **POSIBLE ESCANEADO, no sirve**"
    salida.extend(
        [
            "- **Primeros 600 caracteres de la página 1:**",
            f"  > {texto_pagina_1}",
            "- **Líneas identificativas (primeras 3 páginas):**",
        ]
    )
    if lineas:
        salida.append("  ```text")
        salida.extend(f"  {linea}" for linea in lineas)
        salida.append("  ```")
    else:
        salida.append("  Ninguna.")
    salida.extend(
        [
            f"- **Apariciones de «Artículo»:** {articulos}",
            (
                "- **Fechas en las primeras 3 páginas:** "
                + ("; ".join(fechas) if fechas else "Ninguna.")
            ),
            *_campos_vacios(),
        ]
    )
    return salida


def generar_inventario(ruta: Path) -> tuple[Path, int, int]:
    """Genera INVENTARIO.md y devuelve (destino, PDF procesados, PDF con error)."""
    if not ruta.is_dir():
        raise FileNotFoundError(f"No existe la carpeta: {ruta}")

    pdfs = sorted(
        (
            archivo
            for archivo in ruta.iterdir()
            if archivo.is_file() and archivo.suffix.lower() == ".pdf"
        ),
        key=lambda archivo: archivo.name.casefold(),
    )

    lineas = [
        "# Inventario del corpus oficial",
        "",
        "Generado por `backend/scripts/inventario_corpus.py`.",
        (
            "Los campos `url_oficial`, `fecha_de_la_version` y `nivel_sugerido` "
            "se completan a mano."
        ),
        "",
    ]
    errores = 0
    for pdf in pdfs:
        seccion = _seccion_pdf(pdf)
        if any(linea.startswith("- **Error:**") for linea in seccion):
            errores += 1
        lineas.extend(seccion)

    if not pdfs:
        lineas.extend(["_No se encontraron archivos PDF en la carpeta._", ""])

    destino = ruta / NOMBRE_INVENTARIO
    destino.write_text("\n".join(lineas), encoding="utf-8")
    return destino, len(pdfs), errores


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Genera un inventario de solo lectura de los PDF del corpus."
    )
    parser.add_argument(
        "--ruta",
        type=Path,
        default=RUTA_POR_DEFECTO,
        help=(
            "Carpeta con los PDF (por defecto: corpus/oficial). "
            "Si es relativa, se resuelve desde la raíz del repositorio."
        ),
    )
    args = parser.parse_args(argv)
    ruta = args.ruta if args.ruta.is_absolute() else RAIZ_REPO / args.ruta
    try:
        destino, total, errores = generar_inventario(ruta)
    except FileNotFoundError as error:
        print(f"Error: {error}")
        return 1
    print(f"Inventario escrito: {destino}")
    print(f"PDF procesados: {total}; con error: {errores}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
