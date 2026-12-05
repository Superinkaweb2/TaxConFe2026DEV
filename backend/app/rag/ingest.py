"""Ingesta del corpus: metadatos humanos, chunking estructural y embeddings."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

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
CAMPOS_OBLIGATORIOS = (
    "nivel",
    "tipo",
    "titulo",
    "numero",
    "emisor",
    "fecha_publicacion",
    "vigente_desde",
    "url_oficial",
    "es_prueba",
    "verificado",
)

VALOR_PENDIENTE = "PENDIENTE"
VALOR_COMPLETAR = "COMPLETAR"
# Encabezado de artículo: "Artículo N.-", "Art. N.-", "Articulo N.-" al inicio de línea,
# seguido obligatoriamente de ".-" (punto-guion) que marca el título del artículo.
# Admite sufijos como "-A", "°" al número. Puede precederse de nota al pie "(55) ".
# No coincide con "artículo 10 del Reglamento" ni "Para efecto del artículo 19".
ARTICULO_RE = re.compile(r"^\s*(?:\(\d+\)\s*)?(?:Artículo|Articulo|Art\.?)\s+(\d+(?:[-\u00b0][A-Za-z]|[A-Za-z]?)?)\.\-", re.I)
ESTRUCTURA_RE = re.compile(
    r"^\s*(?:#{1,6}\s+.+|Considerando\b.*|Conclusiones\b.*|\d+(?:\.\d+)*[.)]\s+.+)",
    re.I,
)
MAX_FRAGMENTO = 1200
SOLAPAMIENTO = 150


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
            {"archivo": str(archivo), "estado": "omitida", "motivo": motivo}
        )

    def fallar(self, archivo: Path, motivo: str, chunks: int = 0) -> None:
        self.fuentes_fallidas += 1
        self.chunks_fallidos += chunks
        self.detalles.append(
            {"archivo": str(archivo), "estado": "fallida", "motivo": motivo}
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

    faltantes = [campo for campo in CAMPOS_OBLIGATORIOS if cruda.get(campo) in (None, "")]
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
    for campo in ("titulo", "numero", "emisor", "url_oficial"):
        if not isinstance(cruda[campo], str) or not cruda[campo].strip():
            raise MetadataInvalida(f"{campo} debe ser texto no vacío.")
        valor = cruda[campo].strip()
        # PENDIENTE en url_oficial se guarda como NULL
        if campo == "url_oficial" and valor.upper() == VALOR_PENDIENTE:
            metadata[campo] = None
        else:
            metadata[campo] = valor
    for campo in ("sigla", "tema", "postura"):
        valor = cruda.get(campo)
        if valor is not None and not isinstance(valor, str):
            raise MetadataInvalida(f"{campo} debe ser texto.")
        metadata[campo] = valor.strip() if isinstance(valor, str) else None
    for campo in ("fecha_publicacion", "vigente_desde"):
        metadata[campo] = _fecha(cruda[campo], campo)
    metadata["vigente_hasta"] = (
        _fecha(cruda["vigente_hasta"], "vigente_hasta")
        if cruda.get("vigente_hasta") not in (None, "")
        else None
    )
    if metadata["vigente_hasta"] and metadata["vigente_hasta"] < metadata["vigente_desde"]:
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


def chunks_por_articulos(texto: str, sigla: str | None = None) -> list[Chunk]:
    lineas = texto.splitlines()
    encabezados = [
        (indice, ARTICULO_RE.match(linea))
        for indice, linea in enumerate(lineas)
        if ARTICULO_RE.match(linea)
    ]
    if not encabezados:
        return []
    chunks = _preambulo_o_fallback(texto, sum(len(l) + 1 for l in lineas[: encabezados[0][0]]))
    for posicion, (inicio, coincidencia) in enumerate(encabezados):
        fin = encabezados[posicion + 1][0] if posicion + 1 < len(encabezados) else len(lineas)
        contenido = "\n".join(lineas[inicio:fin]).strip()
        if not contenido or coincidencia is None:
            continue
        numero = coincidencia.group(1)
        referencia_base = f"Art. {numero}"
        if sigla:
            referencia_base = f"{sigla} {referencia_base}"
        # Si el artículo es muy largo, dividirlo en ventanas con solapamiento
        if len(contenido) > MAX_FRAGMENTO:
            ventanas = _ventanas(contenido)
            if len(ventanas) > 15:
                logging.warning(
                    "Artículo %s genera %d partes (>15); revisar chunking.",
                    referencia_base, len(ventanas)
                )
            for i, ventana in enumerate(ventanas):
                ref = f"{referencia_base} (parte {i+1})" if len(ventanas) > 1 else referencia_base
                chunks.append(Chunk(ref, ventana))
        else:
            chunks.append(Chunk(referencia_base, contenido))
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
) -> ReporteIngesta:
    """Ingesta cada documento en su propia transacción y continúa tras errores."""
    reporte = ReporteIngesta()
    archivos = sorted(
        archivo
        for archivo in ruta.rglob("*")
        if archivo.is_file()
        and archivo.suffix.lower() in {".txt", ".md", ".pdf"}
        and archivo.name != "LEEME.md"
        and "no_usar" not in archivo.parts
    )
    for archivo in archivos:
        try:
            metadata = cargar_metadata(archivo)
            contenido = extraer_texto(archivo)
            chunks = fragmentar(contenido, metadata["tipo"], metadata.get("sigla"))
            if not chunks:
                raise ValueError("No se pudo generar ningún fragmento.")
            sha256 = hashlib.sha256(archivo.read_bytes()).hexdigest()
        except (OSError, ValueError, MetadataInvalida) as exc:
            reporte.omitir(archivo, str(exc))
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
                }
            )
        except Exception as exc:
            reporte.fallar(archivo, str(exc), len(chunks))
    return reporte
