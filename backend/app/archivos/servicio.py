"""Orquestación de la fase C: recibir, escanear, extraer y caducar."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.archivos.almacenamiento import AlmacenamientoArchivos
from app.archivos.extraccion import extraer
from app.archivos.scan import ProveedorEscaneo, ResultadoEscaneo
from app.rag.providers.base import EmbeddingProvider


@dataclass(frozen=True)
class ServicioArchivos:
    almacen: AlmacenamientoArchivos
    escaneador: ProveedorEscaneo
    embeddings: EmbeddingProvider

    async def guardar(self, clave: str, origen: BinaryIO | Path) -> None:
        await self.almacen.guardar(clave, origen)

    async def escanear(self, clave: str) -> ResultadoEscaneo:
        return await self.escaneador.escanear(clave)

    async def extraer_e_indexar(
        self,
        session: AsyncSession,
        *,
        upload_id: UUID,
        empresa_id: UUID,
        owner_id: UUID,
        conversacion_id: UUID,
        clave: str,
        extension: str,
    ) -> int:
        datos = bytearray()
        async for bloque in self.almacen.leer(clave):
            datos.extend(bloque)
        fragmentos = await asyncio.to_thread(extraer, bytes(datos), extension)
        textos = [
            fragmento.texto or json.dumps(fragmento.datos, ensure_ascii=False)
            for fragmento in fragmentos
        ]
        vectores: list[list[float]] = []
        if textos:
            vectores = list(await self.embeddings.embed(textos))
        modelo = str(getattr(self.embeddings, "model", "") or "desconocido")
        for indice, fragmento in enumerate(fragmentos):
            vector = (
                _vector_literal(vectores[indice])
                if indice < len(vectores) and len(vectores[indice]) == 768
                else None
            )
            await session.execute(
                text(
                    """
                    INSERT INTO fragmento_privado (
                        empresa_id, owner_id, conversacion_id, upload_id,
                        ordinal, tipo, referencia, texto, datos, embedding,
                        embedding_model
                    ) VALUES (
                        :empresa_id, :owner_id, :conversacion_id, :upload_id,
                        :ordinal, :tipo, :referencia, :texto,
                        CAST(:datos AS jsonb),
                        CAST(:embedding AS vector), :embedding_model
                    )
                    """
                ),
                {
                    "empresa_id": empresa_id,
                    "owner_id": owner_id,
                    "conversacion_id": conversacion_id,
                    "upload_id": upload_id,
                    "ordinal": fragmento.ordinal,
                    "tipo": fragmento.tipo,
                    "referencia": fragmento.referencia,
                    "texto": fragmento.texto,
                    "datos": json.dumps(fragmento.datos, ensure_ascii=False)
                    if fragmento.datos is not None
                    else None,
                    "embedding": vector,
                    "embedding_model": modelo,
                },
            )
        return len(fragmentos)

    async def borrar_contenido(
        self, session: AsyncSession, *, upload_id: UUID, clave: str
    ) -> None:
        """Borra con la sesión RLS del solicitante, nunca con el rol dueño."""
        await session.execute(
            text("DELETE FROM fragmento_privado WHERE upload_id = :upload_id"),
            {"upload_id": upload_id},
        )
        await session.execute(
            text(
                """
                UPDATE archivo_subido
                SET contenido_borrado_en = now(), actualizado_en = now()
                WHERE id = :upload_id AND contenido_borrado_en IS NULL
                """
            ),
            {"upload_id": upload_id},
        )
        await self.almacen.borrar(clave)


def sha256_de_archivo(ruta: Path) -> str:
    digest = hashlib.sha256()
    with ruta.open("rb") as archivo:
        while bloque := archivo.read(1024 * 1024):
            digest.update(bloque)
    return digest.hexdigest()


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(format(float(valor), ".10g") for valor in vector) + "]"
