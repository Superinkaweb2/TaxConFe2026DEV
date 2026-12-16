import asyncio
from datetime import date

from app.core.config import settings
from app.rag.providers.base import (
    ProveedorNoDisponibleError,
    ProveedorTimeoutError,
)
from app.rag.providers.fake import (
    FakeEmbeddingProvider,
    FakeLLMProvider,
    FakeLLMProviderGuion,
)
from app.rag.retrieve import Fragmento, recuperar
from app.rag.service import (
    TEXTO_EXTRACTIVO,
    ProveedoresRAG,
    responder,
)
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
            assert resultado["modo"] == "redactado"
            assert resultado["motivo_modo"] is None
            assert resultado["citas"][0]["titulo"].startswith("[PRUEBA]")
            assert resultado["citas"][0]["tema"] == "impuesto-verde"
            assert resultado["citas"][0]["postura"] == "regla-general"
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


def test_articulo_inventado_persistente_termina_en_extractivo() -> None:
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
            assert resultado["abstencion"] is False
            assert resultado["modo"] == "extractivo"
            assert resultado["motivo_modo"] == "VALIDACION_FALLIDA"
            assert resultado["respuesta"] == TEXTO_EXTRACTIVO
            assert resultado["citas"]
            assert all(
                len(cita["cita_textual"]) <= 600 for cita in resultado["citas"]
            )
            assert "999" not in resultado["respuesta"]
            assert llm.call_count == 2
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_el_log_registra_el_motivo_exacto_del_extractivo(caplog) -> None:
    """Al caer a extractivo se registra el motivo (JSON o cita), sin la pregunta."""
    import logging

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
            llm = FakeLLMProvider([invalida, invalida])
            with caplog.at_level(logging.WARNING, logger="app.rag.service"):
                resultado = await responder(
                    PREGUNTA_FICHA,
                    FECHA,
                    ProveedoresRAG(llm, FakeEmbeddingProvider()),
                    engine,
                )
            assert resultado["modo"] == "extractivo"
            mensajes = "\n".join(record.getMessage() for record in caplog.records)
            # Motivo exacto: cita inválida (y cuál), sin el texto de la pregunta.
            assert "cita invalida" in mensajes
            assert "no es subcadena" in mensajes
            assert "validacion_fallida" in mensajes
            assert PREGUNTA_FICHA not in mensajes
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_el_log_distingue_json_invalido_de_cita_invalida(caplog) -> None:
    import logging

    from app.rag.providers.base import ProveedorRespuestaInvalidaError

    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            llm = FakeLLMProvider(
                [
                    ProveedorRespuestaInvalidaError("El proveedor no devolvió JSON válido."),
                    ProveedorRespuestaInvalidaError("El proveedor no devolvió JSON válido."),
                ]
            )
            with caplog.at_level(logging.WARNING, logger="app.rag.service"):
                resultado = await responder(
                    PREGUNTA_FICHA,
                    FECHA,
                    ProveedoresRAG(llm, FakeEmbeddingProvider()),
                    engine,
                )
            assert resultado["modo"] == "extractivo"
            mensajes = "\n".join(record.getMessage() for record in caplog.records)
            assert "json_invalido" in mensajes
            assert "cita invalida" not in mensajes
            assert PREGUNTA_FICHA not in mensajes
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
            assert resultado["modo"] == "abstencion"
            assert resultado["motivo_abstencion"] == "EVIDENCIA_BAJA"
            assert resultado["motivo_modo"] == "EVIDENCIA_BAJA"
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
            assert resultado["modo"] == "redactado"
            assert resultado["conflicto"] is True
            assert {cita["nivel"] for cita in resultado["citas"]} == {3, 4}
            assert "Nivel 3" in resultado["respuesta"]
            assert "Nivel 4" in resultado["respuesta"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_abstencion_no_marca_conflicto_aunque_haya_posturas() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            recuperacion = await recuperar(
                engine, PREGUNTA_PODA, FECHA, FakeEmbeddingProvider()
            )
            assert recuperacion.conflicto is True
            salida = {
                "respuesta": "No hay evidencia suficiente para decidir.",
                "citas": [],
                "conflicto": True,
                "sin_evidencia": True,
            }
            resultado = await responder(
                PREGUNTA_PODA,
                FECHA,
                ProveedoresRAG(FakeLLMProvider([salida]), FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is True
            assert resultado["motivo_abstencion"] == "EVIDENCIA_BAJA"
            assert resultado["conflicto"] is False
            assert resultado["citas"] == []
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_guion_fake_abstencion_produce_abstencion() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            llm = FakeLLMProviderGuion({"ficha verde": "abstencion"})
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is True
            assert resultado["modo"] == "abstencion"
            assert resultado["motivo_abstencion"] == "EVIDENCIA_BAJA"
            assert "No encontré evidencia" in resultado["respuesta"]
            assert llm.call_count == 1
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


def test_modelo_no_disponible_responde_extractivo_con_evidencia() -> None:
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
            assert resultado["abstencion"] is False
            assert resultado["modo"] == "extractivo"
            assert resultado["motivo_modo"] == "MODELO_NO_DISPONIBLE"
            assert resultado["respuesta"] == TEXTO_EXTRACTIVO
            assert 1 <= len(resultado["citas"]) <= 3
            assert all(
                len(cita["cita_textual"]) <= 600 for cita in resultado["citas"]
            )
            assert all(cita["titulo"].startswith("[PRUEBA]") for cita in resultado["citas"])
            assert llm.call_count == 1
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_timeout_reintenta_una_vez_y_responde_extractivo() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            llm = FakeLLMProvider(
                [
                    ProveedorTimeoutError("primer timeout"),
                    ProveedorTimeoutError("segundo timeout"),
                ]
            )
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is False
            assert resultado["modo"] == "extractivo"
            assert resultado["motivo_modo"] == "MODELO_TIMEOUT"
            assert resultado["respuesta"] == TEXTO_EXTRACTIVO
            assert llm.call_count == 2
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_timeout_una_vez_y_luego_redacta() -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            fragmento = await _fragmento_ficha(engine)
            llm = FakeLLMProvider(
                [ProveedorTimeoutError("timeout transitorio"), _salida(fragmento)]
            )
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, FakeEmbeddingProvider()),
                engine,
            )
            assert resultado["abstencion"] is False
            assert resultado["modo"] == "redactado"
            assert llm.call_count == 2
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_embeddings_caidos_usan_lexica_y_extractivo() -> None:
    class EmbeddingsCaidos:
        model = "fake-embeddings-768"

        async def embed(self, textos: list[str]) -> list[list[float]]:
            raise ProveedorNoDisponibleError("Ollama caído para embeddings")

    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            llm = FakeLLMProvider([ProveedorNoDisponibleError("sin servicio")])
            resultado = await responder(
                PREGUNTA_FICHA,
                FECHA,
                ProveedoresRAG(llm, EmbeddingsCaidos()),
                engine,
            )
            assert resultado["modo"] == "extractivo"
            assert resultado["motivo_modo"] == "MODELO_NO_DISPONIBLE"
            assert resultado["citas"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_rag_incluir_prueba_false_excluye_fuentes_de_prueba(monkeypatch) -> None:
    async def run() -> None:
        await asegurar_corpus_prueba()
        engine = engine_rag()
        try:
            monkeypatch.setattr(settings, "rag_incluir_prueba", False)
            recuperacion = await recuperar(
                engine, PREGUNTA_FICHA, FECHA, FakeEmbeddingProvider()
            )
            assert recuperacion.motivo_abstencion == "SIN_FRAGMENTOS"
            assert recuperacion.fragmentos == []
        finally:
            await engine.dispose()

    asyncio.run(run())
