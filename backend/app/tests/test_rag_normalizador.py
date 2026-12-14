"""Pruebas de la normalización determinista y acotada de consultas."""

import logging
from datetime import date

import pytest

from app.core.config import settings
from app.rag.normalizador import normalizar_consulta, sinonimos_enlace
from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
from app.rag.retrieve import Recuperacion
from app.rag.service import ProveedoresRAG, responder


def test_minusculas_y_tildes_para_comparar_sin_marcar_cambio() -> None:
    resultado = normalizar_consulta("¿QUÉ ES EL IGV?")

    assert resultado.normalizado == "¿que es el igv?"
    assert resultado.texto == "¿QUÉ ES EL IGV?"
    assert resultado.cambio is False
    assert resultado.mostrar_entendimiento is False


def test_separa_palabra_pegada_con_vocabulario_frecuente() -> None:
    resultado = normalizar_consulta("CONESTE formulario se declara")

    assert resultado.texto == "con este formulario se declara"
    assert resultado.cambio is True
    assert resultado.confianza == "alta"
    assert resultado.requiere_confirmacion is False
    assert resultado.mostrar_entendimiento is True


@pytest.mark.parametrize(
    ("original", "esperado"),
    [
        ("dame la lwy", "dame la ley"),
        ("dame el lonk", "dame el link"),
        ("dame la delarscion", "dame la declaración"),
    ],
)
def test_diccionario_aprobado(original: str, esperado: str) -> None:
    resultado = normalizar_consulta(original)

    assert resultado.texto == esperado
    assert resultado.cambio is True
    assert resultado.mostrar_entendimiento is True
    assert resultado.requiere_confirmacion is False


def test_equivalencia_no_aprobada_no_se_aplica_y_pide_confirmacion() -> None:
    resultado = normalizar_consulta("declarasion jurada")

    assert resultado.texto == "declarasion jurada"
    assert resultado.cambio is False
    assert resultado.requiere_confirmacion is True
    assert resultado.confianza == "baja"
    assert resultado.sugerencia == "declaración jurada"
    assert resultado.mostrar_entendimiento is True
    assert "declarasion" in resultado.candidatas


def test_similitud_respeta_umbral_alto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "normalizacion_umbral_similitud", 1.0)

    resultado = normalizar_consulta("declarasion jurada")

    assert resultado.sugerencia is None
    assert resultado.requiere_confirmacion is False


def test_palabra_irreconocible_no_inventa_equivalencia() -> None:
    resultado = normalizar_consulta("stribytps")

    assert resultado.texto == "stribytps"
    assert resultado.sugerencia is None
    assert resultado.requiere_confirmacion is True
    assert resultado.confianza == "baja"
    assert resultado.no_reconocidas == ("stribytps",)
    assert resultado.candidatas == ("stribytps",)
    assert resultado.mostrar_entendimiento is False


def test_texto_sin_cambios_no_muestra_entendimiento_aunque_haya_desconocidas() -> None:
    resultado = normalizar_consulta("Dime los stribytps")

    assert resultado.texto == resultado.original
    assert resultado.cambio is False
    assert resultado.requiere_confirmacion is True
    assert resultado.sugerencia is None
    assert resultado.mostrar_entendimiento is False


def test_candidatas_se_registran_sin_el_texto_completo(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="app.rag.normalizador"):
        normalizar_consulta("consulta stribytps con RUC 20123456789")

    assert "stribytps" in caplog.text
    assert "20123456789" not in caplog.text
    assert "consulta stribytps con RUC" not in caplog.text


def test_sinonimos_de_enlace_sembrados() -> None:
    assert {"link", "enlace", "url", "hipervinculo", "pagina", "web"}.issubset(
        set(sinonimos_enlace())
    )


def test_sinonimos_de_enlace_reconocidos_en_la_intencion() -> None:
    from app.rag.web import es_solicitud_enlace

    assert es_solicitud_enlace("dame la página de contacto de SUNAT") is not None
    assert es_solicitud_enlace("dame el hipervínculo de contacto") is not None
    assert es_solicitud_enlace("dame la web de SUNAT") is not None


@pytest.mark.asyncio
async def test_responder_normaliza_antes_de_recuperar_y_resuelve_enlace_sin_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag import service as servicio

    monkeypatch.setattr(settings, "web_retrieval_enabled", True)
    preguntas: list[str] = []
    consultas_directas: list[str] = []

    async def recuperar_falso(*_args, **kwargs):
        preguntas.append(_args[1] if len(_args) > 1 else kwargs["pregunta"])
        return Recuperacion([])

    async def no_red(*_args, **_kwargs):
        raise AssertionError("La coincidencia sembrada no debe consultar la red")

    resolver_real = servicio.resolver_directo_web

    async def resolver_espia(pregunta, fecha):
        consultas_directas.append(pregunta)
        return await resolver_real(pregunta, fecha)

    monkeypatch.setattr("app.rag.service.recuperar", recuperar_falso)
    monkeypatch.setattr("app.rag.service.resolver_directo_web", resolver_espia)
    monkeypatch.setattr("app.rag.web.obtener_secciones", no_red)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", no_red)
    monkeypatch.setattr("app.rag.web._resultados_bing", no_red)

    llm = FakeLLMProvider()
    embeddings = FakeEmbeddingProvider()
    resultado = await responder(
        "dame el lonk de contacto de SUNAT",
        date(2026, 12, 14),
        ProveedoresRAG(llm, embeddings),
        engine=object(),  # type: ignore[arg-type]
    )

    # El enlace se resuelve directo con el texto normalizado, sin recuperar
    # corpus ni calcular embeddings.
    assert consultas_directas == ["dame el link de contacto de SUNAT"]
    assert preguntas == []
    assert embeddings.llamadas == []
    assert llm.call_count == 0
    assert resultado["modo"] == "enlace"
    assert resultado["normalizacion"]["cambio"] is True
    assert (
        resultado["normalizacion"]["texto_entendido"]
        == "dame el link de contacto de SUNAT"
    )
    assert resultado["normalizacion"]["mostrar_entendimiento"] is True


@pytest.mark.asyncio
async def test_responder_baja_confianza_no_recupera_ni_llama_al_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_llamar(*_args, **_kwargs):
        raise AssertionError("La baja confianza no debe recuperar ni llamar al LLM")

    monkeypatch.setattr("app.rag.service.recuperar", no_llamar)
    llm = FakeLLMProvider()

    resultado = await responder(
        "cronograma de vencimineto de este mes",
        date(2026, 12, 14),
        ProveedoresRAG(llm, FakeEmbeddingProvider()),
        engine=object(),  # type: ignore[arg-type]
    )

    assert llm.call_count == 0
    assert resultado["modo"] == "abstencion"
    assert resultado["motivo_abstencion"] == "CONFIRMACION_REQUERIDA"
    assert "¿Quisiste decir" in resultado["respuesta"]
    assert resultado["normalizacion"]["requiere_confirmacion"] is True
    assert (
        resultado["normalizacion"]["sugerencia"]
        == "cronograma de vencimiento de este mes"
    )


@pytest.mark.asyncio
async def test_responder_consulta_irreconocible_no_inventa(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_llamar(*_args, **_kwargs):
        raise AssertionError("La consulta irreconocible no debe recuperar")

    monkeypatch.setattr("app.rag.service.recuperar", no_llamar)
    llm = FakeLLMProvider()

    resultado = await responder(
        "stribytps",
        date(2026, 12, 14),
        ProveedoresRAG(llm, FakeEmbeddingProvider()),
        engine=object(),  # type: ignore[arg-type]
    )

    assert llm.call_count == 0
    assert resultado["motivo_abstencion"] == "CONSULTA_NO_ENTENDIDA"
    assert resultado["normalizacion"]["sugerencia"] is None
    assert resultado["normalizacion"]["no_reconocidas"] == ["stribytps"]
