"""Ingesta del corpus: metadatos humanos, chunking estructural y embeddings."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable

import yaml
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.rag.providers.base import EmbeddingProvider

TIPOS_FUENTE = {
    "norma",
    "informe_sunat",
    "oficio",
    "rtf_observancia",
    "rtf",
    "casacion",
    "boletin",
}
CAMPOS_OBLIGATORIOS = ("nivel", "tipo", "titulo", "es_prueba", "verificado")
CAMPOS_OPCIONALES = (
    "numero",
    "emisor",
    "sigla",
    "fecha_publicacion",
    "vigente_desde",
    "vigente_hasta",
    "url_oficial",
    "archivo",
    "tema",
    "postura",
)

VALOR_PENDIENTE = "PENDIENTE"
VALOR_COMPLETAR = "COMPLETAR"
# Encabezado de artículo al inicio de línea. Reconoce "Artículo", "ARTÍCULO",
# "Articulo", "ARTICULO" y "Art."; exige mayúscula inicial en la palabra para no
# confundir citas como "el artículo 112". Admite "°"/"º", espacios antes de ".-",
# sufijos "-A" y notas al pie "(NN) ".
PALABRA_ARTICULO = r"(?:ART[I\u00cd]CULO|Art[i\u00ed]culo|ARTICULO|Articulo|ART\.?|Art\.?)"
ARTICULO_RE = re.compile(
    rf"^\s*(?:\(\d+\)\s*)?{PALABRA_ARTICULO}\s+(\d+)"
    r"(?:\s*[\u00b0\u00ba]\s*)?(?:\s*-\s*([A-Za-z]))?(.*)$"
)
FIN_CUERPO_RE = re.compile(
    r"^\s*(?:DISPOSICIONES\s+(?:TRANSITORIAS|FINALES|COMPLEMENTARIAS|DEROGATORIAS)|ANEXOS?)\b",
    re.I,
)
ESTRUCTURA_RE = re.compile(
    r"^\s*(?:#{1,6}\s+.+|Considerando\b.*|Conclusiones\b.*|\d+(?:\.\d+)*[.)]\s+.+)",
    re.I,
)
MAX_FRAGMENTO = 1200
SOLAPAMIENTO = 150
MAX_PARTES_ARTICULO = 40


class MetadataInvalida(ValueError):
    """La fuente no tiene metadatos completos y verificados por un humano."""


@dataclass(frozen=True)
class Chunk:
    referencia: str
    texto: str


@dataclass
class ReporteIngesta:
    fuentes_ingestadas: int = 0
    fuentes_omitidas: int = 0
    fuentes_fallidas: int = 0
    chunks_ingestados: int = 0
    chunks_omitidos: int = 0
    chunks_fallidos: int = 0
    detalles: list[dict[str, str]] = field(default_factory=list)

    def omitir(self, archivo: Path, motivo: str, chunks: int = 0) -> None:
        self.fuentes_omitidas += 1
        self.chunks_omitidos += chunks
        self.detalles.append(
            {
                "archivo": str(archivo),
                "estado": "omitida",
                "motivo": motivo,
                "chunks": str(chunks),
            }
        )

    def fallar(self, archivo: Path, motivo: str, chunks: int = 0) -> None:
        self.fuentes_fallidas += 1
        self.chunks_fallidos += chunks
        self.detalles.append(
            {
                "archivo": str(archivo),
                "estado": "fallida",
                "motivo": motivo,
                "chunks": str(chunks),
            }
        )


def ruta_metadata(archivo: Path) -> Path:
    """Admite documento.meta.yaml y documento.txt.meta.yaml, sin inventar datos."""
    junto_al_nombre = archivo.with_suffix(".meta.yaml")
    con_extension = archivo.with_suffix(archivo.suffix + ".meta.yaml")
    if junto_al_nombre.exists():
        return junto_al_nombre
    return con_extension


def _fecha(valor: Any, campo: str) -> date:
    if isinstance(valor, date):
        return valor
    if isinstance(valor, str):
        try:
            return date.fromisoformat(valor)
        except ValueError as exc:
            raise MetadataInvalida(f"{campo} debe tener formato AAAA-MM-DD.") from exc
    raise MetadataInvalida(f"{campo} debe ser una fecha.")


def _fecha_opcional(valor: Any, campo: str) -> date | None:
    """Una fecha opcional vacía o PENDIENTE se guarda como NULL."""
    if valor is None:
        return None
    if isinstance(valor, str):
        texto = valor.strip()
        if not texto or texto.upper() == VALOR_PENDIENTE:
            return None
        valor = texto
    return _fecha(valor, campo)


def _texto_opcional(valor: Any, campo: str) -> str | None:
    """Un texto opcional vacío o PENDIENTE se guarda como NULL."""
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise MetadataInvalida(f"{campo} debe ser texto.")
    texto = valor.strip()
    if not texto or texto.upper() == VALOR_PENDIENTE:
        return None
    return texto


def _contiene_completar(valor: Any) -> bool:
    """Verifica si un valor (o sus sub-valores) contiene COMPLETAR."""
    if isinstance(valor, str):
        return VALOR_COMPLETAR in valor
    if isinstance(valor, dict):
        return any(_contiene_completar(v) for v in valor.values())
    if isinstance(valor, (list, tuple)):
        return any(_contiene_completar(v) for v in valor)
    return False


def cargar_metadata(archivo: Path) -> dict[str, Any]:
    ruta = ruta_metadata(archivo)
    if not ruta.exists():
        raise MetadataInvalida(f"Falta el archivo de metadatos {ruta.name}.")
    try:
        cruda = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise MetadataInvalida(f"No se pudo leer {ruta.name}: {exc}") from exc
    if not isinstance(cruda, dict):
        raise MetadataInvalida("El archivo .meta.yaml debe contener un objeto YAML.")

    # Rechazar cualquier campo con COMPLETAR
    for campo, valor in cruda.items():
        if _contiene_completar(valor):
            raise MetadataInvalida(
                f"El campo '{campo}' contiene '{VALOR_COMPLETAR}'; complete el valor antes de ingestar."
            )

    faltantes = [
        campo
        for campo in ("nivel", "tipo", "titulo")
        if cruda.get(campo) in (None, "")
        or (
            isinstance(cruda.get(campo), str)
            and cruda[campo].strip().upper() == VALOR_PENDIENTE
        )
    ]
    if faltantes:
        raise MetadataInvalida(
            "Faltan campos obligatorios: " + ", ".join(faltantes) + "."
        )
    if cruda.get("verificado") is not True:
        raise MetadataInvalida("verificado debe ser true; la fuente no fue validada.")
    if type(cruda.get("nivel")) is not int or not 1 <= cruda["nivel"] <= 5:
        raise MetadataInvalida("nivel debe ser un entero entre 1 y 5.")
    if cruda["tipo"] not in TIPOS_FUENTE:
        raise MetadataInvalida("tipo no pertenece a la lista permitida.")
    if type(cruda.get("es_prueba")) is not bool:
        raise MetadataInvalida("es_prueba debe ser true o false.")

    metadata = dict(cruda)
    if not isinstance(cruda["titulo"], str) or not cruda["titulo"].strip():
        raise MetadataInvalida("titulo debe ser texto no vacío.")
    metadata["titulo"] = cruda["titulo"].strip()

    # Los campos de identificación y localización son opcionales; PENDIENTE = NULL.
    for campo in (
        "numero",
        "emisor",
        "sigla",
        "tema",
        "postura",
        "url_oficial",
        "archivo",
    ):
        metadata[campo] = _texto_opcional(cruda.get(campo), campo)

    for campo in ("fecha_publicacion", "vigente_desde", "vigente_hasta"):
        metadata[campo] = _fecha_opcional(cruda.get(campo), campo)

    if (
        metadata["vigente_hasta"]
        and metadata["vigente_desde"]
        and metadata["vigente_hasta"] < metadata["vigente_desde"]
    ):
        raise MetadataInvalida("vigente_hasta no puede ser anterior a vigente_desde.")
    return metadata


def extraer_texto(archivo: Path) -> str:
    if archivo.suffix.lower() == ".pdf":
        try:
            reader = PdfReader(str(archivo))
            contenido = "\n\n".join(
                (pagina.extract_text() or "").strip() for pagina in reader.pages
            ).strip()
        except Exception as exc:
            raise ValueError(f"No se pudo leer el PDF: {exc}") from exc
        if not contenido:
            raise ValueError(
                "PDF sin texto extraíble (posible escaneado); no se aplica OCR."
            )
        return contenido
    contenido = archivo.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    if not contenido:
        raise ValueError("El documento no contiene texto.")
    return contenido


def _ventanas(parrafo: str) -> list[str]:
    partes: list[str] = []
    inicio = 0
    while inicio < len(parrafo):
        fin = min(inicio + MAX_FRAGMENTO, len(parrafo))
        partes.append(parrafo[inicio:fin].strip())
        if fin == len(parrafo):
            break
        inicio = fin - SOLAPAMIENTO
    return [parte for parte in partes if parte]


def chunks_fallback(texto: str) -> list[Chunk]:
    """Párrafos de hasta 1200 caracteres, con 150 de solapamiento cuando cabe."""
    parrafos = [p.strip() for p in re.split(r"\n\s*\n", texto.strip()) if p.strip()]
    segmentos = [
        segmento
        for parrafo in parrafos
        for segmento in (_ventanas(parrafo) if len(parrafo) > MAX_FRAGMENTO else [parrafo])
    ]
    textos: list[str] = []
    actual = ""
    for segmento in segmentos:
        if not actual:
            actual = segmento
        elif len(actual) + 2 + len(segmento) <= MAX_FRAGMENTO:
            actual += "\n\n" + segmento
        else:
            textos.append(actual)
            disponible = max(0, MAX_FRAGMENTO - len(segmento) - 2)
            prefijo = actual[-min(SOLAPAMIENTO, disponible) :] if disponible else ""
            actual = (prefijo + "\n\n" + segmento) if prefijo else segmento
    if actual:
        textos.append(actual)
    return [Chunk(f"Fragmento {indice}", valor) for indice, valor in enumerate(textos, 1)]


def _preambulo_o_fallback(texto: str, inicio: int) -> list[Chunk]:
    preambulo = texto[:inicio].strip()
    if not preambulo:
        return []
    if len(preambulo) > MAX_FRAGMENTO:
        ventanas = _ventanas(preambulo)
        return [Chunk(f"Preámbulo (parte {i+1})", v) for i, v in enumerate(ventanas)]
    return [Chunk("Preámbulo", preambulo)]


@dataclass(frozen=True)
class Encabezado:
    """Encabezado de artículo detectado y su relación con el cuerpo vigente."""

    linea: int
    numero: str
    texto: str
    clase: str


def _es_titulo_siguiente(linea: str) -> bool:
    """Una línea que puede ser el título de un encabezado partido en dos."""
    texto = linea.strip()
    if not texto or len(texto) > 140:
        return False
    if not texto[0].isalpha() or texto[0].islower():
        return False
    if texto.endswith((".", ";", ":")):
        return False
    return True


def _es_titulo_mayusculas(texto: str) -> bool:
    letras = [caracter for caracter in texto if caracter.isalpha()]
    return bool(letras) and all(caracter.isupper() for caracter in letras)


def _aceptar_resto(resto: str) -> bool:
    """Valida lo que sigue al número: '.- TÍTULO' o '. TÍTULO EN MAYÚSCULAS'."""
    if re.match(r"^\s*\.\s*-", resto):
        return True
    if re.match(r"^\s*\.\s+", resto):
        titulo = resto.split(".", 1)[1].strip()
        return _es_titulo_mayusculas(titulo)
    return False


def _marcado_anterior(lineas: list[str], indice: int, ventana: int = 6) -> bool:
    """Detecta si el encabezado sigue a una marca TEXTO ANTERIOR/VIGENTE HASTA."""
    bloque = lineas[max(0, indice - ventana) : indice]
    patron = re.compile(
        r"^(?:\(\d+\)\s*)?TEXTO\s+"
        r"(?:ANTERIOR|VIGENTE\s+HASTA(?:\s+EL\s+[\d.]+)?)"
        r"\s*[*.)]*$"
    )
    posicion = None
    for pos, linea in enumerate(bloque):
        if patron.match(linea.strip().upper()):
            posicion = pos
    if posicion is None:
        for pos in range(len(bloque) - 1):
            if (
                bloque[pos].strip().upper() == "TEXTO"
                and re.match(r"^ANTERIOR\b", bloque[pos + 1].strip().upper())
            ):
                posicion = pos + 1
    if posicion is None:
        return False
    return all(
        not linea.strip() or len(linea.strip()) <= 12
        for linea in bloque[posicion + 1 :]
    )


def detectar_encabezados(texto: str) -> list[Encabezado]:
    """Encuentra encabezados de artículo, incluyendo los partidos en dos líneas."""
    lineas = texto.splitlines()
    encabezados: list[Encabezado] = []
    for indice, linea in enumerate(lineas):
        coincidencia = ARTICULO_RE.match(linea)
        if not coincidencia:
            continue
        sufijo = coincidencia.group(2)
        numero = coincidencia.group(1)
        if sufijo:
            numero += f"-{sufijo.upper()}"
        resto = coincidencia.group(3)
        es_encabezado = _aceptar_resto(resto)
        if (
            not es_encabezado
            and not resto.strip()
            and indice + 1 < len(lineas)
            and _es_titulo_siguiente(lineas[indice + 1])
        ):
            es_encabezado = True
        if es_encabezado:
            clase = "anterior" if _marcado_anterior(lineas, indice) else "cuerpo"
            encabezados.append(Encabezado(indice, numero, linea, clase))
    return encabezados


def _clave_articulo(numero: str) -> tuple[int, str]:
    coincidencia = re.fullmatch(r"(\d+)(?:-([A-Z]))?", numero)
    if not coincidencia:
        return (0, numero)
    return (int(coincidencia.group(1)), coincidencia.group(2) or "")


def _marcar_duplicados(encabezados: list[Encabezado]) -> list[Encabezado]:
    """Marca un encabezado repetido cuando después la secuencia continúa.

    El Código Tributario incluye el texto anterior de un artículo sin la marca
    ``TEXTO ANTERIOR`` (por ejemplo, el art. 39 tras la nota del D. Leg. 1533).
    """
    resultado: list[Encabezado] = []
    ultimo_vigente: Encabezado | None = None
    for indice, encabezado in enumerate(encabezados):
        clase = encabezado.clase
        if clase != "anterior" and ultimo_vigente is not None:
            if encabezado.numero == ultimo_vigente.numero:
                siguiente = None
                for candidato in encabezados[indice + 1 :]:
                    if candidato.numero != encabezado.numero:
                        siguiente = candidato
                        break
                if (
                    siguiente is not None
                    and _clave_articulo(siguiente.numero)
                    > _clave_articulo(encabezado.numero)
                ):
                    clase = "anterior"
        nuevo = Encabezado(
            encabezado.linea, encabezado.numero, encabezado.texto, clase
        )
        resultado.append(nuevo)
        if clase != "anterior":
            ultimo_vigente = nuevo
    return resultado


def analizar_estructura(
    texto: str,
) -> tuple[list[Encabezado], list[Encabezado], int, int]:
    """Devuelve encabezados clasificados, los del cuerpo, y los límites de línea."""
    lineas = texto.splitlines()
    encabezados = _marcar_duplicados(detectar_encabezados(texto))
    no_anteriores = [h for h in encabezados if h.clase != "anterior"]

    mejor: list[Encabezado] = []
    actual: list[Encabezado] = []
    for encabezado in no_anteriores:
        if not actual:
            actual = [encabezado]
        elif _clave_articulo(encabezado.numero) > _clave_articulo(
            actual[-1].numero
        ):
            actual.append(encabezado)
        else:
            if len(actual) > len(mejor):
                mejor = actual
            actual = [encabezado]
    if len(actual) > len(mejor):
        mejor = actual
    if len(mejor) < 3:
        mejor = no_anteriores

    inicio = mejor[0].linea if mejor else 0
    fin = len(lineas)
    for indice in range(inicio, len(lineas)):
        if FIN_CUERPO_RE.match(lineas[indice]):
            fin = indice
            break

    finales: list[Encabezado] = []
    for encabezado in encabezados:
        if encabezado.linea < inicio:
            clase = "anterior" if encabezado.clase == "anterior" else "preambulo"
        elif encabezado.linea < fin:
            clase = "anterior" if encabezado.clase == "anterior" else "cuerpo"
        else:
            clase = "anterior" if encabezado.clase == "anterior" else "anexo"
        finales.append(
            Encabezado(encabezado.linea, encabezado.numero, encabezado.texto, clase)
        )

    cuerpo = [h for h in finales if inicio <= h.linea < fin]
    return finales, cuerpo, inicio, fin


def _chunks_de_articulo(contenido: str, referencia_base: str) -> list[Chunk]:
    if len(contenido) <= MAX_FRAGMENTO:
        return [Chunk(referencia_base, contenido)]
    ventanas = _ventanas(contenido)
    if len(ventanas) > 15:
        logging.warning(
            "Artículo %s genera %d partes (>15); revisar chunking.",
            referencia_base,
            len(ventanas),
        )
    return [
        Chunk(
            f"{referencia_base} (parte {i})" if len(ventanas) > 1 else referencia_base,
            ventana,
        )
        for i, ventana in enumerate(ventanas, 1)
    ]


def chunks_por_articulos(texto: str, sigla: str | None = None) -> list[Chunk]:
    lineas = texto.splitlines()
    encabezados, cuerpo, inicio, fin = analizar_estructura(texto)
    if not encabezados or not cuerpo:
        return []

    inicio_texto = sum(len(linea) + 1 for linea in lineas[:inicio])
    chunks = _preambulo_o_fallback(texto, inicio_texto)

    for posicion, encabezado in enumerate(cuerpo):
        fin_articulo = (
            cuerpo[posicion + 1].linea if posicion + 1 < len(cuerpo) else fin
        )
        contenido = "\n".join(lineas[encabezado.linea : fin_articulo]).strip()
        if not contenido:
            continue
        referencia_base = (
            f"{sigla} Art. {encabezado.numero}"
            if sigla
            else f"Art. {encabezado.numero}"
        )
        if encabezado.clase == "anterior":
            referencia_base += " (texto anterior)"
        chunks.extend(_chunks_de_articulo(contenido, referencia_base))

    anexo = "\n".join(lineas[fin:]).strip()
    if anexo:
        partes = chunks_fallback(anexo)
        for indice, parte in enumerate(partes, 1):
            referencia = "Anexo" if len(partes) == 1 else f"Anexo (parte {indice})"
            chunks.append(Chunk(referencia, parte.texto))
    return chunks


def chunks_por_estructura(texto: str) -> list[Chunk]:
    lineas = texto.splitlines()
    cortes = [indice for indice, linea in enumerate(lineas) if ESTRUCTURA_RE.match(linea)]
    if not cortes:
        return []
    chunks = _preambulo_o_fallback(texto, sum(len(l) + 1 for l in lineas[: cortes[0]]))
    for posicion, inicio in enumerate(cortes):
        fin = cortes[posicion + 1] if posicion + 1 < len(cortes) else len(lineas)
        contenido = "\n".join(lineas[inicio:fin]).strip()
        if not contenido:
            continue
        encabezado = re.sub(r"^#{1,6}\s+", "", lineas[inicio]).strip()
        ref = encabezado[:160]
        if len(contenido) > MAX_FRAGMENTO:
            ventanas = _ventanas(contenido)
            for i, ventana in enumerate(ventanas):
                chunks.append(Chunk(f"{ref} (parte {i+1})", ventana))
        else:
            chunks.append(Chunk(ref, contenido))
    return chunks


def fragmentar(texto: str, tipo: str, sigla: str | None = None) -> list[Chunk]:
    chunks = chunks_por_articulos(texto, sigla) if tipo == "norma" else chunks_por_estructura(texto)
    return chunks or chunks_fallback(texto)


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(format(valor, ".10g") for valor in vector) + "]"


def _metadata_json(metadata: dict[str, Any]) -> str:
    return json.dumps(metadata, ensure_ascii=False, default=lambda valor: valor.isoformat())


async def ingestar_corpus(
    ruta: Path,
    conn: AsyncConnection,
    embedding_provider: EmbeddingProvider,
    progreso: Callable[[int, int, dict[str, str]], None] | None = None,
) -> ReporteIngesta:
    """Ingesta por fuente, continúa tras errores y opcionalmente informa progreso."""
    reporte = ReporteIngesta()
    archivos = sorted(
        archivo
        for archivo in ruta.rglob("*")
        if archivo.is_file()
        and archivo.suffix.lower() in {".txt", ".md", ".pdf"}
        and archivo.name != "LEEME.md"
        and "no_usar" not in archivo.parts
    )
    total = len(archivos)
    for numero, archivo in enumerate(archivos, 1):
        def notificar() -> None:
            if progreso is not None:
                progreso(numero, total, reporte.detalles[-1])

        try:
            metadata = cargar_metadata(archivo)
            contenido = extraer_texto(archivo)
            chunks = fragmentar(contenido, metadata["tipo"], metadata.get("sigla"))
            if not chunks:
                raise ValueError("No se pudo generar ningún fragmento.")
            sha256 = hashlib.sha256(archivo.read_bytes()).hexdigest()
        except (OSError, ValueError, MetadataInvalida) as exc:
            reporte.omitir(archivo, str(exc))
            notificar()
            continue

        try:
            async with conn.begin():
                existente = (
                    await conn.execute(
                        text("SELECT id FROM fuente_normativa WHERE sha256 = :sha256"),
                        {"sha256": sha256},
                    )
                ).scalar_one_or_none()
                if existente is not None:
                    # Comparar metadatos existentes con los nuevos
                    row = (
                        await conn.execute(
                            text(
                                """
                                SELECT nivel, tipo, titulo, numero, emisor, sigla,
                                       fecha_publicacion, vigente_desde, vigente_hasta,
                                       url_oficial, tema, postura, es_prueba
                                FROM fuente_normativa WHERE id = :id
                                """
                            ),
                            {"id": existente},
                        )
                    ).mappings().one()

                    metadatos_campos = (
                        "nivel",
                        "tipo",
                        "titulo",
                        "numero",
                        "emisor",
                        "sigla",
                        "fecha_publicacion",
                        "vigente_desde",
                        "vigente_hasta",
                        "url_oficial",
                        "tema",
                        "postura",
                        "es_prueba",
                    )

                    actualizar = False
                    for campo in metadatos_campos:
                        valor_nuevo = metadata.get(campo)
                        valor_bd = row[campo]
                        # Normalizar para comparación
                        if isinstance(valor_nuevo, date):
                            valor_nuevo = valor_nuevo.isoformat()
                        if isinstance(valor_bd, date):
                            valor_bd = valor_bd.isoformat()
                        if valor_nuevo != valor_bd:
                            actualizar = True
                            break

                    if actualizar:
                        # Actualizar fuente_normativa
                        await conn.execute(
                            text(
                                """
                                UPDATE fuente_normativa SET
                                    nivel = :nivel, tipo = :tipo, titulo = :titulo,
                                    numero = :numero, emisor = :emisor, sigla = :sigla,
                                    fecha_publicacion = :fecha_publicacion,
                                    vigente_desde = :vigente_desde,
                                    vigente_hasta = :vigente_hasta,
                                    url_oficial = :url_oficial,
                                    tema = :tema, postura = :postura,
                                    es_prueba = :es_prueba,
                                    metadata = CAST(:metadata AS jsonb)
                                WHERE id = :id
                                """
                            ),
                            {
                                **{campo: metadata.get(campo) for campo in metadatos_campos},
                                "metadata": _metadata_json(metadata),
                                "id": existente,
                            },
                        )
                        # Actualizar nivel denormalizado en fuente_chunk
                        await conn.execute(
                            text("UPDATE fuente_chunk SET nivel = :nivel WHERE fuente_id = :fuente_id"),
                            {"nivel": metadata["nivel"], "fuente_id": existente},
                        )
                        reporte.detalles.append(
                            {
                                "archivo": str(archivo),
                                "estado": "metadatos_actualizados",
                                "motivo": "Campos cambiados en .meta.yaml.",
                                "chunks": "0",
                            }
                        )
                    else:
                        omitidos = int(
                            (
                                await conn.execute(
                                    text(
                                        "SELECT count(*) FROM fuente_chunk WHERE fuente_id = :fuente_id"
                                    ),
                                    {"fuente_id": existente},
                                )
                            ).scalar_one()
                        )
                        reporte.omitir(archivo, "Ya estaba ingestada (sha256).", omitidos)
                    notificar()
                    continue

                embeddings = await embedding_provider.embed([chunk.texto for chunk in chunks])
                fuente_id = (
                    await conn.execute(
                        text(
                            """
                            INSERT INTO fuente_normativa (
                                nivel, tipo, titulo, numero, emisor, sigla,
                                fecha_publicacion, vigente_desde, vigente_hasta,
                                url_oficial, tema, postura, es_prueba, metadata, sha256
                            ) VALUES (
                                :nivel, :tipo, :titulo, :numero, :emisor, :sigla,
                                :fecha_publicacion, :vigente_desde, :vigente_hasta,
                                :url_oficial, :tema, :postura, :es_prueba,
                                CAST(:metadata AS jsonb), :sha256
                            ) RETURNING id
                            """
                        ),
                        {
                            **{
                                campo: metadata.get(campo)
                                for campo in (
                                    "nivel",
                                    "tipo",
                                    "titulo",
                                    "numero",
                                    "emisor",
                                    "sigla",
                                    "fecha_publicacion",
                                    "vigente_desde",
                                    "vigente_hasta",
                                    "url_oficial",
                                    "tema",
                                    "postura",
                                    "es_prueba",
                                )
                            },
                            "metadata": _metadata_json(metadata),
                            "sha256": sha256,
                        },
                    )
                ).scalar_one()
                for ordinal, (chunk, embedding) in enumerate(zip(chunks, embeddings, strict=True), 1):
                    await conn.execute(
                        text(
                            """
                            INSERT INTO fuente_chunk (
                                fuente_id, ordinal, referencia, texto, nivel,
                                embedding, embedding_model
                            ) VALUES (
                                :fuente_id, :ordinal, :referencia, :texto, :nivel,
                                CAST(:embedding AS vector), :embedding_model
                            )
                            """
                        ),
                        {
                            "fuente_id": fuente_id,
                            "ordinal": ordinal,
                            "referencia": chunk.referencia,
                            "texto": chunk.texto,
                            "nivel": metadata["nivel"],
                            "embedding": _vector_literal(embedding),
                            "embedding_model": embedding_provider.model,
                        },
                    )
            reporte.fuentes_ingestadas += 1
            reporte.chunks_ingestados += len(chunks)
            reporte.detalles.append(
                {
                    "archivo": str(archivo),
                    "estado": "ingestada",
                    "motivo": f"{len(chunks)} chunks.",
                    "chunks": str(len(chunks)),
                }
            )
        except Exception as exc:
            reporte.fallar(archivo, str(exc), len(chunks))
        notificar()
    return reporte
