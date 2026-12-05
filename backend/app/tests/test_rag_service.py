import asyncio
from datetime import date

from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
from app.rag.providers.base import ProveedorNoDisponibleError
from app.rag.retrieve import Fragmento, recuperar
from app.rag.service import ProveedoresRAG, responder
from app.tests.rag_fixtures import asegurar_corpus_prueba, engine_rag

PREGUNTA_FICHA = "¿Cómo se acredita la exhibición imaginaria con una ficha verde de prueba?"
PREGUNTA_PODA = "poda imaginaria en la ficha verde de prueba"
FECHA = date(2026, 6, 1)


def _salida(fragmento: Fragmento, respuesta: str | None = None, **cambios) -> dict:
    salida = {
        "respuesta": respuesta
        or f"La ficha verde acredita la exhibición imaginaria [{fragmento.fragmento_id}].",
        "citas": [
            {
                "fragmento_id": fragmento.fragmento_id,
                "cita_textual": fragmento.texto,
            }
        ],
        "conflicto": False,
        "sin_evidencia": False,
    }
    salida.update(cambios)
    return salida


async def _fragmento_ficha(engine) -> Fragmento:
    recuperacion = await recuperar(
        engine, PREGUNTA_FICHA, FECHA, FakeEmbeddingProvider()
    )
    assert recuperacion.motivo_abstencion is None
    return next(
        fragmento
        for fragmento in recuperacion.fragmentos
        if fragmento.referencia == "IVE Art. 4"
    )


def test_respuesta_valida_con_cita_armada_desde_bd() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            fragmento = await _fragmento_ficha(engine)
            llm = FakeLLMProvider([_salida(fragmento)])
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is False
            assert resultado["citas"][0]["titulo"].startswith("[PRUEBA]")
            assert resultado["citas"][0]["nivel"] == 1
            assert resultado["citas"][0]["nivel_etiqueta"] == "Norma vigente"
            assert resultado["citas"][0]["url_oficial"].startswith(
                "https://example.test/"
            )
            assert resultado["citas"][0]["es_prueba"] is True
            assert resultado["citas"][0]["cita_textual"] == fragmento.texto
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_fragmento_inexistente_se_rechaza_y_reintenta() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            fragmento = await _fragmento_ficha(engine)
            invalida = _salida(fragmento)
            invalida["citas"] = [
                {"fragmento_id": "F99", "cita_textual": fragmento.texto}
            ]
            llm = FakeLLMProvider([invalida, _salida(fragmento)])
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is False
            assert llm.call_count == 2
            assert "inexistente" in llm.llamadas[1]["user"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_articulo_inventado_persistente_termina_en_abstencion() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            fragmento = await _fragmento_ficha(engine)
            invalida = _salida(
                fragmento,
                f"El Art. 999 inventado responde la consulta [{fragmento.fragmento_id}].",
            )
            llm = FakeLLMProvider([invalida, invalida])
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is True
            assert resultado["motivo_abstencion"] == "VALIDACION_FALLIDA"
            assert resultado["citas"] == []
            assert "999" not in resultado["respuesta"]
            assert llm.call_count == 2
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_cita_que_no_es_subcadena_se_rechaza() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            fragmento = await _fragmento_ficha(engine)
            invalida = _salida(fragmento)
            invalida["citas"] = [
                {
                    "fragmento_id": fragmento.fragmento_id,
                    "cita_textual": "Esta frase no aparece literalmente en el fragmento.",
                }
            ]
            llm = FakeLLMProvider([invalida, _salida(fragmento)])
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is False
            assert llm.call_count == 2
            assert "no es subcadena" in llm.llamadas[1]["user"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_evidencia_baja_se_abstiene_sin_llamar_al_llm() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            llm = FakeLLMProvider()
            resultado = await responder(
                "xilófono cuántico doméstico sin relación con el corpus",
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is True
            assert resultado["motivo_abstencion"] == "EVIDENCIA_BAJA"
            assert llm.call_count == 0
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_conflicto_muestra_ambas_posturas_y_niveles_sin_nivel_cinco() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            recuperacion = await recuperar(
                engine, PREGUNTA_PODA, FECHA, FakeEmbeddingProvider()
            )
            assert recuperacion.conflicto is True
            assert all(f.nivel <= 4 for f in recuperacion.fragmentos)
            nivel3 = next(f for f in recuperacion.fragmentos if f.nivel == 3)
            nivel4 = next(f for f in recuperacion.fragmentos if f.nivel == 4)
            salida = {
                "respuesta": (
                    f"Nivel 3: una postura permite incluir la poda [{nivel3.fragmento_id}]. "
                    f"Nivel 4: la otra no la permite [{nivel4.fragmento_id}]. No concluyo."
                ),
                "citas": [
                    {"fragmento_id": nivel3.fragmento_id, "cita_textual": nivel3.texto},
                    {"fragmento_id": nivel4.fragmento_id, "cita_textual": nivel4.texto},
                ],
                "conflicto": True,
                "sin_evidencia": False,
            }
            resultado = await responder(
                PREGUNTA_PODA,
                FECHA,
                ProveedoresRAG(FakeLLMProvider([salida]), FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is False
            assert resultado["conflicto"] is True
            assert {cita["nivel"] for cita in resultado["citas"]} == {3, 4}
            assert "Nivel 3" in resultado["respuesta"]
            assert "Nivel 4" in resultado["respuesta"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_derogada_se_excluye_segun_fecha_de_referencia() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            pregunta = "Libro Celeste de Ejemplo registro ficticio carteles verdes"
            antes = await recuperar(
                engine, pregunta, date(2020, 6, 1), FakeEmbeddingProvider()
            )
            despues = await recuperar(
                engine, pregunta, date(2021, 1, 1), FakeEmbeddingProvider()
            )
            assert any(f.numero == "PRUEBA-NORMA-DEROGADA-005" for f in antes.fragmentos)
            assert not any(
                f.numero == "PRUEBA-NORMA-DEROGADA-005" for f in despues.fragmentos
            )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_fragmentos_se_presentan_por_nivel_y_score() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            recuperacion = await recuperar(
                engine, "ficha verde de prueba", FECHA, FakeEmbeddingProvider()
            )
            fragmentos = recuperacion.fragmentos
            assert len(fragmentos) >= 2
            assert [f.fragmento_id for f in fragmentos] == [
                f"F{indice}" for indice in range(1, len(fragmentos) + 1)
            ]
            assert [f.nivel for f in fragmentos] == sorted(f.nivel for f in fragmentos)
            for nivel in {f.nivel for f in fragmentos}:
                scores = [f.score for f in fragmentos if f.nivel == nivel]
                assert scores == sorted(scores, reverse=True)
            assert all(f.nivel != 5 for f in fragmentos)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_modelo_no_disponible_es_abstencion_controlada() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            llm = FakeLLMProvider([ProveedorNoDisponibleError("sin servicio")])
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is True
            assert resultado["motivo_abstencion"] == "MODELO_NO_DISPONIBLE"
        finally:
            await engine.dispose()

    asyncio.run(run())
