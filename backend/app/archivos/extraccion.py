"""Extracción determinista de texto y tablas. Sin OCR, sin fórmulas, sin macros."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from app.archivos.seguridad import ErrorArchivo

TAMANO_CHUNK = 1200
MAX_CHUNKS = 400
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass(frozen=True)
class FragmentoExtraido:
    ordinal: int
    tipo: str          # texto | tabla
    referencia: str
    texto: str | None = None
    datos: dict | None = None


def _chunks(texto: str, referencia: str) -> list[tuple[str, str]]:
    resultado: list[tuple[str, str]] = []
    for numero, parrafo in enumerate(
        [parte.strip() for parte in texto.split("\n") if parte.strip()], 1
    ):
        if len(parrafo) <= TAMANO_CHUNK:
            resultado.append((f"{referencia} · lín. {numero}", parrafo))
            continue
        for inicio in range(0, len(parrafo), TAMANO_CHUNK):
            resultado.append(
                (
                    f"{referencia} · lín. {numero} · parte {inicio // TAMANO_CHUNK + 1}",
                    parrafo[inicio : inicio + TAMANO_CHUNK],
                )
            )
        if len(resultado) >= MAX_CHUNKS:
            break
    return resultado[:MAX_CHUNKS]


def _pdf(datos: bytes) -> list[FragmentoExtraido]:
    from pypdf import PdfReader

    lector = PdfReader(io.BytesIO(datos))
    fragmentos: list[FragmentoExtraido] = []
    for numero, pagina in enumerate(lector.pages, 1):
        try:
            texto = pagina.extract_text() or ""
        except Exception:
            texto = ""
        for referencia, parte in _chunks(texto, f"pág. {numero}"):
            fragmentos.append(
                FragmentoExtraido(len(fragmentos) + 1, "texto", referencia, texto=parte)
            )
        if len(fragmentos) >= MAX_CHUNKS:
            break
    if not fragmentos:
        fragmentos.append(
            FragmentoExtraido(
                1,
                "texto",
                "sin texto",
                texto=(
                    "Este PDF no tiene texto extraíble. No se aplica OCR; "
                    "para consultarlo hace falta una versión con texto."
                ),
            )
        )
    return fragmentos


def _docx(datos: bytes) -> list[FragmentoExtraido]:
    with zipfile.ZipFile(io.BytesIO(datos)) as archivo:
        raiz = ET.fromstring(archivo.read("word/document.xml"))
    parrafos = []
    for parrafo in raiz.iter(f"{W}p"):
        texto = "".join(nodo.text or "" for nodo in parrafo.iter(f"{W}t"))
        if texto.strip():
            parrafos.append(texto.strip())
    if not parrafos:
        return [
            FragmentoExtraido(
                1,
                "texto",
                "sin texto",
                texto="El DOCX no contiene texto extraíble.",
            )
        ]
    return [
        FragmentoExtraido(len(fragmentos) + 1, "texto", referencia, texto=parte)
        for fragmentos, (referencia, parte) in enumerate(
            [
                item
                for numero, parrafo in enumerate(parrafos, 1)
                for item in _chunks(parrafo, f"párrafo {numero}")
            ][:MAX_CHUNKS],
            1,
        )
    ]


def _filas_tabla(filas: list[list], hoja: str) -> FragmentoExtraido:
    if not filas:
        raise ErrorArchivo("TABLA_VACIA", "La tabla no tiene filas.")
    cabecera = [str(valor) if valor is not None else "" for valor in filas[0]]
    if not any(cabecera):
        cabecera = [f"columna_{indice + 1}" for indice in range(len(cabecera))]
    registros = [
        [None if valor is None else str(valor) for valor in fila]
        for fila in filas[1:]
    ][:10000]
    return FragmentoExtraido(
        1,
        "tabla",
        f"Hoja «{hoja}»",
        texto=(
            f"Tabla «{hoja}» con columnas: {', '.join(cabecera)}. "
            f"{len(registros)} filas."
        ),
        datos={"hoja": hoja, "columnas": cabecera, "filas": registros},
    )


def _xlsx(datos: bytes) -> list[FragmentoExtraido]:
    from openpyxl import load_workbook

    # data_only=True lee valores calculados guardados, NUNCA ejecuta fórmulas;
    # keep_links=False impide seguir vínculos externos.
    libro = load_workbook(
        io.BytesIO(datos), read_only=True, data_only=True, keep_links=False
    )
    try:
        return [
            _filas_tabla([list(fila) for fila in hoja.iter_rows(values_only=True)], hoja.title)
            for hoja in libro.worksheets
        ]
    finally:
        libro.close()


def _csv(datos: bytes) -> list[FragmentoExtraido]:
    filas = list(csv.reader(io.StringIO(datos.decode("utf-8-sig"))))
    return [_filas_tabla(filas, "CSV")]


def _txt(datos: bytes) -> list[FragmentoExtraido]:
    texto = datos.decode("utf-8-sig")
    return [
        FragmentoExtraido(indice, "texto", referencia, texto=parte)
        for indice, (referencia, parte) in enumerate(_chunks(texto, "txt"), 1)
    ]


def extraer(datos: bytes, extension: str) -> list[FragmentoExtraido]:
    if extension == ".pdf":
        return _pdf(datos)
    if extension == ".docx":
        return _docx(datos)
    if extension == ".xlsx":
        return _xlsx(datos)
    if extension == ".csv":
        return _csv(datos)
    if extension == ".txt":
        return _txt(datos)
    raise ErrorArchivo("FORMATO_NO_PERMITIDO", "Formato no extraíble.")


def a_json(fragmento: FragmentoExtraido) -> str:
    return json.dumps(
        {
            "referencia": fragmento.referencia,
            "texto": fragmento.texto,
            "datos": fragmento.datos,
        },
        ensure_ascii=False,
    )
