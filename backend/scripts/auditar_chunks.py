#!/usr/bin/env python3
"""Auditoría local del chunking por artículos (simulación antes/después).

No usa base de datos, red ni embeddings: extrae el texto de cada PDF, aplica el
detector/chunker anterior y el actual, y compara los resultados.

Sale con código 1 si:
- un artículo supera MAX_PARTES_ARTICULO partes,
- la secuencia de artículos del cuerpo no crece,
- el conteo independiente de encabezados no coincide con los detectados.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

RAIZ_REPO = Path(__file__).resolve().parents[2]
if str(RAIZ_REPO / "backend") not in sys.path:
    sys.path.insert(0, str(RAIZ_REPO / "backend"))

from app.rag.ingest import (  # noqa: E402
    MAX_FRAGMENTO,
    MAX_PARTES_ARTICULO,
    Chunk,
    _clave_articulo,
    _ventanas,
    analizar_estructura,
    chunks_fallback,
    chunks_por_estructura,
    detectar_encabezados,
    extraer_texto,
    fragmentar,
)

logging.getLogger("pypdf").setLevel(logging.ERROR)
logging.getLogger("app.rag.ingest").setLevel(logging.ERROR)
logging.getLogger().setLevel(logging.ERROR)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - consolas sin reconfigure
    pass

# Detector anterior a T4.10: no admite "ARTÍCULO", grados antes de ".-",
# espacios antes del punto-guion ni encabezados partidos en dos líneas.
RE_ARTICULO_LEGACY = re.compile(
    r"^\s*(?:\(\d+\)\s*)?(?:Artículo|Articulo|Art\.?)\s+"
    r"(\d+(?:[-\u00b0][A-Za-z]|[A-Za-z]?)?)\.\-",
    re.I,
)

# Conteo independiente: no reutiliza detectar_encabezados ni sus auxiliares.
RE_ENCABEZADO_INDEP = re.compile(
    r"^\s*(?:\(\d+\)\s*)?"
    r"(?:ART[I\u00cd]CULO|ARTICULO|Art[i\u00ed]culo|Articulo|ART\.?|Art\.?)"
    r"\s+(\d+)(?:\s*[\u00b0\u00ba])?(?:\s*-\s*([A-Za-z]))?(.*)$"
)

RE_REFERENCIA_ARTICULO = re.compile(
    r"Art\.\s+(\d+(?:-[A-Z])?)"
    r"(?:\s+\(texto anterior\))?"
    r"(?:\s+\(parte\s+(\d+)\))?$"
)

NOMBRE_CT = "tuo_codigo_tributario_ds133-2013-ef.pdf"


@dataclass
class Estadisticas:
    encabezados: int = 0
    cuerpo: int = 0
    independientes: int = 0
    chunks: int = 0
    max_partes: int = 0
    top_partes: Counter = field(default_factory=Counter)
    no_crece: list[tuple[str, str, int]] = field(default_factory=list)

    def sumar_articulos(self, numeros: list[str], lineas: list[int]) -> None:
        self.cuerpo = len(numeros)
        for anterior, actual, linea in zip(numeros, numeros[1:], lineas[1:]):
            if _clave_articulo(actual) <= _clave_articulo(anterior):
                self.no_crece.append((anterior, actual, linea))


def _chunks_legacy(texto: str, sigla: str | None) -> list[Chunk]:
    """Copia fiel del chunker por artículos anterior a T4.10."""
    lineas = texto.splitlines()
    encabezados = [
        (indice, RE_ARTICULO_LEGACY.match(linea))
        for indice, linea in enumerate(lineas)
        if RE_ARTICULO_LEGACY.match(linea)
    ]
    if not encabezados:
        return []
    inicio_texto = sum(len(linea) + 1 for linea in lineas[: encabezados[0][0]])
    chunks: list[Chunk] = []
    preambulo = texto[:inicio_texto].strip()
    if preambulo:
        if len(preambulo) > MAX_FRAGMENTO:
            chunks.extend(
                Chunk(f"Preámbulo (parte {i+1})", ventana)
                for i, ventana in enumerate(_ventanas(preambulo))
            )
        else:
            chunks.append(Chunk("Preámbulo", preambulo))

    for posicion, (inicio, coincidencia) in enumerate(encabezados):
        fin = (
            encabezados[posicion + 1][0]
            if posicion + 1 < len(encabezados)
            else len(lineas)
        )
        contenido = "\n".join(lineas[inicio:fin]).strip()
        if not contenido or coincidencia is None:
            continue
        numero = coincidencia.group(1)
        referencia = f"Art. {numero}"
        if sigla:
            referencia = f"{sigla} {referencia}"
        if len(contenido) > MAX_FRAGMENTO:
            ventanas = _ventanas(contenido)
            for i, ventana in enumerate(ventanas, 1):
                ref = (
                    f"{referencia} (parte {i})"
                    if len(ventanas) > 1
                    else referencia
                )
                chunks.append(Chunk(ref, ventana))
        else:
            chunks.append(Chunk(referencia, contenido))
    return chunks


def _fragmentar_legacy(
    texto: str, tipo: str, sigla: str | None
) -> list[Chunk]:
    if tipo == "norma":
        chunks = _chunks_legacy(texto, sigla)
    else:
        chunks = chunks_por_estructura(texto)
    return chunks or chunks_fallback(texto)


def _offset_linea(texto: str, indice: int) -> int:
    lineas = texto.splitlines(keepends=True)
    return sum(len(linea) for linea in lineas[:indice])


def _resto_independiente(resto: str, siguiente: str | None) -> bool:
    if re.match(r"^\s*\.\s*-", resto):
        return True
    if re.match(r"^\s*\.\s+", resto):
        titulo = resto.split(".", 1)[1]
        letras = [caracter for caracter in titulo if caracter.isalpha()]
        return bool(letras) and all(caracter.isupper() for caracter in letras)
    if resto.strip() or siguiente is None:
        return False
    texto = siguiente.strip()
    return (
        bool(texto)
        and len(texto) <= 140
        and texto[0].isalpha()
        and not texto[0].islower()
        and not texto.endswith((".", ";", ":"))
    )


def _contar_encabezados_independiente(texto: str) -> int:
    lineas = texto.splitlines()
    total = 0
    for indice, linea in enumerate(lineas):
        coincidencia = RE_ENCABEZADO_INDEP.match(linea)
        if not coincidencia:
            continue
        siguiente = lineas[indice + 1] if indice + 1 < len(lineas) else None
        if _resto_independiente(coincidencia.group(3), siguiente):
            total += 1
    return total


def _numeros_desde_referencias(chunks: list[Chunk]) -> Counter:
    partes: Counter = Counter()
    for chunk in chunks:
        coincidencia = RE_REFERENCIA_ARTICULO.search(chunk.referencia)
        if not coincidencia:
            continue
        numero = coincidencia.group(1)
        parte = int(coincidencia.group(2) or "1")
        clave = f"Art. {numero}"
        if "(texto anterior)" in chunk.referencia:
            clave += " (texto anterior)"
        partes[clave] = max(partes[clave], parte)
    return partes


def _estadisticas(
    chunks: list[Chunk],
    *,
    encabezados: int = 0,
    cuerpo: list[tuple[str, int]] | None = None,
    independientes: int = 0,
) -> Estadisticas:
    stats = Estadisticas(
        encabezados=encabezados,
        independientes=independientes,
        chunks=len(chunks),
    )
    stats.top_partes = _numeros_desde_referencias(chunks)
    stats.max_partes = max(stats.top_partes.values(), default=0)
    if cuerpo:
        numeros = [numero for numero, _ in cuerpo]
        lineas = [linea + 1 for _, linea in cuerpo]
        stats.sumar_articulos(numeros, lineas)
    return stats


def _leer_meta(pdf: Path) -> dict:
    for ruta in (
        pdf.with_suffix(".meta.yaml"),
        pdf.with_suffix(pdf.suffix + ".meta.yaml"),
    ):
        if ruta.exists():
            try:
                meta = yaml.safe_load(ruta.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError):
                return {}
            return meta if isinstance(meta, dict) else {}
    return {}


def _sigla(meta: dict) -> str | None:
    valor = meta.get("sigla")
    if not isinstance(valor, str):
        return None
    texto = valor.strip()
    if not texto or texto.upper() == "PENDIENTE":
        return None
    return texto


def _recortar(texto: str, ancho: int) -> str:
    if len(texto) <= ancho:
        return texto
    return texto[: max(0, ancho - 1)] + "…"


@dataclass
class ResultadoFuente:
    archivo: str
    tipo: str
    antes: Estadisticas
    despues: Estadisticas
    legacy: list[Chunk] = field(default_factory=list)
    nuevos: list[Chunk] = field(default_factory=list)
    texto: str = ""
    error: str = ""

    @property
    def problemas(self) -> list[str]:
        fallos: list[str] = []
        if self.despues.no_crece:
            anterior, actual, linea = self.despues.no_crece[0]
            fallos.append(
                f"secuencia no crece: {anterior} -> {actual} (línea {linea})"
            )
        if self.despues.independientes != self.despues.encabezados:
            fallos.append(
                f"conteo independiente {self.despues.independientes} "
                f"!= detectados {self.despues.encabezados}"
            )
        return fallos

    @property
    def avisos(self) -> list[str]:
        if self.despues.max_partes > MAX_PARTES_ARTICULO:
            return [
                f"artículo con {self.despues.max_partes} partes "
                f"(máximo {MAX_PARTES_ARTICULO}; fuente no es el CT)"
            ]
        return []


def _auditar_pdf(pdf: Path, corpus: Path) -> ResultadoFuente:
    meta = _leer_meta(pdf)
    tipo = meta.get("tipo") if isinstance(meta.get("tipo"), str) else "norma"
    sigla = _sigla(meta)
    try:
        texto = extraer_texto(pdf)
    except (OSError, ValueError) as exc:
        return ResultadoFuente(
            archivo=str(pdf.relative_to(corpus)),
            tipo=str(tipo),
            antes=Estadisticas(),
            despues=Estadisticas(),
            error=str(exc),
        )

    legacy = _fragmentar_legacy(texto, str(tipo), sigla)
    encabezados_legacy = sum(
        1 for linea in texto.splitlines() if RE_ARTICULO_LEGACY.match(linea)
    )
    antes = _estadisticas(legacy, encabezados=encabezados_legacy)

    encabezados, cuerpo, _inicio, _fin = analizar_estructura(texto)
    cuerpo_clase = [
        (encabezado.numero, encabezado.linea)
        for encabezado in cuerpo
        if encabezado.clase == "cuerpo"
    ]
    nuevos = fragmentar(texto, str(tipo), sigla)
    despues = _estadisticas(
        nuevos,
        encabezados=len(encabezados),
        cuerpo=cuerpo_clase,
        independientes=_contar_encabezados_independiente(texto),
    )
    return ResultadoFuente(
        archivo=str(pdf.relative_to(corpus)),
        tipo=str(tipo),
        antes=antes,
        despues=despues,
        legacy=legacy,
        nuevos=nuevos,
        texto=texto,
    )


def _imprimir_tabla(resultados: list[ResultadoFuente]) -> None:
    print("")
    print("ANTES / DESPUÉS POR FUENTE")
    print(
        f"{'#':>2}  {'ARCHIVO':46}  {'TIPO':15}  "
        f"{'ENC.ANT':>7}  {'ENC.DESP':>8}  {'INDEP':>5}  {'CUERPO':>6}  "
        f"{'CH.ANT':>6}  {'CH.DESP':>7}  {'MAX.A':>5}  {'MAX.D':>5}"
    )
    for indice, resultado in enumerate(resultados, 1):
        if resultado.error:
            print(
                f"{indice:>2}  {_recortar(resultado.archivo, 46):46}  "
                f"{_recortar(resultado.tipo, 15):15}  {resultado.error}"
            )
            continue
        print(
            f"{indice:>2}  {_recortar(resultado.archivo, 46):46}  "
            f"{_recortar(resultado.tipo, 15):15}  "
            f"{resultado.antes.encabezados:>7}  "
            f"{resultado.despues.encabezados:>8}  "
            f"{resultado.despues.independientes:>5}  "
            f"{resultado.despues.cuerpo:>6}  "
            f"{resultado.antes.chunks:>6}  "
            f"{resultado.despues.chunks:>7}  "
            f"{resultado.antes.max_partes:>5}  "
            f"{resultado.despues.max_partes:>5}"
        )


def _imprimir_top(resultados: list[ResultadoFuente], ct: Path) -> None:
    resultado = next(
        (item for item in resultados if item.archivo == ct.name), None
    )
    print("")
    print("TOP 10 PARTES POR ARTÍCULO DEL CÓDIGO TRIBUTARIO (CHUNKER NUEVO)")
    if resultado is None or resultado.error:
        print("- No se encontró el CT en el corpus.")
        return
    for posicion, (referencia, partes) in enumerate(
        resultado.despues.top_partes.most_common(10), 1
    ):
        print(f"{posicion:>2}. CT {referencia}: {partes} partes")


def _imprimir_ejemplos(resultados: list[ResultadoFuente], ct: Path) -> None:
    resultado = next(
        (item for item in resultados if item.archivo == ct.name), None
    )
    if resultado is None or resultado.error:
        return
    articulos = [
        chunk
        for chunk in resultado.nuevos
        if re.match(r"^(?:\w+\s+)?Art\.\s+\d", chunk.referencia)
    ]
    if not articulos:
        return
    print("")
    print("10 EJEMPLOS DE CHUNKS DEL CT (150 CARACTERES LITERALES)")
    paso = max(1, len(articulos) // 10)
    seleccion = articulos[::paso][:10]
    for indice, chunk in enumerate(seleccion, 1):
        print(f"{indice:>2}. {chunk.referencia}")
        print(f"    {chunk.texto[:150]!r}")


def _imprimir_evidencia_ct(resultados: list[ResultadoFuente], ct: Path) -> None:
    if not ct.exists():
        return
    resultado = next(
        (item for item in resultados if item.archivo == ct.name), None
    )
    if resultado is None or resultado.error:
        return
    texto = resultado.texto
    encabezados = detectar_encabezados(texto)
    print("")
    print("EVIDENCIA DE CORTE EN EL CÓDIGO TRIBUTARIO")
    for anterior, siguiente in (("97", "98"), ("39", "40")):
        objetivo = next(
            (
                encabezado
                for encabezado in encabezados
                if encabezado.numero == siguiente
                and encabezado.clase != "anterior"
            ),
            None,
        )
        if objetivo is None:
            print(f"\n  Art. {anterior} -> {siguiente}: no se encontró {siguiente}.")
            continue
        inicio = _offset_linea(texto, objetivo.linea)
        segmento = texto[inicio : inicio + 400]
        muestra = segmento[:80]
        patron_anterior = re.compile(
            rf"Art\.\s+{anterior}(?:\s+\(|$)"
        )
        patron_siguiente = re.compile(
            rf"Art\.\s+{siguiente}(?:\s+\(|$)"
        )
        en_legacy = [
            chunk.referencia
            for chunk in resultado.legacy
            if muestra in chunk.texto and patron_anterior.search(chunk.referencia)
        ]
        en_nuevo_anterior = [
            chunk.referencia
            for chunk in resultado.nuevos
            if muestra in chunk.texto and patron_anterior.search(chunk.referencia)
        ]
        en_nuevo_siguiente = [
            chunk.referencia
            for chunk in resultado.nuevos
            if muestra in chunk.texto and patron_siguiente.search(chunk.referencia)
        ]
        print("")
        print(f"  Art. {anterior} -> Art. {siguiente}")
        print(
            f"    En chunk legacy del Art. {anterior}: "
            f"{', '.join(en_legacy) if en_legacy else 'no'}"
        )
        print(
            f"    En chunk nuevo del Art. {anterior}: "
            f"{', '.join(en_nuevo_anterior) if en_nuevo_anterior else 'no'}"
        )
        print(
            f"    Inicio del chunk nuevo del Art. {siguiente}: "
            f"{', '.join(en_nuevo_siguiente) if en_nuevo_siguiente else 'no'}"
        )
        print(
            f"    Encabezado en línea {objetivo.linea + 1}; "
            f"saltos de línea en 400 caracteres: {segmento.count(chr(10))}"
        )
        print(f"    {segmento!r}")


def auditar(corpus: Path) -> tuple[list[ResultadoFuente], list[str]]:
    pdfs = sorted(
        pdf
        for pdf in corpus.rglob("*.pdf")
        if pdf.is_file() and "no_usar" not in pdf.parts
    )
    resultados = [_auditar_pdf(pdf, corpus) for pdf in pdfs]

    fallos: list[str] = []
    avisos: list[str] = []
    for resultado in resultados:
        if resultado.error:
            print(
                f"AVISO: sin texto en {resultado.archivo}: {resultado.error}",
                file=sys.stderr,
            )
            continue
        for problema in resultado.problemas:
            fallos.append(f"{resultado.archivo}: {problema}")
        if resultado.archivo == NOMBRE_CT and (
            resultado.despues.max_partes > MAX_PARTES_ARTICULO
        ):
            fallos.append(
                f"{resultado.archivo}: artículo con "
                f"{resultado.despues.max_partes} partes "
                f"(máximo {MAX_PARTES_ARTICULO})"
            )
        else:
            avisos.extend(
                f"{resultado.archivo}: {aviso}" for aviso in resultado.avisos
            )

    print("AUDITORÍA DE CHUNKING (SIMULACIÓN LOCAL, SIN BASE DE DATOS)")
    print(f"Corpus: {corpus}")
    print(
        f"PDFs: {len(resultados)} | con texto: "
        f"{sum(1 for item in resultados if not item.error)} | "
        f"sin texto: {sum(1 for item in resultados if item.error)}"
    )
    _imprimir_tabla(resultados)
    _imprimir_top(resultados, corpus / NOMBRE_CT)
    _imprimir_ejemplos(resultados, corpus / NOMBRE_CT)
    _imprimir_evidencia_ct(resultados, corpus / NOMBRE_CT)

    print("")
    print("PROBLEMAS")
    if fallos:
        for fallo in fallos:
            print(f"- {fallo}")
    else:
        print("- Ninguno.")
    if avisos:
        print("")
        print("AVISOS (no afectan el código de salida)")
        for aviso in avisos:
            print(f"- {aviso}")

    return resultados, fallos


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Audita el chunking por artículos sobre los PDF de corpus/oficial "
            "sin base de datos ni escritura."
        )
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=RAIZ_REPO / "corpus" / "oficial",
        help="Carpeta con los PDF (por defecto corpus/oficial).",
    )
    args = parser.parse_args(argv)
    if not args.corpus.is_dir():
        print(f"No existe la carpeta: {args.corpus}", file=sys.stderr)
        return 2
    _resultados, fallos = auditar(args.corpus)
    return 1 if fallos else 0


if __name__ == "__main__":
    raise SystemExit(main())
