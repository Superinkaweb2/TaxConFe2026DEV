import asyncio
import hashlib
from pathlib import Path
from uuid import uuid4

from pypdf import PdfWriter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.rag.ingest import (
    MAX_FRAGMENTO,
    SOLAPAMIENTO,
    cargar_metadata,
    chunks_fallback,
    chunks_por_articulos,
    extraer_texto,
    ingestar_corpus,
    MetadataInvalida,
)
from app.rag.providers.fake import FakeEmbeddingProvider


def _metadata(
    nivel: int = 1,
    tipo: str = "norma",
    verificado: str = "true",
    vigente_hasta: str = "",
) -> str:
    return f"""nivel: {nivel}
tipo: {tipo}
titulo: "[PRUEBA] Documento ficticio; no es norma real"
numero: "PRUEBA-{uuid4()}"
emisor: "Emisor ficticio"
sigla: "IVE"
fecha_publicacion: 2026-01-01
vigente_desde: 2026-01-01
{vigente_hasta}
url_oficial: "https://example.test/prueba"
tema: "prueba"
es_prueba: true
verificado: {verificado}
"""


def test_chunking_por_articulo_con_sigla() -> None:
    texto = (
        "Artículo 1.- Objeto\nContenido primero.\n\n"
        "Art. 2.- Alcance\nContenido segundo.\n"
        "Artículo 3.- Cierre\nContenido tercero."
    )
    chunks = chunks_por_articulos(texto, "IVE")

    assert [chunk.referencia for chunk in chunks] == [
        "IVE Art. 1",
        "IVE Art. 2",
        "IVE Art. 3",
    ]
    assert chunks[1].texto.startswith("Art. 2.- Alcance")
    assert "Contenido tercero" in chunks[2].texto


def test_chunking_fallback_respeta_tamano_y_solapamiento() -> None:
    texto = "a" * 1300 + "\n\n" + "párrafo corto de prueba"
    chunks = chunks_fallback(texto)

    assert all(len(chunk.texto) <= MAX_FRAGMENTO for chunk in chunks)
    assert [chunk.referencia for chunk in chunks] == [
        f"Fragmento {indice}" for indice in range(1, len(chunks) + 1)
    ]
    assert chunks[1].texto.startswith("a" * SOLAPAMIENTO)


def test_rechaza_metadata_ausente_o_no_verificada(tmp_path: Path) -> None:
    sin_meta = tmp_path / "sin_meta.txt"
    sin_meta.write_text("Documento ficticio", encoding="utf-8")
    try:
        cargar_metadata(sin_meta)
        raise AssertionError("Debió rechazar la fuente sin metadatos")
    except MetadataInvalida as exc:
        assert "Falta" in str(exc)

    no_verificada = tmp_path / "no_verificada.txt"
    no_verificada.write_text("Documento ficticio", encoding="utf-8")
    no_verificada.with_suffix(".meta.yaml").write_text(
        _metadata(verificado="false"), encoding="utf-8"
    )
    try:
        cargar_metadata(no_verificada)
        raise AssertionError("Debió rechazar la fuente no verificada")
    except MetadataInvalida as exc:
        assert "verificado" in str(exc)


def test_pdf_escaneado_se_rechaza_sin_ocr(tmp_path: Path) -> None:
    pdf = tmp_path / "escaneado.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    with pdf.open("wb") as archivo:
        writer.write(archivo)
    pdf.with_suffix(".meta.yaml").write_text(_metadata(), encoding="utf-8")

    try:
        extraer_texto(pdf)
        raise AssertionError("Debió rechazar el PDF sin texto")
    except ValueError as exc:
        assert "no se aplica OCR" in str(exc)


def test_ingesta_idempotente_y_nivel_cinco_no_citable(tmp_path: Path) -> None:
    marca = uuid4().hex
    norma = tmp_path / "norma.txt"
    norma.write_text(
        f"Artículo 1. Ejemplo\nTexto ficticio único {marca} para la prueba.",
        encoding="utf-8",
    )
    norma.with_suffix(".meta.yaml").write_text(_metadata(), encoding="utf-8")
    boletin = tmp_path / "boletin.txt"
    boletin.write_text(f"Comentario ficticio {marca} sin estructura.", encoding="utf-8")
    boletin.with_suffix(".meta.yaml").write_text(
        _metadata(nivel=5, tipo="boletin"), encoding="utf-8"
    )
    hashes = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (norma, boletin)]

    async def run() -> None:
        engine = create_async_engine(settings.database_url_owner)
        proveedor = FakeEmbeddingProvider()
        try:
            async with engine.connect() as conn:
                primero = await ingestar_corpus(tmp_path, conn, proveedor)
                segundo = await ingestar_corpus(tmp_path, conn, proveedor)
                filas = (
                    (
                        await conn.execute(
                            text(
                                "SELECT nivel, citable, es_prueba FROM fuente_normativa "
                                "WHERE sha256 = ANY(:hashes) ORDER BY nivel"
                            ),
                            {"hashes": hashes},
                        )
                    )
                    .mappings()
                    .all()
                )
                chunks = (
                    await conn.execute(
                        text(
                            "SELECT count(*) FROM fuente_chunk c "
                            "JOIN fuente_normativa f ON f.id = c.fuente_id "
                            "WHERE f.sha256 = ANY(:hashes)"
                        ),
                        {"hashes": hashes},
                    )
                ).scalar_one()

            assert primero.fuentes_ingestadas == 2
            assert primero.chunks_ingestados == 2
            assert primero.fuentes_fallidas == 0
            assert segundo.fuentes_ingestadas == 0
            assert segundo.fuentes_omitidas == 2
            assert segundo.chunks_omitidos == 2
            assert len(filas) == 2
            assert filas[0]["citable"] is True
            assert filas[1]["nivel"] == 5
            assert filas[1]["citable"] is False
            assert all(fila["es_prueba"] for fila in filas)
            assert chunks == 2
            vectores = await proveedor.embed(["dimensión de prueba"])
            assert len(vectores[0]) == 768
        finally:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "DELETE FROM fuente_chunk WHERE fuente_id IN "
                        "(SELECT id FROM fuente_normativa WHERE sha256 = ANY(:hashes))"
                    ),
                    {"hashes": hashes},
                )
                await conn.execute(
                    text("DELETE FROM fuente_normativa WHERE sha256 = ANY(:hashes)"),
                    {"hashes": hashes},
                )
            await engine.dispose()

    asyncio.run(run())
