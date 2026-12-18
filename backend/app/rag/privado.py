"""Recuperación privada, de solo lectura, de fragmentos del archivo del chat.

Exige `empresa_id + owner_id + conversacion_id + upload_id`. Nunca lee
`fuente_chunk`: los fragmentos ajenos al corpus viven en su propia tabla.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.rag.providers.base import EmbeddingProvider
from app.rag.retrieve import Fragmento, Recuperacion
from app.rag.validate import normalizar

MAX_FRAGMENTOS = 5


@dataclass(frozen=True)
class ArchivosContexto:
    empresa_id: UUID
    owner_id: UUID
    conversacion_id: UUID
    upload_ids: tuple[UUID, ...] = ()

    def parametros(self) -> dict:
        return {
            "empresa_id": self.empresa_id,
            "owner_id": self.owner_id,
            "conversacion_id": self.conversacion_id,
            "ids": list(self.upload_ids) or None,
        }


def _fragmento(row: dict, score: float) -> Fragmento:
    texto = row["texto"]
    if not texto and row["datos"] is not None:
        texto = json.dumps(row["datos"], ensure_ascii=False)
    return Fragmento(
        id=int(row["id"]),
        fragmento_id="",
        fuente_id=row["upload_id"],
        nivel=0,
        tipo=row["tipo"],
        titulo="Documento propio · no oficial",
        numero=None,
        sigla=None,
        referencia=row["referencia"],
        texto=texto or "",
        url_oficial=None,
        es_prueba=False,
        tema=None,
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=score,
        similitud=score,
        coincidencia_lexica=False,
        origen="archivo",
        datos=row["datos"],
    )


async def recuperar_privado(
    engine: AsyncEngine,
    pregunta: str,
    embeddings: EmbeddingProvider,
    contexto: ArchivosContexto,
    vector: list[float] | None = None,
) -> Recuperacion:
    if vector is None:
        try:
            vector = (await embeddings.embed([pregunta]))[0]
        except Exception:
            vector = None
    literal = (
        "[" + ",".join(format(float(valor), ".10g") for valor in vector) + "]"
        if vector is not None
        else None
    )
    filtro = """
        p.empresa_id = :empresa_id
        AND p.owner_id = :owner_id
        AND p.conversacion_id = :conversacion_id
        AND a.estado = 'listo'
        AND (CAST(:ids AS uuid[]) IS NULL OR p.upload_id = ANY(CAST(:ids AS uuid[])))
    """
    columnas = """
        p.id, p.upload_id, p.ordinal, p.tipo, p.referencia, p.texto, p.datos
    """
    async with engine.connect() as conn:
        async with conn.begin():
            await conn.execute(
                text(
                    f"SET LOCAL app.empresa_ids = '{contexto.empresa_id}'"
                )
            )
            await conn.execute(
                text(f"SET LOCAL app.usuario_id = '{contexto.owner_id}'")
            )
            params = contexto.parametros()
            vectoriales: list[dict] = []
            if literal is not None:
                vectoriales = list(
                    (
                        await conn.execute(
                            text(
                                f"""
                                SELECT {columnas},
                                    1 - (p.embedding <=> CAST(:embedding AS vector)) AS sim
                                FROM fragmento_privado p
                                JOIN archivo_subido a ON a.id = p.upload_id
                                WHERE {filtro} AND p.embedding IS NOT NULL
                                ORDER BY p.embedding <=> CAST(:embedding AS vector), p.id
                                LIMIT 10
                                """
                            ),
                            {**params, "embedding": literal},
                        )
                    )
                    .mappings()
                    .all()
                )
            lexicos = list(
                (
                    await conn.execute(
                        text(
                            f"""
                            WITH q AS (
                                SELECT websearch_to_tsquery(
                                    'spanish', public.immutable_unaccent(:pregunta)
                                ) AS consulta
                            )
                            SELECT {columnas}, ts_rank(p.tsv, q.consulta) AS rank
                            FROM fragmento_privado p
                            JOIN archivo_subido a ON a.id = p.upload_id
                            CROSS JOIN q
                            WHERE {filtro}
                              AND websearch_to_tsquery(
                                  'spanish', public.immutable_unaccent(:pregunta)
                              ) @@ p.tsv
                            ORDER BY rank DESC, p.id
                            LIMIT 10
                            """
                        ),
                        {**params, "pregunta": normalizar(pregunta)},
                    )
                )
                .mappings()
                .all()
            )

    scores: dict[int, float] = {}
    filas: dict[int, dict] = {}
    for fila in vectoriales:
        indice = int(fila["id"])
        filas[indice] = dict(fila)
        scores[indice] = scores.get(indice, 0.0) + 1.0 / (1 + len(scores) / 2)
    for fila in lexicos:
        indice = int(fila["id"])
        filas[indice] = dict(fila)
        scores[indice] = scores.get(indice, 0.0) + 0.5
    ordenados = sorted(filas, key=lambda indice: (-scores[indice], indice))
    fragmentos = [
        _fragmento(filas[indice], scores[indice])
        for indice in ordenados[:MAX_FRAGMENTOS]
    ]
    if not fragmentos:
        return Recuperacion([], motivo_abstencion="SIN_ARCHIVO")
    return Recuperacion(fragmentos)
