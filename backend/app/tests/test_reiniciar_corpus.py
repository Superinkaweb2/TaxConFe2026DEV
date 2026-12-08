"""Pruebas de la reingesta limpia del corpus oficial (T4.12)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import scripts.ingestar_corpus as script
from app.core.config import settings
from app.rag.providers.fake import FakeEmbeddingProvider


def _metadata(*, es_prueba: bool, verificado: bool) -> str:
    return f"""nivel: 1
tipo: norma
titulo: "Documento ficticio de prueba T4.12"
numero: "T4.12-{uuid4()}"
emisor: "Emisor ficticio"
sigla: "TEST"
url_oficial: "https://example.test/t4-12"
es_prueba: {str(es_prueba).lower()}
verificado: {str(verificado).lower()}
"""


def _documento(
    carpeta: Path,
    nombre: str,
    contenido: str,
    *,
    verificado: bool = True,
) -> Path:
    archivo = carpeta / nombre
    archivo.write_text(contenido, encoding="utf-8")
    archivo.with_suffix(".meta.yaml").write_text(
        _metadata(es_prueba=False, verificado=verificado), encoding="utf-8"
    )
    return archivo


class EmbeddingFalloSelectivo(FakeEmbeddingProvider):
    async def embed(self, textos: list[str]) -> list[list[float]]:
        if any("FALLAR" in texto for texto in textos):
            raise RuntimeError("fallo de embedding simulado")
        return await super().embed(textos)


async def _crear_fuente(
    conn,
    *,
    sha: str,
    titulo: str,
    es_prueba: bool,
):
    fuente_id = (
        await conn.execute(
            text(
                "INSERT INTO fuente_normativa "
                "(nivel, tipo, titulo, sha256, es_prueba) "
                "VALUES (1, 'norma', :titulo, :sha, :es_prueba) RETURNING id"
            ),
            {"titulo": titulo, "sha": sha, "es_prueba": es_prueba},
        )
    ).scalar_one()
    chunk_id = (
        await conn.execute(
            text(
                "INSERT INTO fuente_chunk "
                "(fuente_id, ordinal, referencia, texto, nivel, embedding_model) "
                "VALUES (:fuente_id, 1, 'Fragmento 1', 'Texto ficticio', 1, "
                "'fake-t4-12') RETURNING id"
            ),
            {"fuente_id": fuente_id},
        )
    ).scalar_one()
    return fuente_id, chunk_id


@pytest.mark.asyncio
async def test_reinicio_cancelado_no_abre_conexion(
    tmp_path: Path, monkeypatch
) -> None:
    def no_debe_crear_engine(*_args, **_kwargs):
        raise AssertionError("No debe abrirse la base si la confirmación no es SI")

    monkeypatch.setattr(script, "create_async_engine", no_debe_crear_engine)
    salidas: list[str] = []

    codigo = await script.main(
        tmp_path,
        reiniciar_oficial=True,
        input_fn=lambda _prompt: "si",
        salida=salidas.append,
        proveedor=FakeEmbeddingProvider(),
    )

    assert codigo == 0
    assert "cancelada" in salidas[0]
    assert "no se borró ni se ingestó nada" in salidas[0]


@pytest.mark.asyncio
async def test_reinicia_solo_oficial_e_informa_toda_la_ingesta(
    tmp_path: Path,
) -> None:
    valida = _documento(
        tmp_path,
        "a_valida.txt",
        "Artículo 1.- Primero\nTexto ficticio uno.\n\n"
        "Artículo 2.- Segundo\nTexto ficticio dos.",
    )
    no_verificada = _documento(
        tmp_path,
        "b_no_verificada.txt",
        "Artículo 1.- Pendiente\nNo debe ingestarse.",
        verificado=False,
    )
    fallida = _documento(
        tmp_path,
        "c_fallida.txt",
        "Artículo 1.- Error\nFALLAR de manera controlada.",
    )
    sha_valida = hashlib.sha256(valida.read_bytes()).hexdigest()
    sha_antigua = uuid4().hex * 2
    sha_prueba = uuid4().hex * 2
    sha_no_verificada = hashlib.sha256(no_verificada.read_bytes()).hexdigest()
    sha_fallida = hashlib.sha256(fallida.read_bytes()).hexdigest()
    marca_consulta = f"consulta-t4-12-{uuid4()}"
    engine = create_async_engine(settings.database_url_owner)

    try:
        async with engine.begin() as conn:
            id_antigua, chunk_antiguo = await _crear_fuente(
                conn,
                sha=sha_antigua,
                titulo="Oficial anterior T4.12",
                es_prueba=False,
            )
            id_prueba, _chunk_prueba = await _crear_fuente(
                conn,
                sha=sha_prueba,
                titulo="Corpus de prueba conservado T4.12",
                es_prueba=True,
            )
            await conn.execute(
                text(
                    "INSERT INTO consulta_ia (pregunta, chunk_ids, abstuvo) "
                    "VALUES (:pregunta, CAST(:chunk_ids AS bigint[]), FALSE)"
                ),
                {
                    "pregunta": marca_consulta,
                    "chunk_ids": [chunk_antiguo],
                },
            )

        salidas: list[str] = []
        prompts: list[str] = []

        def confirmar(prompt: str) -> str:
            prompts.append(prompt)
            return " SI "

        codigo = await script.main(
            tmp_path,
            reiniciar_oficial=True,
            input_fn=confirmar,
            salida=salidas.append,
            proveedor=EmbeddingFalloSelectivo(),
        )
        texto_salida = "\n".join(salidas)

        assert codigo == 1
        assert len(prompts) == 1
        assert "Escribe SI" in prompts[0]
        assert "[1/3] ingestada: a_valida.txt" in texto_salida
        assert "[2/3] omitida: b_no_verificada.txt" in texto_salida
        assert "[3/3] fallida: c_fallida.txt" in texto_salida
        assert "verificado debe ser true" in texto_salida
        assert "fallo de embedding simulado" in texto_salida
        assert "2 chunks." in texto_salida
        assert "Fuentes ingestadas: 1" in texto_salida
        assert "Chunks ingestados: 2" in texto_salida
        assert "Fuentes omitidas: 1" in texto_salida
        assert "Fuentes fallidas: 1" in texto_salida
        assert "Tiempo total:" in texto_salida

        async with engine.connect() as conn:
            fuentes = (
                (
                    await conn.execute(
                        text(
                            "SELECT sha256, es_prueba FROM fuente_normativa "
                            "WHERE sha256 = ANY(:shas)"
                        ),
                        {
                            "shas": [
                                sha_antigua,
                                sha_prueba,
                                sha_valida,
                                sha_no_verificada,
                                sha_fallida,
                            ]
                        },
                    )
                )
                .mappings()
                .all()
            )
            por_sha = {fila["sha256"]: fila for fila in fuentes}
            assert sha_antigua not in por_sha
            assert por_sha[sha_prueba]["es_prueba"] is True
            assert por_sha[sha_valida]["es_prueba"] is False
            assert sha_no_verificada not in por_sha
            assert sha_fallida not in por_sha

            assert (
                await conn.execute(
                    text("SELECT count(*) FROM fuente_chunk WHERE fuente_id = :id"),
                    {"id": id_antigua},
                )
            ).scalar_one() == 0
            assert (
                await conn.execute(
                    text("SELECT count(*) FROM fuente_chunk WHERE fuente_id = :id"),
                    {"id": id_prueba},
                )
            ).scalar_one() == 1
            assert (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM fuente_chunk c "
                        "JOIN fuente_normativa f ON f.id = c.fuente_id "
                        "WHERE f.sha256 = :sha"
                    ),
                    {"sha": sha_valida},
                )
            ).scalar_one() == 2
            consulta = (
                await conn.execute(
                    text("SELECT chunk_ids FROM consulta_ia WHERE pregunta = :pregunta"),
                    {"pregunta": marca_consulta},
                )
            ).scalar_one()
            assert consulta == [chunk_antiguo]
    finally:
        async with engine.begin() as conn:
            shas = [
                sha_antigua,
                sha_prueba,
                sha_valida,
                sha_no_verificada,
                sha_fallida,
            ]
            await conn.execute(
                text(
                    "DELETE FROM fuente_chunk WHERE fuente_id IN "
                    "(SELECT id FROM fuente_normativa WHERE sha256 = ANY(:shas))"
                ),
                {"shas": shas},
            )
            await conn.execute(
                text("DELETE FROM fuente_normativa WHERE sha256 = ANY(:shas)"),
                {"shas": shas},
            )
            await conn.execute(
                text("DELETE FROM consulta_ia WHERE pregunta = :pregunta"),
                {"pregunta": marca_consulta},
            )
        await engine.dispose()
