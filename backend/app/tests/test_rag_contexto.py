"""Orden de fuentes, presupuesto del prompt y reintento por contexto."""

from datetime import date
from uuid import UUID

import pytest

from app.rag.prompts import construir_prompt
from app.rag.providers.base import ProveedorContextoExcedidoError
from app.rag.providers.fake import FakeLLMProvider
from app.rag.retrieve import Fragmento, Recuperacion
from app.rag.service import (
    _combinar_recuperaciones,
    _responder_con_fragmentos,
    estimar_tokens,
    recortar_fragmentos_al_presupuesto,
)

FECHA = date(2026, 12, 14)
PREGUNTA = "¿Cómo funciona el régimen de retenciones del IGV?"


def _fragmento(
    numero: int,
    *,
    texto: str | None = None,
    score: float = 1.0,
    origen: str = "corpus",
) -> Fragmento:
    return Fragmento(
        id=numero,
        fragmento_id=f"F{numero}",
        fuente_id=UUID("00000000-0000-4000-8000-000000000001"),
        nivel=2,
        tipo="informe_sunat",
        titulo=f"Fuente {origen} {numero}",
        numero=None,
        sigla=None,
        referencia="Referencia de prueba",
        texto=texto
        or f"Contenido {numero} de prueba con evidencia suficiente para citar.",
        url_oficial=f"https://www.sunat.gob.pe/prueba-{numero}",
        es_prueba=False,
        tema="retenciones",
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=score,
        similitud=None,
        coincidencia_lexica=True,
        origen=origen,
    )


def _salida(fragmento: Fragmento) -> dict:
    return {
        "respuesta": "La respuesta se sustenta en la fuente [F1].",
        "citas": [
            {
                "fragmento_id": fragmento.fragmento_id,
                "cita_textual": fragmento.texto,
            }
        ],
        "conflicto": False,
        "sin_evidencia": False,
    }


def test_concepto_coloca_corpus_primero_y_maximo_dos_web() -> None:
    corpus = [_fragmento(numero, score=1.0 + numero / 10) for numero in range(1, 4)]
    web = [
        _fragmento(numero + 3, score=3.0, origen="web")
        for numero in range(1, 5)
    ]

    recuperacion, temporal = _combinar_recuperaciones(
        Recuperacion(corpus),
        Recuperacion(web),
        PREGUNTA,
        FECHA,
    )

    assert temporal is False
    assert [fragmento.origen for fragmento in recuperacion.fragmentos] == [
        "corpus",
        "corpus",
        "corpus",
        "web",
        "web",
    ]
    assert [fragmento.id for fragmento in recuperacion.fragmentos] == [1, 2, 3, 4, 5]
    assert [fragmento.fragmento_id for fragmento in recuperacion.fragmentos] == [
        "F1",
        "F2",
        "F3",
        "F4",
        "F5",
    ]


def test_presupuesto_retira_menor_score_y_queda_bajo_75_por_ciento() -> None:
    fragmentos = [
        _fragmento(numero, texto=f"Texto {numero} " + "x" * 2000, score=float(numero))
        for numero in range(1, 5)
    ]
    system, user = construir_prompt(PREGUNTA, fragmentos, False, fecha_referencia=FECHA)
    assert estimar_tokens(system, user) + 512 >= 4096 * 0.75

    seleccionados = recortar_fragmentos_al_presupuesto(
        PREGUNTA,
        fragmentos,
        False,
        FECHA,
        False,
        num_ctx=4096,
        max_tokens_respuesta=512,
    )

    system, user = construir_prompt(
        PREGUNTA, seleccionados, False, fecha_referencia=FECHA
    )
    assert estimar_tokens(system, user) + 512 < 4096 * 0.75
    assert len(seleccionados) < len(fragmentos)
    assert 1 not in [fragmento.id for fragmento in seleccionados]
    assert 4 in [fragmento.id for fragmento in seleccionados]
    assert [fragmento.fragmento_id for fragmento in seleccionados] == [
        f"F{indice}" for indice in range(1, len(seleccionados) + 1)
    ]


@pytest.mark.asyncio
async def test_400_de_contexto_reintenta_una_vez_con_mitad_de_fragmentos() -> None:
    fragmentos = [_fragmento(numero, score=float(numero)) for numero in range(1, 5)]
    reducidos = fragmentos[:2]
    salida = _salida(reducidos[0])
    llm = FakeLLMProvider(
        [ProveedorContextoExcedidoError("contexto excedido"), salida]
    )

    resultado = await _responder_con_fragmentos(
        PREGUNTA,
        fragmentos,
        False,
        llm,
        FECHA,
        False,
    )

    assert resultado["modo"] == "redactado"
    assert llm.call_count == 2
    assert len(resultado["fragmentos_usados"]) == 2
    assert "Fuente corpus 3" in llm.llamadas[0]["user"]
    assert "Fuente corpus 3" not in llm.llamadas[1]["user"]
    assert "Fuente corpus 1" in llm.llamadas[1]["user"]


@pytest.mark.asyncio
async def test_segundo_400_de_contexto_cae_a_extractivo_sin_otro_reintento() -> None:
    fragmentos = [_fragmento(numero) for numero in range(1, 5)]
    llm = FakeLLMProvider(
        [
            ProveedorContextoExcedidoError("primer 400"),
            ProveedorContextoExcedidoError("segundo 400"),
        ]
    )

    resultado = await _responder_con_fragmentos(
        PREGUNTA,
        fragmentos,
        False,
        llm,
        FECHA,
        False,
    )

    assert resultado["modo"] == "extractivo"
    assert resultado["motivo_modo"] == "CONTEXTO_EXCEDIDO"
    assert llm.call_count == 2
    assert len(resultado["fragmentos_usados"]) == 2
