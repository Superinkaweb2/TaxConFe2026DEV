"""Tests para actualización de metadatos en ingestar_corpus.py (T4.8b)."""

import asyncio
import hashlib
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.rag.ingest import ingestar_corpus
from app.rag.providers.fake import FakeEmbeddingProvider


def _metadata_base(
    nivel: int = 1,
    tipo: str = "norma",
    titulo: str = "Documento de prueba",
    numero: str = "TEST-001",
    emisor: str = "Emisor",
    sigla: str = "TEST",
    url_oficial: str = "PENDIENTE",
    verificado: str = "true",
    **extras,
) -> str:
    base = f"""nivel: {nivel}
tipo: {tipo}
titulo: "{titulo}"
numero: "{numero}"
emisor: "{emisor}"
sigla: "{sigla}"
fecha_publicacion: 2023-01-01
vigente_desde: 2023-01-01
url_oficial: {url_oficial}
es_prueba: false
verificado: {verificado}
"""
    for k, v in extras.items():
        base += f"{k}: {v}\n"
    return base


class TestMetadataUpdate:
    """Tests para actualización de metadatos cuando sha256 ya existe."""

    @pytest.mark.asyncio
    async def test_actualiza_nivel_y_tipo(self, tmp_path: Path) -> None:
        """Si cambian nivel/tipo en .meta.yaml, se actualizan en BD."""
        doc = tmp_path / "doc.txt"
        doc.write_text("Artículo 1. Texto de prueba para la norma.", encoding="utf-8")

        # Primera ingesta: nivel 1
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(_metadata_base(nivel=1, tipo="norma", verificado="true"), encoding="utf-8")

        engine = create_async_engine(settings.database_url_owner)
        proveedor = FakeEmbeddingProvider()
        try:
            async with engine.connect() as conn:
                r1 = await ingestar_corpus(tmp_path, conn, proveedor)
            assert r1.fuentes_ingestadas == 1

            # Verificar nivel 1 en BD
            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        text("SELECT id, nivel, tipo FROM fuente_normativa WHERE sha256 = :sha"),
                        {"sha": hashlib.sha256(doc.read_bytes()).hexdigest()},
                    )
                ).mappings().one()
                assert row["nivel"] == 1
                assert row["tipo"] == "norma"
                fuente_id = row["id"]

                # Verificar nivel denormalizado en chunks
                row = (
                    await conn.execute(
                        text("SELECT nivel FROM fuente_chunk WHERE fuente_id = :fid"),
                        {"fid": fuente_id},
                    )
                ).mappings().one()
                assert row["nivel"] == 1

            # Segunda ingesta: cambiar nivel a 3 y tipo a rtf_observancia
            meta.write_text(_metadata_base(nivel=3, tipo="rtf_observancia", verificado="true"), encoding="utf-8")

            async with engine.connect() as conn:
                r2 = await ingestar_corpus(tmp_path, conn, proveedor)
            # Debe reportar actualización, no omisión
            assert any(d["estado"] == "metadatos_actualizados" for d in r2.detalles)
            assert r2.fuentes_ingestadas == 0
            assert r2.fuentes_omitidas == 0

            # Verificar nivel 3 en BD
            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        text("SELECT id, nivel, tipo FROM fuente_normativa WHERE sha256 = :sha"),
                        {"sha": hashlib.sha256(doc.read_bytes()).hexdigest()},
                    )
                ).mappings().one()
                assert row["nivel"] == 3
                assert row["tipo"] == "rtf_observancia"
                fuente_id = row["id"]

                # Verificar nivel denormalizado en chunks
                rows = (
                    await conn.execute(
                        text("SELECT nivel FROM fuente_chunk WHERE fuente_id = :fid"),
                        {"fid": fuente_id},
                    )
                ).mappings().all()
                assert all(r["nivel"] == 3 for r in rows)
        finally:
            # Limpiar
            async with engine.begin() as conn:
                sha = hashlib.sha256(doc.read_bytes()).hexdigest()
                await conn.execute(
                    text(
                        "DELETE FROM fuente_chunk WHERE fuente_id IN "
                        "(SELECT id FROM fuente_normativa WHERE sha256 = :sha)"
                    ),
                    {"sha": sha},
                )
                await conn.execute(
                    text("DELETE FROM fuente_normativa WHERE sha256 = :sha"),
                    {"sha": sha},
                )
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_no_actualiza_si_iguales(self, tmp_path: Path) -> None:
        """Si metadatos no cambian, omite (comportamiento original)."""
        doc = tmp_path / "doc.txt"
        doc.write_text("Artículo 1. Texto de prueba.", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(_metadata_base(verificado="true"), encoding="utf-8")

        engine = create_async_engine(settings.database_url_owner)
        proveedor = FakeEmbeddingProvider()
        try:
            async with engine.connect() as conn:
                r1 = await ingestar_corpus(tmp_path, conn, proveedor)
            assert r1.fuentes_ingestadas == 1

            # Segunda ingesta con mismos metadatos
            async with engine.connect() as conn:
                r2 = await ingestar_corpus(tmp_path, conn, proveedor)
            assert r2.fuentes_ingestadas == 0
            assert r2.fuentes_omitidas == 1
            assert any("Ya estaba ingestada" in d["motivo"] for d in r2.detalles)
        finally:
            async with engine.begin() as conn:
                sha = hashlib.sha256(doc.read_bytes()).hexdigest()
                await conn.execute(
                    text(
                        "DELETE FROM fuente_chunk WHERE fuente_id IN "
                        "(SELECT id FROM fuente_normativa WHERE sha256 = :sha)"
                    ),
                    {"sha": sha},
                )
                await conn.execute(
                    text("DELETE FROM fuente_normativa WHERE sha256 = :sha"),
                    {"sha": sha},
                )
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_actualiza_campos_opcionales(self, tmp_path: Path) -> None:
        """Actualiza tema, postura, sigla, url_oficial, etc."""
        doc = tmp_path / "doc.txt"
        doc.write_text("Artículo 1. Texto.", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(_metadata_base(verificado="true"), encoding="utf-8")

        engine = create_async_engine(settings.database_url_owner)
        proveedor = FakeEmbeddingProvider()
        try:
            async with engine.connect() as conn:
                await ingestar_corpus(tmp_path, conn, proveedor)

            # Cambiar campos opcionales
            meta.write_text(
                _metadata_base(
                    sigla="NEW",
                    tema="nuevo tema",
                    postura="nueva postura",
                    url_oficial="https://nuevo.com",
                    verificado="true",
                ),
                encoding="utf-8",
            )

            async with engine.connect() as conn:
                r = await ingestar_corpus(tmp_path, conn, proveedor)
            assert any(d["estado"] == "metadatos_actualizados" for d in r.detalles)

            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        text("SELECT sigla, tema, postura, url_oficial FROM fuente_normativa WHERE sha256 = :sha"),
                        {"sha": hashlib.sha256(doc.read_bytes()).hexdigest()},
                    )
                ).mappings().one()
                assert row["sigla"] == "NEW"
                assert row["tema"] == "nuevo tema"
                assert row["postura"] == "nueva postura"
                assert row["url_oficial"] == "https://nuevo.com"
        finally:
            async with engine.begin() as conn:
                sha = hashlib.sha256(doc.read_bytes()).hexdigest()
                await conn.execute(
                    text(
                        "DELETE FROM fuente_chunk WHERE fuente_id IN "
                        "(SELECT id FROM fuente_normativa WHERE sha256 = :sha)"
                    ),
                    {"sha": sha},
                )
                await conn.execute(
                    text("DELETE FROM fuente_normativa WHERE sha256 = :sha"),
                    {"sha": sha},
                )
            await engine.dispose()