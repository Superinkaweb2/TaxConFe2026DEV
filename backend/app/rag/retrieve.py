"""Recuperación híbrida, fusión RRF, vigencia y conflicto determinista."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import settings
from app.rag.providers.base import EmbeddingProvider, ProveedorError

NIVEL_ETIQUETAS = {
    0: "Documento propio · no oficial",
    1: "Norma vigente",
    2: "Informe u oficio SUNAT",
    3: "RTF de observancia obligatoria",
    4: "Otra RTF o casación",
    5: "Boletín u opinión no citable",
}


@dataclass(frozen=True)
class Fragmento:
    id: int
    fragmento_id: str
    fuente_id: UUID
    nivel: int
    tipo: str
    titulo: str
    numero: str | None
    sigla: str | None
    referencia: str | None
    texto: str
    url_oficial: str | None
    es_prueba: bool
    tema: str | None
    postura: str | None
    vigente_desde: date | None
    vigente_hasta: date | None
    score: float
    similitud: float | None
    coincidencia_lexica: bool
    origen: str = "corpus"
    # Solo para fragmentos del archivo del chat: tablas leídas con pandas.
    datos: dict | None = None


@dataclass(frozen=True)
class Recuperacion:
    fragmentos: list[Fragmento]
    conflicto: bool = False
    motivo_abstencion: str | None = None
    # Respuesta determinista de la vía web (enlace o cronograma) que no nace
    # de un chunk del corpus ni llama al LLM. Ver app.rag.service.
    respuesta_directa: dict[str, Any] | None = None


def _campos() -> str:
    return """
        c.id, c.fuente_id, c.referencia, c.texto, c.nivel,
        f.tipo, f.titulo, f.numero, f.sigla, f.url_oficial, f.es_prueba,
        f.tema, f.postura, f.vigente_desde, f.vigente_hasta, f.citable
    """


def _filtro_prueba() -> str:
    if settings.rag_incluir_prueba:
        return ""
    return " AND f.es_prueba = false"


def _fragmento(
    row: dict[str, Any],
    similitud: float | None,
    coincidencia_lexica: bool,
) -> Fragmento:
    return Fragmento(
        id=int(row["id"]),
        fragmento_id="",
        fuente_id=row["fuente_id"],
        nivel=int(row["nivel"]),
        tipo=row["tipo"],
        titulo=row["titulo"],
        numero=row["numero"],
        sigla=row["sigla"],
        referencia=row["referencia"],
        texto=row["texto"],
        url_oficial=row["url_oficial"],
        es_prueba=bool(row["es_prueba"]),
        tema=row["tema"],
        postura=row["postura"],
        vigente_desde=row["vigente_desde"],
        vigente_hasta=row["vigente_hasta"],
        score=0.0,
        similitud=similitud,
        coincidencia_lexica=coincidencia_lexica,
    )


async def _busqueda_vectorial(
    engine: AsyncEngine, pregunta_vector: str, modelo: str
) -> list[Fragmento]:
    async with engine.connect() as conn:
        filas = (
            (
                await conn.execute(
                    text(
                        f"""
                        SELECT {_campos()},
                            1 - (c.embedding <=> CAST(:embedding AS vector)) AS similitud
                        FROM fuente_chunk c
                        JOIN fuente_normativa f ON f.id = c.fuente_id
                        WHERE c.embedding IS NOT NULL AND c.embedding_model = :modelo
                        {_filtro_prueba()}
                        ORDER BY c.embedding <=> CAST(:embedding AS vector), c.id
                        LIMIT 30
                        """
                    ),
                    {"embedding": pregunta_vector, "modelo": modelo},
                )
            )
            .mappings()
            .all()
        )
    return [
        _fragmento(dict(fila), float(fila["similitud"]), False)
        for fila in filas
        if fila["similitud"] is not None
    ]


async def _busqueda_lexica(
    engine: AsyncEngine, pregunta: str
) -> list[Fragmento]:
    async with engine.connect() as conn:
        filas = (
            (
                await conn.execute(
                    text(
                        f"""
                        WITH consulta AS (
                            SELECT websearch_to_tsquery(
                                'spanish', public.immutable_unaccent(:pregunta)
                            ) AS q
                        )
                        SELECT {_campos()}, ts_rank(c.tsv, consulta.q) AS rank
                        FROM fuente_chunk c
                        JOIN fuente_normativa f ON f.id = c.fuente_id
                        CROSS JOIN consulta
                        WHERE c.tsv @@ consulta.q
                        {_filtro_prueba()}
                        ORDER BY rank DESC, c.id
                        LIMIT 30
                        """
                    ),
                    {"pregunta": pregunta},
                )
            )
            .mappings()
            .all()
        )
    return [_fragmento(dict(fila), None, True) for fila in filas]


def _vigente(fragmento: Fragmento, fecha: date) -> bool:
    # Las fechas son opcionales: NULL no acota la vigencia; solo las fechas
    # informadas pueden excluir una fuente por anterior o posterior al periodo.
    if fragmento.vigente_desde is not None and fragmento.vigente_desde > fecha:
        return False
    return fragmento.vigente_hasta is None or fecha < fragmento.vigente_hasta


def _seleccionar_para_contexto(
    fragmentos: list[Fragmento], limite: int = 8, max_por_fuente: int = 1
) -> list[Fragmento]:
    """Recorta por relevancia y limita fragmentos por fuente para diversificar."""
    ordenados = sorted(fragmentos, key=lambda item: (-item.score, item.id))
    mejores: list[Fragmento] = []
    elegidos: set[int] = set()
    por_fuente: dict[UUID, int] = {}
    for fragmento in ordenados:
        if len(mejores) >= limite:
            break
        if por_fuente.get(fragmento.fuente_id, 0) >= max_por_fuente:
            continue
        mejores.append(fragmento)
        elegidos.add(fragmento.id)
        por_fuente[fragmento.fuente_id] = (
            por_fuente.get(fragmento.fuente_id, 0) + 1
        )
    if len(mejores) < limite:
        # Si la diversidad no llena el cupo, se completa con los siguientes.
        for fragmento in ordenados:
            if len(mejores) >= limite:
                break
            if fragmento.id not in elegidos:
                mejores.append(fragmento)
                elegidos.add(fragmento.id)
    return [
        replace(fragmento, fragmento_id=f"F{indice}")
        for indice, fragmento in enumerate(
            sorted(mejores, key=lambda item: (item.nivel, -item.score, item.id)), 1
        )
    ]


def _hay_conflicto(fragmentos: list[Fragmento]) -> bool:
    for indice, primero in enumerate(fragmentos):
        if not primero.tema or not primero.postura:
            continue
        for segundo in fragmentos[indice + 1 :]:
            if (
                primero.fuente_id != segundo.fuente_id
                and primero.tema == segundo.tema
                and primero.postura != segundo.postura
                and segundo.postura
            ):
                return True
    return False


async def recuperar(
    engine: AsyncEngine,
    pregunta: str,
    fecha_referencia: date,
    embedding_provider: EmbeddingProvider,
    min_similarity: float | None = None,
) -> Recuperacion:
    """Ejecuta ambas búsquedas; si el proveedor de embeddings falla, usa solo léxica."""
    try:
        embeddings = await embedding_provider.embed([pregunta])
        vector = "[" + ",".join(format(valor, ".10g") for valor in embeddings[0]) + "]"
    except ProveedorError:
        # Con Ollama caído todavía se puede recuperar por texto y responder en
        # modo extractivo con fragmentos literales de la base de datos.
        vector = None

    if vector is None:
        vectoriales = []
        lexicos = await _busqueda_lexica(engine, pregunta)
    else:
        vectoriales, lexicos = await asyncio.gather(
            _busqueda_vectorial(engine, vector, embedding_provider.model),
            _busqueda_lexica(engine, pregunta),
        )

    por_id: dict[int, Fragmento] = {}
    scores: dict[int, float] = {}
    for resultados in (vectoriales, lexicos):
        for rango, fragmento in enumerate(resultados, 1):
            scores[fragmento.id] = scores.get(fragmento.id, 0.0) + 1.0 / (60 + rango)
            anterior = por_id.get(fragmento.id)
            if anterior is None:
                por_id[fragmento.id] = fragmento
            else:
                por_id[fragmento.id] = replace(
                    anterior,
                    similitud=anterior.similitud
                    if anterior.similitud is not None
                    else fragmento.similitud,
                    coincidencia_lexica=anterior.coincidencia_lexica
                    or fragmento.coincidencia_lexica,
                )

    umbral = settings.rag_min_similarity if min_similarity is None else min_similarity
    vigentes = [
        replace(por_id[chunk_id], score=score)
        for chunk_id, score in scores.items()
        if por_id[chunk_id].nivel <= 4
        and _vigente(por_id[chunk_id], fecha_referencia)
    ]
    if not vigentes:
        return Recuperacion([], motivo_abstencion="SIN_FRAGMENTOS")
    # Los fragmentos sin evidencia no llegan al modelo ni pueden crear un
    # conflicto espurio solo por aparecer en el top vectorial.
    con_evidencia = [
        fragmento
        for fragmento in vigentes
        if fragmento.coincidencia_lexica
        or (fragmento.similitud is not None and fragmento.similitud >= umbral)
    ]
    if not con_evidencia:
        return Recuperacion([], motivo_abstencion="EVIDENCIA_BAJA")

    ordenados = _seleccionar_para_contexto(con_evidencia)
    return Recuperacion(ordenados, conflicto=_hay_conflicto(ordenados))
