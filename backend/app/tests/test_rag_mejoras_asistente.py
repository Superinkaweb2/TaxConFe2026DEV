"""Mejoras del asistente: tipo de cambio, escenario de obligación vencida,
enlaces oficiales en PDF y respuesta parcial con fuentes.

Todas las rutas son deterministas: no se llama al LLM y no se inventan montos.
"""

from __future__ import annotations

import asyncio
from datetime import date

from app.rag.cronograma import (
    es_consulta_vencimiento_omitido,
    responder_vencimiento_omitido,
)
from app.rag.discover import buscar_secciones, secciones_semilla
from app.rag.tipocambio import (
    es_consulta_tipo_cambio,
    fecha_solicitada,
    parsear_tipo_cambio,
    responder_tipo_cambio,
)
from app.rag.web import _url_real_sin_ancla, es_solicitud_enlace

TIPO_CAMBIO_ARCHIVO = "15/12/2026|3.464|3.474|\n"
VENCIMIENTOS_ARCHIVO = (
    "1|2026|11|\n"
    "2|17|12|\n"
    "2|18|12|\n"
    "2|21|12|\n"
    "2|22|12|\n"
    "2|23|12|\n"
    "2|24|12|\n"
    "3|28|12|\n"
)


def _fetch_texto_falso(url: str) -> str | None:
    if url.endswith("tipoCambio.txt"):
        return TIPO_CAMBIO_ARCHIVO
    if url.endswith("vencimientos.txt"):
        return VENCIMIENTOS_ARCHIVO
    return None


async def _fetch_texto(url: str) -> str | None:
    return _fetch_texto_falso(url)


# --- Tipo de cambio ---------------------------------------------------------


def test_detecta_consulta_de_tipo_de_cambio() -> None:
    assert es_consulta_tipo_cambio("¿Cuál es el tipo de cambio oficial de SUNAT?")
    assert not es_consulta_tipo_cambio("¿Cuál es el tipo de cambio de un cheque?")


def test_interpreta_fecha_solicitada() -> None:
    referencia = date(2026, 12, 15)
    assert fecha_solicitada("tipo de cambio de hoy", referencia) == date(2026, 12, 15)
    assert fecha_solicitada("tipo de cambio de ayer", referencia) == date(2026, 12, 14)
    assert fecha_solicitada(
        "tipo de cambio del 13 de diciembre", referencia
    ) == date(2026, 12, 13)
    assert fecha_solicitada(
        "tipo de cambio del 13 de diciembre de 2025", referencia
    ) == date(2025, 12, 13)


def test_parsea_el_archivo_oficial() -> None:
    fecha, compra, venta = parsear_tipo_cambio(TIPO_CAMBIO_ARCHIVO)
    assert fecha == date(2026, 12, 15)
    assert str(compra) == "3.464"
    assert str(venta) == "3.474"


def test_responde_el_monto_de_la_fecha_publicada() -> None:
    async def run() -> None:
        resultado = await responder_tipo_cambio(
            "tipo de cambio oficial de sunat del 15 de diciembre",
            date(2026, 12, 15),
            fetch_texto=_fetch_texto,
        )
        assert not resultado.abstencion
        assert resultado.fecha_publicada == date(2026, 12, 15)
        assert str(resultado.compra) == "3.464"
        assert str(resultado.venta) == "3.474"
        assert "3.464" in resultado.respuesta
        assert "3.474" in resultado.respuesta
        assert "Fuente web · no verificada" in resultado.respuesta

    asyncio.run(run())


def test_fecha_distinta_no_inventa_el_historico() -> None:
    async def run() -> None:
        resultado = await responder_tipo_cambio(
            "tipo de cambio oficial de sunat del 13 de diciembre",
            date(2026, 12, 15),
            fetch_texto=_fetch_texto,
        )
        assert not resultado.abstencion
        # El archivo oficial solo trae la última publicación: se dice y se da
        # el enlace oficial, sin inventar el valor del 13.
        assert "3.474" in resultado.respuesta
        assert "e-consulta.sunat.gob.pe" in resultado.respuesta

    asyncio.run(run())


def test_sin_archivo_oficial_no_inventa_montos() -> None:
    async def run() -> None:
        async def sin_fuente(_url: str) -> str | None:
            return None

        resultado = await responder_tipo_cambio(
            "tipo de cambio oficial de hoy",
            date(2026, 12, 15),
            fetch_texto=sin_fuente,
        )
        assert resultado.abstencion
        assert resultado.compra is None
        assert "3.4" not in resultado.respuesta

    asyncio.run(run())


# --- Escenario: se olvidó declarar ------------------------------------------


def test_detecta_el_escenario_de_obligacion_omitida() -> None:
    assert es_consulta_vencimiento_omitido(
        "que sucede si ya estas en el dia 23 y se te olvidó declarar"
    )
    assert not es_consulta_vencimiento_omitido(
        "cuál es el cronograma de vencimientos"
    )


def test_responde_el_escenario_con_el_cronograma_oficial() -> None:
    async def run() -> None:
        resultado = await responder_vencimiento_omitido(
            "qué pasa si ya estás en el día 23 y se te olvidó declarar",
            date(2026, 12, 15),
            fecha_fuente=date(2026, 12, 15),
            fetch_texto=_fetch_texto,
        )
        assert not resultado.abstencion
        texto = resultado.respuesta
        # El plazo del grupo 2 y 3 venció el 21: con día 23 es extemporánea.
        assert "21 de diciembre de 2026" in texto
        assert "extemporánea" in texto
        # No se inventa ninguna tasa ni monto.
        assert "0,03%" not in texto and "0.03%" not in texto
        assert "indicestasas/tim.html" in texto
        assert "Fuente web · no verificada" in texto

    asyncio.run(run())


def test_responde_el_escenario_pidiendo_el_digito_del_ruc() -> None:
    async def run() -> None:
        resultado = await responder_vencimiento_omitido(
            "se me olvidó declarar y hoy es 17 de diciembre",
            date(2026, 12, 15),
            fecha_fuente=date(2026, 12, 15),
            fetch_texto=_fetch_texto,
        )
        assert not resultado.abstencion
        assert "último dígito de tu RUC" in resultado.respuesta
        assert "17 de diciembre de 2026" in resultado.respuesta

    asyncio.run(run())


# --- Enlaces oficiales y PDF ------------------------------------------------


def test_encuentra_el_expediente_electronico_de_reclamaciones() -> None:
    coincidencias = buscar_secciones(
        "Expediente Electrónico de Reclamaciones",
        secciones_semilla(),
        maximo=3,
        umbral=2.5,
    )
    assert coincidencias, "El expediente oficial debe estar entre las secciones"
    url = coincidencias[0][1].url
    assert url.startswith("https://cdn.www.gob.pe/")
    assert "expediente_electronico_reclamacion.pdf" in url
    # El host está dentro de un dominio permitido (gob.pe).
    assert _url_real_sin_ancla(url) == url


def test_enlace_http_del_portal_se_normaliza_a_https() -> None:
    url = _url_real_sin_ancla(
        "http://e-consulta.sunat.gob.pe/cl-at-ittipcam/tcS01Alias"
    )
    assert url == "https://e-consulta.sunat.gob.pe/cl-at-ittipcam/tcS01Alias"


def test_una_consulta_de_tipo_de_cambio_no_se_convierte_en_enlace() -> None:
    assert es_solicitud_enlace("dame el tipo de cambio oficial de SUNAT") is None


# --- Respuesta parcial con fuentes oficiales --------------------------------


def test_abstencion_con_fuente_web_entrega_el_literal_y_el_enlace() -> None:
    from uuid import uuid4

    from app.rag.retrieve import Fragmento
    from app.rag.service import _respuesta_con_fuentes_oficiales

    fragmento = Fragmento(
        id=1,
        fragmento_id="F1",
        fuente_id=uuid4(),
        nivel=2,
        tipo="pagina",
        titulo="SUNAT - Declaración extemporánea",
        numero=None,
        sigla=None,
        referencia=None,
        texto="La presentación extemporánea genera la multa prevista en el "
        "Código Tributario y los intereses moratorios correspondientes.",
        url_oficial="https://orientacion.sunat.gob.pe/ejemplo",
        es_prueba=False,
        tema=None,
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=0.9,
        similitud=0.9,
        coincidencia_lexica=True,
        origen="web",
    )
    resultado = _respuesta_con_fuentes_oficiales([fragmento])
    assert resultado is not None
    assert resultado["abstencion"] is False
    assert resultado["modo"] == "extractivo"
    assert "orientacion.sunat.gob.pe/ejemplo" in resultado["respuesta"]
    assert "Fuente web · no verificada" in resultado["respuesta"]
    assert resultado["citas"][0]["origen"] == "web"


def test_sin_fuentes_web_se_mantiene_la_abstencion() -> None:
    from app.rag.service import _respuesta_con_fuentes_oficiales

    assert _respuesta_con_fuentes_oficiales([]) is None
